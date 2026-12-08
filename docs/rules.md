# rules/

自定义 Mihomo 规则集目录，均采用 `behavior: classical`、`format: text` 格式（每行省略策略目标，由客户端 `RULE-SET` 统一指定）。

## 文件一览

| 文件 | 对应 Provider | 作用 |
| --- | --- | --- |
| `tailscale.list` | `tailscale` | 官方 Tailscale 数据面与打洞直连：含 Tailnet 虚拟网段（`100.64.0.0/10`、`fd7a:115c:a1e0::/48`）、MagicDNS 域名（`ts.net`）以及 Tailscale 进程/端口的 UDP 流量（`tailscaled` / `tailscale` / `IPNExtension` UDP、`UDP 41641` 源/目的端口及 `UDP 3478` STUN），保证内网互访与国内设备间 P2P 打洞直连。同时挂载于 `dns.fake-ip-filter`（仅提取其中的 `ts.net` 域名项），防止 MagicDNS 落入 FakeIP |
| `direct.list` | `custom_direct` | 自定义直连白名单，内置 `.local`、`172.32.0.0/12`、Steam 国内 CDN/CM 修复（`steamcdn-a.akamaihd.net`、`cm.steampowered.com`、`steamserver.net`）、Steam 下载 CDN（`steamcontent.com`）、TGPRO 社区服直连（`tgpro.top`、`tgpro.net`、`tgprocs.net`）及 Rockstar Games / GTAO / RDO 线上直连（R 星域名与 Akamai CDN、`battleye.com`、Take-Two AS46555 IP 段与官方 P2P UDP 端口 `6672` / `61455-61458`）。优先级高于去广告与代理规则，同时挂载于国内 `dns.nameserver-policy` 与 `dns.fake-ip-filter`（仅提取其中域名项），避免自定义直连域名落入 FakeIP |
| `proxy.list` | `custom_proxy` | 自定义代理白名单，强制指定域名或 IP 走 `Proxy`（默认含 `dns.google`、`cloudflare-dns.com` 以及官方 Tailscale 控制面/官网/DERP TCP 域名 `tailscale.com`、`tailscale.io`；UDP P2P/STUN 由前置的 `tailscale.list` 优先放行直连）。优先级高于去广告规则，可兼作海外域名去广告误杀白名单 |

## 维护说明

- 每份文件需至少保留一条有效规则，避免 Mihomo 加载空规则集报错。
- 客户端默认从 GitHub `main` 分支拉取（每 24 小时更新），修改后需推送远端并在客户端刷新对应 rule-provider 生效。

### Steam 分流的域名边界

`steamcontent.com` 与 `steamusercontent.com` / `steamstatic.com` 是**三个互不相干的独立域名**，`DOMAIN-SUFFIX,steamcontent.com` 不会匹配到后两者：

| 域名 | 用途 | 建议出口 |
| --- | --- | --- |
| `cache*-<pop>.steamcontent.com` | depot 游戏本体下载 | `Direct`（实测 HK 节点比代理快约 600ms） |
| `steamstatic.com` 系（`community` / `avatars` / `shared`） | 社区页面静态资源 | 走 `steam_domain` 默认策略 |
| `steamusercontent.com` 系（`images`） | 用户上传内容 | 走 `steam_domain` 默认策略 |
| `steamcommunity.com` / `store.steampowered.com` / `api.steampowered.com` | 社区、商店、API | 走 `steam_domain` 默认策略 |

> `steamcdn-a.akamaihd.net` 的直连规则沿用上游 [powerfullz/override-rules](https://github.com/powerfullz/override-rules) `SteamFix.list` 与 dogfight360 方案。该规则的前提是 DNS 能解析到 Akamai 国内节点；若使用 AliDNS DoH 等解析到欧洲节点，实测代理反而快约 200ms，可酌情移除。

### Rockstar Games 与线上模式直连边界

Rockstar 对会话 IP 变动非常敏感：开启/关闭代理或代理组发生故障切换导致出口 IP 变化时，Launcher 客户端与网页端账号会话会被直接踢下线并触发风控。此外，由于 `custom_direct` 挂载于 `dns.fake-ip-filter` 而 `sniffer` 仅嗅探 `80/8080-8880/443/8443`，线上模式（GTA Online / Red Dead Online）的非 443 服务器流量、BattlEye 反作弊与 P2P UDP 联机若仅靠域名规则仍会落入 `MATCH,Proxy`。因此 `direct.list` 按以下边界完整放行：

| 规则类别 | 具体条目 | 用途 | 出口 |
| --- | --- | --- | --- |
| R 星主域与 CDN | `rockstargames.com`、`rsg.sc`、`rsg.ms`、`rockstarnorth.com`、`{gamedownloads,media,videos}-rockstargames-com.akamaized.net` | 账号登录（`signin` / `scapi`）、Social Club、ROS 在线服务、前端静态资源与游戏更新下载 | `Direct` |
| 反作弊 | `battleye.com` | GTA Online PC 必需的 BattlEye 反作弊初始化与更新（避免 FakeIP 导致启动失败） | `Direct` |
| Take-Two AS46555 IP 段 | `104.255.104.0/22`、`164.153.136.0/22`、`192.81.240.0/21`、`198.133.210.0/24`（`no-resolve`） | 覆盖 ROS / Social Club 等非 443 TCP/UDP 连接，避免返回真实 IP 后因 `sniffer` 端口盲区落回代理（注：AS46555 亦含部分 2K Games 服务） | `Direct` |
| 官方 P2P UDP 端口 | `UDP 6672`、`UDP 61455-61458`（`SRC-PORT` / `DST-PORT`，其中 `SRC-PORT 61455-61458` 排除 `DST-PORT 443`） | GTAO / RDO 玩家间 P2P 联机与战局同步，且避免临时源端口碰撞误放行非 CN QUIC | `Direct` |
| 共享验证域（刻意不直连） | `arkoselabs.com`、`recaptcha.net` | 多站点共用验证码域，避免仅直连单子域导致 Arkose 内部 IP 割裂或影响 OpenAI/GitHub 等其他代理站点 | `Proxy` |

> 若本地宽带直连海外 P2P 战局丢包或频繁单人战局，可叠加专用游戏加速器；由于 Mihomo 已将 R 星流量全部放行直连，两者不会互相抢路由。

### 不内置 `PROCESS-NAME` 游戏进程规则

`direct.list` **刻意不包含** `PROCESS-NAME,cs2.exe` 一类进程规则，原因：

| 场景 | 结果 | 说明 |
| --- | --- | --- |
| router / lan 透明网关 | 永不命中 | LAN 转发流量在网关内核中不存在对应 socket，进程信息不可得 |
| 桌面单机 TUN / 系统代理 | 命中但有害 | 需 `find-process-mode: always`（TUN 还需管理员权限）；一旦命中会把该进程**全部**连接直连，包括 `api.steampowered.com`、`steamcommunity.com` 等直连不可达的目标，导致登录/好友/库存失效 |

进程规则的粒度是「进程」，无法区分「游戏数据」与「账号服务」；而 IP / 域名规则的粒度可以。实测 `api.steampowered.com` 直连失败、代理 886ms 可用，因此进程规则会直接造成功能异常。

若需要优化游戏联机延迟，应使用 IP 规则而非进程规则，且注意上游经验：Valve AS32590 大段（如 `155.133.224.0/19`）会误伤非 Steam 应用，参见 [femoon 的分流笔记](https://femoon.top/blog/steam-slow-download-clash-split-routing) 中「2025-03-12 删除了 IP 段匹配」的说明。

> `rules/tailscale.list` 中的 `PROCESS-NAME,tailscaled` 等规则不受此限制影响：它们只用于桌面单机模板识别本机 Tailscale 客户端的 UDP 打洞流量，且在 `AND` 复合条件中限定 `NETWORK,udp`，不适用于透明网关场景。
