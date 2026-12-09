/**
 * 故事板 → 画布 增量资产同步（storyboard_asset_sync.js）。
 *
 * 契约（见模块头注释与 docs/storyboard/storyboard_workflow_conversion.md）：
 * - 只增不改不删：缺失 URL 补节点（含选中资产被删后补建），已有 URL 跳过
 * - 选中跟随故事板：previewImageUrl + 首帧端口连线指向选中图；
 *   选中视频连线重排到该帧 video 连线首位（W→S 回转选中取连线第一）
 * - 匹配不到分镜帧（source_shot_key ≠ shot_id）的场景跳过
 * - 新建节点走「带数据恢复」构造器（与重新加载画布同路径），标题/缩略图才会
 *   渲染；新图通知分镜帧刷新候选菜单，仅在写入选中首帧时才刷新首帧槽
 * - 接线：画布页 loadWorkflow 加载完成后必须真正调用 applyPending，且合并
 *   结果要经自动保存落库（以真实 state.js/node_base.js/workflow.js 驱动，
 *   防调用点名字解析错误被 try/catch 吞掉、以及合并早于去重基线被跳过上传）
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/storyboard_asset_sync.js'), 'utf8');
const { createAutoSaveState } = createRequire(import.meta.url)('../js/auto_save_state.js');

function loadModule() {
    const context = {
        console,
        location: { origin: 'http://127.0.0.1:13009' },
    };
    context.window = {};
    context.globalThis = context;
    vm.createContext(context);
    vm.runInContext(source, context);
    return context.window.StoryboardAssetSync;
}

// 画布形态：分镜帧(7, shot_id=s001) 连线 image(20,url=/a.png) + video(21,url=/v1.mp4)
function makeCanvasState() {
    return {
        nodes: [
            { id: 7, type: 'shot_frame', x: 1420, y: 0, data: { shotJson: { shot_id: 's001', shot_number: 3 }, previewImageUrl: '', lastFrameUrl: '' } },
            { id: 20, type: 'image', x: 2320, y: 0, data: { url: '/a.png' } },
            { id: 21, type: 'video', x: 2760, y: 0, data: { url: '/v1.mp4' } },
        ],
        connections: [
            { id: 1, from: 7, to: 20 },
            { id: 2, from: 7, to: 21 },
        ],
        firstFrameConnections: [{ id: 9, from: 20, to: 7 }],   // 首帧端口已连当前选中图 /a.png
        nextNodeId: 100,
        nextConnId: 3,
        nextFirstFrameConnId: 1,
    };
}

// 与 workflow.js createXxxNodeWithData 同语义：节点沿用 nodeData.id，标题/数据
// 取自 nodeData，并把 nextNodeId 推进到 id + 1 以上
function makeCtx(state) {
    const createWithData = (type) => (nodeData) => {
        state.nodes.push({ id: nodeData.id, type, title: nodeData.title, x: nodeData.x, y: nodeData.y, data: { ...nodeData.data } });
        state.nextNodeId = Math.max(state.nextNodeId, nodeData.id + 1);
    };
    return {
        state,
        createImageNodeWithData: vi.fn(createWithData('image')),
        createVideoNodeWithData: vi.fn(createWithData('video')),
        renderAllConnections: vi.fn(),
        renderMinimap: vi.fn(),
        safeAutoSave: vi.fn(),
        showToast: vi.fn(),
    };
}

const scenePayload = (over = {}) => Object.assign({
    source_shot_key: 's001',
    first_frames: [{ id: 1, url: '/a.png' }, { id: 2, url: '/b.png' }],
    videos: [{ id: 3, url: '/v1.mp4' }, { id: 4, url: '/v2.mp4' }],
    selected_first_frame_url: '/b.png',
    selected_video_url: '/v2.mp4',
    last_frame_url: '/last.png',
}, over);

describe('planFrameSync 纯逻辑', () => {
    const Sync = loadModule();

    it('已有 URL 跳过，缺失与选中（含被删的）补建', () => {
        const plan = Sync._internals.planFrameSync(scenePayload(), {
            images: new Set(['/a.png']),
            videos: new Set(['/v1.mp4']),
        });
        expect(plan.addImages).toEqual(['/b.png']);   // /a.png 已有
        expect(plan.addVideos).toEqual(['/v2.mp4']);
        expect(plan.selectFirstFrameUrl).toBe('/b.png');
        expect(plan.selectVideoUrl).toBe('/v2.mp4');
        expect(plan.lastFrameUrl).toBe('/last.png');
    });

    it('选中图不在候选列表也会补建（选中资产画布上被删过）', () => {
        const plan = Sync._internals.planFrameSync({
            first_frames: [], videos: [],
            selected_first_frame_url: '/sel.png',
            selected_video_url: '/selv.mp4',
            last_frame_url: '',
        }, { images: new Set(), videos: new Set() });
        expect(plan.addImages).toEqual(['/sel.png']);
        expect(plan.addVideos).toEqual(['/selv.mp4']);
    });

    it('normalizeUrl 剥当前 origin 前缀', () => {
        expect(Sync._internals.normalizeUrl('http://127.0.0.1:13009/upload/a.png')).toBe('/upload/a.png');
        expect(Sync._internals.normalizeUrl('/upload/a.png')).toBe('/upload/a.png');
    });
});

describe('applyPayload 合并', () => {
    const Sync = loadModule();

    it('补缺失节点+连线，选中首帧进槽并重指首帧端口，选中视频连线重排首位', () => {
        const state = makeCanvasState();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({ scenes: [scenePayload()] }, ctx);

        expect(res).toMatchObject({ addedImages: 1, addedVideos: 1, skippedScenes: 0 });

        // 新节点与连线
        const newImage = state.nodes.find(n => n.type === 'image' && n.data.url === '/b.png');
        const newVideo = state.nodes.find(n => n.type === 'video' && n.data.url === '/v2.mp4');
        expect(newImage).toBeTruthy();
        expect(newVideo).toBeTruthy();
        expect(newImage.data.name).toBe('分镜3图2');       // 已有1张+新1张 → 多数命名
        expect(state.connections.some(c => c.from === 7 && c.to === newImage.id)).toBe(true);

        // 选中首帧：槽 + 首帧端口连线唯一指向选中图
        expect(state.nodes[0].data.previewImageUrl).toBe('/b.png');
        expect(state.firstFrameConnections).toEqual([
            { id: 1, from: newImage.id, to: 7 },
        ]);

        // 选中视频连线排在该帧 video 连线首位（回转 W→S 选中还原）
        const videoConns = state.connections.filter(c => {
            const toNode = state.nodes.find(n => n.id === c.to);
            return c.from === 7 && toNode && toNode.type === 'video';
        });
        expect(videoConns[0].to).toBe(newVideo.id);

        // 尾帧：故事板有值才覆盖
        expect(state.nodes[0].data.lastFrameUrl).toBe('/last.png');
        // 合并有新增时触发渲染与保存
        expect(ctx.renderAllConnections).toHaveBeenCalled();
        expect(ctx.safeAutoSave).toHaveBeenCalled();
    });

    it('画布已是最新：不新建、不保存、无 toast', () => {
        const state = makeCanvasState();
        // 画布已有资产包的全部 URL 且选中一致
        state.nodes[0].data.previewImageUrl = '/a.png';
        state.nodes[0].data.lastFrameUrl = '';
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                first_frames: [{ id: 1, url: '/a.png' }],
                videos: [{ id: 3, url: '/v1.mp4' }],
                selected_first_frame_url: '/a.png',
                selected_video_url: '/v1.mp4',
                last_frame_url: '',
            })],
        }, ctx);

        expect(res.addedImages).toBe(0);
        expect(res.addedVideos).toBe(0);
        // 选中与尾帧均无变化（画布当前值与包一致）：不渲染不保存
        // ——previewImageUrl/首帧连线本就指向 /a.png，video 连线唯一
        expect(res.changed).toBe(false);
        expect(ctx.safeAutoSave).not.toHaveBeenCalled();
        expect(ctx.showToast).not.toHaveBeenCalled();
    });

    it('仅选中变化（无新增节点）也要渲染保存', () => {
        const state = makeCanvasState();
        state.nodes[0].data.previewImageUrl = '/a.png';
        state.nodes.push({ id: 30, type: 'video', x: 2760, y: 280, data: { url: '/v2.mp4' } });
        state.connections.push({ id: 3, from: 7, to: 30 });
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                first_frames: [{ id: 1, url: '/a.png' }],
                videos: [{ id: 3, url: '/v1.mp4' }, { id: 4, url: '/v2.mp4' }],
                selected_first_frame_url: '/a.png',
                selected_video_url: '/v2.mp4',
                last_frame_url: '',
            })],
        }, ctx);

        expect(res.addedImages).toBe(0);
        expect(res.addedVideos).toBe(0);
        expect(res.changed).toBe(true);              // 选中视频连线重排
        expect(ctx.safeAutoSave).toHaveBeenCalled();
    });

    it('匹配不到分镜帧的场景跳过（不报错）', () => {
        const state = makeCanvasState();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({ source_shot_key: 'not_exist' })],
        }, ctx);
        expect(res.skippedScenes).toBe(1);
        expect(res.addedImages).toBe(0);
    });

    it('3D 空间：同源分镜帧（sb_scene_id 标记）写入 shotJson，并补渲染导演台按钮', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 31;
        frame.refreshDirectorStageButton = vi.fn();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_code: "makeActor('苏敏', 0.85, 0.3, {facing: -90});",
                three_scene_seq_start: true,
            })],
        }, ctx);

        expect(frame.data.shotJson.three_scene_code).toContain('makeActor');
        expect(frame.data.shotJson.three_scene_seq_start).toBe(true);
        expect(frame.refreshDirectorStageButton).toHaveBeenCalled();
        expect(res.spatialFrames).toBe(1);
        expect(res.spatialSkipped).toBe(0);
        expect(res.changed).toBe(true);
        expect(ctx.safeAutoSave).toHaveBeenCalled();
    });

    it('3D 空间幂等：代码与 seq_start 未变时不置 changed、不重复刷新按钮', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 31;
        const ctx1 = makeCtx(state);
        const payload = { scenes: [scenePayload({
            sb_scene_id: 31,
            first_frames: [], videos: [],
            selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
            three_scene_code: 'setCamera(0, 1.5, 2, 0, 1, 0, 40);',
            three_scene_seq_start: false,
        })] };
        Sync._internals.applyPayload(payload, ctx1);

        frame.refreshDirectorStageButton = vi.fn();
        const ctx2 = makeCtx(state);
        const res = Sync._internals.applyPayload(payload, ctx2);
        expect(res.spatialFrames).toBe(0);
        expect(res.changed).toBe(false);
        expect(frame.refreshDirectorStageButton).not.toHaveBeenCalled();
        expect(ctx2.safeAutoSave).not.toHaveBeenCalled();
    });

    it('故事板无 3D 代码时不动画布已有代码', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 31;
        frame.data.shotJson.three_scene_code = 'makeActor("林砚", 0, 0, {});';
        frame.data.shotJson.three_scene_seq_start = true;
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({ sb_scene_id: 31 })],
        }, ctx);
        expect(frame.data.shotJson.three_scene_code).toBe('makeActor("林砚", 0, 0, {});');
        expect(frame.data.shotJson.three_scene_seq_start).toBe(true);
        expect(res.spatialFrames).toBe(0);
        expect(res.spatialSkipped).toBe(0);
    });

    it('存量无标记帧：描述文本与场景一致视为同源（转换产物 description = video_prompt）', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.description = '镜头推进，  穿过人群';       // 去空白归一化后相等
        frame.refreshDirectorStageButton = vi.fn();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                match_texts: ['镜头推进，穿过人群', '', ''],
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_code: 'setCamera(0, 1.5, 2, 0, 1, 0, 40);',
                three_scene_seq_start: true,
            })],
        }, ctx);

        expect(frame.data.shotJson.three_scene_code).toContain('setCamera');
        expect(res.spatialFrames).toBe(1);
        expect(res.spatialSkipped).toBe(0);
    });

    it('不同源（shot_id 相同但内容不同）不写 3D，并提示用户——防张冠李戴', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        // 画布分镜帧来自另一套拆分：无 sb_scene_id 标记，描述与场景完全不同
        frame.data.shotJson.description = '中景：冷白顶灯从画面右上方斜压而下，切亮苏敏的半张脸';
        frame.refreshDirectorStageButton = vi.fn();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                match_texts: ['近景：苏敏端坐在硬质靠背椅上，脊背笔直', '', ''],
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_code: "makeActor('苏敏', 0.85, 0.3, {facing: -90});",
                three_scene_seq_start: true,
            })],
        }, ctx);

        expect(frame.data.shotJson.three_scene_code).toBeUndefined();
        expect(frame.refreshDirectorStageButton).not.toHaveBeenCalled();
        expect(res.spatialFrames).toBe(0);
        expect(res.spatialSkipped).toBe(1);
        expect(res.changed).toBe(false);
        expect(ctx.safeAutoSave).not.toHaveBeenCalled();
        // 必须明确告知用户（否则只会看到导演台按钮始终不出现）
        expect(ctx.showToast).toHaveBeenCalled();
        const [msg, kind] = ctx.showToast.mock.calls[0];
        expect(msg).toContain('3D 空间未同步');
        expect(kind).toBe('warning');
    });

    it('sb_scene_id 标记不一致（帧来自另一个故事板场景）不写 3D', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 999;
        frame.data.shotJson.description = '镜头推进，穿过人群';       // 文本恰好相同也不采信
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                match_texts: ['镜头推进，穿过人群', '', ''],
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_code: 'setCamera(0, 1.5, 2, 0, 1, 0, 40);',
                three_scene_seq_start: false,
            })],
        }, ctx);
        expect(frame.data.shotJson.three_scene_code).toBeUndefined();
        expect(res.spatialSkipped).toBe(1);
    });

    it('布景世界（three_scene_world）随 3D 代码一起同步，缺失时导演台没有场景体块', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 31;
        frame.refreshDirectorStageButton = vi.fn();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_code: "makeActor('苏敏', 0.85, 0.3, {facing: -90});",
                three_scene_seq_start: true,
                three_scene_world: "startScene('审讯室');\nmakeStage('审讯桌', 1.0, 2.2, 0, 0.3, {h: 0.75});",
            })],
        }, ctx);

        expect(frame.data.shotJson.three_scene_world).toContain('makeStage');
        expect(res.spatialFrames).toBe(1);
    });

    it('只有布景世界、没有分镜代码时也同步（幂等：未变不置 changed）', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.sb_scene_id = 31;
        const payload = { scenes: [scenePayload({
            sb_scene_id: 31,
            first_frames: [], videos: [],
            selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
            three_scene_world: "makeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02});",
        })] };
        const ctx1 = makeCtx(state);
        const r1 = Sync._internals.applyPayload(payload, ctx1);
        expect(frame.data.shotJson.three_scene_world).toContain('makeStage');
        expect(r1.spatialFrames).toBe(1);

        const ctx2 = makeCtx(state);
        const r2 = Sync._internals.applyPayload(payload, ctx2);
        expect(r2.spatialFrames).toBe(0);
        expect(r2.changed).toBe(false);
        expect(ctx2.safeAutoSave).not.toHaveBeenCalled();
    });

    it('不同源时布景世界同样不写（与分镜代码同一套同源校验）', () => {
        const state = makeCanvasState();
        const frame = state.nodes[0];
        frame.data.shotJson.description = '中景：冷白顶灯从画面右上方斜压而下';
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                sb_scene_id: 31,
                match_texts: ['近景：苏敏端坐在硬质靠背椅上', '', ''],
                first_frames: [], videos: [],
                selected_first_frame_url: '', selected_video_url: '', last_frame_url: '',
                three_scene_world: "makeStage('地面', 3.5, 4.0, 0, 0, {h: 0.02});",
            })],
        }, ctx);
        expect(frame.data.shotJson.three_scene_world).toBeUndefined();
        expect(res.spatialSkipped).toBe(1);
    });

    it('shot_id 匹配不到即跳过（不做 shot_number 回退，避免错配）', () => {
        const state = makeCanvasState();
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({ source_shot_key: 'not_exist', sb_scene_id: 31 })],
        }, ctx);
        expect(res.skippedScenes).toBe(1);
        expect(state.nodes[0].data.shotJson.three_scene_code).toBeUndefined();
    });

    it('幂等：同一资产包重复应用第二次无新增', () => {
        const state = makeCanvasState();
        const ctx1 = makeCtx(state);
        const r1 = Sync._internals.applyPayload({ scenes: [scenePayload()] }, ctx1);
        const ctx2 = makeCtx(state);
        const r2 = Sync._internals.applyPayload({ scenes: [scenePayload()] }, ctx2);
        expect(r1.addedImages + r1.addedVideos).toBeGreaterThan(0);
        expect(r2.addedImages).toBe(0);
        expect(r2.addedVideos).toBe(0);
    });

    it('新建节点走「带数据恢复」构造器：标题与数据形态同一次性转换，id 由分配器给出', () => {
        const state = makeCanvasState();
        const ctx = makeCtx(state);
        Sync._internals.applyPayload({ scenes: [scenePayload()] }, ctx);

        // 画布已有 image(20)/video(21)，只补缺的 /b.png 与 /v2.mp4
        expect(ctx.createImageNodeWithData).toHaveBeenCalledTimes(1);
        expect(ctx.createVideoNodeWithData).toHaveBeenCalledTimes(1);
        // 列位置同一次性转换（分镜帧 x+900 / x+1340），纵向 280 追加在已有产物之下
        expect(ctx.createImageNodeWithData.mock.calls[0][0]).toEqual({
            id: 100, type: 'image', title: '分镜3图2', x: 2320, y: 280,
            data: { url: '/b.png', preview: '/b.png', name: '分镜3图2' },
        });
        expect(ctx.createVideoNodeWithData.mock.calls[0][0]).toEqual({
            id: 101, type: 'video', title: '分镜视频', x: 2760, y: 280,
            data: { url: '/v2.mp4', name: '分镜3视频2', project_id: null },
        });
        expect(state.nextNodeId).toBe(102);
    });

    // 分镜帧的两个刷新方法是 createShotFrameNode 闭包里挂在节点对象上的；
    // 真实构造分镜帧 DOM 代价过高，这里用 spy 断言调用与否
    function withFrameRefresh(state) {
        Object.assign(state.nodes[0], { updatePreview: vi.fn(), notifyNewImages: vi.fn() });
        return state.nodes[0];
    }

    it('写入选中首帧后刷新分镜帧首帧槽，并通知新图刷新候选菜单', () => {
        const state = makeCanvasState();
        const frame = withFrameRefresh(state);
        const ctx = makeCtx(state);
        Sync._internals.applyPayload({ scenes: [scenePayload()] }, ctx);

        const newImage = state.nodes.find(n => n.type === 'image' && n.data.url === '/b.png');
        expect(frame.updatePreview).toHaveBeenCalledTimes(1);
        expect(frame.notifyNewImages).toHaveBeenCalledWith([newImage.id]);
    });

    it('故事板未显式选中首帧：只补候选并通知新图，不替用户选首帧', () => {
        const state = makeCanvasState();
        const frame = withFrameRefresh(state);
        const ctx = makeCtx(state);
        Sync._internals.applyPayload({
            scenes: [scenePayload({ selected_first_frame_url: '' })],
        }, ctx);

        const newImage = state.nodes.find(n => n.type === 'image' && n.data.url === '/b.png');
        expect(newImage).toBeTruthy();
        expect(frame.data.previewImageUrl).toBe('');
        // updatePreview 在没有选中首帧时会从已连图片里随机挑一张，这里不能调
        expect(frame.updatePreview).not.toHaveBeenCalled();
        expect(frame.notifyNewImages).toHaveBeenCalledWith([newImage.id]);
    });

    it('首帧选中未变化（仅尾帧变化）不刷新首帧槽、不重复通知新图', () => {
        const state = makeCanvasState();
        const frame = withFrameRefresh(state);
        frame.data.previewImageUrl = '/a.png';       // 画布当前选中即故事板选中
        const ctx = makeCtx(state);
        const res = Sync._internals.applyPayload({
            scenes: [scenePayload({
                first_frames: [{ id: 1, url: '/a.png' }],
                videos: [{ id: 3, url: '/v1.mp4' }],
                selected_first_frame_url: '/a.png',
                selected_video_url: '/v1.mp4',
                last_frame_url: '/last.png',          // 只有尾帧是新的
            })],
        }, ctx);

        expect(res.changed).toBe(true);              // 尾帧有变化，照常渲染保存
        expect(frame.updatePreview).not.toHaveBeenCalled();
        expect(frame.notifyNewImages).not.toHaveBeenCalled();
    });
});

describe('接线：loadWorkflow 加载完成后合并暂存资产包并落库', () => {
    // 回归（已关联画布后故事板新生成的分镜图不出现在画布上）——两处约束：
    // 1. applyPending 必须真正被调用。它曾写在 restoreWorkflow 里并引用 workflowId：
    //    那是 loadWorkflow 的形参，在顶层函数 restoreWorkflow 中不可见，必抛
    //    ReferenceError，又被调用点自己的 try/catch 吞成 console.warn。
    // 2. 合并必须晚于 loadWorkflow 建立去重基线（setConfirmedBody）。基线若已含
    //    合并进来的节点，随后的自动保存会被去重门判为"与服务端一致"跳过上传，
    //    合并结果只留在内存、关页即丢。
    // 故以真实源码跑完整 loadWorkflow，再触发防抖自动保存，断言 PUT 落库。
    const readSource = (name) => fs.readFileSync(path.join(root, 'web/js', name), 'utf8');
    const stateSource = readSource('state.js');
    const nodeBaseSource = readSource('node_base.js');
    const workflowSource = readSource('workflow.js');
    const STORAGE_KEY = 'sb_to_canvas_asset_sync';

    // GET /api/video-workflow/291 的应答：画布上只有一个分镜帧(7, shot_id=s001)
    function makeWorkflow() {
        return {
            id: 291, name: '画布', style: 'photorealistic', style_reference_image: null,
            workflow_ratio: '16:9', default_world_id: 303, content_hash: 'hash-1',
            workflow_data: {
                version: '1.0', ratio: '16:9', defaultWorldId: 303,
                nodes: [{ id: 7, type: 'shot_frame', title: '分镜3', x: 1420, y: 0, data: { shotJson: { shot_id: 's001', shot_number: 3 }, imageUrl: '', previewImageUrl: '', lastFrameUrl: '' } }],
                connections: [{ id: 1, from: 6, to: 7 }],
                timeline: { clips: [], audioClips: [], pillars: [{ id: '1_3', scriptId: 1, shotNumber: 3, defaultDuration: 5, videoClipIds: [], audioClipIds: [] }], nextClipId: 1, nextAudioClipId: 1 },
                nextNodeId: 100, nextConnId: 10, nextFirstFrameConnId: 1,
            },
        };
    }

    // 真实 state.js + node_base.js + workflow.js + storyboard_asset_sync.js 与真实
    // autoSaveState；只替换 DOM / 网络 / 存储 / 定时器
    function bootCanvas({ search, stash }) {
        const store = new Map();
        if (stash) store.set(STORAGE_KEY, JSON.stringify(stash));
        const timers = [];     // 定时器队列：由用例按需触发，不真等待
        const puts = [];       // 捕获的 PUT /api/video-workflow/{id} 请求体
        let state;             // 真实 state（state.js 顶层 const，加载后取出）
        const element = () => ({
            addEventListener() {}, style: {}, value: '', textContent: '',
            classList: { add() {}, remove() {} }, querySelector: () => null,
        });
        const context = {
            console: { log() {}, error: vi.fn(), warn: vi.fn() },
            setTimeout: (fn, ms) => { const id = timers.length + 1; timers.push({ id, fn, ms }); return id; },
            clearTimeout: (id) => { const timer = timers.find(t => t.id === id); if (timer) timer.fn = null; },
            URLSearchParams,
            AbortController,
            location: { origin: 'http://127.0.0.1:13009', search },
            localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
            sessionStorage: {
                getItem: (k) => (store.has(k) ? store.get(k) : null),
                setItem: (k, v) => store.set(k, v),
                removeItem: (k) => store.delete(k),
            },
            document: { getElementById: element, querySelector: element, addEventListener() {} },
            fetch: async (url, options = {}) => {
                if (options.method === 'PUT') {
                    puts.push(JSON.parse(options.body));
                    return { json: async () => ({ code: 0, data: { content_hash: 'hash-2', last_write_id: 'w2' } }) };
                }
                return { json: async () => ({ code: 0, data: makeWorkflow() }) };
            },
            autoSaveState: createAutoSaveState(),
            restoreGroups: vi.fn(),
            renderTimeline: vi.fn(),
            renderAllConnections: vi.fn(),
            renderMinimap: vi.fn(),
            // 注册表恢复：只认分镜帧，原样放回 state
            restoreNodeByRegistry: (nodeData) => {
                if (nodeData.type !== 'shot_frame') return false;
                state.nodes.push({ id: nodeData.id, type: 'shot_frame', x: nodeData.x, y: nodeData.y, data: nodeData.data });
                return true;
            },
            // 底层节点构造函数依赖整套节点 DOM，这里只建内存节点；
            // 其上的 createXxxNodeWithData（workflow.js）走真实实现
            createImageNode: ({ x, y }) => {
                const id = state.nextNodeId++;
                state.nodes.push({ id, type: 'image', x, y, data: {} });
                return id;
            },
            createVideoNode: ({ x, y }) => {
                const id = state.nextNodeId++;
                state.nodes.push({ id, type: 'video', x, y, data: {} });
                return id;
            },
        };
        context.window = context;        // 浏览器里 window === 全局对象
        context.addEventListener = () => {};
        vm.createContext(context);
        vm.runInContext(source, context);
        vm.runInContext(stateSource, context);
        vm.runInContext(nodeBaseSource, context);
        vm.runInContext(workflowSource, context);
        context.pollWorkflowNodeStatus = async () => {};   // 节点状态轮询与本用例无关
        state = vm.runInContext('state', context);

        // 触发防抖到期的自动保存（真实 safeAutoSave），并等 PUT 往返结束
        const flushAutoSave = async () => {
            const debounceMs = vm.runInContext('AUTO_SAVE_DEBOUNCE_MS', context);
            timers.splice(0).filter(t => t.fn && t.ms === debounceMs).forEach(t => t.fn());
            for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
        };
        return { context, state, puts, flushAutoSave, load: () => vm.runInContext('loadWorkflow(getWorkflowIdFromUrl())', context) };
    }

    const stashOf = (workflowId) => ({ ts: 1, payload: { workflow_id: workflowId, scenes: [scenePayload()] } });
    // 恢复构造器会把相对路径补成绝对地址（normalizeImageUrl），比对时剥掉 origin
    const ORIGIN = 'http://127.0.0.1:13009';
    const urlsOf = (nodes, type) => nodes.filter(n => n.type === type).map(n => String(n.data.url || '').replace(ORIGIN, ''));

    it('加载完成后合并暂存包，合并结果经自动保存落库', async () => {
        const { context, state, puts, flushAutoSave, load } = bootCanvas({
            search: '?id=291&from_world_id=303&auto_load_script=true',
            stash: stashOf(291),
        });

        // loadWorkflow 会把异常吞进 console.error，失败时带出来便于定位
        const loadErrors = () => context.console.error.mock.calls.map(c => c.map(String).join(' ')).join('\n');
        expect(await load(), loadErrors()).toBe(true);

        // 内存态：分镜图/视频节点已挂在分镜帧下，选中图进了「视频首帧」槽
        expect(urlsOf(state.nodes, 'image')).toEqual(['/a.png', '/b.png']);
        expect(urlsOf(state.nodes, 'video')).toEqual(['/v1.mp4', '/v2.mp4']);
        expect(state.nodes.find(n => n.id === 7).data.previewImageUrl).toBe('/b.png');
        // 读完即清；调用点不得有被吞掉的异常
        expect(context.sessionStorage.getItem(STORAGE_KEY)).toBeNull();
        expect(context.console.warn).not.toHaveBeenCalled();

        // 落库：防抖自动保存必须真的发出 PUT，且请求体带上了合并的节点
        await flushAutoSave();
        expect(puts).toHaveLength(1);
        expect(urlsOf(puts[0].workflow_data.nodes, 'image')).toEqual(['/a.png', '/b.png']);
        expect(urlsOf(puts[0].workflow_data.nodes, 'video')).toEqual(['/v1.mp4', '/v2.mp4']);

        // 新节点经真实的「带数据恢复」构造器创建：标题与数据形态同一次性转换；
        // 首帧端口连线指向故事板选中的 /b.png
        const saved = puts[0].workflow_data;
        expect(saved.nodes.filter(n => n.type === 'image').map(n => [n.title, n.data.name, n.data.preview]))
            .toEqual([['分镜3图1', '分镜3图1', ORIGIN + '/a.png'], ['分镜3图2', '分镜3图2', ORIGIN + '/b.png']]);
        expect(saved.nodes.filter(n => n.type === 'video').map(n => [n.title, n.data.name]))
            .toEqual([['分镜视频', '分镜3视频1'], ['分镜视频', '分镜3视频2']]);
        const [portConn] = saved.firstFrameConnections;
        expect(portConn.to).toBe(7);
        expect(saved.nodes.find(n => n.id === portConn.from).data.url).toBe(ORIGIN + '/b.png');
    });

    it('暂存包属于其它工作流：不合并、不清暂存', async () => {
        const { context, state, puts, flushAutoSave, load } = bootCanvas({ search: '?id=292', stash: stashOf(291) });

        expect(await load()).toBe(true);

        expect(urlsOf(state.nodes, 'image')).toEqual([]);
        expect(context.sessionStorage.getItem(STORAGE_KEY)).not.toBeNull();
        expect(context.console.warn).not.toHaveBeenCalled();
        await flushAutoSave();
        expect(puts).toHaveLength(0);
    });
});
