"""pandapt.net 幸运转盘 V3：持久化提交防重、独立账本与 HHLottery 工作台契约。"""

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
    parse_record_prizes,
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


class PandaPTWheel(_PluginBase):
    plugin_name = "PANDA幸运大转盘·焕新版"
    plugin_desc = "PANDA 幸运大转盘工作台：单抽与 10/20/50/100 连抽、定时、通知、独立盈亏账本与只读站点记录"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/pandaptwheel.png"
    plugin_version = "3.0.5"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "pandaptwheel_"
    plugin_order = 0
    auth_level = 2
    HOST = "https://pandapt.net"
    DATA_KEY = "pandaptwheel_data"
    STOP_TIMEOUT = 5
    RECORD_LIMIT = 200
    # 余额/记录失败重试上限，对齐 HHLottery 的连续异常阈值。
    MAX_CONSECUTIVE_ERRORS = 5
    # 结果不明时核对站点的次数（每次间隔 2 秒），用于区分「已扣费」与「未扣费」。
    RECONCILE_ATTEMPTS = 3
    # 普通只读请求超时。
    REQUEST_TIMEOUT = 30
    # 付费请求超时：连抽在站点侧耗时较长，20 秒默认值会误判为待确认。
    DRAW_TIMEOUT = 90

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
        if not isinstance(data["totals"], dict):
            raise ValueError("插件累计账本格式无效")
        data.setdefault("balance", {"value": None, "time": None})
        data.setdefault(
            "site_records", {"records": [], "total": 0, "page": 1, "limit": 50, "refreshed_at": None, "error": None}
        )
        data.setdefault("unknown_history", [])
        if not isinstance(data["unknown_history"], list):
            data["unknown_history"] = []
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
                "id": "pandaptwheel",
                "name": "PANDA幸运大转盘",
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
            size = int(number(self._config.get("batch_size"), 1))
            maximum = 0 if self._config.get("gambler_mode") else int(number(self._config.get("max_count")))
            if maximum and size > maximum:
                # 一次连抽计 size 次，上限小于批量时无法完成任何一批；明确拒绝而不是静默降级成单抽。
                return False, f"单次批量 {size} 抽超过每轮上限 {maximum} 抽，请把每轮上限调到至少 {size}"
            try:
                with self._data_lock:
                    pending = self._load_data().get("pending")
            except Exception:
                return False, "无法读取账本，禁止提交"
            if pending:
                # 上一轮结果不明的历史提交只归档、不重发；不能因此拒绝新的一轮。
                try:
                    archived = self._archive_pending("上次运行结果不明，已归档；未重发旧请求")
                except Exception:
                    return False, "无法归档上次待核对记录，禁止提交"
                if archived is not None:
                    logger.warning(
                        "PANDA 上次运行有 %s 抽结果不明，已归档并继续新一轮（未补记奖品、未重发）",
                        archived.get("count"),
                    )
            if self._storage_failed:
                return False, "账本写入异常，禁止重复抽奖"
            self._generation += 1
            token = self._generation
            self._active_token = token
            self._queued_generation = None
            self._stop.clear()
            self._stop_cause = None
            self._running = False
            self._error = None
            settings = deepcopy(self._config)
            logger.info(
                "PANDA 抽奖开始：来源=%s，单次批量=%s，每轮上限=%s，保留魔力=%s，间隔=%s秒",
                source,
                size,
                maximum or "不限",
                settings.get("reserve_beans", 0),
                settings.get("interval", 8),
            )
            thread = None
            try:
                thread = threading.Thread(
                    target=self._worker_entry, args=(token, settings), name="pandaptwheel-lottery", daemon=True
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
            logger.error("PANDA 抽奖任务异常停止")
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
            # 站点高峰期单次请求可能超过 20 秒；超时会被误判成「结果不明」。
            "timeout": self.REQUEST_TIMEOUT,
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
        # 付费提交单独放宽超时：超时无法证明站点未执行，短超时只会制造大量「结果不明」。
        return client.post_res(self.HOST + path, data=payload, allow_redirects=False, timeout=self.DRAW_TIMEOUT)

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

    def _read_record_rows(self, client, length):
        """读取站点中奖明细原始行；成功标记是 code===0。"""
        response = client.get_res(
            self.HOST + "/plugin/lucky-draw/winning-records",
            params={"__format": "data-table", "draw": 1, "start": 0, "length": length},
            allow_redirects=False,
        )
        if response is None or response.status_code != 200:
            raise AccountingError("站点中奖明细读取失败")
        payload = response.json()
        if not isinstance(payload, dict) or type(payload.get("code")) is not int or payload["code"] != 0:
            raise AccountingError("站点中奖明细返回无效")
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise AccountingError("站点中奖明细结构无效")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("result"), str):
                raise AccountingError("站点中奖明细不完整")
        return rows

    @staticmethod
    def _row_id(row):
        return int(number(row.get("id"), 0))

    def _latest_record_id(self, client):
        """本次连抽前记录最新 id，用于精确挑出属于本批次的明细。"""
        rows = self._read_record_rows(client, 1)
        return self._row_id(rows[0]) if rows else 0

    def _fetch_batch_prizes(self, client, size, after_id):
        """按 id 取本批新增明细；站点写入有延迟，需有限重试。"""
        for attempt in range(3):
            rows = self._read_record_rows(client, size + 2)
            fresh = [row for row in rows if self._row_id(row) > after_id]
            if len(fresh) >= size:
                fresh = sorted(fresh, key=self._row_id)[-size:]
                result = parse_record_prizes([row["result"] for row in fresh])
                return result, self._row_id(fresh[-1])
            if attempt < 2:
                time.sleep(0.8)
        raise AccountingError("站点明细未及时更新")

    def _fetch_recent_prizes(self, client, size):
        """人工核对时按最近 size 条明细补记。"""
        rows = self._read_record_rows(client, size)
        if len(rows) < size:
            raise AccountingError("站点中奖明细条数不足")
        return parse_record_prizes([row["result"] for row in rows[:size]])

    def _account_batch(self, client, size, raw, baseline):
        """按本批新增明细记账；连抽聚合文本会把不同金额合并，仅在明细不可用时兜底。"""
        if size > 1 and baseline is not None:
            try:
                result, latest = self._fetch_batch_prizes(client, size, baseline)
                return result, latest
            except Exception as error:
                logger.warning("PANDA 连抽明细未就绪，改按聚合文本记账（魔力金额可能被合并）：%s", error)
        return parse_prizes(raw, size), baseline

    def _reconcile(self, client, size, balance_before, baseline, cost, executed=False):
        """
        提交结果不明时只读核对站点，决定继续还是归档。

        返回 (status, result, latest_id)：
        - consumed：站点已扣费且有完整明细，可正常入账
        - consumed_cost_only：已扣费但明细未就绪，只记消耗
        - not_consumed：确认未扣费且无新记录，可安全重试本批
        - executed_unknown：响应已确认执行但拿不到明细，绝不重发
        - unknown：无法判断
        """
        latest = baseline
        rows_seen = False
        for attempt in range(self.RECONCILE_ATTEMPTS):
            records_confirmed = False
            try:
                rows = self._read_record_rows(client, size + 2)
                records_confirmed = baseline is not None
                ids = [self._row_id(row) for row in rows]
                latest = max(ids) if ids else baseline
                if baseline is not None:
                    fresh = [row for row in rows if self._row_id(row) > baseline]
                    if len(fresh) >= size:
                        fresh = sorted(fresh, key=self._row_id)[-size:]
                        try:
                            return "consumed", parse_record_prizes([row["result"] for row in fresh]), latest
                        except AccountingError:
                            return "consumed_cost_only", None, latest
                    if fresh:
                        rows_seen = True
                elif rows:
                    rows_seen = True
            except Exception:
                pass
            try:
                current_balance, _ = self._fetch_balance(client)
            except Exception:
                current_balance = None
            if current_balance is not None:
                if current_balance <= balance_before - cost:
                    return "consumed_cost_only", None, latest
                if records_confirmed and not rows_seen and not executed and current_balance == balance_before:
                    return "not_consumed", None, latest
            if attempt < self.RECONCILE_ATTEMPTS - 1 and self._stop.wait(2):
                break
        return ("executed_unknown" if executed else "unknown"), None, latest

    def _clear_pending(self):
        with self._data_lock:
            data = self._load_data()
            if data.pop("pending", None) is not None:
                self._store(data)

    def _archive_pending(self, reason="结果不明，已归档"):
        """把无法确认的提交归档到历史，避免下一次任务被永久锁死。"""
        with self._data_lock:
            data = self._load_data()
            pending = data.pop("pending", None)
            if not isinstance(pending, dict):
                return None
            history = data["unknown_history"]
            history.append(
                {
                    "time": pending.get("time") or _now(),
                    "count": int(number(pending.get("count"))),
                    "cost": number(pending.get("cost")),
                    "reason": reason,
                }
            )
            data["unknown_history"] = history[-200:]
            self._store(data)
            return pending

    def _commit_cost_only(self, size, cost, balance, round_id, stop_reason):
        """明细缺失时只补记消耗，不虚构奖品。"""
        with self._data_lock:
            data = self._load_data()
            pending = data.get("pending")
            if not pending or pending["round_id"] != round_id:
                raise AccountingError("抽奖提交账本不匹配")
            result = {"count": size, "earned": 0, "wins": 0, "prizes": {}}
            self._journal_result_locked(data, pending, result, cost, balance, stop_reason)
            data.pop("pending")
            self._store(data)
            self._refresh_statistics(data)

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
                logger.warning("PANDA 轮次摘要待更新，基础流水未丢弃")
            return deepcopy(record)

    @staticmethod
    def _big_prize_hits(result, settings):
        """返回真正触发大奖条件的奖品，避免把「谢谢参与」等普通奖品算进大奖。"""
        keywords = [
            word.strip().casefold()
            for word in settings["big_prize_keywords"].replace("，", ",").split(",")
            if word.strip()
        ]
        return [
            f"{name} ×{prize['count']}"
            for name, prize in result["prizes"].items()
            if prize["type"] in ("vip", "invite") or any(word in name.casefold() for word in keywords)
        ]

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
            logger.warning("PANDA 历史待核对标记已处理失败：%s", type(error).__name__)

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
                logger.warning("PANDA 通知发送失败")

    def _lottery_run(self, token, settings):
        round_id = uuid.uuid4().hex
        count = 0
        next_report = settings["notify_interval"]
        reason = "已停止"
        last_record_id = None
        consecutive_errors = 0
        budget = unit_cost_known = None
        budget_uncertain = False
        refusal_attempts = 0
        client = None
        try:
            client = self._client()
            while not self._cancelled(token):
                maximum = 0 if settings["gambler_mode"] else settings["max_count"]
                if maximum and count >= maximum:
                    reason = "达到最大抽奖次数"
                    break
                size = settings["batch_size"]
                if maximum and maximum - count < size:
                    # 不用单抽凑数：明确停止并说明剩余次数，避免实际抽数与配置不一致。
                    reason = f"达到每轮上限：剩余 {maximum - count} 抽不足一批 {size} 抽，未继续提交"
                    logger.info("PANDA %s", reason)
                    break
                client, balance, unit_cost = self._balance_for_run(client, token, settings, budget, unit_cost_known)
                if balance is None:
                    break
                if budget_uncertain:
                    balance = min(balance, budget)
                budget, unit_cost_known = balance, unit_cost
                cost = unit_cost * size
                if balance - cost < settings["reserve_beans"]:
                    reason = "达到保留魔力或余额不足"
                    logger.info(
                        "PANDA 停止：余额 %s 不足支付本批 %s 抽（消耗 %s），保留魔力 %s",
                        balance,
                        size,
                        cost,
                        settings["reserve_beans"],
                    )
                    break
                try:
                    last_record_id = self._latest_record_id(client)
                except Exception:
                    last_record_id = None
                    logger.warning("PANDA 提交前读取明细基线失败，将尝试按返回文本记账")
                logger.info("PANDA 提交抽奖：批量=%s，余额=%s，预计消耗=%s", size, balance, cost)
                if not self._begin_submission(token, size, cost, round_id):
                    break
                budget = estimate = balance - cost
                raw = None
                accounted = True
                executed = False
                try:
                    response = self._do_draw(client, size)
                    if response is None:
                        raise AccountingError("提交响应缺失")
                    if response.status_code != 200:
                        raise AccountingError(f"提交响应异常（HTTP {response.status_code}）")
                    payload = response.json()
                    if not isinstance(payload, dict) or type(payload.get("ret")) is not int:
                        raise AccountingError("提交响应格式无效")
                    if payload["ret"] != 0:
                        self._clear_pending()
                        budget = balance  # An explicit refusal did not consume this batch.
                        if self._rate_limited(payload):
                            refusal_attempts += 1
                            delay = self._refusal_delay(response, refusal_attempts, settings["interval"])
                            logger.warning("PANDA 明确限流，等待 %s 秒后继续本轮", delay)
                            if refusal_attempts >= 3:
                                refusal_attempts = 0
                            if self._stop.wait(delay) or self._cancelled(token):
                                break
                            continue
                        reason = "站点拒绝：" + plain_text(str(payload.get("msg") or "请求被拒绝"))[:200]
                        self._error = reason
                        logger.info("PANDA %s", reason)
                        break
                    # 站点已确认执行：后续即使解析失败也绝不能当成「未扣费」重试。
                    executed = True
                    detail = payload.get("data")
                    if not isinstance(detail, dict):
                        raise AccountingError("抽奖结果缺失")
                    raw = detail.get("prize_text")
                    result, latest_id = self._account_batch(client, size, raw, last_record_id)
                    if latest_id is not None:
                        last_record_id = latest_id
                    budget = estimate = balance - cost + result["earned"]
                    self._commit_result(result, cost, estimate, round_id)
                    consecutive_errors = refusal_attempts = 0
                    logger.info(
                        "PANDA 抽奖确认：批量=%s，收益=%s，奖品=%s",
                        size,
                        result["earned"],
                        "、".join(f"{name}×{prize['count']}" for name, prize in result["prizes"].items()) or "无",
                    )
                except Exception as error:
                    if self._storage_failed:
                        raise  # Never reconcile through a failed core confirmation write.
                    # 结果不明不直接锁死：先只读核对站点，未扣费可重试，已扣费按明细补记继续。
                    accounted = False
                    status, result, latest_id = self._reconcile(
                        client, size, balance, last_record_id, cost, executed=executed
                    )
                    if self._storage_failed:
                        raise AccountingError("基础账本写入失败，禁止继续提交")
                    if status == "consumed" and result is not None:
                        budget = estimate = balance - cost + result["earned"]
                        self._commit_result(result, cost, estimate, round_id)
                        if latest_id is not None:
                            last_record_id = latest_id
                        consecutive_errors = 0
                        logger.info("PANDA 超时核对：站点已扣费，按明细补记本批（收益=%s），本轮继续", result["earned"])
                    elif status == "consumed_cost_only":
                        result = {"count": size, "earned": 0, "wins": 0, "prizes": {}}
                        budget = estimate = balance - cost
                        budget_uncertain = True
                        self._commit_cost_only(size, cost, estimate, round_id, "超时核对：已扣费，奖品明细未就绪")
                        # 明细可能稍后才写入，下一批重新取基线避免重复计入。
                        last_record_id = None
                        consecutive_errors = 0
                        logger.warning("PANDA 超时核对：站点已扣费但明细未就绪，仅记消耗，本轮继续")
                    elif status == "not_consumed":
                        budget = balance
                        self._clear_pending()
                        consecutive_errors += 1
                        if consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                            reason = f"连续 {consecutive_errors} 次提交失败且站点未扣费，本轮结束"
                            self._error = reason
                            logger.warning("PANDA %s：%s", reason, error)
                            break
                        logger.warning(
                            "PANDA 提交失败且站点未扣费（第 %s/%s 次），等待后重试本批：%s",
                            consecutive_errors,
                            self.MAX_CONSECUTIVE_ERRORS,
                            error,
                        )
                        if self._stop.wait(max(5, settings["interval"])):
                            break
                        continue
                    elif status == "executed_unknown":
                        # 站点已确认执行但拿不到明细：按已消耗推进本轮，绝不重发本批。
                        self._archive_pending("站点已执行但明细未就绪，已归档")
                        budget_uncertain = True
                        count += size
                        consecutive_errors += 1
                        logger.warning(
                            "PANDA 站点已执行但明细未就绪，已归档并继续（第 %s/%s 次）：%s",
                            consecutive_errors,
                            self.MAX_CONSECUTIVE_ERRORS,
                            error,
                        )
                        if consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                            reason = f"连续 {consecutive_errors} 批结果无法核对，本轮结束"
                            self._error = reason
                            break
                        if self._stop.wait(max(5, settings["interval"])):
                            break
                        continue
                    else:
                        # 完全无法判定：归档后继续新一轮，不重发、不虚构奖品，也不锁死后续抽奖。
                        self._archive_pending("运行中结果不明，已归档")
                        budget_uncertain = True
                        count += size
                        reason = "本批结果无法核对，已归档并继续"
                        consecutive_errors += 1
                        logger.warning(
                            "PANDA 无法核对站点结果，已归档本批并继续（第 %s/%s 次）：%s",
                            consecutive_errors,
                            self.MAX_CONSECUTIVE_ERRORS,
                            error,
                        )
                        if consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                            reason = f"连续 {consecutive_errors} 批结果无法核对，本轮结束"
                            self._error = reason
                            break
                        if self._stop.wait(max(5, settings["interval"])):
                            break
                        continue
                count += size
                hits = self._big_prize_hits(result, settings)
                if hits:
                    hits_line, clipped = _notice_hits(hits)
                    notification_balance = "获取失败"
                    if settings["notify"]:
                        try:
                            current_balance, _ = self._read_balance(client)
                            notification_balance = _notice_num(current_balance)
                        except Exception as error:
                            logger.warning("PANDA 大奖通知余额读取失败：%s", type(error).__name__)
                    ending = "🛑 已按设置停止" if settings["grand_stop"] else "🎲 继续抽奖"
                    jackpot_lines = [
                        hits_line,
                        _notice_single("🎲", "已抽", f"{count} 次"),
                        _notice_single("💰", "余额", notification_balance, "魔力"),
                        "",
                        ending,
                    ]
                    if clipped:
                        jackpot_lines += ["", "🎁 完整奖品", *[
                            _notice_item(name, amount)
                            for name, amount in _notice_hit_items(hits)
                        ]]
                    self._notify(settings, "🎋 竹林报喜·命中大奖！", "\n".join(jackpot_lines))
                if hits and settings["grand_stop"]:
                    reason = "命中大奖后停止"
                    break
                if next_report and count >= next_report:
                    prizes = [
                        _notice_item(name, prize["count"])
                        for name, prize in result["prizes"].items()
                    ]
                    self._notify(
                        settings,
                        "🐼 熊猫巡场·运行播报",
                        "\n".join([
                            *_notice_field("🎲", "已确认", f"{count} 抽"),
                            *_notice_field("💰", "余额估", f"{_notice_num(estimate)} 魔力"),
                            "🎁 本批奖品",
                            *(prizes or ["• 暂无奖品"]),
                        ]),
                    )
                    next_report = (count // settings["notify_interval"] + 1) * settings["notify_interval"]
                if maximum and count >= maximum:
                    reason = "达到最大抽奖次数"
                    break
                duration = number(detail.get("duration"), 0) / 1000 if accounted and detail else 0
                # Invalid or excessive animation durations fall back to the configured interval.
                delay = max(settings["interval"], duration if 0 < duration <= 120 else 0)
                if self._stop.wait(delay):
                    break
        except Exception:
            reason = "读取站点或账本失败，抽奖已停止"
            self._error = reason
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
                        logger.warning("PANDA 结算余额读取失败：%s", type(error).__name__)
                record = self._finish_round(round_id, reason, final_balance)
                self._cleanup_mail(client, settings)
                if record:
                    logger.info(
                        "PANDA 本轮结束：原因=%s，确认抽数=%s，消耗=%s，收益=%s，盈亏=%s",
                        reason,
                        record["count"],
                        record["cost"],
                        record["earned"],
                        record["pnl"],
                    )
                    self._notify(
                        settings,
                        "🐼 竹篮盘点·本轮结束",
                        self._build_summary(record, reason),
                    )
                else:
                    logger.info("PANDA 本轮结束：原因=%s，未产生可入账结果", reason)
                    self._notify(
                        settings,
                        "🐼 熊猫歇脚·任务停止" if self._error else "🐼 熊猫歇脚·本轮结束",
                        "\n".join([
                            f"⏹️ {_notice_reason(self._error or reason)}",
                            "ℹ️ 暂无可盘点记录",
                        ]),
                    )
            finally:
                self._close_client(client)

    @staticmethod
    def _build_summary(record, reason):
        pnl, cost = record["pnl"], record["cost"]
        lines = [
            *_notice_field("🎲", "已确认", f"{record['count']} 抽"),
            *_notice_field("💸", "投入", f"{_notice_num(cost)} 魔力"),
            *_notice_field("💰", "收回", f"{_notice_num(record['earned'])} 魔力"),
            *_notice_field(
                "🟢" if pnl >= 0 else "🔴",
                "盈亏",
                f"{'+' if pnl >= 0 else ''}{_notice_num(pnl)} 魔力",
            ),
        ]
        balance = record.get("balance")
        balance_text = f"{_notice_num(balance)} 魔力" if balance is not None else "暂不可用"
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
                raise AccountingError("站点历史读取失败")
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
        """人工核对未知付费结果；确认已扣费时优先按站点明细补记奖品。"""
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

        recovered = None
        if request.consumed and count > 0:
            client = None
            try:
                client = self._client()
                recovered = self._fetch_recent_prizes(client, count)
            except Exception:
                recovered = None
            finally:
                self._close_client(client)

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
                balance = (data.get("balance") or {}).get("value")
                if recovered is not None:
                    self._journal_result_locked(
                        data, current, recovered, cost, balance, stop_reason="人工核对：按站点明细补记"
                    )
                else:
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
        if recovered is not None:
            return {"success": True, "message": f"已按站点明细补记 {count} 抽奖品与消耗"}
        return {"success": True, "message": "已按「站点已扣费」补记消耗（奖品明细读取失败，未计入收益）"}

    def _apply_cost_only_locked(self, data, pending, count, cost):
        """Journal consumption independently from prize aggregation."""
        result = {"count": count, "earned": 0, "wins": 0, "prizes": {}}
        self._journal_result_locked(data, pending, result, cost, None, "人工核对：已扣除消耗，奖品未计入")

    def get_api(self):
        return [
            {"path": path, "endpoint": endpoint, "methods": [method], "auth": "bear", "summary": summary}
            for path, endpoint, method, summary in (
                ("/workbench", self._api_workbench, "GET", "PANDA 本地工作台"),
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
                "title": "PANDA 工作台",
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
                    {"component": "VCardTitle", "text": "PANDA 幸运大转盘工作台"},
                    {
                        "component": "VCardText",
                        "text": f"已确认 {snapshot['total']['count']:g} 抽，累计盈亏 {snapshot['total']['pnl']:+,.2f} 魔力",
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
