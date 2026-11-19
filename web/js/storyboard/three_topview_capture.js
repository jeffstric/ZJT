/**
 * 3D 俯视鸟瞰图（top view）生成模块。
 *
 * 场景朝向桶图的生成参考通道：按本镜 three_scene_code 在沙箱重放整个空间
 * 序列后，把相机放到场景包围盒正上方（从顶向地面）渲染一张鸟瞰示意图，
 * 上传后随 ensure 请求传给服务端——桶图生成（image_edit）以它为参考图
 * 锚定墙/门/窗/固定陈设的空间结构（铁律仍禁止场景照片进链路，见
 * docs/storyboard/scene_plate_angle_cache.md）。
 *
 * 鸟瞰图按 location 会话内缓存：同一场景的分镜共用一张俯视图，仅在桶图
 * 真正需要新建（need_build 前的每次 ensure）时渲染上传。任何失败返回空串
 * （服务端降级纯 t2i），绝不阻断生图主流程。
 */
import state from './state.js';
import { uploadReferenceImage } from './api.js';
import {
    fetchSpatialPreviews,
    isCodePreview,
    loadThree,
    replayToIndex,
} from './spatial_3d_preview.js';
import { ensureMannequinTemplate } from './spatial_mannequin_glb.js';

// 鸟瞰渲染边长（正方形）：布局示意图 1024 足够，控制上传体积
export const TOPVIEW_EDGE_PX = 1024;
// 顶视 fov（度）与外扩边距：视野半径按包围盒水平对角线外扩 15% 起算
export const TOPVIEW_FOV_DEG = 45;
export const TOPVIEW_PADDING_RATIO = 1.15;
// eye 与 target 的水平安全偏移：lookAt 方向与 up=(0,1,0) 严格共线会退化
export const TOPVIEW_Z_OFFSET = 0.02;

/**
 * 由包围盒水平尺寸与中心算顶视机位（纯函数，供 vitest 测试）。
 * size: {width, depth}（世界单位，水平投影）；center: {x, y, z}。
 * 返回 {eye:{x,y,z}, target:{x,y,z}, fov}——eye 在中心正上方（+Z 微偏移防退化），
 * 高度按水平对角线覆盖整个包围盒。
 */
export function topViewCameraPose(size, center) {
    const width = Math.max(Number(size && size.width) || 0, 0.5);
    const depth = Math.max(Number(size && size.depth) || 0, 0.5);
    const cx = Number(center && center.x) || 0;
    const cy = Number(center && center.y) || 0;
    const cz = Number(center && center.z) || 0;
    const halfDiagonal = Math.sqrt(width * width + depth * depth) / 2;
    const halfFovRad = (TOPVIEW_FOV_DEG / 2) * (Math.PI / 180);
    // 相机距中心的高度：覆盖外扩后的水平半径（height 参数保留给调用方做日志/调试）
    const distance = (halfDiagonal * TOPVIEW_PADDING_RATIO) / Math.tan(halfFovRad);
    return {
        eye: { x: cx, y: cy + distance, z: cz + TOPVIEW_Z_OFFSET },
        target: { x: cx, y: cy, z: cz },
        fov: TOPVIEW_FOV_DEG,
    };
}

/**
 * 用重放上下文按顶视机位渲染鸟瞰图（dataURL, PNG）。
 * root 会被临时挂到离屏场景，渲染后还原到原父节点（与 spatial_snapshot 同约定）。
 */
export function renderTopViewImage(engine, replayCtx, pose) {
    const THREE = engine;
    if (!THREE || !replayCtx || !replayCtx.root) {
        throw new Error('缺少 3D 重放上下文，无法渲染鸟瞰图');
    }
    const box = new THREE.Box3().setFromObject(replayCtx.root);
    const center = box.isEmpty()
        ? { x: 0, y: 0.8, z: 0 }
        : box.getCenter(new THREE.Vector3());
    const boxSize = box.isEmpty() ? { x: 4, y: 2, z: 4 } : box.getSize(new THREE.Vector3());
    const cameraInfo = pose || topViewCameraPose(
        { width: boxSize.x, depth: boxSize.z, height: boxSize.y },
        { x: center.x, y: center.y, z: center.z },
    );

    const edge = TOPVIEW_EDGE_PX;
    const renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        preserveDrawingBuffer: true,
    });
    let dataUrl = '';
    const previousParent = replayCtx.root.parent;
    try {
        renderer.setPixelRatio(1);
        renderer.setSize(edge, edge, false);

        const scene = new THREE.Scene();
        // 浅色底：鸟瞰是布局示意图，浅底比深底更接近白模示意的读图习惯
        scene.background = new THREE.Color(0xeef1f6);
        scene.add(new THREE.HemisphereLight(0xffffff, 0xdfe6ef, 0.95));
        const dir = new THREE.DirectionalLight(0xffffff, 0.55);
        dir.position.set(4, 8, 3);
        scene.add(dir);
        const rim = new THREE.DirectionalLight(0xd6e2ff, 0.5);
        rim.position.set(-4, 6, -6);
        scene.add(rim);
        scene.add(replayCtx.root);

        const camera = replayCtx.shotCamera;
        camera.fov = Number(cameraInfo.fov) || TOPVIEW_FOV_DEG;
        camera.position.set(cameraInfo.eye.x, cameraInfo.eye.y, cameraInfo.eye.z);
        camera.lookAt(cameraInfo.target.x, cameraInfo.target.y, cameraInfo.target.z);
        camera.aspect = 1;
        camera.updateProjectionMatrix();

        renderer.render(scene, camera);
        dataUrl = renderer.domElement.toDataURL('image/png');
        scene.remove(replayCtx.root);
    } finally {
        if (previousParent && replayCtx.root.parent !== previousParent) {
            previousParent.add(replayCtx.root);
        }
        renderer.dispose();
        try { renderer.forceContextLoss(); } catch (_) { /* 上下文可能已释放 */ }
    }
    if (!dataUrl || !dataUrl.startsWith('data:image')) {
        throw new Error('鸟瞰图渲染结果为空');
    }
    return dataUrl;
}

function dataUrlToBlob(dataUrl) {
    const [meta, body] = String(dataUrl).split(',');
    const mime = /data:(image\/[a-z]+);/.exec(meta || '')?.[1] || 'image/png';
    const binary = atob(body || '');
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new Blob([bytes], { type: mime });
}

// location 级会话内缓存：同场景的分镜共用一张俯视图（url 复用，绝不重渲染）
const topViewUrlByLocation = new Map();

/** 分镜的 location 缓存键（与后端 _location_id 同口径：id 优先，|| 的 falsy 回退）。 */
export function sceneLocationKey(prompt) {
    const location = prompt && typeof prompt.location === 'object' ? prompt.location : null;
    const source = prompt && typeof prompt.source === 'object' ? prompt.source : null;
    const key = location && (
        location.id || location.db_id || location.location_db_id
        || (source && (source.location_db_id || source.location_id))
    );
    return key ? String(key) : '';
}

/** 取（或渲染上传）location 的鸟瞰图 URL；失败返回空串，绝不抛错。 */
export async function ensureTopViewUrl(sceneId) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
        return '';
    }
    const locationKey = sceneLocationKey(prompt);
    if (!locationKey) return '';
    if (topViewUrlByLocation.has(locationKey)) {
        return topViewUrlByLocation.get(locationKey);
    }
    try {
        if (!state.storyboardId) return '';
        const list = await fetchSpatialPreviews(state.storyboardId);
        const index = list.findIndex((item) => item.scene_id === sceneId);
        if (index < 0 || !isCodePreview(list[index])) return '';
        const engine = await loadThree();
        // GLB 人偶模板预载（鸟瞰下人偶位置也是布局信息；失败回退程序化人偶）
        await ensureMannequinTemplate();
        const { ctx } = replayToIndex(engine, list, index);
        const dataUrl = renderTopViewImage(engine, ctx, null);
        const blob = dataUrlToBlob(dataUrl);
        const file = new File([blob], `scene_top_view_${locationKey}.png`, { type: 'image/png' });
        const uploaded = await uploadReferenceImage(file);
        if (!uploaded || uploaded.success === false || !uploaded.url) {
            throw new Error((uploaded && uploaded.error) || '鸟瞰图上传失败');
        }
        topViewUrlByLocation.set(locationKey, uploaded.url);
        return uploaded.url;
    } catch (error) {
        // 失败不缓存：下次 ensure 再试；当前请求降级纯 t2i
        console.warn(`[scene-topview] scene=${sceneId} 鸟瞰图生成失败（降级纯 t2i）:`, error);
        return '';
    }
}

/** 测试/换场景用：清空会话内鸟瞰缓存。 */
export function resetTopViewCache() {
    topViewUrlByLocation.clear();
}
