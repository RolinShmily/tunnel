# -*- coding: utf-8 -*-
"""Curated non-CDN mirror catalog, CDN/academic classifiers, and multi-source live directory fetchers."""

from __future__ import annotations

import concurrent.futures
import csv
import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ARCH_MIRROR_STATUS_URL = "https://archlinux.org/mirrors/status/json/"
GENTOO_MIRRORS_XML_URL = "https://api.gentoo.org/mirrors/distfiles.xml"
DEBIAN_MASTERLIST_URL = "https://mirror-master.debian.org/status/Mirrors.masterlist"
CRAN_MIRRORS_CSV_URL = "https://cran.r-project.org/CRAN_mirrors.csv"

# Empirically verified TLS 1.3 + X25519 (no HRR) + ALPN h2 + valid CA + non-CDN mirrors
# (offline fallback covering 28 countries/regions worldwide).
BUILTIN_MIRRORS: dict[str, tuple[str, ...]] = {
    # --- Europe ---
    "DE": (
        "mirror.hs-esslingen.de",
        "ftp-stud.hs-esslingen.de",
        "debian.tu-bs.de",
        "mirror.selfnet.de",
        "mirrors.xtom.de",
        "mirror.plusserver.com",
        "mirror.dogado.de",
        "mirror.kamp.de",
        "mirror.mk.de",
        "berlin.mirror.pkgbuild.com",
        "mirror.ubrco.de",
        "mirror.pseudoform.org",
    ),
    "CH": (
        "debian.ethz.ch",
        "mirror.metanet.ch",
        "mirror.init7.net",
        "mirror.ungleich.ch",
        "mirror.arch-linux.ch",
    ),
    "NL": (
        "mirrors.xtom.nl",
        "archlinux.mirror.liteserver.nl",
        "mirror.pixelhosting.nl",
    ),
    "FR": (
        "miroir.univ-lorraine.fr",
        "ftp.ec-m.fr",
        "mirror.ibcp.fr",
        "mirrors.ircam.fr",
        "mirror.its-tps.fr",
        "prism.viarezo.fr",
        "mirror.cyberbits.eu",
        "mirror.peeres-telecom.fr",
    ),
    "GB": (
        "london.mirror.pkgbuild.com",
        "mirrors.ukfast.co.uk",
        "mirrors.melbourne.co.uk",
        "mirror.lchost.net",
        "mirror.netweaver.uk",
    ),
    "SE": (
        "ftp.lysator.liu.se",
        "umea.mirror.pkgbuild.com",
        "ftp.ludd.ltu.se",
        "mirrors.glesys.net",
    ),
    "DK": (
        "mirrors.dotsrc.org",
        "mirror.it-privat.dk",
    ),
    "NO": (
        "mirror.archlinux.no",
        "archlinux.lysakermoen.com",
    ),
    "ES": (
        "softlibre.unizar.es",
        "repo.ifca.es",
        "mirror.raiolanetworks.com",
        "debian.redparra.com",
    ),
    "IT": (
        "ftp.linux.it",
        "debian.connesi.it",
        "archlinux.mirror.server24.net",
        "arch.mirror.hyperbit.it",
    ),
    "CZ": (
        "ftp.zcu.cz",
        "mirror.dkm.cz",
    ),
    "PL": (
        "warsaw.mirror.pkgbuild.com",
        "mirror.alldaydev.com",
    ),
    "BE": (
        "mirror.1ago.be",
        "mirror.unix-solutions.be",
    ),
    "AT": (
        "at.arch.mirror.kescher.at",
    ),
    "EE": (
        "mirrors.xtom.ee",
    ),
    "LV": (
        "ftp.linux.edu.lv",
    ),
    "BG": (
        "ftp.uni-sofia.bg",
    ),
    "SK": (
        "mirror.wheel.sk",
    ),
    # --- North America ---
    "US": (
        "mirrors.mit.edu",
        "archive.linux.duke.edu",
        "mirror.umd.edu",
        "mirrors.lug.mtu.edu",
        "mirror.arizona.edu",
        "mirrors.ocf.berkeley.edu",
        "mirrors.kernel.org",
        "losangeles.mirror.pkgbuild.com",
        "mirrors.xtom.com",
        "debian.mirror.constant.com",
        "mirror.givebytes.net",
    ),
    "CA": (
        "gentoo.iro.umontreal.ca",
        "mirror.quantum5.ca",
        "debian.mirror.rafal.ca",
        "archlinux-mirror.techticity.com",
    ),
    # --- Asia-Pacific ---
    "JP": (
        "ftp.yz.yamagata-u.ac.jp",
        "ftp.tsukuba.wide.ad.jp",
        "mirrors.xtom.jp",
        "mirror.rain.ne.jp",
        "ftp.maru.co.jp",
    ),
    "SG": (
        "singapore.mirror.pkgbuild.com",
        "mirror.jingk.ai",
        "mirror.freedif.org",
        "mirror.djvg.sg",
        "mirror.sg.gs",
    ),
    "HK": (
        "mirrors.xtom.hk",
        "mirror.xtom.com.hk",
    ),
    "TW": (
        "debian.ccns.ncku.edu.tw",
        "taipei.mirror.pkgbuild.com",
    ),
    "KR": (
        "mirror.navercorp.com",
        "mirror.distly.kr",
        "mirror.siwoo.org",
    ),
    "AU": (
        "mirror.aarnet.edu.au",
        "cran.csiro.au",
        "mirrors.xtom.au",
    ),
    "TH": (
        "mirror.kku.ac.th",
    ),
    "ID": (
        "mirror.unair.ac.id",
    ),
    # --- South America & Others ---
    "BR": (
        "mirror.uepg.br",
    ),
    "ZA": (
        "johannesburg.mirror.pkgbuild.com",
    ),
}

# Country code -> coarse region code for neighbor expansion when local VPS country has few mirrors.
COUNTRY_TO_REGION: dict[str, str] = {
    # Europe
    "DE": "EU", "NL": "EU", "FR": "EU", "GB": "EU", "UK": "EU", "CH": "EU",
    "AT": "EU", "BE": "EU", "LU": "EU", "SE": "EU", "FI": "EU", "NO": "EU",
    "DK": "EU", "CZ": "EU", "PL": "EU", "ES": "EU", "IT": "EU", "PT": "EU",
    "IE": "EU", "RO": "EU", "BG": "EU", "HU": "EU", "SK": "EU", "SI": "EU",
    "HR": "EU", "GR": "EU", "EE": "EU", "LV": "EU", "LT": "EU", "IS": "EU",
    "MD": "EU", "UA": "EU", "RS": "EU",
    # North America
    "US": "NA", "CA": "NA", "MX": "NA",
    # Asia-Pacific
    "JP": "AP", "SG": "AP", "HK": "AP", "KR": "AP", "TW": "AP", "AU": "AP",
    "NZ": "AP", "MY": "AP", "TH": "AP", "VN": "AP", "ID": "AP", "PH": "AP",
    "IN": "AP", "CN": "AP",
    # South America & Africa
    "BR": "SA", "CL": "SA", "AR": "SA", "CO": "SA", "EC": "SA",
    "ZA": "AF", "MA": "AF",
}

# Preferred neighbor countries ordered by typical IXP proximity.
NEIGHBOR_COUNTRIES: dict[str, tuple[str, ...]] = {
    "DE": ("DE", "NL", "CH", "FR", "AT", "CZ", "PL", "BE", "DK", "GB", "SE", "IT"),
    "NL": ("NL", "DE", "BE", "GB", "FR", "CH", "DK", "SE"),
    "GB": ("GB", "NL", "FR", "DE", "BE", "IE", "CH", "SE"),
    "FR": ("FR", "DE", "CH", "BE", "NL", "GB", "ES", "IT"),
    "CH": ("CH", "DE", "FR", "IT", "AT", "NL"),
    "AT": ("AT", "DE", "CH", "CZ", "SK", "IT", "NL"),
    "SE": ("SE", "DK", "NO", "FI", "EE", "DE", "NL"),
    "FI": ("FI", "SE", "EE", "NO", "LV", "DE", "NL"),
    "NO": ("NO", "SE", "DK", "NL", "DE", "GB"),
    "DK": ("DK", "SE", "DE", "NL", "NO", "GB"),
    "ES": ("ES", "FR", "PT", "IT", "DE", "GB"),
    "IT": ("IT", "CH", "DE", "FR", "AT", "ES"),
    "PL": ("PL", "DE", "CZ", "SK", "SE", "NL"),
    "CZ": ("CZ", "DE", "AT", "SK", "PL", "CH"),
    "JP": ("JP", "KR", "TW", "HK", "SG"),
    "SG": ("SG", "HK", "TW", "JP", "TH", "ID", "AU"),
    "HK": ("HK", "TW", "SG", "JP", "KR"),
    "KR": ("KR", "JP", "TW", "HK", "SG"),
    "TW": ("TW", "HK", "JP", "SG", "KR"),
    "AU": ("AU", "SG", "JP", "HK"),
    "US": ("US", "CA"),
    "CA": ("CA", "US"),
    "BR": ("BR", "CL", "US"),
}

# --- Multi-signal CDN detection rules ---

CDN_ASN_KEYWORDS = (
    "cloudflare", "fastly", "akamai", "cloudfront", "amazon-02", "amazon-aes",
    "incapsula", "imperva", "sucuri", "bunny", "gcore", "g-core", "edgecast",
    "edgio", "stackpath", "ddos-guard", "qrator", "limelight", "cachefly",
    "cdn77", "datacamp", "keycdn", "radware", "alibaba", "aliyun", "tencent",
    "baidu", "wangsu", "chinanetcenter", "quantil", "vercel", "netlify",
    "microsoft-corp-msn", "google",
)

CDN_HEADER_KEYS = (
    "cf-ray", "cf-cache-status", "cf-apo-via",
    "x-amz-cf-id", "x-amz-cf-pop",
    "x-fastly-request-id", "fastly-restarts",
    "x-akamai-transformed", "akamai-grn", "x-akamai-request-id",
    "x-sucuri-id", "x-iinfo",
    "x-cdn", "x-edge-location", "x-served-by", "x-cache-hits",
    "x-vercel-id", "x-nf-request-id",
    "cdn-pullzone", "cdn-requestid",
    "x-gcore-cache", "x-bunny-cache",
)

CDN_SERVER_KEYWORDS = (
    "cloudflare", "akamaighost", "amazons3", "cloudfront", "fastly",
    "bunnycdn", "gcore", "ddos-guard", "sucuri", "varnish", "vercel",
    "netlify", "tengine", "gws", "sffe", "envoy-edge",
)

CDN_VIA_KEYWORDS = (
    "varnish", "cloudflare", "fastly", "akamai", "cloudfront",
    "incapsula", "bunny", "gcore", "edgecast", "alibaba", "tencent", "google",
)

CDN_CNAME_KEYWORDS = (
    "cloudflare", "cloudfront.net", "fastly.net", "fastlylb.net",
    "akamaiedge.net", "akamai.net", "edgekey.net", "edgesuite.net",
    "akamaized.net", "b-cdn.net", "incapdns.net", "azureedge.net",
    "azurefd.net", "edgecastcdn.net", "stackpathdns.com", "gcdn.co",
    "cdn77.org", "hwcdn.net", "llnwd.net", "kunlun", "alikunlun",
    "qcloudcdn", "wscdns", "lxdns", "vercel-dns", "netlify",
    "cdn-perfprod.com",
)

# --- Academic / Research / Institutional classification ---

ACADEMIC_DOMAIN_SUFFIXES = (
    ".edu", ".edu.au", ".edu.cn", ".edu.hk", ".edu.sg", ".edu.tw", ".edu.pl",
    ".edu.br", ".edu.mx", ".edu.tr", ".edu.my", ".edu.vn", ".edu.in", ".edu.lv",
    ".ac.jp", ".ac.kr", ".ac.uk", ".ac.at", ".ac.nz", ".ac.za", ".ac.be",
    ".ac.il", ".ac.id", ".ac.th", ".ac.cr",
    ".ethz.ch", ".epfl.ch", ".switch.ch", ".utwente.nl", ".tudelft.nl",
    ".nluug.nl", ".liu.se", ".umu.se", ".ltu.se", ".funet.fi", ".cvut.cz",
    ".zcu.cz", ".cesnet.cz", ".dotsrc.org", ".unizar.es", ".ifca.es",
    ".wide.ad.jp", ".riken.jp", ".fau.de", ".rwth-aachen.de", ".gwdg.de",
    ".hs-esslingen.de", ".tu-bs.de", ".tu-ilmenau.de", ".tu-dresden.de",
    ".tu-chemnitz.de", ".uni-stuttgart.de", ".uni-mainz.de", ".uni-bayreuth.de",
    ".uni-hannover.de", ".uni-erlangen.de", ".fu-berlin.de", ".hadiko.de",
    ".agdsn.de", ".selfnet.de", ".uni-sofia.bg",
    ".univ-lorraine.fr", ".ec-m.fr", ".its-tps.fr", ".viarezo.fr",
    ".ircam.fr", ".ibcp.fr", ".lip6.fr", ".cnrs.fr",
    ".umontreal.ca", ".uwaterloo.ca", ".dal.ca", ".ucalgary.ca",
    ".aarnet.edu.au", ".csiro.au", ".osuosl.org", ".uepg.br",
)

ACADEMIC_ORG_KEYWORDS = (
    "university", "universitaet", "universitat", "universite", "universidad",
    "universidade", "universitas", "institute", "college", "academic",
    "research", "education", "hochschule", "ministry of university",
    "dfn", "belwue", "renater", "switch", "surf", "wide", "sinet", "aarnet",
    "csiro", "janet", "cesnet", "sunet", "funet", "canarie", "internet2",
    "liunet", "ltunet", "fsknet", "risq", "rediris", "tanet", "lanet",
    "mit-gateways", "ucb", "umdnet", "duke-interchange", "georgia-tech",
    "michigantech", "rlp-net", "rwth", "kaist", "riken", "jaist", "nchc",
    "pionier", "garr", "belnet", "uninett", "samfundet", "viarezo", "cnrst",
)

INSTITUTIONAL_MIRROR_DOMAINS = (
    "kernel.org", "xtom.de", "xtom.nl", "xtom.com", "xtom.jp", "xtom.hk",
    "xtom.com.hk", "xtom.au", "xtom.ee", "init7.net", "metanet.ch",
    "dogado.de", "kamp.de", "mk.de", "plusserver.com", "ukfast.co.uk",
    "melbourne.co.uk", "navercorp.com", "kakao.com", "leaseweb.net",
    "hetzner.com", "scaleway.com", "cyberbits.eu", "netcologne.de",
    "pkgbuild.com", "alwyzon.net", "ungleich.ch", "fcix.net", "sonic.net",
    "mirrorservice.org", "glesys.net", "linux.it", "liteserver.nl",
    "constant.com", "rain.ne.jp", "freedif.org",
)

# Small hobby/throwaway TLDs or known CDN benchmark domains excluded from live directories.
LOW_REPUTATION_TLDS = (
    ".xyz", ".top", ".sbs", ".bond", ".party", ".click", ".buzz", ".monster",
    ".icu", ".cyou", ".cfd", ".lol", ".fun", ".pics", ".tk", ".ml", ".ga", ".cf",
)

EXCLUDED_HOST_SUBSTRINGS = (
    "cdn-perfprod.com",
)

_DOMAIN_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")


def normalize_country(cc: str) -> str:
    val = (cc or "").strip().upper()
    if val == "UK":
        return "GB"
    return val


def region_of_country(cc: str) -> str:
    return COUNTRY_TO_REGION.get(normalize_country(cc), "")


def target_countries_for(country_code: str, region_override: str = "") -> list[str]:
    """Return ordered list of country codes to query for mirrors."""
    reg = (region_override or "").strip().upper()
    if reg == "ALL":
        return sorted(BUILTIN_MIRRORS.keys())
    if reg in ("EU", "NA", "AP", "SA", "AF"):
        return sorted(cc for cc, r in COUNTRY_TO_REGION.items() if r == reg and cc != "CN")
    if len(reg) == 2:
        cc = normalize_country(reg)
        return list(NEIGHBOR_COUNTRIES.get(cc, (cc,)))

    cc = normalize_country(country_code)
    if cc in NEIGHBOR_COUNTRIES:
        return list(NEIGHBOR_COUNTRIES[cc])
    derived_reg = region_of_country(cc)
    if derived_reg:
        ordered = [cc] if cc and cc != "CN" else []
        for other in sorted(c for c, r in COUNTRY_TO_REGION.items() if r == derived_reg and c != "CN"):
            if other not in ordered:
                ordered.append(other)
        return ordered
    return ["DE", "NL", "CH", "FR", "GB", "US", "JP", "SG", "HK"]


def is_academic_candidate(domain: str, asn_org: str = "") -> bool:
    dom = domain.lower().strip(".")
    for suffix in ACADEMIC_DOMAIN_SUFFIXES:
        if dom.endswith(suffix):
            return True
    if any(tok in dom for tok in (".uni-", ".tu-", ".hs-", ".fh-", ".ac.", ".edu.")):
        return True
    org_l = (asn_org or "").lower()
    return any(kw.lower() in org_l for kw in ACADEMIC_ORG_KEYWORDS)


def is_institutional_mirror(domain: str) -> bool:
    dom = domain.lower().strip(".")
    return any(dom == root or dom.endswith("." + root) for root in INSTITUTIONAL_MIRROR_DOMAINS)


def has_low_reputation_tld(domain: str) -> bool:
    dom = domain.lower().strip(".")
    return any(dom.endswith(tld) for tld in LOW_REPUTATION_TLDS)


def _is_usable_mirror_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if not h or not _DOMAIN_RE.fullmatch(h):
        return False
    if has_low_reputation_tld(h):
        return False
    if any(bad in h for bad in EXCLUDED_HOST_SUBSTRINGS):
        return False
    return True


def _http_get_text(url: str, timeout: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "tunnel-reality-sni/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fetch_arch_feed(timeout: float = 8.0) -> list[tuple[str, str, str, float]]:
    """Return [(cc, host, 'arch', sort_metric), ...] from Arch Linux official mirror JSON."""
    data = json.loads(_http_get_text(ARCH_MIRROR_STATUS_URL, timeout=timeout))
    out: list[tuple[str, str, str, float]] = []
    for item in data.get("urls", []):
        if not isinstance(item, dict):
            continue
        if item.get("protocol") != "https" or not item.get("active"):
            continue
        cc = normalize_country(str(item.get("country_code", "")))
        host = (urllib.parse.urlsplit(str(item.get("url", ""))).hostname or "").strip().lower()
        if cc and cc != "CN" and _is_usable_mirror_host(host):
            raw_score = item.get("score")
            metric = float(raw_score) if isinstance(raw_score, (int, float)) else 999.0
            out.append((cc, host, "arch", metric))
    return out


def _fetch_gentoo_feed(timeout: float = 8.0) -> list[tuple[str, str, str, float]]:
    """Return [(cc, host, 'gentoo', sort_metric), ...] from Gentoo official mirror XML."""
    root = ET.fromstring(_http_get_text(GENTOO_MIRRORS_XML_URL, timeout=timeout))
    out: list[tuple[str, str, str, float]] = []
    for mg in root.findall(".//mirrorgroup"):
        cc = normalize_country(mg.attrib.get("country", ""))
        if not cc or cc == "CN":
            continue
        for mirror in mg.findall("mirror"):
            for uri in mirror.findall("uri"):
                raw = (uri.text or "").strip()
                if (uri.attrib.get("protocol") or "").lower() == "https" or raw.startswith("https://"):
                    host = (urllib.parse.urlsplit(raw).hostname or "").strip().lower()
                    if _is_usable_mirror_host(host):
                        out.append((cc, host, "gentoo", 10.0))
    return out


def _fetch_debian_feed(timeout: float = 8.0) -> list[tuple[str, str, str, float]]:
    """Return [(cc, host, 'debian', sort_metric), ...] from Debian official Mirrors.masterlist."""
    text = _http_get_text(DEBIAN_MASTERLIST_URL, timeout=timeout)
    out: list[tuple[str, str, str, float]] = []
    for block in text.split("\n\n"):
        site = ""
        cc = ""
        for line in block.splitlines():
            if line.startswith("Site:"):
                site = line.split(":", 1)[1].strip().lower()
            elif line.startswith("Country:"):
                val = line.split(":", 1)[1].strip()
                cc = normalize_country(val.split()[0] if val else "")
        if cc and cc != "CN" and _is_usable_mirror_host(site):
            out.append((cc, site, "debian", 20.0))
    return out


def _fetch_cran_feed(timeout: float = 8.0) -> list[tuple[str, str, str, float]]:
    """Return [(cc, host, 'cran', sort_metric), ...] from CRAN official university mirror CSV."""
    text = _http_get_text(CRAN_MIRRORS_CSV_URL, timeout=timeout)
    out: list[tuple[str, str, str, float]] = []
    for row in csv.DictReader(io.StringIO(text)):
        url = (row.get("URL") or "").strip()
        if not url.startswith("https://"):
            continue
        cc = normalize_country(row.get("CountryCode") or "")
        host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
        if cc and cc != "CN" and _is_usable_mirror_host(host):
            # CRAN mirrors are heavily academic; prefer them slightly ahead of generic mirrors
            out.append((cc, host, "cran", 5.0))
    return out


def fetch_live_mirrors(
    countries: list[str],
    include_all: bool = False,
    max_per_country: int = 35,
    timeout: float = 8.0,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Concurrently fetch active HTTPS mirrors from Arch, Gentoo, Debian, and CRAN directories."""
    feeds = (
        ("arch", _fetch_arch_feed),
        ("gentoo", _fetch_gentoo_feed),
        ("debian", _fetch_debian_feed),
        ("cran", _fetch_cran_feed),
    )
    allowed = {normalize_country(c) for c in countries}
    allowed.discard("CN")

    raw_items: list[tuple[str, str, str, float]] = []
    warnings: list[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(feeds)) as ex:
        futs = {ex.submit(fn, timeout): name for name, fn in feeds}
        for fut, name in futs.items():
            try:
                raw_items.extend(fut.result())
            except (OSError, urllib.error.URLError, ValueError, ET.ParseError) as exc:
                warnings.append(f"live feed '{name}' unavailable ({exc})")

    if not raw_items:
        return [], warnings

    # Deduplicate by hostname, keeping the best tier / metric per host
    best_by_host: dict[str, tuple[int, float, str, str]] = {}
    for cc, host, src, metric in raw_items:
        if not include_all and cc not in allowed:
            continue
        tier = 0 if is_academic_candidate(host) else (1 if is_institutional_mirror(host) else 2)
        prev = best_by_host.get(host)
        if prev is None or (tier, metric) < (prev[0], prev[1]):
            best_by_host[host] = (tier, metric, cc, src)

    grouped: dict[str, list[tuple[int, float, str, str]]] = {}
    for host, (tier, metric, cc, src) in best_by_host.items():
        grouped.setdefault(cc, []).append((tier, metric, host, src))

    results: list[tuple[str, str, str]] = []
    country_order = list(countries) if not include_all else sorted(grouped.keys())
    for cc in country_order:
        norm_cc = normalize_country(cc)
        items = sorted(grouped.get(norm_cc, ()))
        for _, _, host, src in items[:max_per_country]:
            results.append((norm_cc, host, src))
    return results, warnings


def build_candidate_list(
    country_code: str,
    region_override: str = "",
    offline: bool = False,
    max_total: int = 100,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Assemble prioritized (country_code, domain, source) list for probing."""
    countries = target_countries_for(country_code, region_override=region_override)
    include_all = (region_override or "").strip().upper() == "ALL"

    candidates: list[tuple[str, str, str]] = []
    seen: set[str] = set()

    # 1. Always include empirically verified built-in mirrors for target countries first
    for cc in countries:
        norm_cc = normalize_country(cc)
        for host in BUILTIN_MIRRORS.get(norm_cc, ()):
            h = host.lower()
            if h not in seen:
                seen.add(h)
                candidates.append((norm_cc, h, "builtin"))

    # 2. Supplement concurrently from Arch / Gentoo / Debian / CRAN live directories unless --offline
    warnings: list[str] = []
    if not offline:
        live_items, warnings = fetch_live_mirrors(
            countries,
            include_all=include_all,
            max_per_country=30 if not include_all else 8,
        )
        primary_cc = normalize_country(country_code) if not region_override else (countries[0] if countries else "")
        for cc, host, src in live_items:
            if host in seen:
                continue
            if len(candidates) >= max_total:
                break
            # For neighbor countries (not primary country), prioritize academic/institutional mirrors
            if not include_all and primary_cc and cc != primary_cc:
                if not (is_academic_candidate(host) or is_institutional_mirror(host)):
                    continue
            seen.add(host)
            candidates.append((cc, host, src))

    return candidates, warnings
