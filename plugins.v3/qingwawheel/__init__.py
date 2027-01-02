"""qingwapt.com 幸运转盘 V3：持久化提交防重、独立账本与 HHLottery 工作台契约。"""

import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal

from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase
from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config_form import DEFAULTS, build_form
from .helpers import (
    BATCH_OPTIONS,
    RULES,
    AccountingError,
    load_site_credentials,
    normalize_cookie,
    number,
    parse_page,
    parse_prizes,
    plain_text,
)
from .mail import MailboxCleaner, safe_exception_info


class _BalanceUnavailable(AccountingError):
    """A temporary read failure; no paid request has been made."""


class ResolveRequest(BaseModel):
    """人工核对未知付费结果：consumed=True 表示站点已扣除、仅补记消耗。"""

    model_config = ConfigDict(extra="forbid")
    consumed: bool


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(default=1, strict=True)
    limit: Literal[10, 25, 50, 100] = 50

    @field_validator("page")
    @classmethod
    def clamp_page(cls, value: int) -> int:
        return max(1, value)


def _now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


NOTICE_WIDTH = 14


def _notice_len(text):
    """通知行宽：BMP 字符计 1，补充平面 emoji 计 2（与浏览器字符串长度一致）。"""
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in str(text))


def _notice_fit(text, limit=NOTICE_WIDTH):
    value = " ".join(str(text or "").split())
    if _notice_len(value) <= limit:
        return value
    out = ""
    for ch in value:
        if _notice_len(out + ch) > max(0, limit - 1):
            break
        out += ch
    return out + "…"


def _notice_time():
    value = _now()
    try:
        return datetime.fromisoformat(str(value)).strftime("🕒 %m-%d %H:%M")
    except ValueError:
        return f"🕒 {str(value)[5:16]}"


def _notice_field(icon, label, value):
    """单行放得下就一行，否则标签一行、数值一行；保证每行不超过 14 字宽。"""
    value = " ".join(str(value).split())
    for candidate in (f"{icon} {label}：{value}", f"{icon} {label} {value}"):
        if _notice_len(candidate) <= NOTICE_WIDTH:
            return [candidate]
    compact = value.replace(",", "")
    for candidate in (f"{icon} {label}：{compact}", f"{icon} {label} {compact}"):
        if _notice_len(candidate) <= NOTICE_WIDTH:
            return [candidate]
    tail = value if _notice_len(value) <= NOTICE_WIDTH else _notice_fit(value)
    return [f"{icon} {label}", tail]


def _notice_single(icon, label, value, unit=""):
    """大奖前五行用：尽量压成一行，依次去掉单位空格、千分位和标签。"""
    value = " ".join(str(value).split())
    compact = value.replace(",", "")
    suffix = f" {unit}" if unit else ""
    candidates = [
        f"{icon} {label}：{value}{suffix}",
        f"{icon} {label}：{compact}{suffix}",
        f"{icon} {label}：{compact}{unit}",
        f"{icon} {label}{compact}{unit}",
    ] if label else []
    candidates += [
        f"{icon} {compact}{unit}",
        f"{icon}{compact}{unit}",
        f"{icon} {compact}",
        f"{icon}{compact}",
    ]
    for candidate in candidates:
        if candidate and _notice_len(candidate) <= NOTICE_WIDTH:
            return candidate
    return _notice_fit(candidates[0], NOTICE_WIDTH)


def _notice_item(name, count):
    """奖品行：长名称先单独一行，数量缩进一行，保留完整名称与数量。"""
    name = " ".join(str(name or "").split())
    suffix = f" ×{count}"
    if _notice_len("• " + name + suffix) <= NOTICE_WIDTH:
        return f"• {name}{suffix}"
    if _notice_len("• " + name) <= NOTICE_WIDTH:
        return f"• {name}\n  ×{count}"
    return f"• {_notice_fit(name, NOTICE_WIDTH - 2)}\n  ×{count}"


def _notice_num(value):
    text = f"{float(value):,.2f}"
    return text[:-3] if text.endswith(".00") else text


def _notice_reason(reason):
    """停止原因压缩到 11 字，保留可核对的关键事实。"""
    text = " ".join(str(reason or "已完成").split())
    replacements = (
        ("命中大奖，已按设置停止", "大奖后停止"),
        ("命中大奖后停止", "大奖后停止"),
        ("达到最大抽奖次数", "达到上限"),
        ("达到本轮安全上限", "达到上限"),
        ("保留魔力或余额不足", "余额不足"),
        ("保留蝌蚪或余额不足", "余额不足"),
        ("读取站点或账本失败", "读取失败"),
        ("用户手动停止", "手动停止"),
        ("配置重载", "配置变更"),
        ("配置已变更", "配置变更"),
        ("插件服务停止", "服务停止"),
        ("已完成", "完成"),
    )
    for old, new in replacements:
        if old in text:
            return _notice_fit(new, NOTICE_WIDTH - 3)
    return _notice_fit(text, NOTICE_WIDTH - 3)


def _notice_hit_items(hits):
    items = []
    for hit in hits:
        name, sep, count = str(hit).rpartition(" ×")
        if not sep:
            name, count = str(hit), "1"
        items.append((" ".join(name.split()), count.strip()))
    return items


def _notice_hits(hits):
    """大奖奖品行：优先完整展示，过长时压缩名称并保留数量；返回(行, 是否截断)。"""
    items = [(name, f"×{count}") for name, count in _notice_hit_items(hits)]
    full = "、".join(name + suffix for name, suffix in items)
    if _notice_len("🏆 " + full) <= NOTICE_WIDTH:
        return "🏆 " + full, False
    compact = "、".join(name.replace(" ", "") + suffix for name, suffix in items)
    if _notice_len("🏆" + compact) <= NOTICE_WIDTH:
        return "🏆" + compact, False
    if len(items) == 1:
        name, suffix = items[0]
        room = max(1, NOTICE_WIDTH - _notice_len("🏆 ") - _notice_len(suffix))
        return f"🏆 {_notice_fit(name, room)}{suffix}", True
    suffix = f"等{len(items)}项"
    room = max(1, NOTICE_WIDTH - _notice_len("🏆 ") - _notice_len(suffix))
    return f"🏆 {_notice_fit(items[0][0], room)}{suffix}", True


def _summary(records):
    result = {"rounds": len(records), "count": 0, "cost": 0, "earned": 0, "wins": 0}
    for record in records:
        for key in ("count", "cost", "earned", "wins"):
            result[key] += number(record.get(key))
    result["pnl"] = result["earned"] - result["cost"]
    return result


def _merge_prizes(target, source):
    for name, prize in source.items():
        entry = target.setdefault(name, {**prize, "count": 0, "total": 0})
        entry["count"] += prize["count"]
        entry["total"] += prize["total"]


class QingWaWheel(_PluginBase):
    plugin_name = "青蛙幸运大转盘·焕新版"
    plugin_desc = "青蛙幸运大转盘工作台：单抽与 5/10 连抽、定时、通知、独立盈亏账本与只读站点记录"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/qingwawheel.png"
    plugin_version = "3.0.5"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "qingwawheel_"
    plugin_order = 0
    auth_level = 2
    HOST = "https://www.qingwapt.com"
    DATA_KEY = "qingwawheel_data"
    STOP_TIMEOUT = 5
    RECORD_LIMIT = 200

    def __init__(self):
        super().__init__()
        self._lock = threading.RLock()
        self._data_lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._config = {**DEFAULTS, "confirm_unknown_mail": False}
        self._stop_cause = None
        self._mail_status = {"state": "idle", "deleted": 0}
        self._generation = 0
        self._active_token = None
        self._queued_generation = None
        self._thread = None
        self._workers = set()
        self._stop = threading.Event()
        self._service_stopping = False
        self._running = False
        self._error = None
        self._storage_failed = False
        # Callable(domain) -> {cookie, ua, proxy}, supplied by the host SDK boundary.
        self._site_service = None

    def _load_data(self):
        data = self.get_data(self.DATA_KEY)
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("插件账本格式无效，停止提交")
        data = deepcopy(data)
        data.setdefault("round_records", [])
        if not isinstance(data["round_records"], list):
            raise ValueError("插件轮次账本格式无效")
        if "totals" not in data:
            data["totals"] = _summary(data["round_records"])
        data.setdefault("confirmed", [])
        data.setdefault("confirmed_seq", 0)
        data.setdefault("statistics_seq", 0)
        if not isinstance(data["confirmed"], list):
            raise ValueError("基础流水格式无效，禁止提交")
        data.setdefault("unknown_history", [])
        if not isinstance(data["totals"], dict):
            raise ValueError("插件累计账本格式无效")
        data.setdefault("balance", {"value": None, "time": None})
        data.setdefault(
            "site_records", {"records": [], "total": 0, "page": 1, "limit": 50, "refreshed_at": None, "error": None}
        )
        return data

    def _store(self, data):
        """Verify durable writes before admitting a paid request or clearing its guard."""
        try:
            self.save_data(self.DATA_KEY, deepcopy(data))
            if self.get_data(self.DATA_KEY) != data:
                raise OSError("账本写入校验失败")
        except Exception:
            self._storage_failed = True
            raise

    def _journal_result_locked(self, data, pending, result, cost, balance, stop_reason="运行中"):
        """Keep only unapplied confirmations; this durable journal is the paid gate."""
        seq = data["confirmed_seq"] + 1
        data["confirmed"].append(
            {"id": pending["id"], "seq": seq, "round_id": pending["round_id"],
             "time": pending["time"], "result": deepcopy(result), "cost": cost,
             "balance": balance, "stop_reason": stop_reason}
        )
        data["confirmed_seq"] = seq
        data["statistics_dirty"] = True
        data["balance"] = {"value": balance, "time": _now()}

    def _store_statistics(self, data):
        # A failed derived write must not poison the independently verified paid gate.
        self.save_data(self.DATA_KEY, deepcopy(data))
        if self.get_data(self.DATA_KEY) != data:
            raise OSError("派生统计写入校验失败")

    def _refresh_statistics(self, data):
        """Apply only backlog after the checkpoint, then compact atomically with it."""
        if not data["confirmed"]:
            return data
        try:
            updated = deepcopy(data)
            for entry in updated["confirmed"]:
                if entry["seq"] <= updated["statistics_seq"]:
                    continue
                if entry["seq"] != updated["statistics_seq"] + 1:
                    raise AccountingError("基础流水序号不连续")
                self._apply_result_locked(
                    updated, entry, entry["result"], entry["cost"], entry["balance"], entry["stop_reason"]
                )
                updated["statistics_seq"] = entry["seq"]
            updated["confirmed"] = []
            updated["statistics_dirty"] = False
            self._store_statistics(updated)
            return updated
        except Exception as error:
            logger.warning("%s 统计待补算，基础流水已保留（%s）", self.plugin_name, type(error).__name__)
            return data

    @staticmethod
    def _close_client(client):
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.warning("转盘会话关闭失败")

    def _balance_for_run(self, client, token, settings, budget, unit_cost):
        """Retry reads in bounded groups; wait for recovery without an initial budget."""
        while not self._cancelled(token):
            for attempt in range(3):
                try:
                    balance, cost = self._fetch_balance(client)
                    return client, balance, cost
                except _BalanceUnavailable:
                    logger.warning("%s 余额暂时不可读（%s/3）", self.plugin_name, attempt + 1)
                if attempt < 2 and self._stop.wait(max(1, settings["interval"])):
                    return client, None, None
                if self._cancelled(token):
                    return client, None, None
            self._close_client(client)
            client = self._client()
            if budget is not None and unit_cost is not None:
                logger.warning("%s 已重建会话，沿用本轮保守余额预算", self.plugin_name)
                return client, budget, unit_cost
            if self._stop.wait(max(5, settings["interval"])):
                return client, None, None
        return client, None, None

    @staticmethod
    def _rate_limited(payload):
        message = str(payload.get("msg") or "").casefold()
        return any(word in message for word in ("限流", "频繁", "太快", "冷却", "请求过快", "too many requests", "rate limit"))

    @staticmethod
    def _refusal_delay(response, attempt, interval):
        retry_after = 0
        headers = getattr(response, "headers", None)
        value = headers.get("Retry-After") if hasattr(headers, "get") else None
        if isinstance(value, (str, int, float)):
            try:
                retry_after = max(0, float(value))
            except (TypeError, ValueError):
                try:
                    retry_after = max(0, parsedate_to_datetime(value).timestamp() - time.time())
                except (TypeError, ValueError, OverflowError):
                    pass
        delay = max(interval * 2 ** min(attempt - 1, 3), retry_after)
        return max(30, interval * 4, delay) if attempt >= 3 else delay

    def init_plugin(self, config=None):
        with self._lock:
            if self._service_stopping:
                return
            config = dict(config or {})
            normalized = dict(DEFAULTS)
            for key in DEFAULTS:
                if key in config:
                    normalized[key] = config[key]
            for key in ("enabled", "notify", "grand_stop", "gambler_mode"):
                normalized[key] = bool(normalized[key])
            for key in ("max_count", "reserve_beans", "notify_interval"):
                normalized[key] = max(0, int(number(normalized[key], DEFAULTS[key])))
            normalized["interval"] = max(1, min(30, number(normalized["interval"], 8)))
            batch = int(number(normalized["batch_size"], 1))
            normalized["batch_size"] = batch if batch in (1, *BATCH_OPTIONS) else 1
            normalized["cron"] = str(normalized["cron"] or DEFAULTS["cron"])
            normalized["big_prize_keywords"] = str(normalized["big_prize_keywords"] or "")
            source = str(normalized["cookie_source"] or "site").strip().lower()
            normalized["cookie_source"] = "manual" if source == "manual" else "site"
            # 手动 Cookie 原样保存在插件配置里（用户显式选择），但永不进入日志与工作台快照。
            normalized["cookie"] = (
                normalize_cookie(normalized["cookie"]) if normalized["cookie_source"] == "manual" else ""
            )
            normalized["clean_mail"] = str(config.get("clean_mail", False)).strip().lower() in (
                "true", "1"
            )
            normalized["confirm_unknown_mail"] = False
            normalized["onlyonce"] = normalized["stop_current"] = False
            self._generation += 1
            self._queued_generation = None
            active = self._active_token is not None
            if active:
                changed = any(
                    normalized.get(key) != self._config.get(key)
                    for key in set(normalized) | set(self._config)
                    if key not in ("onlyonce", "stop_current", "confirm_unknown_mail")
                )
                self._stop_cause = (
                    "config"
                    if self._stop_cause == "config" or not config.get("stop_current") or changed
                    else "manual"
                )
                self._stop.set()
            self._config = normalized
            self.update_config(deepcopy(normalized))
            if str(config.get("confirm_unknown_mail", False)).strip().lower() in ("true", "1"):
                self._confirm_unknown_mail()
            if config.get("onlyonce") and not config.get("stop_current"):
                if active:
                    self._queued_generation = self._generation
                else:
                    self._start_worker("onlyonce")

    def get_state(self):
        return bool(self._config["enabled"] and not self._service_stopping)

    def get_service(self):
        if not self.get_state():
            return []
        try:
            trigger = CronTrigger.from_crontab(self._config["cron"])
        except ValueError:
            self._error = "定时表达式无效"
            return []
        return [
            {
                "id": "qingwawheel",
                "name": "青蛙幸运大转盘",
                "trigger": trigger,
                "func": self._lottery_job,
                "kwargs": {},
            }
        ]

    def _lottery_job(self):
        return self._start_worker("cron")

    def _start_worker(self, source="manual", expected_generation=None):
        with self._lock:
            if self._service_stopping:
                return False, "插件服务已停止"
            if expected_generation is not None and expected_generation != self._generation:
                return False, "排队任务已取消"
            if self._active_token is not None:
                return False, "抽奖任务正在运行或停止中"
            try:
                with self._data_lock:
                    pending = self._load_data().get("pending")
            except Exception:
                return False, "无法读取账本，禁止提交"
            if pending:
                try:
                    self._archive_pending("上次运行结果不明，已归档；未重发旧请求")
                except Exception:
                    return False, "无法归档上次待核对记录，禁止提交"
            if self._storage_failed:
                return False, "账本写入异常，禁止重复抽奖"
            settings = deepcopy(self._config)
            if (
                not settings["gambler_mode"]
                and settings["max_count"] > 0
                and settings["batch_size"] > 1
                and settings["max_count"] < settings["batch_size"]
            ):
                self._error = (
                    f"每轮上限 {settings['max_count']} 抽小于所选 {settings['batch_size']} 连抽；"
                    f"请把上限提高到至少 {settings['batch_size']}，或改回单抽"
                )
                logger.warning("青蛙 拒绝启动：%s", self._error)
                return False, self._error
            self._generation += 1
            token = self._generation
            self._active_token = token
            self._queued_generation = None
            self._stop.clear()
            self._stop_cause = None
            self._running = False
            self._error = None
            thread = None
            try:
                thread = threading.Thread(
                    target=self._worker_entry, args=(token, settings), name="qingwawheel-lottery", daemon=True
                )
                self._thread = thread
                self._workers = {worker for worker in self._workers if worker.is_alive()}
                self._workers.add(thread)
                thread.start()
            except Exception:
                if thread is not None:
                    self._workers.discard(thread)
                self._active_token = self._thread = None
                self._error = "抽奖任务启动失败"
                return False, self._error
            return True, "抽奖任务已启动"

    def _cancelled(self, token):
        return self._service_stopping or self._stop.is_set() or token != self._generation

    def _skip_optional_network(self):
        # Manual stop settles the round; reload/service stop start no new I/O.
        return self._service_stopping or self._stop_cause == "config"

    @staticmethod
    def _mail_protected(data):
        history = data.get("unknown_history", [])
        return (
            bool(data.get("pending"))
            or not isinstance(history, list)
            or any(
                not isinstance(entry, dict) or entry.get("mail_reviewed") is not True
                for entry in history
            )
        )

    def _confirm_unknown_mail(self):
        """Acknowledge archived evidence without resolving pending or changing accounts."""
        try:
            with self._data_lock:
                data = self._load_data()
                if self._active_token is not None or data.get("pending"):
                    logger.warning(
                        "%s 清信确认未应用：请先停止运行并核对 pending",
                        self.plugin_name,
                    )
                    return
                history = data.get("unknown_history", [])
                if not isinstance(history, list) or any(
                    not isinstance(item, dict) for item in history
                ):
                    raise TypeError("未知历史格式无效")
                if any(item.get("mail_reviewed") is not True for item in history):
                    for entry in history:
                        entry["mail_reviewed"] = True
                    self._store_statistics(
                        data
                    )  # Auxiliary failure must not poison the paid gate.
        except Exception as error:
            logger.warning(
                "%s 清信确认保存失败，继续保护邮件",
                self.plugin_name,
                exc_info=safe_exception_info(error),
            )

    def _cleanup_mail(self, client, settings):
        cleaner = None
        try:
            self._mail_status = {"state": "skipped", "deleted": 0}
            if (
                not settings.get("clean_mail")
                or client is None
                or self._skip_optional_network()
            ):
                return

            def protected():
                if self._skip_optional_network():
                    return True
                with self._data_lock:
                    return self._mail_protected(self._load_data())

            if protected():
                self._mail_status["state"] = "protected"
                logger.info("%s 保留中奖邮件：存在未核对结果", self.plugin_name)
                return
            self._mail_status["state"] = "running"
            cleaner = MailboxCleaner(client, self.HOST, protected)
            deleted = cleaner.clean()
            self._mail_status = {"state": "completed", "deleted": deleted}
            logger.info("%s 清信完成：已只读核验删除 %s 封", self.plugin_name, deleted)
        except Exception as error:
            self._mail_status = {
                "state": "failed",
                "deleted": cleaner.deleted if cleaner else 0,
            }
            logger.warning(
                "%s 清信失败；抽奖账本、结果和结束通知不受影响",
                self.plugin_name,
                exc_info=safe_exception_info(error),
            )

    def _worker_entry(self, token, settings):
        try:
            with self._lock:
                if self._cancelled(token):
                    return
                self._running = True
            self._lottery_run(token, settings)
        except Exception:
            # Avoid exposing exception strings containing request credentials.
            self._error = "抽奖任务异常停止；请检查账本与站点记录"
            logger.error("青蛙 抽奖任务异常停止")
        finally:
            with self._lock:
                if self._active_token == token:
                    self._active_token = self._thread = None
                    self._running = False
                queued = self._queued_generation
                self._queued_generation = None
            if queued is not None:
                self._start_worker("配置接管", expected_generation=queued)

    def _client(self):
        credentials = load_site_credentials(
            self._site_service,
            cookie_source=self._config.get("cookie_source", "site"),
            manual_cookie=self._config.get("cookie", ""),
        )
        kwargs = {
            "cookies": credentials["cookie"],
            "ua": credentials["ua"] or None,
            "referer": self.HOST + "/plugin/lucky-draw",
            "timeout": 20,
            "verify": True,
            "headers": {
                "User-Agent": credentials["ua"] or "Mozilla/5.0",
                "Origin": self.HOST,
                "Referer": self.HOST + "/plugin/lucky-draw",
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Accept": "application/json, text/html",
            },
        }
        if credentials["proxy"]:
            from app.sdk.config import settings

            kwargs["proxies"] = settings.PROXY
        return RequestUtils(**kwargs)

    def _read_balance(self, client):
        try:
            response = client.get_res(self.HOST + "/plugin/lucky-draw", allow_redirects=False)
        except Exception as error:
            raise _BalanceUnavailable("余额页面网络暂时不可用") from error
        if response is None:
            raise _BalanceUnavailable("余额页面读取失败，请检查网络或系统代理")
        if response.status_code == 429 or response.status_code >= 500:
            raise _BalanceUnavailable(f"余额页面暂时不可用（HTTP {response.status_code}）")
        if response.status_code != 200:
            # 站点对未登录/失效 Cookie 可能重定向到登录页，也可能直接返回 401/403。
            if response.status_code in (301, 302, 303, 307, 308, 401, 403):
                raise AccountingError("Cookie 已失效或未登录，请更新 Cookie 后重试")
            raise AccountingError(f"余额页面读取失败（HTTP {response.status_code}）")
        return parse_page(response.text)

    def _fetch_balance(self, client):
        balance, cost = self._read_balance(client)
        with self._data_lock:
            data = self._load_data()
            data["balance"] = {"value": balance, "time": _now()}
            data["cost_per_draw"] = cost
            self._store(data)
        return balance, cost

    def _do_draw(self, client, size):
        path = "/plugin/lucky-draw" if size == 1 else "/plugin/lucky-draw-bulk"
        payload = {} if size == 1 else {"option": BATCH_OPTIONS[size]}
        # RequestUtils does not retry POST; redirects are disabled to prevent resubmission.
        return client.post_res(self.HOST + path, data=payload, allow_redirects=False, timeout=90)

    def _begin_submission(self, token, size, cost, round_id):
        with self._lock:
            if self._cancelled(token):
                return False
            with self._data_lock:
                data = self._load_data()
                if data.get("pending") or self._storage_failed:
                    raise AccountingError("存在未确认提交")
                data["pending"] = {
                    "id": uuid.uuid4().hex,
                    "time": _now(),
                    "count": size,
                    "cost": cost,
                    "round_id": round_id,
                    "status": "outcome_unknown",
                }
                self._store(data)
        return True

    def _unknown(self, evidence=None):
        self._error = "抽奖结果待确认；已禁止再次提交，请核对站点中奖记录"
        with self._data_lock:
            data = self._load_data()
            if data.get("pending"):
                if isinstance(evidence, str):
                    data["pending"]["result"] = plain_text(evidence)
                data["balance"] = {"value": None, "time": _now()}
                self._store(data)

    def _archive_pending(self, reason="结果不明，已归档"):
        with self._data_lock:
            data = self._load_data()
            pending = data.pop("pending", None)
            if not isinstance(pending, dict):
                return None
            data["unknown_history"].append(
                {"time": pending.get("time") or _now(), "count": int(number(pending.get("count"))),
                 "cost": number(pending.get("cost")), "reason": reason}
            )
            data["unknown_history"] = data["unknown_history"][-200:]
            self._store(data)
            return pending

    def _commit_result(self, result, cost, balance, round_id):
        with self._data_lock:
            data = self._load_data()
            pending = data.get("pending")
            if not pending or pending["round_id"] != round_id:
                raise AccountingError("抽奖提交账本不匹配")
            self._journal_result_locked(data, pending, result, cost, balance)
            data.pop("pending")
            self._store(data)  # The confirmation and guard removal are verified before another POST.
            self._refresh_statistics(data)

    def _apply_result_locked(self, data, pending, result, cost, balance, stop_reason="运行中"):
        """把一次已确认结果写入轮次与累计账本；调用方负责持久化。"""
        round_id = pending["round_id"]
        records = data["round_records"]
        record = next((item for item in records if item.get("id") == round_id), None)
        if record is None:
            record = {
                "id": round_id,
                "number": int(number(data["totals"].get("rounds"))) + 1,
                # 补记时保留原始抽奖时间，不使用核对时间。
                "time": str(pending.get("time") or _now()),
                "count": 0,
                "cost": 0,
                "earned": 0,
                "wins": 0,
                "prizes": {},
                "stop_reason": stop_reason,
            }
            records.append(record)
            data["totals"]["rounds"] = number(data["totals"].get("rounds")) + 1
        for key in ("count", "earned", "wins"):
            record[key] += result[key]
            data["totals"][key] = number(data["totals"].get(key)) + result[key]
        record["cost"] += cost
        record["pnl"] = record["earned"] - record["cost"]
        record["balance"] = balance
        _merge_prizes(record["prizes"], result["prizes"])
        data["totals"]["cost"] = number(data["totals"].get("cost")) + cost
        data["totals"]["pnl"] = number(data["totals"].get("earned")) - data["totals"]["cost"]
        data["round_records"] = records[-self.RECORD_LIMIT :]
        data["balance"] = {"value": balance, "time": _now()}

    def _finish_round(self, round_id, reason, final_balance=None):
        with self._data_lock:
            data = self._refresh_statistics(self._load_data())
            for entry in data["confirmed"]:
                if entry["round_id"] == round_id:
                    entry["stop_reason"] = reason
            record = next((item for item in data["round_records"] if item.get("id") == round_id), None)
            if record is not None:
                record["stop_reason"] = reason
            if isinstance(final_balance, (int, float)) and not isinstance(final_balance, bool):
                final_time = _now()
                data["balance"] = {"value": final_balance, "time": final_time}
                if record is not None:
                    record["balance"] = final_balance
                    record["balance_time"] = final_time
                    record["balance_final"] = True
            try:
                self._store_statistics(data)
            except Exception:
                logger.warning("青蛙 轮次摘要待更新，基础流水未丢弃")
            return deepcopy(record)

    def _is_big_prize(self, result, settings):
        keywords = [
            word.strip().casefold()
            for word in settings["big_prize_keywords"].replace("，", ",").split(",")
            if word.strip()
        ]
        return any(
            prize["type"] in ("vip", "badge") or any(word in name.casefold() for word in keywords)
            for name, prize in result["prizes"].items()
        )

    @staticmethod
    def _unknown_identity(entry):
        if not isinstance(entry, dict):
            return entry
        return {key: value for key, value in entry.items() if key not in ("handled", "handled_at")}

    @classmethod
    def _unhandled_unknown_history(cls, data):
        history = data.get("unknown_history", []) if isinstance(data, dict) else []
        if not isinstance(history, list):
            return []
        return [item for item in history if not (isinstance(item, dict) and item.get("handled"))]

    def _mark_unknown_history_handled(self, entries):
        """历史待核对已在通知中提示一次，自动标记已处理，后续不再重复提示。"""
        if not entries:
            return
        try:
            with self._data_lock:
                data = self._load_data()
                targets = [self._unknown_identity(item) for item in entries]
                stamp = _now()
                changed = False
                updated = []
                for item in data.get("unknown_history", []):
                    if (not (isinstance(item, dict) and item.get("handled"))
                            and self._unknown_identity(item) in targets):
                        updated.append({**item, "handled": True, "handled_at": stamp})
                        changed = True
                    else:
                        updated.append(item)
                if not changed:
                    return
                data["unknown_history"] = updated
                self._store_statistics(data)
        except Exception as error:
            logger.warning("青蛙 历史待核对标记已处理失败：%s", type(error).__name__)

    def _notify(self, settings, title, body):
        unhandled_history = []
        if settings["notify"] and not self._skip_optional_network():
            try:
                lines = [_notice_time(), *str(body or "").strip().splitlines()]
                try:
                    with self._data_lock:
                        data = self._load_data()
                    unhandled_history = self._unhandled_unknown_history(data)
                    if data.get("pending"):
                        lines.append("⚠️ 有1笔待核对")
                        lines.append("以下仅计已确认")
                    if unhandled_history:
                        lines.append(f"⚠️ 历史待核对{len(unhandled_history)}笔")
                    if data.get("confirmed") or data.get("statistics_dirty"):
                        lines.append("ℹ️ 统计待补算")
                except (ValueError, OSError, TypeError):
                    lines.append("⚠️ 账本状态读取失败")
                    lines.append("请到工作台核对")
                self.post_message(title=title, text="\n".join(lines))
                if unhandled_history:
                    self._mark_unknown_history_handled(unhandled_history)
            except Exception:
                logger.warning("青蛙 通知发送失败")

    def _lottery_run(self, token, settings):
        round_id = uuid.uuid4().hex
        count = 0
        next_report = settings["notify_interval"]
        reason = "已停止"
        budget = unit_cost_known = None
        refusal_attempts = 0
        client = None
        try:
            client = self._client()
            logger.info(
                "青蛙 开始抽奖：批量=%s，每轮上限=%s，保留=%.2f 蝌蚪，间隔=%.1f 秒",
                settings["batch_size"],
                "不限" if settings["gambler_mode"] or not settings["max_count"] else settings["max_count"],
                settings["reserve_beans"],
                settings["interval"],
            )
            while not self._cancelled(token):
                maximum = 0 if settings["gambler_mode"] else settings["max_count"]
                if maximum and count >= maximum:
                    reason = "达到最大抽奖次数"
                    break
                size = settings["batch_size"]
                if maximum and maximum - count < size:
                    # Never round a configured maximum up to the next batch.
                    logger.info(
                        "青蛙 批量调整：剩余上限 %s 抽不足一个 %s 连抽，本次按单抽执行",
                        maximum - count,
                        settings["batch_size"],
                    )
                    size = 1
                client, balance, unit_cost = self._balance_for_run(client, token, settings, budget, unit_cost_known)
                if balance is None:
                    break
                budget, unit_cost_known = balance, unit_cost
                cost = unit_cost * size
                if balance - cost < settings["reserve_beans"]:
                    reason = "达到保留蝌蚪或余额不足"
                    break
                if not self._begin_submission(token, size, cost, round_id):
                    break
                budget = estimate = balance - cost
                raw = None
                try:
                    logger.info(
                        "青蛙 提交抽奖：本轮累计 %s 抽，本批 %s 抽，余额=%.2f，预计消耗=%.2f 蝌蚪",
                        count,
                        size,
                        balance,
                        cost,
                    )
                    response = self._do_draw(client, size)
                    if response is None or response.status_code != 200:
                        raise AccountingError("提交响应不完整")
                    payload = response.json()
                    if not isinstance(payload, dict) or type(payload.get("ret")) is not int:
                        raise AccountingError("提交响应格式无效")
                    if payload["ret"] != 0:
                        with self._data_lock:
                            data = self._load_data()
                            data.pop("pending", None)
                            self._store(data)
                        budget = balance
                        if self._rate_limited(payload):
                            refusal_attempts += 1
                            delay = self._refusal_delay(response, refusal_attempts, settings["interval"])
                            logger.warning("青蛙 明确限流，等待 %s 秒后继续本轮", delay)
                            if refusal_attempts >= 3:
                                refusal_attempts = 0
                            if self._stop.wait(delay) or self._cancelled(token):
                                break
                            continue
                        reason = "站点拒绝：" + plain_text(str(payload.get("msg") or "请求被拒绝"))[:200]
                        self._error = reason
                        logger.warning("青蛙 站点拒绝：%s", reason)
                        break  # An explicit refusal also never triggers an automatic retry.
                    detail = payload.get("data")
                    if not isinstance(detail, dict):
                        raise AccountingError("抽奖结果缺失")
                    raw = detail.get("prize_text")
                    # Only this POST's explicit prizes are evidence for this submission.
                    # Unrelated recent records cannot establish a paid request's actual outcome.
                    result = parse_prizes(raw, size)
                    budget = estimate = balance - cost + result["earned"]
                    self._commit_result(result, cost, estimate, round_id)
                    refusal_attempts = 0
                    logger.info(
                        "青蛙 抽奖确认：本批 %s 抽，奖品=%s，蝌蚪收益=%.2f，余额估计=%.2f",
                        size,
                        "、".join(f"{name}×{prize['count']}" for name, prize in result["prizes"].items()) or "无",
                        result["earned"],
                        estimate,
                    )
                except Exception:
                    if self._storage_failed:
                        raise
                    count += size  # Unknown consumption still occupies the target and budget.
                    self._unknown(raw)
                    reason = self._error or "抽奖结果待确认"
                    logger.warning("青蛙 抽奖结果待确认，已停止后续提交")
                    break
                count += size
                big = self._is_big_prize(result, settings)
                if big:
                    hits = [
                        f"{name} ×{prize['count']}"
                        for name, prize in result["prizes"].items()
                        if self._is_big_prize({"prizes": {name: prize}}, settings)
                    ]
                    hits_line, clipped = _notice_hits(hits)
                    notification_balance = "获取失败"
                    if settings["notify"]:
                        try:
                            current_balance, _ = self._read_balance(client)
                            notification_balance = _notice_num(current_balance)
                        except Exception as error:
                            logger.warning("青蛙 大奖通知余额读取失败：%s", type(error).__name__)
                    ending = (
                        "🛑 已按设置停止"
                        if settings["grand_stop"] and not settings["gambler_mode"]
                        else "🎲 继续抽奖"
                    )
                    jackpot_lines = [
                        hits_line,
                        _notice_single("🎲", "已抽", f"{count} 次"),
                        _notice_single("💰", "余额", notification_balance, "蝌蚪"),
                        "",
                        ending,
                    ]
                    if clipped:
                        jackpot_lines += ["", "🎁 完整奖品", *[
                            _notice_item(name, amount)
                            for name, amount in _notice_hit_items(hits)
                        ]]
                    self._notify(settings, "🪷 荷塘传喜·命中大奖！", "\n".join(jackpot_lines))
                if big and settings["grand_stop"] and not settings["gambler_mode"]:
                    reason = "命中大奖后停止"
                    break
                if next_report and count >= next_report:
                    prizes = [
                        _notice_item(name, prize["count"])
                        for name, prize in result["prizes"].items()
                    ]
                    self._notify(
                        settings,
                        "🐸 荷叶电台·运行播报",
                        "\n".join([
                            *_notice_field("🎲", "已确认", f"{count} 抽"),
                            *_notice_field("💰", "余额估", f"{_notice_num(estimate)} 蝌蚪"),
                            "🎁 本批奖品",
                            *(prizes or ["• 暂无奖品"]),
                        ]),
                    )
                    next_report = (count // settings["notify_interval"] + 1) * settings["notify_interval"]
                if maximum and count >= maximum:
                    reason = "达到最大抽奖次数"
                    break
                duration = number(detail.get("duration"), 0) / 1000
                # Invalid or excessive animation durations fall back to the configured interval.
                delay = max(settings["interval"], duration if 0 < duration <= 120 else 0)
                if self._stop.wait(delay):
                    break
        except Exception as error:
            reason = "读取站点或账本失败，抽奖已停止"
            self._error = reason
            # Log only the exception type; messages from HTTP layers may contain request context.
            logger.error("青蛙 抽奖停止：读取站点或账本失败（%s）", type(error).__name__)
        finally:
            try:
                final_balance = None
                has_record = False
                with self._data_lock:
                    try:
                        has_record = any(
                            item.get("id") == round_id
                            for item in self._load_data().get("round_records", [])
                            if isinstance(item, dict)
                        )
                    except Exception:
                        has_record = False
                if has_record and client is not None and not self._storage_failed and not self._skip_optional_network():
                    try:
                        final_balance, _ = self._read_balance(client)
                    except Exception as error:
                        logger.warning("青蛙 结算余额读取失败：%s", type(error).__name__)
                record = self._finish_round(round_id, reason, final_balance)
                self._cleanup_mail(client, settings)
                if record:
                    logger.info(
                        "青蛙 本轮结束：%s；已确认 %s 抽，支出 %.2f 蝌蚪，收益 %.2f 蝌蚪",
                        reason,
                        record["count"],
                        record["cost"],
                        record["earned"],
                    )
                    self._notify(
                        settings,
                        "🐸 荷塘收报·本轮结束",
                        self._build_summary(record, reason),
                    )
                else:
                    if self._error:
                        logger.info("青蛙 本轮未产生记录：%s", self._error)
                    self._notify(
                        settings,
                        "🐸 荷塘暂歇·任务停止" if self._error else "🐸 荷塘暂歇·本轮结束",
                        "\n".join([
                            f"⏹️ {_notice_reason(self._error or reason)}",
                            "ℹ️ 暂无可汇总记录",
                        ]),
                    )
            finally:
                self._close_client(client)

    @staticmethod
    def _build_summary(record, reason):
        pnl, cost = record["pnl"], record["cost"]
        lines = [
            *_notice_field("🎲", "已确认", f"{record['count']} 抽"),
            *_notice_field("💸", "消耗", f"{_notice_num(cost)} 蝌蚪"),
            *_notice_field("💰", "收益", f"{_notice_num(record['earned'])} 蝌蚪"),
            *_notice_field(
                "🟢" if pnl >= 0 else "🔴",
                "盈亏",
                f"{'+' if pnl >= 0 else ''}{_notice_num(pnl)} 蝌蚪",
            ),
        ]
        balance = record.get("balance")
        balance_text = f"{_notice_num(balance)} 蝌蚪" if balance is not None else "暂不可用"
        lines += _notice_field(
            "💰", "余额" if record.get("balance_final") else "余额估", balance_text
        )
        lines.append(f"⏹️ {_notice_reason(reason)}")
        lines.append("🎁 收获清单")
        prizes = [
            _notice_item(name, prize["count"])
            for name, prize in record["prizes"].items()
        ]
        lines += prizes or ["• 暂无奖品"]
        return "\n".join(lines)

    def _api_workbench_refresh(self, request: RefreshRequest | None = None):
        request = request or RefreshRequest()
        if self._service_stopping:
            return {"success": False, "message": "插件服务已停止"}
        if not self._refresh_lock.acquire(blocking=False):
            return {"success": False, "message": "正在刷新"}
        client = None
        try:
            client = self._client()
            self._fetch_balance(client)
            response = client.get_res(
                self.HOST + "/plugin/lucky-draw/winning-records",
                params={
                    "__format": "data-table",
                    "draw": 1,
                    "start": (request.page - 1) * request.limit,
                    "length": request.limit,
                },
                allow_redirects=False,
            )
            if response is None or response.status_code != 200:
                status = f"HTTP {response.status_code}" if response is not None else "无响应"
                raise AccountingError(f"站点历史读取失败（{status}）；已保留原记录与本地账本")
            payload = response.json()
            if not isinstance(payload, dict) or type(payload.get("code")) is not int or payload["code"] != 0:
                raise AccountingError("站点历史返回无效")
            rows = payload.get("data")
            if not isinstance(rows, list) or payload.get("draw") != 1:
                raise AccountingError("站点历史结构无效")
            total = number(payload.get("recordsTotal"), -1)
            filtered = number(payload.get("recordsFiltered"), -1)
            if (
                total < 0
                or filtered < 0
                or total != int(total)
                or filtered != int(filtered)
                or filtered > total
                or len(rows) > min(request.limit, filtered)
            ):
                raise AccountingError("站点历史总数无效")
            records = []
            for item in rows:
                if not isinstance(item, dict) or not all(key in item for key in ("created_at", "cost_bonus", "result")):
                    raise AccountingError("站点历史记录不完整")
                history_cost = number(item["cost_bonus"], -1)
                if history_cost < 0:
                    raise AccountingError("站点历史费用无效")
                records.append(
                    {
                        "created_at": plain_text(str(item["created_at"])),
                        "cost_bonus": history_cost,
                        "result": plain_text(str(item["result"])),
                    }
                )
            with self._data_lock:
                data = self._load_data()
                data["site_records"] = {
                    "records": records,
                    "total": int(total),
                    "page": request.page,
                    "limit": request.limit,
                    "refreshed_at": _now(),
                    "error": None,
                }
                self._store(data)
            return {"success": True, "message": "已刷新余额与站点中奖记录；插件账本保持独立"}
        except Exception as error:
            # 只暴露经过脱敏的失败原因，便于区分「未配置站点」与「登录失效」。
            reason = plain_text(str(error)).strip() or "站点请求失败"
            message = "刷新失败：" + reason
            with self._data_lock:
                try:
                    data = self._load_data()
                    data["site_records"]["error"] = message
                    self._store(data)
                except Exception:
                    self._error = "站点刷新或账本读取失败"
            return {"success": False, "message": message}
        finally:
            self._close_client(client)
            self._refresh_lock.release()

    def _next_run(self):
        if not self.get_state():
            return None
        try:
            value = CronTrigger.from_crontab(self._config["cron"]).get_next_fire_time(
                None, datetime.now(timezone.utc).astimezone()
            )
            return value.isoformat() if value else None
        except ValueError:
            return None

    def _api_workbench(self):
        with self._lock:
            active = self._active_token is not None
            state = (
                ("stopping" if self._stop.is_set() else "running" if self._running else "queued") if active else "idle"
            )
            running = self._running
            pending = bool(active and not running or self._queued_generation is not None)
            with self._data_lock:
                try:
                    data = self._refresh_statistics(self._load_data())
                except Exception:
                    data = {"round_records": [], "totals": _summary([]), "balance": {"value": None, "time": None}}
                    self._error = "插件账本读取失败，禁止提交"
        records = data["round_records"][-self.RECORD_LIMIT :]
        today = _now()[:10]
        daily: dict[str, dict] = {}
        prizes: dict[str, dict] = {}
        for record in records:
            date = str(record.get("time", ""))[:10]
            day = daily.setdefault(date, {"date": date, "count": 0, "cost": 0, "earned": 0, "pnl": 0})
            for key in ("count", "cost", "earned"):
                day[key] += number(record.get(key))
            day["pnl"] = day["earned"] - day["cost"]
            _merge_prizes(prizes, record.get("prizes", {}))
        totals = data["totals"]
        total = {key: number(totals.get(key)) for key in ("rounds", "count", "cost", "earned", "wins")}
        total["pnl"] = total["earned"] - total["cost"]
        guard = data.get("pending")
        return {
            "state": state,
            "running": running,
            "pending": pending,
            "error": "抽奖结果待确认，已禁止再次提交" if guard else self._error,
            "balance": data.get("balance", {"value": None, "time": None}),
            "today": _summary([record for record in records if str(record.get("time", ""))[:10] == today]),
            "retained": _summary(records),
            "total": total,
            "daily": [daily[date] for date in sorted(daily)],
            "prizes": [
                {"name": name, **prize}
                for name, prize in sorted(prizes.items(), key=lambda item: (-item[1]["count"], item[0]))
            ],
            "records": [{key: value for key, value in record.items() if key != "id"} for record in reversed(records)],
            "scope": {
                "limit": self.RECORD_LIMIT,
                "rounds": len(records),
                "from": records[0].get("time") if records else None,
                "to": records[-1].get("time") if records else None,
            },
            "next_run": self._next_run(),
            "cost_per_draw": data.get("cost_per_draw"),
            "rules": dict(RULES),
            "site_records": data.get(
                "site_records", {"records": [], "total": 0, "page": 1, "limit": 50, "refreshed_at": None, "error": None}
            ),
            "outcome_unknown": deepcopy(guard) if guard else None,
            "unknown_history": deepcopy(self._unhandled_unknown_history(data))[-20:],
            "statistics_dirty": bool(data.get("statistics_dirty")),
            "statistics_pending": len(data.get("confirmed", [])),
            "mail_cleanup": {**self._mail_status, "blocked_unknown": self._mail_protected(data)},
        }

    def _api_workbench_start(self):
        success, message = self._start_worker()
        return {"success": success, "message": message}

    def _api_workbench_stop(self):
        self._stop.set()
        with self._lock:
            if self._stop_cause != "config":
                self._stop_cause = "manual"
            self._generation += 1
            self._queued_generation = None
            return {"success": True, "message": "已请求停止；已确认抽奖会保留入账"}

    def _api_workbench_resolve(self, request: ResolveRequest):
        """人工确认未知付费结果；已扣费仅补记消耗，不推测奖品。"""
        with self._lock:
            if self._service_stopping:
                return {"success": False, "message": "插件服务已停止"}
            if self._active_token is not None:
                return {"success": False, "message": "抽奖运行中，暂不能核对"}
        with self._data_lock:
            try:
                data = self._load_data()
            except Exception:
                return {"success": False, "message": "账本读取失败，暂不能核对"}
            pending = data.get("pending")
            if not isinstance(pending, dict):
                history = data.get("unknown_history") or []
                if history:
                    # 用户已在站点核对完毕：清空历史待核对提示，不动已确认账本。
                    data["unknown_history"] = []
                    try:
                        self._store(data)
                    except Exception:
                        return {"success": False, "message": "账本写入失败，待核对记录已保留"}
                    return {"success": True, "message": f"已清除 {len(history)} 笔历史待核对记录"}
                return {"success": False, "message": "当前没有待核对记录"}
            count = max(0, int(number(pending.get("count"))))
            cost = max(0, number(pending.get("cost")))

        # The records endpoint currently fails and its latest rows cannot be tied to this request.
        # Manual confirmation establishes consumption only, never a guessed prize or conversion.

        with self._data_lock:
            try:
                data = self._load_data()
            except Exception:
                return {"success": False, "message": "账本读取失败，待核对记录已保留"}
            current = data.get("pending")
            if not isinstance(current, dict) or current.get("id") != pending.get("id"):
                return {"success": False, "message": "待核对记录已变化，请刷新后重试"}
            data.pop("pending")
            if request.consumed:
                self._apply_cost_only_locked(data, current, count, cost)
            else:
                records = data["round_records"]
                record = next((item for item in records if item.get("id") == current.get("round_id")), None)
                if record is not None and not record.get("count") and not record.get("cost"):
                    records.remove(record)
                    data["totals"]["rounds"] = max(0, number(data["totals"].get("rounds")) - 1)
                data["round_records"] = records[-self.RECORD_LIMIT :]
                data["balance"] = {"value": None, "time": _now()}
            try:
                self._store(data)
            except Exception:
                return {"success": False, "message": "账本写入失败，待核对记录已保留"}
            self._refresh_statistics(data)
        if not request.consumed:
            return {"success": True, "message": "已按「站点未扣费」解除待核对"}
        return {"success": True, "message": "已按「站点已扣费」补记消耗（未取得关联奖品证据，未计入收益）"}

    def _apply_cost_only_locked(self, data, pending, count, cost):
        """Journal consumption independently from prize aggregation."""
        result = {"count": count, "earned": 0, "wins": 0, "prizes": {}}
        self._journal_result_locked(data, pending, result, cost, None, "人工核对：已扣除消耗，奖品未计入")

    def get_api(self):
        return [
            {"path": path, "endpoint": endpoint, "methods": [method], "auth": "bear", "summary": summary}
            for path, endpoint, method, summary in (
                ("/workbench", self._api_workbench, "GET", "青蛙 本地工作台"),
                ("/workbench/start", self._api_workbench_start, "POST", "启动抽奖"),
                ("/workbench/stop", self._api_workbench_stop, "POST", "停止抽奖"),
                ("/workbench/refresh", self._api_workbench_refresh, "POST", "只读刷新站点余额与记录"),
                ("/workbench/resolve", self._api_workbench_resolve, "POST", "人工核对未知付费结果"),
            )
        ]

    @staticmethod
    def get_render_mode():
        return "vue", "dist/assets"

    def get_sidebar_nav(self):
        return [
            {
                "nav_key": "main",
                "title": "青蛙 工作台",
                "icon": "mdi-ferris-wheel",
                "section": "organize",
                "permission": "manage",
                "order": 23,
            }
        ]

    def get_form(self):
        return build_form()

    def get_page(self):
        snapshot = self._api_workbench()
        return [
            {
                "component": "VCard",
                "content": [
                    {"component": "VCardTitle", "text": "青蛙 幸运大转盘工作台"},
                    {
                        "component": "VCardText",
                        "text": f"已确认 {snapshot['total']['count']:g} 抽，累计盈亏 {snapshot['total']['pnl']:+,.2f} 蝌蚪",
                    },
                    {
                        "component": "VAlert",
                        "props": {"type": "info"},
                        "text": snapshot["error"] or "详情请使用 Vue 工作台",
                    },
                ],
            }
        ]

    def stop_service(self):
        self._service_stopping = True
        self._stop.set()
        deadline = time.monotonic() + self.STOP_TIMEOUT
        if not self._lock.acquire(timeout=self.STOP_TIMEOUT):
            return False
        try:
            self._generation += 1
            self._queued_generation = None
            workers = list(self._workers)
        finally:
            self._lock.release()
        for worker in workers:
            if worker is threading.current_thread():
                return False
            worker.join(max(0, deadline - time.monotonic()))
        return False if any(worker.is_alive() for worker in workers) else None
