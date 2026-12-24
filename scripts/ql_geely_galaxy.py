#!/usr/bin/env python3
"""
new Env('吉利银河每日签到');
cron: 0 5 0 * * *

独立版吉利银河 App (geely.com) 每日签到与积分查询脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. GEELY_GALAXY_TOKEN (必填, 同时兼容 GEELY_GALAXY_COOKIE / JLYH_TOKEN / jlyh)
   - 单账号方式 A (JSON, 推荐 / Surge 自动推送格式):
     [{"refreshToken": "...", "deviceSN": "...", "name": "主号"}]
   - 单账号方式 B (文本格式, 兼容社区 jlyh 变量):
     refreshToken值&deviceSN值
     (可选「备注#refreshToken值&deviceSN值」)
   - 多账号: JSON 数组, 或每行一个账号 (支持换行或 @@ 分隔, 避免与内部 & 冲突)
2. GEELY_GALAXY_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
3. GEELY_GALAXY_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
4. GEELY_GALAXY_STATE_FILE (可选)
   - refreshToken 滚动续期本地缓存路径, 默认同目录 .ql_geely_galaxy_state.json (权限 0600)
5. GEELY_GALAXY_AUTO_LIKE (可选)
   - 是否自动完成签到前置「社区内容点赞」任务, 默认 true (设为 false 关闭)
6. GEELY_GALAXY_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「吉利银河每日签到」

安全说明:
- 所有请求仅发往吉利银河官方域名 (galaxy-user-api.geely.com / galaxy-app.geely.com / galaxy-api-gw-toc.geely.com)
- 阿里云网关 X-Ca-Signature 签名完全在本地通过标准 HMAC-SHA256 计算, 不依赖任何第三方签名服务
"""

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote, urlparse
import uuid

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


class RefreshTokenStateStore:
    """安全地将滚动续期后的 refreshToken 持久化到本地 JSON 文件 (权限 0600)。"""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_geely_galaxy_state.json")

    @staticmethod
    def key_for(seed_refresh_token, device_sn=""):
        raw = f"{seed_refresh_token}|{device_sn}"
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_latest(self, seed_refresh_token, device_sn=""):
        if not seed_refresh_token:
            return ""
        data = self.load()
        entry = data.get(self.key_for(seed_refresh_token, device_sn))
        if isinstance(entry, dict) and entry.get("refresh_token"):
            latest = str(entry["refresh_token"]).strip()
            if latest:
                return latest
        return seed_refresh_token

    def save_latest(self, seed_refresh_token, device_sn, new_refresh_token):
        if not seed_refresh_token or not new_refresh_token:
            return False
        data = self.load()
        key = self.key_for(seed_refresh_token, device_sn)
        existing = data.get(key)
        if isinstance(existing, dict) and str(existing.get("refresh_token") or "").strip() == new_refresh_token:
            return True
        data[key] = {
            "refresh_token": new_refresh_token,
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
            print(f"保存吉利银河 refreshToken 状态文件失败: {type(exc).__name__}")
            return False


class GeelyGalaxyCheckIn:
    USER_HOST = "galaxy-user-api.geely.com"
    APP_HOST = "galaxy-app.geely.com"
    TOC_HOST = "galaxy-api-gw-toc.geely.com"

    USER_APP_KEY = "204179735"
    USER_APP_SECRET = "UhmsX3xStU4vrGHGYtqEXahtkYuQncMf"
    SIGN_APP_KEY = "204453306"
    SIGN_APP_SECRET = "uUwSi6m9m8Nx3Grx7dQghyxMpOXJKDGu"
    TOC_APP_KEY = "204603894"
    TOC_APP_SECRET = "7u0xOUf41RRyVyJSVcSx2ofL6R7pGNkj"

    EP_LOGIN_REFRESH = "/api/v1/login/refresh"
    EP_SIGN_STATE = "/app/v1/sign/state"
    EP_CHECK_DAILY_UPVOTE = "/app/v1/sign/checkDailyUpvote"
    EP_SIGN_ADD = "/app/v1/sign/add"
    EP_SIGN_BASE_DATA = "/app/v1/sign/getBaseData"
    EP_OPEN_MYSTERY_BOX = "/app/v1/sign/openMysteryBox"
    EP_POINTS_GET = "/h5/v1/points/get"
    EP_TOPIC_PAGE = "/h5/v1/topic/page"
    EP_TOPIC_CONTENT_PAGE = "/h5/v1/topic/content/page"
    EP_CONTENT_CREATE_UPVOTE = "/h5/v1/square/content/createUpvote"

    DEFAULT_APP_VERSION = "2.0.0"
    DEFAULT_PLATFORM = "Android"
    TENANT_ID = "569001701001"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    _DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    _MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    def __init__(self, account, *, proxy="", max_retries=DEFAULT_RETRIES, state_file="", auto_like=True):
        cfg = account if isinstance(account, dict) else {}
        self.name = str(cfg.get("name") or cfg.get("nickname") or "").strip()
        self.seed_refresh_token = str(cfg.get("refreshToken") or cfg.get("refresh_token") or "").strip()
        self.device_sn = str(cfg.get("deviceSN") or cfg.get("device_sn") or cfg.get("gl_dev_id") or "").strip()
        self.app_version = str(cfg.get("appVersion") or cfg.get("app_version") or self.DEFAULT_APP_VERSION).strip()
        self.platform = str(cfg.get("platform") or self.DEFAULT_PLATFORM).strip() or self.DEFAULT_PLATFORM
        self.dev_model = str(cfg.get("devModel") or cfg.get("gl_dev_model") or "").strip()
        self.dev_brand = str(cfg.get("devBrand") or cfg.get("gl_dev_brand") or "").strip()
        self.os_version = str(cfg.get("osVersion") or cfg.get("gl_os_version") or "").strip()
        self.app_build = str(cfg.get("appBuild") or cfg.get("gl_app_build") or "").strip()
        raw_auto_like = cfg.get("autoLike", cfg.get("auto_like", auto_like))
        self.auto_like = self._parse_bool(raw_auto_like, default=bool(auto_like))

        self.proxy = str(cfg.get("proxy") or proxy or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.state_store = RefreshTokenStateStore(state_file)
        self.refresh_token = self.state_store.get_latest(self.seed_refresh_token, self.device_sn)
        self.access_token = ""
        self.refresh_expire_at = 0.0
        self.refresh_rotated = False
        self._last_sign_need_upvote = False

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def _parse_bool(value, *, default=True):
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        raw = str(value).strip().lower()
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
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

    @staticmethod
    def _to_optional_int(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _format_date_and_timestamp(cls):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        day_name = cls._DAYS[now.weekday()]
        month_name = cls._MONTHS[now.month - 1]
        date_str = f"{day_name}, {now.day:02d} {month_name} {now.year} {now.hour:02d}:{now.minute:02d}:{now.second:02d} GMT"
        timestamp = str(int(now.timestamp()) * 1000)
        return date_str, timestamp

    @staticmethod
    def _sort_query_params(path):
        if "?" not in path:
            return path
        base, query = path.split("?", 1)
        params = [p for p in query.split("&") if p]
        params.sort()
        return f"{base}?{'&'.join(params)}" if params else base

    @staticmethod
    def _content_md5(body_str):
        return base64.b64encode(hashlib.md5(body_str.encode()).digest()).decode("ascii")

    @classmethod
    def _calculate_signature(cls, *, method, accept, content_md5, content_type, date_str, app_key, nonce, timestamp, path):
        sorted_path = cls._sort_query_params(path)
        string_to_sign = (
            f"{method}\n"
            f"{accept}\n"
            f"{content_md5}\n"
            f"{content_type}\n"
            f"{date_str}\n"
            f"x-ca-key:{app_key}\n"
            f"x-ca-nonce:{nonce}\n"
            f"x-ca-timestamp:{timestamp}\n"
            f"{sorted_path}"
        )
        secret = cls.USER_APP_SECRET if app_key == cls.USER_APP_KEY else cls.SIGN_APP_SECRET
        digest = hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
        return base64.b64encode(digest).decode("ascii")

    @classmethod
    def _calculate_toc_signature(cls, *, method, accept, content_type, nonce, timestamp, path):
        sorted_path = cls._sort_query_params(path)
        string_to_sign = (
            f"{method}\n"
            f"{accept}\n"
            f"\n"
            f"{content_type}\n"
            f"\n"
            f"X-Ca-Key:{cls.TOC_APP_KEY}\n"
            f"X-Ca-Nonce:{nonce}\n"
            f"X-Ca-Signature-Method:HmacSHA256\n"
            f"X-Ca-Timestamp:{timestamp}\n"
            f"{sorted_path}"
        )
        digest = hmac.new(cls.TOC_APP_SECRET.encode(), string_to_sign.encode(), hashlib.sha256).digest()
        return base64.b64encode(digest).decode("ascii")

    def _build_toc_headers(self, *, method, path, extra_headers=None):
        accept = "application/json; charset=utf-8"
        content_type = "application/json;charset=UTF-8"
        nonce = str(uuid.uuid4())
        timestamp = str(int(time.time() * 1000))
        signature = self._calculate_toc_signature(
            method=method.upper(),
            accept=accept,
            content_type=content_type,
            nonce=nonce,
            timestamp=timestamp,
            path=path,
        )
        headers = {
            "Accept": accept,
            "content-type": content_type,
            "X-Ca-Key": self.TOC_APP_KEY,
            "X-Ca-Nonce": nonce,
            "X-Ca-Signature-Method": "HmacSHA256",
            "X-Ca-Timestamp": timestamp,
            "X-Ca-Signature-Headers": "X-Ca-Key,X-Ca-Timestamp,X-Ca-Nonce,X-Ca-Signature-Method",
            "X-Ca-Signature": signature,
            "appId": "galaxy-app",
            "appVersion": self.app_version,
            "platform": self.platform,
            "deviceSN": self.device_sn,
            "Cache-Control": "no-cache",
            "Accept-Encoding": "gzip",
        }
        if self.access_token:
            headers["token"] = self.access_token
            headers["Authorization"] = self.access_token
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def _build_headers(self, *, method, app_key, path, body_str="", method_type="6", extra_headers=None):
        date_str, timestamp = self._format_date_and_timestamp()
        nonce = str(uuid.uuid4())
        accept = "application/json; charset=utf-8"
        is_post = method.upper() == "POST"
        content_type = "application/json; charset=utf-8" if is_post else "application/x-www-form-urlencoded; charset=utf-8"
        content_md5 = self._content_md5(body_str) if body_str else ""

        signature = self._calculate_signature(
            method=method.upper(),
            accept=accept,
            content_md5=content_md5,
            content_type=content_type,
            date_str=date_str,
            app_key=app_key,
            nonce=nonce,
            timestamp=timestamp,
            path=path,
        )

        platform_lower = self.platform.lower()
        headers = {
            "date": date_str,
            "x-ca-signature": signature,
            "x-ca-nonce": nonce,
            "x-ca-key": app_key,
            "ca_version": "1",
            "accept": accept,
            "x-ca-timestamp": timestamp,
            "x-ca-signature-headers": "x-ca-key,x-ca-nonce,x-ca-timestamp",
            "content-type": content_type,
            "user-agent": "ALIYUN-ANDROID-UA" if platform_lower == "android" else "ALIYUN-IOS-UA",
            "deviceSN": self.device_sn,
            "txCookie": "",
            "appId": "galaxy-app",
            "appVersion": self.app_version,
            "platform": self.platform,
            "Cache-Control": "no-cache",
            "Connection": "Keep-Alive",
            "Accept-Encoding": "gzip",
            "gl_dev_id": self.device_sn,
            "gl_dev_platform": platform_lower,
            "gl_app_version": self.app_version,
        }
        if self.dev_model:
            headers["gl_dev_model"] = self.dev_model
        if self.dev_brand:
            headers["gl_dev_brand"] = self.dev_brand
        if self.os_version:
            headers["gl_os_version"] = self.os_version
        if self.app_build:
            headers["gl_app_build"] = self.app_build

        if app_key == self.USER_APP_KEY:
            headers["usetoken"] = "true"
            headers["tenantid"] = self.TENANT_ID
            headers["svcsid"] = ""
        else:
            headers["usetoken"] = "1"
            headers["x-refresh-token"] = "true"
            headers["sweet_security_info"] = json.dumps(
                {"appVersion": self.app_version, "platform": platform_lower},
                separators=(",", ":"),
            )
            headers["methodtype"] = str(method_type)
            headers["contenttype"] = "application/json"

        if is_post:
            headers["x-ca-appcode"] = "SWGeelyCode"
        if content_md5:
            headers["content-md5"] = content_md5
        if self.access_token:
            headers["token"] = self.access_token
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def _request_json(self, method, host, path, *, app_key, body_dict=None, method_type="6", extra_headers=None):
        body_str = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":")) if body_dict is not None else ""
        url = f"https://{host}{path}"
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(self.max_retries + 1):
            if app_key == self.TOC_APP_KEY:
                headers = self._build_toc_headers(method=method, path=path, extra_headers=extra_headers)
            else:
                headers = self._build_headers(
                    method=method,
                    app_key=app_key,
                    path=path,
                    body_str=body_str,
                    method_type=method_type,
                    extra_headers=extra_headers,
                )
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers=headers,
                    data=body_str.encode() if body_str else None,
                    timeout=self.TIMEOUT,
                    verify=resolve_tls_verify("GEELY_GALAXY_INSECURE_TLS"),
                    allow_redirects=False,
                )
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
                    ca_err = resp.headers.get("X-Ca-Error-Message") or resp.text.strip()[:80]
                    return None, f"HTTP {resp.status_code}: {ca_err or '非 JSON 响应'}"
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

    def _try_refresh_with(self, rt):
        path = f"{self.EP_LOGIN_REFRESH}?refreshToken={quote(rt, safe='')}"
        data, err = self._request_json("GET", self.USER_HOST, path, app_key=self.USER_APP_KEY)
        if err:
            return False, err
        code = data.get("code")
        dto = (data.get("data") or {}).get("centerTokenDto") or {}
        token = str(dto.get("token") or "").strip()
        if code not in ("success", 0, "0") or not token:
            msg = str(data.get("message") or data.get("msg") or f"code={code}").strip()
            return False, msg

        self.access_token = token
        new_rt = str(dto.get("refreshToken") or "").strip()
        if new_rt and new_rt != rt:
            self.refresh_token = new_rt
            self.refresh_rotated = self.state_store.save_latest(self.seed_refresh_token, self.device_sn, new_rt)
        else:
            self.refresh_token = rt

        refresh_expire = dto.get("refreshExpireAt")
        if isinstance(refresh_expire, (int, float)) and refresh_expire > 0:
            self.refresh_expire_at = refresh_expire / 1000 if refresh_expire > 10**11 else float(refresh_expire)
        return True, ""

    def refresh_session(self):
        ok, err = self._try_refresh_with(self.refresh_token)
        if not ok and self.refresh_token != self.seed_refresh_token:
            ok, fallback_err = self._try_refresh_with(self.seed_refresh_token)
            if ok:
                return True, ""
            return False, fallback_err or err
        return ok, err

    def fetch_sign_state(self):
        data, err = self._request_json("GET", self.APP_HOST, self.EP_SIGN_STATE, app_key=self.SIGN_APP_KEY)
        if err:
            return None, err
        if data.get("code") not in (0, "0", "success"):
            msg = str(data.get("message") or data.get("msg") or f"code={data.get('code')}").strip()
            return None, msg
        return data.get("data") is True, ""

    def check_daily_upvote(self):
        data, err = self._request_json(
            "POST",
            self.TOC_HOST,
            self.EP_CHECK_DAILY_UPVOTE,
            app_key=self.TOC_APP_KEY,
            body_dict={},
        )
        if err:
            return None, err
        code = data.get("code")
        if code not in (0, "0", "success", "SUCCESS", 200, "200"):
            msg = str(data.get("message") or data.get("msg") or f"code={code}").strip()
            return None, msg
        val = data.get("data")
        done = val is True or val == 1 or (isinstance(val, str) and val.strip().lower() == "true")
        return done, ""

    def fetch_community_candidates(self, *, max_topics=3, page_size=10):
        topics_resp, err = self._request_json(
            "POST",
            self.APP_HOST,
            self.EP_TOPIC_PAGE,
            app_key=self.SIGN_APP_KEY,
            body_dict={"pageNum": 1, "pageSize": max(max_topics, 5), "status": 1},
        )
        if err:
            return [], err
        if topics_resp.get("code") not in (0, "0", "success", "SUCCESS", 200, "200"):
            msg = str(topics_resp.get("message") or topics_resp.get("msg") or f"code={topics_resp.get('code')}").strip()
            return [], msg

        topic_list = ((topics_resp.get("data") or {}).get("list")) if isinstance(topics_resp.get("data"), dict) else []
        if not isinstance(topic_list, list) or not topic_list:
            return [], "社区话题列表为空"

        candidates = []
        seen = set()
        last_err = ""
        for topic in topic_list[:max_topics]:
            if not isinstance(topic, dict):
                continue
            topic_id = topic.get("id")
            if topic_id is None or str(topic_id).strip() == "":
                continue
            posts_resp, posts_err = self._request_json(
                "POST",
                self.APP_HOST,
                self.EP_TOPIC_CONTENT_PAGE,
                app_key=self.SIGN_APP_KEY,
                body_dict={
                    "id": topic_id,
                    "pageNum": 1,
                    "pageSize": page_size,
                    "sort": 1,
                    "types": [9, 10, 23],
                },
            )
            if posts_err:
                last_err = posts_err
                continue
            if posts_resp.get("code") not in (0, "0", "success", "SUCCESS", 200, "200"):
                last_err = str(
                    posts_resp.get("message") or posts_resp.get("msg") or f"code={posts_resp.get('code')}"
                ).strip()
                continue
            items = ((posts_resp.get("data") or {}).get("list")) if isinstance(posts_resp.get("data"), dict) else []
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or item.get("delete") is True or item.get("isUpvote") is True:
                    continue
                sub = next(
                    (item.get(k) for k in ("dynamic", "longtext", "video") if isinstance(item.get(k), dict)),
                    {},
                )
                if sub.get("delete") is True or sub.get("isUpvote") is True:
                    continue
                cid = str(item.get("contentId") or sub.get("id") or "").strip()
                if cid and cid not in seen:
                    seen.add(cid)
                    candidates.append(cid)
            if len(candidates) >= 5:
                break
        return candidates, ("" if candidates else (last_err or "未找到可点赞的社区内容"))

    def create_content_upvote(self, content_id):
        data, err = self._request_json(
            "POST",
            self.APP_HOST,
            self.EP_CONTENT_CREATE_UPVOTE,
            app_key=self.SIGN_APP_KEY,
            body_dict={"id": str(content_id), "needCache": "0"},
            method_type="3",
            extra_headers={"needCache": "0"},
        )
        if err:
            return "error", err

        code = data.get("code")
        code_str = str(code or "").strip()
        msg = str(data.get("message") or data.get("msg") or "").strip()

        if code in (0, "0", "success", "SUCCESS", 200, "200"):
            payload = data.get("data")
            val = payload.get("value") if isinstance(payload, dict) and "value" in payload else None
            if val is False or (isinstance(val, str) and val.strip().lower() == "false"):
                return "error", msg or "接口返回点赞失败"
            return "ok", ""
        if code_str == "R00100":
            result = ("ok", msg or "R00100")
        elif code_str == "R00001":
            result = ("risk", "触发版本校验 (R00001: 当前版本过低，请更新 appVersion)")
        elif code_str.startswith("R00") or code_str in ("user-login-invalid-expired", "token.unchecked"):
            result = ("risk", f"触发风控或登录态异常 ({code_str}: {msg or '请在 App 手动完成点赞并签到'})")
        elif any(kw in msg for kw in ("已点赞", "已经点赞", "重复")):
            result = ("already", msg or "已点赞")
        else:
            result = ("error", msg or f"code={code}")
        return result

    def complete_daily_upvote(self):
        candidates, err = self.fetch_community_candidates()
        if not candidates:
            return False, f"获取社区内容失败 ({err or '列表为空'})"

        last_err = "点赞未成功"
        for idx, cid in enumerate(candidates[:3]):
            if idx > 0:
                time.sleep(1)
            status, detail = self.create_content_upvote(cid)
            if status == "ok":
                extra = f"，{detail}" if detail else ""
                return True, f"已自动点赞 (内容 {cid}{extra})"
            if status == "risk":
                return False, detail
            last_err = f"内容 {cid}: {detail}"
        return False, f"自动点赞失败 ({last_err})"

    def fetch_sign_base_data(self):
        data, err = self._request_json("GET", self.APP_HOST, self.EP_SIGN_BASE_DATA, app_key=self.SIGN_APP_KEY)
        if err:
            return None, err
        if data.get("code") not in (0, "0", "success"):
            msg = str(data.get("message") or data.get("msg") or f"code={data.get('code')}").strip()
            return None, msg
        payload = data.get("data")
        return (payload if isinstance(payload, dict) else {}), ""

    def open_mystery_box(self, box_id):
        data, err = self._request_json(
            "POST",
            self.APP_HOST,
            self.EP_OPEN_MYSTERY_BOX,
            app_key=self.SIGN_APP_KEY,
            body_dict={"id": box_id},
            method_type="7",
        )
        if err:
            return False, err
        code = data.get("code")
        msg = str(data.get("message") or data.get("msg") or "").strip()
        if code in (0, "0", "success"):
            payload = data.get("data") or {}
            prize = str(payload.get("prizeContent") or "").strip() if isinstance(payload, dict) else ""
            return True, prize or "已开启"
        return False, msg or f"code={code}"

    def submit_sign(self):
        self._last_sign_need_upvote = False
        data, err = self._request_json(
            "POST",
            self.APP_HOST,
            self.EP_SIGN_ADD,
            app_key=self.SIGN_APP_KEY,
            body_dict={"signType": 0},
            method_type="6",
        )
        if err:
            return False, f"失败 ({err})", []
        code = data.get("code")
        code_str = str(code or "").strip()
        msg = str(data.get("message") or data.get("msg") or "").strip()
        if code in (0, "0", "success"):
            payload = data.get("data")
            notes = []
            pops = []
            if isinstance(payload, dict):
                reward = self._to_optional_int(
                    payload.get("points") or payload.get("rewardPoints") or payload.get("score")
                )
                days = self._to_optional_int(payload.get("continuousDays") or payload.get("signDays"))
                if reward is not None and reward > 0:
                    notes.append(f"+{reward} 积分")
                if days is not None and days > 0:
                    notes.append(f"连续 {days} 天")
                raw_pops = payload.get("mysteryBoxPops")
                if isinstance(raw_pops, list):
                    pops = [p for p in raw_pops if isinstance(p, dict)]
            suffix = f" ({'，'.join(notes)})" if notes else ""
            return True, f"签到成功{suffix}", pops
        if any(kw in msg for kw in ("已签到", "已签", "重复")):
            return True, "今日已签到", []
        if code_str == "USER_SIGN_000026" or "社区内容点赞" in msg:
            self._last_sign_need_upvote = True
        return False, f"失败 ({msg or f'code={code}'})", []

    def _perform_daily_sign(self, rows):
        signed, state_err = self.fetch_sign_state()
        if signed is True:
            rows.append(("签到结果", "今日已签到"))
            return []
        if state_err:
            print(f"[警告] 查询今日签到状态失败 ({state_err})，继续尝试签到")

        upvoted, upvote_check_err = self.check_daily_upvote()
        did_auto_upvote = False
        upvote_note = ""
        if upvoted is True:
            upvote_note = "今日已完成"
        elif upvoted is False:
            if self.auto_like:
                like_ok, like_msg = self.complete_daily_upvote()
                did_auto_upvote = like_ok
                upvote_note = like_msg
                if like_ok:
                    time.sleep(1.5)
            else:
                upvote_note = "未完成 (已关闭 GEELY_GALAXY_AUTO_LIKE 自动点赞)"
        elif upvote_check_err:
            print(f"[警告] 查询每日点赞前置状态失败 ({upvote_check_err})，继续尝试签到")

        if upvoted is False and not did_auto_upvote:
            if upvote_note:
                rows.append(("前置点赞", upvote_note))
            rows.append(("签到结果", "未签到 (请先完成社区内容点赞)"))
            return []

        sign_ok, sign_msg, sign_pops = self.submit_sign()
        if not sign_ok and self._last_sign_need_upvote and self.auto_like and not did_auto_upvote:
            print("[提示] 签到提示需先完成社区内容点赞，尝试自动点赞后重试签到")
            like_ok, like_msg = self.complete_daily_upvote()
            upvote_note = like_msg
            if like_ok:
                time.sleep(1.5)
                _, sign_msg, sign_pops = self.submit_sign()

        if upvote_note:
            rows.append(("前置点赞", upvote_note))
        rows.append(("签到结果", sign_msg))
        return sign_pops

    def _process_mystery_boxes(self, sign_pops, base_data):
        notes = []
        handled_ids = set()
        pending_boxes = []

        for pop in sign_pops:
            box_id = str(pop.get("id") or pop.get("userMysteryBoxId") or "").strip()
            title = str(pop.get("mysteryBoxTitle") or pop.get("title") or "签到盲盒").strip()
            prize = str(pop.get("prizeContent") or "").strip()
            if pop.get("mysteryBoxType") == 1 and prize:
                notes.append(f"{title}: 已自动开箱 ({prize})")
                if box_id:
                    handled_ids.add(box_id)
            elif box_id and box_id not in handled_ids:
                pending_boxes.append((box_id, title))

        box_vos = base_data.get("boxVos") if isinstance(base_data, dict) else None
        next_progress = ""
        if isinstance(box_vos, list):
            for box in box_vos:
                if not isinstance(box, dict):
                    continue
                title = str(box.get("title") or "签到盲盒").strip()
                state = box.get("mysteryBoxState")
                open_state = box.get("mysteryBoxOpenState")
                box_id = str(box.get("userMysteryBoxId") or box.get("id") or "").strip()
                if state == 1 and open_state == 0 and box_id and box_id not in handled_ids:
                    pending_boxes.append((box_id, title))
                elif state == 0 and not next_progress:
                    remain = self._to_optional_int(box.get("remainDay"))
                    if remain is not None and remain >= 0:
                        next_progress = f"{title} 还剩 {remain} 天开启"

        opened_count = 0
        for box_id, title in pending_boxes:
            if box_id in handled_ids or opened_count >= 5:
                continue
            handled_ids.add(box_id)
            opened_count += 1
            time.sleep(1)
            ok, result = self.open_mystery_box(box_id)
            if ok:
                notes.append(f"{title}: 开启成功 ({result})")
            else:
                notes.append(f"{title}: 未开启 ({result}，可在 App 手动开启)")

        if next_progress:
            notes.append(next_progress)
        return "；".join(notes)

    def fetch_points(self):
        data, err = self._request_json("GET", self.APP_HOST, self.EP_POINTS_GET, app_key=self.SIGN_APP_KEY)
        if err:
            return None, err
        if data.get("code") not in (0, "0", "success"):
            msg = str(data.get("message") or data.get("msg") or f"code={data.get('code')}").strip()
            return None, msg
        payload = data.get("data") or {}
        if isinstance(payload, dict):
            return self._to_optional_int(payload.get("availablePoints")), ""
        return None, ""

    def run(self):
        if not self.seed_refresh_token or not self.device_sn:
            return "签到失败: GEELY_GALAXY_TOKEN 缺少 refreshToken 或 deviceSN，请通过 Surge 抓包或按「refreshToken&deviceSN」配置"

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))

        ok, refresh_err = self.refresh_session()
        if not ok:
            rows.append(
                (
                    "签到结果",
                    f"刷新登录态失败 ({refresh_err})，refreshToken 可能已失效，请重新打开吉利银河 App 抓包更新",
                )
            )
            return "\n".join(f"{k}: {v}" for k, v in rows)

        if self.refresh_rotated or self.refresh_expire_at > 0:
            parts = []
            if self.refresh_rotated:
                parts.append("refreshToken 已自动滚动缓存")
            if self.refresh_expire_at > 0:
                remain_days = (self.refresh_expire_at - time.time()) / 86400
                if remain_days > 0:
                    warn = " ⚠️ 即将过期" if remain_days < 7 else ""
                    parts.append(f"剩余约 {remain_days:.1f} 天{warn}")
            if parts:
                rows.append(("凭证状态", "，".join(parts)))

        sign_pops = self._perform_daily_sign(rows)

        base_data, _ = self.fetch_sign_base_data()
        continue_days = self._to_optional_int((base_data or {}).get("continueDays"))
        if continue_days is not None and continue_days > 0:
            rows.append(("连续签到", f"{continue_days} 天"))

        box_summary = self._process_mystery_boxes(sign_pops, base_data)
        if box_summary:
            rows.append(("连签盲盒", box_summary))

        points, points_err = self.fetch_points()
        if points is not None:
            rows.append(("可用积分", str(points)))
        elif points_err:
            rows.append(("可用积分", f"查询失败 ({points_err})"))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def parse_max_retries():
    raw = (os.getenv("GEELY_GALAXY_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return GeelyGalaxyCheckIn.DEFAULT_RETRIES


def parse_auto_like():
    return GeelyGalaxyCheckIn._parse_bool(os.getenv("GEELY_GALAXY_AUTO_LIKE"), default=True)


def _parse_text_account(line, default_proxy):
    name = ""
    text = line.strip()
    if "#" in text and "&" in text.split("#", 1)[1]:
        name, text = text.split("#", 1)
        name, text = name.strip(), text.strip()
    parts = [p.strip() for p in text.split("&", 1)]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return {
        "name": name,
        "refreshToken": parts[0],
        "deviceSN": parts[1],
        "proxy": default_proxy,
    }


def load_accounts():
    raw = (
        os.getenv("GEELY_GALAXY_TOKEN")
        or os.getenv("GEELY_GALAXY_COOKIE")
        or os.getenv("JLYH_TOKEN")
        or os.getenv("jlyh")
        or ""
    ).strip()
    default_proxy = (os.getenv("GEELY_GALAXY_PROXY") or os.getenv("geely_galaxy_proxy") or "").strip()
    if not raw:
        return []

    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("GEELY_GALAXY") or data.get("accounts") or [data]
        if isinstance(data, list):
            accounts = []
            for item in data:
                if isinstance(item, dict):
                    merged = dict(item)
                    merged.setdefault("proxy", default_proxy)
                    accounts.append(merged)
                elif isinstance(item, str):
                    parsed = _parse_text_account(item, default_proxy)
                    if parsed:
                        accounts.append(parsed)
            return accounts

    chunks = raw.splitlines() if "\n" in raw else re.split(r"@@+", raw)
    accounts = []
    for chunk in chunks:
        line = chunk.strip()
        if not line:
            continue
        parsed = _parse_text_account(line, default_proxy)
        if parsed:
            accounts.append(parsed)
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 GEELY_GALAXY_TOKEN (或 jlyh)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    state_file = (os.getenv("GEELY_GALAXY_STATE_FILE") or "").strip()
    auto_like = parse_auto_like()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = GeelyGalaxyCheckIn(
                acc,
                max_retries=max_retries,
                state_file=state_file,
                auto_like=auto_like,
            ).run()
        except Exception as exc:
            res = f"签到异常: {GeelyGalaxyCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("GEELY_GALAXY_NOTIFY_TITLE", "吉利银河每日签到").strip() or "吉利银河每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
