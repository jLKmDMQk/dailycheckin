#!/usr/bin/env python3
"""
new Env('龙湖每日签到');
cron: 0 5 0 * * *

独立版龙湖双通道 (App L0 签到+抽奖 + 微信小程序 C2 签到) 脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. LONGFOR_COOKIE (必填, 同时兼容 LONGFOR_AUTH / LHTJ_COOKIE / LONGFOR_COOKIES)
   - 推荐使用配套 Surge 抓包模块 scripts/surge_ql_cookie.sgmodule:
     在龙湖 App 点一次「日日签」抓 L0 通道、在微信小程序「龙湖天街」点一次「日日签」抓 C2 通道,
     自动合并为单条 JSON 推送写入 LONGFOR_COOKIE:
     [{"usertoken": "...", "dxrisk_token": "...", "mini": {"usertoken": "...", "channel": "C2", ...}}]
   - 向下兼容仅抓 App (L0) 或仅抓小程序 (C2) 的单通道配置, 缺失的通道自动跳过
   - JSON 可选字段: name (备注), proxy (单账号代理), sign_activity_no, lottery_activity_no, lottery_component_no
2. LONGFOR_TASKS (可选)
   - 逗号分隔启用任务, 默认 sign,lottery,mini_sign
   - sign: 龙湖 App (L0)「日日签」每日签到 (成长值 / 珑珠)
   - lottery: 龙湖 App (L0) 每日幸运抽奖 (领次数 -> 查剩余次数 -> 循环抽奖)
   - mini_sign: 龙湖天街微信小程序 (C2)「日日签」每日签到 (独立一份成长值 / 珑珠)
3. LONGFOR_SIGN_ACTIVITY_NO / LONGFOR_MINI_SIGN_ACTIVITY_NO / LONGFOR_LOTTERY_ACTIVITY_NO / LONGFOR_LOTTERY_COMPONENT_NO (可选)
   - 活动换期时可通过环境变量覆盖默认活动号 / 组件号 (JSON 内字段优先)
4. LONGFOR_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
5. LONGFOR_RETRY (可选)
   - 仅对网络异常或 429/5xx 重试, 默认 3 次 (遇到 8040012/8040013/8040016/862101 风控码绝不重试)
6. LONGFOR_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「龙湖每日签到」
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


class LongforCheckIn:
    HOST = "https://gw2c-hw-open.longfor.com"
    CLOCK_URL = f"{HOST}/lmarketing-task-api-mvc-prod/openapi/task/v1/signature/clock"
    LOTTERY_BASE = f"{HOST}/llt-gateway-prod/api/v1/activity"
    LOTTERY_SIGN_URL = f"{LOTTERY_BASE}/auth/lottery/sign"
    LOTTERY_CHANCE_URL = f"{LOTTERY_BASE}/auth/lottery/chance"
    LOTTERY_CLICK_URL = f"{LOTTERY_BASE}/auth/lottery/click"

    SIGN_GAIA_KEY = "c06753f1-3e68-437d-b592-b94656ea5517"
    LOTTERY_GAIA_KEY = "2f9e3889-91d9-4684-8ff5-24d881438eaf"
    DEFAULT_SIGN_ACTIVITY_NO = "11111111111736501868255956070000"
    DEFAULT_MINI_SIGN_ACTIVITY_NO = "11111111111686241863606037740000"
    DEFAULT_LOTTERY_ACTIVITY_NO = "AP26A052Q8CDQZMJ"
    DEFAULT_LOTTERY_COMPONENT_NO = "C311908N01I94VR9"

    DEFAULT_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    )
    DEFAULT_MINI_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.56(0x18003830) NetType/WIFI Language/zh_CN"
    )
    DEFAULT_TASKS = ("sign", "lottery", "mini_sign")
    VALID_TASKS = ("sign", "lottery", "mini_sign")
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    RISK_CODES = ("8040012", "8040013", "8040016", "862101")
    AUTH_CODES = ("801007", "822001")
    AUTH_KEYWORDS = ("未登录", "登录已过期", "登录失效", "重新登录", "请登录", "token失效", "token过期")
    ALREADY_SIGNED_KEYWORDS = ("已签", "不能重复", "今日已")
    REWARD_TYPE_PAIRS = ((20, "成长值"), (30, "珑珠"))

    MAX_DRAW = 10
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, auth, *, tasks=None, proxy="", max_retries=DEFAULT_RETRIES):
        self.auth = auth if isinstance(auth, dict) else {}
        self.usertoken = str(
            self.auth.get("usertoken") or self.auth.get("token") or self.auth.get("authtoken") or ""
        ).strip()
        self.dxrisk_token = str(self.auth.get("dxrisk_token") or "").strip()
        self.dxrisk_source = str(self.auth.get("dxrisk_source") or "2").strip()
        self.dxrisk_captcha_token = str(self.auth.get("dxrisk_captcha_token") or "undefined").strip()
        self.user_agent = str(self.auth.get("user_agent") or self.auth.get("ua") or self.DEFAULT_UA).strip()
        self.name = str(self.auth.get("name") or "").strip()
        self.sign_activity_no = str(
            self.auth.get("sign_activity_no") or os.getenv("LONGFOR_SIGN_ACTIVITY_NO") or self.DEFAULT_SIGN_ACTIVITY_NO
        ).strip()
        self.lottery_activity_no = str(
            self.auth.get("lottery_activity_no")
            or os.getenv("LONGFOR_LOTTERY_ACTIVITY_NO")
            or self.DEFAULT_LOTTERY_ACTIVITY_NO
        ).strip()
        self.lottery_component_no = str(
            self.auth.get("lottery_component_no")
            or os.getenv("LONGFOR_LOTTERY_COMPONENT_NO")
            or self.DEFAULT_LOTTERY_COMPONENT_NO
        ).strip()
        self.mini = self.auth.get("mini") if isinstance(self.auth.get("mini"), dict) else {}
        self.tasks = self._normalize_tasks(tasks)
        self.proxy = str(proxy or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = self._build_session(str(self.auth.get("cookie") or ""))
        self.mini_session = self._build_session(str(self.mini.get("cookie") or ""))

    def _build_session(self, raw_cookie):
        session = requests.Session()
        for ck_k, ck_v in self.parse_cookie(raw_cookie).items():
            session.cookies.set(ck_k, ck_v, domain=".longfor.com")
        if self.proxy:
            session.proxies.update({"http": self.proxy, "https": self.proxy})
        return session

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

    @classmethod
    def _is_auth_error(cls, data):
        if not isinstance(data, dict):
            return False
        code = str(data.get("code") or "")
        msg = str(data.get("message") or data.get("msg") or "")
        if code in cls.AUTH_CODES:
            return True
        return any(kw.lower() in msg.lower() for kw in cls.AUTH_KEYWORDS)

    @classmethod
    def _is_risk_error(cls, data):
        if not isinstance(data, dict):
            return False
        return str(data.get("code") or "") in cls.RISK_CODES

    def _sign_headers(self):
        return {
            "x-lf-usertoken": self.usertoken,
            "token": self.usertoken,
            "x-gaia-api-key": self.SIGN_GAIA_KEY,
            "x-lf-channel": "L0",
            "x-lf-bu-code": "L00602",
            "x-lf-dxrisk-source": self.dxrisk_source,
            "x-lf-dxrisk-token": self.dxrisk_token,
            "x-lf-dxrisk-captcha-token": self.dxrisk_captcha_token,
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Origin": "https://longzhu.longfor.com",
            "Referer": "https://longzhu.longfor.com/",
            "User-Agent": self.user_agent,
        }

    def _mini_sign_headers(self):
        mini_ut = str(self.mini.get("usertoken") or self.mini.get("x-lf-usertoken") or "").strip()
        mini_tok = str(self.mini.get("token") or mini_ut).strip()
        headers = {
            "x-lf-usertoken": mini_ut,
            "token": mini_tok,
            "x-gaia-api-key": str(
                self.mini.get("gaia_api_key") or self.mini.get("x-gaia-api-key") or self.SIGN_GAIA_KEY
            ).strip(),
            "x-lf-channel": str(self.mini.get("channel") or self.mini.get("x-lf-channel") or "C2").strip(),
            "x-lf-dxrisk-source": str(
                self.mini.get("dxrisk_source") or self.mini.get("x-lf-dxrisk-source") or "5"
            ).strip(),
            "x-lf-dxrisk-token": str(self.mini.get("dxrisk_token") or self.mini.get("x-lf-dxrisk-token") or "").strip(),
            "x-lf-dxrisk-captcha-token": str(
                self.mini.get("dxrisk_captcha_token") or self.mini.get("x-lf-dxrisk-captcha-token") or "undefined"
            ).strip(),
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Origin": str(self.mini.get("origin") or "https://longzhu.longfor.com").strip(),
            "Referer": str(self.mini.get("referer") or "https://longzhu.longfor.com/").strip(),
            "User-Agent": str(
                self.mini.get("user_agent") or self.mini.get("user-agent") or self.DEFAULT_MINI_UA
            ).strip(),
        }
        bu_code = str(self.mini.get("bu_code") or self.mini.get("x-lf-bu-code") or "").strip()
        if bu_code:
            headers["x-lf-bu-code"] = bu_code
        return headers

    def _lottery_headers(self, with_risk=True):
        headers = {
            "authtoken": self.usertoken,
            "x-gaia-api-key": self.LOTTERY_GAIA_KEY,
            "channel": "L0",
            "bucode": "L00602",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Origin": "https://llt.longfor.com",
            "Referer": "https://llt.longfor.com/",
            "User-Agent": self.user_agent,
        }
        if with_risk:
            headers["x-lf-dxrisk-source"] = self.dxrisk_source
            headers["x-lf-dxrisk-token"] = self.dxrisk_token
        return headers

    def _request_json(self, method, url, *, session=None, **kwargs):
        sess = session or self.session
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("LONGFOR_INSECURE_TLS"))
        kwargs.setdefault("allow_redirects", False)
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = sess.request(method, url, **kwargs)
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 30)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    sess.close()
                    time.sleep(delay)
                    continue
                try:
                    data = resp.json()
                except ValueError:
                    return None, f"非 JSON 响应 (HTTP {resp.status_code})"
                if isinstance(data, dict):
                    return data, ""
                return None, f"响应格式异常 (HTTP {resp.status_code})"
            except retryable as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    sess.close()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def _parse_clock_response(self, data, err, channel_label):
        if err:
            return "error", f"请求失败 ({err})"

        code = str(data.get("code") or "")
        msg = str(data.get("message") or data.get("msg") or "").strip()
        if code == "0000":
            reward_map = dict(self.REWARD_TYPE_PAIRS)
            rewards = (data.get("data") or {}).get("reward_info") or []
            parts = []
            for item in rewards:
                if not isinstance(item, dict):
                    continue
                rtype = reward_map.get(item.get("reward_type"), f"类型{item.get('reward_type')}")
                tag = "(连签)" if item.get("sign_type") == 20 else ""
                parts.append(f"+{item.get('reward_num', 0)}{rtype}{tag}")
            detail = " / ".join(parts) if parts else "已到账"
            return "ok", f"签到成功 ({detail})"
        if self._is_auth_error(data):
            return "auth", f"登录已失效，请重新在{channel_label}用 Surge 抓包 ({msg or code})"
        if self._is_risk_error(data):
            return "risk", f"触发顶象风控 [{code}]，请暂停脚本并去{channel_label}手动签到后重抓"
        if any(kw in msg for kw in self.ALREADY_SIGNED_KEYWORDS):
            return "ok", f"今日已签到 ({msg})"
        return "fail", f"失败 ([{code}] {msg or '未知错误'})"

    def do_sign(self):
        data, err = self._request_json(
            "POST",
            self.CLOCK_URL,
            headers=self._sign_headers(),
            json={"activity_no": self.sign_activity_no},
        )
        return self._parse_clock_response(data, err, "龙湖 App")

    def do_mini_sign(self):
        mini_ut = str(self.mini.get("usertoken") or self.mini.get("x-lf-usertoken") or "").strip()
        if not mini_ut:
            return "skip", "未抓取小程序 (C2) 凭据，跳过"
        mini_act = str(
            self.mini.get("sign_activity_no")
            or os.getenv("LONGFOR_MINI_SIGN_ACTIVITY_NO")
            or self.DEFAULT_MINI_SIGN_ACTIVITY_NO
        ).strip()
        data, err = self._request_json(
            "POST",
            self.CLOCK_URL,
            session=self.mini_session,
            headers=self._mini_sign_headers(),
            json={"activity_no": mini_act},
        )
        return self._parse_clock_response(data, err, "微信小程序")

    def _get_lottery_chance(self):
        data, err = self._request_json(
            "GET",
            self.LOTTERY_CHANCE_URL,
            headers=self._lottery_headers(with_risk=False),
            params={"component_no": self.lottery_component_no, "activity_no": self.lottery_activity_no},
        )
        if err or not data:
            return 0, err, False
        if self._is_auth_error(data):
            return 0, str(data.get("message") or "登录已过期"), True
        chance = (data.get("data") or {}).get("chance")
        try:
            return int(chance or 0), "", False
        except (TypeError, ValueError):
            return 0, "", False

    def do_lottery(self):
        payload = {"component_no": self.lottery_component_no, "activity_no": self.lottery_activity_no}
        sign_data, sign_err = self._request_json(
            "POST", self.LOTTERY_SIGN_URL, headers=self._lottery_headers(with_risk=True), json=payload
        )
        if sign_err:
            return f"领取次数失败 ({sign_err})"
        if self._is_auth_error(sign_data):
            return f"登录已失效 ({sign_data.get('message') or sign_data.get('code')})"
        if self._is_risk_error(sign_data):
            return f"触发顶象风控 [{sign_data.get('code')}]，请去 App 手动操作后重抓"

        chance, chance_err, is_auth = self._get_lottery_chance()
        if is_auth:
            return f"登录已失效 ({chance_err})"
        if chance <= 0:
            return f"今日无剩余抽奖次数 ({chance_err})" if chance_err else "今日无剩余抽奖次数"

        prizes = []
        stop_note = ""
        reward_map = dict(self.REWARD_TYPE_PAIRS)
        for _ in range(self.MAX_DRAW):
            if chance <= 0:
                break
            click_data, click_err = self._request_json(
                "POST",
                self.LOTTERY_CLICK_URL,
                headers=self._lottery_headers(with_risk=True),
                json={**payload, "batch_no": ""},
            )
            if click_err:
                stop_note = click_err
                break
            if self._is_auth_error(click_data):
                stop_note = "登录已失效"
                break
            if self._is_risk_error(click_data):
                stop_note = f"触发风控 [{click_data.get('code')}]"
                break
            if str(click_data.get("code") or "") == "0000" and isinstance(click_data.get("data"), dict):
                d = click_data["data"]
                pname = str(d.get("prize_name") or "未知奖品").strip()
                num = d.get("reward_num")
                unit = reward_map.get(d.get("reward_type"), "")
                prizes.append(f"{pname} +{num}{unit}" if num is not None and num != "" else pname)
            else:
                stop_note = str(click_data.get("message") or click_data.get("code") or "抽奖中止")
                break
            time.sleep(1.5)
            chance, _, _ = self._get_lottery_chance()

        if prizes:
            summary = f"抽奖 {len(prizes)} 次 ({'；'.join(prizes)})"
            outcome = f"{summary} [提示: {stop_note}]" if stop_note else summary
        else:
            outcome = f"抽奖失败 ({stop_note or '未中奖或已结束'})"
        return outcome

    def run(self):
        has_app = bool(self.usertoken)
        has_mini = bool(str(self.mini.get("usertoken") or self.mini.get("x-lf-usertoken") or "").strip())
        if not has_app and not has_mini:
            return "签到失败: 缺少 App(L0) 和小程序(C2) 凭据，请使用 Surge 抓包模块获取并写入 LONGFOR_COOKIE"

        rows = []
        if self.name:
            rows.append(("账号备注", self.name))

        app_blocked = False
        if "sign" in self.tasks:
            if has_app:
                status, sign_msg = self.do_sign()
                rows.append(("App签到(L0)", sign_msg))
                app_blocked = status in ("auth", "risk")
            else:
                rows.append(("App签到(L0)", "未抓取 App(L0) 凭据，跳过"))

        if "lottery" in self.tasks and has_app and not app_blocked:
            time.sleep(1)
            rows.append(("App幸运抽奖", self.do_lottery()))

        if "mini_sign" in self.tasks:
            if has_mini:
                if has_app:
                    time.sleep(1)
                _, mini_msg = self.do_mini_sign()
                rows.append(("小程序签到(C2)", mini_msg))
            elif not has_app:
                rows.append(("小程序签到(C2)", "未抓取小程序(C2) 凭据，跳过"))

        return "\n".join(f"{name}: {value}" for name, value in rows)


def parse_max_retries():
    raw = (os.getenv("LONGFOR_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return LongforCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (
        os.getenv("LONGFOR_COOKIE")
        or os.getenv("longfor_cookie")
        or os.getenv("LONGFOR_AUTH")
        or os.getenv("LHTJ_COOKIE")
        or os.getenv("LONGFOR_COOKIES")
        or ""
    ).strip()
    default_proxy = (os.getenv("LONGFOR_PROXY") or os.getenv("longfor_proxy") or "").strip()
    default_tasks = (os.getenv("LONGFOR_TASKS") or os.getenv("longfor_tasks") or "").strip()
    if not raw:
        return []

    def _normalize_item(item):
        if isinstance(item, dict):
            return {
                "auth": item,
                "proxy": str(item.get("proxy", "")).strip() or default_proxy,
                "tasks": item.get("tasks") or default_tasks,
            }
        text = str(item).strip()
        if not text:
            return None
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return _normalize_item(parsed)
            except json.JSONDecodeError:
                pass
        return {"auth": {"usertoken": text}, "proxy": default_proxy, "tasks": default_tasks}

    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("LONGFOR") or data.get("accounts") or [data]
        if isinstance(data, list):
            accounts = []
            for item in data:
                norm = _normalize_item(item)
                if norm and norm["auth"]:
                    accounts.append(norm)
            return accounts

    parts = raw.splitlines() if "\n" in raw else raw.split("&")
    accounts = []
    for part in parts:
        norm = _normalize_item(part)
        if norm and norm["auth"]:
            accounts.append(norm)
    return accounts


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 LONGFOR_COOKIE，请先在青龙面板环境变量中配置。")
        return

    max_retries = parse_max_retries()
    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = LongforCheckIn(
                acc["auth"],
                tasks=acc["tasks"],
                proxy=acc["proxy"],
                max_retries=max_retries,
            ).run()
        except Exception as exc:
            res = f"签到异常: {LongforCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("LONGFOR_NOTIFY_TITLE", "龙湖每日签到").strip() or "龙湖每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
