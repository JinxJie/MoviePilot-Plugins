from app.plugins.siteinsights import field_rules
from app.plugins.siteinsights.field_rules import (
    FieldRule,
    all_values,
    first_value,
    rule_values,
)
from lxml import html as LH


def test_field_rule_xpath_order_attr_and_filters():
    root = LH.fromstring(
        """
        <div>
          <span class="label">做种积分</span><span class="val">1.2万</span>
          <time class="t" title="2026-12-13 08:00:00">3 days ago</time>
          <a class="u" href="/userdetails.php?id=42">Profile</a>
          <b class="VeteranUser_Name">name</b>
        </div>
        """
    )
    rules = (
        FieldRule(
            "seed_points",
            (
                "//span[contains(@class,'missing')]/following-sibling::span[1]",
                "//span[contains(@class,'val')]",
            ),
            filters=("parse_number",),
        ),
    )
    assert first_value(root, rules) == "12000"
    assert (
        first_value(
            root,
            (FieldRule("join", ("//time/@title",), filters=("parse_date",)),),
        )
        == "2026-12-13"
    )
    assert (
        first_value(
            root,
            (
                FieldRule(
                    "join",
                    ("//time",),
                    extract="attr",
                    attr="title",
                    filters=("parse_time",),
                ),
            ),
        )
        == "2026-12-13 08:00:00"
    )
    assert (
        first_value(
            root,
            (
                FieldRule(
                    "uid",
                    ("//a[@class='u']",),
                    extract="href",
                    filters=("query_param:id",),
                ),
            ),
        )
        == "42"
    )
    assert (
        first_value(
            root,
            (
                FieldRule(
                    "level",
                    ("//b",),
                    extract="attr",
                    attr="class",
                    filters=("level_class",),
                ),
            ),
        )
        == "VeteranUser"
    )
    assert (
        first_value(
            root,
            (
                FieldRule(
                    "split", ("//span[@class='val']",), filters=("split_text:万:0",)
                ),
            ),
        )
        == "1.2"
    )


def test_invalid_xpaths_and_overlong_are_ignored():
    root = LH.fromstring("<p>ok</p>")
    long_xpath = "//p[" + "contains(.,'x') and " * 40 + "1=1]"
    assert len(long_xpath) > field_rules.MAX_XPATH_LENGTH
    rules = (FieldRule("x", ("//*[", long_xpath, "//p"), filters=("normalize_space",)),)
    assert first_value(root, rules) == "ok"
    many = "\n".join(f"//p[{i}]" for i in range(8))
    assert len(field_rules.parse_xpath_lines(many)) == 5


def test_conflict_values_are_collected_for_caller():
    root = LH.fromstring("<tr><td>2026-12-12</td></tr><tr><td>2026-12-13</td></tr>")
    rules = (
        FieldRule("last_login", ("//tr[1]/td",), filters=("normalize_space",)),
        FieldRule("last_login", ("//tr[2]/td",), filters=("normalize_space",)),
    )
    assert all_values(root, rules) == ["2026-12-12", "2026-12-13"]
    assert rule_values(root, rules[0]) == ["2026-12-12"]


def test_engine_detection_and_presets():
    nexus = LH.fromstring(
        '<table><tr><td class="rowhead">最近登录</td><td class="rowfollow">2026-12-13 10:00</td></tr>'
        '<tr><td class="rowhead">等级</td><td><img title="Veteran User"></td></tr>'
        '<tr><td class="rowhead">做种积分</td><td>834,658.8</td></tr>'
        '<tr><td class="rowhead">加入日期</td><td>2025-06-23 23:22:04</td></tr>'
        '<tr><td class="rowhead">最近动向</td><td>2026-12-16 13:40:00</td></tr></table>'
    )
    assert field_rules.detect_engine(nexus) == "nexusphp"
    assert (
        first_value(nexus, field_rules.preset_rules("nexusphp", "level_name"))
        == "Veteran User"
    )
    class_only = LH.fromstring('<div class="user_Name Veteran_User_Name">name</div>')
    assert (
        first_value(class_only, field_rules.preset_rules("nexusphp", "level_name"))
        == "Veteran User"
    )
    username_class = LH.fromstring('<a class="User_Name">name</a>')
    assert (
        first_value(username_class, field_rules.preset_rules("nexusphp", "level_name"))
        == ""
    )
    assert (
        first_value(nexus, field_rules.preset_rules("nexusphp", "seed_points"))
        == "834658.8"
    )
    assert (
        first_value(nexus, field_rules.preset_rules("nexusphp", "last_login"))
        == "2026-12-13 10:00"
    )
    assert (
        first_value(nexus, field_rules.preset_rules("nexusphp", "join_time"))
        == "2025-06-23 23:22:04"
    )
    joined_meta = LH.fromstring(
        '<p class="upf-meta"><span>Joined  12 Nov 2025   · 1 year ago</span>'
        "<span>Last seen just now</span></p>"
    )
    assert (
        first_value(joined_meta, field_rules.preset_rules("nexusphp", "join_time"))
        == "Joined 12 Nov 2025 · 1 year ago"
    )

    unit3d = LH.fromstring(
        '<div class="content"><span class="badge-user" title="Power User">Power User</span>'
        '<dl><dt>Last login</dt><dd><time title="2026-12-12 08:00">x</time></dd></dl>'
        '<time class="profile__registration" datetime="2024-01-02T00:00:00Z">x</time></div>'
    )
    assert field_rules.detect_engine(unit3d) == "unit3d"
    assert (
        first_value(unit3d, field_rules.preset_rules("unit3d", "level_name"))
        == "Power User"
    )
    assert (
        first_value(unit3d, field_rules.preset_rules("unit3d", "last_login"))
        == "2026-12-12 08:00"
    )
    assert (
        first_value(unit3d, field_rules.preset_rules("unit3d", "join_time"))
        == "2024-01-02T00:00:00Z"
    )
    assert field_rules.detect_engine(LH.fromstring("<p>nothing</p>")) == ""
    assert (
        field_rules.detect_engine(
            LH.fromstring("<p>nothing</p>"), explicit="gazelle_json"
        )
        == "gazelle_json"
    )
    assert field_rules.detect_engine(unit3d, explicit="custom") == ""
    assert field_rules.profile_preset_url("nexusphp") == "/userdetails.php?id={uid}"
    assert (
        field_rules.profile_preset_url("unit3d", username="alice")
        == "/users/{username}"
    )


def test_gazelle_fields_envelopes_zero_and_identity():
    payload = {
        "response": {
            "id": 42,
            "username": "alice",
            "stats": {"joinedDate": "2024-01-02", "lastAccess": "2026-12-13 10:00:00"},
            "userstats": {
                "class": "Power User",
                "bonusPoints": 0,
                "bonusPointsPerHour": 12.5,
                "seedingBonusPointsPerHour": 3.5,
                "seedingSize": 12345,
                "seedingBonusPoints": 0,
            },
            "community": {"seeding": 10, "uploaded": 100, "downloaded": 50},
        }
    }
    fields = field_rules.gazelle_fields(payload)
    assert fields["id"] == "42" and fields["username"] == "alice"
    assert fields["level_name"] == "Power User"
    assert fields["bonus"] == 0 and fields["seed_points"] == 0
    assert fields["bonus_per_hour"] == 12.5 and fields["seeding_bonus_per_hour"] == 3.5
    assert (
        fields["join_time"] == "2024-01-02"
        and fields["last_activity"] == "2026-12-13 10:00:00"
    )
    assert (
        field_rules.gazelle_fields({"data": {"id": 1, "username": "b"}})["username"]
        == "b"
    )
    assert field_rules.gazelle_fields({"bad": 1}) == {}
