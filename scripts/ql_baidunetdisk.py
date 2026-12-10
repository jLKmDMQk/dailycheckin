#!/usr/bin/env python3
"""
new Env('百度网盘每日签到');
cron: 0 5 0 * * *

独立版百度网盘每日签到脚本 (适用于青龙面板 / 本地定时任务)
支持会员成长值每日签到、每日自动答题领成长值, 以及当前 SVIP 等级与成长值进度查询。

环境变量说明:
1. BAIDU_NETDISK_COOKIE (必填, 同时兼容 BAIDU_COOKIE、BAIDUPAN_COOKIE、BAIDU_NETDISK_COOKIES)
   - 推荐使用配套 Surge 模块 scripts/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 单账号: 从浏览器 (pan.baidu.com) 或百度网盘 App 抓包复制完整 Cookie (必须包含 BDUSS)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 BAIDU_NETDISK_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "BDUSS=...; STOKEN=...", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
2. BAIDU_NETDISK_TASKS (可选)
   - 逗号分隔开启的任务模块, 默认 sign,question,info (签到、每日答题、等级成长值查询)
3. BAIDU_NETDISK_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
4. BAIDU_NETDISK_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
5. BAIDU_NETDISK_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「百度网盘每日签到」
"""

import importlib
import importlib.util
import json
import os
import re
import sys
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


class BaiduNetdiskCheckIn:
    SIGN_URL = "https://pan.baidu.com/rest/2.0/membership/level"
    QUESTION_URL = "https://pan.baidu.com/act/v2/membergrowv2/getdailyquestion"
    ANSWER_URL = "https://pan.baidu.com/act/v2/membergrowv2/answerquestion"
    USER_INFO_URL = "https://pan.baidu.com/rest/2.0/membership/user"
    DEFAULT_UA = (
        "Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    )
    LEVEL_THRESHOLDS = (
        (2, 1000),
        (3, 3000),
        (4, 7000),
        (5, 15000),
        (6, 27000),
        (7, 43000),
        (8, 56000),
        (9, 68000),
        (10, 100000),
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    AUTH_ERRNOS = (-6, 6, -2, 2, 110)
    AUTH_KEYWORDS = ("not login", "未登录", "请登录", "登录失效", "登录过期", "重新登录")
    DEFAULT_TASKS = ("sign", "question", "info")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, *, proxy="", name="", tasks=None, max_retries=DEFAULT_RETRIES):
        self.cookie_dict = self.parse_cookie(cookie)
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.tasks = set(tasks or self.DEFAULT_TASKS)
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.DEFAULT_UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": "https://pan.baidu.com/wap/svip/growth/task",
                "X-Requested-With": "XMLHttpRequest",
            }
        )
        for ck_k, ck_v in self.cookie_dict.items():
            self.session.cookies.set(ck_k, ck_v, domain=".baidu.com")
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
        kwargs.setdefault("verify", resolve_tls_verify("BAIDU_NETDISK_INSECURE_TLS"))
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
    def _is_auth_failed(cls, status_code, data):
        if status_code in (401, 403):
            return True
        if not isinstance(data, dict):
            return False
        for key in ("errno", "error_code"):
            val = data.get(key)
            if val is not None:
                try:
                    if int(val) in cls.AUTH_ERRNOS:
                        return True
                except (TypeError, ValueError):
                    pass
        msg = " ".join(str(data.get(k) or "") for k in ("error_msg", "show_msg", "errmsg", "msg")).lower()
        return any(kw in msg for kw in cls.AUTH_KEYWORDS)

    @staticmethod
    def _find_value(root, key):
        stack = [root]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if key in node and node[key] not in (None, ""):
                    return node[key]
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(node, list):
                for item in reversed(node):
                    if isinstance(item, (dict, list)):
                        stack.append(item)
        return None

    def _do_sign(self):
        resp, err = self._request(
            "GET",
            self.SIGN_URL,
            params={"app_id": "250528", "web": "5", "method": "signin"},
        )
        if err or resp is None:
            return f"请求失败 ({err})", False
        try:
            data = resp.json()
        except ValueError:
            return f"接口返回非 JSON (HTTP {resp.status_code})", False
        if self._is_auth_failed(resp.status_code, data):
            return "Cookie 已失效，请重新获取", True

        points = data.get("points")
        if points is not None:
            try:
                pts = int(points)
            except (TypeError, ValueError):
                pts = 0
            return (f"签到成功 (+{pts} 成长值)" if pts > 0 else "今日已签到"), False

        err_msg = str(data.get("error_msg") or data.get("errmsg") or "").strip()
        err_lower = err_msg.lower()
        if "signin not allow" in err_lower:
            msg = "今日已签到 (或当前账号暂不可签到)"
        elif any(kw in err_lower for kw in ("已签到", "重复", "already")):
            msg = f"今日已签到 ({err_msg})"
        else:
            msg = f"签到失败 ({err_msg or data.get('error_code') or '未知错误'})"
        return msg, False

    def _submit_daily_answer(self, ask_id, answer):
        ans_resp, ans_err = self._request(
            "GET",
            self.ANSWER_URL,
            params={"app_id": "250528", "web": "5", "ask_id": str(ask_id), "answer": str(answer)},
        )
        if ans_err or ans_resp is None:
            return f"提交答案失败 ({ans_err})", False
        try:
            ans_data = ans_resp.json()
        except ValueError:
            return f"答题接口返回非 JSON (HTTP {ans_resp.status_code})", False
        if self._is_auth_failed(ans_resp.status_code, ans_data):
            return "Cookie 已失效，请重新获取", True

        score = ans_data.get("score")
        show_msg = str(ans_data.get("show_msg") or ans_data.get("errmsg") or "").strip()
        if score and int(score) > 0:
            msg = f"答题成功 (+{score} 成长值)"
        elif any(kw in show_msg for kw in ("已答", "重复", "完成", "上限")):
            msg = f"今日已答题 ({show_msg})"
        elif ans_data.get("errno") == 0:
            msg = show_msg or "今日已答题"
        else:
            msg = f"答题未得分 ({show_msg or ans_data.get('errno')})"
        return msg, False

    def _do_daily_question(self):
        resp, err = self._request(
            "GET",
            self.QUESTION_URL,
            params={"app_id": "250528", "web": "5"},
        )
        if err or resp is None:
            return f"获取题目失败 ({err})", False
        try:
            data = resp.json()
        except ValueError:
            return f"题目接口返回非 JSON (HTTP {resp.status_code})", False
        if self._is_auth_failed(resp.status_code, data):
            return "Cookie 已失效，请重新获取", True

        ask_id = self._find_value(data, "ask_id")
        answer = self._find_value(data, "answer")
        if not ask_id or answer in (None, ""):
            msg = str(data.get("show_msg") or data.get("errmsg") or "").strip()
            return msg or "今日暂无可答题目或已完成", False
        return self._submit_daily_answer(ask_id, answer)

    def _query_user_info(self):
        resp, err = self._request(
            "GET",
            self.USER_INFO_URL,
            params={"app_id": "250528", "web": "5", "method": "query"},
        )
        if err or resp is None or resp.status_code != 200:
            return None
        try:
            data = resp.json()
        except ValueError:
            return None
        if self._is_auth_failed(resp.status_code, data):
            return None

        level = self._find_value(data, "current_level")
        value = self._find_value(data, "current_value")
        if level is None and value is None:
            return None

        level_int = int(level) if level is not None else None
        value_int = int(value) if value is not None else None
        level_text = f"SVIP{level_int}" if level_int is not None else ""
        val_text = f"成长值 {value_int}" if value_int is not None else ""

        next_gap = ""
        if level_int is not None and value_int is not None:
            target = dict(self.LEVEL_THRESHOLDS).get(level_int + 1)
            if target is not None and target > value_int:
                next_gap = f"距 SVIP{level_int + 1} 还差 {target - value_int}"
            elif level_int >= 10:
                next_gap = "已满级"
        parts = [p for p in (level_text, val_text, next_gap) if p]
        return " | ".join(parts)

    def run(self):
        if not self.cookie_dict:
            return "签到结果: 未配置有效 Cookie"
        if not any(k.upper() == "BDUSS" for k in self.cookie_dict):
            return "签到结果: Cookie 缺少 BDUSS，请重新抓取"

        rows = []
        if self.name:
            rows.append(("账号", self.name))

        auth_expired = False
        if "sign" in self.tasks:
            sign_msg, auth_expired = self._do_sign()
            rows.append(("每日签到", sign_msg))

        if not auth_expired and "question" in self.tasks:
            qa_msg, auth_expired = self._do_daily_question()
            rows.append(("每日答题", qa_msg))

        if not auth_expired and "info" in self.tasks:
            info_msg = self._query_user_info()
            if info_msg:
                rows.append(("会员成长", info_msg))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _split_raw_accounts(raw_text):
    items = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "&" in line and "=" in line:
            parts = [p.strip() for p in line.split("&") if p.strip()]
            if all(("=" in p and ("BDUSS=" in p or "bduss=" in p.lower())) for p in parts):
                items.extend(parts)
                continue
        items.append(line)
    return items


def load_accounts():
    raw = (
        os.getenv("BAIDU_NETDISK_COOKIE")
        or os.getenv("BAIDU_COOKIE")
        or os.getenv("BAIDUPAN_COOKIE")
        or os.getenv("BAIDU_NETDISK_COOKIES")
        or ""
    ).strip()
    default_proxy = (os.getenv("BAIDU_NETDISK_PROXY") or "").strip()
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
                        accounts.append({"cookie": item.strip(), "proxy": default_proxy, "name": ""})
                    elif isinstance(item, dict) and item.get("cookie"):
                        accounts.append(
                            {
                                "cookie": str(item["cookie"]).strip(),
                                "proxy": str(item.get("proxy") or default_proxy).strip(),
                                "name": str(item.get("name") or "").strip(),
                            }
                        )
                return accounts
        except json.JSONDecodeError:
            pass

    return [{"cookie": item, "proxy": default_proxy, "name": ""} for item in _split_raw_accounts(raw)]


def main():
    title = (os.getenv("BAIDU_NETDISK_NOTIFY_TITLE") or "百度网盘每日签到").strip()
    raw_tasks = (os.getenv("BAIDU_NETDISK_TASKS") or "").strip()
    tasks = [t.strip().lower() for t in raw_tasks.split(",") if t.strip()] or list(BaiduNetdiskCheckIn.DEFAULT_TASKS)
    try:
        max_retries = max(
            0, int((os.getenv("BAIDU_NETDISK_RETRY") or str(BaiduNetdiskCheckIn.DEFAULT_RETRIES)).strip())
        )
    except ValueError:
        max_retries = BaiduNetdiskCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 BAIDU_NETDISK_COOKIE 环境变量，请先在青龙面板配置百度网盘 Cookie。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = BaiduNetdiskCheckIn(
            cookie=acc["cookie"],
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
            tasks=tasks,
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
