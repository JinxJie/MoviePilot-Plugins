"""Automatic system health and network connectivity checks for SiteInsights."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing, suppress
from time import monotonic
from typing import Any

from app.sdk.config import settings
from app.sdk.network import RequestUtils

from .redaction import redact_sensitive_text
from .reports import NOTICE_WIDTH, clip, notice_len, wrap_detail

NETWORK_TARGETS: tuple[dict[str, Any], ...] = (
    {
        "name": "api.themoviedb.org",
        "url": "https://api.themoviedb.org/",
        "proxy": True,
    },
    {
        "name": "api.telegram.org",
        "url": "https://api.telegram.org/",
        "proxy": True,
    },
    {
        "name": "qyapi.weixin.qq.com",
        "url": "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
        "proxy": False,
    },
    {
        "name": "frodo.douban.com",
        "url": "https://frodo.douban.com/",
        "proxy": False,
    },
    {
        "name": "github.com",
        "url": "https://github.com/",
        "proxy": True,
    },
    {
        "name": "raw.githubusercontent.com",
        "url": "https://raw.githubusercontent.com/",
        "proxy": True,
    },
)


def _issue_detail(issue: Any) -> str:
    if isinstance(issue, dict):
        error = issue.get("error") or issue.get("detail") or issue.get("message") or ""
        errors = issue.get("instance_errors") or issue.get("errors") or {}
        if isinstance(errors, dict) and errors:
            text = "；".join(f"{key}: {value}" for key, value in errors.items())
            return redact_sensitive_text(
                "；".join(part for part in (str(error), text) if part)
            )
        return redact_sensitive_text(error or issue)
    return redact_sensitive_text(issue)


def _issue_name(issue: Any) -> str:
    if isinstance(issue, dict):
        for key in ("name", "module_name", "module_id", "id"):
            value = issue.get(key)
            if value:
                return str(value)
    return "宿主模块"


def check_system_modules(manager: Any) -> list[dict[str, Any]]:
    """Inspect host module lifecycle health without running network-heavy module tests."""
    inspector = getattr(manager, "get_unhealthy_module_issues", None)
    if callable(inspector):
        try:
            issues = list(inspector() or [])
        except Exception as error:  # noqa: BLE001
            return [
                {
                    "id": "module-manager",
                    "name": "宿主模块",
                    "ok": False,
                    "detail": redact_sensitive_text(error),
                }
            ]
        if not issues:
            return [
                {"id": "host-modules", "name": "宿主模块", "ok": True, "detail": "正常"}
            ]
        results: list[dict[str, Any]] = []
        for issue in issues:
            results.append(
                {
                    "id": str(
                        issue.get("id") or issue.get("module_id") or "host-module"
                    )
                    if isinstance(issue, dict)
                    else "host-module",
                    "name": _issue_name(issue),
                    "ok": False,
                    "detail": _issue_detail(issue) or "模块初始化或运行异常",
                }
            )
        return results
    # 旧宿主没有生命周期诊断接口时只检查模块列表，不调用可能阻塞的网络测试。
    try:
        modules = manager.get_modules() or {}
    except Exception as error:  # noqa: BLE001
        return [
            {
                "id": "module-manager",
                "name": "宿主模块",
                "ok": False,
                "detail": redact_sensitive_text(error),
            }
        ]
    return [
        {
            "id": "host-modules",
            "name": "宿主模块",
            "ok": True,
            "detail": f"已加载 {len(dict(modules))} 个模块",
        }
    ]


def check_network_connectivity(
    *,
    proxies: dict[str, str] | None = None,
    ua: str = "",
    timeout: float = 8,
    client_factory: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Check common MoviePilot dependencies; any HTTP response below 500 counts as reachable."""
    factory = client_factory or RequestUtils
    user_agent = ua or str(getattr(settings, "USER_AGENT", "") or "")
    results: list[dict[str, Any]] = []
    for target in NETWORK_TARGETS:
        name = str(target["name"])
        url = str(target["url"])
        target_proxies = proxies if target.get("proxy") else None
        started = monotonic()
        response = None
        try:
            with closing(
                factory(
                    ua=user_agent,
                    proxies=target_proxies,
                    timeout=timeout,
                    verify=True,
                )
            ) as client:
                response = client.get_res(url, allow_redirects=True)
                elapsed = round((monotonic() - started) * 1000)
                status = getattr(response, "status_code", None)
                if response is not None and isinstance(status, int) and status < 500:
                    results.append(
                        {
                            "name": name,
                            "ok": True,
                            "detail": f"{elapsed}ms · HTTP {status}",
                            "elapsed_ms": elapsed,
                        }
                    )
                elif response is not None and isinstance(status, int):
                    results.append(
                        {
                            "name": name,
                            "ok": False,
                            "detail": f"HTTP {status}",
                            "elapsed_ms": elapsed,
                        }
                    )
                else:
                    results.append(
                        {
                            "name": name,
                            "ok": False,
                            "detail": "网络连接失败",
                            "elapsed_ms": elapsed,
                        }
                    )
        except Exception as error:  # noqa: BLE001
            elapsed = round((monotonic() - started) * 1000)
            results.append(
                {
                    "name": name,
                    "ok": False,
                    "detail": redact_sensitive_text(error) or "网络连接失败",
                    "elapsed_ms": elapsed,
                }
            )
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
    return results


def _diagnosis_lines(
    title: str, failed: list[dict[str, Any]], fallback: str
) -> list[str]:
    lines = [f"{title}：{'异常' if failed else '正常'}"]
    for item in failed:
        detail = " ".join(str(item.get("detail") or "").split())
        head = f"- {item.get('name') or fallback}"
        row = f"{head}：{detail}" if detail else head
        if notice_len(row) <= NOTICE_WIDTH:
            lines.append(row)
        else:
            lines.append(clip(head, NOTICE_WIDTH))
            lines.extend(wrap_detail(detail, indent="  "))
    return lines


def build_diagnosis_message(
    module_results: list[dict[str, Any]],
    network_results: list[dict[str, Any]],
) -> tuple[bool, str]:
    """Return (has_issue, text) with concise failure details and no normal noise."""
    module_failed = [item for item in module_results if not item.get("ok")]
    network_failed = [item for item in network_results if not item.get("ok")]
    has_issue = bool(module_failed or network_failed)
    lines: list[str] = []
    if module_results:
        lines.extend(_diagnosis_lines("系统健康检查", module_failed, "未知模块"))
    if network_results:
        lines.extend(_diagnosis_lines("网络连通性测试", network_failed, "未知地址"))
    return has_issue, redact_sensitive_text("\n".join(lines))
