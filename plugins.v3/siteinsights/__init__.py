"""Site Insights — MoviePilot V3."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any

from app.api.dependencies.auth import get_current_active_superuser
from app.db.oper.site import SiteOper
from app.schemas.types import MessageType
from app.sdk.config import settings
from app.sdk.logging import logger
from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, Query
from sqlalchemy.exc import SQLAlchemyError

from .attendance import Attendance, AttendanceChecks
from .clock import checked_on, plugin_now
from .levels import (
    CACHE_VERSION,
    LevelEntry,
    LevelInfo,
    cache_fresh,
    latest_account,
    match_current,
    read_level_rules,
    read_seed_points,
)
from .official import read_official, read_with_reason
from .policy import RuleCache, assess, save_profile
from .reports import alert_lines, previous, report_title, retention_notice, zero_notice
from .reports import report as report
from .reports import traffic as traffic
from .retention import (
    Confirmation,
    ProfileInfo,
    ProfileRefresh,
    ProfileRefreshRequest,
    Rule,
    RuleRefreshRequest,
    Saved,
    fingerprint,
    suggestion,
)
from .retention_profile import MESSAGE_UNAVAILABLE, ProfileResult, read_last_login
from .statistics import (
    CronCheck,
    Directory,
    Preferences,
    Site,
    Snapshot,
    cached_icon,
    collect,
    collect_site,
    entries,
    viewer,
)

# SDK 的公开入口动态加载类，静态检查时使用同一个类的定义。
if TYPE_CHECKING:
    from app.sdk.plugin.base import _PluginBase
else:
    from app.sdk.plugin import _PluginBase


Admin = Annotated[Any, Depends(get_current_active_superuser)]


class SiteInsights(_PluginBase):
    plugin_name = "站点数仓"
    plugin_desc = (
        "汇总 PT 站点流量、做种与分享率，查看趋势、贡献排行、定期报告和保号提醒。"
    )
    plugin_icon = "https://raw.githubusercontent.com/JinxJie/MoviePilot-Plugins/main/icons/siteinsights.png?h=6264376a"
    plugin_version = "3.0.5"
    plugin_author = "JinxJie"
    author_url = "https://github.com/JinxJie"
    plugin_config_prefix = "siteinsights_"
    plugin_order = 0
    auth_level = 2

    def init_plugin(self, config: dict[str, Any] | None = None) -> None:
        self._stopped = True
        self._cfg = Preferences.model_validate(config or {})
        self._generation = getattr(self, "_generation", 0) + 1
        self._lock = Lock()
        self._retention_lock = getattr(self, "_retention_lock", Lock())
        self._notice_lock = getattr(self, "_notice_lock", Lock())
        self._reading_rules: set[str] = set()
        self._checks = AttendanceChecks()
        self._profile_cache: dict[
            str, tuple[tuple[str, str, str], float, ProfileInfo]
        ] = getattr(self, "_profile_cache", {})
        self._stopped = False

    def get_state(self) -> bool:
        return not getattr(self, "_stopped", True) and (
            self._cfg.enabled or self._cfg.retention
        )

    def stop_service(self) -> None:
        self._stopped = True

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
        return [
            {"key": k, "name": f"{self.plugin_name} · {name}"}
            for k, name in [("small", "精简"), ("medium", "趋势"), ("large", "排行")]
        ]

    def get_dashboard(
        self, key: str, **kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any], None]:
        return (
            {"cols": 12, "md": {"small": 3, "medium": 6, "large": 12}.get(key, 6)},
            {"refresh": 1800, "border": False, "title": self.plugin_name},
            None,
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
            ]
        ] + [
            {
                "path": "/confirm-login",
                "endpoint": self.confirm_login,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "手动补录最近有效登录日期",
                "response_model": Saved,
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
                "path": "/refresh-login",
                "endpoint": self.refresh_login,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "读取站点个人中心最近动向/最近登录",
                "response_model": ProfileRefresh,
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
            return result
        try:
            site = SiteOper().get(site_id)
            if site and site.is_active and site.domain:
                self._checks.check(site, result, refresh)
        except (SQLAlchemyError, RuntimeError, AttributeError, TypeError, ValueError):
            return result
        return result

    def snapshot(
        self, _: Admin, days: Annotated[int, Query(ge=1, le=365)] = 365
    ) -> Snapshot:
        cfg = self._cfg
        result = collect(cfg, days)
        result.profile = viewer(_, cfg)
        self._supplement_signins(result)
        if cfg.retention:
            with self._retention_lock:
                if cfg is self._cfg and not self._stopped:
                    self._apply_retention(result, cfg)
        return result

    def _supplement_signins(self, result: Snapshot) -> Snapshot:
        if all(site.signed_today is not None for site in result.sites):
            return result
        # 仅查询当日签到任务，登录成功或访问成功都不能证明已签到。
        try:
            history = self.get_data(key=f"签到-{result.today}", plugin_id="AutoSignIn")
        except (SQLAlchemyError, RuntimeError, AttributeError, TypeError, ValueError):
            return result
        records = history.get("results") if isinstance(history, dict) else None
        if isinstance(records, dict):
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
                entry.icon = cached_icon(oper, domain)
                entry.suggestion = suggestion(domain)
            sites.append(entry)
        return Directory(sites=sites)

    def preferences(self, _: Admin) -> Preferences:
        return self._cfg

    @staticmethod
    def _trigger(cron: str) -> CronTrigger | None:
        try:
            return CronTrigger.from_crontab(cron, timezone=settings.TZ)
        except (ValueError, TypeError, OverflowError):
            return None

    def check_cron(
        self, _: Admin, cron: Annotated[str, Query(max_length=160)]
    ) -> CronCheck:
        return CronCheck(valid=self._trigger(cron) is not None)

    def get_service(self) -> list[dict[str, Any]]:
        services = self._report_service()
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
        return services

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

    def _report_signins(self, data: Snapshot, generation: int) -> None:
        def check(site_id: str) -> bool | None:
            if generation != self._generation or not self.get_state():
                return None
            result = self.attendance(None, int(site_id))
            return result.signed_today if result.today == data.today else None

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = pool.map(check, (site.id for site in data.sites))
            for site, signed in zip(data.sites, results, strict=True):
                if signed is not None:
                    site.signed_today = signed
        if generation == self._generation and self.get_state():
            self._supplement_signins(data)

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
            if cfg.daily:
                periods.append(("日报", today, today))
            if cfg.weekly and today.weekday() == 0:
                periods.append(("周报", today - timedelta(days=7), yesterday))
            if cfg.monthly and today.day == 1:
                periods.append(("月报", yesterday.replace(day=1), yesterday))
            if not periods and not cfg.warn:
                return
            earliest = min(
                (previous(start, end)[1] for _, start, end in periods), default=today
            )
            data = collect(cfg, (today - earliest).days + 1, now)
            if not data.sites:
                return
            if periods:
                self._report_signins(data, generation)
            messages = [
                (report_title(label, start, end), report(data, start, end, cfg.top_n))
                for label, start, end in periods
            ]
            warn_sites = [s for s in data.sites if s.alerts]
            if cfg.warn and warn_sites:
                messages.append(
                    (
                        f"⚠️ 站点异常 · {len(warn_sites)} 站",
                        "\n".join(alert_lines(warn_sites)),
                    )
                )
            for title, body in messages:
                if generation != self._generation or not self.get_state():
                    return
                self.post_message(
                    mtype=MessageType.Plugin,
                    title=title,
                    text=body,
                )
        finally:
            lock.release()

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
        for site in data.sites:
            entry = dates.get(site._account)
            site.retention = assess(
                site,
                today,
                cfg,
                entry if isinstance(entry, dict) else {},
                RuleCache.load(policies.get(site._policy_key)),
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
        return self._update_rules(
            site, cfg, date.fromisoformat(data.today), force=not body.automatic
        )

    def _update_rules(
        self, site: Site, cfg: Preferences, today: date, *, force: bool = False
    ) -> Saved:
        key = site._policy_key
        with self._retention_lock:
            if (
                self._stopped
                or self._cfg is not cfg
                or not cfg.retention
                or not key
                or site.id in cfg.excluded
                or not cfg.retention_rules.get(site.id, Rule()).enabled
            ):
                return Saved(message="未启用该站保号监控。")
            pending = self._reading_rules
            if key in pending:
                return Saved(message="正在核验站规，请稍后刷新。")
            cache = RuleCache.load(self._rule_records().get(key))
            if not force and cache.attempted == today:
                return Saved(message="今日已检查站规。")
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
                rules, reason = read_with_reason(host, read_official)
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
                cache.update(rules, today, reason=reason)
                records = self._rule_records()
                records[key] = cache.model_dump(mode="json")
                self.save_data(key="retention-rules", value=records)
            if rules is None:
                if reason and not cfg.privacy:
                    return Saved(message=f"{reason}。已有记录将保留。")
                return Saved(message="未读到有效站规，请在站点核实。已有记录将保留。")
            return Saved(
                saved=True,
                message="站规有冲突，请核对原文。"
                if rules.conflict
                else "已核验官方保号规则。",
            )
        finally:
            with self._retention_lock:
                pending.discard(key)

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
        return read_last_login(host_site, userid, username, today)

    def level(
        self,
        _: Admin,
        site_id: Annotated[int, Query(gt=0, le=2**63 - 1)],
        refresh: bool = False,
    ) -> LevelInfo:
        """按需读取站点等级规则与个人中心做种积分，规则按站点缓存。"""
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
        stored = self.get_data(key="levels-rules") or {}
        cache = dict(stored) if isinstance(stored, dict) else {}
        record = cache.get(site.id)
        record = record if isinstance(record, dict) else None
        if record and (
            record.get("version") != CACHE_VERSION
            or record.get("domain") != host.domain
        ):
            record = None
        levels: list[LevelEntry] = []
        source_title = source_url = fetched_at = ""
        loaded = False
        if record:
            saved = record.get("levels") or []
            if not refresh and cache_fresh(
                str(record.get("fetched_at") or ""), bool(saved), now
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
            levels, source_title, source_url, error = read_level_rules(host)
            fetched_at = now.isoformat(timespec="seconds")
            if levels:
                cache[site.id] = {
                    "version": CACHE_VERSION,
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
                result.message = "未解析到本站等级规则，请查看站点原文。"
            return result
        result.current_index = match_current(levels, site.level or "")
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
        if userid or username:
            value, at, message = read_seed_points(host, userid, username, now.date())
            result.seed_points = value
            result.seed_points_at = at
            if value is None and message and not result.message:
                result.message = message
        elif not result.message:
            result.message = "缺少有效账号快照，无法读取做种积分。"
        return result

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
        if not site or not site._account or not site._userid:
            result.message = "缺少有效账号快照，请先更新站点数据或手动补录。"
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
        record = stored.get(site._account) if isinstance(stored, dict) else None
        record = record if isinstance(record, dict) else {}
        if not refresh and checked_on(record.get("profile_checked_at", ""), today):
            result.ok = bool(record.get("profile"))
            result.last_login = str(record.get("profile") or "")
            result.last_at = str(record.get("profile_at") or result.last_login)
            result.parked = (
                {"yes": True, "no": False}.get(record.get("parked", ""))
                if record.get("parked_at") == today.isoformat()
                else None
            )
            result.checked_at = str(record.get("profile_checked_at") or "")
            result.message = (
                "已读取站点个人中心的最近登录/最近动向日期。"
                if result.ok
                else "个人中心未显示明确的最近登录或最近动向日期，请手动补录。"
            )
            self._profile_cache[result.site_id] = (key, monotonic(), result)
            return result
        profile = self._read_site_profile(site.id, site._userid, site._username, today)
        checked_at = now.isoformat(timespec="seconds")
        result.checked_at = checked_at
        result.message = profile.message or MESSAGE_UNAVAILABLE
        result.ok = profile.day is not None
        result.last_login = profile.day.isoformat() if profile.day else ""
        result.last_at = profile.at or result.last_login
        result.parked = profile.parked
        if profile.day is None and profile.parked is None:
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
            save_profile(updated, profile, checked_at)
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
        if site and site._policy_key:
            self._update_rules(site, cfg, date.fromisoformat(data.today))
        if not site or not site._account or not site._userid:
            return ProfileRefresh(
                message="缺少有效账号快照，请先更新站点数据或手动补录。"
            )
        rule = cfg.retention_rules.get(site.id)
        if rule is not None and not rule.enabled:
            return ProfileRefresh(message="该站保号监控已暂停。")
        result = self._read_site_profile(
            site.id, site._userid, site._username, date.fromisoformat(data.today)
        )
        if result.day is None and result.parked is None:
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
            save_profile(updated, result, checked_at)
            dates[current._account] = updated
            self.save_data(key="retention-dates", value=dates)
        return ProfileRefresh(
            saved=result.day is not None,
            last_login=result.day.isoformat() if result.day else "",
            last_at=result.at or (result.day.isoformat() if result.day else ""),
            parked=result.parked,
            checked_at=checked_at,
            message=result.message,
        )

    def confirm_login(self, _: Admin, body: Confirmation) -> Saved:
        cfg = self._cfg
        if self._stopped or not cfg.retention or body.site_id in cfg.excluded:
            return Saved(message="未启用该站保号监控。")
        data = collect(cfg, 1)
        if body.day > date.fromisoformat(data.today):
            return Saved(message="登录日期不能晚于今天。")
        with self._retention_lock:
            if self._stopped or cfg is not self._cfg:
                return Saved(message="设置已变更，请刷新后重试。")
            dates = self._apply_retention(data, cfg)
            site = next((s for s in data.sites if s.id == body.site_id), None)
            if (
                not site
                or not site._account
                or not site.retention
                or site.retention.revision != body.revision
            ):
                return Saved(message="账号、登录记录或规则已变更，请刷新后重试。")
            marker_record = dates.get(site._account)
            updated = dict(marker_record) if isinstance(marker_record, dict) else {}
            updated.pop("signin", None)
            updated.pop("profile", None)
            updated.pop("profile_checked_at", None)
            updated["manual"] = body.day.isoformat()
            dates[site._account] = updated
            self.save_data(key="retention-dates", value=dates)
        return Saved(saved=True, message="已记录有效登录日期。")

    def _prewarm_profiles(
        self, data: Snapshot, cfg: Preferences, generation: int, now
    ) -> Snapshot:
        """后台预热当天个人中心缓存：只读核验，不发送通知。"""
        today = date.fromisoformat(data.today)
        targets: list[tuple[str, str, str, str]] = []
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return data
            dates = self._apply_retention(data, cfg)
            for site in data.sites:
                rule = cfg.retention_rules.get(site.id)
                if rule is not None and not rule.enabled:
                    continue
                if site.retention and site.retention.state == "disabled":
                    continue
                if not site._account or not site._userid:
                    continue
                record = dates.get(site._account)
                checked = (
                    record.get("profile_checked_at", "")
                    if isinstance(record, dict)
                    else ""
                )
                if checked_on(checked, today):
                    continue
                targets.append((site.id, site._account, site._userid, site._username))
        if not targets:
            return data

        def load(
            target: tuple[str, str, str, str],
        ) -> tuple[str, str, ProfileResult | None]:
            site_id, account, userid, username = target
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return account, site_id, None
            try:
                return (
                    account,
                    site_id,
                    self._read_site_profile(site_id, userid, username, today),
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                return account, site_id, None

        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(load, targets))
        if not any(
            result and (result.day or result.parked is not None)
            for _, _, result in outcomes
        ):
            return data
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return data
            fresh = collect(cfg, 1, now)
            dates = self._apply_retention(fresh, cfg)
            by_id = {site.id: site for site in fresh.sites}
            checked_at = today.isoformat() + now.isoformat(timespec="seconds")[10:]
            changed = False
            for account, site_id, result in outcomes:
                if not result or (not result.day and result.parked is None):
                    continue
                current = by_id.get(site_id)
                if not current or current._account != account:
                    continue
                record = dates.get(account)
                updated = dict(record) if isinstance(record, dict) else {}
                save_profile(updated, result, checked_at)
                dates[account] = updated
                changed = True
            if changed:
                self.save_data(key="retention-dates", value=dates)
                return fresh
        return data

    def _remind(self, generation: int) -> None:
        cfg = self._cfg
        if self._stopped or generation != self._generation or not cfg.retention:
            return
        now = plugin_now()
        data = collect(cfg, 1, now)
        today = date.fromisoformat(data.today)
        with self._retention_lock:
            records = self._rule_records()
        due = [
            s
            for s in data.sites
            if s._policy_key
            and RuleCache.load(records.get(s._policy_key)).attempted != today
        ]
        if due:
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda s: self._update_rules(s, cfg, today), due))
        data = self._prewarm_profiles(data, cfg, generation, now)
        if not cfg.retention_notify:
            return
        targets: list[tuple[str, str, str, str]] = []
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            dates = self._apply_retention(data, cfg)
            for site in data.sites:
                status = site.retention
                if not status or not site._account or not site._userid:
                    continue
                if not status.stage(cfg.retention_days):
                    continue
                record = dates.get(site._account)
                checked = (
                    record.get("profile_checked_at", "")
                    if isinstance(record, dict)
                    else ""
                )
                if checked_on(checked, today):
                    continue
                targets.append((site.id, site._account, site._userid, site._username))
        if targets:

            def load(
                target: tuple[str, str, str, str],
            ) -> tuple[str, str, ProfileResult | None]:
                site_id, account, userid, username = target
                if (
                    self._stopped
                    or generation != self._generation
                    or cfg is not self._cfg
                ):
                    return account, site_id, None
                try:
                    return (
                        account,
                        site_id,
                        self._read_site_profile(site_id, userid, username, today),
                    )
                except (OSError, ValueError, TypeError, RuntimeError):
                    return account, site_id, None

            with ThreadPoolExecutor(max_workers=3) as pool:
                outcomes = list(pool.map(load, targets))
            if any(
                result and (result.day or result.parked is not None)
                for _, _, result in outcomes
            ):
                with self._retention_lock:
                    if (
                        self._stopped
                        or generation != self._generation
                        or cfg is not self._cfg
                    ):
                        return
                    fresh = collect(cfg, 1, now)
                    dates = self._apply_retention(fresh, cfg)
                    by_id = {site.id: site for site in fresh.sites}
                    checked_at = now.isoformat(timespec="seconds")
                    changed = False
                    for account, site_id, result in outcomes:
                        if not result or (not result.day and result.parked is None):
                            continue
                        current_site = by_id.get(site_id)
                        if not current_site or current_site._account != account:
                            continue
                        record = dates.get(account)
                        updated = dict(record) if isinstance(record, dict) else {}
                        save_profile(updated, result, checked_at)
                        dates[account] = updated
                        changed = True
                    if changed:
                        self.save_data(key="retention-dates", value=dates)
                        data = fresh
        # 同一实例仅允许一个提醒批次投递，刷新快照不需要等待通知渠道。
        if not self._notice_lock.acquire(blocking=False):
            return
        try:
            self._send_notices(data, cfg, generation)
        finally:
            self._notice_lock.release()

    def _send_notices(self, data: Snapshot, cfg: Preferences, generation: int) -> None:
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            self._apply_retention(data, cfg)
            saved = self.get_data(key="retention-notices") or {}
            sent = saved if isinstance(saved, dict) else {}
            changes: dict[str, str] = {}
            entries: list[tuple[int, list[str]]] = []
            for site in data.sites:
                status = site.retention
                if not status:
                    continue
                stage = status.stage(cfg.retention_days)
                account = site._account or f"unknown-{site.id}"
                zero_key = f"zero:{account}"
                if status.zero_warning and sent.get(zero_key) != status.zero_warning:
                    entries.append((0, zero_notice(site.name, status.zero_due)))
                    changes[zero_key] = status.zero_warning
                marker = f"{status.due}:{stage}"
                if not stage or sent.get(account) == marker:
                    continue
                entries.append(
                    (
                        status.remaining if status.remaining is not None else 9999,
                        retention_notice(site.name, status),
                    )
                )
                changes[account] = marker
            if not entries or self._stopped or generation != self._generation:
                return
        body = "\n".join(
            line
            for _, group in sorted(entries, key=lambda item: item[0])
            for line in group
        )
        self.post_message(
            mtype=MessageType.Plugin,
            title=f"🛡️ 保号提醒 {data.today[5:]}",
            text=body,
        )
        with self._retention_lock:
            if self._stopped or generation != self._generation or cfg is not self._cfg:
                return
            current = self.get_data(key="retention-notices")
            merged = dict(current) if isinstance(current, dict) else {}
            merged.update(changes)
            self.save_data(key="retention-notices", value=merged)
