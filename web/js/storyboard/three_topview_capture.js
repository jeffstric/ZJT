/**
 * 3D 俯视鸟瞰图（top view）生成模块。
 *
 * 场景朝向桶图的生成参考通道：按本镜 three_scene_code 在沙箱重放整个空间
 * 序列后，把相机放到**内容包围盒**（体块/人偶/道具，剔除地面网格与名牌
 * 标签）正上方、按最长边铺满画幅渲染一张鸟瞰示意图，上传后随 ensure 请求
 * 传给服务端——桶图生成（image_edit）以它为参考图锚定墙/门/窗/固定陈设的
 * 空间结构（铁律仍禁止场景照片进链路，见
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
// 顶视 fov（度）与外扩边距：按内容包围盒最长边外扩 12% 取景
export const TOPVIEW_FOV_DEG = 45;
export const TOPVIEW_PADDING_RATIO = 1.12;
// eye 与 target 的水平安全偏移：lookAt 方向与 up=(0,1,0) 严格共线会退化
export const TOPVIEW_Z_OFFSET = 0.02;

/**
 * 收集鸟瞰取景的内容对象（纯函数，供 vitest 测试）：只保留实体网格——
 * 剔除地面网格（Line*）、头顶名牌（Sprite）、机位辅助（isCameraGizmo，
 * 防御编辑器路径复用）。这些辅助物的包围盒会把取景框撑到场景外
 * （真机：startScene 的 12m 网格让 6m 房间只占画幅约 1/3，生图模型看不清）。
 */
export function collectContentObjects(root) {
    const out = [];
    const walk = (node) => {
        for (const child of (node && node.children) || []) {
            if (!child) continue;
            if (child.isSprite) continue;
            if (child.isLine || child.isLineSegments) continue;
            if (child.userData && child.userData.isCameraGizmo) continue;
            if (child.isMesh) {
                out.push(child);
                continue;
            }
            walk(child);
        }
    };
    walk(root);
    return out;
}

/**
 * 由包围盒水平尺寸与中心算顶视机位（纯函数，供 vitest 测试）。
 * size: {width, depth}（世界单位，水平投影）；center: {x, y, z}。
 * 返回 {eye:{x,y,z}, target:{x,y,z}, fov}——eye 在中心正上方（+Z 微偏移防退化），
 * 高度按最长边铺满画幅（正方形画幅下短轴随比例留白最少；旧对角线取景会把
 * 非正方形场景四周留出大片空白）。
 */
export function topViewCameraPose(size, center) {
    const width = Math.max(Number(size && size.width) || 0, 0.5);
    const depth = Math.max(Number(size && size.depth) || 0, 0.5);
    const cx = Number(center && center.x) || 0;
    const cy = Number(center && center.y) || 0;
    const cz = Number(center && center.z) || 0;
    const halfSpan = Math.max(width, depth) / 2;
    const halfFovRad = (TOPVIEW_FOV_DEG / 2) * (Math.PI / 180);
    // 相机距中心的高度：覆盖外扩后的最长边半径（height 参数保留给调用方做日志/调试）
    const distance = (halfSpan * TOPVIEW_PADDING_RATIO) / Math.tan(halfFovRad);
    return {
        eye: { x: cx, y: cy + distance, z: cz + TOPVIEW_Z_OFFSET },
        target: { x: cx, y: cy, z: cz },
        fov: TOPVIEW_FOV_DEG,
    };
}

/**
 * opposite 锚点红标（§2.4 方案 A，纯函数供 vitest 测试）：红色地面圆片 +
 * 朝向短线，标出 180° 桶图拍摄点——桶图 image_edit 参考图从此同时承载
 * 「空间结构 + 180° 拍摄点」。只进离屏渲染 scene、**不进 replayCtx.root**：
 * 默认 3D 预览、取景框（collectContentObjects 只遍历 root）、机位截图
 * 三条路径零影响。锚点缺失返回 null（fail-open，鸟瞰无红标）。
 */
export function buildOppositeAnchorMarker(THREE, anchorInfo) {
    if (!anchorInfo || !anchorInfo.eye || !anchorInfo.target) return null;
    const eye = anchorInfo.eye;
    const group = new THREE.Group();
    const disc = new THREE.Mesh(
        new THREE.CircleGeometry(0.5, 24),
        new THREE.MeshBasicMaterial({
            color: 0xe0342b, transparent: true, opacity: 0.85, side: THREE.DoubleSide,
        }),
    );
    disc.rotation.x = -Math.PI / 2;
    disc.position.set(Number(eye.x) || 0, 0.02, Number(eye.z) || 0);
    group.add(disc);
    // 朝向短线：eye → target 水平投影，最长 1.2m
    const dx = (Number(anchorInfo.target.x) || 0) - (Number(eye.x) || 0);
    const dz = (Number(anchorInfo.target.z) || 0) - (Number(eye.z) || 0);
    const norm = Math.hypot(dx, dz);
    if (norm > 1e-6) {
        const len = Math.min(norm, 1.2);
        const line = new THREE.Mesh(
            new THREE.BoxGeometry(0.12, 0.02, len),
            new THREE.MeshBasicMaterial({ color: 0xe0342b }),
        );
        line.position.set(
            (Number(eye.x) || 0) + (dx / norm) * len / 2,
            0.03,
            (Number(eye.z) || 0) + (dz / norm) * len / 2,
        );
        line.rotation.y = Math.atan2(dx, dz);
        group.add(line);
    }
    return group;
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
    // 取景只算内容网格（体块/人偶/道具）：startScene 的 12m 地面网格、名牌
    // 标签会撑大包围盒，让场景在画幅里缩成一小块（真机留白问题）。内容为空
    // 时回退整根包围盒（旧行为）。
    const box = new THREE.Box3();
    for (const obj of collectContentObjects(replayCtx.root)) {
        box.expandByObject(obj);
    }
    if (box.isEmpty()) box.setFromObject(replayCtx.root);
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
    // opposite 红标只加进离屏 scene（不进 root：取景框/预览/机位截图零影响）
    const anchorMarker = buildOppositeAnchorMarker(
        THREE, replayCtx.anchors && replayCtx.anchors.opposite,
    );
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
        if (anchorMarker) scene.add(anchorMarker);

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
