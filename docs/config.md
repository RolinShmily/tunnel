# config

根目录配置与编译系统文档，涵盖 [config.py](../config.py)、[config.example.json](../config.example.json)、[config.schema.json](../config.schema.json)、本地配置 `config.json` / `config.jsonc` 及内部编译包 `scripts/node_gen/`。

> 编译产物的具体文件名与运行时策略见 [docs/client.md](client.md) 与 [docs/server.md](server.md)。

## 根目录文件一览

| 文件 | 是否入库 | 职责 |
| --- | --- | --- |
| `config.py` | 是 | 极薄 CLI 启动入口，转发至 `scripts/node_gen/cli.py`（也可直接运行 `python scripts/node_gen`） |
| `config.example.json` | 是 | 配置模板示例，关联 `$schema` 以启用编辑器悬停提示与补全 |
| `config.schema.json` | 是 | JSON Schema（Draft-07），为 VS Code / Antigravity / JetBrains 提供字段说明、协议级自动补全与实时格式校验 |
| `dist-example/` | 是 | 基于 `config.example.json` 展开全部 4 种协议与全部客户端/服务端拓扑的示例产物，保留 `<placeholder>` 供审阅；由 `python config.py --example` 重新生成 |
| `config.json` / `config.jsonc` | 否（`.gitignore`） | 本地真实配置；默认先找 `config.json`，不存在则回退 `config.jsonc`，两者均支持 `//` 与 `/* */` 注释 |

## 镜像顶层结构与命名约定

`server` 与 `client` 采用 **完全镜像的三段式骨架** `{ stacks, common, profiles }`，所有主机统一命名为 `host`，协议类型统一命名为 `type`：

```text
config.json
├── server
│   ├── stacks          -> 默认服务端网络栈 ["dual", "v4only"]（单 Profile 可覆写）
│   ├── common          -> 主 VPS 地址 host 与入站数组 inbounds[]（兼作客户端节点源）
│   └── profiles        -> 2 套自包含服务端拓扑：direct（单机）/ forward（四层透明转发对）
└── client
    ├── stacks          -> 默认客户端网络栈 ["dual", "v4only"]（单 Profile 可覆写）
    ├── common          -> 全部已启用客户端 Profile 共享（API 密钥、镜像、AdBlock、订阅、Headscale）
    └── profiles        -> 客户端场景：desktop / lan / router / tailscale（单 TUN 专属参数内聚于此）
```

---

## `server` 分区字段

### `server.stacks` 与 `server.common`

| 字段 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `stacks` | 否 | `["dual", "v4only"]` | 默认输出的服务端网络栈；各 Profile 可在自身内部用 `stacks` 单独覆写 |
| `common.host` | 渲染客户端时必填 | — | 主 VPS（单机或中转机）的 IPv4 / IPv6 或域名；单个入站可通过 `client.host` 覆写；仅执行 `--only server` 时可留空 |
| `common.inbounds` | 渲染客户端 / `direct` / `forward` / `forward-landing` 时至少 1 项启用 | — | 协议入站数组；声明顺序决定客户端 `Proxy` 与 `Auto` 的优先级 |

### 协议入站结构（`server.common.inbounds[]`）

#### 通用字段

| 字段 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `name` | 是 | — | 节点显示名与分享 URI `#tag`；启用项之间唯一，不可与 `Auto`/`Direct`/`Proxy`/`Tailscale`/`REJECT` 重名 |
| `type` | 是 | — | 协议适配器 ID：`vless-reality`、`anytls`、`hysteria2`、`vless-ws`（兼容别名 `vless-ws-tls`） |
| `enabled` | 否 | `true` | 设为 `false` 时完全跳过校验与输出 |
| `port` | 是 | — | `1-65535`；服务端校验按四层传输（TCP / UDP）分别查重 |
| `tag` | 否 | 自动生成 | 显式指定 `sing-box` 入站 tag（默认规则见 [docs/server.md](server.md)） |
| `client` | 否 | `{ auto: true }` | 仅客户端生效的可选覆写块：`client.host` 覆盖连接域名/IP（如 CDN 优选域名）；`client.auto: false` 表示仅保留在 `Proxy` 手动选、不入 `Auto` |

#### `vless-reality`

| 字段 | 归属 | 必填 | 说明 / 示例 |
| --- | --- | --- | --- |
| `uuid` | 双端 | 是 | 标准 UUID（`sing-box generate uuid`） |
| `reality.sni` | 双端 | 是 | Reality 伪装 SNI，如 `www.microsoft.com` |
| `reality.short_id` | 双端 | 是 | 2–16 位偶数长度十六进制（`openssl rand -hex 4`） |
| `reality.public_key` | 出站（客户端） | 需出站时 | 43 位 Base64URL 公钥（`sing-box generate reality-keypair`） |
| `reality.private_key` | 入站（服务端） | 需入站时 | 43 位 Base64URL 私钥 |
| `reality.handshake_host` | 入站（服务端） | 需入站时 | 回落握手目标域名，通常与 `reality.sni` 相同 |
| `reality.handshake_port` | 入站（服务端） | 否（默认 `443`） | 回落握手目标端口 |
| `flow` / `client_fingerprint` | 选填 | 否 | 默认 `xtls-rprx-vision`（Mihomo 自动关闭 `smux`）/ `chrome` |

#### `anytls`

| 字段 | 归属 | 必填 | 说明 / 示例 |
| --- | --- | --- | --- |
| `password` | 双端 | 是 | 认证密码（至少 16 位，无换行） |
| `tls.sni` | 双端 | 是 | 与证书匹配的域名，如 `any.example.com` |
| `tls.cert_path` / `tls.key_path` | 入站（服务端） | 需入站时 | VPS 证书与私钥的 Linux 绝对路径 |
| `tls.alpn` / `tls.skip_cert_verify` | 双端 / 出站 | 否 | 可选字符串数组（如 `["h2", "http/1.1"]`）/ 默认 `false` |
| `client_fingerprint` | 出站 | 否 | 默认 `chrome` |
| `idle_session_check_interval` / `idle_session_timeout` / `min_idle_session` | 出站 | 否 | 会话池保活参数（整数秒），默认 `30` / `30` / `0` |
| `padding_scheme` / `user_name` | 入站（服务端） | 否 | `sing-box` 自定义填充数组（省略用内置默认）/ 日志用户名 |

#### `hysteria2`

| 字段 | 归属 | 必填 | 说明 / 示例 |
| --- | --- | --- | --- |
| `password` | 双端 | 是 | 认证密码（至少 16 位，无换行） |
| `tls.sni` | 双端 | 是 | 与证书匹配的域名 |
| `tls.cert_path` / `tls.key_path` | 入站（服务端） | 需入站时 | VPS 证书与私钥的 Linux 绝对路径 |
| `tls.skip_cert_verify` | 出站 | 否（默认 `false`） | 是否跳过证书校验 |
| `up_mbps` / `down_mbps` | 双端 | 否 | 可选上下行带宽上限（正整数 Mbps） |

#### `vless-ws`

| 字段 | 归属 | 必填 | 说明 / 示例 |
| --- | --- | --- | --- |
| `uuid` | 双端 | 是 | 标准 UUID |
| `tls.sni` | 双端 | 是 | TLS SNI 与 WebSocket `Host` 头域名 |
| `tls.cert_path` / `tls.key_path` | 入站（服务端） | 需入站时 | VPS 证书与私钥绝对路径 |
| `ws.path` | 双端 | 是 | 以 `/` 开头的 WebSocket 路径（不含空格） |
| `ws.max_early_data` / `ws.early_data_header` | 双端 | 否 | 默认 `2048` / `Sec-WebSocket-Protocol` |
| `client_fingerprint` | 出站 | 否 | 默认 `chrome` |

### `server.profiles`（2 套自包含服务端拓扑）

各拓扑对应的产物文件名与 `sing-box` 运行时路由行为见 [docs/server.md](server.md)：

| Profile | 默认值 | 说明 |
| --- | --- | --- |
| `direct` | `{ enabled: true }` | 单机直出（默认开启）；支持可选 `stacks` 覆写，输出 `sing-box*.json` |
| `forward` | `{ enabled: false, landing_host, landing_stacks? }` | 四层端口透明转发对（零二次加密、无规则分流）；成对输出 `sing-box-forward*.json` + `sing-box-forward-landing*.json`（落地机复用 `server.common.inbounds`） |


#### `server.profiles.forward` 专属字段

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `stacks` | 继承 `server.stacks` | 可选，单独指定转发中继端的网络栈 |
| `landing_host` | `""` | 启用时必填：落地机 IP 或域名（写入 `override_address`） |
| `landing_stacks` | 继承 `server.stacks` | 可选，单独指定转发落地端（`sing-box-forward-landing*.json`）的网络栈 |

> 2 套拓扑完全自包含且产物互不覆盖，可按需单开或并行启用；单机默认仅开启 `direct`。服务端不再提供协议级二次代理/分流（`relay` 已移除）——如需「落地机经主线中转」，改在客户端 `client.common.landing` 用 `dialer-proxy` 实现（见下文）。

---

## `client` 分区字段

### `client.stacks` 与 `client.common`（作用于全部已启用客户端 Profile）

| 字段 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `stacks` | 否 | `["dual", "v4only"]` | 默认输出的客户端网络栈；单 Profile 可在自身内部用 `stacks` 单独覆写 |
| `common.api_secret` | 是 | — | Mihomo `external-controller` REST API 密钥（>= 16 位） |
| `common.ruleset_proxy` | 否 | `"https://gh-proxy.com/"` | GitHub 规则与 UI 镜像前缀（须以 `/` 结尾）；自动按镜像主机名注入直连与 DNS 绕过防冷启动死锁；留空 `""` 则全部直连 |
| `common.adblock` | 否 | `{ enabled: false, rule_url: "..." }` | 开启后在 `custom_direct` 与 `custom_proxy` 之后注入 `RULE-SET,adblock,REJECT` 及 `rule-provider`（两者均可作为白名单覆盖去广告误杀；自动识别 `.mrs` / `.yaml` / `.list`） |
| `common.subscribes` | 否 | `{ enabled: false, urls: [] }` | 开启后注入外部 `proxy-providers` 并挂载到 `Proxy` 组的 `use:` |
| `common.headscale` | 否 | `{ enabled: false, host: "", ips: [], magic_dns_domain: "" }` | 仅自建 Headscale 时开启：注入控制面域名/IP（支持单 IP 或 CIDR，`-v4only` 自动跳过 IPv6）直连与 FakeIP 绕过，并按 Profile 自动路由 `magic_dns_domain` |
| `common.landing` | 否 | `{ enabled: false, dialer_proxy: "Proxy", host: "", nodes: [] }` | 落地节点列表：开启后注入 `Landing` 组并**全量**改指代理规则（单通道，不分流）；落地节点经 `dialer_proxy` 拨号（见下节） |

#### `client.common` 落地机配置（`client.common.landing`）

当 `enabled: true` 时，客户端注入 `Landing` 选择组并将**全部**代理规则整体改指 `Landing`（单通道全量继承，不分流）：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 开启后注入 `Landing` 组并全量改指上述代理规则 |
| `dialer_proxy` | `"Proxy"` | 落地节点经由的策略组/节点名（默认 `"Proxy"` = 主线出口；落地节点的所有拨号先经主线，主线自身不解密/不承载落地入站） |
| `host` | `""` | 落地节点默认连接主机 IP/域名；单节点可用 `client.host` 覆写 |
| `nodes` | `[]` | 落地节点数组（`enabled` 时至少 1 项）：名称用位置简写（如 `US`），仅支持 TCP 协议（`vless-reality` / `anytls` / `vless-ws`），不支持 `hysteria2`（UDP 经 `dialer-proxy` 不稳定）；节点名不得与 `server.common.inbounds` 重名 |

> `Landing` 组候选为 `[落地节点1..n, <dialer_proxy>, Direct]`（如 `[US, Proxy, Direct]`）：选落地节点 → 全量经它落地；选 `Proxy` → 一键回退主线直出；选 `Direct` → 全直连。落地节点不进入 `Proxy` / `Auto` 组（避免 `US(dialer Proxy) -> Proxy -> US -> …` 环）。面板点击逻辑见 [docs/client.md](client.md)。

### `client.profiles`（场景开关与专属参数）

各 Profile 的运行时差异与产物文件名见 [docs/client.md](client.md)：

| Profile | 默认值 | 说明 |
| --- | --- | --- |
| `desktop` / `lan` / `router` | `{ enabled: true }` | 仅需 `enabled`（及可选 `stacks` 覆写），无额外配置字段 |
| `tailscale` | `{ enabled: true, ... }` | 开关 + 可选 `stacks` + 下表 6 个专属字段（仅作用于单 TUN Profile；`enabled: false` 时跳过生成与校验） |

#### `client.profiles.tailscale` 专属字段

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `hostname` | `"mihomo"` | 显示在 Tailscale / Headscale 控制台中的设备名 |
| `control_url` | `""` | 控制面地址；留空 `""` 使用官方 Tailscale，自建 Headscale 填 `https://<headscale.host>` |
| `auth_key` | `""` | 预认证密钥（如 `tskey-auth-...`）；留空 `""` 启动后按日志登录链接交互授权 |
| `dialer_proxy` | `""` | 控制面/DERP 经由的代理或策略组名（受限时可填 `"Proxy"`）；留空 `""` 直连 |
| `ephemeral` | `false` | 是否注册为离线自动清理的临时节点 |
| `accept_routes` | `true` | 是否接受其他 Tailnet 节点广播的子网路由 |

#### Tailscale / Headscale 三种填写组合

1. **不用 Tailscale**：`client.common.headscale.enabled = false`、`client.profiles.tailscale.enabled = false`。
2. **官方 Tailscale**：`headscale.enabled = false`；手机单 TUN 需开时设 `profiles.tailscale.enabled = true`、`control_url = ""`（直连受限时可设 `dialer_proxy = "Proxy"`）。
3. **自建 Headscale**：`headscale.enabled = true` 并填写 `host` / `ips` / `magic_dns_domain`；手机单 TUN 同步在 `profiles.tailscale` 中填写 `control_url = "https://<你的域名>"`。

---

## CLI 用法与兼容

```bash
python config.py --help                             # 打印命令行用法 + 字段速查与镜像结构说明
python config.py --list                             # 查看已注册协议与全部渲染目标
python config.py --preview                          # 预览输出清单（不写入）
python config.py                                    # 按 config.json 开关编译全部产物至 dist/
python config.py --only client                      # 仅编译客户端
python config.py --only server                      # 仅编译服务端
python config.py -t router -t router-v4only         # 按客户端 Profile ID 精准渲染
python config.py -t forward -t forward-landing      # 精准渲染四层透明转发双端（可覆盖 enabled: false）
python config.py --example                          # 基于 config.example.json 重新生成 dist-example/（保留占位符）
python config.py -c /path/to/config.jsonc           # 指定配置文件（支持 JSONC 注释）
```

> 也支持直接包调用：`python scripts/node_gen ...` 或 `PYTHONPATH=scripts python -m node_gen ...`。
> 若本地仍使用原始 5 分区（`reality`/`hysteria2`/`ws`/`client`/`tailscale`）旧配置，加载器会自动在内存中兼容转换并输出迁移提示。

---

## 编译包结构（`scripts/node_gen/`）

纯 Python 3.10+ 标准库实现，无第三方运行时依赖：

| 文件 | 职责 |
| --- | --- |
| `scripts/node_gen/__main__.py` | 包直启入口（`python scripts/node_gen` / `python -m node_gen`） |
| `scripts/node_gen/cli.py` | 参数解析、目标与 Profile/Stack 筛选、`dist/client/uri` 索引生成与原子写出 |
| `scripts/node_gen/protocols.py` | 协议适配器注册表，统一封装 `validate`、`to_singbox_inbound`、`to_singbox_outbound`、`to_mihomo_proxy` 与 `to_share_uri` |
| `scripts/node_gen/schema.py` | JSON / JSONC 加载、原始 5 分区兼容转换、按作用域校验与四层端口查重 |
| `scripts/node_gen/yaml_emit.py` | 纯标准库受控 YAML 序列化器 |
| `scripts/node_gen/render_client.py` | Mihomo 基座插槽渲染、Profile 矩阵装配、叠加层注入及 `mihomo-clash-nodes.yaml` / `v2ray-nodes.txt` 生成 |
| `scripts/node_gen/render_server.py` | `sing-box` 基座装配与 `direct` / `forward` 双端 × `dual` / `v4only` 渲染 |

### 扩展新协议

在 `scripts/node_gen/protocols.py` 中新增 `ProtocolAdapter` 子类并注册到 `PROTOCOL_REGISTRY`（实现 5 个方法，无需改动 `client/` 或 `server/` 模板），再同步更新 `config.schema.json`、`config.example.json`、`docs/config.md` 与 `docs/server.md`。
