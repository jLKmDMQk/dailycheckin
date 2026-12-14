#!/usr/bin/env python3
"""
cron: 0 0 * * * *
new Env('吉利车况持续上报');

吉利 GRIC 车况持续采集与上报脚本 (青龙永久常驻低日志版)

特性:
- 仅轮询最全车况接口 GET /ms-vehicle-status/api/v2.0/vehicle/status/latest?latest=&target=new
- 每次获取到有效响应后, 将原始 JSON 响应体原样 POST 上报至 GEELY_REPORT_URL (去重与入库逻辑由服务端处理)
- 自适应轮询频率 (均可通过环境变量调整):
  * 行驶中 (speed > 0 / engineStatus == 0 / usageMode >= 3 / 非 P 挡): 默认 5s
  * 预热唤醒 (开门 / ACC 上电 / 电子手刹松开 / 车机通电): 默认 5s
  * 充电中 (chargerState / dcChargeSts / 充电枪充电 / 充电压流活跃): 默认 30s
  * 停车且 updateTime 未变化: 阶梯降频 5s -> 15s -> 30s -> 60s -> 180s -> 300s; 白天 (默认 06:30-23:30) 封顶 60s 作为蓝牙未连上时的兜底, 深夜放宽至 300s; 一旦 updateTime 变化或重新行驶立即切回 5s
  * 可选内置本地 HTTP 唤醒/休眠接口 (/wake, /sleep):
    - /wake: 配合 iOS 快捷指令「连接车机蓝牙 / CarPlay」触发, 毫秒级打断休眠并维持保底高频 (5s); 若车辆已在行驶中 (重连), 仅刷新保底不打断当前 5s 节拍
    - /sleep: 配合「断开车机蓝牙」触发, 仅取消 /wake 的人为保底高频, 绝不强制休眠——若行车中途蓝牙断开, 只要车辆仍为 driving/awake 照常 5s 采集不受任何影响
  * 触发 HTTP 429 限流时自动指数退避冷却 (30s -> 60s -> 120s -> 300s -> 600s)
- 三层凭证保活机制:
  1. 若配置了 refreshToken, 在 JWT 剩余有效期 < 24h 或遇到 401/过期码时自动调用 GRIC refresh/token 续期,
     并以 0600 权限原子持久化轮换后的最新 accessToken + refreshToken
  2. 配套 Surge 模块同时抓取 latest 请求头与 user/auth/(get|refresh)/token 响应体中的 refreshToken
  3. 凭证彻底失效无法自动续期时, 立即通过青龙 notify.py / Telegram 告警, 随后进入 5 分钟低频热重载等待,
     自动读取青龙 env.sh 中更新后的 GEELY_GRIC_AUTH, 手机重新抓包后无需重启脚本即可自动恢复
- 常驻运行建议:
  * 在青龙面板将该任务设为「单实例」+ 保活定时 0 0 * * * * (每小时检查一次), 仅产生 1 个日志文件
  * 请确认青龙 config.sh 中 CommandTimeoutTime 留空 (不限制超时), 避免常驻进程被超时强杀

环境变量说明:
1. GEELY_GRIC_AUTH (必填)
   - 推荐通过配套 Surge 模块自动写入 JSON, 包含 authorization、x-vehicle-identifier、refreshToken (可选但强烈建议) 及签名头;
     也支持直接粘贴原始抓包请求头文本。
2. GEELY_REPORT_URL (必填, 留空则仅采集打印不发 POST)
   - 你的车况入库接口地址, 例如 http://192.168.1.10:8080/api/status/save (默认直连, 不走外部代理)
3. 轮询频率与瞬时唤醒配置 (可选):
   - GEELY_POLL_DRIVING          行驶中/预热轮询秒数, 默认 5
   - GEELY_POLL_CHARGING         充电中轮询秒数, 默认 30
   - GEELY_POLL_IDLE_STEPS       停车且 updateTime 未变化时的阶梯退避秒数列表, 默认 5,15,30,60,180,300
   - GEELY_DAY_IDLE_MAX          白天停车最大轮询间隔秒数 (蓝牙没连上时的兜底), 默认 60; 设为 0 关闭分时段上限
   - GEELY_DAY_WINDOW            白天时段范围, 默认 06:30-23:30 (深夜自动放宽至阶梯最大值 300s)
   - GEELY_WAKE_PORT             本地 HTTP /wake 与 /sleep 唤醒接口监听端口, 默认 0 (关闭); 填端口如 18080 即开启
   - GEELY_WAKE_HOST             唤醒接口绑定地址, 默认 0.0.0.0
   - GEELY_WAKE_TOKEN            唤醒接口鉴权密钥 (可选, 支持 ?token= / X-Wake-Token / Authorization: Bearer)
   - GEELY_WAKE_BOOST_SECONDS    收到 /wake 后强制维持高频 (5s) 的保底秒数, 默认 120 (最大 600, 配合 /sleep 可安心设 300)
4. 运行与日志配置 (可选):
   - GEELY_RUN_SECONDS           运行时长秒数, 默认 -1 (永久常驻, 也支持 forever; 0=单次检查; 正整数=限时运行 N 秒)
   - GEELY_HEARTBEAT_SECONDS     运行心跳打印间隔秒数, 默认 1800 (30 分钟; 0=关闭)
   - GEELY_REFRESH_LEAD_SECONDS  JWT 提前自动续期阈值秒数, 默认 86400 (24 小时)
   - GEELY_AUTH_WAIT_INTERVAL    Token 彻底失效后的热重载检查间隔秒数, 默认 300 (5 分钟)
5. 告警与网络配置 (可选):
   - GEELY_ALERT_THRESHOLD       连续请求/上报失败触发告警的次数阈值, 默认 5
   - GEELY_ALERT_COOLDOWN        同类异常重复告警冷却秒数, 默认 3600 (1 小时)
   - GEELY_NOTIFY_TITLE          异常/恢复通知标题, 默认 吉利车况持续上报
   - GEELY_CAR_STATE_FILE        本地 Token 持久化路径, 默认脚本同目录 .ql_geely_car_state.json (权限 0600)
   - GEELY_ENV_FILE              青龙环境变量热重载文件路径, 默认自动探测 /ql/data/config/env.sh 与 /ql/config/env.sh
   - GEELY_GRIC_TSP_HOST         覆盖车况网关主机, 默认取认证配置 host 或 gric-hf-api.geely.com
   - GEELY_GRIC_CORE_HOST        覆盖认证网关主机, 默认 gric-api.geely.com
   - GEELY_GRIC_SIGN_KEY         覆盖 GRIC v2.1 HMAC-SHA256 签名密钥
   - GEELY_GRIC_PROXY            访问吉利网关的代理 (不影响上报内网数据库)
   - GEELY_REPORT_PROXY          上报数据库的代理 (默认留空直连且忽略系统代理)
   - GEELY_REPORT_HEADERS        上报数据库附加请求头 JSON (可选, 例如 {"Authorization": "Bearer ..."})
   - GEELY_REPORT_TIMEOUT        上报超时秒数, 默认 10
   - GEELY_GRIC_TIMEOUT          吉利接口超时秒数, 默认 15
   - GEELY_GRIC_INSECURE_TLS     设为 true 关闭吉利接口 TLS 校验
"""

import base64
from datetime import datetime
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse, urlsplit, urlunsplit
import uuid

import requests
import urllib3


LOCK_FILE = Path(__file__).resolve().with_name(".ql_geely_car_monitor.lock")
DEFAULT_STATE_FILE = Path(__file__).resolve().with_name(".ql_geely_car_state.json")
QL_ENV_CANDIDATES = (
    "/ql/data/config/env.sh",
    "/ql/config/env.sh",
)

_STOP_EVENT = threading.Event()


def _handle_stop_signal(_signum, _frame):
    _STOP_EVENT.set()


class WakeController:
    """线程安全的休眠打断与高频保底控制器, 供 /wake、/sleep 接口与主循环协作."""

    def __init__(self, default_boost_sec: int = 120):
        self.default_boost_sec = max(10, min(600, int(default_boost_sec)))
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self.wake_count = 0
        self.sleep_count = 0
        self.boost_until = 0.0

    def trigger(self, seconds: int | None = None, *, interrupt: bool = True) -> int:
        dur = self.default_boost_sec if seconds is None else max(10, min(600, int(seconds)))
        with self._lock:
            self.wake_count += 1
            self.boost_until = max(self.boost_until, time.monotonic() + dur)
        if interrupt:
            self._wake_event.set()
        return dur

    def clear_boost(self) -> bool:
        """仅清除 /wake 人为保底高频窗口, 不强制休眠, 不影响真实行驶/预热状态."""
        now = time.monotonic()
        with self._lock:
            self.sleep_count += 1
            had_boost = now < self.boost_until
            self.boost_until = 0.0
        return had_boost

    def boost_remaining(self) -> int:
        with self._lock:
            return max(0, int(self.boost_until - time.monotonic()))

    def is_boost_active(self) -> bool:
        with self._lock:
            return time.monotonic() < self.boost_until

    def wait(self, timeout: float) -> str:
        """等待 timeout 秒; 收到 /wake 毫秒级返回 'wake', 收到停止信号返回 'stop'."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if _STOP_EVENT.is_set():
                return "stop"
            if self._wake_event.is_set():
                self._wake_event.clear()
                return "wake"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "timeout"
            if self._wake_event.wait(min(1.0, remaining)):
                self._wake_event.clear()
                return "stop" if _STOP_EVENT.is_set() else "wake"


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_wake_server(
    *,
    host: str,
    port: int,
    token: str,
    wake_ctrl: WakeController,
    scheduler,
    status_provider,
) -> ReusableThreadingHTTPServer:
    """启动轻量后台 HTTP 唤醒与状态查询服务 (/wake, /sleep, /health, /status)."""
    expected_token = (token or "").strip()

    class WakeRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _write_json(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _is_authorized(self, query_params: dict[str, list[str]]) -> bool:
            if not expected_token:
                return True
            cand = (query_params.get("token") or [""])[0].strip()
            if not cand:
                cand = (self.headers.get("X-Wake-Token") or "").strip()
            if not cand:
                auth_hdr = (self.headers.get("Authorization") or "").strip()
                if auth_hdr.lower().startswith("bearer "):
                    cand = auth_hdr[7:].strip()
            return bool(cand) and hmac.compare_digest(cand, expected_token)

        def _handle(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)
            if not self._is_authorized(qs):
                self._write_json(401, {"ok": False, "msg": "unauthorized"})
                return

            if route in ("/wake", "/api/wake"):
                sec_raw = (qs.get("seconds") or qs.get("boost") or [""])[0].strip()
                sec_override = int(sec_raw) if sec_raw.isdigit() else None
                cur_state = scheduler.get_last_state()
                already_driving = cur_state == "driving"
                dur = wake_ctrl.trigger(sec_override, interrupt=not already_driving)
                scheduler.reset_idle()
                if already_driving:
                    log(f"收到 {route} 唤醒请求（当前行驶中，仅刷新保底 {dur}s，不打断 {scheduler.driving_sec}s 节拍）")
                else:
                    log(f"收到 {route} 唤醒请求，立即打断休眠并维持 {scheduler.driving_sec}s 高频 {dur}s")
                snap = status_provider()
                self._write_json(
                    200,
                    {
                        "ok": True,
                        "msg": "boost_refreshed" if already_driving else "woken",
                        "interrupted": not already_driving,
                        "boost_seconds": dur,
                        "driving_interval": scheduler.driving_sec,
                        "state": snap.get("state"),
                    },
                )
                return

            if route in ("/sleep", "/api/sleep"):
                had_boost = wake_ctrl.clear_boost()
                cur_state = scheduler.get_last_state()
                vehicle_active = cur_state in ("driving", "awake")
                if vehicle_active:
                    log(f"收到 {route} 请求：仅清除唤醒保底，车辆仍处于 {cur_state}，继续保持 {scheduler.driving_sec}s 高频")
                    msg = "boost_cleared_vehicle_active"
                else:
                    if had_boost:
                        log(f"收到 {route} 请求：已提前结束唤醒保底，将按正常停车阶梯降频")
                    msg = "boost_cleared"
                self._write_json(
                    200,
                    {
                        "ok": True,
                        "msg": msg,
                        "had_boost": had_boost,
                        "vehicle_active": vehicle_active,
                        "state": cur_state or "starting",
                    },
                )
                return

            if route in ("/health", "/status"):
                self._write_json(200, status_provider())
                return

            self._write_json(404, {"ok": False, "msg": "not found"})

        def do_GET(self):
            self._handle()

        def do_POST(self):
            content_len = int(self.headers.get("Content-Length") or 0)
            if content_len > 0:
                self.rfile.read(min(content_len, 4096))
            self._handle()

    server = ReusableThreadingHTTPServer((host, port), WakeRequestHandler)
    thread = threading.Thread(target=server.serve_forever, name="geely-wake-http", daemon=True)
    thread.start()
    return server


def log(msg: str) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def parse_int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def parse_run_seconds(default: int = -1) -> int:
    raw = (os.getenv("GEELY_RUN_SECONDS") or "").strip().lower()
    if not raw:
        return default
    if raw in ("forever", "infinite", "inf", "always"):
        return -1
    try:
        val = int(raw)
        return -1 if val < 0 else val
    except ValueError:
        return default


def parse_idle_steps(raw: str | None = None) -> tuple[int, ...]:
    text = (raw if raw is not None else os.getenv("GEELY_POLL_IDLE_STEPS") or "").strip()
    default_steps = (5, 15, 30, 60, 180, 300)
    if not text:
        return default_steps
    steps = []
    for part in text.replace(";", ",").split(","):
        item = part.strip()
        if not item:
            continue
        try:
            sec = int(item)
            if sec >= 1:
                steps.append(sec)
        except ValueError:
            continue
    return tuple(steps) if steps else default_steps


def resolve_tls_verify(env_key: str) -> bool:
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def mask_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    parts = urlsplit(raw_url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    netloc = f"***@{host}" if (parts.username or parts.password) else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def mask_secret(val: str, head: int = 4, tail: int = 4) -> str:
    text = str(val or "").strip()
    if not text:
        return "无"
    if len(text) <= head + tail + 2:
        return "***"
    return f"{text[:head]}...{text[-tail:]}"


def fingerprint_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:24]


def decode_jwt_exp(token: str) -> int | None:
    raw = str(token or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    parts = raw.split(".")
    if len(parts) < 2:
        return None
    payload_b64 = parts[1]
    pad = "=" * ((4 - len(payload_b64) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + pad)
        data = json.loads(decoded.decode("utf-8"))
        exp = data.get("exp")
        return int(exp) if exp is not None else None
    except Exception:
        return None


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
                log(f"加载青龙通知模块 {file_path} 失败: {type(exc).__name__}")
    try:
        module = importlib.import_module("notify")
        if hasattr(module, "send"):
            if isinstance(getattr(module, "push_config", None), dict):
                module.push_config["HITOKOTO"] = False
            return module.send, "notify"
    except ImportError:
        pass
    return None, ""


def _call_ql_notify(send_fn, title: str, content: str) -> list[str]:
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


def _send_tg_direct(title: str, content: str, retry_delays: tuple[int, ...]) -> bool:
    tg_token = (os.getenv("TG_BOT_TOKEN") or "").strip()
    tg_user_id = (os.getenv("TG_USER_ID") or "").strip()
    if not (tg_token and tg_user_id):
        log("通知推送: 未找到青龙 notify.py 且未配置 TG_BOT_TOKEN/TG_USER_ID，仅输出日志")
        print(f"=== {title} ===\n{content}", flush=True)
        return True

    api_host = (os.getenv("TG_API_HOST") or "https://api.telegram.org").strip().rstrip("/")
    if not api_host.startswith(("http://", "https://")):
        api_host = f"https://{api_host}"
    tg_proxy = (os.getenv("TG_PROXY") or "").strip()
    proxies = {"http": tg_proxy, "https": tg_proxy} if tg_proxy else None
    for attempt in range(len(retry_delays) + 1):
        try:
            resp = requests.post(
                f"{api_host}/bot{tg_token}/sendMessage",
                data={"chat_id": tg_user_id, "text": f"{title}\n\n{content}"},
                proxies=proxies,
                timeout=15,
            )
            resp.raise_for_status()
            log("通知推送: 已通过 Telegram Bot 发送")
            return True
        except Exception as exc:
            if attempt < len(retry_delays):
                delay = retry_delays[attempt]
                log(f"Telegram 推送失败 ({type(exc).__name__})，{delay}s 后重试")
                _STOP_EVENT.wait(delay)
                if _STOP_EVENT.is_set():
                    return False
                continue
            log(f"Telegram 推送失败: {type(exc).__name__}")
            return False
    return False


def send_notification(title: str, content: str) -> bool:
    notify_retry_delays = (3, 6, 12)
    send_fn, source = load_ql_notify()
    if send_fn is None:
        return _send_tg_direct(title, content, notify_retry_delays)

    for attempt in range(len(notify_retry_delays) + 1):
        thread_errors = []
        try:
            thread_errors = _call_ql_notify(send_fn, title, content)
        except Exception as exc:
            err_desc = type(exc).__name__
        else:
            if not thread_errors:
                log(f"通知推送: 已通过 {source} 发送")
                return True
            err_desc = ", ".join(thread_errors)
        if attempt < len(notify_retry_delays):
            delay = notify_retry_delays[attempt]
            log(f"通知推送失败 ({source}, {err_desc})，{delay}s 后重试")
            _STOP_EVENT.wait(delay)
            if _STOP_EVENT.is_set():
                return False
            continue
        log(f"通知推送失败 ({source}): {err_desc}")
        return False
    return False


def acquire_lock(wait_seconds: int = 0):
    lock_fh = open(LOCK_FILE, "w", encoding="utf-8")
    deadline = time.monotonic() + max(0, wait_seconds)
    while True:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock_fh.seek(0)
            lock_fh.truncate()
            lock_fh.write(str(os.getpid()))
            lock_fh.flush()
            return lock_fh
        except BlockingIOError:
            if time.monotonic() >= deadline or _STOP_EVENT.is_set():
                lock_fh.close()
                return None
            _STOP_EVENT.wait(1)


class TokenStateStore:
    """0600 权限本地原子持久化文件, 保存 GRIC 轮换后的最新 accessToken 与 refreshToken."""

    def __init__(self, path: str | Path | None = None):
        env_path = (os.getenv("GEELY_CAR_STATE_FILE") or "").strip()
        self.path = Path(path or env_path or DEFAULT_STATE_FILE)

    def load(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self, state: dict) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_name(f"{self.path.name}.tmp.{os.getpid()}")
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
            return True
        except OSError as exc:
            log(f"警告: 保存 Token 状态文件失败 ({type(exc).__name__})")
            return False


def parse_auth_env(raw: str) -> dict:
    text = str(raw or "").strip()
    if not text:
        return {}
    if text.startswith(("{", "[")):
        try:
            data = json.loads(text)
            if isinstance(data, list) and data and isinstance(data[0], dict):
                return data[0]
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

    parsed = {}
    for line in text.splitlines():
        item = line.strip()
        if not item or ":" not in item:
            continue
        if item.upper().startswith(("GET ", "POST ", "PUT ", "DELETE ")):
            continue
        k, v = item.split(":", 1)
        key = k.strip().lower()
        val = v.strip()
        if key and val and key not in ("x-signature", "x-timestamp", "x-api-signature-nonce"):
            parsed[key] = val
    return parsed


def read_env_var_from_shell_file(file_path: str | Path, var_names: tuple[str, ...]) -> str:
    """安全解析青龙 env.sh 中的 export VAR=... 定义 (不执行 shell)."""
    path = Path(file_path)
    if not path.is_file():
        return ""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""

    latest_values: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            body = line[7:].strip()
        else:
            body = line
        matched_name = None
        for name in var_names:
            if body.startswith(f"{name}="):
                matched_name = name
                break
        if not matched_name:
            continue
        try:
            tokens = shlex.split(body, posix=True)
            if tokens and tokens[0].startswith(f"{matched_name}="):
                latest_values[matched_name] = tokens[0].split("=", 1)[1]
                continue
        except ValueError:
            pass
        val = body.split("=", 1)[1].strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        latest_values[matched_name] = val

    for name in var_names:
        if latest_values.get(name):
            return latest_values[name].strip()
    return ""


def load_latest_auth_raw(env_file_override: str = "") -> str:
    candidates = []
    custom = (env_file_override or os.getenv("GEELY_ENV_FILE") or "").strip()
    if custom:
        candidates.append(custom)
    candidates.extend(QL_ENV_CANDIDATES)
    for path in candidates:
        val = read_env_var_from_shell_file(path, ("GEELY_GRIC_AUTH", "GEELY_GRIC_HEADERS"))
        if val:
            return val
    return (os.getenv("GEELY_GRIC_AUTH") or os.getenv("GEELY_GRIC_HEADERS") or "").strip()


def _safe_float(val) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return None


def classify_vehicle_state(payload: dict) -> tuple[str, str, dict]:
    """
    基于吉利 GRIC v2.0 latest 实车响应判断车辆状态: driving / charging / awake / parked.

    关键实车字段极性 (已对照实车停放数据与社区解析验证):
    - basic.speed: > 0 且 < 65535 (0xFFFF 为休眠哨兵无效值) -> 行驶中
    - basic.engineStatus: "0" / "running" / "engine_running" 为运行中; "1" 为已熄火
    - basic.usageMode: "0"/"1" 停放休眠, "2" ACC 电源 (awake), "3"/"4"/"13" Active/Driving
    - drivingBehaviourStatus.gearAutoStatus: "0" 为 P/停车, 非 0 为挂挡行驶
    - runningStatus.engineEnableRunning: "true" 为发动机使能运行
    - electricVehicleStatus.chargeSts: 停放未插枪时可为 "1", 不能单独作为充电依据;
      需看 chargerState / dcChargeSts / statusOfChargerConnection=="3" / chargeUAct+chargeIAct
    - awake 预热: 任一车门/尾门/机盖打开、ACC 上电 (usageMode=="2")、电子手刹松开 (epb=="0") 或 powerMode!=0
      (不单独依赖未锁车 centralLockingStatus=="0", 避免地库不锁车整晚误持高频)
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return "parked", "", {}
    if isinstance(data.get("vehicleStatus"), dict):
        data = data["vehicleStatus"]

    update_time = str(data.get("updateTime") or "").strip()
    basic = data.get("basic") if isinstance(data.get("basic"), dict) else {}
    if not basic and isinstance(data.get("basicVehicleStatus"), dict):
        basic = data["basicVehicleStatus"]
    ev = data.get("electricVehicleStatus") if isinstance(data.get("electricVehicleStatus"), dict) else {}
    running = data.get("runningStatus") if isinstance(data.get("runningStatus"), dict) else {}
    behaviour = data.get("drivingBehaviourStatus") if isinstance(data.get("drivingBehaviourStatus"), dict) else {}
    safety = data.get("drivingSafetyStatus") if isinstance(data.get("drivingSafetyStatus"), dict) else {}
    tem = data.get("temStatus") if isinstance(data.get("temStatus"), dict) else {}

    speed = _safe_float(basic.get("speed"))
    engine_status = str(basic.get("engineStatus") if basic.get("engineStatus") is not None else "").strip().lower()
    usage_mode = str(basic.get("usageMode") if basic.get("usageMode") is not None else "").strip().lower()
    gear_status = str(
        behaviour.get("gearAutoStatus") if behaviour.get("gearAutoStatus") is not None else ""
    ).strip().lower()
    engine_enable = str(
        running.get("engineEnableRunning") if running.get("engineEnableRunning") is not None else ""
    ).strip().lower()

    charger_state = str(ev.get("chargerState") if ev.get("chargerState") is not None else "").strip().lower()
    dc_charge_sts = str(ev.get("dcChargeSts") if ev.get("dcChargeSts") is not None else "").strip().lower()
    charger_conn = str(
        ev.get("statusOfChargerConnection") if ev.get("statusOfChargerConnection") is not None else ""
    ).strip().lower()
    charge_u = _safe_float(ev.get("chargeUAct"))
    charge_i = _safe_float(ev.get("chargeIAct"))

    is_driving = False
    if speed is not None and 0.0 < speed < 65535.0:
        is_driving = True
    elif engine_status in ("0", "running", "engine_running"):
        is_driving = True
    elif usage_mode in ("3", "4", "13", "active", "driving"):
        is_driving = True
    elif gear_status and gear_status not in ("0", "p", "park", "none", "null", "false"):
        is_driving = True
    elif engine_enable == "true":
        is_driving = True

    idle_zero = ("", "0", "false", "none", "null")
    is_charging = False
    if charger_state not in idle_zero:
        is_charging = True
    elif dc_charge_sts not in idle_zero:
        is_charging = True
    elif charger_conn in ("3", "charging"):
        is_charging = True
    elif (
        charge_u is not None
        and charge_u > 10.0
        and charge_i is not None
        and abs(charge_i) > 0.5
    ):
        is_charging = True

    door_open_keys = (
        "doorOpenStatusDriver",
        "doorOpenStatusPassenger",
        "doorOpenStatusDriverRear",
        "doorOpenStatusPassengerRear",
        "trunkOpenStatus",
        "engineHoodOpenStatus",
    )
    any_door_open = any(
        str(safety.get(k) if safety.get(k) is not None else "").strip().lower() not in idle_zero
        for k in door_open_keys
    )
    epb_status = str(
        safety.get("electricParkBrakeStatus") if safety.get("electricParkBrakeStatus") is not None else ""
    ).strip().lower()
    power_mode = str(tem.get("powerMode") if tem.get("powerMode") is not None else "").strip().lower()
    is_awake = (
        any_door_open
        or usage_mode in ("2", "convenience")
        or epb_status == "0"
        or power_mode not in idle_zero
    )

    if is_driving:
        state = "driving"
    elif is_charging:
        state = "charging"
    elif is_awake:
        state = "awake"
    else:
        state = "parked"

    summary = {
        "speed": speed if (speed is not None and speed < 65535.0) else 0.0,
        "soc": ev.get("chargeLevel"),
        "fuel_pct": running.get("fuelLevelPct"),
        "usage_mode": usage_mode or "-",
        "engine_status": engine_status or "-",
        "charger_state": charger_state or "-",
    }
    return state, update_time, summary


class GeelyGricClient:
    DEFAULT_TSP_HOST = "gric-hf-api.geely.com"
    DEFAULT_CORE_HOST = "gric-api.geely.com"
    DEFAULT_SIGN_KEY = "e70024ed24bda3cbd4a6295ed3fac5aa"
    SIGNATURE_VERSION = "2.1"

    LATEST_PATH = "/ms-vehicle-status/api/v2.0/vehicle/status/latest"
    LATEST_QUERY = "latest=&target=new"
    REFRESH_PATH = "/ms-midground-user/api/v1.0/user/auth/refresh/token"

    AUTH_ERROR_CODES = frozenset({"00A12", "00A17", "1018P061", "1018P062", "1018P063"})
    RATE_LIMIT_CODES = frozenset({"00A09", "429", "42900"})

    SIGNED_HEADER_KEYS = (
        "accept-language",
        "authorization",
        "x-api-signature-nonce",
        "x-api-signature-version",
        "x-app-id",
        "x-app-version",
        "x-device-brand",
        "x-device-id",
        "x-device-model",
        "x-device-os-version",
        "x-platform",
        "x-sales-platform",
        "x-tenant-id",
        "x-timestamp",
        "x-tsp-platform",
        "x-vehicle-brand",
        "x-vehicle-identifier",
        "x-vehicle-series",
    )

    def __init__(
        self,
        auth_cfg: dict,
        *,
        env_fp: str,
        state_store: TokenStateStore,
        tsp_host: str = "",
        core_host: str = "",
        sign_key: str = "",
        proxy: str = "",
        timeout: int = 15,
    ):
        self.state_store = state_store
        self.tsp_host_override = tsp_host
        self.core_host_override = core_host
        self.sign_key_override = sign_key
        self.proxy = (proxy or "").strip()
        self.timeout = max(5, int(timeout))
        self.verify_tls = resolve_tls_verify("GEELY_GRIC_INSECURE_TLS")

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

        self.env_fp = ""
        self.authorization = ""
        self.refresh_token = ""
        self.vehicle_identifier = ""
        self.vehicle_series = ""
        self.device_id = ""
        self.tenant_id = "GEELY"
        self.sales_platform = "GEELY"
        self.vehicle_brand = "GEELY"
        self.tsp_platform = "2"
        self.app_id = "GEELYCNCH001M0001"
        self.app_version = "2.0.0"
        self.platform = "iOS"
        self.device_brand = "Apple"
        self.device_model = "iPhone"
        self.device_os_version = "18.0"
        self.accept_language = "zh_CN"
        self.tsp_host = self.DEFAULT_TSP_HOST
        self.core_host = self.DEFAULT_CORE_HOST
        self.sign_key = self.DEFAULT_SIGN_KEY

        self.apply_config(auth_cfg, env_fp=env_fp, merge_state=True)

    @staticmethod
    def _normalize_host(raw: str) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        if "://" in text:
            text = urlparse(text).hostname or ""
        text = text.split("/", 1)[0].strip().lower()
        if text and (text == "geely.com" or text.endswith(".geely.com")):
            return text
        return ""

    def apply_config(self, auth_cfg: dict, *, env_fp: str, merge_state: bool = True) -> None:
        cfg = {
            str(k).strip().lower(): str(v).strip()
            for k, v in (auth_cfg or {}).items()
            if v is not None and str(v).strip()
        }
        self.env_fp = env_fp
        self.authorization = cfg.get("authorization") or cfg.get("accesstoken") or cfg.get("token") or ""
        self.refresh_token = cfg.get("refreshtoken") or cfg.get("refresh_token") or ""
        self.vehicle_identifier = cfg.get("x-vehicle-identifier") or cfg.get("vehicle_identifier") or ""
        self.vehicle_series = cfg.get("x-vehicle-series") or cfg.get("vehicle_series") or ""
        self.device_id = cfg.get("x-device-id") or cfg.get("device_id") or str(uuid.uuid4())
        self.tenant_id = cfg.get("x-tenant-id") or cfg.get("tenant_id") or "GEELY"
        self.sales_platform = cfg.get("x-sales-platform") or cfg.get("sales_platform") or self.tenant_id
        self.vehicle_brand = cfg.get("x-vehicle-brand") or cfg.get("vehicle_brand") or self.tenant_id
        self.tsp_platform = cfg.get("x-tsp-platform") or cfg.get("tsp_platform") or "2"
        self.app_id = cfg.get("x-app-id") or cfg.get("app_id") or "GEELYCNCH001M0001"
        self.app_version = cfg.get("x-app-version") or cfg.get("app_version") or "2.0.0"
        self.platform = cfg.get("x-platform") or cfg.get("platform") or "iOS"
        self.device_brand = cfg.get("x-device-brand") or cfg.get("device_brand") or (
            "Apple" if self.platform.lower() == "ios" else "Android"
        )
        self.device_model = cfg.get("x-device-model") or cfg.get("device_model") or (
            "iPhone" if self.platform.lower() == "ios" else "Android"
        )
        self.device_os_version = cfg.get("x-device-os-version") or cfg.get("device_os_version") or (
            "18.0" if self.platform.lower() == "ios" else "14"
        )
        self.accept_language = cfg.get("accept-language") or "zh_CN"

        cfg_host = self._normalize_host(cfg.get("tsp_host") or cfg.get("host") or "")
        self.tsp_host = self._normalize_host(self.tsp_host_override) or cfg_host or self.DEFAULT_TSP_HOST
        self.core_host = self._normalize_host(self.core_host_override) or self.DEFAULT_CORE_HOST
        self.sign_key = (self.sign_key_override or cfg.get("sign_key") or self.DEFAULT_SIGN_KEY).strip()

        if merge_state:
            saved = self.state_store.load()
            if saved.get("env_fp") == env_fp:
                saved_access = str(saved.get("authorization") or "").strip()
                saved_refresh = str(saved.get("refreshToken") or "").strip()
                if saved_access:
                    self.authorization = saved_access
                if saved_refresh:
                    self.refresh_token = saved_refresh

    def token_ttl_seconds(self) -> int | None:
        exp = decode_jwt_exp(self.authorization)
        if exp is None:
            return None
        return exp - int(time.time())

    @staticmethod
    def _canonical_query(query: str) -> str:
        if not query:
            return ""
        pairs = []
        for part in query.split("&"):
            if not part:
                continue
            k, _, v = part.partition("=")
            v = v.replace("*", "%2A").replace("%2F", "/").replace("%3F", "?")
            pairs.append((k, v))
        pairs.sort(key=lambda item: item[0])
        return "&".join(f"{k}={v}" for k, v in pairs)

    def _build_signed_headers(
        self,
        *,
        method: str,
        path: str,
        query: str = "",
        body_bytes: bytes = b"",
        include_auth: bool = True,
        include_vehicle: bool = True,
    ) -> dict[str, str]:
        signed = {
            "accept-language": self.accept_language,
            "x-api-signature-nonce": str(uuid.uuid4()),
            "x-api-signature-version": self.SIGNATURE_VERSION,
            "x-app-id": self.app_id,
            "x-app-version": self.app_version,
            "x-device-brand": self.device_brand,
            "x-device-id": self.device_id,
            "x-device-model": self.device_model,
            "x-device-os-version": self.device_os_version,
            "x-platform": self.platform,
            "x-sales-platform": self.sales_platform,
            "x-tenant-id": self.tenant_id,
            "x-timestamp": str(int(time.time() * 1000)),
            "x-tsp-platform": self.tsp_platform,
            "x-vehicle-brand": self.vehicle_brand,
        }
        if include_auth and self.authorization:
            signed["authorization"] = self.authorization
        if include_vehicle:
            if self.vehicle_identifier:
                signed["x-vehicle-identifier"] = self.vehicle_identifier
            if self.vehicle_series:
                signed["x-vehicle-series"] = self.vehicle_series

        signed = {k: v for k, v in signed.items() if k in self.SIGNED_HEADER_KEYS and v}
        lines = [f"{k}:{v}" for k, v in sorted(signed.items())]
        canon_query = self._canonical_query(query)
        if canon_query:
            lines.append(canon_query)
        if body_bytes:
            body_md5 = base64.b64encode(hashlib.md5(body_bytes).digest()).decode("ascii")
            lines.append(body_md5)
        lines.append(method.upper())
        lines.append(path)
        canonical_str = "\n".join(lines)

        sig = base64.b64encode(
            hmac.new(self.sign_key.encode("utf-8"), canonical_str.encode("utf-8"), hashlib.sha256).digest()
        ).decode("ascii")

        headers = dict(signed)
        headers["x-signature"] = sig
        headers["accept"] = "application/json; charset=UTF-8"
        if body_bytes:
            headers["content-type"] = "application/json; charset=UTF-8"
        return headers

    def is_auth_error(self, status_code: int, payload: dict | None) -> bool:
        if status_code == 401:
            return True
        if isinstance(payload, dict):
            code = str(payload.get("code") or "").strip().upper()
            if code in self.AUTH_ERROR_CODES:
                return True
        return False

    def is_rate_limited(self, status_code: int, payload: dict | None) -> bool:
        if status_code == 429:
            return True
        if isinstance(payload, dict):
            code = str(payload.get("code") or "").strip().upper()
            if code in self.RATE_LIMIT_CODES:
                return True
        return False

    def refresh_access_token(self) -> tuple[bool, str]:
        """调用 GRIC refresh/token 轮换新 token 对, 并立即原子落盘."""
        if not self.refresh_token:
            return False, "未配置 refreshToken"

        body_bytes = json.dumps({"refreshToken": self.refresh_token}, separators=(",", ":")).encode("utf-8")
        headers = self._build_signed_headers(
            method="POST",
            path=self.REFRESH_PATH,
            body_bytes=body_bytes,
            include_auth=False,
            include_vehicle=False,
        )
        url = f"https://{self.core_host}{self.REFRESH_PATH}"
        try:
            resp = self.session.post(
                url,
                data=body_bytes,
                headers=headers,
                timeout=self.timeout,
                verify=self.verify_tls,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            return False, f"续期网络异常 ({type(exc).__name__})"

        try:
            payload = resp.json()
        except ValueError:
            return False, f"续期响应非 JSON (HTTP {resp.status_code})"

        data = payload.get("data") if isinstance(payload, dict) else None
        new_access = str((data or {}).get("accessToken") or "").strip() if isinstance(data, dict) else ""
        new_refresh = str((data or {}).get("refreshToken") or "").strip() if isinstance(data, dict) else ""
        if resp.status_code != 200 or not new_access:
            code = payload.get("code") if isinstance(payload, dict) else ""
            msg = payload.get("msg") or payload.get("message") if isinstance(payload, dict) else ""
            return False, f"续期被拒 (HTTP {resp.status_code}, code={code}, msg={msg})"

        self.authorization = new_access
        if new_refresh:
            self.refresh_token = new_refresh

        self.state_store.save(
            {
                "env_fp": self.env_fp,
                "authorization": self.authorization,
                "refreshToken": self.refresh_token,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        ttl = self.token_ttl_seconds()
        ttl_desc = f"剩余约 {ttl // 3600}h" if ttl is not None and ttl > 0 else "已更新"
        return True, f"续期成功 ({ttl_desc}，已持久化)"

    def _classify_latest_response(
        self,
        status_code: int,
        raw_bytes: bytes,
        payload: dict | None,
    ) -> tuple[str, int, bytes, dict | None, str]:
        if self.is_auth_error(status_code, payload):
            code = payload.get("code") if isinstance(payload, dict) else ""
            msg = payload.get("msg") or payload.get("message") if isinstance(payload, dict) else ""
            return "auth_error", status_code, raw_bytes, payload, f"HTTP {status_code} code={code} {msg}".strip()

        if self.is_rate_limited(status_code, payload):
            return "rate_limit", status_code, raw_bytes, payload, f"HTTP {status_code} 触发限流"

        if status_code != 200 or not isinstance(payload, dict):
            return "error", status_code, raw_bytes, payload, f"HTTP {status_code} 响应异常"

        code = str(payload.get("code") if payload.get("code") is not None else "").strip()
        if code and code not in ("0", "200", "00000"):
            msg = payload.get("msg") or payload.get("message") or ""
            return "error", status_code, raw_bytes, payload, f"业务异常 code={code} msg={msg}"

        if not isinstance(payload.get("data"), dict):
            return "error", status_code, raw_bytes, payload, "响应缺少 data 对象"

        return "ok", status_code, raw_bytes, payload, ""

    def fetch_latest(self) -> tuple[str, int, bytes, dict | None, str]:
        """
        拉取 latest 车况接口.
        返回: (status_kind, http_status, raw_body_bytes, parsed_json, err_desc)
        status_kind: 'ok' | 'auth_error' | 'rate_limit' | 'error'
        """
        if not self.authorization:
            return "auth_error", 0, b"", None, "缺少 authorization"
        if not self.vehicle_identifier:
            return "error", 0, b"", None, "缺少 x-vehicle-identifier"

        headers = self._build_signed_headers(
            method="GET",
            path=self.LATEST_PATH,
            query=self.LATEST_QUERY,
            include_auth=True,
            include_vehicle=True,
        )
        url = f"https://{self.tsp_host}{self.LATEST_PATH}?{self.LATEST_QUERY}"
        try:
            resp = self.session.get(
                url,
                headers=headers,
                timeout=self.timeout,
                verify=self.verify_tls,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            self.session.close()
            return "error", 0, b"", None, f"请求吉利网关异常 ({type(exc).__name__})"

        raw_bytes = resp.content
        try:
            payload = resp.json()
        except ValueError:
            payload = None

        return self._classify_latest_response(resp.status_code, raw_bytes, payload)

    def close(self) -> None:
        self.session.close()


class StatusReporter:
    """原样 POST 转发吉利 latest 原始 JSON 到用户数据库接口 (默认直连, 不走外部代理)."""

    def __init__(self, url: str, *, proxy: str = "", timeout: int = 10, extra_headers: dict | None = None):
        self.url = (url or "").strip()
        self.timeout = max(3, int(timeout))
        self.extra_headers = dict(extra_headers or {})
        self.session = requests.Session()
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
        else:
            # 上报地址通常为局域网内网服务，默认忽略环境代理直连
            self.session.trust_env = False

    def post_raw(self, raw_bytes: bytes) -> tuple[bool, str]:
        if not self.url:
            return True, "dry-run"
        headers = {"Content-Type": "application/json; charset=utf-8"}
        headers.update(self.extra_headers)
        try:
            resp = self.session.post(
                self.url,
                data=raw_bytes,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            self.session.close()
            return False, f"上报连接失败 ({type(exc).__name__})"

        if 200 <= resp.status_code < 300:
            return True, f"HTTP {resp.status_code}"
        snippet = (resp.text or "").strip().replace("\n", " ")[:120]
        return False, f"HTTP {resp.status_code} {snippet}".strip()

    def close(self) -> None:
        self.session.close()


class AlertManager:
    """按故障类型做冷却去重, 故障恢复后补发一次恢复通知."""

    def __init__(self, title: str, cooldown: int):
        self.title = title
        self.cooldown = max(0, int(cooldown))
        self.active_faults: dict[str, float] = {}

    def trigger(self, fault_key: str, body: str) -> None:
        now = time.monotonic()
        last_ts = self.active_faults.get(fault_key)
        if last_ts is not None and (self.cooldown > 0 and now - last_ts < self.cooldown):
            return
        log(f"[告警] {fault_key}: {body.splitlines()[0]}")
        sent = send_notification(f"{self.title} - 异常告警", body)
        if sent or last_ts is None:
            self.active_faults[fault_key] = now

    def resolve(self, fault_key: str, recovery_msg: str) -> None:
        if fault_key not in self.active_faults:
            return
        del self.active_faults[fault_key]
        log(f"[恢复] {fault_key}: {recovery_msg}")
        send_notification(f"{self.title} - 已恢复", recovery_msg)


def parse_time_window(raw: str | None = None) -> tuple[int, int] | None:
    text = (raw if raw is not None else os.getenv("GEELY_DAY_WINDOW") or "06:30-23:30").strip()
    if not text or text.lower() in ("none", "off", "0"):
        return None
    parts = text.split("-", 1)
    if len(parts) != 2:
        return (6 * 60 + 30, 23 * 60 + 30)
    parsed = []
    for part in parts:
        hm = part.strip().split(":", 1)
        if len(hm) != 2 or not hm[0].isdigit() or not hm[1].isdigit():
            return (6 * 60 + 30, 23 * 60 + 30)
        h, m = int(hm[0]), int(hm[1])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return (6 * 60 + 30, 23 * 60 + 30)
        parsed.append(h * 60 + m)
    if parsed[0] == parsed[1]:
        return None
    return (parsed[0], parsed[1])


def is_in_day_window(now_dt: datetime, window: tuple[int, int] | None) -> bool:
    if window is None:
        return False
    start_min, end_min = window
    cur_min = now_dt.hour * 60 + now_dt.minute
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


def seconds_until_day_start(now_dt: datetime, window: tuple[int, int] | None) -> int | None:
    if window is None:
        return None
    start_min = window[0]
    cur_sec = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
    start_sec = start_min * 60
    delta = start_sec - cur_sec
    if delta <= 0:
        delta += 86400
    return delta


class AdaptiveScheduler:
    """
    自适应轮询调度器:
    - driving / awake: poll_driving (默认 5s)
    - charging: poll_charging (默认 30s; /wake 保底高频期间维持 5s)
    - parked:
        * /wake 保底高频期间 -> 强制维持 poll_driving (5s)
        * 首次 / 刚从行驶或充电切回停车 / updateTime 发生变化 -> 重置到 idle_steps[0] (5s)
        * updateTime 连续未变化 -> 逐步推进 idle_steps (5 -> 15 -> 30 -> 60 -> 180 -> 300)
        * 白天时段 (GEELY_DAY_WINDOW, 默认 06:30-23:30) 封顶 GEELY_DAY_IDLE_MAX (默认 60s),
          作为蓝牙未连上时的兜底; 深夜放宽到 300s 且在临近白天边界时自动截断长睡
    - 429 限流: 指数冷却 (30 -> 60 -> 120 -> 300 -> 600), 恢复成功即清零
    """

    RATE_LIMIT_STEPS = (30, 60, 120, 300, 600)

    def __init__(
        self,
        *,
        driving_sec: int,
        charging_sec: int,
        idle_steps: tuple[int, ...],
        day_idle_max: int = 60,
        day_window: tuple[int, int] | None = (6 * 60 + 30, 23 * 60 + 30),
    ):
        self.driving_sec = max(1, int(driving_sec))
        self.charging_sec = max(1, int(charging_sec))
        self.idle_steps = idle_steps or (5, 15, 30, 60, 180, 300)
        self.day_idle_max = max(0, int(day_idle_max))
        self.day_window = day_window
        self._lock = threading.Lock()
        self.idle_index = 0
        self.rate_limit_index = 0
        self.last_state: str | None = None
        self.last_update_time: str = ""

    def get_last_state(self) -> str | None:
        with self._lock:
            return self.last_state

    def reset_idle(self) -> None:
        with self._lock:
            self.idle_index = 0

    def on_success(
        self,
        state: str,
        update_time: str,
        *,
        boost_active: bool = False,
        now_dt: datetime | None = None,
    ) -> tuple[int, bool]:
        """返回 (下一次等待秒数, 是否发生状态或 updateTime 变化)."""
        now_local = now_dt or datetime.now()
        with self._lock:
            self.rate_limit_index = 0
            state_changed = self.last_state != state
            time_changed = bool(update_time and update_time != self.last_update_time)

            if state in ("driving", "awake"):
                self.idle_index = 0
                interval = self.driving_sec
            elif state == "charging":
                self.idle_index = 0
                interval = self.driving_sec if boost_active else self.charging_sec
            elif boost_active:
                self.idle_index = 0
                interval = self.driving_sec
            else:
                if self.last_state is None or self.last_state != "parked" or time_changed:
                    self.idle_index = 0
                else:
                    self.idle_index = min(self.idle_index + 1, len(self.idle_steps) - 1)
                interval = self.idle_steps[self.idle_index]
                if self.day_idle_max > 0 and self.day_window is not None:
                    if is_in_day_window(now_local, self.day_window):
                        interval = min(interval, self.day_idle_max)
                    else:
                        to_day = seconds_until_day_start(now_local, self.day_window)
                        if to_day is not None and interval > to_day:
                            interval = max(self.driving_sec, to_day)

            self.last_state = state
            if update_time:
                self.last_update_time = update_time
            return interval, (state_changed or time_changed)

    def on_rate_limit(self) -> int:
        with self._lock:
            delay = self.RATE_LIMIT_STEPS[min(self.rate_limit_index, len(self.RATE_LIMIT_STEPS) - 1)]
            self.rate_limit_index = min(self.rate_limit_index + 1, len(self.RATE_LIMIT_STEPS) - 1)
            return delay

    def on_error(self) -> int:
        return max(self.idle_steps[0], 15)


def parse_report_headers() -> dict[str, str]:
    raw = (os.getenv("GEELY_REPORT_HEADERS") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if k and v is not None}
    except json.JSONDecodeError:
        log("警告: GEELY_REPORT_HEADERS 不是合法 JSON，已忽略")
    return {}


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_stop_signal)
    signal.signal(signal.SIGINT, _handle_stop_signal)

    run_seconds = parse_run_seconds(default=-1)
    is_forever = run_seconds < 0

    lock_fh = acquire_lock(wait_seconds=0 if is_forever else 30)
    if lock_fh is None:
        log("已有吉利车况监控实例正在运行，本次保活触发自动跳过。")
        return 0

    auth_raw = load_latest_auth_raw()
    auth_cfg = parse_auth_env(auth_raw)
    if not auth_cfg:
        log("未检测到环境变量 GEELY_GRIC_AUTH，请先通过 Surge 模块抓包同步或在青龙中配置。")
        lock_fh.close()
        return 1

    driving_sec = parse_int_env("GEELY_POLL_DRIVING", 5, minimum=1)
    charging_sec = parse_int_env("GEELY_POLL_CHARGING", 30, minimum=5)
    idle_steps = parse_idle_steps()
    day_idle_max = parse_int_env("GEELY_DAY_IDLE_MAX", 60, minimum=0)
    day_window = parse_time_window()
    wake_port = parse_int_env("GEELY_WAKE_PORT", 0, minimum=0)
    wake_host = (os.getenv("GEELY_WAKE_HOST") or "0.0.0.0").strip() or "0.0.0.0"
    wake_token = (os.getenv("GEELY_WAKE_TOKEN") or "").strip()
    wake_boost_sec = parse_int_env("GEELY_WAKE_BOOST_SECONDS", 120, minimum=10)
    heartbeat_sec = parse_int_env("GEELY_HEARTBEAT_SECONDS", 1800, minimum=0)
    refresh_lead_sec = parse_int_env("GEELY_REFRESH_LEAD_SECONDS", 86400, minimum=300)
    auth_wait_sec = parse_int_env("GEELY_AUTH_WAIT_INTERVAL", 300, minimum=30)
    alert_threshold = parse_int_env("GEELY_ALERT_THRESHOLD", 5, minimum=1)
    alert_cooldown = parse_int_env("GEELY_ALERT_COOLDOWN", 3600, minimum=0)
    gric_timeout = parse_int_env("GEELY_GRIC_TIMEOUT", 15, minimum=5)
    report_timeout = parse_int_env("GEELY_REPORT_TIMEOUT", 10, minimum=3)
    notify_title = (os.getenv("GEELY_NOTIFY_TITLE") or "吉利车况持续上报").strip() or "吉利车况持续上报"

    report_url = (os.getenv("GEELY_REPORT_URL") or "").strip()
    report_proxy = (os.getenv("GEELY_REPORT_PROXY") or "").strip()
    gric_proxy = (os.getenv("GEELY_GRIC_PROXY") or "").strip()

    state_store = TokenStateStore()
    client = GeelyGricClient(
        auth_cfg,
        env_fp=fingerprint_text(auth_raw),
        state_store=state_store,
        tsp_host=(os.getenv("GEELY_GRIC_TSP_HOST") or "").strip(),
        core_host=(os.getenv("GEELY_GRIC_CORE_HOST") or "").strip(),
        sign_key=(os.getenv("GEELY_GRIC_SIGN_KEY") or "").strip(),
        proxy=gric_proxy,
        timeout=gric_timeout,
    )
    reporter = StatusReporter(
        report_url,
        proxy=report_proxy,
        timeout=report_timeout,
        extra_headers=parse_report_headers(),
    )
    alerts = AlertManager(notify_title, alert_cooldown)
    scheduler = AdaptiveScheduler(
        driving_sec=driving_sec,
        charging_sec=charging_sec,
        idle_steps=idle_steps,
        day_idle_max=day_idle_max,
        day_window=day_window,
    )
    wake_ctrl = WakeController(default_boost_sec=wake_boost_sec)

    stats = {
        "polls": 0,
        "ok": 0,
        "report_ok": 0,
        "report_fail": 0,
        "gric_errors": 0,
        "refreshes": 0,
    }
    consec_gric_err = 0
    consec_report_err = 0
    auth_blocked = False
    last_logged_state: str | None = None
    last_logged_interval: int | None = None
    last_err_text = ""

    def build_status_snapshot() -> dict:
        ttl_cur = client.token_ttl_seconds()
        return {
            "ok": not auth_blocked,
            "state": scheduler.get_last_state() or "starting",
            "last_update_time": scheduler.last_update_time,
            "boost_remaining": wake_ctrl.boost_remaining(),
            "wakes": wake_ctrl.wake_count,
            "sleeps": wake_ctrl.sleep_count,
            "polls": stats["polls"],
            "gric_ok": stats["ok"],
            "gric_errors": stats["gric_errors"],
            "report_ok": stats["report_ok"],
            "report_fail": stats["report_fail"],
            "refreshes": stats["refreshes"],
            "auth_blocked": auth_blocked,
            "jwt_ttl_hours": (ttl_cur // 3600) if ttl_cur is not None else None,
        }

    wake_server = None
    wake_desc = "未开启 (设 GEELY_WAKE_PORT 开启 /wake 与 /sleep)"
    if wake_port > 0 and run_seconds != 0:
        try:
            wake_server = start_wake_server(
                host=wake_host,
                port=wake_port,
                token=wake_token,
                wake_ctrl=wake_ctrl,
                scheduler=scheduler,
                status_provider=build_status_snapshot,
            )
            auth_tag = "已启用密钥校验" if wake_token else "未设密钥"
            wake_desc = f"http://{wake_host}:{wake_port}/wake|/sleep (保底高频 {wake_boost_sec}s, {auth_tag})"
        except OSError as exc:
            log(f"警告: 启动唤醒端口 {wake_host}:{wake_port} 失败 ({exc})，将继续正常运行轮询")

    day_cap_desc = (
        f"白天封顶 {day_idle_max}s ({day_window[0] // 60:02d}:{day_window[0] % 60:02d}-"
        f"{day_window[1] // 60:02d}:{day_window[1] % 60:02d})"
        if day_idle_max > 0 and day_window is not None
        else "无白天封顶"
    )
    mode_desc = "永久常驻" if is_forever else ("单次执行" if run_seconds == 0 else f"限时 {run_seconds}s")
    report_desc = mask_url(report_url) if report_url else "未配置 GEELY_REPORT_URL (仅采集不上报)"
    ttl = client.token_ttl_seconds()
    ttl_desc = f"JWT 剩余约 {ttl // 3600}h" if ttl is not None else "JWT 有效期未知"
    rt_desc = "已配置 refreshToken" if client.refresh_token else "未配置 refreshToken (建议重新抓包补齐)"
    log(
        f"启动吉利车况持续上报 | 模式: {mode_desc} | 车辆: {mask_secret(client.vehicle_identifier)} | "
        f"频率: 行驶/预热 {driving_sec}s / 充电 {charging_sec}s / 停车阶梯 {','.join(map(str, idle_steps))}s ({day_cap_desc}) | "
        f"唤醒: {wake_desc} | 上报: {report_desc} | {ttl_desc} | {rt_desc}"
    )

    started = time.monotonic()
    deadline = None if is_forever else started + run_seconds
    last_heartbeat = started

    try:
        while not _STOP_EVENT.is_set():
            tick = time.monotonic()

            # 若处于凭证失效等待状态，先检查青龙 env.sh 是否有新抓包写入的凭证
            if auth_blocked:
                new_raw = load_latest_auth_raw()
                new_fp = fingerprint_text(new_raw)
                if new_raw and new_fp != client.env_fp:
                    new_cfg = parse_auth_env(new_raw)
                    if new_cfg:
                        client.apply_config(new_cfg, env_fp=new_fp, merge_state=False)
                        auth_blocked = False
                        log("检测到青龙 GEELY_GRIC_AUTH 已更新，立即热重载并恢复采集。")
                if auth_blocked:
                    if run_seconds == 0:
                        break
                    sleep_for = auth_wait_sec
                    if deadline is not None:
                        sleep_for = min(sleep_for, max(0.0, deadline - time.monotonic()))
                        if sleep_for <= 0:
                            break
                    wake_ctrl.wait(sleep_for)
                    continue

            # 主动提前续期 (JWT 剩余有效期 < refresh_lead_sec 且有 refreshToken)
            ttl_now = client.token_ttl_seconds()
            if client.refresh_token and ttl_now is not None and ttl_now < refresh_lead_sec:
                ok_ref, ref_msg = client.refresh_access_token()
                if ok_ref:
                    stats["refreshes"] += 1
                    log(f"主动续期: {ref_msg}")
                else:
                    log(f"主动续期失败 (暂继续尝试原 JWT): {ref_msg}")

            stats["polls"] += 1
            kind, _http_code, raw_bytes, payload, err_desc = client.fetch_latest()

            # 遇 401/认证过期且持有 refreshToken 时，现场尝试续期并重试一次
            if kind == "auth_error" and client.refresh_token:
                ok_ref, ref_msg = client.refresh_access_token()
                if ok_ref:
                    stats["refreshes"] += 1
                    log(f"Token 过期触发自动续期: {ref_msg}")
                    kind, _http_code, raw_bytes, payload, err_desc = client.fetch_latest()
                else:
                    err_desc = f"{err_desc} | {ref_msg}"

            if kind == "auth_error":
                stats["gric_errors"] += 1
                auth_blocked = True
                alerts.trigger(
                    "auth_expired",
                    (
                        f"吉利 GRIC 车况凭证已失效且自动续期不可用：{err_desc}\n"
                        f"处理方式：请在手机打开 Surge 模块并刷新吉利 App 车况（或重新登录以捕获 refreshToken），"
                        f"同步到青龙 GEELY_GRIC_AUTH 后本脚本将在 {auth_wait_sec}s 内自动热重载恢复。"
                    ),
                )
                if run_seconds == 0:
                    break
                sleep_for = auth_wait_sec
            elif kind == "rate_limit":
                stats["gric_errors"] += 1
                consec_gric_err += 1
                sleep_for = scheduler.on_rate_limit()
                log(f"触发网关限流 ({err_desc})，自动冷却 {sleep_for}s")
                if consec_gric_err >= alert_threshold:
                    alerts.trigger(
                        "gric_error",
                        f"吉利车况接口连续限流/异常 {consec_gric_err} 次：{err_desc}，当前已自动降频冷却 {sleep_for}s。",
                    )
            elif kind != "ok" or payload is None:
                stats["gric_errors"] += 1
                consec_gric_err += 1
                sleep_for = scheduler.on_error()
                if err_desc != last_err_text:
                    log(f"拉取车况失败 (连续 {consec_gric_err} 次): {err_desc}")
                    last_err_text = err_desc
                if consec_gric_err >= alert_threshold:
                    alerts.trigger(
                        "gric_error",
                        f"吉利车况接口连续失败 {consec_gric_err} 次，最近错误：{err_desc}",
                    )
            else:
                # 吉利接口拉取成功
                stats["ok"] += 1
                if consec_gric_err > 0:
                    log("吉利车况接口拉取已恢复正常。")
                    consec_gric_err = 0
                    last_err_text = ""
                alerts.resolve("auth_expired", "吉利 GRIC 凭证已恢复有效，车况持续采集已重新开始。")
                alerts.resolve("gric_error", "吉利 GRIC 车况接口已恢复正常。")

                car_state, update_time, summary = classify_vehicle_state(payload)
                boost_on = wake_ctrl.is_boost_active()
                sleep_for, _changed = scheduler.on_success(
                    car_state,
                    update_time,
                    boost_active=boost_on,
                )

                rep_ok, rep_msg = reporter.post_raw(raw_bytes)
                if rep_ok:
                    stats["report_ok"] += 1
                    if consec_report_err > 0:
                        log("车况数据上报数据库已恢复正常。")
                        consec_report_err = 0
                    alerts.resolve("report_error", f"车况数据上报 ({report_desc}) 已恢复正常。")
                else:
                    stats["report_fail"] += 1
                    consec_report_err += 1
                    log(f"上报数据库失败 (连续 {consec_report_err} 次): {rep_msg}")
                    if consec_report_err >= alert_threshold:
                        alerts.trigger(
                            "report_error",
                            f"车况数据连续上报失败 {consec_report_err} 次。\n目标：{report_desc}\n最近错误：{rep_msg}",
                        )

                if last_logged_state != car_state or last_logged_interval != sleep_for:
                    boost_tag = f" (唤醒保底剩余 {wake_ctrl.boost_remaining()}s)" if boost_on else ""
                    log(
                        f"状态: {car_state} | 下次轮询: {sleep_for}s{boost_tag} | updateTime: {update_time or '-'} | "
                        f"车速: {summary['speed']} | 电量: {summary['soc']}% | 油量: {summary['fuel_pct']}% | "
                        f"上报: {'成功' if rep_ok else '失败'}"
                    )
                    last_logged_state = car_state
                    last_logged_interval = sleep_for

            if run_seconds == 0:
                break

            now_mono = time.monotonic()
            if deadline is not None and now_mono >= deadline:
                break

            if heartbeat_sec > 0 and now_mono - last_heartbeat >= heartbeat_sec:
                ttl_hb = client.token_ttl_seconds()
                ttl_str = f"{ttl_hb // 3600}h" if ttl_hb is not None else "未知"
                log(
                    f"心跳 | 轮询 {stats['polls']} (成功 {stats['ok']}/异常 {stats['gric_errors']}) | "
                    f"上报 {stats['report_ok']}/{stats['report_ok'] + stats['report_fail']} | "
                    f"当前: {scheduler.last_state or '未知'} ({sleep_for}s) | "
                    f"唤醒: {wake_ctrl.wake_count} 次 | JWT 剩余: {ttl_str} | 自动续期: {stats['refreshes']} 次"
                )
                last_heartbeat = now_mono

            wait_sec = max(0.0, sleep_for - (now_mono - tick))
            if deadline is not None:
                wait_sec = min(wait_sec, max(0.0, deadline - now_mono))
            if wait_sec > 0:
                wake_ctrl.wait(wait_sec)
    finally:
        if wake_server is not None:
            try:
                wake_server.shutdown()
                wake_server.server_close()
            except OSError:
                pass
        client.close()
        reporter.close()
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            lock_fh.close()
        except OSError:
            pass

    elapsed = int(time.monotonic() - started)
    end_label = "已停止退出" if is_forever else "本轮结束"
    log(
        f"{end_label} (耗时 {elapsed}s) | 轮询 {stats['polls']} (成功 {stats['ok']}/异常 {stats['gric_errors']}) | "
        f"上报成功 {stats['report_ok']} / 失败 {stats['report_fail']} | 唤醒 {wake_ctrl.wake_count} 次"
    )
    return 1 if stats["polls"] > 0 and stats["ok"] == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
