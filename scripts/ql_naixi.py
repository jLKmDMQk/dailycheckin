#!/usr/bin/env python3
"""
new Env('奶昔论坛每日签到');
cron: 0 5 0 * * *

独立版奶昔论坛 (forum.naixi.net, Discuz! k_misign 插件) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. NAIXI_COOKIE (必填, 同时兼容 NAIXI_COOKIES)
   - 单账号: 登录 https://forum.naixi.net/ 后从浏览器 Network 请求头复制完整 Cookie (必须包含 *_auth)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙 (同时附带匹配 UA 与 cf_clearance)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 NAIXI_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "xxx_auth=...; cf_clearance=...", "ua": "Mozilla/5.0 ...", "proxy": "http://127.0.0.1:7890", "name": "主号"}]
2. NAIXI_UA / NAIXI_IMPERSONATE (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先, 建议与抓包浏览器一致以便复用 cf_clearance)
   - 可选 curl_cffi 浏览器指纹 (默认 chrome136; 未安装 curl_cffi 时自动回退到 requests)
3. NAIXI_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
4. NAIXI_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. NAIXI_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「奶昔论坛每日签到」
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
from urllib.parse import quote, urljoin, urlparse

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



class NaixiCheckIn:
    BASE_URL = "https://forum.naixi.net"
    TRUSTED_HOST = "forum.naixi.net"
    COOKIE_DOMAIN = ".naixi.net"
    SIGN_PAGE_URLS = (
        f"{BASE_URL}/k_misign-sign.html",
        f"{BASE_URL}/plugin.php?id=k_misign:sign",
    )
    CREDIT_URL = f"{BASE_URL}/home.php?mod=spacecp&ac=credit&showcredit=1"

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
        "just a moment",
        "attention required! | cloudflare",
        "verifying you are human",
        "enable javascript and cookies to continue",
    )
    NOT_SIGNED_KEYWORDS = (
        "您今天还没有签到",
        "今天还没有签到",
        "今日还没有签到",
        "还没有签到",
        "立即签到",
        "点击签到",
    )
    ALREADY_SIGNED_KEYWORDS = (
        "您今天已经签到",
        "今天已经签到",
        "今日已经签到",
        "今天已签",
        "今日已签",
        "今天已完成签到",
        "今日已完成签到",
        "您的签到排名",
        "签到完毕",
        "明天再来",
        "下次再来",
    )
    SIGN_SUCCESS_KEYWORDS = (
        "签到成功",
        "恭喜",
        "获得奖励",
        "今日已签",
        "今天已签",
        "您今天已经签到",
        "已经签到",
        "您的签到排名",
        "btnvisted",
    )

    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, *, ua="", impersonate="", proxy="", name="", max_retries=DEFAULT_RETRIES):
        self.cookie_dict = self.parse_cookie(cookie)
        self.ua = (ua or "").strip()
        self.impersonate = (impersonate or self.DEFAULT_IMPERSONATE).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.use_cffi = cffi_requests is not None
        self.session = self._build_session()

    def _build_session(self):
        if self.use_cffi:
            session = cffi_requests.Session(impersonate=self.impersonate)
        else:
            session = requests.Session()
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": f"{self.BASE_URL}/",
        }
        if self.ua or not self.use_cffi:
            headers["User-Agent"] = self.ua or self.DEFAULT_UA
        session.headers.update(headers)
        for ck_k, ck_v in self.cookie_dict.items():
            session.cookies.set(ck_k, ck_v, domain=self.COOKIE_DOMAIN)
        if self.proxy:
            session.proxies = {"http": self.proxy, "https": self.proxy}
        return session

    def _reset_session(self):
        try:
            self.session.close()
        except Exception:
            pass
        self.session = self._build_session()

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
        if isinstance(exc, requests.exceptions.ProxyError) or "proxy" in text.lower():
            return f"代理连接失败{suffix}"
        if isinstance(exc, requests.exceptions.SSLError) or "ssl" in text.lower() or "tls" in text.lower():
            return f"SSL/TLS 握手失败{suffix}"
        if isinstance(exc, requests.exceptions.Timeout) or "timed out" in text.lower() or "timeout" in text.lower():
            return f"请求超时{suffix}"
        if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
            return f"连接被远端关闭{suffix}"
        if isinstance(exc, requests.exceptions.ConnectionError) or "connect" in text.lower():
            return f"网络连接失败{suffix}"
        return f"{type(exc).__name__}{suffix}"

    @staticmethod
    def _decode_response(resp):
        raw = getattr(resp, "content", None)
        if not isinstance(raw, (bytes, bytearray)):
            return getattr(resp, "text", "") or ""
        ct = str((getattr(resp, "headers", None) or {}).get("Content-Type", "") or "").lower()
        if "gbk" in ct or "gb2312" in ct or "gb18030" in ct:
            return raw.decode("gb18030", errors="replace")
        head = raw[:1024].decode("ascii", errors="ignore").lower()
        if "charset=gbk" in head or "charset=gb2312" in head:
            return raw.decode("gb18030", errors="replace")
        return raw.decode("utf-8", errors="replace")

    @staticmethod
    def _strip_tags(raw_html):
        text = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", raw_html or "")
        text = re.sub(r"<script\b[^>]*>[\s\S]*?</script>", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"<style\b[^>]*>[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html_lib.unescape(text)
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def _is_challenge(cls, resp, html_text):
        lower = (html_text or "")[:4000].lower()
        if any(marker in lower for marker in cls.CHALLENGE_MARKERS):
            return True
        return getattr(resp, "status_code", 0) in (403, 521) and "cloudflare" in lower

    def _request_once(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("NAIXI_INSECURE_TLS"))
        kwargs.setdefault("allow_redirects", False)
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.request(method, url, **kwargs)
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = str(resp.headers.get("Retry-After", "") or "")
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
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    self._reset_session()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def _get_trusted(self, url, **kwargs):
        current = url
        for _ in range(4):
            resp, err = self._request_once("GET", current, **kwargs)
            if err or resp is None:
                return None, "", err
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = (resp.headers.get("Location") or "").strip()
                if not loc:
                    return resp, self._decode_response(resp), ""
                next_url = urljoin(current, loc)
                parsed = urlparse(next_url)
                if parsed.scheme != "https" or parsed.hostname != self.TRUSTED_HOST:
                    return None, "", f"拦截非预期跨站重定向 ({parsed.hostname or 'unknown'})"
                current = next_url
                continue
            return resp, self._decode_response(resp), ""
        return None, "", "重定向次数过多"

    @staticmethod
    def _is_logged_in(html_text):
        if not html_text:
            return False
        if re.search(r"action=logout", html_text, re.IGNORECASE):
            return True
        return bool(re.search(r"discuz_uid\s*=\s*['\"]?[1-9]\d*['\"]?", html_text))

    @staticmethod
    def _extract_formhash(html_text):
        patterns = (
            r"""name=["']formhash["'][^>]*value=["']([0-9a-zA-Z]+)["']""",
            r"""value=["']([0-9a-zA-Z]+)["'][^>]*name=["']formhash["']""",
            r"""formhash=([0-9a-zA-Z]{6,16})""",
        )
        for pat in patterns:
            m = re.search(pat, html_text or "", re.IGNORECASE)
            if m:
                return m.group(1)
        return ""

    @classmethod
    def _extract_sign_href(cls, html_text):
        m = re.search(
            r"""href=["']([^"']*plugin\.php\?[^"']*operation=qiandao[^"']*)["']""",
            html_text or "",
            re.IGNORECASE,
        )
        if not m:
            return ""
        href = html_lib.unescape(m.group(1).strip())
        full = urljoin(f"{cls.BASE_URL}/", href)
        parsed = urlparse(full)
        if parsed.scheme == "https" and parsed.hostname == cls.TRUSTED_HOST:
            return full
        return ""

    @classmethod
    def _is_already_signed(cls, plain_text, html_text):
        if any(kw in plain_text for kw in cls.NOT_SIGNED_KEYWORDS):
            return False
        if re.search(r"""class=["'][^"']*\bbtnvisted\b""", html_text or "", re.IGNORECASE):
            return True
        return any(kw in plain_text for kw in cls.ALREADY_SIGNED_KEYWORDS)

    @classmethod
    def _parse_sign_stats(cls, html_text, plain_text=""):
        stats = {}
        for field, elem_id in (
            ("reward", "lxreward"),
            ("streak_days", "lxdays"),
            ("total_days", "lxtdays"),
            ("rank", "qiandaobtnnum"),
        ):
            m = re.search(
                rf"""id=["']{elem_id}["'][^>]*value=["']([^"']+)["']|value=["']([^"']+)["'][^>]*id=["']{elem_id}["']""",
                html_text or "",
                re.IGNORECASE,
            )
            if m:
                val = (m.group(1) or m.group(2) or "").strip()
                if val and val != "0":
                    stats[field] = val

        if "reward" not in stats and plain_text:
            rm = re.search(r"(?:奖励|获得|得到)\s*(\d+\s*(?:经验|金币|积分|点数|奶昔|威望))", plain_text)
            if rm:
                stats["reward_text"] = rm.group(1)
        return stats

    @classmethod
    def _parse_account_info(cls, html_text):
        info = {}
        user_patterns = (
            r"""class=["'][^"']*\bvwmy\b[^"']*["'][^>]*>\s*<a[^>]*>([^<]+)</a>""",
            r"""title=["']访问我的空间["'][^>]*>([^<]+)</a>""",
            r"""id=["']comiis_user_menu["'][\s\S]{0,1200}?home\.php\?mod=space&(?:amp;)?uid=\d+[^>]*>([^<]+)</a>""",
        )
        for pat in user_patterns:
            m = re.search(pat, html_text or "", re.IGNORECASE)
            if m:
                uname = cls._strip_tags(m.group(1))
                if uname:
                    info["username"] = uname
                    break

        menu_match = re.search(r"""id=["']comiis_user_menu["'][\s\S]{0,2500}""", html_text or "", re.IGNORECASE)
        scope = menu_match.group(0) if menu_match else (html_text or "")
        grp = re.search(r"""ac=usergroup[^>]*>([^<]+)</a>""", scope, re.IGNORECASE)
        if grp:
            grp_text = cls._strip_tags(grp.group(1))
            if grp_text and len(grp_text) <= 40:
                info["user_group"] = grp_text

        pts = re.search(r"""ac=credit[^>]*>[^<]*积分\s*[:：]\s*([\d,]+)""", scope, re.IGNORECASE)
        if pts:
            info["points"] = pts.group(1).replace(",", "")
        return info

    def _fetch_credits(self):
        resp, html_text, err = self._get_trusted(self.CREDIT_URL)
        if err or resp is None or resp.status_code != 200 or self._is_challenge(resp, html_text):
            return {}
        info = {}
        for key, label in (("points", "积分"), ("gold", "金币"), ("dots", "点数")):
            m = re.search(rf"<em>\s*{label}\s*[:：]\s*</em>\s*(\d+)", html_text)
            if m:
                info[key] = m.group(1)
        return info

    def _load_sign_page(self):
        last_err = ""
        for page_url in self.SIGN_PAGE_URLS:
            resp, html_text, err = self._get_trusted(page_url)
            if err or resp is None:
                last_err = err or "请求无响应"
                continue
            if self._is_challenge(resp, html_text):
                return (
                    None,
                    "",
                    f"触发 Cloudflare 防护 (HTTP {resp.status_code})，请用 Surge 刷新含 cf_clearance 的 Cookie+UA 或更换代理",
                )
            if resp.status_code == 200 and html_text:
                return resp, html_text, ""
            last_err = f"HTTP {resp.status_code}"
        return None, "", f"访问签到页失败 ({last_err or '未知错误'})"

    def _append_summary_rows(self, rows, account, stats, credits):
        if account.get("username"):
            rows.append(("论坛用户", account["username"]))
        if account.get("user_group"):
            rows.append(("用户等级", account["user_group"]))
        if stats.get("reward"):
            rows.append(("今日奖励", stats["reward"]))
        elif stats.get("reward_text"):
            rows.append(("今日奖励", stats["reward_text"]))
        if stats.get("streak_days"):
            rows.append(("连续签到", f"{stats['streak_days']} 天"))
        if stats.get("total_days"):
            rows.append(("累计签到", f"{stats['total_days']} 天"))
        if stats.get("rank"):
            rows.append(("今日排名", f"第 {stats['rank']} 名"))

        credit_parts = []
        points = credits.get("points") or account.get("points")
        if points:
            credit_parts.append(f"积分 {points}")
        if credits.get("gold"):
            credit_parts.append(f"金币 {credits['gold']}")
        if credits.get("dots"):
            credit_parts.append(f"点数 {credits['dots']}")
        if credit_parts:
            rows.append(("账户资产", " / ".join(credit_parts)))

    def _execute_sign(self, sign_html, rows, account, stats):
        sign_url = self._extract_sign_href(sign_html)
        if not sign_url:
            formhash = self._extract_formhash(sign_html)
            if not formhash:
                rows.append(("签到结果", "未能提取 formhash 或签到链接，可能页面结构变化"))
                return
            sign_url = (
                f"{self.BASE_URL}/plugin.php?id=k_misign:sign&operation=qiandao"
                f"&format=global_usernav_extra&formhash={quote(formhash)}&inajax=1&ajaxtarget=k_misign_topb"
            )

        sign_resp, sign_body, sign_err = self._get_trusted(
            sign_url,
            headers={"Referer": self.SIGN_PAGE_URLS[0], "X-Requested-With": "XMLHttpRequest"},
        )
        if sign_err or sign_resp is None:
            rows.append(("签到结果", f"签到请求失败 ({sign_err})"))
            return
        if self._is_challenge(sign_resp, sign_body):
            rows.append(("签到结果", f"签到请求触发 Cloudflare 防护 (HTTP {sign_resp.status_code})"))
            return

        sign_plain = self._strip_tags(sign_body)
        if any(kw in sign_plain for kw in ("请先登录", "先登录", "未登录")):
            rows.append(("签到结果", "Cookie 已失效，请重新登录奶昔论坛并刷新 NAIXI_COOKIE"))
            return

        # 签到后重新读取签到页，获取最新连签天数、累计天数与今日奖励
        time.sleep(0.8)
        _, refreshed_html, refresh_err = self._load_sign_page()
        if not refresh_err and refreshed_html:
            refreshed_plain = self._strip_tags(refreshed_html)
            stats = {**stats, **self._parse_sign_stats(refreshed_html, refreshed_plain)}
            account = {**account, **self._parse_account_info(refreshed_html)}
            confirmed_signed = self._is_already_signed(refreshed_plain, refreshed_html)
        else:
            confirmed_signed = False

        if confirmed_signed or any(kw in sign_body or kw in sign_plain for kw in self.SIGN_SUCCESS_KEYWORDS):
            msg = "今日已签到" if any(kw in sign_plain for kw in ("已经签到", "重复签到")) else "签到成功"
            rows.append(("签到结果", msg))
        else:
            snippet = sign_plain[:140] or f"HTTP {sign_resp.status_code}"
            rows.append(("签到结果", f"签到状态未确认 ({snippet})"))

        credits = self._fetch_credits()
        self._append_summary_rows(rows, account, stats, credits)

    def run(self):
        if not self.cookie_dict:
            return "签到失败: NAIXI_COOKIE 为空或格式无效"

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))
        if not any(k.lower().endswith("_auth") for k in self.cookie_dict):
            rows.append(("提示", "未检测到 Discuz *_auth 登录 Cookie，可能无法通过鉴权"))

        resp, sign_html, err = self._load_sign_page()
        if err or resp is None:
            rows.append(("签到结果", err))
        elif not self._is_logged_in(sign_html):
            rows.append(("签到结果", "Cookie 已失效或未登录，请重新登录奶昔论坛并刷新 NAIXI_COOKIE"))
        else:
            account = self._parse_account_info(sign_html)
            plain = self._strip_tags(sign_html)
            stats = self._parse_sign_stats(sign_html, plain)
            if self._is_already_signed(plain, sign_html):
                rows.append(("签到结果", "今日已签到"))
                self._append_summary_rows(rows, account, stats, self._fetch_credits())
            else:
                self._execute_sign(sign_html, rows, account, stats)

        return "\n".join(f"{k}: {v}" for k, v in rows)


def parse_max_retries():
    raw = (os.getenv("NAIXI_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return NaixiCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("NAIXI_COOKIE") or os.getenv("naixi_cookie") or os.getenv("NAIXI_COOKIES") or "").strip()
    default_ua = (os.getenv("NAIXI_UA") or os.getenv("naixi_ua") or "").strip()
    default_impersonate = (os.getenv("NAIXI_IMPERSONATE") or "").strip()
    default_proxy = (os.getenv("NAIXI_PROXY") or os.getenv("naixi_proxy") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("NAIXI") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie") or "").strip()
                    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
                    impersonate = str(item.get("impersonate") or "").strip() or default_impersonate
                    proxy = str(item.get("proxy") or "").strip() or default_proxy
                    name = str(item.get("name") or "").strip()
                else:
                    cookie = str(item).strip()
                    ua = default_ua
                    impersonate = default_impersonate
                    proxy = default_proxy
                    name = ""
                if cookie:
                    accounts.append(
                        {
                            "cookie": cookie,
                            "ua": ua,
                            "impersonate": impersonate,
                            "proxy": proxy,
                            "name": name,
                        }
                    )
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        cookie = part.strip()
        if cookie:
            accounts.append(
                {
                    "cookie": cookie,
                    "ua": default_ua,
                    "impersonate": default_impersonate,
                    "proxy": default_proxy,
                    "name": "",
                }
            )
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 NAIXI_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = NaixiCheckIn(
                cookie=acc["cookie"],
                ua=acc["ua"],
                impersonate=acc["impersonate"],
                proxy=acc["proxy"],
                name=acc["name"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {NaixiCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("NAIXI_NOTIFY_TITLE", "奶昔论坛每日签到").strip() or "奶昔论坛每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
