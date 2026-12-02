# -*- coding: utf-8 -*-
"""Reality SNI pass/fail gating, classification, scoring, and deduplication."""

from __future__ import annotations

from .catalog import (
    has_low_reputation_tld,
    is_academic_candidate,
    is_institutional_mirror,
    normalize_country,
    region_of_country,
)
from .probe import CandidateResult, SelfInfo


def classify_and_score(
    rec: CandidateResult,
    self_info: SelfInfo,
    allow_cdn: bool = False,
    min_cert_days: int = 15,
) -> CandidateResult:
    """Evaluate hard Reality gates and assign category + 0..100 suitability score."""
    reasons: list[str] = []

    if rec.error:
        reasons.append(rec.error)
    else:
        if not rec.tls13:
            reasons.append("no-tls1.3")
        if not rec.x25519:
            reasons.append("no-x25519")
        if rec.hrr:
            reasons.append("hello-retry-request")
        if not rec.cert_verified:
            reasons.append("cert-unverified")
        if rec.alpn != "h2":
            reasons.append(f"alpn={rec.alpn or 'none'}")
        if rec.cert_days_left < min_cert_days:
            reasons.append(f"cert-expiring({rec.cert_days_left}d)")
        if rec.cdn_signals and not allow_cdn:
            reasons.append("cdn:" + ",".join(rec.cdn_signals[:3]))
        if rec.http_code >= 400:
            reasons.append(f"http-{rec.http_code}")

    # Classify reputation / network proximity tier
    if rec.same_subnet or rec.same_asn:
        category = "subnet"
    elif is_academic_candidate(rec.domain, rec.org):
        category = "academic"
    elif is_institutional_mirror(rec.domain):
        category = "institutional"
    else:
        category = "community"

    rec.category = category
    rec.fail_reasons = reasons
    rec.passed = len(reasons) == 0

    if not rec.passed:
        rec.score = 0
        return rec

    # Composite score (0..100): RTT (40) + Locality (22) + Category (20) + HTTP (12) + Cert (6)
    score = 0

    # 1. Latency from VPS (most important active-probing timing fingerprint)
    rtt = rec.tcp_ms
    if rtt <= 5.0:
        score += 40
    elif rtt <= 10.0:
        score += 36
    elif rtt <= 15.0:
        score += 32
    elif rtt <= 25.0:
        score += 25
    elif rtt <= 40.0:
        score += 18
    elif rtt <= 70.0:
        score += 10
    elif rtt <= 120.0:
        score += 4

    # Extra penalty if TLS ServerHello significantly lags TCP RTT (slow backend/proxy)
    if rec.sh_ms > 0 and rec.tcp_ms > 0 and (rec.sh_ms - rec.tcp_ms) > 25.0:
        score -= 5

    # 2. Network / geographic locality relative to VPS
    self_cc = normalize_country(self_info.country)
    cand_cc = normalize_country(rec.country or rec.asn_country)
    if rec.same_subnet:
        score += 22
    elif rec.same_asn:
        score += 20
    elif self_cc and cand_cc == self_cc:
        score += 16
    elif self_cc and region_of_country(cand_cc) and region_of_country(cand_cc) == region_of_country(self_cc):
        score += 8

    # 3. Source & institutional legitimacy
    cat_bonus = {
        "academic": 20,
        "subnet": 16,
        "institutional": 15,
        "community": 6,
    }
    score += cat_bonus.get(category, 0)
    if has_low_reputation_tld(rec.domain):
        score -= 12

    # 4. HTTP response hygiene (what active probers receive on fallback)
    if rec.http_code == 200:
        score += 12
    elif 300 <= rec.http_code < 400:
        if rec.redirect_type == "same_host":
            score += 7
        else:
            score -= 8
    elif rec.http_code == 0:
        score += 2

    # 5. Certificate hygiene
    if rec.cert_days_left >= 60:
        score += 4
    elif rec.cert_days_left >= 30:
        score += 2
    if not rec.cert_wildcard:
        score += 2

    rec.score = max(0, min(100, score))
    return rec


def rank_and_dedupe(
    results: list[CandidateResult],
    dedupe_ip: bool = True,
) -> tuple[list[CandidateResult], list[CandidateResult]]:
    """Split into ranked passing list (optionally deduplicated by IP) and rejected list."""
    passed = [r for r in results if r.passed]
    rejected = [r for r in results if not r.passed]

    passed.sort(key=lambda r: (-r.score, r.tcp_ms, r.domain))
    rejected.sort(key=lambda r: (bool(r.error), r.tcp_ms if r.tcp_ms > 0 else 9999.0, r.domain))

    if dedupe_ip:
        deduped: list[CandidateResult] = []
        seen_ips: set[str] = set()
        for r in passed:
            if r.ip and r.ip in seen_ips:
                continue
            if r.ip:
                seen_ips.add(r.ip)
            deduped.append(r)
        passed = deduped

    return passed, rejected
