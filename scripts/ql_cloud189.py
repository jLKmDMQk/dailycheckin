#!/usr/bin/env python3
"""
new Env('天翼云盘每日签到');
cron: 0 5 0 * * *

独立版天翼云盘每日签到脚本 (适用于青龙面板 / 本地定时任务)
采用 2026 新版 WAP OAuth2 RSA 账密自动登录流程 (内置纯 Python RSA 加密, 无需额外安装 rsa 库),
免抓包每日自动签到领取永久云盘空间。

环境变量说明:
1. CLOUD189_ACCOUNT (必填, 同时兼容 TY_ACCOUNT 或旧版 TY_USERNAME + TY_PASSWORD)
   - 格式 A (推荐, 单账号或多账号换行/&分隔): 手机号#密码
     例如: 13800138000#MyPassword123
   - 格式 B (JSON 数组):
     [{"username": "13800138000", "password": "MyPassword123", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
   - 格式 C (兼容模式): TY_USERNAME 与 TY_PASSWORD (多账号用 & 分隔)
2. CLOUD189_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
3. CLOUD189_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
4. CLOUD189_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「天翼云盘每日签到」
"""

import base64
import importlib
import importlib.util
import json
import os
import re
import secrets
import sys
import time
from urllib.parse import quote, urljoin, urlparse, urlsplit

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
        # PKCS#1 RSAPublicKey: SEQUENCE { n INTEGER, e INTEGER }
        t2, v2, _ = _der_read_tlv(seq_body, pos)
        if t2 != 0x02:
            raise ValueError("Invalid RSAPublicKey exponent")
        return int.from_bytes(v1, "big"), int.from_bytes(v2, "big")

    if t1 == 0x30:
        # X.509 SubjectPublicKeyInfo: SEQUENCE { algId SEQUENCE, BIT STRING { RSAPublicKey } }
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


class Cloud189CheckIn:
    UDB_LOGIN_URL = (
        "https://m.cloud.189.cn/udb/udb_login.jsp"
        "?pageId=1&pageKey=default&clientType=wap"
        "&redirectURL=https://m.cloud.189.cn/zhuanti/2021/shakeLottery/index.html"
    )
    APP_CONF_URL = "https://open.e.189.cn/api/logbox/oauth2/wap/appConf.do"
    LOGIN_SUBMIT_URL = "https://open.e.189.cn/api/logbox/oauth2/loginSubmit.do"
    USER_SIGN_URL = "https://api.cloud.189.cn/mkt/userSign.action"

    ALLOWED_HOST_SUFFIXES = (".189.cn", "189.cn")
    WAP_UA = "Mozilla/5.0 (Linux; Android 12; Mobile) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"
    SIGN_UA = (
        "Mozilla/5.0 (Linux; Android 12; SM-G930K Build/NRD90M; wv) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.0.0 "
        "Mobile Safari/537.36 Ecloud/8.6.3 Android/31"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, username, password, *, proxy="", name="", max_retries=DEFAULT_RETRIES):
        self.username = (username or "").strip()
        self.password = str(password or "")
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.WAP_UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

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

    def _request(self, method, url, **kwargs):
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

    def _get_follow_189(self, url, *, headers=None, max_hops=8):
        cur_url = url
        cur_headers = dict(headers) if headers else {}
        for _ in range(max_hops):
            resp, err = self._request("GET", cur_url, headers=cur_headers)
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

    @staticmethod
    def _add_param(url, key, value):
        if f"{key}=" in url:
            return url
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{key}={quote(str(value))}"

    @staticmethod
    def _parse_json_or_jsonp(text):
        raw = (text or "").strip()
        if raw.startswith("callbackMsg("):
            raw = raw[len("callbackMsg(") :]
            if raw.endswith(");"):
                raw = raw[:-2]
            elif raw.endswith(")"):
                raw = raw[:-1]
        return json.loads(raw)

    def _fetch_login_page(self):
        r1, err = self._get_follow_189(self.UDB_LOGIN_URL)
        if err or r1 is None:
            return None, "", f"初始化登录页失败 ({err})"

        match = re.search(r"https?://[^\s'\"]+", r1.text or "")
        if not match or not self._is_allowed_host(match.group(0)):
            return None, "", "未从登录入口获取到合法 OAuth 跳转地址"
        auto_url = match.group(0)

        r2, err = self._get_follow_189(auto_url, headers={"Referer": self.UDB_LOGIN_URL})
        if err or r2 is None:
            return None, "", f"打开 OAuth 登录页失败 ({err})"

        login_page_url = r2.url.replace("/index.html", "/login.html") if "/index.html" in r2.url else r2.url
        login_page_url = self._add_param(login_page_url, "protocol", "https")
        login_page_url = self._add_param(login_page_url, "showback", "true")

        r3, err = self._get_follow_189(login_page_url, headers={"Referer": auto_url})
        if err or r3 is None:
            return None, "", f"获取账密登录页失败 ({err})"

        key_match = re.search(r'id=["\']j_rsaKey["\'][^>]*value=["\']([^"\']+)["\']', r3.text or "")
        if not key_match:
            key_match = re.search(r'value=["\']([^"\']+)["\'][^>]*id=["\']j_rsaKey["\']', r3.text or "")
        if not key_match:
            return None, "", "未能从登录页提取 j_rsaKey"
        return r3.url, key_match.group(1), ""

    def _fetch_app_conf(self, login_page_url):
        query = urlsplit(login_page_url).query
        conf_url = f"{self.APP_CONF_URL}?{query}" if query else self.APP_CONF_URL
        rc, err = self._request("POST", conf_url, headers={"Referer": login_page_url})
        if err or rc is None:
            return None, f"获取 appConf 失败 ({err})"
        try:
            conf = rc.json()
        except ValueError:
            return None, f"appConf 返回非 JSON (HTTP {rc.status_code})"
        if str(conf.get("result")) != "0":
            return None, f"appConf 失败 ({conf.get('msg') or conf.get('result')})"
        data_conf = conf.get("data") if isinstance(conf.get("data"), dict) else {}
        if not all(data_conf.get(k) for k in ("paramId", "lt", "reqId", "returnUrl")):
            return None, "appConf 返回关键参数不完整"
        return data_conf, ""

    def _submit_login(self, login_page_url, params):
        r_submit, err = self._request(
            "GET",
            self.LOGIN_SUBMIT_URL,
            params=params,
            headers={"Referer": login_page_url, "Accept": "*/*"},
        )
        if err or r_submit is None:
            return f"提交登录失败 ({err})"
        try:
            res = self._parse_json_or_jsonp(r_submit.text)
        except Exception:
            return f"登录响应无法解析 (HTTP {r_submit.status_code})"
        if str(res.get("result")) != "0":
            return f"登录失败 ({res.get('msg') or res.get('message') or res.get('result')})"
        to_url = str(res.get("toUrl") or "").strip()
        if to_url:
            _, redir_err = self._get_follow_189(to_url, headers={"Referer": login_page_url})
            if redir_err:
                return f"登录回调跳转失败 ({redir_err})"
        return ""

    def _login(self):
        login_page_url, rsa_key, err = self._fetch_login_page()
        if err:
            return err
        data_conf, err = self._fetch_app_conf(login_page_url)
        if err:
            return err

        lt = str(data_conf["lt"])
        self.session.headers.update({"lt": lt})
        user_plain = self.username
        if str(data_conf.get("hasAt", "false")).lower() == "true" and "@" not in user_plain:
            user_plain = f"{user_plain}@189.cn"

        try:
            enc_user = rsa_pkcs1_v15_encrypt_hex(rsa_key, user_plain)
            enc_pass = rsa_pkcs1_v15_encrypt_hex(rsa_key, self.password)
        except Exception as exc:
            return f"RSA 加密失败 ({type(exc).__name__})"

        params = {
            "apptype": "wap",
            "appKey": str(data_conf.get("appKey") or "cloud"),
            "accountType": str(data_conf.get("accountType") or "02"),
            "dynamicCheck": "false",
            "userName": f"{{RSA}}{enc_user}",
            "epd": f"{{RSA}}{enc_pass}",
            "version": "v2.0",
            "returnUrl": quote(str(data_conf["returnUrl"]), safe=""),
            "isConfigurable": "true",
            "isOauth2": str(data_conf.get("isOauth2", True)).lower(),
            "state": str(data_conf.get("state") or ""),
            "paramId": str(data_conf["paramId"]),
            "lt": lt,
            "REQID": str(data_conf["reqId"]),
            "callbackMsg": "callbackMsg",
        }
        return self._submit_login(login_page_url, params)

    def _do_sign(self):
        params = {
            "rand": str(int(time.time() * 1000)),
            "clientType": "TELEANDROID",
            "version": "8.6.3",
            "model": "SM-G930K",
        }
        headers = {
            "User-Agent": self.SIGN_UA,
            "Referer": "https://m.cloud.189.cn/zhuanti/2016/sign/index.jsp?albumBackupOpened=1",
            "Accept": "application/json, text/plain, */*",
        }
        resp, err = self._request("GET", self.USER_SIGN_URL, params=params, headers=headers)
        if err or resp is None:
            return f"签到请求失败 ({err})"
        try:
            data = resp.json()
        except ValueError:
            return f"签到接口返回非 JSON (HTTP {resp.status_code})"

        if "netdiskBonus" not in data and "isSign" not in data:
            msg = str(data.get("errorMsg") or data.get("msg") or data.get("errorCode") or "未知响应").strip()
            return f"签到失败 ({msg})"

        bonus = data.get("netdiskBonus", 0)
        is_sign = str(data.get("isSign", "true")).lower() == "true"
        if not is_sign:
            return f"签到成功 (+{bonus} MB 空间)"
        return f"今日已签到 (本次记录 {bonus} MB 空间)"

    def run(self):
        if not self.username or not self.password:
            return "签到结果: 缺少天翼云盘账号或密码"

        rows = [("账号", self.name or mask_account(self.username))]
        login_err = self._login()
        if login_err:
            rows.append(("签到结果", login_err))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        rows.append(("签到结果", self._do_sign()))
        return "\n".join(f"{k}: {v}" for k, v in rows)


def load_accounts():
    default_proxy = (os.getenv("CLOUD189_PROXY") or "").strip()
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
            return [{"username": users[0], "password": raw_pwd.strip("\r\n"), "proxy": default_proxy, "name": ""}]
        pwds = [p.strip("\r\n") for p in raw_pwd.splitlines() if p.strip("\r\n")]
        if len(pwds) != len(users):
            pwds = [p for p in raw_pwd.split("&") if p]
        if len(users) == len(pwds):
            return [{"username": u, "password": p, "proxy": default_proxy, "name": ""} for u, p in zip(users, pwds)]
    return []


def main():
    title = (os.getenv("CLOUD189_NOTIFY_TITLE") or "天翼云盘每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("CLOUD189_RETRY") or str(Cloud189CheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = Cloud189CheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 CLOUD189_ACCOUNT 或 CLOUD189_USERNAME/CLOUD189_PASSWORD (TY_USERNAME/TY_PASSWORD) 环境变量。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = Cloud189CheckIn(
            username=acc["username"],
            password=acc["password"],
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
