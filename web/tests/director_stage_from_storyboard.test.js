/**
 * 故事板 3D 空间 → 导演台转换测试。
 *
 * 行为部分：jsdom 下加载 director_stage_from_storyboard.js（IIFE 挂 window），
 * 经测试钩子 __dsFromSbInternals 验证轻量记录器重放（增量链/链边界/异常
 * 收集）与 directorData 映射（人偶 rotY 度对度、机位、timeline 结构）。
 * 接线部分：源码断言（分镜帧按钮/脚本引入/i18n/后端透传字段）。
 */

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, beforeAll } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

const moduleSrc = readSource('web/js/director_stage_from_storyboard.js');

function makeFrame(id, shotNumber, code, seqStart) {
  return {
    id,
    type: 'shot_frame',
    title: `分镜${shotNumber}`,
    x: 100,
    y: 100,
    data: {
      shotJson: {
        shot_number: shotNumber,
        three_scene_code: code,
        ...(seqStart ? { three_scene_seq_start: true } : {}),
      },
    },
  };
}

describe('故事板3D空间→导演台：重放与映射（行为）', () => {
  beforeAll(() => {
    // 模块 IIFE 只挂 window.*，重复执行幂等
    window.eval(moduleSrc);
  });

  it('记录器重放增量链：moveActor 累积、setCamera 记录机位', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "startScene('大厅');\nmakeActor('李卫国', 0.3, -0.3, {facing: 180});\nmakeActor('赵志高', -0.5, 0.5, {facing: 0});\nsetCamera(-0.6, 1.5, 1.8, 0.2, 0.8, -0.2, 50);",
      '分镜1');
    runRecorderCode(ctx, helpers,
      "moveActor('赵志高', -1.0, 1.0, {facing: 30});\nsetCamera(-1.5, 1.6, 2.2, -0.5, 1.0, 0.3, 45);",
      '分镜2');
    expect(ctx.actors['李卫国']).toEqual({ name: '李卫国', x: 0.3, z: -0.3, facing: 180 });
    expect(ctx.actors['赵志高']).toEqual({ name: '赵志高', x: -1, z: 1, facing: 30 });
    expect(ctx.camera).toEqual({ eye: [-1.5, 1.6, 2.2], target: [-0.5, 1, 0.3], fov: 45 });
    expect(ctx.errors).toEqual([]);
  });

  it('两件同名道具按 id 分开登记，moveProp 按 id 移动', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "startScene('走廊');\nmakeProp('糖果', 1, 2, {id: 'prop_002', y: 0.4});\nmakeProp('糖果', 1.5, 2, {id: 'prop_003', y: 0.5});",
      '分镜1');
    runRecorderCode(ctx, helpers, "moveProp('prop_003', 3, 4, {y: 0.6});", '分镜2');
    expect(Object.keys(ctx.props).sort()).toEqual(['prop_002', 'prop_003']);
    expect(ctx.props.prop_002).toMatchObject({ name: '糖果', x: 1, z: 2, y: 0.4 });
    expect(ctx.props.prop_003).toMatchObject({ name: '糖果', x: 3, z: 4, y: 0.6 });
    expect(ctx.errors).toEqual([]);
  });

  it('startScene 清空旧序列实体；语法异常收集不中断', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers, "makeActor('A', 1, 1);", 'S1');
    runRecorderCode(ctx, helpers, "startScene('新场景');\nmakeActor('B', 2, 2);", 'S2');
    expect(ctx.actors['A']).toBeUndefined();
    expect(ctx.actors['B']).toEqual({ name: 'B', x: 2, z: 2, facing: 0 });
    // moveActor 引用未 make 的角色：隐式创建（与 spatial_3d_preview.js 同语义），
    // 不再抛错中断整段代码——否则异常点之后的 setCamera 不执行、机位停摆上一镜
    runRecorderCode(ctx, helpers, "moveActor('不存在', 3, 3, {facing: 90});\nsetCamera(0, 1.5, 2, 0, 1, 0, 45);", 'S3');
    expect(ctx.actors['不存在']).toMatchObject({ x: 3, z: 3, facing: 90 });
    expect(ctx.camera).toMatchObject({ fov: 45 });
    expect(ctx.errors).toHaveLength(0);
    expect(ctx.replayWarnings).toHaveLength(1);
    // 真正的语法错误仍收集、不中断后续调用
    runRecorderCode(ctx, helpers, "makeActor('C'", 'S4');
    expect(ctx.errors).toHaveLength(1);
    expect(ctx.errors[0].shot).toBe('S4');
  });

  it('真机复现（world3 第2集分镜4）：布景世界无人偶、分镜直接 moveActor + setCamera', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    // 布景世界（无 makeActor）
    runRecorderCode(ctx, helpers, "startScene('废弃公寓502室');\nmakeStage('客厅地面', 4.0, 3.2, 0, 0);", '布景世界');
    // 分镜1-3 只有 setCamera
    runRecorderCode(ctx, helpers, 'setCamera(0.6, 1.45, -1.3, 0.0, 1.0, 1.4, 45);', '分镜1');
    runRecorderCode(ctx, helpers, 'setCamera(1.05, 1.45, -0.6, 1.98, 1.3, 0.3, 40);', '分镜2');
    runRecorderCode(ctx, helpers, 'setCamera(0.05, 1.05, -1.15, 0.3, 0.12, 0.9, 45);', '分镜3');
    // 分镜4：moveActor 引用未创建的程野 + 本镜机位
    runRecorderCode(ctx, helpers,
      "moveActor('程野', -1.4, 1.1, {facing: 0, pose: 0.8});\nsetCamera(0, 1.5, 1.1, -1.4, 1.2, 1.05, 45);", '分镜4');
    // 修复后：程野按移动位置补建、本镜机位生效（不再停摆分镜3 的机位）
    expect(ctx.actors['程野']).toMatchObject({ x: -1.4, z: 1.1, facing: 0 });
    expect(ctx.camera).toEqual({
      eye: [0, 1.5, 1.1], target: [-1.4, 1.2, 1.05], fov: 45,
    });
    expect(ctx.errors).toHaveLength(0);
    expect(ctx.replayWarnings).toHaveLength(1);
  });

  it('makeStage 记录完整体块几何（宽/深/高/底面离地/颜色），供导演台只读渲染', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "makeStage('审讯桌', 1.0, 2.2, 0, 0.3, {h: 0.75, color: 0x2b3531});\n"
      + "makeStage('顶灯', 0.9, 0.6, 0.35, 0.1, {h: 0.06, y: 2.74, color: 0xe8f0ee});\n"
      + "makeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02, color: 0x24282a});",
      '布景世界');
    expect(ctx.stages['审讯桌']).toEqual({
      name: '审讯桌', w: 1, d: 2.2, h: 0.75, x: 0, z: 0.3, y: 0, color: 0x2b3531,
    });
    expect(ctx.stages['顶灯']).toMatchObject({ h: 0.06, y: 2.74, color: 0xe8f0ee });
    // 尺寸下限与故事板预览一致（Math.max(…, 0.05)），超薄地面不会被压成 0
    expect(ctx.stages['地面'].h).toBe(0.05);
    expect(ctx.errors).toEqual([]);
  });

  it('布景世界带 setAnchor 不中断重放（导演台无锚点概念，helper 只吞掉）', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02});\n"
      + "setAnchor('default', 0, 1.6, -1.575, 0.1, 1.2, 1.7, 45);",
      '布景世界');
    expect(Object.keys(ctx.stages)).toEqual(['地面']);
    expect(ctx.errors).toEqual([]);
  });

  it('链重放先跑布景世界：分镜只有增量代码时也能还原场景体块', () => {
    const { replayShotSpatialChain, buildDirectorData } = window.__dsFromSbInternals;
    const world = "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02, color: 0x24282a});\n"
      + "makeStage('审讯桌', 1.0, 2.2, 0, 0.3, {h: 0.75, color: 0x2b3531});";
    const f1 = makeFrame(1, 1, "makeActor('苏敏', 0.85, 0.3, {facing: -90});\nsetCamera(-0.07, 1.45, -1.01, 0.83, 0.83, 0.35, 40);", true);
    const f2 = makeFrame(2, 2, "setCamera(0.16, 1.5, -1.77, -0.7, 1, 0.3, 42);", false);
    [f1, f2].forEach((f) => { f.data.shotJson.three_scene_world = world; });
    globalThis.state = { nodes: [f1, f2] };

    const rec = replayShotSpatialChain(f2);
    expect(rec.worldReplayed).toBe(true);
    const dd = buildDirectorData(rec);
    expect(dd.blocks).toHaveLength(2);
    expect(dd.blocks[0]).toMatchObject({ id: 'b_sb_1', name: '地面', w: 3.5, d: 4, x: 0, z: 0, color: 0x24282a });
    expect(dd.blocks[1]).toMatchObject({ name: '审讯桌', h: 0.75, x: 0, z: 0.3 });
    // 体块只读展示：不进时间轴轨道（只有机位与人偶有关键帧）
    expect(dd.timeline.tracks.every((t) => t.kind === 'camera' || t.kind === 'puppet')).toBe(true);
    // 人偶与机位不受影响
    expect(dd.puppets.map((p) => p.name)).toEqual(['苏敏']);
    expect(dd.camera.fov).toBe(42);
  });

  it('无布景世界时 blocks 为空数组（导演台退化为只有人偶与机位）', () => {
    const { createRecorderContext, runRecorderCode, buildDirectorData } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers, "makeActor('苏敏', 0, 0);\nsetCamera(0, 1.5, 2, 0, 1, 0, 40);", 'S1');
    expect(buildDirectorData({ ctx }).blocks).toEqual([]);
  });

  it('分镜帧链重放：从最近序列首镜切链，硬切后旧实体不残留', () => {
    const { replayShotSpatialChain } = window.__dsFromSbInternals;
    // state.js 是顶层 const（全局词法、不挂 window），模块经裸引用读取：
    // 测试经 globalThis 注入（属性对全局词法读取可见；ESM 严格模式禁隐式全局）
    globalThis.state = {
      nodes: [
        makeFrame(1, 1, "startScene('天台');\nmakeActor('苏雨晴', 0, 4, {facing: 0});\nsetCamera(-1.5, 1.3, 1, 0, 1.4, 0.8, 50);", true),
        makeFrame(2, 2, "moveActor('苏雨晴', 1, 3);\nsetCamera(0, 1.5, 2, 1, 1, 3, 45);", false),
        makeFrame(3, 3, "startScene('办公区');\nmakeActor('李卫国', 0, 0);\nsetCamera(0.8, 1.8, -1.5, 0, 0.8, 0, 55);", true),
        makeFrame(4, 4, "moveActor('李卫国', 0.5, 0.5);\nsetCamera(1, 1.5, -2.5, 0.5, 1.4, 0.5, 48);", false),
      ],
    };
    // 分镜4 属于第二序列（首镜=分镜3），不应重放天台序列
    const rec = replayShotSpatialChain(globalThis.state.nodes[3]);
    expect(rec.replayed).toBe(2);
    expect(rec.ctx.actors['苏雨晴']).toBeUndefined();
    expect(rec.ctx.actors['李卫国']).toEqual({ name: '李卫国', x: 0.5, z: 0.5, facing: 0 });
    expect(rec.ctx.camera.fov).toBe(48);
  });

  it('全局 state 缺失时链重放安全返回 null（不抛错）', () => {
    const { replayShotSpatialChain } = window.__dsFromSbInternals;
    const saved = globalThis.state;
    try {
      delete globalThis.state;
      expect(replayShotSpatialChain({ id: 1, type: 'shot_frame', data: { shotJson: { shot_number: 1, three_scene_code: 'setCamera(0,1,5,0,1,0,50);' } } })).toBeNull();
    } finally {
      globalThis.state = saved;
    }
  });

  it('映射 directorData：人偶 rotY 度对度、机位、timeline 结构、version 2', () => {
    const { createRecorderContext, runRecorderCode, buildDirectorData } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "makeActor('李卫国', 0.3, -0.3, {facing: 180});\nsetCamera(-0.6, 1.5, 1.8, 0.2, 0.8, -0.2, 50);",
      'S1');
    const dd = buildDirectorData({ ctx });
    expect(dd.version).toBe(2);
    expect(dd.puppets).toHaveLength(1);
    expect(dd.puppets[0]).toMatchObject({ name: '李卫国', x: 0.3, z: -0.3, rotY: 180, bodyType: 'man' });
    // 朝向约定两侧一致（度、0°=+Z）：facing 直接落 rotY
    expect(dd.cameras).toEqual([{
      id: 'cam1', name: '镜头 1',
      pos: [-0.6, 1.5, 1.8], target: [0.2, 0.8, -0.2], fov: 50,
    }]);
    expect(dd.activeCameraId).toBe('cam1');
    expect(dd.camera.pos).toEqual([-0.6, 1.5, 1.8]);
    expect(dd.environment).toBeNull();
    const camTrack = dd.timeline.tracks.find((t) => t.kind === 'camera');
    expect(camTrack.keys[0]).toMatchObject({ t: 0, fov: 50, camId: 'cam1', cut: false });
    const puppetTrack = dd.timeline.tracks.find((t) => t.kind === 'puppet');
    expect(puppetTrack.keys[0]).toMatchObject({ t: 0, x: 0.3, z: -0.3, rotY: 180 });
  });

  it('无机位时代码给导演台默认机位（编辑器初始 virtualCamCfg）', () => {
    const { createRecorderContext, buildDirectorData } = window.__dsFromSbInternals;
    const { ctx } = createRecorderContext();
    const dd = buildDirectorData({ ctx });
    expect(dd.cameras[0].pos).toEqual([0, 1.5, 4.2]);
    expect(dd.cameras[0].fov).toBe(35);
  });
});

describe('故事板3D空间→导演台：接线（源码断言）', () => {
  it('转换模块暴露入口与按钮判定', () => {
    expect(moduleSrc).toContain('window.openDirectorStageFromShotFrame');
    expect(moduleSrc).toContain('window.shotFrameHasSpatialCode');
  });

  it('分镜帧节点：携带 3D 代码时渲染导演台按钮，双状态文案（未关联=创建 / 已关联=打开）', () => {
    const frameSrc = readSource('web/js/shot_frame_node.js');
    expect(frameSrc).toContain('shot-frame-open-director-btn');
    expect(frameSrc).toContain('shotFrameHasSpatialCode(node)');
    expect(frameSrc).toContain('shotFrameDirectorLinked(node)');
    expect(frameSrc).toContain("'shot_frame_create_director_btn'");
    expect(frameSrc).toContain("'shot_frame_open_director_btn'");
    expect(frameSrc).toContain('openDirectorStageFromShotFrame(id)');
  });

  it('按钮可刷新：模板出占位容器，refreshDirectorStageButton 按需注入并暴露给节点', () => {
    const frameSrc = readSource('web/js/shot_frame_node.js');
    expect(frameSrc).toContain('shot-frame-director-slot');
    expect(frameSrc).toContain('function refreshDirectorStageButton()');
    expect(frameSrc).toContain('node.refreshDirectorStageButton = refreshDirectorStageButton');
    // 增量同步（故事板→已关联画布）补上 3D 代码后必须能补渲染按钮
    const syncSrc = readSource('web/js/storyboard_asset_sync.js');
    expect(syncSrc).toContain('frame.refreshDirectorStageButton()');
  });

  it('转换后按钮文案即时翻转 + 关联判定暴露', () => {
    expect(moduleSrc).toContain('window.shotFrameDirectorLinked');
    expect(moduleSrc).toContain("frameEl.textContent = tr('shot_frame_open_director_btn'");
  });

  it('video_workflow.html 引入转换模块（导演台节点之后）', () => {
    const html = readSource('web/video_workflow.html');
    const nodeIdx = html.indexOf('director_stage_node.js');
    const convIdx = html.indexOf('director_stage_from_storyboard.js');
    expect(nodeIdx).toBeGreaterThan(-1);
    expect(convIdx).toBeGreaterThan(nodeIdx);
  });

  it('i18n 双语文案齐全', () => {
    const zh = readSource('web/i18n/locales/zh-CN/video_workflow.json');
    const en = readSource('web/i18n/locales/en/video_workflow.json');
    for (const src of [zh, en]) {
      expect(src).toContain('"shot_frame_open_director_btn"');
      expect(src).toContain('"director_stage_from_sb_no_data"');
      expect(src).toContain('"director_stage_from_sb_skipped"');
      expect(src).toContain('"director_stage_from_sb_world_only"');
    }
  });

  it('后端转换透传字段（shotJson.three_scene_code + seq_start）', () => {
    const pySrc = readSource('api/storyboard_conversion.py');
    expect(pySrc).toContain("shot['three_scene_code']");
    expect(pySrc).toContain("shot['three_scene_seq_start']");
    expect(pySrc).toContain('is_sequence_start_code(three_code)');
  });

  it('后端已关联同步包同样透传 3D 空间（否则故事板 3D 永远进不了已关联画布）', () => {
    const pySrc = readSource('api/storyboard_conversion.py');
    expect(pySrc).toContain("entry['three_scene_code'] = three_code");
    expect(pySrc).toContain("entry['three_scene_seq_start']");
    // 同源校验材料：来源标记（_scene_to_shot 写入 shotJson，同步包回传）+ 描述文本
    expect(pySrc).toContain("'sb_scene_id': scene.get('id')");
    expect(pySrc).toContain("'match_texts'");
  });

  it('前端 3D 同步只写同源分镜帧（防两套拆分张冠李戴）', () => {
    const syncSrc = readSource('web/js/storyboard_asset_sync.js');
    expect(syncSrc).toContain('function isSameSourceFrame');
    expect(syncSrc).toContain('isSameSourceFrame(frame, scenePayload)');
  });
});

describe('故事板3D空间→导演台：空镜检查（与 spatial_camera_edit.cameraSeesActors 逻辑互为镜像）', () => {
  it('分镜5 实测数据：机位朝空地 → visible=0；正常朝向 → 可见', () => {
    const { cameraSeesActors } = window.__dsFromSbInternals;
    // 分镜5 实测：角色均在 (-1.8~-1, 1~1.2)，机位看向 (3.9, 1.45, -1.1)
    const empty = cameraSeesActors(
      { eye: [2, 1.65, 2.6], target: [3.9, 1.45, -1.1], fov: 50 },
      [{ x: -1.8, z: 1.2 }, { x: -1.0, z: 1.0 }],
    );
    expect(empty).toEqual({ visible: 0, total: 2 });

    // 分镜1：机位 (-0.6,1.5,1.8) 看向 (0.2,0.8,-0.2)，两角色在其正前方
    const ok = cameraSeesActors(
      { eye: [-0.6, 1.5, 1.8], target: [0.2, 0.8, -0.2], fov: 50 },
      [{ x: 0.3, z: -0.3 }, { x: -0.5, z: 0.5 }],
    );
    expect(ok.visible).toBe(2);
  });
});

describe('导演台编辑器：对话改机位（接线层源码断言）', () => {
  const editorSrc = readSource('web/js/director_stage_editor.js');
  const serverSrc = readSource('server.py');
  const cssSrc = readSource('web/css/director_stage.css');

  it('编辑器具备对话条 UI（输入条/模型选择/发送/提示）', () => {
    expect(editorSrc).toContain("id=\"dsChatBar\"");
    expect(editorSrc).toContain("id=\"dsChatInput\"");
    expect(editorSrc).toContain("id=\"dsChatModel\"");
    expect(editorSrc).toContain("id=\"dsChatSend\"");
    expect(editorSrc).toContain("id=\"dsChatNote\"");
  });

  it('编辑器接线：sendCameraChat / loadChatModels / Esc 输入框守卫', () => {
    expect(editorSrc).toContain('sendCameraChat = function');
    expect(editorSrc).toContain('loadChatModels = function');
    expect(editorSrc).toContain("fetch('/api/video-workflow/camera-chat'");
    expect(editorSrc).toContain('current_camera');
    // 输入框聚焦时 Esc 不应关闭整个导演台
    expect(editorSrc).toContain('inField && document.activeElement && document.activeElement.blur');
  });

  it('后端路由：/api/video-workflow/camera-chat 复用机位对话服务', () => {
    expect(serverSrc).toContain("'/api/video-workflow/camera-chat'");
    expect(serverSrc).toContain('VideoWorkflowCameraChatRequest');
    expect(serverSrc).toContain('parse_camera_instruction');
    // 与故事板场景路由同款模型归一化
    expect(serverSrc).toContain('normalize_model_selection_refs');
  });

  it('CSS：对话条与提示样式', () => {
    expect(cssSrc).toContain('.ds-chatbar');
    expect(cssSrc).toContain('.ds-chat-note.is-error');
  });
});

describe('只有布景世界的分镜（场景级 3D）→ 导演台（2026-12-10 修复）', () => {
  it('shotFrameHasSpatialCode：布景世界也算 3D 数据（按钮不再消失）', () => {
    expect(window.shotFrameHasSpatialCode(
      { data: { shotJson: { three_scene_world: "startScene('x');" } } })).toBe(true);
    expect(window.shotFrameHasSpatialCode(
      { data: { shotJson: { three_scene_code: 'setCamera(0,1,5,0,1,0,50);' } } })).toBe(true);
    expect(window.shotFrameHasSpatialCode({ data: { shotJson: {} } })).toBe(false);
    expect(window.shotFrameHasSpatialCode(null)).toBe(false);
  });

  it('replayShotSpatialChain：world-only 帧也能重放（体块有、人偶空）', () => {
    const f1 = makeFrame(1, 1, '', false);
    f1.data.shotJson.three_scene_world = "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0);";
    globalThis.state = { nodes: [f1] };
    const rec = window.__dsFromSbInternals.replayShotSpatialChain(f1);
    expect(rec).not.toBeNull();
    expect(rec.worldReplayed).toBe(true);
    expect(Object.keys(rec.ctx.stages)).toEqual(['地面']);
    expect(rec.ctx.actors).toEqual({});
    expect(rec.ctx.errors).toEqual([]);
  });

  it('链中 world-only 帧不阻断带 code 帧的增量重放', () => {
    const f1 = makeFrame(1, 1, '', true);
    f1.data.shotJson.three_scene_world = "startScene('大厅');";
    const f2 = makeFrame(2, 2, "makeActor('苏敏', 1, 1);\nsetCamera(0, 1.5, 2, 0, 1, 0, 45);", false);
    f2.data.shotJson.three_scene_world = "startScene('大厅');";
    globalThis.state = { nodes: [f1, f2] };
    const rec = window.__dsFromSbInternals.replayShotSpatialChain(f2);
    expect(rec.ctx.actors['苏敏']).toMatchObject({ x: 1, z: 1 });
    expect(rec.ctx.camera.fov).toBe(45);
    expect(rec.ctx.errors).toEqual([]);
  });

  it('createDirectorStageFromShotFrame：创建+关联+幂等，open 控制编辑器', () => {
    const created = [];
    window.createDirectorStageNode = (opts) => {
      const id = 900 + created.length + 1;
      created.push(opts);
      globalThis.state.nodes.push({ id, type: 'director_stage', x: opts.x, y: opts.y, data: {} });
      return id;
    };
    let openedWith = null;
    window.DirectorStageEditor = { open: (id) => { openedWith = id; } };
    window.showToast = () => {};
    const f = makeFrame(1, 1, '', true);
    f.x = 100; f.y = 50;
    f.data.shotJson.three_scene_world = "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0);";
    globalThis.state = { nodes: [f], connections: [], nextConnId: 1 };

    const id1 = window.createDirectorStageFromShotFrame(f.id, { open: false });
    expect(id1).toBe(901);
    expect(openedWith).toBeNull();            // 自动跟随：不打开编辑器
    expect(f.data.directorStageNodeId).toBe(901);
    expect(globalThis.state.connections).toEqual([{ id: 1, from: f.id, to: 901 }]);
    // 幂等：已关联不重复创建
    expect(window.createDirectorStageFromShotFrame(f.id, { open: false })).toBe(901);
    expect(created).toHaveLength(1);
    // open=true 打开编辑器
    window.createDirectorStageFromShotFrame(f.id, { open: true });
    expect(openedWith).toBe(901);
  });

  it('分镜图生成成功后自动跟随创建导演台（生成器接线）', () => {
    const genSrc = readSource('web/js/shot_frame_generator.js');
    expect(genSrc).toContain('createDirectorStageFromShotFrame(node.id, { open: false })');
    expect(genSrc).toContain('shotFrameHasSpatialCode(node)');
    expect(genSrc).toContain('shotFrameDirectorLinked(node)');
  });

  it('autoCreateDirectorStagesForConvertedCanvas：标记一次性消费、幂等跳过已关联', () => {
    const created = [];
    window.createDirectorStageNode = (opts) => {
      const id = 900 + created.length + 1;
      created.push(opts);
      globalThis.state.nodes.push({ id, type: 'director_stage', x: opts.x, y: opts.y, data: {} });
      return id;
    };
    window.showToast = () => {};
    const f1 = makeFrame(1, 1, '', true);
    f1.data.shotJson.three_scene_world = "startScene('甲板');";
    f1.data.shotJson.auto_director_stage = true;
    f1.data.directorStageNodeId = 777;   // 已关联（幂等不重建）
    globalThis.state.nodes.push({ id: 777, type: 'director_stage', data: {} });
    const f2 = makeFrame(2, 2, '', false);   // 无标记无 3D
    const f3 = makeFrame(3, 3, '', true);
    f3.data.shotJson.three_scene_world = "startScene('审讯室');";
    f3.data.shotJson.auto_director_stage = true;
    globalThis.state = { nodes: [f1, f2, f3], connections: [], nextConnId: 1 };
    // 重新注册 777（state 被整体替换）
    globalThis.state.nodes.push({ id: 777, type: 'director_stage', data: {} });

    expect(window.autoCreateDirectorStagesForConvertedCanvas()).toBe(1);
    expect(created).toHaveLength(1);
    expect(f3.data.directorStageNodeId).toBe(901);
    // 标记一次性消费：创建与否都被清除
    expect(f1.data.shotJson.auto_director_stage).toBe(false);
    expect(f3.data.shotJson.auto_director_stage).toBe(false);
    expect(globalThis.state.connections).toEqual([{ id: 1, from: f3.id, to: 901 }]);
    // 再次调用：标记已清，不再创建（用户删除导演台后不会被重新补建）
    expect(window.autoCreateDirectorStagesForConvertedCanvas()).toBe(0);
    expect(created).toHaveLength(1);
  });

  it('loadWorkflow 恢复完成后调用自动跟随（workflow.js 接线）', () => {
    const wfSrc = readSource('web/js/workflow.js');
    expect(wfSrc).toContain('autoCreateDirectorStagesForConvertedCanvas()');
    expect(wfSrc).toContain('自动跟随创建导演台节点');
  });

  it('moveActor/moveProp 隐式创建语义与故事板预览同步（两侧都必须隐式创建）', () => {
    const previewSrc = readSource('web/js/storyboard/spatial_3d_preview.js');
    const convSrc = readSource('web/js/director_stage_from_storyboard.js');
    // 预览侧：隐式创建（2026-12-09 修复机位停摆时引入）
    expect(previewSrc).toContain('已隐式创建');
    // 导演台侧：同语义（2026-12-10 修复与预览不一致）
    expect(convSrc).toContain('已隐式创建');
    // 两侧都不允许 moveActor 对缺失实体抛错中断
    expect(convSrc).not.toContain("throw new Error('moveActor");
    expect(previewSrc).not.toContain("throw new Error('moveActor");
  });

  it('i18n：隐式创建提示双语文案齐全', () => {
    const zh = readSource('web/i18n/locales/zh-CN/video_workflow.json');
    const en = readSource('web/i18n/locales/en/video_workflow.json');
    for (const src of [zh, en]) {
      expect(src).toContain('"director_stage_from_sb_implicit_create"');
    }
  });
});

describe('画布拆分幕 / 分镜同步 → 导演台自动跟随（2026-12-19）', () => {
  it('autoCreateDirectorStagesForShotFrames：只为带 3D 数据的新建帧静默创建，已关联/无数据/非分镜帧跳过', () => {
    const created = [];
    const historyFlagsDuringCreate = [];
    let toastCalls = 0;
    let editorOpened = 0;
    window.createDirectorStageNode = (opts) => {
      const id = 900 + created.length + 1;
      created.push(opts);
      historyFlagsDuringCreate.push(globalThis.state.isRestoringHistory);
      globalThis.state.nodes.push({ id, type: 'director_stage', x: opts.x, y: opts.y, data: {} });
      return id;
    };
    window.DirectorStageEditor = { open: () => { editorOpened++; } };
    window.showToast = () => { toastCalls++; };

    // 画布拆分产物：完整链代码（段首镜带 startScene），无 seq_start / 布景世界
    const f1 = makeFrame(1, 1, "startScene('走廊');\nmakeActor('何秀莲', 0, 0);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);");
    f1.x = 2400; f1.y = 300;
    const f2 = makeFrame(2, 2, "moveActor('何秀莲', 1, 1);\nsetCamera(1, 1.5, 3, 1, 1, 0, 45);");
    const f3 = makeFrame(3, 3, '');                 // 无 3D 数据（速度/均衡模式或未开 3D 导演台）
    const f4 = makeFrame(4, 4, "setCamera(0, 1.5, 3, 0, 1, 0, 45);");
    f4.data.directorStageNodeId = 777;               // 已关联存活的导演台：幂等跳过
    const linked = { id: 777, type: 'director_stage', data: {} };
    const imageNode = { id: 5, type: 'image', data: {} };  // 非分镜帧
    globalThis.state = {
      nodes: [f1, f2, f3, f4, linked, imageNode],
      connections: [], nextConnId: 1, isRestoringHistory: false,
    };

    const count = window.autoCreateDirectorStagesForShotFrames([f1.id, f2.id, f3.id, f4.id, imageNode.id, 999]);
    expect(count).toBe(2);
    expect(created).toHaveLength(2);
    // 导演台节点落在分镜帧右侧（依赖分镜帧最终坐标）
    expect(created[0]).toMatchObject({ x: f1.x + 440, y: f1.y, checkCollision: true });
    expect(f1.data.directorStageNodeId).toBe(901);
    expect(f2.data.directorStageNodeId).toBe(902);
    expect(f3.data.directorStageNodeId).toBeUndefined();
    expect(f4.data.directorStageNodeId).toBe(777);
    expect(globalThis.state.connections).toEqual([
      { id: 1, from: f1.id, to: 901 },
      { id: 2, from: f2.id, to: 902 },
    ]);
    // 静默：不弹迁移提示 toast、不打开编辑器（拆分完成后用户点按钮进入）
    expect(toastCalls).toBe(0);
    expect(editorOpened).toBe(0);
    // 批量期间抑制撤销历史快照（N 个导演台 ≠ N 步撤销），结束后恢复
    expect(historyFlagsDuringCreate).toEqual([true, true]);
    expect(globalThis.state.isRestoringHistory).toBe(false);
    // 幂等：帧已关联后再次同步不重建
    expect(window.autoCreateDirectorStagesForShotFrames([f1.id, f2.id])).toBe(0);
    expect(created).toHaveLength(2);
  });

  it('autoCreateDirectorStagesForShotFrames：创建抛错时恢复历史标志并把异常交给调用方', () => {
    window.createDirectorStageNode = () => { throw new Error('boom'); };
    window.showToast = () => {};
    const f = makeFrame(1, 1, "setCamera(0, 1.5, 3, 0, 1, 0, 45);");
    globalThis.state = { nodes: [f], connections: [], nextConnId: 1, isRestoringHistory: false };
    expect(() => window.autoCreateDirectorStagesForShotFrames([f.id])).toThrow('boom');
    expect(globalThis.state.isRestoringHistory).toBe(false);
    expect(f.data.directorStageNodeId).toBeUndefined();
  });

  it('autoCreateDirectorStagesForShotFrames：空入参或全局 state 缺失时返回 0', () => {
    expect(window.autoCreateDirectorStagesForShotFrames([])).toBe(0);
    expect(window.autoCreateDirectorStagesForShotFrames(null)).toBe(0);
    const saved = globalThis.state;
    try {
      delete globalThis.state;
      expect(window.autoCreateDirectorStagesForShotFrames([1])).toBe(0);
    } finally {
      globalThis.state = saved;
    }
  });

  it('批量创建延迟渲染：deferRender 时不逐帧重画连线/小地图', () => {
    let renderCalls = 0;
    let minimapCalls = 0;
    globalThis.renderAllConnections = () => { renderCalls++; };
    globalThis.renderMinimap = () => { minimapCalls++; };
    try {
      window.createDirectorStageNode = (opts) => {
        const id = 950 + globalThis.state.nodes.length;
        globalThis.state.nodes.push({ id, type: 'director_stage', x: opts.x, y: opts.y, data: {} });
        return id;
      };
      window.showToast = () => {};
      const frames = [1, 2, 3].map((n) => makeFrame(n, n, `setCamera(0, 1.5, 3, 0, 1, 0, 45);`));
      globalThis.state = { nodes: frames, connections: [], nextConnId: 1, isRestoringHistory: false };
      expect(window.autoCreateDirectorStagesForShotFrames(frames.map((f) => f.id))).toBe(3);
      // 3 个导演台只统一渲染一次
      expect(renderCalls).toBe(1);
      expect(minimapCalls).toBe(1);
      // 非批量（分镜图生成成功后的自动跟随）保持逐次渲染
      const f4 = makeFrame(4, 4, "setCamera(0, 1.5, 3, 0, 1, 0, 45);");
      globalThis.state.nodes.push(f4);
      window.createDirectorStageFromShotFrame(f4.id, { open: false, silent: true });
      expect(renderCalls).toBe(2);
    } finally {
      delete globalThis.renderAllConnections;
      delete globalThis.renderMinimap;
    }
  });

  it('分镜同步接线：分镜帧重排后、保存前批量创建（nodes.js syncShotFramesToShots）', () => {
    const nodesSrc = readSource('web/js/nodes.js');
    const call = 'window.autoCreateDirectorStagesForShotFrames(createdNodeIds)';
    expect(nodesSrc).toContain(call);
    const fnStart = nodesSrc.indexOf('async function syncShotFramesToShots(');
    const fnEnd = nodesSrc.indexOf('return createdNodeIds;', fnStart);
    const repositionIdx = nodesSrc.indexOf('orderedNodes.forEach(reposition)', fnStart);
    const autoIdx = nodesSrc.indexOf(call, fnStart);
    const saveIdx = nodesSrc.indexOf('safeAutoSave();', autoIdx);
    expect(fnStart).toBeGreaterThan(-1);
    expect(repositionIdx).toBeGreaterThan(fnStart);
    // 导演台节点落在分镜帧右侧：必须在分镜帧重排之后创建
    expect(autoIdx).toBeGreaterThan(repositionIdx);
    // 与分镜帧同一次保存落盘（撤销历史只记一步）
    expect(saveIdx).toBeGreaterThan(autoIdx);
    expect(saveIdx).toBeLessThan(fnEnd);
  });
});
