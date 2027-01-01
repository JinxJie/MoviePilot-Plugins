from app.plugins.siteinsights import site_routes

BASE = "https://one.invalid/"


def test_expand_template_encodes_placeholders_and_skips_missing():
    assert (
        site_routes.expand_template(
            "/userdetails.php?id={uid}", BASE, userid="42", purpose="profile"
        )
        == "https://one.invalid/userdetails.php?id=42"
    )
    assert (
        site_routes.expand_template(
            "/users/{username}", BASE, username="中文 名/a&b", purpose="profile"
        )
        == "https://one.invalid/users/%E4%B8%AD%E6%96%87%20%E5%90%8D%2Fa%26b"
    )
    assert site_routes.expand_template("/userdetails.php?id={uid}", BASE) == ""
    assert site_routes.expand_template("/users/{username}", BASE, userid="42") == ""
    assert (
        site_routes.expand_template("/rules.php", BASE, purpose="rules")
        == "https://one.invalid/rules.php"
    )


def test_reject_unsafe_templates_and_action_paths():
    unsafe = [
        "http://one.invalid/rules.php",
        "https://one.invalid/rules.php",
        "//evil.invalid/rules.php",
        "/../rules.php",
        "/rules/../x.php",
        "/rules\\x.php",
        "/rules\n.php",
        "/rules.php#x",
        "/rules%2f..%2fx",
        "/rules/{unknown}",
        "/logout.php",
        "/park.php",
        "/delete.php",
        "/download.php?id=1",
        "/search.php",
        "/takelogin.php",
        "/rules.php?action=logout",
        "/" + "a" * 520,
    ]
    for template in unsafe:
        assert (
            site_routes.expand_template(template, BASE, userid="1", username="u") == ""
        ), template
    for ok in [
        "/userdetails.php?id={uid}",
        "/users/alice",
        "/control_panel.php",
        "/faq.php",
    ]:
        assert site_routes.validate_template_for_frontend(ok) == "", ok


def test_default_candidate_order_matches_legacy():
    assert site_routes.profile_candidates(BASE, "42", "alice") == [
        BASE + "userdetails.php?id=42",
        BASE + "user.php?id=42",
        BASE + "u/42",
        BASE + "user.php?u=42",
        BASE + "user/42",
        BASE + "users/alice",
    ]
    uuid = "12345678-1234-1234-1234-1234567890ab"
    assert site_routes.profile_candidates(BASE, uuid, "")[0] == (
        BASE + f"userdetails.php?uuid={uuid}"
    )
    assert site_routes.profile_candidates(BASE, "42", "")[-1] == BASE + "users/42"
    assert site_routes.profile_candidates(
        BASE, "42", "alice", "/profile/{uid}", "/userdetails.php?id={uid}"
    )[:2] == [BASE + "profile/42", BASE + "userdetails.php?id=42"]


def test_discover_profile_links_scores_and_excludes_other_users():
    html = """
    <div class="user-panel">
      <a href="userdetails.php?id=42">个人中心</a>
      <a href="/users/alice">alice</a>
    </div>
    <a href="userdetails.php?id=99">个人中心</a>
    <a href="logout.php">退出</a>
    <a href="park.php">封存</a>
    <a href="search.php?q=1">搜索</a>
    <a href="download.php?id=1">下载</a>
    <div style="display:none"><a href="userdetails.php?id=42">隐藏</a></div>
    <a href="javascript:go()" >js</a>
    <a href="/dynamic-profile" title="个人中心">个人中心</a>
    <a href="https://other.invalid/userdetails.php?id=42">外站</a>
    <a href="http://one.invalid/userdetails.php?id=42">明文</a>
    <a href="https://user:pass@one.invalid/userdetails.php?id=42">凭据</a>
    """
    links = site_routes.discover_profile_links(html, BASE, "42", "alice")
    assert links[0] == BASE + "userdetails.php?id=42"
    assert BASE + "users/alice" in links
    assert BASE + "dynamic-profile" in links
    assert all("id=99" not in link for link in links)
    assert all(
        not any(word in link for word in ("logout", "park", "search", "download"))
        for link in links
    )
    assert len(links) <= 6


def test_discover_profile_links_ignores_onclick_and_hidden():
    html = """
    <a href="userdetails.php?id=42" onclick="go()">个人中心</a>
    <template><a href="userdetails.php?id=42">个人中心</a></template>
    <a href="userdetails.php?id=42" download>个人中心</a>
    """
    assert site_routes.discover_profile_links(html, BASE, "42", "alice") == []


def test_fetch_discovered_profiles_follows_same_host_redirects_only():
    class Response:
        def __init__(self, status, text="", location=""):
            self.status_code = status
            self.text = text
            self.headers = {"Location": location} if location else {}

    calls = []

    class Client:
        def get_res(self, url, allow_redirects):
            calls.append(url)
            assert not allow_redirects
            if url == BASE:
                return Response(302, location="/index.php")
            if url == BASE + "index.php":
                return Response(200, '<a href="userdetails.php?id=42">个人中心</a>')
            return Response(404)

    links, count = site_routes.fetch_discovered_profiles(Client(), BASE, "42", "alice")
    assert links == [BASE + "userdetails.php?id=42"] and count == 2
    calls.clear()

    class LoginRedirect(Client):
        def get_res(self, url, allow_redirects):
            calls.append(url)
            return Response(302, location="/login.php")

    assert site_routes.fetch_discovered_profiles(
        LoginRedirect(), BASE, "42", "alice"
    ) == ([], 1)
    assert site_routes.fetch_discovered_profiles(
        LoginRedirect(), BASE, "42", "alice", with_reason=True
    ) == ([], 1, "logged_out")

    class CrossHost(Client):
        def get_res(self, url, allow_redirects):
            return Response(302, location="https://evil.invalid/x")

    assert site_routes.fetch_discovered_profiles(CrossHost(), BASE, "42", "alice") == (
        [],
        1,
    )
