# 独立签到脚本（青龙面板）

本分支用于存放从 `dailycheckin` 拆出的独立单文件签到脚本，零项目内依赖，可直接放入青龙面板运行，并自动调用青龙内置 `notify.py` 推送结果。

## 脚本列表

| 脚本 | 站点 | 默认定时 | 环境变量 | 依赖 |
| --- | --- | --- | --- | --- |
| [`ql_v2ex.py`](./ql_v2ex.py) | V2EX 每日签到 | `0 5 8 * * *` | `V2EX_COOKIE`（必填）、`V2EX_PROXY` / `V2EX_RETRY` / `V2EX_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_iqiyi.py`](./ql_iqiyi.py) | 爱奇艺每日签到 | `0 5 0 * * *` | `IQIYI_COOKIE`（必填）、`IQIYI_PROXY` / `IQIYI_TASKS` / `IQIYI_RETRY` / `IQIYI_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_smzdm.py`](./ql_smzdm.py) | 什么值得买每日签到与全套任务 | `0 5 0 * * *` | `SMZDM_COOKIE`（必填）、`SMZDM_PROXY` / `SMZDM_SK` / `SMZDM_TASKS` / `SMZDM_DAILY_FOLLOW` / `SMZDM_CROWD_SILVER_5` / `SMZDM_CROWD_KEYWORD` / `SMZDM_COMMENT` / `SMZDM_STATE_FILE` / `SMZDM_RETRY` / `SMZDM_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_enshan.py`](./ql_enshan.py) | 恩山无线论坛每日登录领积分（Discuz `daylogin`） | `0 5 0 * * *` | `ENSHAN_COOKIE`（必填）、`ENSHAN_PROXY` / `ENSHAN_RETRY` / `ENSHAN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_tuhu.py`](./ql_tuhu.py) | 途虎养车每日签到 | `0 5 0 * * *` | `TUHU_TOKEN`（必填）、`TUHU_CHANNEL` / `TUHU_PROXY` / `TUHU_RETRY` / `TUHU_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_nga.py`](./ql_nga.py) | NGA 每日签到 | `0 5 0 * * *` | `NGA_COOKIE`（必填）、`NGA_TASKS` / `NGA_UA` / `NGA_PROXY` / `NGA_RETRY` / `NGA_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_bilibili.py`](./ql_bilibili.py) | 哔哩哔哩每日签到 | `0 5 0 * * *` | `BILI_COOKIE`（必填，兼容 `BILIBILI_COOKIE`）、`BILI_UA` / `BILI_TASKS` / `BILI_COIN_NUM` / `BILI_COIN_KEEP` / `BILI_UP_IDS` / `BILI_SILVER2COIN` / `BILI_PROXY` / `BILI_RETRY` / `BILI_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_wps.py`](./ql_wps.py) | WPS 每日签到 | `0 5 0 * * *` | `WPS_COOKIE`（必填，兼容 `WPS_TASK_CK`）、`WPS_TASKS` / `WPS_PROXY` / `WPS_RETRY` / `WPS_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_longfor.py`](./ql_longfor.py) | 龙湖小程序每日签到（C2 通道 + Token 自动续期） | `0 5 0 * * *` | `LONGFOR_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`LONGFOR_AUTO_REFRESH` / `LONGFOR_STATE_FILE` / `LONGFOR_MINI_SIGN_ACTIVITY_NO` / `LONGFOR_PROXY` / `LONGFOR_RETRY` / `LONGFOR_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_macked.py`](./ql_macked.py) | MacKed 每日签到 | `0 5 0 * * *` | `MACKED_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`MACKED_UA` / `MACKED_PROXY` / `MACKED_RETRY` / `MACKED_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_nodeseek.py`](./ql_nodeseek.py) | NodeSeek 每日签到与收益统计 | `0 5 0 * * *` | `NS_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`NS_RANDOM` / `NS_STATS_DAYS` / `NS_PROXY` / `NS_RETRY` / `NS_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_deepflood.py`](./ql_deepflood.py) | DeepFlood 每日签到与收益统计 | `0 5 0 * * *` | `DF_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`DF_RANDOM` / `DF_STATS_DAYS` / `DF_PROXY` / `DF_RETRY` / `DF_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_naixi.py`](./ql_naixi.py) | 奶昔论坛每日签到 | `0 5 0 * * *` | `NAIXI_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`NAIXI_UA` / `NAIXI_IMPERSONATE` / `NAIXI_PROXY` / `NAIXI_RETRY` / `NAIXI_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_aliyunpan.py`](./ql_aliyunpan.py) | 阿里云盘每日签到 | `0 5 0 * * *` | `ALIYUN_REFRESH_TOKEN`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)，支持自动续期持久化）、`ALIYUN_STATE_FILE` / `ALIYUN_PROXY` / `ALIYUN_RETRY` / `ALIYUN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_mishop.py`](./ql_mishop.py) | 小米商城每日签到 | `0 5 0 * * *` | `MISHOP_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`MISHOP_ACT_ID` / `MISHOP_TASK_ID` / `MISHOP_UA` / `MISHOP_PROXY` / `MISHOP_RETRY` / `MISHOP_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_youpin.py`](./ql_youpin.py) | 小米有品每日签到 | `0 5 0 * * *` | `YOUPIN_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`YOUPIN_ACT_ID` / `YOUPIN_UA` / `YOUPIN_PROXY` / `YOUPIN_RETRY` / `YOUPIN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_qqmusic.py`](./ql_qqmusic.py) | QQ 音乐每日签到 | `0 5 0 * * *` | `QQMUSIC_COOKIE`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)，支持自动续期持久化）、`QQMUSIC_TASKS` / `QQMUSIC_STATE_FILE` / `QQMUSIC_PROXY` / `QQMUSIC_RETRY` / `QQMUSIC_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_geely_galaxy.py`](./ql_geely_galaxy.py) | 吉利银河每日签到 | `0 5 0 * * *` | `GEELY_GALAXY_TOKEN`（必填，兼容 `jlyh`，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)，支持 `refreshToken` 自动续期持久化）、`GEELY_GALAXY_AUTO_LIKE` / `GEELY_GALAXY_STATE_FILE` / `GEELY_GALAXY_PROXY` / `GEELY_GALAXY_RETRY` / `GEELY_GALAXY_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_geely_car_monitor.py`](./ql_geely_car_monitor.py) | 吉利 GRIC 车况持续上报（永久常驻自适应频控） | `@boot`（配合 Watchdog 守护） | `GEELY_GRIC_AUTH`（必填，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)，支持 `refreshToken` 自动续期与青龙热重载）、`GEELY_REPORT_URL`（上报地址）、`GEELY_WAKE_PORT` / `GEELY_WAKE_TOKEN` / `GEELY_POLL_DRIVING` / `GEELY_POLL_CHARGING` / `GEELY_POLL_IDLE_STEPS`（可选） | `requests` |
| [`ql_watchdog.py`](./ql_watchdog.py) | 青龙 `@boot` 常驻任务守护与崩溃自愈 | `0 */10 * * * *` | `WATCHDOG_QL_CLIENT_ID` / `WATCHDOG_QL_CLIENT_SECRET`（必填，青龙应用勾选「定时任务」权限）、`WATCHDOG_QL_URL` / `WATCHDOG_TARGETS` / `WATCHDOG_AUTO_RESTART` / `WATCHDOG_MAX_RESTARTS`（可选） | `requests` |
| [`ql_noip.py`](./ql_noip.py) | No-IP 免费域名自动续期（纯 HTTP + 内置 TOTP + 按域名会话持久化） | `0 15 9 */3 * *` | `NOIP_ACCOUNTS`（必填，JSON 数组/对象，或单账号 `NOIP_USERNAME`+`NOIP_PASSWORD`+`NOIP_TOTP_SECRET`）、`NOIP_NOTIFY_ONLY_ACTION` / `NOIP_STATE_FILE` / `NOIP_UA` / `NOIP_IMPERSONATE` / `NOIP_PROXY` / `NOIP_RETRY` / `NOIP_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_meowvps.py`](./ql_meowvps.py) | MeowVPS 每日签到（支持账号密码自动登录或 Cookie） | `0 5 0 * * *` | `MEOWVPS_COOKIE`（支持 `meow_session` Cookie、JSON 账号密码或单账号 `MEOWVPS_USERNAME`+`MEOWVPS_PASSWORD`，配套 [Surge 模块](./surge/surge_ql_cookie.sgmodule)）、`MEOWVPS_STATE_FILE` / `MEOWVPS_UA` / `MEOWVPS_IMPERSONATE` / `MEOWVPS_PROXY` / `MEOWVPS_RETRY` / `MEOWVPS_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |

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

# 途虎养车
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_tuhu.py

# NGA
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_nga.py

# 哔哩哔哩
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_bilibili.py

# WPS
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_wps.py

# 龙湖小程序
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_longfor.py

# MacKed
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_macked.py

# NodeSeek
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_nodeseek.py

# DeepFlood
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_deepflood.py

# 奶昔论坛
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_naixi.py

# 阿里云盘
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_aliyunpan.py

# 小米商城
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_mishop.py

# 小米有品
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_youpin.py

# QQ 音乐
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_qqmusic.py

# 吉利银河
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_geely_galaxy.py

# 吉利车况持续上报
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_geely_car_monitor.py

# 青龙 @boot 常驻任务守护
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_watchdog.py

# No-IP 免费域名自动续期
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_noip.py

# MeowVPS 每日签到
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_meowvps.py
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
  - 单账号：从浏览器访问 [www.iqiyi.com](https://www.iqiyi.com/) 后，在开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（需包含 `P00001`，建议包含 `P00002`、`P00003`、`__dfp`、`QC005`；缺少 `P00002`/`P00003` 时会自动通过 Passport 接口补全）；
  - 多账号：添加多条同名 `IQIYI_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "P00001=...; P00002=...; P00003=...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`IQIYI_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`IQIYI_TASKS`**（可选）：按需开启任务（逗号分隔），默认启用全部有效任务 `lottery,shake,platinum`：
  - `lottery`：常规会员抽奖（识别 `Q00702` 今日次数用完，缺少 `P00003` 时自动通过 Passport 接口补全）
  - `shake`：每天摇一摇（已更新现网有效活动码，先查剩余免费次数，严格仅执行免费单抽 `lotteryType=0`，不扣积分）
  - `platinum`：白金抽奖（自动领次数 + 查询实际剩余次数后抽奖）
  - 注：已官方下线的 `sign`（自然月签到）、`score`（网页积分签到）、`v7`（V7 升级星钻）已移除，旧配置若仍包含这些任务名会自动忽略不报错。
- **`IQIYI_SHAKE_ACT_CODE`** / **`IQIYI_SHAKE_TIMES_ACT_CODE`** / **`IQIYI_PLATINUM_ACT_CODE`**（可选）：活动换期时覆盖默认的摇一摇或白金抽奖 `actCode`。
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
- **`SMZDM_SK`**（可选）：自定义签到 `sk` 参数（多账号可用换行或 `&` 分隔并与 `SMZDM_COOKIE` 顺序一致）。不填时自动按账号 `smzdm_id` 确定性派生固定设备串，通过内置纯 Python DES-ECB 算法生成专属 `sk`，并将 Cookie 的 `device_rid` 对齐为 `md5(device_id)`（零额外依赖）。
- **`SMZDM_TASKS`**（可选）：按需开启任务（逗号分隔），默认全部启用 `checkin,extra,vip,lottery,daily,testing,crowd`：
  - `checkin`：先渲染签到卡片再执行 APP 签名每日签到 + `all_reward` 奖励查询
  - `extra`：检查并领取连签额外奖励（`extra_reward`）
  - `vip`：查询昵称、值会员等级、当前经验（自动对比并显示变化量）与到期时间
  - `lottery`：APP 原生任务抽奖（`POST /task/lottery`，无活动或无次数自动提示）
  - `daily`：每日任务（浏览文章、点赞/点值、收藏、关注用户/栏目/品牌/兴趣、分享、幸运屋任务、站外浏览/打开第三方 App/推送/签到小组件事件上报、可选评论，以及限时累计阶段奖励）；**点赞/点值、收藏、关注、评论均在完成后自动取消或删除恢复**；遇到验证码 `110202` 提示到 APP 手动领取（不绕过验证码，连续触发 2 次后自动停止）
  - `testing`：全民众测任务（浏览、点赞/点值、收藏、分享，点赞与收藏完成后自动取消）+ 能量值与过期时间查询（遇 WAF/风控自动跳过）
  - `crowd`：幸运屋免费抽奖（独立模块严格仅参与 `0` 碎银免费项，绝不扣碎银）
- **`SMZDM_DAILY_FOLLOW`**（可选）：是否在 `daily` 中执行关注任务，默认 `true`。
- **`SMZDM_CROWD_SILVER_5`**（可选）：当 `daily` 遇到 `guide.crowd` 幸运屋任务且无 `0` 碎银免费档时，是否允许参与不超过 `5` 碎银的幸运屋以完成任务，默认 `true`（设为 `false` 仅允许免费档）。
- **`SMZDM_CROWD_KEYWORD`**（可选）：`guide.crowd` 参与 `≤ 5` 碎银幸运屋时优先匹配的标题关键词。
- **`SMZDM_COMMENT`**（可选）：开启评论任务（`interactive.comment`）所需的自定义文案，单条需大于 10 字，多条可用换行或 `|` 分隔；脚本发评停留后会自动删除评论（未配置时跳过评论任务，避免统一硬编码文案触发灌水风控）。
- **`SMZDM_STATE_FILE`**（可选）：用于展示每日经验/碎银/金币增量的本地快照路径（仅记录账号哈希指纹与数值，不保存 Cookie 或凭据，权限 `0600`），默认同目录 `.ql_smzdm_state.json`；设为 `off` / `none` 可关闭。
- **`SMZDM_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`SMZDM_NOTIFY_TITLE`**（可选）：通知标题，默认为 `什么值得买每日签到`。

### `ql_enshan.py`

- **`ENSHAN_COOKIE`**（必填，同时兼容 `ENSHAN_COOKIES`）：
  - 单账号：登录 [恩山无线论坛](https://www.right.com.cn/forum/) 后，从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（需含 `*_auth` 与 `*_saltkey`，脚本自动剔除旧 `*_sid` 以全新 Discuz 会话触发每日登录积分奖励，并核验 `creditrulelog` 系统奖励明细与余额）；
  - 多账号：添加多条同名 `ENSHAN_COOKIE`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "TWcq_2132_auth=...; ...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`ENSHAN_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`ENSHAN_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`（指数退避 `2s / 4s / 8s`，重试前自动重建连接池）。
- **`ENSHAN_NOTIFY_TITLE`**（可选）：通知标题，默认为 `恩山无线论坛每日登录`。

### `ql_tuhu.py`

- **`TUHU_TOKEN`**（必填，同时兼容 `TUHU_COOKIE`、`TUHU_TOKENS`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule)（或 [tuhu.js](./surge/tuhu.js)）抓包并**自动写入青龙**；
  - 单账号：从途虎养车 APP 或微信小程序**任选一端**抓包复制请求头 `Authorization`（带或不带 `Bearer ` 前缀均可，App 与小程序凭证通用，无需配置 `channel`）；
  - 多账号：添加多条同名 `TUHU_TOKEN`（自动用 `&` 拼接）、换行分隔，或填写 JSON 数组：
    ```json
    [{"token": "Bearer eyJ...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`TUHU_CHANNEL`**（可选）：默认自动执行 `app,WXAPP`（App + 微信小程序双签），一般无需配置；仅在只想跑单渠道时才需设为 `app` 或 `WXAPP`。
- **`TUHU_PROXY`**（可选）：全局默认代理（JSON 中单账号 `proxy` 优先）。
- **`TUHU_RETRY`**（可选）：网络中断 / 超时 / `429` / `5xx` 时的自动重试次数，默认 `3`。
- **`TUHU_NOTIFY_TITLE`**（可选）：通知标题，默认为 `途虎养车每日签到`。

### `ql_nga.py`

- **`NGA_COOKIE`**（必填，同时兼容 `NGA_CREDENTIALS`、`NGA_COOKIES`）：
  - 格式 A（完整 Cookie）：浏览器或 APP 抓包复制含 `ngaPassportUid` 和 `ngaPassportCid` 的完整 Cookie 字符串；
  - 格式 B（精简凭证）：`UID,AccessToken` 或 `UID#AccessToken`（即 `ngaPassportUid` 与 `ngaPassportCid`）；
  - 多账号：换行或 `&` 分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "ngaPassportUid=12345; ngaPassportCid=xxx", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`NGA_TASKS`**（可选）：按需开启任务（逗号分隔），默认 `checkin,mission,share`：
  - `checkin`：每日刮墙签到
  - `mission`：动态获取默认任务 + 每日银币 (`mid=2`) / N币 (`mid=30`) / 连签 (`mid=131`) 计数与领奖
  - `share`：每日 5 次分享任务与领奖 (`mid=149`)
  - `video`：看视频免广告 + 看视频得 N 币（需等待约 4~5 分钟，默认关闭，可按需追加开启）
- **`NGA_UA`**（可选）：自定义 `User-Agent`，默认 `Nga_Official/90409`。
- **`NGA_PROXY`** / **`NGA_RETRY`** / **`NGA_NOTIFY_TITLE`**（可选）：代理、重试次数（默认 `3`）、通知标题（默认 `NGA每日签到`）。

### `ql_bilibili.py`

- **`BILI_COOKIE`**（必填，同时兼容 `BILIBILI_COOKIE`、`BILI_COOKIES`）：
  - 单账号：优先从桌面浏览器登录 [www.bilibili.com](https://www.bilibili.com/) 并打开任意视频页后，从开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（必须包含 `SESSDATA` 与 `bili_jct`，强烈建议固定保留 `_uuid`、`buvid3`、`buvid4`、`b_nut`、`bili_ticket`、`b_lsid`）；
  - 脚本会自动通过官方接口补全缺失的 `buvid4`（`/x/frontend/finger/spi`）、`b_nut`（首页 `Set-Cookie`）、`bili_ticket`（`GenWebTicket`，剩余有效期 `< 1800s` 自动续期）与 `b_lsid`，且绝不覆盖已固定的设备标识；
  - 多账号：添加多条同名 `BILI_COOKIE`、换行分隔，或填写 JSON 数组（兼容 `dailycheckin` 字段，支持单账号 `ua`）：
    ```json
    [{"cookie": "SESSDATA=...; bili_jct=...", "ua": "Mozilla/5.0 ...", "coin_num": 5, "silver2coin": false, "proxy": "http://127.0.0.1:7890"}]
    ```
- **`BILI_UA`**（可选）：自定义 `User-Agent`（JSON 单账号 `ua` 字段优先，建议与抓包浏览器保持一致；配合 Surge 模块抓包会自动同步匹配 `BILI_UA`，且仅在 Chromium/Chrome UA 下附带匹配的 `Sec-Ch-Ua*` 请求头）。
- **`BILI_ACCESS_KEY`**（可选，同时兼容 `BILIBILI_ACCESS_KEY`）：B 站 App 登录态 `access_key`（支持纯字符串或 Surge 抓包生成的 JSON 对象；多账号可在 `BILI_COOKIE` JSON 中按账号填 `access_key` 或多行对应）。配置后 `share` 任务自动改走官方 App 分享接口（`app.bilibili.com/x/v2/view/share/complete`）并在完成后核验每日经验状态，可避开 Web 端 `share/add` `-403` 风控。
- **`BILI_TASKS`**（可选）：按需开启任务（逗号分隔），默认 `watch,share,coin,manga,vip`（可追加 `silver2coin`）：
  - `watch`：观看热门视频心跳（+5 经验）
  - `share`：分享视频（+5 经验；配置 `BILI_ACCESS_KEY` 时优先走官方 App 分享接口，否则走 Web 端并在执行前访问视频详情页且随机延迟 `2.0~4.5s`，遇 `-403` 风控直接跳过且不重试）
  - `coin`：每日投币（配合 `BILI_COIN_NUM`，默认 `0` 避免误扣硬币）
  - `manga`：哔哩哔哩漫画签到
  - `vip`：大会员每日 +10 经验、月度权益自动领取（B币券/会员购券/漫画福利）与大积分签到（非大会员自动跳过）
  - `silver2coin`：银瓜子兑换硬币（默认关闭，也可设 `BILI_SILVER2COIN=true` 开启）
- **`BILI_COIN_NUM`**（可选）：每日目标投币数（`0~5`），默认 `0`；设为 `5` 可每日拿满 50 经验。
- **`BILI_COIN_KEEP`**（可选）：保底保留硬币数，默认 `0`（低于该值停止投币）。
- **`BILI_SAVE_COINS_LV6`**（可选）：Lv6 满级自动停止投币，默认 `true`。
- **`BILI_SELECT_LIKE`**（可选）：投币时同时点赞，默认 `false`。
- **`BILI_UP_IDS`**（可选）：优先投币的 UP 主 UID（逗号分隔，自动 WBI 签名获取投稿）。
- **`BILI_PROXY`** / **`BILI_RETRY`** / **`BILI_NOTIFY_TITLE`**（可选）：代理、重试次数（默认 `3`）、通知标题（默认 `哔哩哔哩每日签到`）。
- **避免分享 `-403` 建议**：Web 端若持续触发 `-403`，推荐开启 Surge 模块后打开 B 站 App 抓一次 `BILI_ACCESS_KEY` 改走 App 分享通道；若仅使用 Web 端，则建议固定桌面浏览器完整 Cookie 与匹配 `BILI_UA`、错开整点定时并尽量使用稳定家宽 IP。

### `ql_wps.py`

- **`WPS_COOKIE`**（必填，同时兼容 `WPS_TASK_CK`、`WPS_COOKIES`）：
  - 单账号：登录 WPS 会员中心（[vip.wps.cn](https://vip.wps.cn/)）后，从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（必须包含 `wps_sid`，建议包含 `uid`、`act_csrf_token` 或 `csrf`）；
  - 多账号：换行或 `&` 分隔（支持 `备注#Cookie`），或填写 JSON 数组：
    ```json
    [{"cookie": "wps_sid=...; uid=...; act_csrf_token=...", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`WPS_TASKS`**（可选）：按需开启模块（逗号分隔），默认全部开启 `applet,benefits,task_center`：
  - `applet`：WPS 超级会员小程序每日打卡（本地 HMAC-SHA256 签名，无需验证码）
  - `benefits`：天天领福利（通过 `tiance.wps.cn` 动态发现最新入口，执行打卡领会员、免费试用与天天抽奖）
  - `task_center`：WPS 任务中心（本地 AES+RSA 签名签到，不依赖第三方代签服务 + 动态浏览/日常任务 + 积分抽奖与查询）
- **`WPS_PROXY`** / **`WPS_RETRY`** / **`WPS_NOTIFY_TITLE`**（可选）：代理、重试次数（默认 `3`）、通知标题（默认 `WPS每日签到`）。

### `ql_longfor.py`

- **`LONGFOR_COOKIE`**（必填，同时兼容 `LONGFOR_AUTH`、`LHTJ_COOKIE`）：
  - 配合 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule)（内置 [longfor.js](./surge/longfor.js)），打开**微信小程序「龙湖天街」→「会员 / 日日签」**（进入日历页或点一次签到均可抓包并自动写入青龙）：
    ```json
    [{"usertoken": "...", "channel": "C2", "bu_code": "C20400", "dxrisk_token": "..."}]
    ```
  - 向下兼容旧版双通道 JSON（自动提取其中的 `mini` 字段）以及纯 token 字符串；
  - 脚本每次运行会先通过官方 `token2key` → `key2token` 自动续期登录 Token 并以 `0600` 权限持久化到本地 `.ql_longfor_state.json`，再查日历状态（`/signature/page-info`）避免重复签到并在签后复核。
- **`LONGFOR_AUTO_REFRESH`**（可选）：默认 `true`，设为 `false` 关闭登录 Token 自动续期。
- **`LONGFOR_STATE_FILE`**（可选）：续期 Token 状态文件路径，默认脚本同目录 `.ql_longfor_state.json`。
- **`LONGFOR_MINI_SIGN_ACTIVITY_NO`** / **`LONGFOR_SIGN_ACTIVITY_NO`**（可选）：活动换期时覆盖默认活动号。
- **`LONGFOR_PROXY`** / **`LONGFOR_RETRY`** / **`LONGFOR_NOTIFY_TITLE`**（可选）：代理、网络重试次数（默认 `3`，遇到 `8040012/8040013/8040016/862101/801810/801811/801812` 风控码绝不重试）、通知标题（默认 `龙湖小程序每日签到`）。

### `ql_macked.py`

- **`MACKED_COOKIE`**（必填，同时兼容 `MACKED_COOKIES`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时打包完整 Cookie 与匹配 `User-Agent`，便于复用 `cf_clearance`）；
  - 单账号：登录 [macked.app](https://macked.app/) 后，从浏览器 Network 请求头复制完整 `Cookie`（必须包含 `wordpress_logged_in_*`）；
  - 多账号：添加多条同名 `MACKED_COOKIE`（自动 `&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "ua": "...", "proxy": "..."}]`。
- **`MACKED_UA`** / **`MACKED_PROXY`** / **`MACKED_RETRY`** / **`MACKED_NOTIFY_TITLE`**（可选）：自定义 UA、代理、网络重试次数（默认 `3`）、通知标题（默认 `MacKed 每日签到`）。

### `ql_nodeseek.py` / `ql_deepflood.py`

- **`NS_COOKIE` / `DF_COOKIE`**（必填，分别兼容 `NODESEEK_COOKIE`、`DEEPFLOOD_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（直接捕获 `HttpOnly` 的 `session` 以及 `smac`、`pjwt`、`cf_clearance`）；
  - 多账号支持青龙多条同名变量（`&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "random": true, "proxy": "..."}]`。
- **`NS_RANDOM` / `DF_RANDOM`**（可选）：`true` 为随机鸡腿（默认），`false` 为固定 5 个鸡腿。
- **`NS_STATS_DAYS` / `DF_STATS_DAYS`**（可选）：NodeSeek 默认统计近 `30` 天，DeepFlood 默认 `month`（统计本月，也可填数字天数）；设为 `0` 关闭统计查询。
- **`NS_PROXY` / `DF_PROXY`**、**`NS_IMPERSONATE` / `DF_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 时自动回退 `requests`）、**`NS_RETRY` / `DF_RETRY`**（默认 `3`）、**`NS_NOTIFY_TITLE` / `DF_NOTIFY_TITLE`**（可选）。

### `ql_naixi.py`

- **`NAIXI_COOKIE`**（必填，同时兼容 `NAIXI_COOKIES`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时打包含 `*_auth` / `cf_clearance` 的完整 Cookie 与匹配 `User-Agent`）；
  - 多账号支持青龙多条同名变量（`&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "ua": "...", "proxy": "..."}]`。
- **`NAIXI_UA`** / **`NAIXI_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 时自动回退 `requests`）/ **`NAIXI_PROXY`** / **`NAIXI_RETRY`**（默认 `3`）/ **`NAIXI_NOTIFY_TITLE`**（可选）。

### `ql_aliyunpan.py`

- **`ALIYUN_REFRESH_TOKEN`**（必填，同时兼容 `ALIYUNPAN_TOKEN`、`ALIYUNPAN_REFRESH_TOKEN`、`ALIYUN_TOKEN`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 自动抓取 `refresh_token` 并写入青龙；
  - 脚本自动刷新 `access_token` 并把轮换后的最新 `refresh_token` 安全持久化到本地 `.ql_aliyunpan_state.json`（权限 `600`），避免因 token 轮换失效；同时自动领取当日签到奖励。
- **`ALIYUN_STATE_FILE`** / **`ALIYUN_PROXY`** / **`ALIYUN_RETRY`**（默认 `3`）/ **`ALIYUN_NOTIFY_TITLE`**（可选）。

### `ql_mishop.py`

- **`MISHOP_COOKIE`**（必填，同时兼容 `MISHOP_COOKIES`、`MI_SHOP_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时采集 `serviceToken`、`userId`、`d-id`、`d-model`、`UA`）。
- **`MISHOP_ACT_ID`** / **`MISHOP_TASK_ID`**（可选）：活动换期时覆盖默认活动 ID / 任务 ID。
- **`MISHOP_UA`** / **`MISHOP_PROXY`** / **`MISHOP_RETRY`**（默认 `3`）/ **`MISHOP_NOTIFY_TITLE`**（可选）。

### `ql_youpin.py`

- **`YOUPIN_COOKIE`**（必填，同时兼容 `YOUPIN_COOKIES`、`XIAOMI_YOUPIN_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（自动提取 `serviceToken`、`youpin_sessionid`、`youpindistinct_id` 与匹配 UA）。
- **`YOUPIN_ACT_ID`**（可选）：活动换期时覆盖默认活动 ID。
- **`YOUPIN_UA`** / **`YOUPIN_PROXY`** / **`YOUPIN_RETRY`**（默认 `3`）/ **`YOUPIN_NOTIFY_TITLE`**（可选）。

### `ql_qqmusic.py`

- **`QQMUSIC_COOKIE`**（必填，同时兼容 `QQMUSIC_COOKIES`、`QQ_MUSIC_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（自动提取 `uin`、`qm_keyst`、`refresh_key`、`tmeLoginType` 与金币活动 ID）；
  - 脚本每次运行会通过 `refresh_key` 自动续期 `musickey` 并持久化到 `.ql_qqmusic_state.json`（权限 `600`），只要每 3 天内执行一次即可长期免重抓。
- **`QQMUSIC_TASKS`**（可选）：默认 `lvz,coin,lottery`（绿钻成长值签到、金币中心签到领奖、金币抽奖签到与每日抽奖）。
- **`QQMUSIC_STATE_FILE`** / **`QQMUSIC_PROXY`** / **`QQMUSIC_RETRY`**（默认 `3`）/ **`QQMUSIC_NOTIFY_TITLE`**（可选）。

### `ql_geely_galaxy.py`

- **`GEELY_GALAXY_TOKEN`**（必填，同时兼容 `GEELY_GALAXY_COOKIE`、`JLYH_TOKEN`、`jlyh`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（自动提取 `refreshToken`、`deviceSN` 及设备信息头）；
  - 手动配置同时支持 JSON 数组 `[{"refreshToken": "...", "deviceSN": "..."}]` 或社区 `jlyh` 格式 `refreshToken值&deviceSN值`（多账号用换行或 `@@` 分隔）；
  - 脚本通过标准阿里云网关 `X-Ca-Signature` 本地签名，先换取短期 `token`，未签时自动检查每日社区内容点赞前置状态（`/app/v1/sign/checkDailyUpvote`），若未完成则自动从热门话题最新社区内容中选取未点赞帖子完成点赞（`/h5/v1/square/content/createUpvote`，兼容 `USER_SIGN_000026` 兜底重试），再执行每日签到、查询连续签到天数、自动开启已达标的连签盲盒（含 7 天循环盲盒 / 阶段盲盒 / 补发盲盒，触发风控时提示手动开启）及可用积分查询；若服务端下发新的 `refreshToken` 会自动持久化到 `.ql_geely_galaxy_state.json`（权限 `600`）；复用同一 `deviceSN` 不会顶掉手机 App 登录态。
- **`GEELY_GALAXY_AUTO_LIKE`**（可选）：默认 `true`，签前自动完成「社区内容点赞」前置任务；设为 `false` 关闭（也支持 JSON 单账号 `autoLike` 覆盖）。
- **`GEELY_GALAXY_STATE_FILE`** / **`GEELY_GALAXY_PROXY`** / **`GEELY_GALAXY_RETRY`**（默认 `3`）/ **`GEELY_GALAXY_NOTIFY_TITLE`**（可选）。

### `ql_geely_car_monitor.py`

- **`GEELY_GRIC_AUTH`**（必填，同时兼容 `GEELY_GRIC_HEADERS`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时捕获 `latest` 请求头与 `user/auth/(get|refresh)/token` 响应体中的 `refreshToken`）；
  - 若携带 `refreshToken`，脚本会在 JWT 剩余有效期 `< 24h`（`GEELY_REFRESH_LEAD_SECONDS`）或遇到 `401`/过期码时自动续期并以 `0600` 权限原子落盘到 `.ql_geely_car_state.json`；
  - 若凭证彻底失效无法自动续期，脚本会立即推送异常告警并进入 `5` 分钟低频热重载等待，自动读取青龙 `env.sh` 中重新抓包写入的新 `GEELY_GRIC_AUTH` 恢复运行，无需重启任务。
- **`GEELY_REPORT_URL`**（必填，留空则仅采集不发 POST）：
  - 车况入库接口地址（如 `http://<你的内网IP>:<端口>/api/status/save`）；每次拉取到有效 `latest` 响应后原样 POST 原始 JSON 响应体，默认直连不走外部代理。
- **自适应轮询频率与瞬时唤醒（可选）**：
  - **`GEELY_POLL_DRIVING`**：行驶中 / 预热（开门、ACC 上电、手刹松开、车机通电）轮询秒数，默认 `5`
  - **`GEELY_POLL_CHARGING`**：充电中轮询秒数，默认 `30`（基于 `chargerState`、`dcChargeSts`、`statusOfChargerConnection == "3"` 或实时充电压流判断）
  - **`GEELY_POLL_IDLE_STEPS`**：停车且 `updateTime` 未变化时的阶梯退避秒数列表，默认 `5,15,30,60,180,300`；一旦 `updateTime` 变化或重新行驶立即切回 `5s`；遇到 `429` 自动指数退避冷却。
  - **`GEELY_DAY_IDLE_MAX`** / **`GEELY_DAY_WINDOW`**：白天时段（默认 `06:30-23:30`）停车最大间隔兜底，默认 `60s`（即使上车蓝牙没连上也不会丢 5 分钟数据；深夜放宽至 `300s`，临近白天自动截断长睡；设 `0` 关闭）。
  - **`GEELY_WAKE_PORT`** / **`GEELY_WAKE_TOKEN`** / **`GEELY_WAKE_BOOST_SECONDS`**：开启本地 HTTP 唤醒服务（默认关闭，设端口如 `18080` 即开启）：
    - `GET /wake?token=<密钥>`：配合 iOS「连接车机蓝牙 / CarPlay」自动化毫秒级打断休眠并维持保底 `5s` 高频（默认 `120s`，配合 `/sleep` 可设 `300`）；行车中途蓝牙重连时仅顺延保底，不打断当前 `5s` 节拍；
    - `GET /sleep?token=<密钥>`：配合 iOS「断开车机蓝牙」自动化，**仅提前清除 `/wake` 人为保底高频，绝不强制休眠**——行车中途蓝牙断开只要车还在 `driving`/`awake` 照常 `5s` 采集不受影响；
    - `GET /status?token=<密钥>`：查看脱敏运行状态。
- **常驻与告警配置（可选）**：
  - **`GEELY_RUN_SECONDS`**（默认 `-1` 永久常驻，设为 `0` 单次执行）、**`GEELY_HEARTBEAT_SECONDS`**（默认 `1800`）、**`GEELY_AUTH_WAIT_INTERVAL`**（默认 `300`）、**`GEELY_ALERT_THRESHOLD`**（默认 `5`）、**`GEELY_ALERT_COOLDOWN`**（默认 `3600`）、**`GEELY_CAR_STATE_FILE`**、**`GEELY_REPORT_HEADERS`**、**`GEELY_GRIC_PROXY`** / **`GEELY_REPORT_PROXY`**。
  - 青龙部署建议：将该任务设为 `@boot`（配合 [`ql_watchdog.py`](./ql_watchdog.py) 守护，仅产生 1 个日志文件），并确认青龙 `config.sh` 中 `CommandTimeoutTime` 留空。

### `ql_watchdog.py`

- **`WATCHDOG_QL_CLIENT_ID` / `WATCHDOG_QL_CLIENT_SECRET`**（必填，兼容 `QL_CLIENT_ID` / `QL_CLIENT_SECRET`）：
  - 在青龙「系统设置 → 应用设置」创建应用并勾选 **「定时任务」** 权限。
- **`WATCHDOG_QL_URL`**（可选，默认 `http://127.0.0.1:5700`，兼容 `QL_URL`，默认直连本机不走外部代理）。
- **`WATCHDOG_TARGETS`**（可选）：
  - 留空时**自动监控青龙中所有启用态的 `@boot` 任务**（手动点「禁用」的任务自动跳过，方便调试停用）；
  - 若需指定特定任务，可填逗号分隔的任务名/脚本名关键词，或 JSON 数组 `[{"match": "ql_geely_car_monitor.py", "health_url": "http://127.0.0.1:18080/health", "health_token": "..."}]`；
  - 对 `ql_geely_car_monitor.py` 会自动读取 `GEELY_WAKE_PORT` / `GEELY_WAKE_TOKEN` 顺带探测本机 `/health` 防止进程假死。
- **`WATCHDOG_AUTO_RESTART`**（默认 `true`，设为 `false` 仅告警不自动拉起）、**`WATCHDOG_MAX_RESTARTS`**（默认 1 小时最多重启 `5` 次熔断）、**`WATCHDOG_ALERT_COOLDOWN`**（默认 `1800`s）、**`WATCHDOG_CLEAN_ORPHAN`**（默认 `true`，自动清理与面板脱节的孤儿 `.lock` 进程后再拉起）。

### `ql_noip.py`

- **`NOIP_ACCOUNTS`**（必填，同时兼容 `NOIP_ACCOUNT`、`noip_accounts`、`NOIP_USERS`）：
  - 推荐使用 JSON 数组或对象（支持含 `:`、`&` 等任意特殊字符的密码与多账号配置，字段支持别名 `username`/`email`/`user`、`password`/`pass`/`pwd`、`totp_secret`/`totp`/`otp_secret`/`secret`/`2fa`、`ua`/`user_agent`）：
    ```json
    [{"username": "you@example.com", "password": "...", "totp_secret": "BASE32SECRET", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
    ```
  - 也支持 `{"NOIP": [...]}`、`{"accounts": [...]}` 或单账号 `{...}` 对象；单账号若不想写 JSON，可直接配置独立环境变量 **`NOIP_USERNAME`** + **`NOIP_PASSWORD`**（可选 **`NOIP_TOTP_SECRET`**、**`NOIP_NAME`**）；
  - **2FA 说明**：No-IP 对未信任设备默认要求邮箱 OTP，强烈建议先登录 No-IP 网页端 **Account → Security** 开启 **Authenticator App (TOTP)** 二步验证并填入 `totp_secret`；脚本内置纯 Python 标准库 RFC 6238 TOTP（原生支持 No-IP 16 位 80-bit Base32 密钥，无需 `pyotp` 或 `beautifulsoup4`），并在校验时勾选信任设备以减少后续登录触发。
- **`NOIP_NOTIFY_ONLY_ACTION`**（可选，默认 `true`）：仅在发生域名续期、发现临近过期但无法自动确认的域名，或出现登录 / 2FA / 风控 / 网络错误时推送通知；设为 `false` 则每次巡检均推送。
- **`NOIP_STATE_FILE`**（可选，默认脚本同目录 `.ql_noip_state.json`，权限 `0600`）：按 `www.noip.com` 与 `my.noip.com` 严格隔离保存会话与受信任设备 Cookie（仅按用户名哈希建索引，绝不保存密码或 TOTP 密钥），优先尝试复用本地会话访问 `/dns/records`，续期完成后自动重新拉取页面复核确认状态。
- **`NOIP_UA`** / **`NOIP_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 自动回退 `requests`）/ **`NOIP_PROXY`** / **`NOIP_RETRY`**（默认 `3`，仅对幂等 `GET` 请求重试，登录与 2FA `POST` 绝不重试以防锁号）/ **`NOIP_NOTIFY_TITLE`**（默认 `No-IP 域名续期`）/ **`NOIP_INSECURE_TLS`**（可选）。

### `ql_meowvps.py`

- **`MEOWVPS_COOKIE`**（必填，同时兼容 `MEOWVPS_ACCOUNTS`、`MEOWVPS_COOKIES`）：
  - **方式 A（推荐，账号密码自动登录 + 本地会话缓存免重抓）**：填写 JSON 数组/对象：
    ```json
    [{"username": "你的用户名", "password": "你的密码", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
    ```
    单账号也可直接配置独立环境变量 **`MEOWVPS_USERNAME`** + **`MEOWVPS_PASSWORD`**（可选 **`MEOWVPS_NAME`**）；脚本会先复用本地缓存的 `meow_session`，仅在过期时自动调用 `/auth/login/local` 重新登录并刷新缓存。
  - **方式 B（Cookie）**：推荐使用配套 [surge_ql_cookie.sgmodule](./surge/surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**，或从浏览器复制包含 `meow_session` 的 Cookie 字符串（多账号支持 JSON 数组、换行或青龙多条同名变量 `&` 拼接）。
- **`MEOWVPS_STATE_FILE`**（可选，默认脚本同目录 `.ql_meowvps_state.json`，权限 `0600`）：仅保存 `meowvps.com` 会话 Cookie，绝不保存密码。
- **`MEOWVPS_UA`** / **`MEOWVPS_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 自动回退 `requests`）/ **`MEOWVPS_PROXY`** / **`MEOWVPS_RETRY`**（默认 `3`，仅对幂等 `GET` 重试）/ **`MEOWVPS_NOTIFY_TITLE`**（默认 `MeowVPS 每日签到`）/ **`MEOWVPS_INSECURE_TLS`**（可选）。

## 通知推送说明

所有独立脚本会自动按以下顺序查找并发送通知（自动关闭青龙 `notify.py` 末尾的一言 `HITOKOTO`，并在检测到推送子线程 `SSLError`/超时等异常时自动按 `3s / 6s / 12s` 重试且不打印含 Bot Token 的原始堆栈）：
1. 青龙内置 `notify.py` / `sendNotify.py`（自动搜索脚本上级目录、`/ql/data/scripts`、`/ql/scripts` 或 `QINGLONG_NOTIFY_DIR`）；
2. 若未找到青龙通知模块但配置了 `TG_BOT_TOKEN` 和 `TG_USER_ID`（可选 `TG_API_HOST`、`TG_PROXY`），自动直连 Telegram Bot 推送。

## Surge 一键抓包模块（直推青龙）

在 Surge 中直接安装合并模块（使用 `#!arguments` 只需填一次青龙地址、Client ID 和 Client Secret，全部 `xxx Get Cookie` 脚本共用；抓完后建议关闭模块）：

```text
https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/surge/surge_ql_cookie.sgmodule
```

| 站点 | 对应青龙变量 | 推荐触发方式（开启模块与 MITM 后） |
| --- | --- | --- |
| V2EX | `V2EX_COOKIE` | Safari 登录刷新 `https://www.v2ex.com/mission/daily` 或首页（自动识别用户名按备注 `V2EX - <用户名>` 分条存多号，互不覆盖） |
| 爱奇艺 | `IQIYI_COOKIE` | 爱奇艺 App 进「我的 / VIP 会员中心」，或 Safari 登录打开 `https://m.iqiyi.com/` / `https://vip.iqiyi.com/` |
| 什么值得买 | `SMZDM_COOKIE` | 打开什么值得买 App 点「我的/签到」，或 Safari 打开 `https://m.smzdm.com/` |
| 恩山无线论坛 | `ENSHAN_COOKIE` | Safari 登录打开 `https://www.right.com.cn/forum/` |
| 途虎养车 | `TUHU_TOKEN` | 打开途虎养车 App 或微信小程序进「我的/积分中心」（App/小程序通用） |
| NGA | `NGA_COOKIE` | 打开 NGA 玩家社区 App 点「任务」，或 Safari 登录 `https://bbs.nga.cn/` |
| 哔哩哔哩 | `BILI_COOKIE` + `BILI_UA` | 优先桌面浏览器登录访问 `https://www.bilibili.com/` 并点开任意视频页 `/video/BV...`（完整捕获 `_uuid`/`buvid3`/`buvid4`/`b_nut`/`bili_ticket`/`b_lsid` 并自动同步匹配 `BILI_UA`），也支持 Safari / B 站 App「我的 → 大会员」内嵌页 |
| 哔哩哔哩 App | `BILI_ACCESS_KEY` | 打开 B 站 App 刷新首页或点「我的」，自动捕获 `access_key`、`appkey`、`Buvid` 与 App UA（配置后分享任务改走官方 App 接口） |
| WPS | `WPS_COOKIE` | Safari 登录打开 `https://account.wps.cn/` 或 `https://vip.wps.cn/`（或 WPS 会员中心/小程序） |
| 龙湖小程序 | `LONGFOR_COOKIE` | 微信小程序「龙湖天街」→「会员 / 日日签」（进入日历页或点一次签到即可抓 `C2` 凭据） |
| MacKed | `MACKED_COOKIE` | Safari 登录打开 `https://macked.app/` 刷新首页或点一次签到（自动同步 Cookie + 匹配 UA） |
| NodeSeek | `NS_COOKIE` | Safari 登录打开 `https://www.nodeseek.com/board` 或首页（自动抓含 HttpOnly `session` 的完整 Cookie） |
| DeepFlood | `DF_COOKIE` | Safari 登录打开 `https://www.deepflood.com/board` 或首页（自动抓含 HttpOnly `session` 的完整 Cookie） |
| 奶昔论坛 | `NAIXI_COOKIE` | Safari 登录打开 `https://forum.naixi.net/k_misign-sign.html` 或首页（自动同步 Cookie + 匹配 UA） |
| 阿里云盘 | `ALIYUN_REFRESH_TOKEN` | Safari 打开 `https://www.alipan.com/` 退出后重新扫码/短信登录（或 App 退出重登 / 2 小时后自动刷新 token；网页也可直接控制台执行 `JSON.parse(localStorage.token).refresh_token` 获取） |
| QQ 音乐 | `QQMUSIC_COOKIE` | 打开 QQ 音乐 App 进「我的 → 会员 → 每日签到」或「金币中心 → 每日签到」（自动附带 `refresh_key`） |
| 小米商城 | `MISHOP_COOKIE` | 打开小米商城 App 进「我的 → 每日签到」点一次签到 |
| 小米有品 | `YOUPIN_COOKIE` | 打开小米有品 App 进「我的 → 红包 / 签到有礼」停留 1 秒 |
| 吉利银河 | `GEELY_GALAXY_TOKEN` | 打开吉利银河 App（等待 token 自动刷新 `/api/v1/login/refresh` 触发，或退出后重新登录一次即可自动抓取 `refreshToken` + `deviceSN`） |
| 吉利GRIC车况 | `GEELY_GRIC_AUTH` | 打开吉利 App 进车辆主页刷新车况抓 `x-vehicle-identifier` 与签名头；若触发 `user/auth/(get\|refresh)/token`（重登或自然续期）还会自动合并 `refreshToken` 实现长期免重抓 |
| MeowVPS | `MEOWVPS_COOKIE` | Safari 登录打开 `https://meowvps.com/account`（自动捕获 HttpOnly `meow_session` 与匹配 UA；也可直接用账号密码免抓包） |

## 安全说明

- 所有脚本仅向对应站点官方域名（及车况脚本中用户自行配置的 `GEELY_REPORT_URL`）发起请求，不向任何第三方服务外发 Cookie 或 Token。
- Cookie 均按目标站点域名绑定并拦截跨站重定向，异常日志自动脱敏不打印原始 URL 参数或完整 Token。
- 本地状态持久化文件（龙湖小程序、阿里云盘、QQ 音乐、吉利银河、吉利车况持续上报、No-IP、MeowVPS）默认以 `0600` 权限写入脚本同目录。
- 默认开启 HTTPS 证书校验（`verify=True`）；若你的代理环境使用自签证书，可按需设置全局 `INSECURE_TLS=true` 或单脚本 `<SITE>_INSECURE_TLS=true` 关闭校验。
