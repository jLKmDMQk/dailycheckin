#!/usr/bin/env python3
"""
new Env('恩山无线论坛每日登录');
cron: 0 5 0 * * *

独立版恩山无线论坛 (right.com.cn) 每日登录领积分脚本 (适用于青龙面板 / 本地定时任务)

说明:
- 恩山已下线旧版 erling_qd 签到插件, 改为 Discuz 原生「每天登录」积分奖励机制 (daylogin)。
- 脚本启动时会剔除旧的 *_sid 会话 Cookie (保留 *_auth / *_saltkey 登录态), 以全新会话访问论坛首页触发每日登录奖励,
  并通过 creditnotice 响应头与「积分记录 -> 系统奖励」(creditrulelog) 核验今日是否成功入账, 最后查询恩山币与总积分。

环境变量说明:
1. ENSHAN_COOKIE (必填)
   - 单账号: 登录 https://www.right.com.cn/forum/ 后从浏览器 Network 请求头复制完整 cookie 字符串 (需含 *_auth 与 *_saltkey)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 ENSHAN_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "TWcq_2132_auth=...; ...", "proxy": "http://127.0.0.1:7890"}]
2. ENSHAN_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. ENSHAN_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
4. ENSHAN_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「恩山无线论坛每日登录」
"""

from datetime import datetime, timedelta, timezone
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote, unquote_to_bytes, urlparse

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


class EnShanCheckIn:
    BASE_URL = "https://www.right.com.cn/forum"
    FORUM_URL = f"{BASE_URL}/forum.php"
    CREDIT_URL = f"{BASE_URL}/home.php?mod=spacecp&ac=credit&showcredit=1"
    RULE_LOG_URL = f"{BASE_URL}/home.php?mod=spacecp&ac=credit&op=log&suboperation=creditrulelog"

    # 剔除旧 sid 与旧积分提示 Cookie, 确保 Discuz 以全新会话 ($session->isnew=true) 触发 daylogin 奖励
    STRIP_COOKIE_SUFFIXES = ("_sid", "_creditnotice", "_creditrule", "_creditbase")
    STRIP_COOKIE_NAMES = frozenset({"sid", "creditnotice", "creditrule", "creditbase"})

    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    WAF_STATUS_CODES = (403, 521)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, proxy="", max_retries=DEFAULT_RETRIES):
        self.cookie = self.sanitize_cookie(cookie)
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Referer": f"{self.BASE_URL}/",
            }
        )
        for chunk in self.cookie.split(";"):
            item = chunk.strip()
            if "=" not in item:
                continue
            ck_k, ck_v = item.split("=", 1)
            key = ck_k.strip()
            key_lower = key.lower()
            if key_lower in self.STRIP_COOKIE_NAMES or key_lower.endswith(self.STRIP_COOKIE_SUFFIXES):
                continue
            self.session.cookies.set(key, ck_v.strip(), domain="www.right.com.cn", path="/")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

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
        cleaned = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1>", " ", str(html or ""), flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", cleaned)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _decode_percent_text(raw_val):
        raw_bytes = unquote_to_bytes(str(raw_val or "").replace("+", " "))
        for enc in ("utf-8", "gb18030", "gbk"):
            try:
                return raw_bytes.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace")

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
        candidates.extend(("utf-8", "gb18030", "gbk"))

        seen = set()
        for enc in candidates:
            if not enc or enc in seen:
                continue
            seen.add(enc)
            try:
                return raw.decode(enc)
            except (LookupError, UnicodeDecodeError):
                continue
        return raw.decode("utf-8", errors="replace")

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
        kwargs.setdefault("verify", resolve_tls_verify("ENSHAN_INSECURE_TLS"))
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
            return f"触发网站防火墙或访问限制 (HTTP {response.status_code})，请检查当前网络/代理环境"
        if response.status_code >= 400:
            return f"页面请求失败 (HTTP {response.status_code})"
        if html and (
            "window._waf_is_mobile" in html
            or (len(html) < 2000 and ("window.onload=setTimeout" in html or "_cf_chl_opt" in html))
        ):
            return "触发网站安全验证，请检查当前网络/代理环境"
        return None

    @staticmethod
    def _is_logged_out(html):
        if re.search(r"discuz_uid\s*=\s*['\"]0['\"]", html):
            return True
        if "action=logout" in html or "退出" in html or "注销" in html:
            return False
        return any(marker in html for marker in ("请先登录", "您需要先登录才能继续本操作", "mod=logging&action=login"))

    @classmethod
    def _extract_username(cls, html):
        patterns = (
            r"""<a[^>]*class=["'][^"']*\bvwmy\b[^"']*["'][^>]*>(.*?)</a>""",
            r"""<strong[^>]*class=["'][^"']*\bvwmy\b[^"']*["'][^>]*>\s*<a[^>]*>(.*?)</a>\s*</strong>""",
            r"""<a[^>]*href=["'][^"']*space-uid-\d+[^"']*["'][^>]*>(.*?)</a>""",
        )
        for pattern in patterns:
            matched = re.search(pattern, html, re.IGNORECASE | re.DOTALL)
            if matched:
                name = cls._strip_tags(matched.group(1))
                if name:
                    return name
        return ""

    @classmethod
    def _extract_credit_info(cls, html):
        plain = cls._strip_tags(html)
        coin_match = re.search(r"恩山币\s*[：:]\s*</em>\s*(\d+)", html) or re.search(r"恩山币\s*[：:]\s*(\d+)", plain)
        point_match = re.search(r"<em>\s*积分\s*[：:]\s*</em>\s*(\d+)", html) or re.search(
            r"积分\s*[：:]\s*(\d+)", plain
        )
        coin = coin_match.group(1) if coin_match else ""
        point = point_match.group(1) if point_match else ""
        return coin, point

    @classmethod
    def _parse_credit_notice(cls, cookies_iter):
        """解析 Discuz 响应下发的 *_creditnotice / *_creditrule Cookie."""
        rule_text = ""
        deltas = []
        for cookie in cookies_iter:
            name = str(getattr(cookie, "name", "") or "").lower()
            val = str(getattr(cookie, "value", "") or "").strip()
            if not val:
                continue
            if name == "creditrule" or name.endswith("_creditrule"):
                rule_text = cls._decode_percent_text(val).strip()
            elif name == "creditnotice" or name.endswith("_creditnotice"):
                parts = val.split("D")
                if len(parts) >= 9:
                    for raw_num in parts[1:9]:
                        try:
                            num = int(raw_num)
                        except ValueError:
                            continue
                        if num != 0:
                            deltas.append(num)
        triggered = ("每天登录" in rule_text) or bool(deltas)
        return triggered, rule_text, deltas

    @classmethod
    def _parse_daylogin_rule_log(cls, html):
        """解析「积分记录 -> 系统奖励」(creditrulelog) 中的「每天登录」行."""
        for row_html in re.findall(r"<tr\b[^>]*>([\s\S]*?)</tr>", str(html or ""), re.IGNORECASE):
            cells = [cls._strip_tags(td) for td in re.findall(r"<td\b[^>]*>([\s\S]*?)</td>", row_html, re.IGNORECASE)]
            if len(cells) < 4:
                continue
            if "每天登录" not in cells[0]:
                continue
            total = cells[1] if cells[1].isdigit() else ""
            cycle_num = cells[2] if cells[2].isdigit() else ""
            last_time = ""
            for cell in reversed(cells):
                m = re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}", cell)
                if m:
                    last_time = m.group(0)
                    break
            return {
                "action": cells[0],
                "total": total,
                "cyclenum": cycle_num,
                "last_time": last_time,
            }
        return None

    @staticmethod
    def _today_beijing_str():
        return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

    def _fetch_page_and_credits(self, url):
        try:
            resp = self._request("GET", url)
        except Exception as exc:
            return None, self._format_error(exc, self.max_retries), False

        html = self._decode_response(resp)
        blocked = self._check_blocked(resp, html)
        if blocked:
            return None, blocked, False
        if self._is_logged_out(html):
            return None, "Cookie 已失效或未登录，请重新获取", True

        username = self._extract_username(html)
        coin, point = self._extract_credit_info(html)
        triggered, rule_text, deltas = self._parse_credit_notice(resp.cookies)
        if not triggered:
            triggered, rule_text, deltas = self._parse_credit_notice(self.session.cookies)
        return (
            {
                "username": username,
                "coin": coin,
                "point": point,
                "triggered": triggered,
                "rule_text": rule_text,
                "deltas": deltas,
                "html": html,
            },
            None,
            False,
        )

    def fetch_daylogin_log(self):
        try:
            resp = self._request("GET", self.RULE_LOG_URL)
        except Exception as exc:
            return None, "", False, "", [], self._format_error(exc, self.max_retries)

        html = self._decode_response(resp)
        blocked = self._check_blocked(resp, html)
        if blocked:
            return None, "", False, "", [], blocked
        if self._is_logged_out(html):
            return None, "", False, "", [], "Cookie 已失效"

        username = self._extract_username(html)
        triggered, rule_text, deltas = self._parse_credit_notice(resp.cookies)
        record = self._parse_daylogin_rule_log(html)
        return record, username, triggered, rule_text, deltas, None

    def run(self):
        if not self.cookie:
            return "登录领积分失败: Cookie 为空或格式无效"

        # 优先单次请求积分页: 一次 GET 即可同时触发 Discuz 新会话 daylogin 奖励并读取恩山币/积分, 减少请求次数避免触发 ESA 风控
        primary, err, is_auth_err = self._fetch_page_and_credits(self.CREDIT_URL)
        if is_auth_err:
            return f"登录领积分失败: {err}"

        if primary is None:
            time.sleep(3)
            primary, fallback_err, is_auth_err = self._fetch_page_and_credits(self.FORUM_URL)
            if is_auth_err or primary is None:
                return f"登录领积分失败: {fallback_err or err}"

        username = primary["username"]
        coin = primary["coin"]
        point = primary["point"]
        triggered = primary["triggered"]
        rule_text = primary["rule_text"]
        deltas = primary["deltas"]

        # 仅当首请求未下发 creditnotice (例如今日此前已登录过) 时, 间隔 3s 补查一次系统奖励明细以确认今日状态
        log_record = None
        if not triggered:
            time.sleep(3)
            log_record, log_user, log_triggered, log_rule, log_deltas, _log_err = self.fetch_daylogin_log()
            username = username or log_user
            if log_triggered:
                triggered, rule_text, deltas = log_triggered, log_rule, log_deltas

        today_str = self._today_beijing_str()
        last_time = (log_record or {}).get("last_time") or ""
        total_times = (log_record or {}).get("total") or ""

        if triggered:
            delta_sum = sum(d for d in deltas if d > 0)
            bonus = f"+{delta_sum}" if delta_sum > 0 else "已入账"
            label = rule_text or "每天登录"
            login_msg = f"领取成功 ({label} {bonus})"
        elif last_time.startswith(today_str):
            login_msg = f"今日已领取 ({last_time})"
        elif last_time:
            login_msg = f"已访问触发，未检测到今日新增奖励 (上次奖励: {last_time})"
        else:
            login_msg = "今日已触发或已领取 (未检测到新增 creditnotice)"

        rows = []
        if username:
            rows.append(("账号昵称", username))
        rows.append(("每日登录", login_msg))
        if total_times:
            rows.append(("累计登录奖励", f"{total_times} 次"))
        if coin:
            rows.append(("恩山币", coin))
        if point:
            rows.append(("积分", point))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("ENSHAN_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return EnShanCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("ENSHAN_COOKIE") or os.getenv("enshan_cookie") or os.getenv("ENSHAN_COOKIES") or "").strip()
    default_proxy = (os.getenv("ENSHAN_PROXY") or os.getenv("enshan_proxy") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("ENSHAN") or data.get("accounts") or [data]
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
        print("未检测到环境变量 ENSHAN_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = EnShanCheckIn(cookie=acc["cookie"], proxy=acc["proxy"], max_retries=max_retries).run()
        except Exception as exc:
            res = f"登录领积分异常: {EnShanCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("ENSHAN_NOTIFY_TITLE", "恩山无线论坛每日登录").strip() or "恩山无线论坛每日登录"
    send_notification(title, content)


if __name__ == "__main__":
    main()
