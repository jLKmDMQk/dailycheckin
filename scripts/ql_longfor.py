#!/usr/bin/env python3
"""
new Env('龙湖小程序每日签到');
cron: 0 5 0 * * *

独立版龙湖天街微信小程序 (C2 通道) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

功能特性:
- 仅使用微信小程序 (C2) 官方接口, 避免 App (L0) 通道高频触发顶象风控
- 支持官方登录 Token 自动续期 (token2key -> key2token) 并以 0600 权限本地持久化
- 签到前先查日历状态 (/signature/page-info), 今日已签直接跳过, 签完复核确认
- 向下兼容旧版双通道 LONGFOR_COOKIE JSON (自动提取其中的 mini 字段)

环境变量说明:
1. LONGFOR_COOKIE (必填, 同时兼容 LONGFOR_AUTH / LHTJ_COOKIE / LONGFOR_COOKIES)
   - 推荐使用配套 Surge 抓包模块 scripts/surge/surge_ql_cookie.sgmodule:
     打开微信小程序「龙湖天街」→「会员 / 日日签」(进入页面或点一次签到即可抓包并自动写入青龙):
     [{"usertoken": "...", "channel": "C2", "bu_code": "C20400", "dxrisk_token": "...", ...}]
   - 向下兼容旧版双通道 JSON (自动读取 mini 字段) 以及纯 token 字符串
   - JSON 可选字段: name (备注), proxy (单账号代理), sign_activity_no, auto_refresh
2. LONGFOR_MINI_SIGN_ACTIVITY_NO / LONGFOR_SIGN_ACTIVITY_NO (可选)
   - 活动换期时覆盖默认活动号 (默认 11111111111686241863606037740000, JSON 内字段优先)
3. LONGFOR_AUTO_REFRESH (可选)
   - 是否在签到前通过官方 token2key/key2token 自动续期登录 Token, 默认 true (设为 false 关闭)
4. LONGFOR_STATE_FILE (可选)
   - 续期 Token 持久化文件路径, 默认为脚本同目录 .ql_longfor_state.json (权限 0600)
5. LONGFOR_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
6. LONGFOR_RETRY (可选)
   - 仅对网络异常或 429/5xx 重试, 默认 3 次 (遇到风控码绝不重试)
7. LONGFOR_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「龙湖小程序每日签到」
"""

import base64
import hashlib
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import requests
import urllib3

CST = timezone(timedelta(hours=8))


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def parse_bool_flag(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return default
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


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



class TokenStateStore:
    """安全地将续期后的小程序 Token 持久化到本地 JSON 文件 (权限 0600)。"""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_longfor_state.json")

    @staticmethod
    def key_for(seed_token):
        return hashlib.sha256(seed_token.encode("utf-8")).hexdigest()[:24]

    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_latest(self, seed_token):
        if not seed_token:
            return ""
        data = self.load()
        entry = data.get(self.key_for(seed_token))
        if isinstance(entry, dict) and entry.get("token"):
            latest = str(entry["token"]).strip()
            if latest:
                return latest
        return seed_token

    def save_latest(self, seed_token, new_token):
        if not seed_token or not new_token:
            return False
        data = self.load()
        key = self.key_for(seed_token)
        existing = data.get(key)
        if isinstance(existing, dict) and str(existing.get("token") or "").strip() == new_token:
            return True
        data[key] = {
            "token": new_token,
            "updated_at": int(time.time()),
        }
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{self.path}.tmp"
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
            return True
        except OSError as exc:
            print(f"保存龙湖 Token 状态文件失败: {type(exc).__name__}")
            return False


class LongforCheckIn:
    HOST = "https://gw2c-hw-open.longfor.com"
    CLOCK_URL = f"{HOST}/lmarketing-task-api-mvc-prod/openapi/task/v1/signature/clock"
    PAGE_INFO_URL = f"{HOST}/lmarketing-task-api-mvc-prod/openapi/task/v1/signature/page-info"
    TOKEN2KEY_URL = f"{HOST}/supera/mine/v2_6_0/token/token2key"
    KEY2TOKEN_URL = f"{HOST}/lmember-lpns-api-prod/api/lpns/auth/v1/key2token"

    SIGN_GAIA_KEY = "c06753f1-3e68-437d-b592-b94656ea5517"
    WALLET_GAIA_KEY = "f4a2290e-c382-45b7-949c-3253d07e9b5b"
    MINI_SIGN_SECRET = "Q74eKtH5LePYfSjIiflUbCL2gxjTa7rF"
    DEFAULT_MINI_SIGN_ACTIVITY_NO = "11111111111686241863606037740000"
    DEFAULT_CHANNEL = "C2"
    DEFAULT_BU_CODE = "C20400"
    DEFAULT_DXRISK_SOURCE = "5"

    DEFAULT_MINI_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.56(0x18003830) NetType/WIFI Language/zh_CN "
        "miniProgram/wx50282644351869da"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    RISK_CODES = ("8040012", "8040013", "8040016", "862101", "801810", "801811", "801812")
    AUTH_CODES = ("801007", "822001")
    AUTH_KEYWORDS = ("未登录", "登录已过期", "登录失效", "重新登录", "请登录", "token失效", "token过期")
    ALREADY_SIGNED_KEYWORDS = ("已签", "不能重复", "今日已")
    REWARD_TYPE_PAIRS = ((20, "成长值"), (30, "珑珠"))

    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, auth, *, proxy="", max_retries=DEFAULT_RETRIES, state_file="", auto_refresh=None):
        raw_auth = auth if isinstance(auth, dict) else {}
        mini_nested = raw_auth.get("mini") if isinstance(raw_auth.get("mini"), dict) else {}
        has_nested_mini = bool(
            str(mini_nested.get("usertoken") or mini_nested.get("x-lf-usertoken") or mini_nested.get("token") or "").strip()
        )

        self.is_legacy_app_only = False
        if has_nested_mini:
            cfg = mini_nested
        else:
            top_channel = str(raw_auth.get("channel") or raw_auth.get("x-lf-channel") or "").strip().upper()
            if top_channel == "L0":
                self.is_legacy_app_only = True
                cfg = {}
            else:
                cfg = raw_auth

        self.name = str(cfg.get("name") or raw_auth.get("name") or "").strip()
        self.seed_token = str(
            cfg.get("usertoken") or cfg.get("x-lf-usertoken") or cfg.get("token") or cfg.get("authtoken") or ""
        ).strip()
        self.channel = str(cfg.get("channel") or cfg.get("x-lf-channel") or self.DEFAULT_CHANNEL).strip() or self.DEFAULT_CHANNEL
        self.bu_code = str(cfg.get("bu_code") or cfg.get("x-lf-bu-code") or self.DEFAULT_BU_CODE).strip() or self.DEFAULT_BU_CODE
        self.gaia_api_key = (
            str(cfg.get("gaia_api_key") or cfg.get("x-gaia-api-key") or self.SIGN_GAIA_KEY).strip() or self.SIGN_GAIA_KEY
        )
        self.dxrisk_source = (
            str(cfg.get("dxrisk_source") or cfg.get("x-lf-dxrisk-source") or self.DEFAULT_DXRISK_SOURCE).strip()
            or self.DEFAULT_DXRISK_SOURCE
        )
        self.dxrisk_token = str(cfg.get("dxrisk_token") or cfg.get("x-lf-dxrisk-token") or "").strip()
        raw_captcha = str(cfg.get("dxrisk_captcha_token") or cfg.get("x-lf-dxrisk-captcha-token") or "").strip()
        self.ignored_stale_captcha = bool(raw_captcha and raw_captcha.lower() != "undefined")
        self.user_agent = (
            str(cfg.get("user_agent") or cfg.get("user-agent") or cfg.get("ua") or self.DEFAULT_MINI_UA).strip()
            or self.DEFAULT_MINI_UA
        )
        self.origin = str(cfg.get("origin") or "https://longzhu.longfor.com").strip() or "https://longzhu.longfor.com"
        self.referer = str(cfg.get("referer") or "https://longzhu.longfor.com/").strip() or "https://longzhu.longfor.com/"
        self.sign_activity_no = (
            str(
                cfg.get("sign_activity_no")
                or os.getenv("LONGFOR_MINI_SIGN_ACTIVITY_NO")
                or os.getenv("LONGFOR_SIGN_ACTIVITY_NO")
                or self.DEFAULT_MINI_SIGN_ACTIVITY_NO
            ).strip()
            or self.DEFAULT_MINI_SIGN_ACTIVITY_NO
        )

        self.proxy = str(proxy or "").strip()
        self.max_retries = max(0, int(max_retries))
        env_refresh = parse_bool_flag(os.getenv("LONGFOR_AUTO_REFRESH"), default=True)
        cfg_refresh = cfg.get("auto_refresh") if "auto_refresh" in cfg else raw_auth.get("auto_refresh")
        self.auto_refresh = (
            parse_bool_flag(auto_refresh, default=True)
            if auto_refresh is not None
            else parse_bool_flag(cfg_refresh, default=env_refresh)
        )

        resolved_state = str(
            state_file or cfg.get("state_file") or raw_auth.get("state_file") or os.getenv("LONGFOR_STATE_FILE") or ""
        ).strip()
        self.state_store = TokenStateStore(resolved_state)
        self.usertoken = self.state_store.get_latest(self.seed_token) if self.seed_token else ""
        self.session = self._build_session(str(cfg.get("cookie") or ""))

    def _build_session(self, raw_cookie):
        session = requests.Session()
        for ck_k, ck_v in self.parse_cookie(raw_cookie).items():
            session.cookies.set(ck_k, ck_v, domain=".longfor.com")
        if self.proxy:
            session.proxies.update({"http": self.proxy, "https": self.proxy})
        return session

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
        code = str(data.get("code") or "")
        msg = str(data.get("message") or data.get("msg") or "")
        if code in cls.AUTH_CODES:
            return True
        return any(kw.lower() in msg.lower() for kw in cls.AUTH_KEYWORDS)

    @classmethod
    def _is_risk_error(cls, data):
        if not isinstance(data, dict):
            return False
        return str(data.get("code") or "") in cls.RISK_CODES

    def _sign_headers(self):
        headers = {
            "x-lf-usertoken": self.usertoken,
            "token": self.usertoken,
            "x-gaia-api-key": self.gaia_api_key,
            "x-lf-channel": self.channel,
            "x-lf-bu-code": self.bu_code,
            "x-lf-dxrisk-source": self.dxrisk_source,
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Origin": self.origin,
            "Referer": self.referer,
            "User-Agent": self.user_agent,
        }
        if self.dxrisk_token:
            headers["x-lf-dxrisk-token"] = self.dxrisk_token
        return headers

    def _request_json(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("LONGFOR_INSECURE_TLS"))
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
                if resp.status_code != 200:
                    return None, f"HTTP {resp.status_code}"
                try:
                    data = resp.json()
                except ValueError:
                    raw_text = (resp.text or "").strip()
                    try:
                        decoded = base64.b64decode(raw_text, validate=True).decode("utf-8")
                        data = json.loads(decoded)
                    except Exception:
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

    def _refresh_token_once(self, token):
        ts = str(int(time.time() * 1000))
        signature = hashlib.md5(f"{ts}&{self.MINI_SIGN_SECRET}".encode()).hexdigest()
        first_headers = {
            "lmToken": token,
            "X-LF-Bucode": self.bu_code,
            "X-LF-Channel": self.channel,
            "X-LF-Api-Version": "v2_6_0",
            "X-LF-App-Version": "2.6.0",
            "X-LONGZHU-TimeStamp": ts,
            "X-LONGZHU-Sign": signature,
            "X-Client-Type": "microApp",
            "User-Agent": self.user_agent,
            "Origin": self.origin,
            "Referer": self.referer,
            "Content-Type": "application/json",
        }
        first, first_err = self._request_json("POST", self.TOKEN2KEY_URL, headers=first_headers, json={})
        if first_err or not isinstance(first, dict):
            return "", f"token2key 请求失败 ({first_err or '响应异常'})"
        first_data = first.get("data")
        key = first_data.get("key") if isinstance(first_data, dict) else ""
        if not isinstance(key, str) or not key.strip():
            code = str(first.get("code") or "")
            msg = str(first.get("message") or first.get("msg") or "").strip()
            detail = f"[{code}] {msg}".strip() if code or msg else "未返回有效 key"
            return "", f"token2key 未返回有效 key ({detail})"

        second_headers = {
            "X-Gaia-Api-Key": self.WALLET_GAIA_KEY,
            "systype": "WALLET",
            "User-Agent": self.user_agent,
            "Content-Type": "application/json",
            "Origin": "https://longball.longhu.net",
            "Referer": "https://longball.longhu.net/",
        }
        second, second_err = self._request_json(
            "POST",
            self.KEY2TOKEN_URL,
            headers=second_headers,
            json={"key": key.strip(), "buCode": self.bu_code, "channel": self.channel},
        )
        if second_err or not isinstance(second, dict):
            return "", f"key2token 请求失败 ({second_err or '响应异常'})"
        second_data = second.get("data")
        if str(second.get("code") or "") != "0000" or not isinstance(second_data, dict):
            code = str(second.get("code") or "")
            msg = str(second.get("message") or second.get("msg") or "").strip()
            detail = f"[{code}] {msg}".strip() if code or msg else "接口返回异常"
            return "", f"key2token 失败 ({detail})"
        new_token = second_data.get("token")
        if not isinstance(new_token, str) or not new_token.strip():
            return "", "key2token 未返回有效 Token"
        return new_token.strip(), ""

    def refresh_login_token(self):
        if not self.auto_refresh:
            return "已关闭 (沿用现有 Token)"

        new_token, err = self._refresh_token_once(self.usertoken)
        if not new_token and self.seed_token and self.usertoken != self.seed_token:
            new_token, err = self._refresh_token_once(self.seed_token)

        if new_token:
            self.usertoken = new_token
            saved = self.state_store.save_latest(self.seed_token, new_token)
            return "续期成功 (已本地持久化)" if saved else "续期成功 (状态文件写入失败)"
        return f"续期未成功 ({err})，沿用现有 Token"

    @staticmethod
    def _extract_today_signed(inner):
        today = datetime.now(CST).date()
        cur_ts = inner.get("current_date_time")
        if cur_ts is not None and not isinstance(cur_ts, bool):
            try:
                ts_int = int(cur_ts)
                if ts_int > 0:
                    today = datetime.fromtimestamp(ts_int / 1000, CST).date()
            except (TypeError, ValueError, OverflowError, OSError):
                pass

        signs = inner.get("seven_days_signs")
        if not isinstance(signs, list):
            return None
        for entry in signs:
            if not isinstance(entry, dict):
                continue
            try:
                ymd = (int(entry["sign_year"]), int(entry["sign_month"]), int(entry["sign_day"]))
            except (KeyError, TypeError, ValueError):
                continue
            if ymd != (today.year, today.month, today.day):
                continue
            raw_status = entry.get("sign_status", 0)
            if isinstance(raw_status, bool):
                return None
            try:
                status_val = int(raw_status)
            except (TypeError, ValueError):
                return None
            return True if status_val == 20 else False if status_val == 10 else None
        return None

    def query_sign_state(self):
        data, err = self._request_json(
            "POST",
            self.PAGE_INFO_URL,
            headers=self._sign_headers(),
            json={"activity_no": self.sign_activity_no},
        )
        if err or not isinstance(data, dict):
            return "error", None, err or "日历响应异常"

        code = str(data.get("code") or "")
        msg = str(data.get("message") or data.get("msg") or "").strip()
        if self._is_auth_error(data):
            return "auth", None, msg or code
        if self._is_risk_error(data):
            return "risk", None, f"[{code}] {msg}".strip() if msg else f"[{code}]"
        if code != "0000" or not isinstance(data.get("data"), dict):
            return "fail", None, f"[{code}] {msg or '日历查询失败'}"
        return "ok", self._extract_today_signed(data["data"]), ""

    def _parse_clock_response(self, data, err):
        if err or not isinstance(data, dict):
            return "error", f"请求失败 ({err or '响应异常'})"

        code = str(data.get("code") or "")
        msg = str(data.get("message") or data.get("msg") or "").strip()
        if code == "0000":
            reward_map = dict(self.REWARD_TYPE_PAIRS)
            inner = data.get("data") if isinstance(data.get("data"), dict) else {}
            rewards = inner.get("reward_info") if isinstance(inner.get("reward_info"), list) else []
            parts = []
            for item in rewards:
                if not isinstance(item, dict):
                    continue
                rtype = reward_map.get(item.get("reward_type"), f"类型{item.get('reward_type')}")
                tag = "(连签)" if item.get("sign_type") == 20 else ""
                parts.append(f"+{item.get('reward_num', 0)}{rtype}{tag}")
            result = ("ok", f"签到成功 ({' / '.join(parts)})") if parts else ("ok_no_detail", "签到成功")
        elif self._is_auth_error(data):
            result = ("auth", f"登录已失效，请在微信小程序「龙湖天街」用 Surge 重新抓包 ({msg or code})")
        elif self._is_risk_error(data):
            missing_dx = "当前凭据缺少 dxrisk_token，请在微信点一次签到重新抓包；" if not self.dxrisk_token else ""
            if code in ("8040012", "8040016"):
                result = (
                    "risk",
                    f"触发顶象滑块验证码 [{code}] ({msg or '需要人工验证'})，{missing_dx}"
                    "本次不重试，请去微信小程序手动签到",
                )
            else:
                result = (
                    "risk",
                    f"触发风控 [{code}]，{missing_dx}请暂停脚本并去微信小程序手动签到 ({msg or '需要人工核实'})",
                )
        elif any(kw in msg for kw in self.ALREADY_SIGNED_KEYWORDS):
            result = ("ok", f"今日已签到 ({msg})")
        else:
            result = ("fail", f"失败 ([{code}] {msg or '未知错误'})")
        return result

    def do_mini_sign(self):
        state, signed, state_err = self.query_sign_state()
        precheck_messages = {
            "auth": ("auth", f"登录已失效，请在微信小程序「龙湖天街」用 Surge 重新抓包 ({state_err})"),
            "risk": ("risk", f"日历查询触发风控 {state_err}，未发送签到请求，请去微信小程序核实"),
            "error": ("error", f"签到日历查询失败 ({state_err})，未发送签到请求"),
            "fail": ("fail", f"签到日历查询异常 ({state_err})，未发送签到请求"),
        }
        if state in precheck_messages:
            return precheck_messages[state]
        if signed is True:
            return "ok", "今日已签到 (日历确认)"

        data, err = self._request_json(
            "POST",
            self.CLOCK_URL,
            headers=self._sign_headers(),
            json={"activity_no": self.sign_activity_no},
        )
        status, sign_msg = self._parse_clock_response(data, err)
        if status in ("ok", "auth", "risk"):
            return status, sign_msg

        _, after_signed, _ = self.query_sign_state()
        if after_signed is True:
            return "ok", "签到成功 (日历确认)"
        if status == "ok_no_detail":
            return "ok", "签到成功 (已到账)"
        return status, sign_msg

    def run(self):
        if self.is_legacy_app_only:
            return "签到跳过: 当前凭据仅含龙湖 App(L0) 通道（已移除 App 签到），请打开微信小程序「龙湖天街」→「日日签」用 Surge 重新抓包"
        if not self.usertoken:
            return "签到失败: 缺少微信小程序(C2)凭据，请打开微信小程序「龙湖天街」→「日日签」使用 Surge 抓包模块获取并写入 LONGFOR_COOKIE"

        if self.ignored_stale_captcha:
            print("提示: 检测到 LONGFOR_COOKIE 中含一次性 dxrisk_captcha_token，已自动忽略以避免重放过期滑块凭证")

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))

        refresh_msg = self.refresh_login_token()
        rows.append(("Token续期", refresh_msg))

        _, sign_msg = self.do_mini_sign()
        rows.append(("小程序签到(C2)", sign_msg))

        return "\n".join(f"{label}: {value}" for label, value in rows)


def parse_max_retries():
    raw = (os.getenv("LONGFOR_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return LongforCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("LONGFOR_COOKIE")
        or os.getenv("longfor_cookie")
        or os.getenv("LONGFOR_AUTH")
        or os.getenv("LHTJ_COOKIE")
        or os.getenv("LONGFOR_COOKIES")
        or ""
    ).strip()
    default_proxy = (os.getenv("LONGFOR_PROXY") or os.getenv("longfor_proxy") or "").strip()
    if not raw:
        return []

    def _normalize_item(item):
        if isinstance(item, dict):
            return {
                "auth": item,
                "proxy": str(item.get("proxy", "")).strip() or default_proxy,
            }
        text = str(item).strip()
        if not text:
            return None
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return _normalize_item(parsed)
            except json.JSONDecodeError:
                pass
        return {"auth": {"usertoken": text}, "proxy": default_proxy}

    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("LONGFOR") or data.get("accounts") or [data]
        if isinstance(data, list):
            accounts = []
            for item in data:
                norm = _normalize_item(item)
                if norm and norm["auth"]:
                    accounts.append(norm)
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    accounts = []
    for part in parts:
        norm = _normalize_item(part)
        if norm and norm["auth"]:
            accounts.append(norm)
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 LONGFOR_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = LongforCheckIn(
                acc["auth"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {LongforCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("LONGFOR_NOTIFY_TITLE", "龙湖小程序每日签到").strip() or "龙湖小程序每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
