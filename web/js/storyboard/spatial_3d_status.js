// 异步 3D 生成状态（storyboard_spatial_prompt_plan.md P4）。
// 数据源：GET /storyboard/{id}/spatial-3d-status（P2 状态接口）。
// - 每镜徽标：未生成（idle）/ 生成中（running）/ 失败（failed）；就绪不占徽标；
// - 故事板级「3D 生成中 n/m」：renderGridInner 顶部进度条（state.spatial3dStatus）。
// 轮询策略：仅当板内存在「有 spatial_prompt 但无 three_scene_code」的分镜时
// 以 15s 固定节奏拉取；全板就绪/失败（无 pending/running）即停，分镜数据变化
// （loadStoryboardData 后）由 bootstrap 再次 start。
import state from './state.js';
import * as api from './api.js';

// 不直接 import render.js（会与 render → 本模块的徽标依赖形成循环）：状态
// 变化后派发全局事件，由 bootstrap 统一监听并做局部刷新。
const STATUS_UPDATED_EVENT = 'spatial3d-status-updated';

const POLL_MS = 15000;
let timer = 0;

function sceneCode(scene) {
    const prompt = scene && (scene._fullPrompt || scene.promptJson);
    return String((prompt && prompt.three_scene_code) || '').trim();
}

function sceneSpatialPrompt(scene) {
    const prompt = scene && (scene._fullPrompt || scene.promptJson);
    return String((prompt && prompt.spatial_prompt) || '').trim();
}

/** 故事板是否处于异步 3D 管线（存在「有空间意图但无代码」的镜）。 */
export function spatial3dPipelineActive() {
    return (state.scenes || []).some(
        (scene) => sceneSpatialPrompt(scene) && !sceneCode(scene),
    );
}

/** 拉一次状态并落 state.spatial3dStatus；返回是否仍有 pending/running。 */
export async function refreshSpatial3dStatus() {
    if (!state.storyboardId || !spatial3dPipelineActive()) {
        state.spatial3dStatus = null;
        return false;
    }
    try {
        const data = await api.getSpatial3dStatus(state.storyboardId);
        state.spatial3dStatus = data || null;
    } catch (error) {
        // 状态接口失败不影响主流程（徽标退化为静态「未生成」口径）
        return true;
    }
    const shots = (state.spatial3dStatus && state.spatial3dStatus.shots) || {};
    const busy = Object.values(shots).some(
        (value) => value === 'pending' || value === 'running',
    );
    return busy;
}

async function tick() {
    const busy = await refreshSpatial3dStatus();
    window.dispatchEvent(new CustomEvent(STATUS_UPDATED_EVENT));
    if (!busy) stopSpatial3dStatusPolling();
}

/** 页面装载 / 分镜数据变化后调用：有 pending 镜才起轮询。 */
export async function startSpatial3dStatusPolling() {
    stopSpatial3dStatusPolling();
    if (!spatial3dPipelineActive()) return;
    const busy = await refreshSpatial3dStatus();
    window.dispatchEvent(new CustomEvent(STATUS_UPDATED_EVENT));
    if (!busy) return;
    timer = setInterval(tick, POLL_MS);
}

export function stopSpatial3dStatusPolling() {
    if (timer) {
        clearInterval(timer);
        timer = 0;
    }
}

/** 本镜 3D 徽标（新 schema：有 spatial_prompt 的镜；旧板走缺代码徽标口径）。 */
export function spatial3dBadgeHtml(scene) {
    const hasPrompt = Boolean(sceneSpatialPrompt(scene));
    const hasCode = Boolean(sceneCode(scene));
    if (hasCode) return '';
    if (!hasPrompt) return '';
    const shots = (state.spatial3dStatus && state.spatial3dStatus.shots) || {};
    const shotState = shots[String(scene && scene.id)] || 'pending';
    if (shotState === 'running') {
        return `<span class="status running" title="3D 空间正在后台生成（机位与站位）">3D 生成中</span>`;
    }
    if (shotState === 'failed') {
        return `<span class="status failed" title="3D 空间生成失败：可打开 3D 预览点「重新生成3D场景」重试">3D 失败</span>`;
    }
    return `<span class="status idle" title="3D 空间待后台生成（空间提示词已就绪）">3D 未生成</span>`;
}

/** 故事板级进度行（renderGridInner 顶部）：「3D 生成中 n/m」。 */
export function spatial3dProgressHtml() {
    const status = state.spatial3dStatus;
    const task = status && status.task;
    if (!task) return '';
    const total = Number(task.total_shots) || 0;
    const done = Number(task.done_shots) || 0;
    const failed = Number(task.failed_shots) || 0;
    if (total <= 0) return '';
    const isRunning = String(task.status) === 'running' || String(task.status) === 'queued';
    if (!isRunning) return '';
    return `
        <div class="spatial3d-progress" data-spatial3d-progress>
            <span class="status running">3D 生成中 ${done}/${total}${failed > 0 ? ` · 失败 ${failed}` : ''}</span>
        </div>`;
}
