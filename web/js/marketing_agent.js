    const { createApp, ref, computed, onMounted, onUnmounted, nextTick } = Vue;

    const app = createApp({
        setup() {
            // ========== 状态 ==========
            const messages = ref([]);
            const inputText = ref('');
            // 发送快捷键：默认 Enter 发送，可点击输入栏切换按钮改为 Ctrl+Enter
            //（macOS 下 Cmd+Enter 等效）；偏好持久化 localStorage，跨会话保持
            const SEND_SHORTCUT_STORAGE_KEY = 'marketing_send_shortcut';
            const sendShortcutMode = ref(
                localStorage.getItem(SEND_SHORTCUT_STORAGE_KEY) === 'ctrl_enter' ? 'ctrl_enter' : 'enter'
            );
            function toggleSendShortcut() {
                sendShortcutMode.value = sendShortcutMode.value === 'ctrl_enter' ? 'enter' : 'ctrl_enter';
                localStorage.setItem(SEND_SHORTCUT_STORAGE_KEY, sendShortcutMode.value);
            }
            const isLoading = ref(false);
            const isInitializing = ref(true);
            const errorMessage = ref('');
            // 中性提示 toast（成功类反馈，如「已恢复生成参数」；区别于红色 error-toast）
            const noticeMessage = ref('');
            const searchQuery = ref('');
            const activeView = ref('generate');

            const sessions = ref([]);
            const currentSessionId = ref(null);
            const hoveredSessionId = ref(null);
            const activeMenuId = ref(null);
            const renamingSessionId = ref(null);
            const renamingTitle = ref('');
            const showContinue = ref(false);
            const chatMessages = ref(null);
            const inputTextarea = ref(null);
            const mentionMirror = ref(null);  // @ 资产 token 胶囊镜像层（marketing_mention_chips.js）
            const maxImageSizeMB = ref(10);  // 从服务器配置获取
            const isEnterprise = ref(false);  // 是否为商业版
            const assetItems = ref([]);
            const assetsLoading = ref(false);
            const assetsPage = ref(1);
            const assetsPageSize = 60;
            const assetsTotal = ref(0);
            // 资产库功能是否可用（未开启时历史页「加入资产库」按钮置灰，
            // 由 AssetLibrary.getStatus 探测驱动，30s TTL 自动刷新）
            const assetLibraryAllowed = ref(true);
            const assetLibraryDisabledTitle = ref('');
            const syncAssetLibraryStatus = () => {
                assetLibraryAllowed.value = !window.AssetLibrary.isAddDisabled();
                assetLibraryDisabledTitle.value = window.AssetLibrary.getAddDisabledTitle();
            };

            // 创作类型与模型选择
            const showDropdown = ref(false);
            const selectedType = ref('agent');
            // 重新编辑回填期间为 true：挡住模式/参考图/模型监听，避免它们把刚恢复的
            // 模型、比例、分辨率改回用户偏好或默认档。
            let restoringGenerationParams = false;
            const creationTypes = [
                { icon: '✨', key: 'agent', nameKey: 'mode_agent', descKey: 'mode_agent_desc' },
                { icon: '🖼️', key: 'image', nameKey: 'mode_image', descKey: 'mode_image_desc' },
                { icon: '📹', key: 'video', nameKey: 'mode_video', descKey: 'mode_video_desc' }
            ];

            const showModelPanel = ref(false);
            const showRatioPanel = ref(false);
            const showSettingsPanel = ref(false);
            const showVideoModePanel = ref(false);
            const showDurationPanel = ref(false);
            const showMobileToolbar = ref(false);
            const autoMode = ref(false);
            const showModelSelect = ref(false);
            const mediaType = ref('image');
            const selectedRatio = ref('9:16');
            const hasUserSelectedRatio = ref(false);
            const selectedImageModel = ref('');
            const selectedImageModelKey = ref('');
            const selectedResolution = ref('');
            const selectedVideoResolution = ref('');
            // 专用视频模型状态（独立于图片模型的 selectedModelKey）
            const selectedVideoModelKey = ref('');
            const selectedVideoModelName = ref('');
            // 是否处理人脸（仅 seedance2.0 系列商业版生效，默认不勾选）
            const processFace = ref(false);
            // 生成次数（图片/视频直连模式批量生成，1-4，与后端 count 参数对齐，跨会话持久化）
            const GENERATION_COUNT_STORAGE_KEY = 'marketing_generation_count';
            const generationCountOptions = [1, 2, 3, 4];
            const persistedGenerationCount = parseInt(localStorage.getItem(GENERATION_COUNT_STORAGE_KEY), 10);
            const generationCount = ref(generationCountOptions.includes(persistedGenerationCount) ? persistedGenerationCount : 1);
            const showCountPanel = ref(false);
            // 输出格式（仅 GPT Image 2.6 等 params_schema 配置 output_format 的模型可选；
            // 空串表示不传 extra_config，由服务端/上游按默认 png 处理）
            const imageOutputFormat = ref('');
            // 图生视频模型偏好（页面加载时预取，上传图片后使用）
            const savedImg2VidModelKey = ref('');
            const savedImg2VidModelName = ref('');
            const mediaPreferenceProfiles = ref({});

            // 上传图片状态
            const hasUploadedImage = ref(false);
            const uploadedImageUrl = ref('');
            const uploadedImageFile = ref(null);
            const uploadedImageServerUrl = ref('');  // 上传到服务器后的 HTTP URL
            const fileInputRef = ref(null);
            const isDragging = ref(false);

            // Agent 模式多图上传状态（最多 9 张）
            const agentImageFiles = ref([]);  // [{file, previewUrl, serverUrl, uploading}]
            const AGENT_IMAGE_MAX_COUNT = 9;

            // Agent 模式视频上传状态（最多 3 个）
            const agentVideoFiles = ref([]);  // [{file, previewUrl, serverUrl, uploading, uploadFailed, compressing, compressProgress, originalSize, compressedSize}]
            const AGENT_VIDEO_MAX_COUNT = 3;
            // Agent 模式音频上传状态
            const agentAudioFiles = ref([]);  // [{file, previewUrl, serverUrl, uploading, uploadFailed, duration}]
            const AGENT_AUDIO_MAX_COUNT = 5;
            const maxVideoSizeMB = ref(100);  // 从服务器配置获取
            const maxVideoDurationSeconds = ref(15);  // 从服务器配置获取

            // 图片生成任务状态
            const imageProjectIds = ref([]);
            const imageStatus = ref('');
            const imageStatusInterval = ref(null);
            const imageResults = ref([]);

            // 视频生成任务状态
            const videoProjectIds = ref([]);
            const videoStatus = ref('');
            const videoStatusInterval = ref(null);
            const videoResults = ref([]);

            // 任务追踪与恢复机制
            const sessionActiveTaskId = {};  // { [sessionId]: taskId } — 追踪每个 session 的活跃 Agent 任务
            let msgUidCounter = 0;
            let currentEventSource = null;
            // 同一任务同时只允许一条 SSE 流：恢复/重试路径重复挂流时先关闭旧流，
            // 避免一条任务挂多条并发流各自计时、误报多份"请求超时"
            const activeTaskStreams = {};  // { [taskId]: eventSource }
            const processedSseMessageIds = new Set();
            let loadingSessionId = null;  // 追踪哪个 session 触发了 loading，防止跨 session 竞态清除
            const activeIntervals = new Set();  // 追踪所有活跃的 setInterval ID
            const MAX_CONSECUTIVE_TASK_ERRORS = 3;
            // 连续错误达到上限后转入的低频轮询间隔（任务服务端仍在生成，
            // 刷新页面后 __PENDING_TASK__ 恢复机制也会重新拉取，前端不该判死任务）
            const TASK_ERROR_BACKOFF_INTERVAL = 30000;
            const taskErrorCounts = new Map();
            const activeGenerationPollKeys = new Set();
            // 已处理过终态（成功/失败）的生成任务 pollKey：防止恢复路径（切换会话/
            // 刷新/流式 chunk）把已终结任务重新拉起轮询、重复写入终态消息。
            // 仅存活于页面内存，跨刷新的重复追加由后端 replace-pending-task 的
            // duplicate 判重兜底（见 api/script_writer.py replace_pending_task）
            const terminalGenerationKeys = new Set();
            const directGenerationTasks = new Map();

            function generateMsgUid() {
                return `msg_${Date.now()}_${msgUidCounter++}`;
            }

            function trackedSetInterval(fn, delay) {
                const id = setInterval(fn, delay);
                activeIntervals.add(id);
                return id;
            }

            function trackedClearInterval(id) {
                clearInterval(id);
                activeIntervals.delete(id);
            }

            function clearAllTaskIntervals() {
                activeIntervals.forEach(id => clearInterval(id));
                activeIntervals.clear();
                taskErrorCounts.clear();
                activeGenerationPollKeys.clear();
                terminalGenerationKeys.clear();
                directGenerationTasks.clear();
            }

            function getTaskErrorKey(type, ids) {
                const raw = Array.isArray(ids) ? ids.join(',') : String(ids || '');
                return `${type}:${raw}`;
            }

            function resetTaskErrorCount(key) {
                if (key) taskErrorCounts.delete(key);
            }

            function recordTaskError(key) {
                if (!key) return 0;
                const next = (taskErrorCounts.get(key) || 0) + 1;
                taskErrorCounts.set(key, next);
                return next;
            }

            // ============ 会话新消息临时监视（服务端注入回复的实时感知，方案 A） ============
            // 背景：生成任务失败后，后端通知器会主动触发一轮 PM（询问是否去音轨重试等，
            // enterprise/services/agent_failure_notifier.py）。该轮次是新的 agent_task，
            // 前端没有它的 SSE 监听（SSE 按 task 维度建立），PM 回复只落库 chat_messages，
            // 不刷新页面就看不到。本监视器在任务失败终态后启动：90 秒内每 10 秒拉一次
            // 会话历史做【幂等对账】——history 是事实源，屏幕是投影，每轮把投影补齐：
            // 逐条检查 AI 侧消息（assistant 文本 / verification 询问卡片）屏幕上是否
            // 已存在（消息 id / verification_id / 近似内容三级匹配），不存在即补渲染。
            // ⚠️ 设计上刻意不设"基线快照"：快照语义是"启动时刻的 history=屏幕"，而
            // 提交期失败场景（2026-11-13 实测）通知链路落库（T0+6s）早于前端轮询感知
            // 失败（T0+10s）→ watcher 启动时询问已在 history 但从未渲染——快照会把它
            // 当"已显示"永久吞掉。对账语义没有这个竞争窗口。
            const SESSION_WATCH_DURATION_MS = 90000;
            const SESSION_WATCH_INTERVAL_MS = 10000;
            const sessionMessageWatchers = new Map(); // sessionId -> { deadline, timer }

            // 对账匹配：history 行在屏幕上是否已存在（三级匹配，任一命中即视为已显示）
            function _historyMessageOnScreen(h) {
                // 1) message_id 精确匹配（页面加载 history 恢复路径渲染的消息带 _dbMessageId）
                if (h.message_id && messages.value.some(m => m._dbMessageId === h.message_id)) return true;
                // 2) verification_id 匹配（SSE handleVerification 渲染的卡片带 verificationId）。
                //    ⚠️ content 有两种形态：history 接口对 verification_request 行返回
                //    还原后的【对象】{verification_id, title, ...}（to_frontend_dict），
                //    部分路径返回 JSON 字符串——两种都要提取（2026-11-13 实测：只处理
                //    字符串形态导致 verId=null → 匹配失效 → 对账每轮追加重复卡片）。
                let verId = h.verification_id || null;
                if (!verId) {
                    let parsedContent = h.content;
                    if (typeof parsedContent === 'string') {
                        try { parsedContent = JSON.parse(parsedContent); } catch (e) { parsedContent = null; }
                    }
                    if (parsedContent && typeof parsedContent === 'object') {
                        verId = parsedContent.verification_id || null;
                    }
                }
                if (verId && messages.value.some(m => m.verificationId === verId)) return true;
                // 3) 近似内容兜底（SSE 实时渲染的 assistant 消息无 _dbMessageId）
                const text = typeof unwrapHistoryText(h.content) === 'string'
                    ? unwrapHistoryText(h.content) : String(h.content || '');
                // 全等比对（保守，不误杀增量消息）：近似子串判定曾审查出吞增量
                // 追问的误判风险（2026-11-13 AI 审查确认）且真实双份总结结构差异
                // 大（互不包含）收益未兑现，故回退全等。双份总结观感待单一事实
                // 来源重构根治。
                return window.AgentMessageDedupe?.hasDisplayedAssistantMessage(messages.value, text) || false;
            }

            function startSessionMessageWatcher(sessionId) {
                if (!sessionId) return;
                const existing = sessionMessageWatchers.get(sessionId);
                if (existing) {
                    // 已在监视：刷新存活窗口（连续多单失败时延长观察期）
                    existing.deadline = Date.now() + SESSION_WATCH_DURATION_MS;
                    return;
                }
                const state = { deadline: Date.now() + SESSION_WATCH_DURATION_MS, timer: null };
                sessionMessageWatchers.set(sessionId, state);

                const stop = () => {
                    if (state.timer) trackedClearInterval(state.timer);
                    sessionMessageWatchers.delete(sessionId);
                };

                const tick = async () => {
                    if (currentSessionId.value !== sessionId || Date.now() > state.deadline) {
                        stop();
                        return;
                    }
                    // 用户正在收发消息（活跃请求/SSE 中）时跳过本轮，避免与本地状态打架
                    if (isLoading.value) return;
                    try {
                        const history = await loadSessionHistory(sessionId);
                        const visible = (history || []).filter(filterHistoryMessage);
                        if (!Array.isArray(visible) || visible.length === 0) return;
                        // 已回答的询问 id 集合（verification 行之后存在同 id 的 answer 行）
                        const answeredIds = new Set();
                        for (const h of visible) {
                            if (h.message_type === 'verification_answer' && h.verification_id) {
                                answeredIds.add(h.verification_id);
                            }
                        }
                        const fresh = [];
                        for (const h of visible) {
                            // pending 任务行（通知触发轮次提交的生成任务）：恢复"生成中"
                            // 气泡与状态轮询。这类轮次前端没有 SSE（同 watcher 缘由），
                            // pm_agent 落库的 __PENDING_TASK__ 行是唯一线索——不走恢复
                            // 入口的话任务永远没有进度展示（2026-11-13 实测：去音轨重试
                            // 单 555 提交后无生成中卡片，任务完成也无从展示）。
                            // ⚠️ content 可能是对象（history 接口还原形态），先归一为
                            // 字符串再正则匹配，否则 .match 抛 TypeError 被整轮 catch 吞掉
                            const contentStr = typeof h.content === 'string' ? h.content : '';
                            const pendingMatch = h.message_type === 'pending_task' || h.role === 'assistant'
                                ? contentStr.match(/__PENDING_TASK__:(image_task_submitted|video_task_submitted):(.+)$/) : null;
                            if (pendingMatch) {
                                try {
                                    const pids = JSON.parse(pendingMatch[2]);
                                    if (pendingMatch[1] === 'video_task_submitted') {
                                        handleVideoTaskSubmitted({ project_ids: pids }, sessionId);
                                    } else {
                                        handleImageTaskSubmitted({ project_ids: pids }, sessionId);
                                    }
                                } catch (e) { /* project_ids 解析失败跳过 */ }
                                continue; // pending 行本身不作为可见消息追加（恢复入口会插入气泡）
                            }
                            // 只补 AI 侧消息（assistant 文本 / verification 询问卡片）；
                            // user 消息由用户自己产生屏幕必有；tool_call 行被过滤器排除
                            if (h.role !== 'assistant' && h.role !== 'verification') continue;
                            // 已回答的询问不补（历史恢复路径会渲染禁用卡片，且不再是活跃验证）
                            if (h.verification_id && answeredIds.has(h.verification_id)) continue;
                            if (_historyMessageOnScreen(h)) continue;
                            fresh.push(parseHistoryMessage(h));
                        }
                        if (fresh.length > 0) {
                            for (const msg of fresh) messages.value.push(msg);
                            // 追加了未回答的 verification 询问卡片：登记为活跃验证使按钮可点
                            // （SSE 路径 handleVerification 会登记；watcher 对账路径同样要登记）
                            const verificationMsg = fresh.find(m => m.isVerification && m.verificationId);
                            if (verificationMsg && !['answered', 'expired', 'cancelled', 'skipped'].includes(verificationMsg.verificationStatus)) {
                                pendingVerificationId.value = verificationMsg.verificationId;
                            }
                            scrollToBottom();
                        }
                    } catch (e) {
                        // 静默：history 拉取失败不打断监视，下一轮再试
                    }
                };

                tick(); // 立即对账
                state.timer = trackedSetInterval(tick, SESSION_WATCH_INTERVAL_MS);
            }

            // 连续轮询错误达到上限：不判死任务（服务端仍在生成、刷新后 pending 恢复会重新拉取），
            // 气泡显示中性提示并转入低频轮询继续探测，恢复 200 即刷新回进度
            function stopTaskAfterRepeatedErrors(key, interval, msgUid, fallbackContent) {
                if (interval) trackedClearInterval(interval);
                if (msgUid) {
                    const idx = messages.value.findIndex(m => m._uid === msgUid);
                    if (idx !== -1 && fallbackContent) {
                        messages.value[idx].content = fallbackContent;
                        scrollToBottom();
                    }
                }
                resetTaskErrorCount(key);
            }

            function getGenerationPollKey(type, ids, sessionId = currentSessionId.value) {
                const raw = Array.isArray(ids) ? ids.join(',') : String(ids || '');
                return `${sessionId || 'no-session'}:${type}:${raw}`;
            }

            function normalizeProjectIds(projectIds) {
                return Array.isArray(projectIds)
                    ? projectIds.map(String).filter(Boolean)
                    : String(projectIds || '').split(',').map(id => id.trim()).filter(Boolean);
            }

            function createDirectGenerationTask(type, projectIds, msgUid, sessionId = currentSessionId.value) {
                const normalizedProjectIds = normalizeProjectIds(projectIds);
                const task = {
                    type,
                    projectIds: normalizedProjectIds,
                    msgUid,
                    sessionId,
                    pollKey: getGenerationPollKey(`direct-${type}`, normalizedProjectIds, sessionId),
                    intervalId: null
                };
                directGenerationTasks.set(task.pollKey, task);
                return task;
            }

            function clearDirectGenerationTask(taskOrKey) {
                const task = typeof taskOrKey === 'string' ? directGenerationTasks.get(taskOrKey) : taskOrKey;
                if (!task) return;
                if (task.intervalId) {
                    trackedClearInterval(task.intervalId);
                    task.intervalId = null;
                }
                directGenerationTasks.delete(task.pollKey);
                resetTaskErrorCount(getTaskErrorKey(`${task.type}-status`, task.projectIds));
            }

            function clearDirectGenerationTasksByType(type) {
                Array.from(directGenerationTasks.values())
                    .filter(task => task.type === type)
                    .forEach(clearDirectGenerationTask);
            }

            function normalizeGenerationStatus(status) {
                return String(status || '').trim().toUpperCase();
            }

            function isGenerationSuccess(task) {
                const status = normalizeGenerationStatus(task && task.status);
                return status === 'SUCCESS' || status === 'COMPLETED' || status === 'DONE';
            }

            function isGenerationFailed(task) {
                const status = normalizeGenerationStatus(task && task.status);
                return status === 'FAILED' || status === 'FAILURE' || status === 'ERROR' || status === 'TIMEOUT';
            }

            function isGenerationTerminal(task) {
                return isGenerationSuccess(task) || isGenerationFailed(task);
            }

            function collectGenerationUrls(task) {
                const urls = [];
                const addUrl = (url) => {
                    if (url && typeof url === 'string' && !urls.includes(url)) {
                        urls.push(url);
                    }
                };
                const collectFrom = (item) => {
                    if (!item || typeof item !== 'object') return;
                    addUrl(item.file_url);
		    if (!item.file_url) addUrl(item.result_url);
                    addUrl(item.url);
                    addUrl(item.image_url);
                    addUrl(item.video_url);
                    addUrl(item.output_url);
                    addUrl(item.download_url);
                    if (Array.isArray(item.urls)) item.urls.forEach(addUrl);
                    if (Array.isArray(item.result_urls)) item.result_urls.forEach(addUrl);
                };

                collectFrom(task);
                if (Array.isArray(task?.results)) {
                    task.results.forEach(collectFrom);
                }
                if (task?.result && typeof task.result === 'object') {
                    collectFrom(task.result);
                }
                return urls;
            }

            function getUrlPath(url) {
                return String(url || '').split('#')[0].split('?')[0].toLowerCase();
            }

            // CDN 结果 URL 每次轮询都会换签名（?e=..&token=..），同一视频在历史
            // 消息与本次轮询里的 URL 必然不同；去重比对必须以「去 query 的原始
            // URL」为身份标识，并兼容 proxyDownloadUrl 编码后的 %2F 形式
            // （事故：会话 66875523 同一视频因签名不同被重复追加展示 4 次）。
            function stripUrlSignature(url) {
                return String(url || '').split('#')[0].split('?')[0];
            }

            function contentIncludesMediaUrl(content, url) {
                const base = stripUrlSignature(url);
                if (!base) return false;
                return content.includes(base) || content.includes(encodeURIComponent(base));
            }

            // 归一化媒体 URL 作为去重 key：解出 /api/download|proxy-image 代理
            // 的内层真实 URL、解码、去签名。直接拿原始 src 当 key，同一视频会
            // 因签名不同被当成不同消息。
            function normalizeMediaUrlKey(url) {
                let u = String(url || '').trim();
                if (!u) return '';
                const proxyMatch = u.match(/^\/api\/(?:download|proxy-image)\?url=([^&#]+)/i);
                if (proxyMatch) {
                    try { u = decodeURIComponent(proxyMatch[1]); } catch (e) { return u.toLowerCase(); }
                    return stripUrlSignature(u).toLowerCase();
                }
                if (/^https?:\/\//i.test(u)) {
                    if (/%[0-9A-Fa-f]{2}/.test(u)) {
                        try { u = decodeURIComponent(u); } catch (e) { /* 非法编码，保留原文 */ }
                    }
                    return stripUrlSignature(u).toLowerCase();
                }
                // 同源相对路径等其余形式：整串作 key（不剥 query，避免把不同资源坍缩成同一 key）
                return u.toLowerCase();
            }

            function isImageResultUrl(url) {
                return /\.(png|jpe?g|gif|webp|svg|bmp|ico)$/.test(getUrlPath(url));
            }

            function isVideoResultUrl(url) {
                return /\.(mp4|webm|mov|avi|mkv)$/.test(getUrlPath(url));
            }

            function hasKnownMediaExtension(url) {
                return isImageResultUrl(url) || isVideoResultUrl(url);
            }

            function filterGenerationUrlsByType(urls, type) {
                return urls.filter(url => {
                    if (type === 'image') {
                        return !isVideoResultUrl(url) && (isImageResultUrl(url) || !hasKnownMediaExtension(url));
                    }
                    if (type === 'video') {
                        return !isImageResultUrl(url) && (isVideoResultUrl(url) || !hasKnownMediaExtension(url));
                    }
                    return true;
                });
            }

            function collectGenerationUrlsByType(tasks, type) {
                const urls = [];
                tasks.forEach(task => {
                    collectGenerationUrls(task).forEach(url => {
                        if (!urls.includes(url)) urls.push(url);
                    });
                });
                return filterGenerationUrlsByType(urls, type);
            }

            function collectGenerationRowsByType(tasks, type) {
                const rows = [];
                const seen = new Set();
                tasks.forEach(task => {
                    const taskId = task.ai_tool_id || task.project_id || task.id;
                    filterGenerationUrlsByType(collectGenerationUrls(task), type).forEach(url => {
                        const key = `${taskId || ''}:${url}`;
                        if (seen.has(key)) return;
                        seen.add(key);
                        // get-status 返回的生成参数元数据（模型/时长/比例/分辨率等，
                        // 见后端 _build_task_meta_payload），结果卡展示与重新编辑/重新生成用
                        rows.push({ result_url: url, ai_tool_id: taskId, meta: task.meta || null });
                    });
                });
                return rows;
            }

            function escapeHtmlAttr(value) {
                return String(value || '')
                    .replace(/&/g, '&amp;')
                    .replace(/"/g, '&quot;')
                    .replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;')
                    .replace(/\\/g, '\\\\')
                    .replace(/'/g, "\\'")
                    .replace(/\n/g, '\\n')
                    .replace(/\r/g, '\\r');
            }

            // 纯 HTML 转义已统一收敛到 web/js/escape.js（window.escapeHtml）。
            // 注意：上方 escapeHtmlAttr 是「JS 字符串字面量」转义器（额外转义反斜杠/
            // 换行，用于往内联 JS 上下文嵌值），语义与 window.escapeHtmlAttr 不同，勿混用。
            const escapeHtml = window.escapeHtml;

            // 内联 onclick 已被 secureSanitize 白名单剥离（防 XSS），点击行为统一改由
            // data-* 属性 + 容器级事件委托驱动（委托注册见 bindGeneratedMediaDelegation）。
            function buildPublishButton(aiToolId, title) {
                if (!aiToolId) return '';
                return `<button class="publish-result-btn" data-publish-tool-id="${escapeHtml(aiToolId)}" data-publish-title="${escapeHtml(title || '')}">发布</button>`;
            }

            // 「入库」按钮：把生成图加入共享资产库（弹窗走 web/js/asset_library.js）
            // 生成图卡会写入消息历史，按钮状态在渲染后的 DOM 中同步。
            function buildAddToAssetLibraryButton(sourceUrl) {
                if (!sourceUrl || !window.AssetLibrary) return '';
                const label = window.t('add_to_asset_library');
                return `<button class="publish-result-btn" data-asset-add-src="${window.escapeHtmlAttr(sourceUrl)}" title="${window.escapeHtmlAttr(label)}">${escapeHtml(label)}</button>`;
            }

            function buildGeneratedMediaRowsHtml(type, rows) {
                if (type === 'image') {
                    return rows.map(row => {
                        const url = row.result_url || '';
                        const displayUrl = proxyImageUrl(url);
                        const aiToolId = row.ai_tool_id || '';
                        const genAttrs = buildGenMetaAttrs('image', row.meta || {});
                        const metaBar = buildGenMetaBarHtml('image', row);
                        const actionButtons = buildGenActionButtonsHtml('image', aiToolId);
                        return `<div class="generated-image-wrapper generated-result-card" data-modal-src="${escapeHtml(displayUrl)}" data-tool-id="${escapeHtml(aiToolId)}" data-tool-title="${escapeHtml(inputText.value || '')}" ${genAttrs}><img src="${escapeHtml(displayUrl)}" class="generated-image" alt="${window.t('generated_result_alt')}">${metaBar}<div class="generated-result-actions">${actionButtons}${buildPublishButton(aiToolId, inputText.value)}${buildAddToAssetLibraryButton(url)}</div></div>`;
                    }).join('');
                }
                if (type === 'video') {
                    return rows.map(row => {
                        const url = row.result_url || '';
                        const displayUrl = proxyDownloadUrl(url);
                        const aiToolId = row.ai_tool_id || '';
                        const genAttrs = buildGenMetaAttrs('video', row.meta || {});
                        const metaBar = buildGenMetaBarHtml('video', row);
                        const actionButtons = buildGenActionButtonsHtml('video', aiToolId);
                        return `<div class="generated-result-card" data-tool-id="${escapeHtml(aiToolId)}" data-tool-title="${escapeHtml(inputText.value || '')}" ${genAttrs}><video src="${escapeHtml(displayUrl)}" controls style="max-width:100%;max-height:400px;border-radius:8px;margin:8px 0;"></video>${metaBar}<div class="generated-result-actions">${actionButtons}${buildPublishButton(aiToolId, inputText.value)}</div></div>`;
                    }).join('');
                }
                return '';
            }

            // 生成结果卡元数据条：模型 | 时长 | 比例 | 分辨率 | 详细信息（图1样式）。
            // 数据同时写入卡片 data-gen-* 属性持久化到会话历史，刷新/重进会话后仍可展示。
            function buildGenMetaAttrs(type, meta) {
                const attrs = [`data-gen-type="${escapeHtml(type)}"`];
                if (meta.model_name) attrs.push(`data-gen-model="${escapeHtml(String(meta.model_name))}"`);
                if (meta.ratio) attrs.push(`data-gen-ratio="${escapeHtml(String(meta.ratio))}"`);
                if (meta.duration != null && meta.duration !== '') attrs.push(`data-gen-duration="${escapeHtml(String(meta.duration))}"`);
                const resolution = type === 'video' ? (meta.resolution || meta.image_size) : meta.image_size;
                if (resolution) attrs.push(`data-gen-resolution="${escapeHtml(String(resolution))}"`);
                return attrs.join(' ');
            }

            function buildGenMetaBarHtml(type, row) {
                const meta = row.meta || {};
                const resolution = type === 'video' ? (meta.resolution || meta.image_size) : meta.image_size;
                const durationText = type === 'video' && meta.duration != null && meta.duration !== '' ? `${meta.duration}s` : '';
                const parts = [];
                if (meta.model_name) parts.push(`<span class="gen-meta-item gen-meta-model">${escapeHtml(String(meta.model_name))}</span>`);
                if (durationText) parts.push(`<span class="gen-meta-item">${escapeHtml(durationText)}</span>`);
                if (meta.ratio) parts.push(`<span class="gen-meta-item">${escapeHtml(String(meta.ratio))}</span>`);
                if (resolution) parts.push(`<span class="gen-meta-item">${escapeHtml(String(resolution))}</span>`);
                if (parts.length === 0) return '';
                const detailBtn = row.ai_tool_id
                    ? `<button type="button" class="gen-meta-detail-btn" data-gen-detail="${escapeHtml(String(row.ai_tool_id))}">${window.t('gen_meta_detail')} <span class="gen-meta-detail-icon">ⓘ</span></button>`
                    : '';
                return `<div class="gen-meta-bar">${parts.join('<span class="gen-meta-sep"></span>')}${detailBtn}</div>`;
            }

            // 重新编辑/重新生成按钮（图2样式）。点击行为由事件委托驱动
            // （内联 onclick 会被 secureSanitize 剥离），参数按 data-tool-id 在
            // 点击时从 get-status 拉取，避免把提示词等长文本塞进持久化 HTML。
            function buildGenActionButtonsHtml(type, aiToolId) {
                if (!aiToolId) return '';
                return `<button type="button" class="gen-action-btn" data-regen-edit="${escapeHtml(type)}" data-tool-id="${escapeHtml(String(aiToolId))}">` +
                    `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>` +
                    `<span>${window.t('gen_re_edit')}</span></button>` +
                    `<button type="button" class="gen-action-btn" data-regen-submit="${escapeHtml(type)}" data-tool-id="${escapeHtml(String(aiToolId))}">` +
                    `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>` +
                    `<span>${window.t('gen_re_generate')}</span></button>`;
            }

            function buildGeneratedTaskContent(type, tasks) {
                const rows = collectGenerationRowsByType(tasks, type);
                if (rows.length === 0) {
                    return type === 'image' ? window.t('image_generation_failed') : window.t('video_generation_failed');
                }
                if (type === 'image') {
                    const html = buildGeneratedMediaRowsHtml('image', rows);
                    return window.t('image_generated') + '\n\n' + html;
                }
                const html = buildGeneratedMediaRowsHtml('video', rows);
                return window.t('video_generated') + '\n\n' + html;
            }

            // 进行中增量内容：已完成（拿到结果 URL）的图片/视频先行展示，末尾附进度文案，
            // 多图/多视频场景不再只显示进度数字干等全部完成。该内容仅存在于前端内存，
            // 不落库——终态仍由 buildGeneratedTaskContent 全量替换并持久化。
            function buildProgressiveTaskContent(type, tasks) {
                const rows = collectGenerationRowsByType(tasks, type);
                const doneCount = tasks.filter(isGenerationSuccess).length;
                const progressText = type === 'image'
                    ? window.t('image_generating_progress', { done: doneCount, total: tasks.length })
                    : window.t('video_generating_progress', { done: doneCount, total: tasks.length });
                if (rows.length === 0) return progressText;
                return buildGeneratedMediaRowsHtml(type, rows) + '\n\n' + progressText;
            }

            // 增量内容变更检测 key：CDN 结果 URL 每次轮询都换签名（见 stripUrlSignature），
            // 直接比内容串会每个轮询周期都重写气泡、图片反复重载闪烁；必须用归一化
            // URL（去签名）+ 完成数比对，变了才重写 DOM。
            function getProgressiveContentKey(type, tasks) {
                const rows = collectGenerationRowsByType(tasks, type);
                const doneCount = tasks.filter(isGenerationSuccess).length;
                return `${doneCount}/${tasks.length}|` + rows.map(row => normalizeMediaUrlKey(row.result_url)).join('|');
            }

            // 生成失败文案（内容违规识别，见 web/js/content_violation.js）：
            // 失败任务的 reason/error 命中违禁/内容安全特征时，返回红色违规气泡文案（不弹窗，气泡即提示）；
            // 否则返回通用失败文案。
            function describeFailedTasks(tasks, type) {
                const fallback = type === 'image' ? window.t('image_generation_failed') : window.t('video_generation_failed');
                const cv = typeof window !== 'undefined' ? window.ContentViolation : null;
                if (!cv || !cv.isViolation) return fallback;
                const failedTasks = (tasks || []).filter(isGenerationFailed);
                for (const task of failedTasks) {
                    const raw = task && (task.reason || task.error || '');
                    if (!raw || !cv.isViolation(raw)) continue;
                    // 文案进入 v-html 渲染通道，必须整体转义（违规标签可能
                    // 透传上游错误消息里的原文，不能拼进 HTML）
                    const friendly = escapeHtml((cv.describe && cv.describe(raw)) || window.t('generation_violation'));
                    return `<span style="color:#dc2626;">${friendly}</span>`;
                }
                return fallback;
            }

            // 提交阶段错误：命中内容违规时返回红色违规文案（不弹窗），否则返回 null（走原通用文案）
            function describeSubmitViolation(raw, type) {
                const cv = typeof window !== 'undefined' ? window.ContentViolation : null;
                if (!cv || !cv.isViolation || !raw || !cv.isViolation(raw)) return null;
                // 同 describeFailedTasks：v-html 通道，先转义再拼 span
                const friendly = escapeHtml((cv.describe && cv.describe(raw)) || window.t('generation_violation'));
                return `<span style="color:#dc2626;">${friendly}</span>`;
            }

            async function persistDirectGenerationResult(task, finalContent) {
                if (task.type === 'image') {
                    const replaced = await replacePendingTask(task.sessionId, 'image_task_submitted', task.projectIds, finalContent);
                    if (!replaced) {
                        await appendMessageToBackend('assistant', finalContent, task.sessionId);
                    }
                    await cleanPendingTasksFromHistory(task.sessionId, 'image_task_submitted', task.projectIds);
                    return;
                }
                if (task.type === 'video') {
                    const replaced = await replacePendingTask(task.sessionId, 'video_task_submitted', task.projectIds, finalContent);
                    if (!replaced) {
                        await appendMessageToBackend('assistant', finalContent, task.sessionId);
                    }
                    await cleanPendingTasksFromHistory(task.sessionId, 'video_task_submitted', task.projectIds);
                }
            }

            function extractProjectIdsFromText(text) {
                if (!text || typeof text !== 'string') return [];
                const match = text.match(/project_ids?[\s\S]{0,40}?\[([^\]]+)\]/i);
                if (match) {
                    return match[1]
                        .split(',')
                        .map(item => item.replace(/["'`\s]/g, ''))
                        .filter(Boolean);
                }

                const ids = [];
                // 兼容 markdown 粗体（**项目ID**: 266）、英文键（project_id: 266）
                // 与复数形式（project_ids：12548，含中文冒号，数字人专家总结的写法）
                const inlineProjectIdPattern = /(?:项目ID|project[_\s-]*ids?)\s*(?:\*\*)?\s*[:：]\s*\*{0,2}\s*([A-Za-z0-9_-]+)/gi;
                let inlineMatch;
                while ((inlineMatch = inlineProjectIdPattern.exec(text)) !== null) {
                    const id = inlineMatch[1];
                    if (id && !ids.includes(id)) ids.push(id);
                }
                return ids;
            }

            function isVideoTaskSummaryText(text) {
                if (!text || typeof text !== 'string') return false;
                return /(视频|video|图生视频|文生视频|image_to_video|text_to_video|视频参数|视频模型|时长|duration_seconds|first_last_frame|multi_reference)/i.test(text);
            }

            function maybeRecoverImageTaskFromAssistantText(text) {
                if (!text || typeof text !== 'string') return;
                if (isVideoTaskSummaryText(text)) return;
                if (!/(图片|图像|image)/i.test(text)) return;
                const projectIds = extractProjectIdsFromText(text);
                if (projectIds.length === 0) return;
                if (hasGeneratedImageResult(projectIds)) return;
                handleImageTaskSubmitted({
                    project_ids: projectIds,
                    message: window.t('image_task_submitted')
                });
            }

            function contentHasGeneratedTaskId(content, id) {
                if (!id) return false;
                const sid = String(id);
                return content.includes(`setModalImageInfo('${sid}'`)
                    || content.includes(`setModalImageInfo("${sid}"`)
                    || content.includes(`publishGeneratedResult("${sid}"`)
                    || content.includes(`publishGeneratedResult(&quot;${sid}&quot;`)
                    // 结果卡片当前 HTML 形态：发布按钮 data-publish-tool-id、
                    // 图片卡片 data-tool-id（带引号闭合，防 1254 误配 12549）
                    || content.includes(`data-publish-tool-id="${sid}"`)
                    || content.includes(`data-tool-id="${sid}"`)
                    // 文件名片段 `<pid>_<时间戳>`；代理 URL 编码后为 %2F<pid>_，
                    // 两种形态都要匹配（只匹配 /<pid>_ 会漏掉编码形态）
                    || content.includes(`/${sid}_`)
                    || content.includes(`%2F${sid}_`);
            }

            // excludeUid：排除轮询气泡自身——增量展示（buildProgressiveTaskContent）会把
            // 已完成结果提前写进轮询消息，终态去重若不自排除会把该气泡误判为重复并删除
            function hasGeneratedImageResult(projectIds, imageUrls = [], excludeUid = null) {
                const ids = Array.isArray(projectIds) ? projectIds.map(String) : [String(projectIds || '')];
                const urls = Array.isArray(imageUrls) ? imageUrls.filter(Boolean) : [];
                return messages.value.some(msg => {
                    if (excludeUid && msg?._uid === excludeUid) return false;
                    const content = msg?.content || '';
                    if (msg?.role !== 'ai' || !content.includes('generated-image-wrapper')) return false;
                    // URL 带一次性 CDN 签名（去签名比对，见 contentIncludesMediaUrl），
                    // 匹配失败时继续走 ID 兜底，不能只信 URL
                    if (urls.length > 0 && urls.some(url => contentIncludesMediaUrl(content, url))) return true;
                    return ids.some(id => contentHasGeneratedTaskId(content, id));
                });
            }

            function maybeRecoverVideoTaskFromAssistantText(text) {
                if (!text || typeof text !== 'string') return;
                if (!/(视频|video)/i.test(text)) return;
                const projectIds = extractProjectIdsFromText(text);
                if (projectIds.length === 0) return;
                if (hasGeneratedVideoResult(projectIds)) return;
                handleVideoTaskSubmitted({
                    project_ids: projectIds,
                    message: window.t('video_task_submitted')
                });
            }

            function hasGeneratedVideoResult(projectIds, videoUrls = [], excludeUid = null) {
                const ids = Array.isArray(projectIds) ? projectIds.map(String) : [String(projectIds || '')];
                const urls = Array.isArray(videoUrls) ? videoUrls.filter(Boolean) : [];
                return messages.value.some(msg => {
                    if (excludeUid && msg?._uid === excludeUid) return false;
                    const content = msg?.content || '';
                    if (msg?.role !== 'ai' || !content.includes('<video')) return false;
                    // 同 hasGeneratedImageResult：URL 去签名比对，失败再走 ID 兜底
                    if (urls.length > 0 && urls.some(url => contentIncludesMediaUrl(content, url))) return true;
                    return ids.some(id => contentHasGeneratedTaskId(content, id));
                });
            }

            function recoverVideoTasksFromAssistantMessages() {
                messages.value.forEach(msg => {
                    if (msg.role === 'ai' && !msg._isPendingTask) {
                        maybeRecoverVideoTaskFromAssistantText(msg.content || '');
                        maybeRecoverImageTaskFromAssistantText(msg.content || '');
                    }
                });
            }

            function normalizeLoadedMessages(messageList) {
                const seenVideoUrls = new Set();
                const seenImageUrls = new Map();
                const normalizedMessages = [];

                messageList.forEach(msg => {
                    const content = msg?.content || '';
                    if (msg?.role === 'ai' && !msg?.isVerification && !content.trim()) {
                        return;
                    }
                    if (msg?.role === 'ai' && content.includes('<video')) {
                        const urls = [];
                        content.replace(/<video[^>]+src=["']([^"']+)["']/gi, (match, url) => {
                            urls.push(normalizeMediaUrlKey(url));
                            return match;
                        });
                        // key 用归一化 URL（解代理+去签名）：同一视频多次追加时签名
                        // 各不相同，拿原始 src 当 key 会导致去重失效、重复展示
                        const key = urls.filter(Boolean).join('|') || content;
                        if (seenVideoUrls.has(key)) return;
                        seenVideoUrls.add(key);
                    }
                    if (msg?.role === 'ai' && content.includes('generated-image-wrapper')) {
                        const urls = [];
                        content.replace(/<img[^>]+src=["']([^"']+)["']/gi, (match, url) => {
                            urls.push(normalizeMediaUrlKey(url));
                            return match;
                        });
                        const key = urls.filter(Boolean).join('|') || content;
                        if (seenImageUrls.has(key)) {
                            const existingIndex = seenImageUrls.get(key);
                            const existingContent = normalizedMessages[existingIndex]?.content || '';
                            if (content.includes('publish-result-btn') && !existingContent.includes('publish-result-btn')) {
                                normalizedMessages[existingIndex] = msg;
                            }
                            return;
                        }
                        seenImageUrls.set(key, normalizedMessages.length);
                    }
                    normalizedMessages.push(msg);
                });
                return normalizedMessages;
            }


            const selectedDuration = ref('auto');
            const videoImageMode = ref('auto'); // 'auto'(智能适配) | 'first_last_frame' | 'multi_reference'，智能体模式默认由大模型按意图判定

            // 素材输出语言：控制图片/视频/数字人/文案素材中的文字与口播语言
            // 'auto' 跟随界面语言（中文界面不注入，英文界面由后端回落 English）
            // '__custom__' 使用自定义输入；其余值为语言名原值（中文/English/日本語/한국어/Español）
            const outputLanguage = ref(localStorage.getItem('marketing_output_language') || 'auto');
            const outputLanguageCustom = ref(localStorage.getItem('marketing_output_language_custom') || '');

            function onOutputLanguageChange() {
                localStorage.setItem('marketing_output_language', outputLanguage.value);
                localStorage.setItem('marketing_output_language_custom', outputLanguageCustom.value.trim());
            }

            function getEffectiveOutputLanguage() {
                if (outputLanguage.value === 'auto') return '';
                if (outputLanguage.value === '__custom__') return outputLanguageCustom.value.trim();
                return outputLanguage.value;
            }

            // 参考图状态（全能参考模式使用）
            const referenceImageFiles = ref([]);
            const referenceInputRef = ref(null);

            // 统一媒体管理（唯一数据源）
            // { id, displayName, type, previewUrl, serverUrl, fileUrl, thumbnailUrl, originalFile, uploading, uploadFailed, compressing, duration, role }
            const mediaItems = ref([]);
            const mediaCounters = ref({ image: 0, video: 0, audio: 0 });

            // @ 引用下拉框状态
            const mentionDropdown = ref({ visible: false, query: '', queryStart: -1, selectedIndex: 0 });

            // TaskConfig 动态模型数据
            const taskConfigReady = ref(false);
            const allImageModels = ref([]);
            const allImageEditModels = ref([]);
            const allTextToVideoModels = ref([]);
            const allImageToVideoModels = ref([]);
            const videoModelConfigs = ref({});
            const availableRatios = ref([]);
            const availableResolutions = ref([]);
            // 驱动可用状态（/api/computing-power-config 的 driver_status）：
            // 模型列表按此过滤未配置/不可用驱动（如无火山引擎时隐藏 Seedream/Seedance），
            // 与 workflow/nodes/image_to_video 页面口径一致；拉取失败时保持 {}（视为全部可用）
            const driverStatus = ref({});

            // LLM 模型数据（用于 Agent 模式对话）
            const allLLMModels = ref([]);
            const llmCatalog = ref(null);
            const selectedLLMModel = ref(null);
            const selectedLLMModelKey = Vue.computed(() => getLLMModelSelectionKey(selectedLLMModel.value));
            const showLLMModelSelect = ref(false);
            const collapsedLLMModels = Vue.computed(() => {
                if (!window.ModelCatalog) return allLLMModels.value;
                return window.ModelCatalog.collapseLlmModels(
                    allLLMModels.value.map((m) => ({
                        ...m,
                        vendor_name: m.vendor,
                        model_id: m.id,
                    })),
                    'llm.marketing',
                    llmCatalog.value,
                );
            });
            const currentLLMTrack = Vue.computed(() => {
                if (!window.ModelCatalog || !selectedLLMModel.value) return 'custom';
                return window.ModelCatalog.inferTrack('llm.marketing', selectedLLMModel.value.name, llmCatalog.value);
            });
            const visibleLLMModels = Vue.computed(() => {
                return collapsedLLMModels.value.map((item) => {
                    const route = item.defaultRoute || item.routes[0] || {};
                    return {
                        id: route.model_id || route.id,
                        name: item.name,
                        vendor: route.vendor_name || route.vendor,
                        vendor_id: route.vendor_id,
                        supportsVl: route.supportsVl || route.supports_vl,
                        supportsThinking: route.supportsThinking || route.supports_thinking,
                        track: item.track,
                    };
                });
            });

            function selectLLMTrack(track) {
                const hit = window.ModelCatalog
                    ? window.ModelCatalog.findCollapsedByTrack(collapsedLLMModels.value, track)
                    : null;
                const route = hit?.defaultRoute;
                if (!route) return;
                const model = allLLMModels.value.find((m) => (
                    m.name === (route.name || route.model)
                    && String(m.vendor_id || '') === String(route.vendor_id || '')
                ));
                if (model) selectLLMModel(model);
            }

            // Verification（ask_user 交互）状态
            const pendingVerificationId = ref(null);
            const showOtherInput = ref(false);
            const otherInputText = ref('');
            const activeOtherVerificationId = ref(null);

            // 用户级算力自动确认上限
            const powerConfirmThreshold = ref(35);
            const powerConfirmThresholdInput = ref(35);
            const powerConfirmDefault = ref(35);
            const powerConfirmIsCustom = ref(false);

            // 用户级单次任务算力上限（power budget，0=不限制；对营销/剧本
            // 智能体任务统一生效，见 script_writer_core/agents/power_budget.py）
            const powerBudgetLimit = ref(0);
            const powerBudgetLimitInput = ref(0);
            const powerBudgetDefault = ref(0);
            const powerBudgetIsCustom = ref(false);

            const aspectRatioMap = {
                'auto':  { label: window.t('ratio_smart'), value: 'auto', w: 20, h: 20 },
                '21:9':  { label: '21:9', value: '21:9', w: 28, h: 12 },
                '16:9':  { label: '16:9', value: '16:9', w: 24, h: 14 },
                '3:2':   { label: '3:2',  value: '3:2',  w: 22, h: 15 },
                '4:3':   { label: '4:3',  value: '4:3',  w: 20, h: 15 },
                '1:1':   { label: '1:1',  value: '1:1',  w: 18, h: 18 },
                '3:4':   { label: '3:4',  value: '3:4',  w: 15, h: 20 },
                '2:3':   { label: '2:3',  value: '2:3',  w: 14, h: 22 },
                '9:16':  { label: '9:16', value: '9:16', w: 12, h: 24 }
            };

            // 当前模型列表
            const currentModels = Vue.computed(() => {
                if (!taskConfigReady.value) return [];
                const isVideoMode = selectedType.value === 'video' ||
                                    (selectedType.value === 'agent' && mediaType.value === 'video');
                if (isVideoMode) {
                    if (hasUploadedImage.value) {
                        // 智能体模式 auto：不按模式过滤，展示全部图生视频模型，
                        // 由大模型判定意图后再在快照层选择兼容模型。
                        // 直连模式 auto：提交时会按素材形态落定为具体模式（resolveConcreteVideoImageMode），
                        // 模型列表必须同步按落定模式过滤，否则用户会选中「参考生」模型，
                        // 提交时却带 first_last_frame，触发 MODEL_INPUT_UNSUPPORTED。
                        const effectiveMode = (selectedType.value !== 'agent' && videoImageMode.value === 'auto')
                            ? resolveConcreteVideoImageMode()
                            : videoImageMode.value;
                        if (effectiveMode === 'auto') {
                            return allImageToVideoModels.value;
                        }
                        // 有图片时根据生效模式过滤支持的图生视频模型
                        const imageModes = effectiveMode === 'multi_reference'
                            ? ['multi_reference', 'first_last_with_ref']
                            : ['first_last_frame', 'first_last_with_ref'];
                        return allImageToVideoModels.value.filter(m => {
                            const modes = m.supportedImageModes || ['first_last_frame'];
                            return modes.some(mode => imageModes.includes(mode));
                        });
                    }
                    return allTextToVideoModels.value;
                }
                const hasImageReferences = hasUploadedImage.value
                    || agentImageFiles.value.length > 0
                    || mediaItems.value.some(item => item.type === 'image');
                return hasImageReferences && allImageEditModels.value.length
                    ? allImageEditModels.value
                    : allImageModels.value;
            });

            // 当前可选比例
            const currentRatios = Vue.computed(() => {
                return availableRatios.value.map(r => aspectRatioMap[r] || { label: r, value: r, w: 18, h: 18 });
            });

            // 当前可选分辨率
            const currentResolutions = Vue.computed(() => availableResolutions.value);
            const currentVideoResolutionOptions = Vue.computed(() => {
                if (!isVideoMode.value || !window.TaskConfig || typeof window.TaskConfig.getVideoResolutionOptions !== 'function') {
                    return [];
                }
                const modelValue = getCurrentVideoModelValue();
                return modelValue ? window.TaskConfig.getVideoResolutionOptions(modelValue) : [];
            });

            // 是否为视频模式
            const isVideoMode = Vue.computed(() => {
                return selectedType.value === 'video' ||
                       (selectedType.value === 'agent' && mediaType.value === 'video');
            });

            // 当前所选视频模型是否走人脸遮盖预处理（seedance2.0 系列），用于显隐「是否处理人脸」
            const currentVideoModelNeedsFaceMask = Vue.computed(() => {
                if (!isVideoMode.value) return false;
                const shortKey = selectedModelKey.value
                    ? selectedModelKey.value.split('_image_to_video')[0].split('_text_to_video')[0]
                    : '';
                const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                return config?.needs_face_mask === true;
            });

            const isSeedance25FollowReferenceVideo = Vue.computed(() => {
                if (!isVideoMode.value) return false;
                const key = `${selectedVideoModelKey.value || ''} ${selectedModelKey.value || ''} ${selectedVideoModelName.value || ''}`;
                const is25 = /seedance[_\s-]?2[._]?5/i.test(key);
                return is25 && Array.isArray(agentVideoFiles.value) && agentVideoFiles.value.length > 0;
            });

            // 当前视频场景（与 currentModels 过滤口径一致：无图→文生视频；有图按 videoImageMode→图生/多参考）
            const currentVideoScene = Vue.computed(() => {
                if (!isVideoMode.value) return '';
                if (!hasUploadedImage.value) return 'video.text_to_video';
                return window.ModelCatalog && window.ModelCatalog.sceneForVideoImageMode
                    ? window.ModelCatalog.sceneForVideoImageMode(videoImageMode.value)
                    : 'video.image_to_video';
            });

            // 当前视频模型所处轨道：'value'（性价比）| 'quality'（效果）| 'custom'（非推荐模型，两按钮均不高亮）
            const currentVideoTrack = Vue.computed(() => {
                if (!isVideoMode.value) return 'custom';
                const model = currentModels.value.find(m => m.key === selectedVideoModelKey.value || m.name === selectedVideoModelName.value);
                if (model?.track) return model.track;
                if (window.ModelCatalog && model) {
                    return window.ModelCatalog.inferTrack(currentVideoScene.value, model.short_key || model.value || model.key, null);
                }
                return 'custom';
            });

            // 切换轨道：选中该场景该轨道的推荐模型，复用 selectModel 完成偏好同步
            function selectVideoTrack(track) {
                if (!window.ModelCatalog) return;
                const hit = window.ModelCatalog.findTaskByTrack(currentModels.value, currentVideoScene.value, null, track);
                if (hit) selectModel(hit);
            }

            const selectedModel = Vue.computed({
                get() {
                    return isVideoMode.value ? selectedVideoModelName.value : selectedImageModel.value;
                },
                set(value) {
                    if (isVideoMode.value) {
                        selectedVideoModelName.value = value || '';
                    } else {
                        selectedImageModel.value = value || '';
                    }
                }
            });

            const selectedModelKey = Vue.computed({
                get() {
                    return isVideoMode.value ? selectedVideoModelKey.value : selectedImageModelKey.value;
                },
                set(value) {
                    if (isVideoMode.value) {
                        selectedVideoModelKey.value = value || '';
                    } else {
                        selectedImageModelKey.value = value || '';
                    }
                }
            });

            // 输出格式 schema：当前模型 task-configs params_schema 中 key==='output_format'
            // 且 type==='select' 的项（仅 GPT Image 2.6 系列下发），取不到返回 null 不渲染选择 UI
            const imageOutputFormatSchema = Vue.computed(() => {
                if (isVideoMode.value) return null;
                if (!window.TaskConfig || typeof window.TaskConfig.getTaskByKey !== 'function') return null;
                const task = window.TaskConfig.getTaskByKey(selectedModelKey.value);
                const schema = (task && Array.isArray(task.params_schema)) ? task.params_schema : [];
                return schema.find(p => p && p.key === 'output_format' && p.type === 'select') || null;
            });

            function getCurrentVideoModelValue() {
                const model = currentModels.value.find(m => m.key === selectedVideoModelKey.value || m.name === selectedVideoModelName.value);
                return model?.value || selectedVideoModelKey.value || '';
            }

            function ensureSelectedVideoResolution() {
                if (!window.TaskConfig || typeof window.TaskConfig.getVideoResolutionOptions !== 'function') {
                    selectedVideoResolution.value = '';
                    return '';
                }
                const modelValue = getCurrentVideoModelValue();
                const options = modelValue ? window.TaskConfig.getVideoResolutionOptions(modelValue) : [];
                if (!options.length) {
                    selectedVideoResolution.value = '';
                    return '';
                }
                const values = options.map(option => option.value);
                if (!selectedVideoResolution.value || !values.includes(selectedVideoResolution.value)) {
                    selectedVideoResolution.value = (
                        typeof window.TaskConfig.getDefaultVideoResolution === 'function'
                            ? window.TaskConfig.getDefaultVideoResolution(modelValue)
                            : null
                    ) || options[0].value;
                }
                return selectedVideoResolution.value;
            }

            // 数字时长选项 ≤ 此数量时用紧凑点选（无滚动、无输入）；≥4 用横滚+输入
            const DURATION_COMPACT_MAX = 3;

            // 当前视频时长选项（根据选中模型动态计算，videoModelConfigs 使用简短 key）
            const currentDurationOptions = Vue.computed(() => {
                if (!isVideoMode.value || !selectedModelKey.value) return ['auto', 3, 5, 8, 10, 15];
                const model = currentModels.value.find(m => m.key === selectedModelKey.value);
                const shortKey = model ? model.value : '';
                const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                if (config && config.durations && config.durations.length > 0) {
                    return ['auto', ...config.durations];
                }
                return ['auto', 3, 5, 8, 10, 15];
            });

            const numericDurationOptions = Vue.computed(() => {
                return currentDurationOptions.value.filter(d => typeof d === 'number');
            });

            const isDurationCompact = Vue.computed(() => {
                return numericDurationOptions.value.length <= DURATION_COMPACT_MAX;
            });

            // 横滚+输入模式下输入框展示（auto 时为空，仅展示合法秒数）
            const durationInputText = ref('');
            const durationChipScroll = ref(null);

            function syncDurationInputFromSelection() {
                durationInputText.value = selectedDuration.value === 'auto'
                    ? ''
                    : String(selectedDuration.value);
            }

            function snapDuration(value) {
                const options = numericDurationOptions.value;
                if (!options.length) return null;
                const n = Number(value);
                if (!Number.isFinite(n)) return null;
                if (options.includes(n)) return n;
                let best = options[0];
                let bestDist = Math.abs(options[0] - n);
                for (let i = 1; i < options.length; i++) {
                    const dist = Math.abs(options[i] - n);
                    if (dist < bestDist) {
                        best = options[i];
                        bestDist = dist;
                    }
                }
                return best;
            }

            function scrollActiveDurationChipIntoView() {
                const root = durationChipScroll.value;
                if (!root) return;
                const active = root.querySelector('.duration-chip.active');
                if (active && typeof active.scrollIntoView === 'function') {
                    active.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
                }
            }

            function selectDuration(dur) {
                selectedDuration.value = dur;
                syncDurationInputFromSelection();
                if (dur !== 'auto' && !isDurationCompact.value) {
                    nextTick(() => scrollActiveDurationChipIntoView());
                }
            }

            function onDurationInputCommit(event) {
                const raw = String(event?.target?.value ?? durationInputText.value ?? '').trim();
                if (raw === '') {
                    syncDurationInputFromSelection();
                    return;
                }
                const parsed = parseInt(raw, 10);
                if (!Number.isFinite(parsed)) {
                    syncDurationInputFromSelection();
                    return;
                }
                const snapped = snapDuration(parsed);
                if (snapped == null) {
                    syncDurationInputFromSelection();
                    return;
                }
                if (snapped !== parsed) {
                    const msg = window.t
                        ? window.t('duration_invalid_snapped', { dur: snapped })
                        : `Adjusted to nearest supported ${snapped}s`;
                    showError(msg);
                }
                selectDuration(snapped);
            }

            function getCurrentVideoModelConfig() {
                if (!selectedModelKey.value) return null;
                const model = currentModels.value.find(m => m.key === selectedModelKey.value);
                const shortKey = model ? model.value : '';
                return shortKey ? videoModelConfigs.value[shortKey] : null;
            }

            function getMaxSupportedDuration(config) {
                const durations = (config?.durations || []).filter(d => typeof d === 'number');
                return durations.length > 0 ? Math.max(...durations) : 15;
            }

            // 上传素材（视频/音频）总时长上限：平台配置上限 与 所选模型最大生成时长 取小；
            // 未选模型/模型无时长档位时回落到平台上限。
            // 与 getMaxSupportedDuration 的 15s 兜底不同：那是「auto 时长提交」的计费行为，不能复用。
            // 注意：切换模型后已上传素材超出新上限不做追溯清理，仅新增上传时按本上限校验。
            function computeUploadDurationLimit(modelConfig, serverCap) {
                const nums = (modelConfig?.durations || []).filter(d => typeof d === 'number');
                if (nums.length === 0) return serverCap;
                return Math.min(serverCap, Math.max(...nums));
            }

            const effectiveUploadDurationLimit = Vue.computed(() =>
                computeUploadDurationLimit(getCurrentVideoModelConfig(), maxVideoDurationSeconds.value));

            function resolveSelectedDurationForSubmission() {
                if (selectedDuration.value === 'auto') {
                    return getMaxSupportedDuration(getCurrentVideoModelConfig());
                }
                return selectedDuration.value;
            }

            function formatDurationOption(duration) {
                if (duration === 'auto') return window.t ? window.t('duration_auto') : 'Auto';
                return window.t ? window.t('duration_seconds', { dur: duration }) : `${duration}s`;
            }

            // 选中时长变化时同步输入框（模型切换回退等路径）
            Vue.watch(selectedDuration, () => {
                syncDurationInputFromSelection();
            }, { immediate: true });

            // 是否显示参考图上传（全能参考/智能适配模式下）
            const showAddSubject = Vue.computed(() => {
                return isVideoMode.value && ['multi_reference', 'auto'].includes(videoImageMode.value);
            });

            // 当前模型是否支持尾帧
            const supportsLastFrame = Vue.computed(() => {
                if (!isVideoMode.value || !selectedModelKey.value) return true;
                const model = currentModels.value.find(m => m.key === selectedModelKey.value);
                const shortKey = model ? model.value : '';
                const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                return config?.supports_last_frame !== false;
            });

            // 当前模式下最大图片数量
            const maxImageCount = Vue.computed(() => {
                if (!isVideoMode.value) return 99;
                if (videoImageMode.value === 'first_last_frame') {
                    return supportsLastFrame.value ? 2 : 1;
                }
                // 全能参考模式
                const model = currentModels.value.find(m => m.key === selectedModelKey.value);
                const shortKey = model ? model.value : '';
                const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                return config?.max_multi_ref_images || 5;
            });

            // 算力消耗（根据当前模式和模型动态计算）
            const computingPower = Vue.computed(() => {
                if (!taskConfigReady.value || !selectedModelKey.value) return 0;

                const isImageMode = selectedType.value === 'image' ||
                                    (selectedType.value === 'agent' && mediaType.value === 'image');

                if (isImageMode) {
                    // 图片模式：使用 TaskConfig 获取算力（不传 duration）
                    return window.TaskConfig?.getComputingPower
                        ? window.TaskConfig.getComputingPower(selectedModelKey.value, null, {})
                        : 0;
                }

                if (isVideoMode.value) {
                    // 视频模式：使用 TaskConfig 获取算力（传 duration 和 image_mode context）
                    const model = currentModels.value.find(m => m.key === selectedModelKey.value);
                    const shortKey = model ? model.value : '';
                    if (!shortKey) return 0;

                    const context = {};
                    // 首尾帧模式且有2张图时，使用 first_last_with_tail 修饰符
                    // 智能适配(auto)：按素材形态落定具体模式后同样适用该修饰规则
                    if (resolveConcreteVideoImageMode() === 'first_last_frame') {
                        const imageCount = mediaItems.value.filter(m => m.type === 'image').length;
                        if (imageCount > 1) {
                            context.image_mode = 'first_last_with_tail';
                        } else {
                            context.image_mode = 'first_last_frame';
                        }
                    } else {
                        context.image_mode = resolveConcreteVideoImageMode();
                    }
                    const videoResolution = ensureSelectedVideoResolution();
                    if (videoResolution) {
                        context.resolution = videoResolution;
                    }

                    return window.TaskConfig?.getComputingPower
                        ? window.TaskConfig.getComputingPower(shortKey, resolveSelectedDurationForSubmission(), context)
                        : 0;
                }

                return 0;
            });

            // ========== 算力余额相关 ==========
            const computingPowerBalance = ref('--');
            const showPowerLogsModal = ref(false);
            const showRechargeModal = ref(false);
            const showFeedbackModal = ref(false);
            // 意见反馈（server-config；默认开启，与社区版一致）
            const showFeedbackQr = ref(true);
            const feedbackQrUrl = ref('/files/二维码.jpg');
            const rechargeState = ref('loading');
            const rechargePackages = ref([]);
            const rechargeError = ref('');
            const selectedPackage = ref(null);
            const qrCodeUrl = ref('');
            let powerRefreshTimer = null;

            const powerLevelClass = computed(() => {
                const val = parseFloat(String(computingPowerBalance.value).replace(/,/g, ''));
                if (isNaN(val)) return '';
                if (val < 100) return 'low-power';
                if (val < 1000) return 'medium-power';
                return 'high-power';
            });

            async function loadComputingPower() {
                try {
                    const response = await fetch('/api/user/computing_power', {
                        headers: { 'Authorization': `Bearer ${authToken.value}` }
                    });
                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    if (data.success) {
                        const power = data.data?.computing_power || 0;
                        computingPowerBalance.value = power.toLocaleString();
                    } else {
                        computingPowerBalance.value = '--';
                    }
                } catch (error) {
                    console.error('加载算力失败:', error);
                    computingPowerBalance.value = '--';
                }
            }

            function startComputingPowerRefresh() {
                if (powerRefreshTimer) clearTimeout(powerRefreshTimer);
                const randomInterval = 30000 + Math.random() * 15000;
                powerRefreshTimer = setTimeout(async () => {
                    try {
                        await loadComputingPower();
                    } catch (error) {
                        console.error('[算力刷新] 出错:', error);
                    } finally {
                        startComputingPowerRefresh();
                    }
                }, randomInterval);
            }

            function stopComputingPowerRefresh() {
                if (powerRefreshTimer) {
                    clearTimeout(powerRefreshTimer);
                    powerRefreshTimer = null;
                }
            }

            // 页面卸载时清理定时器和事件监听，防止内存泄漏
            onUnmounted(() => {
                stopComputingPowerRefresh();
                document.removeEventListener('click', onDocumentClick);
                document.removeEventListener('click', _closeMenuHandler);
                document.removeEventListener('paste', handleDocumentPaste);
                document.removeEventListener('al-status-change', syncAssetLibraryStatus);
                cleanup();
            });

            function openComputingPowerLogs() {
                // 兼容期双写：登录态以 localStorage.auth_token 为准
                const hasSession = !!authToken.value;
                if (!hasSession) { showError(window.t('auth_missing')); return; }
                showPowerLogsModal.value = true;
            }

            function closeComputingPowerLogs() {
                showPowerLogsModal.value = false;
            }

            async function handleRechargeClick() {
                if (window.RechargeCenter && typeof window.RechargeCenter.open === 'function') {
                    await window.RechargeCenter.open({
                        onLocalBlocked: (msg) => showError(msg),
                        onPaid: () => loadComputingPower(),
                    });
                    return;
                }
                try {
                    const response = await fetch('/api/system/server-config');
                    const data = await response.json();
                    if (data.data && data.data.is_local) {
                        showError(window.t('local_recharge_hint'));
                        return;
                    }
                } catch (e) {
                    console.error('获取配置失败:', e);
                }
                showRechargeModal.value = true;
                await loadRechargePackages();
            }

            function closeRechargeModal() {
                showRechargeModal.value = false;
                rechargeState.value = 'loading';
                rechargePackages.value = [];
                selectedPackage.value = null;
                qrCodeUrl.value = '';
                rechargeError.value = '';
            }

            function openFeedbackModal() {
                if (!showFeedbackQr.value) return;
                showFeedbackModal.value = true;
            }

            function closeFeedbackModal() {
                showFeedbackModal.value = false;
            }

            async function loadRechargePackages() {
                rechargeState.value = 'loading';
                try {
                    // token 走 Authorization 头，不再拼进 URL（防 Referer/日志/历史记录泄漏）
                    const reqHeaders = authToken.value
                        ? { 'Authorization': `Bearer ${authToken.value}` } : {};
                    const response = await fetch('/api/recharge/packages', { headers: reqHeaders });
                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    rechargePackages.value = data.packages || [];
                    rechargeState.value = 'packages';
                } catch (e) {
                    console.error('加载充值套餐失败:', e);
                    rechargeError.value = window.t('load_packages_failed');
                    rechargeState.value = 'error';
                }
            }

            function backToPackageList() {
                rechargeState.value = 'packages';
                selectedPackage.value = null;
                qrCodeUrl.value = '';
            }

            async function selectRechargePackage(pkg) {
                selectedPackage.value = pkg;
                rechargeState.value = 'qrcode';
                qrCodeUrl.value = '';

                try {
                    let paymentIp = '0.0.0.0';
                    try {
                        const ipResponse = await fetch('https://api.ipify.org?format=json');
                        const ipData = await ipResponse.json();
                        paymentIp = ipData.ip || '0.0.0.0';
                    } catch (e) {
                        console.error('获取用户IP失败:', e);
                    }

                    const response = await fetch('/api/recharge/wechat-pay', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            user_id: userId.value,
                            package_id: pkg.package_id,
                            auth_token: authToken.value,
                            is_wechat_browser: false,
                            payment_ip: paymentIp
                        })
                    });

                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    if (data.code_url) {
                        qrCodeUrl.value = window.buildPaymentQrUrl(data.code_url, 200);
                    } else {
                        throw new Error(data.error || window.t('create_order_failed'));
                    }
                } catch (e) {
                    console.error('创建支付订单失败:', e);
                    rechargeError.value = e.message;
                    rechargeState.value = 'error';
                }
            }

            // @ 引用可选项：本地上传媒体（平面）+ 共享资产库（目录逐级懒加载）
            // 资产条目 isAsset=true，插入 `@资产:{id}` token（提交时由
            // AssetLibrary.resolveMentionTokens 还原为 markdown 图片）。
            // 模式（mentionAssetView.mode）：
            //   root   — 一级固定两项：「全部资产」（所有资产分页）+「资产目录」；
            //   groups — 资产目录层：各分组列表（目录多时不污染一级菜单）；
            //   assets — 某个分组（或全部）内的资产，滚动到底自动翻页（lite 接口）；
            //   search — @ 后输入了关键字，跨组搜索，同样翻页。
            // assets 记录 returnMode（root/groups），返回条回到进入前的层级。
            const mentionGroups = Vue.ref({ loaded: false, loading: false, groups: [], ungroupedCount: 0 });
            const mentionAssetView = Vue.ref({ mode: 'root', groupId: null, groupName: '', page: 0, items: [], hasMore: false, loading: false, returnMode: 'root' });
            let mentionSearchTimer = null;

            function ensureMentionGroups() {
                if (!window.AssetLibrary) return;
                if (mentionGroups.value.loaded || mentionGroups.value.loading) return;
                mentionGroups.value.loading = true;
                window.AssetLibrary.fetchMentionGroups().then(res => {
                    mentionGroups.value.groups = res.groups;
                    mentionGroups.value.ungroupedCount = res.ungroupedCount;
                    mentionGroups.value.loaded = true;
                }).finally(() => { mentionGroups.value.loading = false; });
            }

            function resetMentionAssetView(mode, groupId = null, groupName = '', returnMode = 'root') {
                mentionAssetView.value = { mode, groupId, groupName, page: 0, items: [], hasMore: false, loading: false, returnMode };
            }

            function loadMentionAssetPage(nextPage) {
                const view = mentionAssetView.value;
                if (view.loading || (view.page >= 1 && !view.hasMore)) return;
                view.loading = true;
                const snapshot = view;  // 防竞态：模式已切走时丢弃过期响应
                const req = view.mode === 'search'
                    ? window.AssetLibrary.fetchMentionItemsPaged({ keyword: mentionDropdown.value.query, page: nextPage, pageSize: 30 })
                    : window.AssetLibrary.fetchMentionItemsPaged({ groupId: view.groupId, page: nextPage, pageSize: 30 });
                req.then(res => {
                    if (mentionAssetView.value !== snapshot) return;
                    view.items = view.items.concat(res.items);
                    view.page = nextPage;
                    view.hasMore = res.hasMore;
                }).finally(() => {
                    if (mentionAssetView.value === snapshot) view.loading = false;
                });
            }

            function enterMentionGroup(groupId, groupName) {
                if (groupId === '__folders__') {
                    // 「资产目录」：进入分组列表层
                    resetMentionAssetView('groups');
                    ensureMentionGroups();
                    return;
                }
                const returnMode = groupId === null ? 'root' : 'groups';
                resetMentionAssetView('assets', groupId, groupName, returnMode);
                loadMentionAssetPage(1);
            }

            function backToMentionGroups(item) {
                const target = (item && item.target) || 'groups';
                if (target === 'root') {
                    resetMentionAssetView('root');
                    return;
                }
                resetMentionAssetView('groups');
                ensureMentionGroups();
            }

            // @ 后输入关键字：300ms 防抖后切 search 模式拉取；清空关键字回到一级
            function scheduleMentionSearch(query) {
                if (mentionSearchTimer) clearTimeout(mentionSearchTimer);
                if (!query) {
                    if (mentionAssetView.value.mode === 'search') resetMentionAssetView('root');
                    return;
                }
                mentionSearchTimer = setTimeout(() => {
                    resetMentionAssetView('search');
                    loadMentionAssetPage(1);
                }, 300);
            }

            // 下拉滚到近底部时翻下一页（assets/search 模式）
            function onMentionDropdownScroll(e) {
                const el = e.target;
                const view = mentionAssetView.value;
                if (view.mode === 'root' || view.mode === 'groups' || !view.hasMore || view.loading) return;
                if (el.scrollHeight - el.scrollTop - el.clientHeight > 60) return;
                loadMentionAssetPage(view.page + 1);
            }

            // 当前模式的扁平可选项（键盘 ↑↓/Enter 与鼠标共用同一顺序）
            const mentionFlatItems = Vue.computed(() => {
                const view = mentionAssetView.value;
                const q = (mentionDropdown.value.query || '').toLowerCase();
                const local = mediaItems.value
                    .filter(m => m.fileUrl && !m.uploading && !m.uploadFailed)
                    .filter(m => !q || m.displayName.toLowerCase().includes(q))
                    .map(m => ({ id: m.id, kind: 'media', displayName: m.displayName, type: m.type, thumbnailUrl: m.thumbnailUrl }));
                if (view.mode === 'root') {
                    // 一级固定两项：全部资产（点开即所有资产）+ 资产目录（点开才见分组）
                    const directories = [
                        { id: 'group-all', kind: 'group', groupId: null, groupName: window.t('mention_all_assets'), count: null },
                        { id: 'group-folders', kind: 'group', groupId: '__folders__', groupName: window.t('mention_asset_folders'), count: null },
                    ];
                    return local.concat(directories);
                }
                if (view.mode === 'groups') {
                    const back = [{ id: 'mention-back', kind: 'back', target: 'root' }];
                    const directories = [
                        { id: 'group-ungrouped', kind: 'group', groupId: 'ungrouped', groupName: window.t('mention_ungrouped'), count: mentionGroups.value.ungroupedCount },
                    ].concat(mentionGroups.value.groups.map(g => ({
                        id: `group-${g.id}`, kind: 'group', groupId: g.id, groupName: g.name, count: g.assetCount
                    })));
                    return back.concat(directories);
                }
                const assets = view.items.map(a => ({
                    id: `asset-${a.id}`, kind: 'asset', assetId: a.id, displayName: a.name,
                    type: 'asset', thumbnailUrl: a.thumb, isAsset: true
                }));
                const back = view.mode === 'assets'
                    ? [{ id: 'mention-back', kind: 'back', target: view.returnMode || 'root' }]
                    : [];
                return back.concat(local, assets);
            });

            const hasPendingAgentImages = Vue.computed(() => {
                if (selectedType.value !== 'agent') return false;
                // 从 mediaItems 检查是否有待处理的媒体
                const pendingImages = mediaItems.value.some(m => m.type === 'image' && (m.uploading || m.uploadFailed || !m.serverUrl));
                const pendingVideos = mediaItems.value.some(m => m.type === 'video' && (m.uploading || m.compressing || m.uploadFailed || !m.serverUrl));
                return pendingImages || pendingVideos;
            });

            // ===== 图片 URL 校验与等待公共函数 =====
            function isHttpUrl(url) {
                return typeof url === 'string' && url.startsWith('http');
            }

            function getCurrentImageServerUrl() {
                const candidates = [
                    uploadedImageServerUrl.value,
                    uploadedImageUrl.value
                ];
                return candidates.find(isHttpUrl) || null;
            }

            function getUploadedImageServerUrl() {
                const candidates = [
                    uploadedImageServerUrl.value,
                    uploadedImageUrl.value
                ];
                return candidates.find(isHttpUrl) || null;
            }

            /**
             * 等待图片全部上传完成（uploading → false）
             * 返回 true=全部完成 / false=超时
             */
            async function waitForAgentImagesUploaded(timeoutMs = 10000) {
                const allImagesReady = () => mediaItems.value.filter(m => m.type === 'image').every(m => !m.uploading);
                if (allImagesReady()) return true;
                return new Promise(resolve => {
                    let resolved = false;
                    let unwatch = null;
                    let timer = null;

                    const done = (result) => {
                        if (resolved) return;
                        resolved = true;
                        if (unwatch) unwatch();
                        if (timer) clearTimeout(timer);
                        resolve(result);
                    };

                    unwatch = Vue.watch(allImagesReady, (ready) => { if (ready) done(true); });
                    timer = setTimeout(() => done(false), timeoutMs);
                });
            }

            /**
             * 等待单图服务器 HTTP URL 就绪
             * 返回 HTTP URL 或 null（不会返回 blob: / 空 / 非字符串）
             */
            async function waitForImageServerUrl(timeoutMs = 10000) {
                const url = getCurrentImageServerUrl();
                if (url) return url;

                return new Promise(resolve => {
                    let resolved = false;
                    let unwatch = null;
                    let timer = null;

                    const done = (result) => {
                        if (resolved) return;
                        resolved = true;
                        if (unwatch) unwatch();
                        if (timer) clearTimeout(timer);
                        resolve(result);
                    };

                    unwatch = Vue.watch(
                        () => getCurrentImageServerUrl(),
                        (url) => { if (url) done(url); }
                    );
                    timer = setTimeout(() => done(null), timeoutMs);
                });
            }

            async function waitForUploadedImageServerUrl(timeoutMs = 10000) {
                const url = getUploadedImageServerUrl();
                if (url) return url;

                return new Promise(resolve => {
                    let resolved = false;
                    let unwatch = null;
                    let timer = null;

                    const done = (result) => {
                        if (resolved) return;
                        resolved = true;
                        if (unwatch) unwatch();
                        if (timer) clearTimeout(timer);
                        resolve(result);
                    };

                    unwatch = Vue.watch(
                        () => getUploadedImageServerUrl(),
                        (url) => { if (url) done(url); }
                    );
                    timer = setTimeout(() => done(null), timeoutMs);
                });
            }

            function collectCurrentMessageMedia() {
                // 直接从 mediaItems 收集（统一数据源）
                return mediaItems.value
                    .filter(m => m.serverUrl || m.previewUrl)
                    .map(m => ({ type: m.type, url: m.serverUrl || m.previewUrl, thumbnailUrl: m.thumbnailUrl }));
            }

            function collectAgentMediaPayload(currentMessageMedia = collectCurrentMessageMedia()) {
                const imageUrls = [];
                const thumbnailUrls = [];
                const videoUrls = [];
                const audioUrls = [];

                // isReusableMediaUrl：http(s) 或站内 /upload/ 相对路径均可提交
                // （后端 13572 修复后参考图落库标准形态即相对路径），排除 blob:/data:
                currentMessageMedia.forEach(media => {
                    if (media.type === 'image' && isReusableMediaUrl(media.url) && !imageUrls.includes(media.url)) {
                        imageUrls.push(media.url);
                        thumbnailUrls.push(isReusableMediaUrl(media.thumbnailUrl) ? media.thumbnailUrl : media.url);
                    } else if (media.type === 'video' && isReusableMediaUrl(media.url) && !videoUrls.includes(media.url)) {
                        videoUrls.push(media.url);
                    } else if (media.type === 'audio' && isReusableMediaUrl(media.url) && !audioUrls.includes(media.url)) {
                        audioUrls.push(media.url);
                    }
                });

                return {
                    image_urls: imageUrls,
                    thumbnail_urls: thumbnailUrls,
                    video_urls: videoUrls,
                    audio_urls: audioUrls
                };
            }

            function getMediaPreviewLabel(type, count) {
                if (type === 'image') return window.t('image_label', { num: count });
                if (type === 'video') return window.t('video_label', { num: count });
                if (type === 'audio') return `${window.t('audio_tag')} ${count}`;
                return '';
            }

            function renderMediaPreview(media, counters) {
                counters[media.type] = (counters[media.type] || 0) + 1;
                const label = getMediaPreviewLabel(media.type, counters[media.type]);
                // 持久化守卫：消息内容会原样入库，blob:/data: 刷新后失效（丢图）。
                // 未上传完成（仅有本地预览地址）的媒体以占位文本落库，不输出媒体标签。
                if (!isReusableMediaUrl(media.url)) {
                    return `${label} ${window.t('media_not_persisted_hint')}`;
                }
                if (media.type === 'image') {
                    const displayUrl = proxyImageUrl(media.thumbnailUrl || media.url);  // 显示用缩略图
                    const fullUrl = proxyImageUrl(media.url);  // 点击查看原图
                    return `${label} <img src="${escapeHtml(displayUrl)}" style="max-height:160px;border-radius:8px;cursor:zoom-in;" data-full-src="${escapeHtml(fullUrl)}" alt="${label}">`;
                }
                if (media.type === 'video') {
                    return `${label} <video src="${escapeHtmlAttr(proxyDownloadUrl(media.url))}" style="max-height:160px;border-radius:8px;" controls muted></video>`;
                }
                if (media.type === 'audio') {
                    return `${label} <audio src="${escapeHtmlAttr(proxyDownloadUrl(media.url))}" controls style="width:100%;max-height:40px;border-radius:8px;"></audio>`;
                }
                return '';
            }

            function buildUserMessageContent(text) {
                const parts = [text];
                const counters = {};
                collectCurrentMessageMedia().forEach(media => {
                    const preview = renderMediaPreview(media, counters);
                    if (preview) parts.push(preview);
                });
                return parts.join('\n\n');
            }

            const filteredMentionItems = mentionFlatItems;

            // 是否显示视频模式按钮（视频模式 + 有图片/媒体时）
            const showVideoModeBtn = Vue.computed(() => {
                if (!isVideoMode.value) return false;
                // 直连视频模式：始终提供「首尾帧/多图参考」二选一生成模式切换，
                // 让用户在提交前明确生成方式（面板不提供 auto，auto 仅在智能体模式出现）。
                if (selectedType.value === 'video') return true;
                // 智能体模式：有媒体时再显示（含 auto 智能适配项）。
                const hasMedia = hasUploadedImage.value || mediaItems.value.length > 0;
                return hasMedia;
            });

            // 视频模式显示值：直连视频模式不提供 auto 选项，
            // 默认的智能适配按素材形态显示落定后的具体模式；智能体模式原样显示
            const videoImageModeDisplay = Vue.computed(() => {
                if (selectedType.value !== 'agent' && videoImageMode.value === 'auto') {
                    return resolveConcreteVideoImageMode();
                }
                return videoImageMode.value;
            });

            // 用户信息
            const userId = ref('');
            const authToken = ref('');
            const userPhone = ref('');
            const userEmail = ref('');
            const worldId = ref('');

            // ========== 计算属性 ==========
            const currentDate = computed(() => {
                const now = new Date();
                const month = now.getMonth() + 1;
                const day = now.getDate();
                return window.t('date_format', { month: month, day: day });
            });

            const userInitial = computed(() => {
                if (userPhone.value) return userPhone.value.charAt(0).toUpperCase();
                if (userEmail.value) return userEmail.value.charAt(0).toUpperCase();
                return 'U';
            });

            const maskEmail = (email) => {
                if (!email || !email.includes('@')) return email || '';
                const [local, domain] = email.split('@');
                if (local.length <= 2) {
                    return local[0] + '***@' + domain;
                }
                return local.substring(0, 2) + '***@' + domain;
            };

            const maskedPhone = computed(() => {
                const phone = userPhone.value;
                const email = userEmail.value;
                // 无手机号但有邮箱时显示掩码邮箱
                if (!phone && email) return maskEmail(email);
                if (!phone || phone.length < 7) return phone || (email ? maskEmail(email) : '');
                return phone.substring(0, 3) + '****' + phone.substring(7);
            });

            const filteredSessions = computed(() => {
                if (!searchQuery.value) return sessions.value;
                const q = searchQuery.value.toLowerCase();
                return sessions.value.filter(s =>
                    (s.title || '').toLowerCase().includes(q)
                );
            });

            // ========== 方法 ==========

            // 显示错误
            let _showErrorTimer = null;
            function showError(msg) {
                errorMessage.value = msg;
                if (_showErrorTimer) clearTimeout(_showErrorTimer);
                _showErrorTimer = setTimeout(() => { errorMessage.value = ''; }, 5000);
            }

            const assetsTotalPages = computed(() => {
                return Math.max(1, Math.ceil((assetsTotal.value || 0) / assetsPageSize));
            });

            function switchView(view) {
                activeView.value = view;
                if (view === 'assets' && assetItems.value.length === 0) {
                    loadAssets(1);
                }
            }

            function normalizeAssetRecord(item) {
                return {
                    ...item,
                    result_url: String(item?.result_url || '').trim()
                };
            }

            async function loadAssets(page = 1) {
                if (!userId.value) return;
                assetsLoading.value = true;
                try {
                    const params = new URLSearchParams({
                        user_id: userId.value,
                        page: String(page),
                        page_size: String(assetsPageSize),
                        has_result_url: 'true'
                    });
                    const response = await fetch(`/api/ai-tools/history?${params.toString()}`, {
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        }
                    });
                    if (!checkAuthResponse(response)) return;
                    const result = await response.json();
                    if (!result.success) {
                        throw new Error(result.message || 'load assets failed');
                    }
                    const payload = result.data || {};
                    const rows = Array.isArray(payload.data) ? payload.data : [];
                    assetItems.value = rows
                        .map(normalizeAssetRecord)
                        .filter(item => item.result_url);
                    assetsTotal.value = Number(payload.total || assetItems.value.length || 0);
                    assetsPage.value = Number(payload.page || page || 1);
                } catch (error) {
                    console.error('加载资产失败:', error);
                    showError(window.t('asset_load_failed'));
                } finally {
                    assetsLoading.value = false;
                }
            }

            function isAssetVideo(asset) {
                return isVideoResultUrl(asset?.result_url || asset?.video_path || '');
            }

            // 竖屏视频卡片用 CSS aspect-ratio（必须是 `9 / 16`，不能写 `9:16`）
            function parseAspectParts(ratio) {
                if (!ratio || typeof ratio !== 'string') return null;
                const normalized = ratio.trim().toLowerCase();
                if (normalized === 'adaptive' || normalized === 'auto') return null;
                const parts = normalized.split(/[:/x×]/);
                if (parts.length !== 2) return null;
                const w = parseFloat(parts[0]);
                const h = parseFloat(parts[1]);
                if (!w || !h) return null;
                return { w, h };
            }

            function assetPreviewStyle(asset) {
                if (!isAssetVideo(asset)) return null;
                const parts = parseAspectParts(asset?.ratio);
                if (!parts || parts.h <= parts.w) return null;
                return { aspectRatio: `${parts.w} / ${parts.h}` };
            }

            function applyAssetVideoAspect(event) {
                const video = event && event.target;
                if (!video || !video.videoWidth || !video.videoHeight) return;
                if (video.videoHeight <= video.videoWidth) return;
                const preview = video.closest('.asset-preview');
                if (preview) {
                    preview.style.aspectRatio = `${video.videoWidth} / ${video.videoHeight}`;
                }
            }

            function formatAssetType(asset) {
                if (isAssetVideo(asset)) return window.t('video');
                return window.t('image');
            }

            function formatAssetDate(value) {
                if (!value) return '';
                const d = new Date(value);
                if (Number.isNaN(d.getTime())) return '';
                const year = d.getFullYear();
                const month = String(d.getMonth() + 1).padStart(2, '0');
                const day = String(d.getDate()).padStart(2, '0');
                return `${year}-${month}-${day}`;
            }

            // 发布资产到灵感页
            async function publishAsset(asset) {
                if (!asset || asset.published) return;
                const aiToolId = asset.id;
                if (!aiToolId) return;
                currentModalImageInfo = { aiToolId: aiToolId, published: false, suggestedTitle: asset.prompt || '' };
                showPublishTitleModal(asset.prompt || '');
            }

            // 跳转到登录页面，带上当前页面路径以便登录后跳回
            function redirectToLogin() {
                const currentPath = window.location.pathname + window.location.search;
                const redirectUrl = encodeURIComponent(currentPath);
                window.location.href = `/index.html?login=1&redirect_url=${redirectUrl}`;
            }

            // 检查 API 响应是否为认证失败（401），先走自愈，cookie 也失效才跳登录页
            function checkAuthResponse(response) {
                if (response.status === 401) {
                    handleAuth401();
                    return false;
                }
                return true;
            }

            // 401 统一自愈入口：先清 localStorage 残留 token 并探测 HttpOnly cookie
            // 会话，cookie 仍有效则 reload 无感恢复（生成中/轮询中不再被直接踢到
            // 登录页打断进度）；cookie 也失效才引导重新登录。
            // 页面内所有请求（axios/裸 fetch）均携带下方 authToken.value，因此它
            // 即"本次 401 请求所携带的 token"，传给自愈模块做顶号株连防护
            // （2026-12-13 "登录后又自动登出"事故，详见 web/js/auth_self_heal.js）。
            function handleAuth401() {
                if (window.authSelfHeal && typeof window.authSelfHeal.handle401 === 'function') {
                    window.authSelfHeal.handle401({
                        onLoginExpired: redirectToLogin,
                        failedToken: authToken.value || ''
                    });
                } else {
                    redirectToLogin();
                }
            }

            // 格式化时间
            function formatTime(timestamp) {
                if (!timestamp) return '';
                const d = new Date(timestamp);
                const h = String(d.getHours()).padStart(2, '0');
                const m = String(d.getMinutes()).padStart(2, '0');
                return `${h}:${m}`;
            }

            // 格式化短日期
            function formatShortDate(timestamp) {
                if (!timestamp) return '';
                const d = new Date(timestamp);
                const now = new Date();
                const diff = now - d;
                if (diff < 86400000) {
                    return formatTime(timestamp);
                }
                return `${d.getMonth() + 1}/${d.getDate()}`;
            }

            // 图片/媒体 URL 代理辅助函数（幂等：已是同源或已代理 URL 则原样返回）
            // 外部图床签名 URL 走 /api/proxy-image，由后端重新签名或代理，避免过期后无法显示。
            function proxyImageUrl(url) {
                if (!url) return url;
                const rawUrl = String(url).trim();
                if (!rawUrl) return rawUrl;
                if (rawUrl.startsWith('/api/proxy-image')) return rawUrl;
                if (rawUrl.startsWith('data:') || rawUrl.startsWith('blob:')) return rawUrl;
                if (rawUrl.startsWith('/') && !rawUrl.startsWith('//')) return rawUrl;
                try {
                    const parsed = new URL(rawUrl, window.location.origin);
                    if (parsed.origin === window.location.origin) {
                        return parsed.pathname + parsed.search + parsed.hash;
                    }
                    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
                        return `/api/proxy-image?url=${encodeURIComponent(parsed.href)}`;
                    }
                } catch (e) {
                    if (/^https?:\/\//i.test(rawUrl)) {
                        return `/api/proxy-image?url=${encodeURIComponent(rawUrl)}`;
                    }
                }
                return rawUrl;
            }

            function proxyDownloadUrl(url, filename) {
                if (!url) return url;
                const rawUrl = String(url).trim();
                if (!rawUrl) return rawUrl;
                if (rawUrl.startsWith('/api/download') || rawUrl.startsWith('/api/proxy-image')) return rawUrl;
                if (rawUrl.startsWith('data:') || rawUrl.startsWith('blob:')) return rawUrl;
                if (rawUrl.startsWith('/') && !rawUrl.startsWith('//')) return rawUrl;
                try {
                    const parsed = new URL(rawUrl, window.location.origin);
                    if (parsed.origin === window.location.origin) {
                        return parsed.pathname + parsed.search + parsed.hash;
                    }
                    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
                        const fn = filename ? `&filename=${encodeURIComponent(filename)}` : '';
                        return `/api/download?url=${encodeURIComponent(parsed.href)}${fn}`;
                    }
                } catch (e) {
                    if (/^https?:\/\//i.test(rawUrl)) {
                        const fn = filename ? `&filename=${encodeURIComponent(filename)}` : '';
                        return `/api/download?url=${encodeURIComponent(rawUrl)}${fn}`;
                    }
                }
                return rawUrl;
            }

            // ===== 生成中占位卡片（图片/视频生成进度可视化）=====
            // 图片/视频生成轮询、提交初始气泡、历史恢复占位都只往 msg.content 写纯文本
            // 进度文案（image_generating_progress 等 i18n 键）。渲染层在此统一识别这些
            // 已知文案，替换为带图标与动画的「生成中」卡片；未命中时原样走 Markdown 管线。
            let generatingPendingMatchers = null;

            function escapeRegExpString(text) {
                return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            }

            // 匹配器由当前语言的 i18n 模板动态构造（window.t 不传参数时 {done}/{total}
            // 保留原样，可拿到模板原文），语言切换后按 locale 缓存键自动重建
            function getGeneratingPendingMatchers() {
                const locale = (window.ZJTi18n && window.ZJTi18n.getLocale) ? window.ZJTi18n.getLocale() : '';
                if (generatingPendingMatchers && generatingPendingMatchers.locale === locale) {
                    return generatingPendingMatchers.matchers;
                }
                const progressPattern = (key) => '^' + escapeRegExpString(window.t(key))
                    .replace('\\{done\\}', '(\\d+|\\?)')
                    .replace('\\{total\\}', '(\\d+)') + '$';
                const exactPattern = (key) => '^' + escapeRegExpString(window.t(key)) + '$';
                const suffixPattern = (key) => escapeRegExpString(window.t(key)) + '$';
                generatingPendingMatchers = {
                    locale,
                    matchers: {
                        imageProgress: new RegExp(progressPattern('image_generating_progress')),
                        videoProgress: new RegExp(progressPattern('video_generating_progress')),
                        imageWaiting: new RegExp(exactPattern('generating_image')),
                        videoWaiting: new RegExp(exactPattern('generating_video')),
                        placeholder: new RegExp(exactPattern('generating_placeholder')),
                        imageSuffix: new RegExp(suffixPattern('image_task_suffix')),
                        videoSuffix: new RegExp(suffixPattern('video_task_suffix'))
                    }
                };
                return generatingPendingMatchers.matchers;
            }

            const GEN_PENDING_ICONS = {
                image: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2.5"/><circle cx="8.8" cy="10" r="1.7"/><path d="M4.5 17.5l4.7-4.7 3.4 3.4 3-3 3.9 3.9"/></svg>',
                video: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M10.2 9.3l5.2 2.7-5.2 2.7z" fill="currentColor" stroke="none"/></svg>',
                generic: '<svg class="gen-pending-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9"/></svg>'
            };

            // 识别进度文案并返回卡片 HTML；非进度文案返回 null（继续走 Markdown 管线）。
            // 卡片为硬编码模板 + i18n 文案（escapeHtml）+ 纯数字捕获组，内容全部可信
            function buildGeneratingPendingCard(text) {
                if (!text || typeof text !== 'string' || text.length > 300) return null;
                const matchers = getGeneratingPendingMatchers();
                let type = null;
                let done = null;
                let total = null;

                let match = text.match(matchers.imageProgress);
                if (match) {
                    type = 'image'; done = match[1]; total = match[2];
                }
                if (!type) {
                    match = text.match(matchers.videoProgress);
                    if (match) {
                        type = 'video'; done = match[1]; total = match[2];
                    }
                }
                if (!type && matchers.imageWaiting.test(text)) type = 'image';
                if (!type && matchers.videoWaiting.test(text)) type = 'video';
                if (!type && matchers.placeholder.test(text)) type = 'generic';
                // 提交初始气泡：后端 message + 「，图片/视频生成中...」后缀
                if (!type && matchers.imageSuffix.test(text)) type = 'image';
                if (!type && matchers.videoSuffix.test(text)) type = 'video';
                if (!type) return null;

                const labelKey = type === 'image' ? 'image_generating_label'
                    : (type === 'video' ? 'video_generating_label' : 'generating_placeholder');
                const label = escapeHtml(window.t(labelKey));

                // done/total 均为数字时展示确定进度；'?'（轮询错误退避）或无计数
                // （提交初始气泡/占位文案）走不定进度动画
                const hasNumericProgress = /^\d+$/.test(done) && /^\d+$/.test(total);
                let countHtml = '';
                let fillHtml = '<span class="gen-pending-fill gen-pending-fill--indeterminate"></span>';
                if (hasNumericProgress) {
                    const totalNum = parseInt(total, 10);
                    const pct = totalNum > 0 ? Math.min(100, Math.round((parseInt(done, 10) / totalNum) * 100)) : 0;
                    countHtml = `<span class="gen-pending-count">${escapeHtml(done)}/${escapeHtml(total)}</span>`;
                    fillHtml = `<span class="gen-pending-fill" style="width:${pct}%"></span>`;
                } else if (done && total) {
                    countHtml = `<span class="gen-pending-count">${escapeHtml(done)}/${escapeHtml(total)}</span>`;
                }

                return `<div class="gen-pending-card" data-gen-type="${type}">` +
                    `<div class="gen-pending-thumb">${GEN_PENDING_ICONS[type]}</div>` +
                    '<div class="gen-pending-body">' +
                    `<div class="gen-pending-title"><span class="gen-pending-label">${label}</span>${countHtml}</div>` +
                    `<div class="gen-pending-track">${fillHtml}</div>` +
                    '</div></div>';
            }

            // 渲染 Markdown
            function renderMarkdown(text) {
                if (!text) return '';

                // 「生成中」进度文案（图片/视频生成轮询写入）替换为可视化卡片
                const pendingCard = buildGeneratingPendingCard(text);
                if (pendingCard !== null) return pendingCard;

                // 图文转视频：脚本 JSON 渲染为结构化确认卡（article-to-video）
                if (window.MarketingArticleCard) {
                    const transformed = window.MarketingArticleCard.transformMessageText(text);
                    if (transformed !== null) text = transformed;
                }

                // 步骤1：保护已有的 markdown 图片语法 ![alt](url)，用占位符替换
                const imgPlaceholders = [];
                text = text.replace(/!\[[^\]]*\]\([^)]+\)/g, (match) => {
                    imgPlaceholders.push(match);
                    return `\n__IMG_PH_${imgPlaceholders.length - 1}__\n`;
                });

                // 步骤2：保护已有的 markdown 链接语法 [text](url)，用占位符替换
                const linkPlaceholders = [];
                text = text.replace(/\[[^\]]+\]\([^)]+\)/g, (match) => {
                    linkPlaceholders.push(match);
                    return `__LINK_PH_${linkPlaceholders.length - 1}__`;
                });

                // 步骤3：处理普通 URL 边界 —— URL 后紧跟中文等非空白字符时插入空格
                // 防止 marked.js 将中文字符错误包含进 URL。提前到媒体 URL 转换之前
                // 执行（0aa4dc0a）：粘连形态（"…mp33. 口播"）先被拆出空格，后面的
                // 音视频 URL 正则才能命中扩展名边界
                text = text.replace(/(https?:\/\/[^\s<>"'\]]+)([^\x00-\x7F\s])/g, '$1 $2');

                // 步骤4：将裸视频 URL 转换为 <video> 标签（路径含视频扩展名，可带查询参数）
                // 扩展名后必须是「URL 不可能继续」的字符（空白/全半角标点/结尾/纯数字）；
                // 紧跟字母或路径符号（. / ? = & % # + ~ -）视为 URL 仍在继续，保守不转换
                // ——旧前瞻（空白/]/,/)/结尾）过窄，全角标点（mp3。/mp3））、粘连数字
                // （mp33.，扩展名后数字不可能是文件 URL 的一部分）与句点会让转换静默
                // 失败，裸 URL 降级成普通链接（0aa4dc0a 事故）
                const videoUrlPattern = /(https?:\/\/[^\s<>"'\]]+?\.(?:mp4|webm|mov|avi|mkv))(\?[^\s<>"'\]]*)?(?=$|[^\w?=&%#+~./-]|\d)/gi;
                text = text.replace(videoUrlPattern, (match, base, query) => {
                    const fullUrl = query ? base + query : base;
                    return `\n<video src="${escapeHtml(fullUrl)}" style="max-height:160px;border-radius:8px;" controls preload="metadata"></video>\n`;
                });

                // 步骤4.5：将裸音频 URL 转换为 <audio controls> 播放器（TTS 试听等）
                const audioUrlPattern = /(https?:\/\/[^\s<>"'\]]+?\.(?:mp3|wav|m4a|ogg|aac|flac))(\?[^\s<>"'\]]*)?(?=$|[^\w?=&%#+~./-]|\d)/gi;
                text = text.replace(audioUrlPattern, (match, base, query) => {
                    const fullUrl = query ? base + query : base;
                    return `\n<audio src="${escapeHtml(fullUrl)}" controls preload="none" style="width:100%;max-width:340px;height:40px;border-radius:8px;display:block;margin:6px 0;"></audio>\n`;
                });

                // 步骤5：将裸图片 URL 转换为 Markdown 图片格式（扩展名边界规则同步步骤4）
                const imageUrlPattern = /(https?:\/\/[^\s<>"'\]]+?\.(?:png|jpg|jpeg|gif|webp|svg|bmp|ico))(?=$|[^\w?=&%#+~./-]|\d)/gi;
                text = text.replace(imageUrlPattern, (url) => {
                    return `\n![${window.t('image_alt')}](${url})\n`;
                });

                // 步骤6：恢复链接占位符
                text = text.replace(/__LINK_PH_(\d+)__/g, (match, idx) => {
                    return linkPlaceholders[parseInt(idx)];
                });

                // 步骤7：恢复图片占位符
                text = text.replace(/__IMG_PH_(\d+)__/g, (match, idx) => {
                    return imgPlaceholders[parseInt(idx)];
                });

                // 解析 Markdown
                let html = marked.parse(text);

                // 净化前迁移：历史存量消息（commit 0bf53fe 之前生成结果以已渲染 HTML
                // 入库）的内联 onclick 携带点击放大/发布行为，secureSanitize 的白名单
                // 会剥掉全部 on* 属性，先把已知模式改写为 data-* 属性，未知模式删除。
                if (typeof window.migrateLegacyOnclick === 'function') {
                    html = window.migrateLegacyOnclick(html);
                }

                // 强制净化：DOMPurify 白名单（web/js/security.js），剥离事件属性、
                // javascript:/data: URI 与 script/iframe/base 等危险标签。
                // 库缺失时降级为纯文本，绝不放行未净化 HTML。
                if (typeof window.DOMPurify === 'undefined' || typeof window.secureSanitize !== 'function') {
                    return escapeHtml(text);
                }
                html = window.secureSanitize(html);

                // 为图片添加样式和点击事件（跳过已由 buildGeneratedMediaRowsHtml 处理的图片）
                html = html.replace(/<img([^>]*)>/g, (match, attrs) => {
                    // 跳过已有 generated-image class 的图片，它们由父级 div 的 data-modal-src 委托处理
                    if (attrs.includes('generated-image')) return match;
                    // 提取 src 属性
                    const srcMatch = attrs.match(/src="([^"]*)"/);
                    const src = srcMatch ? srcMatch[1] : '';
                    const displaySrc = proxyImageUrl(src);
                    const proxiedAttrs = srcMatch
                        ? attrs.replace(/src="[^"]*"/, `src="${displaySrc}"`)
                        : attrs;

                    // 添加样式；点击放大由 data-full-src + 事件委托驱动
                    return `<img${proxiedAttrs} style="max-width:300px;max-height:200px;border-radius:8px;cursor:zoom-in;" data-full-src="${escapeHtml(displaySrc)}" alt="${window.t('image_alt')}">`;
                });


                // 兜底重新签名：历史已存库消息中「点击放大」目标地址
                // （data-full-src/data-modal-src 可能来自会过期的图床原始 URL）。
                // proxyImageUrl 对已是代理 URL（同源）幂等，新生成内容不受影响。
                html = html.replace(/\sdata-(full|modal)-src="([^"]*)"/g, (_m, kind, u) =>
                    ` data-${kind}-src="${escapeHtml(proxyImageUrl(u))}"`
                );
                html = html.replace(/(<img\b(?=[^>]*\bgenerated-image\b)(?=[^>]*\ssrc="))([^>]*?)\ssrc="([^"]*)"/gi, (_m, prefix, attrs, src) =>
                    `${prefix}${attrs} src="${proxyImageUrl(src)}"`
                );

                // 音频链接 → 内联播放器：LLM 可能把试听音频包装成 markdown 链接
                // （[试听](xxx.mp3)），点击新窗口体验差，统一替换为 <audio controls>。
                html = html.replace(/<a\b[^>]*href="(https?:\/\/[^"]*?\.(?:mp3|wav|m4a|ogg|aac|flac)(?:\?[^"]*)?)"[^>]*>([\s\S]*?)<\/a>/gi,
                    (match, href, linkText) => {
                        const label = /试听|preview|listen/i.test(linkText) ? '' :
                            `<span style="font-size:12px;color:var(--muted);margin-right:6px;">${escapeHtml(linkText.slice(0, 30))}</span>`;
                        return `<span style="display:inline-flex;align-items:center;margin:4px 0;">${label}<audio src="${proxyDownloadUrl(href)}" controls preload="none" style="height:36px;max-width:320px;border-radius:8px;vertical-align:middle;"></audio></span>`;
                    });

                // 兜底重新签名：<video>/<audio>/<source> 的原始 src。
                // 同因：commit 0bf53fe 之前生成的视频/音频以已渲染 HTML 入库，src 写死的是
                // 会过期的图床原始 URL，renderMarkdown 既有处理只覆盖 <img>。此处统一走
                // /api/download 代理（后端识别 CDN 后 302 到重新签名地址，支持 Range 播放）。
                // proxyDownloadUrl 对已是代理 URL（同源）幂等，新生成内容不受影响。
                html = html.replace(/<(video|audio|source)\b([^>]*?)\ssrc="([^"]*)"/gi, (_m, tag, attrs, src) =>
                    `<${tag}${attrs} src="${proxyDownloadUrl(src)}"`
                );

                return html;
            }

            // 图片放大弹窗
            function showImageModal(src, aiToolId, suggestedTitle) {
                const modal = document.getElementById('imgModal');
                const img = document.getElementById('imgModalImg');
                const video = document.getElementById('imgModalVideo');
                if (modal && img) {
                    if (video) { video.style.display = 'none'; video.pause(); }
                    img.style.display = '';
                    img.src = src;
                    modal.style.display = 'flex';
                    if (aiToolId) {
                        setModalImageInfo(aiToolId, suggestedTitle);
                    } else {
                        resetModalImageInfo();
                    }
                }
            }

            // 生成结果点击行为的事件委托（全局只绑一次）。
            // 背景：内联 onclick 会被 secureSanitize 的白名单剥离（XSS 防护），
            // 新生成的「点击放大/发布」内容与净化迁移后的历史存量消息统一通过
            // data-full-src / data-modal-src / data-publish-tool-id 属性驱动。
            function bindGeneratedMediaDelegation() {
                if (window.__generatedMediaDelegationBound) return;
                window.__generatedMediaDelegationBound = true;
                document.addEventListener('click', (e) => {
                    if (!e.target || typeof e.target.closest !== 'function') return;
                    // 发布按钮在 wrapper 内部，先于「点击放大」分支处理以避免冒泡误触
                    const publishBtn = e.target.closest('[data-publish-tool-id]');
                    if (publishBtn) {
                        publishGeneratedResult(
                            publishBtn.getAttribute('data-publish-tool-id') || '',
                            publishBtn.getAttribute('data-publish-title') || ''
                        );
                        return;
                    }
                    // 「入库」按钮：加入共享资产库（弹窗由公共模块提供）
                    const addAssetBtn = e.target.closest('[data-asset-add-src]');
                    if (addAssetBtn) {
                        const src = addAssetBtn.getAttribute('data-asset-add-src') || '';
                        const card = addAssetBtn.closest('[data-tool-title]');
                        if (src && window.AssetLibrary) {
                            window.AssetLibrary.promptAdd({
                                sourceUrl: src,
                                name: ((card && card.getAttribute('data-tool-title')) || '').slice(0, 60)
                            });
                        }
                        return;
                    }
                    // 「详细信息」：展开/收起该结果的生成参数面板（懒加载 get-status）
                    const detailBtn = e.target.closest('[data-gen-detail]');
                    if (detailBtn) {
                        toggleGeneratedResultDetails(detailBtn);
                        return;
                    }
                    // 「重新编辑」：把该结果的提示词/模型/比例/时长/分辨率/参考图恢复到输入区
                    const editBtn = e.target.closest('[data-regen-edit]');
                    if (editBtn) {
                        handleGeneratedResultEdit(editBtn);
                        return;
                    }
                    // 「重新生成」：按原参数直接重提生成任务（不经 LLM 编排）
                    const regenBtn = e.target.closest('[data-regen-submit]');
                    if (regenBtn) {
                        handleGeneratedResultRegenerate(regenBtn);
                        return;
                    }
                    // 元数据条/详情面板区域内的点击不触发「点击放大」（面板在
                    // data-modal-src 卡片内部，不拦会被冒泡误判为放大请求）
                    if (e.target.closest('.gen-meta-bar, .gen-meta-details')) return;
                    const zoomTarget = e.target.closest('img[data-full-src], [data-modal-src]');
                    if (!zoomTarget) return;
                    const src = zoomTarget.getAttribute('data-full-src')
                        || zoomTarget.getAttribute('data-modal-src') || '';
                    const toolId = zoomTarget.getAttribute('data-tool-id');
                    showImageModal(src, toolId || null, zoomTarget.getAttribute('data-tool-title') || '');
                });
            }

            // ============ 历史存量生成图卡片补「入库」按钮 ============
            // 背景：「入库」按钮上线前生成的消息以旧 HTML 存库，回放时生成图卡片只有
            // 「发布」。渲染后扫描聊天 DOM，为缺按钮的生成图卡片补齐（幂等）；点击行为
            // 复用上方 data-asset-add-src 全局委托，弹窗与权限校验由 AssetLibrary 提供。

            // 从卡片 img 的 src 还原入库源地址：/api/proxy-image?url=ENC 反解出原始外链
            // （入库直连图床，避免服务端 aiohttp 自请求带鉴权的代理接口），本站路径
            // （/upload/...）原样返回（后端直接复制本地文件）；data:/blob: 不可入库。
            function resolveAssetSourceFromImgSrc(src) {
                const raw = String(src || '').trim();
                if (!raw || /^(data|blob):/i.test(raw)) return '';
                const m = raw.match(/^\/api\/proxy-image\?url=([^&]+)/);
                if (!m) return raw;
                try { return decodeURIComponent(m[1]); } catch (e) { return ''; }
            }

            function augmentGeneratedImageCards(root) {
                if (!root || !window.AssetLibrary) return;
                maybeShowAigcNotice(root);
                root.querySelectorAll('.generated-image-wrapper').forEach(wrapper => {
                    if (wrapper.querySelector('[data-asset-add-src]')) return;
                    const img = wrapper.querySelector('img.generated-image') || wrapper.querySelector('img');
                    if (!img) return;
                    const sourceUrl = resolveAssetSourceFromImgSrc(img.getAttribute('src'));
                    if (!sourceUrl) return;
                    let actions = wrapper.querySelector('.generated-result-actions');
                    if (!actions) {
                        actions = document.createElement('div');
                        actions.className = 'generated-result-actions';
                        wrapper.appendChild(actions);
                    }
                    actions.insertAdjacentHTML('beforeend', buildAddToAssetLibraryButton(sourceUrl));
                });
                window.AssetLibrary.applyAddButtonState(root);
            }

            // 聊天容器随视图切换 v-if 销毁重建：watch template ref，容器出现/重建后重挂
            // Observer。回调直接同步扫描（幂等）——rAF 在后台标签页会被节流，导致
            // 切走期间完成的生成结果延迟补按钮。
            function bindGeneratedImageCardAugmenter() {
                Vue.watch(chatMessages, (el) => {
                    if (!el || el.__cardAugmenterBound) return;
                    el.__cardAugmenterBound = true;
                    const observer = new MutationObserver(() => augmentGeneratedImageCards(el));
                    observer.observe(el, { childList: true, subtree: true });
                    augmentGeneratedImageCards(el);
                }, { immediate: true });
            }

            // ========== 生成结果卡：详细信息 / 重新编辑 / 重新生成 ==========
            // 元数据来源：get-status 返回的 task.meta（后端 _build_task_meta_payload）。
            // 点击时拉取而非持久化进 HTML：提示词等长文本不进会话历史，旧消息无需迁移。

            async function fetchGeneratedTaskMeta(toolId) {
                if (!toolId) return null;
                try {
                    // 轮询凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                    const res = await axios.get(`/api/get-status/${encodeURIComponent(toolId)}`);
                    const task = res.data && Array.isArray(res.data.tasks) ? res.data.tasks[0] : null;
                    return (task && task.meta) || null;
                } catch (e) {
                    console.warn('[Regen] 获取任务元数据失败:', e);
                    return null;
                }
            }

            // 「详细信息」展开面板：全部走 DOM textContent 渲染（提示词是不可信文本，
            // 不拼 HTML），字段按可用性逐行展示
            function renderGeneratedTaskDetails(panel, meta) {
                // 生成方式枚举翻译为界面文案（first_last_frame/multi_reference 有现成 key）
                let imageModeText = '';
                if (meta.image_mode) {
                    const modeKey = meta.image_mode === 'multi_reference' ? 'multi_reference'
                        : meta.image_mode === 'first_last_with_ref' ? 'first_last_frame_mode'
                        : 'first_last_frame';
                    imageModeText = `${window.t(modeKey)} (${meta.image_mode})`;
                }
                const rows = [
                    ['gen_details_model', meta.model_name],
                    ['gen_details_ratio', meta.ratio],
                    ['gen_details_duration', (meta.duration != null && meta.duration !== '') ? `${meta.duration}s` : ''],
                    ['gen_details_resolution', meta.resolution || meta.image_size],
                    ['gen_details_image_mode', imageModeText],
                    ['gen_details_create_time', meta.create_time],
                    ['gen_details_prompt', meta.prompt]
                ].filter(([, value]) => value !== null && value !== undefined && value !== '');
                panel.textContent = '';
                if (rows.length === 0) {
                    panel.textContent = window.t('gen_details_unavailable');
                    return;
                }
                rows.forEach(([key, value]) => {
                    const row = document.createElement('div');
                    row.className = 'gen-details-row';
                    const label = document.createElement('span');
                    label.className = 'gen-details-label';
                    label.textContent = window.t(key);
                    const val = document.createElement('span');
                    val.className = 'gen-details-value' + (key === 'gen_details_prompt' ? ' gen-details-prompt' : '');
                    val.textContent = String(value);
                    row.appendChild(label);
                    row.appendChild(val);
                    panel.appendChild(row);
                });
            }

            async function toggleGeneratedResultDetails(btn) {
                const card = btn.closest('.generated-result-card');
                if (!card) return;
                let panel = card.querySelector('.gen-meta-details');
                if (!panel) {
                    panel = document.createElement('div');
                    panel.className = 'gen-meta-details';
                    panel.hidden = true;
                    card.appendChild(panel);
                }
                if (!panel.hidden) {
                    panel.hidden = true;
                    return;
                }
                panel.hidden = false;
                if (panel.dataset.loaded === '1') return;
                panel.textContent = window.t('loading');
                const toolId = btn.getAttribute('data-gen-detail') || card.getAttribute('data-tool-id') || '';
                const meta = await fetchGeneratedTaskMeta(toolId);
                if (!meta) {
                    panel.textContent = window.t('gen_details_unavailable');
                    return;
                }
                renderGeneratedTaskDetails(panel, meta);
                panel.dataset.loaded = '1';
            }

            // 中性提示 toast（成功类反馈；showError 是红色错误样式，不适用）
            let _showNoticeTimer = null;
            function showNotice(msg) {
                noticeMessage.value = msg;
                if (_showNoticeTimer) clearTimeout(_showNoticeTimer);
                _showNoticeTimer = setTimeout(() => { noticeMessage.value = ''; }, 5000);
            }

            // ========== AIGC 内容标识一次性引导条（深度合成合规，docs/backend/aigc_marking.md） ==========
            const aigcNoticeVisible = ref(false);
            const AIGC_NOTICE_DISMISS_KEY = 'marketing_aigc_notice_dismissed';

            function dismissAigcNotice() {
                aigcNoticeVisible.value = false;
                try { localStorage.setItem(AIGC_NOTICE_DISMISS_KEY, '1'); } catch (e) { /* 隐私模式忽略 */ }
            }

            function openAigcSettings() {
                // 新标签页打开首页并直达"设置→内容标识"（index_app.js 处理 ?aigc_tab=1）
                window.open('/index.html?aigc_tab=1', '_blank');
            }

            // 首次出现生成结果卡时展示（flag 在展示时写入，确保全程仅提示一次）
            function maybeShowAigcNotice(root) {
                if (!root || aigcNoticeVisible.value) return;
                let dismissed = false;
                try { dismissed = localStorage.getItem(AIGC_NOTICE_DISMISS_KEY) === '1'; } catch (e) { /* 忽略 */ }
                if (dismissed) return;
                if (root.querySelector('.generated-result-card')) {
                    aigcNoticeVisible.value = true;
                    try { localStorage.setItem(AIGC_NOTICE_DISMISS_KEY, '1'); } catch (e) { /* 忽略 */ }
                }
            }

            // 重新编辑：落库分辨率档位 → 输入栏选项文案。
            // 2K/4K 在界面上是 i18n 文案（高清 2K / 超清 4K），3K 等其余档位保持原样
            // （Seedream 5.0 / 5.0 Pro 的 3K 没有单独文案）。
            function imageResolutionLabels() {
                return {
                    resolution_2k: window.t('resolution_2k'),
                    resolution_4k: window.t('resolution_4k')
                };
            }

            function imageSizeToUiResolution(size, labels) {
                const raw = String(size || '').trim();
                if (!raw) return '';
                const upper = raw.toUpperCase();
                if (upper === 'AUTO') return 'auto';
                if (upper === '2K') return (labels && labels.resolution_2k) || '2K';
                if (upper === '4K') return (labels && labels.resolution_4k) || '4K';
                return upper;
            }

            function uiResolutionToImageSize(uiValue, labels) {
                const raw = String(uiValue || '').trim();
                if (!raw || raw.toLowerCase() === 'auto') return '';
                const label2k = labels && labels.resolution_2k;
                const label4k = labels && labels.resolution_4k;
                if (label2k && raw === label2k) return '2K';
                if (label4k && raw === label4k) return '4K';
                return raw.toUpperCase();
            }

            function appendSelectedImageSize(form) {
                const sizeVal = uiResolutionToImageSize(selectedResolution.value, imageResolutionLabels());
                if (sizeVal) form.append('image_size', sizeVal);
            }

            // 可再次提交的图片地址：http(s) 或站内路径。排除 blob/data，避免把本地预览地址发给后端。
            function isReusableMediaUrl(url) {
                if (typeof url !== 'string') return false;
                const value = url.trim();
                if (!value || /^(blob|data):/i.test(value)) return false;
                return /^https?:\/\//i.test(value) || value.startsWith('/');
            }

            // 没有本地 File 的图片 URL（重新编辑带回的参考图）。有 File 的项由上传字段提交，避免同一张图提交两次。
            function collectUrlOnlyImageUrls() {
                const urls = [];
                const add = (url) => {
                    if (isReusableMediaUrl(url) && !urls.includes(url)) urls.push(url);
                };
                if (!uploadedImageFile.value) {
                    add(uploadedImageServerUrl.value);
                    add(uploadedImageUrl.value);
                }
                referenceImageFiles.value.forEach(ref => {
                    if (!ref || ref.file) return;
                    add(ref.serverUrl || ref.url);
                });
                mediaItems.value.forEach(item => {
                    if (!item || item.type !== 'image' || item.originalFile) return;
                    add(item.serverUrl);
                    add(item.fileUrl);
                });
                return urls;
            }

            function findModelOptionForGeneration(pools, task, modelName) {
                const lists = [];
                (pools || []).forEach(list => {
                    if (Array.isArray(list)) lists.push(list);
                });
                const keys = [];
                if (task && task.key) keys.push(String(task.key));
                if (task && task.short_key) keys.push(String(task.short_key));
                const modelMatches = (model) => {
                    if (!model) return false;
                    const modelKeys = [model.key, model.short_key, model.value]
                        .filter(value => value != null && value !== '')
                        .map(value => String(value));
                    if (modelKeys.some(key => keys.includes(key))) return true;
                    return !!(task && task.key && model.key && String(task.key).startsWith(String(model.key) + '_'));
                };
                for (let i = 0; i < lists.length; i++) {
                    const hit = lists[i].find(modelMatches);
                    if (hit) return hit;
                }
                const name = String(modelName || (task && (task.name || task.model_name)) || '').trim();
                if (!name) return null;
                const baseName = (value) => String(value || '').split('（')[0].split(' (')[0].trim();
                for (let j = 0; j < lists.length; j++) {
                    const hit = lists[j].find(model => model && (model.name === name || baseName(model.name) === name));
                    if (hit) return hit;
                }
                return null;
            }

            function normalizeRestoredVideoImageMode(imageMode) {
                if (imageMode === 'multi_reference' || imageMode === 'first_last_with_ref') return 'multi_reference';
                if (imageMode === 'first_last_frame') return 'first_last_frame';
                return '';
            }

            function resolveTaskFromMeta(meta) {
                if (!meta || meta.task_type == null || !window.TaskConfig || typeof window.TaskConfig.getTaskById !== 'function') {
                    return null;
                }
                return window.TaskConfig.getTaskById(meta.task_type)
                    || window.TaskConfig.getTaskById(Number(meta.task_type))
                    || null;
            }

            function metaImageUrls(meta) {
                const images = [];
                const push = (url) => {
                    // isReusableMediaUrl：meta.frame_images/reference_images 已是 /upload/
                    // 相对路径标准形态（13572 修复后落库口径），isHttpUrl 会全部滤掉
                    if (isReusableMediaUrl(url) && !images.includes(url)) images.push(url);
                };
                (Array.isArray(meta && meta.frame_images) ? meta.frame_images : []).forEach(push);
                (Array.isArray(meta && meta.reference_images) ? meta.reference_images : []).forEach(push);
                return images;
            }

            function inferVideoImageModeFromMeta(meta) {
                // isReusableMediaUrl：兼容 /upload/ 相对路径（参考图落库标准形态）
                const frames = (Array.isArray(meta && meta.frame_images) ? meta.frame_images : []).filter(isReusableMediaUrl);
                const refs = (Array.isArray(meta && meta.reference_images) ? meta.reference_images : []).filter(isReusableMediaUrl);
                if (refs.length > 0 || frames.length > 2) return 'multi_reference';
                if (frames.length > 0) return 'first_last_frame';
                if (isReusableMediaUrl(meta && meta.reference_video) || isReusableMediaUrl(meta && meta.reference_audio)) return 'multi_reference';
                return '';
            }

            // 智能适配落定：auto 按当前素材形态映射为具体 image_mode（直连提交/算力预估用）。
            // 智能体模式不落定——'auto' 原样随 video_preferences 下发，由大模型按用户意图判定。
            function resolveConcreteVideoImageMode() {
                if (videoImageMode.value !== 'auto') return videoImageMode.value;
                const imageCount = mediaItems.value.filter(m => m.type === 'image').length;
                const hasVideoOrAudio = mediaItems.value.some(m => m.type === 'video' || m.type === 'audio');
                if (imageCount > 2 || hasVideoOrAudio) return 'multi_reference';
                return 'first_last_frame';
            }

            function restoreGenerationReferenceMedia(meta, genType) {
                clearAllMedia();
                const images = metaImageUrls(meta);
                images.forEach((url, index) => {
                    if (index === 0) {
                        uploadedImageUrl.value = url;
                        uploadedImageServerUrl.value = url;
                        uploadedImageFile.value = null;
                        hasUploadedImage.value = true;
                    } else {
                        referenceImageFiles.value.push({ file: null, url, serverUrl: url });
                    }
                    addMediaItem(null, 'image', url, { serverUrl: url, thumbnailUrl: url });
                });
                if (genType === 'video') {
                    if (isReusableMediaUrl(meta.reference_video)) {
                        addMediaItem(null, 'video', meta.reference_video, { serverUrl: meta.reference_video });
                    }
                    if (isReusableMediaUrl(meta.reference_audio)) {
                        addMediaItem(null, 'audio', meta.reference_audio, { serverUrl: meta.reference_audio });
                    }
                }
                return images.length;
            }

            function applyRestoredGenerationModel(genType, meta) {
                const task = resolveTaskFromMeta(meta);
                const hasRefs = metaImageUrls(meta).length > 0
                    || (genType === 'video' && (isReusableMediaUrl(meta.reference_video) || isReusableMediaUrl(meta.reference_audio)));
                const pools = genType === 'image'
                    ? (hasRefs
                        ? [allImageEditModels.value, allImageModels.value]
                        : [allImageModels.value, allImageEditModels.value])
                    : (hasRefs
                        ? [allImageToVideoModels.value, allTextToVideoModels.value]
                        : [allTextToVideoModels.value, allImageToVideoModels.value]);
                const model = findModelOptionForGeneration([currentModels.value, ...pools], task, meta.model_name)
                    || findModelOptionForGeneration(pools, task, meta.model_name);
                if (!model) return false;
                if (genType === 'image') {
                    selectedImageModel.value = model.name;
                    selectedImageModelKey.value = model.key || '';
                } else {
                    selectedVideoModelName.value = model.name;
                    selectedVideoModelKey.value = model.key || '';
                }
                return true;
            }

            function applyRestoredVideoResolution(raw) {
                const value = String(raw || '').trim();
                if (!value) return;
                const options = currentVideoResolutionOptions.value || [];
                if (!options.length) {
                    selectedVideoResolution.value = value;
                    return;
                }
                const hit = options.find(option => {
                    const optionValue = String(option && option.value || '');
                    const optionLabel = String(option && option.label || '');
                    return optionValue.toLowerCase() === value.toLowerCase()
                        || optionLabel.toLowerCase() === value.toLowerCase();
                });
                if (hit) selectedVideoResolution.value = hit.value;
            }

            function applyRestoredGenerationScalars(genType, meta) {
                if (meta.ratio) {
                    hasUserSelectedRatio.value = true;
                    selectedRatio.value = String(meta.ratio);
                }
                refreshModelSettings();
                if (meta.ratio && availableRatios.value.includes(String(meta.ratio))) {
                    hasUserSelectedRatio.value = true;
                    selectedRatio.value = String(meta.ratio);
                }
                if (genType === 'video') {
                    const durNum = Number(meta.duration);
                    if (meta.duration != null && meta.duration !== '' && Number.isFinite(durNum)) {
                        const hit = currentDurationOptions.value.find(opt => opt !== 'auto' && Number(opt) === durNum);
                        if (hit != null) selectDuration(hit);
                    }
                    applyRestoredVideoResolution(meta.resolution || meta.image_size);
                    return;
                }
                const uiRes = imageSizeToUiResolution(meta.image_size || meta.resolution, imageResolutionLabels());
                if (uiRes && availableResolutions.value.includes(uiRes)) {
                    selectedResolution.value = uiRes;
                }
            }

            // 把某次生成的参数恢复到输入区（重新编辑）：先切到图片或视频模式，
            // 再回填提示词、模型、比例、时长、分辨率、参考图/视频/音频。恢复后用户可微调再发送。
            async function restoreGenerationParamsToEditor(genType, meta) {
                const normalizedType = genType === 'video' ? 'video' : 'image';
                restoringGenerationParams = true;
                try {
                    inputText.value = String((meta && meta.prompt) || '');
                    autoResize();
                    showSettingsPanel.value = false;
                    showModelPanel.value = false;
                    showRatioPanel.value = false;
                    showDurationPanel.value = false;
                    showVideoModePanel.value = false;
                    showDropdown.value = false;
                    if (activeView.value !== 'generate') switchView('generate');

                    const typeObj = creationTypes.find(t => t.key === normalizedType);
                    if (typeObj) selectType(typeObj);

                    if (normalizedType === 'video') {
                        const mode = normalizeRestoredVideoImageMode(meta.image_mode) || inferVideoImageModeFromMeta(meta);
                        if (mode) videoImageMode.value = mode;
                        if (meta.enable_face_mask === true) processFace.value = true;
                        else if (meta.enable_face_mask === false) processFace.value = false;
                    }

                    const refCount = restoreGenerationReferenceMedia(meta, normalizedType);
                    applyRestoredGenerationModel(normalizedType, meta);
                    applyRestoredGenerationScalars(normalizedType, meta);
                    // 模式切换和参考图会排队改模型的监听；标志仍为 true 时它们直接返回。
                    // 刷新后再写一遍，避免监听把比例/分辨率打回默认档。
                    await nextTick();
                    applyRestoredGenerationModel(normalizedType, meta);
                    applyRestoredGenerationScalars(normalizedType, meta);
                    await nextTick();

                    if (inputTextarea.value) inputTextarea.value.focus();
                    showNotice(refCount > 0
                        ? window.t('gen_edit_restored_with_refs', { count: refCount })
                        : window.t('gen_edit_restored'));
                } finally {
                    restoringGenerationParams = false;
                }
            }

            async function handleGeneratedResultEdit(btn) {
                const toolId = btn.getAttribute('data-tool-id') || '';
                const genType = btn.getAttribute('data-regen-edit') || 'image';
                btn.disabled = true;
                try {
                    const meta = await fetchGeneratedTaskMeta(toolId);
                    if (!meta) {
                        showError(window.t('gen_details_unavailable'));
                        return;
                    }
                    await restoreGenerationParamsToEditor(genType, meta);
                } finally {
                    btn.disabled = false;
                }
            }

            // 「重新生成」：按原参数直接重提生成任务（不经 LLM），复用
            // pending 标记 + 轮询 + persistDirectGenerationResult 的直连链路
            async function handleGeneratedResultRegenerate(btn) {
                const toolId = btn.getAttribute('data-tool-id') || '';
                const genType = btn.getAttribute('data-regen-submit') || 'image';
                if (!currentSessionId.value) {
                    showError(window.t('gen_regen_need_session'));
                    return;
                }
                btn.disabled = true;
                try {
                    const meta = await fetchGeneratedTaskMeta(toolId);
                    if (!meta || !meta.task_type) {
                        showError(window.t('gen_details_unavailable'));
                        return;
                    }
                    const task = (window.TaskConfig && typeof window.TaskConfig.getTaskById === 'function')
                        ? window.TaskConfig.getTaskById(meta.task_type)
                        : null;
                    const categories = [task && task.category, ...((task && Array.isArray(task.categories)) ? task.categories : [])]
                        .filter(Boolean);
                    // 首尾帧/图片编辑参考图存 image_path（frame_images），多参考图存 reference_images。
                    // 用 isReusableMediaUrl 而非 isHttpUrl：参考图落库标准形态是本站 /upload/
                    // 相对路径（13572 修复后 host 无关存储），isHttpUrl 会全部滤掉，导致
                    // 重新生成退化成纯文生图（事故：da844815 水杯会话生成的海报与参考杯无关）
                    const frameImages = (Array.isArray(meta.frame_images) ? meta.frame_images : []).filter(isReusableMediaUrl);
                    const multiRefs = (Array.isArray(meta.reference_images) ? meta.reference_images : []).filter(isReusableMediaUrl);
                    const hasRefMedia = frameImages.length > 0 || multiRefs.length > 0 ||
                        isReusableMediaUrl(meta.reference_video) || isReusableMediaUrl(meta.reference_audio);

                    const form = new FormData();
                    form.append('prompt', String(meta.prompt || ''));
                    form.append('task_id', String(meta.task_type));
                    form.append('count', '1');
                    form.append('user_id', userId.value);
                    form.append('auth_token', authToken.value);

                    let apiUrl = '';
                    if (genType === 'image') {
                        const regenImageSize = uiResolutionToImageSize(meta.image_size, imageResolutionLabels());
                        if (regenImageSize) form.append('image_size', regenImageSize);
                        if (frameImages.length > 0 && categories.includes('image_edit')) {
                            form.append('ratio', String(meta.ratio || '1:1'));
                            form.append('ref_image_urls', frameImages.join(','));
                            apiUrl = '/api/image-edit';
                        } else {
                            form.append('aspect_ratio', String(meta.ratio || '1:1'));
                            // 输出格式回放：仅原任务 meta.output_format 有值时携带；
                            // 图片编辑分支不支持 gif/svg，不传（见上方 image-edit 分支）
                            if (meta.output_format) {
                                form.append('extra_config', JSON.stringify({ output_format: String(meta.output_format) }));
                            }
                            apiUrl = '/api/text-to-image';
                        }
                    } else if (categories.includes('digital_human')) {
                        // 数字人结果卡「重新生成」：按原参数重提 /api/digital-human-minimax-h3。
                        // ai_tools 落库的 prompt 即 H3 锁镜头提示词，frame_images/reference_audio
                        // 即角色图与驱动音频，URL 直传无需重新上传；task_type 35 属数字人类，
                        // 误投 /api/ai-app-run 会被 400「不是文生视频任务」拒绝（d66446d3 实证）
                        const dhImage = frameImages[0] || '';
                        const dhAudio = isReusableMediaUrl(meta.reference_audio) ? String(meta.reference_audio) : '';
                        if (!dhImage || !dhAudio || !meta.prompt) {
                            showError(window.t('gen_details_unavailable'));
                            return;
                        }
                        const dhDuration = parseInt(meta.duration, 10);
                        if (!Number.isInteger(dhDuration) || dhDuration < 4 || dhDuration > 15) {
                            // 分段拼接（>15s）驱动音频已按段切分，直连重提口径不一致，引导对话内重发
                            showError(window.t('gen_regen_dh_segment_unsupported'));
                            return;
                        }
                        form.append('text', String(meta.prompt));
                        form.append('duration', String(dhDuration));
                        form.append('max_edge', String(meta.max_edge || 1280));
                        form.append('start_second', '0');
                        form.append('image_url', dhImage);
                        form.append('audio_url', dhAudio);
                        apiUrl = '/api/digital-human-minimax-h3';
                    } else {
                        form.append('ratio', String(meta.ratio || '9:16'));
                        if (meta.duration != null && meta.duration !== '') form.append('duration_seconds', String(meta.duration));
                        const resolution = meta.resolution || meta.image_size;
                        if (resolution) form.append('resolution', String(resolution));
                        if (hasRefMedia && categories.includes('image_to_video')) {
                            const imageMode = String(meta.image_mode || 'first_last_frame');
                            form.append('image_mode', imageMode);
                            // 首尾帧 → image_urls；多参考 → reference_image_urls（与提交端点语义对齐）
                            if (imageMode === 'multi_reference') {
                                if (multiRefs.length > 0) form.append('reference_image_urls', multiRefs.join(','));
                                if (frameImages.length > 0) form.append('image_urls', frameImages.join(','));
                            } else if (frameImages.length > 0) {
                                form.append('image_urls', frameImages.join(','));
                            } else if (multiRefs.length > 0) {
                                form.append('image_urls', multiRefs.join(','));
                            }
                            if (isReusableMediaUrl(meta.reference_audio)) form.append('audio_urls', String(meta.reference_audio));
                            if (isReusableMediaUrl(meta.reference_video)) form.append('video_urls', String(meta.reference_video));
                            if (meta.enable_face_mask === true) form.append('enable_face_mask', 'true');
                            apiUrl = '/api/ai-app-run-image';
                        } else {
                            apiUrl = '/api/ai-app-run';
                        }
                    }

                    const res = await axios.post(apiUrl, form, {
                        headers: { 'Authorization': 'Bearer ' + authToken.value }
                    });
                    let projectIds = (res.data && Array.isArray(res.data.project_ids)) ? res.data.project_ids : [];
                    if (projectIds.length === 0 && res.data && res.data.project_id != null) {
                        // 数字人 H3 端点返回单数 project_id（非 project_ids 数组）
                        projectIds = [String(res.data.project_id)];
                    }
                    if (projectIds.length === 0) {
                        throw new Error((res.data && (res.data.message || res.data.error)) || window.t('gen_regen_failed'));
                    }
                    submitRegeneratedTask(genType, projectIds);
                    showNotice(window.t('gen_regen_submitted'));
                } catch (e) {
                    showError((e && e.message) || window.t('gen_regen_failed'));
                } finally {
                    btn.disabled = false;
                }
            }

            // 重新生成的任务复用直连生成链路：占位气泡 → pending 标记入库 →
            // 轮询完成后 replacePendingTask 替换为结果卡（含元数据条与操作按钮）
            function submitRegeneratedTask(genType, projectIds) {
                const sessionId = currentSessionId.value;
                const msgUid = generateMsgUid();
                messages.value.push({
                    _uid: msgUid,
                    role: 'ai',
                    content: genType === 'image' ? window.t('generating_image') : window.t('generating_video'),
                    timestamp: new Date().toISOString()
                });
                scrollToBottom();
                const taskType = genType === 'image' ? 'image_task_submitted' : 'video_task_submitted';
                appendMessageToBackend('assistant', `__PENDING_TASK__:${taskType}:${JSON.stringify(projectIds)}`, sessionId)
                    .catch(e => console.warn('[Regen] pending 标记入库失败:', e));
                if (genType === 'image') {
                    startImageStatusCheck(msgUid, projectIds, sessionId);
                } else {
                    startVideoStatusCheck(msgUid, projectIds, sessionId);
                }
            }

            function previewMedia(src, mediaType) {
                const modal = document.getElementById('imgModal');
                const img = document.getElementById('imgModalImg');
                const video = document.getElementById('imgModalVideo');
                if (!modal || !img || !video) return;
                if (mediaType === 'video') {
                    img.style.display = 'none';
                    video.style.display = '';
                    video.src = src;
                    video.load();
                } else {
                    video.style.display = 'none';
                    video.pause();
                    img.style.display = '';
                    img.src = src;
                }
                modal.style.display = 'flex';
                resetModalImageInfo();
            }

            function isWechatBrowser() {
                const ua = navigator.userAgent.toLowerCase();
                return /micromessenger/.test(ua);
            }

            async function downloadModalImage() {
                const img = document.getElementById('imgModalImg');
                if (!img || !img.src) return;
                let filename = 'image.png';
                try {
                    const urlPath = img.src.split('?')[0];
                    filename = urlPath.split('/').pop() || 'image.png';
                } catch (e) {
                    filename = 'image.png';
                }

                try {
                    await window.downloadWithAuth(img.src, filename, {
                        onUnauthorized: redirectToLogin,
                    });
                    if (isWechatBrowser()) {
                        setTimeout(() => {
                            alert((typeof window !== 'undefined' && window.t ? window.t("legacy_8397395401df") : "请长按图片，然后选择\"保存图片\""));
                        }, 500);
                    }
                } catch (e) {
                    if (e && e.status === 401) return;
                    alert((e && e.message) || (typeof window !== 'undefined' && window.t ? window.t("legacy_8a03e35ad323") : "下载失败"));
                }
            }
            // 挂载到全局，供原生 HTML onclick 调用
            window.downloadModalImage = downloadModalImage;

            // 跟踪当前放大图片的信息
            let currentModalImageInfo = { aiToolId: null, published: false, suggestedTitle: '' };

            // 设置弹框图片信息（点击图片时调用）
            function setModalImageInfo(aiToolId, suggestedTitle) {
                currentModalImageInfo = { aiToolId: aiToolId || null, published: false, suggestedTitle: suggestedTitle || '' };
                updateModalPublishButton();
            }
            window.setModalImageInfo = setModalImageInfo;

            // 重置弹框图片信息（无 aiToolId 时禁用发布按钮）
            function resetModalImageInfo() {
                currentModalImageInfo = { aiToolId: null, published: false, suggestedTitle: '' };
                updateModalPublishButton();
            }
            window.resetModalImageInfo = resetModalImageInfo;

            // 打开发布标题弹框
            function showPublishTitleModal(suggestedTitle) {
                const modal = document.getElementById('publishTitleModal');
                const input = document.getElementById('publishTitleInput');
                if (!modal || !input) return;
                input.value = suggestedTitle || '';
                modal.style.display = 'flex';
                setTimeout(() => input.focus(), 100);
            }

            // 从弹框发布
            function publishFromModal() {
                if (!currentModalImageInfo.aiToolId || currentModalImageInfo.published) return;
                showPublishTitleModal(currentModalImageInfo.suggestedTitle);
            }
            window.publishFromModal = publishFromModal;

            // 确认发布
            async function confirmPublish() {
                const input = document.getElementById('publishTitleInput');
                if (!input) return;
                const title = input.value.trim();
                if (!title) {
                    input.style.borderColor = '#ef4444';
                    return;
                }
                document.getElementById('publishTitleModal').style.display = 'none';
                await doPublish(currentModalImageInfo.aiToolId, title);
            }
            window.confirmPublish = confirmPublish;

            // 更新弹框发布按钮状态
            function updateModalPublishButton() {
                const btn = document.getElementById('imgModalPublishBtn');
                if (!btn) return;
                if (currentModalImageInfo.published) {
                    btn.style.opacity = '0.5';
                    btn.style.cursor = 'not-allowed';
                    btn.style.background = 'rgba(255,255,255,0.15)';
                    btn.style.borderColor = 'rgba(255,255,255,0.3)';
                } else {
                    btn.style.opacity = '1';
                    btn.style.cursor = 'pointer';
                    btn.style.background = 'rgba(0,168,230,0.6)';
                    btn.style.borderColor = 'rgba(0,168,230,0.8)';
                }
            }

            async function publishGeneratedResult(aiToolId, suggestedTitle) {
                if (!aiToolId) return;
                currentModalImageInfo = { aiToolId, published: false, suggestedTitle };
                showPublishTitleModal(suggestedTitle || inputText.value || '');
            }
            window.publishGeneratedResult = publishGeneratedResult;

            async function doPublish(aiToolId, title) {
                const numericId = Number(aiToolId);
                if (!numericId || Number.isNaN(numericId)) {
                    showError((typeof window !== 'undefined' && window.t ? window.t("legacy_ea483916d358") : "发布失败：无效的任务ID"));
                    return;
                }
                try {
                    const resp = await fetch('/api/marketing-publications', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + (authToken.value || ''),
                            'X-User-Id': userId.value || ''
                        },
                        body: JSON.stringify({
                            ai_tool_id: numericId,
                            title: (title || '').slice(0, 255),
                            tags: []
                        })
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json().catch(() => ({}));
                    if (!resp.ok || data.success === false) {
                        throw new Error(data.detail || data.message || '发布失败');
                    }
                    // 标记已发布
                    currentModalImageInfo.published = true;
                    updateModalPublishButton();
                    // 更新资产列表中的发布状态
                    const assetIndex = assetItems.value.findIndex(item => {
                        return String(item.id) === String(aiToolId);
                    });
                    if (assetIndex !== -1) {
                        assetItems.value[assetIndex].published = true;
                    }
                    // 禁用对话中对应的发布按钮
                    document.querySelectorAll('.publish-result-btn').forEach(btn => {
                        if (btn.onclick && btn.onclick.toString().includes(aiToolId)) {
                            btn.disabled = true;
                            btn.style.opacity = '0.5';
                            btn.style.cursor = 'not-allowed';
                        }
                    });
                    messages.value.push({
                        role: 'ai',
                        content: '已提交发布审核，通过后会出现在灵感页。',
                        timestamp: new Date().toISOString()
                    });
                    scrollToBottom({ force: true });
                } catch (e) {
                    showError(e.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_c8bceff124ed") : "发布失败"));
                }
            }

            function imageToVideo() {
                const img = document.getElementById('imgModalImg');
                if (!img || !img.src || img.src === window.location.href) return;
                const url = img.src;
                // 关闭弹框
                document.getElementById('imgModal').style.display = 'none';
                // 清除已有图片：移除所有图片类型的 mediaItems 和 agentImageFiles
                mediaItems.value = mediaItems.value.filter(m => m.type !== 'image');
                agentImageFiles.value = [];
                // 设置图片到输入区
                uploadedImageUrl.value = url;
                hasUploadedImage.value = true;
                uploadedImageFile.value = null;
                // 添加到媒体列表（供缩略图条和 @ 引用使用）
                const id = `i_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
                mediaItems.value.push({
                    id,
                    displayName: window.t('type_image') + '1',
                    type: 'image',
                    fileUrl: url,
                    thumbnailUrl: url,
                    originalFile: null,
                    uploading: false
                });
                mediaItems.value = [...mediaItems.value];
                // 切换到视频生成模式（selectType 会自动选择图生视频模型）
                switchView('generate');
                const videoType = creationTypes.find(t => t.key === 'video');
                if (videoType) selectType(videoType);
                scrollToBottom({ force: true });
            }
            window.imageToVideo = imageToVideo;

            function useAssetForVideo(asset) {
                const url = asset?.result_url;
                if (!url) return;
                // 清除已有图片
                mediaItems.value = mediaItems.value.filter(m => m.type !== 'image');
                agentImageFiles.value = [];
                // 设置图片到输入区
                uploadedImageUrl.value = url;
                hasUploadedImage.value = true;
                uploadedImageFile.value = null;
                // 添加到媒体列表
                const id = `i_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
                mediaItems.value.push({
                    id,
                    displayName: window.t('type_image') + '1',
                    type: 'image',
                    fileUrl: url,
                    thumbnailUrl: url,
                    originalFile: null,
                    uploading: false
                });
                mediaItems.value = [...mediaItems.value];
                // 切换到视频生成模式
                switchView('generate');
                const videoType = creationTypes.find(t => t.key === 'video');
                if (videoType) selectType(videoType);
                scrollToBottom({ force: true });
            }

            // 自动调整 textarea 高度
            function autoResize() {
                nextTick(() => {
                    const el = inputTextarea.value;
                    if (el) {
                        el.style.height = 'auto';
                        el.style.height = Math.min(el.scrollHeight, 200) + 'px';
                    }
                });
            }

            // 聊天区贴底跟随：用户上滑阅读时不抢滚动条
            const CHAT_NEAR_BOTTOM_PX = 100;

            function isChatNearBottom() {
                const el = chatMessages.value;
                if (!el) return true;
                return el.scrollHeight - el.scrollTop - el.clientHeight <= CHAT_NEAR_BOTTOM_PX;
            }

            /**
             * 滚动消息列表到底部。
             * @param {boolean|{force?: boolean}} [options] - true 或 {force:true} 时强制滚底（用户发送/切换会话等）；
             *   默认仅在用户已接近底部时跟随，避免生成轮询/流式输出把用户从历史消息拽回底部。
             * 是否贴底在 nextTick 之前采样：此时 DOM 尚未因本次消息更新增高，可正确判断“更新前是否在底部”。
             */
            function scrollToBottom(options) {
                const force = options === true || (options && options.force === true);
                const shouldStick = force || isChatNearBottom();
                if (!shouldStick) return;
                nextTick(() => {
                    const el = chatMessages.value;
                    if (el) el.scrollTop = el.scrollHeight;
                });
            }

            // 获取 URL 参数
            function getUrlParam(name) {
                const params = new URLSearchParams(window.location.search);
                return params.get(name) || '';
            }

            // 获取 world 列表
            async function getWorlds() {
                try {
                    const response = await fetch('/api/worlds?page=1&page_size=100', {
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        }
                    });
                    if (!checkAuthResponse(response)) return [];
                    const data = await response.json();
                    if (data.code === 0 || data.success) {
                        return data.data?.data || data.worlds || [];
                    }
                    return [];
                } catch (e) {
                    console.error('获取世界列表失败:', e);
                    return [];
                }
            }

            // 创建 world
            async function createWorld(name, description = '') {
                try {
                    const response = await fetch('/api/worlds', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify({ name, description })
                    });
                    if (!checkAuthResponse(response)) return null;
                    const data = await response.json();
                    if (data.code === 0 || data.success) {
                        return data.data;
                    }
                    return null;
                } catch (e) {
                    console.error('创建世界失败:', e);
                    return null;
                }
            }

            // 创建 session
            async function createSession() {
                try {
                    const response = await fetch('/api/session/create', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value
                        },
                        body: JSON.stringify({
                            user_id: userId.value,
                            world_id: worldId.value,
                            auth_token: authToken.value,
                            session_type: 2
                        })
                    });
                    if (!checkAuthResponse(response)) return null;
                    const data = await response.json();
                    if (data.success) {
                        const sid = data.session_id;
                        currentSessionId.value = sid;
                        // 将新会话加入列表头部
                        sessions.value.unshift({
                            id: sid,
                            title: window.t('new_chat_title'),
                            createdAt: new Date().toISOString(),
                            updatedAt: new Date().toISOString(),
                            messageCount: 0
                        });
                        saveLocalSessions();
                        return sid;
                    }
                    throw new Error(data.error || window.t('create_session_failed'));
                } catch (e) {
                    showError(e.message);
                    return null;
                }
            }

            // 获取 session 历史
            async function loadSessionHistory(sessionId) {
                try {
                    const response = await fetch(`/api/session/${sessionId}/history`, {
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        }
                    });
                    if (!checkAuthResponse(response)) return [];
                    const data = await response.json();
                    if (data.code === 0 || data.success) {
                        return data.history || [];
                    }
                    return [];
                } catch (e) {
                    console.error('加载历史失败:', e);
                    return [];
                }
            }

            // 发送消息
            async function handleSend() {
                let text = inputText.value.trim();
                if (!text || (isLoading.value && !pendingVerificationId.value)) return;
                isLoading.value = true;

                // 共享资产库 @引用 token（`@资产:{id}`）提交前还原为 markdown 图片，
                // 使图片 URL 进入生成上下文（文生图参考图提取 / LLM 均可消费）
                if (window.AssetLibrary && text.indexOf(window.AssetLibrary.MENTION_PREFIX) >= 0) {
                    text = await window.AssetLibrary.resolveMentionTokens(text);
                }

                // ===== 发送前：统一等待图片/视频上传完成 =====
                if (selectedType.value === 'agent') {
                    // 检查图片上传状态（从 mediaItems）
                    const imageItems = mediaItems.value.filter(m => m.type === 'image');
                    const failedImages = imageItems.filter(m => m.uploadFailed);
                    if (failedImages.length > 0) {
                        showError(window.t('upload_failed_delete'));
                        return;
                    }
                    if (imageItems.some(m => m.uploading)) {
                        const ok = await waitForAgentImagesUploaded(10000);
                        if (!ok) {
                            showError(window.t('upload_timeout_retry'));
                            return;
                        }
                    }
                    const invalidImagesAfterWait = mediaItems.value.filter(m => m.type === 'image' && (m.uploadFailed || !m.serverUrl));
                    if (invalidImagesAfterWait.length > 0) {
                        showError(window.t('upload_failed_delete'));
                        return;
                    }
                    // 检查视频上传状态（从 mediaItems）
                    const videoItems = mediaItems.value.filter(m => m.type === 'video');
                    const failedVideos = videoItems.filter(m => m.uploadFailed);
                    if (failedVideos.length > 0) {
                        showError(window.t('video_upload_failed_delete'));
                        return;
                    }
                    if (videoItems.some(m => m.uploading || m.compressing)) {
                        const ok = await waitForAgentVideosUploaded(60000);
                        if (!ok) {
                            showError(window.t('video_processing_timeout'));
                            return;
                        }
                    }
                    const invalidVideosAfterWait = mediaItems.value.filter(m => m.type === 'video' && (m.uploadFailed || !m.serverUrl));
                    if (invalidVideosAfterWait.length > 0) {
                        showError(window.t('video_upload_failed_delete'));
                        return;
                    }
                }

                // 如果有待回答的 verification，提交自定义回答
                if (pendingVerificationId.value) {
                    inputText.value = '';
                    autoResize();
                    await submitVerificationAnswer(pendingVerificationId.value, text);
                    return;
                }

                // 判断生成模式（Agent 模式始终走 LLM 对话流程）
                const isImageMode = selectedType.value === 'image';
                const isVideoMode = selectedType.value === 'video';
                const isAgentMode = selectedType.value === 'agent';

                // image/video 模式：发送前限时等待图片上传完成，尽量让入库消息带上
                // 服务器 URL（agent 模式已在上方守卫中等待）。超时不阻断发送——生成
                // 请求走文件直传不依赖 serverUrl，未就绪图片由 renderMediaPreview
                // 以占位文本落库，避免 blob: 预览地址入库后刷新丢图。
                if (!isAgentMode && mediaItems.value.some(m => m.type === 'image' && m.uploading)) {
                    await waitForAgentImagesUploaded(10000);
                }

                if (isImageMode) {
                    // 构建用户消息内容（含缩略图）
                    const userContent = buildUserMessageContent(text);
                    messages.value.push({
                        role: 'user',
                        content: userContent,
                        timestamp: new Date().toISOString()
                    });
                    if (currentSessionId.value) {
                        appendMessageToBackend('user', userContent);
                    }
                    inputText.value = '';
                    autoResize();
                    scrollToBottom({ force: true });
                    showContinue.value = false;
                    await sendImageRequest(text);
                    return;
                }

                if (isVideoMode) {
                    // 构建用户消息内容（含缩略图）
                    const userContent = buildUserMessageContent(text);
                    messages.value.push({
                        role: 'user',
                        content: userContent,
                        timestamp: new Date().toISOString()
                    });
                    if (currentSessionId.value) {
                        appendMessageToBackend('user', userContent);
                    }
                    inputText.value = '';
                    autoResize();
                    scrollToBottom({ force: true });
                    showContinue.value = false;
                    await sendVideoRequest(text);
                    return;
                }

                // Agent 模式或默认模式：走 LLM 对话流程
                // 确保有 session
                if (!currentSessionId.value) {
                    const sid = await createSession();
                    if (!sid) return;
                }

                // 添加用户消息（含图片缩略图）
                const userContent = buildUserMessageContent(text);
                messages.value.push({
                    role: 'user',
                    content: userContent,
                    timestamp: new Date().toISOString()
                });
                if (currentSessionId.value && (window.AgentMessageDedupe?.shouldPersistUserMessage(selectedType.value) ?? true)) {
                    appendMessageToBackend('user', userContent);
                }
                inputText.value = '';
                autoResize();
                scrollToBottom({ force: true });
                showContinue.value = false;

                // 发送请求
                await sendMessageToApi(text);
            }

            // 发送图片生成/编辑请求
            async function sendImageRequest(prompt) {
                isLoading.value = true;
                const requestSessionId = currentSessionId.value;
                imageResults.value = [];
                imageStatus.value = 'submitted';

                try {
                    const form = new FormData();
                    form.append('prompt', prompt);
                    form.append('user_id', userId.value);
                    form.append('auth_token', authToken.value);

                    let apiUrl = '';
                    const urlOnlyImages = collectUrlOnlyImageUrls();
                    const hasImageFile = !!uploadedImageFile.value
                        || referenceImageFiles.value.some(ref => ref && ref.file);

                    if (hasImageFile || urlOnlyImages.length > 0) {
                        // 图片编辑/图生图：本地文件走 image，重新编辑带回的服务端 URL 走 ref_image_urls
                        if (uploadedImageFile.value) form.append('image', uploadedImageFile.value);
                        referenceImageFiles.value.forEach(ref => {
                            if (ref && ref.file && ref.file !== uploadedImageFile.value) form.append('image', ref.file);
                        });
                        if (urlOnlyImages.length > 0) form.append('ref_image_urls', urlOnlyImages.join(','));
                        form.append('ratio', selectedRatio.value);
                        form.append('count', String(generationCount.value));
                        appendSelectedImageSize(form);
                        // 获取 task_id
                        const taskId = window.TaskConfig?.getTaskIdByKey
                            ? window.TaskConfig.getTaskIdByKey(selectedModelKey.value, 'image_edit')
                            : null;
                        if (!taskId) {
                            throw new Error(window.t('task_config_not_found_image_edit'));
                        }
                        form.append('task_id', taskId);
                        apiUrl = '/api/image-edit';
                    } else {
                        // 文生图
                        form.append('aspect_ratio', selectedRatio.value);
                        form.append('count', String(generationCount.value));
                        appendSelectedImageSize(form);
                        // 获取 task_id
                        const taskId = window.TaskConfig?.getTaskIdByKey
                            ? window.TaskConfig.getTaskIdByKey(selectedModelKey.value, 'text_to_image')
                            : null;
                        if (!taskId) {
                            throw new Error(window.t('task_config_not_found_text_to_image'));
                        }
                        form.append('task_id', taskId);
                        // 输出格式（GPT Image 2.6 等）：非空时随 extra_config 透传上游；
                        // 图片编辑分支不支持 gif/svg，不传（见上方 image-edit 分支）
                        if (imageOutputFormat.value) {
                            form.append('extra_config', JSON.stringify({ output_format: imageOutputFormat.value }));
                        }
                        apiUrl = '/api/text-to-image';
                    }

                    const res = await axios.post(apiUrl, form, {
                        headers: { 'Content-Type': 'multipart/form-data' }
                    });

                    const submittedProjectIds = res.data.project_ids || [];
                    imageProjectIds.value = submittedProjectIds;
                    imageStatus.value = res.data.status || 'submitted';

                    // 更新会话 title
                    updateSessionTitle(prompt);

                    // 添加 AI 占位消息
                    const msgUid = generateMsgUid();
                    messages.value.push({
                        _uid: msgUid,
                        role: 'ai',
                        content: window.t('generating_image'),
                        timestamp: new Date().toISOString()
                    });
                    scrollToBottom();

                    // 保存 pending task 标记到后端历史，并启动轮询
                    await appendMessageToBackend('assistant', '__PENDING_TASK__:image_task_submitted:' + JSON.stringify(submittedProjectIds), requestSessionId);
                    startImageStatusCheck(msgUid, submittedProjectIds, requestSessionId);

                } catch (e) {
                    // 优先透传后端 detail（如张数校验 400 的具体原因），避免只显示 axios 原文
                    const detail = e && e.response && e.response.data && e.response.data.detail;
                    showError(detail || e.message || window.t('image_generation_request_failed'));
                    // 内容违规：提交阶段即被安全系统拦截时，气泡显示红色违规文案
                    const violationContent = describeSubmitViolation(detail || (e && e.message), 'image');
                    messages.value.push({
                        role: 'ai',
                        content: violationContent || window.t('image_generation_prefix_failed') + (detail || e.message || window.t('send_failed')),
                        timestamp: new Date().toISOString()
                    });
                } finally {
                    isLoading.value = false;
                    scrollToBottom();
                }
            }

            // 轮询图片生成状态
            async function checkDirectGenerationStatus(task) {
                if (!task || !task.projectIds || task.projectIds.length === 0) return;
                if (currentSessionId.value !== task.sessionId) {
                    clearDirectGenerationTask(task);
                    return;
                }
                const errorKey = getTaskErrorKey(`${task.type}-status`, task.projectIds);

                const msgIdx = messages.value.findIndex(m => m._uid === task.msgUid);
                if (msgIdx === -1) {
                    clearDirectGenerationTask(task);
                    return;
                }

                try {
                    // 轮询不带任何显式凭证：同源请求由服务端 cookie 翻译中间件
                    // 鉴权（token 拼 URL 会经 Referer/历史/访问日志泄漏，X3 红线）
                    const projectIdsStr = task.projectIds.join(',');
                    const res = await axios.get(`/api/get-status/${projectIdsStr}`);
                    resetTaskErrorCount(errorKey);

                    // await 后再次校验会话：任务进行中切换对话时，旧轮询回调不可再写入当前（已切换的）messages/全局结果状态
                    if (currentSessionId.value !== task.sessionId) {
                        clearDirectGenerationTask(task);
                        return;
                    }

                    if (res.data.tasks) {
                        const tasks = res.data.tasks;
                        const anyRunning = tasks.some(t => !isGenerationTerminal(t));
                        const resultRows = collectGenerationRowsByType(tasks, task.type);

                        if (task.type === 'image') imageResults.value = resultRows;
                        if (task.type === 'video') videoResults.value = resultRows;

                        if (!anyRunning) {
                            // 幂等：同一任务终态只处理一次（并发轮询只放行首个）
                            if (terminalGenerationKeys.has(task.pollKey)) return;
                            terminalGenerationKeys.add(task.pollKey);
                            // 部分失败不掩盖已生成结果：有结果就展示结果（与 Agent 轮询
                            // 终态语义一致），全部失败才走失败文案
                            const hasResults = resultRows.length > 0;
                            if (task.type === 'image') imageStatus.value = hasResults ? 'SUCCESS' : 'FAILED';
                            if (task.type === 'video') videoStatus.value = hasResults ? 'SUCCESS' : 'FAILED';
                            clearDirectGenerationTask(task);
                            const finalContent = hasResults
                                ? buildGeneratedTaskContent(task.type, tasks)
                                : describeFailedTasks(tasks, task.type);
                            const currentMsgIdx = messages.value.findIndex(m => m._uid === task.msgUid);
                            if (currentMsgIdx !== -1) {
                                messages.value[currentMsgIdx].content = finalContent;
                                scrollToBottom();
                            }
                            await persistDirectGenerationResult(task, finalContent);
                        } else {
                            // 进行中：已完成的结果先行展示；完成集未变时跳过写入防闪烁
                            const progressKey = getProgressiveContentKey(task.type, tasks);
                            if (progressKey !== task.lastProgressKey) {
                                task.lastProgressKey = progressKey;
                                const currentMsgIdx = messages.value.findIndex(m => m._uid === task.msgUid);
                                if (currentMsgIdx !== -1) {
                                    messages.value[currentMsgIdx].content = buildProgressiveTaskContent(task.type, tasks);
                                    scrollToBottom();
                                }
                            }
                        }
                    }
                } catch (err) {
                    console.error('generation status polling error:', err);
                    const failures = recordTaskError(errorKey);
                    if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                        // 不判死：任务仍在服务端生成（直连轮询常见瞬时 401/网络抖动），
                        // 气泡转中性提示，高频 interval 降频后继续探测，恢复后照常展示结果。
                        // 与 Agent 轮询路径（pollAgentVideoStatus）错误兜底语义对齐。
                        resetTaskErrorCount(errorKey);
                        const currentMsgIdx = messages.value.findIndex(m => m._uid === task.msgUid);
                        if (currentMsgIdx !== -1) {
                            messages.value[currentMsgIdx].content = window.t('generating_placeholder') || '生成中...';
                            scrollToBottom();
                        }
                        if (task.intervalId) {
                            trackedClearInterval(task.intervalId);
                            const checkFn = task.type === 'image' ? checkImageStatus : checkVideoStatus;
                            task.intervalId = trackedSetInterval(() => checkFn(task), TASK_ERROR_BACKOFF_INTERVAL);
                            if (task.type === 'image') imageStatusInterval.value = task.intervalId;
                            else videoStatusInterval.value = task.intervalId;
                        }
                    }
                }
            }

            async function checkImageStatus(msgUid) {
                if (msgUid && msgUid.projectIds) {
                    const task = msgUid;
                    if (task.projectIds) return checkDirectGenerationStatus(task);
                }
                if (!imageProjectIds.value || imageProjectIds.value.length === 0) return;
                const errorKey = getTaskErrorKey('image-status', imageProjectIds.value);

                const msgIdx = messages.value.findIndex(m => m._uid === msgUid);
                if (msgIdx === -1) {
                    clearImageStatusCheck();
                    return;
                }

                try {
                    // 轮询凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                    const projectIdsStr = imageProjectIds.value.join(',');
                    const res = await axios.get(`/api/get-status/${projectIdsStr}`);
                    resetTaskErrorCount(errorKey);

                    if (res.data.tasks) {
                        const tasks = res.data.tasks;
                        const allSuccess = tasks.every(isGenerationSuccess);
                        const anyFailed = tasks.some(isGenerationFailed);
                        const anyRunning = tasks.some(t => !isGenerationTerminal(t));

                        const allResults = collectGenerationRowsByType(tasks, 'image');
                        imageResults.value = allResults;

                        if (allSuccess) {
                            imageStatus.value = 'SUCCESS';
                            clearImageStatusCheck();
                            // 更新 AI 消息为图片结果
                            const imageHtml = buildGeneratedMediaRowsHtml('image', allResults);
                            const finalContent = window.t('image_generated') + '\n\n' + imageHtml;
                            const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                            if (currentMsgIdx !== -1) {
                                messages.value[currentMsgIdx].content = finalContent;
                                scrollToBottom();
                            }
                            await appendMessageToBackend('assistant', finalContent);
                            await cleanPendingTasksFromHistory();
                        } else if (anyFailed && !anyRunning) {
                            imageStatus.value = 'FAILED';
                            clearImageStatusCheck();
                            const finalContent = describeFailedTasks(tasks, 'image');
                            const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                            if (currentMsgIdx !== -1) {
                                messages.value[currentMsgIdx].content = finalContent;
                                scrollToBottom();
                            }
                            await appendMessageToBackend('assistant', finalContent);
                            await cleanPendingTasksFromHistory();
                        }
                    }
                } catch (err) {
                    console.error('图片状态轮询错误:', err);
                    const failures = recordTaskError(errorKey);
                    if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                        clearImageStatusCheck();
                        const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                        if (currentMsgIdx !== -1) {
                            messages.value[currentMsgIdx].content = window.t('request_timeout') || '请求超时，请稍后重试。';
                            scrollToBottom();
                        }
                        resetTaskErrorCount(errorKey);
                    }
                }
            }

            function startImageStatusCheck(msgUid, projectIds = imageProjectIds.value, sessionId = currentSessionId.value) {
                const task = createDirectGenerationTask('image', projectIds, msgUid, sessionId);
                task.intervalId = trackedSetInterval(() => {
                    checkImageStatus(task);
                }, 5000);
                imageStatusInterval.value = task.intervalId;
                checkImageStatus(task);
            }

            function clearImageStatusCheck() {
                if (imageStatusInterval.value) {
                    trackedClearInterval(imageStatusInterval.value);
                    imageStatusInterval.value = null;
                }
                clearDirectGenerationTasksByType('image');
            }

            // Agent 图片任务提交后，前端轮询状态
            function handleImageTaskSubmitted(data, explicitSessionId) {
                const { project_ids, message } = data;
                if (!project_ids || project_ids.length === 0) return;
                // 优先用调用方显式传入的 session（如 SSE 流归属的 streamSessionId），否则取当前对话
                const pollSessionId = explicitSessionId || currentSessionId.value;
                if (hasGeneratedImageResult(project_ids)) return;
                const pollKey = getGenerationPollKey('image', project_ids, pollSessionId);
                // 已终结（成功/失败）的任务不再重启轮询，防止恢复路径重复追加终态消息
                if (terminalGenerationKeys.has(pollKey)) return;
                if (activeGenerationPollKeys.has(pollKey)) return;
                activeGenerationPollKeys.add(pollKey);

                const msgUid = generateMsgUid();
                messages.value.push({
                    _uid: msgUid,
                    role: 'ai',
                    content: (message || window.t('image_task_submitted')) + window.t('image_task_suffix'),
                    timestamp: new Date().toISOString()
                });
                scrollToBottom();
                pollAgentImageStatus(msgUid, project_ids, pollSessionId);
            }

            function pollAgentImageStatus(msgUid, projectIds, pollSessionId = currentSessionId.value) {
                const errorKey = getTaskErrorKey('agent-image-status', projectIds);
                const pollKey = getGenerationPollKey('image', projectIds, pollSessionId);
                let interval = null;
                let shouldContinuePolling = true;
                let lastProgressKey = '';

                const checkImageStatus = async () => {
                    if (currentSessionId.value !== pollSessionId) {
                        shouldContinuePolling = false;
                        if (interval) trackedClearInterval(interval);
                        activeGenerationPollKeys.delete(pollKey);
                        return;
                    }

                    const msgIdx = messages.value.findIndex(m => m._uid === msgUid);
                    if (msgIdx === -1) {
                        shouldContinuePolling = false;
                        if (interval) trackedClearInterval(interval);
                        activeGenerationPollKeys.delete(pollKey);
                        return;
                    }

                    try {
                        // 轮询凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                        const projectIdsStr = projectIds.join(',');
                        const res = await axios.get(`/api/get-status/${projectIdsStr}`);
                        resetTaskErrorCount(errorKey);

                        if (currentSessionId.value !== pollSessionId) {
                            shouldContinuePolling = false;
                            if (interval) trackedClearInterval(interval);
                            activeGenerationPollKeys.delete(pollKey);
                            return;
                        }

                        if (res.data.tasks) {
                            const tasks = res.data.tasks;
                            const allDone = tasks.every(isGenerationTerminal);

                            // 仅保留图片类型 URL，过滤掉混入的视频，避免把视频包进 <img>
                            const imageUrls = collectGenerationUrlsByType(tasks, 'image');

                            if (allDone) {
                                // 幂等：同一任务终态只处理一次（并发 checkStatus / 重复轮询实例只放行首个）
                                if (terminalGenerationKeys.has(pollKey)) return;
                                terminalGenerationKeys.add(pollKey);
                                shouldContinuePolling = false;
                                if (interval) trackedClearInterval(interval);
                                activeGenerationPollKeys.delete(pollKey);
                                let finalContent = '';
                                if (imageUrls.length > 0) {
                                    // 去重须排除轮询气泡自身：增量展示已把部分结果写进该气泡
                                    if (hasGeneratedImageResult(projectIds, imageUrls, msgUid)) {
                                        const duplicateIdx = messages.value.findIndex(m => m._uid === msgUid);
                                        if (duplicateIdx !== -1) messages.value.splice(duplicateIdx, 1);
                                        scrollToBottom();
                                        return;
                                    }
                                    finalContent = buildGeneratedTaskContent('image', tasks);
                                } else {
                                    finalContent = describeFailedTasks(tasks, 'image');
                                    // 失败终态：启动会话新消息监视（同 pollAgentVideoStatus）
                                    startSessionMessageWatcher(pollSessionId);
                                }

                                const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                                if (currentMsgIdx !== -1) {
                                    messages.value[currentMsgIdx].content = finalContent;
                                    scrollToBottom();
                                }
                                // 优先按 project_ids 在后端替换 pending 行，不依赖前端内存标记
                                const replaced = await replacePendingTask(pollSessionId, 'image_task_submitted', projectIds, finalContent);
                                if (!replaced) {
                                    // 后端没有匹配的 pending 行，fallback 追加
                                    await appendMessageToBackend('assistant', finalContent, pollSessionId);
                                }
                                await cleanPendingTasksFromHistory(pollSessionId, 'image_task_submitted', projectIds);
                            } else {
                                // 已完成的结果先行展示，剩余继续生成；完成集未变时跳过写入防闪烁
                                const progressKey = getProgressiveContentKey('image', tasks);
                                const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                                if (currentMsgIdx !== -1 && progressKey !== lastProgressKey) {
                                    lastProgressKey = progressKey;
                                    messages.value[currentMsgIdx].content = buildProgressiveTaskContent('image', tasks);
                                    scrollToBottom();
                                }
                            }
                        }
                    } catch (err) {
                        console.error('Agent 图片状态轮询错误:', err);
                        const failures = recordTaskError(errorKey);
                        if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                            // 不判死：任务服务端仍在生成，气泡转中性提示，
                            // 销毁当前高频 interval，按低频继续探测（恢复后照常展示）
                            shouldContinuePolling = true;
                            stopTaskAfterRepeatedErrors(
                                errorKey,
                                interval,
                                msgUid,
                                window.t('image_generating_progress', { done: '?', total: projectIds.length }) || '生成中…'
                            );
                            if (interval) {
                                trackedClearInterval(interval);
                                interval = trackedSetInterval(checkImageStatus, TASK_ERROR_BACKOFF_INTERVAL);
                            }
                        }
                    }
                };

                // 立即执行一次，再启动 interval
                checkImageStatus().finally(() => {
                    if (shouldContinuePolling) {
                        interval = trackedSetInterval(checkImageStatus, 5000);
                    }
                });
            }

            // Agent 视频生成任务提交回调（SSE video_task_submitted 事件）
            function handleVideoTaskSubmitted(data, explicitSessionId) {
                const { project_ids, message } = data;
                if (!project_ids || project_ids.length === 0) return;
                // 优先用调用方显式传入的 session（如 SSE 流归属的 streamSessionId），否则取当前对话
                const pollSessionId = explicitSessionId || currentSessionId.value;
                if (hasGeneratedVideoResult(project_ids)) return;
                const pollKey = getGenerationPollKey('video', project_ids, pollSessionId);
                // 已终结（成功/失败）的任务不再重启轮询，防止恢复路径重复追加终态消息
                if (terminalGenerationKeys.has(pollKey)) return;
                if (activeGenerationPollKeys.has(pollKey)) return;
                activeGenerationPollKeys.add(pollKey);

                const msgUid = generateMsgUid();
                messages.value.push({
                    _uid: msgUid,
                    role: 'ai',
                    content: (message || window.t('video_task_submitted')) + window.t('video_task_suffix'),
                    timestamp: new Date().toISOString()
                });
                scrollToBottom();
                pollAgentVideoStatus(msgUid, project_ids, pollSessionId);
            }

            // 轮询 Agent 视频生成状态
            function pollAgentVideoStatus(msgUid, projectIds, pollSessionId = currentSessionId.value) {
                const errorKey = getTaskErrorKey('agent-video-status', projectIds);
                const pollKey = getGenerationPollKey('video', projectIds, pollSessionId);
                let interval = null;
                let shouldContinuePolling = true;
                let lastProgressKey = '';
                const checkStatus = async () => {
                    if (currentSessionId.value !== pollSessionId) {
                        shouldContinuePolling = false;
                        if (interval) trackedClearInterval(interval);
                        activeGenerationPollKeys.delete(pollKey);
                        return;
                    }
                    const msgIdx = messages.value.findIndex(m => m._uid === msgUid);
                    if (msgIdx === -1) {
                        shouldContinuePolling = false;
                        if (interval) trackedClearInterval(interval);
                        activeGenerationPollKeys.delete(pollKey);
                        return;
                    }

                    try {
                        // 轮询凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                        const projectIdsStr = projectIds.join(',');
                        const res = await axios.get(`/api/get-status/${projectIdsStr}`);
                        resetTaskErrorCount(errorKey);
                        if (currentSessionId.value !== pollSessionId) {
                            shouldContinuePolling = false;
                            if (interval) trackedClearInterval(interval);
                            activeGenerationPollKeys.delete(pollKey);
                            return;
                        }

                        if (res.data.tasks) {
                            const tasks = res.data.tasks;
                            const allDone = tasks.every(isGenerationTerminal);

                            // 仅保留视频类型 URL，过滤掉混入的图片（如数字人参考图），避免把图片包进 <video>
                            const videoUrls = collectGenerationUrlsByType(tasks, 'video');

                            if (allDone) {
                                // 幂等：同一任务终态只处理一次（并发 checkStatus / 重复轮询实例只放行首个）
                                if (terminalGenerationKeys.has(pollKey)) return;
                                terminalGenerationKeys.add(pollKey);
                                shouldContinuePolling = false;
                                if (interval) trackedClearInterval(interval);
                                activeGenerationPollKeys.delete(pollKey);
                                let finalContent = '';
                                if (videoUrls.length > 0) {
                                    // 去重须排除轮询气泡自身：增量展示已把部分结果写进该气泡
                                    if (hasGeneratedVideoResult(projectIds, videoUrls, msgUid)) {
                                        const duplicateIdx = messages.value.findIndex(m => m._uid === msgUid);
                                        if (duplicateIdx !== -1) messages.value.splice(duplicateIdx, 1);
                                        scrollToBottom();
                                        return;
                                    }
                                    finalContent = buildGeneratedTaskContent('video', tasks);
                                } else {
                                    finalContent = describeFailedTasks(tasks, 'video');
                                    // 失败终态：后端通知器会主动触发 PM 询问（去音轨重试等），
                                    // 该回复走新 task 无 SSE，启动临时监视实时拉取展示
                                    startSessionMessageWatcher(pollSessionId);
                                }
                                // await 后重新查找 msgIdx，防止会话切换导致索引失效
                                const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                                if (currentMsgIdx !== -1) {
                                    messages.value[currentMsgIdx].content = finalContent;
                                    scrollToBottom();
                                }
                                // 查找该 project_ids 对应的 pending 消息，优先替换
                                // 优先按 project_ids 在后端替换 pending 行，不依赖前端内存标记
                                const replaced = await replacePendingTask(pollSessionId, 'video_task_submitted', projectIds, finalContent);
                                if (!replaced) {
                                    // 后端没有匹配的 pending 行，fallback 追加
                                    await appendMessageToBackend('assistant', finalContent, pollSessionId);
                                }
                                await cleanPendingTasksFromHistory(pollSessionId, 'video_task_submitted', projectIds);
                            } else {
                                // 已完成的结果先行展示，剩余继续生成；完成集未变时跳过写入防闪烁
                                const progressKey = getProgressiveContentKey('video', tasks);
                                const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                                if (currentMsgIdx !== -1 && progressKey !== lastProgressKey) {
                                    lastProgressKey = progressKey;
                                    messages.value[currentMsgIdx].content = buildProgressiveTaskContent('video', tasks);
                                    scrollToBottom();
                                }
                            }
                        }
                    } catch (err) {
                        console.error('Agent 视频状态轮询错误:', err);
                        const failures = recordTaskError(errorKey);
                        if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                            // 不判死：任务服务端仍在生成，气泡转中性提示，
                            // 销毁当前高频 interval，按低频继续探测（恢复后照常展示）
                            shouldContinuePolling = true;
                            stopTaskAfterRepeatedErrors(
                                errorKey,
                                interval,
                                msgUid,
                                window.t('video_generating_progress', { done: '?', total: projectIds.length }) || '生成中…'
                            );
                            if (interval) {
                                trackedClearInterval(interval);
                                interval = trackedSetInterval(checkStatus, TASK_ERROR_BACKOFF_INTERVAL);
                            }
                        }
                    }
                };
                checkStatus().finally(() => {
                    if (shouldContinuePolling) {
                        interval = trackedSetInterval(checkStatus, 10000);  // 视频轮询间隔 10 秒
                    }
                });
            }

            // 发送视频生成请求
            async function sendVideoRequest(prompt) {
                isLoading.value = true;
                const requestSessionId = currentSessionId.value;
                videoResults.value = [];
                videoStatus.value = 'submitted';

                try {
                    const form = new FormData();
                    form.append('prompt', prompt);
                    form.append('user_id', userId.value);
                    form.append('auth_token', authToken.value);
                    form.append('ratio', selectedRatio.value);
                    form.append('duration_seconds', String(resolveSelectedDurationForSubmission()));
                    form.append('count', String(generationCount.value));
                    const videoResolution = ensureSelectedVideoResolution();
                    if (videoResolution) {
                        form.append('resolution', videoResolution);
                    }

                    let apiUrl = '';

                    const hasFileImage = !!uploadedImageFile.value
                        || referenceImageFiles.value.some(ref => ref && ref.file)
                        || mediaItems.value.some(m => m.type === 'image' && m.originalFile);
                    const urlOnlyImages = collectUrlOnlyImageUrls();
                    const hasUrlImage = urlOnlyImages.length > 0;
                    const hasAnyImage = hasFileImage || hasUrlImage;
                    const hasVideoOrAudio = mediaItems.value.some(m => m.type === 'video' || m.type === 'audio');
                    const shortKey = selectedModelKey.value ? selectedModelKey.value.split('_image_to_video')[0].split('_text_to_video')[0] : '';
                    const modelConfig = shortKey ? videoModelConfigs.value[shortKey] : null;
                    const supportsRefAudioVideo = modelConfig?.supports_ref_audio_video === true;
                    if (hasAnyImage || (hasVideoOrAudio && supportsRefAudioVideo)) {
                        // 图生视频（直连模式不支持 auto 语义，智能适配按素材形态落定具体值）
                        form.append('image_mode', resolveConcreteVideoImageMode());

                        if (hasFileImage) {
                            // 有文件对象的情况：统一收集所有图片文件
                            const allImageFiles = [];
                            mediaItems.value.forEach(m => {
                                if (m.type === 'image' && m.originalFile && !allImageFiles.includes(m.originalFile)) {
                                    allImageFiles.push(m.originalFile);
                                }
                            });
                            if (uploadedImageFile.value && !allImageFiles.includes(uploadedImageFile.value)) {
                                allImageFiles.push(uploadedImageFile.value);
                            }
                            referenceImageFiles.value.forEach(ref => {
                                if (ref.file && !allImageFiles.includes(ref.file)) {
                                    allImageFiles.push(ref.file);
                                }
                            });
                            // 提交前守卫：图片数超过当前模式/模型上限（maxImageCount 按模型
                            // max_multi_ref_images 计算，首尾帧模式为 2/1）时直接拦截并给出
                            // 明确文案，避免打向后端才吃 400（后端 detail 亦已透传，双保险）
                            if (allImageFiles.length > maxImageCount.value) {
                                showError(window.t('video_image_mode_max_n', { max: maxImageCount.value }));
                                messages.value.push({
                                    role: 'ai',
                                    content: window.t('video_image_mode_max_n', { max: maxImageCount.value }),
                                    timestamp: new Date().toISOString()
                                });
                                scrollToBottom();
                                return;
                            }
                            allImageFiles.forEach(file => form.append('images', file));
                        } else if (hasUrlImage) {
                            // URL 图片（重新编辑带回的参考图、或从已生成图片直接转视频，无 File 对象）
                            if (urlOnlyImages.length > maxImageCount.value) {
                                showError(window.t('video_image_mode_max_n', { max: maxImageCount.value }));
                                messages.value.push({
                                    role: 'ai',
                                    content: window.t('video_image_mode_max_n', { max: maxImageCount.value }),
                                    timestamp: new Date().toISOString()
                                });
                                scrollToBottom();
                                return;
                            }
                            form.append('image_urls', urlOnlyImages.join(','));
                        }

                        // 添加参考音频/视频（从 mediaItems 获取已上传的文件）
                        const audioItem = mediaItems.value.find(m => m.type === 'audio' && m.originalFile);
                        const videoItem = mediaItems.value.find(m => m.type === 'video' && m.originalFile);
                        if (audioItem?.originalFile) {
                            form.append('audio', audioItem.originalFile);
                        }
                        if (videoItem?.originalFile) {
                            form.append('video', videoItem.originalFile);
                        }

                        // 添加参考音频 URL（如 @视频1 从 mediaRefs 解析）
                        const audioUrls = [];
                        const videoUrls = [];
                        mediaItems.value.forEach(m => {
                            const url = isReusableMediaUrl(m.serverUrl) ? m.serverUrl : (isReusableMediaUrl(m.fileUrl) ? m.fileUrl : '');
                            if (!url) return;
                            if (m.type === 'audio' && !audioUrls.includes(url)) audioUrls.push(url);
                            else if (m.type === 'video' && !videoUrls.includes(url)) videoUrls.push(url);
                        });
                        if (audioUrls.length > 0) {
                            form.append('audio_urls', audioUrls.join(','));
                        }
                        if (videoUrls.length > 0) {
                            form.append('video_urls', videoUrls.join(','));
                        }

                        // 发送媒体引用映射（用于 @ 引用解析）
                        const mediaRefs = mediaItems.value.filter(m => m.fileUrl).map(m => ({
                            displayName: m.displayName,
                            fileUrl: m.fileUrl,
                            type: m.type
                        }));
                        if (mediaRefs.length > 0) {
                            form.append('media_references', JSON.stringify(mediaRefs));
                        }
                        const taskId = window.TaskConfig?.getTaskIdByKey
                            ? window.TaskConfig.getTaskIdByKey(selectedModelKey.value, 'image_to_video')
                            : null;
                        if (!taskId) {
                            throw new Error(window.t('task_config_not_found_image_to_video'));
                        }
                        form.append('task_id', taskId);
                        apiUrl = '/api/ai-app-run-image';
                        // 是否处理人脸（仅 seedance2.0 商业版生效）
                        if (processFace.value) {
                            form.append('enable_face_mask', 'true');
                        }
                    } else {
                        // 文生视频
                        const taskId = window.TaskConfig?.getTaskIdByKey
                            ? window.TaskConfig.getTaskIdByKey(selectedModelKey.value, 'text_to_video')
                            : null;
                        if (!taskId) {
                            throw new Error(window.t('task_config_not_found_text_to_video'));
                        }
                        form.append('task_id', taskId);
                        apiUrl = '/api/ai-app-run';
                    }

                    const res = await axios.post(apiUrl, form, {
                        headers: { 'Content-Type': 'multipart/form-data' }
                    });

                    const submittedProjectIds = res.data.project_ids || [];
                    videoProjectIds.value = submittedProjectIds;
                    videoStatus.value = res.data.status || 'submitted';

                    // 更新会话 title
                    updateSessionTitle(prompt);

                    // 添加 AI 占位消息
                    const msgUid = generateMsgUid();
                    messages.value.push({
                        _uid: msgUid,
                        role: 'ai',
                        content: window.t('generating_video'),
                        timestamp: new Date().toISOString()
                    });
                    scrollToBottom();

                    // 保存 pending task 标记到后端历史，并启动轮询
                    await appendMessageToBackend('assistant', '__PENDING_TASK__:video_task_submitted:' + JSON.stringify(submittedProjectIds), requestSessionId);
                    startVideoStatusCheck(msgUid, submittedProjectIds, requestSessionId);

                } catch (e) {
                    // 优先透传后端 detail（如张数校验 400 的具体原因），避免只显示 axios 原文
                    const detail = e && e.response && e.response.data && e.response.data.detail;
                    showError(detail || e.message || window.t('video_generation_request_failed'));
                    // 内容违规：提交阶段即被安全系统拦截时，气泡显示红色违规文案
                    const violationContent = describeSubmitViolation(detail || (e && e.message), 'video');
                    messages.value.push({
                        role: 'ai',
                        content: violationContent || window.t('video_generation_prefix_failed') + (detail || e.message || window.t('send_failed')),
                        timestamp: new Date().toISOString()
                    });
                } finally {
                    isLoading.value = false;
                    // 清理已发送的媒体文件
                    clearAllMedia();
                    scrollToBottom();
                }
            }

            async function checkVideoStatus(msgUid) {
                if (msgUid && msgUid.projectIds) {
                    const task = msgUid;
                    if (task.projectIds) return checkDirectGenerationStatus(task);
                }
                if (!videoProjectIds.value || videoProjectIds.value.length === 0) return;
                const errorKey = getTaskErrorKey('video-status', videoProjectIds.value);

                const msgIdx = messages.value.findIndex(m => m._uid === msgUid);
                if (msgIdx === -1) {
                    clearVideoStatusCheck();
                    return;
                }

                try {
                    // 轮询凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                    const projectIdsStr = videoProjectIds.value.join(',');
                    const res = await axios.get(`/api/get-status/${projectIdsStr}`);
                    resetTaskErrorCount(errorKey);

                    if (res.data.tasks) {
                        const tasks = res.data.tasks;
                        const allSuccess = tasks.every(isGenerationSuccess);
                        const anyFailed = tasks.some(isGenerationFailed);
                        const anyRunning = tasks.some(t => !isGenerationTerminal(t));

                        const allResults = collectGenerationRowsByType(tasks, 'video');
                        videoResults.value = allResults;

                        if (allSuccess) {
                            videoStatus.value = 'SUCCESS';
                            clearVideoStatusCheck();
                            const videoHtml = buildGeneratedMediaRowsHtml('video', allResults);
                            const finalContent = window.t('video_generated') + '\n\n' + videoHtml;

                            const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                            if (currentMsgIdx !== -1) {
                                messages.value[currentMsgIdx].content = finalContent;
                                scrollToBottom();
                            }
                            await appendMessageToBackend('assistant', finalContent);
                            await cleanPendingTasksFromHistory();
                        } else if (anyFailed && !anyRunning) {
                            videoStatus.value = 'FAILED';
                            clearVideoStatusCheck();
                            const finalContent = describeFailedTasks(tasks, 'video');

                            const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                            if (currentMsgIdx !== -1) {
                                messages.value[currentMsgIdx].content = finalContent;
                                scrollToBottom();
                            }
                            await appendMessageToBackend('assistant', finalContent);
                            await cleanPendingTasksFromHistory();
                        }
                    }
                } catch (err) {
                    console.error('视频状态轮询错误:', err);
                    const failures = recordTaskError(errorKey);
                    if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                        clearVideoStatusCheck();
                        const currentMsgIdx = messages.value.findIndex(m => m._uid === msgUid);
                        if (currentMsgIdx !== -1) {
                            messages.value[currentMsgIdx].content = window.t('request_timeout') || '请求超时，请稍后重试。';
                            scrollToBottom();
                        }
                        resetTaskErrorCount(errorKey);
                    }
                }
            }

            function startVideoStatusCheck(msgUid, projectIds = videoProjectIds.value, sessionId = currentSessionId.value) {
                const task = createDirectGenerationTask('video', projectIds, msgUid, sessionId);
                task.intervalId = trackedSetInterval(() => {
                    checkVideoStatus(task);
                }, 10000);
                videoStatusInterval.value = task.intervalId;
                checkVideoStatus(task);
            }

            function clearVideoStatusCheck() {
                if (videoStatusInterval.value) {
                    trackedClearInterval(videoStatusInterval.value);
                    videoStatusInterval.value = null;
                }
                clearDirectGenerationTasksByType('video');
            }

            // 继续按钮
            async function sendContinue() {
                showContinue.value = false;
                // ⚠️ 括号内文字与后端 config/constant.py 的 AUTO_CONTINUE_DIRECTIVE 必须逐字一致，
                //    PM 靠它识别本轮是自动触发（不是用户指令）。入库后用户气泡会显示这段文字，产品已确认接受。
                await sendMessageToApi(window.t('continue') + '（本轮由“继续”按钮自动触发，不是用户指令：不要据此发起新的生成任务；上一轮未完成的，先用 ask_user 让用户确认下一步）');
            }

            // 调用 API 发送消息
            function buildAgentVideoPreferences(validImageUrls, validVideoUrls = [], validAudioUrls = []) {
                // 图生视频判定需同时考虑参考视频/音频（视频克隆场景只有 video_urls，无图片），
                // 否则 enable_face_mask 会被错误地置为 false，导致人脸遮盖 pipeline step 不生成。
                const useImageToVideo = (Array.isArray(validImageUrls) && validImageUrls.length > 0)
                    || validVideoUrls.length > 0
                    || validAudioUrls.length > 0;
                const category = useImageToVideo ? 'image_to_video' : 'text_to_video';
                const list = useImageToVideo ? allImageToVideoModels.value : allTextToVideoModels.value;
                const savedModelName = localStorage.getItem(useImageToVideo ? 'marketing_selected_i2v_model' : 'marketing_selected_t2v_model');
                const canUseModel = (model) => {
                    if (!model || !model.key) return false;
                    if (!window.TaskConfig?.getTaskIdByKey) return true;
                    return !!window.TaskConfig.getTaskIdByKey(model.key, category);
                };
                // 必须先对齐界面当前选中的模型。禁止 key 对不上时静默落到 list[0]（常为 H3）。
                const displayed = findVideoModelInList(list, selectedVideoModelKey.value)
                    || findVideoModelInList(list, selectedVideoModelName.value)
                    || findVideoModelInList(allImageToVideoModels.value, selectedVideoModelKey.value)
                    || findVideoModelInList(allImageToVideoModels.value, selectedVideoModelName.value)
                    || findVideoModelInList(allTextToVideoModels.value, selectedVideoModelKey.value)
                    || findVideoModelInList(allTextToVideoModels.value, selectedVideoModelName.value);
                const model = (displayed && canUseModel(displayed) ? displayed : null)
                    || (displayed || null)
                    || (savedModelName && findVideoModelInList(list, savedModelName))
                    || list.find(canUseModel)
                    || list[0];
                const taskKey = model?.key || model?.short_key || selectedVideoModelKey.value;
                const taskId = window.TaskConfig?.getTaskIdByKey
                    ? (window.TaskConfig.getTaskIdByKey(taskKey, category)
                        || window.TaskConfig.getTaskIdByKey(taskKey)
                        || window.TaskConfig.getTaskIdByKey(selectedVideoModelKey.value, category)
                        || window.TaskConfig.getTaskIdByKey(selectedVideoModelName.value, category))
                    : undefined;
                ensureSelectedVideoResolution();

                return {
                    ratio: selectedRatio.value,
                    duration: selectedDuration.value,
                    resolution: selectedVideoResolution.value || undefined,
                    image_mode: videoImageMode.value,
                    model_name: model?.name || selectedVideoModelName.value || savedModelName || undefined,
                    task_id: taskId || undefined,
                    count: generationCount.value,
                    // 是否处理人脸（仅图生视频 + seedance2.0 商业版生效）
                    enable_face_mask: useImageToVideo && processFace.value === true
                };
            }

            async function sendMessageToApi(text) {
                isLoading.value = true;
                const sessionId = currentSessionId.value;
                loadingSessionId = sessionId;
                console.log('[Loading] sendMessageToApi 设置 loading=true, sessionId=', sessionId);
                const isAgentMode = selectedType.value === 'agent';
                const currentMessageMedia = isAgentMode ? collectCurrentMessageMedia() : [];

                try {
                    // 收集图片 URL（http(s) 绝对 URL 或本站 /upload/ 相对路径均可，
                    // 后者重新编辑恢复参考图后的标准形态，后端 13572 修复后可直接消费）
                    const imageUrls = [];
                    const thumbnailUrls = [];
                    const addImageUrl = (url) => {
                        if (isReusableMediaUrl(url) && !imageUrls.includes(url)) imageUrls.push(url);
                    };
                    if (isAgentMode) {
                        const invalidImages = agentImageFiles.value.filter(img => !isHttpUrl(img.serverUrl));
                        if (invalidImages.length > 0) {
                            showError(window.t('upload_not_ready'));
                            isLoading.value = false;
                            return;
                        }
                        currentMessageMedia.forEach(media => {
                            if (media.type === 'image') {
                                addImageUrl(media.url);
                                thumbnailUrls.push(media.thumbnailUrl || media.url);
                            }
                        });
                        console.log('[Agent] 发送图片 URL:', imageUrls.length, '张', imageUrls);
                    } else if (hasUploadedImage.value) {
                        // 非 Agent 模式 或 Agent 模式无 agentImageFiles 时的回退逻辑
                        const serverUrl = uploadedImageServerUrl.value;
                        if (isHttpUrl(serverUrl)) {
                            addImageUrl(serverUrl);
                        } else if (isHttpUrl(uploadedImageUrl.value)) {
                            addImageUrl(uploadedImageUrl.value);
                        } else {
                            const serverUrl = await waitForImageServerUrl(10000);
                            if (serverUrl) {
                                addImageUrl(serverUrl);
                            } else {
                                showError(window.t('upload_timeout'));
                                isLoading.value = false;
                                return;
                            }
                        }
                    }

                    const controller = new AbortController();
                    const timeoutId = setTimeout(() => controller.abort(), 300000);

                    // 收集视频和音频 URL
                    const videoUrls = [];
                    const audioUrls = [];
                    if (isAgentMode) {
                        // 检查视频是否都已上传完成（从 mediaItems）
                        const videoItems = mediaItems.value.filter(m => m.type === 'video');
                        if (videoItems.length > 0) {
                            const invalidVideos = videoItems.filter(v => !isHttpUrl(v.serverUrl));
                            if (invalidVideos.length > 0) {
                                showError(window.t('video_not_ready'));
                                isLoading.value = false;
                                return;
                            }
                        }
                        const audioItems = mediaItems.value.filter(m => m.type === 'audio');
                        if (audioItems.length > 0) {
                            const invalidAudios = audioItems.filter(m => m.uploading || m.uploadFailed || !m.serverUrl || !isHttpUrl(m.serverUrl));
                            if (invalidAudios.length > 0) {
                                showError(window.t('audio_not_ready') || window.t('upload_timeout'));
                                isLoading.value = false;
                                return;
                            }
                        }
                        currentMessageMedia.forEach(media => {
                            if (media.type === 'video' && isReusableMediaUrl(media.url) && !videoUrls.includes(media.url)) {
                                videoUrls.push(media.url);
                            } else if (media.type === 'audio' && isReusableMediaUrl(media.url) && !audioUrls.includes(media.url)) {
                                audioUrls.push(media.url);
                            }
                        });
                        if (videoUrls.length > 0) {
                            console.log('[Agent] 发送视频 URL:', videoUrls.length, '个', videoUrls);
                        }
                        if (audioUrls.length > 0) {
                            console.log('[Agent] 发送音频 URL:', audioUrls.length, '个', audioUrls);
                        }
                    }

                    // 安全校验：只允许 http(s) 绝对 URL 或本站 /upload/ 相对路径，
                    // 过滤 blob:/data: / 空 / 非字符串（与 isReusableMediaUrl 持久化守卫同口径）
                    const validImageUrls = imageUrls.filter(isReusableMediaUrl);
                    if (imageUrls.length > 0 && validImageUrls.length < imageUrls.length) {
                        console.warn('[安全] 过滤掉不可复用的媒体 URL:', imageUrls.filter(u => !isReusableMediaUrl(u)));
                    }
                    const validVideoUrls = videoUrls.filter(isReusableMediaUrl);
                    const validAudioUrls = audioUrls.filter(isReusableMediaUrl);

                    // 1. 创建任务
                    // 构建图片偏好（auto 分辨率不传）
                    const imagePreferences = {
                        ratio: selectedRatio.value,
                        model_name: selectedImageModel.value,
                        count: generationCount.value
                    };
                    const imageCategory = validImageUrls.length > 0 ? 'image_edit' : 'text_to_image';
                    const imageTaskId = window.TaskConfig?.getTaskIdByKey
                        ? window.TaskConfig.getTaskIdByKey(selectedImageModelKey.value, imageCategory)
                        : undefined;
                    if (imageTaskId) imagePreferences.task_id = imageTaskId;
                    const preferredImageSize = uiResolutionToImageSize(selectedResolution.value, imageResolutionLabels());
                    if (preferredImageSize) imagePreferences.resolution = preferredImageSize;

                    const taskResponse = await fetch(`/api/session/${sessionId}/task`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value
                        },
                        body: JSON.stringify({
                            message: text,
                            auth_token: authToken.value,
                            image_urls: validImageUrls.length > 0 ? validImageUrls : undefined,
                            video_urls: validVideoUrls.length > 0 ? validVideoUrls : undefined,
                            audio_urls: validAudioUrls.length > 0 ? validAudioUrls : undefined,
                            thumbnail_urls: thumbnailUrls.length > 0 ? thumbnailUrls : undefined,
                            model: selectedLLMModel.value ? selectedLLMModel.value.name : '',
                            model_id: selectedLLMModel.value ? selectedLLMModel.value.id : undefined,
                            vendor_id: selectedLLMModel.value ? (selectedLLMModel.value.vendor_id || 1) : 1,
                            language: localStorage.getItem('zjt_locale') || 'zh-CN',
                            output_language: isAgentMode ? (getEffectiveOutputLanguage() || undefined) : undefined,
                            image_preferences: imagePreferences,
                            video_preferences: isAgentMode ? buildAgentVideoPreferences(validImageUrls, validVideoUrls, validAudioUrls) : undefined
                        }),
                        signal: controller.signal
                    });
                    clearTimeout(timeoutId);

                    if (!checkAuthResponse(taskResponse)) return;
                    const taskData = await taskResponse.json();
                    if (!taskResponse.ok || !taskData.success) {
                        if (taskData.error?.includes('算力') || taskData.message?.includes('算力')) {
                            showError(window.t('insufficient_power'));
                            return;
                        }
                        throw new Error(taskData.message || taskData.error || window.t('send_failed'));
                    }

                    const taskId = taskData.task_id;
                    sessionActiveTaskId[sessionId] = taskId;  // 记录活跃任务，支持切换回来后恢复
                    console.log('[Loading] 记录活跃任务 sessionActiveTaskId[', sessionId, ']=', taskId);

                    // 更新会话 title（首条消息摘要）
                    updateSessionTitle(text);

                    // 任务创建成功后立即清理媒体预览（不等待流式响应结束）
                    if (isAgentMode) {
                        // 清理所有媒体的 blob URL
                        mediaItems.value.forEach(m => {
                            if (m.previewUrl && m.previewUrl.startsWith('blob:')) URL.revokeObjectURL(m.previewUrl);
                        });
                        // 清空媒体列表
                        clearAllMedia();
                    }

                    // 2. 接收流式响应
                    await handleStream(taskId);

                } catch (e) {
                    const isTimeoutError = e.name === 'AbortError' || e.message === 'Stream timeout';
                    if (isTimeoutError) {
                        showError(window.t('request_timeout'));
                    } else {
                        showError(e.message);
                    }
                    // 超时分支已在 handleStream 中写入明确提示，避免额外追加通用错误气泡刷屏。
                    if (!isTimeoutError) {
                        // 内容违规：提交/流式阶段即被安全系统拦截时，气泡显示红色违规文案
                        const violationContent = describeSubmitViolation(e && e.message, 'agent');
                        messages.value.push({
                            role: 'ai',
                            content: violationContent || window.t('request_error'),
                            timestamp: new Date().toISOString()
                        });
                    }
                } finally {
                    // 仅当本次发送的会话仍然活跃时才清除 loading（防止跨会话竞态清除）
                    console.log('[Loading] sendMessageToApi finally, sessionId=', sessionId, ', loadingSessionId=', loadingSessionId, ', currentSession=', currentSessionId.value);
                    if (loadingSessionId === sessionId) {
                        console.log('[Loading] sendMessageToApi finally 清除 loading=true→false');
                        isLoading.value = false;
                        loadingSessionId = null;
                    } else {
                        console.log('[Loading] sendMessageToApi finally 跳过清除（归属不匹配）');
                    }
                    scrollToBottom();
                }
            }

            // 处理流式响应
            async function handleStream(taskId) {
                return new Promise((resolve, reject) => {
                    // 流式状态必须声明在 SSE 回调之外：下方 onError 与超时清理都要访问这些
                    // 变量；且声明在 onMessage 内会被每条 SSE 事件重复执行（重置 fullContent/msgUid）。
                    const streamSessionId = currentSessionId.value;
                    const streamErrorKey = getTaskErrorKey('stream', taskId);
                    let fullContent = '';
                    let hasReceivedData = false;
                    let msgUid = '';  // 使用 _uid 替代 msgIndex
                    let streamSettled = false;
                    let streamTimeoutId = null;

                    function settleStream() {
                        streamSettled = true;
                        if (streamTimeoutId) {
                            clearTimeout(streamTimeoutId);
                            streamTimeoutId = null;
                        }
                        if (activeTaskStreams[taskId] === eventSource) delete activeTaskStreams[taskId];
                    }

                    // 确保 msgUid 对应的占位消息存在
                    function ensurePlaceholder() {
                        if (!msgUid) {
                            msgUid = generateMsgUid();
                            messages.value.push({
                                _uid: msgUid,
                                role: 'ai',
                                content: '',
                                timestamp: new Date().toISOString()
                            });
                        }
                        return msgUid;
                    }

                    // 通过 _uid 查找消息索引
                    function findMsgByIdx(uid) {
                        return messages.value.findIndex(m => m._uid === uid);
                    }

                    // 流异常结束（网络错误/重连耗尽/未收到 done 即关闭）的统一收尾：
                    // 已收到过内容按静默完成处理（生成任务已由轮询接管）；
                    // 从未收到数据才计为失败（气泡 + 连续错误计数）
                    function handleStreamEnd(error) {
                        if (streamSettled) return;
                        console.log('[Loading] handleStream 流结束/失败:', error && error.message, 'hasReceivedData=', hasReceivedData);
                        settleStream();
                        eventSource.close();
                        if (currentEventSource === eventSource) currentEventSource = null;
                        clearPendingVerificationState();
                        if (!hasReceivedData) {
                            const failures = recordTaskError(streamErrorKey);
                            messages.value.push({
                                _uid: generateMsgUid(),
                                role: 'ai',
                                content: window.t('connection_error'),
                                timestamp: new Date().toISOString()
                            });
                            if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                                delete sessionActiveTaskId[streamSessionId];
                                clearAllTaskIntervals();
                                showContinue.value = false;
                                resetTaskErrorCount(streamErrorKey);
                            }
                            reject(error);
                        } else {
                            showContinue.value = true;
                            resetTaskErrorCount(streamErrorKey);
                            resolve();
                        }
                    }

                    // 同一任务防重复挂流：旧流（重试/恢复路径遗留）先关闭再挂新流
                    if (activeTaskStreams[taskId]) {
                        console.warn('[SSE] 任务已有活跃流，关闭旧流后再挂新流:', taskId);
                        if (currentEventSource === activeTaskStreams[taskId]) currentEventSource = null;
                        activeTaskStreams[taskId].close();
                        delete activeTaskStreams[taskId];
                    }

                    const eventSource = SSEClient.createEventStream(`/api/task/${taskId}/stream`, {
                    onMessage: async (data) => {
                        if (data.id && processedSseMessageIds.has(data.id)) {
                                console.log('[SSE] 跳过重复消息:', data.id, data.type);
                                return;
                            }
                            if (data.id) processedSseMessageIds.add(data.id);

                            // 守卫：该 SSE 流属于发起时的 streamSessionId；用户已切换到其他对话时，丢弃残留事件，避免 message/任务结果串台到当前对话
                            if (currentSessionId.value !== streamSessionId) {
                                eventSource.close();
                                if (currentEventSource === eventSource) currentEventSource = null;
                                return;
                            }

                            if (data.type === 'message') {
                                hasReceivedData = true;
                                resetTaskErrorCount(streamErrorKey);
                                // 每个 message 事件是一条完整的 assistant 消息（后端 push_message 只推
                                // 整段内容、无流式分片），按事件独立成气泡，不累加到同一条。累加会让
                                // 气泡变成多条落库记录的拼接体，与会话对账（_historyMessageOnScreen
                                // 全等比对）的任何一条都不相等，watcher 遂把专家总结与 PM 续写各补
                                // 渲染一遍（2026-12-02 会话 b4a14e1e 实测：双份工作总结）。
                                // 去重不排除上一条气泡：PM 续写若与透传的专家输出完全相同，仍应拦下。
                                if (window.AgentMessageDedupe?.hasDisplayedAssistantMessage(messages.value, data.content)) {
                                    console.log('[SSE] 跳过历史中已展示的消息:', data.id);
                                    return;
                                }
                                fullContent = data.content || '';
                                msgUid = '';  // 重置占位，ensurePlaceholder 为本条消息开新气泡
                                const uid = ensurePlaceholder();
                                const idx = findMsgByIdx(uid);
                                if (idx !== -1) messages.value[idx].content = fullContent;
                                maybeRecoverVideoTaskFromAssistantText(data.content || '');
                                maybeRecoverImageTaskFromAssistantText(data.content || '');
                                scrollToBottom();
                            } else if (data.type === 'status') {
                                // 状态更新，可忽略
                            } else if (data.type === 'progress') {
                                // 进度更新，可忽略
                            } else if (data.type === 'human_verification_required') {
                                // AI 向用户提问（ask_user 工具）
                                hasReceivedData = true;
                                resetTaskErrorCount(streamErrorKey);
                                handleHumanVerification(data.verification);
                            } else if (data.type === 'verification_timeout') {
                                // 验证超时
                                clearPendingVerificationState();
                                messages.value.push({
                                    _uid: generateMsgUid(),
                                    role: 'ai',
                                    content: window.t('verification_timeout'),
                                    timestamp: new Date().toISOString()
                                });
                                scrollToBottom();
                            } else if (data.type === 'context_compression') {
                                // 上下文压缩，可忽略
                            } else if (data.type === 'image_task_submitted') {
                                // Agent 提交了图片生成任务，前端开始轮询（绑定到该 SSE 流的发起会话）
                                hasReceivedData = true;
                                resetTaskErrorCount(streamErrorKey);
                                handleImageTaskSubmitted(data, streamSessionId);
                            } else if (data.type === 'video_task_submitted') {
                                // Agent 提交了视频生成任务，前端开始轮询（绑定到该 SSE 流的发起会话）
                                hasReceivedData = true;
                                resetTaskErrorCount(streamErrorKey);
                                handleVideoTaskSubmitted(data, streamSessionId);
                            } else if (data.type === 'error') {
                                settleStream();
                                eventSource.close();
                                if (currentEventSource === eventSource) currentEventSource = null;
                                delete sessionActiveTaskId[streamSessionId];
                                clearPendingVerificationState();
                                if (msgUid) {
                                    const idx = findMsgByIdx(msgUid);
                                    if (idx !== -1) messages.value[idx].content = fullContent || window.t('stream_error');
                                } else {
                                    messages.value.push({
                                        _uid: generateMsgUid(),
                                        role: 'ai',
                                        content: window.t('stream_error'),
                                        timestamp: new Date().toISOString()
                                    });
                                }
                                reject(new Error(data.error || data.message || 'Stream error'));
                            } else if (data.type === 'done') {
                                console.log('[Loading] handleStream 收到 done 事件, 流结束, 清理 sessionActiveTaskId[', streamSessionId, ']');
                                settleStream();
                                resetTaskErrorCount(streamErrorKey);
                                eventSource.close();
                                if (currentEventSource === eventSource) currentEventSource = null;
                                delete sessionActiveTaskId[streamSessionId];
                                if (msgUid) {
                                    const idx = findMsgByIdx(msgUid);
                                    if (idx !== -1) {
                                        if (fullContent) {
                                            messages.value[idx].content = fullContent;
                                        } else {
                                            messages.value.splice(idx, 1);
                                        }
                                    }
                                }
                                showContinue.value = true;
                                // 刷新算力显示
                                loadComputingPower();
                                // Agent 文本回复由任务完成回调保存 PM 历史，避免前端再次追加造成重复历史记录。
                                resolve();
                            }
                    },
                    onError: (e) => handleStreamEnd(e || new Error('EventSource error')),
                    // 流在 done/error 之前就被关闭（服务端看门狗断开/代理收尾等）：按异常结束统一收尾
                    onClose: (data) => {
                        if (streamSettled) return;
                        console.warn('[Loading] handleStream onClose: 未收到 done/error 流即结束, type=', data && data.type);
                        handleStreamEnd(new Error('Stream closed without done'));
                    },
                    onReconnect: (attempt, reason) => {
                        console.warn('[SSE] 任务流断流自动重连:', taskId, '第', attempt, '次, 原因:', reason);
                    }
                    }, {
                        // 服务端心跳约 1~3s 一条；15s 收不到任何字节（含心跳）即判定链路静默假死，
                        // 自动断点续传重连，替代干等 900s 后误报"请求超时"
                        idleTimeoutMs: 15000,
                        maxReconnects: 6,
                        reconnectDelayMs: 2000
                    });
                    activeTaskStreams[taskId] = eventSource;

                    // 超时处理：仅当从未收到任何数据时才报"请求超时"。
                    // 长流程（图文转视频：抓取→识图→要点提炼→ask_user 挂起→逐 clip 提交）
                    // 静默期可超过 15 分钟，但期间可能已有脚本卡/进度渲染、视频轮询已接管——
                    // 此时超时到达应静默收尾，不能把"请求超时"误标到正常进行的任务上
                    // （会话 c7b27012 实测：3 条视频正常出片，却弹出 3 条超时气泡）。
                    streamTimeoutId = setTimeout(() => {
                        if (streamSettled) return;
                        settleStream();
                        eventSource.close();
                        if (currentEventSource === eventSource) currentEventSource = null;
                        clearPendingVerificationState();
                        if (!hasReceivedData) {
                            const failures = recordTaskError(streamErrorKey);
                            messages.value.push({
                                _uid: generateMsgUid(),
                                role: 'ai',
                                content: window.t('request_timeout'),
                                timestamp: new Date().toISOString()
                            });
                            if (failures >= MAX_CONSECUTIVE_TASK_ERRORS) {
                                delete sessionActiveTaskId[streamSessionId];
                                clearAllTaskIntervals();
                                showContinue.value = false;
                                resetTaskErrorCount(streamErrorKey);
                            }
                            reject(new Error('Stream timeout'));
                        } else {
                            showContinue.value = true;
                            resetTaskErrorCount(streamErrorKey);
                            resolve();
                        }
                    }, 900000);
                });
            }

            // 处理 AI 向用户提问（ask_user 工具）
            function clearPendingVerificationState() {
                pendingVerificationId.value = null;
                showOtherInput.value = false;
                otherInputText.value = '';
                activeOtherVerificationId.value = null;
            }

            function getHistoryVerificationId(historyItem) {
                if (!historyItem) return null;
                if (historyItem.verification_id) return historyItem.verification_id;

                let content = historyItem.content;
                if (typeof content === 'string') {
                    try { content = JSON.parse(content); } catch (e) { return null; }
                }
                return content && typeof content === 'object' ? (content.verification_id || null) : null;
            }

            function restorePendingVerificationFromHistory(history) {
                const answeredVerificationIds = new Set();
                let latestPendingId = null;

                for (const item of history || []) {
                    const verificationId = getHistoryVerificationId(item);
                    if (!verificationId) continue;
                    if (item.verification_status && item.verification_status !== 'pending') {
                        answeredVerificationIds.add(verificationId);
                        if (latestPendingId === verificationId) latestPendingId = null;
                        continue;
                    }

                    if (item.message_type === 'verification_answer') {
                        answeredVerificationIds.add(verificationId);
                        if (latestPendingId === verificationId) latestPendingId = null;
                        continue;
                    }

                    if (item.role === 'verification' || item.message_type === 'verification_request') {
                        if (!answeredVerificationIds.has(verificationId)) {
                            latestPendingId = verificationId;
                        }
                    }
                }

                if (latestPendingId) {
                    pendingVerificationId.value = latestPendingId;
                    showOtherInput.value = false;
                    otherInputText.value = '';
                    activeOtherVerificationId.value = null;
                } else {
                    clearPendingVerificationState();
                }
            }

            function isActiveVerificationMessage(msg) {
                return !!pendingVerificationId.value && msg?.verificationId === pendingVerificationId.value;
            }

            function verificationOptionClass(msg, opt) {
                if (msg?.verificationType !== 'computing_power_confirm') return '';
                if (opt === '确认生成') return 'power-approve';
                if (opt === '取消本次生成') return 'power-reject';
                return '';
            }

            async function loadPowerConfirmSettings() {
                try {
                    const resp = await fetch('/api/user/power-confirm', {
                        headers: { 'Authorization': `Bearer ${authToken.value}` }
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    const payload = data.data || {};
                    const threshold = Number(payload.threshold);
                    const fallback = Number(payload.default_threshold);
                    powerConfirmDefault.value = Number.isFinite(fallback) ? fallback : 35;
                    powerConfirmThreshold.value = Number.isFinite(threshold) ? threshold : powerConfirmDefault.value;
                    powerConfirmThresholdInput.value = powerConfirmThreshold.value;
                    powerConfirmIsCustom.value = !!payload.is_custom;
                } catch (e) {
                    console.warn('[算力确认] 加载设置失败:', e);
                }
            }

            async function savePowerConfirmThreshold() {
                const parsed = parseInt(powerConfirmThresholdInput.value, 10);
                if (!Number.isFinite(parsed) || parsed < 0) {
                    powerConfirmThresholdInput.value = powerConfirmThreshold.value;
                    return;
                }
                try {
                    const resp = await fetch('/api/user/power-confirm', {
                        method: 'PUT',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${authToken.value}`
                        },
                        body: JSON.stringify({ threshold: parsed })
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (data.code !== 0) {
                        throw new Error(data.message || data.detail || 'save failed');
                    }
                    const payload = data.data || {};
                    powerConfirmThreshold.value = Number(payload.threshold);
                    powerConfirmThresholdInput.value = powerConfirmThreshold.value;
                    powerConfirmIsCustom.value = !!payload.is_custom;
                    if (payload.default_threshold != null) {
                        powerConfirmDefault.value = Number(payload.default_threshold);
                    }
                } catch (e) {
                    console.warn('[算力确认] 保存失败:', e);
                    powerConfirmThresholdInput.value = powerConfirmThreshold.value;
                }
            }

            async function resetPowerConfirmThreshold() {
                try {
                    const resp = await fetch('/api/user/power-confirm', {
                        method: 'DELETE',
                        headers: { 'Authorization': `Bearer ${authToken.value}` }
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    const payload = data.data || {};
                    powerConfirmThreshold.value = Number(payload.threshold);
                    powerConfirmThresholdInput.value = powerConfirmThreshold.value;
                    powerConfirmIsCustom.value = !!payload.is_custom;
                    if (payload.default_threshold != null) {
                        powerConfirmDefault.value = Number(payload.default_threshold);
                    }
                } catch (e) {
                    console.warn('[算力确认] 恢复默认失败:', e);
                }
            }

            async function loadPowerBudgetSettings() {
                try {
                    const resp = await fetch('/api/user/power-budget', {
                        headers: { 'Authorization': `Bearer ${authToken.value}` }
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    const payload = data.data || {};
                    const limit = Number(payload.limit);
                    const fallback = Number(payload.default_limit);
                    powerBudgetDefault.value = Number.isFinite(fallback) ? fallback : 0;
                    powerBudgetLimit.value = Number.isFinite(limit) ? limit : powerBudgetDefault.value;
                    powerBudgetLimitInput.value = powerBudgetLimit.value;
                    powerBudgetIsCustom.value = !!payload.is_custom;
                } catch (e) {
                    console.warn('[单次任务算力上限] 加载设置失败:', e);
                }
            }

            async function savePowerBudgetLimit() {
                const parsed = parseInt(powerBudgetLimitInput.value, 10);
                if (!Number.isFinite(parsed) || parsed < 0) {
                    powerBudgetLimitInput.value = powerBudgetLimit.value;
                    return;
                }
                try {
                    const resp = await fetch('/api/user/power-budget', {
                        method: 'PUT',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${authToken.value}`
                        },
                        body: JSON.stringify({ limit: parsed })
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (data.code !== 0) {
                        throw new Error(data.message || data.detail || 'save failed');
                    }
                    const payload = data.data || {};
                    powerBudgetLimit.value = Number(payload.limit);
                    powerBudgetLimitInput.value = powerBudgetLimit.value;
                    powerBudgetIsCustom.value = !!payload.is_custom;
                    if (payload.default_limit != null) {
                        powerBudgetDefault.value = Number(payload.default_limit);
                    }
                } catch (e) {
                    console.warn('[单次任务算力上限] 保存失败:', e);
                    powerBudgetLimitInput.value = powerBudgetLimit.value;
                }
            }

            async function resetPowerBudgetLimit() {
                try {
                    const resp = await fetch('/api/user/power-budget', {
                        method: 'DELETE',
                        headers: { 'Authorization': `Bearer ${authToken.value}` }
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    const payload = data.data || {};
                    powerBudgetLimit.value = Number(payload.limit);
                    powerBudgetLimitInput.value = powerBudgetLimit.value;
                    powerBudgetIsCustom.value = !!payload.is_custom;
                    if (payload.default_limit != null) {
                        powerBudgetDefault.value = Number(payload.default_limit);
                    }
                } catch (e) {
                    console.warn('[单次任务算力上限] 恢复默认失败:', e);
                }
            }

            function handleHumanVerification(verification) {
                if (!verification) return;

                // 校验：verification 的 task_id 必须匹配当前 session 的活跃 task
                const currentActiveTaskId = sessionActiveTaskId[currentSessionId.value];
                if (currentActiveTaskId && verification.task_id !== currentActiveTaskId) {
                    console.warn('[Verification] 忽略不属于当前 session 的验证请求', {
                        verificationTaskId: verification.task_id,
                        currentSessionId: currentSessionId.value,
                        currentActiveTaskId
                    });
                    return;
                }

                // 去重：防止 SSE 重连重放已处理的验证事件导致重复显示
                if (verification.verification_id) {
                    const alreadyExists = messages.value.some(m =>
                        m.verificationId === verification.verification_id
                    );
                    if (alreadyExists) {
                        console.log('[Verification] 跳过重复的验证事件:', verification.verification_id);
                        return;
                    }
                }

                pendingVerificationId.value = verification.verification_id;

                const title = verification.title || window.t('ai_question');
                const description = verification.description || '';
                const options = verification.options || [];

                // 构建问题消息
                let questionContent = `**${title}**\n\n${description}`;

                // 添加到消息列表（作为 AI 消息）
                messages.value.push({
                    role: 'ai',
                    content: questionContent,
                    timestamp: new Date().toISOString(),
                    verificationId: verification.verification_id,
                    verificationOptions: options,
                    verificationType: verification.verification_type || '',
                    isVerification: true
                });
                scrollToBottom();
            }

            // 用户选择预设选项回答 AI 提问
            async function selectVerificationOption(option, verificationId = pendingVerificationId.value) {
                if (!verificationId || verificationId !== pendingVerificationId.value) return;
                await submitVerificationAnswer(verificationId, option);
            }

            function openOtherInput(msg) {
                if (!isActiveVerificationMessage(msg)) return;
                activeOtherVerificationId.value = msg.verificationId;
                showOtherInput.value = true;
                otherInputText.value = '';
            }

            // 处理"其他"选项 - 提交内联输入框内容
            async function submitOtherInput() {
                const verificationId = activeOtherVerificationId.value || pendingVerificationId.value;
                if (!verificationId || verificationId !== pendingVerificationId.value || !otherInputText.value.trim()) return;
                await submitVerificationAnswer(verificationId, otherInputText.value.trim());
                showOtherInput.value = false;
                otherInputText.value = '';
                activeOtherVerificationId.value = null;
            }

            // 提交验证回答
            async function submitVerificationAnswer(verificationId, userInput) {
                try {
                    // 加固：验证回答不经 handleSend 的媒体守卫，这里限时等待图片上传，
                    // 减少 collectAgentMediaPayload 静默过滤未上传图（模型少收图）的概率。
                    // 超时继续提交，不阻断回答。
                    if (selectedType.value === 'agent' && mediaItems.value.some(m => m.type === 'image' && m.uploading)) {
                        await waitForAgentImagesUploaded(10000);
                    }
                    const currentMessageMedia = selectedType.value === 'agent' ? collectCurrentMessageMedia() : [];
                    const mediaPayload = collectAgentMediaPayload(currentMessageMedia);
                    const userContent = buildUserMessageContent(userInput);

                    // 显示用户回答
                    messages.value.push({
                        role: 'user',
                        content: userContent,
                        timestamp: new Date().toISOString()
                    });

                    const response = await fetch(`/api/verification/${verificationId}`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value
                        },
                        body: JSON.stringify({
                            approved: true,
                            user_input: userInput,
                            image_urls: mediaPayload.image_urls.length > 0 ? mediaPayload.image_urls : undefined,
                            video_urls: mediaPayload.video_urls.length > 0 ? mediaPayload.video_urls : undefined,
                            audio_urls: mediaPayload.audio_urls.length > 0 ? mediaPayload.audio_urls : undefined,
                            thumbnail_urls: mediaPayload.thumbnail_urls.length > 0 ? mediaPayload.thumbnail_urls : undefined
                        })
                    });

                    if (!checkAuthResponse(response)) return;
                    let data = {};
                    try {
                        data = await response.json();
                    } catch (jsonErr) {
                        data = {};
                    }
                    if (response.status === 404 || response.status === 410) {
                        clearPendingVerificationState();
                        showError(data.error || window.t('verification_timeout') || window.t('send_failed'));
                        return;
                    }

                    if (data.success) {
                        clearPendingVerificationState();
                    } else {
                        // 验证已处理或不存在时，清除状态避免阻塞后续对话
                        if (data.status === 'approved' || data.status === 'not_found' || data.status === 'cancelled') {
                            clearPendingVerificationState();
                        }
                        showError(data.error || window.t('send_failed'));
                    }
                } catch (e) {
                    showError(window.t('send_failed') + ': ' + e.message);
                }
            }

            // 新建对话
            async function newChat() {
                currentSessionId.value = null;
                Object.entries(activeTaskStreams).forEach(([taskId, stream]) => {
                    stream.close();
                    delete activeTaskStreams[taskId];
                });
                // 清理所有定时器和 SSE 连接
                clearAllTaskIntervals();
                if (currentEventSource) { currentEventSource.close(); currentEventSource = null; }

                // 清除验证状态
                clearPendingVerificationState();

                messages.value = [];
                isLoading.value = false;
                showContinue.value = false;
                inputText.value = '';
                autoResize();
                scrollToBottom({ force: true });
                // 清空所有媒体状态
                clearAllMedia();
                if (fileInputRef.value) fileInputRef.value.value = '';
                if (referenceInputRef.value) referenceInputRef.value.value = '';
                // 创建后端新会话
                await createSession();
            }

            // 加载默认创作
            async function loadDefaultChat() {
                await newChat();
                // 可以预加载一些默认提示
                inputText.value = window.t('default_chat_text');
                autoResize();
            }

            // 过滤和解析历史消息的共享逻辑
            function filterHistoryMessage(h) {
                if (h.role === 'system' || h.role === 'tool') return false;
                // 过滤 context_summary 消息（已在后端 API 排除，此处双重保障）
                if (h.message_type === 'context_summary') return false;
                if (h.role === 'assistant' && h.content) {
                    let content = h.content;
                    if (typeof content === 'string') {
                        try { content = JSON.parse(content); } catch (e) { /* 普通文本，忽略 */ }
                    }
                    if (typeof content === 'object' && content.tool_calls && Array.isArray(content.tool_calls)) return false;
                }
                return true;
            }

            function unwrapHistoryText(content) {
                if (content == null) return '';
                if (typeof content === 'object') {
                    return typeof content.text === 'string' ? content.text : '';
                }
                const raw = String(content);
                const trimmed = raw.trim();
                if (trimmed.startsWith('{')) {
                    try {
                        const parsed = JSON.parse(trimmed);
                        if (parsed && typeof parsed.text === 'string') return parsed.text;
                    } catch (e) { /* 普通文本 */ }
                }
                return raw;
            }

            function parseHistoryMessage(h) {
                // 检测 __PENDING_TASK__ 标记（后端保存的待处理任务）
                // content 可能是纯文本、JSON 字符串或 { text: "..." } 对象
                const rawContent = unwrapHistoryText(h.content);
                const pendingMatch = rawContent.match(/__PENDING_TASK__:(image_task_submitted|video_task_submitted):(.+)$/);
                if (pendingMatch || h.message_type === 'pending_task') {
                    let projectIds = [];
                    if (pendingMatch) {
                        try { projectIds = JSON.parse(pendingMatch[2]); } catch (e) { projectIds = []; }
                    } else {
                        projectIds = extractProjectIdsFromText(rawContent);
                    }
                    const eventType = pendingMatch
                        ? pendingMatch[1]
                        : (/video_task_submitted/i.test(rawContent) ? 'video_task_submitted' : 'image_task_submitted');
                    return {
                        _uid: generateMsgUid(),
                        _dbMessageId: h.message_id || null,  // 保存数据库消息 ID，用于后续替换
                        role: 'system',  // 不直接显示
                        content: rawContent,
                        timestamp: h.timestamp,
                        _isPendingTask: true,
                        _taskType: eventType === 'image_task_submitted' ? 'image' : 'video',
                        _projectIds: Array.isArray(projectIds) ? projectIds : []
                    };
                }
                // 处理 verification 消息：还原为前端渲染格式
                if (h.role === 'verification') {
                    let vData = h.content;
                    if (typeof vData === 'string') {
                        try { vData = JSON.parse(vData); } catch (e) { /* 不是 JSON，当作普通文本 */ }
                    }
                    if (typeof vData === 'object' && vData !== null) {
                        return {
                            role: 'ai',
                            content: `**${vData.title || window.t('ai_question')}**\n\n${vData.description || ''}`,
                            timestamp: h.timestamp,
                            isVerification: true,
                            verificationOptions: vData.options || [],
                            verificationId: vData.verification_id || null,
                            verificationType: vData.verification_type || '',
                            verificationStatus: vData.status || h.verification_status || null
                        };
                    }
                    return { role: 'ai', content: typeof h.content === 'string' ? h.content : JSON.stringify(h.content), timestamp: h.timestamp };
                }
                // 处理多模态内容（图片 + 文本）
                let parsedContent = h.content;
                if (typeof parsedContent === 'string') {
                    try { parsedContent = JSON.parse(parsedContent); } catch (e) { /* 普通文本 */ }
                }
                if (Array.isArray(parsedContent)) {
                    const images = [];
                    let textParts = [];
                    for (const part of parsedContent) {
                        if (part.type === 'image_url' && part.image_url?.url) {
                            images.push(part.image_url.url);
                        } else if (part.type === 'text' && part.text) {
                            textParts.push(part.text);
                        }
                    }
                    let finalContent = textParts.join('\n') || '';
                    // 提取 [图片N]（URL:http://...）中的原始 HTTP URL，建立 base64 → HTTP URL 映射
                    const originalUrlMap = {};
                    const thumbnailMap = {};
                    let match;
                    const urlTagRegex = /\[图片(\d+)]（URL:\s*([^\s）]+)(?:\s+thumb:\s*([^\s）]+))?\s*）/g;
                    while ((match = urlTagRegex.exec(finalContent)) !== null) {
                        const idx = parseInt(match[1]) - 1;
                        if (idx >= 0 && idx < images.length && images[idx].startsWith('data:')) {
                            originalUrlMap[images[idx]] = match[2];
                        }
                        if (match[3]) {
                            thumbnailMap[idx] = match[3];
                        }
                    }
                    // 清除给 LLM 用的图片引用元数据标签（图片已通过 <img> 标签展示，避免重复）
                    finalContent = finalContent.replace(/\[图片\d+]（URL:[\s\S]*?）\n?/g, '');
                    // 清除文本中残留的 HTML img 标签（双保险）
                    finalContent = finalContent.replace(/<img\s[^>]*>/gi, '');

                    // 提取视频标签 → <video>
                    const vidTagRegex = /\[视频\d+]（URL:\s*([^\s）]+)\s*）/g;
                    const vidMatches = [...finalContent.matchAll(vidTagRegex)];
                    finalContent = finalContent.replace(/\[视频\d+]（URL:[\s\S]*?）\n?/g, '');
                    for (const vm of vidMatches) {
                        finalContent += `\n\n<video src="${escapeHtml(proxyDownloadUrl(vm[1]))}" style="max-height:160px;border-radius:8px;" controls preload="metadata"></video>`;
                    }

                    // 提取音频标签 → <audio>
                    const audTagRegex = /\[音频\d+]（URL:\s*([^\s）]+)\s*）/g;
                    const audMatches = [...finalContent.matchAll(audTagRegex)];
                    finalContent = finalContent.replace(/\[音频\d+]（URL:[\s\S]*?）\n?/g, '');
                    for (const am of audMatches) {
                        finalContent += `\n\n<audio src="${escapeHtml(proxyDownloadUrl(am[1]))}" controls preload="metadata" style="width:100%;max-height:40px;border-radius:8px;"></audio>`;
                    }

                    // 清除多余空行
                    finalContent = finalContent.replace(/\n{3,}/g, '\n\n').trim();
                    for (let imgIdx = 0; imgIdx < images.length; imgIdx++) {
                        const imgUrl = images[imgIdx];
                        // 优先使用原始 HTTP URL，避免传递 base64 data URL
                        const fullUrl = proxyImageUrl(originalUrlMap[imgUrl] || imgUrl);
                        const displayUrl = proxyImageUrl(thumbnailMap[imgIdx] || originalUrlMap[imgUrl] || imgUrl);
                        // 点击放大走 data-full-src 委托（内联 onclick 会被 secureSanitize 剥离）
                        finalContent += `\n\n<img src="${escapeHtml(displayUrl)}" style="max-height:160px;border-radius:8px;cursor:zoom-in;" data-full-src="${escapeHtml(fullUrl)}" alt="${window.t('reference_image_alt')}">`;
                    }
                    if (h.role === 'user' && window.AgentMessageDedupe?.formatAgentUserMessageForDisplay) {
                        finalContent = window.AgentMessageDedupe.formatAgentUserMessageForDisplay(finalContent);
                    }
                    return {
                        role: h.role === 'assistant' ? 'ai' : h.role,
                        content: finalContent,
                        timestamp: h.timestamp
                    };
                }
                // 处理纯文本消息中的媒体标签（[图片N]、[视频N]、[音频N]（URL: http://...）格式）
                const textContent = typeof h.content === 'string' ? h.content : (h.content?.text || JSON.stringify(h.content));
                let renderedContent = textContent;

                // 图片标签 → <img>（支持可选的 thumb 缩略图字段）
                const imageUrlRegex = /\[图片\d+]（URL:\s*([^\s）]+)(?:\s+thumb:\s*([^\s）]+))?\s*）/g;
                const imageUrlMatches = [...textContent.matchAll(imageUrlRegex)];
                if (imageUrlMatches.length > 0) {
                    renderedContent = renderedContent.replace(/\[图片\d+]（URL:[\s\S]*?）\n?/g, '');
                    for (const m of imageUrlMatches) {
                        const fullUrl = proxyImageUrl(m[1]);
                        const thumbUrl = proxyImageUrl(m[2] || m[1]);
                        // 点击放大走 data-full-src 委托（内联 onclick 会被 secureSanitize 剥离）
                        renderedContent += `\n\n<img src="${escapeHtml(thumbUrl)}" style="max-height:160px;border-radius:8px;cursor:zoom-in;" data-full-src="${escapeHtml(fullUrl)}" alt="${window.t('reference_image_alt')}">`;
                    }
                }

                // 视频标签 → <video>（默认不自动播放，显示控件和封面帧）
                const videoUrlRegex = /\[视频\d+]（URL:\s*([^\s）]+)\s*）/g;
                const videoUrlMatches = [...textContent.matchAll(videoUrlRegex)];
                if (videoUrlMatches.length > 0) {
                    renderedContent = renderedContent.replace(/\[视频\d+]（URL:[\s\S]*?）\n?/g, '');
                    for (const m of videoUrlMatches) {
                        const videoUrl = proxyDownloadUrl(m[1]);
                        renderedContent += `\n\n<video src="${escapeHtml(videoUrl)}" style="max-height:160px;border-radius:8px;" controls preload="metadata"></video>`;
                    }
                }

                // 音频标签 → <audio>
                const audioUrlRegex = /\[音频\d+]（URL:\s*([^\s）]+)\s*）/g;
                const audioUrlMatches = [...textContent.matchAll(audioUrlRegex)];
                if (audioUrlMatches.length > 0) {
                    renderedContent = renderedContent.replace(/\[音频\d+]（URL:[\s\S]*?）\n?/g, '');
                    for (const m of audioUrlMatches) {
                        const audioUrl = proxyDownloadUrl(m[1]);
                        renderedContent += `\n\n<audio src="${escapeHtml(audioUrl)}" controls preload="metadata" style="width:100%;max-height:40px;border-radius:8px;"></audio>`;
                    }
                }

                renderedContent = renderedContent.replace(/\n{3,}/g, '\n\n').trim();
                if (h.role === 'user' && window.AgentMessageDedupe?.formatAgentUserMessageForDisplay) {
                    renderedContent = window.AgentMessageDedupe.formatAgentUserMessageForDisplay(renderedContent);
                }
                return {
                    _uid: generateMsgUid(),
                    role: h.role === 'assistant' ? 'ai' : h.role,
                    content: renderedContent,
                    timestamp: h.timestamp
                };
            }

            // 追加消息到后端
            /**
             * 入库内容兜底清洗：将 src 为 blob:/data: 的媒体标签替换为占位文本。
             * blob:/data: 是浏览器内存地址，刷新后失效；任何绕过上游守卫的路径
             * （如 verification 直发、历史遗留调用点）都会在此被拦截，确保落库
             * 内容不携带不可持久化的媒体地址。
             */
            function stripNonPersistentMediaTags(content) {
                if (typeof content !== 'string' || content.indexOf('blob:') < 0 && content.indexOf('data:') < 0) {
                    return content;
                }
                const placeholder = window.t('media_not_persisted_hint');
                const cleaned = content.replace(
                    /<(img|video|audio)\b[^>]*\bsrc=["'](?:blob|data):[^"']*["'][^>]*>/gi,
                    placeholder
                );
                if (cleaned !== content) {
                    console.warn('[安全] 已清洗入库内容中的非持久化媒体地址（blob:/data:）');
                }
                return cleaned;
            }

            async function appendMessageToBackend(role, content, sessionId = currentSessionId.value) {
                if (!sessionId) return;
                content = stripNonPersistentMediaTags(content);

                try {
                    const response = await fetch(`/api/session/${sessionId}/message`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify({
                            role: role === 'ai' ? 'assistant' : role,
                            content: content || ''
                        })
                    });

                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    if (!data.success) {
                        console.error('追加消息到后端失败:', data.error);
                    }
                } catch (e) {
                    console.error('追加消息到后端异常:', e);
                }
            }

            // 清理对话历史中的 __PENDING_TASK__ 标记（支持精确清理）
            async function cleanPendingTasksFromHistory(sessionId = currentSessionId.value, taskType = null, projectIds = null) {
                if (!sessionId) return;
                try {
                    const body = {};
                    if (taskType) body.task_type = taskType;
                    if (projectIds) body.project_ids = projectIds;

                    await fetch(`/api/session/${sessionId}/clean-pending-tasks`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify(body)
                    });
                } catch (e) {
                    console.error('清理 pending task 标记失败:', e);
                }
            }

            // 更新后端消息内容（用于 pending → 结果替换）
            async function updateMessageContent(sessionId, messageId, content, messageType) {
                if (!sessionId || !messageId) return false;
                try {
                    const body = { content };
                    if (messageType) body.message_type = messageType;
                    const res = await fetch(`/api/session/${sessionId}/message/${messageId}`, {
                        method: 'PUT',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify(body)
                    });
                    if (!checkAuthResponse(res)) return false;
                    const data = await res.json();
                    return data.success;
                } catch (e) {
                    console.error('更新消息内容失败:', e);
                    return false;
                }
            }

            // 按 task_type + project_ids 替换后端 pending_task 消息（不依赖前端内存标记）
            async function replacePendingTask(sessionId, taskType, projectIds, content) {
                if (!sessionId || !taskType || !projectIds || !content) return false;
                try {
                    const res = await fetch(`/api/session/${sessionId}/replace-pending-task`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify({
                            task_type: taskType,
                            project_ids: projectIds,
                            content: content
                        })
                    });
                    if (!checkAuthResponse(res)) return false;
                    const data = await res.json();
                    // replaced>0：pending 行已替换；duplicate：后端判定会话历史里已有
                    // 该批 project 的结果卡片（另一页签/恢复流程已写入），无需再追加
                    return !!data.success && (data.replaced > 0 || data.duplicate === true);
                } catch (e) {
                    console.error('替换 pending task 失败:', e);
                    return false;
                }
            }

            function buildResultContent(type, tasks) {
                return buildGeneratedTaskContent(type, tasks);
            }

            // 恢复页面刷新后的待处理任务（从历史中的 __PENDING_TASK__ 标记恢复）
            async function recoverPendingTasks(sessionId = currentSessionId.value) {
                const pendingMsgs = messages.value.filter(m => m._isPendingTask);
                if (pendingMsgs.length === 0) return;

                for (const msg of pendingMsgs) {
                    const pollKey = getGenerationPollKey(msg._taskType, msg._projectIds, currentSessionId.value);
                    if (activeGenerationPollKeys.has(pollKey)) continue;
                    activeGenerationPollKeys.add(pollKey);
                    let handedToPoller = false;
                    try {
                        // 历史页恢复轮询：凭证走 cookie 翻译，token 不拼 URL（X3 红线）
                        const res = await axios.get(`/api/get-status/${msg._projectIds.join(',')}`);

                        if (res.data.tasks && res.data.tasks.every(isGenerationTerminal)) {
                            // 幂等：该任务终态已处理过则跳过（防止刷新/切换会话重复写入终态消息）
                            if (terminalGenerationKeys.has(pollKey)) continue;
                            terminalGenerationKeys.add(pollKey);
                            // 任务已完成：替换为结果
                            const content = buildResultContent(msg._taskType, res.data.tasks);
                            msg.role = 'ai';
                            msg.content = content;
                            msg._isPendingTask = false;
                            // 优先按 project_ids 在后端替换 pending 行
                            const taskTypeKey = msg._taskType === 'image' ? 'image_task_submitted' : 'video_task_submitted';
                            const replaced = await replacePendingTask(sessionId, taskTypeKey, msg._projectIds, content);
                            if (!replaced) {
                                await appendMessageToBackend('assistant', content, sessionId);
                            }
                            await cleanPendingTasksFromHistory(sessionId, taskTypeKey, msg._projectIds);
                        } else {
                            // 任务仍在运行：恢复轮询
                            msg.role = 'ai';
                            msg.content = window.t('generating_placeholder');
                            msg._isPendingTask = false;
                            handedToPoller = true;
                            if (msg._taskType === 'image') pollAgentImageStatus(msg._uid, msg._projectIds);
                            else pollAgentVideoStatus(msg._uid, msg._projectIds);
                        }
                    } catch (e) {
                        console.error('恢复 pending task 失败:', e);
                        msg.role = 'ai';
                        msg.content = window.t('task_restore_failed');
                        msg._isPendingTask = false;
                    } finally {
                        if (!handedToPoller) activeGenerationPollKeys.delete(pollKey);
                    }
                }
            }

            // 选择会话
            async function selectSession(sessionId) {
                // 清理所有定时器和 SSE 连接
                clearAllTaskIntervals();
                if (currentEventSource) { currentEventSource.close(); currentEventSource = null; }

                // 清除验证状态（防止跨 session 验证泄露）
                clearPendingVerificationState();

                currentSessionId.value = sessionId;
                // 完全重置所有媒体状态
                clearAllMedia();
                // 重置 UI 状态
                console.log('[Loading] selectSession 重置 loading=false, 清除 loadingSessionId, 新 session=', sessionId);
                isLoading.value = false;
                loadingSessionId = null;  // 清除 loading 归属，防止旧会话的 finally 误清除新会话的 loading
                showContinue.value = false;
                // 重置任务状态
                imageProjectIds.value = [];
                imageStatus.value = '';
                imageResults.value = [];
                videoProjectIds.value = [];
                videoStatus.value = '';
                videoResults.value = [];

                if (fileInputRef.value) fileInputRef.value.value = '';
                if (referenceInputRef.value) referenceInputRef.value.value = '';
                const history = await loadSessionHistory(sessionId);
                messages.value = normalizeLoadedMessages(history.filter(filterHistoryMessage).map(parseHistoryMessage));
                restorePendingVerificationFromHistory(history);
                // 先按 pending 标记恢复轮询，避免工作总结兜底再插一条重复的「生成中」
                await recoverPendingTasks(sessionId);
                recoverVideoTasksFromAssistantMessages();

                // 恢复活跃 Agent 任务流（AI 正在回复时切换对话的场景）
                const activeTaskId = sessionActiveTaskId[sessionId];
                if (activeTaskId) {
                    try {
                        const statusRes = await fetch(`/api/task/${activeTaskId}/status`, {
                            headers: { 'Authorization': 'Bearer ' + authToken.value }
                        });
                        if (!checkAuthResponse(statusRes)) return;
                        const statusData = await statusRes.json();
                        const taskStatus = statusData.success && statusData.task ? statusData.task.status : null;
                        if (taskStatus === 'running' || taskStatus === 'pending' || taskStatus === 'waiting_human') {
                            // 任务仍在运行，恢复 loading 状态并后台重连 SSE 流
                            isLoading.value = true;
                            loadingSessionId = sessionId;
                            handleStream(activeTaskId).then(() => {
                                // 流正常结束（done），清除 loading
                                if (loadingSessionId === sessionId) {
                                    isLoading.value = false;
                                    loadingSessionId = null;
                                }
                            }).catch(e => {
                                if (loadingSessionId === sessionId) {
                                    isLoading.value = false;
                                    loadingSessionId = null;
                                }
                            });
                        } else {
                            // 任务已完成或不存在，清理
                            delete sessionActiveTaskId[sessionId];
                        }
                    } catch (e) {
                        console.error('查询活跃任务状态失败:', e);
                        delete sessionActiveTaskId[sessionId];
                    }
                }

                scrollToBottom({ force: true });
            }

            // 加载本地历史
            function loadLocalSessions() {
                try {
                    const data = localStorage.getItem('marketing_sessions');
                    if (data) {
                        sessions.value = JSON.parse(data);
                    }
                } catch (e) {
                    console.error('加载本地历史失败:', e);
                }
            }

            // 保存本地历史
            function saveLocalSessions() {
                try {
                    localStorage.setItem('marketing_sessions', JSON.stringify(sessions.value));
                } catch (e) {
                    console.error('保存本地历史失败:', e);
                }
            }

            // 从后端加载会话列表
            async function loadSessionsFromBackend() {
                try {
                    const response = await fetch(`/api/sessions?user_id=${encodeURIComponent(userId.value)}&world_id=${encodeURIComponent(worldId.value)}&session_type=2&limit=50`, {
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        }
                    });
                    if (!checkAuthResponse(response)) return [];
                    const data = await response.json();
                    if (data.success && data.sessions) {
                        sessions.value = data.sessions.map(s => ({
                            id: s.session_id,
                            title: s.title || window.t('new_chat_title'),
                            createdAt: s.created_at,
                            updatedAt: s.updated_at,
                            messageCount: s.message_count || 0
                        }));
                        saveLocalSessions();
                        return sessions.value;
                    }
                    return [];
                } catch (e) {
                    console.error('加载会话列表失败:', e);
                    loadLocalSessions(); // 失败时读本地缓存
                    return [];
                }
            }

            // 更新当前会话 title
            function updateSessionTitle(text) {
                if (!currentSessionId.value || !text) return;
                const session = sessions.value.find(s => s.id === currentSessionId.value);
                if (session && (!session.title || session.title === window.t('new_chat_title'))) {
                    // 去除图片标签和 URL，只保留用户文字内容作为标题
                    let cleanText = text.replace(/https?:\/\/\S+/g, '').replace(/\[图片\d+][（(]URL:[\s\S]*?[）)]\n?/g, '').replace(/<[^>]+>/g, '').trim();
                    const newTitle = (cleanText || text).slice(0, 20) + ((cleanText || text).length > 20 ? '...' : '');
                    session.title = newTitle;
                    session.updatedAt = new Date().toISOString();
                    saveLocalSessions();
                    // 调用后端 API 保存标题到数据库
                    fetch(`/api/session/${currentSessionId.value}/title`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ title: newTitle })
                    }).catch(err => console.warn('保存会话标题失败:', err));
                }
            }

            // ========== 历史记录菜单操作 ==========

            function toggleMenu(sessionId) {
                activeMenuId.value = activeMenuId.value === sessionId ? null : sessionId;
            }

            async function deleteSession(sessionId) {
                activeMenuId.value = null;
                if (sessions.value.length <= 1) {
                    showError(window.t('keep_one_session'));
                    return;
                }
                if (!confirm(window.t('delete_confirm'))) return;
                try {
                    const response = await fetch(`/api/session/${sessionId}`, {
                        method: 'DELETE',
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        }
                    });
                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    if (data.success) {
                        sessions.value = sessions.value.filter(s => s.id !== sessionId);
                        saveLocalSessions();
                        if (currentSessionId.value === sessionId) {
                            if (sessions.value.length > 0) {
                                selectSession(sessions.value[0].id);
                            } else {
                                currentSessionId.value = null;
                                messages.value = [];
                            }
                        }
                    } else {
                        showError(data.error || window.t('delete_failed'));
                    }
                } catch (e) {
                    showError(window.t('delete_failed') + ': ' + e.message);
                }
            }

            function startRename(session) {
                activeMenuId.value = null;
                renamingSessionId.value = session.id;
                renamingTitle.value = session.title === window.t('new_chat_title') ? '' : session.title.replace(/\.\.\.$/, '');
                // 等待 DOM 更新后聚焦
                nextTick(() => {
                    const inputs = document.querySelectorAll('.history-rename-input');
                    if (inputs.length > 0) inputs[inputs.length - 1].focus();
                });
            }

            async function confirmRename(session) {
                if (!renamingSessionId.value) return;
                const newTitle = renamingTitle.value.trim();
                if (!newTitle) {
                    cancelRename();
                    return;
                }
                try {
                    const response = await fetch(`/api/session/${session.id}/title`, {
                        method: 'PUT',
                        headers: {
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value,
                            'Content-Type': 'application/json'
                        },
                        body: JSON.stringify({ title: newTitle })
                    });
                    if (!checkAuthResponse(response)) return;
                    const data = await response.json();
                    if (data.success) {
                        session.title = newTitle.length > 20 ? newTitle.slice(0, 20) + '...' : newTitle;
                        saveLocalSessions();
                    } else {
                        showError(data.error || window.t('rename_failed'));
                    }
                } catch (e) {
                    showError(window.t('rename_failed') + ': ' + e.message);
                }
                renamingSessionId.value = null;
                renamingTitle.value = '';
            }

            function cancelRename() {
                renamingSessionId.value = null;
                renamingTitle.value = '';
            }

            // ========== 初始化 ==========
            // 点击空白处关闭菜单（声明在 setup 作用域，便于 onUnmounted 清理）
            const _closeMenuHandler = () => { activeMenuId.value = null; };

            onMounted(async () => {
                // 恢复 mediaType 偏好
                const savedMediaType = localStorage.getItem('marketing_media_type');
                if (savedMediaType === 'image' || savedMediaType === 'video') {
                    mediaType.value = savedMediaType;
                }

                // 点击空白处关闭菜单
                document.addEventListener('click', _closeMenuHandler);

                // 剪贴板粘贴图片：全局监听（含输入框聚焦时），纯文本粘贴不受影响
                document.addEventListener('paste', handleDocumentPaste);

                // @ 资产胶囊：悬停大图委托（一次性）+ 初始渲染（URL 参数带 token 恢复场景）
                if (window.MAMentionChips) {
                    window.MAMentionChips.setupHoverPreview();
                }
                syncMentionChips();

                // 生成结果点击放大/发布按钮的事件委托（内联 onclick 已被净化剥离）
                bindGeneratedMediaDelegation();

                // 探测资产库功能状态：未开启时历史页/生成卡片「入库」按钮置灰
                // （al-status-change 监听让 TTL 后的重新探测也同步 Vue 状态）
                if (window.AssetLibrary) {
                    document.addEventListener('al-status-change', syncAssetLibraryStatus);
                    window.AssetLibrary.getStatus().then(syncAssetLibraryStatus);
                }

                // 历史存量生成图卡片补「入库」按钮（见 augmentGeneratedImageCards）
                bindGeneratedImageCardAugmenter();

                // 获取服务器配置（图片大小限制 / 意见反馈等）
                try {
                    const resp = await fetch('/api/system/server-config');
                    const cfg = await resp.json();
                    if (cfg.data?.max_image_size_mb) {
                        maxImageSizeMB.value = cfg.data.max_image_size_mb;
                    }
                    if (cfg.data?.max_video_size_mb) {
                        maxVideoSizeMB.value = cfg.data.max_video_size_mb;
                    }
                    if (cfg.data?.max_video_duration_seconds) {
                        maxVideoDurationSeconds.value = cfg.data.max_video_duration_seconds;
                    }
                    if (cfg.data?.is_enterprise !== undefined) {
                        isEnterprise.value = cfg.data.is_enterprise;
                    }
                    showFeedbackQr.value = cfg.data?.show_feedback_qr !== false;
                    feedbackQrUrl.value = cfg.data?.feedback_qr_url || '/files/二维码.jpg';
                } catch (e) { /* 使用默认值 */ }

                // 获取用户信息
                userId.value = getUrlParam('user_id') || localStorage.getItem('user_id') || '';
                authToken.value = localStorage.getItem('auth_token') || '';
                userPhone.value = localStorage.getItem('phone') || '';
                userEmail.value = localStorage.getItem('email') || '';

                // 兼容期双写：登录态以 localStorage.auth_token 为准；token 缺失时
                // 探测 HttpOnly cookie 会话兜底（401 自愈 reload 后 localStorage 已
                // 清空，cookie 有效则继续使用页面，同源请求由服务端 cookie 翻译
                // 中间件鉴权），两者皆无才视为未登录。
                // cookie 兜底不再要求 user_id 非空：index 页的 401 株连清理可能把
                // user_id 一并清掉，而 HttpOnly cookie 仍有效（2026-12-13 "登录后
                // 又自动登出"事故），此时仍应放行，并借探测响应恢复 user_id
                // （页面接口如会话列表依赖 user_id）。
                const hasLocalSession = !!authToken.value;
                if (!hasLocalSession && window.authSelfHeal?.probeSession) {
                    const sessionData = await window.authSelfHeal.probeSession();
                    if (!sessionData) {
                        isInitializing.value = false;
                        redirectToLogin();
                        return;
                    }
                    if (!userId.value && sessionData.id) {
                        userId.value = String(sessionData.id);
                        try {
                            localStorage.setItem('user_id', userId.value);
                        } catch (e) {
                            // 存储不可用时仅影响下次恢复，不影响本次页面功能
                        }
                    }
                } else if (!userId.value || !hasLocalSession) {
                    isInitializing.value = false;
                    redirectToLogin();
                    return;
                }

                // axios 全局 401 拦截：任何请求认证失败都先走自愈（清残留 token +
                // 探测 cookie → reload），而不是把生成中/轮询中的页面直接踢到登录页
                axios.interceptors.response.use(
                    (res) => res,
                    (err) => {
                        if (err && err.response && err.response.status === 401) {
                            handleAuth401();
                        }
                        return Promise.reject(err);
                    }
                );

                // 营销智能体使用固定 world_id，无需多世界概念
                worldId.value = '1';

                // 加载 TaskConfig 模型数据
                await initTaskConfig();

                // 加载算力余额并启动定时刷新
                await loadComputingPower();
                startComputingPowerRefresh();
                await loadPowerConfirmSettings();
                await loadPowerBudgetSettings();

                // 从后端加载会话列表
                const backendSessions = await loadSessionsFromBackend();

                // 如果有历史会话，自动复用最近一条
                if (backendSessions.length > 0) {
                    const latestSession = backendSessions[0];
                    currentSessionId.value = latestSession.id;
                    const history = await loadSessionHistory(latestSession.id);
                    if (history.length > 0) {
                        messages.value = normalizeLoadedMessages(history.filter(filterHistoryMessage).map(parseHistoryMessage));
                        restorePendingVerificationFromHistory(history);
                        await recoverPendingTasks(latestSession.id);
                        recoverVideoTasksFromAssistantMessages();
                    }
                } else {
                    // 没有历史会话，自动新建一个
                    await createSession();
                }

                // 页面已就绪，先解除 loading 状态
                isInitializing.value = false;

                // 检查是否有活跃的 Agent 任务（页面刷新恢复）— 不阻塞页面
                if (currentSessionId.value) {
                    try {
                        const taskRes = await fetch(`/api/session/${currentSessionId.value}/latest-task`, {
                            headers: { 'Authorization': 'Bearer ' + authToken.value }
                        });
                        if (!checkAuthResponse(taskRes)) return;
                        const taskData = await taskRes.json();
                        if (taskData.success && taskData.task) {
                            const taskStatus = taskData.task.status;
                            if (taskStatus === 'running' || taskStatus === 'pending' || taskStatus === 'waiting_human') {
                                sessionActiveTaskId[currentSessionId.value] = taskData.task.task_id;
                                // 恢复 loading 状态，让流在后台运行，不阻塞页面
                                isLoading.value = true;
                                loadingSessionId = currentSessionId.value;
                                handleStream(taskData.task.task_id).then(() => {
                                    if (loadingSessionId === currentSessionId.value) {
                                        isLoading.value = false;
                                        loadingSessionId = null;
                                    }
                                }).catch(e => {
                                    console.error('恢复活跃任务流失败:', e);
                                    if (loadingSessionId === currentSessionId.value) {
                                        isLoading.value = false;
                                        loadingSessionId = null;
                                    }
                                });
                            }
                        }
                    } catch (e) {
                        console.error('查询活跃任务失败:', e);
                    }
                }

                // 检查是否有初始消息
                const initialMessage = getUrlParam('initial_message');
                if (initialMessage) {
                    inputText.value = decodeURIComponent(initialMessage);
                    autoResize();
                    // 确保有 session 后再发送
                    if (!currentSessionId.value) {
                        await createSession();
                    }
                    await handleSend();
                }

                // URL 参数：tab=assets 时自动切换到资产视图
                const tabParam = getUrlParam('tab');
                if (tabParam === 'assets') {
                    switchView('assets');
                }

                // 灵感页跳转：应用 URL 参数
                // 模式参数（无论是否有 prompt 都生效）
                const modeParam = getUrlParam('mode');
                if (modeParam && ['agent', 'image', 'video'].includes(modeParam)) {
                    selectedType.value = modeParam;
                }

                // Agent 模式参数
                if (selectedType.value === 'agent') {
                    const mediaTypeParam = getUrlParam('media_type');
                    if (mediaTypeParam && ['image', 'video'].includes(mediaTypeParam)) {
                        mediaType.value = mediaTypeParam;
                    }
                    const videoModeParam = getUrlParam('video_mode');
                    if (videoModeParam && ['auto', 'first_last_frame', 'multi_reference'].includes(videoModeParam)) {
                        videoImageMode.value = videoModeParam;
                    }
                }

                // 通用参数：比例
                const ratioParam = getUrlParam('ratio');
                if (ratioParam) {
                    selectedRatio.value = ratioParam;
                    hasUserSelectedRatio.value = true;
                }

                // 通用参数：分辨率
                const resolutionParam = getUrlParam('resolution');
                if (resolutionParam) {
                    selectedResolution.value = resolutionParam;
                }

                // 通用参数：视频时长
                const durationParam = getUrlParam('duration');
                if (durationParam) {
                    if (durationParam === 'auto') {
                        selectedDuration.value = 'auto';
                    } else {
                        const dur = parseInt(durationParam);
                        if (!isNaN(dur) && dur > 0) {
                            selectedDuration.value = dur;
                        }
                    }
                }

                // 通用参数：模型 key
                const modelKeyParam = getUrlParam('model_key');
                if (modelKeyParam) {
                    const isVideo = selectedType.value === 'video' ||
                                    (selectedType.value === 'agent' && mediaType.value === 'video');
                    if (isVideo) {
                        selectedVideoModelKey.value = modelKeyParam;
                        const modelNameParam = getUrlParam('model_name');
                        if (modelNameParam) selectedVideoModelName.value = decodeURIComponent(modelNameParam);
                    } else {
                        selectedImageModelKey.value = modelKeyParam;
                        const modelNameParam = getUrlParam('model_name');
                        if (modelNameParam) selectedImageModel.value = decodeURIComponent(modelNameParam);
                    }
                }

                // LLM 模型参数（Agent 模式）
                const llmModelIdParam = getUrlParam('llm_model_id');
                if (llmModelIdParam && allLLMModels.value.length > 0) {
                    const llmId = parseInt(llmModelIdParam);
                    const llmVendorIdParam = getUrlParam('llm_vendor_id');
                    const llmVendorId = llmVendorIdParam ? parseInt(llmVendorIdParam) : null;
                    let matched = null;
                    if (llmVendorId) {
                        matched = allLLMModels.value.find(m => m.id === llmId && m.vendor_id === llmVendorId);
                    }
                    if (!matched) {
                        matched = allLLMModels.value.find(m => m.id === llmId);
                    }
                    if (matched) {
                        selectedLLMModel.value = matched;
                    }
                }

                // 灵感页“做同款”跳转：仅填入输入框，不自动发送
                const promptParam = getUrlParam('prompt');
                if (promptParam) {
                    inputText.value = decodeURIComponent(promptParam);
                    autoResize();
                }

                // 从灵感页传递的上传媒体文件（通过 sessionStorage）
                try {
                    const hasMedia = getUrlParam('has_media') === '1';
                    if (hasMedia) {
                        const mediaJson = sessionStorage.getItem('inspiration_media');
                        sessionStorage.removeItem('inspiration_media'); // 读取后立即清除
                        if (mediaJson) {
                            const mediaList = JSON.parse(mediaJson);
                            for (const media of mediaList) {
                                if (media.type === 'image' && media.serverUrl) {
                                    // 图片：已有服务器 URL，直接加入
                                    const imgItem = {
                                        file: null,
                                        previewUrl: media.thumbnailUrl || media.serverUrl,
                                        serverUrl: media.serverUrl,
                                        uploading: false,
                                        uploadFailed: false
                                    };
                                    agentImageFiles.value.push(imgItem);
                                    addMediaItem(null, 'image', media.thumbnailUrl || media.serverUrl, {
                                        serverUrl: media.serverUrl,
                                        thumbnailUrl: media.thumbnailUrl,
                                        agentImageItem: imgItem
                                    });
                                } else if (media.type === 'video' && media.serverUrl) {
                                    // 视频：已有服务器 URL
                                    addMediaItem(null, 'video', media.thumbnailUrl || media.serverUrl, {
                                        serverUrl: media.serverUrl,
                                        thumbnailUrl: media.thumbnailUrl
                                    });
                                }
                            }
                            console.log(`[Agent] 从灵感页加载了 ${mediaList.length} 个媒体文件`);
                        }
                    }
                } catch (e) {
                    console.warn('[Agent] 读取灵感页媒体文件失败:', e);
                }

                // 全局点击监听（关闭下拉菜单）
                document.addEventListener('click', onDocumentClick);

                isInitializing.value = false;
            });

            // 返回首页
            function goToHome() {
                window.location.href = '/';
            }

            // 加载 TaskConfig 并初始化模型数据
            async function initTaskConfig() {
                try {
                    if (window.TaskConfig && !window.TaskConfig.isLoaded()) {
                        await window.TaskConfig.load();
                    }
                    if (!window.TaskConfig || !window.TaskConfig.isLoaded()) {
                        console.warn('TaskConfig 未加载，使用默认模型');
                        loadDefaultModels();
                        return;
                    }

                    // 拉取驱动可用状态（失败时保持 {}，filterAvailableModelOptions 视为全部可用）
                    try {
                        const statusResp = await fetch('/api/computing-power-config', {
                            headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                        });
                        if (statusResp.ok) {
                            const statusData = await statusResp.json();
                            if (statusData.success && statusData.data && statusData.data.driver_status) {
                                driverStatus.value = statusData.data.driver_status;
                            }
                        }
                    } catch (e) {
                        console.warn('[驱动状态] 加载失败，模型列表不过滤:', e);
                    }

                    // 按驱动可用状态过滤（无火山引擎驱动时隐藏 Seedream/Seedance 等模型）
                    const availableOpts = (opts) => (window.TaskConfig.filterAvailableModelOptions
                        ? window.TaskConfig.filterAvailableModelOptions(opts, driverStatus.value)
                        : opts);

                    // 获取文生图模型
                    const imgOpts = availableOpts(window.TaskConfig.getModelOptionsForCategory('text_to_image'));
                    allImageModels.value = imgOpts.map((opt, idx) => ({
                        icon: '🖼️',
                        name: opt.label.split(' (')[0],
                        desc: opt.label,
                        key: opt.key,
                        value: opt.value
                    }));

                    const editOpts = availableOpts(window.TaskConfig.getModelOptionsForCategory('image_edit'));
                    allImageEditModels.value = editOpts.map(opt => ({
                        icon: '🖼️',
                        name: opt.label.split(' (')[0],
                        desc: opt.label,
                        key: opt.key,
                        value: opt.value
                    }));

                    // 获取文生视频模型
                    const txtVidOpts = availableOpts(window.TaskConfig.getModelOptionsForCategory('text_to_video'));
                    allTextToVideoModels.value = txtVidOpts.map((opt, idx) => ({
                        icon: '📹',
                        name: opt.label.split(' (')[0],
                        desc: opt.label,
                        key: opt.key,
                        value: opt.value,
                        short_key: opt.short_key || opt.value,
                        track: opt.track || null
                    }));

                    // 获取图生视频模型
                    const imgVidOpts = availableOpts(window.TaskConfig.getModelOptionsForCategory('image_to_video'));
                    allImageToVideoModels.value = imgVidOpts.map((opt, idx) => ({
                        icon: '📹',
                        name: opt.label.split(' (')[0],
                        desc: opt.label,
                        key: opt.key,
                        value: opt.value,
                        short_key: opt.short_key || opt.value,
                        track: opt.track || null,
                        supportedImageModes: opt.supportedImageModes || ['first_last_frame']
                    }));

                    // 加载视频模型配置
                    videoModelConfigs.value = window.TaskConfig.getModelConfigs ? window.TaskConfig.getModelConfigs() : {};
                    await loadMediaPreferenceProfiles();

                    // 恢复用户偏好或默认选中第一个模型
                    if (allImageModels.value.length > 0 && !selectedImageModel.value) {
                        const savedImageModel = localStorage.getItem('marketing_selected_image_model');
                        const savedImageModelKey = localStorage.getItem('marketing_selected_image_model_key');
                        const preferredImageModel = modelForMediaSlot('image.text_to_image', allImageModels.value);

                        if (preferredImageModel) {
                            selectedImageModel.value = preferredImageModel.name;
                            selectedImageModelKey.value = preferredImageModel.key || '';
                        } else if (savedImageModel && allImageModels.value.find(m => m.name === savedImageModel)) {
                            // 恢复用户保存的模型
                            const m = allImageModels.value.find(m => m.name === savedImageModel);
                            selectedImageModel.value = m.name;
                            selectedImageModelKey.value = m.key || '';
                            console.log('[初始化] 恢复用户偏好图片模型:', m.name);
                        } else {
                            // 默认优先选择 Seedream 5.0，没有则选第一个
                            const seedreamModel = allImageModels.value.find(m => m.name.includes('Seedream 5.0') || m.key === 'seedream_5');
                            const m = seedreamModel || allImageModels.value[0];
                            selectedImageModel.value = m.name;
                            selectedImageModelKey.value = m.key || '';
                            console.log('[初始化] 默认选择图片模型:', m.name);
                        }
                        // 同步默认图片模型到后端
                        syncImageModelToBackend(allImageModels.value.find(m => m.name === selectedImageModel.value));
                    }

                    // 恢复用户保存的视频模型偏好（优先从服务端获取，回退到 localStorage）
                    // --- 文生视频模型偏好 ---
                    if (allTextToVideoModels.value.length > 0) {
                        let restoredT2VModel = modelForMediaSlot('video.text_to_video', allTextToVideoModels.value);
                        try {
                            if (!restoredT2VModel && userId.value && worldId.value) {
                                const resp = await fetch(`/api/video-model?category=text_to_video&user_id=${encodeURIComponent(userId.value)}&world_id=${encodeURIComponent(worldId.value)}`, {
                                    headers: { 'Authorization': 'Bearer ' + authToken.value, 'X-User-Id': userId.value }
                                });
                                if (!checkAuthResponse(resp)) return;
                                if (resp.ok) {
                                    const data = await resp.json();
                                    if (data.success && data.current_task_id) {
                                        const task = window.TaskConfig?.getTaskById ? window.TaskConfig.getTaskById(data.current_task_id) : null;
                                        if (task && task.key) {
                                            restoredT2VModel = allTextToVideoModels.value.find(m => m.key === task.key || task.key.startsWith(m.key + '_'));
                                        }
                                    }
                                }
                            }
                        } catch (e) {
                            console.warn('[初始化] 从服务端获取文生视频模型偏好失败:', e);
                        }
                        if (!restoredT2VModel) {
                            const saved = localStorage.getItem('marketing_selected_t2v_model');
                            if (saved) {
                                restoredT2VModel = allTextToVideoModels.value.find(m => m.name === saved);
                            }
                        }
                        if (restoredT2VModel) {
                            selectedVideoModelKey.value = restoredT2VModel.key || '';
                            selectedVideoModelName.value = restoredT2VModel.name;
                            localStorage.setItem('marketing_selected_t2v_model', restoredT2VModel.name);
                            console.log('[初始化] 恢复文生视频模型:', restoredT2VModel.name);
                        } else {
                            const vm = allTextToVideoModels.value[0];
                            selectedVideoModelKey.value = vm.key || '';
                            selectedVideoModelName.value = vm.name;
                            console.log('[初始化] 默认文生视频模型:', vm.name);
                        }
                    }
                    // --- 图生视频模型偏好（预取，上传图片后使用） ---
                    if (allImageToVideoModels.value.length > 0) {
                        const preferredI2VModel = modelForMediaSlot('video.image_to_video', allImageToVideoModels.value);
                        if (preferredI2VModel) {
                            savedImg2VidModelKey.value = preferredI2VModel.key;
                            savedImg2VidModelName.value = preferredI2VModel.name;
                        }
                        try {
                            if (!preferredI2VModel && userId.value && worldId.value) {
                                const resp = await fetch(`/api/video-model?category=image_to_video&user_id=${encodeURIComponent(userId.value)}&world_id=${encodeURIComponent(worldId.value)}`, {
                                    headers: { 'Authorization': 'Bearer ' + authToken.value, 'X-User-Id': userId.value }
                                });
                                if (!checkAuthResponse(resp)) return;
                                if (resp.ok) {
                                    const data = await resp.json();
                                    if (data.success && data.current_task_id) {
                                        const task = window.TaskConfig?.getTaskById ? window.TaskConfig.getTaskById(data.current_task_id) : null;
                                        if (task && task.key) {
                                            const matched = allImageToVideoModels.value.find(m => m.key === task.key || task.key.startsWith(m.key + '_'));
                                            if (matched) {
                                                savedImg2VidModelKey.value = matched.key;
                                                savedImg2VidModelName.value = matched.name;
                                                console.log('[初始化] 预取图生视频模型偏好:', matched.name);
                                            }
                                        }
                                    }
                                }
                            }
                        } catch (e) {
                            console.warn('[初始化] 从服务端获取图生视频模型偏好失败:', e);
                        }
                        if (!savedImg2VidModelKey.value) {
                            const saved = localStorage.getItem('marketing_selected_i2v_model');
                            if (saved) {
                                const matched = allImageToVideoModels.value.find(m => m.name === saved);
                                if (matched) {
                                    savedImg2VidModelKey.value = matched.key;
                                    savedImg2VidModelName.value = matched.name;
                                }
                            }
                        }
                    }

                    // 恢复用户保存的比例偏好
                    const savedRatio = localStorage.getItem('marketing_selected_ratio');
                    if (savedRatio) {
                        selectedRatio.value = savedRatio;
                        hasUserSelectedRatio.value = true;
                        console.log('[初始化] 恢复用户偏好比例:', savedRatio);
                    }

                    // 刷新比例和分辨率
                    taskConfigReady.value = true;
                    refreshModelSettings();

                    // 加载 LLM 模型列表
                    await loadLLMModels();
                } catch (e) {
                    console.error('加载 TaskConfig 失败:', e);
                    loadDefaultModels();
                }
            }

            function getLLMModelSelectionKey(model) {
                if (!model) return '';
                return `${model.id || ''}:${model.vendor_id || ''}`;
            }

            function getLLMVendorPriority(model) {
                const vendorName = String(model?.vendor || '').toLowerCase();
                if (vendorName === 'volcengine') return 0;
                if (vendorName === 'zjt_api') return 1;
                return 2;
            }

            function pickPreferredLLMModel(models) {
                if (!models || models.length === 0) return null;
                return [...models].sort((a, b) => {
                    const priorityDiff = getLLMVendorPriority(a) - getLLMVendorPriority(b);
                    if (priorityDiff !== 0) return priorityDiff;
                    return (a.id || 0) - (b.id || 0);
                })[0];
            }

            // 加载 LLM 模型列表
            async function loadLLMModels() {
                try {
                    const response = await fetch('/api/models?scene=llm.marketing');
                    const data = await response.json();
                    if (data.success && data.models) {
                        llmCatalog.value = data.catalog || null;
                        allLLMModels.value = data.models.map(m => ({
                            id: m.model_id,
                            name: m.name,
                            vendor: m.vendor_name,
                            vendor_id: m.vendor_id,
                            supportsVl: m.supports_vl || false,
                            supportsThinking: m.supports_thinking || false,
                            track: m.track || null,
                            is_default_route: !!m.is_default_route,
                        }));
                        // 恢复用户保存的 LLM 模型偏好
                        const savedLLMModelId = localStorage.getItem('marketing_selected_llm_model_id');
                        const savedLLMVendorId = localStorage.getItem('marketing_selected_llm_vendor_id');
                        if (savedLLMModelId && !selectedLLMModel.value && allLLMModels.value.length > 0) {
                            const savedModelId = parseInt(savedLLMModelId);
                            const savedVendorId = savedLLMVendorId ? parseInt(savedLLMVendorId) : null;
                            let savedModel = null;
                            if (savedVendorId) {
                                savedModel = allLLMModels.value.find(
                                    m => m.id === savedModelId && m.vendor_id === savedVendorId
                                );
                            }
                            if (!savedModel) {
                                savedModel = pickPreferredLLMModel(
                                    allLLMModels.value.filter(m => m.id === savedModelId)
                                );
                            }
                            if (savedModel) {
                                selectedLLMModel.value = savedModel;
                                console.log('[初始化] 恢复用户偏好 LLM 模型:', savedModel.name);
                            }
                        }
                        if (!selectedLLMModel.value && allLLMModels.value.length > 0) {
                            let preferred = null;
                            if (window.ModelCatalog) {
                                const collapsed = window.ModelCatalog.collapseLlmModels(
                                    allLLMModels.value.map((m) => ({
                                        ...m,
                                        vendor_name: m.vendor,
                                        model_id: m.id,
                                    })),
                                    'llm.marketing',
                                    llmCatalog.value,
                                );
                                const route = window.ModelCatalog.findCollapsedByTrack(collapsed, 'value')?.defaultRoute;
                                if (route) {
                                    preferred = allLLMModels.value.find((m) => (
                                        m.name === (route.name || route.model)
                                        && String(m.vendor_id || '') === String(route.vendor_id || '')
                                    ));
                                }
                            }
                            if (!preferred) {
                                preferred = pickPreferredLLMModel(
                                    allLLMModels.value.filter(m => m.name === 'doubao-seed-2-0-lite')
                                );
                            }
                            selectedLLMModel.value = preferred || allLLMModels.value[0];
                        }
                        console.log('[LLM] 加载了', allLLMModels.value.length, '个 LLM 模型');
                    }
                } catch (e) {
                    console.error('[LLM] 加载 LLM 模型列表失败:', e);
                }
            }

            // 默认模型兜底
            function loadDefaultModels() {
                allImageModels.value = [
                    { icon: '🖼️', name: 'Seedream 5.0 Pro', desc: window.t('desc_seedream'), tag: window.t('recommended'), key: 'seedream_5', value: 'seedream_5' },
                    { icon: '🖼️', name: 'GPT IMAGE 2', desc: window.t('desc_dalle3'), tag: '', key: 'gpt_image_2', value: 'gpt_image_2' },
                    { icon: '🖼️', name: '可图 3.0', desc: window.t('desc_kling_image'), tag: '', key: 'kling_image', value: 'kling_image' },
                    { icon: '🖼️', name: '通义万相 3.0', desc: window.t('desc_wanxiang'), tag: '', key: 'wanxiang', value: 'wanxiang' }
                ];
                allImageEditModels.value = [...allImageModels.value];
                allTextToVideoModels.value = [
                    { icon: '📹', name: '可灵 2.0', desc: window.t('desc_kling_text_video'), tag: '', key: 'kling_text_video', value: 'kling_text_video' }
                ];
                allImageToVideoModels.value = [
                    { icon: '📹', name: '可灵 2.0', desc: window.t('desc_kling_video'), tag: window.t('recommended'), key: 'kling_video', value: 'kling_video' },
                    { icon: '📹', name: '通义万相 3.0', desc: window.t('desc_wanxiang_video'), tag: '', key: 'wanxiang_video', value: 'wanxiang_video' }
                ];
                if (!selectedImageModel.value) {
                    const m = allImageModels.value[0];
                    selectedImageModel.value = m.name;
                    selectedImageModelKey.value = m.key || '';
                }
                availableRatios.value = ['auto', '1:1', '16:9', '9:16', '4:3', '3:4'];
                availableResolutions.value = ['auto', '1K', window.t('resolution_2k')];
                selectedRatio.value = '1:1';
                selectedResolution.value = 'auto';
                taskConfigReady.value = true;
            }

            // 根据当前选中模型刷新比例和分辨率
            function refreshModelSettings() {
                if (!window.TaskConfig) return;
                const model = currentModels.value.find(m => m.name === selectedModel.value)
                    || currentModels.value.find(m => m.key && m.key === selectedModelKey.value);
                const modelKey = (model && model.key) || selectedModelKey.value;
                if (!modelKey) return;
                if (model && model.key) selectedModelKey.value = model.key;

                // 获取比例选项；空列表表示该模型不提供比例选择，不要回落到默认档
                const ratios = window.TaskConfig.getRatioOptions(modelKey);
                availableRatios.value = Array.isArray(ratios) ? ratios.slice() : [];
                if (availableRatios.value.length) {
                    const defaultRatio = window.TaskConfig.getDefaultRatio
                        ? window.TaskConfig.getDefaultRatio(modelKey)
                        : availableRatios.value[0];
                    const preferredDefaultRatio = availableRatios.value.includes(defaultRatio)
                        ? defaultRatio
                        : availableRatios.value[0];
                    if (!hasUserSelectedRatio.value && preferredDefaultRatio) {
                        selectedRatio.value = preferredDefaultRatio;
                    } else if (!availableRatios.value.includes(selectedRatio.value)) {
                        selectedRatio.value = preferredDefaultRatio;
                    }
                }

                if (isVideoMode.value) {
                    ensureSelectedVideoResolution();
                } else {
                    // 获取图片分辨率选项；空列表表示该模型不提供分辨率选择
                    const sizes = window.TaskConfig.getSizeOptions(modelKey) || [];
                    if (sizes.length === 0) {
                        availableResolutions.value = [];
                    } else {
                        const mappedSizes = sizes.map(s => {
                            const upper = String(s || '').trim().toUpperCase();
                            if (upper === '1K') return '1K';
                            if (upper === '2K') return window.t('resolution_2k');
                            if (upper === '4K') return window.t('resolution_4k');
                            return upper || s;
                        });
                        availableResolutions.value = ['auto', ...mappedSizes];
                    }
                    if (availableResolutions.value.length && !availableResolutions.value.includes(selectedResolution.value)) {
                        selectedResolution.value = 'auto';
                    }
                }

                // 视频模式下更新默认时长（videoModelConfigs 使用简短 key）
                if (isVideoMode.value) {
                    const shortKey = model
                        ? model.value
                        : String(modelKey).split('_image_to_video')[0].split('_text_to_video')[0];
                    const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                    if (config && config.durations && config.durations.length > 0) {
                        if (selectedDuration.value !== 'auto' && !config.durations.includes(selectedDuration.value)) {
                            selectedDuration.value = config.default_duration || config.durations[0];
                        }
                    }
                }
            }

            // 文件上传处理
            function triggerUpload() {
                if (fileInputRef.value) {
                    fileInputRef.value.click();
                }
            }

            // 文件选择入口：统一委托 processSelectedFiles（粘贴/选择共用同一校验链路）
            function handleFileChange(e) {
                processSelectedFiles(e.target.files);
                if (fileInputRef.value) fileInputRef.value.value = '';
            }

            // 统一处理用户选择的媒体文件（图片/视频/音频）：文件选择、拖拽、剪贴板粘贴共用
            function processSelectedFiles(files) {
                if (!files || files.length === 0) return;
                // Agent 对话模式：支持多图 + 多视频上传
                const isAgentChatMode = selectedType.value === 'agent' && mediaType.value !== 'video';
                if (isAgentChatMode) {
                    const filesToProcess = Array.from(files);
                    // 分离图片、视频和音频
                    const imageFiles = filesToProcess.filter(f => f.type.startsWith('image/'));
                    const videoFiles = filesToProcess.filter(f => f.type.startsWith('video/'));
                    const audioFiles = filesToProcess.filter(f => f.type.startsWith('audio/'));
                    const otherFiles = filesToProcess.filter(f => !f.type.startsWith('image/') && !f.type.startsWith('video/') && !f.type.startsWith('audio/'));
                    otherFiles.forEach(f => showError(window.t('file_not_media', {name: f.name})));

                    // 处理图片（最多 9 张）
                    const remainingImageSlots = AGENT_IMAGE_MAX_COUNT - agentImageFiles.value.length;
                    if (imageFiles.length > 0 && remainingImageSlots <= 0) {
                        showError(window.t('max_images', {max: AGENT_IMAGE_MAX_COUNT}));
                    }
                    const ALLOWED_IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.jfif', '.png', '.gif', '.webp'];
                    const validImageFiles = imageFiles.slice(0, Math.max(0, remainingImageSlots)).filter(file => {
                        // 格式校验
                        const ext = '.' + (file.name.split('.').pop() || '').toLowerCase();
                        if (!ALLOWED_IMAGE_EXTENSIONS.includes(ext)) {
                            showError(window.t('unsupported_image_format', { name: file.name, formats: 'JPG, JPEG, JFIF, PNG, GIF, WebP' }));
                            return false;
                        }
                        if (file.size > maxImageSizeMB.value * 1024 * 1024) {
                            showError(window.t('file_too_large', { name: file.name, size: maxImageSizeMB.value }));
                            return false;
                        }
                        return true;
                    });
                    if (imageFiles.length > remainingImageSlots && remainingImageSlots > 0) {
                        showError(window.t('upload_limit_reached', { remaining: remainingImageSlots, max: AGENT_IMAGE_MAX_COUNT }));
                    }
                    validImageFiles.forEach(file => {
                        const previewUrl = URL.createObjectURL(file);
                        queueAgentImageUpload(file, previewUrl);
                    });
                    if (validImageFiles.length > 0) {
                        const last = agentImageFiles.value[agentImageFiles.value.length - 1];
                        uploadedImageFile.value = last.file;
                        uploadedImageUrl.value = last.previewUrl;
                        hasUploadedImage.value = true;
                        refreshModelSettings();
                    }

                    // 处理视频（最多 3 个，总时长不超过限制）
                    if (videoFiles.length > 0) {
                        const remainingVideoSlots = AGENT_VIDEO_MAX_COUNT - agentVideoFiles.value.length;
                        if (remainingVideoSlots <= 0) {
                            showError(window.t('max_videos', {max: AGENT_VIDEO_MAX_COUNT}));
                        } else {
                            (async () => {
                                const currentTotalDuration = agentVideoFiles.value.reduce((sum, v) => sum + (v.duration || 0), 0);
                                let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;

                                if (remainingDuration <= 0) {
                                    showError(window.t('video_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                                    return;
                                }

                                const sizeFiltered = videoFiles.slice(0, remainingVideoSlots).filter(file => {
                                    if (file.size > maxVideoSizeMB.value * 1024 * 1024) {
                                        showError(window.t('file_too_large', {name: file.name, size: maxVideoSizeMB.value}));
                                        return false;
                                    }
                                    return true;
                                });
                                if (videoFiles.length > remainingVideoSlots) {
                                    showError(window.t('video_upload_limit_reached', {remaining: remainingVideoSlots, max: AGENT_VIDEO_MAX_COUNT}));
                                }

                                for (const file of sizeFiltered) {
                                    if (remainingDuration <= 0) {
                                        showError(window.t('video_duration_limit_name_skipped', {dur: effectiveUploadDurationLimit.value, name: file.name}));
                                        break;
                                    }
                                    let fileDuration = effectiveUploadDurationLimit.value;
                                    try {
                                        const info = await VIDEO_COMPRESSOR.getVideoResolution(file);
                                        fileDuration = info.duration || 0;
                                    } catch (e) { /* 无法读取时按最大值预留 */ }
                                    if (fileDuration > remainingDuration) {
                                        showError(window.t('name_exceeds_remaining_duration', {name: file.name, dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                                        continue;
                                    }
                                    processVideoFile(file, fileDuration);
                                    remainingDuration -= fileDuration;
                                }
                            })();
                        }
                    }

                    // 处理音频（最多 5 个，总时长不超过模型上限，随所选模型动态）
                    if (audioFiles.length > 0) {
                        const remainingAudioSlots = AGENT_AUDIO_MAX_COUNT - agentAudioFiles.value.length;
                        if (remainingAudioSlots <= 0) {
                            showError(window.t('max_audios', {max: AGENT_AUDIO_MAX_COUNT}));
                        } else {
                            (async () => {
                                const currentTotalDuration = agentAudioFiles.value.reduce((sum, a) => sum + (a.duration || 0), 0);
                                let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;

                                if (remainingDuration <= 0) {
                                    showError(window.t('audio_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                                    return;
                                }

                                const validAudioFiles = audioFiles.slice(0, remainingAudioSlots);
                                if (audioFiles.length > remainingAudioSlots) {
                                    showError(window.t('audio_upload_limit_reached', {remaining: remainingAudioSlots, max: AGENT_AUDIO_MAX_COUNT}));
                                }

                                for (const file of validAudioFiles) {
                                    if (file.size > 20 * 1024 * 1024) {
                                        showError(window.t('audio_file_too_large', {name: file.name}));
                                        continue;
                                    }
                                    if (remainingDuration <= 0) {
                                        showError(window.t('audio_duration_limit_name_skipped', {dur: effectiveUploadDurationLimit.value, name: file.name}));
                                        break;
                                    }
                                    let fileDuration = 0;
                                    try {
                                        fileDuration = await getAudioDuration(file);
                                    } catch (e) { /* 无法读取时长 */ }
                                    if (fileDuration > remainingDuration) {
                                        showError(window.t('audio_name_exceeds_remaining_duration', {name: file.name, dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                                        continue;
                                    }
                                    processAudioFile(file, fileDuration);
                                    remainingDuration -= fileDuration;
                                }
                            })();
                        }
                    }

                    return;
                }
                // 其他模式只取第一个文件
                const file = files[0];
                if (!file) return;
                // 校验：接受图片、视频和音频
                if (!file.type.startsWith('image/') && !file.type.startsWith('video/') && !file.type.startsWith('audio/')) {
                    showError(window.t('please_upload_image'));
                    return;
                }
                // 图片生成模式：只允许上传图片
                if (selectedType.value === 'image') {
                    if (!file.type.startsWith('image/')) {
                        showError(window.t('image_mode_only_images'));
                        return;
                    }
                }
                // 视频文件：走 processVideoFile 流程
                if (file.type.startsWith('video/')) {
                    if (file.size > maxVideoSizeMB.value * 1024 * 1024) {
                        showError(window.t('video_size_limit', {size: maxVideoSizeMB.value}));
                        return;
                    }
                    (async () => {
                        const currentTotalDuration = agentVideoFiles.value.reduce((sum, v) => sum + (v.duration || 0), 0);
                        let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;
                        if (remainingDuration <= 0) {
                            showError(window.t('video_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                            return;
                        }
                        let fileDuration = effectiveUploadDurationLimit.value;
                        try {
                            const info = await VIDEO_COMPRESSOR.getVideoResolution(file);
                            fileDuration = info.duration || 0;
                        } catch (e) { /* 无法读取时按最大值预留 */ }
                        if (fileDuration > remainingDuration) {
                            showError(window.t('video_exceeds_remaining_duration', {dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                            return;
                        }
                        processVideoFile(file, fileDuration);
                    })();
                    return;
                }
                // 音频文件：走 processAudioFile 流程
                if (file.type.startsWith('audio/')) {
                    // 图片生成模式不允许音频
                    if (selectedType.value === 'image') {
                        showError(window.t('image_mode_only_images'));
                        return;
                    }
                    if (file.size > 20 * 1024 * 1024) {
                        showError(window.t('audio_size_limit'));
                        return;
                    }
                    (async () => {
                        const currentTotalDuration = agentAudioFiles.value.reduce((sum, a) => sum + (a.duration || 0), 0);
                        let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;
                        if (remainingDuration <= 0) {
                            showError(window.t('audio_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                            return;
                        }
                        let fileDuration = 0;
                        try {
                            fileDuration = await getAudioDuration(file);
                        } catch (e) { /* 无法读取时长 */ }
                        if (fileDuration > remainingDuration) {
                            showError(window.t('audio_exceeds_remaining_duration', {dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                            return;
                        }
                        processAudioFile(file, fileDuration);
                    })();
                    return;
                }
                // 以下为图片处理逻辑
                // 前端预检查文件格式
                const ALLOWED_IMAGE_EXTENSIONS_SINGLE = ['.jpg', '.jpeg', '.jfif', '.png', '.gif', '.webp'];
                const imgExt = '.' + (file.name.split('.').pop() || '').toLowerCase();
                if (!ALLOWED_IMAGE_EXTENSIONS_SINGLE.includes(imgExt)) {
                    showError(window.t('unsupported_image_format', { name: file.name, formats: 'JPG, JPEG, JFIF, PNG, GIF, WebP' }));
                    return;
                }
                // 前端预检查文件大小
                if (file.size > maxImageSizeMB.value * 1024 * 1024) {
                    showError(window.t('image_size_limit', { size: maxImageSizeMB.value }));
                    return;
                }
                const isVideoModeVal = selectedType.value === 'video' ||
                                    (selectedType.value === 'agent' && mediaType.value === 'video');
                // 首尾帧模式下，不支持尾帧的模型只允许1张图片
                if (isVideoModeVal && videoImageMode.value === 'first_last_frame' && !supportsLastFrame.value) {
                    const imageCount = mediaItems.value.filter(m => m.type === 'image').length;
                    if (imageCount >= 1) {
                        showError(window.t('single_image_no_tail'));
                        return;
                    }
                }
                // 首尾帧模式下，已有主图时，第二张作为尾帧
                if (isVideoModeVal && videoImageMode.value === 'first_last_frame' && hasUploadedImage.value) {
                    if (referenceImageFiles.value.length >= 1) {
                        showError(window.t('first_last_max_2'));
                        return;
                    }
                    const refUrl = URL.createObjectURL(file);
                    const imgItem = selectedType.value === 'agent'
                        ? queueAgentImageUpload(file, refUrl)
                        : null;
                    referenceImageFiles.value.push({
                        file: file,
                        url: refUrl,
                        agentImageItem: imgItem
                    });
                    if (!imgItem) addMediaItem(file, 'image', refUrl);
                    return;
                }
                // 视频+全能参考/智能适配模式下，已有主图时添加为参考图
                if (isVideoModeVal && ['multi_reference', 'auto'].includes(videoImageMode.value) && hasUploadedImage.value) {
                    // 参考图名额 = 当前模型上限 - 主图 1 张（与 handleReferenceFileChange 口径一致）
                    const maxRefImages = maxImageCount.value - 1;
                    if (referenceImageFiles.value.length >= maxRefImages) {
                        showError(window.t('video_image_mode_max_n', { max: maxImageCount.value }));
                        return;
                    }
                    const refUrl = URL.createObjectURL(file);
                    const imgItem = selectedType.value === 'agent'
                        ? queueAgentImageUpload(file, refUrl)
                        : null;
                    referenceImageFiles.value.push({
                        file: file,
                        url: refUrl,
                        agentImageItem: imgItem
                    });
                    // 同步到 mediaItems
                    if (!imgItem) addMediaItem(file, 'image', refUrl);
                    return;
                }
                // 保存原始 File 对象并生成本地预览 URL
                uploadedImageFile.value = file;
                const previewUrl = URL.createObjectURL(file);
                uploadedImageUrl.value = previewUrl;
                hasUploadedImage.value = true;
                // 同步到 mediaItems
                addMediaItem(file, 'image', previewUrl, { uploading: true });
                // 切换模型后刷新设置
                refreshModelSettings();

                // 上传到服务器获取 HTTP URL（所有模式统一）
                uploadedImageServerUrl.value = '';
                const formData = new FormData();
                formData.append('file', file);
                formData.append('session_id', currentSessionId.value || 'temp');
                if (authToken.value) formData.append('auth_token', authToken.value);
                fetch('/api/upload-agent-image', {
                    method: 'POST',
                    body: formData,
                    headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                }).then(resp => resp.json()).then(data => {
                    if (data.success && data.url) {
                        uploadedImageServerUrl.value = data.url;
                        const item = mediaItems.value.find(m => m.fileUrl === previewUrl);
                        if (item) {
                            item.serverUrl = data.url;
                            item.fileUrl = data.url;
                            item.thumbnailUrl = data.thumbnail_url || data.url;
                            item.uploading = false;
                            item.uploadFailed = false;
                            mediaItems.value = [...mediaItems.value];
                        }
                        console.log('图片上传成功:', data.url, '缩略图:', data.thumbnail_url);
                    } else {
                        console.error('图片上传失败:', data.error);
                        if (previewUrl?.startsWith('blob:')) URL.revokeObjectURL(previewUrl);
                        removeMediaItemByFileUrl(previewUrl);
                        clearSingleImageState(previewUrl);
                        showError(data.error || window.t('upload_failed_retry'));
                    }
                }).catch(err => {
                    console.error('图片上传异常:', err);
                    if (previewUrl?.startsWith('blob:')) URL.revokeObjectURL(previewUrl);
                    removeMediaItemByFileUrl(previewUrl);
                    clearSingleImageState(previewUrl);
                    showError(window.t('upload_error_retry'));
                });
            }

            // Agent 模式：上传图片到服务器获取 HTTP URL
            async function uploadAgentImage(file, imgItem) {
                try {
                    const formData = new FormData();
                    formData.append('file', file);
                    formData.append('session_id', currentSessionId.value || 'temp');
                    if (authToken.value) formData.append('auth_token', authToken.value);
                    const resp = await fetch('/api/upload-agent-image', {
                        method: 'POST',
                        body: formData,
                        headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (data.success && data.url) {
                        imgItem.serverUrl = data.url;
                        imgItem.thumbnailUrl = data.thumbnail_url || data.url;
                        imgItem.uploading = false;
                        imgItem.uploadFailed = false;
                        syncMediaItemUploadState(imgItem, data.url, data.thumbnail_url, false, false);
                        console.log('[Agent] 图片上传成功:', data.url, '缩略图:', data.thumbnail_url);
                    } else {
                        imgItem.uploading = false;
                        console.error('[Agent] 图片上传失败:', data.error);
                        if (imgItem.previewUrl?.startsWith('blob:')) URL.revokeObjectURL(imgItem.previewUrl);
                        const idx = agentImageFiles.value.indexOf(imgItem);
                        if (idx >= 0) agentImageFiles.value.splice(idx, 1);
                        const mediaItem = mediaItems.value.find(m => m.agentImageItem === imgItem || m.fileUrl === imgItem.previewUrl);
                        if (mediaItem) removeMediaItem(mediaItem.id);
                        updateAgentImageState();
                        showError(data.error || window.t('upload_failed_retry'));
                    }
                } catch (err) {
                    imgItem.uploading = false;
                    console.error('[Agent] 图片上传异常:', err);
                    if (imgItem.previewUrl?.startsWith('blob:')) URL.revokeObjectURL(imgItem.previewUrl);
                    const idx = agentImageFiles.value.indexOf(imgItem);
                    if (idx >= 0) agentImageFiles.value.splice(idx, 1);
                    const mediaItem = mediaItems.value.find(m => m.agentImageItem === imgItem || m.fileUrl === imgItem.previewUrl);
                    if (mediaItem) removeMediaItem(mediaItem.id);
                    updateAgentImageState();
                    showError(window.t('upload_error_retry'));
                }
            }

            function queueAgentImageUpload(file, previewUrl) {
                const imgItem = { file, previewUrl, serverUrl: null, uploading: true, uploadFailed: false };
                agentImageFiles.value.push(imgItem);
                addMediaItem(file, 'image', previewUrl, { uploading: true, agentImageItem: imgItem });
                uploadAgentImage(file, imgItem);
                return imgItem;
            }

            function syncMediaItemUploadState(imgItem, serverUrl, thumbnailUrl, uploading, uploadFailed) {
                const item = mediaItems.value.find(m => m.agentImageItem === imgItem || m.previewUrl === imgItem.previewUrl || m.fileUrl === imgItem.previewUrl);
                if (!item) return;
                if (serverUrl) {
                    item.serverUrl = serverUrl;  // 原图 URL
                    item.fileUrl = serverUrl;    // 向后兼容
                    item.thumbnailUrl = thumbnailUrl || serverUrl;  // 缩略图 URL
                    const ref = referenceImageFiles.value.find(ref => ref.agentImageItem === imgItem || ref.url === imgItem.previewUrl);
                    if (ref) ref.url = serverUrl;
                }
                item.uploading = uploading;
                item.uploadFailed = uploadFailed;
                mediaItems.value = [...mediaItems.value];
            }

            // 截取视频首帧作为缩略图
            function captureVideoFirstFrame(file) {
                return new Promise((resolve) => {
                    const video = document.createElement('video');
                    video.preload = 'metadata';
                    video.muted = true;
                    video.playsInline = true;
                    video.onloadeddata = () => {
                        video.currentTime = 0.1;
                    };
                    video.onseeked = () => {
                        const canvas = document.createElement('canvas');
                        canvas.width = 48;
                        canvas.height = 48;
                        const ctx = canvas.getContext('2d');
                        const scale = Math.max(48 / video.videoWidth, 48 / video.videoHeight);
                        const w = video.videoWidth * scale;
                        const h = video.videoHeight * scale;
                        ctx.drawImage(video, (48 - w) / 2, (48 - h) / 2, w, h);
                        URL.revokeObjectURL(video.src);
                        resolve(canvas.toDataURL('image/jpeg', 0.6));
                    };
                    video.onerror = () => {
                        URL.revokeObjectURL(video.src);
                        resolve(null);
                    };
                    video.src = URL.createObjectURL(file);
                });
            }

            // 获取音频时长（秒）
            function getAudioDuration(file) {
                return new Promise((resolve) => {
                    const audio = new Audio();
                    audio.preload = 'metadata';
                    const url = URL.createObjectURL(file);
                    audio.onloadedmetadata = () => {
                        URL.revokeObjectURL(url);
                        resolve(audio.duration || 0);
                    };
                    audio.onerror = () => {
                        URL.revokeObjectURL(url);
                        resolve(0);
                    };
                    audio.src = url;
                });
            }

            // Agent 模式：处理音频文件（上传）
            async function processAudioFile(file, duration) {
                const previewUrl = URL.createObjectURL(file);
                const audioItem = {
                    file,
                    previewUrl,
                    serverUrl: null,
                    uploading: true,
                    uploadFailed: false,
                    duration: duration || 0
                };
                agentAudioFiles.value.push(audioItem);
                addMediaItem(file, 'audio', previewUrl, { uploading: true, agentAudioItem: audioItem });

                try {
                    await uploadAgentAudio(file, audioItem);
                } catch (e) {
                    console.error('音频处理失败:', e);
                    audioItem.uploading = false;
                    audioItem.uploadFailed = true;
                    const mediaItem = mediaItems.value.find(m => m.agentAudioItem === audioItem || m.fileUrl === audioItem.previewUrl);
                    if (mediaItem) {
                        mediaItem.uploading = false;
                        mediaItem.uploadFailed = true;
                        mediaItems.value = [...mediaItems.value];
                    }
                    showError(window.t('audio_processing_failed'));
                }
            }

            // Agent 模式：上传音频到服务器
            async function uploadAgentAudio(file, audioItem) {
                try {
                    const formData = new FormData();
                    formData.append('file', file);
                    formData.append('session_id', currentSessionId.value || 'temp');
                    if (authToken.value) formData.append('auth_token', authToken.value);

                    const resp = await fetch('/api/upload-agent-audio', {
                        method: 'POST',
                        body: formData,
                        headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (data.success && data.url) {
                        audioItem.serverUrl = data.url;
                        audioItem.uploading = false;
                        audioItem.uploadFailed = false;
                        const mediaItem = mediaItems.value.find(m => m.agentAudioItem === audioItem || m.fileUrl === audioItem.previewUrl);
                        if (mediaItem) {
                            mediaItem.serverUrl = data.url;
                            mediaItem.fileUrl = data.url;
                            mediaItem.uploading = false;
                            mediaItem.uploadFailed = false;
                            mediaItems.value = [...mediaItems.value];
                        }
                        console.log('音频上传成功:', data.url);
                    } else {
                        audioItem.uploading = false;
                        audioItem.uploadFailed = true;
                        const mediaItem = mediaItems.value.find(m => m.agentAudioItem === audioItem || m.fileUrl === audioItem.previewUrl);
                        if (mediaItem) {
                            mediaItem.uploading = false;
                            mediaItem.uploadFailed = true;
                            mediaItems.value = [...mediaItems.value];
                        }
                        showError(data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_98a0015f299f") : "音频上传失败"));
                    }
                } catch (e) {
                    audioItem.uploading = false;
                    audioItem.uploadFailed = true;
                    const mediaItem = mediaItems.value.find(m => m.agentAudioItem === audioItem || m.fileUrl === audioItem.previewUrl);
                    if (mediaItem) {
                        mediaItem.uploading = false;
                        mediaItem.uploadFailed = true;
                        mediaItems.value = [...mediaItems.value];
                    }
                    throw e;
                }
            }

            // Agent 模式：处理视频文件（压缩 + 上传）
            async function processVideoFile(file, maxDurationForThis) {
                const previewUrl = URL.createObjectURL(file);
                const vidItem = {
                    file,
                    previewUrl,
                    serverUrl: null,
                    uploading: false,
                    uploadFailed: false,
                    compressing: false,
                    compressProgress: 0,
                    originalSize: file.size,
                    compressedSize: null,
                    duration: 0,
                    agentVideoItem: null
                };
                vidItem.agentVideoItem = vidItem;
                agentVideoFiles.value.push(vidItem);
                const thumbnailUrl = await captureVideoFirstFrame(file);
                vidItem.thumbnailUrl = thumbnailUrl;
                addMediaItem(file, 'video', previewUrl, { uploading: true, agentVideoItem: vidItem, thumbnailUrl });

                try {
                    let uploadFile = file;
                    // 前端压缩（如果需要）
                    if (typeof VIDEO_COMPRESSOR !== 'undefined') {
                        vidItem.compressing = true;
                        const effectiveMaxDuration = maxDurationForThis || effectiveUploadDurationLimit.value;
                        const compressVideo = VIDEO_COMPRESSOR.compressVideoForReference || VIDEO_COMPRESSOR.compressVideoTo480p;
                        if (typeof compressVideo !== 'function') {
                            throw new Error('VIDEO_COMPRESSOR missing reference video compression method');
                        }
                        const result = await compressVideo.call(VIDEO_COMPRESSOR, file, (p) => {
                            vidItem.compressProgress = p;
                        }, effectiveMaxDuration);
                        vidItem.compressing = false;
                        vidItem.duration = result.info?.outputDuration || result.info?.duration || 0;
                        if (result.truncated) {
                            console.log(`[Agent] 视频 "${file.name}" 已截断至 ${effectiveMaxDuration}s`);
                        }
                        if (result.compressed) {
                            vidItem.compressedSize = result.blob.size;
                            const ext = result.info.outputType === 'video/mp4' ? '.mp4' : '.webm';
                            uploadFile = new File([result.blob], 'compressed' + ext, { type: result.blob.type });
                            console.log(`[Agent] 视频压缩: ${(file.size/1024/1024).toFixed(1)}MB → ${(result.blob.size/1024/1024).toFixed(1)}MB`);
                        }
                    } else {
                        vidItem.duration = maxDurationForThis || effectiveUploadDurationLimit.value;
                    }

                    vidItem.uploading = true;
                    await uploadAgentVideo(uploadFile, vidItem);
                } catch (err) {
                    console.error('[Agent] 视频处理失败:', err);
                    vidItem.compressing = false;
                    vidItem.uploading = false;
                    vidItem.uploadFailed = true;
                    // 更新 mediaItem 状态
                    const mediaItem = mediaItems.value.find(m => m.agentVideoItem === vidItem || m.fileUrl === vidItem.previewUrl);
                    if (mediaItem) {
                        mediaItem.uploading = false;
                        mediaItem.uploadFailed = true;
                        mediaItems.value = [...mediaItems.value];
                    }
                    showError(window.t('video_processing_failed'));
                }
            }

            // Agent 模式：上传视频到服务器
            async function uploadAgentVideo(file, vidItem) {
                try {
                    const formData = new FormData();
                    formData.append('file', file);
                    formData.append('session_id', currentSessionId.value || 'temp');
                    if (authToken.value) formData.append('auth_token', authToken.value);
                    const resp = await fetch('/api/upload-agent-video', {
                        method: 'POST',
                        body: formData,
                        headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (data.success && data.url) {
                        vidItem.serverUrl = data.url;
                        vidItem.uploading = false;
                        vidItem.uploadFailed = false;
                        // 更新 mediaItem 状态
                        const mediaItem = mediaItems.value.find(m => m.agentVideoItem === vidItem || m.fileUrl === vidItem.previewUrl);
                        if (mediaItem) {
                            mediaItem.serverUrl = data.url;
                            mediaItem.fileUrl = data.url;
                            mediaItem.uploading = false;
                            mediaItem.uploadFailed = false;
                            mediaItems.value = [...mediaItems.value];
                        }
                        console.log('[Agent] 视频上传成功:', data.url);
                    } else {
                        vidItem.uploading = false;
                        vidItem.uploadFailed = true;
                        console.error('[Agent] 视频上传失败:', data.error);
                        const mediaItem = mediaItems.value.find(m => m.agentVideoItem === vidItem || m.fileUrl === vidItem.previewUrl);
                        if (mediaItem) {
                            mediaItem.uploading = false;
                            mediaItem.uploadFailed = true;
                            mediaItems.value = [...mediaItems.value];
                        }
                        showError(window.t('video_upload_failed_retry'));
                    }
                } catch (err) {
                    vidItem.uploading = false;
                    vidItem.uploadFailed = true;
                    console.error('[Agent] 视频上传异常:', err);
                    const mediaItem = mediaItems.value.find(m => m.agentVideoItem === vidItem || m.fileUrl === vidItem.previewUrl);
                    if (mediaItem) {
                        mediaItem.uploading = false;
                        mediaItem.uploadFailed = true;
                        mediaItems.value = [...mediaItems.value];
                    }
                    showError(window.t('video_upload_error_retry'));
                }
            }

            // Agent 模式：删除单个视频
            function removeAgentVideo(index) {
                const removed = agentVideoFiles.value[index];
                if (!removed) return;
                if (removed.previewUrl && removed.previewUrl.startsWith('blob:')) {
                    URL.revokeObjectURL(removed.previewUrl);
                }
                // 从 mediaItems 中移除
                const mediaItem = mediaItems.value.find(m => m.agentVideoItem === removed || m.fileUrl === removed.previewUrl || m.fileUrl === removed.serverUrl);
                if (mediaItem) removeMediaItem(mediaItem.id);
                agentVideoFiles.value.splice(index, 1);
            }

            // 等待所有视频上传完成
            async function waitForAgentVideosUploaded(timeoutMs) {
                const allVideosReady = () => mediaItems.value.filter(m => m.type === 'video').every(v => !v.uploading && !v.compressing);
                if (allVideosReady()) return true;
                return new Promise(resolve => {
                    const startTime = Date.now();
                    const check = trackedSetInterval(() => {
                        if (allVideosReady()) {
                            clearInterval(check);
                            resolve(true);
                        } else if (Date.now() - startTime > timeoutMs) {
                            clearInterval(check);
                            resolve(false);
                        }
                    }, 500);
                });
            }

            // 上传失败自动清理辅助函数
            function removeMediaItemByFileUrl(fileUrl) {
                const item = mediaItems.value.find(m => m.fileUrl === fileUrl);
                if (item) removeMediaItem(item.id);
            }

            function clearSingleImageState(previewUrl) {
                if (uploadedImageUrl.value === previewUrl) {
                    uploadedImageUrl.value = '';
                    uploadedImageFile.value = null;
                    uploadedImageServerUrl.value = '';
                    hasUploadedImage.value = false;
                }
            }

            function updateAgentImageState() {
                if (selectedType.value === 'agent' && mediaType.value === 'video') {
                    hasUploadedImage.value = !!(uploadedImageFile.value || getUploadedImageServerUrl());
                } else if (agentImageFiles.value.length > 0) {
                    const last = agentImageFiles.value[agentImageFiles.value.length - 1];
                    uploadedImageUrl.value = last.previewUrl;
                    uploadedImageFile.value = last.file;
                    hasUploadedImage.value = true;
                } else {
                    hasUploadedImage.value = false;
                    uploadedImageUrl.value = '';
                    uploadedImageFile.value = null;
                }
            }

            // Agent 模式：删除单张图片
            function removeAgentImage(index) {
                const removed = agentImageFiles.value[index];
                if (!removed) return;
                // 释放 Blob URL
                if (removed.previewUrl && removed.previewUrl.startsWith('blob:')) {
                    URL.revokeObjectURL(removed.previewUrl);
                }
                // 从 mediaItems 中移除
                if (removed.previewUrl) {
                    const item = mediaItems.value.find(m => m.agentImageItem === removed || m.fileUrl === removed.previewUrl || m.fileUrl === removed.serverUrl);
                    if (item) removeMediaItem(item.id);
                }
                agentImageFiles.value.splice(index, 1);
                // 如果还有图片，更新主图状态为最后一张
                updateAgentImageState();
            }

            function clearUploadedImage() {
                // 从 mediaItems 中移除与当前主图 URL 匹配的记录
                if (uploadedImageUrl.value) {
                    const mainImage = mediaItems.value.find(m => m.fileUrl === uploadedImageUrl.value);
                    if (mainImage) removeMediaItem(mainImage.id);
                }
                // 清理尾帧/参考图
                referenceImageFiles.value.forEach(ref => {
                    const refItem = mediaItems.value.find(m => m.fileUrl === ref.url);
                    if (refItem) removeMediaItem(refItem.id);
                });
                referenceImageFiles.value = [];
                // 清理 Agent 模式多图
                agentImageFiles.value.forEach(img => {
                    if (img.previewUrl) {
                        if (img.previewUrl.startsWith('blob:')) URL.revokeObjectURL(img.previewUrl);
                        const item = mediaItems.value.find(m => m.agentImageItem === img || m.fileUrl === img.previewUrl || m.fileUrl === img.serverUrl);
                        if (item) removeMediaItem(item.id);
                    }
                });
                agentImageFiles.value = [];
                // 清理 Agent 模式视频
                agentVideoFiles.value.forEach(vid => {
                    if (vid.previewUrl && vid.previewUrl.startsWith('blob:')) {
                        URL.revokeObjectURL(vid.previewUrl);
                        const item = mediaItems.value.find(m => m.agentVideoItem === vid || m.fileUrl === vid.previewUrl || m.fileUrl === vid.serverUrl);
                        if (item) removeMediaItem(item.id);
                    }
                });
                agentVideoFiles.value = [];
                agentAudioFiles.value = [];
                hasUploadedImage.value = false;
                uploadedImageUrl.value = '';
                uploadedImageFile.value = null;
                uploadedImageServerUrl.value = '';
                if (fileInputRef.value) fileInputRef.value.value = '';
                refreshModelSettings();
            }

            // 参考图上传（全能参考模式）
            function triggerReferenceUpload() {
                if (referenceInputRef.value) {
                    referenceInputRef.value.click();
                }
            }

            function handleReferenceFileChange(e) {
                const files = Array.from(e.target.files || []);
                if (files.length === 0) return;
                const maxRef = maxImageCount.value - (hasUploadedImage.value ? 1 : 0);
                const remaining = maxRef - referenceImageFiles.value.length;
                if (remaining <= 0) {
                    showError(window.t('video_image_mode_max_n', { max: maxImageCount.value }));
                    if (referenceInputRef.value) referenceInputRef.value.value = '';
                    return;
                }
                const ALLOWED_IMAGE_EXTENSIONS_REF = ['.jpg', '.jpeg', '.jfif', '.png', '.gif', '.webp'];
                const toAdd = files.slice(0, remaining).filter(f => {
                    if (!f.type.startsWith('image/')) return false;
                    const ext = '.' + (f.name.split('.').pop() || '').toLowerCase();
                    if (!ALLOWED_IMAGE_EXTENSIONS_REF.includes(ext)) {
                        showError(window.t('unsupported_image_format', { name: f.name, formats: 'JPG, JPEG, JFIF, PNG, GIF, WebP' }));
                        return false;
                    }
                    return true;
                });
                toAdd.forEach(file => {
                    const refUrl = URL.createObjectURL(file);
                    const imgItem = selectedType.value === 'agent'
                        ? queueAgentImageUpload(file, refUrl)
                        : null;
                    referenceImageFiles.value.push({
                        file: file,
                        url: refUrl,
                        agentImageItem: imgItem
                    });
                    if (!imgItem) addMediaItem(file, 'image', refUrl);
                });
                if (referenceInputRef.value) referenceInputRef.value.value = '';
            }

            function removeReferenceImage(index) {
                const removed = referenceImageFiles.value[index];
                referenceImageFiles.value.splice(index, 1);
                // 同步移除 mediaItems 中对应的参考图
                if (removed && removed.url) {
                    const item = mediaItems.value.find(m => m.fileUrl === removed.url);
                    if (item) removeMediaItem(item.id);
                }
            }

            function clearReferenceImages() {
                referenceImageFiles.value = [];
                // 同步清除 mediaItems 中的参考图（保留与 uploadedImageUrl 匹配的主图）
                mediaItems.value = mediaItems.value.filter(m => {
                    if (m.type !== 'image') return true;
                    // 保留主图
                    return m.fileUrl === uploadedImageUrl.value;
                });
                mediaItems.value = [...mediaItems.value];
            }

            // 统一媒体管理
            function renameMediaItems() {
                // 按类型重新编号所有 mediaItems，确保序号连续
                const typeCounters = {};
                mediaItems.value.forEach(m => {
                    const typeLabel = m.type === 'image' ? window.t('type_image') : m.type === 'video' ? window.t('type_video') : window.t('type_audio');
                    typeCounters[m.type] = (typeCounters[m.type] || 0) + 1;
                    m.displayName = `${typeLabel}${typeCounters[m.type]}`;
                });
                mediaItems.value = [...mediaItems.value];
            }

            function addMediaItem(file, type, previewUrl, options = {}) {
                const typeLabel = type === 'image' ? window.t('type_image') : type === 'video' ? window.t('type_video') : window.t('type_audio');
                const existingCount = mediaItems.value.filter(m => m.type === type).length;
                const displayName = `${typeLabel}${existingCount + 1}`;
                const id = `${type[0]}_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
                const item = {
                    id,
                    displayName,
                    type,
                    previewUrl: previewUrl,           // blob: URL（本地预览）
                    serverUrl: options.serverUrl || null,  // HTTP URL（上传后）
                    fileUrl: previewUrl,              // 向后兼容，优先使用 serverUrl
                    thumbnailUrl: type === 'image' ? previewUrl : (options.thumbnailUrl || null),
                    originalFile: file,
                    uploading: !!options.uploading,
                    uploadFailed: !!options.uploadFailed,
                    // 视频特有字段
                    compressing: !!options.compressing,
                    compressProgress: options.compressProgress || 0,
                    duration: options.duration || 0,
                    // 图片角色（首尾帧模式）
                    role: options.role || null,
                    // 向后兼容（后续删除）
                    agentImageItem: options.agentImageItem || null,
                    agentVideoItem: options.agentVideoItem || null,
                    agentAudioItem: options.agentAudioItem || null
                };
                mediaItems.value.push(item);
                mediaItems.value = [...mediaItems.value];
                return item;
            }

            // 统一清理所有媒体
            function clearAllMedia() {
                // 清理 blob URL
                mediaItems.value.forEach(m => {
                    if (m.previewUrl && m.previewUrl.startsWith('blob:')) URL.revokeObjectURL(m.previewUrl);
                });
                // 清空所有媒体相关状态
                mediaItems.value = [];
                mediaCounters.value = { image: 0, video: 0, audio: 0 };
                agentImageFiles.value = [];
                agentVideoFiles.value = [];
                agentAudioFiles.value = [];
                referenceImageFiles.value = [];
                hasUploadedImage.value = false;
                uploadedImageUrl.value = '';
                uploadedImageFile.value = null;
                uploadedImageServerUrl.value = '';
            }

            function removeMediaItem(id) {
                const removed = mediaItems.value.find(m => m.id === id);
                if (!removed) return;
                // 同步清理 agentImageFiles 中匹配的项
                if (removed.type === 'image' && removed.fileUrl) {
                    const idx = agentImageFiles.value.findIndex(img => img.previewUrl === removed.fileUrl || img.serverUrl === removed.fileUrl || img === removed.agentImageItem);
                    if (idx >= 0) {
                        const agentImg = agentImageFiles.value[idx];
                        if (agentImg.previewUrl && agentImg.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(agentImg.previewUrl);
                        }
                        agentImageFiles.value.splice(idx, 1);
                        // 更新主图状态
                        updateAgentImageState();
                    }
                    // 同步清理 referenceImageFiles 中匹配的项（首尾帧/全能参考模式）
                    const refIdx = referenceImageFiles.value.findIndex(ref => ref.url === removed.fileUrl);
                    if (refIdx >= 0) {
                        const refImg = referenceImageFiles.value[refIdx];
                        if (refImg.url && refImg.url.startsWith('blob:')) {
                            URL.revokeObjectURL(refImg.url);
                        }
                        referenceImageFiles.value.splice(refIdx, 1);
                    }
                    // 检查是否删除的是主图，重置主图状态
                    if (removed.fileUrl === uploadedImageUrl.value || removed.fileUrl === uploadedImageServerUrl.value) {
                        hasUploadedImage.value = false;
                        uploadedImageUrl.value = '';
                        uploadedImageFile.value = null;
                        uploadedImageServerUrl.value = '';
                    }
                }
                // 同步清理 agentVideoFiles 中匹配的项
                if (removed.type === 'video' && removed.fileUrl) {
                    const vidIdx = agentVideoFiles.value.findIndex(v => v.previewUrl === removed.fileUrl || v.serverUrl === removed.fileUrl || v === removed.agentVideoItem);
                    if (vidIdx >= 0) {
                        const agentVid = agentVideoFiles.value[vidIdx];
                        if (agentVid.previewUrl && agentVid.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(agentVid.previewUrl);
                        }
                        agentVideoFiles.value.splice(vidIdx, 1);
                    }
                }
                // 同步清理 agentAudioFiles 中匹配的项
                if (removed.type === 'audio' && removed.fileUrl) {
                    const audIdx = agentAudioFiles.value.findIndex(a => a.previewUrl === removed.fileUrl || a.serverUrl === removed.fileUrl || a === removed.agentAudioItem);
                    if (audIdx >= 0) {
                        const agentAud = agentAudioFiles.value[audIdx];
                        if (agentAud.previewUrl && agentAud.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(agentAud.previewUrl);
                        }
                        agentAudioFiles.value.splice(audIdx, 1);
                    }
                }
                // 从 mediaItems 删除并重新编号
                mediaItems.value = mediaItems.value.filter(m => m.id !== id);
                renameMediaItems();
            }

            // @ 引用相关方法
            function onPromptInput(e) {
                const textarea = e.target;
                const cursorPos = textarea.selectionStart;
                const text = inputText.value;
                const textBeforeCursor = text.substring(0, cursorPos);
                const atMatch = textBeforeCursor.match(/@([^@\s]*)$/);

                if (atMatch) {
                    mentionDropdown.value.visible = true;
                    mentionDropdown.value.query = atMatch[1];
                    mentionDropdown.value.queryStart = cursorPos - atMatch[0].length;
                    mentionDropdown.value.selectedIndex = 0;
                    // 每次 @ 唤起都回到一级（全部资产/资产目录），不保留上次浏览层级；
                    // 搜索中（query 有值）不重置，等防抖搜索继续
                    if (mentionAssetView.value.mode !== 'search') {
                        resetMentionAssetView('root');
                    }
                    scheduleMentionSearch(atMatch[1]);
                } else {
                    mentionDropdown.value.visible = false;
                }
            }

            function onPromptKeydown(e) {
                if (mentionDropdown.value.visible) {
                    if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        const max = filteredMentionItems.value.length - 1;
                        mentionDropdown.value.selectedIndex = Math.min(mentionDropdown.value.selectedIndex + 1, max);
                        return;
                    } else if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        mentionDropdown.value.selectedIndex = Math.max(mentionDropdown.value.selectedIndex - 1, 0);
                        return;
                    } else if (e.key === 'Enter' || e.key === 'Tab') {
                        if (filteredMentionItems.value.length > 0) {
                            e.preventDefault();
                            const item = filteredMentionItems.value[mentionDropdown.value.selectedIndex];
                            if (item && item.kind === 'group') {
                                enterMentionGroup(item.groupId, item.groupName);
                            } else if (item && item.kind === 'back') {
                                backToMentionGroups(item);
                            } else if (item) {
                                insertMention(item);
                            }
                        }
                        return;
                    } else if (e.key === 'Escape') {
                        e.preventDefault();
                        mentionDropdown.value.visible = false;
                        return;
                    }
                    return;
                }

                // mention dropdown 不可见时，按当前快捷键模式发送消息
                //（默认 Enter 发送；用户可切换为 Ctrl+Enter，见 sendShortcutMode）
                if (e.key === 'Enter') {
                    // Safari 组词确认 Enter：isComposing=false 且 keyCode=229
                    if (e.isComposing || e.keyCode === 229) return;
                    const ctrlEnterMode = sendShortcutMode.value === 'ctrl_enter';
                    const shouldSend = ctrlEnterMode ? (e.ctrlKey || e.metaKey) : !e.shiftKey;
                    if (shouldSend) {
                        e.preventDefault();
                        // 如果有待回答的 verification，提交自定义回答
                        if (pendingVerificationId.value) {
                            const text = inputText.value.trim();
                            if (text) {
                                inputText.value = '';
                                autoResize();
                                submitVerificationAnswer(pendingVerificationId.value, text);
                            }
                        } else {
                            handleSend();
                        }
                    }
                }
            }

            function onPromptBlur() {
                setTimeout(() => { mentionDropdown.value.visible = false; }, 200);
            }

            function insertMention(item) {
                const textarea = inputTextarea.value;
                const start = mentionDropdown.value.queryStart;
                const end = start + 1 + mentionDropdown.value.query.length;
                const before = inputText.value.substring(0, start);
                const after = inputText.value.substring(end);
                // 资产库条目插入 `@资产:{id}` token，提交时还原为 markdown 图片；
                // 本地媒体沿用 @名称 文本
                let insertText = `@${item.displayName}`;
                if (item.isAsset && window.AssetLibrary) {
                    // 注册缩略图/名称，胶囊镜像层（MAMentionChips）免请求直接渲染
                    if (window.MAMentionChips) {
                        window.MAMentionChips.register(item.assetId, item.displayName, item.thumbnailUrl);
                    }
                    insertText = window.AssetLibrary.buildMentionToken({ id: item.assetId });
                }

                inputText.value = before + insertText + ' ' + after;
                mentionDropdown.value.visible = false;

                nextTick(() => {
                    const newCursorPos = start + insertText.length + 1;
                    textarea.setSelectionRange(newCursorPos, newCursorPos);
                    textarea.focus();
                });
            }

            // @ 资产 token 胶囊镜像层同步（web/js/marketing_mention_chips.js）
            // 挂 inputText watcher：覆盖插入、发送清空、URL 参数/meta.prompt 恢复等全部赋值路径
            function syncMentionChips() {
                nextTick(() => {
                    if (window.MAMentionChips) {
                        window.MAMentionChips.sync(inputTextarea.value, mentionMirror.value);
                    }
                });
            }
            Vue.watch(inputText, syncMentionChips);
            // 输入框区域随模板重建时 ref 重新绑定，补一次渲染
            Vue.watch(mentionMirror, syncMentionChips);

            // 点击 @添加主体 按钮，在输入框中插入 @ 并唤起下拉框
            function triggerMention() {
                const textarea = inputTextarea.value;
                if (!textarea) return;

                const cursorPos = textarea.selectionStart || inputText.value.length;
                const before = inputText.value.substring(0, cursorPos);
                const after = inputText.value.substring(cursorPos);

                // 在光标位置插入 @（如果前面不是空格且不是开头，则先插入一个空格）
                const needSpace = cursorPos > 0 && !/\s$/.test(before);
                inputText.value = before + (needSpace ? ' ' : '') + '@' + after;

                const actualAtPos = cursorPos + (needSpace ? 1 : 0);
                mentionDropdown.value.visible = true;
                mentionDropdown.value.query = '';
                mentionDropdown.value.queryStart = actualAtPos;
                mentionDropdown.value.selectedIndex = 0;
                resetMentionAssetView('root');

                nextTick(() => {
                    const newCursorPos = actualAtPos + 1;
                    textarea.setSelectionRange(newCursorPos, newCursorPos);
                    textarea.focus();
                });
            }

            // 拖拽上传处理
            function handleDragOver(e) {
                e.preventDefault();
                isDragging.value = true;
            }

            function handleDragLeave(e) {
                e.preventDefault();
                isDragging.value = false;
            }

            function handleDrop(e) {
                e.preventDefault();
                isDragging.value = false;
                const files = e.dataTransfer.files;
                if (!files || files.length === 0) return;
                // Agent 对话模式：支持多图 + 多视频拖拽上传
                const isAgentChat = selectedType.value === 'agent' && mediaType.value !== 'video';
                if (isAgentChat) {
                    const filesToProcess = Array.from(files);
                    // 分离图片、视频和音频
                    const imageFiles = filesToProcess.filter(f => f.type.startsWith('image/'));
                    const videoFiles = filesToProcess.filter(f => f.type.startsWith('video/'));
                    const audioFiles = filesToProcess.filter(f => f.type.startsWith('audio/'));
                    const otherFiles = filesToProcess.filter(f => !f.type.startsWith('image/') && !f.type.startsWith('video/') && !f.type.startsWith('audio/'));
                    otherFiles.forEach(f => showError(window.t('file_not_media', {name: f.name})));

                    // 处理图片（最多 9 张）
                    const remainingImageSlots = AGENT_IMAGE_MAX_COUNT - agentImageFiles.value.length;
                    if (imageFiles.length > 0 && remainingImageSlots <= 0) {
                        showError(window.t('max_images', { max: AGENT_IMAGE_MAX_COUNT }));
                    }
                    const ALLOWED_IMAGE_EXTENSIONS_DND = ['.jpg', '.jpeg', '.jfif', '.png', '.gif', '.webp'];
                    const validImageFiles = imageFiles.slice(0, Math.max(0, remainingImageSlots)).filter(file => {
                        // 格式校验
                        const ext = '.' + (file.name.split('.').pop() || '').toLowerCase();
                        if (!ALLOWED_IMAGE_EXTENSIONS_DND.includes(ext)) {
                            showError(window.t('unsupported_image_format', { name: file.name, formats: 'JPG, JPEG, JFIF, PNG, GIF, WebP' }));
                            return false;
                        }
                        if (file.size > maxImageSizeMB.value * 1024 * 1024) {
                            showError(window.t('file_too_large', { name: file.name, size: maxImageSizeMB.value }));
                            return false;
                        }
                        return true;
                    });
                    if (imageFiles.length > remainingImageSlots && remainingImageSlots > 0) {
                        showError(window.t('upload_limit_reached', {remaining: remainingImageSlots, max: AGENT_IMAGE_MAX_COUNT}));
                    }
                    validImageFiles.forEach(file => {
                        const previewUrl = URL.createObjectURL(file);
                        queueAgentImageUpload(file, previewUrl);
                    });
                    if (validImageFiles.length > 0) {
                        const last = agentImageFiles.value[agentImageFiles.value.length - 1];
                        uploadedImageFile.value = last.file;
                        uploadedImageUrl.value = last.previewUrl;
                        hasUploadedImage.value = true;
                        refreshModelSettings();
                    }

                    // 处理视频（最多 3 个，总时长不超过限制）
                    if (videoFiles.length > 0) {
                        const remainingVideoSlots = AGENT_VIDEO_MAX_COUNT - agentVideoFiles.value.length;
                        if (remainingVideoSlots <= 0) {
                            showError(window.t('max_videos', {max: AGENT_VIDEO_MAX_COUNT}));
                        } else {
                            (async () => {
                                const currentTotalDuration = agentVideoFiles.value.reduce((sum, v) => sum + (v.duration || 0), 0);
                                let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;

                                if (remainingDuration <= 0) {
                                    showError(window.t('video_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                                    return;
                                }

                                const sizeFiltered = videoFiles.slice(0, remainingVideoSlots).filter(file => {
                                    if (file.size > maxVideoSizeMB.value * 1024 * 1024) {
                                        showError(window.t('file_too_large', {name: file.name, size: maxVideoSizeMB.value}));
                                        return false;
                                    }
                                    return true;
                                });
                                if (videoFiles.length > remainingVideoSlots) {
                                    showError(window.t('video_upload_limit_reached', {remaining: remainingVideoSlots, max: AGENT_VIDEO_MAX_COUNT}));
                                }

                                for (const file of sizeFiltered) {
                                    if (remainingDuration <= 0) {
                                        showError(window.t('video_duration_limit_name_skipped', {dur: effectiveUploadDurationLimit.value, name: file.name}));
                                        break;
                                    }
                                    let fileDuration = effectiveUploadDurationLimit.value;
                                    try {
                                        const info = await VIDEO_COMPRESSOR.getVideoResolution(file);
                                        fileDuration = info.duration || 0;
                                    } catch (e) { /* 无法读取时按最大值预留 */ }
                                    if (fileDuration > remainingDuration) {
                                        showError(window.t('name_exceeds_remaining_duration', {name: file.name, dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                                        continue;
                                    }
                                    processVideoFile(file, fileDuration);
                                    remainingDuration -= fileDuration;
                                }
                            })();
                        }
                    }

                    // 处理音频（最多 5 个，总时长不超过模型上限，随所选模型动态）
                    if (audioFiles.length > 0) {
                        const remainingAudioSlots = AGENT_AUDIO_MAX_COUNT - agentAudioFiles.value.length;
                        if (remainingAudioSlots <= 0) {
                            showError(window.t('max_audios', {max: AGENT_AUDIO_MAX_COUNT}));
                        } else {
                            (async () => {
                                const currentTotalDuration = agentAudioFiles.value.reduce((sum, a) => sum + (a.duration || 0), 0);
                                let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;

                                if (remainingDuration <= 0) {
                                    showError(window.t('audio_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                                    return;
                                }

                                const validAudioFiles = audioFiles.slice(0, remainingAudioSlots);
                                if (audioFiles.length > remainingAudioSlots) {
                                    showError(window.t('audio_upload_limit_reached', {remaining: remainingAudioSlots, max: AGENT_AUDIO_MAX_COUNT}));
                                }

                                for (const file of validAudioFiles) {
                                    if (file.size > 20 * 1024 * 1024) {
                                        showError(window.t('audio_file_too_large', {name: file.name}));
                                        continue;
                                    }
                                    if (remainingDuration <= 0) {
                                        showError(window.t('audio_duration_limit_name_skipped', {dur: effectiveUploadDurationLimit.value, name: file.name}));
                                        break;
                                    }
                                    let fileDuration = 0;
                                    try {
                                        fileDuration = await getAudioDuration(file);
                                    } catch (e) { /* 无法读取时长 */ }
                                    if (fileDuration > remainingDuration) {
                                        showError(window.t('audio_name_exceeds_remaining_duration', {name: file.name, dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                                        continue;
                                    }
                                    processAudioFile(file, fileDuration);
                                    remainingDuration -= fileDuration;
                                }
                            })();
                        }
                    }

                    return;
                }
                // 其他模式只取第一个文件
                const file = files[0];
                if (!file.type.startsWith('image/') && !file.type.startsWith('video/') && !file.type.startsWith('audio/')) {
                    showError(window.t('please_upload_media'));
                    return;
                }
                // 图片生成模式：只允许上传图片
                if (selectedType.value === 'image') {
                    if (!file.type.startsWith('image/')) {
                        showError(window.t('image_mode_only_images'));
                        return;
                    }
                }
                // 视频文件：走 processVideoFile 流程
                if (file.type.startsWith('video/')) {
                    if (file.size > maxVideoSizeMB.value * 1024 * 1024) {
                        showError(window.t('video_size_limit', {size: maxVideoSizeMB.value}));
                        return;
                    }
                    (async () => {
                        const currentTotalDuration = agentVideoFiles.value.reduce((sum, v) => sum + (v.duration || 0), 0);
                        let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;
                        if (remainingDuration <= 0) {
                            showError(window.t('video_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                            return;
                        }
                        let fileDuration = effectiveUploadDurationLimit.value;
                        try {
                            const info = await VIDEO_COMPRESSOR.getVideoResolution(file);
                            fileDuration = info.duration || 0;
                        } catch (e) { /* 无法读取时按最大值预留 */ }
                        if (fileDuration > remainingDuration) {
                            showError(window.t('video_exceeds_remaining_duration', {dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                            return;
                        }
                        processVideoFile(file, fileDuration);
                    })();
                    return;
                }
                // 音频文件：走 processAudioFile 流程
                if (file.type.startsWith('audio/')) {
                    if (file.size > 20 * 1024 * 1024) {
                        showError(window.t('audio_size_limit'));
                        return;
                    }
                    (async () => {
                        const currentTotalDuration = agentAudioFiles.value.reduce((sum, a) => sum + (a.duration || 0), 0);
                        let remainingDuration = effectiveUploadDurationLimit.value - currentTotalDuration;
                        if (remainingDuration <= 0) {
                            showError(window.t('audio_duration_limit_reached', {dur: effectiveUploadDurationLimit.value}));
                            return;
                        }
                        let fileDuration = 0;
                        try {
                            fileDuration = await getAudioDuration(file);
                        } catch (e) { /* 无法读取时长 */ }
                        if (fileDuration > remainingDuration) {
                            showError(window.t('audio_exceeds_remaining_duration', {dur: fileDuration.toFixed(1), remaining: remainingDuration.toFixed(1)}));
                            return;
                        }
                        processAudioFile(file, fileDuration);
                    })();
                    return;
                }
                // 图片生成模式：只允许上传图片
                if (selectedType.value === 'image') {
                    if (!file.type.startsWith('image/')) {
                        showError(window.t('image_mode_only_images'));
                        return;
                    }
                }
                // 以下为图片处理逻辑
                const isVideoMode = selectedType.value === 'video' ||
                                    (selectedType.value === 'agent' && mediaType.value === 'video');
                // 首尾帧模式下，不支持尾帧的模型只允许1张图片
                if (isVideoMode && videoImageMode.value === 'first_last_frame' && !supportsLastFrame.value) {
                    const imageCount = mediaItems.value.filter(m => m.type === 'image').length;
                    if (imageCount >= 1) {
                        showError(window.t('single_image_no_tail'));
                        return;
                    }
                }
                // 首尾帧模式下，已有主图时，第二张作为尾帧
                if (isVideoMode && videoImageMode.value === 'first_last_frame' && hasUploadedImage.value) {
                    if (referenceImageFiles.value.length >= 1) {
                        showError(window.t('first_last_max_2'));
                        return;
                    }
                    const refUrl = URL.createObjectURL(file);
                    const imgItem = selectedType.value === 'agent'
                        ? queueAgentImageUpload(file, refUrl)
                        : null;
                    referenceImageFiles.value.push({
                        file: file,
                        url: refUrl,
                        agentImageItem: imgItem
                    });
                    if (!imgItem) addMediaItem(file, 'image', refUrl);
                    return;
                }
                // 视频+全能参考/智能适配模式下，已有主图时添加为参考图
                if (isVideoMode && ['multi_reference', 'auto'].includes(videoImageMode.value) && hasUploadedImage.value) {
                    // 参考图名额 = 当前模型上限 - 主图 1 张（与 handleReferenceFileChange 口径一致）
                    const maxRefImages = maxImageCount.value - 1;
                    if (referenceImageFiles.value.length >= maxRefImages) {
                        showError(window.t('video_image_mode_max_n', { max: maxImageCount.value }));
                        return;
                    }
                    const refUrl = URL.createObjectURL(file);
                    const imgItem = selectedType.value === 'agent'
                        ? queueAgentImageUpload(file, refUrl)
                        : null;
                    referenceImageFiles.value.push({
                        file: file,
                        url: refUrl,
                        agentImageItem: imgItem
                    });
                    if (!imgItem) addMediaItem(file, 'image', refUrl);
                    return;
                }
                const previewUrl = URL.createObjectURL(file);
                uploadedImageFile.value = file;
                uploadedImageUrl.value = previewUrl;
                hasUploadedImage.value = true;
                addMediaItem(file, 'image', previewUrl, { uploading: true });
                refreshModelSettings();

                // 上传到服务器获取 HTTP URL（所有模式统一）
                uploadedImageServerUrl.value = '';
                const fd = new FormData();
                fd.append('file', file);
                fd.append('session_id', currentSessionId.value || 'temp');
                if (authToken.value) fd.append('auth_token', authToken.value);
                fetch('/api/upload-agent-image', {
                    method: 'POST',
                    body: fd,
                    headers: authToken.value ? { 'Authorization': 'Bearer ' + authToken.value } : {}
                }).then(resp => resp.json()).then(data => {
                    if (data.success && data.url) {
                        uploadedImageServerUrl.value = data.url;
                        const item = mediaItems.value.find(m => m.fileUrl === previewUrl);
                        if (item) {
                            item.serverUrl = data.url;
                            item.fileUrl = data.url;
                            item.thumbnailUrl = data.thumbnail_url || data.url;
                            item.uploading = false;
                            item.uploadFailed = false;
                            mediaItems.value = [...mediaItems.value];
                        }
                        console.log('图片上传成功:', data.url, '缩略图:', data.thumbnail_url);
                    } else {
                        console.error('图片上传失败:', data.error);
                        if (previewUrl?.startsWith('blob:')) URL.revokeObjectURL(previewUrl);
                        removeMediaItemByFileUrl(previewUrl);
                        clearSingleImageState(previewUrl);
                        showError(data.error || window.t('upload_failed_retry'));
                    }
                }).catch(err => {
                    console.error('图片上传异常:', err);
                    if (previewUrl?.startsWith('blob:')) URL.revokeObjectURL(previewUrl);
                    removeMediaItemByFileUrl(previewUrl);
                    clearSingleImageState(previewUrl);
                    showError(window.t('upload_error_retry'));
                });
            }

            // 剪贴板图片扩展名白名单（与上传校验的 ALLOWED_IMAGE_EXTENSIONS 一致）
            const PASTE_IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.gif', '.webp'];
            // MIME→扩展名映射：截图/聊天工具复制的媒体 File 常缺少文件名/扩展名，
            // 而图片上传校验按文件名扩展名判断，故按 MIME 重建带扩展名的 File
            const PASTE_MIME_EXT = {
                'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp',
                'video/mp4': 'mp4', 'video/webm': 'webm', 'video/quicktime': 'mov', 'video/x-msvideo': 'avi',
                'audio/mpeg': 'mp3', 'audio/wav': 'wav', 'audio/x-wav': 'wav', 'audio/webm': 'webm', 'audio/mp4': 'm4a', 'audio/aac': 'aac', 'audio/ogg': 'ogg'
            };

            // 从剪贴板提取媒体文件（图片/视频/音频，后续模式校验与上传链路同文件选择）。
            // Chromium 在 Windows 从文件管理器复制多文件时，文件列表只在 clipboardData.files
            // 暴露而 items 可能为空（chromium:41071856），故合并两个来源并按 名字|大小|修改时间 去重；
            // 图片按扩展名白名单、音视频按"缺扩展名"判断是否需要按 MIME 重建文件名
            function extractClipboardMediaFiles(clipboardData) {
                if (!clipboardData) return [];
                const candidates = [];
                if (clipboardData.files) candidates.push(...clipboardData.files);
                if (clipboardData.items) {
                    for (const item of clipboardData.items) {
                        if (item.kind !== 'file') continue;
                        let itemFile = null;
                        try { itemFile = item.getAsFile(); } catch (e) { itemFile = null; }
                        if (itemFile) candidates.push(itemFile);
                    }
                }
                const files = [];
                const seen = new Set();
                for (const file of candidates) {
                    if (!file || !file.type) continue;
                    const isImage = file.type.startsWith('image/');
                    const isVideo = file.type.startsWith('video/');
                    const isAudio = file.type.startsWith('audio/');
                    if (!isImage && !isVideo && !isAudio) continue;
                    const key = (file.name || '') + '|' + file.size + '|' + file.lastModified;
                    if (seen.has(key)) continue;
                    seen.add(key);
                    const ext = '.' + (file.name.split('.').pop() || '').toLowerCase();
                    const needsRename = isImage
                        ? (PASTE_MIME_EXT[file.type] && !PASTE_IMAGE_EXTENSIONS.includes(ext))
                        : (PASTE_MIME_EXT[file.type] && !file.name.includes('.'));
                    if (needsRename) {
                        const newName = 'clipboard_' + Date.now() + '_' + (files.length + 1) + '.' + PASTE_MIME_EXT[file.type];
                        files.push(new File([file], newName, { type: file.type }));
                    } else {
                        files.push(file);
                    }
                }
                return files;
            }

            // 剪贴板粘贴：含媒体文件时拦截默认行为并走统一上传链路；纯文本/富文本粘贴不干预
            function handleDocumentPaste(e) {
                const files = extractClipboardMediaFiles(e.clipboardData);
                if (files.length === 0) return;
                e.preventDefault();
                processSelectedFiles(files);
            }

            function selectType(type) {
                const prevType = selectedType.value;
                selectedType.value = type.key;
                showDropdown.value = false;
                // 从 Agent 对话模式切换到其他模式时，清理 agentImageFiles 和 agentVideoFiles
                if (prevType === 'agent' && type.key !== 'agent') {
                    agentImageFiles.value.forEach(img => {
                        if (img.previewUrl && img.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(img.previewUrl);
                        }
                    });
                    agentImageFiles.value = [];
                    agentVideoFiles.value.forEach(vid => {
                        if (vid.previewUrl && vid.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(vid.previewUrl);
                        }
                    });
                    agentVideoFiles.value = [];
                    agentAudioFiles.value = [];
                }
                // 根据类型自动切换媒体类型并设置默认模型
                if (type.key === 'image') {
                    mediaType.value = 'image';
                    const imageList = hasUploadedImage.value && allImageEditModels.value.length
                        ? allImageEditModels.value
                        : allImageModels.value;
                    if (imageList.length > 0) {
                        const saved = localStorage.getItem('marketing_selected_image_model');
                        const slot = hasUploadedImage.value ? 'image.image_edit' : 'image.text_to_image';
                        const m = modelForMediaSlot(slot, imageList)
                            || imageList.find(item => item.key === selectedImageModelKey.value)
                            || (saved && imageList.find(item => item.name === saved))
                            || imageList[0];
                        selectedImageModel.value = m.name;
                        selectedImageModelKey.value = m.key || '';
                    }
                } else if (type.key === 'video') {
                    mediaType.value = 'video';
                    const list = hasUploadedImage.value ? allImageToVideoModels.value : allTextToVideoModels.value;
                    if (list.length > 0) {
                        const storageKey = hasUploadedImage.value ? 'marketing_selected_i2v_model' : 'marketing_selected_t2v_model';
                        const saved = localStorage.getItem(storageKey);
                        const m = list.find(item => item.key === selectedVideoModelKey.value)
                            || (saved && list.find(item => item.name === saved))
                            || list[0];
                        selectedVideoModelName.value = m.name;
                        selectedVideoModelKey.value = m.key || '';
                    }
                }
                refreshModelSettings();
            }

            // 选择模型
            function selectModel(model) {
                selectedModel.value = model.name;
                selectedModelKey.value = model.key || '';
                showModelPanel.value = false;
                showModelSelect.value = false;
                refreshModelSettings();
                if (isVideoMode.value) {
                    // 视频模型同步到后端
                    syncVideoModelToBackend(model);
                    // 区分文生视频和图生视频的 localStorage key
                    if (hasUploadedImage.value) {
                        localStorage.setItem('marketing_selected_i2v_model', model.name);
                        savedImg2VidModelKey.value = model.key || '';
                        savedImg2VidModelName.value = model.name;
                    } else {
                        localStorage.setItem('marketing_selected_t2v_model', model.name);
                    }
                } else {
                    // 图片模型同步到后端
                    syncImageModelToBackend(model);
                    localStorage.setItem('marketing_selected_image_model', model.name);
                    localStorage.setItem('marketing_selected_image_model_key', model.key || '');
                }
            }

            function selectRatio(ratio) {
                hasUserSelectedRatio.value = true;
                selectedRatio.value = ratio;
            }

            // 同步图片模型配置到后端
            async function loadMediaPreferenceProfiles() {
                if (!userId.value || !worldId.value) return;
                try {
                    const resp = await fetch(`/api/marketing/media-preferences?user_id=${encodeURIComponent(userId.value)}&world_id=${encodeURIComponent(worldId.value)}`, {
                        headers: { 'Authorization': 'Bearer ' + authToken.value, 'X-User-Id': userId.value }
                    });
                    if (!checkAuthResponse(resp)) return;
                    const data = await resp.json();
                    if (resp.ok && data.success) mediaPreferenceProfiles.value = data.profiles || {};
                } catch (error) {
                    console.warn('[媒体偏好] 加载五槽位失败:', error);
                }
            }

            function modelForMediaSlot(slot, models) {
                const taskId = mediaPreferenceProfiles.value?.[slot]?.task_id;
                if (taskId && window.TaskConfig?.getTaskById) {
                    const task = window.TaskConfig.getTaskById(taskId);
                    const saved = task?.key
                        ? models.find(m => m.key === task.key || task.key.startsWith(m.key + '_')) || null
                        : null;
                    if (saved) return saved;
                }
                if (window.ModelCatalog) {
                    return window.ModelCatalog.findTaskByTrack(models, slot, null, 'value') || null;
                }
                return null;
            }

            function findVideoModelInList(list, keyOrName) {
                if (!keyOrName || !Array.isArray(list)) return null;
                return list.find((item) =>
                    item.key === keyOrName
                    || item.short_key === keyOrName
                    || item.value === keyOrName
                    || item.name === keyOrName
                ) || null;
            }

            // 同家族文生视频模型：minimax_h3_image_to_video / minimax_h3_reference_to_video → minimax_h3_text_to_video。
            // 媒体清空切文生视频模型时优先保留厂商家族，避免直接落到 text_to_video 槽位偏好而跨厂商跳模型
            // （事故：用户选 MiniMax H3 首尾帧，发送成功后 clearAllMedia 触发切换，界面被换成槽位偏好的 Seedance 2.5）。
            function findSameFamilyTextToVideoModel(list, currentKey) {
                if (!currentKey || !Array.isArray(list) || !list.length) return null;
                const base = String(currentKey).replace(/_(image|text|reference)_to_video$/, '');
                if (!base) return null;
                return list.find(item => item.key === base + '_text_to_video')
                    || list.find(item => item.short_key === base + '_t2v')
                    || list.find(item => item.key && item.key.startsWith(base + '_'))
                    || null;
            }

            function modelSupportsReferenceSlot(model) {
                if (!model) return false;
                const task = window.TaskConfig?.getTaskByKey
                    ? window.TaskConfig.getTaskByKey(model.key || model.short_key || model.value)
                    : null;
                if (task?.supports_video_clone === true || task?.supports_ref_audio_video === true) {
                    return true;
                }
                const modes = model.supportedImageModes || task?.supported_image_modes || [];
                return Array.isArray(modes) && modes.includes('multi_reference');
            }

            function pickModelForVideoSlot(slot, list) {
                const current = findVideoModelInList(list, selectedVideoModelKey.value)
                    || findVideoModelInList(list, selectedVideoModelName.value);
                if (slot === 'video.reference_to_video') {
                    if (modelSupportsReferenceSlot(current)) return current;
                    const currentTask = current && window.TaskConfig?.getTaskByKey
                        ? window.TaskConfig.getTaskByKey(current.key || current.short_key || current.value)
                        : null;
                    const currentKey = currentTask?.key || current?.key || '';
                    if (currentKey === 'minimax_h3_image_to_video' || current?.short_key === 'minimax_h3') {
                        const h3r2v = list.find((item) =>
                            item.key === 'minimax_h3_reference_to_video' || item.short_key === 'minimax_h3_r2v'
                        );
                        if (h3r2v) return h3r2v;
                    }
                } else if (current) {
                    const modes = current.supportedImageModes || [];
                    if (!modes.length || modes.includes('first_last_frame')) return current;
                }
                return modelForMediaSlot(slot, list);
            }

            async function syncMediaPreference(mediaType, mode, taskId, profile = {}) {
                if (!taskId || !userId.value || !worldId.value) return;
                const resp = await fetch('/api/marketing/media-preferences', {
                    method: 'PUT',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + authToken.value,
                        'X-User-Id': userId.value
                    },
                    body: JSON.stringify({
                        user_id: userId.value,
                        world_id: worldId.value,
                        media_type: mediaType,
                        mode,
                        profile: { ...profile, task_id: taskId }
                    })
                });
                if (!checkAuthResponse(resp)) return;
                const data = await resp.json();
                if (!resp.ok || !data.success) throw new Error(data?.error?.message || data?.error || '保存失败');
                mediaPreferenceProfiles.value = {
                    ...mediaPreferenceProfiles.value,
                    [`${mediaType}.${mode}`]: data.profile,
                };
            }

            async function syncImageModelToBackend(model) {
                try {
                    const hasImageReferences = hasUploadedImage.value
                        || agentImageFiles.value.length > 0
                        || mediaItems.value.some(item => item.type === 'image');
                    const mode = hasImageReferences ? 'image_edit' : 'text_to_image';
                    const category = mode;
                    const taskId = window.TaskConfig?.getTaskIdByKey
                        ? window.TaskConfig.getTaskIdByKey(model.key, category)
                        : null;
                    if (!taskId || !userId.value || !worldId.value) return;
                    // 解析分辨率为后端格式（auto 不传）
                    const resolvedResolution = uiResolutionToImageSize(selectedResolution.value, imageResolutionLabels()) || null;
                    await syncMediaPreference('image', mode, taskId, {
                        ratio: selectedRatio.value,
                        resolution: resolvedResolution,
                    });
                    if (mode !== 'text_to_image') return;
                    const resp = await fetch('/api/text-to-image-model', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify({
                            user_id: userId.value,
                            world_id: worldId.value,
                            session_id: currentSessionId.value,
                            task_id: taskId,
                            ratio: selectedRatio.value,
                            resolution: resolvedResolution
                        })
                    });
                    if (!checkAuthResponse(resp)) return;
                    console.log('[图片偏好] 已同步到后端:', model.name, 'task_id:', taskId, 'ratio:', selectedRatio.value);
                } catch (e) {
                    console.warn('[图片模型] 同步失败:', e);
                }
            }

            // 同步视频模型配置到后端
            async function syncVideoModelToBackend(model) {
                try {
                    const isImg2Vid = hasUploadedImage.value;
                    const category = isImg2Vid ? 'image_to_video' : 'text_to_video';
                    const taskId = window.TaskConfig?.getTaskIdByKey
                        ? (window.TaskConfig.getTaskIdByKey(model.key, category)
                            || window.TaskConfig.getTaskIdByKey(model.key)
                            || window.TaskConfig.getTaskIdByKey(model.short_key || model.value, category))
                        : null;
                    if (!taskId || !userId.value || !worldId.value) return;
                    const valid_image_urls = isImg2Vid && uploadedImageUrl.value ? [uploadedImageUrl.value] : [];
                    const video_prefs = buildAgentVideoPreferences(valid_image_urls, agentVideoFiles.value, agentAudioFiles.value);
                    const isReferenceMode = ['multi_reference', 'first_last_with_ref'].includes(video_prefs.image_mode)
                        || agentVideoFiles.value.length > 0
                        || agentAudioFiles.value.length > 0;
                    const mode = !isImg2Vid
                        ? 'text_to_video'
                        : (isReferenceMode ? 'reference_to_video' : 'image_to_video');
                    // 界面只显示一个模型，偏好要同时写入兼容的参考生视频槽，避免克隆仍用默认 H3
                    const task = window.TaskConfig?.getTaskById ? window.TaskConfig.getTaskById(taskId) : null;
                    const modesToSync = new Set([mode]);
                    if (task?.supports_video_clone || task?.supports_ref_audio_video || modelSupportsReferenceSlot(model)) {
                        modesToSync.add('reference_to_video');
                    }
                    if ((task?.supported_image_modes || model.supportedImageModes || []).includes('first_last_frame')) {
                        modesToSync.add('image_to_video');
                    }
                    if (task?.category === 'text_to_video' || (task?.categories || []).includes('text_to_video')) {
                        modesToSync.add('text_to_video');
                    }
                    for (const syncMode of modesToSync) {
                        await syncMediaPreference('video', syncMode, taskId, video_prefs);
                    }
                    const resp = await fetch('/api/video-model', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + authToken.value,
                            'X-User-Id': userId.value
                        },
                        body: JSON.stringify({
                            user_id: userId.value,
                            world_id: worldId.value,
                            session_id: currentSessionId.value,
                            task_id: taskId,
                            category: category,
                            video_preferences: video_prefs
                        })
                    });
                    if (!checkAuthResponse(resp)) return;
                    console.log('[视频偏好] 已同步到后端:', model.name, 'task_id:', taskId, 'category:', category, 'prefs:', video_prefs);
                } catch (e) {
                    console.warn('[视频模型] 同步失败:', e);
                }
            }

            // 选择 LLM 模型
            function selectLLMModel(model) {
                selectedLLMModel.value = model;
                showLLMModelSelect.value = false;
                console.log('[LLM] 选择模型:', model.name, 'supports_vl:', model.supportsVl);
                // 保存用户偏好到 localStorage
                localStorage.setItem('marketing_selected_llm_model_id', String(model.id));
                localStorage.setItem('marketing_selected_llm_vendor_id', String(model.vendor_id || ''));
            }

            // 互斥切换下拉
            function toggleDropdown() {
                showDropdown.value = !showDropdown.value;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
                showCountPanel.value = false;
            }

            function toggleModelPanel() {
                showModelPanel.value = !showModelPanel.value;
                showDropdown.value = false;
                showRatioPanel.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
                showCountPanel.value = false;
            }

            function toggleRatioPanel() {
                showRatioPanel.value = !showRatioPanel.value;
                showDropdown.value = false;
                showModelPanel.value = false;
                showSettingsPanel.value = false;
                showModelSelect.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
                showCountPanel.value = false;
            }

            function toggleCountPanel() {
                showCountPanel.value = !showCountPanel.value;
                showDropdown.value = false;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
            }

            function selectGenerationCount(count) {
                generationCount.value = count;
                localStorage.setItem(GENERATION_COUNT_STORAGE_KEY, String(count));
                showCountPanel.value = false;
            }

            function toggleSettingsPanel() {
                showSettingsPanel.value = !showSettingsPanel.value;
                showDropdown.value = false;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showModelSelect.value = false;
                showLLMModelSelect.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
            }

            function toggleDurationPanel() {
                showDurationPanel.value = !showDurationPanel.value;
                showDropdown.value = false;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showVideoModePanel.value = false;
                showCountPanel.value = false;
            }

            function toggleVideoModePanel() {
                showVideoModePanel.value = !showVideoModePanel.value;
                showDropdown.value = false;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showDurationPanel.value = false;
                showCountPanel.value = false;
                showSettingsPanel.value = false;
                showModelSelect.value = false;
            }

            // 自定义面板内：图片/视频模型列表与 LLM 列表互斥展开，避免同时撑高导致矮屏顶栏选项不可见
            function toggleModelSelect() {
                const next = !showModelSelect.value;
                showModelSelect.value = next;
                if (next) {
                    showLLMModelSelect.value = false;
                }
            }

            function toggleLLMModelSelect() {
                const next = !showLLMModelSelect.value;
                showLLMModelSelect.value = next;
                if (next) {
                    showModelSelect.value = false;
                }
            }

            function toggleMobileToolbar() {
                showMobileToolbar.value = !showMobileToolbar.value;
            }

            // 点击外部关闭下拉
            function onDocumentClick(e) {
                showDropdown.value = false;
                showModelPanel.value = false;
                showRatioPanel.value = false;
                showSettingsPanel.value = false;
                showModelSelect.value = false;
                showLLMModelSelect.value = false;
                showDurationPanel.value = false;
                showVideoModePanel.value = false;
                showCountPanel.value = false;
            }

            // 组件卸载时清理定时器
            function cleanup() {
                clearImageStatusCheck();
                clearVideoStatusCheck();
                clearAllTaskIntervals();
                if (currentEventSource) { currentEventSource.close(); currentEventSource = null; }
            }

            // 监听 mediaType 变化，持久化并重置选中模型
            Vue.watch(mediaType, async (newType, oldType) => {
                localStorage.setItem('marketing_media_type', newType);
                if (restoringGenerationParams) return;
                // Agent 模式下从 image 切换到 video 时，清理 agentImageFiles 和 agentVideoFiles
                if (selectedType.value === 'agent' && oldType === 'image' && newType === 'video') {
                    agentImageFiles.value.forEach(img => {
                        if (img.previewUrl && img.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(img.previewUrl);
                        }
                    });
                    agentImageFiles.value = [];
                    agentVideoFiles.value.forEach(vid => {
                        if (vid.previewUrl && vid.previewUrl.startsWith('blob:')) {
                            URL.revokeObjectURL(vid.previewUrl);
                        }
                    });
                    agentVideoFiles.value = [];
                    agentAudioFiles.value = [];
                }
                // 新架构：图片/视频模型状态独立保存，切换模式无需重新恢复模型
                // 仅在视频模式下且尚未选择模型时做初始化
                if (newType === 'video' && !selectedVideoModelKey.value) {
                    const useImg2Vid = hasUploadedImage.value;
                    const list = useImg2Vid ? allImageToVideoModels.value : allTextToVideoModels.value;
                    const storageKey = useImg2Vid ? 'marketing_selected_i2v_model' : 'marketing_selected_t2v_model';
                    const saved = localStorage.getItem(storageKey);
                    const m = (saved && list.find(item => item.name === saved)) || list[0];
                    if (m) {
                        selectedVideoModelName.value = m.name;
                        selectedVideoModelKey.value = m.key || '';
                    }
                }
                refreshModelSettings();
            });

            // 监听 hasUploadedImage 变化，在视频模式下自动切换文生/图生视频模型
            Vue.watch(hasUploadedImage, async (newVal, oldVal) => {
                if (restoringGenerationParams) return;
                if (oldVal === newVal) return;
                if (!isVideoMode.value) {
                    const slot = newVal ? 'image.image_edit' : 'image.text_to_image';
                    const list = newVal && allImageEditModels.value.length
                        ? allImageEditModels.value
                        : allImageModels.value;
                    const preferred = modelForMediaSlot(slot, list);
                    const selected = preferred || list[0];
                    if (selected) {
                        selectedImageModel.value = selected.name;
                        selectedImageModelKey.value = selected.key || '';
                    }
                    refreshModelSettings();
                    return;
                }
                if (newVal) {
                    // 有图片了，切换到图生视频模型偏好（直接从 API 获取，更可靠）
                    const list = allImageToVideoModels.value;
                    const slot = ['multi_reference', 'first_last_with_ref'].includes(videoImageMode.value)
                        ? 'video.reference_to_video'
                        : 'video.image_to_video';
                    let m = pickModelForVideoSlot(slot, list);
                    try {
                        if (!m && userId.value && worldId.value) {
                            const resp = await fetch(`/api/video-model?category=image_to_video&user_id=${encodeURIComponent(userId.value)}&world_id=${encodeURIComponent(worldId.value)}`, {
                                headers: { 'Authorization': 'Bearer ' + authToken.value, 'X-User-Id': userId.value }
                            });
                            if (!checkAuthResponse(resp)) return;
                            if (resp.ok) {
                                const data = await resp.json();
                                if (data.success && data.current_task_id) {
                                    const task = window.TaskConfig?.getTaskById ? window.TaskConfig.getTaskById(data.current_task_id) : null;
                                    if (task && task.key) {
                                        m = list.find(item => item.key === task.key || task.key.startsWith(item.key + '_'));
                                    }
                                }
                            }
                        }
                    } catch (e) {
                        console.warn('[hasUploadedImage] 从服务端获取图生视频模型偏好失败:', e);
                    }
                    // 回退到预取缓存
                    if (!m && savedImg2VidModelKey.value) {
                        m = list.find(item => item.key === savedImg2VidModelKey.value);
                    }
                    if (!m && savedImg2VidModelName.value) {
                        m = list.find(item => item.name === savedImg2VidModelName.value);
                    }
                    if (!m) {
                        const saved = localStorage.getItem('marketing_selected_i2v_model');
                        m = (saved && list.find(item => item.name === saved)) || list[0];
                    }
                    if (m) {
                        selectedVideoModelName.value = m.name;
                        selectedVideoModelKey.value = m.key || '';
                    }
                } else {
                    // 没有图片了，需要切到文生视频模型：
                    // 1) 当前模型本身支持文生视频（双分类，如 Seedance 2.5）→ 保留用户选择；
                    // 2) 否则优先同家族文生模型（MiniMax H3 首尾帧 → MiniMax H3 (文生)），
                    //    避免直接落到 text_to_video 槽位偏好而跨厂商跳模型；
                    // 3) 最后回退：槽位偏好 → localStorage → 列表第一项。
                    const list = allTextToVideoModels.value;
                    const current = findVideoModelInList(list, selectedVideoModelKey.value)
                        || findVideoModelInList(list, selectedVideoModelName.value);
                    if (!current) {
                        const family = findSameFamilyTextToVideoModel(list, selectedVideoModelKey.value);
                        const saved = localStorage.getItem('marketing_selected_t2v_model');
                        const m = family
                            || modelForMediaSlot('video.text_to_video', list)
                            || (saved && list.find(item => item.name === saved)) || list[0];
                        if (m) {
                            selectedVideoModelName.value = m.name;
                            selectedVideoModelKey.value = m.key || '';
                        }
                    }
                }
                refreshModelSettings();
            });

            // 监听视频生成方式变化，仅在切换时同步参考图状态，不再清空已上传图片
            Vue.watch(videoImageMode, (newMode, oldMode) => {
                if (restoringGenerationParams) return;
                if (oldMode === newMode) return;
                // 智能适配(auto)：不预设素材角色，不切换模型、不裁剪图片；
                // 提交时由大模型按意图判定（智能体）或按素材形态落定（直连）
                if (newMode === 'auto') return;
                if (isVideoMode.value && hasUploadedImage.value) {
                    const slot = ['multi_reference', 'first_last_with_ref'].includes(newMode)
                        ? 'video.reference_to_video'
                        : 'video.image_to_video';
                    const preferred = pickModelForVideoSlot(slot, allImageToVideoModels.value);
                    if (preferred) {
                        selectedVideoModelName.value = preferred.name;
                        selectedVideoModelKey.value = preferred.key || '';
                    }
                }
                // 切换首尾帧/全能参考时，保留所有已上传媒体，不自动清空
                // 若从全能参考切回首尾帧，可将多余的参考图移除，只保留主图
                if (newMode === 'first_last_frame') {
                    // 首尾帧模式下，仅保留第一张上传的图片作为主图，其余参考图从 mediaItems 中移除
                    const imageItems = mediaItems.value.filter(m => m.type === 'image');
                    if (imageItems.length > 1) {
                        const toRemove = imageItems.slice(1).map(item => item.id);
                        toRemove.forEach(id => removeMediaItem(id));
                        referenceImageFiles.value = [];
                    }
                }
            });

            // 监听选中模型变化，更新默认时长（videoModelConfigs 使用简短 key）
            Vue.watch(selectedModelKey, (newKey) => {
                if (restoringGenerationParams) return;
                if (!isVideoMode.value || !newKey) return;
                const model = currentModels.value.find(m => m.key === newKey);
                const shortKey = model ? model.value : '';
                const config = shortKey ? videoModelConfigs.value[shortKey] : null;
                if (config && config.durations && config.durations.length > 0) {
                    if (selectedDuration.value !== 'auto' && !config.durations.includes(selectedDuration.value)) {
                        selectedDuration.value = config.default_duration || config.durations[0];
                    }
                }
                ensureSelectedVideoResolution();
                // 如果不支持尾帧且当前有多张图片，只保留第一张
                // （仅首尾帧模式需要此裁剪；全能参考模式的模型天然不使用尾帧，
                //   参考图数量由各模型 max_multi_ref_images 在上传时限制）
                const supportsLastFrame = config?.supports_last_frame !== false;
                if (videoImageMode.value === 'first_last_frame' && !supportsLastFrame) {
                    const imageItems = mediaItems.value.filter(m => m.type === 'image');
                    if (imageItems.length > 1) {
                        const toRemove = imageItems.slice(1).map(item => item.id);
                        toRemove.forEach(id => removeMediaItem(id));
                        referenceImageFiles.value = [];
                    }
                }
            });

            // 直连视频模式下，生成模式/素材形态变化会按生效模式过滤模型列表（currentModels）。
            // 若当前选中模型被过滤（典型场景：Agent 模式残留的「参考生」模型，
            // 切到直连首帧后不在列表中），自动切换到兼容模型，避免提交
            // task_id 与 image_mode 不匹配导致 MODEL_INPUT_UNSUPPORTED。
            Vue.watch(currentModels, (newList) => {
                if (restoringGenerationParams) return;
                if (selectedType.value !== 'video' || !hasUploadedImage.value) return;
                if (!Array.isArray(newList) || newList.length === 0) return;
                const currentKey = selectedVideoModelKey.value;
                if (!currentKey) return;
                if (newList.some(m => m.key === currentKey)) return;
                const replacement = newList[0];
                selectedVideoModelName.value = replacement.name;
                selectedVideoModelKey.value = replacement.key || '';
            });

            // 切入直连视频模式时，把 videoImageMode 从 auto（智能体模式默认值）落定为
            // 具体模式，与工具栏「首尾帧/多图参考」二选一 UI 语义保持一致，避免 auto
            // 残留到提交/偏好同步环节。切回智能体模式不强制改回 auto（保留用户选择）。
            Vue.watch(selectedType, (newType, oldType) => {
                if (restoringGenerationParams) return;
                if (newType === oldType) return;
                if (newType === 'video' && videoImageMode.value === 'auto') {
                    videoImageMode.value = resolveConcreteVideoImageMode();
                }
            });

            // 监听比例和分辨率变化，同步到后端
            Vue.watch(selectedRatio, (newVal) => {
                // 保存用户偏好到 localStorage
                localStorage.setItem('marketing_selected_ratio', newVal);
                if (!isVideoMode.value && selectedImageModelKey.value && userId.value && worldId.value) {
                    const model = allImageModels.value.find(m => m.key === selectedImageModelKey.value);
                    if (model) syncImageModelToBackend(model);
                }
            });
            Vue.watch(selectedResolution, () => {
                if (!isVideoMode.value && selectedImageModelKey.value && userId.value && worldId.value) {
                    const model = allImageModels.value.find(m => m.key === selectedImageModelKey.value);
                    if (model) syncImageModelToBackend(model);
                }
            });
            // 输出格式跟随模型：切换模型（含初次加载恢复）后重置为 schema 默认值；
            // 无 output_format schema 的模型清空，文生图请求便不携带 extra_config
            Vue.watch(imageOutputFormatSchema, (schema) => {
                imageOutputFormat.value = (schema && schema.default) || '';
            }, { immediate: true });

            return {
                messages,
                inputText,
                sendShortcutMode,
                toggleSendShortcut,
                isLoading,
                isInitializing,
                errorMessage,
                noticeMessage,
                aigcNoticeVisible,
                dismissAigcNotice,
                openAigcSettings,
                searchQuery,
                activeView,
                switchView,
                sharedAssetLibraryTitle: window.t('nav_shared_asset_library'),
                openSharedAssetLibrary() {
                    if (window.AssetLibrary) window.AssetLibrary.openModal();
                },
                assetItems,
                assetsLoading,
                assetsPage,
                assetsTotalPages,
                assetLibraryAllowed,
                assetLibraryDisabledTitle,
                loadAssets,
                isAssetVideo,
                assetPreviewStyle,
                applyAssetVideoAspect,
                formatAssetType,
                formatAssetDate,
                useAssetForVideo,
                addHistoryAssetToLibrary(asset) {
                    if (!window.AssetLibrary || !asset || !asset.result_url) return;
                    window.AssetLibrary.promptAdd({
                        sourceUrl: asset.result_url,
                        name: (asset.prompt || '').slice(0, 60)
                    });
                },
                publishAsset,

                sessions,
                currentSessionId,
                showContinue,
                chatMessages,
                inputTextarea,
                currentDate,
                userInitial,
                userPhone,
                userEmail,
                maskedPhone,
                filteredSessions,
                formatTime,
                formatShortDate,
                renderMarkdown,
                windowSourceBadge: (window.MarketingArticleCard && window.MarketingArticleCard.sourceBadge) || null,
                showImageModal,
                previewMedia,
                autoResize,
                handleSend,
                sendContinue,
                newChat,
                loadDefaultChat,
                selectSession,
                deleteSession,
                hoveredSessionId,
                activeMenuId,
                renamingSessionId,
                renamingTitle,
                toggleMenu,
                startRename,
                confirmRename,
                cancelRename,
                goToHome,
                showDropdown,
                selectedType,
                creationTypes,
                selectType,
                showModelPanel,
                showRatioPanel,
                mediaType,
                selectedRatio,
                selectRatio,
                selectedModel,
                selectedResolution,
                selectedVideoResolution,
                imageOutputFormat,
                imageOutputFormatSchema,
                currentModels,
                selectModel,
                currentVideoScene,
                currentVideoTrack,
                selectVideoTrack,
                toggleDropdown,
                toggleModelPanel,
                toggleRatioPanel,
                toggleSettingsPanel,
                outputLanguage,
                outputLanguageCustom,
                onOutputLanguageChange,
                powerConfirmThresholdInput,
                powerConfirmDefault,
                powerConfirmIsCustom,
                savePowerConfirmThreshold,
                resetPowerConfirmThreshold,
                powerBudgetLimitInput,
                powerBudgetDefault,
                powerBudgetIsCustom,
                savePowerBudgetLimit,
                resetPowerBudgetLimit,
                verificationOptionClass,
                toggleModelSelect,
                toggleLLMModelSelect,
                showMobileToolbar,
                toggleMobileToolbar,
                showSettingsPanel,
                showVideoModePanel,
                showDurationPanel,
                generationCount,
                generationCountOptions,
                showCountPanel,
                toggleCountPanel,
                selectGenerationCount,
                autoMode,
                showModelSelect,
                isVideoMode,
                computingPower,
                computingPowerBalance,
                powerLevelClass,
                showPowerLogsModal,
                openComputingPowerLogs,
                closeComputingPowerLogs,
                showRechargeModal,
                rechargeState,
                rechargePackages,
                rechargeError,
                selectedPackage,
                qrCodeUrl,
                handleRechargeClick,
                closeRechargeModal,
                loadRechargePackages,
                selectRechargePackage,
                backToPackageList,
                showFeedbackModal,
                showFeedbackQr,
                feedbackQrUrl,
                openFeedbackModal,
                closeFeedbackModal,
                hasUploadedImage,
                uploadedImageUrl,
                fileInputRef,
                triggerUpload,
                handleFileChange,
                clearUploadedImage,
                agentImageFiles,
                removeAgentImage,
                AGENT_IMAGE_MAX_COUNT,
                agentVideoFiles,
                removeAgentVideo,
                AGENT_VIDEO_MAX_COUNT,
                maxVideoSizeMB,
                maxVideoDurationSeconds,
                effectiveUploadDurationLimit,
                isDragging,
                handleDragOver,
                handleDragLeave,
                handleDrop,
                taskConfigReady,
                availableRatios,
                availableResolutions,
                currentRatios,
                currentResolutions,
                currentVideoResolutionOptions,
                aspectRatioMap,
                refreshModelSettings,
                selectedModelKey,
                uploadedImageFile,
                imageResults,
                sendImageRequest,
                startImageStatusCheck,
                clearImageStatusCheck,
                handleImageTaskSubmitted,
                pollAgentImageStatus,
                handleVideoTaskSubmitted,
                pollAgentVideoStatus,
                videoProjectIds,
                videoStatus,
                videoResults,
                selectedDuration,
                formatDurationOption,
                numericDurationOptions,
                isDurationCompact,
                durationInputText,
                durationChipScroll,
                selectDuration,
                onDurationInputCommit,
                sendVideoRequest,
                processFace,
                currentVideoModelNeedsFaceMask,
                isSeedance25FollowReferenceVideo,
                isEnterprise,
                startVideoStatusCheck,
                clearVideoStatusCheck,
                videoImageMode,
                currentDurationOptions,
                showAddSubject,
                referenceImageFiles,
                referenceInputRef,
                triggerReferenceUpload,
                handleReferenceFileChange,
                removeReferenceImage,
                clearReferenceImages,
                mediaItems,
                mediaCounters,
                mentionDropdown,
                mentionAssetView,
                mentionMirror,
                filteredMentionItems,
                enterMentionGroup,
                backToMentionGroups,
                onMentionDropdownScroll,
                showVideoModeBtn,
                videoImageModeDisplay,
                supportsLastFrame,
                maxImageCount,
                addMediaItem,
                removeMediaItem,
                onPromptInput,
                onPromptKeydown,
                onPromptBlur,
                insertMention,
                triggerMention,
                // LLM 模型相关
                allLLMModels,
                visibleLLMModels,
                currentLLMTrack,
                selectedLLMModel,
                selectedLLMModelKey,
                showLLMModelSelect,
                selectLLMModel,
                selectLLMTrack,
                getLLMModelSelectionKey,
                loadLLMModels,
                // Verification（ask_user 交互）
                pendingVerificationId,
                showOtherInput,
                otherInputText,
                activeOtherVerificationId,
                isActiveVerificationMessage,
                openOtherInput,
                selectVerificationOption,
                submitOtherInput,
                submitVerificationAnswer
            };
        }
    });

    // Vue 错误处理器（通过服务器配置控制）
    fetch('/api/system/server-config')
        .then(resp => resp.json())
        .then(cfg => {
            if (cfg.data?.enable_vue_error_output) {
                app.config.errorHandler = (err, vm, info) => {
                    console.error('[Vue Error]', info, err);
                };
                console.info('[Vue] 错误输出已启用（enable_vue_error_output: true）');
            }
        })
        .catch(() => {});

    // i18n 初始化 - 先加载翻译文件，再挂载 Vue 应用
    window.__STATIC_VERSION = window.__STATIC_VERSION || '';
    ZJTi18n.init(['common', 'marketing_agent']).then(() => {
        // 注册 Vue i18n 插件
        app.use(window.ZJTi18nVue);
        app.mount('#app');

        // 移除挂载前静态 loading（#app 内 isInitializing 遮罩会接力展示）
        const preMountLoader = document.getElementById('pre-mount-loader');
        if (preMountLoader) {
            preMountLoader.remove();
        }

        // 扫描 DOM 中的 data-i18n 属性（如 <title>）
        if (window.ZJTi18nDOM) {
            ZJTi18nDOM.scanDOM();
        }

        // 初始化语言切换器到页面头部
        if (window.ZJTi18nSwitcher) {
            ZJTi18nSwitcher.attachToHeader();
        }
    });
