# client/

客户端配置基座与场景 Profile 定义目录，由根目录 `config.py` 编译至 `dist/client/` 后使用（配置项填写与 Profile 开关见 [docs/config.md](config.md)）。

## 源文件结构

| 文件 | 职责 |
| --- | --- |
| `mihomo-base.yaml` | 公共单一真相源：统一维护 `sniffer`、`dns`、策略组骨架、`rules` 与全部 `rule-providers`，节点与场景差异通过显式 `# @slot:*` 插槽注入 |
| `profiles.json` | 声明式客户端场景矩阵：定义 4 种运行形态（`desktop` / `lan` / `router` / `tailscale`）× 2 种网络栈（`dual` / `v4only`）的差异参数 |

## 渲染产物一览（`dist/client/`）

| 产物文件 | Profile ID | 适用场景 | 关键特性 |
| --- | --- | --- | --- |
| `mihomo-clash.yaml` | `desktop` | 桌面单机（双栈） | `allow-lan: false`，双 TUN 模式（兼容独立 Tailscale 客户端） |
| `mihomo-clash-v4only.yaml` | `desktop-v4only` | 桌面单机（纯 IPv4） | 同上，关闭 IPv6 并拦截公网 IPv6 回退 IPv4 |
| `mihomo-clash-lan.yaml` | `lan` | 局域网共享代理（双栈） | `allow-lan: true`、`auto-redirect: false`、`strict-route: false`，避免劫持桥接流量，预留 `proxy-providers` 模板位 |
| `mihomo-clash-lan-v4only.yaml` | `lan-v4only` | 局域网共享代理（纯 IPv4） | 同上，纯 IPv4 变体 |
| `mihomo-clash-router.yaml` | `router` | Linux 软路由 / 透明网关（双栈） | `auto-redirect: true`（nftables）、`dns.listen: 0.0.0.0:1053`、`fake-ip-ttl: 10` |
| `mihomo-clash-router-v4only.yaml` | `router-v4only` | Linux 软路由 / 透明网关（纯 IPv4） | 同上，纯 IPv4 变体 |
| `mihomo-clash-tailscale.yaml` | `tailscale` | 手机 / 轻客户端（单 TUN 双栈） | 内置 `type: tailscale` 原生出站，不排除 Tailscale 网段，将 `100.64.0.0/10`、`fd7a:115c:a1e0::/48`、`+.ts.net` 直送 `Tailscale` 节点 |
| `mihomo-clash-tailscale-v4only.yaml` | `tailscale-v4only` | 手机 / 轻客户端（单 TUN 纯 IPv4） | 同上，纯 IPv4 变体 |
| `mihomo-clash-nodes.yaml` | `nodes` | 独立节点池 | 仅包含已启用的远端代理节点（不含 `Direct`/`Tailscale`），供支持 `proxy-providers` 的环境单独引用 |
| `v2ray-nodes.txt` | `v2ray-nodes` | 通用节点导入 | 按 `config.json` 中已启用协议动态输出标准分享 URI（`vless://`、`anytls://`、`hysteria2://`），供 v2rayN 等客户端使用 |
| `uri` | （自动生成） | 产物索引清单 | 无扩展名文本文件，每行一个除 `uri` 本身外的已渲染客户端文件名 |

## 通用约定

- **核心版本要求**：节点列表由配置动态注入（不再写死固定协议）；启用 `anytls` 时，客户端 Mihomo 核心需 `>= v1.19.3`。
- **代理组**：默认精简为 `Proxy`（手动选择）+ `Auto`（`fallback` 严格优先级回退）+ `Direct`；启用 `client.common.landing` 时额外注入 `Landing`（单通道出口切换组），不拆分多服务分组。
  - **`Auto`** 为 `fallback`，按配置的启用节点顺序依次探测，末位固定为 `Direct`，取第一个健康检查通过的节点，**不做延迟比较**。首选节点只要能通就一定选它，后续节点仅在上游确实不可用时才接管，`Direct` 置于末位保证只要还有节点可用，代理流量就不会脱离隧道（手动专属节点可排除在 `Auto` 外，见 [docs/config.md](config.md)）。
  - `fallback` 语义本身已是「固定优先级 + 不可用才降级」，**无需 `url-test`**：`url-test` 按延迟排序，会让快但非首选的节点抢占（且 `Direct` 无加密无绕路，结构性永远最快，纳入后必然抢占代理流量）。
  - `max-failed-times: 3` 的语义是**「连续 3 次实际拨号失败后强制触发一次健康检查」**（而非「累计失败 3 次才降级」）——它让节点在两次 `interval` 之间死掉时也能被快速降级，避免黑洞节点持续接收流量；`timeout: 5000` 容忍瞬时高延迟。
  - `Auto` 未启用 `lazy`，避免无流量时跳过健康检查导致 `Direct` 处于过期状态；末位的 `Direct` 必须保持被探测，才能在需要时立即接管。
  - `Proxy` 组的可用性兜底由 Tailscale/Headscale 的 `Direct` 规则独立保证，不依赖 `Auto`。
- **组切换不会中断已建立的连接**：Mihomo 在连接建立时即绑定具体 outbound 实例，策略组切换只影响后续新建连接的选路，不会触碰已建立的 TCP/UDP 会话。实测（`type: select` 组，切换前后同一连接 ID 保持，`chains` 跟随新组）：

  | 测试 | 结果 |
  | --- | --- |
  | TCP 长连接跨切换 | 切换后连接继续传输 18s，未断开 |
  | UDP 会话跨切换 | 切换前后均正常收发 |
  | 切换瞬间丢包（60 包 / 0.1s 间隔） | 丢包 0 |

  因此排查游戏卡顿时**不应把「策略组切换」当作抖动源**。旧版 `fallback` 的问题在于 `timeout: 3000` 过于苛刻，节点瞬时高延迟即被判定失败并降级；当前配置用 `timeout: 5000` 放宽判定、`max-failed-times: 3` 加速真实故障的降级，并用固定优先级顺序代替延迟比较，避免选到「延迟低但非首选」的节点。

  另外实测了**降级期间的 UDP 连续性**：在 `fallback` 从首选节点降级到备用节点、再回切的全过程中，以 0.3s 间隔连续发送 12 个 UDP 包，**丢包 0**。连接在建立时即绑定具体 outbound，降级不影响已建立的会话。

  真正的抖动源应在 Mihomo 之外排查：无线省电模式（实测关闭后 p90 延迟抖动降约 58%）、上行带宽饱和、以及节点自身的延迟波动（可通过 `journalctl -u mihomo | grep -E "timeout|switch|dial"` 在卡顿时刻确认是否与 Mihomo 相关）。
- **`Landing` 组（落地机经 A 中转，`client.common.landing.enabled = true` 时）**：
  - **单通道全量继承**：启用落地后，`custom_proxy`、各 `RULE-SET,*,Proxy` 与兜底 `MATCH,Proxy` 全部改指 `Landing` 组——不再按站点分流，所有代理流量由一个开关决定出口。
  - **`Landing` 组候选**：`[落地节点1..n, Proxy, Direct]`（落地节点名用位置简写，如 `US`）：
    - 选 **`US` 等落地节点** → 全量流量 本机 → 主线节点（`dialer-proxy: Proxy` 仅拨号通路，主线不解密/不承载落地入站）→ 落地机 → 公网。
    - 选 **`Proxy`** → 一键回退主线直出（无需改配置即可关闭落地）。
    - 选 **`Direct`** → 全直连（排查用）。
  - **落地节点不进 `Proxy` / `Auto`**：避免 `US(dialer Proxy) -> Proxy -> US -> …` 环；主线节点仍留在 `Proxy` / `Auto` 供 `dialer-proxy` 拨号与 Landing 内回退使用。
  - **面板操作**：规则链上只有一个生效开关——开启落地时操作 `Landing` 组（其它组点了不产生路由效果）；未开启落地时操作 `Proxy` 组（`Landing` 不出现）。切换即对新连接生效，不中断已建立连接（见上文「组切换不会中断已建立的连接」实测）。
  - **协议限制**：落地机 B 仅支持 TCP 传输协议（`vless-reality` / `anytls` / `vless-ws`）；`hysteria2`（UDP）经 `dialer-proxy` 链式拨号不稳定，校验层直接拒绝。

- **双栈 vs `-v4only`**：`-v4only` 关闭 `ipv6` 与 `dns.ipv6`，并在私网/Tailscale 规则之后通过 `IP-CIDR6,::/0,REJECT,no-resolve` 快速拒绝公网 IPv6，避免无 IPv6 环境下直连报错或卡顿。
- **DNS 与分流**：FakeIP 模式 + `prefer-h3: false`（DoH 走 TCP；`prefer-h3: true` 会让 DoH3 依赖 UDP，代理抖动时出现 `[UDP] dial Proxy mihomo --> 8.8.8.8:443 i/o timeout` 导致全屋 DNS 超时），按 `nameserver-policy` 分流国内/海外解析；非 CN 域名拦截 `UDP 443`（QUIC 回退 HTTP/2，`REJECT` 返回 RST 使客户端立即回落而非等待超时）；`custom_direct` 与 `custom_proxy` 均置于可选 `adblock`（`RULE-SET,adblock,REJECT`）之前，分别作为直连/代理白名单覆盖去广告误杀（非 CN QUIC 拦截仍位于 `custom_proxy` 之前）；全量采用 `.mrs` 二进制 `rule-providers`。
- **双 TUN 与单 TUN 边界**：
  - 官方 Tailscale 统一区分「内网数据面/P2P UDP 直连」与「官方控制面/官网/DERP TCP 代理」：`tailscale.com` / `tailscale.io` 通过代理 DNS（`8.8.8.8#Proxy`）解析真实 IP 并排除 FakeIP，TCP 连接经 `custom_proxy` 走 `Proxy`，而 `tailscaled` UDP 与 `41641` P2P / STUN 由 `RULE-SET,tailscale,Direct` 优先直连。
  - `desktop` / `lan` / `router` 双 TUN Profile 在 `tun.route-exclude-address` 排除 Tailnet 网段，并将 `+.ts.net` 在 `dns.nameserver-policy` 指向本地 MagicDNS（`100.100.100.100`），适配系统独立 Tailscale 客户端。
  - `tailscale` 单 TUN Profile 用于单 VPN 槽位设备（如手机），由 Mihomo `type: tailscale` 直接承接 Tailnet 流量与 `ts://Tailscale` 解析，并支持注入 `dialer-proxy` 让官方控制面/DERP 经代理建立连接（字段配置见 [docs/config.md](config.md)）。
