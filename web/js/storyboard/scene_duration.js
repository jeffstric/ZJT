import { formatDuration } from './adapters.js';

/** 无模型档位数据时的常用档位（模型列表未就绪 / 对口型分镜兜底） */
export const SCENE_DURATION_PRESETS = Object.freeze([1, 2, 3, 4, 5, 6, 8, 10, 15]);

/** 规范化模型时长档位：正数取整、去重、升序；无有效档位返回 [] */
function normalizeDurationTiers(supportedDurations) {
    const list = Array.isArray(supportedDurations) ? supportedDurations : [];
    const nums = list
        .map(value => Number(value))
        .filter(value => Number.isFinite(value) && value > 0)
        .map(value => Math.round(value));
    return [...new Set(nums)].sort((a, b) => a - b);
}

/**
 * 下拉可选档位：优先用模型实际支持的档位（生效实现方口径），
 * 无模型档位时回退常用档位。避免给出模型生成不出来的时长（如 MiniMax H3 默认实现方的 15 秒）。
 */
export function getSceneDurationPresets(supportedDurations) {
    const tiers = normalizeDurationTiers(supportedDurations);
    return tiers.length ? tiers : [...SCENE_DURATION_PRESETS];
}

/** 模型时长上限（秒）；无模型档位时返回 null（不限制） */
export function getSceneDurationMax(supportedDurations) {
    const tiers = normalizeDurationTiers(supportedDurations);
    return tiers.length ? tiers[tiers.length - 1] : null;
}

/** 模型时长下限（秒）；无模型档位时返回 null（不限制） */
export function getSceneDurationMin(supportedDurations) {
    const tiers = normalizeDurationTiers(supportedDurations);
    return tiers.length ? tiers[0] : null;
}

export function parseSceneDuration(value) {
    const text = String(value ?? '').trim();
    if (!text) return null;
    const seconds = Number(text);
    if (!Number.isFinite(seconds) || seconds < 0) return null;
    return Math.round(seconds * 1000) / 1000;
}

export function formatSceneDurationInput(value) {
    const seconds = parseSceneDuration(value);
    return seconds === null ? '' : String(seconds);
}

export function applySceneDuration(scene, duration) {
    scene.duration = duration;
    scene.durationLabel = formatDuration(duration);
    if (scene.raw && typeof scene.raw === 'object') {
        scene.raw.duration = duration;
    }
}

export function syncSceneDurationOptions(combobox, duration) {
    combobox?.querySelectorAll?.('[data-scene-duration]').forEach(option => {
        const selected = Number(option.dataset.sceneDuration) === Number(duration);
        option.classList.toggle('active', selected);
        option.setAttribute('aria-selected', String(selected));
    });
}
