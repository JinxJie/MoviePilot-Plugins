from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

from app.plugins import siteinsights as plugin
from app.plugins.siteinsights import levels
from app.plugins.siteinsights.levels import (
    LevelEntry,
    _parse_page,
    _parse_requirement,
    _parse_seed_points,
    match_current,
    read_seed_points,
)
from app.plugins.siteinsights.statistics import Site
from lxml import html as LH

FAQ = """
<table>
  <tr><td>Peasant</td><td></td><td>被降级的用户，他们有5天时间来提升分享率，否则他们会被踢。不能发表趣味盒内容；不能申请友情链接；不能上传字幕。</td></tr>
  <tr><td>User</td><td></td><td>新用户的默认级别。只能在每周六中午12点至每周日晚上11点59分发布种子。</td></tr>
  <tr><td>Power User</td><td></td><td>得到一个邀请名额；可以直接发布种子；可以查看NFO文档。</td></tr>
  <tr><td>Elite User</td><td></td><td>权限同Power User</td></tr>
  <tr><td>Veteran User</td><td></td><td>得到两个邀请名额；可以查看其它用户的评论、帖子历史。</td></tr>
  <tr><td>Nexus Master</td><td></td><td>得到五个邀请名额。Nexus Master及以上用户会永远保留账号。</td></tr>
  <tr><td>贵宾(VIP)</td><td></td><td>由管理员仔细斟酌后分配给他们认为对于站点某方面有特殊贡献的用户。</td></tr>
</table>
<table>
  <tr><td>Peasant</td><td></td><td>当以下情况时将被自动降至本级：如果你已经下载了超过64GB，你应该有大于0.5的分享率。</td></tr>
  <tr><td>Power User</td><td></td><td>必须注册至少4周，并且下载至少250G，分享率大于2，做种积分达到33,600。 当条件符合时将被自动提升。注意，无论何时，如果你的分享率低于1.9，你将自动降级。</td></tr>
  <tr><td>Elite User</td><td></td><td>必须注册至少8周，并且下载至少500G，分享率大于2.5，做种积分达到67,200。如果你的分享率低于2.4，你将自动降级。</td></tr>
  <tr><td>Veteran User</td><td></td><td>必须注册至少60周，并且下载至少2TB，分享率大于4，做种积分达到504,000。如果你的分享率低于3.9，你将自动降级。</td></tr>
  <tr><td>Nexus Master</td><td></td><td>必须注册至少120周，并且下载至少8TB，分享率大于6，做种积分达到1,008,000。如果你的分享率低于5.9，你将自动降级。</td></tr>
  <tr><td>贵宾(VIP)</td><td></td><td>由管理员分配。</td></tr>
</table>
"""

RULES = """
<div>
  升级至<b>Power User</b><br />
  注册时间超过4周，做种积分大于33600，下载量大于250GB，分享率大于2.0。如果你的分享率低于1.9，将被自动降级。<br /><br />
  升级至<b>Veteran User</b><br />
  注册时间超过60周，做种积分大于504000，下载量大于2TB，分享率大于4.0。如果你的分享率低于3.9，将被自动降级。<br />
</div>
"""


def test_faq_tables_parse_thresholds_privileges_and_downgrade():
    parsed = _parse_page(LH.fromstring(FAQ))
    names = [level.name for level in parsed]
    assert names == [
        "Peasant",
        "User",
        "Power User",
        "Elite User",
        "Veteran User",
        "Nexus Master",
    ]
    peasant = parsed[0]
    assert (
        peasant.weeks is None and peasant.ratio is None and peasant.seed_points is None
    )
    power = parsed[2]
    assert (power.weeks, power.download, power.ratio, power.seed_points) == (
        4,
        250 * 1024**3,
        2.0,
        33600,
    )
    assert power.downgrade_ratio == 1.9
    assert power.privileges == [
        "得到一个邀请名额",
        "可以直接发布种子",
        "可以查看NFO文档",
    ]
    veteran = parsed[4]
    assert veteran.weeks == 60
    assert veteran.download == 2 * 1024**4
    assert veteran.seed_points == 504000
    assert veteran.downgrade_ratio == 3.9
    assert veteran.privileges == [
        "得到两个邀请名额",
        "可以查看其它用户的评论、帖子历史",
    ]
    master = parsed[5]
    assert master.weeks == 120 and master.seed_points == 1008000
    assert master.ratio == 6.0 and master.downgrade_ratio == 5.9


def test_rules_paragraphs_parse_upgrade_blocks():
    parsed = _parse_page(LH.fromstring(RULES))
    assert [level.name for level in parsed] == ["Power User", "Veteran User"]
    veteran = parsed[1]
    assert veteran.weeks == 60
    assert veteran.download == 2 * 1024**4
    assert veteran.seed_points == 504000
    assert veteran.ratio == 4.0
    assert veteran.downgrade_ratio == 3.9


def test_requirement_variants_units_days_and_upload():
    req = _parse_requirement(
        "必须注册至少80周，并且上传至少13.5TB，下载至少3TB，分享率大于4.5，做种积分达到672,000。"
    )
    assert req is not None
    assert req.weeks == 80
    assert req.upload == 13.5 * 1024**4
    assert req.download == 3 * 1024**4
    assert req.ratio == 4.5
    assert req.seed_points == 672000
    days = _parse_requirement("必须注册已至少35天，分享率在1.0以上，做种积分达到 8.4万")
    assert days is not None
    assert days.weeks == 5 and days.seed_points == 84000 and days.ratio == 1.0
    assert _parse_requirement("权限同Power User") is None
    assert (
        _parse_requirement("被降级的用户，他们有5天时间来提升分享率，否则他们会被踢。")
        is None
    )


def test_match_current_normalizes_level_names():
    entries = [
        LevelEntry(name="Power User"),
        LevelEntry(name="Veteran User"),
        LevelEntry(name="Nexus Master"),
    ]
    assert match_current(entries, "VeteranUser") == 1
    assert match_current(entries, "NexusMaster") == 2
    assert match_current([LevelEntry(name="(小学)Power User")], "Power User") == 0
    assert match_current(entries, "未知等级") is None


def test_seed_points_parsing_from_personal_center_row():
    page = LH.fromstring(
        "<table><tr><td>魔力值</td><td>1,729,563.9</td></tr>"
        "<tr><td>做种积分</td><td>834,658.8 <span>(更新时间: 2026-12-16 13:36:56)</span></td></tr></table>"
    )
    assert _parse_seed_points(page) == 834658.8
    assert _parse_seed_points(LH.fromstring("<p>做种积分：1,234.5</p>")) == 1234.5
    assert _parse_seed_points(LH.fromstring("<p>没有相关字段</p>")) is None


def test_read_seed_points_requires_logged_in_matching_account(monkeypatch):
    page = """
    <a href="logout.php">退出</a>
    <table>
      <tr><td>用户名</td><td>alice</td></tr>
      <tr><td>用户ID</td><td>42</td></tr>
      <tr><td>做种积分</td><td>1,234.5</td></tr>
    </table>
    """
    http = Mock()
    monkeypatch.setattr(levels, "RequestUtils", http)
    http.get_decoded_html_content.side_effect = lambda response: response.text
    http.return_value.get_res.side_effect = lambda url, allow_redirects: (
        SimpleNamespace(url=url, status_code=200, text=page, headers={})
    )
    host = SimpleNamespace(
        url="https://one.invalid/", cookie="test=fake", ua="", proxy=False
    )
    value, at, message = read_seed_points(host, "42", "alice", date(2026, 12, 16))
    assert value == 1234.5 and at == "2026-12-16" and not message
    value, _, message = read_seed_points(host, "99", "alice", date(2026, 12, 16))
    assert value is None and "账号" in message
    http.return_value.get_res.side_effect = lambda url, allow_redirects: (
        SimpleNamespace(
            url=url, status_code=302, headers={"Location": "/login.php"}, text=""
        )
    )
    value, _, message = read_seed_points(host, "42", "alice", date(2026, 12, 16))
    assert value is None and "登录" in message


def _level_info(instance, monkeypatch, storage, *, levels_result, seed_result):
    monkeypatch.setattr(
        plugin,
        "collect_site",
        lambda cfg, site_id, days, now: Site(
            id=str(site_id),
            name="测试站",
            level="Veteran User",
            username="alice",
            joined="2025-06-23",
        ),
    )
    host = SimpleNamespace(
        id=1,
        is_active=True,
        domain="one.invalid",
        url="https://one.invalid/",
        cookie="test=fake",
        ua="",
        proxy=False,
    )
    monkeypatch.setattr(
        plugin,
        "SiteOper",
        lambda: SimpleNamespace(
            get=lambda _: host,
            get_userdata_by_domain=lambda _: [
                SimpleNamespace(userid="42", username="alice", err_msg=None)
            ],
        ),
    )
    calls = {"rules": 0, "seed": 0}

    def rules(_host, levels_url="", userid="", username="", **_kwargs):
        calls["rules"] += 1
        return levels_result

    def seed(
        _host,
        adapter=None,
        userid="",
        username="",
        today=None,
        need_bonus=False,
        **_kwargs,
    ):
        calls["seed"] += 1
        return {
            "seed_points": seed_result[0],
            "seed_points_at": seed_result[1],
            "level_name": "",
            "join_time": "",
            "bonus_per_hour": None,
            "seeding_bonus_per_hour": None,
            "message": seed_result[2],
        }

    monkeypatch.setattr(plugin, "read_level_rules", rules)
    monkeypatch.setattr(plugin, "read_level_profile", seed)
    monkeypatch.setattr(
        instance, "get_data", lambda key, plugin_id=None: storage.get(key)
    )
    monkeypatch.setattr(
        instance, "save_data", lambda key, value: storage.__setitem__(key, value)
    )
    return calls


def test_level_endpoint_caches_rules_and_reads_seed_points(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({"enabled": True})
    storage = {}
    entries = [
        LevelEntry(
            name="Power User",
            weeks=4,
            download=250 * 1024**3,
            ratio=2.0,
            seed_points=33600,
        ),
        LevelEntry(
            name="Veteran User",
            weeks=60,
            download=2 * 1024**4,
            ratio=4.0,
            seed_points=504000,
            privileges=["得到两个邀请名额"],
        ),
    ]
    calls = _level_info(
        instance,
        monkeypatch,
        storage,
        levels_result=(entries, "FAQ", "https://one.invalid/faq.php", ""),
        seed_result=(834658.8, "2026-12-16", ""),
    )
    first = instance.level(None, 1)
    assert first.parsed and first.current_index == 1
    assert first.levels[1].name == "Veteran User"
    assert first.seed_points == 834658.8
    assert first.source_url == "https://one.invalid/faq.php"
    assert calls == {"rules": 1, "seed": 1}
    second = instance.level(None, 1)
    assert second.parsed and second.current_index == 1
    assert calls == {"rules": 1, "seed": 1}
    assert storage["levels-info"]["1"]["data"]["parsed"] is True
    refreshed = instance.level(None, 1, refresh=True)
    assert refreshed.parsed and calls == {"rules": 2, "seed": 2}
    assert "one.invalid" in storage["levels-rules"]["1"]["domain"]
    # 预加载复用 24 小时缓存，不重复抓取规则与做种积分。
    instance._preload_level("1")
    assert calls == {"rules": 2, "seed": 2}
    cached = instance.level(None, 1)
    assert cached.parsed and cached.current_index == 1
    assert calls == {"rules": 2, "seed": 2}


def test_level_endpoint_fallback_keeps_current_level_and_source(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    storage = {}
    calls = _level_info(
        instance,
        monkeypatch,
        storage,
        levels_result=([], "", "https://one.invalid/faq.php", "未解析到本站等级规则"),
        seed_result=(None, "", "未读取"),
    )
    result = instance.level(None, 1)
    assert not result.parsed and result.levels == []
    assert result.current_level == "Veteran User"
    assert result.source_url == "https://one.invalid/faq.php"
    assert "未解析" in result.message
    assert calls["seed"] == 0


def test_level_endpoint_privacy_and_excluded(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({"privacy": True})
    monkeypatch.setattr(
        plugin,
        "collect_site",
        lambda cfg, site_id, days, now: Site(
            id=str(site_id), name=f"站点 {site_id}", level="", username="", joined=""
        ),
    )
    result = instance.level(None, 1)
    assert not result.parsed and "隐私模式" in result.message
    instance.init_plugin({"excluded": ["1"]})
    result = instance.level(None, 1)
    assert not result.parsed and "统计范围" in result.message


def test_header_aware_table_and_heading_block():
    from app.plugins.siteinsights.levels import (
        _parse_page,
        classify_group,
    )

    html = """
    <table>
      <tr><th>等级</th><th>权限</th><th>升级条件</th><th>降级</th></tr>
      <tr><td>Power User</td><td>得到一个邀请名额；可以查看NFO文档</td><td>注册满4周，上传至少250GB，分享率大于2.0，做种积分达到33600</td><td>分享率低于1.9降级</td></tr>
    </table>
    <div><p>Veteran User</p><p>必须注册至少60周，下载至少2TB，分享率大于4，做种积分达到504000</p></div>
    """
    parsed = _parse_page(LH.fromstring(html))
    names = [level.name for level in parsed]
    assert "Power User" in names and "Veteran User" in names
    power = next(level for level in parsed if level.name == "Power User")
    assert power.weeks == 4 and power.upload == 250 * 1024**3
    assert power.ratio == 2.0 and power.seed_points == 33600
    assert power.downgrade_ratio == 1.9
    assert power.privileges == ["得到一个邀请名额", "可以查看NFO文档"]
    assert classify_group("贵宾(VIP)") == "vip"
    assert classify_group("Moderator") == "manager"
    assert classify_group("Power User") == "user"


def test_decorated_level_names_parse_and_match():
    from app.plugins.siteinsights.levels import _aliases, _level_name, match_current

    html = """
    <table>
      <tr><td>(冰人)Peasant</td><td>被降级的用户，他们有7天时间来提升分享率。</td></tr>
      <tr><td>(未烧)User</td><td>新用户的默认级别。</td></tr>
      <tr><td>(感冒)Power User</td><td>得到一个邀请名额；可以查看NFO文档。</td></tr>
      <tr><td>(发热)Elite User</td><td>权限同Power User。</td></tr>
      <tr><td>(高烧)Veteran User</td><td>可以查看其它用户的评论、帖子历史。</td></tr>
      <tr><td>(烧糊涂)Extreme User</td><td>可以更新过期的外部信息。</td></tr>
    </table>
    <table>
      <tr><td>(冰人)Peasant</td><td>当分享率低于0.4时将被自动降至本级。</td></tr>
      <tr><td>(感冒)Power User</td><td>必须注册至少4周，下载至少250G，分享率大于2.0，做种积分达到33,600。分享率低于1.9自动降级。</td></tr>
      <tr><td>(发热)Elite User</td><td>必须注册至少8周，下载至少500G，分享率大于2.5，做种积分达到67,200。分享率低于2.4自动降级。</td></tr>
      <tr><td>(高烧)Veteran User</td><td>必须注册至少60周，下载至少2TB，分享率大于4，做种积分达到504,000。分享率低于3.9自动降级。</td></tr>
    </table>
    """
    parsed = _parse_page(LH.fromstring(html))
    names = [level.name for level in parsed]
    assert "(冰人)Peasant" in names and "(未烧)User" in names
    assert "(感冒)Power User" in names and "(高烧)Veteran User" in names
    power = next(level for level in parsed if level.name == "(感冒)Power User")
    assert power.weeks == 4 and power.download == 250 * 1024**3
    assert power.ratio == 2.0 and power.seed_points == 33600
    assert power.privileges == ["得到一个邀请名额", "可以查看NFO文档"]
    assert match_current(parsed, "Power User") == names.index("(感冒)Power User")
    assert match_current(parsed, "感冒") == names.index("(感冒)Power User")
    assert match_current(parsed, "User") == names.index("(未烧)User")

    suffix_html = """
    <table>
      <tr><td>Power User</td><td>得到一个邀请名额；可以查看NFO文档。</td></tr>
      <tr><td>Veteran User</td><td>得到三个邀请名额。</td></tr>
    </table>
    <table>
      <tr><td>Power User(甲龙)</td><td>必须注册至少4周，下载至少200G，分享率大于1.5，做种积分达到40,000。</td></tr>
      <tr><td>Veteran User(棘龙)</td><td>必须注册至少50周，下载至少2TB，分享率大于6，做种积分达到400,000。</td></tr>
    </table>
    """
    suffix_levels = _parse_page(LH.fromstring(suffix_html))
    suffix_names = [level.name for level in suffix_levels]
    assert suffix_names == ["Power User(甲龙)", "Veteran User(棘龙)"]
    assert "可以查看NFO文档" in suffix_levels[0].privileges
    assert match_current(suffix_levels, "Power User") == 0
    assert match_current(suffix_levels, "甲龙") == 0
    assert match_current(suffix_levels, "Veteran User") == 1
    assert match_current(suffix_levels, "棘龙") == 1
    assert _level_name("(感冒)Power User") == "(感冒)Power User"
    assert _level_name("Power User(甲龙)") == "Power User(甲龙)"
    assert _level_name("感冒(Power User)") == "感冒(Power User)"
    assert _level_name("权限同Power User") == ""
    assert "感冒" in _aliases("感冒(Power User)") and "甲龙" in _aliases(
        "Power User(甲龙)"
    )


def test_english_requirements_and_downgrade():
    entry = _parse_requirement(
        "registered for at least 4 weeks, uploaded at least 250 GB, "
        "ratio above 2.0, seed points at least 33,600, ratio below 1.9 demoted"
    )
    assert entry is not None
    assert entry.weeks == 4
    assert entry.upload == 250 * 1024**3
    assert entry.ratio == 2.0 and entry.seed_points == 33600
    assert entry.downgrade_ratio == 1.9


def test_level_models_defaults_aliases_and_progress():
    from app.plugins.siteinsights.levels import (
        LevelEntry,
        LevelProgress,
        classify_group,
        level_progress,
        match_current,
    )

    old = LevelEntry.model_validate({"name": "Power User", "weeks": 4})
    assert old.privileges == [] and old.alternatives == []
    assert old.group_type == "user" and old.is_kept is None
    aliased = LevelEntry(name="(小学)Power User", name_aka=["小学", "PowerUser"])
    assert match_current([aliased], "PowerUser") == 0
    assert match_current([aliased], "Power User") == 0
    assert classify_group("养老族(Retiree)") == "vip"
    today = date(2026, 12, 16)
    levels = [
        LevelEntry(name="User"),
        LevelEntry(name="Power User", weeks=4, download=100, ratio=2, seed_points=500),
    ]
    values = {
        "join_at": date(2026, 11, 1),
        "download": 100,
        "ratio": 2.0,
        "seed_points": 100,
        "bonus_per_hour": 48,
        "seeding_bonus_per_hour": 2,
    }
    progress = level_progress(levels, 0, values, today)
    assert progress is not None and progress.next_level == "Power User"
    assert progress.unmet["seed_points"] == 400
    assert progress.estimated_days == round(400 / 2 / 24, 1)
    values["seeding_bonus_per_hour"] = 10
    progress = level_progress(levels, 0, values, today)
    assert progress.estimated_days == round(400 / 10 / 24, 1)
    missing = level_progress(levels, 0, {**values, "join_at": None}, today)
    assert missing.unmet["weeks"] == "unknown"
    assert level_progress(levels, None, values, today).next_level == ""
    assert isinstance(LevelProgress(), LevelProgress)


def test_alternatives_do_not_flatten_requirements():
    from app.plugins.siteinsights.levels import level_progress

    levels = [
        LevelEntry(name="User"),
        LevelEntry(
            name="Power User",
            alternatives=[
                {"seed_points": 100, "ratio": 2},
                {"download": 1000, "ratio": 2},
            ],
        ),
    ]
    values = {"seed_points": 100, "ratio": 2.0, "download": 100}
    progress = level_progress(levels, 0, values, date(2026, 12, 16))
    assert progress is not None and progress.met and not progress.unmet
    values["seed_points"] = 10
    progress = level_progress(levels, 0, values, date(2026, 12, 16))
    assert progress is not None and not progress.met
    assert len(progress.alternative_unmet) == 2


def test_class_name_aliases_match_custom_level_names():
    from app.plugins.siteinsights.levels import match_current

    html = """
    <table>
      <tr><td><b class="Peasant_Name">新手训练家(Peasant)</b></td><td></td><td>被降级的用户。</td></tr>
      <tr><td><b class="PowerUser_Name">中级训练家(PU)</b></td><td></td><td>必须注册至少4周，下载至少50GB，分享率大于1.05。</td></tr>
      <tr><td><b class="ExtremeUser_Name">冠军训练家(EU)</b></td><td></td><td>必须注册至少60周，下载至少1TB，分享率大于3.55。</td></tr>
    </table>
    """
    parsed = _parse_page(LH.fromstring(html))
    names = [level.name for level in parsed]
    extreme = next(level for level in parsed if level.name == "冠军训练家(EU)")
    assert "Extreme User" in extreme.name_aka
    assert "EU" in extreme.name_aka
    assert match_current(parsed, "Extreme User") == names.index("冠军训练家(EU)")

    fragment = """
    <table>
      <tr><td><b class='Peasant_Name'>异教徒</b></td><td></td><td>当分享率低于0.4时将被自动降至本级。</td></tr>
      <tr><td><b class='PowerUser_Name'>御宅族</b></td><td></td><td>必须注册至少4周，并且下载至少50GB，分享率大于1.05。</td></tr>
      <tr><td><b class='ExtremeUser_Name'>宅贤者</b></td><td></td><td>必须注册至少60周，并且下载至少1TB，分享率大于3.55。</td></tr>
    </table>
    """
    levels = _parse_page(LH.fromstring(fragment))
    names = [level.name for level in levels]
    assert match_current(levels, "宅贤者") == names.index("宅贤者")
    assert match_current(levels, "Extreme User") == names.index("宅贤者")


def _fake_http(monkeypatch, responses):
    http = Mock()
    monkeypatch.setattr(levels, "RequestUtils", http)
    http.get_decoded_html_content.side_effect = lambda response: response.text
    requested = []

    def get_res(url, allow_redirects):
        requested.append(url)
        if url not in responses:
            return SimpleNamespace(
                url=url,
                status_code=404,
                headers={"Content-Type": "text/html"},
                text="not found",
            )
        return SimpleNamespace(
            url=url,
            status_code=200,
            headers={"Content-Type": "text/html"},
            text=responses[url],
        )

    http.return_value.get_res.side_effect = get_res
    return requested


def test_rules_fallback_probes_faq_and_upgrades_http(monkeypatch):
    faq = """
    <table>
      <tr><td>Peasant</td><td></td><td>被降级的用户。</td></tr>
      <tr><td>Power User</td><td></td><td>必须注册至少4周，并且下载至少50GB，分享率大于1.05。</td></tr>
      <tr><td>Elite User</td><td></td><td>必须注册至少8周，并且下载至少120GB，分享率大于1.55。</td></tr>
    </table>
    """
    responses = {
        "https://one.invalid/": (
            "<html><body><h1>首页</h1>"
            '<a href="https://wiki.one.invalid/zh/FAQ">FAQ</a></body></html>'
        ),
        "https://one.invalid/faq.php": faq,
    }
    requested = _fake_http(monkeypatch, responses)
    host = SimpleNamespace(
        url="http://one.invalid/", cookie="test=fake", ua="", proxy=False
    )
    entries, title, source, error = levels._read_rules(host)
    assert not error and len(entries) >= 2 and title == "FAQ"
    assert source == "https://one.invalid/faq.php"
    assert requested[0].startswith("https://one.invalid/")
    assert requested[1] == "https://one.invalid/faq.php"
    assert len(requested) <= levels._MAX_DOC_REQUESTS


def test_rules_fallback_fetches_faqauto_criteria(monkeypatch):
    privileges = """
    <table>
      <tr><td>Peasant</td><td></td><td>不能发表趣味盒内容；不能申请友情链接。</td></tr>
      <tr><td>Power User</td><td></td><td>可以得到邀请名额；可以直接发布种子。</td></tr>
    </table>
    """
    criteria = """
    <table>
      <tr><td><b class='PowerUser_Name'>御宅族</b></td><td></td><td>必须注册至少4周，并且下载至少50GB，分享率大于1.05。</td></tr>
      <tr><td><b class='EliteUser_Name'>宅修士</b></td><td></td><td>必须注册至少8周，并且下载至少120GB，分享率大于1.55。</td></tr>
    </table>
    """
    home = """
    <html><body>
      <a href="faq.php">FAQ</a>
      <a href="rules.php">规则</a>
    </body></html>
    """
    responses = {
        "https://one.invalid/": home,
        "https://one.invalid/faq.php": privileges,
        "https://one.invalid/rules.php": "<html><body><p>规则说明</p></body></html>",
        "https://one.invalid/faqauto.php?content=user_crit": criteria,
    }
    requested = _fake_http(monkeypatch, responses)
    host = SimpleNamespace(
        url="https://one.invalid/", cookie="test=fake", ua="", proxy=False
    )
    entries, _title, source, error = levels._read_rules(host)
    names = [entry.name for entry in entries]
    assert not error and "御宅族" in names and "宅修士" in names
    assert next(entry for entry in entries if entry.name == "宅修士").weeks == 8
    assert source == "https://one.invalid/faqauto.php?content=user_crit"
    assert "https://one.invalid/faqauto.php?content=user_crit" in requested
    assert len(requested) <= levels._MAX_DOC_REQUESTS


def test_cache_fresh_tiers_failure_partial_and_full():
    from datetime import datetime, timedelta, timezone

    from app.plugins.siteinsights.levels import cache_fresh

    now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
    stamp = now.isoformat()
    full = [{"name": "Power User", "weeks": 4}]
    partial = [{"name": "Peasant"}]
    assert cache_fresh(stamp, full, now + timedelta(days=6))
    assert not cache_fresh(stamp, full, now + timedelta(days=8))
    assert cache_fresh(stamp, partial, now + timedelta(hours=1))
    assert not cache_fresh(stamp, partial, now + timedelta(hours=7))
    assert cache_fresh(stamp, [], now + timedelta(minutes=10))
    assert not cache_fresh(stamp, [], now + timedelta(minutes=31))


def test_partial_refresh_keeps_previous_complete_cache(monkeypatch):
    instance = plugin.SiteInsights()
    instance.init_plugin({})
    storage = {}
    entries = [
        LevelEntry(
            name="Power User",
            weeks=4,
            download=250 * 1024**3,
            ratio=2.0,
            seed_points=33600,
        ),
        LevelEntry(
            name="Veteran User",
            weeks=60,
            download=2 * 1024**4,
            ratio=4.0,
            seed_points=504000,
        ),
    ]
    _level_info(
        instance,
        monkeypatch,
        storage,
        levels_result=(entries, "FAQ", "https://one.invalid/faq.php", ""),
        seed_result=(None, "", ""),
    )
    first = instance.level(None, 1)
    assert first.parsed and len(first.levels) == 2
    partial = [LevelEntry(name="Peasant", privileges=["被降级的用户。"])]
    monkeypatch.setattr(
        plugin,
        "read_level_rules",
        lambda *args, **kwargs: (
            partial,
            "FAQ",
            "https://one.invalid/faq.php",
            "",
        ),
    )
    refreshed = instance.level(None, 1, refresh=True)
    assert refreshed.parsed
    assert [level.name for level in refreshed.levels] == ["Power User", "Veteran User"]
    assert "不完整" in refreshed.message
    assert len(storage["levels-rules"]["1"]["levels"]) == 2


def test_level_info_cache_invalidates_on_adapter_or_domain_change(monkeypatch):
    from app.plugins.siteinsights.site_routes import SiteAdapter, adapter_signature

    assert adapter_signature(None, "One.Invalid") == adapter_signature(
        None, "one.invalid"
    )
    assert adapter_signature(
        SiteAdapter(engine="nexusphp"), "one.invalid"
    ) != adapter_signature(SiteAdapter(engine="gazelle"), "one.invalid")
    assert adapter_signature(
        SiteAdapter(profile_url="https://one.invalid/user.php?id={userid}"),
        "one.invalid",
    ) != adapter_signature(SiteAdapter(profile_url=""), "one.invalid")
    assert adapter_signature(
        SiteAdapter(level_name_xpath="//span[@class='level']"), "one.invalid"
    ) != adapter_signature(SiteAdapter(level_name_xpath=""), "one.invalid")

    instance = plugin.SiteInsights()
    instance.init_plugin({"enabled": True})
    storage = {}
    entries = [
        LevelEntry(name="Power User", weeks=4, download=250 * 1024**3, ratio=2.0),
        LevelEntry(name="Veteran User", weeks=60, download=2 * 1024**4, ratio=4.0),
    ]
    calls = _level_info(
        instance,
        monkeypatch,
        storage,
        levels_result=(entries, "FAQ", "https://one.invalid/faq.php", ""),
        seed_result=(834658.8, "2026-12-16", ""),
    )
    site = Site(
        id="1",
        name="测试站",
        level="Veteran User",
        username="alice",
        joined="2025-06-23",
    )
    site._domain = "one.invalid"
    monkeypatch.setattr(plugin, "collect_site", lambda *_args, **_kwargs: site)

    first = instance.level(None, 1)
    assert first.parsed and calls == {"rules": 1, "seed": 1}
    assert instance.level(None, 1).parsed and calls == {"rules": 1, "seed": 1}
    first_signature = storage["levels-info"]["1"]["signature"]

    adapter = SiteAdapter(
        engine="nexusphp",
        profile_url="https://one.invalid/user.php?id={userid}",
        level_name_xpath="//span[@class='level']",
    )
    instance._cfg = instance._cfg.model_copy(update={"site_adapters": {"1": adapter}})
    assert instance.level(None, 1).parsed and calls == {"rules": 1, "seed": 2}
    second_signature = storage["levels-info"]["1"]["signature"]
    assert second_signature != first_signature
    assert instance.level(None, 1).parsed and calls == {"rules": 1, "seed": 2}

    instance._cfg = instance._cfg.model_copy(
        update={
            "site_adapters": {
                "1": adapter.model_copy(update={"level_name_xpath": "//b"})
            }
        }
    )
    assert instance.level(None, 1).parsed and calls == {"rules": 1, "seed": 3}

    site._domain = "two.invalid"
    assert instance.level(None, 1).parsed and calls == {"rules": 1, "seed": 4}
    assert storage["levels-info"]["1"]["signature"] != second_signature


def test_profile_stats_parse_releases_email_and_hourly(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    html = """
    <html><body>
      <div>欢迎回来, diaojie (UID: 111014)</div>
      <div>魔力值(147.17魔力/小时)</div>
      <div>邮箱 <a href="/cdn-cgi/l/email-protection#bed4d7dbdad7dfd18f87878bfed9d3dfd7d290ddd1d3">[email protected]</a></div>
      <div>发布员等级（发布资源9个）</div>
    </body></html>
    """
    page = ProfilePage(root=LH.fromstring(html), message="ok", engine="nexusphp")
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: page)
    stats = read_profile_stats(SimpleNamespace(url="https://pttime.example/"))
    assert stats["releases"] == 9
    assert stats["email"] == "jiediao1995@gmail.com"
    assert stats["bonus_per_hour"] == 147.17

    unit3d = ProfilePage(
        root=LH.fromstring(
            '<p>发布 : 12 邮箱 admin@site.example</p><a href="mailto:me@other.example">mail</a>'
        ),
        message="ok",
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: unit3d)
    other = read_profile_stats(SimpleNamespace(url="https://www.site.example/"))
    assert other["releases"] == 12
    # 站点自身域名邮箱视为站点联系方式，不当作账号邮箱。
    assert other["email"] == "me@other.example"

    english = ProfilePage(
        root=LH.fromstring("<p>Uploads: 1,204</p><p>Bonus per hour: 88.5</p>"),
        message="ok",
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: english)
    en = read_profile_stats(SimpleNamespace(url="https://demo.example/"))
    assert en["releases"] == 1204
    assert en["bonus_per_hour"] == 88.5
    assert en["email"] == ""

    unit3d_zero = ProfilePage(
        root=LH.fromstring("<p>总发布 : 0 总下载 : 59</p>"), message="ok"
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: unit3d_zero)
    zero = read_profile_stats(SimpleNamespace(url="https://demo.example/"))
    assert zero["releases"] == 0

    monkeypatch.setattr(
        levels, "read_profile_page", lambda *a, **k: ProfilePage(message="no")
    )
    empty = read_profile_stats(SimpleNamespace(url="https://demo.example/"))
    assert empty == {
        "releases": None,
        "email": "",
        "bonus_per_hour": None,
        "uid": "",
        "username": "",
        "engine": "",
        "message": "no",
    }


def test_profile_stats_fetches_bonus_page_and_uploads_ajax(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    profile_html = """
    <html><body>
      <a href="logout.php">退出</a>
      <a href="userdetails.php?id=123">个人中心</a>
      <div>欢迎回来, diaojie (UID: 123)</div>
    </body></html>
    """
    page = ProfilePage(
        root=LH.fromstring(profile_html), message="ok", engine="nexusphp"
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: page)
    calls: list = []

    def fake_fetch(host, url, *, params=None, referer="", use_system_proxy=False):
        calls.append((url, params, referer))
        if url.endswith("/mybonus.php"):
            return (
                '<html><body><a href="logout.php">退出</a>'
                '<a href="userdetails.php?id=123">个人中心</a>'
                "<div>你当前每小时能获取 88.5 个魔力值</div></body></html>"
            )
        if url.endswith("/getusertorrentlistajax.php"):
            return "共有 <b>12</b>条记录"
        if url.endswith("/usercp.php"):
            return (
                '<html><body><a href="logout.php">退出</a>'
                "<table><tr><td>邮箱地址</td><td>fallback@example.org</td></tr></table>"
                "</body></html>"
            )
        return ""

    monkeypatch.setattr(levels, "_fetch_profile_aux", fake_fetch)
    site = SimpleNamespace(url="https://demo.example/", cookie="c=1", ua="")
    stats = read_profile_stats(site, userid="123", username="diaojie")
    assert stats["bonus_per_hour"] == 88.5
    assert stats["releases"] == 12
    assert calls[0][0] == "https://demo.example/mybonus.php"
    assert calls[1][1] == {"userid": "123", "type": "uploaded"}
    assert calls[1][2] == "https://demo.example/userdetails.php"
    # 个人中心不展示邮箱时，从控制面板首页（usercp.php）补充读取。
    assert stats["email"] == "fallback@example.org"
    assert calls[2][0] == "https://demo.example/usercp.php"

    # 无记录、表格行数与汇总行三种发布列表响应
    assert levels._parse_upload_list("No record.") == 0
    table = (
        "<table><tr><th>名称</th></tr><tr><td>a</td></tr><tr><td>b</td></tr></table>"
    )
    assert levels._parse_upload_list(table) == 2
    summary = (
        "<div>7 | 1.2 TB</div><table><tr><th>x</th></tr><tr><td>a</td></tr></table>"
    )
    assert levels._parse_upload_list(summary) == 7

    # Unit3D：earnings 页取时魔，个人资料页 DOM 取发布数
    unit_html = """
    <html><body>
      <a href="/logout">Logout</a>
      <dl class="key-value">
        <dt><a href="/users/diaojie/uploads">Uploads</a></dt><dd>5</dd>
      </dl>
    </body></html>
    """
    unit_page = ProfilePage(
        root=LH.fromstring(unit_html), message="ok", engine="unit3d"
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: unit_page)

    def unit_fetch(host, url, **kwargs):
        calls.append((url, None, ""))
        if url.endswith("/users/diaojie/earnings"):
            return (
                '<html><body><a href="/logout">Logout</a>'
                '<div class="panelV2"><dl class="key-value"><dt>a</dt><dd>1</dd>'
                "<dt>Hourly</dt><dd>66.6</dd></dl></div></body></html>"
            )
        return ""

    monkeypatch.setattr(levels, "_fetch_profile_aux", unit_fetch)
    unit = read_profile_stats(site, userid="", username="diaojie")
    assert unit["releases"] == 5
    assert unit["bonus_per_hour"] == 66.6
    assert calls[-1][0] == "https://demo.example/users/diaojie/earnings"


def test_profile_stats_donor_doubles_mybonus_hourly(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    donor_html = """
    <html><body>
      <h1><img src="pic/flag.png" alt="Donor" /> diaojie</h1>
      <a href="logout.php">退出</a>
      <a href="userdetails.php?id=123">个人中心</a>
    </body></html>
    """
    page = ProfilePage(root=LH.fromstring(donor_html), message="ok", engine="nexusphp")
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: page)
    monkeypatch.setattr(
        levels,
        "_fetch_profile_aux",
        lambda host, url, **kwargs: (
            '<html><body><a href="logout.php">退出</a>'
            '<a href="userdetails.php?id=123">个人中心</a>'
            "<div>你当前每小时能获取 50 个魔力值</div></body></html>"
            if url.endswith("/mybonus.php")
            else ""
        ),
    )
    site = SimpleNamespace(url="https://demo.example/", cookie="c=1", ua="")
    stats = read_profile_stats(site, userid="123", username="diaojie")
    assert stats["bonus_per_hour"] == 100.0


def test_profile_stats_reads_uid_from_profile(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    nexus = ProfilePage(
        root=LH.fromstring(
            '<a href="logout.php">退出</a>'
            '<a href="userdetails.php?id=262778">个人中心</a>'
            "<div>欢迎回来, jiediao</div>"
        ),
        message="ok",
        engine="nexusphp",
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: nexus)
    monkeypatch.setattr(levels, "_fetch_profile_aux", lambda *a, **k: "")
    stats = read_profile_stats(
        SimpleNamespace(url="https://www.colapt.com/", cookie="c=1", ua=""),
        userid="262778",
        username="jiediao",
    )
    assert stats["uid"] == "262778"
    assert stats["engine"] == "nexusphp"

    unit3d = ProfilePage(
        root=LH.fromstring(
            '<a href="/logout">Logout</a>'
            "<table><tr><td>用户 ID</td><td>5962</td></tr></table>"
        ),
        message="ok",
        engine="unit3d",
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: unit3d)
    monkeypatch.setattr(
        levels,
        "_fetch_profile_aux",
        lambda *a, **k: '<html><body><a href="/logout">Logout</a></body></html>',
    )
    unit = read_profile_stats(
        SimpleNamespace(url="https://monikadesign.uk/", cookie="c=1", ua=""),
        username="jiediao",
    )
    assert unit["uid"] == "5962"
    assert unit["engine"] == "unit3d"


def test_profile_stats_reads_stageabove_user_page_email(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    html = """
    <html><body>
      <a href="logout.php">退出</a>
      <a href="/user/433" class="user-name">jiediao</a>
      <table>
        <tr><td>用户名</td><td>jiediao</td></tr>
        <tr><td>邮箱</td><td>stage@example.org</td></tr>
        <tr><td>UID</td><td>433</td></tr>
      </table>
    </body></html>
    """
    page = ProfilePage(root=LH.fromstring(html), message="ok", engine="")
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: page)
    site = SimpleNamespace(url="https://www.stageabove.top/", cookie="c=1", ua="")
    stats = read_profile_stats(site, userid="433", username="jiediao")
    assert stats["email"] == "stage@example.org"
    assert stats["username"] == "jiediao"
    assert stats["uid"] == "433"


def test_profile_stats_reads_table_email_and_page_username(monkeypatch):
    from app.plugins.siteinsights.levels import read_profile_stats
    from app.plugins.siteinsights.retention_profile import ProfilePage

    # NexusPHP 资料表：标签与值分列且无冒号；页脚客服邮箱与图片文件名不应误当账号邮箱。
    html = """
    <html><body>
      <a href="logout.php">退出</a>
      <h1><a class="PowerUser_Name" href="userdetails.php?id=44479">jiediao</a></h1>
      <table>
        <tr><td class="rowhead">用户名</td><td class="rowfollow">jiediao</td></tr>
        <tr><td class="rowhead">邮箱地址</td><td class="rowfollow">jiediao1995@gmail.com</td></tr>
      </table>
      <footer>客服邮箱：support@other.example 联系 admin@demo.example</footer>
      <img src="logo@2x.png" />
    </body></html>
    """
    page = ProfilePage(root=LH.fromstring(html), message="ok", engine="nexusphp")
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: page)
    monkeypatch.setattr(levels, "_fetch_profile_aux", lambda *a, **k: "")
    site = SimpleNamespace(url="https://www.demo.example/", cookie="c=1", ua="")
    stats = read_profile_stats(site, userid="44479", username="2.156 TB")
    assert stats["email"] == "jiediao1995@gmail.com"
    assert stats["uid"] == "44479"
    # 宿主用户名误填为流量数值时，以个人中心页解析出的真实用户名为准。
    assert stats["username"] == "jiediao"

    # Unit3D 资料表（td 标签 + 值）与顶部用户名；筛选/选项图标不参与解析。
    unit_html = """
    <html><body>
      <a href="/logout">Logout</a>
      <a class="top-nav__username" href="/users/diaojie">diaojie</a>
      <table><tr><td>邮箱</td><td>diaojie@example.org</td></tr></table>
    </body></html>
    """
    unit = ProfilePage(root=LH.fromstring(unit_html), message="ok", engine="unit3d")
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: unit)
    unit_stats = read_profile_stats(site, userid="", username="diaojie")
    assert unit_stats["email"] == "diaojie@example.org"
    assert unit_stats["username"] == "diaojie"

    # 仅出现客服/站点域名邮箱与资源文件名时不产生账号邮箱；用户名缺失时返回空串。
    noisy = ProfilePage(
        root=LH.fromstring(
            "<p>邮箱 support@other.example</p><p>admin@demo.example</p>"
            '<img src="a@2x.png" /><span class="username"> </span>'
        ),
        message="ok",
    )
    monkeypatch.setattr(levels, "read_profile_page", lambda *a, **k: noisy)
    clean = read_profile_stats(site)
    assert clean["email"] == ""
    assert clean["username"] == ""
