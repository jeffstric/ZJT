/**
 * 3D 空间参考图（空间快照）生成模块。
 *
 * 分镜图生成的构图/站位参考通道：按本镜 three_scene_code 的机位
 * （setCamera）在沙箱重放整个空间序列后，用离屏 WebGL 渲染器渲染
 * 「镜头视角」画面（与 3D 预览画中画同视角），上传为图片并写回
 * prompt_json.spatial_reference_image = {url, camera, generated_at}。
 * 后端生图（storyboard_agent_cli_service / storyboard_first_frame_grid_service）
 * 读取该键把快照作为多参考图之一注入，图例标注为 3D空间参考。
 *
 * 保鲜契约：快照 camera 与代码最后 setCamera 参数偏差超过容差视为过期
 * （用户改过机位未重渲），ensure 链路自动重渲，后端注入侧同样校验兜底。
 *
 * 本模块只依赖 spatial_camera_edit / spatial_3d_preview 的纯函数与
 * api.js 的上传/保存接口；渲染函数独立于 3D 预览弹窗（弹窗内直接复用
 * 会话内存中的重放上下文，批量链路则自行重放）。
 */
import state from './state.js';
import { updateScenePrompt, uploadReferenceImage } from './api.js';
import { showToast } from './utils.js';
import {
    fetchSpatialPreviews,
    isCodePreview,
    loadThree,
    previewAspect,
    replayToIndex,
} from './spatial_3d_preview.js';
import { ensureMannequinTemplate } from './spatial_mannequin_glb.js';
import { awaitEnvGroups } from './spatial_env_glb.js';
import { findLastSetCameraCall, normalizeCamera } from './spatial_camera_edit.js';

// 快照长边像素：参考图只需传达构图，1280 足够且控制上传体积
export const SNAPSHOT_LONG_EDGE = 1280;
// 快照机位与代码机位的匹配容差（与后端 SPATIAL_REFERENCE_CAMERA_TOLERANCE 一致；
// rewriteSetCamera 落库时四舍五入到 2 位小数，0.02 容差可吸收舍入误差）
export const SNAPSHOT_CAMERA_TOLERANCE = 0.02;

// ============ 保鲜判定（纯函数，供 vitest 测试） ============

function valuesMatch(a, b, tolerance) {
    if (!a || typeof a !== 'object' || !b || typeof b !== 'object') return false;
    for (const key of ['x', 'y', 'z']) {
        const left = Number(a[key]);
        const right = Number(b[key]);
        if (!Number.isFinite(left) || !Number.isFinite(right)) return false;
        if (Math.abs(left - right) > tolerance) return false;
    }
    return true;
}

/** 两机位 {eye,target,fov} 是否在容差内一致。 */
export function camerasMatch(left, right, tolerance = SNAPSHOT_CAMERA_TOLERANCE) {
    if (!left || typeof left !== 'object' || !right || typeof right !== 'object') return false;
    if (!valuesMatch(left.eye, right.eye, tolerance)) return false;
    if (!valuesMatch(left.target, right.target, tolerance)) return false;
    const fovLeft = Number(left.fov);
    const fovRight = Number(right.fov);
    if (!Number.isFinite(fovLeft) || !Number.isFinite(fovRight)) return false;
    return Math.abs(fovLeft - fovRight) <= tolerance;
}

/** 从 prompt.three_scene_code 提取最后 setCamera 机位；无调用返回 null。 */
export function codeCameraFromPrompt(prompt) {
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

/**
 * 分镜的空间参考图是否「新鲜」：已存在快照，且其机位与当前代码机位一致。
 * 代码无 setCamera 调用（无法比对）时，有快照即视为新鲜（与后端口径一致）。
 */
export function snapshotFresh(prompt) {
    const snapshot = prompt && typeof prompt.spatial_reference_image === 'object'
        ? prompt.spatial_reference_image : null;
    if (!snapshot || !String(snapshot.url || '').trim()) return false;
    const codeCamera = codeCameraFromPrompt(prompt);
    if (!codeCamera) return true;
    return camerasMatch(snapshot.camera, codeCamera);
}

// ============ 渲染与保存 ============

/**
 * 用重放上下文按机位渲染快照（dataURL, JPEG）。
 * root 会被临时挂到离屏场景，渲染后还原到原父节点（弹窗会话复用时无感）。
 */
export function renderSpatialSnapshotImage(THREE, replayCtx, cameraInfo, aspect) {
    if (!THREE || !replayCtx || !replayCtx.root) {
        throw new Error('缺少 3D 重放上下文，无法渲染空间参考图');
    }
    const ar = Number(aspect) > 0 ? Number(aspect) : 16 / 9;
    const long = SNAPSHOT_LONG_EDGE;
    const width = ar >= 1 ? long : Math.round(long * ar);
    const height = ar >= 1 ? Math.round(long / ar) : long;

    const renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        preserveDrawingBuffer: true,
    });
    let dataUrl = '';
    const previousParent = replayCtx.root.parent;
    try {
        renderer.setPixelRatio(1);
        renderer.setSize(width, height, false);

        const scene = new THREE.Scene();
        scene.background = new THREE.Color(0x101826);
        scene.add(new THREE.HemisphereLight(0xffffff, 0xdfe6ef, 0.95));
        const dir = new THREE.DirectionalLight(0xffffff, 0.55);
        dir.position.set(4, 8, 3);
        scene.add(dir);
        const rim = new THREE.DirectionalLight(0xd6e2ff, 0.5);
        rim.position.set(-4, 6, -6);
        scene.add(rim);
        scene.add(replayCtx.root);

        const camera = replayCtx.shotCamera;
        if (cameraInfo) {
            const cam = normalizeCamera(cameraInfo);
            camera.fov = cam.fov;
            camera.position.set(cam.eye.x, cam.eye.y, cam.eye.z);
            camera.lookAt(cam.target.x, cam.target.y, cam.target.z);
        }
        camera.aspect = width / height;
        camera.updateProjectionMatrix();

        renderer.render(scene, camera);
        dataUrl = renderer.domElement.toDataURL('image/jpeg', 0.92);
        scene.remove(replayCtx.root);
    } finally {
        // three.js add() 会把 root 从原父节点摘除；渲染完还原原挂载关系
        if (previousParent && replayCtx.root.parent !== previousParent) {
            previousParent.add(replayCtx.root);
        }
        renderer.dispose();
        try { renderer.forceContextLoss(); } catch (_) { /* 上下文可能已释放 */ }
    }
    if (!dataUrl || !dataUrl.startsWith('data:image')) {
        throw new Error('空间参考图渲染结果为空');
    }
    return dataUrl;
}

function dataUrlToBlob(dataUrl) {
    const [meta, body] = String(dataUrl).split(',');
    const mime = /data:(image\/[a-z]+);/.exec(meta || '')?.[1] || 'image/jpeg';
    const binary = atob(body || '');
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new Blob([bytes], { type: mime });
}

/**
 * 上传快照并写回 prompt_json.spatial_reference_image。
 * camera 为快照渲染时的机位（保鲜比对真源）。
 */
export async function saveSpatialSnapshot(sceneId, dataUrl, camera) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    if (!scene || !scene._fullPrompt || typeof scene._fullPrompt !== 'object') {
        throw new Error('分镜数据缺失，无法保存空间参考图');
    }
    const blob = dataUrlToBlob(dataUrl);
    const file = new File([blob], `spatial_ref_${sceneId}.jpg`, { type: 'image/jpeg' });
    const uploaded = await uploadReferenceImage(file);
    if (!uploaded || uploaded.success === false || !uploaded.url) {
        throw new Error((uploaded && uploaded.error) || '空间参考图上传失败');
    }
    const payload = {
        ...scene._fullPrompt,
        spatial_reference_image: {
            url: uploaded.url,
            camera: normalizeCamera(camera),
            generated_at: new Date().toISOString(),
        },
    };
    await updateScenePrompt(sceneId, payload);
    scene._fullPrompt = payload;
    return uploaded.url;
}

/**
 * 为单个分镜生成空间参考图（完整链路：重放 → 渲染 → 上传 → 落库）。
 * options.force=true 跳过保鲜检查（弹窗按钮显式重渲）；
 * 可注入 previews/THREE 复用弹窗会话已有数据，避免重复拉取/重放。
 * 返回 {status:'generated'|'skipped', reason?, url?}；失败抛错。
 */
export async function generateSpatialSnapshotForScene(sceneId, {
    force = false,
    previews = null,
    THREE = null,
} = {}) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
        return { status: 'skipped', reason: 'no_code' };
    }
    if (!force && snapshotFresh(prompt)) {
        return { status: 'skipped', reason: 'fresh' };
    }
    if (!state.storyboardId) {
        return { status: 'skipped', reason: 'no_storyboard' };
    }
    const list = previews || await fetchSpatialPreviews(state.storyboardId);
    const index = list.findIndex((item) => item.scene_id === sceneId);
    if (index < 0 || !isCodePreview(list[index])) {
        return { status: 'skipped', reason: 'no_preview' };
    }
    const engine = THREE || await loadThree();
    // GLB 人偶模板预载（与 3D 预览同款形象；失败自动回退程序化人偶）
    await ensureMannequinTemplate();
    const { ctx } = replayToIndex(engine, list, index, list.actorColors || undefined);
    // GLB 房间环境异步加载（loadEnv 挂 envPending）：不等就渲染=缺房间空帧
    await awaitEnvGroups(ctx);
    const cameraInfo = normalizeCamera(ctx.cameraInfo);
    const dataUrl = renderSpatialSnapshotImage(engine, ctx, cameraInfo, previewAspect());
    const url = await saveSpatialSnapshot(sceneId, dataUrl, cameraInfo);
    return { status: 'generated', url, camera: cameraInfo };
}

/**
 * 批量保鲜：为携带 3D 空间且快照缺失/过期的分镜逐镜生成空间参考图。
 * 逐镜 try/catch，单镜失败不阻断其余；返回统计，绝不抛错。
 */
export async function ensureSpatialSnapshots(sceneIds, { onProgress = null } = {}) {
    const stats = { generated: 0, skipped: 0, failed: 0, total: 0 };
    const targets = [];
    for (const sceneId of sceneIds || []) {
        const scene = state.scenes.find((item) => item.id === sceneId);
        const prompt = scene && scene._fullPrompt;
        if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
            continue; // 无 3D 空间的分镜不参与（静默，不算 skipped）
        }
        if (snapshotFresh(prompt)) {
            stats.skipped += 1;
            continue;
        }
        targets.push(sceneId);
    }
    stats.total = targets.length;
    if (!targets.length) return stats;

    let previews = null;
    let engine = null;
    let index = 0;
    for (const sceneId of targets) {
        index += 1;
        try {
            if (!previews) previews = await fetchSpatialPreviews(state.storyboardId);
            if (!engine) engine = await loadThree();
            // GLB 人偶模板预载（失败回退程序化人偶，不阻断批量保鲜）
            await ensureMannequinTemplate();
            const result = await generateSpatialSnapshotForScene(sceneId, { previews, THREE: engine });
            if (result.status === 'generated') stats.generated += 1;
            else stats.skipped += 1;
        } catch (error) {
            stats.failed += 1;
            console.warn(`[spatial-snapshot] scene=${sceneId} 生成失败:`, error);
        }
        if (typeof onProgress === 'function') {
            try { onProgress(index, stats.total, sceneId); } catch (_) { /* 进度回调不阻断 */ }
        }
    }
    return stats;
}

/**
 * 生图前的静默保鲜入口：失败只 toast 汇总，不阻断生图提交。
 */
export async function ensureSpatialSnapshotsQuiet(sceneIds) {
    try {
        const stats = await ensureSpatialSnapshots(sceneIds);
        if (stats.failed) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_2c13e009b718", { value0: stats.failed }) : `3D 空间参考图 ${stats.failed} 张生成失败（已按无空间参考生成）`), 'error');
        }
        return stats;
    } catch (error) {
        console.warn('[spatial-snapshot] ensure 失败:', error);
        return { generated: 0, skipped: 0, failed: 0, total: 0 };
    }
}
