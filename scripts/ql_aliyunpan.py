#!/usr/bin/env python3
"""
new Env('阿里云盘每日签到');
cron: 24 8 * * *

独立版阿里云盘每日签到脚本 (适用于青龙面板 / 本地定时任务)
支持 refresh_token 自动续期与本地状态持久化 (自动跟随阿里云盘 token 轮换, 避免过期)、
每日签到与当日奖励领取、以及个人云盘容量查询。

环境变量说明:
1. ALIYUN_REFRESH_TOKEN (必填, 同时兼容 ALIYUNPAN_TOKEN、ALIYUNPAN_REFRESH_TOKEN、ALIYUN_TOKEN)
   - 推荐使用配套 Surge 模块 scripts/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 单账号: 填写 refresh_token 字符串
   - 多账号方式 A (换行或 & 分隔): 每行一个 refresh_token, 或在青龙面板添加多条同名 ALIYUN_REFRESH_TOKEN
   - 多账号方式 B (JSON 数组):
     [{"refresh_token": "...", "name": "主号", "proxy": "http://127.0.0.1:7890"}]
2. ALIYUN_STATE_FILE (可选)
   - 轮换后的 refresh_token 本地持久化路径, 默认保存在脚本同目录 .ql_aliyunpan_state.json (权限 600)
3. ALIYUN_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
4. ALIYUN_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
5. ALIYUN_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「阿里云盘每日签到」
"""

import hashlib
import importlib
import importlib.util
import json
import os
import sys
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


class TokenStateStore:
    """安全地将轮换后的 refresh_token 持久化到本地 JSON 文件 (权限 0600)。"""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_aliyunpan_state.json")

    @staticmethod
    def key_for(seed_token):
        return hashlib.sha256(seed_token.encode("utf-8")).hexdigest()[:24]

    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_latest(self, seed_token):
        data = self.load()
        entry = data.get(self.key_for(seed_token))
        if isinstance(entry, dict) and entry.get("refresh_token"):
            return str(entry["refresh_token"]).strip()
        return seed_token

    def save_latest(self, seed_token, new_token):
        if not new_token or new_token == seed_token:
            return
        data = self.load()
        data[self.key_for(seed_token)] = {
            "refresh_token": new_token,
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
            print(f"保存 refresh_token 状态文件失败: {type(exc).__name__}")


class AliyunPanCheckIn:
    TOKEN_URL = "https://auth.alipan.com/v2/account/token"
    SIGN_LIST_URL = "https://member.alipan.com/v1/activity/sign_in_list"
    SIGN_INFO_V2_URL = "https://member.alipan.com/v2/activity/sign_in_info"
    SIGN_REWARD_URL = "https://member.alipan.com/v1/activity/sign_in_reward"
    PERSONAL_INFO_URL = "https://api.alipan.com/v2/databox/get_personal_info"
    DEFAULT_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(self, refresh_token, *, proxy="", name="", max_retries=DEFAULT_RETRIES, state_store=None):
        self.seed_token = (refresh_token or "").strip()
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.state_store = state_store or TokenStateStore((os.getenv("ALIYUN_STATE_FILE") or "").strip())

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.DEFAULT_UA,
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json;charset=UTF-8",
                "Origin": "https://www.alipan.com",
                "Referer": "https://www.alipan.com/",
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
        kwargs.setdefault("verify", resolve_tls_verify("ALIYUN_INSECURE_TLS"))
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

    def _refresh_access_token(self, token):
        resp, err = self._request(
            "POST",
            self.TOKEN_URL,
            json={"grant_type": "refresh_token", "refresh_token": token},
        )
        if err or resp is None:
            return None, err
        try:
            payload = resp.json()
        except ValueError:
            return None, f"Token 刷新接口返回非 JSON (HTTP {resp.status_code})"
        if resp.status_code == 200 and payload.get("access_token"):
            return payload, ""
        code = payload.get("code") or f"HTTP {resp.status_code}"
        msg = payload.get("message") or ""
        return None, f"{code}{f' ({msg})' if msg else ''}"

    def _authenticate(self):
        candidates = []
        cached = self.state_store.get_latest(self.seed_token)
        if cached:
            candidates.append(cached)
        if self.seed_token not in candidates:
            candidates.append(self.seed_token)

        last_err = "缺少 refresh_token"
        for candidate in candidates:
            data, err = self._refresh_access_token(candidate)
            if data:
                rotated = str(data.get("refresh_token") or "").strip()
                if rotated:
                    self.state_store.save_latest(self.seed_token, rotated)
                return data, ""
            last_err = err
        return None, last_err

    def _fetch_storage_info(self, auth_headers):
        resp, err = self._request("POST", self.PERSONAL_INFO_URL, headers=auth_headers, json={})
        if err or resp is None or resp.status_code != 200:
            return ""
        try:
            data = resp.json()
        except ValueError:
            return ""
        space = data.get("personal_space_info")
        if not isinstance(space, dict):
            return ""
        used = space.get("used_size")
        total = space.get("total_size")
        if total:
            return f"已用 {format_bytes(used or 0)} / 总计 {format_bytes(total)}"
        return ""

    @staticmethod
    def _format_reward_text(reward_obj):
        if not isinstance(reward_obj, dict):
            return ""
        name = str(reward_obj.get("name") or "").strip()
        desc = str(reward_obj.get("description") or "").strip()
        notice = str(reward_obj.get("notice") or "").strip()
        if name and desc:
            return f"{name} ({desc})"
        return name or desc or notice

    def _claim_reward(self, auth_headers, sign_day):
        resp, err = self._request(
            "POST",
            self.SIGN_REWARD_URL,
            params={"_rx-s": "mobile"},
            headers=auth_headers,
            json={"signInDay": sign_day},
        )
        if err or resp is None:
            return "", err
        try:
            payload = resp.json()
        except ValueError:
            return "", f"HTTP {resp.status_code}"
        if payload.get("success"):
            res = payload.get("result")
            text = self._format_reward_text(res)
            return text or "已领取", ""
        msg = str(payload.get("message") or "").strip()
        if "已领取" in msg or "already" in msg.lower():
            return "今日奖励已领取", ""
        return "", msg or f"HTTP {resp.status_code}"

    def _sign_v2_info(self, auth_headers, rows):
        resp, err = self._request("POST", self.SIGN_INFO_V2_URL, headers=auth_headers, json={})
        if err or resp is None:
            return False, err or "无响应"
        try:
            payload = resp.json()
        except ValueError:
            return False, f"HTTP {resp.status_code}"
        if not payload.get("success"):
            return False, str(payload.get("message") or payload.get("code") or f"HTTP {resp.status_code}").strip()
        res = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        sign_day = int(res.get("signInDay") or 0)
        blessing = str(res.get("blessing") or "").strip()
        rows.append(("签到结果", f"签到成功{f' ({blessing})' if blessing else ''}"))
        if sign_day > 0:
            rows.append(("本月累计签到", f"{sign_day} 天"))
        rewards = res.get("rewards") if isinstance(res.get("rewards"), list) else []
        target = next((r for r in rewards if isinstance(r, dict) and r.get("type") == "dailySignIn"), None)
        if target is None and rewards and isinstance(rewards[0], dict):
            target = rewards[0]
        if target:
            r_name = str(target.get("name") or "").strip()
            r_desc = str(target.get("remind") or target.get("rewardDesc") or "").strip()
            if r_name or r_desc:
                rows.append(("今日奖励", f"{r_name}{f' ({r_desc})' if r_desc else ''}".strip()))
        return True, ""

    def run(self):
        if not self.seed_token:
            return "签到结果: 未配置有效 refresh_token"

        auth_data, auth_err = self._authenticate()
        if not auth_data:
            return f"签到结果: refresh_token 刷新失败，请重新抓取 ({auth_err})"

        access_token = auth_data["access_token"]
        auth_headers = {"Authorization": f"Bearer {access_token}"}
        rows = []

        account_label = (
            str(auth_data.get("nick_name") or "").strip() or str(auth_data.get("user_name") or "").strip() or self.name
        )
        if account_label:
            rows.append(("账号", account_label))

        resp, err = self._request(
            "POST",
            self.SIGN_LIST_URL,
            params={"_rx-s": "mobile"},
            headers=auth_headers,
            json={"isReward": False},
        )
        payload = None
        if not err and resp is not None:
            try:
                payload = resp.json()
            except ValueError:
                payload = None

        if not isinstance(payload, dict) or not payload.get("success"):
            ok_v2, v2_err = self._sign_v2_info(auth_headers, rows)
            if not ok_v2:
                v1_msg = err or (
                    str(payload.get("message") or payload.get("code"))
                    if isinstance(payload, dict)
                    else f"HTTP {resp.status_code if resp is not None else '?'}"
                )
                rows.append(("签到结果", f"签到失败 ({v1_msg} / v2: {v2_err})"))
                return "\n".join(f"{k}: {v}" for k, v in rows)
        else:
            result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            sign_count = int(result.get("signInCount") or 0)
            logs = result.get("signInLogs") if isinstance(result.get("signInLogs"), list) else []

            today_log = None
            for item in logs:
                if isinstance(item, dict) and item.get("status") == "normal":
                    today_log = item

            already_rewarded = bool(today_log and today_log.get("isReward"))
            rows.append(("签到结果", "今日已签到" if already_rewarded else "签到成功"))
            if sign_count > 0:
                rows.append(("本月累计签到", f"{sign_count} 天"))

            reward_desc = self._format_reward_text(today_log.get("reward")) if today_log else ""
            if sign_count > 0 and not already_rewarded:
                claimed_text, claim_err = self._claim_reward(auth_headers, sign_count)
                if claimed_text:
                    rows.append(("今日奖励", claimed_text))
                elif reward_desc:
                    rows.append(("今日奖励", f"{reward_desc} (领取提示: {claim_err})"))
                elif claim_err:
                    rows.append(("奖励领取", f"未领取 ({claim_err})"))
            elif reward_desc:
                rows.append(("今日奖励", f"{reward_desc} (已领取)"))

        storage = self._fetch_storage_info(auth_headers)
        if storage:
            rows.append(("网盘容量", storage))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _split_tokens(raw_text):
    tokens = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for raw_part in line.split("&"):
            part = raw_part.strip()
            if part:
                tokens.append(part)
    return tokens


def load_accounts():
    raw = (
        os.getenv("ALIYUN_REFRESH_TOKEN")
        or os.getenv("ALIYUNPAN_TOKEN")
        or os.getenv("ALIYUNPAN_REFRESH_TOKEN")
        or os.getenv("ALIYUN_TOKEN")
        or ""
    ).strip()
    default_proxy = (os.getenv("ALIYUN_PROXY") or "").strip()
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
                        accounts.append({"refresh_token": item.strip(), "proxy": default_proxy, "name": ""})
                    elif isinstance(item, dict):
                        tk = str(item.get("refresh_token") or item.get("token") or "").strip()
                        if tk:
                            accounts.append(
                                {
                                    "refresh_token": tk,
                                    "proxy": str(item.get("proxy") or default_proxy).strip(),
                                    "name": str(item.get("name") or "").strip(),
                                }
                            )
                return accounts
        except json.JSONDecodeError:
            pass

    return [{"refresh_token": tk, "proxy": default_proxy, "name": ""} for tk in _split_tokens(raw)]


def main():
    title = (os.getenv("ALIYUN_NOTIFY_TITLE") or "阿里云盘每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("ALIYUN_RETRY") or str(AliyunPanCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = AliyunPanCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 ALIYUN_REFRESH_TOKEN 环境变量，请先在青龙面板配置阿里云盘 refresh_token。"
        print(msg)
        send_notification(title, msg)
        return

    store = TokenStateStore((os.getenv("ALIYUN_STATE_FILE") or "").strip())
    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = AliyunPanCheckIn(
            refresh_token=acc["refresh_token"],
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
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
