(function () {
    'use strict';

    const POLL_INTERVAL_MS = 3000;
    const POLL_MAX_ATTEMPTS = 600;
    // 状态查询连续失败容忍次数：后端任务仍在跑时，个别轮询请求可能因网络抖动或
    // 服务瞬时 5xx 失败；连续多次失败才判定链路失联，避免单次抖动就放弃等待
    //（后端继续跑、前端已报错脱节的「假超时」）。
    const POLL_MAX_CONSECUTIVE_ERRORS = 5;
    // 单次状态查询超时（毫秒）：请求挂起不返回时按一次瞬时失败处理，避免等待无限期
    // 卡在最后一行进度上（状态查询是轻量读库，正常远低于此值）。
    const POLL_REQUEST_TIMEOUT_MS = 20000;
    let attachment = null;
    // 等待令牌：clear()（用户移除视频 / 发送完成）时自增，使进行中的提取等待立即失效。
    let waitToken = 0;

    function tr(key, fallback, params) {
        const value = window.t ? window.t(key, params) : null;
        return value && value !== key ? value : fallback;
    }

    function getSessionId() {
        try {
            return sessionId;
        } catch (_) {
            return null;
        }
    }

    function getAuthToken() {
        try {
            return AUTH_TOKEN;
        } catch (_) {
            return '';
        }
    }

    function authHeaders() {
        const token = getAuthToken();
        return token ? { 'Authorization': 'Bearer ' + token } : {};
    }

    function reportError(message) {
        if (typeof showError === 'function') showError(message);
    }

    function setStatus(message) {
        if (typeof updateStatus === 'function') updateStatus(message);
    }

    function revokePreview(item) {
        if (item && item.previewUrl) URL.revokeObjectURL(item.previewUrl);
    }

    function clear() {
        waitToken += 1;
        if (attachment && attachment.controller) attachment.controller.abort();
        revokePreview(attachment);
        attachment = null;
        render();
    }

    function render() {
        const container = document.getElementById('script-video-attachment');
        if (!container) return;
        container.innerHTML = '';
        container.hidden = !attachment;
        if (!attachment) return;

        const preview = document.createElement('video');
        preview.className = 'script-video-preview';
        preview.controls = true;
        preview.muted = true;
        preview.playsInline = true;
        preview.preload = 'metadata';
        preview.src = attachment.previewUrl;

        const info = document.createElement('div');
        info.className = 'script-video-info';
        const name = document.createElement('div');
        name.className = 'script-video-name';
        name.textContent = attachment.name;
        name.title = attachment.name;
        const status = document.createElement('div');
        status.className = 'script-video-status' + (attachment.error ? ' is-error' : '');
        if (attachment.uploading) {
            status.textContent = tr('script_video_uploading', '视频上传中...');
        } else if (attachment.error) {
            status.textContent = attachment.error;
        } else {
            status.textContent = tr('script_video_ready', '上传完成，发送后将提取视频并改写剧本');
        }
        info.appendChild(name);
        info.appendChild(status);

        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'script-video-remove';
        remove.textContent = '×';
        remove.title = tr('script_video_remove', '移除视频');
        remove.addEventListener('click', clear);

        container.appendChild(preview);
        container.appendChild(info);
        container.appendChild(remove);
    }

    function choose() {
        let processing = false;
        let verifying = null;
        try {
            processing = isProcessing;
            verifying = pendingVerificationId;
        } catch (_) {}
        if (processing || verifying) {
            reportError(tr('script_video_wait_task', '请等待当前任务完成后再上传视频'));
            return;
        }
        if (!getSessionId()) {
            reportError(tr('script_video_no_session', '会话尚未就绪，请稍后重试'));
            return;
        }
        const input = document.getElementById('script-video-file');
        if (input) input.click();
    }

    async function handleFile(file) {
        if (!file) return;
        if (!/\.(mp4|mov|webm|avi|mkv)$/i.test(file.name || '')) {
            reportError(tr('script_video_invalid_type', '仅支持 MP4、MOV、WebM、AVI、MKV 视频'));
            return;
        }
        clear();
        const controller = new AbortController();
        const item = {
            file,
            name: file.name,
            url: '',
            previewUrl: URL.createObjectURL(file),
            uploading: true,
            error: '',
            controller,
        };
        attachment = item;
        render();

        try {
            const formData = new FormData();
            formData.append('file', file);
            formData.append('session_id', getSessionId());
            formData.append('purpose', 'script_extract');
            const response = await fetch('/api/upload-agent-video', {
                method: 'POST',
                headers: authHeaders(),
                body: formData,
                signal: controller.signal,
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok || !data.success || !data.url) {
                throw new Error(data.error || data.message || ('HTTP ' + response.status));
            }
            if (attachment !== item) return;
            item.url = data.url;
        } catch (error) {
            if (attachment !== item) return;
            item.error = error.name === 'AbortError'
                ? tr('script_video_cancelled', '上传已取消')
                : (error.message || tr('script_video_upload_failed', '视频上传失败'));
        } finally {
            if (attachment === item) {
                item.uploading = false;
                item.controller = null;
                render();
            }
        }
    }

    function hasVideo() {
        return !!(attachment && attachment.url && !attachment.uploading && !attachment.error);
    }

    function hasAttachment() {
        return !!attachment;
    }

    function getVideoUrl() {
        return hasVideo() ? attachment.url : '';
    }

    function getExtractedScript() {
        return attachment && attachment.extractedScript ? attachment.extractedScript : '';
    }

    function buildRewriteMessage(instruction, extractedScript) {
        const requirement = (instruction || '').trim() || tr(
            'prompt_video_rewrite',
            '请分析这个视频并改写为剧本，保留核心剧情，优化节奏、对白和画面表现'
        );
        return requirement + '\n\n[视频剧本提取结果]\n' + extractedScript.trim()
            + '\n[/视频剧本提取结果]\n\n'
            + tr(
                'script_video_rewrite_directive',
                '请按“剧本改写”工作流处理以上内容。以提取稿为事实依据，不要重新编造视频情节；默认另存为改写版本，保留原剧本。'
            );
    }

    function stageText(stage, progress) {
        if (stage === 'frames') return tr('script_extract_stage_frames', '正在提取视频关键帧...');
        if (stage === 'audio') return tr('script_extract_stage_audio', '正在提取视频音轨...');
        if (stage === 'asr') {
            const done = progress && progress.asr_done !== undefined ? progress.asr_done : 0;
            const total = progress && progress.asr_total !== undefined ? progress.asr_total : 0;
            return total > 0
                ? tr('script_extract_stage_asr', '正在转写语音 ({done}/{total})...', { done, total })
                : tr('script_extract_stage_asr_generic', '正在转写视频语音...');
        }
        if (stage === 'llm') return tr('script_extract_stage_llm', '智能体正在撰写视频提取稿...');
        return tr('script_video_extracting', '正在理解视频内容...');
    }

    function sleep(ms) {
        return new Promise(resolve => setTimeout(resolve, ms));
    }

    function formatElapsed(ms) {
        const totalSeconds = Math.max(0, Math.floor(ms / 1000));
        return String(Math.floor(totalSeconds / 60)).padStart(2, '0')
            + ':' + String(totalSeconds % 60).padStart(2, '0');
    }

    // 进度文案后缀「已等待 mm:ss」：提取是分钟级等待，让用户看得出前端仍在等而不是卡死。
    // 翻译缺失时回退文案自行插值（tr 的 fallback 不带插值）。
    function stageStatus(stageMessage, startedAt) {
        const elapsed = formatElapsed(Date.now() - startedAt);
        const suffix = window.t ? window.t('script_video_elapsed', { elapsed }) : null;
        return stageMessage + ' '
            + (suffix && suffix !== 'script_video_elapsed' ? suffix : '（已等待 {elapsed}）'.replace('{elapsed}', elapsed));
    }

    // 带超时的状态查询：响应头或响应体挂起都算本次查询失败，返回 { response, data }。
    async function fetchStatus(taskId) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), POLL_REQUEST_TIMEOUT_MS);
        try {
            const response = await fetch('/api/video-script-extract/status/' + encodeURIComponent(taskId), {
                headers: authHeaders(),
                signal: controller.signal,
            });
            const data = await response.json().catch(() => ({}));
            return { response, data };
        } finally {
            clearTimeout(timer);
        }
    }

    // 用户在等待中移除了视频：不算失败，发送链路据此静默收尾（不弹错误、不创建改写任务）。
    function cancelledError() {
        return Object.assign(new Error(tr('script_video_extract_cancelled', '已取消视频理解')), { cancelled: true });
    }

    async function prepareMessage(instruction, videoUrl = '', extractedScript = '') {
        if (attachment && attachment.uploading) {
            throw new Error(tr('script_video_wait_upload', '视频仍在上传，请等待上传完成'));
        }
        const url = videoUrl || (attachment && attachment.url) || '';
        const cachedScript = extractedScript || (attachment && attachment.extractedScript) || '';
        if (!url) {
            if (attachment && attachment.error) throw new Error(attachment.error);
            return instruction;
        }

        if (cachedScript) {
            return buildRewriteMessage(instruction, cachedScript);
        }
        const token = waitToken;

        const currentSessionId = getSessionId();
        const response = await fetch(`/api/session/${currentSessionId}/video-script-extract`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...authHeaders() },
            body: JSON.stringify({ video_url: url }),
        });
        const created = await response.json().catch(() => ({}));
        if (!response.ok || !created.success || !created.task_id) {
            throw new Error(created.error || created.message || tr('script_video_extract_create_failed', '视频理解任务创建失败'));
        }

        const startedAt = Date.now();
        let stageMessage = stageText('frames');
        let consecutiveErrors = 0;
        setStatus(stageStatus(stageMessage, startedAt));
        for (let attempt = 0; attempt < POLL_MAX_ATTEMPTS; attempt++) {
            if (token !== waitToken) throw cancelledError();
            let response = null;
            let statusData = {};
            try {
                ({ response, data: statusData } = await fetchStatus(created.task_id));
            } catch (_) {
                // fetch 本身抛错（网络中断 / 单次查询超时）：按瞬时失败处理，连续超限才放弃
            }
            if (token !== waitToken) throw cancelledError();

            // 登录过期 / 账号不一致：交给页面统一的续期、跳登录处理，重试不会恢复
            if (response && typeof checkTokenExpired === 'function' && checkTokenExpired(statusData, response)) {
                throw Object.assign(new Error('token_expired'), { authExpired: true });
            }
            const httpStatus = response ? response.status : 0;
            if (httpStatus === 404) {
                // 任务记录已不存在（服务重启清理/记录过期），重试不会恢复，立即失败
                throw new Error(statusData.error || statusData.message
                    || tr('script_video_extract_status_lost', '提取任务已失效（服务可能已重启），请重新发送视频'));
            }
            if (httpStatus === 401 || httpStatus === 403) {
                // 其余鉴权失败（无权限等）：同样重试无益，立即失败并透出服务端原因
                throw new Error(statusData.error || statusData.message
                    || tr('script_video_extract_status_failed', '视频理解进度查询失败'));
            }
            if (response && response.ok && statusData.success) {
                consecutiveErrors = 0;
                const task = statusData.task || {};
                if (task.status === 'success') {
                    const script = task.result && task.result.script;
                    if (!script || !script.trim()) {
                        throw new Error(tr('script_video_extract_empty', '视频提取结果为空，请重试'));
                    }
                    if (attachment) {
                        attachment.extractedScript = script;
                    }
                    return buildRewriteMessage(instruction, script);
                }
                if (task.status === 'failed') {
                    throw new Error(task.error || tr('script_video_extract_failed', '视频剧本提取失败'));
                }
                stageMessage = stageText(task.stage, task.progress);
            } else {
                consecutiveErrors += 1;
                if (consecutiveErrors >= POLL_MAX_CONSECUTIVE_ERRORS) {
                    throw new Error(statusData.error || statusData.message
                        || tr('script_video_extract_status_failed', '视频理解进度查询失败'));
                }
            }
            setStatus(stageStatus(stageMessage, startedAt));
            await sleep(POLL_INTERVAL_MS);
        }
        if (token !== waitToken) throw cancelledError();
        throw new Error(tr('script_video_extract_timeout', '视频理解超时，请稍后重试'));
    }

    function init() {
        const input = document.getElementById('script-video-file');
        if (input) {
            input.addEventListener('change', event => {
                const file = event.target.files && event.target.files[0];
                event.target.value = '';
                handleFile(file);
            });
        }
        refreshTranslations();
        render();
    }

    function refreshTranslations() {
        const button = document.getElementById('script-video-upload-btn');
        if (!button) return;
        const text = tr('video_rewrite_script_tooltip', '上传视频并改写剧本：支持 MP4、MOV 等格式，最长 15 分钟；自动提取画面与对白后，按你的要求改写');
        button.title = text;
        button.setAttribute('aria-label', text);
    }

    window.ScriptWriterVideo = {
        choose,
        clear,
        handleFile,
        hasVideo,
        hasAttachment,
        getVideoUrl,
        getExtractedScript,
        prepareMessage,
        buildRewriteMessage,
        refreshTranslations,
        completeSent: clear,
    };

    if (window.ZJTi18n && typeof window.ZJTi18n.on === 'function') {
        window.ZJTi18n.on('locale-changed', refreshTranslations);
    }

    document.addEventListener('DOMContentLoaded', init);
})();
