# server/

服务端 `sing-box` 配置基座与拓扑/网络栈 Profile 定义目录，由根目录 `config.py` 编译至 `dist/server/`（协议字段填写与拓扑开关见 [docs/config.md](config.md)）。

## 源文件结构

| 文件 | 职责 |
| --- | --- |
| `sing-box-base.json` | 公共基座：统一维护 `log`、`outbounds`（`direct`）与基础 `route`（`inbounds` 留空，编译期动态注入） |
| `profiles.json` | 声明式服务端矩阵（与 `client/profiles.json` 保持 `{ stacks, profiles }` 镜像结构）：定义 3 套自包含拓扑（`direct` / `forward` 双端 / `relay` 双端）× 2 种网络栈（`dual` / `v4only`） |

## 渲染产物一览（`dist/server/`）

| 产物文件 | Target ID | 拓扑与栈 | 运行时路由与监听行为 |
| --- | --- | --- | --- |
| `sing-box.json` | `server-direct` | 单机直出（双栈） | 监听 `::`，承载 `server.common.inbounds`，`route.final: "direct"` |
| `sing-box-v4only.json` | `server-direct-v4only` | 单机直出（纯 IPv4） | 监听 `0.0.0.0`，路由显式拒绝 IPv6 出站（`ip_version: 6`、`action: reject`、`no_drop: true`） |
| `sing-box-forward.json` | `server-forward` | 四层转发中继端（双栈） | 监听 `::`，对非 CDN 入站生成 `type: "direct"` 端口转发，零二次加密、无规则 |
| `sing-box-forward-v4only.json` | `server-forward-v4only` | 四层转发中继端（纯 IPv4） | 监听 `0.0.0.0`，不做 `ip_version: 6` 拒绝（由落地端决定出口栈） |
| `sing-box-forward-landing.json` | `server-forward-landing` | 四层转发落地端（双栈） | 监听 `::`，承载全部 `server.common.inbounds`，`route.final: "direct"` |
| `sing-box-forward-landing-v4only.json` | `server-forward-landing-v4only` | 四层转发落地端（纯 IPv4） | 同上，监听 `0.0.0.0`，路由显式拒绝 IPv6 出站 |
| `sing-box-relay.json` | `server-relay` | 协议级分流中转端（双栈） | 监听 `::`，解密 `server.common.inbounds` 并按 `relay.route` 分流或全量转发至 `landing-out` |
| `sing-box-relay-v4only.json` | `server-relay-v4only` | 协议级分流中转端（纯 IPv4） | 监听 `0.0.0.0`；`route.default: "direct"` 时将 `ip_version: 6` 拒绝规则置于 `landing-out` 规则之后，不影响落地端双栈出口 |
| `sing-box-relay-landing.json` | `server-relay-landing` | 协议级分流落地端（双栈） | 监听 `::`，仅承载 `relay.landing.inbound`，`route.final: "direct"` |
| `sing-box-relay-landing-v4only.json` | `server-relay-landing-v4only` | 协议级分流落地端（纯 IPv4） | 同上，监听 `0.0.0.0`，路由显式拒绝 IPv6 出站 |

## 中转拓扑运行时行为

- **`forward`（四层透明转发对）**：中继端（`sing-box-forward*.json`）对非 CDN（未设 `client.host`）的启用协议按四层传输（`tcp`/`udp`）生成 1:1 的 `type: "direct"` 端口转发入站（`override_address` / `override_port` 指向 `forward.landing_host`），**不存密钥证书、不做二次加解密、无规则分流**，同时通过用户态 TCP 终结实现分段 BBR 加速；真正解密在落地端（`sing-box-forward-landing*.json`）完成。
- **`relay`（协议级二次代理 + 服务端分流对）**：中转端（`sing-box-relay*.json`）解密 `server.common.inbounds` 并通过 `landing-out` 加密转发至落地端（`sing-box-relay-landing*.json`）：
  - `route.default: "direct"`（默认）：普通流量由中转端 `direct` 直出，命中 `MetaCubeX/meta-rules-dat`（`sing` 分支 `.srs` 二进制规则集，默认 `ai` 即 `category-ai-!cn.srs`）或自定义域名后缀的流量走 `landing-out`。
  - `route.default: "landing"`：全量流量走 `landing-out`，不加载任何规则集，中转端不做 `ip_version: 6` 拒绝。
- **中转端 DNS 自动注入（sing-box 1.12+）**：当 `forward.landing_host` 或 `relay` 实际拨号的落地地址为域名，或在 `relay` 分流模式下以 `direct` 拉取远程 `.srs` 规则集时，中转端产物自动注入 `type: "local"` DNS 服务器与 `route.default_domain_resolver`（`v4only` 栈附加 `strategy: "ipv4_only"`）；纯 IP 直连且无需 `direct` 下载远程规则集时不注入多余 DNS 块。

## 入站协议特性

可按需组合启用 1~N 个入站，不强制同时部署；四层端口按 TCP / UDP 独立校验（例如 `hysteria2` UDP `443` 可与 TCP 协议共用 `443`）。全部 4 种协议均同时支持作为客户端入站与中转→落地隧道协议：

| Protocol Type | 传输层 | 默认 Tag | 服务端核心与运行时说明 |
| --- | --- | --- | --- |
| `vless-reality` | TCP | `vless-vision-reality-in` | VLESS + Vision + Reality 主力直连，无需域名证书 |
| `anytls` | TCP | `anytls-in` | AnyTLS over TLS 会话复用与流量填充，要求 `sing-box >= 1.12.0` 且须配置有效证书/私钥 |
| `hysteria2` | UDP | `hysteria-in` | Hysteria2 + TLS 弱网/高丢包加速通道，须配置证书与私钥 |
| `vless-ws` | TCP | `vless-ws-in` | VLESS + TLS + WebSocket（可选 CDN 优选域名中转），默认启用 `max_early_data: 2048`（0-RTT） |

> 同协议部署多个实例且未显式指定 `tag` 时，自动按节点 `name` 生成唯一 tag（如 `anytls-<slug>-in`）。
