/**
 * 3D 机位视角截图 → 分镜生图构图参考图。
 *
 * 效果模式首帧按镜分流：scene 带 three_scene_code（3D 空间）的镜走单镜直出。
 * 每次生图前按当前预览重放并上传机位截图。服务端 generate_image 把它插到
 * 图片参考图首位（不进 scene_context，避免混进视频参考图）。
 *
 * 数据链：离屏 WebGL 重放 three_scene_code 链到本镜 → setCamera 渲染一帧 →
 * toDataURL → uploadReferenceImage 上传 → URL 写回 prompt_json.three_shot_ref_image；
 * 同次 replay 的实际人偶颜色写回 prompt_json.three_shot_actor_colors
 * （sceneToPromptPayload 保留全部原始字段，three_scene_code 不丢）。
 */
import {
    loadThree,
    fetchSpatialPreviews,
    replayToIndex,
    isCodePreview,
    previewAspect,
} from './spatial_3d_preview.js';
import { ensureMannequinTemplate } from './spatial_mannequin_glb.js';
import { awaitEnvGroups } from './spatial_env_glb.js';
import { uploadReferenceImage, updateScenePrompt } from './api.js';
import { normalizeCamera } from './spatial_camera_edit.js';
import { sceneToPromptPayload } from './adapters.js';
import { actorColorName } from './spatial_actor_palette.js';
import state from './state.js';

const CAPTURE_WIDTH = 720;
// 截图底色（renderer 关 alpha，避免透明底参考图）
const CLEAR_COLOR = 0xeef1f6;
// 截图渲染契约版本：渲染链路或身份元数据变化时上调。
// 无 ver（或 ver 过期）的旧截图下一次 ensure 一律重拍自愈存量错图。
export const CAPTURE_VER = 4;
// prompt_json.three_shot_actor_colors 的结构版本（与后端解析器契约一致）。
// 色板 ACTOR_PALETTE 一旦增删改，本版本与后端 THREE_SHOT_ACTOR_COLORS_VERSION 须同步 +1：
// 旧截图才会因版本不符重拍；只改色板不提版本，旧元数据这里仍判新鲜、后端却因
// 色名/色值不在色板内拒收，颜色身份行会被静默省略。
export const ACTOR_COLORS_VER = 1;
// 构图俯瞰参数（米）：水平后退距离与相机高度（须高于常见体块高度，防穿模）
const COMPOSITION_BACK_DISTANCE = 3.5;
const COMPOSITION_HEIGHT = 4.0;
const COMPOSITION_FOV = 55;

/** 递归移除名牌 Sprite（makeLabel 统一打 userData.isLabel）。 */
function removeLabelSprites(root) {
    for (const child of [...root.children]) {
        if (child.userData && child.userData.isLabel) {
            root.remove(child);
            continue;
        }
        removeLabelSprites(child);
    }
}

/**
 * 按本镜机位真实网格顶点测量每个角色的视锥可见性。
 *
 * 不再用固定人宽/肩宽猜「中心出画但身体可能入画」：普通网格直接用当前
 * 顶点，蒙皮人偶先经 r128 boneTransform 求当前姿态顶点，再投影到 NDC。
 * 任一顶点进入视锥即视为画面内；返回 {角色名: boolean}。
 */
export function measureShotActorVisibility(THREE, replayCtx) {
    const result = {};
    const actors = replayCtx?.actors || {};
    const camera = replayCtx?.shotCamera;
    if (!THREE || !camera) return result;
    replayCtx.root?.updateMatrixWorld?.(true);
    camera.updateMatrixWorld?.(true);
    const viewMatrix = camera.matrixWorldInverse;
    const projectionMatrix = camera.projectionMatrix;
    if (!viewMatrix || !projectionMatrix) return result;

    const vertexVisible = (vertex, matrixWorld) => {
        const viewPoint = vertex.clone().applyMatrix4(matrixWorld).applyMatrix4(viewMatrix);
        if (!(viewPoint.z < 0)) return false;
        const ndc = viewPoint.clone().applyMatrix4(projectionMatrix);
        return Math.abs(ndc.x) <= 1 && Math.abs(ndc.y) <= 1 && Math.abs(ndc.z) <= 1;
    };

    for (const [name, actorGroup] of Object.entries(actors)) {
        let visible = false;
        const walk = (node) => {
            if (!node || visible || node.visible === false) return;
            const position = node.geometry?.attributes?.position;
            if ((node.isMesh || node.isSkinnedMesh) && position && node.matrixWorld) {
                node.updateMatrixWorld?.(true);
                const vertex = new THREE.Vector3();
                for (let index = 0; index < position.count; index++) {
                    vertex.fromBufferAttribute(position, index);
                    if (node.isSkinnedMesh && typeof node.boneTransform === 'function') {
                        node.boneTransform(index, vertex);
                    }
                    if (vertexVisible(vertex, node.matrixWorld)) {
                        visible = true;
                        break;
                    }
                }
            }
            for (const child of node.children || []) walk(child);
        };
        walk(actorGroup);
        result[name] = visible;
    }
    return result;
}

/**
 * 保存本次重放实际使用的人偶颜色，而非在后端重新推测色号。
 * 返回 {version, actors: {角色名: {hex, colorName}}}；空角色镜保留空 actors。
 */
export function buildShotActorColorMetadata(replayCtx) {
    const actors = {};
    for (const [name, group] of Object.entries(replayCtx?.actors || {})) {
        const hex = Number(group?.userData?.actorColor);
        const colorName = actorColorName(hex);
        if (!Number.isInteger(hex) || hex < 0 || hex > 0xffffff || !colorName) continue;
        actors[name] = { hex, colorName };
    }
    return { version: ACTOR_COLORS_VER, actors };
}

function hasShotActorColorMetadata(prompt) {
    const metadata = prompt.three_shot_actor_colors;
    return Boolean(
        metadata
        && metadata.version === ACTOR_COLORS_VER
        && metadata.actors
        && typeof metadata.actors === 'object'
        && !Array.isArray(metadata.actors)
    );
}

function dataUrlToFile(dataUrl, filename) {
    const [head, body] = String(dataUrl).split(',');
    const mime = (head.match(/data:([^;]+)/) || [])[1] || 'image/png';
    const bin = atob(body);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new File([bytes], filename, { type: mime });
}

/** 离屏渲染本镜 setCamera 机位视角，返回截图与真实角色视锥可见性。 */
export async function captureShotRef(scene) {
    const code = String(scene?._fullPrompt?.three_scene_code || '').trim();
    if (!code) return null;
    const THREE = await loadThree();
    // GLB 人偶模板预载（与预览弹窗同款形象；失败自动回退程序化人偶）
    try {
        await ensureMannequinTemplate();
    } catch (error) {
        console.warn('[three-shot] GLB 人偶模板预载失败，回退程序化人偶:', error);
    }
    const previews = await fetchSpatialPreviews(state.storyboardId);
    const index = previews.findIndex(p => String(p.scene_id) === String(scene.id));
    if (index < 0 || !isCodePreview(previews[index])) return null;

    const width = CAPTURE_WIDTH;
    const aspect = previewAspect() > 0 ? previewAspect() : 16 / 9;
    const height = Math.round(width / aspect) || Math.round(width * 16 / 9);
    const renderer = new THREE.WebGLRenderer({
        antialias: true,
        preserveDrawingBuffer: true,
    });
    try {
        renderer.setSize(width, height, false);
        renderer.setClearColor(CLEAR_COLOR, 1);
        // 道具外形来自 makeProp 的 build，不把参考图贴进场景。
        const { ctx } = replayToIndex(THREE, previews, index);
        // GLB 房间环境是异步加载（loadEnv 挂 envPending）：不等就渲染=缺房间空帧
        await awaitEnvGroups(ctx);
        // 名牌（人偶名/道具名 Sprite，userData.isLabel）是编辑辅助 UI，
        // 大字入参考图会污染生图（模型可能把文字/构图重心带偏），全部移除。
        removeLabelSprites(ctx.root);
        // ctx 只有 root（THREE.Group）：自建 Scene 挂载世界对象 + 灯光
        // （灯光配置与 3D 预览弹窗一致：Hemisphere + 主光 + 轮廓光）
        const scene = new THREE.Scene();
        scene.add(ctx.root);
        scene.add(new THREE.HemisphereLight(0xffffff, 0xdfe6ef, 0.95));
        const dir = new THREE.DirectionalLight(0xffffff, 0.55);
        dir.position.set(4, 8, 3);
        scene.add(dir);
        const rim = new THREE.DirectionalLight(0xd6e2ff, 0.5);
        rim.position.set(-4, 6, -6);
        scene.add(rim);
        // 画幅与截图分辨率一致，避免机位画面变形
        ctx.shotCamera.aspect = width / height;
        ctx.shotCamera.updateProjectionMatrix();
        // 与截图同机位同画幅的真实网格可见性：供构图指令排除实际出画角色。
        let actorVisibility = null;
        try {
            actorVisibility = measureShotActorVisibility(THREE, ctx);
        } catch (error) {
            console.warn('[three-shot] 角色视锥可见性测量失败，按坐标投影兜底:', error);
        }
        // 构图参考用「真机位视角」：3D 摆位图上人偶是静态站姿、道具是抽象球，
        // 但机位视角传达了两项生图需要的关键信号——景别（主体占幅）与拍摄角度，
        // 且 E1 实验已证明姿势/道具/画面内容由提示词文字主导（文字构图 9/9 正确）。
        // 名牌 Sprite（编辑辅助 UI）已在上方移除，避免大字污染参考图。
        // 注意：不做机位后退/俯瞰改写——实验（2026-11-03 轮4-6）证实俯瞰全景图
        // 会让模型丢失「画面主体」（2/3 出道具特写无人），真机位视角反而稳定。
        // render 与 toDataURL 同步执行（同帧内读 buffer，双保险）
        renderer.render(scene, ctx.shotCamera);
        return {
            dataUrl: renderer.domElement.toDataURL('image/png'),
            actorVisibility,
            actorColors: buildShotActorColorMetadata(ctx),
            camera: ctx.cameraInfo ? normalizeCamera(ctx.cameraInfo) : null,
            aspect: width / height,
            // 等待 GLB 环境超时：本帧缺房间，调用方不落 ver（下次 ensure 重拍自愈）
            envTimedOut: !!ctx.envAwaitTimedOut,
        };
    } finally {
        renderer.dispose();
        renderer.forceContextLoss?.();
    }
}

/** 离屏渲染本镜 setCamera 机位视角，返回 dataURL；无 3D 代码返回 null。 */
export async function captureShotRefDataUrl(scene) {
    const capture = await captureShotRef(scene);
    return capture?.dataUrl || null;
}

/** 3D 代码内容哈希：用于判断机位截图是否仍与当前代码一致（djb2，纯前端）。 */
export function hashThreeSceneCode(code) {
    const text = String(code || '');
    let hash = 5381;
    for (let i = 0; i < text.length; i++) {
        hash = ((hash << 5) + hash + text.charCodeAt(i)) >>> 0;
    }
    return `h${hash.toString(36)}`;
}

/**
 * 重拍判定（纯函数，供 vitest）：强制刷新 / 缺截图 / 代码 hash 过期 /
 * 渲染契约 ver 过期 / 缺角色颜色元数据时重拍。hash 一致但缺房间
 * （同步渲染空帧）或缺同次颜色映射的旧截图都不能继续当构图真源。
 */
export function shouldRecaptureShotRef(prompt, { refresh = false } = {}) {
    const p = prompt && typeof prompt === 'object' ? prompt : {};
    if (!String(p.three_scene_code || '').trim()) return false;
    if (refresh) return true;
    if (!String(p.three_shot_ref_image || '').trim()) return true;
    if (p.three_shot_ref_code_hash !== hashThreeSceneCode(p.three_scene_code)) return true;
    if (!hasShotActorColorMetadata(p)) return true;
    return p.three_shot_ref_capture_ver !== CAPTURE_VER;
}

/** 单镜 ensure：截图+上传+写回 prompt_json。refresh 或 3D 代码变化时重拍。 */
export async function ensureThreeShotRefImage(scene, { refresh = false } = {}) {
    if (!scene || !scene.id) return false;
    const prompt = scene._fullPrompt && typeof scene._fullPrompt === 'object' ? scene._fullPrompt : {};
    const code = String(prompt.three_scene_code || '');
    if (!code.trim()) return false;      // 无 3D：不需要
    const codeHash = hashThreeSceneCode(code);
    // 重拍判定统一走 shouldRecaptureShotRef：缺图 / hash 或 ver 过期 / 缺颜色
    // 映射都重拍；截图、hash、ver 与同次颜色元数据全部新鲜才复用。
    if (!shouldRecaptureShotRef(prompt, { refresh })) return false;
    const capture = await captureShotRef(scene);
    if (!capture?.dataUrl) return false;
    const upload = await uploadReferenceImage(
        dataUrlToFile(capture.dataUrl, `three_shot_${scene.id}.png`),
    );
    if (!upload || !upload.success || !upload.url) {
        throw new Error(upload?.error || '3D 构图参考图上传失败');
    }
    const visibility = capture.actorVisibility
        && capture.camera
        && Object.keys(capture.actorVisibility).length
        ? {
            camera: capture.camera,
            aspect: capture.aspect,
            actors: capture.actorVisibility,
        }
        : null;
    const writeShotFields = (target) => {
        target.three_shot_ref_image = upload.url;
        target.three_shot_ref_code_hash = codeHash;
        // 等 GLB 环境超时拍出的帧缺房间：不落 ver，下一次 ensure 重拍自愈
        if (capture.envTimedOut) delete target.three_shot_ref_capture_ver;
        else target.three_shot_ref_capture_ver = CAPTURE_VER;
        if (visibility) target.three_shot_actor_visibility = visibility;
        else delete target.three_shot_actor_visibility;
        target.three_shot_actor_colors = capture.actorColors;
    };
    // sceneToPromptPayload 保留原始 prompt_json 全部字段（three_scene_code 等）
    const payload = sceneToPromptPayload(scene);
    writeShotFields(payload);
    const resp = await updateScenePrompt(scene.id, payload);
    if (resp && resp.success === false) {
        throw new Error(resp.error || '3D 构图参考图保存失败');
    }
    writeShotFields(prompt);
    if (scene.raw && scene.raw.prompt_json) {
        const rawPrompt = typeof scene.raw.prompt_json === 'string'
            ? JSON.parse(scene.raw.prompt_json)
            : { ...scene.raw.prompt_json };
        writeShotFields(rawPrompt);
        scene.raw.prompt_json = rawPrompt;
    }
    return true;
}

/** 批量 ensure。refresh 时每镜都重拍，单个失败不阻断（打日志继续）。
 * options.onProgress(done, total)：每完成一镜回调一次（含失败镜），供调用方展示进度。 */
export async function ensureThreeShotRefImages(scenes, { refresh = false, onProgress = null } = {}) {
    const targets = (scenes || []).filter(scene => (
        shouldRecaptureShotRef(scene?._fullPrompt || {}, { refresh })
    ));
    if (!targets.length) return 0;
    let done = 0;
    for (const scene of targets) {
        try {
            if (await ensureThreeShotRefImage(scene, { refresh })) done++;
        } catch (error) {
            console.warn('[three-shot] 截图生成失败 scene=%s:', scene.id, error);
        }
        if (typeof onProgress === 'function') {
            try { onProgress(done, targets.length); } catch (_) { /* 进度回调不阻断 */ }
        }
    }
    return done;
}
