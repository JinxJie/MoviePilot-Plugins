from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from app.plugins.siteinsights import official

BASE = "https://one.invalid/"
SITE = SimpleNamespace(
    url=BASE + "index.php?secret=test", cookie="test=fake", ua="agent", proxy=False
)
RULES = '<a href="rules.php">站规</a>'


@pytest.fixture
def pages(monkeypatch):
    routes = {}
    http = Mock()
    monkeypatch.setattr(official, "RequestUtils", http)
    http.get_decoded_html_content.side_effect = lambda response: response.text

    def fetch(url, allow_redirects):
        assert not allow_redirects
        key = url.removeprefix(BASE) if url.startswith(BASE) else url
        value = routes[key]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, str):
            return SimpleNamespace(url=url, status_code=200, text=value)
        return value

    http.return_value.get_res.side_effect = fetch
    return routes, http


def test_panda_rules_and_faq_keep_both_thresholds(pages):
    routes, http = pages
    routes[""] = '<a href="faq.php#rules">常见问题</a> 跟随【20260316】公告更新'
    routes["faq.php"] = """
        关于非活跃用户清理规则，参考<a href="rules.php">规则</a>
        <table><tr><td>可以查看普通日志，Insane User及以上用户封存账号后不会被删除。</td></tr></table>
    """
    routes["rules.php"] = """
        <h3>账号保留规则</h3>
        物理性删除的账号，已自数据库删除，所以无法恢复，也不可能恢复。长期未登录账号将被封禁。登录是指使用浏览器登录网站页面通过账号登录网站访问。现阶段对第三方工具的使用本站不推荐但也未禁止，因使用第三方工具导致登录失败而致使账号被封禁，本站不承担责任，请各位管理好自己的账号。<br>
        注册后7天内无任何流量的用户，即上传下载量均为0的用户，将被封禁。这里的上传量和下载量是指参与分享率计算的部分，并非其中的【实际上传量】和【实际下载量】<br>
        Nexus Master及以上等级的账号为永久保留。<br>
        Extreme User及以上等级的账号在封存账号将永久保留。<br>
        封存的账号如连续200天未登录将被系统封禁。封存功能在用户的【控制面板】内的【个人设定】中。<br>
        未封存的账号如连续60天未登录将被系统封禁。<br>
        站点不再接受因长期未登录而封禁的解封申诉请求
    """
    result = official.read_official(SITE)
    assert result is not None
    assert (result.normal_days, result.zero_days) == (60, 7)
    assert result.action == "封禁" and result.browser_only and not result.conflict
    assert result.exempt_min_level == "Nexus Master"
    assert result.levels == []
    (rules,) = result.sources
    assert rules.url == BASE + "rules.php"
    assert "Extreme User及以上等级的账号在封存账号将永久保留。" not in rules.quotes
    assert (
        "封存的账号如连续200天未登录将被系统封禁。封存功能在用户的【控制面板】内的【个人设定】中。"
        not in rules.quotes
    )
    assert "未封存的账号如连续60天未登录将被系统封禁。" in rules.quotes
    assert "申诉" not in result.model_dump_json()
    http.assert_called_once_with(
        cookies=SITE.cookie,
        ua="agent",
        proxies=None,
        timeout=6,
        verify=True,
        accept_type="text/html",
    )
    http.return_value.close.assert_called_once()


def test_latest_retention_notice_priority_and_shorter_conflicting_limits(pages):
    routes, _ = pages
    routes[""] = (
        RULES
        + """
        <a href="news.php?id=2">【20250301】账号清理</a>
        <a href="news.php?id=5">【20260316】保号公告</a>
        <a href="news.php?id=9">【20260601】活动公告</a>
        <a href="levels.php">等级</a>
        <a href="faq.php">FAQ</a>
    """
    )
    routes["news.php?id=5"] = (
        "<p>连续90天未登陆将删除账号。</p>封存后180天未登录删除。<br>Power User及以上永久保留。"
    )
    routes["rules.php"] = (
        "未封存账号60天未登录封禁。封存后超过200天未登录将被封禁。Elite User及以上永久保留。"
    )
    routes["faq.php"] = "普通账号80天未登录将被封禁。"
    routes["levels.php"] = "用户等级（由低到高）：User → Power User → Elite User"
    result = official.read_official(SITE)
    assert result is not None and result.conflict
    assert result.normal_days == 60
    assert result.exempt_min_level == "Power User" and result.action == "删除"
    assert result.levels == ["User", "Power User", "Elite User"]
    assert [item.title for item in result.sources] == [
        "保号公告",
        "站规",
        "FAQ",
        "用户等级",
    ]


def test_safe_routes_only_no_profile_or_credentials(pages):
    routes, http = pages
    unsafe = [
        "//evil.invalid/faq.php",
        "https://one.invalid@evil.invalid/faq.php",
        "http://one.invalid/faq.php",
        "https://one.invalid:8443/faq.php",
        "https://[bad/",
        "javascript:alert(1)",
        "logout.php",
        "userdetails.php?id=42",
        "rules.php?action=delete",
        "rules.php?passkey=fake",
        "rules.php?id=2&token=abc",
        "faq.php?%61ction=send",
        "/settings/rules.php",
        "news.php?id=42",
    ]
    routes[""] = (
        RULES
        + "".join(f'<a href="{url}">规则</a>' for url in unsafe)
        + '<a href="faq.php" onclick="go()">帮助</a>'
    )
    routes["rules.php"] = """
        <header>alice uid 42</header><script>1天未登录删除。</script>
        <span hidden>2天未登录删除。</span><p>alice@example.invalid 3天未登录删除。</p>
        <p>cookie=test 4天未登录删除。</p><p>超过<b>50</b>天未登录将被禁用。</p>
        <a href="help.php">帮助</a>
    """
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 50 and not result.conflict
    assert result.sources == [
        official.Evidence(
            title="站规", url=BASE + "rules.php", quotes=["超过50天未登录将被禁用。"]
        )
    ]
    assert http.return_value.get_res.call_args_list == [
        call(url=BASE + path, allow_redirects=False) for path in ("", "rules.php")
    ]


@pytest.mark.parametrize(
    "body",
    [
        None,
        TimeoutError(),
        SimpleNamespace(status_code=302),
        SimpleNamespace(status_code=200, url="https://else.invalid/"),
        SimpleNamespace(status_code=200, headers={"Content-Type": "application/json"}),
        "<input type=password>30天未登录删除。",
        "<p>用户等级由低到高：User、Power User</p>",
        "注册30天后升级。下载种子7天未做种将被封禁。未登录90天不会被封禁。",
        "<p>登录成功。</p>",
        "9999天未登录将封禁账号。",
    ],
)
def test_unavailable_or_no_rule(pages, body):
    routes, _ = pages
    routes.update({"": RULES, "rules.php": body})
    assert official.read_official(SITE) is None


def test_missing_primary_rules_cannot_grant_faq_exemption(pages):
    routes, _ = pages
    routes[""] = RULES + '<a href="faq.php">常见问题</a>'
    routes["faq.php"] = "User及以上永久保留。"
    routes["rules.php"] = None
    assert official.read_official(SITE) is None


@pytest.mark.parametrize(
    "body,expected",
    [
        (None, "网络请求失败"),
        (TimeoutError(BASE + "?token=private"), "网络请求失败"),
        (SimpleNamespace(status_code=403), "HTTP 403，访问被拒绝"),
        (SimpleNamespace(status_code=404), "HTTP 404，页面不存在"),
        (SimpleNamespace(status_code=401), "请核对登录状态"),
        (SimpleNamespace(status_code=302), "页面发生跳转"),
        (
            SimpleNamespace(status_code=302, headers={"Location": "/login.php?id=42"}),
            "请核对登录状态",
        ),
        ("<input type=Password>30天未登录删除。", "请核对登录状态"),
        (ValueError("raw error with private data"), "页面无法解析"),
    ],
)
def test_primary_failure_reason_is_fixed_and_does_not_grant_faq(pages, body, expected):
    routes, _ = pages
    routes[""] = RULES + '<a href="faq.php">FAQ</a>'
    routes["faq.php"] = "User及以上永久保留。"
    routes["rules.php"] = body
    assert official.read_with_reason(SITE, official.read_official) == (
        None,
        f"站规读取失败（{expected}）",
    )


def test_notice_failure_blocks_other_rules_and_optional_failure_does_not(pages):
    routes, _ = pages
    routes[""] = RULES + '<a href="news.php?id=42">保号公告</a>'
    routes["rules.php"] = "User及以上永久保留。"
    routes["news.php?id=42"] = SimpleNamespace(status_code=404)
    assert official.read_with_reason(SITE, official.read_official) == (
        None,
        "保号公告读取失败（HTTP 404，页面不存在）",
    )
    routes[""] = RULES + '<a href="faq.php">FAQ</a>'
    routes["faq.php"] = None
    result, reason = official.read_with_reason(SITE, official.read_official)
    assert result and result.exempt_min_level == "User" and not reason


def test_diagnostic_scope_isolated_for_nested_reads_and_patched_reader(pages):
    routes, _ = pages
    routes[""] = None

    def nested(site):
        assert official.read_official(site) is None
        routes[""] = "<p>没有规则</p>"
        assert official.read_with_reason(site, official.read_official) == (
            None,
            "未识别到有效保号条款",
        )

    assert official.read_with_reason(SITE, nested) == (
        None,
        "首页读取失败（网络请求失败）",
    )
    patched = Mock(return_value=None)
    assert official.read_with_reason(SITE, patched) == (None, "")
    patched.assert_called_once_with(SITE)


def test_multiple_clauses_and_chinese_threshold(pages):
    routes, _ = pages
    routes.update(
        {
            "": RULES,
            "rules.php": "普通账号30天未登录删除，封存账号90天未登录删除。高级会员及以上免登录。",
        }
    )
    result = official.read_official(SITE)
    assert result is not None and not result.conflict
    assert result.normal_days == 30
    assert result.exempt_min_level == "高级会员"


def test_mandatory_browser_and_login_interval(pages):
    routes, _ = pages
    routes.update({"": RULES, "rules.php": "每 30 天必须使用浏览器登录一次。"})
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 30 and result.browser_only


def test_non_level_phrase_is_not_treated_as_exemption(pages):
    routes, _ = pages
    routes.update(
        {
            "": RULES,
            "rules.php": (
                "未封存账号30天不登录将被封禁，封存账号45天不登录将被封禁。"
                "6.捐赠黄星标记的账号永久保留，不受以上规则限制。"
            ),
        }
    )
    result = official.read_official(SITE)
    assert result is not None
    assert result.normal_days == 30
    assert result.exempt_min_level == "" and not result.conflict


def test_no_insecure_requests_or_guessed_paths(pages):
    routes, http = pages
    for url, cookie in [
        ("http://one.invalid", "fake"),
        ("https://user@one.invalid", "fake"),
        (BASE, " "),
    ]:
        assert official.read_official(SimpleNamespace(url=url, cookie=cookie)) is None
    http.assert_not_called()
    routes[""] = "<p>保号公告，参考 FAQ 和规则。</p>"
    assert official.read_official(SITE) is None
    http.return_value.get_res.assert_called_once_with(url=BASE, allow_redirects=False)


def test_request_budget_and_no_level_inference(pages):
    routes, http = pages
    routes[""] = '<a href="faq.php">帮助</a>' + "".join(
        f'<a href="rules.php?id={i}">站规</a>' for i in range(10)
    )
    routes["faq.php"] = "<table><tr><td>VIP</td></tr><tr><td>User</td></tr></table>"
    for i in range(10):
        routes[f"rules.php?id={i}"] = (
            "普通帳號連續 45 日未登入將被刪除。VIP及以上免登录。"
        )
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 45 and result.action == "删除"
    assert (
        not result.levels and not result.conflict and result.exempt_min_level == "VIP"
    )
    assert http.return_value.get_res.call_count <= 6


def test_wiki_subdomain_account_rules_and_encoded_path(pages):
    routes, _ = pages
    wiki = "https://wiki.one.invalid/zh/%E6%80%BB%E5%88%99"
    routes[""] = (
        '<a href="https://wiki.one.invalid/zh/home">站点规则</a>'
        f'<a href="{wiki}">站点不活跃规则</a>'
    )
    routes["https://wiki.one.invalid/zh/home"] = "欢迎"
    routes[wiki] = """
      <template slot="contents"><div>
        1.封存账号的用户连续400天不登录将被封禁帐号；
        2.未封存账号的用户连续30天不登录将被封禁帐号；
        3.新注册账号7天内无流量将被系统封禁；
        Elite User及以上等级用户封存账号后不会被删除帐号；
        Veteran User及以上等级用户会永远保留；
      </div></template>
    """
    result = official.read_official(SITE)
    assert result is not None
    assert (result.normal_days, result.zero_days) == (30, 7)
    assert result.action == "封禁"
    assert result.exempt_min_level == "Veteran User"
    assert result.sources[0].url == wiki


def test_external_wiki_crawl_uses_anonymous_client(pages):
    routes, http = pages
    routes[""] = '<a href="https://wiki.other.invalid">规则</a>'
    routes["https://wiki.other.invalid"] = (
        '<a href="/docs/rules/general-rules">总则</a>'
        '<a href="/docs/rules/user-management/account">账号规则</a>'
        '<a href="/login">登录</a>'
    )
    routes["https://wiki.other.invalid/docs/rules/user-management/account"] = (
        "veteran及以上用户会永远保留账号。"
    )
    routes["https://wiki.other.invalid/docs/rules/general-rules"] = """
        Veteran User(妙蛙花) 及以上等级用户会永远保留；
        Elite User(成蛙) 及以上等级用户封存账号后不会被删除帐号；
        Elite User(成蛙) 以下等级封存账号的用户连续365天不登录将被封禁帐号；
        已保留但连续90天不登录的非活跃用户将被冻结帐号；
        没有流量的用户（即上传、下载数据都为0）连续7天不登录，或注册满15天将被封禁账号；
        被封禁的账号，连续180天未登陆会被物理删除帐号。
    """
    result = official.read_official(SITE)
    assert result is not None
    assert (result.normal_days, result.zero_days) == (90, 7)
    assert result.exempt_min_level == "Veteran User"
    assert not result.conflict
    assert http.call_count == 2
    assert http.call_args_list[0].kwargs["cookies"] == SITE.cookie
    assert http.call_args_list[1].kwargs["cookies"] is None
    urls = [call.kwargs["url"] for call in http.return_value.get_res.call_args_list]
    assert "https://wiki.other.invalid/docs/rules/general-rules" in urls
    assert "https://wiki.other.invalid/login" not in urls


def test_inactive_wording_and_parenthetical_exemption(pages):
    routes, _ = pages
    routes.update(
        {
            "": RULES,
            "rules.php": (
                "超过182天不活跃的账号将被系统自动冻结，冻结的账号可自助无条件解冻或通过申诉有条件解冻；"
                "头号玩家(Extreme User)及以上用户会永远保留账号。"
                "被封禁的账号，连续180天不登陆会被物理删除帐号。"
            ),
        }
    )
    result = official.read_official(SITE)
    assert result is not None
    assert result.normal_days == 182 and result.action == "冻结"
    assert result.exempt_min_level == "Extreme User"


def test_login_gated_wiki_is_optional_when_rules_exist(pages):
    routes, _ = pages
    routes[""] = (
        RULES + '<a href="https://wiki.one.invalid/zh/rules/account">站点不活跃规则</a>'
    )
    routes["rules.php"] = "未封存账号30天不登录将被封禁。"
    routes["https://wiki.one.invalid/zh/rules/account"] = (
        "<input type=password>需要登录"
    )
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 30


def test_adredir_forum_topic_is_unwrapped(pages):
    routes, http = pages
    routes[""] = (
        '<a href="adredir.php?id=6&url=%2Fforums.php%3Faction%3Dviewtopic%26topicid%3D16%26page%3Dp26">'
        "规则&amp;教程</a>"
    )
    routes["forums.php?action=viewtopic&topicid=16"] = (
        "5、注册7天内特别提醒：总上传量+下载量应大于0，否则将视为僵尸用户从数据库删除。"
    )
    result = official.read_official(SITE)
    assert result is not None and result.zero_days == 7
    urls = [call.kwargs["url"] for call in http.return_value.get_res.call_args_list]
    assert BASE + "forums.php?action=viewtopic&topicid=16" in urls


def test_rules_template_used_and_home_failure_fallback(pages):
    routes, _ = pages
    routes[""] = "<p>首页没有其他规则链接。</p>"
    routes["custom.php"] = "<p>User及以上等级的账号为永久保留。</p>"
    result = official.read_official(SITE, rules_url="/custom.php")
    assert result is not None and result.exempt_min_level == "User"
    assert any(item.url == BASE + "custom.php" for item in result.sources)
    routes[""] = None
    result = official.read_official(SITE, rules_url="/custom.php")
    assert result is not None and result.exempt_min_level == "User"


def test_rules_template_failure_falls_back_to_home(pages):
    routes, _ = pages
    routes[""] = RULES + '<a href="faq.php">FAQ</a>'
    routes["faq.php"] = "普通账号80天未登录将被封禁。"
    routes["rules.php"] = "普通账号80天未登录将被封禁。"
    routes["custom.php"] = SimpleNamespace(status_code=404)
    result = official.read_official(SITE, rules_url="/custom.php")
    assert result is not None and result.normal_days == 80


def test_park_keyword_is_ignored_and_keeps_retention_level(pages):
    routes, _ = pages
    routes[""] = RULES
    routes["rules.php"] = (
        "1.Veteran User及以上等级用户会永远保留；\n"
        "2.中校及以上用户Park后不会被删除帐号。"
    )
    result = official.read_official(SITE)
    assert result is not None and not result.conflict
    assert result.exempt_min_level == "Veteran User"
    assert "Park" not in " ".join(result.sources[0].quotes)


def test_same_site_https_redirect_is_followed(pages):
    routes, _ = pages
    routes[""] = SimpleNamespace(status_code=302, headers={"Location": "/index.php"})
    routes["index.php"] = RULES
    routes["rules.php"] = "连续30天未登录删除账号。"
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 30
    assert result.sources[0].url == BASE + "rules.php"


def test_nexusphp_home_falls_back_to_common_rule_paths(pages):
    routes, http = pages
    routes[""] = '<a href="usercp.php">控制面板</a><a href="torrents.php">种子</a>'
    routes["rules.php"] = "1.Veteran User及以上等级用户会永远保留；"
    routes["faq.php"] = "Veteran User及以上用户会永远保留账号。"
    result = official.read_official(SITE)
    assert result is not None and result.exempt_min_level == "Veteran User"
    assert result.exempt_levels == ["Veteran User"]
    assert not result.conflict
    called = {item.kwargs["url"] for item in http.return_value.get_res.call_args_list}
    assert {BASE + "rules.php", BASE + "faq.php"} <= called


def test_limit_quotes_collected_separately_from_retention(pages):
    routes, _ = pages
    routes[""] = RULES
    routes["rules.php"] = (
        "盒子限速 125 MiB/s，72小时内上传量不超过3倍种子体积。<br>"
        "未封存账号30天不登录删除。<br>为什么端口会被限速？"
    )
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 30
    assert result.limit_sources
    assert result.limit_sources[0].url == BASE + "rules.php"
    quotes = " ".join(result.limit_sources[0].quotes)
    assert "盒子限速 125 MiB/s" in quotes
    assert "为什么端口" not in quotes


def test_safety_quotes_cover_hr_assessment_clients_and_keep_credentials_out(pages):
    routes, _ = pages
    routes[""] = RULES
    routes["rules.php"] = (
        "本站全站开启 H&R，下载完成后需做种满足指定小时数，否则记录一个 HR。<br>"
        "新手考核需在一个月内达到上传量、下载量、魔力值与做种率要求。<br>"
        "允许使用的客户端为 qBittorrent 与 Transmission，测试版客户端禁止使用。<br>"
        "禁止转载明显标注为禁转的资源，转载资源不得更改原目录及文件名。<br>"
        "示例账号联系邮箱 user@example.com，cookie=SECRET_COOKIE passkey=SECRET_PASSKEY<br>"
        "盒子限速 125 MiB/s，72小时内上传量不超过3倍种子体积。<br>"
        "未封存账号30天不登录删除。"
    )
    result = official.read_official(SITE)
    assert result is not None and result.normal_days == 30
    assert result.limit_sources and result.safety_sources
    safety = " ".join(
        quote for source in result.safety_sources for quote in source.quotes
    )
    assert "H&R" in safety
    assert "新手考核" in safety
    assert "qBittorrent" in safety
    assert "禁转" in safety
    dumped = result.model_dump_json()
    for secret in ("SECRET_COOKIE", "SECRET_PASSKEY", "user@example.com"):
        assert secret not in dumped
    assert all(
        "SECRET" not in quote and "user@example.com" not in quote
        for source in result.safety_sources
        for quote in source.quotes
    )
    assert all(
        "SECRET" not in quote
        for source in result.limit_sources
        for quote in source.quotes
    )


def test_failure_reason_rejects_untrusted_text():
    assert official.safe_failure_reason("cookie=SECRET passkey=SECRET") == ""
    assert official.safe_failure_reason("首页读取失败（响应状态异常）") == (
        "首页读取失败（响应状态异常）"
    )
