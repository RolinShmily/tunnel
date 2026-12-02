# -*- coding: utf-8 -*-
"""Server topology renderer for sing-box JSON configs (direct / forward pair / relay pair)."""

import copy
import ipaddress
import json
import os
import re

from .protocols import get_adapter, is_placeholder, resolve_inbound_tags
from .schema import DEFAULT_RELAY_ROUTE, RELAY_RULE_SET_PRESETS, has_client_host_override


def load_server_spec(repo_root):
    server_dir = os.path.join(repo_root, "server")
    base_path = os.path.join(server_dir, "sing-box-base.json")
    profiles_path = os.path.join(server_dir, "profiles.json")

    with open(base_path, "r", encoding="utf-8") as f:
        base_config = json.load(f)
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
            raise ValueError(f"Invalid server profile '{prof_id}' in {profiles_path}; aborted.")
        desc = cfg.get("description", "")

        for stack_id, stack_cfg in raw_stacks.items():
            if not isinstance(stack_cfg, dict) or "suffix" not in stack_cfg or not stack_cfg.get("listen"):
                raise ValueError(f"Invalid stack '{stack_id}' in {profiles_path}; aborted.")
            suffix = str(stack_cfg["suffix"])
            profiles.append({
                "id": f"server-{prof_id}{suffix}",
                "profile_key": prof_id,
                "role": prof_id,
                "side": "entry",
                "stack": stack_id,
                "listen": str(stack_cfg["listen"]),
                "reject_ipv6": bool(stack_cfg.get("reject_ipv6", False)),
                "output_filename": f"{cfg['filename']}{suffix}.json",
                "description": desc,
            })

        landing_fname = cfg.get("landing_filename")
        if landing_fname:
            for stack_id, stack_cfg in raw_stacks.items():
                suffix = str(stack_cfg["suffix"])
                profiles.append({
                    "id": f"server-{prof_id}-landing{suffix}",
                    "profile_key": prof_id,
                    "role": f"{prof_id}-landing",
                    "side": "landing",
                    "stack": stack_id,
                    "listen": str(stack_cfg["listen"]),
                    "reject_ipv6": bool(stack_cfg.get("reject_ipv6", False)),
                    "output_filename": f"{landing_fname}{suffix}.json",
                    "description": f"Landing partner for {prof_id}",
                })

    return base_config, profiles


def _is_ip_literal(host):
    stripped = str(host or "").strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        stripped = stripped[1:-1]
    try:
        ipaddress.ip_address(stripped)
        return True
    except ValueError:
        return False


def _inject_local_dns(cfg, route, reject_ipv6):
    """Inject sing-box 1.12+ typed local DNS server and route.default_domain_resolver."""
    new_cfg = {}
    for key, val in cfg.items():
        new_cfg[key] = val
        if key == "log":
            new_cfg["dns"] = {
                "servers": [
                    {
                        "tag": "local-dns",
                        "type": "local",
                    }
                ]
            }
    resolver = {"server": "local-dns"}
    if reject_ipv6:
        resolver["strategy"] = "ipv4_only"
    new_route = {"default_domain_resolver": resolver}
    for key, val in route.items():
        if key != "default_domain_resolver":
            new_route[key] = val
    return new_cfg, new_route


def _prepend_ipv6_reject(cfg):
    route = cfg.setdefault("route", {})
    existing_rules = list(route.get("rules", []))
    v6_reject = {
        "ip_version": 6,
        "action": "reject",
        "no_drop": True,
    }
    new_route = {"rules": [v6_reject, *existing_rules]}
    for key, val in route.items():
        if key != "rules":
            new_route[key] = val
    cfg["route"] = new_route


def _build_forward_inbounds(enabled_inbounds, listen, landing_host):
    inbounds = []
    used_tags = set()
    for idx, node in enumerate(enabled_inbounds):
        if has_client_host_override(node):
            continue
        adapter = get_adapter(node["type"])
        slug = re.sub(r"[^a-z0-9]+", "-", str(node["name"]).strip().lower()).strip("-") or str(idx)
        tag = f"fwd-{slug}-in"
        if tag in used_tags:
            tag = f"fwd-{slug}-{idx}-in"
        used_tags.add(tag)
        port = int(node["port"])
        inbounds.append({
            "tag": tag,
            "type": "direct",
            "listen": listen,
            "listen_port": port,
            "network": adapter.transport_l4,
            "override_address": landing_host,
            "override_port": port,
        })
    return inbounds


def _resolve_relay_rule_sets(raw_sets, download_detour):
    rule_sets = []
    seen_tags = set()
    custom_idx = 0

    for item in raw_sets:
        val = str(item).strip()
        if not val or is_placeholder(val):
            continue
        lower = val.lower()
        if lower in RELAY_RULE_SET_PRESETS:
            tag, url = RELAY_RULE_SET_PRESETS[lower]
            fmt = "binary"
        else:
            path_part = re.split(r"[?#]", val, maxsplit=1)[0]
            base = os.path.splitext(os.path.basename(path_part))[0].lower()
            slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-") or str(custom_idx)
            tag = f"custom-{slug}"
            if tag in seen_tags:
                tag = f"custom-{slug}-{custom_idx}"
            custom_idx += 1
            url = val
            fmt = "source" if path_part.lower().endswith(".json") else "binary"

        if tag in seen_tags:
            continue
        seen_tags.add(tag)
        rule_sets.append({
            "type": "remote",
            "tag": tag,
            "format": fmt,
            "url": url,
            "download_detour": download_detour,
            "update_interval": "1d",
        })
    return rule_sets


def _resolve_landing_domains(raw_domains):
    domains = []
    seen = set()
    for item in raw_domains:
        val = str(item).strip().lower()
        if not val or is_placeholder(val) or val in seen:
            continue
        seen.add(val)
        domains.append(val)
    return domains


def _render_relay_entry(cfg, listen, reject_ipv6, config, enabled_inbounds):
    relay_cfg = config["server"]["profiles"]["relay"]
    landing_cfg = relay_cfg["landing"]
    landing_host = str(landing_cfg["host"]).strip()
    landing_inbound = landing_cfg["inbound"]

    tags = resolve_inbound_tags(enabled_inbounds)
    cfg["inbounds"] = [
        get_adapter(node["type"]).to_singbox_inbound(node, listen=listen, tag=tag)
        for node, tag in zip(enabled_inbounds, tags)
    ]
    landing_out = get_adapter(landing_inbound["type"]).to_singbox_outbound(
        landing_inbound, default_host=landing_host, tag="landing-out"
    )
    landing_server = landing_out["server"]
    cfg["outbounds"] = [landing_out, *cfg.get("outbounds", [])]

    route_cfg = relay_cfg.get("route", DEFAULT_RELAY_ROUTE)
    default_out = str(route_cfg.get("default", "direct")).strip().lower()
    download_detour = str(route_cfg.get("download_detour", "direct")).strip()
    base_rules = list(cfg.get("route", {}).get("rules", []))

    if default_out == "landing":
        route = {}
        if base_rules:
            route["rules"] = base_rules
        route["final"] = "landing-out"
        if not _is_ip_literal(landing_server):
            cfg, route = _inject_local_dns(cfg, route, reject_ipv6)
        cfg["route"] = route
        return cfg

    rule_sets = _resolve_relay_rule_sets(route_cfg.get("landing_rule_sets", []), download_detour)
    domains = _resolve_landing_domains(route_cfg.get("landing_domains", []))

    rules = list(base_rules)
    if rule_sets:
        rules.append({
            "rule_set": [rs["tag"] for rs in rule_sets],
            "outbound": "landing-out",
        })
    if domains:
        rules.append({
            "domain_suffix": domains,
            "outbound": "landing-out",
        })
    if reject_ipv6:
        rules.append({
            "ip_version": 6,
            "action": "reject",
            "no_drop": True,
        })

    route = {}
    if rule_sets:
        route["rule_set"] = rule_sets
    if rules:
        route["rules"] = rules
    route["final"] = "direct"

    need_local_dns = (not _is_ip_literal(landing_server)) or (bool(rule_sets) and download_detour == "direct")
    if need_local_dns:
        cfg, route = _inject_local_dns(cfg, route, reject_ipv6)
    cfg["route"] = route
    return cfg


def render_server_profile(base_config, profile, config, enabled_inbounds):
    cfg = copy.deepcopy(base_config)
    role = profile["role"]
    listen = str(profile["listen"])
    reject_ipv6 = bool(profile.get("reject_ipv6", False))

    if role in ("direct", "forward-landing"):
        tags = resolve_inbound_tags(enabled_inbounds)
        cfg["inbounds"] = [
            get_adapter(node["type"]).to_singbox_inbound(node, listen=listen, tag=tag)
            for node, tag in zip(enabled_inbounds, tags)
        ]
        if reject_ipv6:
            _prepend_ipv6_reject(cfg)

    elif role == "forward":
        landing_host = str(config["server"]["profiles"]["forward"]["landing_host"]).strip()
        cfg["inbounds"] = _build_forward_inbounds(enabled_inbounds, listen, landing_host)
        route = dict(cfg.get("route", {}))
        route["final"] = "direct"
        if not _is_ip_literal(landing_host):
            cfg, route = _inject_local_dns(cfg, route, reject_ipv6)
        cfg["route"] = route

    elif role == "relay":
        cfg = _render_relay_entry(cfg, listen, reject_ipv6, config, enabled_inbounds)

    elif role == "relay-landing":
        landing_inbound = config["server"]["profiles"]["relay"]["landing"]["inbound"]
        tags = resolve_inbound_tags([landing_inbound])
        cfg["inbounds"] = [
            get_adapter(landing_inbound["type"]).to_singbox_inbound(
                landing_inbound, listen=listen, tag=tags[0]
            )
        ]
        if reject_ipv6:
            _prepend_ipv6_reject(cfg)

    else:
        raise ValueError(f"Unsupported server role '{role}'; aborted.")

    return json.dumps(cfg, indent=2, ensure_ascii=False)
