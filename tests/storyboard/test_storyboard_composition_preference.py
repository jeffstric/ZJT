"""构图倾向（composition_preference）下线回归。

2026-12-08 起构图倾向整体下线：它与分镜级权威信息（3D 机位 / 3D 站位 /
分镜景别）抢方向盘，且第 4 轮 A/B 证明移除后与 3D 构图指令并存无可见差异。
本文件锁定「不再继承 / 不再落库 / 不再进接口响应 / 不再拼进提示词」四条口径。
"""
from api import storyboard as storyboard_api
from model import storyboard as storyboard_model
from model import world as world_model


class _WorldWithComposition:
    visual_style = "cinematic"
    composition_preference = "center composition, low angle"


def test_build_storyboard_defaults_no_longer_inherits_composition_preference():
    defaults = storyboard_api.build_storyboard_defaults(_WorldWithComposition(), {})

    assert "composition_preference" not in defaults
    assert defaults["style"] == "cinematic"


def test_storyboard_create_table_sql_no_longer_contains_composition_preference():
    assert "composition_preference" not in storyboard_model.CREATE_TABLE_SQL


def test_world_create_table_sql_no_longer_contains_composition_preference():
    assert "composition_preference" not in world_model.CREATE_TABLE_SQL


def test_storyboard_to_dict_no_longer_exposes_composition_preference():
    storyboard = storyboard_model.Storyboard(id=1, composition_preference="三分法")

    assert "composition_preference" not in storyboard.to_dict()


def test_world_to_dict_no_longer_exposes_composition_preference():
    world = world_model.World(id=1, composition_preference="三分法")

    assert "composition_preference" not in world.to_dict()


def test_composition_suffix_feature_flag_defaults_to_disabled():
    from config.constant import StoryboardFeatureFlags

    assert StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED is False
