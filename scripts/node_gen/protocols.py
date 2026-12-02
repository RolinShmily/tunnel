# -*- coding: utf-8 -*-
"""Protocol adapter registry for sing-box (inbound & outbound), Mihomo, and share URIs."""

import ipaddress
import re
import urllib.parse
import uuid

PLACEHOLDER_RE = re.compile(r"<[a-z0-9-]+>")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
SHORT_ID_RE = re.compile(r"^(?:[0-9a-fA-F]{2}){1,8}$")
BASE64URL_43_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


def is_placeholder(val):
    return bool(PLACEHOLDER_RE.fullmatch(str(val).strip()))


def _ctx(node, field):
    return f"inbound '{node.get('name', '?')}' ({node.get('type', '?')}).{field}"


def _subdict(node, key):
    val = node.get(key)
    if val is None:
        return {}
    if not isinstance(val, dict):
        raise ValueError(f"{_ctx(node, key)} must be a JSON object; aborted.")
    return val


def _require_str(node, obj, field, label=None):
    val = str(obj.get(field, "")).strip()
    if not val or is_placeholder(val):
        raise ValueError(f"Missing required value for {_ctx(node, label or field)}; aborted.")
    return val


def _require_hostname(node, obj, field, label=None, value=None):
    val = _require_str(node, obj, field, label=label) if value is None else str(value).strip()
    if not val or is_placeholder(val):
        raise ValueError(f"Missing required value for {_ctx(node, label or field)}; aborted.")
    if re.search(r"[\s/]", val):
        raise ValueError(f"{_ctx(node, label or field)} must be a hostname or IP without scheme/path; aborted.")
    return val


def _require_port(node, obj, field="port", default=None, label=None):
    raw = obj.get(field, default)
    if isinstance(raw, bool):
        raise ValueError(f"{_ctx(node, label or field)} must be an integer between 1 and 65535; aborted.")
    try:
        port = int(raw)
        if port < 1 or port > 65535:
            raise ValueError()
    except Exception as exc:
        raise ValueError(f"{_ctx(node, label or field)} must be between 1 and 65535; aborted.") from exc
    return port


def _require_uuid(node, field="uuid"):
    val = _require_str(node, node, field)
    try:
        uuid.UUID(val)
        if not UUID_RE.fullmatch(val):
            raise ValueError()
    except Exception as exc:
        raise ValueError(f"{_ctx(node, field)} must be a valid UUID; aborted.") from exc
    return val


def _require_password(node, field="password", min_len=16):
    val = str(node.get(field, ""))
    if not val.strip() or is_placeholder(val):
        raise ValueError(f"Missing required value for {_ctx(node, field)}; aborted.")
    if re.search(r"[\r\n]", val) or len(val) < min_len:
        raise ValueError(f"{_ctx(node, field)} must be at least {min_len} chars with no newlines; aborted.")
    return val


def _require_linux_path(node, obj, field, label):
    val = _require_str(node, obj, field, label=label)
    if not val.startswith("/") or re.search(r"[\r\n]", val):
        raise ValueError(f"{_ctx(node, label)} must be an absolute Linux path; aborted.")
    return val


def _require_bool(node, obj, field, default, label=None):
    val = obj.get(field, default)
    if not isinstance(val, bool):
        raise ValueError(f"{_ctx(node, label or field)} must be a boolean; aborted.")
    return val


def _require_non_neg_int(node, obj, field, default, label=None):
    raw = obj.get(field, default)
    if isinstance(raw, bool):
        raise ValueError(f"{_ctx(node, label or field)} must be a non-negative integer; aborted.")
    try:
        val = int(raw)
        if val < 0:
            raise ValueError()
    except Exception as exc:
        raise ValueError(f"{_ctx(node, label or field)} must be a non-negative integer; aborted.") from exc
    return val


def _optional_str_list(node, obj, field, label=None):
    raw = obj.get(field)
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise ValueError(f"{_ctx(node, label or field)} must be a list of non-empty strings; aborted.")
    return [x.strip() for x in raw]


def get_client_auto(node):
    client_block = _subdict(node, "client")
    val = client_block.get("auto", True)
    if not isinstance(val, bool):
        raise ValueError(f"{_ctx(node, 'client.auto')} must be a boolean; aborted.")
    return val


def resolve_outbound_host(node, default_host):
    client_block = _subdict(node, "client")
    override = str(client_block.get("host", "")).strip()
    if override and not is_placeholder(override):
        return override
    if override and is_placeholder(override):
        raise ValueError(f"Missing required value for {_ctx(node, 'client.host')}; aborted.")
    addr = str(default_host or "").strip()
    if not addr or is_placeholder(addr):
        raise ValueError(f"Missing host (or {_ctx(node, 'client.host')}); aborted.")
    return addr


def format_uri_host(host):
    """Bracket IPv6 literals for URI authority; percent-encode hostnames/IPv4."""
    stripped = host.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        stripped = stripped[1:-1]
    try:
        ip = ipaddress.ip_address(stripped)
        if ip.version == 6:
            return f"[{ip.compressed}]"
        return ip.compressed
    except ValueError:
        return urllib.parse.quote(stripped, safe=".-_")


class ProtocolAdapter:
    """Base contract for a pluggable tunnel protocol."""

    protocol = ""
    transport_l4 = "tcp"
    default_tag = ""
    description = ""

    def validate(self, node, default_host, need_outbound, need_inbound):
        raise NotImplementedError

    def to_singbox_inbound(self, node, listen, tag):
        raise NotImplementedError

    def to_singbox_outbound(self, node, default_host, tag="landing-out"):
        raise NotImplementedError

    def to_mihomo_proxy(self, node, default_host):
        raise NotImplementedError

    def to_share_uri(self, node, default_host):
        return None


class VlessRealityAdapter(ProtocolAdapter):
    protocol = "vless-reality"
    transport_l4 = "tcp"
    default_tag = "vless-vision-reality-in"
    description = "VLESS + Vision + Reality (TCP, no server certificate required)"

    def validate(self, node, default_host, need_outbound, need_inbound):
        _require_port(node, node, "port")
        _require_uuid(node, "uuid")
        reality = _subdict(node, "reality")
        _require_hostname(node, reality, "sni", label="reality.sni")
        short_id = _require_str(node, reality, "short_id", label="reality.short_id")
        if not SHORT_ID_RE.fullmatch(short_id):
            raise ValueError(f"{_ctx(node, 'reality.short_id')} must be 2-16 even-length hex chars; aborted.")

        if need_outbound:
            _require_hostname(node, node, "host", label="host", value=resolve_outbound_host(node, default_host))
            pbk = _require_str(node, reality, "public_key", label="reality.public_key")
            if not BASE64URL_43_RE.fullmatch(pbk):
                raise ValueError(f"{_ctx(node, 'reality.public_key')} must be 43-char Base64URL; aborted.")

        if need_inbound:
            _require_hostname(node, reality, "handshake_host", label="reality.handshake_host")
            _require_port(node, reality, "handshake_port", default=443, label="reality.handshake_port")
            prk = _require_str(node, reality, "private_key", label="reality.private_key")
            if not BASE64URL_43_RE.fullmatch(prk):
                raise ValueError(f"{_ctx(node, 'reality.private_key')} must be 43-char Base64URL; aborted.")

    def to_singbox_inbound(self, node, listen, tag):
        reality = node["reality"]
        flow = str(node.get("flow", "xtls-rprx-vision")).strip()
        user = {"uuid": str(node["uuid"]).strip()}
        if flow:
            user["flow"] = flow
        return {
            "tag": tag,
            "type": "vless",
            "listen": listen,
            "listen_port": int(node["port"]),
            "users": [user],
            "tls": {
                "enabled": True,
                "server_name": str(reality["sni"]).strip(),
                "reality": {
                    "enabled": True,
                    "handshake": {
                        "server": str(reality["handshake_host"]).strip(),
                        "server_port": int(reality.get("handshake_port", 443)),
                    },
                    "private_key": str(reality["private_key"]).strip(),
                    "short_id": [str(reality["short_id"]).strip()],
                },
            },
        }

    def to_singbox_outbound(self, node, default_host, tag="landing-out"):
        reality = node["reality"]
        flow = str(node.get("flow", "xtls-rprx-vision")).strip()
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        outbound = {
            "tag": tag,
            "type": "vless",
            "server": resolve_outbound_host(node, default_host),
            "server_port": int(node["port"]),
            "uuid": str(node["uuid"]).strip(),
        }
        if flow:
            outbound["flow"] = flow
        outbound["tls"] = {
            "enabled": True,
            "server_name": str(reality["sni"]).strip(),
            "utls": {
                "enabled": True,
                "fingerprint": fp,
            },
            "reality": {
                "enabled": True,
                "public_key": str(reality["public_key"]).strip(),
                "short_id": str(reality["short_id"]).strip(),
            },
        }
        return outbound

    def to_mihomo_proxy(self, node, default_host):
        reality = node["reality"]
        flow = str(node.get("flow", "xtls-rprx-vision")).strip()
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        proxy = {
            "name": str(node["name"]).strip(),
            "type": "vless",
            "server": resolve_outbound_host(node, default_host),
            "port": int(node["port"]),
            "uuid": str(node["uuid"]).strip(),
            "udp": True,
            "tls": True,
            "network": "tcp",
        }
        if flow:
            proxy["flow"] = flow
        proxy["servername"] = str(reality["sni"]).strip()
        proxy["client-fingerprint"] = fp
        proxy["reality-opts"] = {
            "public-key": str(reality["public_key"]).strip(),
            "short-id": str(reality["short_id"]).strip(),
        }
        if flow:
            proxy["smux"] = {"enabled": False}
        return proxy

    def to_share_uri(self, node, default_host):
        reality = node["reality"]
        host = format_uri_host(resolve_outbound_host(node, default_host))
        sni = urllib.parse.quote(str(reality["sni"]).strip(), safe=".-_")
        fp = urllib.parse.quote(str(node.get("client_fingerprint", "chrome")).strip() or "chrome", safe=".-_")
        flow = str(node.get("flow", "xtls-rprx-vision")).strip()
        name = urllib.parse.quote(str(node["name"]).strip(), safe="-_.")
        flow_part = f"&flow={urllib.parse.quote(flow, safe='-_')}" if flow else ""
        return (
            f"vless://{str(node['uuid']).strip()}@{host}:{int(node['port'])}"
            f"?encryption=none{flow_part}&security=reality"
            f"&sni={sni}&fp={fp}&pbk={str(reality['public_key']).strip()}"
            f"&sid={str(reality['short_id']).strip()}&type=tcp&headerType=none#{name}"
        )


class AnyTlsAdapter(ProtocolAdapter):
    protocol = "anytls"
    transport_l4 = "tcp"
    default_tag = "anytls-in"
    description = "AnyTLS over TLS (TCP, session multiplexing + padding; sing-box >= 1.12, Mihomo >= 1.19.3)"

    def validate(self, node, default_host, need_outbound, need_inbound):
        _require_port(node, node, "port")
        _require_password(node, "password")
        tls = _subdict(node, "tls")
        _require_hostname(node, tls, "sni", label="tls.sni")
        _require_bool(node, tls, "skip_cert_verify", False, label="tls.skip_cert_verify")
        _optional_str_list(node, tls, "alpn", label="tls.alpn")

        if need_outbound:
            _require_hostname(node, node, "host", label="host", value=resolve_outbound_host(node, default_host))
            _require_non_neg_int(node, node, "idle_session_check_interval", 30)
            _require_non_neg_int(node, node, "idle_session_timeout", 30)
            _require_non_neg_int(node, node, "min_idle_session", 0)

        if need_inbound:
            _require_linux_path(node, tls, "cert_path", label="tls.cert_path")
            _require_linux_path(node, tls, "key_path", label="tls.key_path")
            _optional_str_list(node, node, "padding_scheme")

    def to_singbox_inbound(self, node, listen, tag):
        tls_cfg = node["tls"]
        user = {"password": str(node["password"])}
        user_name = str(node.get("user_name", "")).strip()
        if user_name and not is_placeholder(user_name):
            user["name"] = user_name

        tls = {
            "enabled": True,
            "server_name": str(tls_cfg["sni"]).strip(),
            "certificate_path": str(tls_cfg["cert_path"]).strip(),
            "key_path": str(tls_cfg["key_path"]).strip(),
        }
        alpn = _optional_str_list(node, tls_cfg, "alpn", label="tls.alpn")
        if alpn:
            tls["alpn"] = alpn

        inbound = {
            "tag": tag,
            "type": "anytls",
            "listen": listen,
            "listen_port": int(node["port"]),
            "users": [user],
        }
        padding = _optional_str_list(node, node, "padding_scheme")
        if padding:
            inbound["padding_scheme"] = padding
        inbound["tls"] = tls
        return inbound

    def to_singbox_outbound(self, node, default_host, tag="landing-out"):
        tls_cfg = node["tls"]
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        tls = {
            "enabled": True,
            "server_name": str(tls_cfg["sni"]).strip(),
            "insecure": bool(tls_cfg.get("skip_cert_verify", False)),
            "utls": {
                "enabled": True,
                "fingerprint": fp,
            },
        }
        alpn = _optional_str_list(node, tls_cfg, "alpn", label="tls.alpn")
        if alpn:
            tls["alpn"] = alpn
        return {
            "tag": tag,
            "type": "anytls",
            "server": resolve_outbound_host(node, default_host),
            "server_port": int(node["port"]),
            "password": str(node["password"]),
            "idle_session_check_interval": f"{int(node.get('idle_session_check_interval', 30))}s",
            "idle_session_timeout": f"{int(node.get('idle_session_timeout', 30))}s",
            "min_idle_session": int(node.get("min_idle_session", 0)),
            "tls": tls,
        }

    def to_mihomo_proxy(self, node, default_host):
        tls_cfg = node["tls"]
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        proxy = {
            "name": str(node["name"]).strip(),
            "type": "anytls",
            "server": resolve_outbound_host(node, default_host),
            "port": int(node["port"]),
            "password": str(node["password"]),
            "client-fingerprint": fp,
            "udp": True,
            "sni": str(tls_cfg["sni"]).strip(),
        }
        alpn = _optional_str_list(node, tls_cfg, "alpn", label="tls.alpn")
        if alpn:
            proxy["alpn"] = alpn
        proxy["skip-cert-verify"] = bool(tls_cfg.get("skip_cert_verify", False))
        proxy["idle-session-check-interval"] = int(node.get("idle_session_check_interval", 30))
        proxy["idle-session-timeout"] = int(node.get("idle_session_timeout", 30))
        proxy["min-idle-session"] = int(node.get("min_idle_session", 0))
        return proxy

    def to_share_uri(self, node, default_host):
        tls_cfg = node["tls"]
        host = format_uri_host(resolve_outbound_host(node, default_host))
        pw = urllib.parse.quote(str(node["password"]), safe="")
        sni = urllib.parse.quote(str(tls_cfg["sni"]).strip(), safe=".-_")
        insecure = 1 if bool(tls_cfg.get("skip_cert_verify", False)) else 0
        name = urllib.parse.quote(str(node["name"]).strip(), safe="-_.")
        return f"anytls://{pw}@{host}:{int(node['port'])}/?sni={sni}&insecure={insecure}#{name}"


class Hysteria2Adapter(ProtocolAdapter):
    protocol = "hysteria2"
    transport_l4 = "udp"
    default_tag = "hysteria-in"
    description = "Hysteria2 + TLS (UDP/QUIC, high-loss network acceleration)"

    def validate(self, node, default_host, need_outbound, need_inbound):
        _require_port(node, node, "port")
        _require_password(node, "password")
        tls = _subdict(node, "tls")
        _require_hostname(node, tls, "sni", label="tls.sni")
        _require_bool(node, tls, "skip_cert_verify", False, label="tls.skip_cert_verify")
        for bw in ("up_mbps", "down_mbps"):
            if node.get(bw) is not None:
                val = _require_non_neg_int(node, node, bw, 0)
                if val <= 0:
                    raise ValueError(f"{_ctx(node, bw)} must be a positive integer; aborted.")

        if need_outbound:
            _require_hostname(node, node, "host", label="host", value=resolve_outbound_host(node, default_host))

        if need_inbound:
            _require_linux_path(node, tls, "cert_path", label="tls.cert_path")
            _require_linux_path(node, tls, "key_path", label="tls.key_path")

    def to_singbox_inbound(self, node, listen, tag):
        tls_cfg = node["tls"]
        inbound = {
            "tag": tag,
            "type": "hysteria2",
            "listen": listen,
            "listen_port": int(node["port"]),
        }
        if node.get("up_mbps") is not None:
            inbound["up_mbps"] = int(node["up_mbps"])
        if node.get("down_mbps") is not None:
            inbound["down_mbps"] = int(node["down_mbps"])
        inbound["users"] = [{"password": str(node["password"])}]
        inbound["tls"] = {
            "enabled": True,
            "server_name": str(tls_cfg["sni"]).strip(),
            "certificate_path": str(tls_cfg["cert_path"]).strip(),
            "key_path": str(tls_cfg["key_path"]).strip(),
        }
        return inbound

    def to_singbox_outbound(self, node, default_host, tag="landing-out"):
        tls_cfg = node["tls"]
        outbound = {
            "tag": tag,
            "type": "hysteria2",
            "server": resolve_outbound_host(node, default_host),
            "server_port": int(node["port"]),
        }
        if node.get("up_mbps") is not None:
            outbound["up_mbps"] = int(node["up_mbps"])
        if node.get("down_mbps") is not None:
            outbound["down_mbps"] = int(node["down_mbps"])
        outbound["password"] = str(node["password"])
        outbound["tls"] = {
            "enabled": True,
            "server_name": str(tls_cfg["sni"]).strip(),
            "insecure": bool(tls_cfg.get("skip_cert_verify", False)),
        }
        return outbound

    def to_mihomo_proxy(self, node, default_host):
        tls_cfg = node["tls"]
        proxy = {
            "name": str(node["name"]).strip(),
            "type": "hysteria2",
            "server": resolve_outbound_host(node, default_host),
            "port": int(node["port"]),
            "password": str(node["password"]),
            "sni": str(tls_cfg["sni"]).strip(),
            "skip-cert-verify": bool(tls_cfg.get("skip_cert_verify", False)),
        }
        if node.get("up_mbps") is not None:
            proxy["up"] = f"{int(node['up_mbps'])} Mbps"
        if node.get("down_mbps") is not None:
            proxy["down"] = f"{int(node['down_mbps'])} Mbps"
        return proxy

    def to_share_uri(self, node, default_host):
        tls_cfg = node["tls"]
        host = format_uri_host(resolve_outbound_host(node, default_host))
        pw = urllib.parse.quote(str(node["password"]), safe="")
        sni = urllib.parse.quote(str(tls_cfg["sni"]).strip(), safe=".-_")
        insecure = 1 if bool(tls_cfg.get("skip_cert_verify", False)) else 0
        name = urllib.parse.quote(str(node["name"]).strip(), safe="-_.")
        return f"hysteria2://{pw}@{host}:{int(node['port'])}/?sni={sni}&insecure={insecure}#{name}"


class VlessWsAdapter(ProtocolAdapter):
    protocol = "vless-ws"
    transport_l4 = "tcp"
    default_tag = "vless-ws-in"
    description = "VLESS + TLS + WebSocket (TCP, optional CDN host override + 0-RTT early data)"

    def validate(self, node, default_host, need_outbound, need_inbound):
        _require_port(node, node, "port")
        _require_uuid(node, "uuid")
        tls = _subdict(node, "tls")
        ws = _subdict(node, "ws")
        _require_hostname(node, tls, "sni", label="tls.sni")
        ws_path = _require_str(node, ws, "path", label="ws.path")
        if not ws_path.startswith("/") or re.search(r"\s", ws_path):
            raise ValueError(f"{_ctx(node, 'ws.path')} must start with / and contain no spaces; aborted.")
        _require_non_neg_int(node, ws, "max_early_data", 2048, label="ws.max_early_data")
        header = str(ws.get("early_data_header", "Sec-WebSocket-Protocol")).strip()
        if not header or re.search(r"[\r\n]", header):
            raise ValueError(f"{_ctx(node, 'ws.early_data_header')} must be a non-empty header name; aborted.")

        if need_outbound:
            _require_hostname(node, node, "host", label="host", value=resolve_outbound_host(node, default_host))

        if need_inbound:
            _require_linux_path(node, tls, "cert_path", label="tls.cert_path")
            _require_linux_path(node, tls, "key_path", label="tls.key_path")

    def to_singbox_inbound(self, node, listen, tag):
        tls_cfg = node["tls"]
        ws_cfg = node["ws"]
        sni = str(tls_cfg["sni"]).strip()
        return {
            "tag": tag,
            "type": "vless",
            "listen": listen,
            "listen_port": int(node["port"]),
            "users": [{"uuid": str(node["uuid"]).strip()}],
            "tls": {
                "enabled": True,
                "server_name": sni,
                "certificate_path": str(tls_cfg["cert_path"]).strip(),
                "key_path": str(tls_cfg["key_path"]).strip(),
            },
            "transport": {
                "type": "ws",
                "path": str(ws_cfg["path"]).strip(),
                "headers": {"Host": sni},
                "max_early_data": int(ws_cfg.get("max_early_data", 2048)),
                "early_data_header_name": str(ws_cfg.get("early_data_header", "Sec-WebSocket-Protocol")).strip(),
            },
        }

    def to_singbox_outbound(self, node, default_host, tag="landing-out"):
        tls_cfg = node["tls"]
        ws_cfg = node["ws"]
        sni = str(tls_cfg["sni"]).strip()
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        return {
            "tag": tag,
            "type": "vless",
            "server": resolve_outbound_host(node, default_host),
            "server_port": int(node["port"]),
            "uuid": str(node["uuid"]).strip(),
            "tls": {
                "enabled": True,
                "server_name": sni,
                "insecure": bool(tls_cfg.get("skip_cert_verify", False)),
                "utls": {
                    "enabled": True,
                    "fingerprint": fp,
                },
            },
            "transport": {
                "type": "ws",
                "path": str(ws_cfg["path"]).strip(),
                "headers": {"Host": sni},
                "max_early_data": int(ws_cfg.get("max_early_data", 2048)),
                "early_data_header_name": str(ws_cfg.get("early_data_header", "Sec-WebSocket-Protocol")).strip(),
            },
        }

    def to_mihomo_proxy(self, node, default_host):
        tls_cfg = node["tls"]
        ws_cfg = node["ws"]
        sni = str(tls_cfg["sni"]).strip()
        fp = str(node.get("client_fingerprint", "chrome")).strip() or "chrome"
        return {
            "name": str(node["name"]).strip(),
            "type": "vless",
            "server": resolve_outbound_host(node, default_host),
            "port": int(node["port"]),
            "uuid": str(node["uuid"]).strip(),
            "udp": True,
            "tls": True,
            "network": "ws",
            "servername": sni,
            "client-fingerprint": fp,
            "ws-opts": {
                "path": str(ws_cfg["path"]).strip(),
                "headers": {"Host": sni},
                "max-early-data": int(ws_cfg.get("max_early_data", 2048)),
                "early-data-header-name": str(ws_cfg.get("early_data_header", "Sec-WebSocket-Protocol")).strip(),
            },
        }

    def to_share_uri(self, node, default_host):
        tls_cfg = node["tls"]
        ws_cfg = node["ws"]
        host = format_uri_host(resolve_outbound_host(node, default_host))
        sni = urllib.parse.quote(str(tls_cfg["sni"]).strip(), safe=".-_")
        ws_path = urllib.parse.quote(str(ws_cfg["path"]).strip(), safe="/?=&")
        fp = urllib.parse.quote(str(node.get("client_fingerprint", "chrome")).strip() or "chrome", safe=".-_")
        name = urllib.parse.quote(str(node["name"]).strip(), safe="-_.")
        return (
            f"vless://{str(node['uuid']).strip()}@{host}:{int(node['port'])}"
            f"?encryption=none&security=tls&sni={sni}&type=ws&host={sni}"
            f"&path={ws_path}&fp={fp}#{name}"
        )


PROTOCOL_REGISTRY = {
    adapter.protocol: adapter
    for adapter in (
        VlessRealityAdapter(),
        AnyTlsAdapter(),
        Hysteria2Adapter(),
        VlessWsAdapter(),
    )
}

PROTOCOL_ALIASES = {
    "vless-ws-tls": "vless-ws",
}


def get_adapter(protocol):
    key = str(protocol or "").strip().lower()
    key = PROTOCOL_ALIASES.get(key, key)
    if key not in PROTOCOL_REGISTRY:
        supported = ", ".join(sorted(PROTOCOL_REGISTRY))
        raise ValueError(f"Unsupported protocol type '{protocol}' (supported: {supported}); aborted.")
    return PROTOCOL_REGISTRY[key]


def resolve_inbound_tags(inbounds):
    """Assign deterministic, unique sing-box tags for enabled inbounds."""
    counts = {}
    for node in inbounds:
        adapter = get_adapter(node.get("type"))
        counts[adapter.protocol] = counts.get(adapter.protocol, 0) + 1

    used = set()
    tags = []
    for idx, node in enumerate(inbounds):
        adapter = get_adapter(node.get("type"))
        explicit = str(node.get("tag", "")).strip()
        if explicit and not is_placeholder(explicit):
            tag = explicit
        elif counts[adapter.protocol] == 1:
            tag = adapter.default_tag
        else:
            slug = re.sub(r"[^a-z0-9]+", "-", str(node["name"]).strip().lower()).strip("-") or str(idx)
            tag = f"{adapter.protocol}-{slug}-in"
        if tag in used:
            raise ValueError(f"Duplicate sing-box inbound tag '{tag}'; set a unique 'tag' or 'name'; aborted.")
        used.add(tag)
        tags.append(tag)
    return tags
