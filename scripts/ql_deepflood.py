#!/usr/bin/env python3
"""
new Env('DeepFlood 每日签到');
cron: 0 5 0 * * *

独立版 DeepFlood (deepflood.com) 每日签到与收益统计脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. DF_COOKIE (必填, 同时兼容 DEEPFLOOD_COOKIE / DF_COOKIES)
   - 单账号: 从浏览器 Network 请求头复制完整 Cookie 字符串 (必须包含 HttpOnly 的 session)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 DF_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "session=...; smac=...", "random": true, "proxy": "http://127.0.0.1:7890", "name": "主号"}]
2. DF_RANDOM (可选)
   - 签到模式: true 为随机鸡腿 (默认), false 为固定 5 个鸡腿
3. DF_STATS_DAYS (可选)
   - 收益统计范围: 默认 month (统计本月), 也可填天数如 30, 设为 0 关闭统计查询
4. DF_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
5. DF_UA / DF_IMPERSONATE (可选)
   - 自定义 User-Agent 或 curl_cffi 浏览器指纹 (默认 chrome136; 未安装 curl_cffi 时自动回退到 requests)
6. DF_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
7. DF_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「DeepFlood 每日签到」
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
from urllib.parse import quote, urlparse

import requests
import urllib3

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None


SHANGHAI_TZ = timezone(timedelta(hours=8))


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def parse_bool_env(raw_val, default=True):
    if raw_val is None or str(raw_val).strip() == "":
        return default
    text = str(raw_val).strip().lower()
    if text in ("0", "false", "no", "off"):
        return False
    if text in ("1", "true", "yes", "on"):
        return True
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



class DeepFloodCheckIn:
    SITE_NAME = "DeepFlood"
    BASE_URL = "https://www.deepflood.com"
    COOKIE_DOMAIN = ".deepflood.com"
    SIGN_URL = f"{BASE_URL}/api/attendance"
    CREDIT_URL_TMPL = f"{BASE_URL}/api/account/credit/page-{{page}}"

    DEFAULT_UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    )
    DEFAULT_IMPERSONATE = "chrome136"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    CHALLENGE_MARKERS = (
        "just a moment",
        "cf-chl",
        "_cf_chl_opt",
        "cf-turnstile",
        "verifying you are human",
    )
    ALREADY_SIGNED_KEYWORDS = ("已完成签到", "已签到", "重复签到")
    AUTH_KEYWORDS = ("请先登录", "未登录", "unauthorized", "cookie 无效", "无效")

    MAX_STATS_PAGES = 15
    PAGE_SLEEP_SECONDS = 0.5
    TIMEOUT = 25
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        cookie,
        *,
        random_mode=True,
        stats_scope="month",
        ua="",
        impersonate="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
    ):
        self.cookie_dict = self.parse_cookie(cookie)
        self.random_mode = bool(random_mode)
        self.stats_scope = str(stats_scope or "month").strip().lower()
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
            "Origin": self.BASE_URL,
            "Referer": f"{self.BASE_URL}/board",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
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

    @classmethod
    def _is_cloudflare_challenge(cls, response):
        text = (getattr(response, "text", "") or "")[:3000].lower()
        if any(marker in text for marker in cls.CHALLENGE_MARKERS):
            return True
        if "challenge" in text and "cloudflare" in text:
            return True
        return getattr(response, "status_code", 0) in (403, 521) and "cloudflare" in text

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("DF_INSECURE_TLS"))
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

    @staticmethod
    def _parse_json(response):
        try:
            data = response.json()
        except ValueError:
            snippet = (getattr(response, "text", "") or "").strip()[:140]
            return None, f"非 JSON 响应 (HTTP {response.status_code}): {snippet or '空响应'}"
        if isinstance(data, dict):
            return data, ""
        return None, f"响应格式异常 (HTTP {response.status_code})"

    def do_sign(self):
        random_val = "true" if self.random_mode else "false"
        resp, err = self._request("POST", self.SIGN_URL, params={"random": random_val}, json={})
        if err or resp is None:
            return "error", f"请求失败 ({err})"
        if self._is_cloudflare_challenge(resp) or resp.status_code == 403:
            return "blocked", f"触发 Cloudflare 防护 (HTTP {resp.status_code})，请刷新 Cookie 或更换代理"
        if resp.status_code == 401:
            return "invalid", "登录已失效 (HTTP 401)，请重新抓取 DF_COOKIE"

        data, json_err = self._parse_json(resp)
        if json_err:
            return "error", json_err

        message = str(data.get("message") or "").strip()
        if "鸡腿" in message or data.get("success"):
            result = ("success", message or "签到成功")
        elif any(kw in message for kw in self.ALREADY_SIGNED_KEYWORDS):
            result = ("already", message)
        elif data.get("status") in (401, 404) or any(kw in message.lower() for kw in self.AUTH_KEYWORDS):
            result = ("invalid", f"Cookie 无效或已过期 ({message or data.get('status')})")
        else:
            result = ("fail", message or f"签到失败 (HTTP {resp.status_code})")
        return result

    @staticmethod
    def _parse_iso_shanghai(raw_ts):
        try:
            dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
            return dt.astimezone(SHANGHAI_TZ)
        except Exception:
            return None

    def _resolve_stats_window(self, now):
        if self.stats_scope in ("0", "none", "off", "false"):
            return None, ""
        if self.stats_scope.isdigit():
            days = max(1, min(365, int(self.stats_scope)))
            period = "今天" if days == 1 else f"近{days}天"
            return now - timedelta(days=days), period
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return month_start, now.strftime("%Y年%m月")

    def fetch_stats(self):
        now = datetime.now(SHANGHAI_TZ)
        query_start, period = self._resolve_stats_window(now)
        if query_start is None:
            return None, ""

        today_str = now.strftime("%Y-%m-%d")
        all_records = []
        latest_balance = None

        for page in range(1, self.MAX_STATS_PAGES + 1):
            url = self.CREDIT_URL_TMPL.format(page=page)
            resp, err = self._request("GET", url)
            if err or resp is None:
                return None, f"统计查询失败 ({err})"
            if self._is_cloudflare_challenge(resp) or resp.status_code == 403:
                return None, f"统计查询触发 Cloudflare 防护 (HTTP {resp.status_code})"
            if resp.status_code != 200:
                return None, f"统计查询失败 (HTTP {resp.status_code})"

            data, json_err = self._parse_json(resp)
            if json_err:
                return None, json_err
            records = data.get("data") if data.get("success") else None
            if not isinstance(records, list) or not records:
                break

            if latest_balance is None and isinstance(records[0], list) and len(records[0]) >= 2:
                latest_balance = records[0][1]

            reached_cutoff = False
            for rec in records:
                if not isinstance(rec, list) or len(rec) < 4:
                    continue
                rec_dt = self._parse_iso_shanghai(rec[3])
                if rec_dt is None:
                    continue
                if rec_dt < query_start:
                    reached_cutoff = True
                    break
                all_records.append((rec[0], rec[1], str(rec[2]), rec_dt))

            if reached_cutoff:
                break
            time.sleep(self.PAGE_SLEEP_SECONDS)

        signin_records = []
        today_amount = None
        for amount, _balance, desc, rec_dt in all_records:
            if "签到收益" in desc and "鸡腿" in desc:
                try:
                    num = int(amount)
                except (TypeError, ValueError):
                    continue
                date_str = rec_dt.strftime("%Y-%m-%d")
                signin_records.append({"amount": num, "date": date_str})
                if date_str == today_str and today_amount is None:
                    today_amount = num

        days_count = len(signin_records)
        total_amount = sum(item["amount"] for item in signin_records)
        average = round(total_amount / days_count, 2) if days_count else 0
        return (
            {
                "period": period,
                "days_count": days_count,
                "total_amount": total_amount,
                "average": average,
                "balance": latest_balance,
                "today_amount": today_amount,
            },
            "",
        )

    def run(self):
        if not self.cookie_dict:
            return "签到失败: DF_COOKIE 为空或格式无效", False

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))
        if not any(k.lower() == "session" for k in self.cookie_dict):
            rows.append(("提示", "未检测到 session 登录 Cookie，可能无法通过鉴权"))

        mode_label = "随机" if self.random_mode else "固定"
        status, message = self.do_sign()
        rows.append((f"签到结果({mode_label})", message))
        ok = status in ("success", "already")

        if ok and self.stats_scope not in ("0", "none", "off", "false"):
            stats, stats_err = self.fetch_stats()
            if stats:
                if status == "already" and stats.get("today_amount") is not None:
                    rows.append(("今日收益", f"+{stats['today_amount']} 鸡腿"))
                if stats.get("balance") is not None:
                    rows.append(("当前鸡腿", f"{stats['balance']} 个"))
                rows.append(
                    (
                        "收益统计",
                        f"{stats['period']}已签到 {stats['days_count']} 天，"
                        f"共获 {stats['total_amount']} 个鸡腿 (日均 {stats['average']})",
                    )
                )
            elif stats_err:
                rows.append(("收益统计", stats_err))

        return "\n".join(f"{k}: {v}" for k, v in rows), ok


def parse_int_env(env_key, default, minimum=0, maximum=10):
    raw = (os.getenv(env_key) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, min(maximum, int(raw)))
    except ValueError:
        return default


def load_accounts():
    raw = (os.getenv("DF_COOKIE") or os.getenv("DEEPFLOOD_COOKIE") or os.getenv("DF_COOKIES") or "").strip()
    default_proxy = (os.getenv("DF_PROXY") or os.getenv("DEEPFLOOD_PROXY") or "").strip()
    default_ua = (os.getenv("DF_UA") or os.getenv("DEEPFLOOD_UA") or "").strip()
    default_impersonate = (os.getenv("DF_IMPERSONATE") or "").strip()
    default_random = parse_bool_env(os.getenv("DF_RANDOM"), default=True)
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("DEEPFLOOD") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    cookie = str(item.get("cookie") or "").strip()
                    proxy = str(item.get("proxy") or "").strip() or default_proxy
                    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
                    impersonate = str(item.get("impersonate") or "").strip() or default_impersonate
                    random_mode = parse_bool_env(item.get("random"), default=default_random)
                    name = str(item.get("name") or "").strip()
                else:
                    cookie = str(item).strip()
                    proxy = default_proxy
                    ua = default_ua
                    impersonate = default_impersonate
                    random_mode = default_random
                    name = ""
                if cookie:
                    accounts.append(
                        {
                            "cookie": cookie,
                            "proxy": proxy,
                            "ua": ua,
                            "impersonate": impersonate,
                            "random_mode": random_mode,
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
                    "proxy": default_proxy,
                    "ua": default_ua,
                    "impersonate": default_impersonate,
                    "random_mode": default_random,
                    "name": "",
                }
            )
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 DF_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_int_env("DF_RETRY", DeepFloodCheckIn.DEFAULT_RETRIES, 0, 10)
    stats_scope = (os.getenv("DF_STATS_DAYS") or "month").strip()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res, _ = DeepFloodCheckIn(
                cookie=acc["cookie"],
                random_mode=acc["random_mode"],
                stats_scope=stats_scope,
                ua=acc["ua"],
                impersonate=acc["impersonate"],
                proxy=acc["proxy"],
                name=acc["name"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {DeepFloodCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("DF_NOTIFY_TITLE", "DeepFlood 每日签到").strip() or "DeepFlood 每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
