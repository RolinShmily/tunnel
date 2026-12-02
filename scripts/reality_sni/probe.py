# -*- coding: utf-8 -*-
"""Pure-Python network probes for Reality SNI discovery and auditing (stdlib only)."""

from __future__ import annotations

import concurrent.futures
import datetime
import ipaddress
import json
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field

from .catalog import (
    CDN_ASN_KEYWORDS,
    CDN_CNAME_KEYWORDS,
    CDN_HEADER_KEYS,
    CDN_SERVER_KEYWORDS,
    CDN_VIA_KEYWORDS,
    normalize_country,
)

# RFC 8446 Section 4.1.3 HelloRetryRequest sentinel random (SHA-256 of "HelloRetryRequest")
HRR_MAGIC = bytes.fromhex("cf21ad74e59a6111be1d8c021e65b891c2a211167abb8c5e079e09e2c8a8339c")

_ASN_LOCK = threading.Lock()
_ASN_CACHE: dict[str, tuple[str, str, str]] = {}  # ip -> (asn, org, cc)


@dataclass
class SelfInfo:
    ip: str = ""
    asn: str = ""
    org: str = ""
    country: str = ""
    city: str = ""
    subnet_24: str = ""


@dataclass
class CandidateResult:
    domain: str
    source: str
    country: str = ""
    ip: str = ""
    ip_count: int = 0
    asn: str = ""
    org: str = ""
    asn_country: str = ""
    cnames: list[str] = field(default_factory=list)
    tcp_ms: float = 0.0
    sh_ms: float = 0.0
    tls13: bool = False
    x25519: bool = False
    hrr: bool = False
    alpn: str = ""
    cipher: str = ""
    cert_verified: bool = False
    cert_days_left: int = 0
    cert_issuer: str = ""
    cert_wildcard: bool = False
    http_code: int = 0
    location: str = ""
    redirect_type: str = "none"  # none | same_host | cross_host
    server_header: str = ""
    cdn_signals: list[str] = field(default_factory=list)
    same_subnet: bool = False
    same_asn: bool = False
    error: str = ""
    # Populated by scoring.py
    passed: bool = False
    fail_reasons: list[str] = field(default_factory=list)
    category: str = ""
    score: int = 0
    local_ok: bool | None = None
    local_ms: float = 0.0
    local_err: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SubnetScanStats:
    cidr: str = ""
    open_443: int = 0
    verified_neighbors: int = 0
    filtered_spoof_or_mismatch: int = 0
    filtered_other: int = 0


# ---------------------------------------------------------------------------
# Pure-Python minimal RFC 1035 UDP DNS client (zero dependency on dig)
# ---------------------------------------------------------------------------

def _detect_nameservers() -> list[str]:
    servers: list[str] = []
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s.startswith("nameserver "):
                    parts = s.split()
                    if len(parts) >= 2:
                        try:
                            ip = ipaddress.ip_address(parts[1])
                            if ip.version == 4 and not ip.is_loopback:
                                servers.append(str(ip))
                            elif ip.version == 4 and str(ip) not in servers:
                                servers.append(str(ip))
                        except ValueError:
                            continue
    except OSError:
        pass
    for fallback in ("1.1.1.1", "8.8.8.8"):
        if fallback not in servers:
            servers.append(fallback)
    return servers


_NAMESERVERS = _detect_nameservers()


def _encode_dns_name(name: str) -> bytes:
    labels = [p for p in name.strip(".").split(".") if p]
    return b"".join(struct.pack("!B", len(p)) + p.encode("ascii") for p in labels) + b"\x00"


def _decode_dns_name(buf: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_next = offset
    seen: set[int] = set()
    while offset < len(buf) and offset not in seen:
        seen.add(offset)
        length = buf[offset]
        if length == 0:
            if not jumped:
                orig_next = offset + 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(buf):
                break
            if not jumped:
                orig_next = offset + 2
                jumped = True
            offset = ((length & 0x3F) << 8) | buf[offset + 1]
        else:
            offset += 1
            labels.append(buf[offset:offset + length].decode("ascii", errors="replace"))
            offset += length
    return ".".join(labels), orig_next


def dns_query_raw(name: str, qtype: int, timeout: float = 2.0) -> list[str]:
    """Minimal UDP DNS query. qtype: 1=A, 5=CNAME, 16=TXT, 28=AAAA."""
    try:
        qname = _encode_dns_name(name)
    except UnicodeEncodeError:
        return []
    txid = os.urandom(2)
    pkt = txid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", qtype, 1)

    data = b""
    for ns in _NAMESERVERS[:2]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            sock.sendto(pkt, (ns, 53))
            data, _ = sock.recvfrom(4096)
            if len(data) >= 12 and data[:2] == txid:
                break
        except OSError:
            data = b""
        finally:
            sock.close()

    if len(data) < 12 or data[:2] != txid:
        return []

    _, _, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", data[:12])
    off = 12
    for _ in range(qdcount):
        _, off = _decode_dns_name(data, off)
        off += 4

    records: list[str] = []
    for _ in range(ancount):
        if off >= len(data):
            break
        _, off = _decode_dns_name(data, off)
        if off + 10 > len(data):
            break
        rtype, _, _, rdlen = struct.unpack("!HHIH", data[off:off + 10])
        off += 10
        end = off + rdlen
        if end > len(data):
            break
        if rtype == qtype:
            if qtype == 1 and rdlen == 4:
                records.append(socket.inet_ntoa(data[off:end]))
            elif qtype == 28 and rdlen == 16:
                records.append(socket.inet_ntop(socket.AF_INET6, data[off:end]))
            elif qtype == 5:
                cname, _ = _decode_dns_name(data, off)
                if cname:
                    records.append(cname.rstrip(".").lower())
            elif qtype == 16:
                pos = off
                parts: list[str] = []
                while pos < end:
                    slen = data[pos]
                    pos += 1
                    parts.append(data[pos:pos + slen].decode("utf-8", errors="replace"))
                    pos += slen
                records.append("".join(parts))
        off = end
    return records


def resolve_cname_chain(domain: str, max_hops: int = 4) -> list[str]:
    chain: list[str] = []
    cur = domain.strip(".").lower()
    seen = {cur}
    for _ in range(max_hops):
        cnames = dns_query_raw(cur, 5)
        if not cnames:
            break
        nxt = cnames[0].strip(".").lower()
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        chain.append(nxt)
        cur = nxt
    return chain


def resolve_ipv4(domain: str) -> list[str]:
    ips = dns_query_raw(domain, 1)
    if ips:
        return ips
    try:
        infos = socket.getaddrinfo(domain, 443, socket.AF_INET, socket.SOCK_STREAM)
        return sorted({str(info[4][0]) for info in infos})
    except OSError:
        return []


def lookup_asn(ip_str: str) -> tuple[str, str, str]:
    """Lookup (ASN, Org, CountryCode) via Team Cymru DNS TXT (zero API key)."""
    with _ASN_LOCK:
        cached = _ASN_CACHE.get(ip_str)
    if cached is not None:
        return cached

    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return "", "", ""

    if ip.version == 4:
        rev = ".".join(reversed(ip_str.split(".")))
        txts = dns_query_raw(f"{rev}.origin.asn.cymru.com", 16)
    else:
        nibbles = ".".join(reversed(ip.exploded.replace(":", "")))
        txts = dns_query_raw(f"{nibbles}.origin6.asn.cymru.com", 16)

    asn, org, cc = "", "", ""
    if txts:
        parts = [p.strip() for p in txts[0].split("|")]
        if parts and parts[0]:
            num = parts[0].split()[0]
            if num.isdigit():
                asn = f"AS{num}"
        if len(parts) >= 3:
            cc = normalize_country(parts[2])
        if asn:
            org_txts = dns_query_raw(f"{asn}.asn.cymru.com", 16)
            if org_txts:
                oparts = [p.strip() for p in org_txts[0].split("|")]
                if len(oparts) >= 5:
                    org = oparts[4]
                if not cc and len(oparts) >= 2:
                    cc = normalize_country(oparts[1])

    res = (asn, org, cc)
    with _ASN_LOCK:
        _ASN_CACHE[ip_str] = res
    return res


def detect_self_info(timeout: float = 5.0) -> SelfInfo:
    """Detect current host public IPv4, ASN/Org, country, city, and /24 CIDR."""
    info = SelfInfo()
    for url in ("https://ipinfo.io/json", "https://api.ipify.org?format=json"):
        req = urllib.request.Request(url, headers={"User-Agent": "tunnel-reality-sni/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except (OSError, urllib.error.URLError, ValueError):
            continue
        ip = str(data.get("ip", "")).strip()
        if ip:
            try:
                ip_obj = ipaddress.ip_address(ip)
                if ip_obj.version == 4:
                    info.ip = ip
                    info.country = normalize_country(str(data.get("country", "")))
                    info.city = str(data.get("city", "")).strip()
                    raw_org = str(data.get("org", "")).strip()
                    if raw_org.startswith("AS"):
                        parts = raw_org.split(None, 1)
                        info.asn = parts[0]
                        info.org = parts[1] if len(parts) > 1 else ""
                    break
            except ValueError:
                continue

    if info.ip:
        asn, org, cc = lookup_asn(info.ip)
        if not info.asn:
            info.asn = asn
        if not info.org:
            info.org = org
        if not info.country:
            info.country = cc
        net = ipaddress.ip_network(f"{info.ip}/24", strict=False)
        info.subnet_24 = str(net)
    return info


# ---------------------------------------------------------------------------
# Pure-Python ASN.1 DER X.509 SAN / CN parser (for neighbor scan without openssl)
# ---------------------------------------------------------------------------

def _read_der_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    if pos >= len(data):
        raise ValueError("EOF")
    tag = data[pos]
    pos += 1
    if pos >= len(data):
        raise ValueError("EOF len")
    length = data[pos]
    pos += 1
    if length & 0x80:
        nbytes = length & 0x7F
        if nbytes == 0 or pos + nbytes > len(data):
            raise ValueError("bad len")
        length = int.from_bytes(data[pos:pos + nbytes], "big")
        pos += nbytes
    end = pos + length
    if end > len(data):
        raise ValueError("truncated")
    return tag, data[pos:end], end


def extract_dns_names_from_der(der: bytes) -> list[str]:
    """Extract SAN dNSName entries (OID 2.5.29.17) from a DER-encoded X.509 cert."""
    if not der:
        return []
    san_oid = b"\x55\x1d\x11"  # 2.5.29.17
    cn_oid = b"\x55\x04\x03"   # 2.5.4.3
    dns_names: list[str] = []
    cn_names: list[str] = []

    def walk(buf: bytes) -> None:
        pos = 0
        while pos < len(buf):
            try:
                tag, val, nxt = _read_der_tlv(buf, pos)
            except ValueError:
                break
            pos = nxt
            if tag == 0x30:  # SEQUENCE
                # Check if this SEQUENCE is Extension { extnID == 2.5.29.17, [critical], extnValue }
                try:
                    t1, v1, p1 = _read_der_tlv(val, 0)
                    if t1 == 0x06 and v1 == san_oid:
                        t2, v2, p2 = _read_der_tlv(val, p1)
                        if t2 == 0x01:  # optional critical BOOLEAN
                            t2, v2, p2 = _read_der_tlv(val, p2)
                        if t2 == 0x04:  # OCTET STRING wrapping GeneralNames SEQUENCE
                            st, sv, _ = _read_der_tlv(v2, 0)
                            if st == 0x30:
                                sp = 0
                                while sp < len(sv):
                                    gt, gv, sp = _read_der_tlv(sv, sp)
                                    if gt == 0x82:  # dNSName [2] IA5String
                                        name = gv.decode("ascii", errors="ignore").strip().lower()
                                        if name and name not in dns_names:
                                            dns_names.append(name)
                        continue
                    if t1 == 0x06 and v1 == cn_oid:
                        t2, v2, _ = _read_der_tlv(val, p1)
                        if t2 in (0x0C, 0x13, 0x16):
                            cn = v2.decode("utf-8", errors="ignore").strip().lower()
                            if cn and "." in cn and cn not in cn_names:
                                cn_names.append(cn)
                        continue
                except ValueError:
                    pass
                walk(val)
            elif (tag & 0x20) != 0:  # other constructed tags (SET, context-specific [0]..[3])
                walk(val)

    walk(der)
    return dns_names if dns_names else cn_names


# ---------------------------------------------------------------------------
# Pure-Python RFC 8446 TLS 1.3 X25519 + HRR probe
# ---------------------------------------------------------------------------

def _tls_ext(ext_type: int, payload: bytes) -> bytes:
    return struct.pack("!HH", ext_type, len(payload)) + payload


def build_tls13_x25519_client_hello(sni: str) -> bytes:
    sni_b = sni.encode("ascii")
    sni_entry = struct.pack("!BH", 0, len(sni_b)) + sni_b
    exts = (
        _tls_ext(0x0000, struct.pack("!H", len(sni_entry)) + sni_entry)
        # supported_versions: TLS 1.3 (0x0304) only
        + _tls_ext(0x002B, struct.pack("!BH", 2, 0x0304))
        # supported_groups: x25519 (0x001d), secp256r1 (0x0017)
        + _tls_ext(0x000A, struct.pack("!HHH", 4, 0x001D, 0x0017))
        # key_share: x25519 (0x001d) with 32 random bytes
        + _tls_ext(0x0033, struct.pack("!HHH", 36, 0x001D, 32) + os.urandom(32))
        # signature_algorithms: full modern browser set
        + _tls_ext(
            0x000D,
            struct.pack(
                "!H12H", 24,
                0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501,
                0x0806, 0x0601, 0x0603, 0x0807, 0x0808, 0x0201,
            ),
        )
        # ALPN: h2, http/1.1
        + _tls_ext(0x0010, struct.pack("!H", 12) + b"\x02h2\x08http/1.1")
    )
    ciphers = struct.pack("!HHH", 0x1301, 0x1302, 0x1303)
    sid = os.urandom(32)
    body = (
        struct.pack("!H", 0x0303)
        + os.urandom(32)
        + struct.pack("!B", len(sid)) + sid
        + struct.pack("!H", len(ciphers)) + ciphers
        + b"\x01\x00"
        + struct.pack("!H", len(exts)) + exts
    )
    hs = struct.pack("!B", 0x01) + struct.pack("!I", len(body))[1:] + body
    return struct.pack("!BHH", 0x16, 0x0301, len(hs)) + hs


def probe_tls13_x25519(ip: str, sni: str, timeout: float = 3.0) -> tuple[bool, bool, bool, float, float, str]:
    """Send raw TLS 1.3 ClientHello with X25519 key_share.

    Returns (tls13, x25519, hrr, tcp_ms, sh_ms, err).
    """
    t0 = time.monotonic()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((ip, 443))
        tcp_ms = (time.monotonic() - t0) * 1000.0
        t1 = time.monotonic()
        sock.sendall(build_tls13_x25519_client_hello(sni))
        hdr = b""
        while len(hdr) < 5:
            chunk = sock.recv(5 - len(hdr))
            if not chunk:
                return False, False, False, tcp_ms, 0.0, "eof"
            hdr += chunk
        rec_type, _, rec_len = struct.unpack("!BHH", hdr)
        payload = b""
        while len(payload) < rec_len:
            chunk = sock.recv(rec_len - len(payload))
            if not chunk:
                break
            payload += chunk
        sh_ms = (time.monotonic() - t1) * 1000.0
    except OSError as exc:
        return False, False, False, 0.0, 0.0, str(exc)[:60]
    finally:
        sock.close()

    if rec_type == 0x15:
        code = payload[1] if len(payload) >= 2 else -1
        return False, False, False, tcp_ms, sh_ms, f"tls-alert:{code}"
    if rec_type != 0x16 or len(payload) < 42 or payload[0] != 0x02:
        return False, False, False, tcp_ms, sh_ms, "not-server-hello"

    is_hrr = payload[6:38] == HRR_MAGIC
    sid_len = payload[38]
    pos = 39 + sid_len + 3  # cipher(2) + compression(1)
    if pos + 2 > len(payload):
        return False, False, is_hrr, tcp_ms, sh_ms, "short-server-hello"
    ext_len = struct.unpack("!H", payload[pos:pos + 2])[0]
    pos += 2
    end = min(len(payload), pos + ext_len)

    is_tls13 = False
    is_x25519 = False
    while pos + 4 <= end:
        et, el = struct.unpack("!HH", payload[pos:pos + 4])
        pos += 4
        eb = payload[pos:pos + el]
        pos += el
        if et == 0x002B and el == 2 and struct.unpack("!H", eb)[0] == 0x0304:
            is_tls13 = True
        elif et == 0x0033 and el >= 2 and struct.unpack("!H", eb[:2])[0] == 0x001D:
            is_x25519 = True
    return is_tls13, is_x25519, is_hrr, tcp_ms, sh_ms, ""


def _parse_redirect_type(domain: str, location: str) -> str:
    if not location:
        return "none"
    if location.startswith("/"):
        return "same_host"
    parsed = urllib.parse.urlsplit(location)
    loc_host = (parsed.hostname or "").strip().lower()
    if not loc_host:
        return "same_host"
    dom = domain.strip().lower()
    if loc_host == dom or loc_host == f"www.{dom}":
        return "same_host"
    return "cross_host"


def _detect_cdn_signals(
    asn_org: str,
    cnames: list[str],
    headers: dict[str, str],
) -> list[str]:
    signals: list[str] = []
    for key in CDN_HEADER_KEYS:
        if key in headers:
            signals.append(f"hdr:{key}")
    server_l = headers.get("server", "").lower()
    for kw in CDN_SERVER_KEYWORDS:
        if kw in server_l:
            signals.append(f"srv:{kw}")
    via_l = headers.get("via", "").lower()
    for kw in CDN_VIA_KEYWORDS:
        if kw in via_l:
            signals.append(f"via:{kw}")
    org_l = (asn_org or "").lower()
    for kw in CDN_ASN_KEYWORDS:
        if kw in org_l:
            signals.append(f"asn:{kw}")
    for cn in cnames:
        cn_l = cn.lower()
        for kw in CDN_CNAME_KEYWORDS:
            if kw in cn_l:
                signals.append(f"cname:{kw}")
    return sorted(set(signals))


def audit_candidate(
    domain: str,
    source: str,
    country: str,
    self_info: SelfInfo,
    timeout: float = 3.5,
    expected_ip: str = "",
) -> CandidateResult:
    """Run complete Reality SNI audit on a single candidate domain."""
    rec = CandidateResult(domain=domain.strip().lower(), source=source, country=normalize_country(country))
    rec.cnames = resolve_cname_chain(rec.domain)
    a_recs = resolve_ipv4(rec.domain)
    if not a_recs:
        rec.error = "dns-no-a"
        return rec
    rec.ip_count = len(a_recs)
    rec.ip = expected_ip if (expected_ip and expected_ip in a_recs) else a_recs[0]

    asn, org, asn_cc = lookup_asn(rec.ip)
    rec.asn = asn
    rec.org = org
    rec.asn_country = asn_cc
    if not rec.country and asn_cc:
        rec.country = asn_cc
    if self_info.asn and asn and asn == self_info.asn:
        rec.same_asn = True
    if self_info.subnet_24:
        try:
            if ipaddress.ip_address(rec.ip) in ipaddress.ip_network(self_info.subnet_24, strict=False):
                rec.same_subnet = True
        except ValueError:
            pass

    # 1. Raw TLS 1.3 + X25519 + HRR probe (2 runs -> stable min RTT)
    t13, x25, hrr, tcp_ms, sh_ms, err = probe_tls13_x25519(rec.ip, rec.domain, timeout=timeout)
    if err:
        rec.error = err
        return rec
    _, _, _, tcp_ms2, sh_ms2, err2 = probe_tls13_x25519(rec.ip, rec.domain, timeout=timeout)
    if not err2:
        tcp_ms = min(tcp_ms, tcp_ms2)
        sh_ms = min(sh_ms, sh_ms2)

    rec.tls13 = t13
    rec.x25519 = x25
    rec.hrr = hrr
    rec.tcp_ms = round(tcp_ms, 1)
    rec.sh_ms = round(sh_ms, 1)
    if not t13:
        rec.error = "no-tls1.3"
        return rec

    # 2. Full CA chain & hostname verification + ALPN h2 check
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(["h2", "http/1.1"])
    try:
        with socket.create_connection((rec.ip, 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=rec.domain) as ssock:
                rec.alpn = ssock.selected_alpn_protocol() or "none"
                cipher = ssock.cipher()
                rec.cipher = cipher[0] if cipher else ""
                cert = ssock.getpeercert() or {}
                na = cert.get("notAfter", "")
                if na:
                    dt = datetime.datetime.strptime(na, "%b %d %H:%M:%S %Y %Z").replace(
                        tzinfo=datetime.timezone.utc
                    )
                    rec.cert_days_left = (dt - datetime.datetime.now(datetime.timezone.utc)).days
                iss = dict(x[0] for x in cert.get("issuer", ()))
                rec.cert_issuer = iss.get("organizationName", iss.get("commonName", ""))
                sans = [v.lower() for k, v in cert.get("subjectAltName", ()) if k == "DNS"]
                rec.cert_wildcard = (rec.domain not in sans) and any(s.startswith("*.") for s in sans)
                rec.cert_verified = True
    except Exception as exc:
        rec.cert_verified = False
        rec.error = f"ssl:{str(exc)[:55]}"
        return rec

    # 3. HTTP/1.1 HEAD / over TLS 1.3 for status, redirect hygiene, and CDN headers
    hdrs: dict[str, str] = {}
    ctx_h1 = ssl.create_default_context()
    ctx_h1.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx_h1.set_alpn_protocols(["http/1.1"])
    try:
        with socket.create_connection((rec.ip, 443), timeout=timeout) as sock:
            with ctx_h1.wrap_socket(sock, server_hostname=rec.domain) as ssock:
                req = (
                    f"HEAD / HTTP/1.1\r\n"
                    f"Host: {rec.domain}\r\n"
                    f"User-Agent: Mozilla/5.0\r\n"
                    f"Connection: close\r\n\r\n"
                ).encode("ascii")
                ssock.sendall(req)
                raw = b""
                while len(raw) < 8192:
                    chunk = ssock.recv(4096)
                    if not chunk:
                        break
                    raw += chunk
                    if b"\r\n\r\n" in raw:
                        break
        head_text = raw.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1", errors="replace")
        lines = head_text.splitlines()
        if lines:
            parts = lines[0].split()
            if len(parts) >= 2 and parts[1].isdigit():
                rec.http_code = int(parts[1])
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        rec.server_header = hdrs.get("server", "")
        rec.location = hdrs.get("location", "")
        rec.redirect_type = _parse_redirect_type(rec.domain, rec.location)
    except OSError:
        pass

    rec.cdn_signals = _detect_cdn_signals(rec.org, rec.cnames, hdrs)
    return rec


# ---------------------------------------------------------------------------
# Safe Same-Subnet Neighbor Scanner (anti-spoofing forward DNS verification)
# ---------------------------------------------------------------------------

def _probe_subnet_ip(ip_str: str, self_ip: str, timeout: float = 1.5) -> tuple[str, str, list[str]]:
    """Return (status, ip_str, extracted_dns_names)."""
    if ip_str == self_ip:
        return "self", ip_str, []
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((ip_str, 443))
    except OSError:
        sock.close()
        return "closed", ip_str, []

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_alpn_protocols(["h2", "http/1.1"])
    try:
        with ctx.wrap_socket(sock, server_hostname=None) as ssock:
            der = ssock.getpeercert(binary_form=True) or b""
            names = extract_dns_names_from_der(der)
            return "tls13", ip_str, names
    except OSError:
        return "open_non_tls13", ip_str, []


def scan_subnet_neighbors(
    cidr: str,
    self_info: SelfInfo,
    workers: int = 48,
    timeout: float = 1.5,
) -> tuple[list[tuple[str, str]], SubnetScanStats]:
    """Scan CIDR for genuine HTTPS neighbor hosts verified via forward DNS.

    Returns ([(verified_domain, ip), ...], SubnetScanStats).
    """
    net = ipaddress.ip_network(cidr, strict=False)
    if net.version != 4 or net.prefixlen < 22:
        raise ValueError(f"Subnet scan CIDR must be IPv4 /22 or smaller (got {cidr}); aborted.")

    stats = SubnetScanStats(cidr=str(net))
    hosts = [str(ip) for ip in net.hosts()]
    tls_hits: list[tuple[str, list[str]]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_probe_subnet_ip, ip, self_info.ip, timeout) for ip in hosts]
        for fut in concurrent.futures.as_completed(futs):
            status, ip_str, names = fut.result()
            if status == "tls13":
                stats.open_443 += 1
                tls_hits.append((ip_str, names))
            elif status == "open_non_tls13":
                stats.open_443 += 1
                stats.filtered_other += 1

    # Verify forward DNS consistency: domain MUST resolve back to the scanned neighbor IP!
    # This eliminates 100% of other users' Reality servers masquerading as third-party sites.
    verified: list[tuple[str, str]] = []
    seen_domains: set[str] = set()

    def _verify_hit(hit: tuple[str, list[str]]) -> tuple[str, str] | None:
        ip_str, names = hit
        for raw_name in names[:6]:
            if raw_name.startswith("*.") or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", raw_name):
                continue
            a_recs = resolve_ipv4(raw_name)
            if ip_str in a_recs:
                return (raw_name, ip_str)
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for matched in ex.map(_verify_hit, tls_hits):
            if matched is None:
                stats.filtered_spoof_or_mismatch += 1
            else:
                dom, ip_str = matched
                if dom not in seen_domains:
                    seen_domains.add(dom)
                    verified.append((dom, ip_str))
                    stats.verified_neighbors += 1

    return verified, stats


def probe_local_reachability(domain: str, timeout: float = 4.0) -> tuple[bool, float, str]:
    """Quick local TLS 1.3 reachability check (for optional --verify-local in remote mode)."""
    ips = resolve_ipv4(domain)
    if not ips:
        return False, 0.0, "dns-fail"
    t13, x25, hrr, tcp_ms, _, err = probe_tls13_x25519(ips[0], domain, timeout=timeout)
    if err:
        return False, round(tcp_ms, 1), err
    if not (t13 and x25 and not hrr):
        return False, round(tcp_ms, 1), "tls-mismatch"
    return True, round(tcp_ms, 1), ""
