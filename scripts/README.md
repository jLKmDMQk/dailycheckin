# 独立签到脚本（青龙面板）

本分支用于存放从 `dailycheckin` 拆出的独立单文件签到脚本，零项目内依赖，可直接放入青龙面板运行，并自动调用青龙内置 `notify.py` 推送结果。

## 脚本列表

| 脚本 | 站点 | 默认定时 | 环境变量 | 依赖 |
| --- | --- | --- | --- | --- |
| [`ql_v2ex.py`](./ql_v2ex.py) | V2EX 每日签到 | `15 8 * * *` | `V2EX_COOKIE`（必填）、`V2EX_PROXY`（可选）、`V2EX_NOTIFY_TITLE`（可选） | `requests` |

## 青龙面板订阅方式

### 方式一：订阅整目录（推荐，后续新增脚本自动同步）

```bash
ql repo https://github.com/jLKmDMQk/dailycheckin.git "scripts/ql_" "" "" "standalone-scripts"
```

### 方式二：拉取单个脚本

```bash
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_v2ex.py
```

## 环境变量说明

### `ql_v2ex.py`

- **`V2EX_COOKIE`**（必填）：
  - 单账号：从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（需包含 `HttpOnly` 的 `A2`）；
  - 多账号：在青龙面板添加多条同名 `V2EX_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "A2=...; PB3_SESSION=...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`V2EX_PROXY`**（可选）：全局默认代理，例如 `http://127.0.0.1:7890` 或 `http://user:pass@127.0.0.1:7890`（JSON 中单账号 `proxy` 优先）。
- **`V2EX_NOTIFY_TITLE`**（可选）：通知标题，默认为 `V2EX 每日签到`。
