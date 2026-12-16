#!/usr/bin/env python3
"""
new Env('QQ音乐每日签到');
cron: 0 5 0 * * *

独立版 QQ 音乐每日签到脚本 (适用于青龙面板 / 本地定时任务)
支持 refresh_key 自动续期 musickey (并本地持久化, 只要每 3 天内跑一次即可长期免重抓)、
绿钻成长值每日签到、金币中心签到领奖、以及金币抽奖签到与每日金币抽奖。

环境变量说明:
1. QQMUSIC_COOKIE (必填, 同时兼容 QQMUSIC_COOKIES、QQ_MUSIC_COOKIE)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 格式 A (JSON 数组, Surge 模块默认格式):
     [{"uin": "123456", "authst": "Q_H_L_...", "refresh_key": "...", "login_type": "1", "coin_act_id": "", "coin_scene_id": ""}]
   - 格式 B (纯 Cookie 字符串): 包含 uin 与 qm_keyst (建议含 refresh_key、tmeLoginType)
2. QQMUSIC_TASKS (可选)
   - 逗号分隔开启的任务模块, 默认 lvz,coin,lottery (绿钻成长值签到、金币中心签到领奖、金币抽奖签到与抽奖)
3. QQMUSIC_STATE_FILE (可选)
   - 自动续期后的 musickey 本地持久化路径, 默认脚本同目录 .ql_qqmusic_state.json (权限 600)
4. QQMUSIC_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
5. QQMUSIC_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
6. QQMUSIC_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「QQ音乐每日签到」
"""

import base64
import hashlib
import importlib
import importlib.util
import json
import os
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



def hash33(text):
    value = 5381
    for ch in text:
        value = (value + ((value << 5) & 0xFFFFFFFF) + ord(ch)) & 0xFFFFFFFF
    return value & 0x7FFFFFFF


def zzc_sign(payload_str):
    digest = hashlib.sha1(payload_str.encode("utf-8")).hexdigest().upper()
    part1_idx = (23, 14, 6, 36, 16, 7, 19)
    part2_idx = (16, 1, 32, 12, 19, 27, 8, 5)
    scramble = (89, 39, 179, 150, 218, 82, 58, 252, 177, 52, 186, 123, 120, 64, 242, 133, 143, 161, 121, 179)
    part1 = "".join(digest[i] for i in part1_idx)
    part2 = "".join(digest[i] for i in part2_idx)
    xor_bytes = bytes(scramble[i] ^ int(digest[i * 2 : i * 2 + 2], 16) for i in range(20))
    middle = re.sub(r"[/+=]", "", base64.b64encode(xor_bytes).decode("ascii"))
    return f"zzc{part1}{middle}{part2}".lower()


def _find_first_value(root, keys):
    wanted = set(keys)
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for k, v in node.items():
                if k in wanted and v not in (None, ""):
                    return v
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(node, list):
            for item in reversed(node):
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return None


class MusicKeyStore:
    """将续期后的 musickey 安全持久化到本地 JSON 文件 (权限 0600)。"""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_qqmusic_state.json")

    @staticmethod
    def key_for(uin, seed_authst):
        raw = f"{uin}:{seed_authst}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_entry(self, uin, seed_authst):
        data = self.load()
        entry = data.get(self.key_for(uin, seed_authst))
        return entry if isinstance(entry, dict) else {}

    def save_entry(self, uin, seed_authst, authst, refresh_key):
        data = self.load()
        data[self.key_for(uin, seed_authst)] = {
            "authst": authst,
            "refresh_key": refresh_key,
            "updated_at": int(time.time()),
        }
        tmp_path = f"{self.path}.tmp"
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
        except OSError as exc:
            print(f"保存 QQ 音乐续期状态失败: {type(exc).__name__}")


class QQMusicCheckIn:
    API_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
    APP_API_URL = "https://u6.y.qq.com/cgi-bin/musics.fcg"
    MINA_APPID = "wxada7aab80ba27074"
    DEFAULT_COIN_ACT_ID = "Z25hHGi"
    DEFAULT_COIN_SCENE_ID = "2"
    LOTTERY_SIGN_ACT_ID = "Z156KEu"
    COIN_LOTTERY_PLAY_ID = "PR-Lottery-20240408-33489273491"
    DEFAULT_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) MicroMessenger/8.0 miniProgram"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    DEFAULT_TASKS = ("lvz", "coin", "lottery")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        *,
        uin="",
        authst="",
        refresh_key="",
        login_type="1",
        coin_act_id="",
        coin_scene_id="",
        proxy="",
        name="",
        tasks=None,
        max_retries=DEFAULT_RETRIES,
        state_store=None,
    ):
        clean_uin = re.sub(r"^o", "", str(uin or "").strip(), flags=re.IGNORECASE).lstrip("0") or str(uin or "").strip()
        self.uin = clean_uin
        self.seed_authst = str(authst or "").strip()
        self.authst = self.seed_authst
        self.refresh_key = str(refresh_key or "").strip()
        self.login_type = str(login_type or "1").strip()
        self.coin_act_id = str(coin_act_id or self.DEFAULT_COIN_ACT_ID).strip()
        self.coin_scene_id = str(coin_scene_id or self.DEFAULT_COIN_SCENE_ID).strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.tasks = set(tasks or self.DEFAULT_TASKS)
        self.max_retries = max(0, int(max_retries))
        self.state_store = state_store or MusicKeyStore((os.getenv("QQMUSIC_STATE_FILE") or "").strip())

        if self.uin and self.seed_authst:
            cached = self.state_store.get_entry(self.uin, self.seed_authst)
            if cached.get("authst"):
                self.authst = str(cached["authst"]).strip()
            if cached.get("refresh_key") and not self.refresh_key:
                self.refresh_key = str(cached["refresh_key"]).strip()

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.DEFAULT_UA,
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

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
        kwargs.setdefault("verify", resolve_tls_verify("QQMUSIC_INSECURE_TLS"))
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

    def _uin_int(self):
        return int(self.uin) if self.uin.isdigit() else 0

    def _make_comm(self):
        return {
            "uin": self._uin_int(),
            "authst": self.authst,
            "mina": 1,
            "appid": self.MINA_APPID,
            "ct": 29,
            "cv": 0,
            "format": "json",
        }

    def _make_app_comm(self, ct=1, cv=200605, mesh="DevopsCoinCenter3"):
        return {
            "g_tk": hash33(self.authst),
            "uin": self._uin_int(),
            "format": "json",
            "inCharset": "utf-8",
            "outCharset": "utf-8",
            "notice": 0,
            "platform": "h5",
            "needNewCode": 1,
            "ct": ct,
            "cv": cv,
            "mesh_devops": mesh,
        }

    def _post_musicu(self, payload):
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        resp, err = self._request("POST", self.API_URL, data=body.encode("utf-8"))
        if err or resp is None:
            return None, err
        try:
            return resp.json(), ""
        except ValueError:
            return None, f"接口返回非 JSON (HTTP {resp.status_code})"

    def _post_app(self, cgi_key, payload):
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        sign = zzc_sign(body)
        url = f"{self.APP_API_URL}?_webcgikey={cgi_key}&_={int(time.time() * 1000)}&sign={sign}"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": f"uin=o{self.uin}; qm_keyst={self.authst}",
        }
        resp, err = self._request("POST", url, data=body.encode("utf-8"), headers=headers)
        if err or resp is None:
            return None, err
        try:
            return resp.json(), ""
        except ValueError:
            return None, f"接口返回非 JSON (HTTP {resp.status_code})"

    @staticmethod
    def _app_ok(res, req_key="req_0"):
        if not isinstance(res, dict) or res.get("code") != 0:
            return False
        req = res.get(req_key)
        if not isinstance(req, dict) or req.get("code") != 0:
            return False
        data = req.get("data")
        if isinstance(data, dict):
            for key in ("retCode", "RetCode", "ret", "Ret", "code"):
                if key in data:
                    try:
                        if int(data[key]) != 0:
                            return False
                    except (TypeError, ValueError):
                        return False
        return True

    def _refresh_key(self):
        if not self.refresh_key:
            return "未提供 refresh_key，跳过续期"
        payload = {
            "comm": {
                "ct": 24,
                "cv": 0,
                "format": "json",
                "tmeAppID": "qqmusic",
                "tmeLoginType": self.login_type,
                "uin": self._uin_int(),
                "authst": self.authst,
            },
            "req1": {
                "module": "music.login.LoginServer",
                "method": "Login",
                "param": {
                    "str_musicid": self.uin,
                    "musicid": self._uin_int(),
                    "musickey": self.authst,
                    "refresh_key": self.refresh_key,
                    "loginMode": 2,
                },
            },
        }
        res, err = self._post_musicu(payload)
        if err or not isinstance(res, dict):
            return f"续期请求失败 ({err})"
        req1 = res.get("req1") if isinstance(res.get("req1"), dict) else {}
        data = req1.get("data") if isinstance(req1.get("data"), dict) else {}
        if res.get("code") == 0 and req1.get("code") == 0 and data.get("musickey"):
            self.authst = str(data["musickey"]).strip()
            if data.get("refresh_key"):
                self.refresh_key = str(data["refresh_key"]).strip()
            self.state_store.save_entry(self.uin, self.seed_authst, self.authst, self.refresh_key)
            days = round(int(data.get("keyExpiresIn") or 259200) / 86400)
            return f"已自动续期 (约 {days} 天有效)"
        return f"续期未生效 (code={req1.get('code', '?')})，使用当前凭证继续"

    def _sign_lvz(self):
        payload = {
            "comm": self._make_comm(),
            "req_0": {
                "module": "music.lvz.MuFest13TaskSvr",
                "method": "EveryDaySignLvzScore",
                "param": {"Uin": self.uin, "Cmd": "get"},
            },
        }
        res, err = self._post_musicu(payload)
        if err or not isinstance(res, dict):
            return f"请求失败 ({err})", False
        r0 = res.get("req_0") if isinstance(res.get("req_0"), dict) else {}
        data = r0.get("data") if isinstance(r0.get("data"), dict) else {}
        if res.get("code") != 0 or (r0.get("code") not in (0, None) and "Ret" not in data):
            return f"登录态已失效，请重抓 Cookie (code={res.get('code')}, req_0={r0.get('code')})", True

        ret = data.get("Ret")
        msg = str(data.get("Msg") or "").strip()
        if ret == 0:
            score = (data.get("Info") or {}).get("Score") if isinstance(data.get("Info"), dict) else 0
            return f"签到成功{f' (+{score} 成长值)' if score else ''}", False
        if ret == 20019 or any(kw in msg for kw in ("已签", "已领取", "重复")):
            return f"今日已签到{f' ({msg})' if msg else ''}", False
        return f"已处理 (Ret={ret}{f', {msg}' if msg else ''})", False

    @staticmethod
    def _format_coin_reward(task):
        if not isinstance(task, dict):
            return ""
        prizes = task.get("PrizeList")
        prize = prizes[0] if isinstance(prizes, list) and prizes else None
        if not isinstance(prize, dict):
            return ""
        if prize.get("Name"):
            return f" ({prize['Name']})"
        if prize.get("Value"):
            return f" (+{prize['Value']} 金币)"
        return ""

    def _get_coin_state(self):
        payload = {
            "comm": self._make_comm(),
            "req_0": {
                "module": "music.actCenter.ActCenterSignNewSvr",
                "method": "GetSignInSummary",
                "param": {"ActID": self.coin_act_id},
            },
            "req_1": {
                "module": "music.actCenter.ActCenterSignNewSvr",
                "method": "GetSignInTaskList",
                "param": {"ActID": self.coin_act_id, "ScenesID": self.coin_scene_id},
            },
        }
        res, err = self._post_musicu(payload)
        if err or not isinstance(res, dict):
            return None, err
        s_req = res.get("req_0") or {}
        t_req = res.get("req_1") or {}
        s_data = s_req.get("data") or {}
        t_data = t_req.get("data") or {}
        if (
            res.get("code") != 0
            or s_req.get("code") != 0
            or t_req.get("code") != 0
            or s_data.get("retCode") != 0
            or t_data.get("retCode") != 0
        ):
            return None, f"状态查询失败 (summary={s_req.get('code')}, tasks={t_req.get('code')})"
        task_list = ((t_data.get("TaskListInfo") or {}).get("TaskList") or {}).get("ContinueTaskList") or {}
        return {"info": t_data.get("Info") or s_data.get("Info") or {}, "tasks": task_list}, ""

    def _sign_coin_center(self):
        state, err = self._get_coin_state()
        if err or not state:
            return f"查询失败 ({err})"

        signed_now = False
        if not state["info"].get("IsSignIn"):
            sign_res, s_err = self._post_musicu(
                {
                    "comm": self._make_comm(),
                    "req_0": {
                        "module": "music.actCenter.ActCenterSignNewSvr",
                        "method": "SignIn",
                        "param": {"ActID": self.coin_act_id, "ScenesID": self.coin_scene_id},
                    },
                }
            )
            if s_err or not self._app_ok(sign_res):
                return f"签到失败 ({s_err or '接口返回异常'})"
            signed_now = True
            state, err = self._get_coin_state()
            if err or not state:
                return "签到成功 (刷新奖励状态失败)"

        day = str(state["info"].get("ContinueSignInCount") or 0)
        task_map = state["tasks"] if isinstance(state["tasks"], dict) else {}
        task = next((v for v in task_map.values() if isinstance(v, dict) and v.get("State") == 2), None)
        if task is None:
            task = task_map.get(day)
        reward = self._format_coin_reward(task)

        if isinstance(task, dict) and task.get("State") == 2:
            award_res, a_err = self._post_musicu(
                {
                    "comm": self._make_comm(),
                    "req_0": {
                        "module": "music.actCenter.ActCenterSignNewSvr",
                        "method": "AwardPrize",
                        "param": {"ActID": self.coin_act_id, "TaskID": task.get("ID")},
                    },
                }
            )
            a_data = ((award_res or {}).get("req_0") or {}).get("data") or {}
            if not a_err and (self._app_ok(award_res) or a_data.get("retCode") == 100004):
                prefix = "签到成功" if signed_now else "奖励已领取"
                msg = f"{prefix}{reward}"
            else:
                msg = f"已签到，领奖失败 ({a_err or a_data.get('retCode')})"
        elif state["info"].get("IsSignIn"):
            msg = f"今日已签到{reward}"
        else:
            msg = "签到状态未确认"
        return msg

    def _run_lottery(self):
        parts = []
        state_res, _ = self._post_app(
            "GetSignInSummary",
            {
                "comm": self._make_app_comm(),
                "req_0": {
                    "module": "music.actCenter.ActCenterSignNewSvr",
                    "method": "GetSignInSummary",
                    "param": {"ActID": self.LOTTERY_SIGN_ACT_ID},
                },
                "req_1": {
                    "module": "music.actCenter.ActCenterSignNewSvr",
                    "method": "GetSignInTaskList",
                    "param": {"ActID": self.LOTTERY_SIGN_ACT_ID},
                },
            },
        )
        if self._app_ok(state_res, "req_0") and self._app_ok(state_res, "req_1"):
            t_data = state_res["req_1"].get("data") or {}
            info = t_data.get("Info") or (state_res["req_0"].get("data") or {}).get("Info") or {}
            if not info.get("IsSignIn"):
                sign_res, _ = self._post_app(
                    "SignIn",
                    {
                        "comm": self._make_app_comm(),
                        "req_0": {
                            "module": "music.actCenter.ActCenterSignNewSvr",
                            "method": "SignIn",
                            "param": {"ActID": self.LOTTERY_SIGN_ACT_ID},
                        },
                    },
                )
                if self._app_ok(sign_res):
                    parts.append("抽奖页已签")
                    state_res, _ = self._post_app(
                        "GetSignInTaskList",
                        {
                            "comm": self._make_app_comm(),
                            "req_0": {
                                "module": "music.actCenter.ActCenterSignNewSvr",
                                "method": "GetSignInTaskList",
                                "param": {"ActID": self.LOTTERY_SIGN_ACT_ID},
                            },
                        },
                    )
                    t_data = ((state_res or {}).get("req_0") or {}).get("data") or t_data

            task_map = ((t_data.get("TaskListInfo") or {}).get("TaskList") or {}).get("ContinueTaskList") or {}
            ready = next((v for v in task_map.values() if isinstance(v, dict) and v.get("State") == 2), None)
            if ready:
                award_res, _ = self._post_app(
                    "AwardPrize",
                    {
                        "comm": self._make_app_comm(),
                        "req_0": {
                            "module": "music.actCenter.ActCenterSignNewSvr",
                            "method": "AwardPrize",
                            "param": {"ActID": self.LOTTERY_SIGN_ACT_ID, "TaskID": ready.get("ID")},
                        },
                    },
                )
                if self._app_ok(award_res):
                    parts.append(f"抽奖签到领奖{self._format_coin_reward(ready)}")

        info_res, _ = self._post_app(
            "GetCoinUserInfo",
            {
                "comm": self._make_app_comm(),
                "req_0": {
                    "module": "music.actCenter.CoinLotterySvr",
                    "method": "GetCoinUserInfo",
                    "param": {"Param": 1, "Playid": self.COIN_LOTTERY_PLAY_ID},
                },
            },
        )
        if self._app_ok(info_res):
            remain = int(_find_first_value(info_res["req_0"].get("data"), ("lotteryRemain",)) or 0)
            gifts = []
            for _ in range(min(remain, 10)):
                draw_res, _ = self._post_app(
                    "UserCoinLottery",
                    {
                        "comm": self._make_app_comm(),
                        "req_0": {
                            "module": "music.actCenter.CoinLotterySvr",
                            "method": "UserCoinLottery",
                            "param": {"Param": 1, "Playid": self.COIN_LOTTERY_PLAY_ID},
                        },
                    },
                )
                if not self._app_ok(draw_res):
                    break
                d = draw_res["req_0"].get("data") or {}
                gift_obj = _find_first_value(d, ("lotteryGift",))
                if isinstance(gift_obj, str):
                    try:
                        gift_obj = json.loads(gift_obj)
                    except ValueError:
                        pass
                src = gift_obj if isinstance(gift_obj, dict) else d
                g_name = _find_first_value(src, ("giftName", "prizeName", "PrizeName", "name"))
                g_val = int(_find_first_value(src, ("awardValue", "RewardGold", "rewardGold", "coinNum", "coin")) or 0)
                if g_name and g_val:
                    gifts.append(f"{g_name} +{g_val}")
                elif g_name:
                    gifts.append(str(g_name))
                elif g_val:
                    gifts.append(f"金币 +{g_val}")
                else:
                    gifts.append("已领取")
                time.sleep(0.35)
            if gifts:
                parts.append(f"抽奖 {len(gifts)} 次: {'、'.join(gifts)}")

        return " | ".join(parts)

    def run(self):
        if not self.uin or not self.authst:
            return "签到结果: 缺少 uin 或 qm_keyst (authst)，请先打开 QQ 音乐签到页抓包"

        rows = [("账号", self.name or f"UIN {self.uin}")]
        rows.append(("凭证续期", self._refresh_key()))

        auth_expired = False
        if "lvz" in self.tasks:
            lvz_msg, auth_expired = self._sign_lvz()
            rows.append(("绿钻成长值", lvz_msg))

        if not auth_expired and "coin" in self.tasks:
            rows.append(("金币中心", self._sign_coin_center()))

        if not auth_expired and "lottery" in self.tasks:
            lottery_msg = self._run_lottery()
            if lottery_msg:
                rows.append(("金币抽奖", lottery_msg))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _parse_cookie_to_account(cookie_str, default_proxy):
    raw = re.sub(r"[\r\n]+", "; ", str(cookie_str or "").strip())
    raw = re.sub(r"\bcookie\s*:\s*", "", raw, flags=re.IGNORECASE)
    authst_m = re.search(r"(?:^|;\s*)qm_keyst=([^;]+)", raw)
    uin_m = re.search(r"(?:^|;\s*)uin=o?(\d+)", raw, flags=re.IGNORECASE)
    rk_m = re.search(r"(?:^|;\s*)refresh_key=([^;]+)", raw)
    lt_m = re.search(r"(?:^|;\s*)tmeLoginType=([^;]+)", raw)
    if not authst_m or not uin_m:
        return None
    return {
        "uin": uin_m.group(1).strip(),
        "authst": authst_m.group(1).strip(),
        "refresh_key": rk_m.group(1).strip() if rk_m else "",
        "login_type": lt_m.group(1).strip() if lt_m else "1",
        "coin_act_id": "",
        "coin_scene_id": "",
        "proxy": default_proxy,
        "name": "",
    }


def load_accounts():
    raw = (os.getenv("QQMUSIC_COOKIE") or os.getenv("QQMUSIC_COOKIES") or os.getenv("QQ_MUSIC_COOKIE") or "").strip()
    default_proxy = (os.getenv("QQMUSIC_PROXY") or "").strip()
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
                    if isinstance(item, str):
                        acc = _parse_cookie_to_account(item, default_proxy)
                        if acc:
                            accounts.append(acc)
                    elif isinstance(item, dict):
                        if item.get("cookie") and not item.get("authst"):
                            acc = _parse_cookie_to_account(item["cookie"], str(item.get("proxy") or default_proxy))
                            if acc:
                                acc["name"] = str(item.get("name") or "").strip()
                                accounts.append(acc)
                        elif item.get("uin") and (item.get("authst") or item.get("qm_keyst")):
                            accounts.append(
                                {
                                    "uin": str(item["uin"]).strip(),
                                    "authst": str(item.get("authst") or item.get("qm_keyst")).strip(),
                                    "refresh_key": str(item.get("refresh_key") or "").strip(),
                                    "login_type": str(item.get("login_type") or "1").strip(),
                                    "coin_act_id": str(item.get("coin_act_id") or "").strip(),
                                    "coin_scene_id": str(item.get("coin_scene_id") or "").strip(),
                                    "proxy": str(item.get("proxy") or default_proxy).strip(),
                                    "name": str(item.get("name") or "").strip(),
                                }
                            )
                return accounts
        except json.JSONDecodeError:
            pass

    accounts = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("&") if p.strip()] if ("&" in line and "qm_keyst=" in line) else [line]
        for part in parts:
            acc = _parse_cookie_to_account(part, default_proxy)
            if acc:
                accounts.append(acc)
    return accounts


def main():
    title = (os.getenv("QQMUSIC_NOTIFY_TITLE") or "QQ音乐每日签到").strip()
    raw_tasks = (os.getenv("QQMUSIC_TASKS") or "").strip()
    tasks = [t.strip().lower() for t in raw_tasks.split(",") if t.strip()] or list(QQMusicCheckIn.DEFAULT_TASKS)
    try:
        max_retries = max(0, int((os.getenv("QQMUSIC_RETRY") or str(QQMusicCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = QQMusicCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到有效的 QQMUSIC_COOKIE 环境变量，请先使用 Surge 抓包或配置含 uin 与 qm_keyst 的凭证。"
        print(msg)
        send_notification(title, msg)
        return

    store = MusicKeyStore((os.getenv("QQMUSIC_STATE_FILE") or "").strip())
    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = QQMusicCheckIn(
            uin=acc["uin"],
            authst=acc["authst"],
            refresh_key=acc.get("refresh_key", ""),
            login_type=acc.get("login_type", "1"),
            coin_act_id=acc.get("coin_act_id", ""),
            coin_scene_id=acc.get("coin_scene_id", ""),
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
            tasks=tasks,
            max_retries=max_retries,
            state_store=store,
        )
        result = checker.run()
        header = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        sections.append(f"{header}{result}")

    summary = "\n\n".join(sections)
    print(summary)
    send_notification(title, summary)


if __name__ == "__main__":
    main()
