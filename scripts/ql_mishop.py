#!/usr/bin/env python3
"""
new Env('小米商城每日签到');
cron: 0 5 0 * * *

独立版小米商城每日签到脚本 (适用于青龙面板 / 本地定时任务)
每日自动动态获取当前生效的米金签到活动 ID / 任务 ID (personalHome -> venue/page -> venue/batch 兜底),
完成米金签到 (infinite/do -> infinite/done), 并展示基础奖励、阶段奖励及连签进度。

环境变量说明:
1. MISHOP_COOKIE (必填, 同时兼容 MISHOP_COOKIES、MI_SHOP_COOKIE)
   - 推荐使用配套 Surge 模块 scripts/surge/surge_ql_cookie.sgmodule 自动抓包写入青龙
   - 格式 A (JSON 数组, Surge 模块默认格式):
     [{"cookie": "serviceToken=...; userId=...", "userId": "...", "ua": "...", "dId": "...", "dModel": "..."}]
   - 格式 B (纯 Cookie 字符串): 包含 serviceToken 的完整 Cookie (多账号用换行或 & 分隔)
2. MISHOP_ACT_ID / MISHOP_TASK_ID (可选)
   - 默认自动动态获取当前生效的活动 ID / 任务 ID; 仅在需要手动强制覆盖时配置
3. MISHOP_UA (可选)
   - 自定义 User-Agent (JSON 中单账号 ua 优先)
4. MISHOP_PROXY (可选)
   - 全局默认代理, 例如 http://127.0.0.1:7890
5. MISHOP_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
6. MISHOP_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「小米商城每日签到」
"""

import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse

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



class MiShopCheckIn:
    API_BASE = "https://shop-api.retail.mi.com"
    PERSONAL_HOME_URL = f"{API_BASE}/mtop/mf/usercenter/personalHome"
    VENUE_PAGE_URL = f"{API_BASE}/mtop/navi/venue/page"
    VENUE_BATCH_URL = f"{API_BASE}/mtop/navi/venue/batch"
    DO_URL = f"{API_BASE}/mtop/mf/act/infinite/do"
    DONE_URL = f"{API_BASE}/mtop/mf/act/infinite/done"
    DEFAULT_VENUE_PAGE_ID = "13880"
    DEFAULT_VENUE_PDL = "mishop"
    DEFAULT_VENUE_SIGN = "1a04e866dd9d421e5e16e21bb984b947"
    DEFAULT_ACT_ID = "6b24dc71d1a5d73191eea646"
    DEFAULT_TASK_ID = "6b24dc7187cc020e5e74b90b"
    TASK_TYPE = 110
    DEFAULT_UA = "MiShop/2604270937 CFNetwork/3860.200.71 Darwin/25.1.0"
    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    AUTH_KEYWORDS = ("未登录", "请登录", "登录失效", "登录过期", "重新登录", "unauthorized", "token")
    ALREADY_KEYWORDS = ("已签到", "已完成", "重复", "上限", "已经参加", "次数已用完")
    TIMEOUT = 20
    DEFAULT_RETRIES = 3

    def __init__(
        self,
        cookie,
        *,
        user_id="",
        ua="",
        d_id="",
        d_model="",
        act_id="",
        task_id="",
        proxy="",
        name="",
        max_retries=DEFAULT_RETRIES,
    ):
        self.cookie_dict = self.parse_cookie(cookie)
        self.user_id = (user_id or self.cookie_dict.get("userId") or self.cookie_dict.get("cUserId") or "").strip()
        self.ua = (ua or self.DEFAULT_UA).strip()
        self.d_id = (d_id or "").strip()
        self.d_model = (d_model or "").strip()
        self.custom_act_id = (act_id or "").strip()
        self.custom_task_id = (task_id or "").strip()
        self.act_id = self.custom_act_id or self.DEFAULT_ACT_ID
        self.task_id = self.custom_task_id or self.DEFAULT_TASK_ID
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))

        self.session = requests.Session()
        headers = {
            "User-Agent": self.ua,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "x-user-agent": "channel/mishop platform/mishop.ios",
            "equipmenttype": "2",
        }
        if self.d_id:
            headers["d-id"] = self.d_id
        if self.d_model:
            headers["d-model"] = self.d_model
        self.session.headers.update(headers)
        for ck_k, ck_v in self.cookie_dict.items():
            self.session.cookies.set(ck_k, ck_v, domain=".mi.com")
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    @staticmethod
    def parse_cookie(cookie_str):
        if not cookie_str:
            return {}
        raw = re.sub(r"[\r\n]+", "; ", str(cookie_str).strip())
        cookies = {}
        for chunk in raw.split(";"):
            item = re.sub(r"^\s*cookie\s*:\s*", "", chunk.strip(), flags=re.IGNORECASE)
            if not item or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key, value = key.strip(), value.strip()
            if not key or key.lower() == "cookie":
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
        kwargs.setdefault("verify", resolve_tls_verify("MISHOP_INSECURE_TLS"))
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

    @classmethod
    def _is_auth_failed(cls, status_code, payload):
        if status_code in (401, 403):
            return True
        if not isinstance(payload, dict):
            return False
        code = payload.get("code")
        if code in (401, 10004, 20001, "401"):
            return True
        msg = str(payload.get("message") or payload.get("desc") or "").lower()
        return any(kw in msg for kw in cls.AUTH_KEYWORDS)

    @staticmethod
    def _format_awards(award_list):
        if not isinstance(award_list, list):
            return ""
        items = []
        for award in award_list:
            if not isinstance(award, dict):
                continue
            name = str(award.get("awardName") or award.get("customAwardName") or award.get("name") or "").strip()
            val = award.get("awardValue")
            if val in (None, ""):
                val = award.get("awardCount") or award.get("count") or award.get("num")
            prefix = "阶段奖 " if award.get("conditionType") == 4 else ""
            if name and val not in (None, "", 0, "0"):
                items.append(f"{prefix}+{val} {name}")
            elif name:
                items.append(f"{prefix}{name}")
            elif val not in (None, "", 0, "0"):
                items.append(f"{prefix}+{val}")
        return "、".join(items)

    @staticmethod
    def _safe_int(value, default=None):
        if value is None or isinstance(value, bool):
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @classmethod
    def _parse_venue_entry(cls, jump_url):
        if not jump_url:
            return None
        text = str(jump_url).strip()
        if not text:
            return None

        candidates = [text]
        try:
            qs = parse_qs(urlparse(text).query)
        except ValueError:
            qs = {}
        for key in ("url", "jumpUrl", "target", "link"):
            for val in qs.get(key) or []:
                if val:
                    candidates.append(val)

        for raw in candidates:
            for target in (raw, unquote(raw)):
                try:
                    target_qs = parse_qs(urlparse(target).query)
                except ValueError:
                    target_qs = {}
                page_id = (target_qs.get("pageid") or target_qs.get("page_id") or [""])[0].strip()
                sign = (target_qs.get("sign") or [""])[0].strip()
                pdl = (target_qs.get("pdl") or [cls.DEFAULT_VENUE_PDL])[0].strip() or cls.DEFAULT_VENUE_PDL
                if page_id and sign:
                    return page_id, pdl, sign

                m_pid = re.search(r"(?:^|[?&])page_?id=(\d+)", target)
                m_sign = re.search(r"(?:^|[?&])sign=([0-9a-fA-F]+)", target)
                if m_pid and m_sign:
                    m_pdl = re.search(r"(?:^|[?&])pdl=([^&#]+)", target)
                    pdl = m_pdl.group(1).strip() if m_pdl else cls.DEFAULT_VENUE_PDL
                    return m_pid.group(1), pdl or cls.DEFAULT_VENUE_PDL, m_sign.group(1)
        return None

    @classmethod
    def _extract_server_time_ms(cls, payload):
        if isinstance(payload, dict):
            attachments = payload.get("attachments")
            if isinstance(attachments, dict):
                ts = cls._safe_int(attachments.get("timestamp"))
                if ts and ts > 0:
                    return ts
        return int(time.time() * 1000)

    @classmethod
    def _extract_floor_fallback_act_id(cls, floor):
        if not isinstance(floor, dict):
            return ""
        floor_data = floor.get("data") if isinstance(floor.get("data"), dict) else {}
        query_cfg = floor_data.get("query") if isinstance(floor_data.get("query"), dict) else {}
        query_body = query_cfg.get("body") if isinstance(query_cfg.get("body"), dict) else {}
        query_act_id = str(query_body.get("actId") or "").strip()
        if query_act_id:
            return query_act_id

        for q in floor.get("query_list") or []:
            if not isinstance(q, dict) or q.get("resolver") != "infinite-task":
                continue
            param_raw = q.get("parameter")
            param_obj = None
            if isinstance(param_raw, dict):
                param_obj = param_raw
            elif isinstance(param_raw, str) and param_raw.strip():
                try:
                    param_obj = json.loads(param_raw)
                except ValueError:
                    param_obj = None
            if isinstance(param_obj, dict):
                act_id = str(param_obj.get("actId") or "").strip()
                if act_id:
                    return act_id

        # floor.data.actId 在活动换期时可能仍残留旧期 ID，仅作最后兜底
        return str(floor_data.get("actId") or "").strip()

    @classmethod
    def _build_candidate(
        cls,
        *,
        act_id,
        task_id,
        task_name,
        start_time,
        end_time,
        server_time_ms,
        from_task_floor,
        can_do=True,
    ):
        act_id = str(act_id or "").strip()
        task_id = str(task_id or "").strip()
        if not act_id or not task_id:
            return None
        start_ms = cls._safe_int(start_time)
        end_ms = cls._safe_int(end_time)
        is_started = start_ms is None or start_ms <= 0 or server_time_ms >= start_ms
        is_not_ended = end_ms is None or end_ms <= 0 or server_time_ms <= end_ms
        return {
            "act_id": act_id,
            "task_id": task_id,
            "task_name": str(task_name or "").strip(),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "is_active": is_started and is_not_ended,
            "can_do": can_do,
            "from_task_floor": bool(from_task_floor),
        }

    @staticmethod
    def _candidate_rank(cand):
        return (
            1 if cand["is_active"] else 0,
            1 if cand["can_do"] is not False else 0,
            1 if cand["from_task_floor"] else 0,
            1 if "签到" in cand["task_name"] else 0,
            cand["end_ms"] or 0,
        )

    @classmethod
    def _extract_checkin_candidates_from_floors(cls, floors, server_time_ms):
        if not isinstance(floors, list):
            return []
        candidates = []
        for floor in floors:
            if not isinstance(floor, dict):
                continue
            from_task_floor = str(floor.get("module_key") or "").strip() == "mi_task_floor"
            floor_data = floor.get("data") if isinstance(floor.get("data"), dict) else {}
            fallback_act_id = cls._extract_floor_fallback_act_id(floor)
            task_list = floor_data.get("actIdList")
            if not isinstance(task_list, list):
                continue
            for task in task_list:
                if not isinstance(task, dict):
                    continue
                raw_type = task.get("type") if task.get("type") is not None else task.get("taskType")
                if cls._safe_int(raw_type) != cls.TASK_TYPE:
                    continue
                cand = cls._build_candidate(
                    act_id=task.get("actId") or fallback_act_id,
                    task_id=task.get("id") or task.get("taskId"),
                    task_name=task.get("taskName"),
                    start_time=task.get("startTime"),
                    end_time=task.get("endTime"),
                    server_time_ms=server_time_ms,
                    from_task_floor=from_task_floor,
                )
                if cand:
                    candidates.append(cand)
        return candidates

    @classmethod
    def _extract_infinite_queries_from_floors(cls, floors):
        if not isinstance(floors, list):
            return []
        prioritized = []
        other = []
        seen = set()
        for floor in floors:
            if not isinstance(floor, dict):
                continue
            is_task_floor = str(floor.get("module_key") or "").strip() == "mi_task_floor"
            for q in floor.get("query_list") or []:
                if not isinstance(q, dict) or q.get("resolver") != "infinite-task":
                    continue
                sign = str(q.get("sign") or "").strip()
                param_raw = q.get("parameter")
                if not sign or not param_raw:
                    continue
                param_str = param_raw if isinstance(param_raw, str) else json.dumps(param_raw, separators=(",", ":"))
                try:
                    param_obj = json.loads(param_str)
                except ValueError:
                    param_obj = None
                if isinstance(param_obj, dict) and not is_task_floor:
                    type_list = param_obj.get("taskTypeList")
                    if isinstance(type_list, list) and type_list:
                        parsed_types = {cls._safe_int(t) for t in type_list}
                        if cls.TASK_TYPE not in parsed_types:
                            continue
                key = (sign, param_str)
                if key in seen:
                    continue
                seen.add(key)
                entry = {
                    "resolver": "infinite-task",
                    "sign": sign,
                    "parameter": param_str,
                    "variable": q.get("variable") if isinstance(q.get("variable"), dict) else {},
                }
                if is_task_floor:
                    prioritized.append(entry)
                else:
                    other.append(entry)
        return prioritized + other

    @classmethod
    def _extract_checkin_candidates_from_batch(cls, batch_res, fallback_time_ms):
        if not isinstance(batch_res, dict):
            return []
        data = batch_res.get("data") if isinstance(batch_res.get("data"), dict) else {}
        result_list = data.get("result_list")
        if not isinstance(result_list, list):
            return []
        candidates = []
        for block in result_list:
            if not isinstance(block, dict):
                continue
            components = block.get("components")
            if not isinstance(components, list):
                continue
            for comp in components:
                if not isinstance(comp, dict):
                    continue
                raw_type = comp.get("taskType") if comp.get("taskType") is not None else comp.get("type")
                if cls._safe_int(raw_type) != cls.TASK_TYPE:
                    continue
                server_ms = cls._safe_int(comp.get("serverTime")) or fallback_time_ms
                cand = cls._build_candidate(
                    act_id=comp.get("actId"),
                    task_id=comp.get("taskId") or comp.get("id"),
                    task_name=comp.get("taskName"),
                    start_time=comp.get("startTime"),
                    end_time=comp.get("endTime"),
                    server_time_ms=server_ms,
                    from_task_floor=True,
                    can_do=comp.get("canDo"),
                )
                if cand:
                    candidates.append(cand)
        return candidates

    def _request_json(self, method, url, **kwargs):
        resp, err = self._request(method, url, **kwargs)
        if err or resp is None:
            return None, err, 0
        try:
            data = resp.json()
        except ValueError:
            return None, f"接口返回非 JSON (HTTP {resp.status_code})", resp.status_code
        return data, "", resp.status_code

    def _call_mtop(self, url, payload_obj):
        return self._request_json("POST", url, json=[{}, payload_obj])

    def _fetch_venue_entry_from_personal_home(self):
        payload = {}
        for k in ("lat", "lng"):
            if self.cookie_dict.get(k):
                payload[k] = self.cookie_dict[k]
        res, err, _ = self._call_mtop(self.PERSONAL_HOME_URL, payload)
        if err or not isinstance(res, dict) or res.get("code") != 0:
            return None
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        assets = data.get("personalAssets") if isinstance(data.get("personalAssets"), dict) else {}
        remind = assets.get("miGoldRemindInfos")
        items = remind if isinstance(remind, list) else [remind]
        for item in items:
            if not isinstance(item, dict):
                continue
            entry = self._parse_venue_entry(item.get("jumpUrl"))
            if entry:
                return entry
        return None

    def _fetch_checkin_ids_from_venue(self, page_id, pdl, sign, entry_source):
        params = {"page_id": page_id, "pdl": pdl, "sign": sign}
        page_res, page_err, _ = self._request_json(
            "GET",
            self.VENUE_PAGE_URL,
            params=params,
            headers={"Content-Type": None},
        )
        if page_err or not isinstance(page_res, dict) or page_res.get("code") != 0:
            return None, ""

        server_time_ms = self._extract_server_time_ms(page_res)
        page_data = page_res.get("data") if isinstance(page_res.get("data"), dict) else {}
        floors = page_data.get("floors")
        page_candidates = self._extract_checkin_candidates_from_floors(floors, server_time_ms)
        best = max(page_candidates, key=self._candidate_rank) if page_candidates else None
        best_src = f"{entry_source}/venue/page" if best else ""
        if best and best["is_active"]:
            return best, best_src

        queries = self._extract_infinite_queries_from_floors(floors)
        if queries:
            batch_res, batch_err, _ = self._request_json(
                "POST",
                self.VENUE_BATCH_URL,
                params=params,
                json={"query_list": queries},
            )
            if not batch_err and isinstance(batch_res, dict) and batch_res.get("code") == 0:
                batch_time_ms = self._extract_server_time_ms(batch_res) or server_time_ms
                batch_candidates = self._extract_checkin_candidates_from_batch(batch_res, batch_time_ms)
                if batch_candidates:
                    batch_best = max(batch_candidates, key=self._candidate_rank)
                    if best is None or self._candidate_rank(batch_best) > self._candidate_rank(best):
                        best = batch_best
                        best_src = f"{entry_source}/venue/batch"

        return best, best_src

    def _resolve_checkin_ids(self):
        if self.custom_act_id and self.custom_task_id:
            self.act_id = self.custom_act_id
            self.task_id = self.custom_task_id
            return

        venue_entries = []
        seen_entries = set()
        home_entry = self._fetch_venue_entry_from_personal_home()
        if home_entry:
            venue_entries.append((home_entry, "personalHome"))
            seen_entries.add(home_entry)

        default_entry = (self.DEFAULT_VENUE_PAGE_ID, self.DEFAULT_VENUE_PDL, self.DEFAULT_VENUE_SIGN)
        if default_entry not in seen_entries:
            venue_entries.append((default_entry, f"page_{self.DEFAULT_VENUE_PAGE_ID}"))

        best_cand = None
        best_src = ""
        for (pid, pdl, sign), entry_src in venue_entries:
            cand, src = self._fetch_checkin_ids_from_venue(pid, pdl, sign, entry_src)
            if cand and (best_cand is None or self._candidate_rank(cand) > self._candidate_rank(best_cand)):
                best_cand = cand
                best_src = src
            if best_cand and best_cand["is_active"]:
                break

        if best_cand:
            self.act_id = self.custom_act_id or best_cand["act_id"]
            self.task_id = self.custom_task_id or best_cand["task_id"]
            print(f"[动态获取] actId={self.act_id}, taskId={self.task_id} (来源: {best_src})")
        else:
            self.act_id = self.custom_act_id or self.DEFAULT_ACT_ID
            self.task_id = self.custom_task_id or self.DEFAULT_TASK_ID
            print(f"[动态获取] 会场接口未返回签到任务，回退默认 ID: actId={self.act_id}, taskId={self.task_id}")

    def _finish_task(self, task_token, rows):
        done_res, done_err, done_status = self._call_mtop(
            self.DONE_URL,
            {"taskToken": task_token, "actId": self.act_id, "taskType": self.TASK_TYPE},
        )
        if done_err or not isinstance(done_res, dict):
            rows.append(("签到结果", f"领奖请求失败 ({done_err or '响应异常'})"))
            return
        if self._is_auth_failed(done_status, done_res):
            rows.append(("签到结果", "Cookie 已失效，请重新抓取"))
            return

        done_msg = str(done_res.get("message") or done_res.get("msg") or done_res.get("desc") or "").strip()
        done_data = done_res.get("data") if isinstance(done_res.get("data"), dict) else {}
        if done_res.get("code") == 0 or done_data.get("awardList"):
            awards = self._format_awards(done_data.get("awardList"))
            rows.append(("签到结果", f"签到成功{f' ({awards})' if awards else ''}"))
            task_info = done_data.get("taskInfo") if isinstance(done_data.get("taskInfo"), dict) else {}
            series = task_info.get("doneInSeriesCount")
            if series in (None, ""):
                series = done_data.get("doneInSeriesCount")
            if series not in (None, ""):
                rows.append(("连续签到", f"{series} 天"))
        elif any(kw in done_msg for kw in self.ALREADY_KEYWORDS) or done_res.get("code") in (10002, 20003, 200001):
            rows.append(("签到结果", f"今日已签到{f' ({done_msg})' if done_msg else ''}"))
        else:
            reason = done_msg or f"code={done_res.get('code')}"
            rows.append(("签到结果", f"签到失败 ({reason})"))

    def run(self):
        if not self.cookie_dict:
            return "签到结果: 未配置有效 Cookie"
        if not any(k.lower() == "servicetoken" for k in self.cookie_dict):
            return "签到结果: Cookie 缺少 serviceToken，请重新抓取"

        rows = []
        label = self.name or (f"UID {self.user_id}" if self.user_id else "")
        if label:
            rows.append(("账号", label))

        self._resolve_checkin_ids()

        do_res, do_err, do_status = self._call_mtop(
            self.DO_URL,
            {"taskId": self.task_id, "actId": self.act_id},
        )
        if do_err or not isinstance(do_res, dict):
            rows.append(("签到结果", f"请求失败 ({do_err or '响应异常'})"))
        elif self._is_auth_failed(do_status, do_res):
            rows.append(("签到结果", "Cookie 已失效，请重新打开小米商城签到页抓包"))
        else:
            do_msg = str(do_res.get("message") or do_res.get("msg") or do_res.get("desc") or "").strip()
            do_data = do_res.get("data") if isinstance(do_res.get("data"), dict) else {}
            task_token = str(do_data.get("taskToken") or "").strip()
            if task_token:
                self._finish_task(task_token, rows)
            elif any(kw in do_msg for kw in self.ALREADY_KEYWORDS) or do_res.get("code") in (10002, 20003, 200001):
                rows.append(("签到结果", f"今日已签到{f' ({do_msg})' if do_msg else ''}"))
            else:
                reason = do_msg or f"code={do_res.get('code')}"
                rows.append(("签到结果", f"签到失败 ({reason})"))

        return "\n".join(f"{k}: {v}" for k, v in rows)


def _split_raw_accounts(raw_text):
    items = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "&" in line and "=" in line:
            parts = [p.strip() for p in line.split("&") if p.strip()]
            if all(("servicetoken=" in p.lower()) for p in parts):
                items.extend(parts)
                continue
        items.append(line)
    return items


def load_accounts():
    raw = (os.getenv("MISHOP_COOKIE") or os.getenv("MISHOP_COOKIES") or os.getenv("MI_SHOP_COOKIE") or "").strip()
    default_ua = (os.getenv("MISHOP_UA") or "").strip()
    default_proxy = (os.getenv("MISHOP_PROXY") or "").strip()
    default_act_id = (os.getenv("MISHOP_ACT_ID") or "").strip()
    default_task_id = (os.getenv("MISHOP_TASK_ID") or "").strip()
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
                        accounts.append(
                            {
                                "cookie": item.strip(),
                                "userId": "",
                                "ua": default_ua,
                                "dId": "",
                                "dModel": "",
                                "act_id": default_act_id,
                                "task_id": default_task_id,
                                "proxy": default_proxy,
                                "name": "",
                            }
                        )
                    elif isinstance(item, dict) and item.get("cookie"):
                        accounts.append(
                            {
                                "cookie": str(item["cookie"]).strip(),
                                "userId": str(item.get("userId") or item.get("user_id") or "").strip(),
                                "ua": str(item.get("ua") or default_ua).strip(),
                                "dId": str(item.get("dId") or item.get("d_id") or "").strip(),
                                "dModel": str(item.get("dModel") or item.get("d_model") or "").strip(),
                                "act_id": str(item.get("actId") or item.get("act_id") or default_act_id).strip(),
                                "task_id": str(item.get("taskId") or item.get("task_id") or default_task_id).strip(),
                                "proxy": str(item.get("proxy") or default_proxy).strip(),
                                "name": str(item.get("name") or "").strip(),
                            }
                        )
                return accounts
        except json.JSONDecodeError:
            pass

    return [
        {
            "cookie": item,
            "userId": "",
            "ua": default_ua,
            "dId": "",
            "dModel": "",
            "act_id": default_act_id,
            "task_id": default_task_id,
            "proxy": default_proxy,
            "name": "",
        }
        for item in _split_raw_accounts(raw)
    ]


def main():
    title = (os.getenv("MISHOP_NOTIFY_TITLE") or "小米商城每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("MISHOP_RETRY") or str(MiShopCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = MiShopCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 MISHOP_COOKIE 环境变量，请先在青龙面板配置小米商城 Cookie。"
        print(msg)
        send_notification(title, msg)
        return

    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = MiShopCheckIn(
            cookie=acc["cookie"],
            user_id=acc.get("userId", ""),
            ua=acc.get("ua", ""),
            d_id=acc.get("dId", ""),
            d_model=acc.get("dModel", ""),
            act_id=acc.get("act_id", ""),
            task_id=acc.get("task_id", ""),
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
            max_retries=max_retries,
        )
        result = checker.run()
        header = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        sections.append(f"{header}{result}")

    summary = "\n\n".join(sections)
    print(summary)
    send_notification(title, summary)


if __name__ == "__main__":
    main()
