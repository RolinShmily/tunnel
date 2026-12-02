"""Target parsing and read-only host inspection."""

from __future__ import annotations

import datetime as _dt
import ipaddress
import os
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .catalog import ToolSpec

TargetMode = Literal["local", "ssh", "ip"]


@dataclass
class TargetConfig:
    mode: TargetMode = "local"
    ssh_dest: str = ""
    ssh_port: int | None = None
    ssh_user: str = ""
    host: str = ""
    resolved_ip: str = ""
    label: str = ""
    default_port: int = 443

    def display_title(self) -> str:
        if self.mode == "local":
            ip_part = f" (公网 IP: {self.resolved_ip})" if self.resolved_ip else ""
            base = f"[本机直跑]{ip_part}"
        elif self.mode == "ssh":
            port_part = f":{self.ssh_port}" if self.ssh_port else ""
            ip_part = f" -> {self.resolved_ip}" if self.resolved_ip and self.resolved_ip != self.ssh_dest else ""
            base = f"[SSH 远程] {self.ssh_dest}{port_part}{ip_part}"
        else:
            ip_part = f" ({self.resolved_ip})" if self.resolved_ip and self.resolved_ip != self.host else ""
            base = f"[仅外部 IP] {self.host}{ip_part}"
        return f"{base} · {self.label}" if self.label else base

    def effective_lookup_host(self) -> str:
        return self.resolved_ip or self.host or ""

    def can_run_vps_cmd(self) -> bool:
        return self.mode in ("local", "ssh")


def is_ip_literal(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
        return True
    except ValueError:
        return False


def resolve_host_ip(host: str) -> str:
    cleaned = host.strip().strip("[]")
    if not cleaned:
        return ""
    if is_ip_literal(cleaned):
        return cleaned
    try:
        infos = socket.getaddrinfo(cleaned, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return ""
    # Prefer IPv4 for lookup panels.
    for family in (socket.AF_INET, socket.AF_INET6):
        for info in infos:
            if info[0] == family:
                return str(info[4][0])
    return ""


def resolve_ssh_endpoint(
    ssh_dest: str,
    explicit_port: int | None = None,
) -> tuple[str, int | None, str]:
    # ssh -G resolves SSH config aliases without reading keys or connecting.
    fallback_host = ssh_dest.rsplit("@", 1)[-1].strip("[]")
    fallback_user = ssh_dest.split("@", 1)[0].strip() if "@" in ssh_dest else ""
    if not shutil.which("ssh"):
        return fallback_host, explicit_port, fallback_user

    argv = ["ssh", "-G"]
    if explicit_port is not None:
        argv.extend(["-p", str(explicit_port)])
    argv.append(ssh_dest)

    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return fallback_host, explicit_port, fallback_user

    if proc.returncode != 0:
        return fallback_host, explicit_port, fallback_user

    resolved_host = fallback_host
    resolved_port = explicit_port
    resolved_user = fallback_user
    for line in proc.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        key, val = parts[0].lower(), parts[1].strip()
        if key == "hostname" and val:
            resolved_host = val
        elif key == "user" and val:
            resolved_user = val
        elif key == "port" and resolved_port is None:
            try:
                parsed = int(val)
                if parsed != 22:
                    resolved_port = parsed
            except ValueError:
                pass
    return resolved_host, resolved_port, resolved_user


def parse_target_spec(raw: str, label: str = "", default_port: int = 443) -> TargetConfig:
    spec = raw.strip()
    if not spec or spec.lower() == "local":
        return TargetConfig(mode="local", label=label, default_port=default_port)

    if spec.lower().startswith("ssh:"):
        body = spec[4:].strip()
        return build_ssh_target(body, label=label, default_port=default_port)

    if spec.lower().startswith("ip:"):
        host = spec[3:].strip()
        return build_ip_target(host, label=label, default_port=default_port)

    if "@" in spec:
        return build_ssh_target(spec, label=label, default_port=default_port)
    return build_ip_target(spec, label=label, default_port=default_port)


def _split_ssh_dest_port(raw: str) -> tuple[str, int | None]:
    text = raw.strip()
    if text.startswith("[") and "]:" in text:
        host_part, port_str = text.rsplit(":", 1)
        try:
            return host_part.strip("[]"), int(port_str)
        except ValueError:
            return text, None

    if "@" in text:
        user, host_and_port = text.split("@", 1)
        if host_and_port.startswith("[") and "]:" in host_and_port:
            host_only, port_str = host_and_port.rsplit(":", 1)
            try:
                return f"{user}@{host_only.strip('[]')}", int(port_str)
            except ValueError:
                return text, None
        if host_and_port.count(":") == 1:
            host_only, port_str = host_and_port.rsplit(":", 1)
            try:
                return f"{user}@{host_only}", int(port_str)
            except ValueError:
                return text, None
        return text, None

    if text.count(":") == 1:
        host_only, port_str = text.rsplit(":", 1)
        try:
            return host_only, int(port_str)
        except ValueError:
            return text, None
    return text, None


def build_ssh_target(
    raw_dest: str,
    explicit_port: int | None = None,
    label: str = "",
    default_port: int = 443,
) -> TargetConfig:
    dest, parsed_port = _split_ssh_dest_port(raw_dest)
    port = explicit_port if explicit_port is not None else parsed_port
    resolved_host, effective_port, resolved_user = resolve_ssh_endpoint(dest, explicit_port=port)
    resolved_ip = resolve_host_ip(resolved_host)
    return TargetConfig(
        mode="ssh",
        ssh_dest=dest,
        ssh_port=effective_port,
        ssh_user=resolved_user,
        host=resolved_host,
        resolved_ip=resolved_ip,
        label=label,
        default_port=default_port,
    )


def build_ip_target(host: str, label: str = "", default_port: int = 443) -> TargetConfig:
    cleaned = host.strip().strip("[]")
    resolved_ip = resolve_host_ip(cleaned)
    return TargetConfig(
        mode="ip",
        host=cleaned,
        resolved_ip=resolved_ip or cleaned,
        label=label,
        default_port=default_port,
    )


def detect_local_public_ip(timeout: float = 4.0) -> tuple[str, str]:
    ipv4 = ""
    ipv6 = ""
    endpoints = (
        ("v4", "https://api.ipify.org"),
        ("v6", "https://api6.ipify.org"),
    )
    for kind, url in endpoints:
        req = urllib.request.Request(url, headers={"User-Agent": "vps-bench/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                addr = resp.read().decode("utf-8", errors="replace").strip()
            if is_ip_literal(addr):
                if kind == "v4":
                    ipv4 = addr
                else:
                    ipv6 = addr
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return ipv4, ipv6


def check_local_tools() -> dict[str, bool]:
    names = ("ssh", "curl", "bash", "ping", "nexttrace", "iperf3", "speedtest")
    return {name: shutil.which(name) is not None for name in names}


def detect_time_period(now: _dt.datetime | None = None) -> str:
    current = now or _dt.datetime.now()
    if 20 <= current.hour < 23:
        return "晚高峰 (20:00-23:00)"
    return "平峰"


def has_gui_browser() -> bool:
    if os.name == "nt":
        return True
    if os.uname().sysname == "Darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def detect_path_fstype(path: Path) -> str:
    mounts_file = Path("/proc/mounts")
    if not mounts_file.is_file():
        return ""
    try:
        target = str(path.resolve())
        content = mounts_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""

    best_len = -1
    best_fs = ""
    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mp = (
            parts[1]
            .replace("\\040", " ")
            .replace("\\011", "\t")
            .replace("\\012", "\n")
            .replace("\\134", "\\")
        )
        if mp == "/" or target == mp or target.startswith(mp.rstrip("/") + "/"):
            if len(mp) >= best_len:
                best_len = len(mp)
                best_fs = parts[2]
    return best_fs


def check_tool_preflight(
    target: TargetConfig,
    tool: ToolSpec,
    *,
    cwd: Path | None = None,
) -> list[str]:
    if not (tool.requires_root or tool.avoid_tmp or tool.min_free_mb > 0):
        return []

    issues: list[str] = []
    if target.mode == "local":
        if tool.requires_root and hasattr(os, "geteuid") and os.geteuid() != 0:
            issues.append(
                f"当前用户非 root（euid={os.geteuid()}），{tool.name} 需要 root 权限（chroot + mount），请改用 sudo 或 root 运行。"
            )

        work_dir = (cwd or Path.cwd()).resolve()
        fstype = detect_path_fstype(work_dir)
        if tool.avoid_tmp:
            tmp_roots = {Path("/tmp")}
            try:
                tmp_roots.add(Path("/tmp").resolve())
            except OSError:
                pass
            in_tmp = any(work_dir == root or root in work_dir.parents for root in tmp_roots)
            if in_tmp:
                issues.append(
                    f"当前工作目录为 {work_dir}（{fstype or 'unknown'}），不可在 /tmp 下运行 {tool.name}（常为小容量 tmpfs，易因 No space left on device 失败）；请先切换到持久化磁盘目录（如 /root），或手动执行并传 -d <目录>。"
                )
            elif fstype == "tmpfs":
                issues.append(
                    f"当前工作目录 {work_dir} 位于 tmpfs 内存文件系统，不可运行 {tool.name}；请先切换到持久化磁盘目录（如 /root），或手动执行并传 -d <目录>。"
                )

        if tool.min_free_mb > 0:
            try:
                avail_mb = shutil.disk_usage(work_dir).free // (1024 * 1024)
            except OSError:
                avail_mb = None
            if avail_mb is not None and avail_mb < tool.min_free_mb:
                gb_label = f"{tool.min_free_mb / 1024:.1f}"
                issues.append(
                    f"当前目录 {work_dir} 可用磁盘仅 {avail_mb} MB，低于 {tool.name} 所需的约 {tool.min_free_mb} MB（{gb_label} GB）；请切换至空间充足的磁盘目录或手动传 -d <目录>。"
                )

    elif target.mode == "ssh":
        if tool.requires_root and target.ssh_user and target.ssh_user != "root":
            issues.append(
                f"SSH 登录用户为 '{target.ssh_user}'（非 root），{tool.name} 需要 root 权限（chroot + mount），请改用 root 登录目标或在远端用 sudo 手动运行。"
            )

    return issues


def build_readonly_sys_check_cmd() -> str:
    return (
        "echo '=== 系统与内核 ==='; "
        "([ -r /etc/os-release ] && grep -E '^(PRETTY_NAME)=' /etc/os-release | cut -d= -f2- | tr -d '\"' || uname -s); "
        "echo \"内核: $(uname -r) ($(uname -m))\"; "
        "echo '=== CPU / 内存 / 硬盘 ==='; "
        "echo \"CPU: $(nproc 2>/dev/null || echo '?') 核 | $(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ //')\"; "
        "free -h 2>/dev/null | awk 'NR==1 || NR==2 {print}'; "
        "df -h / 2>/dev/null | awk 'NR==1 || NR==2 {print}'; "
        "echo '=== 拥塞控制 (BBR 检查) ==='; "
        "echo \"算法 (tcp_congestion_control): $(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null || cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null || echo '未知')\"; "
        "echo \"队列 (default_qdisc):          $(sysctl -n net.core.default_qdisc 2>/dev/null || cat /proc/sys/net/core/default_qdisc 2>/dev/null || echo '未知')\"; "
        "echo '=== 公网出口 IP (3s 超时) ==='; "
        "echo \"IPv4: $(curl -4s --max-time 3 https://api.ipify.org 2>/dev/null || echo '未检测到')\"; "
        "echo \"IPv6: $(curl -6s --max-time 3 https://api6.ipify.org 2>/dev/null || echo '未检测到')\""
    )
