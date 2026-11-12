"""场景参考图挑选：长名优先、同一地址只留一张、短名略过。"""
from services.storyboard_spatial.scene_ref_images import (
    carried_scene_from_context,
    scene_ref_message_content,
    select_scene_ref_candidates,
)


def _tree():
    return [
        {
            "id": 1,
            "name": "霍格沃茨",
            "reference_image": "/upload/location/pic/parent.png",
            "children": [
                {
                    "id": 15,
                    "name": "霍格沃茨礼堂外长走廊",
                    "reference_image": "/upload/location/pic/hall.png",
                    "children": [],
                }
            ],
        },
        {
            "id": 2,
            "name": "南瓜田",
            "reference_image": "",
            "reference_images": [{"url": "/upload/location/pic/field.png"}],
            "children": [],
        },
        {
            "id": 3,
            "name": "礼堂侧门",
            "reference_image": "/upload/location/pic/door.png",
            "children": [],
        },
        {
            "id": 4,
            "name": "厅",
            "reference_image": "/upload/location/pic/short.png",
            "children": [],
        },
        {
            "id": 5,
            "name": "没被写到的院子",
            "reference_image": "/upload/location/pic/yard.png",
            "children": [],
        },
    ]


def test_select_prefers_longer_names_and_caps_at_two():
    script = "埃文站在霍格沃茨礼堂外长走廊里，远处是南瓜田，旁边是礼堂侧门。"
    chosen = select_scene_ref_candidates(_tree(), script)

    assert [item["name"] for item in chosen] == ["霍格沃茨礼堂外长走廊", "礼堂侧门"]
    assert [item["url"] for item in chosen] == [
        "/upload/location/pic/hall.png",
        "/upload/location/pic/door.png",
    ]


def test_select_skips_short_names_and_unmentioned_locations():
    script = "厅里只有南瓜田。"
    chosen = select_scene_ref_candidates(_tree(), script)

    assert [item["name"] for item in chosen] == ["南瓜田"]
    assert chosen[0]["url"] == "/upload/location/pic/field.png"


def test_select_drops_parent_when_its_name_is_inside_a_longer_match():
    script = "霍格沃茨礼堂外长走廊"
    chosen = select_scene_ref_candidates(_tree(), script)

    assert [item["name"] for item in chosen] == ["霍格沃茨礼堂外长走廊"]


def test_carried_scene_is_not_attached_again():
    script = "埃文仍在霍格沃茨礼堂外长走廊里，接着走到南瓜田。"
    chosen = select_scene_ref_candidates(
        _tree(),
        script,
        carried_scene={"name": "霍格沃茨礼堂外长走廊", "db_id": 15},
    )

    assert [item["name"] for item in chosen] == ["南瓜田"]


def test_same_scene_by_db_id_is_not_attached_again():
    script = "霍格沃茨礼堂外长走廊"
    chosen = select_scene_ref_candidates(
        _tree(),
        script,
        carried_scene={"name": "走廊别名", "db_id": 15},
    )

    assert chosen == []


def test_carried_scene_reads_the_previous_shot_location():
    carried = carried_scene_from_context({
        "previous_tail_summary": [{"location_id": "loc_001"}],
        "accepted_registry": {
            "locations": [{
                "id": "loc_001",
                "name": "霍格沃茨礼堂外长走廊",
                "location_db_id": 15,
            }]
        },
    })

    assert carried == {"name": "霍格沃茨礼堂外长走廊", "db_id": 15}


def test_carried_scene_falls_back_to_start_scene_name():
    carried = carried_scene_from_context({
        "previous_three_scene_code": "startScene('南瓜田');\nsetCamera(0, 1.5, 3, 0, 1, 0, 40);",
    })

    assert carried == {"name": "南瓜田", "db_id": None}


def test_message_stays_a_string_without_images():
    assert scene_ref_message_content("纯文字", []) == "纯文字"


def test_message_appends_image_url_parts():
    content = scene_ref_message_content(
        "纯文字",
        [{"name": "长走廊", "data_url": "data:image/jpeg;base64,QQ"}],
    )

    assert content[0] == {"type": "text", "text": "纯文字"}
    assert content[1]["type"] == "text"
    assert "长走廊" in content[1]["text"]
    assert "哪一侧" in content[1]["text"]
    assert content[2] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,QQ"},
    }
