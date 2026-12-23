/**
 * 3D 俯视鸟瞰图（top view）生成模块。
 *
 * 两个消费方、两种标注形态：
 * 1. 对面空场景图（scene_plate ensure）的生成参考通道：
 *    - 俯视鸟瞰：只重放 location 布景世界（无世界代码时才回退分镜链，并藏起
 *      人偶），把相机放到**内容包围盒**正上方渲染，上传后随 ensure 请求传给
 *      服务端，辅助墙/门/窗/固定陈设布局。location 级缓存。
 *    - opposite 平视 3D 截图：同一世界的 opposite 锚点（无锚点回退本镜机位），
 *      用 renderSpatialSnapshotImage 渲 16:9 平视示意，作为对面图机位/左右/
 *      构图真源。只返回 URL，不写 prompt_json.spatial_reference_image。
 * 2. 分镜生图（|Δ|≥90° 对面图镜）的机位归属通道（路线A三件套之一，
 *    2026-11-21 拍板）：同一鸟瞰叠加**本镜机位绿标**（绿=shot setCamera 机位，
 *    蓝/红=写实照片机位仅材质）与图例文字，上传后写回
 *    prompt_json.shot_top_view_image = {url, camera, generated_at}，后端
 *    build_shot_top_view_item 按保鲜契约（camera 与代码机位一致）注入图2位。
 *    分镜机位每镜不同 → 分镜级缓存（location+sceneId+机位摘要），防串图。
 *
 * 人偶属于分镜叙事，不进鸟瞰（2026-11-20：重放分镜链会把李卫国画进空场景图）。
 * 鸟瞰图按缓存复用：仅在缓存未命中时渲染上传。任何失败返回空串（服务端
 * 降级纯 t2i / 不注入鸟瞰），绝不阻断生图主流程。
 */
import state from './state.js';
import { uploadReferenceImage, updateScenePrompt } from './api.js';
import { findLastSetCameraCall, normalizeCamera } from './spatial_camera_edit.js';
import {
    fetchSpatialPreviews,
    isCodePreview,
    loadThree,
    replayToIndex,
    replayWorldCode,
} from './spatial_3d_preview.js';
import { renderSpatialSnapshotImage } from './spatial_snapshot.js';
import { awaitEnvGroups } from './spatial_env_glb.js';

// 鸟瞰渲染边长（正方形）：布局示意图 1024 足够，控制上传体积
export const TOPVIEW_EDGE_PX = 1024;
// 顶视 fov（度）与外扩边距：按内容包围盒最长边外扩 12% 取景
export const TOPVIEW_FOV_DEG = 45;
export const TOPVIEW_PADDING_RATIO = 1.12;
// eye 与 target 的水平安全偏移：lookAt 方向与 up=(0,1,0) 严格共线会退化
export const TOPVIEW_Z_OFFSET = 0.02;
// 鸟瞰渲染契约版本：渲染链路或染色契约变化时上调（3：人偶染色切到后端颜色表）。
// 无 ver（或 ver 过期）的旧快照下一次 ensure 一律重渲自愈存量错图。
export const TOPVIEW_VER = 3;

/**
 * 收集鸟瞰取景的内容对象（纯函数，供 vitest 测试）：只保留实体网格——
 * 剔除地面网格（Line*）、头顶名牌（Sprite）、机位辅助（isCameraGizmo）、
 * 已标记的人偶（isTopViewActor）。这些辅助物的包围盒会把取景框撑到场景外
 * （真机：startScene 的 12m 网格让 6m 房间只占画幅约 1/3，生图模型看不清）。
 */
export function collectContentObjects(root) {
    const out = [];
    const walk = (node) => {
        for (const child of (node && node.children) || []) {
            if (!child) continue;
            if (child.userData && child.userData.isTopViewActor) continue;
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

/** 鸟瞰不画人偶：藏起并打标，取景框也不再把人偶算进包围盒。 */
export function concealTopViewActors(ctx) {
    const actors = (ctx && ctx.actors) || {};
    const mark = (node) => {
        if (!node) return;
        node.visible = false;
        node.userData = Object.assign({}, node.userData, { isTopViewActor: true });
        for (const child of node.children || []) mark(child);
    };
    for (const group of Object.values(actors)) mark(group);
}

/** 鸟瞰优先用 location 布景世界；没有世界代码时返回空串，调用方回退分镜链。 */
export function topViewWorldCode(preview) {
    const scene = preview && preview.three_scene;
    const code = scene && scene.world_code;
    return typeof code === 'string' ? code.trim() : '';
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

// 机位标注色（与 makeAnchorGizmo 预览约定一致）：蓝 = default 场景照片机位（0°），
// 红 = opposite 对角机位（180° 桶图拍摄点），绿 = 本镜 shot 机位（路线A，
// 分镜生图的机位归属通道，2026-11-21 拍板）。
export const ANCHOR_MARKER_COLOR_DEFAULT = 0x3b82f6;
export const ANCHOR_MARKER_COLOR_OPPOSITE = 0xe0342b;
export const ANCHOR_MARKER_COLOR_SHOT = 0x22c55e;
// 绿标白色描边环：白地板 / 深地板上都要醒目（2026-12-07 真机反馈：近白场景
// + 浅底 #eef1f6 下绿色圆片淡到几乎看不见）。
export const ANCHOR_MARKER_COLOR_SHOT_OUTLINE = 0xffffff;

// 分镜生图鸟瞰图例（叠加在图底部）。
// 2026-12-07 起分镜级鸟瞰只画绿标本镜机位，蓝/红锚点标记仅 location 级鸟瞰
// （对面图 t2i 建图参考通道）保留，故图例不再提蓝/红。
export const SHOT_TOPVIEW_LEGEND_TEXT = '绿=本镜机位（圆点=位置，短线=朝向）';
// 机位快照与代码机位的匹配容差（与 spatial_snapshot.SNAPSHOT_CAMERA_TOLERANCE
// 一致：rewriteSetCamera 落库四舍五入 2 位小数，0.02 吸收舍入误差）
export const SHOT_TOPVIEW_CAMERA_TOLERANCE = 0.02;

// 绿标尺寸（世界单位）。按内容包围盒最长边自适应 + 上下限钳制。
// 2026-12-07 真机校准：上一版 MIN_RADIUS=0.9 在小场景里过大（6.4m 的房间算出
// 0.35m 被下限抬到 0.9m，圆片直径占画幅 28%，还把朝向短线整根盖住）。
// 目标：圆片直径约占画幅 6~11%。
export const SHOT_MARKER_RADIUS_RATIO = 0.04;    // 半径 = maxSpan × 该比例
export const SHOT_MARKER_MIN_RADIUS = 0.35;
export const SHOT_MARKER_MAX_RADIUS = 2.5;
export const SHOT_MARKER_OUTLINE_SCALE = 1.28;    // 白色描边环相对绿片的外扩倍数
export const SHOT_MARKER_LINE_WIDTH_RATIO = 0.4;  // 朝向短线宽 = 半径 × 该比例
export const SHOT_MARKER_LINE_MIN_WIDTH = 0.2;
// 朝向短线最长 = maxSpan × 该比例。必须明显大于半径比例（0.04），否则短线被圆片盖住。
export const SHOT_MARKER_LINE_MAX_LEN_RATIO = 0.22;
// 标记一律不做深度测试并置顶渲染：旧实现贴在 y=0.02 的地面上，被地板/家具遮挡
// 后只剩一根细线可见（真机 2026-12-07 分镜2827 鸟瞰图实拍）。
export const SHOT_MARKER_RENDER_ORDER = 999;

/** 绿标半径（纯函数，供 vitest）：按内容包围盒最长水平边自适应。 */
export function shotMarkerRadius(maxSpan) {
    const span = Number(maxSpan) || 0;
    const scaled = span * SHOT_MARKER_RADIUS_RATIO;
    return Math.min(
        SHOT_MARKER_MAX_RADIUS,
        Math.max(SHOT_MARKER_MIN_RADIUS, Number.isFinite(scaled) ? scaled : SHOT_MARKER_MIN_RADIUS),
    );
}

/**
 * 单个锚点的地面标记（纯函数供 vitest 测试）：地面圆片 + 朝向短线，标出
 * 一个拍摄机位在布局中的位置与朝向。锚点缺失返回 null（fail-open）。
 * options.prominent：绿标专用——完全不透明、白色描边环、关闭深度测试并置顶，
 * 半径/线宽由 options.radius / options.maxSpan 决定（缺省回退旧固定尺寸，
 * 保证 location 级蓝/红标记行为零变化）。
 */
export function buildAnchorMarker(THREE, anchorInfo, color, options = {}) {
    if (!anchorInfo || !anchorInfo.eye || !anchorInfo.target) return null;
    const eye = anchorInfo.eye;
    const prominent = !!(options && options.prominent);
    const radius = Number(options && options.radius) > 0
        ? Number(options.radius)
        : 0.5;
    const maxSpan = Number(options && options.maxSpan) > 0
        ? Number(options.maxSpan)
        : 0;
    const group = new THREE.Group();
    // 置顶渲染：标记只进离屏鸟瞰 scene，关闭深度测试让它不被地板/家具吃掉。
    const overlay = prominent
        ? { depthTest: false, depthWrite: false }
        : {};
    if (prominent) {
        const outline = new THREE.Mesh(
            new THREE.CircleGeometry(radius * SHOT_MARKER_OUTLINE_SCALE, 40),
            new THREE.MeshBasicMaterial({
                color: ANCHOR_MARKER_COLOR_SHOT_OUTLINE,
                side: THREE.DoubleSide,
                ...overlay,
            }),
        );
        outline.rotation.x = -Math.PI / 2;
        outline.position.set(Number(eye.x) || 0, 0.02, Number(eye.z) || 0);
        outline.renderOrder = SHOT_MARKER_RENDER_ORDER;
        group.add(outline);
    }
    const disc = new THREE.Mesh(
        new THREE.CircleGeometry(radius, prominent ? 40 : 24),
        new THREE.MeshBasicMaterial({
            color,
            transparent: !prominent,
            opacity: prominent ? 1.0 : 0.85,
            side: THREE.DoubleSide,
            ...overlay,
        }),
    );
    disc.rotation.x = -Math.PI / 2;
    disc.position.set(Number(eye.x) || 0, prominent ? 0.04 : 0.02, Number(eye.z) || 0);
    if (prominent) disc.renderOrder = SHOT_MARKER_RENDER_ORDER + 1;
    group.add(disc);
    // 朝向短线：eye → target 水平投影
    const dx = (Number(anchorInfo.target.x) || 0) - (Number(eye.x) || 0);
    const dz = (Number(anchorInfo.target.z) || 0) - (Number(eye.z) || 0);
    const norm = Math.hypot(dx, dz);
    if (norm > 1e-6) {
        const maxLen = prominent && maxSpan > 0
            ? maxSpan * SHOT_MARKER_LINE_MAX_LEN_RATIO
            : 1.2;
        // prominent（绿标）从**圆片边缘**起画，而不是圆心：否则圆片会把它整根盖住
        // （2026-12-07 真机：半径 0.9m 的圆片 + 1.02m 的短线只露出 0.12m，方向完全
        // 看不出来）。非 prominent（蓝/红）保持从圆心起画的旧行为。
        const startOffset = prominent ? radius : 0;
        const len = Math.max(0, Math.min(norm - startOffset, maxLen));
        const width = prominent
            ? Math.max(SHOT_MARKER_LINE_MIN_WIDTH, radius * SHOT_MARKER_LINE_WIDTH_RATIO)
            : 0.12;
        if (len > 1e-6) {
            const line = new THREE.Mesh(
                new THREE.BoxGeometry(width, 0.02, len),
                new THREE.MeshBasicMaterial({ color, ...overlay }),
            );
            const centerOffset = startOffset + len / 2;
            line.position.set(
                (Number(eye.x) || 0) + (dx / norm) * centerOffset,
                prominent ? 0.04 : 0.03,
                (Number(eye.z) || 0) + (dz / norm) * centerOffset,
            );
            line.rotation.y = Math.atan2(dx, dz);
            // 必须压在圆片之上（同 renderOrder 时绘制顺序不确定，短线会被圆片吃掉）
            if (prominent) line.renderOrder = SHOT_MARKER_RENDER_ORDER + 2;
            group.add(line);
        }
    }
    return group;
}

/**
 * 鸟瞰图机位标注（§2.4 双锚点 + 2026-11-20 双机位标注 + 路线A shot 绿标，
 * 纯函数供 vitest 测试）：蓝 = anchors.default（场景照片机位）、
 * 红 = anchors.opposite（180° 桶图拍摄点）、绿 = 本镜 shot 机位
 * （分镜生图机位归属通道）——生图模型据此区分「照片视角」「对角视角」与
 * 「本镜构图机位」。只进离屏渲染 scene、**不进 replayCtx.root**：默认 3D
 * 预览、取景框（collectContentObjects 只遍历 root）、机位截图三条路径零影响。
 * 任一锚点缺失即跳过该标记（fail-open）；全部缺失返回 null（鸟瞰无标记）。
 *
 * 2026-12-07 起：传入 shotAnchor（分镜级鸟瞰）时**只画绿标**，蓝/红不再画——
 * 用户反馈蓝/红两点对生图是冗余信号，只保留本镜机位一个点即可。
 * 不传 shotAnchor（location 级鸟瞰，供对面图 t2i 建图参考）时行为不变，
 * 因为 SCENE_PLATE_TOPVIEW_LEGEND 的图例文案依赖红/蓝标记语义。
 * options.markerRadius / options.maxSpan：绿标自适应尺寸（见 shotMarkerRadius）。
 */
export function buildAnchorMarkers(THREE, defaultAnchor, oppositeAnchor, shotAnchor = null, options = {}) {
    const group = new THREE.Group();
    const markers = shotAnchor
        ? [
            buildAnchorMarker(THREE, shotAnchor, ANCHOR_MARKER_COLOR_SHOT, {
                prominent: true,
                radius: options && options.markerRadius,
                maxSpan: options && options.maxSpan,
            }),
        ]
        : [
            buildAnchorMarker(THREE, defaultAnchor, ANCHOR_MARKER_COLOR_DEFAULT),
            buildAnchorMarker(THREE, oppositeAnchor, ANCHOR_MARKER_COLOR_OPPOSITE),
        ];
    for (const marker of markers) {
        if (marker) group.add(marker);
    }
    return group.children.length ? group : null;
}


/**
 * 把图例文字叠加到渲染画布底部（纯函数供 vitest 测试逻辑所在模块，
 * WebGL 渲染本身不进单测）。返回叠加后的 dataURL；无图例原样返回。
 * 白色半透明底条保证浅色/深色布景下都可读。
 */
export function compositeTopViewLegend(sourceCanvas, edgePx, legendText) {
    if (!legendText || typeof document === 'undefined') {
        return sourceCanvas.toDataURL('image/png');
    }
    const flat = document.createElement('canvas');
    flat.width = edgePx;
    flat.height = edgePx;
    const ctx = flat.getContext('2d');
    if (!ctx) return sourceCanvas.toDataURL('image/png');
    ctx.drawImage(sourceCanvas, 0, 0, edgePx, edgePx);
    const fontSize = Math.round(edgePx * 0.032);
    const padding = Math.round(fontSize * 0.6);
    ctx.font = `${fontSize}px sans-serif`;
    const textWidth = ctx.measureText(legendText).width;
    ctx.fillStyle = 'rgba(255, 255, 255, 0.82)';
    ctx.fillRect(0, edgePx - fontSize - padding * 2, edgePx, fontSize + padding * 2);
    ctx.fillStyle = '#1f2937';
    ctx.textBaseline = 'middle';
    ctx.fillText(legendText, Math.max(padding, (edgePx - textWidth) / 2), edgePx - fontSize / 2 - padding);
    return flat.toDataURL('image/png');
}

/**
 * 用重放上下文按顶视机位渲染鸟瞰图（dataURL, PNG）。
 * root 会被临时挂到离屏场景，渲染后还原到原父节点（与 spatial_snapshot 同约定）。
 * options.shotCamera：本镜机位 {eye,target,fov}——存在时叠加绿色机位标记
 * （分镜生图机位归属通道）；options.legendText：图例文字，叠加在图底部。
 */
export function renderTopViewImage(engine, replayCtx, pose, options = {}) {
    const THREE = engine;
    if (!THREE || !replayCtx || !replayCtx.root) {
        throw new Error('缺少 3D 重放上下文，无法渲染鸟瞰图');
    }
    const shotCamera = options && options.shotCamera ? options.shotCamera : null;
    const legendText = (options && options.legendText) || '';
    // 取景只算内容网格（体块/固定陈设，不含人偶）：startScene 的 12m 地面网格、
    // 名牌标签会撑大包围盒，让场景在画幅里缩成一小块（真机留白问题）。内容为空
    // 时回退整根包围盒（旧行为）。
    const box = new THREE.Box3();
    for (const obj of collectContentObjects(replayCtx.root)) {
        box.expandByObject(obj);
    }
    if (box.isEmpty()) box.setFromObject(replayCtx.root);
    // 本镜机位并入取景框：机位常站在内容包围盒之外（门口/走廊/房间边缘），
    // 不并入的话绿标圆片会被画幅边缘切掉一半（2026-12-07 真机截图：绿点被上边缘
    // 裁切）。并入的是机位水平位置 + 标记半径余量，不改变垂直取景。
    if (shotCamera && shotCamera.eye && !box.isEmpty()) {
        const margin = shotMarkerRadius(Math.max(
            box.max.x - box.min.x, box.max.z - box.min.z,
        )) * SHOT_MARKER_OUTLINE_SCALE;
        const ex = Number(shotCamera.eye.x);
        const ez = Number(shotCamera.eye.z);
        if (Number.isFinite(ex) && Number.isFinite(ez)) {
            box.expandByPoint(new THREE.Vector3(ex - margin, box.min.y, ez - margin));
            box.expandByPoint(new THREE.Vector3(ex + margin, box.max.y, ez + margin));
        }
    }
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
    // 机位标注只加进离屏 scene（不进 root：取景框/预览/机位截图零影响）。
    // 绿标半径按内容包围盒最长水平边自适应（见 shotMarkerRadius），保证大场景
    // 里也足够显眼——旧实现写死 0.5m，20m 大堂里只有画幅的百分之几。
    const markerSpan = Math.max(boxSize.x, boxSize.z);
    const anchorMarkers = buildAnchorMarkers(
        THREE,
        replayCtx.anchors && replayCtx.anchors.default,
        replayCtx.anchors && replayCtx.anchors.opposite,
        shotCamera,
        { markerRadius: shotMarkerRadius(markerSpan), maxSpan: markerSpan },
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
        if (anchorMarkers) scene.add(anchorMarkers);

        const camera = replayCtx.shotCamera;
        camera.fov = Number(cameraInfo.fov) || TOPVIEW_FOV_DEG;
        camera.position.set(cameraInfo.eye.x, cameraInfo.eye.y, cameraInfo.eye.z);
        camera.lookAt(cameraInfo.target.x, cameraInfo.target.y, cameraInfo.target.z);
        camera.aspect = 1;
        camera.updateProjectionMatrix();

        renderer.render(scene, camera);
        dataUrl = compositeTopViewLegend(renderer.domElement, edge, legendText);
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
// 分镜级会话内缓存：本镜绿标鸟瞰（机位每镜不同），key = location|sceneId|机位摘要
const shotTopViewUrlByKey = new Map();
// opposite 平视 3D 截图会话缓存：key 含 world/机位摘要，失败不缓存
const oppositeViewUrlByKey = new Map();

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

/**
 * 按 id 取分镜（纯函数，供 vitest 测试）。state.scenes 里的 id 是接口给的数字，
 * 但调用方传进来的可能是字符串（手动审查路径 reviewShotConformity 先
 * String(sceneId) 再调 ensureShotTopViewUrl）：严格相等永远找不到，保鲜
 * 静默返回空串——2026-12-19 真机：手动审查从不重渲本镜鸟瞰，一直沿用
 * 修复前渲的缺房间旧图（同故事板经批量路径重渲的分镜鸟瞰已带房间）。
 * 统一按字符串比较，数字 / 字符串两种入参都能命中。
 */
export function findSceneById(sceneId, scenes = state.scenes) {
    const key = String(sceneId);
    return (scenes || []).find((item) => String(item.id) === key) || null;
}

/** 从 prompt 提取本镜机位（最后 setCamera）；无调用返回 null。 */
export function shotCameraFromPrompt(prompt) {
    const code = prompt && typeof prompt.three_scene_code === 'string'
        ? prompt.three_scene_code : '';
    if (!code.trim()) return null;
    const call = findLastSetCameraCall(code);
    if (!call || !Array.isArray(call.args)) return null;
    const [ex, ey, ez, tx, ty, tz, fov] = call.args;
    if ([ex, ey, ez, tx, ty, tz].some((v) => !Number.isFinite(v))) return null;
    return normalizeCamera({
        eye: { x: ex, y: ey, z: ez },
        target: { x: tx, y: ty, z: tz },
        fov: Number.isFinite(Number(fov)) ? Number(fov) : 50,
    });
}

function valuesClose(a, b, tolerance) {
    if (!a || typeof a !== 'object' || !b || typeof b !== 'object') return false;
    for (const key of ['x', 'y', 'z']) {
        const left = Number(a[key]);
        const right = Number(b[key]);
        if (!Number.isFinite(left) || !Number.isFinite(right)) return false;
        if (Math.abs(left - right) > tolerance) return false;
    }
    return true;
}

/** 两机位 {eye,target,fov} 是否在容差内一致（与后端 cameras_match 同口径）。 */
export function camerasClose(left, right, tolerance = SHOT_TOPVIEW_CAMERA_TOLERANCE) {
    if (!left || typeof left !== 'object' || !right || typeof right !== 'object') return false;
    if (!valuesClose(left.eye, right.eye, tolerance)) return false;
    if (!valuesClose(left.target, right.target, tolerance)) return false;
    const fovLeft = Number(left.fov);
    const fovRight = Number(right.fov);
    if (!Number.isFinite(fovLeft) || !Number.isFinite(fovRight)) return false;
    return Math.abs(fovLeft - fovRight) <= tolerance;
}

/**
 * 分镜级鸟瞰缓存键（纯函数，供 vitest 测试）：location + sceneId + 机位摘要。
 * 机位摘要按两位小数序列化——机位改过（用户拖动机位未重渲）摘要变化，
 * 旧缓存自动失效，绝不串图（handoff §4.1 缓存 key 红线）。
 */
export function shotTopViewCacheKey(prompt, sceneId) {
    const locationKey = sceneLocationKey(prompt);
    const camera = shotCameraFromPrompt(prompt);
    const digest = camera
        ? [camera.eye.x, camera.eye.y, camera.eye.z, camera.target.x, camera.target.y, camera.target.z]
            .map((v) => (Math.round(v * 100) / 100).toFixed(2))
            .join(',')
        : 'nocam';
    return `${locationKey}|${sceneId}|${digest}`;
}

/** 已落库的本镜绿标鸟瞰是否新鲜：url 存在、capture_ver 现行且 camera 与当前代码机位一致。 */
export function shotTopViewFresh(prompt) {
    const snapshot = prompt && typeof prompt.shot_top_view_image === 'object'
        ? prompt.shot_top_view_image : null;
    if (!snapshot || !String(snapshot.url || '').trim()) return false;
    // 契约版本门：修复前同步渲染链渲的旧快照缺房间，一律不新鲜（重渲一次自愈）
    if (snapshot.capture_ver !== TOPVIEW_VER) return false;
    const camera = shotCameraFromPrompt(prompt);
    if (!camera) return true; // 代码无 setCamera 无法比对：有快照视为新鲜（与后端口径一致）
    return camerasClose(snapshot.camera, camera);
}

/** 取（或渲染上传）location 的鸟瞰图 URL（对面图 ensure 用，无 shot 标）；失败返回空串，绝不抛错。 */
export async function ensureTopViewUrl(sceneId) {
    const scene = findSceneById(sceneId);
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
        const worldCode = topViewWorldCode(list[index]);
        const ctx = worldCode
            ? replayWorldCode(engine, worldCode).ctx
            : replayToIndex(engine, list, index, list.actorColors || undefined).ctx;
        // GLB 房间环境异步加载：取景包围盒渲染时现算，等完环境顶视才含房间
        await awaitEnvGroups(ctx);
        concealTopViewActors(ctx);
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

/**
 * 取（或渲染上传）本镜带绿标机位的鸟瞰图 URL；成功写回
 * prompt_json.shot_top_view_image = {url, camera, generated_at}（后端
 * build_shot_top_view_item 按保鲜契约注入图2位）。失败返回空串，绝不抛错
 * （后端 fail-open：无鸟瞰时隔离指令去掉图号引用，只注入机位几何描述）。
 * 保鲜优先：已落库快照新鲜（机位一致且 capture_ver 现行）直接复用，不重
 * 渲染——工作流重载/换会话后从 prompt_json 复原（AGENTS.md #4）。
 */
export async function ensureShotTopViewUrl(sceneId) {
    const scene = findSceneById(sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
        return '';
    }
    if (!state.storyboardId) return '';
    if (shotTopViewFresh(prompt)) {
        return String(prompt.shot_top_view_image.url);
    }
    const cacheKey = shotTopViewCacheKey(prompt, sceneId);
    if (shotTopViewUrlByKey.has(cacheKey)) {
        return shotTopViewUrlByKey.get(cacheKey);
    }
    const shotCamera = shotCameraFromPrompt(prompt);
    if (!shotCamera) return '';
    try {
        const list = await fetchSpatialPreviews(state.storyboardId);
        const index = list.findIndex((item) => String(item.scene_id) === String(sceneId));
        if (index < 0 || !isCodePreview(list[index])) return '';
        const engine = await loadThree();
        // 2026-12-07 起分镜级鸟瞰**必须带人偶**：它是给生图看站位的（谁站哪、朝哪），
        // 必须重放「世界 ⊕ 段内增量链 ⊕ 本镜机位」（replayToIndex）而不是只重放
        // location 布景世界（replayWorldCode 不含 makeActor），且**不能** conceal。
        // 旧口径（只重放布景世界 + 藏人偶）是 2026-11-20 为「对面图 t2i 必须空场景」
        // 定的；对面图已停用，该约束只对 location 级鸟瞰（ensureTopViewUrl）与
        // opposite 平视（ensureOppositeViewUrl）继续成立。
        const ctx = replayToIndex(engine, list, index, list.actorColors || undefined).ctx;
        // GLB 房间环境异步加载（loadEnv 挂 envPending）：不等就渲染=缺房间空帧
        await awaitEnvGroups(ctx);
        const dataUrl = renderTopViewImage(engine, ctx, null, {
            shotCamera,
            legendText: SHOT_TOPVIEW_LEGEND_TEXT,
        });
        const blob = dataUrlToBlob(dataUrl);
        const file = new File([blob], `scene_shot_top_view_${sceneId}.png`, { type: 'image/png' });
        const uploaded = await uploadReferenceImage(file);
        if (!uploaded || uploaded.success === false || !uploaded.url) {
            throw new Error((uploaded && uploaded.error) || '本镜鸟瞰图上传失败');
        }
        const payload = {
            ...prompt,
            shot_top_view_image: {
                url: uploaded.url,
                camera: shotCamera,
                generated_at: new Date().toISOString(),
                // 等 GLB 环境超时渲出的帧缺房间：写 null 覆盖 DB 旧 ver
                // （后端 JSON_SET 只增改不删），下次判不新鲜重渲自愈
                capture_ver: ctx.envAwaitTimedOut ? null : TOPVIEW_VER,
            },
        };
        const resp = await updateScenePrompt(sceneId, payload);
        if (resp && resp.success === false) {
            throw new Error(resp.error || '本镜鸟瞰图保存失败');
        }
        scene._fullPrompt = payload;
        shotTopViewUrlByKey.set(cacheKey, uploaded.url);
        return uploaded.url;
    } catch (error) {
        // 失败不缓存：下次 ensure 再试；本次生图后端降级（无鸟瞰仍注入隔离指令）
        console.warn(`[scene-topview] scene=${sceneId} 本镜绿标鸟瞰生成失败（后端降级无鸟瞰）:`, error);
        return '';
    }
}

/**
 * 批量 ensure 本镜绿标鸟瞰（与 ensureThreeShotRefImages 同构）。
 *
 * 2026-12-07 补：**批量补图路径**（auto_missing_images.js）原本只跑
 * ensureThreeShotRefImages，从不进 scene_plate_cache 的 ensure 链，导致
 * prompt_json.shot_top_view_image 永远不存在——后端 build_shot_top_view_item
 * 返回 None，鸟瞰不注入（真机：任务 15012 / scene 2888 只传了 3 张参考图）。
 * 3D 鸟瞰**只能前端 WebGL 渲染**，后端无法生成、无法自愈，故必须在此补齐。
 *
 * 逐镜串行（离屏渲染每镜亚秒级 + 上传），单镜失败只打日志继续，绝不阻断整批。
 * options.onProgress(done, total, sceneId)：每完成一镜回调一次（含失败镜）。
 * 返回成功产出的镜数。
 */
export async function ensureShotTopViewUrls(scenes, { onProgress = null } = {}) {
    const targets = (scenes || []).filter((scene) => {
        const prompt = scene && scene._fullPrompt;
        return !!(prompt
            && typeof prompt.three_scene_code === 'string'
            && prompt.three_scene_code.trim()
            && scene.id != null);
    });
    if (!targets.length) return 0;
    let done = 0;
    for (let index = 0; index < targets.length; index += 1) {
        const scene = targets[index];
        try {
            // ensureShotTopViewUrl 内部已 fail-open（失败返回空串不抛错），
            // 但仍兜一层 try/catch：单镜异常不能中断整批。
            const url = await ensureShotTopViewUrl(scene.id);
            if (url) done += 1;
        } catch (error) {
            console.warn(`[scene-topview] 批量鸟瞰生成失败 scene=${scene.id}:`, error);
        }
        if (typeof onProgress === 'function') {
            try { onProgress(index + 1, targets.length, scene.id); } catch (_) { /* 进度回调不阻断 */ }
        }
    }
    return done;
}

function textDigest(text) {
    const src = String(text || '');
    let hash = 5381;
    for (let i = 0; i < src.length; i += 1) {
        hash = ((hash << 5) + hash + src.charCodeAt(i)) | 0;
    }
    return `${src.length.toString(16)}:${(hash >>> 0).toString(16)}`;
}

function cameraDigest(camera) {
    if (!camera || !camera.eye || !camera.target) return 'nocam';
    const fov = Number(camera.fov);
    return [
        camera.eye.x, camera.eye.y, camera.eye.z,
        camera.target.x, camera.target.y, camera.target.z,
        Number.isFinite(fov) ? fov : 45,
    ].map((value) => (Math.round(Number(value) * 100) / 100).toFixed(2)).join(',');
}

/** opposite 平视缓存键：location + world 摘要 + 机位摘要；无 world 含 sceneId。 */
export function oppositeViewCacheKey(locationKey, worldCode, camera, sceneId) {
    const cam = cameraDigest(camera);
    if (worldCode) return `${locationKey}|w:${textDigest(worldCode)}|${cam}`;
    return `${locationKey}|s:${sceneId}|${cam}`;
}

/**
 * 取（或渲染上传）opposite 平视 3D 截图 URL，供对面图 ensure 作构图真源。
 * 成功只返回上传 URL；不写 spatial_reference_image，避免把 opposite 机位
 * 误记为本镜机位。失败 warn + 返回空串，失败结果不缓存。
 */
export async function ensureOppositeViewUrl(sceneId) {
    const scene = findSceneById(sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
        return '';
    }
    const locationKey = sceneLocationKey(prompt);
    if (!locationKey) return '';
    if (!state.storyboardId) return '';
    try {
        const list = await fetchSpatialPreviews(state.storyboardId);
        const index = list.findIndex((item) => String(item.scene_id) === String(sceneId));
        if (index < 0 || !isCodePreview(list[index])) return '';
        const engine = await loadThree();
        const worldCode = topViewWorldCode(list[index]);
        const ctx = worldCode
            ? replayWorldCode(engine, worldCode).ctx
            : replayToIndex(engine, list, index, list.actorColors || undefined).ctx;
        // GLB 房间环境异步加载（loadEnv 挂 envPending）：不等就渲染=缺房间空帧
        await awaitEnvGroups(ctx);
        const oppositeCam = (ctx.anchors && ctx.anchors.opposite)
            || ctx.cameraInfo
            || null;
        if (!oppositeCam) return '';
        const cacheKey = oppositeViewCacheKey(locationKey, worldCode, oppositeCam, sceneId);
        if (oppositeViewUrlByKey.has(cacheKey)) {
            return oppositeViewUrlByKey.get(cacheKey);
        }
        concealTopViewActors(ctx);
        const dataUrl = renderSpatialSnapshotImage(engine, ctx, normalizeCamera(oppositeCam), 16 / 9);
        const blob = dataUrlToBlob(dataUrl);
        const file = new File([blob], `scene_opposite_view_${locationKey}.jpg`, { type: 'image/jpeg' });
        const uploaded = await uploadReferenceImage(file);
        if (!uploaded || uploaded.success === false || !uploaded.url) {
            throw new Error((uploaded && uploaded.error) || '对面平视截图上传失败');
        }
        oppositeViewUrlByKey.set(cacheKey, uploaded.url);
        return uploaded.url;
    } catch (error) {
        console.warn(`[scene-opposite-view] scene=${sceneId} 平视 3D 截图生成失败:`, error);
        return '';
    }
}

/** 测试/换场景用：清空会话内鸟瞰与 opposite 平视缓存。 */
export function resetTopViewCache() {
    topViewUrlByLocation.clear();
    shotTopViewUrlByKey.clear();
    oppositeViewUrlByKey.clear();
}
