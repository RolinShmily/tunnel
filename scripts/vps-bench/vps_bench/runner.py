"""Command execution, URL rendering, and wizard command builders."""

from __future__ import annotations

import datetime as _dt
import re
import shlex
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass

from .catalog import ToolSpec
from .probe import TargetConfig, has_gui_browser, is_ip_literal

_BANDWIDTH_RE = re.compile(r"^\d+[KMGkmg]?$")
_SERVER_ID_RE = re.compile(r"^\d+$")


@dataclass
class RunRecord:
    timestamp: str
    tool_id: str
    tool_name: str
    mode: str
    command_preview: str
    returncode: int
    rc_note: str = ""


@dataclass(frozen=True)
class Iperf3Plan:
    server_host: str
    port: int
    reverse: bool
    threads: int
    duration: int
    udp: bool
    udp_bandwidth: str
    server_cmd_persistent: str
    server_cmd_oneshot: str
    client_argv: tuple[str, ...]

    @property
    def client_cmd(self) -> str:
        return shlex.join(self.client_argv)


def format_argv(argv: list[str] | tuple[str, ...]) -> str:
    return shlex.join(argv)


def build_local_argv(shell_cmd: str) -> list[str]:
    if shutil.which("bash"):
        return ["bash", "-lc", shell_cmd]
    return ["sh", "-c", shell_cmd]


def build_vps_shell_cmd(tool: ToolSpec, *, with_preflight: bool = False) -> str:
    if not with_preflight or not (tool.requires_root or tool.avoid_tmp or tool.min_free_mb > 0):
        return tool.upstream_cmd

    tool_label = shlex.quote(tool.name)
    checks: list[str] = ["_nq_err=0"]
    if tool.requires_root:
        root_msg = shlex.quote(f"[前置检查] {tool.name} 需要 root 权限（chroot + mount），请改用 root 或 sudo 运行。")
        checks.append(f'[ "$(id -u)" -eq 0 ] || {{ echo {root_msg} >&2; _nq_err=1; }}')
    if tool.avoid_tmp or tool.min_free_mb > 0:
        checks.append('_nq_cwd="$(pwd -P)"')
    if tool.avoid_tmp:
        checks.append('_nq_fs="$(df -PT . 2>/dev/null | awk \'NR==2{print $2}\')"')
        checks.append(
            f'case "$_nq_cwd" in /tmp|/tmp/*) '
            f'echo "[前置检查] 不可在 $_nq_cwd (${{_nq_fs:-unknown}}) 运行 "{tool_label}"，请先切换到持久化磁盘目录（如 /root）。" >&2; _nq_err=1;; '
            f'*) if [ "$_nq_fs" = "tmpfs" ]; then '
            f'echo "[前置检查] 当前目录 $_nq_cwd 位于 tmpfs，不可运行 "{tool_label}"，请先切换到持久化磁盘目录（如 /root）。" >&2; _nq_err=1; fi;; esac'
        )
    if tool.min_free_mb > 0:
        checks.append("_nq_mb=\"$(df -Pk . 2>/dev/null | awk 'NR==2 && $4 ~ /^[0-9]+$/ {print int($4/1024)}')\"")
        gb_label = f"{tool.min_free_mb / 1024:.1f}"
        checks.append(
            f'if [ -n "$_nq_mb" ] && [ "$_nq_mb" -lt {tool.min_free_mb} ]; then '
            f'echo "[前置检查] 当前目录 $_nq_cwd 可用空间仅 ${{_nq_mb}} MB，低于 "{tool_label}" 所需的约 {tool.min_free_mb} MB（{gb_label} GB）。" >&2; _nq_err=1; fi'
        )
    checks.append('[ "$_nq_err" -eq 0 ] || exit 2')
    checks.append(tool.upstream_cmd)
    return "; ".join(checks)


def build_execution_argv(
    target: TargetConfig,
    shell_cmd: str,
    *,
    interactive: bool = True,
) -> list[str]:
    if target.mode == "local":
        return build_local_argv(shell_cmd)

    if target.mode == "ssh":
        if not target.ssh_dest:
            raise ValueError("SSH 目标地址为空，请先按 [t] 设置 SSH 目标（例如 root@1.2.3.4）。")
        argv = ["ssh"]
        if interactive:
            argv.append("-t")
        if target.ssh_port is not None:
            argv.extend(["-p", str(target.ssh_port)])
        argv.extend([target.ssh_dest, shell_cmd])
        return argv

    raise ValueError(
        "当前目标为【仅外部 IP】模式，无法直接在服务器上跑脚本；请先按 [t] 切换到 SSH 远程或本机模式。"
    )


def run_interactive(argv: list[str]) -> int:
    try:
        proc = subprocess.run(argv, check=False)
        return int(proc.returncode)
    except KeyboardInterrupt:
        print("\n[已中断] 已返回菜单，不影响后续操作。")
        return 130
    except FileNotFoundError as exc:
        missing = exc.filename or argv[0]
        print(f"\n[缺少本地程序] 未找到命令: {missing}")
        return 127
    except OSError as exc:
        print(f"\n[执行失败] {exc}")
        return 1


def now_str() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def render_web_url(tool: ToolSpec, host: str, port: int = 443) -> tuple[str, bool]:
    template = tool.url_template or tool.homepage
    cleaned_host = host.strip().strip("[]")
    if "{host}" not in template:
        return template, False
    if not cleaned_host:
        return tool.homepage, False

    safe_host = urllib.parse.quote(cleaned_host, safe=".:-")
    if tool.needs_port:
        host_for_port = f"[{cleaned_host}]" if (is_ip_literal(cleaned_host) and ":" in cleaned_host) else safe_host
        return template.format(host=host_for_port, port=int(port)), True
    return template.format(host=safe_host, port=int(port)), True


def open_url_safe(url: str) -> bool:
    if not has_gui_browser():
        return False
    try:
        return bool(webbrowser.open(url))
    except (webbrowser.Error, OSError):
        return False


def build_nexttrace_install_cmd() -> str:
    return "curl -sL nxtrace.org/nt | bash"


def build_nexttrace_cmd(dest_host: str, *, auto_install: bool = False) -> str:
    cleaned = dest_host.strip()
    if not cleaned:
        raise ValueError("追踪目标 IP/域名不能为空。")
    quoted = shlex.quote(cleaned)
    if auto_install:
        return f"command -v nexttrace >/dev/null 2>&1 || ({build_nexttrace_install_cmd()}); nexttrace {quoted}"
    return (
        "if ! command -v nexttrace >/dev/null 2>&1; then "
        "echo '未检测到 nexttrace，请先执行: curl -sL nxtrace.org/nt | bash'; exit 127; "
        f"fi; nexttrace {quoted}"
    )


def build_speedtest_install_cmd() -> str:
    return (
        "sudo apt update && sudo apt install -y curl gnupg ca-certificates && "
        "curl -s https://packagecloud.io/install/repositories/ookla/speedtest-cli/script.deb.sh | sudo bash && "
        "sudo apt update && sudo apt install -y speedtest"
    )


def build_speedtest_cmd(action: str, server_id: str = "") -> str:
    guard = (
        "if ! command -v speedtest >/dev/null 2>&1; then "
        "echo '未检测到官方 Ookla speedtest，请在向导中选择安装或手动按官方教程安装'; exit 127; fi; "
    )
    if action == "auto":
        return guard + "speedtest --accept-license --accept-gdpr"
    if action == "list":
        return guard + "speedtest --accept-license --accept-gdpr -L"
    if action == "server":
        sid = server_id.strip()
        if not _SERVER_ID_RE.fullmatch(sid):
            raise ValueError("测速节点 ID 必须是纯数字（可先运行列出节点 -L 查看）。")
        return guard + f"speedtest --accept-license --accept-gdpr -s {sid}"
    raise ValueError(f"不支持的 speedtest 动作: {action}")


def build_iperf3_plan(
    *,
    server_host: str,
    port: int = 5201,
    reverse: bool = True,
    threads: int = 1,
    duration: int = 30,
    udp: bool = False,
    udp_bandwidth: str = "200M",
) -> Iperf3Plan:
    cleaned_host = server_host.strip().strip("[]") or "<服务器IP>"
    if not (1 <= port <= 65535):
        raise ValueError("端口必须在 1~65535 之间。")
    if not (1 <= threads <= 32):
        raise ValueError("线程数建议在 1~32 之间。")
    if not (1 <= duration <= 300):
        raise ValueError("测试时长建议在 1~300 秒之间。")
    bw = udp_bandwidth.strip() or "200M"
    if udp and not _BANDWIDTH_RE.fullmatch(bw):
        raise ValueError("UDP 目标带宽格式示例：100M、200M、1G。")

    server_persistent = f"iperf3 -s -p {port}"
    server_oneshot = f"iperf3 -s -p {port} -1"

    client_argv: list[str] = ["iperf3", "-c", cleaned_host, "-p", str(port)]
    if udp:
        client_argv.extend(["-u", "-b", bw])
    if threads > 1:
        client_argv.extend(["-P", str(threads)])
    if reverse:
        client_argv.append("-R")
    client_argv.extend(["-t", str(duration)])

    return Iperf3Plan(
        server_host=cleaned_host,
        port=port,
        reverse=reverse,
        threads=threads,
        duration=duration,
        udp=udp,
        udp_bandwidth=bw,
        server_cmd_persistent=server_persistent,
        server_cmd_oneshot=server_oneshot,
        client_argv=tuple(client_argv),
    )


def run_coordinated_iperf3(target: TargetConfig, plan: Iperf3Plan) -> int:
    if target.mode != "ssh":
        raise ValueError("自动双端联动测速仅支持【SSH 远程】目标模式。")
    if not shutil.which("iperf3"):
        raise ValueError("本机未安装 iperf3，请先安装（Linux: apt/dnf/pacman install iperf3；Windows: winget install ar51an.iPerf3）。")
    if not shutil.which("ssh"):
        raise ValueError("本机未找到 ssh 命令。")

    remote_cmd = (
        "if ! command -v iperf3 >/dev/null 2>&1; then "
        "echo 'REMOTE_MISSING_IPERF3' >&2; exit 127; "
        f"fi; exec {plan.server_cmd_oneshot}"
    )
    ssh_argv = build_execution_argv(target, remote_cmd, interactive=False)
    print(f"\n[1/2] 正在远端启动一次性 iPerf3 服务端（测完自动退出）: {plan.server_cmd_oneshot}")

    server_proc = subprocess.Popen(
        ssh_argv,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # Wait briefly for remote bind; fail fast if missing or port busy.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            rc = server_proc.poll()
            if rc is not None:
                err_text = (server_proc.stderr.read() if server_proc.stderr else "").strip()
                if "REMOTE_MISSING_IPERF3" in err_text:
                    print("[远端缺少 iperf3] 请先在 VPS 上安装：sudo apt update && sudo apt install -y iperf3")
                else:
                    print(f"[远端启动失败] 退出码 {rc}：{err_text or '请检查 SSH 连接或端口占用'}")
                return rc
            time.sleep(0.2)

        print(f"[2/2] 本机发起测速: {plan.client_cmd}\n")
        return run_interactive(list(plan.client_argv))
    finally:
        if server_proc.poll() is None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=2)
        if server_proc.stderr:
            server_proc.stderr.close()
