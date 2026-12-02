# -*- coding: utf-8 -*-
"""CLI orchestration for compiling client/ and server/ configs from config.json."""

import argparse
import json
import os
import sys
import uuid

from .protocols import PLACEHOLDER_RE, PROTOCOL_REGISTRY, is_placeholder
from .render_client import (
    load_client_spec,
    render_client_profile,
    render_nodes_yaml,
    render_v2ray_nodes,
    resolve_ruleset_prefix,
)
from .render_server import load_server_spec, render_server_profile
from .schema import (
    DEFAULT_RELAY_ROUTE,
    VALID_STACKS,
    load_config,
    validate_config,
    validate_stacks_list,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CONFIG_GUIDE = """\
Config Reference (config.json / config.jsonc, schema: ./config.schema.json)
===========================================================================
Both `server` and `client` follow the mirrored { stacks, common, profiles } shape.

[1] server  -> renders dist/server/sing-box*.json & feeds proxy nodes to clients
  stacks                 ["dual", "v4only"] default stacks (overridable per profile)
  common:
    host                 Primary VPS IP or domain (not needed for --only server)
    inbounds[]           Ordered protocols (order = client Proxy & Auto priority)
      Common keys:       name, type, enabled (true), port, tag (opt), client: { host, auto } (opt)
      vless-reality      [TCP] uuid, reality: { sni, public_key, private_key, short_id, handshake_host, handshake_port }
      anytls             [TCP] password (>=16), tls: { sni, cert_path, key_path, alpn?, skip_cert_verify? }
      hysteria2          [UDP] password (>=16), tls: { sni, cert_path, key_path, skip_cert_verify? }
      vless-ws           [TCP] uuid, tls: { sni, cert_path, key_path }, ws: { path, max_early_data?, early_data_header? }
  profiles (3 self-contained topologies):
    direct               { enabled, stacks? } -> sing-box*.json (standalone direct outbound)
    forward              { enabled, stacks?, landing_host, landing_stacks? }
                         -> sing-box-forward*.json (L4 port relay, no double encryption)
                          + sing-box-forward-landing*.json (hosts server.common.inbounds)
    relay                { enabled, stacks?, route: { default, landing_rule_sets, landing_domains }, landing: { host, stacks?, inbound } }
                         -> sing-box-relay*.json (decrypt + split-route to landing-out, default: direct + [ai])
                          + sing-box-relay-landing*.json (hosts relay.landing.inbound)

[2] client  -> renders dist/client/ Mihomo profiles, mihomo-clash-nodes.yaml, v2ray-nodes.txt, uri
  stacks                 ["dual", "v4only"] default stacks (overridable per profile)
  common (applies to ALL enabled client profiles):
    api_secret           [Required] Mihomo REST API secret (>=16 chars)
    ruleset_proxy        [Optional] GitHub mirror prefix ending with "/" ("" = direct)
    adblock              [Optional] { enabled, rule_url }
    subscribes           [Optional] { enabled, urls[] }
    headscale            [Optional] { enabled, host, ips[], magic_dns_domain }
  profiles:
    desktop              { enabled, stacks? } -> mihomo-clash*.yaml
    lan                  { enabled, stacks? } -> mihomo-clash-lan*.yaml
    router               { enabled, stacks? } -> mihomo-clash-router*.yaml
    tailscale            { enabled, stacks?, hostname, control_url, auth_key, dialer_proxy, ephemeral, accept_routes }
                         -> mihomo-clash-tailscale*.yaml ONLY (mobile / single-TUN)

Tip: Open config.json in VS Code / Antigravity with "$schema": "./config.schema.json"
     for hover tooltips, autocomplete, and inline validation. // comments are supported.
"""

# Valid synthetic sentinels used exclusively by `--example` to run full real validation
# and rendering on config.example.json, then restore exact <placeholder> tokens cleanly.
EXAMPLE_SENTINELS = {
    "<vps-host>": "sentinel-vps-host.example",
    "<uuid>": "11111111-1111-4111-8111-111111111111",
    "<reality-sni>": "sentinel-reality-sni.example",
    "<reality-public-key>": "SentinelRealityPublicKey0000000000000000000",
    "<reality-private-key>": "SentinelRealityPrivateKey000000000000000000",
    "<reality-short-id>": "a1b2c3d4e5f60708",
    "<reality-handshake-host>": "sentinel-reality-handshake.example",
    "<anytls-password>": "SentinelAnytlsPassword01",
    "<anytls-sni>": "sentinel-anytls-sni.example",
    "<anytls-cert-path>": "/sentinel/anytls-cert-path",
    "<anytls-key-path>": "/sentinel/anytls-key-path",
    "<hy2-password>": "SentinelHy2Password00001",
    "<hy2-sni>": "sentinel-hy2-sni.example",
    "<cert-path>": "/sentinel/hy2-cert-path",
    "<key-path>": "/sentinel/hy2-key-path",
    "<ws-uuid>": "22222222-2222-4222-8222-222222222222",
    "<ws-sni>": "sentinel-ws-sni.example",
    "<ws-cert-path>": "/sentinel/ws-cert-path",
    "<ws-key-path>": "/sentinel/ws-key-path",
    "<ws-path>": "/sentinel-ws-path",
    "<cf-domain>": "sentinel-cf-domain.example",
    "<landing-vps-host>": "sentinel-landing-host.example",
    "<landing-password>": "SentinelLandingPassword1",
    "<landing-sni>": "sentinel-landing-sni.example",
    "<landing-cert-path>": "/sentinel/landing-cert-path",
    "<landing-key-path>": "/sentinel/landing-key-path",
    "<api-secret>": "SentinelApiSecret0000001",
}


def _apply_example_sentinels(obj, source_path):
    if isinstance(obj, dict):
        return {k: _apply_example_sentinels(v, source_path) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_apply_example_sentinels(v, source_path) for v in obj]
    if isinstance(obj, str) and is_placeholder(obj):
        token = obj.strip()
        if token not in EXAMPLE_SENTINELS:
            raise ValueError(
                f"Unmapped example placeholder '{token}' in {source_path}; "
                f"add it to EXAMPLE_SENTINELS in scripts/node_gen/cli.py; aborted."
            )
        return EXAMPLE_SENTINELS[token]
    return obj


def _restore_example_placeholders(text):
    pairs = sorted(((v, k) for k, v in EXAMPLE_SENTINELS.items()), key=lambda x: len(x[0]), reverse=True)
    for sentinel, placeholder in pairs:
        text = text.replace(sentinel, placeholder)
    return text


def atomic_write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f"{path}.tmp-{uuid.uuid4().hex}"
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.rstrip("\r\n") + "\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


def build_catalog(repo_root):
    client_base, client_profiles = load_client_spec(repo_root)
    server_base, server_profiles = load_server_spec(repo_root)

    entries = []
    aliases = {}

    def register(entry, keys):
        entries.append(entry)
        for key in keys:
            aliases[key.lower()] = entry

    for profile in client_profiles:
        fname = profile["output_filename"]
        rel = f"client/{fname}"
        stack_tag = profile["stack"]
        desc = profile.get("description", "")
        entry = {
            "scope": "client",
            "kind": "client_profile",
            "id": profile["id"],
            "rel_path": rel,
            "filename": fname,
            "description": f"{desc} [{stack_tag}]" if desc else f"[{stack_tag}]",
            "profile": profile,
        }
        register(entry, (profile["id"], fname, rel))

    nodes_entry = {
        "scope": "client",
        "kind": "client_nodes_yaml",
        "id": "nodes",
        "rel_path": "client/mihomo-clash-nodes.yaml",
        "filename": "mihomo-clash-nodes.yaml",
        "description": "Standalone Mihomo proxy list (remote nodes only, for proxy-providers)",
    }
    register(nodes_entry, ("nodes", "mihomo-clash-nodes.yaml", "client/mihomo-clash-nodes.yaml"))

    uri_entry = {
        "scope": "client",
        "kind": "client_v2ray_nodes",
        "id": "v2ray-nodes",
        "rel_path": "client/v2ray-nodes.txt",
        "filename": "v2ray-nodes.txt",
        "description": "Standard share URIs (vless://, anytls://, hysteria2://)",
    }
    register(uri_entry, ("v2ray-nodes", "v2ray-nodes.txt", "client/v2ray-nodes.txt"))

    for profile in server_profiles:
        fname = profile["output_filename"]
        rel = f"server/{fname}"
        stack_tag = profile["stack"]
        desc = profile.get("description", "")
        role = profile["role"]
        entry = {
            "scope": "server",
            "kind": "server_profile",
            "id": profile["id"],
            "rel_path": rel,
            "filename": fname,
            "description": f"{desc} [{stack_tag}]" if desc else f"[{stack_tag}]",
            "profile": profile,
        }
        short = role if stack_tag == "dual" else f"{role}-{stack_tag}"
        alias_keys = [profile["id"], short, fname, rel]
        if role == "direct":
            alias_keys.append("server-dual" if stack_tag == "dual" else "server-v4only")
        register(entry, alias_keys)

    return {
        "client_base": client_base,
        "server_base": server_base,
        "entries": entries,
        "aliases": aliases,
    }


def _resolve_server_stacks(server_cfg, profile):
    pkey = profile["profile_key"]
    side = profile["side"]
    default_stacks = set(
        validate_stacks_list(server_cfg.get("stacks", list(VALID_STACKS)), "server.stacks")
    )
    prof_cfg = server_cfg.get("profiles", {}).get(pkey, {"enabled": pkey == "direct"})
    enabled = prof_cfg.get("enabled", pkey == "direct")
    if not isinstance(enabled, bool):
        raise ValueError(f"server.profiles.{pkey}.enabled must be a boolean; aborted.")

    if side == "landing":
        if pkey == "forward":
            raw = prof_cfg.get("landing_stacks")
            label = "server.profiles.forward.landing_stacks"
        else:
            raw = (prof_cfg.get("landing") or {}).get("stacks")
            label = f"server.profiles.{pkey}.landing.stacks"
    else:
        raw = prof_cfg.get("stacks")
        label = f"server.profiles.{pkey}.stacks"

    stacks = set(validate_stacks_list(raw, label)) if raw is not None else default_stacks
    return enabled, stacks


def _resolve_client_stacks(client_cfg, pkey):
    default_stacks = set(
        validate_stacks_list(client_cfg.get("stacks", list(VALID_STACKS)), "client.stacks")
    )
    prof_cfg = client_cfg.get("profiles", {}).get(pkey, {"enabled": True})
    enabled = prof_cfg.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError(f"client.profiles.{pkey}.enabled must be a boolean; aborted.")
    raw = prof_cfg.get("stacks")
    stacks = set(validate_stacks_list(raw, f"client.profiles.{pkey}.stacks")) if raw is not None else default_stacks
    return enabled, stacks


def select_entries(catalog, scope, targets, config):
    if targets:
        selected = []
        seen = set()
        for raw in targets:
            norm = raw.strip().replace("\\", "/").lstrip("./")
            key = norm.lower()
            if key in ("client", "server"):
                matched = [e for e in catalog["entries"] if e["scope"] == key]
            elif key in catalog["aliases"]:
                matched = [catalog["aliases"][key]]
            else:
                raise ValueError(
                    f"Unknown target '{raw}'. Run with --list to see valid targets; aborted."
                )
            for item in matched:
                if item["rel_path"] not in seen:
                    seen.add(item["rel_path"])
                    selected.append(item)
        return selected

    if scope in ("all", "server"):
        validate_stacks_list(config["server"].get("stacks", list(VALID_STACKS)), "server.stacks")
    if scope in ("all", "client"):
        validate_stacks_list(config["client"].get("stacks", list(VALID_STACKS)), "client.stacks")

    selected = []
    for entry in catalog["entries"]:
        if scope != "all" and entry["scope"] != scope:
            continue
        if entry["kind"] == "server_profile":
            enabled, stacks = _resolve_server_stacks(config["server"], entry["profile"])
            if not enabled or entry["profile"]["stack"] not in stacks:
                continue
        elif entry["kind"] == "client_profile":
            pkey = entry["profile"]["profile_key"]
            enabled, stacks = _resolve_client_stacks(config["client"], pkey)
            if not enabled or entry["profile"]["stack"] not in stacks:
                continue
        selected.append(entry)
    return selected


def print_catalog(catalog):
    print("Supported protocols:")
    for proto, adapter in PROTOCOL_REGISTRY.items():
        print(f"  {proto:<16} [{adapter.transport_l4.upper()}] {adapter.description}")
    print("\nRender targets:")
    for entry in catalog["entries"]:
        print(f"  {entry['id']:<30} -> {entry['rel_path']:<44} {entry['description']}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Compile Mihomo client profiles and sing-box server configs from config.json."
    )
    parser.add_argument(
        "--only",
        choices=("all", "client", "server"),
        default="all",
        help="Target scope when -t is not set (default: all)",
    )
    parser.add_argument(
        "-t",
        "--target",
        action="append",
        default=[],
        help="Specific target id or output path to render (repeatable; see --list)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output directory (default: <repo>/dist, or <repo>/dist-example with --example)",
    )
    parser.add_argument(
        "-c",
        "--config",
        default=None,
        help="Config JSON/JSONC file (default: <repo>/config.json or config.jsonc)",
    )
    parser.add_argument(
        "-p",
        "--preview",
        action="store_true",
        help="Dry-run without writing files",
    )
    parser.add_argument(
        "--example",
        action="store_true",
        help="Render all protocols/topologies from config.example.json into dist-example/ with placeholders preserved",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List supported protocols and render targets",
    )
    parser.add_argument(
        "--guide",
        action="store_true",
        help="Print config.json field reference and profile scope mapping",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.guide:
        print(CONFIG_GUIDE.rstrip())
        return 0

    catalog = build_catalog(REPO_ROOT)

    if args.list:
        print_catalog(catalog)
        return 0

    config_arg = args.config
    targets_arg = list(args.target)
    if args.example:
        if not config_arg:
            config_arg = os.path.join(REPO_ROOT, "config.example.json")
        if not targets_arg:
            targets_arg = ["client", "server"] if args.only == "all" else [args.only]

    loaded_path, config, legacy_notice = load_config(REPO_ROOT, config_arg)
    if args.example:
        for ib in config["server"]["common"].get("inbounds", []):
            if isinstance(ib, dict):
                ib["enabled"] = True
        config = _apply_example_sentinels(config, loaded_path)

    selected = select_entries(catalog, args.only, targets_arg, config)
    if not selected:
        raise ValueError("No matching render targets selected; aborted.")

    need_client = any(e["scope"] == "client" for e in selected)
    need_server_direct = any(
        e["kind"] == "server_profile" and e["profile"]["role"] == "direct"
        for e in selected
    )
    need_forward_entry = any(
        e["kind"] == "server_profile" and e["profile"]["role"] == "forward"
        for e in selected
    )
    need_forward_landing = any(
        e["kind"] == "server_profile" and e["profile"]["role"] == "forward-landing"
        for e in selected
    )
    need_relay_entry = any(
        e["kind"] == "server_profile" and e["profile"]["role"] == "relay"
        for e in selected
    )
    need_relay_landing = any(
        e["kind"] == "server_profile" and e["profile"]["role"] == "relay-landing"
        for e in selected
    )
    need_tailscale_profile = any(
        e["kind"] == "client_profile" and e["profile"].get("tailscale_mode") == "native"
        for e in selected
    )

    enabled_inbounds = validate_config(
        config,
        need_client=need_client,
        need_server_direct=need_server_direct,
        need_forward_entry=need_forward_entry,
        need_forward_landing=need_forward_landing,
        need_relay_entry=need_relay_entry,
        need_relay_landing=need_relay_landing,
        need_tailscale_profile=need_tailscale_profile,
    )

    print(f"Loaded config: {os.path.abspath(loaded_path)}")
    if legacy_notice:
        sys.stderr.write(f"{legacy_notice}\n")

    default_out = os.path.join(REPO_ROOT, "dist-example" if args.example else "dist")
    out_base = os.path.abspath(args.output or default_out)
    rendered = {}
    client_filenames = []

    for entry in selected:
        kind = entry["kind"]
        if kind == "client_profile":
            text = render_client_profile(
                catalog["client_base"], entry["profile"], config, enabled_inbounds
            )
        elif kind == "client_nodes_yaml":
            text = render_nodes_yaml(config, enabled_inbounds)
        elif kind == "client_v2ray_nodes":
            text = render_v2ray_nodes(config, enabled_inbounds)
        elif kind == "server_profile":
            text = render_server_profile(
                catalog["server_base"], entry["profile"], config, enabled_inbounds
            )
        else:
            raise ValueError(f"Unsupported render entry kind: {kind}; aborted.")

        if PLACEHOLDER_RE.search(text):
            raise ValueError(f"Unresolved placeholder found while rendering {entry['rel_path']}; aborted.")

        if args.example:
            text = _restore_example_placeholders(text)
            if entry["filename"].endswith(".json"):
                json.loads(text)

        dst_path = os.path.join(out_base, *entry["rel_path"].split("/"))
        rendered[dst_path] = text
        if entry["scope"] == "client":
            client_filenames.append(entry["filename"])

    if client_filenames:
        uri_path = os.path.join(out_base, "client", "uri")
        rendered[uri_path] = "\n".join(
            sorted(name for name in set(client_filenames) if name != "uri")
        )

    active = []
    if need_client or need_server_direct or need_forward_entry or need_forward_landing or need_relay_entry:
        proto_summary = ", ".join(f"{n['name']}({n['type']})" for n in enabled_inbounds)
        active.append(f"inbounds={proto_summary}")
    if need_forward_entry or need_forward_landing:
        active.append("forward")
    if need_relay_entry:
        r_cfg = config["server"]["profiles"]["relay"]
        l_ib = r_cfg["landing"]["inbound"]
        r_def = str(r_cfg.get("route", DEFAULT_RELAY_ROUTE).get("default", "direct")).strip().lower()
        active.append(f"relay(default={r_def})->{l_ib['name']}({l_ib['type']})")
    elif need_relay_landing:
        l_ib = config["server"]["profiles"]["relay"]["landing"]["inbound"]
        active.append(f"relay-landing={l_ib['name']}({l_ib['type']})")
    if need_client:
        common_cfg = config["client"]["common"]
        if common_cfg["headscale"].get("enabled"):
            active.append("headscale")
        if common_cfg["adblock"].get("enabled"):
            active.append("adblock")
        if common_cfg["subscribes"].get("enabled") and common_cfg["subscribes"].get("urls"):
            active.append("proxy-providers")
        active.append(f"ruleset-proxy={resolve_ruleset_prefix(common_cfg) or '(direct)'}")

    feature_desc = f" [{'; '.join(active)}]" if active else ""
    scope_desc = "example" if args.example else ("target" if args.target else args.only)

    if args.preview:
        print(f"Preview ({scope_desc}): {len(rendered)} files{feature_desc}")
        for dst_path in sorted(rendered):
            print(dst_path)
        return 0

    for dst_path in sorted(rendered):
        atomic_write(dst_path, rendered[dst_path])

    print(f"Rendered {len(rendered)} files ({scope_desc}){feature_desc} -> {out_base}.")
    return 0


def run(argv=None):
    try:
        return main(argv)
    except Exception as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
