# -*- coding: utf-8 -*-
"""Config loading (JSON/JSONC), legacy compatibility, and mirrored scoped validation."""

import copy
import ipaddress
import json
import os
import re

from .protocols import get_adapter, get_client_auto, is_placeholder, resolve_inbound_tags

RESERVED_PROXY_NAMES = {"auto", "direct", "proxy", "tailscale", "reject"}
VALID_STACKS = ("dual", "v4only")
VALID_RELAY_DEFAULTS = ("direct", "landing")
VALID_DOWNLOAD_DETOURS = ("direct", "landing-out")
LEGACY_PROTO_SECTIONS = ("reality", "hysteria2", "ws")

_META_SING_GEOSITE = "https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/sing/geo/geosite"
RELAY_RULE_SET_PRESETS = {
    "ai": ("geosite-ai", f"{_META_SING_GEOSITE}/category-ai-!cn.srs"),
    "netflix": ("geosite-netflix", f"{_META_SING_GEOSITE}/netflix.srs"),
    "tiktok": ("geosite-tiktok", f"{_META_SING_GEOSITE}/tiktok.srs"),
    "disney": ("geosite-disney", f"{_META_SING_GEOSITE}/disney.srs"),
    "youtube": ("geosite-youtube", f"{_META_SING_GEOSITE}/youtube.srs"),
    "google": ("geosite-google", f"{_META_SING_GEOSITE}/google.srs"),
    "paypal": ("geosite-paypal", f"{_META_SING_GEOSITE}/paypal.srs"),
    "crypto": ("geosite-crypto", f"{_META_SING_GEOSITE}/category-cryptocurrency.srs"),
}

DEFAULT_ADBLOCK_URL = (
    "https://raw.githubusercontent.com/TG-Twilight/AWAvenue-Ads-Rule/"
    "main/Filters/AWAvenue-Ads-Rule-Clash.mrs"
)

DEFAULT_RELAY_ROUTE = {
    "default": "direct",
    "landing_rule_sets": ["ai"],
    "landing_domains": [],
    "download_detour": "direct",
}

DEFAULT_SERVER = {
    "stacks": ["dual", "v4only"],
    "common": {
        "host": "<vps-host>",
        "inbounds": [],
    },
    "profiles": {
        "direct": {"enabled": True},
        "forward": {
            "enabled": False,
            "landing_host": "",
        },
        "relay": {
            "enabled": False,
            "route": copy.deepcopy(DEFAULT_RELAY_ROUTE),
            "landing": {
                "host": "",
                "inbound": None,
            },
        },
    },
}

DEFAULT_CLIENT = {
    "stacks": ["dual", "v4only"],
    "common": {
        "api_secret": "<api-secret>",
        "ruleset_proxy": "https://gh-proxy.com/",
        "adblock": {
            "enabled": False,
            "rule_url": DEFAULT_ADBLOCK_URL,
        },
        "subscribes": {
            "enabled": False,
            "urls": [],
        },
        "headscale": {
            "enabled": False,
            "host": "",
            "ips": [],
            "magic_dns_domain": "",
        },
    },
    "profiles": {
        "desktop": {"enabled": True},
        "lan": {"enabled": True},
        "router": {"enabled": True},
        "tailscale": {
            "enabled": True,
            "hostname": "mihomo",
            "control_url": "",
            "auth_key": "",
            "dialer_proxy": "",
            "ephemeral": False,
            "accept_routes": True,
        },
    },
}


def strip_json_comments(text):
    """Strip // line comments and /* */ block comments outside JSON string literals."""
    out = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
        else:
            if ch == '"':
                in_str = True
                out.append(ch)
                i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "/":
                i += 2
                while i < n and text[i] not in ("\r", "\n"):
                    i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    if text[i] in ("\r", "\n"):
                        out.append(text[i])
                    i += 1
                if i + 1 >= n:
                    raise ValueError("Unterminated /* comment in config file; aborted.")
                i += 2
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def parse_headscale_ips(raw_ips):
    if not isinstance(raw_ips, list):
        raise ValueError("client.common.headscale.ips must be a list of IP addresses or CIDRs; aborted.")
    networks = []
    seen = set()
    for item in raw_ips:
        val = str(item).strip()
        if not val or is_placeholder(val):
            continue
        try:
            net = ipaddress.ip_network(val, strict=False)
        except ValueError as exc:
            raise ValueError(f"Invalid IP or CIDR in headscale.ips: {val}; aborted.") from exc
        key = str(net)
        if key not in seen:
            seen.add(key)
            networks.append(net)
    return networks


def has_client_host_override(node):
    """Return True if an inbound explicitly overrides client.host (e.g. CDN domain)."""
    client_block = node.get("client")
    if not isinstance(client_block, dict):
        return False
    override = str(client_block.get("host", "")).strip()
    return bool(override and not is_placeholder(override))


def _adapt_legacy_v1(data):
    """Translate original 5-section (reality/hysteria2/ws/client/tailscale) config."""
    server = copy.deepcopy(DEFAULT_SERVER)
    client = copy.deepcopy(DEFAULT_CLIENT)

    reality = data.get("reality") or {}
    hy2 = data.get("hysteria2") or {}
    ws = data.get("ws") or {}
    for sec_name, sec_obj in (("reality", reality), ("hysteria2", hy2), ("ws", ws)):
        if sec_name in data and not isinstance(sec_obj, dict):
            raise ValueError(f"Section '{sec_name}' must be a JSON object; aborted.")

    server["common"]["host"] = reality.get("NodeAddress", "<vps-host>")
    inbounds = []
    if "reality" in data:
        inbounds.append({
            "name": "Reality",
            "type": "vless-reality",
            "enabled": True,
            "port": reality.get("RealityPort", 443),
            "uuid": reality.get("Uuid", "<uuid>"),
            "reality": {
                "sni": reality.get("RealitySni", "<reality-sni>"),
                "public_key": reality.get("RealityPublicKey", "<reality-public-key>"),
                "private_key": reality.get("RealityPrivateKey", "<reality-private-key>"),
                "short_id": reality.get("ShortId", "<reality-short-id>"),
                "handshake_host": reality.get("HandshakeHost", "<reality-handshake-host>"),
                "handshake_port": reality.get("HandshakePort", 443),
            },
        })
    if "hysteria2" in data:
        inbounds.append({
            "name": "Hysteria2",
            "type": "hysteria2",
            "enabled": True,
            "port": hy2.get("Hy2Port", 27015),
            "password": hy2.get("Hy2Password", "<hy2-password>"),
            "tls": {
                "sni": hy2.get("Hy2Sni", "<hy2-sni>"),
                "cert_path": hy2.get("CertificatePath", "<cert-path>"),
                "key_path": hy2.get("KeyPath", "<key-path>"),
            },
        })
    if "ws" in data:
        inbounds.append({
            "name": "CF-CDN",
            "type": "vless-ws",
            "enabled": True,
            "port": ws.get("WsPort", 8443),
            "uuid": ws.get("WsUuid", "<ws-uuid>"),
            "tls": {
                "sni": ws.get("WsSni", "<ws-sni>"),
                "cert_path": ws.get("WsCertificatePath", "<ws-cert-path>"),
                "key_path": ws.get("WsKeyPath", "<ws-key-path>"),
            },
            "ws": {
                "path": ws.get("WsPath", "<ws-path>"),
                "max_early_data": ws.get("WsMaxEarlyData", 2048),
                "early_data_header": ws.get("WsEarlyDataHeader", "Sec-WebSocket-Protocol"),
            },
            "client": {
                "host": ws.get("WsOptimizedDomain", "<cf-domain>"),
                "auto": True,
            },
        })
    server["common"]["inbounds"] = inbounds

    raw_client = data.get("client")
    if isinstance(raw_client, dict):
        common = client["common"]
        if "MihomoApiSecret" in raw_client:
            common["api_secret"] = raw_client["MihomoApiSecret"]
        if "RuleSetProxy" in raw_client:
            common["ruleset_proxy"] = raw_client["RuleSetProxy"]
        if "EnableAdBlock" in raw_client:
            common["adblock"]["enabled"] = raw_client["EnableAdBlock"]
        if "AdBlockRuleUrl" in raw_client:
            common["adblock"]["rule_url"] = raw_client["AdBlockRuleUrl"]
        if "EnableExternalSubscribes" in raw_client:
            common["subscribes"]["enabled"] = raw_client["EnableExternalSubscribes"]
        if "ExternalSubscribes" in raw_client:
            common["subscribes"]["urls"] = raw_client["ExternalSubscribes"]

    raw_ts = data.get("tailscale")
    if isinstance(raw_ts, dict):
        hs_host = raw_ts.get("HeadscaleServer", "")
        hs_ips = raw_ts.get("HeadscaleServerIps", [])
        hs_dom = raw_ts.get("HeadscaleMagicDnsDomain", "")
        client["common"]["headscale"] = {
            "enabled": bool(
                (isinstance(hs_host, str) and hs_host.strip() and not is_placeholder(hs_host))
                or (isinstance(hs_dom, str) and hs_dom.strip() and not is_placeholder(hs_dom))
                or (isinstance(hs_ips, list) and any(str(x).strip() and not is_placeholder(x) for x in hs_ips))
            ),
            "host": hs_host,
            "ips": hs_ips,
            "magic_dns_domain": hs_dom,
        }
        ts = client["profiles"]["tailscale"]
        if "TailscaleHostname" in raw_ts:
            ts["hostname"] = raw_ts["TailscaleHostname"]
        if "TailscaleControlUrl" in raw_ts:
            ts["control_url"] = raw_ts["TailscaleControlUrl"]
        if "TailscaleAuthKey" in raw_ts:
            ts["auth_key"] = raw_ts["TailscaleAuthKey"]
        if "TailscaleDialerProxy" in raw_ts:
            ts["dialer_proxy"] = raw_ts["TailscaleDialerProxy"]
        if "TailscaleEphemeral" in raw_ts:
            ts["ephemeral"] = raw_ts["TailscaleEphemeral"]
        if "TailscaleAcceptRoutes" in raw_ts:
            ts["accept_routes"] = raw_ts["TailscaleAcceptRoutes"]

    return {"server": server, "client": client}


def _merge_server(raw_server, path):
    server = copy.deepcopy(DEFAULT_SERVER)
    if not isinstance(raw_server, dict):
        raise ValueError(f"Section 'server' must be a JSON object in {path}; aborted.")
    if "stacks" in raw_server:
        server["stacks"] = raw_server["stacks"]

    raw_common = raw_server.get("common")
    if not isinstance(raw_common, dict):
        raise ValueError(f"Section 'server.common' must be a JSON object in {path}; aborted.")
    if "host" in raw_common:
        server["common"]["host"] = raw_common["host"]
    if not isinstance(raw_common.get("inbounds"), list):
        raise ValueError(f"Section 'server.common.inbounds' must be a JSON array in {path}; aborted.")
    server["common"]["inbounds"] = raw_common["inbounds"]

    if "profiles" in raw_server:
        raw_profiles = raw_server["profiles"]
        if not isinstance(raw_profiles, dict):
            raise ValueError(f"Section 'server.profiles' must be a JSON object in {path}; aborted.")
        for prof_id, val in raw_profiles.items():
            if not isinstance(val, dict):
                raise ValueError(f"Section 'server.profiles.{prof_id}' must be a JSON object in {path}; aborted.")
            merged = copy.deepcopy(server["profiles"].get(prof_id, {"enabled": False}))
            if prof_id == "relay":
                for k, v in val.items():
                    if k == "route":
                        if not isinstance(v, dict):
                            raise ValueError(f"Section 'server.profiles.relay.route' must be a JSON object in {path}; aborted.")
                        route_merged = copy.deepcopy(merged.get("route", DEFAULT_RELAY_ROUTE))
                        route_merged.update(v)
                        merged["route"] = route_merged
                    elif k == "landing":
                        if not isinstance(v, dict):
                            raise ValueError(f"Section 'server.profiles.relay.landing' must be a JSON object in {path}; aborted.")
                        land_merged = copy.deepcopy(merged.get("landing", {"host": "", "inbound": None}))
                        land_merged.update(v)
                        merged["landing"] = land_merged
                    else:
                        merged[k] = v
            else:
                merged.update(val)
            server["profiles"][prof_id] = merged

    return server


def _merge_client(raw_client, path):
    client = copy.deepcopy(DEFAULT_CLIENT)
    if raw_client is None:
        return client
    if not isinstance(raw_client, dict):
        raise ValueError(f"Section 'client' must be a JSON object in {path}; aborted.")
    if "stacks" in raw_client:
        client["stacks"] = raw_client["stacks"]

    if "common" in raw_client:
        raw_common = raw_client["common"]
        if not isinstance(raw_common, dict):
            raise ValueError(f"Section 'client.common' must be a JSON object in {path}; aborted.")
        for key in ("api_secret", "ruleset_proxy"):
            if key in raw_common:
                client["common"][key] = raw_common[key]
        for sub in ("adblock", "subscribes", "headscale"):
            if sub in raw_common:
                if not isinstance(raw_common[sub], dict):
                    raise ValueError(f"Section 'client.common.{sub}' must be a JSON object in {path}; aborted.")
                for k, v in raw_common[sub].items():
                    if k in client["common"][sub]:
                        client["common"][sub][k] = v

    if "profiles" in raw_client:
        raw_profiles = raw_client["profiles"]
        if not isinstance(raw_profiles, dict):
            raise ValueError(f"Section 'client.profiles' must be a JSON object in {path}; aborted.")
        for prof_id, val in raw_profiles.items():
            if not isinstance(val, dict):
                raise ValueError(f"Section 'client.profiles.{prof_id}' must be a JSON object in {path}; aborted.")
            merged = dict(client["profiles"].get(prof_id, {"enabled": True}))
            merged.update(val)
            client["profiles"][prof_id] = merged

    return client


def _resolve_config_path(repo_root, explicit_path):
    if explicit_path:
        return os.path.abspath(explicit_path)
    for name in ("config.json", "config.jsonc"):
        candidate = os.path.join(repo_root, name)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(repo_root, "config.json")


def load_config(repo_root, explicit_path=None):
    """Load config.json / config.jsonc into mirrored {'server', 'client'} dict."""
    path = _resolve_config_path(repo_root, explicit_path)
    if not os.path.isfile(path):
        raise ValueError(
            f"Config file not found: {path} "
            f"(copy config.example.json to config.json and fill in your values); aborted."
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw_text = f.read()
        data = json.loads(strip_json_comments(raw_text))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to load config ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Config file must be a JSON object: {path}")

    if "server" not in data and any(k in data for k in LEGACY_PROTO_SECTIONS):
        cfg = _adapt_legacy_v1(data)
        notice = (
            "Notice: loaded legacy 5-section config.json (reality/hysteria2/ws); "
            "migrate to the unified {stacks, common, profiles} schema "
            "(see config.example.json or run `python config.py --guide`)."
        )
        return path, cfg, notice

    if "server" not in data:
        raise ValueError(f"Missing 'server' section in {path}; aborted.")

    server = _merge_server(data["server"], path)
    client = _merge_client(data.get("client"), path)
    return path, {"server": server, "client": client}, None


def get_enabled_inbounds(config):
    """Return enabled server.common.inbounds entries in declaration order."""
    inbounds = config["server"]["common"].get("inbounds", [])
    enabled = []
    for idx, item in enumerate(inbounds):
        if not isinstance(item, dict):
            raise ValueError(f"server.common.inbounds[{idx}] must be a JSON object; aborted.")
        flag = item.get("enabled", True)
        if not isinstance(flag, bool):
            raise ValueError(f"server.common.inbounds[{idx}].enabled must be a boolean; aborted.")
        if flag:
            enabled.append(item)
    return enabled


def validate_stacks_list(stacks, field_name):
    if not isinstance(stacks, list) or not stacks:
        raise ValueError(f"{field_name} must be a non-empty list of {list(VALID_STACKS)}; aborted.")
    for item in stacks:
        if item not in VALID_STACKS:
            raise ValueError(f"Unsupported stack '{item}' in {field_name} (valid: {list(VALID_STACKS)}); aborted.")
    return list(stacks)


def _validate_inbound_name(node, label):
    name = str(node.get("name", "")).strip()
    if not name or is_placeholder(name) or re.search(r"[\r\n]", name):
        raise ValueError(f"{label}.name must be a non-empty single-line string; aborted.")
    if name.lower() in RESERVED_PROXY_NAMES:
        raise ValueError(f"Inbound name '{name}' conflicts with reserved policy/group name; aborted.")
    return name


def _validate_relay_route(route_cfg):
    if not isinstance(route_cfg, dict):
        raise ValueError("server.profiles.relay.route must be a JSON object; aborted.")

    default_out = str(route_cfg.get("default", "direct")).strip().lower()
    if default_out not in VALID_RELAY_DEFAULTS:
        raise ValueError(
            f"server.profiles.relay.route.default must be one of {list(VALID_RELAY_DEFAULTS)}; aborted."
        )

    detour = str(route_cfg.get("download_detour", "direct")).strip()
    if detour not in VALID_DOWNLOAD_DETOURS:
        raise ValueError(
            f"server.profiles.relay.route.download_detour must be one of {list(VALID_DOWNLOAD_DETOURS)}; aborted."
        )

    if default_out != "direct":
        return

    raw_sets = route_cfg.get("landing_rule_sets", [])
    if not isinstance(raw_sets, list):
        raise ValueError("server.profiles.relay.route.landing_rule_sets must be a list; aborted.")
    valid_sets = []
    for item in raw_sets:
        val = str(item).strip()
        if not val or is_placeholder(val):
            continue
        lower = val.lower()
        if lower in RELAY_RULE_SET_PRESETS:
            valid_sets.append(lower)
        elif re.fullmatch(r"https?://[^\s]+", val):
            path_part = re.split(r"[?#]", val, maxsplit=1)[0].lower()
            if not path_part.endswith((".srs", ".json")):
                raise ValueError(
                    f"Custom relay rule-set URL must end with .srs or .json: {val}; aborted."
                )
            valid_sets.append(val)
        else:
            presets = ", ".join(sorted(RELAY_RULE_SET_PRESETS))
            raise ValueError(
                f"Unknown relay landing_rule_set '{val}' "
                f"(use preset [{presets}] or an http(s) .srs/.json URL); aborted."
            )

    raw_domains = route_cfg.get("landing_domains", [])
    if not isinstance(raw_domains, list):
        raise ValueError("server.profiles.relay.route.landing_domains must be a list; aborted.")
    valid_domains = []
    for item in raw_domains:
        val = str(item).strip()
        if not val or is_placeholder(val):
            continue
        if re.search(r"[\s/:]", val):
            raise ValueError(
                f"Invalid domain suffix in server.profiles.relay.route.landing_domains: {val}; aborted."
            )
        valid_domains.append(val)

    if not valid_sets and not valid_domains:
        raise ValueError(
            "server.profiles.relay.route.default is 'direct' but both landing_rule_sets and "
            "landing_domains are empty; configure at least one rule or set default to 'landing'; aborted."
        )


def validate_config(
    config,
    need_client=False,
    need_server_direct=False,
    need_forward_entry=False,
    need_forward_landing=False,
    need_relay_entry=False,
    need_relay_landing=False,
    need_tailscale_profile=False,
):
    """Validate active server topologies and client settings independently."""
    server_cfg = config["server"]
    server_host = str(server_cfg["common"].get("host", "")).strip()
    enabled_inbounds = get_enabled_inbounds(config)

    need_primary_inbounds = bool(need_server_direct or need_forward_landing or need_relay_entry)

    if need_client or need_primary_inbounds or need_forward_entry:
        if not enabled_inbounds:
            raise ValueError("At least one enabled entry is required in server.common.inbounds; aborted.")

        seen_names = set()
        seen_ports = {}
        forwardable_count = 0
        for idx, node in enumerate(enabled_inbounds):
            name = _validate_inbound_name(node, f"server.common.inbounds[{idx}]")
            if name.lower() in seen_names:
                raise ValueError(f"Duplicate enabled inbound name '{name}'; aborted.")
            seen_names.add(name.lower())
            get_client_auto(node)

            adapter = get_adapter(node.get("type"))
            if need_client or need_primary_inbounds:
                adapter.validate(
                    node,
                    default_host=server_host,
                    need_outbound=need_client,
                    need_inbound=need_primary_inbounds,
                )
            else:
                raw_port = node.get("port")
                if isinstance(raw_port, bool):
                    raise ValueError(f"inbound '{name}'.port must be between 1 and 65535; aborted.")
                try:
                    p = int(raw_port)
                    if p < 1 or p > 65535:
                        raise ValueError()
                except Exception as exc:
                    raise ValueError(f"inbound '{name}'.port must be between 1 and 65535; aborted.") from exc

            if not has_client_host_override(node):
                forwardable_count += 1

            if need_primary_inbounds or (need_forward_entry and not has_client_host_override(node)):
                l4_port = (adapter.transport_l4, int(node["port"]))
                if l4_port in seen_ports:
                    prev = seen_ports[l4_port]
                    raise ValueError(
                        f"Server port conflict on {l4_port[0].upper()} {l4_port[1]} "
                        f"between '{prev}' and '{name}'; aborted."
                    )
                seen_ports[l4_port] = name

        if need_primary_inbounds:
            resolve_inbound_tags(enabled_inbounds)
        if need_forward_entry and forwardable_count == 0:
            raise ValueError(
                "No direct (non-client.host) enabled inbounds available to forward; aborted."
            )

    if need_forward_entry:
        fwd_cfg = server_cfg["profiles"].get("forward", {})
        fwd_host = str(fwd_cfg.get("landing_host", "")).strip()
        if not fwd_host or is_placeholder(fwd_host) or re.search(r"[\s/]", fwd_host):
            raise ValueError(
                "server.profiles.forward.landing_host must be a valid hostname or IP; aborted."
            )

    if need_relay_entry or need_relay_landing:
        relay_cfg = server_cfg["profiles"].get("relay", {})
        landing_cfg = relay_cfg.get("landing", {})
        if not isinstance(landing_cfg, dict):
            raise ValueError("server.profiles.relay.landing must be a JSON object; aborted.")
        landing_host = str(landing_cfg.get("host", "")).strip()
        landing_inbound = landing_cfg.get("inbound")
        if not isinstance(landing_inbound, dict):
            raise ValueError(
                "server.profiles.relay.landing.inbound must be a protocol object; aborted."
            )
        _validate_inbound_name(landing_inbound, "server.profiles.relay.landing.inbound")
        landing_adapter = get_adapter(landing_inbound.get("type"))
        landing_adapter.validate(
            landing_inbound,
            default_host=landing_host,
            need_outbound=need_relay_entry,
            need_inbound=need_relay_landing,
        )
        if need_relay_entry:
            _validate_relay_route(relay_cfg.get("route", DEFAULT_RELAY_ROUTE))

    if need_client:
        client_cfg = config["client"]
        common = client_cfg["common"]
        profiles = client_cfg["profiles"]

        validate_stacks_list(client_cfg.get("stacks", list(VALID_STACKS)), "client.stacks")

        secret = str(common.get("api_secret", ""))
        if not secret.strip() or is_placeholder(secret) or re.search(r"[\r\n]", secret) or len(secret) < 16:
            raise ValueError("client.common.api_secret must be at least 16 chars with no newlines; aborted.")

        prefix = str(common.get("ruleset_proxy", "")).strip()
        if prefix and not is_placeholder(prefix):
            if not re.fullmatch(r"https?://[^\s]+/", prefix):
                raise ValueError("client.common.ruleset_proxy must match https?://.../ or be empty; aborted.")

        adblock = common["adblock"]
        if not isinstance(adblock.get("enabled"), bool):
            raise ValueError("client.common.adblock.enabled must be a boolean; aborted.")
        if adblock["enabled"]:
            ad_url = str(adblock.get("rule_url", "")).strip()
            if not re.fullmatch(r"https?://[^\s]+", ad_url):
                raise ValueError("client.common.adblock.rule_url must be a valid http(s) URL when enabled; aborted.")

        subs = common["subscribes"]
        if not isinstance(subs.get("enabled"), bool):
            raise ValueError("client.common.subscribes.enabled must be a boolean; aborted.")
        urls = subs.get("urls", [])
        if not isinstance(urls, list):
            raise ValueError("client.common.subscribes.urls must be a list of URLs; aborted.")
        if subs["enabled"]:
            for url in urls:
                s = str(url).strip()
                if s and not is_placeholder(s) and not re.fullmatch(r"https?://[^\s]+", s):
                    raise ValueError(f"Invalid URL in client.common.subscribes.urls: {s}; aborted.")

        hs = common["headscale"]
        if not isinstance(hs.get("enabled"), bool):
            raise ValueError("client.common.headscale.enabled must be a boolean; aborted.")
        if hs["enabled"]:
            for key in ("host", "magic_dns_domain"):
                val = str(hs.get(key, "")).strip()
                if val and not is_placeholder(val) and re.search(r"[\s/:]", val):
                    raise ValueError(f"client.common.headscale.{key} must be a hostname or domain; aborted.")
            ips = parse_headscale_ips(hs.get("ips", []))
            hs_host = str(hs.get("host", "")).strip()
            hs_dom = str(hs.get("magic_dns_domain", "")).strip()
            if (
                (not hs_host or is_placeholder(hs_host))
                and (not hs_dom or is_placeholder(hs_dom))
                and not ips
            ):
                raise ValueError(
                    "client.common.headscale.enabled is true but host, ips, and magic_dns_domain are all empty; aborted."
                )

        if need_tailscale_profile:
            ts = profiles.get("tailscale", {})
            ts_url = str(ts.get("control_url", "")).strip()
            if ts_url and (is_placeholder(ts_url) or not re.fullmatch(r"https?://[^\s]+", ts_url)):
                raise ValueError("client.profiles.tailscale.control_url must be empty or a valid http(s) URL; aborted.")
            ts_key = str(ts.get("auth_key", "")).strip()
            if ts_key and (is_placeholder(ts_key) or re.search(r"[\r\n]", ts_key)):
                raise ValueError("client.profiles.tailscale.auth_key must be empty or a valid key with no newlines; aborted.")
            ts_host = str(ts.get("hostname", "mihomo")).strip()
            if not ts_host or is_placeholder(ts_host) or re.search(r"[\s'\"]", ts_host):
                raise ValueError("client.profiles.tailscale.hostname must be a non-empty hostname without whitespace or quotes; aborted.")
            ts_dialer = str(ts.get("dialer_proxy", "")).strip()
            if ts_dialer and (is_placeholder(ts_dialer) or re.search(r"[\r\n'\"]", ts_dialer)):
                raise ValueError("client.profiles.tailscale.dialer_proxy must be empty or a valid proxy/group name without newlines or quotes; aborted.")
            for bkey in ("ephemeral", "accept_routes"):
                if not isinstance(ts.get(bkey), bool):
                    raise ValueError(f"client.profiles.tailscale.{bkey} must be a boolean; aborted.")

    return enabled_inbounds
