# 独立签到脚本（青龙面板）

本分支用于存放从 `dailycheckin` 拆出的独立单文件签到脚本，零项目内依赖，可直接放入青龙面板运行，并自动调用青龙内置 `notify.py` 推送结果。

## 脚本列表

| 脚本 | 站点 | 默认定时 | 环境变量 | 依赖 |
| --- | --- | --- | --- | --- |
| [`ql_v2ex.py`](./ql_v2ex.py) | V2EX 每日签到 | `0 5 8 * * *` | `V2EX_COOKIE`（必填）、`V2EX_PROXY` / `V2EX_RETRY` / `V2EX_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_iqiyi.py`](./ql_iqiyi.py) | 爱奇艺每日签到 | `0 5 0 * * *` | `IQIYI_COOKIE`（必填）、`IQIYI_PROXY` / `IQIYI_TASKS` / `IQIYI_RETRY` / `IQIYI_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_smzdm.py`](./ql_smzdm.py) | 什么值得买每日签到 | `0 5 0 * * *` | `SMZDM_COOKIE`（必填）、`SMZDM_PROXY` / `SMZDM_SK` / `SMZDM_TASKS` / `SMZDM_RETRY` / `SMZDM_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_enshan.py`](./ql_enshan.py) | 恩山无线论坛每日签到 | `0 5 0 * * *` | `ENSHAN_COOKIE`（必填）、`ENSHAN_PROXY` / `ENSHAN_RETRY` / `ENSHAN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_tuhu.py`](./ql_tuhu.py) | 途虎养车每日签到 | `0 5 0 * * *` | `TUHU_TOKEN`（必填）、`TUHU_CHANNEL` / `TUHU_PROXY` / `TUHU_RETRY` / `TUHU_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_nga.py`](./ql_nga.py) | NGA 每日签到 | `0 5 0 * * *` | `NGA_COOKIE`（必填）、`NGA_TASKS` / `NGA_UA` / `NGA_PROXY` / `NGA_RETRY` / `NGA_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_52pojie.py`](./ql_52pojie.py) | 吾爱破解每日签到 | `0 5 0 * * *` | `POJIE_COOKIE`（必填，兼容 `WUAI_COOKIE`）、`POJIE_UA` / `POJIE_PROXY` / `POJIE_RETRY` / `POJIE_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_bilibili.py`](./ql_bilibili.py) | 哔哩哔哩每日签到 | `0 5 0 * * *` | `BILI_COOKIE`（必填，兼容 `BILIBILI_COOKIE`）、`BILI_TASKS` / `BILI_COIN_NUM` / `BILI_COIN_KEEP` / `BILI_UP_IDS` / `BILI_SILVER2COIN` / `BILI_PROXY` / `BILI_RETRY` / `BILI_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_wps.py`](./ql_wps.py) | WPS 每日签到 | `0 5 0 * * *` | `WPS_COOKIE`（必填，兼容 `WPS_TASK_CK`）、`WPS_TASKS` / `WPS_PROXY` / `WPS_RETRY` / `WPS_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_longfor.py`](./ql_longfor.py) | 龙湖双通道每日签到与抽奖（App + 小程序） | `0 5 0 * * *` | `LONGFOR_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`LONGFOR_TASKS` / `LONGFOR_MINI_SIGN_ACTIVITY_NO` / `LONGFOR_PROXY` / `LONGFOR_RETRY` / `LONGFOR_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_macked.py`](./ql_macked.py) | MacKed 每日签到 | `0 5 0 * * *` | `MACKED_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`MACKED_UA` / `MACKED_PROXY` / `MACKED_RETRY` / `MACKED_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_nodeseek.py`](./ql_nodeseek.py) | NodeSeek 每日签到与收益统计 | `0 5 0 * * *` | `NS_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`NS_RANDOM` / `NS_STATS_DAYS` / `NS_PROXY` / `NS_RETRY` / `NS_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_deepflood.py`](./ql_deepflood.py) | DeepFlood 每日签到与收益统计 | `0 5 0 * * *` | `DF_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`DF_RANDOM` / `DF_STATS_DAYS` / `DF_PROXY` / `DF_RETRY` / `DF_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_naixi.py`](./ql_naixi.py) | 奶昔论坛每日签到 | `0 5 0 * * *` | `NAIXI_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`NAIXI_UA` / `NAIXI_IMPERSONATE` / `NAIXI_PROXY` / `NAIXI_RETRY` / `NAIXI_NOTIFY_TITLE`（可选） | `curl_cffi`（可选，缺省回退 `requests`） |
| [`ql_quark.py`](./ql_quark.py) | 夸克网盘每日签到 | `0 5 0 * * *` | `QUARK_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`QUARK_PROXY` / `QUARK_RETRY` / `QUARK_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_aliyunpan.py`](./ql_aliyunpan.py) | 阿里云盘每日签到 | `0 5 0 * * *` | `ALIYUN_REFRESH_TOKEN`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)，支持自动续期持久化）、`ALIYUN_STATE_FILE` / `ALIYUN_PROXY` / `ALIYUN_RETRY` / `ALIYUN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_baidunetdisk.py`](./ql_baidunetdisk.py) | 百度网盘每日签到与答题 | `0 5 0 * * *` | `BAIDU_NETDISK_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`BAIDU_NETDISK_TASKS` / `BAIDU_NETDISK_PROXY` / `BAIDU_NETDISK_RETRY` / `BAIDU_NETDISK_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_mishop.py`](./ql_mishop.py) | 小米商城每日签到 | `0 5 0 * * *` | `MISHOP_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`MISHOP_ACT_ID` / `MISHOP_TASK_ID` / `MISHOP_UA` / `MISHOP_PROXY` / `MISHOP_RETRY` / `MISHOP_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_youpin.py`](./ql_youpin.py) | 小米有品每日签到 | `0 5 0 * * *` | `YOUPIN_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）、`YOUPIN_ACT_ID` / `YOUPIN_UA` / `YOUPIN_PROXY` / `YOUPIN_RETRY` / `YOUPIN_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_cloud189.py`](./ql_cloud189.py) | 天翼云盘每日签到 | `0 5 0 * * *` | `CLOUD189_COOKIE`（推荐，免关设备锁，配套 [Surge 模块](./surge_ql_cookie.sgmodule)）或 `CLOUD189_ACCOUNT` / `CLOUD189_USERNAME`+`CLOUD189_PASSWORD`、`CLOUD189_STATE_FILE` / `CLOUD189_PROXY` / `CLOUD189_RETRY` / `CLOUD189_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_qqmusic.py`](./ql_qqmusic.py) | QQ 音乐每日签到 | `0 5 0 * * *` | `QQMUSIC_COOKIE`（必填，配套 [Surge 模块](./surge_ql_cookie.sgmodule)，支持自动续期持久化）、`QQMUSIC_TASKS` / `QQMUSIC_STATE_FILE` / `QQMUSIC_PROXY` / `QQMUSIC_RETRY` / `QQMUSIC_NOTIFY_TITLE`（可选） | `requests` |
| [`ql_sgcc.py`](./ql_sgcc.py) | 网上国网每日签到 | `0 5 0 * * *` | `SGCC_ACCOUNT`（必填，`手机号#密码`，免抓包）、`SGCC_SMS`（首次新设备验证时填 6 位验证码）、`SGCC_STATE_FILE` / `SGCC_PROXY` / `SGCC_RETRY` / `SGCC_NOTIFY_TITLE`（可选） | `requests` |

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

# 吾爱破解
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_52pojie.py

# 哔哩哔哩
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_bilibili.py

# WPS
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_wps.py

# 龙湖双通道
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_longfor.py

# MacKed
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_macked.py

# NodeSeek
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_nodeseek.py

# DeepFlood
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_deepflood.py

# 奶昔论坛
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_naixi.py

# 夸克网盘
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_quark.py

# 阿里云盘
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_aliyunpan.py

# 百度网盘
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_baidunetdisk.py

# 小米商城
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_mishop.py

# 小米有品
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_youpin.py

# 天翼云盘
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_cloud189.py

# QQ 音乐
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_qqmusic.py

# 网上国网
ql raw https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/ql_sgcc.py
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

### `ql_tuhu.py`

- **`TUHU_TOKEN`**（必填，同时兼容 `TUHU_COOKIE`、`TUHU_TOKENS`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule)（或 [surge_tuhu_cookie.js](./surge_tuhu_cookie.js)）抓包并**自动写入青龙**；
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

### `ql_52pojie.py`

- **`POJIE_COOKIE`**（必填，同时兼容 `WUAI_COOKIE`、`POJIE_COOKIES`）：
  - 推荐使用配套 [surge_52pojie_cookie.js](./surge_52pojie_cookie.js) 抓包并**自动写入青龙**（同时采集完整 `HttpOnly` Cookie 与匹配 `User-Agent`，避免网宿 WZWS 校验不一致）；
  - 单账号：登录 [吾爱破解](https://www.52pojie.cn/) 后，从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（需含 `*_auth=`，建议保留浏览器验证后的 `wzws_cid`）；
  - 多账号：添加多条同名 `POJIE_COOKIE`、换行分隔，或填写 JSON 数组：
    ```json
    [{"cookie": "htVC_2132_auth=...; wzws_cid=...", "ua": "Mozilla/5.0 ...", "proxy": "http://127.0.0.1:7890"}]
    ```
- **`POJIE_UA`**（可选）：建议填写与抓取 Cookie 浏览器一致的 `User-Agent`（便于复用 `wzws_cid`）。
- **`POJIE_PROXY`**（可选）：全局默认代理（建议国内家庭宽带 IP）。
- **`POJIE_RETRY`** / **`POJIE_NOTIFY_TITLE`**（可选）：重试次数（默认 `3`）、通知标题（默认 `吾爱破解每日签到`）。

### `ql_bilibili.py`

- **`BILI_COOKIE`**（必填，同时兼容 `BILIBILI_COOKIE`、`BILI_COOKIES`）：
  - 单账号：登录 [www.bilibili.com](https://www.bilibili.com/) 后，从浏览器开发者工具 **Network → 请求头 `cookie`** 复制完整字符串（必须包含 `SESSDATA` 与 `bili_jct`，建议包含 `buvid3`）；
  - 多账号：添加多条同名 `BILI_COOKIE`、换行分隔，或填写 JSON 数组（兼容 `dailycheckin` 字段）：
    ```json
    [{"cookie": "SESSDATA=...; bili_jct=...", "coin_num": 5, "silver2coin": false, "proxy": "http://127.0.0.1:7890"}]
    ```
- **`BILI_TASKS`**（可选）：按需开启任务（逗号分隔），默认 `watch,share,coin,manga,vip,live`（可追加 `silver2coin`）：
  - `watch`：观看热门视频心跳（+5 经验）
  - `share`：分享视频（+5 经验）
  - `coin`：每日投币（配合 `BILI_COIN_NUM`，默认 `0` 避免误扣硬币）
  - `manga`：哔哩哔哩漫画签到
  - `vip`：大会员每日 +10 经验、月度权益自动领取（B币券/会员购券/漫画福利）与大积分签到（非大会员自动跳过）
  - `live`：直播间签到（官方下线时自动忽略）
  - `silver2coin`：银瓜子兑换硬币（默认关闭，也可设 `BILI_SILVER2COIN=true` 开启）
- **`BILI_COIN_NUM`**（可选）：每日目标投币数（`0~5`），默认 `0`；设为 `5` 可每日拿满 50 经验。
- **`BILI_COIN_KEEP`**（可选）：保底保留硬币数，默认 `0`（低于该值停止投币）。
- **`BILI_SAVE_COINS_LV6`**（可选）：Lv6 满级自动停止投币，默认 `true`。
- **`BILI_SELECT_LIKE`**（可选）：投币时同时点赞，默认 `false`。
- **`BILI_UP_IDS`**（可选）：优先投币的 UP 主 UID（逗号分隔，自动 WBI 签名获取投稿）。
- **`BILI_PROXY`** / **`BILI_RETRY`** / **`BILI_NOTIFY_TITLE`**（可选）：代理、重试次数（默认 `3`）、通知标题（默认 `哔哩哔哩每日签到`）。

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
  - 配合 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule)（内置 [surge_longfor_cookie.js](./surge_longfor_cookie.js)）：
    - 在**龙湖 App** 点一次「日日签」（可选再点「幸运抽奖」）抓取 `L0` 通道；
    - 在**微信小程序「龙湖天街」**点一次「日日签」抓取 `C2` 通道，自动合并写入同一条青龙变量（只抓其中一个通道也可正常运行）：
    ```json
    [{"usertoken": "...", "dxrisk_token": "...", "mini": {"usertoken": "...", "channel": "C2", "dxrisk_token": "..."}}]
    ```
- **`LONGFOR_TASKS`**（可选）：逗号分隔，默认 `sign,lottery,mini_sign`（`sign` App 每日签到、`lottery` App 幸运抽奖、`mini_sign` 微信小程序每日签到）。
- **`LONGFOR_SIGN_ACTIVITY_NO`** / **`LONGFOR_MINI_SIGN_ACTIVITY_NO`** / **`LONGFOR_LOTTERY_ACTIVITY_NO`** / **`LONGFOR_LOTTERY_COMPONENT_NO`**（可选）：活动换期时覆盖默认活动号 / 组件号。
- **`LONGFOR_PROXY`** / **`LONGFOR_RETRY`** / **`LONGFOR_NOTIFY_TITLE`**（可选）：代理、网络重试次数（默认 `3`，遇到 `8040012/8040013/8040016/862101` 风控码绝不重试）、通知标题（默认 `龙湖每日签到`）。

### `ql_macked.py`

- **`MACKED_COOKIE`**（必填，同时兼容 `MACKED_COOKIES`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时打包完整 Cookie 与匹配 `User-Agent`，便于复用 `cf_clearance`）；
  - 单账号：登录 [macked.app](https://macked.app/) 后，从浏览器 Network 请求头复制完整 `Cookie`（必须包含 `wordpress_logged_in_*`）；
  - 多账号：添加多条同名 `MACKED_COOKIE`（自动 `&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "ua": "...", "proxy": "..."}]`。
- **`MACKED_UA`** / **`MACKED_PROXY`** / **`MACKED_RETRY`** / **`MACKED_NOTIFY_TITLE`**（可选）：自定义 UA、代理、网络重试次数（默认 `3`）、通知标题（默认 `MacKed 每日签到`）。

### `ql_nodeseek.py` / `ql_deepflood.py`

- **`NS_COOKIE` / `DF_COOKIE`**（必填，分别兼容 `NODESEEK_COOKIE`、`DEEPFLOOD_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（直接捕获 `HttpOnly` 的 `session` 以及 `smac`、`pjwt`、`cf_clearance`）；
  - 多账号支持青龙多条同名变量（`&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "random": true, "proxy": "..."}]`。
- **`NS_RANDOM` / `DF_RANDOM`**（可选）：`true` 为随机鸡腿（默认），`false` 为固定 5 个鸡腿。
- **`NS_STATS_DAYS` / `DF_STATS_DAYS`**（可选）：NodeSeek 默认统计近 `30` 天，DeepFlood 默认 `month`（统计本月，也可填数字天数）；设为 `0` 关闭统计查询。
- **`NS_PROXY` / `DF_PROXY`**、**`NS_IMPERSONATE` / `DF_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 时自动回退 `requests`）、**`NS_RETRY` / `DF_RETRY`**（默认 `3`）、**`NS_NOTIFY_TITLE` / `DF_NOTIFY_TITLE`**（可选）。

### `ql_naixi.py`

- **`NAIXI_COOKIE`**（必填，同时兼容 `NAIXI_COOKIES`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时打包含 `*_auth` / `cf_clearance` 的完整 Cookie 与匹配 `User-Agent`）；
  - 多账号支持青龙多条同名变量（`&` 拼接）、换行分隔，或 JSON 数组 `[{"cookie": "...", "ua": "...", "proxy": "..."}]`。
- **`NAIXI_UA`** / **`NAIXI_IMPERSONATE`**（默认 `chrome136`，未安装 `curl_cffi` 时自动回退 `requests`）/ **`NAIXI_PROXY`** / **`NAIXI_RETRY`**（默认 `3`）/ **`NAIXI_NOTIFY_TITLE`**（可选）。

### `ql_quark.py`

- **`QUARK_COOKIE`**（必填，同时兼容 `QUARK_COOKIES`、`COOKIE_QUARK`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**，或从浏览器 `pan.quark.cn` 复制完整 Cookie（需含 `__pus` 或 `__puus`）。
- **`QUARK_PROXY`** / **`QUARK_RETRY`**（默认 `3`）/ **`QUARK_NOTIFY_TITLE`**（可选）。

### `ql_aliyunpan.py`

- **`ALIYUN_REFRESH_TOKEN`**（必填，同时兼容 `ALIYUNPAN_TOKEN`、`ALIYUNPAN_REFRESH_TOKEN`、`ALIYUN_TOKEN`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 自动抓取 `refresh_token` 并写入青龙；
  - 脚本自动刷新 `access_token` 并把轮换后的最新 `refresh_token` 安全持久化到本地 `.ql_aliyunpan_state.json`（权限 `600`），避免因 token 轮换失效；同时自动领取当日签到奖励。
- **`ALIYUN_STATE_FILE`** / **`ALIYUN_PROXY`** / **`ALIYUN_RETRY`**（默认 `3`）/ **`ALIYUN_NOTIFY_TITLE`**（可选）。

### `ql_baidunetdisk.py`

- **`BAIDU_NETDISK_COOKIE`**（必填，同时兼容 `BAIDU_COOKIE`、`BAIDUPAN_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（需含 `BDUSS`）。
- **`BAIDU_NETDISK_TASKS`**（可选）：默认 `sign,question,info`（会员成长值签到、每日自动答题、SVIP 成长值查询）。
- **`BAIDU_NETDISK_PROXY`** / **`BAIDU_NETDISK_RETRY`**（默认 `3`）/ **`BAIDU_NETDISK_NOTIFY_TITLE`**（可选）。

### `ql_mishop.py`

- **`MISHOP_COOKIE`**（必填，同时兼容 `MISHOP_COOKIES`、`MI_SHOP_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（同时采集 `serviceToken`、`userId`、`d-id`、`d-model`、`UA`）。
- **`MISHOP_ACT_ID`** / **`MISHOP_TASK_ID`**（可选）：活动换期时覆盖默认活动 ID / 任务 ID。
- **`MISHOP_UA`** / **`MISHOP_PROXY`** / **`MISHOP_RETRY`**（默认 `3`）/ **`MISHOP_NOTIFY_TITLE`**（可选）。

### `ql_youpin.py`

- **`YOUPIN_COOKIE`**（必填，同时兼容 `YOUPIN_COOKIES`、`XIAOMI_YOUPIN_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（自动提取 `serviceToken`、`youpin_sessionid`、`youpindistinct_id` 与匹配 UA）。
- **`YOUPIN_ACT_ID`**（可选）：活动换期时覆盖默认活动 ID。
- **`YOUPIN_UA`** / **`YOUPIN_PROXY`** / **`YOUPIN_RETRY`**（默认 `3`）/ **`YOUPIN_NOTIFY_TITLE`**（可选）。

### `ql_cloud189.py`

- **方式一：Surge 抓包 `CLOUD189_COOKIE`（推荐，免关设备锁）**：
  - 配合 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 开启 `天翼云盘 Get Cookie`，在 Safari 登录打开 [cloud.189.cn](https://cloud.189.cn/) 或 [e.189.cn](https://e.189.cn/)（或打开天翼云盘 App）即可自动抓取 `SSON` / `COOKIE_LOGIN_USER` / `SessionKey` / `DEVICEID` 并写入青龙；
  - 抓到 `SSON` 后脚本会自动换取 `accessToken` + `refreshToken` 并缓存到本地 `.ql_cloud189_state.json`（权限 `600`），后续每日自动续期，无需关闭账号设备锁。
- **方式二：账号密码配置**（任选其一，均完整支持密码中含 `#` / `&` / 特殊符号）：
  - **分开填**：`CLOUD189_USERNAME` + `CLOUD189_PASSWORD`（或兼容 `TY_USERNAME` + `TY_PASSWORD`）；
  - **JSON 数组**：`CLOUD189_ACCOUNT` 填 `[{"username": "13800138000", "password": "My#&Password!", "name": "主号"}]`；
  - **快捷格式**：`CLOUD189_ACCOUNT` 填 `手机号#密码`（多账号换行或青龙多条同名变量自动区分，不会误切密码里的 `#` 和 `&`）；
  - **首次新设备校验（免关设备锁）**：若账密登录触发 `-133`（`设备ID不存在，需要二次设备校验`），脚本会自动向绑定手机发送短信验证码；5 分钟内将收到的 6 位验证码填入 **`CLOUD189_SMS`** 再运行一次即可完成信任认证并保存 `DEVICEID` + `refreshToken` 到 `.ql_cloud189_state.json`（权限 `600`），之后删除 `CLOUD189_SMS` 即可长期免验证续期。
- **`CLOUD189_SMS`** / **`CLOUD189_STATE_FILE`** / **`CLOUD189_DEVICE_ID`** / **`CLOUD189_PROXY`** / **`CLOUD189_RETRY`**（默认 `3`）/ **`CLOUD189_NOTIFY_TITLE`**（可选）。

### `ql_qqmusic.py`

- **`QQMUSIC_COOKIE`**（必填，同时兼容 `QQMUSIC_COOKIES`、`QQ_MUSIC_COOKIE`）：
  - 推荐使用配套 [surge_ql_cookie.sgmodule](./surge_ql_cookie.sgmodule) 抓包并**自动写入青龙**（自动提取 `uin`、`qm_keyst`、`refresh_key`、`tmeLoginType` 与金币活动 ID）；
  - 脚本每次运行会通过 `refresh_key` 自动续期 `musickey` 并持久化到 `.ql_qqmusic_state.json`（权限 `600`），只要每 3 天内执行一次即可长期免重抓。
- **`QQMUSIC_TASKS`**（可选）：默认 `lvz,coin,lottery`（绿钻成长值签到、金币中心签到领奖、金币抽奖签到与每日抽奖）。
- **`QQMUSIC_STATE_FILE`** / **`QQMUSIC_PROXY`** / **`QQMUSIC_RETRY`**（默认 `3`）/ **`QQMUSIC_NOTIFY_TITLE`**（可选）。

### `ql_sgcc.py`

- **账号密码配置**（免抓包，任选其一，均完整支持密码中含 `#` / `&` / 特殊符号）：
  - **推荐（分开填）**：`SGCC_PHONE` + `SGCC_PASSWORD`；
  - **JSON 数组**：`SGCC_ACCOUNT` 填 `[{"phone": "13800138000", "password": "My#&Password!", "sms": "", "name": "主号"}]`；
  - **快捷格式**：`SGCC_ACCOUNT` 填 `手机号#密码`（多账号换行或青龙多条同名变量自动区分）；
  - 会话凭证与设备指纹持久化到本地 `.ql_sgcc_state.json`（权限 `600`），到期自动重登；
  - **首次新设备验证**：若首次运行触发 `4006`，脚本会自动发送短信验证码，15 分钟内将收到的 6 位验证码填入 **`SGCC_SMS`**（或对应账号 JSON 的 `sms` 字段）后手动再运行一次即可完成认证（之后删除 `SGCC_SMS` 即可）。
- **`SGCC_STATE_FILE`** / **`SGCC_PROXY`**（建议国内直连，境外代理易触发 `RK001` 风控）/ **`SGCC_RETRY`**（默认 `3`）/ **`SGCC_NOTIFY_TITLE`**（可选）。

## 通知推送说明

所有独立脚本会自动按以下顺序查找并发送通知（自动关闭青龙 `notify.py` 末尾的一言 `HITOKOTO`）：
1. 青龙内置 `notify.py` / `sendNotify.py`（自动搜索脚本上级目录、`/ql/data/scripts`、`/ql/scripts` 或 `QINGLONG_NOTIFY_DIR`）；
2. 若未找到青龙通知模块但配置了 `TG_BOT_TOKEN` 和 `TG_USER_ID`（可选 `TG_API_HOST`、`TG_PROXY`），自动直连 Telegram Bot 推送。

## Surge 一键抓包模块（直推青龙）

在 Surge 中直接安装合并模块（使用 `#!arguments` 只需填一次青龙地址、Client ID 和 Client Secret，全部 21 个 `xxx Get Cookie` 脚本共用；抓完后建议关闭模块；注：**网上国网**为账密自动登录，无需抓包）：

```text
https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/surge_ql_cookie.sgmodule
```

| 站点 | 对应青龙变量 | 推荐触发方式（开启模块与 MITM 后） |
| --- | --- | --- |
| V2EX | `V2EX_COOKIE` | Safari 登录刷新 `https://www.v2ex.com/mission/daily` 或首页（自动识别用户名按备注 `V2EX - <用户名>` 分条存多号，互不覆盖） |
| 爱奇艺 | `IQIYI_COOKIE` | 爱奇艺 App 进「我的 / VIP 会员中心」，或 Safari 登录打开 `https://m.iqiyi.com/` / `https://vip.iqiyi.com/` |
| 什么值得买 | `SMZDM_COOKIE` | 打开什么值得买 App 点「我的/签到」，或 Safari 打开 `https://m.smzdm.com/` |
| 恩山无线论坛 | `ENSHAN_COOKIE` | Safari 登录打开 `https://www.right.com.cn/forum/` |
| 途虎养车 | `TUHU_TOKEN` | 打开途虎养车 App 或微信小程序进「我的/积分中心」（App/小程序通用） |
| NGA | `NGA_COOKIE` | 打开 NGA 玩家社区 App 点「任务」，或 Safari 登录 `https://bbs.nga.cn/` |
| 吾爱破解 | `POJIE_COOKIE` | Safari 登录打开 `https://www.52pojie.cn/home.php?mod=task` |
| 哔哩哔哩 | `BILI_COOKIE` | B 站 App 点「我的 → 大会员」内嵌页，或 Safari 登录打开 `https://m.bilibili.com/` / `https://www.bilibili.com/` |
| WPS | `WPS_COOKIE` | Safari 登录打开 `https://account.wps.cn/` 或 `https://vip.wps.cn/`（或 WPS 会员中心/小程序） |
| 龙湖 | `LONGFOR_COOKIE` | 龙湖 App 点「日日签」(抓 `L0`) + 微信小程序「龙湖天街」点「日日签」(抓 `C2`)，自动合并 |
| MacKed | `MACKED_COOKIE` | Safari 登录打开 `https://macked.app/` 刷新首页或点一次签到（自动同步 Cookie + 匹配 UA） |
| NodeSeek | `NS_COOKIE` | Safari 登录打开 `https://www.nodeseek.com/board` 或首页（自动抓含 HttpOnly `session` 的完整 Cookie） |
| DeepFlood | `DF_COOKIE` | Safari 登录打开 `https://www.deepflood.com/board` 或首页（自动抓含 HttpOnly `session` 的完整 Cookie） |
| 奶昔论坛 | `NAIXI_COOKIE` | Safari 登录打开 `https://forum.naixi.net/k_misign-sign.html` 或首页（自动同步 Cookie + 匹配 UA） |
| 夸克网盘 | `QUARK_COOKIE` | 夸克 App 进「网盘 → 签到/领容量」（自动抓 `kps/sign/vcode`），或 Safari 登录打开 `https://pan.quark.cn/`（自动抓网页 Cookie） |
| 阿里云盘 | `ALIYUN_REFRESH_TOKEN` | Safari 打开 `https://www.alipan.com/` 退出后重新扫码/短信登录（或 App 退出重登 / 2 小时后自动刷新 token；网页也可直接控制台执行 `JSON.parse(localStorage.token).refresh_token` 获取） |
| 百度网盘 | `BAIDU_NETDISK_COOKIE` | 打开百度网盘 App 进「我的 → 每日签到/成长值任务」，或 Safari 登录 `https://pan.baidu.com/wap/svip/growth/task` |
| QQ 音乐 | `QQMUSIC_COOKIE` | 打开 QQ 音乐 App 进「我的 → 会员 → 每日签到」或「金币中心 → 每日签到」（自动附带 `refresh_key`） |
| 小米商城 | `MISHOP_COOKIE` | 打开小米商城 App 进「我的 → 每日签到」点一次签到 |
| 小米有品 | `YOUPIN_COOKIE` | 打开小米有品 App 进「我的 → 红包 / 签到有礼」停留 1 秒 |
| 天翼云盘 | `CLOUD189_COOKIE` | Safari 登录打开 `https://cloud.189.cn/` 再点开 `https://e.189.cn/`（抓 `SSON` 自动换长期 `refreshToken`，免关设备锁），或打开天翼云盘 App |

## 安全说明

- 所有脚本仅向对应站点官方域名发起请求，不向任何第三方服务外发 Cookie 或 Token。
- Cookie 均按目标站点域名绑定并拦截跨站重定向，异常日志自动脱敏不打印原始 URL 参数。
- 本地状态持久化文件（阿里云盘、天翼云盘、QQ 音乐、网上国网）默认以 `0600` 权限写入脚本同目录。
- 默认开启 HTTPS 证书校验（`verify=True`）；若你的代理环境使用自签证书，可按需设置全局 `INSECURE_TLS=true` 或单脚本 `<SITE>_INSECURE_TLS=true` 关闭校验。
