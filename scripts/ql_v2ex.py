#!/usr/bin/env python3
"""
new Env('V2EX 每日签到');
cron: 0 5 8 * * *

独立版 V2EX 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. V2EX_COOKIE (必填)
   - 单账号: 直接填浏览器 Network 请求头中的完整 cookie 字符串
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或用 & 拼接
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "A2=...; PB3_SESSION=...", "proxy": "http://127.0.0.1:7890"}]
2. V2EX_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. V2EX_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
4. V2EX_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「V2EX 每日签到」
"""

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



class V2exCheckIn:
    BASE_URL = "https://www.v2ex.com"
    MISSION_DAILY_URL = f"{BASE_URL}/mission/daily"
    BALANCE_URL = f"{BASE_URL}/balance"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    CLAIMED_MARKERS = (
        "每日登录奖励已领取",
        "登录奖励已领取",
        "已成功领取每日登录奖励",
        "今日的登录奖励已领取",
        "今日登录奖励已领取",
        "daily login reward already redeemed",
        "daily login reward has been claimed",
    )
    RECLICK_MARKERS = ("请重新点击一次以领取每日登录奖励",)
    LOGIN_MARKERS = (
        "你要查看的页面需要先登录",
        "you need to sign in first",
    )
    TWO_FACTOR_MARKERS = (
        "两步验证",
        "two-step verification",
        "two-factor authentication",
    )
    CHALLENGE_MARKERS = (
        "_cf_chl_opt",
        "cf-browser-verification",
        "cf-turnstile",
        "just a moment...",
        "attention required! | cloudflare",
        "verifying you are human",
        "干净安装的浏览器",
        "clean browser",
    )

    REDEEM_URL_PATTERN = re.compile(r"/mission/daily/redeem\?once=[A-Za-z0-9_%.-]+")
    REDEEM_FORM_PATTERN = re.compile(
        r"""<form\b[^>]*\baction=["']?[^"'\s>]*\/mission\/daily\/redeem[^>]*>[\s\S]*?<\/form>""",
        re.IGNORECASE,
    )
    ONCE_INPUT_PATTERN = re.compile(r"""<input\b[^>]*\bname=["']?once["']?[^>]*>""", re.IGNORECASE)
    INPUT_VALUE_PATTERN = re.compile(r"""\bvalue=["']?([A-Za-z0-9_%.-]+)["']?""", re.IGNORECASE)
    BALANCE_BUTTON_PATTERN = re.compile(
        r"""<input\b[^>]*onclick=["'][^"']*location\.href\s*=\s*['"]/balance['"][^"']*["'][^>]*>""",
        re.IGNORECASE,
    )

    def __init__(self, cookie, proxy="", max_retries=DEFAULT_RETRIES):
        self.cookie_str = cookie
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        cookies = {}
        for raw_item in re.split(r"[;\r\n]+", raw):
            item = raw_item.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 4 and value.startswith('\\"') and value.endswith('\\"'):
                value = f'"{value[2:-2]}"'
            if key:
                cookies[key] = value
        return cookies

    @staticmethod
    def _strip_tags(html):
        text = re.sub(r"<[^>]+>", " ", html)
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def _is_challenge_page(cls, response):
        html_lower = response.text.lower()
        if any(marker in html_lower for marker in cls.CHALLENGE_MARKERS):
            return True
        return response.status_code == 403

    @classmethod
    def _is_login_page(cls, response):
        path = urlparse(response.url).path.rstrip("/")
        if path in ("/signin", "/signup"):
            return True
        text_lower = cls._strip_tags(response.text).lower()
        return any(marker in text_lower for marker in cls.LOGIN_MARKERS)

    @classmethod
    def _is_two_factor_page(cls, response):
        path = urlparse(response.url).path.rstrip("/")
        if path == "/2fa" or 'action="/2fa' in response.text or "action='/2fa" in response.text:
            return True
        if cls._extract_redeem_url(response.text) or cls._is_already_claimed(response.text):
            return False
        text_lower = cls._strip_tags(response.text).lower()
        return any(marker in text_lower for marker in cls.TWO_FACTOR_MARKERS)

    @classmethod
    def _is_already_claimed(cls, html):
        text_lower = cls._strip_tags(html).lower()
        if any(marker in text_lower for marker in cls.CLAIMED_MARKERS):
            return True
        return bool(cls.BALANCE_BUTTON_PATTERN.search(html))

    @classmethod
    def _extract_redeem_url(cls, html):
        matched = cls.REDEEM_URL_PATTERN.search(html)
        if matched:
            return matched.group(0).replace("&amp;", "&")
        form_match = cls.REDEEM_FORM_PATTERN.search(html)
        if form_match:
            for input_tag in cls.ONCE_INPUT_PATTERN.findall(form_match.group(0)):
                value_match = cls.INPUT_VALUE_PATTERN.search(input_tag)
                if value_match:
                    return f"/mission/daily/redeem?once={value_match.group(1)}"
        return None

    @classmethod
    def _extract_streak_days(cls, html):
        plain_text = cls._strip_tags(html)
        cn_match = re.search(r"已?连续(?:登录|签到)(?:领取)?\s*(\d[\d,]*)\s*天", plain_text)
        if cn_match:
            return f"已连续登录 {cn_match.group(1)} 天"

        for en_pattern in (
            r"(\d[\d,]*)\s*consecutive\s*days?",
            r"consecutive\s*(\d[\d,]*)\s*days?",
            r"logged\s+in\s+for\s+(\d[\d,]*)\s*days?",
        ):
            en_match = re.search(en_pattern, plain_text, re.IGNORECASE)
            if en_match:
                return f"已连续登录 {en_match.group(1)} 天"

        for cell_content in re.findall(
            r"""<div\b[^>]*class=["'][^"']*\bcell\b[^"']*["'][^>]*>(.*?)</div>""",
            html,
            re.DOTALL | re.IGNORECASE,
        ):
            cell_text = cls._strip_tags(cell_content)
            day_match = re.search(r"(.*?(\d[\d,]*)\s*天)", cell_text)
            if day_match and ("连续" in cell_text or "登录" in cell_text or "签到" in cell_text):
                return day_match.group(1).strip()

        return "获取连续签到天数失败"

    @classmethod
    def _extract_username(cls, *htmls):
        patterns = (
            r"""<a\s+href=["']/member/[^"']+["'][^>]*class=["'][^"']*\btop\b[^"']*["'][^>]*>(.*?)</a>""",
            r"""<a\s+class=["'][^"']*\btop\b[^"']*["'][^>]*href=["']/member/[^"']+["'][^>]*>(.*?)</a>""",
        )
        for html in htmls:
            for pattern in patterns:
                matched = re.search(pattern, html, re.IGNORECASE)
                if matched:
                    name = cls._strip_tags(matched.group(1))
                    if name:
                        return name
        return "用户名获取失败"

    @classmethod
    def _extract_balance_area(cls, *htmls):
        area_pattern = re.compile(
            r"""class=["'][^"']*\bbalance_area\b[^"']*["'][^>]*>(.*?)</(?:a|div)>""",
            re.DOTALL | re.IGNORECASE,
        )
        icon_pattern = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
        alt_pattern = re.compile(r"""\balt=["']?([GSB])["']?""", re.IGNORECASE)
        token_pattern = re.compile(r"(?P<num>\d+(?:\.\d+)?)|\[(?P<alt>[GSB])\]")
        currency_order = (("G", "金币"), ("S", "银币"), ("B", "铜币"))

        for html in htmls:
            area_match = area_pattern.search(html)
            if not area_match:
                continue
            fragment = area_match.group(1)
            marked = icon_pattern.sub(
                lambda m: (
                    f" [{alt_pattern.search(m.group(0)).group(1).upper()}] " if alt_pattern.search(m.group(0)) else " "
                ),
                fragment,
            )
            marked = re.sub(r"<[^>]+>", " ", marked)
            values = {}
            pending_num = ""
            pending_alt = ""
            for matched in token_pattern.finditer(marked):
                if matched.group("num"):
                    num = matched.group("num")
                    if pending_alt:
                        values.setdefault(pending_alt, num)
                        pending_alt = ""
                    else:
                        pending_num = num
                else:
                    alt = matched.group("alt")
                    if pending_num:
                        values.setdefault(alt, pending_num)
                        pending_num = ""
                    else:
                        pending_alt = alt
            parts = [f"{values[key]} {label}" for key, label in currency_order if key in values]
            if parts:
                return " ".join(parts)
        return None

    @classmethod
    def _extract_balance_info(cls, balance_html, *fallback_htmls):
        total_matches = re.findall(
            r"""<td\s+class=["']d["']\s+style=["']text-align:\s*right;?["']>\s*(\d+(?:\.\d+)?)\s*</td>""",
            balance_html,
            re.IGNORECASE,
        )
        if total_matches:
            total = total_matches[0]
        else:
            total = cls._extract_balance_area(balance_html, *fallback_htmls) or "获取失败"

        gray_spans = re.findall(
            r"""<td\s+class=["']d["']>\s*<span\s+class=["']gray["']>(.*?)</span>\s*</td>""",
            balance_html,
            re.DOTALL | re.IGNORECASE,
        )
        today = None
        for span in gray_spans:
            cleaned = cls._strip_tags(span)
            if "每日登录" in cleaned or "daily" in cleaned.lower():
                today = cleaned
                break
        if not today and gray_spans:
            today = cls._strip_tags(gray_spans[0])
        if not today:
            combined = " ".join(cls._strip_tags(h) for h in (balance_html, *fallback_htmls))
            reward_match = re.search(r"(?:已成功领取)?每日登录奖励\s*(\d+(?:\.\d+)?)\s*铜币", combined)
            if reward_match:
                today = f"每日登录奖励 {reward_match.group(1)} 铜币"
            else:
                today = "获取失败"

        username = cls._extract_username(balance_html, *fallback_htmls)
        return username, today, total

    @classmethod
    def _check_access_error(cls, response):
        if cls._is_login_page(response):
            return [{"name": "签到失败", "value": "cookie 可能过期"}]
        if cls._is_two_factor_page(response):
            return [{"name": "签到失败", "value": "需要两步验证，请重新登录并获取 cookie"}]
        if cls._is_challenge_page(response):
            return [
                {
                    "name": "签到失败",
                    "value": "触发 Cloudflare 或风控验证，请更换代理或稍后重试",
                }
            ]
        return None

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
    def _get(cls, session, url, max_retries=DEFAULT_RETRIES, **kwargs):
        kwargs.setdefault("verify", resolve_tls_verify("V2EX_INSECURE_TLS"))
        kwargs.setdefault("timeout", cls.TIMEOUT)
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(max_retries + 1):
            try:
                resp = session.get(url=url, **kwargs)
                if resp.status_code in cls.RETRY_STATUS_CODES and attempt < max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    session.close()
                    time.sleep(delay)
                    continue
                return resp
            except retryable as exc:
                last_exc = exc
                if attempt < max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{max_retries}] {urlparse(url).path} {cls._format_error(exc)}，{delay}s 后重试"
                    )
                    session.close()
                    time.sleep(delay)
                    continue
                raise
        raise last_exc

    @classmethod
    def _redeem(cls, session, redeem_url, max_retries=DEFAULT_RETRIES):
        headers = {"Referer": cls.MISSION_DAILY_URL}
        daily_html = ""
        final_url = ""
        for attempt in range(2):
            redeem_resp = cls._get(
                session,
                cls.BASE_URL + redeem_url,
                max_retries=max_retries,
                headers=headers,
            )
            access_error = cls._check_access_error(redeem_resp)
            if access_error:
                return None, access_error
            daily_html = redeem_resp.text
            final_url = redeem_resp.url
            if any(marker in daily_html for marker in cls.RECLICK_MARKERS) and attempt == 0:
                refresh_resp = cls._get(session, cls.MISSION_DAILY_URL, max_retries=max_retries)
                access_error = cls._check_access_error(refresh_resp)
                if access_error:
                    return None, access_error
                daily_html = refresh_resp.text
                final_url = refresh_resp.url
                next_url = cls._extract_redeem_url(daily_html)
                if next_url:
                    redeem_url = next_url
                    continue
            break

        if (
            urlparse(final_url).path.rstrip("/") != "/mission/daily"
            or cls._extract_redeem_url(daily_html) is not None
            or not cls._is_already_claimed(daily_html)
        ):
            verify_resp = cls._get(session, cls.MISSION_DAILY_URL, max_retries=max_retries)
            access_error = cls._check_access_error(verify_resp)
            if access_error:
                return None, access_error
            daily_html = verify_resp.text

        if cls._extract_redeem_url(daily_html) is not None or not cls._is_already_claimed(daily_html):
            return None, [{"name": "签到失败", "value": "签到请求未生效，请稍后重试"}]

        return daily_html, None

    @classmethod
    def sign(cls, session, max_retries=DEFAULT_RETRIES):
        response = cls._get(session, cls.MISSION_DAILY_URL, max_retries=max_retries)
        access_error = cls._check_access_error(response)
        if access_error:
            return access_error

        daily_html = response.text
        redeem_url = cls._extract_redeem_url(daily_html)
        already_claimed = cls._is_already_claimed(daily_html)

        if redeem_url is None and not already_claimed:
            return [{"name": "签到失败", "value": "cookie 可能过期或页面已变更"}]

        if redeem_url is not None:
            daily_html, redeem_error = cls._redeem(session, redeem_url, max_retries=max_retries)
            if redeem_error:
                return redeem_error

        balance_resp = cls._get(session, cls.BALANCE_URL, max_retries=max_retries)
        balance_html = balance_resp.text if not cls._check_access_error(balance_resp) else ""
        username, today, total = cls._extract_balance_info(balance_html, daily_html)

        streak = cls._extract_streak_days(daily_html)
        if streak == "获取连续签到天数失败":
            mission_resp = cls._get(session, cls.MISSION_DAILY_URL, max_retries=max_retries)
            if not cls._check_access_error(mission_resp):
                streak = cls._extract_streak_days(mission_resp.text)

        return [
            {"name": "帐号信息", "value": username},
            {"name": "今日签到", "value": today},
            {"name": "帐号余额", "value": total},
            {"name": "签到天数", "value": streak},
        ]

    def run(self):
        cookie = self.parse_cookie(self.cookie_str)
        if not cookie:
            return "签到失败: cookie 格式无效或为空"
        session = requests.Session()
        if self.proxy:
            session.proxies.update({"http": self.proxy, "https": self.proxy})
        for key, value in cookie.items():
            session.cookies.set(key, value, domain=".v2ex.com")
        session.headers.update(
            {
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.88 Safari/537.36 Edg/87.0.664.66",
                "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.9",
                "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
        )
        msg = self.sign(session=session, max_retries=self.max_retries)
        return "\n".join(f"{one['name']}: {one['value']}" for one in msg)


def parse_max_retries():
    raw = (os.getenv("V2EX_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return V2exCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("V2EX_COOKIE") or os.getenv("v2ex_cookie") or "").strip()
    default_proxy = (os.getenv("V2EX_PROXY") or os.getenv("v2ex_proxy") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("V2EX") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie", "")).strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                else:
                    cookie = str(item).strip()
                    proxy = default_proxy
                if cookie:
                    accounts.append({"cookie": cookie, "proxy": proxy})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append({"cookie": cookie, "proxy": default_proxy})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 V2EX_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = V2exCheckIn(cookie=acc["cookie"], proxy=acc["proxy"], max_retries=max_retries).run()
        except Exception as exc:
            res = f"签到异常: {V2exCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("V2EX_NOTIFY_TITLE", "V2EX 每日签到").strip() or "V2EX 每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
