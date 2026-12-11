#!/usr/bin/env python3
"""
new Env('什么值得买每日签到');
cron: 0 5 0 * * *

独立版什么值得买每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. SMZDM_COOKIE (必填)
   - 单账号: 从浏览器或 APP 抓包复制完整 Cookie 字符串 (需含 sess)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 SMZDM_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "sess=...; ...", "proxy": "http://127.0.0.1:7890", "sk": ""}]
2. SMZDM_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. SMZDM_SK (可选)
   - 签到 sk 参数, 不填使用内置默认值
4. SMZDM_TASKS (可选)
   - 逗号分隔启用任务列表, 默认全部启用: checkin,extra,vip,lottery
   - checkin: 每日签到与奖励查询 | extra: 连签额外奖励 | vip: 账号与会员信息 | lottery: 每日免费转盘抽奖
5. SMZDM_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
6. SMZDM_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「什么值得买每日签到」
"""

import hashlib
import importlib
import importlib.util
import json
import os
import random
import re
import sys
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlparse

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



class SmzdmCheckIn:
    APP_VERSION = "11.1.98"
    APP_VERSION_REV = "1198"
    SIGN_KEY = "apr1$AwP!wRRT$gJ/q.X24poeBInlUJC"
    DEFAULT_SK = "ierkM0OZZbsuBKLoAgQ6OJneLMXBQXmzX+LXkNTuKch8Ui2jGlahuFyWIzBiDq/L"

    USER_AGENT_APP = f"smzdm_android_V{APP_VERSION} rv:{APP_VERSION_REV} (Redmi Note 3;Android10.0;zh)smzdmapp"
    USER_AGENT_WEB = (
        "Mozilla/5.0 (Linux; Android 10.0; Redmi Build/Redmi Note 3; wv) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/95.0.4638.74 "
        f"Mobile Safari/537.36 smzdm_android_V{APP_VERSION} rv:{APP_VERSION_REV} "
        "(Redmi;Android10.0;zh) jsbv_1.0.0 webv_2.0 smzdmapp"
    )

    SERVER_TIME_URL = "https://app-api.smzdm.com/get_server_time"
    ROBOT_TOKEN_URL = "https://user-api.smzdm.com/robot/token"
    CHECKIN_URL = "https://user-api.smzdm.com/checkin"
    ALL_REWARD_URL = "https://user-api.smzdm.com/checkin/all_reward"
    SHOW_VIEW_URL = "https://user-api.smzdm.com/checkin/show_view_v2"
    EXTRA_REWARD_URL = "https://user-api.smzdm.com/checkin/extra_reward"
    VIP_URL = "https://user-api.smzdm.com/vip"
    CURRENT_USER_URL = "https://zhiyou.m.smzdm.com/user/info/jsonp_get_current"
    LOTTERY_DRAW_URL = "https://zhiyou.smzdm.com/user/lottery/jsonp_draw"
    LOTTERY_TOPIC_URLS = (
        "https://m.smzdm.com/topic/bwrzf5/516lft",
        "https://m.smzdm.com/topic/zhyzhuanpan/cjzp/",
    )
    FALLBACK_LOTTERY_IDS = ("ljX8qVlEA7",)

    DEFAULT_TASKS = ("checkin", "extra", "vip", "lottery")
    SUCCESS_CODES = (None, 0, "0")
    AUTH_ERROR_CODES = ("11111", 11111)
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, proxy="", sk="", enabled_tasks=None, max_retries=DEFAULT_RETRIES):
        self.raw_cookie = self.sanitize_cookie(cookie)
        self.android_cookie = self.build_android_cookie(self.raw_cookie)
        self.sess = self.extract_cookie_value(self.raw_cookie, "sess")
        self.proxy = proxy
        self.sk = (sk or "").strip() or self.DEFAULT_SK
        self.enabled_tasks = set(enabled_tasks) if enabled_tasks is not None else set(self.DEFAULT_TASKS)
        self.max_retries = max(0, int(max_retries))
        self._server_time_offset = None

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def sanitize_cookie(cookie_str):
        if not cookie_str:
            return ""
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        raw = re.sub(r"[\r\n]+", "; ", raw)
        parts = []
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
            parts.append(f"{key}={value}")
        return "; ".join(parts)

    @staticmethod
    def extract_cookie_value(cookie_str, name):
        match = re.search(rf"(?:^|;\s*){re.escape(name)}=([^;]+)", cookie_str, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    @classmethod
    def build_android_cookie(cls, cookie_str):
        if not cookie_str:
            return ""
        cookie = cookie_str.replace("iphone", "android").replace("iPhone", "Android")
        overrides = {
            "v": cls.APP_VERSION,
            "device_smzdm_version_code": cls.APP_VERSION_REV,
            "device_system_version": "10.0",
            "apk_partner_name": "smzdm_download",
            "partner_name": "smzdm_download",
            "device_smzdm": "android",
            "f": "android",
            "basic_v": "0",
        }
        removed = {"smzdm_version", "device_smzdm_version", "device_name"}
        pairs = []
        seen = set()
        for chunk in cookie.split(";"):
            item = chunk.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            lower = key.lower()
            if lower in removed:
                continue
            if lower in overrides:
                pairs.append(f"{key}={overrides[lower]}")
            else:
                pairs.append(f"{key}={value.strip()}")
            seen.add(lower)
        for key, value in overrides.items():
            if key not in seen:
                pairs.append(f"{key}={value}")
        if "device_type" not in seen:
            pairs.append("device_type=")
        return "; ".join(pairs)

    @staticmethod
    def _strip_tags(text):
        cleaned = re.sub(r"<[^>]+>", "", str(text or ""))
        return re.sub(r"\s+", " ", cleaned).strip()

    @staticmethod
    def _request_key():
        return f"{random.randint(10000000, 99999999)}{int(time.time())}"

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

    @classmethod
    def _is_success(cls, body):
        return isinstance(body, dict) and body.get("error_code") in cls.SUCCESS_CODES

    @classmethod
    def _is_auth_error(cls, body):
        if not isinstance(body, dict):
            return False
        if body.get("error_code") in cls.AUTH_ERROR_CODES or str(body.get("logout", "")) == "1":
            return True
        msg = str(body.get("error_msg") or "")
        return "请先登录" in msg or "未登录" in msg or "登录已过期" in msg

    def _app_headers(self):
        return {
            "Accept": "*/*",
            "Accept-Language": "zh-Hans-CN;q=1",
            "Accept-Encoding": "gzip, deflate",
            "Content-Type": "application/x-www-form-urlencoded",
            "request_key": self._request_key(),
            "User-Agent": self.USER_AGENT_APP,
            "Cookie": self.android_cookie,
        }

    def _web_headers(self):
        return {
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "User-Agent": self.USER_AGENT_WEB,
            "Referer": "https://m.smzdm.com/",
            "x-requested-with": "com.smzdm.client.android",
            "Cookie": self.raw_cookie,
        }

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("SMZDM_INSECURE_TLS"))
        kwargs.setdefault("allow_redirects", False)
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.request(method, url, **kwargs)
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                return resp
            except retryable as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} {self._format_error(exc)}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                raise
        raise last_exc

    def _server_timestamp_ms(self):
        if self._server_time_offset is None:
            self._server_time_offset = 0.0
            try:
                resp = self.session.get(
                    self.SERVER_TIME_URL,
                    timeout=8,
                    verify=resolve_tls_verify("SMZDM_INSECURE_TLS"),
                    allow_redirects=False,
                )
                date_hdr = resp.headers.get("Date")
                if date_hdr:
                    server_sec = parsedate_to_datetime(date_hdr).timestamp()
                    self._server_time_offset = server_sec - time.time()
            except Exception:
                pass
        return f"{round(time.time() + self._server_time_offset)}000"

    def _sign_form(self, extra=None):
        data = {
            "weixin": 1,
            "basic_v": 0,
            "f": "android",
            "v": self.APP_VERSION,
            "time": self._server_timestamp_ms(),
            "zhuanzai_ab": "",
        }
        if extra:
            data.update({key: value for key, value in extra.items() if value is not None})
        sign_pairs = [f"{k}={data[k]}" for k in sorted(data) if data[k] != ""]
        sign_str = "&".join(sign_pairs).replace(" ", "") + f"&key={self.SIGN_KEY}"
        data["sign"] = hashlib.md5(sign_str.encode("utf-8")).hexdigest().upper()
        return data

    def _post_app_json(self, url, extra=None):
        resp = self._request("POST", url, headers=self._app_headers(), data=self._sign_form(extra))
        resp.raise_for_status()
        body = resp.json()
        return body if isinstance(body, dict) else {}

    def fetch_token(self):
        try:
            body = self._post_app_json(self.ROBOT_TOKEN_URL)
        except Exception as exc:
            if self.sess:
                return self.sess, None, False
            return "", self._format_error(exc, self.max_retries), False
        if self._is_auth_error(body):
            return "", body.get("error_msg") or "请先登录", True
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = data.get("token") or self.sess
        if token:
            return token, None, False
        return "", body.get("error_msg") or "获取 token 失败", False

    def do_checkin(self, token):
        try:
            body = self._post_app_json(
                self.CHECKIN_URL,
                {
                    "touchstone_event": "",
                    "sk": self.sk,
                    "token": token,
                    "captcha": "",
                },
            )
        except Exception as exc:
            return False, {}, self._format_error(exc, self.max_retries), False

        if self._is_auth_error(body):
            return False, {}, body.get("error_msg") or "请先登录", True

        if not self._is_success(body):
            return False, {}, body.get("error_msg") or f"签到失败 (code={body.get('error_code')})", False

        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        msg = str(body.get("error_msg") or "").strip() or "签到成功"
        return True, data, msg, False

    def fetch_all_reward(self):
        try:
            body = self._post_app_json(self.ALL_REWARD_URL)
        except Exception as exc:
            return [("签到奖励", self._format_error(exc, self.max_retries))]
        if not self._is_success(body):
            return []
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        normal = data.get("normal_reward") if isinstance(data.get("normal_reward"), dict) else {}
        if not normal:
            return []

        rows = []
        reward_add = normal.get("reward_add") if isinstance(normal.get("reward_add"), dict) else {}
        gift = normal.get("gift") if isinstance(normal.get("gift"), dict) else {}

        add_content = self._strip_tags(reward_add.get("content", ""))
        add_title = self._strip_tags(reward_add.get("title", ""))
        gift_content = self._strip_tags(gift.get("content", ""))
        gift_title = self._strip_tags(gift.get("title", ""))
        gift_detail = self._strip_tags(gift.get("content_str") or gift.get("sub_content") or "")
        sub_title = self._strip_tags(normal.get("sub_title", ""))

        if add_content:
            rows.append((add_title or "签到奖励", add_content))
        elif gift_content:
            rows.append(("签到奖励", gift_content))
        if gift_detail:
            rows.append((gift_title or "奖励说明", gift_detail))
        if sub_title:
            rows.append(("连签状态", sub_title))
        return rows

    def claim_extra_reward(self):
        try:
            view_body = self._post_app_json(self.SHOW_VIEW_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if not self._is_success(view_body):
            return "未获取到额外奖励状态"
        data = view_body.get("data") if isinstance(view_body.get("data"), dict) else {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        card = next((r for r in rows if isinstance(r, dict) and str(r.get("cell_type")) == "18001"), None)
        cell_data = card.get("cell_data") if isinstance(card, dict) and isinstance(card.get("cell_data"), dict) else {}
        cont = cell_data.get("checkin_continue") if isinstance(cell_data.get("checkin_continue"), dict) else {}
        if not cont.get("continue_checkin_reward_show"):
            return "今日无额外连签奖励"

        time.sleep(2)
        try:
            extra_body = self._post_app_json(self.EXTRA_REWARD_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if not self._is_success(extra_body):
            return extra_body.get("error_msg") or "领取失败"
        edata = extra_body.get("data") if isinstance(extra_body.get("data"), dict) else {}
        title = self._strip_tags(edata.get("title", ""))
        gift = edata.get("gift") if isinstance(edata.get("gift"), dict) else {}
        content = self._strip_tags(gift.get("content", ""))
        if title and content:
            result = f"{title}: {content}"
        else:
            result = content or title or "已领取"
        return result

    def fetch_user_and_vip(self, token):
        rows = []
        try:
            resp = self._request("GET", self.CURRENT_USER_URL, headers=self._web_headers())
            cur = resp.json() if resp.status_code == 200 else {}
            if isinstance(cur, dict) and cur.get("nickname"):
                rows.append(("昵称", str(cur["nickname"])))
        except Exception:
            pass

        try:
            vip_body = self._post_app_json(self.VIP_URL, {"token": token})
            if self._is_success(vip_body):
                vdata = vip_body.get("data") if isinstance(vip_body.get("data"), dict) else {}
                vip = vdata.get("vip") if isinstance(vdata.get("vip"), dict) else {}
                if vip.get("exp_level"):
                    rows.append(("值会员等级", str(vip["exp_level"])))
                if vip.get("exp_current") is not None:
                    rows.append(("当前经验", str(vip["exp_current"])))
                if vip.get("exp_level_expire"):
                    rows.append(("值会员到期", str(vip["exp_level_expire"])))
        except Exception as exc:
            rows.append(("会员信息", self._format_error(exc, self.max_retries)))
        return rows

    def _discover_lottery_ids(self):
        ids = []
        for topic_url in self.LOTTERY_TOPIC_URLS:
            try:
                resp = self._request("GET", topic_url, headers=self._web_headers())
                text = resp.text
                matched = re.search(r'\\"hashId\\":\\"([^\\]+)\\"', text, re.IGNORECASE) or re.search(
                    r'"hashId"\s*:\s*"([^"]+)"', text, re.IGNORECASE
                )
                if matched and matched.group(1) not in ids:
                    ids.append(matched.group(1))
            except Exception:
                continue
        return ids or list(self.FALLBACK_LOTTERY_IDS)

    def do_lottery(self):
        active_ids = self._discover_lottery_ids()
        outcomes = []
        for idx, active_id in enumerate(active_ids):
            if idx > 0:
                time.sleep(2)
            callback = f"jQuery34107538452897131465_{int(time.time() * 1000)}"
            try:
                resp = self._request(
                    "GET",
                    self.LOTTERY_DRAW_URL,
                    headers=self._web_headers(),
                    params={"active_id": active_id, "callback": callback},
                )
                text = resp.text.strip()
                match = re.search(r"\((.*)\)", text, re.DOTALL)
                payload = json.loads(match.group(1) if match else text)
                msg = str(payload.get("error_msg") or "").strip() or f"code={payload.get('error_code')}"
                outcomes.append(f"[{active_id}] {msg}")
            except Exception as exc:
                outcomes.append(f"[{active_id}] {self._format_error(exc, self.max_retries)}")
        return "；".join(outcomes) if outcomes else "未找到抽奖活动"

    def run(self):
        if not self.raw_cookie:
            return "签到失败: Cookie 为空或格式无效"

        token, tok_err, is_auth_err = self.fetch_token()
        if is_auth_err:
            return f"签到失败: {tok_err} (Cookie 已失效，请重新获取)"
        if not token:
            return f"签到失败: {tok_err or '获取 token 失败'}"

        rows = []
        if "checkin" in self.enabled_tasks:
            ok, cdata, cmsg, c_auth_err = self.do_checkin(token)
            if c_auth_err:
                return f"签到失败: {cmsg} (Cookie 已失效，请重新获取)"
            rows.append(("签到结果", cmsg))
            if ok and cdata:
                if cdata.get("daily_num") is not None:
                    rows.append(("连续签到", f"{cdata['daily_num']} 天"))
                if cdata.get("cgold") is not None:
                    rows.append(("金币", str(cdata["cgold"])))
                if cdata.get("pre_re_silver") is not None:
                    rows.append(("碎银", str(cdata["pre_re_silver"])))
                if cdata.get("cards") is not None:
                    rows.append(("补签卡", str(cdata["cards"])))
            time.sleep(1)
            rows.extend(self.fetch_all_reward())

        if "extra" in self.enabled_tasks:
            time.sleep(1)
            rows.append(("额外奖励", self.claim_extra_reward()))

        if "vip" in self.enabled_tasks:
            time.sleep(1)
            rows.extend(self.fetch_user_and_vip(token))

        if "lottery" in self.enabled_tasks:
            time.sleep(1)
            rows.append(("免费抽奖", self.do_lottery()))

        return "\n".join(f"{name}: {val}" for name, val in rows) if rows else "未启用任何任务"


def parse_enabled_tasks():
    raw = (os.getenv("SMZDM_TASKS") or "").strip()
    if not raw:
        return set(SmzdmCheckIn.DEFAULT_TASKS)
    return {item.strip().lower() for item in re.split(r"[,;\s]+", raw) if item.strip()}


def parse_max_retries():
    raw = (os.getenv("SMZDM_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return SmzdmCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("SMZDM_COOKIE") or os.getenv("smzdm_cookie") or os.getenv("SMZDM_COOKIES") or "").strip()
    default_proxy = (os.getenv("SMZDM_PROXY") or os.getenv("smzdm_proxy") or "").strip()
    default_sk = (os.getenv("SMZDM_SK") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("SMZDM") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie", "")).strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    sk = str(item.get("sk", "")).strip() or default_sk
                else:
                    cookie = str(item).strip()
                    proxy = default_proxy
                    sk = default_sk
                if cookie:
                    accounts.append({"cookie": cookie, "proxy": proxy, "sk": sk})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append({"cookie": cookie, "proxy": default_proxy, "sk": default_sk})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 SMZDM_COOKIE，请先在青龙面板环境变量中配置。")
        return

    enabled_tasks = parse_enabled_tasks()
    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = SmzdmCheckIn(
                cookie=acc["cookie"],
                proxy=acc["proxy"],
                sk=acc["sk"],
                enabled_tasks=enabled_tasks,
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {SmzdmCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("SMZDM_NOTIFY_TITLE", "什么值得买每日签到").strip() or "什么值得买每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
