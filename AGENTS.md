# 维护钩子

| 触发 | 同步动作 |
| --- | --- |
| 根目录配置入口（`config.py`、`config.example.json`、`config.schema.json`）或 `scripts/node_gen/` 变更 | 更新 `docs/config.md`、`config.example.json`、`config.schema.json`，并运行 `python config.py --example` 刷新 `dist-example/` |
| 客户端模板（`client/`）新增、删除或核心行为变更 | 更新 `docs/client.md` 并运行 `python config.py --example` 刷新 `dist-example/`；如涉及插槽、Profile 或配置字段，同步更新 `scripts/node_gen/`、`config.example.json`、`config.schema.json` 与 `docs/config.md` |
| 服务端模板（`server/`）新增、删除或入站协议/路由变更 | 更新 `docs/server.md` 并运行 `python config.py --example` 刷新 `dist-example/`；如涉及协议适配或配置字段，同步更新 `scripts/node_gen/`、`config.example.json`、`config.schema.json` 与 `docs/config.md` |
| 自定义规则集（`rules/`）新增、删除或用途变更 | 更新 `docs/rules.md` |
| 辅助脚本（`scripts/vps_bench/`、`scripts/reality_sni/` 等）变更 | 更新 `docs/scripts.md` |
| 第三方核心、规则源或参考配置变更 | 更新 `README.md` 的 Credits 节 |
| 根目录入口文件/目录或受控资产位置变更 | 更新本文件对应路径 |

## 备注

- `docs/` 按职责拆分为五篇（`docs/config.md`、`docs/client.md`、`docs/server.md`、`docs/rules.md`、`docs/scripts.md`），不迁移为 `architecture`/`design`/`development`/`reference` 四件套。
- 不维护双语 `README.zh-CN.md`，保留单语 `README.md`。
- 不设 `tests/`、`.github/`、`CHANGELOG.md`、`CONTRIBUTING.md`、`LICENSE` 与 `THIRD_PARTY_NOTICES`。
