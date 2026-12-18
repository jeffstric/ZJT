"""
故事板 ↔ 工作流画布互转（api/storyboard_conversion.py）纯函数单测

只覆盖无 DB 依赖的转换核心：帧收集归组与视频产物挂接、parsed_data 重建与
资产收集、场景→shot 映射、workflow_data 组装（含视频节点）。落库与端点行为
由本地冒烟验证（见 docs/storyboard/storyboard_workflow_conversion.md）。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _seed_config(monkeypatch):
    monkeypatch.setenv("comfyui_env", "unit")
    import config.config_util as config_util

    config_util._config_cache["config_unit.yml"] = {
        "database": {
            "host": "127.0.0.1",
            "port": 3306,
            "user": "unit",
            "password": "unit",
            "database": "unit",
        }
    }


def _frame(node_id, shot_id, shot_number=None, y=0, x=0, image_url='', last_frame_url='',
           dialogue=None, db_info=None, present=None):
    shot = {
        'shot_id': shot_id,
        'shot_number': shot_number,
        'duration': 5,
        'location_name': '夜市街口',
        'description': '描述',
        'opening_frame_description': '首帧描述',
        'scene_detail': '细节',
        'dialogue': dialogue or [],
        'characters_present': present or [],
        'db_character_info': db_info or [],
    }
    return {
        'id': node_id, 'type': 'shot_frame', 'title': str(node_id), 'x': x, 'y': y,
        'data': {'shotJson': shot, 'imageUrl': image_url, 'lastFrameUrl': last_frame_url},
    }


def _video_node(node_id, url, y=0, x=0):
    return {'id': node_id, 'type': 'video', 'title': '视频', 'x': x, 'y': y,
            'data': {'url': url, 'name': '分镜视频', 'project_id': None}}


def test_collect_frames_groups_and_collects_videos():
    from api.storyboard_conversion import _collect_frames_from_workflow

    group_a = {'id': 10, 'type': 'shot_group', 'title': '第一幕', 'x': 800, 'y': 0, 'data': {'groupId': 'g1'}}
    f1 = _frame(11, 's002', shot_number=2)   # 组内按 shot_number 排序
    f2 = _frame(12, 's001', shot_number=1)
    f3 = _frame(21, 's003', shot_number=3)
    v1 = _video_node(31, 'https://cdn.example.com/v1.mp4')
    v2 = _video_node(32, 'https://cdn.example.com/v2.mp4')
    v_blob = _video_node(33, 'blob:http://localhost/xyz')   # blob 临时产物不收集
    v_empty = _video_node(34, '')
    v_rel = _video_node(35, '/upload/workflow/1/a.mp4')     # 站内相对路径有效
    other = {'id': 99, 'type': 'image', 'title': 'i', 'x': 0, 'y': 0, 'data': {}}
    workflow_data = {
        'nodes': [other, group_a, f1, f2, f3, v1, v2, v_blob, v_empty, v_rel,
                  {'id': 40, 'type': 'image', 'title': '分镜图', 'x': 1800, 'y': 0,
                   'data': {'url': 'https://cdn.example.com/gen1.png', 'preview': 'https://cdn.example.com/gen1.png', 'name': '分镜图'}},
                  {'id': 41, 'type': 'image', 'title': '分镜图', 'x': 1800, 'y': 280,
                   'data': {'url': 'https://cdn.example.com/gen2.png', 'name': '分镜图'}},
                  {'id': 42, 'type': 'image', 'title': '无URL图', 'x': 1800, 'y': 560, 'data': {}}],
        'connections': [
            {'id': 1, 'from': 10, 'to': 11},
            {'id': 2, 'from': 10, 'to': 12},
            {'id': 3, 'from': 10, 'to': 21},
            # 分镜帧 → 视频节点（视频产物挂接）
            {'id': 4, 'from': 12, 'to': 31},
            {'id': 5, 'from': 12, 'to': 32},
            {'id': 6, 'from': 12, 'to': 33},
            {'id': 7, 'from': 12, 'to': 34},
            {'id': 8, 'from': 12, 'to': 35},
            # 分镜帧 → 图片节点（原生"生成分镜图"产物形态）
            {'id': 9, 'from': 11, 'to': 40},
            {'id': 10, 'from': 11, 'to': 41},
            {'id': 11, 'from': 11, 'to': 42},
        ],
    }
    groups, script_meta, frame_videos, frame_images = _collect_frames_from_workflow(workflow_data)

    assert [g['group_name'] for g in groups] == ['第一幕']
    assert [f['id'] for f in groups[0]['frames']] == [12, 11, 21]
    # http 绝对地址与站内相对路径收集，blob:/空被过滤
    assert frame_videos == {12: ['https://cdn.example.com/v1.mp4', 'https://cdn.example.com/v2.mp4',
                                 '/upload/workflow/1/a.mp4']}
    # 连线图片节点按连线顺序收集（无 URL 的被过滤）
    assert frame_images == {11: ['https://cdn.example.com/gen1.png', 'https://cdn.example.com/gen2.png']}
    assert script_meta['script_id'] is None


def test_build_parsed_data_collects_assets():
    from api.storyboard_conversion import _build_parsed_data_from_frames

    frame = _frame(
        1, 's001', dialogue=[{'character_name': '林小雨', 'text': '你好'}],
        db_info=[{'character_id': 'c1', 'db_character_id': 2, 'db_character_name': '林小雨'}],
        last_frame_url='https://cdn.example.com/a_last.png',
        # 自带图为空：首帧应回退到连线 image 节点（原生"生成分镜图"只写图片节点）
    )
    groups = [{
        'group_id': 'g1', 'group_name': '第一幕',
        # 无剧本节点画布：分组 scriptData 携带角色/道具名册
        'script_data': {'characters': [{'id': '2', 'name': '林小雨', 'character_db_id': 2}],
                        'props': [{'id': 'p1', 'name': '袋子', 'props_db_id': 9}]},
        'frames': [frame],
    }]
    frame_videos = {1: ['https://cdn.example.com/v1.mp4']}
    frame_images = {1: ['https://cdn.example.com/gen1.png', 'https://cdn.example.com/gen2.png']}
    parsed_data, assets = _build_parsed_data_from_frames(
        groups, {'parsed_data': {}}, style='写实', frame_videos=frame_videos, frame_images=frame_images)

    # 分组 scriptData 回退为角色/道具名册
    assert {'id': '2', 'name': '林小雨', 'character_db_id': 2} in parsed_data['characters']
    assert (parsed_data['props'] or [{}])[0]['name'] == '袋子'
    shot = parsed_data['shot_groups'][0]['shots'][0]
    assert shot['dialogue'][0]['character_id'] == '2'
    # 资产按 source_shot_key 收集：连线图首张为选中首帧，全部作为候选
    assert assets == {
        's001': {
            'first_frame': 'https://cdn.example.com/gen1.png',
            'selected_first_frame': 'https://cdn.example.com/gen1.png',
            'last_frame': 'https://cdn.example.com/a_last.png',
            'videos': ['https://cdn.example.com/v1.mp4'],
            'image_candidates': ['https://cdn.example.com/gen1.png', 'https://cdn.example.com/gen2.png'],
        }
    }
    assert parsed_data['style'] == '写实'


def test_build_scenes_payload_via_shared_builder():
    """parsed_data 重建结果能被 build_storyboard_scenes_from_parsed_script 正常消费。"""
    from api.storyboard import build_storyboard_scenes_from_parsed_script
    from api.storyboard_conversion import _build_parsed_data_from_frames

    frame = _frame(
        1, 's001', dialogue=[{'character_name': '林小雨', 'text': '你好'}],
        db_info=[{'character_id': 'c1', 'db_character_id': 2, 'db_character_name': '林小雨'}],
    )
    parsed_data, _ = _build_parsed_data_from_frames(
        [{'group_id': 'g1', 'group_name': '第一幕', 'frames': [frame]}], {}, '', {})

    payloads = build_storyboard_scenes_from_parsed_script(parsed_data)
    assert len(payloads) == 1
    scene = payloads[0]
    assert scene['source_shot_key'] == 's001'
    assert scene['dialogues'] and scene['dialogues'][0]['character_id'] == 2
    assert scene['act_name'] == '第一幕'


def test_scene_to_shot_field_mapping():
    from api.storyboard_conversion import _scene_to_shot

    scene = {
        'id': 7, 'title': '分镜1', 'duration': 4.5,
        'prompt_json': {
            'perspective': '中景', 'scene_desc': '夜市街口', 'character_desc': '林小雨',
            'location': {'id': 3, 'name': '码头'},
            'props': [{'id': 'p1', 'name': '袋子', 'db_id': 9}],
        },
        'video_prompt': '镜头推进，穿过人群',
        'video_config_json': {'shot_type': '中景', 'camera_movement': '推进'},
        'source_shot_key': 's009',
        'video_type': 'digital_human',
        'dialogues': [{'character_id': 2, 'text': '到货了。'}],
    }
    shot, props, db_info = _scene_to_shot(scene, 3, {2: '林小雨'})

    assert shot['shot_id'] == 's009'           # 沿用原 key，键稳定可追溯
    assert shot['shot_number'] == 3
    assert shot['duration'] == 4.5
    # 场景显式类型随 shotJson 往返（反向 resolve_scene_video_type 经 _explicit_video_type 采信）
    assert shot['video_type'] == 'digital_human'
    assert shot['opening_frame_description'] == '中景，夜市街口，林小雨'
    assert shot['description'] == '镜头推进，穿过人群'
    assert shot['db_location_id'] == 3 and shot['location_name'] == '码头'
    # 画布分镜帧「场景」标签兜底数据（shot_frame_refs.resolveSceneRef 消费）
    assert shot['db_location_pic'] == ''
    assert shot['allLocationInfo'] == [{'id': 3, 'name': '码头', 'pic': ''}]
    assert shot['dialogue'] == [{'character_name': '林小雨', 'text': '到货了。', 'character_id': '2'}]
    assert shot['db_character_info'] == [{'character_id': '2', 'db_character_id': 2, 'db_character_name': '林小雨'}]
    assert shot['characters_present'] == ['2']
    assert props == [{'id': 'p1', 'name': '袋子', 'props_db_id': 9}]
    assert db_info and db_info[0]['db_character_name'] == '林小雨'

    # 无 source_shot_key 的手工场景 → sb_ 前缀
    shot2, _, _ = _scene_to_shot({**scene, 'source_shot_key': None}, 4, {2: '林小雨'})
    assert shot2['shot_id'] == 'sb_7'


def test_build_workflow_data_carries_assets(monkeypatch):
    """故事板选中首帧进视频首帧槽并连到分镜首帧端口；尾帧只写 lastFrameUrl。"""
    import api.storyboard_conversion as conv
    from api.storyboard_conversion import _build_workflow_data_from_storyboard

    # 布景世界来自 location 行（_load_location_worlds 查库）；单测以 monkeypatch
    # 提供码表，避免真实 DB 依赖
    monkeypatch.setattr(
        conv, '_load_location_worlds',
        lambda scenes: {5: "startScene('码头');\nmakeStage('地面', 6, 6, 0, 0);"},
    )

    storyboard = SimpleNamespace(
        id=4, title='测试板', world_id=1, workflow_ratio='16:9', style='写实',
        style_reference_image='',
        script_id=None,
    )
    scenes = [
        {
            'id': 11, 'title': '分镜1', 'duration': 5, 'act_name': '第一幕',
            'prompt_json': {'perspective': '', 'scene_desc': '码头清晨', 'character_desc': '',
                            'location': {'id': 5, 'name': '码头'},
                            'props': [{'id': 'p1', 'name': '缆绳', 'db_id': 8}]},
            'video_prompt': '货轮进港', 'video_config_json': {}, 'source_shot_key': 's101',
            'first_frame_url': 'https://cdn/f1.png',
            'last_frame_url': 'https://cdn/f1_last.png',
            'video_url': 'https://cdn/v1.mp4',
            'dialogues': [],
        },
        {
            'id': 12, 'title': '分镜2', 'duration': 4, 'act_name': '第一幕',
            'prompt_json': {'perspective': '', 'scene_desc': '甲板', 'character_desc': '',
                            'location': {}, 'props': []},
            'video_prompt': '', 'video_config_json': {}, 'source_shot_key': None,
            'first_frame_url': '', 'last_frame_url': '', 'video_url': '',
            'dialogues': [],
        },
    ]
    wf = _build_workflow_data_from_storyboard(storyboard, scenes, {2: '陈默'}, None)

    nodes = {n['id']: n for n in wf['nodes']}
    types = sorted(n['type'] for n in wf['nodes'])
    # 2 分镜帧 + 1 分镜组 + 1 图片（分镜1有首帧）+ 1 视频（只有分镜1有视频）
    assert types == ['image', 'shot_frame', 'shot_frame', 'shot_group', 'video']

    frame1 = next(n for n in wf['nodes'] if n['type'] == 'shot_frame' and n['data']['shotJson']['shot_id'] == 's101')
    # 首帧在「视频首帧」槽，不写入 imageUrl（那个槽画在尾帧控件下面，会看起来像尾帧）
    assert frame1['data']['previewImageUrl'] == 'https://cdn/f1.png'
    assert frame1['data']['imageUrl'] == ''
    assert frame1['data']['lastFrameUrl'] == 'https://cdn/f1_last.png'
    # 分镜帧自带本镜轻量 scriptData（props_present 只有脚本 id，前端要靠它解析道具名）
    assert frame1['data']['shotJson']['scriptData'] == {
        'props': [{'id': 'p1', 'name': '缆绳', 'props_db_id': 8}],
        'characters': [],
    }
    assert frame1['data']['shotJson']['allLocationInfo'] == [{'id': 5, 'name': '码头', 'pic': ''}]
    # scriptData 只进帧节点，不进分镜组 shots（避免整组数据逐镜翻倍）
    group_node = next(n for n in wf['nodes'] if n['type'] == 'shot_group')
    assert all('scriptData' not in s for s in group_node['data']['shots'])

    image_node = next(n for n in wf['nodes'] if n['type'] == 'image')
    assert image_node['data']['url'] == 'https://cdn/f1.png'
    assert image_node['data']['name'] == '分镜1图'
    assert image_node['title'] == '分镜1图'   # 与原生生成产物一致（title 与 data.name 同值）

    # 本机绝对 URL（生成链路写死的 host:port）→ 相对路径，画布可跨端口移植
    frame_local = _frame(21, 's201', image_url='http://127.0.0.1:13010/upload/cache/x.png')
    scenes_local = [dict(scenes[0], source_shot_key='s201',
                         first_frame_url='http://localhost:13004/upload/cache/y.png',
                         video_url='', last_frame_url='')]
    wf2 = _build_workflow_data_from_storyboard(storyboard, scenes_local, {}, None)
    img_local = next(n for n in wf2['nodes'] if n['type'] == 'image')
    assert img_local['data']['url'] == '/upload/cache/y.png'
    f_local = next(n for n in wf2['nodes'] if n['type'] == 'shot_frame')
    assert f_local['data']['previewImageUrl'] == '/upload/cache/y.png'
    assert f_local['data']['imageUrl'] == ''
    assert f_local['data']['lastFrameUrl'] == ''
    # 没有视频时，首帧图仍然连到分镜「视频首帧」端口，且不产生尾帧连线
    assert wf2['firstFrameConnections'] == [{'id': 1, 'from': img_local['id'], 'to': f_local['id']}]
    assert wf2['lastFrameConnections'] == []
    # 连线：分镜帧 → 图片节点（与画布原生"生成分镜图"产物形态一致）
    pair = {(c['from'], c['to']) for c in wf['connections']}
    assert (frame1['id'], image_node['id']) in pair

    video_node = next(n for n in wf['nodes'] if n['type'] == 'video')
    assert video_node['data']['url'] == 'https://cdn/v1.mp4'
    assert video_node['data']['name'] == '分镜1视频'
    assert (frame1['id'], video_node['id']) in pair
    # 首帧连线指向分镜节点的视频首帧端口，不指向视频节点
    assert wf['firstFrameConnections'] == [{'id': 1, 'from': image_node['id'], 'to': frame1['id']}]
    assert wf['lastFrameConnections'] == []
    assert wf['nextFirstFrameConnId'] == 2

    # 无图无视频场景不产生 image/video 节点
    frame2 = next(n for n in wf['nodes'] if n['type'] == 'shot_frame'
                  and n['data']['shotJson']['shot_id'] == 'sb_12')
    assert frame2['data']['previewImageUrl'] == ''
    assert frame2['data']['imageUrl'] == '' and frame2['data']['lastFrameUrl'] == ''
    assert not any(c['from'] == frame2['id'] for c in wf['connections'])
    # 带 3D 数据（布景世界，location 5）的分镜：一次性转换标记自动跟随导演台
    assert frame1['data']['shotJson']['auto_director_stage'] is True
    # 无 3D 数据的分镜不打标记
    assert 'auto_director_stage' not in frame2['data']['shotJson']

    # 计数器覆盖全部节点与连线
    assert wf['nextNodeId'] == max(nodes) + 1
    assert wf['nextConnId'] == len(wf['connections']) + 1


def test_plan_scene_asset_sync_only_adds_missing():
    """W→S 增量同步计划：已有 URL 跳过、缺失 INSERT、选中跟随画布。"""
    from api.storyboard_conversion import _plan_scene_asset_sync

    # URL 匹配是同源字符串口径：DB 资产与画布节点 URL 均来自生成链路同一写入口
    # （仅本机绝对地址剥 origin 归一，CDN 地址两边字符串一致）
    existing = [
        {'id': 11, 'asset_type': 'first_frame', 'result_url': 'http://127.0.0.1:13009/a.png'},
        {'id': 12, 'asset_type': 'video', 'result_url': 'https://cdn/v1.mp4'},
        {'id': 13, 'asset_type': 'last_frame', 'result_url': ''},   # result_url 空 → 视为缺失
    ]
    incoming = {
        'image_candidates': ['/a.png', '/b.png'],       # 已相对化（画布收集口径）
        'selected_first_frame': '/b.png',
        'videos': ['https://cdn/v1.mp4', '/v2.mp4'],
        'last_frame': '/lf.png',
    }
    plan = _plan_scene_asset_sync(existing, incoming)
    # /a.png（本机地址归一后命中）与 v1.mp4（CDN 同串）已有 → 只补缺失
    assert plan['insert_first_frames'] == ['/b.png']
    assert plan['insert_videos'] == ['/v2.mp4']
    assert plan['insert_last_frames'] == ['/lf.png']
    # 选中跟随画布：选中首帧=画布选中槽，视频=连线首位，尾帧=lastFrameUrl
    assert plan['select_first_frame'] == '/b.png'
    assert plan['select_video'] == 'https://cdn/v1.mp4'
    assert plan['select_last_frame'] == '/lf.png'

    # 画布无产物 → 不覆盖选中（空选中计划）
    plan2 = _plan_scene_asset_sync(existing, {'image_candidates': [], 'videos': [], 'last_frame': ''})
    assert plan2['select_first_frame'] == ''
    assert plan2['select_video'] == ''
    assert plan2['insert_first_frames'] == []


def test_assemble_sync_payload_structure_and_selection():
    """S→W 资产包：URL 过滤/去重/相对化，选中按 id 匹配（失配回退选中 URL 列），
    无 key / 空资产场景不进包。"""
    from api.storyboard_conversion import _assemble_sync_payload

    scenes = [
        {
            'id': 31, 'source_shot_key': 's001',
            'selected_first_frame_id': 102, 'selected_video_id': 201,
            'first_frame_url': 'https://cdn/f1a.png', 'last_frame_url': 'https://cdn/lf.png',
            'video_url': 'https://cdn/v1b.mp4',
        },
        {'id': 32, 'source_shot_key': '', 'first_frame_url': '', 'last_frame_url': '', 'video_url': ''},
        {'id': 33, 'source_shot_key': 's003', 'first_frame_url': '', 'last_frame_url': '', 'video_url': ''},
    ]
    assets = [
        {'scene_id': 31, 'id': 101, 'asset_type': 'first_frame', 'result_url': 'http://localhost:13009/f1a.png'},
        {'scene_id': 31, 'id': 102, 'asset_type': 'first_frame', 'result_url': '/f1b.png'},
        {'scene_id': 31, 'id': 102, 'asset_type': 'first_frame', 'result_url': '/f1b.png'},   # 去重
        {'scene_id': 31, 'id': 103, 'asset_type': 'first_frame', 'result_url': ''},           # 空 URL 过滤
        {'scene_id': 31, 'id': 201, 'asset_type': 'video', 'result_url': '/v1b.mp4'},
        {'scene_id': 31, 'id': 202, 'asset_type': 'video', 'result_url': 'blob:http://x/y'},  # blob 过滤
    ]
    payload = _assemble_sync_payload(scenes, assets)
    assert [s['source_shot_key'] for s in payload['scenes']] == ['s001']   # 无 key/空场景不进包

    scene = payload['scenes'][0]
    assert [i['url'] for i in scene['first_frames']] == ['/f1a.png', '/f1b.png']
    assert [i['url'] for i in scene['videos']] == ['/v1b.mp4']
    assert scene['selected_first_frame_url'] == '/f1b.png'    # id=102 命中
    assert scene['selected_video_url'] == '/v1b.mp4'
    assert scene['last_frame_url'] == 'https://cdn/lf.png'   # CDN 地址不剥 origin，原样保留

    # 选中 id 悬空（资产已删）→ 回退场景选中 URL 列（CDN 地址原样）
    scenes[0]['selected_first_frame_id'] = 999
    payload2 = _assemble_sync_payload(scenes, assets)
    assert payload2['scenes'][0]['selected_first_frame_url'] == 'https://cdn/f1a.png'


def test_assemble_sync_payload_carries_three_scene_code():
    """S→W 已关联同步包必须透传 3D 空间代码。

    已关联画布不再重建分镜帧（to-workflow 直接返回既有画布），同步包若不带
    three_scene_code，故事板拆分产出的 3D 空间永远进不了画布，分镜帧的
    「创建导演台（3D 空间）」按钮不渲染（web/js/director_stage_from_storyboard.js
    依赖 shotJson.three_scene_code）。seq_start 口径与一次性转换一致
    （_location_segment_start_ids：location 变更 / 代码带 startScene）。
    """
    from api.storyboard_conversion import _assemble_sync_payload

    scenes = [
        # 段首镜（新段，代码无 startScene）→ seq_start 由 location 变更判定
        {'id': 41, 'source_shot_key': 's001', 'prompt_json': {
            'location': {'id': 6929},
            'three_scene_code': (
                "makeActor('苏敏', 0.85, 0.3, {facing: -90});\n"
                'setCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);'
            ),
        }},
        # 同段后续镜：无资产、仅增量代码 → 也要进包
        {'id': 42, 'source_shot_key': 's002', 'prompt_json': {
            'location': {'id': 6929},
            'three_scene_code': 'setCamera(0.16, 1.5, -1.77, -0.7, 1, 0.3, 42);',
        }},
        # location 变更 → 新段起点
        {'id': 43, 'source_shot_key': 's003', 'prompt_json': {
            'location': {'id': 7001},
            'three_scene_code': "makeActor('林砚', 0, 0, {});",
        }},
        # 无代码且无资产 → 不进包
        {'id': 44, 'source_shot_key': 's004', 'prompt_json': {'location': {'id': 7001}}},
    ]

    payload = _assemble_sync_payload(scenes, [])
    assert [s['source_shot_key'] for s in payload['scenes']] == ['s001', 's002', 's003']
    assert 'makeActor' in payload['scenes'][0]['three_scene_code']
    assert payload['scenes'][0]['three_scene_seq_start'] is True
    assert payload['scenes'][1]['three_scene_seq_start'] is False
    assert payload['scenes'][2]['three_scene_seq_start'] is True
    # 同源校验材料：来源标记 + 描述文本（前端 isSameSourceFrame 用）
    assert [s['sb_scene_id'] for s in payload['scenes']] == [41, 42, 43]
    texts = payload['scenes'][1]['match_texts']
    assert 'setCamera(0.16, 1.5, -1.77, -0.7, 1, 0.3, 42);' not in texts   # 代码不是匹配文本
    assert '' in texts                                                      # 无 video_prompt/scene_desc/title


def test_assemble_sync_payload_three_scene_code_accepts_json_string():
    """prompt_json 仍是 JSON 字符串（未解析）时 3D 代码与段起点判定同样生效。"""
    import json

    from api.storyboard_conversion import _assemble_sync_payload

    scenes = [
        {'id': 51, 'source_shot_key': 's001', 'video_prompt': '镜头推进',
         'prompt_json': json.dumps({
             'location': {'id': 6929},
             'three_scene_code': 'setCamera(0, 1.5, 2, 0, 1, 0, 40);',
         }, ensure_ascii=False)},
    ]
    payload = _assemble_sync_payload(scenes, [])
    assert len(payload['scenes']) == 1
    assert payload['scenes'][0]['three_scene_code'].startswith('setCamera')
    assert payload['scenes'][0]['three_scene_seq_start'] is True
    assert payload['scenes'][0]['match_texts'][0] == '镜头推进'


def test_scene_to_shot_marks_source_scene_id():
    """一次性转换给分镜帧打来源标记 sb_scene_id（已关联同步的同源判定依据）。"""
    from api.storyboard_conversion import _scene_to_shot

    shot, _, _ = _scene_to_shot({
        'id': 77, 'title': '分镜1', 'duration': 4,
        'prompt_json': {}, 'source_shot_key': 's001', 'dialogues': [],
    }, 1, {})
    assert shot['sb_scene_id'] == 77


def test_scene_to_shot_carries_location_world():
    """布景世界（location 行）随 shotJson 透传：导演台重放的 seed。

    新拆分产物把 startScene + makeStage 上提到 location 行，分镜 prompt_json 只剩
    段内增量 + setCamera——不带布景世界，导演台只能还原人偶与机位、没有场景体块。
    """
    from api.storyboard_conversion import _scene_to_shot

    world = (
        "startScene('审讯室');\n"
        "makeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02, color: 0x24282a});\n"
        "setAnchor('default', 0, 1.6, -1.575, 0.1, 1.2, 1.7, 45);"
    )
    scene = {
        'id': 81, 'title': '分镜1', 'duration': 4,
        'prompt_json': {'three_scene_code': 'setCamera(0, 1.5, 2, 0, 1, 0, 40);'},
        'source_shot_key': 's001', 'dialogues': [],
    }
    shot, _, _ = _scene_to_shot(scene, 1, {}, world_code=world)
    assert shot['three_scene_world'] == world
    assert shot['three_scene_code'] == 'setCamera(0, 1.5, 2, 0, 1, 0, 40);'

    # 未传布景世界（读库失败/无 location）→ 不带字段，导演台退化为只有人偶+机位
    shot2, _, _ = _scene_to_shot(scene, 1, {})
    assert 'three_scene_world' not in shot2


def test_assemble_sync_payload_carries_location_world():
    """已关联同步包同样带布景世界（否则补了 3D 代码也没有场景体块）。"""
    from api.storyboard_conversion import _assemble_sync_payload

    world = "startScene('审讯室');\nmakeStage('审讯桌', 1.0, 2.2, 0, 0.3, {h: 0.75});"
    scenes = [
        {'id': 91, 'source_shot_key': 's001', 'prompt_json': {
            'location': {'id': 6929},
            'three_scene_code': 'setCamera(0, 1.5, 2, 0, 1, 0, 40);',
        }},
        # 无分镜代码、只有布景世界 → 也要进包
        {'id': 92, 'source_shot_key': 's002', 'prompt_json': {'location': {'id': 6929}}},
    ]
    payload = _assemble_sync_payload(scenes, [], {6929: world})
    assert [s['source_shot_key'] for s in payload['scenes']] == ['s001', 's002']
    assert payload['scenes'][0]['three_scene_world'] == world
    assert payload['scenes'][1]['three_scene_world'] == world

    # 不传 location_worlds（调用方未预取）→ 不带字段
    payload2 = _assemble_sync_payload(scenes, [])
    assert 'three_scene_world' not in payload2['scenes'][0]


def test_scene_to_shot_injects_glb_load_env():
    """一次性转换：GLB 绑定场景段首镜漏写 loadEnv 时按 env_glb 确定性补齐
    （2026-12-17 画布导演台「再次打开没有场景建模」防复发）。

    GLB 场景的房间环境唯一载体是序列首镜代码的 loadEnv（世界代码已停读写）；
    不补则导演台重放 environment=null、场景建模缺失。
    """
    from api.storyboard_conversion import _scene_to_shot

    glb = 'http://localhost:13018/upload/scene/glb/scene_glb_x.glb'

    def scene(code):
        return {
            'id': 101, 'title': '分镜3', 'duration': 4,
            'prompt_json': {'location': {'id': 6929}, 'three_scene_code': code},
            'source_shot_key': 's003', 'dialogues': [],
        }

    # 段首写成纯增量（LLM 漏写 startScene + loadEnv）→ 首部补 loadEnv
    shot, _, _ = _scene_to_shot(
        scene("moveActor('苏敏', 0.85, 0.3);\nsetCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);"),
        3, {}, segment_start=True, env_glb=glb)
    assert shot['three_scene_code'] == f"loadEnv('{glb}');\nmoveActor('苏敏', 0.85, 0.3);\nsetCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);"
    assert shot['three_scene_seq_start'] is True

    # 有 startScene 但漏 loadEnv → startScene 之后注入（契约顺序）
    shot2, _, _ = _scene_to_shot(
        scene("startScene('403室');\nmakeActor('甲', 0, 0);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"),
        3, {}, segment_start=True, env_glb=glb)
    lines = shot2['three_scene_code'].split('\n')
    assert lines[0] == "startScene('403室');"
    assert lines[1] == f"loadEnv('{glb}');"

    # 续镜（segment_start=False 且代码无 startScene）→ 不注入（段首继承）
    shot3, _, _ = _scene_to_shot(
        scene("setCamera(0.16, 1.5, -1.77, -0.7, 1, 0.3, 42);"),
        4, {}, segment_start=False, env_glb=glb)
    assert 'loadEnv' not in shot3['three_scene_code']

    # 未绑定 GLB（env_glb 缺省）→ 原样（行为与注入前一致）
    shot4, _, _ = _scene_to_shot(
        scene("startScene('s');\nmakeActor('甲', 0, 0);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"),
        3, {}, segment_start=True)
    assert 'loadEnv' not in shot4['three_scene_code']

    # 已有 loadEnv → 不重复注入
    shot5, _, _ = _scene_to_shot(
        scene(f"startScene('s');\nloadEnv('{glb}');\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"),
        3, {}, segment_start=True, env_glb=glb)
    assert shot5['three_scene_code'].count('loadEnv') == 1


def test_assemble_sync_payload_injects_glb_load_env():
    """增量同步包同口径注入：已关联画布「转画布」重同步时，段首镜补来的
    loadEnv 随包下发，前端 syncFrame 写入 shotJson 并触发导演台环境修复。"""
    from api.storyboard_conversion import _assemble_sync_payload

    glb = 'http://localhost:13018/upload/scene/glb/scene_glb_y.glb'
    scenes = [
        # 段首镜（location 变更判定）：纯增量代码漏 loadEnv → 补
        {'id': 41, 'source_shot_key': 's001', 'prompt_json': {
            'location': {'id': 6929},
            'three_scene_code': "makeActor('苏敏', 0.85, 0.3);\nsetCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);",
        }},
        # 同段续镜 → 不注入
        {'id': 42, 'source_shot_key': 's002', 'prompt_json': {
            'location': {'id': 6929},
            'three_scene_code': 'setCamera(0.16, 1.5, -1.77, -0.7, 1, 0.3, 42);',
        }},
        # 另一 location（未绑定 GLB）段首 → 不注入
        {'id': 43, 'source_shot_key': 's003', 'prompt_json': {
            'location': {'id': 7001},
            'three_scene_code': "makeActor('林砚', 0, 0, {});\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);",
        }},
    ]

    payload = _assemble_sync_payload(scenes, [], None, {6929: glb})
    codes = {s['source_shot_key']: s['three_scene_code'] for s in payload['scenes']}
    assert codes['s001'] == f"loadEnv('{glb}');\nmakeActor('苏敏', 0.85, 0.3);\nsetCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);"
    assert 'loadEnv' not in codes['s002']
    assert 'loadEnv' not in codes['s003']

    # 不传 location_glbs → 完全不影响既有行为（向后兼容）
    payload2 = _assemble_sync_payload(scenes, [], None, None)
    assert 'loadEnv' not in payload2['scenes'][0]['three_scene_code']


def _multi_asset_storyboard():
    storyboard = SimpleNamespace(
        id=6, title='多资产板', world_id=1, workflow_ratio='16:9', style='',
        style_reference_image='', script_id=None,
    )

    def scene(sid):
        return {
            'id': sid, 'title': f'分镜{sid}', 'duration': 5, 'act_name': '第一幕',
            'prompt_json': {'perspective': '', 'scene_desc': '', 'character_desc': '',
                            'location': {}, 'props': []},
            'video_prompt': '', 'video_config_json': {}, 'source_shot_key': None,
            'first_frame_url': '', 'last_frame_url': '', 'video_url': '',
            'dialogues': [],
            'selected_first_frame_id': 102,   # 选中第 2 张候选图
            'selected_last_frame_id': None,
            'selected_video_id': 201,         # 选中生成较早的那个视频
        }

    scenes = [scene(31), scene(32)]
    scene_assets = {
        31: {
            # create_at 升序（生成顺序）
            'first_frame': [
                {'id': 101, 'result_url': 'https://cdn/f1a.png'},
                {'id': 102, 'result_url': 'https://cdn/f1b.png'},
            ],
            'video': [
                {'id': 201, 'result_url': 'https://cdn/v1b.mp4'},
                {'id': 202, 'result_url': 'https://cdn/v1a.mp4'},
            ],
        },
    }
    return storyboard, scenes, scene_assets


def test_build_workflow_data_syncs_all_assets_with_selection():
    """S→W：全量首帧候选/视频各建节点（此前只转选中的那一个，其余丢弃）；
    选中资产排连线首位 + 写分镜「视频首帧」槽，回转时选中还原。"""
    from api.storyboard_conversion import _build_workflow_data_from_storyboard

    storyboard, scenes, scene_assets = _multi_asset_storyboard()
    wf = _build_workflow_data_from_storyboard(storyboard, scenes, {}, None, scene_assets)

    frames = [n for n in wf['nodes'] if n['type'] == 'shot_frame']
    frame1 = next(f for f in frames if f['data']['shotJson']['shot_number'] == 1)
    # 选中首帧进「视频首帧」槽
    assert frame1['data']['previewImageUrl'] == 'https://cdn/f1b.png'

    images = [n for n in wf['nodes'] if n['type'] == 'image']
    assert [i['data']['url'] for i in images] == ['https://cdn/f1b.png', 'https://cdn/f1a.png']
    assert [i['data']['name'] for i in images] == ['分镜1图1', '分镜1图2']
    # 首帧端口连线只连选中（首位）图
    assert wf['firstFrameConnections'] == [{'id': 1, 'from': images[0]['id'], 'to': frame1['id']}]

    videos = [n for n in wf['nodes'] if n['type'] == 'video']
    assert [v['data']['url'] for v in videos] == ['https://cdn/v1b.mp4', 'https://cdn/v1a.mp4']
    assert videos[0]['data']['name'] == '分镜1视频1'
    assert videos[1]['data']['name'] == '分镜1视频2'

    # 连线顺序：选中资产在前（普通连线 frame → image/video）
    conn_pairs = [(c['from'], c['to']) for c in wf['connections']]
    assert conn_pairs.index((frame1['id'], images[0]['id'])) < conn_pairs.index((frame1['id'], images[1]['id']))
    assert conn_pairs.index((frame1['id'], videos[0]['id'])) < conn_pairs.index((frame1['id'], videos[1]['id']))

    # 多产物帧动态拉开帧距：分镜2 不与分镜1 的产物列叠压
    frame2 = next(f for f in frames if f['data']['shotJson']['shot_number'] == 2)
    assert frame2['y'] >= frame1['y'] + 2 * 280
    # 无资产的分镜：无产物节点与连线
    assert not any(c['from'] == frame2['id'] for c in wf['connections'])


def test_build_parsed_data_prefers_preview_image_selection():
    """W→S：画布选中首帧（分镜「视频首帧」槽 previewImageUrl）排候选首位，
    不再固定取连线第一张——用户在画布上重新选图后转回故事板选中不丢。"""
    from api.storyboard_conversion import _build_parsed_data_from_frames

    frame = _frame(11, 's001', shot_number=1)
    frame['data']['previewImageUrl'] = 'https://cdn/img2.png'   # 画布选中连线第 2 张
    groups = [{'group_id': 'g1', 'group_name': '第一幕', 'script_data': {}, 'frames': [frame]}]
    frame_images = {11: ['https://cdn/img1.png', 'https://cdn/img2.png']}
    _, assets = _build_parsed_data_from_frames(
        groups, {'parsed_data': {}}, '', {}, frame_images)

    a = assets['s001']
    assert a['image_candidates'] == ['https://cdn/img2.png', 'https://cdn/img1.png']
    assert a['selected_first_frame'] == 'https://cdn/img2.png'


def test_roundtrip_preserves_all_assets_and_selection():
    """往返闭环：S→W 产物按画布收集口径回读，全量资产与选中（首位）还原。"""
    from api.storyboard_conversion import (
        _build_workflow_data_from_storyboard, _collect_frames_from_workflow)

    storyboard, scenes, scene_assets = _multi_asset_storyboard()
    wf = _build_workflow_data_from_storyboard(storyboard, scenes, {}, None, scene_assets)

    _, _, frame_videos, frame_images = _collect_frames_from_workflow(wf)
    frame1_id = next(
        n['id'] for n in wf['nodes']
        if n['type'] == 'shot_frame' and n['data']['shotJson']['shot_number'] == 1)
    assert frame_images[frame1_id] == ['https://cdn/f1b.png', 'https://cdn/f1a.png']
    assert frame_videos[frame1_id] == ['https://cdn/v1b.mp4', 'https://cdn/v1a.mp4']


def test_build_workflow_data_generates_timeline_pillars():
    """转出画布自带时间轴柱子（每分镜一格）；scriptId 口径：有剧本用剧本节点
    id，无剧本退回分镜组节点 id（与前端 getPillarForNode/autoMigratePillars 一致）。"""
    from api.storyboard_conversion import (
        _build_workflow_data_from_storyboard,
        _build_parsed_data_from_frames,
        _collect_frames_from_workflow,
    )

    storyboard = SimpleNamespace(
        id=5, title='柱子板', world_id=1, workflow_ratio='16:9', style='',
        style_reference_image='', script_id=None,
    )

    def scene(sid, act, duration):
        return {
            'id': sid, 'title': f'分镜{sid}', 'duration': duration, 'act_name': act,
            'prompt_json': {'perspective': '', 'scene_desc': '', 'character_desc': '',
                            'location': {}, 'props': []},
            'video_prompt': '', 'video_config_json': {}, 'source_shot_key': None,
            'first_frame_url': '', 'last_frame_url': '', 'video_url': '',
            'dialogues': [],
        }

    scenes = [scene(11, '第一幕', 5), scene(12, '第一幕', 4), scene(21, '第二幕', 0)]

    # 无剧本：pillar id = 分镜组节点 id _ 分镜号
    wf = _build_workflow_data_from_storyboard(storyboard, scenes, {}, None)
    group_nodes = [n for n in wf['nodes'] if n['type'] == 'shot_group']
    group_ids = [n['id'] for n in group_nodes]
    pillars = wf['timeline']['pillars']
    assert [p['shotNumber'] for p in pillars] == [1, 2, 3]   # 全故事板连续编号
    # 默认 9 格容量：第一幕 2 镜 + 第二幕 1 镜合并为一个画布幕
    assert len(group_nodes) == 1
    assert group_nodes[0]['data']['sourceActNames'] == ['第一幕', '第二幕']
    assert group_nodes[0]['data']['gridLayout'] == '9'
    assert pillars[0]['id'] == f'{group_ids[0]}_1'
    assert pillars[2]['id'] == f'{group_ids[0]}_3'
    assert pillars[0]['defaultDuration'] == 5
    assert pillars[1]['defaultDuration'] == 4
    assert pillars[2]['defaultDuration'] == 5                # duration=0 经 _safe_duration 回退 5
    for p in pillars:
        assert p['videoClipIds'] == [] and p['audioClipIds'] == []

    # 有剧本：pillar id = 剧本节点 id _ 分镜号
    script = SimpleNamespace(id=77, title='剧名', content='第一幕……')
    wf2 = _build_workflow_data_from_storyboard(storyboard, scenes, {}, script)
    script_id = next(n['id'] for n in wf2['nodes'] if n['type'] == 'script')
    pillars2 = wf2['timeline']['pillars']
    assert all(p['scriptId'] == script_id for p in pillars2)
    assert [p['id'] for p in pillars2] == [f'{script_id}_1', f'{script_id}_2', f'{script_id}_3']

    # 多幕合并到一个画布幕后，反向重建故事板仍按 sb_act_name 恢复原幕名
    groups, script_meta, frame_videos, frame_images = _collect_frames_from_workflow(wf)
    parsed, _ = _build_parsed_data_from_frames(
        groups, script_meta, '', frame_videos, frame_images,
    )
    assert [g['group_name'] for g in parsed['shot_groups']] == ['第一幕', '第二幕']
    assert [[s['shot_number'] for s in g['shots']] for g in parsed['shot_groups']] == [[1, 2], [3]]


def test_storyboard_to_workflow_packs_existing_scenes_by_grid_capacity():
    """每个原 act 只有一个分镜时，也按 4 格容量合并；镜头与来源 key 不丢。"""
    from api.storyboard_conversion import (
        _build_workflow_data_from_storyboard,
        _canvas_grid_capacity,
        _chunk_scenes_for_canvas,
    )

    storyboard = SimpleNamespace(
        id=9, title='宫格分组板', world_id=1, workflow_ratio='16:9', style='',
        style_reference_image='', script_id=None,
    )
    scenes = []
    for index in range(10):
        scenes.append({
            'id': 100 + index,
            'title': f'分镜{index + 1}',
            'duration': 4,
            'act_name': f'第{index + 1}幕',
            'prompt_json': {'perspective': '', 'scene_desc': '', 'character_desc': '',
                            'location': {}, 'props': []},
            'video_prompt': '',
            'video_config_json': {},
            'source_shot_key': f'existing_{index + 1}',
            'first_frame_url': '',
            'last_frame_url': '',
            'video_url': '',
            'dialogues': [],
        })

    assert _canvas_grid_capacity(None) == 9
    assert _canvas_grid_capacity(16) == 9
    duration_chunks = _chunk_scenes_for_canvas(scenes[:6], 9, 10)
    assert [len(chunk) for chunk in duration_chunks] == [2, 2, 2]
    assert all(
        sum(float(scene['duration']) for scene in chunk) <= 10
        for chunk in duration_chunks
    )

    script = SimpleNamespace(id=77, title='剧名', content='正文')
    wf = _build_workflow_data_from_storyboard(
        storyboard, scenes, {}, script, grid_size=4, max_group_duration=60,
    )
    groups = [n for n in wf['nodes'] if n['type'] == 'shot_group']

    assert [len(g['data']['shots']) for g in groups] == [4, 4, 2]
    assert all(g['data']['gridLayout'] == '4' for g in groups)
    script_node = next(n for n in wf['nodes'] if n['type'] == 'script')
    assert script_node['data']['maxGroupDuration'] == 60
    assert script_node['data']['gridLayout'] == '4'
    assert [len(g['data']['sourceActNames']) for g in groups] == [4, 4, 2]
    flattened_keys = [
        shot['shot_id']
        for group in groups
        for shot in group['data']['shots']
    ]
    assert flattened_keys == [f'existing_{index + 1}' for index in range(10)]
    frame_nodes = [n for n in wf['nodes'] if n['type'] == 'shot_frame']
    assert len(frame_nodes) == 10
    assert [n['data']['shotJson']['sb_scene_id'] for n in frame_nodes] == list(range(100, 110))


def test_scene_to_shot_carries_three_scene_code():
    """效果模式分镜的 3D 空间代码随 shotJson 透传（工作流「打开导演台」重放用）。"""
    from api.storyboard_conversion import _scene_to_shot

    build_code = (
        "startScene('大厅');\n"
        "makeActor('李卫国', 0.3, -0.3, {facing: 180});\n"
        "setCamera(-0.6, 1.5, 1.8, 0.2, 0.8, -0.2, 50);"
    )
    incr_code = "moveActor('李卫国', 1, 1);\nsetCamera(0, 1.5, 2, 1, 1, 1, 45);"

    # 首镜：markdown 围栏被剥壳，序列首镜标记 True
    scene = {
        'id': 21, 'title': '分镜1', 'duration': 4,
        'prompt_json': {'three_scene_code': '```javascript\n' + build_code + '\n```'},
        'dialogues': [],
    }
    shot, _, _ = _scene_to_shot(scene, 1, {})
    assert shot['three_scene_code'] == build_code
    assert shot['three_scene_seq_start'] is True

    # 增量镜：无 startScene → 首镜标记 False
    scene2 = {**scene, 'id': 22, 'prompt_json': {'three_scene_code': incr_code}}
    shot2, _, _ = _scene_to_shot(scene2, 2, {})
    assert shot2['three_scene_code'] == incr_code
    assert shot2['three_scene_seq_start'] is False

    # 无 3D 代码的分镜（快速模式/手工）：不带字段，按钮不显示
    scene3 = {**scene, 'id': 23, 'prompt_json': {}}
    shot3, _, _ = _scene_to_shot(scene3, 3, {})
    assert 'three_scene_code' not in shot3
    assert 'three_scene_seq_start' not in shot3


def test_reverse_conversion_preserves_three_scene_code():
    """W→S 反向：分镜帧 shotJson 的 3D 字段经 parsed_data + 共享 builder 保留（往返稳定）。"""
    from api.storyboard_conversion import _build_parsed_data_from_frames
    from api.storyboard import build_storyboard_scenes_from_parsed_script

    code = (
        "startScene('大厦大堂');\n"
        "makeActor('李卫国', 0.3, -0.3, {facing: 180});\n"
        "setCamera(-0.6, 1.5, 1.8, 0.2, 0.8, -0.2, 50);"
    )
    frame = {
        'id': 2, 'type': 'shot_frame', 'title': '分镜1', 'x': 0, 'y': 0,
        'data': {
            'shotJson': {'shot_id': 's1', 'shot_number': 1, 'three_scene_code': code,
                         'three_scene_seq_start': True, 'dialogue': [],
                         'characters_present': [], 'db_character_info': []},
            'imageUrl': '', 'previewImageUrl': '', 'lastFrameUrl': '',
        },
    }
    parsed, _ = _build_parsed_data_from_frames(
        [{'group_id': 'g1', 'group_name': '幕1', 'frames': [frame]}], {}, '', {})
    # 深拷贝透传：parsed shot 原样保留
    assert parsed['shot_groups'][0]['shots'][0]['three_scene_code'] == code

    # 共享落库 builder：写回 prompt_json.three_scene_code（反向转换的核心落点）
    payloads = build_storyboard_scenes_from_parsed_script(parsed)
    assert len(payloads) == 1
    assert payloads[0]['prompt']['three_scene_code'] == code


# --------------------- location 段起点判定（导演台 seq_start） ---------------------

def _seg_scene(scene_id, code, location_id=None):
    prompt = {'three_scene_code': code}
    if location_id is not None:
        prompt['location'] = {'id': location_id}
    return {'id': scene_id, 'prompt_json': prompt}


CODE = "makeActor('甲', 0, -1, {facing: 0});\nsetCamera(0.1, 1.6, -3.8, 0.6, 1.3, 4, 45);"


def test_segment_starts_legacy_none_location_follows_previous():
    """存量/未资产化镜（location.id 全 None）跟随前段，只有首镜是段起点。

    回归（2026-12-09 修复）：此前用 prev_location_id is None 当起点条件，而
    prev 只在非 None 时推进——None 序列里每镜都判段首，与预览读侧
    （_build_location_segment_map「跟随前段」）矛盾，导演台链式站位继承断裂。
    """
    from api.storyboard_conversion import _location_segment_start_ids

    scenes = [_seg_scene(i, CODE) for i in range(1, 5)]  # location 全 None
    starts = _location_segment_start_ids(scenes)
    assert starts == {1: True, 2: False, 3: False, 4: False}


def test_segment_starts_code_gap_breaks_chain():
    """无代码镜是链边界：边界后的首个有码镜重新判段首。"""
    from api.storyboard_conversion import _location_segment_start_ids

    scenes = [
        _seg_scene(1, CODE),                    # 段首
        {'id': 2, 'prompt_json': {}},           # 无代码镜：链边界
        _seg_scene(3, CODE),                    # 重新段首
        _seg_scene(4, CODE),                    # 跟随
    ]
    starts = _location_segment_start_ids(scenes)
    assert starts == {1: True, 2: False, 3: True, 4: False}


def test_segment_starts_location_change_and_none_transition():
    """有 location 的镜按变更切段；None→5 切段、5→None 跟随（与读侧逐条对齐）。"""
    from api.storyboard_conversion import _location_segment_start_ids

    scenes = [
        _seg_scene(1, CODE),                    # None：首镜段首
        _seg_scene(2, CODE, location_id=5),     # None→5：新段
        _seg_scene(3, CODE),                    # 5→None：跟随段 2
        _seg_scene(4, CODE, location_id=7),     # None→7：新段
        _seg_scene(5, CODE, location_id=7),     # 7→7：跟随
    ]
    starts = _location_segment_start_ids(scenes)
    assert starts == {1: True, 2: True, 3: False, 4: True, 5: False}


def test_segment_starts_explicit_start_scene_wins():
    """代码显式 startScene（旧数据口径）：任意镜出现即新段。"""
    from api.storyboard_conversion import _location_segment_start_ids

    legacy = "startScene(6, 4, {wall: '#ddd'});\n" + CODE
    scenes = [
        _seg_scene(1, CODE, location_id=5),
        _seg_scene(2, legacy, location_id=5),   # 同 location 但显式 startScene
    ]
    starts = _location_segment_start_ids(scenes)
    assert starts == {1: True, 2: True}


def _patch_own_cdn(monkeypatch, mapping=None, known_paths=None):
    """把自有 CDN 判定与映射查询打桩成无 DB 依赖。

    known_paths: {local_path: mapping_id}，按路径返回映射；否则固定返回 mapping。
    """
    from api import storyboard_conversion as sc

    monkeypatch.setattr(
        sc.CDNUtil, 'is_cdn_url',
        staticmethod(lambda url: 'cdntest.perseids.cn' in str(url)))
    monkeypatch.setattr(
        sc.MediaFileMappingModel, '_compute_local_path_hash',
        staticmethod(lambda local_path: local_path))

    def _fake_lookup(url_hash):
        if known_paths is not None:
            if url_hash not in known_paths:
                return None
            return SimpleNamespace(id=known_paths[url_hash], local_path=url_hash, cloud_path=url_hash)
        return mapping

    monkeypatch.setattr(
        sc.MediaFileMappingModel, 'get_by_local_path_hash', staticmethod(_fake_lookup))
    return sc


def _mapping(local_path='upload/cache/a.png', mapping_id=14988):
    return SimpleNamespace(id=mapping_id, local_path=local_path, cloud_path=local_path)


def test_normalize_own_cdn_asset_url_relativizes_signed_url(monkeypatch):
    """自有 CDN 签名地址落库前转为站内相对路径，并带回 media_mapping_id。"""
    sc = _patch_own_cdn(monkeypatch, _mapping())

    url = ('https://cdntest.perseids.cn/upload/cache/a.png'
           '?e=1796885353&token=IAM-xxx:yyy=')
    assert sc._normalize_own_cdn_asset_url(url) == ('/upload/cache/a.png', 14988)
    # 已是相对路径：不再查 CDN 域名，但补回映射 id
    assert sc._resolve_asset_url_and_mapping('/upload/cache/a.png') == ('/upload/cache/a.png', 14988)


def test_normalize_own_cdn_asset_url_keeps_url_without_mapping(monkeypatch):
    """查不到映射（文件没上传 CDN / 映射已删）时原样返回，不把可用地址改成 404。"""
    sc = _patch_own_cdn(monkeypatch, None)

    url = 'https://cdntest.perseids.cn/upload/cache/gone.png?e=1&token=x'
    assert sc._normalize_own_cdn_asset_url(url) == (url, None)
    # 映射存在但没有 cloud_path（未上传成功）同样保持原样
    sc2 = _patch_own_cdn(monkeypatch, SimpleNamespace(id=1, local_path='upload/cache/a.png', cloud_path=None))
    assert sc2._normalize_own_cdn_asset_url(
        'https://cdntest.perseids.cn/upload/cache/a.png?e=1&token=x')[1] is None


def test_normalize_own_cdn_asset_url_ignores_foreign_and_local_urls(monkeypatch):
    """外站地址、本机地址、站内相对路径都不归一化（各有既有处理）。"""
    sc = _patch_own_cdn(monkeypatch, _mapping())

    assert sc._normalize_own_cdn_asset_url('https://example.com/a.png') == ('https://example.com/a.png', None)
    assert sc._normalize_own_cdn_asset_url('http://127.0.0.1:13010/upload/a.png') == (
        'http://127.0.0.1:13010/upload/a.png', None)
    assert sc._normalize_own_cdn_asset_url('/upload/cache/a.png') == ('/upload/cache/a.png', None)


def test_plan_scene_asset_sync_matches_expired_signed_url(monkeypatch):
    """存量资产存着过期签名地址、画布存着另一串签名：归一化后同图不重复 INSERT。"""
    sc = _patch_own_cdn(monkeypatch, known_paths={
        'upload/cache/a.png': 11,
        'upload/cache/b.png': 12,
    })

    existing = [{
        'id': 11, 'asset_type': 'first_frame',
        'result_url': 'https://cdntest.perseids.cn/upload/cache/a.png?e=100&token=old',
    }]
    incoming = {
        'image_candidates': [
            'https://cdntest.perseids.cn/upload/cache/a.png?e=200&token=new',
            'https://cdntest.perseids.cn/upload/cache/b.png?e=200&token=new2',
            # 同一张图的不同签名串归一化后是同一地址，不重复建资产
            'https://cdntest.perseids.cn/upload/cache/b.png?e=201&token=new3',
        ],
        'selected_first_frame': 'https://cdntest.perseids.cn/upload/cache/b.png?e=200&token=new2',
        'videos': [],
        'last_frame': '',
    }
    plan = sc._plan_scene_asset_sync(existing, incoming)

    assert plan['insert_first_frames'] == ['/upload/cache/b.png']
    assert plan['select_first_frame'] == '/upload/cache/b.png'
