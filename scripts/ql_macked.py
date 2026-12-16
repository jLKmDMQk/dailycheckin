#!/usr/bin/env python3
"""
new Env('MacKed 每日签到');
cron: 0 5 0 * * *

独立版 MacKed (macked.app, WordPress Zibll 主题) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. MACKED_COOKIE (必填, 同时兼容 MACKED_COOKIES)
   - 单账号: 从浏览器 Network 请求头复制完整 Cookie 字符串 (必须包含 wordpress_logged_in_*)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙 (同时附带匹配 UA)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 MACKED_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "wordpress_logged_in_xxx=...; ...", "ua": "Mozilla/5.0 ...", "proxy": "http://127.0.0.1:7890"}]
2. MACKED_UA (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先, 建议与抓包浏览器一致以便复用 cf_clearance)
3. MACKED_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
4. MACKED_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. MACKED_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「MacKed 每日签到」
"""

import html as html_lib
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote, unquote, urlparse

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



class MacKedCheckIn:
    BASE_URL = "https://macked.app"
    AJAX_URL = f"{BASE_URL}/wp-admin/admin-ajax.php"
    DEFAULT_UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
    )

    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    CHALLENGE_MARKERS = (
        "_cf_chl_opt",
        "cf-browser-verification",
        "cf-turnstile",
        "just a moment...",
        "attention required! | cloudflare",
        "verifying you are human",
    )
    AUTH_KEYWORDS = ("请先登录", "未登录", "登录后", "登录失效", "无权限", "not logged in")
    ALREADY_SIGNED_KEYWORDS = ("已签到", "已经签到", "请明天", "重复签到")

    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, *, ua="", proxy="", name="", max_retries=DEFAULT_RETRIES):
        self.cookie_dict = self.parse_cookie(cookie)
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.username = self._extract_wp_username(self.cookie_dict)

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.ua,
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Origin": self.BASE_URL,
                "Referer": f"{self.BASE_URL}/",
                "X-Requested-With": "XMLHttpRequest",
            }
        )
        for ck_k, ck_v in self.cookie_dict.items():
            self.session.cookies.set(ck_k, ck_v, domain=".macked.app")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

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
    def _extract_wp_username(cookie_dict):
        for key, value in cookie_dict.items():
            if key.lower().startswith("wordpress_logged_in_") and value:
                decoded = unquote(value)
                user = decoded.split("|", 1)[0].strip()
                if user:
                    return user
        return ""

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
    def _is_challenge_response(cls, response):
        text_lower = (response.text or "")[:3000].lower()
        if any(marker in text_lower for marker in cls.CHALLENGE_MARKERS):
            return True
        return response.status_code in (403, 521) and ("cloudflare" in text_lower or "cf-ray" in response.headers)

    @staticmethod
    def _strip_tags(raw_html):
        text = re.sub(r"<[^>]+>", " ", raw_html or "")
        text = html_lib.unescape(text)
        return re.sub(r"\s+", " ", text).strip()

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("MACKED_INSECURE_TLS"))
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

    def _fetch_checkin_details(self):
        resp, err = self._request(
            "GET",
            self.AJAX_URL,
            params={"action": "checkin_details_modal"},
            headers={"Accept": "text/html, */*; q=0.01"},
        )
        if err or resp is None or resp.status_code != 200 or self._is_challenge_response(resp):
            return {}
        plain = self._strip_tags(resp.text)
        if not plain or plain in ("0", "-1"):
            return {}

        info = {}
        cont_match = re.search(r"连续签到\s*(\d+)\s*天", plain)
        if cont_match:
            info["continuous_day"] = f"{cont_match.group(1)} 天"
        total_match = re.search(r"累计签到\s*(\d+)\s*天", plain)
        if total_match:
            info["total_days"] = f"{total_match.group(1)} 天"
        points_match = re.search(r"(?:当前|累计|总)积分\s*[:：]?\s*(\d+)", plain)
        if points_match:
            info["total_points"] = points_match.group(1)
        return info

    def _format_json_result(self, data, rows):
        error = bool(data.get("error"))
        api_msg = str(data.get("msg") or data.get("message") or "").strip()
        checkin_data = data.get("data") if isinstance(data.get("data"), dict) else {}

        if not error:
            rows.append(("签到结果", api_msg or "签到成功"))
            if data.get("continuous_day") not in (None, ""):
                rows.append(("连续签到", f"{data.get('continuous_day')} 天"))
            if checkin_data.get("integral") not in (None, ""):
                rows.append(("获得积分", f"+{checkin_data.get('integral')}"))
            if checkin_data.get("points") not in (None, ""):
                rows.append(("获得经验", f"+{checkin_data.get('points')}"))
            if checkin_data.get("time"):
                rows.append(("签到时间", str(checkin_data.get("time"))))
            return rows

        if any(kw in api_msg for kw in self.ALREADY_SIGNED_KEYWORDS):
            rows.append(("签到结果", f"今日已签到 ({api_msg})"))
            details = self._fetch_checkin_details()
            if details.get("continuous_day"):
                rows.append(("连续签到", details["continuous_day"]))
            if details.get("total_days"):
                rows.append(("累计签到", details["total_days"]))
            if details.get("total_points"):
                rows.append(("当前积分", details["total_points"]))
            return rows

        if any(kw in api_msg.lower() for kw in self.AUTH_KEYWORDS):
            rows.append(("签到结果", f"登录已失效，请重新获取 Cookie ({api_msg})"))
            return rows

        rows.append(("签到结果", f"签到失败 ({api_msg or '未知错误'})"))
        return rows

    def run(self):
        if not self.cookie_dict:
            return "签到失败: MACKED_COOKIE 为空或格式无效"

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))
        if self.username:
            rows.append(("账号用户", self.username))

        has_wp_auth = any(k.lower().startswith("wordpress_logged_in_") for k in self.cookie_dict)
        if not has_wp_auth:
            rows.append(("提示", "未检测到 wordpress_logged_in_* 登录 Cookie，可能无法通过鉴权"))

        resp, err = self._request(
            "POST",
            self.AJAX_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
            data="action=user_checkin",
        )
        if err or resp is None:
            rows.append(("签到结果", f"请求失败 ({err})"))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        if self._is_challenge_response(resp):
            rows.append(("签到结果", f"触发 Cloudflare 防护 (HTTP {resp.status_code})，请刷新 Cookie/UA 或更换代理"))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        raw_text = (resp.text or "").strip()
        if resp.status_code in (401, 403) or raw_text in ("0", "-1"):
            rows.append(("签到结果", f"登录已失效 (HTTP {resp.status_code})，请重新登录 MacKed 并刷新 MACKED_COOKIE"))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        try:
            data = resp.json()
        except ValueError:
            data = None

        if isinstance(data, dict):
            self._format_json_result(data, rows)
        else:
            snippet = raw_text[:160] + ("..." if len(raw_text) > 160 else "")
            rows.append(("签到结果", f"非 JSON 响应 (HTTP {resp.status_code}): {snippet or '空响应'}"))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def parse_max_retries():
    raw = (os.getenv("MACKED_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return MacKedCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("MACKED_COOKIE") or os.getenv("macked_cookie") or os.getenv("MACKED_COOKIES") or "").strip()
    default_ua = (os.getenv("MACKED_UA") or os.getenv("macked_ua") or "").strip()
    default_proxy = (os.getenv("MACKED_PROXY") or os.getenv("macked_proxy") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("MACKED") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie") or "").strip()
                    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
                    proxy = str(item.get("proxy") or "").strip() or default_proxy
                    name = str(item.get("name") or "").strip()
                else:
                    cookie = str(item).strip()
                    ua = default_ua
                    proxy = default_proxy
                    name = ""
                if cookie:
                    accounts.append({"cookie": cookie, "ua": ua, "proxy": proxy, "name": name})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append({"cookie": cookie, "ua": default_ua, "proxy": default_proxy, "name": ""})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 MACKED_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = MacKedCheckIn(
                cookie=acc["cookie"],
                ua=acc["ua"],
                proxy=acc["proxy"],
                name=acc["name"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {MacKedCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("MACKED_NOTIFY_TITLE", "MacKed 每日签到").strip() or "MacKed 每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
