# -*- coding: utf-8 -*-
"""人偶名对账的「链上已建立的名字不改」回归（actor_name_reconcile 最小修复）。

背景：对账只作用于当前这一镜，人偶身份却是整条重放链共用的。上游已按称呼
makeActor 出来的人偶（辉哥），本镜被改成 moveActor('张兆辉') 后，沙箱对不认识
的名字会隐式新建——同一个人变成两个、原人偶停在旧位置（2026-12-18 复现）。

守护点：
- 代码名在链上已建立（established_names）→ 保留称呼，moveActor / hold 引用都不动；
- 不传 established_names 时行为不变（称呼仍对账成全名）；
- 链上没建立过的称呼（本镜新入场）照常对账，hold 引用同步改名；
- 链上用的是全名、本镜写了称呼 → 对账回全名（与链一致）；
- 链上名字按代码名同一规则归一后比较（分隔符 / 括号差异不算不同名）。
"""
import unittest

from services.storyboard_spatial.actor_name_reconcile import (
    extract_actor_names,
    reconcile_actor_names,
)

ROSTER = ["李健明", "张兆辉", "苏嘉怡", "何秀莲", "陈国威"]
UPSTREAM = (
    "startScene('303室案发现场');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeActor('辉哥', 0.5, 1.2, {facing: 0});\n"
    "setCamera(0, 1.5, 4, 0, 1, 0, 45);\n"
)
CONTINUATION = (
    "moveActor('辉哥', 1.5, 1.0);\n"
    "makeProp('维修钥匙串', 0.8, 1.0, {id: 'prop_001', hold: '辉哥'});\n"
    "setCamera(0, 1.5, 4, 0, 1, 0, 45);\n"
)


class EstablishedChainNamesTest(unittest.TestCase):

    def test_established_nickname_is_kept(self):
        new_code, mapping = reconcile_actor_names(
            CONTINUATION, ROSTER, established_names=extract_actor_names(UPSTREAM))
        self.assertEqual(mapping, {})
        self.assertEqual(new_code, CONTINUATION)

    def test_without_established_names_behaviour_is_unchanged(self):
        new_code, mapping = reconcile_actor_names(CONTINUATION, ROSTER)
        self.assertEqual(mapping, {"辉哥": "张兆辉"})
        self.assertIn("moveActor('张兆辉', 1.5, 1.0);", new_code)
        self.assertIn("hold: '张兆辉'", new_code)

    def test_new_entrant_alias_still_reconciled(self):
        code = CONTINUATION + "makeActor('莲姐', -0.5, 0.6, {facing: 90});"
        new_code, mapping = reconcile_actor_names(
            code, ROSTER, established_names=extract_actor_names(UPSTREAM))
        # 辉哥已在链上 → 不改；莲姐是本镜新入场 → 对账成何秀莲
        self.assertEqual(mapping, {"莲姐": "何秀莲"})
        self.assertIn("moveActor('辉哥', 1.5, 1.0);", new_code)
        self.assertIn("hold: '辉哥'", new_code)
        self.assertIn("makeActor('何秀莲', -0.5, 0.6, {facing: 90});", new_code)

    def test_alias_maps_back_when_chain_uses_full_name(self):
        chain = UPSTREAM.replace("makeActor('辉哥'", "makeActor('张兆辉'")
        new_code, mapping = reconcile_actor_names(
            CONTINUATION, ROSTER, established_names=extract_actor_names(chain))
        self.assertEqual(mapping, {"辉哥": "张兆辉"})
        self.assertIn("moveActor('张兆辉', 1.5, 1.0);", new_code)
        self.assertIn("hold: '张兆辉'", new_code)

    def test_established_names_compared_after_normalization(self):
        new_code, mapping = reconcile_actor_names(
            CONTINUATION, ROSTER, established_names=["【辉 哥】"])
        self.assertEqual(mapping, {})
        self.assertEqual(new_code, CONTINUATION)

    def test_extract_actor_names_covers_whole_chain(self):
        chain = "\n".join([
            UPSTREAM,
            "moveActor('辉哥', 1.5, 1.0);",
            "makeActor('莲姐', -0.5, 0.6);",
            "removeActor('辉哥');",
        ])
        self.assertEqual(extract_actor_names(chain), ["辉哥", "莲姐"])

    def test_default_argument_keeps_old_signature_usable(self):
        self.assertEqual(reconcile_actor_names("", ROSTER), ("", {}))
        self.assertEqual(reconcile_actor_names(CONTINUATION, []), (CONTINUATION, {}))


if __name__ == "__main__":
    unittest.main()
