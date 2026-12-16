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


def test_presets_parse_levels_and_match_site_level_names():
    cats = levels.preset_levels("pterclub.net")
    frogs = levels.preset_levels("www.qingwapt.com")
    fans = levels.preset_levels("discfan.net")
    assert cats and len(cats) == 17
    assert frogs and len(frogs) == 17
    assert fans and len(fans) == 16
    assert levels.match_current(cats, "伯曼猫 USER") == 1
    assert levels.match_current(cats, "四川简州猫 NEXUS MASTER") == 9
    assert levels.match_current(frogs, "User") == 1
    assert levels.match_current(frogs, "妙蛙花") == 6
    assert levels.match_current(fans, "Crazy User") == 4
    assert levels.match_current(fans, "化神") == 6
    entries, title, url, error = levels.read_level_rules(host("pterclub.net"))
    assert len(entries) == 17 and title and url and not error


def test_presets_provide_official_retention_rules_without_network():
    cases = {
        "pterclub.net": ("Nexus Master", 60, 7, "禁用"),
        "qingwapt.com": ("Veteran User", 90, 7, "封禁"),
        "discfan.net": ("Veteran User", 150, 7, "删除"),
    }
    for domain, (level, normal, zero, action) in cases.items():
        result = official.read_official(host(domain))
        assert result is not None and not result.conflict
        assert result.exempt_min_level == level
        assert result.normal_days == normal and result.zero_days == zero
        assert result.action == action and result.sources


def test_preset_level_order_qualifies_retention_levels():
    cases = [
        ("pterclub.net", "伯曼猫 USER", "四川简州猫 NEXUS MASTER"),
        ("qingwapt.com", "User", "妙蛙花"),
        ("discfan.net", "Crazy User", "化神"),
    ]
    for domain, lower, higher in cases:
        result = official.read_official(host(domain))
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
