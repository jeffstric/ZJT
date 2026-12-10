"""资产参考图画幅锁定测试（角色/场景/道具参考图固定 16:9，2026-12-07 事故收敛）。

背景：竖屏短剧世界里，PM 在任务描述里写「构图：竖屏 9:16」，场景设计师显式传
aspect_ratio=9:16（提示词里还写了 "vertical 9:16 composition"），场景参考图出成竖图。
资产参考图是分镜首帧 / 子场景 i2i / 角色参考链的素材底图，画幅必须固定 16:9：
LLM 传参、世界图片偏好、任务快照画幅对其一律不生效；分镜首帧/空镜底图
（item_type 8/9）与不绑定 item 的通用生图仍跟随故事板画幅/界面偏好。
"""
import json
from types import SimpleNamespace

import pytest

import model as model_pkg
import script_writer_core.mcp_tool as mcp_tool
import task.mock_interceptor as mock_interceptor
import utils.computing_power as computing_power
from config.constant import (
    ASSET_REFERENCE_IMAGE_ASPECT_RATIO,
    ASSET_REFERENCE_LANDSCAPE_GUARD_MAX_PROMPT_CHARS,
    ASSET_REFERENCE_LANDSCAPE_GUARD_TEXT,
    CHARACTER_REFERENCE_LAYOUT_GUARD_MAX_PROMPT_CHARS,
    CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT,
)
from config.constant import GridConfig
from config.unified_config import TaskCategory, UnifiedConfigRegistry
from script_writer_core.constant import ItemType

PROMPT = ("An empty establishing shot of the main entrance driveway, "
          "vertical 9:16 composition, absolutely no humans anywhere.")


def _fake_model_config():
    """同时支持文生图与图片编辑的模型（事故中的 GPT Image 2 图片编辑形态）。"""
    return SimpleNamespace(
        id=26,
        key='gpt-image-2-edit',
        name='GPT Image 2 图片编辑',
        enabled=True,
        hidden=False,
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE, TaskCategory.IMAGE_EDIT],
        supported_sizes=['1k', '2k', '4k'],
        default_size='1k',
        supports_grid_image=True,
    )


class _FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {'project_ids': [14903]}


class _FakeTaskManager:
    def __init__(self):
        self.created = []

    def is_item_generating(self, item_type, item_name, user_id):
        return False

    def create_image_task(self, **kwargs):
        self.created.append(kwargs)
        return f"2_0_{kwargs.get('project_id')}"


class _FakeFileManager:
    @staticmethod
    def get_character_json(name, user_id, world_id):
        return {'name': name, 'reference_image': '/upload/character/pic/main.png'}

    @staticmethod
    def get_location_json(name, user_id, world_id):
        return {'name': name, 'reference_image': '/upload/location/pic/old.png'}

    @staticmethod
    def get_prop_json(name, user_id, world_id):
        return {'name': name}


@pytest.fixture
def submit_env(monkeypatch):
    """文生图 / 图生图提交链路全量打桩（不连库、不发请求）。

    capture['data'] 收到 httpx.post 的表单，task_manager.created 收到绑定任务参数。
    """
    capture = {'data': {}, 'grid_created': []}
    task_manager = _FakeTaskManager()

    def fake_post(url, data=None, **kwargs):
        capture['url'] = url
        capture['data'] = dict(data or {})
        return _FakeResponse()

    monkeypatch.setattr(mock_interceptor, 'is_mock_enabled', lambda: False)
    monkeypatch.setattr(mock_interceptor, 'generate_mock_project_id', lambda: 'mock-pid')
    monkeypatch.setattr(UnifiedConfigRegistry, 'get_by_id',
                        staticmethod(lambda task_id: _fake_model_config()))
    monkeypatch.setattr(mcp_tool, 'get_media_generation_snapshot', lambda *a, **k: None)
    monkeypatch.setattr(mcp_tool, '_get_image_preferences', lambda user_id, world_id: {})
    monkeypatch.setattr(mcp_tool, 'get_task_manager', lambda: task_manager)
    monkeypatch.setattr(mcp_tool, 'get_file_manager', lambda: _FakeFileManager())
    monkeypatch.setattr(mcp_tool, 'get_config', lambda: {
        'server': {'comfyui_base_url_inner': 'http://testserver'},
        'image': {},
    })
    monkeypatch.setattr(mcp_tool, '_resolve_local_upload_url',
                        lambda url: f'http://testserver{url}')
    monkeypatch.setattr(mcp_tool.httpx, 'post', fake_post)
    monkeypatch.setattr(computing_power, 'get_computing_power_for_task', lambda *a, **k: 2)
    monkeypatch.setattr(model_pkg.GridImageTasksModel, 'get_by_task_key', lambda key: None)
    monkeypatch.setattr(model_pkg.GridImageTasksModel, 'delete_by_task_key', lambda key: None)
    monkeypatch.setattr(model_pkg.GridImageTasksModel, 'create',
                        lambda **kwargs: capture['grid_created'].append(kwargs))
    return SimpleNamespace(capture=capture, task_manager=task_manager)


def _has_guard(prompt):
    return prompt.rstrip().endswith(ASSET_REFERENCE_LANDSCAPE_GUARD_TEXT)


# ──────────────── 单元：_lock_asset_reference_ratio ────────────────
class TestLockHelper:
    @pytest.mark.parametrize('item_type', [1, 2, 3, 7])
    def test_asset_single_image_forced_to_16_9_with_guard(self, item_type):
        ratio, prompt = mcp_tool._lock_asset_reference_ratio(item_type, '9:16', PROMPT)

        assert ratio == ASSET_REFERENCE_IMAGE_ASPECT_RATIO == '16:9'
        assert prompt.startswith(PROMPT)
        assert _has_guard(prompt)

    @pytest.mark.parametrize('item_type', [4, 5, 6])
    def test_asset_grid_forced_to_16_9_without_touching_json_prompt(self, item_type):
        grid_prompt = json.dumps({'grid_layout': '2x2', 'grid_aspect_ratio': '9:16'})

        ratio, prompt = mcp_tool._lock_asset_reference_ratio(
            item_type, '9:16', grid_prompt, is_grid=True
        )

        assert ratio == '16:9'
        assert prompt == grid_prompt

    def test_already_16_9_leaves_prompt_untouched(self):
        ratio, prompt = mcp_tool._lock_asset_reference_ratio(2, ' 16:9 ', PROMPT)

        assert ratio == '16:9'
        assert prompt == PROMPT

    @pytest.mark.parametrize('item_type', [None, 0, 8, 9])
    def test_non_asset_types_pass_through(self, item_type):
        ratio, prompt = mcp_tool._lock_asset_reference_ratio(item_type, '9:16', PROMPT)

        assert ratio == '9:16'
        assert prompt == PROMPT

    def test_guard_is_idempotent(self):
        _, once = mcp_tool._lock_asset_reference_ratio(2, '9:16', PROMPT)
        _, twice = mcp_tool._lock_asset_reference_ratio(2, '9:16', once)

        assert twice == once
        assert once.count(ASSET_REFERENCE_LANDSCAPE_GUARD_TEXT) == 1

    def test_guard_skipped_when_prompt_near_model_limit(self):
        long_prompt = 'x' * ASSET_REFERENCE_LANDSCAPE_GUARD_MAX_PROMPT_CHARS

        _, prompt = mcp_tool._lock_asset_reference_ratio(2, '9:16', long_prompt)

        assert prompt == long_prompt

    def test_default_ratio_of_asset_tool_is_asset_ratio(self):
        """generate_text_to_image 的签名默认值必须与锁定值一致，避免两处常量漂移。"""
        import inspect

        signature = inspect.signature(mcp_tool.generate_text_to_image)
        assert signature.parameters['aspect_ratio'].default == ASSET_REFERENCE_IMAGE_ASPECT_RATIO


# ──────────────── 单元：角色卡版式守卫 ────────────────
class TestCharacterReferenceLayout:
    @pytest.mark.parametrize('item_type', [ItemType.CHARACTER, ItemType.CHARACTER_VARIANT])
    def test_single_character_prompt_gets_layout_guard(self, item_type):
        prompt = mcp_tool._enforce_character_reference_layout(item_type, 'same elderly woman')

        assert prompt.startswith('same elderly woman')
        assert prompt.endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert mcp_tool._enforce_character_reference_layout(item_type, prompt) == prompt

    def test_layout_guard_preserves_heads_and_covers_full_body_faces_with_gray(self):
        prompt = mcp_tool._enforce_character_reference_layout(ItemType.CHARACTER, 'delivery man')

        assert 'complete head, natural hair silhouette' in prompt
        assert 'flat, uniform, opaque neutral-gray overlay' in prompt
        assert 'smooth solid-gray featureless facial area with no texture' in prompt
        assert 'never cover this close-up' in prompt
        assert 'Do not use mosaic, pixelation, blur' in prompt
        assert 'pixelated mosaic blocks' not in prompt
        assert 'strictly HEADLESS' not in prompt
        assert 'cropped at the neck with no head' not in prompt

    def test_legacy_headless_prompt_is_removed_before_adding_new_guard(self):
        legacy_prompt = (
            'Front view (cropped at the neck, no head), side view (cropped at the neck, no head). '
            'CRITICAL LAYOUT RULE: the close-up is the ONLY view showing the character\'s face; '
            'the front and side full-body views must be strictly HEADLESS.'
        )

        prompt = mcp_tool._enforce_character_reference_layout(ItemType.CHARACTER, legacy_prompt)

        assert 'cropped at the neck' not in prompt
        assert 'HEADLESS' not in prompt
        assert 'no head' not in prompt
        assert 'ONLY view showing clear facial features' in prompt
        assert prompt.count('complete head and hair preserved') == 2
        assert prompt.endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)

    def test_legacy_appended_guard_is_replaced_not_kept_with_new_guard(self):
        legacy_guard = (
            'MANDATORY CHARACTER CARD LAYOUT: front and side full-body views must be strictly '
            'HEADLESS, cropped at the neck with no head, face or hair. Do not add other people, '
            'extra views or decorative panels.'
        )

        prompt = mcp_tool._enforce_character_reference_layout(
            ItemType.CHARACTER, f'delivery man\n\n{legacy_guard}'
        )

        assert prompt.startswith('delivery man\n\n')
        assert 'HEADLESS' not in prompt
        assert prompt.count('MANDATORY CHARACTER CARD LAYOUT:') == 1
        assert prompt.endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)

    def test_legacy_mosaic_prompt_and_guard_are_replaced_with_gray_cover(self):
        legacy_guard = (
            'MANDATORY CHARACTER CARD LAYOUT: cover the facial area with coarse, clearly '
            'visible square pixelated mosaic blocks. Do not add other people, extra views '
            'or decorative panels.'
        )
        legacy_prompt = (
            'front view (complete head and hair preserved, face covered by coarse pixelated '
            f'mosaic)\n\n{legacy_guard}'
        )

        prompt = mcp_tool._enforce_character_reference_layout(ItemType.CHARACTER, legacy_prompt)

        assert 'coarse pixelated mosaic' not in prompt
        assert 'pixelated mosaic blocks' not in prompt
        assert 'face covered by a solid neutral-gray overlay' in prompt
        assert prompt.count('MANDATORY CHARACTER CARD LAYOUT:') == 1
        assert prompt.endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)

    @pytest.mark.parametrize('item_type', [ItemType.LOCATION, ItemType.PROP, None])
    def test_non_character_prompt_is_untouched(self, item_type):
        assert mcp_tool._enforce_character_reference_layout(item_type, PROMPT) == PROMPT

    def test_character_grid_guard_skips_placeholders(self):
        grid_prompt = json.dumps({
            'shots': [
                {'shot_number': '', 'prompt_text': 'character one'},
                {'shot_number': '', 'prompt_text': 'character two'},
                {'shot_number': '', 'prompt_text': 'pure black background'},
                {'shot_number': '', 'prompt_text': 'Solid black empty placeholder. Completely dark void.'},
            ]
        })

        result = json.loads(mcp_tool._enforce_character_reference_layout(
            ItemType.CHARACTER_GRID,
            grid_prompt,
            is_grid=True,
            item_names=['甲', '乙', 'placeholder', 'placeholder'],
        ))

        assert result['shots'][0]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert result['shots'][1]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert result['shots'][2]['prompt_text'] == 'pure black background'
        assert result['shots'][3]['prompt_text'] == 'Solid black empty placeholder. Completely dark void.'

    def test_non_character_grid_and_invalid_json_are_untouched(self):
        grid_prompt = json.dumps({'shots': [{'prompt_text': 'location'}]})

        assert mcp_tool._enforce_character_reference_layout(
            ItemType.LOCATION_GRID, grid_prompt, is_grid=True
        ) == grid_prompt
        assert mcp_tool._enforce_character_reference_layout(
            ItemType.CHARACTER_GRID, 'not-json', is_grid=True
        ) == 'not-json'

    def test_layout_guard_skipped_when_prompt_near_model_limit(self):
        long_prompt = 'x' * CHARACTER_REFERENCE_LAYOUT_GUARD_MAX_PROMPT_CHARS

        assert mcp_tool._enforce_character_reference_layout(
            ItemType.CHARACTER, long_prompt
        ) == long_prompt


# ──────────────── 集成：generate_text_to_image ────────────────
class TestGenerateTextToImage:
    def test_llm_explicit_portrait_ratio_is_overridden(self, submit_env):
        """事故形态：场景设计师显式传 aspect_ratio=9:16 + 提示词写竖屏构图。"""
        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, item_type=2, item_name='凌云大厦门口',
            aspect_ratio='9:16', image_size='4k', force_update_exist_image=True,
            task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '16:9'
        assert _has_guard(submit_env.capture['data']['prompt'])
        created = submit_env.task_manager.created[-1]
        assert created['aspect_ratio'] == '16:9'
        assert _has_guard(created['prompt'])

    @pytest.mark.parametrize('item_type,item_name', [(1, '保安大叔'), (3, '对讲机')])
    def test_character_and_prop_reference_images_are_locked_too(
        self, submit_env, item_type, item_name
    ):
        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, item_type=item_type, item_name=item_name,
            aspect_ratio='9:16', force_update_exist_image=True, task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '16:9'

    def test_character_main_image_submits_standard_card_layout(self, submit_env):
        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=(
                'elderly woman in a burgundy jacket; front view cropped at the neck, no head; '
                'side view cropped at the neck, no head'
            ),
            item_type=1, item_name='保安大叔', force_update_exist_image=True, task_type=26,
        )

        assert result['success'], result
        submitted_prompt = submit_env.capture['data']['prompt']
        assert 'cropped at the neck' not in submitted_prompt
        assert submitted_prompt.count('complete head and hair preserved') == 2
        assert submitted_prompt.endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert submit_env.task_manager.created[-1]['prompt'].endswith(
            CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT
        )

    def test_character_grid_submits_layout_only_to_real_characters(self, submit_env):
        grid_prompt = json.dumps({
            'grid_layout': '2x2',
            'grid_aspect_ratio': '16:9',
            'shots': [
                {'shot_number': '', 'prompt_text': 'character one'},
                {'shot_number': '', 'prompt_text': 'character two'},
                {'shot_number': '', 'prompt_text': 'pure black background'},
                {'shot_number': '', 'prompt_text': 'pure black background'},
            ],
        })

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=grid_prompt, item_type=4, item_name='甲,乙,placeholder,placeholder',
            is_grid=True, grid_size=GridConfig.SIZE_2X2, grid_layout='2x2',
            grid_item_names=['甲', '乙', 'placeholder', 'placeholder'], task_type=26,
        )

        assert result['success'], result
        shots = json.loads(submit_env.capture['data']['prompt'])['shots']
        assert shots[0]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert shots[1]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert shots[2]['prompt_text'] == 'pure black background'
        assert shots[3]['prompt_text'] == 'pure black background'

    def test_world_image_preference_portrait_is_ignored_for_assets(
        self, submit_env, monkeypatch
    ):
        monkeypatch.setattr(mcp_tool, '_get_image_preferences', lambda u, w: {'ratio': '9:16'})

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, item_type=2, item_name='凌云大厦门口',
            force_update_exist_image=True, task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '16:9'
        assert _has_guard(submit_env.capture['data']['prompt'])

    def test_task_snapshot_portrait_ratio_is_ignored_for_assets(self, submit_env, monkeypatch):
        """故事板竖屏快照（workflow_ratio=9:16）对资产图不生效。"""
        snapshot = {'task_id': 26, 'ratio': '9:16', 'media_type': 'image', 'mode': 'text_to_image'}
        monkeypatch.setattr(mcp_tool, 'get_media_generation_snapshot', lambda *a, **k: snapshot)

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, item_type=2, item_name='凌云大厦门口',
            force_update_exist_image=True,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '16:9'
        assert _has_guard(submit_env.capture['data']['prompt'])

    def test_asset_grid_portrait_argument_is_overridden(self, submit_env):
        grid_prompt = json.dumps({'grid_layout': '2x2', 'grid_aspect_ratio': '9:16'})

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=grid_prompt, item_type=5, item_name='a,b,c,d',
            aspect_ratio='9:16', is_grid=True,
            grid_size=GridConfig.SIZE_2X2, grid_layout='2x2',
            grid_item_names=['a', 'b', 'c', 'd'], task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '16:9'
        assert submit_env.capture['data']['prompt'] == grid_prompt

    def test_general_image_keeps_world_portrait_preference(self, submit_env, monkeypatch):
        """不绑定 item 的通用生图（营销等）仍跟随世界偏好，且不加守卫。"""
        monkeypatch.setattr(mcp_tool, '_get_image_preferences', lambda u, w: {'ratio': '9:16'})

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '9:16'
        assert submit_env.capture['data']['prompt'] == PROMPT

    def test_non_asset_grid_keeps_caller_ratio(self, submit_env):
        """不绑定资产的宫格（通用生图）跟随调用方画幅，且不改动提示词。"""
        grid_prompt = json.dumps({'grid_layout': '2x2', 'grid_aspect_ratio': '9:16'})

        result = mcp_tool.generate_text_to_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=grid_prompt, aspect_ratio='9:16', is_grid=True,
            grid_size=GridConfig.SIZE_2X2, grid_layout='2x2', task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['aspect_ratio'] == '9:16'
        assert submit_env.capture['data']['prompt'] == grid_prompt


# ──────────────── 集成：edit_image / 角色变体 ────────────────
class TestEditImage:
    def test_character_variant_portrait_ratio_is_overridden(self, submit_env):
        result = mcp_tool.edit_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, image_url='/upload/character/pic/main.png',
            item_type=7, item_name='保安大叔|晚礼服',
            aspect_ratio='9:16', task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['ratio'] == '16:9'
        assert _has_guard(submit_env.capture['data']['prompt'])
        assert CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT in submit_env.capture['data']['prompt']
        assert submit_env.task_manager.created[-1]['aspect_ratio'] == '16:9'

    def test_general_image_edit_keeps_portrait_ratio(self, submit_env):
        result = mcp_tool.edit_image(
            user_id='2', world_id='286', auth_token='token-x',
            prompt=PROMPT, image_url='/upload/character/pic/main.png',
            aspect_ratio='9:16', task_type=26,
        )

        assert result['success'], result
        assert submit_env.capture['data']['ratio'] == '9:16'
        assert submit_env.capture['data']['prompt'] == PROMPT

    def test_generate_character_variant_image_ends_up_16_9(self, submit_env):
        """generate_character_variant_image 把比例透传给 edit_image，由 item_type=7 锁定。"""
        result = mcp_tool.generate_character_variant_image(
            user_id='2', world_id='286', auth_token='token-x',
            character_name='保安大叔', variant_label='晚礼服',
            variant_prompt=PROMPT, aspect_ratio='9:16',
        )

        assert result['success'], result
        assert submit_env.capture['data']['ratio'] == '16:9'
        assert submit_env.task_manager.created[-1]['item_type'] == 7


# ──────────────── 集成：submit_grid_image_task ────────────────
class TestSubmitGridImageTask:
    def test_asset_grid_text_to_image_branch_locked(self, submit_env, monkeypatch):
        calls = []

        def fake_generate(**kwargs):
            calls.append(kwargs)
            return {'success': True, 'project_ids': [14903]}

        monkeypatch.setattr(mcp_tool, 'generate_text_to_image', fake_generate)

        result = mcp_tool.submit_grid_image_task(
            user_id='2', world_id='286', auth_token='token-x',
            item_names=['a', 'b', 'c', 'placeholder'], prompts=['p'] * 4,
            item_type=ItemType.LOCATION_GRID, grid_size=GridConfig.SIZE_2X2,
            aspect_ratio='9:16', task_type=26,
        )

        assert result['success'], result
        assert calls[0]['aspect_ratio'] == '16:9'
        assert json.loads(calls[0]['prompt'])['grid_aspect_ratio'] == '16:9'

    def test_storyboard_grid_keeps_caller_ratio(self, submit_env, monkeypatch):
        calls = []

        def fake_generate(**kwargs):
            calls.append(kwargs)
            return {'success': True, 'project_ids': [14903]}

        monkeypatch.setattr(mcp_tool, 'generate_text_to_image', fake_generate)

        result = mcp_tool.submit_grid_image_task(
            user_id='2', world_id='286', auth_token='token-x',
            item_names=['s1', 's2', 's3', 's4'], prompts=['p'] * 4,
            item_type=ItemType.STORYBOARD_FIRST_FRAME_GRID, grid_size=GridConfig.SIZE_2X2,
            aspect_ratio='9:16', task_type=26,
        )

        assert result['success'], result
        assert calls[0]['aspect_ratio'] == '9:16'

    def test_asset_grid_image_edit_branch_locked(self, submit_env):
        result = mcp_tool.submit_grid_image_task(
            user_id='2', world_id='286', auth_token='token-x',
            item_names=['a', 'b', 'c', 'placeholder'], prompts=['p'] * 4,
            item_type=ItemType.LOCATION_GRID, grid_size=GridConfig.SIZE_2X2,
            mode='image_edit', aspect_ratio='9:16', task_type=26,
            reference_images=[{'url': '/upload/location/pic/parent.png',
                               'role_description': '父场景全景'}],
        )

        assert result['success'], result
        assert submit_env.capture['data']['ratio'] == '16:9'
        assert json.loads(submit_env.capture['data']['prompt'])['grid_aspect_ratio'] == '16:9'
        assert submit_env.capture['grid_created'][-1]['aspect_ratio'] == '16:9'

    def test_character_grid_image_edit_branch_submits_standard_card_layout(self, submit_env):
        result = mcp_tool.submit_grid_image_task(
            user_id='2', world_id='286', auth_token='token-x',
            item_names=['甲', '乙', 'placeholder', 'placeholder'],
            prompts=['character one', 'character two', 'pure black background', 'pure black background'],
            item_type=ItemType.CHARACTER_GRID, grid_size=GridConfig.SIZE_2X2,
            mode='image_edit', task_type=26,
            reference_images=[{'url': '/upload/character/pic/main.png',
                               'role_description': '角色主参考图'}],
        )

        assert result['success'], result
        shots = json.loads(submit_env.capture['data']['prompt'])['shots']
        assert shots[0]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert shots[1]['prompt_text'].endswith(CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT)
        assert shots[2]['prompt_text'] == 'pure black background'
        assert shots[3]['prompt_text'] == 'pure black background'

    def test_storyboard_grid_image_edit_branch_keeps_storyboard_ratio(self, submit_env):
        """分镜首帧宫格走 i2i 分支：竖屏故事板的 9:16 必须原样保留。"""
        result = mcp_tool.submit_grid_image_task(
            user_id='2', world_id='286', auth_token='token-x',
            item_names=['s1', 's2', 's3', 's4'], prompts=['p'] * 4,
            item_type=ItemType.STORYBOARD_FIRST_FRAME_GRID, grid_size=GridConfig.SIZE_2X2,
            mode='image_edit', aspect_ratio='9:16', task_type=26,
            reference_images=[{'url': '/upload/storyboard/pic/ref.png',
                               'role_description': '角色参考'}],
        )

        assert result['success'], result
        assert submit_env.capture['data']['ratio'] == '9:16'
        assert json.loads(submit_env.capture['data']['prompt'])['grid_aspect_ratio'] == '9:16'
        assert submit_env.capture['grid_created'][-1]['aspect_ratio'] == '9:16'

    def test_default_ratio_is_16_9_for_assets_and_storyboard_grids(self, submit_env, monkeypatch):
        calls = []

        def fake_generate(**kwargs):
            calls.append(kwargs)
            return {'success': True, 'project_ids': [14903]}

        monkeypatch.setattr(mcp_tool, 'generate_text_to_image', fake_generate)

        for item_type in (ItemType.PROP_GRID, ItemType.STORYBOARD_SCENE_PLATE_GRID):
            mcp_tool.submit_grid_image_task(
                user_id='2', world_id='286', auth_token='token-x',
                item_names=['a', 'b', 'c', 'd'], prompts=['p'] * 4,
                item_type=item_type, grid_size=GridConfig.SIZE_2X2, task_type=26,
            )

        assert [call['aspect_ratio'] for call in calls] == ['16:9', '16:9']


# ──────────────── 提示词层：工具 schema ────────────────
class TestToolSchema:
    @staticmethod
    def _tool(name):
        return next(tool for tool in mcp_tool.MCP_TOOLS if tool['name'] == name)

    def test_text_to_image_schema_declares_fixed_asset_ratio(self):
        tool = self._tool('generate_text_to_image')
        aspect = tool['inputSchema']['properties']['aspect_ratio']

        assert '16:9' in tool['description']
        assert 'item_type=1/2/3' in aspect['description']
        assert '固定为 16:9' in aspect['description']

    def test_character_variant_schema_declares_fixed_ratio(self):
        aspect = self._tool('generate_character_variant_image')['inputSchema']['properties']['aspect_ratio']

        assert '固定 16:9' in aspect['description']
