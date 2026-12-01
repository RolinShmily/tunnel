"""Declarative registry of workflows and categorized VPS test tools."""

from __future__ import annotations

from dataclasses import dataclass

CATEGORY_ORDER: tuple[str, ...] = ("suite", "route", "speed", "ip", "ops")

CATEGORY_LABELS: dict[str, tuple[str, str]] = {
    "suite": ("综合基准", "NodeQuality / 融合怪 / YABS"),
    "route": ("路由与连通性", "BGP.tools / ITDOG / Ping.pe / NextTrace"),
    "speed": ("带宽与吞吐", "TcpQuality / SpeedTest / iPerf3"),
    "ip": ("IP 质量与解锁", "RegionRestrictionCheck / IPLARK / IPQS"),
    "ops": ("系统与调优", "只读 BBR 检查 / 原生 sysctl / tcp.sh / TCP 调参 / DDNS"),
}


@dataclass(frozen=True)
class ToolSpec:
    id: str
    name: str
    category: str
    kind: str
    summary: str
    scope_note: str
    homepage: str
    upstream_cmd: str = ""
    url_template: str = ""
    needs_port: bool = False
    mutates_system: bool = False
    requires_root: bool = False
    min_free_mb: int = 0
    avoid_tmp: bool = False
    unreliable_exit_codes: tuple[int, ...] = ()
    exit_code_note: str = ""
    caveats: tuple[str, ...] = ()


@dataclass(frozen=True)
class WorkflowSpec:
    id: str
    name: str
    scenario: str
    tool_ids: tuple[str, ...]


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        id="nodequality",
        name="NodeQuality",
        category="suite",
        kind="vps_cmd",
        summary="硬件（CPU/内存/硬盘 IO）+ IP 质量 + 三网大包延迟 + 三网回程 + 国际互联",
        scope_note="VPS 内执行 · 约 3~8 分钟 · 中少量流量（深度模式常用组合 v+y+y+y）",
        homepage="https://github.com/LloydAsp/NodeQuality",
        upstream_cmd="bash <(curl -sL https://run.NodeQuality.com)",
        requires_root=True,
        min_free_mb=1536,
        avoid_tmp=True,
        unreliable_exit_codes=(1,),
        exit_code_note="上游 post_cleanup 即使全流程成功也固定返回退出码 1，请以终端输出或报告链接判定成败",
        caveats=(
            "需 root 权限（chroot + mount）及约 1.5 GB 空余磁盘；不可在 /tmp 或 tmpfs 运行（可用 -d <目录> 指定工作目录）",
            "即使全流程成功，上游 post_cleanup 也固定返回退出码 1，不能以退出码判定成败",
            "运行结束会将 result.zip 自动上传至 api.nodequality.com 并生成公开链接，属上游既定行为",
            "内置 NetQuality 的「国内测速」依赖上游公共测速节点，全部返回 ERROR 属上游无可用节点而非本机故障（可补跑 tcpquality / iperf3）",
        ),
    ),
    ToolSpec(
        id="ecs",
        name="融合怪 (ECS)",
        category="suite",
        kind="vps_cmd",
        summary="硬件 + 网络 + 流媒体解锁 + IP 质量 + 25 邮件端口 + 三网回程（含单项与三方脚本菜单）",
        scope_note="VPS 内执行 · 约 3~10 分钟 · 中少量流量",
        homepage="https://github.com/oneclickvirt/ecs",
        upstream_cmd="curl -L https://gitlab.com/spiritysdx/za/-/raw/main/ecs.sh -o ecs.sh && chmod +x ecs.sh && bash ecs.sh",
    ),
    ToolSpec(
        id="yabs",
        name="YABS",
        category="suite",
        kind="vps_cmd",
        summary="虚拟化/指令集（AES-NI/VM-x）+ fio 50/50 混合 IO + 国际 iPerf3 + Geekbench 6",
        scope_note="VPS 内执行 · 约 3~6 分钟 · 默认含国际测速，消耗一定流量",
        homepage="https://github.com/masonr/yet-another-bench-script",
        upstream_cmd="curl -sL https://yabs.sh | bash",
    ),
    ToolSpec(
        id="bgp-tools",
        name="BGP.tools",
        category="route",
        kind="web",
        summary="查询 ASN 路由拓扑、上游 Transit（Tier1/T2/T3）与 IX 互联关系",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://bgp.tools/",
        url_template="https://bgp.tools/{host}",
    ),
    ToolSpec(
        id="itdog-ping",
        name="ITDOG · 全国三网 Ping",
        category="route",
        kind="web",
        summary="国内多省电信/联通/移动 ICMP Ping 延迟与丢包",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://www.itdog.cn/",
        url_template="https://www.itdog.cn/ping/{host}",
    ),
    ToolSpec(
        id="itdog-tcping",
        name="ITDOG · 全国三网端口 TCPing",
        category="route",
        kind="web",
        summary="国内多省三网到指定端口（默认 443）的 TCP 连通性",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://www.itdog.cn/",
        url_template="https://www.itdog.cn/tcping/{host}:{port}",
        needs_port=True,
    ),
    ToolSpec(
        id="itdog-trace",
        name="ITDOG · 国内去程路由",
        category="route",
        kind="web",
        summary="国内多地区节点到目标 IP 的去程 Traceroute",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://www.itdog.cn/",
        url_template="https://www.itdog.cn/traceroute/{host}",
    ),
    ToolSpec(
        id="ping-pe",
        name="Ping.pe · 全球连通性",
        category="route",
        kind="web",
        summary="全球多地区节点到目标 IP 的延迟/丢包/MTR（区分国内出口与国际方向故障）",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://ping.pe/",
        url_template="https://ping.pe/{host}",
    ),
    ToolSpec(
        id="nexttrace",
        name="NextTrace · 双向路由追踪",
        category="route",
        kind="wizard",
        summary="逐跳路由与 ASN/精品线路标注（支持本机去程与 VPS 回程）",
        scope_note="本机或 VPS 执行 · 数秒完成 · 极低流量",
        homepage="https://github.com/nxtrace/NTrace-core",
        upstream_cmd="curl -sL nxtrace.org/nt | bash && nexttrace <目标IP>",
    ),
    ToolSpec(
        id="tcpquality",
        name="TcpQuality · 回国 TCP 大包与单线程",
        category="speed",
        kind="vps_cmd",
        summary="VPS 到国内电信/联通/移动/教育网的 TCP 大包回程与单线程测速",
        scope_note="VPS 内执行 · 约 1~3 分钟 · 少量流量",
        homepage="https://github.com/ibsgss/TcpQuality",
        upstream_cmd="bash <(curl -fsSL https://raw.githubusercontent.com/ibsgss/TcpQuality/main/runTcpQuality.sh)",
    ),
    ToolSpec(
        id="speedtest",
        name="Ookla SpeedTest · 端口带宽",
        category="speed",
        kind="wizard",
        summary="VPS 到就近节点的端口带宽测试（支持列节点 -L 与指定节点 -s）",
        scope_note="VPS 内执行 · 约 30 秒 · 高带宽机消耗数百 MB~数 GB 流量",
        homepage="https://www.speedtest.net/",
        upstream_cmd="speedtest --accept-license --accept-gdpr",
    ),
    ToolSpec(
        id="iperf3",
        name="iPerf3 · 端到端真实测速",
        category="speed",
        kind="wizard",
        summary="可控双端吞吐与稳定性测试（支持上下行 -R、多线程 -P、长时 -t、UDP -u 及 SSH 自动联动）",
        scope_note="双端执行 · 流量消耗 = 速率 × 时长",
        homepage="https://iperf.fr/",
        upstream_cmd="iperf3 -s -p 5201  # 服务端 | iperf3 -c <服务器IP> -p 5201 -R -t 30  # 客户端",
    ),
    ToolSpec(
        id="unlock",
        name="RegionRestrictionCheck · 流媒体解锁",
        category="ip",
        kind="vps_cmd",
        summary="国际及多地区本土流媒体解锁检测",
        scope_note="VPS 内执行 · 约 1~2 分钟 · 极低流量",
        homepage="https://github.com/lmc999/RegionRestrictionCheck",
        upstream_cmd="bash <(curl -fsSL https://raw.githubusercontent.com/lmc999/RegionRestrictionCheck/main/check.sh)",
    ),
    ToolSpec(
        id="iplark",
        name="IPLARK · 多库地理与 ASN 历史",
        category="ip",
        kind="web",
        summary="多源专业地理库原始数据与 ASN 历史变更记录（核验家宽/原生/广播 IP）",
        scope_note="外部 Web 查询 · 零流量（打开主页粘贴目标 IP）",
        homepage="https://iplark.com/",
        url_template="https://iplark.com/",
    ),
    ToolSpec(
        id="ipqs",
        name="IPQS · IP 风险与代理评分",
        category="ip",
        kind="web",
        summary="高敏 IP 欺诈/代理/VPN 风险查询，支持切换严格等级",
        scope_note="外部 Web 查询 · 零流量",
        homepage="https://www.ipqualityscore.com/",
        url_template="https://www.ipqualityscore.com/free-ip-lookup-proxy-vpn-test/lookup/{host}",
    ),
    ToolSpec(
        id="sys-check",
        name="系统与 BBR 状态快查",
        category="ops",
        kind="readonly_probe",
        summary="仅使用系统自带命令只读查看 OS、内核、CPU/内存/硬盘、BBR+FQ 状态与公网出口 IP",
        scope_note="只读检查 · 约 2 秒 · 无第三方下载",
        homepage="",
        upstream_cmd="uname -r && sysctl net.ipv4.tcp_congestion_control net.core.default_qdisc",
    ),
    ToolSpec(
        id="bbr-native",
        name="原生 sysctl 开启 BBR+FQ（命令参考）",
        category="ops",
        kind="reference",
        summary="Linux 内核 >= 4.9 通过 /etc/sysctl.d/99-bbr.conf 原生开启 BBR+FQ",
        scope_note="仅展示命令 · 会写入 sysctl 配置",
        homepage="https://www.kernel.org/doc/html/latest/networking/ip-sysctl.html",
        upstream_cmd=(
            "cat <<'EOF' | sudo tee /etc/sysctl.d/99-bbr.conf\n"
            "net.core.default_qdisc=fq\n"
            "net.ipv4.tcp_congestion_control=bbr\n"
            "EOF\n"
            "sudo sysctl --system"
        ),
        mutates_system=True,
    ),
    ToolSpec(
        id="bbr-ylx",
        name="BBR 加速脚本 (ylx tcp.sh)",
        category="ops",
        kind="ops_cmd",
        summary="第三方 BBR/内核管理脚本（常见选项 11：BBR+FQ）",
        scope_note="会修改内核/系统参数 · 上游为明文 HTTP · 执行前需输入 YES 确认",
        homepage="https://blog.ylx.me/",
        upstream_cmd="wget http://sh.xdmb.xyz/tcp.sh && bash tcp.sh",
        mutates_system=True,
    ),
    ToolSpec(
        id="tcp-omnitt",
        name="TCP 调参参考 (omnitt)",
        category="ops",
        kind="web",
        summary="TCP 缓冲区/参数调优工具参考页（不自动执行）",
        scope_note="外部参考页 · 调参前建议先保留 iPerf3 基准对比",
        homepage="https://omnitt.com/",
        url_template="https://omnitt.com/",
        mutates_system=True,
    ),
    ToolSpec(
        id="ddns",
        name="UE-DDNS（动态 IP 参考）",
        category="ops",
        kind="reference",
        summary="动态 IP 家宽定时刷新域名解析脚本参考",
        scope_note="仅展示命令与教程页 · 运维配置项",
        homepage="https://blog.03k.org/post/ue-ddns.html",
        upstream_cmd="curl -skLo ue-ddns.sh ddns.03k.org && sh ue-ddns.sh",
        mutates_system=True,
    ),
)

TOOLS_BY_ID: dict[str, ToolSpec] = {tool.id: tool for tool in TOOLS}

EXTERNAL_LOOKUP_IDS: tuple[str, ...] = (
    "bgp-tools",
    "itdog-ping",
    "itdog-tcping",
    "itdog-trace",
    "ping-pe",
    "iplark",
    "ipqs",
)

WORKFLOWS: tuple[WorkflowSpec, ...] = (
    WorkflowSpec(
        id="precheck",
        name="买前 / 开机无侵入预检",
        scenario="不登服务器、零流量汇总上游/全国 Ping & TCPing/去程/全球连通/IP 风险链接",
        tool_ids=EXTERNAL_LOOKUP_IDS,
    ),
    WorkflowSpec(
        id="standard",
        name="新机标准基线",
        scenario="常规 VPS 首次建档：只读系统与 BBR -> NodeQuality 综合基线 -> 流媒体解锁",
        tool_ids=("sys-check", "nodequality", "unlock"),
    ),
    WorkflowSpec(
        id="landing",
        name="落地 / 流媒体 / 家宽核验",
        scenario="侧重 IP 属性、ASN 历史、高敏风控与区域流媒体解锁",
        tool_ids=("iplark", "ipqs", "unlock", "nodequality"),
    ),
    WorkflowSpec(
        id="route-speed",
        name="路由与吞吐排障（直连 / 中转）",
        scenario="侧重国际故障定界、去回程路由、回国 TCP 单线程及本地↔VPS 真实拉流/UDP 丢包",
        tool_ids=("ping-pe", "itdog-trace", "nexttrace", "tcpquality", "iperf3"),
    ),
    WorkflowSpec(
        id="compute",
        name="建站 / 计算性能验收",
        scenario="侧重硬件规格、GB5/GB6、硬盘 IO 与端口带宽",
        tool_ids=("sys-check", "nodequality", "speedtest", "yabs"),
    ),
)

WORKFLOWS_BY_ID: dict[str, WorkflowSpec] = {wf.id: wf for wf in WORKFLOWS}


def tools_by_category(category: str) -> list[ToolSpec]:
    return [tool for tool in TOOLS if tool.category == category]


def external_lookup_tools() -> list[ToolSpec]:
    return [TOOLS_BY_ID[tid] for tid in EXTERNAL_LOOKUP_IDS]
