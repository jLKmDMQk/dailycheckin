#!/usr/bin/env python3
"""
new Env('MeowVPS 每日签到');
cron: 0 5 0 * * *

独立版 MeowVPS (meowvps.com) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. MEOWVPS_COOKIE (支持 Cookie 或账号密码 JSON, 同时兼容 MEOWVPS_ACCOUNTS / MEOWVPS_COOKIES)
   - 方式 A (推荐, 账号密码自动登录 + 本地会话缓存免重抓):
     [{"username": "你的用户名", "password": "你的密码", "name": "主号"}]
     也可直接配置单账号环境变量 MEOWVPS_USERNAME + MEOWVPS_PASSWORD (可选 MEOWVPS_NAME)
   - 方式 B (Cookie 字符串, 兼容浏览器复制或配套 Surge 模块自动抓包):
     meow_session=...; ...
     或 JSON 数组:
     [{"cookie": "meow_session=...; ...", "ua": "Mozilla/5.0 ...", "proxy": "http://127.0.0.1:7890"}]
   - 多账号: JSON 数组, 或每行一个 Cookie (支持 备注#Cookie, 以及青龙多条同名变量自动 & 拼接)
2. MEOWVPS_STATE_FILE (可选)
   - 自动登录会话 Cookie 持久化文件路径, 默认同目录 .ql_meowvps_state.json (权限 0600, 绝不保存密码)
3. MEOWVPS_UA (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先, 建议与抓包浏览器一致)
4. MEOWVPS_IMPERSONATE (可选)
   - curl_cffi 浏览器 TLS 指纹, 默认 chrome136 (未安装 curl_cffi 时自动回退 requests)
5. MEOWVPS_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
6. MEOWVPS_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (仅对幂等 GET 重试, 登录 POST 绝不重试)
7. MEOWVPS_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「MeowVPS 每日签到」

安全说明:
- 所有请求仅发往 MeowVPS 官方域名 (meowvps.com), Cookie 严格绑定域名且关闭自动跨站重定向
- 本地会话状态文件权限为 0600, 仅保存 meowvps.com 会话 Cookie, 绝不保存账号密码
"""

import hashlib
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import urlparse

import requests
import urllib3

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None


ERROR_MESSAGES = {
    "login_required": "登录态已失效，请重新登录或更新 Cookie",
    "invalid_credentials": "用户名或密码错误，或账户已被禁用",
    "disabled": "该账户已被禁用",
    "bad_origin": "请求来源校验失败 (bad_origin)",
    "too_many_requests": "请求过于频繁，请稍后再试",
    "not_configured": "站点账户系统暂不可用",
    "bad_username": "用户名格式不符合要求",
    "bad_password": "密码长度不符合要求",
}


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def load_ql_notify():
    os.environ["HITOKOTO"] = "false"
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
                print(f"加载青龙通知模块 {file_path} 失败: {type(exc).__name__}")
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


class SessionStateStore:
    """安全地将 meowvps.com 会话 Cookie 持久化到本地 JSON 文件 (权限 0600, 不存密码)."""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_meowvps_state.json")

    @staticmethod
    def key_for(username):
        return hashlib.sha256(str(username or "").strip().lower().encode()).hexdigest()[:24]

    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_cookies(self, username):
        if not username:
            return {}
        data = self.load()
        entry = data.get(self.key_for(username))
        if isinstance(entry, dict) and isinstance(entry.get("cookies"), dict):
            return {
                str(k).strip(): str(v).strip()
                for k, v in entry["cookies"].items()
                if str(k).strip() and str(v).strip()
            }
        return {}

    def save_cookies(self, username, cookies):
        if not username or not isinstance(cookies, dict) or not cookies:
            return False
        cleaned = {
            str(k).strip(): str(v).strip()
            for k, v in cookies.items()
            if str(k).strip() and str(v).strip()
        }
        if not cleaned:
            return False
        data = self.load()
        key = self.key_for(username)
        existing = data.get(key)
        if isinstance(existing, dict) and existing.get("cookies") == cleaned:
            return True
        data[key] = {
            "cookies": cleaned,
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
            print(f"保存 MeowVPS 会话状态文件失败: {type(exc).__name__}")
            return False


class MeowVPSCheckIn:
    HOST = "meowvps.com"
    BASE_URL = "https://meowvps.com"
    ACCOUNT_URL = f"{BASE_URL}/account"
    EP_ME = "/auth/me"
    EP_LOGIN_LOCAL = "/auth/login/local"
    EP_CHECKIN = "/auth/account/checkin"

    DEFAULT_UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    )
    DEFAULT_IMPERSONATE = "chrome136"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    CHALLENGE_MARKERS = (
        "_cf_chl_opt",
        "cf-browser-verification",
        "cf-turnstile",
        "just a moment...",
        "checking your browser",
        "attention required! | cloudflare",
    )
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        account,
        *,
        proxy="",
        ua="",
        impersonate="",
        max_retries=DEFAULT_RETRIES,
        state_file="",
    ):
        cfg = account if isinstance(account, dict) else {}
        self.name = str(cfg.get("name") or cfg.get("nickname") or "").strip()
        self.cookie_str = self._normalize_cookie(cfg.get("cookie") or "")
        self.username = str(cfg.get("username") or cfg.get("user") or "").strip()
        self.password = str(cfg.get("password") or cfg.get("pass") or cfg.get("pwd") or "")
        self.proxy = str(cfg.get("proxy") or proxy or "").strip()
        self.ua = str(cfg.get("ua") or cfg.get("user_agent") or ua or self.DEFAULT_UA).strip() or self.DEFAULT_UA
        self.impersonate = (
            str(cfg.get("impersonate") or impersonate or self.DEFAULT_IMPERSONATE).strip() or self.DEFAULT_IMPERSONATE
        )
        self.max_retries = max(0, int(max_retries))
        self.state_store = SessionStateStore(state_file)
        self.logged_in_fresh = False
        self.session_saved = False
        self.use_cffi = False
        self.session = self._create_session()
        self._seed_initial_cookies()

    @staticmethod
    def _normalize_cookie(raw):
        if not raw:
            return ""
        parts = []
        for line in str(raw).splitlines():
            cleaned = re.sub(r"^\s*cookie\s*:\s*", "", line.strip(), flags=re.IGNORECASE)
            for item in cleaned.split(";"):
                chunk = item.strip()
                if chunk and "=" in chunk:
                    parts.append(chunk)
        return "; ".join(parts)

    @classmethod
    def _parse_cookie_dict(cls, raw):
        cookies = {}
        normalized = cls._normalize_cookie(raw)
        if not normalized:
            return cookies
        for chunk in normalized.split(";"):
            if "=" not in chunk:
                continue
            k, v = chunk.split("=", 1)
            k, v = k.strip(), v.strip()
            if k:
                cookies[k] = v
        return cookies

    @staticmethod
    def _format_error(exc, retries=0):
        suffix = f" (已重试 {retries} 次)" if retries > 0 else ""
        text = str(exc)
        name = type(exc).__name__
        if isinstance(exc, requests.exceptions.ProxyError) or "proxy" in name.lower():
            return f"代理连接失败{suffix}"
        if isinstance(exc, requests.exceptions.SSLError) or "ssl" in name.lower():
            return f"SSL/TLS 握手失败{suffix}"
        if isinstance(exc, requests.exceptions.Timeout) or "timeout" in name.lower():
            return f"请求超时{suffix}"
        if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
            return f"连接被远端关闭{suffix}"
        if isinstance(exc, requests.exceptions.ConnectionError):
            return f"网络连接失败{suffix}"
        return f"{name}{suffix}"

    @staticmethod
    def _translate_error(code_or_msg):
        key = str(code_or_msg or "").strip()
        if not key:
            return "未知错误"
        return ERROR_MESSAGES.get(key, key)

    @staticmethod
    def _format_num(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        if num.is_integer():
            return str(int(num))
        return f"{num:.2f}".rstrip("0").rstrip(".")

    @staticmethod
    def _to_optional_float(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _create_session(self):
        self.use_cffi = False
        if cffi_requests is not None and self.impersonate.lower() not in ("off", "none", "false", "0"):
            try:
                sess = cffi_requests.Session(impersonate=self.impersonate)
                self.use_cffi = True
            except Exception:
                sess = requests.Session()
        else:
            sess = requests.Session()
        if self.proxy:
            sess.proxies.update({"http": self.proxy, "https": self.proxy})
        return sess

    def _set_cookies(self, cookie_dict):
        for k, v in cookie_dict.items():
            if not k:
                continue
            try:
                self.session.cookies.set(k, v, domain=self.HOST, path="/")
            except TypeError:
                self.session.cookies.set(k, v)

    def _extract_host_cookies(self):
        out = {}
        jar = getattr(self.session, "cookies", None)
        if jar is None:
            return out
        try:
            for c in jar:
                domain = str(getattr(c, "domain", "") or "").lstrip(".").lower()
                if not domain or domain == self.HOST or self.HOST.endswith(f".{domain}"):
                    name = str(getattr(c, "name", "") or "").strip()
                    val = str(getattr(c, "value", "") or "").strip()
                    if name and val and val != '""':
                        out[name] = val
        except TypeError:
            if hasattr(jar, "get_dict"):
                for k, v in jar.get_dict().items():
                    if k and v:
                        out[str(k)] = str(v)
        return out

    def _seed_initial_cookies(self):
        # 优先加载手动配置的 Cookie; 账号密码模式先尝试本地缓存会话以复用登录态
        seeded = {}
        if self.username:
            seeded.update(self.state_store.get_cookies(self.username))
        if self.cookie_str:
            seeded.update(self._parse_cookie_dict(self.cookie_str))
        if seeded:
            self._set_cookies(seeded)

    def _reset_session(self):
        saved = self._extract_host_cookies()
        try:
            self.session.close()
        except Exception:
            pass
        self.session = self._create_session()
        if saved:
            self._set_cookies(saved)

    def _is_challenge_response(self, resp):
        cf_mitigated = str(resp.headers.get("cf-mitigated") or "").lower()
        if "challenge" in cf_mitigated:
            return True
        ct = str(resp.headers.get("content-type") or "").lower()
        if "json" in ct:
            return False
        text_lower = (resp.text or "")[:4096].lower()
        return any(marker in text_lower for marker in self.CHALLENGE_MARKERS)

    def _build_headers(self, *, is_post=False):
        headers = {
            "User-Agent": self.ua,
            "Accept": "application/json",
            "Referer": self.ACCOUNT_URL,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if is_post:
            headers["Origin"] = self.BASE_URL
            headers["Content-Type"] = "application/json"
        return headers

    def _parse_json_response(self, resp):
        if self._is_challenge_response(resp):
            return resp.status_code, None, "触发 Cloudflare 安全验证，请检查网络/代理或在浏览器刷新后更新 Cookie"
        if 300 <= resp.status_code < 400:
            return resp.status_code, None, f"接口发生异常重定向 (HTTP {resp.status_code})"
        try:
            payload = resp.json()
        except ValueError:
            return resp.status_code, None, f"HTTP {resp.status_code}: 非 JSON 响应"
        if isinstance(payload, dict):
            return resp.status_code, payload, ""
        return resp.status_code, None, f"响应格式异常 (HTTP {resp.status_code})"

    def _request_json(self, method, path, *, body_dict=None, allow_retry=True):
        method_upper = method.upper()
        is_post = method_upper == "POST"
        url = f"{self.BASE_URL}{path}"
        body_str = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":")) if body_dict is not None else None
        max_attempts = (self.max_retries + 1) if allow_retry else 1
        verify_tls = resolve_tls_verify("MEOWVPS_INSECURE_TLS")
        last_exc = None

        for attempt in range(max_attempts):
            try:
                resp = self.session.request(
                    method_upper,
                    url,
                    headers=self._build_headers(is_post=is_post),
                    data=body_str.encode("utf-8") if body_str is not None else None,
                    timeout=self.TIMEOUT,
                    verify=verify_tls,
                    allow_redirects=False,
                )
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    self._reset_session()
                    time.sleep(delay)
                    continue
                return 0, None, self._format_error(exc, attempt)

            if resp.status_code in self.RETRY_STATUS_CODES and not self._is_challenge_response(resp) and attempt + 1 < max_attempts:
                delay = 2 ** (attempt + 1)
                retry_after = str(resp.headers.get("Retry-After") or "").strip()
                if retry_after.isdigit():
                    delay = min(int(retry_after), 30)
                print(
                    f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                    f"HTTP {resp.status_code}，{delay}s 后重试"
                )
                self._reset_session()
                time.sleep(delay)
                continue

            return self._parse_json_response(resp)

        return 0, None, self._format_error(last_exc, max_attempts - 1)

    def fetch_me(self):
        status, data, err = self._request_json("GET", self.EP_ME, allow_retry=True)
        if err:
            return None, err
        if status >= 400:
            err_code = data.get("error") or f"HTTP {status}"
            return None, self._translate_error(err_code)
        return data, ""

    def login_local(self):
        if not self.username or not self.password:
            return False, "未配置账号密码"
        # 清理可能残留的旧会话 Cookie 后登录, 且登录 POST 绝不自动重试以防触发限流
        self.session.cookies.clear()
        status, data, err = self._request_json(
            "POST",
            self.EP_LOGIN_LOCAL,
            body_dict={"username": self.username, "password": self.password},
            allow_retry=False,
        )
        if err:
            return False, err
        if status >= 400:
            err_code = data.get("error") or f"HTTP {status}"
            return False, self._translate_error(err_code)
        cookies = self._extract_host_cookies()
        if cookies:
            self.session_saved = self.state_store.save_cookies(self.username, cookies)
        self.logged_in_fresh = True
        return True, ""

    def fetch_checkin_state(self):
        status, data, err = self._request_json("GET", self.EP_CHECKIN, allow_retry=True)
        if err:
            return None, err
        if status >= 400:
            err_code = data.get("error") or f"HTTP {status}"
            return None, self._translate_error(err_code)
        return data, ""

    def submit_checkin(self):
        status, data, err = self._request_json(
            "POST",
            self.EP_CHECKIN,
            body_dict={},
            allow_retry=False,
        )
        if err:
            return None, err
        if status >= 400:
            err_code = data.get("error") or f"HTTP {status}"
            return None, self._translate_error(err_code)
        return data, ""

    def _ensure_authenticated(self):
        me, err = self.fetch_me()
        if not err and isinstance(me, dict) and me.get("authenticated") is True:
            return me, ""

        if not (self.username and self.password):
            msg = f"校验登录态失败 ({err})" if err else "Cookie 已失效或未登录，请更新 MEOWVPS_COOKIE (或改用用户名密码配置)"
            return None, msg

        ok, login_err = self.login_local()
        if not ok:
            return None, f"登录失败 ({login_err})"
        me, me_err = self.fetch_me()
        if me_err:
            return None, f"登录后校验会话失败 ({me_err})"
        if isinstance(me, dict) and me.get("authenticated") is True:
            return me, ""
        return None, "登录后未获取到有效会话 (meow_session)"

    def _format_session_row(self, session_info):
        parts = []
        if self.logged_in_fresh:
            parts.append("已自动登录并缓存" if self.session_saved else "已自动登录")
        expires_at = self._to_optional_float((session_info or {}).get("expiresAt"))
        if expires_at and expires_at > 0:
            ts = expires_at / 1000 if expires_at > 10**11 else expires_at
            remain_days = (ts - time.time()) / 86400
            if remain_days > 0:
                warn = " ⚠️ 即将过期" if (remain_days < 3 and not (self.username and self.password)) else ""
                parts.append(f"剩余约 {remain_days:.1f} 天{warn}")
        return "，".join(parts)

    def _format_checkin_result(self, payload, *, from_submit):
        awarded = payload.get("awarded") is True
        checked_in = payload.get("checkedIn") is True
        amount_num = self._to_optional_float(payload.get("amount")) or 0.0
        amount_str = self._format_num(amount_num)

        if from_submit and awarded:
            if amount_num > 0 and amount_str:
                return f"签到成功 (签到数 +1，额外掉落 {amount_str} 猫币)"
            return "签到成功 (签到数 +1)"
        if checked_in or from_submit:
            if amount_num > 0 and amount_str:
                return f"今日已签到 (掉落 {amount_str} 猫币)"
            return "今日已签到"
        return "签到状态未知"

    def run(self):
        if not self.cookie_str and not (self.username and self.password):
            return (
                "签到失败: 未配置有效凭据，请设置 MEOWVPS_COOKIE "
                "(meow_session Cookie 或包含 username/password 的 JSON) 或 MEOWVPS_USERNAME/MEOWVPS_PASSWORD"
            )

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))

        me, auth_err = self._ensure_authenticated()
        if auth_err:
            rows.append(("签到结果", auth_err))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        user = me.get("user") if isinstance(me.get("user"), dict) else {}
        display_name = str(user.get("name") or user.get("username") or user.get("id") or "").strip()
        user_handle = str(user.get("username") or "").strip()
        if display_name and user_handle and display_name != user_handle:
            rows.append(("账号", f"{display_name} (@{user_handle})"))
        elif display_name:
            rows.append(("账号", display_name))

        session_note = self._format_session_row(me.get("session") if isinstance(me.get("session"), dict) else {})
        if session_note:
            rows.append(("会话状态", session_note))

        checkin_info, state_err = self.fetch_checkin_state()
        if state_err:
            print(f"[警告] 查询今日签到状态失败 ({state_err})，继续尝试签到")

        final_info = checkin_info if isinstance(checkin_info, dict) else {}
        if final_info.get("checkedIn") is True:
            rows.append(("签到结果", self._format_checkin_result(final_info, from_submit=False)))
        else:
            submit_data, submit_err = self.submit_checkin()
            if submit_err:
                rows.append(("签到结果", f"失败 ({submit_err})"))
            else:
                final_info = submit_data if isinstance(submit_data, dict) else final_info
                rows.append(("签到结果", self._format_checkin_result(final_info, from_submit=True)))

        balance = self._format_num(final_info.get("balance") if "balance" in final_info else user.get("coinBalance"))
        if balance is not None:
            rows.append(("猫币余额", f"{balance} 猫币"))

        checkin_balance = self._format_num(final_info.get("checkinBalance"))
        if checkin_balance is not None:
            rows.append(("可用签到数", f"{checkin_balance} 个"))

        checkin_days = self._format_num(final_info.get("checkinDays"))
        if checkin_days is not None:
            rows.append(("累计签到", f"{checkin_days} 天"))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def parse_max_retries():
    raw = (os.getenv("MEOWVPS_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return MeowVPSCheckIn.DEFAULT_RETRIES


def _parse_text_account(line, default_proxy, default_ua):
    text = line.strip()
    if not text:
        return None
    name = ""
    if "#" in text:
        left, right = text.split("#", 1)
        if "=" in right and "=" not in left:
            name, text = left.strip(), right.strip()
    if "=" not in text:
        return None
    return {
        "name": name,
        "cookie": text,
        "ua": default_ua,
        "proxy": default_proxy,
    }


def load_accounts():
    raw = (
        os.getenv("MEOWVPS_COOKIE")
        or os.getenv("MEOWVPS_ACCOUNTS")
        or os.getenv("MEOWVPS_COOKIES")
        or os.getenv("meowvps_cookie")
        or ""
    ).strip()
    default_proxy = (os.getenv("MEOWVPS_PROXY") or os.getenv("meowvps_proxy") or "").strip()
    default_ua = (os.getenv("MEOWVPS_UA") or os.getenv("meowvps_ua") or "").strip()

    if raw:
        if raw.startswith(("[", "{")):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                data = data.get("MEOWVPS") or data.get("accounts") or [data]
            if isinstance(data, list):
                accounts = []
                for item in data:
                    if isinstance(item, dict):
                        merged = dict(item)
                        merged.setdefault("proxy", default_proxy)
                        if default_ua and not (merged.get("ua") or merged.get("user_agent")):
                            merged["ua"] = default_ua
                        accounts.append(merged)
                    elif isinstance(item, str):
                        parsed = _parse_text_account(item, default_proxy, default_ua)
                        if parsed:
                            accounts.append(parsed)
                if accounts:
                    return accounts

        chunks = raw.splitlines() if "\n" in raw else raw.split("&")
        accounts = []
        for chunk in chunks:
            parsed = _parse_text_account(chunk, default_proxy, default_ua)
            if parsed:
                accounts.append(parsed)
        if accounts:
            return accounts

    username = (os.getenv("MEOWVPS_USERNAME") or "").strip()
    password = os.getenv("MEOWVPS_PASSWORD") or ""
    if username and password:
        return [
            {
                "name": (os.getenv("MEOWVPS_NAME") or "").strip(),
                "username": username,
                "password": password,
                "ua": default_ua,
                "proxy": default_proxy,
            }
        ]
    return []


def main():
    accounts = load_accounts()
    if not accounts:
        print(
            "未检测到环境变量 MEOWVPS_COOKIE (或 MEOWVPS_ACCOUNTS / MEOWVPS_USERNAME+MEOWVPS_PASSWORD)，"
            "请先在青龙面板环境变量中配置。"
        )
        return

    max_retries = parse_max_retries()
    state_file = (os.getenv("MEOWVPS_STATE_FILE") or "").strip()
    impersonate = (os.getenv("MEOWVPS_IMPERSONATE") or "").strip()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = MeowVPSCheckIn(
                acc,
                impersonate=impersonate,
                max_retries=max_retries,
                state_file=state_file,
            ).run()
        except Exception as exc:
            res = f"签到异常: {MeowVPSCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("MEOWVPS_NOTIFY_TITLE", "MeowVPS 每日签到").strip() or "MeowVPS 每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
