"""Interactive menu and CLI entry."""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from pathlib import Path

from . import __version__
from .catalog import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    TOOLS_BY_ID,
    WORKFLOWS,
    WORKFLOWS_BY_ID,
    ToolSpec,
    WorkflowSpec,
    external_lookup_tools,
    tools_by_category,
)
from .probe import (
    TargetConfig,
    build_ip_target,
    build_readonly_sys_check_cmd,
    build_ssh_target,
    check_local_tools,
    check_tool_preflight,
    detect_local_public_ip,
    detect_time_period,
    has_gui_browser,
    parse_target_spec,
)
from .report import default_report_dir, save_markdown_report
from .runner import (
    RunRecord,
    build_execution_argv,
    build_iperf3_plan,
    build_local_argv,
    build_nexttrace_cmd,
    build_nexttrace_install_cmd,
    build_speedtest_cmd,
    build_speedtest_install_cmd,
    build_vps_shell_cmd,
    format_argv,
    now_str,
    open_url_safe,
    render_web_url,
    run_coordinated_iperf3,
    run_interactive,
)


class Style:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)


class BenchApp:
    def __init__(
        self,
        *,
        target: TargetConfig,
        style: Style,
        report_dir: Path | None = None,
        skip_preflight: bool = False,
    ) -> None:
        self.target = target
        self.st = style
        self.report_dir = report_dir or default_report_dir()
        self.skip_preflight = skip_preflight
        self.records: list[RunRecord] = []

    def _ask(self, prompt: str, default: str = "") -> str:
        suffix = f" [{default}]" if default else ""
        try:
            raw = input(f"{prompt}{suffix}: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return ""
        return raw if raw else default

    def _pause(self, msg: str = "按回车继续...") -> None:
        try:
            input(self.st.dim(f"\n{msg}"))
        except (EOFError, KeyboardInterrupt):
            print()

    def _rule(self, char: str = "-", width: int = 72) -> str:
        return self.st.dim(char * width)

    def _record(self, tool: ToolSpec, argv: list[str] | str, rc: int) -> None:
        preview = argv if isinstance(argv, str) else format_argv(argv)
        rc_note = "非成败判据" if (tool.exit_code_note and rc in tool.unreliable_exit_codes) else ""
        self.records.append(
            RunRecord(
                timestamp=now_str(),
                tool_id=tool.id,
                tool_name=tool.name,
                mode=self.target.mode,
                command_preview=preview,
                returncode=rc,
                rc_note=rc_note,
            )
        )

    def _ensure_lookup_host(self, *, allow_prompt: bool = True) -> str:
        host = self.target.effective_lookup_host()
        if host:
            return host
        if self.target.mode == "local" and allow_prompt:
            print(self.st.yellow("\n当前为【本机直跑】模式，尚未获取公网 IP。"))
            print("  [1] 自动探测当前公网 IP（api.ipify.org）")
            print("  [2] 手动输入目标 IP 或域名")
            print("  [0] 暂不填写（仅打开工具主页）")
            choice = self._ask("请选择", "1")
            if choice == "1":
                v4, v6 = detect_local_public_ip()
                detected = v4 or v6
                if detected:
                    self.target.resolved_ip = detected
                    print(self.st.green(f"公网 IP: {detected}"))
                    return detected
                print(self.st.red("未检测到公网 IP，可稍后手动输入。"))
            elif choice == "2":
                manual = self._ask("输入目标 IP 或域名")
                if manual:
                    self.target = build_ip_target(
                        manual,
                        label=self.target.label,
                        default_port=self.target.default_port,
                    )
                    return self.target.effective_lookup_host()
        return ""

    def switch_target_menu(self) -> None:
        print()
        print(self._rule("="))
        print(self.st.bold(self.st.cyan(" 切换测试目标")))
        print(self._rule())
        print(f" 当前目标: {self.st.bold(self.target.display_title())}")
        print()
        print("  [1] 本机直跑（在当前机器或已登录的 VPS 上直接执行）")
        print("  [2] SSH 远程（本机遥控远端 VPS，通过 ssh -t 透传，VPS 无需部署本脚本）")
        print("  [3] 仅目标 IP / 域名（不登录服务器，仅做外部查询与本机侧探测）")
        print(f"  [4] 修改 TCPing 默认端口（当前: {self.target.default_port}）")
        print("  [5] 设置机器备注名（用于记录导出）")
        print("  [0] 返回")
        print(self._rule())

        choice = self._ask("请选择", "0")
        if choice == "1":
            self.target = TargetConfig(
                mode="local",
                label=self.target.label,
                default_port=self.target.default_port,
            )
            print(self.st.green("已切换为【本机直跑】。"))
        elif choice == "2":
            raw = self._ask("输入 SSH 目标（例: root@1.2.3.4、root@1.2.3.4:2222 或 ~/.ssh/config 别名）")
            if not raw:
                return
            port_str = self._ask("SSH 端口（留空使用地址中端口 / ssh config / 22）")
            port: int | None = None
            if port_str:
                try:
                    port = int(port_str)
                except ValueError:
                    print(self.st.red("端口必须是数字，已取消切换。"))
                    return
            label = self._ask("机器备注名（可选）", self.target.label)
            self.target = build_ssh_target(
                raw,
                explicit_port=port,
                label=label,
                default_port=self.target.default_port,
            )
            print(self.st.green(f"已切换为: {self.target.display_title()}"))
        elif choice == "3":
            host = self._ask("输入目标 IP 或域名")
            if not host:
                return
            label = self._ask("机器备注名（可选）", self.target.label)
            self.target = build_ip_target(host, label=label, default_port=self.target.default_port)
            print(self.st.green(f"已切换为: {self.target.display_title()}"))
        elif choice == "4":
            p_raw = self._ask("输入新的默认端口", str(self.target.default_port))
            try:
                p_val = int(p_raw)
                if not (1 <= p_val <= 65535):
                    raise ValueError
                self.target.default_port = p_val
                print(self.st.green(f"默认端口已更新为 {p_val}。"))
            except ValueError:
                print(self.st.red("端口必须在 1~65535 之间。"))
        elif choice == "5":
            self.target.label = self._ask("输入机器备注名（留空清除）")
            print(self.st.green("备注名已更新。"))

    def print_tool_card(self, tool: ToolSpec) -> None:
        tag = self.st.red(" [会改系统]") if tool.mutates_system else ""
        print()
        print(self._rule("="))
        print(f" {self.st.bold(tool.name)}  {self.st.dim(f'({tool.id})')}{tag}")
        print(self._rule())
        print(f" 功能范围 : {tool.summary}")
        scope_styled = self.st.red(tool.scope_note) if tool.mutates_system else self.st.dim(tool.scope_note)
        print(f" 执行属性 : {scope_styled}")
        if tool.homepage:
            print(f" 上游主页 : {self.st.cyan(tool.homepage)}")
        if tool.upstream_cmd:
            print(" 原始命令 :")
            for line in tool.upstream_cmd.splitlines():
                print(f"   {self.st.dim('$')} {line}")
        if tool.caveats:
            print(self.st.yellow(" 运行须知 :"))
            for note in tool.caveats:
                print(f"   {self.st.yellow('!')} {note}")
        print(self._rule())

    def handle_tool(self, tool: ToolSpec) -> None:
        self.print_tool_card(tool)

        if tool.kind == "web":
            self._handle_web_tool(tool)
        elif tool.kind == "readonly_probe":
            self._handle_readonly_probe(tool)
        elif tool.kind == "vps_cmd":
            self._handle_vps_cmd(tool)
        elif tool.kind == "ops_cmd":
            self._handle_ops_cmd(tool)
        elif tool.kind == "reference":
            self._handle_reference()
        elif tool.kind == "wizard":
            self._handle_wizard(tool)

    def _handle_web_tool(self, tool: ToolSpec) -> None:
        host = self._ensure_lookup_host() if "{host}" in tool.url_template else self.target.effective_lookup_host()
        port = self.target.default_port
        while True:
            url, used_host = render_web_url(tool, host, port)
            print(f"\n 直达链接 : {self.st.cyan(url)}")
            if tool.id == "iplark" and host:
                print(f" 目标 IP  : {self.st.green(host)}")
            elif "{host}" in tool.url_template and not used_host:
                print(self.st.dim(" 未设置目标 IP，当前显示工具主页。"))

            print()
            if has_gui_browser():
                print("  [1] 浏览器打开")
            else:
                print(self.st.dim("  [1] (无桌面浏览器，请直接复制上方链接)"))
            if "{host}" in tool.url_template or tool.id == "iplark":
                print("  [2] 更换查询 IP / 域名" + (" 或端口" if tool.needs_port else ""))
            print("  [0] 返回")

            choice = self._ask("请选择", "0")
            if choice == "1" and has_gui_browser():
                if open_url_safe(url):
                    print(self.st.green("已调用浏览器打开。"))
                    self._record(tool, f"open {url}", 0)
                else:
                    print(self.st.yellow("浏览器启动失败，请手动复制链接。"))
                return
            if choice == "2" and ("{host}" in tool.url_template or tool.id == "iplark"):
                new_host = self._ask("输入新的 IP 或域名", host)
                if new_host:
                    host = new_host
                if tool.needs_port:
                    p_str = self._ask("输入端口", str(port))
                    try:
                        p_val = int(p_str)
                        if 1 <= p_val <= 65535:
                            port = p_val
                    except ValueError:
                        print(self.st.red("端口格式无效，保持原端口。"))
                continue
            return

    def _handle_readonly_probe(self, tool: ToolSpec) -> None:
        cmd = build_readonly_sys_check_cmd()
        if not self.target.can_run_vps_cmd():
            print(self.st.yellow("当前为【仅外部 IP】模式，无法执行服务器内部命令。"))
            print("  [t] 切换目标   [0] 返回")
            if self._ask("请选择", "0").lower() == "t":
                self.switch_target_menu()
            return

        argv = build_execution_argv(self.target, cmd, interactive=False)
        print("  [1] 立即运行")
        print("  [2] 打印完整命令")
        print("  [0] 返回")
        choice = self._ask("请选择", "1")
        if choice == "1":
            print()
            rc = run_interactive(argv)
            self._record(tool, f"{self.target.mode}: sys-check", rc)
            self._pause()
        elif choice == "2":
            print(f"\n{format_argv(argv)}")
            self._pause()

    def _handle_vps_cmd(self, tool: ToolSpec) -> None:
        if not self.target.can_run_vps_cmd():
            print(self.st.yellow("当前为【仅外部 IP】模式，可复制上方原始命令单独运行，或切换为 SSH/本机目标："))
            print("  [t] 切换目标   [0] 返回")
            if self._ask("请选择", "0").lower() == "t":
                self.switch_target_menu()
            return

        display_argv = build_execution_argv(self.target, tool.upstream_cmd, interactive=True)
        preflight_issues = [] if self.skip_preflight else check_tool_preflight(self.target, tool)
        has_preflight_rules = bool(tool.requires_root or tool.avoid_tmp or tool.min_free_mb > 0)
        print(f" 执行命令 : {self.st.dim(format_argv(display_argv))}")
        if self.target.mode == "ssh" and has_preflight_rules and not self.skip_preflight:
            print(self.st.dim(" 远端守卫 : SSH 会话内自动校验 root / 非 /tmp(tmpfs) / 空余磁盘（不满足则退出码 2）"))
        if preflight_issues:
            print(self.st.red("\n 前置检查未通过："))
            for issue in preflight_issues:
                print(f"   {self.st.red('-')} {issue}")
        print()
        print("  [1] 立即运行（交互透传）")
        print("  [2] 仅打印原始上游命令")
        print("  [0] 返回")
        choice = self._ask("请选择", "0")
        if choice == "1":
            bypass_guard = self.skip_preflight
            if preflight_issues:
                if self._ask("存在上述前置检查问题，仍强行执行？(y/N)", "n").lower() != "y":
                    print(self.st.yellow("已取消执行。"))
                    return
                bypass_guard = True
            use_remote_guard = (self.target.mode == "ssh") and (not bypass_guard)
            exec_cmd = build_vps_shell_cmd(tool, with_preflight=use_remote_guard)
            exec_argv = build_execution_argv(self.target, exec_cmd, interactive=True)
            print(self.st.cyan("\n--- 运行开始（Ctrl+C 可中断并返回菜单）---\n"))
            rc = run_interactive(exec_argv)
            self._record(tool, display_argv, rc)
            if tool.exit_code_note and rc in tool.unreliable_exit_codes:
                print(self.st.yellow(f"\n--- 运行结束（退出码: {rc}；{tool.exit_code_note}）---"))
            else:
                print(self.st.cyan(f"\n--- 运行结束（退出码: {rc}）---"))
            self._pause()
        elif choice == "2":
            print(f"\n{tool.upstream_cmd}")
            self._pause()

    def _handle_ops_cmd(self, tool: ToolSpec) -> None:
        if not self.target.can_run_vps_cmd():
            print(self.st.dim("当前为【仅外部 IP】模式，仅展示命令。"))
            self._pause()
            return

        argv = build_execution_argv(self.target, tool.upstream_cmd, interactive=True)
        print(f" 执行命令 : {self.st.dim(format_argv(argv))}\n")
        print("  [1] 继续执行（需输入大写 YES 二次确认）")
        print("  [2] 仅打印原始命令")
        print("  [0] 返回")
        choice = self._ask("请选择", "0")
        if choice == "1":
            if self._ask("输入大写 YES 确认执行") != "YES":
                print(self.st.yellow("已取消执行。"))
                return
            rc = run_interactive(argv)
            self._record(tool, argv, rc)
            self._pause()
        elif choice == "2":
            print(f"\n{tool.upstream_cmd}")
            self._pause()

    def _handle_reference(self) -> None:
        print(self.st.dim("仅展示命令参考，不自动执行系统变更。"))
        self._pause()

    def _handle_wizard(self, tool: ToolSpec) -> None:
        if tool.id == "nexttrace":
            self._wizard_nexttrace(tool)
        elif tool.id == "speedtest":
            self._wizard_speedtest(tool)
        elif tool.id == "iperf3":
            self._wizard_iperf3(tool)

    def _wizard_nexttrace(self, tool: ToolSpec) -> None:
        local_tools = check_local_tools()
        print("  [1] 去程路由（本机 -> 目标 VPS）")
        print("  [2] 回程路由（目标 VPS -> 指定 IP / 本机公网 IP）")
        print("  [3] 在目标端安装 NextTrace（官方上游脚本）")
        print("  [4] 仅打印原始命令")
        print("  [0] 返回")
        choice = self._ask("请选择", "0")

        if choice == "1":
            dest = self._ask("输入目标 IP 或域名", self.target.effective_lookup_host())
            if not dest:
                return
            if not local_tools["nexttrace"]:
                print(self.st.yellow(f"\n本机未安装 nexttrace（安装命令: {build_nexttrace_install_cmd()}）"))
                install_now = self._ask("是否先在本机安装？(y/N)", "n").lower() == "y"
                if not install_now:
                    print(f"安装后运行: nexttrace {shlex.quote(dest)}")
                    self._pause()
                    return
                cmd = build_nexttrace_cmd(dest, auto_install=True)
            else:
                cmd = build_nexttrace_cmd(dest, auto_install=False)
            rc = run_interactive(build_local_argv(cmd))
            self._record(tool, f"local nexttrace {dest}", rc)
            self._pause()

        elif choice == "2":
            if not self.target.can_run_vps_cmd():
                print(self.st.yellow("测回程需切换为 SSH 或本机模式。"))
                self._pause()
                return
            dest = self._ask("输入回程目标 IP（留空自动探测本机公网 IP）")
            if not dest:
                v4, v6 = detect_local_public_ip()
                dest = v4 or v6
                if not dest:
                    print(self.st.red("未探测到本机公网 IP，请手动输入。"))
                    self._pause()
                    return
                print(self.st.green(f"回程目标: {dest}"))
            auto_inst = self._ask("目标端若未安装 nexttrace，是否自动安装？(y/N)", "n").lower() == "y"
            argv = build_execution_argv(self.target, build_nexttrace_cmd(dest, auto_install=auto_inst), interactive=True)
            rc = run_interactive(argv)
            self._record(tool, f"{self.target.mode}: nexttrace {dest}", rc)
            self._pause()

        elif choice == "3":
            if not self.target.can_run_vps_cmd():
                print(f"\n{build_nexttrace_install_cmd()}")
                self._pause()
                return
            argv = build_execution_argv(self.target, build_nexttrace_install_cmd(), interactive=True)
            print(f"将执行: {self.st.dim(format_argv(argv))}")
            if self._ask("确认安装？(y/N)", "n").lower() == "y":
                rc = run_interactive(argv)
                self._record(tool, argv, rc)
                self._pause()

        elif choice == "4":
            print("\ncurl -sL nxtrace.org/nt | bash\nnexttrace <目标IP>")
            self._pause()

    def _wizard_speedtest(self, tool: ToolSpec) -> None:
        if not self.target.can_run_vps_cmd():
            print(f"安装 (Debian/Ubuntu): {build_speedtest_install_cmd()}")
            print("自动测速:             speedtest --accept-license --accept-gdpr")
            print("列节点 / 指定节点:    speedtest -L  |  speedtest -s <ID>")
            self._pause()
            return

        print("  [1] 自动节点测速")
        print("  [2] 列出附近测速节点（speedtest -L）")
        print("  [3] 指定节点 ID 测速（speedtest -s <ID>）")
        print("  [4] 安装官方 Ookla SpeedTest CLI（Debian/Ubuntu）")
        print("  [0] 返回")
        choice = self._ask("请选择", "0")

        try:
            if choice == "1":
                cmd = build_speedtest_cmd("auto")
            elif choice == "2":
                cmd = build_speedtest_cmd("list")
            elif choice == "3":
                cmd = build_speedtest_cmd("server", self._ask("输入节点数字 ID"))
            elif choice == "4":
                cmd = build_speedtest_install_cmd()
                print(f"\n将执行:\n  {cmd}")
                if self._ask("确认安装？(y/N)", "n").lower() != "y":
                    return
            else:
                return
        except ValueError as exc:
            print(self.st.red(f"参数错误: {exc}"))
            self._pause()
            return

        argv = build_execution_argv(self.target, cmd, interactive=True)
        rc = run_interactive(argv)
        self._record(tool, argv, rc)
        self._pause()

    def _wizard_iperf3(self, tool: ToolSpec) -> None:
        print("选择测速模式：")
        print("  [1] TCP 下载 · 单线程 · 30s (-R -t 30)")
        print("  [2] TCP 下载 · 单线程 · 60s (-R -t 60)")
        print("  [3] TCP 下载 · 4 线程 · 30s (-P 4 -R -t 30)")
        print("  [4] UDP 下载 · 200M · 30s   (-u -b 200M -R -t 30)")
        print("  [5] 自定义参数（方向 / 协议 / 线程 / 时长 / 端口）")
        print("  [0] 返回")

        preset = self._ask("请选择", "1")
        if preset == "0":
            return

        host = self.target.effective_lookup_host() or self._ask("输入 VPS IP 或域名", "<服务器IP>")
        port, reverse, threads, duration, udp, udp_bw = 5201, True, 1, 30, False, "200M"

        if preset == "2":
            duration = 60
        elif preset == "3":
            threads = 4
        elif preset == "4":
            udp = True
            udp_bw = self._ask("UDP 目标带宽（如 100M / 200M / 500M）", "200M")
        elif preset == "5":
            reverse = self._ask("方向: [1] 下载 (-R)  [2] 上传", "1") != "2"
            udp = self._ask("协议: [1] TCP  [2] UDP", "1") == "2"
            if udp:
                udp_bw = self._ask("UDP 目标带宽", "200M")
            try:
                threads = int(self._ask("并发线程数 (1~32)", "1"))
                duration = int(self._ask("持续秒数 (1~300)", "30"))
                port = int(self._ask("端口", "5201"))
            except ValueError:
                print(self.st.red("数字参数格式无效。"))
                self._pause()
                return
        elif preset != "1":
            return

        if preset in ("1", "2", "3", "4"):
            try:
                port = int(self._ask("服务端端口", "5201"))
            except ValueError:
                port = 5201

        try:
            plan = build_iperf3_plan(
                server_host=host,
                port=port,
                reverse=reverse,
                threads=threads,
                duration=duration,
                udp=udp,
                udp_bandwidth=udp_bw,
            )
        except ValueError as exc:
            print(self.st.red(f"参数错误: {exc}"))
            self._pause()
            return

        print()
        print(self._rule())
        print(f" 服务端（持续）   : {self.st.cyan(plan.server_cmd_persistent)}")
        print(f" 服务端（单次）   : {self.st.cyan(plan.server_cmd_oneshot)}")
        print(f" 客户端           : {self.st.green(plan.client_cmd)}")
        print(self.st.dim(" Windows 客户端   : winget install -e --id ar51an.iPerf3"))
        print(self._rule())

        local_has_iperf3 = check_local_tools()["iperf3"]
        print()
        if self.target.mode == "ssh" and local_has_iperf3:
            print("  [a] SSH 一键双端联动测速（远端起单次服务端 -> 本机连接 -> 自动退出）")
        elif self.target.mode == "ssh":
            print(self.st.dim("  [a] (本机安装 iperf3 后支持 SSH 一键联动)"))
        if self.target.can_run_vps_cmd():
            print("  [s] 仅在目标 VPS 启动服务端")
            print("  [i] 在目标 VPS 安装 iperf3 (apt)")
        if local_has_iperf3 and host != "<服务器IP>":
            print("  [c] 仅在本机启动客户端")
        print("  [0] 返回")

        act = self._ask("请选择", "0").lower()
        if act == "a" and self.target.mode == "ssh" and local_has_iperf3:
            try:
                rc = run_coordinated_iperf3(self.target, plan)
                self._record(tool, f"coordinated: {plan.client_cmd}", rc)
            except ValueError as exc:
                print(self.st.red(str(exc)))
            self._pause()
        elif act == "s" and self.target.can_run_vps_cmd():
            argv = build_execution_argv(self.target, plan.server_cmd_persistent, interactive=True)
            rc = run_interactive(argv)
            self._record(tool, argv, rc)
            self._pause()
        elif act == "i" and self.target.can_run_vps_cmd():
            argv = build_execution_argv(self.target, "sudo apt update && sudo apt install -y iperf3", interactive=True)
            if self._ask(f"确认执行 `{format_argv(argv)}`？(y/N)", "n").lower() == "y":
                rc = run_interactive(argv)
                self._record(tool, argv, rc)
                self._pause()
        elif act == "c" and local_has_iperf3 and host != "<服务器IP>":
            rc = run_interactive(list(plan.client_argv))
            self._record(tool, list(plan.client_argv), rc)
            self._pause()

    def show_all_external_links(self) -> None:
        host = self._ensure_lookup_host()
        port = self.target.default_port
        print()
        print(self._rule("="))
        print(self.st.bold(self.st.cyan(f" 外部查询链接汇总 · 目标: {host or '未设置'} · 端口: {port}")))
        print(self._rule())
        links: list[tuple[ToolSpec, str]] = []
        for idx, tool in enumerate(external_lookup_tools(), start=1):
            url, _ = render_web_url(tool, host, port)
            links.append((tool, url))
            extra = f"  {self.st.dim(f'(粘贴 IP: {host})')}" if (tool.id == "iplark" and host) else ""
            print(f"  [{idx}] {self.st.bold(tool.name)}")
            print(f"      {self.st.cyan(url)}{extra}")
        print(self._rule())

        if has_gui_browser():
            pick = self._ask("输入编号用浏览器打开（如 1,2,3；a 全部打开；回车返回）")
            if not pick:
                return
            if pick.lower() == "a":
                selected = links
            else:
                selected = []
                for token in pick.replace("，", ",").split(","):
                    tok = token.strip()
                    if tok.isdigit() and 1 <= int(tok) <= len(links):
                        selected.append(links[int(tok) - 1])
            for tool, url in selected:
                open_url_safe(url)
                self._record(tool, f"open {url}", 0)
            if selected:
                print(self.st.green(f"已调用浏览器打开 {len(selected)} 个页面。"))
                self._pause()
        else:
            self._pause()

    def workflows_menu(self) -> None:
        while True:
            print()
            print(self._rule("="))
            print(self.st.bold(self.st.cyan(" 模版化测试流（按场景顺序编排）")))
            print(self._rule())
            for idx, wf in enumerate(WORKFLOWS, start=1):
                steps = " -> ".join(wf.tool_ids)
                print(f"  [{idx}] {self.st.bold(wf.name)}  {self.st.dim(f'({wf.id})')}")
                print(f"      {wf.scenario}")
                print(f"      {self.st.dim('步骤: ' + steps)}")
            print("  [0] 返回主菜单")
            print(self._rule())

            choice = self._ask("请选择模版编号", "0")
            if choice == "0" or not choice:
                return
            if choice.isdigit() and 1 <= int(choice) <= len(WORKFLOWS):
                self.run_workflow(WORKFLOWS[int(choice) - 1])
            else:
                print(self.st.yellow("无效选项。"))

    def run_workflow(self, wf: WorkflowSpec) -> None:
        print()
        print(self._rule("="))
        print(self.st.bold(self.st.green(f" 测试流：{wf.name} ({wf.id})")))
        print(f" {wf.scenario}")
        print(self._rule())

        if wf.id == "precheck":
            self.show_all_external_links()
            return

        total = len(wf.tool_ids)
        for step_idx, tid in enumerate(wf.tool_ids, start=1):
            tool = TOOLS_BY_ID[tid]
            print(
                f"\n{self.st.cyan(f'>>> 步骤 {step_idx}/{total}')}: "
                f"{self.st.bold(tool.name)}  {self.st.dim('— ' + tool.summary)}"
            )
            act = self._ask("[回车] 进入 / [s] 跳过 / [q] 终止流程", "").lower()
            if act == "q":
                break
            if act == "s":
                continue
            self.handle_tool(tool)

        print()
        print(self._rule())
        print(self.st.green(f" 测试流【{wf.name}】结束。"))
        if self._ask("导出本次测评记录？(y/N)", "n").lower() == "y":
            self.export_report_menu()

    def category_menu(self, category: str) -> None:
        title, subtitle = CATEGORY_LABELS[category]
        items = tools_by_category(category)

        while True:
            print()
            print(self._rule("="))
            print(f" {self.st.bold(self.st.cyan(f'单项测试 · {title}'))}  {self.st.dim(subtitle)}")
            print(self._rule())
            for idx, tool in enumerate(items, start=1):
                tag = self.st.red(" [会改系统]") if tool.mutates_system else ""
                print(f"  [{idx}] {self.st.bold(tool.name)}{tag}  {self.st.dim(f'({tool.id})')}")
                print(f"      {self.st.dim(tool.summary)}")
            print("  [0] 返回主菜单")
            print(self._rule())

            choice = self._ask("请输入编号", "0")
            if choice == "0" or not choice:
                return
            if choice.isdigit() and 1 <= int(choice) <= len(items):
                self.handle_tool(items[int(choice) - 1])
            else:
                print(self.st.yellow("无效选项。"))

    def export_report_menu(self) -> None:
        print()
        print(self._rule("="))
        print(self.st.bold(self.st.cyan(" 导出测评记录 (Markdown)")))
        print(self._rule())
        print(f" 保存目录: {self.st.dim(str(self.report_dir))}")
        default_label = self.target.label or self.target.effective_lookup_host() or "vps"
        node_label = self._ask("节点名称/备注", default_label)
        period = self._ask("测试时段", detect_time_period())
        links_raw = self._ask("上游报告链接（多个用逗号隔开，留空跳过）")
        report_links = [s.strip() for s in links_raw.replace("，", ",").split(",") if s.strip()]
        notes = self._ask("结论/备注（留空跳过）")

        out_path = save_markdown_report(
            target=self.target,
            records=self.records,
            node_label=node_label,
            period=period,
            report_links=report_links,
            notes=notes,
            output_dir=self.report_dir,
        )
        print(self.st.green(f"\n已保存: {out_path}"))
        self._pause()

    def run_menu(self) -> int:
        cat_keys = {str(idx + 2): cat for idx, cat in enumerate(CATEGORY_ORDER)}
        while True:
            period = detect_time_period()
            period_styled = self.st.yellow(period) if "晚高峰" in period else self.st.green(period)
            print()
            print(self._rule("="))
            print(self.st.bold(self.st.cyan(f" VPS Bench · 模版化测试流与单项测试菜单 (v{__version__})")))
            print(self._rule())
            print(f" 当前目标 : {self.st.bold(self.target.display_title())}")
            print(f" 当前时段 : {period_styled}   {self.st.dim(f'本会话已执行: {len(self.records)} 项')}")
            print(self._rule())
            print(f"  [1] {self.st.bold('模版化测试流')}  · 按场景顺序执行（预检 / 标准基线 / 落地 / 排障 / 建站）")
            print(self._rule())
            for idx, cat in enumerate(CATEGORY_ORDER, start=2):
                title, subtitle = CATEGORY_LABELS[cat]
                vis_len = sum(2 if ord(ch) > 127 else 1 for ch in title)
                pad = " " * max(1, 14 - vis_len)
                print(f"  [{idx}] {self.st.bold(title)}{pad}· {self.st.dim(subtitle)}")
            print(self._rule())
            print("  [l] 一键汇总全部外部查询链接（BGP.tools / ITDOG / Ping.pe / IPLARK / IPQS）")
            print("  [t] 切换测试目标（本机 / SSH 远程 / 仅 IP）")
            print("  [r] 导出测评记录（Markdown）")
            print("  [0] 退出")
            print(self._rule("="))

            choice = self._ask("请输入选项", "0").lower()
            if choice in ("0", "q"):
                return 0
            if choice == "1":
                self.workflows_menu()
            elif choice in cat_keys:
                self.category_menu(cat_keys[choice])
            elif choice == "l":
                self.show_all_external_links()
            elif choice == "t":
                self.switch_target_menu()
            elif choice == "r":
                self.export_report_menu()
            else:
                print(self.st.yellow("无效选项。"))


def _cmd_list(st: Style) -> int:
    print(st.bold("模版化测试流："))
    for wf in WORKFLOWS:
        print(f"  {wf.id:<14} {wf.name}  ({ ' -> '.join(wf.tool_ids) })")
        print(f"                 {st.dim(wf.scenario)}")

    print(f"\n{st.bold('单项测试（按分类）：')}")
    for cat in CATEGORY_ORDER:
        title, _ = CATEGORY_LABELS[cat]
        print(f"\n{st.cyan(f'[{title}]')}")
        for tool in tools_by_category(cat):
            flag = st.red(" [会改系统]") if tool.mutates_system else ""
            print(f"  {tool.id:<14} {tool.name}{flag}")
            print(f"                 {st.dim(tool.summary)}")
    return 0


def _cmd_show(tool_id: str, app: BenchApp) -> int:
    tool = TOOLS_BY_ID.get(tool_id)
    if not tool:
        print(f"未找到工具 '{tool_id}'。可用 ID：{', '.join(TOOLS_BY_ID)}", file=sys.stderr)
        return 2
    app.print_tool_card(tool)
    if tool.kind == "web":
        url, _ = render_web_url(tool, app.target.effective_lookup_host(), app.target.default_port)
        print(f" 生成链接: {url}")
    return 0


def _cmd_links(host: str, port: int, st: Style) -> int:
    target = build_ip_target(host, default_port=port)
    lookup_host = target.effective_lookup_host()
    print(st.bold(f"外部查询直达链接（目标: {lookup_host}，端口: {port}）："))
    for tool in external_lookup_tools():
        url, _ = render_web_url(tool, lookup_host, port)
        note = f"  (打开后粘贴 IP: {lookup_host})" if tool.id == "iplark" else ""
        print(f"- {tool.name}: {url}{note}")
    return 0


def _cmd_workflow(workflow_id: str, app: BenchApp, *, dry_run: bool) -> int:
    wf = WORKFLOWS_BY_ID.get(workflow_id)
    if not wf:
        print(f"未找到测试流 '{workflow_id}'。可用 ID：{', '.join(WORKFLOWS_BY_ID)}", file=sys.stderr)
        return 2
    if dry_run:
        print(f"测试流: {wf.name} ({wf.id}) — {wf.scenario}")
        for idx, tid in enumerate(wf.tool_ids, start=1):
            tool = TOOLS_BY_ID[tid]
            if tool.kind == "web":
                url, _ = render_web_url(tool, app.target.effective_lookup_host(), app.target.default_port)
                detail = url
            elif tool.kind == "readonly_probe":
                detail = f"{app.target.mode}: sys-check"
            else:
                detail = tool.upstream_cmd
            print(f"  {idx}. [{tool.id}] {tool.name} -> {detail}")
        return 0
    app.run_workflow(wf)
    return 0


def _cmd_run(tool_id: str, app: BenchApp, *, dry_run: bool) -> int:
    tool = TOOLS_BY_ID.get(tool_id)
    if not tool:
        print(f"未找到工具 '{tool_id}'。可用 ID：{', '.join(TOOLS_BY_ID)}", file=sys.stderr)
        return 2

    if tool.kind == "web":
        url, _ = render_web_url(tool, app.target.effective_lookup_host(), app.target.default_port)
        print(f"[web] {tool.name}: {url}")
        if not dry_run and has_gui_browser():
            open_url_safe(url)
        return 0

    if tool.kind == "reference":
        app.print_tool_card(tool)
        return 0

    if tool.kind == "readonly_probe":
        cmd = build_readonly_sys_check_cmd()
        try:
            argv = build_execution_argv(app.target, cmd, interactive=False)
        except ValueError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        if dry_run:
            print(format_argv(argv))
            return 0
        return run_interactive(argv)

    if tool.kind == "wizard":
        if dry_run:
            print(f"[wizard:{tool.id}] {tool.upstream_cmd}")
            return 0
        app.handle_tool(tool)
        return 0

    preflight_issues = [] if app.skip_preflight else check_tool_preflight(app.target, tool)
    use_remote_guard = (app.target.mode == "ssh") and (not app.skip_preflight)
    exec_cmd = build_vps_shell_cmd(tool, with_preflight=use_remote_guard)
    try:
        argv = build_execution_argv(app.target, exec_cmd, interactive=True)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    if dry_run:
        print(format_argv(argv))
        for issue in preflight_issues:
            print(f"[前置检查警告] {issue}", file=sys.stderr)
        return 0

    if tool.caveats:
        print(app.st.yellow(f"[{tool.name} 运行须知]"), file=sys.stderr)
        for note in tool.caveats:
            print(f"  - {note}", file=sys.stderr)

    if preflight_issues:
        for issue in preflight_issues:
            print(app.st.red(f"[前置检查失败] {issue}"), file=sys.stderr)
        print("提示：请修正运行环境后重试，或附加 --skip-preflight 跳过前置检查。", file=sys.stderr)
        return 2

    if tool.mutates_system:
        print(app.st.red(f"确认执行：{tool.name} 会修改系统配置。"))
        if app._ask("输入大写 YES 确认") != "YES":
            print("已取消。")
            return 1

    rc = run_interactive(argv)
    if tool.exit_code_note and rc in tool.unreliable_exit_codes:
        print(app.st.yellow(f"\n[提示] {tool.name} 退出码为 {rc}：{tool.exit_code_note}"), file=sys.stderr)
    return rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vps-bench",
        description="VPS 模版化测试流与单项第三方脚本统一启动菜单（纯 Python 标准库）",
    )
    parser.add_argument(
        "-t",
        "--target",
        default="local",
        help="目标：local（本机）| ssh:user@host[:port]（SSH 远程）| ip:1.2.3.4（仅外部查询）",
    )
    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=443,
        help="ITDOG TCPing 默认端口（默认 443）",
    )
    parser.add_argument(
        "--label",
        default="",
        help="节点备注名",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="列出全部模版化测试流与分类单项测试",
    )
    parser.add_argument(
        "--workflow",
        metavar="WORKFLOW_ID",
        help="直接运行（或配合 --dry-run 预览）指定模版化测试流",
    )
    parser.add_argument(
        "--show",
        metavar="TOOL_ID",
        help="查看指定单项测试的功能范围与原始上游命令",
    )
    parser.add_argument(
        "--links",
        metavar="IP_OR_DOMAIN",
        help="输出指定 IP/域名的全部外部查询直达链接",
    )
    parser.add_argument(
        "--run",
        metavar="TOOL_ID",
        help="直接运行（或配合 --dry-run 预览）指定单项测试",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="配合 --run 或 --workflow 使用：仅预览命令/步骤，不执行",
    )
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="跳过 root / 工作目录（/tmp, tmpfs）/ 磁盘空间前置检查",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="测评记录输出目录（默认 dist/bench-reports/）",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="禁用 ANSI 颜色输出",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    color_ok = (not args.no_color) and sys.stdout.isatty() and ("NO_COLOR" not in os.environ)
    style = Style(enabled=color_ok)

    if args.list:
        return _cmd_list(style)

    if args.links:
        return _cmd_links(args.links, args.port, style)

    target = parse_target_spec(args.target, label=args.label, default_port=args.port)
    app = BenchApp(
        target=target,
        style=style,
        report_dir=args.report_dir,
        skip_preflight=args.skip_preflight,
    )

    if args.workflow:
        return _cmd_workflow(args.workflow, app, dry_run=args.dry_run)

    if args.show:
        return _cmd_show(args.show, app)

    if args.run:
        return _cmd_run(args.run, app, dry_run=args.dry_run)

    return app.run_menu()
