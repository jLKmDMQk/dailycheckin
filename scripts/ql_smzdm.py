#!/usr/bin/env python3
"""
new Env('什么值得买每日签到');
cron: 0 5 0 * * *

独立版什么值得买每日签到脚本 (适用于青龙面板 / 本地定时任务)

环境变量说明:
1. SMZDM_COOKIE (必填)
   - 单账号: 从浏览器或 APP 抓包复制完整 Cookie 字符串 (需含 sess)
   - 多账号方式 A (换行或 & 分隔): 每行一个 cookie, 或在青龙面板添加多条同名 SMZDM_COOKIE
   - 多账号方式 B (JSON 数组, 兼容 dailycheckin 配置):
     [{"cookie": "sess=...; ...", "proxy": "http://127.0.0.1:7890", "sk": ""}]
2. SMZDM_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890 或 http://user:pass@127.0.0.1:7890
   - JSON 配置里单独指定 proxy 时以单账号配置优先
3. SMZDM_SK (可选)
   - 自定义签到 sk 参数 (支持多账号以换行或 & 分隔, 与 SMZDM_COOKIE 顺序一致)
   - 不填时自动按账号 smzdm_id 确定性派生固定设备串并通过纯 Python DES-ECB 生成 sk, 同时对齐 Cookie 的 device_rid
4. SMZDM_TASKS (可选)
   - 逗号分隔启用任务列表, 默认全部启用: checkin,extra,vip,lottery,daily,testing,crowd
   - checkin: 每日签到与奖励查询 | extra: 连签额外奖励 | vip: 账号与会员信息(含经验变化)
   - lottery: APP 原生任务抽奖 (/task/lottery) | daily: 每日任务(浏览/点赞/收藏/关注/分享/幸运屋/事件上报/可选评论 + 阶段领奖, 点赞关注收藏评论做完自动取消/删除)
   - testing: 全民众测任务(浏览/点赞/收藏/分享, 点赞收藏做完自动取消)与能量值查询 | crowd: 幸运屋 0 碎银免费抽奖
5. SMZDM_DAILY_FOLLOW (可选)
   - 是否在 daily 中执行关注任务(用户/栏目/品牌/兴趣, 完成后自动取关或恢复原状态), 默认 true
6. SMZDM_CROWD_SILVER_5 (可选)
   - daily 遇到幸运屋任务且无免费档时, 是否允许参与不超过 5 碎银的幸运屋以完成任务, 默认 true (独立 crowd 模块仍严格仅参与 0 碎银免费档)
7. SMZDM_CROWD_KEYWORD (可选)
   - 幸运屋 5 碎银抽奖优先匹配的标题关键词
8. SMZDM_COMMENT (可选)
   - 评论任务文案(单条需大于 10 字, 多条用换行或 | 分隔), 配置后执行发评并在停留后自动删除评论
9. SMZDM_STATE_FILE (可选)
   - 经验/资产变化对比用的本地快照路径 (仅存账号哈希指纹与数值, 不存 Cookie/凭据, 权限 0600)
   - 默认保存在脚本同目录 .ql_smzdm_state.json; 设为 off / none 可关闭本地快照
10. SMZDM_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s, 设为 0 关闭重试)
11. SMZDM_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「什么值得买每日签到」
"""

import base64
import hashlib
import importlib
import importlib.util
import json
import os
import random
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urlparse

import requests
import urllib3

CST_TZ = timezone(timedelta(hours=8))


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def parse_bool_env(env_key, default=True):
    raw = (os.getenv(env_key) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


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


# ---------------------------------------------------------------------------
# 纯 Python 标准库 DES-ECB (FIPS 46-3) + PKCS#7 填充，用于免依赖生成/校验 sk
# ---------------------------------------------------------------------------

_DES_IP = (
    58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4,
    62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
    57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
    61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7,
)
_DES_FP = (
    40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31,
    38, 6, 46, 14, 54, 22, 62, 30, 37, 5, 45, 13, 53, 21, 61, 29,
    36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
    34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25,
)
_DES_E = (
    32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11,
    12, 13, 12, 13, 14, 15, 16, 17, 16, 17, 18, 19, 20, 21, 20, 21,
    22, 23, 24, 25, 24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1,
)
_DES_P = (
    16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
    2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25,
)
_DES_PC1 = (
    57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18,
    10, 2, 59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36,
    63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22,
    14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4,
)
_DES_PC2 = (
    14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4,
    26, 8, 16, 7, 27, 20, 13, 2, 41, 52, 31, 37, 47, 55, 30, 40,
    51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32,
)
_DES_SHIFTS = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
_DES_SBOXES = (
    (
        (14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7),
        (0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8),
        (4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0),
        (15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13),
    ),
    (
        (15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10),
        (3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5),
        (0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15),
        (13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9),
    ),
    (
        (10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8),
        (13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1),
        (13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7),
        (1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12),
    ),
    (
        (7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15),
        (13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9),
        (10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4),
        (3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14),
    ),
    (
        (2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9),
        (14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6),
        (4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14),
        (11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3),
    ),
    (
        (12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11),
        (10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8),
        (9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6),
        (4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13),
    ),
    (
        (4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1),
        (13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6),
        (1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2),
        (6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12),
    ),
    (
        (13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7),
        (1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2),
        (7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8),
        (2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11),
    ),
)


class _DesEcb:
    """Minimal FIPS 46-3 DES-ECB cipher with PKCS#7 padding (zero third-party deps)."""

    def __init__(self, key_bytes):
        if len(key_bytes) < 8:
            raise ValueError("DES key must be at least 8 bytes")
        self._subkeys = self._build_subkeys(key_bytes[:8])

    @staticmethod
    def _permute(value, width, table):
        out = 0
        for pos in table:
            out = (out << 1) | ((value >> (width - pos)) & 1)
        return out

    @classmethod
    def _build_subkeys(cls, key8):
        key_int = int.from_bytes(key8, "big")
        key56 = cls._permute(key_int, 64, _DES_PC1)
        left = (key56 >> 28) & 0xFFFFFFF
        right = key56 & 0xFFFFFFF
        subkeys = []
        for shift in _DES_SHIFTS:
            left = ((left << shift) | (left >> (28 - shift))) & 0xFFFFFFF
            right = ((right << shift) | (right >> (28 - shift))) & 0xFFFFFFF
            subkeys.append(cls._permute((left << 28) | right, 56, _DES_PC2))
        return tuple(subkeys)

    @classmethod
    def _feistel(cls, half, subkey):
        expanded = cls._permute(half, 32, _DES_E) ^ subkey
        s_out = 0
        for idx in range(8):
            chunk = (expanded >> (42 - idx * 6)) & 0x3F
            row = ((chunk & 0x20) >> 4) | (chunk & 1)
            col = (chunk >> 1) & 0x0F
            s_out = (s_out << 4) | _DES_SBOXES[idx][row][col]
        return cls._permute(s_out, 32, _DES_P)

    def _crypt_block(self, block8, decrypt=False):
        val = self._permute(int.from_bytes(block8, "big"), 64, _DES_IP)
        left = (val >> 32) & 0xFFFFFFFF
        right = val & 0xFFFFFFFF
        keys = reversed(self._subkeys) if decrypt else self._subkeys
        for subkey in keys:
            left, right = right, left ^ self._feistel(right, subkey)
        pre_out = (right << 32) | left
        return self._permute(pre_out, 64, _DES_FP).to_bytes(8, "big")

    def encrypt(self, plaintext):
        pad_len = 8 - (len(plaintext) % 8)
        padded = plaintext + bytes([pad_len]) * pad_len
        return b"".join(self._crypt_block(padded[i : i + 8], decrypt=False) for i in range(0, len(padded), 8))

    def decrypt(self, ciphertext):
        if not ciphertext or len(ciphertext) % 8 != 0:
            raise ValueError("Invalid DES ciphertext length")
        raw = b"".join(self._crypt_block(ciphertext[i : i + 8], decrypt=True) for i in range(0, len(ciphertext), 8))
        pad_len = raw[-1]
        if pad_len < 1 or pad_len > 8 or raw[-pad_len:] != bytes([pad_len]) * pad_len:
            raise ValueError("Invalid PKCS#7 padding")
        return raw[:-pad_len]


class SmzdmStateStore:
    """Persist non-sensitive numeric snapshots (0600) for daily experience/asset delta display."""

    def __init__(self, path=""):
        raw = (path or "").strip()
        if raw.lower() in ("off", "none", "0", "false", "disabled"):
            self.path = ""
        elif raw:
            self.path = os.path.expanduser(raw)
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_smzdm_state.json")

    def _load_all(self):
        if not self.path or not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_all(self, data):
        if not self.path:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.path}.tmp.{os.getpid()}"
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
        except Exception:
            pass

    @staticmethod
    def account_key(user_id="", sess=""):
        seed = f"uid:{user_id}" if user_id else f"sess:{sess}"
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]

    def load_baseline(self, acct_key, today_str):
        if not self.path or not acct_key:
            return {}
        entry = self._load_all().get(acct_key)
        if not isinstance(entry, dict):
            return {}
        if entry.get("date") == today_str:
            baseline = entry.get("baseline")
            if isinstance(baseline, dict):
                return dict(baseline)
        latest = entry.get("latest")
        return dict(latest) if isinstance(latest, dict) else {}

    def save_snapshot(self, acct_key, today_str, baseline, latest):
        if not self.path or not acct_key or not latest:
            return
        all_data = self._load_all()
        clean_latest = {k: v for k, v in latest.items() if isinstance(v, int)}
        if not clean_latest:
            return
        clean_baseline = {k: v for k, v in (baseline or {}).items() if isinstance(v, int)}
        all_data[acct_key] = {
            "date": today_str,
            "baseline": clean_baseline or clean_latest,
            "latest": clean_latest,
        }
        self._save_all(all_data)


class SmzdmCheckIn:
    APP_VERSION = "11.1.98"
    APP_VERSION_REV = "1198"
    SIGN_KEY = "apr1$AwP!wRRT$gJ/q.X24poeBInlUJC"
    SK_KEY = "geZm53XAspb02exN"
    DEFAULT_SK = "ierkM0OZZbsuBKLoAgQ6OJneLMXBQXmzX+LXkNTuKch8Ui2jGlahuFyWIzBiDq/L"
    DEVICE_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    DEVICE_SALT = "smzdm_script_device_v1"

    USER_AGENT_APP = f"smzdm_android_V{APP_VERSION} rv:{APP_VERSION_REV} (Redmi Note 3;Android10.0;zh)smzdmapp"
    USER_AGENT_WEB = (
        "Mozilla/5.0 (Linux; Android 10.0; Redmi Build/Redmi Note 3; wv) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/95.0.4638.74 "
        f"Mobile Safari/537.36 smzdm_android_V{APP_VERSION} rv:{APP_VERSION_REV} "
        "(Redmi;Android10.0;zh) jsbv_1.0.0 webv_2.0 smzdmapp"
    )

    SERVER_TIME_URL = "https://app-api.smzdm.com/get_server_time"
    CONFIG_DATA_URL = "https://app-api.smzdm.com/common/config_data"
    ROBOT_TOKEN_URL = "https://user-api.smzdm.com/robot/token"
    CHECKIN_URL = "https://user-api.smzdm.com/checkin"
    ALL_REWARD_URL = "https://user-api.smzdm.com/checkin/all_reward"
    SHOW_VIEW_URL = "https://user-api.smzdm.com/checkin/show_view_v2"
    EXTRA_REWARD_URL = "https://user-api.smzdm.com/checkin/extra_reward"
    VIP_URL = "https://user-api.smzdm.com/vip"
    CURRENT_USER_URL = "https://zhiyou.m.smzdm.com/user/info/jsonp_get_current"
    TASK_LOTTERY_URL = "https://user-api.smzdm.com/task/lottery"

    # Daily tasks & rewards
    LIST_DATA_URL = "https://app-api.smzdm.com/common/list_data"
    TASK_LIST_URL = "https://user-api.smzdm.com/task/list_v2"
    TASK_VIEW_SYNC_URL = "https://user-api.smzdm.com/task/event_view_article_sync"
    TASK_RECEIVE_URL = "https://user-api.smzdm.com/task/activity_task_receive"
    ACTIVITY_RECEIVE_URL = "https://user-api.smzdm.com/task/activity_receive"
    RATING_ACTION_URL = "https://user-api.smzdm.com/rating/{method}"
    FAVORITE_ACTION_URL = "https://user-api.smzdm.com/favorites/{method}"
    SHARE_COMPLETE_URL = "https://user-api.smzdm.com/share/complete_share_rule"
    SHARE_DAILY_REWARD_URL = "https://user-api.smzdm.com/share/daily_reward"
    SHARE_CALLBACK_URL = "https://user-api.smzdm.com/share/callback"
    COMMENT_SUBMIT_URL = "https://comment-api.smzdm.com/comments/submit"
    COMMENT_DELETE_URL = "https://comment-api.smzdm.com/comments/delete_comment"
    ARTICLE_DETAIL_URL = "https://article-api.smzdm.com/article_detail/{article_id}"
    ARTICLE_RANKING_URL = "https://article-api.smzdm.com/ranking_list/article_and_biji"
    TAG_ARTICLES_URL = "https://article-api.smzdm.com/shaiwu/shaiwu_juhe_new"
    HAOJIA_DETAIL_URL = "https://haojia-api.smzdm.com/detail/{article_id}"
    DINGYUE_RECOMMEND_URL = "https://dingyue-api.smzdm.com/dy/user/dingyue/tuijian_search"
    DINGYUE_LEGACY_SEARCH_URL = "https://dingyue-api.smzdm.com/tuijian/search_result"
    DINGYUE_ACTION_URL = "https://dingyue-api.smzdm.com/dingyue/{action}"
    DINGYUE_USER_ACTION_URL = "https://dingyue-api.smzdm.com/dy/util/api/user_action"
    DINGYUE_STATUS_URL = "https://dingyue-api.smzdm.com/dingyue/follow_status"
    BRAND_BASIC_URL = "https://brand-api.smzdm.com/brand/brand_basic"
    INTEREST_LIST_URL = "https://interest-api.smzdm.com/interest_square/index_v6"
    EVENT_REPORT_URLS = (
        ("interactive.view.zhanwai", "https://user-api.smzdm.com/task/event_view_zhanwai"),
        ("interactive.open_third_party_app", "https://user-api.smzdm.com/task/event_view_third_party_app"),
        ("guide.open_app_push", "https://user-api.smzdm.com/task/open_app_push"),
        ("guide.create_app_checkin_shortcut", "https://user-api.smzdm.com/task/create_app_checkin_shortcut"),
    )

    # Public testing (全民众测)
    TESTING_ORIGIN = "https://test.m.smzdm.com"
    TESTING_ACTIVITY_ID_URL = "https://zhiyou.m.smzdm.com/task/task/ajax_get_activity_id"
    TESTING_ACTIVITY_INFO_URL = "https://zhiyou.m.smzdm.com/task/task/ajax_get_activity_info"
    TESTING_RECEIVE_URL = "https://zhiyou.m.smzdm.com/task/task/ajax_activity_task_receive"
    TESTING_ENERGY_WEB_URL = "https://test.m.smzdm.com/win_coupon/user_data"
    TESTING_ENERGY_APP_URL = "https://test-api.smzdm.com/win_coupon/energy_list"

    # Crowd lottery (幸运屋)
    CROWD_LIST_URL = "https://zhiyou.smzdm.com/user/crowd/"
    CROWD_PARTICIPATE_URL = "https://zhiyou.m.smzdm.com/user/crowd/ajax_participate"
    MAX_FREE_CROWD_ENTRIES = 5
    MAX_CONSECUTIVE_CAPTCHAS = 2

    DEFAULT_TASKS = ("checkin", "extra", "vip", "lottery", "daily", "testing", "crowd")
    SUCCESS_CODES = (None, 0, "0")
    AUTH_ERROR_CODES = ("11111", 11111)
    CAPTCHA_ERROR_CODES = ("110202", 110202)
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 15
    DEFAULT_RETRIES = 3

    SAFE_ARTICLE_LINK_TYPES = ("faxian", "haojia", "article", "yuanchuang")
    FOLLOW_EVENT_TYPES = (
        "interactive.follow.user",
        "interactive.follow.tag",
        "interactive.follow.brand",
        "interactive.follow.interest_online",
    )

    def __init__(
        self,
        cookie,
        proxy="",
        sk="",
        enabled_tasks=None,
        max_retries=DEFAULT_RETRIES,
        *,
        enable_daily_follow=True,
        allow_crowd_silver_5=True,
        crowd_keyword="",
        comment_texts=None,
        state_store=None,
    ):
        self.raw_cookie = self.sanitize_cookie(cookie)
        self.android_cookie = self.build_android_cookie(self.raw_cookie)
        self.sess = self.extract_cookie_value(self.raw_cookie, "sess")
        self.user_id = self.extract_user_id(self.raw_cookie)
        self.proxy = proxy
        self.user_sk = (sk or "").strip()
        self.sk = self.user_sk or self.DEFAULT_SK
        self.enabled_tasks = set(enabled_tasks) if enabled_tasks is not None else set(self.DEFAULT_TASKS)
        self.max_retries = max(0, int(max_retries))
        self.enable_daily_follow = bool(enable_daily_follow)
        self.allow_crowd_silver_5 = bool(allow_crowd_silver_5)
        self.crowd_keyword = (crowd_keyword or "").strip()
        self.comment_texts = [t.strip() for t in (comment_texts or []) if len(t.strip()) > 10]
        self.state_store = (
            state_store
            if state_store is not None
            else SmzdmStateStore(os.getenv("SMZDM_STATE_FILE", ""))
        )
        self._server_time_offset = None
        self._initial_vip_body = None

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    # -----------------------------------------------------------------------
    # Cookie / Identity / DES-ECB sk helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _sleep(seconds):
        if seconds > 0:
            time.sleep(seconds)

    def _sleep_jitter(self, low, high):
        self._sleep(random.uniform(low, high))

    @staticmethod
    def _parse_int(value, default=0):
        try:
            if value is None or isinstance(value, bool):
                return default
            return int(str(value).strip())
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _parse_opt_int(value):
        try:
            if value is None or isinstance(value, bool) or str(value).strip() == "":
                return None
            return int(str(value).strip())
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _today_cst():
        return datetime.now(CST_TZ).strftime("%Y-%m-%d")

    @staticmethod
    def sanitize_cookie(cookie_str):
        if not cookie_str:
            return ""
        raw = re.sub(r"^cookie\s*:\s*", "", str(cookie_str).strip(), flags=re.IGNORECASE)
        raw = re.sub(r"[\r\n]+", "; ", raw)
        parts = []
        for chunk in raw.split(";"):
            item = chunk.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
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
            parts.append(f"{key}={value}")
        return "; ".join(parts)

    @staticmethod
    def extract_cookie_value(cookie_str, name):
        match = re.search(rf"(?:^|;\s*){re.escape(name)}=([^;]+)", cookie_str, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    @staticmethod
    def upsert_cookie_value(cookie_str, name, value):
        pattern = re.compile(rf"(^|;\s*){re.escape(name)}=[^;]*", re.IGNORECASE)
        if pattern.search(cookie_str):
            return pattern.sub(rf"\g<1>{name}={value}", cookie_str, count=1)
        cleaned = cookie_str.rstrip("; ")
        return f"{cleaned}; {name}={value}" if cleaned else f"{name}={value}"

    @staticmethod
    def _valid_user_id(value):
        text = str(value or "").strip()
        if re.fullmatch(r"\d{3,}", text) and text != "0":
            return text
        return ""

    @classmethod
    def extract_user_id(cls, cookie_str):
        uid = cls._valid_user_id(cls.extract_cookie_value(cookie_str, "smzdm_id"))
        if uid:
            return uid
        raw_user = cls.extract_cookie_value(cookie_str, "user")
        if raw_user:
            decoded = unquote(raw_user)
            explicit = re.search(r"(?:^|[|;:\s])user[:=](\d{3,})", decoded)
            if explicit:
                uid = cls._valid_user_id(explicit.group(1))
                if uid:
                    return uid
            fallback = re.search(r"\d{3,}", decoded)
            if fallback:
                return cls._valid_user_id(fallback.group(0))
        return ""

    @classmethod
    def derive_device_id(cls, user_id):
        digest = hashlib.sha256(f"{cls.DEVICE_SALT}:{user_id}".encode()).digest()
        alphabet = cls.DEVICE_ALPHABET
        return "".join(alphabet[b % len(alphabet)] for b in digest[:32])

    @classmethod
    def make_sk(cls, user_id, device_id):
        cipher = _DesEcb(cls.SK_KEY.encode("utf-8")[:8])
        encrypted = cipher.encrypt(f"{user_id}{device_id}".encode())
        return base64.b64encode(encrypted).decode("ascii")

    @classmethod
    def decode_sk_device(cls, sk, user_id):
        if not sk or not user_id:
            return ""
        try:
            cipher = _DesEcb(cls.SK_KEY.encode("utf-8")[:8])
            plain = cipher.decrypt(base64.b64decode(sk)).decode("utf-8")
        except Exception:
            return ""
        return plain[len(user_id) :] if plain.startswith(user_id) else ""

    @staticmethod
    def _md5_hex(text):
        return hashlib.md5(str(text).encode("utf-8")).hexdigest()

    def align_device_cookie(self, device_id):
        if not device_id:
            return
        expected_rid = self._md5_hex(device_id)
        current_rid = self.extract_cookie_value(self.android_cookie, "device_rid")
        if current_rid != expected_rid:
            if current_rid:
                print("[SMZDM] cookie 的 device_rid 与 sk 设备段不一致，已自动对齐")
            self.android_cookie = self.upsert_cookie_value(self.android_cookie, "device_rid", expected_rid)

    @classmethod
    def build_android_cookie(cls, cookie_str):
        if not cookie_str:
            return ""
        cookie = cookie_str.replace("iphone", "android").replace("iPhone", "Android")
        overrides = {
            "v": cls.APP_VERSION,
            "device_smzdm_version_code": cls.APP_VERSION_REV,
            "device_system_version": "10.0",
            "apk_partner_name": "smzdm_download",
            "partner_name": "smzdm_download",
            "device_smzdm": "android",
            "f": "android",
            "basic_v": "0",
        }
        removed = {"smzdm_version", "device_smzdm_version", "device_name"}
        pairs = []
        seen = set()
        for chunk in cookie.split(";"):
            item = chunk.strip()
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            lower = key.lower()
            if lower in removed:
                continue
            if lower in overrides:
                pairs.append(f"{key}={overrides[lower]}")
            else:
                pairs.append(f"{key}={value.strip()}")
            seen.add(lower)
        for key, value in overrides.items():
            if key not in seen:
                pairs.append(f"{key}={value}")
        if "device_type" not in seen:
            pairs.append("device_type=")
        return "; ".join(pairs)

    def resolve_identity_and_sk(self):
        """Resolve smzdm_id, derive or verify sk, and align cookie device_rid."""
        if not self.user_id:
            try:
                vip_body = self._fetch_vip_raw(self.sess)
                if self._is_success(vip_body):
                    self._initial_vip_body = vip_body
                    vdata = vip_body.get("data") if isinstance(vip_body.get("data"), dict) else {}
                    base_info = vdata.get("base") if isinstance(vdata.get("base"), dict) else {}
                    self.user_id = self._valid_user_id(vip_body.get("smzdm_id")) or self._valid_user_id(
                        base_info.get("user_smzdm_id")
                    )
                    if self.user_id:
                        print("[SMZDM] Cookie 缺少 smzdm_id，已通过 /vip 自动补全")
            except Exception:
                pass

        if self.user_id:
            if not self._valid_user_id(self.extract_cookie_value(self.android_cookie, "smzdm_id")):
                self.android_cookie = self.upsert_cookie_value(self.android_cookie, "smzdm_id", self.user_id)

        if self.user_sk:
            self.sk = self.user_sk
            if self.user_id:
                decoded_device = self.decode_sk_device(self.user_sk, self.user_id)
                if decoded_device:
                    self.align_device_cookie(decoded_device)
                else:
                    print("[SMZDM] 配置的 SMZDM_SK 无法匹配当前账号，请检查多账号顺序或改用自动派生")
            return

        if self.user_id:
            cookie_dev = unquote(self.extract_cookie_value(self.raw_cookie, "device_id")).strip()
            cookie_rid = self.extract_cookie_value(self.raw_cookie, "device_rid").strip().lower()
            if (
                cookie_dev
                and len(cookie_dev) >= 8
                and not re.search(r"\s", cookie_dev)
                and cookie_rid
                and self._md5_hex(cookie_dev) == cookie_rid
            ):
                device_id = cookie_dev
            else:
                device_id = self.derive_device_id(self.user_id)
            self.sk = self.make_sk(self.user_id, device_id)
            self.align_device_cookie(device_id)
        else:
            self.sk = self.DEFAULT_SK
            print("[SMZDM] 未解析到 smzdm_id，暂回退默认 sk（建议从 APP 抓包获取完整 Cookie）")

    # -----------------------------------------------------------------------
    # Text / error / HTTP helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _strip_tags(text):
        cleaned = re.sub(r"<[^>]+>", "", str(text or ""))
        return re.sub(r"\s+", " ", cleaned).strip()

    @staticmethod
    def _request_key():
        return f"{random.randint(10000000, 99999999)}{int(time.time())}"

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
    def _is_success(cls, body):
        return isinstance(body, dict) and body.get("error_code") in cls.SUCCESS_CODES

    @classmethod
    def _is_auth_error(cls, body):
        if not isinstance(body, dict):
            return False
        if body.get("error_code") in cls.AUTH_ERROR_CODES or str(body.get("logout", "")) == "1":
            return True
        msg = str(body.get("error_msg") or "")
        return "请先登录" in msg or "未登录" in msg or "登录已过期" in msg or "登录已失效" in msg

    @classmethod
    def _is_captcha_error(cls, body):
        if not isinstance(body, dict):
            return False
        if body.get("error_code") in cls.CAPTCHA_ERROR_CODES:
            return True
        msg = str(body.get("error_msg") or "")
        return any(word in msg for word in ("验证码", "滑块", "人机验证", "极验"))

    @staticmethod
    def _is_waf_response(resp):
        if resp.status_code in (401, 403, 429):
            return True
        text = (resp.text or "")[:500]
        if re.search(r"<!DOCTYPE html|<html|<script|WAF|验证码|验证中心", text, re.IGNORECASE):
            return True
        return False

    @staticmethod
    def _parse_jsonp_or_json(text):
        raw = str(text or "").strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            pass
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(raw[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}

    def _app_headers(self):
        return {
            "Accept": "*/*",
            "Accept-Language": "zh-Hans-CN;q=1",
            "Accept-Encoding": "gzip, deflate",
            "Content-Type": "application/x-www-form-urlencoded",
            "request_key": self._request_key(),
            "User-Agent": self.USER_AGENT_APP,
            "Cookie": self.android_cookie,
        }

    def _web_headers(self, referer="https://m.smzdm.com/", origin=None):
        headers = {
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "User-Agent": self.USER_AGENT_WEB,
            "Referer": referer,
            "x-requested-with": "com.smzdm.client.android",
            "Cookie": self.raw_cookie,
        }
        if origin:
            headers["Origin"] = origin
        return headers

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.TIMEOUT)
        kwargs.setdefault("verify", resolve_tls_verify("SMZDM_INSECURE_TLS"))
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
                    self._sleep(delay)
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
                    self._sleep(delay)
                    continue
                raise
        raise last_exc

    def _server_timestamp_ms(self):
        if self._server_time_offset is None:
            self._server_time_offset = 0.0
            try:
                resp = self.session.get(
                    self.SERVER_TIME_URL,
                    timeout=8,
                    verify=resolve_tls_verify("SMZDM_INSECURE_TLS"),
                    allow_redirects=False,
                )
                date_hdr = resp.headers.get("Date")
                if date_hdr:
                    server_sec = parsedate_to_datetime(date_hdr).timestamp()
                    self._server_time_offset = server_sec - time.time()
            except Exception:
                pass
        return f"{round(time.time() + self._server_time_offset)}000"

    def _sign_form(self, extra=None):
        data = {
            "weixin": 1,
            "basic_v": 0,
            "f": "android",
            "v": self.APP_VERSION,
            "time": self._server_timestamp_ms(),
            "zhuanzai_ab": "",
        }
        if extra:
            data.update({key: value for key, value in extra.items() if value is not None})
        sign_pairs = [f"{k}={data[k]}" for k in sorted(data) if data[k] != ""]
        sign_str = "&".join(sign_pairs).replace(" ", "") + f"&key={self.SIGN_KEY}"
        data["sign"] = hashlib.md5(sign_str.encode("utf-8")).hexdigest().upper()
        return data

    def _post_app_json(self, url, extra=None):
        resp = self._request("POST", url, headers=self._app_headers(), data=self._sign_form(extra))
        resp.raise_for_status()
        body = resp.json()
        return body if isinstance(body, dict) else {}

    def _get_app_json(self, url, extra=None):
        resp = self._request("GET", url, headers=self._app_headers(), params=self._sign_form(extra))
        resp.raise_for_status()
        body = resp.json()
        return body if isinstance(body, dict) else {}

    # -----------------------------------------------------------------------
    # Core check-in / extra reward / VIP / task lottery
    # -----------------------------------------------------------------------

    def fetch_token(self):
        try:
            body = self._post_app_json(self.ROBOT_TOKEN_URL)
        except Exception as exc:
            if self.sess:
                return self.sess, None, False
            return "", self._format_error(exc, self.max_retries), False
        if self._is_auth_error(body):
            return "", body.get("error_msg") or "请先登录", True
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = data.get("token") or self.sess
        if token:
            return token, None, False
        return "", body.get("error_msg") or "获取 token 失败", False

    def do_checkin(self, token):
        # 模拟 APP 先渲染签到卡片再发起签到
        try:
            self._post_app_json(self.SHOW_VIEW_URL)
            self._sleep(1)
        except Exception:
            pass

        try:
            body = self._post_app_json(
                self.CHECKIN_URL,
                {
                    "touchstone_event": "",
                    "sk": self.sk,
                    "token": token,
                    "captcha": "",
                },
            )
        except Exception as exc:
            return False, {}, self._format_error(exc, self.max_retries), False

        if self._is_auth_error(body):
            return False, {}, body.get("error_msg") or "请先登录", True

        if self._is_captcha_error(body):
            return False, {}, f"触发验证码 ({self._strip_tags(body.get('error_msg') or '110202')})，请到 APP 手动签到", False

        if not self._is_success(body):
            return False, {}, body.get("error_msg") or f"签到失败 (code={body.get('error_code')})", False

        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        msg = str(body.get("error_msg") or "").strip() or "签到成功"
        return True, data, msg, False

    def fetch_all_reward(self):
        try:
            body = self._post_app_json(self.ALL_REWARD_URL)
        except Exception as exc:
            return [("签到奖励", self._format_error(exc, self.max_retries))]
        if not self._is_success(body):
            return []
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        normal = data.get("normal_reward") if isinstance(data.get("normal_reward"), dict) else {}
        if not normal:
            return []

        rows = []
        reward_add = normal.get("reward_add") if isinstance(normal.get("reward_add"), dict) else {}
        gift = normal.get("gift") if isinstance(normal.get("gift"), dict) else {}

        add_content = self._strip_tags(reward_add.get("content", ""))
        add_title = self._strip_tags(reward_add.get("title", ""))
        gift_content = self._strip_tags(gift.get("content", ""))
        gift_title = self._strip_tags(gift.get("title", ""))
        gift_detail = self._strip_tags(gift.get("content_str") or gift.get("sub_content") or "")
        sub_title = self._strip_tags(normal.get("sub_title", ""))

        if add_content:
            rows.append((add_title or "签到奖励", add_content))
        elif gift_content:
            rows.append(("签到奖励", gift_content))
        if gift_detail:
            rows.append((gift_title or "奖励说明", gift_detail))
        if sub_title:
            rows.append(("连签状态", sub_title))
        return rows

    def claim_extra_reward(self):
        try:
            view_body = self._post_app_json(self.SHOW_VIEW_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if not self._is_success(view_body):
            return "未获取到额外奖励状态"
        data = view_body.get("data") if isinstance(view_body.get("data"), dict) else {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        card = next(
            (
                r
                for r in rows
                if isinstance(r, dict)
                and (
                    str(r.get("cell_type")) == "18001"
                    or (isinstance(r.get("cell_data"), dict) and "checkin_continue" in r["cell_data"])
                )
            ),
            None,
        )
        cell_data = card.get("cell_data") if isinstance(card, dict) and isinstance(card.get("cell_data"), dict) else {}
        cont = cell_data.get("checkin_continue") if isinstance(cell_data.get("checkin_continue"), dict) else {}
        if not cont.get("continue_checkin_reward_show"):
            return "今日无额外连签奖励"

        self._sleep(2)
        try:
            extra_body = self._post_app_json(self.EXTRA_REWARD_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if not self._is_success(extra_body):
            return extra_body.get("error_msg") or "领取失败"
        edata = extra_body.get("data") if isinstance(extra_body.get("data"), dict) else {}
        title = self._strip_tags(edata.get("title", ""))
        gift = edata.get("gift") if isinstance(edata.get("gift"), dict) else {}
        content = self._strip_tags(gift.get("content", ""))
        return f"{title}: {content}" if (title and content) else (content or title or "已领取")

    def _fetch_vip_raw(self, token):
        extra = {"token": token} if token else {}
        return self._post_app_json(self.VIP_URL, extra)

    def fetch_user_and_vip(self, token, baseline=None, force_refresh=True):
        rows = []
        vip_metrics = {}
        nickname = ""

        vip_body = None
        if not force_refresh and isinstance(self._initial_vip_body, dict):
            vip_body = self._initial_vip_body
        else:
            try:
                vip_body = self._fetch_vip_raw(token)
            except Exception as exc:
                rows.append(("会员信息", self._format_error(exc, self.max_retries)))

        if isinstance(vip_body, dict) and self._is_success(vip_body):
            vdata = vip_body.get("data") if isinstance(vip_body.get("data"), dict) else {}
            base_info = vdata.get("base") if isinstance(vdata.get("base"), dict) else {}
            vip = vdata.get("vip") if isinstance(vdata.get("vip"), dict) else {}
            nickname = str(base_info.get("display_name") or "").strip()
            if vip.get("exp_level"):
                rows.append(("值会员等级", str(vip["exp_level"])))
            exp_val = self._parse_opt_int(vip.get("exp_current"))
            if exp_val is not None:
                vip_metrics["exp"] = exp_val
                prev_exp = (baseline or {}).get("exp")
                rows.append(("当前经验", self._format_metric_delta(exp_val, prev_exp)))
            if vip.get("exp_level_expire"):
                rows.append(("值会员到期", str(vip["exp_level_expire"])))

        if not nickname:
            try:
                resp = self._request("GET", self.CURRENT_USER_URL, headers=self._web_headers())
                if resp.status_code == 200:
                    cur = self._parse_jsonp_or_json(resp.text)
                    cdata = cur.get("data") if isinstance(cur.get("data"), dict) else {}
                    nickname = str(cur.get("nickname") or cdata.get("nickname") or "").strip()
            except Exception:
                pass

        if nickname:
            rows.insert(0, ("昵称", nickname))

        return rows, vip_metrics

    @staticmethod
    def _format_metric_delta(current, previous):
        if previous is not None and isinstance(previous, int) and current != previous:
            delta = current - previous
            sign = "+" if delta > 0 else ""
            return f"{current} ({sign}{delta})"
        return str(current)

    def do_lottery(self):
        try:
            body = self._post_app_json(self.TASK_LOTTERY_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries)
        if self._is_auth_error(body):
            return f"登录已失效 ({body.get('error_msg') or body.get('error_code')})"
        if self._is_success(body):
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            gift = self._strip_tags(data.get("gift_name") or data.get("description") or "")
            msg = self._strip_tags(body.get("error_msg") or "")
            detail = gift or msg or "抽奖完成"
            return f"抽奖成功 ({detail})"
        err_msg = self._strip_tags(body.get("error_msg") or "")
        return err_msg or f"无可用抽奖机会 (code={body.get('error_code')})"

    # -----------------------------------------------------------------------
    # Daily low-risk tasks: article view + reversible follow + stage rewards
    # -----------------------------------------------------------------------

    @staticmethod
    def _extract_daily_tasks(body):
        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        tasks = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            cell = row.get("cell_data")
            if not isinstance(cell, dict):
                continue
            act = cell.get("activity_task")
            if not isinstance(act, dict):
                continue
            groups = act.get("default_list_v2")
            if not isinstance(groups, list) or not groups:
                acc = act.get("accumulate_list")
                if isinstance(acc, list):
                    groups = acc
                elif isinstance(acc, dict) and isinstance(acc.get("task_list_v2"), list):
                    groups = acc["task_list_v2"]
                else:
                    groups = []
            for group in groups:
                if not isinstance(group, dict):
                    continue
                tlist = group.get("task_list")
                if isinstance(tlist, list):
                    tasks.extend(item for item in tlist if isinstance(item, dict))
        return tasks

    @staticmethod
    def _extract_available_stage_rewards(body):
        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        rewards = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            cell = row.get("cell_data")
            if not isinstance(cell, dict):
                continue
            if str(cell.get("activity_reward_status", "")) != "1":
                continue
            act_id = str(cell.get("activity_id") or "").strip()
            if not act_id or act_id in seen:
                continue
            seen.add(act_id)
            act_name = str(cell.get("activity_name") or "限时累计活动").strip()
            rewards.append((act_id, act_name))
        return rewards

    @classmethod
    def _find_nested_bool_state(cls, payload, keys):
        if isinstance(payload, dict):
            for key in keys:
                if key in payload and payload[key] is not None and str(payload[key]).strip() != "":
                    val = str(payload[key]).strip().lower()
                    if val in ("1", "true", "yes"):
                        return True
                    if val in ("0", "false", "no"):
                        return False
            for val in payload.values():
                found = cls._find_nested_bool_state(val, keys)
                if found is not None:
                    return found
        elif isinstance(payload, list):
            for item in payload:
                found = cls._find_nested_bool_state(item, keys)
                if found is not None:
                    return found
        return None

    def _fetch_article_detail(self, article_id, hashcode="", is_haojia=False):
        try:
            if is_haojia:
                url = self.HAOJIA_DETAIL_URL.format(article_id=article_id)
                body = self._get_app_json(url, {"imgmode": 0, "hashcode": hashcode, "h5hash": ""})
            else:
                url = self.ARTICLE_DETAIL_URL.format(article_id=article_id)
                body = self._get_app_json(
                    url,
                    {
                        "comment_flow": "",
                        "hashcode": hashcode,
                        "lastest_update_time": "",
                        "uhome": 0,
                        "imgmode": 0,
                        "article_channel_id": 0,
                        "h5hash": "",
                    },
                )
            if self._is_success(body) and isinstance(body.get("data"), dict):
                return body["data"]
        except Exception:
            pass
        return {}

    @staticmethod
    def _normalize_article_rows(rows, count=20):
        targets = []
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            art_id = str(item.get("article_hash_id") or item.get("article_id") or "").strip()
            ch_id = str(item.get("article_channel_id") or item.get("channel_id") or "1").strip()
            if art_id and art_id != "0":
                targets.append(
                    {
                        "article_id": art_id,
                        "channel_id": ch_id,
                        "is_haojia": bool(item.get("article_price")),
                    }
                )
            if len(targets) >= count:
                break
        return targets

    def _fetch_ranking_articles(self, count=1):
        try:
            body = self._get_app_json(
                self.ARTICLE_RANKING_URL,
                {"tab": "2", "order": "1", "offset": 0, "exclude_article_ids": ""},
            )
            if not self._is_success(body):
                return []
            rows = body.get("data", {}).get("rows") if isinstance(body.get("data"), dict) else []
            return self._normalize_article_rows(rows, count=count)
        except Exception:
            return []

    def _fetch_lanmu_articles(self, lanmu_id, count=20):
        try:
            cfg = self._get_app_json(
                self.CONFIG_DATA_URL,
                {"id": lanmu_id, "type": "lanmu", "calendar_time": "", "token": self.sess},
            )
            if not self._is_success(cfg) or not isinstance(cfg.get("data"), dict):
                return []
            cdata = cfg["data"]
            if not cdata.get("keyword_id"):
                return []
            tabs = cdata.get("tab") if isinstance(cdata.get("tab"), list) else []
            tab_params = tabs[0].get("params", "") if tabs and isinstance(tabs[0], dict) else ""
            body = self._get_app_json(
                self.LIST_DATA_URL,
                {"params": cdata.get("params", ""), "tab_params": tab_params, "page": 1, "limit": 20},
            )
            if not self._is_success(body):
                return []
            rows = body.get("data", {}).get("rows") if isinstance(body.get("data"), dict) else []
            return self._normalize_article_rows(rows, count=count)
        except Exception:
            return []

    def _fetch_tag_articles(self, tag_id, count=20):
        try:
            body = self._get_app_json(
                self.TAG_ARTICLES_URL,
                {"page": 1, "size": 20, "tag_id": tag_id, "tab_id": "0", "middle_page": ""},
            )
            if not self._is_success(body):
                return []
            rows = body.get("data", {}).get("rows") if isinstance(body.get("data"), dict) else []
            return self._normalize_article_rows(rows, count=count)
        except Exception:
            return []

    def _resolve_interactive_article(self, task):
        """Resolve an article dict {article_id, channel_id, is_haojia} for rating/favorite tasks."""
        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        link_type = str(redirect.get("link_type") or "").strip()
        link_val = str(redirect.get("link_val") or "").strip()
        desc = str(task.get("task_description") or "")

        if link_type == "lanmu" and link_val and link_val != "0":
            articles = self._fetch_lanmu_articles(link_val, count=20)
            return random.choice(articles) if articles else None
        if link_type == "tag" and link_val and link_val != "0":
            articles = self._fetch_tag_articles(link_val, count=20)
            return random.choice(articles) if articles else None

        explicit_id = str(task.get("article_id") or "").strip()
        if explicit_id == "0":
            explicit_id = ""
        if not explicit_id and link_val and link_val != "0":
            explicit_id = link_val

        if "任意" in desc or not explicit_id:
            articles = self._fetch_ranking_articles(count=20)
            return random.choice(articles) if articles else None

        channel_id = str(task.get("channel_id") or "").strip()
        if channel_id == "0":
            channel_id = ""
        hashcode = str(redirect.get("hashcode") or "")
        scheme_url = str(redirect.get("scheme_url") or "")
        is_haojia = "detail_haojia" in scheme_url.lower() or link_type == "haojia"
        detail = self._fetch_article_detail(explicit_id, hashcode=hashcode, is_haojia=is_haojia)
        if not channel_id:
            channel_id = str(detail.get("channel_id") or detail.get("article_channel_id") or "").strip()
        if not channel_id and redirect.get("link"):
            channel_id = self._extract_channel_id_from_smzdm_url(redirect.get("link"))
        if detail.get("article_price"):
            is_haojia = True
        return {"article_id": explicit_id, "channel_id": channel_id or "1", "is_haojia": is_haojia}

    def _extract_channel_id_from_smzdm_url(self, link_url):
        parsed = urlparse(str(link_url or "").strip())
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".smzdm.com"):
            return ""
        try:
            resp = self._request("GET", link_url, headers=self._web_headers())
            if resp.status_code != 200:
                return ""
            match = re.search(r"['\"]channel_id['\"]\s*:\s*['\"]?(\d+)['\"]?", resp.text)
            return match.group(1) if match else ""
        except Exception:
            return ""

    def _execute_article_view_task(self, task):
        task_id = str(task.get("task_id") or "").strip()
        if not task_id:
            return False

        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        remaining = max(
            self._parse_int(task.get("task_even_num"), 1) - self._parse_int(task.get("task_finished_num"), 0),
            1,
        )
        view_seconds = self._parse_opt_int(task.get("view_seconds"))
        browse_seconds = self._parse_int(redirect.get("browse_task_second"), 0)
        if view_seconds == 0 and browse_seconds <= 0:
            read_seconds = 0
        else:
            read_seconds = min(browse_seconds or (view_seconds or 0), 60)

        raw_article_id = str(task.get("article_id") or "").strip()
        if raw_article_id == "0":
            raw_article_id = ""
        if not raw_article_id:
            link_val = str(redirect.get("link_val") or "").strip()
            if link_val.isdigit() and link_val != "0":
                raw_article_id = link_val

        scheme_url = str(redirect.get("scheme_url") or "")
        hashcode = str(redirect.get("hashcode") or "")
        is_haojia = "detail_haojia" in scheme_url.lower() or str(redirect.get("link_type") or "") == "haojia"

        targets = []
        if raw_article_id:
            channel_id = str(task.get("channel_id") or "").strip()
            if channel_id == "0":
                channel_id = ""
            should_open = read_seconds > 0 or not channel_id
            detail = self._fetch_article_detail(raw_article_id, hashcode=hashcode, is_haojia=is_haojia) if should_open else {}
            if not channel_id:
                channel_id = str(detail.get("channel_id") or detail.get("article_channel_id") or "").strip()
            if not channel_id and redirect.get("link"):
                channel_id = self._extract_channel_id_from_smzdm_url(redirect.get("link"))
            channel_id = channel_id or "1"
            targets = [(raw_article_id, channel_id)] * remaining
            opened_already = should_open
        else:
            ranked = self._fetch_ranking_articles(remaining)
            targets = [(item["article_id"], item["channel_id"]) for item in ranked]
            opened_already = False

        if not targets:
            return False

        for idx, (art_id, ch_id) in enumerate(targets):
            if idx > 0 or not opened_already:
                if read_seconds > 0:
                    self._fetch_article_detail(art_id, hashcode=hashcode, is_haojia=is_haojia)
            if read_seconds > 0:
                self._sleep_jitter(read_seconds + 2, read_seconds + 5)
            else:
                self._sleep_jitter(1.5, 3.0)

            try:
                resp_body = self._post_app_json(
                    self.TASK_VIEW_SYNC_URL,
                    {"article_id": art_id, "channel_id": ch_id, "task_id": task_id},
                )
            except Exception:
                return False
            if not self._is_success(resp_body):
                return False
            if idx + 1 < len(targets):
                self._sleep_jitter(2.0, 4.0)
        return True

    def _query_follow_state(self, target_name, target_type):
        if not target_name or not target_type:
            return None
        try:
            body = self._post_app_json(
                self.DINGYUE_STATUS_URL,
                {"rules": json.dumps([{"type": target_type, "keyword": target_name}], ensure_ascii=False)},
            )
            if not self._is_success(body):
                return None
            return self._find_nested_bool_state(body, ("is_follow", "is_followed", "follow_status"))
        except Exception:
            return None

    def _update_follow_state(self, target_id, target_name, target_type, action):
        fields = {"type": target_type, "refer": "", "touchstone_event": ""}
        if target_type == "user":
            fields.update({"keyword": str(target_id), "is_from_task": "0"})
        else:
            fields.update({"keyword_id": str(target_id), "keyword": str(target_name)})
        try:
            body = self._post_app_json(self.DINGYUE_ACTION_URL.format(action=action), fields)
            if self._is_success(body):
                return True
        except Exception:
            pass

        # 品牌关注兼容旧桥接接口兜底
        if target_type == "brand":
            try:
                bridge_action = "dingyue_lanmu_add" if action == "create" else "dingyue_lanmu_del"
                body = self._post_app_json(
                    self.DINGYUE_USER_ACTION_URL,
                    {
                        "action": bridge_action,
                        "params": json.dumps(
                            {"keyword": str(target_id), "keyword_id": str(target_id), "type": "brand"}
                        ),
                        "refer": "",
                        "touchstone_event": "",
                    },
                )
                return self._is_success(body)
            except Exception:
                return False
        return False

    def _toggle_follow_reversible(self, target_id, target_name, target_type, initially_followed):
        """Perform follow task and always cancel or restore original state afterwards."""
        if initially_followed is True:
            if not self._update_follow_state(target_id, target_name, target_type, "destroy"):
                return False
            self._sleep_jitter(2.0, 4.0)
            restored = self._update_follow_state(target_id, target_name, target_type, "create")
            if not restored:
                self._sleep(2)
                restored = self._update_follow_state(target_id, target_name, target_type, "create")
            return restored

        # 原状态未知时先预取关一次再关注，结束时统一取消关注
        if initially_followed is None:
            self._update_follow_state(target_id, target_name, target_type, "destroy")
            self._sleep_jitter(1.5, 3.0)

        if not self._update_follow_state(target_id, target_name, target_type, "create"):
            return False
        try:
            self._sleep_jitter(2.0, 4.0)
        finally:
            if not self._update_follow_state(target_id, target_name, target_type, "destroy"):
                self._sleep(2)
                self._update_follow_state(target_id, target_name, target_type, "destroy")
        return True

    def _fetch_recommended_follows(self, target_type):
        items = []
        try:
            body = self._post_app_json(self.DINGYUE_RECOMMEND_URL, {"type": target_type})
            if self._is_success(body):
                data = body.get("data")
                rows = data.get("rows") if isinstance(data, dict) else body.get("rows")
                if isinstance(rows, list):
                    items = [
                        item
                        for item in rows
                        if isinstance(item, dict) and (not item.get("type") or item.get("type") == target_type)
                    ]
        except Exception:
            pass

        if not items and target_type == "user":
            try:
                body = self._post_app_json(
                    self.DINGYUE_LEGACY_SEARCH_URL,
                    {"nav_id": 0, "type": "user", "time_code": "", "limit": 20},
                )
                if self._is_success(body):
                    rows = body.get("data", {}).get("rows") if isinstance(body.get("data"), dict) else []
                    if isinstance(rows, list):
                        items = [item for item in rows if isinstance(item, dict)]
            except Exception:
                pass
        return items

    def _fetch_interest_items(self):
        try:
            body = self._post_app_json(self.INTEREST_LIST_URL)
            if not self._is_success(body):
                return []
            rows = body.get("data", {}).get("rows") if isinstance(body.get("data"), dict) else []
            if not isinstance(rows, list):
                return []
            items = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                for sub in row.get("sub_rows") or []:
                    if not isinstance(sub, dict):
                        continue
                    fdata = sub.get("follow_data")
                    if isinstance(fdata, dict) and fdata.get("keyword_id") and fdata.get("keyword"):
                        items.append(fdata)
            return items
        except Exception:
            return []

    def _follow_user_task(self, remaining):
        users = self._fetch_recommended_follows("user")
        unfollowed = [u for u in users if str(u.get("is_follow", "0")) == "0"]
        followed = [u for u in users if str(u.get("is_follow", "0")) != "0"]
        random.shuffle(unfollowed)
        random.shuffle(followed)
        candidates = (unfollowed + followed)[:remaining]
        if len(candidates) < remaining:
            return False
        for idx, user in enumerate(candidates):
            uid = str(user.get("keyword_id") or user.get("smzdm_id") or "").strip()
            uname = str(user.get("keyword") or user.get("nickname") or "").strip()
            if not uid or not self._toggle_follow_reversible(uid, uname, "user", str(user.get("is_follow", "0")) == "1"):
                return False
            if idx + 1 < len(candidates):
                self._sleep_jitter(2.0, 4.0)
        return True

    def _follow_tag_task(self, link_val, link_title):
        tag_id = ""
        tag_name = ""
        init_followed = None
        if not link_val or link_val == "0":
            tags = self._fetch_recommended_follows("tag")
            if not tags:
                return False
            unfollowed = [t for t in tags if str(t.get("is_follow", "0")) == "0"]
            chosen = random.choice(unfollowed or tags)
            tag_id = str(chosen.get("keyword_id") or "").strip()
            tag_name = str(chosen.get("keyword") or "").strip()
            if chosen.get("is_follow") is not None:
                init_followed = str(chosen.get("is_follow")) == "1"
        else:
            tag_id = link_val
            tag_name = link_title
            try:
                detail_body = self._get_app_json(
                    self.CONFIG_DATA_URL,
                    {"id": link_val, "type": "lanmu", "calendar_time": "", "token": self.sess},
                )
                if self._is_success(detail_body) and isinstance(detail_body.get("data"), dict):
                    ddata = detail_body["data"]
                    tag_id = str(ddata.get("keyword_id") or tag_id).strip()
                    tag_name = str(ddata.get("keyword") or tag_name).strip()
                    init_followed = self._find_nested_bool_state(ddata, ("is_follow", "is_followed", "follow_status"))
            except Exception:
                pass
        if not tag_id or not tag_name:
            return False
        if init_followed is None:
            init_followed = self._query_follow_state(tag_name, "tag")
        return self._toggle_follow_reversible(tag_id, tag_name, "tag", init_followed)

    def _follow_brand_task(self, link_val, link_title):
        if not link_val or link_val == "0":
            return False
        try:
            brand_body = self._get_app_json(self.BRAND_BASIC_URL, {"brand_id": link_val})
        except Exception:
            return False
        if not self._is_success(brand_body) or not isinstance(brand_body.get("data"), dict):
            return False
        bdata = brand_body["data"]
        brand_id = str(bdata.get("id") or link_val).strip()
        brand_name = str(bdata.get("title") or link_title or link_val).strip()
        init_followed = self._find_nested_bool_state(
            bdata, ("is_follow", "is_followed", "is_subscribe", "follow_status")
        )
        if init_followed is None:
            init_followed = self._query_follow_state(brand_name, "brand")
        return self._toggle_follow_reversible(brand_id, brand_name, "brand", init_followed)

    def _follow_interest_task(self, remaining):
        interests = self._fetch_interest_items()
        unfollowed = [it for it in interests if str(it.get("is_follow", "0")) == "0"]
        followed = [it for it in interests if str(it.get("is_follow", "0")) != "0"]
        random.shuffle(unfollowed)
        random.shuffle(followed)
        candidates = (unfollowed + followed)[:remaining]
        if len(candidates) < remaining:
            return False
        for idx, item in enumerate(candidates):
            iid = str(item.get("keyword_id") or "").strip()
            iname = str(item.get("keyword") or "").strip()
            itype = str(item.get("type") or "tag").strip()
            if not iid or not iname:
                return False
            init_followed = (
                str(item.get("is_follow")) == "1"
                if item.get("is_follow") is not None
                else self._query_follow_state(iname, itype)
            )
            if not self._toggle_follow_reversible(iid, iname, itype, init_followed):
                return False
            if idx + 1 < len(candidates):
                self._sleep_jitter(2.0, 4.0)
        return True

    def _execute_follow_task(self, task):
        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        event_type = str(task.get("task_event_type") or "").strip()
        link_type = str(redirect.get("link_type") or "").strip()
        link_val = str(redirect.get("link_val") or "").strip()
        link_title = str(redirect.get("link_title") or "").strip()
        remaining = max(
            self._parse_int(task.get("task_even_num"), 1) - self._parse_int(task.get("task_finished_num"), 0),
            1,
        )

        if event_type == "interactive.follow.user" or (not event_type and link_type == "guanzhu"):
            return self._follow_user_task(remaining)
        if event_type == "interactive.follow.tag" or (not event_type and link_type == "lanmu"):
            return self._follow_tag_task(link_val, link_title)
        if event_type == "interactive.follow.brand" or (not event_type and link_type == "brand"):
            return self._follow_brand_task(link_val, link_title)
        if event_type == "interactive.follow.interest_online":
            return self._follow_interest_task(remaining)
        return False

    def _claim_daily_task_reward(self, task_id):
        """Claim one daily task reward. Returns (ok, reward_msg, captcha_hit)."""
        try:
            tok_body = self._post_app_json(self.ROBOT_TOKEN_URL)
            robot_token = (
                str(tok_body.get("data", {}).get("token") or "").strip()
                if isinstance(tok_body.get("data"), dict)
                else ""
            )
            if not robot_token:
                return False, "获取 robot_token 失败", False
            body = self._post_app_json(
                self.TASK_RECEIVE_URL,
                {
                    "robot_token": robot_token,
                    "geetest_seccode": "",
                    "geetest_validate": "",
                    "geetest_challenge": "",
                    "captcha": "",
                    "task_id": task_id,
                },
            )
        except Exception as exc:
            return False, self._format_error(exc, self.max_retries), False

        if self._is_success(body):
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            msg = self._strip_tags(data.get("reward_msg") or body.get("error_msg") or "")
            return True, msg, False
        if self._is_captcha_error(body):
            return False, "需人机验证", True
        return False, self._strip_tags(body.get("error_msg") or f"code={body.get('error_code')}"), False

    def _claim_stage_reward(self, activity_id):
        try:
            body = self._post_app_json(self.ACTIVITY_RECEIVE_URL, {"activity_id": activity_id})
        except Exception as exc:
            return False, self._format_error(exc, self.max_retries), False
        if self._is_success(body):
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            msg = self._strip_tags(data.get("reward_msg") or body.get("error_msg") or "阶段奖励已领取")
            return True, msg, False
        if self._is_captcha_error(body):
            return False, "需人机验证", True
        return False, self._strip_tags(body.get("error_msg") or f"code={body.get('error_code')}"), False

    def _rating_request(self, method, article_id, channel_id, wtype=None):
        fields = {
            "touchstone_event": "",
            "token": self.sess,
            "id": str(article_id),
            "channel_id": str(channel_id),
        }
        if wtype is not None:
            fields["wtype"] = wtype
        try:
            body = self._post_app_json(self.RATING_ACTION_URL.format(method=method), fields)
            return self._is_success(body)
        except Exception:
            return False

    def _execute_rating_task(self, task):
        """Like/worth an article and always cancel it immediately afterwards."""
        article = self._resolve_interactive_article(task)
        if not article:
            return False
        art_id = article["article_id"]
        ch_id = article["channel_id"]
        is_haojia = article["is_haojia"]
        remaining = max(
            self._parse_int(task.get("task_even_num"), 1) - self._parse_int(task.get("task_finished_num"), 0),
            1,
        )

        if is_haojia:
            self._rating_request("worth_cancel", art_id, ch_id, wtype=3)
            self._sleep_jitter(1.5, 3.0)
            ok = True
            for idx in range(remaining):
                created = self._rating_request("worth_create", art_id, ch_id, wtype=1)
                if not created:
                    ok = False
                try:
                    self._sleep_jitter(2.0, 4.0)
                finally:
                    self._rating_request("worth_cancel", art_id, ch_id, wtype=3)
                if not ok:
                    return False
                if idx + 1 < remaining:
                    self._sleep_jitter(1.5, 3.0)
            return True

        self._rating_request("like_cancel", art_id, ch_id)
        self._sleep_jitter(1.5, 3.0)
        ok = True
        for idx in range(remaining):
            created = self._rating_request("like_create", art_id, ch_id)
            if not created:
                ok = False
            try:
                self._sleep_jitter(2.0, 4.0)
            finally:
                self._rating_request("like_cancel", art_id, ch_id)
            if not ok:
                return False
            if idx + 1 < remaining:
                self._sleep_jitter(1.5, 3.0)
        return True

    def _favorite_request(self, method, article_id, channel_id):
        fields = {
            "touchstone_event": "",
            "token": self.sess,
            "id": str(article_id),
            "channel_id": str(channel_id),
        }
        if method == "create":
            fields["sub_channel_id"] = "2"
        try:
            body = self._post_app_json(self.FAVORITE_ACTION_URL.format(method=method), fields)
            return self._is_success(body)
        except Exception:
            return False

    def _execute_favorite_task(self, task):
        """Favorite an article and always unfavorite it immediately afterwards."""
        article = self._resolve_interactive_article(task)
        if not article:
            return False
        art_id = article["article_id"]
        ch_id = article["channel_id"]
        remaining = max(
            self._parse_int(task.get("task_even_num"), 1) - self._parse_int(task.get("task_finished_num"), 0),
            1,
        )

        self._favorite_request("destroy", art_id, ch_id)
        self._sleep_jitter(1.5, 3.0)
        for idx in range(remaining):
            if not self._favorite_request("create", art_id, ch_id):
                self._favorite_request("destroy", art_id, ch_id)
                return False
            try:
                self._sleep_jitter(2.0, 4.0)
            finally:
                if not self._favorite_request("destroy", art_id, ch_id):
                    self._sleep(2)
                    self._favorite_request("destroy", art_id, ch_id)
            if idx + 1 < remaining:
                self._sleep_jitter(1.5, 3.0)
        return True

    def _execute_share_task(self, task):
        """Execute share task via complete_share_rule, daily_reward, and callback."""
        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        remaining = max(
            self._parse_int(task.get("task_even_num"), 1) - self._parse_int(task.get("task_finished_num"), 0),
            1,
        )
        raw_article_id = str(task.get("article_id") or "").strip()
        if raw_article_id and raw_article_id != "0":
            ch_id = str(task.get("channel_id") or "1").strip() or "1"
            targets = [{"article_id": raw_article_id, "channel_id": ch_id, "is_haojia": False}] * remaining
        else:
            targets = self._fetch_ranking_articles(remaining)
        if not targets:
            return False

        link_type = str(redirect.get("link_type") or "").strip()
        scheme_url = str(redirect.get("scheme_url") or "")
        hashcode = str(redirect.get("hashcode") or "")
        is_haojia = "detail_haojia" in scheme_url.lower()

        for idx, art in enumerate(targets):
            art_id = art["article_id"]
            ch_id = art["channel_id"]
            if link_type != "other":
                self._fetch_article_detail(art_id, hashcode=hashcode, is_haojia=is_haojia or art["is_haojia"])
                self._sleep_jitter(2.0, 4.0)
            try:
                done_body = self._post_app_json(
                    self.SHARE_COMPLETE_URL,
                    {"token": self.sess, "article_id": art_id, "channel_id": ch_id, "tag_name": "gerenzhongxin"},
                )
                self._post_app_json(self.SHARE_DAILY_REWARD_URL, {"token": self.sess, "channel_id": ch_id})
                self._post_app_json(
                    self.SHARE_CALLBACK_URL,
                    {"token": self.sess, "article_id": art_id, "channel_id": ch_id, "touchstone_event": ""},
                )
            except Exception:
                return False
            if not self._is_success(done_body):
                return False
            if idx + 1 < len(targets):
                self._sleep_jitter(2.0, 4.0)
        return True

    def _delete_comment(self, comment_id):
        if not comment_id:
            return False
        try:
            body = self._post_app_json(self.COMMENT_DELETE_URL, {"comment_id": str(comment_id)})
            return self._is_success(body)
        except Exception:
            return False

    def _execute_comment_task(self):
        """Post one comment from SMZDM_COMMENT and always delete it afterwards."""
        if not self.comment_texts:
            return "skip"
        articles = self._fetch_ranking_articles(count=20)
        if not articles:
            return "fail"
        art = random.choice(articles)
        art_id = art["article_id"]
        ch_id = art["channel_id"]
        content = random.choice(self.comment_texts)

        self._fetch_article_detail(art_id, is_haojia=art["is_haojia"])
        self._sleep_jitter(2.0, 4.0)
        try:
            submit_body = self._post_app_json(
                self.COMMENT_SUBMIT_URL,
                {
                    "touchstone_event": "",
                    "reply_from": 3,
                    "smiles": 0,
                    "atta": 0,
                    "parentid": 0,
                    "token": self.sess,
                    "article_id": art_id,
                    "channel_id": ch_id,
                    "content": content,
                },
            )
        except Exception:
            return "fail"
        if not self._is_success(submit_body):
            return "fail"

        cdata = submit_body.get("data") if isinstance(submit_body.get("data"), dict) else {}
        comment_id = str(cdata.get("comment_ID") or cdata.get("comment_id") or "").strip()
        try:
            self._sleep_jitter(15.0, 22.0)
        finally:
            if comment_id and not self._delete_comment(comment_id):
                self._sleep_jitter(8.0, 12.0)
                self._delete_comment(comment_id)
        return "done"

    def _execute_event_report_task(self, event_type, task):
        url = dict(self.EVENT_REPORT_URLS).get(event_type)
        task_id = str(task.get("task_id") or "").strip()
        if not url or not task_id:
            return False
        try:
            body = self._post_app_json(url, {"task_id": task_id})
            return self._is_success(body)
        except Exception:
            return False

    def _execute_crowd_task(self):
        """Enter a 0-silver crowd lottery first, or <= 5-silver when allow_crowd_silver_5 is enabled."""
        try:
            resp = self._request("GET", self.CROWD_LIST_URL, headers=self._web_headers())
        except Exception:
            return "fail"
        if resp.status_code != 200:
            return "fail"

        all_options = self.parse_crowd_options(resp.text)
        free_options = [opt for opt in all_options if opt["silver_cost"] == 0]
        if free_options:
            chosen = random.choice(free_options)
        elif self.allow_crowd_silver_5:
            low_cost = [opt for opt in all_options if 0 < opt["silver_cost"] <= 5]
            if not low_cost:
                return "skip"
            matched = [opt for opt in low_cost if self.crowd_keyword and self.crowd_keyword in opt["title"]]
            pool = matched or low_cost
            min_cost = min(opt["silver_cost"] for opt in pool)
            chosen = random.choice([opt for opt in pool if opt["silver_cost"] == min_cost])
        else:
            return "skip"

        self._sleep_jitter(2.0, 4.0)
        ok, _ = self._participate_crowd(chosen["crowd_id"], chosen["title"])
        return "done" if ok else "fail"

    def _dispatch_daily_task(self, task):
        """Dispatch one incomplete daily task. Returns 'done', 'fail', or 'skip'."""
        event_type = str(task.get("task_event_type") or "").strip()
        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        link_type = str(redirect.get("link_type") or "").strip()
        report_urls = dict(self.EVENT_REPORT_URLS)

        outcome = "skip"
        if event_type == "interactive.view.article" or (
            not event_type and link_type in self.SAFE_ARTICLE_LINK_TYPES
        ):
            self._sleep_jitter(1.5, 3.0)
            outcome = "done" if self._execute_article_view_task(task) else "fail"
        elif event_type in self.FOLLOW_EVENT_TYPES or (
            not event_type and link_type in ("guanzhu", "lanmu", "brand")
        ):
            if self.enable_daily_follow:
                self._sleep_jitter(1.5, 3.0)
                outcome = "done" if self._execute_follow_task(task) else "fail"
        elif event_type == "interactive.rating":
            self._sleep_jitter(1.5, 3.0)
            outcome = "done" if self._execute_rating_task(task) else "fail"
        elif event_type == "interactive.favorite":
            self._sleep_jitter(1.5, 3.0)
            outcome = "done" if self._execute_favorite_task(task) else "fail"
        elif event_type == "interactive.share":
            self._sleep_jitter(1.5, 3.0)
            outcome = "done" if self._execute_share_task(task) else "fail"
        elif event_type == "interactive.comment":
            self._sleep_jitter(1.5, 3.0)
            outcome = self._execute_comment_task()
        elif event_type == "guide.crowd":
            self._sleep_jitter(1.5, 3.0)
            outcome = self._execute_crowd_task()
        elif event_type in report_urls:
            self._sleep_jitter(1.5, 3.0)
            outcome = "done" if self._execute_event_report_task(event_type, task) else "fail"
        return outcome

    def run_daily_tasks(self):
        try:
            list_body = self._post_app_json(self.TASK_LIST_URL)
        except Exception as exc:
            return self._format_error(exc, self.max_retries), False

        if self._is_auth_error(list_body):
            return "登录已失效", False
        if not self._is_success(list_body):
            err = self._strip_tags(list_body.get("error_msg") or f"code={list_body.get('error_code')}")
            return f"获取任务列表失败 ({err})", False

        tasks = self._extract_daily_tasks(list_body)
        initial_stages = self._extract_available_stage_rewards(list_body)
        if not tasks and not initial_stages:
            return "无可用每日任务", False

        completed = 0
        already_done = 0
        skipped = 0
        failed = 0
        captcha_count = 0
        consecutive_captchas = 0
        rewards = []

        for task in tasks:
            status = self._parse_int(task.get("task_status"), 0)
            task_id = str(task.get("task_id") or "").strip()
            task_name = str(task.get("task_name") or "未命名任务").strip()

            if status == 4:
                already_done += 1
                continue

            if status == 3:
                if consecutive_captchas >= self.MAX_CONSECUTIVE_CAPTCHAS:
                    skipped += 1
                    continue
                self._sleep_jitter(1.5, 3.0)
                ok, rmsg, hit_cap = self._claim_daily_task_reward(task_id)
                if hit_cap:
                    captcha_count += 1
                    consecutive_captchas += 1
                    failed += 1
                    print(f"[每日任务] {task_name}: 领奖触发验证码，请到 APP 手动领取")
                elif ok:
                    consecutive_captchas = 0
                    completed += 1
                    if rmsg:
                        rewards.append(rmsg)
                    print(f"[每日任务] 已领取「{task_name}」: {rmsg or '成功'}")
                else:
                    consecutive_captchas = 0
                    failed += 1
                    print(f"[每日任务] 领取「{task_name}」失败: {rmsg}")
                continue

            if status != 2 or consecutive_captchas >= self.MAX_CONSECUTIVE_CAPTCHAS:
                skipped += 1
                continue

            outcome = self._dispatch_daily_task(task)
            if outcome == "skip":
                skipped += 1
                continue
            if outcome != "done":
                failed += 1
                print(f"[每日任务] 执行「{task_name}」失败")
                continue

            self._sleep_jitter(2.0, 4.0)
            ok, rmsg, hit_cap = self._claim_daily_task_reward(task_id)
            if hit_cap:
                captcha_count += 1
                consecutive_captchas += 1
                failed += 1
                print(f"[每日任务] 「{task_name}」已完成，但领奖触发验证码，请到 APP 手动领取")
            elif ok:
                consecutive_captchas = 0
                completed += 1
                if rmsg:
                    rewards.append(rmsg)
                print(f"[每日任务] 完成「{task_name}」: {rmsg or '奖励已领取'}")
            else:
                consecutive_captchas = 0
                failed += 1
                print(f"[每日任务] 「{task_name}」领奖失败: {rmsg}")

        # 复查并领取限时累计活动阶段奖励
        stage_claimed = 0
        if consecutive_captchas < self.MAX_CONSECUTIVE_CAPTCHAS and (completed > 0 or initial_stages):
            try:
                refreshed_body = self._post_app_json(self.TASK_LIST_URL) if completed > 0 else list_body
                stages = self._extract_available_stage_rewards(refreshed_body)
            except Exception:
                stages = initial_stages
            for act_id, act_name in stages:
                self._sleep_jitter(2.0, 4.0)
                ok, rmsg, hit_cap = self._claim_stage_reward(act_id)
                if hit_cap:
                    captcha_count += 1
                    failed += 1
                    print(f"[每日任务] 阶段奖励「{act_name}」触发验证码")
                    break
                if ok:
                    stage_claimed += 1
                    if rmsg:
                        rewards.append(rmsg)
                    print(f"[每日任务] 阶段奖励「{act_name}」: {rmsg}")
                else:
                    failed += 1
                    print(f"[每日任务] 阶段奖励「{act_name}」领取失败: {rmsg}")

        total_done = completed + stage_claimed
        parts = []
        if total_done > 0:
            reward_text = f" ({'；'.join(rewards[:4])})" if rewards else ""
            parts.append(f"完成 {total_done} 项{reward_text}")
        else:
            parts.append("无待办任务" if failed == 0 else f"失败 {failed} 项")
        if already_done > 0 and total_done == 0:
            parts.append(f"已完成 {already_done} 项")
        if skipped > 0:
            parts.append(f"跳过 {skipped} 项")
        if total_done > 0 and failed > 0:
            parts.append(f"失败 {failed} 项")
        if captcha_count > 0:
            parts.append(f"{captcha_count} 项领奖触发验证码，请到 APP 手动领取")
        return "，".join(parts), total_done > 0

    # -----------------------------------------------------------------------
    # Public testing low-risk view tasks & energy query (全民众测)
    # -----------------------------------------------------------------------

    @staticmethod
    def _extract_testing_tasks(activity_data):
        if not isinstance(activity_data, dict):
            return []
        act_task = activity_data.get("activity_task")
        if not isinstance(act_task, dict):
            return []
        default_list = act_task.get("default_list")
        if not isinstance(default_list, list):
            return []
        tasks = []
        for entry in default_list:
            if not isinstance(entry, dict):
                continue
            nested = entry.get("task_list")
            if isinstance(nested, list):
                tasks.extend(item for item in nested if isinstance(item, dict))
            elif "task_id" in entry or "task_status" in entry:
                tasks.append(entry)
        return tasks

    def _request_testing_json(self, method, url, *, params=None, data=None):
        headers = self._web_headers(referer=f"{self.TESTING_ORIGIN}/", origin=self.TESTING_ORIGIN)
        resp = self._request(method, url, headers=headers, params=params, data=data)
        if self._is_waf_response(resp):
            return None, True
        if resp.status_code != 200:
            return {}, False
        return self._parse_jsonp_or_json(resp.text), False

    def _fetch_testing_energy(self):
        # 优先 Web 接口，失败回退 APP 签名接口
        try:
            body, waf = self._request_testing_json("GET", self.TESTING_ENERGY_WEB_URL)
            if not waf and isinstance(body, dict) and self._is_success(body):
                energy = body.get("data", {}).get("my_energy") if isinstance(body.get("data"), dict) else None
                if isinstance(energy, dict) and energy.get("my_energy_total") is not None:
                    return energy.get("my_energy_total"), str(energy.get("energy_expired_time") or "").strip()
        except Exception:
            pass
        try:
            body = self._get_app_json(self.TESTING_ENERGY_APP_URL, {"page": 1})
            if self._is_success(body):
                energy = body.get("data", {}).get("my_energy") if isinstance(body.get("data"), dict) else None
                if isinstance(energy, dict) and energy.get("my_energy_total") is not None:
                    return energy.get("my_energy_total"), str(energy.get("energy_expired_time") or "").strip()
        except Exception:
            pass
        return None, ""

    def _fetch_testing_activity_tasks(self):
        """Return (tasks, error_or_status_msg, no_activity_flag)."""
        try:
            act_body, waf = self._request_testing_json(
                "GET", self.TESTING_ACTIVITY_ID_URL, params={"from": "zhongce"}
            )
        except Exception as exc:
            return None, self._format_error(exc, self.max_retries), False

        if waf or not isinstance(act_body, dict) or not self._is_success(act_body):
            err = self._strip_tags((act_body or {}).get("error_msg") or "") if isinstance(act_body, dict) else ""
            msg = "接口被 WAF/风控拦截，已跳过" if waf else (f"查询活动失败 ({err})" if err else "当前无活动")
            return None, msg, False

        act_data = act_body.get("data") if isinstance(act_body.get("data"), dict) else {}
        activity_id = str(act_data.get("activity_id") or "").strip()
        if not activity_id:
            return [], "", True

        self._sleep_jitter(1.5, 3.0)
        try:
            info_body, waf = self._request_testing_json(
                "GET", self.TESTING_ACTIVITY_INFO_URL, params={"activity_id": activity_id}
            )
        except Exception as exc:
            return None, self._format_error(exc, self.max_retries), False

        if waf or not isinstance(info_body, dict) or not self._is_success(info_body):
            msg = "接口被 WAF/风控拦截，已跳过" if waf else "获取众测任务失败"
            return None, msg, False
        return self._extract_testing_tasks(info_body.get("data")), "", False

    def _dispatch_testing_task(self, task):
        """Dispatch one incomplete testing task. Returns 'done', 'fail', or 'skip'."""
        event_type = str(task.get("task_event_type") or "").strip()
        redirect = task.get("task_redirect_url") if isinstance(task.get("task_redirect_url"), dict) else {}
        link_type = str(redirect.get("link_type") or "").strip()

        if event_type == "interactive.view.article" or (
            not event_type and link_type in self.SAFE_ARTICLE_LINK_TYPES
        ):
            self._sleep_jitter(1.5, 3.0)
            return "done" if self._execute_article_view_task(task) else "fail"
        if event_type == "interactive.rating":
            self._sleep_jitter(1.5, 3.0)
            return "done" if self._execute_rating_task(task) else "fail"
        if event_type == "interactive.favorite":
            self._sleep_jitter(1.5, 3.0)
            return "done" if self._execute_favorite_task(task) else "fail"
        if event_type == "interactive.share":
            self._sleep_jitter(1.5, 3.0)
            return "done" if self._execute_share_task(task) else "fail"
        return "skip"

    def run_testing_tasks(self):
        tasks, err_msg, no_activity = self._fetch_testing_activity_tasks()
        if err_msg:
            return err_msg
        if no_activity:
            energy_total, expire_time = self._fetch_testing_energy()
            return self._format_testing_summary(
                energy_total=energy_total, expire_time=expire_time, no_activity=True
            )

        completed = 0
        already_done = 0
        skipped = 0
        failed = 0

        for task in tasks or []:
            status = self._parse_int(task.get("task_status"), 0)
            task_id = str(task.get("task_id") or "").strip()

            if status == 4:
                already_done += 1
                continue

            if status == 3:
                self._sleep_jitter(1.5, 3.0)
                if self._claim_testing_reward(task_id):
                    completed += 1
                else:
                    failed += 1
                continue

            if status != 2:
                skipped += 1
                continue

            outcome = self._dispatch_testing_task(task)
            if outcome == "skip":
                skipped += 1
                continue
            if outcome != "done":
                failed += 1
                continue

            self._sleep_jitter(2.0, 4.0)
            if self._claim_testing_reward(task_id):
                completed += 1
            else:
                failed += 1

        energy_total, expire_time = self._fetch_testing_energy()
        return self._format_testing_summary(
            completed=completed,
            already_done=already_done,
            skipped=skipped,
            failed=failed,
            energy_total=energy_total,
            expire_time=expire_time,
        )

    def _claim_testing_reward(self, task_id):
        if not task_id:
            return False
        try:
            body, waf = self._request_testing_json("POST", self.TESTING_RECEIVE_URL, data={"task_id": task_id})
            return not waf and isinstance(body, dict) and self._is_success(body)
        except Exception:
            return False

    @staticmethod
    def _format_testing_summary(
        *,
        completed=0,
        already_done=0,
        skipped=0,
        failed=0,
        energy_total=None,
        expire_time="",
        no_activity=False,
    ):
        parts = []
        if no_activity:
            parts.append("当前无活动")
        elif completed > 0:
            parts.append(f"完成 {completed} 项")
        elif failed > 0:
            parts.append(f"失败 {failed} 项")
        else:
            parts.append("无待办任务")
            if already_done > 0:
                parts.append(f"已完成 {already_done} 项")
        if skipped > 0:
            parts.append(f"跳过 {skipped} 项")
        if completed > 0 and failed > 0:
            parts.append(f"失败 {failed} 项")

        summary = "，".join(parts)
        if energy_total is not None:
            exp_part = f"，过期 {expire_time}" if expire_time else ""
            summary = f"{summary} (能量值: {energy_total}{exp_part})"
        return summary

    # -----------------------------------------------------------------------
    # Crowd lottery helpers (幸运屋)
    # -----------------------------------------------------------------------

    @classmethod
    def parse_crowd_options(cls, page_html):
        """Parse crowd lottery options with explicit reduceNumber silver cost."""
        button_re = re.compile(
            r'<button\s+(?P<attrs>[^>]*data-crowd_id="\d+"[^>]*)>(?P<body>[\s\S]*?)</button>',
            re.IGNORECASE,
        )
        options = []
        seen_ids = set()
        for match in button_re.finditer(str(page_html or "")):
            attrs = match.group("attrs")
            body = match.group("body")
            id_match = re.search(r'data-crowd_id="(\d+)"', attrs, re.IGNORECASE)
            price_match = re.search(r'class="[^"]*reduceNumber[^"]*"[^>]*>\s*-?(\d+)\s*<', body, re.IGNORECASE)
            if not id_match or not price_match:
                continue
            cid = id_match.group(1)
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            title_match = re.search(r'data-title="([^"]*)"', attrs, re.IGNORECASE)
            title = cls._strip_tags(title_match.group(1)) if title_match else ""
            options.append({"crowd_id": cid, "title": title, "silver_cost": int(price_match.group(1))})
        return options

    @classmethod
    def parse_free_crowd_options(cls, page_html):
        """Parse only options explicitly priced at 0 silver from crowd lottery HTML."""
        return [opt for opt in cls.parse_crowd_options(page_html) if opt["silver_cost"] == 0]

    def _participate_crowd(self, crowd_id, title=""):
        referer = f"https://zhiyou.m.smzdm.com/user/crowd/p/{crowd_id}/"
        try:
            p_resp = self._request(
                "POST",
                self.CROWD_PARTICIPATE_URL,
                headers=self._web_headers(referer=referer, origin="https://zhiyou.m.smzdm.com"),
                data={
                    "crowd_id": crowd_id,
                    "sourcePage": referer,
                    "client_type": "android",
                    "sourceRoot": "个人中心",
                    "sourceMode": "幸运屋抽奖",
                    "price_id": 1,
                },
            )
            if self._is_waf_response(p_resp) or p_resp.status_code != 200:
                return False, ""
            payload = self._parse_jsonp_or_json(p_resp.text)
            if self._is_success(payload):
                pdata = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                return True, self._strip_tags(pdata.get("msg") or title or "已参与")
            return False, self._strip_tags(payload.get("error_msg") or "")
        except Exception:
            return False, ""

    def run_free_crowd(self):
        try:
            resp = self._request("GET", self.CROWD_LIST_URL, headers=self._web_headers())
        except Exception as exc:
            return self._format_error(exc, self.max_retries)

        if resp.status_code != 200:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = str(resp.headers.get("Location") or "").lower()
                err = "登录态不可访问幸运屋" if ("login" in location or "passport" in location) else f"页面重定向 (HTTP {resp.status_code})"
            elif resp.status_code in (401, 403, 429):
                err = f"幸运屋被风控拦截 (HTTP {resp.status_code})"
            else:
                err = f"获取幸运屋失败 (HTTP {resp.status_code})"
            return err

        options = self.parse_free_crowd_options(resp.text)
        if not options:
            return "无 0 碎银免费活动"

        entered = []
        failed = 0
        for idx, opt in enumerate(options[: self.MAX_FREE_CROWD_ENTRIES]):
            if idx > 0:
                self._sleep_jitter(2.5, 5.0)
            ok, msg = self._participate_crowd(opt["crowd_id"], opt["title"])
            if ok:
                entered.append(msg)
            else:
                failed += 1

        if entered:
            detail = "；".join(entered[:3])
            suffix = f"，失败 {failed} 项" if failed > 0 else ""
            return f"已参与 {len(entered)} 项 ({detail}){suffix}"
        return f"发现 {len(options)} 项免费活动但参与失败 ({failed} 项)"

    # -----------------------------------------------------------------------
    # Main orchestrator
    # -----------------------------------------------------------------------

    def run(self):
        if not self.raw_cookie:
            return "签到失败: Cookie 为空或格式无效"

        # 1. 解析 smzdm_id、派生/校验 sk 并对齐 Cookie device_rid
        self.resolve_identity_and_sk()

        today_str = self._today_cst()
        acct_key = self.state_store.account_key(self.user_id, self.sess)
        baseline = self.state_store.load_baseline(acct_key, today_str)

        # 若首次运行无历史快照但已提前拿到初始 /vip，记为当次基准以便展示本次增量
        if "exp" not in baseline and isinstance(self._initial_vip_body, dict):
            init_vip = (self._initial_vip_body.get("data") or {}).get("vip")
            if isinstance(init_vip, dict):
                init_exp = self._parse_opt_int(init_vip.get("exp_current"))
                if init_exp is not None:
                    baseline["exp"] = init_exp

        token, tok_err, is_auth_err = self.fetch_token()
        if is_auth_err:
            return f"签到失败: {tok_err} (Cookie 已失效，请重新获取)"
        if not token:
            return f"签到失败: {tok_err or '获取 token 失败'}"

        rows = []
        latest_metrics = {}
        state_changed = False

        if "checkin" in self.enabled_tasks:
            ok, cdata, cmsg, c_auth_err = self.do_checkin(token)
            if c_auth_err:
                return f"签到失败: {cmsg} (Cookie 已失效，请重新获取)"
            rows.append(("签到结果", cmsg))
            if ok and cdata:
                state_changed = True
                if cdata.get("daily_num") is not None:
                    rows.append(("连续签到", f"{cdata['daily_num']} 天"))
                gold_val = self._parse_opt_int(cdata.get("cgold"))
                if gold_val is not None:
                    latest_metrics["gold"] = gold_val
                    rows.append(("金币", self._format_metric_delta(gold_val, baseline.get("gold"))))
                silver_val = self._parse_opt_int(cdata.get("pre_re_silver"))
                if silver_val is not None:
                    latest_metrics["silver"] = silver_val
                    rows.append(("碎银", self._format_metric_delta(silver_val, baseline.get("silver"))))
                if cdata.get("cards") is not None:
                    rows.append(("补签卡", str(cdata["cards"])))
                points_val = self._parse_opt_int(cdata.get("cpoints"))
                if points_val is not None:
                    latest_metrics["points"] = points_val
                cexp_val = self._parse_opt_int(cdata.get("cexperience"))
                if cexp_val is not None:
                    latest_metrics["exp"] = cexp_val
            self._sleep(1)
            rows.extend(self.fetch_all_reward())

        if "extra" in self.enabled_tasks:
            self._sleep(1)
            extra_res = self.claim_extra_reward()
            rows.append(("额外奖励", extra_res))
            if extra_res and "无额外" not in extra_res and "失败" not in extra_res:
                state_changed = True

        if "lottery" in self.enabled_tasks:
            self._sleep(1)
            rows.append(("任务抽奖", self.do_lottery()))

        if "daily" in self.enabled_tasks:
            self._sleep(1)
            daily_summary, daily_earned = self.run_daily_tasks()
            rows.append(("每日任务", daily_summary))
            if daily_earned:
                state_changed = True

        if "testing" in self.enabled_tasks:
            self._sleep(1)
            rows.append(("全民众测", self.run_testing_tasks()))

        if "crowd" in self.enabled_tasks:
            self._sleep(1)
            rows.append(("免费幸运屋", self.run_free_crowd()))

        # VIP 查询放在签到和每日任务之后，以便展示当日最终经验与变化量
        if "vip" in self.enabled_tasks:
            self._sleep(1)
            vip_rows, vip_metrics = self.fetch_user_and_vip(
                token,
                baseline=baseline,
                force_refresh=state_changed or self._initial_vip_body is None,
            )
            latest_metrics.update(vip_metrics)
            # 昵称置顶，其余会员信息放在常规位置
            nick_rows = [item for item in vip_rows if item[0] == "昵称"]
            other_vip_rows = [item for item in vip_rows if item[0] != "昵称"]
            if nick_rows:
                rows = nick_rows + rows
            rows.extend(other_vip_rows)

        if latest_metrics:
            self.state_store.save_snapshot(acct_key, today_str, baseline, latest_metrics)

        return "\n".join(f"{name}: {val}" for name, val in rows) if rows else "未启用任何任务"


def parse_enabled_tasks():
    raw = (os.getenv("SMZDM_TASKS") or "").strip()
    if not raw:
        return set(SmzdmCheckIn.DEFAULT_TASKS)
    return {item.strip().lower() for item in re.split(r"[,;\s]+", raw) if item.strip()}


def parse_max_retries():
    raw = (os.getenv("SMZDM_RETRY") or "").strip()
    if raw.isdigit():
        return int(raw)
    return SmzdmCheckIn.DEFAULT_RETRIES


def _split_multi_env(raw):
    text = (raw or "").strip()
    if not text:
        return []
    parts = text.splitlines() if "\n" in text else text.split("&")
    return [part.strip() for part in parts if part.strip()]


def load_accounts():
    raw = (os.getenv("SMZDM_COOKIE") or os.getenv("smzdm_cookie") or os.getenv("SMZDM_COOKIES") or "").strip()
    default_proxy = (os.getenv("SMZDM_PROXY") or os.getenv("smzdm_proxy") or "").strip()
    sk_list = _split_multi_env(os.getenv("SMZDM_SK") or "")
    if not raw:
        return []

    def _sk_for_index(idx, total):
        if idx < len(sk_list):
            return sk_list[idx]
        if len(sk_list) == 1 and total == 1:
            return sk_list[0]
        return ""

    accounts = []
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data = data.get("SMZDM") or data.get("accounts") or [data]
        if isinstance(data, list):
            valid_items = [item for item in data if (isinstance(item, dict) and str(item.get("cookie", "")).strip()) or (not isinstance(item, dict) and str(item).strip())]
            total = len(valid_items)
            for idx, item in enumerate(valid_items):
                if isinstance(item, dict):
                    cookie = str(item.get("cookie", "")).strip()
                    proxy = str(item.get("proxy", "")).strip() or default_proxy
                    sk = str(item.get("sk", "")).strip() or _sk_for_index(idx, total)
                else:
                    cookie = str(item).strip()
                    proxy = default_proxy
                    sk = _sk_for_index(idx, total)
                accounts.append({"cookie": cookie, "proxy": proxy, "sk": sk})
            return accounts

    parts = _split_multi_env(raw)
    total = len(parts)
    for idx, cookie in enumerate(parts):
        accounts.append({"cookie": cookie, "proxy": default_proxy, "sk": _sk_for_index(idx, total)})
    return accounts


def parse_comment_texts():
    raw = (os.getenv("SMZDM_COMMENT") or "").strip()
    if not raw:
        return []
    return [item.strip() for item in re.split(r"[\n|]+", raw) if len(item.strip()) > 10]


def main():
    accounts = load_accounts()
    if not accounts:
        print("未检测到环境变量 SMZDM_COOKIE，请先在青龙面板环境变量中配置。")
        return

    enabled_tasks = parse_enabled_tasks()
    max_retries = parse_max_retries()
    enable_daily_follow = parse_bool_env("SMZDM_DAILY_FOLLOW", default=True)
    allow_crowd_silver_5 = parse_bool_env("SMZDM_CROWD_SILVER_5", default=True)
    crowd_keyword = (os.getenv("SMZDM_CROWD_KEYWORD") or "").strip()
    comment_texts = parse_comment_texts()
    state_store = SmzdmStateStore(os.getenv("SMZDM_STATE_FILE", ""))

    results = []
    for idx, acc in enumerate(accounts, start=1):
        if idx > 1:
            time.sleep(2)
        prefix = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        try:
            res = SmzdmCheckIn(
                cookie=acc["cookie"],
                proxy=acc["proxy"],
                sk=acc["sk"],
                enabled_tasks=enabled_tasks,
                max_retries=max_retries,
                enable_daily_follow=enable_daily_follow,
                allow_crowd_silver_5=allow_crowd_silver_5,
                crowd_keyword=crowd_keyword,
                comment_texts=comment_texts,
                state_store=state_store,
            ).run()
        except Exception as exc:
            res = f"签到异常: {SmzdmCheckIn._format_error(exc, max_retries)}"
        block = f"{prefix}{res}"
        print(block)
        print("-" * 24)
        results.append(block)

    content = "\n\n".join(results)
    title = os.getenv("SMZDM_NOTIFY_TITLE", "什么值得买每日签到").strip() or "什么值得买每日签到"
    send_notification(title, content)


if __name__ == "__main__":
    main()
