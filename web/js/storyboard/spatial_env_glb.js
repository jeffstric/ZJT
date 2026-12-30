/**
 * 分镜 3D 空间预览的 GLB 场景环境（Blender 建模的真实房间）。
 *
 * 背景：three_scene_code 的空间序列首镜原以 makeStage 体块盒表达场景，
 * 预览只有"盒子+人偶"的示意感。本模块把 Blender 项目建模导出的真实房间
 * GLB 接入同一重放沙箱：沙箱 helper `loadEnv('场景名')` 加载注册表里的
 * GLB 替换体块环境，人偶/机位/增量重放逻辑不变（环境在 startScene 时
 * 加载一次，序列内后续镜天然复用，与"增量镜禁止重建"契约一致）。
 *
 * 设计对齐 spatial_mannequin_glb.js：
 * - GLTFLoader 懒注入（/assets/vendor/three-examples/loaders/GLTFLoader.js，
 *   经典 script，挂 window.THREE.GLTFLoader，与 three.min.js r128 配套）；
 * - URL 级模板缓存：同一 GLB 只 fetch/解析一次，每镜拿到的是共享
 *   geometry/material 的 clone（Object3D.clone 默认不复制几何体）；
 * - dispose 契约：clone 整棵子树打 userData.isEnvGlb 标记，预览销毁
 *   （_disposeObject / disposeChildren）跳过标记节点的 geometry 与材质
 *   ——它们属于共享模板，dispose 会破坏后续镜头的缓存；
 * - 加载失败不抛断言：返回 reject，调用方记入诊断（replayErrors），
 *   缓存不保留失败结果（下次调用可重试，临时缺文件可自愈）。
 *
 * 坐标约定：Blender GLB 导出为 Y-up、米制、地面板 y=0，与沙箱契约
 * （Y-up / 地面 y=0 / 单位约米）一致，不做归一化变换。
 */

const GLTF_LOADER_SRC = `/assets/vendor/three-examples/loaders/GLTFLoader.js${window.__STATIC_VERSION ? `?v=${window.__STATIC_VERSION}` : ''}`;

/**
 * 场景环境注册表：剧本场景（location）中文名 → GLB 静态资源路径。
 * GLB 由 Blender 项目导出（web_editor 场景同源），放置于 web/assets/scenes/。
 * 注册表是兜底默认值：拆分/补全的 prompt 已由后端 location.glb_url
 * 动态注入清单（loadEnv 直接给 URL，resolveEnvUrl 直通；见设计文档 §29）。
 */
export const ENV_GLB_REGISTRY = {
    '夏朋捷府邸门厅': '/assets/scenes/xiapengjie_hall.glb',
    '维多利亚客厅': '/assets/scenes/victorian_room.glb',
    '贝克街221B卧室': '/assets/scenes/baker_221b_bedroom.glb',
};

/**
 * 解析环境标识：
 * - http(s):// 或 / 开头的字符串按 URL 直通（调试/临时资源）；
 * - 其余按注册表场景名查询；未注册返回 null（调用方记诊断并回退体块）。
 */
export function resolveEnvUrl(nameOrUrl) {
    const key = String(nameOrUrl == null ? '' : nameOrUrl).trim();
    if (!key) return null;
    if (/^(https?:)?\/\//i.test(key) || key.startsWith('/')) return key;
    return ENV_GLB_REGISTRY[key] || null;
}

// ============ GLTFLoader 懒注入（幂等） ============

let loaderInjecting = null;

function injectScript(src) {
    return new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = src;
        script.onload = () => resolve();
        script.onerror = () => reject(new Error(`脚本加载失败: ${src}`));
        document.head.appendChild(script);
    });
}

/** 确保 THREE.GLTFLoader 可用；已存在则立即 resolve。失败后允许重试。 */
export function ensureEnvGlbLoader(THREE) {
    if (THREE && THREE.GLTFLoader) return Promise.resolve();
    if (!loaderInjecting) {
        loaderInjecting = injectScript(GLTF_LOADER_SRC).then(() => {
            if (!THREE.GLTFLoader) throw new Error('GLTFLoader 注入后不可用');
        }).catch((error) => {
            loaderInjecting = null;
            throw error;
        });
    }
    return loaderInjecting;
}

// ============ 模板缓存与克隆 ============

/** url → Promise<模板 Group>；失败即清除缓存条目（下次可重试）。 */
const templateCache = new Map();

function loadTemplateOnce(THREE, url) {
    return ensureEnvGlbLoader(THREE).then(() => new Promise((resolve, reject) => {
        new THREE.GLTFLoader().load(url, resolve, undefined, reject);
    })).then((gltf) => {
        if (!gltf || !gltf.scene) throw new Error(`GLB 无场景根节点: ${url}`);
        return gltf.scene;
    });
}

/**
 * 加载（或复用缓存的）场景环境 GLB，返回可直接挂入场景的 clone。
 * clone 共享模板 geometry/material（轻量），整棵子树打 isEnvGlb 标记
 * 供预览 dispose 契约跳过共享资源。
 */
export function loadEnvGLB(THREE, url) {
    let entry = templateCache.get(url);
    if (!entry) {
        entry = loadTemplateOnce(THREE, url).catch((error) => {
            templateCache.delete(url);
            throw error;
        });
        templateCache.set(url, entry);
    }
    return entry.then((template) => {
        const clone = template.clone(true);
        clone.traverse((node) => { node.userData.isEnvGlb = true; });
        return clone;
    });
}

/** 测试/调试用：清空模板缓存。 */
export function clearEnvTemplateCache() {
    templateCache.clear();
}

/**
 * 3D 场景世界元数据朝向 → 罗盘基向量（纯几何，无 THREE 依赖）。
 *
 * centers：{north:[x,z], south:[x,z], east:[x,z], west:[x,z]} 各墙中心
 * 世界坐标（缺项允许，至少两墙才计算）。房间中心取可用墙中心均值；
 * 北方向单位向量 = normalize(北墙中心 - 房间中心)，东方向同理。
 * 返回 {north:[x,z], east:[x,z]} 或 null（墙不足/向量退化）。
 */
export function compassFromWallCenters(centers) {
    const src = centers || {};
    const valid = Object.values(src).filter(
        (c) => Array.isArray(c) && Number.isFinite(c[0]) && Number.isFinite(c[1]),
    );
    if (valid.length < 2) return null;
    let cx = 0;
    let cz = 0;
    for (const [x, z] of valid) {
        cx += x;
        cz += z;
    }
    cx /= valid.length;
    cz /= valid.length;
    const unit = (c) => {
        // 缺项/脏数据防护：north/east 缺失或非有限数直接判退化
        if (!Array.isArray(c) || !Number.isFinite(c[0]) || !Number.isFinite(c[1])) return null;
        const dx = c[0] - cx;
        const dz = c[1] - cz;
        const n = Math.hypot(dx, dz);
        return n < 1e-6 ? null : [dx / n, dz / n];
    };
    const north = unit(src.north);
    const east = unit(src.east);
    if (!north || !east) return null;
    return { north, east };
}

/**
 * 截图/快照链路渲染前等待 loadEnv 异步环境任务 settle（与预览弹窗
 * _awaitEnvGroups 同契约，但不重定取景——截图机位由代码 setCamera 或
 * 渲染时包围盒决定，等完环境再算即自动含房间）。
 *
 * loadEnv 把 GLB 加载任务挂 ctx.envPending，同步渲染永远跑在微任务之前：
 * GLB 绑定场景的预生成截图必然缺房间（2026-12-18 CDP 实测坐实，故事板9
 * scene 147：before=人偶+空网格，after=等 envPending 后房间在位）。
 * fail-open：无挂起任务（非 GLB 场景/加载失败）立即返回，零行为变化。
 * 超时 fail-open：等待超过 ENV_AWAIT_TIMEOUT_MS（网络卡住）不再等，按缺房间继续
 * 渲染，并在 ctx.envAwaitTimedOut 置位——调用方据此不落渲染契约版本，下一次
 * ensure 重拍自愈（否则一张超时空帧会被 ver 门永久当成新鲜）。
 */
export const ENV_AWAIT_TIMEOUT_MS = 8000;

export async function awaitEnvGroups(ctx, timeoutMs = ENV_AWAIT_TIMEOUT_MS) {
    if (ctx && typeof ctx === 'object') ctx.envAwaitTimedOut = false;
    const pending = (ctx && Array.isArray(ctx.envPending) && ctx.envPending.length)
        ? ctx.envPending
        : null;
    if (!pending) return ctx;
    let timer = null;
    const timeout = new Promise((resolve) => {
        timer = setTimeout(() => {
            if (ctx && typeof ctx === 'object') ctx.envAwaitTimedOut = true;
            resolve();
        }, timeoutMs);
    });
    try {
        await Promise.race([Promise.allSettled(pending), timeout]);
    } finally {
        clearTimeout(timer);
    }
    return ctx;
}