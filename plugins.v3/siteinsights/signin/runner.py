"""Ported AutoSignIn execution core for SiteInsights."""

from __future__ import annotations

import importlib
import pkgutil
import random
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from threading import Event
from typing import Any, Literal
from urllib.parse import urljoin

from app.db.oper.site import SiteOper
from app.schemas.types import EventType, MessageType
from app.sdk.config import settings
from app.sdk.events import eventmanager
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.string import StringUtils
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from ..clock import plugin_now
from ..notifications import notice_type_kwargs
from ..redaction import redact_sensitive_text
from ..site_requests import site_slot
from . import sites as sites_package
from .compat import PlaywrightHelper, secure_url, under_challenge
from .result import (
    SiteResult,
    has_login_evidence,
    has_login_form,
    has_signin_evidence,
)
from .sites import _ISiteSigninHandler

ALL_SITES = "all"
HISTORY_DAYS = 14
RANDOM_SCHEDULE_KEY = "signin-random-schedule"
RANDOM_EXECUTIONS = 2
RANDOM_BEGIN_HOUR = 9
RANDOM_END_HOUR = 23
_HANDLERS: list[type[_ISiteSigninHandler]] | None = None
DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class SigninStatus(BaseModel):
    started: bool = False
    running: bool = False
    total: int = 0
    done: int = 0
    failed: int = 0
    current: str = ""
    mode: str = ""
    started_at: str = ""
    finished_at: str = ""
    message: str = ""


class SigninRunRequest(BaseModel):
    mode: Literal["signin", "login", "both"] = "both"
    sites: list[str] | None = None
    clean: bool = False


class SigninDayRecord(BaseModel):
    site_id: str = ""
    site: str = ""
    date: str = ""
    label: str = ""
    type: str = ""
    status: str = ""
    success: bool = False
    logged_in: bool = False


class SigninSiteHistory(BaseModel):
    site_id: str = ""
    site: str = ""
    signin: list[SigninDayRecord] = Field(default_factory=list)
    login: list[SigninDayRecord] = Field(default_factory=list)


class SigninHistory(BaseModel):
    today: str = ""
    dates: list[dict[str, str]] = Field(default_factory=list)
    sites: list[SigninSiteHistory] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)
    status: SigninStatus = Field(default_factory=SigninStatus)
    signin_sites: list[str] = Field(default_factory=list)
    login_sites: list[str] = Field(default_factory=list)


def status_of(plugin: Any) -> SigninStatus:
    state = getattr(plugin, "_signin_state", None)
    if isinstance(state, SigninStatus):
        return state.model_copy(deep=True)
    return SigninStatus()


def _valid(plugin: Any, generation: int | None, cancel: Event | None = None) -> bool:
    if getattr(plugin, "_stopped", True):
        return False
    if generation is not None and getattr(plugin, "_generation", 0) != generation:
        return False
    return not (cancel is not None and cancel.is_set())


def update_state(
    plugin: Any,
    *,
    generation: int | None = None,
    cancel: Event | None = None,
    **fields: Any,
) -> None:
    if not _valid(plugin, generation, cancel):
        return
    lock = getattr(plugin, "_signin_lock", None)
    if lock is not None:
        with lock:
            state = getattr(plugin, "_signin_state", None)
            if not isinstance(state, SigninStatus):
                state = SigninStatus()
                plugin._signin_state = state
            for key, value in fields.items():
                setattr(state, key, value)
    else:
        state = getattr(plugin, "_signin_state", None)
        if not isinstance(state, SigninStatus):
            state = SigninStatus()
            plugin._signin_state = state
        for key, value in fields.items():
            setattr(state, key, value)


def _request_ua(site_info: dict[str, Any]) -> str:
    site_ua = str(site_info.get("ua") or "").strip()
    configured = str(getattr(settings, "SITE_USER_AGENT", "") or "").strip()
    default = str(getattr(settings, "USER_AGENT", "") or "").strip()
    if site_ua and site_ua != default:
        return site_ua
    return configured or site_ua or default or DEFAULT_BROWSER_UA


def _page_headers(ua: Any, *, referer: str = "") -> dict[str, str]:
    """模拟浏览器请求头，避免缺少 Referer/Accept 或 GET 携带表单 Content-Type 被站点 WAF 403。"""
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "User-Agent": str(ua or "").strip() or DEFAULT_BROWSER_UA,
    }
    if referer:
        headers["Referer"] = referer
    return headers


def _with_site_ua(site_info: dict[str, Any]) -> dict[str, Any]:
    resolved = _request_ua(site_info)
    if not resolved or str(site_info.get("ua") or "").strip() == resolved:
        return site_info
    copied = dict(site_info)
    copied["ua"] = resolved
    return copied


def _secure_site_info(site_info: dict[str, Any] | None) -> dict[str, Any] | None:
    if not site_info:
        return None
    copied = _with_site_ua(site_info)
    url = secure_url(str(copied.get("url") or ""))
    if not url:
        return None
    copied["url"] = url
    return copied


def _custom_sites(plugin: Any) -> list[dict[str, Any]]:
    try:
        config = plugin.get_config("CustomSites")
    except (RuntimeError, TypeError, AttributeError, ValueError):
        return []
    if not isinstance(config, dict) or not config.get("enabled"):
        return []
    raw = config.get("sites")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def _site_info_from_site(site: Any, builtin: bool = True) -> dict[str, Any] | None:
    domain = str(getattr(site, "domain", "") or "").strip()
    url = str(getattr(site, "url", "") or "").strip()
    if not url and domain:
        url = f"https://{domain}/"
    url = secure_url(url)
    if not url:
        return None
    site_id = getattr(site, "id", None)
    if site_id is None:
        site_id = getattr(site, "domain", domain)
    return {
        "id": str(site_id),
        "name": str(getattr(site, "name", "") or domain or url),
        "url": url,
        "domain": domain,
        "cookie": str(getattr(site, "cookie", "") or ""),
        "ua": str(getattr(site, "ua", "") or ""),
        "apikey": str(getattr(site, "apikey", "") or ""),
        "token": str(getattr(site, "token", "") or ""),
        "proxy": bool(getattr(site, "proxy", False)),
        "render": bool(getattr(site, "render", False)),
        "timeout": int(getattr(site, "timeout", 0) or 0) or None,
        "public": False if builtin else bool(getattr(site, "public", False)),
        "builtin": builtin,
    }


def site_infos(plugin: Any) -> list[dict[str, Any]]:
    try:
        active = sorted(
            SiteOper().list_active(), key=lambda item: getattr(item, "id", 0)
        )
    except (SQLAlchemyError, RuntimeError, AttributeError, TypeError, ValueError):
        active = []
    infos: list[dict[str, Any]] = []
    seen: set[str] = set()
    for site in active:
        info = _site_info_from_site(site)
        if not info or info["id"] in seen:
            continue
        seen.add(info["id"])
        infos.append(info)
    for custom in _custom_sites(plugin):
        site_id = custom.get("id") or custom.get("domain")
        if site_id is None or str(site_id) in seen:
            continue
        domain = str(custom.get("domain") or "").strip()
        url = str(custom.get("url") or "").strip()
        if not url and domain:
            url = domain
        url = secure_url(url)
        if not url:
            continue
        seen.add(str(site_id))
        infos.append(
            {
                "id": str(site_id),
                "name": str(custom.get("name") or domain or url),
                "url": url,
                "domain": domain,
                "cookie": str(custom.get("cookie") or ""),
                "ua": str(custom.get("ua") or ""),
                "apikey": str(custom.get("apikey") or ""),
                "token": str(custom.get("token") or ""),
                "proxy": bool(custom.get("proxy", False)),
                "render": bool(custom.get("render", False)),
                "timeout": int(custom.get("timeout", 0) or 0) or None,
                "public": bool(custom.get("public", False)),
                "builtin": False,
            }
        )
    return infos


def resolve_selected(
    selected: list[str] | None, infos: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not selected:
        return []
    if ALL_SITES in selected:
        return [info for info in infos if not info.get("public")]
    wanted = {str(item) for item in selected}
    return [info for info in infos if str(info["id"]) in wanted]


def _handlers() -> list[type[_ISiteSigninHandler]]:
    global _HANDLERS
    if _HANDLERS is not None:
        return _HANDLERS
    result: list[type[_ISiteSigninHandler]] = []
    for module_info in sorted(
        pkgutil.iter_modules(sites_package.__path__), key=lambda item: item.name
    ):
        if module_info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(
                f"{sites_package.__name__}.{module_info.name}"
            )
        except Exception as error:  # noqa: BLE001
            logger.warning(f"签到站点模块加载失败 {module_info.name}: {error}")
            continue
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, _ISiteSigninHandler)
                and value is not _ISiteSigninHandler
                and hasattr(value, "match")
            ):
                result.append(value)
    _HANDLERS = result
    return result


def _build_handler(url: str) -> type[_ISiteSigninHandler] | None:
    for handler in _handlers():
        try:
            if handler.match(url):
                return handler
        except Exception as error:  # noqa: BLE001
            logger.error(f"站点签到模块匹配失败：{error}")
    return None


def _site_result(site_name: str, state: bool, message: str, action: str) -> SiteResult:
    message = redact_sensitive_text(str(message or "").strip())
    success = state is True and bool(message)
    if not message:
        message = f"{action}失败，未返回可确认的结果"
    elif not success and "失败" not in message:
        message = f"{action}失败：{message}"
    if success and action == "签到" and "登录成功" in message:
        return SiteResult(site_name, f"{message}（未执行签到）", False, True)
    return SiteResult(site_name, message, success, success)


def _mark_access(site_info: dict[str, Any], result: SiteResult, seconds: int) -> None:
    try:
        domain = StringUtils.get_url_domain(str(site_info.get("url") or ""))
        if not domain:
            return
        if result.completed:
            SiteOper().success(domain=domain, seconds=seconds)
        else:
            SiteOper().fail(domain)
    except (SQLAlchemyError, RuntimeError, AttributeError, TypeError, ValueError):
        pass


def _login_result(site_info: dict[str, Any], handler: Any) -> SiteResult:
    if handler and hasattr(handler, "login"):
        try:
            state, message = handler().login(site_info)
        except Exception as error:  # noqa: BLE001
            logger.warning(
                f"{site_info.get('name')} 模拟登录异常：{redact_sensitive_text(error)}"
            )
            state, message = False, f"模拟登录失败：{redact_sensitive_text(error)}"
    else:
        state, message = _login_base(site_info)
    return _site_result(str(site_info.get("name") or ""), state, message, "模拟登录")


def _login_base(site_info: dict[str, Any]) -> tuple[bool, str]:
    if not site_info:
        return False, "模拟登录失败，缺少站点信息"
    site = site_info.get("name")
    site_url = secure_url(str(site_info.get("url") or ""))
    cookie = str(site_info.get("cookie") or "")
    ua = site_info.get("ua")
    render = site_info.get("render")
    proxies = getattr(settings, "PROXY", None) if site_info.get("proxy") else None
    proxy_server = (
        getattr(settings, "PROXY_SERVER", None) if site_info.get("proxy") else None
    )
    timeout = site_info.get("timeout") or 60
    if not site_url or not cookie:
        logger.warning(f"未配置 {site} 的 HTTPS 站点地址或Cookie，无法登录")
        return False, "模拟登录失败，未配置 HTTPS 站点地址或Cookie"
    try:
        if "attendance.php" in site_url:
            site_url = urljoin(site_url, "./")
        if render:
            page_source = PlaywrightHelper().get_page_source(
                url=site_url,
                cookies=cookie,
                ua=ua,
                proxies=proxy_server,
                timeout=timeout,
            )
        else:
            res = RequestUtils(
                headers=_page_headers(ua, referer=site_url),
                cookies=cookie,
                proxies=proxies,
                timeout=timeout,
                verify=True,
            ).get_res(url=site_url)
            if res is None:
                return False, "模拟登录失败，无法打开网站！"
            if under_challenge(res.text):
                return False, "模拟登录失败，站点被Cloudflare防护，请打开站点浏览器仿真"
            if res.status_code != 200:
                return False, f"模拟登录失败，状态码：{res.status_code}！"
            page_source = res.text
        if not page_source:
            return False, "模拟登录失败，站点返回空页面"
        if under_challenge(page_source):
            return False, "模拟登录失败，无法通过Cloudflare！"
        if not has_login_evidence(page_source):
            if has_login_form(page_source):
                return False, "模拟登录失败，Cookie已失效"
            return False, "模拟登录失败，未识别到登录状态"
        return True, "模拟登录成功"
    except Exception as error:  # noqa: BLE001
        logger.warning(f"{site} 模拟登录失败：{redact_sensitive_text(error)}")
        return False, f"模拟登录失败：{redact_sensitive_text(error)}！"


def _signin_base(site_info: dict[str, Any]) -> SiteResult:
    if not site_info:
        return SiteResult("", "签到失败，缺少站点信息", False)
    site = str(site_info.get("name") or "")
    site_url = secure_url(str(site_info.get("url") or ""))
    cookie = str(site_info.get("cookie") or "")
    ua = site_info.get("ua")
    render = site_info.get("render")
    proxies = getattr(settings, "PROXY", None) if site_info.get("proxy") else None
    proxy_server = (
        getattr(settings, "PROXY_SERVER", None) if site_info.get("proxy") else None
    )
    timeout = site_info.get("timeout") or 60
    if not site_url or not cookie:
        logger.warning(f"未配置 {site} 的 HTTPS 站点地址或Cookie，无法签到")
        return SiteResult(site, "签到失败，未配置 HTTPS 站点地址或Cookie", False)
    try:
        checkin_url = (
            site_url
            if "attendance.php" in site_url
            else urljoin(site_url, "attendance.php")
        )
        if render:
            page_source = PlaywrightHelper().get_page_source(
                url=checkin_url,
                cookies=cookie,
                ua=ua,
                proxies=proxy_server,
                timeout=timeout,
            )
        else:
            res = RequestUtils(
                headers=_page_headers(ua, referer=site_url),
                cookies=cookie,
                proxies=proxies,
                timeout=timeout,
                verify=True,
            ).get_res(url=checkin_url)
            if res is None:
                return SiteResult(site, "签到失败，无法打开网站！", False)
            if under_challenge(res.text):
                return SiteResult(
                    site, "签到失败，站点被Cloudflare防护，请打开站点浏览器仿真", False
                )
            if res.status_code != 200:
                return SiteResult(site, f"签到失败，状态码：{res.status_code}！", False)
            page_source = res.text
        if not page_source:
            return SiteResult(site, "签到失败，站点返回空页面", False)
        if under_challenge(page_source):
            return SiteResult(site, "签到失败，无法通过Cloudflare！", False)
        if not has_login_evidence(page_source):
            return SiteResult(site, "签到失败，未识别到登录状态", False)
        if has_signin_evidence(page_source):
            return SiteResult(site, "签到成功", True, True)
        return SiteResult(site, "登录成功，签到未确认", False, True)
    except Exception as error:  # noqa: BLE001
        logger.warning(f"{site} 签到失败：{redact_sensitive_text(error)}")
        return SiteResult(site, f"签到失败：{redact_sensitive_text(error)}！", False)


def signin_site(site_info: dict[str, Any]) -> SiteResult:
    name = str(site_info.get("name") or "")
    site_info = _secure_site_info(site_info)
    if site_info is None:
        return SiteResult(name, "签到失败，站点地址不是有效的 HTTPS 地址", False)
    handler = _build_handler(str(site_info.get("url") or ""))
    start = plugin_now()
    if handler and hasattr(handler, "signin"):
        try:
            state, message = handler().signin(site_info)
        except Exception as error:  # noqa: BLE001
            logger.warning(
                f"{site_info.get('name')} 签到异常：{redact_sensitive_text(error)}"
            )
            state, message = False, f"签到失败：{redact_sensitive_text(error)}"
        result = _site_result(str(site_info.get("name") or ""), state, message, "签到")
    else:
        result = _signin_base(site_info)
    if not result.completed and not getattr(handler, "signin_is_login", False):
        login_result = _login_result(site_info, handler)
        if login_result.success:
            result = SiteResult(result.site_name, "登录成功，签到未确认", False, True)
        elif result.message != login_result.message:
            result = result._replace(
                message=f"{result.message}；{login_result.message}"
            )
    _mark_access(site_info, result, max(0, int((plugin_now() - start).total_seconds())))
    return result


def login_site(site_info: dict[str, Any]) -> SiteResult:
    name = str(site_info.get("name") or "")
    site_info = _secure_site_info(site_info)
    if site_info is None:
        return SiteResult(name, "模拟登录失败，站点地址不是有效的 HTTPS 地址", False)
    handler = _build_handler(str(site_info.get("url") or ""))
    start = plugin_now()
    result = _login_result(site_info, handler)
    _mark_access(site_info, result, max(0, int((plugin_now() - start).total_seconds())))
    return result


def _pending_sites(
    plugin: Any, mode: str, selected: list[dict[str, Any]], clean: bool
) -> list[dict[str, Any]]:
    today = plugin_now().date().isoformat()
    key = f"{mode}-{today}"
    history = {} if clean else plugin.get_data(key=key) or {}
    if not isinstance(history, dict) or not history:
        return selected
    results = history.get("results") or {}
    retry = [str(item) for item in history.get("retry") or []]
    done = [str(item) for item in history.get("do") or []]
    pending = []
    for site in selected:
        site_id = str(site["id"])
        record = results.get(site_id) if isinstance(results, dict) else None
        completed = isinstance(record, dict) and (
            bool(record.get("success")) or bool(record.get("logged_in"))
        )
        if site_id not in done or site_id in retry or not completed:
            pending.append(site)
    return pending


def _clip(text: str, limit: int = 14) -> str:
    value = " ".join(str(text).split())
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _notify(
    plugin: Any,
    run_mode: str,
    summaries: list[dict[str, Any]],
    privacy_names: dict[str, str] | None = None,
) -> None:
    cfg = plugin._cfg
    if not cfg.signin_notify or not summaries:
        return
    items = {str(item) for item in (cfg.signin_notify_items or [])}
    lines: list[str] = []
    failed: list[tuple[str, str]] = []
    unconfirmed = 0
    for item in summaries:
        mode = str(item.get("mode") or "签到")
        success = int(item.get("success", 0) or 0)
        failed_count = int(item.get("failed", 0) or 0)
        if mode == "签到":
            if "summary" in items:
                lines.append(_clip(f"签到 成功{success} 失败{failed_count}"))
            login_only = int(item.get("login_only", 0) or 0)
            retry = int(item.get("retry", 0) or 0)
            unconfirmed += login_only
            if "login_retry" in items and (login_only or retry):
                lines.append(_clip(f"仅登录{login_only} 待重试{retry}"))
        elif "summary" in items:
            lines.append(_clip(f"登录 成功{success} 失败{failed_count}"))
        for name, message in item.get("issues") or []:
            display = name
            if privacy_names is not None:
                display = privacy_names.get(str(name), "站点")
            failed.append((str(display), str(message)))
    if "failures" in items and failed:
        for name, _message in failed[:8]:
            lines.append(_clip(f"失败：{name}"))
        if len(failed) > 8:
            lines.append(_clip(f"另有{len(failed) - 8}站失败"))
    elif "unconfirmed" in items and unconfirmed:
        lines.append(_clip(f"签到未确认{unconfirmed}站，本轮结束"))
    elif not failed and "done" in items:
        lines.append("全部完成")
    if not lines:
        return
    try:
        plugin.post_message(
            mtype=MessageType.Plugin,
            title="✅ 站点数仓·自动签到",
            text=redact_sensitive_text("\n".join(lines)),
            **notice_type_kwargs("siteinsights_signin"),
        )
    except Exception as error:  # noqa: BLE001
        logger.warning(f"发送自动签到通知失败：{redact_sensitive_text(error)}")


def _run_mode(
    plugin: Any,
    mode: str,
    selected: list[dict[str, Any]],
    do_sites: list[dict[str, Any]],
    generation: int,
    cancel: Event | None = None,
    privacy_names: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    if not _valid(plugin, generation, cancel):
        return None
    cfg = plugin._cfg
    today = plugin_now().date().isoformat()
    key = f"{mode}-{today}"
    existing = plugin.get_data(key=key) or {}
    results = dict(existing.get("results") or {}) if isinstance(existing, dict) else {}
    selected_ids = [str(item["id"]) for item in selected]
    queue_cnt = max(1, min(int(getattr(cfg, "signin_queue_cnt", 5) or 5), 20))
    worker = signin_site if mode == "签到" else login_site
    builtin_ids = {
        str(info["id"])
        for info in do_sites
        if info.get("builtin") and str(info["id"]).isdigit()
    }
    retry_keyword = str(getattr(cfg, "signin_retry_keyword", "") or "").strip()
    retry_pattern: re.Pattern[str] | None = None
    if retry_keyword:
        try:
            retry_pattern = re.compile(retry_keyword)
        except re.error as error:
            logger.warning(f"自动签到重试关键词不是有效的正则表达式，已忽略：{error}")
            retry_pattern = None
    outcomes: dict[str, SiteResult] = {}
    update_state(
        plugin,
        generation=generation,
        cancel=cancel,
        total=len(do_sites),
        done=0,
        failed=0,
        current="",
    )
    done = 0
    failed = 0

    def run_one(site_info: dict[str, Any]) -> SiteResult:
        if not _valid(plugin, generation, cancel):
            return SiteResult(str(site_info.get("name") or ""), "任务已取消", False)
        try:
            with site_slot():
                return worker(site_info)
        except Exception as error:  # noqa: BLE001
            logger.warning(
                f"{site_info.get('name')} 任务异常：{redact_sensitive_text(error)}"
            )
            return SiteResult(
                str(site_info.get("name") or ""), f"{mode}失败：{error}", False
            )

    with ThreadPoolExecutor(max_workers=min(len(do_sites), queue_cnt)) as pool:
        futures = {pool.submit(run_one, site): site for site in do_sites}
        for future in as_completed(futures):
            if not _valid(plugin, generation, cancel):
                return None
            site = futures[future]
            try:
                result = future.result()
            except Exception as error:  # noqa: BLE001
                result = SiteResult(
                    str(site.get("name") or ""), f"{mode}失败：{error}", False
                )
            site_id = str(site["id"])
            outcomes[site_id] = result
            results[site_id] = {
                "site": result.site_name,
                "message": result.message,
                "success": result.success,
                "logged_in": result.logged_in,
            }
            done += 1
            if not result.completed:
                failed += 1
            current = result.site_name or str(site.get("name") or "")
            if privacy_names is not None:
                current = privacy_names.get(site_id, "站点")
            update_state(
                plugin,
                generation=generation,
                cancel=cancel,
                done=done,
                failed=failed,
                current=current,
            )

    if not _valid(plugin, generation, cancel):
        return None
    retry_sites: list[str] = []
    retry_messages: list[SiteResult] = []
    for site in do_sites:
        site_id = str(site["id"])
        result = outcomes.get(site_id)
        if result is None:
            continue
        matched = bool(retry_pattern and retry_pattern.search(result.message))
        if (not result.completed or matched) and site_id not in retry_sites:
            retry_sites.append(site_id)
        if matched:
            retry_messages.append(result)
        if (
            not result.completed
            and "Cookie已失效" in result.message
            and site_id in builtin_ids
            and _valid(plugin, generation, cancel)
        ):
            try:
                eventmanager.send_event(
                    EventType.PluginAction,
                    {"site_id": int(site_id), "action": "site_refresh"},
                )
            except (RuntimeError, TypeError, AttributeError, ValueError):
                pass
    plugin.save_data(
        key=key,
        value={"do": selected_ids, "retry": retry_sites, "results": results},
    )
    auto_cf = int(getattr(cfg, "signin_auto_cf", 0) or 0)
    if (
        auto_cf > 0
        and len(retry_messages) >= auto_cf
        and _valid(plugin, generation, cancel)
    ):
        try:
            eventmanager.send_event(
                EventType.PluginAction, {"action": "cloudflare_speedtest"}
            )
        except (RuntimeError, TypeError, AttributeError, ValueError):
            pass
    final_results = [
        outcomes[str(site["id"])] for site in do_sites if str(site["id"]) in outcomes
    ]
    done_ids = [str(site["id"]) for site in do_sites if str(site["id"]) in outcomes]
    failed_ids = [
        str(site["id"])
        for site in do_sites
        if str(site["id"]) in outcomes and not outcomes[str(site["id"])].completed
    ]
    issues: list[tuple[str, str]] = []
    for item in final_results:
        if item.completed:
            continue
        display = item.site_name
        if privacy_names is not None:
            matched_id = next(
                (sid for sid, name in privacy_names.items() if name == display), None
            )
            display = matched_id or "站点"
        issues.append((display, item.message))
    return {
        "mode": mode,
        "selected": len(selected_ids),
        "do": len(do_sites),
        "retry": len(retry_sites),
        "done_ids": done_ids,
        "failed_ids": failed_ids,
        "success": sum(1 for item in final_results if item.success),
        "login_only": sum(
            1 for item in final_results if item.logged_in and not item.success
        ),
        "failed": sum(1 for item in final_results if not item.completed),
        "issues": issues,
    }


def execute(
    plugin: Any,
    mode: str,
    sites_override: list[str] | None,
    clean: bool,
    generation: int,
    cancel: Event | None = None,
) -> None:
    """Run sign-in and/or simulated login for the selected sites."""
    if not _valid(plugin, generation, cancel):
        return
    started_at = plugin_now()
    modes = (
        ["签到", "登录"]
        if mode == "both"
        else (["签到"] if mode == "signin" else ["登录"])
    )
    try:
        infos = site_infos(plugin)
        cleanup_history(plugin, started_at.date())
        privacy_names = (
            _privacy_names(infos) if getattr(plugin._cfg, "privacy", False) else None
        )
        if clean:
            today = started_at.date().isoformat()
            for item in ("签到", "登录"):
                try:
                    plugin.del_data(key=f"{item}-{today}")
                except (RuntimeError, TypeError, ValueError, SQLAlchemyError):
                    pass
        plans: list[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]] = []
        for item in modes:
            if sites_override is not None:
                selected = resolve_selected(sites_override, infos)
            else:
                configured = (
                    plugin._cfg.signin_sites
                    if item == "签到"
                    else plugin._cfg.signin_login_sites
                )
                selected = resolve_selected(configured, infos)
            if not selected:
                continue
            pending = _pending_sites(plugin, item, selected, clean)
            if pending:
                plans.append((item, selected, pending))
        total = len({str(site["id"]) for _, _, pending in plans for site in pending})
        update_state(
            plugin,
            generation=generation,
            cancel=cancel,
            started=True,
            running=bool(plans),
            total=total,
            done=0,
            failed=0,
            current="",
            mode=mode,
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at="" if plans else started_at.isoformat(timespec="seconds"),
            message="正在执行自动签到…" if plans else "今日无需执行或未配置站点。",
        )
        summaries: list[dict[str, Any]] = []
        for item, selected, pending in plans:
            if not _valid(plugin, generation, cancel):
                break
            summary = _run_mode(
                plugin, item, selected, pending, generation, cancel, privacy_names
            )
            if summary:
                summaries.append(summary)
        if not _valid(plugin, generation, cancel):
            return
        if summaries:
            _notify(plugin, mode, summaries, privacy_names)
        done_ids: set[str] = set()
        failed_ids: set[str] = set()
        if plans:
            failed_by_mode: dict[str, set[str]] = {}
            for summary in summaries:
                done_ids.update(str(item) for item in summary.get("done_ids") or [])
                failed_by_mode[str(summary.get("mode") or "")] = {
                    str(item) for item in summary.get("failed_ids") or []
                }
            # 双模式按站点去重；失败数沿用签到结果，与页面统计卡片保持一致。
            primary = "签到" if "签到" in failed_by_mode else "登录"
            failed_ids = failed_by_mode.get(primary, set())
            message = f"任务完成：{len(done_ids)} 站，失败 {len(failed_ids)} 站"
        else:
            message = "今日无需执行或未配置站点。"
        update_state(
            plugin,
            generation=generation,
            cancel=cancel,
            running=False,
            current="",
            total=len(done_ids),
            done=len(done_ids),
            failed=len(failed_ids),
            finished_at=plugin_now().isoformat(timespec="seconds"),
            message=message,
        )
    except Exception as error:  # noqa: BLE001
        logger.error(f"自动签到任务异常：{error}")
        if _valid(plugin, generation, cancel):
            update_state(
                plugin,
                generation=generation,
                cancel=cancel,
                running=False,
                current="",
                finished_at=plugin_now().isoformat(timespec="seconds"),
                message=f"任务失败：{error}",
            )


def _date_label(day: Any) -> str:
    return f"{day.month}月{day.day}日"


def _privacy_names(infos: list[dict[str, Any]]) -> dict[str, str]:
    return {str(info["id"]): f"站点 {index}" for index, info in enumerate(infos, 1)}


def cleanup_history(plugin: Any, today: date | None = None) -> None:
    today = today or plugin_now().date()
    first = today - timedelta(days=HISTORY_DAYS - 1)
    try:
        data = plugin.get_data() or {}
    except (RuntimeError, TypeError, ValueError, SQLAlchemyError):
        return
    if isinstance(data, dict):
        keys = list(data)
    else:
        keys = [
            str(getattr(item, "key", ""))
            for item in data
            if isinstance(item, (dict, object))
        ]
    for key in keys:
        match = re.fullmatch(r"(?:签到|登录)-(\d{4}-\d{2}-\d{2})", str(key))
        if not match:
            continue
        try:
            day = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if day < first:
            try:
                plugin.del_data(key=str(key))
            except (RuntimeError, TypeError, ValueError, SQLAlchemyError):
                pass


def build_history(plugin: Any) -> SigninHistory:
    now = plugin_now()
    today = now.date()
    dates: list[dict[str, str]] = []
    date_labels: dict[str, str] = {}
    for offset in range(HISTORY_DAYS):
        day = today - timedelta(days=offset)
        date_text = day.isoformat()
        label = _date_label(day)
        dates.append({"date": date_text, "label": label})
        date_labels[date_text] = label
    infos = site_infos(plugin)
    cleanup_history(plugin, today)
    privacy = bool(getattr(plugin._cfg, "privacy", False))
    privacy_names = _privacy_names(infos)
    names = {
        str(info["id"]): (
            privacy_names.get(str(info["id"]), "站点") if privacy else str(info["name"])
        )
        for info in infos
    }
    records: dict[str, dict[str, list[SigninDayRecord]]] = {}
    for mode, field in (("签到", "signin"), ("登录", "login")):
        for date_info in reversed(dates):
            date_text = date_info["date"]
            history = plugin.get_data(key=f"{mode}-{date_text}")
            if not isinstance(history, dict):
                continue
            results = history.get("results") or {}
            retry = {str(item) for item in history.get("retry") or []}
            for site_id in history.get("do") or []:
                site_id = str(site_id)
                result = results.get(site_id) if isinstance(results, dict) else None
                if isinstance(result, dict):
                    status = str(result.get("message") or f"{mode}结果未确认")
                    success = bool(result.get("success"))
                    logged_in = bool(result.get("logged_in"))
                    if success and "登录成功" in status and mode == "签到":
                        status += "（未执行签到）"
                    name = names.get(site_id) or (
                        "站点" if privacy else str(result.get("site") or site_id)
                    )
                elif site_id in retry:
                    status, success, logged_in = "需要重试", False, False
                    name = names.get(site_id, site_id)
                else:
                    status, success, logged_in = f"{mode}结果未确认", False, False
                    name = names.get(site_id, site_id)
                bucket = records.setdefault(
                    site_id, {"signin": [], "login": [], "name": name}
                )
                bucket["name"] = name
                bucket[field].append(
                    SigninDayRecord(
                        site_id=site_id,
                        site=name,
                        date=date_text,
                        label=date_labels.get(date_text, date_text),
                        type=mode,
                        status=status,
                        success=success,
                        logged_in=logged_in,
                    )
                )
    configured = resolve_selected(
        list(plugin._cfg.signin_sites) + list(plugin._cfg.signin_login_sites), infos
    )
    for info in configured:
        site_id = str(info["id"])
        if site_id not in records:
            records[site_id] = {
                "signin": [],
                "login": [],
                "name": names.get(site_id, str(info["name"])),
            }
    sites: list[SigninSiteHistory] = []
    for site_id, bucket in sorted(
        records.items(), key=lambda item: (item[1]["name"], item[0])
    ):
        sites.append(
            SigninSiteHistory(
                site_id=site_id,
                site=str(bucket["name"]),
                signin=sorted(bucket["signin"], key=lambda r: r.date),
                login=sorted(bucket["login"], key=lambda r: r.date),
            )
        )
    today_history = plugin.get_data(key=f"签到-{today.isoformat()}") or {}
    summary = {
        "total": 0,
        "success": 0,
        "login_only": 0,
        "failed": 0,
        "retry": 0,
        "login_success": 0,
    }
    if isinstance(today_history, dict):
        summary["total"] = len(today_history.get("do") or [])
        summary["retry"] = len(today_history.get("retry") or [])
        for result in (today_history.get("results") or {}).values():
            if not isinstance(result, dict):
                continue
            if result.get("success"):
                summary["success"] += 1
            elif result.get("logged_in"):
                summary["login_only"] += 1
            else:
                summary["failed"] += 1
    login_today = plugin.get_data(key=f"登录-{today.isoformat()}") or {}
    if isinstance(login_today, dict):
        summary["login_success"] = sum(
            1
            for result in (login_today.get("results") or {}).values()
            if isinstance(result, dict) and result.get("success")
        )
    return SigninHistory(
        today=today.isoformat(),
        dates=dates,
        sites=sites,
        summary=summary,
        status=status_of(plugin),
        signin_sites=[str(item) for item in plugin._cfg.signin_sites],
        login_sites=[str(item) for item in plugin._cfg.signin_login_sites],
    )


def random_schedule(plugin: Any) -> list[datetime]:
    now = plugin_now()
    today = now.date().isoformat()
    saved = plugin.get_data(key=RANDOM_SCHEDULE_KEY) or {}
    if isinstance(saved, dict) and saved.get("date") == today:
        result = []
        for item in saved.get("times") or []:
            try:
                hour, minute = int(item["hour"]), int(item["minute"])
                if 0 <= hour <= 23 and 0 <= minute <= 59:
                    result.append(
                        now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    )
            except (KeyError, TypeError, ValueError):
                continue
        if result:
            return sorted(set(result))
    candidates = []
    start_hour = max(RANDOM_BEGIN_HOUR, now.hour)
    end_hour = RANDOM_END_HOUR - 1
    if start_hour > end_hour:
        logger.warning("当日已过随机签到窗口，未安排签到计划")
        return []
    for _ in range(100):
        hour = random.randint(start_hour, end_hour)
        minute = random.randint(0, 59)
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            continue
        if all(
            abs((candidate - other).total_seconds()) >= 120 * 60 for other in candidates
        ):
            candidates.append(candidate)
        if len(candidates) >= RANDOM_EXECUTIONS:
            break
    if not candidates:
        candidates = [now + timedelta(minutes=1)]
    candidates = sorted(candidates)
    plugin.save_data(
        key=RANDOM_SCHEDULE_KEY,
        value={
            "date": today,
            "times": [
                {"hour": item.hour, "minute": item.minute} for item in candidates
            ],
        },
    )
    return candidates
