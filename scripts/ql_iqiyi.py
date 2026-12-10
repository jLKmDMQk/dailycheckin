#!/usr/bin/env python3
"""
new Env('爱奇艺每日签到');
cron: 0 5 0 * * *

独立版爱奇艺每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. IQIYI_COOKIE (必填)
   - 单账号: 从浏览器开发者工具 Network 请求头中复制完整 cookie 字符串 (需含 P00001, 建议含 P00002/P00003/__dfp/QC005)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 IQIYI_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "P00001=...; P00002=...; P00003=...", "proxy": "http://127.0.0.1:7890"}]
2. IQIYI_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. IQIYI_TASKS (可选)
   - 逗号分隔启用任务列表, 默认启用有效任务: lottery,shake,platinum,v7
   - lottery: 常规抽奖 | shake: 每天摇一摇 | platinum: 白金抽奖 | v7: V7免费升级星钻
   - 如需尝试已不稳定/可能下线的社区接口, 可手动加入: sign (自然月签到), score (网页积分签到)
4. IQIYI_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
5. IQIYI_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「爱奇艺每日签到」
"""

import hashlib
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
    MONTH_SIGN_URL = "https://community.iqiyi.com/openApi/task/execute"
    SCORE_SIGN_URL = "https://community.iqiyi.com/openApi/score/add"
    DRAW_URL = "https://iface2.iqiyi.com/aggregate/3.0/lottery_activity"
    SHAKE_URL = "https://act.vip.iqiyi.com/shake-api/lottery"
    LEVEL_RIGHT_URL = "https://act.vip.iqiyi.com/level-right/receive"
    LOTTO_GIVE_TIMES_URL = "https://pcell.iqiyi.com/lotto/giveTimes"
    LOTTO_LOTTERY_URL = "https://pcell.iqiyi.com/lotto/lottery"

    DEFAULT_TASKS = ("lottery", "shake", "platinum", "v7")
    ALL_TASKS = ("sign", "score", "lottery", "shake", "platinum", "v7")
    ALREADY_SIGNED_KEYWORDS = ("已签到", "已经签到", "到达上限", "重复签到")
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
    def _sign_params(params, secret_key):
        material = "|".join(f"{key}={params[key]}" for key in sorted(params)) + f"|{secret_key}"
        return {**params, "sign": hashlib.md5(material.encode("utf-8")).hexdigest()}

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
                return resp.json()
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
            data = res.get("data") or {}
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

    def _month_sign_once(self, app_mode=True):
        ts = int(time.time() * 1000)
        if app_mode:
            query = self._sign_params(
                {
                    "agenttype": 20,
                    "agentversion": "15.5.5",
                    "appKey": "lequ_rn",
                    "appver": "15.5.5",
                    "authCookie": self.p00001,
                    "qyid": self.qyid,
                    "srcplatform": 20,
                    "task_code": "natural_month_sign",
                    "timestamp": ts,
                    "userId": self.p00003,
                },
                "cRcFakm9KSPSjFEufg3W",
            )
            payload = {
                "natural_month_sign": {
                    "verticalCode": "iQIYI",
                    "taskCode": "iQIYI_mofhr",
                    "authCookie": self.p00001,
                    "qyid": self.qyid,
                    "agentType": 20,
                    "agentVersion": "15.5.5",
                    "dfp": self.dfp,
                    "signFrom": 1,
                }
            }
        else:
            query = self._sign_params(
                {
                    "agentType": 1,
                    "agentversion": "1.0",
                    "appKey": "basic_pcw",
                    "authCookie": self.p00001,
                    "qyid": self.qyid,
                    "task_code": "natural_month_sign",
                    "timestamp": ts,
                    "typeCode": "point",
                    "userId": self.p00003,
                },
                "UKobMjDMsDoScuWOfp6F",
            )
            payload = {
                "natural_month_sign": {
                    "verticalCode": "iQIYI",
                    "taskCode": "iQIYI_mofhr",
                    "authCookie": self.p00001,
                    "qyid": self.qyid,
                    "agentType": "1",
                    "agentversion": "1.0",
                }
            }
        return self._request_json("POST", self.MONTH_SIGN_URL, params=query, json=payload)

    def natural_month_sign(self):
        if not self.p00003:
            return "缺少 P00003，已跳过"
        last_err = ""
        for app_mode in (True, False):
            try:
                res = self._month_sign_once(app_mode=app_mode)
            except Exception as exc:
                last_err = self._format_error(exc, self.max_retries)
                continue
            code = str(res.get("code", ""))
            if code == "A00000":
                inner = res.get("data") or {}
                inner_msg = str(inner.get("msg") or "")
                inner_data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
                sign_days = inner_data.get("signDays", inner.get("signDays"))
                if sign_days is not None:
                    return f"签到成功，本月累计 {sign_days} 天"
                if any(kw in inner_msg for kw in self.ALREADY_SIGNED_KEYWORDS):
                    return "今日已签到"
                if inner.get("code") == "A0000":
                    return "签到成功"
                last_err = inner_msg or f"inner_code={inner.get('code')}"
                continue
            if code in self.AUTH_ERROR_CODES:
                return f"认证失败 ({res.get('message') or res.get('msg') or code})"
            last_err = res.get("message") or res.get("msg") or f"code={code}"
        return f"签到失败: {last_err}" if last_err else "签到失败"

    def web_score_sign(self):
        if not self.p00003:
            return "缺少 P00003，已跳过"
        query = self._sign_params(
            {
                "agenttype": "1",
                "agentversion": "0",
                "appKey": "basic_pca",
                "appver": "0",
                "authCookie": self.p00001,
                "channelCode": "sign_pcw",
                "dfp": self.dfp,
                "scoreType": "1",
                "srcplatform": "1",
                "typeCode": "point",
                "userId": self.p00003,
                "user_agent": self.USER_AGENT,
                "verticalCode": "iQIYI",
            },
            "DO58SzN6ip9nbJ4QkM8H",
        )
        try:
            res = self._request_json("GET", self.SCORE_SIGN_URL, params=query)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if res.get("code") != "A00000":
            return res.get("message") or res.get("msg") or f"失败 (code={res.get('code')})"
        rows = res.get("data")
        if not isinstance(rows, list) or not rows:
            return "签到成功"
        total_score = 0
        already = False
        messages = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            row_code = str(row.get("code", ""))
            row_msg = str(row.get("message") or row.get("msg") or "")
            if row_code == "A0000":
                score = row.get("score")
                if isinstance(score, int):
                    total_score += score
            elif any(kw in row_msg for kw in self.ALREADY_SIGNED_KEYWORDS):
                already = True
            elif row_msg:
                messages.append(row_msg)
        if total_score > 0:
            result = f"签到成功 (+{total_score} 积分)"
        elif already:
            result = "今日已签到"
        else:
            result = "、".join(messages) if messages else "已执行"
        return result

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
            return "抽奖机会不足"

        awards = []
        for _ in range(min(chance, 10)):
            time.sleep(1)
            try:
                draw_ok, prize, _ = self._draw_once(check_chance=False)
            except Exception as exc:
                awards.append(self._format_error(exc, self.max_retries))
                break
            if draw_ok and prize:
                awards.append(prize)
            elif not draw_ok:
                break
        return "、".join(awards) if awards else "已抽奖 (无奖品记录)"

    def shake_lottery(self, max_attempts=10):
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
        for idx in range(max_attempts):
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
                "actCode": "0k9GkUcjqqj4tne8",
                "extendParams": extend_params,
            }
            try:
                res = self._request_json("GET", self.SHAKE_URL, params=params)
            except Exception as exc:
                last_msg = self._format_error(exc, self.max_retries)
                break
            if res.get("code") == "A00000":
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                title = data.get("title") or data.get("prizeName") or "未知奖励"
                awards.append(title)
                continue
            last_msg = res.get("msg") or f"code={res.get('code')}"
            break
        if awards:
            return "、".join(awards)
        return last_msg or "抽奖次数用完"

    def platinum_lottery(self):
        act_code = "bcf9d354bc9f677c"
        for times_code in ("browseWeb", "browseWeb", "bookingMovie"):
            try:
                self._request_json(
                    "GET",
                    self.LOTTO_GIVE_TIMES_URL,
                    params={"actCode": act_code, "timesCode": times_code, "P00001": self.p00001},
                )
            except Exception:
                pass
            time.sleep(0.5)

        gifts = []
        last_msg = ""
        for idx in range(5):
            if idx > 0:
                time.sleep(1)
            try:
                res = self._request_json(
                    "GET",
                    self.LOTTO_LOTTERY_URL,
                    params={"actCode": act_code, "P00001": self.p00001},
                )
            except Exception as exc:
                last_msg = self._format_error(exc, self.max_retries)
                break
            if res.get("code") != "A00000":
                last_msg = res.get("msg") or f"code={res.get('code')}"
                break
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            gift_name = data.get("giftName", "")
            if gift_name and "未中奖" not in gift_name:
                gifts.append(gift_name)
        if gifts:
            return "、".join(gifts)
        return last_msg if last_msg and "次数" not in last_msg else "未中奖"

    def v7_level_right(self, vip_info):
        if vip_info is None:
            return "未获取到 VIP 等级，已跳过"
        if vip_info.get("deadline") == "非 VIP 用户":
            return "非 VIP 用户"
        raw_level = vip_info.get("level", 0)
        level = int(raw_level) if str(raw_level).isdigit() else 0
        if level < 7:
            return f"当前 LV{level} (需 V7，已跳过)"
        try:
            res = self._request_json(
                "POST",
                self.LEVEL_RIGHT_URL,
                data={"code": "k8sj74234c683f", "P00001": self.p00001},
            )
            return res.get("msg") or f"code={res.get('code')}"
        except Exception as exc:
            return self._format_error(exc, self.max_retries)

    def run(self):
        if not self.p00001:
            return "签到失败: Cookie 无效，缺少关键字段 P00001"

        user_name, nickname = self.parse_user_identity(self.p00002)
        vip_before, vip_err, is_auth_err = self.query_vip_info()
        if is_auth_err:
            return "\n".join(
                [
                    f"用户账号: {user_name}",
                    f"用户昵称: {nickname}",
                    f"签到失败: {vip_err} (Cookie 已失效，请重新获取)",
                ]
            )

        task_rows = []
        task_runners = [
            ("sign", "自然月签到", self.natural_month_sign),
            ("score", "网页积分签到", self.web_score_sign),
            ("lottery", "常规抽奖", self.draw_lottery),
            ("shake", "每天摇一摇", self.shake_lottery),
            ("platinum", "白金抽奖", self.platinum_lottery),
            ("v7", "V7 升级星钻", lambda: self.v7_level_right(vip_before)),
        ]
        for key, label, fn in task_runners:
            if key not in self.enabled_tasks:
                continue
            time.sleep(1)
            try:
                task_rows.append((label, fn()))
            except Exception as exc:
                task_rows.append((label, self._format_error(exc, self.max_retries)))

        time.sleep(2)
        vip_after, vip_after_err, _ = self.query_vip_info()
        vip = vip_after or vip_before

        lines = [
            f"用户账号: {user_name}",
            f"用户昵称: {nickname}",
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
            lines.append(f"VIP 信息: {vip_after_err or vip_err or '获取失败'}")
        lines += [f"{label}: {value}" for label, value in task_rows]
        return "\n".join(lines)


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
