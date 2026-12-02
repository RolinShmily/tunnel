# scripts/

独立辅助脚本与工具包目录，均基于 Python 标准库（Python 3.10+），无第三方运行时依赖（配置编译包 `scripts/node_gen/` 归口见 [docs/config.md](config.md)）。

## `scripts/vps_bench/`

VPS 模版化测试流与单项第三方脚本统一启动菜单，纯 Python 标准库（Python 3.10+），无第三方依赖。

### 目录与模块

| 文件 | 职责 |
| --- | --- |
| `scripts/vps_bench/__main__.py` | CLI 与交互菜单入口（支持 `python3 scripts/vps_bench` 或 `PYTHONPATH=scripts python3 -m vps_bench` 启动） |
| `scripts/vps_bench/catalog.py` | 声明式注册表：全部上游脚本命令、外部站点 URL 模板、5 套模版化测试流与 5 个单项分类 |
| `scripts/vps_bench/probe.py` | 目标解析（`local` / `ssh` / `ip`）、`ssh -G` 别名主机/端口/用户解析、DNS/公网 IP 探测、本机/SSH 前置检查与只读系统/BBR 快查命令生成 |
| `scripts/vps_bench/runner.py` | 本机 / `ssh -t` 交互透传执行、远端前置守卫拼装、外部链接渲染、`NextTrace` / `SpeedTest` / `iPerf3` 命令构造与 SSH 双端联动 |
| `scripts/vps_bench/report.py` | Markdown 测评记录导出（默认写入被 `.gitignore` 忽略的 `dist/bench-reports/`） |
| `scripts/vps_bench/ui.py` | 终端交互菜单、向导交互与非交互 CLI 子命令调度 |

### 运行模式（`-t` / `--target`）

| 模式 | 参数示例 | 行为说明 |
| --- | --- | --- |
| `local` | `-t local`（默认） | 直接在当前机器执行（适合已 SSH 登录到 VPS 上运行，或测本机） |
| `ssh` | `-t ssh:root@1.2.3.4:2222` 或 `-t ssh:my-alias` | 在本地运行菜单，通过 `ssh -t` 交互透传至远端 VPS（远端无需部署本脚本）；通过 `ssh -G` 解析 `~/.ssh/config` 主机与端口用于生成外部链接；支持 `iPerf3` 远端启动一次性服务端（`iperf3 -s -1`）与本机自动联动 |
| `ip` | `-t ip:1.2.3.4` 或 `-t example.com` | 不登录服务器，仅生成外部查询链接及执行本机侧探测（如去程 `NextTrace`） |

### 模版化测试流（`--workflow <id>`）

| ID | 名称 | 编排步骤 | 适用场景 |
| --- | --- | --- | --- |
| `precheck` | 买前 / 开机无侵入预检 | `bgp-tools` → `itdog-ping` → `itdog-tcping` → `itdog-trace` → `ping-pe` → `iplark` → `ipqs` | 不登服务器、零流量核查上游、全国连通、端口可达、去程与 IP 风险 |
| `standard` | 新机标准基线 | `sys-check` → `nodequality` → `unlock` | 常规 VPS 首次建档：系统/BBR 只读状态 + 综合基线 + 流媒体解锁 |
| `landing` | 落地 / 流媒体 / 家宽核验 | `iplark` → `ipqs` → `unlock` → `nodequality` | 侧重 IP 属性、ASN 历史稳定性、高敏风控与本土/国际流媒体解锁 |
| `route-speed` | 路由与吞吐排障（直连 / 中转） | `ping-pe` → `itdog-trace` → `nexttrace` → `tcpquality` → `iperf3` | 区分国内出口与国际方向故障、验证双向路由、回国单线程 TCP 及真实拉流/UDP 丢包 |
| `compute` | 建站 / 计算性能验收 | `sys-check` → `nodequality` → `speedtest` → `yabs` | 侧重 CPU（GB5/GB6）、内存、硬盘 `fio` IO 与机房端口带宽 |

### 单项测试分类（`--run <id>` / `--show <id>`）

#### 1. 综合基准（`suite`）

| ID | 项目 | 执行位置 | 覆盖范围 |
| --- | --- | --- | --- |
| `nodequality` | [NodeQuality](https://github.com/LloydAsp/NodeQuality) | VPS 内 | 聚合 `xykt` 的 `HardwareQuality` / `IPQuality` / `NetQuality`，覆盖硬件、IP 属性、三网大包延迟、回程与国际互联 |
| `ecs` | [融合怪 (ECS)](https://github.com/oneclickvirt/ecs) | VPS 内 | 硬件、网络、流媒体解锁、IP 质量、25 邮件端口与三网回程，内置单项与三方脚本菜单 |
| `yabs` | [YABS](https://github.com/masonr/yet-another-bench-script) | VPS 内 | 虚拟化与指令集（AES-NI/VM-x）、`fio` 50/50 混合 IO、国际 `iperf3`、Geekbench 6 |

#### 2. 路由与连通性（`route`）

| ID | 项目 / 站点 | 执行位置 | 覆盖范围 |
| --- | --- | --- | --- |
| `bgp-tools` | [BGP.tools](https://bgp.tools/) | 外部 Web | ASN 路由拓扑、上游 Transit（Tier1/T2/T3）与 IX 互联 |
| `itdog-ping` | [ITDOG Ping](https://www.itdog.cn/) | 外部 Web | 国内多省三网 ICMP Ping 延迟与丢包 |
| `itdog-tcping` | [ITDOG TCPing](https://www.itdog.cn/) | 外部 Web | 国内多省三网到指定端口（默认 `443`，可用 `-p` 指定）的 TCP 连通性 |
| `itdog-trace` | [ITDOG Traceroute](https://www.itdog.cn/) | 外部 Web | 国内多地区节点到目标 IP 的去程路由 |
| `ping-pe` | [Ping.pe](https://ping.pe/) | 外部 Web | 全球多地区节点延迟、丢包与 MTR（定界国内出口 vs 国际方向故障） |
| `nexttrace` | [NextTrace](https://github.com/nxtrace/NTrace-core) | 向导（本机 / VPS） | 逐跳路由追踪与 ASN/精品线路标注；支持本机测去程、VPS 测回程与按需安装 |

#### 3. 带宽与吞吐（`speed`）

| ID | 项目 | 执行位置 | 覆盖范围 |
| --- | --- | --- | --- |
| `tcpquality` | [TcpQuality](https://github.com/ibsgss/TcpQuality) | VPS 内 | VPS 到电信/联通/移动/教育网的 TCP 大包回程与单线程速度 |
| `speedtest` | [Ookla SpeedTest](https://www.speedtest.net/apps/cli) | 向导（VPS 内） | 机房就近节点端口带宽测试；支持自动测速、列节点（`-L`）、指定节点（`-s`）与官方 CLI 安装 |
| `iperf3` | [iPerf3](https://iperf.fr/) | 向导（双端） | 端到端 TCP/UDP 吞吐与稳定性测试（上下行 `-R`、多线程 `-P`、时长 `-t`、UDP `-u -b`）；`ssh` 模式下支持远端一次性服务端自动联动 |

#### 4. IP 质量与解锁（`ip`）

| ID | 项目 / 站点 | 执行位置 | 覆盖范围 |
| --- | --- | --- | --- |
| `unlock` | [RegionRestrictionCheck](https://github.com/lmc999/RegionRestrictionCheck) | VPS 内 | 国际及多地区本土流媒体解锁检测（直拉上游 GitHub `main/check.sh`，规避已停放的 `check.unlock.media`） |
| `iplark` | [IPLARK](https://iplark.com/) | 外部 Web | 多源地理库原始数据与 ASN 历史变更记录（核验家宽/原生/广播 IP） |
| `ipqs` | [IPQS](https://www.ipqualityscore.com/) | 外部 Web | IP 欺诈/代理/VPN 风险评分，支持页面切换严格等级 |

#### 5. 系统与调优（`ops`）

| ID | 项目 / 站点 | 属性 | 说明 |
| --- | --- | --- | --- |
| `sys-check` | 系统与 BBR 状态快查 | 只读 | 使用系统自带命令查看 OS、内核、硬件概览、`tcp_congestion_control` / `default_qdisc` 与公网出口 IP |
| `bbr-native` | Linux `sysctl` 原生 BBR+FQ | 仅命令参考 | 展示内核 >= 4.9 写入 `/etc/sysctl.d/99-bbr.conf` 开启 `bbr + fq` 的标准命令，不自动执行 |
| `bbr-ylx` | [ylx tcp.sh](https://blog.ylx.me/) | 会改系统 | 第三方 BBR/内核脚本（上游为明文 HTTP）；执行前强制二次输入 `YES` 确认 |
| `tcp-omnitt` | [OmniTT](https://omnitt.com/) | 外部参考 | TCP 参数调优参考页，不自动执行 |
| `ddns` | [UE-DDNS](https://blog.03k.org/post/ue-ddns.html) | 仅命令参考 | 动态 IP 家宽 DDNS 脚本参考，不自动修改定时任务 |

### 解耦与安全约束

- **上游解耦**：所有上游命令与链接模板均集中维护在 `catalog.py`，执行前完整展示原始上游命令与官网；任意项目均可直接复制原始命令脱离本脚本单独运行。
- **高风险隔离**：只读查询/基准测试与会修改内核/系统配置的脚本严格分区；涉及系统变更的 `bbr-native` / `tcp-omnitt` / `ddns` 仅提供参考，不自动执行；`bbr-ylx` 需手动输入大写 `YES` 确认。
- **前置检查与上游已知约束（`nodequality`）**：
  - 需 `root` 权限（`chroot` + `mount`）及约 1.5 GB 空余磁盘，且不可在 `/tmp` 或 `tmpfs` 下运行（易因 tmpfs 容量不足触发 `No space left on device`；必要时可手动传 `-d <目录>` 指定工作目录）。`local` 模式在本机直接预检，`ssh` 模式先离线校验 SSH 登录用户并在单次 SSH 会话内附加远端守卫，不满足条件时以退出码 `2` 拦截（可用 `--skip-preflight` 跳过）。
  - 上游 `post_cleanup` 即使全流程成功也固定返回退出码 `1`，不能以退出码判定成败，请以终端输出或报告链接为准（导出的 Markdown 报告会标注「非成败判据」）。
  - 测试结束会自动将 `result.zip` 上传至 `api.nodequality.com` 并生成公开链接，属上游既定行为。
  - 内置 `NetQuality` 的「国内测速」段依赖上游公共节点，若全部返回 `ERROR` 属上游无可用国内测速节点而非本机故障；回国/端到端测速可补跑 `tcpquality` 或 `iperf3`。
- **测评记录沉淀**：菜单 `[r]` 可导出包含目标信息、当前时段标签（平峰 / 晚高峰 `20:00-23:00`）、全部外部查询链接、上游报告链接、备注与会话命令记录的 Markdown 文件至 `dist/bench-reports/`（可通过 `--report-dir` 指定目录）。

### 常用命令

```bash
python3 scripts/vps_bench                                           # 打开交互菜单（默认 local）
python3 scripts/vps_bench -t ssh:root@1.2.3.4                       # 本机菜单遥控远端 VPS
python3 scripts/vps_bench -t ssh:my-alias -p 8443 --label JP-Node   # 使用 SSH 别名、自定义 TCPing 端口与备注
python3 scripts/vps_bench -t ip:1.2.3.4                             # 仅目标 IP 外部查询模式
python3 scripts/vps_bench --list                                    # 列出全部测试流与单项分类
python3 scripts/vps_bench -t ssh:root@1.2.3.4 --workflow standard   # 按指定模版化测试流执行
python3 scripts/vps_bench -t ssh:root@1.2.3.4 --workflow route-speed --dry-run
python3 scripts/vps_bench --show nodequality                        # 查看工具范围与原始上游命令
python3 scripts/vps_bench --links 1.2.3.4 -p 443                    # 输出全部外部查询直达链接
python3 scripts/vps_bench -t ssh:root@1.2.3.4 --run nodequality --dry-run
python3 scripts/vps_bench --run sys-check                           # 本机执行只读系统与 BBR 状态快查
```

---

## `scripts/reality_sni/`

VLESS-Reality 伪装 SNI（`reality.sni` / `reality.handshake_host`）自动发现与严格审计工具，纯 Python 标准库（Python 3.8+），零第三方依赖，无需在目标 VPS 上预装 `openssl`/`dig`/`curl` 或克隆本仓库。

### 目录与模块

| 文件 | 职责 |
| --- | --- |
| `scripts/reality_sni/__main__.py` | CLI 入口（支持 `python3 scripts/reality_sni` 或 `PYTHONPATH=scripts python3 -m reality_sni`） |
| `scripts/reality_sni/catalog.py` | 内置 30 国/地区近百个已实测无 CDN 高校/机构镜像目录（离线兜底）、CDN/学术机构分类特征库，以及 Arch Linux / Gentoo / Debian / CRAN 四源并发实时镜像索引拉取 |
| `scripts/reality_sni/probe.py` | 纯 Python RFC 1035 UDP DNS（`A`/`CNAME`/`TXT` + Team Cymru ASN 查询）、RFC 8446 原始 TLS 1.3 `X25519` ClientHello 与 HRR 检测、`ssl` CA/ALPN 验证、HTTP/1.1 `HEAD` 响应头 CDN 探测与带前向 DNS 反伪装校验的 `/24` 同段扫描 |
| `scripts/reality_sni/scoring.py` | 严格准入门禁（TLS 1.3、X25519 无 HRR、ALPN `h2`、有效 CA 证书、零 CDN、HTTP `< 400`）、四级信誉分层（`academic` / `institutional` / `subnet` / `community`）、综合打分与同 IP 去重 |
| `scripts/reality_sni/cli.py` | 本机直跑、`--ssh <dest>` 无落地内存打包远端执行、`--verify-local` 本地连通性复核、JSON 导出与 `config.json` `reality` 片段输出 |

### 审计准入门禁与选型策略

- **硬性门禁（任一不满足即拒绝）**：
  1. 严格协商 **TLS 1.3**（`0x0304`）；
  2. 原生接受 **X25519** 密钥共享且不触发 **HelloRetryRequest (HRR)**；
  3. 协商 **ALPN `h2`**（排除仅 `http/1.1` 的老旧镜像站）；
  4. 通过系统 CA 链与主机名 SAN 校验，且证书剩余有效期 >= 15 天；
  5. **零 CDN 特征**：综合检测 DNS 多跳 CNAME 链、Team Cymru ASN/Org 与 HTTP 响应头（`cf-ray`、`x-amz-cf-id`、`x-fastly-request-id`、`x-akamai-*`、`x-served-by`、`server`、`via` 等），过滤 Cloudflare / Fastly / Akamai / CloudFront / DataCamp 等 CDN 托管域名；
  6. HTTP 根路径状态码 `< 400`（`200` 优先，跨域名重定向扣分）。
- **同 `/24` 网段扫描反伪装校验**：自动扫描 VPS 同 `/24` 开放 `443` 的主机后，强制校验**证书域名 A 记录必须反指回该邻居 IP**，直接过滤掉同段内其他用户借壳大站的 Reality 代理节点；通过校验的同段站点仍标注提示，建议人工核验非他人临时占位页，默认主推荐优先输出同区高分无 CDN 高校/机构软件镜像站。

### 常用命令

```bash
python3 scripts/reality_sni                                        # 在目标 VPS 上直接运行（自动识别国家/ASN/网段）
python3 scripts/reality_sni --ssh root@1.2.3.4                     # 本机经 SSH 远端测任意 VPS（支持 root@ip:port 与 ~/.ssh/config 别名，远端免部署）
python3 scripts/reality_sni --ssh my-vps --verify-local            # 远端筛选后再由本机复核 Top 候选的 TLS 1.3 连通性
python3 scripts/reality_sni --ssh my-vps --no-subnet --top 10      # 跳过 /24 扫描，仅测同区高校/机构镜像站
python3 scripts/reality_sni --region EU --offline                  # 离线仅使用内置已验目录
python3 scripts/reality_sni --only-custom -d mirror.hs-esslingen.de -d mirrors.xtom.de
python3 scripts/reality_sni --ssh my-vps --show-rejected --out dist/sni-report.json
```
