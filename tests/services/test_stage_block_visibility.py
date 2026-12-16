"""布景可见性纯函数（stage_block_visibility / 事实行 / desc_stage_conflicts）。

真机数据 fixture（2026-11-28 故事板19分镜1 / scene 914，几何逐位一致）：
竖屏 9:16、FOV 45 机位水平全视场仅约 26.2°——储物柜B/C/D、洗手台、窗框
在画面外，储物柜A/长凳只露一角；同一机位换 16:9 后储物柜列/长凳入画。
旧链路三道防线（构图指令/隔离点名/校对预筛）都不覆盖布景层，本组函数是
校对器布景事实/预筛与引擎 desc_stage_conflict 诊断的共享地基。
"""
import pytest

from services.storyboard_spatial.three_code import parse_stage_blocks
from services.storyboard_spatial.three_composition import (
    STAGE_VIS_EDGE,
    STAGE_VIS_IN_FRAME,
    STAGE_VIS_OFF,
    desc_stage_conflicts,
    stage_block_visibility,
    stage_visibility_fact_lines,
)
from services.storyboard_spatial.three_framing import parse_three_code

# 保安更衣室 world（location 10，节选与真机一致的布景/机位）
SB19_WORLD = """startScene('保安更衣室');
makeStage('地面', 6.0, 9.0, 0, 0, {h: 0.05, color: 0xb8b8b0});
makeStage('左墙', 0.2, 9.0, 3.0, 0, {h: 3.0});
makeStage('右墙', 0.2, 9.0, -3.0, 0, {h: 3.0});
makeStage('门楣', 1.4, 0.2, 0, -4.5, {h: 0.6, y: 2.4});
makeStage('储物柜A', 0.5, 1.8, 2.7, -3.2, {h: 2.0});
makeStage('储物柜B', 0.5, 1.8, 2.7, -1.4, {h: 2.0});
makeStage('储物柜C', 0.5, 1.8, 2.7, 0.4, {h: 2.0});
makeStage('储物柜D', 0.5, 1.8, 2.7, 2.2, {h: 2.0});
makeStage('长凳', 0.6, 2.6, 0.6, 1.2, {h: 0.45});
makeStage('洗手台', 0.6, 0.5, -2.6, 3.6, {h: 0.85});
makeStage('镜子', 0.05, 0.7, -2.85, 3.6, {h: 0.8, y: 1.6});
makeStage('窗框', 1.2, 0.1, 0.8, 4.4, {h: 0.7, y: 2.0});
setAnchor('default', 0.100, 1.600, -3.800, 0.600, 1.300, 4.000, 45.0);"""

# scene 914 落库机位（绿标）
SB19_CAMERA = parse_three_code(
    "setCamera(-1.9, 1.65, 3.6, 0.0, 1.15, -2.4, 45);"
)["camera"]

# scene 914 描述原文节选（无左右字素、点名储物柜/长凳/洗手台/高窗）
SB19_DESC = (
    "全景：【【李卫国】】站在更衣室门内侧的通道上，身后是半开的门板与门框，"
    "前方沿墙排开一组灰色金属储物柜，房间中央横着一张深色木质长凳，"
    "远端墙上开着一扇高窗，窗下有白色立柱洗手台与方镜；"
    "画面以纵深透视线条延伸，人物落在三分线交叉处。"
)

PORTRAIT = 9.0 / 16.0
LANDSCAPE = 16.0 / 9.0


@pytest.fixture
def vis_portrait():
    return stage_block_visibility(SB19_CAMERA, parse_stage_blocks(SB19_WORLD), PORTRAIT)


def _vis_by_name(vis_list):
    return {item["name"]: item for item in vis_list}


def test_visibility_matches_real_projection_portrait(vis_portrait):
    """竖屏绿标机位：与调查重放一致——画外/擦边/入画三档各归其位。"""
    by_name = _vis_by_name(vis_portrait)
    assert by_name["储物柜B"]["visibility"] == STAGE_VIS_OFF
    assert by_name["储物柜C"]["visibility"] == STAGE_VIS_OFF
    assert by_name["储物柜D"]["visibility"] == STAGE_VIS_OFF
    assert by_name["储物柜A"]["visibility"] == STAGE_VIS_EDGE
    assert by_name["长凳"]["visibility"] == STAGE_VIS_EDGE
    assert by_name["长凳"]["zone"] == "画面右下角"
    assert by_name["洗手台"]["visibility"] == STAGE_VIS_OFF
    assert by_name["窗框"]["visibility"] == STAGE_VIS_OFF
    assert by_name["门楣"]["visibility"] == STAGE_VIS_IN_FRAME
    # 地面不参与（任何机位都踩在上面）
    assert "地面" not in by_name
    # 按距机位由近到远排序
    dists = [item["dist"] for item in vis_portrait]
    assert dists == sorted(dists)


def test_visibility_aspect_changes_verdict():
    """同一机位换 16:9：储物柜A/B、长凳入画——画幅是可见性的决定变量。"""
    vis = _vis_by_name(
        stage_block_visibility(SB19_CAMERA, parse_stage_blocks(SB19_WORLD), LANDSCAPE)
    )
    assert vis["储物柜A"]["visibility"] == STAGE_VIS_IN_FRAME
    assert vis["储物柜B"]["visibility"] == STAGE_VIS_IN_FRAME
    assert vis["长凳"]["visibility"] == STAGE_VIS_IN_FRAME


def test_visibility_fail_open_without_aspect():
    """缺画幅不判定（宁缺毋错）：返回空表，校对器/诊断不出布景事实。"""
    assert stage_block_visibility(SB19_CAMERA, parse_stage_blocks(SB19_WORLD), None) == []
    assert stage_block_visibility(None, parse_stage_blocks(SB19_WORLD), PORTRAIT) == []
    assert stage_block_visibility(SB19_CAMERA, [], PORTRAIT) == []


def test_fact_lines_group_by_base_name(vis_portrait):
    """同基名成员（储物柜A~D）合并一行、逐成员短语；行内含入画位置词。"""
    lines = stage_visibility_fact_lines(vis_portrait)
    locker = next(line for line in lines if line.startswith("储物柜："))
    assert "储物柜A仅在画面右侧露出一角" in locker
    assert "储物柜B不在画面内（视野外）" in locker
    bench = next(line for line in lines if line.startswith("长凳："))
    assert "画面右下角" in bench
    door = next(line for line in lines if line.startswith("门楣："))
    assert "入画" in door


def test_desc_conflicts_match_real_desc(vis_portrait):
    """真机描述：储物柜/长凳（擦边）与洗手台（画外）命中；有成员入画不冲突。"""
    conflicts = {item["label"]: item for item in desc_stage_conflicts(SB19_DESC, vis_portrait)}
    assert set(conflicts) == {"储物柜", "长凳", "洗手台"}
    assert conflicts["长凳"]["kind"] == "edge"
    assert "房间中央横着一张深色木质长凳" == conflicts["长凳"]["clause"]
    assert conflicts["洗手台"]["kind"] == "off"
    assert "储物柜" in conflicts["储物柜"]["clause"]
    # 事实行随冲突返回（诊断/覆盖句引用）
    assert "露出一角" in conflicts["储物柜"]["fact"]


def test_desc_conflicts_empty_when_group_has_in_frame_member():
    """横屏下储物柜A/B 入画 →「沿墙排开储物柜」放行（不误伤真实全景）。"""
    vis = stage_block_visibility(SB19_CAMERA, parse_stage_blocks(SB19_WORLD), LANDSCAPE)
    labels = {item["label"] for item in desc_stage_conflicts(SB19_DESC, vis)}
    assert "储物柜" not in labels
    assert "长凳" not in labels


def test_desc_conflicts_skip_unmentioned_blocks(vis_portrait):
    """描述没点名的块（墙/门楣/镜子）不出冲突——检测只对描述负责。"""
    conflicts = desc_stage_conflicts("【【李卫国】】站在门内侧。", vis_portrait)
    assert conflicts == []
