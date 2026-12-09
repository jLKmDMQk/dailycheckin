# 独立签到脚本（青龙面板）

本分支用于存放从 `dailycheckin` 拆出的独立单文件签到脚本，零项目内依赖，可直接放入青龙面板运行，并自动调用青龙内置 `notify.py` 推送结果。

## 脚本列表

| 脚本 | 站点 | 默认定时 | 环境变量 | 依赖 |
| --- | --- | --- | --- | --- |
| [`ql_v2ex.py`](./ql_v2ex.py) | V2EX 每日签到 | `15 8 * * *` | `V2EX_COOKIE`（必填）、`V2EX_PROXY` / `V2EX_RETRY` / `V2EX_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_iqiyi.py`](./ql_iqiyi.py) | 爱奇艺每日签到 | `20 8 * * *` | `IQIYI_COOKIE`（必填）、`IQIYI_PROXY` / `IQIYI_TASKS` / `IQIYI_RETRY` / `IQIYI_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_smzdm.py`](./ql_smzdm.py) | 什么值得买每日签到 | `10 8 * * *` | `SMZDM_COOKIE`（必填）、`SMZDM_PROXY` / `SMZDM_SK` / `SMZDM_TASKS` / `SMZDM_RETRY` / `SMZDM_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_enshan.py`](./ql_enshan.py) | 恩山无线论坛每日签到 | `25 8 * * *` | `ENSHAN_COOKIE`（必填）、`ENSHAN_PROXY` / `ENSHAN_RETRY` / `ENSHAN_NOTIFY_TITLE`（可选） | `requests` |

## 青龙面板订阅方式

### 方式一：订阅整目录（推荐，后续新增脚本自动同步）

```bash
ql repo https://github.com/jLKmDMQk/dailycheckin.git "scripts/ql_" "" "" "standalone-scripts"
```

### 方式二：拉取单个脚本

```bash
# V2EX
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_v2ex.py

# 爱奇艺
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_iqiyi.py

# 什么值得买
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_smzdm.py

# 恩山无线论坛
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_enshan.py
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
- **`V2EX_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`V2EX_NOTIFY_TITLE`**（可选）：通知标题，默认为 `V2EX 每日签到`。

### `ql_iqiyi.py`

- **`IQIYI_COOKIE`**（必填，同时兼容 `IQIYI_COOKIES`）：
  - 单账号：从浏览器访问 [www.iqiyi.com](https://www.iqiyi.com/) 后，在开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（需包含 `P00001`，建议包含 `P00002`、`P00003`、`__dfp`、`QC005`）；
  - 多账号：添加多条同名 `IQIYI_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "P00001=...; P00002=...; P00003=...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`IQIYI_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`IQIYI_TASKS`**（可选）：按需开启任务（逗号分隔），默认启用实测有效任务 `lottery,shake,platinum,v7`：
  - `lottery`：常规会员抽奖（已升级 `app_v=16.5.0` 修复低版本拒签）
  - `shake`：每天摇一摇
  - `platinum`：白金抽奖（自动领次数 + 抽奖）
  - `v7`：V7 免费升级星钻（低于 V7 自动跳过）
  - 可选追加：`sign`（自然月签到）、`score`（网页积分签到）——爱奇艺现网目前常返回系统异常 / 未激活，默认关闭
- **`IQIYI_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`IQIYI_NOTIFY_TITLE`**（可选）：通知标题，默认为 `爱奇艺每日签到`。

### `ql_smzdm.py`

- **`SMZDM_COOKIE`**（必填，同时兼容 `SMZDM_COOKIES`）：
  - 单账号：从浏览器（[www.smzdm.com](https://www.smzdm.com/)）或什么值得买 APP 抓包复制完整 `cookie` 字符串（需包含 `sess`，APP 抓包风控更低）；
  - 多账号：添加多条同名 `SMZDM_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "sess=...; ...", "proxy": "http://127.0.0.1:7890", "sk": ""}]
    ```
- **`SMZDM_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`SMZDM_SK`**（可选）：自定义签到 `sk` 参数（不填使用内置默认值）。
- **`SMZDM_TASKS`**（可选）：按需开启任务（逗号分隔），默认全部启用 `checkin,extra,vip,lottery`：
  - `checkin`：APP 签名每日签到 + `all_reward` 奖励查询
  - `extra`：检查并领取连签额外奖励（`extra_reward`）
  - `vip`：查询昵称、值会员等级、当前经验与到期时间
  - `lottery`：动态抓取免费转盘活动 ID 并抽奖
- **`SMZDM_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`SMZDM_NOTIFY_TITLE`**（可选）：通知标题，默认为 `什么值得买每日签到`。

### `ql_enshan.py`

- **`ENSHAN_COOKIE`**（必填，同时兼容 `ENSHAN_COOKIES`）：
  - 单账号：登录 [恩山无线论坛](https://www.right.com.cn/forum/) 后，从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串；
  - 多账号：添加多条同名 `ENSHAN_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "TWcq_2132_auth=...; ...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`ENSHAN_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`ENSHAN_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`ENSHAN_NOTIFY_TITLE`**（可选）：通知标题，默认为 `恩山无线论坛每日签到`。

## 通知推送说明

所有独立脚本会自动按以下顺序查找并发送通知（自动关闭青龙 `notify.py` 末尾的一言 `HITOKOTO`）：
1. 青龙内置 `notify.py` / `sendNotify.py`（自动搜索脚本上级目录、`/ql/data/scripts`、`/ql/scripts` 或 `QINGLONG_NOTIFY_DIR`）；
2. 若未找到青龙通知模块但配置了 `TG_BOT_TOKEN` 和 `TG_USER_ID`（可选 `TG_API_HOST`、`TG_PROXY`），自动直连 Telegram Bot 推送。
