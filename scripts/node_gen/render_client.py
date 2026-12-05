# -*- coding: utf-8 -*-
"""Client profile matrix renderer for Mihomo YAML, standalone mihomo-clash-nodes.yaml, and share URIs."""

import ipaddress
import json
import os
import re
import urllib.parse

from .protocols import get_adapter, get_client_auto, is_placeholder
from .schema import parse_headscale_ips
from .yaml_emit import emit_yaml_list_item_mapping, yaml_scalar

SLOT_LINE_RE = re.compile(r"(?m)^# @slot:([a-z0-9-]+)[ \t]*\r?\n?")
PRIVATE_CIDRS = ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")
TAILSCALE_V4_CIDR = "100.64.0.0/10"
TAILSCALE_V6_CIDR = "fd7a:115c:a1e0::/48"


def load_client_spec(repo_root):
    client_dir = os.path.join(repo_root, "client")
    base_path = os.path.join(client_dir, "mihomo-base.yaml")
    profiles_path = os.path.join(client_dir, "profiles.json")

    with open(base_path, "r", encoding="utf-8") as f:
        base_template = f.read()
    with open(profiles_path, "r", encoding="utf-8") as f:
        spec = json.load(f)

    raw_stacks = spec.get("stacks")
    raw_profiles = spec.get("profiles")
    if not isinstance(raw_stacks, dict) or not raw_stacks:
        raise ValueError(f"Invalid stacks definition in {profiles_path}; aborted.")
    if not isinstance(raw_profiles, dict) or not raw_profiles:
        raise ValueError(f"Invalid profiles definition in {profiles_path}; aborted.")

    profiles = []
    for prof_id, cfg in raw_profiles.items():
        if not isinstance(cfg, dict) or not cfg.get("filename"):
            raise ValueError(f"Invalid client profile '{prof_id}' in {profiles_path}; aborted.")
        for stack_id, stack_cfg in raw_stacks.items():
            if not isinstance(stack_cfg, dict) or "suffix" not in stack_cfg or "ipv6" not in stack_cfg:
                raise ValueError(f"Invalid stack '{stack_id}' in {profiles_path}; aborted.")
            suffix = str(stack_cfg["suffix"])
            entry = dict(cfg)
            entry["id"] = f"{prof_id}{suffix}"
            entry["profile_key"] = prof_id
            entry["stack"] = stack_id
            entry["v4only"] = not bool(stack_cfg["ipv6"])
            entry["output_filename"] = f"{cfg['filename']}{suffix}.yaml"
            profiles.append(entry)

    return base_template, profiles


def resolve_ruleset_prefix(common_cfg):
    raw = str(common_cfg.get("ruleset_proxy", "")).strip()
    return "" if (not raw or is_placeholder(raw)) else raw


def normalize_url(url):
    text = str(url)
    cut = max(text.rfind("https://"), text.rfind("http://"))
    return text[cut:] if cut > 0 else text


def is_github_url(url):
    return bool(re.match(r"^https?://(?:[^/]+\.)?(?:github\.com|githubusercontent\.com)/", url, re.IGNORECASE))


def apply_mirror_prefix(url, prefix):
    clean = normalize_url(url.strip())
    if prefix and is_github_url(clean):
        return prefix + clean
    return clean


def apply_ruleset_proxy(text, prefix):
    text = re.sub(
        r'(?m)^(\s*external-ui-url:\s*["\']?)([^"\'\r\n]+)(["\']?)',
        lambda m: f"{m.group(1)}{apply_mirror_prefix(m.group(2), prefix)}{m.group(3)}",
        text,
    )
    start = re.search(r"(?m)^rule-providers:[ \t]*\r?$", text)
    if not start:
        return text
    tail = text[start.end():]
    stop = re.search(r"(?m)^[^\s#]", tail)
    section_end = start.end() + (stop.start() if stop else len(tail))
    section = re.sub(
        r"(?m)^(\s+url: )([^\r\n]+)",
        lambda m: m.group(1) + apply_mirror_prefix(m.group(2), prefix),
        text[start.end():section_end],
    )
    return text[:start.end()] + section + text[section_end:]


def infer_ruleset_format(url):
    path = re.split(r"[?#]", url, maxsplit=1)[0].lower()
    if path.endswith(".mrs"):
        return "mrs"
    if path.endswith((".yaml", ".yml")):
        return "yaml"
    return "text"


def _extract_mirror_host(prefix):
    if not prefix:
        return None
    return urllib.parse.urlsplit(prefix).hostname


def _render_proxy_providers_slot(common_cfg, profile):
    subs = common_cfg["subscribes"]
    enabled = bool(subs.get("enabled", False))
    urls = subs.get("urls", [])
    valid_subs = [str(s).strip() for s in (urls if enabled else []) if str(s).strip() and not is_placeholder(s)]

    if valid_subs:
        lines = ["# proxy-providers", "proxy-providers:"]
        for i, url in enumerate(valid_subs):
            escaped = url.replace("'", "''")
            lines.extend([
                f"  Subscribe_{i}:",
                "    type: http",
                f"    url: '{escaped}'",
                f"    path: ./proxy_providers/subscribe_{i}.yaml",
                "    interval: 86400",
                "    health-check:",
                "      enable: true",
                "      url: https://www.gstatic.com/generate_204",
                "      interval: 300",
            ])
        return "\n".join(lines) + "\n", len(valid_subs)

    if profile.get("proxy_providers_placeholder"):
        template = "\n".join([
            "# proxy-providers",
            "# proxy-providers:",
            "#   Subscribe_0:",
            "#     type: http",
            '#     url: "https://example.com/sub"',
            "#     path: ./proxy_providers/subscribe_0.yaml",
            "#     interval: 86400",
            "#     health-check:",
            "#       enable: true",
            "#       url: https://www.gstatic.com/generate_204",
            "#       interval: 300",
        ])
        return template + "\n", 0

    return "", 0


def _build_tailscale_proxy(ts_profile_cfg):
    proxy = {
        "name": "Tailscale",
        "type": "tailscale",
        "hostname": str(ts_profile_cfg.get("hostname", "mihomo")).strip() or "mihomo",
    }
    ts_url = str(ts_profile_cfg.get("control_url", "")).strip()
    if ts_url and not is_placeholder(ts_url):
        proxy["control-url"] = ts_url
    ts_key = str(ts_profile_cfg.get("auth_key", "")).strip()
    if ts_key and not is_placeholder(ts_key):
        proxy["auth-key"] = ts_key
    ts_dialer = str(ts_profile_cfg.get("dialer_proxy", "")).strip()
    if ts_dialer and not is_placeholder(ts_dialer):
        proxy["dialer-proxy"] = ts_dialer
    proxy["ephemeral"] = bool(ts_profile_cfg.get("ephemeral", False))
    proxy["accept-routes"] = bool(ts_profile_cfg.get("accept_routes", True))
    proxy["udp"] = True
    return proxy


def _render_landing_proxies(common_cfg):
    """Render landing node proxy definitions (with dialer-proxy), for the proxies: slot."""
    landing = common_cfg.get("landing", {})
    if not landing or not bool(landing.get("enabled", False)):
        return None
    dialer = str(landing.get("dialer_proxy", "Proxy") or "Proxy").strip()
    host = str(landing.get("host", "") or "").strip()
    blocks = []
    for node in landing.get("nodes", []):
        if not isinstance(node, dict):
            continue
        adapter = get_adapter(node["type"])
        proxy = adapter.to_mihomo_proxy(node, host)
        proxy["dialer-proxy"] = dialer
        blocks.append("\n".join(emit_yaml_list_item_mapping(proxy, indent=2, force_quote_keys=("password", "short-id"))))
    return "\n\n".join(blocks) if blocks else None


def _render_landing_group_slot(common_cfg):
    """Render the Landing select group (hidden when landing disabled).

    The Landing group is the single-channel switch: when enabled it becomes the
    target of ALL proxy rules (full inheritance, no per-site split), and it is
    listed with a trailing 'Proxy' so users can one-click fall back to the main
    (A) exit. Landing nodes (e.g. US) must NOT appear in Proxy/Auto, otherwise
    a loop forms: US(dialer Proxy) -> Proxy -> US -> ...
    """
    landing = common_cfg.get("landing", {})
    if not landing or not bool(landing.get("enabled", False)):
        return ""
    nodes = [n for n in landing.get("nodes", []) if isinstance(n, dict) and str(n.get("name", "")).strip()]
    if not nodes:
        return ""

    dialer = str(landing.get("dialer_proxy", "Proxy") or "Proxy").strip()
    candidates = "\n".join(f"      - {yaml_scalar(str(n['name']).strip())}" for n in nodes)
    candidates += f"\n      - {yaml_scalar(dialer)}"
    candidates += "\n      - Direct"

    return "\n" + "\n".join([
        "  # Landing: single-channel exit switch (rules redirect here when landing.enabled)",
        "  - name: Landing",
        "    type: select",
        "    proxies:",
        candidates,
    ])


def _render_tun_profile_slot(profile):
    tun_cfg = profile.get("tun", {})
    lines = []
    auto_redirect = tun_cfg.get("auto_redirect")
    if auto_redirect is not None:
        lines.append(f"  auto-redirect: {yaml_scalar(bool(auto_redirect))}")

    lines.append("  auto-detect-interface: true")
    lines.append(f"  strict-route: {yaml_scalar(bool(tun_cfg.get('strict_route', True)))}")
    lines.append("  route-exclude-address:")
    for cidr in PRIVATE_CIDRS:
        lines.append(f"    - {cidr}")
    if profile.get("tailscale_mode") != "native":
        lines.append(f"    - {TAILSCALE_V4_CIDR}")
        if not profile["v4only"]:
            lines.append(f"    - {TAILSCALE_V6_CIDR}")
    return "\n".join(lines)


def _render_proxies_slot(enabled_inbounds, server_host, ts_profile_cfg, native_tailscale, common_cfg):
    blocks = []
    for node in enabled_inbounds:
        adapter = get_adapter(node["type"])
        proxy = adapter.to_mihomo_proxy(node, server_host)
        lines = emit_yaml_list_item_mapping(proxy, indent=2, force_quote_keys=("password", "short-id"))
        blocks.append("\n".join(lines))

    direct_lines = emit_yaml_list_item_mapping({"name": "Direct", "type": "direct", "udp": True}, indent=2)
    blocks.append("\n".join(direct_lines))

    if native_tailscale:
        ts_proxy = _build_tailscale_proxy(ts_profile_cfg)
        ts_lines = emit_yaml_list_item_mapping(ts_proxy, indent=2, force_quote_keys=("auth-key",))
        blocks.append("\n".join(ts_lines))

    landing_blocks = _render_landing_proxies(common_cfg)
    if landing_blocks:
        blocks.append(landing_blocks)

    return "\n\n".join(blocks)


def _render_rules_slot(common_cfg):
    """Return (entry_slot, exit_slot) for the active forward target.

    When client.common.landing.enabled, ALL proxy-bound rules are rewritten to
    target the Landing group (single-channel full inheritance). Direct/CN rules
    stay untouched. The adblock RULE-SET slot sits between entry and exit so the
    whitelisting semantics (custom_direct/custom_proxy before REJECT) are kept.
    """
    landing = common_cfg.get("landing", {})
    active_target = "Landing" if (landing and bool(landing.get("enabled", False))) else "Proxy"

    entry = "\n".join([
        "  - RULE-SET,custom_direct,Direct",
        "  # drop non-CN QUIC (UDP 443) for HTTP/2 fallback",
        "  - AND,((NETWORK,udp),(DST-PORT,443),(NOT,((RULE-SET,cn_domain)))),REJECT",
        f"  - RULE-SET,custom_proxy,{active_target}",
    ])

    # Preserve the original interleaved order: CN-specific rule-sets (microsoftcn /
    # applecn / steamcn / cn) must stay BEFORE their generic proxy counterparts so
    # CN domains keep matching Direct first. ("P" = routed to active_target,
    # "D" = kept as Direct; third element = trailing no-resolve flag for IP rules.)
    ordered = [
        ("RULE-SET,ai_domain", "P", ""),
        ("RULE-SET,youtube_domain", "P", ""),
        ("RULE-SET,google_domain", "P", ""),
        ("RULE-SET,github_domain", "P", ""),
        ("RULE-SET,onedrive_domain", "P", ""),
        ("RULE-SET,microsoftcn_domain", "D", ""),
        ("RULE-SET,microsoft_domain", "P", ""),
        ("RULE-SET,applecn_domain", "D", ""),
        ("RULE-SET,apple_domain", "P", ""),
        ("RULE-SET,telegram_domain", "P", ""),
        ("RULE-SET,tiktok_domain", "P", ""),
        ("RULE-SET,netflix_domain", "P", ""),
        ("RULE-SET,paypal_domain", "P", ""),
        ("RULE-SET,binance_domain", "P", ""),
        ("RULE-SET,okx_domain", "P", ""),
        ("RULE-SET,usd_domain", "P", ""),
        ("RULE-SET,steamcn_domain", "D", ""),
        ("RULE-SET,steam_domain", "P", ""),
        ("RULE-SET,cn!_domain", "P", ""),
        ("RULE-SET,cn_domain", "D", ""),
        ("RULE-SET,google_ip", "P", ",no-resolve"),
        ("RULE-SET,apple_ip", "P", ",no-resolve"),
        ("RULE-SET,telegram_ip", "P", ",no-resolve"),
        ("RULE-SET,netflix_ip", "P", ",no-resolve"),
        ("RULE-SET,cn_ip", "D", ""),
    ]

    ordered_lines = []
    for body, kind, suffix in ordered:
        tgt = "Direct" if kind == "D" else active_target
        ordered_lines.append(f"  - {body},{tgt}{suffix}")
    exit_text = "\n".join(ordered_lines) + f"\n\n  - MATCH,{active_target}"

    # entry/exit slots carry their own leading blank line between the adblock
    # slot and the domain/IP rules; the template keeps the three slot markers
    # adjacent so empty adblock collapses to exactly one blank line.
    return entry, "\n" + exit_text

    tun_cfg = profile.get("tun", {})
    lines = []
    auto_redirect = tun_cfg.get("auto_redirect")
    if auto_redirect is not None:
        lines.append(f"  auto-redirect: {yaml_scalar(bool(auto_redirect))}")

    lines.append("  auto-detect-interface: true")
    lines.append(f"  strict-route: {yaml_scalar(bool(tun_cfg.get('strict_route', True)))}")
    lines.append("  route-exclude-address:")
    for cidr in PRIVATE_CIDRS:
        lines.append(f"    - {cidr}")
    if profile.get("tailscale_mode") != "native":
        lines.append(f"    - {TAILSCALE_V4_CIDR}")
        if not profile["v4only"]:
            lines.append(f"    - {TAILSCALE_V6_CIDR}")
    return "\n".join(lines)


def _render_mirror_slots(prefix, v4only):
    host = _extract_mirror_host(prefix)
    if not host:
        return "", []

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if ip.version == 4:
            rules = [
                "  # direct mirror to avoid cold-start deadlock",
                f"  - IP-CIDR,{ip.compressed}/32,Direct,no-resolve",
            ]
        elif not v4only:
            rules = [
                "  # direct mirror to avoid cold-start deadlock",
                f"  - IP-CIDR6,{ip.compressed}/128,Direct,no-resolve",
            ]
        else:
            rules = []
        return "", rules

    dns_policy = "\n".join([
        f"    '{host},+.{host}':",
        "      - https://dns.alidns.com/dns-query#disable-qtype-65=true",
        "      - https://doh.pub/dns-query#disable-qtype-65=true",
    ])
    rules = ["  # direct mirror to avoid cold-start deadlock"]
    if host == "gh-proxy.com" or host.endswith(".gh-proxy.com"):
        rules.append("  - DOMAIN-KEYWORD,gh-proxy,Direct")
    rules.append(f"  - DOMAIN-SUFFIX,{host},Direct")
    return dns_policy, rules


def _render_headscale_slots(headscale_cfg, native_tailscale, v4only):
    if not bool(headscale_cfg.get("enabled", False)):
        return "", "", ""

    hs_host = str(headscale_cfg.get("host", "")).strip()
    if is_placeholder(hs_host):
        hs_host = ""
    hs_domain = str(headscale_cfg.get("magic_dns_domain", "")).strip()
    if is_placeholder(hs_domain):
        hs_domain = ""
    hs_ips = parse_headscale_ips(headscale_cfg.get("ips", []))
    if not hs_host and not hs_domain and not hs_ips:
        return "", "", ""

    magic_dns_server = "ts://Tailscale" if native_tailscale else "100.100.100.100"
    magic_dns_target = "Tailscale" if native_tailscale else "Direct"

    policy_slot = ""
    filter_slot = ""
    if hs_host or hs_domain:
        policy_lines = ["    # headscale:start"]
        if hs_host:
            policy_lines.extend([
                f"    '{hs_host},+.{hs_host}':",
                "      - https://dns.alidns.com/dns-query#disable-qtype-65=true",
                "      - https://doh.pub/dns-query#disable-qtype-65=true",
            ])
        if hs_domain:
            policy_lines.extend([
                f"    '+.{hs_domain}':",
                f"      - {magic_dns_server}",
            ])
        policy_lines.append("    # headscale:end")
        policy_slot = "\n".join(policy_lines)

        filter_lines = ["    # headscale:start"]
        if hs_host:
            filter_lines.extend([f"    - '{hs_host}'", f"    - '+.{hs_host}'"])
        if hs_domain:
            filter_lines.append(f"    - '+.{hs_domain}'")
        filter_lines.append("    # headscale:end")
        filter_slot = "\n".join(filter_lines)

    rule_items = []
    if hs_host:
        rule_items.append(f"  - DOMAIN-SUFFIX,{hs_host},Direct")
    for net in hs_ips:
        if net.version == 4:
            rule_items.append(f"  - IP-CIDR,{net},Direct,no-resolve")
        elif not v4only:
            rule_items.append(f"  - IP-CIDR6,{net},Direct,no-resolve")
    if hs_domain:
        rule_items.append(f"  - DOMAIN-SUFFIX,{hs_domain},{magic_dns_target}")

    rules_slot = ""
    if rule_items:
        rules_slot = "\n".join(["  # headscale:start", *rule_items, "  # headscale:end"])

    return policy_slot, filter_slot, rules_slot


def _render_bootstrap_rules_slot(native_tailscale, v4only, mirror_rules):
    chunks = []
    if native_tailscale:
        if not v4only:
            chunks.append([
                f"  - IP-CIDR,{TAILSCALE_V4_CIDR},Tailscale,no-resolve",
                f"  - IP-CIDR6,{TAILSCALE_V6_CIDR},Tailscale,no-resolve",
                "  - DOMAIN-SUFFIX,ts.net,Tailscale",
                "  - RULE-SET,tailscale,Direct",
            ])
            if mirror_rules:
                chunks.append(mirror_rules)
            chunks.append([
                "  - RULE-SET,private_ip,Direct,no-resolve",
                "  - RULE-SET,private_domain,Direct",
            ])
        else:
            chunks.append([
                f"  - IP-CIDR,{TAILSCALE_V4_CIDR},Tailscale,no-resolve",
                f"  - IP-CIDR6,{TAILSCALE_V6_CIDR},Tailscale,no-resolve",
                "  - DOMAIN-SUFFIX,ts.net,Tailscale",
            ])
            if mirror_rules:
                chunks.append(mirror_rules)
            chunks.append([
                "  - RULE-SET,private_ip,Direct,no-resolve",
                "  - RULE-SET,private_domain,Direct",
            ])
            chunks.append([
                "  # reject public IPv6 for IPv4-only fallback",
                "  - IP-CIDR6,::/0,REJECT,no-resolve",
            ])
            chunks.append([
                "  - RULE-SET,tailscale,Direct",
            ])
    else:
        if not v4only:
            chunks.append(["  - RULE-SET,tailscale,Direct"])
            if mirror_rules:
                chunks.append(mirror_rules)
            chunks.append([
                "  - RULE-SET,private_ip,Direct,no-resolve",
                "  - RULE-SET,private_domain,Direct",
            ])
        else:
            if mirror_rules:
                chunks.append(mirror_rules)
            chunks.append([
                "  - RULE-SET,private_ip,Direct,no-resolve",
                "  - RULE-SET,private_domain,Direct",
                f"  - IP-CIDR6,{TAILSCALE_V6_CIDR},Direct,no-resolve",
            ])
            chunks.append([
                "  # reject public IPv6 for IPv4-only fallback",
                "  - IP-CIDR6,::/0,REJECT,no-resolve",
            ])
            chunks.append([
                "  - RULE-SET,tailscale,Direct",
            ])

    return "\n\n".join("\n".join(c) for c in chunks)


def _render_adblock_slots(common_cfg):
    adblock = common_cfg["adblock"]
    if not bool(adblock.get("enabled", False)):
        return "", ""
    url = normalize_url(str(adblock.get("rule_url", "")).strip())
    if not url or is_placeholder(url):
        return "", ""

    fmt = infer_ruleset_format(url)
    rule_slot = "\n".join([
        "  # adblock:start",
        "  - RULE-SET,adblock,REJECT",
        "  # adblock:end",
    ])
    provider_slot = "\n".join([
        "  # adblock:start",
        "  adblock:",
        "    type: http",
        "    interval: 86400",
        "    behavior: domain",
        f"    format: {fmt}",
        f"    url: {url}",
        "  # adblock:end",
    ])
    return rule_slot, provider_slot


def _apply_slots(template, slots):
    found = set()

    def repl(match):
        name = match.group(1)
        if name not in slots:
            raise ValueError(f"Unknown template slot '@slot:{name}' in client/mihomo-base.yaml; aborted.")
        found.add(name)
        val = slots[name]
        if not val:
            return ""
        ends_nl = match.group(0).endswith("\n")
        return val + ("\n" if ends_nl else "")

    rendered = SLOT_LINE_RE.sub(repl, template)
    missing = sorted(set(slots) - found)
    if missing:
        raise ValueError(f"Missing expected slots in client/mihomo-base.yaml: {', '.join(missing)}; aborted.")
    return rendered


def render_client_profile(base_template, profile, config, enabled_inbounds):
    common_cfg = config["client"]["common"]
    ts_profile_cfg = config["client"]["profiles"].get("tailscale", {})
    server_host = str(config["server"]["common"].get("host", "")).strip()
    net_cfg = profile["network"]
    dns_cfg = profile["dns"]
    native_ts = profile.get("tailscale_mode") == "native"
    v4only = bool(profile["v4only"])
    prefix = resolve_ruleset_prefix(common_cfg)

    pp_slot, sub_count = _render_proxy_providers_slot(common_cfg, profile)
    proxies_slot = _render_proxies_slot(enabled_inbounds, server_host, ts_profile_cfg, native_ts, common_cfg)

    general_slot = "\n".join([
        f"allow-lan: {yaml_scalar(bool(net_cfg.get('allow_lan', False)))}",
        f"bind-address: {yaml_scalar(net_cfg.get('bind_address', '127.0.0.1'))}",
        f"ipv6: {yaml_scalar(not v4only)}",
    ])

    controller_slot = "\n".join([
        f"external-controller: {net_cfg['controller']}",
        f"secret: {yaml_scalar(common_cfg['api_secret'], force_quote=True)}",
    ])

    tun_slot = _render_tun_profile_slot(profile)

    dns_listen = dns_cfg.get("listen")
    dns_listen_slot = f"  listen: {dns_listen}" if dns_listen else ""
    dns_ipv6_slot = f"  ipv6: {yaml_scalar(not v4only)}"
    dns_ttl_slot = f"  fake-ip-ttl: {int(dns_cfg.get('fake_ip_ttl', 1))}"
    dns_ts_magic_slot = f"      - {'ts://Tailscale' if native_ts else '100.100.100.100'}"

    dns_mirror_slot, mirror_rules = _render_mirror_slots(prefix, v4only)
    hs_policy_slot, hs_filter_slot, hs_rules_slot = _render_headscale_slots(
        common_cfg["headscale"], native_ts, v4only
    )

    proxy_group_lines = [f"      - {yaml_scalar(str(n['name']).strip())}" for n in enabled_inbounds]
    proxy_group_lines.append("      - Direct")
    if sub_count:
        proxy_group_lines.append("    use:")
        proxy_group_lines.extend(f"      - Subscribe_{i}" for i in range(sub_count))
    proxy_group_slot = "\n".join(proxy_group_lines)

    auto_nodes = [n for n in enabled_inbounds if get_client_auto(n)]
    auto_group_lines = [f"      - {yaml_scalar(str(n['name']).strip())}" for n in auto_nodes]
    auto_group_lines.append("      - Direct")
    auto_group_slot = "\n".join(auto_group_lines)

    bootstrap_rules_slot = _render_bootstrap_rules_slot(native_ts, v4only, mirror_rules)
    adblock_rule_slot, adblock_provider_slot = _render_adblock_slots(common_cfg)
    rules_entry_slot, rules_exit_slot = _render_rules_slot(common_cfg)
    landing_group_slot = _render_landing_group_slot(common_cfg)

    slots = {
        "proxy-providers": pp_slot,
        "proxies": proxies_slot,
        "general": general_slot,
        "controller": controller_slot,
        "tun-profile": tun_slot,
        "dns-listen": dns_listen_slot,
        "dns-ipv6": dns_ipv6_slot,
        "dns-fake-ip-ttl": dns_ttl_slot,
        "dns-headscale-policy": hs_policy_slot,
        "dns-ts-magic": dns_ts_magic_slot,
        "dns-mirror-policy": dns_mirror_slot,
        "dns-headscale-filter": hs_filter_slot,
        "proxy-group-nodes": proxy_group_slot,
        "auto-group-nodes": auto_group_slot,
        "landing-group": landing_group_slot,
        "rules-headscale": hs_rules_slot,
        "rules-bootstrap": bootstrap_rules_slot,
        "rules-entry": rules_entry_slot,
        "rules-adblock": adblock_rule_slot,
        "rules-exit": rules_exit_slot,
        "rule-providers-adblock": adblock_provider_slot,
    }

    rendered = _apply_slots(base_template, slots)
    return apply_ruleset_proxy(rendered, prefix)


def render_nodes_yaml(config, enabled_inbounds):
    """Render standalone Mihomo proxy-provider node list (remote proxies only)."""
    server_host = str(config["server"]["common"].get("host", "")).strip()
    blocks = []
    for node in enabled_inbounds:
        adapter = get_adapter(node["type"])
        proxy = adapter.to_mihomo_proxy(node, server_host)
        lines = emit_yaml_list_item_mapping(proxy, indent=2, force_quote_keys=("password", "short-id"))
        blocks.append("\n".join(lines))
    return "proxies:\n" + "\n\n".join(blocks)


def render_v2ray_nodes(config, enabled_inbounds):
    """Render standard share URIs for all enabled inbounds supporting URI export."""
    server_host = str(config["server"]["common"].get("host", "")).strip()
    uris = []
    for node in enabled_inbounds:
        adapter = get_adapter(node["type"])
        uri = adapter.to_share_uri(node, server_host)
        if uri:
            uris.append(uri)
    return "\n".join(uris)
