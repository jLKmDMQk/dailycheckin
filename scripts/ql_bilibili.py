#!/usr/bin/env python3
"""
new Env('哔哩哔哩每日签到');
cron: 0 5 0 * * *

独立版哔哩哔哩 (bilibili.com) 每日签到与任务脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. BILI_COOKIE (必填, 同时兼容 BILIBILI_COOKIE / BILI_COOKIES)
   - 单账号: 登录 https://www.bilibili.com/ 后从浏览器 Network 请求头复制完整 cookie 字符串
     (必须包含 SESSDATA 与 bili_jct, 建议包含 DedeUserID、buvid3、buvid4 与 b_nut)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 BILI_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "SESSDATA=...; bili_jct=...", "ua": "Mozilla/5.0 ...", "coin_num": 5, "silver2coin": false, "proxy": "http://127.0.0.1:7890"}]
2. BILI_TASKS (可选)
   - 逗号分隔启用任务, 默认 watch,share,coin,manga,vip (可追加 silver2coin)
   - watch: 观看视频心跳 (+5 经验)
   - share: 分享视频 (+5 经验)
   - coin: 视频投币 (配合 BILI_COIN_NUM 使用, 默认投 0 币避免误扣硬币)
   - manga: 哔哩哔哩漫画签到
   - vip: 大会员每日 +10 经验、月度权益领取 (B币券/会员购券/漫画福利) 与大积分签到 (非大会员自动跳过)
   - silver2coin: 银瓜子兑换硬币 (默认关闭, 可在此加入或设 BILI_SILVER2COIN=true)
3. BILI_COIN_NUM (可选)
   - 每日目标投币数 (0~5), 默认 0 (安全起见默认不自动投币, 设为 5 可每日拿满 50 经验)
4. BILI_COIN_KEEP (可选)
   - 保底保留硬币数, 默认 0 (硬币余额不高于该值时不投币)
5. BILI_SAVE_COINS_LV6 (可选)
   - Lv6 满级后自动停止投币, 默认 true (设为 false 强制投币)
6. BILI_SELECT_LIKE (可选)
   - 投币时是否同时点赞, 默认 false
7. BILI_UP_IDS (可选)
   - 优先投币的 UP 主 UID 列表 (逗号分隔, 自动使用 WBI 签名拉取其投稿)
8. BILI_SILVER2COIN (可选)
   - 设为 true 开启银瓜子换硬币
9. BILI_UA (可选)
   - 自定义 User-Agent (JSON 单账号 ua 字段优先, 建议与抓包浏览器保持一致)
10. BILI_ACCESS_KEY (可选, 同时兼容 BILIBILI_ACCESS_KEY)
   - B站 App 登录态 access_key (纯字符串或 Surge 抓包生成的 JSON 对象; 也可在 BILI_COOKIE JSON 中按账号填 access_key)
   - 配置后分享任务自动改走官方 App 接口 (app.bilibili.com/x/v2/view/share/complete), 可避开 Web 端 share/add -403 风控
11. BILI_PROXY / BILI_RETRY / BILI_NOTIFY_TITLE (可选)
   - 代理地址 / 网络重试次数 (默认 3) / 通知标题 (默认「哔哩哔哩每日签到」)
"""

import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import random
import re
import sys
import threading
import time
import uuid
from urllib.parse import quote, urlencode, urlparse

import requests
import urllib3


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def load_ql_notify():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    search_dirs = [
        os.getenv("QINGLONG_NOTIFY_DIR", "").strip(),
        script_dir,
        os.path.dirname(script_dir),
        os.path.dirname(os.path.dirname(script_dir)),
        "/ql/data/scripts",
        "/ql/scripts",
    ]
    seen = set()
    for folder in search_dirs:
        if not folder or folder in seen or not os.path.isdir(folder):
            continue
        seen.add(folder)
        for filename in ("notify.py", "sendNotify.py"):
            file_path = os.path.join(folder, filename)
            if not os.path.isfile(file_path):
                continue
            try:
                if folder not in sys.path:
                    sys.path.insert(0, folder)
                spec = importlib.util.spec_from_file_location("_ql_notify", file_path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if hasattr(module, "send"):
                    if isinstance(getattr(module, "push_config", None), dict):
                        module.push_config["HITOKOTO"] = False
                    return module.send, file_path
            except Exception as exc:
                print(f"加载青龙通知模块 {file_path} 失败: {exc}")
    try:
        module = importlib.import_module("notify")
        if hasattr(module, "send"):
            if isinstance(getattr(module, "push_config", None), dict):
                module.push_config["HITOKOTO"] = False
            return module.send, "notify"
    except ImportError:
        pass
    return None, ""


def _call_ql_notify(send_fn, title, content):
    thread_errors = []
    prev_hook = getattr(threading, "excepthook", None)

    def _capture_thread_exc(args):
        tname = getattr(getattr(args, "thread", None), "name", "") or "notify"
        ename = getattr(getattr(args, "exc_type", None), "__name__", "Exception")
        thread_errors.append(f"{tname}:{ename}")

    if prev_hook is not None:
        threading.excepthook = _capture_thread_exc
    try:
        send_fn(title, content)
    finally:
        if prev_hook is not None:
            threading.excepthook = prev_hook
    return thread_errors


def send_notification(title, content):
    notify_retry_delays = (3, 6, 12)
    send_fn, source = load_ql_notify()
    if send_fn is not None:
        for attempt in range(len(notify_retry_delays) + 1):
            thread_errors = []
            try:
                thread_errors = _call_ql_notify(send_fn, title, content)
            except Exception as exc:
                err_desc = type(exc).__name__
            else:
                if not thread_errors:
                    print(f"通知推送: 已通过 {source} 发送")
                    return
                err_desc = ", ".join(thread_errors)
            if attempt < len(notify_retry_delays):
                delay = notify_retry_delays[attempt]
                print(f"通知推送失败 ({source}, {err_desc})，{delay}s 后重试")
                time.sleep(delay)
                continue
            print(f"通知推送失败 ({source}): {err_desc}")
            if thread_errors:
                return

    tg_token = (os.getenv("TG_BOT_TOKEN") or "").strip()
    tg_user_id = (os.getenv("TG_USER_ID") or "").strip()
    if tg_token and tg_user_id:
        api_host = (os.getenv("TG_API_HOST") or "https://api.telegram.org").strip().rstrip("/")
        if not api_host.startswith(("http://", "https://")):
            api_host = f"https://{api_host}"
        tg_proxy = (os.getenv("TG_PROXY") or "").strip()
        proxies = {"http": tg_proxy, "https": tg_proxy} if tg_proxy else None
        for attempt in range(len(notify_retry_delays) + 1):
            try:
                resp = requests.post(
                    f"{api_host}/bot{tg_token}/sendMessage",
                    data={"chat_id": tg_user_id, "text": f"{title}\n\n{content}"},
                    proxies=proxies,
                    timeout=15,
                )
                resp.raise_for_status()
                print("通知推送: 已通过 Telegram Bot 发送")
                return
            except Exception as exc:
                if attempt < len(notify_retry_delays):
                    delay = notify_retry_delays[attempt]
                    print(f"Telegram 推送失败 ({type(exc).__name__})，{delay}s 后重试")
                    time.sleep(delay)
                    continue
                print(f"Telegram 推送失败: {type(exc).__name__}")
                return

    print("通知推送: 未找到青龙 notify.py 且未配置 TG_BOT_TOKEN/TG_USER_ID，跳过推送")



class BiliBiliCheckIn:
    HOME_URL = "https://www.bilibili.com/"
    NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
    SPI_URL = "https://api.bilibili.com/x/frontend/finger/spi"
    BILI_TICKET_URL = "https://api.bilibili.com/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket"
    BILI_TICKET_HMAC_KEY = "XgwSnGZ1p"
    BILI_TICKET_REFRESH_MARGIN = 1800
    REWARD_URL = "https://api.bilibili.com/x/member/web/exp/reward"
    COIN_TODAY_EXP_URL = "https://api.bilibili.com/x/web-interface/coin/today/exp"
    EXP_LOG_URL = "https://api.bilibili.com/x/member/web/exp/log?jsonp=jsonp"
    POPULAR_URL = "https://api.bilibili.com/x/web-interface/popular?ps=20&pn=1"
    RANKING_URL = "https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all"
    SPACE_WBI_ARC_URL = "https://api.bilibili.com/x/space/wbi/arc/search"
    VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
    HEARTBEAT_URL = "https://api.bilibili.com/x/click-interface/web/heartbeat"
    SHARE_ADD_URL = "https://api.bilibili.com/x/web-interface/share/add"
    COIN_ADD_URL = "https://api.bilibili.com/x/web-interface/coin/add"
    ARCHIVE_COINS_URL = "https://api.bilibili.com/x/web-interface/archive/coins"
    MANGA_CLOCKIN_URL = "https://manga.bilibili.com/twirp/activity.v1.Activity/ClockIn"
    MANGA_INFO_URL = "https://manga.bilibili.com/twirp/activity.v1.Activity/GetClockInInfo"
    MANGA_VIP_REWARD_URL = "https://manga.bilibili.com/twirp/user.v1.User/GetVipReward"
    VIP_EXP_ADD_URL = "https://api.bilibili.com/x/vip/experience/add"
    VIP_PRIVILEGE_MY_URL = "https://api.bilibili.com/x/vip/privilege/my"
    VIP_PRIVILEGE_RECEIVE_URL = "https://api.bilibili.com/x/vip/privilege/receive"
    VIP_POINT_SIGN_URL = "https://api.bilibili.com/pgc/activity/score/task/sign"
    LIVE_SILVER2COIN_URL = "https://api.live.bilibili.com/xlive/revenue/v1/wallet/silver2coin"
    LIVE_WALLET_URL = (
        "https://api.live.bilibili.com/xlive/revenue/v1/wallet/myWallet?need_bp=1&need_metal=1&platform=pc"
    )
    APP_SHARE_CLICK_URL = "https://app.bilibili.com/x/v2/view/share/click"
    APP_SHARE_COMPLETE_URL = "https://app.bilibili.com/x/v2/view/share/complete"
    APP_ACCOUNT_MINE_URL = "https://app.bilibili.com/x/v2/account/mine"

    DEFAULT_IOS_APPKEY = "27eb53fc9058f8c3"
    DEFAULT_ANDROID_APPKEY = "1d8b6e7d45233436"
    APP_SIGN_PROFILES = (
        (
            "27eb53fc9058f8c3",
            (
                "c2ed53a74eeefe3cf99fbd01d8c9c375",
                "iphone",
                "ios",
                "81500100",
                "bili-universal/81500100 CFNetwork/1496.0.7 Darwin/23.5.0",
            ),
        ),
        (
            "4ebafd7c4951b366",
            (
                "8cb98205e9b2ad3669aad0fce12a4c13",
                "iphone",
                "ios",
                "81500100",
                "bili-universal/81500100 CFNetwork/1496.0.7 Darwin/23.5.0",
            ),
        ),
        (
            "1d8b6e7d45233436",
            (
                "560c52ccd288fed045859ed18bffd973",
                "android",
                "android",
                "8150300",
                "Mozilla/5.0 BiliDroid/8.15.0 (bbcallen@gmail.com)",
            ),
        ),
        (
            "783bbb7264451d82",
            (
                "2653583c8873dea268ab9386918b1d65",
                "android",
                "android",
                "8150300",
                "Mozilla/5.0 BiliDroid/8.15.0 (bbcallen@gmail.com)",
            ),
        ),
    )

    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    )
    WBI_MIXIN_KEY_ENC_TAB = (
        46,
        47,
        18,
        2,
        53,
        8,
        23,
        32,
        15,
        50,
        10,
        31,
        58,
        3,
        45,
        35,
        27,
        43,
        5,
        49,
        33,
        9,
        42,
        19,
        29,
        28,
        14,
        39,
        12,
        38,
        41,
        13,
        37,
        48,
        7,
        16,
        24,
        55,
        40,
        61,
        26,
        17,
        0,
        1,
        60,
        51,
        30,
        4,
        22,
        25,
        54,
        21,
        56,
        59,
        6,
        63,
        57,
        62,
        11,
        36,
        20,
        34,
        44,
        52,
    )
    VIP_TYPE_PAIRS = ((0, "普通用户"), (1, "月度大会员"), (2, "年度大会员"))
    PRIVILEGE_TYPE_PAIRS = (
        (1, "B币券"),
        (2, "会员购优惠券"),
        (3, "漫画福利券"),
        (4, "会员购包邮券"),
        (5, "漫画商城券"),
    )
    DEFAULT_TASKS = ("watch", "share", "coin", "manga", "vip")
    VALID_TASKS = ("watch", "share", "coin", "manga", "vip", "silver2coin")
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    COIN_ABORT_CODES = (-101, -102, -104, -111, -403)
    COIN_SKIP_CODES = (-400, 10003, 34002, 34003, 34004, 34005)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        cookie,
        *,
        tasks=None,
        coin_num=0,
        coin_keep=0,
        save_coins_lv6=True,
        select_like=False,
        up_ids=None,
        ua="",
        app_auth=None,
        proxy="",
        max_retries=DEFAULT_RETRIES,
    ):
        self.cookie_dict = self.parse_cookie(cookie)
        self.session = requests.Session()
        for key, value in self.cookie_dict.items():
            self.session.cookies.set(key, value, domain=".bilibili.com", path="/")

        self.sessdata = self._get_cookie("SESSDATA")
        self.bili_jct = self._get_cookie("bili_jct")
        self.dede_user_id = self._get_cookie("DedeUserID")
        self.tasks = self._normalize_tasks(tasks)
        self.coin_num = max(0, min(5, self._to_int(coin_num, 0)))
        self.coin_keep = max(0, self._to_int(coin_keep, 0))
        self.save_coins_lv6 = bool(save_coins_lv6)
        self.select_like = bool(select_like)
        self.up_ids = self._normalize_up_ids(up_ids)
        self.ua = str(ua or "").strip() or self.USER_AGENT
        self.app_auth = self._parse_app_auth(app_auth)
        self.access_key = self.app_auth.get("access_key", "")
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))
        self._wbi_keys = ("", "")
        self._watched_seconds = {}
        self._app_session = None

        base_headers = {
            "User-Agent": self.ua,
            "Referer": "https://www.bilibili.com/",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-site",
        }
        base_headers.update(self._build_sec_ch_ua_headers(self.ua))
        self.session.headers.update(base_headers)
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def _parse_app_auth(raw):
        if not raw:
            return {}
        data = None
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str):
            text = raw.strip()
            if not text:
                return {}
            if text.startswith("{"):
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        data = parsed
                except json.JSONDecodeError:
                    data = None
            if data is None:
                return {"access_key": text}
        if not isinstance(data, dict):
            return {}
        access_key = str(data.get("access_key") or data.get("access_token") or "").strip()
        if not access_key:
            return {}
        out = {"access_key": access_key}
        for field in ("appkey", "mobi_app", "platform", "build", "buvid", "ua"):
            val = str(data.get(field) or "").strip()
            if val:
                out[field] = val
        return out

    @staticmethod
    def _build_sec_ch_ua_headers(ua):
        if not ua or "CriOS/" in ua:
            return {}
        chrome_match = re.search(r"(?:Chrome|Chromium)/(\d+)\.", ua)
        if not chrome_match:
            return {}
        chrome_major = chrome_match.group(1)
        edge_match = re.search(r"Edg/(\d+)\.", ua)
        if edge_match:
            edge_major = edge_match.group(1)
            sec_ch_ua = f'"Chromium";v="{chrome_major}", "Microsoft Edge";v="{edge_major}", "Not?A_Brand";v="99"'
        else:
            sec_ch_ua = f'"Google Chrome";v="{chrome_major}", "Chromium";v="{chrome_major}", "Not?A_Brand";v="24"'
        is_mobile = "Mobile" in ua or "Android" in ua
        if "Windows" in ua:
            platform = "Windows"
        elif "Macintosh" in ua or "Mac OS X" in ua:
            platform = "macOS"
        elif "Android" in ua:
            platform = "Android"
        elif "CrOS" in ua:
            platform = "Chrome OS"
        elif "Linux" in ua:
            platform = "Linux"
        else:
            platform = "Unknown"
        return {
            "Sec-Ch-Ua": sec_ch_ua,
            "Sec-Ch-Ua-Mobile": "?1" if is_mobile else "?0",
            "Sec-Ch-Ua-Platform": f'"{platform}"',
        }

    @staticmethod
    def _get_jar_cookie(jar, name):
        if jar is None:
            return ""
        lower = name.lower()
        if isinstance(jar, dict):
            exact = jar.get(name)
            if exact:
                return str(exact)
            for key, value in jar.items():
                if str(key).lower() == lower and value:
                    return str(value)
            return ""
        ci_match = ""
        for cookie in jar:
            if not cookie.value:
                continue
            if cookie.name == name:
                return str(cookie.value)
            if not ci_match and cookie.name.lower() == lower:
                ci_match = str(cookie.value)
        return ci_match

    def _get_cookie(self, name):
        exact = self.cookie_dict.get(name)
        if exact:
            return str(exact)
        lower = name.lower()
        for key, value in self.cookie_dict.items():
            if key.lower() == lower and value:
                return str(value)
        if hasattr(self, "session"):
            return self._get_jar_cookie(self.session.cookies, name)
        return ""

    def _set_cookie(self, name, value, *, overwrite=True):
        val = str(value or "").strip()
        if not val:
            return
        if not overwrite and self._get_cookie(name):
            return
        lower = name.lower()
        for cookie in list(self.session.cookies):
            if cookie.name.lower() == lower:
                self.session.cookies.clear(cookie.domain, cookie.path, cookie.name)
        self.session.cookies.set(name, val, domain=".bilibili.com", path="/")
        existing_key = next((k for k in self.cookie_dict if k.lower() == lower), None)
        if existing_key and existing_key != name:
            del self.cookie_dict[existing_key]
        self.cookie_dict[name] = val

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        raw = re.sub(r"[\r\n]+", "; ", raw)
        cookies = {}
        for chunk in raw.split(";"):
            item = chunk.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key:
                continue
            try:
                key.encode("latin-1")
            except UnicodeEncodeError:
                continue
            try:
                value.encode("latin-1")
            except UnicodeEncodeError:
                value = quote(value, safe="%&=+-._~/:,@")
            cookies[key] = value
        return cookies

    @classmethod
    def _normalize_tasks(cls, tasks):
        if not tasks:
            return cls.DEFAULT_TASKS
        raw = re.split(r"[,;\s]+", tasks.strip()) if isinstance(tasks, str) else list(tasks)
        result = []
        for item in raw:
            name = str(item).strip().lower()
            if name in cls.VALID_TASKS and name not in result:
                result.append(name)
        return tuple(result) if result else cls.DEFAULT_TASKS

    @staticmethod
    def _normalize_up_ids(up_ids):
        if not up_ids:
            return ()
        raw = re.split(r"[,;\s]+", str(up_ids).strip()) if isinstance(up_ids, str) else list(up_ids)
        return tuple(item.strip() for item in raw if str(item).strip().isdigit())

    @staticmethod
    def _to_int(value, default=0):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _format_error(exc, retries=0):
        suffix = f" (已重试 {retries} 次)" if retries > 0 else ""
        text = str(exc)
        if isinstance(exc, requests.exceptions.ProxyError):
            return f"代理连接失败{suffix}"
        if isinstance(exc, requests.exceptions.SSLError):
            return f"SSL/TLS 握手失败{suffix}"
        if isinstance(exc, requests.exceptions.Timeout):
            return f"请求超时{suffix}"
        if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
            return f"连接被远端关闭{suffix}"
        if isinstance(exc, requests.exceptions.ConnectionError):
            return f"网络连接失败{suffix}"
        return f"{type(exc).__name__}{suffix}"

    def _request_json(self, method, url, *, session=None, **kwargs):
        client = session or self.session
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("BILI_INSECURE_TLS"))
        kwargs.setdefault("allow_redirects", False)
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = client.request(method, url, **kwargs)
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    client.close()
                    time.sleep(delay)
                    continue
                if resp.status_code == 412:
                    return None, "触发 B站风控拦截 (HTTP 412)，请补充完整 Cookie (含 buvid3) 或更换网络环境"
                try:
                    data = resp.json()
                except ValueError:
                    return None, f"非 JSON 响应 (HTTP {resp.status_code})"
                if isinstance(data, dict):
                    return data, ""
                return None, f"响应格式异常 (HTTP {resp.status_code})"
            except retryable as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    client.close()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def _ensure_buvid(self):
        has_buvid3 = bool(self._get_cookie("buvid3"))
        has_buvid4 = bool(self._get_cookie("buvid4"))
        if not has_buvid3 or not has_buvid4:
            data, err = self._request_json("GET", self.SPI_URL)
            if not err and data and data.get("code") == 0:
                spi = data.get("data") or {}
                if not has_buvid3 and spi.get("b_3"):
                    self._set_cookie("buvid3", str(spi["b_3"]), overwrite=False)
                if not has_buvid4 and spi.get("b_4"):
                    self._set_cookie("buvid4", str(spi["b_4"]), overwrite=False)

        if not self._get_cookie("b_nut") or not self._get_cookie("buvid3"):
            pinned = {k: self._get_cookie(k) for k in ("buvid3", "buvid4", "b_nut") if self._get_cookie(k)}
            try:
                resp = self.session.get(
                    self.HOME_URL,
                    headers={
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Referer": None,
                        "Sec-Fetch-Dest": "document",
                        "Sec-Fetch-Mode": "navigate",
                        "Sec-Fetch-Site": "none",
                    },
                    timeout=self.TIMEOUT,
                    verify=resolve_tls_verify("BILI_INSECURE_TLS"),
                    allow_redirects=False,
                )
            except requests.RequestException:
                resp = None
            for key in ("buvid3", "buvid4", "b_nut"):
                if key in pinned:
                    self._set_cookie(key, pinned[key], overwrite=True)
                elif resp is not None:
                    val = self._get_jar_cookie(resp.cookies, key) or self._get_jar_cookie(self.session.cookies, key)
                    if val:
                        self._set_cookie(key, str(val), overwrite=True)

    def _ensure_b_lsid(self):
        if self._get_cookie("b_lsid"):
            return
        prefix = "".join(random.choices("0123456789ABCDEF", k=8))
        ts_hex = f"{int(time.time() * 1000):X}"
        self._set_cookie("b_lsid", f"{prefix}_{ts_hex}", overwrite=False)

    @classmethod
    def _sign_bili_ticket(cls, ts):
        return hmac.new(
            cls.BILI_TICKET_HMAC_KEY.encode("utf-8"),
            f"ts{ts}".encode(),
            hashlib.sha256,
        ).hexdigest()

    def _ensure_bili_ticket(self):
        ticket = self._get_cookie("bili_ticket")
        expires_raw = self._get_cookie("bili_ticket_expires")
        if ticket:
            if not expires_raw:
                return
            expires_ts = self._to_int(expires_raw, 0)
            if expires_ts - int(time.time()) >= self.BILI_TICKET_REFRESH_MARGIN:
                return

        ts = int(time.time())
        params = {
            "key_id": "ec02",
            "hexsign": self._sign_bili_ticket(ts),
            "context[ts]": str(ts),
            "csrf": self.bili_jct,
        }
        headers = {
            "Referer": "https://www.bilibili.com/",
            "Origin": "https://www.bilibili.com",
        }
        data, err = self._request_json("POST", self.BILI_TICKET_URL, params=params, headers=headers)
        if err or not data or data.get("code") != 0:
            return
        ticket_data = data.get("data") or {}
        new_ticket = str(ticket_data.get("ticket") or "").strip()
        if not new_ticket:
            return
        created_at = self._to_int(ticket_data.get("created_at"), ts)
        ttl = self._to_int(ticket_data.get("ttl"), 259200)
        self._set_cookie("bili_ticket", new_ticket, overwrite=True)
        self._set_cookie("bili_ticket_expires", str(created_at + ttl), overwrite=True)

    @classmethod
    def _extract_wbi_key(cls, url):
        name = str(url or "").rsplit("/", 1)[-1]
        return name.split(".", 1)[0]

    def _sign_wbi(self, params):
        img_key, sub_key = self._wbi_keys
        if not (img_key and sub_key):
            return dict(params)
        raw = img_key + sub_key
        mixin_key = "".join(raw[idx] for idx in self.WBI_MIXIN_KEY_ENC_TAB if idx < len(raw))[:32]
        signed = {
            k: "".join(ch for ch in str(v) if ch not in "!'()*")
            for k, v in sorted({**params, "wts": str(int(time.time()))}.items())
        }
        query = urlencode(signed)
        signed["w_rid"] = hashlib.md5(f"{query}{mixin_key}".encode()).hexdigest()
        return signed

    def get_nav(self):
        data, err = self._request_json("GET", self.NAV_URL)
        if err:
            return None, err
        info = data.get("data") or {}
        wbi = info.get("wbi_img") or {}
        self._wbi_keys = (self._extract_wbi_key(wbi.get("img_url")), self._extract_wbi_key(wbi.get("sub_url")))
        if data.get("code") != 0 or not info.get("isLogin"):
            return None, "Cookie 已失效或未登录，请重新获取 SESSDATA 和 bili_jct"
        level_info = info.get("level_info") or {}
        return {
            "uname": str(info.get("uname") or "").strip(),
            "uid": info.get("mid"),
            "coin": float(info.get("money") or 0),
            "vip_type": self._to_int(info.get("vipType"), 0),
            "vip_status": self._to_int(info.get("vipStatus"), 0),
            "level": self._to_int(level_info.get("current_level"), 0),
            "current_exp": self._to_int(level_info.get("current_exp"), 0),
            "next_exp": level_info.get("next_exp"),
        }, ""

    def get_reward_status(self):
        status = {"login": True, "watch": False, "share": False, "coins_exp": 0}
        data, err = self._request_json("GET", self.REWARD_URL, headers={"Referer": "https://account.bilibili.com/"})
        if not err and data and data.get("code") == 0 and isinstance(data.get("data"), dict):
            d = data["data"]
            status["login"] = bool(d.get("login", True))
            status["watch"] = bool(d.get("watch", False))
            status["share"] = bool(d.get("share", False))
            status["coins_exp"] = self._to_int(d.get("coins", 0), 0)
            return status

        coin_data, coin_err = self._request_json("GET", self.COIN_TODAY_EXP_URL)
        if not coin_err and coin_data and coin_data.get("code") == 0:
            status["coins_exp"] = self._to_int(coin_data.get("data"), 0)

        exp_logs = self.get_today_exp_logs()
        for item in exp_logs:
            reason = str(item.get("reason") or "")
            if "观看" in reason:
                status["watch"] = True
            elif "分享" in reason:
                status["share"] = True
        return status

    def get_today_exp_logs(self):
        data, err = self._request_json("GET", self.EXP_LOG_URL)
        if err or not data or data.get("code") != 0:
            return []
        entries = (data.get("data") or {}).get("list") or []
        today = time.strftime("%Y-%m-%d", time.localtime())
        return [item for item in entries if isinstance(item, dict) and str(item.get("time", "")).startswith(today)]

    def fetch_candidate_videos(self):
        videos = []
        for up_id in self.up_ids:
            params = self._sign_wbi(
                {
                    "mid": up_id,
                    "ps": 15,
                    "pn": 1,
                    "tid": 0,
                    "keyword": "",
                    "order": "pubdate",
                    "platform": "web",
                    "web_location": "1550101",
                }
            )
            data, err = self._request_json(
                "GET",
                self.SPACE_WBI_ARC_URL,
                params=params,
                headers={
                    "Referer": f"https://space.bilibili.com/{up_id}/video",
                    "Origin": "https://space.bilibili.com",
                },
            )
            if not err and data and data.get("code") == 0:
                vlist = ((data.get("data") or {}).get("list") or {}).get("vlist") or []
                for item in vlist:
                    if item.get("aid"):
                        videos.append(
                            {
                                "aid": item["aid"],
                                "bvid": item.get("bvid", ""),
                                "cid": item.get("cid", 0),
                                "title": str(item.get("title") or "").strip(),
                                "duration": 180,
                                "copyright": 1,
                            }
                        )

        for url in (self.POPULAR_URL, self.RANKING_URL):
            data, err = self._request_json("GET", url)
            if err or not data or data.get("code") != 0:
                continue
            items = (data.get("data") or {}).get("list") or []
            for item in items:
                if item.get("aid"):
                    videos.append(
                        {
                            "aid": item["aid"],
                            "bvid": item.get("bvid", ""),
                            "cid": item.get("cid", 0),
                            "title": str(item.get("title") or "").strip(),
                            "duration": self._to_int(item.get("duration"), 120) or 120,
                            "copyright": self._to_int(item.get("copyright"), 1),
                        }
                    )
            if videos:
                break
        return videos

    def do_watch(self, video, already_done=False):
        if already_done:
            return "今日已完成"
        if not video:
            return "失败 (未获取到候选视频)"
        played = random.randint(15, max(15, min(video["duration"], 300)))
        payload = {
            "aid": str(video["aid"]),
            "cid": str(video.get("cid") or 0),
            "bvid": video.get("bvid", ""),
            "csrf": self.bili_jct,
            "played_time": str(played),
            "real_played_time": str(played),
            "realtime": str(video["duration"]),
            "start_ts": str(int(time.time()) - played),
            "type": "3",
            "dt": "2",
            "play_type": "1",
        }
        headers = {
            "Referer": f"https://www.bilibili.com/video/{video.get('bvid', '')}/",
            "Origin": "https://www.bilibili.com",
        }
        data, err = self._request_json("POST", self.HEARTBEAT_URL, data=payload, headers=headers)
        if err:
            return f"失败 ({err})"
        if data.get("code") == 0:
            self._watched_seconds[video["aid"]] = played
            return f"观看《{video['title'][:24]}》成功 ({played}s)"
        return f"失败 ({data.get('message') or data.get('code')})"

    @staticmethod
    def _sign_app_params(params, appsec):
        clean = {str(k): "" if v is None else str(v) for k, v in params.items() if k != "sign"}
        query = urlencode(sorted(clean.items()))
        clean["sign"] = hashlib.md5(f"{query}{appsec}".encode()).hexdigest()
        return clean

    def _resolve_app_profile(self):
        profiles = dict(self.APP_SIGN_PROFILES)
        raw_appkey = self.app_auth.get("appkey", "")
        raw_platform = self.app_auth.get("platform", "").lower()
        raw_mobi_app = self.app_auth.get("mobi_app", "").lower()
        if raw_appkey in profiles:
            appkey = raw_appkey
        elif "android" in raw_platform or "android" in raw_mobi_app:
            appkey = self.DEFAULT_ANDROID_APPKEY
        else:
            appkey = self.DEFAULT_IOS_APPKEY
        appsec, def_mobi_app, def_platform, def_build, def_ua = profiles[appkey]
        mobi_app = self.app_auth.get("mobi_app") or def_mobi_app
        platform = self.app_auth.get("platform") or def_platform
        build = self.app_auth.get("build") or def_build
        app_ua = self.app_auth.get("ua") or def_ua
        buvid = self.app_auth.get("buvid") or self._get_cookie("buvid3")
        return {
            "appkey": appkey,
            "appsec": appsec,
            "mobi_app": mobi_app,
            "platform": platform,
            "build": build,
            "ua": app_ua,
            "buvid": buvid,
        }

    def _get_app_session(self, profile):
        if self._app_session is None:
            sess = requests.Session()
            headers = {
                "User-Agent": profile["ua"],
                "APP-KEY": profile["mobi_app"],
                "env": "prod",
                "Accept": "*/*",
                "Accept-Language": "zh-Hans-CN;q=1.0",
            }
            if profile["buvid"]:
                headers["Buvid"] = profile["buvid"]
            sess.headers.update(headers)
            if self.proxy:
                sess.proxies.update({"http": self.proxy, "https": self.proxy})
            self._app_session = sess
        return self._app_session

    def _verify_app_access_key(self, profile):
        params = self._sign_app_params(
            {
                "access_key": self.access_key,
                "appkey": profile["appkey"],
                "build": profile["build"],
                "mobi_app": profile["mobi_app"],
                "platform": profile["platform"],
                "ts": int(time.time()),
            },
            profile["appsec"],
        )
        data, err = self._request_json(
            "GET",
            self.APP_ACCOUNT_MINE_URL,
            session=self._get_app_session(profile),
            params=params,
        )
        if err or not data:
            return None, err
        if data.get("code") != 0:
            return 0, str(data.get("message") or data.get("code"))
        return self._to_int((data.get("data") or {}).get("mid"), 0), ""

    def _do_share_app(self, video):
        profile = self._resolve_app_profile()
        app_session = self._get_app_session(profile)
        is_ios = profile["platform"].lower() == "ios" or "iphone" in profile["mobi_app"].lower()
        trace_id = uuid.uuid4().hex.upper() if is_ios else uuid.uuid4().hex
        base_payload = {
            "access_key": self.access_key,
            "appkey": profile["appkey"],
            "build": profile["build"],
            "c_locale": "zh_CN",
            "from": "7",
            "from_spmid": "tm.recommend.0.0",
            "mobi_app": profile["mobi_app"],
            "oid": str(video["aid"]),
            "platform": profile["platform"],
            "s_locale": "zh-Hans_CN" if is_ios else "zh_CN",
            "share_channel": "qq",
            "share_trace_id": trace_id,
            "spmid": "main.ugc-video-detail.0.0",
            "type": "av",
        }
        if is_ios:
            base_payload["actionKey"] = "appkey"
            base_payload["device"] = "phone"

        click_payload = self._sign_app_params({**base_payload, "ts": int(time.time())}, profile["appsec"])
        try:
            self._request_json("POST", self.APP_SHARE_CLICK_URL, session=app_session, data=click_payload)
        except Exception:
            pass
        time.sleep(random.uniform(0.8, 1.8))

        complete_payload = self._sign_app_params({**base_payload, "ts": int(time.time())}, profile["appsec"])
        data, err = self._request_json("POST", self.APP_SHARE_COMPLETE_URL, session=app_session, data=complete_payload)
        if err:
            return f"失败 (App通道: {err})"
        code = data.get("code")
        msg = str(data.get("message") or "").strip()
        if code == -403:
            return f"跳过 (App通道分享风控 -403: {msg or '账号异常'}，本次不重试，不影响其他任务)"
        if code != 0:
            return f"失败 (App通道: {msg or code})"

        time.sleep(1.0)
        if self.get_reward_status().get("share"):
            return f"分享《{video['title'][:24]}》成功 (App通道，+5经验已确认)"
        mid, _ = self._verify_app_access_key(profile)
        if mid == 0:
            return "失败 (App通道 access_key 已失效或无效，请重新打开 B站 App 抓包更新 BILI_ACCESS_KEY)"
        return f"已提交《{video['title'][:24]}》 (App通道返回成功，奖励状态暂未刷新，请核对今日经验)"

    def do_share(self, video, already_done=False):
        if already_done:
            return "今日已完成"
        if not video:
            return "失败 (未获取到候选视频)"
        if self.access_key:
            return self._do_share_app(video)

        video_referer = f"https://www.bilibili.com/video/{video.get('bvid', '')}/"
        try:
            self._request_json(
                "GET",
                self.VIEW_URL,
                params={"aid": str(video["aid"])},
                headers={"Referer": video_referer},
            )
        except Exception:
            pass
        time.sleep(random.uniform(2.0, 4.5))

        watched_sec = self._watched_seconds.get(video["aid"])
        ramval = watched_sec if watched_sec else random.randint(5, 25)
        payload = {
            "aid": str(video["aid"]),
            "csrf": self.bili_jct,
            "eab_x": "1",
            "ramval": str(ramval),
            "source": "web_normal",
            "ga": "1",
        }
        headers = {
            "Referer": video_referer,
            "Origin": "https://www.bilibili.com",
        }
        data, err = self._request_json("POST", self.SHARE_ADD_URL, data=payload, headers=headers)
        if err:
            return f"失败 ({err})"
        code = data.get("code")
        if code == 0:
            result = f"分享《{video['title'][:24]}》成功"
        elif code == -403:
            msg = str(data.get("message") or "").strip()
            err_tag = f"-403: {msg}" if msg else "-403"
            missing = [
                k
                for k in ("_uuid", "buvid3", "buvid4", "b_nut", "bili_ticket", "b_lsid")
                if not self._get_cookie(k)
            ]
            if missing:
                result = (
                    f"跳过 (分享风控 {err_tag}，Cookie 缺少 {'/'.join(missing)}，"
                    "建议从桌面浏览器固定抓取完整 Cookie 或配置 BILI_ACCESS_KEY 改走 App 分享)"
                )
            else:
                result = (
                    f"跳过 (触发 B站账号/IP/设备画像级分享风控 {err_tag}，本次不重试，"
                    "建议配置 BILI_ACCESS_KEY 改走 App 分享，或检查随机化定时与家宽 IP，不影响其他任务)"
                )
        else:
            result = f"失败 ({data.get('message') or code})"
        return result

    def _get_video_donated_coins(self, aid):
        data, err = self._request_json("GET", self.ARCHIVE_COINS_URL, params={"aid": str(aid)})
        if err or not data or data.get("code") != 0:
            return 0
        return self._to_int((data.get("data") or {}).get("multiply"), 0)

    def do_coin(self, nav_info, already_coins_exp, videos):
        if self.coin_num <= 0:
            return "未开启 (BILI_COIN_NUM=0)"
        if self.save_coins_lv6 and nav_info["level"] >= 6:
            return "已满级 (Lv6 自动跳过投币)"

        already_coins = already_coins_exp // 10
        need = self.coin_num - already_coins
        if need <= 0:
            return f"今日已达标 ({already_coins}/{self.coin_num} 币)"

        available = int(nav_info["coin"]) - self.coin_keep
        if available <= 0:
            return f"硬币不足 (当前 {nav_info['coin']:.1f}，保底 {self.coin_keep})"

        target_now = min(need, available)
        added = 0
        abort_reason = ""
        for video in videos:
            if added >= target_now:
                break
            max_for_video = 2 if video.get("copyright", 1) == 1 else 1
            if self._get_video_donated_coins(video["aid"]) >= max_for_video:
                continue
            payload = {
                "aid": str(video["aid"]),
                "multiply": "1",
                "select_like": "1" if self.select_like else "0",
                "cross_domain": "true",
                "csrf": self.bili_jct,
                "source": "web_normal",
            }
            headers = {
                "Referer": f"https://www.bilibili.com/video/{video.get('bvid', '')}/",
                "Origin": "https://www.bilibili.com",
            }
            data, err = self._request_json("POST", self.COIN_ADD_URL, data=payload, headers=headers)
            if err:
                abort_reason = err
                break
            code = data.get("code")
            if code == 0:
                added += 1
                time.sleep(1)
            elif code in self.COIN_SKIP_CODES:
                continue
            elif code in self.COIN_ABORT_CODES:
                abort_reason = str(data.get("message") or f"code={code}")
                break
            else:
                abort_reason = str(data.get("message") or f"code={code}")
                break

        total_today = already_coins + added
        summary = f"本次投 {added} 币，今日累计 {total_today}/{self.coin_num} 币"
        return f"{summary} ({abort_reason})" if abort_reason else summary

    def do_manga_sign(self):
        manga_headers = {
            "Referer": "https://manga.bilibili.com/",
            "Origin": "https://manga.bilibili.com",
            "Sec-Fetch-Site": "same-origin",
        }
        data, err = self._request_json(
            "POST", self.MANGA_CLOCKIN_URL, data={"platform": "android"}, headers=manga_headers
        )
        if err:
            return f"失败 ({err})"
        msg = str(data.get("msg") or "")
        if data.get("code") == 0:
            status = "签到成功"
        elif "duplicate" in msg.lower() or "已签" in msg:
            status = "今日已签到"
        else:
            return f"失败 ({msg or data.get('code')})"

        info_data, info_err = self._request_json("POST", self.MANGA_INFO_URL, data={}, headers=manga_headers)
        if not info_err and info_data and info_data.get("code") == 0:
            days = (info_data.get("data") or {}).get("day_count")
            if days is not None:
                return f"{status} (累计 {days} 天)"
        return status

    def do_vip_tasks(self, nav_info):
        if nav_info["vip_status"] != 1:
            return "非有效大会员，跳过"

        notes = []
        main_origin = {"Origin": "https://www.bilibili.com"}
        exp_data, exp_err = self._request_json(
            "POST", self.VIP_EXP_ADD_URL, data={"csrf": self.bili_jct}, headers=main_origin
        )
        if exp_err:
            notes.append(f"每日经验: {exp_err}")
        elif exp_data.get("code") == 0:
            notes.append("每日经验 +10")
        else:
            exp_msg = str(exp_data.get("message") or "")
            if "已领取" in exp_msg or "已经" in exp_msg or exp_data.get("code") in (69198, 235008):
                notes.append("每日经验已领")
            elif exp_msg:
                notes.append(f"每日经验: {exp_msg}")

        priv_data, priv_err = self._request_json("GET", self.VIP_PRIVILEGE_MY_URL)
        if not priv_err and priv_data and priv_data.get("code") == 0:
            claimed = []
            for item in (priv_data.get("data") or {}).get("list") or []:
                if item.get("state") == 0 and item.get("type"):
                    ptype = item["type"]
                    r_data, r_err = self._request_json(
                        "POST",
                        self.VIP_PRIVILEGE_RECEIVE_URL,
                        data={"type": str(ptype), "csrf": self.bili_jct},
                        headers=main_origin,
                    )
                    if not r_err and r_data and r_data.get("code") == 0:
                        claimed.append(dict(self.PRIVILEGE_TYPE_PAIRS).get(ptype, f"权益#{ptype}"))
                    time.sleep(0.5)
            if claimed:
                notes.append(f"领取权益: {'、'.join(claimed)}")

        manga_headers = {
            "Referer": "https://manga.bilibili.com/",
            "Origin": "https://manga.bilibili.com",
            "Sec-Fetch-Site": "same-origin",
        }
        manga_vip, manga_err = self._request_json(
            "POST", self.MANGA_VIP_REWARD_URL, json={"reason_id": 1}, headers=manga_headers
        )
        if not manga_err and manga_vip and manga_vip.get("code") == 0:
            amount = (manga_vip.get("data") or {}).get("amount")
            notes.append(f"漫画月福利 +{amount}" if amount else "漫画月福利已领")

        pt_data, pt_err = self._request_json(
            "POST",
            self.VIP_POINT_SIGN_URL,
            data={"csrf": self.bili_jct},
            headers={
                "Referer": "https://big.bilibili.com/mobile/bigPoint/task",
                "Origin": "https://big.bilibili.com",
            },
        )
        if not pt_err and pt_data:
            if pt_data.get("code") == 0:
                notes.append("大积分签到成功")
            elif "已" in str(pt_data.get("message") or ""):
                notes.append("大积分今日已签")

        return "；".join(notes) if notes else "今日权益已全部领取"

    def do_silver2coin(self):
        headers = {"Referer": "https://link.bilibili.com/", "Origin": "https://link.bilibili.com"}
        data, err = self._request_json(
            "POST",
            self.LIVE_SILVER2COIN_URL,
            data={"csrf": self.bili_jct, "csrf_token": self.bili_jct},
            headers=headers,
        )
        if err:
            return f"失败 ({err})"
        if data.get("code") == 0:
            return str(data.get("message") or "兑换成功 (+1 硬币)")
        return str(data.get("message") or f"code={data.get('code')}")

    def fetch_live_wallet(self):
        data, err = self._request_json("GET", self.LIVE_WALLET_URL)
        if err or not data or data.get("code") != 0:
            return None
        d = data.get("data") or {}
        if "silver" in d or "gold" in d:
            return {"silver": d.get("silver", 0), "gold": d.get("gold", 0)}
        return None

    def _build_level_text(self, nav_info, today_exp):
        level = nav_info["level"]
        curr = nav_info["current_exp"]
        nxt = nav_info["next_exp"]
        if level >= 6 or not str(nxt).isdigit():
            return f"Lv{level} ({curr}，已满级)"
        remain = max(0, int(nxt) - curr)
        daily_rate = today_exp if today_exp > 0 else 15
        days = (remain + daily_rate - 1) // daily_rate
        return f"Lv{level} ({curr}/{nxt}，按当前速率约 {days} 天升级)"

    def run(self):
        if not self.cookie_dict or not self.sessdata:
            return "签到失败: Cookie 缺少 SESSDATA，请登录 B站后复制完整 Cookie"
        if not self.bili_jct:
            return "签到失败: Cookie 缺少 bili_jct (CSRF Token)，请复制完整 Cookie"

        self._ensure_buvid()
        self._ensure_b_lsid()
        self._ensure_bili_ticket()
        nav_info, nav_err = self.get_nav()
        if nav_err:
            return f"签到失败: {nav_err}"

        reward = self.get_reward_status()
        videos = self.fetch_candidate_videos() if any(t in self.tasks for t in ("watch", "share", "coin")) else []
        picked = random.choice(videos) if videos else None

        vip_label = dict(self.VIP_TYPE_PAIRS).get(nav_info["vip_type"], "普通用户")
        if nav_info["vip_status"] != 1:
            vip_label = "普通用户"

        rows = [("账号信息", f"{nav_info['uname']} (UID: {nav_info['uid']} | {vip_label})")]

        if "watch" in self.tasks:
            rows.append(("观看视频", self.do_watch(picked, already_done=reward["watch"])))
        if "share" in self.tasks:
            rows.append(("分享视频", self.do_share(picked, already_done=reward["share"])))
        if "coin" in self.tasks:
            rows.append(("投币任务", self.do_coin(nav_info, reward["coins_exp"], videos)))
        if "manga" in self.tasks:
            rows.append(("漫画签到", self.do_manga_sign()))
        if "vip" in self.tasks:
            rows.append(("大会员任务", self.do_vip_tasks(nav_info)))
        if "silver2coin" in self.tasks:
            rows.append(("银瓜子换币", self.do_silver2coin()))

        new_nav, _ = self.get_nav()
        final_nav = new_nav or nav_info
        today_logs = self.get_today_exp_logs()
        today_exp = sum(self._to_int(item.get("delta"), 0) for item in today_logs)

        rows.append(("等级经验", self._build_level_text(final_nav, today_exp)))
        if today_exp > 0:
            rows.append(("今日经验", f"+{today_exp}"))
        rows.append(("硬币余额", f"{final_nav['coin']:.1f}"))

        wallet = self.fetch_live_wallet()
        if wallet is not None:
            rows.append(("直播钱包", f"银瓜子 {wallet['silver']}，金瓜子 {wallet['gold']}"))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_bool(val, default=False):
    if val is None or str(val).strip() == "":
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def parse_max_retries():
    raw = (os.getenv("BILI_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return BiliBiliCheckIn.DEFAULT_RETRIES


def _parse_app_auth_list(raw):
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [item for item in parsed if item]
        except json.JSONDecodeError:
            pass
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return [parsed]
        except json.JSONDecodeError:
            pass
    parts = text.splitlines() if "\n" in text else text.split("&")
    return [p.strip() for p in parts if p.strip()]


def load_accounts():
    raw = (
        os.getenv("BILI_COOKIE")
        or os.getenv("bili_cookie")
        or os.getenv("BILIBILI_COOKIE")
        or os.getenv("BILI_COOKIES")
        or os.getenv("BILIBILI_COOKIES")
        or ""
    ).strip()
    default_ua = (os.getenv("BILI_UA") or os.getenv("bili_ua") or "").strip()
    default_app_auths = _parse_app_auth_list(
        os.getenv("BILI_ACCESS_KEY") or os.getenv("bili_access_key") or os.getenv("BILIBILI_ACCESS_KEY") or ""
    )
    default_proxy = (os.getenv("BILI_PROXY") or os.getenv("bili_proxy") or "").strip()
    default_tasks = (os.getenv("BILI_TASKS") or os.getenv("bili_tasks") or "").strip()
    default_coin_num = BiliBiliCheckIn._to_int(os.getenv("BILI_COIN_NUM"), 0)
    default_coin_keep = BiliBiliCheckIn._to_int(os.getenv("BILI_COIN_KEEP"), 0)
    default_save_lv6 = parse_bool(os.getenv("BILI_SAVE_COINS_LV6"), True)
    default_select_like = parse_bool(os.getenv("BILI_SELECT_LIKE"), False)
    default_up_ids = (os.getenv("BILI_UP_IDS") or "").strip()
    default_s2c = parse_bool(os.getenv("BILI_SILVER2COIN"), False)
    if not raw:
        return []

    def _apply_s2c(tasks_val, s2c_flag):
        t_list = list(BiliBiliCheckIn._normalize_tasks(tasks_val))
        if s2c_flag and "silver2coin" not in t_list:
            t_list.append("silver2coin")
        return t_list

    def _attach_default_app_auth(items):
        if not default_app_auths:
            return items
        for idx, acc in enumerate(items):
            if acc.get("app_auth"):
                continue
            if len(items) == 1:
                acc["app_auth"] = default_app_auths[0]
            elif len(default_app_auths) > 1 and idx < len(default_app_auths):
                acc["app_auth"] = default_app_auths[idx]
        return items

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("BILIBILI") or data.get("BILI") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie", "")).strip()
                    s2c = parse_bool(item.get("silver2coin"), default_s2c)
                    item_app_auth = item.get("app_auth") or item.get("access_key") or ""
                    accounts.append(
                        {
                            "cookie": cookie,
                            "ua": str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua,
                            "app_auth": item_app_auth,
                            "proxy": str(item.get("proxy", "")).strip() or default_proxy,
                            "tasks": _apply_s2c(item.get("tasks") or default_tasks, s2c),
                            "coin_num": BiliBiliCheckIn._to_int(item.get("coin_num"), default_coin_num),
                            "coin_keep": BiliBiliCheckIn._to_int(item.get("coin_keep"), default_coin_keep),
                            "save_coins_lv6": parse_bool(item.get("save_coins_lv6"), default_save_lv6),
                            "select_like": parse_bool(item.get("select_like"), default_select_like),
                            "up_ids": item.get("up_ids") or default_up_ids,
                        }
                    )
                else:
                    cookie = str(item).strip()
                    if cookie:
                        accounts.append(
                            {
                                "cookie": cookie,
                                "ua": default_ua,
                                "app_auth": "",
                                "proxy": default_proxy,
                                "tasks": _apply_s2c(default_tasks, default_s2c),
                                "coin_num": default_coin_num,
                                "coin_keep": default_coin_keep,
                                "save_coins_lv6": default_save_lv6,
                                "select_like": default_select_like,
                                "up_ids": default_up_ids,
                            }
                        )
            return _attach_default_app_auth([acc for acc in accounts if acc["cookie"]])

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append(
                {
                    "cookie": cookie,
                    "ua": default_ua,
                    "app_auth": "",
                    "proxy": default_proxy,
                    "tasks": _apply_s2c(default_tasks, default_s2c),
                    "coin_num": default_coin_num,
                    "coin_keep": default_coin_keep,
                    "save_coins_lv6": default_save_lv6,
                    "select_like": default_select_like,
                    "up_ids": default_up_ids,
                }
            )
    return _attach_default_app_auth(accounts)


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 BILI_COOKIE (或 BILIBILI_COOKIE)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = BiliBiliCheckIn(
                acc["cookie"],
                tasks=acc["tasks"],
                coin_num=acc["coin_num"],
                coin_keep=acc["coin_keep"],
                save_coins_lv6=acc["save_coins_lv6"],
                select_like=acc["select_like"],
                up_ids=acc["up_ids"],
                ua=acc["ua"],
                app_auth=acc.get("app_auth"),
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {BiliBiliCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("BILI_NOTIFY_TITLE", "哔哩哔哩每日签到").strip() or "哔哩哔哩每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
