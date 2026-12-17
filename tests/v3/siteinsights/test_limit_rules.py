from app.plugins.siteinsights.limit_rules import parse_limit_quotes


def test_parse_clear_speed_and_72h_limits():
    fields = parse_limit_quotes(
        [
            "任意用户等级，单种上传速度超过125MB/S，系统自动封禁帐户。",
            "2).种子发布（包括盒子发种）或置顶后的 72 小时内，若盒子上传量已达种子体积的 3 倍，后续上传流量将不再计入统计；",
            "VIP 刷流限速 200 MiB/s。",
            "发种限速 100 MiB/s。",
            "家宽发种计算上传按2倍上传；盒子发种计算上传按单倍上传。",
            "本站采用白盒规则。",
        ]
    )
    assert fields["box"] == "白盒"
    assert fields["user"] == "125 MB/s"
    assert fields["vip"] == "200 MiB/s"
    assert fields["limit72h"] == "3倍种子体积限制"
    assert fields["upload"] == "100 MiB/s"
    assert fields["home"] == "2倍上传"
    assert fields["box_upload"] == "单倍上传"


def test_parse_ambiguous_or_missing_values_stay_blank():
    fields = parse_limit_quotes(
        [
            "盒子限速 100 MiB/s，具体以站点规则为准。",
            "上传速度限制为 50 MiB/s，VIP 上传速度限制为 80 MiB/s。",
            "72小时内上传量限制为种子体积的2倍，另有说明称可能为3倍。",
        ]
    )
    assert fields["box"] == ""
    assert fields["user"] == ""
    assert fields["vip"] == ""
    assert fields["limit72h"] == ""
    assert fields["upload"] == ""
    assert fields["home"] == ""
    assert fields["box_upload"] == ""


def test_speed_units_are_preserved_and_non_vip_is_not_free():
    fields = parse_limit_quotes(
        [
            "非VIP不限速，VIP 用户不受此限制。",
            "单种上传速度超过100 MB/s，系统自动封禁。",
            "另一站点单种上传速度超过100 MiB/s，系统自动封禁。",
        ]
    )
    assert fields["vip"] == ""
    assert fields["user"] == ""
    assert parse_limit_quotes(["单种上传速度超过100 MB/s，系统自动封禁。"])["user"] == (
        "100 MB/s"
    )
    assert parse_limit_quotes(["单种上传速度超过100 MiB/s，系统自动封禁。"])[
        "user"
    ] == ("100 MiB/s")
