import state, {
    getCurrentScene,
    getTotalDuration,
    getAvailableVideoImageModes,
    videoModelSupportsLastFrame,
    getMaxVideoMediaCount,
    canAddVideoMedia,
    mentionableVideoFrameUrls,
    isRenderableMediaUrl,
    getSelectedVideoModel,
    getSelectedImageToVideoModel,
    getImageToVideoSlotModels,
    getReferenceToVideoSlotModels,
    modelNeedsFaceMask,
    isEnterpriseEdition,
    isSpatialGenerationAvailable,
    getVideoSupportedDurations,
    getSceneDurationTiers,
    getSplitVideoModel,
    getSplitMaxShotDurationOptions,
    clampMaxGroupDurationToSplitModel,
    resolveVideoDurationSeconds,
    getVideoResolutionOptions,
    getDefaultVideoResolution,
    getAgentChatFontSizes,
    AGENT_CHAT_FONT_STEP_MIN,
    AGENT_CHAT_FONT_STEP_MAX,
    getSelectedLlmMeta,
    isSceneAgentRunning,
    estimateScenePower,
} from './state.js';
import { characterReferenceSelectionKey, formatDuration, mapAssetAvatar } from './adapters.js';
import * as api from './api.js';
import { icon } from './icons.js';
import {
    t as i18nT,
    getEmoVecLabel,
    EMO_VEC_MAX_SUM,
    EMO_VEC_MAX_EACH,
    EMO_VEC_COLORS,
    formatEmoVecSummary,
    getEmoVecActiveDims,
    isAudioRunningStatus,
    isAudioFailedStatus,
    parseEmoVec,
} from './utils.js';
import {
    getAutoCompleteButtonViewModel,
    getAutoCompleteSummary,
    getFirstFrameDisplayStatus,
    getFirstFrameStatusLabel,
    isAutoImageBatchActive,
} from './auto_missing_images_state.js';
import {
    getAutoVideoCompleteButtonViewModel,
    getAutoVideoCompleteSummary,
} from './auto_missing_videos_state.js';
import { hasSpatialLayout, isMissingThreeSceneCode } from './spatial_3d_preview.js';
import { spatial3dBadgeHtml, spatial3dProgressHtml } from './spatial_3d_status.js';
// [shot-conformity] 独立模块挂点：分镜卡「成图是否符合 3D 空间」徽标
// （Grid 卡片状态行徽标 + 时间轴缩略图角标 + 头部审查汇总条）
import { shotConformityBadgeHtml, shotConformitySummaryHtml, shotConformityTimelineBadgeHtml } from './shot_conformity.js';
import {
    onDomWillRerender,
    updatePlayheadPosition,
    isPreviewMediaBusy,
} from './playback.js';
import { syncChatMentionChips, shortImageId } from './chat_mention_chips.js';
import { filterMentionItems } from './mention_filter.js';
import {
    SCENE_AUDIO_MODE,
    resolveSceneAudioMode,
    sceneHasDialogueAudio,
} from './playback_audio.js';
import { Region } from './ui_regions.js';
import { choosePreviewMedia } from './candidate_selection_state.js';
import { canSwitchToDigitalHuman } from './video_type_switch_state.js';
import {
    formatSceneDurationInput,
    getSceneDurationMax,
    getSceneDurationMin,
    getSceneDurationPresets,
    syncSceneDurationOptions,
} from './scene_duration.js';
import { ensureLanguageSwitcher } from './lang_switcher.js';
import {
    getSelectedSceneIds,
    isBatchSelectionActive,
    isSceneSelected,
} from './batch_selection_state.js';
import {
    PREVIEW_RESOLUTION_OPTIONS,
    normalizePreviewResolution,
    resolveLogicalCanvas,
    applyPreviewCanvas,
    bindPreviewCanvasObserver,
    ensurePreviewStage,
    applyTimelineRatioVars,
} from './preview_canvas.js';

export { Region } from './ui_regions.js';

// 确保 i18n 在首次 render 前已初始化（bootstrap 中已调用 initI18n）

// 转义统一收敛到 web/js/escape.js（window.escapeHtml，经典 script 先于本 module 执行）。
// Node/Vitest 直接 import 本模块时降级为等价实现。
const escapeHtml = (typeof window !== 'undefined' && typeof window.escapeHtml === 'function')
    ? window.escapeHtml
    : (value) => String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
const escapeHtmlAttr = (typeof window !== 'undefined' && typeof window.escapeHtmlAttr === 'function')
    ? window.escapeHtmlAttr
    : escapeHtml;

/** Map scene.videoType to Chinese label for UI. */
export function videoTypeLabel(videoType) {
    const key = String(videoType || 'video').toLowerCase();
    if (key === 'digital_human') return i18nT('video_type_dh', '对口型');
    if (key === 'image') return i18nT('video_type_image', '图片');
    return i18nT('video_type_video', '视频');
}

export function isDigitalHumanScene(scene) {
    return String(scene?.videoType || scene?.video_type || '').toLowerCase() === 'digital_human';
}

// 缩略图服务（参考 video_workflow.html 中 shot_frame_node.js 的实现）
// 用于场景、道具、角色图片，避免加载大图
export function getThumbnailUrl(imageUrl, size) {
    size = size || 32;
    if (!imageUrl) return '';
    if (imageUrl.startsWith('data:') || imageUrl.startsWith('blob:')) return imageUrl;
    return '/api/thumbnail?url=' + encodeURIComponent(imageUrl) + '&size=' + size;
}

function unwrapPromptAssetName(value) {
    let text = String(value || '')
        .replace(/【【([^】]+)】】/g, '$1')
        .replace(/〖〖([^〗]+)〗〗/g, '$1')
        .trim();
    // 【【【赵志高】】】 被外层正则截成「【赵志高」，剥掉多余括号再对角色库。
    while (text.startsWith('【') || text.endsWith('】')) {
        const next = text.replace(/^【+|】+$/g, '').trim();
        if (!next || next === text) break;
        text = next;
    }
    return text;
}

function removeNestedRoleNames(value) {
    return String(value || '').replace(/【【[^】]+】】/g, '').trim();
}

function normalizeAssetName(value) {
    return unwrapPromptAssetName(value).replace(/\s+/g, '');
}

function buildAssetNameCandidates(value) {
    const raw = String(value || '').trim();
    return [raw, unwrapPromptAssetName(raw), removeNestedRoleNames(raw)]
        .map(item => item.trim())
        .filter((item, index, list) => item && list.indexOf(item) === index);
}

function findPromptAsset(assetList, rawName, isProp) {
    const candidates = buildAssetNameCandidates(rawName);
    const normalizedCandidates = candidates.map(normalizeAssetName).filter(Boolean);
    let asset = assetList.find(item => normalizedCandidates.includes(normalizeAssetName(item.name || '')));
    if (!asset && isProp) {
        asset = assetList.find(item => {
            const assetName = normalizeAssetName(item.name || '');
            return assetName && normalizedCandidates.some(candidate =>
                candidate && (assetName.endsWith(candidate) || candidate.endsWith(assetName))
            );
        });
    }
    return asset || null;
}

// 已知角色被写成单层【名】或三层以上【【【名】】】时，收成【【名】】。
// 方位校对会把双层标记收成单层；编辑器若再自动包一层，保存后会变成三层，
// 捕获出的名字带括号，对不上角色库，芯片变成不可引用的橙色警示。
// 非角色库的【扫帚】不动。〖〖道具〗〗内部不改。
function normalizeKnownCharacterMentions(text, names) {
    const list = (names || []).map(name => String(name || '').trim()).filter(Boolean);
    if (!text || !list.length) return text;
    const unique = [];
    list.forEach(name => {
        if (!unique.includes(name)) unique.push(name);
    });
    unique.sort((a, b) => b.length - a.length);
    const rewrite = (segment) => {
        let out = segment;
        unique.forEach(name => {
            const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            out = out.replace(new RegExp(`【+${esc}】+`, 'g'), `【【${name}】】`);
        });
        return out;
    };
    const propPattern = /〖〖[^〗]*〗〗/g;
    let result = '';
    let lastIndex = 0;
    let match;
    while ((match = propPattern.exec(text)) !== null) {
        if (match.index > lastIndex) result += rewrite(text.substring(lastIndex, match.index));
        result += match[0];
        lastIndex = match.index + match[0].length;
    }
    if (lastIndex < text.length) result += rewrite(text.substring(lastIndex));
    return result;
}

function tagPlainRolesOutsideProps(text, names) {
    if (!names.length) return text;
    const namePattern = names.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
    // 已经包在【】或【【】】里的名字不再包一层，否则【赵志高】会变成【【【赵志高】】】。
    const plainRe = new RegExp(`(?<!【)(${namePattern})(?!】)`, 'g');
    const propPattern = /〖〖[^〗]+〗〗/g;
    let result = '';
    let lastIndex = 0;
    let match;
    while ((match = propPattern.exec(text)) !== null) {
        if (match.index > lastIndex) {
            result += text.substring(lastIndex, match.index).replace(plainRe, '【【$1】】');
        }
        result += match[0];
        lastIndex = match.index + match[0].length;
    }
    if (lastIndex < text.length) {
        result += text.substring(lastIndex).replace(plainRe, '【【$1】】');
    }
    return result;
}

// 将提示词文本中的角色标记替换为 <img>角色名 格式
// 参考 video_workflow.html 分镜节点的 renderPromptWithInlineChars
export function renderPromptWithInlineRoles(text, usedChars, usedProps, scene = null) {
    if (!text) return `<span style="color:#999;">(${i18nT('msg_empty', '空')})</span>`;

    text = String(text).trim();

    // Sanitize if previously polluted with HTML from bad render
    if (text.includes('<') || text.includes('&lt;')) {
        const tmp = document.createElement('div');
        tmp.innerHTML = text;
        text = tmp.textContent || tmp.innerText || text;
    }

    const displayEl = document.createElement('span');
    let lastIndex = 0;
    const worldChars = usedChars || [];
    const worldProps = usedProps || [];

    // Pre-tag plain role names so they get imaged too (safe, only for render)
    let processedText = text;
    const names = worldChars.map(c => c.name).filter(Boolean);
    if (names.length > 0) {
        processedText = normalizeKnownCharacterMentions(processedText, names);
        processedText = tagPlainRolesOutsideProps(processedText, names);
    }

    // Unified pattern: 角色【【】】 或 道具〖〖〗〗
    const pattern = /【【([^】]+)】】|〖〖([^〗]+)〗〗/g;
    let match;
    while ((match = pattern.exec(processedText)) !== null) {
        if (match.index > lastIndex) {
            displayEl.appendChild(document.createTextNode(processedText.substring(lastIndex, match.index)));
        }
        const isProp = match[2] !== undefined;
        const rawAssetName = (match[1] || match[2]).trim();
        const assetList = isProp ? worldProps : worldChars;
        const asset = findPromptAsset(assetList, rawAssetName, isProp);
        const assetName = asset ? String(asset.name || rawAssetName).trim() : unwrapPromptAssetName(rawAssetName);
        if (isProp && !asset) {
            displayEl.appendChild(document.createTextNode(assetName));
            lastIndex = match.index + match[0].length;
            continue;
        }
        const avatarUrl = asset && (asset.avatar || asset.reference_image || mapAssetAvatar(asset.raw || asset));
        // 角色 chip：不在世界角色库（幽灵角色）时用警示样式标识，
        // 不再伪装成可正常选参考图的角色（点击由选择器提示先入库）。
        const isMissingRole = !isProp && !asset;
        const chip = document.createElement('span');
        chip.className = isProp ? 'prop-chip' : (isMissingRole ? 'role-chip is-missing' : 'role-chip');
        chip.title = isMissingRole
            ? `${assetName}（${i18nT('hint_char_not_in_library_detail', '未在角色库中，生成分镜图将跳过其参考图；请先在角色管理中创建或改名对齐')}）`
            : assetName;
        if (!isProp) {
            const selectionKey = characterReferenceSelectionKey(asset || { name: assetName });
            const selection = scene?.referenceSelections?.characters?.[selectionKey];
            chip.dataset.referenceVariant = 'character';
            if (!isMissingRole) {
                chip.dataset.action = 'select-character-reference';
            }
            chip.dataset.characterName = assetName;
            if (asset?.id != null) chip.dataset.characterId = String(asset.id);
            if (selection?.url) {
                chip.classList.add('has-reference-selection');
                chip.title = `${assetName} · ${selection.label || i18nT('msg_reference_selected', '已选择参考图')}`;
            }
        }
        if (avatarUrl) {
            const avatar = document.createElement('img');
            avatar.src = getThumbnailUrl(avatarUrl, 16);
            avatar.alt = assetName;
            avatar.style.cssText = 'width:16px;height:16px;border-radius:50%;vertical-align:middle;margin-right:3px;object-fit:cover;';
            chip.appendChild(avatar);
        } else {
            const ph = document.createElement('span');
            ph.style.cssText = 'display:inline-block;width:16px;text-align:center;vertical-align:middle;margin-right:3px;';
            chip.appendChild(ph);
        }
        const nameSpan = document.createElement('span');
        nameSpan.textContent = assetName;
        chip.appendChild(nameSpan);
        if (!isProp) {
            const selectionKey = characterReferenceSelectionKey(asset || { name: assetName });
            const selection = scene?.referenceSelections?.characters?.[selectionKey];
            if (selection?.label) {
                const label = document.createElement('span');
                label.className = 'reference-selection-label';
                label.textContent = selection.label;
                chip.appendChild(label);
            }
        }
        displayEl.appendChild(chip);
        lastIndex = match.index + match[0].length;
    }
    if (lastIndex < processedText.length) {
        displayEl.appendChild(document.createTextNode(processedText.substring(lastIndex)));
    }
    return displayEl.innerHTML;
}

function truncateText(str, maxLen = 18) {
    if (!str) return i18nT('status_not_set', '未设置');
    const s = String(str).trim();
    return s.length > maxLen ? s.slice(0, maxLen) + '...' : s;
}

// 当前选中资产是否有结果（用于卡片角标）
function hasAsset(scene, kind) {
    if (!scene) return false;
    if (kind === 'video') return Boolean(scene.videoUrl);
    if (kind === 'first_frame') return Boolean(scene.firstFrameUrl);
    if (kind === 'last_frame') return Boolean(scene.lastFrameUrl);
    return false;
}

// 首帧失败态的内容违规判定：命中违禁/内容安全特征时返回友好提示文案（hover title），未命中返回 ''
// （判定规则与 renderCandidatePlaceholder 的违规变体一致，见 web/js/content_violation.js）
function getFirstFrameViolationTitle(error) {
    const cv = typeof window !== 'undefined' ? window.ContentViolation : null;
    if (!cv || typeof cv.isViolation !== 'function' || !error || !cv.isViolation(error)) return '';
    return typeof cv.describe === 'function'
        ? (cv.describe(error) || i18nT('msg_content_violation_retry', '内容审核未通过：请检查提示词和参考图后重试'))
        : '';
}

function assetBadge(scene, kind, label) {
    if (kind === 'first_frame') {
        const status = getFirstFrameDisplayStatus(scene);
        if (status === 'ready') return `<span class="status ready">${label}${i18nT('status_generated', '已生成')}</span>`;
        if (['running', 'pending', 'regenerating', 'regenerate_pending'].includes(status)) {
            return `<span class="status running">${label}${getFirstFrameStatusLabel(status)}</span>`;
        }
        if (status === 'failed' || status === 'regenerate_failed') {
            // 内容违规变体：角标直接显示「内容违规」，hover 展示友好原因
            const violationTitle = getFirstFrameViolationTitle(scene?.firstFrameError);
            const text = violationTitle ? i18nT('status_content_violation', '内容违规') : getFirstFrameStatusLabel(status);
            const titleAttr = violationTitle ? ` title="${escapeHtml(violationTitle)}"` : '';
            return `<span class="status failed${violationTitle ? ' violation' : ''}"${titleAttr}>${label}${text}</span>`;
        }
        // 参考生视频模式下分镜图非必需：缺失不展示「待生成」，避免误导用户必须补图
        if (status === 'missing' && state.videoImageMode === 'multi_reference') {
            return `<span class="status idle">${i18nT('status_scene_image_exempt', '免分镜图')}</span>`;
        }
        return `<span class="status idle">${label}${i18nT('status_pending_generate', '待生成')}</span>`;
    }
    return hasAsset(scene, kind)
        ? `<span class="status ready">${label}${i18nT('status_generated', '已生成')}</span>`
        : `<span class="status idle">${label}${i18nT('status_pending_generate', '待生成')}</span>`;
}

// 分镜难度 badge：易=绿 / 中=橙 / 难=红（与 .status.ready/running/failed 同色系）
function difficultyBadge(scene) {
    const d = scene.difficulty;
    let cls = 'diff-medium';
    if (d === '易') cls = 'diff-easy';
    else if (d === '难') cls = 'diff-hard';
    return `<span class="difficulty-badge ${cls}">${escapeHtml(d || i18nT('option_medium', '中'))}</span>`;
}

// 所属幕/分镜组名称（仅在存在时显示，避免空标签）
function actNameTag(scene) {
    return scene.actName
        ? `<span class="act-name-tag" title="${escapeHtml(scene.actName)}">${escapeHtml(scene.actName)}</span>`
        : '';
}

/** 幕号：grp_001 → 幕01；无 groupId 返回空 */
function groupActLabel(scene) {
    if (!scene || !scene.groupId) return '';
    const numStr = String(scene.groupId).replace(/^grp_?0*/i, '');
    const num = parseInt(numStr, 10);
    if (!Number.isFinite(num) || num <= 0) return '';
    return `${i18nT('label_act', '幕')}${String(num).padStart(2, '0')}`;
}

function videoTypeBadgeClass(videoType) {
    const key = String(videoType || 'video').toLowerCase();
    if (key === 'digital_human') return 'type-digital-human';
    if (key === 'image') return 'type-image';
    return 'type-video';
}

/** 场景：补全 avatar（与左侧栏一致） */
function resolveSceneLocation(scene) {
    if (!scene || !scene.location) return null;
    let loc = { ...scene.location };
    const locId = loc.id || loc.db_id;
    if (locId && !loc.avatar && !loc.reference_image) {
        const fullLoc = (state.locations || []).find((l) => String(l.id) === String(locId));
        if (fullLoc) loc = { ...fullLoc, ...loc };
    }
    const avatar = loc.avatar || loc.reference_image || mapAssetAvatar(loc.raw || loc) || '';
    return {
        id: locId,
        name: loc.name || i18nT('label_scene', '场景'),
        avatar,
    };
}

/**
 * 角色列表（去重保序）：
 * 1) 对话 characterId  2) referenceSelections.characters  3) 提示词【【角色】】
 *
 * missing=true 表示角色不在世界角色库（幽灵角色，点击/生图会报"角色不存在"）；
 * missingRef=true 表示在库但无任何参考图（生图参考图不生效）。
 * 两者均保留展示（便于用户发现），由渲染层用警示样式区分。
 */
function resolveSceneCharacters(scene) {
    if (!scene) return [];
    const byKey = new Map();
    const worldChars = state.characters || [];

    const findById = (id) => worldChars.find((c) => String(c.id) === String(id));
    const findByName = (name) => {
        const n = String(name || '').trim().replace(/\s+/g, '');
        if (!n) return null;
        return worldChars.find((c) => String(c.name || '').trim().replace(/\s+/g, '') === n);
    };
    const hasReference = (c) => Boolean(
        c && (c.reference_image
            || (Array.isArray(c.reference_images) && c.reference_images.length)
            || (c.raw && (c.raw.reference_image || (Array.isArray(c.raw.reference_images) && c.raw.reference_images.length))))
    );
    const avatarOf = (c, fallback = '') =>
        (c && (c.avatar || c.reference_image || mapAssetAvatar(c.raw || c))) || fallback || '';

    const add = (id, name, avatar, missing = false) => {
        const nm = String(name || '').trim();
        if (!nm) return;
        const key = id != null && id !== '' ? `id:${id}` : `name:${nm.replace(/\s+/g, '')}`;
        if (byKey.has(key)) return;
        byKey.set(key, {
            id: id ?? null,
            name: nm,
            avatar: avatar || '',
            missing,
            missingRef: !missing && !avatar && !hasReference(id != null ? findById(id) : findByName(nm)),
        });
    };

    (scene.dialogues || []).forEach((d) => {
        if (d.characterId == null || d.characterId === '') return;
        const c = findById(d.characterId);
        if (c) add(c.id, c.name, avatarOf(c));
    });

    const refChars = scene.referenceSelections?.characters || {};
    Object.entries(refChars).forEach(([key, item]) => {
        const id = item?.character_id ?? item?.characterId ?? null;
        const nameFromKey = String(key || '').replace(/^name:/, '');
        const name = (item?.name || nameFromKey || '').trim();
        const c = (id != null ? findById(id) : null) || findByName(name);
        if (c) add(c.id, c.name, avatarOf(c, item?.url || ''));
        else if (name) add(id, name, item?.url || '', true);
    });

    const texts = normalizeKnownCharacterMentions([
        scene.promptJson?.scene_desc || '',
        scene.promptJson?.character_desc || '',
        scene.videoPrompt || '',
    ].join('\n'), worldChars.map((c) => c.name).filter(Boolean));
    const re = /【【([^】]+)】】/g;
    let match;
    while ((match = re.exec(texts)) !== null) {
        const name = String(match[1] || '').trim();
        const c = findByName(name);
        if (c) add(c.id, c.name, avatarOf(c));
        else if (name) add(null, name, '', true);
    }

    return Array.from(byKey.values());
}

/** 有台词的对白配音进度；无对白返回 null（不展示） */
function dialogueAudioProgress(scene) {
    const dialogues = (scene?.dialogues || []).filter((d) => String(d.text || '').trim());
    if (!dialogues.length) return null;
    const done = dialogues.filter((d) => String(d.audioUrl || d.audio_url || '').trim()).length;
    return { done, total: dialogues.length };
}

function audioProgressBadge(scene) {
    const p = dialogueAudioProgress(scene);
    if (!p) return '';
    const cls = p.done >= p.total ? 'ready' : (p.done > 0 ? 'running' : 'idle');
    return `<span class="status ${cls}" title="${i18nT('title_voiceover_progress', '配音进度')}">${i18nT('label_voice_progress_short', '配')} ${p.done}/${p.total}</span>`;
}

// 「缺 3D 空间代码」徽标：效果模式开了 3D 拆分、同板其他分镜有 three_scene_code 而本镜
// 没有（拆分时整段漏写，2026-11-24 故事板 18 分镜 6/7/8）。点开 3D 预览会静默退回旧
// 布局示意图，生图也不带 3D 参考——在卡片上标出来（判定见 isMissingThreeSceneCode）。
// 空间提示词新 schema（storyboard_spatial_prompt_plan.md P4）：带 spatial_prompt 的镜
// 由异步 3D 任务生成，徽标改读状态接口（未生成/生成中/失败；见 spatial_3d_status.js）。
function missingThreeCodeBadge(scene) {
    const spatialBadge = spatial3dBadgeHtml(scene);
    if (spatialBadge) return spatialBadge;
    if (!isMissingThreeSceneCode(scene, state.scenes)) return '';
    return `<span class="status failed" title="${i18nT('title_shot_missing_three_code', '本镜缺少 3D 空间代码（人物站位与机位）：3D 预览显示的是布局示意图，不是真实 3D 空间；生成图片时也不会参考 3D 空间')}">${i18nT('label_shot_missing_three_code', '缺 3D 代码')}</span>`;
}

function digitalHumanAudioHint(scene) {
    const dialogues = scene?.dialogues || [];
    const hasReadyAudio = dialogues.some((dialogue) =>
        String(dialogue.audioUrl || dialogue.audio_url || '').trim()
    );
    if (hasReadyAudio) {
        return {
            label: i18nT('status_voice_ready', '配音已就绪'),
            cssClass: 'ready',
            title: i18nT('hint_dh_voice_ready', '对口型分镜配音已完成，可以生成 MiniMax H3 数字人视频'),
        };
    }

    const runningStatuses = new Set([0, 1, '0', '1', 'pending', 'queued', 'running', 'processing']);
    const hasRunningAudio = dialogues.some((dialogue) => {
        const status = dialogue.audioStatus ?? dialogue.audio_status ?? dialogue.status;
        return runningStatuses.has(typeof status === 'string' ? status.toLowerCase() : status);
    });
    if (hasRunningAudio) {
        return {
            label: i18nT('status_voice_generating', '配音生成中'),
            cssClass: 'running',
            title: i18nT('hint_dh_voice_generating', '对口型分镜的配音正在生成，完成后即可生成 MiniMax H3 数字人视频'),
        };
    }

    return {
        label: i18nT('status_voice_required', '需先配音'),
        cssClass: 'missing',
        title: i18nT('hint_dh_voice_required', '对口型分镜：请先在对话 Tab 生成配音，再生成 MiniMax H3 数字人视频'),
    };
}

export function updateDigitalHumanAudioHint(scene) {
    if (!scene || scene.id !== state.currentSceneId) return false;
    const element = document.querySelector('.ai-dh-hint');
    if (!element) return false;
    const hint = digitalHumanAudioHint(scene);
    element.className = `ai-dh-hint ${hint.cssClass}`;
    element.title = hint.title;
    element.textContent = `${i18nT('video_type_dh', '对口型')} · MiniMax H3 · ${hint.label}`;
    return true;
}

function renderGridThumb(scene) {
    const act = groupActLabel(scene);
    const typeLabel = videoTypeLabel(scene?.videoType);
    const typeCls = videoTypeBadgeClass(scene?.videoType);
    return `
        <div class="storyboard-thumb">
            ${mediaFrame(scene)}
            <span class="grid-type-badge ${typeCls}">${escapeHtml(typeLabel)}</span>
            <span class="grid-thumb-duration">${escapeHtml(scene.durationLabel || '00:00')}</span>
            ${act ? `<span class="grid-thumb-act">${escapeHtml(act)}</span>` : ''}
        </div>`;
}

function renderGridLocationRow(scene) {
    const loc = resolveSceneLocation(scene);
    if (!loc) {
        return `<div class="card-meta-row card-location is-empty" title="${i18nT('status_no_location', '未选场景')}">
            <span class="card-meta-icon" aria-hidden="true">📍</span>
            <span class="card-meta-text is-muted">${i18nT('status_no_location', '未选场景')}</span>
        </div>`;
    }
    const img = loc.avatar
        ? `<img class="card-meta-avatar is-square" src="${escapeHtml(getThumbnailUrl(loc.avatar, 24))}" alt="">`
        : `<span class="card-meta-avatar is-square is-placeholder" aria-hidden="true"></span>`;
    return `<div class="card-meta-row card-location" title="${escapeHtml(loc.name)}">
        <span class="card-meta-icon" aria-hidden="true">📍</span>
        ${img}
        <span class="card-meta-text">${escapeHtml(truncateText(loc.name, 14))}</span>
    </div>`;
}

function renderGridCharactersRow(scene) {
    const chars = resolveSceneCharacters(scene);
    if (!chars.length) {
        return `<div class="card-meta-row card-characters is-empty" title="${i18nT('status_no_characters', '无角色')}">
            <span class="card-meta-icon" aria-hidden="true">👤</span>
            <span class="card-meta-text is-muted">${i18nT('status_no_characters', '无角色')}</span>
        </div>`;
    }
    const maxShow = 3;
    const shown = chars.slice(0, maxShow);
    const rest = chars.length - maxShow;
    const avatars = shown.map((c) => {
        const stateCls = c.missing ? ' is-missing' : (c.missingRef ? ' is-no-ref' : '');
        const tip = c.missing
            ? `${c.name}（${i18nT('hint_char_not_in_library', '未在角色库中，生成分镜图将跳过该角色参考')}）`
            : (c.missingRef ? `${c.name}（${i18nT('hint_char_missing_reference', '缺参考图，生成分镜图不使用该角色参考')}）` : c.name);
        if (c.avatar) {
            return `<img class="card-char-avatar${stateCls}" src="${escapeHtml(getThumbnailUrl(c.avatar, 24))}" alt="${escapeHtml(c.name)}" title="${escapeHtml(tip)}">`;
        }
        const initial = (c.name || '?').slice(0, 1);
        return `<span class="card-char-avatar is-placeholder${stateCls}" title="${escapeHtml(tip)}">${escapeHtml(initial)}</span>`;
    }).join('');
    const nameParts = shown.map((c) => c.name + (c.missing ? '?' : ''));
    if (rest > 0) nameParts.push(`+${rest}`);
    const nameText = nameParts.join(' · ');
    const hasAbnormal = chars.some((c) => c.missing || c.missingRef);
    const fullTitle = chars.map((c) => c.name + (c.missing ? `（${i18nT('status_not_in_library', '未入库')}）` : (c.missingRef ? `（${i18nT('status_missing_reference', '缺参考图')}）` : ''))).join('、');
    return `<div class="card-meta-row card-characters${hasAbnormal ? ' has-abnormal' : ''}" title="${escapeHtml(fullTitle)}">
        <span class="card-char-stack">${avatars}</span>
        <span class="card-meta-text">${escapeHtml(truncateText(nameText, 18))}</span>
    </div>`;
}

function renderGridPerspective(scene) {
    const perspective = String(
        scene?.promptJson?.perspective || scene?.sceneInfo?.perspective || ''
    ).trim();
    if (!perspective) return '';
    return `<div class="card-perspective" title="${escapeHtml(perspective)}">${escapeHtml(truncateText(perspective, 22))}</div>`;
}

/** 分镜卡「3D」入口：无空间数据时不展示；商业能力不可用时保留入口但置灰并说明原因。 */
export function renderSpatialPreviewButton(scene) {
    if (state.directorStageGenerated === false || !hasSpatialLayout(scene)) return '';
    const spatialAvailable = isSpatialGenerationAvailable();
    const title = spatialAvailable
        ? i18nT('title_open_spatial_preview', '3D 空间布局预览')
        : i18nT('title_spatial_community_locked', '3D 空间为商业版功能，社区版/开源版暂不可用');
    const lockedAttrs = spatialAvailable
        ? ''
        : ' aria-disabled="true" data-spatial-locked="true"';
    return `<button type="button" class="${spatialAvailable ? '' : 'is-spatial-locked'}" data-action="open-spatial-preview" data-id="${scene.id}"${lockedAttrs} title="${escapeHtmlAttr(title)}">3D</button>`;
}

/** 单张 Grid 卡片（cell 含 insert slot），renderGridInner / 局部刷新共用 */
function renderStoryboardCardCell(scene, nextScene) {
    if (!scene) return '';
    const groupLabel = groupActLabel(scene);
    const actName = String(scene.actName || '').trim();
    // 幕号已在缩略图展示时，body 仅在 actName 与幕号不同时再显示长名称
    const showActName = actName && actName !== groupLabel;
    const selecting = isBatchSelectionActive();
    const selected = selecting && isSceneSelected(scene.id);
    return `
            <div class="storyboard-grid-cell" data-scene-id="${scene.id}">
                <article class="storyboard-card ${state.currentSceneId === scene.id ? 'active' : ''} ${selecting ? 'is-batch-selecting' : ''} ${selected ? 'is-batch-selected' : ''}" data-scene="${scene.id}">
                    ${selecting ? `<input class="storyboard-batch-checkbox" type="checkbox" data-action="toggle-batch-scene" data-id="${scene.id}" aria-label="${i18nT('aria_select_scene', '选择')}${escapeHtml(scene.title)}" ${selected ? 'checked' : ''} ${state.batchSelection?.submittingAction ? 'disabled' : ''}>` : ''}
                    ${renderGridThumb(scene)}
                    <div class="storyboard-card-body">
                        <div class="card-title-row">
                            <h3>${escapeHtml(scene.title)}</h3>
                            ${difficultyBadge(scene)}
                        </div>
                        <div class="card-status">${assetBadge(scene, 'first_frame', i18nT('label_image_short', '图'))} ${assetBadge(scene, 'video', i18nT('video_type_video', '视频'))} ${audioProgressBadge(scene)} ${missingThreeCodeBadge(scene)} ${shotConformityBadgeHtml(scene)}</div>
                        ${renderGridLocationRow(scene)}
                        ${renderGridCharactersRow(scene)}
                        ${renderGridPerspective(scene)}
                        ${showActName ? `<div class="card-act-name">${actNameTag(scene)}</div>` : ''}
                        ${selecting ? '' : `<div class="storyboard-card-actions">
                            <button data-action="edit-scene" data-id="${scene.id}">${icon('edit', 14)} ${i18nT('btn_edit', '编辑')}</button>
                            ${renderSpatialPreviewButton(scene)}
                            <button data-action="duplicate-scene" data-id="${scene.id}"${state.duplicatingSceneId === scene.id ? ' disabled' : ''}>${icon('copy', 14)} ${i18nT('btn_duplicate', '复制')}</button>
                            <button data-action="delete-scene" data-id="${scene.id}">${icon('delete', 14)} ${i18nT('btn_delete', '删除')}</button>
                        </div>`}
                    </div>
                </article>
                ${!selecting && nextScene ? renderInsertSceneSlot(scene, nextScene, 'grid') : ''}
            </div>`;
}

function renderFirstFrameColoringToolbar(scene) {
    // 播放中 / 无图 / 当前预览不是图：不展示
    if (!scene || state.isPlaying) return '';
    const previewMedia = choosePreviewMedia(scene);
    if (previewMedia.kind !== 'image' || !previewMedia.url) return '';
    // 「入库」按钮置灰态：资产库未开启时渲染即灰，开启后由
    // AssetLibrary.applyAddButtonState 全局刷新还原（见 web/js/asset_library.js）
    const alDisabled = !!(window.AssetLibrary && window.AssetLibrary.isAddDisabled && window.AssetLibrary.isAddDisabled());
    const alLabel = i18nT('btn_add_to_asset_library', '入库');
    const alTitle = alDisabled
        ? window.AssetLibrary.getAddDisabledTitle()
        : i18nT('title_add_to_asset_library', '加入资产库');
    return `
        <div class="preview-image-toolbar">
            <button
                type="button"
                class="preview-tool-btn"
                data-action="color-first-frame"
                title="${i18nT('title_color_edit_scene', '涂鸦编辑分镜图')}"
            >${icon('edit', 14)} ${i18nT('btn_color_edit', '涂鸦编辑')}</button>
            <button
                type="button"
                class="preview-tool-btn${alDisabled ? ' al-add-disabled' : ''}"
                data-action="add-scene-image-to-asset-library"
                data-image-url="${escapeHtml(previewMedia.url)}"
                data-asset-name="${escapeHtml(scene.title || '')}"
                data-al-add-btn
                data-al-add-title="${escapeHtmlAttr(i18nT('title_add_to_asset_library', '加入资产库'))}"
                title="${escapeHtmlAttr(alTitle)}"
                ${alDisabled ? 'aria-disabled="true"' : ''}
            >${icon('star', 14)} ${alLabel}</button>
        </div>`;
}

export function mediaFrame(scene) {
    if (!scene) {
        return `<div class="preview-empty">${i18nT('msg_select_scene_to_edit', '选择一个分镜开始编辑')}</div>`;
    }
    // 时间轴预览播放中由 playback.js 接管媒体元素；静态渲染时保留 controls。
    const previewMedia = choosePreviewMedia(scene);
    if (previewMedia.kind === 'video') {
        if (state.isPlaying) {
            return `<video src="${escapeHtml(previewMedia.url)}" playsinline muted class="preview-media is-playback"></video>`;
        }
        return `<video src="${escapeHtml(previewMedia.url)}" controls class="preview-media"></video>`;
    }
    if (previewMedia.kind === 'image') {
        return `<div class="preview-media-stack">
            <img src="${escapeHtml(previewMedia.url)}" alt="${escapeHtml(scene.title)}" class="preview-media">
            ${renderFirstFrameColoringToolbar(scene)}
        </div>`;
    }
    const displayStatus = getFirstFrameDisplayStatus(scene);
    // 内容违规变体：失败态且错误命中违规特征时，文案改为「内容违规」，hover 展示友好原因
    const violationTitle = ['failed', 'regenerate_failed'].includes(displayStatus)
        ? getFirstFrameViolationTitle(scene.firstFrameError) : '';
    const emptyText = violationTitle ? i18nT('status_content_violation', '内容违规') : (getFirstFrameStatusLabel(displayStatus) || i18nT('msg_scene_no_image', '当前分镜还没有画面'));
    const titleAttr = violationTitle ? ` title="${escapeHtml(violationTitle)}"` : '';
    return `<div class="preview-empty preview-empty-${displayStatus}"${titleAttr}>${escapeHtml(emptyText)}</div>`;
}

/** 主预览字幕层 HTML（播放引擎写入文本）；内层 span 承载文字（无背景盒，对齐导出 ASS） */
export function previewSubtitleHtml() {
    return '<div class="preview-subtitle" hidden><span class="preview-subtitle-text"></span></div>';
}

function renderFirstFrameStatusMark(scene) {
    const status = getFirstFrameDisplayStatus(scene);
    if (status === 'ready') return '';
    const label = getFirstFrameStatusLabel(status);
    const spinner = status === 'running' || status === 'regenerating' ? icon('loading', 12) : '';
    return `<span class="first-frame-status-mark ${status}">${spinner}${escapeHtml(label)}</span>`;
}

function renderVideoTypeBadge(scene) {
    if (!isDigitalHumanScene(scene)) return '';
    return `<span class="scene-video-type-badge digital-human" title="${i18nT('title_dh_badge', '对口型（MiniMax H3，需先配音）')}">${i18nT('video_type_dh', '对口型')}</span>`;
}

function renderTimelineMediaFrame(scene) {
    const status = getFirstFrameDisplayStatus(scene);
    const label = getFirstFrameStatusLabel(status);
    // 内容违规变体：失败态且错误命中违规特征时，占位文案改为「内容违规」，hover 展示友好原因
    const violationTitle = ['failed', 'regenerate_failed'].includes(status)
        ? getFirstFrameViolationTitle(scene?.firstFrameError) : '';
    const fallbackText = violationTitle ? i18nT('status_content_violation', '内容违规') : (label || i18nT('status_no_image', '无画面'));
    const fallbackAttrs = violationTitle ? ` class="violation" title="${escapeHtml(violationTitle)}"` : '';
    return `<span class="scene-timeline-media-frame first-frame-${status}">
        ${renderFirstFrameStatusMark(scene)}
        ${renderVideoTypeBadge(scene)}
        ${scene.firstFrameUrl
            ? `<img src="${escapeHtml(scene.firstFrameUrl)}" alt="${escapeHtml(scene.title)}">`
            : `<span${fallbackAttrs}>${escapeHtml(fallbackText)}</span>`}
    </span>`;
}

function renderAutoCompleteControl() {
    const vm = getAutoCompleteButtonViewModel();
    const lockedAttrs = vm.locked ? 'aria-disabled="true" data-batch-locked="true"' : '';
    const disabledAttr = vm.disabled ? 'disabled' : '';
    const busyAttr = vm.busy ? 'aria-busy="true"' : '';
    const action = vm.retryFailed ? 'retry-image-batch-failures' : 'auto-complete-missing-frames';
    const title = vm.title || i18nT('title_batch_complete_first_frames', '批量补全缺失首帧');
    return `
        <button
            class="${vm.className}"
            data-action="${action}"
            ${lockedAttrs}
            ${disabledAttr}
            ${busyAttr}
            title="${escapeHtml(title)}"
        >${icon(vm.icon, 15)} <span>${escapeHtml(vm.label)}</span></button>`;
}

function renderAutoVideoCompleteControl() {
    const vm = getAutoVideoCompleteButtonViewModel();
    const lockedAttrs = vm.locked ? 'aria-disabled="true" data-batch-locked="true"' : '';
    const disabledAttr = vm.disabled ? 'disabled' : '';
    const busyAttr = vm.busy ? 'aria-busy="true"' : '';
    const title = escapeHtml(vm.title || i18nT('title_batch_generate_missing_videos', '批量生成缺失分镜视频（需已有首帧）'));
    return `
        <button
            class="${vm.className}"
            data-action="auto-complete-missing-videos"
            ${lockedAttrs}
            ${disabledAttr}
            ${busyAttr}
            title="${title}"
        >${icon(vm.icon, 15)} <span>${escapeHtml(vm.label)}</span></button>`;
}

function renderAutoCompleteHeader(title, actionsHtml = '') {
    if (state.viewMode === 'grid' && isBatchSelectionActive()) {
        const selectedCount = getSelectedSceneIds().length;
        const totalCount = (state.scenes || []).length;
        const submitting = Boolean(state.batchSelection?.submittingAction);
        const disabled = selectedCount === 0 || submitting ? 'disabled' : '';
        const selectedIds = new Set(getSelectedSceneIds().map(String));
        const selectedScenes = (state.scenes || []).filter(scene => selectedIds.has(String(scene.id)));
        const existingImageCount = selectedScenes.filter(scene => Boolean(String(scene.firstFrameUrl || '').trim())).length;
        const isCommunity = String(state.editionInfo?.mode || '').toLowerCase() === 'community';
        const imageVerb = existingImageCount === 0
            ? i18nT('label_generate', '生成')
            : (existingImageCount === selectedCount ? i18nT('label_regenerate', '重新生成') : i18nT('label_generate_or_regenerate', '生成/重新生成'));
        const imageBatchActive = isAutoImageBatchActive();
        const imageActionLabel = imageBatchActive
            ? i18nT('status_scene_image_generating', '分镜图生成中')
            : `${isCommunity ? i18nT('label_batch', '批量') : i18nT('label_by_act', '按幕')}${imageVerb}${i18nT('label_scene_image_plural', '分镜图')}`;
        const imageActionTitle = imageBatchActive
            ? i18nT('hint_image_batch_active', '当前已有分镜图生成任务进行中')
            : `${isCommunity ? i18nT('hint_community_sequential_first_frames', '当前社区版将逐镜生成首帧') : i18nT('hint_act_grid_first_frames', '按幕使用 2×2/3×3 宫格生成首帧')}${i18nT('hint_existing_kept_candidates', '；已有图片会保留为候选')}`;
        const imageDisabled = selectedCount === 0 || submitting || imageBatchActive ? 'disabled' : '';
        return `
            <div class="auto-complete-header storyboard-batch-toolbar" data-auto-complete-header>
                <span class="auto-complete-title">${i18nT('label_selected_count', '已选择')} ${selectedCount} / ${totalCount}</span>
                <div class="auto-complete-actions" aria-live="polite">
                    <button class="btn-ghost" data-action="batch-select-all" ${submitting ? 'disabled' : ''}>${i18nT('btn_select_all', '全选')}</button>
                    <button class="btn-ghost" data-action="batch-invert-selection" ${submitting ? 'disabled' : ''}>${i18nT('btn_invert_selection', '反选')}</button>
                    <button class="btn-ghost" data-action="batch-clear-selection" ${submitting ? 'disabled' : ''}>${i18nT('btn_clear_selection', '清空')}</button>
                    <span class="storyboard-batch-divider" aria-hidden="true"></span>
                    <button data-action="batch-generate-voiceovers" ${disabled}>${icon('mic', 15)} ${i18nT('btn_batch_generate_voiceover', '批量生成配音')}</button>
                    <button data-action="batch-generate-videos" ${disabled}>${icon('video', 15)} ${i18nT('btn_batch_generate_videos', '批量生成视频')}</button>
                    <button data-action="batch-generate-images" title="${imageActionTitle}" ${imageDisabled}>${icon('wand', 15)} ${imageActionLabel}</button>
                    <button class="storyboard-batch-delete" data-action="batch-delete-scenes" ${disabled}>${icon('delete', 15)} ${i18nT('btn_delete_scene', '删除分镜')}</button>
                    <button class="btn-ghost" data-action="exit-batch-selection" ${submitting ? 'disabled' : ''}>${i18nT('btn_done', '完成')}</button>
                    ${actionsHtml}
                </div>
            </div>`;
    }
    const summary = getAutoCompleteSummary();
    const videoSummary = getAutoVideoCompleteSummary();
    const videoHint = videoSummary.missingCount > 0
        ? ` · ${i18nT('video_type_video', '视频')} ${videoSummary.missingCount} ${i18nT('status_pending_generate', '待生成')}`
        : '';
    // 参考生视频模式下分镜图非必需：不展示图片「N 个待生成」，避免误导用户必须补图
    const isRefVideoMode = state.videoImageMode === 'multi_reference';
    const imageHint = isRefVideoMode ? '' : ` · ${summary.missingCount} ${i18nT('label_pending_count', '个待生成')}`;
    const refModeHint = isRefVideoMode ? ` · ${i18nT('hint_ref_mode_exempt', '参考生视频免分镜图')}` : '';
    const gate = state.autoImageLocationGate || {};
    const parentNames = (gate.blockers || [])
        .map(item => item.parent_location_name)
        .filter(Boolean)
        .join('、');
    const gateMessage = gate.status && gate.status !== 'idle'
        ? `<span class="auto-location-reference-alert ${escapeHtml(gate.status)}"
                 title="${escapeHtml(gate.message || '')}">${escapeHtml(
                     parentNames
                         ? `${parentNames} ${i18nT('hint_missing_ref_queue_paused', '缺少参考图，后续分镜队列尚未启动')}`
                         : (gate.message || i18nT('hint_scene_ref_not_ready', '场景参考图尚未就绪')),
                 )}</span>`
        : '';
    return `
        <div class="auto-complete-header" data-auto-complete-header>
            <span class="auto-complete-title">${escapeHtml(title)} · ${summary.totalScenes} ${i18nT('label_scenes_count', '个分镜')}${imageHint}${videoHint}${refModeHint}</span>
            ${shotConformitySummaryHtml()}
            ${gateMessage}
            <div class="auto-complete-actions" aria-live="polite">
                ${renderAutoCompleteControl()}
                ${renderAutoVideoCompleteControl()}
                ${actionsHtml}
            </div>
        </div>`;
}

// 预览媒体（img/video）的稳定 key，用于判断新旧是否同一资源
export function previewMediaKey(el) {
    if (!el) return '';
    return `${el.tagName}|${el.getAttribute('src') || ''}`;
}

// 给新插入的 .preview-media 元素附加过渡：与 oldKey 相同则立即显示（避免重建闪烁），不同则等加载后淡入。
// 供 renderApp 全量重建与 polling 局部更新复用。
export function attachPreviewMediaTransition(newPreview, oldKey) {
    if (!newPreview) return;
    if (newPreview.classList.contains('preview-media')) {
        const newKey = previewMediaKey(newPreview);
        if (newKey === oldKey) {
            newPreview.classList.add('loaded');
            return;
        }
        if (newPreview.tagName === 'IMG') {
            if (newPreview.complete && newPreview.naturalWidth > 0) {
                newPreview.classList.add('loaded');
            } else {
                newPreview.addEventListener('load', () => newPreview.classList.add('loaded'), { once: true });
                newPreview.addEventListener('error', () => newPreview.classList.add('loaded'), { once: true });
            }
        } else if (newPreview.tagName === 'VIDEO') {
            if (newPreview.readyState >= 2) {
                newPreview.classList.add('loaded');
            } else {
                newPreview.addEventListener('loadeddata', () => newPreview.classList.add('loaded'), { once: true });
                newPreview.addEventListener('error', () => newPreview.classList.add('loaded'), { once: true });
            }
        } else {
            newPreview.classList.add('loaded');
        }
    }
}

function episodeFolderStatusLabel(folder) {
    if (!folder) return '';
    if (folder.storyboard_id) {
        const n = Number(folder.scene_count) || 0;
        return n > 0 ? `${n} ${i18nT('label_scene_word', '分镜')}` : i18nT('status_created', '已创建');
    }
    if (folder.status === 'not_created' || folder.script_id) return i18nT('status_no_storyboard', '未建故事板');
    return i18nT('status_can_create', '可新建');
}

function renderEpisodeOwnerScope() {
    if (!state.isStoryboardAdmin) return '';
    const scope = state.episodeOwnerScope || 'mine';
    const button = (value, label) => `
        <button type="button" class="episode-owner-scope-btn ${scope === value ? 'is-active' : ''}"
            data-action="set-episode-owner-scope" data-scope="${value}">${label}</button>`;
    const search = scope === 'user'
        ? `
            <div class="episode-owner-search">
                <input type="search" class="episode-owner-input" data-episode-owner-input
                    placeholder="${i18nT('placeholder_storyboard_owner', '昵称或账号')}"
                    value="${escapeHtml(state.episodeOwnerQuery || '')}">
                <button type="button" class="episode-picker-go" data-action="search-episode-owner">${i18nT('btn_storyboard_owner_search', '查看')}</button>
            </div>`
        : '';
    const hint = state.episodeOwnerHint
        ? `<p class="episode-owner-hint">${escapeHtml(state.episodeOwnerHint)}</p>`
        : '';
    return `
        <div class="episode-owner-scope" role="group" aria-label="${i18nT('label_episode_owner_scope', '故事板范围')}">
            ${button('mine', i18nT('scope_storyboard_mine', '只看自己'))}
            ${button('all', i18nT('scope_storyboard_all', '查看全部'))}
            ${button('user', i18nT('scope_storyboard_user', '查看指定用户'))}
            ${search}
            ${hint}
        </div>`;
}

function renderEpisodePicker() {
    if (!state.showEpisodePicker) return '';
    const folders = [...(state.episodeFolders || [])]
        .sort((a, b) => {
            const epDiff = (Number(a.episode_number) || 0) - (Number(b.episode_number) || 0);
            if (epDiff) return epDiff;
            return String(a.owner_nickname || '').localeCompare(String(b.owner_nickname || ''), 'zh');
        });
    const currentEp = Number(state.episodeNumber) || 1;
    const currentOwner = Number(state.userId) || 0;
    const rows = folders.length
        ? folders.map((f) => {
            const ep = Number(f.episode_number) || 1;
            const sameEpisode = ep === currentEp;
            const sameOwner = !f.owner_user_id || Number(f.owner_user_id) === currentOwner;
            const active = sameEpisode && sameOwner ? 'active' : '';
            const title = f.script_title || f.storyboard_title || `${i18nT('label_episode_prefix', '第')}${ep}${i18nT('label_episode_suffix', '集')}`;
            const status = episodeFolderStatusLabel(f);
            const owner = String(f.owner_nickname || '').trim();
            const ownerHtml = owner
                ? `<span class="episode-picker-owner">${escapeHtml(owner)}</span>`
                : '';
            return `
                <button type="button" class="episode-picker-item ${active}"
                    data-action="switch-episode"
                    data-episode="${ep}"
                    data-script-id="${f.script_id || ''}"
                    data-storyboard-id="${f.storyboard_id || ''}"
                    data-owner-user-id="${f.owner_user_id || ''}"
                    title="${escapeHtml(title)}">
                    <span class="episode-picker-ep">${i18nT('label_episode_prefix', '第')}${ep}${i18nT('label_episode_suffix', '集')}</span>
                    <span class="episode-picker-main">
                        <span class="episode-picker-title">${escapeHtml(truncateText(title, 18))}</span>
                        ${ownerHtml}
                    </span>
                    <span class="episode-picker-status">${escapeHtml(status)}</span>
                </button>`;
        }).join('')
        : `<div class="episode-picker-empty">${state.episodeFoldersLoading ? i18nT('msg_episodes_loading', '加载中…') : i18nT('msg_no_episodes_hint', '暂无集列表，可在下方输入集数进入')}</div>`;

    return `
        <div class="episode-picker-panel" data-episode-picker-panel>
            ${renderEpisodeOwnerScope()}
            <div class="episode-picker-list">${rows}</div>
            <div class="episode-picker-custom">
                <label class="episode-picker-custom-label">${i18nT('label_other_episode', '其他集数')}</label>
                <div class="episode-picker-custom-row">
                    <input type="number" min="1" step="1" class="episode-picker-input"
                        data-episode-custom-input
                        placeholder="${i18nT('placeholder_episode_number', '输入集数')}"
                        value="">
                    <button type="button" class="btn-primary episode-picker-go" data-action="switch-episode-custom">${i18nT('btn_enter', '进入')}</button>
                </div>
                <p class="episode-picker-hint">${i18nT('hint_episode_auto_create', '无故事板时将自动创建；有剧本的集会自动关联剧本。')}</p>
            </div>
        </div>`;
}

function getPowerLevelClass(power) {
    const val = typeof power === 'number' ? power : parseFloat(String(power ?? '').replace(/,/g, ''));
    if (!Number.isFinite(val)) return '';
    if (val < 100) return 'low-power';
    if (val < 1000) return 'medium-power';
    return 'high-power';
}

function formatPowerDisplay(power) {
    if (power == null || power === '') return '--';
    const num = typeof power === 'number' ? power : Number(power);
    if (Number.isFinite(num)) return num.toLocaleString();
    return String(power);
}

function isEmptyStoryboard() {
    return !Array.isArray(state.scenes) || state.scenes.length === 0;
}

function hasActiveScriptSplit() {
    return Boolean(state.generateFromScriptTaskId || state.isGeneratingFromScript);
}

/** 空故事板且拆分弹窗已关、无进行中任务时，右上角显示「开始拆分」 */
function canShowStartSplitEntry() {
    return isEmptyStoryboard()
        && !hasActiveScriptSplit()
        && !state.showGenerateFromScriptDialog
        && !state.ratioGateActive;
}

// Header 拆分入口：进行中显示进度徽章；空板且弹窗已关时显示「开始拆分」
function renderHeaderSplitBadge() {
    if (state.generateFromScriptTaskId && !state.showGenerateProgressDialog) {
        const rawPct = Number(state.generateProgressPercent);
        const pct = Number.isFinite(rawPct) ? Math.round(Math.max(0, Math.min(100, rawPct))) : 0;
        const errored = Boolean(state.generateProgressError);
        const iconHtml = errored
            ? icon('stop', 14)
            : `<span class="spinner mini">${icon('loading', 14)}</span>`;
        const label = errored ? i18nT('status_split_pending', '拆分待处理') : `${i18nT('status_splitting', '拆分中')} ${pct}%`;
        const title = errored
            ? i18nT('title_split_stopped', '剧本拆分已停止，点击查看详情')
            : i18nT('title_split_running', '剧本拆分进行中（后台运行），点击查看进度');
        return `
        <button type="button" class="header-split-badge ${errored ? 'is-errored' : ''}"
            data-action="reopen-generate-progress" title="${escapeHtml(title)}">
            ${iconHtml}
            <span class="header-split-badge-label">${escapeHtml(label)}</span>
        </button>`;
    }
    if (!canShowStartSplitEntry()) return '';
    return `
        <button type="button" class="header-split-badge header-start-split"
            data-action="open-generate-from-script" title="${i18nT('title_start_split', '根据本集剧本拆分并生成分镜')}">
            ${icon('wand', 14)}
            <span class="header-split-badge-label">${i18nT('btn_start_split', '开始拆分')}</span>
        </button>`;
}

function renderHeader() {
    const power = state.computingPower;
    const powerText = formatPowerDisplay(power);
    const powerLevel = getPowerLevelClass(power);
    const epOpen = state.showEpisodePicker ? 'open' : '';
    return `
        <header class="header">
            <div class="header-left">
                <img src="/files/logo.svg" alt="Logo" class="header-logo-img" data-route="storyboard-list">
                <div>
                    <h1 class="header-title">${escapeHtml(state.title)}</h1>
                    <div class="header-subtitle">
                        <div class="episode-switcher ${epOpen}" data-episode-switcher>
                            <button type="button" class="episode-switcher-btn" data-action="toggle-episode-picker"
                                title="${i18nT('title_switch_episode', '切换集数（可进入尚未创建的故事板）')}" aria-expanded="${state.showEpisodePicker ? 'true' : 'false'}">
                                ${i18nT('label_episode_prefix', '第')}${state.episodeNumber || 1}${i18nT('label_episode_suffix', '集')}
                                <span class="episode-switcher-caret" aria-hidden="true">▾</span>
                            </button>
                            ${renderEpisodePicker()}
                        </div>
                        <span class="header-subtitle-sep">·</span>
                        <select class="header-ratio-select" data-ratio-select title="${i18nT('title_switch_ratio', '点击切换画面比例')}">
                            ${['9:16','3:4','1:1','4:3','16:9'].map(r => 
                                `<option value="${r}" ${state.workflowRatio === r ? 'selected' : ''}>${r}</option>`
                            ).join('')}
                        </select>
                        <select class="header-preview-res-select" data-preview-resolution-select
                            title="${i18nT('title_preview_resolution', '预览逻辑分辨率（与视频生成分辨率独立；默认 720p）')}">
                            ${PREVIEW_RESOLUTION_OPTIONS.map((opt) => {
                                const cur = normalizePreviewResolution(state.previewResolution);
                                const canvas = resolveLogicalCanvas(state.workflowRatio || '16:9', opt.value);
                                const dim = `${canvas.width}×${canvas.height}`;
                                return `<option value="${opt.value}" ${cur === opt.value ? 'selected' : ''}>${opt.label} · ${dim}</option>`;
                            }).join('')}
                        </select>
                        <span class="header-style-info" data-action="edit-global-style" title="${i18nT('title_edit_global_style', '点击编辑全局画风')}">
                            ${i18nT('label_style_name', '画风')}：${escapeHtml(truncateText(state.style, 15))}
                        </span>
                    </div>
                </div>
            </div>
            <nav class="header-nav" aria-label="${i18nT('aria_creative_nav', '创作工坊导航')}">
                <button class="header-nav-btn" data-route="script">${i18nT('btn_back_to_script', '剧本策划')}</button>
                <button class="header-nav-btn" data-route="canvas">${i18nT('btn_canvas_mode', '画布')}</button>
                <button class="header-nav-btn active" type="button">${i18nT('btn_editor_mode', '故事板')}</button>
            </nav>
            <div class="header-right">
                <span class="header-lang-slot" data-lang-switcher-slot></span>
                ${renderHeaderSplitBadge()}
                <button type="button"
                    class="computing-power-display ${powerLevel}"
                    data-action="open-power-logs"
                    title="${i18nT('title_power_view_logs', '当前算力（点击查看日志）')}">
                    <span class="power-icon">⚡</span>
                    <span class="power-value">${escapeHtml(powerText)}</span>
                </button>
                <button class="btn-primary" data-action="export-full">${i18nT('btn_one_click_video', '一键转视频')}</button>
                <button class="btn-ghost" data-action="export-scenes">${i18nT('btn_export_assets', '导出素材包')}</button>
            </div>
        </header>`;
}

/** 分镜时长超出模型上限时的提示文案（提交时后端会钳到最大档位，成片短于时间轴） */
function sceneDurationOverMaxHint(maxSeconds) {
    if (maxSeconds === null) return '';
    return i18nT('hint_scene_duration_exceeds_model', '超出当前模型上限，将按 {max} 秒生成')
        .replace('{max}', String(maxSeconds));
}

/**
 * 分镜时长低于模型最小档位时的提示文案。
 * 低于最小档不会拦截：生成与计费按最小档走，导出时长取决于「裁剪至配音时长」开关
 * （导出逻辑见 services/storyboard_export_service.py resolve_scene_export_span）。
 */
function sceneDurationBelowMinHint(minSeconds) {
    if (minSeconds === null) return '';
    const clipToScene = state.clipToAudioDuration !== false;
    const text = clipToScene
        ? i18nT(
            'hint_scene_duration_below_min_clipped',
            '低于当前模型最短档位 {min} 秒：将按 {min} 秒生成并计费，导出时按分镜时长裁剪（视频原声镜头保留完整视频）',
        )
        : i18nT(
            'hint_scene_duration_below_min_full',
            '低于当前模型最短档位 {min} 秒：将按 {min} 秒生成并计费，导出时保留完整视频（{min} 秒）',
        );
    return text.replace(/\{min\}/g, String(minSeconds));
}

/** 「改为 {min} 秒」吸附按钮文案 */
function sceneDurationSnapLabel(minSeconds) {
    return i18nT('btn_scene_duration_use_min', '改为 {min} 秒').replace('{min}', String(minSeconds));
}

/**
 * 分镜时长相对模型档位的提示状态（渲染与增量同步共用）。
 * 超上限：提示 + 手动保存被拒；低于最小档：提示 + 一键吸附按钮，不拦截保存。
 */
function sceneDurationLimitState(scene) {
    const tiers = getSceneDurationTiers(scene);
    const max = getSceneDurationMax(tiers);
    const min = getSceneDurationMin(tiers);
    const value = Number(scene?.duration);
    const over = max !== null && value > max;
    const below = min !== null && value < min;
    return {
        max,
        min,
        over,
        below,
        text: over ? sceneDurationOverMaxHint(max) : (below ? sceneDurationBelowMinHint(min) : ''),
        snapLabel: below ? sceneDurationSnapLabel(min) : '',
    };
}

/**
 * 把模型上下限、提示与吸附按钮写回已渲染的时长控件。
 * 保存成功 / 配音回写时长后调用，避免整块重绘左栏打断输入焦点。
 */
function applySceneDurationLimit(input, scene) {
    const limit = sceneDurationLimitState(scene);
    if (input) {
        if (limit.max === null) input.removeAttribute('max');
        else input.setAttribute('max', String(limit.max));
    }
    const hint = input?.closest?.('.assets-row')?.querySelector('[data-scene-duration-hint]');
    if (!hint) return;
    const textEl = hint.querySelector('[data-scene-duration-hint-text]');
    const snapEl = hint.querySelector('[data-scene-duration-snap]');
    hint.hidden = !limit.text;
    if (textEl) textEl.textContent = limit.text;
    if (snapEl) {
        snapEl.hidden = !limit.below;
        snapEl.textContent = limit.snapLabel;
    }
}

/** 供 events.js 在保存成功后同步上下限提示（不重绘左栏） */
export function syncSceneDurationLimit(scene) {
    const input = document.querySelector('[data-scene-duration-input]');
    if (!input || !scene || Number(input.dataset.sceneId) !== Number(scene.id)) return false;
    applySceneDurationLimit(input, scene);
    return true;
}

export function renderScenePanel(scene) {
    const prompt = scene.promptJson || {};
    const currentVideoType = String(scene.videoType || 'video');
    const switchState = state.videoTypeSwitch || {};
    const switchSaving = Boolean(switchState.saving);
    const dhAvailability = canSwitchToDigitalHuman(scene);
    const videoTypeSwitchHtml = currentVideoType === 'image' ? '' : `
        <div class="scene-video-type-switch">
            <div class="scene-video-type-switch-header">
                <span>${i18nT('label_scene_gen_mode', '分镜生成方式')}</span>
                <small>${switchSaving ? i18nT('status_switching', '正在切换…') : i18nT('hint_switch_keeps_videos', '切换后不会删除已有视频')}</small>
            </div>
            <div class="video-type-switch-options" role="group" aria-label="${i18nT('label_scene_gen_mode', '分镜生成方式')}">
                <button type="button"
                    class="video-type-switch-option ${currentVideoType === 'video' ? 'active' : ''}"
                    data-action="request-video-type-switch" data-video-type="video"
                    ${switchSaving || currentVideoType === 'video' ? 'disabled' : ''}>${i18nT('option_video_mode', '视频模式')}</button>
                <button type="button"
                    class="video-type-switch-option ${currentVideoType === 'digital_human' ? 'active' : ''}"
                    data-action="request-video-type-switch" data-video-type="digital_human"
                    title="${escapeHtml(dhAvailability.reason || i18nT('hint_dh_single_voiceover', '使用单人配音生成对口型视频'))}"
                    ${switchSaving || currentVideoType === 'digital_human' || !dhAvailability.allowed ? 'disabled' : ''}>${i18nT('video_type_dh', '对口型')}</button>
            </div>
            ${!dhAvailability.allowed ? `<div class="video-type-switch-warning">${i18nT('hint_dh_single_character_only', '对口型模式仅支持单个说话角色')}</div>` : ''}
        </div>`;

    const allChars = state.characters || [];

    // 丰富 location / props 使用 state 里的完整数据（含 avatar），即使后端只返回 id/name
    let currentLocation = scene && scene.location ? { ...scene.location } : null;
    if (currentLocation && !currentLocation.avatar && !currentLocation.reference_image) {
        const locId = currentLocation.id || currentLocation.db_id;
        const fullLoc = state.locations.find(l => String(l.id) === String(locId));
        if (fullLoc) currentLocation = { ...fullLoc, ...currentLocation };
    }

    // 场景显示（带头像，参考分镜节点可切换/添加）
    let locationHtml;
    if (currentLocation) {
        const loc = currentLocation;
        const locImg = loc.avatar || loc.reference_image;
        const locationSelection = scene.referenceSelections?.location;
        const locationLabel = locationSelection?.label || locationSelection?.angle || '';
        locationHtml = `<span class="asset-chip ${locationSelection?.url ? 'has-reference-selection' : ''}" data-action="select-location-reference" data-scene-id="${scene.id}" data-location-id="${escapeHtml(loc.id || loc.db_id || '')}" title="${i18nT('title_select_location_angle', '点击选择场景角度')}">
            ${locImg ? `<img src="${escapeHtml(getThumbnailUrl(locImg, 24))}" alt="">` : ''}
            ${escapeHtml(loc.name || i18nT('label_scene', '场景'))}
            ${locationLabel ? `<span class="reference-selection-label">${escapeHtml(locationLabel)}</span>` : ''}
            <span class="remove-x" data-action="remove-location" data-scene-id="${scene.id}" title="${i18nT('title_remove', '移除')}">×</span>
        </span>`;
    } else {
        locationHtml = `<span class="asset-chip add" data-action="switch-location" data-scene-id="${scene.id}">+ ${i18nT('btn_select_scene', '选择场景')}</span>`;
    }

    // 时长档位跟当前视频模型的生效实现方走（MiniMax H3 默认实现方只有 4–10 秒），
    // 无模型数据 / 对口型分镜回退常用档位；超出档位区间的既有时长只提示，不改写
    // （超上限提交时后端钳到最大档，低于最小档按最小档生成并计费）。
    const durationTiers = getSceneDurationTiers(scene);
    const durationLimit = sceneDurationLimitState(scene);
    const durationPresetsHtml = getSceneDurationPresets(durationTiers).map(value => {
        const selected = Number(scene.duration) === value;
        return `<button type="button" role="option" tabindex="-1"
            class="scene-duration-option ${selected ? 'active' : ''}"
            data-action="select-scene-duration" data-scene-duration="${value}"
            aria-selected="${selected}">${value} ${i18nT('label_seconds', '秒')}</button>`;
    }).join('');

    return `
        <div class="tab-panel">
            ${videoTypeSwitchHtml}
            <div class="scene-assets-bar">
                <div class="assets-row">
                    <span class="assets-label">${i18nT('label_scene', '场景')}:</span>
                    ${locationHtml}
                    <div class="scene-duration-editor" data-scene-duration-combobox>
                        <label for="scene-duration-input-${scene.id}">${i18nT('label_duration', '时长')}</label>
                        <div class="scene-duration-input-wrap">
                            <input id="scene-duration-input-${scene.id}" type="number" min="0" step="0.001"
                                ${durationLimit.max !== null ? `max="${durationLimit.max}"` : ''}
                                value="${escapeHtmlAttr(formatSceneDurationInput(scene.duration))}"
                                data-scene-duration-input data-scene-id="${scene.id}"
                                role="combobox" aria-autocomplete="none" aria-expanded="false"
                                aria-controls="scene-duration-menu-${scene.id}" aria-haspopup="listbox"
                                aria-label="${i18nT('label_duration_seconds', '时长（秒）')}"
                                title="${i18nT('title_scene_duration_editor', '选择常用时长，或输入后按回车保存')}">
                            <button type="button" class="scene-duration-toggle"
                                data-action="toggle-scene-duration-menu"
                                aria-label="${i18nT('title_scene_duration_options', '选择分镜时长')}"
                                aria-expanded="false" aria-controls="scene-duration-menu-${scene.id}">▾</button>
                            <span>${i18nT('label_seconds', '秒')}</span>
                        </div>
                        <div id="scene-duration-menu-${scene.id}" class="scene-duration-menu"
                            data-scene-duration-menu role="listbox"
                            aria-label="${i18nT('title_scene_duration_options', '选择分镜时长')}" hidden>
                            ${durationPresetsHtml}
                        </div>
                    </div>
                    <div class="scene-duration-hint" data-scene-duration-hint ${durationLimit.text ? '' : 'hidden'}>
                        <span data-scene-duration-hint-text>${escapeHtml(durationLimit.text)}</span>
                        <button type="button" class="scene-duration-snap" data-scene-duration-snap
                            data-action="snap-scene-duration-to-min"
                            ${durationLimit.below ? '' : 'hidden'}>${escapeHtml(durationLimit.snapLabel)}</button>
                    </div>
                </div>
            </div>

            <div class="info-card">
                <div class="info-card-header">
                    <div class="info-card-title">${icon('image', 18)} ${i18nT('label_scene_prompt', '画面提示词')}</div>
                </div>
                <div class="info-card-body">
                    <div style="font-size:10px;color:#9ca3af;margin-bottom:2px;">${i18nT('hint_at_insert_asset', '提示：输入 @ 可插入角色或道具')}</div>
                    <div class="prompt-display" data-prompt-type="scene" data-scene-id="${scene.id}" style="border:1px solid #ccc; padding:8px; border-radius:4px; background:#fff; min-height:80px; white-space:pre-wrap; font-size:12px; cursor:text; overflow:auto;">${renderPromptWithInlineRoles(prompt.scene_desc || '', allChars, state.props, scene)}</div>
                </div>
            </div>

            ${renderSpatialPromptCard(scene)}

            <div class="info-card">
                <div class="info-card-header">
                    <div class="info-card-title">${icon('image', 18)} ${i18nT('label_video_prompt', '视频提示词')}（${escapeHtml(videoTypeLabel(scene.videoType))}）${isDigitalHumanScene(scene) ? ` · ${i18nT('hint_lines_follow_voiceover', '台词以配音为准')}` : ''}</div>
                </div>
                <div class="info-card-body">
                    <div style="font-size:10px;color:#9ca3af;margin-bottom:2px;">${i18nT('hint_at_insert_asset', '提示：输入 @ 可插入角色或道具')}</div>
                    <div class="prompt-display" data-prompt-type="video" data-scene-id="${scene.id}" style="border:1px solid #ccc; padding:8px; border-radius:4px; background:#fff; min-height:80px; white-space:pre-wrap; font-size:12px; cursor:text; overflow:auto;">${renderPromptWithInlineRoles(scene.videoPrompt || '', allChars, state.props, scene)}</div>
                </div>
            </div>
        </div>`;
}

/**
 * 空间提示词卡片（storyboard_spatial_prompt_plan.md P4，D1）：
 * - 3D 镜（three_scene_code 非空）：只读展示 + 「生成依据 · 空间以 3D 为准」
 *   标注 + 「去 3D 调整」入口（字段已冻结，服务端改它返回 409）；
 * - 非 3D 镜：可编辑（编辑走与画面提示词同一套 contenteditable 编辑器，
 *   保存类型 data-prompt-type="spatial"，persistPromptValue 落 spatial_prompt）。
 * 文本经 escapeHtml 转义（CI lint_frontend_xss）。
 */
function renderSpatialPromptCard(scene) {
    const spatialPrompt = String(scene?.promptJson?.spatial_prompt || '').trim();
    if (!spatialPrompt) return '';
    const hasThreeCode = Boolean(String(scene?.promptJson?.three_scene_code || '').trim());
    if (hasThreeCode) {
        return `
        <div class="info-card spatial-prompt-card is-readonly">
            <div class="info-card-header">
                <div class="info-card-title">${i18nT('label_spatial_prompt', '空间提示词')}<span class="spatial-prompt-frozen-tag">${i18nT('label_spatial_prompt_frozen', '生成依据 · 空间以 3D 为准')}</span></div>
            </div>
            <div class="info-card-body">
                <div class="prompt-display is-readonly" data-prompt-type="spatial-readonly" data-scene-id="${scene.id}" style="border:1px dashed #d1d5db; padding:8px; border-radius:4px; background:#f9fafb; white-space:pre-wrap; font-size:12px; overflow:auto;">${escapeHtml(spatialPrompt)}</div>
                <div style="margin-top:6px;">
                    <button type="button" class="btn-ghost" data-action="open-spatial-preview" data-id="${scene.id}">${i18nT('btn_go_spatial_adjust', '去 3D 调整')}</button>
                </div>
            </div>
        </div>`;
    }
    return `
        <div class="info-card spatial-prompt-card">
            <div class="info-card-header">
                <div class="info-card-title">${i18nT('label_spatial_prompt', '空间提示词')}<span style="font-size:10px;color:#9ca3af;margin-left:6px;">${i18nT('hint_spatial_prompt_editable', '写机位/人物位置/背景，画面描述保持纯叙事')}</span></div>
            </div>
            <div class="info-card-body">
                <div class="prompt-display" data-prompt-type="spatial" data-scene-id="${scene.id}" style="border:1px solid #ccc; padding:8px; border-radius:4px; background:#fff; min-height:60px; white-space:pre-wrap; font-size:12px; cursor:text; overflow:auto;">${escapeHtml(spatialPrompt)}</div>
            </div>
        </div>`;
}

function renderDialogueAudioSource(scene) {
    const hasVideo = Boolean(String(scene.videoUrl || '').trim());
    const hasTts = sceneHasDialogueAudio(scene.dialogues);
    const preferredVideo = Boolean(scene.audioEmbedded);
    // 有效音源与预览/导出一致。音源口径：audio_embedded=0 仅在「有配音且用户显式选 TTS」
    // 时成立——无配音一律视频原声（存量 0 值分镜靠自动兜底过渡，首条配音落地时后端锁回 1）。
    const audioMode = resolveSceneAudioMode({
        visualType: hasVideo ? 'video' : 'empty',
        audioEmbedded: preferredVideo,
        audios: hasTts ? [{}] : [],
        videoHasAudio: scene.videoHasAudio,
    });
    const useVideoAudio = audioMode === SCENE_AUDIO_MODE.VIDEO;
    const autoVideoFallback = useVideoAudio && !preferredVideo && hasVideo && !hasTts;

    let hint = i18nT('hint_video_muted_use_dialogue_audio', '视频保持静音，连续预览和完整视频导出按顺序使用下方对话配音。');
    if (autoVideoFallback) {
        hint = i18nT('hint_no_dialogue_use_video_audio', '当前没有对话配音，暂用视频原声。');
    } else if (useVideoAudio && hasVideo) {
        hint = i18nT('hint_video_audio_track_used', '连续预览和完整视频导出使用视频自带音轨，不再播放下方对话配音。');
    } else if (preferredVideo && !hasVideo) {
        hint = hasTts
            ? i18nT('hint_no_video_temp_dialogue_audio', '当前分镜暂无视频；生成视频前，连续预览和导出会暂用下方对话配音。')
            : i18nT('hint_no_video_no_audio_preview_later', '当前分镜暂无视频与对话配音，生成后再预览。');
    } else if (!hasTts && !hasVideo) {
        hint = i18nT('hint_no_video_no_audio_generate_first', '暂无视频与对话配音；生成视频或配音后再预览。');
    }

    const videoLabel = autoVideoFallback
        ? `${i18nT('label_video_audio', '视频原声')}<span class="dialogue-audio-source-auto-badge">${i18nT('label_auto', '自动')}</span>`
        : i18nT('label_video_audio', '视频原声');
    // 无配音时不允许选 TTS（音源口径：TTS 仅在有配音时可选）
    const ttsTitle = hasTts
        ? i18nT('title_use_dialogue_audio', '使用下方对话配音')
        : i18nT('title_tts_source_disabled', '请先生成对话配音，再选择此来源');

    return `
        <section class="dialogue-audio-source" aria-labelledby="dialogue-audio-source-title">
            <div class="dialogue-audio-source-header">
                <strong id="dialogue-audio-source-title">${i18nT('label_audio_source', '音频来源')}</strong>
                <small>${i18nT('hint_audio_source_exclusive', '视频原声与对话配音不会同时播放')}</small>
            </div>
            <div class="dialogue-audio-source-options" role="radiogroup" aria-label="${i18nT('label_audio_source', '音频来源')}">
                <button type="button"
                    class="dialogue-audio-source-option ${useVideoAudio ? '' : 'active'}"
                    data-action="set-scene-audio-source" data-audio-source="tts"
                    role="radio" aria-checked="${useVideoAudio ? 'false' : 'true'}" ${hasTts ? '' : 'disabled'}
                    title="${ttsTitle}">${i18nT('btn_dialogue_audio_tts', '对话配音（TTS）')}</button>
                <button type="button"
                    class="dialogue-audio-source-option ${useVideoAudio ? 'active' : ''}"
                    data-action="set-scene-audio-source" data-audio-source="video"
                    role="radio" aria-checked="${useVideoAudio ? 'true' : 'false'}"
                    title="${hasVideo ? (autoVideoFallback ? i18nT('title_no_dialogue_auto_video_audio', '无对话配音，已自动使用视频原声') : i18nT('title_use_video_track', '使用视频文件自带的音轨')) : i18nT('status_scene_no_video', '当前分镜暂无视频')}"
                    ${!hasVideo ? 'disabled' : ''}>${videoLabel}</button>
            </div>
            <p class="dialogue-audio-source-hint">${escapeHtml(hint)}</p>
            ${renderVoiceReplaceControl(scene, hasVideo)}
        </section>`;
}

const VOICE_REPLACE_IN_FLIGHT = ['queued', 'asr', 'matching', 'converting', 'muxing'];

function voiceReplaceStatusLabel(job) {
    const status = String(job?.status || '');
    if (VOICE_REPLACE_IN_FLIGHT.includes(status)) return i18nT('status_replacing', '替换中…');
    if (status === 'wait_confirm') return i18nT('status_wait_confirm', '待确认');
    if (status === 'failed') return i18nT('btn_replace_failed_retry', '替换失败，重试');
    if (status === 'completed') return i18nT('btn_replace_again', '再次替换');
    if (status === 'skipped') return i18nT('btn_replace_voice', '替换音色');
    return i18nT('btn_replace_voice', '替换音色');
}

function renderVoiceReplaceControl(scene, hasVideo) {
    const dh = isDigitalHumanScene(scene);
    const job = state.voiceReplaceBySceneId?.[scene.id] || null;
    const running = VOICE_REPLACE_IN_FLIGHT.includes(String(job?.status || ''));
    const disabled = dh || !hasVideo || running;
    let title = i18nT('title_replace_voice_desc', '把当前成片对白换成角色参考音色（保留口型）');
    if (dh) title = i18nT('title_dh_no_replace', '对口型分镜不需要替换音色');
    else if (!hasVideo) title = i18nT('title_need_video_first', '请先生成或选中分镜视频');
    else if (running) title = i18nT('title_replacing_voice', '正在替换音色');
    let extra = '';
    if (job?.error_message) extra = job.error_message;
    else if (job?.skip_reason && job.status === 'skipped') extra = job.skip_reason;
    else if (running) extra = i18nT('hint_replacing_voice_progress', '正在抽音并替换角色音色，完成后会自动切到新视频');
    const extraHtml = extra
        ? `<p class="dialogue-audio-source-hint">${escapeHtml(String(extra))}</p>`
        : '';
    return `
        <button type="button"
            class="dialogue-audio-source-replace"
            data-action="replace-scene-voice"
            ${disabled ? 'disabled' : ''}
            title="${escapeHtml(title)}">${icon('mic', 14)} ${voiceReplaceStatusLabel(job)}<span class="beta-tag">Beta</span></button>
        ${extraHtml}`;
}

function renderDialogueEmoSummary(d) {
    const summary = formatEmoVecSummary(d.emoVec);
    const has = summary !== '未设置';
    // 数字放 tooltip，按钮上只用彩色小条展示各维度强弱，避免截断
    const bars = has ? getEmoVecActiveDims(d.emoVec).map(({ index, value }) => {
        const h = Math.max(3, Math.round((value / EMO_VEC_MAX_EACH) * 12));
        return `<span class="emo-bar" style="height:${h}px;background:${EMO_VEC_COLORS[index]}"></span>`;
    }).join('') : '';
    return `
        <button type="button" class="tool-button dialogue-emo-btn ${has ? 'has-emo' : ''}"
            data-action="edit-dialogue-emo-vec" data-dialogue-id="${d.id}"
            title="${has ? `${i18nT('label_emo_vec_title', '配音情感向量')}：${escapeHtml(summary)}${i18nT('title_click_to_edit', '（点击编辑）')}` : i18nT('title_view_edit_emo_vec', '查看/编辑配音情感向量')}">
            ${icon('music', 14)} ${i18nT('label_emotion', '情感')}${has ? `<span class="emo-bars" aria-hidden="true">${bars}</span>` : ''}
        </button>`;
}

// 配音音频区：生成中显示不确定进度条；设置变更后标记旧配音；失败给出重试提示。
// 需在 renderDialoguePanel 与 renderDialogueRowOuter 两处行模板中保持一致使用。
function renderDialogueAudioBlock(d) {
    const running = isAudioRunningStatus(d.audioStatus);
    const failed = !running && isAudioFailedStatus(d.audioStatus);
    const stale = !running && !failed && Boolean(d.audioStale && d.audioUrl);
    const audioHtml = d.audioUrl
        ? `<audio src="${escapeHtml(d.audioUrl)}" controls class="dialogue-audio ${running || stale ? 'is-stale' : ''}"></audio>`
        : '';
    let statusHtml = '';
    if (running) {
        statusHtml = `
            <div class="dialogue-audio-progress">
                <span class="dialogue-audio-progress-label">${d.audioUrl ? i18nT('msg_generating_new_voiceover', '正在生成新配音…（下方播放的仍是旧配音）') : i18nT('status_voiceover_generating', '配音生成中…')}</span>
                <span class="dialogue-audio-progress-track"><span class="dialogue-audio-progress-thumb"></span></span>
            </div>`;
    } else if (failed) {
        statusHtml = `<div class="dialogue-audio-note failed">${i18nT('msg_voiceover_failed', '配音生成失败')}${d.audioError ? `：${escapeHtml(d.audioError)}` : ''}${i18nT('msg_click_generate_voiceover_retry', '，请点击「生成配音」重试')}</div>`;
    } else if (stale) {
        statusHtml = `<div class="dialogue-audio-note stale">${i18nT('msg_stale_voiceover_hint', '台词/情感已修改，当前播放的是旧配音；点击「生成配音」更新')}</div>`;
    }
    return `${statusHtml}${audioHtml}`;
}

// 生成配音按钮：任务进行中禁用并显示「生成中…」，由轮询更新行后恢复。
function renderGenerateVoiceoverBtn(d) {
    const running = isAudioRunningStatus(d.audioStatus);
    return `<button class="tool-button" data-action="generate-voiceover" data-dialogue-id="${d.id}" ${running ? 'disabled' : ''}>${icon('mic', 14)} ${running ? i18nT('msg_generating_ellipsis', '生成中…') : i18nT('btn_generate_voiceover', '生成配音')}</button>`;
}

function renderDialoguePanel(scene) {
    const rows = (scene.dialogues || []).map(d => {
        const characterOptions = `<option value="">${i18nT('label_narration', '旁白')}</option>` + state.characters.map(c =>
            `<option value="${c.id}" ${d.characterId === c.id ? 'selected' : ''}>${escapeHtml(c.name)}</option>`
        ).join('');
        return `
            <div class="dialogue-row" data-dialogue-row data-dialogue-id="${d.id}">
                <select class="dialogue-character" data-dialogue-field="characterId">${characterOptions}</select>
                <textarea class="dialogue-text" data-dialogue-field="text" placeholder="${i18nT('placeholder_dialogue', '台词')}">${escapeHtml(d.text)}</textarea>
                <div class="dialogue-meta">
                    <label class="meta-field"><span class="meta-field-head">${i18nT('label_voice_speed', '语速')}<span class="field-value" data-field-display="speed">${Number(d.speed ?? 1).toFixed(1)}</span></span><input type="range" min="0.5" max="2" step="0.1" data-dialogue-field="speed" value="${d.speed ?? 1.0}"></label>
                    <label class="meta-field"><span class="meta-field-head">${i18nT('label_voice_volume', '音量')}<span class="field-value" data-field-display="volume">${parseInt(d.volume ?? 100, 10)}</span></span><input type="range" min="0" max="100" step="1" data-dialogue-field="volume" value="${d.volume ?? 100}"></label>
                </div>
                ${renderDialogueAudioBlock(d)}
                <div class="dialogue-actions">
                    ${renderDialogueEmoSummary(d)}
                    ${renderGenerateVoiceoverBtn(d)}
                    <button class="tool-button" data-action="save-dialogue" data-dialogue-id="${d.id}">${icon('success', 14)} ${i18nT('btn_save', '保存')}</button>
                    <button class="tool-button" data-action="delete-dialogue" data-dialogue-id="${d.id}">${icon('delete', 14)}</button>
                </div>
            </div>`;
    }).join('');

    return `
        <div class="tab-panel dialogue-panel">
            ${(scene.dialogues || []).length ? renderDialogueAudioSource(scene) : ''}
            ${rows || `<div class="empty-note">${i18nT('msg_no_dialogues', '还没有对话，点击下方添加。')}</div>
            <button class="panel-button" data-action="add-dialogue">${icon('add', 16)} ${i18nT('btn_add_dialogue', '添加对话')}</button>`}
        </div>`;
}

function renderTabs(scene) {
    if (!scene) {
        // 拆分进行中但进度弹窗被关掉时：给出恢复入口，避免空板死锁
        const splitBusy = Boolean(
            state.generateFromScriptTaskId
            || state.isGeneratingFromScript
        );
        if (splitBusy && !state.showGenerateProgressDialog) {
            return `
                <div class="empty-note storyboard-split-recover">
                    <p>${i18nT('msg_split_in_progress_no_scenes', '剧本拆分进行中，分镜尚未生成。')}</p>
                    <button type="button" class="btn-primary" data-action="reopen-generate-progress">${i18nT('btn_view_split_progress', '查看拆分进度')}</button>
                </div>`;
        }
        const startSplit = canShowStartSplitEntry()
            ? `<button type="button" class="btn-primary" data-action="open-generate-from-script">${i18nT('btn_start_split', '开始拆分')}</button>`
            : '';
        return `
            <div class="empty-note storyboard-start-split">
                <p>${i18nT('msg_empty_storyboard_hint', '暂无分镜。可以从底部添加一个新分镜，或根据本集剧本自动拆分。')}</p>
                ${startSplit}
            </div>`;
    }
    if (state.activeTab === 'dialogue') {
        return renderDialoguePanel(scene);
    }
    return renderScenePanel(scene);
}

function renderLeftSidebar(scene) {
    // 音乐 Tab 已移除（音乐属时间轴功能，本期后置）
    const tabs = [
        ['scene', 'image', i18nT('tab_scene', '画面')],
        ['dialogue', 'mic', i18nT('tab_dialogue', '对话')],
    ].map(([key, iconName, label]) => `
        <button class="tab-btn ${state.activeTab === key ? 'active' : ''}" data-tab="${key}">
            ${icon(iconName, 16)} ${label}
        </button>`).join('');

    // 幕号：来自剧本解析的 group_id（如 grp_001 → 幕01）；手动新增的分镜无 group_id 时不显示
    const actTag = (() => {
        if (!scene || !scene.groupId) return '';
        const numStr = String(scene.groupId).replace(/^grp_?0*/i, '');
        const num = parseInt(numStr, 10);
        if (!Number.isFinite(num) || num <= 0) return '';
        return `<span class="act-tag">${i18nT('label_act', '幕')}${String(num).padStart(2, '0')}</span>`;
    })();

    return `
        <aside class="left-sidebar">
            <div class="sidebar-content">
                <div class="project-info">
                    <div class="project-brand">
                        ${actTag}
                        <div class="brand-icon">${scene ? escapeHtml(scene.title) : i18nT('label_scene_word', '分镜')}</div>
                        <span>${i18nT('label_storyboard_workbench', '分镜工作台')}</span>
                    </div>
                </div>
                <div class="tab-nav">${tabs}</div>
                ${renderTabs(scene)}
                <!-- 画风/构图设置已移至 header 顶部显示（全局共享），编辑通过点击 header 信息或后续 modal 实现 -->
            </div>
            ${renderAiPanel()}
        </aside>`;
}

/**
 * 媒体槽角标文案：
 * - 首尾帧模式：首帧 / 尾帧
 * - 全能参考：图1 / 图2 / …（对齐 marketing_agent 的编号展示）
 */
function videoRoleLabel(role, mode, index = 0) {
    // mode 必须先于 role 判断：参考模式槽位有意保留 first_frame/last_frame 角色
    // （供 @首帧图/@尾帧图 路由），角标仍按编号展示
    if (mode === 'multi_reference') {
        return `${i18nT('label_image_short', '图')}${index + 1}`;
    }
    if (role === 'first_frame') return i18nT('label_first_frame', '首帧');
    if (role === 'last_frame') return i18nT('label_last_frame', '尾帧');
    return `${i18nT('label_image_short', '图')}${index + 1}`;
}

/** 参考生视频（multi_reference）仍处 Beta 期：标识只放在空间充足的入口（拆分弹窗 chip、
 *  模式下拉面板选项）；收起态按钮/静态标签区域狭小，带徽标冗余（截图反馈优化） */
const REF_VIDEO_BETA_TAG = '<span class="beta-tag">Beta</span>';

function renderVideoModeSelector(disabled) {
    // 可选项取「全部视频模型支持模式」的并集，而非当前模式选中模型的能力，
    // 否则首帧模式下永远只剩首尾帧，参考生视频入口无法切换出来
    const modes = getAvailableVideoImageModes();
    const mode = modes.includes(state.videoImageMode) ? state.videoImageMode : (modes[0] || 'first_last_frame');
    const modeLabel = mode === 'multi_reference' ? i18nT('option_multi_reference', '全能参考') : i18nT('option_first_last_frame', '首尾帧');
    const panelOpen = state.showVideoModePanel && !disabled;
    const options = [
        {
            value: 'first_last_frame',
            title: i18nT('option_first_last_frame_mode', '首尾帧模式'),
            desc: i18nT('hint_first_last_frames', '第1张为首帧，第2张可选为尾帧'),
            emoji: '🎬',
        },
        {
            value: 'multi_reference',
            title: i18nT('option_multi_reference', '全能参考'),
            desc: i18nT('hint_multi_reference_mode', '可不生成分镜图，直接用角色/场景/道具参考图生视频；若已有分镜图则一并作为主参考。提示词中 @首帧图 或 @尾帧图 会把已设置的首尾帧放在参考图两端'),
            emoji: '🖼',
            beta: true,
        },
    ].filter(opt => modes.includes(opt.value));

    const panel = panelOpen ? `
        <div class="video-mode-panel" data-video-mode-panel>
            ${options.map(opt => `
                <button type="button" class="video-mode-option ${mode === opt.value ? 'active' : ''}"
                        data-action="set-video-image-mode" data-video-image-mode="${opt.value}" ${disabled ? 'disabled' : ''}>
                    <span class="video-mode-emoji">${opt.emoji}</span>
                    <span class="video-mode-texts">
                        <strong>${escapeHtml(opt.title)}${opt.beta ? REF_VIDEO_BETA_TAG : ''}</strong>
                        <small>${opt.desc}</small>
                    </span>
                    ${mode === opt.value ? '<span class="video-mode-check">✓</span>' : ''}
                </button>
            `).join('')}
        </div>` : '';

    if (options.length <= 1) {
        return `
            <div class="video-mode-dropdown is-static" title="${escapeHtml(options[0]?.desc || '')}">
                <span class="video-mode-static-label">${escapeHtml(modeLabel)}</span>
            </div>`;
    }

    return `
        <div class="video-mode-dropdown">
            <button type="button" class="tool-button video-mode-btn" data-action="toggle-video-mode-panel"
                    ${disabled ? 'disabled' : ''} title="${i18nT('title_video_image_mode', '视频图片模式')}">
                ${icon('video', 14)}
                <span>${escapeHtml(modeLabel)}</span>
            </button>
            ${panel}
        </div>`;
}

function mediaPlusSvg(size = 18) {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>`;
}

function mediaStackRoleText(img, mode, index = 0) {
    return videoRoleLabel(img.role, mode, index);
}

function renderMediaStack(disabled) {
    if (state.chatMode !== 'video') return '';

    const scene = getCurrentScene();
    const mode = state.videoImageMode;
    const items = state.videoMediaItems || [];
    const canAdd = canAddVideoMedia();
    const addTitle = mode === 'first_last_frame'
        ? (videoModelSupportsLastFrame() ? i18nT('btn_upload_first_last', '上传首帧/尾帧') : i18nT('btn_upload_first_frame', '上传首帧'))
        // 空态只保留 + 按钮（与首尾帧模式同宽，避免挤窄提示词输入框），
        // 参考图的自动收集说明收纳到悬浮提示里
        : i18nT('hint_upload_reference_with_assets', '上传参考图；不上传时将使用分镜角色/场景/道具参考图。依次填入首帧、尾帧，之后为参考图');
    const canRestore = scene
        && isRenderableMediaUrl(scene.firstFrameUrl)
        && !items.some(item => item.role === 'first_frame');
    const restoreLabel = mode === 'multi_reference' ? i18nT('btn_use_current_scene_image', '使用当前分镜图') : i18nT('btn_use_current_first_frame', '使用当前首帧');
    const restoreTitle = mode === 'multi_reference'
        ? i18nT('title_restore_scene_image', '将当前分镜图重新带入参考槽')
        : i18nT('title_restore_first_frame', '将当前分镜首帧重新带入首帧位');

    const addBtn = (extraClass = '') => canAdd
        ? `<button type="button" class="media-stack-add ${extraClass}" data-action="add-reference-image"
                ${disabled ? 'disabled' : ''} title="${escapeHtml(addTitle)}">${mediaPlusSvg(extraClass.includes('is-fab') ? 14 : 18)}</button>`
        : '';

    const restoreBtn = canRestore
        ? `<button type="button" class="media-stack-restore" data-action="restore-scene-first-frame" ${disabled ? 'disabled' : ''}
                title="${escapeHtml(restoreTitle)}">${escapeHtml(restoreLabel)}</button>`
        : '';

    if (!items.length) {
        return `
            <div class="media-stack is-empty">
                <div class="media-stack-stage">
                    ${addBtn() || `<div class="media-stack-add" style="opacity:.4;pointer-events:none" title="${i18nT('title_cannot_add_image', '当前模式无法添加图片')}">${mediaPlusSvg()}</div>`}
                </div>
                ${restoreBtn}
                <input type="file" id="reference-file-input" class="reference-file-input" accept="image/*" multiple>
            </div>`;
    }

    const count = items.length;
    const isMulti = count > 1;
    const expanded = Boolean(state.mediaStackExpanded);
    // 叠放视觉最多 3 层；展开/hover 时 DOM 内已有全部卡片（hover 用 CSS，点击用 is-expanded）
    const stackClass = [
        'media-stack',
        isMulti ? 'is-stacked' : 'is-single',
        expanded ? 'is-expanded' : '',
    ].filter(Boolean).join(' ');

    const cards = items.map((img, index) => {
        const isTop = index === items.length - 1;
        // 非展开叠放时只露最后 3 张，更早的卡片隐藏以免层数过多
        const hideInStack = isMulti && !expanded && index < items.length - 3;
        const src = img.uploading
            ? ''
            : escapeHtml(getThumbnailUrl(img.thumbnailUrl || img.url || '', 96));
        const roleText = mediaStackRoleText(img, mode, index);
        const name = escapeHtml(roleText || img.name || '');
        return `
            <div class="media-stack-card ${img.uploading ? 'uploading' : ''} ${isTop ? 'is-top' : ''} ${hideInStack ? 'is-stack-hidden' : ''}"
                 data-video-media-id="${escapeHtml(String(img.id))}" title="${name}">
                ${src ? `<img src="${src}" alt="${name}">` : '<div class="media-stack-placeholder"></div>'}
                ${img.uploading ? `<div class="reference-spinner">${icon('loading', 14)}</div>` : ''}
                <span class="media-stack-role">${escapeHtml(roleText)}</span>
                <button type="button" class="media-stack-remove" data-action="remove-video-media"
                    data-video-media-id="${escapeHtml(String(img.id))}" ${disabled ? 'disabled' : ''} title="${i18nT('title_remove', '移除')}">×</button>
            </div>`;
    }).join('');

    const countBadge = isMulti
        ? `<span class="media-stack-count">${count}</span>`
        : '';

    // 右侧虚线 +：仅 hover / focus / expanded 时显示
    // 注意：toggle 只挂在 thumbs 上，不要挂在整个 stack，否则点 + 会被父级 data-action 抢走并 preventDefault
    const maxCount = getMaxVideoMediaCount();
    const addControl = canAdd ? addBtn('is-hover-add') : '';

    return `
        <div class="${stackClass}">
            <div class="media-stack-stage">
                <div class="media-stack-thumbs" data-action="toggle-media-stack"
                     title="${canAdd ? i18nT('title_add_view_all', '添加图片 / 查看全部') : `${i18nT('video_type_image', '图片')} ${count}/${maxCount}`}">
                    ${cards}
                    ${countBadge}
                </div>
                ${addControl}
            </div>
            ${restoreBtn}
            <input type="file" id="reference-file-input" class="reference-file-input" accept="image/*" multiple>
        </div>`;
}

function renderAiPanel() {
    const modes = [
        ['dialogue', i18nT('chat_mode_dialogue', '对话改图'), i18nT('option_dialogue_desc', '选择对话模型后，可让智能体基于当前画面提示词生成或调整首帧')],
        ['image', i18nT('chat_mode_direct_image', '直填生图'), i18nT('option_direct_image_desc', '直接输入提示词生成首帧图片，不经过智能体润色（零 LLM 消耗）')],
        ['video', i18nT('chat_mode_video', '视频生成'), i18nT('option_video_desc', '基于当前分镜首帧直接生成视频（不走智能体）')],
        ['aivideo', i18nT('chat_mode_ai_video', 'AI生视频'), i18nT('option_ai_video_desc', '由智能体基于当前分镜生成视频（商业版）')],
    ].map(([key, label, title]) => `<option value="${key}" ${state.chatMode === key ? 'selected' : ''} title="${title}">${label}</option>`).join('');

    const agentMessages = renderAgentMessages();
    const currentScene = getCurrentScene();
    const sceneAgentRunning = isSceneAgentRunning(currentScene?.id);
    const disabled = sceneAgentRunning ? 'disabled' : '';
    // 两个视频模式（video 直连 / aivideo 智能体）共享视频槽、视频模式选择器
    const isVideoMode = state.chatMode === 'video' || state.chatMode === 'aivideo';
    // 社区版下 AI生视频（智能体）不可用：文本框禁用并提示商业版特权
    const isCommunity = String(state.editionInfo?.mode || '').toLowerCase() === 'community';
    const isAiVideoLocked = state.chatMode === 'aivideo' && isCommunity;
    const placeholder = isAiVideoLocked
        ? i18nT('placeholder_ai_video_locked', 'AI生视频为商业版特权，请切换到「视频生成」模式')
        : (state.chatMode === 'dialogue'
            ? i18nT('placeholder_dialogue_adjust', '和智能体描述要如何调整当前分镜画面')
            : (state.chatMode === 'image'
                ? i18nT('placeholder_direct_image', '已预填当前分镜画面提示词，可直接编辑后生成（不经过 AI 润色）')
                : (state.chatMode === 'video'
                    ? i18nT('placeholder_video_prompt', '描述视频的运动方式、镜头变化与角色动作（预填当前分镜视频提示词，可直接编辑）')
                    : i18nT('placeholder_ai_video', '和智能体描述要如何生成当前分镜视频'))));

    const isVideo = isVideoMode;
    const isDhScene = isDigitalHumanScene(currentScene);
    // 对口型 + 直连「视频生成」：提示词/模型由服务端规划（默认动作句、固定 MiniMax H3），不渲染提示词文本框
    const isDhDirectVideo = state.chatMode === 'video' && isDhScene;
    // 对口型不展示图生视频的首尾帧/参考图模式切换，固定 MiniMax H3 链路
    const videoModeSelector = isVideo && !isDhScene && !isAiVideoLocked ? renderVideoModeSelector(disabled) : '';
    const dhAudioHint = isVideo && !isAiVideoLocked && isDhScene ? digitalHumanAudioHint(currentScene) : null;
    const dhHint = dhAudioHint
        ? `<div class="ai-dh-hint ${dhAudioHint.cssClass}" title="${escapeHtml(dhAudioHint.title)}">${i18nT('video_type_dh', '对口型')} · MiniMax H3 · ${escapeHtml(dhAudioHint.label)}</div>`
        : '';
    const historyOpen = state.agentChatHistoryOpen !== false;
    const msgCount = (state.agentMessages || []).length;
    // 常态历史收起时提示条数；hover 可展开
    const historyMeta = msgCount
        ? `<span class="ai-chat-header-meta">${msgCount} ${i18nT('label_messages_count', '条消息')}</span>`
        : '';
    const mediaStack = isVideo && !isDhScene && !isAiVideoLocked
        ? renderMediaStack(disabled)
        : `<input type="file" id="reference-file-input" class="reference-file-input" accept="image/*" multiple hidden>`;
    const fontSizes = getAgentChatFontSizes();
    const fontDownDisabled = fontSizes.step <= AGENT_CHAT_FONT_STEP_MIN ? 'disabled' : '';
    const fontUpDisabled = fontSizes.step >= AGENT_CHAT_FONT_STEP_MAX ? 'disabled' : '';
    const fontControls = `
        <div class="ai-chat-font-controls" title="${i18nT('title_chat_font_size', '调节助手区正文字号')}">
            <button type="button" class="ai-chat-font-btn" data-action="agent-chat-font-down"
                ${fontDownDisabled} title="${i18nT('title_font_down', '缩小字体 (A−)')}" aria-label="${i18nT('aria_font_down', '缩小字体')}">A−</button>
            <button type="button" class="ai-chat-font-btn" data-action="agent-chat-font-up"
                ${fontUpDisabled} title="${i18nT('title_font_up', '放大字体 (A+)')}" aria-label="${i18nT('aria_font_up', '放大字体')}">A+</button>
        </div>`;
    // 固定展开：点击「展开」后 pin，避免 rerender 丢失 hover；鼠标离开后由 events 清 pin
    const logPinned = Boolean(state.agentChatLogPinned) || sceneAgentRunning;
    const sectionClass = [
        'ai-chat-section',
        historyOpen ? '' : 'is-history-collapsed',
        sceneAgentRunning ? 'is-agent-running' : '',
        logPinned ? 'is-chat-log-pinned' : '',
    ].filter(Boolean).join(' ');
    // AI生视频锁定时，文本框与发送按钮均禁用
    const effectiveDisabled = disabled || (isAiVideoLocked ? 'disabled' : '');
    const sendDisabled = disabled || (isAiVideoLocked ? 'disabled' : '');

    return `
        <section class="${sectionClass}" style="--agent-chat-font-size:${fontSizes.bodyPx}px;--agent-chat-label-size:${fontSizes.labelPx}px;">
            <div class="ai-chat-dock">
                ${agentMessages}
                <div class="ai-chat-header">
                    <button type="button" class="ai-chat-header-toggle" data-action="toggle-agent-chat-history"
                        title="${historyOpen ? i18nT('title_collapse_history', '折叠对话历史（收起后悬停也不展开）') : i18nT('title_expand_history', '展开对话历史')}">
                        <span class="ai-chat-header-chevron">${icon('chevronDown', 14)}</span>
                        ${icon('send', 16)} ${i18nT('label_scene_agent', '分镜助手')}
                    </button>
                    ${fontControls}
                    ${historyMeta}
                </div>
                <div class="chat-composer">
                    ${dhHint}
                    <div class="chat-textarea-row">
                        ${mediaStack}
                        ${isDhDirectVideo ? '' : `<div class="chat-textarea-wrap"><div class="chat-textarea-mirror" data-chat-textarea-mirror aria-hidden="true"></div><textarea id="chat-textarea" class="chat-textarea" placeholder="${isDhScene && isVideo && !isAiVideoLocked ? i18nT('placeholder_dh_video', '描述对口型表演/镜头（台词以配音为准，需先生成配音）') : placeholder}" ${effectiveDisabled}>${escapeHtml(state.inputMessage)}</textarea></div>`}
                    </div>
                    <div class="chat-toolbar">
                        <button class="tool-button" data-action="open-model-config" title="${i18nT('title_model_config_detail', '模型配置（对话模型按供应商分组，图片/视频模型按当前助手模式）')}">${icon('settings', 14)}</button>
                        <select id="chat-mode-select" class="chat-mode-select">${modes}</select>
                        ${videoModeSelector}
                        <button class="tool-button" data-action="mention">@</button>
                        <button class="chat-send-btn" data-action="send-ai" title="${isDhDirectVideo ? i18nT('title_dh_direct_video_send', '生成数字人对口型视频（台词/口型以配音为准）') : i18nT('btn_send', '发送')}" ${sendDisabled}>${icon('send', 16)}</button>
                    </div>
                    ${renderPowerSpendHint()}
                </div>
            </div>
        </section>`;
}

/**
 * 左下角算力提示行：
 * - 提交成功后显示实际消耗（recordPowerSpend 写入 lastPowerSpend）
 * - 提交前常驻显示预估（estimateScenePower；视频经后端估价接口，未返回时短暂显示「预估中」）
 */
function renderPowerSpendHint() {
    const spend = state.lastPowerSpend || estimateScenePower();
    if (!spend) {
        if (!state.lastPowerSpend && (state.chatMode === 'video' || state.chatMode === 'aivideo')) {
            return `<div class="chat-power-spend" style="flex:0 0 auto;font-size:11px;color:var(--text-secondary);line-height:1.4;margin-top:4px;"><span class="power-icon">⚡</span> ${i18nT('status_estimating_power', '正在预估消耗…')}</div>`;
        }
        return '';
    }
    const isActual = state.lastPowerSpend != null;
    return `<div class="chat-power-spend" style="flex:0 0 auto;font-size:11px;color:var(--text-secondary);line-height:1.4;margin-top:4px;"><span class="power-icon">⚡</span> ${isActual ? `${i18nT('label_this_time', '本次')}${spend.label || i18nT('label_generate', '生成')}${i18nT('msg_power_cost', '消耗')} ${spend.power} ${i18nT('computing_power_label', '算力')}` : `${i18nT('label_estimated_prefix', '预计')}${spend.label || i18nT('label_generate', '生成')}${i18nT('msg_power_cost', '消耗')} ${spend.power} ${i18nT('computing_power_label', '算力')}`}</div>`;
}

function agentMessageKey(message, index) {
    return String(message.id || message.message_id || `${message.role || 'msg'}-${index}-${(message.content || message.status || '').slice(0, 24)}`);
}

function renderAgentMessages() {
    if (!state.agentMessages.length) {
        return '';
    }
    const expandedMap = state.expandedAgentMessageIds || {};
    const rows = state.agentMessages.slice(-8).map((message, index) => {
        const role = message.role || 'assistant';
        const label = role === 'user' ? i18nT('label_you', '你') : (role === 'status' ? i18nT('label_status', '状态') : i18nT('label_agent', '智能体'));
        // 纯文本面板：markdown 图片语法（资产库 @引用 提交时还原产生）折叠为
        // 「[图片:名]」占位，避免整段 URL 原文刷屏（历史回放与长消息均受益）
        const full = String(message.content || message.status || '')
            .replace(/!\[([^\]]*)\]\([^)\s]+\)/g, (_m, alt) => `[图片${alt ? ':' + alt : ''}]`);
        const key = agentMessageKey(message, index);
        const limit = role === 'status' ? 160 : 280;
        const isExpanded = Boolean(expandedMap[key]);
        const needsTruncate = full.length > limit;
        const shown = needsTruncate && !isExpanded ? `${full.slice(0, limit)}…` : full;
        const expandBtn = needsTruncate
            ? `<button type="button" class="agent-chat-expand" data-action="toggle-agent-message-expand" data-message-key="${escapeHtml(key)}">${isExpanded ? i18nT('btn_collapse', '收起') : i18nT('btn_expand', '展开')}</button>`
            : '';
        return `
            <div class="agent-chat-message ${escapeHtml(role)}" data-message-key="${escapeHtml(key)}">
                <span>${label}</span>
                <p>${escapeHtml(shown)}</p>
                ${expandBtn}
            </div>`;
    }).join('');
    const running = isSceneAgentRunning(state.currentSceneId)
        ? `<div class="agent-chat-running">${i18nT('msg_processing_scene', '正在处理当前分镜...')}</div>`
        : '';
    return `<div class="agent-chat-log">${rows}${running}</div>`;
}

function renderCenter(scene) {
    if (state.viewMode === 'grid') return renderStoryboardGrid();
    const ratio = state.workflowRatio || '16:9';
    const previewRes = normalizePreviewResolution(state.previewResolution);
    const canvas = resolveLogicalCanvas(ratio, previewRes);
    return `
        <main class="center-panel">
            <section class="preview-wrapper"
                data-ratio="${escapeHtml(ratio)}"
                data-preview-resolution="${escapeHtml(previewRes)}"
                style="--logical-w:${canvas.width};--logical-h:${canvas.height};--preview-ar:${canvas.width} / ${canvas.height};">
                <div class="preview-stage">
                    ${mediaFrame(scene)}
                    ${previewSubtitleHtml()}
                </div>
                <div class="preview-caption">
                    <strong>${escapeHtml(scene ? scene.title : i18nT('status_no_scene_selected', '未选择分镜'))}</strong>
                    <span>${scene ? scene.durationLabel : '00:00'}</span>
                </div>
            </section>
            ${renderTimeline()}
        </main>`;
}

function renderInsertSceneSlot(prevScene, nextScene, mode) {
    if (!prevScene || !nextScene) return '';
    const prevId = prevScene.id;
    const nextId = nextScene.id;
    const className = mode === 'grid' ? 'grid-insert-slot' : 'scene-timeline-insert-slot';
    // 智能插入进行中：按钮转为加载态（旋转圈），配合 in-flight 守卫防止用户连点
    if (state.isSmartInserting) {
        return `
        <button
            class="${className} inserting"
            disabled
            title="${i18nT('title_ai_inserting', 'AI 正在生成新分镜…')}"
            aria-label="${i18nT('aria_ai_inserting', 'AI 正在生成新分镜')}"
        ><span class="insert-spinner"></span></button>`;
    }
    const label = i18nT('btn_insert_scene_here', '在此处添加分镜');
    return `
        <button
            class="${className}"
            data-action="insert-scene"
            data-prev-id="${prevId}"
            data-next-id="${nextId}"
            title="${label}"
            aria-label="${label}"
        >${icon('add', 16)}</button>`;
}

export function renderStoryboardGrid() {
    return `
        <main class="center-panel">
            ${renderAutoCompleteHeader(i18nT('title_storyboard_overview', '故事板总览'), renderGridHeaderActions())}
            <div class="storyboard-grid" data-scenes-sig="${escapeHtml(scenesStructureSig())}">${renderGridInner()}</div>
        </main>`;
}

function renderGridHeaderActions() {
    const batchButton = isBatchSelectionActive()
        ? ''
        : `<button class="btn-ghost" data-action="enter-batch-selection">${icon('success', 16)} ${i18nT('btn_batch_actions', '批量操作')}</button>`;
    const timelineDisabled = state.batchSelection?.submittingAction ? 'disabled' : '';
    return `${batchButton}<button class="btn-ghost" data-action="toggle-view" ${timelineDisabled}>${icon('list', 16)} ${i18nT('label_timeline', '时间轴')}</button>`;
}

/** 时间轴 list 内部 HTML（playhead + 分镜条 + 添加），供结构 patch 复用 */
function renderTimelineListInner() {
    const scenes = state.scenes.map((scene, index) => {
        const nextScene = state.scenes[index + 1];
        return `
            <div class="scene-timeline-item" data-scene-item="${scene.id}">
                <button class="scene-timeline-thumb ${state.currentSceneId === scene.id ? 'active' : ''}" data-scene="${scene.id}">
                    ${renderTimelineThumbInner(scene)}
                </button>
                ${shotConformityTimelineBadgeHtml(scene)}
                <div class="scene-timeline-actions">
                    <button data-action="duplicate-scene" data-id="${scene.id}" title="${i18nT('btn_duplicate', '复制')}"${state.duplicatingSceneId === scene.id ? ' disabled' : ''}>${icon('copy', 14)}</button>
                    <button data-action="delete-scene" data-id="${scene.id}" title="${i18nT('btn_delete', '删除')}">${icon('delete', 14)}</button>
                </div>
            </div>
            ${nextScene ? renderInsertSceneSlot(scene, nextScene, 'timeline') : ''}`;
    }).join('');
    return `
        <div class="scene-timeline-playhead" aria-hidden="true" title="${i18nT('title_playhead', '播放位置')}" ${state.scenes.length ? '' : 'hidden'}></div>
        ${scenes}<button class="add-scene-btn" data-action="add-scene">${icon('add', 22)}</button>`;
}

/** Grid 内容区 HTML（卡片 + 添加） */
function renderGridInner() {
    const cards = state.scenes.map((scene, index) => {
        const nextScene = state.scenes[index + 1];
        return renderStoryboardCardCell(scene, nextScene);
    }).join('');
    const addButton = isBatchSelectionActive()
        ? ''
        : `<button class="add-board-card" data-action="add-scene">${icon('add', 24)} ${i18nT('btn_add_scene', '添加分镜')}</button>`;
    // 故事板级「3D 生成中 n/m」（异步 3D 管线进度，spatial_3d_status.js 维护）
    const progress = spatial3dProgressHtml();
    return `${progress}${cards}${addButton}`;
}

function scenesStructureSig() {
    return (state.scenes || []).map(s => s.id).join(',');
}

/**
 * 缩略图中会展示首帧、时长和视频类型角标；任一字段变化都必须触发重绘。
 * 特别是 digital_human 切回 video 时，需移除时间轴中的“对口型”角标。
 */
function sceneThumbMediaSig(scene) {
    const firstFrameUrl = scene?.firstFrameUrl || '';
    const firstFrameStatus = getFirstFrameDisplayStatus(scene);
    const videoType = String(scene?.videoType || scene?.video_type || 'video').toLowerCase();
    return `${firstFrameUrl}|${firstFrameStatus}|${scene?.durationLabel || ''}|${videoType}`;
}

/** 字幕设置小面板（预览控制条上）：显示方式 + 左右边距 */
function renderSubtitleSettingsPanel() {
    const pct = Math.round((Number(state.subtitleSideMarginRatio) || 0) * 100);
    const smart = state.subtitleMode !== 'block';
    return `
        <div class="subtitle-settings-panel" role="dialog" aria-label="${i18nT('title_subtitle_settings', '字幕设置')}">
            <div class="ss-row">
                <span class="ss-label">${i18nT('label_display_mode', '显示方式')}</span>
                <label class="ss-radio"><input type="radio" name="subtitle-mode" value="smart" data-action="subtitle-mode" ${smart ? 'checked' : ''}>${i18nT('option_per_line', '逐句')}<span class="ss-badge ss-badge-free">${i18nT('badge_free', '限免')}</span></label>
                <label class="ss-radio disabled" title="${i18nT('title_block_mode_disabled', '整段模式展示效果不佳，暂不可用')}"><input type="radio" name="subtitle-mode" value="block" data-action="subtitle-mode" disabled ${smart ? '' : 'checked'}>${i18nT('option_block', '整段')}<span class="ss-badge ss-badge-off">${i18nT('status_unavailable', '暂不可用')}</span></label>
            </div>
            <div class="ss-row">
                <span class="ss-label">${i18nT('label_side_margins', '左右边距')}</span>
                <input type="range" min="0" max="18" step="1" value="${pct}" data-subtitle-margin aria-label="${i18nT('aria_subtitle_margin', '字幕左右边距')}">
                <span class="ss-value" data-subtitle-margin-value>${pct}%</span>
            </div>
            <div class="ss-hint">${i18nT('hint_subtitle_settings', '逐句：按配音语音时间轴逐句显示。边距即导出视频里字幕距画面两侧的留白，可在预览中直观查看。')}</div>
        </div>`;
}

/** 控制条上的字幕设置区：齿轮按钮 + 可开合小面板（timelineChrome 局部刷新的最小单元） */
function renderSubtitleSettingsHtml() {
    return `
        <div class="subtitle-settings">
            <button class="subtitle-settings-btn${state.showSubtitleSettings ? ' active' : ''}" data-action="toggle-subtitle-settings" title="${i18nT('title_subtitle_settings', '字幕设置')}" aria-label="${i18nT('title_subtitle_settings', '字幕设置')}">${icon('settings', 15)}</button>
            ${state.showSubtitleSettings ? renderSubtitleSettingsPanel() : ''}
        </div>`;
}

export function renderTimeline() {
    return `
        <section class="timeline-controls">
            <div class="timeline-progress-row">
                <button class="play-btn" data-action="toggle-play" aria-label="${state.isPlaying ? i18nT('btn_pause', '暂停') : i18nT('btn_play', '播放')}">${icon(state.isPlaying ? 'pause' : 'play', 18)}</button>
                <span class="timeline-time">${formatDuration(state.currentTime)} / ${formatDuration(getTotalDuration())}</span>
                <label class="subtitle-toggle"><input type="checkbox" data-action="toggle-subtitle" ${state.subtitleEnabled ? 'checked' : ''}> ${i18nT('label_subtitle', '字幕')}</label>
                ${renderSubtitleSettingsHtml()}
                <button class="timeline-view-toggle" data-action="toggle-view">${icon('grid', 16)}</button>
            </div>
            <div class="scene-timeline">
                ${renderAutoCompleteHeader(i18nT('title_scene_sequence', '分镜序列'))}
                <div class="scene-timeline-list" data-ratio="${escapeHtml(state.workflowRatio || '16:9')}" data-scenes-sig="${escapeHtml(scenesStructureSig())}">
                    ${renderTimelineListInner()}
                </div>
            </div>
        </section>`;
}

/** 单条可渲染媒体 URL（排除逗号拼接的多参考图输入） */
function isRenderableCandidateUrl(url) {
    if (url == null) return false;
    const value = String(url).trim();
    if (!value) return false;
    if (value.includes(',')) return false;
    return true;
}

function isCandidateTaskFailed(status) {
    return status === -1 || status === 'failed';
}

function isCandidateTaskRunning(status) {
    // ai_tools: 0=PENDING, 1=PROCESSING, 3=SYNC_QUEUED, 4=WAITING_PARAM_PREPARE,
    // 5=WAITING_BEFORE_FINISH, 6=DOWNLOADING。排队态也要出生成占位，视频卡上才能取消。
    return status === 0 || status === 1 || status === 3 || status === 4 || status === 5 || status === 6
        || status === '0' || status === '1' || status === '3' || status === '4' || status === '5' || status === '6'
        || status === 'pending' || status === 'running'
        || status === 'queued' || status === 'processing'
        || status === 'downloading';
}

function isCandidateTaskCancelled(status) {
    return status === -2 || status === '-2' || status === 'cancelled' || status === 'CANCELLED';
}

function isCandidateTaskCompleted(status) {
    return status === 2 || status === '2' || status === 'completed' || status === 'success' || status === 'SUCCESS';
}

function sceneTaskCancelPhase(aiToolId) {
    const key = aiToolId == null || aiToolId === '' ? '' : String(aiToolId);
    if (!key) return '';
    return state.sceneTaskCancelByToolId?.[key] || '';
}

/** 图片/视频生成占位都可取消（同一排队取消接口）。失败、已完成、已取消、取消中不出按钮。 */
function isCandidateTaskCancellable(kind, status, aiToolId) {
    if (kind !== 'video' && kind !== 'image') return false;
    if (aiToolId == null || aiToolId === '') return false;
    const phase = sceneTaskCancelPhase(aiToolId);
    if (phase === 'cancelled' || phase === 'cancelling' || phase === 'busy') return false;
    if (isCandidateTaskFailed(status) || isCandidateTaskCancelled(status) || isCandidateTaskCompleted(status)) return false;
    return true;
}

function renderCandidateCancelButton(aiToolId) {
    const key = String(aiToolId);
    const phase = sceneTaskCancelPhase(key);
    const busy = phase === 'busy' || phase === 'cancelling';
    const label = busy
        ? i18nT('status_task_cancelling', '取消中')
        : i18nT('btn_cancel', '取消');
    const title = i18nT('ai_task_cancel_queue_title', '任务仍在排队（尚未提交上游）时可取消，取消后自动退还算力');
    return `<button type="button" class="candidate-task-cancel${busy ? ' is-busy' : ''}"
            data-action="cancel-scene-task" data-ai-tool-id="${escapeHtml(key)}"
            title="${escapeHtml(title)}" aria-label="${escapeHtml(label)}"
            ${busy ? 'disabled aria-busy="true"' : ''}>${escapeHtml(label)}</button>`;
}

function renderCandidateTimelineButton(aiToolId, extraClass = '') {
    // 关联生成任务的时间轴入口（window.AiToolTimeline 弹窗，click 委托在 ai_tool_timeline.js）。
    // 与删除（右上）/播放（居中）角标统一为 20px 圆形图标按钮并固定左上：右栏是 ~104px 窄条、
    // 候选卡仅约 84×47px，文字 pill 放底部会与居中播放徽标重叠。
    if (!aiToolId) return '';
    return `<button type="button" class="ai-task-timeline-btn candidate-timeline-icon${extraClass ? ' ' + extraClass : ''}"
            data-task-ids="${escapeHtml(String(aiToolId))}" title="${i18nT('title_view_task_timeline', '查看生成状态时间轴')}" aria-label="${i18nT('title_view_task_timeline', '查看生成状态时间轴')}">${icon('timeline', 11)}</button>`;
}

function renderCandidatePlaceholder(status, kind = 'image', error, aiToolId) {
    if (isCandidateTaskFailed(status)) {
        // 内容违规变体：文案更醒目，hover 展示友好原因（web/js/content_violation.js）
        const cv = typeof window !== 'undefined' ? window.ContentViolation : null;
        const isViolation = !!(cv && cv.isViolation && error && cv.isViolation(error));
        const label = isViolation ? i18nT('msg_failed_content_violation', '生成失败：内容违规') : i18nT('msg_generate_failed', '生成失败');
        const title = isViolation ? (cv.describe(error) || i18nT('msg_content_violation_retry', '内容审核未通过：请检查提示词和参考图后重试')) : '';
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
        return `<div class="candidate-placeholder candidate-failed"${titleAttr}>
            ${icon('error', 16)}
            <span>${label}</span>
            ${renderCandidateTimelineButton(aiToolId)}
        </div>`;
    }
    const cancelPhase = sceneTaskCancelPhase(aiToolId);
    const cancelled = isCandidateTaskCancelled(status) || cancelPhase === 'cancelled';
    if (cancelled) {
        const label = i18nT('status_task_cancelled', '已取消');
        return `<div class="candidate-placeholder candidate-cancelled">
            ${icon('close', 16)}
            <span>${label}</span>
            ${renderCandidateTimelineButton(aiToolId)}
        </div>`;
    }
    // 无合法 URL：生成中 / 排队中 / 绑定后等待首轮轮询
    const cancelling = cancelPhase === 'busy' || cancelPhase === 'cancelling';
    const label = cancelling
        ? i18nT('status_task_cancelling', '取消中')
        : (kind === 'video' ? i18nT('status_video_generating', '视频生成中') : i18nT('status_generating', '生成中'));
    const cancelButton = isCandidateTaskCancellable(kind, status, aiToolId)
        ? renderCandidateCancelButton(aiToolId)
        : '';
    return `<div class="candidate-placeholder candidate-loading${cancelling ? ' is-cancelling' : ''}">
        ${icon('loading', 18)}
        <span>${label}</span>
        ${cancelButton}
        ${renderCandidateTimelineButton(aiToolId)}
    </div>`;
}

function getCandidateVideoThumbnailUrl(url) {
    const value = String(url || '').trim();
    if (!value) return '';
    // 媒体时间片段只影响浏览器预览，不会发送到服务端；取 0.1 秒可避开部分视频的空首帧。
    return `${value.split('#')[0]}#t=0.1`;
}

function renderCandidateMedia(item, kind = 'image') {
    const url = isRenderableCandidateUrl(item?.url) ? String(item.url).trim() : '';
    if (url) {
        if (kind === 'video') {
            // 仅展示缩略帧 + 播放标识，不内嵌可操作播放器（避免候选区看不清、误操作）
            // poster 只能使用该视频自身的封面，绝不能回退到分镜首帧，否则会展示成另一张图。
            const poster = isRenderableCandidateUrl(item?.posterUrl)
                ? String(item.posterUrl).trim()
                : '';
            const posterAttr = poster ? ` poster="${escapeHtml(poster)}"` : '';
            const thumbnailUrl = getCandidateVideoThumbnailUrl(url);
            return `
                <div class="candidate-video-thumb">
                    <video src="${escapeHtml(thumbnailUrl)}"${posterAttr} muted playsinline preload="metadata" tabindex="-1" aria-hidden="true"></video>
                    <button type="button" class="candidate-video-badge" data-candidate-play aria-label="${i18nT('aria_play_candidate_video', '播放此候选视频')}">${icon('play', 10)}</button>
                </div>`;
        }
        return `<img src="${escapeHtml(url)}" alt="${escapeHtml(item.label || i18nT('label_scene_image', '分镜图'))}">`;
    }
    return renderCandidatePlaceholder(item?.status, kind, item?.error, item?.aiToolId);
}

function renderCandidateUploadControl(scene, assetType) {
    const isVideo = assetType === 'video';
    const uploadState = state.candidateUploadsBySceneId?.[scene?.id]?.[assetType];
    const uploading = Boolean(uploadState?.uploading);
    const label = isVideo ? i18nT('btn_upload_video', '上传视频') : i18nT('btn_upload_scene_image', '上传分镜图');
    const accept = isVideo ? 'video/mp4,video/webm,.mp4,.webm' : 'image/jpeg,image/png,image/gif,image/webp,.jfif';
    return `
        <button type="button" class="candidate-upload-button${uploading ? ' is-uploading' : ''}"
                data-action="upload-scene-candidate" data-candidate-upload-type="${assetType}"
                ${uploading ? 'disabled aria-busy="true"' : ''}>
            ${icon(uploading ? 'loading' : 'add', 14)}
            <span>${uploading ? i18nT('status_uploading', '上传中') : label}</span>
        </button>
        <input type="file" class="candidate-upload-input" data-candidate-upload-input="${assetType}"
               data-scene-id="${escapeHtml(scene?.id)}" accept="${accept}">
    `;
}

function renderCandidateDeleteButton(scene, item, assetType) {
    const assetId = Number(item?.id);
    if (!Number.isFinite(assetId) || assetId <= 0) return '';
    const deleting = Boolean(state.candidateDeletesBySceneId?.[scene?.id]?.[assetId]);
    const mediaLabel = assetType === 'video' ? i18nT('label_video_candidate', '视频候选') : i18nT('label_scene_image_candidate', '分镜图候选');
    return `
        <button type="button" class="candidate-delete-button${deleting ? ' is-deleting' : ''}"
                data-action="delete-scene-candidate" data-candidate-delete-id="${assetId}"
                data-candidate-delete-type="${assetType}" title="${i18nT('btn_delete', '删除')}${mediaLabel}"
                aria-label="${i18nT('btn_delete', '删除')}${mediaLabel}" ${deleting ? 'disabled aria-busy="true"' : ''}>
            ${icon(deleting ? 'loading' : 'delete', 11)}
        </button>`;
}

export function renderRightSidebar(scene) {
    const candidates = state.sceneCandidates?.[scene?.id] || {};
    const imageCandidates = candidates.images || [];
    const videoCandidates = candidates.videos || [];

    // 回退：若尚未加载候选列表，用当前选中的 URL 展示
    const fallbackImages = [];
    if (isRenderableCandidateUrl(scene?.firstFrameUrl)) {
        fallbackImages.push({ id: 'ff', url: scene.firstFrameUrl, status: null });
    }
    if (isRenderableCandidateUrl(scene?.lastFrameUrl)) {
        fallbackImages.push({ id: 'lf', url: scene.lastFrameUrl, status: null });
    }
    // 有候选列表时用列表；若列表为空但任务在跑，用空候选 + loading 不回退到坏 URL
    const displayImages = imageCandidates.length ? imageCandidates : fallbackImages;

    const fallbackVideos = [];
    if (isRenderableCandidateUrl(scene?.videoUrl)) {
        fallbackVideos.push({ id: 'vd', url: scene.videoUrl, status: null });
    }
    const displayVideos = videoCandidates.length ? videoCandidates : fallbackVideos;

    // 无候选资产时，若当前分镜首帧任务仍在跑，显示一个 loading 占位
    const imageRunning = isCandidateTaskRunning(scene?.taskStatus?.first_frame);
    const videoRunning = isCandidateTaskRunning(scene?.taskStatus?.video);

    const imageGrid = displayImages.length
        ? `<div class="candidate-grid">${displayImages.map(img => `
            <div class="candidate-thumb ${img.selected ? 'selected' : ''}${!isRenderableCandidateUrl(img.url) ? ' is-loading' : ''}${state.candidateDeletesBySceneId?.[scene?.id]?.[img.id] ? ' is-deleting' : ''}" data-candidate-id="${img.id}" data-candidate-type="image">
                ${renderCandidateMedia(img, 'image')}
                ${renderCandidateDeleteButton(scene, img, 'first_frame')}
                ${isRenderableCandidateUrl(img.url) ? renderCandidateTimelineButton(img.aiToolId, 'candidate-status-button') : ''}
                ${img.label ? `<span class="candidate-label">${escapeHtml(img.label)}</span>` : ''}
            </div>`).join('')}</div>`
        : (imageRunning
            ? `<div class="candidate-grid"><div class="candidate-thumb is-loading">${renderCandidatePlaceholder(scene?.taskStatus?.first_frame, 'image', scene?.firstFrameError, scene?.taskStatus?.first_frame_ai_tool_id)}</div></div>`
            : `<div class="candidate-empty">${i18nT('msg_no_image_candidates', '暂无分镜图候选')}</div>`);

    const videoGrid = displayVideos.length
        ? `<div class="candidate-grid candidate-video-grid">${displayVideos.map(vid => `
            <div class="candidate-thumb candidate-video-thumb-wrap ${vid.selected ? 'selected' : ''}${!isRenderableCandidateUrl(vid.url) ? ' is-loading' : ''}${state.candidateDeletesBySceneId?.[scene?.id]?.[vid.id] ? ' is-deleting' : ''}"
                 data-candidate-id="${vid.id}" data-candidate-type="video" title="${i18nT('title_select_video', '点击选中该视频')}">
                ${renderCandidateMedia(vid, 'video')}
                ${renderCandidateDeleteButton(scene, vid, 'video')}
                ${isRenderableCandidateUrl(vid.url) ? renderCandidateTimelineButton(vid.aiToolId, 'candidate-status-button') : ''}
                ${vid.label ? `<span class="candidate-label">${escapeHtml(vid.label)}</span>` : ''}
            </div>`).join('')}</div>`
        : (videoRunning
            ? `<div class="candidate-grid candidate-video-grid"><div class="candidate-thumb is-loading">${renderCandidatePlaceholder(scene?.taskStatus?.video, 'video', scene?.videoError, scene?.taskStatus?.video_ai_tool_id)}</div></div>`
            : `<div class="candidate-empty">${i18nT('msg_no_video_candidates', '暂无视频候选')}</div>`);

    return `
        <aside class="right-sidebar">
            <div class="candidate-section">
                <span class="section-title">${i18nT('label_scene_image_candidate', '分镜图候选')}</span>
                ${imageGrid}
                ${renderCandidateUploadControl(scene, 'first_frame')}
            </div>
            <div class="candidate-section">
                <span class="section-title">${i18nT('label_video_candidate', '视频候选')}</span>
                ${videoGrid}
                ${renderCandidateUploadControl(scene, 'video')}
            </div>
        </aside>`;
}

function renderPowerLogsDialog() {
    if (!state.showPowerLogsModal) return '';
    return `
        <div class="modal-overlay power-logs-overlay" data-modal="power-logs">
            <div class="power-logs-dialog" role="dialog" aria-label="${i18nT('title_power_logs', '算力日志')}">
                <header class="power-modal-header">
                    <h2 class="power-modal-title">⚡ ${i18nT('title_power_logs', '算力日志')}</h2>
                    <div class="power-modal-actions">
                        <button type="button" class="btn-primary power-recharge-btn" data-action="open-recharge">${i18nT('btn_recharge', '算力充值')}</button>
                        <button type="button" class="power-modal-close" data-action="close-power-logs" title="${i18nT('btn_close', '关闭')}">${icon('close', 18)}</button>
                    </div>
                </header>
                <div class="power-logs-body">
                    <iframe class="power-logs-iframe" src="/computing_power_logs.html" title="${i18nT('title_power_logs', '算力日志')}"></iframe>
                </div>
            </div>
        </div>`;
}

function renderRechargeDialog() {
    if (!state.showRechargeModal) return '';
    const status = state.rechargeState || 'loading';
    let body = '';

    if (status === 'loading') {
        body = `
            <div class="recharge-center">
                <div class="loading-spinner"></div>
                <p class="recharge-hint">${i18nT('msg_loading_packages', '加载套餐中...')}</p>
            </div>`;
    } else if (status === 'packages') {
        const packages = state.rechargePackages || [];
        if (packages.length === 0) {
            body = `<div class="recharge-center"><p class="recharge-hint">${i18nT('msg_no_packages', '暂无可用套餐')}</p></div>`;
        } else {
            body = `<div class="package-list">${packages.map((pkg) => {
                // 优先展示扣邀请佣金后的实际到账算力（与 index.html / 后端 settle 口径一致）
                const power = Number(pkg.granted_computing_power ?? pkg.computing_power) || 0;
                const price = Number(pkg.price) || 0;
                const unit = power > 0 ? (price / power * 100).toFixed(2) : '--';
                return `
                    <button type="button" class="package-item"
                        data-action="select-recharge-package"
                        data-package-id="${escapeHtml(String(pkg.package_id))}"
                        data-package-desc="${escapeHtml(pkg.description || '')}"
                        data-package-power="${escapeHtml(String(power))}"
                        data-package-price="${escapeHtml(String(price))}">
                        <div class="package-item-main">
                            <div class="package-item-desc">${escapeHtml(pkg.description || i18nT('label_power_package', '算力套餐'))}</div>
                            <div class="package-item-power">${power} ${i18nT('computing_power_label', '算力')}</div>
                        </div>
                        <div class="package-item-price-wrap">
                            <div class="package-item-price">¥${price}</div>
                            <div class="package-item-unit">${unit}${i18nT('label_yuan_per_100_credits', '元/百算力')}</div>
                        </div>
                    </button>`;
            }).join('')}</div>`;
        }
    } else if (status === 'qrcode') {
        const pkg = state.selectedRechargePackage || {};
        const qr = state.rechargeQrCodeUrl || '';
        const grantedPower = Number(pkg.granted_computing_power ?? pkg.computing_power) || 0;
        body = `
            <div class="recharge-center">
                <div class="recharge-pkg-title">${escapeHtml(pkg.description || i18nT('label_power_package', '算力套餐'))}</div>
                <div class="recharge-hint">${grantedPower} ${i18nT('computing_power_label', '算力')} - ¥${Number(pkg.price) || 0}</div>
                <div class="recharge-qr-wrap">
                    ${qr
                        ? `<div class="recharge-qr-box"><img src="${escapeHtml(qr)}" alt="${i18nT('alt_wechat_qr', '微信支付二维码')}" width="200" height="200" /></div>`
                        : `<div class="loading-spinner"></div><p class="recharge-hint">${i18nT('msg_generating_qrcode', '正在生成支付二维码...')}</p>`}
                </div>
                ${qr ? `
                    <div class="recharge-pay-tip">
                        ${i18nT('hint_wechat_pay_scan', '请打开微信「扫一扫」完成支付')}<br/>
                        ${i18nT('hint_wechat_pay_wait', '如果已支付，请稍等片刻系统会自动到账')}
                    </div>` : ''}
                <button type="button" class="btn-ghost" data-action="back-to-recharge-packages">${i18nT('btn_back_to_packages', '返回选择套餐')}</button>
            </div>`;
    } else if (status === 'error') {
        body = `
            <div class="recharge-center">
                <p class="recharge-error">${escapeHtml(state.rechargeError || i18nT('msg_load_failed_retry', '加载失败，请重试'))}</p>
                <button type="button" class="btn-ghost" data-action="retry-recharge-packages">${i18nT('btn_back_to_packages', '返回选择套餐')}</button>
            </div>`;
    }

    return `
        <div class="modal-overlay recharge-overlay" data-modal="recharge">
            <div class="recharge-dialog" role="dialog" aria-label="${i18nT('btn_recharge', '算力充值')}">
                <header class="power-modal-header">
                    <h2 class="power-modal-title">⚡ ${i18nT('btn_recharge', '算力充值')}</h2>
                    <button type="button" class="power-modal-close" data-action="close-recharge" title="${i18nT('btn_close', '关闭')}">${icon('close', 18)}</button>
                </header>
                <div class="recharge-body">${body}</div>
            </div>
        </div>`;
}

function renderLlmOptionsHtml(models, selected, isSelectedFn, scene) {
    const catalogApi = window.ModelCatalog;
    const collapsed = catalogApi
        ? catalogApi.collapseLlmModels(models, scene, state.llmCatalog)
        : [];
    let html = '';
    const writeOption = (model, labelOverride) => {
        const val = model.model || model.name || model.id || '';
        const label = labelOverride || model.name || model.model || val;
        const modelId = model.model_id || model.id || '';
        const vendorId = model.vendor_id || '';
        const vendorName = model.vendor_name || '';
        const supportsThinking = model.supports_thinking === true || model.supports_thinking === 1 || model.supports_thinking === 'true' ? 'true' : 'false';
        const sel = isSelectedFn(model) ? 'selected' : '';
        html += `<option value="${escapeHtml(val)}" data-model-id="${escapeHtml(String(modelId))}" data-vendor-id="${escapeHtml(String(vendorId))}" data-vendor-name="${escapeHtml(vendorName)}" data-supports-thinking="${supportsThinking}" ${sel}>${escapeHtml(label)}</option>`;
    };
    if (collapsed.length) {
        const featured = collapsed.filter((item) => item.track === 'value' || item.track === 'quality');
        if (featured.length) {
            html += `<optgroup label="${i18nT('optgroup_recommended', '推荐')}">`;
            featured.forEach((item) => {
                const badge = item.track === 'value' ? i18nT('badge_value', '性价比') : i18nT('badge_quality', '效果');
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
            html += `<optgroup label="${i18nT('optgroup_switch_vendor', '换供应商')}">`;
            extras.forEach((route) => writeOption(route, `${route.name || route.model}（${route.vendor_name}）`));
            html += '</optgroup>';
        }
        return html;
    }
    models.forEach((m) => writeOption(m));
    return html;
}

function renderTrackToggleHtml(scene, selectedModel, target) {
    const catalogApi = window.ModelCatalog;
    const name = selectedModel?.model || selectedModel?.name || '';
    const track = catalogApi ? catalogApi.inferTrack(scene, name, state.llmCatalog) : 'custom';
    return `
        <div class="model-track-toggle" role="group" aria-label="${i18nT('aria_model_track', '模型档位')}">
            <button type="button" class="model-track-btn ${track === 'value' ? 'is-active' : ''}"
                data-action="set-model-track" data-track="value" data-scene="${escapeHtml(scene)}" data-target="${escapeHtml(target)}">${i18nT('badge_value', '性价比')}</button>
            <button type="button" class="model-track-btn ${track === 'quality' ? 'is-active' : ''}"
                data-action="set-model-track" data-track="quality" data-scene="${escapeHtml(scene)}" data-target="${escapeHtml(target)}">${i18nT('badge_quality', '效果')}</button>
        </div>`;
}

function renderScriptSplitModelConfig(disabled = false) {
    const models = state.llmModels || [];
    const selected = state.selectedScriptSplitLlmModel || state.selectedLlmModel;
    const isSelectedScriptSplitModel = (model) => {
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

    let html = `<label class="config-label">${i18nT('label_split_model', '拆分剧本模型')}</label><div class="config-hint">${i18nT('hint_split_model', '用于把剧本拆成分镜、画面提示词和对话数据')}</div>`;
    html += renderTrackToggleHtml('llm.script_split', selected, 'scriptSplit');
    html += '<div class="config-select-wrapper"><select class="chat-mode-select" data-config-select="scriptSplit"';
    if (disabled) html += ' disabled';
    html += '>';
    if (!models.length) {
        html += `<option value="">${i18nT('msg_no_models', '暂无可用模型')}</option></select></div>`;
        return html;
    }
    html += renderLlmOptionsHtml(models, selected, isSelectedScriptSplitModel, 'llm.script_split');
    html += '</select></div>';
    html += renderThinkingControls(state.selectedScriptSplitLlmModel || state.selectedLlmModel);
    return html;
}

function renderSplitVideoGenMode(disabled = false) {
    const mode = state.videoImageMode === 'multi_reference' ? 'multi_reference' : 'first_last_frame';
    const options = [
        { value: 'first_last_frame', title: i18nT('option_first_frame_to_video', '首帧生视频'), desc: i18nT('hint_first_frame_mode', '先生成分镜图再出视频，单镜按构图切开') },
        { value: 'multi_reference', title: i18nT('option_reference_to_video', '参考生视频'), beta: true, desc: i18nT('hint_reference_mode', '不生分镜图；单镜尽量拉满模型时长，下一段会超限才切开') },
    ];
    return `
        <div class="generate-from-script-model">
            <label class="config-label">${i18nT('label_video_gen_mode', '视频生成方式')}</label>
            <div class="config-hint">${mode === 'multi_reference'
                ? i18nT('hint_split_reference_mode', '参考生：拆完不自动补全首帧，批量用角色/场景/道具直接出视频')
                : i18nT('hint_split_first_frame_mode', '首帧生：拆完可自动补全分镜图，再按首帧出视频')}</div>
            <div class="config-chip-row">
                ${options.map(opt => `
                    <button type="button" class="config-chip ${mode === opt.value ? 'active' : ''}"
                        data-action="set-split-video-gen-mode" data-video-image-mode="${opt.value}"
                        ${disabled ? 'disabled' : ''} title="${escapeHtml(opt.desc)}">${escapeHtml(opt.title)}${opt.beta ? REF_VIDEO_BETA_TAG : ''}</button>
                `).join('')}
            </div>
        </div>`;
}

function renderScriptSplitDuration(disabled = false) {
    clampMaxGroupDurationToSplitModel();
    const durations = getSplitMaxShotDurationOptions();
    const curDuration = durations.includes(Number(state.maxGroupDuration))
        ? Number(state.maxGroupDuration)
        : (durations[durations.length - 1] || 15);
    const durationOptions = durations.map(d =>
        `<option value="${d}" ${d === curDuration ? 'selected' : ''}>${d}${i18nT('label_seconds', '秒')}</option>`
    ).join('');
    // 总分镜时长控制：倍率×剧本估算时长=分镜总时长上限（0=不限制）
    const multipliers = [0, 1, 2, 3];
    const curMultiplier = multipliers.includes(Number(state.totalDurationMultiplier))
        ? Number(state.totalDurationMultiplier) : 0;
    const multiplierOptions = multipliers.map(m =>
        `<option value="${m}" ${m === curMultiplier ? 'selected' : ''}>${m === 0 ? i18nT('option_unlimited', '不限制') : `${m}${i18nT('label_multiplier', '倍')}`}</option>`
    ).join('');
    const estimateInfo = estimateScriptDurationInfo(state.scriptContentForEstimate);
    let totalDurationHint = i18nT('hint_total_duration', '限制全部分镜的总时长：优先按剧本标注时长，其次按对白估算基准时长（朗读速率÷对白占比），N倍=基准时长×N');
    if (curMultiplier > 0) {
        if (estimateInfo.seconds > 0) {
            // 标注口径不除以对白占比（标注本身就是成片总时长）
            const label = estimateInfo.source === 'declared' ? i18nT('hint_declared_duration', '剧本标注时长约')
                : estimateInfo.source === 'dialogue' ? i18nT('hint_dialogue_duration', '剧本对白估算约') : i18nT('hint_script_estimate', '剧本估算约');
            const targetSeconds = estimateInfo.source === 'dialogue'
                ? estimateInfo.seconds * curMultiplier / DIALOGUE_SHARE_OF_TOTAL
                : estimateInfo.seconds * curMultiplier;
            totalDurationHint = `${label} ${formatDurationLabel(estimateInfo.seconds)} × ${curMultiplier}${i18nT('label_multiplier', '倍')} ${i18nT('hint_target_total_duration', '→ 目标总分镜时长约')} ${formatDurationLabel(targetSeconds)}`;
        } else {
            totalDurationHint = i18nT('msg_estimating_duration', '正在按剧本字数估算基准时长...');
        }
    }
    return `
        <div class="generate-from-script-model">
            <label class="config-label">${i18nT('label_max_shot_duration', '单镜最长时长')}</label>
            <div class="config-hint">${state.videoImageMode === 'multi_reference'
                ? i18nT('hint_ref_duration', '参考生视频：每个分镜尽量接近此时长；再并入下一拍会超过才切开（不跨场/跨幕）')
                : i18nT('hint_first_frame_duration', '首帧生视频：单镜与分镜组都不超过此时长，超时在同一场景内拆分')}</div>
            <div class="config-select-wrapper">
                <select class="chat-mode-select" data-config-select="maxGroupDuration" ${disabled ? 'disabled' : ''}>${durationOptions}</select>
            </div>
        </div>
        <div class="generate-from-script-model">
            <label class="config-label">${i18nT('label_total_scenes_duration', '总分镜时长')}</label>
            <div class="config-hint">${escapeHtml(totalDurationHint)}</div>
            <div class="config-select-wrapper">
                <select class="chat-mode-select" data-config-select="totalDurationMultiplier" ${disabled ? 'disabled' : ''}>${multiplierOptions}</select>
            </div>
        </div>`;
}

/** 秒 → “X分Y秒”展示（估算 hint 用） */
function formatDurationLabel(seconds) {
    const total = Math.round(Number(seconds) || 0);
    if (total < 60) return `${total}${i18nT('label_seconds', '秒')}`;
    const m = Math.floor(total / 60);
    const s = total % 60;
    return s ? `${m}${i18nT('label_minutes', '分')}${s}${i18nT('label_seconds', '秒')}` : `${m}${i18nT('label_minutes_full', '分钟')}`;
}

// 台词占成片总时长的经验比例，与后端 config/constant.py
// ScriptSplitConstants.TOTAL_DURATION_DIALOGUE_SHARE 同值（修改时同步）
const DIALOGUE_SHARE_OF_TOTAL = 0.6;

// 剧本自述标注总时长（最高优先级口径）：与后端 llm/script_parser.py
// extract_script_declared_duration_seconds 同规则（修改时三处同步）——
// 「时长/预计时长/总时长/成片时长/片长/预计」关键词 + N秒/N分钟/N s/N min，
// 或括号包裹的纯时长标注（30秒）/(1.5分钟)；数字前后允许「约/大约/大概/近」
// 「左右/上下」近似修饰（片长：约3分钟 / 总时长45秒左右）；取第一个有效匹配
const DECLARED_DURATION_MIN_SECONDS = 5;
const DECLARED_DURATION_MAX_SECONDS = 10800;
const DECLARED_DURATION_KEYWORD_RE = /(?:预计时长|总时长|成片时长|片长|时长|预计)\s*[:：]?\s*(?:约|大约|大概|近)?\s*(\d+(?:\.\d+)?)\s*(分钟|分鐘|minutes?|mins?|秒鐘|秒钟|秒|s)(?:左右|上下)?/gi;
const DECLARED_DURATION_PAREN_RE = /[（(]\s*(?:约|大约|大概|近)?\s*(\d+(?:\.\d+)?)\s*(分钟|分鐘|minutes?|mins?|秒鐘|秒钟|秒|s)(?:左右|上下)?\s*[）)]/gi;
const DECLARED_DURATION_MINUTE_UNITS = ['分钟', '分鐘', 'minute', 'minutes', 'min', 'mins'];

/** 提取剧本自述的预计总时长（秒），无标注/超出有效区间返回 null */
function extractScriptDeclaredDurationSeconds(text) {
    if (!text) return null;
    let best = null;
    for (const re of [DECLARED_DURATION_KEYWORD_RE, DECLARED_DURATION_PAREN_RE]) {
        for (const match of String(text).matchAll(re)) {
            const value = parseFloat(match[1]);
            if (!Number.isFinite(value)) continue;
            const seconds = DECLARED_DURATION_MINUTE_UNITS.includes(match[2].toLowerCase()) ? value * 60 : value;
            if (seconds < DECLARED_DURATION_MIN_SECONDS || seconds > DECLARED_DURATION_MAX_SECONDS) continue;
            if (best === null || match.index < best.index) best = { index: match.index, seconds };
            break;
        }
    }
    return best ? best.seconds : null;
}

// 启发式台词行过滤规则，与后端 llm/script_parser.py extract_script_dialogue_text
// 及 web/js/script_node.js 同一套规则（修改时三处同步）
const DIALOGUE_HEADER_KEYWORD_RE = /^(?:时间|地点|人物|场景|幕|场|章节|备注|BGM|音效)\s*[:：]/i;
const DIALOGUE_QUOTED_RE = /[“"「『]([^”"」』]*)[”"」』]/g;
const DIALOGUE_PAREN_WRAPPED_RE = /^[（(][\s\S]*[）)]$/;
// 动作/舞台提示行首标记（△/▲/※/＊/*），与后端
// ScriptDurationRateConstants.STAGE_DIRECTION_MARKERS 同源。
const DIALOGUE_STAGE_DIRECTION_MARKERS = '△▲※＊*';

/**
 * 启发式从剧本文本过滤台词/旁白：跳过空行、[ / 【 / # / 场景编号 开头行、
 * 整行括号包裹行、头部关键词+冒号元信息行；「角色：台词」行只取第一个冒号
 * 后的正文；无冒号非括号行只取成对引号（“”、"…"、「」、『』）内的文字，
 * 无引号则整行计入。以动作标记（△/▲/※/＊/*）开头的行按画面描写处理：
 * 行内引号台词与首个冒号后的正文照常计入，其余不计入（2026-12-19 故事板 178
 * 预算虚高事故）。整篇零匹配时返回空串（调用方回退整篇估算）。
 */
function extractScriptDialogueText(text) {
    const parts = [];
    for (const rawLine of String(text || '').split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line) continue;
        if ('[【#'.includes(line[0]) || line.startsWith('场景编号')) continue;
        if (DIALOGUE_PAREN_WRAPPED_RE.test(line)) continue;
        if (DIALOGUE_HEADER_KEYWORD_RE.test(line)) continue;
        const isStageDirection = DIALOGUE_STAGE_DIRECTION_MARKERS.includes(line[0]);
        const colonPositions = [line.indexOf(':'), line.indexOf('：')].filter(p => p >= 0);
        if (colonPositions.length) {
            const body = line.slice(Math.min(...colonPositions) + 1).trim();
            if (body) parts.push(body);
            continue;
        }
        const quoted = (line.match(DIALOGUE_QUOTED_RE) || [])
            .map(item => item.slice(1, -1).trim())
            .filter(Boolean);
        if (quoted.length) parts.push(...quoted);
        else if (!isStageDirection) parts.push(line);
    }
    return parts.join('\n');
}

/** 非空白字符数 ÷ 语种混合朗读速率（CJK 4.5 字/秒、拉丁 11 字符/秒），下限 10 秒 */
function scriptTextDurationSeconds(text) {
    const chars = String(text || '').replace(/\s+/g, '');
    if (!chars.length) return 0;
    let cjk = 0;
    for (let i = 0; i < chars.length; i++) {
        const code = chars.charCodeAt(i);
        if ((code >= 0x4e00 && code <= 0x9fff) || (code >= 0x3400 && code <= 0x4dbf)
            || (code >= 0xf900 && code <= 0xfaff) || (code >= 0x3040 && code <= 0x30ff)) {
            cjk++;
        }
    }
    const ratio = cjk / chars.length;
    const rate = ratio * 4.5 + (1 - ratio) * 11.0;
    return Math.max(10, Math.round((chars.length / rate) * 10) / 10);
}

/**
 * 估算剧本基准时长：返回 {seconds, source}。
 * source 优先级：declared（剧本自述标注总时长）→ dialogue（启发式台词口径）
 * → fulltext（整篇估算回退），与后端 compute_total_duration_target_seconds
 * 的口径顺序一致。
 */
function estimateScriptDurationInfo(text) {
    const declared = extractScriptDeclaredDurationSeconds(text);
    if (declared !== null) {
        return { seconds: declared, source: 'declared' };
    }
    const dialogue = extractScriptDialogueText(text);
    if (dialogue.trim().length > 0) {
        return { seconds: scriptTextDurationSeconds(dialogue), source: 'dialogue' };
    }
    return { seconds: scriptTextDurationSeconds(text), source: 'fulltext' };
}

/**
 * 按台词估算剧本基准时长（秒）。
 * 与后端 llm/script_parser.py estimate_script_dialogue_seconds 同公式：
 * 启发式过滤台词后按 CJK 4.5 字/秒、拉丁 11 字符/秒混合速率换算，下限 10 秒；
 * 整篇零匹配回退整篇估算（修改时与 web/js/script_node.js、后端三处同步）。
 */
export function estimateScriptDurationSeconds(text) {
    return estimateScriptDurationInfo(text).seconds;
}

// 渲染剧本拆分的高级选项：语言 + 拆分开关（与 video_workflow 剧本节点保持一致）
function renderScriptSplitOptions(disabled = false) {
    const toggleItem = (action, label, checked, hint = '') => `
        <label class="script-split-toggle-row">
            <input type="checkbox" data-action="${action}" ${checked ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
            <span>${escapeHtml(label)}${hint ? `<span class="script-split-warn">${escapeHtml(hint)}</span>` : ''}</span>
        </label>`;
    const qcOn = state.enableScriptSplitQc === true;
    // 「开源版限时免费」徽章仅开源/社区版展示；商业版不展示（与画风识别徽章口径一致）
    const isCommunity = String(state.editionInfo?.mode || '').toLowerCase() === 'community';
    const qcRounds = [1, 2, 3, 4, 5].includes(Number(state.scriptSplitQcMaxRounds))
        ? Number(state.scriptSplitQcMaxRounds) : 2;
    const qcRoundsOptions = [1, 2, 3, 4, 5].map(n =>
        `<option value="${n}" ${n === qcRounds ? 'selected' : ''}>${n} ${i18nT('label_times', '次')}</option>`
    ).join('');
    const languageOptions = (value, custom) => [
        ['', i18nT('option_lang_default', '中文（默认）')],
        ['English', 'English'],
        ['Deutsch', 'Deutsch'],
        ['Français', 'Français'],
        ['Русский', 'Русский'],
    ].map(([optionValue, label]) =>
        `<option value="${escapeHtml(optionValue)}" ${!custom && value === optionValue ? 'selected' : ''}>${escapeHtml(label)}</option>`
    ).join('') + `<option value="**custom**" ${custom ? 'selected' : ''}>${i18nT('option_custom_language', '自定义语言...')}</option>`;
    const dialogueLanguage = state.scriptDialogueLanguage || '';
    const promptLanguage = state.scriptPromptLanguage || '';
    const dialogueCustom = state.scriptDialogueLanguageCustom === true;
    const promptCustom = state.scriptPromptLanguageCustom === true;
    const languageLabel = value => value || i18nT('option_lang_default', '中文（默认）');
    return `
        <div class="generate-from-script-model">
            <section class="script-language-panel ${state.scriptLanguageOptionsOpen ? 'is-open' : ''}">
                <button type="button" class="script-language-toggle" data-action="toggle-script-language-options"
                        aria-expanded="${state.scriptLanguageOptionsOpen ? 'true' : 'false'}" ${disabled ? 'disabled' : ''}>
                    <span class="script-language-toggle-title">
                        <span>${i18nT('label_language', '语言')}</span>
                        <span class="script-language-summary">${i18nT('tab_dialogue', '对话')}：${escapeHtml(languageLabel(dialogueLanguage))} · ${i18nT('label_prompt', '提示词')}：${escapeHtml(languageLabel(promptLanguage))}</span>
                    </span>
                    <span class="script-language-chevron" aria-hidden="true">▼</span>
                </button>
                ${state.scriptLanguageOptionsOpen ? `
                <div class="script-language-fields">
                    <label class="script-language-field">
                        <span>${i18nT('label_dialogue_language', '对话语言')}</span>
                        <select data-config-select="scriptDialogueLanguage" ${disabled ? 'disabled' : ''}>${languageOptions(dialogueLanguage, dialogueCustom)}</select>
                        <input type="text" data-script-language-custom="dialogue" value="${escapeHtml(dialogueLanguage)}"
                               placeholder="${i18nT('option_custom_language', '自定义语言...')}" ${dialogueCustom ? '' : 'hidden'} ${disabled ? 'disabled' : ''}>
                    </label>
                    <label class="script-language-field">
                        <span>${i18nT('label_prompt_language', '提示词语言')}</span>
                        <select data-config-select="scriptPromptLanguage" ${disabled ? 'disabled' : ''}>${languageOptions(promptLanguage, promptCustom)}</select>
                        <input type="text" data-script-language-custom="prompt" value="${escapeHtml(promptLanguage)}"
                               placeholder="${i18nT('option_custom_language', '自定义语言...')}" ${promptCustom ? '' : 'hidden'} ${disabled ? 'disabled' : ''}>
                    </label>
                </div>` : ''}
            </section>
            <div class="config-label" style="margin-top:12px;">${i18nT('label_split_options', '拆分选项')}</div>
            <div class="script-split-toggles">
                ${toggleItem('toggle-force-medium-shot', i18nT('option_no_wide_shot', '对话禁止全景（使用近景/中景）'), state.forceMediumShot !== false)}
                ${toggleItem('toggle-no-bg-music', i18nT('option_no_bgm', '不生成背景音乐'), state.noBgMusic !== false)}
                ${toggleItem('toggle-split-multi-dialogue', i18nT('option_split_multi_dialogue', '拆分多人对话镜头（每人尽量一个镜头）'), state.splitMultiDialogue === true)}
                ${toggleItem(
                    'toggle-enable-character-variant',
                    i18nT('option_char_variant', '自动生成角色形象变化参考图'),
                    state.enableCharacterVariant !== false,
                    i18nT('hint_char_variant', '（检测换装/变身等变化并生成角色新形象，分镜生图自动使用）')
                )}
                ${toggleItem(
                    'toggle-enable-script-split-qc',
                    i18nT('option_enable_split_qc', '开启拆分质检'),
                    qcOn,
                    i18nT('hint_qc_cost', '（会大幅增加时间与算力消耗）')
                )}
            </div>
            ${qcOn ? `
            <div class="script-split-qc-rounds-heading">
                <span class="config-label">${i18nT('label_qc_max_rounds', '质检最大循环次数')}</span>
                ${isCommunity ? `<span class="script-split-qc-free-badge" aria-label="${i18nT('aria_open_source_free', '本功能开源版限时免费')}">${i18nT('badge_open_source_free', '开源版限时免费')}</span>` : ''}
            </div>
            <div class="config-hint">${i18nT('hint_qc_rounds', '拆分→质检最多循环 N 次；仍不通过则强制采用最后一轮结果，避免无法拆分')}</div>
            <div class="config-select-wrapper">
                <select class="chat-mode-select" data-config-select="scriptSplitQcMaxRounds" ${disabled ? 'disabled' : ''}>${qcRoundsOptions}</select>
            </div>` : ''}
        </div>`;
}

function renderGenerateFromScriptDialog() {
    if (!state.showGenerateFromScriptDialog) return '';
    // 懒加载剧本正文供「总分镜时长」估算 hint 使用（守卫式一次性触发，
    // 覆盖所有打开路径；失败时 hint 退化为通用说明）
    if (state.scriptId && !state.scriptContentEstimateLoading && !state.scriptContentForEstimate) {
        state.scriptContentEstimateLoading = true;
        api.fetchScriptContent(state.scriptId)
            .then((content) => {
                state.scriptContentForEstimate = content || '';
            })
            .finally(() => {
                state.scriptContentEstimateLoading = false;
                if (state.showGenerateFromScriptDialog) {
                    refresh([Region.MODAL]);
                }
            });
    }
    const busy = state.isGeneratingFromScript;
    const splitModelConfig = renderScriptSplitModelConfig(busy);
    const imageModelConfig = renderImageModelConfig(busy, { collapseTextToImage: true });
    const videoModelConfig = renderDefaultVideoModelConfig(busy);
    const splitVideoGenMode = renderSplitVideoGenMode(busy);
    const splitDurationConfig = renderScriptSplitDuration(busy);
    const splitOptionsConfig = renderScriptSplitOptions(busy);
    const isEnterprise = state.editionInfo?.mode === 'enterprise';
    const modeIntroCards = [
        ['balanced', i18nT('mode_balanced', '均衡模式'), i18nT('mode_balanced_desc', '兼顾生成速度与分镜质量，质量与效率折中。'), i18nT('mode_balanced_tag', '质量和效率折中')],
        ['quality', i18nT('mode_quality', '效果模式'), i18nT('mode_quality_desc', '为长篇连续叙事打造，锁定场景、光影与角色站位一致性，呈现影院级镜头质感。'), i18nT('mode_quality_tag', '影院级一致性')],
        ['speed', i18nT('mode_speed', '速度模式'), i18nT('mode_speed_desc', '快速拆分剧本，适合草稿预览和方案试跑。'), i18nT('mode_speed_tag', '先出结果')]
    ].map(([mode, title, desc, tag]) => {
        // 效果模式（影院级一致性）：金色影院奢华风 + 商业版门控
        const isQuality = mode === 'quality';
        const qualityLocked = isQuality && !isEnterprise;
        const classes = [
            'sequence-mode-intro-card',
            state.autoImageSequenceMode === mode ? 'active' : '',
            busy ? 'is-disabled' : '',
            isQuality ? 'sequence-mode-intro-card--cinema' : '',
            qualityLocked ? 'is-locked' : '',
        ].filter(Boolean).join(' ');
        const proBadge = isQuality ? '<span class="sequence-pro-badge">PRO</span>' : '';
        const lockedBadge = qualityLocked
            ? `<span class="sequence-locked-badge">${icon('lock', 12)}<span>${i18nT('label_pro_edition', '商业版')}</span></span>`
            : '';
        // 「生成 3D 导演台」内嵌效果模式卡片（数据仅效果模式产出），勾选即选中效果模式
        const directorLocked = qualityLocked || !isSpatialGenerationAvailable();
        const directorHint = directorLocked
            ? i18nT('hint_director_stage_locked', '3D 空间为商业版功能，当前社区版/开源版不可用')
            : i18nT('hint_director_stage', '为每镜生成 3D 空间，用于 3D 空间预览与画布导演台');
        const directorCheck = isQuality ? `
            <label class="sequence-mode-director-check${directorLocked || busy ? ' is-disabled' : ''}"
                   title="${escapeHtmlAttr(directorHint)}">
                <input type="checkbox" data-action="toggle-enable-director-stage"
                       ${state.enableDirectorStage === true ? 'checked' : ''}
                       ${directorLocked || busy ? 'disabled' : ''}>
                <span>${escapeHtml(i18nT('option_director_stage', '生成3D空间'))}</span>
                <span class="director-check-beta-badge">Beta</span>
            </label>` : '';
        return `
        <div class="${classes}"
             data-action="set-auto-image-sequence-mode" data-auto-image-sequence-mode="${mode}">
            <div class="sequence-mode-intro-head">
                <span class="sequence-mode-intro-title">
                    <span class="sequence-mode-radio" aria-hidden="true"></span>
                    <strong>${escapeHtml(title)}</strong>
                </span>
                ${proBadge}
            </div>
            <p>${escapeHtml(desc)}</p>
            <div class="sequence-mode-intro-meta">
                <span class="sequence-mode-benefit">${escapeHtml(tag)}</span>
                ${lockedBadge}
                ${directorCheck}
            </div>
        </div>`;
    }).join('');
    return `
        <div class="modal-overlay" data-modal="generate-from-script">
            <div class="export-dialog generate-from-script-dialog">
                <header>
                    <h2>${i18nT('title_empty_storyboard', '当前故事板还没有分镜')}</h2>
                    <button data-action="generate-from-script-cancel" ${busy ? 'disabled' : ''}>${icon('close', 18)}</button>
                </header>
                <div class="empty-note">
                    ${i18nT('msg_confirm_split_script', '是否根据本集剧本自动拆分并生成分镜、对话数据？')}
                    ${state.generateFromScriptError ? `<p class="dialog-error">${escapeHtml(state.generateFromScriptError)}</p>` : ''}
                </div>
                <div class="gfs-body">
                    <div class="gfs-col">
                        <div class="generate-from-script-model">
                            ${splitModelConfig}
                        </div>
                        <div class="generate-from-script-model">
                            ${imageModelConfig}
                        </div>
                        <div class="generate-from-script-model">
                            ${videoModelConfig}
                        </div>
                    </div>
                    <div class="gfs-col">
                        ${splitOptionsConfig}
                        ${splitVideoGenMode}
                        ${splitDurationConfig}
                    </div>
                    <div class="gfs-mode-section">
                        <div class="generate-from-script-model">
                            <label class="config-label">${i18nT('label_scene_image_mode', '分镜图生成模式')}${state.editionInfo?.mode !== 'enterprise' ? `<span class="config-hint config-hint-inline">${i18nT('hint_quality_mode_pro', '效果模式为商业版专属')}</span>` : ''}</label>
                            <div class="sequence-mode-intro">${modeIntroCards}</div>
                        </div>
                    </div>
                </div>
                <footer class="dialog-footer">
                    <button class="btn-ghost" data-action="generate-from-script-cancel" ${busy ? 'disabled' : ''}>${i18nT('btn_not_now', '暂不生成')}</button>
                    <button class="btn-primary" data-action="generate-from-script-confirm" ${busy ? 'disabled' : ''}>
                        ${busy ? i18nT('msg_generating_now', '正在生成...') : i18nT('btn_generate_scenes', '生成分镜')}
                    </button>
                </footer>
            </div>
        </div>`;
}

function renderFrameMentionButton(token, url, label) {
    const safeLabel = escapeHtml(label);
    const thumb = escapeHtml(getThumbnailUrl(url, 28));
    return `<button type="button" data-mention-item="${escapeHtml(token)}" data-hover-preview="${escapeHtmlAttr(url)}"><img src="${thumb}" alt=""><span>${safeLabel}</span></button>`;
}

/**
 * 提及菜单里首尾帧按钮的展示名：按媒体槽顺序编号（图1/图2/…），
 * 与左侧媒体槽角标一致。token 仍是 @首帧图/@尾帧图（服务端按标记解析）。
 */
export function frameMentionRowLabels() {
    const frames = mentionableVideoFrameUrls();
    const items = state.videoMediaItems || [];
    const indexByUrl = (url) => items.findIndex(
        item => String(item.url || '').trim() === String(url || '').trim(),
    );
    const firstIdx = frames.frame_first_url ? indexByUrl(frames.frame_first_url) : -1;
    const lastIdx = frames.frame_last_url ? indexByUrl(frames.frame_last_url) : -1;
    // 槽位被移除、URL 来自分镜图兜底时不在媒体栈里：按自然槽位序取默认编号
    const lastFallback = items.some(item => item.role === 'first_frame') ? 1 : 0;
    const num = (idx) => `${i18nT('label_image_short', '图')}${idx + 1}`;
    return {
        first: frames.frame_first_url ? num(firstIdx >= 0 ? firstIdx : 0) : '',
        last: frames.frame_last_url ? num(lastIdx >= 0 ? lastIdx : lastFallback) : '',
    };
}

function renderFrameMentionButtons() {
    const videoChat = state.chatMode === 'video' || state.chatMode === 'aivideo';
    if (!videoChat || state.videoImageMode !== 'multi_reference') return '';
    const frames = mentionableVideoFrameUrls();
    const labels = frameMentionRowLabels();
    const rows = [];
    if (frames.frame_first_url) {
        // token 携带图片唯一短 id：插入后底层文本与胶囊展示一致，服务端按前缀语义解析
        rows.push({ token: `首帧图:${shortImageId(frames.frame_first_url)}`, url: frames.frame_first_url, label: labels.first, name: '首帧图' });
    }
    if (frames.frame_last_url) {
        rows.push({ token: `尾帧图:${shortImageId(frames.frame_last_url)}`, url: frames.frame_last_url, label: labels.last, name: '尾帧图' });
    }
    // @ 后带筛选词时一并筛：展示名（图1）或标记名（首帧图）命中即保留
    const buttons = filterMentionItems(rows, state.mentionQuery, (row) => [row.label, row.name])
        .map((row) => renderFrameMentionButton(row.token, row.url, row.label));
    if (!buttons.length) return '';
    return `<div class="mention-frames">${buttons.join('')}</div>`;
}

/** 提及弹窗各 tab 的名称文案：无匹配空态里用（「没有匹配「李」的角色」） */
const MENTION_TAB_LABELS = {
    character: ['label_character', '角色'],
    scene: ['label_scene', '场景'],
    prop: ['label_prop', '道具'],
    asset: ['label_asset', '资产'],
};

/** @ 之后带了筛选词却没有命中时的空态；筛选词是用户输入，必须转义 */
function mentionNoMatchNote() {
    const [key, fallback] = MENTION_TAB_LABELS[state.mentionTab] || MENTION_TAB_LABELS.character;
    const note = i18nT('msg_mention_no_match', '没有匹配「{q}」的{kind}')
        .replace('{q}', state.mentionQuery || '')
        .replace('{kind}', i18nT(key, fallback));
    return `<div class="empty-note">${escapeHtml(note)}</div>`;
}

function renderAssetMentionItem(item) {
    return `<button data-mention-item="${escapeHtml('资产:' + item.id)}" data-hover-preview="${escapeHtmlAttr(item.thumb || '')}"><img src="${escapeHtml(getThumbnailUrl(item.thumb, 24))}" alt=""><span>${escapeHtml(item.name || ('资产' + item.id))}</span></button>`;
}

/** 资产条目的匹配文本：与列表展示名一致（无名资产展示为「资产{id}」 */
function assetMentionItemName(item) {
    return item.name || ('资产' + item.id);
}

/**
 * 资产库 tab 的目录两级渲染（对齐 marketing_agent @ 下拉）：
 * - groups 模式：分组目录（全部资产/未分组/各分组，带计数）；
 * - assets 模式：「← 返回资产目录」+ 组内资产条目（滚动到底翻页，
 *   翻页加载见 events.js loadAssetMentionPage / bindMentionListScroll）。
 * @ 后带了筛选词则不进目录，直接渲染跨组搜索结果（renderAssetMentionSearch）。
 */
function renderAssetMentionList() {
    const query = state.mentionQuery || '';
    if (query) return renderAssetMentionSearch(query);
    const view = state.assetMentionView;
    if (view.mode === 'groups') {
        const dirs = [
            `<button type="button" class="mention-group-item" data-mention-group="all"><span class="mention-group-icon">📁</span><span class="mention-group-name">${escapeHtml(i18nT('mention_all_assets', '全部资产'))}</span></button>`,
            `<button type="button" class="mention-group-item" data-mention-group="ungrouped"><span class="mention-group-icon">📁</span><span class="mention-group-name">${escapeHtml(i18nT('mention_ungrouped', '未分组'))}</span><span class="mention-group-count">${state.assetMentionUngroupedCount || 0}</span></button>`,
        ].concat((state.assetMentionGroups || []).map((g) =>
            `<button type="button" class="mention-group-item" data-mention-group="${escapeHtml(String(g.id))}" data-mention-group-name="${escapeHtmlAttr(g.name || '')}"><span class="mention-group-icon">📁</span><span class="mention-group-name">${escapeHtml(g.name || '')}</span><span class="mention-group-count">${g.assetCount || 0}</span></button>`));
        const loading = (!state.assetMentionGroupsLoaded && !(state.assetMentionGroups || []).length)
            ? `<div class="empty-note">${escapeHtml(i18nT('msg_loading', '加载中…'))}</div>`
            : '';
        return dirs.join('') + loading;
    }
    const back = `<button type="button" class="mention-back-item" data-mention-back><span>←</span><span>${escapeHtml(i18nT('mention_back_to_groups', '返回资产目录'))}${view.groupName ? ' · ' + escapeHtml(view.groupName) : ''}</span></button>`;
    const items = view.items.map(renderAssetMentionItem).join('');
    const empty = (view.items.length || view.loading)
        ? ''
        : `<div class="empty-note">${escapeHtml(i18nT('msg_no_asset_library_items', '资产库为空，可在各页面生成图片后入库'))}</div>`;
    const footer = view.loading
        ? `<div class="empty-note">${escapeHtml(i18nT('msg_loading', '加载中…'))}</div>`
        : (view.items.length && !view.hasMore ? `<div class="empty-note">${escapeHtml(i18nT('msg_no_more_items', '已全部加载'))}</div>` : '');
    return back + items + empty + footer;
}

/**
 * 资产库关键字搜索（@ 后带筛选词，见 events.js syncAssetMentionQuery）：
 * 条目来自 lite 接口的 keyword 搜索，滚动到底翻页。新筛选词的请求在途时，
 * 先把上一轮结果按新筛选词过滤顶着显示，避免每敲一个字列表都闪成「加载中」。
 */
function renderAssetMentionSearch(query) {
    const view = state.assetMentionView;
    const loading = `<div class="empty-note">${escapeHtml(i18nT('msg_loading', '加载中…'))}</div>`;
    const pending = view.loading || view.mode !== 'search' || view.keyword !== query;
    const items = filterMentionItems(view.items, query, assetMentionItemName).map(renderAssetMentionItem).join('');
    if (!items) return pending ? loading : mentionNoMatchNote();
    return items + (pending ? loading : (view.hasMore ? '' : `<div class="empty-note">${escapeHtml(i18nT('msg_no_more_items', '已全部加载'))}</div>`));
}

function renderMentionPopup() {
    if (!state.showMentionPopup) return '';
    const groups = {
        character: state.characters,
        scene: state.locations,
        prop: state.props,
        asset: state.assetMentionItems || [],
    };
    // @ 之后输入到光标的文字是筛选词（见 mention_filter.js）：只留名称命中的条目
    const items = filterMentionItems(groups[state.mentionTab] || [], state.mentionQuery);
    const frameButtons = renderFrameMentionButtons();
    const isAssetTab = state.mentionTab === 'asset';
    return `
        <div class="mention-popup">
            ${frameButtons}
            <div class="mention-tabs">
                <button data-mention-tab="character" class="${state.mentionTab === 'character' ? 'active' : ''}">${i18nT('label_character', '角色')}</button>
                <button data-mention-tab="scene" class="${state.mentionTab === 'scene' ? 'active' : ''}">${i18nT('label_scene', '场景')}</button>
                <button data-mention-tab="prop" class="${state.mentionTab === 'prop' ? 'active' : ''}">${i18nT('label_prop', '道具')}</button>
                <button data-mention-tab="asset" class="${isAssetTab ? 'active' : ''}">${i18nT('label_asset_library', '资产库')}</button>
            </div>
            <div class="mention-list">
                ${isAssetTab
                    ? renderAssetMentionList()
                    : items.map(item => {
                        const preview = item.avatar || item.reference_image || '';
                        return `<button data-mention-item="${escapeHtml(item.name)}"${preview ? ` data-hover-preview="${escapeHtmlAttr(preview)}"` : ''}>${item.avatar ? `<img src="${escapeHtml(getThumbnailUrl(item.avatar, 24))}" alt="">` : ''}<span>${escapeHtml(item.name)}</span></button>`;
                    }).join('') || (state.mentionQuery ? mentionNoMatchNote() : `<div class="empty-note">${i18nT('msg_no_assets', '暂无资产')}</div>`)
                }
            </div>
        </div>`;
}

/** 提及弹窗当前可选项：首尾帧按钮在前、当前 tab 列表项在后（键盘 ↑↓/Enter 与渲染共用同一顺序） */
export function mentionPopupButtons(root = document) {
    return Array.from(root.querySelectorAll('.mention-popup .mention-frames button, .mention-popup .mention-list button'));
}

/**
 * 键盘高亮第 state.mentionActiveIndex 个可选项并滚入视野。
 * 弹窗每次重绘（筛选 / 翻页 / 切 tab）都经 syncModals 重新套用，高亮不丢。
 */
export function highlightMentionActive() {
    const buttons = mentionPopupButtons();
    buttons.forEach((btn, idx) => btn.classList.toggle('active', idx === state.mentionActiveIndex));
    const current = buttons[state.mentionActiveIndex];
    if (current) scrollMentionRowIntoView(current);
}

/** 把条目滚到所属 .mention-list 的可见范围内。只滚列表自身，不用 scrollIntoView：
 *  它会连带滚动固定定位弹窗背后的页面。提示词 @ 下拉（events.js）共用。 */
export function scrollMentionRowIntoView(row) {
    const list = row.closest('.mention-list');
    if (!list) return;
    const rowRect = row.getBoundingClientRect();
    const boxRect = list.getBoundingClientRect();
    if (rowRect.top < boxRect.top) {
        list.scrollTop -= boxRect.top - rowRect.top;
    } else if (rowRect.bottom > boxRect.bottom) {
        list.scrollTop += rowRect.bottom - boxRect.bottom;
    }
}

function renderModelConfigModal() {
    if (!state.showModelConfigModal) return '';

    const currentMode = state.chatMode;
    const modeLabel = currentMode === 'video' ? i18nT('chat_mode_video', '视频生成') : (currentMode === 'image' ? i18nT('chat_mode_direct_image', '直填生图') : i18nT('chat_mode_dialogue', '对话改图'));
    const activeTab = state.currentConfigTab
        || (currentMode === 'video' ? 'video' : (currentMode === 'image' ? 'image' : 'dialogue'));

    const dialogueContent = renderDialogueModelConfig();
    const imageContent = renderImageModelConfig();
    const videoContent = renderVideoModelConfig();

    return `
        <div class="modal-overlay">
            <div class="export-dialog model-config-dialog">
                <header>
                    <h2>${i18nT('title_model_config', '模型配置')} - ${modeLabel}</h2>
                    <button type="button" class="model-config-close" data-action="close-model-config" aria-label="${i18nT('aria_close_model_config', '关闭模型配置')}" title="${i18nT('btn_close', '关闭')}">${icon('close', 18)}</button>
                </header>
                <div class="model-config-tabs">
                    <button class="tab-btn ${activeTab==='dialogue'?'active':''}" data-config-tab="dialogue">${i18nT('tab_dialogue_model', '对话模型')}</button>
                    <button class="tab-btn ${activeTab==='image'?'active':''}" data-config-tab="image">${i18nT('tab_image_model', '生图模型')}</button>
                    <button class="tab-btn ${activeTab==='video'?'active':''}" data-config-tab="video">${i18nT('tab_video_model', '视频模型')}</button>
                </div>
                <div class="model-config-body">
                    <div class="config-content" data-config-content="dialogue" style="display:${activeTab==='dialogue'?'block':'none'}">${dialogueContent}</div>
                    <div class="config-content" data-config-content="image" style="display:${activeTab==='image'?'block':'none'}">${imageContent}</div>
                    <div class="config-content" data-config-content="video" style="display:${activeTab==='video'?'block':'none'}">${videoContent}</div>
                </div>
                <footer class="dialog-footer">
                    <div class="model-config-apply-hint">${i18nT('hint_model_config_apply', '选择后自动应用到助手当前模式')}</div>
                </footer>
            </div>
        </div>`;
}

function renderDialogueModelConfig() {
    const models = state.llmModels || [];
    const selected = state.selectedLlmModel;

    let html = `<label class="config-label">${i18nT('tab_dialogue_model', '对话模型')}</label><div class="config-hint">${i18nT('hint_dialogue_model', '选择后用于对话改图等需要 LLM 的场景')}</div>`;
    html += renderTrackToggleHtml('llm.chat', selected, 'dialogue');
    html += '<div class="config-select-wrapper"><select class="chat-mode-select" data-config-select="dialogue">';
    if (!models.length) {
        html += `<option value="">${i18nT('msg_no_dialogue_models', '暂无对话模型')}</option>`;
        html += '</select></div>';
        return html;
    }

    const isSelectedDialogueModel = (model) => {
        const selected = state.selectedLlmModel;
        if (!selected) return false;
        const val = model.model || model.name || model.id || '';
        const modelId = model.model_id || model.id || '';
        const vendorId = model.vendor_id || '';
        if (typeof selected === 'object') {
            const selectedModelId = selected.model_id || selected.id || '';
            const selectedVendorId = selected.vendor_id || '';
            if (selectedModelId || selectedVendorId) {
                return String(selectedModelId) === String(modelId)
                    && String(selectedVendorId || vendorId) === String(vendorId);
            }
            return String(selected.model || selected.name || '') === String(val);
        }
        return String(selected) === String(val);
    };

    html += renderLlmOptionsHtml(models, selected, isSelectedDialogueModel, 'llm.chat');
    html += `</select></div>`;
    html += renderThinkingControls(state.selectedLlmModel);
    return html;
}

/**
 * 思考模式控件（对齐 script_writer）：
 * - supports_thinking 的模型显示开关
 * - DeepSeek：默认开思考
 * - Doubao/volcengine：开思考后显示强度 low/medium/high
 */
function renderThinkingControls(selection) {
    const meta = getSelectedLlmMeta(selection);
    if (!meta.supportsThinking) {
        return '';
    }
    const effortVisible = state.enableThinking && meta.isDoubaoEffort;
    const effort = ['low', 'medium', 'high'].includes(state.thinkingEffort)
        ? state.thinkingEffort
        : 'medium';
    return `
        <div class="sb-thinking-wrap" data-thinking-wrap title="${i18nT('title_thinking_mode', '思考模式：让模型先深度思考再回答')}">
            <label class="sb-thinking-toggle">
                <input type="checkbox" data-action="toggle-enable-thinking" ${state.enableThinking ? 'checked' : ''}>
                <span class="sb-thinking-slider"></span>
            </label>
            <span class="sb-thinking-label" data-action="toggle-enable-thinking-label">${i18nT('label_thinking', '思考')}</span>
            <select class="sb-thinking-effort" data-config-select="thinkingEffort"
                style="display:${effortVisible ? 'inline-block' : 'none'}"
                title="${i18nT('title_thinking_effort', '思考强度（Doubao 等模型）')}">
                <option value="low" ${effort === 'low' ? 'selected' : ''}>${i18nT('option_low', '低')}</option>
                <option value="medium" ${effort === 'medium' ? 'selected' : ''}>${i18nT('option_medium', '中')}</option>
                <option value="high" ${effort === 'high' ? 'selected' : ''}>${i18nT('option_high', '高')}</option>
            </select>
        </div>`;
}

/** 格式化模型 option 的算力展示文本。
 *  - 固定计费：'2算力'
 *  - 按时长计费（多档位）：'8-18算力'
 *  - 按时长计费（单档位）：'8+算力'
 *  - 无算力配置：''（调用方据此跳过）
 */
function formatComputingPower(m) {
    const cp = Number(m?.computing_power) || 0;
    if (cp <= 0) return '';
    if (m?.computing_power_mode === 'by_duration') {
        const range = m.computing_power_range;
        if (Array.isArray(range) && range.length === 2 && range[0] !== range[1]) {
            return `${range[0]}-${range[1]}${i18nT('computing_power_label', '算力')}`;
        }
        return `${cp}+${i18nT('computing_power_label', '算力')}`;
    }
    return `${cp}${i18nT('computing_power_label', '算力')}`;
}

/** 格式化模型 option 的分辨率展示文本（仅视频模型有 supported_video_resolutions）。
 *  返回 '480P/720P/1080P/4K'；无则返回 ''。
 */
function formatVideoResolutions(m) {
    const opts = m?.supported_video_resolutions || [];
    if (!Array.isArray(opts) || !opts.length) return '';
    const labels = opts
        .map(o => (typeof o === 'string' ? o : (o?.label || o?.value || '')))
        .filter(Boolean);
    return labels.length ? labels.join('/') : '';
}

/** 格式化模型 option 完整标签：Name + (算力[, 分辨率])。
 *  图片模型只显示算力；视频模型显示算力 + 分辨率（如有）。
 */
function formatModelOptionLabel(m) {
    if (!m) return '';
    const extras = [];
    const power = formatComputingPower(m);
    if (power) extras.push(power);
    const res = formatVideoResolutions(m);
    if (res) extras.push(res);
    return extras.length ? `${m.name}（${extras.join('，')}）` : m.name;
}

function renderMediaModelSelect(label, hint, type, models, selectedTaskId, disabled = false) {
    const sceneMap = {
        textToImage: 'image.text_to_image',
        imageEdit: 'image.image_edit',
        textToVideo: 'video.text_to_video',
        imageToVideo: 'video.image_to_video',
        referenceToVideo: 'video.reference_to_video',
    };
    const scene = sceneMap[type] || '';
    const selected = (models || []).find((m) => String(m.task_id) === String(selectedTaskId));
    const catalogApi = window.ModelCatalog;
    const track = (catalogApi && scene)
        ? catalogApi.inferTrack(scene, selected?.short_key || selected?.canonical || selected?.name || '', state.modelCatalog || state.llmCatalog)
        : 'custom';
    let html = `<label class="config-label">${escapeHtml(label)}</label>`
        + `<div class="config-hint">${escapeHtml(hint)}</div>`;
    if (scene) {
        html += `
        <div class="model-track-toggle" role="group" aria-label="${i18nT('aria_model_track', '模型档位')}">
            <button type="button" class="model-track-btn ${track === 'value' ? 'is-active' : ''}"
                data-action="set-media-track" data-track="value" data-scene="${scene}" data-target="${type}" ${disabled ? 'disabled' : ''}>${i18nT('badge_value', '性价比')}</button>
            <button type="button" class="model-track-btn ${track === 'quality' ? 'is-active' : ''}"
                data-action="set-media-track" data-track="quality" data-scene="${scene}" data-target="${type}" ${disabled ? 'disabled' : ''}>${i18nT('badge_quality', '效果')}</button>
        </div>`;
    }
    html += `<div class="config-select-wrapper"><select class="chat-mode-select" data-config-select="${type}"${disabled ? ' disabled' : ''}>`;
    const ordered = (catalogApi && scene)
        ? catalogApi.sortTaskOptions(models || [], scene, state.modelCatalog)
        : (models || []);
    ordered.forEach(m => {
        const val = m.task_id;
        const sel = String(selectedTaskId) === String(val) ? 'selected' : '';
        const inferred = (catalogApi && scene)
            ? catalogApi.inferTrack(scene, m.short_key || m.canonical || m.name || '', state.modelCatalog || state.llmCatalog)
            : (m.track || 'custom');
        const badge = inferred === 'value' ? i18nT('badge_value', '性价比') : (inferred === 'quality' ? i18nT('badge_quality', '效果') : '');
        const labelText = badge ? `${formatModelOptionLabel(m)}（${badge}）` : formatModelOptionLabel(m);
        html += `<option value="${val}" ${sel}>${escapeHtml(labelText)}</option>`;
    });
    return html + '</select></div>';
}

function renderImageModelConfig(disabled = false, { collapseTextToImage = false } = {}) {
    const textModels = state.textToImageModels.length ? state.textToImageModels : state.imageModels;
    const editModels = state.imageEditModels.length ? state.imageEditModels : state.imageModels;
    const textSelect = renderMediaModelSelect(
        i18nT('label_text_to_image_model', '文生图模型'), i18nT('hint_no_reference', '无参考图时使用'), 'textToImage', textModels,
        state.selectedTextToImageTaskId, disabled,
    );
    const editSelect = renderMediaModelSelect(
        i18nT('label_image_edit_model', '图片编辑模型'), i18nT('hint_with_reference', '有参考图或执行改图时使用'), 'imageEdit', editModels,
        state.selectedImageEditTaskId, disabled,
    );
    if (!collapseTextToImage) return textSelect + editSelect;

    const open = state.scriptSplitTextToImageOpen === true;
    const selected = textModels.find(m => String(m.task_id) === String(state.selectedTextToImageTaskId))
        || textModels[0];
    const summary = selected ? formatModelOptionLabel(selected) : i18nT('status_none_selected', '未选择');
    return `
        <div class="gfs-t2i-panel ${open ? 'is-open' : ''}">
            <button type="button" class="gfs-t2i-toggle" data-action="toggle-script-split-t2i"
                    aria-expanded="${open ? 'true' : 'false'}" ${disabled ? 'disabled' : ''}>
                <span class="script-language-toggle-title">
                    <span>${i18nT('label_text_to_image_model', '文生图模型')}</span>
                    <span class="script-language-summary">${escapeHtml(summary)}</span>
                </span>
                <span class="script-language-chevron" aria-hidden="true">▼</span>
            </button>
            ${open ? `<div class="gfs-t2i-body">${textSelect}</div>` : ''}
        </div>
    ` + editSelect;
}

/**
 * 是否处理人脸（Seedance 2.0 系列；对齐 index 生视频界面）。
 * 社区版置灰 + 提示；商业版可勾选。
 */
function renderFaceMaskToggle(disabled = false) {
    const model = getSelectedImageToVideoModel();
    if (!modelNeedsFaceMask(model)) return '';
    const isEnterprise = isEnterpriseEdition();
    const checked = state.enableFaceMask === true ? 'checked' : '';
    const inputDisabled = disabled || !isEnterprise ? 'disabled' : '';
    const hint = isEnterprise
        ? ''
        : `<div class="process-face-hint">${i18nT('hint_enterprise_only', '此功能为商业版功能，请联系购买商业版本后使用')}</div>`;
    return `
        <div class="process-face-row" data-face-mask-toggle>
            <label class="process-face-label">
                <input type="checkbox" data-action="toggle-enable-face-mask"
                       ${checked} ${inputDisabled}>
                <span>${i18nT('label_process_face', '是否处理人脸')}</span>
            </label>
            ${hint}
        </div>`;
}

/** 拆分弹窗：默认视频模型（仅首帧/首尾帧图生视频）+ 分辨率 + 条件人脸遮盖 */
function renderDefaultVideoModelConfig(disabled = false) {
    const isRef = state.videoImageMode === 'multi_reference';
    const model = getSplitVideoModel();
    const resolutionChips = disabled
        ? ''
        : renderVideoResolutionChips(model, {
            label: i18nT('label_resolution', '分辨率'),
            hint: isRef
                ? i18nT('hint_ref_resolution', '参考生视频分辨率；随上方参考视频模型变化')
                : i18nT('hint_scene_video_resolution', '分镜生成视频时使用的分辨率偏好；随上方图生视频模型变化'),
        });
    if (isRef) {
        return renderMediaModelSelect(
            i18nT('label_default_video_model', '默认视频模型'),
            i18nT('hint_ref_video_model', '参考生视频使用此模型；单镜尽量拉满其最长支持时长'),
            'referenceToVideo',
            getReferenceToVideoSlotModels(),
            state.selectedReferenceToVideoTaskId,
            disabled,
        ) + resolutionChips + renderFaceMaskToggle(disabled);
    }
    return renderMediaModelSelect(
        i18nT('label_default_video_model', '默认视频模型'),
        i18nT('hint_i2v_model', '分镜有首帧时用于生成视频；仅列出支持首帧/首尾帧的模型'),
        'imageToVideo',
        getImageToVideoSlotModels(),
        state.selectedImageToVideoTaskId,
        disabled,
    ) + resolutionChips + renderFaceMaskToggle(disabled);
}

function renderVideoResolutionChips(model, { label = i18nT('label_resolution', '分辨率'), hint = '' } = {}) {
    const resOpts = getVideoResolutionOptions(model);
    if (!resOpts.length) return '';
    const curRes = state.videoResolution && resOpts.some(o => o.value === state.videoResolution)
        ? state.videoResolution
        : (getDefaultVideoResolution(model) || resOpts[0]?.value || '');
    let html = `<label class="config-label" style="margin-top:14px;">${escapeHtml(label)}</label>`;
    if (hint) {
        html += `<div class="config-hint">${escapeHtml(hint)}</div>`;
    }
    html += `<div class="config-chip-row">`;
    resOpts.forEach(opt => {
        const active = String(curRes) === String(opt.value) ? 'active' : '';
        html += `<button type="button" class="config-chip ${active}" data-action="set-video-resolution" data-video-resolution="${escapeHtml(opt.value)}">${escapeHtml(opt.label || opt.value)}</button>`;
    });
    html += '</div>';
    return html;
}

function renderVideoModelConfig() {
    // 齿轮弹窗：分辨率跟「当前生成模式实际使用的模型」走，与
    // ensureVideoGenerationPrefsSupported / 拆分弹窗同口径——首帧模式绑定「图生视频模型」
    // （分镜主路径 i2v / 对口型共用偏好；不用 getSelectedVideoModel 是避免无输入图时
    // 落到文生视频导致分辨率空白/跟错模型），参考模式绑定「参考视频模型」：
    // 否则参考模式会显示首帧模型的档位（如 seedance 1080P/4K），提交给只支持
    // 480P/720P 的参考模型（minimax_h3_r2v）后被驱动静默回落，成片与选择不一致。
    const models = getImageToVideoSlotModels();
    const i2vModel = getSelectedImageToVideoModel();
    const isRefMode = state.videoImageMode === 'multi_reference' || state.videoImageMode === 'first_last_with_ref';
    const resolutionModel = isRefMode ? (getSelectedVideoModel() || i2vModel) : i2vModel;
    const durationModel = isRefMode ? (getSelectedVideoModel() || i2vModel) : i2vModel;
    const scene = getCurrentScene();
    const durations = getVideoSupportedDurations(durationModel);
    const resolvedAuto = resolveVideoDurationSeconds(scene, durationModel, 'auto');
    const sceneDur = Number(scene?.duration);
    const sceneDurLabel = Number.isFinite(sceneDur) ? sceneDur.toFixed(sceneDur % 1 ? 1 : 0) : '—';

    const textModels = state.textToVideoModels.length ? state.textToVideoModels : state.videoModels;
    const referenceModels = getReferenceToVideoSlotModels();
    let html = renderMediaModelSelect(
        i18nT('label_text_to_video_model', '文生视频模型'), i18nT('hint_no_image_input', '无图片输入时使用'), 'textToVideo', textModels,
        state.selectedTextToVideoTaskId,
    ) + renderMediaModelSelect(
        i18nT('label_image_to_video_model', '图生视频模型'), i18nT('hint_i2v_input', '首帧或首尾帧输入时使用；对口型数字人也使用此处分辨率偏好'), 'imageToVideo', models,
        state.selectedImageToVideoTaskId,
    ) + renderVideoResolutionChips(resolutionModel, {
        label: i18nT('label_resolution', '分辨率'),
        hint: isRefMode
            ? i18nT('hint_ref_resolution', '参考生视频分辨率；随上方参考视频模型变化')
            : i18nT('hint_i2v_resolution_map', '随当前「图生视频模型」变化；对口型 MiniMax 将映射为最长边（480P→720 / 720P→1280 / 1080P→1920）'),
    }) + renderFaceMaskToggle() + renderMediaModelSelect(
        i18nT('label_reference_video_model', '参考视频模型'), i18nT('hint_reference_video_model', '多参考图、参考音视频或首尾帧加参考图时使用'), 'referenceToVideo', referenceModels,
        state.selectedReferenceToVideoTaskId,
    );

    html += `<label class="config-label" style="margin-top:14px;">${i18nT('label_video_duration', '视频时长')}</label>
        <div class="config-hint">${i18nT('hint_auto_duration', 'Auto 会按当前分镜时长（含配音同步后）匹配「≥分镜时长且最接近」的模型档位；对口型 MiniMax 另 clamp 到 4–10 秒')}</div>
        <div class="config-select-wrapper">
            <select class="chat-mode-select" data-config-select="videoDuration">`;
    const mode = state.videoDurationMode;
    const autoSel = mode === 'auto' ? 'selected' : '';
    html += `<option value="auto" ${autoSel}>Auto（${escapeHtml(String(sceneDurLabel))}s → ${resolvedAuto}s）</option>`;
    durations.forEach(d => {
        const sel = String(mode) === String(d) ? 'selected' : '';
        html += `<option value="${d}" ${sel}>${d} ${i18nT('label_seconds', '秒')}</option>`;
    });
    html += `</select></div>`;
    if (mode === 'auto') {
        html += `<div class="config-hint config-hint-inline">${i18nT('msg_current_scene_duration', '当前分镜')} ${escapeHtml(String(sceneDurLabel))} ${i18nT('label_seconds', '秒')}，${i18nT('msg_will_request_video', '将请求')} <strong>${resolvedAuto}</strong> ${i18nT('label_seconds_video', '秒视频')}</div>`;
    }

    const clipChecked = state.clipToAudioDuration !== false ? 'checked' : '';
    html += `<div class="config-toggle-row" style="margin-top:14px;">
        <label class="config-toggle-label">
            <input type="checkbox" data-action="toggle-clip-to-audio" ${clipChecked}>
            <span>${i18nT('label_clip_to_audio', '裁剪至配音时长')}</span>
        </label>
        <div class="config-hint">${i18nT('hint_clip_to_audio', '开启后写入分镜配置；TTS 镜头按分镜时长裁剪，视频原声镜头始终完整保留以避免台词截断；关闭则所有视频完整保留')}</div>
    </div>`;

    return html;
}

function renderGlobalStyleDialog() {
    if (!state.showGlobalStyleDialog) return '';
    const styleVal = escapeHtml(state.style || '');
    return `
        <div class="modal-overlay">
            <div class="edit-dialog">
                <header>
                    <h2>${i18nT('title_edit_style', '编辑画风')}</h2>
                    <button data-action="close-global-style">${icon('close', 18)}</button>
                </header>
                <div style="padding:12px 16px;">
                    <label style="display:block; font-size:13px;">
                        ${i18nT('label_style_global', '画风（全局共享）')}
                        <input data-global-field="style" value="${styleVal}" style="width:100%; margin-top:6px; padding:6px 8px; border:1px solid #ccc; border-radius:4px;" placeholder="${i18nT('placeholder_style_example', '例如：赛博朋克、写实电影感、动漫风格...')}">
                    </label>
                    <div style="font-size:11px; color:#888; margin-top:10px;">${i18nT('hint_style_affects_all', '修改后将影响整个故事板的所有分镜画面。')}</div>
                </div>
                <footer class="dialog-footer">
                    <button class="btn-ghost" data-action="close-global-style">${i18nT('btn_cancel', '取消')}</button>
                    <button class="btn-primary" data-action="save-global-style">${i18nT('btn_save', '保存')}</button>
                </footer>
            </div>
        </div>`;
}

/** 分镜编辑弹框：编辑 title / difficulty / act_name；时长在左侧工作台直接编辑 */
function renderSceneEditDialog() {
    if (!state.showSceneEditDialog) return '';
    const scene = state.scenes.find(s => s.id === state.sceneEditTargetId);
    if (!scene) return '';
    const titleVal = escapeHtml(scene.title || '');
    const difficulty = scene.difficulty || '';
    const actNameVal = escapeHtml(scene.actName || '');
    const errHtml = state.sceneEditError ? `<div class="dialog-error">${escapeHtml(state.sceneEditError)}</div>` : '';
    const saveLabel = state.sceneEditSaving ? i18nT('msg_saving_ellipsis', '保存中…') : i18nT('btn_save', '保存');
    return `
        <div class="modal-overlay">
            <div class="edit-dialog">
                <header>
                    <h2>${i18nT('title_edit_scene', '编辑分镜')}</h2>
                    <button data-action="close-scene-edit">${icon('close', 18)}</button>
                </header>
                <div style="padding:12px 16px;">
                    <label style="display:block; margin-bottom:14px; font-size:13px;">
                        ${i18nT('label_title', '标题')}
                        <input data-scene-edit-field="title" value="${titleVal}" style="width:100%; margin-top:6px; padding:6px 8px; border:1px solid #ccc; border-radius:4px;">
                    </label>
                    <label style="display:block; margin-bottom:14px; font-size:13px;">
                        ${i18nT('label_difficulty', '难度')}
                        <select data-scene-edit-field="difficulty" style="width:100%; margin-top:6px; padding:6px 8px; border:1px solid #ccc; border-radius:4px;">
                            ${['易', '中', '难'].map(d => `<option value="${d}" ${difficulty === d ? 'selected' : ''}>${d}</option>`).join('')}
                        </select>
                    </label>
                    <label style="display:block; font-size:13px;">
                        ${i18nT('label_act_name', '所属幕')}
                        <input data-scene-edit-field="act_name" value="${actNameVal}" style="width:100%; margin-top:6px; padding:6px 8px; border:1px solid #ccc; border-radius:4px;" placeholder="${i18nT('placeholder_optional', '可空')}">
                    </label>
                    ${errHtml}
                </div>
                <footer class="dialog-footer">
                    <button class="btn-ghost" data-action="close-scene-edit">${i18nT('btn_cancel', '取消')}</button>
                    <button class="btn-primary" data-action="save-scene-edit" ${state.sceneEditSaving ? 'disabled' : ''}>${saveLabel}</button>
                </footer>
            </div>
        </div>`;
}

function renderVideoTypeSwitchDialog() {
    const switchState = state.videoTypeSwitch || {};
    const targetType = switchState.targetType;
    if (!targetType) return '';
    const switchingToVideo = targetType === 'video';
    const title = switchingToVideo ? i18nT('title_switch_video_confirm', '切换为视频模式？') : i18nT('title_switch_dh_confirm', '切换为对口型模式？');
    const description = switchingToVideo
        ? i18nT('msg_switch_to_video_desc', '已生成的对口型视频仍会保留并继续作为当前视频。正在生成的对口型任务不会中断，完成后只加入候选列表，不会自动替换当前视频。')
        : i18nT('msg_switch_to_dh_desc', '已有普通视频会继续保留。对口型视频生成前需要单个说话角色的配音和人物形象。');
    return `
        <div class="modal-overlay" data-modal="video-type-switch">
            <div class="edit-dialog video-type-switch-dialog" role="dialog" aria-modal="true" aria-labelledby="video-type-switch-title">
                <header>
                    <h2 id="video-type-switch-title">${title}</h2>
                    <button type="button" data-action="cancel-video-type-switch" ${switchState.saving ? 'disabled' : ''}>${icon('close', 18)}</button>
                </header>
                <div class="video-type-switch-dialog-body">${description}</div>
                <footer class="dialog-footer">
                    <button class="btn-ghost" data-action="cancel-video-type-switch" ${switchState.saving ? 'disabled' : ''}>${i18nT('btn_cancel', '取消')}</button>
                    <button class="btn-primary" data-action="confirm-video-type-switch" ${switchState.saving ? 'disabled' : ''}>${switchState.saving ? i18nT('status_switching_ellipsis', '切换中…') : (switchingToVideo ? i18nT('btn_switch_to_video', '切换为视频模式') : i18nT('btn_switch_to_dh', '切换为对口型'))}</button>
                </footer>
            </div>
        </div>`;
}

function renderVideoBatchConfirmDialog() {
    const confirmState = state.videoBatchConfirm || {};
    if (!confirmState.open) return '';
    const estimate = confirmState.estimate || null;
    const busy = confirmState.loading || confirmState.submitting;

    let bodyHtml;
    let confirmLabel = i18nT('btn_confirm_generate', '确认生成');
    if (confirmState.loading) {
        bodyHtml = `<p><span class="spinner">${icon('loading', 16)}</span> ${i18nT('msg_estimating_cost', '正在估算算力费用…')}</p>`;
    } else if (estimate && estimate.scene_count > 0) {
        // 按「类型 + 时长档位 + 单价」分组聚合明细，如：5 秒档 38 算力 × 2 个
        const groups = new Map();
        let unpricedCount = 0;
        for (const item of estimate.items || []) {
            if (item.power == null) {
                unpricedCount += 1;
                continue;
            }
            const typeLabel = item.video_type === 'digital_human' ? i18nT('video_type_dh', '对口型') : `${item.duration ?? '?'} ${i18nT('label_duration_tier', '秒档')}`;
            const key = `${typeLabel}|${item.power}`;
            groups.set(key, { typeLabel, power: item.power, count: (groups.get(key)?.count || 0) + 1 });
        }
        const lines = [...groups.values()].map(g =>
            `<li>${escapeHtml(g.typeLabel)}：${g.power} ${i18nT('computing_power_label', '算力')} × ${g.count} ${i18nT('label_count_unit', '个')} = ${g.power * g.count} ${i18nT('computing_power_label', '算力')}</li>`
        ).join('');
        bodyHtml = `
            <p>${i18nT('msg_will_generate_video_for', '将为')} <strong>${estimate.scene_count}</strong> ${i18nT('label_scenes_video_suffix', '个分镜生成视频：')}</p>
            <ul style="margin:8px 0; padding-left:20px; font-size:13px; line-height:1.8;">${lines}</ul>
            ${unpricedCount ? `<p style="color:#b45309; font-size:13px;">${unpricedCount} ${i18nT('msg_scenes_estimate_failed', '个分镜估价失败')}${i18nT('msg_actual_charge_prevails', '，以实际扣费为准。')}</p>` : ''}
            <p style="font-weight:600;">${i18nT('label_estimated_deduct', '预计扣减')}${i18nT('computing_power_label', '算力')}：${estimate.total_power}</p>`;
        confirmLabel = `${i18nT('btn_confirm_generate', '确认生成')}（${i18nT('label_estimated_deduct', '预计扣减')} ${estimate.total_power} ${i18nT('computing_power_label', '算力')}）`;
    } else {
        const fallbackCount = getAutoVideoCompleteSummary().missingCount;
        bodyHtml = `
            <p style="color:#b45309;">${i18nT('msg_cost_estimate_failed', '费用预估失败')}${confirmState.error ? `：${escapeHtml(confirmState.error)}` : ''}${i18nT('msg_actual_charge_prevails', '，以实际扣费为准。')}</p>
            <p>${i18nT('msg_will_generate_video_for', '将为')} <strong>${fallbackCount}</strong> ${i18nT('label_scenes_video_suffix_dot', '个分镜生成视频。')}</p>`;
    }

    return `
        <div class="modal-overlay" data-modal="video-batch-confirm">
            <div class="edit-dialog video-type-switch-dialog" role="dialog" aria-modal="true" aria-labelledby="video-batch-confirm-title">
                <header>
                    <h2 id="video-batch-confirm-title">${state.videoImageMode === 'multi_reference' ? i18nT('title_ref_batch_video_confirm', '全能参考逐个生成视频确认') : i18nT('title_batch_video_confirm', '逐个生成视频确认')}</h2>
                    <button type="button" data-action="cancel-video-batch-submit" ${busy ? 'disabled' : ''}>${icon('close', 18)}</button>
                </header>
                <div class="video-type-switch-dialog-body">${bodyHtml}</div>
                <footer class="dialog-footer">
                    <button class="btn-ghost" data-action="cancel-video-batch-submit" ${busy ? 'disabled' : ''}>${i18nT('btn_cancel', '取消')}</button>
                    <button class="btn-primary" data-action="confirm-video-batch-submit" ${busy ? 'disabled' : ''}>${confirmState.submitting ? i18nT('status_submitting', '提交中…') : escapeHtml(confirmLabel)}</button>
                </footer>
            </div>
        </div>`;
}

function renderGenerateProgressDialog() {
    if (!state.showGenerateProgressDialog) return '';
    const steps = state.generateProgressSteps || [];
    const error = state.generateProgressError || '';
    const rawProgress = Number(state.generateProgressPercent);
    const progressPercent = Number.isFinite(rawProgress)
        ? Math.round(Math.max(0, Math.min(100, rawProgress)))
        : 0;
    const progressMessage = state.generateProgressMessage || i18nT('msg_processing_task', '正在处理任务');
    const stepHtml = steps.map((step) => {
        let cls = step.status || 'pending';
        // 失败/暂停后：running 不得继续转圈，降级为 failed 并显示停止图标
        if (cls === 'running' && error) {
            cls = 'failed';
        }
        let iconHtml;
        let statusText;
        if (cls === 'completed') {
            iconHtml = icon('success', 16);
            statusText = i18nT('status_step_done', '执行完毕');
        } else if (cls === 'running') {
            iconHtml = `<span class="spinner">${icon('loading', 16)}</span>`;
            statusText = i18nT('status_step_running', '执行中');
        } else if (cls === 'failed') {
            iconHtml = icon('stop', 16);
            statusText = i18nT('status_step_stopped', '已停止');
        } else {
            iconHtml = icon('circle', 16);
            statusText = i18nT('status_step_pending', '待开始执行');
        }
        return `
            <div class="progress-step ${cls}">
                <div class="progress-step-icon">${iconHtml}</div>
                <div class="progress-step-name">${escapeHtml(step.name)}</div>
                <div class="progress-step-status ${cls}">${statusText}</div>
            </div>`;
    }).join('');

    const footer = error
        ? `<div class="generate-progress-footer">
            <button class="btn-ghost" data-action="close-generate-progress">${i18nT('btn_close', '关闭')}</button>
            <button class="btn-primary" data-action="retry-generate-progress">${i18nT('btn_retry', '重试')}</button>
           </div>`
        : '';

    return `
        <div class="modal-overlay" data-modal="generate-progress" data-dismissible="${error ? 'true' : 'false'}">
            <div class="export-dialog generate-progress-dialog">
                <header>
                    <h2>${error ? i18nT('title_scene_gen_stopped', '分镜生成已停止') : i18nT('title_generating_scenes', '正在生成分镜...')}</h2>
                    <button data-action="close-generate-progress"
                        title="${error ? i18nT('btn_close', '关闭') : i18nT('title_minimize_bg', '最小化（任务在后台继续运行）')}"
                        aria-label="${error ? i18nT('btn_close', '关闭') : i18nT('aria_minimize_bg', '最小化，任务在后台继续运行')}">${icon('close', 18)}</button>
                </header>
                <div class="generate-progress-summary">
                    <div class="generate-progress-meta">
                        <span class="generate-progress-message">${escapeHtml(progressMessage)}</span>
                        <strong class="generate-progress-percent">${progressPercent}%</strong>
                    </div>
                    <div class="generate-progress-track" role="progressbar"
                         aria-label="${i18nT('aria_task_progress', '任务总体进度')}" aria-valuemin="0" aria-valuemax="100"
                         aria-valuenow="${progressPercent}">
                        <div class="generate-progress-fill" style="width: ${progressPercent}%"></div>
                    </div>
                </div>
                <div class="progress-steps">
                    ${stepHtml}
                </div>
                ${error ? `<div class="generate-progress-error">${escapeHtml(error)}</div>` : ''}
                ${footer}
            </div>
        </div>`;
}

// ==================== 分区刷新 refresh(regions) ====================

/**
 * 世界内首建：视频比例确认门禁弹窗。
 * 确认前不 create、不进入编辑器、不弹拆分框。
 */
function renderRatioConfirmDialog() {
    if (!state.showRatioConfirmDialog && !state.ratioGateActive) return '';
    const busy = !!state.isCreatingStoryboard;
    const selected = state.pendingCreateRatio === '9:16' ? '9:16' : '16:9';
    const err = state.ratioConfirmError
        ? `<p class="dialog-error sb-ratio-confirm-error">${escapeHtml(state.ratioConfirmError)}</p>`
        : '';
    const option = (value, label, iconClass) => {
        const checked = selected === value;
        return `
            <label class="sb-ratio-option ${checked ? 'checked' : ''}" data-action="select-create-ratio" data-ratio="${value}">
                <input type="radio" name="storyboardCreateRatio" value="${value}" ${checked ? 'checked' : ''} ${busy ? 'disabled' : ''}>
                <div class="sb-ratio-icon ${iconClass}"></div>
                <div class="sb-ratio-text">
                    <span class="sb-ratio-value">${value}</span>
                    <span class="sb-ratio-label">${label}</span>
                </div>
            </label>`;
    };
    return `
        <div class="modal-overlay sb-ratio-gate-overlay" data-modal="ratio-confirm" data-dismissible="false">
            <div class="export-dialog sb-ratio-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="sb-ratio-confirm-title">
                <header>
                    <h2 id="sb-ratio-confirm-title">${i18nT('title_select_ratio', '选择视频比例')}</h2>
                </header>
                <div class="empty-note">
                    ${i18nT('msg_ratio_gate_hint', '本世界尚无故事板，请先选择视频画幅后再继续。后续新建的其它集将自动继承该比例。错误的比例会导致分镜构图与生成结果全部错误。')}
                    ${err}
                </div>
                <div class="sb-ratio-options">
                    ${option('16:9', i18nT('label_landscape', '横屏'), 'sb-ratio-icon-landscape')}
                    ${option('9:16', i18nT('label_portrait', '竖屏'), 'sb-ratio-icon-portrait')}
                </div>
                <div class="dialog-actions sb-ratio-confirm-actions">
                    <button type="button" class="btn-secondary" data-action="cancel-create-ratio" ${busy ? 'disabled' : ''}>${i18nT('btn_cancel', '取消')}</button>
                    <button type="button" class="btn-primary" data-action="confirm-create-ratio" ${busy ? 'disabled' : ''}>
                        ${busy ? i18nT('status_creating', '创建中…') : i18nT('btn_confirm_create', '确认并创建')}
                    </button>
                </div>
            </div>
        </div>`;
}

function renderModalsHtml() {
    return [
        renderRatioConfirmDialog(),
        renderGenerateFromScriptDialog(),
        renderGenerateProgressDialog(),
        renderPowerLogsDialog(),
        renderRechargeDialog(),
        renderMentionPopup(),
        renderModelConfigModal(),
        renderGlobalStyleDialog(),
        renderSceneEditDialog(),
        renderVideoTypeSwitchDialog(),
        renderVideoBatchConfirmDialog(),
        renderEmoVecEditorDialog(),
    ].join('');
}

/** 用一段 HTML（单根节点）替换现有节点；返回新节点或 null */
function replaceElWithHtml(el, html) {
    if (!el || !html) return null;
    const tmp = document.createElement('div');
    tmp.innerHTML = html.trim();
    const next = tmp.firstElementChild;
    if (!next) return null;
    el.replaceWith(next);
    return next;
}

function normalizeRegions(regions) {
    if (regions == null || regions === 'all') {
        return new Set(['all']);
    }
    const list = Array.isArray(regions) ? regions : [regions];
    const set = new Set();
    list.forEach((r) => {
        if (r == null || r === '') return;
        if (r === 'all') set.add('all');
        else set.add(r);
    });
    if (set.size === 0) set.add('all');
    return set;
}

/**
 * 播放占用主预览时禁止拆 preview：补丁非媒体区。
 */
export function softRefreshUiWhilePreviewBusy() {
    patchAgentChatLog();
    patchHeaderPower();
    const scene = getCurrentScene();
    if (scene) updateCurrentSceneDetail(scene);
    updateTimelineProgress();
    return true;
}

/** 只刷新 header 算力数字 */
export function patchHeaderPower() {
    const el = document.querySelector('.computing-power-display .power-value');
    if (!el) return false;
    const power = state.computingPower;
    const powerText = formatPowerDisplay(power);
    el.textContent = powerText;
    const btn = el.closest('.computing-power-display');
    if (btn) {
        const level = getPowerLevelClass(power);
        btn.className = `computing-power-display ${level}`;
    }
    return true;
}

/** 只刷新分镜助手对话列表（Agent SSE 高频路径） */
export function patchAgentChatLog() {
    const dock = document.querySelector('.ai-chat-dock');
    const host = (dock && dock.querySelector('.agent-chat-log'))
        || document.querySelector('.agent-chat-log');
    const html = renderAgentMessages();
    if (!html) {
        if (host) host.remove();
        return Boolean(dock || host);
    }
    const tmp = document.createElement('div');
    tmp.innerHTML = html;
    const next = tmp.firstElementChild;
    if (!next) return false;
    if (host) {
        const wasAtBottom = (host.scrollHeight - host.scrollTop - host.clientHeight) < 48;
        host.replaceWith(next);
        if (wasAtBottom || isSceneAgentRunning(state.currentSceneId)) {
            next.scrollTop = next.scrollHeight;
        }
        return true;
    }
    if (dock) {
        dock.insertBefore(next, dock.firstChild);
        next.scrollTop = next.scrollHeight;
        return true;
    }
    return false;
}

/** 整块刷新分镜助手（历史 + 输入区），不碰主预览 */
export function patchAgentPanel() {
    const section = document.querySelector('.ai-chat-section');
    if (!section) return false;
    const html = renderAiPanel();
    const patched = Boolean(replaceElWithHtml(section, html));
    if (patched) syncChatMentionChips();
    return patched;
}

/** 整块 header（含集数选择器等） */
export function patchHeader() {
    const header = document.querySelector('.app-shell > header.header, .app-shell > .header, header.header');
    if (!header) return false;
    return Boolean(replaceElWithHtml(header, renderHeader()));
}

/**
 * 捕获容器内焦点，便于 patch 后恢复（避免编辑提示词/台词时光标丢失）。
 * @returns {{ selector: string, start: number, end: number } | null}
 */
function captureFocusIn(container) {
    const ae = document.activeElement;
    if (!container || !ae || !container.contains(ae)) return null;
    if (!(ae instanceof HTMLInputElement || ae instanceof HTMLTextAreaElement || ae instanceof HTMLSelectElement)) {
        return null;
    }
    // 用稳定属性拼选择器
    let selector = ae.tagName.toLowerCase();
    if (ae.id) selector = `#${CSS.escape ? CSS.escape(ae.id) : ae.id}`;
    else if (ae.name) selector += `[name="${ae.name}"]`;
    else if (ae.dataset) {
        const keys = Object.keys(ae.dataset);
        for (const k of keys) {
            const attr = `data-${k.replace(/[A-Z]/g, m => `-${m.toLowerCase()}`)}`;
            const val = ae.getAttribute(attr);
            if (val != null) {
                selector += `[${attr}="${String(val).replace(/"/g, '\\"')}"]`;
                break;
            }
        }
    }
    if (ae.className && typeof ae.className === 'string') {
        const cls = ae.className.trim().split(/\s+/).filter(Boolean)[0];
        if (cls && !ae.id) selector += `.${CSS.escape ? CSS.escape(cls) : cls}`;
    }
    const start = typeof ae.selectionStart === 'number' ? ae.selectionStart : 0;
    const end = typeof ae.selectionEnd === 'number' ? ae.selectionEnd : start;
    return { selector, start, end, value: ae.value };
}

function restoreFocusIn(container, snap) {
    if (!container || !snap) return;
    let el = null;
    try {
        el = container.querySelector(snap.selector);
    } catch {
        el = null;
    }
    if (!el || typeof el.focus !== 'function') return;
    el.focus({ preventScroll: true });
    if (typeof el.setSelectionRange === 'function' && snap.value === el.value) {
        try {
            el.setSelectionRange(snap.start, snap.end);
        } catch {
            // ignore
        }
    }
}

export function updateSceneDurationInput(scene) {
    if (!scene || Number(scene.id) !== Number(state.currentSceneId)) return false;
    const input = document.querySelector('[data-scene-duration-input]');
    if (!input || Number(input.dataset.sceneId) !== Number(scene.id)) return false;
    if (document.activeElement === input || input.disabled) return false;
    input.value = formatSceneDurationInput(scene.duration);
    syncSceneDurationOptions(input.closest('[data-scene-duration-combobox]'), scene.duration);
    applySceneDurationLimit(input, scene);
    return true;
}

/** 仅刷左栏工作台（标题/Tab/画面|对话），不碰助手，保留滚动与焦点 */
export function patchLeftWorkspace() {
    const aside = document.querySelector('.main-layout > .left-sidebar');
    if (!aside) return false;
    const content = aside.querySelector('.sidebar-content');
    if (!content) return patchLeftSidebar();
    const scene = getCurrentScene();
    const scrollTop = content.scrollTop;
    const focusSnap = captureFocusIn(content);

    // 与 renderLeftSidebar 内 .sidebar-content 结构对齐
    const tabs = [
        ['scene', 'image', i18nT('tab_scene', '画面')],
        ['dialogue', 'mic', i18nT('tab_dialogue', '对话')],
    ].map(([key, iconName, label]) => `
        <button class="tab-btn ${state.activeTab === key ? 'active' : ''}" data-tab="${key}">
            ${icon(iconName, 16)} ${label}
        </button>`).join('');
    const actTag = (() => {
        if (!scene || !scene.groupId) return '';
        const numStr = String(scene.groupId).replace(/^grp_?0*/i, '');
        const num = parseInt(numStr, 10);
        if (!Number.isFinite(num) || num <= 0) return '';
        return `<span class="act-tag">${i18nT('label_act', '幕')}${String(num).padStart(2, '0')}</span>`;
    })();
    content.innerHTML = `
        <div class="project-info">
            <div class="project-brand">
                ${actTag}
                <div class="brand-icon">${scene ? escapeHtml(scene.title) : i18nT('label_scene_word', '分镜')}</div>
                <span>${i18nT('label_storyboard_workbench', '分镜工作台')}</span>
            </div>
        </div>
        <div class="tab-nav">${tabs}</div>
        ${renderTabs(scene)}`;
    content.scrollTop = scrollTop;
    restoreFocusIn(content, focusSnap);
    return true;
}

/** 左栏整块（工作台 + 助手）；切镜时用 */
export function patchLeftSidebar() {
    const aside = document.querySelector('.main-layout > .left-sidebar');
    if (!aside) return false;
    const scene = getCurrentScene();
    const scrollEl = aside.querySelector('.sidebar-content');
    const scrollTop = scrollEl ? scrollEl.scrollTop : 0;
    const focusSnap = captureFocusIn(aside);
    const agentScroll = aside.querySelector('.agent-chat-log')?.scrollTop ?? null;
    const next = replaceElWithHtml(aside, renderLeftSidebar(scene));
    if (next) {
        const sc = next.querySelector('.sidebar-content');
        if (sc) sc.scrollTop = scrollTop;
        const log = next.querySelector('.agent-chat-log');
        if (log && agentScroll != null) log.scrollTop = agentScroll;
        restoreFocusIn(next, focusSnap);
    }
    return Boolean(next);
}

/**
 * 同步时间轴/Grid 选中态（不重建节点）。
 */
export function syncTimelineSelectionActive() {
    const id = state.currentSceneId;
    document.querySelectorAll('.scene-timeline-thumb.active').forEach((n) => n.classList.remove('active'));
    document.querySelectorAll('.storyboard-card.active').forEach((n) => n.classList.remove('active'));
    if (id == null) return false;
    const thumb = document.querySelector(`.scene-timeline-thumb[data-scene="${id}"]`);
    if (thumb) thumb.classList.add('active');
    const card = document.querySelector(`.storyboard-card[data-scene="${id}"]`);
    if (card) card.classList.add('active');
    updatePlayheadPosition({ followScroll: false });
    return true;
}

/**
 * 重建时间轴 list（不碰 preview-wrapper）。用于增删分镜。
 */
export function patchTimelineListStructure() {
    if (state.viewMode === 'grid') return false;
    const list = document.querySelector('.scene-timeline-list');
    if (!list) return false;
    const scrollLeft = list.scrollLeft;
    const sig = scenesStructureSig();
    list.innerHTML = renderTimelineListInner();
    list.dataset.scenesSig = sig;
    applyTimelineRatioVars(list, state.workflowRatio || '16:9');
    list.scrollLeft = scrollLeft;
    // 写入各 thumb 的 mediaSig，避免下一轮 updateSceneThumb 误判重复刷
    (state.scenes || []).forEach((sc) => {
        const thumbBtn = document.querySelector(`.scene-timeline-thumb[data-scene="${sc.id}"]`);
        if (!thumbBtn) return;
        thumbBtn.dataset.mediaSig = sceneThumbMediaSig(sc);
    });
    updateAutoCompleteHeader();
    updatePlayheadPosition({ followScroll: false });
    return true;
}

/**
 * 重建 Grid 卡片区（grid 模式无中央 preview）。
 */
export function patchGridStructure() {
    if (state.viewMode !== 'grid') return false;
    const grid = document.querySelector('.storyboard-grid');
    if (!grid) return false;
    const scrollTop = grid.scrollTop;
    const sig = scenesStructureSig();
    grid.innerHTML = renderGridInner();
    grid.dataset.scenesSig = sig;
    grid.scrollTop = scrollTop;
    (state.scenes || []).forEach((sc) => {
        const cell = document.querySelector(`.storyboard-card[data-scene="${sc.id}"]`)?.closest('.storyboard-grid-cell');
        if (!cell) return;
        cell.dataset.mediaSig = sceneThumbMediaSig(sc);
        cell.dataset.sceneId = String(sc.id);
    });
    updateAutoCompleteHeader();
    return true;
}

/**
 * 中栏：仅 viewMode 切换（timeline↔grid）时需要整块替换。
 * 若仅是分镜集合变化，应走 TIMELINE_LIST / GRID 结构 patch，避免拆 preview。
 */
export function patchCenter() {
    const main = document.querySelector('.main-layout > .center-panel');
    if (!main) return false;
    if (isPreviewMediaBusy()) return false;
    const scene = getCurrentScene();
    const list = main.querySelector('.scene-timeline-list');
    const scrollLeft = list ? list.scrollLeft : 0;
    const grid = main.querySelector('.storyboard-grid');
    const scrollTop = grid ? grid.scrollTop : 0;
    const oldKey = previewMediaKey(main.querySelector('.preview-media'));
    // 同 viewMode 且仅结构变化：优先结构 patch，保留 preview 节点
    const hasTimeline = Boolean(list);
    const hasGrid = Boolean(grid);
    const wantGrid = state.viewMode === 'grid';
    if (wantGrid && hasGrid) {
        return patchGridStructure();
    }
    if (!wantGrid && hasTimeline) {
        // 保留 preview-wrapper，只换 timeline 列表
        const ok = patchTimelineListStructure();
        patchTimelineChrome();
        return ok;
    }
    // viewMode 与 DOM 不一致（真正切换视图）
    const next = replaceElWithHtml(main, renderCenter(scene));
    if (next) {
        attachPreviewMediaTransition(next.querySelector('.preview-media'), oldKey);
        const list2 = next.querySelector('.scene-timeline-list');
        if (list2) {
            list2.scrollLeft = scrollLeft;
            applyTimelineRatioVars(list2, state.workflowRatio || '16:9');
        }
        const grid2 = next.querySelector('.storyboard-grid');
        if (grid2) grid2.scrollTop = scrollTop;
        bindPreviewCanvasObserver();
        updatePlayheadPosition({ followScroll: false });
    }
    return Boolean(next);
}

/** 右侧候选区签名。取消标记和图片/视频任务状态变化也要触发重绘。 */
function candidateSidebarSig(scene) {
    return [
        scene.id,
        scene.selectedFirstFrameId || '',
        scene.selectedVideoId || '',
        scene.firstFrameUrl || '',
        scene.videoUrl || '',
        JSON.stringify(state.sceneCandidates?.[scene.id] || null),
        JSON.stringify(state.candidateUploadsBySceneId?.[scene.id] || null),
        JSON.stringify(state.candidateDeletesBySceneId?.[scene.id] || null),
        JSON.stringify(state.sceneTaskCancelByToolId || null),
        scene.taskStatus?.first_frame ?? '',
        scene.taskStatus?.first_frame_ai_tool_id ?? '',
        scene.taskStatus?.video ?? '',
        scene.taskStatus?.video_ai_tool_id ?? '',
    ].join('|');
}

/** 右侧候选 */
export function patchCandidates() {
    const scene = getCurrentScene();
    if (!scene) return false;
    const rightSidebar = document.querySelector('.right-sidebar');
    if (!rightSidebar) return false;
    const tmp = document.createElement('div');
    tmp.innerHTML = renderRightSidebar(scene);
    const newAside = tmp.querySelector('.right-sidebar');
    if (!newAside) return false;
    const nextSig = candidateSidebarSig(scene);
    if (rightSidebar.dataset.candidateSig === nextSig) return true;
    rightSidebar.innerHTML = newAside.innerHTML;
    rightSidebar.dataset.candidateSig = nextSig;
    return true;
}

/**
 * 清掉预览区残留层：empty 状态字 / buffering 遮罩 / 多余 media。
 * 历史 bug：empty 不是 .preview-media，切到有图分镜时只 insert 不 remove → 中间残留「等待…」等文案。
 * stage / caption / subtitle 外壳保留。
 */
function clearPreviewMediaLayers(wrapper) {
    if (!wrapper) return;
    // preview-media-stack 含 img + 涂色工具条，需整层移除
    wrapper.querySelectorAll(
        '.preview-media-stack, .preview-media, .preview-empty, .preview-buffering, .preview-image-toolbar'
    ).forEach((node) => {
        try {
            node.remove();
        } catch {
            // ignore
        }
    });
    const sub = wrapper.querySelector('.preview-subtitle');
    if (sub) {
        sub.hidden = true;
        const inner = sub.querySelector('.preview-subtitle-text') || sub;
        inner.textContent = '';
    }
}

/**
 * 主预览局部更新：busy 时只改 caption；否则优先改 src，必要时换媒体子节点。
 */
export function patchPreview(scene, options = {}) {
    const { force = false } = options;
    const wrapper = document.querySelector('.preview-wrapper');
    if (!wrapper || !scene) return false;

    const stage = ensurePreviewStage(wrapper);
    const mount = stage || wrapper;

    const previewMedia = choosePreviewMedia(scene);
    const nextKey = previewMedia.kind === 'video'
        ? `VIDEO|${previewMedia.url}`
        : (previewMedia.kind === 'image' ? `IMG|${previewMedia.url}` : '');
    const media = wrapper.querySelector('.preview-media');
    const oldKey = previewMediaKey(media);
    // 是否存在 empty/buffering 残留（即使已有 media 也要清）
    const hasStaleOverlay = Boolean(
        wrapper.querySelector('.preview-empty, .preview-buffering')
    );

    const setCaption = () => {
        const captionEl = wrapper.querySelector('.preview-caption');
        if (!captionEl) return;
        const strong = captionEl.querySelector('strong');
        const span = captionEl.querySelector('span');
        if (strong) strong.textContent = scene.title || '';
        if (span) span.textContent = scene.durationLabel || '';
    };

    if (isPreviewMediaBusy() && !force) {
        setCaption();
        return true;
    }

    // 切镜 force：始终清字幕残留
    if (force) {
        const sub = wrapper.querySelector('.preview-subtitle');
        if (sub) {
            sub.hidden = true;
            const inner = sub.querySelector('.preview-subtitle-text') || sub;
            inner.textContent = '';
        }
    }

    if (oldKey && nextKey && oldKey === nextKey && !force && !hasStaleOverlay) {
        setCaption();
        applyPreviewCanvas(wrapper);
        return true;
    }

    // 同类型优先改 src，避免销毁节点；但若有 empty 残留仍须清层
    if (
        media && media.tagName === 'VIDEO' && previewMedia.kind === 'video' && oldKey.startsWith('VIDEO|')
        && !hasStaleOverlay
    ) {
        const url = String(previewMedia.url).trim();
        if (media.getAttribute('src') !== url && media.src !== url) {
            media.src = url;
            try { media.load(); } catch { /* ignore */ }
        }
        setCaption();
        applyPreviewCanvas(wrapper);
        return true;
    }
    if (
        media && media.tagName === 'IMG' && previewMedia.kind === 'image'
        && oldKey.startsWith('IMG|') && !hasStaleOverlay
    ) {
        const url = String(previewMedia.url).trim();
        if (media.getAttribute('src') !== url) media.src = url;
        setCaption();
        applyPreviewCanvas(wrapper);
        return true;
    }

    // 类型变化 / empty↔媒体 / 有残留层：整层替换媒体区，挂到 stage 内、subtitle 前
    clearPreviewMediaLayers(wrapper);
    const html = mediaFrame(scene);
    const tmp = document.createElement('div');
    tmp.innerHTML = html.trim();
    const newMedia = tmp.firstElementChild;
    if (!newMedia) return false;
    const subEl = mount.querySelector('.preview-subtitle');
    if (subEl) {
        mount.insertBefore(newMedia, subEl);
    } else {
        mount.appendChild(newMedia);
    }
    if (!mount.querySelector('.preview-subtitle')) {
        const sub = document.createElement('div');
        sub.className = 'preview-subtitle';
        sub.hidden = true;
        sub.innerHTML = '<span class="preview-subtitle-text"></span>';
        mount.appendChild(sub);
    }
    if (!wrapper.querySelector('.preview-caption')) {
        const cap = document.createElement('div');
        cap.className = 'preview-caption';
        cap.innerHTML = `<strong></strong><span></span>`;
        wrapper.appendChild(cap);
    }
    setCaption();
    attachPreviewMediaTransition(wrapper.querySelector('.preview-media'), oldKey);
    applyPreviewCanvas(wrapper);
    return true;
}

const MODAL_SCROLL_SELECTORS = ['.generate-from-script-dialog .gfs-body'];

/** 拆分弹窗：只切换分镜图生成模式卡片的选中态，避免整窗重建把滚动拉回顶部。 */
export function syncSequenceModeIntroCards(root = document) {
    const selected = state.autoImageSequenceMode;
    root.querySelectorAll('[data-action="set-auto-image-sequence-mode"]').forEach((card) => {
        card.classList.toggle('active', card.dataset.autoImageSequenceMode === selected);
    });
}

/** 弹层容器：不碰 app-shell */
export function syncModals() {
    const app = document.getElementById('app');
    if (!app) return false;
    let host = app.querySelector('[data-region="modals"]');
    if (!host) {
        host = document.createElement('div');
        host.dataset.region = 'modals';
        host.className = 'storyboard-modals';
        app.appendChild(host);
    }
    const savedScrolls = MODAL_SCROLL_SELECTORS.map((selector) => {
        const el = host.querySelector(selector);
        return el ? { selector, top: el.scrollTop, left: el.scrollLeft } : null;
    }).filter(Boolean);
    host.innerHTML = renderModalsHtml();
    savedScrolls.forEach(({ selector, top, left }) => {
        const el = host.querySelector(selector);
        if (!el) return;
        el.scrollTop = top;
        el.scrollLeft = left;
    });
    if (state.showMentionPopup) highlightMentionActive();
    return true;
}

function patchTimelineChrome() {
    updateTimelineProgress();
    // 字幕设置区（齿轮 + 面板）整体重挂：面板开合只走 timelineChrome，
    // 不重挂的话 state 已翻转但 DOM 不变，表现为点击齿轮无反应
    const settings = document.querySelector('.timeline-progress-row .subtitle-settings');
    if (settings) settings.outerHTML = renderSubtitleSettingsHtml();
    // 字幕勾选（action 名称为 toggle-subtitle）
    const cb = document.querySelector(
        '.timeline-progress-row input[type="checkbox"][data-action="toggle-subtitle"]'
    );
    if (cb) cb.checked = Boolean(state.subtitleEnabled);
    return true;
}

/**
 * 时间轴 list / grid：
 * - 分镜 id 序列未变：单卡 thumb + 选中态
 * - 序列变了（增删/插镜）：结构重建，**不**拆 preview
 */
function patchTimelineListOrGrid() {
    const sig = scenesStructureSig();
    if (state.viewMode === 'grid') {
        const grid = document.querySelector('.storyboard-grid');
        if (!grid) return patchCenter();
        if (grid.dataset.scenesSig !== sig) {
            return patchGridStructure();
        }
        let n = 0;
        (state.scenes || []).forEach((sc) => {
            if (updateSceneThumb(sc)) n += 1;
        });
        syncTimelineSelectionActive();
        updateAutoCompleteHeader();
        return n >= 0;
    }

    const list = document.querySelector('.scene-timeline-list');
    if (!list) {
        // 当前可能是 grid 或壳未齐
        if (document.querySelector('.storyboard-grid')) return patchGridStructure();
        return false;
    }
    if (list.dataset.scenesSig !== sig) {
        return patchTimelineListStructure();
    }
    applyTimelineRatioVars(list, state.workflowRatio || '16:9');
    let n = 0;
    (state.scenes || []).forEach((sc) => {
        if (updateSceneThumb(sc)) n += 1;
    });
    syncTimelineSelectionActive();
    updateAutoCompleteHeader();
    updatePlayheadPosition({ followScroll: false });
    return n >= 0;
}

/**
 * 分区刷新主入口。
 * @param {string|string[]|'all'} [regions='all']
 * @param {{ forcePreview?: boolean }} [options]
 */
export function refresh(regions = 'all', options = {}) {
    const app = document.getElementById('app');
    if (!app) return;

    if (state.error) {
        app.innerHTML = `<div class="storyboard-error"><h1>${i18nT('title_storyboard_open_failed', '故事板打开失败')}</h1><p>${escapeHtml(state.error)}</p><button class="btn-primary" data-route="script">${i18nT('btn_back_to_script', '剧本策划')}</button></div>`;
        return;
    }

    // 比例门禁：仅渲染确认弹窗，不进入完整编辑器
    if (state.ratioGateActive) {
        onDomWillRerender();
        app.innerHTML = `
            <div class="storyboard-ratio-gate">
                <div class="storyboard-loading">
                    <div class="loading-mark">智</div>
                    <div>${i18nT('msg_select_ratio_first', '请先选择视频比例…')}</div>
                </div>
            </div>
            <div class="storyboard-modals" data-region="modals">${renderRatioConfirmDialog()}</div>`;
        return;
    }

    const set = normalizeRegions(regions);
    const shellReady = Boolean(app.querySelector('.app-shell'));

    // 无壳或请求 all：全量（仍受 preview busy 保护）
    if (!shellReady || set.has('all')) {
        if (isPreviewMediaBusy() && !options.forcePreview) {
            softRefreshUiWhilePreviewBusy();
            // busy 时仍允许刷弹层（导出等）
            if (set.has(Region.MODAL) || set.has('all')) syncModals();
            return;
        }
        renderAppFull();
        return;
    }

    // 播放保护：剔除 PREVIEW；CENTER 会拆 preview，一并剔除
    if (isPreviewMediaBusy() && !options.forcePreview) {
        set.delete(Region.PREVIEW);
        set.delete(Region.CENTER);
    }

    const scene = getCurrentScene();
    for (const r of set) {
        switch (r) {
            case Region.HEADER_POWER:
                patchHeaderPower();
                break;
            case Region.HEADER:
                patchHeader();
                break;
            case Region.AGENT_LOG:
                patchAgentChatLog();
                break;
            case Region.AGENT_PANEL:
            case Region.AGENT_COMPOSER:
                patchAgentPanel();
                break;
            case Region.LEFT_SIDEBAR:
                patchLeftSidebar();
                break;
            case Region.SCENE_CHROME:
            case Region.LEFT_TABS:
            case Region.LEFT_TAB_BODY:
                // 只刷工作台，避免重挂助手导致输入框/历史被拆
                patchLeftWorkspace();
                break;
            case Region.CANDIDATES:
                patchCandidates();
                break;
            case Region.PREVIEW:
                patchPreview(scene, { force: Boolean(options.forcePreview) });
                break;
            case Region.CENTER:
                patchCenter();
                break;
            case Region.TIMELINE_CHROME:
                patchTimelineChrome();
                break;
            case Region.TIMELINE_LIST:
            case Region.GRID:
                patchTimelineListOrGrid();
                break;
            case Region.MODAL:
                syncModals();
                break;
            default:
                break;
        }
    }
}

/** 兼容旧名：等价 refresh('all') */
export function renderApp() {
    refresh('all');
}

/** 真正的整页重建（仅 refresh all / 首屏 / 错误恢复） */
function renderAppFull() {
    const app = document.getElementById('app');
    const scene = getCurrentScene();
    if (!app) return;

    onDomWillRerender();

    const scrollSelectors = [
        { selector: '.scene-timeline-list', prop: 'scrollLeft' },
        { selector: '.storyboard-grid', prop: 'scrollTop' },
        { selector: '.right-sidebar', prop: 'scrollTop' },
        { selector: '.sidebar-content', prop: 'scrollTop' },
        { selector: '.agent-chat-log', prop: 'scrollTop' },
    ];
    const savedScrolls = [];
    scrollSelectors.forEach(({ selector, prop }) => {
        const el = document.querySelector(selector);
        if (el) savedScrolls.push({ selector, prop, value: el[prop] });
    });
    const prevAgentLog = document.querySelector('.agent-chat-log');
    const agentLogWasAtBottom = prevAgentLog
        ? (prevAgentLog.scrollHeight - prevAgentLog.scrollTop - prevAgentLog.clientHeight) < 48
        : true;

    const oldPreviewKey = previewMediaKey(document.querySelector('.preview-media'));

    app.innerHTML = `
        <div class="app-shell">
            ${renderHeader()}
            <div class="main-layout">
                ${renderLeftSidebar(scene)}
                ${renderCenter(scene)}
                ${renderRightSidebar(scene)}
            </div>
        </div>
        <div class="storyboard-modals" data-region="modals">${renderModalsHtml()}</div>`;

    attachPreviewMediaTransition(app.querySelector('.preview-media'), oldPreviewKey);
    // 语言切换器为单例 DOM，全量重建后移动到新 header 槽位
    ensureLanguageSwitcher();
    // 时间轴比例 + 主预览逻辑画布
    applyTimelineRatioVars(
        app.querySelector('.scene-timeline-list'),
        state.workflowRatio || '16:9'
    );
    bindPreviewCanvasObserver();
    syncChatMentionChips();

    requestAnimationFrame(() => {
        savedScrolls.forEach(({ selector, prop, value }) => {
            const el = document.querySelector(selector);
            if (el) el[prop] = value;
        });
        const agentLog = document.querySelector('.agent-chat-log');
        if (agentLog && (isSceneAgentRunning(state.currentSceneId) || agentLogWasAtBottom) && state.agentChatHistoryOpen !== false) {
            agentLog.scrollTop = agentLog.scrollHeight;
        }
        updatePlayheadPosition({ followScroll: false });
        applyPreviewCanvas();
    });
}

// ==================== 局部更新 API（供 polling 局部刷新，避免全量重建抢焦点/抖动）====================
// 设计原则：只更新由 applyTaskStatus 真正改动的区域；保留用户正在交互的控件（输入框焦点、滚动位置）。

// 生成单个分镜的时间线缩略图按钮 innerHTML（不含外层 button）。
function renderTimelineThumbInner(scene) {
    const statusClass = getFirstFrameDisplayStatus(scene) === 'ready'
        ? ''
        : ' has-first-frame-status';
    return `${renderTimelineMediaFrame(scene)}
                    <div class="scene-timeline-id-badge${statusClass}">${escapeHtml(scene.title)}</div>
                    <div class="scene-timeline-meta">${icon('play', 14)} <b>${escapeHtml(scene.durationLabel)}</b></div>`;
}

// 生成单个分镜的 grid 卡片 outerHTML（cell 整块，与 renderGridInner 一致）。
function renderStoryboardCardOuter(scene) {
    const idx = state.scenes.indexOf(scene);
    const nextScene = idx >= 0 ? state.scenes[idx + 1] : null;
    return renderStoryboardCardCell(scene, nextScene);
}

// 生成单个 dialogue 行 outerHTML（供局部更新单条对话的 audio 控件，避免触碰其他正在编辑的行）。
// 需与 renderDialoguePanel 内的行模板保持一致。
function renderDialogueRowOuter(d) {
    const characterOptions = `<option value="">${i18nT('label_narration', '旁白')}</option>` + state.characters.map(c =>
        `<option value="${c.id}" ${d.characterId === c.id ? 'selected' : ''}>${escapeHtml(c.name)}</option>`
    ).join('');
    return `
            <div class="dialogue-row" data-dialogue-row data-dialogue-id="${d.id}">
                <select class="dialogue-character" data-dialogue-field="characterId">${characterOptions}</select>
                <textarea class="dialogue-text" data-dialogue-field="text" placeholder="${i18nT('placeholder_dialogue', '台词')}">${escapeHtml(d.text)}</textarea>
                <div class="dialogue-meta">
                    <label class="meta-field"><span class="meta-field-head">${i18nT('label_voice_speed', '语速')}<span class="field-value" data-field-display="speed">${Number(d.speed ?? 1).toFixed(1)}</span></span><input type="range" min="0.5" max="2" step="0.1" data-dialogue-field="speed" value="${d.speed ?? 1.0}"></label>
                    <label class="meta-field"><span class="meta-field-head">${i18nT('label_voice_volume', '音量')}<span class="field-value" data-field-display="volume">${parseInt(d.volume ?? 100, 10)}</span></span><input type="range" min="0" max="100" step="1" data-dialogue-field="volume" value="${d.volume ?? 100}"></label>
                </div>
                ${renderDialogueAudioBlock(d)}
                <div class="dialogue-actions">
                    ${renderDialogueEmoSummary(d)}
                    ${renderGenerateVoiceoverBtn(d)}
                    <button class="tool-button" data-action="save-dialogue" data-dialogue-id="${d.id}">${icon('success', 14)} ${i18nT('btn_save', '保存')}</button>
                    <button class="tool-button" data-action="delete-dialogue" data-dialogue-id="${d.id}">${icon('delete', 14)}</button>
                </div>
            </div>`;
}

function renderEmoVecEditorDialog() {
    const editor = state.emoVecEditor || {};
    if (!editor.open) return '';
    const values = Array.isArray(editor.values) ? editor.values : parseEmoVec(null);
    const sum = values.reduce((a, b) => a + Number(b || 0), 0);
    const valid = sum <= EMO_VEC_MAX_SUM + 1e-6;
    const autoAiOn = Boolean(state.serverFeatures?.dialogue_emotion_tts);
    const sliders = Array.from({ length: 8 }, (_, idx) => {
        const label = getEmoVecLabel(idx);
        const v = Number(values[idx] || 0);
        return `
            <div class="emo-vec-slider-row" data-emo-idx="${idx}">
                <div class="emo-vec-slider-head">
                    <span class="emo-vec-label">${escapeHtml(label)}</span>
                    <span class="emo-vec-value" data-emo-value="${idx}">${v.toFixed(2)}</span>
                </div>
                <input type="range" min="0" max="1.5" step="0.01"
                    value="${v}"
                    data-emo-slider="${idx}"
                    class="emo-vec-range" />
            </div>`;
    }).join('');
    const errHtml = editor.error
        ? `<div class="dialog-error">${escapeHtml(editor.error)}</div>`
        : '';
    const saveLabel = editor.saving ? i18nT('msg_saving_ellipsis', '保存中…') : i18nT('btn_save', '保存');
    return `
        <div class="modal-overlay" data-modal="emo-vec-editor">
            <div class="edit-dialog emo-vec-dialog" role="dialog" aria-modal="true" aria-labelledby="emo-vec-title">
                <header>
                    <h2 id="emo-vec-title">${i18nT('label_emo_vec_title', '配音情感向量')}</h2>
                    <button type="button" data-action="close-emo-vec-editor" title="${i18nT('btn_close', '关闭')}">${icon('close', 18)}</button>
                </header>
                <div class="emo-vec-body">
                    <p class="emo-vec-hint">
                        ${i18nT('hint_emo_vec_ctrl', '控制本句对白生成配音时的情感色彩（8 维，总和 ≤')} ${EMO_VEC_MAX_SUM}）。
                        ${i18nT('hint_emo_vec_save', '保存后再次「生成配音」将按此向量提交（企业版生效）。')}
                    </p>
                    <div class="emo-vec-enterprise-note ${autoAiOn ? 'is-active' : ''}">
                        ${autoAiOn
                            ? i18nT('hint_emo_ai_enabled', '当前环境已启用企业版能力：剧本拆分时 AI 可自动为对白填写情感向量。')
                            : `${i18nT('hint_emo_manual_note', '说明：所有用户均可查看与手动编辑。仅')}<strong>${i18nT('label_enterprise_edition', '企业版')}</strong>${i18nT('hint_emo_ai_auto_suffix', '支持在剧本拆分时由 AI 自动推断情感向量，并在自动配音中应用。')}`}
                    </div>
                    <div class="emo-vec-sliders">
                        ${sliders}
                    </div>
                    <div class="emo-vec-sum ${valid ? 'ok' : 'bad'}">
                        ${i18nT('label_total', '总和')}：<strong data-emo-sum>${sum.toFixed(2)}</strong> / ${EMO_VEC_MAX_SUM}
                        ${valid ? '' : `<span class="emo-vec-warn">${i18nT('msg_over_limit', ' 超出上限，请调低')}</span>`}
                    </div>
                    ${errHtml}
                </div>
                <footer class="dialog-footer">
                    <button type="button" class="btn-ghost" data-action="reset-emo-vec-editor">${i18nT('btn_reset', '清零')}</button>
                    <button type="button" class="btn-ghost" data-action="close-emo-vec-editor">${i18nT('btn_cancel', '取消')}</button>
                    <button type="button" class="btn-primary" data-action="save-emo-vec-editor"
                        ${editor.saving || !valid ? 'disabled' : ''}>${saveLabel}</button>
                </footer>
            </div>
        </div>`;
}


// ==================== 对外局部更新函数（polling 调用）====================

// 更新时间线/grid 中某分镜的缩略图。仅当该分镜在当前视图中存在时才更新。
// 返回 true 表示执行了更新。
export function updateSceneThumb(scene) {
    if (!scene) return false;
    let updated = false;
    const mediaSig = sceneThumbMediaSig(scene);

    // timeline 模式：替换 thumb 按钮内部内容（保留按钮本身，不破坏 active 态与滚动）
    const thumbBtn = document.querySelector(`.scene-timeline-thumb[data-scene="${scene.id}"]`);
    if (thumbBtn) {
        // 媒体签名未变时跳过 innerHTML，避免 img 重复加载导致「闪一下」
        if (thumbBtn.dataset.mediaSig === mediaSig) {
            updated = true;
        } else {
            thumbBtn.innerHTML = renderTimelineThumbInner(scene);
            thumbBtn.dataset.mediaSig = mediaSig;
            updated = true;
        }
    }

    // grid 模式：替换整张卡片（含缩略图/角标）
    const card = document.querySelector(`.storyboard-card[data-scene="${scene.id}"]`);
    if (card) {
        const cell = card.closest('.storyboard-grid-cell');
        if (cell) {
            if (cell.dataset.mediaSig === mediaSig && cell.dataset.sceneId === String(scene.id)) {
                updated = true;
            } else {
                cell.outerHTML = renderStoryboardCardOuter(scene);
                const nextCell = document.querySelector(`.storyboard-card[data-scene="${scene.id}"]`)?.closest('.storyboard-grid-cell');
                if (nextCell) {
                    nextCell.dataset.mediaSig = mediaSig;
                    nextCell.dataset.sceneId = String(scene.id);
                }
                updated = true;
            }
        }
    }
    return updated;
}

// 更新中央主预览 + 右侧候选网格。仅当 scene 为当前选中分镜时才更新。
// 返回 true 表示执行了更新。timeline 与 grid 两种模式都处理主预览（grid 模式主预览不存在则跳过）。
export function updateCurrentSceneDetail(scene) {
    if (!scene || scene.id !== state.currentSceneId) return false;
    let updated = false;

    // 中央主预览（仅 timeline 模式存在 .preview-wrapper）
    // 时间轴试看 / 原生 controls 播放中：禁止 innerHTML 拆掉 video（仅可改 caption 文本）
    const previewWrapper = document.querySelector('.preview-wrapper');
    const previewBusy = isPreviewMediaBusy();
    if (previewWrapper && previewBusy) {
        const captionEl = previewWrapper.querySelector('.preview-caption');
        if (captionEl) {
            const strong = captionEl.querySelector('strong');
            const span = captionEl.querySelector('span');
            if (strong) strong.textContent = scene.title || '';
            if (span) span.textContent = scene.durationLabel || '';
        }
        updated = true;
    } else if (previewWrapper && !previewBusy) {
        const oldKey = previewMediaKey(previewWrapper.querySelector('.preview-media'));
        const previewMedia = choosePreviewMedia(scene);
        const nextKey = previewMedia.kind === 'video'
            ? `VIDEO|${previewMedia.url}`
            : (previewMedia.kind === 'image' ? `IMG|${previewMedia.url}` : '');
        const captionEl = previewWrapper.querySelector('.preview-caption');
        const oldCaption = captionEl
            ? `${captionEl.querySelector('strong')?.textContent || ''}|${captionEl.querySelector('span')?.textContent || ''}`
            : '';
        const nextCaption = `${scene.title || ''}|${scene.durationLabel || ''}`;
        // 主媒体与标题未变：跳过重建，避免轮询导致主预览反复闪烁
        if (oldKey && nextKey && oldKey === nextKey && oldCaption === nextCaption) {
            applyPreviewCanvas(previewWrapper);
            updated = true;
        } else {
            // 走 patchPreview，保留 preview-stage 外壳与逻辑画布
            patchPreview(scene, { force: true });
            updated = true;
        }
    }

    // 右侧候选网格（无输入控件，整块替换安全；可用签名跳过无变化刷新）
    const rightSidebar = document.querySelector('.right-sidebar');
    if (rightSidebar) {
        const tmp = document.createElement('div');
        tmp.innerHTML = renderRightSidebar(scene);
        const newAside = tmp.querySelector('.right-sidebar');
        if (newAside) {
            const nextHtml = newAside.innerHTML;
            const nextSig = candidateSidebarSig(scene);
            if (rightSidebar.dataset.candidateSig !== nextSig) {
                rightSidebar.innerHTML = nextHtml;
                rightSidebar.dataset.candidateSig = nextSig;
            }
            updated = true;
        }
    }
    return updated;
}

// 更新某条 dialogue 行的 audio 控件（仅在当前选中分镜 + 对话 Tab 时）。
// 按行粒度替换，避免触碰用户正在编辑的其他行。返回 true 表示更新了。
export function updateDialogueRow(scene, dialogueId) {
    if (!scene || scene.id !== state.currentSceneId || state.activeTab !== 'dialogue') return false;
    const dialogue = (scene.dialogues || []).find(d => d.id === dialogueId);
    if (!dialogue) return false;
    const row = document.querySelector(`.dialogue-row[data-dialogue-id="${dialogueId}"]`);
    if (!row) return false;
    row.outerHTML = renderDialogueRowOuter(dialogue);
    return true;
}

// 局部刷新左侧「音频来源」面板（仅当前选中分镜 + 对话 Tab 时）。
// 配音落地（TTS 按钮禁用→可选）、后端音源翻转（audio_embedded 锁定）、
// 音色替换收尾都会改变面板状态；轮询局部刷新必须覆盖，否则高亮/禁用态陈旧。
// 签名防抖：面板渲染的全部输入未变时不重建 DOM，调用方可无脑调。
export function updateDialogueAudioSourcePanel(scene) {
    if (!scene || scene.id !== state.currentSceneId || state.activeTab !== 'dialogue') return false;
    const panel = document.querySelector('.dialogue-audio-source');
    if (!panel) return false;
    const hasVideo = Boolean(String(scene.videoUrl || '').trim());
    const sig = [
        scene.audioEmbedded ? 1 : 0,
        sceneHasDialogueAudio(scene.dialogues) ? 1 : 0,
        hasVideo ? 1 : 0,
        String(state.voiceReplaceBySceneId?.[scene.id]?.status || ''),
    ].join('|');
    if (panel.dataset.audioSig === sig) return false;
    const tmp = document.createElement('div');
    tmp.innerHTML = renderDialogueAudioSource(scene);
    const next = tmp.querySelector('.dialogue-audio-source');
    if (!next) return false;
    panel.replaceWith(next);
    return true;
}

// 刷新时间线进度行的总时长文本。
// getTotalDuration() 由各 scene.duration 求和得出，某分镜 duration 因音频完成同步而变化后，
// 进度行 span 不会随 updateSceneThumb/updateCurrentSceneDetail 自动重渲（仅全量 renderApp 才刷新），
// 因此需在轮询局部更新里显式调用本函数。返回 true 表示更新了。
export function updateTimelineProgress() {
    // 必须用 .timeline-time，禁止 `.timeline-progress-row span`：
    // 后者会命中 .play-btn 内 icon() 生成的 .sb-icon，把时间写进播放按钮。
    const span = document.querySelector('.timeline-progress-row .timeline-time');
    if (!span) return false;
    span.textContent = `${formatDuration(state.currentTime)} / ${formatDuration(getTotalDuration())}`;
    // duration 变化后重算 playhead 映射
    updatePlayheadPosition({ followScroll: false });
    return true;
}

export function updateAutoCompleteHeader() {
    let updated = false;
    const gridHeader = document.querySelector('.center-panel > .auto-complete-header');
    if (gridHeader && state.viewMode === 'grid') {
        gridHeader.outerHTML = renderAutoCompleteHeader(i18nT('title_storyboard_overview', '故事板总览'), renderGridHeaderActions());
        updated = true;
    }
    const timelineHeader = document.querySelector('.scene-timeline > .auto-complete-header');
    if (timelineHeader) {
        timelineHeader.outerHTML = renderAutoCompleteHeader(i18nT('title_scene_sequence', '分镜序列'));
        updated = true;
    }
    return updated;
}
