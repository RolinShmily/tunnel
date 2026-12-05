# -*- coding: utf-8 -*-
"""Server topology renderer for sing-box JSON configs (direct / forward pair)."""

import copy
import ipaddress
import json
import os
import re

from .protocols import get_adapter, resolve_inbound_tags
from .schema import has_client_host_override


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

    else:
        raise ValueError(f"Unsupported server role '{role}'; aborted.")

    return json.dumps(cfg, indent=2, ensure_ascii=False)
