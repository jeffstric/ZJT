# -*- coding: utf-8 -*-
"""角色生图外观锚点（services/character_appearance_anchor_service.py）单元测试。

覆盖：参考图 URL 归一化、主参考图选取、VL 返回清洗、锚点段拼装（图号一致性、
过期跳过、单人镜头不注入）、异步触发去重。不触网、不连库。
"""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services import character_appearance_anchor_service as svc  # noqa: E402


class NormalizeUrlTests(unittest.TestCase):
    def test_strips_host_and_keeps_upload_path(self):
        self.assertEqual(
            svc.normalize_reference_url("http://host/upload/character/pic/a.png"),
            "upload/character/pic/a.png",
        )
        self.assertEqual(
            svc.normalize_reference_url("/upload/character/pic/a.png"),
            "upload/character/pic/a.png",
        )

    def test_empty_and_non_upload(self):
        self.assertEqual(svc.normalize_reference_url(""), "")
        self.assertEqual(svc.normalize_reference_url(None), "")
        self.assertEqual(svc.normalize_reference_url("https://cdn/x.png"), "https://cdn/x.png")


class ResolvePrimaryReferenceTests(unittest.TestCase):
    def test_prefers_reference_image(self):
        row = {"reference_image": "/upload/a.png", "reference_images": [{"url": "/upload/b.png"}]}
        self.assertEqual(svc.resolve_primary_reference_url(row), "/upload/a.png")

    def test_falls_back_to_first_variant(self):
        row = {"reference_image": "", "reference_images": [{"url": "/upload/b.png"}, "/upload/c.png"]}
        self.assertEqual(svc.resolve_primary_reference_url(row), "/upload/b.png")

    def test_parses_json_string(self):
        row = {"reference_image": None, "reference_images": '[{"image_url": "/upload/d.png"}]'}
        self.assertEqual(svc.resolve_primary_reference_url(row), "/upload/d.png")

    def test_none_when_no_image(self):
        self.assertEqual(svc.resolve_primary_reference_url({"reference_image": None}), "")


class CleanFeaturesTests(unittest.TestCase):
    def test_strips_wrappers_and_newlines(self):
        raw = '```\n特征：戴大檐帽、深蓝长袖制服\n系领带\n```'
        self.assertEqual(svc._clean_features(raw), "戴大檐帽、深蓝长袖制服 系领带")

    def test_strips_trailing_punctuation(self):
        self.assertEqual(svc._clean_features("戴黑框眼镜、不戴帽子。"), "戴黑框眼镜、不戴帽子")


def _items(*specs):
    return [
        {"type": t, "name": n, "url": u}
        for t, n, u in specs
    ]


class BuildAnchorBlockTests(unittest.TestCase):
    ANCHORS = {
        "赵志高": {"features": "戴大檐帽、深蓝长袖制服、系领带", "source_url": "/upload/zhao.png"},
        "王小胖": {"features": "戴黑框眼镜、不戴帽子、深蓝短袖衬衫", "source_url": "/upload/wang.png"},
    }

    def _build(self, items, anchors=None, world_id=311):
        with patch.object(svc.CharacterModel, "list_appearance_anchors_by_world",
                          return_value=self.ANCHORS if anchors is None else anchors):
            return svc.build_anchor_block(items, world_id)

    def test_two_characters_with_matching_urls(self):
        items = _items(
            ("3D空间构图", "", "/upload/three.png"),
            ("角色", "赵志高", "http://host/upload/zhao.png"),
            ("角色", "王小胖", "/upload/wang.png"),
        )
        block = self._build(items)
        self.assertIn("图2赵志高——戴大檐帽、深蓝长袖制服、系领带", block)
        self.assertIn("图3王小胖——戴黑框眼镜、不戴帽子、深蓝短袖衬衫", block)
        self.assertIn("不得画成同一个人", block)

    def test_single_character_not_injected(self):
        items = _items(("角色", "赵志高", "/upload/zhao.png"))
        self.assertEqual(self._build(items), "")

    def test_stale_anchor_skipped(self):
        items = _items(
            ("角色", "赵志高", "/upload/zhao.png"),
            ("角色", "王小胖", "/upload/wang_new.png"),  # 换过参考图 → 锚点过期
        )
        self.assertEqual(self._build(items), "")

    def test_only_first_image_per_character(self):
        items = _items(
            ("角色", "赵志高", "/upload/zhao.png"),
            ("角色", "赵志高", "/upload/zhao2.png"),
            ("角色", "王小胖", "/upload/wang.png"),
        )
        block = self._build(items)
        self.assertIn("图1赵志高", block)
        self.assertIn("图3王小胖", block)
        self.assertNotIn("图2赵志高", block)

    def test_no_anchors_or_no_world(self):
        items = _items(("角色", "赵志高", "/upload/zhao.png"), ("角色", "王小胖", "/upload/wang.png"))
        self.assertEqual(self._build(items, anchors={}), "")
        self.assertEqual(svc.build_anchor_block(items, None), "")
        self.assertEqual(svc.build_anchor_block([], 311), "")

    def test_non_character_items_ignored(self):
        items = _items(
            ("道具", "赵志高", "/upload/zhao.png"),
            ("角色", "王小胖", "/upload/wang.png"),
        )
        self.assertEqual(self._build(items), "")


class ScheduleRefreshTests(unittest.TestCase):
    def test_dedupes_concurrent_same_character(self):
        svc._REFRESHING.clear()
        calls = []

        async def _fake(cid, **kwargs):
            calls.append(cid)
            await asyncio.sleep(0)
            return {"success": True}

        with patch.object(svc, "refresh_character_anchor", _fake):
            async def _main():
                svc.schedule_anchor_refresh(7, reason="t1")
                svc.schedule_anchor_refresh(7, reason="t2")   # 同一角色，应被去重
                svc.schedule_anchor_refresh(8, reason="t3")
                await asyncio.sleep(0.05)

            asyncio.run(_main())
        self.assertEqual(sorted(calls), [7, 8])
        svc._REFRESHING.clear()

    def test_ignores_invalid_id(self):
        svc._REFRESHING.clear()
        svc.schedule_anchor_refresh(None)
        svc.schedule_anchor_refresh("abc")
        svc.schedule_anchor_refresh(0)
        self.assertEqual(svc._REFRESHING, set())


if __name__ == "__main__":
    unittest.main()
