#!/usr/bin/env python3
"""
new Env('小米商城每日签到');
cron: 0 5 0 * * *

独立版小米商城每日签到脚本 (适用于青龙面板 / 本地定时任务)
每日自动完成米金签到 (infinite/do -> infinite/done), 并展示基础奖励、阶段奖励及连签进度。

环境变量说明:
1. MISHOP_COOKIE (必填, 同时兼容 MISHOP_COOKIES、MI_SHOP_COOKIE)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 格式 A (JSON 数组, Surge 模块默认格式):
     [{"cookie": "serviceToken=...; userId=...", "userId": "...", "ua": "...", "dId": "...", "dModel": "..."}]
   - 格式 B (纯 Cookie 字符串): 包含 serviceToken 的完整 Cookie (多账号用换行或 & 分隔)
2. MISHOP_ACT_ID / MISHOP_TASK_ID (可选)
   - 活动换期时覆盖默认活动 ID / 任务 ID
3. MISHOP_UA (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先)
4. MISHOP_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
5. MISHOP_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
6. MISHOP_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「小米商城每日签到」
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



class MiShopCheckIn:
    API_BASE = "https://shop-api.retail.mi.com"
    DO_URL = f"{API_BASE}/mtop/mf/act/infinite/do"
    DONE_URL = f"{API_BASE}/mtop/mf/act/infinite/done"
    DEFAULT_ACT_ID = "6706c0695404a23dfb5b2cab"
    DEFAULT_TASK_ID = "6706c0695243011f230d465d"
    TASK_TYPE = 110
    DEFAULT_UA = "MiShop/2604270937 CFNetwork/3860.200.71 Darwin/25.1.0"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    AUTH_KEYWORDS = ("未登录", "请登录", "登录失效", "登录过期", "重新登录", "unauthorized", "token")
    ALREADY_KEYWORDS = ("已签到", "已完成", "重复", "上限", "已经参加", "次数已用完")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        cookie,
        *,
        user_id="",
        ua="",
        d_id="",
        d_model="",
        act_id="",
        task_id="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
    ):
        self.cookie_dict = self.parse_cookie(cookie)
        self.user_id = (user_id or self.cookie_dict.get("userId") or self.cookie_dict.get("cUserId") or "").strip()
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.d_id = (d_id or "").strip()
        self.d_model = (d_model or "").strip()
        self.act_id = (act_id or self.DEFAULT_ACT_ID).strip()
        self.task_id = (task_id or self.DEFAULT_TASK_ID).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        headers = {
            "User-Agent": self.ua,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "x-user-agent": "channel/mishop platform/mishop.ios",
            "equipmenttype": "2",
        }
        if self.d_id:
            headers["d-id"] = self.d_id
        if self.d_model:
            headers["d-model"] = self.d_model
        self.session.headers.update(headers)
        for ck_k, ck_v in self.cookie_dict.items():
            self.session.cookies.set(ck_k, ck_v, domain=".mi.com")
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
        kwargs.setdefault("verify", resolve_tls_verify("MISHOP_INSECURE_TLS"))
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
        code = payload.get("code")
        if code in (401, 10004, 20001, "401"):
            return True
        msg = str(payload.get("message") or payload.get("desc") or "").lower()
        return any(kw in msg for kw in cls.AUTH_KEYWORDS)

    @staticmethod
    def _format_awards(award_list):
        if not isinstance(award_list, list):
            return ""
        items = []
        for award in award_list:
            if not isinstance(award, dict):
                continue
            name = str(award.get("awardName") or award.get("customAwardName") or award.get("name") or "").strip()
            val = award.get("awardValue")
            if val in (None, ""):
                val = award.get("awardCount") or award.get("count") or award.get("num")
            prefix = "阶段奖 " if award.get("conditionType") == 4 else ""
            if name and val not in (None, "", 0, "0"):
                items.append(f"{prefix}+{val} {name}")
            elif name:
                items.append(f"{prefix}{name}")
            elif val not in (None, "", 0, "0"):
                items.append(f"{prefix}+{val}")
        return "、".join(items)

    def _call_mtop(self, url, payload_obj):
        resp, err = self._request("POST", url, json=[{}, payload_obj])
        if err or resp is None:
            return None, err, 0
        try:
            data = resp.json()
        except ValueError:
            return None, f"接口返回非 JSON (HTTP {resp.status_code})", resp.status_code
        return data, "", resp.status_code

    def _finish_task(self, task_token, rows):
        done_res, done_err, done_status = self._call_mtop(
            self.DONE_URL,
            {"taskToken": task_token, "actId": self.act_id, "taskType": self.TASK_TYPE},
        )
        if done_err or not isinstance(done_res, dict):
            rows.append(("签到结果", f"领奖请求失败 ({done_err or '响应异常'})"))
            return
        if self._is_auth_failed(done_status, done_res):
            rows.append(("签到结果", "Cookie 已失效，请重新抓取"))
            return

        done_msg = str(done_res.get("message") or done_res.get("msg") or done_res.get("desc") or "").strip()
        done_data = done_res.get("data") if isinstance(done_res.get("data"), dict) else {}
        if done_res.get("code") == 0 or done_data.get("awardList"):
            awards = self._format_awards(done_data.get("awardList"))
            rows.append(("签到结果", f"签到成功{f' ({awards})' if awards else ''}"))
            task_info = done_data.get("taskInfo") if isinstance(done_data.get("taskInfo"), dict) else {}
            series = task_info.get("doneInSeriesCount")
            if series in (None, ""):
                series = done_data.get("doneInSeriesCount")
            if series not in (None, ""):
                rows.append(("连续签到", f"{series} 天"))
        elif any(kw in done_msg for kw in self.ALREADY_KEYWORDS):
            rows.append(("签到结果", f"今日已签到{f' ({done_msg})' if done_msg else ''}"))
        else:
            reason = done_msg or f"code={done_res.get('code')}"
            rows.append(("签到结果", f"签到失败 ({reason})"))

    def run(self):
        if not self.cookie_dict:
            return "签到结果: 未配置有效 Cookie"
        if not any(k.lower() == "servicetoken" for k in self.cookie_dict):
            return "签到结果: Cookie 缺少 serviceToken，请重新抓取"

        rows = []
        label = self.name or (f"UID {self.user_id}" if self.user_id else "")
        if label:
            rows.append(("账号", label))

        do_res, do_err, do_status = self._call_mtop(
            self.DO_URL,
            {"taskId": self.task_id, "actId": self.act_id},
        )
        if do_err or not isinstance(do_res, dict):
            rows.append(("签到结果", f"请求失败 ({do_err or '响应异常'})"))
        elif self._is_auth_failed(do_status, do_res):
            rows.append(("签到结果", "Cookie 已失效，请重新打开小米商城签到页抓包"))
        else:
            do_msg = str(do_res.get("message") or do_res.get("msg") or do_res.get("desc") or "").strip()
            do_data = do_res.get("data") if isinstance(do_res.get("data"), dict) else {}
            task_token = str(do_data.get("taskToken") or "").strip()
            if task_token:
                self._finish_task(task_token, rows)
            elif any(kw in do_msg for kw in self.ALREADY_KEYWORDS) or do_res.get("code") in (10002, 20003):
                rows.append(("签到结果", f"今日已签到{f' ({do_msg})' if do_msg else ''}"))
            else:
                reason = do_msg or f"code={do_res.get('code')}"
                rows.append(("签到结果", f"签到失败 ({reason})"))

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
    raw = (os.getenv("MISHOP_COOKIE") or os.getenv("MISHOP_COOKIES") or os.getenv("MI_SHOP_COOKIE") or "").strip()
    default_ua = (os.getenv("MISHOP_UA") or "").strip()
    default_proxy = (os.getenv("MISHOP_PROXY") or "").strip()
    default_act_id = (os.getenv("MISHOP_ACT_ID") or "").strip()
    default_task_id = (os.getenv("MISHOP_TASK_ID") or "").strip()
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
                                "userId": "",
                                "ua": default_ua,
                                "dId": "",
                                "dModel": "",
                                "act_id": default_act_id,
                                "task_id": default_task_id,
                                "proxy": default_proxy,
                                "name": "",
                            }
                        )
                    elif isinstance(item, dict) and item.get("cookie"):
                        accounts.append(
                            {
                                "cookie": str(item["cookie"]).strip(),
                                "userId": str(item.get("userId") or item.get("user_id") or "").strip(),
                                "ua": str(item.get("ua") or default_ua).strip(),
                                "dId": str(item.get("dId") or item.get("d_id") or "").strip(),
                                "dModel": str(item.get("dModel") or item.get("d_model") or "").strip(),
                                "act_id": str(item.get("actId") or item.get("act_id") or default_act_id).strip(),
                                "task_id": str(item.get("taskId") or item.get("task_id") or default_task_id).strip(),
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
            "userId": "",
            "ua": default_ua,
            "dId": "",
            "dModel": "",
            "act_id": default_act_id,
            "task_id": default_task_id,
            "proxy": default_proxy,
            "name": "",
        }
        for item in _split_raw_accounts(raw)
    ]


def main():
    title = (os.getenv("MISHOP_NOTIFY_TITLE") or "小米商城每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("MISHOP_RETRY") or str(MiShopCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = MiShopCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 MISHOP_COOKIE 环境变量，请先在青龙面板配置小米商城 Cookie。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = MiShopCheckIn(
            cookie=acc["cookie"],
            user_id=acc.get("userId", ""),
            ua=acc.get("ua", ""),
            d_id=acc.get("dId", ""),
            d_model=acc.get("dModel", ""),
            act_id=acc.get("act_id", ""),
            task_id=acc.get("task_id", ""),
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
