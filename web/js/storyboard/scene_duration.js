import { formatDuration } from './adapters.js';

export const SCENE_DURATION_PRESETS = Object.freeze([1, 2, 3, 4, 5, 6, 8, 10, 15]);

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
