"""CharacterModel.create_or_update 资产字段「没给值不覆盖」真库测试。

验证 ON DUPLICATE KEY UPDATE 实际语义（零 DB 单测只锁 SQL 文本与近重复分支）：
1. DB 预置变体图 + emotion_voices + sora_character，草稿缺值调用 → 三者保留、
   文本字段照常更新；
2. 显式 [] → reference_images 清空；
3. 显式新列表 → 替换；
4. 近重复角色（名字只差标点）复用分支同口径；
5. 不存在的角色 → 正常插入。

依赖本机 MySQL（DatabaseTestCase）。⚠️ 全程走 Model 层（连接池、自动提交）：
DatabaseTestCase 的事务连接（insert_fixture）未提交的行会被连接池的另一连接
锁等待（父行 FK 锁，1205 Lock wait timeout）——惯例同兄弟测试（父行走
WorldModel.create）。
"""
import json

from ..base.base_db_test import DatabaseTestCase
from model.character import CharacterModel
from model.world import WorldModel


class TestCreateOrUpdateAssetFields(DatabaseTestCase):
    """create_or_update 资产字段保留 / 清空 / 替换语义"""

    def setUp(self):
        super().setUp()
        # 每个用例独立世界（world.name 唯一约束），全程 Model 层连接池
        self.test_world_id = WorldModel.create(name='测试世界_资产字段', user_id=1)

    def _seed_character_with_runtime_assets(self, name):
        """预置带变体图 + emotion_voices + sora_character 的角色（Model 层直写）。"""
        character_id = CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name=name,
            user_id=1,
        )
        variants = [
            {'url': 'https://example.com/v1.jpg', 'label': '便服'},
            {'url': 'https://example.com/v2.jpg', 'label': '礼服'},
        ]
        CharacterModel.update(
            character_id,
            reference_images=variants,
            emotion_voices={'happy': 'voice_a'},
            sora_character='sora_ref_001',
        )
        return character_id, variants

    def _get_char_dict(self, character_id):
        character = CharacterModel.get_by_id(character_id)
        self.assertIsNotNone(character)
        return character.to_dict()

    def test_missing_values_keep_runtime_assets_and_update_text_fields(self):
        """草稿缺值：变体图 / emotion_voices / sora_character 全保留，文本字段照常更新。"""
        character_id, variants = self._seed_character_with_runtime_assets('李卫国')

        record_id = CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name='李卫国',
            user_id=1,
            age='45',
            appearance='新外貌描述',
        )

        self.assertEqual(record_id, character_id)
        char = self._get_char_dict(character_id)
        self.assertEqual(char['age'], '45')
        self.assertEqual(char['appearance'], '新外貌描述')
        self.assertEqual(char['reference_images'], variants)
        self.assertIsNotNone(char['emotion_voices'])
        self.assertEqual(char['sora_character'], 'sora_ref_001')

    def test_explicit_empty_list_clears_reference_images(self):
        """显式 [] 清空变体图；emotion_voices / sora_character 仍不触碰。"""
        character_id, _ = self._seed_character_with_runtime_assets('清空测试')

        CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name='清空测试',
            user_id=1,
            reference_images=[],
        )

        char = self._get_char_dict(character_id)
        self.assertEqual(char['reference_images'], [])
        self.assertIsNotNone(char['emotion_voices'])
        self.assertEqual(char['sora_character'], 'sora_ref_001')

    def test_explicit_list_replaces_reference_images(self):
        """显式新列表替换旧变体图。"""
        character_id, _ = self._seed_character_with_runtime_assets('替换测试')
        new_variants = [{'url': 'https://example.com/new.jpg', 'label': '新装'}]

        CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name='替换测试',
            user_id=1,
            reference_images=new_variants,
        )

        char = self._get_char_dict(character_id)
        self.assertEqual(char['reference_images'], new_variants)

    def test_near_duplicate_keeps_runtime_assets(self):
        """近重复角色（名字只差标点）：复用分支同口径，缺值不动库值。"""
        character_id, variants = self._seed_character_with_runtime_assets('王.小胖')

        record_id = CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name='王·小胖',
            user_id=1,
            identity='新身份',
        )

        self.assertEqual(record_id, character_id)
        char = self._get_char_dict(character_id)
        self.assertEqual(char['identity'], '新身份')
        self.assertEqual(char['reference_images'], variants)
        self.assertIsNotNone(char['emotion_voices'])
        self.assertEqual(char['sora_character'], 'sora_ref_001')

    def test_new_character_inserted_normally(self):
        """不存在的角色：正常插入（含提供的资产字段）。"""
        record_id = CharacterModel.create_or_update(
            world_id=self.test_world_id,
            name='全新角色',
            user_id=1,
            reference_images=[{'url': 'https://example.com/x.jpg', 'label': '默认'}],
        )

        self.assertGreater(record_id, 0)
        char = self._get_char_dict(record_id)
        self.assertEqual(char['name'], '全新角色')
        self.assertEqual(
            char['reference_images'],
            [{'url': 'https://example.com/x.jpg', 'label': '默认'}],
        )
