"""
HHCLUB幸运大转盘·焕新版 - MoviePilot V3 Vue 联邦工作台

功能：
- 自动抽奖（自适应间隔）
- 大奖即时通知
- 站内信自动清理
- Cron 定时运行
- 抽奖统计与历史记录
"""

import json
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, ClassVar

from app.schemas.types import EventType, MessageType
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase
from apscheduler.triggers.cron import CronTrigger

from .helpers import _load_site_oper, _number, _short_domain
from .recovery import _JournalWriteError, _LotteryRecovery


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
    return datetime.now(timezone.utc).astimezone().strftime("🕒 %m-%d %H:%M")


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


def _notice_group(icon, label, count):
    name = f"{icon} {label}"
    suffix = f" ×{count}"
    if _notice_len(name + suffix) <= NOTICE_WIDTH:
        return name + suffix
    return f"{_notice_fit(name, NOTICE_WIDTH - _notice_len(suffix))}{suffix}"


def _notice_reason(reason):
    """停止原因压缩到 11 字，保留可核对的关键事实。"""
    text = " ".join(str(reason or "已完成").split())
    replacements = (
        ("命中大奖后停止", "大奖后停止"),
        ("命中大奖：", "大奖："),
        ("达到最大抽奖次数", "达到上限"),
        ("达到本轮安全上限", "达到上限"),
        ("用户手动停止", "手动停止"),
        ("配置重载", "配置变更"),
        ("配置已变更", "配置变更"),
        ("插件服务停止", "服务停止"),
        ("保留憨豆或余额不足", "余额不足"),
        ("已完成", "完成"),
    )
    for old, new in replacements:
        if old in text:
            return _notice_fit(new, NOTICE_WIDTH - 3)
    return _notice_fit(text, NOTICE_WIDTH - 3)


class HHLottery(_LotteryRecovery, _PluginBase):
    """
    HHCLUB幸运大转盘·焕新版
    """

    # 插件元信息
    plugin_name = "HHCLUB幸运大转盘·焕新版"
    plugin_desc = "HHCLUB 幸运大转盘焕新版 · 抽奖、通知、统计一站打理 · 大奖即时播报、站内信自动清理、Cron 定时运行 · 盈亏统计、奖品总览与命中明细（含占比饼图） · 或者使用我的油猴脚本：HHCLUB 自动抽奖 · 庆典版 https://greasyfork.org/zh-CN/scripts/591722"
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/hhlotteryv3.png"
    plugin_version = "3.0.4"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "hhlottery_"
    plugin_order = 0
    auth_level = 2

    # ======================== 常量定义 ========================

    # 默认浏览器 User-Agent
    DEFAULT_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )

    # CookieCloud/站点管理的兼容多路径（来自 helpers）
    _site_oper_cls = None

    def _get_site_oper(self):
        if self._site_oper_cls is None:
            self._site_oper_cls = _load_site_oper()
        return self._site_oper_cls

    def _resolve_cookie(self) -> tuple[str, str]:
        """
        返回 (cookie, 来源说明)。cookie 为空时第二项就是错误原因。
        """
        domain = _short_domain(self._host)

        if self._cookie_source == "site":
            oper_cls = self._get_site_oper()
            if not oper_cls:
                return "", "当前 MoviePilot 版本里没找到站点管理模块，请改用手动填写"
            try:
                site = oper_cls().get_by_domain(domain)
            except Exception as err:
                logger.exception("读取站点 Cookie 出错")
                return "", f"读取站点 Cookie 出错：{err}"
            if not site or not getattr(site, "cookie", None):
                return "", f"MoviePilot 站点管理里没有 {domain}，或该站点没有 Cookie"
            return site.cookie, f"站点管理（{getattr(site, 'name', domain)}）"

        # 手动填写
        cookie = self._cookie.strip()
        if not cookie:
            return "", "没有填写 Cookie"
        return cookie, "手动填写"

    # 请求 headers（抽奖用）
    DRAW_HEADERS: ClassVar[dict[str, str]] = {
        "accept": "*/*",
        "origin": "https://hhanclub.net",
        "referer": "https://hhanclub.net/lucky.php",
        "x-requested-with": "XMLHttpRequest",
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
    }

    # 默认抽奖间隔（秒）
    DEFAULT_INTERVAL = 8

    # 最大间隔（秒）
    MAX_INTERVAL = 30

    # 间隔递增系数
    INTERVAL_MULTIPLIER = 1.5

    # 连续异常停止阈值
    MAX_CONSECUTIVE_ERRORS = 5

    # 连续限流停止阈值
    MAX_CONSECUTIVE_THROTTLE = 12

    # 停服等待整轮收尾的总预算（秒）
    STOP_TIMEOUT = 5

    # 余额校准间隔（每 N 次抽奖校准一次余额）
    BALANCE_CHECK_INTERVAL = 20

    # 站内信清理间隔（每 N 次抽奖清理一次）
    MAIL_CLEAN_INTERVAL = 20

    # 大额憨豆阈值
    BIG_BEANS_THRESHOLD = 780000

    # ======================== 实例变量 ========================

    # 配置项
    _enabled: bool = False
    _cron: str = "5 0 * * *"
    _cookie_source: str = "manual"  # manual / site
    _host: str = "hhanclub.net"
    _cookie: str = ""
    _site_url: str = "https://hhanclub.net"
    _active_cookie: str = ""
    _interval: int = DEFAULT_INTERVAL
    _max_count: int = 0
    _reserve_beans: int = 0
    _notify: bool = True
    _notify_interval: int = 100
    _big_prize_keywords: str = "VIP,邀请,780000"
    _stats_migrated: bool = False
    _clean_mail: bool = True
    _grand_stop: bool = True
    _gambler_mode: bool = False
    _onlyonce: bool = False
    _stop_current: bool = False
    _save_marker: str = ""
    _seen_save_marker: str = ""

    # 运行状态
    _running: bool = False
    _stop_requested: bool = False
    # 手动停止时仍需发送本轮结束通知；普通配置接管退出则不通知旧任务
    _notify_on_stop: bool = False
    _config_seq: int = 0
    _active_seq: int = 0
    _save_id: str = ""
    _save_epoch: int = 0
    _current_save_version: str = ""
    # 动态冷却：上一抽返回的转盘时长（毫秒）
    _last_duration_ms: int = 0
    _last_draw_sent_at: float = 0.0
    _quick_retry_ms: int = 0

    def __init__(self):
        """初始化任务生命周期状态，确保所有入口共享同一提交闸门。"""
        super().__init__()
        self._submit_lock = threading.RLock()
        self._generation = 0
        self._active_token = None
        self._pending_start = False
        self._queued_start = False
        self._queued_generation = None
        self._running = False
        self._stop_requested = False
        self._notify_on_stop = False
        self._config_seq = 0
        self._active_seq = 0
        self._active_cookie = ""
        self._state_error = None
        self._last_data_error = None
        self._thread = None
        self._workers: set[threading.Thread] = set()
        self._service_stopping = False

    def _activity_locked(self) -> bool:
        """返回当前是否存在运行中或已排队的任务。"""
        return bool(self._running or self._pending_start or self._queued_start)

    def _state_locked(self) -> str:
        """将内部生命周期状态转换为工作台公开状态。"""
        if self._running or self._pending_start or self._queued_start:
            return (
                "stopping"
                if self._stop_requested
                else ("running" if self._running else "queued")
            )
        return "idle"

    def _set_state_error(self, message: str | None) -> None:
        """记录工作台可见的最近一次运行错误。"""
        with self._submit_lock:
            self._state_error = self._safe_text(message) if message else None

    def _is_cancelled(self, token: int | None) -> bool:
        """检查任务 token 是否已被停止或配置接管。"""
        with self._submit_lock:
            return bool(
                self._service_stopping
                or self._stop_requested
                or (token is not None and token != self._generation)
                or (token is not None and token != self._active_token)
            )

    def _start_worker(
        self, source: str = "manual", expected_generation: int | None = None
    ) -> tuple[bool, str]:
        """以一次原子 admission 启动后台任务，避免重复线程。"""
        with self._submit_lock:
            if self._service_stopping:
                return False, "插件服务已停止，请等待重新加载"
            if expected_generation is not None:
                # 校验与 admission 共用锁；已取消或被新配置替代的 one-shot 不能复活。
                if (
                    not self._queued_start
                    or self._queued_generation != expected_generation
                    or self._generation != expected_generation
                ):
                    return False, "排队任务已取消或被新配置替代"
                if self._running or self._pending_start:
                    return False, "抽奖任务正在运行中"
            else:
                if self._activity_locked():
                    return False, "抽奖任务正在运行中"
                if self._stop_requested:
                    return False, "抽奖任务正在停止，请稍后重试"
            self._generation += 1
            token = self._generation
            self._active_token = token
            self._pending_start = True
            self._queued_start = False
            self._queued_generation = None
            self._stop_requested = False
            self._notify_on_stop = False
            self._state_error = None
            self._active_seq = self._config_seq
            logger.info(
                "▶️ %s 任务排队：token=%s，配置序号=%s", source, token, self._config_seq
            )
            self._workers = {worker for worker in self._workers if worker.is_alive()}
            thread = None
            try:
                thread = threading.Thread(
                    target=self._worker_entry,
                    args=(token,),
                    daemon=True,
                    name="hhlottery-lottery",
                )
                self._thread = thread
                self._workers.add(thread)
                thread.start()
            except Exception:
                if thread is not None:
                    self._workers.discard(thread)
                self._pending_start = False
                self._active_token = None
                self._thread = None
                self._state_error = "任务启动失败"
                logger.exception("HHCLUB 抽奖线程启动失败")
                return False, "任务启动失败，请稍后重试"
        return True, "抽奖任务已启动"

    def _finish_worker(self, token: int) -> None:
        """旧 worker 退出后保留排队票据，启动时再次校验，允许停止/重载取消交接。"""
        with self._submit_lock:
            if token != self._active_token:
                return
            self._running = False
            self._pending_start = False
            self._active_token = None
            self._thread = None
            queued_generation = self._queued_generation if self._queued_start else None
            if queued_generation is None:
                self._stop_requested = False
                self._notify_on_stop = False
        if queued_generation is not None:
            self._start_worker(source="配置接管", expected_generation=queued_generation)

    def _worker_entry(self, token: int) -> None:
        """校验 token 后运行任务，并在所有失败路径清理 admission 状态。"""
        with self._submit_lock:
            if token != self._active_token:
                return
            cancelled = self._is_cancelled(token)
            if not cancelled:
                self._pending_start = False
                self._running = True
        try:
            if not cancelled:
                self._lottery_run(token)
        except BaseException:
            self._set_state_error("抽奖任务异常停止")
            logger.exception("HHCLUB 抽奖任务线程异常")
        finally:
            self._finish_worker(token)

    def _lottery_job(self):
        """定时入口：同步执行一次 admission 后的抽奖任务。"""
        ok, message = self._start_worker(source="定时任务")
        if not ok:
            logger.warning("HHCLUB 定时任务跳过：%s", message)
        return ok, message

    def init_plugin(self, config: dict | None = None):
        """初始化配置，并在接管旧任务时串行安排其退出与后续 one-shot。"""
        if not config:
            return

        config = dict(config)
        with self._submit_lock:
            if self._service_stopping:
                return
            was_active = bool(self._running or self._pending_start)
            # 每次保存都撤销旧票据，即使新配置无 Cookie 或未要求再次执行。
            self._generation += 1
            self._queued_start = False
            self._queued_generation = None
            self._stop_requested = was_active
            if was_active:
                # 只标记停止并推进代次，绝不伪造 _running=False；旧线程必须自行退出。
                self._stop_requested = True
                self._notify_on_stop = False
                logger.info(
                    "🛑 新配置接管：等待旧任务退出（generation=%s）", self._generation
                )

            self._enabled = bool(config.get("enabled", False))
            self._cron = str(config.get("cron") or "5 0 * * *")
            source = config.get("cookie_source", "manual")
            self._cookie_source = source if source in ("manual", "site") else "manual"
            self._host = str(config.get("host") or "hhanclub.net").strip()
            self._cookie = str(config.get("cookie") or "").strip()
            self._site_url = str(
                config.get("site_url") or "https://hhanclub.net"
            ).rstrip("/")
            self._interval = max(
                1,
                min(
                    self.MAX_INTERVAL,
                    int(_number(config.get("interval"), self.DEFAULT_INTERVAL, int)),
                ),
            )
            self._max_count = max(0, int(_number(config.get("max_count"), 0, int)))
            self._reserve_beans = max(
                0, int(_number(config.get("reserve_beans"), 0, int))
            )
            self._log_lines = 200
            self._notify = bool(config.get("notify", True))
            self._notify_interval = max(
                0, int(_number(config.get("notify_interval"), 100, int))
            )
            self._big_prize_keywords = str(
                config.get("big_prize_keywords") or "VIP,邀请,780000"
            )
            self._clean_mail = bool(config.get("clean_mail", True))
            self._grand_stop = bool(config.get("grand_stop", True))
            self._gambler_mode = bool(config.get("gambler_mode", False))
            self._onlyonce = bool(config.get("onlyonce", False))
            self._stop_current = bool(config.get("stop_current", False))
            self._save_marker = config.get("save_marker", "")
            self._seen_save_marker = config.get("seen_save_marker", "")
            if self._gambler_mode:
                self._max_count = 0

            old_seq = int(getattr(self, "_config_seq", 0) or 0)
            self._config_seq = int(_number(config.get("config_seq"), old_seq + 1, int))
            self._save_epoch = int(
                _number(config.get("save_epoch"), getattr(self, "_save_epoch", 0), int)
            )
            self._save_id = config.get("save_id", "")
            self._current_save_version = config.get("current_save_version", "")

            eligible = bool(self._cookie or self._cookie_source == "site")
            self._save_epoch += 1
            self._current_save_version = f"{self._config_seq}-{self._save_epoch}"
            logger.info(
                "🧩 载入配置序号：%s，onlyonce=%s，stop_current=%s，interval=%s，notify_interval=%s",
                self._config_seq,
                self._onlyonce,
                self._stop_current,
                self._interval,
                self._notify_interval,
            )

            persisted = {
                "enabled": self._enabled,
                "cron": self._cron,
                "cookie_source": self._cookie_source,
                "host": self._host,
                "cookie": self._cookie,
                "site_url": self._site_url,
                "interval": self._interval,
                "max_count": 0 if self._gambler_mode else self._max_count,
                "reserve_beans": self._reserve_beans,
                "notify": self._notify,
                "notify_interval": self._notify_interval,
                "big_prize_keywords": self._big_prize_keywords,
                "clean_mail": self._clean_mail,
                "grand_stop": self._grand_stop,
                "gambler_mode": self._gambler_mode,
                "onlyonce": False,
                "stop_current": False,
                "config_seq": self._config_seq,
                "save_id": self._save_id,
                "save_epoch": self._save_epoch,
                "save_marker": self._save_marker,
                "seen_save_marker": self._seen_save_marker,
                "current_save_version": self._current_save_version,
            }

            self._onlyonce = False
            self._stop_current = False
            self.update_config(persisted)
            if config.get("stop_current"):
                self._notify_on_stop = was_active
                return
            if not eligible or not config.get("onlyonce"):
                return

            self._queued_start = True
            self._queued_generation = self._generation
            queued_generation = self._queued_generation
            if was_active:
                return

        self._start_worker(source="onlyonce", expected_generation=queued_generation)

    def get_state(self) -> bool:
        """
        获取插件启用状态
        """
        return (
            not self._service_stopping
            and self._enabled
            and (self._cookie_source == "site" or bool(self._cookie))
        )

    def get_command(self) -> list[dict[str, Any]]:
        """
        注册命令（供消息平台调用）
        """
        return [
            {
                "cmd": "/hhlottery",
                "event": EventType.PluginAction,
                "desc": "HHCLUB 立即抽奖",
                "category": "站点",
                "data": {"action": "hhlottery_run"},
            }
        ]

    def get_api(self) -> list[dict[str, Any]]:
        """
        注册旧接口与工作台接口；工作台接口由宿主以 Bearer 保护。
        """
        return [
            {
                "path": "/hhlottery/run",
                "summary": "立即运行抽奖",
                "description": "触发一次抽奖任务",
                "endpoint": self._api_run_lottery,
                "methods": ["POST"],
            },
            {
                "path": "/hhlottery/stats",
                "summary": "获取抽奖统计",
                "description": "获取当前统计和历史记录",
                "endpoint": self._api_get_stats,
                "methods": ["GET"],
            },
            {
                "path": "/workbench",
                "summary": "HHCLUB 工作台快照",
                "description": "读取本地抽奖状态与统计",
                "endpoint": self._api_workbench,
                "methods": ["GET"],
                "auth": "bear",
            },
            {
                "path": "/workbench/start",
                "summary": "启动 HHCLUB 抽奖",
                "description": "排队执行一次抽奖任务",
                "endpoint": self._api_workbench_start,
                "methods": ["POST"],
                "auth": "bear",
            },
            {
                "path": "/workbench/stop",
                "summary": "停止 HHCLUB 抽奖",
                "description": "请求停止当前抽奖任务",
                "endpoint": self._api_workbench_stop,
                "methods": ["POST"],
                "auth": "bear",
            },
        ]

    @staticmethod
    def get_render_mode() -> tuple[str, str]:
        """声明工作台使用的 Vue 联邦资源目录。"""
        return "vue", "dist/assets"

    def get_sidebar_nav(self) -> list[dict[str, Any]]:
        """注册启用插件后的 HHCLUB 工作台入口。"""
        return [
            {
                "nav_key": "main",
                "title": "HHCLUB 工作台",
                "icon": "mdi-slot-machine",
                "section": "organize",
                "permission": "manage",
                "order": 20,
            }
        ]

    def get_form(self) -> tuple[list[dict], dict[str, Any]]:
        """返回插件配置表单"""
        from .config_form import build_form

        return build_form()

    def get_page(self) -> list[dict]:
        """
        统计页面：
        - 我的抽奖信息（KPI 卡：憨豆/抽奖数/盈亏/最近运行）
        - 奖品总览（6 项 KPI 卡）
        - 今日抽奖命中明细（汇总头 + 占比饼图 + 明细表）
        - 历史抽奖命中明细（汇总头 + 占比饼图 + 明细表）
        - 运行记录（VTable）
        """
        data = self._load_data()
        stats = data.get("stats", {})
        round_records = data.get("round_records", [])

        last_balance = stats.get("last_balance", 0)
        total_count = stats.get("total_count", 0)
        total_earned = stats.get("total_earned", 0)
        total_cost = stats.get("total_cost", 0)
        total_pnl = total_earned - total_cost

        today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        today_records = [
            r for r in round_records if str(r.get("time") or "")[:10] == today
        ]

        def sum_records(records: list[dict]) -> dict:
            summary = self._summary_for_records(records)
            return {key: summary[key] for key in ("count", "cost", "earned", "wins")}

        def sum_metrics(records: list[dict]) -> dict:
            return {
                "vip_hits": sum(int(r.get("vip_hits", 0) or 0) for r in records),
                "invite_hits": sum(int(r.get("invite_hits", 0) or 0) for r in records),
                "vip_converted_earned": sum(
                    int(r.get("vip_converted_earned", 0) or 0) for r in records
                ),
                "big_beans_earned": sum(
                    int(r.get("big_beans_earned", 0) or 0) for r in records
                ),
            }

        today_sum = sum_records(today_records)
        history_sum = sum_records(round_records)
        history_metrics = sum_metrics(round_records)
        today_pnl = today_sum["earned"] - today_sum["cost"]
        history_pnl = history_sum["earned"] - history_sum["cost"]

        # 盈亏率（盈亏 ÷ 消耗 × 100%，消耗为 0 时按 0%）
        def pnl_rate(pnl: int, cost: int) -> float:
            return pnl / cost * 100 if cost > 0 else 0.0

        today_rate = pnl_rate(today_pnl, today_sum["cost"])
        total_rate = pnl_rate(total_pnl, total_cost)

        # 盈亏颜色：正绿负红
        def pnl_color(v) -> str:
            return "success" if v >= 0 else "error"

        # 最近一次运行信息
        last_record = round_records[-1] if round_records else None
        last_time = str(last_record.get("time") or "—") if last_record else "—"
        last_stop_reason = (
            str(last_record.get("stop_reason") or "") if last_record else ""
        )

        # KPI 卡：居中图标 + 大数值 + 标签（Lite 不支持 VAvatar，改用 span）
        def kpi_card(
            icon: str, label: str, value: str, value_color: str = "", note: str = ""
        ) -> dict:
            value_cls = (
                f"text-h6 font-weight-bold text-{value_color}"
                if value_color
                else "text-h6 font-weight-bold"
            )
            children = [
                {"component": "div", "props": {"class": "text-h5 mb-1"}, "text": icon},
                {
                    "component": "span",
                    "props": {
                        "class": value_cls,
                        "style": "display:block; font-size: clamp(0.8rem, 3.8vw, 1.25rem); white-space: normal; overflow-wrap: anywhere; word-break: break-all; line-height: 1.2;",
                    },
                    "text": value,
                },
                {
                    "component": "span",
                    "props": {
                        "class": "text-caption text-medium-emphasis d-block mt-1"
                    },
                    "text": label,
                },
            ]
            if note:
                children.append(
                    {
                        "component": "div",
                        "props": {"class": "text-caption text-medium-emphasis"},
                        "text": note,
                    }
                )
            return {
                "component": "VCard",
                "props": {"variant": "tonal", "class": "h-100"},
                "content": [
                    {
                        "component": "VCardText",
                        "props": {"class": "text-center pa-3"},
                        "content": children,
                    },
                ],
            }

        # 奖品总览卡（6 项 2×3 网格）
        def prize_overview_card(title: str, metrics: dict, groups: list[dict]) -> dict:
            def _group_total(key: str) -> int:
                for g in groups:
                    if g["key"] == key:
                        return sum(int(e["total"]) for _, e in g["items"])
                return 0

            items = [
                ("📧", "邀请", f"{metrics.get('invite_hits', 0):,}", "个"),
                ("🌈", "彩虹ID", f"{_group_total('rainbow'):,}", "天"),
                ("👑", "VIP", f"{metrics.get('vip_hits', 0):,}", "次"),
                ("✅", "补签卡", f"{_group_total('makeup'):,}", "个"),
                ("📤", "上传量", f"{_group_total('upload'):,}", "GB"),
                ("📛", "改名卡", f"{_group_total('rename_card'):,}", "张"),
            ]

            def _cell(icon: str, label: str, value: str, unit: str) -> dict:
                # 奖品总览采用紧凑排版：图标+名称一行，数值单位下一行
                return {
                    "component": "VCard",
                    "props": {"variant": "tonal", "class": "h-100"},
                    "content": [
                        {
                            "component": "VCardText",
                            "props": {
                                "class": "pa-2 d-flex flex-column align-center justify-center text-center",
                                "style": "min-width: 0;",
                            },
                            "content": [
                                {
                                    "component": "div",
                                    "props": {
                                        "class": "d-flex align-center justify-center",
                                        "style": "min-width: 0; max-width: 100%; white-space: nowrap;",
                                    },
                                    "content": [
                                        {
                                            "component": "span",
                                            "props": {
                                                "style": "font-size: clamp(0.9rem, 2.2vw, 1.35rem); line-height: 1; flex-shrink: 0;"
                                            },
                                            "text": icon,
                                        },
                                        {
                                            "component": "span",
                                            "props": {
                                                "class": "font-weight-bold ms-1",
                                                "style": "font-size: clamp(0.62rem, 1.25vw, 0.9rem); overflow: hidden; text-overflow: ellipsis;",
                                            },
                                            "text": label,
                                        },
                                    ],
                                },
                                {
                                    "component": "div",
                                    "props": {
                                        "class": "font-weight-bold mt-1 text-center",
                                        "style": "font-size: clamp(0.68rem, 1.5vw, 1rem); line-height: 1.15; overflow-wrap: anywhere; word-break: break-word; max-width: 100%;",
                                    },
                                    "text": f"{value} {unit}",
                                },
                            ],
                        },
                    ],
                }

            rows = [
                {
                    "component": "VRow",
                    "props": {"dense": True},
                    "content": [
                        {
                            "component": "VCol",
                            "props": {"cols": 4, "md": 2},
                            "content": [_cell(*it)],
                        }
                        for it in items
                    ],
                },
            ]

            return {
                "component": "VCard",
                "props": {"variant": "tonal", "color": "info", "class": "h-100"},
                "content": [
                    {"component": "VCardTitle", "text": title},
                    {
                        "component": "VCardText",
                        "props": {"class": "pa-2"},
                        "content": rows,
                    },
                ],
            }

        # 奖品分组定义（顺序即显示顺序）
        def _prize_group_defs() -> list[dict]:
            return [
                {
                    "key": "beans",
                    "icon": "🫘",
                    "label": "憨豆总数",
                    "unit": "",
                    "items": [],
                },
                {
                    "key": "upload",
                    "icon": "📤",
                    "label": "总上传量",
                    "unit": " GB",
                    "items": [],
                },
                {
                    "key": "rainbow",
                    "icon": "🌈",
                    "label": "彩虹ID",
                    "unit": " 天",
                    "items": [],
                },
                {
                    "key": "makeup",
                    "icon": "✅",
                    "label": "补签卡",
                    "unit": " 个",
                    "items": [],
                },
                {
                    "key": "rename_card",
                    "icon": "📛",
                    "label": "改名卡",
                    "unit": " 张",
                    "items": [],
                },
                {
                    "key": "invite",
                    "icon": "📧",
                    "label": "邀请",
                    "unit": " 个",
                    "items": [],
                },
                {
                    "key": "vip",
                    "icon": "👑",
                    "label": "VIP",
                    "unit": " 天",
                    "items": [],
                },
                {
                    "key": "big_beans",
                    "icon": "🫘",
                    "label": "大额憨豆",
                    "unit": "",
                    "items": [],
                },
            ]

        def build_prize_groups(records: list[dict]) -> tuple:
            """汇总奖品并按类别分组，返回 (groups, total_wins)。"""
            agg: dict[str, dict[str, Any]] = {}
            for r in records:
                for name, val in (r.get("prizes") or {}).items():
                    if isinstance(val, dict):
                        ptype = val.get("type", "unknown")
                        cnt = int(val.get("count", 0) or 0)
                        total = int(val.get("total", 0) or 0)
                        value = int(val.get("value", 0) or 0)
                    else:
                        cnt = int(val or 0)
                        ptype, _, value = self._parse_prize(name)
                        total = cnt * value
                    e = agg.get(name)
                    if e is None:
                        e = {"type": ptype, "count": 0, "total": 0, "value": value}
                    e["count"] += cnt
                    e["total"] += total
                    e["type"] = ptype
                    e["value"] = value
                    agg[name] = e

            groups = _prize_group_defs()
            gmap = {g["key"]: g for g in groups}
            for name, e in agg.items():
                ptype = e["type"]
                if ptype == "beans":
                    gmap[
                        "big_beans"
                        if e["value"] >= self.BIG_BEANS_THRESHOLD
                        else "beans"
                    ]["items"].append((name, e))
                elif ptype == "upload":
                    gmap["upload"]["items"].append((name, e))
                elif ptype == "rainbow":
                    gmap["rainbow"]["items"].append((name, e))
                elif ptype == "makeup":
                    gmap["makeup"]["items"].append((name, e))
                elif ptype == "rename_card":
                    gmap["rename_card"]["items"].append((name, e))
                elif ptype == "invite":
                    gmap["invite"]["items"].append((name, e))
                elif ptype == "vip":
                    gmap["vip"]["items"].append((name, e))
                else:
                    gmap["beans"]["items"].append((name, e))

            total_wins = sum(e["count"] for e in agg.values())
            return groups, total_wins

        # 分组明细卡片（汇总头 + 次数/累计/占比）
        def prize_detail_card(
            title: str, groups: list[dict], total_wins: int, summary: dict
        ) -> dict:
            def _col(text: str, cls: str, md: int, cols: int = 0) -> dict:
                c = md if not cols else cols
                return {
                    "component": "VCol",
                    "props": {"cols": c, "md": md, "class": cls + " py-0"},
                    "text": text,
                }

            def _row(cells: list[tuple]) -> dict:
                return {
                    "component": "VRow",
                    "props": {"dense": True, "class": "py-0 align-center"},
                    "content": [_col(*c) for c in cells],
                }

            content = []

            # 汇总头：轮次 / 抽奖 / 消耗 / 收益 / 盈亏（移动端盈亏加宽防溢出）
            pnl = int(summary.get("盈亏", 0) or 0)
            pc = "success" if pnl >= 0 else "error"
            content.append(
                _row(
                    [
                        (
                            "轮次",
                            "text-caption font-weight-bold text-medium-emphasis text-center",
                            2,
                        ),
                        (
                            "抽奖",
                            "text-caption font-weight-bold text-medium-emphasis text-center",
                            2,
                        ),
                        (
                            "消耗",
                            "text-caption font-weight-bold text-medium-emphasis text-center",
                            3,
                            2,
                        ),
                        (
                            "收益",
                            "text-caption font-weight-bold text-medium-emphasis text-center",
                            3,
                            2,
                        ),
                        (
                            "盈亏",
                            "text-caption font-weight-bold text-medium-emphasis text-center",
                            2,
                            4,
                        ),
                    ]
                )
            )
            content.append(
                _row(
                    [
                        (
                            f"{int(summary.get('轮次', 0) or 0):,}",
                            "text-body-2 font-weight-bold text-center",
                            2,
                        ),
                        (
                            f"{int(summary.get('抽奖', 0) or 0):,}",
                            "text-body-2 font-weight-bold text-center",
                            2,
                        ),
                        (
                            f"{int(summary.get('消耗', 0) or 0):,}",
                            "text-body-2 font-weight-bold text-center",
                            3,
                            2,
                        ),
                        (
                            f"{int(summary.get('收益', 0) or 0):,}",
                            "text-body-2 font-weight-bold text-center",
                            3,
                            2,
                        ),
                        (
                            f"{pnl:+,}",
                            f"text-body-2 font-weight-bold text-center text-{pc}",
                            2,
                            4,
                        ),
                    ]
                )
            )
            content.append({"component": "VDivider", "props": {"class": "my-1"}})

            # 饼图 + 右侧具体奖项明细；移动端明细自动换到饼图下方
            pie_labels = []
            pie_series = []
            pie_legend: list[dict[str, Any]] = []
            pie_colors = [
                "#3B82F6",
                "#10B981",
                "#F59E0B",
                "#8B5CF6",
                "#EC4899",
                "#14B8A6",
                "#F97316",
                "#6366F1",
            ]
            for g in groups:
                for name, e in g["items"]:
                    cnt = int(e["count"])
                    if cnt <= 0:
                        continue
                    total = int(e["total"])
                    ratio = cnt / total_wins * 100 if total_wins > 0 else 0.0
                    pie_labels.append(name)
                    pie_series.append(cnt)
                    color = pie_colors[(len(pie_legend)) % len(pie_colors)]
                    pie_legend.append(
                        {
                            "component": "div",
                            "props": {"class": "text-caption text-no-wrap py-1"},
                            "content": [
                                {
                                    "component": "span",
                                    "props": {
                                        "style": f"color: {color}; font-size: 14px;"
                                    },
                                    "text": "● ",
                                },
                                {
                                    "component": "span",
                                    "text": f"{name}：{cnt}·{total}{g['unit']}·{ratio:.1f}%",
                                },
                            ],
                        }
                    )
            content.append(
                {
                    "component": "VRow",
                    "props": {"dense": True, "class": "align-center"},
                    "content": [
                        {
                            "component": "VCol",
                            "props": {"cols": 12, "md": 6},
                            "content": [
                                {
                                    "component": "VApexChart",
                                    "props": {
                                        "height": "260",
                                        "options": {
                                            "chart": {"type": "pie"},
                                            "labels": pie_labels,
                                            "colors": pie_colors,
                                            "legend": {"show": False},
                                            "plotOptions": {
                                                "pie": {"expandOnClick": False}
                                            },
                                            "noData": {"text": "暂无数据"},
                                        },
                                        "series": pie_series,
                                    },
                                }
                            ],
                        },
                        {
                            "component": "VCol",
                            "props": {"cols": 12, "md": 6},
                            "content": [
                                {
                                    "component": "div",
                                    "props": {"class": "ps-md-2"},
                                    "content": [
                                        {
                                            "component": "div",
                                            "props": {
                                                "class": "text-caption text-medium-emphasis font-weight-bold pb-1"
                                            },
                                            "text": "名称：次数 · 累计 · 占比",
                                        },
                                        *pie_legend,
                                    ],
                                }
                            ],
                        },
                    ],
                }
            )
            content.append({"component": "VDivider", "props": {"class": "my-1"}})

            # 奖项表格（VTable，hover 高亮）：只显示分组汇总，具体奖项见饼图
            tbody = []
            for g in groups:
                items = g["items"]
                if not items:
                    continue
                g_count = sum(int(e["count"]) for _, e in items)
                g_total = sum(int(e["total"]) for _, e in items)
                g_ratio = g_count / total_wins * 100 if total_wins > 0 else 0.0
                tbody.append(
                    {
                        "component": "tr",
                        "content": [
                            {
                                "component": "td",
                                "props": {
                                    "class": "text-body-2 font-weight-bold text-start ps-3"
                                },
                                "text": f"{g['icon']} {g['label']}",
                            },
                            {
                                "component": "td",
                                "props": {
                                    "class": "text-body-2 font-weight-bold text-right"
                                },
                                "text": f"{g_count:,}",
                            },
                            {
                                "component": "td",
                                "props": {
                                    "class": "text-body-2 font-weight-bold text-right"
                                },
                                "text": f"{g_total:,}{g['unit']}",
                            },
                            {
                                "component": "td",
                                "props": {
                                    "class": "text-body-2 font-weight-bold text-right"
                                },
                                "text": f"{g_ratio:.1f}%",
                            },
                        ],
                    }
                )
            content.append(
                {
                    "component": "VTable",
                    "props": {"hover": True, "density": "compact"},
                    "content": [
                        {
                            "component": "thead",
                            "content": [
                                {
                                    "component": "tr",
                                    "content": [
                                        {
                                            "component": "th",
                                            "props": {"class": "text-start ps-3"},
                                            "text": "奖项",
                                        },
                                        {
                                            "component": "th",
                                            "props": {"class": "text-right"},
                                            "text": "次数",
                                        },
                                        {
                                            "component": "th",
                                            "props": {"class": "text-right"},
                                            "text": "累计",
                                        },
                                        {
                                            "component": "th",
                                            "props": {"class": "text-right"},
                                            "text": "占比",
                                        },
                                    ],
                                },
                            ],
                        },
                        {"component": "tbody", "content": tbody},
                    ],
                }
            )

            return {
                "component": "VCard",
                "props": {"variant": "tonal", "color": "success", "class": "h-100"},
                "content": [
                    {"component": "VCardTitle", "text": title},
                    {
                        "component": "VCardText",
                        "props": {"class": "pa-2"},
                        "content": content,
                    },
                ],
            }

        today_groups, today_wins = build_prize_groups(today_records)
        history_groups, history_wins = build_prize_groups(round_records)

        # 运行记录表格（最新在上，最多 10 次）；所有列保留，移动端可横向滑动
        run_columns = [
            ("结束时间", "text-start ps-3 text-no-wrap"),
            ("抽奖次数", "text-center text-no-wrap"),
            ("消耗", "text-center text-no-wrap"),
            ("获得", "text-center text-no-wrap"),
            ("盈亏/盈亏率", "text-center text-no-wrap"),
            ("余额", "text-center text-no-wrap"),
        ]

        def run_tr(cells: list[tuple], head: bool = False) -> dict:
            return {
                "component": "tr",
                "content": [
                    {
                        "component": "th" if head else "td",
                        "props": {"class": cls},
                        "text": text,
                    }
                    for text, cls in cells
                ],
            }

        run_table: dict[str, Any] = {
            "component": "VTable",
            "props": {
                "hover": True,
                "density": "compact",
                "class": "run-records-table",
            },
            "content": [
                {"component": "thead", "content": [run_tr(run_columns, head=True)]},
                {"component": "tbody", "content": []},
            ],
        }
        recent_records = list(reversed(round_records[-10:]))
        for r in recent_records:
            p = int(r.get("pnl", 0) or 0)
            c = int(r.get("cost", 0) or 0)
            rr = pnl_rate(p, c)
            pc = pnl_color(p)
            run_table["content"][1]["content"].append(
                run_tr(
                    [
                        (
                            str(r.get("time", "—")),
                            "text-body-2 text-start ps-3 text-no-wrap",
                        ),
                        (
                            f"{int(r.get('count', 0) or 0):,}",
                            "text-body-2 text-center text-no-wrap",
                        ),
                        (
                            f"{int(r.get('cost', 0) or 0):,}",
                            "text-body-2 text-center text-no-wrap",
                        ),
                        (
                            f"{int(r.get('earned', 0) or 0):,}",
                            "text-body-2 text-center text-no-wrap",
                        ),
                        (
                            f"{p:+,} / {rr:+.1f}%",
                            f"text-body-2 font-weight-bold text-center text-no-wrap text-{pc}",
                        ),
                        (
                            f"{int(r.get('balance', 0) or 0):,}",
                            "text-body-2 text-center text-no-wrap",
                        ),
                    ]
                )
            )

        page = [
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {
                                    "variant": "tonal",
                                    "color": "primary",
                                    "class": "h-100",
                                },
                                "content": [
                                    {
                                        "component": "VCardTitle",
                                        "text": "🎰 我的抽奖信息",
                                    },
                                    {
                                        "component": "VCardText",
                                        "props": {"class": "pa-2"},
                                        "content": [
                                            {
                                                "component": "VRow",
                                                "props": {"dense": True},
                                                "content": [
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 6, "md": 3},
                                                        "content": [
                                                            kpi_card(
                                                                "💰",
                                                                "当前憨豆",
                                                                f"{last_balance:,}",
                                                                "info",
                                                                f"截至 {last_time}",
                                                            ),
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 6, "md": 3},
                                                        "content": [
                                                            kpi_card(
                                                                "🎲",
                                                                "总抽奖数",
                                                                f"{total_count:,}",
                                                                "",
                                                                "历史以来累计",
                                                            ),
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 6, "md": 3},
                                                        "content": [
                                                            kpi_card(
                                                                "📈",
                                                                "今日盈亏",
                                                                f"{today_pnl:+,}",
                                                                pnl_color(today_pnl),
                                                                f"盈亏率 {today_rate:+.1f}%",
                                                            ),
                                                        ],
                                                    },
                                                    {
                                                        "component": "VCol",
                                                        "props": {"cols": 6, "md": 3},
                                                        "content": [
                                                            kpi_card(
                                                                "📊",
                                                                "总盈亏",
                                                                f"{total_pnl:+,}",
                                                                pnl_color(total_pnl),
                                                                f"盈亏率 {total_rate:+.1f}%",
                                                            ),
                                                        ],
                                                    },
                                                ],
                                            },
                                            {
                                                "component": "div",
                                                "props": {
                                                    "class": "text-caption text-medium-emphasis mt-2",
                                                    "style": "font-size: clamp(0.58rem, 2.5vw, 0.75rem); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%;",
                                                },
                                                "text": f"🕐 最近运行：{last_time}　{last_stop_reason or ''}",
                                            },
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VCol",
                        "props": {"cols": 12},
                        "content": [
                            prize_overview_card(
                                "🏆 奖品总览", history_metrics, history_groups
                            )
                        ],
                    },
                ],
            },
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "md": 6},
                        "content": [
                            prize_detail_card(
                                "🎯 今日抽奖命中明细",
                                today_groups,
                                today_wins,
                                {
                                    "轮次": len(today_records),
                                    "抽奖": today_sum["count"],
                                    "消耗": today_sum["cost"],
                                    "收益": today_sum["earned"],
                                    "盈亏": today_pnl,
                                },
                            )
                        ],
                    },
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "md": 6},
                        "content": [
                            prize_detail_card(
                                "🎯 历史抽奖命中明细",
                                history_groups,
                                history_wins,
                                {
                                    "轮次": len(round_records),
                                    "抽奖": history_sum["count"],
                                    "消耗": history_sum["cost"],
                                    "收益": history_sum["earned"],
                                    "盈亏": history_pnl,
                                },
                            )
                        ],
                    },
                ],
            },
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {"variant": "tonal", "color": "warning"},
                                "content": [
                                    {
                                        "component": "VCardTitle",
                                        "text": "📋 运行记录（最近 10 次）",
                                    },
                                    {
                                        "component": "VCardText",
                                        "props": {"class": "pa-2"},
                                        "content": [run_table],
                                    },
                                ],
                            }
                        ],
                    },
                ],
            },
        ]
        return page

    def get_service(self) -> list[dict[str, Any]]:
        """
        注册定时服务
        """
        if self.get_state():
            return [
                {
                    "id": "hhlottery",
                    "name": "HHCLUB幸运大转盘·焕新版",
                    "trigger": CronTrigger.from_crontab(self._cron),
                    "func": self._lottery_job,
                    "kwargs": {},
                }
            ]
        return []

    # ======================== 核心逻辑 ========================

    def _lottery_run(self, token: int | None = None):
        """
        抽奖主任务入口
        流程：获取余额 → 循环抽奖 → 清理站内信 → 发送汇总通知
        """
        if token is not None and self._is_cancelled(token):
            return
        self._journal_round_id = None
        self._last_duration_ms = 0
        self._last_draw_sent_at = 0.0
        self._quick_retry_ms = 0
        active_seq = self._active_seq = self._config_seq
        logger.info(f"🎡 HHCLUB幸运大转盘·焕新版 · 任务开始（配置序号 {active_seq}）")
        logger.info(
            f"🔐 当前活跃序号={self._active_seq}，最新配置序号={self._config_seq}"
        )

        # 解析 Cookie（手动填写 / 站点管理）
        self._active_cookie, cookie_note = self._resolve_cookie()
        if not self._active_cookie:
            stop_reason = f"❌ 取不到 Cookie：{cookie_note}"
            logger.error(stop_reason)
            self._notify_safely(
                "🔑 HHCLUB·缺少凭据",
                "❌ 取不到 Cookie\n去设置补充 Cookie",
            )
            self._set_state_error(stop_reason)
            return
        logger.info(f"🔑 Cookie 来源：{cookie_note}")

        # 初始化本轮统计
        round_stats: dict[str, Any] = {
            "count": 0,
            "cost": 0,
            "wins": 0,
            "earned": 0,
            "start_balance": 0,
            "prize_detail": {},
            "history": [],
            "vip_hits": 0,
            "invite_hits": 0,
            "vip_converted_earned": 0,
            "big_beans_earned": 0,
        }

        # 状态播报区间奖品统计（每 notify_interval 抽重置一次）
        segment_prizes: dict[str, dict[str, Any]] = {}

        # 停止原因
        stop_reason = ""

        # 自适应间隔
        current_interval = self._interval

        # 连续异常计数
        consecutive_errors = 0

        # 连续限流计数
        consecutive_throttle = 0

        # 冷却后仍连续限流的轮数；有界结束，避免永久占住运行锁
        throttle_cycles = 0

        # 是否命中大奖

        try:
            # 1. 获取初始余额
            balance, cost_per_draw = self._fetch_balance()
            if balance is None or cost_per_draw <= 0:
                stop_reason = f"无法安全解析余额或单次消耗（余额={balance!r}，单次消耗={cost_per_draw!r}），为避免误抽已停止"
                logger.error(stop_reason)
                self._notify_safely(
                    "🧮 HHCLUB·余额异常",
                    "❌ 余额或消耗异常\n已停止，未消耗憨豆",
                )
                self._set_state_error(stop_reason)
                return

            logger.info(
                f"💰 当前余额：{balance:,} 憨豆，单次消耗：{cost_per_draw:,} 憨豆"
            )
            logger.info(
                f"⚙️ 开关状态：大奖止损={self._grand_stop}，赌徒模式={self._gambler_mode}，目标关键词={self._big_prize_keywords}，保留憨豆={self._reserve_beans}，最大次数={self._max_count}"
            )
            if self._gambler_mode:
                logger.info(
                    "🎲 赌徒模式已开启：最大抽奖次数将按 0 处理并锁定为不可修改"
                )
            self._begin_journal(balance)
            round_stats["start_balance"] = balance
            before_balance = balance
            vip_converted_total = 0

            # 更新余额到统计
            self._cache_journal_balance(balance)

            def _prize_tags(prize_text: str, prize_type: str):
                text = str(prize_text or "")
                tags = {
                    "vip": prize_type == "vip" or "VIP" in text,
                    "invite": "邀请" in text,
                    "big_beans": "780000" in text or "大额憨豆" in text,
                }
                return tags

            draw_count = 0
            previous_draw_sent_at = None

            # 2. 抽奖循环
            while True:
                if self._is_cancelled(token) or self._active_seq != self._config_seq:
                    stop_reason = f"检测到更新的配置，当前任务退出（活跃={self._active_seq}，最新={self._config_seq}）"
                    logger.info(f"♻️ {stop_reason}")
                    break
                # 检查停止条件：余额不足
                if balance < cost_per_draw:
                    stop_reason = (
                        f"余额不足（余额 {balance:,}，需要 {cost_per_draw:,}）"
                    )
                    break

                # 检查停止条件：保留憨豆
                if (
                    self._reserve_beans > 0
                    and balance - cost_per_draw < self._reserve_beans
                ):
                    stop_reason = f"余额低于保留线（余额 {balance:,}，保留线 {self._reserve_beans:,}）"
                    break

                # 检查停止条件：最大次数
                if (
                    not self._gambler_mode
                    and self._max_count > 0
                    and draw_count >= self._max_count
                ):
                    stop_reason = f"达到最大抽奖次数（{self._max_count}）"
                    break

                # 检查停止条件：连续异常
                if consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                    stop_reason = f"连续 {consecutive_errors} 次异常"
                    break

                # 检查停止条件：连续限流
                if consecutive_throttle >= self.MAX_CONSECUTIVE_THROTTLE:
                    throttle_cycles += 1
                    if throttle_cycles >= 3:
                        stop_reason = "站点持续限流，本轮结束；不会自动补抽"
                        logger.warning("%s", stop_reason)
                        break
                    logger.warning(
                        "连续 %s 次限流，冷却 60 秒后继续本轮（第 %s/3 轮）",
                        consecutive_throttle, throttle_cycles,
                    )
                    if self._wait_for_stop(60, token):
                        stop_reason = "用户停止或配置接管"
                        break
                    consecutive_throttle = 0
                    continue

                # 等待上一抽的动态冷却；请求发出后开始计时，响应耗时已包含在窗口内
                wait_ms: float
                if self._quick_retry_ms > 0:
                    wait_ms = self._quick_retry_ms
                    self._quick_retry_ms = 0
                elif self._last_duration_ms and self._last_draw_sent_at:
                    elapsed_ms = (time.monotonic() - self._last_draw_sent_at) * 1000
                    wait_ms = max(0, self._last_duration_ms - elapsed_ms)
                else:
                    fallback_ms = max(0, current_interval * 1000)
                    if self._last_draw_sent_at:
                        elapsed_ms = (time.monotonic() - self._last_draw_sent_at) * 1000
                        wait_ms = max(0, fallback_ms - elapsed_ms)
                    else:
                        wait_ms = fallback_ms
                if wait_ms > 0:
                    self._wait_for_stop(wait_ms / 1000, token)
                if self._is_cancelled(token):
                    stop_reason = "检测到停止或更新配置，当前任务退出"
                    logger.info("♻️ %s", stop_reason)
                    break

                self._prepare_paid_draw(balance, cost_per_draw)
                if self._is_cancelled(token):
                    self._reject_paid_draw()
                    stop_reason = "用户停止或配置接管，尚未发送本笔付费"
                    break
                # 以实际提交时刻为冷却起点，不把提交前的流水写入耗时算进去。
                draw_sent_at = time.monotonic()
                try:
                    result = self._do_draw()
                except Exception:
                    logger.exception("付费请求异常，先只读复核，不重发本笔")
                    result = None

                if not isinstance(result, dict) or result.get("ret") is None:
                    self._last_draw_sent_at = draw_sent_at
                    self._last_duration_ms = 0
                    stop_reason = self._review_unknown_draw()
                    break

                # 解析结果
                self._last_draw_sent_at = draw_sent_at
                ret = result.get("ret")
                raw_data = result.get("data")
                data = raw_data if isinstance(raw_data, dict) else {}

                if ret == -1 or ret == "throttle":
                    # 被限流：不扣憨豆、不重置上一抽服务端冷却，300ms 后补枪
                    self._reject_paid_draw()
                    consecutive_throttle += 1
                    consecutive_errors = 0
                    self._quick_retry_ms = 300
                    logger.warning("⚠️ 站点冷却，300ms 后重试")
                    continue

                if ret != 0 and ret != "0":
                    # 明确业务拒绝，不计入付费确认；未知响应不走此分支。
                    self._reject_paid_draw()
                    msg = data.get("msg", "") or data.get("message", "") or str(result)
                    logger.warning(f"抽奖返回异常：ret={ret}, msg={msg}")
                    consecutive_errors += 1
                    consecutive_throttle = 0
                    self._last_duration_ms = 0
                    continue

                # 业务成功先落最小确认流水，后续解析/统计不能抹掉付费事实。
                self._confirm_paid_draw(result)
                effect_before = {
                    key: round_stats[key]
                    for key in (
                        "earned",
                        "vip_hits",
                        "invite_hits",
                        "vip_converted_earned",
                        "big_beans_earned",
                    )
                }
                # 成功抽奖
                self._auxiliary("冷却解析", self._update_duration, data, draw_sent_at)
                consecutive_errors = 0
                consecutive_throttle = 0
                throttle_cycles = 0

                # 恢复默认间隔
                if current_interval > self._interval:
                    current_interval = self._interval
                    logger.info(f"⏱️ 间隔恢复为 {current_interval} 秒")

                draw_count += 1
                balance -= cost_per_draw

                # 解析奖品
                prize_text = data.get("prize_text", "")
                prize_type, prize_name, prize_value = self._safe_parse_prize(prize_text)

                # 记录请求实际发出间隔；第一抽没有上一抽，单独标记为首次
                if draw_count > 1 and previous_draw_sent_at is not None:
                    real_interval = draw_sent_at - previous_draw_sent_at
                    interval_text = f"（{real_interval:.1f}s）"
                else:
                    interval_text = "（首次）"
                logger.info(
                    f"🎰 第 {draw_count} 抽{interval_text}：{prize_name}（{prize_text}）"
                )
                previous_draw_sent_at = draw_sent_at

                # 更新统计
                round_stats["count"] += 1
                round_stats["cost"] += cost_per_draw

                prize_tags = _prize_tags(prize_text, prize_type)
                if prize_tags["invite"]:
                    round_stats["invite_hits"] += 1
                if prize_tags["vip"]:
                    round_stats["vip_hits"] += 1
                if prize_tags["big_beans"]:
                    round_stats["big_beans_earned"] += (
                        prize_value if prize_type == "beans" else 0
                    )

                # 奖品统计（所有类型都记录）
                if prize_type == "beans":
                    balance += prize_value
                    round_stats["earned"] += prize_value
                    if prize_tags["big_beans"]:
                        round_stats["big_beans_earned"] += prize_value
                elif prize_type == "vip":
                    # 先按脚本逻辑：校准余额，判断是否发生 VIP→憨豆 转换
                    # 理论余额 = 抽奖前余额 - 单次消耗
                    # 如果实际余额比理论余额多出约 100 万，则认定 VIP 已转换为憨豆
                    real_balance, _ = self._fetch_balance()
                    if real_balance is not None:
                        theoretical_balance = before_balance - cost_per_draw
                        extra_beans = real_balance - theoretical_balance
                        if 900000 <= extra_beans <= 1100000:
                            converted = round(extra_beans)
                            balance = real_balance
                            round_stats["earned"] += converted
                            round_stats["vip_converted_earned"] += converted
                            vip_converted_total += converted
                            logger.info(
                                f"🔄 VIP奖励已转换为憨豆 {converted:,}（余额校验确认）"
                            )
                        else:
                            balance = real_balance
                            logger.info(
                                f"ℹ️ VIP 未转换为憨豆，按 VIP 天数统计（额外差值 {extra_beans:,}）"
                            )
                    else:
                        # 余额取不到时，退回到文案判断；只有文本里带憨豆/1000000 才算转换
                        if "憨豆" in prize_text or "1000000" in prize_text:
                            converted = prize_value or 1000000
                            round_stats["earned"] += converted
                            round_stats["vip_converted_earned"] += converted
                            vip_converted_total += converted
                            logger.info(
                                f"🔄 VIP奖励已转换为憨豆 {converted:,}（文案判断）"
                            )
                round_stats["wins"] += 1
                entry = round_stats["prize_detail"].get(prize_name)
                if not isinstance(entry, dict):
                    entry = {
                        "type": prize_type,
                        "count": 0,
                        "total": 0,
                        "value": int(prize_value or 0),
                    }
                entry["count"] = int(entry.get("count", 0) or 0) + 1
                entry["total"] = int(entry.get("total", 0) or 0) + int(prize_value or 0)
                entry["type"] = prize_type
                entry["value"] = int(prize_value or 0)
                round_stats["prize_detail"][prize_name] = entry

                # 状态播报：累计区间奖品，每 N 抽发送一次运行状态通知
                seg_entry = segment_prizes.get(prize_name)
                if not isinstance(seg_entry, dict):
                    seg_entry = {
                        "type": prize_type,
                        "count": 0,
                        "total": 0,
                        "value": int(prize_value or 0),
                    }
                seg_entry["count"] = int(seg_entry.get("count", 0) or 0) + 1
                seg_entry["total"] = int(seg_entry.get("total", 0) or 0) + int(
                    prize_value or 0
                )
                seg_entry["type"] = prize_type
                segment_prizes[prize_name] = seg_entry

                if (
                    self._notify_interval > 0
                    and draw_count % self._notify_interval == 0
                ):
                    self._auxiliary(
                        "状态播报",
                        self._send_status_report,
                        draw_count,
                        segment_prizes,
                        self._notify_interval,
                    )
                    segment_prizes = {}

                # 记录历史
                history_item = {
                    "time": datetime.now(timezone.utc)
                    .astimezone()
                    .strftime("%Y-%m-%d %H:%M:%S"),
                    "prize": prize_text,
                    "type": prize_type,
                    "balance": balance,
                }
                round_stats["history"].append(history_item)
                if isinstance(raw_data, dict):
                    self._auxiliary(
                        "统计事件构建",
                        self._journal_outcome,
                        prize_type,
                        prize_name,
                        prize_value,
                        round_stats,
                        effect_before,
                        balance,
                        history_item,
                    )
                else:
                    self._stats_pending()
                    self._sync_journal()

                # 检查大奖
                if self._auxiliary(
                    "大奖判断", self._is_big_prize, prize_text, prize_type, prize_value
                ):
                    stop_reason = f"命中大奖：{prize_text}"
                    logger.info(f"🏆 {stop_reason}")

                    # 大奖通知单独排版，标题计入 iOS 前五行。
                    self._auxiliary(
                        "大奖通知",
                        self._send_jackpot_notification,
                        prize_text,
                        draw_count,
                        balance,
                    )

                    # 赌徒模式开启：中奖后继续抽，不止损
                    if self._gambler_mode:
                        logger.info(
                            "🎲 逻辑结果：赌徒模式=开，大奖止损=无效，命中大奖后继续抽奖"
                        )
                        stop_reason = ""
                    elif self._grand_stop:
                        logger.info(
                            "🏆 逻辑结果：赌徒模式=关，大奖止损=开，命中大奖后停止抽奖"
                        )
                        break
                    else:
                        logger.info(
                            "ℹ️ 逻辑结果：赌徒模式=关，大奖止损=关，命中大奖后继续抽奖"
                        )

                # 定期校准余额
                if draw_count % self.BALANCE_CHECK_INTERVAL == 0:
                    real_balance, _ = self._fetch_balance()
                    if real_balance is not None:
                        balance = real_balance
                        logger.info(f"💰 余额校准：{balance:,}")

                    # 自动清理站内信
                    if self._clean_mail:
                        self._auxiliary("清理站内信", self._clean_messages)

            # 3. 最终清理站内信
            if self._clean_mail and draw_count > 0:
                self._auxiliary("清理站内信", self._clean_messages)

            # 3.1 抽奖结束后再校准一次最新余额
            # 配置接管按 generation 识别，不能因宿主重复传入 config_seq 而保存旧任务结果。
            if (
                token is not None
                and self._is_cancelled(token)
                and not (self._notify_on_stop or self._service_stopping)
            ):
                logger.info("♻️ 配置接管后丢弃旧任务未完成结果")
                return
            if self._active_seq != self._config_seq:
                if not (self._notify_on_stop or self._service_stopping):
                    stop_reason = f"检测到更新的配置，停止保存旧任务结果（活跃={self._active_seq}，最新={self._config_seq}）"
                    logger.info(f"♻️ {stop_reason}")
                    return
                stop_reason = "用户手动停止抽奖"
                logger.info("🛑 用户手动停止抽奖，继续保存已完成统计并发送结束通知")
            final_balance, _ = self._fetch_balance()
            if final_balance is not None:
                logger.info(
                    f"💰 抽奖结束最新余额校准：{final_balance:,}（保存前原余额 {balance:,}）"
                )
                balance = final_balance

            # 4. 保存统计数据
            self._save_round_stats(round_stats, balance, stop_reason)

            # 4.1 对账日志
            data = self._load_data()
            stats = data.get("stats", {})
            round_pnl = round_stats.get("earned", 0) - round_stats.get("cost", 0)
            history_pnl = stats.get("total_earned", 0) - stats.get("total_cost", 0)
            logger.info(
                "🧾 对账结果："
                f"本轮消耗={round_stats.get('cost', 0):,}，"
                f"本轮收益={round_stats.get('earned', 0):,}，"
                f"本轮盈亏={round_pnl:+,}；"
                f"历史消耗={stats.get('total_cost', 0):,}，"
                f"历史收益={stats.get('total_earned', 0):,}，"
                f"历史盈亏={history_pnl:+,}"
            )

            # 5. 发送汇总通知
            if self._notify:
                summary = self._auxiliary(
                    "结束汇总计算",
                    self._build_summary,
                    round_stats,
                    balance,
                    stop_reason,
                )
                self._notify_safely("🎡 HHCLUB·本轮结束", summary)
                overview = self._auxiliary(
                    "总览汇总计算", self._build_overview_summary, round_stats, balance
                )
                self._notify_safely("📊 HHCLUB·账本汇总", overview)

        except _JournalWriteError as e:
            stop_reason = str(e)
            self._set_state_error(stop_reason)
            logger.exception("基础流水未可靠保存，本轮停止")
        except Exception as e:
            logger.exception("HHCLUB 抽奖任务异常")
            self._set_state_error("抽奖任务异常停止")
            self._notify_safely(
                "⚠️ HHCLUB·任务异常",
                "\n".join([
                    "⚠️ 已安全停止",
                    "未多花憨豆",
                    f"原因：{_notice_fit(str(e), 11)}",
                ]),
            )
        finally:
            if getattr(self, "_journal_round_id", None):
                self._finish_journal_round(
                    locals().get("balance", 0),
                    stop_reason or "任务退出，已确认流水保留",
                )
                self._journal_round_id = None
            logger.info("🎡 HHCLUB幸运大转盘·焕新版 · 任务结束")

    def _update_duration(self, data: dict, sent_at: float) -> None:
        """保存站点返回的下一抽冷却时长；异常值回退到固定间隔。"""
        # 调用方已传入响应内层 data：{duration, prize_text, ...}
        raw = data.get("duration") if isinstance(data, dict) else None
        try:
            duration = int(float(raw)) if raw is not None else 0
        except (TypeError, ValueError):
            duration = 0
        self._last_draw_sent_at = sent_at
        self._last_duration_ms = duration if 0 < duration <= 300000 else 0

    def _do_draw(self) -> dict | None:
        """
        执行一次抽奖请求

        Returns:
            dict: JSON 响应，或 None（失败）
        """
        url = f"{self._site_url}/plugin/lucky-draw"
        headers = {**self.DRAW_HEADERS, "User-Agent": self.DEFAULT_UA}

        try:
            req = RequestUtils(
                headers=headers,
                cookies=self._active_cookie,
            )
            res = req.post_res(url=url, data="")

            if res is None:
                logger.warning("抽奖请求返回 None")
                return None

            text = res.text if hasattr(res, "text") else str(res)
            if not text:
                logger.warning("抽奖响应为空")
                return None

            stripped = text.lstrip()
            if stripped.startswith(("{", "[")):
                try:
                    return json.loads(text)
                except json.JSONDecodeError as e:
                    logger.warning(
                        f"抽奖响应 JSON 解析失败：{e}，原始响应前 300 字：{text[:300]!r}"
                    )
                    return None

            logger.warning(f"抽奖响应不是 JSON，前 300 字：{text[:300]!r}")
            return None

        except Exception:
            logger.exception("抽奖请求异常")
            return None

    def _fetch_balance(self) -> tuple[int | None, int]:
        """
        获取当前余额和单次消耗

        Returns:
            (余额, 单次消耗) 或 (None, 0)
        """
        url = f"{self._site_url}/lucky.php"
        headers = {
            "User-Agent": self.DEFAULT_UA,
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        try:
            req = RequestUtils(
                headers=headers,
                cookies=self._active_cookie,
            )
            res = req.get_res(url=url)

            if res is None:
                return None, 0

            html = res.text if hasattr(res, "text") else str(res)

            # 解析余额：.bean-number
            balance = 0
            balance_match = re.search(
                r'class=["\']bean-number["\'][^>]*>([^<]+)<', html
            )
            if balance_match:
                balance_text = balance_match.group(1).strip()
                balance = self._parse_number(balance_text)

            # 解析单次消耗：.use-bean
            cost = 0
            cost_match = re.search(r'class=["\']use-bean["\'][^>]*>([^<]+)<', html)
            if cost_match:
                cost_text = cost_match.group(1).strip()
                cost = self._parse_number(cost_text)

            # 备选解析方式
            if balance == 0:
                # 尝试其他选择器
                alt_match = re.search(r"bean[^>]*>\s*(\d[\d,]*)", html)
                if alt_match:
                    balance = self._parse_number(alt_match.group(1))

            if cost == 0:
                alt_match = re.search(r"use[-_]?bean[^>]*>\s*(\d[\d,]*)", html)
                if alt_match:
                    cost = self._parse_number(alt_match.group(1))

            if balance is None or cost <= 0:
                logger.warning(
                    f"余额/单次消耗解析失败或无效（余额={balance!r}，单次消耗={cost!r}）"
                )
                return None, 0

            return balance, cost

        except Exception:
            logger.exception("获取余额异常")
            return None, 0

    def _clean_messages(self):
        """
        清理站内信（包含"幸运大转盘"主题的信件）
        完全复刻油猴脚本 sweepLotteryMail + parseMailboxPage + isLotteryMail
        反复清第一页，因为删掉后后面的信会移到第一页
        """
        logger.info("🧹 开始清理站内信...")
        MAIL_KEYWORD = "幸运大转盘"
        MAX_ROUNDS = 20
        total_deleted = 0

        try:
            # 反复清第一页（复刻油猴脚本 sweepLotteryMail）
            for round_num in range(1, MAX_ROUNDS + 1):
                url = f"{self._site_url}/messages.php?action=viewmailbox&box=1&page=0"
                headers = {
                    "User-Agent": self.DEFAULT_UA,
                    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                }

                req = RequestUtils(
                    headers=headers,
                    cookies=self._active_cookie,
                )
                res = req.get_res(url=url)

                if res is None:
                    logger.warning("🧹 第一页请求失败（返回 None）")
                    break

                if hasattr(res, "status_code") and res.status_code in (301, 302):
                    logger.warning("🧹 Cookie 已过期，被重定向到登录页")
                    break

                html = res.text if hasattr(res, "text") else str(res)

                if len(html) < 100:
                    logger.warning(f"🧹 第一页内容过短（{len(html)} 字节）")
                    break

                # ── 解析信件（参考油猴脚本 parseMailboxPage）──
                # 每封信的结构：
                #   <input type="checkbox" name="messages[]" value="12345">
                #   ... 所在行里有 <a href="...viewmessage...">主题文本</a>
                #
                # 步骤1：按 <input name="messages[]" value="ID"> 切分页面
                # 步骤2：对每段，找最近的 viewmessage 链接文本

                # 用正则找到所有 input checkbox 的 value
                input_pattern = re.compile(
                    r'<input[^>]*name=["\']messages\[\]["\'][^>]*value=["\']?(\d+)["\']?',
                    re.IGNORECASE,
                )
                # 找所有 viewmessage 链接及其文本
                link_pattern = re.compile(
                    r'<a[^>]*href=["\'][^"\']*viewmessage[^"\']*["\'][^>]*>([^<]+)</a>',
                    re.IGNORECASE,
                )

                # 把页面按 input 切分，每段包含该 input 及其后续内容（到下一个 input 为止）
                input_matches = list(input_pattern.finditer(html))
                if not input_matches:
                    # 备用：value 在前 name 在后
                    input_pattern2 = re.compile(
                        r'<input[^>]*value=["\']?(\d+)["\']?[^>]*name=["\']messages\[\]',
                        re.IGNORECASE,
                    )
                    input_matches = list(input_pattern2.finditer(html))

                if not input_matches:
                    logger.info(f"🧹 第 {round_num} 轮：第一页无信件，清理完成")
                    break

                # 对每个 input，取它到下一个 input 之间的文本，找 viewmessage 链接
                delete_ids = []
                for i, m in enumerate(input_matches):
                    msg_id = m.group(1)
                    # 取当前 input 到下一个 input 之间的文本
                    start = m.start()
                    end = (
                        input_matches[i + 1].start()
                        if i + 1 < len(input_matches)
                        else len(html)
                    )
                    segment = html[start:end]

                    # 在这段里找 viewmessage 链接的文本
                    link_match = link_pattern.search(segment)
                    if link_match:
                        subject = link_match.group(1).strip()
                        if MAIL_KEYWORD in subject:
                            delete_ids.append(msg_id)

                if not delete_ids:
                    logger.info(
                        f"🧹 第 {round_num} 轮：第一页无「{MAIL_KEYWORD}」信件，清理完成"
                    )
                    break

                # 删除匹配的信件
                del_data = "action=moveordel"
                for mid in delete_ids:
                    del_data += f"&messages%5B%5D={mid}"
                del_data += "&delete=%E5%88%A0%E9%99%A4"  # "删除" URL 编码

                headers_post = {
                    "User-Agent": self.DEFAULT_UA,
                    "content-type": "application/x-www-form-urlencoded",
                    "referer": url,
                }

                resp = RequestUtils(
                    headers=headers_post,
                    cookies=self._active_cookie,
                ).post_res(
                    url=f"{self._site_url}/messages.php",
                    data=del_data,
                )

                status = (
                    resp.status_code if resp and hasattr(resp, "status_code") else "?"
                )
                total_deleted += len(delete_ids)
                logger.info(
                    f"🧹 第 {round_num} 轮：删除 {len(delete_ids)} 封站内信（HTTP {status}）"
                )
                if self._wait_for_stop(0.5, self._active_token):
                    break

        except Exception:
            logger.exception("清理站内信异常")

        if total_deleted > 0:
            logger.info(f"🧹 共清理 {total_deleted} 封站内信")
        else:
            logger.info("🧹 未发现需要清理的站内信")

    def _parse_prize(self, prize_text: str) -> tuple[str, str, int]:
        """
        解析奖品文本

        Args:
            prize_text: 原始奖品文本，如 "憨豆 × 2,000"、"VIP × 7 天"

        Returns:
            (奖品类型, 奖品名称, 数值)
        """
        if not prize_text:
            return "unknown", "未知", 0

        text = prize_text.strip()

        # 憨豆 / 魔力（都是豆子）
        if "憨豆" in text or "魔力" in text:
            value = self._extract_number(text)
            return "beans", f"魔力 {value:,}", value

        # VIP
        if "VIP" in text.upper() or "vip" in text:
            value = self._extract_number(text)
            if value > 0:
                return "vip", f"VIP × {value} 天", value
            return "vip", "VIP 会员", 1

        # 邀请卡
        if "邀请" in text:
            return "invite", "邀请卡", 1

        # 彩虹 ID / 彩虹糖
        if "彩虹" in text:
            value = self._extract_number(text)
            return "rainbow", f"彩虹ID × {value} 天", value

        # 补签卡
        if "补签" in text:
            return "makeup", "补签卡", 1

        # 改名卡
        if "改名" in text:
            return "rename_card", "改名卡", 1

        # 上传量
        if "上传" in text or "GB" in text.upper():
            value = self._extract_number(text)
            return "upload", f"上传量 × {value} GB", value

        # 未识别，作为憨豆处理（VIP 可能被折算为 1000000 憨豆）
        value = self._extract_number(text)
        if value >= 1000000:
            return "beans", f"憨豆 × {value:,}（VIP折算）", value

        return "unknown", text, 0

    def _is_big_prize(self, prize_text: str, prize_type: str, prize_value: int) -> bool:
        """
        判断是否为大奖

        大奖条件：
        - VIP 会员
        - 邀请卡
        - 大额憨豆（≥780000）
        - 命中自定义关键词
        """
        # VIP
        if prize_type == "vip":
            return True

        # 邀请卡
        if prize_type == "invite":
            return True

        # 大额憨豆
        if prize_type == "beans" and prize_value >= self.BIG_BEANS_THRESHOLD:
            return True

        # 自定义关键词匹配
        if self._big_prize_keywords:
            keywords = [
                kw.strip() for kw in self._big_prize_keywords.split(",") if kw.strip()
            ]
            for keyword in keywords:
                # 支持数字关键词（匹配大额）
                if keyword.isdigit():
                    if prize_value >= int(keyword):
                        return True
                elif keyword.upper() in prize_text.upper():
                    return True

        return False

    def _parse_number(self, text: str) -> int:
        """
        从文本中提取数字（支持千分位逗号）
        """
        if not text:
            return 0
        # 移除逗号和空格
        cleaned = text.replace(",", "").replace(" ", "").replace("，", "")
        match = re.search(r"(\d+)", cleaned)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return 0
        return 0

    def _extract_number(self, text: str) -> int:
        """
        从奖品文本中提取数字
        如 "憨豆 × 2,000" → 2000
        """
        return self._parse_number(text)

    def _migrate_stats_once(self):
        """
        启动时对现有 round_records 做一次重算迁移，避免旧版本历史统计污染。
        """
        if self._stats_migrated:
            return
        try:
            data = self._load_data()
            if not data:
                self._stats_migrated = True
                return
            data = self._rebuild_stats_from_round_records(data)
            self._save_data(data)
            self._stats_migrated = True
            logger.info("🛠️ 历史统计重算迁移完成")
        except Exception:
            logger.exception("历史统计重算迁移失败")
            self._stats_migrated = True

    # ======================== 数据管理 ========================

    def _load_data(self) -> dict:
        """
        从插件数据存储加载数据，并记录读取错误供工作台显示。

        工作台只调用此本地读取入口，不在读取路径解析 Cookie 或发起网络请求。
        """
        self._last_data_error = None
        try:
            value = self.get_data("hhlottery_data") or {}
            if not isinstance(value, dict):
                self._last_data_error = "抽奖数据格式无效"
                return {}
            return value
        except Exception:
            logger.exception("读取抽奖数据失败")
            self._last_data_error = "读取抽奖数据失败"
            return {}

    def _save_data(self, data: dict):
        """
        保存数据到插件数据存储
        """
        try:
            self.save_data("hhlottery_data", data)
        except Exception:
            logger.exception("保存数据异常")

    def _rebuild_stats_from_round_records(self, data: dict) -> dict:
        """
        根据 round_records 重建总账，避免旧版本累计口径污染。
        """
        stats = data.get("stats", {})
        round_records = data.get("round_records", [])

        total_count = 0
        total_cost = 0
        total_wins = 0
        total_earned = 0
        prize_detail: dict[str, dict[str, Any]] = {}
        for r in round_records:
            total_count += int(r.get("count", 0) or 0)
            total_cost += int(r.get("cost", 0) or 0)
            total_wins += int(r.get("wins", 0) or 0)
            total_earned += int(r.get("earned", 0) or 0)
            for name, val in (r.get("prizes") or {}).items():
                if isinstance(val, dict):
                    # 新结构 {type, count, total, value}
                    ptype = val.get("type", "unknown")
                    cnt = int(val.get("count", 0) or 0)
                    total = int(val.get("total", 0) or 0)
                    value = int(val.get("value", 0) or 0)
                else:
                    # 旧结构 {name: count}，重新解析类型和单次值
                    cnt = int(val or 0)
                    ptype, _, value = self._parse_prize(name)
                    total = cnt * value
                entry = prize_detail.get(name)
                if not isinstance(entry, dict):
                    entry = {"type": ptype, "count": 0, "total": 0, "value": value}
                entry["count"] = int(entry.get("count", 0) or 0) + cnt
                entry["total"] = int(entry.get("total", 0) or 0) + total
                entry["type"] = ptype
                entry["value"] = value
                prize_detail[name] = entry

        stats["total_count"] = total_count
        stats["total_cost"] = total_cost
        stats["total_wins"] = total_wins
        stats["total_earned"] = total_earned
        stats["prize_detail"] = prize_detail
        stats["total_pnl"] = total_earned - total_cost
        totals = data.get("totals")
        if isinstance(totals, dict):
            for key in ("count", "cost", "wins", "earned"):
                stats["total_" + key] = self._safe_int(totals.get(key))
            stats["total_pnl"] = stats["total_earned"] - stats["total_cost"]
            stats["prize_detail"] = self._safe_prizes(totals.get("prizes", {}))
        data["stats"] = stats
        return data

    def _save_round_stats(
        self, round_stats: dict, final_balance: int, stop_reason: str = ""
    ):
        """
        保存本轮统计到累计数据
        """
        if getattr(self, "_journal_round_id", None):
            self._finish_journal_round(final_balance, stop_reason)
            return
        data = self._load_data()
        history = data.get("history", [])

        # 累计账本必须在截断轮次记录之前读取并增量累加，
        # 否则超出 200 轮后总量会随记录一起丢失。
        totals = self._ensure_totals(data)
        totals["rounds"] += 1
        totals["count"] += int(round_stats["count"])
        totals["cost"] += int(round_stats["cost"])
        totals["earned"] += int(round_stats.get("earned", 0))
        totals["wins"] += int(round_stats["wins"])
        self._merge_prize_detail(totals["prizes"], round_stats.get("prize_detail"))
        data["totals"] = totals

        # 保存轮次记录（最多 50 轮）
        data["round_count"] = data.get("round_count", 0) + 1
        round_number = data["round_count"]
        round_time = (
            datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        )
        pnl = round_stats.get("earned", 0) - round_stats["cost"]
        round_records = data.get("round_records", [])
        round_records.append(
            {
                "number": round_number,
                "time": round_time,
                "count": round_stats["count"],
                "cost": round_stats["cost"],
                "earned": round_stats.get("earned", 0),
                "pnl": pnl,
                "balance": final_balance,
                "stop_reason": stop_reason,
                "wins": round_stats["wins"],
                "prizes": round_stats.get("prize_detail", {}),
                "vip_hits": round_stats.get("vip_hits", 0),
                "invite_hits": round_stats.get("invite_hits", 0),
                "vip_converted_earned": round_stats.get("vip_converted_earned", 0),
                "big_beans_earned": round_stats.get("big_beans_earned", 0),
            }
        )
        round_records = round_records[-self._log_lines :]
        data["round_records"] = round_records

        # 合并历史（保留最近 200 条）
        history.extend(round_stats.get("history", []))
        history = history[-self._log_lines :]
        data["history"] = history

        # 统一按 round_records 重建总账，避免旧版本污染/重复累加
        data = self._rebuild_stats_from_round_records(data)
        stats = data.get("stats", {})
        stats["last_balance"] = final_balance
        stats["last_balance_time"] = round_time
        stats["round"] = {
            "count": round_stats["count"],
            "cost": round_stats["cost"],
            "earned": round_stats.get("earned", 0),
            "pnl": pnl,
            "wins": round_stats["wins"],
            "time": round_time,
        }
        data["stats"] = stats

        self._save_data(data)

    def _update_stats_field(self, key: str, value):
        """
        更新统计字段
        """
        data = self._load_data()
        stats = data.get("stats", {})
        if not isinstance(stats, dict):
            stats = {}
        stats[key] = value
        if key == "last_balance":
            stats["last_balance_time"] = (
                datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            )
        data["stats"] = stats
        self._save_data(data)

    # ======================== 通知 ========================

    def _format_notification(self, title: str, body: str) -> str:
        """统一通知格式：紧凑时间行 + 正文；标题由 post_message title 承载。"""
        lines = [_notice_time()]
        body = (body or "").strip()
        if body:
            lines.extend(body.splitlines())
        return "\n".join(lines)

    def _send_jackpot_notification(
        self, prize_text: str, draw_count: int, balance: int | None
    ) -> None:
        """正文前四行固定为时间、奖品、抽数、余额，由调用方隔离通知异常。"""
        if not self._notify:
            return

        prize = " ".join(prize_text.split())
        base = f"{prize} ×1"
        prize_line = f"🏆 {base}"
        if _notice_len(prize_line) > NOTICE_WIDTH:
            compact = f"🏆{base.replace(' ', '')}"
            if _notice_len(compact) <= NOTICE_WIDTH:
                prize_line = compact
            else:
                room = max(1, NOTICE_WIDTH - _notice_len("🏆 ") - _notice_len("×1"))
                prize_line = f"🏆 {_notice_fit(prize, room)}×1"
        if self._gambler_mode:
            action = "🎲 赌徒模式·继续"
        elif self._grand_stop:
            action = "🛑 已按设置停止"
        else:
            action = "🎲 未止损·继续"
        balance_text = f"{balance:,}" if balance is not None else "获取失败"
        self.post_message(
            mtype=MessageType.Plugin,
            title="🎊 HHCLUB·命中大奖",
            text="\n".join(
                [
                    _notice_time(),
                    prize_line,
                    _notice_single("🎲", "已抽", f"{draw_count} 次"),
                    _notice_single("💰", "余额", balance_text, "憨豆"),
                    "",
                    action,
                ]
            ),
        )

    def _send_notification(self, message: str, title: str = "🎡 HHCLUB·通知"):
        """
        通过 MoviePilot 通知系统发送消息（Telegram/微信/飞书等）
        """
        if not self._notify:
            return

        try:
            self.post_message(
                mtype=MessageType.Plugin,
                title=title,
                text=message,
            )
        except Exception:
            logger.exception("发送通知失败")

    def _send_status_report(
        self, total_draw: int, segment_prizes: dict, interval: int
    ) -> None:
        """
        每 N 抽发送一次运行状态播报（含当前区间中奖明细）
        """
        if not self._notify:
            return

        group_defs = [
            ("beans", "🫘", "憨豆"),
            ("upload", "📤", "上传量"),
            ("rainbow", "🌈", "彩虹ID"),
            ("makeup", "✅", "补签卡"),
            ("rename_card", "📛", "改名卡"),
            ("invite", "📧", "邀请"),
            ("vip", "👑", "VIP"),
            ("big_beans", "🫘", "大额憨豆"),
        ]
        group_counts = {k: 0 for k, _, _ in group_defs}
        for e in (segment_prizes or {}).values():
            if not isinstance(e, dict):
                continue
            ptype = e.get("type", "")
            key = ptype if ptype in group_counts else "beans"
            group_counts[key] += int(e.get("count", 0) or 0)

        lines = [
            _notice_time(),
            *_notice_field("🎲", "已抽", f"{total_draw:,} 次"),
            f"🎁 最近 {interval} 抽",
        ]
        total_wins = 0
        for key, icon, label in group_defs:
            cnt = group_counts[key]
            if cnt <= 0:
                continue
            total_wins += cnt
            lines.append(_notice_group(icon, label, cnt))
        if total_wins == 0:
            lines.append("• 暂无奖品")
        self._send_notification("\n".join(lines), "🎡 HHCLUB·运行播报")

    def _build_summary(
        self,
        round_stats: dict,
        final_balance: int,
        stop_reason: str,
    ) -> str:
        """
        构建抽奖结束汇总消息
        """
        pnl = round_stats.get("earned", 0) - round_stats.get("cost", 0)
        count = round_stats["count"]
        icon = "🟢" if pnl > 0 else ("⚪" if pnl == 0 else "🔴")
        signed = f"{pnl:+,}" if pnl else "0"
        lines = [
            *_notice_field("🎲", "抽完", f"{count:,} 次"),
            *_notice_field("💸", "消耗", f"{round_stats['cost']:,} 憨豆"),
            *_notice_field("🫘", "余额", f"{final_balance:,} 憨豆"),
            *_notice_field(icon, "盈亏", f"{signed} 憨豆"),
        ]
        if stop_reason:
            lines.append(f"⏹️ {_notice_reason(stop_reason)}")

        prize_detail = round_stats.get("prize_detail", {})
        lines.append("🎁 收获")
        if prize_detail:

            def _count_of(v) -> int:
                return (
                    int(v.get("count", 0) or 0) if isinstance(v, dict) else int(v or 0)
                )

            for name, val in sorted(
                prize_detail.items(), key=lambda x: -_count_of(x[1])
            ):
                lines.append(_notice_item(name, _count_of(val)))
        else:
            lines.append("• 暂无奖品")
        return "\n".join(lines).strip()

    def _build_overview_summary(self, round_stats: dict, final_balance: int) -> str:
        """
        构建今日与累计汇总消息
        """
        data = self._load_data()
        stats = data.get("stats", {})
        round_records = data.get("round_records", [])

        today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        today_records = [
            r for r in round_records if str(r.get("time") or "")[:10] == today
        ]
        today_pnl = 0
        today_cost = 0
        today_count = 0
        for r in today_records:
            today_pnl += r.get("pnl", 0)
            today_cost += r.get("cost", 0)
            today_count += r.get("count", 0)

        total_count = stats.get("total_count", 0)
        total_cost = stats.get("total_cost", 0)
        total_wins = stats.get("total_wins", 0)
        total_earned = stats.get("total_earned", 0)
        total_pnl = total_earned - total_cost

        lines = [
            "📅 今日",
            *_notice_field("🗓️", "轮次", f"{len(today_records):,}"),
            *_notice_field("🎲", "抽数", f"{today_count:,}"),
            *_notice_field("💸", "投入", f"{today_cost:,} 憨豆"),
            *_notice_field(
                "🟢" if today_pnl >= 0 else "🔴", "盈亏", f"{today_pnl:+,} 憨豆"
            ),
            "📚 累计",
            *_notice_field("🗓️", "轮次", f"{len(round_records):,}"),
            *_notice_field("🎲", "抽数", f"{total_count:,}"),
            *_notice_field("💸", "投入", f"{total_cost:,} 憨豆"),
            *_notice_field(
                "🟢" if total_pnl >= 0 else "🔴", "盈亏", f"{total_pnl:+,} 憨豆"
            ),
            *_notice_field("🏆", "中奖", f"{total_wins:,}"),
            *_notice_field("🫘", "余额", f"{final_balance:,} 憨豆"),
        ]
        return "\n".join(lines).strip()

    def _safe_int(self, value: Any, default: int = 0) -> int:
        """将旧记录中的数值安全归一化为整数。"""
        if value is None or isinstance(value, bool):
            return default
        try:
            return int(float(str(value).replace(",", "").strip()))
        except (TypeError, ValueError, OverflowError):
            return default

    def _safe_prizes(self, prizes: Any) -> dict[str, dict]:
        """按固定字段投影单轮奖品，避免把原始记录扩散到工作台。"""
        if not isinstance(prizes, dict):
            return {}
        result = {}
        for raw_name, raw_value in prizes.items():
            name = str(raw_name)
            if isinstance(raw_value, dict):
                ptype = str(raw_value.get("type") or "unknown")
                count = max(0, self._safe_int(raw_value.get("count")))
                total = max(0, self._safe_int(raw_value.get("total")))
                value = max(0, self._safe_int(raw_value.get("value")))
            else:
                count = max(0, self._safe_int(raw_value))
                ptype, _, value = self._parse_prize(name)
                total = count * max(0, value)
            result[name] = {
                "type": ptype,
                "count": count,
                "total": total,
                "value": value,
            }
        return result

    def _safe_text(self, value: Any) -> str:
        """剔除记录文本中常见的凭据型键值，避免透传敏感信息。"""
        text = str(value or "")
        text = re.sub(
            r"(?i)\b(cookie|authorization|token|password|passwd|credential)(\s*[:=]\s*)[^\s,;]+",
            r"\1\2[redacted]",
            text,
        )
        return re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [redacted]", text)

    def _safe_record(self, record: dict) -> dict:
        """投影一轮记录的公开字段，明确排除 Cookie、请求和内部字段。"""
        fields = (
            "number",
            "time",
            "count",
            "cost",
            "earned",
            "pnl",
            "balance",
            "stop_reason",
            "wins",
            "vip_hits",
            "invite_hits",
            "vip_converted_earned",
            "big_beans_earned",
        )
        result: dict[str, Any] = {}
        for field in fields:
            if field not in record:
                continue
            if field == "time":
                result[field] = str(record.get(field) or "")
            elif field == "stop_reason":
                result[field] = self._safe_text(record.get(field))
            else:
                result[field] = self._safe_int(record.get(field))
        if "pnl" not in result:
            result["pnl"] = result.get("earned", 0) - result.get("cost", 0)
        result["prizes"] = self._safe_prizes(record.get("prizes"))
        return result

    def _summary_for_records(self, records: list[dict]) -> dict:
        """使用保留轮次记录计算工作台统一 Summary。"""
        count = sum(self._safe_int(item.get("count")) for item in records)
        cost = sum(self._safe_int(item.get("cost")) for item in records)
        earned = sum(self._safe_int(item.get("earned")) for item in records)
        wins = sum(self._safe_int(item.get("wins")) for item in records)
        return {
            "rounds": len(records),
            "count": count,
            "cost": cost,
            "earned": earned,
            "pnl": earned - cost,
            "wins": wins,
        }

    def _merge_prize_detail(self, target: dict, prizes: Any) -> None:
        """
        把一轮或一份奖品明细并入累计奖品表，兼容新旧两种记录结构。
        """
        if not isinstance(prizes, dict):
            return
        for name, value in prizes.items():
            if isinstance(value, dict):
                ptype = str(value.get("type") or "unknown")
                count = self._safe_int(value.get("count"))
                total = self._safe_int(value.get("total"))
                unit = self._safe_int(value.get("value"))
            else:
                count = self._safe_int(value)
                ptype, _, unit = self._parse_prize(name)
                total = count * unit
            entry = target.get(name)
            if not isinstance(entry, dict):
                entry = {"type": ptype, "count": 0, "total": 0, "value": unit}
            entry["count"] = self._safe_int(entry.get("count")) + count
            entry["total"] = self._safe_int(entry.get("total")) + total
            entry["type"] = ptype
            entry["value"] = unit
            target[name] = entry

    def _totals_from_round_records(self, records: list[dict]) -> dict:
        """
        用现有轮次记录推导累计账本；仅用于首次迁移，之后只做增量累加。
        """
        totals: dict[str, Any] = {
            "rounds": 0,
            "count": 0,
            "cost": 0,
            "earned": 0,
            "wins": 0,
            "prizes": {},
            "initialized_from_records": True,
        }
        for record in records:
            if not isinstance(record, dict):
                continue
            totals["rounds"] += 1
            totals["count"] += self._safe_int(record.get("count"))
            totals["cost"] += self._safe_int(record.get("cost"))
            totals["earned"] += self._safe_int(record.get("earned"))
            totals["wins"] += self._safe_int(record.get("wins"))
            self._merge_prize_detail(totals["prizes"], record.get("prizes"))
        return totals

    def _ensure_totals(self, data: dict) -> dict:
        """
        读取独立累计账本。

        轮次记录只有最近 200 条，`stats` 又按这些记录重建，因此不能拿它当全量。
        这里维护只增不减的 totals；首次读取时按现存记录迁移一次。
        """
        totals = data.get("totals")
        if isinstance(totals, dict):
            prizes = totals.get("prizes")
            return {
                "rounds": self._safe_int(totals.get("rounds")),
                "count": self._safe_int(totals.get("count")),
                "cost": self._safe_int(totals.get("cost")),
                "earned": self._safe_int(totals.get("earned")),
                "wins": self._safe_int(totals.get("wins")),
                "prizes": prizes if isinstance(prizes, dict) else {},
                "initialized_from_records": bool(
                    totals.get("initialized_from_records", False)
                ),
            }

        records = data.get("round_records")
        return self._totals_from_round_records(
            records if isinstance(records, list) else []
        )

    def _summary_for_totals(self, totals: dict) -> dict:
        """把累计账本转换为工作台 Summary。"""
        cost = self._safe_int(totals.get("cost"))
        earned = self._safe_int(totals.get("earned"))
        return {
            "rounds": self._safe_int(totals.get("rounds")),
            "count": self._safe_int(totals.get("count")),
            "cost": cost,
            "earned": earned,
            "pnl": earned - cost,
            "wins": self._safe_int(totals.get("wins")),
        }

    def _next_run(self) -> str | None:
        """只用本地 Cron 配置计算下次执行时间，不读取站点。"""
        if not self._enabled or (self._cookie_source != "site" and not self._cookie):
            return None
        try:
            trigger = CronTrigger.from_crontab(self._cron)
            value = trigger.get_next_fire_time(
                None, datetime.now(timezone.utc).astimezone()
            )
            return value.isoformat() if value is not None else None
        except (AttributeError, TypeError, ValueError):
            return None

    def _build_workbench_snapshot(self) -> dict:
        """构建工作台快照；读取路径严格限于本地插件数据。"""
        data_error = None
        try:
            data = self._load_data()
        except Exception:
            logger.exception("读取抽奖工作台数据失败")
            data = {}
            data_error = "读取抽奖数据失败"
        if not isinstance(data, dict):
            data = {}
            data_error = "抽奖数据格式无效"
        data_error = data_error or getattr(self, "_last_data_error", None)

        raw_records = data.get("round_records", [])
        if not isinstance(raw_records, list):
            raw_records = []
            data_error = data_error or "抽奖记录格式无效"
        retained_raw = [item for item in raw_records if isinstance(item, dict)][-200:]
        retained = [self._safe_record(item) for item in retained_raw]
        newest = list(reversed(retained))
        today_key = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        today_records = [
            item
            for item in retained_raw
            if str(item.get("time") or "")[:10] == today_key
        ]

        daily_map: dict[str, dict[str, Any]] = {}
        prize_map: dict[str, dict[str, Any]] = {}
        for raw, safe in zip(retained_raw, retained):
            date = str(raw.get("time") or "")[:10]
            if date:
                row = daily_map.setdefault(
                    date, {"date": date, "count": 0, "cost": 0, "earned": 0, "pnl": 0}
                )
                row["count"] += safe.get("count", 0)
                row["cost"] += safe.get("cost", 0)
                row["earned"] += safe.get("earned", 0)
                row["pnl"] = row["earned"] - row["cost"]
            for name, prize in safe.get("prizes", {}).items():
                current = prize_map.setdefault(
                    name,
                    {
                        "name": name,
                        "type": prize["type"],
                        "count": 0,
                        "total": 0,
                        "value": prize["value"],
                    },
                )
                current["type"] = prize["type"]
                current["count"] += prize["count"]
                current["total"] += prize["total"]
                current["value"] = prize["value"]

        stats = data.get("stats", {})
        if not isinstance(stats, dict):
            stats = {}
        latest = retained[-1] if retained else {}
        raw_balance = stats.get("last_balance", latest.get("balance"))
        balance_value = None
        if raw_balance is not None:
            try:
                balance_value = self._safe_int(raw_balance)
            except (TypeError, ValueError):
                balance_value = None
        balance_time = stats.get("last_balance_time")
        if not balance_time:
            balance_time = latest.get("time") or (
                stats.get("round", {}).get("time")
                if isinstance(stats.get("round"), dict)
                else None
            )
        balance_time = str(balance_time or "") or None

        with self._submit_lock:
            state = self._state_locked()
            running = bool(self._running)
            pending = bool(self._pending_start or self._queued_start)
            state_error = self._state_error
        error = data_error or state_error
        totals = self._ensure_totals(data)
        return {
            "state": state,
            "running": running,
            "pending": pending,
            "error": error,
            "balance": {"value": balance_value, "time": balance_time},
            "today": self._summary_for_records(today_records),
            "retained": self._summary_for_records(retained_raw),
            "total": self._summary_for_totals(totals),
            "daily": [daily_map[key] for key in sorted(daily_map)],
            "prizes": sorted(
                prize_map.values(), key=lambda item: (-item["count"], item["name"])
            ),
            "records": newest,
            "scope": {
                "limit": 200,
                "rounds": len(newest),
                "from": newest[-1].get("time") if newest else None,
                "to": newest[0].get("time") if newest else None,
            },
            "next_run": self._next_run(),
        }

    def _api_run_lottery(self) -> dict:
        """API: 立即运行抽奖，保留旧接口响应形状。"""
        if not self._cookie and self._cookie_source != "site":
            return {"success": False, "message": "未配置 Cookie（且未选择站点管理）"}
        ok, message = self._start_worker(source="API")
        return {"success": ok, "message": message}

    def _api_stop_lottery(self) -> dict:
        """API: 请求停止当前任务，保留停止请求而不提前清除 running。"""
        with self._submit_lock:
            active = self._activity_locked() or self._queued_start
            if not active:
                return {"success": False, "message": "当前没有运行中的抽奖"}
            self._stop_requested = bool(self._running or self._pending_start)
            self._notify_on_stop = self._stop_requested
            self._queued_start = False
            self._queued_generation = None
            self._generation += 1
            self._config_seq += 1
            logger.info(
                "🛑 收到手动停止请求，generation=%s，配置序号=%s",
                self._generation,
                self._config_seq,
            )
        return {"success": True, "message": "已请求停止抽奖"}

    def _api_workbench(self) -> dict:
        """Bearer GET /workbench：返回严格的本地工作台快照。"""
        return self._build_workbench_snapshot()

    def _api_workbench_start(self) -> dict:
        """Bearer POST /workbench/start：排队一次后台抽奖。"""
        if not self._cookie and self._cookie_source != "site":
            return {"success": False, "message": "未配置 Cookie（且未选择站点管理）"}
        ok, message = self._start_worker(source="工作台")
        return {"success": ok, "message": message}

    def _api_workbench_stop(self) -> dict:
        """Bearer POST /workbench/stop：请求停止并保持 stopping 状态直到线程退出。"""
        return self._api_stop_lottery()

    def _api_get_stats(self) -> dict:
        """API: 获取统计信息。"""
        data = self._load_data()
        return {
            "success": True,
            "data": data,
        }

    def stop_service(self):
        """封闭本实例入口，有界等待全部 worker 收尾，未收敛返回 False。"""
        self._service_stopping = True
        deadline = time.monotonic() + self.STOP_TIMEOUT
        if not self._submit_lock.acquire(timeout=self.STOP_TIMEOUT):
            logger.warning("HHCLUB 停服等待任务锁超时，保留旧实例以便重试")
            return False
        try:
            self._api_stop_lottery()
            # _finish_worker 会提前清空主句柄，仍在退出的线程也必须等待。
            workers = tuple(self._workers)
        finally:
            self._submit_lock.release()

        for worker in workers:
            if worker is threading.current_thread():
                logger.warning("HHCLUB 工作线程不能等待自身退出，保留旧实例以便重试")
                return False
            worker.join(max(0, deadline - time.monotonic()))
            if worker.is_alive():
                logger.warning("HHCLUB 停服等待任务收尾超时，保留旧实例以便重试")
                return False

        if not self._submit_lock.acquire(timeout=max(0, deadline - time.monotonic())):
            logger.warning("HHCLUB 停服确认任务状态超时，保留旧实例以便重试")
            return False
        try:
            self._workers.difference_update(workers)
            if self._activity_locked():
                return False
        finally:
            self._submit_lock.release()
        return None
