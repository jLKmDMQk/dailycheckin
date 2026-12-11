#!/usr/bin/env python3
"""
new Env('NGA每日签到');
cron: 0 5 0 * * *

独立版 NGA 玩家社区 (ngabbs.com) 每日签到与任务脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. NGA_COOKIE (必填, 同时兼容 NGA_CREDENTIALS / NGA_COOKIES)
   - 格式 A (完整 Cookie): 从浏览器或 NGA 客户端复制包含 ngaPassportUid 和 ngaPassportCid 的 Cookie 字符串
   - 格式 B (精简凭证): UID,AccessToken 或 UID#AccessToken (即 ngaPassportUid 与 ngaPassportCid)
   - 多账号方式 A (换行或 & 分隔): 每行一个账号, 或在青龙面板添加多条同名 NGA_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "ngaPassportUid=12345; ngaPassportCid=xxx", "proxy": "http://127.0.0.1:7890"}]
     或 [{"uid": "12345", "token": "xxx", "proxy": "http://127.0.0.1:7890"}]
2. NGA_TASKS (可选)
   - 逗号分隔启用任务, 默认 checkin,mission,share (支持 checkin,mission,share,video)
   - video 任务需分段等待约 30s/次 (总耗时约 4-5 分钟), 默认关闭, 可按需追加开启
3. NGA_UA (可选)
   - 自定义 User-Agent, 默认 Nga_Official/90409
4. NGA_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
5. NGA_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
6. NGA_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「NGA每日签到」
"""

import importlib
import importlib.util
import json
import os
import random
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



class NGACheckIn:
    API_URL = "https://ngabbs.com/nuke.php"
    APP_ID = "1010"
    DEFAULT_UA = "Nga_Official/90409"
    DEFAULT_TASKS = ("checkin", "mission", "share")
    VALID_TASKS = ("checkin", "mission", "share", "video")
    FALLBACK_MISSION_IDS = ("2", "30", "131")
    CLAIM_MISSIONS = (("2", "每日银币"), ("30", "每日N币"))

    AUTH_ERROR_KEYWORDS = ("必须先登录", "请先登录", "SESSION TIMEOUT", "CLIENT", "未登录", "访客不能")
    ALREADY_SIGNED_KEYWORDS = ("已经签到", "今天已经签到了", "已签到")

    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, uid, token, *, raw_cookie="", tasks=None, ua="", proxy="", max_retries=DEFAULT_RETRIES):
        self.uid = str(uid or "").strip()
        self.token = str(token or "").strip()
        self.raw_cookie = raw_cookie.strip() if raw_cookie else ""
        self.tasks = self._normalize_tasks(tasks)
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))

        cookie_header = self.raw_cookie or f"ngaPassportUid={self.uid}; ngaPassportCid={self.token}"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.ua,
                "X-User-Agent": self.ua,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Cache-Control": "no-cache",
            }
        )
        for chunk in cookie_header.split(";"):
            item = chunk.strip()
            if "=" in item:
                ck_k, ck_v = item.split("=", 1)
                self.session.cookies.set(ck_k.strip(), ck_v.strip(), domain=".ngabbs.com")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @classmethod
    def _normalize_tasks(cls, tasks):
        if not tasks:
            return cls.DEFAULT_TASKS
        raw = re.split(r"[,;\s]+", tasks.strip()) if isinstance(tasks, str) else list(tasks)
        result = []
        for item in raw:
            name = str(item).strip().lower()
            if name in cls.VALID_TASKS and name not in result:
                result.append(name)
        return tuple(result) if result else cls.DEFAULT_TASKS

    @staticmethod
    def parse_credential(raw_entry):
        text = str(raw_entry or "").strip()
        if not text:
            return "", "", ""
        text = re.sub(r"^cookie\s*:\s*", "", text, flags=re.IGNORECASE).strip()

        uid_match = re.search(r"(?:^|[;\s])ngaPassportUid=([^;\s]+)", text)
        cid_match = re.search(r"(?:^|[;\s])ngaPassportCid=([^;\s]+)", text)
        if uid_match and cid_match:
            return uid_match.group(1).strip(), cid_match.group(1).strip(), text

        for sep in (",", "#", "|", ":"):
            if sep in text and "=" not in text:
                uid, token = text.split(sep, 1)
                uid, token = uid.strip(), token.strip()
                if uid and token:
                    return uid, token, ""
        return "", "", ""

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

    @staticmethod
    def _decode_json(response):
        raw = response.content
        for enc in ("utf-8", "gb18030", "gbk"):
            try:
                return json.loads(raw.decode(enc))
            except (UnicodeDecodeError, ValueError):
                continue
        return None

    @classmethod
    def _extract_error(cls, data):
        if not isinstance(data, dict):
            return ""
        err = data.get("error")
        if isinstance(err, list) and err:
            return "; ".join(str(item) for item in err if item is not None)
        if isinstance(err, dict) and err:
            return "; ".join(str(v) for v in err.values() if v is not None)
        if err:
            return str(err)
        if data.get("code") not in (None, 0) and data.get("msg"):
            return str(data["msg"])
        return ""

    @classmethod
    def _is_auth_error(cls, message):
        text = str(message or "")
        return any(kw.lower() in text.lower() for kw in cls.AUTH_ERROR_KEYWORDS)

    def _request(self, lib, act, extra=None, output="11"):
        payload = {
            "access_uid": self.uid,
            "access_token": self.token,
            "app_id": self.APP_ID,
            "t": str(int(time.time())),
            "__lib": lib,
            "__act": act,
            "__output": str(output),
        }
        if extra:
            payload.update(extra)

        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.post(
                    self.API_URL,
                    data=payload,
                    timeout=self.TIMEOUT,
                    verify=resolve_tls_verify("NGA_INSECURE_TLS"),
                    allow_redirects=False,
                )
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(self.API_URL).path}({lib}/{act}) "
                        f"HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                if resp.status_code >= 400:
                    return None, f"HTTP {resp.status_code}"
                data = self._decode_json(resp)
                if not isinstance(data, dict):
                    return None, f"非 JSON 响应 (HTTP {resp.status_code})"
                return data, ""
            except retryable as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(self.API_URL).path}({lib}/{act}) "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def fetch_user_info(self):
        data, err = self._request("login", "iflogin", output="12")
        if err:
            return "", err, False
        api_err = self._extract_error(data)
        if api_err:
            return "", api_err, self._is_auth_error(api_err)
        result = data.get("result") or {}
        if isinstance(result, dict):
            return str(result.get("username") or "").strip(), "", False
        return "", "", False

    def do_checkin(self):
        data, err = self._request("check_in", "check_in", output="11")
        if err:
            return False, f"请求失败: {err}", {}, False
        api_err = self._extract_error(data)
        if api_err:
            if any(kw in api_err for kw in self.ALREADY_SIGNED_KEYWORDS):
                return True, f"今日已签到 ({api_err})", {}, False
            if self._is_auth_error(api_err):
                return False, f"Cookie/Token 已失效 ({api_err})", {}, True
            return False, api_err, {}, False

        payload = data.get("data")
        if isinstance(payload, list) and payload:
            msg = str(payload[0]).strip() or "签到成功"
            stat = payload[1] if len(payload) > 1 and isinstance(payload[1], dict) else {}
            return True, msg, stat, False
        return True, "签到成功", {}, False

    def run_daily_missions(self):
        discovered = []
        data, err = self._request(
            "mission",
            "get_default",
            extra={"get_success_repeat": "1", "no_compatible_fix": "1"},
            output="11",
        )
        if not err and isinstance(data, dict):
            raw_list = data.get("data")
            if isinstance(raw_list, list) and raw_list and isinstance(raw_list[0], list):
                for item in raw_list[0]:
                    if isinstance(item, dict) and item.get("id") is not None:
                        mid = str(item["id"]).strip()
                        if mid and mid not in discovered:
                            discovered.append(mid)

        mission_ids = list(discovered)
        for mid in self.FALLBACK_MISSION_IDS:
            if mid not in mission_ids:
                mission_ids.append(mid)

        done_count = 0
        for mid in mission_ids:
            res, req_err = self._request(
                "mission",
                "checkin_count_add",
                extra={"mid": mid, "get_success_repeat": "1", "no_compatible_fix": "1"},
                output="11",
            )
            if not req_err and res and not self._extract_error(res):
                done_count += 1
            time.sleep(0.5)

        claim_notes = []
        for mid, label in self.CLAIM_MISSIONS:
            res, req_err = self._request(
                "mission",
                "check_mission",
                extra={"mid": mid, "get_success_repeat": "1", "no_compatible_fix": "1"},
                output="11",
            )
            if req_err or not res:
                continue
            note = self._parse_mission_claim(res, mid)
            if note:
                claim_notes.append(f"{label}: {note}")
            time.sleep(0.5)

        summary = f"触发 {done_count}/{len(mission_ids)} 个任务"
        if claim_notes:
            summary += f" ({'；'.join(claim_notes)})"
        return summary

    @staticmethod
    def _parse_mission_claim(res, mid):
        data = res.get("data")
        if not isinstance(data, list) or not data:
            return ""
        stat = data[0]
        if isinstance(stat, list):
            if len(stat) > 4 and isinstance(stat[4], str) and stat[4].strip():
                return stat[4].strip()
            if len(stat) > 2 and isinstance(stat[2], dict) and mid in stat[2]:
                return str(stat[2][mid]).strip()
        return ""

    def run_share_mission(self):
        tid = str(random.randint(12345678, 24692245))
        share_ok = 0
        for _ in range(5):
            res, req_err = self._request(
                "data_query",
                "topic_share_log_v2",
                extra={"event": "4", "tid": tid},
                output="11",
            )
            if not req_err and res and not self._extract_error(res):
                share_ok += 1
            time.sleep(0.8)

        claim_res, claim_err = self._request(
            "mission",
            "check_mission",
            extra={"mid": "149", "get_success_repeat": "1", "no_compatible_fix": "1"},
            output="11",
        )
        claim_note = ""
        if not claim_err and claim_res:
            claim_note = self._parse_mission_claim(claim_res, "149") or (self._extract_error(claim_res) or "已尝试领取")
        return f"分享 {share_ok}/5 次 ({claim_note})" if claim_note else f"分享 {share_ok}/5 次"

    def run_video_missions(self):
        adfree_ok = 0
        ncoin_ok = 0
        self._request("mission", "video_view_task_counter_add_v2_for_adfree_sp1", output="11")
        for _ in range(4):
            time.sleep(30)
            res, err = self._request("mission", "video_view_task_counter_add_v2_for_adfree", output="11")
            if not err and res and not self._extract_error(res):
                adfree_ok += 1
        for _ in range(5):
            time.sleep(30)
            res, err = self._request("mission", "video_view_task_counter_add_v2", output="11")
            if not err and res and not self._extract_error(res):
                ncoin_ok += 1
        return f"免广告 {adfree_ok}/4 次，N币视频 {ncoin_ok}/5 次"

    def fetch_stats(self):
        data, err = self._request("check_in", "get_stat", output="11")
        if err or not data or self._extract_error(data):
            return {}
        payload = data.get("data")
        if not isinstance(payload, list) or not payload:
            return {}
        info = {}
        if isinstance(payload[0], dict):
            info["continued"] = payload[0].get("continued")
            info["sum"] = payload[0].get("sum")
        if len(payload) > 1 and isinstance(payload[1], dict):
            info["money_n"] = payload[1].get("money_n")
            info["money"] = payload[1].get("money")
        return info

    def run(self):
        if not self.uid or not self.token:
            return "签到失败: 凭证格式无效，请提供包含 ngaPassportUid 与 ngaPassportCid 的 Cookie，或 UID,AccessToken"

        rows = []
        username, user_err, is_auth = self.fetch_user_info()
        if is_auth:
            return f"签到失败: Cookie/Token 已失效 ({user_err})"

        rows.append(("账号信息", f"{username} (UID: {self.uid})" if username else f"UID: {self.uid}"))

        sign_stat = {}
        if "checkin" in self.tasks:
            _, sign_msg, sign_stat, is_auth = self.do_checkin()
            rows.append(("签到结果", sign_msg))
            if is_auth:
                return "\n".join(f"{name}: {value}" for name, value in rows)

        if "mission" in self.tasks:
            rows.append(("日常任务", self.run_daily_missions()))

        if "share" in self.tasks:
            rows.append(("分享任务", self.run_share_mission()))

        if "video" in self.tasks:
            rows.append(("视频任务", self.run_video_missions()))

        stats = self.fetch_stats()
        continued = stats.get("continued") if stats.get("continued") is not None else sign_stat.get("continued")
        total = stats.get("sum") if stats.get("sum") is not None else sign_stat.get("sum")
        if continued is not None or total is not None:
            parts = []
            if continued is not None:
                parts.append(f"连续 {continued} 天")
            if total is not None:
                parts.append(f"累计 {total} 天")
            rows.append(("签到统计", "，".join(parts)))

        asset_parts = []
        if stats.get("money_n") is not None:
            asset_parts.append(f"N币 {stats['money_n']}")
        if stats.get("money") is not None:
            asset_parts.append(f"铜币 {stats['money']}")
        if asset_parts:
            rows.append(("当前资产", "，".join(asset_parts)))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("NGA_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return NGACheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("NGA_COOKIE")
        or os.getenv("nga_cookie")
        or os.getenv("NGA_CREDENTIALS")
        or os.getenv("NGA_COOKIES")
        or ""
    ).strip()
    default_proxy = (os.getenv("NGA_PROXY") or os.getenv("nga_proxy") or "").strip()
    default_ua = (os.getenv("NGA_UA") or os.getenv("nga_ua") or "").strip()
    default_tasks = (os.getenv("NGA_TASKS") or os.getenv("nga_tasks") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("NGA") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    uid = str(item.get("uid") or item.get("access_uid") or "").strip()
                    token = str(item.get("token") or item.get("access_token") or "").strip()
                    cookie = str(item.get("cookie") or "").strip()
                    if not (uid and token) and cookie:
                        uid, token, cookie = NGACheckIn.parse_credential(cookie)
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    ua = str(item.get("ua") or item.get("user_agent") or "").strip() or default_ua
                    tasks = item.get("tasks") or default_tasks
                else:
                    uid, token, cookie = NGACheckIn.parse_credential(item)
                    proxy = default_proxy
                    ua = default_ua
                    tasks = default_tasks
                if uid or token or cookie:
                    accounts.append(
                        {"uid": uid, "token": token, "cookie": cookie, "proxy": proxy, "ua": ua, "tasks": tasks}
                    )
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        entry = part.strip()
        if not entry:
            continue
        uid, token, cookie = NGACheckIn.parse_credential(entry)
        accounts.append(
            {
                "uid": uid,
                "token": token,
                "cookie": cookie,
                "proxy": default_proxy,
                "ua": default_ua,
                "tasks": default_tasks,
            }
        )
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 NGA_COOKIE (或 NGA_CREDENTIALS)，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = NGACheckIn(
                uid=acc["uid"],
                token=acc["token"],
                raw_cookie=acc["cookie"],
                tasks=acc["tasks"],
                ua=acc["ua"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {NGACheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("NGA_NOTIFY_TITLE", "NGA每日签到").strip() or "NGA每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
