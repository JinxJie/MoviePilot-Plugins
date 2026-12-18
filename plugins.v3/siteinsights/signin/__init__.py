"""Auto sign-in and simulated login for SiteInsights."""

from .runner import (
    ALL_SITES,
    HISTORY_DAYS,
    RANDOM_SCHEDULE_KEY,
    SigninDayRecord,
    SigninHistory,
    SigninRunRequest,
    SigninSiteHistory,
    SigninStatus,
    build_history,
    execute,
    login_site,
    random_schedule,
    resolve_selected,
    signin_site,
    site_infos,
    status_of,
)

__all__ = [
    "ALL_SITES",
    "HISTORY_DAYS",
    "RANDOM_SCHEDULE_KEY",
    "SigninDayRecord",
    "SigninHistory",
    "SigninRunRequest",
    "SigninSiteHistory",
    "SigninStatus",
    "build_history",
    "execute",
    "login_site",
    "random_schedule",
    "resolve_selected",
    "signin_site",
    "site_infos",
    "status_of",
]
