import state from './state.js';
import { normalizePagedList } from './adapters.js';
import { t } from './utils.js';

const API_BASE = '/api/storyboard';

/**
 * 统一认证错误处理（分级）。
 * - 确证 token 无效（token_expired / TOKEN_EXPIRED / invalid_auth_token）：清理本地凭证并跳转首页登录页；
 * - 缺 token 或无可识别 code 的 401：本地仍有 token 时不清不跳（多标签页/误报场景保护），无 token 才跳登录。
 * @param {number} status HTTP 状态码
 * @param {object} data 响应体
 * @returns {boolean} 是否已按认证错误处理
 */
export function handleAuthError(status, data = {}) {
    const errorCode = data.error_code
        || (data.error && String(data.error).toUpperCase() === 'TOKEN_EXPIRED' ? 'TOKEN_EXPIRED' : '');
    // 确证 token 无效：服务端明确判定（源头 error_code 打标）
    const isConfirmedInvalid = !!data.token_expired
        || errorCode === 'TOKEN_EXPIRED'
        || errorCode === 'invalid_auth_token';

    if (!isConfirmedInvalid) {
        // 缺 token / 无可识别 code 的 401：本地仍有 token 时不清不跳
        // （多标签页/误报保护）。兼容期 logged_in 单独不算完整登录。
        if (status === 401) {
            let hasLocalCredentials = false;
            try {
                hasLocalCredentials = !!localStorage.getItem('auth_token');
            } catch (_) { /* ignore */ }
            if (!hasLocalCredentials) {
                const target = window.location.pathname + window.location.search;
                window.location.href = '/?login=1&redirect_url=' + encodeURIComponent(target);
                return true;
            }
        }
        return false;
    }

    try {
        localStorage.removeItem('auth_token');
        localStorage.removeItem('token');
        localStorage.removeItem('user_id');
    } catch (_) { /* ignore */ }

    const message = t('alert_login_expired', '登录已过期\n\n您的登录信息已过期，请重新登录。');
    alert('⚠️ ' + message);

    const redirectUrl = window.location.pathname + window.location.search;
    window.location.href = '/?login=1&redirect_url=' + encodeURIComponent(redirectUrl);
    return true;
}

export function authHeaders(json = true) {
    const headers = {};
    if (json) headers['Content-Type'] = 'application/json';
    // 只在 userId 是有效数字时发送，避免后端 int 解析失败导致 422
    if (state.userId && typeof state.userId === 'number' && !isNaN(state.userId) && state.userId > 0) {
        headers['X-User-Id'] = state.userId;
    }
    // 每次请求现读 localStorage：state.authToken 是模块加载时的一次性捕获值，
    // 多标签页场景（他处重新登录/登出）下必须用最新值，否则旧 token 轮询会触发 401 连锁
    let token = null;
    try { token = localStorage.getItem('auth_token'); } catch (_) { /* ignore */ }
    token = token || state.authToken;
    if (token) {
        headers.Authorization = token.startsWith('Bearer ')
            ? token
            : `Bearer ${token}`;
    }
    return headers;
}

async function readJson(resp) {
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        handleAuthError(resp.status, data);
        const error = new Error(data.message || data.error || `HTTP ${resp.status}`);
        error.status = resp.status;
        error.code = data.error_code || data.error || data.code || '';
        error.payload = data.payload || data || {};
        error.response = data;
        throw error;
    }
    return data;
}

/** GET 请求附加时间戳参数（cache-buster）：登录态数据（分镜/拆分/3D 预览）
 *  实时性优先。服务端已对 /api/ 响应加 Cache-Control: no-store，但该头只对
 *  未来的响应生效——浏览器里已缓存的旧响应要硬刷新才能清掉，时间戳参数让
 *  旧缓存立即失效（无需硬刷新）。POST/PUT/DELETE 带 body 不走 HTTP 缓存
 *  语义，不加。 */
function withCacheBuster(path, options = {}) {
    const method = String(options.method || 'GET').toUpperCase();
    if (method !== 'GET') return path;
    const sep = path.includes('?') ? '&' : '?';
    return `${path}${sep}_t=${Date.now()}`;
}

async function request(path, options = {}) {
    const resp = await fetch(`${API_BASE}${withCacheBuster(path, options)}`, {
        ...options,
        headers: {
            ...authHeaders(options.body !== undefined),
            ...(options.headers || {}),
        },
    });
    return readJson(resp);
}

export async function getEditionInfo() {
    try {
        const resp = await fetch('/api/edition', { headers: authHeaders(false) });
        if (!resp.ok) return { mode: 'community', mode_label: '社区版' };
        const data = await resp.json().catch(() => ({}));
        return data.data || data || { mode: 'community', mode_label: '社区版' };
    } catch {
        return { mode: 'community', mode_label: '社区版' };
    }
}

// ==================== 故事板 ====================
export async function createStoryboard(data) {
    return request('/create', { method: 'POST', body: JSON.stringify(data) });
}

/** 新建前探测默认画幅：是否需要弹窗确认、可继承的比例 */
export async function getStoryboardCreateDefaults(worldId) {
    const qs = worldId != null && worldId !== ''
        ? `?world_id=${encodeURIComponent(worldId)}`
        : '';
    return request(`/create-defaults${qs}`);
}

/** 当前用户在某世界下的「集」文件夹（剧本 + 故事板），含尚未创建故事板的集 */
export async function listStoryboardFolders(worldId, options = {}) {
    const params = new URLSearchParams();
    if (worldId != null && worldId !== '') params.set('world_id', String(worldId));
    const scope = options.scope || '';
    if (scope) params.set('scope', scope);
    if (scope === 'user' && options.owner) params.set('owner', String(options.owner));
    const qs = params.toString() ? `?${params.toString()}` : '';
    const data = await request(`/folders${qs}`);
    const folders = Array.isArray(data?.folders)
        ? data.folders
        : Array.isArray(data?.data?.folders)
            ? data.data.folders
            : Array.isArray(data)
                ? data
                : [];
    return {
        folders,
        message: typeof data?.message === 'string' ? data.message : '',
    };
}

export async function fetchCurrentUserRole() {
    try {
        const resp = await fetch('/api/user/role', { headers: authHeaders(false) });
        const data = await resp.json().catch(() => null);
        if (data && data.code === 0 && data.data) return data.data.role || '';
    } catch {
        /* 角色失败按普通用户处理 */
    }
    return '';
}
export async function getStoryboard(storyboardId) {
    return request(`/${storyboardId}`);
}
/**
 * 分镜 3D 空间布局预览（效果模式 LLM 直出 three.js 场景代码 + 投影诊断）。
 * 优先返回每镜 three_scene_code 代码载荷；存量分镜回退 spatial_layout JSON
 * 转换（该回退分支为商业版专属，无许可证时后端 403）。
 */
export async function getSpatialPreviews(storyboardId) {
    return request(`/${storyboardId}/spatial-previews`);
}
// 异步 3D 生成状态（storyboard_spatial_prompt_plan.md P2/P4）：任务进度 + 逐镜状态
export async function getSpatial3dStatus(storyboardId) {
    return request(`/${storyboardId}/spatial-3d-status`);
}
// [shot-conformity] 独立模块（shot_conformity.js）的接口封装：分镜成图 3D 一致性审查
export async function getStoryboardShotConformity(storyboardId) {
    return request(`/shot-conformity/storyboards/${storyboardId}`);
}
export async function getSceneShotConformity(sceneId, assetId = null) {
    const qs = assetId ? `?asset_id=${encodeURIComponent(assetId)}` : '';
    return request(`/shot-conformity/scenes/${sceneId}${qs}`);
}
export async function getSceneGenerationInputs(sceneId, assetId = null) {
    const qs = assetId ? `?asset_id=${encodeURIComponent(assetId)}` : '';
    return request(`/shot-conformity/scenes/${sceneId}/inputs${qs}`);
}
export async function reviewSceneShotConformity(sceneId, { assetId = null, force = true } = {}) {
    return request(`/shot-conformity/scenes/${sceneId}/review`, {
        method: 'POST',
        body: JSON.stringify({ asset_id: assetId ?? undefined, force }),
    });
}
export async function updateStoryboard(storyboardId, data) {
    return request(`/${storyboardId}`, { method: 'PUT', body: JSON.stringify(data) });
}
export async function generateFromScript(storyboardId, data = {}) {
    return request(`/${storyboardId}/generate-from-script`, { method: 'POST', body: JSON.stringify(data) });
}
/**
 * 故事板 → 工作流画布（见 docs/storyboard/storyboard_workflow_conversion.md）。
 * 已关联画布时后端直接返回该画布（created=false），首次转换创建画布并回写 workflow_id。
 */
export async function convertStoryboardToWorkflow(
    storyboardId, gridSize = null, maxGroupDuration = null,
) {
    const body = {};
    if (gridSize !== null && gridSize !== undefined) body.grid_size = gridSize;
    if (maxGroupDuration !== null && maxGroupDuration !== undefined) {
        body.max_group_duration = maxGroupDuration;
    }
    return request(`/${storyboardId}/to-workflow`, { method: 'POST', body: JSON.stringify(body) });
}

/**
 * 拉取剧本正文（拆分弹窗「总分镜时长」估算 hint 用）。
 * 失败静默返回空串：估算展示是增强信息，不应阻塞拆分弹窗。
 */
export async function fetchScriptContent(scriptId) {
    if (!scriptId) return '';
    try {
        const resp = await fetch(`/api/scripts/${scriptId}`, { headers: authHeaders(false) });
        const data = await readJson(resp);
        return String((data && data.data && data.data.content) || '');
    } catch {
        return '';
    }
}

/**
 * 智能插入分镜：调用 LLM 根据前后分镜上下文自动生成分镜内容，
 * 后端直接创建完整字段的分镜（幕/视角景别/场景/角色从相邻分镜继承）
 * @param {number} storyboardId - 故事板 ID
 * @param {object} data - 包含 prev_scene_id, next_scene_id, world_id
 * @returns {Promise<{success: boolean, scene: object, error?: string}>}
 */
export async function smartInsertScene(storyboardId, data = {}) {
    return request(`/${storyboardId}/smart-insert-scene`, { method: 'POST', body: JSON.stringify(data) });
}

// 剧本分段拆分任务接口（前缀 /api/script-split，与 storyboard 独立）
async function requestSplit(path, options = {}) {
    const resp = await fetch(`/api/script-split${withCacheBuster(path, options)}`, {
        ...options,
        headers: {
            ...authHeaders(options.body !== undefined),
            ...(options.headers || {}),
        },
    });
    return readJson(resp);
}
export async function getScriptSplitTaskStatus(taskId) {
    const result = await requestSplit(`/tasks/${taskId}`);
    return result.data;
}
export async function getScriptSplitTaskResult(taskId) {
    const result = await requestSplit(`/tasks/${taskId}/result`);
    return result.data;
}
export async function getActiveScriptSplitTask(sourceType, sourceId) {
    const result = await requestSplit(`/active-task?source_type=${encodeURIComponent(sourceType)}&source_id=${encodeURIComponent(sourceId)}`);
    return result.data;
}
export async function resumeScriptSplitTask(taskId) {
    const result = await requestSplit(`/tasks/${taskId}/resume`, { method: 'POST' });
    return result.data;
}
export async function cancelScriptSplitTask(taskId) {
    const result = await requestSplit(`/tasks/${taskId}/cancel`, { method: 'POST' });
    return result.data;
}

/**
 * 取消排队中的 ai_tools 任务。与画布 cancelQueuedAiTask 同一接口。
 * 不走 request()：那个前缀是 /api/storyboard。409 必须带回服务端文案，不能抛掉。
 * 认证只放 Authorization 头，禁止把 auth_token 拼进 URL。
 */
export async function cancelAiToolTask(aiToolId) {
    const id = encodeURIComponent(String(aiToolId ?? '').trim());
    const resp = await fetch(`/api/ai-tool/${id}/cancel`, {
        method: 'POST',
        headers: authHeaders(false),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401 || resp.status === 403) {
        handleAuthError(resp.status, data);
    }
    if (resp.ok && data && data.code === 0) {
        const payload = data.data || {};
        return { success: true, status: payload.status || 'CANCELLED', message: data.message || '' };
    }
    return {
        success: false,
        message: (data && (data.message || data.detail || data.error)) || t('ai_task_cancel_failed', '取消任务失败'),
        status: resp.status,
    };
}

// ==================== 分镜 ====================
export async function addScene(storyboardId, data) {
    return request(`/${storyboardId}/scene`, { method: 'POST', body: JSON.stringify(data) });
}
export async function updateScene(sceneId, data) {
    return request(`/scene/${sceneId}`, { method: 'PUT', body: JSON.stringify(data) });
}
export async function switchSceneVideoType(sceneId, videoType, expectedVideoType) {
    return request(`/scene/${sceneId}/video-type`, {
        method: 'PUT',
        body: JSON.stringify({
            video_type: videoType,
            expected_video_type: expectedVideoType,
        }),
    });
}
export async function updateScenePrompt(sceneId, promptJson) {
    return request(`/scene/${sceneId}/prompt`, { method: 'PUT', body: JSON.stringify({ prompt_json: promptJson }) });
}
/** 对话改机位：单轮 LLM 参数提取（不落库，前端应用后写回 three_scene_code）。 */
export async function cameraChat(sceneId, payload) {
    return request(`/scene/${sceneId}/camera-chat`, { method: 'POST', body: JSON.stringify(payload) });
}
/** 对话调整站位/机位：单轮 LLM 提取实体移动补丁 + 可选新机位（不落库，前端应用后写回）。 */
export async function threeSceneChat(sceneId, payload) {
    return request(`/scene/${sceneId}/three-scene-chat`, { method: 'POST', body: JSON.stringify(payload) });
}
export async function deleteScene(sceneId) {
    return request(`/scene/${sceneId}`, { method: 'DELETE' });
}
export async function batchDeleteScenes(storyboardId, sceneIds) {
    return request(`/${storyboardId}/scenes/batch-delete`, {
        method: 'POST',
        body: JSON.stringify({ scene_ids: sceneIds }),
    });
}
export async function duplicateScene(sceneId) {
    return request(`/scene/${sceneId}/duplicate`, { method: 'POST' });
}
export async function reorderScene(storyboardId, data) {
    // 浮点二分：{scene_id, prev_id, next_id}
    return request(`/${storyboardId}/scene/reorder`, { method: 'PUT', body: JSON.stringify(data) });
}

// ==================== 对话 ====================
export async function listDialogues(sceneId) {
    return request(`/scene/${sceneId}/dialogues`);
}
export async function addDialogue(sceneId, data) {
    return request(`/scene/${sceneId}/dialogue`, { method: 'POST', body: JSON.stringify(data) });
}
export async function updateDialogue(dialogueId, data) {
    return request(`/dialogue/${dialogueId}`, { method: 'PUT', body: JSON.stringify(data) });
}
export async function deleteDialogue(dialogueId) {
    return request(`/dialogue/${dialogueId}`, { method: 'DELETE' });
}
export async function reorderDialogue(sceneId, data) {
    // 浮点二分：{dialogue_id, prev_id, next_id}
    return request(`/scene/${sceneId}/dialogue/reorder`, { method: 'PUT', body: JSON.stringify(data) });
}
export async function generateDialogueVoiceover(dialogueId, config = {}) {
    return request(`/dialogue/${dialogueId}/generate-voiceover`, { method: 'POST', body: JSON.stringify(config) });
}
export async function batchGenerateMissingVoiceovers(storyboardId, sceneIds) {
    return request(`/${storyboardId}/batch-generate-missing-voiceovers`, {
        method: 'POST',
        body: JSON.stringify({ scene_ids: sceneIds, skip_existing: true }),
    });
}
export async function selectDialogueAudio(dialogueId, dialogueAudioId) {
    return request(`/dialogue/${dialogueId}/audio/select`, {
        method: 'POST', body: JSON.stringify({ dialogue_audio_id: dialogueAudioId }),
    });
}

// ==================== 资产 ====================
export async function listSceneAssets(sceneId, assetType) {
    const qs = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
    return request(`/scene/${sceneId}/assets${qs}`);
}
export async function selectSceneAsset(sceneId, assetType, assetId) {
    return request(`/scene/${sceneId}/asset/select`, {
        method: 'POST', body: JSON.stringify({ asset_type: assetType, asset_id: assetId }),
    });
}
export async function deleteSceneAsset(sceneId, assetId) {
    return request(`/scene/${encodeURIComponent(sceneId)}/asset/${encodeURIComponent(assetId)}`, {
        method: 'DELETE',
    });
}

/**
 * 上传图片或视频并登记为分镜资产（候选区手工上传、涂色编辑等）。
 * FormData 不可设 Content-Type，由浏览器自动填充 boundary。
 * @returns {Promise<{success:boolean, asset_id?:number, result_url?:string, asset_type?:string, selected?:boolean, error?:string}>}
 */
export async function uploadSceneAsset(sceneId, file, {
    assetType = 'first_frame',
    setSelected = true,
} = {}) {
    const form = new FormData();
    form.append('file', file);
    form.append('asset_type', assetType);
    form.append('set_selected', setSelected ? 'true' : 'false');
    const resp = await fetch(`${API_BASE}/scene/${encodeURIComponent(sceneId)}/asset/upload`, {
        method: 'POST',
        headers: authHeaders(false),
        body: form,
    });
    return readJson(resp);
}

// ==================== 生成 / 任务状态 ====================
export async function generateSceneImage(sceneId, config = {}) {
    return request(`/scene/${sceneId}/generate-image`, { method: 'POST', body: JSON.stringify(config) });
}

// 场景朝向分桶缓存（scene_plate_angle_cache）：生图前置 ensure + 出图轮询。
// ensure 返回 {status: not_needed|ready|need_build|submitted|failed, ...}；
// config 可带 opposite_view_url（对面平视 3D 截图）与 top_view_url（俯视鸟瞰），
// 服务端按实际可用项走 image_edit，缺省/失败降级纯 t2i；status 返回
// {status: pending|ready|failed|submitted, ...}，submitted 时带新 project_id。
export async function ensureScenePlate(sceneId, config = {}) {
    return request(`/scene/${sceneId}/scene-plate/ensure`, { method: 'POST', body: JSON.stringify(config) });
}
export async function getScenePlateStatus(sceneId, { projectId, ratio = '', bucket = null } = {}) {
    const params = new URLSearchParams({ project_id: String(projectId) });
    if (ratio) params.set('ratio', ratio);
    if (bucket != null) params.set('bucket', String(bucket));
    return request(`/scene/${sceneId}/scene-plate/status?${params.toString()}`);
}
// 场景顶视图（由场景默认照片 AI 生成的俯视图）ensure：生图前兜底。
// 幂等三态 {success, status: ready|generating|disabled, url?}；ready 直接可用，
// generating 时前端短轮询，超时放行（后端注入侧回退默认场景照片）。
export async function ensureLocationPhotoTopView(locationId) {
    return request(`/location/${locationId}/photo-top-view/ensure`, { method: 'POST' });
}
// 场景宽幅环境参考图（21:9 照片扩写，非真 360°）ensure：生图前兜底。
// trigger=true（默认）：无可用图且未在生成时触发一次后台生成；trigger=false：只读查状态不触发。
// 返回 {success, status: ready|generating|disabled|missing, url?}；超时/异常放行（绝不阻断生图）。
export async function ensureLocationSceneWide(locationId, { trigger = true } = {}) {
    const query = trigger ? '' : '?trigger=false';
    return request(`/location/${locationId}/scene-wide/ensure${query}`, { method: 'POST' });
}
// 补建分镜 3D 空间代码（three_scene_code）：效果模式拆分漏写 3D 的分镜，在补全
// 分镜图前按需补建（复用拆分同一套生成契约与守卫链）。返回
// {success, scene_id, three_scene_code, prompt_json, reused, diagnostics}；
// 故事板未开启 3D 时 409 three_not_enabled。
export async function supplementThreeScene(sceneId, config = {}) {
    return request(`/scene/${sceneId}/supplement-three-scene`, { method: 'POST', body: JSON.stringify(config) });
}
// 重新生成本镜 3D 场景代码（force 覆盖既有代码并刷新「返回初始」基准）；
// 响应同 supplementThreeScene，另带 regenerated=true。
export async function regenerateThreeScene(sceneId, config = {}) {
    return request(`/scene/${sceneId}/regenerate-three-scene`, { method: 'POST', body: JSON.stringify(config) });
}
export async function autoGenerateMissingImages(storyboardId, config = {}) {
    return request(`/${storyboardId}/auto-generate-missing-images`, {
        method: 'POST',
        body: JSON.stringify(config),
    });
}
export async function autoGenerateMissingVideos(storyboardId, config = {}) {
    return request(`/${storyboardId}/auto-generate-missing-videos`, {
        method: 'POST',
        body: JSON.stringify(config),
    });
}
export async function estimateMissingVideosPower(storyboardId, config = {}) {
    return request(`/${storyboardId}/estimate-missing-videos-power`, {
        method: 'POST',
        body: JSON.stringify(config),
    });
}
export async function generateSceneVideo(sceneId, config = {}) {
    return request(`/scene/${sceneId}/generate-video`, { method: 'POST', body: JSON.stringify(config) });
}
/** 单分镜视频预计算力（提交前预估行；口径与扣费一致：时长档位 × 分辨率/图模式修饰符） */
export async function estimateSceneVideoPower(sceneId, config = {}) {
    return request(`/scene/${sceneId}/estimate-video-power`, { method: 'POST', body: JSON.stringify(config) });
}
export async function getSceneTaskStatus(sceneId) {
    return request(`/scene/${sceneId}/task-status`);
}
export async function submitSceneVoiceReplace(sceneId, data = {}) {
    return request(`/scene/${sceneId}/voice-replace`, { method: 'POST', body: JSON.stringify(data) });
}
export async function getSceneVoiceReplace(sceneId) {
    return request(`/scene/${sceneId}/voice-replace`);
}
export async function getStoryboardTaskStatus(storyboardId, assetType = 'first_frame') {
    const qs = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
    return request(`/${storyboardId}/task-status${qs}`);
}
export async function getStoryboardImageBatchStatus(batchId) {
    return request(`/image-batches/${batchId}/status`);
}

export async function retryStoryboardImageBatch(batchId, itemIds = []) {
    return request(`/image-batches/${batchId}/retry`, {
        method: 'POST',
        body: JSON.stringify({ item_ids: itemIds }),
    });
}

export async function startSceneAgentChat(sceneId, data = {}) {
    return request(`/scene/${sceneId}/ai-chat`, { method: 'POST', body: JSON.stringify(data) });
}
export async function fetchSceneAgentChatHistory(sceneId) {
    return request(`/scene/${sceneId}/ai-chat/history`);
}

export function streamStoryboardAgentTask(taskId, handlers = {}) {
    const controller = new AbortController();
    const stream = async () => {
        const resp = await fetch(`${API_BASE}/agent-task/${encodeURIComponent(taskId)}/stream`, {
            headers: authHeaders(false),
            signal: controller.signal,
        });
        if (!resp.ok || !resp.body) {
            throw new Error(`HTTP ${resp.status}`);
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split(/\r?\n\r?\n/);
            buffer = parts.pop() || '';
            for (const part of parts) {
                const dataLine = part.split('\n').find(line => line.startsWith('data:'));
                if (!dataLine) continue;
                let data = {};
                try {
                    data = JSON.parse(dataLine.slice(5).trim() || '{}');
                } catch {
                    data = { type: 'message', content: dataLine.slice(5).trim() };
                }
                if (handlers.onMessage) await handlers.onMessage(data);
                if (data.type === 'done' || data.type === 'error') {
                    if (handlers.onClose) handlers.onClose(data);
                    controller.abort();
                    return;
                }
            }
        }
        if (handlers.onClose) handlers.onClose({ type: 'done' });
    };
    stream().catch((error) => {
        if (error.name === 'AbortError') return;
        if (handlers.onError) handlers.onError(error);
    });
    return { close: () => controller.abort() };
}

export async function bindAgentImageTask(sceneId, data = {}) {
    return request(`/scene/${sceneId}/bind-agent-image-task`, { method: 'POST', body: JSON.stringify(data) });
}

// 模型列表（图片 / 图生视频 / 数字人）
export async function fetchStoryboardModels() {
    return request('/models');
}

export async function fetchMediaPreferences(storyboardId) {
    return request(`/media-preferences?storyboard_id=${encodeURIComponent(storyboardId)}`);
}

export async function updateMediaPreference(storyboardId, mediaType, mode, profile) {
    return request('/media-preferences', {
        method: 'PUT',
        body: JSON.stringify({
            storyboard_id: storyboardId,
            media_type: mediaType,
            mode,
            profile,
        }),
    });
}

// ==================== 导出 ====================
export async function exportFullVideo(storyboardId, options = {}) {
    const body = {
        include_subtitles: options.include_subtitles !== false,
    };
    // 当前齿轮设置随导出透传，统一覆盖存量分镜的生成快照；
    // 未传该字段的 Agent/CLI 调用仍按各分镜快照执行。
    if (options.clip_to_audio_duration !== undefined) {
        body.clip_to_audio_duration = options.clip_to_audio_duration !== false;
    }
    // 字幕设置：显示方式（smart 逐句 / block 整段）与左右边距（画面宽比例）
    if (options.subtitle_mode) {
        body.subtitle_mode = options.subtitle_mode;
    }
    if (Number.isFinite(Number(options.subtitle_side_margin))) {
        body.subtitle_side_margin = Number(options.subtitle_side_margin);
    }
    return request(`/${storyboardId}/export-full-video`, {
        method: 'POST',
        body: JSON.stringify(body),
    });
}
export async function exportAllScenes(storyboardId) {
    return request(`/${storyboardId}/export-all-scenes`, { method: 'POST' });
}
/** 查询异步导出任务（完整视频） */
export async function getExportJob(jobId) {
    return request(`/export-job/${encodeURIComponent(jobId)}`);
}

// ==================== 资产（@提及）/ 算力 ====================
async function fetchPaged(path) {
    const resp = await fetch(path, { headers: authHeaders(false) });
    return normalizePagedList(await readJson(resp));
}

export async function fetchCharacters(worldId) {
    return fetchPaged(`/api/characters?world_id=${encodeURIComponent(worldId)}&page_size=1000`);
}
export async function fetchLocations(worldId) {
    return fetchPaged(`/api/locations?world_id=${encodeURIComponent(worldId)}&page_size=1000`);
}
export async function fetchProps(worldId) {
    return fetchPaged(`/api/props?world_id=${encodeURIComponent(worldId)}&page_size=1000`);
}

export async function fetchComputingPower() {
    // 始终尝试请求；后端支持 token 优先 + X-User-Id 兜底（处理 localStorage 过期 token 场景）
    const resp = await fetch('/api/user/computing_power', { headers: authHeaders(false) });
    if (!resp.ok) return { computing_power: null };
    const data = await resp.json().catch(() => ({}));
    return data.data || data;
}

/** 系统配置（含 is_local，用于限制本地环境扫码充值） */
export async function fetchServerConfig() {
    try {
        const resp = await fetch('/api/system/server-config');
        if (!resp.ok) return {};
        const data = await resp.json().catch(() => ({}));
        return data.data || data || {};
    } catch {
        return {};
    }
}

/** 充值套餐列表 */
export async function fetchRechargePackages() {
    // token 走 Authorization 头，不再拼进 URL（防 Referer/日志/历史记录泄漏）
    const token = state.authToken || localStorage.getItem('auth_token') || '';
    const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
    const resp = await fetch('/api/recharge/packages', { headers });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        const err = new Error(data.error || data.message || `HTTP ${resp.status}`);
        err.status = resp.status;
        throw err;
    }
    return Array.isArray(data.packages) ? data.packages : [];
}

/**
 * 创建微信扫码支付订单
 * @param {{ package_id: number|string, payment_ip?: string }} payload
 */
export async function createWechatPayOrder(payload = {}) {
    const token = state.authToken || localStorage.getItem('auth_token') || '';
    const userId = state.userId
        || parseInt(localStorage.getItem('user_id') || '0', 10)
        || 0;
    const resp = await fetch('/api/recharge/wechat-pay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            user_id: userId,
            package_id: payload.package_id,
            auth_token: token,
            is_wechat_browser: false,
            payment_ip: payload.payment_ip || '0.0.0.0',
        }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        const err = new Error(data.error || data.message || `HTTP ${resp.status}`);
        err.status = resp.status;
        throw err;
    }
    return data;
}

/**
 * 加载对话模型（LLM 列表），参考 script_writer 的 /api/models
 * 第一版仅用于 UI 展示选择，实际对话改图能力待后端接入。
 */
export async function fetchLlmModels() {
    // /api/models 不强制需要 Authorization（参考 script_writer），但尽量带上 X-User-Id / token
    try {
        const resp = await fetch('/api/models?scene=llm.script_split', { headers: authHeaders(false) });
        if (!resp.ok) return { success: false, models: [] };
        const data = await resp.json().catch(() => ({}));
        if (data.success && Array.isArray(data.models)) {
            return { success: true, models: data.models, catalog: data.catalog || null };
        }
        return { success: false, models: [] };
    } catch {
        return { success: false, models: [] };
    }
}

export async function fetchVendors() {
    try {
        const resp = await fetch('/api/vendors', { headers: authHeaders(false) });
        if (!resp.ok) return { success: false, vendors: [] };
        const data = await resp.json().catch(() => ({}));
        if (data.success && Array.isArray(data.vendors)) {
            return { success: true, vendors: data.vendors };
        }
        return { success: false, vendors: [] };
    } catch {
        return { success: false, vendors: [] };
    }
}

/**
 * 上传视频生成的补充参考图。复用 marketing_agent 的上传端点，
 * 返回 { success, url, thumbnail_url }。FormData 不可设 Content-Type，由浏览器自动填充 boundary。
 */
export async function uploadReferenceImage(file) {
    const form = new FormData();
    form.append('file', file);
    form.append('session_id', 'storyboard');
    const resp = await fetch('/api/upload-agent-image', {
        method: 'POST',
        headers: authHeaders(false),
        body: form,
    });
    return resp.json().catch(() => ({ success: false, error: t('msg_upload_response_parse_failed', '上传响应解析失败') }));
}
