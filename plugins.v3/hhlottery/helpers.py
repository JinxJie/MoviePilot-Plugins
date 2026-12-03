"""V3 站点 Cookie 入口及兼容旧配置的域名、数字处理。"""


def _load_site_oper():
    """延迟读取 V3 原生站点 Oper，不再探测 V2 兼容路径。"""
    from app.db.oper.site import SiteOper

    return SiteOper


def _short_domain(host: str) -> str:
    """保留 V2 站点域名匹配规则。"""
    text = (host or "").strip().lower()
    text = (
        text.split("://")[-1].split("/")[0].split("?")[0].split("@")[-1].split(":")[0]
    )
    parts = [part for part in text.split(".") if part]
    return ".".join(parts[-2:]) if len(parts) >= 2 else text


def _number(value, default, cast=float):
    """空或无效配置使用旧版默认值，合法的零值保持不变。"""
    if value is None:
        return default
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return default
    try:
        return cast(value)
    except (TypeError, ValueError, OverflowError):
        return default
