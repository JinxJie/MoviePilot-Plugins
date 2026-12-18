"""Exercise the actual SiteOper against the repository bootstrap's isolated SQLite DB."""

from app.db.oper.site import SiteOper
from app.plugins.siteinsights import SiteInsights


def test_host_snapshot_round_trip():
    domain = "insights-fixture.invalid"
    oper = SiteOper()
    ok, message = oper.add(
        name="测试站", domain=domain, url=f"https://{domain}", is_active=True
    )
    assert ok, message
    assert oper.update_icon("测试站", domain, "", "YWJj")
    for amount in (100, 200):
        oper.update_userdata(
            domain,
            "测试站",
            {
                "userid": "42",
                "username": "fixture",
                "upload": amount,
                "download": 50,
                "seeding": 2,
                "seeding_size": 4096,
                "seeding_info": [[1, 2048], [20, 2048]],
            },
        )
    instance = SiteInsights()
    instance.init_plugin({"hide_username": True})
    data = instance.snapshot(None)
    site = next(s for s in data.sites if s.name == "测试站")
    assert site.username == "" and site.updated.startswith(data.today)
    assert len(site.history) == 1 and site.history[0].upload == 200
    assert site.history[0].up is None
    assert sum(b.size for b in site.scarcity) == 4096
    assert site.icon == "data:image/x-icon;base64,YWJj"
    assert site.url == f"https://{domain}/"
    key = f"签到-{data.today}"
    assert instance.get_data(key=key, plugin_id="AutoSignIn") is None
    try:
        for success, message, expected in [
            (True, "已签到", True),
            (False, "未签到", False),
            (False, "访问失败", None),
        ]:
            instance.save_data(
                key=key,
                value={"results": {site.id: {"success": success, "message": message}}},
                plugin_id="AutoSignIn",
            )
            # 同日快照会复用缓存，模拟真实刷新前先失效缓存以重新收集签到结果。
            instance._snapshot_cache = None
            refreshed = instance.snapshot(None)
            assert (
                next(s for s in refreshed.sites if s.id == site.id).signed_today
                is expected
            )
    finally:
        instance.del_data(key=key, plugin_id="AutoSignIn")
    icons = {s.id: s.icon for s in instance.directory(None).sites}
    assert icons[site.id] == site.icon
    instance.init_plugin({"privacy": True})
    assert not any(s.icon for s in instance.snapshot(None).sites)
    assert not any(s.icon for s in instance.directory(None).sites)
    instance.init_plugin({"excluded": [site.id]})
    assert site.id not in {s.id for s in instance.snapshot(None).sites}
