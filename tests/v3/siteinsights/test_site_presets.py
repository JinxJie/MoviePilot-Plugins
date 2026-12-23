from datetime import date
from types import SimpleNamespace

from app.plugins.siteinsights import levels, official
from app.plugins.siteinsights.policy import RuleCache, assess
from app.plugins.siteinsights.retention import fingerprint
from app.plugins.siteinsights.statistics import Preferences, Site

TODAY = date(2026, 12, 16)


def station(level: str, domain: str) -> Site:
    site = Site(id="1", name="一站", url=f"https://{domain}/")
    site._domain = domain
    site._policy_key = fingerprint(site.id, domain)
    site._account = "account-1"
    site._retention_level = level
    return site


def host(domain: str) -> SimpleNamespace:
    return SimpleNamespace(
        url=f"https://{domain}/", cookie="test=fake", ua="agent", proxy=False
    )


def api_host(url: str) -> SimpleNamespace:
    return SimpleNamespace(
        url=url, cookie="", apikey="api-key", ua="agent", proxy=False
    )


def test_presets_parse_levels_and_match_site_level_names():
    cats = levels.preset_levels("pterclub.net")
    frogs = levels.preset_levels("www.qingwapt.com")
    fans = levels.preset_levels("discfan.net")
    mteam = levels.preset_levels("kp.m-team.cc")
    cola = levels.preset_levels("www.colapt.com")
    stage = levels.preset_levels("www.stageabove.top")
    assert cats and len(cats) == 17
    assert frogs and len(frogs) == 17
    assert fans and len(fans) == 16
    assert mteam and len(mteam) == 17
    assert levels.match_current(mteam, "Ultimate User") == 8
    assert levels.match_current(mteam, "總督") == 8
    assert levels.match_current(mteam, "府尹") == 7
    assert cola and len(cola) == 7
    assert levels.match_current(cola, "迷你罐") == 0
    assert levels.match_current(cola, "经典罐") == 1
    assert levels.match_current(cola, "可乐大亨") == 6
    assert cola[1].upload == 50 * 1024**3 and cola[1].snatches == 5
    assert stage and len(stage) == 18
    assert levels.match_current(stage, "Elite User") == 3
    assert levels.match_current(stage, "Stage Master") == 9
    assert levels.match_current(stage, "VIP") == 10
    assert levels.match_current(stage, "Staff Leader") == 17
    assert stage[3].weeks == 8 and stage[3].seed_points == 80000
    assert stage[3].download == 120 * 1024**3 and stage[3].ratio == 1.55
    assert stage[3].downgrade_ratio == 1.45
    assert stage[10].group_type == "vip"
    assert stage[13].group_type == "manager" and stage[16].group_type == "manager"
    assert levels.match_current(cats, "伯曼猫 USER") == 1
    assert levels.match_current(cats, "四川简州猫 NEXUS MASTER") == 9
    assert levels.match_current(frogs, "User") == 1
    assert levels.match_current(frogs, "妙蛙花") == 6
    assert levels.match_current(fans, "Crazy User") == 4
    assert levels.match_current(fans, "化神") == 6
    entries, title, url, error = levels.read_level_rules(host("pterclub.net"))
    assert len(entries) == 17 and title and url and not error
    # 馒头使用 API Key、无网页 Cookie，仍能读取内置等级预设。
    entries, title, url, error = levels.read_level_rules(
        api_host("https://kp.m-team.cc/")
    )
    assert len(entries) == 17 and "M-Team" in title and url and not error
    # 可乐PT 同样使用 API Key，读取内置等级预设。
    entries, title, url, error = levels.read_level_rules(
        api_host("https://www.colapt.com/")
    )
    assert len(entries) == 7 and "等级" in title and url and not error
    # 戏台之上使用 API Key，读取内置等级预设。
    entries, title, url, error = levels.read_level_rules(
        api_host("https://www.stageabove.top/")
    )
    assert len(entries) == 18 and "等级" in title and url and not error


def test_presets_provide_official_retention_rules_without_network():
    cases = {
        "pterclub.net": ("Nexus Master", 60, 7, "禁用"),
        "qingwapt.com": ("Veteran User", 90, 7, "封禁"),
        "discfan.net": ("Veteran User", 150, 7, "删除"),
        "kp.m-team.cc": ("Extreme User", 40, 5, "删除"),
        "www.colapt.com": ("可乐大亨", 60, None, "降级或停用"),
    }
    for domain, (level, normal, zero, action) in cases.items():
        site = (
            api_host(f"https://{domain}/")
            if domain in ("kp.m-team.cc", "www.colapt.com")
            else host(domain)
        )
        result = official.read_official(site)
        assert result is not None and not result.conflict
        assert result.exempt_min_level == level
        assert result.normal_days == normal and result.zero_days == zero
        assert result.action == action and result.sources


def test_preset_level_order_qualifies_retention_levels():
    cases = [
        ("pterclub.net", "伯曼猫 USER", "四川简州猫 NEXUS MASTER"),
        ("qingwapt.com", "User", "妙蛙花"),
        ("discfan.net", "Crazy User", "化神"),
        ("kp.m-team.cc", "捕頭 Power User", "Ultimate User"),
        ("www.colapt.com", "迷你罐", "可乐大亨"),
    ]
    for domain, lower, higher in cases:
        site = (
            api_host(f"https://{domain}/")
            if domain in ("kp.m-team.cc", "www.colapt.com")
            else host(domain)
        )
        result = official.read_official(site)
        cache = RuleCache(rules=result, verified=TODAY)
        order = levels.preset_level_order(domain)
        low = assess(
            station(lower, domain),
            TODAY,
            Preferences(),
            {"profile": "2026-12-10"},
            cache,
            level_order=order,
        )
        high = assess(
            station(higher, domain),
            TODAY,
            Preferences(),
            {"profile": "2026-12-10"},
            cache,
            level_order=order,
        )
        assert low.state == "ok" and "缺少等级顺序" not in low.policy_note
        assert high.state == "exempt"
        assert high.policy_source == "站点官方规则"
