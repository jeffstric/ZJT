/**
 * 分镜 3D 空间布局预览（three.js）。
 *
 * 空间表达载体是 LLM 直出的 three.js 场景代码（每镜 three_scene_code）：
 * - 空间序列首镜以 startScene(...) 构建极简空间（场景体块 + 角色站位），
 *   空间关系保持的后续镜基于上一镜增量调整（moveActor 人物运动等），
 *   每镜必须 setCamera(...) 确定镜头位置；
 * - 本模块把序列内 startScene 到当前镜的代码按顺序在沙箱内重放执行，
 *   得到该镜的完整空间状态后渲染。切镜时主视图对准本镜 setCamera，
 *   看到的就是这一镜的构图；拖动或滚轮后才回到自由观察。右下角画中画
 *   仍是本镜机位。
 *   人偶使用工作流导演台同款 manny_mannequin.glb 蒙皮人台（UE5 Manny，
 *   CC-BY 4.0 © sketchpunk；加载与构建见 spatial_mannequin_glb.js，
 *   失败回退程序化人偶）；
 * - 场景序列首镜可用 loadEnv('场景名') 加载 Blender 建模的 GLB 真实房间
 *   环境替换 makeStage 体块（注册表与加载契约见 spatial_env_glb.js，
 *   失败记诊断不阻塞其余场景）；
 * - 机位可编辑（手动：主视图拖拽机位方块/对焦十字 + 侧栏滑杆/预设；
 *   对话：弹窗底部输入条走 /scene/{id}/camera-chat 单轮 LLM 参数提取）。
 *   所有修改统一经 rewriteSetCamera 写回本镜 three_scene_code 的 setCamera
 *   行并保存（three.js 代码是机位唯一真源，纯函数见 spatial_camera_edit.js）。
 *   prompt_json.three_scene_code_initial 是打开编辑前的初始代码，机位保存
 *   不覆盖它；「返回初始」把 three_scene_code 写回这份并重放；
 * - 存量分镜只有结构化 spatial_layout（旧 JSON 方案）时回退确定性渲染，
 *   不开放机位编辑。同一故事板另有分镜带代码而本镜没有的（拆分漏写），在
 *   分镜卡与弹窗里明确标出「缺 3D 空间代码」，不让示意图被当成真实 3D 空间
 *   （见 isMissingThreeSceneCode / markMissingThreeCode）。
 *
 * 代码在 Function 作用域沙箱内执行：只注入 THREE / scene / camera /
 * actors / props / stage 与构建 helper，不暴露 window/document。
 * three.min.js（r128 UMD）懒加载；弹窗 DOM 自管理，关闭时完整 dispose。
 */
import state, { resolveSelectedLlmModel, isSpatialGenerationAvailable } from './state.js';
import { getSpatialPreviews, regenerateThreeScene, threeSceneChat, updateScenePrompt } from './api.js';
import { showToast, t as i18nT } from './utils.js';
import { applyEntityMovesToCode } from './three_scene_code_edit.js';
import { createCompassOverlay } from './three_compass_overlay.js';
import {
    CAMERA_LIMITS,
    CAMERA_PRESETS,
    applyCameraPreset,
    aspectFromRatio,
    cameraSeesActors,
    clampCamera,
    ensureThreeSceneCodeInitial,
    normalizeCamera,
    prevShotCamera,
    rewriteSetCamera,
    sameSetCamera,
} from './spatial_camera_edit.js';
import { ensureMannequinTemplate, getReadyMannequinTemplate, buildGlbMannequin } from './spatial_mannequin_glb.js';
import {
    ACTOR_PALETTE,
    actorColorCss,
    actorColorName,
    pickFallbackColor,
} from './spatial_actor_palette.js';
// [shot-conformity] 独立模块挂点：「审查成图」按钮、结论面板、机位保存后对账
import { mountShotConformityPanel, reviewShotConformity, syncShotConformity } from './shot_conformity.js';
import { ENV_GLB_REGISTRY, resolveEnvUrl, ensureEnvGlbLoader, loadEnvGLB, compassFromWallCenters } from './spatial_env_glb.js';

// 转义统一收敛到 web/js/escape.js（window.escapeHtml，经典 script 先于本 module 执行）
const escapeHtml = (typeof window !== 'undefined' && typeof window.escapeHtml === 'function')
    ? window.escapeHtml
    : ((text) => String(text == null ? '' : text)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;'));

// ============ 常量 ============

const THREE_SRC = `/assets/vendor/three.min.js${window.__STATIC_VERSION ? `?v=${window.__STATIC_VERSION}` : ''}`;
// 归一化坐标（约 [-1,1]）→ 展示米制（仅旧 JSON 渲染路径使用）
const SCALE = 3.0;
const COLORS = {
    primary: 0x4f8ef7,
    visible: 0x4f8ef7,
    partial: 0x4dc3e8,
    offscreen: 0x8d9aa8,
    occluded: 0xe8b34d,
    prop: 0x34c38f,
    anchor: 0xb57de8,
    camera: 0xf76f5e,
    prevCamera: 0x8b5cf6,
    stage: 0x9aa7b8,
};

// ============ 模块状态 ============

let threeLoading = null;       // Promise<THREE> 单例
let previewCache = null;       // { storyboardId, previews, actorColors, actorColorsHash }
let activePreview = null;      // 当前打开的预览会话（见 openSpatial3dPreview）
let openingPreview = false;    // 打开进行中（activePreview 赋值晚于多个 await，双击防重入用，见 openSpatial3dPreview）
let actorColorMap = null;      // Map<角色名, {hex, colorName}>（后端下发颜色表，见 applyActorColors）
let actorColorWarnings = [];   // 后端下发的配色告警（actor_color_warnings）

// ============ 数据获取 ============

/** 分镜自身是否带 three_scene_code（3D 空间代码：人物站位/走位 + 机位）。 */
export function hasThreeSceneCode(scene) {
    const prompt = scene && scene._fullPrompt;
    return !!(prompt && typeof prompt.three_scene_code === 'string' && prompt.three_scene_code.trim());
}

/** 分镜是否携带空间数据（three.js 代码或存量 spatial_layout，决定 3D 入口按钮）。 */
export function hasSpatialLayout(scene) {
    const prompt = scene && scene._fullPrompt;
    if (!prompt) return false;
    if (hasThreeSceneCode(scene)) {
        return true;
    }
    return !!(typeof prompt.spatial_layout === 'object' && prompt.spatial_layout);
}

/** 分镜是否「本应有 3D 空间代码却缺失」——界面上要明确标出的那种。
 *
 * 自身只有布局数据（spatial_layout）没有 three_scene_code，且同一故事板里另有分镜带
 * three_scene_code：后者说明这个故事板拆分时开了 3D 导演台，本镜缺代码是拆分漏写
 * （真机 2026-11-24 故事板 18 分镜 6/7/8：整段漏写，被强制采用发布；3D 预览静默
 * 退回旧布局示意图，界面上没有任何提示）。旧 JSON 方案时代的存量故事板、关闭 3D
 * 导演台拆分的故事板全板都没有代码，不属于缺失，不标。
 */
export function isMissingThreeSceneCode(scene, scenes) {
    if (!scene || hasThreeSceneCode(scene)) return false;
    if (!hasSpatialLayout(scene)) return false;
    return (scenes || []).some(hasThreeSceneCode);
}

/** 给预览列表的每一镜标上 missing_three_code（isMissingThreeSceneCode 的预览版，就地写入）。
 *
 * 接口只返回携带空间数据的镜，所以「不是代码方案」等价于「只有布局数据」。
 */
export function markMissingThreeCode(previews) {
    const list = Array.isArray(previews) ? previews : [];
    const anyCode = list.some((item) => isCodePreview(item));
    for (const item of list) {
        if (item && typeof item === 'object') {
            item.missing_three_code = anyCode && !isCodePreview(item);
        }
    }
    return previews;
}

/** 缓存的 previews 是否还匹配当前分镜列表。
 *
 * 重新拆分后分镜 id 全变（storyboardId 不变），旧缓存里找不到任何新镜 id
 * ——真机案例：用户看分镜 3/4/5 的 3D 空间「一样」，实为全部静默回退到
 * 旧缓存的第一条。按「缓存与当前分镜的 id 交集为空」判定缓存过期。
 */
function i18nUnavailableHint() {
    return i18nT('msg_spatial_capability_unavailable', '3D 空间生成能力不可用（商业版功能）');
}

/**
 * 对话条「对话模型」下拉的选项 HTML（纯函数，便于测试）。
 *
 * 分组口径与工具栏「模型配置」弹窗一致（render.js renderLlmOptionsHtml）：
 * 推荐（性价比/效果）→ 家族 → 换供应商；window.ModelCatalog 缺失时退化为平铺。
 * 模型名/供应商名来自服务端，一律 escapeHtml（AGENTS.md 前端安全红线）。
 */
export function chatModelOptionsHtml(models, selected, catalog) {
    const list = Array.isArray(models) ? models : [];
    if (!list.length) {
        return `<option value="">${escapeHtml(i18nT('msg_no_dialogue_models', '暂无对话模型'))}</option>`;
    }
    const isSelected = (model) => {
        if (!selected) return false;
        const val = model.model || model.name || model.id || '';
        const modelId = model.model_id || model.id || '';
        const vendorId = model.vendor_id || '';
        if (typeof selected === 'object') {
            const selectedModelId = selected.model_id || selected.id || '';
            const selectedVendorId = selected.vendor_id || selected.vendorId || '';
            if (selectedModelId || selectedVendorId) {
                return String(selectedModelId) === String(modelId)
                    && String(selectedVendorId || vendorId) === String(vendorId);
            }
            return String(selected.model || selected.name || '') === String(val);
        }
        return String(selected) === String(val);
    };
    let html = '';
    const writeOption = (model, labelOverride) => {
        const val = model.model || model.name || model.id || '';
        const label = labelOverride || model.name || model.model || val;
        const modelId = model.model_id || model.id || '';
        const vendorId = model.vendor_id || '';
        const vendorName = model.vendor_name || '';
        html += `<option value="${escapeHtml(val)}" data-model-id="${escapeHtml(String(modelId))}"`
            + ` data-vendor-id="${escapeHtml(String(vendorId))}"`
            + ` data-vendor-name="${escapeHtml(String(vendorName))}"`
            + `${isSelected(model) ? ' selected' : ''}>${escapeHtml(label)}</option>`;
    };

    const catalogApi = typeof window !== 'undefined' ? window.ModelCatalog : null;
    const collapsed = catalogApi ? catalogApi.collapseLlmModels(list, 'llm.chat', catalog) : [];
    if (!collapsed.length) {
        list.forEach((model) => writeOption(model));
        return html;
    }
    const featured = collapsed.filter((item) => item.track === 'value' || item.track === 'quality');
    if (featured.length) {
        html += `<optgroup label="${escapeHtml(i18nT('optgroup_recommended', '推荐'))}">`;
        featured.forEach((item) => {
            const badge = item.track === 'value'
                ? i18nT('badge_value', '性价比')
                : i18nT('badge_quality', '效果');
            writeOption(item.defaultRoute || item.routes[0], `${item.name}（${badge}）`);
        });
        html += '</optgroup>';
    }
    const families = {};
    collapsed.forEach((item) => {
        if (item.track === 'value' || item.track === 'quality') return;
        const family = item.family || i18nT('label_other', '其它');
        if (!families[family]) families[family] = [];
        families[family].push(item);
    });
    Object.keys(families).forEach((family) => {
        html += `<optgroup label="${escapeHtml(family)}">`;
        families[family].forEach((item) => writeOption(item.defaultRoute || item.routes[0]));
        html += '</optgroup>';
    });
    const extras = [];
    collapsed.forEach((item) => {
        const def = item.defaultRoute;
        (item.routes || []).forEach((route) => {
            if (!def) return;
            if (String(route.vendor_id) === String(def.vendor_id)
                && String(route.model_id || route.id) === String(def.model_id || def.id)) return;
            extras.push(route);
        });
    });
    if (extras.length) {
        html += `<optgroup label="${escapeHtml(i18nT('optgroup_switch_vendor', '换供应商'))}">`;
        extras.forEach((route) => writeOption(route, `${route.name || route.model}（${route.vendor_name}）`));
        html += '</optgroup>';
    }
    return html;
}

function cacheMatchesCurrentScenes(previews) {
    const scenes = (state && state.scenes) || [];
    if (!scenes.length || !previews.length) return true;  // 无可判依据，视为有效
    const previewIds = new Set(previews.map((p) => String(p && p.scene_id)));
    return scenes.some((scene) => previewIds.has(String(scene && scene.id)));
}

export async function fetchSpatialPreviews(storyboardId, { forceRefresh = false } = {}) {
    const cachedValid = previewCache
        && String(previewCache.storyboardId) === String(storyboardId)
        && cacheMatchesCurrentScenes(previewCache.previews);
    if (cachedValid && !forceRefresh) {
        return previewCache.previews;
    }
    let result;
    try {
        // 走 api.js 统一认证（authHeaders：X-User-Id + Bearer token），
        // 直连 fetch 不带头会被 require_permission 拒 400/401
        result = await getSpatialPreviews(storyboardId);
    } catch (error) {
        if (error && error.status === 403) {
            throw new Error(error.message || '3D 空间预览为商业版效果模式专属功能');
        }
        throw error;
    }
    const previews = (result && result.previews) || [];
    if (!Array.isArray(previews)) {
        throw new Error('获取空间预览数据失败');
    }
    fillPreviewSceneDesc(previews);
    markMissingThreeCode(previews);
    const { actorColors, actorColorsHash } = applyActorColors(previews, result);
    previewCache = { storyboardId: String(storyboardId), previews, actorColors, actorColorsHash };
    return previews;
}

/**
 * 把后端下发的 actor_colors（或已构造的 Map）归一化为
 * Map<角色名, {hex, colorName}>。只收合法 0xRRGGBB 整数色值；
 * 明确传入空对象/空 Map 时返回空 Map，缺失/非法输入返回 null。
 */
function normalizeActorColorEntry(raw) {
    const rawHex = (raw && typeof raw === 'object') ? raw.hex : raw;
    if (rawHex == null || rawHex === '' || typeof rawHex === 'boolean') return null;
    const hex = Number(rawHex);
    if (!Number.isInteger(hex) || hex < 0 || hex > 0xffffff) return null;
    const colorName = (raw && typeof raw === 'object' && typeof raw.colorName === 'string' && raw.colorName)
        ? raw.colorName
        : actorColorName(hex);
    return { hex, colorName };
}

function toActorColorMap(source) {
    if (source instanceof Map) {
        const map = new Map();
        for (const [name, raw] of source) {
            const entry = normalizeActorColorEntry(raw);
            if (entry) map.set(String(name), entry);
        }
        return map;
    }
    if (!source || typeof source !== 'object' || Array.isArray(source)) return null;
    const map = new Map();
    for (const [name, raw] of Object.entries(source)) {
        const entry = normalizeActorColorEntry(raw);
        if (entry) map.set(String(name), entry);
    }
    return map;
}

/**
 * 消费后端统一下发的角色配色表（services/storyboard_spatial/actor_palette.py）：
 * 更新模块级映射与配色告警，并把 actorColors / actorColorsHash 以**不可枚举**
 * 属性挂在返回的 previews 数组上（不影响 toEqual / 展开 / JSON 序列化），
 * 让跨 await 持有该数组的重放方直接携带本故事板颜色表。
 */
function applyActorColors(previews, result) {
    const mapOrNull = toActorColorMap(result?.actor_colors);
    actorColorMap = mapOrNull;
    actorColorWarnings = Array.isArray(result?.actor_color_warnings) ? result.actor_color_warnings : [];
    const actorColorsHash = typeof result?.actor_colors_hash === 'string' ? result.actor_colors_hash : '';
    if (Array.isArray(previews)) {
        Object.defineProperty(previews, 'actorColors', {
            value: mapOrNull,
            enumerable: false,
            configurable: true,
            writable: true,
        });
        Object.defineProperty(previews, 'actorColorsHash', {
            value: actorColorsHash,
            enumerable: false,
            configurable: true,
            writable: true,
        });
    }
    return { actorColors: mapOrNull, actorColorsHash };
}

/** 接口没带 scene_desc 时，用当前故事板里该镜的画面描述补上。预览不从这段文字猜握持或机位。 */
function fillPreviewSceneDesc(previews) {
    const scenes = (state && state.scenes) || [];
    const byId = new Map(scenes.map((scene) => [String(scene && scene.id), scene]));
    for (const preview of previews) {
        if (!preview || preview.scene_desc) continue;
        const scene = byId.get(String(preview.scene_id));
        if (!scene) continue;
        const prompt = scene.promptJson || {};
        const full = scene._fullPrompt || {};
        const info = scene.sceneInfo || {};
        const text = prompt.scene_desc || full.scene_desc || info.sceneDesc || '';
        if (text) preview.scene_desc = String(text);
    }
}

/** 前端手动更新过 spatial 数据后可调用，使下次打开重新拉取。 */
export function invalidateSpatialPreviewCache() {
    previewCache = null;
    actorColorMap = null;
    actorColorWarnings = [];
}

// ============ three.js 懒加载 ============

export function loadThree() {
    if (threeLoading) return threeLoading;
    threeLoading = new Promise((resolve, reject) => {
        if (window.THREE) {
            resolve(window.THREE);
            return;
        }
        const script = document.createElement('script');
        script.src = THREE_SRC;
        script.onload = () => {
            if (window.THREE) resolve(window.THREE);
            else reject(new Error('3D 引擎加载异常'));
        };
        script.onerror = () => {
            threeLoading = null;
            reject(new Error('3D 引擎加载失败，请刷新页面重试'));
        };
        document.head.appendChild(script);
    });
    return threeLoading;
}

// ============ 公共构件（Canvas 纹理标签 / 旧 JSON 路径复用） ============

/** Canvas 文字标签（Sprite）。文字绘制在 canvas 纹理上，不经 innerHTML。 */
/** 道具外形只认模型写出的 shape，不按名字猜。缺省或无法识别时退回圆球。 */
const PROP_SHAPES = new Set(['sphere', 'rod', 'box']);

function normalizePropShape(shape) {
    const key = String(shape || '').trim().toLowerCase();
    return PROP_SHAPES.has(key) ? key : '';
}

function normalizePropDir(dir) {
    const key = String(dir || 'y').trim().toLowerCase();
    return key === 'x' || key === 'z' ? key : 'y';
}

/** 细柱默认沿 Y。dir x/z 把它放倒，尺寸仍由渲染器固定。仅用于没有 build 的旧代码。 */
function applyRodDir(mesh, dir) {
    if (dir === 'x') mesh.rotation.z = Math.PI / 2;
    else if (dir === 'z') mesh.rotation.x = Math.PI / 2;
}

const PROP_BUILD_MAX = 0.8;
const PROP_BUILD_MIN = 0.02;

function disposeObjectTree(object) {
    object.traverse((node) => {
        if (node.geometry) node.geometry.dispose();
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const material of materials) {
            if (!material) continue;
            if (material.map) material.map.dispose();
            material.dispose();
        }
    });
}

/**
 * GLB 安全释放：人偶的 geometry 是模板共享（SkeletonUtils.clone 不复制），
 * 只释放每偶独立的材质；程序化人偶几何体每偶独立，照常释放。
 */
function disposeGlbSafe(object) {
    object.traverse((node) => {
        const isGlb = node.userData && node.userData.isGlbMannequin;
        if (node.geometry && !isGlb) node.geometry.dispose();
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const material of materials) {
            if (!material) continue;
            if (material.map) material.map.dispose();
            material.dispose();
        }
    });
}

/**
 * moveActor 换 pose 时的姿态切换：GLB 人偶的蹲/坐骨骼只在构建时烘入
 * （applyPose 对 GLB 跳过整体缩放，防止压扁真蹲骨骼），pose 从站变蹲时
 * 必须重建人偶才能切换骨骼姿态——真机案例（2026-11-18 故事板10 分镜5/6）：
 * 分镜1 makeActor 李卫国 pose:1（站姿骨骼），分镜4-6 moveActor pose:0.62，
 * 旧实现 applyPose 对 GLB 是 no-op，人偶全程站立，与描述「蹲在大堂中央」
 * 矛盾。程序化回退人偶靠 scale 近似已生效，无需重建。
 * 保留位置与朝向；手持道具在重放末尾 placeHeldProps 统一按 ctx.actors
 * 引用放到掌心，重建更新引用后自动跟随。重建后返回新对象（调用方把
 * ctx.actors[name] 指向它）。
 */
function rebuildActorOnBendChange(ctx, THREE, name, group, pose) {
    const kindNext = resolvePose(pose).kind;
    if (!group || !group.userData.isGlbMannequin) return group;
    // 站/蹲/坐任意两档互切都要重建（旧实现只比 bend，站↔坐不会重建）
    const kindApplied = group.userData.poseKind
        || (group.userData.bendApplied ? 'crouch' : 'stand');
    if (kindNext === kindApplied) return group;
    const color = Number(group.userData.actorColor) || ACTOR_PALETTE[0];
    const position = group.position.clone();
    const rotationY = group.rotation ? group.rotation.y : 0;
    ctx.root.remove(group);
    disposeGlbSafe(group);
    const rebuilt = buildPreviewMannequin(THREE, color, String(name), 0, pose);
    rebuilt.position.copy(position);
    rebuilt.rotation.y = rotationY;
    rebuilt.userData.bendApplied = kindNext === 'crouch';
    rebuilt.userData.poseKind = kindNext;
    rebuilt.userData.actorColor = color;
    ctx.root.add(rebuilt);
    ctx.actors[name] = rebuilt;
    return rebuilt;
}

/** 记下道具最长边，供尖端贴到另一件道具时量长度。没有 Box3 的测试桩跳过。 */
function rememberPropSpan(THREE, group) {
    if (!THREE || typeof THREE.Box3 !== 'function' || typeof group.updateMatrixWorld !== 'function') return;
    group.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(group);
    if (!box || (typeof box.isEmpty === 'function' && box.isEmpty())) return;
    const size = new THREE.Vector3();
    box.getSize(size);
    const span = Math.max(size.x, size.y, size.z);
    if (span > 0) group.userData.span = span;
}

/** 把 build 出来的网格收回到 holder 原点，并限制最大边长在 2cm～80cm。 */
function fitPropHolder(THREE, holder) {
    holder.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(holder);
    if (box.isEmpty()) return false;
    const center = new THREE.Vector3();
    box.getCenter(center);
    const localCenter = holder.worldToLocal(center.clone());
    for (const child of holder.children) child.position.sub(localCenter);
    holder.position.set(0, 0, 0);
    holder.rotation.set(0, 0, 0);
    holder.updateMatrixWorld(true);
    const fitted = new THREE.Box3().setFromObject(holder);
    const size = new THREE.Vector3();
    fitted.getSize(size);
    const maxDim = Math.max(size.x, size.y, size.z);
    if (!(maxDim > 0)) return false;
    if (maxDim > PROP_BUILD_MAX) holder.scale.multiplyScalar(PROP_BUILD_MAX / maxDim);
    else if (maxDim < PROP_BUILD_MIN) holder.scale.multiplyScalar(PROP_BUILD_MIN / maxDim);
    return true;
}

/** 道具占位网格。sphere 半径 0.16m；rod 半径 2cm、长 42cm；box 0.22×0.16×0.18m。 */
function createPropMarker(THREE, shape, color, opacity) {
    const transparent = opacity != null && opacity < 1;
    const material = new THREE.MeshLambertMaterial({
        color,
        transparent,
        opacity: transparent ? opacity : 1,
    });
    const key = normalizePropShape(shape) || 'sphere';
    let geometry;
    if (key === 'rod') geometry = new THREE.CylinderGeometry(0.02, 0.018, 0.42, 12);
    else if (key === 'box') geometry = new THREE.BoxGeometry(0.22, 0.16, 0.18);
    else geometry = new THREE.SphereGeometry(0.16, 18, 14);
    return new THREE.Mesh(geometry, material);
}

function makeLabel(THREE, text, { color = '#1f2937', bg = 'rgba(255,255,255,0.92)' } = {}) {
    const canvas = document.createElement('canvas');
    const fontSize = 44;
    const pad = 18;
    const ctx = canvas.getContext('2d');
    const font = `600 ${fontSize}px "PingFang SC", "Microsoft YaHei", sans-serif`;
    ctx.font = font;
    const textWidth = ctx.measureText(text).width;
    canvas.width = Math.ceil(textWidth) + pad * 2;
    canvas.height = Math.ceil(fontSize * 1.3);
    // canvas.width/height 赋值会重置 ctx 全部状态（含字体），绘制前必须重设
    ctx.font = font;
    ctx.fillStyle = bg;
    const radius = 16;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(0, 0, canvas.width, canvas.height, radius);
    else ctx.rect(0, 0, canvas.width, canvas.height);
    ctx.fill();
    ctx.fillStyle = color;
    ctx.textBaseline = 'middle';
    ctx.fillText(text, pad, canvas.height / 2);

    const texture = new THREE.CanvasTexture(canvas);
    texture.needsUpdate = true;
    const material = new THREE.SpriteMaterial({ map: texture, transparent: true });
    const sprite = new THREE.Sprite(material);
    const height = 0.42;
    sprite.scale.set(height * (canvas.width / canvas.height), height, 1);
    sprite.userData.isLabel = true;
    return sprite;
}

/** 对焦十字。中空圆环 + 十字，Sprite 自动面向观察相机（与导演台 makeFocusMarkerSprite 同形）。
 * 先画深色描边再画白线，材质色 0xfbbf24 只染白线，避免和橙色道具糊成一团。
 * depthTest 关闭，准星始终画在道具前面。 */
function makeFocusMarkerSprite(THREE) {
    const S = 128;
    const canvas = document.createElement('canvas');
    canvas.width = S;
    canvas.height = S;
    const ctx = canvas.getContext('2d');
    const arms = [
        [S / 2, S / 2 - 60, S / 2, S / 2 - 16],
        [S / 2, S / 2 + 16, S / 2, S / 2 + 60],
        [S / 2 - 60, S / 2, S / 2 - 16, S / 2],
        [S / 2 + 16, S / 2, S / 2 + 60, S / 2],
    ];
    const strokePath = (draw, width, color) => {
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.lineCap = 'round';
        ctx.beginPath();
        draw();
        ctx.stroke();
    };
    strokePath(() => ctx.arc(S / 2, S / 2, 40, 0, Math.PI * 2), 16, '#111827');
    arms.forEach((seg) => {
        strokePath(() => {
            ctx.moveTo(seg[0], seg[1]);
            ctx.lineTo(seg[2], seg[3]);
        }, 13, '#111827');
    });
    strokePath(() => ctx.arc(S / 2, S / 2, 40, 0, Math.PI * 2), 8, '#ffffff');
    arms.forEach((seg) => {
        strokePath(() => {
            ctx.moveTo(seg[0], seg[1]);
            ctx.lineTo(seg[2], seg[3]);
        }, 6, '#ffffff');
    });
    ctx.fillStyle = '#111827';
    ctx.beginPath();
    ctx.arc(S / 2, S / 2, 8, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#ffffff';
    ctx.beginPath();
    ctx.arc(S / 2, S / 2, 4.5, 0, Math.PI * 2);
    ctx.fill();

    const texture = new THREE.CanvasTexture(canvas);
    texture.needsUpdate = true;
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({
        map: texture,
        transparent: true,
        depthTest: false,
        color: 0xfbbf24,
    }));
    sprite.scale.set(0.28, 0.28, 1);
    sprite.renderOrder = 998;
    sprite.userData.isFocusMarker = true;
    sprite.userData.dragKind = 'focus';
    return sprite;
}

// ============ 代码重放沙箱（three_scene_code 方案核心） ============

/**
 * 预览人偶：优先导演台同款 GLB 蒙皮人台（spatial_mannequin_glb.js，
 * 模板需先经 ensureMannequinTemplate 预载），未就绪/构建失败回退
 * 程序化人偶。两者同为静态站姿、面向 +Z（facing 度）、脚底 y=0。
 */
function buildPreviewMannequin(THREE, color, name, facing, pose) {
    const template = getReadyMannequinTemplate();
    if (template) {
        try {
            // 归一为 GLB 构建器认识的姿态名：''=站 / crouch=蹲 / sit=坐
            const kind = resolvePose(pose).kind;
            return buildGlbMannequin(template, {
                color,
                name,
                facing,
                pose: kind === 'stand' ? '' : kind,
                makeLabel: (text) => makeLabel(THREE, text),
            });
        } catch (error) {
            console.warn('[spatial3d] GLB 人偶构建失败，回退程序化人偶:', error);
        }
    }
    return buildMannequin(THREE, color, name, facing);
}


/** LibTV 风格人偶（程序化回退版，GLB 人台不可用时使用）：胶囊四肢 + 球形关节接缝 +
 * 蛋形无脸头 + 面甲深色带指示朝向。root 在脚底，身高约 1.55m。
 * 纯静态站姿（预览不做姿态编辑），几何体每偶独立，随预览 dispose。
 */
function buildMannequin(THREE, color, name, facing) {
    const mat = new THREE.MeshStandardMaterial({ color, roughness: 0.5, metalness: 0.0 });
    const seamMat = new THREE.MeshStandardMaterial({
        color: new THREE.Color(color).multiplyScalar(0.78), roughness: 0.55, metalness: 0.0,
    });
    const darkMat = new THREE.MeshStandardMaterial({ color: 0x11151d, roughness: 0.5, metalness: 0.0 });
    const group = new THREE.Group();
    const body = new THREE.Group();
    group.add(body);
    const sphere = new THREE.SphereGeometry(1, 20, 16);

    const ellip = (rx, ry, rz, m2) => {
        const mesh = new THREE.Mesh(sphere, m2 || mat);
        mesh.scale.set(rx, ry, rz);
        body.add(mesh);
        return mesh;
    };
    const seg = (rTop, rBottom, h, y) => {
        const mesh = new THREE.Mesh(new THREE.CylinderGeometry(rTop, rBottom, h, 14), mat);
        mesh.position.y = y;
        body.add(mesh);
        return mesh;
    };
    const ballAt = (r, x, y, z) => {
        const mesh = new THREE.Mesh(sphere, seamMat);
        mesh.scale.set(r, r, r);
        mesh.position.set(x, y, z);
        body.add(mesh);
        return mesh;
    };

    // 腿：未来感靴（厚底+鞋带孔）→ 小腿 → 膝（咬合环+髌骨板）→ 大腿 → 髋（咬合环）
    for (const s of [1, -1]) {
        const sole = ellip(0.056, 0.015, 0.100, seamMat);
        sole.position.set(s * 0.082, 0.014, 0.02);
        const upper = ellip(0.049, 0.019, 0.060);
        upper.position.set(s * 0.082, 0.042, 0.033);
        const heelCap = ellip(0.044, 0.015, 0.037);
        heelCap.position.set(s * 0.082, 0.030, -0.032);
        for (let li = 0; li < 3; li++) {
            const lace = new THREE.Mesh(sphere, darkMat);
            lace.scale.set(0.0035, 0.0035, 0.0035);
            lace.position.set(s * 0.082, 0.062 + li * 0.016, 0.042 - li * 0.013);
            body.add(lace);
        }
        seg(0.040, 0.046, 0.36, 0.24);
        ballAt(0.050, s * 0.082, 0.43, 0);
        const kneeRing = new THREE.Mesh(new THREE.TorusGeometry(0.046, 0.008, 8, 18), seamMat);
        kneeRing.rotation.x = Math.PI / 2;
        kneeRing.position.set(s * 0.082, 0.43, 0);
        body.add(kneeRing);
        const kneeCap = ellip(0.030, 0.034, 0.015, seamMat);
        kneeCap.position.set(s * 0.082, 0.415, 0.042);
        seg(0.058, 0.048, 0.36, 0.61);
        ballAt(0.055, s * 0.082, 0.80, 0);
        const hipRing = new THREE.Mesh(new THREE.TorusGeometry(0.052, 0.009, 8, 18), seamMat);
        hipRing.rotation.x = Math.PI / 2;
        hipRing.position.set(s * 0.082, 0.80, 0);
        body.add(hipRing);
    }
    // 躯干：骨盆（+短裤腰线）→ 腹 → 胸 → 肩线（光滑一体，凸块呈"包子"感已移除）
    ellip(0.135, 0.10, 0.095).position.y = 0.885;
    const waistBand = ellip(0.130, 0.022, 0.092, seamMat);
    waistBand.position.y = 0.905;
    body.add(waistBand);
    ellip(0.125, 0.075, 0.09).position.y = 0.985;
    ellip(0.15, 0.125, 0.10).position.y = 1.095;
    ellip(0.165, 0.05, 0.055).position.y = 1.20;
    // 解剖线条：胸中缝 + 腹肌沟（深色细条贴面 = 凹线视觉）
    const pecLine = ellip(0.011, 0.062, 0.011, seamMat);
    pecLine.position.set(0, 1.155, 0.093);
    const absLine = ellip(0.009, 0.062, 0.009, seamMat);
    absLine.position.set(0, 1.00, 0.086);
    const absCross = ellip(0.044, 0.007, 0.009, seamMat);
    absCross.position.set(0, 0.975, 0.087);
    body.add(pecLine, absLine, absCross);
    // 臂：肩（咬合环）→ 上臂 → 肘（咬合环+壳板）→ 前臂 → 手（分节四指+拇指）
    for (const s of [1, -1]) {
        ballAt(0.052, s * 0.165, 1.195, 0);
        const shoulderRing = new THREE.Mesh(new THREE.TorusGeometry(0.048, 0.008, 8, 18), seamMat);
        shoulderRing.rotation.x = Math.PI / 2;
        shoulderRing.position.set(s * 0.165, 1.195, 0);
        body.add(shoulderRing);
        const arm = new THREE.Group();
        arm.position.set(s * 0.165, 1.19, 0);
        arm.rotation.z = s * 0.09;
        const upper = new THREE.Mesh(new THREE.CylinderGeometry(0.042, 0.038, 0.24, 12), mat);
        upper.position.y = -0.12;
        const elbow = new THREE.Mesh(sphere, mat);
        elbow.scale.set(0.042, 0.042, 0.042);
        elbow.position.y = -0.245;
        const elbowRing = new THREE.Mesh(new THREE.TorusGeometry(0.038, 0.007, 8, 18), seamMat);
        elbowRing.rotation.x = Math.PI / 2;
        elbowRing.position.y = -0.245;
        const elbowCap = ellip(0.025, 0.030, 0.013, seamMat);
        elbowCap.position.set(0, -0.242, 0.032);
        const lower = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.030, 0.22, 12), mat);
        lower.position.y = -0.355;
        const palm = new THREE.Mesh(sphere, mat);
        palm.scale.set(0.030, 0.034, 0.024);
        palm.position.y = -0.475;
        arm.add(upper, elbow, elbowRing, elbowCap, lower, palm);
        // 分节四指（中指最长）+ 拇指
        const fr = 0.0068;
        const fingerLens = [0.038, 0.050, 0.046, 0.040];
        for (let fi = 0; fi < 4; fi++) {
            const fx = s * (fi - 1.5) * fr * 2.05;
            const fl = fingerLens[fi];
            const fseg = new THREE.Mesh(new THREE.CylinderGeometry(fr * 0.8, fr, fl, 8), mat);
            fseg.position.set(fx, -0.505 - fl * 0.5, 0.001);
            arm.add(fseg);
            const ftip = new THREE.Mesh(sphere, mat);
            ftip.scale.set(fr * 0.8, fr * 0.8, fr * 0.8);
            ftip.position.set(fx, -0.505 - fl, 0.001);
            arm.add(ftip);
        }
        const thumb = new THREE.Mesh(sphere, mat);
        thumb.scale.set(0.011, 0.019, 0.011);
        thumb.position.set(-s * 0.016, -0.462, 0.014);
        thumb.rotation.x = 0.55;
        arm.add(thumb);
        body.add(arm);
    }
    // 颈 + 蛋形头（下颌融合）+ 头部雕塑（眉/鼻/唇/耳）+ 面甲深色带（朝向指示，正面 = +Z）
    const neck = new THREE.Mesh(new THREE.CylinderGeometry(0.032, 0.034, 0.07, 12), mat);
    neck.position.y = 1.26;
    body.add(neck);
    const head = new THREE.Mesh(sphere, mat);
    head.scale.set(0.087, 0.103, 0.092);
    head.position.y = 1.395;
    body.add(head);
    const jaw = new THREE.Mesh(sphere, mat);
    jaw.scale.set(0.062, 0.048, 0.06);
    jaw.position.set(0, 1.345, 0.016);
    body.add(jaw);
    // 头部雕塑 v7（与导演台同款，尺寸按 0.79 缩放）
    const brow = ellip(0.042, 0.007, 0.014);
    brow.position.set(0, 1.416, 0.070);
    const nose = ellip(0.012, 0.019, 0.017);
    nose.position.set(0, 1.388, 0.080);
    const lipUp = ellip(0.018, 0.0035, 0.007);
    lipUp.position.set(0, 1.363, 0.066);
    const lipDn = ellip(0.015, 0.004, 0.007);
    lipDn.position.set(0, 1.354, 0.064);
    const earL = ellip(0.007, 0.015, 0.009);
    earL.position.set(0.079, 1.393, -0.004);
    const earR = ellip(0.007, 0.015, 0.009);
    earR.position.set(-0.079, 1.393, -0.004);
    body.add(brow, nose, lipUp, lipDn, earL, earR);
    const visor = new THREE.Mesh(sphere, seamMat);
    visor.scale.set(0.058, 0.026, 0.016);
    visor.position.set(0, 1.408, 0.078);
    body.add(visor);

    const label = makeLabel(THREE, name);
    label.position.y = 1.62;
    group.add(label);
    group.rotation.y = (Number(facing) || 0) * Math.PI / 180;
    return group;
}


/** 故事板画幅宽高比（跟随 workflowRatio，9:16 竖屏故事板不能按 16:9 取景）。 */
export function previewAspect() {
    return aspectFromRatio(state.workflowRatio, 16 / 9);
}

/**
 * 创建一次重放会话：root 承载世界对象，registries 是暴露给代码的
 * actors/props/stage 对象表，shotCamera 是本镜相机（画中画取景器使用）。
 * helper 集合与 LLM prompt 契约（llm/script_parser.py THREE_SCENE_CODE_REQUIREMENTS）
 * 一一对应，两端需同步修改（makeActor 只接受 facing/pose，color 由 actorColors 决定）。
 *
 * actorColors：Map<角色名, {hex, colorName}> 或后端 actor_colors 普通对象，
 * 默认取模块级映射（fetchSpatialPreviews 从后端 actor_colors 下发写入）。
 */
function createReplayContext(THREE, aspect, actorColors = actorColorMap) {
    actorColors = toActorColorMap(actorColors);
    const ar = Number.isFinite(aspect) && aspect > 0 ? aspect : 16 / 9;
    const ctx = {
        THREE,
        root: new THREE.Group(),
        actors: {},
        actorPoses: {},
        props: {},
        stage: {},
        // 双锚点机位（location 布景世界的系统 setAnchor 行，location_3d_space_design.md
        // §2.4）：只记录参数不进渲染相机——鸟瞰红标/预览 gizmo/桶图机位消费
        anchors: {},        // {default: {eye,target,fov}, opposite: {...}}
        shotCamera: new THREE.PerspectiveCamera(50, ar, 0.05, 200),
        cameraInfo: null,       // setCamera 记录 {eye, target, fov}
        sceneLabel: '',
        replayErrors: [],
        replayWarnings: [],    // 隐式创建等容错动作（不中断，但要可见）
        propShapeNotes: [],
        envPending: [],          // loadEnv 异步任务（重放完成后等其 settle 再重定取景）
        envGroups: [],           // 已加载环境 [{name, url}]（诊断/侧栏展示）
    };

    const disposeChildren = (object) => {
        for (const child of [...object.children]) {
            object.remove(child);
            child.traverse((node) => {
                const flags = node.userData || {};
                // GLB 人偶/环境 geometry 是模板共享（clone 不复制几何体），禁止 dispose；
                // 环境 clone 的材质同样模板共享，一并跳过；人偶材质每偶独立照常回收
                const sharedGeometry = flags.isGlbMannequin || flags.isEnvGlb;
                if (node.geometry && !sharedGeometry) node.geometry.dispose();
                if (flags.isEnvGlb) return;
                const materials = Array.isArray(node.material) ? node.material : [node.material];
                for (const material of materials) {
                    if (!material) continue;
                    if (material.map) material.map.dispose();
                    material.dispose();
                }
            });
        }
    };

    const requireEntry = (table, name, api) => {
        const entry = table[name];
        if (!entry) throw new Error(`${api}("${name}")：对象不存在（须先 make 创建或名称拼写一致）`);
        return entry;
    };

    // 有 id 时只用 id 登记，避免两件同名道具互相覆盖。旧代码没有 id，仍用显示名。
    const propKey = (name, options) => {
        const id = options && options.id != null ? String(options.id).trim() : '';
        return id || String(name);
    };

    function applyPose(group, pose) {
        const stance = resolvePose(pose);
        // GLB 人偶已在构建时按骨骼弯膝，不再整体压扁。程序化回退人偶用比例近似。
        if (!group.userData.isGlbMannequin) {
            group.scale.set(stance.scaleXZ, stance.scaleY, stance.scaleXZ);
        }
    }

    const helpers = {
        startScene(label = '') {
            disposeChildren(ctx.root);
            // 原地清空注册表：沙箱参数绑定的是对象引用，重赋值会破坏后续 actors.X 读取
            for (const key of Object.keys(ctx.actors)) delete ctx.actors[key];
            for (const key of Object.keys(ctx.actorPoses)) delete ctx.actorPoses[key];
            for (const key of Object.keys(ctx.props)) delete ctx.props[key];
            for (const key of Object.keys(ctx.stage)) delete ctx.stage[key];
            for (const key of Object.keys(ctx.anchors)) delete ctx.anchors[key];
            ctx.sceneLabel = String(label || '');
            ctx.propShapeNotes.length = 0;
            const grid = new THREE.GridHelper(12, 24, 0xcbd5e1, 0xe5eaf1);
            ctx.root.add(grid);
        },
        // 双锚点机位（场景图拍摄点，§2.4）：只记进 ctx.anchors，不影响渲染
        // 相机（与 setCamera 严格区分）。LLM 契约不输出 setAnchor，系统在
        // 布景世界上提时追加（0° default 蓝 / 180° opposite 红）。
        setAnchor(name, ex, ey, ez, tx, ty, tz, fov = 45) {
            const key = String(name || '').trim();
            if (!key) return;
            ctx.anchors[key] = {
                eye: { x: Number(ex), y: Number(ey), z: Number(ez) },
                target: { x: Number(tx), y: Number(ty), z: Number(tz) },
                fov: Number(fov) || 45,
            };
        },
        makeStage(name, width = 2, depth = 2, x = 0, z = 0, options = {}) {
            const h = Number(options.h != null ? options.h : 1);
            const y = Number(options.y != null ? options.y : 0);
            const mesh = new THREE.Mesh(
                new THREE.BoxGeometry(Math.max(width, 0.05), Math.max(h, 0.05), Math.max(depth, 0.05)),
                new THREE.MeshLambertMaterial({
                    color: Number(options.color != null ? options.color : COLORS.stage),
                    transparent: true,
                    opacity: 0.55,
                }),
            );
            mesh.position.set(x, y + h / 2, z);
            ctx.root.add(mesh);
            ctx.stage[name] = mesh;
            return mesh;
        },
        makeActor(name, x = 0, z = 0, options = {}) {
            // 颜色只认后端下发的「角色名 → 颜色」映射（同名跨镜同色）；
            // LLM 显式传的 color 一律忽略。未覆盖的动态角色才本地兜底取色。
            const assigned = actorColors && (actorColors.get(String(name)) || actorColors.get(String(name).trim()));
            const color = assigned
                ? assigned.hex
                : pickFallbackColor(
                    Object.entries(ctx.actors).filter(([key]) => key !== String(name)).map(([, group]) => group.userData.actorColor),
                    { actorName: String(name), warnings: ctx.replayWarnings },
                );
            const group = buildPreviewMannequin(THREE, color, String(name), Number(options.facing) || 0, options.pose);
            group.position.set(x, 0, z);
            applyPose(group, options.pose);
            group.userData.bendApplied = resolvePose(options.pose).bend;
            group.userData.poseKind = resolvePose(options.pose).kind;
            group.userData.actorColor = color;
            // 一个角色在场景里只能有一个实例。段首的 startScene 被世界上提
            // 剥离后，同 location 的新段仍会重放旧链；此时段首再次 makeActor
            // 是重定义，不是新增人物。旧版只覆盖注册表而把旧人偶留在 root，
            // 分镜截图便出现两个李卫国（storyboard18 分镜5，scene830）。
            const previous = ctx.actors[name];
            if (previous) {
                ctx.root.remove(previous);
                disposeGlbSafe(previous);
                ctx.replayWarnings.push(
                    `makeActor("${name}")：同名角色已存在，已替换旧实例`,
                );
            }
            ctx.root.add(group);
            ctx.actors[name] = group;
            ctx.actorPoses[name] = options.pose || '';
            return group;
        },
        makeProp(name, x = 0, z = 0, options = {}) {
            const group = new THREE.Group();
            const y = Number(options.y != null ? options.y : 0.3);
            const holder = new THREE.Group();
            let built = false;
            if (typeof options.build === 'function') {
                try {
                    options.build(holder);
                    built = fitPropHolder(THREE, holder);
                    if (!built) {
                        disposeObjectTree(holder);
                        holder.clear();
                        ctx.propShapeNotes.push(`道具「${name}」外形代码没有生成网格，按圆球显示`);
                    }
                } catch (error) {
                    disposeObjectTree(holder);
                    holder.clear();
                    holder.scale.set(1, 1, 1);
                    ctx.propShapeNotes.push(`道具「${name}」外形代码执行失败，按圆球显示`);
                }
            }
            if (!built) {
                const shape = normalizePropShape(options.shape);
                if (shape) {
                    const mesh = createPropMarker(THREE, shape, COLORS.prop);
                    if (shape === 'rod') applyRodDir(mesh, normalizePropDir(options.dir));
                    holder.add(mesh);
                } else {
                    if (options.shape != null && String(options.shape).trim() !== '') {
                        ctx.propShapeNotes.push(`道具「${name}」外形 ${String(options.shape).trim().toLowerCase()} 无法识别，按圆球显示。请用 build 函数写 three.js 网格`);
                    } else if (typeof options.build !== 'function') {
                        ctx.propShapeNotes.push(`道具「${name}」未提供外形，按圆球显示。请在 makeProp 里用 build 函数写 three.js 网格`);
                    }
                    holder.add(createPropMarker(THREE, 'sphere', COLORS.prop));
                }
            }
            holder.position.y = y;
            const propName = String(name);
            const key = propKey(name, options);
            holder.traverse((node) => { node.userData.propName = propName; });
            group.add(holder);
            group.position.set(x, 0, z);
            group.userData.propName = propName;
            group.userData.propId = key;
            if (options.hold != null && String(options.hold).trim()) {
                assignHold(group, options.hold, options.hand);
            }
            if (options.aim != null) group.userData.aimProp = String(options.aim).trim();
            ctx.root.add(group);
            ctx.props[key] = group;
            rememberPropSpan(THREE, group);
            return group;
        },
        moveActor(name, x, z, options = {}) {
            // 对不存在的角色隐式创建：LLM 偶发漏写 makeActor（真机案例：
            // 分镜1 只建李卫国，分镜3-5 直接 moveActor('王小胖')），旧版
            // requireEntry 抛错中断整段代码——异常点之后的 setCamera 不
            // 执行，机位停摆上一镜，多镜预览「一样」。
            let group = ctx.actors[name];
            if (!group) {
                group = helpers.makeActor(name, x, z, options);
                ctx.replayWarnings.push(
                    `moveActor("${name}")：角色未 makeActor，已隐式创建`,
                );
            } else {
                group.position.set(Number(x), 0, Number(z));
            }
            if (options.facing != null) group.rotation.y = Number(options.facing) * Math.PI / 180;
            const effectivePose = options.pose != null ? options.pose : ctx.actorPoses[name];
            // GLB 人偶换姿态（站↔蹲/坐）需要重建骨骼；重建内部会更新 ctx.actors[name]
            group = rebuildActorOnBendChange(ctx, THREE, name, group, effectivePose);
            if (options.pose != null) {
                applyPose(group, options.pose);
                group.userData.bendApplied = resolvePose(options.pose).bend;
                group.userData.poseKind = resolvePose(options.pose).kind;
                ctx.actorPoses[name] = options.pose;
            } else {
                applyPose(group, ctx.actorPoses[name]);
            }
            return group;
        },
        moveProp(name, x, z, options = {}) {
            // 同 moveActor：未 makeProp 的道具隐式创建（外形走圆球回退），
            // 避免中断整段代码导致机位停摆。
            const key = propKey(name, options);
            let group = ctx.props[key];
            if (!group) {
                group = helpers.makeProp(name, x, z, options);
                ctx.replayWarnings.push(
                    `moveProp("${key}")：道具未 makeProp，已隐式创建（外形为占位球）`,
                );
            } else {
                group.position.set(Number(x), 0, Number(z));
                if (options.y != null) {
                    const mesh = group.children[0];
                    if (mesh) mesh.position.y = Number(options.y);
                }
            }
            // 没再写 hold 就是放下或改放到坐标点。仍握着时调用方要带上 hold。
            if (options.hold != null && String(options.hold).trim()) {
                assignHold(group, options.hold, options.hand);
            } else {
                clearHold(group);
            }
            if (options.aim != null) group.userData.aimProp = String(options.aim).trim();
            return group;
        },
        setCamera(ex, ey, ez, tx, ty, tz, fov = 50) {
            ctx.shotCamera.fov = Number(fov) || 50;
            ctx.shotCamera.position.set(Number(ex), Number(ey), Number(ez));
            ctx.shotCamera.lookAt(Number(tx), Number(ty), Number(tz));
            ctx.shotCamera.updateProjectionMatrix();
            ctx.cameraInfo = {
                eye: { x: Number(ex), y: Number(ey), z: Number(ez) },
                target: { x: Number(tx), y: Number(ty), z: Number(tz) },
                fov: Number(fov) || 50,
            };
        },
        // GLB 场景环境（Blender 建模真实房间）：loadEnv('场景名') 替换 makeStage 体块。
        // 异步加载：任务挂 ctx.envPending，重放完成后由调用方等其 settle 再重定取景；
        // 失败记诊断不阻塞其余场景（与人偶回退同策略），缓存不保留失败结果可重试。
        loadEnv(nameOrUrl = '', options = {}) {
            const key = String(nameOrUrl == null ? '' : nameOrUrl);
            const url = resolveEnvUrl(key);
            if (!url) {
                ctx.replayErrors.push({
                    shot: 'loadEnv',
                    message: `场景环境未注册: ${key}（可用: ${Object.keys(ENV_GLB_REGISTRY).join('、')}）`,
                });
                return null;
            }
            const task = ensureEnvGlbLoader(THREE)
                .then(() => loadEnvGLB(THREE, url))
                .then((group) => {
                    group.position.set(Number(options.x) || 0, Number(options.y) || 0, Number(options.z) || 0);
                    if (options.rotationY != null) group.rotation.y = Number(options.rotationY) * Math.PI / 180;
                    if (options.scale != null) {
                        const s = Number(options.scale) || 1;
                        group.scale.set(s, s, s);
                    }
                    ctx.root.add(group);
                    // group 一并留存：机位遮挡自检（checkEnvCameraOcclusion）对
                    // 环境网格做射线检测，只认现成房间 mesh，不碰 makeStage 体块
                    ctx.envGroups.push({ name: key, url, group });
                })
                .catch((error) => {
                    ctx.replayErrors.push({
                        shot: 'loadEnv',
                        message: `场景环境加载失败: ${url}（${(error && error.message) || error}）`,
                    });
                });
            ctx.envPending.push(task);
            return null;
        },
    };
    return { ctx, helpers };
}

/** 在 Function 作用域沙箱内执行一镜代码；异常记录到 ctx.replayErrors。 */
function runThreeCode(THREE, ctx, helpers, code, shotLabel) {
    try {
        const runner = new Function(
            'THREE', 'scene', 'camera', 'actors', 'props', 'stage',
            'startScene', 'makeStage', 'makeActor', 'makeProp',
            'moveActor', 'moveProp', 'setCamera', 'setAnchor', 'loadEnv',
            `"use strict";\n${code}`,
        );
        runner(
            THREE, ctx.root, ctx.shotCamera,
            ctx.actors, ctx.props, ctx.stage,
            helpers.startScene, helpers.makeStage, helpers.makeActor, helpers.makeProp,
            helpers.moveActor, helpers.moveProp, helpers.setCamera, helpers.setAnchor, helpers.loadEnv,
        );
    } catch (error) {
        ctx.replayErrors.push({
            shot: shotLabel,
            message: (error && error.message) ? error.message : String(error),
        });
    }
}

/** 判定预览载荷是否为 three.js 代码方案。 */
export function isCodePreview(preview) {
    return !!(preview && preview.three_scene && preview.three_scene.kind === 'three_code');
}

function normalizeHand(value) {
    const text = String(value || '').trim().toLowerCase();
    if (text === 'left' || text === 'l' || text === '左' || text === '左手') return 'left';
    return 'right';
}

/**
 * pose 以模型写的身体高度比例为准：1 站立，约 0.62 弯膝，约 0.55 坐下。
 * 旧代码里的蹲/坐仍换算成同样的比例，避免已有镜头突然站起来。
 */
export function resolvePose(pose) {
    const text = String(pose == null ? '' : pose).trim();
    const numeric = Number(text);
    if (text !== '' && Number.isFinite(numeric)) {
        const scaleY = Math.min(1.2, Math.max(0.4, numeric));
        const kind = scaleY <= 0.58 ? 'sit' : (scaleY <= 0.7 ? 'crouch' : 'stand');
        return {
            scaleY,
            scaleXZ: scaleY < 0.9 ? (scaleY <= 0.58 ? 1.18 : 1.15) : 1,
            bend: kind === 'crouch',
            kind,
        };
    }
    const key = text.toLowerCase();
    if (key === '蹲' || key === '蹲姿' || key === 'crouch') {
        return { scaleY: 0.62, scaleXZ: 1.15, bend: true, kind: 'crouch' };
    }
    if (key === '坐' || key === '坐姿' || key === 'sit') {
        return { scaleY: 0.55, scaleXZ: 1.18, bend: false, kind: 'sit' };
    }
    return { scaleY: 1, scaleXZ: 1, bend: false, kind: 'stand' };
}

function assignHold(group, actorName, hand) {
    group.userData.holdActor = String(actorName || '').trim();
    group.userData.hand = normalizeHand(hand);
    group.userData.holdFromCode = true;
}

function clearHold(group) {
    group.userData.holdActor = '';
    group.userData.hand = '';
    group.userData.holdFromCode = false;
    group.userData.aimProp = '';
}

const AIM_DEFAULT_LENGTH = 0.36;
const AIM_DEFAULT_RADIUS = 0.12;
const AIM_SURFACE_GAP = 0.01;

/**
 * 没有手骨时的掌心回退点，人偶局部坐标：+X 是角色左侧，+Z 是前方，脚底 y=0。
 * GLB 人偶会改用实测的手骨位置。高度跟 pose 的身体比例走。
 */
function fallbackHandLocal(pose, hand) {
    const side = hand === 'left' ? 1 : -1;
    const stance = resolvePose(pose);
    if (stance.bend) return { x: side * 0.16, y: 0.78, z: 0.36 };
    if (stance.scaleY <= 0.58) return { x: side * 0.2, y: 0.85, z: 0.28 };
    return { x: side * 0.24, y: 0.98, z: 0.16 };
}

/** 人偶局部点转到世界。rotation.y 是 facing：0 朝 +Z，正角逆时针。 */
function localToWorld(actor, local) {
    const yaw = Number(actor.rotation && actor.rotation.y) || 0;
    const c = Math.cos(yaw);
    const s = Math.sin(yaw);
    return {
        x: actor.position.x + local.x * c + local.z * s,
        y: actor.position.y + local.y,
        z: actor.position.z - local.x * s + local.z * c,
    };
}

/**
 * 代码里写了 hold 的道具放到该角色掌心。画面文字里的「握着」不会自动交到手上。
 * 代码里的 y 是离地高度，留着会把道具举到手腕上方，所以交到手里时清掉。
 */
export function placeHeldProps(ctx) {
    for (const group of Object.values(ctx.props || {})) {
        const actorName = group.userData && group.userData.holdActor;
        if (!actorName) continue;
        const actor = (ctx.actors || {})[actorName];
        if (!actor) continue;
        const hand = group.userData.hand === 'left' ? 'left' : 'right';
        if (typeof actor.userData.swingHoldArm === 'function') {
            try {
                actor.userData.swingHoldArm(hand);
            } catch (error) {
                // 手骨摆不动时仍用回退掌心点，避免整段重放失败。
            }
        }
        const measured = actor.userData.handLocal && actor.userData.handLocal[hand];
        const pose = (ctx.actorPoses || {})[actorName] || '';
        const palm = measured || fallbackHandLocal(pose, hand);
        // 杖心略偏到掌心前方，杆身沿角色前方。局部 +Z 是角色前方。
        const pos = localToWorld(actor, { x: palm.x, y: palm.y - 0.05, z: palm.z + 0.08 });
        group.position.set(pos.x, pos.y, pos.z);
        if (group.rotation) group.rotation.y = Number(actor.rotation && actor.rotation.y) || 0;
        const holder = group.children && group.children[0];
        if (holder && holder.position) holder.position.y = 0;
    }
}

function propVisualCenter(group) {
    const holder = group.children && group.children[0];
    const lift = holder && holder.position ? Number(holder.position.y) || 0 : 0;
    return {
        x: group.position.x,
        y: group.position.y + lift,
        z: group.position.z,
    };
}

/** 把局部 +Z 转到 dir。与 three.js Quaternion.setFromUnitVectors((0,0,1), dir) 相同。 */
function quaternionFromLocalZ(dir) {
    const vx = dir.x;
    const vy = dir.y;
    const vz = dir.z;
    let qx = -vy;
    let qy = vx;
    let qz = 0;
    let qw = 1 + vz;
    if (qw < 1e-6) {
        qx = 1;
        qy = 0;
        qz = 0;
        qw = 0;
    }
    const len = Math.hypot(qx, qy, qz, qw) || 1;
    return { x: qx / len, y: qy / len, z: qz / len, w: qw / len };
}

function writeQuaternion(group, q) {
    if (group.quaternion && typeof group.quaternion.set === 'function') {
        group.quaternion.set(q.x, q.y, q.z, q.w);
        return;
    }
    group.quaternion = q;
}

/**
 * 手持道具的尖端贴到 aimProp 表面，杆身沿「手 → 那件道具」。
 * 局部 +Z 是杆的长轴（圆柱 rotation.x = PI/2 之后）。尖端取朝向目标的那一头。
 */
export function aimHeldProps(ctx) {
    const props = Object.values(ctx.props || {});
    for (const group of props) {
        const targetName = group.userData && group.userData.aimProp;
        if (!targetName) continue;
        const target = props.find((item) => item !== group && (
            (item.userData.propId || '') === targetName || (item.userData.propName || '') === targetName
        ));
        if (!target) continue;
        const hand = {
            x: group.position.x,
            y: group.position.y,
            z: group.position.z,
        };
        const center = propVisualCenter(target);
        let dx = center.x - hand.x;
        let dy = center.y - hand.y;
        let dz = center.z - hand.z;
        const dist = Math.hypot(dx, dy, dz);
        if (!(dist > 1e-4)) continue;
        dx /= dist;
        dy /= dist;
        dz /= dist;
        const radius = Math.max((Number(target.userData.span) || AIM_DEFAULT_RADIUS * 2) / 2, 0.02);
        const length = Math.max(Number(group.userData.span) || AIM_DEFAULT_LENGTH, 0.08);
        const surfaceDist = Math.max(dist - radius - AIM_SURFACE_GAP, 0.05);
        const half = length / 2;
        const tip = {
            x: hand.x + dx * surfaceDist,
            y: hand.y + dy * surfaceDist,
            z: hand.z + dz * surfaceDist,
        };
        group.position.set(tip.x - dx * half, tip.y - dy * half, tip.z - dz * half);
        const holder = group.children && group.children[0];
        if (holder && holder.position) holder.position.y = 0;
        writeQuaternion(group, quaternionFromLocalZ({ x: dx, y: dy, z: dz }));
    }
}

/**
 * 人偶自身坐标系下的紧凑包围盒：把 root 下所有可见网格的顶点（蒙皮人偶取当前
 * 姿态顶点）变换到 frameInv 坐标系后求 min/max。调用方须先更新 world 矩阵。
 */
function posedLocalBox(THREE, root, frameInv) {
    const box = new THREE.Box3();
    const vertex = new THREE.Vector3();
    const toFrame = new THREE.Matrix4();
    root.traverse((node) => {
        if (!(node.isMesh || node.isSkinnedMesh) || node.visible === false) return;
        const position = node.geometry && node.geometry.attributes && node.geometry.attributes.position;
        if (!position) return;
        toFrame.multiplyMatrices(frameInv, node.matrixWorld);
        for (let index = 0; index < position.count; index += 1) {
            vertex.fromBufferAttribute(position, index);
            if (node.isSkinnedMesh && typeof node.boneTransform === 'function') {
                node.boneTransform(index, vertex);
            }
            vertex.applyMatrix4(toFrame);
            box.expandByPoint(vertex);
        }
    });
    return box;
}

/**
 * 道具与人偶的真实几何关系（在人偶自身坐标系里比较，朝向任意角度都不失真）。
 * 返回 null 表示不相交；否则给出相交体积、相交体积占道具体积的比例、道具中心
 * 是否落在人偶盒内。按渲染出来的样子算：没写 build 的道具是占位球，也按球的
 * 体积参与。
 */
function measurePropBodyOverlap(THREE, group, actor, bodyBox) {
    if (!bodyBox || bodyBox.isEmpty()) return null;
    group.updateMatrixWorld(true);
    const frameInv = actor.matrixWorld.clone().invert();
    const propBox = posedLocalBox(THREE, group, frameInv);
    if (propBox.isEmpty()) return null;
    const overlapBox = propBox.clone().intersect(bodyBox);
    if (overlapBox.isEmpty()) return null;
    const propSize = propBox.getSize(new THREE.Vector3());
    const overlapSize = overlapBox.getSize(new THREE.Vector3());
    const propVolume = propSize.x * propSize.y * propSize.z;
    const overlapVolume = overlapSize.x * overlapSize.y * overlapSize.z;
    return {
        overlapVolume,
        // 薄片网格体积为 0：相交即按全量算，避免除零
        ratio: propVolume > 1e-9 ? overlapVolume / propVolume : 1,
        centerInBody: bodyBox.containsPoint(propBox.getCenter(new THREE.Vector3())),
    };
}

/**
 * 没交到手里、且被人偶挡住的道具，推到小腿前方（前方 0.34 米、横向 ≤0.12 米）。
 * 已经在身前 0.34 米以外的道具留在原处。手里的道具不走这里，改由 placeHeldProps
 * 放到掌心。
 *
 * 「被挡」按真实几何判定（world300 分镜6「贴纸浮空」案，2026-12-08，
 * docs/storyboard/spatial_3d_preview_design.md §26）：道具盒与人偶盒相交，且
 * 「道具中心落在人偶盒内」或「相交体积 ≥ 道具体积的 25%」。旧判据只看水平距离
 * 0.5 米 + 前向投影 0.34 米，贴墙的通知在角色身侧也会被搬到面前悬空。
 * 布景世界的固定件（isWorldClone）不参与：位置由世界代码定，不是手持道具。
 */
function liftHandheldProps(ctx) {
    const THREE = ctx.THREE;
    const MIN_FRONT = 0.34;
    const MIN_OVERLAP_RATIO = 0.25;
    // 粗筛：人偶盒离原点最远不到 0.65 米、道具最长边 ≤0.8 米，原点相距超过 1.5 米不可能相交
    const BROAD_PHASE_DIST = 1.5;
    // 没有几何能力的引擎桩：代码坐标是真源，不动道具
    if (typeof THREE.Box3 !== 'function' || typeof THREE.Matrix4 !== 'function') return;
    const actors = Object.values(ctx.actors || {});
    if (!actors.length) return;
    // 人偶盒只取决于姿态，一次重放里每个角色只算一遍
    const bodyBoxes = new Map();
    const bodyBoxOf = (actor) => {
        let box = bodyBoxes.get(actor);
        if (!box) {
            actor.updateMatrixWorld(true);
            box = posedLocalBox(THREE, actor, actor.matrixWorld.clone().invert());
            bodyBoxes.set(actor, box);
        }
        return box;
    };
    for (const group of Object.values(ctx.props || {})) {
        const data = group.userData || {};
        if (data.holdActor || data.isWorldClone) continue;
        let target = null;
        for (const actor of actors) {
            const yaw = Number(actor.rotation && actor.rotation.y) || 0;
            const dx = group.position.x - actor.position.x;
            const dz = group.position.z - actor.position.z;
            if (Math.hypot(dx, dz) > BROAD_PHASE_DIST) continue;
            if (dx * Math.sin(yaw) + dz * Math.cos(yaw) >= MIN_FRONT) continue;
            let overlap = null;
            try {
                overlap = measurePropBodyOverlap(THREE, group, actor, bodyBoxOf(actor));
            } catch (error) {
                ctx.replayWarnings.push(
                    `道具「${data.propName || ''}」与角色的几何相交判定失败，保留代码位置：`
                    + ((error && error.message) || String(error)),
                );
                continue;
            }
            if (!overlap || (!overlap.centerInBody && overlap.ratio < MIN_OVERLAP_RATIO)) continue;
            // 同时被多个角色挡住时，推到挡得最多的那个身前
            if (!target || overlap.overlapVolume > target.overlap.overlapVolume) {
                target = { actor, overlap };
            }
        }
        if (!target) continue;
        const actor = target.actor;
        const yaw = Number(actor.rotation && actor.rotation.y) || 0;
        const forwardX = Math.sin(yaw);
        const forwardZ = Math.cos(yaw);
        const rightX = -Math.cos(yaw);
        const rightZ = Math.sin(yaw);
        const dx = group.position.x - actor.position.x;
        const dz = group.position.z - actor.position.z;
        let lateral = dx * rightX + dz * rightZ;
        if (lateral > 0.12) lateral = 0.12;
        if (lateral < -0.12) lateral = -0.12;
        group.position.x = actor.position.x + forwardX * MIN_FRONT + rightX * lateral;
        group.position.z = actor.position.z + forwardZ * MIN_FRONT + rightZ * lateral;
    }
}

/**
 * 从当前镜往前找最近的序列起点（startScene），顺序重放到当前镜。
 * 存量 JSON 镜头（无代码）是链边界：从边界后第一镜开始重放。
 * 返回 {ctx, chainStart, chainLength}。
 *
 * 场景级 3D 空间合成（location_3d_space_design.md §2.3/§5.1）：本镜载荷
 * 带 world_code 时走「world ⊕ 段内增量链」合成——world 按 location.id
 * 缓存一次（重放布景代码的最重部分），切镜从缓存模板克隆布景（不重新
 * 执行代码、共享 geometry/material），再重放段首..本镜的增量链，最后
 * 应用本镜 setCamera。段起点按后端 is_segment_start（location 变更 ∪
 * startScene 同口径）；旧数据（完整序列）走原路径零回归。
 */
export function replayToIndex(THREE, previews, index, actorColors = actorColorMap) {
    const preview = previews[index];
    const composedWorld = (
        isCodePreview(preview)
        && typeof preview.three_scene.world_code === 'string'
    ) ? preview.three_scene.world_code.trim() : '';
    if (composedWorld) {
        // 新拆分产物：段内增量链从段首开始（后端 is_segment_start 已判定
        // location 变更 ∪ startScene 同口径）。形态边界防御：前一镜是
        // legacy 完整序列（无 world_code 字段）时不并入本段——混合形态下
        // legacy 镜没有 is_segment_start 字段，会漏判导致跨形态重放。
        const currentLocationId = preview.three_scene.location_id;
        let start = index;
        // 当前镜自身即 location 段首时，段链只含本镜，禁止向前回退穿过段
        // 边界。composed 模式的 world startScene 只在模板构建时执行一次，
        // 克隆体重放增量不会清场；一旦回退吞进别的 location 段，那些镜的
        // makeActor/makeProp 会建到本世界里（真机 world2 故事板3：切回
        // 305室内的分镜13 残留 305门前段的物业师傅；305门前段分镜9-12
        // 错位出现 305室内段的手机/便签等道具体块）。
        if (!preview.three_scene.is_segment_start) {
            while (start > 0) {
                const prev = previews[start - 1];
                if (!isCodePreview(prev)) break;
                if (prev.three_scene.is_segment_start) { start--; break; }
                if (typeof prev.three_scene.world_code !== 'string') break;
                // 二次保险：后端段首标记异常缺失时，按 location_id 变化
                // 兜底切段，不让跨 location 增量进入本段重放。
                const prevLocationId = prev.three_scene.location_id;
                if (currentLocationId != null && prevLocationId != null
                    && prevLocationId !== currentLocationId) break;
                start--;
            }
        }
        const { ctx, helpers } = cloneWorldForShot(
            THREE, composedWorld, preview.three_scene.location_id, actorColors,
        );
        let chainLength = 0;
        for (let j = start; j <= index; j++) {
            if (!isCodePreview(previews[j])) continue;
            runThreeCode(THREE, ctx, helpers, previews[j].three_scene.code, previews[j].title || `#${j + 1}`);
            chainLength++;
        }
        finishReplay(ctx);
        return { ctx, chainStart: start, chainLength };
    }
    // 存量完整序列链回退：段边界防御与 composed 分支同口径——当前镜自身是
    // 段首（is_segment_start/is_sequence_start）时链只含本镜；否则回退中
    // 前一镜是段首即停在前一镜（含），location_id 变化或非代码镜即停。
    // 旧逻辑只认 is_sequence_start 一路回退：GLB 场景（world_code 空串、
    // 段首无 startScene 标记的存量镜）会穿进上一 location 的完整序列，
    // 本镜角色坐标落进别人的房间（2026-12-17 真机 world1 故事板3 分镜3：
    // 楼道坐标的程野/小安渲在配电房 GLB 外，「人物跑到场景外」）。存量镜
    // 无 is_segment_start/location_id 字段时标记为 falsy/undefined，回退
    // 行为与旧逻辑完全一致（零回归）。
    if (!isCodePreview(preview)) {
        const { ctx: emptyCtx } = createReplayContext(THREE, previewAspect(), actorColors);
        finishReplay(emptyCtx);
        return { ctx: emptyCtx, chainStart: index + 1, chainLength: 0 };
    }
    const currentLocationId = preview.three_scene.location_id;
    let start = index;
    const selfIsStart = Boolean(
        preview.three_scene.is_segment_start
        || preview.three_scene.is_sequence_start,
    );
    if (!selfIsStart) {
        while (start > 0) {
            const prev = previews[start - 1];
            if (!isCodePreview(prev)) break;
            if (prev.three_scene.is_segment_start || prev.three_scene.is_sequence_start) {
                start--;
                break;
            }
            const prevLocationId = prev.three_scene.location_id;
            if (currentLocationId != null && prevLocationId != null
                && prevLocationId !== currentLocationId) break;
            start--;
        }
    }
    const { ctx, helpers } = createReplayContext(THREE, previewAspect(), actorColors);
    let chainLength = 0;
    for (let j = start; j <= index; j++) {
        if (!isCodePreview(previews[j])) continue;
        runThreeCode(THREE, ctx, helpers, previews[j].three_scene.code, previews[j].title || `#${j + 1}`);
        chainLength++;
    }
    finishReplay(ctx);
    return { ctx, chainStart: start, chainLength };
}

/** 机位兜底与手持道具摆放的公共收尾（legacy 与 compose 两路径共用）。 */
function finishReplay(ctx) {
    liftHandheldProps(ctx);
    placeHeldProps(ctx);
    aimHeldProps(ctx);
    // 代码直接操作 camera.position/lookAt（未走 setCamera）时机位兜底：
    // 用相机朝向前方固定距离点作为 target，供机位视锥展示。
    if (!ctx.cameraInfo) {
        const forward = new ctx.THREE.Vector3();
        ctx.shotCamera.getWorldDirection(forward);
        const eye = ctx.shotCamera.position;
        const target = eye.clone().addScaledVector(forward, 2.5);
        ctx.cameraInfo = {
            eye: { x: eye.x, y: eye.y, z: eye.z },
            target: { x: target.x, y: target.y, z: target.z },
            fov: ctx.shotCamera.fov,
        };
    }
}

// ============ 场景级世界缓存（location → 布景重放模板） ============

// location.id → { ctx: 模板重放会话, worldCode }。世界布景代码（体块/道具
// 构建，最重部分）每 location 只重放一次；切镜从模板克隆布景（共享
// geometry/material，不重新执行代码），远比重建世界便宜。世界编辑保存后
// 用 invalidateWorldReplayCache 失效。
const worldReplayCache = new Map();

/** 世界编辑保存/锚点拖改后失效本会话布景缓存（下次重放重新执行世界代码）。 */
export function invalidateWorldReplayCache(locationId) {
    if (locationId == null) worldReplayCache.clear();
    else worldReplayCache.delete(String(locationId));
}

function getWorldTemplateCtx(THREE, worldCode, locationId) {
    const key = String(locationId == null ? '_anon' : locationId);
    const cached = worldReplayCache.get(key);
    if (cached && cached.worldCode === worldCode) return cached.ctx;
    const { ctx, helpers } = createReplayContext(THREE, previewAspect());
    runThreeCode(THREE, ctx, helpers, worldCode, 'world');
    if (worldReplayCache.size > 8) {
        // 简单上限：超限时整体清空（场景级会话数量有限，整清成本可控）
        worldReplayCache.clear();
    }
    worldReplayCache.set(key, { ctx, worldCode });
    return ctx;
}

/** 独立重放一段世界代码（场景 3D 编辑器用）：新会话执行，返回 {ctx, helpers}。
 * 世界编辑的代码真源在编辑器侧，不走分镜预览缓存。 */
export function replayWorldCode(THREE, worldCode) {
    const { ctx, helpers } = createReplayContext(THREE, previewAspect());
    runThreeCode(THREE, ctx, helpers, worldCode, 'world');
    return { ctx, helpers };
}

/**
 * 从缓存的布景模板克隆出一个本镜会话：布景对象（体块/道具/网格/双锚点
 * 记录）全部来自模板，段内增量（makeActor/moveActor/moveProp）在克隆体
 * 上重放，不污染缓存模板。克隆共享 geometry/material（three.js clone 不
 * 复制几何体），克隆对象打 isWorldClone 标记——销毁时跳过 geometry/
 * material 的 dispose（模板还要复用）。
 */
function cloneWorldForShot(THREE, worldCode, locationId, actorColors = actorColorMap) {
    const templateCtx = getWorldTemplateCtx(THREE, worldCode, locationId);
    const fresh = createReplayContext(THREE, previewAspect(), actorColors);
    const ctx = fresh.ctx;
    ctx.sceneLabel = templateCtx.sceneLabel;
    const templateChildren = templateCtx.root.children;
    const cloneByIndex = new Map();
    for (let i = 0; i < templateChildren.length; i++) {
        const child = templateChildren[i].clone(true);
        child.traverse((node) => {
            node.userData = { ...(node.userData || {}), isWorldClone: true };
        });
        ctx.root.add(child);
        cloneByIndex.set(i, child);
    }
    const registerClones = (sourceTable, targetTable) => {
        for (const [key, obj] of Object.entries(sourceTable || {})) {
            const idx = templateChildren.indexOf(obj);
            const clone = idx >= 0 ? cloneByIndex.get(idx) : null;
            if (clone) targetTable[key] = clone;
        }
    };
    registerClones(templateCtx.stage, ctx.stage);
    registerClones(templateCtx.props, ctx.props);
    Object.assign(ctx.anchors, templateCtx.anchors || {});
    ctx.propShapeNotes.push(...templateCtx.propShapeNotes);
    return { ctx, helpers: fresh.helpers };
}

/**
 * 把 setCamera 的 eye/target 换成主视图轨道参数。
 * 位置公式与 _animate 互为反算：y 用 cos(phi)，水平用 sin(phi) 与 theta。
 */
export function orbitPoseFromCamera(eye, target) {
    const dx = Number(eye.x) - Number(target.x);
    const dy = Number(eye.y) - Number(target.y);
    const dz = Number(eye.z) - Number(target.z);
    const radius = Math.hypot(dx, dy, dz);
    if (!(radius > 1e-4)) {
        return { theta: 0, phi: 1.05, radius: 3.5 };
    }
    return {
        theta: Math.atan2(dx, dz),
        phi: Math.acos(Math.min(1, Math.max(-1, dy / radius))),
        radius,
    };
}

/** 机位视锥（代码方案：米制坐标，直接使用）。
 * aspect 为本镜取景宽高比（跟随故事板画幅）；
 * 机位方块 userData.dragKind='camera'、对焦十字与隐形拾取球 'focus'，主视图可直接拖拽编辑。 */
export function makeCameraGizmoFromInfo(THREE, cameraInfo, aspect = 16 / 9) {
    const group = new THREE.Group();
    // 标记机位 gizmo：镜头视角（画中画）渲染时隐藏——对焦十字/机位方块/视锥线/视线
    // 属于编辑辅助，混进镜头画面会误导用户（快照渲染走独立重放，天然无 gizmo）
    group.userData.isCameraGizmo = true;
    const { eye, target } = cameraInfo;
    if (!eye || !target) return group;

    const mat = new THREE.LineBasicMaterial({ color: COLORS.camera });
    const fovRad = ((cameraInfo.fov || 50) * Math.PI) / 180;
    const dist = Math.hypot(target.x - eye.x, target.y - eye.y, target.z - eye.z) || 1;
    const halfH = Math.tan(fovRad / 2) * dist;
    const halfW = halfH * aspect;

    const frame = new THREE.Mesh(
        new THREE.PlaneGeometry(halfW * 2, halfH * 2),
        new THREE.MeshBasicMaterial({
            color: COLORS.camera, transparent: true, opacity: 0.1, side: THREE.DoubleSide,
        }),
    );
    frame.position.set(target.x, target.y, target.z);
    frame.lookAt(eye.x, eye.y, eye.z);
    group.add(frame);

    const corners = [
        new THREE.Vector3(-halfW, halfH, 0), new THREE.Vector3(halfW, halfH, 0),
        new THREE.Vector3(halfW, -halfH, 0), new THREE.Vector3(-halfW, -halfH, 0),
    ].map((local) => frame.localToWorld(local.clone()));
    const eyeVec = new THREE.Vector3(eye.x, eye.y, eye.z);
    const frustumGeo = new THREE.BufferGeometry().setFromPoints([
        eyeVec, corners[0], eyeVec, corners[1], eyeVec, corners[2], eyeVec, corners[3],
        corners[0], corners[1], corners[1], corners[2], corners[2], corners[3], corners[3], corners[0],
    ]);
    group.add(new THREE.LineSegments(frustumGeo, mat));

    const camBody = new THREE.Mesh(
        new THREE.BoxGeometry(0.18, 0.14, 0.28),
        new THREE.MeshLambertMaterial({ color: COLORS.camera }),
    );
    camBody.position.copy(eyeVec);
    camBody.lookAt(target.x, target.y, target.z);
    camBody.userData.dragKind = 'camera';
    group.add(camBody);

    // 对焦十字（中空，不占体积）+ 更大的不可见球承接拖拽。
    // 材质 visible:false 只是不画出来，物体本身仍参与射线；不要把 mesh.visible 关掉。
    const focusMarker = makeFocusMarkerSprite(THREE);
    focusMarker.position.set(target.x, target.y, target.z);
    group.add(focusMarker);
    const focusPick = new THREE.Mesh(
        new THREE.SphereGeometry(0.18, 8, 6),
        new THREE.MeshBasicMaterial({ visible: false }),
    );
    focusPick.position.set(target.x, target.y, target.z);
    focusPick.userData.dragKind = 'focus';
    group.add(focusPick);

    // 机位 → 焦点的视线。两端直接用 setCamera 的 eye / target，不另算一个方向。
    const sight = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints([
            new THREE.Vector3(eye.x, eye.y, eye.z),
            new THREE.Vector3(target.x, target.y, target.z),
        ]),
        new THREE.LineDashedMaterial({
            color: 0xfbbf24, transparent: true, opacity: 0.7, dashSize: 0.12, gapSize: 0.08,
        }),
    );
    sight.computeLineDistances();
    group.add(sight);

    const label = makeLabel(THREE, '机位', { color: '#7a2e20' });
    label.position.set(eye.x, eye.y + 0.4, eye.z);
    group.add(label);
    return group;
}

/**
 * 上一镜机位「幽灵」gizmo（紫色，只读）。
 *
 * 越轴（180° 轴线）在 3D 里最难靠单镜机位看出来——必须同时看到相邻两镜的
 * 机位。叠加上一镜的视锥后，「机位绕到轴线另一侧」一眼可见（真机
 * 2026-12-08 world311 第1集分镜4→5：方位角相差 176.8°）。
 * 不带 userData.dragKind，因此不会被拖拽拾取；打 isCameraGizmo 标记，
 * 镜头视角（画中画）与快照渲染时同样隐藏。
 */
export function makePrevCameraGizmo(THREE, cameraInfo, aspect = 16 / 9) {
    const group = new THREE.Group();
    group.userData.isCameraGizmo = true;
    group.userData.isPrevCameraGizmo = true;
    if (!cameraInfo || !cameraInfo.eye || !cameraInfo.target) return group;
    const { eye, target } = cameraInfo;

    const fovRad = ((cameraInfo.fov || 50) * Math.PI) / 180;
    const dist = Math.hypot(target.x - eye.x, target.y - eye.y, target.z - eye.z) || 1;
    const halfH = Math.tan(fovRad / 2) * dist;
    const halfW = halfH * aspect;

    const frame = new THREE.Mesh(
        new THREE.PlaneGeometry(halfW * 2, halfH * 2),
        new THREE.MeshBasicMaterial({
            color: COLORS.prevCamera, transparent: true, opacity: 0.06, side: THREE.DoubleSide,
        }),
    );
    frame.position.set(target.x, target.y, target.z);
    frame.lookAt(eye.x, eye.y, eye.z);
    group.add(frame);

    const corners = [
        new THREE.Vector3(-halfW, halfH, 0), new THREE.Vector3(halfW, halfH, 0),
        new THREE.Vector3(halfW, -halfH, 0), new THREE.Vector3(-halfW, -halfH, 0),
    ].map((local) => frame.localToWorld(local.clone()));
    const eyeVec = new THREE.Vector3(eye.x, eye.y, eye.z);
    const frustumGeo = new THREE.BufferGeometry().setFromPoints([
        eyeVec, corners[0], eyeVec, corners[1], eyeVec, corners[2], eyeVec, corners[3],
        corners[0], corners[1], corners[1], corners[2], corners[2], corners[3], corners[3], corners[0],
    ]);
    group.add(new THREE.LineSegments(
        frustumGeo,
        new THREE.LineDashedMaterial({
            color: COLORS.prevCamera, transparent: true, opacity: 0.75,
            dashSize: 0.16, gapSize: 0.1,
        }),
    ).computeLineDistances());

    const camBody = new THREE.Mesh(
        new THREE.BoxGeometry(0.16, 0.12, 0.24),
        new THREE.MeshLambertMaterial({
            color: COLORS.prevCamera, transparent: true, opacity: 0.55,
        }),
    );
    camBody.position.copy(eyeVec);
    camBody.lookAt(target.x, target.y, target.z);
    group.add(camBody);

    const label = makeLabel(THREE, '上一镜机位', { color: '#4c1d95' });
    label.position.set(eye.x, eye.y + 0.35, eye.z);
    group.add(label);
    return group;
}

// ============ 存量 JSON 渲染路径（旧 spatial_layout 方案兼容） ============

/** schema Z-up 归一化坐标 → three Y-up 米制展示坐标。 */
function toThree(pos) {
    if (!pos || typeof pos !== 'object') return null;
    const { x, y, z } = pos;
    if (![x, y, z].every((v) => Number.isFinite(v))) return null;
    return { x: x * SCALE, y: (z || 0) * SCALE, z: -(y || 0) * SCALE };
}

/** 存量 JSON：角色按名字取固定色；映射缺失时按本镜已用颜色选最远回退色。 */
function entityColor(entity, actorColors = actorColorMap, usedHexes = []) {
    if (entity.kind === 'prop') return COLORS.prop;
    const assigned = actorColors && actorColors.get(String(entity.name || entity.id || ''));
    if (assigned) return assigned.hex;
    return pickFallbackColor(usedHexes);
}

function makeEntityMesh(THREE, entity, actorColors = actorColorMap, usedHexes = []) {
    const group = new THREE.Group();
    const color = entityColor(entity, actorColors, usedHexes);
    const isProp = entity.kind === 'prop';
    const opacity = String(entity.visibility || '').toLowerCase() === 'offscreen' ? 0.38 : 0.92;

    if (isProp) {
        const shape = normalizePropShape(entity.shape) || 'sphere';
        const dir = normalizePropDir(entity.dir);
        const mesh = createPropMarker(THREE, shape, color, opacity);
        if (shape === 'rod') applyRodDir(mesh, dir);
        mesh.position.y = shape === 'rod' ? (dir === 'y' ? 0.21 : 0.02) : (shape === 'box' ? 0.08 : 0.16);
        group.add(mesh);
    } else {
        const body = new THREE.Mesh(
            new THREE.CylinderGeometry(0.15, 0.19, 0.85, 16),
            new THREE.MeshLambertMaterial({ color, transparent: opacity < 1, opacity }),
        );
        body.position.y = 0.5;
        const head = new THREE.Mesh(
            new THREE.SphereGeometry(0.14, 18, 14),
            new THREE.MeshLambertMaterial({ color, transparent: opacity < 1, opacity }),
        );
        head.position.y = 1.08;
        group.add(body, head);
    }

    const label = makeLabel(THREE, entity.name || entity.id || '?');
    const propShape = isProp ? (normalizePropShape(entity.shape) || 'sphere') : '';
    label.position.y = isProp
        ? ((propShape === 'rod' && normalizePropDir(entity.dir) === 'y') ? 0.64
            : propShape === 'box' ? 0.36 : 0.55)
        : 1.5;
    group.add(label);
    if (!isProp) group.userData.actorColor = color;
    return group;
}

function makeCameraGizmo(THREE, camera) {
    const pos = { x: camera.eye.x, y: camera.eye.y, z: camera.eye.z };
    const target = { x: camera.target.x, y: camera.target.y, z: camera.target.z };
    const mapped = toThree(pos) || pos;
    const mappedTarget = toThree(target) || target;
    return makeCameraGizmoFromInfo(THREE, {
        eye: mapped,
        target: mappedTarget,
        fov: camera.fov_deg || 50,
    }, previewAspect());
}

/** 双锚点机位 gizmo（§2.4：0° default 蓝 / 180° opposite 红，场景图拍摄点）。
 * 只读展示（编辑在场景 3D 编辑器）；打 isCameraGizmo 标记不进 PiP 画面。 */
export function makeAnchorGizmo(THREE, name, anchorInfo) {
    if (!anchorInfo || !anchorInfo.eye || !anchorInfo.target) return null;
    const isDefault = name === 'default';
    const color = isDefault ? 0x3b82f6 : 0xef4444;      // 蓝 0° / 红 180°
    const group = new THREE.Group();
    group.userData.isCameraGizmo = true;
    const eye = new THREE.Vector3(anchorInfo.eye.x, anchorInfo.eye.y, anchorInfo.eye.z);
    const target = new THREE.Vector3(anchorInfo.target.x, anchorInfo.target.y, anchorInfo.target.z);
    // 地面圆片（eye 正下方投影）+ 站姿点到视线 target 的朝向短线
    const disc = new THREE.Mesh(
        new THREE.CircleGeometry(0.22, 20),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.45, side: THREE.DoubleSide }),
    );
    disc.rotation.x = -Math.PI / 2;
    disc.position.set(eye.x, 0.015, eye.z);
    group.add(disc);
    const line = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints([eye, target]),
        new THREE.LineDashedMaterial({ color, transparent: true, opacity: 0.75, dashSize: 0.12, gapSize: 0.08 }),
    );
    line.computeLineDistances();
    group.add(line);
    const pin = new THREE.Mesh(
        new THREE.SphereGeometry(0.09, 12, 10),
        new THREE.MeshLambertMaterial({ color }),
    );
    pin.position.copy(eye);
    group.add(pin);
    const label = makeLabel(THREE, isDefault ? '0°(场景照片)' : '180°(桶图)');
    label.position.set(eye.x, eye.y + 0.35, eye.z);
    group.add(label);
    return group;
}

/** 按后端 three_scene JSON 构建 three.js 场景内容（不含灯光与观察相机）。 */
function buildWorldGroup(THREE, threeScene, actorColors = actorColorMap) {
    actorColors = toActorColorMap(actorColors);
    const group = new THREE.Group();

    const grid = new THREE.GridHelper(SCALE * 2.4, 24, 0xcbd5e1, 0xe5eaf1);
    grid.position.y = -0.001;
    group.add(grid);

    for (const anchor of threeScene.anchors || []) {
        const pos = toThree(anchor.position);
        if (!pos) continue;
        const mesh = new THREE.Mesh(
            new THREE.OctahedronGeometry(0.11),
            new THREE.MeshLambertMaterial({ color: COLORS.anchor }),
        );
        mesh.position.set(pos.x, pos.y + 0.11, pos.z);
        group.add(mesh);
        const label = makeLabel(THREE, anchor.name || anchor.id || '', { color: '#5b21b6' });
        label.position.set(pos.x, pos.y + 0.42, pos.z);
        group.add(label);
    }

    for (const entity of threeScene.entities || []) {
        const pos = toThree(entity.position);
        if (!pos) continue;
        const usedHexes = group.children
            .map((child) => child.userData && child.userData.actorColor)
            .filter(Number.isFinite);
        const mesh = makeEntityMesh(THREE, entity, actorColors, usedHexes);
        mesh.position.set(pos.x, pos.y, pos.z);
        group.add(mesh);
    }

    if (threeScene.camera && threeScene.camera.eye) {
        group.add(makeCameraGizmo(THREE, threeScene.camera));
    }
    return group;
}

// ============ 弹窗与交互 ============

/** 缺 3D 空间代码的镜在视口顶部的常驻警示（见 markMissingThreeCode）。 */
export const MISSING_THREE_CODE_NOTICE =
    '本镜缺少 3D 空间代码（人物站位与机位）：当前显示的是布局示意图，不是真实 3D 空间，'
    + '也不叠加场景布景；生成图片时同样不会参考 3D 空间。';

/** 同一问题在「一致性诊断」里的条目：后端没有代码可诊断，由前端补上。 */
export const MISSING_THREE_CODE_DIAGNOSIS =
    '本镜缺少 three_scene_code（3D 空间代码：人物站位与机位）。3D 预览显示的是布局示意图，'
    + '人物不是人偶、不叠加场景布景，也无法调整机位或生成空间参考图；生图时同样不带 3D 空间参考。';

function previewShellHtml() {
    return `
        <div class="spatial3d-overlay" data-spatial3d-overlay>
            <div class="spatial3d-dialog" role="dialog" aria-label="分镜 3D 空间布局预览">
                <header class="spatial3d-header">
                    <div class="spatial3d-title">
                        <span data-spatial3d-scene-title></span>
                        <span class="spatial3d-diag-badge" data-spatial3d-diag-badge hidden></span>
                    </div>
                    <div class="spatial3d-nav">
                        <button type="button" class="btn-ghost" data-spatial3d-prev>‹ 上一镜</button>
                        <span class="spatial3d-nav-pos" data-spatial3d-pos></span>
                        <button type="button" class="btn-ghost" data-spatial3d-next>下一镜 ›</button>
                        <button type="button" class="btn-ghost spatial3d-initial-btn" data-spatial3d-initial hidden title="恢复到本镜最初保存的 3D 布局">返回初始</button>
                        <button type="button" class="btn-ghost spatial3d-regen-btn" data-spatial3d-regen hidden title="按本镜画面与场景世界重新生成 3D 空间代码（覆盖现有站位/机位）">重新生成3D场景</button>
                        <button type="button" class="btn-ghost spatial3d-conformity-btn" data-spatial3d-conformity-review hidden>审查成图</button>
                    </div>
                    <button type="button" class="spatial3d-close" data-spatial3d-close aria-label="关闭">×</button>
                </header>
                <div class="spatial3d-viewport" data-spatial3d-viewport>
                    <div class="spatial3d-loading" data-spatial3d-loading>正在加载 3D 引擎…</div>
                    <div class="spatial3d-missing-code" data-spatial3d-missing-code hidden role="note"></div>
                    <div class="spatial3d-prop-tip" data-spatial3d-prop-tip hidden></div>
                    <div class="spatial3d-compass" data-spatial3d-compass
                        title="空间方位球：北=-Z、东=+X、上=+Y（对话调整的方位口径，随视角旋转；GLB 环境按场景元数据轴向）"></div>
                    <div class="spatial3d-credit" title="Mannequin model: &quot;UE5 Male Mannequin - Manny - Web Ready&quot; by sketchpunk (sketchfab.com/sketchpunk) — CC-BY 4.0">人偶模型 Manny © sketchpunk · CC-BY 4.0</div>
                    <div class="spatial3d-pip-frame" data-spatial3d-pip hidden>
                        <span>镜头视角（本镜 setCamera）</span>
                    </div>
                    <div class="spatial3d-chat-note" data-spatial3d-chat-note hidden></div>
                    <div class="spatial3d-chatbar" data-spatial3d-chat hidden>
                        <div class="spatial3d-chatbar-model">
                            <label for="spatial3d-chat-model">对话模型</label>
                            <select id="spatial3d-chat-model" data-spatial3d-chat-model
                                title="用于「对话调整站位/机位」与「重新生成3D场景」的模型（与故事板模型配置同步）"></select>
                        </div>
                        <div class="spatial3d-chatbar-row">
                            <input type="text" data-spatial3d-chat-input
                                placeholder="对话调整机位/站位/姿态，如：把机位移到角色正面、让张三蹲下、李四坐到桌边"
                                maxlength="300">
                            <button type="button" class="spatial3d-chat-send" data-spatial3d-chat-send>发送</button>
                        </div>
                    </div>
                </div>
                <aside class="spatial3d-side">
                    <section class="spatial3d-section" data-spatial3d-spatial-prompt hidden></section>
                    <section class="spatial3d-section" data-spatial3d-camctl hidden></section>
                    <section class="spatial3d-section" data-spatial3d-entities></section>
                    <section class="spatial3d-section" data-spatial3d-code hidden></section>
                    <section class="spatial3d-section" data-spatial3d-conformity hidden></section>
                    <section class="spatial3d-section" data-spatial3d-diagnostics></section>
                    <section class="spatial3d-legend" data-spatial3d-legend></section>
                </aside>
            </div>
        </div>`;
}

function entitiesHtml(preview, replayCtx) {
    if (replayCtx) {
        const rows = [];
        for (const [name, group] of Object.entries(replayCtx.actors)) {
            const p = group.position;
            const color = Number(group.userData.actorColor);
            const swatch = Number.isFinite(color)
                ? `<i class="spatial3d-swatch" style="background:${actorColorCss(color)}"></i>`
                : '';
            rows.push(`<li>
                <span class="spatial3d-entity-name">${swatch}${escapeHtml(name)}（角色）</span>
                <span class="spatial3d-entity-meta"><span>站位 x=${p.x.toFixed(2)}, z=${p.z.toFixed(2)}</span></span>
            </li>`);
        }
        for (const [key, group] of Object.entries(replayCtx.props)) {
            const p = group.position;
            const label = (group.userData && group.userData.propName) || key;
            const id = (group.userData && group.userData.propId) || '';
            const shown = id && id !== label ? `${label} · ${id}` : label;
            rows.push(`<li>
                <span class="spatial3d-entity-name">${escapeHtml(shown)}（道具）</span>
                <span class="spatial3d-entity-meta"><span>位置 x=${p.x.toFixed(2)}, z=${p.z.toFixed(2)}</span></span>
            </li>`);
        }
        for (const [name] of Object.entries(replayCtx.stage)) {
            rows.push(`<li>
                <span class="spatial3d-entity-name">${escapeHtml(name)}（场景体块）</span>
            </li>`);
        }
        if (!rows.length) return '<h4>空间对象</h4><p class="spatial3d-empty">无空间对象（代码未构建）</p>';
        return `<h4>空间对象</h4><ul class="spatial3d-entity-list">${rows.join('')}</ul>`;
    }
    const entities = (preview.three_scene && preview.three_scene.entities) || [];
    if (!entities.length) return '<h4>空间实体</h4><p class="spatial3d-empty">无空间实体数据</p>';
    const rows = entities.map((e) => {
        const derived = e.derived_screen_position
            ? `投影：${escapeHtml(e.derived_screen_position)}` : '投影：—';
        const written = e.screen_position ? `声明：${escapeHtml(e.screen_position)}` : '';
        const container = e.container && e.container.name
            ? `${escapeHtml(e.container.name)} / ${escapeHtml(e.container.slot || e.container.slot_id || '')}` : '';
        return `<li>
            <span class="spatial3d-entity-name">${escapeHtml(e.name || e.id || '?')}</span>
            <span class="spatial3d-entity-meta">${[container, written, derived].filter(Boolean).map((t) => `<span>${t}</span>`).join('')}</span>
        </li>`;
    }).join('');
    return `<h4>空间实体</h4><ul class="spatial3d-entity-list">${rows}</ul>`;
}

/**
 * 侧栏图例：当前镜每个角色的色块 + 色名 + 角色名（3D 空间参考图按颜色区分
 * 角色时对照用），外加道具/场景体块/机位/上一镜机位/焦点的固定色块。
 * 角色色只读重放结果（userData.actorColor），不重新计算。
 */
function legendHtml(preview, replayCtx, actorColors = actorColorMap) {
    const actors = [];
    if (replayCtx) {
        for (const [name, group] of Object.entries(replayCtx.actors)) {
            actors.push({ name: String(name), color: Number(group.userData.actorColor) });
        }
    } else {
        const colorMap = toActorColorMap(actorColors);
        const usedHexes = [];
        for (const entity of (preview.three_scene && preview.three_scene.entities) || []) {
            if (!entity || entity.kind === 'prop') continue;
            const color = entityColor(entity, colorMap, usedHexes);
            usedHexes.push(color);
            actors.push({
                name: String(entity.name || entity.id || '?'),
                color,
            });
        }
    }
    const actorItems = actors.map(({ name, color }) => {
        const colorName = actorColorName(color);
        const text = colorName ? `${colorName}·${name}` : name;
        return `<span><i style="background:${actorColorCss(color)}"></i>${escapeHtml(text)}</span>`;
    }).join('');
    return `${actorItems || '<span><i style="background:#94a3b8"></i>无角色</span>'}
        <span><i style="background:${actorColorCss(COLORS.prop)}"></i>道具</span>
        <span><i style="background:${actorColorCss(COLORS.stage)}"></i>场景体块</span>
        <span><i style="background:${actorColorCss(COLORS.camera)}"></i>机位</span>
        <span><i style="background:${actorColorCss(COLORS.prevCamera)}"></i>上一镜机位</span>
        <span><i class="is-focus"></i>焦点</span>`;
}

function codeHtml(preview, chainStart, chainLength, total) {
    const code = (preview.three_scene && preview.three_scene.code) || '';
    const isStart = preview.three_scene && preview.three_scene.is_sequence_start;
    const chainNote = isStart
        ? '本镜为空间序列首镜（startScene 完整构建）'
        : `空间关系保持：基于第 ${chainStart + 1} 镜场景，累计重放 ${chainLength} 段代码（人物运动等增量调整）`;
    return `
        <h4>本镜空间代码</h4>
        <p class="spatial3d-chain-note">${escapeHtml(chainNote)}</p>
        <pre class="spatial3d-code">${escapeHtml(code)}</pre>`;
}

// 诊断条目的短标签（后端 location_diagnostics / 预览诊断共用 code）。
// 越轴一族来自 services/storyboard_spatial/three_axis.py；
// 角色补写一族来自 services/storyboard_spatial/three_actor_presence.py。
const DIAG_LABELS = {
    axis_crossing: '越轴',
    axis_repaired: '已修',
    axis_jump_cut_risk: '跳切',
    three_code_actor_not_on_chain: '缺人偶',
    three_actor_fill_added: '已补',
    three_actor_fill_absent: '不在场',
    three_actor_fill_failed: '补写失败',
    env_camera_occluded: '遮挡',
};

/**
 * 机位遮挡自检（§29.3 ②）：绑定现成 3D 环境（GLB）的场景，LLM 机位可能
 * 落在墙外/墙内，画面被房间 mesh 整体挡死。从机位眼点向注视点发射线，
 * 命中环境网格即返回告警（不自动改机位——机位是创作决策，前端只暴露矛盾）。
 *
 * 只检测现成环境网格（roots=ctx.envGroups 的 group），makeStage 体块是
 * 示意表达不参与；注视点近端留 0.15m 缓冲，脚位小误差不算遮挡；
 * Raycaster 异常/入参缺失一律返回 []（自检失败不影响预览，fail-open）。
 *
 * @param {object} THREE three 命名空间（需要 Vector3 / Raycaster）
 * @param {object} cameraInfo setCamera 解析结果 {eye:{x,y,z}, target:{x,y,z}, fov}
 * @param {Array} envRoots 已加载环境根对象（THREE.Group）
 * @returns {Array<{distance: number, message: string}>}
 */
export function checkEnvCameraOcclusion(THREE, cameraInfo, envRoots) {
    if (!cameraInfo || !cameraInfo.eye || !cameraInfo.target) return [];
    const roots = (envRoots || []).filter(Boolean);
    if (!roots.length) return [];
    if (!THREE || typeof THREE.Vector3 !== 'function' || typeof THREE.Raycaster !== 'function') return [];
    let dir;
    let dist;
    let raycaster;
    try {
        const eye = new THREE.Vector3(cameraInfo.eye.x, cameraInfo.eye.y, cameraInfo.eye.z);
        const target = new THREE.Vector3(cameraInfo.target.x, cameraInfo.target.y, cameraInfo.target.z);
        dir = new THREE.Vector3().subVectors(target, eye);
        dist = dir.length();
        if (!(dist > 1e-4)) return [];
        dir.normalize();
        raycaster = new THREE.Raycaster(eye, dir, 0, Math.max(dist - 0.15, 0));
    } catch (error) {
        return [];
    }
    let hits;
    try {
        hits = raycaster.intersectObjects(roots, true) || [];
    } catch (error) {
        return [];
    }
    if (!hits.length) return [];
    const first = hits[0];
    const hitDist = Number(first && first.distance);
    const e = cameraInfo.eye;
    const t = cameraInfo.target;
    return [{
        distance: Number.isFinite(hitDist) ? Math.round(hitDist * 100) / 100 : 0,
        message: `机位被房间网格遮挡：眼点 (${Number(e.x).toFixed(2)}, ${Number(e.y).toFixed(2)}, `
            + `${Number(e.z).toFixed(2)}) 到注视点 (${Number(t.x).toFixed(2)}, ${Number(t.y).toFixed(2)}, `
            + `${Number(t.z).toFixed(2)}) 的视线在距机位约 ${Number.isFinite(hitDist) ? hitDist.toFixed(2) : '?'} 米处`
            + '被现成环境（GLB）网格挡住——机位可能在墙外或墙内，请把机位移进房间真实范围或调整构图',
    }];
}

export function diagnosticsHtml(preview, replayCtx, cameraDiag, colorWarnings = [], envOcclusionWarnings = []) {
    const diags = [...(preview.three_scene && preview.three_scene.diagnostics) || []];
    if (preview.missing_three_code) {
        diags.unshift({
            severity: 'error',
            code: 'three_code_missing',
            message: MISSING_THREE_CODE_DIAGNOSIS,
        });
    }
    if (cameraDiag) {
        // 空镜诊断（LLM 产出的机位与站位矛盾，前端重放后校验，见 §8 已知边界）
        diags.unshift({ severity: 'warning', message: cameraDiag });
    }
    for (const message of envOcclusionWarnings || []) {
        // 机位遮挡自检（GLB 房间网格射线检测，checkEnvCameraOcclusion）
        diags.unshift({ severity: 'warning', code: 'env_camera_occluded', message });
    }
    for (const message of colorWarnings || []) {
        diags.push({ severity: 'warning', message: `配色：${message}` });
    }
    for (const err of (replayCtx && replayCtx.replayErrors) || []) {
        diags.push({
            severity: 'error',
            message: `[${err.shot}] 代码执行失败：${err.message}`,
        });
    }
    for (const warn of (replayCtx && replayCtx.replayWarnings) || []) {
        diags.push({ severity: 'warning', code: 'three_code_implicit_create', message: warn });
    }
    for (const note of (replayCtx && replayCtx.propShapeNotes) || []) {
        diags.push({ severity: 'warning', code: 'three_code_prop_shape_missing', message: note });
    }
    const header = '<h4>一致性诊断</h4>';
    const seen = new Set();
    const unique = diags.filter((d) => {
        const key = String(d.message || '');
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
    if (!unique.length) return `${header}<p class="spatial3d-ok">✓ 未发现空间矛盾</p>`;
    const items = unique.map((d) => {
        const label = DIAG_LABELS[d.code]
            || (d.code === 'three_code_missing' ? '缺失' : d.severity === 'error' ? '矛盾' : '提示');
        return `
        <li class="spatial3d-diag severity-${escapeHtml(d.severity || 'warning')}">
            <b>${escapeHtml(label)}</b> ${escapeHtml(d.message || '')}
        </li>`;
    }).join('');
    return `${header}<ul class="spatial3d-diag-list">${items}</ul>`;
}

// ============ 机位编辑（手动：拖拽 / 滑杆 / 预设；对话：camera-chat） ============

const CAM_SLIDERS = [
    { key: 'fov', label: '视场角 FOV', min: 15, max: 120, step: 1 },
    { key: 'eyeY', label: '机位高度', min: 0.2, max: 8, step: 0.05 },
    { key: 'targetY', label: '焦点高度', min: 0, max: 4, step: 0.05 },
    { key: 'targetZ', label: '焦点前后', min: -9.5, max: 9.5, step: 0.1 },
    { key: 'targetX', label: '焦点左右', min: -9.5, max: 9.5, step: 0.1 },
];

function camControlHtml(info) {
    const cam = normalizeCamera(info);
    const sliders = CAM_SLIDERS.map((s) => {
        const value = s.key === 'fov' ? Math.round(cam.fov)
            : s.key === 'eyeY' ? cam.eye.y
                : s.key === 'targetY' ? cam.target.y
                    : s.key === 'targetZ' ? cam.target.z : cam.target.x;
        return `<label class="spatial3d-slider-row">
            <span>${escapeHtml(s.label)}</span>
            <input type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${value}"
                data-camslider="${s.key}">
            <b data-camslider-val="${s.key}">${value}</b>
        </label>`;
    }).join('');
    const presets = CAMERA_PRESETS.map((p) => `
        <button type="button" class="spatial3d-preset-btn" data-campreset="${escapeHtml(p.id)}">${escapeHtml(p.label)}</button>
    `).join('');
    return `
        <h4>机位控制</h4>
        <div class="spatial3d-slider-group">${sliders}</div>
        <div class="spatial3d-preset-grid">${presets}</div>
        <p class="spatial3d-camhint">打开镜头时主视图就是本镜机位。拖动或滚轮后进入自由观察，才能拖拽红色机位方块与对焦十字。黄色虚线从机位指向正在看的位置。</p>`;
}

class Spatial3dSession {
    constructor(THREE, previews, startIndex) {
        this.THREE = THREE;
        this.previews = previews;
        this.actorColors = (previews && previews.actorColors) || null;
        this.index = startIndex;
        this.rafId = 0;
        this._destroyed = false;   // destroy 幂等标志（见 destroy）
        this.orbit = { theta: 0.7, phi: 1.05, radius: 7.5, target: null };
        this.dragging = null;
        this.worldGroup = null;
        this.shotCamera = null;        // 代码方案：本镜相机（画中画）
        this.shotCameraInfo = null;    // 本镜机位参数 {eye, target, fov}（编辑真源）
        this.replayCtx = null;         // 本镜重放上下文（对象清单 / 对话上下文用）
        this.gizmoGroup = null;        // 机位视锥（应用机位后整组重建）
        this._viewingShot = false;     // 主视图正对准本镜 setCamera，拖动后变为自由观察
        this.camDirty = false;         // 机位已改、待保存
        this.camBusy = false;          // 对话改机位请求进行中
        this._saveTimer = 0;
        this._saveQueue = Promise.resolve(); // 同一分镜的提示词写入按顺序落库

        document.body.insertAdjacentHTML('beforeend', previewShellHtml());
        this.overlay = document.querySelector('[data-spatial3d-overlay]');
        this.el = {
            title: this.overlay.querySelector('[data-spatial3d-scene-title]'),
            badge: this.overlay.querySelector('[data-spatial3d-diag-badge]'),
            viewport: this.overlay.querySelector('[data-spatial3d-viewport]'),
            loading: this.overlay.querySelector('[data-spatial3d-loading]'),
            missingCode: this.overlay.querySelector('[data-spatial3d-missing-code]'),
            pip: this.overlay.querySelector('[data-spatial3d-pip]'),
            pos: this.overlay.querySelector('[data-spatial3d-pos]'),
            camctl: this.overlay.querySelector('[data-spatial3d-camctl]'),
            spatialPrompt: this.overlay.querySelector('[data-spatial3d-spatial-prompt]'),
            entities: this.overlay.querySelector('[data-spatial3d-entities]'),
            code: this.overlay.querySelector('[data-spatial3d-code]'),
            diagnostics: this.overlay.querySelector('[data-spatial3d-diagnostics]'),
            legend: this.overlay.querySelector('[data-spatial3d-legend]'),
            prev: this.overlay.querySelector('[data-spatial3d-prev]'),
            next: this.overlay.querySelector('[data-spatial3d-next]'),
            regenBtn: this.overlay.querySelector('[data-spatial3d-regen]'),
            initialBtn: this.overlay.querySelector('[data-spatial3d-initial]'),
            conformityBtn: this.overlay.querySelector('[data-spatial3d-conformity-review]'),
            conformityPanel: this.overlay.querySelector('[data-spatial3d-conformity]'),
            close: this.overlay.querySelector('[data-spatial3d-close]'),
            chat: this.overlay.querySelector('[data-spatial3d-chat]'),
            chatInput: this.overlay.querySelector('[data-spatial3d-chat-input]'),
            chatSend: this.overlay.querySelector('[data-spatial3d-chat-send]'),
            chatModel: this.overlay.querySelector('[data-spatial3d-chat-model]'),
            chatNote: this.overlay.querySelector('[data-spatial3d-chat-note]'),
            propTip: this.overlay.querySelector('[data-spatial3d-prop-tip]'),
            compass: this.overlay.querySelector('[data-spatial3d-compass]'),
        };
        this.el.missingCode.textContent = MISSING_THREE_CODE_NOTICE;

        this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
        this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        this.renderer.autoClear = false;
        this.el.viewport.appendChild(this.renderer.domElement);
        this.scene = new THREE.Scene();
        this.camera = new THREE.PerspectiveCamera(45, 1, 0.1, 300);
        this.scene.add(new THREE.HemisphereLight(0xffffff, 0xdfe6ef, 0.95));
        const dir = new THREE.DirectionalLight(0xffffff, 0.55);
        dir.position.set(4, 8, 3);
        this.scene.add(dir);
        // 边缘光：勾人偶轮廓（LibTV 质感）
        const rim = new THREE.DirectionalLight(0xd6e2ff, 0.5);
        rim.position.set(-4, 6, -6);
        this.scene.add(rim);

        this._bindEvents();
        this.show(this.index);
        this._animate();
    }

    _bindEvents() {
        this._onClose = () => this.destroy();
        this.el.close.addEventListener('click', this._onClose);
        // 不点遮罩关闭：在画面里按下再拖到弹框外松手时，click 会落在遮罩上，
        // 以前会把预览关掉。只保留右上角 ×。
        this._onKey = (event) => {
            const tag = event.target && event.target.tagName;
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
                if (event.key === 'Escape') event.target.blur();
                return; // 输入框/下拉内按键不切镜/不关闭（方向键要留给下拉选模型）
            }
            if (event.key === 'Escape') this.destroy();
            if (event.key === 'ArrowLeft') this.show(this.index - 1);
            if (event.key === 'ArrowRight') this.show(this.index + 1);
        };
        document.addEventListener('keydown', this._onKey);
        this.el.prev.addEventListener('click', () => this.show(this.index - 1));
        this.el.next.addEventListener('click', () => this.show(this.index + 1));
        // 重建 3D 是商业操作：能力位关闭时按钮降级为禁用（通用预览/手动编辑不受影响）。
        if (!isSpatialGenerationAvailable()) {
            this.el.regenBtn.disabled = true;
            this.el.regenBtn.title = i18nUnavailableHint();
        }
        this.el.regenBtn.addEventListener('click', () => this._regenerateThreeScene());
        this.el.initialBtn.addEventListener('click', () => this._restoreInitialCode());
        this.el.conformityBtn.addEventListener('click', () => this._reviewShotConformity());

        const dom = this.renderer.domElement;
        this._onDown = (event) => {
            // 左键优先拾取机位 gizmo（机位方块 / 对焦十字），命中进入拖拽编辑
            if (event.button === 0 && this.shotCameraInfo && this.gizmoGroup) {
                const kind = this._pickGizmoKind(event);
                if (kind) {
                    const info = this.shotCameraInfo;
                    const planeY = kind === 'camera' ? info.eye.y : info.target.y;
                    const plane = new this.THREE.Plane(new this.THREE.Vector3(0, 1, 0), -planeY);
                    const raycaster = new this.THREE.Raycaster();
                    raycaster.setFromCamera(this._ndcFromEvent(event), this.camera);
                    const hit = new this.THREE.Vector3();
                    const current = kind === 'camera'
                        ? new this.THREE.Vector3(info.eye.x, info.eye.y, info.eye.z)
                        : new this.THREE.Vector3(info.target.x, info.target.y, info.target.z);
                    if (raycaster.ray.intersectPlane(plane, hit)) {
                        this.dragging = {
                            mode: kind === 'camera' ? 'drag-camera' : 'drag-focus',
                            plane,
                            offset: new this.THREE.Vector3().subVectors(current, hit).setY(0),
                        };
                        event.preventDefault();
                        return;
                    }
                }
            }
            this.dragging = {
                mode: event.button === 2 ? 'pan' : 'orbit',
                x: event.clientX, y: event.clientY,
            };
            event.preventDefault();
        };
        this._onMove = (event) => {
            this._hoverProp(event);
            if (!this.dragging) return;
            if (this.dragging.mode === 'drag-camera' || this.dragging.mode === 'drag-focus') {
                const raycaster = new this.THREE.Raycaster();
                raycaster.setFromCamera(this._ndcFromEvent(event), this.camera);
                const hit = new this.THREE.Vector3();
                if (raycaster.ray.intersectPlane(this.dragging.plane, hit)) {
                    hit.add(this.dragging.offset);
                    const cam = normalizeCamera(this.shotCameraInfo);
                    if (this.dragging.mode === 'drag-camera') {
                        cam.eye.x = hit.x; cam.eye.z = hit.z;
                    } else {
                        cam.target.x = hit.x; cam.target.z = hit.z;
                    }
                    this._applyShotCamera(cam);
                }
                return;
            }
            const dx = event.clientX - this.dragging.x;
            const dy = event.clientY - this.dragging.y;
            this.dragging.x = event.clientX;
            this.dragging.y = event.clientY;
            this._viewingShot = false;
            if (this.dragging.mode === 'orbit') {
                this.orbit.theta -= dx * 0.006;
                this.orbit.phi = Math.min(Math.max(this.orbit.phi - dy * 0.005, 0.12), 1.5);
            } else {
                const scale = this.orbit.radius * 0.0016;
                const right = new this.THREE.Vector3(Math.cos(this.orbit.theta), 0, -Math.sin(this.orbit.theta));
                const forward = new this.THREE.Vector3(-Math.sin(this.orbit.theta), 0, -Math.cos(this.orbit.theta));
                this.orbit.target.addScaledVector(right, -dx * scale);
                this.orbit.target.addScaledVector(forward, dy * scale);
            }
        };
        this._onUp = () => {
            if (this.dragging && (this.dragging.mode === 'drag-camera' || this.dragging.mode === 'drag-focus')) {
                this._scheduleSaveCamera();
            }
            this.dragging = null;
        };
        this._onWheel = (event) => {
            this._viewingShot = false;
            this.orbit.radius = Math.min(Math.max(this.orbit.radius * (1 + event.deltaY * 0.0012), 0.3), 40);
            event.preventDefault();
        };
        this._onContext = (event) => event.preventDefault();
        dom.addEventListener('mousedown', this._onDown);
        window.addEventListener('mousemove', this._onMove);
        window.addEventListener('mouseup', this._onUp);
        dom.addEventListener('wheel', this._onWheel, { passive: false });
        dom.addEventListener('contextmenu', this._onContext);

        this._bindCamControl();
        this._bindChatBar();

        this._onResize = () => this._resize();
        window.addEventListener('resize', this._onResize);
        this._resize();
    }

    // ---- 机位编辑：滑杆 / 预设（侧栏事件委托） ----

    _bindCamControl() {
        this.el.camctl.addEventListener('input', (event) => {
            const slider = event.target.closest('input[data-camslider]');
            if (!slider || !this.shotCameraInfo) return;
            const value = parseFloat(slider.value);
            const cam = normalizeCamera(this.shotCameraInfo);
            const key = slider.dataset.camslider;
            if (key === 'fov') cam.fov = value;
            else if (key === 'eyeY') cam.eye.y = value;
            else if (key === 'targetY') cam.target.y = value;
            else if (key === 'targetZ') cam.target.z = value;
            else if (key === 'targetX') cam.target.x = value;
            this._applyShotCamera(cam);
        });
        this.el.camctl.addEventListener('change', (event) => {
            if (event.target.closest('input[data-camslider]')) this._scheduleSaveCamera();
        });
        this.el.camctl.addEventListener('click', (event) => {
            const btn = event.target.closest('[data-campreset]');
            if (!btn || !this.shotCameraInfo) return;
            const preset = CAMERA_PRESETS.find((p) => p.id === btn.dataset.campreset);
            if (!preset) return;
            const focal = this.orbit.target || new this.THREE.Vector3(0, 0.8, 0);
            const cam = applyCameraPreset(preset, focal, this._contentRadius || 4.5);
            if (cam) this._applyShotCamera(cam, { commit: true });
        });
    }

    // ---- 机位编辑：对话输入条 ----

    _bindChatBar() {
        this.el.chatSend.addEventListener('click', () => this._sendCameraChat());
        this.el.chatInput.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') {
                event.preventDefault();
                this._sendCameraChat();
            }
        });
        // 模型下拉：与故事板「模型配置」的对话模型同一份状态（单一真源），
        // 切换口径同 events.js data-config-select="dialogue"。
        this.el.chatModel.addEventListener('change', () => {
            const selected = this.el.chatModel.selectedOptions[0];
            const model = this.el.chatModel.value;
            const modelId = selected?.dataset?.modelId;
            const vendorId = selected?.dataset?.vendorId;
            if (!model || !modelId) return;
            state.selectedLlmModel = {
                model,
                model_id: parseInt(modelId, 10),
                vendor_id: vendorId ? parseInt(vendorId, 10) : null,
            };
            resolveSelectedLlmModel();
            try {
                localStorage.setItem('storyboard_lastSelectedLlmModel', JSON.stringify(state.selectedLlmModel));
            } catch (e) { /* ignore */ }
        });
    }

    /** 刷新对话条模型下拉（模型目录可能在弹窗打开之后才到）。 */
    _refreshChatModelOptions() {
        if (!this.el.chatModel) return;
        this.el.chatModel.innerHTML = chatModelOptionsHtml(
            state.llmModels,
            resolveSelectedLlmModel(),
            state.llmCatalog,
        );
        this.el.chatModel.disabled = !(state.llmModels || []).length;
    }

    async _sendCameraChat() {
        if (this.camBusy || !this.shotCameraInfo) return;
        const message = (this.el.chatInput.value || '').trim();
        if (!message) return;
        const llm = resolveSelectedLlmModel();
        const model = typeof llm === 'string' ? llm : ((llm && (llm.model || llm.name)) || '');
        const modelId = typeof llm === 'object' ? (llm && (llm.model_id || llm.id)) : null;
        const vendorId = typeof llm === 'object' ? (llm && (llm.vendor_id)) : null;
        if (!model || modelId == null) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9052d4a73a31") : "请先在下方选择对话模型"), 'error');
            this._refreshChatModelOptions();
            return;
        }
        const preview = this.previews[this.index];
        if (!preview || !isCodePreview(preview)) return;
        this.camBusy = true;
        this.el.chatSend.disabled = true;
        this.el.chatInput.disabled = true;
        this.el.chatSend.textContent = '思考中…';
        this._showChatNote('正在根据指令计算站位/机位调整…', 'info');
        try {
            // 对话调整站位/机位：服务端单轮 LLM 提取实体移动补丁 + 可选新机位
            //（three-scene-chat 是 camera-chat 的扩展版，机位口径一致）。
            if (!isSpatialGenerationAvailable()) {
                showToast(i18nUnavailableHint(), 'error');
                return;
            }
            const result = await threeSceneChat(preview.scene_id, {
                message,
                current_camera: this.shotCameraInfo,
                entities: this._collectEntities(),
                // 世界朝向元数据（GLB 墙名解析）：服务端方位换算的唯一口径，
                // null 时服务端回退默认轴（北=-Z、东=+X，与场景元数据同口径）
                world_compass: this._collectWorldCompass(),
                model,
                model_id: modelId,
                vendor_id: vendorId,
            });
            if (!result || !result.success) {
                this._showChatNote((result && result.error) || '调整失败，请重试', 'error');
                return;
            }
            const moves = Array.isArray(result.moves) ? result.moves : [];
            const cam = result.camera || null;
            if (!moves.length && !cam) {
                this._showChatNote(result.reason ? `未能调整：${result.reason}` : '指令未产生空间改动', 'error');
                return;
            }
            // 1) 应用实体移动到代码（本镜有调用就改写，链上实体插增量 moveActor/moveProp）
            let newCode = preview.three_scene.code || '';
            let applied = 0;
            if (moves.length) {
                const appliedResult = applyEntityMovesToCode(newCode, moves);
                newCode = appliedResult.code;
                applied = appliedResult.applied;
            }
            // 2) 新机位先应用到预览状态（shotCameraInfo），保存时统一 rewrite setCamera
            if (cam && cam.eye && cam.target) {
                this._applyShotCamera({ eye: cam.eye, target: cam.target, fov: cam.fov }, { commit: false });
            }
            // 3) 一次落盘：移动后的代码 + 当前（可能已更新）机位
            newCode = rewriteSetCamera(newCode, this.shotCameraInfo);
            if (newCode === (preview.three_scene.code || '') && !cam) {
                this._showChatNote('指令未产生空间改动', 'error');
                return;
            }
            const sceneId = preview.scene_id;
            const oldCode = preview.three_scene.code || '';
            const scene = this._sceneForPreview(preview);
            if (!scene || !scene._fullPrompt) {
                showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_cf5d770992cc") : "调整保存失败：分镜数据缺失"), 'error');
                return;
            }
            preview.three_scene.code = newCode;
            try {
                await this._enqueuePromptSave(sceneId, (payload) => {
                    payload.three_scene_code = newCode;
                    return payload;
                });
                this.show(this.index);
                syncShotConformity(sceneId);
                const parts = [];
                if (applied) parts.push(`已调整 ${applied} 个对象`);
                if (cam) parts.push('机位已更新');
                this._showChatNote(`✓ ${parts.join('，')}${result.reason ? `（${result.reason}）` : ''}`, 'ok');
                this.el.chatInput.value = '';
            } catch (error) {
                preview.three_scene.code = oldCode;
                this.show(this.index);
                showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ea483c1a97af") : "调整保存失败"), 'error');
            }
        } catch (error) {
            this._showChatNote(error.message || '调整失败，请重试', 'error');
        } finally {
            this.camBusy = false;
            this.el.chatSend.disabled = false;
            this.el.chatInput.disabled = false;
            this.el.chatSend.textContent = '发送';
        }
    }

    /** 弹窗「重新生成 3D 场景」：按本镜画面/世界/链式上下文重跑生成 + 守卫链。 */
    async _regenerateThreeScene() {
        const preview = this.previews[this.index];
        if (this._regenBusy || !preview || !isCodePreview(preview)) return;
        const confirmed = window.confirm(
            (typeof window !== 'undefined' && window.t ? window.t("legacy_3a8662740592") : "将按本镜画面描述与场景世界重新生成 3D 空间代码，")
            + (typeof window !== 'undefined' && window.t ? window.t("legacy_fc6af24650ca") : "现有站位/机位会被覆盖（不影响其他分镜），且「返回初始」基准会重置为新代码。确定重新生成吗？")
        );
        if (!confirmed) return;
        // 挂起的机位保存必须清掉：旧代码 + 旧机位不能在新代码落库后再写回去
        clearTimeout(this._saveTimer);
        this._saveTimer = 0;
        const sceneId = preview.scene_id;
        const scene = this._sceneForPreview(preview);
        if (!scene) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e37cd4ef56c9") : "重新生成失败：分镜数据缺失"), 'error');
            return;
        }
        this._regenBusy = true;
        const btn = this.el.regenBtn;
        btn.disabled = true;
        const originalText = btn.textContent;
        btn.textContent = '生成中…';
        this._showChatNote('正在重新生成本镜 3D 场景…', 'info');
        try {
            const llm = resolveSelectedLlmModel();
            const model = typeof llm === 'string' ? llm : ((llm && (llm.model || llm.name)) || '');
            const modelId = typeof llm === 'object' ? (llm && (llm.model_id || llm.id)) : null;
            const vendorId = typeof llm === 'object' ? (llm && llm.vendor_id) : null;
            // 未选对话模型时传空：服务端按故事板 selectedScriptSplitLlmModel 解析
            const result = await regenerateThreeScene(sceneId, model && modelId != null
                ? { model, model_id: modelId, vendor_id: vendorId }
                : {});
            const newCode = result && result.three_scene_code;
            if (!result || !result.success || !String(newCode || '').trim()) {
                showToast((result && result.error) || (typeof window !== 'undefined' && window.t ? window.t("legacy_b34bdb0c9b91") : "重新生成失败，请重试"), 'error');
                return;
            }
            // 服务端已落库（与补建同路径），前端只同步本地状态，不重复写库
            const promptJson = (result.prompt_json && typeof result.prompt_json === 'object')
                ? result.prompt_json
                : { ...scene._fullPrompt, three_scene_code: newCode, three_scene_code_initial: newCode };
            preview.three_scene.code = newCode;
            scene._fullPrompt = { ...scene._fullPrompt, ...promptJson };
            invalidateSpatialPreviewCache();
            // 缓存失效同时清掉了全局 actorColorMap：重拉最新预览与后端配色表，
            // 拉新失败才退回 this.actorColors 旧表，避免全片人偶掉成兜底随机色。
            try {
                const fresh = await fetchSpatialPreviews(state.storyboardId, { forceRefresh: true });
                if (Array.isArray(fresh) && fresh.length) {
                    this.previews = fresh;
                    this.actorColors = fresh.actorColors || this.actorColors;
                    const idx = fresh.findIndex((item) => String(item.scene_id) === String(preview.scene_id));
                    if (idx >= 0) this.index = idx;
                }
            } catch (_) { /* 拉新失败时用 this.actorColors 旧表兜底重放 */ }
            this.show(this.index);
            syncShotConformity(sceneId);
            this._showChatNote('✓ 本镜 3D 场景已重新生成', 'ok');
        } catch (error) {
            showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_b34bdb0c9b91") : "重新生成失败，请重试"), 'error');
        } finally {
            this._regenBusy = false;
            btn.disabled = false;
            btn.textContent = originalText;
        }
    }

    _collectEntities() {
        const ctx = this.replayCtx;
        if (!ctx) return [];
        const entities = [];
        const deg = (rad) => Math.round((rad * 180) / Math.PI);
        for (const [name, group] of Object.entries(ctx.actors || {})) {
            // 当前姿态：actorPoses 存代码里的原始 pose（空=默认站立），
            // 与后端三档口径 1=站/0.62=蹲/0.55=坐 对应
            const rawPose = ctx.actorPoses && ctx.actorPoses[name];
            const pose = rawPose === undefined || rawPose === null || rawPose === '' ? 1 : rawPose;
            entities.push({
                name, kind: 'actor', x: group.position.x, z: group.position.z,
                facing: deg(group.rotation.y), pose,
            });
        }
        for (const [key, group] of Object.entries(ctx.props || {})) {
            const label = (group.userData && group.userData.propName) || key;
            const id = (group.userData && group.userData.propId) || '';
            // 显示名保留「label (id)」复合形态（LLM 按它回话）；结构化 id 带
            // 实际注册键（=ctx.props 键），服务端白名单通过后写回 move.id，
            // 前端按注册键匹配真实道具，不再把复合名当新道具造占位球。
            const name = id && id !== label ? `${label} (${id})` : label;
            entities.push({
                name, kind: 'prop', id: key,
                x: group.position.x, z: group.position.z,
                y: Math.round(group.position.y * 100) / 100,
            });
        }
        for (const [name, mesh] of Object.entries(ctx.stage || {})) {
            entities.push({ name, kind: 'stage', x: mesh.position.x, z: mesh.position.z });
        }
        return entities;
    }

    /**
     * 世界朝向元数据：从 GLB 环境的墙节点名（墙_北/墙_南/墙_东/墙_西）提取
     * 北/东单位向量（编辑器与 GLB 约定：墙_北在 -Z、墙_东在 +X）。对话调整
     * 站位时服务端按它做确定性方位换算；无 GLB 环境或墙不足（默认图方块
     * 世界）返回 null，服务端回退到同口径默认轴（北=-Z、东=+X）。
     */
    _collectWorldCompass() {
        const ctx = this.replayCtx;
        const THREE = this.THREE;
        if (!ctx || !THREE || !Array.isArray(ctx.envGroups) || !ctx.envGroups.length) return null;
        const wallRe = /^墙_(北|南|东|西)$/;
        const centers = {};
        for (const env of ctx.envGroups) {
            const group = env && env.group;
            if (!group) continue;
            group.updateWorldMatrix(true, true);
            group.traverse((node) => {
                const matched = wallRe.exec(node.name || '');
                if (!matched || centers[matched[1]]) return;
                const box = new THREE.Box3().setFromObject(node);
                if (box.isEmpty()) return;
                const center = box.getCenter(new THREE.Vector3());
                centers[matched[1]] = [
                    Math.round(center.x * 1e4) / 1e4,
                    Math.round(center.z * 1e4) / 1e4,
                ];
            });
        }
        if (!centers['北'] || !centers['东']) return null;
        return compassFromWallCenters({
            north: centers['北'],
            south: centers['南'] || null,
            east: centers['东'],
            west: centers['西'] || null,
        });
    }

    _showChatNote(text, kind) {
        this.el.chatNote.hidden = false;
        this.el.chatNote.textContent = text;
        this.el.chatNote.className = `spatial3d-chat-note is-${kind}`;
        clearTimeout(this._chatNoteTimer);
        if (kind !== 'error') {
            this._chatNoteTimer = setTimeout(() => { this.el.chatNote.hidden = true; }, 4000);
        }
    }

    // ---- 机位编辑：应用 / gizmo / 保存 ----

    /** 空镜诊断：机位视锥内没有任何角色时给出提示（LLM 产出机位与站位矛盾的常见症状）。 */
    _computeCameraDiag() {
        if (!this.replayCtx || !this.shotCameraInfo) return null;
        const actorList = Object.values(this.replayCtx.actors).map((g) => ({ x: g.position.x, z: g.position.z }));
        if (!actorList.length) return null;
        const seen = cameraSeesActors(this.shotCameraInfo, actorList, previewAspect());
        if (seen.visible) return null;
        const t = this.shotCameraInfo.target;
        return `机位视野内无角色（注视点约 (${t.x.toFixed(2)}, ${t.y.toFixed(2)}, ${t.z.toFixed(2)})，所有角色均在视锥外），镜头画面将为空景；可调整机位`;
    }

    /**
     * 机位遮挡自检告警（仅 GLB 环境场景）：对已加载环境网格做射线检测。
     * 环境未加载完成（envGroups 空）返回 []，加载 settle 后由
     * _awaitEnvGroups → _refreshDiagnostics 重算；机位编辑同路径刷新。
     */
    _envOcclusionWarnings() {
        const ctx = this.replayCtx;
        if (!ctx || !(ctx.envGroups || []).length) return [];
        const roots = ctx.envGroups.map((entry) => entry && entry.group).filter(Boolean);
        if (!roots.length) return [];
        return checkEnvCameraOcclusion(this.THREE, this.shotCameraInfo, roots)
            .map((hit) => hit.message);
    }

    _refreshDiagnostics() {
        this._cameraDiag = this._computeCameraDiag();
        this.el.diagnostics.innerHTML = diagnosticsHtml(
            this.previews[this.index], this.replayCtx, this._cameraDiag,
            actorColorWarnings, this._envOcclusionWarnings());
        this._syncBadge();
    }

    /** 头部诊断角标：后端诊断计数 + 空镜诊断 + 缺 3D 空间代码（条目见 diagnosticsHtml）。 */
    _syncBadge() {
        const preview = this.previews[this.index] || {};
        const summary = preview.diagnostic_summary || { errors: 0, warnings: 0 };
        const errors = summary.errors + (preview.missing_three_code ? 1 : 0);
        const totalWarnings = summary.warnings + (this._cameraDiag ? 1 : 0)
            + this._envOcclusionWarnings().length;
        const diags = (preview.three_scene && preview.three_scene.diagnostics) || [];
        // 越轴是最影响成片观感的一类，角标单独点名（条目详情在诊断面板）
        const axisCrossing = diags.some((d) => d && d.code === 'axis_crossing');
        const badge = this.el.badge;
        if (errors || totalWarnings) {
            badge.hidden = false;
            const prefix = axisCrossing ? '越轴 · ' : '';
            badge.textContent = `${prefix}${errors ? `矛盾 ${errors}` : `提示 ${totalWarnings}`}`;
            badge.className = `spatial3d-diag-badge ${errors || axisCrossing ? 'has-error' : 'has-warning'}`;
        } else {
            badge.hidden = true;
        }
    }

    /** 主视图轨道对准本镜 setCamera，fov 一并跟上。 */
    _frameOrbitToShot(cam) {
        const pose = orbitPoseFromCamera(cam.eye, cam.target);
        this.orbit.theta = pose.theta;
        this.orbit.phi = pose.phi;
        this.orbit.radius = Math.min(Math.max(pose.radius, 0.25), 40);
        this.orbit.target = new this.THREE.Vector3(cam.target.x, cam.target.y, cam.target.z);
        this.camera.fov = Number(cam.fov) || 45;
        this.camera.updateProjectionMatrix();
        this._viewingShot = true;
    }

    /** 应用新机位到本镜相机 + gizmo + 侧栏显示；commit=true 时调度保存。 */
    _applyShotCamera(rawCam, { commit = false } = {}) {
        if (!this.shotCamera) return;
        const cam = clampCamera(rawCam);
        this.shotCameraInfo = cam;
        this.shotCamera.fov = cam.fov;
        this.shotCamera.position.set(cam.eye.x, cam.eye.y, cam.eye.z);
        this.shotCamera.lookAt(cam.target.x, cam.target.y, cam.target.z);
        this.shotCamera.updateProjectionMatrix();
        this._rebuildGizmo();
        if (this._viewingShot) this._frameOrbitToShot(cam);
        this._syncCamSliders();
        this._refreshCodeSection();
        this._refreshDiagnostics();
        this._syncInitialButton();
        if (commit) this._scheduleSaveCamera();
    }

    _rebuildGizmo() {
        if (!this.worldGroup || !this.shotCameraInfo) return;
        if (this.gizmoGroup) {
            this.worldGroup.remove(this.gizmoGroup);
            this._disposeObject(this.gizmoGroup);
        }
        this.gizmoGroup = makeCameraGizmoFromInfo(this.THREE, this.shotCameraInfo, previewAspect());
        // 幽灵视锥与本镜机位无关，重建 gizmo 时原样补回
        if (this._prevCameraInfo) {
            this.gizmoGroup.add(makePrevCameraGizmo(this.THREE, this._prevCameraInfo, previewAspect()));
        }
        this.worldGroup.add(this.gizmoGroup);
    }

    _syncCamSliders() {
        if (this.el.camctl.hidden || !this.shotCameraInfo) return;
        const cam = this.shotCameraInfo;
        const values = {
            fov: Math.round(cam.fov),
            eyeY: cam.eye.y,
            targetY: cam.target.y,
            targetZ: cam.target.z,
            targetX: cam.target.x,
        };
        for (const [key, value] of Object.entries(values)) {
            const slider = this.el.camctl.querySelector(`input[data-camslider="${key}"]`);
            if (slider) slider.value = value;
            const label = this.el.camctl.querySelector(`[data-camslider-val="${key}"]`);
            if (label) label.textContent = Math.round(value * 100) / 100;
        }
    }

    _refreshCodeSection() {
        if (this.el.code.hidden) return;
        const preview = this.previews[this.index];
        const { chainStart = this.index, chainLength = 1 } = this._chainInfo || {};
        this.el.code.innerHTML = codeHtml(preview, chainStart, chainLength);
    }

    /**
     * 侧栏顶部只读展示本镜 spatial_prompt（生成依据，storyboard_spatial_prompt_plan.md P4）。
     * 3D 已生成的镜该字段已冻结（服务端 409 保护）——这里只读展示，供对照
     * 审核与「重新生成 3D」前的意图确认；无字段的镜（存量板）整段隐藏。
     */
    _refreshSpatialPromptSection(preview) {
        const section = this.el.spatialPrompt;
        if (!section) return;
        const scene = this._sceneForPreview(preview);
        const text = scene && scene._fullPrompt
            ? String(scene._fullPrompt.spatial_prompt || '').trim() : '';
        if (!text) {
            section.hidden = true;
            section.innerHTML = '';
            return;
        }
        section.hidden = false;
        section.innerHTML = `
            <h4 class="spatial3d-section-title">生成依据 · 空间提示词（只读）</h4>
            <p class="spatial3d-spatial-prompt-text">${escapeHtml(text)}</p>
            <p class="spatial3d-spatial-prompt-note">空间以 3D 为准：改这里不会生效，请调机位/站位或点「重新生成3D场景」。</p>`;
    }

    _scheduleSaveCamera() {
        clearTimeout(this._saveTimer);
        this._saveTimer = setTimeout(() => {
            this._saveTimer = 0;
            this._saveCameraNow();
        }, 600);
    }

    /** 切镜 / 关闭前把挂起的机位修改立即保存（防串镜）。 */
    _flushSaveCamera() {
        if (!this._saveTimer) return;
        clearTimeout(this._saveTimer);
        this._saveTimer = 0;
        this._saveCameraNow();
    }

    /**
     * 同一分镜的 prompt 写入排队。transform 在执行时读最新 _fullPrompt，
     * 避免「记下初始布局」和随后的机位保存互相覆盖。
     */
    _enqueuePromptSave(sceneId, transform) {
        const run = this._saveQueue.then(async () => {
            const scene = state.scenes.find((item) => item.id === sceneId);
            if (!scene || !scene._fullPrompt) return;
            const payload = transform({ ...scene._fullPrompt });
            if (!payload) return;
            await updateScenePrompt(sceneId, payload);
            scene._fullPrompt = payload;
        });
        this._saveQueue = run.then(() => {}, () => {});
        return run;
    }

    _sceneForPreview(preview) {
        if (!preview) return null;
        return state.scenes.find((item) => item.id === preview.scene_id) || null;
    }

    /** 还没有初始副本时，用当前落库代码记一份。已有副本不覆盖。 */
    _rememberInitialCode(preview) {
        const scene = this._sceneForPreview(preview);
        if (!scene || !scene._fullPrompt) return;
        if (!ensureThreeSceneCodeInitial(scene._fullPrompt)) return;
        const initial = scene._fullPrompt.three_scene_code_initial;
        this._enqueuePromptSave(scene.id, (payload) => {
            if (!String(payload.three_scene_code_initial || '').trim()) {
                payload.three_scene_code_initial = initial;
            }
            return payload;
        }).catch((error) => {
            showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_a068cc988fa9") : "初始布局保存失败"), 'error');
        });
    }

    _liveSceneCode(preview) {
        const code = (preview && preview.three_scene && preview.three_scene.code) || '';
        if (!this.shotCameraInfo) return code;
        return rewriteSetCamera(code, this.shotCameraInfo);
    }

    _syncInitialButton() {
        const btn = this.el.initialBtn;
        if (!btn) return;
        const preview = this.previews[this.index];
        const editable = isCodePreview(preview);
        btn.hidden = !editable;
        if (!editable) return;
        const scene = this._sceneForPreview(preview);
        const initial = scene && scene._fullPrompt
            ? String(scene._fullPrompt.three_scene_code_initial || '') : '';
        // 「是否已是初始布局」按**整段代码**比较（2026-12-11）：旧口径只比
        // 机位（sameSetCamera），角色站位/朝向被改动后按钮仍是禁用的——
        // 用户无从发现改动没有落库。
        const liveCode = this._liveSceneCode(preview);
        const unchanged = !!initial.trim() && (
            liveCode === initial || sameSetCamera(liveCode, initial)
        );
        btn.disabled = !initial.trim() || unchanged;
        btn.title = unchanged
            ? '当前已是最初保存的布局'
            : '恢复到本镜最初保存的 3D 布局';
    }

    async _restoreInitialCode() {
        const preview = this.previews[this.index];
        if (!preview || !isCodePreview(preview)) return;
        const scene = this._sceneForPreview(preview);
        const initial = scene && scene._fullPrompt
            ? String(scene._fullPrompt.three_scene_code_initial || '') : '';
        if (!initial.trim()) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8ee3390885b5") : "还没有可恢复的初始布局"), 'error');
            return;
        }
        if (sameSetCamera(this._liveSceneCode(preview), initial)) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_7f976e1010da") : "当前已经是初始布局"), 'info');
            return;
        }
        const confirmed = window.confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_e4f7eabad449") : "本镜 3D 空间会恢复成最初保存的布局，打开后的机位调整会丢掉。确定返回初始吗？"));
        if (!confirmed) return;
        clearTimeout(this._saveTimer);
        this._saveTimer = 0;
        const previous = preview.three_scene.code || '';
        preview.three_scene.code = initial;
        try {
            await this._enqueuePromptSave(scene.id, (payload) => {
                payload.three_scene_code = initial;
                payload.three_scene_code_initial = initial;
                return payload;
            });
            this.show(this.index);
            this._showChatNote('已恢复为本镜最初的 3D 布局', 'ok');
        } catch (error) {
            preview.three_scene.code = previous;
            this.show(this.index);
            showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ba2a79ca7757") : "恢复初始布局失败"), 'error');
        }
    }

    async _saveCameraNow() {
        const preview = this.previews[this.index];
        if (!preview || !isCodePreview(preview) || !this.shotCameraInfo) return;
        const sceneId = preview.scene_id;
        const oldCode = preview.three_scene.code || '';
        const newCode = rewriteSetCamera(oldCode, this.shotCameraInfo);
        if (newCode === oldCode) return;
        const scene = this._sceneForPreview(preview);
        if (!scene || !scene._fullPrompt) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_74d8900f34c9") : "机位保存失败：分镜数据缺失"), 'error');
            return;
        }
        preview.three_scene.code = newCode;
        try {
            await this._enqueuePromptSave(sceneId, (payload) => {
                payload.three_scene_code = newCode;
                return payload;
            });
            this._refreshCodeSection();
            this._syncInitialButton();
            // [shot-conformity] 独立模块挂点：机位已改，向服务端对账（旧结论会标成「待复审」）
            syncShotConformity(sceneId);
        } catch (error) {
            preview.three_scene.code = oldCode;
            this._refreshCodeSection();
            this._syncInitialButton();
            showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_03330262197b") : "机位保存失败"), 'error');
        }
    }

    /** [shot-conformity] 弹窗「审查成图」：先落盘挂起的机位修改（审查对照的必须是
     *  当前 3D），再交给独立模块重拍 3D 截图并调用视觉模型。 */
    async _reviewShotConformity() {
        const preview = this.previews[this.index];
        if (!preview) return;
        try {
            await this._saveCameraNow();
        } catch (error) {
            // 机位保存失败不阻断审查
        }
        await reviewShotConformity(preview.scene_id);
    }

    // ---- gizmo 拾取 ----

    _ndcFromEvent(event) {
        const rect = this.renderer.domElement.getBoundingClientRect();
        return new this.THREE.Vector2(
            ((event.clientX - rect.left) / Math.max(rect.width, 1)) * 2 - 1,
            -((event.clientY - rect.top) / Math.max(rect.height, 1)) * 2 + 1,
        );
    }

    _hoverProp(event) {
        const tip = this.el.propTip;
        if (!tip) return;
        if (!this.worldGroup || this.dragging) {
            tip.hidden = true;
            return;
        }
        const rect = this.renderer.domElement.getBoundingClientRect();
        const inside = event.clientX >= rect.left && event.clientX <= rect.right
            && event.clientY >= rect.top && event.clientY <= rect.bottom;
        if (!inside) {
            tip.hidden = true;
            return;
        }
        const raycaster = new this.THREE.Raycaster();
        raycaster.setFromCamera(this._ndcFromEvent(event), this.camera);
        const hits = raycaster.intersectObject(this.worldGroup, true);
        let name = '';
        for (const hit of hits) {
            let node = hit.object;
            while (node) {
                if (node.userData && node.userData.propName) {
                    name = node.userData.propName;
                    break;
                }
                node = node.parent;
            }
            if (name) break;
        }
        if (!name) {
            tip.hidden = true;
            return;
        }
        tip.hidden = false;
        tip.textContent = name;
        tip.style.transform = `translate(${event.clientX - rect.left + 14}px, ${event.clientY - rect.top + 14}px)`;
    }

    _pickGizmoKind(event) {
        if (!this.gizmoGroup) return null;
        const raycaster = new this.THREE.Raycaster();
        raycaster.setFromCamera(this._ndcFromEvent(event), this.camera);
        const hits = raycaster.intersectObject(this.gizmoGroup, true);
        for (const hit of hits) {
            if (hit.object && hit.object.userData && hit.object.userData.dragKind) {
                return hit.object.userData.dragKind;
            }
        }
        return null;
    }

    _resize() {
        const rect = this.el.viewport.getBoundingClientRect();
        const width = Math.max(rect.width, 1);
        const height = Math.max(rect.height, 1);
        this.renderer.setSize(width, height, false);
        this.camera.aspect = width / height;
        this.camera.updateProjectionMatrix();
    }

    /**
     * 空间方位球（右上角，类 Blender 导航球）：实现在 three_compass_overlay.js
     * （可复用模块）。独立小场景只画方位轴，叠加相机姿态每帧与主视图同步
     * （从注视点看向相机方向），拖拽/滚轮/对话改机位时实时跟转。方位口径与
     * 对话调整的罗盘约定一致（默认北=-Z、东=+X、上=+Y；GLB 环境加载后按
     * _worldCompassBasis 场景元数据轴向重建，见 _syncCompassBasis）。渲染在
     * 主画布透明叠加，不占额外 DOM；圆环底框是模板里的 .spatial3d-compass。
     */
    _renderCompass(target) {
        const anchor = this.el.compass;
        if (!anchor || !this.THREE) return;
        if (!this._compass) {
            this._compass = createCompassOverlay({
                THREE: this.THREE,
                renderer: this.renderer,
                viewport: this.el.viewport,
                anchor,
                basis: this._worldCompassBasis,
            });
        }
        this._compass.render(this.camera, target);
    }

    /** 方位球轴向随场景朝向元数据更新（GLB 墙名解析；null = 默认轴向）。 */
    _syncCompassBasis() {
        if (this._compass) this._compass.setBasis(this._worldCompassBasis);
    }

    _animate() {
        this.rafId = requestAnimationFrame(() => this._animate());
        const rect = this.el.viewport.getBoundingClientRect();
        const width = Math.max(rect.width, 1);
        const height = Math.max(rect.height, 1);

        this.renderer.setScissorTest(false);
        this.renderer.setViewport(0, 0, width, height);
        this.renderer.clear();
        const { theta, phi, radius } = this.orbit;
        const target = this.orbit.target || new this.THREE.Vector3(0, 0.8, 0);
        this.camera.position.set(
            target.x + radius * Math.sin(phi) * Math.sin(theta),
            target.y + radius * Math.cos(phi),
            target.z + radius * Math.sin(phi) * Math.cos(theta),
        );
        this.camera.lookAt(target);
        if (this.gizmoGroup) this.gizmoGroup.visible = !this._viewingShot;
        this.renderer.render(this.scene, this.camera);

        // 镜头视角画中画：用本镜 setCamera 的相机从机位看向场景
        // （画幅跟随故事板 workflowRatio：9:16 竖屏故事板 PiP 亦为竖屏；
        //  机位 gizmo 是编辑辅助，进镜头画面会误导——渲染前隐藏，主视图还原）
        if (this.shotCamera) {
            const pipW = Math.max(Math.round(width * 0.3), 120);
            const pipH = Math.round(pipW / previewAspect());
            const margin = 12;
            this.shotCamera.aspect = pipW / pipH;
            this.shotCamera.updateProjectionMatrix();
            if (this.gizmoGroup) this.gizmoGroup.visible = false;
            this.renderer.setClearColor(0x101826, 0.92);
            this.renderer.setScissorTest(true);
            this.renderer.setViewport(width - pipW - margin, margin, pipW, pipH);
            this.renderer.setScissor(width - pipW - margin, margin, pipW, pipH);
            this.renderer.clear(true, true, false);
            this.renderer.render(this.scene, this.shotCamera);
            this.renderer.setScissorTest(false);
            this.renderer.setClearColor(0x000000, 0);
            this.renderer.setViewport(0, 0, width, height);
            if (this.gizmoGroup) this.gizmoGroup.visible = !this._viewingShot;
        }

        // 空间方位球：必须在主场景/画中画都渲完之后叠加，否则会被全屏重绘覆盖
        this._renderCompass(target);
    }

    _disposeObject(obj) {
        obj.traverse((node) => {
            // GLB 人偶的 geometry/贴图与模板共享（SkeletonUtils.clone 不复制几何体，
            // 材质是克隆但 material.map 仍是模板贴图）——带 isGlbMannequin 标记的节点
            // 跳过 geometry 与 map 的销毁，只 dispose 每偶独立克隆的材质。
            // 程序化人偶几何体/贴图每偶独立，照常 dispose。
            const isGlbMannequin = node.userData && node.userData.isGlbMannequin;
            // 场景级布景克隆（isWorldClone）：geometry/material 全部与
            // location 世界模板共享，只 remove 不 dispose（模板复用中）
            const isWorldClone = node.userData && node.userData.isWorldClone;
            if (isWorldClone) return;
            // GLB 场景环境（isEnvGlb）：geometry 与材质均模板共享
            // （loadEnvGLB 模板缓存 + clone），全部跳过
            const isEnvGlb = node.userData && node.userData.isEnvGlb;
            if (isEnvGlb) return;
            if (node.geometry && !isGlbMannequin) node.geometry.dispose();
            const materials = Array.isArray(node.material) ? node.material : [node.material];
            for (const material of materials) {
                if (!material) continue;
                if (material.map && !isGlbMannequin) material.map.dispose();
                material.dispose();
            }
        });
    }

    /** 观察焦点与视野半径：取实体/机位的包围盒中心（GLB 环境异步加载完成后重算）。 */
    _frameWorld() {
        const box = new this.THREE.Box3().setFromObject(this.worldGroup);
        const center = box.isEmpty() ? new this.THREE.Vector3(0, 0.8, 0) : box.getCenter(new this.THREE.Vector3());
        const size = box.isEmpty() ? 4 : box.getSize(new this.THREE.Vector3()).length();
        this.orbit.target = center;
        this.orbit.radius = Math.min(Math.max(size * 1.1, 3.5), 22);
        this._contentRadius = Math.min(Math.max(size * 0.35, 2.2), 12);
    }

    show(index) {
        const total = this.previews.length;
        if (!total) return;
        // 切镜前先保存上一镜挂起的机位修改（保存按 this.index 定位，必须先落盘）
        this._flushSaveCamera();
        this.index = (index + total) % total;
        const preview = this.previews[this.index];

        if (this.worldGroup) {
            this._disposeObject(this.worldGroup);
            this.scene.remove(this.worldGroup);
        }
        this.shotCamera = null;
        this.shotCameraInfo = null;
        this.replayCtx = null;
        if (this.el.propTip) this.el.propTip.hidden = true;
        this.gizmoGroup = null;
        this._prevCameraInfo = null;
        this._chainInfo = null;
        // 方位球随镜重建：切镜先清轴向（GLB 环境 settle 后再按元数据重建）
        this._worldCompassBasis = null;
        this._syncCompassBasis();

        let replayCtx = null;
        let chainStart = this.index;
        let chainLength = 1;
        if (isCodePreview(preview)) {
            // three.js 代码方案：重放序列内 startScene → 本镜的代码链
            // （新拆分产物带 world_code 时 replayToIndex 内部走
            // 「location 世界 ⊕ 段内增量链」合成，worldGroup 从缓存克隆）
            const replay = replayToIndex(this.THREE, this.previews, this.index, this.actorColors || actorColorMap);
            replayCtx = replay.ctx;
            chainStart = replay.chainStart;
            chainLength = replay.chainLength;
            this.worldGroup = replayCtx.root;
            this.replayCtx = replayCtx;
            this._chainInfo = { chainStart, chainLength };
            this.shotCamera = replayCtx.shotCamera;
            this.shotCameraInfo = normalizeCamera(replayCtx.cameraInfo);
            this.gizmoGroup = makeCameraGizmoFromInfo(this.THREE, this.shotCameraInfo, previewAspect());
            // 上一镜机位幽灵视锥：越轴只有同时看到相邻两镜机位才看得出来
            // （three_axis 判定 + 后端 axis_crossing 诊断的配套可视化）。
            this._prevCameraInfo = prevShotCamera(this.previews, this.index);
            if (this._prevCameraInfo) {
                this.gizmoGroup.add(makePrevCameraGizmo(this.THREE, this._prevCameraInfo, previewAspect()));
            }
            // 双锚点机位标记（§5.1 只读展示：场景库照片/桶图的拍摄点）
            const anchors = replayCtx.anchors || {};
            for (const name of ['default', 'opposite']) {
                const gizmo = makeAnchorGizmo(this.THREE, name, anchors[name]);
                if (gizmo) this.gizmoGroup.add(gizmo);
            }
            this.worldGroup.add(this.gizmoGroup);
        } else {
            this.worldGroup = buildWorldGroup(this.THREE, preview.three_scene, this.actorColors || actorColorMap);
        }
        this.scene.add(this.worldGroup);

        // 有本镜机位时，主视图对准 setCamera，切镜才能看到膝盖特写和中景的差别。
        // 没有机位时才退回整场包围盒。拖动或滚轮会离开这个对准。
        // （包围盒分支收敛到 _frameWorld：GLB 环境异步加载完成后按新包围盒重定取景；
        //  _contentRadius 两分支都要新鲜——相机预设离它取轨道半径）
        const box = new this.THREE.Box3().setFromObject(this.worldGroup);
        const size = box.isEmpty() ? 4 : box.getSize(new this.THREE.Vector3()).length();
        this._contentRadius = Math.min(Math.max(size * 0.35, 2.2), 12);
        if (this.shotCameraInfo && this.shotCameraInfo.eye && this.shotCameraInfo.target) {
            this._frameOrbitToShot(this.shotCameraInfo);
        } else {
            this._frameWorld();
            this._viewingShot = false;
            this.camera.fov = 45;
            this.camera.updateProjectionMatrix();
        }

        this.el.title.textContent = `${preview.title || '分镜'}`;
        // 空镜诊断（_refreshDiagnostics 内计算并渲染，含角标）
        this._cameraDiag = null;
        this._syncBadge();
        // 缺 3D 空间代码的镜（见 markMissingThreeCode）：视口顶部常驻警示，
        // 别让旧布局示意图被当成真实 3D 空间
        this.el.missingCode.hidden = !preview.missing_three_code;
        this.el.pos.textContent = `${this.index + 1} / ${total}`;
        this.el.prev.disabled = total <= 1;
        this.el.next.disabled = total <= 1;
        this.el.entities.innerHTML = entitiesHtml(preview, replayCtx);
        this.el.legend.innerHTML = legendHtml(preview, replayCtx, this.actorColors || actorColorMap);
        this._refreshSpatialPromptSection(preview);
        if (isCodePreview(preview)) {
            this.el.code.hidden = false;
            this.el.code.innerHTML = codeHtml(preview, chainStart, chainLength, total);
        } else {
            this.el.code.hidden = true;
        }
        this.el.diagnostics.innerHTML = diagnosticsHtml(preview, replayCtx, this._computeCameraDiag(), actorColorWarnings, this._envOcclusionWarnings());

        // 机位编辑（手动 + 对话）仅代码方案分镜可用
        const editable = isCodePreview(preview) && !!this.shotCameraInfo;
        this.el.camctl.hidden = !editable;
        this.el.chat.hidden = !editable;
        // 重新生成 3D 场景同样仅代码方案分镜可用（无代码分镜走补建链路）
        this.el.regenBtn.hidden = !isCodePreview(preview);
        if (editable) {
            this.el.camctl.innerHTML = camControlHtml(this.shotCameraInfo);
            this._syncCamSliders();
        }
        this._refreshChatModelOptions();
        this.el.chatNote.hidden = true;
        // PiP 边框与实际渲染画幅一致（9:16 竖屏故事板 → 竖长条画中画）
        const ar = previewAspect();
        this.el.pip.style.aspectRatio = String(ar);
        this.el.pip.hidden = !this.shotCamera;
        if (this.el.loading) this.el.loading.hidden = true;
        // 记下初始布局必须用落库代码（_fullPrompt.three_scene_code）。
        // 预览响应里的 code 可能被站位碰撞改过，不能当作「初始」。
        if (isCodePreview(preview)) this._rememberInitialCode(preview);
        this._syncInitialButton();
        // [shot-conformity] 独立模块挂点：渲染「成图一致性审查」面板并向服务端对账
        mountShotConformityPanel(this.el.conformityPanel, this.el.conformityBtn, preview);
        // GLB 环境异步加载：显示 loading，全部 settle 后重定取景并刷新诊断
        if (replayCtx && replayCtx.envPending && replayCtx.envPending.length) {
            this._awaitEnvGroups(replayCtx);
        } else {
            // 无挂起加载（环境已缓存/无 GLB）：就地解析一次方位球轴向
            this._worldCompassBasis = this._collectWorldCompass();
            this._syncCompassBasis();
        }
    }

    /**
     * 等待 loadEnv 异步任务：clone 已挂入 worldGroup（下一帧 rAF 即渲染），
     * 这里只按新包围盒重定取景、刷新诊断（环境加载失败会进 replayErrors）。
     * 加载中切镜或关闭预览则放弃回调（stale 守卫）。
     */
    _awaitEnvGroups(replayCtx) {
        const session = this;
        if (this.el.loading) this.el.loading.hidden = false;
        Promise.allSettled(replayCtx.envPending).then(() => {
            if (activePreview !== session || session.replayCtx !== replayCtx) return;
            if (session.el.loading) session.el.loading.hidden = true;
            session._frameWorld();
            // 环境网格就位后解析世界朝向元数据（墙_北/墙_东），方位球按真实
            // 轴向重建；对话调整站位时随 world_compass 一并上传服务端
            session._worldCompassBasis = session._collectWorldCompass();
            session._syncCompassBasis();
            // 环境网格就位后统一重刷诊断：重定取景 + 空镜校验 + 机位遮挡自检 + 角标
            session._refreshDiagnostics();
        });
    }

    destroy() {
        // 幂等防重入：按自身已销毁标志判断，而非比对 activePreview——历史上
        // 双击入口曾在 activePreview 赋值前的多个 await 间穿透产生「孤儿会话」
        // （activePreview 被后开的会话顶掉），比对式守卫会让孤儿会话的遮罩/
        // 监听永远无法清理（冻结全屏遮罩锁死页面，2026-12-09 审查 H3）。
        // 现入口已加 openingPreview 防重入；本标志同时保证任何历史孤儿也能
        // 自行清理：Escape/× 命中孤儿自身的监听即可关掉它。
        if (this._destroyed) return;
        this._destroyed = true;
        if (activePreview === this) activePreview = null;
        // 关闭前落盘挂起的机位修改（fire-and-forget，请求自身处理失败提示）
        this._flushSaveCamera();
        clearTimeout(this._chatNoteTimer);
        cancelAnimationFrame(this.rafId);
        document.removeEventListener('keydown', this._onKey);
        window.removeEventListener('mousemove', this._onMove);
        window.removeEventListener('mouseup', this._onUp);
        window.removeEventListener('resize', this._onResize);
        if (this.worldGroup) this._disposeObject(this.worldGroup);
        if (this._compass) {
            this._compass.dispose();
            this._compass = null;
        }
        this.renderer.dispose();
        this.overlay.remove();
    }
}

/** 打开分镜 3D 空间预览（入口：分镜卡片「3D 空间」按钮 / 成图审查角标）。 */
export async function openSpatial3dPreview(sceneId) {
    // 所有入口（卡片、审查对比弹窗等）统一兜底：能力位关闭时不加载预览。
    if (!isSpatialGenerationAvailable()) {
        showToast(i18nT('msg_spatial_community_locked', '3D 空间为商业版功能，社区版/开源版暂不可用'), 'info');
        return;
    }
    // 防重入必须用独立标志：activePreview 要等 fetch 预览/加载 THREE/预载人偶
    // 模板等多个 await 之后才赋值，双击会两次穿过 `if (activePreview)` 检查，
    // 后开会话顶掉 activePreview、先开会话变孤儿（destroy 守卫使其永不清理，
    // 冻结遮罩锁死页面，2026-12-09 审查 H3）。
    if (activePreview || openingPreview) return;
    openingPreview = true;
    try {
        await _openSpatial3dPreviewInner(sceneId);
    } finally {
        openingPreview = false;
    }
}

async function _openSpatial3dPreviewInner(sceneId) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    if (!scene || !state.storyboardId) return;

    let previews;
    try {
        previews = await fetchSpatialPreviews(state.storyboardId);
    } catch (error) {
        showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ac366e90e496") : "获取空间预览失败"), 'error');
        return;
    }
    if (!previews.length) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_27dd524f01dc") : "当前故事板没有分镜携带空间数据（需效果模式拆分）"), 'error');
        return;
    }
    let startIndex = previews.findIndex((item) => item.scene_id === sceneId);
    if (startIndex < 0) {
        // 缓存里没有这个镜（重新拆分后分镜 id 全变 / 缓存过期）：强制重拉
        // 一次再找。仍找不到时明确提示，绝不静默回退到第一条——旧版
        // Math.max(0, findIndex) 让分镜 3/4/5 显示同一条旧预览（真机案例）。
        try {
            previews = await fetchSpatialPreviews(state.storyboardId, { forceRefresh: true });
            startIndex = previews.findIndex((item) => item.scene_id === sceneId);
        } catch (error) {
            showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ac366e90e496") : "获取空间预览失败"), 'error');
            return;
        }
        if (startIndex < 0) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1f8f35b4f3bc") : "该分镜没有 3D 空间数据（数据可能已过期，请刷新页面后重试）"), 'error');
            return;
        }
    }
    try {
        const THREE = await loadThree();
        // GLB 人偶模板预载（与导演台同款形象；失败回退程序化人偶不阻塞打开）
        await ensureMannequinTemplate();
        activePreview = new Spatial3dSession(THREE, previews, startIndex);
    } catch (error) {
        showToast(error.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_8f284fe72eb1") : "3D 预览初始化失败"), 'error');
    }
}
