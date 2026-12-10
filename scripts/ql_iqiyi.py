#!/usr/bin/env python3
"""
new Env('爱奇艺每日签到');
cron: 0 5 0 * * *

独立版爱奇艺每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. IQIYI_COOKIE (必填)
   - 单账号: 从浏览器开发者工具 Network 请求头中复制完整 cookie 字符串 (需含 P00001, 建议含 P00002/P00003/__dfp/QC005; 缺少 P00002/P00003 时会自动通过 Passport 接口补全)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 IQIYI_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "P00001=...; P00002=...; P00003=...", "proxy": "http://127.0.0.1:7890"}]
2. IQIYI_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. IQIYI_TASKS (可选)
   - 逗号分隔启用任务列表, 默认启用全部有效任务: lottery,shake,platinum,redpacket
   - lottery: 常规抽奖 | shake: 每天摇一摇 (严格仅免费单抽, 不扣积分) | platinum: 白金抽奖 | redpacket: V5+ 每月等级权益红包 (纯官方发包 + 自领/多账号本地互领)
   - 旧配置中若仍包含已官方下线任务名 (sign/score/v7) 将自动忽略, 不会报错
4. IQIYI_RED_NOS (可选)
   - 逗号或换行分隔的额外等级权益红包码, 配合 redpacket 任务本地领取
5. IQIYI_SHAKE_ACT_CODE / IQIYI_SHAKE_TIMES_ACT_CODE / IQIYI_PLATINUM_ACT_CODE (可选)
   - 活动换期时覆盖默认的摇一摇或白金抽奖 actCode
6. IQIYI_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
7. IQIYI_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「爱奇艺每日签到」
"""

import importlib.util
import json
import os
import re
import sys
import time
from urllib.parse import unquote, urlparse
from uuid import uuid4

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


class IqiyiCheckIn:
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    VIP_GROWTH_URL = "https://serv.vip.iqiyi.com/vipgrowth/query.action"
    PASSPORT_INFO_URL = "https://passport.iqiyi.com/apis/user/info.action"
    DRAW_URL = "https://iface2.iqiyi.com/aggregate/3.0/lottery_activity"
    SHAKE_URL = "https://act.vip.iqiyi.com/shake-api/lottery"
    LOTTO_GIVE_TIMES_URL = "https://pcell.iqiyi.com/lotto/giveTimes"
    LOTTO_QUERY_TIMES_URL = "https://pcell.iqiyi.com/lotto/queryTimes"
    LOTTO_LOTTERY_URL = "https://pcell.iqiyi.com/lotto/lottery"
    RED_GEN_URL = "https://act.vip.iqiyi.com/level-right/red/gen"
    RED_STATUS_URL = "https://act.vip.iqiyi.com/level-right/red/status"
    RED_QUERY_URL = "https://act.vip.iqiyi.com/bonus/query/queryRed"
    RED_GRAB_URL = "https://act.vip.iqiyi.com/bonus/api/grabRed"

    DEFAULT_SHAKE_ACT_CODE = "aUqx9wyeclK33O2r"
    DEFAULT_SHAKE_TIMES_ACT_CODE = "ac0d971f7c0225b1"
    DEFAULT_PLATINUM_ACT_CODE = "bcf9d354bc9f677c"
    RED_FV = "b75a9b2a7d208020"

    DEFAULT_TASKS = ("lottery", "shake", "platinum", "redpacket")
    ALL_TASKS = ("lottery", "shake", "platinum", "redpacket")
    AUTH_ERROR_CODES = ("Q00304", "Q00309", "A00401", "A0003")
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    def __init__(self, cookie, proxy="", enabled_tasks=None, max_retries=DEFAULT_RETRIES):
        self.cookie_str = cookie
        self.proxy = proxy
        self.enabled_tasks = set(enabled_tasks) if enabled_tasks is not None else set(self.DEFAULT_TASKS)
        self.max_retries = max(0, int(max_retries))

        parsed = self.parse_cookie(cookie)
        self.p00001 = parsed.get("P00001", "")
        self.p00002 = parsed.get("P00002", "")
        self.p00003 = parsed.get("P00003") or parsed.get("P00010", "")
        self.dfp = (parsed.get("__dfp") or parsed.get("dfp", "")).split("@")[0]
        self.qyid = parsed.get("QC005") or parsed.get("__uuid") or uuid4().hex

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.USER_AGENT})
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        cookies = {}
        for raw_item in re.split(r"[;\r\n]+", raw):
            item = raw_item.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 4 and value.startswith('\\"') and value.endswith('\\"'):
                value = value[2:-2]
            elif len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key:
                cookies[key] = value
        return cookies

    @staticmethod
    def _mask_username(name):
        if not name:
            return "未获取"
        text = str(name).strip()
        if len(text) >= 7:
            return f"{text[:3]}****{text[7:]}"
        if len(text) >= 3:
            return f"{text[0]}***{text[-1]}"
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

    @staticmethod
    def _parse_int(value):
        if isinstance(value, bool):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _parse_vip_level(vip_info, passport_info=None):
        if isinstance(vip_info, dict):
            if vip_info.get("deadline") == "非 VIP 用户":
                return 0
            raw_level = str(vip_info.get("level", "")).strip()
            match = re.search(r"\d+", raw_level)
            if match:
                return int(match.group(0))
            return 0
        if isinstance(passport_info, dict) and passport_info.get("vip_level") is not None:
            raw_level = str(passport_info.get("vip_level", "")).strip()
            match = re.search(r"\d+", raw_level)
            if match:
                return int(match.group(0))
        return None

    @classmethod
    def parse_user_identity(cls, p00002):
        if not p00002:
            return "未获取 (缺少 P00002)", "未获取 (缺少 P00002)"
        try:
            user_info = json.loads(unquote(p00002, encoding="utf-8"))
            user_name = cls._mask_username(user_info.get("user_name", ""))
            nickname = user_info.get("nickname") or "未获取"
            return user_name, nickname
        except Exception:
            return "解析失败 (请检查 P00002)", "解析失败 (请检查 P00002)"

    def _iqiyi_headers(self, url, referer=None, include_cookie=True):
        headers = {}
        if referer:
            headers["Referer"] = referer
        host = (urlparse(url).hostname or "").lower()
        if include_cookie and self.p00001 and (host == "iqiyi.com" or host.endswith(".iqiyi.com")):
            parts = [f"P00001={self.p00001}"]
            if self.p00003:
                parts.append(f"P00003={self.p00003}")
            if self.qyid:
                parts.append(f"QC005={self.qyid}")
            if self.dfp:
                parts.append(f"__dfp={self.dfp}")
            headers["Cookie"] = "; ".join(parts)
        return headers

    def _request_json(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("IQIYI_INSECURE_TLS"))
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
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict):
                    raise ValueError("unexpected json payload")
                return payload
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

    def query_vip_info(self):
        try:
            res = self._request_json("GET", self.VIP_GROWTH_URL, params={"P00001": self.p00001})
        except Exception as exc:
            return None, self._format_error(exc, self.max_retries), False
        code = str(res.get("code", ""))
        if code == "A00000":
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            return (
                {
                    "level": data.get("level", 0),
                    "growthvalue": data.get("growthvalue", 0),
                    "distance": data.get("distance", 0),
                    "deadline": data.get("deadline") or "非 VIP 用户",
                    "today_growth": data.get("todayGrowthValue", 0),
                },
                None,
                False,
            )
        is_auth_error = code in self.AUTH_ERROR_CODES
        return None, res.get("msg") or f"code={code}", is_auth_error

    def query_passport_info(self):
        if not self.p00001:
            return None
        try:
            res = self._request_json(
                "GET",
                self.PASSPORT_INFO_URL,
                params={
                    "authcookie": self.p00001,
                    "fields": "userinfo,qiyi_vip",
                    "timeout": 15000,
                },
                headers=self._iqiyi_headers(self.PASSPORT_INFO_URL),
            )
        except Exception:
            return None
        if str(res.get("code", "")) != "A00000":
            return None
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        userinfo = data.get("userinfo") if isinstance(data.get("userinfo"), dict) else {}
        vip_raw = data.get("qiyi_vip_info") if isinstance(data.get("qiyi_vip_info"), dict) else {}
        return {
            "uid": str(userinfo.get("uid") or "").strip(),
            "user_name": str(userinfo.get("user_name") or userinfo.get("phone") or "").strip(),
            "nickname": str(userinfo.get("nickname") or "").strip(),
            "vip_level": vip_raw.get("level"),
        }

    def _resolve_user_identity(self):
        user_name, nickname = self.parse_user_identity(self.p00002)
        need_identity = (
            not self.p00002
            or user_name.startswith(("未获取", "解析失败"))
            or nickname.startswith(("未获取", "解析失败"))
        )
        passport_info = None
        if not self.p00003 or need_identity:
            passport_info = self.query_passport_info()
            if passport_info:
                if not self.p00003 and passport_info.get("uid"):
                    self.p00003 = passport_info["uid"]
                if (not self.p00002 or user_name.startswith(("未获取", "解析失败"))) and passport_info.get(
                    "user_name"
                ):
                    user_name = self._mask_username(passport_info["user_name"])
                if (not self.p00002 or nickname.startswith(("未获取", "解析失败"))) and passport_info.get("nickname"):
                    nickname = passport_info["nickname"]
        return user_name, nickname, passport_info

    def _query_lotto_times(self, act_code):
        try:
            res = self._request_json(
                "GET",
                self.LOTTO_QUERY_TIMES_URL,
                params={"actCode": act_code, "P00001": self.p00001},
                headers=self._iqiyi_headers(self.LOTTO_QUERY_TIMES_URL, referer="https://vip.iqiyi.com/"),
            )
        except Exception as exc:
            return None, self._format_error(exc, self.max_retries)
        if str(res.get("code", "")) != "A00000":
            return None, res.get("msg") or f"code={res.get('code')}"
        data = res.get("data")
        raw_times = data.get("times") if isinstance(data, dict) else data
        times = self._parse_int(raw_times)
        if times is None:
            return None, "未返回剩余次数"
        return times, None

    def _draw_once(self, check_chance=False):
        params = {
            "app_k": "b398b8ccbaeacca840073a7ee9b7e7e6",
            "app_v": "16.5.0",
            "platform_id": 10,
            "dev_os": "14.0.0",
            "dev_ua": "Pixel 8",
            "net_sts": 1,
            "qyid": self.qyid,
            "psp_uid": self.p00003,
            "psp_cki": self.p00001,
            "psp_status": 3,
            "secure_v": 1,
            "secure_p": "GPhone",
            "req_sn": int(time.time() * 1000),
        }
        if check_chance:
            params["lottery_chance"] = 1
        res = self._request_json("GET", self.DRAW_URL, params=params)
        code = res.get("code")
        if not code or str(code) == "0":
            raw_chance = res.get("daysurpluschance", 0)
            chance = int(raw_chance) if str(raw_chance).isdigit() else 0
            data = res.get("data") if isinstance(res.get("data"), dict) else res
            prize = data.get("awardName") or data.get("prizeName") or data.get("prize_name") or ""
            return True, prize, chance
        kv = res.get("kv") if isinstance(res.get("kv"), dict) else {}
        if str(kv.get("code") or "") == "Q00702":
            return False, "今日抽奖次数已用完", 0
        err_msg = kv.get("msg") or res.get("errorReason") or f"code={code}"
        return False, err_msg, 0

    def draw_lottery(self):
        if not self.p00003:
            return "缺少 P00003，已跳过"
        try:
            ok, msg, chance = self._draw_once(check_chance=True)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if not ok:
            return msg or "获取抽奖次数失败"
        if chance <= 0:
            return "今日抽奖次数已用完"

        awards = []
        drawn_count = 0
        last_err = ""
        for _ in range(min(chance, 10)):
            time.sleep(1)
            try:
                draw_ok, prize, _ = self._draw_once(check_chance=False)
            except Exception as exc:
                awards.append(self._format_error(exc, self.max_retries))
                break
            if draw_ok:
                drawn_count += 1
                if prize:
                    awards.append(prize)
            else:
                last_err = prize
                break
        if awards:
            result = "、".join(awards)
        elif drawn_count > 0:
            result = f"已抽奖 {drawn_count} 次 (无奖品记录)"
        else:
            result = last_err or "已抽奖 (无奖品记录)"
        return result

    def shake_lottery(self, max_attempts=10):
        act_code = (os.getenv("IQIYI_SHAKE_ACT_CODE") or "").strip() or self.DEFAULT_SHAKE_ACT_CODE
        times_act_code = (
            (os.getenv("IQIYI_SHAKE_TIMES_ACT_CODE") or "").strip() or self.DEFAULT_SHAKE_TIMES_ACT_CODE
        )
        times, _ = self._query_lotto_times(times_act_code)
        if times is not None:
            if times <= 0:
                return "今日免费次数已用完"
            attempts = min(times, max_attempts)
        else:
            attempts = min(3, max_attempts)

        awards = []
        last_msg = ""
        extend_params = json.dumps(
            {
                "appIds": "iqiyi_pt_vip_iphone_video_autorenew_12m_348yuan_v2",
                "supportSk2Identity": True,
                "testMode": "0",
                "iosSystemVersion": "17.4",
                "bundleId": "com.qiyi.iphone",
            }
        )
        headers = self._iqiyi_headers(
            self.SHAKE_URL,
            referer="https://vip.iqiyi.com/html5VIP/activity/shakePrize/index.html",
        )
        for idx in range(attempts):
            if idx > 0:
                time.sleep(2)
            params = {
                "P00001": self.p00001,
                "dfp": self.dfp,
                "qyid": self.qyid,
                "deviceID": self.qyid,
                "version": "15.5.5",
                "platform": "bb35a104d95490f6",
                "lotteryType": "0",
                "actCode": act_code,
                "extendParams": extend_params,
            }
            try:
                res = self._request_json("GET", self.SHAKE_URL, params=params, headers=headers)
            except Exception as exc:
                last_msg = self._format_error(exc, self.max_retries)
                break
            if str(res.get("code", "")) == "A00000":
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                title = data.get("title") or data.get("prizeName") or "未知奖励"
                awards.append(title)
                continue
            last_msg = res.get("msg") or f"code={res.get('code')}"
            break
        if awards:
            return "、".join(awards)
        return last_msg or "今日免费次数已用完"

    def platinum_lottery(self):
        act_code = (os.getenv("IQIYI_PLATINUM_ACT_CODE") or "").strip() or self.DEFAULT_PLATINUM_ACT_CODE
        give_headers = self._iqiyi_headers(self.LOTTO_GIVE_TIMES_URL, referer="https://vip.iqiyi.com/")
        for times_code in ("browseWeb", "browseWeb", "bookingMovie"):
            try:
                self._request_json(
                    "GET",
                    self.LOTTO_GIVE_TIMES_URL,
                    params={"actCode": act_code, "timesCode": times_code, "P00001": self.p00001},
                    headers=give_headers,
                )
            except Exception:
                pass
            time.sleep(0.5)

        times, _ = self._query_lotto_times(act_code)
        if times is not None:
            if times <= 0:
                return "今日抽奖次数已用完"
            attempts = min(times, 10)
        else:
            attempts = 5

        gifts = []
        drawn_count = 0
        last_msg = ""
        lottery_headers = self._iqiyi_headers(self.LOTTO_LOTTERY_URL, referer="https://vip.iqiyi.com/")
        for idx in range(attempts):
            if idx > 0:
                time.sleep(1)
            try:
                res = self._request_json(
                    "GET",
                    self.LOTTO_LOTTERY_URL,
                    params={"actCode": act_code, "P00001": self.p00001},
                    headers=lottery_headers,
                )
            except Exception as exc:
                last_msg = self._format_error(exc, self.max_retries)
                break
            if str(res.get("code", "")) != "A00000":
                last_msg = res.get("msg") or f"code={res.get('code')}"
                break
            drawn_count += 1
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            gift_name = data.get("giftName", "")
            if gift_name and "未中奖" not in gift_name:
                gifts.append(gift_name)
        if gifts:
            return "、".join(gifts)
        if drawn_count > 0:
            return f"抽 {drawn_count} 次均未中奖"
        if last_msg and ("次数" in last_msg or "机会" in last_msg):
            return "今日抽奖次数已用完"
        return last_msg or "今日抽奖次数已用完"

    def _query_redpacket_status(self, params):
        try:
            status_res = self._request_json(
                "GET",
                self.RED_STATUS_URL,
                params=params,
                headers=self._iqiyi_headers(self.RED_STATUS_URL, referer="https://vip.iqiyi.com/"),
            )
        except Exception as exc:
            return "", f"查询红包异常: {self._format_error(exc, self.max_retries)}"
        if str(status_res.get("code", "")) == "A00000":
            rows = status_res.get("data")
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        red_no = str(row.get("redNo") or "").strip()
                        if red_no:
                            return red_no, "本月红包已生成"
            return "", "本月红包已生成 (未查到红包码)"
        return "", status_res.get("msg") or f"查询红包失败 (code={status_res.get('code')})"

    def generate_redpacket(self, vip_info, passport_info=None):
        level = self._parse_vip_level(vip_info, passport_info)
        if level is None or level < 5:
            return "", "", level

        params = {"fv": self.RED_FV, "P00001": self.p00001}
        try:
            res = self._request_json(
                "GET",
                self.RED_GEN_URL,
                params=params,
                headers=self._iqiyi_headers(self.RED_GEN_URL, referer="https://vip.iqiyi.com/"),
            )
        except Exception as exc:
            return "", f"发包异常: {self._format_error(exc, self.max_retries)}", level

        code = str(res.get("code", ""))
        if code == "A00000":
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            red_no = str(data.get("redNo") or "").strip()
            if red_no:
                return red_no, "已生成本月红包", level

        if code in ("B000205", "A00000"):
            red_no, status = self._query_redpacket_status(params)
            return red_no, status, level

        return "", res.get("msg") or f"发包失败 (code={code})", level

    def query_redpacket_remaining(self, red_no):
        try:
            res = self._request_json(
                "GET",
                self.RED_QUERY_URL,
                params={"redNo": red_no},
                headers=self._iqiyi_headers(self.RED_QUERY_URL, include_cookie=False),
            )
        except Exception:
            return None
        code = str(res.get("code", ""))
        if code == "A00000":
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            total = self._parse_int(data.get("totalNum"))
            received = self._parse_int(data.get("receivedNum"))
            if total is not None and received is not None:
                return max(0, total - received)
            return None
        if code == "Q00375":
            return 0
        return None

    def grab_redpackets(self, red_nos, remaining_map=None):
        total_days = 0
        grabbed_count = 0
        last_msg = ""
        hit_limit = False
        headers = self._iqiyi_headers(self.RED_GRAB_URL, referer="https://vip.iqiyi.com/")
        for idx, red_no in enumerate(dedupe_red_nos(red_nos)):
            if remaining_map is not None and remaining_map.get(red_no) == 0:
                continue
            if idx > 0:
                time.sleep(0.5)
            try:
                res = self._request_json(
                    "GET",
                    self.RED_GRAB_URL,
                    params={"accountType": 2, "P00001": self.p00001, "redNo": red_no},
                    headers=headers,
                )
            except Exception as exc:
                last_msg = self._format_error(exc, self.max_retries)
                continue
            code = str(res.get("code", ""))
            if code == "A00000":
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                days = self._parse_int(data.get("receiveDays")) or 0
                total_days += max(0, days)
                grabbed_count += 1
                if remaining_map is not None and isinstance(remaining_map.get(red_no), int):
                    remaining_map[red_no] = max(0, remaining_map[red_no] - 1)
                continue
            msg = str(res.get("msg") or f"code={code}")
            last_msg = msg
            if "上限" in msg:
                hit_limit = True
                break
            if "领完" in msg or code == "Q00375":
                if remaining_map is not None:
                    remaining_map[red_no] = 0
        return total_days, grabbed_count, last_msg, hit_limit

    @staticmethod
    def format_redpacket_result(
        *,
        gen_status,
        level,
        candidate_count,
        active_count,
        total_days,
        grabbed_count,
        last_msg,
        hit_limit,
    ):
        if candidate_count == 0 and not gen_status:
            if level is None:
                return "未获取到 VIP 等级且无待领红包，已跳过"
            if level < 5:
                return f"当前 LV{level} (需 V5+ 发包，无待领红包，已跳过)"
            return "无待领红包"

        parts = []
        if gen_status:
            parts.append(gen_status)
        if candidate_count > 0 and active_count == 0:
            parts.append("待领红包已领完")
        elif grabbed_count > 0:
            if total_days > 0:
                suffix = f" (共 {grabbed_count} 个)" if grabbed_count > 1 else ""
                parts.append(f"累计领取 {total_days} 天 VIP{suffix}")
            else:
                parts.append(f"成功领取 {grabbed_count} 个红包")
            if hit_limit:
                parts.append("已达领取上限")
        elif active_count > 0:
            parts.append(last_msg or "未领到红包")
        return "；".join(parts) if parts else "无待领红包"

    def redpacket_task(self, vip_info, passport_info=None, extra_red_nos=None):
        own_red_no, gen_status, level = self.generate_redpacket(vip_info, passport_info)
        raw_nos = []
        if own_red_no:
            raw_nos.append(own_red_no)
        raw_nos.extend(parse_red_nos() if extra_red_nos is None else extra_red_nos)
        candidates = dedupe_red_nos(raw_nos)

        remaining_map = {}
        active = []
        for red_no in candidates:
            rem = self.query_redpacket_remaining(red_no)
            remaining_map[red_no] = rem
            if rem is None or rem > 0:
                active.append(red_no)

        if active:
            total_days, grabbed_count, last_msg, hit_limit = self.grab_redpackets(active, remaining_map)
        else:
            total_days, grabbed_count, last_msg, hit_limit = 0, 0, "", False

        return self.format_redpacket_result(
            gen_status=gen_status,
            level=level,
            candidate_count=len(candidates),
            active_count=len(active),
            total_days=total_days,
            grabbed_count=grabbed_count,
            last_msg=last_msg,
            hit_limit=hit_limit,
        )

    def run_tasks_phase(self, defer_redpacket=False):
        if not self.p00001:
            return {"early_report": "签到失败: Cookie 无效，缺少关键字段 P00001"}

        vip_before, vip_err, is_auth_err = self.query_vip_info()
        if is_auth_err:
            user_name, nickname = self.parse_user_identity(self.p00002)
            return {
                "early_report": "\n".join(
                    [
                        f"用户账号: {user_name}",
                        f"用户昵称: {nickname}",
                        f"签到失败: {vip_err} (Cookie 已失效，请重新获取)",
                    ]
                )
            }

        user_name, nickname, passport_info = self._resolve_user_identity()

        task_rows = []
        task_runners = [
            ("lottery", "常规抽奖", self.draw_lottery),
            ("shake", "每天摇一摇", self.shake_lottery),
            ("platinum", "白金抽奖", self.platinum_lottery),
        ]
        for key, label, fn in task_runners:
            if key not in self.enabled_tasks:
                continue
            time.sleep(1)
            try:
                task_rows.append((label, fn()))
            except Exception as exc:
                task_rows.append((label, self._format_error(exc, self.max_retries)))

        own_red_no = ""
        red_gen_status = ""
        red_level = self._parse_vip_level(vip_before, passport_info)
        if "redpacket" in self.enabled_tasks:
            time.sleep(1)
            if defer_redpacket:
                try:
                    own_red_no, red_gen_status, red_level = self.generate_redpacket(vip_before, passport_info)
                except Exception as exc:
                    red_gen_status = f"发包异常: {self._format_error(exc, self.max_retries)}"
            else:
                try:
                    task_rows.append(("等级权益红包", self.redpacket_task(vip_before, passport_info=passport_info)))
                except Exception as exc:
                    task_rows.append(("等级权益红包", self._format_error(exc, self.max_retries)))

        return {
            "early_report": None,
            "user_name": user_name,
            "nickname": nickname,
            "vip_before": vip_before,
            "vip_err": vip_err,
            "task_rows": task_rows,
            "own_red_no": own_red_no,
            "red_gen_status": red_gen_status,
            "red_level": red_level,
        }

    def finalize_report(self, state, redpacket_result=None):
        if state.get("early_report"):
            return state["early_report"]

        task_rows = list(state["task_rows"])
        if redpacket_result is not None:
            task_rows.append(("等级权益红包", redpacket_result))

        time.sleep(2)
        vip_after, vip_after_err, _ = self.query_vip_info()
        vip = vip_after or state["vip_before"]

        lines = [
            f"用户账号: {state['user_name']}",
            f"用户昵称: {state['nickname']}",
        ]
        if vip:
            lines += [
                f"VIP 等级: LV{vip['level']}",
                f"当前成长: {vip['growthvalue']}",
                f"今日成长: {vip['today_growth']}",
                f"升级还需: {vip['distance']}",
                f"VIP 到期: {vip['deadline']}",
            ]
        else:
            lines.append(f"VIP 信息: {vip_after_err or state['vip_err'] or '获取失败'}")
        lines += [f"{label}: {value}" for label, value in task_rows]
        return "\n".join(lines)

    def run(self):
        state = self.run_tasks_phase(defer_redpacket=False)
        return self.finalize_report(state)


def dedupe_red_nos(red_nos):
    result = []
    seen = set()
    for item in red_nos:
        code = str(item or "").strip()
        if code and code not in seen:
            seen.add(code)
            result.append(code)
    return result


def parse_red_nos():
    raw = (os.getenv("IQIYI_RED_NOS") or "").strip()
    if not raw:
        return []
    return dedupe_red_nos(re.split(r"[,;\s]+", raw))


def parse_enabled_tasks():
    raw = (os.getenv("IQIYI_TASKS") or "").strip()
    if not raw:
        return set(IqiyiCheckIn.DEFAULT_TASKS)
    return {item.strip().lower() for item in re.split(r"[,;\s]+", raw) if item.strip()}


def parse_max_retries():
    raw = (os.getenv("IQIYI_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return IqiyiCheckIn.DEFAULT_RETRIES


def load_accounts():
    raw = (os.getenv("IQIYI_COOKIE") or os.getenv("iqiyi_cookie") or os.getenv("IQIYI_COOKIES") or "").strip()
    default_proxy = (os.getenv("IQIYI_PROXY") or os.getenv("iqiyi_proxy") or "").strip()
    if not raw:
        return []

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("IQIYI") or data.get("accounts") or [data]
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
        print("未检测到环境变量 IQIYI_COOKIE，请先在青龙面板环境变量中配置。")
        return

    enabled_tasks = parse_enabled_tasks()
    max_retries = parse_max_retries()
    results = []

    if len(accounts) > 1 and "redpacket" in enabled_tasks:
        entries = []
        raw_red_nos = []
        owner_map = {}
        first_valid_checker = None

        for idx, acc in enumerate(accounts, start=1):
            if idx > 1:
                time.sleep(2)
            checker = IqiyiCheckIn(
                cookie=acc["cookie"],
                proxy=acc["proxy"],
                enabled_tasks=enabled_tasks,
                max_retries=max_retries,
            )
            try:
                state = checker.run_tasks_phase(defer_redpacket=True)
            except Exception as exc:
                state = {"early_report": f"签到异常: {IqiyiCheckIn._format_error(exc, max_retries)}"}
            if not state.get("early_report"):
                if first_valid_checker is None:
                    first_valid_checker = checker
                own_red_no = state.get("own_red_no", "")
                if own_red_no:
                    raw_red_nos.append(own_red_no)
                    owner_map.setdefault(own_red_no, checker)
            entries.append((idx, checker, state))

        raw_red_nos.extend(parse_red_nos())
        pool_red_nos = dedupe_red_nos(raw_red_nos)

        remaining_map = {}
        if pool_red_nos and first_valid_checker is not None:
            for red_no in pool_red_nos:
                querier = owner_map.get(red_no, first_valid_checker)
                try:
                    remaining_map[red_no] = querier.query_redpacket_remaining(red_no)
                except Exception:
                    remaining_map[red_no] = None

        for idx, checker, state in entries:
            prefix = f"【账号 {idx}】\n"
            if state.get("early_report"):
                res = state["early_report"]
            else:
                try:
                    active = [r for r in pool_red_nos if remaining_map.get(r) is None or remaining_map[r] > 0]
                    if active:
                        total_days, grabbed_count, last_msg, hit_limit = checker.grab_redpackets(active, remaining_map)
                    else:
                        total_days, grabbed_count, last_msg, hit_limit = 0, 0, "", False
                    red_result = checker.format_redpacket_result(
                        gen_status=state.get("red_gen_status", ""),
                        level=state.get("red_level"),
                        candidate_count=len(pool_red_nos),
                        active_count=len(active),
                        total_days=total_days,
                        grabbed_count=grabbed_count,
                        last_msg=last_msg,
                        hit_limit=hit_limit,
                    )
                except Exception as exc:
                    red_result = f"领包异常: {IqiyiCheckIn._format_error(exc, max_retries)}"
                try:
                    res = checker.finalize_report(state, redpacket_result=red_result)
                except Exception as exc:
                    res = f"签到异常: {IqiyiCheckIn._format_error(exc, max_retries)}"
            block = f"{prefix}{res}"
            print(block)
            print("-" * 24)
            results.append(block)
    else:
        for idx, acc in enumerate(accounts, start=1):
            if idx > 1:
                time.sleep(2)
            prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
            try:
                res = IqiyiCheckIn(
                    cookie=acc["cookie"],
                    proxy=acc["proxy"],
                    enabled_tasks=enabled_tasks,
                    max_retries=max_retries,
                ).run()
            except Exception as exc:
                res = f"签到异常: {IqiyiCheckIn._format_error(exc, max_retries)}"
            block = f"{prefix}{res}"
            print(block)
            print("-" * 24)
            results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("IQIYI_NOTIFY_TITLE", "爱奇艺每日签到").strip() or "爱奇艺每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
