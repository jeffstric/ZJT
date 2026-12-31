import {
    assetFromApi,
    buildStoryboardTitle,
    sceneFromApi,
    scenesFromApi,
    dialogueFromApi,
} from './adapters.js';
import { t } from './utils.js';
import { resolveSubmitFrameUrls } from './frame_mention.js';

const state = {
    storyboardId: null,
    worldId: null,
    episodeNumber: 1,
    /** 当前世界下可切换的集列表（/api/storyboard/folders） */
    episodeFolders: [],
    episodeFoldersLoaded: false,
    episodeFoldersLoading: false,
    showEpisodePicker: false,
    /** 管理员集列表范围：mine | all | user */
    episodeOwnerScope: 'mine',
    episodeOwnerQuery: '',
    episodeOwnerHint: '',
    isStoryboardAdmin: false,
    storyboardAdminKnown: false,
    scriptId: null,
    workflowId: null,
    userId: null,
    authToken: null,
    // storyboard_spatial_generation：/api/edition 能力位（3D 空间商业实现
    // 是否可用）。旧响应未带该字段时按 false 处理（与后端 fail-closed 一致）。
    editionInfo: { mode: 'community', mode_label: '社区版', storyboard_spatial_generation: false },
    /** 系统 features 探查（如 dialogue_emotion_tts） */
    serverFeatures: {},

    /**
     * 对白情感向量编辑弹窗
     * @type {{ open: boolean, dialogueId: number|null, values: number[], saving: boolean, error: string }}
     */
    emoVecEditor: {
        open: false,
        dialogueId: null,
        values: [0, 0, 0, 0, 0, 0, 0, 0],
        saving: false,
        error: '',
    },

    title: '故事板',
    style: '',
    workflowRatio: '16:9',
    /**
     * 主预览逻辑分辨率档位（与视频生成 videoResolution 独立）。
     * 短边像素：480p / 720p（默认）/ 1080p；与 workflowRatio 合成逻辑画布。
     */
    previewResolution: '720p',
    computingPower: null,

    /**
     * 左下角算力消耗提示（直填生图/直连视频提交成功后写入）。
     * 形如 { power: 5, label: '生图' }；null 时不渲染提示行。
     */
    lastPowerSpend: null,

    /**
     * 比例门禁：世界内首个故事板创建前为 true。
     * 为 true 时禁止拆分/生图/生视频/导出等一切业务操作。
     */
    ratioGateActive: false,
    showRatioConfirmDialog: false,
    pendingCreateRatio: '16:9',
    ratioConfirmError: '',
    isCreatingStoryboard: false,
    /** @type {{ needs_ratio_confirm?: boolean, workflow_ratio?: string|null, source_episode_number?: number|null, storyboard_count?: number }|null} */
    createDefaults: null,

    scenes: [],
    currentSceneId: null,
    /** 按分镜缓存右侧图片/视频候选列表。 */
    sceneCandidates: {},
    /** 按分镜缓存音色替换任务（GET/POST /voice-replace）。 */
    voiceReplaceBySceneId: {},
    /** 按分镜、资产类型隔离候选上传状态，避免切换分镜后串台。 */
    candidateUploadsBySceneId: {},
    /** 按分镜和 asset id 隔离候选删除状态。 */
    candidateDeletesBySceneId: {},
    /**
     * 候选取消过程（图片/视频通用）：ai_tool_id → 'busy' | 'cancelling' | 'cancelled'。
     * 本地标记用来挡住进行中的旧轮询把已取消卡片写回「生成中」。
     */
    sceneTaskCancelByToolId: {},
    activeTab: 'scene',          // 'scene' | 'dialogue'（音乐 Tab 已移除）
    viewMode: 'timeline',
    batchSelection: {
        active: false,
        selectedSceneIds: {},
        submittingAction: '',
    },
    /** 正在复制的分镜 id（in-flight 守卫，防止连点产生重复副本） */
    duplicatingSceneId: null,
    /** 智能插入分镜进行中（in-flight 守卫 + 插入位加载态展示） */
    isSmartInserting: false,
    chatMode: 'dialogue',
    inputMessage: '',
    // 视频生成模式图片输入模式：first_last_frame | multi_reference（对齐 marketing_agent）
    // 初始默认参考生视频（2026-11-08 起，与 video_workflow 分镜节点新建默认一致）；
    // 已保存的 config_json 偏好经 restoreUiConfig 恢复，不受此默认影响；
    // 所选模型不支持参考生时由 ensureVideoImageModeSupported 拉回其支持的首个模式
    videoImageMode: 'multi_reference',
    // 视频槽位媒体：[{id, role:'first_frame'|'last_frame'|'reference', source:'scene'|'upload', url, thumbnailUrl, name, uploading}]
    videoMediaItems: [],
    // 用户手动移除首帧/尾帧后，在当前分镜内不再自动注入（切换分镜清除）
    videoFirstFrameDismissedSceneId: null,
    videoLastFrameDismissedSceneId: null,
    showVideoModePanel: false,
    // 视频生成偏好（齿轮配置，故事板级 config_json）
    videoDurationMode: 'auto', // 'auto' | number
    videoResolution: null,
    clipToAudioDuration: false,
    /**
     * 是否处理人脸（仅 Seedance 2.0 系列商业版生效；默认不勾选）。
     * 提交时由 getEffectiveEnableFaceMask() 结合模型 needs_face_mask 与版本计算。
     */
    enableFaceMask: false,
    // 兼容旧字段：同步自 videoMediaItems 中 role=reference 的上传项
    referenceImages: [],
    agentMessages: [],
    /** 按分镜隔离 Agent 运行态，避免一个分镜的任务锁住其他分镜。 */
    agentRunsBySceneId: {},
    /** 按分镜缓存对话消息，后台流不得写入当前其他分镜的消息列表。 */
    agentMessagesBySceneId: {},
    /** 分镜助手历史消息区是否展开 */
    agentChatHistoryOpen: true,
    /** 媒体栈多图展开（触控/点击兜底；桌面主要靠 hover） */
    mediaStackExpanded: false,
    /** 长消息展开 id 集合：Set 或普通对象 map */
    expandedAgentMessageIds: {},
    /**
     * 聊天历史浮层是否固定展开（点击「展开」完整内容时置 true，
     * 避免 rerender 丢失 :hover 导致浮层消失）
     */
    agentChatLogPinned: false,
    /**
     * 分镜助手正文字号档位：-2…+8，基准 12px，每档 ±1px（约 10–20px，照顾大龄用户）
     * 持久化 key: storyboard_agentChatFontStep
     */
    agentChatFontStep: 0,
    aiOptimize: true,
    subtitleEnabled: true,
    /**
     * 导出字幕显示方式：'smart' 按配音语音时间轴逐句显示（默认），
     * 'block' 整条对白折行分页（旧行为）。随 UI 配置持久化。
     */
    subtitleMode: 'smart',
    /**
     * 导出字幕左右边距（画面宽比例 0~0.18，默认 0.07）。
     * 预览字幕实时应用，导出时透传后端写入 ASS MarginL/MarginR。
     */
    subtitleSideMarginRatio: 0.07,
    /** 预览控制条上的字幕设置小面板开关 */
    showSubtitleSettings: false,
    isPlaying: false,
    currentTime: 0,
    // 时间轴预览播放细粒度状态（由 playback.js 维护）
    playback: {
        sceneId: null,
        sceneLocalTime: 0,
        audioDialogueId: null,
        status: 'idle', // idle | playing | paused | ended
        generation: 0,
        buffering: false, // 本镜媒体预加载中，时钟未走
    },

    // 算力日志 / 充值弹窗
    showPowerLogsModal: false,
    showRechargeModal: false,
    rechargeState: 'loading', // loading | packages | qrcode | error
    rechargePackages: [],
    selectedRechargePackage: null,
    rechargeQrCodeUrl: '',
    rechargeError: '',
    showMentionPopup: false,
    showGlobalStyleDialog: false,
    // 分镜编辑弹框（grid 视图卡片「编辑」按钮触发；编辑 title/difficulty/act_name）
    showSceneEditDialog: false,
    sceneEditTargetId: null,
    sceneEditSaving: false,
    sceneEditError: '',
    videoTypeSwitch: {
        saving: false,
        targetType: null,
        previousType: null,
    },
    /** 批量生成视频确认弹窗：打开时异步试算预计算力，确认后才提交批次 */
    videoBatchConfirm: {
        open: false,
        loading: false,
        estimate: null,
        error: '',
        submitting: false,
    },
    mentionTab: 'character',
    /** @ 之后的筛选词：弹窗打开期间输入到光标的文字，列表只留名称命中的条目
     *  （见 mention_filter.js）。弹窗关闭即清空。 */
    mentionQuery: '',
    /** 键盘 ↑↓ 在弹窗可选项里的高亮下标；筛选词/tab 变化时归零 */
    mentionActiveIndex: 0,
    /** 共享资产库提及条目：[{id, name, thumb}]（提及菜单/胶囊层共用）。
     * 目录式懒加载后此池随浏览渐进填充，另由 chat_mention_chips.js 按
     *  历史 token 兜底拉取详情（见 ensureAssetMentionItemsByIds）。 */
    assetMentionItems: [],
    /** 资产 tab 目录两级懒加载视图（见 events.js loadAssetMentionPage）：
     *  groups=分组目录；assets=某分组内资产（滚动翻页）；
     *  search=@ 后带筛选词，按 keyword 跨组搜索（同样翻页）。 */
    assetMentionView: { mode: 'groups', groupId: null, groupName: '', keyword: '', page: 0, items: [], hasMore: false, loading: false },
    assetMentionGroups: [],
    assetMentionUngroupedCount: 0,
    assetMentionGroupsLoaded: false,
    isSaving: false,
    error: '',
    showGenerateFromScriptDialog: false,
    /** 拆分弹窗内「文生图模型」默认折叠，点开后本会话保持展开 */
    scriptSplitTextToImageOpen: false,
    isGeneratingFromScript: false,
    generateFromScriptError: '',
    autoImageSequenceMode: 'balanced',
    autoImageBatch: {
        batchId: null,
        status: 'idle',
        totalCount: 0,
        completedCount: 0,
        runningCount: 0,
        pendingCount: 0,
        failedCount: 0,
        skippedCount: 0,
        itemsBySceneId: {},
        message: '',
        submitting: false,
    },
    autoImageLocationGate: {
        status: 'idle',
        errorCode: '',
        message: '',
        blockers: [],
        affectedSceneIds: [],
        retryAfterMs: 0,
    },
    /** 批量生成缺失视频（时间轴「批量生成视频」） */
    autoVideoBatch: {
        batchId: null,
        status: 'idle',
        totalCount: 0,
        completedCount: 0,
        runningCount: 0,
        pendingCount: 0,
        failedCount: 0,
        skippedCount: 0,
        itemsBySceneId: {},
        message: '',
        submitting: false,
    },
    // 剧本拆分参数（与 video_workflow 剧本节点保持一致：true/true/false/15）
    maxGroupDuration: 15,
    /** 总分镜时长控制倍率：0=不限制，N=分镜总时长上限为剧本估算时长×N（1/2/3） */
    totalDurationMultiplier: 0,
    /** 拆分弹窗展示估算用的剧本正文（打开弹窗时懒加载，仅在估算 hint 中使用） */
    scriptContentForEstimate: '',
    scriptContentEstimateLoading: false,
    forceMediumShot: true,
    noBgMusic: true,
    splitMultiDialogue: false,
    /** 剧本拆分语言；空字符串表示中文（默认）。 */
    scriptDialogueLanguage: '',
    scriptPromptLanguage: '',
    /** 自定义输入和折叠面板仅用于弹窗交互，实际值由上面两个字段持久化。 */
    scriptDialogueLanguageCustom: false,
    scriptPromptLanguageCustom: false,
    scriptLanguageOptionsOpen: false,
    /** 是否开启拆分质检（开启后多轮拆分+质检，耗时与算力显著增加） */
    enableScriptSplitQc: false,
    /** 质检最大循环次数 1–5，超次强制用最后一轮结果 */
    scriptSplitQcMaxRounds: 2,
    /** 拆分时检测角色形象变化并自动生成角色变体参考图（换装/变身等） */
    enableCharacterVariant: true,
    /** 「生成 3D 导演台」：效果模式拆分时为每镜生成 three_scene_code
     * （three.js 空间代码，故事板 3D 预览 / 工作流导演台的数据源）。默认关闭。 */
    enableDirectorStage: false,
    /** 最近一次生成分镜时实际使用的「生成 3D 导演台」值（后端生成时写入
     * config_json 的 directorStageGenerated）。缺省 true：旧故事板无该字段时
     * 保持展示 3D 入口，向后兼容。 */
    directorStageGenerated: true,
    /** 异步 3D 生成状态（storyboard_spatial_prompt_plan.md P4）：GET
     * spatial-3d-status 的最新载荷 {enabled, task, shots}；spatial_3d_status.js 维护。 */
    spatial3dStatus: null,

    // 生成分镜进度弹框
    showGenerateProgressDialog: false,
    generateProgressSteps: [],
    generateProgressStepIndex: -1,
    generateProgressError: '',
    /** 后端 script_split_task.progress 提供的真实总体进度（0～100） */
    generateProgressPercent: 0,
    /** 后端当前阶段文案，例如“正在拆分第 2/4 段” */
    generateProgressMessage: '正在准备任务',
    // 剧本分段拆分任务 ID（异步化后用于轮询恢复，见设计文档 §15）
    generateFromScriptTaskId: null,

    // 模型配置弹框
    showModelConfigModal: false,
    currentConfigTab: 'dialogue', // dialogue | image | video

    characters: [],
    locations: [],
    props: [],

    // 模型列表与选择（task_id 作为生成时的 task_type）
    // 旧字段保留向前兼容
    imageModels: [],
    videoModels: [],
    digitalHumanModels: [],
    selectedImageTaskId: null,
    selectedVideoTaskId: null,
    selectedTextToImageTaskId: null,
    selectedImageEditTaskId: null,
    selectedTextToVideoTaskId: null,
    selectedImageToVideoTaskId: null,
    selectedReferenceToVideoTaskId: null,
    selectedDigitalHumanTaskId: null,

    // 新增分类（后端已返回，第一版前端仅消费 text_to_image + image_to_video）
    textToImageModels: [],
    imageEditModels: [],
    textToVideoModels: [],
    imageToVideoModels: [],
    modelCatalog: null,

    // 对话模型（LLM），参考 script_writer，需要按供应商分组
    llmModels: [],
    llmVendors: [],
    llmCatalog: null,
    selectedLlmModel: null,
    selectedScriptSplitLlmModel: null,

    // 思考模式（对齐 script_writer；与 localStorage lastThinkingState 共用）
    enableThinking: false,
    thinkingEffort: 'medium', // low | medium | high
    thinkingExplicitlyDisabled: false,
};

const THINKING_STATE_KEY = 'lastThinkingState';

function normalizeNumericId(value) {
    if (value === null || value === undefined || value === '') return null;
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : value;
}

function getLlmModelValue(model) {
    if (!model) return '';
    return model.model || model.name || model.id || model.model_id || '';
}

function getLlmModelId(model) {
    if (!model) return null;
    return model.model_id || model.id || null;
}

function sameOptionalVendor(left, right) {
    if (left === null || left === undefined || left === '') return true;
    if (right === null || right === undefined || right === '') return true;
    return String(left) === String(right);
}

function resolveLlmModelSelection(selection) {
    if (!selection) return null;

    const rawModel = typeof selection === 'object'
        ? (selection.model || selection.name || '')
        : String(selection || '');
    const rawModelId = typeof selection === 'object'
        ? (selection.model_id || selection.id || null)
        : null;
    const rawVendorId = typeof selection === 'object'
        ? (selection.vendor_id ?? selection.vendorId ?? null)
        : null;

    let matched = null;
    const models = state.llmModels || [];
    if (rawModelId !== null && rawModelId !== undefined && rawModelId !== '') {
        matched = models.find(model =>
            String(getLlmModelId(model)) === String(rawModelId)
            && sameOptionalVendor(rawVendorId, model.vendor_id)
        );
    }
    if (!matched && rawModel) {
        matched = models.find(model =>
            String(getLlmModelValue(model)) === String(rawModel)
            && sameOptionalVendor(rawVendorId, model.vendor_id)
        );
    }

    // 目录未加载（请求失败/超时/尚未返回）时保持原样透传：没有判据说它已失效，
    // 误判会让本来可用的模型被清掉。
    if (!matched && !models.length && typeof selection === 'object' && rawModelId) {
        matched = selection;
    }
    // 目录已加载却匹配不到 ⇒ 该模型已下线/供应商未配置/被禁用，绝不再透传：
    // 透传会把死模型发给后端（three-scene-chat 报「模型调用失败」的真机案例）。
    if (!matched) return null;

    const resolved = {
        model: getLlmModelValue(matched) || rawModel,
        model_id: normalizeNumericId(getLlmModelId(matched) || rawModelId),
        vendor_id: normalizeNumericId(matched.vendor_id ?? rawVendorId),
    };
    if (matched.name) resolved.name = matched.name;
    return resolved;
}

export function resolveSelectedLlmModel(selection = state.selectedLlmModel) {
    const resolved = resolveLlmModelSelection(selection);
    if (resolved) {
        state.selectedLlmModel = resolved;
    } else if ((state.llmModels || []).length && selection === state.selectedLlmModel) {
        // 目录已加载且当前选择确实失效：清掉，让调用方走「请先选择模型」分支，
        // 而不是继续把死模型发给后端。
        state.selectedLlmModel = null;
    }
    return resolved;
}

export function resolveSelectedScriptSplitLlmModel(selection = state.selectedScriptSplitLlmModel) {
    const resolved = resolveLlmModelSelection(selection || state.selectedLlmModel);
    if (resolved) {
        state.selectedScriptSplitLlmModel = resolved;
    } else if ((state.llmModels || []).length && selection === state.selectedScriptSplitLlmModel) {
        state.selectedScriptSplitLlmModel = null;
    }
    return resolved;
}

/**
 * 按目录挑默认对话模型：性价比档 → deepseek-v4-flash → qwen3.5-plus → 首个。
 * 目录为空返回 null（调用方不覆盖现有选择）。
 */
export function pickDefaultLlmModel(models = state.llmModels, scene = 'llm.chat') {
    const list = Array.isArray(models) ? models : [];
    if (!list.length) return null;
    const catalogApi = typeof window !== 'undefined' ? window.ModelCatalog : null;
    let hit = null;
    if (catalogApi) {
        const collapsed = catalogApi.collapseLlmModels(list, scene, state.llmCatalog);
        hit = catalogApi.findCollapsedByTrack(collapsed, 'value')?.defaultRoute || null;
    }
    if (!hit) {
        hit = list.find((m) => {
            const name = String(m.model || m.name || '').toLowerCase();
            const vendor = String(m.vendor_name || '').toLowerCase();
            return name.includes('deepseek-v4-flash') && vendor.includes('deepseek');
        });
    }
    if (!hit) {
        hit = list.find((m) => String(m.model || m.name || '').toLowerCase().includes('qwen3.5-plus'));
    }
    return hit || list[0];
}

/**
 * 对话模型兜底：未选/已失效时落到目录默认，并记住选择。
 * 供 bootstrap 与 setModels（目录到位即回落，不留 null 窗口）复用。
 */
export function applyDefaultLlmModelSelection(scene = 'llm.chat') {
    if (state.selectedLlmModel || !(state.llmModels || []).length) return state.selectedLlmModel;
    const hit = pickDefaultLlmModel(state.llmModels, scene);
    if (!hit) return null;
    const val = hit.model || hit.name || hit.id || '';
    const modelId = hit.model_id || hit.id || '';
    state.selectedLlmModel = modelId
        ? { model: val, model_id: modelId, vendor_id: hit.vendor_id || null }
        : val;
    resolveSelectedLlmModel();
    try {
        localStorage.setItem('storyboard_lastSelectedLlmModel', JSON.stringify(state.selectedLlmModel));
    } catch (e) { /* ignore */ }
    return state.selectedLlmModel;
}

/**
 * 解析当前选中 LLM 的元信息（含 supports_thinking / vendor）。
 * @param {object|string|null} selection 默认 selectedLlmModel
 */
export function getSelectedLlmMeta(selection = state.selectedLlmModel) {
    const models = state.llmModels || [];
    const vendors = state.llmVendors || [];
    let matched = null;
    if (selection && typeof selection === 'object') {
        const mid = selection.model_id || selection.id;
        const vid = selection.vendor_id;
        const name = selection.model || selection.name || '';
        matched = models.find(m => {
            if (mid != null && String(m.model_id || m.id) === String(mid)) {
                if (vid == null || vid === '') return true;
                return String(m.vendor_id || '') === String(vid);
            }
            return name && String(m.model || m.name || '') === String(name);
        }) || null;
    } else if (selection) {
        matched = models.find(m => String(m.model || m.name || m.id) === String(selection)) || null;
    }
    if (!matched && models.length) matched = models[0];

    const vendorId = matched?.vendor_id;
    const vendor = vendors.find(v => String(v.id || v.vendor_name) === String(vendorId))
        || vendors.find(v => String(v.vendor_name) === String(matched?.vendor_name));
    const vendorName = String(
        vendor?.vendor_name || matched?.vendor_name || matched?.vendor || ''
    ).toLowerCase();
    const modelName = String(matched?.model || matched?.name || '').toLowerCase();
    const supportsThinking = Boolean(
        matched?.supports_thinking === true
        || matched?.supports_thinking === 1
        || matched?.supports_thinking === '1'
        || matched?.supports_thinking === 'true'
    );
    return {
        model: matched,
        vendorName,
        modelName,
        supportsThinking,
        isDeepSeek: vendorName === 'deepseek'
            || modelName.includes('deepseek'),
        // effort 档位选择：volcengine（doubao 系）与 glmcn（GLM 系）。
        // GLM-5.3 为始终思考模型，thinking_effort 经后端
        // GLM_REASONING_EFFORT_MAP 映射，volcengine/glmcn 双供应商路径均可用
        isDoubaoEffort: vendorName === 'volcengine'
            || modelName.startsWith('doubao')
            || modelName.includes('doubao')
            || vendorName === 'glmcn'
            || modelName.startsWith('glm-'),
    };
}

/** 从 localStorage 恢复思考开关（与 script_writer 共用 key） */
export function loadThinkingStateFromStorage() {
    try {
        const raw = localStorage.getItem(THINKING_STATE_KEY);
        if (!raw) return;
        const saved = JSON.parse(raw);
        if (typeof saved.enabled === 'boolean') state.enableThinking = saved.enabled;
        if (saved.effort && ['low', 'medium', 'high'].includes(saved.effort)) {
            state.thinkingEffort = saved.effort;
        }
        state.thinkingExplicitlyDisabled = Boolean(saved.explicitlyDisabled);
    } catch (_) { /* ignore */ }
}

/**
 * 按当前模型校正思考 UI 状态（DeepSeek 默认开等）。
 * @param {object|string|null} selection
 * @param {{ userToggled?: boolean }} [opts]
 */
export function applyThinkingDefaultsForModel(selection = state.selectedLlmModel, opts = {}) {
    const meta = getSelectedLlmMeta(selection);
    if (!meta.supportsThinking) {
        state.enableThinking = false;
        return meta;
    }
    if (opts.userToggled) {
        return meta;
    }
    // DeepSeek：用户未明确关过则默认开启
    if (meta.isDeepSeek && !state.thinkingExplicitlyDisabled) {
        state.enableThinking = true;
    } else if (!meta.isDeepSeek && !state.thinkingExplicitlyDisabled) {
        // 其它支持思考的模型：沿用 storage 中的 enabled，不强制开
        // loadThinkingStateFromStorage 已写入 enableThinking
    }
    return meta;
}

/** 持久化思考状态 */
export function saveThinkingStateToStorage(isUserAction = false) {
    if (isUserAction) {
        state.thinkingExplicitlyDisabled = !state.enableThinking;
    }
    try {
        localStorage.setItem(THINKING_STATE_KEY, JSON.stringify({
            enabled: Boolean(state.enableThinking),
            effort: state.thinkingEffort || 'medium',
            explicitlyDisabled: Boolean(state.thinkingExplicitlyDisabled),
        }));
    } catch (_) { /* ignore */ }
}

/** 请求体用的思考参数 */
export function getThinkingParams() {
    if (!state.enableThinking) {
        return { enable_thinking: false, thinking_effort: 'medium' };
    }
    const effort = ['low', 'medium', 'high'].includes(state.thinkingEffort)
        ? state.thinkingEffort
        : 'medium';
    return { enable_thinking: true, thinking_effort: effort };
}

export function initStateFromUrl() {
    const params = new URLSearchParams(window.location.search);
    state.storyboardId = params.get('id') ? parseInt(params.get('id'), 10) : null;
    state.worldId = params.get('world_id') ? parseInt(params.get('world_id'), 10) : null;
    state.episodeNumber = params.get('episode_number') ? parseInt(params.get('episode_number'), 10) : 1;
    state.scriptId = params.get('script_id') ? parseInt(params.get('script_id'), 10) : null;
    state.workflowId = params.get('workflow_id') ? parseInt(params.get('workflow_id'), 10) : null;

    // 身份只取自登录态（localStorage），绝不从 URL 读取 user_id：
    // URL 里的 user_id 是链接生成者的身份，转发给其他人后若作为 X-User-Id
    // 发送，会触发后端身份一致性校验返回 401（x_user_id_consistency_middleware）。
    // 规范化：必须是有效正整数，否则置 null，避免发送非法 X-User-Id 导致后端 422
    state.userId = null;
    const rawUserId = localStorage.getItem('user_id');
    if (rawUserId) {
        const parsed = parseInt(rawUserId, 10);
        if (!isNaN(parsed) && parsed > 0) {
            state.userId = parsed;
        }
    }

    // auth_token **只**从 localStorage 读取，绝不从 URL 获取（避免敏感 token 泄露在地址栏、referrer、日志、历史记录中）
    // 参考 web/script_writer.html 的实现方式：
    //   const AUTH_TOKEN = localStorage.getItem('auth_token') || '';
    // storyboard 页面与 script_writer 保持一致，不再依赖 ?auth_token= 传参
    state.authToken = localStorage.getItem('auth_token') || localStorage.getItem('token') || null;

    // 分镜助手字号档位（跨故事板）
    try {
        const raw = localStorage.getItem('storyboard_agentChatFontStep');
        if (raw != null && raw !== '') {
            const step = parseInt(raw, 10);
            if (Number.isFinite(step)) {
                state.agentChatFontStep = clampAgentChatFontStep(step);
            }
        }
    } catch (_) { /* ignore */ }
}

/** 分镜助手字号档位边界与计算（上限偏高，方便大龄用户） */
export const AGENT_CHAT_FONT_STEP_MIN = -2;
export const AGENT_CHAT_FONT_STEP_MAX = 8;
export const AGENT_CHAT_FONT_BASE_PX = 12;

export function clampAgentChatFontStep(step) {
    const n = Number(step);
    if (!Number.isFinite(n)) return 0;
    return Math.max(AGENT_CHAT_FONT_STEP_MIN, Math.min(AGENT_CHAT_FONT_STEP_MAX, Math.round(n)));
}

/** @returns {{ step: number, bodyPx: number, labelPx: number }} */
export function getAgentChatFontSizes(step = state.agentChatFontStep) {
    const s = clampAgentChatFontStep(step);
    const bodyPx = AGENT_CHAT_FONT_BASE_PX + s;
    const labelPx = Math.max(10, bodyPx - 1);
    return { step: s, bodyPx, labelPx };
}

export function setAgentChatFontStep(step) {
    const next = clampAgentChatFontStep(step);
    state.agentChatFontStep = next;
    try {
        localStorage.setItem('storyboard_agentChatFontStep', String(next));
    } catch (_) { /* ignore */ }
    return next;
}

/**
 * 将真实故事板 ID 同步到地址栏（不刷新页面）。
 * 剧本页等旧入口可能只带 world_id/episode_number/script_id；加载或创建成功后
 * 补上 id，确保复制、收藏和刷新后的 URL 都能直接定位到该故事板。
 */
export function syncStoryboardIdToUrl(storyboardId) {
    const id = Number(storyboardId);
    if (!Number.isInteger(id) || id <= 0) return;
    if (typeof window === 'undefined' || !window.location || !window.history) return;
    try {
        const url = new URL(window.location.href);
        if (url.searchParams.get('id') === String(id)) return;
        url.searchParams.set('id', String(id));
        window.history.replaceState(
            window.history.state,
            '',
            `${url.pathname}${url.search}${url.hash}`,
        );
    } catch (_) {
        // 地址栏同步失败不影响故事板正常加载
    }
}

export function loadStoryboardData(data) {
    const storyboard = data.storyboard || {};
    state.storyboardId = storyboard.id;
    syncStoryboardIdToUrl(state.storyboardId);
    state.worldId = storyboard.world_id || state.worldId;
    state.episodeNumber = storyboard.episode_number || state.episodeNumber;
    state.scriptId = storyboard.script_id || state.scriptId;
    state.workflowId = storyboard.workflow_id || state.workflowId;
    state.title = buildStoryboardTitle(storyboard);
    state.style = storyboard.style || '';
    state.workflowRatio = storyboard.workflow_ratio || '16:9';
    state.scenes = scenesFromApi(data.scenes || []);
    state.sceneCandidates = {};
    state.candidateUploadsBySceneId = {};
    state.candidateDeletesBySceneId = {};
    state.sceneTaskCancelByToolId = {};
    state.batchSelection = {
        active: false,
        selectedSceneIds: {},
        submittingAction: '',
    };
    state.showGenerateFromScriptDialog = false;
    state.isGeneratingFromScript = false;
    state.generateFromScriptError = '';

    if (!state.currentSceneId && state.scenes.length > 0) {
        state.currentSceneId = state.scenes[0].id;
    }
    if (state.currentSceneId && !getCurrentScene()) {
        state.currentSceneId = state.scenes[0] ? state.scenes[0].id : null;
    }
}

export function addSceneToState(rawScene) {
    const scene = sceneFromApi(rawScene);
    state.scenes = [...state.scenes, scene].sort((left, right) => left.sortOrder - right.sortOrder);
    state.currentSceneId = scene.id;
}

export function replaceSceneInState(rawScene) {
    const scene = sceneFromApi(rawScene);
    state.scenes = state.scenes.map(item => item.id === scene.id ? scene : item);
    state.currentSceneId = scene.id;
}

export function removeSceneFromState(sceneId) {
    state.scenes = state.scenes.filter(scene => scene.id !== sceneId);
    delete state.sceneCandidates?.[sceneId];
    delete state.candidateUploadsBySceneId?.[sceneId];
    delete state.candidateDeletesBySceneId?.[sceneId];
    if (state.currentSceneId === sceneId) {
        state.currentSceneId = state.scenes[0] ? state.scenes[0].id : null;
    }
}

// ==================== 对话状态 helpers ====================
export function addDialogueToState(sceneId, rawDialogue) {
    const scene = state.scenes.find(item => item.id === sceneId);
    if (!scene) return;
    scene.dialogues = [...scene.dialogues, dialogueFromApi(rawDialogue)]
        .sort((left, right) => (left.sortOrder || 0) - (right.sortOrder || 0));
}

export function replaceDialogueInState(rawDialogue) {
    const dialogue = dialogueFromApi(rawDialogue);
    for (const scene of state.scenes) {
        if (scene.dialogues.some(item => item.id === dialogue.id)) {
            scene.dialogues = scene.dialogues
                .map(item => (item.id === dialogue.id ? dialogue : item))
                .sort((left, right) => (left.sortOrder || 0) - (right.sortOrder || 0));
            return;
        }
    }
}

export function removeDialogueFromState(dialogueId) {
    for (const scene of state.scenes) {
        scene.dialogues = scene.dialogues.filter(item => item.id !== dialogueId);
    }
}

export function setAssets({ characters = [], locations = [], props = [] }) {
    state.characters = characters.map(assetFromApi);
    state.locations = locations.map(assetFromApi);
    state.props = props.map(assetFromApi);
}

// 跨故事板 task_id 记忆兜底：读取 localStorage 中上一次的选择，校验仍存在于当前可用模型列表后才采用；
// 无记忆（新用户/新浏览器）时优先取目录「性价比」档（track='value'，由后端 annotate_task_models 按
// config/model_catalog.py 标注），其次指定 short_key，再回退列表第一项，并把回退值写回 localStorage 固化。
// 只影响无记忆用户：已有 localStorage 记忆的用户沿用原选择，不做重置。
function pickRememberedTaskId(models, storageKey, preferredModelKey = null) {
    const preferredModel = models.find(m => m.track === 'value')
        || (preferredModelKey
            ? models.find(m => m.short_key === preferredModelKey)
                || models.find(m => m.key === preferredModelKey)
            : null);
    const fallback = preferredModel?.task_id ?? models[0].task_id;
    let remembered = null;
    try {
        remembered = localStorage.getItem(storageKey);
    } catch {}
    if (remembered != null && models.some(m => String(m.task_id) === String(remembered))) {
        return Number(remembered);
    }
    try {
        localStorage.setItem(storageKey, String(fallback));
    } catch {}
    return fallback;
}

function resolveAvailableTaskId(current, models, storageKey, preferredModelKey = null) {
    if (!Array.isArray(models) || !models.length) return null;
    if (current != null && models.some(m => String(m.task_id) === String(current))) {
        return Number(current);
    }
    return pickRememberedTaskId(models, storageKey, preferredModelKey);
}

export function setModels({
    image_models,
    video_models,
    digital_human_models,
    // 新分类（可选，未传则不覆盖）
    text_to_image_models,
    image_edit_models,
    text_to_video_models,
    image_to_video_models,
    // LLM（可选）
    llm_models,
    llm_catalog,
    catalog,
} = {}) {
    if (image_models !== undefined) state.imageModels = image_models;
    if (video_models !== undefined) state.videoModels = video_models;
    if (digital_human_models !== undefined) state.digitalHumanModels = digital_human_models;

    if (text_to_image_models !== undefined) {
        state.textToImageModels = text_to_image_models;
    } else if (image_models !== undefined) {
        state.textToImageModels = image_models;
    }
    if (image_edit_models !== undefined) state.imageEditModels = image_edit_models;
    if (text_to_video_models !== undefined) state.textToVideoModels = text_to_video_models;
    if (image_to_video_models !== undefined) {
        state.imageToVideoModels = image_to_video_models;
    } else if (video_models !== undefined) {
        state.imageToVideoModels = video_models;
    }

    // 五类模型分别校验；陈旧/隐藏 ID 不在服务端列表时立即清除并回退。
    if (state.textToImageModels.length) {
        state.selectedTextToImageTaskId = resolveAvailableTaskId(
            state.selectedTextToImageTaskId ?? state.selectedImageTaskId,
            state.textToImageModels,
            'storyboard_lastSelectedImageTaskId',
            'gpt-image-2',
        );
    }
    if (state.imageEditModels.length) {
        // key 带 _v2：2026-08 默认图片编辑模型切换为 GPT Image 2 时强制旧记忆作废一次
        state.selectedImageEditTaskId = resolveAvailableTaskId(
            state.selectedImageEditTaskId ?? state.selectedImageTaskId,
            state.imageEditModels,
            'storyboard_lastSelectedImageEditTaskId_v2',
            'gpt-image-2',
        );
    }
    if (state.textToVideoModels.length) {
        state.selectedTextToVideoTaskId = resolveAvailableTaskId(
            state.selectedTextToVideoTaskId ?? state.selectedVideoTaskId,
            state.textToVideoModels,
            'storyboard_lastSelectedTextToVideoTaskId',
        );
    }
    if (state.imageToVideoModels.length) {
        // 图生视频槽位只接受首帧/首尾帧模型；Vidu-Q2 等仅参考图模型归参考槽位。
        state.selectedImageToVideoTaskId = resolveAvailableTaskId(
            state.selectedImageToVideoTaskId ?? state.selectedVideoTaskId,
            getImageToVideoSlotModels(),
            'storyboard_lastSelectedVideoTaskId',
        );
        state.selectedReferenceToVideoTaskId = resolveAvailableTaskId(
            state.selectedReferenceToVideoTaskId ?? state.selectedVideoTaskId,
            getReferenceToVideoSlotModels(),
            'storyboard_lastSelectedReferenceToVideoTaskId',
            'minimax_h3_r2v',
        );
    }
    state.selectedImageTaskId = state.selectedTextToImageTaskId;
    state.selectedVideoTaskId = state.selectedImageToVideoTaskId;
    if (digital_human_models && digital_human_models.length) {
        // 优先 MiniMax H3（task_id=35 / short_key 含 minimax）
        const minimax = digital_human_models.find(
            (m) => Number(m.task_id) === 35
                || String(m.short_key || '').includes('minimax')
                || String(m.key || '').includes('minimax'),
        );
        const preferred = minimax || digital_human_models[0];
        if (state.selectedDigitalHumanTaskId == null) {
            state.selectedDigitalHumanTaskId = preferred.task_id;
        } else {
            const stillValid = digital_human_models.some(
                (m) => String(m.task_id) === String(state.selectedDigitalHumanTaskId),
            );
            if (!stillValid) state.selectedDigitalHumanTaskId = preferred.task_id;
        }
    }

    if (catalog !== undefined) state.modelCatalog = catalog;
    if (llm_catalog !== undefined) state.llmCatalog = llm_catalog;
    if (llm_models !== undefined) {
        state.llmModels = llm_models;
        if (state.selectedLlmModel) {
            resolveSelectedLlmModel();
        }
        if (state.selectedScriptSplitLlmModel) {
            resolveSelectedScriptSplitLlmModel();
        }
        // 目录到位后，陈旧选择（模型已下线/供应商未配置）会被上面判失效并清空。
        // 必须立刻回落到目录默认：留着 null 会被 serializeUiConfig 原样写回
        // 服务端 config_json，覆盖掉用户原来的选择。
        if (!state.selectedLlmModel) {
            applyDefaultLlmModelSelection();
        }
        if (!state.selectedScriptSplitLlmModel && state.selectedLlmModel) {
            state.selectedScriptSplitLlmModel = typeof state.selectedLlmModel === 'object'
                ? { ...state.selectedLlmModel }
                : state.selectedLlmModel;
            resolveSelectedScriptSplitLlmModel();
            try {
                localStorage.setItem(
                    'storyboard_lastScriptSplitLlmModel',
                    JSON.stringify(state.selectedScriptSplitLlmModel),
                );
            } catch (e) { /* ignore */ }
        }
    }
}

export function setLlmVendors(vendors = []) {
    state.llmVendors = vendors;
}

export function getCurrentScene() {
    return state.scenes.find(scene => scene.id === state.currentSceneId) || null;
}

function agentSceneKey(sceneId) {
    return sceneId === null || sceneId === undefined ? '' : String(sceneId);
}

export function isSceneAgentRunning(sceneId = state.currentSceneId) {
    const key = agentSceneKey(sceneId);
    return Boolean(key && state.agentRunsBySceneId[key]?.running);
}

export function startSceneAgentRun(sceneId, taskId = null) {
    const key = agentSceneKey(sceneId);
    if (!key) return null;
    const previous = state.agentRunsBySceneId[key] || {};
    const run = {
        ...previous,
        running: true,
        taskId: taskId || previous.taskId || null,
    };
    state.agentRunsBySceneId = { ...state.agentRunsBySceneId, [key]: run };
    return run;
}

export function setSceneAgentTaskId(sceneId, taskId) {
    return startSceneAgentRun(sceneId, taskId);
}

export function finishSceneAgentRun(sceneId, expectedTaskId = null) {
    const key = agentSceneKey(sceneId);
    const current = key ? state.agentRunsBySceneId[key] : null;
    if (!current) return false;
    if (expectedTaskId && current.taskId && String(current.taskId) !== String(expectedTaskId)) {
        return false;
    }
    const next = { ...state.agentRunsBySceneId };
    delete next[key];
    state.agentRunsBySceneId = next;
    return true;
}

export function setSceneAgentMessages(sceneId, messages = []) {
    const key = agentSceneKey(sceneId);
    if (!key) return [];
    const normalized = Array.isArray(messages) ? messages.slice(-40) : [];
    state.agentMessagesBySceneId = {
        ...state.agentMessagesBySceneId,
        [key]: normalized,
    };
    if (String(state.currentSceneId) === key) {
        state.agentMessages = normalized;
    }
    return normalized;
}

export function appendSceneAgentMessage(sceneId, message) {
    const key = agentSceneKey(sceneId);
    if (!key || !message) return [];
    const previous = state.agentMessagesBySceneId[key] || [];
    return setSceneAgentMessages(sceneId, [...previous.slice(-39), message]);
}

export function activateSceneAgentMessages(sceneId) {
    const key = agentSceneKey(sceneId);
    state.agentMessages = key ? (state.agentMessagesBySceneId[key] || []) : [];
    return state.agentMessages;
}

export function getTotalDuration() {
    return state.scenes.reduce((total, scene) => total + (scene.duration || 0), 0);
}

/** 单条可展示媒体 URL（排除逗号拼接多图） */
export function isRenderableMediaUrl(url) {
    if (url == null) return false;
    const value = String(url).trim();
    if (!value) return false;
    if (value.includes(',')) return false;
    return true;
}

/** 将相对 /upload 路径转为绝对 http(s)，满足后端/Agent 校验 */
export function toAbsoluteMediaUrl(url) {
    if (!isRenderableMediaUrl(url)) return '';
    const value = String(url).trim();
    if (/^https?:\/\//i.test(value)) return value;
    if (value.startsWith('//') && typeof window !== 'undefined') {
        return `${window.location.protocol}${value}`;
    }
    if (typeof window === 'undefined') return value;
    if (value.startsWith('/')) return `${window.location.origin}${value}`;
    return `${window.location.origin}/${value}`;
}

export function getSelectedVideoModel() {
    const hasInputs = state.videoMediaItems?.some(item => item?.url);
    const isReference = state.videoImageMode === 'multi_reference' || state.videoImageMode === 'first_last_with_ref';
    // 参考模式固定解析「参考视频槽」模型（与提交链路 getSelectedVideoTaskId 口径一致）：
    // 不能因「尚无输入图」落到文生视频模型，否则模式能力判断（supported_image_modes/
    // 最大参考图数/分辨率档位）会与实际提交模型错位
    const taskId = isReference
        ? state.selectedReferenceToVideoTaskId
        : (!hasInputs
            ? state.selectedTextToVideoTaskId
            : state.selectedImageToVideoTaskId);
    const models = isReference
        ? getReferenceToVideoSlotModels()
        : (!hasInputs
            ? state.textToVideoModels
            : getImageToVideoSlotModels());
    return models.find(m => String(m.task_id) === String(taskId)) || models[0] || null;
}

function allImageToVideoModels() {
    return state.imageToVideoModels.length ? state.imageToVideoModels : state.videoModels;
}

/** 图生视频槽位：仅支持首帧/首尾帧的模型（缺省 supported_image_modes 视为首尾帧） */
export function getImageToVideoSlotModels() {
    return allImageToVideoModels().filter(m => getSupportedVideoImageModes(m).includes('first_last_frame'));
}

/** 参考视频槽位：多参考图或参考音视频模型（含仅参考图的 Vidu-Q2） */
export function getReferenceToVideoSlotModels() {
    return allImageToVideoModels().filter(m => {
        const modes = m.supported_image_modes || m.supportedImageModes || [];
        return modes.includes('multi_reference') || m.supports_ref_audio_video === true;
    });
}

/** 默认图生视频模型（拆分弹窗 / 批量 / 有首帧路径） */
export function getSelectedImageToVideoModel() {
    const models = getImageToVideoSlotModels();
    const taskId = state.selectedImageToVideoTaskId;
    return models.find(m => String(m.task_id) === String(taskId)) || models[0] || null;
}

export function modelNeedsFaceMask(model = null) {
    const m = model || getSelectedImageToVideoModel();
    return !!(m && m.needs_face_mask === true);
}

/**
 * 3D 空间商业能力是否可用（/api/edition 的 storyboard_spatial_generation 位）。
 * 与后端 Provider 可用性同源：社区版/旧商业包缺新 Provider/授权失效时为 false，
 * 前端据此锁定 3D 预览入口、生成开关、补建、机位 AI 对话、底图与审查等商业操作；
 * 普通生图与数据读写不受影响。
 */
export function isSpatialGenerationAvailable() {
    return state.editionInfo?.storyboard_spatial_generation === true;
}

export function isEnterpriseEdition() {
    return String(state.editionInfo?.mode || '').toLowerCase() === 'enterprise';
}

/**
 * 提交生视频时的有效 enable_face_mask：
 * 商业版 + Seedance 2.0 系列 + 用户勾选 三者同时满足才为 true。
 */
export function getEffectiveEnableFaceMask(model = null) {
    const m = model || getSelectedImageToVideoModel();
    if (!modelNeedsFaceMask(m) || !isEnterpriseEdition()) return false;
    return state.enableFaceMask === true;
}

export function getSelectedImageTaskId(hasReferences = true) {
    return hasReferences ? state.selectedImageEditTaskId : state.selectedTextToImageTaskId;
}

/**
 * 组合当前分镜的画面提示词（「直填生图」模式的文本框预填基线）。
 * 与实际生图链路 services/storyboard_agent_cli_service.py:_compose_image_prompt
 * 对齐：scene_desc 为主体，辅以 perspective / style；不拼 character_desc
 * （该字段只是「、」连接的角色名列表，实际链路中角色外貌由参考图注入，
 * 拼进文本只会污染画面提示词）。
 */
export function composeSceneImagePrompt(scene = null) {
    const pj = scene?.promptJson || {};
    return [pj.perspective, pj.style, pj.scene_desc]
        .map((part) => String(part || '').trim())
        .filter(Boolean)
        .join('，');
}

/**
 * 左下角直填框仍等于修改前的提示词时，返回应写入的新文本。
 * 用户已经改过文本框时返回 null。
 */
export function nextDirectInputIfUnedited(current, previous, next) {
    const before = previous == null ? '' : String(previous);
    const after = next == null ? '' : String(next);
    const text = current == null ? '' : String(current);
    if (text !== before || text === after) return null;
    return after;
}

export function getSelectedVideoTaskId({ hasInputs = true, imageMode = state.videoImageMode } = {}) {
    if (!hasInputs) return state.selectedTextToVideoTaskId;
    if (imageMode === 'multi_reference' || imageMode === 'first_last_with_ref') {
        return state.selectedReferenceToVideoTaskId;
    }
    return state.selectedImageToVideoTaskId;
}

export function applyMediaPreferenceProfiles(profiles = {}) {
    const mapping = {
        'image.text_to_image': 'selectedTextToImageTaskId',
        'image.image_edit': 'selectedImageEditTaskId',
        'video.text_to_video': 'selectedTextToVideoTaskId',
        'video.image_to_video': 'selectedImageToVideoTaskId',
        'video.reference_to_video': 'selectedReferenceToVideoTaskId',
    };
    Object.entries(mapping).forEach(([slot, field]) => {
        const taskId = profiles?.[slot]?.task_id;
        if (taskId != null) state[field] = Number(taskId);
    });
    const i2vProfile = profiles?.['video.image_to_video'];
    if (i2vProfile && typeof i2vProfile.enable_face_mask === 'boolean') {
        state.enableFaceMask = i2vProfile.enable_face_mask === true;
    }
    setModels({});
}

export function getSupportedVideoImageModes(model = null) {
    const m = model || getSelectedVideoModel();
    const modes = m?.supported_image_modes || m?.supportedImageModes;
    if (Array.isArray(modes) && modes.length) {
        return modes.map(String).filter(mode => (
            mode === 'first_last_frame'
            || mode === 'multi_reference'
            || mode === 'first_last_with_ref'
        ));
    }
    return ['first_last_frame'];
}

/**
 * 视频图片模式下拉的可选项：全部图生/参考视频模型支持模式的并集。
 *
 * 不能复用 getSupportedVideoImageModes()（单个「当前模式选中模型」）——
 * 那是鸡生蛋：首帧模式 + 无输入图时会解析到文生视频模型（后端不下发
 * supported_image_modes），并集退化为只剩首尾帧，参考生视频入口永远消失。
 */
export function getAvailableVideoImageModes() {
    const modes = new Set();
    allImageToVideoModels().forEach((m) => {
        const list = m?.supported_image_modes || m?.supportedImageModes;
        if (Array.isArray(list)) {
            list.forEach((mode) => {
                const key = String(mode);
                if (key === 'first_last_frame' || key === 'multi_reference' || key === 'first_last_with_ref') {
                    modes.add(key);
                }
            });
        }
    });
    // 后端对图生视频模型缺省下发 ['first_last_frame']；一个模型都没有时保守回退
    if (!modes.size) return ['first_last_frame'];
    return [...modes];
}

export function videoModelSupportsLastFrame(model = null) {
    const m = model || getSelectedVideoModel();
    if (!m) return true;
    if (m.supports_last_frame === false || m.supportsLastFrame === false) return false;
    return true;
}

export function getMaxVideoMediaCount(model = null) {
    const m = model || getSelectedVideoModel();
    if (state.videoImageMode === 'first_last_frame') {
        return videoModelSupportsLastFrame(m) ? 2 : 1;
    }
    const maxRef = Number(m?.max_multi_ref_images ?? m?.maxMultiRefImages ?? 5);
    return Number.isFinite(maxRef) && maxRef > 0 ? maxRef : 5;
}

function makeVideoMediaItem({ role, source, url, thumbnailUrl = '', name = '', uploading = false, id = null }) {
    return {
        id: id || `vm_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        role,
        source,
        url: url || '',
        thumbnailUrl: thumbnailUrl || url || '',
        name: name || '',
        uploading: Boolean(uploading),
    };
}

/** 兼容旧 referenceImages：从 videoMediaItems 同步 role=reference */
export function syncReferenceImagesCompat() {
    state.referenceImages = (state.videoMediaItems || [])
        .filter(item => item.role === 'reference')
        .map(item => ({
            id: item.id,
            url: item.url,
            thumbnailUrl: item.thumbnailUrl,
            name: item.name,
            uploading: item.uploading,
        }));
}

/**
 * 切换分镜/进入视频模式/切换视频图模式时：按当前分镜与模式重建槽位。
 * @param {object|null} scene
 * @param {{ resetUploads?: boolean }} options  resetUploads=true 清空用户上传；false 尽量保留上传项
 */
export function syncVideoMediaFromScene(scene, options = {}) {
    const resetUploads = options.resetUploads !== false;
    const sceneId = scene?.id ?? null;

    if (resetUploads) {
        state.videoFirstFrameDismissedSceneId = null;
        state.videoLastFrameDismissedSceneId = null;
    }

    const dismissed = state.videoFirstFrameDismissedSceneId != null
        && String(state.videoFirstFrameDismissedSceneId) === String(sceneId);
    const lastDismissed = state.videoLastFrameDismissedSceneId != null
        && String(state.videoLastFrameDismissedSceneId) === String(sceneId);

    const firstUrl = isRenderableMediaUrl(scene?.firstFrameUrl) ? String(scene.firstFrameUrl).trim() : '';
    const lastUrl = isRenderableMediaUrl(scene?.lastFrameUrl) ? String(scene.lastFrameUrl).trim() : '';

    // 保留用户上传项（按目标模式过滤角色）
    let uploads = resetUploads
        ? []
        : (state.videoMediaItems || []).filter(item => item.source === 'upload');

    if (state.videoImageMode === 'multi_reference') {
        // 参考模式保留真正的尾帧槽，不把它改写成普通参考图。
        uploads = uploads.filter(item => (
            item.role === 'first_frame' || item.role === 'last_frame' || item.role === 'reference'
        ));
    } else {
        // 首尾帧：只保留 first/last 上传
        uploads = uploads.filter(item => item.role === 'first_frame' || item.role === 'last_frame');
    }

    const next = [];

    // 首帧：用户上传优先，否则 scene 注入
    const uploadedFirst = uploads.find(item => item.role === 'first_frame');
    if (uploadedFirst) {
        next.push(uploadedFirst);
    } else if (firstUrl && !dismissed) {
        next.push(makeVideoMediaItem({
            role: 'first_frame',
            source: 'scene',
            url: firstUrl,
            thumbnailUrl: firstUrl,
            name: t('label_current_first_frame', '当前首帧'),
        }));
    }

    // 参考模式不看 supports_last_frame，尾帧槽始终可用。首尾帧模式仍按模型能力。
    const allowLast = state.videoImageMode === 'multi_reference' || videoModelSupportsLastFrame();
    if (state.videoImageMode === 'first_last_frame' || state.videoImageMode === 'multi_reference') {
        const uploadedLast = uploads.find(item => item.role === 'last_frame');
        if (uploadedLast && allowLast) {
            next.push(uploadedLast);
        } else if (lastUrl && allowLast && !lastDismissed && !uploads.some(item => item.role === 'last_frame')) {
            next.push(makeVideoMediaItem({
                role: 'last_frame',
                source: 'scene',
                url: lastUrl,
                thumbnailUrl: lastUrl,
                name: t('label_current_last_frame', '当前尾帧'),
            }));
        }
    }
    if (state.videoImageMode === 'multi_reference') {
        uploads.filter(item => item.role === 'reference').forEach(item => next.push(item));
    }

    // 截断到模型上限
    const maxCount = getMaxVideoMediaCount();
    state.videoMediaItems = next.slice(0, maxCount);
    syncReferenceImagesCompat();
}

/** 刷新 scene 来源的首帧，并同步尾帧槽（轮询回填 lastFrameUrl 时一起更新）。 */
export function refreshSceneFirstFrameSlot(scene) {
    if (!scene) return;
    const firstUrl = isRenderableMediaUrl(scene.firstFrameUrl) ? String(scene.firstFrameUrl).trim() : '';
    const lastUrl = isRenderableMediaUrl(scene.lastFrameUrl) ? String(scene.lastFrameUrl).trim() : '';
    const dismissed = state.videoFirstFrameDismissedSceneId != null
        && String(state.videoFirstFrameDismissedSceneId) === String(scene.id);
    const lastDismissed = state.videoLastFrameDismissedSceneId != null
        && String(state.videoLastFrameDismissedSceneId) === String(scene.id);
    let items = [...(state.videoMediaItems || [])];
    const idx = items.findIndex(item => item.role === 'first_frame' && item.source === 'scene');
    if (dismissed) {
        if (idx >= 0) items.splice(idx, 1);
    } else if (firstUrl) {
        if (idx >= 0) {
            items[idx] = { ...items[idx], url: firstUrl, thumbnailUrl: firstUrl };
        } else if (!items.some(item => item.role === 'first_frame')) {
            items.unshift(makeVideoMediaItem({
                role: 'first_frame',
                source: 'scene',
                url: firstUrl,
                thumbnailUrl: firstUrl,
                name: t('label_current_first_frame', '当前首帧'),
            }));
        }
    } else if (idx >= 0) {
        items.splice(idx, 1);
    }

    const allowLast = state.videoImageMode === 'multi_reference'
        || (state.videoImageMode === 'first_last_frame' && videoModelSupportsLastFrame());
    const lastIdx = items.findIndex(item => item.role === 'last_frame' && item.source === 'scene');
    if (allowLast && lastDismissed) {
        if (lastIdx >= 0) items.splice(lastIdx, 1);
    } else if (allowLast && lastUrl) {
        if (lastIdx >= 0) {
            items[lastIdx] = { ...items[lastIdx], url: lastUrl, thumbnailUrl: lastUrl };
        } else if (!items.some(item => item.role === 'last_frame')) {
            const firstAt = items.findIndex(item => item.role === 'first_frame');
            items.splice(firstAt >= 0 ? firstAt + 1 : 0, 0, makeVideoMediaItem({
                role: 'last_frame',
                source: 'scene',
                url: lastUrl,
                thumbnailUrl: lastUrl,
                name: t('label_current_last_frame', '当前尾帧'),
            }));
        }
    } else if (lastIdx >= 0) {
        items.splice(lastIdx, 1);
    }
    items.sort((a, b) => {
        const order = { first_frame: 0, last_frame: 1, reference: 2 };
        return (order[a.role] ?? 9) - (order[b.role] ?? 9);
    });
    state.videoMediaItems = items;
    syncReferenceImagesCompat();
}

/** 当前槽位里的首帧/尾帧绝对地址。参考模式提交时两个键都要带上，空字符串表示用户清掉了该槽。 */
export function currentVideoFrameUrls() {
    const items = (state.videoMediaItems || []).filter(item => !item.uploading && isRenderableMediaUrl(item.url));
    const first = items.find(item => item.role === 'first_frame');
    const last = items.find(item => item.role === 'last_frame');
    return {
        frame_first_url: first ? toAbsoluteMediaUrl(first.url) : '',
        frame_last_url: last ? toAbsoluteMediaUrl(last.url) : '',
    };
}

function renderableSceneFrameUrl(scene, field) {
    const raw = scene?.[field];
    return isRenderableMediaUrl(raw) ? toAbsoluteMediaUrl(raw) : '';
}

/**
 * 参考模式 @ 菜单可见的首尾帧。槽位优先；槽位空时用当前分镜的首帧图 / 尾帧图。
 * 首帧模式不提供这两项（标记在该模式下不生效）。
 */
export function mentionableVideoFrameUrls() {
    if (state.videoImageMode !== 'multi_reference') {
        return { frame_first_url: '', frame_last_url: '' };
    }
    const slots = currentVideoFrameUrls();
    const scene = getCurrentScene();
    return {
        frame_first_url: slots.frame_first_url || renderableSceneFrameUrl(scene, 'firstFrameUrl'),
        frame_last_url: slots.frame_last_url || renderableSceneFrameUrl(scene, 'lastFrameUrl'),
    };
}

/** 按即将提交的提示词解析首尾帧。点名且槽位空时补分镜图。 */
export function submitVideoFrameUrls(promptText) {
    const slots = currentVideoFrameUrls();
    const scene = getCurrentScene();
    return resolveSubmitFrameUrls({
        imageMode: state.videoImageMode,
        prompt: promptText,
        slotFirst: slots.frame_first_url,
        slotLast: slots.frame_last_url,
        sceneFirst: renderableSceneFrameUrl(scene, 'firstFrameUrl'),
        sceneLast: renderableSceneFrameUrl(scene, 'lastFrameUrl'),
    });
}

export function ensureVideoImageModeSupported() {
    const modes = getSupportedVideoImageModes();
    if (!modes.includes(state.videoImageMode)) {
        state.videoImageMode = modes[0] || 'first_last_frame';
    }
}

/** 组装发送用有序绝对 URL 列表 */
export function buildVideoSlotUrls() {
    const items = state.videoMediaItems || [];
    const ready = items.filter(item => !item.uploading && isRenderableMediaUrl(item.url));
    let ordered = [];
    if (state.videoImageMode === 'multi_reference') {
        const first = ready.find(item => item.role === 'first_frame');
        const refs = ready.filter(item => item.role === 'reference');
        ordered = [first, ...refs].filter(Boolean);
    } else {
        const first = ready.find(item => item.role === 'first_frame');
        const last = ready.find(item => item.role === 'last_frame');
        ordered = [first, last].filter(Boolean);
    }
    return ordered.map(item => toAbsoluteMediaUrl(item.url)).filter(Boolean);
}

export function canAddVideoMedia() {
    const count = (state.videoMediaItems || []).filter(item => !item.uploading || item.url).length;
    return count < getMaxVideoMediaCount();
}

export function createVideoMediaItem(opts) {
    return makeVideoMediaItem(opts);
}

/** 拆分弹窗当前应绑定的视频模型（首帧→图生视频槽，参考生→参考视频槽） */
export function getSplitVideoModel() {
    if (state.videoImageMode === 'multi_reference') {
        const models = getReferenceToVideoSlotModels();
        return models.find(m => String(m.task_id) === String(state.selectedReferenceToVideoTaskId))
            || models[0]
            || null;
    }
    return getSelectedImageToVideoModel();
}

/** 拆分「单镜最长」可选秒数：跟当前拆分视频模型走，缺省 5/8/10/15 */
export function getSplitMaxShotDurationOptions() {
    const durs = getVideoSupportedDurations(getSplitVideoModel());
    return durs.length ? durs : [5, 8, 10, 15];
}

export function clampMaxGroupDurationToSplitModel() {
    const opts = getSplitMaxShotDurationOptions();
    if (!opts.includes(Number(state.maxGroupDuration))) {
        state.maxGroupDuration = opts[opts.length - 1] || 15;
    }
}

/** 当前模型支持的视频时长列表（升序整数秒） */
export function getVideoSupportedDurations(model = null) {
    const m = model || getSelectedVideoModel();
    const list = m?.supported_durations || m?.supportedDurations || [];
    const nums = list
        .map(d => Number(d))
        .filter(d => Number.isFinite(d) && d > 0)
        .map(d => Math.round(d));
    return [...new Set(nums)].sort((a, b) => a - b);
}

/**
 * 分镜时长编辑器的「管辖模型」：与齿轮弹窗「视频时长」/ ensureVideoGenerationPrefsSupported 同口径——
 * 首帧模式用「图生视频模型」，参考模式用「参考视频模型」（都是当前用户的生效实现方档位）。
 *
 * 对口型分镜固定走数字人链路（后端 clamp 4–10 秒），与 /models 下发的档位（4–15）不一致，
 * 因此不做模型限制，返回 null 由 scene_duration.js 回退常用档位。
 */
export function getSceneDurationModel(scene = null) {
    const sc = scene || getCurrentScene();
    if (String(sc?.videoType || sc?.video_type || '').toLowerCase() === 'digital_human') return null;
    const isRefMode = state.videoImageMode === 'multi_reference' || state.videoImageMode === 'first_last_with_ref';
    return isRefMode
        ? (getSelectedVideoModel() || getSelectedImageToVideoModel())
        : (getSelectedImageToVideoModel() || getSelectedVideoModel());
}

/** 分镜时长可选档位（升序整数秒）；无模型数据或不限制时返回 [] */
export function getSceneDurationTiers(scene = null) {
    const model = getSceneDurationModel(scene);
    return model ? getVideoSupportedDurations(model) : [];
}

/**
 * auto 时长：选 >= 分镜时长的最小支持秒数；若无则取最大支持秒数。
 * @param {object|null} scene
 * @param {object|null} model
 * @param {'auto'|number|string} mode
 */
export function resolveVideoDurationSeconds(scene = null, model = null, mode = null) {
    const options = getVideoSupportedDurations(model);
    const sc = scene || getCurrentScene();
    const target = Number(sc?.duration);
    const rawMode = mode == null ? state.videoDurationMode : mode;

    if (!options.length) {
        if (Number.isFinite(target) && target > 0) return Math.max(1, Math.ceil(target));
        return 5;
    }

    if (rawMode === 'auto' || rawMode === 'Auto' || rawMode == null || rawMode === '') {
        if (!Number.isFinite(target) || target <= 0) return options[0];
        const ge = options.filter(d => d >= target);
        return ge.length ? Math.min(...ge) : Math.max(...options);
    }

    const wanted = Number(rawMode);
    if (Number.isFinite(wanted) && options.includes(Math.round(wanted))) {
        return Math.round(wanted);
    }
    if (Number.isFinite(wanted)) {
        const ge = options.filter(d => d >= wanted);
        return ge.length ? Math.min(...ge) : Math.max(...options);
    }
    return options[0];
}

export function getVideoResolutionOptions(model = null) {
    const m = model || getSelectedVideoModel();
    const raw = m?.supported_video_resolutions || m?.supportedVideoResolutions || [];
    if (!Array.isArray(raw)) return [];
    return raw
        .map(item => {
            if (!item) return null;
            if (typeof item === 'string') return { value: item, label: item };
            const value = String(item.value || item.label || '').trim();
            if (!value) return null;
            return { value, label: String(item.label || value) };
        })
        .filter(Boolean);
}

export function getDefaultVideoResolution(model = null) {
    const m = model || getSelectedVideoModel();
    const def = m?.default_video_resolution || m?.defaultVideoResolution || '';
    if (def) return String(def);
    const opts = getVideoResolutionOptions(m);
    return opts[0]?.value || null;
}

/** 切换视频模型后校正时长模式与分辨率。
 *  分辨率模型与提交链路同口径：参考模式（multi_reference / first_last_with_ref）用
 *  「参考生视频槽位模型」——getSelectedVideoModel 在参考模式固定解析该槽位，不会落到
 *  文生视频；首帧模式用「图生视频模型」（避免无输入图时落到文生视频导致分辨率列表为空；
 *  齿轮配置与对口型共用）。
 *  不能用首帧槽模型统一校验：首帧模型的高档位（如 seedance 1080P/4K）会被保留下来，
 *  提交给只支持 480P/720P 的参考模型（如 minimax_h3_r2v）后被驱动静默回落，
 *  成片分辨率与界面选择不一致。
 */
export function ensureVideoGenerationPrefsSupported() {
    const isRefMode = state.videoImageMode === 'multi_reference' || state.videoImageMode === 'first_last_with_ref';
    const durationModel = isRefMode
        ? (getSelectedVideoModel() || getSelectedImageToVideoModel())
        : (getSelectedImageToVideoModel() || getSelectedVideoModel());
    const durations = getVideoSupportedDurations(durationModel);
    if (state.videoDurationMode !== 'auto') {
        const n = Number(state.videoDurationMode);
        if (!Number.isFinite(n) || !durations.includes(Math.round(n))) {
            state.videoDurationMode = 'auto';
        } else {
            state.videoDurationMode = Math.round(n);
        }
    }
    const resModel = isRefMode
        ? (getSelectedVideoModel() || getSelectedImageToVideoModel())
        : (getSelectedImageToVideoModel() || getSelectedVideoModel());
    const resOpts = getVideoResolutionOptions(resModel);
    if (!resOpts.length) {
        state.videoResolution = null;
    } else {
        const values = resOpts.map(o => o.value);
        if (!state.videoResolution || !values.includes(state.videoResolution)) {
            state.videoResolution = getDefaultVideoResolution(resModel);
        }
    }
}

export function buildVideoGenerationPayloadExtras(scene = null) {
    const sc = scene || getCurrentScene();
    ensureVideoGenerationPrefsSupported();
    const durationSeconds = resolveVideoDurationSeconds(sc);
    return {
        duration: durationSeconds,
        duration_mode: state.videoDurationMode === 'auto' ? 'auto' : Number(state.videoDurationMode),
        resolution: state.videoResolution || undefined,
        clip_to_audio_duration: state.clipToAudioDuration !== false,
        enable_face_mask: getEffectiveEnableFaceMask(),
    };
}

/**
 * 按档位表解析按时长计费的算力（口径与后端 get_computing_power 一致：
 * 精确匹配时长档，无匹配取首档/固定值）。map 来自 /models 的 computing_power_map，
 * JSON 序列化后键为字符串。
 */
function resolvePowerFromModel(model, durationSeconds = null) {
    if (!model) return null;
    const map = model.computing_power_map;
    if (map && typeof map === 'object' && Number.isFinite(Number(durationSeconds))) {
        const hit = map[String(Math.round(Number(durationSeconds)))];
        if (hit != null && Number(hit) > 0) return Number(hit);
    }
    const cp = Number(model.computing_power) || 0;
    return cp > 0 ? cp : null;
}

/**
 * 视频预估缓存（键含分镜/模型/时长档/分辨率/图模式，参数变化自动 miss 重拉）。
 * 倍率表（分辨率/图模式修饰符，DB 可热更新）前端不复刻，一律走后端估价接口。
 */
const videoPowerEstimates = new Map();
const videoPowerEstimateInflight = new Set();
const powerEstimateListeners = new Set();

/** 预估价回填后通知（events.js 注册 → 重渲助手面板的预估行） */
export function onPowerEstimateUpdated(fn) {
    if (typeof fn === 'function') powerEstimateListeners.add(fn);
    return () => powerEstimateListeners.delete(fn);
}

function requestVideoPowerEstimate(key, sceneId, payload) {
    if (videoPowerEstimateInflight.has(key)) return;
    videoPowerEstimateInflight.add(key);
    import('./api.js').then(({ estimateSceneVideoPower }) =>
        estimateSceneVideoPower(sceneId, payload),
    ).then((res) => {
        if (res && res.success !== false && Number(res.computing_power) > 0) {
            videoPowerEstimates.set(key, Number(res.computing_power));
            powerEstimateListeners.forEach((fn) => {
                try { fn(); } catch (e) { /* 监听异常不影响缓存 */ }
            });
        }
    }).catch(() => {}).finally(() => {
        videoPowerEstimateInflight.delete(key);
    });
}

/**
 * 提交前的预计算力消耗（左下角提示行的预估基线，随模式/模型/时长/分辨率变化）。
 * 返回 { power, label }；无可用计费信息时返回 null（异步估价未返回时本轮不显示）。
 * - image（直填生图）：图生图/编辑模型固定单价（单张）
 * - video/aivideo：后端估价接口（与扣费同口径：时长档位 × 分辨率/图模式修饰符）；
 *   对口型分镜由服务端按数字人规划精确计价
 * - dialogue（对话改图）：编辑模型单价（LLM 消耗小额，不预估）
 */
export function estimateScenePower(scene = null) {
    const sc = scene || getCurrentScene();
    const mode = state.chatMode;
    if (mode === 'image' || mode === 'dialogue') {
        const model = (state.imageEditModels || []).find(m => String(m.task_id) === String(state.selectedImageEditTaskId));
        const power = resolvePowerFromModel(model);
        return power == null ? null : { power, label: mode === 'image' ? t('label_power_image', '生图') : t('label_power_ai_image', 'AI生图') };
    }
    if (mode === 'video' || mode === 'aivideo') {
        const sceneId = sc?.id;
        if (sceneId == null) return null;
        const isDh = String(sc?.videoType || sc?.video_type || '').toLowerCase() === 'digital_human';
        const imageMode = isDh ? '' : (state.videoImageMode || 'first_last_frame');
        const taskId = isDh ? 'dh' : getSelectedVideoTaskId({ hasInputs: true, imageMode: state.videoImageMode });
        const extras = isDh ? {} : buildVideoGenerationPayloadExtras(sc);
        const key = [
            sceneId, taskId, extras.duration_mode, extras.duration, extras.resolution, imageMode, isDh ? 'dh' : '',
        ].join('|');
        if (videoPowerEstimates.has(key)) {
            return { power: videoPowerEstimates.get(key), label: mode === 'aivideo' ? t('label_power_ai_video', 'AI生视频') : (isDh ? t('label_power_digital_human', '数字人视频') : t('label_power_video', '视频')) };
        }
        // 异步估价：结果回填缓存后经 onPowerEstimateUpdated 通知重渲
        requestVideoPowerEstimate(key, sceneId, isDh ? {
            resolution: state.videoResolution || undefined,
        } : {
            task_type: taskId,
            duration_mode: extras.duration_mode,
            resolution: extras.resolution,
            image_mode: imageMode,
        });
        return null;
    }
    return null;
}

export function serializeUiConfig() {
    return {
        activeTab: state.activeTab,
        viewMode: state.viewMode,
        chatMode: state.chatMode,
        videoImageMode: state.videoImageMode,
        videoDurationMode: state.videoDurationMode,
        videoResolution: state.videoResolution,
        previewResolution: state.previewResolution || '720p',
        clipToAudioDuration: state.clipToAudioDuration,
        enableFaceMask: state.enableFaceMask === true,
        aiOptimize: state.aiOptimize,
        subtitleEnabled: state.subtitleEnabled,
        subtitleMode: state.subtitleMode,
        subtitleSideMarginRatio: state.subtitleSideMarginRatio,
        selectedImageTaskId: state.selectedImageTaskId,
        selectedVideoTaskId: state.selectedVideoTaskId,
        selectedTextToImageTaskId: state.selectedTextToImageTaskId,
        selectedImageEditTaskId: state.selectedImageEditTaskId,
        selectedTextToVideoTaskId: state.selectedTextToVideoTaskId,
        selectedImageToVideoTaskId: state.selectedImageToVideoTaskId,
        selectedReferenceToVideoTaskId: state.selectedReferenceToVideoTaskId,
        selectedDigitalHumanTaskId: state.selectedDigitalHumanTaskId,
        autoImageSequenceMode: state.autoImageSequenceMode,
        // 第一版准备：对话模型记忆（画风/构图由后端 storyboard 主表承载）
        selectedLlmModel: state.selectedLlmModel,
        selectedScriptSplitLlmModel: state.selectedScriptSplitLlmModel,
        // 剧本拆分参数
        maxGroupDuration: state.maxGroupDuration,
        totalDurationMultiplier: state.totalDurationMultiplier,
        forceMediumShot: state.forceMediumShot,
        noBgMusic: state.noBgMusic,
        splitMultiDialogue: state.splitMultiDialogue,
        scriptDialogueLanguage: state.scriptDialogueLanguage,
        scriptPromptLanguage: state.scriptPromptLanguage,
        enableScriptSplitQc: state.enableScriptSplitQc === true,
        scriptSplitQcMaxRounds: state.scriptSplitQcMaxRounds,
        enableCharacterVariant: state.enableCharacterVariant !== false,
        enableDirectorStage: state.enableDirectorStage === true,
    };
}

export function restoreUiConfig(config = {}) {
    state.activeTab = config.activeTab === 'dialogue' ? 'dialogue' : (config.activeTab || state.activeTab);
    state.viewMode = config.viewMode === 'grid' ? 'grid' : (config.viewMode || state.viewMode);
    state.chatMode = ['dialogue', 'image', 'video', 'aivideo'].includes(config.chatMode) ? config.chatMode : 'dialogue';
    if (config.videoImageMode === 'multi_reference' || config.videoImageMode === 'first_last_frame') {
        state.videoImageMode = config.videoImageMode;
    }
    if (config.videoDurationMode === 'auto' || Number.isFinite(Number(config.videoDurationMode))) {
        state.videoDurationMode = config.videoDurationMode === 'auto'
            ? 'auto'
            : Number(config.videoDurationMode);
    }
    if (config.videoResolution !== undefined) {
        state.videoResolution = config.videoResolution || null;
    }
    if (config.previewResolution !== undefined && config.previewResolution !== null) {
        const pr = String(config.previewResolution).trim().toLowerCase();
        if (['480p', '720p', '1080p'].includes(pr)) {
            state.previewResolution = pr;
        }
    }
    if (typeof config.clipToAudioDuration === 'boolean') {
        state.clipToAudioDuration = config.clipToAudioDuration;
    }
    if (typeof config.enableFaceMask === 'boolean') {
        state.enableFaceMask = config.enableFaceMask;
    } else {
        // 跨故事板兜底（偏好 / config_json 均无时）
        try {
            const raw = localStorage.getItem('storyboard_lastEnableFaceMask');
            if (raw === '1' || raw === 'true') state.enableFaceMask = true;
        } catch {}
    }
    state.aiOptimize = config.aiOptimize !== false;
    state.subtitleEnabled = config.subtitleEnabled !== false;
    // 整段模式已下线（面板禁用整段选项），存量 block 配置归一为逐句
    state.subtitleMode = 'smart';
    {
        const margin = Number(config.subtitleSideMarginRatio);
        if (Number.isFinite(margin) && margin >= 0 && margin <= 0.18) {
            state.subtitleSideMarginRatio = margin;
        }
    }
    if (config.selectedImageTaskId !== undefined && config.selectedImageTaskId !== null) {
        state.selectedImageTaskId = config.selectedImageTaskId;
    }
    if (config.selectedVideoTaskId !== undefined && config.selectedVideoTaskId !== null) {
        state.selectedVideoTaskId = config.selectedVideoTaskId;
    }
    state.selectedTextToImageTaskId = config.selectedTextToImageTaskId ?? state.selectedImageTaskId;
    state.selectedImageEditTaskId = config.selectedImageEditTaskId ?? state.selectedImageTaskId;
    state.selectedTextToVideoTaskId = config.selectedTextToVideoTaskId ?? state.selectedVideoTaskId;
    state.selectedImageToVideoTaskId = config.selectedImageToVideoTaskId ?? state.selectedVideoTaskId;
    state.selectedReferenceToVideoTaskId = config.selectedReferenceToVideoTaskId ?? state.selectedVideoTaskId;
    if (config.selectedDigitalHumanTaskId !== undefined && config.selectedDigitalHumanTaskId !== null) {
        state.selectedDigitalHumanTaskId = config.selectedDigitalHumanTaskId;
    }
    if (['speed', 'balanced', 'quality'].includes(config.autoImageSequenceMode)) {
        if (config.autoImageSequenceMode === 'quality' && state.editionInfo?.mode === 'enterprise') {
            state.autoImageSequenceMode = 'quality';
        } else if (config.autoImageSequenceMode !== 'quality') {
            state.autoImageSequenceMode = config.autoImageSequenceMode;
        } else {
            state.autoImageSequenceMode = 'balanced';
        }
    }
    // 剧本拆分参数恢复（含取值合法性校验）
    const restoredMax = Number(config.maxGroupDuration);
    if (Number.isFinite(restoredMax) && restoredMax >= 1 && restoredMax <= 60) {
        state.maxGroupDuration = restoredMax;
    }
    if ([0, 1, 2, 3].includes(Number(config.totalDurationMultiplier))) {
        state.totalDurationMultiplier = Number(config.totalDurationMultiplier);
    }
    if (typeof config.forceMediumShot === 'boolean') {
        state.forceMediumShot = config.forceMediumShot;
    }
    if (typeof config.noBgMusic === 'boolean') {
        state.noBgMusic = config.noBgMusic;
    }
    if (typeof config.splitMultiDialogue === 'boolean') {
        state.splitMultiDialogue = config.splitMultiDialogue;
    }
    if (typeof config.scriptDialogueLanguage === 'string') {
        state.scriptDialogueLanguage = config.scriptDialogueLanguage;
        state.scriptDialogueLanguageCustom = !['', 'English', 'Deutsch', 'Français', 'Русский']
            .includes(config.scriptDialogueLanguage);
    }
    if (typeof config.scriptPromptLanguage === 'string') {
        state.scriptPromptLanguage = config.scriptPromptLanguage;
        state.scriptPromptLanguageCustom = !['', 'English', 'Deutsch', 'Français', 'Русский']
            .includes(config.scriptPromptLanguage);
    }
    if (typeof config.enableScriptSplitQc === 'boolean') {
        state.enableScriptSplitQc = config.enableScriptSplitQc;
    }
    if (typeof config.enableCharacterVariant === 'boolean') {
        state.enableCharacterVariant = config.enableCharacterVariant;
    }
    if (typeof config.enableDirectorStage === 'boolean') {
        state.enableDirectorStage = config.enableDirectorStage;
    }
    // 后端在生成分镜时写入 directorStageGenerated：显式 false 表示最近一次
    // 生成关闭了 3D 导演台，前端隐藏分镜「3D」预览入口；无该字段（旧故事板）
    // 保持默认 true，向后兼容。
    if (typeof config.directorStageGenerated === 'boolean') {
        state.directorStageGenerated = config.directorStageGenerated;
    }
    if ([1, 2, 3, 4, 5].includes(Number(config.scriptSplitQcMaxRounds))) {
        state.scriptSplitQcMaxRounds = Number(config.scriptSplitQcMaxRounds);
    }

    if (config.selectedLlmModel) {
        state.selectedLlmModel = config.selectedLlmModel;
        resolveSelectedLlmModel();
    }
    if (config.selectedScriptSplitLlmModel) {
        state.selectedScriptSplitLlmModel = config.selectedScriptSplitLlmModel;
        resolveSelectedScriptSplitLlmModel();
    }
}

/** 把剧本拆分轮询状态同步到进度弹框。 */
export function applyGenerateProgressStatus(statusData = {}) {
    const progress = Number(statusData.progress);
    if (Number.isFinite(progress)) {
        state.generateProgressPercent = Math.round(Math.max(0, Math.min(100, progress)));
    }
    state.generateProgressMessage = String(statusData.message || t('msg_processing_task', '正在处理任务'));
}

/** 比例门禁是否拦截业务操作（首建未确认比例）。 */
export function isRatioGateBlocking() {
    return !!state.ratioGateActive;
}

export default state;
