# -*- coding: utf-8 -*-
"""CLI & remote runner (local or SSH) for Reality SNI discovery."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from dataclasses import asdict

from .catalog import build_candidate_list, normalize_country
from .probe import (
    CandidateResult,
    SelfInfo,
    SubnetScanStats,
    audit_candidate,
    detect_self_info,
    probe_local_reachability,
    scan_subnet_neighbors,
)
from .scoring import classify_and_score, rank_and_dedupe

PACKAGE_FILES = (
    "__init__.py",
    "__main__.py",
    "catalog.py",
    "probe.py",
    "scoring.py",
    "cli.py",
)


def _load_domains_file(path: str) -> list[str]:
    domains: list[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip().lower()
            if line:
                domains.append(line)
    return domains


def _run_local_audit(args: argparse.Namespace) -> dict:
    """Execute full discovery & audit on the current machine and return JSON-serializable payload."""
    warnings: list[str] = []
    self_info = detect_self_info()
    if not self_info.ip:
        warnings.append("could not detect public IPv4; subnet scan skipped and fallback region used")

    # 1. Optional same-subnet /24 (or custom CIDR) neighbor scan
    subnet_stats = SubnetScanStats()
    neighbor_hits: list[tuple[str, str]] = []
    scan_cidr = args.cidr or (self_info.subnet_24 if not args.no_subnet else "")
    if scan_cidr and not args.only_custom:
        try:
            neighbor_hits, subnet_stats = scan_subnet_neighbors(
                scan_cidr,
                self_info,
                workers=min(64, max(8, args.workers * 2)),
            )
        except ValueError as exc:
            warnings.append(str(exc))

    # 2. Build candidate list: verified neighbors + custom domains + regional mirrors
    audit_tasks: list[tuple[str, str, str, str]] = []  # (domain, source, country, expected_ip)
    seen: set[str] = set()

    for dom, ip_str in neighbor_hits:
        d = dom.strip().lower()
        if d and d not in seen:
            seen.add(d)
            audit_tasks.append((d, "subnet", self_info.country, ip_str))

    custom_domains = [d.strip().lower() for d in (args.domain or []) if d.strip()]
    if args.domains_file:
        custom_domains.extend(_load_domains_file(args.domains_file))
    for dom in custom_domains:
        if dom not in seen:
            seen.add(dom)
            audit_tasks.append((dom, "custom", "", ""))

    if not args.only_custom:
        mirror_items, warns = build_candidate_list(
            country_code=args.country or self_info.country,
            region_override=args.region or "",
            offline=args.offline,
            max_total=args.max_candidates,
        )
        warnings.extend(warns)
        for cc, dom, src in mirror_items:
            if dom not in seen:
                seen.add(dom)
                audit_tasks.append((dom, src, cc, ""))

    if not audit_tasks:
        raise ValueError("No candidate domains to audit; specify --domain or omit --only-custom.")

    # 3. Concurrent strict Reality audit
    results: list[CandidateResult] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = [
            ex.submit(
                audit_candidate,
                dom,
                src,
                cc,
                self_info,
                args.timeout,
                exp_ip,
            )
            for dom, src, cc, exp_ip in audit_tasks
        ]
        for fut in concurrent.futures.as_completed(futs):
            rec = fut.result()
            classify_and_score(
                rec,
                self_info,
                allow_cdn=args.allow_cdn,
                min_cert_days=args.min_cert_days,
            )
            results.append(rec)

    passed, rejected = rank_and_dedupe(results, dedupe_ip=not args.no_dedupe_ip)
    if args.max_rtt is not None:
        within = [r for r in passed if r.tcp_ms <= args.max_rtt]
        if within:
            passed = within

    return {
        "self": asdict(self_info),
        "subnet_scan": asdict(subnet_stats),
        "total_audited": len(results),
        "passed": [r.to_dict() for r in passed],
        "rejected": [r.to_dict() for r in rejected],
        "warnings": warnings,
    }


def _build_remote_bootstrap(remote_argv: list[str]) -> str:
    """Bundle scripts/reality_sni/*.py into an in-memory zip bootstrap script for SSH."""
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in PACKAGE_FILES:
            fpath = os.path.join(pkg_dir, fname)
            zf.write(fpath, arcname=f"reality_sni/{fname}")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    argv_json = json.dumps(remote_argv)
    return (
        "import base64, json, os, sys, tempfile\n"
        f"data = base64.b64decode({b64!r})\n"
        "fd, zpath = tempfile.mkstemp(prefix='reality_sni_', suffix='.zip')\n"
        "try:\n"
        "    with os.fdopen(fd, 'wb') as f:\n"
        "        f.write(data)\n"
        "    sys.path.insert(0, zpath)\n"
        "    from reality_sni.cli import main\n"
        f"    rc = main(json.loads({argv_json!r}))\n"
        "    raise SystemExit(rc)\n"
        "finally:\n"
        "    try:\n"
        "        os.remove(zpath)\n"
        "    except OSError:\n"
        "        pass\n"
    )


def _run_remote_audit(args: argparse.Namespace) -> dict:
    """Execute audit remotely on a VPS via --ssh <dest>."""
    remote_argv = ["--json"]
    if args.country:
        remote_argv.extend(["--country", args.country])
    if args.region:
        remote_argv.extend(["--region", args.region])
    if args.no_subnet:
        remote_argv.append("--no-subnet")
    if args.cidr:
        remote_argv.extend(["--cidr", args.cidr])
    if args.offline:
        remote_argv.append("--offline")
    if args.only_custom:
        remote_argv.append("--only-custom")
    if args.allow_cdn:
        remote_argv.append("--allow-cdn")
    if args.no_dedupe_ip:
        remote_argv.append("--no-dedupe-ip")
    if args.max_rtt is not None:
        remote_argv.extend(["--max-rtt", str(args.max_rtt)])
    remote_argv.extend(["--max-candidates", str(args.max_candidates)])
    remote_argv.extend(["--workers", str(args.workers)])
    remote_argv.extend(["--timeout", str(args.timeout)])
    remote_argv.extend(["--min-cert-days", str(args.min_cert_days)])

    all_custom = list(args.domain or [])
    if args.domains_file:
        all_custom.extend(_load_domains_file(args.domains_file))
    for dom in all_custom:
        remote_argv.extend(["--domain", dom])

    bootstrap = _build_remote_bootstrap(remote_argv)

    if not shutil.which("ssh"):
        raise RuntimeError("'ssh' CLI not found in PATH.")

    ssh_dest = args.ssh.strip()
    ssh_port = args.ssh_port
    # Support user@host:port shorthand (skip IPv6 brackets and ssh:// URIs)
    if (
        ssh_port is None
        and not ssh_dest.startswith("ssh://")
        and not ssh_dest.startswith("[")
        and ssh_dest.count(":") == 1
    ):
        host_part, port_part = ssh_dest.rsplit(":", 1)
        if port_part.isdigit():
            ssh_dest = host_part
            ssh_port = int(port_part)

    cmd = ["ssh", "-T"]
    if ssh_port is not None:
        cmd.extend(["-p", str(ssh_port)])
    cmd.extend([ssh_dest, "python3", "-"])

    proc = subprocess.run(cmd, input=bootstrap, capture_output=True, text=True, timeout=200)
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Remote SSH audit failed (exit {proc.returncode}): {err_msg}")

    stdout = proc.stdout.strip()
    start = stdout.find("{")
    if start < 0:
        raise RuntimeError(f"Remote SSH audit returned non-JSON output: {stdout[:200]}")
    return json.loads(stdout[start:])


def _attach_local_checks(payload: dict, top_n: int, timeout: float = 4.0) -> None:
    passed = payload.get("passed", [])[:top_n]
    if not passed:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(passed))) as ex:
        futs = {ex.submit(probe_local_reachability, r["domain"], timeout): r for r in passed}
        for fut, rec in futs.items():
            ok, ms, err = fut.result()
            rec["local_ok"] = ok
            rec["local_ms"] = ms
            rec["local_err"] = err


def _print_report(payload: dict, args: argparse.Namespace) -> None:
    self_d = payload.get("self", {})
    scan_d = payload.get("subnet_scan", {})
    passed = payload.get("passed", [])
    rejected = payload.get("rejected", [])
    warnings = payload.get("warnings", [])

    via = f" (remote via ssh:{args.ssh})" if args.ssh else " (local)"
    loc_parts = [p for p in (self_d.get("city"), self_d.get("country")) if p]
    loc_str = ", ".join(loc_parts) or "unknown"
    asn_str = f"{self_d.get('asn', '')} {self_d.get('org', '')}".strip() or "unknown"

    print(f"VPS Probe{via}")
    print(f"  Public IP : {self_d.get('ip') or 'unknown'}  |  Location: {loc_str}")
    print(f"  ASN / Org : {asn_str}")
    if scan_d.get("cidr"):
        print(
            f"  Subnet    : {scan_d['cidr']} -> {scan_d.get('open_443', 0)} TCP/443 open, "
            f"{scan_d.get('verified_neighbors', 0)} verified real neighbors, "
            f"{scan_d.get('filtered_spoof_or_mismatch', 0)} filtered (spoofed Reality / forward-DNS mismatch)"
        )
    print(
        f"  Audited   : {payload.get('total_audited', 0)} domains -> "
        f"{len(passed)} passed strict gates (TLS 1.3 + X25519 no-HRR + ALPN h2 + CA-OK + non-CDN)"
    )
    for w in warnings:
        print(f"  Warning   : {w}")

    shown = passed[: args.top]
    if not shown:
        print("\nNo candidates passed all strict Reality checks. Try --region ALL, --show-rejected, or add --domain.")
        return

    has_local = any(r.get("local_ok") is not None for r in shown)
    print()
    hdr = f"{'#':>2} {'SCR':>3} {'TIER':<13} {'TCP':>6} {'SH':>6} {'HTTP':<4} {'DAYS':>4} {'CC':<2} {'ASN':<9} {'DOMAIN':<32}"
    if has_local:
        hdr += f" {'LOCAL':<10}"
    hdr += " ORG / NOTES"
    print(hdr)
    print("-" * (len(hdr) + 28))

    for idx, r in enumerate(shown, 1):
        note = (r.get("org") or "")[:34]
        if r.get("category") == "subnet":
            note += " [verify: may be neighbor VPS]"
        if r.get("redirect_type") == "cross_host":
            note += f" [30x->{r.get('location', '')[:28]}]"
        elif r.get("redirect_type") == "same_host":
            note += " [30x same-host]"
        if r.get("cdn_signals"):
            note += " [CDN:" + ",".join(r["cdn_signals"][:2]) + "]"

        line = (
            f"{idx:>2} {r.get('score', 0):>3} {r.get('category', ''):<13} "
            f"{r.get('tcp_ms', 0.0):>5.1f}m {r.get('sh_ms', 0.0):>5.1f}m "
            f"{r.get('http_code', 0):<4} {r.get('cert_days_left', 0):>4} "
            f"{(r.get('country') or r.get('asn_country') or '--'):<2} "
            f"{(r.get('asn') or '-'):<9} {r['domain']:<32}"
        )
        if has_local:
            if r.get("local_ok") is True:
                lstr = f"OK {r.get('local_ms', 0):.0f}ms"
            elif r.get("local_ok") is False:
                lstr = f"FAIL:{r.get('local_err', '')[:5]}"
            else:
                lstr = "-"
            line += f" {lstr:<10}"
        line += f" {note}"
        print(line)

    # Prefer highest-scoring official (academic / institutional) mirror as primary snippet;
    # surface verified same-subnet hit separately with a stability/decoy check notice.
    official = next((r for r in shown if r.get("category") in ("academic", "institutional")), None)
    subnet_top = next((r for r in shown if r.get("category") == "subnet"), None)
    best = official or shown[0]

    label = f"{best['category']} mirror" if official else best.get("category", "top")
    print(f"\nRecommended config.json snippet ({label}: {best['domain']}, {best.get('tcp_ms', 0):.1f}ms):")
    snippet = {
        "sni": best["domain"],
        "handshake_host": best["domain"],
        "handshake_port": 443,
    }
    print(json.dumps({"reality": snippet}, indent=2))
    if subnet_top and subnet_top["domain"] != best["domain"]:
        print(
            f"Same-subnet neighbor found: {subnet_top['domain']} ({subnet_top.get('tcp_ms', 0):.1f}ms) — "
            "inspect manually via curl/browser first to ensure it is a stable public site, not a neighbor VPS decoy."
        )
    if has_local:
        print("Note: --verify-local reflects your current local network path (disable local proxy/TUN for direct CN testing).")

    if args.show_rejected and rejected:
        print(f"\nRejected candidates ({len(rejected)}):")
        for r in rejected[:40]:
            why = ", ".join(r.get("fail_reasons") or [r.get("error") or "failed"])
            rtt = f"{r['tcp_ms']:>5.1f}ms" if r.get("tcp_ms") else "    -  "
            print(f"  {rtt}  {r['domain']:<34} {why}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="reality_sni",
        description="Discover and audit optimal non-CDN Reality SNI / handshake targets for a VPS.",
    )
    parser.add_argument(
        "--ssh",
        metavar="DEST",
        help="Run the probe remotely on a VPS over SSH (e.g. --ssh root@1.2.3.4, root@1.2.3.4:2222, or ~/.ssh/config alias)",
    )
    parser.add_argument(
        "--ssh-port",
        type=int,
        default=None,
        help="Optional SSH port override when using --ssh",
    )
    parser.add_argument(
        "--country",
        help="Override 2-letter country code for mirror selection (e.g. DE, US, JP, SG)",
    )
    parser.add_argument(
        "--region",
        help="Override mirror region (EU, NA, AP, SA, ALL, or 2-letter country code)",
    )
    parser.add_argument(
        "--no-subnet",
        action="store_true",
        help="Skip same-/24 subnet neighbor scan",
    )
    parser.add_argument(
        "--cidr",
        help="Scan a specific IPv4 CIDR (/22 to /30) instead of auto-detected /24",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use built-in verified mirror catalog only (skip live Arch/Gentoo/Debian/CRAN directories)",
    )
    parser.add_argument(
        "-d",
        "--domain",
        action="append",
        default=[],
        help="Extra candidate domain to audit (repeatable)",
    )
    parser.add_argument(
        "--domains-file",
        help="File with candidate domains (one per line, # comments supported)",
    )
    parser.add_argument(
        "--only-custom",
        action="store_true",
        help="Audit only --domain / --domains-file entries (skip subnet scan and mirror lists)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=15,
        help="Maximum passing recommendations to display (default: 15)",
    )
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=100,
        help="Maximum mirror candidates to probe (default: 100)",
    )
    parser.add_argument(
        "--max-rtt",
        type=float,
        default=None,
        help="Filter passing results to TCP RTT <= ms (falls back to all passing if none qualify)",
    )
    parser.add_argument(
        "--min-cert-days",
        type=int,
        default=15,
        help="Minimum certificate validity remaining in days (default: 15)",
    )
    parser.add_argument(
        "--allow-cdn",
        action="store_true",
        help="Do not reject CDN-backed domains (still flagged in output)",
    )
    parser.add_argument(
        "--no-dedupe-ip",
        action="store_true",
        help="Keep multiple domains sharing the same resolved IPv4",
    )
    parser.add_argument(
        "--verify-local",
        action="store_true",
        help="Also verify TLS 1.3 reachability of top candidates from this local machine",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=20,
        help="Concurrent audit workers (default: 20)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=3.5,
        help="Per-connection timeout in seconds (default: 3.5)",
    )
    parser.add_argument(
        "--show-rejected",
        action="store_true",
        help="Also print rejected candidates and rejection reasons",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON",
    )
    parser.add_argument(
        "--out",
        help="Save JSON report to a file",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.ssh:
            payload = _run_remote_audit(args)
        else:
            payload = _run_local_audit(args)

        if args.verify_local:
            _attach_local_checks(payload, top_n=max(1, args.top), timeout=args.timeout)

        if args.out:
            os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
            with open(args.out, "w", encoding="utf-8", newline="\n") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.write("\n")

        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            _print_report(payload, args)
        return 0
    except Exception as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1
