#!/usr/bin/env python3
"""
new Env('夸克网盘每日签到');
cron: 0 5 0 * * *

独立版夸克网盘每日签到脚本 (适用于青龙面板 / 本地定时任务)
每日自动签到领取永久容量空间, 并查询当前签到进度与网盘容量信息。

环境变量说明:
1. QUARK_COOKIE (必填, 同时兼容 QUARK_COOKIES、COOKIE_QUARK)
   - 推荐使用配套 Surge 模块 scripts/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 单账号: 从浏览器 (pan.quark.cn) Network 请求头复制完整 Cookie (需含 __pus 或 __puus)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 QUARK_COOKIE
   - 多账号方式 B (JSON 数组):
     [{"cookie": "__pus=...; __puus=...", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
2. QUARK_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
3. QUARK_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
4. QUARK_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「夸克网盘每日签到」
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


def format_bytes(num_bytes):
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit in ("B", "KB"):
                return f"{round(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


class QuarkCheckIn:
    ACCOUNT_INFO_URL = "https://pan.quark.cn/account/info"
    GROWTH_INFO_URL = "https://drive-m.quark.cn/1/clouddrive/capacity/growth/info"
    GROWTH_SIGN_URL = "https://drive-m.quark.cn/1/clouddrive/capacity/growth/sign"
    DEFAULT_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    AUTH_KEYWORDS = ("未登录", "请登录", "登录失效", "登录过期", "not login", "unauthorized", "invalid cookie")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, cookie="", *, kps="", sign="", vcode="", proxy="", name="", max_retries=DEFAULT_RETRIES):
        self.cookie_dict = self.parse_cookie(cookie)
        self.kps = (kps or self.cookie_dict.get("kps") or "").strip()
        self.sign = (sign or self.cookie_dict.get("sign") or "").strip()
        self.vcode = (vcode or self.cookie_dict.get("vcode") or "").strip()
        self.use_app_mode = bool(self.kps and self.sign and self.vcode)
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.DEFAULT_UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Origin": "https://pan.quark.cn",
                "Referer": "https://pan.quark.cn/",
            }
        )
        for ck_k, ck_v in self.cookie_dict.items():
            if ck_k.lower() not in ("kps", "sign", "vcode", "url", "user"):
                self.session.cookies.set(ck_k, ck_v, domain=".quark.cn")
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
        kwargs.setdefault("verify", resolve_tls_verify("QUARK_INSECURE_TLS"))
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
    def _is_auth_error(cls, status_code, payload):
        if status_code in (401, 403):
            return True
        if not isinstance(payload, dict):
            return False
        code = payload.get("code")
        if code in (41001, 401, "41001", "401"):
            return True
        msg = str(payload.get("message") or payload.get("msg") or "").lower()
        return any(kw in msg for kw in cls.AUTH_KEYWORDS)

    def _growth_params(self):
        if self.use_app_mode:
            return {
                "pr": "ucpro",
                "fr": "android",
                "kps": self.kps,
                "sign": self.sign,
                "vcode": self.vcode,
            }
        return {"pr": "ucpro", "fr": "pc", "uc_param_str": ""}

    def _get_account_info(self):
        resp, err = self._request("GET", self.ACCOUNT_INFO_URL, params={"fr": "pc", "platform": "pc"})
        if err or resp is None:
            return None, err
        try:
            payload = resp.json()
        except ValueError:
            return None, f"账号接口返回非 JSON (HTTP {resp.status_code})"
        if self._is_auth_error(resp.status_code, payload):
            return None, "AUTH_EXPIRED"
        data = payload.get("data")
        if isinstance(data, dict) and data.get("nickname"):
            return data, ""
        if not data:
            return None, "AUTH_EXPIRED"
        return data, ""

    def _get_growth_info(self):
        resp, err = self._request("GET", self.GROWTH_INFO_URL, params=self._growth_params())
        if err or resp is None:
            return None, err
        try:
            payload = resp.json()
        except ValueError:
            return None, f"签到状态接口返回非 JSON (HTTP {resp.status_code})"
        if self._is_auth_error(resp.status_code, payload):
            return None, "AUTH_EXPIRED"
        data = payload.get("data")
        if isinstance(data, dict):
            return data, ""
        msg = str(payload.get("message") or payload.get("msg") or f"HTTP {resp.status_code}").strip()
        return None, msg

    def _do_sign(self):
        resp, err = self._request(
            "POST",
            self.GROWTH_SIGN_URL,
            params=self._growth_params(),
            json={"sign_cyclic": True},
        )
        if err or resp is None:
            return None, err
        try:
            payload = resp.json()
        except ValueError:
            return None, f"签到接口返回非 JSON (HTTP {resp.status_code})"
        if self._is_auth_error(resp.status_code, payload):
            return None, "AUTH_EXPIRED"
        if payload.get("status") == 200 or payload.get("code") in (0, "0", None):
            data = payload.get("data")
            if isinstance(data, dict):
                return data, ""
        msg = str(payload.get("message") or payload.get("msg") or f"code={payload.get('code')}").strip()
        return None, msg

    def _handle_sign(self, growth, rows):
        cap_sign = growth.get("cap_sign") if isinstance(growth.get("cap_sign"), dict) else {}
        if growth.get("88VIP"):
            rows.append(("会员身份", "88VIP"))

        if cap_sign.get("sign_daily"):
            reward_bytes = cap_sign.get("sign_daily_reward") or 0
            reward_text = format_bytes(reward_bytes) if reward_bytes else ""
            rows.append(("签到结果", f"今日已签到{f' (+{reward_text})' if reward_text else ''}"))
            progress = cap_sign.get("sign_progress")
            target = cap_sign.get("sign_target")
            if progress is not None and target:
                rows.append(("连签进度", f"{progress}/{target} 天"))
            return True

        sign_data, s_err = self._do_sign()
        if s_err == "AUTH_EXPIRED":
            rows.append(("签到结果", "凭证已失效，请重新获取"))
            return False
        if s_err or not isinstance(sign_data, dict):
            rows.append(("签到结果", f"签到失败 ({s_err or '未知错误'})"))
            return False

        reward_bytes = sign_data.get("sign_daily_reward") or 0
        reward_text = format_bytes(reward_bytes) if reward_bytes else ""
        rows.append(("签到结果", f"签到成功{f' (+{reward_text})' if reward_text else ''}"))
        progress = (cap_sign.get("sign_progress") or 0) + 1
        target = cap_sign.get("sign_target")
        if target:
            rows.append(("连签进度", f"{progress}/{target} 天"))
        return True

    def run(self):
        rows = []
        has_web_cookie = any(k.lower() in ("__pus", "__puus") for k in self.cookie_dict)
        if not self.use_app_mode and not self.cookie_dict:
            return "签到结果: 未配置有效夸克凭证 (App kps/sign/vcode 或网页 Cookie)"

        if has_web_cookie:
            account, acc_err = self._get_account_info()
            if acc_err == "AUTH_EXPIRED" and not self.use_app_mode:
                return "\n".join(f"{k}: {v}" for k, v in [*rows, ("签到结果", "Cookie 已失效，请重新获取")])
            nickname = (account or {}).get("nickname") or self.name
            if nickname:
                rows.append(("账号", str(nickname)))
        elif self.name:
            rows.append(("账号", self.name))

        growth, g_err = self._get_growth_info()
        if g_err == "AUTH_EXPIRED":
            rows.append(("签到结果", "凭证已失效，请重新获取"))
        elif g_err or not isinstance(growth, dict):
            rows.append(("签到结果", f"查询签到状态失败 ({g_err or '未知错误'})"))
        elif self._handle_sign(growth, rows):
            cap_comp = growth.get("cap_composition") if isinstance(growth.get("cap_composition"), dict) else {}
            if cap_comp.get("sign_reward"):
                rows.append(("签到累计空间", format_bytes(cap_comp["sign_reward"])))
            total_cap = growth.get("total_capacity")
            use_cap = growth.get("use_capacity")
            if total_cap:
                cap_str = format_bytes(total_cap)
                if use_cap is not None:
                    cap_str = f"已用 {format_bytes(use_cap)} / 总计 {cap_str}"
                rows.append(("网盘容量", cap_str))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _extract_app_params_from_text(text):
    out = {"kps": "", "sign": "", "vcode": "", "name": ""}
    for key in ("kps", "sign", "vcode"):
        m = re.search(rf"(?:[?&]|^|;\s*){key}=([^;&\s]+)", text)
        if m:
            out[key] = m.group(1).strip()
    user_m = re.search(r"(?:^|;\s*)user=([^;\s]+)", text)
    if user_m:
        out["name"] = user_m.group(1).strip()
    return out


def _split_raw_accounts(raw_text):
    items = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "&&" in line:
            items.extend(p.strip() for p in line.split("&&") if p.strip())
            continue
        if "&" in line and not re.search(r"[?&][^=]+=", line) and "=" in line:
            parts = [p.strip() for p in line.split("&") if p.strip()]
            if all(("=" in p and ";" in p) for p in parts):
                items.extend(parts)
                continue
        items.append(line)
    return items


def load_accounts():
    raw = (os.getenv("QUARK_COOKIE") or os.getenv("QUARK_COOKIES") or os.getenv("COOKIE_QUARK") or "").strip()
    default_proxy = (os.getenv("QUARK_PROXY") or "").strip()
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
                        p = _extract_app_params_from_text(item.strip())
                        accounts.append(
                            {
                                "cookie": item.strip(),
                                "kps": p["kps"],
                                "sign": p["sign"],
                                "vcode": p["vcode"],
                                "proxy": default_proxy,
                                "name": p["name"],
                            }
                        )
                    elif isinstance(item, dict) and (
                        item.get("cookie") or (item.get("kps") and item.get("sign") and item.get("vcode"))
                    ):
                        accounts.append(
                            {
                                "cookie": str(item.get("cookie") or "").strip(),
                                "kps": str(item.get("kps") or "").strip(),
                                "sign": str(item.get("sign") or "").strip(),
                                "vcode": str(item.get("vcode") or "").strip(),
                                "proxy": str(item.get("proxy") or default_proxy).strip(),
                                "name": str(item.get("name") or item.get("user") or "").strip(),
                            }
                        )
                return accounts
        except json.JSONDecodeError:
            pass

    accounts = []
    for item in _split_raw_accounts(raw):
        p = _extract_app_params_from_text(item)
        accounts.append(
            {
                "cookie": item,
                "kps": p["kps"],
                "sign": p["sign"],
                "vcode": p["vcode"],
                "proxy": default_proxy,
                "name": p["name"],
            }
        )
    return accounts


def main():
    title = (os.getenv("QUARK_NOTIFY_TITLE") or "夸克网盘每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("QUARK_RETRY") or str(QuarkCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = QuarkCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 QUARK_COOKIE 环境变量，请先在青龙面板配置夸克网盘凭证。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = QuarkCheckIn(
            cookie=acc.get("cookie", ""),
            kps=acc.get("kps", ""),
            sign=acc.get("sign", ""),
            vcode=acc.get("vcode", ""),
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
