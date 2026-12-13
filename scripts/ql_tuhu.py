#!/usr/bin/env python3
"""
new Env('途虎养车每日签到');
cron: 0 5 0 * * *

独立版途虎养车 (tuhu.cn) 每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. TUHU_TOKEN (必填, 同时兼容 TUHU_COOKIE / TUHU_TOKENS)
   - 单账号: 从途虎养车 APP 或微信小程序抓包复制请求头中的 Authorization (Bearer 前缀可选)
   - 多账号方式 A (换行或 & 分隔): 每行一个 token, 或在青龙面板添加多条同名 TUHU_TOKEN
   - 多账号方式 B (JSON 数组):
     [{"token": "Bearer eyJ...", "proxy": "http://127.0.0.1:7890"}]
2. TUHU_CHANNEL (可选)
   - 签到渠道, 默认 app,WXAPP (App + 微信小程序自动双签, 无需单独配置)
3. TUHU_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
4. TUHU_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. TUHU_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「途虎养车每日签到」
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
import uuid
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



class TuhuCheckIn:
    PRIMARY_GATEWAY = "https://gateway.tuhu.cn/cl"
    FALLBACK_GATEWAY = "https://cl-gateway.tuhu.cn"
    EP_USER_INFO = "/cl-user-info-site/userAccount/getCurrentUserInfo"
    EP_SIGN_INFO = "/cl-common-api/api/member/getSignInInfo"
    EP_SIGN_SUBMIT = "/cl-common-api/api/dailyCheckIn/userCheckIn"

    OK_CODE = 10000
    AUTH_ERROR_CODES = (10024, 401, 40001)
    AUTH_ERROR_KEYWORDS = ("token无效", "未登录", "未授权", "失效", "过期", "鉴权", "userId不能为空")
    ALREADY_SIGNED_KEYWORDS = ("已签到", "已签", "重复", "已完成")

    APP_UA = "Tuhu/7.62.8 (iPhone; iOS 18.3; Scale/3.0)"
    WXAPP_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 "
        "MicroMessenger/7.0.20.1781(0x6700143B) NetType/WIFI MiniProgramEnv/Windows WindowsWechat/WMPF"
    )
    WXAPP_REFERER = "https://servicewechat.com/wx27d20205249c56a3/1319/page-frame.html"

    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3
    DEFAULT_CHANNELS = ("app", "WXAPP")

    def __init__(self, token, channels=None, proxy="", max_retries=DEFAULT_RETRIES):
        self.auth_header = self.normalize_token(token)
        self.channels = self._normalize_channels(channels)
        self.proxy = proxy
        self.max_retries = max(0, int(max_retries))
        self.distinct_id = str(uuid.uuid4())
        self.device_id = f"{int(time.time() * 1000)}-{random.randint(1000000, 9999999)}-0f6cb850fc64da-24853921"
        self.fingerprint = f"sMPVY{int(time.time())}QPV2wLVhl8f"

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def normalize_token(raw_token):
        if not raw_token:
            return ""
        text = str(raw_token).strip()
        text = re.sub(r"^authorization\s*:\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"[\r\n]+", "", text).strip()
        if not text:
            return ""
        if re.match(r"^bearer\s+", text, flags=re.IGNORECASE):
            token_val = re.sub(r"^bearer\s+", "", text, flags=re.IGNORECASE).strip()
            return f"Bearer {token_val}" if token_val else ""
        return f"Bearer {text}"

    @classmethod
    def _normalize_channels(cls, channels):
        if not channels:
            return cls.DEFAULT_CHANNELS
        if isinstance(channels, str):
            raw_items = re.split(r"[,;\s]+", channels.strip())
        else:
            raw_items = list(channels)
        result = []
        for item in raw_items:
            val = str(item).strip()
            if not val:
                continue
            normalized = "WXAPP" if val.lower() == "wxapp" else "app" if val.lower() == "app" else val
            if normalized not in result:
                result.append(normalized)
        return tuple(result) if result else cls.DEFAULT_CHANNELS

    @staticmethod
    def _to_int(value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _mask_mobile(mobile):
        text = str(mobile or "").strip()
        if len(text) == 11 and text.isdigit():
            return f"{text[:3]}****{text[-4:]}"
        return text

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

    def _build_headers(self, gateway_url, channel="app"):
        is_wxapp = channel.upper() == "WXAPP" or gateway_url == self.FALLBACK_GATEWAY
        headers = {
            "Authorization": self.auth_header,
            "authType": "oauth",
            "Content-Type": "application/json",
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "neederrorcode": "true",
        }
        if is_wxapp:
            headers.update(
                {
                    "User-Agent": self.WXAPP_UA,
                    "Referer": self.WXAPP_REFERER,
                    "channel": "wechat-miniprogram",
                    "api_level": "2",
                    "vehicleClass": "CAR",
                    "version": "7.62.8",
                    "xweb_xhr": "1",
                    "distinct_id": self.distinct_id,
                    "deviceId": self.device_id,
                    "fingerprint": self.fingerprint,
                    "currentPage": "memberMallPackage/pages/pointCenter/pointCenter",
                }
            )
        else:
            headers["User-Agent"] = self.APP_UA
        return headers

    def _request_once(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("TUHU_INSECURE_TLS"))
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
    def _is_waf_blocked(cls, response):
        if response.status_code in (403, 521):
            return True
        text = response.text[:500]
        return "blocked by WAF" in text or "infosec@tuhu.cn" in text

    @classmethod
    def _is_auth_failure(cls, status_code, data=None, raw_text=""):
        if status_code == 401:
            return True
        if isinstance(data, dict):
            code = data.get("code")
            if code in cls.AUTH_ERROR_CODES:
                return True
            msg = str(data.get("message") or data.get("msg") or "")
            if any(kw.lower() in msg.lower() for kw in cls.AUTH_ERROR_KEYWORDS):
                return True
        return any(kw.lower() in str(raw_text).lower() for kw in cls.AUTH_ERROR_KEYWORDS)

    def _api_post(self, endpoint, payload, channel="app"):
        gateways = (self.PRIMARY_GATEWAY, self.FALLBACK_GATEWAY)
        last_error = ""
        for gw in gateways:
            url = f"{gw}{endpoint}"
            headers = self._build_headers(gw, channel=channel)
            try:
                resp = self._request_once("POST", url, headers=headers, json=payload)
            except Exception as exc:
                last_error = self._format_error(exc, self.max_retries)
                continue

            if self._is_waf_blocked(resp):
                last_error = f"触发途虎 WAF 拦截 (HTTP {resp.status_code})，请确认使用国内网络或配置 TUHU_PROXY"
                continue

            raw_text = resp.text.strip()
            try:
                data = resp.json()
            except ValueError:
                data = None

            if self._is_auth_failure(resp.status_code, data, raw_text):
                return None, "Token 无效或已过期，请重新抓包获取 Authorization", True

            if isinstance(data, dict):
                return data, "", False

            last_error = f"接口响应异常 (HTTP {resp.status_code}): {raw_text[:100] or '空响应'}"

        return None, last_error or "请求途虎接口失败", False

    def fetch_user_info(self):
        data, err, is_auth = self._api_post(self.EP_USER_INFO, {})
        if is_auth:
            return "", "", err, True
        if not data or data.get("code") != self.OK_CODE:
            return "", "", err or str((data or {}).get("message") or ""), False
        info = data.get("data") or {}
        nickname = str(info.get("nickName") or info.get("userName") or "").strip()
        mobile = self._mask_mobile(info.get("mobile"))
        return nickname, mobile, "", False

    @staticmethod
    def _to_optional_int(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def get_sign_info(self, channel):
        data, err, is_auth = self._api_post(self.EP_SIGN_INFO, {"channel": channel}, channel=channel)
        if is_auth:
            return None, err, True
        if not data:
            return None, err, False
        if data.get("code") != self.OK_CODE:
            msg = str(data.get("message") or data.get("msg") or f"code={data.get('code')}").strip()
            return None, msg, False
        info = data.get("data") or {}
        return (
            {
                "signed": bool(info.get("signInStatus", False)),
                "integral": self._to_int(info.get("userIntegral"), 0),
                "cycle_days": self._to_optional_int(info.get("continuousDays")),
                "total_days": self._to_optional_int(info.get("totalContinuousDays")),
            },
            "",
            False,
        )

    def submit_sign(self, channel):
        data, err, is_auth = self._api_post(self.EP_SIGN_SUBMIT, {"channel": channel}, channel=channel)
        if is_auth:
            return False, err, 0, None, None, True
        if not data:
            return False, err, 0, None, None, False
        if data.get("code") == self.OK_CODE:
            result = data.get("data") or {}
            reward = self._to_int(result.get("rewardIntegral"), 0)
            cycle_days = self._to_optional_int(result.get("continuousDays"))
            total_days = self._to_optional_int(result.get("totalContinuousDays"))
            return True, "签到成功", reward, cycle_days, total_days, False
        msg = str(data.get("message") or data.get("msg") or f"签到失败 (code={data.get('code')})").strip()
        if any(kw in msg for kw in self.ALREADY_SIGNED_KEYWORDS):
            return True, "今日已签到", 0, None, None, False
        return False, msg, 0, None, None, False

    @staticmethod
    def _format_streak(total_days, cycle_days):
        if total_days is not None and cycle_days is not None:
            return f"累计连续 {total_days} 天 (本轮 {cycle_days}/7 天)"
        if total_days is not None:
            return f"累计连续 {total_days} 天"
        if cycle_days is not None:
            return f"本轮 {cycle_days}/7 天"
        return ""

    def run_channel(self, channel):
        info, info_err, is_auth = self.get_sign_info(channel)
        if is_auth:
            return {
                "ok": False,
                "auth_error": True,
                "msg": info_err,
                "integral": None,
                "cycle_days": None,
                "total_days": None,
            }

        before_integral = info["integral"] if info else None
        cycle_days = info.get("cycle_days") if info else None
        total_days = info.get("total_days") if info else None

        if info and info["signed"]:
            return {
                "ok": True,
                "auth_error": False,
                "msg": "今日已签到",
                "integral": before_integral,
                "cycle_days": cycle_days,
                "total_days": total_days,
            }

        ok, sign_msg, reward, sign_cycle_days, sign_total_days, is_auth = self.submit_sign(channel)
        if is_auth:
            return {
                "ok": False,
                "auth_error": True,
                "msg": sign_msg,
                "integral": before_integral,
                "cycle_days": cycle_days,
                "total_days": total_days,
            }

        if sign_cycle_days is not None:
            cycle_days = sign_cycle_days
        if sign_total_days is not None:
            total_days = sign_total_days
        after_integral = before_integral
        if ok:
            time.sleep(1)
            after_info, _, _ = self.get_sign_info(channel)
            if after_info:
                after_integral = after_info["integral"]
                if after_info.get("cycle_days") is not None:
                    cycle_days = after_info["cycle_days"]
                if after_info.get("total_days") is not None:
                    total_days = after_info["total_days"]
                if reward == 0 and before_integral is not None and after_integral > before_integral:
                    reward = after_integral - before_integral
            if sign_msg == "签到成功" and reward > 0:
                sign_msg = f"签到成功 (+{reward} 积分)"
        elif info_err and sign_msg != info_err:
            sign_msg = f"{sign_msg} (状态查询: {info_err})"

        return {
            "ok": ok,
            "auth_error": False,
            "msg": sign_msg,
            "integral": after_integral,
            "cycle_days": cycle_days,
            "total_days": total_days,
        }

    def run(self):
        if not self.auth_header:
            return "签到失败: TUHU_TOKEN 为空或格式无效"

        rows = []
        nickname, mobile, user_err, is_auth = self.fetch_user_info()
        if is_auth:
            return f"签到失败: {user_err}"

        if nickname:
            display_user = f"{nickname} ({mobile})" if mobile else nickname
            rows.append(("账号昵称", display_user))
        elif mobile:
            rows.append(("账号手机", mobile))

        latest_integral = None
        channel_streaks = []
        for idx, channel in enumerate(self.channels):
            if idx > 0:
                time.sleep(1)
            res = self.run_channel(channel)
            if res["auth_error"]:
                return f"签到失败: {res['msg']}"
            label = "签到结果" if len(self.channels) == 1 else f"签到结果({channel})"
            rows.append((label, res["msg"]))
            streak_text = self._format_streak(res["total_days"], res["cycle_days"])
            if streak_text:
                channel_streaks.append((channel, streak_text))
            if res["integral"] is not None:
                latest_integral = res["integral"]

        if channel_streaks:
            unique_texts = {text for _, text in channel_streaks}
            if len(unique_texts) == 1:
                rows.append(("连续签到", channel_streaks[0][1]))
            else:
                rows.append(("连续签到", " | ".join(f"{ch}: {text}" for ch, text in channel_streaks)))
        if latest_integral is not None:
            cash = latest_integral / 100
            rows.append(("当前积分", f"{latest_integral} 分 (约可抵现 {cash:.2f} 元)"))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("TUHU_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return TuhuCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("TUHU_TOKEN") or os.getenv("tuhu_token") or os.getenv("TUHU_TOKENS") or os.getenv("TUHU_COOKIE") or ""
    ).strip()
    default_proxy = (os.getenv("TUHU_PROXY") or os.getenv("tuhu_proxy") or "").strip()
    default_channels = (os.getenv("TUHU_CHANNEL") or os.getenv("TUHU_CHANNELS") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("TUHU") or data.get("accounts") or [data]
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    token = str(item.get("token") or item.get("authorization") or item.get("cookie") or "").strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    channel = default_channels
                else:
                    token = str(item).strip()
                    proxy = default_proxy
                    channel = default_channels
                if token:
                    accounts.append({"token": token, "proxy": proxy, "channel": channel})
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    for part in parts:
        token = part.strip()
        if token:
            accounts.append({"token": token, "proxy": default_proxy, "channel": default_channels})
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 TUHU_TOKEN，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = TuhuCheckIn(
                token=acc["token"],
                channels=acc["channel"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {TuhuCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("TUHU_NOTIFY_TITLE", "途虎养车每日签到").strip() or "途虎养车每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
