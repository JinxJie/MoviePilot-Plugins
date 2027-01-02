"""Site Insights — MoviePilot V3."""

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote, urljoin, urlsplit

from app.api.dependencies.auth import get_current_active_superuser
from app.db.oper.site import SiteOper
from app.schemas.types import EventType, MessageType
from app.sdk.config import settings
from app.sdk.events import eventmanager
from app.sdk.logging import logger
from app.sdk.network import SitesHelper
from app.sdk.plugin import ModuleManager
from app.sdk.scheduler import update_plugin_job
from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, Query
from sqlalchemy.exc import SQLAlchemyError

from . import tnode
from .anniversary import notice_lines as anniversary_lines
from .anniversary import upcoming as upcoming_anniversaries
from .api_sites import is_api_only_domain, read_api_user
from .attendance import Attendance, AttendanceChecks
from .clock import checked_on, plugin_now
from .dashboard import build_elements as build_dashboard_elements
from .diagnostics import (
    build_diagnosis_message,
    check_network_connectivity,
    check_system_modules,
)
from .levels import (
    CACHE_VERSION,
    LevelEntry,
    LevelInfo,
    cache_fresh,
    has_level_thresholds,
    latest_account,
    level_progress,
    match_current,
    preset_level_order,
    preset_levels,
    read_level_profile,
    read_level_rules,
    read_profile_stats,
)
from .limit_rules import parse_limit_quotes
from .monitor import (
    MONITOR_DEFAULT_INTERVAL_HOURS,
    MONITOR_RETRY_SECONDS,
    MonitorError,
    MonitorMeta,
    MonitorRefresh,
    MonitorSnapshot,
    build_index,
    build_name_index,
    fetch_snapshot,
    host_from_url,
    load_snapshot,
    match_site,
    save_snapshot,
    snapshot_due,
)
from .notifications import (
    message_notice_kwargs,
    notice_type_kwargs,
    notification_types,
)
from .official import Official, read_official, read_with_reason
from .policy import RULE_REFRESH_WEEKDAY, RuleCache, assess, save_profile
from .redaction import redact_sensitive_text
from .reports import (
    alert_kinds_for,
    alert_lines,
    previous,
    report_title,
    retention_notice,
    split_message,
    zero_notice,
)
from .reports import report as report
from .reports import traffic as traffic
from .retention import (
    LimitRuleEntry,
    LimitRuleFields,
    LimitRuleRefreshRequest,
    LimitRules,
    ProfileInfo,
    ProfileRefresh,
    ProfileRefreshRequest,
    RefreshRequest,
    RefreshStatus,
    Rule,
    RuleRefreshRequest,
    Saved,
    fingerprint,
    suggestion,
)
from .retention_profile import (
    MESSAGE_DYNAMIC,
    MESSAGE_LOGGED_OUT,
    MESSAGE_MISMATCH,
    MESSAGE_NO_ACCOUNT,
    MESSAGE_NO_COOKIE,
    MESSAGE_NO_DATE,
    MESSAGE_NOT_SECURE,
    MESSAGE_OK,
    MESSAGE_UNAVAILABLE,
    ProfileResult,
    read_last_login,
)
from .signin import (
    RANDOM_SCHEDULE_KEY,
    SigninHistory,
    SigninRunRequest,
    SigninStatus,
    build_history,
)
from .signin import (
    execute as execute_signin,
)
from .signin import (
    random_schedule as signin_random_schedule,
)
from .signin import (
    status_of as signin_status_of,
)
from .site_requests import site_slot
from .site_routes import adapter_fingerprint, adapter_signature
from .statistics import (
    CronCheck,
    Directory,
    Identities,
    Identity,
    Preferences,
    Site,
    Snapshot,
    collect,
    collect_site,
    entries,
    homepage,
    stored_icon,
    viewer,
)

# SDK 的公开入口动态加载类，静态检查时使用同一个类的定义。
if TYPE_CHECKING:
    from app.sdk.plugin.base import _PluginBase
else:
    from app.sdk.plugin import _PluginBase


Admin = Annotated[Any, Depends(get_current_active_superuser)]

# 自动打开刷新节流窗口（秒）与刷新并发数。
REFRESH_WORKERS = 12
LEVEL_INFO_TTL_HOURS = 24
PROFILE_REFRESH_MINUTES = 60
HOST_RETRY_MINUTES = 360
HOST_REFRESH_TIMEOUT = 15
HOST_REFRESH_MAX_INFLIGHT = REFRESH_WORKERS
# 宿主用户数据缺失注册时间时，插件侧补读结果的有效期与失败重试间隔。
JOIN_TIME_TTL = timedelta(days=7)
JOIN_TIME_RETRY = timedelta(minutes=30)
# 前端支持的周期；长周期快照缓存只保留这些周期并限制条目数。
SNAPSHOT_PERIODS = (1, 7, 30, 365)
SNAPSHOT_EXTRA_LIMIT = 4
SNAPSHOT_WAIT_SECONDS = 120.0
# 个人中心「发布数 / 邮箱 / 每小时魔力」解析缓存有效期与失败重试间隔。
PROFILE_STATS_TTL = timedelta(hours=24)
PROFILE_STATS_FAIL = timedelta(minutes=30)
PROFILE_STATS_LIMIT = 12
# 缓存结构或解析口径变化时递增，旧缓存条目会在下次刷新时自动重读。
PROFILE_STATS_VERSION = 8
# 宿主用户数据偶发把流量等数值误填进用户名，汇总身份时排除这类非账号名。
_IDENTITY_REJECT = re.compile(
    r"^(?:\d[\d.,]*\s*(?:[KMGTPE]i?B|B)|\d[\d.,]*)$", re.IGNORECASE
)
# 个人中心读取失败（或动态渲染无数据）时缩短缓存时间以便尽快重试；成功读取（含无日期）按 24 小时缓存。
_PROFILE_FAIL_MESSAGES = (
    MESSAGE_LOGGED_OUT,
    MESSAGE_NO_COOKIE,
    MESSAGE_NOT_SECURE,
    MESSAGE_UNAVAILABLE,
    MESSAGE_MISMATCH,
    MESSAGE_NO_ACCOUNT,
    MESSAGE_DYNAMIC,
)


def _low_privacy_link(host_site: Any, engine: str, uid: str, username: str) -> str:
    """按站点实际架构生成低隐私个人主页链接；信息不足时返回空串。"""
    base = homepage(getattr(host_site, "url", "") or "")
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return ""
    host = (urlsplit(base).hostname or "").lower().removeprefix("www.")
    uid = str(uid or "").strip()
    name = str(username or "").strip()
    if host.endswith("m-team.cc"):
        return urljoin(base, f"profile/detail?uid={quote(uid)}") if uid else ""
    if host.endswith("zhuque.in"):
        return urljoin(base, f"user/info/{quote(uid)}") if uid else ""
    if engine == "unit3d" or host.endswith("colapt.com"):
        target = name or uid
        return urljoin(base, f"users/{quote(target)}") if target else ""
    if engine == "gazelle_json":
        return urljoin(base, f"user.php?id={quote(uid)}") if uid else ""
    return urljoin(base, f"userdetails.php?id={quote(uid)}") if uid else ""


class SiteInsights(_PluginBase):
    plugin_name = "站点数仓"
    plugin_desc = (
        "PT 站点数据工作台：流量趋势、贡献排行、占比环图与限速规则，站点监护和站庆倒计时，"
        "等级保号、自动签到、定期报告与仪表盘。"
    )
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/siteinsights.png?h=6264376a"
    plugin_version = "3.2.3"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "siteinsights_"
    plugin_order = 0
    auth_level = 2

    def init_plugin(self, config: dict[str, Any] | None = None) -> None:
        self._stopped = True
        self._host_lock = getattr(self, "_host_lock", Lock())
        self._host_inflight = getattr(self, "_host_inflight", {})
        with self._host_lock:
            for cancel in self._host_inflight.values():
                cancel.set()
        raw_config = dict(config or {})
        old_cancel = getattr(self, "_signin_cancel", None)
        if old_cancel is not None:
            old_cancel.set()
        keyword = raw_config.get("signin_retry_keyword")
        if isinstance(keyword, str) and keyword.strip():
            try:
                re.compile(keyword)
            except re.error as error:
                logger.warning(
                    f"{self.plugin_name}：签到重试关键词无效，已忽略：{error}"
                )
                raw_config["signin_retry_keyword"] = ""
        self._snapshot_lock = getattr(self, "_snapshot_lock", Lock())
        self._snapshot_inflight = getattr(self, "_snapshot_inflight", {})
        # 配置、代次、缓存与代次标记在同一把锁下切换，避免快照请求跨过配置重载。
        with self._snapshot_lock:
            self._cfg = Preferences.model_validate(raw_config)
            self._generation = getattr(self, "_generation", 0) + 1
            self._snapshot_cache: dict[str, Any] | None = None
            self._snapshot_build: tuple[int, Event] | None = None
            self._snapshot_epoch = getattr(self, "_snapshot_epoch", 0) + 1
            self._lock = Lock()
            self._join_time_lock = getattr(self, "_join_time_lock", Lock())
            self._retention_lock = getattr(self, "_retention_lock", Lock())
            self._notice_lock = getattr(self, "_notice_lock", Lock())
            self._refresh_lock = getattr(self, "_refresh_lock", Lock())
            self._monitor_lock = getattr(self, "_monitor_lock", Lock())
            self._monitor_fetch_lock = getattr(self, "_monitor_fetch_lock", Lock())
            self._monitor_loaded = False
            self._monitor_warning = ""
            self._monitor_matched = 0
            self._monitor_attempt_at = getattr(self, "_monitor_attempt_at", 0.0)
            self._diagnose_lock = getattr(self, "_diagnose_lock", Lock())
            self._signin_lock = getattr(self, "_signin_lock", Lock())
            self._signin_cancel = Event()
            self._signin_state = SigninStatus()
            self._refresh_state = RefreshStatus()
            self._reading_rules: set[str] = set()
            self._checks = getattr(self, "_checks", AttendanceChecks())
            self._profile_cache: dict[
                str, tuple[tuple[str, str, str], float, ProfileInfo]
            ] = getattr(self, "_profile_cache", {})
            self._stopped = False

    def get_state(self) -> bool:
        return not getattr(self, "_stopped", True) and (
            self._cfg.enabled
            or self._cfg.retention
            or self._cfg.signin_enabled
            or self._cfg.diagnose_enabled
            or self._cfg.anniversary_notify
        )

    @staticmethod
    def get_notification_types() -> list[Any]:
        """Declare SiteInsights notification types for MoviePilot notification templates."""
        return notification_types()

    def stop_service(self) -> None:
        self._stopped = True
        signin_cancel = getattr(self, "_signin_cancel", None)
        if signin_cancel is not None:
            signin_cancel.set()
        lock = getattr(self, "_host_lock", None)
        inflight = getattr(self, "_host_inflight", None)
        if lock is None or not isinstance(inflight, dict):
            return
        with lock:
            for cancel in inflight.values():
                cancel.set()

    @staticmethod
    def get_render_mode() -> tuple[str, str]:
        return (
            ("vue", "dist/assets")
            if (Path(__file__).parent / "dist/assets/remoteEntry.js").is_file()
            else ("vuetify", "")
        )

    def get_form(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        return [], Preferences().model_dump()

    def get_page(self) -> list[dict[str, Any]]:
        return [
            {
                "component": "VAlert",
                "text": f"请安装包含 Vue 资源的{self.plugin_name}插件包。",
            }
        ]

    def get_sidebar_nav(self) -> list[dict[str, Any]]:
        return [
            {
                "nav_key": "main",
                "title": self.plugin_name,
                "icon": "mdi-chart-bar",
                "section": "start",
                "permission": "manage",
                "order": 20,
            }
        ]

    def get_dashboard_meta(self) -> list[dict[str, str]]:
        # 仅暴露一个统一仪表盘，避免宿主设置页出现多个同名“站点数仓”。
        # 沿用原 large 键，已有布局中启用的排行大卡片可无缝保留。
        return [{"key": "large", "name": self.plugin_name}]

    def get_dashboard(
        self, key: str, **kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
        return (
            {"cols": 12, "md": 12, "sm": 12},
            {"refresh": 1800, "border": False, "title": self.plugin_name},
            build_dashboard_elements(self),
        )

    def get_api(self) -> list[dict[str, Any]]:
        return [
            {
                "path": f"/{path}",
                "endpoint": endpoint,
                "methods": ["GET"],
                "auth": "bear",
                "summary": title,
                "response_model": model,
            }
            for path, endpoint, title, model in [
                ("snapshot", self.snapshot, "站点日快照", Snapshot),
                ("attendance", self.attendance, "只读核验今日签到", Attendance),
                ("profile", self.profile, "站点个人中心最近动向", ProfileInfo),
                ("level", self.level, "站点等级信息", LevelInfo),
                ("directory", self.directory, "站点统计范围", Directory),
                ("preferences", self.preferences, "统计设置", Preferences),
                ("check-cron", self.check_cron, "校验定时表达式", CronCheck),
                ("limit-rules", self.limit_rules, "站点规则自动摘录", LimitRules),
                ("monitor", self.monitor_meta, "站点监护数据状态", MonitorMeta),
                ("refresh", self.refresh_status, "站点数据刷新状态", RefreshStatus),
                ("signin/status", self.signin_status, "自动签到状态", SigninStatus),
                ("signin/history", self.signin_history, "自动签到历史", SigninHistory),
            ]
        ] + [
            {
                "path": "/refresh",
                "endpoint": self.refresh,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "刷新全部或单个站点数据",
                "response_model": RefreshStatus,
            },
            {
                "path": "/refresh-rules",
                "endpoint": self.refresh_rules,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "重新核验站点官方保号规则",
                "response_model": Saved,
            },
            {
                "path": "/limit-rules/refresh",
                "endpoint": self.refresh_limit_rules,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "刷新单站限速与安全规则摘录",
                "response_model": Saved,
            },
            {
                "path": "/refresh-login",
                "endpoint": self.refresh_login,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "读取站点个人中心最近动向/最近登录",
                "response_model": ProfileRefresh,
            },
            {
                "path": "/signin/run",
                "endpoint": self.signin_run,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即执行站点签到或模拟登录",
                "response_model": SigninStatus,
            },
            {
                "path": "/monitor/refresh",
                "endpoint": self.refresh_monitor,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即刷新站点监护数据",
                "response_model": MonitorRefresh,
            },
        ]

    def attendance(
        self,
        _: Admin,
        site_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
        refresh: bool = False,
    ) -> Attendance:
        result = Attendance(
            site_id=str(site_id),
            today=plugin_now().date().isoformat(),
        )
        if self._stopped or result.site_id in self._cfg.excluded:
            result.state, result.message = "not_configured", "站点不在统计范围内"
            return result
        try:
            site = SiteOper().get(site_id)
            if site and site.is_active and site.domain:
                with site_slot():
                    self._checks.check(
                        site, result, refresh, self._cfg.use_system_proxy
                    )
            else:
                result.state, result.message = "unreachable", "站点不可用或已停用"
        except (SQLAlchemyError, RuntimeError, AttributeError, TypeError, ValueError):
            result.state, result.message = "unreachable", "读取站点配置失败"
            return result
        return result

    def _cached_snapshot(
        self, _: Admin, cfg: Preferences, days: int
    ) -> Snapshot | None:
        cached = getattr(self, "_snapshot_cache", None)
        if not cached or cached.get("generation") != self._generation:
            return None
        if cached.get("today") != plugin_now().date().isoformat():
            return None
        snapshot = cached.get("snapshot")
        if not isinstance(snapshot, Snapshot):
            return None
        cached_days = int(cached.get("days") or 365)
        if days > cached_days:
            return None
        result = snapshot.model_copy()
        if days < cached_days:
            result.sites = [
                site.model_copy(update={"history": site.history[-days:]})
                for site in snapshot.sites
            ]
        result.profile = viewer(_, cfg)
        result.owner = viewer(_, cfg, hide_username=False)
        self._apply_profile_stats(result, cfg)
        result.revision = str(cached.get("revision") or "")
        self._apply_join_times(result, cfg)
        self._apply_monitor(result, cfg)
        return result

    def _monitor_cache_snapshot(self, cfg: Preferences) -> MonitorSnapshot | None:
        """读取内存/持久化的监护快照，仅在首次访问时读插件存储。"""
        if not cfg.monitor_enabled:
            return None
        with self._monitor_lock:
            if not self._monitor_loaded:
                self._monitor_cache = load_snapshot(self)
                self._monitor_loaded = True
            return self._monitor_cache

    def _apply_monitor(self, data: Snapshot, cfg: Preferences) -> None:
        """把缓存的监护数据匹配到快照站点，不发起网络请求。"""
        if not cfg.monitor_enabled:
            data.monitor = MonitorMeta(enabled=False, source_url=cfg.monitor_url)
            for site in data.sites:
                site.monitor = None
            return
        snapshot = self._monitor_cache_snapshot(cfg)
        if snapshot is None:
            data.monitor = MonitorMeta(
                enabled=True,
                source_url=cfg.monitor_url,
                warning=self._monitor_warning or "尚未获取站点监护数据",
            )
            for site in data.sites:
                site.monitor = None
            self._kick_monitor_refresh(cfg, self._generation)
            return
        index = build_index(snapshot.sites)
        by_name = build_name_index(snapshot.sites)
        matched = 0
        for site in data.sites:
            host = str(getattr(site, "_domain", "") or "") or host_from_url(site.url)
            record = match_site(host, site.name, index, by_name)
            site.monitor = record
            if record is not None:
                matched += 1
        self._monitor_matched = matched
        data.monitor = MonitorMeta(
            enabled=True,
            source_url=snapshot.source_url,
            fetched_at=snapshot.fetched_at,
            total=len(snapshot.sites),
            matched=matched,
            warning=self._monitor_warning,
        )
        if snapshot_due(snapshot, cfg.monitor_interval_hours, plugin_now()):
            self._kick_monitor_refresh(cfg, self._generation)

    def _kick_monitor_refresh(
        self, cfg: Preferences, generation: int | None = None
    ) -> None:
        """后台异步刷新监护数据；失败后的重试受最小间隔限制。"""
        if getattr(self, "_stopped", True) or not cfg.monitor_enabled:
            return
        if not self.get_state():
            return
        if generation is not None and generation != self._generation:
            return
        now = monotonic()
        if now - getattr(self, "_monitor_attempt_at", 0.0) < MONITOR_RETRY_SECONDS:
            return
        self._monitor_attempt_at = now
        Thread(
            target=self._run_monitor_refresh,
            args=(cfg, self._generation, False),
            daemon=True,
            name="siteinsights-monitor",
        ).start()

    def _run_monitor_refresh(
        self, cfg: Preferences, generation: int, manual: bool = False
    ) -> tuple[MonitorSnapshot | None, str]:
        """抓取并缓存监护数据；手动刷新等待前一次抓取，后台刷新冲突时直接跳过。"""
        if getattr(self, "_stopped", True) or generation != self._generation:
            return None, "插件已停止或配置已变更。"
        if not self._monitor_fetch_lock.acquire(blocking=manual):
            return self._monitor_cache_snapshot(cfg), "监护数据正在刷新中，请稍候。"
        try:
            if getattr(self, "_stopped", True) or generation != self._generation:
                return None, "插件已停止或配置已变更。"
            try:
                snapshot = fetch_snapshot(cfg.monitor_url, cfg.use_system_proxy)
            except MonitorError as error:
                warning = f"监护数据刷新失败：{error}"
                with self._monitor_lock:
                    self._monitor_warning = warning
                logger.warning(f"{self.plugin_name}：{warning}")
                return (
                    self._monitor_cache_snapshot(cfg),
                    warning,
                )
            except Exception as error:  # noqa: BLE001 - 不向界面暴露异常原文
                warning = "监护数据刷新失败"
                with self._monitor_lock:
                    self._monitor_warning = warning
                logger.warning(
                    f"{self.plugin_name}：监护数据刷新异常：{type(error).__name__}"
                )
                return self._monitor_cache_snapshot(cfg), warning
            with self._monitor_lock:
                self._monitor_cache = snapshot
                self._monitor_loaded = True
                self._monitor_warning = ""
                try:
                    save_snapshot(self, snapshot)
                except (
                    SQLAlchemyError,
                    RuntimeError,
                    AttributeError,
                    TypeError,
                    ValueError,
                ):
                    logger.warning(f"{self.plugin_name}：监护数据缓存写入失败")
            return snapshot, f"已更新站点监护数据：解析 {len(snapshot.sites)} 站"
        finally:
            self._monitor_fetch_lock.release()

    def _monitor_services(self) -> list[dict[str, Any]]:
        cfg = self._cfg
        if not self.get_state() or not cfg.monitor_enabled:
            return []
        hours = max(
            1, int(cfg.monitor_interval_hours or MONITOR_DEFAULT_INTERVAL_HOURS)
        )
        return [
            {
                "id": f"{self.__class__.__name__}.monitor",
                "name": f"{self.plugin_name} · 站点监护数据刷新",
                "trigger": "interval",
                "func": self._scheduled_monitor,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {"hours": hours, "coalesce": True, "max_instances": 1},
            }
        ]

    def _scheduled_monitor(self, generation: int | None = None) -> None:
        if getattr(self, "_stopped", True) or generation != self._generation:
            return
        cfg = self._cfg
        if not self.get_state() or not cfg.monitor_enabled:
            return
        snapshot = self._monitor_cache_snapshot(cfg)
        if snapshot_due(snapshot, cfg.monitor_interval_hours, plugin_now()):
            self._run_monitor_refresh(cfg, self._generation, False)

    def _maybe_refresh_monitor(self, cfg: Preferences, generation: int) -> None:
        if getattr(self, "_stopped", True) or not cfg.monitor_enabled:
            return
        snapshot = self._monitor_cache_snapshot(cfg)
        if snapshot_due(snapshot, cfg.monitor_interval_hours, plugin_now()):
            self._kick_monitor_refresh(cfg, generation)

    def _current_monitor_meta(self, cfg: Preferences) -> MonitorMeta:
        if not cfg.monitor_enabled:
            return MonitorMeta(enabled=False, source_url=cfg.monitor_url)
        snapshot = self._monitor_cache_snapshot(cfg)
        if snapshot is None:
            return MonitorMeta(
                enabled=True,
                source_url=cfg.monitor_url,
                warning=self._monitor_warning or "尚未获取站点监护数据",
            )
        return MonitorMeta(
            enabled=True,
            source_url=snapshot.source_url,
            fetched_at=snapshot.fetched_at,
            total=len(snapshot.sites),
            matched=int(getattr(self, "_monitor_matched", 0) or 0),
            warning=self._monitor_warning,
        )

    def monitor_meta(self, _: Admin) -> MonitorMeta:
        return self._current_monitor_meta(self._cfg)

    def refresh_monitor(self, _: Admin) -> MonitorRefresh:
        cfg = self._cfg
        if self._stopped:
            return MonitorRefresh(
                saved=False,
                message="插件已停止。",
                meta=self._current_monitor_meta(cfg),
            )
        if not cfg.monitor_enabled:
            return MonitorRefresh(
                saved=False,
                message="未启用站点监护。",
                meta=self._current_monitor_meta(cfg),
            )
        snapshot, message = self._run_monitor_refresh(cfg, self._generation, True)
        saved = snapshot is not None and not self._monitor_warning
        return MonitorRefresh(
            saved=saved, message=message, meta=self._current_monitor_meta(cfg)
        )

    def _join_time_cache(self) -> dict[str, Any]:
        try:
            stored = self.get_data(key="join-times")
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            return {}
        return dict(stored) if isinstance(stored, dict) else {}

    def _apply_join_times(self, data: Snapshot | Site | None, cfg: Preferences) -> None:
        """宿主用户数据缺少注册时间时，用插件侧补全缓存填充。"""
        if data is None or cfg.privacy:
            return
        sites = data.sites if isinstance(data, Snapshot) else [data]
        cache: dict[str, Any] | None = None
        for site in sites:
            if site.joined:
                continue
            if cache is None:
                cache = self._join_time_cache()
            entry = cache.get(str(site.id))
            if not isinstance(entry, dict):
                continue
            join_at = str(entry.get("join_at") or "").strip()
            if not join_at:
                continue
            cached_user = str(entry.get("username") or "")
            if cached_user and site.username and cached_user != site.username:
                continue
            site.joined = join_at

    def _profile_stats_cache(self) -> dict[str, Any]:
        try:
            stored = self.get_data(key="profile-stats")
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            return {}
        return dict(stored) if isinstance(stored, dict) else {}

    def _remember_profile_stats(self, site_id: str, stats: dict[str, Any]) -> None:
        message = str(stats.get("message") or "").strip()
        has_data = bool(
            stats.get("releases") is not None
            or stats.get("email")
            or stats.get("bonus_per_hour") is not None
            or stats.get("username")
            or stats.get("uid")
        )
        fetched = message not in _PROFILE_FAIL_MESSAGES and (bool(message) or has_data)
        value = {
            "version": PROFILE_STATS_VERSION,
            "saved_at": plugin_now().isoformat(timespec="seconds"),
            "ok": fetched,
            "releases": stats.get("releases"),
            "email": str(stats.get("email") or ""),
            "bonus_per_hour": stats.get("bonus_per_hour"),
            "username": str(stats.get("username") or "").strip(),
            "uid": str(stats.get("uid") or "").strip(),
            "low_privacy": str(stats.get("low_privacy") or "").strip(),
        }
        lock = getattr(self, "_profile_stats_lock", None)
        if lock is None:
            lock = Lock()
            self._profile_stats_lock = lock
        with lock:
            cache = self._profile_stats_cache()
            cache[str(site_id)] = value
            self.save_data(key="profile-stats", value=cache)

    def _load_profile_stats(
        self,
        site_id: str,
        host_site: Any,
        cfg: Preferences,
        now: datetime,
        *,
        userid: str = "",
        username: str = "",
        force: bool = False,
    ) -> None:
        """按日读取个人中心的发布数、邮箱与真实时魔，失败后短暂退避。

        有网页 Cookie 时读取个人中心与附属页面（mybonus / 发布列表）；
        仅 API Key 的站点与 TNode 站点通过开放接口补充邮箱、发布数与时魔。
        """
        if self._stopped or cfg.privacy or host_site is None:
            return
        has_cookie = bool(str(getattr(host_site, "cookie", "") or "").strip())
        has_key = bool(str(getattr(host_site, "apikey", "") or "").strip())
        is_tnode = tnode.is_tnode(host_site)
        if not has_cookie and not has_key and not is_tnode:
            return
        site_id = str(site_id)
        cached = self._profile_stats_cache().get(site_id)
        if (
            isinstance(cached, dict)
            and cached.get("version") == PROFILE_STATS_VERSION
            and not force
        ):
            try:
                saved_at = datetime.fromisoformat(str(cached.get("saved_at") or ""))
                if saved_at.tzinfo is None:
                    saved_at = saved_at.replace(tzinfo=now.tzinfo)
                ttl = PROFILE_STATS_TTL if cached.get("ok") else PROFILE_STATS_FAIL
                if timedelta(0) <= now - saved_at <= ttl:
                    return
            except (TypeError, ValueError):
                pass
        if not userid and not username:
            try:
                userid, username = latest_account(
                    SiteOper().get_userdata_by_domain(host_site.domain)
                )
            except (
                SQLAlchemyError,
                RuntimeError,
                AttributeError,
                TypeError,
                ValueError,
            ):
                userid, username = "", ""
        if username and _IDENTITY_REJECT.match(username.strip()):
            # 宿主偶发把流量数值写入用户名，丢弃后仅用 UID 校验个人中心并读取真实用户名。
            username = ""
        adapter = cfg.site_adapters.get(site_id)
        stats: dict[str, Any] = {
            "releases": None,
            "email": "",
            "bonus_per_hour": None,
            "username": "",
            "uid": "",
            "engine": "",
            "message": "",
        }
        if has_cookie:
            try:
                with site_slot():
                    stats.update(
                        read_profile_stats(
                            host_site,
                            adapter=adapter,
                            userid=userid,
                            username=username,
                            today=now.date(),
                            use_system_proxy=cfg.use_system_proxy,
                        )
                    )
            except (
                SQLAlchemyError,
                RuntimeError,
                ValueError,
                TypeError,
                AttributeError,
                OSError,
                OverflowError,
            ):
                pass
        if (
            not stats.get("email")
            or stats.get("releases") is None
            or stats.get("bonus_per_hour") is None
        ):
            try:
                api_user = read_api_user(host_site, cfg.use_system_proxy)
            except (
                SQLAlchemyError,
                RuntimeError,
                ValueError,
                TypeError,
                AttributeError,
                OSError,
                OverflowError,
            ):
                api_user = None
            if api_user is not None and api_user.ok:
                stats["email"] = stats.get("email") or api_user.email
                if stats.get("releases") is None:
                    stats["releases"] = api_user.releases
                if stats.get("bonus_per_hour") is None:
                    stats["bonus_per_hour"] = api_user.hourly_bonus
                if not stats.get("username"):
                    stats["username"] = api_user.username
                if not stats.get("uid"):
                    stats["uid"] = api_user.userid
        if is_tnode and (not stats.get("email") or not stats.get("username")):
            try:
                tnode_user = tnode.read_user(host_site, cfg.use_system_proxy)
            except (
                SQLAlchemyError,
                RuntimeError,
                ValueError,
                TypeError,
                AttributeError,
                OSError,
                OverflowError,
            ):
                tnode_user = None
            if tnode_user is not None and tnode_user.ok:
                stats["email"] = stats.get("email") or tnode_user.email
                if not stats.get("username"):
                    stats["username"] = tnode_user.username
                if not stats.get("uid"):
                    stats["uid"] = tnode_user.userid
        if not stats.get("uid"):
            stats["uid"] = str(userid or "").strip()
        if not stats.get("username"):
            stats["username"] = str(username or "").strip()
        stats["low_privacy"] = _low_privacy_link(
            host_site,
            str(stats.get("engine") or ""),
            str(stats.get("uid") or ""),
            str(stats.get("username") or ""),
        )
        self._remember_profile_stats(site_id, stats)

    @staticmethod
    def _rank_identities(counts: dict[str, int]) -> list[Identity]:
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        return [
            Identity(value=value, count=count)
            for value, count in ranked[:PROFILE_STATS_LIMIT]
        ]

    def _apply_profile_stats(self, data: Snapshot, cfg: Preferences) -> None:
        """把个人中心解析结果附加到快照站点，并汇总各站账号名与邮箱。"""
        if cfg.privacy:
            data.identities = Identities()
            return
        cache = self._profile_stats_cache()
        names: dict[str, int] = {}
        emails: dict[str, int] = {}
        for site in data.sites:
            entry = cache.get(str(site.id))
            cached_name = ""
            uid = ""
            link = ""
            if isinstance(entry, dict):
                cached_name = str(entry.get("username") or "").strip()
                uid = str(entry.get("uid") or "").strip()
                link = str(entry.get("low_privacy") or "").strip()
                releases = entry.get("releases")
                site.releases = (
                    int(releases)
                    if isinstance(releases, (int, float)) and releases >= 0
                    else None
                )
                hourly = entry.get("bonus_per_hour")
                site.hourly_bonus = (
                    float(hourly)
                    if isinstance(hourly, (int, float)) and hourly >= 0
                    else None
                )
                site.email = str(entry.get("email") or "")
            # 优先使用个人中心解析并缓存的用户名，其次宿主快照；过滤误填的流量等非账号值。
            name = ""
            for candidate in (
                cached_name,
                getattr(site, "_username", ""),
                site.username,
            ):
                value = str(candidate or "").strip()
                if value and not _IDENTITY_REJECT.match(value):
                    name = value
                    break
            if name:
                names[name] = names.get(name, 0) + 1
            if site.email:
                emails[site.email] = emails.get(site.email, 0) + 1
            if not uid:
                uid = str(getattr(site, "_userid", "") or "").strip()
            if not link and uid:
                link = _low_privacy_link(site, "", uid, cached_name)
            site.uid = uid
            site.low_privacy = link
        data.identities = Identities(
            usernames=self._rank_identities(names),
            emails=self._rank_identities(emails),
        )

    def _remember_join_time(
        self, site_id: str, join_at: str, *, username: str = ""
    ) -> None:
        value = str(join_at or "").strip()[:19]
        if not value:
            return
        try:
            date.fromisoformat(value[:10])
        except ValueError:
            return
        lock = getattr(self, "_join_time_lock", None)
        if lock is None:
            lock = Lock()
            self._join_time_lock = lock
        with lock:
            cache = self._join_time_cache()
            cache[str(site_id)] = {
                "join_at": value,
                "username": username,
                "checked_at": plugin_now().isoformat(timespec="seconds"),
            }
            self.save_data(key="join-times", value=cache)

    def _backfill_join_time(
        self,
        site_id: str,
        host_site: Any,
        cfg: Preferences,
        now: datetime,
        site: Site | None = None,
        *,
        force: bool = False,
        guard: Any = None,
    ) -> str:
        """宿主用户数据没有注册时间时，从站点 API 或个人中心补读并缓存。"""
        if cfg.privacy or host_site is None:
            return ""
        site_id = str(site_id)
        username = str(getattr(site, "username", "") or "") if site else ""
        lock = getattr(self, "_join_time_lock", None)
        if lock is None:
            lock = Lock()
            self._join_time_lock = lock
        with lock:
            entry = self._join_time_cache().get(site_id)
            if isinstance(entry, dict) and not force:
                checked_at = None
                try:
                    checked_at = datetime.fromisoformat(
                        str(entry.get("checked_at") or "")
                    )
                except ValueError:
                    checked_at = None
                if checked_at is not None and checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=now.tzinfo)
                cached_user = str(entry.get("username") or "")
                same_user = not (cached_user and username and cached_user != username)
                ttl = JOIN_TIME_TTL if entry.get("join_at") else JOIN_TIME_RETRY
                if checked_at is not None and same_user:
                    age = now - checked_at
                    if timedelta(0) <= age < ttl:
                        return str(entry.get("join_at") or "")
        join_at = ""
        api = read_api_user(host_site, cfg.use_system_proxy)
        if api is not None and api.ok and api.join_at:
            join_at = api.join_at
        if not join_at and str(getattr(host_site, "cookie", "") or "").strip():
            adapter = cfg.site_adapters.get(site_id)
            try:
                profile = read_level_profile(
                    host_site,
                    adapter=adapter,
                    userid=str(getattr(site, "_userid", "") or "") if site else "",
                    username=username,
                    today=now.date(),
                    need_bonus=False,
                    use_system_proxy=cfg.use_system_proxy,
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                profile = {}
            join_at = str(profile.get("join_time") or "")
        value = join_at.strip()[:19]
        if callable(guard) and not guard():
            return value
        with lock:
            cache = self._join_time_cache()
            cache[site_id] = {
                "join_at": value,
                "username": username,
                "checked_at": now.isoformat(timespec="seconds"),
            }
            self.save_data(key="join-times", value=cache)
        return value

    def _cache_snapshot(self, cfg: Preferences, revision: str) -> bool:
        if self._stopped:
            return False
        now = plugin_now()
        days = min(30, max(7, int(getattr(cfg, "days", 7) or 7)))
        try:
            result = collect(cfg, days, now)
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            OverflowError,
            AttributeError,
        ) as error:
            logger.warning(f"{self.plugin_name}：刷新后生成缓存快照失败：{error}")
            return False
        self._supplement_signins(result)
        self._apply_join_times(result, cfg)
        if cfg.retention:
            with self._retention_lock:
                if cfg is self._cfg and not self._stopped:
                    self._apply_retention(result, cfg)
        if cfg.privacy:
            for entry in result.sites:
                if entry.retention is not None:
                    entry.retention.official = None
        result.revision = revision
        with self._snapshot_lock:
            if self._stopped or cfg is not self._cfg:
                return False
            self._snapshot_cache = {
                "today": now.date().isoformat(),
                "generation": self._generation,
                "days": days,
                "revision": revision,
                "snapshot": result,
                "extra": {},
            }
            self._snapshot_epoch = getattr(self, "_snapshot_epoch", 0) + 1
            return True

    def _update_cached_site(
        self, cfg: Preferences, site_id: str, revision: str
    ) -> bool:
        cached = getattr(self, "_snapshot_cache", None)
        if (
            not cached
            or cached.get("generation") != self._generation
            or cached.get("today") != plugin_now().date().isoformat()
            or not isinstance(cached.get("snapshot"), Snapshot)
        ):
            # 没有可复用缓存时下一页读取时再收集，不为单站刷新重建全年快照。
            with self._snapshot_lock:
                if getattr(self, "_snapshot_cache", None) is cached:
                    self._snapshot_cache = None
                    self._snapshot_epoch = getattr(self, "_snapshot_epoch", 0) + 1
            return False
        snapshot = cached["snapshot"]
        current = next((site for site in snapshot.sites if site.id == site_id), None)
        days = int(cached.get("days") or 7)
        try:
            fresh = collect_site(cfg, int(site_id), days, plugin_now())
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            OverflowError,
            AttributeError,
        ):
            fresh = None
        self._apply_join_times(fresh, cfg)
        invalid = (
            fresh is None
            or not fresh.history
            or any(
                marker in alert
                for alert in fresh.alerts
                for marker in ("读取站点快照失败", "暂无有效快照")
            )
        )
        if not invalid and current is not None:
            merged = current.model_copy()
            for field in (
                "history",
                "updated",
                "username",
                "level",
                "joined",
                "scarcity",
                "alerts",
            ):
                value = getattr(fresh, field)
                if value or field in {"history", "updated", "scarcity", "alerts"}:
                    setattr(merged, field, value)
            for field in (
                "_userid",
                "_username",
                "_account",
                "_domain",
                "_policy_key",
                "_retention_level",
                "_zero_since",
                "_community_levels",
            ):
                value = getattr(fresh, field, None)
                if value:
                    setattr(merged, field, value)
            single = Snapshot(today=snapshot.today, sites=[merged])
            self._supplement_signins(single)
            if cfg.retention:
                with self._retention_lock:
                    if cfg is self._cfg and not self._stopped:
                        self._apply_retention(single, cfg)
            if cfg.privacy and single.sites[0].retention is not None:
                single.sites[0].retention.official = None
            snapshot.sites = [
                single.sites[0] if site.id == site_id else site
                for site in snapshot.sites
            ]
        with self._snapshot_lock:
            if (
                self._stopped
                or cfg is not self._cfg
                or getattr(self, "_snapshot_cache", None) is not cached
            ):
                return False
            # 更换缓存对象并推进代次，使在途长周期结果不能写回过期 extra。
            self._snapshot_cache = {**cached, "revision": revision, "extra": {}}
            self._snapshot_epoch = getattr(self, "_snapshot_epoch", 0) + 1
            return True

    def _snapshot_extra(self) -> dict[int, Snapshot] | None:
        raw = getattr(self, "_snapshot_cache", None)
        if (
            not isinstance(raw, dict)
            or raw.get("generation") != self._generation
            or raw.get("today") != plugin_now().date().isoformat()
            or not isinstance(raw.get("extra"), dict)
        ):
            return None
        return raw["extra"]

    def _remember_extra(
        self,
        cfg: Preferences,
        days: int,
        result: Snapshot,
        generation: int,
        today: str,
        epoch: int,
        previous: dict[str, Any] | None,
    ) -> None:
        # 只缓存界面支持的周期，避免任意 days 请求留下多份重叠快照。
        if days not in SNAPSHOT_PERIODS:
            return
        with self._snapshot_lock:
            if (
                self._stopped
                or cfg is not self._cfg
                or self._generation != generation
                or getattr(self, "_snapshot_epoch", 0) != epoch
                or plugin_now().date().isoformat() != today
            ):
                return
            raw = getattr(self, "_snapshot_cache", None)
            if (
                raw is not previous
                and isinstance(raw, dict)
                and raw.get("snapshot") is not None
            ):
                # 收集期间已完成刷新，不把旧结果写入新缓存。
                return
            if not (
                isinstance(raw, dict)
                and raw.get("generation") == generation
                and raw.get("today") == today
                and isinstance(raw.get("extra"), dict)
            ):
                raw = {
                    "today": today,
                    "generation": generation,
                    "days": 0,
                    "revision": "",
                    "snapshot": None,
                    "extra": {},
                }
                self._snapshot_cache = raw
            extra = raw["extra"]
            extra.pop(days, None)
            extra[days] = result.model_copy()
            while len(extra) > SNAPSHOT_EXTRA_LIMIT:
                extra.pop(next(iter(extra)))

    def snapshot(
        self, _: Admin, days: Annotated[int, Query(ge=1, le=365)] = 365
    ) -> Snapshot:
        while True:
            wait_event: Event | None = None
            wait_build = False
            leader = False
            with self._snapshot_lock:
                # 配置、进度与缓存代次在同一锁下读取，避免跨配置重载使用旧配置。
                cfg = self._cfg
                cached = self._cached_snapshot(_, cfg, days)
                if cached is not None:
                    return cached
                extra = self._snapshot_extra()
                if extra is not None and days in extra:
                    stored = extra.pop(days)
                    extra[days] = stored
                    raw = getattr(self, "_snapshot_cache", None) or {}
                    result = stored.model_copy()
                    result.profile = viewer(_, cfg)
                    result.owner = viewer(_, cfg, hide_username=False)
                    self._apply_profile_stats(result, cfg)
                    result.revision = str(raw.get("revision") or "")
                    self._apply_monitor(result, cfg)
                    return result
                generation = self._generation
                epoch = getattr(self, "_snapshot_epoch", 0)
                today = plugin_now().date().isoformat()
                building = getattr(self, "_snapshot_build", None)
                if (
                    isinstance(building, tuple)
                    and len(building) == 2
                    and building[0] == generation
                    and not building[1].is_set()
                ):
                    # 刷新线程正在构建并发布快照，等待其完成后复用，避免重复 collect。
                    wait_event = building[1]
                    wait_build = True
                else:
                    key = (generation, days)
                    inflight = self._snapshot_inflight.get(key)
                    if inflight is None:
                        event = Event()
                        self._snapshot_inflight[key] = event
                        previous = getattr(self, "_snapshot_cache", None)
                        leader = True
                    else:
                        event = inflight
                        wait_event = event
            if wait_event is None:
                break
            # 合并同一周期的并发未命中：持续等待在途收集或刷新构建完成，超时只复核状态，
            # 不重复 collect；配置已重载或换用新在途请求时回到循环起点重试。
            while not wait_event.wait(SNAPSHOT_WAIT_SECONDS):
                with self._snapshot_lock:
                    if self._generation != generation:
                        break
                    if wait_build:
                        current = getattr(self, "_snapshot_build", None)
                        if not (
                            isinstance(current, tuple)
                            and len(current) == 2
                            and current[1] is wait_event
                        ):
                            break
                    elif self._snapshot_inflight.get(key) is not wait_event:
                        break
        try:
            result = collect(cfg, days)
            self._apply_join_times(result, cfg)
            result.profile = viewer(_, cfg)
            result.owner = viewer(_, cfg, hide_username=False)
            self._apply_profile_stats(result, cfg)
            self._supplement_signins(result)
            if cfg.retention:
                with self._retention_lock:
                    if cfg is self._cfg and not self._stopped:
                        self._apply_retention(result, cfg)
            if cfg.privacy:
                for entry in result.sites:
                    if entry.retention is not None:
                        entry.retention.official = None
            self._apply_monitor(result, cfg)
            if leader:
                self._remember_extra(
                    cfg, days, result, generation, today, epoch, previous
                )
            return result
        finally:
            if leader:
                with self._snapshot_lock:
                    self._snapshot_inflight.pop(key, None)
                    event.set()

    def _supplement_signins(self, result: Snapshot) -> Snapshot:
        if all(site.signed_today is not None for site in result.sites):
            return result
        # 仅查询当日签到任务，登录成功或访问成功都不能证明已签到。
        histories: list[Any] = []
        for plugin_id in (None, "AutoSignIn"):
            try:
                history = self.get_data(key=f"签到-{result.today}", plugin_id=plugin_id)
            except (
                SQLAlchemyError,
                RuntimeError,
                AttributeError,
                TypeError,
                ValueError,
            ):
                continue
            if isinstance(history, dict):
                histories.append(history.get("results"))
        for records in histories:
            if not isinstance(records, dict):
                continue
            for site in result.sites:
                if site.signed_today is not None:
                    continue
                record = records.get(site.id)
                if not isinstance(record, dict):
                    continue
                success = record.get("success")
                message = str(record.get("message") or "")
                if "登录成功" in message or "未执行签到" in message:
                    continue
                if success is True:
                    site.signed_today = True
                elif success is False and "未签到" in message:
                    site.signed_today = False
        return result

    def directory(self, _: Admin) -> Directory:
        oper = SiteOper()
        cfg = self._cfg
        sites = []
        for entry, domain in entries(oper, cfg):
            if not cfg.privacy:
                entry.icon = stored_icon(oper, domain, cfg.use_system_proxy)
                entry.suggestion = suggestion(domain)
            sites.append(entry)
        return Directory(sites=sites)

    def preferences(self, _: Admin) -> Preferences:
        return self._cfg

    @staticmethod
    def _trigger(cron: str) -> CronTrigger | None:
        try:
            return CronTrigger.from_crontab(
                " ".join(str(cron or "").split()), timezone=settings.TZ
            )
        except (ValueError, TypeError, OverflowError):
            return None

    def check_cron(
        self, _: Admin, cron: Annotated[str, Query(max_length=160)]
    ) -> CronCheck:
        return CronCheck(valid=self._trigger(cron) is not None)

    def get_service(self) -> list[dict[str, Any]]:
        services = self._report_service()
        services.extend(self._refresh_services())
        cfg = self._cfg
        if self.get_state() and cfg.retention:
            hour, minute = map(int, cfg.retention_time.split(":"))
            services.append(
                {
                    "id": f"{self.__class__.__name__}.retention",
                    "name": "站点保号规则核验与提醒",
                    "trigger": CronTrigger(
                        hour=hour, minute=minute, timezone=settings.TZ
                    ),
                    "func": self._remind,
                    "func_kwargs": {"generation": self._generation},
                    "kwargs": {"coalesce": True, "max_instances": 1},
                }
            )
        services.extend(self._signin_services())
        services.extend(self._diagnose_services())
        services.extend(self._monitor_services())
        services.extend(self._anniversary_services())
        return services

    def _anniversary_services(self) -> list[dict[str, Any]]:
        cfg = self._cfg
        if (
            not self.get_state()
            or not cfg.anniversary_notify
            or not cfg.anniversary_items
            or not cfg.monitor_enabled
        ):
            return []
        trigger = self._trigger(self._cfg.anniversary_cron)
        if trigger is None:
            logger.warning(f"{self.plugin_name}：站庆提醒 Cron 表达式无效，未注册任务")
            return []
        return [
            {
                "id": f"{self.__class__.__name__}.anniversary",
                "name": f"{self.plugin_name} · 站庆倒计时提醒",
                "trigger": trigger,
                "func": self._anniversary_remind,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {"coalesce": True, "max_instances": 1},
            }
        ]

    def _anniversary_remind(self, generation: int | None = None) -> None:
        cfg = self._cfg
        if getattr(self, "_stopped", True) or generation != self._generation:
            return
        if (
            not self.get_state()
            or not cfg.anniversary_notify
            or not cfg.anniversary_items
            or not cfg.monitor_enabled
        ):
            return
        now = plugin_now()
        today = now.date()
        sent = self.get_data(key="anniversary-notice")
        if isinstance(sent, dict) and sent.get("date") == today.isoformat():
            return
        snapshot = self._monitor_cache_snapshot(cfg)
        if snapshot is None or snapshot_due(snapshot, cfg.monitor_interval_hours, now):
            snapshot, _ = self._run_monitor_refresh(cfg, generation, True)
        if snapshot is None:
            return
        data = collect(cfg, 1, now)
        if not data.sites:
            return
        self._apply_monitor(data, cfg)
        items = upcoming_anniversaries(data.sites, today, cfg.anniversary_days)
        if not items:
            return
        body = "\n".join(
            anniversary_lines(items, cfg.anniversary_days, cfg.anniversary_items)
        )
        title = "🎂 站点数仓·站庆倒计时"
        event = f"siteinsights:anniversary:{today.isoformat()}"
        chunks = split_message(body)
        for index, chunk in enumerate(chunks, 1):
            self._deliver_notice(
                title if len(chunks) == 1 else f"{title} ({index}/{len(chunks)})",
                chunk,
                f"{event}:{index}",
                "siteinsights_anniversary",
            )
        self.save_data(key="anniversary-notice", value={"date": today.isoformat()})

    def _signin_services(self) -> list[dict[str, Any]]:
        cfg = self._cfg
        if not self.get_state() or not cfg.signin_enabled:
            return []
        cron = " ".join(str(cfg.signin_cron or "").split())
        name = f"{self.plugin_name} · 自动签到"
        if not cron:
            services = [
                {
                    "id": f"SiteInsights.signin.{item.hour:02d}{item.minute:02d}",
                    "name": name,
                    "trigger": CronTrigger(
                        hour=item.hour, minute=item.minute, timezone=settings.TZ
                    ),
                    "func": self._scheduled_signin,
                    "func_kwargs": {"generation": self._generation},
                    "kwargs": {"coalesce": True, "max_instances": 1},
                }
                for item in signin_random_schedule(self)
            ]
            services.append(
                {
                    "id": "SiteInsights.signin.plan",
                    "name": f"{self.plugin_name} · 自动签到排期",
                    "trigger": CronTrigger(hour=0, minute=1, timezone=settings.TZ),
                    "func": self._refresh_signin_schedule,
                    "func_kwargs": {"generation": self._generation},
                    "kwargs": {"coalesce": True, "max_instances": 1},
                }
            )
            return services
        if cron.count(" ") == 4:
            trigger = self._trigger(cron)
            if trigger is None:
                logger.warning(
                    f"{self.plugin_name}：自动签到 Cron 表达式无效，未注册任务"
                )
                return []
            return [
                {
                    "id": "SiteInsights.signin",
                    "name": name,
                    "trigger": trigger,
                    "func": self._scheduled_signin,
                    "func_kwargs": {"generation": self._generation},
                    "kwargs": {"coalesce": True, "max_instances": 1},
                }
            ]
        hours: float | None = None
        parts = cron.split("/")
        if len(parts) == 2 and "-" in parts[1]:
            try:
                hours = float(parts[0])
                start_hour, end_hour = (int(value) for value in parts[1].split("-", 1))
                if not (hours > 0 and 0 <= start_hour <= end_hour <= 24):
                    hours = None
            except ValueError:
                hours = None
        elif len(parts) == 1:
            try:
                hours = float(cron)
                if hours <= 0:
                    hours = None
            except ValueError:
                hours = None
        if hours is None:
            logger.warning(f"{self.plugin_name}：自动签到周期格式无效，未注册任务")
            return []
        return [
            {
                "id": "SiteInsights.signin",
                "name": name,
                "trigger": "interval",
                "func": self._scheduled_signin,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {"hours": hours, "coalesce": True, "max_instances": 1},
            }
        ]

    def _refresh_signin_schedule(self, generation: int | None = None) -> None:
        if getattr(self, "_stopped", True):
            return
        if generation is not None and generation != self._generation:
            return
        cfg = self._cfg
        if not cfg.signin_enabled or str(cfg.signin_cron or "").strip():
            return
        try:
            saved = self.get_data(key=RANDOM_SCHEDULE_KEY) or {}
            if (
                isinstance(saved, dict)
                and saved.get("date") == plugin_now().date().isoformat()
            ):
                self.del_data(key=RANDOM_SCHEDULE_KEY)
            signin_random_schedule(self)
            update_plugin_job(self.__class__.__name__)
        except (RuntimeError, TypeError, ValueError) as error:
            logger.warning(f"{self.plugin_name}：刷新签到随机计划失败：{error}")

    def _scheduled_signin(self, generation: int | None = None) -> None:
        if getattr(self, "_stopped", True):
            return
        if generation is not None and generation != self._generation:
            return
        cfg = self._cfg
        if not cfg.signin_enabled:
            return
        cron = " ".join(str(cfg.signin_cron or "").split())
        if cron and len(cron.split(" ")) != 5 and "/" in cron:
            parts = cron.split("/", 1)
            if "-" in parts[1]:
                try:
                    start_hour, end_hour = (int(v) for v in parts[1].split("-", 1))
                except ValueError:
                    start_hour, end_hour = 0, 24
                hour = plugin_now().hour
                if hour < start_hour or hour > end_hour:
                    return
        self.start_signin(SigninRunRequest(mode="both"))

    def _refresh_services(self) -> list[dict[str, Any]]:
        cfg = self._cfg
        if not self.get_state():
            return []
        minutes = int(cfg.refresh_interval_minutes or 60)
        return [
            {
                "id": f"{self.__class__.__name__}.refresh",
                "name": f"{self.plugin_name} · 站点数据自动刷新",
                "trigger": "interval",
                "func": self._scheduled_refresh,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {
                    "minutes": minutes,
                    "coalesce": True,
                    "max_instances": 1,
                },
            }
        ]

    def _scheduled_refresh(self, generation: int | None = None) -> None:
        if self._stopped or generation != self._generation:
            return
        if not self.get_state():
            return
        # 与站点数据后台刷新同一周期检查监护数据是否到期，到期则异步抓取，不阻塞站点刷新。
        self._maybe_refresh_monitor(self._cfg, generation)
        try:
            status = self.start_refresh(RefreshRequest(force=True))
        except (RuntimeError, ValueError, TypeError, SQLAlchemyError) as error:
            logger.warning(
                f"{self.plugin_name}：后台自动刷新启动失败：{redact_sensitive_text(error)}"
            )
            return
        if status.started:
            logger.info(f"{self.plugin_name}：后台自动刷新已启动（{status.total} 站）")

    def _diagnose_services(self) -> list[dict[str, Any]]:
        cfg = self._cfg
        if not self.get_state() or not cfg.diagnose_enabled:
            return []
        minutes = int(cfg.diagnose_interval_minutes or 60)
        return [
            {
                "id": f"{self.__class__.__name__}.diagnose",
                "name": f"{self.plugin_name} · 系统健康检查",
                "trigger": "interval",
                "func": self._run_diagnosis,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {
                    "minutes": minutes,
                    "coalesce": True,
                    "max_instances": 1,
                },
            }
        ]

    def _run_diagnosis(self, generation: int | None = None) -> None:
        if self._stopped or generation != self._generation:
            return
        cfg = self._cfg
        if not cfg.diagnose_enabled:
            return
        selected_checks = set(cfg.diagnose_items)
        if not selected_checks:
            return
        lock = self._diagnose_lock
        if not lock.acquire(blocking=False):
            return
        try:
            if self._stopped or generation != self._generation:
                return
            module_results: list[dict[str, Any]] = []
            if "modules" in selected_checks:
                try:
                    module_results = check_system_modules(ModuleManager())
                except (
                    RuntimeError,
                    AttributeError,
                    TypeError,
                    ValueError,
                    OSError,
                ) as error:
                    module_results = [
                        {
                            "id": "module-manager",
                            "name": "宿主模块",
                            "ok": False,
                            "detail": redact_sensitive_text(error),
                        }
                    ]
            if self._stopped or generation != self._generation:
                return
            # 需要代理的检测目标默认使用宿主系统代理，不依赖插件「使用系统代理」开关。
            network_results: list[dict[str, Any]] = []
            if "network" in selected_checks:
                proxies = getattr(settings, "PROXY", None)
                ua = str(
                    getattr(settings, "USER_AGENT", "")
                    or getattr(settings, "SITE_USER_AGENT", "")
                    or ""
                )
                network_results = check_network_connectivity(
                    proxies=proxies,
                    ua=ua,
                    timeout=8,
                )
            if self._stopped or generation != self._generation:
                return
            has_issue, message = build_diagnosis_message(
                module_results, network_results
            )
            if not message:
                return
            if has_issue:
                logger.warning(f"{self.plugin_name}：{message}")
            else:
                logger.info(f"{self.plugin_name}：{message}")
            if not has_issue or not cfg.diagnose_notify:
                return
            event = (
                f"siteinsights:diagnose:{plugin_now().date().isoformat()}:"
                f"{fingerprint(message)}"
            )
            try:
                self._deliver_notice(
                    "🩺 站点数仓·系统诊断",
                    message,
                    event,
                    "siteinsights_diagnose",
                )
            except (
                RuntimeError,
                ValueError,
                TypeError,
                AttributeError,
                OSError,
            ) as error:
                logger.warning(
                    f"{self.plugin_name}：发送系统诊断通知失败：{redact_sensitive_text(error)}"
                )
        finally:
            lock.release()

    def _report_service(self) -> list[dict[str, Any]]:
        if (
            not self.get_state()
            or not self._cfg.enabled
            or not self._cfg.notify
            or not any(
                (self._cfg.daily, self._cfg.weekly, self._cfg.monthly, self._cfg.warn)
            )
        ):
            return []
        trigger = self._trigger(self._cfg.cron)
        if trigger is None:
            logger.warning(f"{self.plugin_name}：Cron 表达式无效，未注册定时报告")
            return []
        return [
            {
                "id": f"{self.__class__.__name__}.digest",
                "name": f"{self.plugin_name} · 定时报告",
                "trigger": trigger,
                "func": self._digest,
                "func_kwargs": {"generation": self._generation},
                "kwargs": {"coalesce": True, "max_instances": 1},
            }
        ]

    def _digest(self, generation: int) -> None:
        lock = self._lock
        if (
            not self.get_state()
            or generation != self._generation
            or not lock.acquire(blocking=False)
        ):
            return
        try:
            cfg = self._cfg
            if not cfg.enabled or not cfg.notify:
                return
            now = plugin_now()
            today = now.date()
            yesterday = today - timedelta(days=1)
            periods = []
            if cfg.daily and cfg.report_items["daily"]:
                periods.append(("daily", "日报", today, today))
            if cfg.weekly and today.weekday() == 0 and cfg.report_items["weekly"]:
                periods.append(("weekly", "周报", today - timedelta(days=7), yesterday))
            if cfg.monthly and today.day == 1 and cfg.report_items["monthly"]:
                periods.append(("monthly", "月报", yesterday.replace(day=1), yesterday))
            alert_selected = set(cfg.alert_items)
            report_enabled = bool(periods)
            alert_enabled = cfg.warn and bool(alert_selected)
            if not report_enabled and not alert_enabled:
                return
            earliest = min(
                (previous(start, end)[1] for _, _, start, end in periods),
                default=today,
            )
            data = collect(cfg, (today - earliest).days + 1, now)
            if not data.sites:
                return
            if periods:
                # 只使用当日签到任务落盘结果，避免把昨日页面状态或核验访问带入日报。
                self._supplement_signins(data)
            messages = [
                (
                    report_title(label, start, end),
                    report(data, start, end, cfg.top_n, cfg.report_items[kind]),
                    "siteinsights_report",
                )
                for kind, label, start, end in periods
            ]
            warn_sites = (
                [
                    s
                    for s in data.sites
                    if alert_selected.intersection(alert_kinds_for(s))
                ]
                if alert_enabled
                else []
            )
            if alert_enabled and warn_sites:
                messages.append(
                    (
                        "⚠️ 站点数仓·站点异常",
                        "\n".join(
                            [
                                f"共 {len(warn_sites)} 站异常",
                                *alert_lines(warn_sites, alert_selected),
                            ]
                        ),
                        "siteinsights_alert",
                    )
                )
            for title, body, notice_type in messages:
                if generation != self._generation or not self.get_state():
                    return
                chunks = split_message(body)
                for index, chunk in enumerate(chunks, 1):
                    if generation != self._generation or not self.get_state():
                        return
                    self.post_message(
                        mtype=MessageType.Plugin,
                        title=redact_sensitive_text(
                            title
                            if len(chunks) == 1
                            else f"{title} ({index}/{len(chunks)})"
                        ),
                        text=redact_sensitive_text(chunk),
                        **notice_type_kwargs(notice_type),
                    )
        finally:
            lock.release()

    def _level_orders(self) -> dict[str, list[list[str]]]:
        raw = self.get_data(key="levels-rules")
        if not isinstance(raw, dict):
            return {}
        orders: dict[str, list[list[str]]] = {}
        for site_id, record in raw.items():
            if not isinstance(record, dict) or record.get("version") != CACHE_VERSION:
                continue
            items = record.get("levels")
            if not isinstance(items, list):
                continue
            order: list[list[str]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                names = [str(item.get("name") or "")]
                aliases = item.get("name_aka") or []
                if isinstance(aliases, list):
                    names.extend(str(alias) for alias in aliases if alias)
                cleaned = [name for name in dict.fromkeys(names) if name]
                if cleaned:
                    order.append(cleaned)
            if order:
                orders[str(site_id)] = order
        return orders

    def _apply_retention(
        self, data: Snapshot, cfg: Preferences
    ) -> dict[str, dict[str, str]]:
        # 调用方持有实例锁。日期与通知进度分开存，避免互相覆盖。
        stored = self.get_data(key="retention-dates") or {}
        dates: dict[str, dict[str, str]] = (
            dict(stored) if isinstance(stored, dict) else {}
        )
        today = date.fromisoformat(data.today)
        policies = self._rule_records()
        level_orders = self._level_orders()
        for site in data.sites:
            entry = dates.get(site._account)
            order = level_orders.get(site.id)
            if order is None:
                domain = site._domain or (urlsplit(site.url).hostname or "")
                order = preset_level_order(domain)
            site.retention = assess(
                site,
                today,
                cfg,
                entry if isinstance(entry, dict) else {},
                RuleCache.load(policies.get(site._policy_key)),
                level_order=order,
            )
        return dates

    def _rule_records(self) -> dict[str, Any]:
        raw = self.get_data(key="retention-rules")
        return dict(raw) if isinstance(raw, dict) else {}

    def refresh_rules(self, _: Admin, body: RuleRefreshRequest) -> Saved:
        cfg = self._cfg
        if self._stopped or not cfg.retention or body.site_id in cfg.excluded:
            return Saved(message="未启用该站保号监控。")
        data = collect(cfg, 1)
        site = next((s for s in data.sites if s.id == body.site_id), None)
        if not site:
            return Saved(message="站点不在统计范围内。")
        with site_slot():
            return self._update_rules(
                site, cfg, date.fromisoformat(data.today), force=not body.automatic
            )

    def refresh_limit_rules(self, _: Admin, body: LimitRuleRefreshRequest) -> Saved:
        """从规则页独立刷新单站限速/安全规则摘录，不要求开启保号监控。"""
        cfg = self._cfg
        if self._stopped:
            return Saved(message="插件已停止。")
        if cfg.privacy:
            return Saved(message="隐私模式下不读取站点规则。")
        site_id = body.site_id.strip()
        site_name = body.site.strip()
        if not site_id and not site_name:
            return Saved(message="缺少站点信息。")
        data = collect(cfg, 1)
        if site_id:
            site = next((s for s in data.sites if s.id == site_id), None)
        else:
            site = next((s for s in data.sites if s.name == site_name), None)
        if not site:
            return Saved(message="站点不在统计范围内。")
        with site_slot():
            return self._update_rules(
                site,
                cfg,
                date.fromisoformat(data.today),
                force=True,
                require_retention=False,
            )

    def _update_rules(
        self,
        site: Site,
        cfg: Preferences,
        today: date,
        *,
        force: bool = False,
        require_retention: bool = True,
    ) -> Saved:
        key = site._policy_key
        if not key and not require_retention:
            domain = str(getattr(site, "_domain", "") or "") or (
                urlsplit(site.url).hostname or ""
            )
            if domain:
                key = fingerprint(site.id, domain.lower())
        with self._retention_lock:
            if (
                self._stopped
                or self._cfg is not cfg
                or not key
                or site.id in cfg.excluded
                or (
                    require_retention
                    and (
                        not cfg.retention
                        or not cfg.retention_rules.get(site.id, Rule()).enabled
                    )
                )
            ):
                return Saved(
                    message="未启用该站保号监控。"
                    if require_retention
                    else "站点不在统计范围内。"
                )
            pending = self._reading_rules
            if key in pending:
                return Saved(message="正在核验站规，请稍后刷新。")
            cache = RuleCache.load(self._rule_records().get(key))
            adapter = cfg.site_adapters.get(str(site.id))
            rules_url = adapter.rules_url if adapter else ""
            adapter_hash = adapter_fingerprint(rules_url)
            # 站规与限速条款每周一自动刷新一次（失败也算一次，当天不重复重试）；
            # 其余日期不自动抓取，仅手动「重新获取规则」/「刷新规则」可绕过。
            if not force:
                if today.weekday() != RULE_REFRESH_WEEKDAY:
                    return Saved(message="规则每周一自动刷新，可手动刷新。")
                if cache.attempted == today and cache.adapter == adapter_hash:
                    return Saved(message="本周已检查站规。")
            pending.add(key)
        try:
            # 站点请求期间不持有快照锁，旧实例不得回写新配置。
            reason = ""
            try:
                host = SiteOper().get(int(site.id))
                if (
                    not host
                    or not host.is_active
                    or not host.domain
                    or fingerprint(site.id, host.domain.lower()) != key
                ):
                    return Saved(message="站点已变更，请刷新后重试。")
                proxy_kwargs = (
                    {"use_system_proxy": True} if cfg.use_system_proxy else {}
                )
                if rules_url:
                    rules, reason = read_with_reason(
                        host,
                        read_official,
                        rules_url=rules_url,
                        userid=site._userid,
                        username=site._username,
                        **proxy_kwargs,
                    )
                else:
                    rules, reason = read_with_reason(
                        host, read_official, **proxy_kwargs
                    )
            except (
                SQLAlchemyError,
                RuntimeError,
                AttributeError,
                ValueError,
                TypeError,
                OSError,
                OverflowError,
            ):
                rules = None
            with self._retention_lock:
                if self._stopped or self._cfg is not cfg:
                    return Saved(message="设置已变更，请刷新后重试。")
                cache.update(rules, today, reason=reason, adapter=adapter_hash)
                records = self._rule_records()
                records[key] = cache.model_dump(mode="json")
                self.save_data(key="retention-rules", value=records)
                self._save_limit_sources(
                    site,
                    rules,
                    today,
                    str(getattr(host, "domain", "") or "").lower(),
                )
            if rules is None:
                if reason and not cfg.privacy:
                    return Saved(message=f"{reason}。已有记录将保留。")
                return Saved(message="未读到有效站规，请在站点核实。已有记录将保留。")
            if not require_retention:
                has_sources = bool(rules.limit_sources or rules.safety_sources)
                return Saved(
                    saved=True,
                    message=(
                        "已更新站点规则摘录。"
                        if has_sources
                        else "未发现新的限速或安全条款，已保留原有记录。"
                    ),
                )
            return Saved(
                saved=True,
                message="站规有冲突，请核对原文。"
                if rules.conflict
                else "已核验官方保号规则。",
            )
        finally:
            with self._retention_lock:
                pending.discard(key)

    def _save_limit_sources(
        self,
        site: Site,
        rules: Official | None,
        today: date,
        domain: str = "",
    ) -> None:
        if rules is None:
            return
        stored = self.get_data(key="limit-rules")
        entries = dict(stored) if isinstance(stored, dict) else {}
        key = str(site.id)
        old = entries.get(key) if isinstance(entries.get(key), dict) else None
        has_limits = bool(rules.limit_sources)
        has_safety = bool(rules.safety_sources)
        if old is None and not (has_limits or has_safety):
            return
        record = (
            dict(old)
            if old
            else {
                "site_id": key,
                "site_name": site.name,
                "domain": domain.removeprefix("www."),
                "verified_at": today.isoformat(),
                "sources": [],
                "safety_sources": [],
                "parsed": LimitRuleFields().model_dump(mode="json"),
            }
        )
        record["site_id"] = key
        record["site_name"] = site.name
        record["domain"] = domain.removeprefix("www.")
        record["checked_at"] = today.isoformat()
        if has_limits:
            quotes = [
                quote
                for source in rules.limit_sources
                for quote in source.quotes
                if quote
            ]
            record["sources"] = [
                source.model_dump(mode="json") for source in rules.limit_sources
            ]
            record["parsed"] = parse_limit_quotes(quotes)
            record["verified_at"] = today.isoformat()
        if has_safety:
            record["safety_sources"] = [
                source.model_dump(mode="json") for source in rules.safety_sources
            ]
            if not has_limits:
                record["verified_at"] = today.isoformat()
        entries[key] = record
        self.save_data(key="limit-rules", value=entries)

    def limit_rules(self, _: Admin) -> LimitRules:
        """返回从站点规则/FAQ/Wiki 自动摘录的盒子与限速条款。"""
        if self._stopped or self._cfg.privacy:
            return LimitRules()
        raw = self.get_data(key="limit-rules")
        if not isinstance(raw, dict):
            return LimitRules()
        try:
            sites: dict[str, Any] | None = {
                str(site.id): site for site in SiteOper().list()
            }
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            sites = None
        entries: list[LimitRuleEntry] = []
        for key, item in raw.items():
            if not isinstance(item, dict):
                continue
            try:
                entry = LimitRuleEntry.model_validate(item)
            except (ValueError, TypeError):
                continue
            if not (entry.sources or entry.safety_sources):
                continue
            quotes = [
                str(quote)
                for source in entry.sources
                for quote in source.quotes
                if quote
            ]
            # 读取时按当前解析规则重算，解析改进无需等待全站重新抓取。
            if quotes:
                entry.parsed = LimitRuleFields.model_validate(
                    parse_limit_quotes(quotes)
                )
            if sites is not None:
                host = sites.get(entry.site_id or str(key))
                # 站点已删除时不再展示遗留条目，改名后跟随当前站点名称与域名。
                if host is None:
                    continue
                host_name = str(getattr(host, "name", "") or "").strip()
                if host_name:
                    entry.site_name = host_name
                host_domain = str(getattr(host, "domain", "") or "").strip().lower()
                if host_domain:
                    entry.domain = host_domain.removeprefix("www.")
            entries.append(entry)
        entries.sort(key=lambda entry: entry.site_name or entry.site_id)
        return LimitRules(entries=entries)

    def _read_site_profile(
        self, site_id: str, userid: str, username: str, today: date
    ) -> ProfileResult:
        try:
            host_site = SiteOper().get(int(site_id))
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            return ProfileResult(message=MESSAGE_UNAVAILABLE)
        if not host_site or not host_site.is_active or not host_site.domain:
            return ProfileResult(message=MESSAGE_UNAVAILABLE)
        use_system_proxy = self._cfg.use_system_proxy
        api = read_api_user(host_site, use_system_proxy)
        has_cookie = bool(str(getattr(host_site, "cookie", "") or "").strip())
        api_only = bool(api and api.api_only) or is_api_only_domain(
            str(getattr(host_site, "domain", "") or "")
        )
        if api is not None:
            if api.last_active:
                try:
                    day = date.fromisoformat(api.last_active[:10])
                except ValueError:
                    day = None
                if day is not None:
                    return ProfileResult(
                        day=day,
                        at=api.last_active,
                        message=api.profile_message or "已读取站点 API 最近活跃时间。",
                    )
            if api_only:
                # 仅支持 API Key 的站点不尝试网页 Cookie，避免误报登录失效。
                if api.error:
                    return ProfileResult(message=api.error)
                return ProfileResult(
                    message=api.profile_message
                    or "站点仅支持 API Key，开放接口未提供最近活跃时间。"
                )
            if not has_cookie:
                return ProfileResult(
                    message=api.error
                    or api.profile_message
                    or "站点 API 未提供最近活跃时间。"
                )
        elif api_only:
            return ProfileResult(
                message="站点仅支持 API Key，请检查 API Key 配置或权限。"
            )
        if tnode.is_tnode(host_site):
            tnode_user = tnode.read_user(host_site, use_system_proxy)
            if tnode_user is not None:
                if tnode_user.ok and tnode_user.last_active:
                    try:
                        day = date.fromisoformat(tnode_user.last_active[:10])
                    except ValueError:
                        day = None
                    if day is not None:
                        return ProfileResult(
                            day=day,
                            at=tnode_user.last_active,
                            message=tnode_user.profile_message
                            or "已读取站点 API 最近活动时间。",
                        )
                if tnode_user.error:
                    return ProfileResult(message=tnode_user.error)
        adapter = self._cfg.site_adapters.get(str(site_id))
        proxy_kwargs = {"use_system_proxy": True} if use_system_proxy else {}
        if adapter is not None:
            result = read_last_login(
                host_site,
                userid,
                username,
                today,
                profile_template=adapter.profile_url,
                adapter=adapter,
                **proxy_kwargs,
            )
        else:
            result = read_last_login(
                host_site,
                userid,
                username,
                today,
                **proxy_kwargs,
            )
        if result.day is not None:
            return result
        if result.message and result.message not in (
            MESSAGE_UNAVAILABLE,
            MESSAGE_NO_DATE,
        ):
            return result
        if api is not None:
            if api.error:
                return ProfileResult(message=api.error)
            if api.profile_message:
                return ProfileResult(message=api.profile_message)
        return result

    def level(
        self,
        _: Admin,
        site_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
        refresh: bool = False,
    ) -> LevelInfo:
        """按需读取等级信息，与其余站点请求共享并发预算。"""
        with site_slot():
            return self._load_level(site_id, refresh)

    def _load_level(self, site_id: int, refresh: bool) -> LevelInfo:
        now = plugin_now()
        result = LevelInfo(site_id=str(site_id))
        cfg = self._cfg
        if self._stopped or result.site_id in cfg.excluded:
            result.message = "站点不在统计范围内。"
            return result
        site = collect_site(cfg, site_id, 1, now)
        if not site:
            result.message = "站点不在统计范围内。"
            return result
        result.site_name = site.name
        result.current_level = site.level or ""
        if cfg.privacy:
            result.message = "隐私模式下不显示等级信息。"
            return result
        adapter = cfg.site_adapters.get(result.site_id)
        site_domain = str(getattr(site, "_domain", "") or "")
        signature = adapter_signature(adapter, site_domain)
        if not refresh:
            cached = self._cached_level(result.site_id, now, signature)
            if cached is not None and (
                cached.levels or not preset_levels(site._domain)
            ):
                cached.site_name = site.name
                if site.level and cached.levels:
                    index = match_current(cached.levels, site.level)
                    if index is None:
                        cached.current_level = site.level
                        cached.current_index = None
                        return cached
                    if (
                        index == cached.current_index
                        and cached.current_level == site.level
                        and cached.progress is not None
                    ):
                        return cached
                    # 账号等级已变化或上次未算出进度，继续用已缓存规则重算。
                else:
                    return cached
        try:
            host = SiteOper().get(site_id)
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            host = None
        if not host or not host.is_active or not host.domain:
            result.message = "站点不可用或已停用。"
            return result
        levels_url = adapter.levels_url if adapter else ""
        adapter_hash = adapter_fingerprint(levels_url)
        userid, username = site._userid, site._username
        if not userid and not username:
            try:
                userid, username = latest_account(
                    SiteOper().get_userdata_by_domain(host.domain)
                )
            except (
                SQLAlchemyError,
                RuntimeError,
                AttributeError,
                TypeError,
                ValueError,
            ):
                userid, username = "", ""
        stored = self.get_data(key="levels-rules") or {}
        cache = dict(stored) if isinstance(stored, dict) else {}
        record = cache.get(site.id)
        record = record if isinstance(record, dict) else None
        if record and (
            record.get("version") != CACHE_VERSION
            or record.get("domain") != host.domain
            or record.get("adapter", "") != adapter_hash
            or (not record.get("levels") and preset_levels(site._domain))
        ):
            record = None
        levels: list[LevelEntry] = []
        source_title = source_url = fetched_at = ""
        loaded = False
        if record:
            saved = record.get("levels") or []
            if not refresh and cache_fresh(
                str(record.get("fetched_at") or ""), saved, now
            ):
                try:
                    levels = [LevelEntry.model_validate(item) for item in saved]
                except (ValueError, TypeError):
                    levels = []
                source_title = str(record.get("source_title") or "")
                source_url = str(record.get("source_url") or "")
                fetched_at = str(record.get("fetched_at") or "")
                loaded = True
        if not loaded:
            levels, source_title, source_url, error = read_level_rules(
                host,
                levels_url,
                userid,
                username,
                **({"use_system_proxy": True} if cfg.use_system_proxy else {}),
            )
            fetched_at = now.isoformat(timespec="seconds")
            if levels:
                previous: list[LevelEntry] = []
                if record and record.get("levels"):
                    try:
                        previous = [
                            LevelEntry.model_validate(item) for item in record["levels"]
                        ]
                    except (ValueError, TypeError):
                        previous = []
                if not has_level_thresholds(levels) and has_level_thresholds(previous):
                    # 本次只抓到权益等不完整结果时，不覆盖已确认的完整规则缓存。
                    levels = previous
                    source_title = str(record.get("source_title") or "")
                    source_url = str(record.get("source_url") or "")
                    fetched_at = str(record.get("fetched_at") or fetched_at)
                    result.message = "刷新结果不完整，显示上次结果。"
                else:
                    cache[site.id] = {
                        "version": CACHE_VERSION,
                        "adapter": adapter_hash,
                        "domain": host.domain,
                        "levels": [item.model_dump(mode="json") for item in levels],
                        "source_title": source_title,
                        "source_url": source_url,
                        "fetched_at": fetched_at,
                    }
                    self.save_data(key="levels-rules", value=cache)
            elif record and record.get("levels"):
                try:
                    levels = [
                        LevelEntry.model_validate(item) for item in record["levels"]
                    ]
                except (ValueError, TypeError):
                    levels = []
                source_title = str(record.get("source_title") or "")
                source_url = str(record.get("source_url") or "")
                fetched_at = str(record.get("fetched_at") or "")
                result.message = "刷新失败，显示上次结果。"
            else:
                cache[site.id] = {
                    "version": CACHE_VERSION,
                    "adapter": adapter_hash,
                    "domain": host.domain,
                    "levels": [],
                    "source_title": source_title,
                    "source_url": source_url,
                    "fetched_at": fetched_at,
                }
                self.save_data(key="levels-rules", value=cache)
                result.message = error or "未解析到本站等级规则，请查看站点原文。"
        result.levels = levels
        result.source_title = source_title
        result.source_url = source_url
        result.fetched_at = fetched_at
        result.parsed = bool(levels)
        if not levels:
            if not result.message:
                if (
                    not str(getattr(host, "cookie", "") or "").strip()
                    and str(getattr(host, "apikey", "") or "").strip()
                ):
                    result.message = (
                        "该站使用 API Key，等级规则 Wiki 需网页登录，暂未内置等级预设。"
                    )
                else:
                    result.message = "未解析到本站等级规则，请查看站点原文。"
            self._save_level(result, signature)
            return result
        current = site.level or ""
        if not current:
            stored_info = self.get_data(key="levels-info") or {}
            saved_info = (
                stored_info.get(result.site_id)
                if isinstance(stored_info, dict)
                else None
            )
            if isinstance(saved_info, dict):
                try:
                    current = LevelInfo.model_validate(
                        saved_info.get("data")
                    ).current_level
                except (ValueError, TypeError):
                    current = ""
        profile: dict[str, Any] = {}
        api_user = None
        if str(getattr(host, "apikey", "") or "").strip():
            api_user = read_api_user(host, cfg.use_system_proxy)
        tnode_user = (
            tnode.read_user(host, cfg.use_system_proxy)
            if tnode.is_tnode(host)
            else None
        )
        api_ok = bool(
            api_user is not None
            and api_user.ok
            and (api_user.bonus is not None or api_user.join_at or api_user.level)
        )
        if api_ok and api_user is not None:
            # API Key 站点优先用开放接口补充当前等级、做种积分与注册时间，
            # 即使网页 Cookie 失效也不影响等级弹窗展示。
            if not current and api_user.level:
                current = api_user.level
            if api_user.bonus is not None:
                result.seed_points = api_user.bonus
                result.seed_points_at = api_user.last_active or ""
            if api_user.join_at:
                result.join_time = api_user.join_at
            elif site.joined:
                result.join_time = site.joined
        elif (
            api_user is not None
            and not api_user.ok
            and not str(getattr(host, "cookie", "") or "").strip()
        ):
            result.message = api_user.error
        elif tnode_user is not None:
            if tnode_user.ok:
                if not current and tnode_user.level:
                    current = tnode_user.level
                result.seed_points = tnode_user.bonus
                result.seed_points_at = tnode_user.last_active or ""
                result.join_time = tnode_user.join_at or site.joined or ""
            elif tnode_user.error:
                result.message = tnode_user.error
        elif userid or username:
            profile = read_level_profile(
                host,
                adapter=adapter,
                userid=userid,
                username=username,
                today=now.date(),
                need_bonus=True,
                **({"use_system_proxy": True} if cfg.use_system_proxy else {}),
            )
            if profile.get("level_name") and (
                adapter is not None and adapter.level_name_xpath or not current
            ):
                current = str(profile["level_name"])
            result.seed_points = profile.get("seed_points")
            result.seed_points_at = str(profile.get("seed_points_at") or "")
            result.join_time = str(profile.get("join_time") or site.joined or "")
            result.bonus_per_hour = profile.get("bonus_per_hour")
            result.seeding_bonus_per_hour = profile.get("seeding_bonus_per_hour")
            profile_message = str(profile.get("message") or "")
            if profile_message and profile_message != MESSAGE_OK and not result.message:
                result.message = profile_message
        elif not result.message:
            result.message = "缺少有效账号快照，无法读取做种积分。"
        if (
            api_ok
            and api_user is not None
            and api_user.bonus is None
            and not result.message
        ):
            result.message = "站点 API 未提供做种积分，需配置网页 Cookie 查看完整进度。"
        if not result.join_time:
            result.join_time = site.joined or ""
        if result.join_time:
            self._remember_join_time(
                str(site_id), result.join_time, username=site.username
            )
        result.current_level = current
        result.current_index = match_current(levels, current)
        latest = site.history[-1] if site.history else None
        values: dict[str, Any] = {
            "upload": getattr(latest, "upload", None),
            "download": getattr(latest, "download", None),
            "uploaded": getattr(latest, "upload", None),
            "downloaded": getattr(latest, "download", None),
            "ratio": getattr(latest, "ratio", None),
            "seeding": getattr(latest, "seeding", None),
            "seeding_size": getattr(latest, "size", None),
            "bonus": getattr(latest, "bonus", None),
            "seed_points": result.seed_points,
            "bonus_per_hour": result.bonus_per_hour,
            "seeding_bonus_per_hour": result.seeding_bonus_per_hour,
            "join_at": None,
        }
        join_raw = result.join_time or site.joined
        try:
            values["join_at"] = date.fromisoformat(join_raw[:10]) if join_raw else None
        except (ValueError, TypeError):
            values["join_at"] = None
        result.progress = level_progress(
            levels, result.current_index, values, now.date()
        )
        if result.progress and not current:
            result.progress.message = "当前等级尚未读取，暂无法计算升级缺口。"
        self._save_level(result, signature)
        return result

    def _cached_level(
        self, site_id: str, now: datetime, signature: str = ""
    ) -> LevelInfo | None:
        stored = self.get_data(key="levels-info")
        if not isinstance(stored, dict):
            return None
        record = stored.get(site_id)
        if not isinstance(record, dict):
            return None
        if not signature or record.get("signature") != signature:
            return None
        try:
            saved = LevelInfo.model_validate(record.get("data"))
            saved_at = datetime.fromisoformat(str(record.get("saved_at") or ""))
        except (ValueError, TypeError):
            return None
        if saved_at.tzinfo is None:
            saved_at = saved_at.replace(tzinfo=now.tzinfo)
        age = now - saved_at
        ttl = (
            timedelta(hours=LEVEL_INFO_TTL_HOURS)
            if saved.levels
            else timedelta(minutes=30)
        )
        if age < timedelta(0) or age > ttl:
            return None
        return saved

    def _save_level(self, result: LevelInfo, signature: str = "") -> None:
        if not result.site_id:
            return
        stored = self.get_data(key="levels-info")
        cache = dict(stored) if isinstance(stored, dict) else {}
        cache[result.site_id] = {
            "saved_at": plugin_now().isoformat(timespec="seconds"),
            "signature": signature,
            "data": result.model_dump(mode="json"),
        }
        self.save_data(key="levels-info", value=cache)

    def _preload_level(self, site_id: str) -> None:
        cfg = self._cfg
        if self._stopped or cfg.privacy or not (cfg.enabled or cfg.retention):
            return
        try:
            # 等级信息按 24 小时缓存，刷新时只补缺失或过期缓存，避免每轮重抓规则与个人中心。
            self._load_level(int(site_id), False)
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            AttributeError,
            OSError,
            OverflowError,
        ):
            pass

    def profile(
        self,
        _: Admin,
        site_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
        refresh: bool = False,
    ) -> ProfileInfo:
        """按需读取个人中心最近动向；成功结果按账号当日缓存，失败结果短暂复用。"""
        now = plugin_now()
        today = now.date()
        result = ProfileInfo(site_id=str(site_id), today=today.isoformat())
        cfg = self._cfg
        if self._stopped or result.site_id in cfg.excluded:
            result.message = "站点不在统计范围内。"
            return result
        site = collect_site(cfg, site_id, 1, now)
        if not site:
            result.message = "缺少有效账号快照，请先刷新站点数据。"
            return result
        key = (today.isoformat(), site._account, site._userid)
        cached = self._profile_cache.get(result.site_id)
        if not refresh and cached and cached[0] == key:
            age = monotonic() - cached[1]
            if 0 <= age < 300:
                return cached[2].model_copy(
                    update={"site_id": result.site_id, "updated": False}
                )
        stored = self.get_data(key="retention-dates") or {}
        record = (
            stored.get(site._account)
            if site._account and isinstance(stored, dict)
            else None
        )
        record = record if isinstance(record, dict) else {}
        if not refresh and checked_on(record.get("profile_checked_at", ""), today):
            result.ok = bool(record.get("profile"))
            result.last_login = str(record.get("profile") or "")
            result.last_at = str(record.get("profile_at") or result.last_login)
            result.checked_at = str(record.get("profile_checked_at") or "")
            result.message = (
                "已读取站点个人中心的最近登录/最近动向日期。"
                if result.ok
                else "个人中心未显示明确的最近登录或最近动向日期，请刷新站点数据。"
            )
            self._profile_cache[result.site_id] = (key, monotonic(), result)
            return result
        profile = self._read_site_profile(
            site.id, site._userid, site._username or site.username, today
        )
        checked_at = now.isoformat(timespec="seconds")
        result.checked_at = checked_at
        result.message = profile.message or MESSAGE_UNAVAILABLE
        result.ok = profile.day is not None
        result.last_login = profile.day.isoformat() if profile.day else ""
        result.last_at = profile.at or result.last_login
        if profile.day is None:
            self._profile_cache[result.site_id] = (key, monotonic(), result)
            return result
        if not site._account or not site._userid:
            # 宿主暂无该站账号快照时仍展示最近动向，但不写回保号记录。
            result.updated = False
            self._profile_cache[result.site_id] = (key, monotonic(), result)
            return result
        with self._retention_lock:
            if self._stopped or cfg is not self._cfg:
                result.ok = False
                result.message = "设置已变更，请刷新后重试。"
                return result
            latest = collect_site(cfg, site_id, 1, now)
            if not latest or not latest._account or latest._account != site._account:
                result.ok = False
                result.message = "账号或登录记录已变更，请刷新后重试。"
                return result
            dates = self._apply_retention(
                Snapshot(today=today.isoformat(), sites=[latest]), cfg
            )
            record = dates.get(latest._account)
            updated = dict(record) if isinstance(record, dict) else {}
            save_profile(
                updated,
                profile,
                checked_at,
                site_updated=latest.updated or site.updated,
            )
            dates[latest._account] = updated
            self.save_data(key="retention-dates", value=dates)
        result.updated = True
        self._profile_cache[result.site_id] = (
            key,
            monotonic(),
            result.model_copy(update={"updated": False}),
        )
        return result

    def refresh_login(self, _: Admin, body: ProfileRefreshRequest) -> ProfileRefresh:
        cfg = self._cfg
        if self._stopped or not cfg.retention or body.site_id in cfg.excluded:
            return ProfileRefresh(message="未启用该站保号监控，请检查统计范围。")
        now = plugin_now()
        data = collect(cfg, 1, now)
        site = next((s for s in data.sites if s.id == body.site_id), None)
        if not site or not site._account or not site._userid:
            return ProfileRefresh(message="缺少有效账号快照，请先刷新站点数据。")
        rule = cfg.retention_rules.get(site.id)
        if rule is not None and not rule.enabled:
            return ProfileRefresh(message="该站保号监控已暂停。")
        with site_slot():
            result = self._read_site_profile(
                site.id, site._userid, site._username, date.fromisoformat(data.today)
            )
        if result.day is None:
            return ProfileRefresh(message=result.message or MESSAGE_UNAVAILABLE)
        checked_at = now.isoformat(timespec="seconds")
        with self._retention_lock:
            if self._stopped or cfg is not self._cfg:
                return ProfileRefresh(message="设置已变更，请刷新后重试。")
            latest = collect(cfg, 1, now)
            current = next((s for s in latest.sites if s.id == body.site_id), None)
            if not current or not current._account or current._account != site._account:
                return ProfileRefresh(message="账号或登录记录已变更，请刷新后重试。")
            dates = self._apply_retention(latest, cfg)
            record = dates.get(current._account)
            updated = dict(record) if isinstance(record, dict) else {}
            save_profile(
                updated,
                result,
                checked_at,
                site_updated=current.updated or site.updated,
            )
            dates[current._account] = updated
            self.save_data(key="retention-dates", value=dates)
        return ProfileRefresh(
            saved=True,
            last_login=result.day.isoformat() if result.day else "",
            last_at=result.at or (result.day.isoformat() if result.day else ""),
            checked_at=checked_at,
            message=result.message,
        )

    # ---------- 自动签到 / 模拟登录 ----------

    def signin_status(self, _: Admin) -> SigninStatus:
        return signin_status_of(self)

    def signin_history(self, _: Admin) -> SigninHistory:
        return build_history(self)

    def signin_run(self, _: Admin, body: SigninRunRequest) -> SigninStatus:
        return self.start_signin(body)

    def start_signin(self, body: SigninRunRequest) -> SigninStatus:
        if getattr(self, "_stopped", True):
            return SigninStatus(message="插件未启用。")
        with self._signin_lock:
            if self._signin_state.running:
                return self._signin_state.model_copy(deep=True)
            previous = getattr(self, "_signin_thread", None)
            if previous is not None and previous.is_alive():
                return SigninStatus(message="上一轮签到任务尚未结束，请稍后重试。")
            now = plugin_now()
            self._signin_state = SigninStatus(
                started=True,
                running=True,
                mode=body.mode,
                started_at=now.isoformat(timespec="seconds"),
                message="正在准备自动签到…",
            )
            generation = self._generation
            cancel = Event()
            self._signin_cancel = cancel
            status = self._signin_state.model_copy(deep=True)
            worker = Thread(
                target=execute_signin,
                args=(self, body.mode, body.sites, body.clean, generation, cancel),
                daemon=True,
            )
            self._signin_thread = worker
        worker.start()
        return status

    # ---------- 站点数据刷新 ----------

    def refresh_status(self, _: Admin) -> RefreshStatus:
        with self._refresh_lock:
            return self._refresh_state.model_copy(deep=True)

    def refresh(self, _: Admin, body: RefreshRequest) -> RefreshStatus:
        return self.start_refresh(body)

    def start_refresh(self, body: RefreshRequest) -> RefreshStatus:
        cfg = self._cfg
        if self._stopped or not (cfg.enabled or cfg.retention):
            return RefreshStatus(message="插件未启用。")
        with self._refresh_lock:
            if self._refresh_state.running:
                return self._refresh_state.model_copy(deep=True)
            now = plugin_now()
            if not body.force and body.site_id is None:
                state = self.get_data(key="refresh-state") or {}
                last = (
                    str(state.get("auto_at") or "") if isinstance(state, dict) else ""
                )
                try:
                    previous = datetime.fromisoformat(last)
                except ValueError:
                    previous = None
                if previous is not None and previous.tzinfo is not None:
                    age = (now - previous).total_seconds()
                    if 0 <= age < max(1, cfg.refresh_interval_minutes) * 60:
                        return RefreshStatus(message="数据刚刚已刷新。")
            active = self._active_sites()
            ids = self._refresh_targets(cfg, body.site_id, active)
            if not ids:
                return RefreshStatus(message="没有可刷新的站点。")
            generation = self._generation
            self._refresh_state = RefreshStatus(
                started=True,
                running=True,
                total=len(ids),
                site_id=body.site_id or "",
                started_at=now.isoformat(timespec="seconds"),
                message="正在刷新站点数据…",
            )
            if body.site_id is None:
                # 任意全量刷新（含手动）都刷新自动节流时间，避免紧接着重复自动刷新。
                self.save_data(
                    key="refresh-state",
                    value={"auto_at": now.isoformat(timespec="seconds")},
                )
            names = {
                str(site.id): str(getattr(site, "name", "") or site.id)
                for site in active
                if getattr(site, "id", None) is not None
            }
            Thread(
                target=self._run_refresh,
                args=(ids, cfg, generation),
                kwargs={
                    "fresh_profile": body.site_id is not None,
                    "single_site": body.site_id is not None,
                    "names": names,
                    "active": active,
                },
                daemon=True,
            ).start()
            return self._refresh_state.model_copy(deep=True)

    @staticmethod
    def _active_sites() -> list[Any]:
        try:
            return sorted(SiteOper().list_active(), key=lambda s: s.id)
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            return []

    def _refresh_targets(
        self,
        cfg: Preferences,
        site_id: str | None,
        active: list[Any] | None = None,
    ) -> list[str]:
        sites = active if active is not None else self._active_sites()
        return [
            str(site.id)
            for site in sites
            if site.id is not None
            and site.domain
            and str(site.id) not in cfg.excluded
            and (site_id is None or str(site.id) == site_id)
        ]

    def _run_refresh(
        self,
        ids: list[str],
        cfg: Preferences,
        generation: int,
        *,
        fresh_profile: bool = False,
        single_site: bool = False,
        names: dict[str, str] | None = None,
        active: list[Any] | None = None,
    ) -> None:
        indexes = {site_id: index for index, site_id in enumerate(ids, 1)}
        names = names if isinstance(names, dict) else {}

        def work(site_id: str) -> bool:
            with self._refresh_lock:
                if generation != self._generation:
                    return False
                self._refresh_state.current = (
                    f"站点 {indexes.get(site_id, 0)}"
                    if cfg.privacy
                    else names.get(site_id, site_id)
                )
            return self._refresh_one(
                site_id,
                cfg,
                generation,
                True,
                fresh_profile=fresh_profile,
                active=active,
            )

        try:
            with ThreadPoolExecutor(max_workers=REFRESH_WORKERS) as pool:
                futures = {pool.submit(work, sid): sid for sid in ids}
                for future in as_completed(futures):
                    try:
                        ok = bool(future.result())
                    except (
                        OSError,
                        ValueError,
                        TypeError,
                        RuntimeError,
                        SQLAlchemyError,
                    ):
                        ok = False
                    with self._refresh_lock:
                        if generation != self._generation:
                            return
                        self._refresh_state.done += 1
                        if not ok:
                            self._refresh_state.failed += 1
        except (
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            SQLAlchemyError,
        ):
            pass
        if self._stopped or generation != self._generation:
            self._complete_refresh(generation)
            return
        revision = plugin_now().isoformat(timespec="seconds")
        build: tuple[int, Event] | None = (generation, Event())
        with self._snapshot_lock:
            if generation == self._generation and not self._stopped:
                self._snapshot_build = build
            else:
                build = None
        if build is None:
            self._complete_refresh(generation)
            return
        with self._refresh_lock:
            if generation == self._generation:
                self._refresh_state.current = "正在生成快照"
        published = False
        try:
            if single_site and ids:
                published = self._update_cached_site(cfg, ids[0], revision)
            else:
                published = self._cache_snapshot(cfg, revision)
        finally:
            with self._snapshot_lock:
                if getattr(self, "_snapshot_build", None) is build:
                    self._snapshot_build = None
                build[1].set()
        # 快照发布成功后才报告刷新完成并写入 revision，前端随即可读到新缓存。
        self._complete_refresh(generation, revision if published else "")

    def _complete_refresh(self, generation: int, revision: str = "") -> None:
        with self._refresh_lock:
            if generation != self._generation:
                return
            self._refresh_state.running = False
            self._refresh_state.current = ""
            self._refresh_state.finished_at = plugin_now().isoformat(timespec="seconds")
            failed = self._refresh_state.failed
            self._refresh_state.message = (
                f"刷新完成：{self._refresh_state.total} 站，失败 {failed} 站"
                if failed
                else f"刷新完成：{self._refresh_state.total} 站"
            )
            if revision:
                self._refresh_state.revision = revision

    def _host_refresh_bounded(self, site_id: str) -> bool:
        """限制宿主用户数据刷新等待时间，避免个别慢站点拖住整轮刷新。

        阻塞中的解析调用无法被强制终止：同一站点已有在途调用时直接跳过，并限制
        在途守护线程总数；超时、插件重载或停止时置取消标记，调用返回后不再写回。
        """
        cancel = Event()
        with self._host_lock:
            if self._stopped or site_id in self._host_inflight:
                return False
            if len(self._host_inflight) >= HOST_REFRESH_MAX_INFLIGHT:
                return False
            self._host_inflight[site_id] = cancel
        result = {"ok": False}
        done = Event()

        def run() -> None:
            try:
                with site_slot():
                    result["ok"] = self._refresh_host_userdata(site_id, cancel)
            finally:
                with self._host_lock:
                    if self._host_inflight.get(site_id) is cancel:
                        del self._host_inflight[site_id]
                done.set()

        try:
            Thread(target=run, name=f"siteinsights-host-{site_id}", daemon=True).start()
        except RuntimeError:
            with self._host_lock:
                if self._host_inflight.get(site_id) is cancel:
                    del self._host_inflight[site_id]
            return False
        if not done.wait(HOST_REFRESH_TIMEOUT):
            cancel.set()
            return False
        return bool(result["ok"])

    def _refresh_host_userdata(
        self, site_id: str, cancelled: Event | None = None
    ) -> bool:
        """调用宿主 refresh_userdata 模块刷新站点用户数据并写回快照。"""
        try:
            host = SiteOper().get(int(site_id))
            if not host or not host.is_active or not host.domain:
                return False
            if (
                hasattr(host, "cookie")
                and hasattr(host, "apikey")
                and not (
                    str(getattr(host, "cookie", "") or "").strip()
                    or str(getattr(host, "apikey", "") or "").strip()
                )
            ):
                return False
            indexer = SitesHelper().get_indexer(host.domain)
            if not indexer:
                return False
            userdata = None
            for module in ModuleManager().get_running_modules("refresh_userdata"):
                if self._stopped or (cancelled is not None and cancelled.is_set()):
                    return False
                try:
                    candidate = module.refresh_userdata(site=indexer)
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    RuntimeError,
                    AttributeError,
                    KeyError,
                    SQLAlchemyError,
                ):
                    continue
                if candidate and getattr(candidate, "userid", None):
                    userdata = candidate
                    break
            if not userdata or not getattr(userdata, "userid", None):
                return False
            if self._stopped or (cancelled is not None and cancelled.is_set()):
                return False
            payload = (
                userdata.model_dump()
                if hasattr(userdata, "model_dump")
                else dict(userdata)
            )
            saved, _ = SiteOper().update_userdata(
                host.domain, getattr(host, "name", "") or host.domain, payload
            )
            if not saved:
                return False
            if self._stopped or (cancelled is not None and cancelled.is_set()):
                return False
            try:
                eventmanager.send_event(
                    EventType.SiteRefreshed, {"site_id": getattr(host, "id", None)}
                )
            except (RuntimeError, TypeError, AttributeError, ValueError):
                pass
            return True
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
            OSError,
            OverflowError,
        ):
            return False

    def _profile_recent(self, account: str, now: datetime) -> bool:
        """个人中心最近动向在节流窗口内已读取过时跳过重复请求。"""
        stored = self.get_data(key="retention-dates")
        record = stored.get(account) if isinstance(stored, dict) else None
        if not isinstance(record, dict):
            return False
        checked = str(record.get("profile_checked_at") or "")
        if not checked:
            return False
        try:
            parsed = datetime.fromisoformat(checked)
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=now.tzinfo)
        age = (now - parsed).total_seconds()
        return 0 <= age < PROFILE_REFRESH_MINUTES * 60

    def _host_failure_recent(self, site_id: str, now: datetime) -> bool:
        stored = self.get_data(key="refresh-host-failures")
        raw = stored.get(str(site_id)) if isinstance(stored, dict) else None
        if not isinstance(raw, str) or not raw:
            return False
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError:
            return False
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=now.tzinfo)
        age = (now - moment).total_seconds()
        return 0 <= age < HOST_RETRY_MINUTES * 60

    def _record_host_failure(self, site_id: str, failed: bool) -> None:
        with self._refresh_lock:
            stored = self.get_data(key="refresh-host-failures")
            failures = dict(stored) if isinstance(stored, dict) else {}
            if failed:
                failures[str(site_id)] = plugin_now().isoformat(timespec="seconds")
            else:
                failures.pop(str(site_id), None)
            self.save_data(key="refresh-host-failures", value=failures)

    def _refresh_one(
        self,
        site_id: str,
        cfg: Preferences,
        generation: int,
        host_refresh: bool,
        *,
        fresh_profile: bool = False,
        active: list[Any] | None = None,
    ) -> bool:
        if self._stopped or generation != self._generation or cfg is not self._cfg:
            return False
        if site_id in cfg.excluded:
            return False
        now = plugin_now()
        today = now.date()
        try:
            site = collect_site(cfg, int(site_id), 1, now, active=active)
        except (
            SQLAlchemyError,
            RuntimeError,
            ValueError,
            TypeError,
            OverflowError,
        ):
            site = None
        if not site:
            return False
        self._apply_join_times(site, cfg)
        try:
            host_row = SiteOper().get(int(site_id))
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            host_row = None
        if (
            host_row is not None
            and hasattr(host_row, "cookie")
            and hasattr(host_row, "apikey")
            and not (
                str(getattr(host_row, "cookie", "") or "").strip()
                or str(getattr(host_row, "apikey", "") or "").strip()
            )
        ):
            # 缺少 Cookie 与 API Key 的站点跳过网络请求，避免刷新被无凭据站点拖慢。
            return False
        ok = True
        # 站点会在任意带 Cookie 的访问后刷新「最近动向」，必须先读取个人中心再刷新宿主数据。
        if (
            fresh_profile
            and cfg.retention
            and site._account
            and site._userid
            and site._policy_key
        ):
            rule = cfg.retention_rules.get(site.id)
            if (
                (rule is None or rule.enabled)
                and not fresh_profile
                and self._profile_recent(site._account, now)
            ):
                # 全量刷新时，60 分钟内已读取过的个人中心直接沿用记录。
                pass
            elif rule is None or rule.enabled:
                # 单站刷新或记录过期时重读个人中心，避免沿用较早的「最近动向」基线。
                try:
                    result = self._read_site_profile(
                        site.id, site._userid, site._username, today
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    result = ProfileResult(message=MESSAGE_UNAVAILABLE)
                if result.day is not None:
                    checked_at = now.isoformat(timespec="seconds")
                    with self._retention_lock:
                        if (
                            self._stopped
                            or generation != self._generation
                            or cfg is not self._cfg
                        ):
                            return False
                        latest = collect_site(cfg, int(site_id), 1, now, active=active)
                        if (
                            latest
                            and latest._account
                            and latest._account == site._account
                        ):
                            dates = self._apply_retention(
                                Snapshot(today=today.isoformat(), sites=[latest]),
                                cfg,
                            )
                            record = dates.get(latest._account)
                            updated = dict(record) if isinstance(record, dict) else {}
                            save_profile(
                                updated,
                                result,
                                checked_at,
                                site_updated=latest.updated or site.updated,
                            )
                            dates[latest._account] = updated
                            self.save_data(key="retention-dates", value=dates)
                        else:
                            ok = False
                else:
                    ok = False
        if self._stopped or generation != self._generation or cfg is not self._cfg:
            return False
        if host_refresh and (
            fresh_profile or not self._host_failure_recent(site_id, now)
        ):
            # 全量刷新对近期已失败的站点短暂退避，避免每次刷新都被失效站点拖慢；
            # 单站刷新与保号任务仍会立即重试。
            if self._host_refresh_bounded(site_id):
                self._record_host_failure(site_id, False)
            else:
                ok = False
                self._record_host_failure(site_id, True)
        if not cfg.privacy:
            # 宿主用户数据没有注册时间时，由插件从站点 API 或个人中心补读并缓存。
            try:
                latest = collect_site(cfg, int(site_id), 1, now, active=active)
            except (
                SQLAlchemyError,
                RuntimeError,
                ValueError,
                TypeError,
                OverflowError,
            ):
                latest = None
            has_credentials = bool(
                host_row is not None
                and (
                    str(getattr(host_row, "cookie", "") or "").strip()
                    or str(getattr(host_row, "apikey", "") or "").strip()
                )
            )
            if latest is not None and not latest.joined and has_credentials:
                try:
                    with site_slot():
                        self._backfill_join_time(
                            site_id,
                            host_row,
                            cfg,
                            now,
                            latest,
                            force=fresh_profile,
                            guard=lambda: (
                                not self._stopped
                                and generation == self._generation
                                and cfg is self._cfg
                            ),
                        )
                except (
                    SQLAlchemyError,
                    RuntimeError,
                    AttributeError,
                    TypeError,
                    ValueError,
                    OSError,
                ):
                    pass
        try:
            host = SiteOper().get(int(site_id))
            if host and host.is_active and host.domain:
                attendance = Attendance(site_id=str(site_id), today=today.isoformat())
                with site_slot():
                    self._checks.check(
                        host, attendance, fresh_profile, cfg.use_system_proxy
                    )
                # 「PT 档案」所需的发布数、邮箱与真实时魔按日缓存，随刷新补齐。
                self._load_profile_stats(
                    site_id,
                    host,
                    cfg,
                    now,
                    userid=site._userid,
                    username=site._username,
                    force=fresh_profile,
                )
        except (
            SQLAlchemyError,
            RuntimeError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            pass
        # 站规与等级抓取不阻塞核心快照刷新：按需求由详情接口/提醒任务读取。
        return ok

    def _refresh_sites_sync(
        self,
        ids: list[str],
        cfg: Preferences,
        generation: int,
        *,
        host_refresh: bool,
    ) -> None:
        active = self._active_sites()

        def run(site_id: str) -> None:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            self._refresh_one(
                site_id,
                cfg,
                generation,
                host_refresh,
                fresh_profile=True,
                active=active,
            )

        with ThreadPoolExecutor(max_workers=REFRESH_WORKERS) as pool:
            list(pool.map(run, ids))

    def _remind(self, generation: int) -> None:
        cfg = self._cfg
        if self._stopped or generation != self._generation or not cfg.retention:
            return
        now = plugin_now()
        data = collect(cfg, 1, now)
        ids = [site.id for site in data.sites]
        if ids and now.weekday() == RULE_REFRESH_WEEKDAY:
            # 官方站规与限速/安全条款共用同一份抓取解析结果，统一在每周一
            # 随保号任务自动刷新一次；其余日期不自动抓取，手动刷新不受限。
            for site in data.sites:
                try:
                    self._update_rules(site, cfg, now.date())
                except (
                    SQLAlchemyError,
                    RuntimeError,
                    AttributeError,
                    TypeError,
                    ValueError,
                    OSError,
                    OverflowError,
                ):
                    pass
        if ids:
            # 推送前刷新站点数据与最近动向，确保判断基于最新快照。
            self._refresh_sites_sync(
                ids,
                cfg,
                generation,
                host_refresh=cfg.retention_notify,
            )
            data = collect(cfg, 1, plugin_now())
        if not cfg.retention_notify:
            return
        # 同一实例仅允许一个提醒批次投递，刷新快照不需要等待通知渠道。
        if not self._notice_lock.acquire(blocking=False):
            return
        try:
            self._send_notices(data, cfg, generation)
        finally:
            self._notice_lock.release()

    def _deliver_notice(
        self,
        title: str,
        text: str,
        event_key: str,
        notice_type: str = "siteinsights_retention",
    ) -> None:
        # 保号提醒需要可确认送达：优先使用宿主持久化同步投递，失败会抛错以保留重试。
        title = redact_sensitive_text(title)
        text = redact_sensitive_text(text)
        strict = getattr(getattr(self, "chain", None), "post_message_strict", None)
        if not callable(strict):
            self.post_message(
                mtype=MessageType.Plugin,
                title=title,
                text=text,
                **notice_type_kwargs(notice_type),
            )
            return
        from app.schemas.message import Message

        strict(
            Message(
                mtype=MessageType.Plugin,
                title=title,
                text=text,
                link=settings.MP_DOMAIN(
                    f"#/plugins?tab=installed&id={self.__class__.__name__}"
                ),
                **message_notice_kwargs(self, notice_type),
            ),
            event_key=event_key,
        )

    def _send_notices(self, data: Snapshot, cfg: Preferences, generation: int) -> None:
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            self._apply_retention(data, cfg)
            saved = self.get_data(key="retention-notices") or {}
            sent = saved if isinstance(saved, dict) else {}
            selected_items = set(cfg.retention_notify_items)
            changes: dict[str, str] = {}
            entries: list[tuple[int, list[str]]] = []
            for site in data.sites:
                status = site.retention
                if not status:
                    continue
                account = site._account or f"unknown-{site.id}"
                zero_key = f"zero:{account}"
                if (
                    "zero" in selected_items
                    and status.zero_warning
                    and sent.get(zero_key) != status.zero_warning
                ):
                    entries.append((0, zero_notice(site.name, status.zero_due)))
                    changes[zero_key] = status.zero_warning
                if status.state != "overdue" or "overdue" not in selected_items:
                    continue
                marker = f"{status.last}:{status.threshold}"
                if sent.get(account) == marker:
                    continue
                entries.append(
                    (
                        status.elapsed if status.elapsed is not None else 0,
                        retention_notice(site.name, status),
                    )
                )
                changes[account] = marker
            if not entries or self._stopped or generation != self._generation:
                return
        body = "\n".join(
            line
            for _, group in sorted(entries, key=lambda item: item[0], reverse=True)
            for line in group
        )
        title = "🛡️ 站点数仓·保号提醒"
        chunks = split_message(body)
        event = (
            f"siteinsights:retention:{data.today}:"
            f"{fingerprint(*sorted(f'{key}={value}' for key, value in changes.items()))}"
        )
        for index, chunk in enumerate(chunks, 1):
            self._deliver_notice(
                title if len(chunks) == 1 else f"{title} ({index}/{len(chunks)})",
                chunk,
                f"{event}:{index}",
            )
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            current = self.get_data(key="retention-notices")
            merged = dict(current) if isinstance(current, dict) else {}
            merged.update(changes)
            self.save_data(key="retention-notices", value=merged)
