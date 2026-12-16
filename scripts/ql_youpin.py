#!/usr/bin/env python3
"""
new Env('小米有品每日签到');
cron: 0 5 0 * * *

独立版小米有品每日签到脚本 (适用于青龙面板 / 本地定时任务)
每日自动完成小米有品「签到有礼」红包活动 (getActInfo -> clickSign), 随机领取现金红包。

环境变量说明:
1. YOUPIN_COOKIE (必填, 同时兼容 YOUPIN_COOKIES、XIAOMI_YOUPIN_COOKIE)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 格式 A (JSON 数组, Surge 模块默认格式):
     [{"serviceToken": "...", "youpinSession": "...", "distinctId": "...", "ua": "..."}]
   - 格式 B (纯 Cookie 字符串): 包含 serviceToken 的完整 Cookie (多账号用换行或 & 分隔)
2. YOUPIN_ACT_ID (可选)
   - 活动换期时覆盖默认活动 ID (默认 686b76a6ac546f0001b930c5)
3. YOUPIN_UA (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先)
4. YOUPIN_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
5. YOUPIN_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
6. YOUPIN_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「小米有品每日签到」
"""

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



class YoupinCheckIn:
    BASE_URL = "https://m.xiaomiyoupin.com"
    INFO_URL = f"{BASE_URL}/mtop/act/redPacketSign/getActInfo"
    SIGN_URL = f"{BASE_URL}/mtop/act/redPacketSign/clickSign"
    DEFAULT_ACT_ID = "686b76a6ac546f0001b930c5"
    DEFAULT_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
        "MIOTStore/20191212 (YouPin;5.32.0;;;;I;;;)"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    AUTH_KEYWORDS = ("未登录", "请登录", "登录失效", "登录过期", "重新登录", "token", "not login")
    ALREADY_KEYWORDS = ("已签到", "重复签到", "已经签到")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        *,
        service_token="",
        youpin_session="",
        distinct_id="",
        cookie="",
        ua="",
        act_id="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
    ):
        parsed_ck = self.parse_cookie(cookie)
        self.service_token = (service_token or parsed_ck.get("serviceToken") or "").strip()
        self.youpin_session = (youpin_session or parsed_ck.get("youpin_sessionid") or "").strip()
        self.distinct_id = (distinct_id or parsed_ck.get("youpindistinct_id") or "").strip()
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.act_id = (act_id or self.DEFAULT_ACT_ID).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh-Hans;q=0.9",
                "Origin": self.BASE_URL,
                "Referer": (
                    f"{self.BASE_URL}/hd/checkInsignIn/index.html"
                    f"?hideNavBar=true&channelId={self.act_id}&source=YPQD_YPMRQD"
                ),
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
                "User-Agent": self.ua,
            }
        )
        cookies = {
            "mijiasn": "YPQD_YPMRQD",
            "mjclient": "YouPin",
        }
        if self.service_token:
            cookies["serviceToken"] = self.service_token
        if self.youpin_session:
            cookies["youpin_sessionid"] = self.youpin_session
        if self.distinct_id:
            cookies["youpindistinct_id"] = self.distinct_id
        for ck_k, ck_v in cookies.items():
            self.session.cookies.set(ck_k, ck_v, domain=".xiaomiyoupin.com")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"[\r\n]+", "; ", str(cookie_str).strip())
        cookies = {}
        for chunk in raw.split(";"):
            item = re.sub(r"^\s*cookie\s*:\s*", "", chunk.strip(), flags=re.IGNORECASE)
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key, value = key.strip(), value.strip()
            if not key or key.lower() == "cookie":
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
        kwargs.setdefault("verify", resolve_tls_verify("YOUPIN_INSECURE_TLS"))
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

    @classmethod
    def _is_auth_failed(cls, status_code, payload):
        if status_code in (401, 403):
            return True
        if not isinstance(payload, dict):
            return False
        if payload.get("code") in (401, 4001, 10001):
            return True
        msg = str(payload.get("msg") or payload.get("message") or "").lower()
        return any(kw in msg for kw in cls.AUTH_KEYWORDS)

    def _post_mtop(self, url):
        resp, err = self._request("POST", url, json=[{}, {"actId": self.act_id}])
        if err or resp is None:
            return None, err, 0
        try:
            data = resp.json()
        except ValueError:
            return None, f"接口返回非 JSON (HTTP {resp.status_code})", resp.status_code
        return data, "", resp.status_code

    def _click_sign(self, rows):
        sign_res, sign_err, sign_status = self._post_mtop(self.SIGN_URL)
        if sign_err or not isinstance(sign_res, dict):
            rows.append(("签到结果", f"签到请求失败 ({sign_err or '响应异常'})"))
            return
        if self._is_auth_failed(sign_status, sign_res):
            rows.append(("签到结果", "serviceToken 已失效，请重新抓取"))
            return
        if sign_res.get("code") != 0:
            msg = str(sign_res.get("msg") or sign_res.get("message") or f"code={sign_res.get('code')}").strip()
            prefix = "今日已签到" if any(kw in msg for kw in self.ALREADY_KEYWORDS) else "签到失败"
            rows.append(("签到结果", f"{prefix} ({msg})"))
            return

        sign_data = sign_res.get("data") if isinstance(sign_res.get("data"), dict) else {}
        amount = sign_data.get("amount")
        tip = str(sign_data.get("msg") or "").strip()
        rows.append(("签到结果", f"签到成功 (红包 ¥{amount})" if amount not in (None, "") else "签到成功"))
        if tip and tip != "签到成功！":
            rows.append(("活动提示", tip))

    def run(self):
        if not self.service_token:
            return "签到结果: 缺少 serviceToken，请先打开小米有品「我的 → 红包/签到有礼」抓包"

        rows = []
        if self.name:
            rows.append(("账号", self.name))

        info_res, info_err, info_status = self._post_mtop(self.INFO_URL)
        if info_err or not isinstance(info_res, dict):
            rows.append(("签到结果", f"状态查询失败 ({info_err or '响应异常'})"))
        elif self._is_auth_failed(info_status, info_res):
            rows.append(("签到结果", "serviceToken 已失效，请重新打开小米有品签到页抓包"))
        elif info_res.get("code") != 0:
            msg = str(info_res.get("msg") or info_res.get("message") or f"code={info_res.get('code')}").strip()
            rows.append(("签到结果", f"状态查询失败 ({msg})"))
        else:
            act_data = info_res.get("data") if isinstance(info_res.get("data"), dict) else {}
            sign_info = act_data.get("signUserInfo") if isinstance(act_data.get("signUserInfo"), dict) else {}
            if sign_info.get("sign") is True:
                day_idx = int(sign_info.get("dayIndex") or 0) + 1
                rows.append(("签到结果", "今日已签到"))
                rows.append(("连续签到", f"第 {day_idx} 天"))
            else:
                self._click_sign(rows)

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _split_raw_accounts(raw_text):
    items = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "&" in line and "=" in line:
            parts = [p.strip() for p in line.split("&") if p.strip()]
            if all(("servicetoken=" in p.lower()) for p in parts):
                items.extend(parts)
                continue
        items.append(line)
    return items


def load_accounts():
    raw = (os.getenv("YOUPIN_COOKIE") or os.getenv("YOUPIN_COOKIES") or os.getenv("XIAOMI_YOUPIN_COOKIE") or "").strip()
    default_ua = (os.getenv("YOUPIN_UA") or "").strip()
    default_act_id = (os.getenv("YOUPIN_ACT_ID") or "").strip()
    default_proxy = (os.getenv("YOUPIN_PROXY") or "").strip()
    if not raw:
        return []

    if raw.startswith("[") or raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                parsed = [parsed]
            if isinstance(parsed, list):
                accounts = []
                for item in parsed:
                    if isinstance(item, str) and item.strip():
                        accounts.append(
                            {
                                "cookie": item.strip(),
                                "serviceToken": "",
                                "youpinSession": "",
                                "distinctId": "",
                                "ua": default_ua,
                                "act_id": default_act_id,
                                "proxy": default_proxy,
                                "name": "",
                            }
                        )
                    elif isinstance(item, dict) and (item.get("serviceToken") or item.get("cookie")):
                        accounts.append(
                            {
                                "cookie": str(item.get("cookie") or "").strip(),
                                "serviceToken": str(item.get("serviceToken") or "").strip(),
                                "youpinSession": str(item.get("youpinSession") or "").strip(),
                                "distinctId": str(item.get("distinctId") or "").strip(),
                                "ua": str(item.get("ua") or item.get("userAgent") or default_ua).strip(),
                                "act_id": str(item.get("actId") or item.get("act_id") or default_act_id).strip(),
                                "proxy": str(item.get("proxy") or default_proxy).strip(),
                                "name": str(item.get("name") or "").strip(),
                            }
                        )
                return accounts
        except json.JSONDecodeError:
            pass

    return [
        {
            "cookie": item,
            "serviceToken": "",
            "youpinSession": "",
            "distinctId": "",
            "ua": default_ua,
            "act_id": default_act_id,
            "proxy": default_proxy,
            "name": "",
        }
        for item in _split_raw_accounts(raw)
    ]


def main():
    title = (os.getenv("YOUPIN_NOTIFY_TITLE") or "小米有品每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("YOUPIN_RETRY") or str(YoupinCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = YoupinCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 YOUPIN_COOKIE 环境变量，请先在青龙面板配置小米有品 Cookie。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = YoupinCheckIn(
            service_token=acc.get("serviceToken", ""),
            youpin_session=acc.get("youpinSession", ""),
            distinct_id=acc.get("distinctId", ""),
            cookie=acc.get("cookie", ""),
            ua=acc.get("ua", ""),
            act_id=acc.get("act_id", ""),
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
