/**
 * 场景宽幅环境参考图（21:9 球面展开全景风格）生图前兜底 ensure。
 *
 * 主路径是场景照片落库时的后台预生成；本模块只兜底「点生图时还没好」：
 * 首次调 ensure 触发后台生成并短轮询，后续轮询只读状态（trigger=false）不重复触发；
 * 沿用顶视图的等待预算（PHOTO_TOPVIEW_WAIT_TIMEOUT_MS / PHOTO_TOPVIEW_POLL_INTERVAL_MS）。
 * 后台未在生成（失败/预检跳过）、超时、网络异常、disabled 一律放行——本次不加宽幅图，绝不阻断生图。
 */
import { ensureLocationSceneWide } from './api.js';
import {
    PHOTO_TOPVIEW_POLL_INTERVAL_MS,
    PHOTO_TOPVIEW_WAIT_TIMEOUT_MS,
    sceneLocationId,
} from './photo_topview_cache.js';

export { sceneLocationId };

const _inflightByLocation = new Map();

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * 按 locationId ensure 场景宽幅环境图（同 location 并发调用共享同一 Promise）。
 * 首次请求触发后台生成；后续短轮询只读状态（trigger=false），后台未在生成即提前放行。
 * 返回 { status: 'ready'|'generating'|'disabled'|'skipped', url? }，绝不抛错。
 */
export function ensureSceneWideForLocation(locationId) {
    const key = String(locationId || '').trim();
    if (!key) return Promise.resolve({ status: 'skipped' });
    if (_inflightByLocation.has(key)) return _inflightByLocation.get(key);
    const run = (async () => {
        try {
            const first = await ensureLocationSceneWide(key);
            if (!first || typeof first !== 'object') return { status: 'skipped' };
            if (first.status === 'ready') return { status: 'ready', url: first.url || '' };
            if (first.status === 'disabled') return { status: 'disabled' };
            if (first.status !== 'generating') return { status: 'skipped' };
            const deadline = Date.now() + PHOTO_TOPVIEW_WAIT_TIMEOUT_MS;
            while (Date.now() < deadline) {
                await sleep(PHOTO_TOPVIEW_POLL_INTERVAL_MS);
                const next = await ensureLocationSceneWide(key, { trigger: false });
                if (!next || typeof next !== 'object') return { status: 'skipped' };
                if (next.status === 'ready') return { status: 'ready', url: next.url || '' };
                if (next.status === 'disabled') return { status: 'disabled' };
                // 后台已结束但未产出可用图（失败/预检跳过）：不空等也不重复触发，直接放行
                if (next.status !== 'generating') return { status: 'skipped' };
            }
            return { status: 'generating' };
        } catch (error) {
            console.warn(`[scene-wide] location=${key} ensure 失败（放行，本次不加宽幅图）:`, error);
            return { status: 'skipped' };
        }
    })();
    _inflightByLocation.set(key, run);
    run.finally(() => {
        if (_inflightByLocation.get(key) === run) _inflightByLocation.delete(key);
    });
    return run;
}

/** 单镜入口：分镜未关联 location 时返回 skipped（放行）。 */
export async function ensureSceneWideForScene(sceneId) {
    try {
        const locationId = sceneLocationId(sceneId);
        if (!locationId) return { status: 'skipped' };
        return await ensureSceneWideForLocation(locationId);
    } catch (error) {
        console.warn(`[scene-wide] scene=${sceneId} ensure 失败（放行）:`, error);
        return { status: 'skipped' };
    }
}

/**
 * 批量入口：按 location 去重后**并行** ensure（同场景多镜不重复触发，也不串行累加等待）。
 * 收分镜 id 数组，返回 { ready, generating, skipped, disabled, total }。
 */
export async function ensureSceneWidesQuiet(sceneIds) {
    const stats = { ready: 0, generating: 0, skipped: 0, disabled: 0, total: 0 };
    const seen = new Set();
    const tasks = [];
    for (const sceneId of sceneIds || []) {
        const locationId = sceneLocationId(sceneId);
        if (!locationId || seen.has(locationId)) continue;
        seen.add(locationId);
        stats.total += 1;
        tasks.push(ensureSceneWideForLocation(locationId));
    }
    const results = await Promise.all(tasks);
    for (const result of results) {
        const status = result && result.status;
        if (status === 'ready') stats.ready += 1;
        else if (status === 'generating') stats.generating += 1;
        else if (status === 'disabled') stats.disabled += 1;
        else stats.skipped += 1;
    }
    return stats;
}
