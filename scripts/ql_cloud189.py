#!/usr/bin/env python3
"""
new Env('天翼云盘每日签到');
cron: 0 5 0 * * *

独立版天翼云盘每日签到脚本 (适用于青龙面板 / 本地定时任务)
支持免关设备锁的 SSON / COOKIE_LOGIN_USER / Token 凭证签到 (配合 Surge 一键抓包),
同时保留 PC OAuth2 RSA 账密登录 (内置纯 Python RSA 加密, 无需额外安装 rsa 库),
并自动在本地缓存 accessToken / refreshToken 实现长期自动续期。

环境变量说明:
1. CLOUD189_COOKIE (推荐, 免关设备锁, 支持 Surge「天翼云盘 Get Cookie」自动抓取)
   - 格式 A (Surge 抓包 JSON 数组):
     [{"sson": "...", "deviceId": "...", "cookieLoginUser": "...", "name": "主号"}]
   - 格式 B (Cookie 字符串, 包含 SSON=... 或 COOKIE_LOGIN_USER=... 或 SESSIONKEY=...):
     SSON=xxxxxxxx; DEVICEID=xxxxxxxx
   - 多账号可用换行或 && 分隔
2. CLOUD189_ACCOUNT (可选, 账密登录, 兼容 TY_ACCOUNT 或 CLOUD189_USERNAME/CLOUD189_PASSWORD、TY_USERNAME/TY_PASSWORD)
   - 格式 A (单账号或多账号换行/&分隔): 手机号#密码
     例如: 13800138000#MyPassword123
   - 格式 B (JSON 数组):
     [{"username": "13800138000", "password": "MyPassword123", "deviceId": "", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
   - 若同时配置了单账号 CLOUD189_COOKIE 与账密, 脚本会自动合并为同一账号并优先使用 Cookie/Token 登录。
3. CLOUD189_SMS (可选, 账密首次遇到「设备ID不存在, 需要二次设备校验」时使用)
   - 首次运行会自动向绑定手机发送短信验证码, 将收到的 6 位验证码填入 CLOUD189_SMS 后再运行一次即可完成信任认证
   - 认证通过后自动保存 DEVICEID 与 refreshToken 到本地 .ql_cloud189_state.json (权限 0600), 之后删除 CLOUD189_SMS 即可, 无需关闭账号设备锁
4. CLOUD189_DEVICE_ID (可选)
   - 账密登录时可附加的受信任 DEVICEID Cookie, 用于跳过二次设备校验
5. CLOUD189_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
6. CLOUD189_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
7. CLOUD189_STATE_FILE (可选)
   - 本地 Token 缓存文件路径, 默认为脚本同目录 .ql_cloud189_state.json (权限 0600)
8. CLOUD189_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「天翼云盘每日签到」
"""

import base64
import hashlib
import importlib
import importlib.util
import json
import os
import re
import secrets
import sys
import time
from urllib.parse import parse_qs, urljoin, urlparse

import requests
import urllib3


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


def send_notification(title, content):
    notify_retry_delays = (3, 6, 12)
    send_fn, source = load_ql_notify()
    if send_fn is not None:
        for attempt in range(len(notify_retry_delays) + 1):
            try:
                send_fn(title, content)
                print(f"通知推送: 已通过 {source} 发送")
                return
            except Exception as exc:
                if attempt < len(notify_retry_delays):
                    delay = notify_retry_delays[attempt]
                    print(f"通知推送失败 ({source}, {type(exc).__name__})，{delay}s 后重试")
                    time.sleep(delay)
                    continue
                print(f"通知推送失败 ({source}): {type(exc).__name__}")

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


def _der_read_tlv(data, offset):
    if offset >= len(data):
        raise ValueError("DER truncated")
    tag = data[offset]
    offset += 1
    if offset >= len(data):
        raise ValueError("DER length missing")
    first_len = data[offset]
    offset += 1
    if first_len & 0x80:
        num_bytes = first_len & 0x7F
        length = int.from_bytes(data[offset : offset + num_bytes], "big")
        offset += num_bytes
    else:
        length = first_len
    end = offset + length
    if end > len(data):
        raise ValueError("DER value out of bounds")
    return tag, data[offset:end], end


def _parse_rsa_public_key_der(key_b64):
    cleaned = re.sub(r"-----[^-]+-----|\s+", "", key_b64)
    der = base64.b64decode(cleaned)
    tag, seq_body, _ = _der_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("Invalid RSA public key SEQUENCE")

    t1, v1, pos = _der_read_tlv(seq_body, 0)
    if t1 == 0x02:
        t2, v2, _ = _der_read_tlv(seq_body, pos)
        if t2 != 0x02:
            raise ValueError("Invalid RSAPublicKey exponent")
        return int.from_bytes(v1, "big"), int.from_bytes(v2, "big")

    if t1 == 0x30:
        t2, v2, _ = _der_read_tlv(seq_body, pos)
        if t2 != 0x03 or len(v2) < 2:
            raise ValueError("Invalid SubjectPublicKeyInfo BIT STRING")
        inner_tag, inner_seq, _ = _der_read_tlv(v2[1:], 0)
        if inner_tag != 0x30:
            raise ValueError("Invalid inner RSAPublicKey")
        tn, vn, p2 = _der_read_tlv(inner_seq, 0)
        te, ve, _ = _der_read_tlv(inner_seq, p2)
        if tn != 0x02 or te != 0x02:
            raise ValueError("Invalid RSA integer fields")
        return int.from_bytes(vn, "big"), int.from_bytes(ve, "big")

    raise ValueError("Unsupported RSA public key format")


def rsa_pkcs1_v15_encrypt_hex(public_key_b64, plaintext):
    """纯 Python RSA PKCS#1 v1.5 公钥加密, 返回小写十六进制串。"""
    n, e = _parse_rsa_public_key_der(public_key_b64)
    key_bytes = (n.bit_length() + 7) // 8
    msg = plaintext.encode("utf-8")
    pad_len = key_bytes - len(msg) - 3
    if pad_len < 8:
        raise ValueError("Plaintext too long for RSA key")
    padding = bytearray()
    while len(padding) < pad_len:
        byte = secrets.token_bytes(1)[0]
        if byte != 0:
            padding.append(byte)
    em = b"\x00\x02" + bytes(padding) + b"\x00" + msg
    cipher_int = pow(int.from_bytes(em, "big"), e, n)
    return cipher_int.to_bytes(key_bytes, "big").hex()


def mask_account(account):
    text = str(account or "").strip()
    if len(text) >= 7:
        return f"{text[:3]}****{text[-4:]}"
    return text or "未知账号"


def format_bytes(size_bytes):
    try:
        val = float(size_bytes)
    except (TypeError, ValueError):
        return ""
    if val < 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if val < 1024.0 or unit == "PB":
            return f"{val:.2f} {unit}"
        val /= 1024.0
    return ""


def parse_cookie_map(raw_cookie):
    out = {}
    for chunk in str(raw_cookie or "").split(";"):
        if "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k and v:
            out[k] = v
    return out


def get_cookie_ci(cookie_map, target):
    if target in cookie_map:
        return cookie_map[target]
    lower = target.lower()
    for k, v in cookie_map.items():
        if k.lower() == lower:
            return v
    return ""


def default_state_file():
    custom = (os.getenv("CLOUD189_STATE_FILE") or "").strip()
    if custom:
        return custom
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ql_cloud189_state.json")


def load_state_store(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fp:
            data = json.load(fp)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state_store(path, data):
    if not path:
        return
    tmp_path = f"{path}.tmp"
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception as exc:
        print(f"保存天翼云盘本地缓存失败: {type(exc).__name__}")
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


class Cloud189CheckIn:
    WEB_URL = "https://cloud.189.cn"
    AUTH_URL = "https://open.e.189.cn"
    API_URL = "https://api.cloud.189.cn"

    APP_ID = "9317140619"
    ACCOUNT_TYPE = "02"
    CLIENT_TYPE = "10020"
    PC_VERSION = "7.2.4.0"
    RETURN_URL = "https://m.cloud.189.cn/zhuanti/2020/loginErrorPc/index.html"

    UNIFY_LOGIN_URL = f"{WEB_URL}/api/portal/unifyLoginForPC.action"
    APP_CONF_URL = f"{AUTH_URL}/api/logbox/oauth2/appConf.do"
    ENCRYPT_CONF_URL = f"{AUTH_URL}/api/logbox/config/encryptConf.do"
    LOGIN_SUBMIT_URL = f"{AUTH_URL}/api/logbox/oauth2/loginSubmit.do"
    SEND_SECOND_SMS_URL = f"{AUTH_URL}/api/logbox/oauth2/sendSmsCodeForSecondAuth.do"
    SUBMIT_SECOND_AUTH_URL = f"{AUTH_URL}/api/logbox/oauth2/submitForSecondAuth.do"
    REFRESH_TOKEN_URL = f"{AUTH_URL}/api/oauth2/refreshToken.do"
    GET_SESSION_URL = f"{API_URL}/getSessionForPC.action"
    USER_SIGN_URL = f"{WEB_URL}/mkt/userSign.action"
    API_USER_SIGN_URL = f"{API_URL}/mkt/userSign.action"
    USER_SIZE_URL = f"{WEB_URL}/api/portal/getUserSizeInfo.action"
    API_USER_SIZE_URL = f"{API_URL}/portal/getUserSizeInfo.action"

    ALLOWED_HOST_SUFFIXES = (".189.cn", "189.cn")
    PC_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        username="",
        password="",
        *,
        sms_code="",
        sson="",
        device_id="",
        app_id="",
        cookie="",
        cookie_login_user="",
        session_key="",
        access_token="",
        api_access_token="",
        refresh_token="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
        state_file="",
    ):
        self.username = (username or "").strip()
        self.password = str(password or "")
        self.sms_code = (sms_code or "").strip()
        self.sson = (sson or "").strip()
        self.device_id = (device_id or "").strip()
        self.token_app_id = (app_id or "").strip() or self.APP_ID
        self.cookie = (cookie or "").strip()
        self.cookie_login_user = (cookie_login_user or "").strip()
        self.session_key = (session_key or "").strip()
        self.access_token = (access_token or "").strip()
        self.api_access_token = (api_access_token or "").strip()
        self.refresh_token = (refresh_token or "").strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.state_file = state_file or default_state_file()
        self.login_name = ""
        self.auth_mode = ""

        # 若传入完整 Cookie 字符串，自动补全字段
        if self.cookie:
            cmap = parse_cookie_map(self.cookie)
            if not self.sson:
                self.sson = get_cookie_ci(cmap, "SSON")
            if not self.device_id:
                self.device_id = get_cookie_ci(cmap, "DEVICEID")
            if not self.cookie_login_user:
                self.cookie_login_user = get_cookie_ci(cmap, "COOKIE_LOGIN_USER")
            if not self.session_key:
                self.session_key = get_cookie_ci(cmap, "SESSIONKEY")

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.PC_UA,
                "Accept": "application/json;charset=UTF-8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def _sign_api_accesstoken(params, api_access_token):
        ts = str(int(time.time() * 1000))
        sign_map = dict(params or {})
        sign_map["Timestamp"] = ts
        sign_map["AccessToken"] = api_access_token
        pairs = sorted(f"{k}={v}" for k, v in sign_map.items())
        sig = hashlib.md5("&".join(pairs).encode("utf-8")).hexdigest()
        return {
            "Sign-Type": "1",
            "Signature": sig,
            "Timestamp": ts,
            "Accesstoken": api_access_token,
            "Accept": "application/json;charset=UTF-8",
        }

    def _state_key(self):
        seed = (
            self.username
            or self.sson
            or self.refresh_token
            or self.cookie_login_user
            or self.session_key
            or self.access_token
            or self.api_access_token
            or "default"
        )
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]

    def _load_cached_state(self):
        store = load_state_store(self.state_file)
        entry = store.get(self._state_key())
        return entry if isinstance(entry, dict) else {}

    def _save_cached_state(self, **updates):
        store = load_state_store(self.state_file)
        key = self._state_key()
        entry = store.get(key) if isinstance(store.get(key), dict) else {}
        for k, v in updates.items():
            if v is None:
                entry.pop(k, None)
            elif v != "":
                entry[k] = v
        entry["updatedAt"] = int(time.time())
        store[key] = entry
        save_state_store(self.state_file, store)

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
    def _is_allowed_host(cls, url):
        host = (urlparse(url).hostname or "").lower()
        return any(host == suffix.lstrip(".") or host.endswith(suffix) for suffix in cls.ALLOWED_HOST_SUFFIXES)

    def _request(self, method, url, *, retry_429=True, **kwargs):
        if not self._is_allowed_host(url):
            return None, "拦截了非天翼官方域名请求"
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("CLOUD189_INSECURE_TLS"))
        kwargs.setdefault("allow_redirects", False)
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        retry_codes = self.RETRY_STATUS_CODES if retry_429 else (500, 502, 503, 504)
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.request(method, url, **kwargs)
                if resp.status_code in retry_codes and attempt < self.max_retries:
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
                return resp, ""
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

    def _get_follow_189(self, url, *, params=None, headers=None, max_hops=10):
        cur_url = url
        cur_params = params
        cur_headers = dict(headers) if headers else {}
        for _ in range(max_hops):
            resp, err = self._request("GET", cur_url, params=cur_params, headers=cur_headers)
            cur_params = None
            if err or resp is None:
                return None, err
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location") or ""
                if not loc:
                    return resp, ""
                next_url = urljoin(cur_url, loc)
                if not self._is_allowed_host(next_url):
                    return None, "重定向目标超出天翼官方域名"
                cur_headers["Referer"] = cur_url
                cur_url = next_url
                continue
            return resp, ""
        return None, "登录重定向次数过多"

    def _get_session_for_pc(self, *, redirect_url="", access_token="", app_id=""):
        use_app_id = (app_id or self.token_app_id or self.APP_ID).strip()
        params = {
            "appId": use_app_id,
            "clientType": "TELEPC",
            "version": self.PC_VERSION,
            "channelId": "web_cloud.189.cn",
            "returnType": "JSON",
            "rand": str(int(time.time() * 1000)),
        }
        if redirect_url:
            params["redirectURL"] = redirect_url
        if access_token:
            params["accessToken"] = access_token

        resp, err = self._request(
            "POST",
            self.GET_SESSION_URL,
            params=params,
            headers={
                "Accept": "application/json;charset=UTF-8",
                "X-Request-ID": secrets.token_hex(16),
            },
        )
        if err or resp is None:
            return None, f"换取会话失败 ({err})"
        try:
            data = resp.json()
        except ValueError:
            return None, f"换取会话返回非 JSON (HTTP {resp.status_code})"
        if data.get("sessionKey"):
            return data, ""
        msg = data.get("res_message") or data.get("errorMsg") or data.get("res_code") or f"HTTP {resp.status_code}"
        return None, f"换取会话失败 ({msg})"

    def _refresh_oauth_token(self, refresh_token, app_id=""):
        use_app_id = (app_id or self.token_app_id or self.APP_ID).strip()
        resp, err = self._request(
            "POST",
            self.REFRESH_TOKEN_URL,
            retry_429=False,
            data={
                "clientId": use_app_id,
                "refreshToken": refresh_token,
                "grantType": "refresh_token",
                "format": "json",
            },
            headers={"Accept": "application/json;charset=UTF-8"},
        )
        if err or resp is None:
            return None, f"刷新 Token 失败 ({err})"
        try:
            data = resp.json()
        except ValueError:
            return None, f"刷新 Token 返回非 JSON (HTTP {resp.status_code})"
        if data.get("accessToken"):
            return data, ""
        msg = data.get("msg") or data.get("errorMsg") or data.get("result") or f"HTTP {resp.status_code}"
        return None, f"刷新 Token 失败 ({msg})"

    def _apply_session_payload(self, payload, *, fallback_rt="", fallback_at="", app_id=""):
        self.session_key = str(payload.get("sessionKey") or "").strip()
        login_name = str(payload.get("loginName") or "").strip()
        if login_name:
            self.login_name = login_name
        new_at = str(payload.get("accessToken") or fallback_at or "").strip()
        new_rt = str(payload.get("refreshToken") or fallback_rt or "").strip()
        expires_at = int(time.time()) + 6 * 24 * 3600
        if new_at or new_rt:
            self._save_cached_state(
                accessToken=new_at,
                refreshToken=new_rt,
                appId=app_id or self.token_app_id or self.APP_ID,
                expiresAt=expires_at,
                loginName=self.login_name,
            )

    def _try_token_login(self, access_token, refresh_token, expires_at=0, app_id=""):
        use_app_id = (app_id or self.token_app_id or self.APP_ID).strip()
        now = int(time.time())
        if access_token and (not expires_at or expires_at > now + 300):
            payload, err = self._get_session_for_pc(access_token=access_token, app_id=use_app_id)
            if payload:
                self._apply_session_payload(
                    payload, fallback_rt=refresh_token, fallback_at=access_token, app_id=use_app_id
                )
                self.auth_mode = "Token 缓存"
                return ""
            if refresh_token:
                print(f"缓存 accessToken 失效 ({err})，尝试 refreshToken 续期")

        if refresh_token:
            refreshed, err = self._refresh_oauth_token(refresh_token, app_id=use_app_id)
            if refreshed and refreshed.get("accessToken"):
                new_at = str(refreshed["accessToken"]).strip()
                new_rt = str(refreshed.get("refreshToken") or refresh_token).strip()
                exp_sec = int(refreshed.get("expiresIn") or 6 * 24 * 3600)
                self._save_cached_state(
                    accessToken=new_at,
                    refreshToken=new_rt,
                    appId=use_app_id,
                    expiresAt=int(time.time()) + exp_sec,
                )
                payload, sess_err = self._get_session_for_pc(access_token=new_at, app_id=use_app_id)
                if payload:
                    self._apply_session_payload(payload, fallback_rt=new_rt, fallback_at=new_at, app_id=use_app_id)
                    self.auth_mode = "Token 自动续期"
                    return ""
                return sess_err
            return err
        return "无可用 Token"

    def _login_by_sson(self):
        params = {
            "appId": self.APP_ID,
            "clientType": self.CLIENT_TYPE,
            "returnURL": self.RETURN_URL,
            "timeStamp": str(int(time.time() * 1000)),
        }
        r1, err = self._get_follow_189(self.UNIFY_LOGIN_URL, params=params)
        if err or r1 is None:
            return f"SSON 初始化登录失败 ({err})"

        # 仅在 .e.189.cn 域写入 SSON Cookie，避免外泄
        self.session.cookies.set("SSON", self.sson, domain=".e.189.cn", path="/")
        r2, err = self._get_follow_189(r1.url, headers={"Referer": self.AUTH_URL})
        if err or r2 is None:
            return f"SSON 跳转认证失败 ({err})"

        host2 = (urlparse(r2.url).hostname or "").lower()
        if host2.endswith("open.e.189.cn") or "unifyAccountLogin" in r2.url or "/separate/web/" in r2.url:
            return "SSON Cookie 已失效，请重新用 Surge 抓包"

        payload, err = self._get_session_for_pc(redirect_url=r2.url, app_id=self.APP_ID)
        if err or not payload:
            return f"SSON {err}"
        self._apply_session_payload(payload, app_id=self.APP_ID)
        self.auth_mode = "SSON Cookie"
        return ""

    def _extract_login_params(self, resp):
        parsed = urlparse(resp.url)
        q = parse_qs(parsed.query)
        lt = (q.get("lt") or [""])[0]
        req_id = (q.get("reqId") or [""])[0]
        referer = resp.url
        captcha_token = ""
        param_id = ""
        account_type = self.ACCOUNT_TYPE
        return_url = self.RETURN_URL
        is_oauth2 = "false"

        if lt and req_id:
            rc, err = self._request(
                "POST",
                self.APP_CONF_URL,
                data={"version": "2.0", "appKey": self.APP_ID},
                headers={
                    "lt": lt,
                    "REQID": req_id,
                    "Referer": referer,
                    "Origin": self.AUTH_URL,
                    "Accept": "application/json;charset=UTF-8",
                },
            )
            if err or rc is None:
                return None, f"获取 appConf 失败 ({err})"
            try:
                conf = rc.json()
            except ValueError:
                return None, f"appConf 返回非 JSON (HTTP {rc.status_code})"
            if str(conf.get("result")) != "0":
                return None, f"appConf 失败 ({conf.get('msg') or conf.get('result')})"
            data_conf = conf.get("data") if isinstance(conf.get("data"), dict) else {}
            param_id = str(data_conf.get("paramId") or "")
            account_type = str(data_conf.get("accountType") or self.ACCOUNT_TYPE)
            return_url = str(data_conf.get("returnUrl") or self.RETURN_URL)
            is_oauth2 = str(data_conf.get("isOauth2", False)).lower()
        else:
            html = resp.text or ""
            m_lt = re.search(r'lt\s*=\s*"([^"]+)"', html)
            m_req = re.search(r'reqId\s*=\s*"([^"]+)"', html)
            m_pid = re.search(r'paramId\s*=\s*"([^"]+)"', html)
            m_cap = re.search(r"'captchaToken'\s+value='([^']*)'", html)
            if not (m_lt and m_req and m_pid):
                return None, "未能从登录页提取认证参数"
            lt, req_id, param_id = m_lt.group(1), m_req.group(1), m_pid.group(1)
            if m_cap:
                captcha_token = m_cap.group(1)

        if not param_id:
            return None, "未能获取到登录 paramId"

        return {
            "lt": lt,
            "reqId": req_id,
            "paramId": param_id,
            "captchaToken": captcha_token,
            "referer": referer,
            "accountType": account_type,
            "returnUrl": return_url,
            "isOauth2": is_oauth2,
        }, ""

    def _fetch_encrypt_conf(self, login_params):
        re_resp, err = self._request(
            "POST",
            self.ENCRYPT_CONF_URL,
            data={"appId": self.APP_ID},
            headers={
                "lt": login_params["lt"],
                "REQID": login_params["reqId"],
                "Referer": login_params["referer"],
                "Accept": "application/json;charset=UTF-8",
            },
        )
        if err or re_resp is None:
            return "", "", f"获取加密公钥失败 ({err})"
        try:
            enc_json = re_resp.json()
        except ValueError:
            return "", "", f"encryptConf 返回非 JSON (HTTP {re_resp.status_code})"
        enc_data = enc_json.get("data") if isinstance(enc_json.get("data"), dict) else {}
        pub_key = str(enc_data.get("pubKey") or "").strip()
        prefix = str(enc_data.get("pre") or "{RSA}")
        if not pub_key:
            return "", "", "encryptConf 未返回 pubKey"
        return pub_key, prefix, ""

    def _export_e189_cookies(self):
        saved = []
        try:
            for c in self.session.cookies:
                dom = str(getattr(c, "domain", "") or "")
                if dom.endswith("189.cn"):
                    saved.append({"name": c.name, "value": c.value, "domain": dom, "path": getattr(c, "path", "/")})
        except TypeError:
            pass
        return saved

    def _handle_second_device_auth(self, mobile, login_params, *, enc_user, pub_key, prefix, user_finger):
        if not mobile:
            return "", "登录失败 (需要二次设备校验，但未返回校验手机号)"

        headers = {
            "Referer": login_params["referer"],
            "Origin": self.AUTH_URL,
            "lt": login_params["lt"],
            "REQID": login_params["reqId"],
            "user-finger": user_finger,
            "Accept": "application/json;charset=UTF-8",
        }
        sms_resp, err = self._request(
            "POST",
            self.SEND_SECOND_SMS_URL,
            data={"mobile": mobile, "appKey": self.APP_ID},
            headers=headers,
        )
        if err or sms_resp is None:
            return "", f"触发二次设备校验，发送短信验证码失败 ({err})"
        try:
            sms_json = sms_resp.json()
        except ValueError:
            return "", f"发送二次校验短信返回非 JSON (HTTP {sms_resp.status_code})"
        if str(sms_json.get("result", "")) != "0":
            s_msg = sms_json.get("msg") or sms_json.get("result")
            return "", f"触发二次设备校验，发送短信失败 ({s_msg})"

        self._save_cached_state(
            pendingAuth={
                "mobile": mobile,
                "lt": login_params["lt"],
                "reqId": login_params["reqId"],
                "paramId": login_params["paramId"],
                "referer": login_params["referer"],
                "accountType": login_params["accountType"],
                "returnUrl": login_params["returnUrl"],
                "rsaUser": f"{prefix}{enc_user}",
                "pubKey": pub_key,
                "prefix": prefix,
                "userFinger": user_finger,
                "cookies": self._export_e189_cookies(),
                "createdAt": int(time.time()),
            }
        )
        return "", (
            "触发新设备二次校验，已向绑定手机发送短信验证码；请在 5 分钟内将 6 位验证码填入青龙变量 "
            "CLOUD189_SMS 后重新运行一次即可完成信任认证（之后可删除 CLOUD189_SMS，无需关闭设备锁）"
        )

    def _submit_second_device_sms(self, pending):
        for item in pending.get("cookies") or []:
            if isinstance(item, dict) and item.get("name") and item.get("value"):
                self.session.cookies.set(
                    item["name"],
                    item["value"],
                    domain=item.get("domain") or ".e.189.cn",
                    path=item.get("path") or "/",
                )
        try:
            enc_sms = rsa_pkcs1_v15_encrypt_hex(pending["pubKey"], self.sms_code)
        except Exception as exc:
            return f"二次校验短信 RSA 加密失败 ({type(exc).__name__})"

        headers = {
            "Referer": pending.get("referer") or self.AUTH_URL,
            "Origin": self.AUTH_URL,
            "lt": pending["lt"],
            "REQID": pending["reqId"],
            "user-finger": pending["userFinger"],
            "Accept": "application/json;charset=UTF-8",
        }
        form = {
            "mobile": pending["mobile"],
            "appKey": self.APP_ID,
            "userName": pending["rsaUser"],
            "epd": f"{pending.get('prefix', '{RSA}')}{enc_sms}",
            "accountType": pending.get("accountType") or self.ACCOUNT_TYPE,
            "returnUrl": pending.get("returnUrl") or self.RETURN_URL,
            "isOauth2": "false",
            "cb_SaveName": "1",
            "state": "",
            "paramId": pending["paramId"],
        }
        resp, err = self._request("POST", self.SUBMIT_SECOND_AUTH_URL, data=form, headers=headers)
        if err or resp is None:
            return f"提交二次校验短信失败 ({err})"

        new_device_id = resp.cookies.get("DEVICEID") or self.session.cookies.get("DEVICEID", domain=".e.189.cn")
        if new_device_id:
            self._save_cached_state(deviceId=new_device_id)

        try:
            res = resp.json()
        except ValueError:
            return f"二次校验响应无法解析 (HTTP {resp.status_code})"

        err_msg = ""
        if str(res.get("result", "")) != "0":
            msg = str(res.get("msg") or res.get("message") or res.get("result")).strip()
            err_msg = f"二次设备校验失败 ({msg})"
        else:
            to_url = str(res.get("toUrl") or "").strip()
            if not to_url:
                err_msg = "二次设备校验失败 (未返回 toUrl)"
            else:
                self._save_cached_state(pendingAuth=None)
                payload, sess_err = self._get_session_for_pc(redirect_url=to_url, app_id=self.APP_ID)
                if not sess_err and payload:
                    self._apply_session_payload(payload, app_id=self.APP_ID)
                    self.auth_mode = "短信设备校验"
                else:
                    err_msg = f"二次设备校验通过但{sess_err}"
        return err_msg

    def _submit_password_login(self, login_params, *, enc_user, enc_pass, pub_key, prefix, user_finger):
        form = {
            "version": "v2.0",
            "apToken": "",
            "appKey": self.APP_ID,
            "pageKey": "normal",
            "accountType": login_params["accountType"],
            "userName": f"{prefix}{enc_user}",
            "password": f"{prefix}{enc_pass}",
            "epd": f"{prefix}{enc_pass}",
            "validateCode": "",
            "captchaToken": login_params["captchaToken"],
            "dynamicCheck": "FALSE",
            "clientType": self.CLIENT_TYPE,
            "cb_SaveName": "1",
            "isOauth2": "false",
            "state": "",
            "returnUrl": login_params["returnUrl"],
            "paramId": login_params["paramId"],
        }
        headers = {
            "Referer": login_params["referer"],
            "Origin": self.AUTH_URL,
            "lt": login_params["lt"],
            "REQID": login_params["reqId"],
            "user-finger": user_finger,
            "Accept": "application/json;charset=UTF-8",
        }
        r_submit, err = self._request("POST", self.LOGIN_SUBMIT_URL, data=form, headers=headers)
        if err or r_submit is None:
            return "", f"提交登录失败 ({err})"

        new_device_id = r_submit.cookies.get("DEVICEID") or self.session.cookies.get("DEVICEID", domain=".e.189.cn")
        if new_device_id:
            self._save_cached_state(deviceId=new_device_id)

        try:
            res = r_submit.json()
        except ValueError:
            return "", f"登录响应无法解析 (HTTP {r_submit.status_code})"

        result_code = str(res.get("result", ""))
        msg = str(res.get("msg") or res.get("message") or result_code).strip()
        if result_code != "0":
            if result_code == "-133" or "设备ID" in msg or "二次设备校验" in msg:
                mobile = str(res.get("mobile") or "").strip()
                if mobile:
                    return self._handle_second_device_auth(
                        mobile,
                        login_params,
                        enc_user=enc_user,
                        pub_key=pub_key,
                        prefix=prefix,
                        user_finger=user_finger,
                    )
                return "", (
                    f"登录失败 ({msg}；建议用 Surge 抓包配置 CLOUD189_COOKIE 免关设备锁，"
                    "或在 https://e.dlife.cn/user/index.do 账号安全中关闭设备锁)"
                )
            return "", f"登录失败 ({msg})"

        to_url = str(res.get("toUrl") or "").strip()
        return (to_url, "") if to_url else ("", "登录失败 (未返回 toUrl)")

    def _login_by_password(self):
        cached = self._load_cached_state()
        pending = cached.get("pendingAuth") if isinstance(cached.get("pendingAuth"), dict) else None
        if self.sms_code and pending and (int(time.time()) - int(pending.get("createdAt") or 0) <= 600):
            return self._submit_second_device_sms(pending)

        user_finger = str(cached.get("userFinger") or "").strip()
        if not user_finger:
            user_finger = str(secrets.randbelow(9_000_000_000) + 1_000_000_000)
            self._save_cached_state(userFinger=user_finger)

        device_id = self.device_id or str(cached.get("deviceId") or "").strip()
        if device_id:
            self.session.cookies.set("DEVICEID", device_id, domain=".e.189.cn", path="/")

        r1, err = self._get_follow_189(
            self.UNIFY_LOGIN_URL,
            params={
                "appId": self.APP_ID,
                "clientType": self.CLIENT_TYPE,
                "returnURL": self.RETURN_URL,
                "timeStamp": str(int(time.time() * 1000)),
            },
        )
        if err or r1 is None:
            return f"初始化登录页失败 ({err})"

        login_params, err = self._extract_login_params(r1)
        if not err:
            pub_key, prefix, err = self._fetch_encrypt_conf(login_params)
        if err:
            return err

        try:
            enc_user = rsa_pkcs1_v15_encrypt_hex(pub_key, self.username)
            enc_pass = rsa_pkcs1_v15_encrypt_hex(pub_key, self.password)
        except Exception as exc:
            return f"RSA 加密失败 ({type(exc).__name__})"

        to_url, err = self._submit_password_login(
            login_params,
            enc_user=enc_user,
            enc_pass=enc_pass,
            pub_key=pub_key,
            prefix=prefix,
            user_finger=user_finger,
        )
        if not err:
            payload, err = self._get_session_for_pc(redirect_url=to_url, app_id=self.APP_ID)
            if not err and payload:
                self._apply_session_payload(payload, app_id=self.APP_ID)
                self.auth_mode = "账密登录"
                return ""
            err = f"账密登录成功但{err}"
        return err

    def _prepare_cloud_cookies(self):
        # 仅将云盘站点 Cookie 注入 .cloud.189.cn 域
        if self.cookie:
            for k, v in parse_cookie_map(self.cookie).items():
                if k.upper() in ("SSON", "DEVICEID"):
                    continue
                self.session.cookies.set(k, v, domain=".cloud.189.cn", path="/")
        if self.cookie_login_user:
            self.session.cookies.set("COOKIE_LOGIN_USER", self.cookie_login_user, domain=".cloud.189.cn", path="/")

    def _parse_sign_response(self, resp, err):
        if err or resp is None:
            return None, f"签到请求失败 ({err})", "NET_ERR"
        if resp.status_code in (301, 302, 303, 307, 308):
            return (
                None,
                "当前会话凭证未通过校验 (被重定向到登录页，请用 Safari 登录 cloud.189.cn 与 e.189.cn 重抓 SSON/COOKIE_LOGIN_USER)",
                "AUTH_REDIRECT",
            )
        try:
            data = resp.json()
        except ValueError:
            return None, f"签到接口返回非 JSON (HTTP {resp.status_code})", "BAD_BODY"

        if "netdiskBonus" not in data and "isSign" not in data:
            err_code = str(data.get("errorCode") or data.get("res_code") or "").strip()
            msg = str(data.get("errorMsg") or data.get("msg") or err_code or "未知响应").strip()
            return None, f"签到失败 ({msg})", err_code or "API_ERR"

        bonus = data.get("netdiskBonus", 0)
        is_sign = str(data.get("isSign", "true")).lower() == "true"
        if not is_sign:
            return True, f"签到成功 (+{bonus} MB 空间)", ""
        return True, f"今日已签到 (本次记录 {bonus} MB 空间)", ""

    def _do_sign(self, mode):
        params = {
            "rand": str(int(time.time() * 1000)),
            "clientType": "TELEANDROID",
            "version": "9.0.6",
            "model": "KB2000",
        }
        if mode == "api_token" and (self.api_access_token or self.access_token):
            tok = self.api_access_token or self.access_token
            headers = self._sign_api_accesstoken(params, tok)
            resp, err = self._request("GET", self.API_USER_SIGN_URL, params=params, headers=headers)
            return self._parse_sign_response(resp, err)

        if mode == "session_key" and self.session_key:
            params["sessionKey"] = self.session_key
        headers = {
            "Referer": f"{self.WEB_URL}/web/main/",
            "Accept": "application/json;charset=UTF-8",
        }
        resp, err = self._request("GET", self.USER_SIGN_URL, params=params, headers=headers)
        return self._parse_sign_response(resp, err)

    def _fetch_size_info(self, mode):
        if mode == "api_token" and (self.api_access_token or self.access_token):
            tok = self.api_access_token or self.access_token
            headers = self._sign_api_accesstoken({}, tok)
            resp, err = self._request("GET", self.API_USER_SIZE_URL, headers=headers)
        else:
            params = {"sessionKey": self.session_key} if (mode == "session_key" and self.session_key) else None
            headers = {
                "Referer": f"{self.WEB_URL}/web/main/",
                "Accept": "application/json;charset=UTF-8",
            }
            resp, err = self._request("GET", self.USER_SIZE_URL, params=params, headers=headers)
        if err or resp is None or resp.status_code != 200:
            return ""
        try:
            data = resp.json()
        except ValueError:
            return ""
        cloud_info = data.get("cloudCapacityInfo") if isinstance(data.get("cloudCapacityInfo"), dict) else {}
        used = format_bytes(cloud_info.get("usedSize"))
        total = format_bytes(cloud_info.get("totalSize"))
        if used and total:
            return f"已用 {used} / 总计 {total}"
        return ""

    def _try_auth_and_sign(self):
        errors = []
        cached = self._load_cached_state()
        if not self.login_name and cached.get("loginName"):
            self.login_name = str(cached.get("loginName"))

        def try_cached_token():
            at = self.access_token or str(cached.get("accessToken") or "").strip()
            rt = self.refresh_token or str(cached.get("refreshToken") or "").strip()
            if not (at or rt):
                return False, "", ""
            exp = int(cached.get("expiresAt") or 0) if not self.access_token else 0
            cached_app_id = str(cached.get("appId") or self.token_app_id or self.APP_ID).strip()
            err = self._try_token_login(at, rt, exp, app_id=cached_app_id)
            if not err and self.session_key:
                ok, msg, _ = self._do_sign("session_key")
                return bool(ok), msg, "session_key"
            return False, "" if err == "无可用 Token" else err, ""

        def try_sson():
            if not self.sson:
                return False, "", ""
            err = self._login_by_sson()
            if not err and self.session_key:
                ok, msg, _ = self._do_sign("session_key")
                return bool(ok), msg, "session_key"
            return False, err, ""

        def try_cookie_login_user():
            if not self.cookie_login_user:
                return False, "", ""
            self._prepare_cloud_cookies()
            ok, msg, _ = self._do_sign("cookie")
            if ok:
                self.auth_mode = "网页 Cookie"
            return bool(ok), msg, "cookie"

        def try_api_token():
            if not (self.api_access_token or self.access_token):
                return False, "", ""
            ok, msg, _ = self._do_sign("api_token")
            if ok:
                self.auth_mode = "App AccessToken"
            return bool(ok), msg, "api_token"

        def try_direct_session_key():
            if not self.session_key:
                return False, "", ""
            ok, msg, _ = self._do_sign("session_key")
            if ok:
                self.auth_mode = "SessionKey"
            return bool(ok), msg, "session_key"

        def try_password():
            if not (self.username and self.password):
                return False, "", ""
            err = self._login_by_password()
            if not err and self.session_key:
                ok, msg, _ = self._do_sign("session_key")
                return bool(ok), msg, "session_key"
            return False, err, ""

        # 若明确填入 CLOUD189_SMS 且有待验证会话，优先完成短信二次设备校验
        pending = cached.get("pendingAuth") if isinstance(cached.get("pendingAuth"), dict) else None
        strategies = (
            (try_password,)
            if (self.sms_code and pending and self.username and self.password)
            else (
                try_cached_token,
                try_sson,
                try_cookie_login_user,
                try_api_token,
                try_direct_session_key,
                try_password,
            )
        )
        for strategy in strategies:
            ok, msg, mode = strategy()
            if ok:
                return True, msg, mode
            if msg:
                errors.append(msg)

        return False, errors[-1] if errors else "缺少天翼云盘登录凭证", ""

    def run(self):
        has_any = any(
            [
                self.sson,
                self.cookie_login_user,
                self.session_key,
                self.access_token,
                self.api_access_token,
                self.refresh_token,
                (self.username and self.password),
            ]
        )
        if not has_any:
            return "签到结果: 缺少天翼云盘凭证 (请配置 CLOUD189_COOKIE 或 CLOUD189_ACCOUNT)"

        ok, sign_msg, active_mode = self._try_auth_and_sign()
        raw_name = self.username or self.login_name
        display_name = self.name or (mask_account(raw_name) if raw_name else "天翼云盘账号")
        rows = [("账号", display_name)]
        if self.auth_mode:
            rows.append(("认证方式", self.auth_mode))
        rows.append(("签到结果", sign_msg))

        if ok and active_mode:
            size_text = self._fetch_size_info(active_mode)
            if size_text:
                rows.append(("网盘容量", size_text))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _parse_cookie_entries(raw, default_proxy, default_device_id):
    if not raw:
        return []
    entries = []
    if raw.startswith("[") or raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                parsed = [parsed]
            if isinstance(parsed, list):
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    entries.append(
                        {
                            "username": str(item.get("username") or "").strip(),
                            "password": str(item.get("password") or ""),
                            "sms_code": str(item.get("sms") or item.get("smsCode") or "").strip(),
                            "sson": str(item.get("sson") or item.get("SSON") or "").strip(),
                            "device_id": str(
                                item.get("deviceId")
                                or item.get("device_id")
                                or item.get("DEVICEID")
                                or default_device_id
                            ).strip(),
                            "app_id": str(item.get("appId") or item.get("clientId") or "").strip(),
                            "cookie": str(item.get("cookie") or "").strip(),
                            "cookie_login_user": str(
                                item.get("cookieLoginUser") or item.get("COOKIE_LOGIN_USER") or ""
                            ).strip(),
                            "session_key": str(item.get("sessionKey") or item.get("session_key") or "").strip(),
                            "access_token": str(item.get("accessToken") or item.get("access_token") or "").strip(),
                            "api_access_token": str(
                                item.get("apiAccessToken") or item.get("api_access_token") or ""
                            ).strip(),
                            "refresh_token": str(item.get("refreshToken") or item.get("refresh_token") or "").strip(),
                            "proxy": str(item.get("proxy") or default_proxy).strip(),
                            "name": str(item.get("name") or "").strip(),
                        }
                    )
                return entries
        except json.JSONDecodeError:
            pass

    for line in re.split(r"[\r\n]+|&&", raw):
        chunk = line.strip()
        if not chunk:
            continue
        cmap = parse_cookie_map(chunk)
        if cmap:
            entries.append(
                {
                    "username": "",
                    "password": "",
                    "sms_code": "",
                    "sson": get_cookie_ci(cmap, "SSON"),
                    "device_id": get_cookie_ci(cmap, "DEVICEID") or default_device_id,
                    "app_id": get_cookie_ci(cmap, "appId") or get_cookie_ci(cmap, "clientId"),
                    "cookie": chunk,
                    "cookie_login_user": get_cookie_ci(cmap, "COOKIE_LOGIN_USER"),
                    "session_key": get_cookie_ci(cmap, "SESSIONKEY") or get_cookie_ci(cmap, "sessionKey"),
                    "access_token": get_cookie_ci(cmap, "accessToken"),
                    "api_access_token": get_cookie_ci(cmap, "apiAccessToken"),
                    "refresh_token": get_cookie_ci(cmap, "refreshToken"),
                    "proxy": default_proxy,
                    "name": "",
                }
            )
        else:
            entries.append(
                {
                    "username": "",
                    "password": "",
                    "sms_code": "",
                    "sson": chunk,
                    "device_id": default_device_id,
                    "app_id": "",
                    "cookie": "",
                    "cookie_login_user": "",
                    "session_key": "",
                    "access_token": "",
                    "api_access_token": "",
                    "refresh_token": "",
                    "proxy": default_proxy,
                    "name": "",
                }
            )
    return entries


def _load_password_accounts(default_proxy, default_device_id, default_sms):
    raw = (os.getenv("CLOUD189_ACCOUNT") or os.getenv("TY_ACCOUNT") or "").strip()
    if raw:
        if raw.startswith("[") or raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if isinstance(parsed, list):
                    accounts = []
                    for item in parsed:
                        if isinstance(item, dict) and item.get("username") and item.get("password"):
                            accounts.append(
                                {
                                    "username": str(item["username"]).strip(),
                                    "password": str(item["password"]),
                                    "sms_code": str(item.get("sms") or item.get("smsCode") or default_sms).strip(),
                                    "device_id": str(
                                        item.get("deviceId") or item.get("device_id") or default_device_id
                                    ).strip(),
                                    "proxy": str(item.get("proxy") or default_proxy).strip(),
                                    "name": str(item.get("name") or "").strip(),
                                }
                            )
                    return accounts
            except json.JSONDecodeError:
                pass

        multi_entry_re = re.compile(r"&(?=\s*(?:(?:\+?86)?1\d{10}|[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})#)")
        accounts = []
        for raw_line in raw.splitlines():
            line = raw_line.strip("\r\n")
            if not line.strip():
                continue
            for raw_entry in multi_entry_re.split(line):
                entry = raw_entry.strip("\r\n")
                if "#" not in entry:
                    continue
                user, pwd = entry.split("#", 1)
                if user.strip() and pwd:
                    accounts.append(
                        {
                            "username": user.strip(),
                            "password": pwd,
                            "sms_code": default_sms,
                            "device_id": default_device_id,
                            "proxy": default_proxy,
                            "name": "",
                        }
                    )
        return accounts

    raw_user = (os.getenv("CLOUD189_USERNAME") or os.getenv("TY_USERNAME") or "").strip()
    raw_pwd = os.getenv("CLOUD189_PASSWORD") or os.getenv("TY_PASSWORD") or ""
    if raw_user and raw_pwd:
        users = [u.strip() for u in re.split(r"[\r\n&]+", raw_user) if u.strip()]
        if len(users) == 1:
            return [
                {
                    "username": users[0],
                    "password": raw_pwd.strip("\r\n"),
                    "sms_code": default_sms,
                    "device_id": default_device_id,
                    "proxy": default_proxy,
                    "name": "",
                }
            ]
        pwds = [p.strip("\r\n") for p in raw_pwd.splitlines() if p.strip("\r\n")]
        if len(pwds) != len(users):
            pwds = [p for p in raw_pwd.split("&") if p]
        if len(users) == len(pwds):
            return [
                {
                    "username": u,
                    "password": p,
                    "sms_code": default_sms,
                    "device_id": default_device_id,
                    "proxy": default_proxy,
                    "name": "",
                }
                for u, p in zip(users, pwds)
            ]
    return []


def load_accounts():
    default_proxy = (os.getenv("CLOUD189_PROXY") or "").strip()
    default_device_id = (os.getenv("CLOUD189_DEVICE_ID") or "").strip()
    default_sms = (os.getenv("CLOUD189_SMS") or "").strip()

    raw_cookie = (os.getenv("CLOUD189_COOKIE") or os.getenv("TY_COOKIE") or "").strip()
    cookie_entries = _parse_cookie_entries(raw_cookie, default_proxy, default_device_id)
    pwd_entries = _load_password_accounts(default_proxy, default_device_id, default_sms)

    # 单账号场景下，若同时存在 CLOUD189_COOKIE 与账密环境变量，自动合并为同一账号，避免重复签到
    if len(cookie_entries) == 1 and len(pwd_entries) == 1 and not cookie_entries[0].get("username"):
        merged = dict(pwd_entries[0])
        for k, v in cookie_entries[0].items():
            if v and (
                k not in merged
                or not merged[k]
                or k
                in (
                    "sson",
                    "device_id",
                    "app_id",
                    "cookie",
                    "cookie_login_user",
                    "session_key",
                    "access_token",
                    "api_access_token",
                    "refresh_token",
                )
            ):
                merged[k] = v
        return [merged]

    if cookie_entries and pwd_entries:
        if all(
            not any(
                e.get(k)
                for k in (
                    "sson",
                    "cookie_login_user",
                    "session_key",
                    "access_token",
                    "api_access_token",
                    "refresh_token",
                )
            )
            for e in cookie_entries
        ):
            dev_id = cookie_entries[0].get("device_id", "")
            if dev_id:
                for p in pwd_entries:
                    if not p.get("device_id"):
                        p["device_id"] = dev_id
            return pwd_entries
        return cookie_entries + pwd_entries

    return cookie_entries or pwd_entries


def main():
    title = (os.getenv("CLOUD189_NOTIFY_TITLE") or "天翼云盘每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("CLOUD189_RETRY") or str(Cloud189CheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = Cloud189CheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 CLOUD189_COOKIE 或 CLOUD189_ACCOUNT / CLOUD189_USERNAME 环境变量。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = Cloud189CheckIn(
            username=acc.get("username", ""),
            password=acc.get("password", ""),
            sms_code=acc.get("sms_code", ""),
            sson=acc.get("sson", ""),
            device_id=acc.get("device_id", ""),
            app_id=acc.get("app_id", ""),
            cookie=acc.get("cookie", ""),
            cookie_login_user=acc.get("cookie_login_user", ""),
            session_key=acc.get("session_key", ""),
            access_token=acc.get("access_token", ""),
            api_access_token=acc.get("api_access_token", ""),
            refresh_token=acc.get("refresh_token", ""),
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
            max_retries=max_retries,
        )
        result = checker.run()
        header = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        sections.append(f"{header}{result}")

    summary = "\n\n".join(sections)
    print(summary)
    send_notification(title, summary)


if __name__ == "__main__":
    main()
