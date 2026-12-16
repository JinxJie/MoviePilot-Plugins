"""插件网络请求的代理选择。"""

from __future__ import annotations

from typing import Any

from app.sdk.config import settings


def proxy_for(site: Any, use_system_proxy: bool = False) -> Any:
    """站点开启代理或插件开启系统代理时使用宿主系统代理。"""
    if use_system_proxy or bool(getattr(site, "proxy", False)):
        value = getattr(settings, "PROXY", None)
        if isinstance(value, str):
            return value.strip() or None
        return value or None
    return None
