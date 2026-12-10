#!/usr/bin/env python3
"""
new Env('吾爱破解每日签到');
cron: 0 5 0 * * *

独立版吾爱破解 (52pojie.cn) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. POJIE_COOKIE (必填, 同时兼容 WUAI_COOKIE / POJIE_COOKIES)
   - 单账号: 登录 https://www.52pojie.cn/ 后从浏览器 Network 请求头复制完整 cookie 字符串
     (需包含 htVC_2132_auth 或 htVD_2132_auth, 建议保留浏览器过校验后的 wzws_cid)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 POJIE_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "htVC_2132_auth=...; wzws_cid=...", "ua": "Mozilla/5.0 ...", "proxy": "http://127.0.0.1:7890"}]
2. POJIE_UA (可选)
   - 建议填写与抓取 Cookie 的浏览器一致的 User-Agent, 便于服务端校验 wzws_cid
3. POJIE_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 (建议与抓包网络同为国内家庭宽带)
4. POJIE_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. POJIE_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「吾爱破解每日签到」
"""

import importlib
import importlib.util
import json
import os
import re
import sys
import time
from urllib.parse import quote, urljoin, urlparse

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


def send_notification(title, content):
    send_fn, source = load_ql_notify()
    if send_fn is not None:
        try:
            send_fn(title, content)
            print(f"通知推送: 已通过 {source} 发送")
            return
        except Exception as exc:
            print(f"通知推送失败 ({source}): {exc}")

    tg_token = (os.getenv("TG_BOT_TOKEN") or "").strip()
    tg_user_id = (os.getenv("TG_USER_ID") or "").strip()
    if tg_token and tg_user_id:
        api_host = (os.getenv("TG_API_HOST") or "https://api.telegram.org").strip().rstrip("/")
        if not api_host.startswith(("http://", "https://")):
            api_host = f"https://{api_host}"
        tg_proxy = (os.getenv("TG_PROXY") or "").strip()
        proxies = {"http": tg_proxy, "https": tg_proxy} if tg_proxy else None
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
            print(f"Telegram 推送失败: {type(exc).__name__}")
            return

    print("通知推送: 未找到青龙 notify.py 且未配置 TG_BOT_TOKEN/TG_USER_ID，跳过推送")


class PojieCheckIn:
    BASE_URL = "https://www.52pojie.cn"
    HOME_URL = f"{BASE_URL}/"
    DEFAULT_APPLY_URL = f"{BASE_URL}/home.php?mod=task&do=apply&id=2&referer=%2F"
    CREDIT_URL = f"{BASE_URL}/home.php?mod=spacecp&ac=credit&showcredit=1"

    DEFAULT_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    WAF_STATUS_CODES = (403, 521)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    WAF_HTML_MARKERS = (
        "Please enable JavaScript and refresh the page",
        "wzwsquestion",
        "waf_zw_verify",
        "wzws_sid",
        "reason:UrlACL",
        "_cf_chl_opt",
    )
    SUCCESS_MARKERS = ("任务已完成", "签到成功", "打卡成功", "恭喜您")
    SIGNED_MARKERS = (
        "今日已签到",
        "今日已签",
        "签到完毕",
        "签到完成",
        "已完成签到",
        "您已完成过此任务",
        "您已经完成此任务",
        "下期再来",
        "明天再来",
        "无需重复签到",
        "不是进行中的任务",
    )
    PAUSED_MARKERS = ("暂停签到", "签到暂停", "暂停每日签到", "签到功能维护")
    LOGIN_MARKERS = ("您需要先登录才能继续本操作", "请先登录", "请登录后")

    def __init__(self, cookie, ua="", proxy="", max_retries=DEFAULT_RETRIES):
        self.cookie = self.sanitize_cookie(cookie)
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.ua,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Referer": self.HOME_URL,
            }
        )
        for chunk in self.cookie.split(";"):
            item = chunk.strip()
            if "=" in item:
                ck_k, ck_v = item.split("=", 1)
                self.session.cookies.set(ck_k.strip(), ck_v.strip(), domain=".52pojie.cn")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def _is_trusted_url(url):
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and (host == "52pojie.cn" or host.endswith(".52pojie.cn"))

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
    def _strip_tags(html):
        text = re.sub(r"<script[\s\S]*?</script>", " ", str(html or ""), flags=re.IGNORECASE)
        text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = text.replace("&nbsp;", " ")
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _decode_response(response):
        raw = response.content
        content_type = response.headers.get("Content-Type", "")
        ct_match = re.search(r"charset=([^\s;]+)", content_type, re.IGNORECASE)
        candidates = []
        if ct_match:
            candidates.append(ct_match.group(1).strip("\"'").lower())
        meta_match = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', raw[:1024], re.IGNORECASE)
        if meta_match:
            candidates.append(meta_match.group(1).decode("ascii", errors="ignore").lower())
        candidates.extend(("gb18030", "gbk", "utf-8"))

        seen = set()
        for enc in candidates:
            if not enc or enc in seen:
                continue
            seen.add(enc)
            try:
                return raw.decode(enc)
            except (LookupError, UnicodeDecodeError):
                continue
        return raw.decode("gb18030", errors="replace")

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

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("POJIE_INSECURE_TLS"))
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

    @classmethod
    def _check_blocked(cls, response, html=""):
        if response.status_code in cls.WAF_STATUS_CODES:
            return (
                f"触发吾爱破解 WAF 拦截 (HTTP {response.status_code})，"
                "请确认使用国内家庭宽带网络/代理，并在浏览器通过安全验证后更新完整 Cookie"
            )
        if response.status_code >= 400:
            return f"页面请求失败 (HTTP {response.status_code})"
        if any(marker in html for marker in cls.WAF_HTML_MARKERS):
            return (
                "触发吾爱破解网宿 WZWS JS 安全验证，纯 HTTP 请求被拦截。"
                "请确保 POJIE_COOKIE 包含浏览器校验后的 wzws_cid 且 POJIE_UA 与浏览器一致，"
                "或在国内家庭宽带环境重新抓包更新 Cookie"
            )
        return None

    @staticmethod
    def _is_logged_out(html):
        if re.search(r"discuz_uid\s*=\s*['\"]0['\"]", html):
            return True
        if "action=logout" in html or "退出" in html:
            return False
        if re.search(r'name=["\']loginform["\']|action=["\'][^"\']*logging\.php', html, re.IGNORECASE):
            return True
        return any(marker in html for marker in PojieCheckIn.LOGIN_MARKERS)

    @classmethod
    def _extract_username(cls, html):
        patterns = (
            r"""<a[^>]*class=["'][^"']*\bvwmy\b[^"']*["'][^>]*>(.*?)</a>""",
            r"""<strong\s+class=["']vwmy["'][^>]*><a[^>]*>(.*?)</a></strong>""",
            r"""<a[^>]*href=["'][^"']*space-uid-\d+\.html["'][^>]*>(.*?)</a>""",
        )
        for pattern in patterns:
            matched = re.search(pattern, html, re.IGNORECASE | re.DOTALL)
            if matched:
                name = cls._strip_tags(matched.group(1))
                if name:
                    return name
        return ""

    @staticmethod
    def _extract_formhash(html):
        for pattern in (
            r"""formhash=([0-9a-fA-F]{6,12})""",
            r"""name=["']formhash["'][^>]*\bvalue=["']([0-9a-fA-F]{6,12})["']""",
        ):
            matched = re.search(pattern, html, re.IGNORECASE)
            if matched:
                return matched.group(1)
        return ""

    @classmethod
    def _button_state(cls, html):
        if re.search(r"wbs\.png", html, re.IGNORECASE):
            return "signed"
        if re.search(r"qds\.png", html, re.IGNORECASE):
            return "unsigned"
        btn = re.search(
            r"""<a[^>]*href=["']([^"']*mod=task[^"']*do=apply[^"']*)["'][^>]*>([\s\S]{0,200}?)</a>""",
            html,
            re.IGNORECASE,
        )
        if btn:
            btn_text = cls._strip_tags(btn.group(2))
            if any(marker in btn_text for marker in ("签到完毕", "签到完成", "今日已签到")):
                return "signed"
            return "unsigned"
        if "签到完毕" in html:
            return "signed"
        return "unknown"

    @classmethod
    def _extract_sign_link(cls, html):
        matched = re.search(
            r"""href=["']([^"']*home\.php\?[^"']*mod=task[^"']*do=apply[^"']*id=(\d+)[^"']*)["']""",
            html,
            re.IGNORECASE,
        )
        if matched:
            href = matched.group(1).replace("&amp;", "&")
            candidate = urljoin(f"{cls.BASE_URL}/", href)
            if cls._is_trusted_url(candidate):
                return candidate, matched.group(2)
        return cls.DEFAULT_APPLY_URL, "2"

    @classmethod
    def _extract_discuz_message(cls, html):
        for pattern in (
            r"""<div[^>]*id=["']messagetext["'][^>]*>([\s\S]*?)</div>""",
            r"""showmessage\(\s*['"]([^'"]+)['"]""",
        ):
            matched = re.search(pattern, html, re.IGNORECASE)
            if matched:
                msg = cls._strip_tags(matched.group(1))
                if msg:
                    return msg
        return ""

    @classmethod
    def _classify_result(cls, html):
        msg = cls._extract_discuz_message(html)
        search_target = msg or cls._strip_tags(html)

        if any(marker in search_target for marker in cls.LOGIN_MARKERS):
            return "auth", "Cookie 已失效，请重新获取"
        if any(marker in search_target for marker in cls.SUCCESS_MARKERS):
            return "success", msg or "签到成功"
        if any(marker in search_target for marker in cls.SIGNED_MARKERS) or cls._button_state(html) == "signed":
            return "signed", msg or "今日已签到"
        if any(marker in search_target for marker in cls.PAUSED_MARKERS):
            return "paused", msg or "论坛官方暂停签到"
        if cls._is_logged_out(html):
            return "auth", "Cookie 已失效，请重新获取"
        return "unknown", msg

    def _get_following_redirects(self, url, max_hops=5):
        current_url = url
        for _ in range(max_hops):
            if not self._is_trusted_url(current_url):
                return None, "", "拒绝跨站重定向 (目标域名非 52pojie.cn)"
            resp = self._request("GET", current_url, allow_redirects=False)
            html = self._decode_response(resp)
            blocked = self._check_blocked(resp, html)
            if blocked:
                return resp, html, blocked
            if 300 <= resp.status_code < 400:
                location = resp.headers.get("Location") or ""
                if not location:
                    return resp, html, f"签到重定向缺少 Location (HTTP {resp.status_code})"
                current_url = urljoin(current_url, location)
                continue
            return resp, html, None
        return None, "", "签到重定向次数过多"

    @classmethod
    def _extract_credits(cls, html):
        plain = cls._strip_tags(html)
        fields = (
            ("吾爱币", r"吾爱币\s*[：:]\s*(\d+\s*CB|\d+)"),
            ("威望", r"威望\s*[：:]\s*(\d+)"),
            ("贡献值", r"贡献值\s*[：:]\s*(\d+)"),
            ("热心值", r"热心值\s*[：:]\s*(\d+)"),
            ("积分", r"积分\s*[：:]\s*(\d+)"),
        )
        result = []
        for label, pattern in fields:
            matched = re.search(pattern, plain)
            if matched:
                result.append((label, matched.group(1).strip()))
        return result

    def fetch_credit_info(self):
        try:
            resp = self._request("GET", self.CREDIT_URL)
        except Exception as exc:
            return "", [], self._format_error(exc, self.max_retries)
        html = self._decode_response(resp)
        blocked = self._check_blocked(resp, html)
        if blocked:
            return "", [], blocked
        if self._is_logged_out(html):
            return "", [], "Cookie 已失效"
        return self._extract_username(html), self._extract_credits(html), ""

    def _verify_home_signed(self):
        try:
            verify_resp = self._request("GET", self.HOME_URL)
            verify_html = self._decode_response(verify_resp)
            return not self._check_blocked(verify_resp, verify_html) and self._button_state(verify_html) == "signed"
        except Exception:
            return False

    def _run_sign_request(self, sign_url, task_id):
        try:
            _, apply_html, blocked = self._get_following_redirects(sign_url)
        except Exception as exc:
            return "error", self._format_error(exc, self.max_retries)
        if blocked:
            return "blocked", blocked

        status, msg = self._classify_result(apply_html)
        if status in ("success", "signed", "auth", "paused"):
            return status, msg

        draw_url = f"{self.BASE_URL}/home.php?mod=task&do=draw&id={task_id}"
        try:
            _, draw_html, draw_blocked = self._get_following_redirects(draw_url)
        except Exception:
            draw_html, draw_blocked = "", None
        if draw_blocked:
            return "blocked", draw_blocked

        result = None
        if draw_html:
            draw_status, draw_msg = self._classify_result(draw_html)
            if draw_status in ("success", "signed", "auth", "paused"):
                result = (draw_status, draw_msg)
        if result is None and self._verify_home_signed():
            result = ("signed", "签到成功 (首页已变更为签到完毕)")
        if result is None:
            snippet = (msg or self._strip_tags(apply_html))[:120]
            result = ("unknown", f"未识别到签到结果: {snippet}" if snippet else "未识别到签到结果")
        return result

    def _fetch_home_context(self):
        try:
            home_resp = self._request("GET", self.HOME_URL)
        except Exception as exc:
            return None, f"访问首页异常 - {self._format_error(exc, self.max_retries)}"
        home_html = self._decode_response(home_resp)
        home_blocked = self._check_blocked(home_resp, home_html)
        if home_blocked:
            return None, home_blocked
        if self._is_logged_out(home_html):
            return None, "Cookie 已失效或未登录，请重新获取"

        username = self._extract_username(home_html)
        already_signed = self._button_state(home_html) == "signed"
        sign_url, task_id = self._extract_sign_link(home_html)
        formhash = self._extract_formhash(home_html)
        if formhash and "formhash=" not in sign_url:
            sep = "&" if "?" in sign_url else "?"
            sign_url = f"{sign_url}{sep}formhash={formhash}"
        return {
            "username": username,
            "already_signed": already_signed,
            "sign_url": sign_url,
            "task_id": task_id,
        }, ""

    def run(self):
        if not self.cookie:
            return "签到失败: POJIE_COOKIE 为空或格式无效"
        if "_auth=" not in self.cookie:
            return "签到失败: Cookie 缺少关键授权字段 (*_auth=)，请登录论坛后重新复制完整 Cookie"

        ctx, home_err = self._fetch_home_context()
        if home_err:
            return f"签到失败: {home_err}"

        username = ctx["username"]
        if ctx["already_signed"]:
            sign_result = "今日已签到"
        else:
            status, detail = self._run_sign_request(ctx["sign_url"], ctx["task_id"])
            if status == "auth":
                return f"签到失败: {detail}"
            sign_result = detail

        time.sleep(1)
        credit_user, credits, credit_err = self.fetch_credit_info()
        username = username or credit_user

        rows = []
        if username:
            rows.append(("账号昵称", username))
        rows.append(("签到结果", sign_result))
        for label, value in credits:
            rows.append((label, value))
        if not credits and credit_err:
            rows.append(("积分查询", credit_err))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("POJIE_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return PojieCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("POJIE_COOKIE")
        or os.getenv("pojie_cookie")
        or os.getenv("WUAI_COOKIE")
        or os.getenv("wuai_cookie")
        or os.getenv("POJIE_COOKIES")
        or ""
    ).strip()
    default_proxy = (os.getenv("POJIE_PROXY") or os.getenv("pojie_proxy") or "").strip()
    default_ua = (os.getenv("POJIE_UA") or os.getenv("pojie_ua") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("POJIE") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie", "")).strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
                else:
                    cookie = str(item).strip()
                    proxy = default_proxy
                    ua = default_ua
                if cookie:
                    accounts.append({"cookie": cookie, "proxy": proxy, "ua": ua})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append({"cookie": cookie, "proxy": default_proxy, "ua": default_ua})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 POJIE_COOKIE (或 WUAI_COOKIE)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = PojieCheckIn(
                cookie=acc["cookie"],
                ua=acc["ua"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {PojieCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("POJIE_NOTIFY_TITLE", "吾爱破解每日签到").strip() or "吾爱破解每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
