# -*- coding: utf-8 -*-
"""参考图提示词去重（2026-12-08 精简）单测。

锁定精简后的文案，并断言被删的重复句确实不再出现——防止后续改动把重复内容加回来。
实测依据：3 分镜 × 4 臂 × 4 次（48 张），删掉这些重复句后站位 12/12、人偶残留
12/12 全程成立；「严禁照抄顶视图视角」是视角正确率的唯一防线，必须保留。
"""
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.constant import (  # noqa: E402
    SCENE_PHOTO_TOPVIEW_USAGE_NOTE,
    SHOT_TOP_VIEW_USAGE_NOTE,
    SPATIAL_REFERENCE_USAGE_NOTE,
)
from config.constant import COMPOSITION_DOOR_STATE_MARKER  # noqa: E402
from services.storyboard_reference_prompt_service import (  # noqa: E402
    REFERENCE_PRIORITY_DOOR_NOTE,
    REFERENCE_PRIORITY_WITH_3D,
    append_reference_legend,
)

# 被删掉的重复句（每条都仍由另一处承载同一规则）
REMOVED = [
    "成图的左右以这张图为准，不要左右对调",
    "人物朝向（正脸/侧脸/背影）也以这张图与构图指令的",
    "后面的场景图只提供材质和气氛，不改走廊朝向",
    "人物也不得离开 3D 标定的位置",
    "最终画面的景别、机位角度、构图与人物站位、朝向必须与该图保持一致",
    "最终画面的景别、机位角度、构图与人物站位、朝向必须与3D构图截图",
    "图中体块只表示空间位置，材质、陈设外观与人物造型一律以",
    "只提供墙面、陈设、地面与灯光的材质、色调和外观",
    "不得覆盖 3D 空间的结构、本镜机位、人物位置及门窗位置与开闭状态",
]

# 必须保留的独有防线
REQUIRED = [
    ("人偶/体块仅表示位置", SPATIAL_REFERENCE_USAGE_NOTE, "图中素色人偶与体块仅表示角色/场景的空间位置"),
    ("外观以角色参考图为准", SPATIAL_REFERENCE_USAGE_NOTE,
     "人物外观、服装、表情与整体画风必须以对应的角色/场景参考图和图片风格为准"),
    ("绿点=机位语义", SHOT_TOP_VIEW_USAGE_NOTE, "图中绿色圆点标出本镜机位所在位置"),
    ("绿短线=朝向语义", SHOT_TOP_VIEW_USAGE_NOTE, "绿色短线标出本镜机位的朝向"),
    ("严禁照抄顶视图视角", SCENE_PHOTO_TOPVIEW_USAGE_NOTE, "严禁照抄它的视角与构图"),
    ("角色图只定身份外观", REFERENCE_PRIORITY_WITH_3D, "角色参考图只决定人物身份与外观"),
    ("场景图不覆盖 3D 结构", REFERENCE_PRIORITY_WITH_3D, "不得覆盖 3D 空间的结构、人物位置、门窗位置及开闭状态"),
]

ALL = {
    "SPATIAL_REFERENCE_USAGE_NOTE": SPATIAL_REFERENCE_USAGE_NOTE,
    "SHOT_TOP_VIEW_USAGE_NOTE": SHOT_TOP_VIEW_USAGE_NOTE,
    "SCENE_PHOTO_TOPVIEW_USAGE_NOTE": SCENE_PHOTO_TOPVIEW_USAGE_NOTE,
    "REFERENCE_PRIORITY_WITH_3D": REFERENCE_PRIORITY_WITH_3D,
}


class RemovedDuplicatesTests(unittest.TestCase):
    def test_removed_sentences_are_gone(self):
        for name, text in ALL.items():
            for sentence in REMOVED:
                self.assertNotIn(sentence, text, f"{name} 不应再包含已删重复句：{sentence}")

    def test_hardcoded_corridor_is_gone(self):
        # 图例里写死「走廊」，本镜实际是大堂——该句已随去重一起删除
        for name, text in ALL.items():
            self.assertNotIn("走廊", text, f"{name} 不应再硬编码「走廊」")


class RequiredGuardsTests(unittest.TestCase):
    def test_required_clauses_present(self):
        for label, text, clause in REQUIRED:
            self.assertIn(clause, text, f"必须保留的防线缺失：{label}")

    def test_lengths(self):
        self.assertEqual(len(SPATIAL_REFERENCE_USAGE_NOTE), 72)
        self.assertEqual(len(SHOT_TOP_VIEW_USAGE_NOTE), 61)
        self.assertEqual(len(SCENE_PHOTO_TOPVIEW_USAGE_NOTE), 22)
        self.assertEqual(len(REFERENCE_PRIORITY_WITH_3D), 96)
        self.assertEqual(len(REFERENCE_PRIORITY_DOOR_NOTE), 56)


class DoorNoteConditionalTests(unittest.TestCase):
    """门窗那句只在构图指令含【门窗状态】时注入。"""

    ITEMS = [
        {"type": "3D空间构图", "name": "本镜机位视角", "url": "/u/1.png", "source_type": "three_shot"},
        {"type": "角色", "name": "赵志高", "url": "/u/2.png", "source_type": "character"},
    ]
    BASE = "【构图指令】赵志高位于画面右侧。"
    DOOR = BASE + "【门窗状态】入户门门板处于关闭状态。"

    def _legend(self, prompt):
        return append_reference_legend(
            prompt, self.ITEMS,
            include_door_note=COMPOSITION_DOOR_STATE_MARKER in prompt,
        )

    def test_absent_without_door_fact(self):
        out = self._legend(self.BASE)
        self.assertNotIn("不得自行画成敞开", out)
        self.assertIn("参考图使用优先级：", out)

    def test_present_with_door_fact(self):
        out = self._legend(self.DOOR)
        self.assertIn("不得自行画成敞开", out)

    def test_flag_defaults_to_off(self):
        # 不传标志位时默认不注入（保守：老调用方行为不变）
        out = append_reference_legend(self.DOOR, self.ITEMS)
        self.assertNotIn("不得自行画成敞开", out)

    def test_door_note_is_its_own_constant(self):
        self.assertNotIn("不得自行画成敞开", REFERENCE_PRIORITY_WITH_3D)
        self.assertIn("不得自行画成敞开", REFERENCE_PRIORITY_DOOR_NOTE)


if __name__ == "__main__":
    unittest.main()
