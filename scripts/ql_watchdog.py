#!/usr/bin/env python3
"""
cron: 0 */10 * * * *
new Env('青龙常驻任务守护');

青龙面板 @boot 常驻脚本守护与崩溃自愈脚本 (Watchdog)

功能特性:
- 默认自动发现青龙中所有「启用态且定时为 @boot」的常驻任务 (禁用态任务自动跳过, 方便手动调试停用)
- 也支持通过 WATCHDOG_TARGETS 按任务名/命令关键词或 JSON 精细指定监控目标与健康检查 URL
- 双重存活探测:
  1. 核验青龙任务状态 (running) + 操作系统 PID 真实存活 (防假运行/僵尸进程)
  2. 若检测到任务处于 idle 但后台残留孤儿进程占用 .lock 锁文件, 自动清理孤儿进程后由青龙正式拉起
  3. 自动识别吉利车况脚本的 GEELY_WAKE_PORT / GEELY_WAKE_TOKEN 并探测本机 /health 接口 (连续 2 次失败判假死)
- 故障自愈与告警:
  * 发现异常默认通过青龙本地 Open API 自动拉起 (PUT /open/crons/run), 并立即推送通知
  * 内置重启熔断保护 (默认 1 小时内连续重启超过 5 次暂停自动拉起并推送严重告警, 避免脚本配置错误秒退死循环)
  * 故障恢复后自动补发一次恢复通知

环境变量说明:
1. 青龙 Open API 凭据 (必填, 在青龙「系统设置 -> 应用设置」创建, 勾选「定时任务」权限):
   - WATCHDOG_QL_CLIENT_ID     (兼容 QL_CLIENT_ID)
   - WATCHDOG_QL_CLIENT_SECRET (兼容 QL_CLIENT_SECRET)
   - WATCHDOG_QL_URL           可选, 默认 http://127.0.0.1:5700 (兼容 QL_URL; 默认直连本机忽略外部代理)
2. 监控与自愈配置 (可选):
   - WATCHDOG_TARGETS          留空默认监控所有启用态 @boot 任务;
                               可填逗号分隔的任务名/脚本名关键词 (如 吉利车况持续上报,aethercloud_la_monitor.py),
                               或 JSON 数组 [{"match": "ql_geely_car_monitor.py", "health_url": "...", "lock_file": "..."}]
   - WATCHDOG_AUTO_RESTART     设为 false 时仅告警不自动拉起, 默认 true
   - WATCHDOG_MAX_RESTARTS     1 小时窗口内单任务最大自动重启次数, 默认 5
   - WATCHDOG_ALERT_COOLDOWN   同类异常重复告警冷却秒数, 默认 1800 (30 分钟)
   - WATCHDOG_HEALTH_TIMEOUT   /health 探测超时秒数, 默认 5
   - WATCHDOG_HEALTH_FAILS     连续 /health 失败几次判定假死, 默认 2
   - WATCHDOG_CLEAN_ORPHAN     任务 idle 但残留孤儿锁进程时是否自动清理后再拉起, 默认 true
   - WATCHDOG_STATE_FILE       状态持久化文件路径, 默认脚本同目录 .ql_watchdog_state.json (权限 0600)
   - WATCHDOG_NOTIFY_TITLE     通知标题, 默认 青龙常驻任务守护
"""

from datetime import datetime
import fcntl
import importlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time

import requests


DEFAULT_STATE_FILE = Path(__file__).resolve().with_name(".ql_watchdog_state.json")
QL_SCRIPTS_DIRS = (
    Path(__file__).resolve().parent,
    Path("/ql/data/scripts"),
    Path("/ql/scripts"),
)

# 已知脚本到其同目录锁文件名的映射, 用于自动清理与青龙面板脱节的孤儿进程
KNOWN_LOCK_FILES = {
    "ql_geely_car_monitor.py": ".ql_geely_car_monitor.lock",
    "aethercloud_la_monitor.py": ".aethercloud_la_prime.lock",
}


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


def parse_bool_env(name: str, default: bool = True) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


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
                time.sleep(delay)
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
            time.sleep(delay)
            continue
        log(f"通知推送失败 ({source}): {err_desc}")
        return False
    return False


class WatchdogStateStore:
    """0600 权限本地原子状态文件, 保存告警冷却、重启计数与假死计数."""

    def __init__(self, path: str | Path | None = None):
        env_path = (os.getenv("WATCHDOG_STATE_FILE") or "").strip()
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
            log(f"警告: 保存状态文件失败 ({type(exc).__name__})")
            return False


class QinglongApiClient:
    """青龙 Open API 客户端 (默认直连本机, 忽略环境代理)."""

    def __init__(self, base_url: str, client_id: str, client_secret: str, timeout: int = 12):
        url = (base_url or "http://127.0.0.1:5700").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = f"http://{url}"
        self.base_url = url
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.timeout = max(3, int(timeout))
        self.token = ""
        self.session = requests.Session()
        self.session.trust_env = False

    def authenticate(self) -> tuple[bool, str]:
        if not self.client_id or not self.client_secret:
            return False, "未配置 WATCHDOG_QL_CLIENT_ID / WATCHDOG_QL_CLIENT_SECRET"
        try:
            resp = self.session.get(
                f"{self.base_url}/open/auth/token",
                params={"client_id": self.client_id, "client_secret": self.client_secret},
                timeout=self.timeout,
            )
            data = resp.json()
        except Exception as exc:
            return False, f"请求青龙认证失败 ({type(exc).__name__})"

        token = str(((data.get("data") or {}) if isinstance(data, dict) else {}).get("token") or "").strip()
        if resp.status_code != 200 or not token:
            msg = data.get("message") if isinstance(data, dict) else f"HTTP {resp.status_code}"
            return False, f"青龙认证被拒 ({msg})"
        self.token = token
        return True, "ok"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def list_crons(self) -> tuple[bool, list[dict], str]:
        try:
            resp = self.session.get(
                f"{self.base_url}/open/crons",
                headers=self._headers(),
                timeout=self.timeout,
            )
            payload = resp.json()
        except Exception as exc:
            return False, [], f"获取青龙任务列表失败 ({type(exc).__name__})"

        if resp.status_code != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
            msg = payload.get("message") if isinstance(payload, dict) else f"HTTP {resp.status_code}"
            return False, [], f"青龙任务接口返回异常 ({msg}，请确认应用已勾选「定时任务」权限)"

        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return True, data["data"], ""
        if isinstance(data, list):
            return True, data, ""
        return False, [], "青龙任务列表格式无法识别"

    def run_cron(self, cron_id: int) -> tuple[bool, str]:
        try:
            resp = self.session.put(
                f"{self.base_url}/open/crons/run",
                headers=self._headers(),
                json=[int(cron_id)],
                timeout=self.timeout,
            )
            payload = resp.json()
        except Exception as exc:
            return False, f"调用拉起接口异常 ({type(exc).__name__})"

        if resp.status_code == 200 and isinstance(payload, dict) and payload.get("code") == 200:
            return True, "已通过青龙 API 重新拉起"
        msg = payload.get("message") if isinstance(payload, dict) else f"HTTP {resp.status_code}"
        return False, f"拉起失败 ({msg})"

    def stop_cron(self, cron_id: int) -> tuple[bool, str]:
        try:
            resp = self.session.put(
                f"{self.base_url}/open/crons/stop",
                headers=self._headers(),
                json=[int(cron_id)],
                timeout=self.timeout,
            )
            payload = resp.json()
        except Exception as exc:
            return False, f"调用停止接口异常 ({type(exc).__name__})"

        if resp.status_code == 200 and isinstance(payload, dict) and payload.get("code") == 200:
            return True, "已停止"
        msg = payload.get("message") if isinstance(payload, dict) else f"HTTP {resp.status_code}"
        return False, f"停止失败 ({msg})"

    def close(self) -> None:
        self.session.close()


def is_pid_alive(pid: int | None) -> bool:
    if not pid or int(pid) <= 0:
        return False
    target = int(pid)
    try:
        os.kill(target, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False

    stat_path = Path(f"/proc/{target}/stat")
    if stat_path.is_file():
        try:
            content = stat_path.read_text(encoding="utf-8", errors="replace")
            rparen = content.rfind(")")
            if rparen != -1:
                state_char = content[rparen + 2 :].split(" ", 1)[0]
                if state_char in ("Z", "X", "x"):
                    return False
        except OSError:
            pass
    return True


def resolve_lock_file_for_command(command: str, explicit_lock: str = "") -> Path | None:
    if explicit_lock:
        p = Path(explicit_lock)
        return p if p.is_file() else None

    cmd = str(command or "").strip()
    tokens = cmd.split()
    script_rel = ""
    for tok in tokens:
        if tok.endswith(".py"):
            script_rel = tok
            break
    if not script_rel:
        return None

    base_name = os.path.basename(script_rel)
    lock_name = KNOWN_LOCK_FILES.get(base_name)
    if not lock_name:
        return None

    candidates = []
    rel_path = Path(script_rel)
    if rel_path.is_absolute():
        candidates.append(rel_path.with_name(lock_name))
    else:
        for root in QL_SCRIPTS_DIRS:
            candidates.append((root / rel_path).with_name(lock_name))
            candidates.append(root / lock_name)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _read_locked_pid(lock_path: Path) -> tuple[int | None, str]:
    if not lock_path.is_file():
        return None, ""
    try:
        with open(lock_path, "r+", encoding="utf-8") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                return None, ""
            except BlockingIOError:
                fh.seek(0)
                raw_pid = fh.read().strip()
    except OSError:
        return None, ""
    if not raw_pid.isdigit():
        return None, "锁文件被未知进程占用"
    return int(raw_pid), ""


def cleanup_orphan_lock_holder(lock_path: Path) -> tuple[bool, str]:
    """检查锁文件是否被孤儿进程占用; 若占用则尝试 SIGTERM 优雅清理."""
    orphan_pid, err = _read_locked_pid(lock_path)
    if orphan_pid is None or orphan_pid == os.getpid() or not is_pid_alive(orphan_pid):
        return False, err

    try:
        os.kill(orphan_pid, signal.SIGTERM)
    except OSError as exc:
        return False, f"清理孤儿进程 PID={orphan_pid} 失败 ({type(exc).__name__})"

    for _ in range(15):
        time.sleep(0.2)
        if not is_pid_alive(orphan_pid):
            return True, f"已清理脱节孤儿进程 PID={orphan_pid}"
    return False, f"孤儿进程 PID={orphan_pid} 未在 3s 内退出"


def probe_health_url(url: str, token: str = "", timeout: int = 5) -> tuple[bool, str]:
    headers = {}
    if token:
        headers["X-Wake-Token"] = token
    session = requests.Session()
    session.trust_env = False
    try:
        resp = session.get(url, headers=headers, timeout=max(2, int(timeout)))
        if 200 <= resp.status_code < 300:
            return True, f"HTTP {resp.status_code}"
        return False, f"HTTP {resp.status_code}"
    except requests.RequestException as exc:
        return False, type(exc).__name__
    finally:
        session.close()


def parse_target_rules(raw: str) -> list[dict]:
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                rules = []
                for item in data:
                    if isinstance(item, str) and item.strip():
                        rules.append({"match": item.strip()})
                    elif isinstance(item, dict) and str(item.get("match") or "").strip():
                        rules.append(
                            {
                                "match": str(item["match"]).strip(),
                                "health_url": str(item.get("health_url") or "").strip(),
                                "health_token": str(item.get("health_token") or "").strip(),
                                "lock_file": str(item.get("lock_file") or "").strip(),
                            }
                        )
                return rules
        except json.JSONDecodeError:
            log("警告: WATCHDOG_TARGETS JSON 解析失败，将按逗号关键词解析")
    return [{"match": part.strip()} for part in text.replace(";", ",").split(",") if part.strip()]


def select_monitored_crons(all_crons: list[dict], target_rules: list[dict]) -> list[tuple[dict, dict]]:
    """
    返回 [(cron_dict, rule_dict), ...].
    - 未配置 target_rules 时: 自动选择所有启用态 (isDisabled != 1) 且定时为 @boot 的任务
    - 配置了 target_rules 时: 按名称或命令包含关键词匹配启用态任务
    """
    selected: list[tuple[dict, dict]] = []
    seen_ids: set[int] = set()

    for cron in all_crons:
        if not isinstance(cron, dict):
            continue
        cron_id = cron.get("id")
        if cron_id is None or int(cron_id) in seen_ids:
            continue
        if int(cron.get("isDisabled") or 0) == 1:
            continue

        name = str(cron.get("name") or "")
        command = str(cron.get("command") or "")
        schedule = str(cron.get("schedule") or "").strip().lower()

        # 永不监控 watchdog 自己
        if "ql_watchdog.py" in command:
            continue

        matched_rule: dict | None = None
        if not target_rules:
            if schedule.startswith("@boot"):
                matched_rule = {"match": "@boot"}
        else:
            haystack = f"{name}\n{command}".lower()
            for rule in target_rules:
                needle = str(rule.get("match") or "").strip().lower()
                if needle and needle in haystack:
                    matched_rule = dict(rule)
                    break

        if matched_rule is None:
            continue

        # 自动为吉利车况监控关联本机 /health 探测 (若已启用 GEELY_WAKE_PORT)
        if not matched_rule.get("health_url") and "ql_geely_car_monitor.py" in command:
            wake_port = parse_int_env("GEELY_WAKE_PORT", 0, minimum=0)
            if wake_port > 0:
                matched_rule["health_url"] = f"http://127.0.0.1:{wake_port}/health"
                matched_rule["health_token"] = (os.getenv("GEELY_WAKE_TOKEN") or "").strip()

        seen_ids.add(int(cron_id))
        selected.append((cron, matched_rule))

    return selected


def inspect_single_cron(
    cron: dict,
    rule: dict,
    entry_state: dict,
    *,
    health_timeout: int,
    health_fail_threshold: int,
) -> tuple[str, str]:
    """
    返回 (status_kind, detail):
    - 'ok'     : 正常运行 (含 queued)
    - 'down'   : 未运行或 PID 僵死
    - 'hung'   : 进程存活但 /health 连续失败达到阈值
    """
    status = cron.get("status")
    pid = cron.get("pid")

    if status == 3:
        entry_state["health_fails"] = 0
        return "ok", "排队启动中"
    if status != 0:
        entry_state["health_fails"] = 0
        return "down", f"任务未运行 (status={status})"
    if pid and not is_pid_alive(pid):
        entry_state["health_fails"] = 0
        return "down", f"面板显示运行中但 PID={pid} 已不存在/僵死"

    health_url = str(rule.get("health_url") or "").strip()
    if not health_url:
        entry_state["health_fails"] = 0
        return "ok", f"PID={pid or '-'}"

    h_ok, h_desc = probe_health_url(
        health_url,
        token=str(rule.get("health_token") or "").strip(),
        timeout=health_timeout,
    )
    if h_ok:
        entry_state["health_fails"] = 0
        return "ok", f"PID={pid or '-'}, /health=OK"

    fails = int(entry_state.get("health_fails") or 0) + 1
    entry_state["health_fails"] = fails
    return (
        ("hung", f"/health 连续 {fails} 次异常 ({h_desc})")
        if fails >= health_fail_threshold
        else ("ok", f"PID={pid or '-'}, /health 抖动 ({fails}/{health_fail_threshold}: {h_desc})")
    )


def prune_restart_history(timestamps: list[float], now_ts: float, window_sec: int = 3600) -> list[float]:
    return [float(ts) for ts in (timestamps or []) if now_ts - float(ts) < window_sec]


def handle_unhealthy_cron(
    api: QinglongApiClient,
    cron: dict,
    rule: dict,
    entry: dict,
    *,
    kind: str,
    detail: str,
    now_ts: float,
    auto_restart: bool,
    max_restarts: int,
    clean_orphan: bool,
    alert_cooldown: int,
) -> tuple[str | None, str]:
    """处理异常任务, 返回 (告警文案或 None, 日志摘要)."""
    cron_id = int(cron["id"])
    name = str(cron.get("name") or cron.get("command") or f"ID={cron_id}")
    command = str(cron.get("command") or "")

    actions: list[str] = []
    circuit_open = False
    if auto_restart:
        history = prune_restart_history(entry.get("restart_ts") or [], now_ts)
        if len(history) >= max_restarts:
            circuit_open = True
            actions.append(f"1 小时内已自动重启 {len(history)} 次，触发熔断暂停重启，请人工排查日志")
        else:
            if kind == "hung" or cron.get("status") == 0:
                stop_ok, stop_msg = api.stop_cron(cron_id)
                actions.append(f"先停止旧实例: {stop_msg}" if stop_ok else f"停止旧实例提示: {stop_msg}")
                time.sleep(2)
            elif clean_orphan:
                lock_path = resolve_lock_file_for_command(command, str(rule.get("lock_file") or ""))
                if lock_path is not None:
                    cleaned, clean_msg = cleanup_orphan_lock_holder(lock_path)
                    if cleaned or clean_msg:
                        actions.append(clean_msg)

            run_ok, run_msg = api.run_cron(cron_id)
            actions.append(run_msg)
            if run_ok:
                history.append(now_ts)
                entry["health_fails"] = 0
        entry["restart_ts"] = history
    else:
        actions.append("已关闭自动拉起 (WATCHDOG_AUTO_RESTART=false)，仅告警")

    entry["fault_active"] = True
    entry["last_fault_detail"] = detail
    last_alert_ts = float(entry.get("last_alert_ts") or 0.0)
    should_alert = (
        circuit_open
        or last_alert_ts <= 0.0
        or alert_cooldown == 0
        or (now_ts - last_alert_ts >= alert_cooldown)
    )

    action_str = "；".join(actions)
    summary = f"{name}: 异常({detail}) -> {action_str}"
    if should_alert:
        entry["last_alert_ts"] = now_ts
        alert_text = (
            f"任务: {name} (ID={cron_id})\n"
            f"异常原因: {detail}\n"
            f"处理结果: {action_str}\n"
            f"检测时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        return alert_text, summary
    return None, f"{summary} (冷却期内跳过重复告警)"


def _notify_api_error(
    store: WatchdogStateStore,
    state: dict,
    notify_title: str,
    title_suffix: str,
    body: str,
    *,
    alert_cooldown: int,
) -> None:
    now_ts = time.time()
    entry = state.get("_api_error")
    if not isinstance(entry, dict):
        entry = {}
        state["_api_error"] = entry
    last_ts = float(entry.get("last_alert_ts") or 0.0)
    if last_ts <= 0.0 or alert_cooldown == 0 or (now_ts - last_ts >= alert_cooldown):
        entry["last_alert_ts"] = now_ts
        entry["last_error"] = body
        store.save(state)
        send_notification(f"{notify_title} - {title_suffix}", body)


def main() -> int:
    ql_url = (os.getenv("WATCHDOG_QL_URL") or os.getenv("QL_URL") or "http://127.0.0.1:5700").strip()
    client_id = (os.getenv("WATCHDOG_QL_CLIENT_ID") or os.getenv("QL_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("WATCHDOG_QL_CLIENT_SECRET") or os.getenv("QL_CLIENT_SECRET") or "").strip()

    auto_restart = parse_bool_env("WATCHDOG_AUTO_RESTART", True)
    clean_orphan = parse_bool_env("WATCHDOG_CLEAN_ORPHAN", True)
    max_restarts = parse_int_env("WATCHDOG_MAX_RESTARTS", 5, minimum=1)
    alert_cooldown = parse_int_env("WATCHDOG_ALERT_COOLDOWN", 1800, minimum=0)
    health_timeout = parse_int_env("WATCHDOG_HEALTH_TIMEOUT", 5, minimum=2)
    health_fails = parse_int_env("WATCHDOG_HEALTH_FAILS", 2, minimum=1)
    notify_title = (os.getenv("WATCHDOG_NOTIFY_TITLE") or "青龙常驻任务守护").strip() or "青龙常驻任务守护"
    target_rules = parse_target_rules(os.getenv("WATCHDOG_TARGETS") or "")

    store = WatchdogStateStore()
    state = store.load()
    api = QinglongApiClient(ql_url, client_id, client_secret)
    try:
        ok_auth, auth_msg = api.authenticate()
        if not ok_auth:
            log(f"青龙 API 认证失败: {auth_msg}")
            _notify_api_error(
                store,
                state,
                notify_title,
                "配置异常",
                f"无法连接青龙 Open API：{auth_msg}",
                alert_cooldown=alert_cooldown,
            )
            return 1

        ok_list, crons, list_err = api.list_crons()
        if not ok_list:
            log(f"拉取青龙任务列表失败: {list_err}")
            _notify_api_error(
                store,
                state,
                notify_title,
                "巡检异常",
                list_err,
                alert_cooldown=alert_cooldown,
            )
            return 1

        if "_api_error" in state:
            state.pop("_api_error", None)

        monitored = select_monitored_crons(crons, target_rules)
        if not monitored:
            hint = "未找到启用态的 @boot 任务" if not target_rules else "WATCHDOG_TARGETS 未匹配到启用态任务"
            log(f"巡检结束: {hint}，本次跳过。")
            return 0

        now_ts = time.time()
        ok_summaries: list[str] = []
        alert_blocks: list[str] = []
        recovery_blocks: list[str] = []

        for cron, rule in monitored:
            cid = str(cron["id"])
            name = str(cron.get("name") or f"ID={cid}")
            entry = state.get(cid)
            if not isinstance(entry, dict):
                entry = {}
                state[cid] = entry

            kind, detail = inspect_single_cron(
                cron,
                rule,
                entry,
                health_timeout=health_timeout,
                health_fail_threshold=health_fails,
            )
            if kind == "ok":
                ok_summaries.append(f"{name}({detail})")
                if entry.get("fault_active"):
                    entry["fault_active"] = False
                    entry["last_alert_ts"] = 0.0
                    recovery_blocks.append(f"任务: {name} (ID={cid})\n状态: 已恢复正常运行 ({detail})")
            else:
                alert_text, fail_summary = handle_unhealthy_cron(
                    api,
                    cron,
                    rule,
                    entry,
                    kind=kind,
                    detail=detail,
                    now_ts=now_ts,
                    auto_restart=auto_restart,
                    max_restarts=max_restarts,
                    clean_orphan=clean_orphan,
                    alert_cooldown=alert_cooldown,
                )
                log(f"[异常] {fail_summary}")
                if alert_text:
                    alert_blocks.append(alert_text)

        store.save(state)
        log(f"巡检完成: {len(ok_summaries)}/{len(monitored)} 正常" + (f" | {', '.join(ok_summaries)}" if ok_summaries else ""))

        if alert_blocks:
            send_notification(f"{notify_title} - 异常告警", "\n\n---\n\n".join(alert_blocks))
        if recovery_blocks:
            send_notification(f"{notify_title} - 已恢复", "\n\n---\n\n".join(recovery_blocks))

        return 1 if alert_blocks else 0
    finally:
        api.close()


if __name__ == "__main__":
    sys.exit(main())
