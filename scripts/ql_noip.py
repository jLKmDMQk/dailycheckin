#!/usr/bin/env python3
"""
new Env('No-IP 免费域名自动续期');
cron: 0 15 9 */3 * *

独立版 No-IP (www.noip.com / my.noip.com) 免费动态域名自动续期脚本 (适用于青龙面板 / 本地定时任务)
纯 HTTP 实现 (无浏览器 / 无 BeautifulSoup / 无 pyotp 依赖), 内置 RFC 6238 标准库 TOTP 与按域名隔离的本地会话持久化.

环境变量说明:
1. NOIP_ACCOUNTS (必填, 同时兼容 NOIP_ACCOUNT / noip_accounts / NOIP_USERS)
   - 推荐 JSON 数组 (完整支持含冒号 : 或 & 等特殊字符的密码与多账号配置):
     [{"username": "you@example.com", "password": "...", "totp_secret": "BASE32SECRET", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
   - 也支持 JSON 对象包装 ({"NOIP": [...]} / {"accounts": [...]} / 单个 {...})
   - JSON 字段别名: username/email/user, password/pass/pwd, totp_secret/totp/otp_secret/secret/2fa, ua/user_agent
   - 单账号也可改用独立环境变量: NOIP_USERNAME + NOIP_PASSWORD (+ 可选 NOIP_TOTP_SECRET / NOIP_NAME)
   - 强烈建议在 No-IP 网页端 Account -> Security 开启 Authenticator App (TOTP) 二步验证并配置 totp_secret
2. NOIP_NOTIFY_ONLY_ACTION (可选, 默认 true)
   - true: 所有账号均无域名需要续期且无任何告警/错误时跳过推送; 一旦发生续期、待确认告警或异常立即推送
   - false: 每次运行均推送完整巡检结果
3. NOIP_STATE_FILE (可选, 默认脚本同目录 .ql_noip_state.json, 权限 0600)
   - 按域名严格隔离保存 www.noip.com 与 my.noip.com 会话/受信任设备 Cookie, 绝不保存密码或 TOTP 密钥
4. NOIP_UA / NOIP_IMPERSONATE (可选)
   - 自定义 User-Agent; 可选 curl_cffi 浏览器指纹 (默认 chrome136, 未安装 curl_cffi 自动回退 requests)
5. NOIP_PROXY / NOIP_RETRY / NOIP_NOTIFY_TITLE / NOIP_INSECURE_TLS (可选)
   - NOIP_PROXY: 全局默认代理 (JSON 单账号 proxy 优先)
   - NOIP_RETRY: 幂等 GET 请求网络异常或 429/5xx 自动重试次数, 默认 3 (登录与 2FA POST 绝不重试以防锁号)
   - NOIP_NOTIFY_TITLE: 推送标题, 默认 "No-IP 域名续期"
   - NOIP_INSECURE_TLS: 设为 true 关闭 HTTPS 证书校验 (自签代理环境按需开启)
"""

import base64
import hashlib
import hmac
import html as html_lib
from html.parser import HTMLParser
import http.cookiejar
import importlib
import importlib.util
import json
import os
import re
import struct
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests
import urllib3

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def _parse_bool_env(env_key, default=False):
    raw = (os.getenv(env_key) or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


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


def _mask_username(username):
    text = (username or "").strip()
    if not text:
        return ""
    if "@" in text:
        local, domain = text.split("@", 1)
        masked = f"{local[:1]}***" if len(local) <= 2 else f"{local[:2]}***{local[-1:]}"
        return f"{masked}@{domain}"
    if len(text) <= 3:
        return f"{text[:1]}***"
    return f"{text[:2]}***{text[-1:]}"


def _decode_base32_secret(secret):
    raw = str(secret or "").strip()
    if raw.lower().startswith("otpauth://"):
        parsed = parse_qs(urlparse(raw).query)
        raw = (parsed.get("secret") or [""])[0]
    cleaned = re.sub(r"[\s\-]+", "", raw).upper()
    if not cleaned:
        raise ValueError("Empty TOTP secret")
    pad_len = (-len(cleaned)) % 8
    padded = cleaned + ("=" * pad_len)
    return base64.b32decode(padded, casefold=False)


def _generate_totp(secret, *, timestamp=None, period=30, digits=6):
    """Pure-stdlib RFC 6238 TOTP supporting 16-char (80-bit) No-IP Base32 secrets."""
    key = _decode_base32_secret(secret)
    now = time.time() if timestamp is None else float(timestamp)
    counter = int(now // period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % (10**digits):0{digits}d}"


def _generate_totp_safe(secret, *, min_remaining=3.0, period=30, digits=6, time_fn=time.time, sleep_fn=time.sleep):
    """Generate TOTP code, waiting briefly across a step boundary when < min_remaining seconds remain."""
    now = float(time_fn())
    remaining = period - (now % period)
    if remaining < min_remaining:
        sleep_fn(remaining + 0.5)
        now = float(time_fn())
    return _generate_totp(secret, timestamp=now, period=period, digits=digits)


def _parse_expiry_days(text):
    if not text:
        return None
    m = re.search(r"expires?\s+in\s+(\d+)\s+days?", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    if re.search(r"expires?\s+today|expires?\s+in\s+(?:less\s+than\s+1\s+day|\d+\s+hours?)", text, re.IGNORECASE):
        return 0
    if re.search(r"\bexpired\b", text, re.IGNORECASE):
        return 0
    return None


def _strip_boilerplate_html(raw_html):
    text = re.sub(r"<(script|style|template|noscript)\b[^>]*>[\s\S]*?</\1>", " ", raw_html or "", flags=re.IGNORECASE)
    return re.sub(r"""<div\b[^>]*\bid=["']outdated["'][^>]*>[\s\S]*?</div>""", " ", text, flags=re.IGNORECASE)


def _strip_tags(raw_html):
    text = _strip_boilerplate_html(raw_html)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


class CookieStateStore:
    """Persist host-scoped No-IP cookies to a 0600 JSON file without storing credentials."""

    ALLOWED_COOKIE_ROOTS = ("www.noip.com", "my.noip.com", "noip.com")

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_noip_state.json")

    @staticmethod
    def key_for(username):
        normalized = (username or "").strip().lower()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _cookie_jar_of(session_cookies):
        return getattr(session_cookies, "jar", session_cookies)

    @classmethod
    def _is_allowed_domain(cls, domain):
        dom = (domain or "").strip().lower()
        if not dom:
            return False
        norm = dom[1:] if dom.startswith(".") else dom
        return norm in cls.ALLOWED_COOKIE_ROOTS

    @classmethod
    def extract_cookies(cls, session_cookies, *, now=None):
        now_ts = time.time() if now is None else float(now)
        jar = cls._cookie_jar_of(session_cookies)
        dedup = {}
        try:
            items = list(jar)
        except Exception:
            return []
        for ck in items:
            if not hasattr(ck, "name") or not hasattr(ck, "domain"):
                continue
            domain = str(ck.domain or "").strip().lower()
            if not cls._is_allowed_domain(domain):
                continue
            expires = getattr(ck, "expires", None)
            if expires is not None:
                try:
                    if float(expires) <= now_ts:
                        continue
                    expires = int(expires)
                except (TypeError, ValueError):
                    expires = None
            path = str(getattr(ck, "path", "/") or "/")
            domain_initial_dot = bool(getattr(ck, "domain_initial_dot", domain.startswith(".")))
            domain_specified = bool(getattr(ck, "domain_specified", domain.startswith(".")))
            entry = {
                "name": str(ck.name),
                "value": str(ck.value if ck.value is not None else ""),
                "domain": domain,
                "domain_specified": domain_specified,
                "domain_initial_dot": domain_initial_dot,
                "path": path,
                "secure": bool(getattr(ck, "secure", False)),
                "expires": expires,
            }
            dedup[(domain, domain_specified, domain_initial_dot, path, entry["name"])] = entry
        return list(dedup.values())

    @classmethod
    def apply_cookies(cls, session_cookies, cookie_entries, *, now=None):
        now_ts = time.time() if now is None else float(now)
        jar = cls._cookie_jar_of(session_cookies)
        loaded = 0
        for item in cookie_entries or ():
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            domain = str(item.get("domain") or "").strip().lower()
            if not name or not cls._is_allowed_domain(domain):
                continue
            expires = item.get("expires")
            if expires is not None:
                try:
                    if float(expires) <= now_ts:
                        continue
                    expires = int(expires)
                except (TypeError, ValueError):
                    expires = None
            value = str(item.get("value") if item.get("value") is not None else "")
            path = str(item.get("path") or "/")
            domain_initial_dot = bool(item.get("domain_initial_dot", domain.startswith(".")))
            domain_specified = bool(item.get("domain_specified", domain.startswith(".")))
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=domain_specified,
                domain_initial_dot=domain_initial_dot,
                path=path,
                path_specified=True,
                secure=bool(item.get("secure", False)),
                expires=expires,
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
            jar.set_cookie(ck)
            loaded += 1
        return loaded

    def load_all(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def load_account_cookies(self, username, *, now=None):
        now_ts = time.time() if now is None else float(now)
        data = self.load_all()
        entry = data.get(self.key_for(username))
        if not isinstance(entry, dict):
            return []
        raw_cookies = entry.get("cookies")
        if not isinstance(raw_cookies, list):
            return []
        valid = []
        for item in raw_cookies:
            if not isinstance(item, dict):
                continue
            domain = str(item.get("domain") or "").strip().lower()
            if not self._is_allowed_domain(domain) or not item.get("name"):
                continue
            expires = item.get("expires")
            if expires is not None:
                try:
                    if float(expires) <= now_ts:
                        continue
                except (TypeError, ValueError):
                    continue
            valid.append(item)
        return valid

    def save_account_cookies(self, username, session_cookies, *, now=None):
        now_ts = time.time() if now is None else float(now)
        entries = self.extract_cookies(session_cookies, now=now_ts)
        if not entries:
            return False
        data = self.load_all()
        data[self.key_for(username)] = {
            "updated_at": int(now_ts),
            "cookies": entries,
        }
        parent_dir = os.path.dirname(os.path.abspath(self.path))
        if parent_dir and not os.path.isdir(parent_dir):
            try:
                os.makedirs(parent_dir, exist_ok=True)
            except OSError as exc:
                print(f"创建状态目录失败: {type(exc).__name__}")
                return False
        tmp_path = f"{self.path}.tmp"
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
            return True
        except OSError as exc:
            print(f"保存会话状态文件失败: {type(exc).__name__}")
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            return False


class _FormAndMetaParser(HTMLParser):
    """Stdlib HTMLParser for extracting forms, hidden inputs, meta CSRF tokens, alerts, and CAPTCHA widgets."""

    VOID_TAGS = (
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    )
    ALERT_CLASS_TOKENS = (
        "alert-danger",
        "alert-error",
        "invalid-feedback",
        "error-message",
        "text-danger",
        "form-error",
    )
    CAPTCHA_WIDGET_CLASSES = ("g-recaptcha", "h-captcha", "cf-turnstile")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta_tokens = {}
        self.forms = []
        self.alerts = []
        self.title = ""
        self.has_captcha_widget = False
        self._template_depth = 0
        self._in_title = False
        self._title_parts = []
        self._current_form = None
        self._alert_tag = ""
        self._alert_tag_depth = 0
        self._alert_parts = []

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        if tag_l == "template":
            self._template_depth += 1
            return
        if self._template_depth > 0:
            return

        attr_map = {k.lower(): ("" if v is None else str(v)) for k, v in attrs}
        classes = set(attr_map.get("class", "").lower().split())

        if tag_l == "meta":
            meta_name = attr_map.get("name", "").strip().lower()
            meta_id = attr_map.get("id", "").strip().lower()
            content = attr_map.get("content", "").strip()
            if content:
                if meta_name:
                    self.meta_tokens[meta_name] = content
                if meta_id == "token" and "token" not in self.meta_tokens:
                    self.meta_tokens["token"] = content
        elif tag_l == "title" and not self.title:
            self._in_title = True
            self._title_parts = []
        elif tag_l == "iframe":
            src = attr_map.get("src", "").lower()
            if any(k in src for k in ("recaptcha/api2/anchor", "hcaptcha.com", "challenges.cloudflare.com")):
                self.has_captcha_widget = True
        elif tag_l != "input" and any(cls in classes for cls in self.CAPTCHA_WIDGET_CLASSES):
            self.has_captcha_widget = True

        if tag_l == "form":
            self._current_form = {
                "id": attr_map.get("id", "").strip(),
                "action": attr_map.get("action", "").strip(),
                "method": attr_map.get("method", "get").strip().lower(),
                "inputs": [],
            }
            self.forms.append(self._current_form)
        elif self._current_form is not None and tag_l in ("input", "button"):
            self._current_form["inputs"].append(
                {
                    "tag": tag_l,
                    "name": attr_map.get("name", "").strip(),
                    "value": attr_map.get("value", ""),
                    "type": attr_map.get("type", "").strip().lower(),
                    "id": attr_map.get("id", "").strip(),
                    "checked": "checked" in attr_map,
                }
            )

        if self._alert_tag_depth > 0:
            if tag_l == self._alert_tag:
                self._alert_tag_depth += 1
        elif tag_l not in self.VOID_TAGS:
            is_alert = attr_map.get("role", "").lower() == "alert" or any(
                tok in classes for tok in self.ALERT_CLASS_TOKENS
            )
            if is_alert:
                self._alert_tag = tag_l
                self._alert_tag_depth = 1
                self._alert_parts = []

    def handle_endtag(self, tag):
        tag_l = tag.lower()
        if tag_l == "template":
            self._template_depth = max(0, self._template_depth - 1)
            return
        if self._template_depth > 0:
            return

        if tag_l == "title" and self._in_title:
            self._in_title = False
            self.title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
        if tag_l == "form":
            self._current_form = None
        if self._alert_tag_depth > 0 and tag_l == self._alert_tag:
            self._alert_tag_depth -= 1
            if self._alert_tag_depth == 0:
                text = re.sub(r"\s+", " ", "".join(self._alert_parts)).strip()
                if text:
                    self.alerts.append(text)
                self._alert_tag = ""
                self._alert_parts = []

    def handle_data(self, data):
        if self._template_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
        if self._alert_tag_depth > 0:
            self._alert_parts.append(data)

    def find_form(self, form_id="", action_hint=""):
        target_id = form_id.strip().lower()
        for form in self.forms:
            if target_id and form["id"].lower() == target_id:
                return form
        if action_hint:
            hint = action_hint.lower()
            for form in self.forms:
                if hint in form["action"].lower():
                    return form
        return None


class _DnsRecordsParser(HTMLParser):
    """Stdlib HTMLParser for my.noip.com /dns/records rows, expiration banners, and HTMX touch URLs."""

    VOID_TAGS = _FormAndMetaParser.VOID_TAGS
    TOUCH_PATH_RE = re.compile(r"^(?:https://my\.noip\.com)?(/ajax/host/(\d+)/touch(?:\?[^\s\"']*)?)$", re.IGNORECASE)
    HOST_LABEL_RE = re.compile(r"\bhost=(\d+)\b", re.IGNORECASE)
    BANNER_HOST_ID_RE = re.compile(r"expiration-banner-hostname-(\d+)\b", re.IGNORECASE)
    FQDN_RE = re.compile(r"\b([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)\b", re.IGNORECASE)
    EXPIRY_PHRASE_RE = re.compile(
        r"(expires?\s+in\s+\d+\s+days?|expires?\s+today|expires?\s+in\s+(?:less\s+than\s+1\s+day|\d+\s+hours?)|\bexpired\b)",
        re.IGNORECASE,
    )

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta_tokens = {}
        self.is_records_page = False
        self._template_depth = 0
        self._raw_records = []
        self._current_record = None
        self._record_tag = ""
        self._record_tag_depth = 0
        self._banners = []
        self._current_banner = None
        self._banner_tag = ""
        self._banner_tag_depth = 0
        self._standalone_touches = {}

    @staticmethod
    def _assemble_fqdn(data_name, data_zone, fallback_fqdn=""):
        name = (data_name or "").strip()
        zone = (data_zone or "").strip()
        fallback = (fallback_fqdn or "").strip()
        if name and zone:
            if name == "@":
                return zone
            if name.lower() == zone.lower() or name.lower().endswith(f".{zone.lower()}"):
                return name
            return f"{name}.{zone}"
        return fallback or name or zone

    def _capture_touch_attr(self, attr_map):
        hx_get = attr_map.get("hx-get", "").strip()
        if not hx_get:
            return None, ""
        m = self.TOUCH_PATH_RE.search(hx_get)
        if not m:
            return None, ""
        path_part = m.group(1)
        host_id = m.group(2)
        full_url = f"https://my.noip.com{path_part}"
        self.is_records_page = True
        return host_id, full_url

    def _extract_expiry_from_attrs(self, attr_map):
        for key in ("title", "data-original-title", "data-tippy-content", "aria-label"):
            val = attr_map.get(key, "").strip()
            if val and self.EXPIRY_PHRASE_RE.search(val):
                return val
        return ""

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        if tag_l == "template":
            self._template_depth += 1
            return
        if self._template_depth > 0:
            return

        attr_map = {k.lower(): ("" if v is None else str(v)) for k, v in attrs}
        elem_id = attr_map.get("id", "").strip()
        classes = set(attr_map.get("class", "").lower().split())

        if tag_l == "meta":
            meta_name = attr_map.get("name", "").strip().lower()
            content = attr_map.get("content", "").strip()
            if content:
                if meta_name:
                    self.meta_tokens[meta_name] = content
                if elem_id.lower() == "token" and "token" not in self.meta_tokens:
                    self.meta_tokens["token"] = content
            return

        if elem_id.lower() in ("zone-collection-wrapper", "main-wrapper", "content-wrapper", "host-panel"):
            self.is_records_page = True
        href = attr_map.get("href", "").lower()
        if "/auth/logout" in href or "/dns/records" in href or "/ddns-keys" in href:
            self.is_records_page = True

        touch_host_id, touch_url = self._capture_touch_attr(attr_map)
        if touch_host_id and touch_url:
            self._standalone_touches[touch_host_id] = touch_url

        if self._current_banner is not None:
            if tag_l == self._banner_tag:
                self._banner_tag_depth += 1
            if touch_host_id and touch_url:
                self._current_banner["host_id"] = self._current_banner["host_id"] or touch_host_id
                self._current_banner["touch_url"] = touch_url
        elif "expiration-banner" in elem_id.lower() and tag_l not in self.VOID_TAGS:
            self.is_records_page = True
            banner_host_id = ""
            bm = self.BANNER_HOST_ID_RE.search(elem_id)
            if bm:
                banner_host_id = bm.group(1)
            self._current_banner = {
                "id": elem_id,
                "host_id": banner_host_id,
                "touch_url": touch_url,
                "text_parts": [],
            }
            self._banner_tag = tag_l
            self._banner_tag_depth = 1
            self._banners.append(self._current_banner)

        data_label = attr_map.get("data-label", "")
        label_match = self.HOST_LABEL_RE.search(data_label)
        is_record_start = (
            "zone-record" in classes
            or bool(label_match)
            or (bool(attr_map.get("data-host-id")) and bool(attr_map.get("data-fqdm") or attr_map.get("data-fqdn")))
        )
        if self._current_record is not None:
            if tag_l == self._record_tag:
                self._record_tag_depth += 1
            if not self._current_record["host_id"]:
                inner_id = attr_map.get("data-host-id", "").strip() or (touch_host_id or "")
                if inner_id:
                    self._current_record["host_id"] = inner_id
            inner_fqdn = (
                attr_map.get("data-fqdm") or attr_map.get("data-fqdn") or attr_map.get("data-hostname") or ""
            ).strip()
            if inner_fqdn:
                cur_fqdn = self._current_record["fqdn"]
                cur_zone = self._current_record["zone"]
                can_refine = not cur_fqdn or (
                    not self._current_record["has_explicit_name"] and cur_fqdn.lower() == cur_zone.lower()
                )
                if can_refine:
                    self._current_record["fqdn"] = inner_fqdn
                    self._current_record["has_explicit_name"] = True
                    if not cur_zone and "." in inner_fqdn:
                        self._current_record["zone"] = inner_fqdn.split(".", 1)[1]
            if touch_url:
                self._current_record["touch_url"] = touch_url
            expiry_hint = self._extract_expiry_from_attrs(attr_map)
            if expiry_hint and not self._current_record["expires_text"]:
                self._current_record["expires_text"] = expiry_hint
        elif is_record_start and tag_l not in self.VOID_TAGS:
            self.is_records_page = True
            host_id = label_match.group(1) if label_match else attr_map.get("data-host-id", "").strip()
            fallback_fqdn = (
                attr_map.get("data-fqdm") or attr_map.get("data-fqdn") or attr_map.get("data-hostname") or ""
            ).strip()
            data_name = attr_map.get("data-name", "").strip()
            zone = attr_map.get("data-zone", "").strip()
            fqdn = self._assemble_fqdn(data_name, zone, fallback_fqdn)
            if not zone and "." in fqdn:
                zone = fqdn.split(".", 1)[1]
            self._current_record = {
                "host_id": host_id,
                "fqdn": fqdn,
                "zone": zone,
                "has_explicit_name": bool(data_name or fallback_fqdn),
                "last_update": attr_map.get("data-update", "").strip(),
                "expires_text": self._extract_expiry_from_attrs(attr_map),
                "touch_url": touch_url,
                "text_parts": [],
            }
            self._record_tag = tag_l
            self._record_tag_depth = 1
            self._raw_records.append(self._current_record)

    def handle_endtag(self, tag):
        tag_l = tag.lower()
        if tag_l == "template":
            self._template_depth = max(0, self._template_depth - 1)
            return
        if self._template_depth > 0:
            return

        if self._current_banner is not None and tag_l == self._banner_tag:
            self._banner_tag_depth -= 1
            if self._banner_tag_depth == 0:
                self._current_banner = None
                self._banner_tag = ""
        if self._current_record is not None and tag_l == self._record_tag:
            self._record_tag_depth -= 1
            if self._record_tag_depth == 0:
                self._current_record = None
                self._record_tag = ""

    def handle_data(self, data):
        if self._template_depth > 0:
            return
        if self._current_banner is not None:
            self._current_banner["text_parts"].append(data)
        if self._current_record is not None:
            self._current_record["text_parts"].append(data)

    def _match_banner_target(self, banner, by_id, by_fqdn):
        b_id = banner.get("host_id", "")
        if b_id and b_id in by_id:
            return by_id[b_id]
        b_text_l = banner.get("text", "").lower()
        b_elem_id_l = banner.get("id", "").lower()
        for fqdn_l, rec in by_fqdn.items():
            if fqdn_l in b_text_l or fqdn_l in b_elem_id_l or fqdn_l.replace(".", "-") in b_elem_id_l:
                return rec
        return None

    def finalize(self):
        records = []
        by_id = {}
        by_fqdn = {}

        for raw in self._raw_records:
            row_text = re.sub(r"\s+", " ", "".join(raw["text_parts"])).strip()
            expires_text = raw["expires_text"]
            if not expires_text:
                m = self.EXPIRY_PHRASE_RE.search(row_text)
                if m:
                    expires_text = m.group(1)
            host_id = raw["host_id"]
            fqdn = raw["fqdn"]
            if not host_id and not fqdn:
                continue
            rec = {
                "host_id": host_id,
                "fqdn": fqdn or f"host#{host_id}",
                "zone": raw["zone"],
                "last_update": raw["last_update"],
                "expires_text": expires_text,
                "expires_days": _parse_expiry_days(expires_text),
                "touch_url": raw["touch_url"],
                "has_banner": False,
            }
            if host_id and host_id in by_id:
                existing = by_id[host_id]
                existing["touch_url"] = existing["touch_url"] or rec["touch_url"]
                if not existing["expires_text"] and rec["expires_text"]:
                    existing["expires_text"] = rec["expires_text"]
                    existing["expires_days"] = rec["expires_days"]
                continue
            records.append(rec)
            if host_id:
                by_id[host_id] = rec
            if fqdn:
                by_fqdn[fqdn.lower()] = rec

        for banner in self._banners:
            banner_text = re.sub(r"\s+", " ", "".join(banner["text_parts"])).strip()
            banner["text"] = banner_text
            target = self._match_banner_target(banner, by_id, by_fqdn)
            banner_days = _parse_expiry_days(banner_text)
            if target is not None:
                target["has_banner"] = True
                if banner["touch_url"]:
                    target["touch_url"] = banner["touch_url"]
                if banner["host_id"] and not target["host_id"]:
                    target["host_id"] = banner["host_id"]
                    by_id[banner["host_id"]] = target
                if banner_text and (target["expires_days"] is None or banner_days is not None):
                    target["expires_text"] = banner_text
                    target["expires_days"] = banner_days
            else:
                fqdn_match = self.FQDN_RE.search(banner_text)
                synth_fqdn = fqdn_match.group(1) if fqdn_match else ""
                synth_id = banner["host_id"]
                synth = {
                    "host_id": synth_id,
                    "fqdn": synth_fqdn or (f"host#{synth_id}" if synth_id else banner["id"]),
                    "zone": synth_fqdn.split(".", 1)[1] if "." in synth_fqdn else "",
                    "last_update": "",
                    "expires_text": banner_text,
                    "expires_days": banner_days,
                    "touch_url": banner["touch_url"],
                    "has_banner": True,
                }
                records.append(synth)
                if synth_id:
                    by_id[synth_id] = synth
                if synth_fqdn:
                    by_fqdn[synth_fqdn.lower()] = synth

        for host_id, touch_url in self._standalone_touches.items():
            if host_id in by_id:
                by_id[host_id]["touch_url"] = by_id[host_id]["touch_url"] or touch_url
            else:
                synth = {
                    "host_id": host_id,
                    "fqdn": f"host#{host_id}",
                    "zone": "",
                    "last_update": "",
                    "expires_text": "",
                    "expires_days": None,
                    "touch_url": touch_url,
                    "has_banner": False,
                }
                records.append(synth)
                by_id[host_id] = synth

        csrf_token = self.meta_tokens.get("csrf-token") or self.meta_tokens.get("token") or ""
        return {
            "csrf_token": csrf_token,
            "is_records_page": self.is_records_page,
            "records": records,
        }


class NoIPRenew:
    WWW_BASE = "https://www.noip.com"
    MY_BASE = "https://my.noip.com"
    LOGIN_URL = f"{WWW_BASE}/login?ref_url=console&intended=dns%2Frecords"
    LOGIN_POST_URL = f"{WWW_BASE}/login"
    TFA_POST_URL = f"{WWW_BASE}/2fa/verify"
    RECORDS_URL = f"{MY_BASE}/dns/records"
    TRUSTED_HOSTS = ("www.noip.com", "my.noip.com")

    DEFAULT_UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    )
    DEFAULT_IMPERSONATE = "chrome136"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 25
    DEFAULT_RETRIES = 3

    RAW_WAF_MARKERS = (
        "_cf_chl_opt",
        "cf-browser-verification",
        "cf-turnstile",
    )
    TEXT_WAF_MARKERS = (
        "just a moment",
        "attention required! | cloudflare",
        "verifying you are human",
        "enable javascript and cookies to continue",
        "please verify you are human",
        "access denied",
    )
    BROWSER_BLOCK_MARKERS = (
        "your browser is out of date",
        "unsupported browser",
    )
    CAPTCHA_ERROR_MARKERS = (
        "recaptcha",
        "captcha",
        "verify you are human",
        "are you a robot",
        "bot detected",
    )
    LOCKOUT_MARKERS = (
        "too many failed",
        "temporarily locked",
        "account locked",
        "locked out",
        "try again later",
    )
    EMAIL_OTP_MARKERS = (
        "sent to your email",
        "sent a verification code",
        "check your email",
        "email verification",
        "verification code has been sent",
        "code we sent",
        "email_pin",
    )

    def __init__(
        self,
        username,
        password,
        *,
        totp_secret="",
        ua="",
        impersonate="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
        state_store=None,
    ):
        self.username = (username or "").strip()
        self.password = "" if password is None else str(password)
        self.totp_secret = (totp_secret or "").strip()
        self.ua = (ua or "").strip()
        self.impersonate = (impersonate or self.DEFAULT_IMPERSONATE).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.state_store = state_store or CookieStateStore((os.getenv("NOIP_STATE_FILE") or "").strip())
        self.use_cffi = cffi_requests is not None
        self.session = self._build_session()

    def _build_session(self):
        if self.use_cffi:
            session = cffi_requests.Session(impersonate=self.impersonate)
        else:
            session = requests.Session()
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if self.ua or not self.use_cffi:
            headers["User-Agent"] = self.ua or self.DEFAULT_UA
        session.headers.update(headers)
        if self.proxy:
            session.proxies = {"http": self.proxy, "https": self.proxy}
        return session

    def _reset_session(self):
        snapshot = CookieStateStore.extract_cookies(self.session.cookies)
        try:
            self.session.close()
        except Exception:
            pass
        self.session = self._build_session()
        if snapshot:
            CookieStateStore.apply_cookies(self.session.cookies, snapshot)

    def _get_cookie_value(self, name, host):
        jar = CookieStateStore._cookie_jar_of(self.session.cookies)
        target_host = (host or "").strip().lower()
        now_ts = time.time()
        exact_domain = ""
        parent_domain = ""
        try:
            items = list(jar)
        except Exception:
            return ""
        for ck in items:
            if getattr(ck, "name", "") != name:
                continue
            expires = getattr(ck, "expires", None)
            if expires is not None and float(expires) <= now_ts:
                continue
            dom = str(getattr(ck, "domain", "") or "").strip().lower()
            dom_norm = dom[1:] if dom.startswith(".") else dom
            if not dom_norm:
                continue
            dom_spec = bool(getattr(ck, "domain_specified", dom.startswith(".")))
            val = str(ck.value or "")
            if dom == target_host and not dom_spec:
                return val
            if dom_norm == target_host:
                exact_domain = val
            elif (dom_spec or dom.startswith(".")) and target_host.endswith(f".{dom_norm}"):
                parent_domain = val
        return exact_domain or parent_domain

    @staticmethod
    def _format_error(exc, retries=0):
        suffix = f" (已重试 {retries} 次)" if retries > 0 else ""
        text = f"{type(exc).__name__}: {exc}"
        lower = text.lower()
        if isinstance(exc, requests.exceptions.ProxyError) or "proxy" in lower:
            return f"代理连接失败{suffix}"
        if isinstance(exc, requests.exceptions.SSLError) or "ssl" in lower or "tls" in lower:
            return f"SSL/TLS 握手失败{suffix}"
        if isinstance(exc, requests.exceptions.Timeout) or "timed out" in lower or "timeout" in lower:
            return f"请求超时{suffix}"
        if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
            return f"连接被远端关闭{suffix}"
        if isinstance(exc, requests.exceptions.ConnectionError) or "connect" in lower:
            return f"网络连接失败{suffix}"
        return f"{type(exc).__name__}{suffix}"

    @staticmethod
    def _decode_response(resp):
        raw = getattr(resp, "content", None)
        if not isinstance(raw, (bytes, bytearray)):
            return getattr(resp, "text", "") or ""
        return raw.decode("utf-8", errors="replace")

    @classmethod
    def _is_trusted_url(cls, url):
        parsed = urlparse(url or "")
        return parsed.scheme == "https" and parsed.hostname in cls.TRUSTED_HOSTS

    @staticmethod
    def _has_expected_app_markup(html_text, parsed_form=None):
        if parsed_form is not None and (
            parsed_form.find_form("clogs") is not None or parsed_form.find_form("challenge_form") is not None
        ):
            return True
        raw = html_text or ""
        return any(
            tok in raw
            for tok in (
                'id="clogs"',
                "id='clogs'",
                'id="challenge_form"',
                "id='challenge_form'",
                "zone-collection-wrapper",
                "zone-record",
            )
        )

    @classmethod
    def _detect_bot_block(cls, resp, html_text, parsed_form=None):
        status = getattr(resp, "status_code", 0)
        if status in (403, 521):
            return f"触发安全防护或风控拦截 (HTTP {status})"
        if status == 429:
            return "触发频率限制 (HTTP 429)，请稍后再试"
        raw_head = (html_text or "")[:16000].lower()
        plain_head = _strip_tags(html_text)[:16000].lower()
        if any(m in raw_head for m in cls.RAW_WAF_MARKERS) or any(m in plain_head for m in cls.TEXT_WAF_MARKERS):
            return f"触发人机校验或 WAF 拦截 (HTTP {status})"
        if not cls._has_expected_app_markup(html_text, parsed_form) and any(
            m in plain_head for m in cls.BROWSER_BLOCK_MARKERS
        ):
            return "触发 No-IP 浏览器指纹拦截 (Your browser is out of date)，建议安装 curl_cffi 或更换代理"
        if parsed_form is not None and parsed_form.has_captcha_widget:
            return "页面要求完成交互式验证码 (CAPTCHA)，脚本不绕过验证码，请手动登录处理"
        return ""

    def _request_raw(self, method, url, *, allow_retry=True, **kwargs):
        if not self._is_trusted_url(url):
            host = urlparse(url or "").hostname or "unknown"
            return None, f"拦截非受信目标地址 ({host})"
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("NOIP_INSECURE_TLS"))
        kwargs["allow_redirects"] = False
        attempts = (self.max_retries + 1) if allow_retry else 1
        last_exc = None
        for attempt in range(attempts):
            try:
                resp = self.session.request(method, url, **kwargs)
                if allow_retry and resp.status_code in self.RETRY_STATUS_CODES and attempt < attempts - 1:
                    delay = 2 ** (attempt + 1)
                    retry_after = str((getattr(resp, "headers", None) or {}).get("Retry-After", "") or "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    self._reset_session()
                    time.sleep(delay)
                    continue
                return resp, ""
            except Exception as exc:
                last_exc = exc
                if allow_retry and attempt < attempts - 1:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    self._reset_session()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, attempt if allow_retry else 0)
        return None, self._format_error(last_exc, self.max_retries if allow_retry else 0)

    def _request_trusted(self, method, url, *, allow_retry=True, max_hops=8, **kwargs):
        current_method = method.upper()
        current_url = url
        current_kwargs = dict(kwargs)
        current_retry = allow_retry
        for _ in range(max_hops):
            resp, err = self._request_raw(current_method, current_url, allow_retry=current_retry, **current_kwargs)
            if err or resp is None:
                return None, "", current_url, err
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = str((getattr(resp, "headers", None) or {}).get("Location", "") or "").strip()
                if not loc:
                    return resp, self._decode_response(resp), current_url, ""
                next_url = urljoin(current_url, loc)
                if not self._is_trusted_url(next_url):
                    host = urlparse(next_url).hostname or "unknown"
                    return None, "", next_url, f"拦截非预期跨站重定向 ({host})"
                if resp.status_code in (301, 302, 303) and current_method != "GET":
                    current_method = "GET"
                    current_kwargs.pop("data", None)
                    current_kwargs.pop("json", None)
                    headers = dict(current_kwargs.get("headers") or {})
                    for drop_key in ("Content-Type", "Origin", "X-CSRF-TOKEN", "X-XSRF-TOKEN"):
                        headers.pop(drop_key, None)
                    current_kwargs["headers"] = headers
                    current_retry = False
                current_url = next_url
                continue
            return resp, self._decode_response(resp), current_url, ""
        return None, "", current_url, "重定向次数过多"

    @staticmethod
    def _is_login_page(url, html_text, parser=None):
        path = urlparse(url or "").path.lower()
        if path.startswith("/login"):
            return True
        if parser is not None and parser.find_form("clogs") is not None:
            return True
        return 'id="clogs"' in (html_text or "") or "id='clogs'" in (html_text or "")

    @staticmethod
    def _is_2fa_page(url, html_text, parser=None):
        path = urlparse(url or "").path.lower()
        if "/2fa/verify" in path:
            return True
        if parser is not None and parser.find_form("challenge_form") is not None:
            return True
        return 'id="challenge_form"' in (html_text or "") or "id='challenge_form'" in (html_text or "")

    @classmethod
    def _is_authenticated_records_page(cls, resp, url, html_text, parsed_records):
        if resp is None or resp.status_code != 200:
            return False
        parsed_url = urlparse(url or "")
        if parsed_url.hostname != "my.noip.com" or parsed_url.path.rstrip("/") != "/dns/records":
            return False
        if cls._is_login_page(url, html_text) or cls._is_2fa_page(url, html_text):
            return False
        if parsed_records.get("is_records_page") or parsed_records.get("records"):
            return True
        lower = (html_text or "").lower()
        return "/auth/logout" in lower or "dns/records" in lower or "dynamic dns" in lower

    @classmethod
    def _classify_login_failure(cls, parser, html_text):
        alert_text = " ".join(parser.alerts).lower()
        full_text = _strip_tags(html_text).lower()
        bad_cred_alert = ("invalid", "incorrect", "wrong", "credentials", "do not match", "unable to sign in")
        bad_cred_full = (
            "invalid username",
            "invalid password",
            "invalid email",
            "invalid login",
            "invalid credentials",
            "incorrect username",
            "incorrect password",
            "wrong password",
            "do not match",
            "unable to sign in",
            "account could not be found",
        )
        for text, cred_markers in ((alert_text, bad_cred_alert), (full_text, bad_cred_full)):
            if not text:
                continue
            if any(m in text for m in cls.CAPTCHA_ERROR_MARKERS):
                return "登录触发验证码校验 (CAPTCHA)，脚本不绕过验证码，请手动登录确认"
            if any(m in text for m in cls.LOCKOUT_MARKERS):
                return "登录失败: 账号触发频率限制或临时锁定，请稍后手动检查"
            if any(m in text for m in cred_markers):
                return "登录失败: 用户名或密码错误"
        return "登录失败: 仍停留在登录页，请检查账号密码或是否触发额外风控校验"

    @staticmethod
    def _build_form_fields(form):
        fields = {}
        checkbox_inputs = []
        code_input_name = ""
        for inp in form.get("inputs", ()):
            name = inp.get("name", "")
            if not name:
                continue
            tag = inp.get("tag", "input")
            inp_type = inp.get("type", "")
            if tag == "button":
                effective_type = inp_type or "submit"
                if effective_type == "submit" and inp.get("value"):
                    fields[name] = inp["value"]
                continue
            if inp_type in ("button", "reset", "image"):
                continue
            if inp_type in ("checkbox", "radio"):
                checkbox_inputs.append(inp)
                if inp.get("checked"):
                    fields[name] = inp.get("value") or "1"
            elif inp_type == "submit":
                if inp.get("value"):
                    fields[name] = inp["value"]
            else:
                fields[name] = inp.get("value", "")
                if inp_type in ("text", "tel", "number", "") and (
                    "code" in name.lower() or "otp" in name.lower() or inp.get("id", "").lower() == "challenge_code"
                ):
                    code_input_name = name
        return fields, checkbox_inputs, code_input_name

    def _try_cached_session(self):
        cached = self.state_store.load_account_cookies(self.username)
        if not cached:
            return None, "", "", ""
        CookieStateStore.apply_cookies(self.session.cookies, cached)
        resp, html_text, final_url, err = self._request_trusted("GET", self.RECORDS_URL, allow_retry=True)
        return resp, html_text, final_url, err

    def _prepare_2fa_payload(self, tfa_html, tfa_url):
        parser = _FormAndMetaParser()
        parser.feed(tfa_html or "")
        form = parser.find_form("challenge_form", action_hint="/2fa/verify")
        if form is None:
            return "", {}, {}, "进入二步验证页但未能解析验证表单 (#challenge_form)"

        fields, checkboxes, code_input_name = self._build_form_fields(form)
        challenge_type = str(fields.get("type") or "").strip().lower()
        plain_lower = _strip_tags(tfa_html).lower()
        is_email_otp = (
            "email" in challenge_type
            or "pin" in challenge_type
            or "sms" in challenge_type
            or (not challenge_type and any(m in plain_lower for m in self.EMAIL_OTP_MARKERS))
        )
        if is_email_otp:
            return (
                "",
                {},
                {},
                "触发邮箱验证码校验 (email_pin)，当前脚本仅支持 TOTP 验证器；"
                "请登录 No-IP 网页端 Account -> Security 开启 Authenticator App (TOTP) 并在环境变量中配置 totp_secret",
            )
        if not self.totp_secret:
            return "", {}, {}, "账号已开启 TOTP 二步验证，但未配置 totp_secret (或 NOIP_TOTP_SECRET)"

        try:
            totp_code = _generate_totp_safe(self.totp_secret)
        except ValueError:
            return "", {}, {}, "totp_secret 格式无效，请检查 Base32 密钥配置"

        csrf_token = fields.get("_token") or parser.meta_tokens.get("csrf-token") or parser.meta_tokens.get("token") or ""
        if csrf_token:
            fields["_token"] = csrf_token
        fields[code_input_name or "challenge_code"] = totp_code

        trust_box = next((cb for cb in checkboxes if "trust" in cb.get("name", "").lower()), None)
        trust_name = trust_box["name"] if trust_box else "trust_device"
        trust_val = (trust_box.get("value") or "1") if trust_box else "1"
        fields[trust_name] = trust_val

        post_url = urljoin(tfa_url or self.TFA_POST_URL, form.get("action") or self.TFA_POST_URL)
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.WWW_BASE,
            "Referer": tfa_url or self.TFA_POST_URL,
        }
        if csrf_token:
            headers["X-CSRF-TOKEN"] = csrf_token
        return post_url, fields, headers, ""

    @staticmethod
    def _post_status_error(resp):
        status = getattr(resp, "status_code", 0)
        if status == 419:
            return "会话或 CSRF 校验已过期 (HTTP 419)，请稍后重试"
        if status >= 500:
            return f"No-IP 服务端异常 (HTTP {status})，请稍后重试"
        return ""

    def _handle_2fa(self, tfa_html, tfa_url):
        post_url, fields, headers, prep_err = self._prepare_2fa_payload(tfa_html, tfa_url)
        if prep_err:
            return None, "", tfa_url, prep_err

        # 绝不重试 2FA POST，防止验证码被消费或触发风控锁定
        resp, post_html, final_url, err = self._request_trusted(
            "POST",
            post_url,
            allow_retry=False,
            data=fields,
            headers=headers,
        )
        if err or resp is None:
            return None, "", final_url, f"提交二步验证失败 ({err or '无响应'})"

        post_parser = _FormAndMetaParser()
        post_parser.feed(post_html or "")
        block_err = self._detect_bot_block(resp, post_html, post_parser) or self._post_status_error(resp)
        if block_err:
            result = (None, "", final_url, block_err)
        elif self._is_2fa_page(final_url, post_html, post_parser):
            result = (None, "", final_url, "二步验证 (TOTP) 未通过，请检查 totp_secret 是否正确及服务器时间是否同步")
        elif self._is_login_page(final_url, post_html, post_parser):
            result = (None, "", final_url, "二步验证后会话失效并退回登录页")
        else:
            result = (resp, post_html, final_url, "")
        return result

    def _prepare_login_payload(self, resp, login_html, login_url):
        parser = _FormAndMetaParser()
        parser.feed(login_html or "")
        block_err = self._detect_bot_block(resp, login_html, parser)
        if block_err:
            return "", {}, {}, block_err

        form = parser.find_form("clogs", action_hint="/login")
        if form is None:
            return "", {}, {}, "未能从登录页提取登录表单 (#clogs)，可能页面结构变化"

        fields, _, _ = self._build_form_fields(form)
        csrf_token = fields.get("_token") or parser.meta_tokens.get("csrf-token") or parser.meta_tokens.get("token") or ""
        if not csrf_token:
            return "", {}, {}, "未能从登录页提取 CSRF Token (_token)"

        fields["_token"] = csrf_token
        fields["username"] = self.username
        fields["password"] = self.password
        fields["submit_login_page"] = fields.get("submit_login_page") or "1"
        fields.setdefault("intended_hash", "")
        fields["g-recaptcha-response"] = ""
        fields.setdefault("should_show_questionnaire", "")

        post_url = urljoin(login_url or self.LOGIN_POST_URL, form.get("action") or self.LOGIN_POST_URL)
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.WWW_BASE,
            "Referer": login_url or self.LOGIN_URL,
            "X-CSRF-TOKEN": csrf_token,
        }
        return post_url, fields, headers, ""

    def _login(self, prefetched_login=None):
        if prefetched_login is not None:
            resp, login_html, login_url = prefetched_login
        else:
            resp, login_html, login_url, err = self._request_trusted("GET", self.LOGIN_URL, allow_retry=True)
            if err or resp is None:
                return None, "", login_url, f"访问登录页失败 ({err or '无响应'})"

        post_url, fields, headers, prep_err = self._prepare_login_payload(resp, login_html, login_url)
        if prep_err:
            return None, "", login_url, prep_err

        # 绝不重试登录 POST，防止连续失败触发账号锁定或 CAPTCHA
        post_resp, post_html, final_url, post_err = self._request_trusted(
            "POST",
            post_url,
            allow_retry=False,
            data=fields,
            headers=headers,
        )
        if post_err or post_resp is None:
            return None, "", final_url, f"登录请求失败 ({post_err or '无响应'})"

        post_parser = _FormAndMetaParser()
        post_parser.feed(post_html or "")
        post_block = self._detect_bot_block(post_resp, post_html, post_parser) or self._post_status_error(post_resp)
        if post_block:
            result = (None, "", final_url, post_block)
        elif self._is_2fa_page(final_url, post_html, post_parser):
            result = self._handle_2fa(post_html, final_url)
        elif self._is_login_page(final_url, post_html, post_parser):
            result = (None, "", final_url, self._classify_login_failure(post_parser, post_html))
        else:
            result = (post_resp, post_html, final_url, "")
        return result

    def _fetch_records_page(self, candidate=None):
        if candidate is not None:
            resp, html_text, final_url = candidate
            parsed = self._parse_records_html(html_text)
            if self._is_authenticated_records_page(resp, final_url, html_text, parsed):
                return resp, html_text, parsed, ""

        resp, html_text, final_url, err = self._request_trusted(
            "GET",
            self.RECORDS_URL,
            allow_retry=True,
            headers={"Referer": f"{self.MY_BASE}/"},
        )
        if err or resp is None:
            return None, "", None, f"访问域名列表页失败 ({err or '无响应'})"

        block_err = self._detect_bot_block(resp, html_text)
        if block_err:
            return None, "", None, block_err

        parsed = self._parse_records_html(html_text)
        if not self._is_authenticated_records_page(resp, final_url, html_text, parsed):
            if self._is_login_page(final_url, html_text):
                return None, "", None, "会话未生效，访问 /dns/records 被重定向回登录页"
            return None, "", None, f"未能识别域名列表页结构 (HTTP {resp.status_code})"
        return resp, html_text, parsed, ""

    @staticmethod
    def _parse_records_html(html_text):
        parser = _DnsRecordsParser()
        parser.feed(html_text or "")
        return parser.finalize()

    @classmethod
    def _evaluate_touch_response(cls, resp, body):
        block_err = cls._detect_bot_block(resp, body)
        if block_err:
            return False, block_err
        if resp.status_code in (301, 302, 303, 401):
            return False, f"续期请求鉴权失效 (HTTP {resp.status_code})"
        if resp.status_code != 200:
            return False, f"HTTP {resp.status_code}"
        stripped = (body or "").strip()
        if stripped.startswith("{"):
            try:
                payload = json.loads(stripped)
            except ValueError:
                payload = None
            if isinstance(payload, dict) and "success" in payload and not payload.get("success"):
                msg = str(payload.get("message") or payload.get("error") or "服务端返回 success=false").strip()
                return False, msg[:120]
        return True, ""

    def _touch_hostname(self, rec, csrf_token):
        touch_url = rec.get("touch_url") or ""
        if not touch_url:
            return False, "缺少续期链接"
        zone = rec.get("zone") or ""
        referer = f"{self.RECORDS_URL}?jump_to_zone={quote(zone)}" if zone else self.RECORDS_URL
        headers = {
            "Accept": "*/*",
            "HX-Request": "true",
            "HX-Current-URL": referer,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": referer,
        }
        if csrf_token:
            headers["X-CSRF-TOKEN"] = csrf_token
        xsrf_raw = self._get_cookie_value("XSRF-TOKEN", "my.noip.com")
        if xsrf_raw:
            headers["X-XSRF-TOKEN"] = unquote(xsrf_raw)

        resp, err = self._request_raw("GET", touch_url, allow_retry=True, headers=headers)
        if err or resp is None:
            return False, err or "无响应"
        return self._evaluate_touch_response(resp, self._decode_response(resp))

    def _verify_renewals(self, touched_records):
        _, _, refreshed, err = self._fetch_records_page()
        if err or refreshed is None:
            return {r["fqdn"]: ("unverified", f"续期已提交但复核失败 ({err})") for r in touched_records}, None
        self.state_store.save_account_cookies(self.username, self.session.cookies)
        by_id = {r["host_id"]: r for r in refreshed["records"] if r.get("host_id")}
        by_fqdn = {r["fqdn"].lower(): r for r in refreshed["records"] if r.get("fqdn")}
        statuses = {}
        for orig in touched_records:
            cur = by_id.get(orig.get("host_id")) or by_fqdn.get(orig["fqdn"].lower())
            still_pending = bool(cur and (cur.get("has_banner") or cur.get("touch_url")))
            if still_pending:
                statuses[orig["fqdn"]] = ("unverified", "续期已提交但页面仍显示待确认，请手动核查")
            else:
                statuses[orig["fqdn"]] = ("confirmed", "续期成功 (已复核)")
        return statuses, refreshed

    def _ensure_authenticated_records(self):
        cached_resp, cached_html, cached_url, cached_err = self._try_cached_session()
        if cached_err and cached_err.startswith("拦截"):
            return None, False, cached_err
        prefetched_login = None
        if cached_resp is not None and not cached_err:
            block_err = self._detect_bot_block(cached_resp, cached_html)
            if block_err:
                return None, False, block_err
            parsed_cached = self._parse_records_html(cached_html)
            if self._is_authenticated_records_page(cached_resp, cached_url, cached_html, parsed_cached):
                self.state_store.save_account_cookies(self.username, self.session.cookies)
                return parsed_cached, True, ""
            if cached_resp.status_code == 200 and self._is_login_page(cached_url, cached_html):
                prefetched_login = (cached_resp, cached_html, cached_url)

        login_resp, login_html, login_url, login_err = self._login(prefetched_login=prefetched_login)
        if login_err or login_resp is None:
            return None, False, login_err or "登录失败"

        candidate = (login_resp, login_html, login_url)
        _, _, parsed, rec_err = self._fetch_records_page(candidate=candidate)
        if rec_err or parsed is None:
            return None, False, rec_err or "获取域名列表失败"
        self.state_store.save_account_cookies(self.username, self.session.cookies)
        return parsed, False, ""

    @staticmethod
    def _format_active_host(rec):
        if rec.get("expires_days") is not None:
            return f"{rec['fqdn']} (正常，剩余 {rec['expires_days']} 天)"
        if rec.get("last_update"):
            return f"{rec['fqdn']} (正常，最近更新 {rec['last_update']})"
        return f"{rec['fqdn']} (正常，未到续期窗口)"

    def run(self):
        rows = []
        if self.name:
            rows.append(("账号备注", self.name))
        if self.username:
            rows.append(("账号", _mask_username(self.username)))

        if not self.username or not self.password:
            rows.append(("结果", "配置不完整: 缺少 username 或 password"))
            return "\n".join(f"{k}: {v}" for k, v in rows), True

        parsed, reused_session, auth_err = self._ensure_authenticated_records()
        if auth_err or parsed is None:
            rows.append(("状态", auth_err or "认证失败"))
            return "\n".join(f"{k}: {v}" for k, v in rows), True

        rows.append(("会话", "复用本地会话" if reused_session else "已重新登录并刷新本地会话"))
        records = parsed.get("records") or []
        if not records:
            rows.append(("域名列表", "当前账号下未发现免费域名记录"))
            return "\n".join(f"{k}: {v}" for k, v in rows), False

        csrf_token = parsed.get("csrf_token") or ""
        renewable = [r for r in records if r.get("touch_url")]
        unconfirmable = [
            r
            for r in records
            if not r.get("touch_url")
            and (r.get("has_banner") or (r.get("expires_days") is not None and r["expires_days"] <= 7))
        ]
        active = [r for r in records if r not in renewable and r not in unconfirmable]

        touched_ok = []
        touch_failed = []
        for idx, rec in enumerate(renewable):
            if idx > 0:
                time.sleep(0.8)
            ok, err = self._touch_hostname(rec, csrf_token)
            if ok:
                touched_ok.append(rec)
            else:
                touch_failed.append((rec, err))

        verified_map = {}
        if touched_ok:
            verified_map, _ = self._verify_renewals(touched_ok)

        confirmed_count = sum(1 for st, _ in verified_map.values() if st == "confirmed")
        unverified_count = sum(1 for st, _ in verified_map.values() if st != "confirmed")
        needs_notify = bool(touched_ok or touch_failed or unconfirmable)

        summary_parts = [f"共 {len(records)} 个域名"]
        if confirmed_count:
            summary_parts.append(f"已续期 {confirmed_count} 个")
        if unverified_count:
            summary_parts.append(f"待核查 {unverified_count} 个")
        if touch_failed:
            summary_parts.append(f"续期失败 {len(touch_failed)} 个")
        if unconfirmable:
            summary_parts.append(f"即将过期且无续期按钮 {len(unconfirmable)} 个")
        if not needs_notify:
            summary_parts.append("全部无需续期")
        rows.append(("巡检结果", "，".join(summary_parts)))

        for rec in touched_ok:
            _, detail = verified_map.get(rec["fqdn"], ("unverified", "待核查"))
            rows.append(("域名续期", f"{rec['fqdn']} -> {detail}"))
        for rec, err in touch_failed:
            rows.append(("续期失败", f"{rec['fqdn']} -> {err}"))
        for rec in unconfirmable:
            hint = rec.get("expires_text") or (
                f"剩余 {rec['expires_days']} 天" if rec.get("expires_days") is not None else "临近过期"
            )
            rows.append(("过期告警", f"{rec['fqdn']} ({hint}) 未找到自动续期按钮，请手动登录确认"))
        for rec in active:
            rows.append(("域名状态", self._format_active_host(rec)))

        return "\n".join(f"{k}: {v}" for k, v in rows), needs_notify


def parse_max_retries():
    raw = (os.getenv("NOIP_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return NoIPRenew.DEFAULT_RETRIES


def _normalize_account_dict(item, *, default_ua, default_impersonate, default_proxy):
    username = str(item.get("username") or item.get("email") or item.get("user") or "").strip()
    raw_pwd = item.get("password")
    if raw_pwd is None:
        raw_pwd = item.get("pass")
    if raw_pwd is None:
        raw_pwd = item.get("pwd")
    password = "" if raw_pwd is None else str(raw_pwd)
    totp_secret = str(
        item.get("totp_secret")
        or item.get("totp")
        or item.get("otp_secret")
        or item.get("secret")
        or item.get("2fa")
        or ""
    ).strip()
    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
    impersonate = str(item.get("impersonate") or "").strip() or default_impersonate
    proxy = str(item.get("proxy") or "").strip() or default_proxy
    name = str(item.get("name") or "").strip()
    return {
        "username": username,
        "password": password,
        "totp_secret": totp_secret,
        "ua": ua,
        "impersonate": impersonate,
        "proxy": proxy,
        "name": name,
    }


def load_accounts():
    default_ua = (os.getenv("NOIP_UA") or os.getenv("noip_ua") or "").strip()
    default_impersonate = (os.getenv("NOIP_IMPERSONATE") or "").strip()
    default_proxy = (os.getenv("NOIP_PROXY") or os.getenv("noip_proxy") or "").strip()

    raw = (
        os.getenv("NOIP_ACCOUNTS")
        or os.getenv("NOIP_ACCOUNT")
        or os.getenv("noip_accounts")
        or os.getenv("NOIP_USERS")
        or ""
    ).strip()

    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return [], "NOIP_ACCOUNTS 必须为合法 JSON 数组或对象 (为避免密码中的 : 或 & 冲突，不支持分隔符拼接；单账号也可使用 NOIP_USERNAME + NOIP_PASSWORD)"
        if isinstance(data, dict):
            if "NOIP" in data:
                data = data["NOIP"]
            elif "accounts" in data:
                data = data["accounts"]
            else:
                data = [data]
        if not isinstance(data, list):
            return [], "NOIP_ACCOUNTS JSON 顶层必须为数组或对象"
        accounts = [
            _normalize_account_dict(
                item,
                default_ua=default_ua,
                default_impersonate=default_impersonate,
                default_proxy=default_proxy,
            )
            for item in data
            if isinstance(item, dict)
        ]
        if not accounts:
            return [], "NOIP_ACCOUNTS 未解析到有效账号对象"
        return accounts, ""

    single_user = (os.getenv("NOIP_USERNAME") or os.getenv("NOIP_EMAIL") or os.getenv("NOIP_USER") or "").strip()
    single_pass_raw = os.getenv("NOIP_PASSWORD")
    if single_pass_raw is None:
        single_pass_raw = os.getenv("NOIP_PASS")
    single_pass = "" if single_pass_raw is None else single_pass_raw.strip("\r\n")
    single_totp = (os.getenv("NOIP_TOTP_SECRET") or os.getenv("NOIP_TOTP") or os.getenv("NOIP_2FA_SECRET") or "").strip()
    single_name = (os.getenv("NOIP_NAME") or "").strip()

    if single_user or single_pass:
        return [
            {
                "username": single_user,
                "password": single_pass,
                "totp_secret": single_totp,
                "ua": default_ua,
                "impersonate": default_impersonate,
                "proxy": default_proxy,
                "name": single_name,
            }
        ], ""
    return [], ""


def main():
    title = (os.getenv("NOIP_NOTIFY_TITLE") or "No-IP 域名续期").strip() or "No-IP 域名续期"
    accounts, config_err = load_accounts()
    if config_err:
        print(f"配置错误: {config_err}")
        send_notification(title, f"配置错误: {config_err}")
        return
    if not accounts:
        print("未检测到环境变量 NOIP_ACCOUNTS (或 NOIP_USERNAME / NOIP_PASSWORD)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    store = CookieStateStore((os.getenv("NOIP_STATE_FILE") or "").strip())
    notify_only_action = _parse_bool_env("NOIP_NOTIFY_ONLY_ACTION", default=True)

    results = []
    any_needs_notify = False
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res, needs_notify = NoIPRenew(
                username=acc["username"],
                password=acc["password"],
                totp_secret=acc["totp_secret"],
                ua=acc["ua"],
                impersonate=acc["impersonate"],
                proxy=acc["proxy"],
                name=acc["name"],
                max_retries=max_retries,
                state_store=store,
            ).run()
        except Exception as exc:
            res = f"续期异常: {NoIPRenew._format_error(exc)}"
            needs_notify = True
        any_needs_notify = any_needs_notify or needs_notify
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    if not notify_only_action or any_needs_notify:
        send_notification(title, content)
    else:
        print("通知推送: 所有域名状态正常且无需续期，按 NOIP_NOTIFY_ONLY_ACTION=true 跳过推送")


if __name__ == "__main__":
    main()
