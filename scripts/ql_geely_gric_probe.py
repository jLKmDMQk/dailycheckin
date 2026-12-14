#!/usr/bin/env python3
"""
new Env('吉利车况接口探测');
cron: 0 0 0 1 1 *

独立版吉利 GRIC 车联网只读接口探测脚本 (适用于青龙面板手动单接口调试 / 本地运行)

说明:
- 仅包含只读 GET 接口 (不包含修改默认车/昵称/车牌等写操作), 默认每次只请求 1 个接口, 避免同时并发触发风控或频繁唤醒车辆。
- 建议在青龙面板禁用定时任务, 需要查看哪个接口的数据时修改 GEELY_GRIC_ENDPOINT 后手动点「运行」查看日志。

环境变量说明:
1. GEELY_GRIC_AUTH (必填)
   - 方式 A (JSON, 推荐 / Surge 自动同步格式):
     {"authorization": "...", "x-vehicle-identifier": "...", "x-vehicle-series": "...", "x-device-id": "...", "x-tenant-id": "GEELY", "x-sales-platform": "GEELY", "x-vehicle-brand": "GEELY", "x-tsp-platform": "2", "x-app-id": "GEELYCNCH001M0001", "x-app-version": "2.0.0"}
   - 方式 B (直接粘贴抓包请求头文本):
     从 Surge / Reqable 复制请求 /ms-vehicle-status/... 时的原始 HTTP 请求头即可自动提取所需字段。
2. GEELY_GRIC_ENDPOINT (必填/推荐, 默认 latest)
   - 每次只填 1 个接口别名, 按需逐个测试:
     * latest            -> GET /ms-vehicle-status/api/v2.0/vehicle/status/latest?latest=&target=new (最全车况)
     * widget            -> GET /ms-vehicle-status/api/v2.0/vehicle/status/widget (小组件精简车况)
     * qrvs              -> GET /ms-vehicle-status/api/v1.0/vehicle/status/qrvs (实时/主动拉取车况)
     * powerMode         -> GET /ms-vehicle-status/api/v1.0/vehicle/status/powerMode (电源模式)
     * vtm               -> GET /ms-vehicle-status/api/v1.0/vehicle/status/vtm (电池热管理状态)
     * carFridge         -> GET /ms-vehicle-status/api/v1.0/vehicle/status/carFridge (车载冰箱状态)
     * favorite_vehicles -> GET /ms-vehicle-core/api/v1.0/vehicle/favorite-vehicles (名下车辆列表)
     * vehicle_detail    -> GET /ms-vehicle-account/api/v1.0/vehicle-detail (车辆详细信息)
     * capability        -> GET /ms-vehicle-capability-set/api/app/v1/vehicle/capability/available (车辆能力集)
     * list              -> 仅打印上述可选接口清单, 不发起网络请求
3. GEELY_GRIC_ALLOW_MULTI (可选, 默认 false)
   - 默认强制单次只请求 1 个接口; 若设为 true 且 GEELY_GRIC_ENDPOINT 用逗号填了多个, 会严格串行执行并按 GEELY_GRIC_INTERVAL 间隔等待。
4. GEELY_GRIC_INTERVAL (可选, 默认 15)
   - 串行多接口模式下的请求间隔秒数 (最小 5 秒)。
5. GEELY_GRIC_TSP_HOST / GEELY_GRIC_CORE_HOST (可选)
   - 覆盖默认网关主机 (默认 gric-hf-api.geely.com 与 gric-api.geely.com; 极氪等车型可按抓包填 gric-zhf-api.geely.com)。
6. GEELY_GRIC_SIGN_KEY (可选)
   - 覆盖 GRIC v2.1 HMAC-SHA256 签名密钥 (默认内置通用密钥)。
7. GEELY_GRIC_NOTIFY (可选, 默认 false)
   - 默认仅打印到青龙日志避免长 JSON 刷屏; 设为 true 时附带推送简要摘要。
8. GEELY_GRIC_PROXY / GEELY_GRIC_RETRY (默认 0) / GEELY_GRIC_INSECURE_TLS (可选)
"""

import base64
import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import urlparse
import uuid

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


class GeelyGricProbe:
    DEFAULT_TSP_HOST = "gric-hf-api.geely.com"
    DEFAULT_CORE_HOST = "gric-api.geely.com"
    DEFAULT_SIGN_KEY = "e70024ed24bda3cbd4a6295ed3fac5aa"
    SIGNATURE_VERSION = "2.1"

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

    # (key, host_kind, path, query, requires_vehicle_id, description)
    ENDPOINTS = (
        (
            "latest",
            "tsp",
            "/ms-vehicle-status/api/v2.0/vehicle/status/latest",
            "latest=&target=new",
            True,
            "最全最新车况 (SOC/续航/里程/门窗锁/胎压/温度/充电/定位)",
        ),
        (
            "widget",
            "tsp",
            "/ms-vehicle-status/api/v2.0/vehicle/status/widget",
            "",
            True,
            "桌面小组件精简车况",
        ),
        (
            "qrvs",
            "tsp",
            "/ms-vehicle-status/api/v1.0/vehicle/status/qrvs",
            "",
            True,
            "实时/主动拉取车况 (可能触发车辆唤醒)",
        ),
        (
            "powerMode",
            "tsp",
            "/ms-vehicle-status/api/v1.0/vehicle/status/powerMode",
            "",
            True,
            "车辆电源模式",
        ),
        (
            "vtm",
            "tsp",
            "/ms-vehicle-status/api/v1.0/vehicle/status/vtm",
            "",
            True,
            "电池热管理状态",
        ),
        (
            "carFridge",
            "tsp",
            "/ms-vehicle-status/api/v1.0/vehicle/status/carFridge",
            "",
            True,
            "车载冰箱状态 (部分车型支持)",
        ),
        (
            "favorite_vehicles",
            "core",
            "/ms-vehicle-core/api/v1.0/vehicle/favorite-vehicles",
            "",
            False,
            "名下车辆列表 (VIN / tspHost / 车型信息)",
        ),
        (
            "vehicle_detail",
            "tsp",
            "/ms-vehicle-account/api/v1.0/vehicle-detail",
            "",
            True,
            "车辆详细信息",
        ),
        (
            "capability",
            "tsp",
            "/ms-vehicle-capability-set/api/app/v1/vehicle/capability/available",
            "",
            True,
            "车辆支持的功能能力清单",
        ),
    )

    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 20

    def __init__(self, auth_cfg, *, tsp_host="", core_host="", sign_key="", proxy="", max_retries=0):
        cfg = {str(k).strip().lower(): str(v).strip() for k, v in (auth_cfg or {}).items() if v is not None and str(v).strip()}
        self.authorization = cfg.get("authorization") or cfg.get("token") or ""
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
        self.device_brand = cfg.get("x-device-brand") or cfg.get("device_brand") or ("Apple" if self.platform.lower() == "ios" else "Android")
        self.device_model = cfg.get("x-device-model") or cfg.get("device_model") or ("iPhone" if self.platform.lower() == "ios" else "Android")
        self.device_os_version = cfg.get("x-device-os-version") or cfg.get("device_os_version") or ("18.0" if self.platform.lower() == "ios" else "14")
        self.accept_language = cfg.get("accept-language") or "zh_CN"

        cfg_host = self._normalize_host(cfg.get("tsp_host") or cfg.get("host") or "")
        self.tsp_host = self._normalize_host(tsp_host) or cfg_host or self.DEFAULT_TSP_HOST
        self.core_host = self._normalize_host(core_host) or self.DEFAULT_CORE_HOST
        self.sign_key = (sign_key or cfg.get("sign_key") or self.DEFAULT_SIGN_KEY).strip()
        self.proxy = (proxy or cfg.get("proxy") or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def _normalize_host(raw):
        text = str(raw or "").strip()
        if not text:
            return ""
        if "://" in text:
            text = urlparse(text).hostname or ""
        text = text.split("/", 1)[0].strip().lower()
        if text and (text == "geely.com" or text.endswith(".geely.com")):
            return text
        return ""

    @classmethod
    def get_endpoint_spec(cls, name):
        target = str(name or "").strip().lower()
        for spec in cls.ENDPOINTS:
            if spec[0].lower() == target:
                return spec
        return None

    @classmethod
    def format_endpoint_list(cls):
        lines = ["可选只读接口列表 (设置 GEELY_GRIC_ENDPOINT 为对应别名，每次建议只测 1 个):"]
        for key, host_kind, path, query, req_vid, desc in cls.ENDPOINTS:
            full_path = f"{path}?{query}" if query else path
            host = cls.DEFAULT_CORE_HOST if host_kind == "core" else cls.DEFAULT_TSP_HOST
            vid_note = "需 X-VEHICLE-IDENTIFIER" if req_vid else "无需车辆标识"
            lines.append(f"  - {key:<18s} | {host}{full_path} | {desc} ({vid_note})")
        return "\n".join(lines)

    @staticmethod
    def _canonical_query(query):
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

    def _build_signed_headers(self, *, method, path, query="", include_vehicle=True):
        signed = {
            "accept-language": self.accept_language,
            "authorization": self.authorization,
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
        lines.append(method.upper())
        lines.append(path)
        canonical_str = "\n".join(lines)

        sig = base64.b64encode(
            hmac.new(self.sign_key.encode(), canonical_str.encode(), hashlib.sha256).digest()
        ).decode("ascii")

        headers = dict(signed)
        headers["x-signature"] = sig
        headers["accept"] = "application/json; charset=UTF-8"
        return headers

    def probe_endpoint(self, key):
        spec = self.get_endpoint_spec(key)
        if not spec:
            return False, f"未知接口别名: {key}", None

        ep_key, host_kind, path, query, req_vid, desc = spec
        if not self.authorization:
            return False, "缺少 authorization (JWT Token)，请在 GEELY_GRIC_AUTH 中配置", None
        if req_vid and not self.vehicle_identifier:
            return False, f"接口 {ep_key} 需要 x-vehicle-identifier，请从抓包请求头补充", None

        host = self.core_host if host_kind == "core" else self.tsp_host
        url = f"https://{host}{path}" + (f"?{query}" if query else "")
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )

        last_err = ""
        for attempt in range(self.max_retries + 1):
            headers = self._build_signed_headers(
                method="GET",
                path=path,
                query=query,
                include_vehicle=req_vid,
            )
            try:
                resp = self.session.get(
                    url,
                    headers=headers,
                    timeout=self.TIMEOUT,
                    verify=resolve_tls_verify("GEELY_GRIC_INSECURE_TLS"),
                    allow_redirects=False,
                )
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(f"[重试 {attempt + 1}/{self.max_retries}] {path} HTTP {resp.status_code}，{delay}s 后重试")
                    time.sleep(delay)
                    continue
                try:
                    payload = resp.json()
                except ValueError:
                    payload = {"_raw_text": resp.text[:1000]}
                return True, f"HTTP {resp.status_code} | {desc} | https://{host}{path}", payload
            except retryable as exc:
                last_err = type(exc).__name__
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(f"[重试 {attempt + 1}/{self.max_retries}] {path} {last_err}，{delay}s 后重试")
                    time.sleep(delay)
                    continue
        return False, f"请求失败 ({last_err or '未知网络错误'})", None


def parse_auth_env(raw):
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


def parse_requested_endpoints():
    raw = (os.getenv("GEELY_GRIC_ENDPOINT") or "latest").strip()
    if not raw:
        return ["latest"], False
    items = [p.strip() for p in re.split(r"[,;\s]+", raw) if p.strip()]
    allow_multi = (os.getenv("GEELY_GRIC_ALLOW_MULTI") or "").strip().lower() in ("1", "true", "yes", "on")
    if len(items) > 1 and not allow_multi:
        print(
            f"[保护] 检测到配置了 {len(items)} 个接口 ({', '.join(items)})，"
            "为避免同时请求多个车况接口，本次仅执行第 1 个。"
            "如需串行依次执行多个，请显式设置 GEELY_GRIC_ALLOW_MULTI=true。"
        )
        return [items[0]], False
    return items, allow_multi


def main():
    targets, allow_multi = parse_requested_endpoints()
    if any(t.lower() in ("list", "help", "?") for t in targets):
        print(GeelyGricProbe.format_endpoint_list())
        return

    auth_raw = (os.getenv("GEELY_GRIC_AUTH") or os.getenv("GEELY_GRIC_HEADERS") or "").strip()
    auth_cfg = parse_auth_env(auth_raw)
    if not auth_cfg:
        print("未检测到环境变量 GEELY_GRIC_AUTH，请配置 JSON 或直接粘贴抓包请求头。")
        print()
        print(GeelyGricProbe.format_endpoint_list())
        return

    retry_raw = (os.getenv("GEELY_GRIC_RETRY") or "0").strip()
    max_retries = int(retry_raw) if retry_raw.isdigit() else 0
    interval_raw = (os.getenv("GEELY_GRIC_INTERVAL") or "15").strip()
    interval = max(5, int(interval_raw)) if interval_raw.isdigit() else 15

    probe = GeelyGricProbe(
        auth_cfg,
        tsp_host=(os.getenv("GEELY_GRIC_TSP_HOST") or "").strip(),
        core_host=(os.getenv("GEELY_GRIC_CORE_HOST") or "").strip(),
        sign_key=(os.getenv("GEELY_GRIC_SIGN_KEY") or "").strip(),
        proxy=(os.getenv("GEELY_GRIC_PROXY") or "").strip(),
        max_retries=max_retries,
    )

    summaries = []
    for idx, ep_name in enumerate(targets):
        if idx > 0 and allow_multi:
            print(f"[串行等待] {interval}s 后请求下一个接口 ({ep_name})...")
            time.sleep(interval)

        print(f"========== 探测接口: {ep_name} ==========")
        ok, header_line, payload = probe.probe_endpoint(ep_name)
        print(header_line)
        if not ok:
            summaries.append(f"{ep_name}: {header_line}")
            continue

        code = payload.get("code") if isinstance(payload, dict) else None
        msg = payload.get("msg") or payload.get("message") if isinstance(payload, dict) else ""
        data_obj = payload.get("data") if isinstance(payload, dict) else None
        top_keys = list(data_obj.keys()) if isinstance(data_obj, dict) else (f"list[{len(data_obj)}]" if isinstance(data_obj, list) else type(data_obj).__name__)
        summary = f"{ep_name}: {header_line.split(' | ')[0]} | code={code} | msg={msg or 'ok'} | data={top_keys}"
        summaries.append(summary)
        print(f"[摘要] {summary}")
        print("[完整返回 JSON]")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print("=" * 42)

    if (os.getenv("GEELY_GRIC_NOTIFY") or "").strip().lower() in ("1", "true", "yes", "on"):
        title = (os.getenv("GEELY_GRIC_NOTIFY_TITLE") or "吉利车况接口探测").strip() or "吉利车况接口探测"
        send_notification(title, "\n".join(summaries))


if __name__ == "__main__":
    main()
