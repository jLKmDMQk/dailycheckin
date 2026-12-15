#!/usr/bin/env python3
"""
new Env('WPS每日签到');
cron: 0 5 0 * * *

独立版 WPS (wps.cn) 每日签到与福利任务脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. WPS_COOKIE (必填, 同时兼容 WPS_TASK_CK / WPS_COOKIES)
   - 单账号: 登录 https://account.wps.cn/ 或 WPS 会员中心后, 从浏览器 Network 请求头复制完整 cookie 字符串
     (必须包含 wps_sid, 建议包含 uid 与 act_csrf_token / csrf)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 支持「备注#Cookie」格式, 或添加多条同名 WPS_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "wps_sid=...; uid=...; act_csrf_token=...", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
2. WPS_TASKS (可选)
   - 逗号分隔启用模块, 默认全部开启: applet,benefits,task_center
   - applet: WPS 超级会员小程序每日打卡 (HMAC-SHA256 签名, 无需验证码)
   - benefits: 天天领福利 (自动通过 tiance.wps.cn 发现最新入口, 执行打卡领会员 + 免费试用 + 天天抽奖)
   - task_center: WPS 任务中心 (主签到 + 动态日常/浏览任务 + 积分抽奖与余额统计)
3. WPS_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
4. WPS_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. WPS_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「WPS每日签到」
"""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import random
import re
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, quote, urlparse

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



def _encrypt_wps_payload(plain_text, public_key_pem):
    chars = string.ascii_lowercase + string.digits
    aes_key = "".join(random.choice(chars) for _ in range(22)) + str(int(time.time()))
    key_bytes = aes_key.encode("utf-8").ljust(32, b"\x00")[:32]
    iv_bytes = aes_key[:16].encode("utf-8")
    plain_bytes = plain_text.encode("utf-8")

    try:
        aes_mod = importlib.import_module("Crypto.Cipher.AES")
        pkcs_mod = importlib.import_module("Crypto.Cipher.PKCS1_v1_5")
        rsa_mod = importlib.import_module("Crypto.PublicKey.RSA")
        pad_mod = importlib.import_module("Crypto.Util.Padding")
        extra_bytes = aes_mod.new(key_bytes, aes_mod.MODE_CBC, iv_bytes).encrypt(pad_mod.pad(plain_bytes, 16))
        pub_key = rsa_mod.import_key(public_key_pem)
        token_bytes = pkcs_mod.new(pub_key).encrypt(aes_key.encode("utf-8"))
        return base64.b64encode(extra_bytes).decode("utf-8"), base64.b64encode(token_bytes).decode("utf-8")
    except Exception:
        pass

    try:
        ciphers_mod = importlib.import_module("cryptography.hazmat.primitives.ciphers")
        padding_mod = importlib.import_module("cryptography.hazmat.primitives.padding")
        asym_pad = importlib.import_module("cryptography.hazmat.primitives.asymmetric.padding")
        ser_mod = importlib.import_module("cryptography.hazmat.primitives.serialization")
        padder = padding_mod.PKCS7(128).padder()
        padded = padder.update(plain_bytes) + padder.finalize()
        enc = ciphers_mod.Cipher(ciphers_mod.algorithms.AES(key_bytes), ciphers_mod.modes.CBC(iv_bytes)).encryptor()
        extra_bytes = enc.update(padded) + enc.finalize()
        pub_key = ser_mod.load_pem_public_key(public_key_pem.encode("utf-8"))
        token_bytes = pub_key.encrypt(aes_key.encode("utf-8"), asym_pad.PKCS1v15())
        return base64.b64encode(extra_bytes).decode("utf-8"), base64.b64encode(token_bytes).decode("utf-8")
    except Exception:
        pass

    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        return "", ""
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as pem_file:
        pem_file.write(public_key_pem)
        pem_path = pem_file.name
    try:
        aes_proc = subprocess.run(
            [openssl_bin, "enc", "-aes-256-cbc", "-K", key_bytes.hex(), "-iv", iv_bytes.hex()],
            input=plain_bytes,
            capture_output=True,
            check=True,
        )
        rsa_proc = subprocess.run(
            [openssl_bin, "pkeyutl", "-encrypt", "-pubin", "-inkey", pem_path, "-pkeyopt", "rsa_padding_mode:pkcs1"],
            input=aes_key.encode("utf-8"),
            capture_output=True,
            check=True,
        )
        return base64.b64encode(aes_proc.stdout).decode("utf-8"), base64.b64encode(rsa_proc.stdout).decode("utf-8")
    except Exception:
        return "", ""
    finally:
        if os.path.exists(pem_path):
            os.remove(pem_path)


class WPSCheckIn:
    AUTH_CHECK_URL = "https://account.wps.cn/p/auth/check"
    MARKET_ACTIVITY_URL = "https://tiance.wps.cn/dce/exec/api/market/activity"
    PAGE_INFO_URL = "https://personal-act.wps.cn/activity-rubik/activity/page_info"
    COMPONENT_ACTION_URL = "https://personal-act.wps.cn/activity-rubik/activity/component_action"
    BROWSE_INFO_URL = "https://personal-act.wps.cn/activity-rubik/user/task_center/task_info"
    BROWSE_FINISH_URL = "https://personal-act.wps.cn/activity-rubik/user/task_center/task_finish"
    SIGN_ENCRYPT_KEY_URL = "https://personal-bus.wps.cn/sign_in/v1/encrypt/key"
    TASK_SIGN_IN_URL = "https://personal-bus.wps.cn/sign_in/v1/sign_in"
    APPLET_INFO_URL = "https://personal-bus.wps.cn/activity/clock_in/v1/info"
    APPLET_CLOCK_IN_URL = "https://personal-bus.wps.cn/activity/clock_in/v1/clock_in"
    APPLET_REWARD_URL = "https://personal-bus.wps.cn/activity/clock_in/v1/reward"
    APPLET_CONF_URL = (
        "https://personal-act.wpscdn.cn/srcapi/act/rubik-service/"
        "honeycomb-adapter/client/module-info?pid=113&mg_id=47736&id=48312"
    )
    CLOCK_USER_URL = "https://vipapi.wps.cn/wps_clock/v2/user"

    APPLET_DEFAULT_SKEY = "06196ab4da15c09a3aaee610162ca56f"
    APPLET_HMAC_SECRET = "7908b285f33c837d"

    DEFAULT_BENEFIT_PORTAL = (
        "HD2025031721339450",
        "YM2025031721331326",
        "https://personal-act.wps.cn/rubik2/portal/HD2025031721339450/YM2025031721331326?cs_from=pc_1new_vipcenter&position=pc_nvc_activity_fuli",
    )
    DEFAULT_TASK_PORTAL = (
        "HD2025031821201822",
        "YM2025031821202008",
        "https://personal-act.wps.cn/rubik2/portal/HD2025031821201822/YM2025031821202008?cs_from=pc_1new_vipcenter&position=pc_nvc_activity_task",
    )
    SKIP_TASK_KEYWORDS = ("开通", "购买", "充值", "邀请", "消费", "付费", "升级", "续费", "下载")
    AUTH_ERROR_KEYWORDS = ("userNotLogin", "ErrNotLogin", "未登录", "Token已过期", "named cookie not present")

    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    )
    WXAPP_UA = "Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 MicroMessenger/8.0.49.2600"
    WXAPP_REFERER = "https://servicewechat.com/wx2f333d84a103825d/240/page-frame.html"

    DEFAULT_TASKS = ("applet", "benefits", "task_center")
    VALID_TASKS = ("applet", "benefits", "task_center")
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, *, name="", tasks=None, proxy="", max_retries=DEFAULT_RETRIES):
        self.cookie_dict = self.parse_cookie(cookie)
        self.cookie_header = "; ".join(f"{k}={v}" for k, v in self.cookie_dict.items())
        self.name = str(name or "").strip()
        self.uid = str(self.cookie_dict.get("uid") or "").strip()
        self.csrf = str(self.cookie_dict.get("act_csrf_token") or self.cookie_dict.get("csrf") or "").strip()
        self.tasks = self._normalize_tasks(tasks)
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Origin": "https://personal-act.wps.cn",
                "Referer": "https://personal-act.wps.cn/",
            }
        )
        for ck_k, ck_v in self.cookie_dict.items():
            self.session.cookies.set(ck_k, ck_v, domain=".wps.cn")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        raw = re.sub(r"[\r\n]+", "; ", raw)
        if "=" not in raw and raw.startswith("V0"):
            return {"wps_sid": raw}
        cookies = {}
        for chunk in raw.split(";"):
            item = chunk.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key, value = key.strip(), value.strip()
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
    def _to_int(value, default=0):
        try:
            return int(value)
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

    @classmethod
    def _is_auth_error(cls, data):
        if not isinstance(data, dict):
            return False
        if data.get("code") == 2000000 and str(data.get("ext_msg") or "") == "userNotLogin":
            return True
        combined = " ".join(str(data.get(k) or "") for k in ("result", "msg", "message", "ext_msg"))
        return any(kw.lower() in combined.lower() for kw in cls.AUTH_ERROR_KEYWORDS)

    def _request_json(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("WPS_INSECURE_TLS"))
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
                    self.session.close()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def check_auth(self):
        data, err = self._request_json(
            "POST",
            self.AUTH_CHECK_URL,
            headers={"Origin": "https://vip.wps.cn", "Referer": "https://vip.wps.cn/"},
            data={},
        )
        if err:
            return None, err, False
        if data.get("result") == "ok" and data.get("userid"):
            self.uid = str(data["userid"])
            nickname = str(data.get("nickname") or self.name or "").strip()
            return {"uid": self.uid, "nickname": nickname}, "", False
        if self._is_auth_error(data):
            return None, "Cookie (wps_sid) 已失效或未登录，请重新获取", True
        return None, str(data.get("msg") or "账号验证失败"), False

    @classmethod
    def _build_applet_sign(cls, body_dict, s_key, hmac_secret=None):
        sorted_body = {k: body_dict[k] for k in sorted(body_dict)}
        body_str = json.dumps(sorted_body, ensure_ascii=False, separators=(",", ":"))
        md5_body = hashlib.md5(body_str.encode()).hexdigest()
        utc_time = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        secret = str(hmac_secret or cls.APPLET_HMAC_SECRET)
        sig = hmac.new(
            secret.encode(),
            f"{s_key}{md5_body}{utc_time}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return body_str, sig, utc_time

    def _applet_base_headers(self):
        headers = {
            "Origin": None,
            "User-Agent": self.WXAPP_UA,
            "Referer": self.WXAPP_REFERER,
        }
        bus_csrf = str(self.cookie_dict.get("csrf") or self.csrf or "").strip()
        if bus_csrf:
            headers["X-CSRFToken"] = bus_csrf
        return headers

    def _fetch_applet_hmac_secret(self):
        data, err = self._request_json(
            "GET",
            self.APPLET_CONF_URL,
            headers={"Origin": None, "User-Agent": self.WXAPP_UA, "Referer": self.WXAPP_REFERER},
        )
        if not err and data and data.get("result") == "ok":
            ss = (((data.get("data") or {}).get("value") or {}).get("ss") or "").strip()
            if ss:
                return ss
        return self.APPLET_HMAC_SECRET

    def _fetch_applet_info(self):
        data, err = self._request_json(
            "GET",
            self.APPLET_INFO_URL,
            params={"client_type": 1, "page_index": 0, "page_size": 10},
            headers=self._applet_base_headers(),
        )
        if err or not data or data.get("result") != "ok":
            return None, err or str((data or {}).get("msg") or "")
        payload = data.get("data")
        return (payload if isinstance(payload, dict) else {}), ""

    @staticmethod
    def _extract_continuous_days(payload):
        if not isinstance(payload, dict):
            return None
        raw = payload.get("continuous_days")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
            return raw
        return None

    @staticmethod
    def _extract_total_days(payload):
        if not isinstance(payload, dict):
            return None
        for key in ("total_days", "total_clock_in_days", "clock_in_days", "all_days"):
            raw = payload.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                return raw
        return None

    @staticmethod
    def _format_applet_days_note(days, total_days=None):
        if not (isinstance(days, int) and days > 0):
            return ""
        cycle_part = f"本轮第 {days}/7 天" if days <= 7 else f"连续 {days} 天"
        if isinstance(total_days, int) and total_days > days:
            return f" ({cycle_part}，累计 {total_days} 天)"
        return f" ({cycle_part})"

    def _claim_applet_rewards(self, reward_items, s_key, hmac_secret):
        if not isinstance(reward_items, list):
            return []
        claimed = []
        base_headers = self._applet_base_headers()
        for rw in reward_items[:5]:
            if not isinstance(rw, dict) or rw.get("reward_status") != 1:
                continue
            reward_id = rw.get("reward_id")
            clock_in_time = rw.get("clock_in_time")
            if reward_id is None or clock_in_time is None:
                continue
            body_str, sig, utc_time = self._build_applet_sign(
                {"client_type": 1, "clock_in_time": clock_in_time, "reward_id": reward_id},
                s_key,
                hmac_secret,
            )
            headers = {
                **base_headers,
                "signature": sig,
                "Date": utc_time,
                "Content-Type": "application/json",
            }
            res, err = self._request_json("POST", self.APPLET_REWARD_URL, headers=headers, data=body_str)
            if not err and res and res.get("result") == "ok" and (res.get("data") or {}).get("reward_status") is True:
                name = str(rw.get("sku_name") or rw.get("mb_name") or "奖励").strip()
                claimed.append(name)
        return claimed

    def run_applet_sign(self):
        s_key = self.APPLET_DEFAULT_SKEY
        pre_days = None
        total_days = None
        reward_items = []
        info_d, _ = self._fetch_applet_info()
        if info_d is not None:
            s_key = str(info_d.get("s_key") or s_key)
            pre_days = self._extract_continuous_days(info_d)
            total_days = self._extract_total_days(info_d)
            reward_items = ((info_d.get("reward_list") or {}).get("list")) or []

        hmac_secret = self._fetch_applet_hmac_secret()
        body_str, sig, utc_time = self._build_applet_sign({"client_type": 1}, s_key, hmac_secret)
        headers = {
            **self._applet_base_headers(),
            "signature": sig,
            "Date": utc_time,
            "Content-Type": "application/json",
        }

        data, err = self._request_json("POST", self.APPLET_CLOCK_IN_URL, headers=headers, data=body_str)
        if err:
            return f"失败 ({err})"

        status = ""
        if data.get("result") == "ok":
            days = self._extract_continuous_days(data.get("data"))
            post_total = self._extract_total_days(data.get("data"))
            if post_total is not None:
                total_days = post_total
            if not days:
                post_d, _ = self._fetch_applet_info()
                if post_d is not None:
                    s_key = str(post_d.get("s_key") or s_key)
                    days = self._extract_continuous_days(post_d)
                    post_total = self._extract_total_days(post_d)
                    if post_total is not None:
                        total_days = post_total
                    post_rewards = ((post_d.get("reward_list") or {}).get("list")) or []
                    if post_rewards:
                        reward_items = post_rewards
                elif pre_days is not None:
                    days = (pre_days % 7) + 1 if pre_days >= 7 else pre_days + 1
            status = f"打卡成功{self._format_applet_days_note(days, total_days)}"
        else:
            msg = str(data.get("msg") or "")
            if any(kw in msg.lower() for kw in ("clocked", "已签到", "已打卡", "duplicate")):
                status = f"今日已打卡{self._format_applet_days_note(pre_days, total_days)}"
            elif self._is_auth_error(data):
                return "登录失效 (缺少有效 wps_sid)"
            else:
                return f"失败 ({msg or data.get('result')})"

        claimed = self._claim_applet_rewards(reward_items, s_key, hmac_secret)
        if claimed:
            status = f"{status}；领取昨日奖励: {'、'.join(claimed)}"
        return status

    def _discover_portals(self):
        portals = {}
        data, err = self._request_json(
            "POST",
            self.MARKET_ACTIVITY_URL,
            json={"channel_code": "AUTOPCHYZXYYHD3737", "platform": 8, "version": "0.0.0.0"},
        )
        if err or not data or data.get("result") != "ok":
            return portals

        links = []

        def _walk(node):
            if isinstance(node, dict):
                link = node.get("link")
                if isinstance(link, str) and "/rubik2/portal/" in link:
                    links.append(link)
                for val in node.values():
                    _walk(val)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(data)
        for link in links:
            parsed = urlparse(link)
            host = (parsed.hostname or "").lower()
            if parsed.scheme not in ("http", "https") or not (host == "wps.cn" or host.endswith(".wps.cn")):
                continue
            parts = [p for p in parsed.path.split("/") if p]
            if "portal" not in parts:
                continue
            idx = parts.index("portal")
            if idx + 2 >= len(parts):
                continue
            qs = {k: vals[0] for k, vals in parse_qs(parsed.query).items() if vals}
            pos = qs.get("position", "")
            entry = {
                "activity_number": parts[idx + 1],
                "page_number": parts[idx + 2],
                "filter_params": qs,
                "link": link,
            }
            if pos == "pc_nvc_activity_fuli" or ("fuli" in pos and "benefits" not in portals):
                portals["benefits"] = entry
            elif pos == "pc_nvc_activity_task" or ("task" in pos and "task_center" not in portals):
                portals["task_center"] = entry
        return portals

    @staticmethod
    def _fallback_portal(default_tuple):
        act, page, link = default_tuple
        qs = {k: vals[0] for k, vals in parse_qs(urlparse(link).query).items() if vals}
        return {"activity_number": act, "page_number": page, "filter_params": qs, "link": link}

    def _get_rubik_page_info(self, portal):
        params = {
            "activity_number": portal["activity_number"],
            "page_number": portal["page_number"],
            "filter_params": json.dumps(portal.get("filter_params", {}), ensure_ascii=False, separators=(",", ":")),
        }
        data, err = self._request_json("GET", self.PAGE_INFO_URL, params=params, headers={"Referer": portal["link"]})
        if err:
            return None, err
        if data.get("result") != "ok":
            return None, str(data.get("msg") or "获取活动页失败")
        return data.get("data") or [], ""

    def _post_rubik_action(self, portal, comp_num, comp_node, *, comp_type, action, body_key, body_val):
        headers = {"Content-Type": "application/json", "Referer": portal["link"]}
        if self.csrf:
            headers["x-act-csrf-token"] = self.csrf
        payload = {
            "component_uniq_number": {
                "activity_number": portal["activity_number"],
                "page_number": portal["page_number"],
                "component_number": comp_num,
                "component_node_id": comp_node,
                "filter_params": portal.get("filter_params", {}),
            },
            "component_type": comp_type,
            "component_action": action,
            body_key: body_val,
        }
        return self._request_json("POST", self.COMPONENT_ACTION_URL, headers=headers, json=payload)

    def _run_lottery_v2(self, portal, page_items):
        rewards = []
        for item in page_items:
            if not isinstance(item, dict) or not isinstance(item.get("lottery_v2"), dict):
                continue
            sessions = item["lottery_v2"].get("lottery_list") or []
            picked = next(
                (s for s in sessions if s.get("session_status") == "IN_PROGRESS" and self._to_int(s.get("times")) > 0),
                next((s for s in sessions if self._to_int(s.get("times")) > 0), None),
            )
            if not picked:
                continue
            times = min(self._to_int(picked.get("times")), 5)
            for _ in range(times):
                time.sleep(1.5)
                res, err = self._post_rubik_action(
                    portal,
                    item.get("number", ""),
                    item.get("component_node_id", ""),
                    comp_type=45,
                    action="lottery_v2.exec",
                    body_key="lottery_v2",
                    body_val={"session_id": picked.get("session_id")},
                )
                if err or not res or res.get("result") != "ok":
                    break
                name = str(((res.get("data") or {}).get("lottery_v2") or {}).get("reward_name") or "").strip()
                rewards.append(name or "中奖")
            break
        return rewards

    @staticmethod
    def _resolve_fragment_sign_date(item):
        tz_cn = timezone(timedelta(hours=8))
        server_ts = WPSCheckIn._to_int((item or {}).get("server_time"), 0)
        if server_ts > 10**12:
            server_ts //= 1000
        dt = datetime.fromtimestamp(server_ts, tz=tz_cn) if server_ts > 0 else datetime.now(tz=tz_cn)
        return dt.strftime("%Y-%m-%d")

    @classmethod
    def _find_fragment_collect_item(cls, items):
        fallback = None
        for item in items or []:
            if not isinstance(item, dict) or not isinstance(item.get("fragment_collect"), dict):
                continue
            fc = item["fragment_collect"]
            records = fc.get("sign_records") or []
            if fallback is None:
                fallback = item
            if not records:
                continue
            sign_date = cls._resolve_fragment_sign_date(item)
            has_today = any(isinstance(r, dict) and r.get("sign_date") == sign_date for r in records)
            if item.get("type") == 42 or has_today:
                return item
            fallback = item
        return fallback

    @staticmethod
    def _count_fragment_signed_days(fc):
        records = (fc or {}).get("sign_records") or []
        return sum(1 for r in records if isinstance(r, dict) and r.get("sign_status") == "signed")

    @staticmethod
    def _is_series_restart_error(reason):
        text = str(reason or "").lower()
        return any(
            kw in text
            for kw in ("no more sign config", "not in series", "series records", "series expired", "sign_series")
        )

    def _claim_fragment_reward(self, portal, item, series_id):
        if not self.csrf or not series_id:
            return False, ""
        res, err = self._post_rubik_action(
            portal,
            item.get("number", ""),
            item.get("component_node_id", ""),
            comp_type=42,
            action="fragment_collect.receive",
            body_key="fragment_collect",
            body_val={"series_id": series_id},
        )
        if err or not res or res.get("result") != "ok":
            return False, err or str((res or {}).get("msg") or "")
        inner = (res.get("data") or {}).get("fragment_collect") or {}
        if inner.get("success"):
            reward_name = str(inner.get("reward_name") or inner.get("reason") or "7天会员奖励").strip()
            return True, reward_name
        return False, str(inner.get("reason") or inner.get("send_msg") or inner.get("message") or "")

    def _exec_fragment_sign_in(self, portal, item, sign_date, series_id, *, is_new_series):
        res, s_err = self._post_rubik_action(
            portal,
            item.get("number", ""),
            item.get("component_node_id", ""),
            comp_type=42,
            action="fragment_collect.sign_in",
            body_key="fragment_collect",
            body_val={
                "sign_date": sign_date,
                "series_id": series_id,
                "is_new_sign_series": is_new_series,
            },
        )
        if s_err:
            return False, s_err, False
        inner = (res.get("data") or {}).get("fragment_collect") or {}
        if res.get("result") == "ok" and inner.get("success"):
            return True, "", False
        if "Duplicate" in str(res.get("msg") or ""):
            return True, "duplicate", True
        reason = inner.get("reason") or res.get("msg") or "未成功"
        return False, str(reason), False

    def _run_fragment_collect(self, portal, items):
        notes = []
        fc_item = self._find_fragment_collect_item(items)
        if not fc_item:
            return items, notes

        fc = fc_item["fragment_collect"]
        series_id = str(fc.get("sign_series_id") or "")
        signed_days = self._count_fragment_signed_days(fc)

        # 若上一轮已签满 7 天尚未领奖, 先领取第 7 天会员奖励并刷新活动状态以开启新一轮
        if signed_days >= 7 and self.csrf and series_id:
            claimed, reward_info = self._claim_fragment_reward(portal, fc_item, series_id)
            if claimed:
                notes.append(f"领取第7天奖励: {reward_info}")
                refreshed_items, _ = self._get_rubik_page_info(portal)
                if refreshed_items:
                    items = refreshed_items
                    new_item = self._find_fragment_collect_item(items)
                    if new_item:
                        fc_item = new_item
                        fc = fc_item["fragment_collect"]
                        series_id = str(fc.get("sign_series_id") or "")
                        signed_days = self._count_fragment_signed_days(fc)

        sign_date = self._resolve_fragment_sign_date(fc_item)
        records = fc.get("sign_records") or []
        today_rec = next((r for r in records if isinstance(r, dict) and r.get("sign_date") == sign_date), None)

        if today_rec and today_rec.get("sign_status") == "signed":
            day_note = f" (本轮第 {signed_days}/7 天)" if signed_days > 0 else ""
            notes.append(f"打卡领会员: 今日已签{day_note}")
            return items, notes

        if not self.csrf:
            notes.append("打卡领会员: 缺少 act_csrf_token，跳过")
            return items, notes

        # 若仍停留在已满 7 天旧周期或无 series_id, 直接以新周期参数开启
        start_new = (not series_id) or (signed_days >= 7)
        init_date = "" if (start_new and series_id) else sign_date
        ok, reason, is_dup = self._exec_fragment_sign_in(
            portal,
            fc_item,
            init_date,
            series_id,
            is_new_series=start_new,
        )

        # 旧周期已满/断签/过期 (如 no more sign config available / not in series records) 自动开启新一轮重试
        if not ok and self._is_series_restart_error(reason):
            ok, reason, is_dup = self._exec_fragment_sign_in(
                portal,
                fc_item,
                "",
                series_id,
                is_new_series=True,
            )
            if not ok and self._is_series_restart_error(reason):
                ok, reason, is_dup = self._exec_fragment_sign_in(
                    portal,
                    fc_item,
                    sign_date,
                    "",
                    is_new_series=True,
                )

        if not ok:
            notes.append(f"打卡领会员: {reason}")
        elif is_dup:
            notes.append("打卡领会员: 今日已签")
        else:
            # 签到成功后刷新页面状态, 获取本轮最新天数, 若恰好满 7 天立刻领取会员奖励
            post_items, _ = self._get_rubik_page_info(portal)
            post_days = None
            claimed_msg = ""
            if post_items:
                items = post_items
                post_item = self._find_fragment_collect_item(items)
                if post_item:
                    post_fc = post_item["fragment_collect"]
                    post_days = self._count_fragment_signed_days(post_fc)
                    post_series = str(post_fc.get("sign_series_id") or series_id)
                    if post_days >= 7 and post_series:
                        claimed, reward_info = self._claim_fragment_reward(portal, post_item, post_series)
                        if claimed:
                            claimed_msg = f"；领取第7天奖励: {reward_info}"
            day_note = f" (本轮第 {post_days}/7 天)" if isinstance(post_days, int) and post_days > 0 else ""
            notes.append(f"打卡领会员: 签到成功{day_note}{claimed_msg}")
        return items, notes

    def run_benefits(self, portal):
        items, err = self._get_rubik_page_info(portal)
        if err:
            return f"失败 ({err})"

        items, notes = self._run_fragment_collect(portal, items)

        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("divide_prize"), dict):
                continue
            dp = item["divide_prize"]
            details = dp.get("divide_prize_details") or []
            if details and self._to_int(dp.get("remain_times")) > 0 and not dp.get("join_reach_limit") and self.csrf:
                first = details[0]
                res, d_err = self._post_rubik_action(
                    portal,
                    item.get("number", ""),
                    item.get("component_node_id", ""),
                    comp_type=32,
                    action="divide_prize.sign_up",
                    body_key="divide_prize",
                    body_val={"cycle_id": first.get("cycle_id", ""), "session_id": first.get("session_id", "")},
                )
                if not d_err and res and res.get("result") == "ok":
                    if ((res.get("data") or {}).get("divide_prize") or {}).get("success"):
                        notes.append("免费试用: 已申请")
            break

        refreshed, _ = self._get_rubik_page_info(portal)
        rewards = self._run_lottery_v2(portal, refreshed or items)
        if rewards:
            notes.append(f"抽奖 {len(rewards)} 次 ({'、'.join(rewards)})")
        return "；".join(notes) if notes else "无可用福利任务"

    def _run_task_center_sign(self):
        if not self.uid.isdigit():
            return "跳过 (缺少数字 uid)"
        key_data, key_err = self._request_json("GET", self.SIGN_ENCRYPT_KEY_URL)
        if key_err or not key_data or not key_data.get("data"):
            return f"获取公钥失败 ({key_err or '空响应'})"
        try:
            pem = base64.b64decode(key_data["data"]).decode("utf-8")
        except Exception:
            return "公钥解码失败"

        plain = json.dumps({"user_id": int(self.uid), "platform": 64}, separators=(",", ":"))
        extra, token = _encrypt_wps_payload(plain, pem)
        if not (extra and token):
            return "跳过 (环境缺少 pycryptodome/cryptography/openssl)"

        res, err = self._request_json(
            "POST",
            self.TASK_SIGN_IN_URL,
            headers={"token": token},
            json={"encrypt": True, "extra": extra, "pay_origin": "pc_ucs_rwzx_sign"},
        )
        if err:
            return f"失败 ({err})"
        if res.get("result") == "ok" or res.get("code") == 1000000:
            rewards = (res.get("data") or {}).get("rewards") or []
            reward_name = rewards[0].get("reward_name") if rewards and isinstance(rewards[0], dict) else ""
            outcome = f"签到成功 ({reward_name})" if reward_name else "签到成功"
        else:
            msg = str(res.get("msg") or "")
            if "has sign" in msg.lower() or "已签到" in msg:
                outcome = "今日已签到"
            elif self._is_auth_error(res):
                outcome = "登录失效"
            else:
                outcome = f"失败 ({msg or res.get('code')})"
        return outcome

    def _finish_single_task(self, portal, comp_num, comp_node, task):
        tid = task.get("task_id")
        title = str(task.get("title") or "")
        if "浏览" in title:
            start_res, err = self._post_rubik_action(
                portal,
                comp_num,
                comp_node,
                comp_type=35,
                action="task_center.start",
                body_key="task_center",
                body_val={"task_id": tid},
            )
            token = ((start_res or {}).get("data") or {}).get("task_center", {}).get("token") if not err else ""
            if not token:
                return False
            ts = int(time.time() * 1000)
            info_res, info_err = self._request_json(
                "GET", self.BROWSE_INFO_URL, params={"batch_tag": ts, "token": token}
            )
            if info_err or not info_res or info_res.get("result") != "ok":
                return False
            batch_tag = ts + self._to_int((info_res.get("data") or {}).get("start_at"), 0)
            time.sleep(11)
            fin_res, fin_err = self._request_json(
                "POST", self.BROWSE_FINISH_URL, json={"batch_tag": batch_tag, "token": token}
            )
            if fin_err or not fin_res or fin_res.get("result") != "ok":
                return False
        else:
            fin_res, err = self._post_rubik_action(
                portal,
                comp_num,
                comp_node,
                comp_type=35,
                action="task_center.finish",
                body_key="task_center",
                body_val={"task_id": tid},
            )
            if err or not fin_res or fin_res.get("result") != "ok":
                return False

        time.sleep(1)
        rew_res, rew_err = self._post_rubik_action(
            portal,
            comp_num,
            comp_node,
            comp_type=35,
            action="task_center.reward",
            body_key="task_center",
            body_val={"task_id": tid},
        )
        return (
            not rew_err
            and bool(rew_res)
            and rew_res.get("result") == "ok"
            and bool(((rew_res.get("data") or {}).get("task_center") or {}).get("success"))
        )

    def run_task_center(self, portal):
        notes = [f"签到: {self._run_task_center_sign()}"]
        items, err = self._get_rubik_page_info(portal)
        if err:
            return "；".join(notes), None

        score = None
        done_tasks = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("task_center_user_info"), dict):
                score = item["task_center_user_info"].get("integral")
            elif isinstance(item.get("integral_waterfall"), dict) and score is None:
                score = item["integral_waterfall"].get("user_integral")
            if isinstance(item.get("task_center"), dict) and self.csrf:
                comp_num = item.get("number", "")
                comp_node = item.get("component_node_id", "")
                for task in item["task_center"].get("task_list") or []:
                    if not isinstance(task, dict) or task.get("task_status") == 2:
                        continue
                    title = str(task.get("title") or "")
                    if any(kw in title for kw in self.SKIP_TASK_KEYWORDS):
                        continue
                    if self._finish_single_task(portal, comp_num, comp_node, task):
                        done_tasks += 1
                    time.sleep(1)

        if done_tasks > 0:
            notes.append(f"完成日常任务 {done_tasks} 个")

        refreshed, _ = self._get_rubik_page_info(portal)
        if refreshed:
            for item in refreshed:
                if isinstance(item, dict) and isinstance(item.get("task_center_user_info"), dict):
                    score = item["task_center_user_info"].get("integral")
        rewards = self._run_lottery_v2(portal, refreshed or items)
        if rewards:
            notes.append(f"抽奖 {len(rewards)} 次 ({'、'.join(rewards)})")

        return "；".join(notes), score

    def fetch_clock_balance(self):
        data, err = self._request_json(
            "GET",
            self.CLOCK_USER_URL,
            headers={"Origin": "https://vip.wps.cn", "Referer": "https://vip.wps.cn/"},
        )
        if err or not data or data.get("result") != "ok":
            return None
        d = data.get("data") or {}
        if "total" in d:
            return self._to_int(d.get("total")) // 3600
        return None

    def run(self):
        if not self.cookie_dict or "wps_sid" not in self.cookie_dict:
            return "签到失败: WPS_COOKIE 缺少 wps_sid，请登录 WPS 会员中心后复制完整 Cookie"

        user, auth_err, is_auth = self.check_auth()
        if is_auth:
            return f"签到失败: {auth_err}"

        display_name = (user or {}).get("nickname") or self.name or f"UID {self.uid or '未知'}"
        rows = [
            (
                "账号信息",
                f"{display_name} (UID: {self.uid})" if self.uid and self.uid not in display_name else display_name,
            )
        ]

        portals = self._discover_portals() if any(t in self.tasks for t in ("benefits", "task_center")) else {}
        if "applet" in self.tasks:
            rows.append(("小程序打卡", self.run_applet_sign()))

        if "benefits" in self.tasks:
            benefit_portal = portals.get("benefits") or self._fallback_portal(self.DEFAULT_BENEFIT_PORTAL)
            rows.append(("天天领福利", self.run_benefits(benefit_portal)))

        score = None
        if "task_center" in self.tasks:
            task_portal = portals.get("task_center") or self._fallback_portal(self.DEFAULT_TASK_PORTAL)
            tc_msg, score = self.run_task_center(task_portal)
            rows.append(("任务中心", tc_msg))

        if score is not None:
            rows.append(("当前积分", str(score)))

        hours = self.fetch_clock_balance()
        if hours is not None and hours > 0:
            rows.append(("打卡会员额度", f"{hours} 小时 ({hours // 24} 天)"))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("WPS_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return WPSCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("WPS_COOKIE") or os.getenv("wps_cookie") or os.getenv("WPS_TASK_CK") or os.getenv("WPS_COOKIES") or ""
    ).strip()
    default_proxy = (os.getenv("WPS_PROXY") or os.getenv("wps_proxy") or "").strip()
    default_tasks = (os.getenv("WPS_TASKS") or os.getenv("wps_tasks") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("WPS") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie") or item.get("wps_sid") or "").strip()
                    name = str(item.get("name") or item.get("username") or "").strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    tasks = item.get("tasks") or default_tasks
                else:
                    cookie = str(item).strip()
                    name = ""
                    proxy = default_proxy
                    tasks = default_tasks
                if cookie:
                    accounts.append({"cookie": cookie, "name": name, "proxy": proxy, "tasks": tasks})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        line = part.strip()
        if not line:
            continue
        name = ""
        cookie = line
        if "#" in line and "=" in line.split("#", 1)[1]:
            name, cookie = line.split("#", 1)
            name, cookie = name.strip(), cookie.strip()
        if cookie:
            accounts.append({"cookie": cookie, "name": name, "proxy": default_proxy, "tasks": default_tasks})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 WPS_COOKIE (或 WPS_TASK_CK)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = WPSCheckIn(
                acc["cookie"],
                name=acc["name"],
                tasks=acc["tasks"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {WPSCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("WPS_NOTIFY_TITLE", "WPS每日签到").strip() or "WPS每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
