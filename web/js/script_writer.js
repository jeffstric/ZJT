        let sessionId = null;
        let isProcessing = false;
        let pendingVerificationId = null;
        let pendingVerificationData = null;
        let needsNewMessageDiv = false;
        let fullText = ''; // 全局变量，用于累积消息内容
        // 世界级默认模型（新会话种子）；本对话选中与之独立
        let worldDefaultModels = {
            llm: null,   // { model, model_id, vendor_id, name }
            image: null, // { task_id, name }
        };
        const urlParams = new URLSearchParams(window.location.search);
        
        // 全局参数：从URL获取并存储，供所有接口使用
        const USER_ID = urlParams.get('user_id');
        const WORLD_ID = urlParams.get('world_id');
        const WORKFLOW_ID = urlParams.get('workflow_id')
        // auth_token 从 localStorage 读取，不再从 URL 获取，避免敏感信息暴露
        const AUTH_TOKEN = localStorage.getItem('auth_token') || '';

        // 当前登录用户角色（'admin' 时世界侧栏展示全部用户世界，并可硬删除自己或他人的世界）
        let currentUserRole = null;

        // 拉取当前用户角色；失败保持 null（按普通用户处理，不影响主流程）
        async function loadCurrentUserRole() {
            try {
                const resp = await fetch('/api/user/role', {
                    headers: { 'Authorization': AUTH_TOKEN }
                });
                const data = await resp.json().catch(() => null);
                if (data && data.code === 0 && data.data) {
                    currentUserRole = data.data.role || null;
                }
            } catch (e) {
                console.warn('获取用户角色失败:', e);
            }
        }

        function isAdminUser() {
            return currentUserRole === 'admin';
        }

        // 纯转义走 web/js/escape.js。必须用 const 包一层，禁止 function 声明：
        // 非 module 脚本里 function escapeHtml 会挂到 window，覆盖权威实现并自递归爆栈。
        const escapeHtmlShared = window.escapeHtml;
        const escapeHtml = function (text) {
            return escapeHtmlShared(text).replace(/\n/g, '<br>');
        };
        const escapeHtmlAttr = window.escapeHtmlAttr;

        /**
         * ask_user 选项兼容归一化：后端理论上只下发字符串数组，但模型偶尔会返回
         * {"label": ..., "description": ...} 等对象，直接渲染会变成 [object Object]
         * （2026-09-26 事故）。这里统一提取可展示文案；取不到时返回空串，由调用方跳过。
         * @param {*} option 后端 options 数组中的单个元素
         * @returns {string}
         */
        const normalizeAskOption = function (option) {
            if (typeof option === 'string') return option.trim();
            if (option && typeof option === 'object') {
                const keys = ['label', 'option', 'text', 'value', 'name', 'title', 'content'];
                for (let i = 0; i < keys.length; i++) {
                    const value = option[keys[i]];
                    if (typeof value === 'string' && value.trim()) return value.trim();
                    if (typeof value === 'number' && isFinite(value)) return String(value);
                }
                return '';
            }
            if (typeof option === 'number' && isFinite(option)) return String(option);
            return '';
        };

        // 角度常量类 - 统一管理多角度图片的角度定义
        const AngleKey = {
            RIGHT_90: 'right',
            BACK_180: 'back',
            LEFT_270: 'left'
        };

        // 角度配置列表 - 用于生成多角度图片
        const ANGLES_CONFIG = [
            { angle: 90, label: '90°', angleKey: AngleKey.RIGHT_90 },
            { angle: 180, label: '180°', angleKey: AngleKey.BACK_180 },
            { angle: 270, label: '270°', angleKey: AngleKey.LEFT_270 }
        ];

        // 角度label到角度值的映射
        const ANGLE_LABEL_MAP = {
            // 纯角度格式 (主要格式)
            '90°': { angle: 90, angleKey: AngleKey.RIGHT_90 },
            '180°': { angle: 180, angleKey: AngleKey.BACK_180 },
            '270°': { angle: 270, angleKey: AngleKey.LEFT_270 },
            // 英文格式
            'right': { angle: 90, angleKey: AngleKey.RIGHT_90 },
            'back': { angle: 180, angleKey: AngleKey.BACK_180 },
            'left': { angle: 270, angleKey: AngleKey.LEFT_270 },
            // 纯数字
            '90': { angle: 90, angleKey: AngleKey.RIGHT_90 },
            '180': { angle: 180, angleKey: AngleKey.BACK_180 },
            '270': { angle: 270, angleKey: AngleKey.LEFT_270 },
            // 旧格式兼容
            '右侧 (90°)': { angle: 90, angleKey: AngleKey.RIGHT_90 },
            '背面 (180°)': { angle: 180, angleKey: AngleKey.BACK_180 },
            '左侧 (270°)': { angle: 270, angleKey: AngleKey.LEFT_270 },
            '右侧': { angle: 90, angleKey: AngleKey.RIGHT_90 },
            '背面': { angle: 180, angleKey: AngleKey.BACK_180 },
            '左侧': { angle: 270, angleKey: AngleKey.LEFT_270 }
        };

        // 登录后带回当前页（含 user_id/world_id/workflow_id 参数），
        // 不再硬编码 video-workflow-list——那会把用户带去视频画布列表而非原目标
        const LOGIN_URL = window.location.origin + '/?login=1&redirect_url='
            + encodeURIComponent(window.location.pathname + window.location.search);

        // LLM 供应商常量（从 /api/vendors 动态加载）
        const LLMVendor = {};
        // 供应商图标映射（从 /api/vendors 动态加载）
        const vendorIcons = {};
        // 供应商短名映射（模型选择器徽标/闭合态后缀用；未知供应商回退 vendor_name 原文）
        const VENDOR_SHORT_LABELS = {
            volcengine: '火山',
            glmcn: '智谱',
            aliyun: '阿里',
            deepseek: 'DeepSeek',
            claude: 'Claude',
            agnes: 'Agnes',
            mimo: 'MiMo',
            china_mobile: '移动',
            ollama: 'Ollama',
            vllm: 'vLLM',
            zjt_api: 'ZJT',
            jiekou: '接口',
        };
        function getVendorShortLabel(vendorName) {
            const key = String(vendorName || '').toLowerCase();
            return VENDOR_SHORT_LABELS[key] || vendorName || '';
        }
        let llmModelCatalog = null;
        let imageModelCatalog = null;

        // LLM 模型名称常量
        const LLMModel = {
            GEMINI_3_FLASH: 'gemini-3-flash-preview',
            GEMINI_3_1_PRO: 'gemini-3.1-pro-preview',
            QWEN_3_5_PLUS: 'qwen3.5-plus',
            QWEN_3_6_PLUS: 'qwen3.6-plus',
            QWEN_PLUS: 'qwen-plus',
            OLLAMA_QWEN_3_6_35B: 'qwen3.6:35b-a3b',
            OLLAMA_QWEN_3_8_27B: 'qwen3.8:27b',
            VLLM_QWEN_3_8_27B: 'qwen3.8:27b'
        };
        const STORY_TYPE_LABELS = {
            dialogue: '对话剧情',
            narration: '旁白解说',
            music_mv: '音乐MV'
        };

        function normalizeStoryType(storyType) {
            return Object.prototype.hasOwnProperty.call(STORY_TYPE_LABELS, storyType)
                ? storyType
                : 'dialogue';
        }

        function getStoryTypeLabel(storyType) {
            const normalized = normalizeStoryType(storyType);
            const key = `story_type_${normalized}`;
            return window.t ? window.t(key) : (STORY_TYPE_LABELS[normalized] || STORY_TYPE_LABELS.dialogue);
        }

        const ENTITY_NAME_MAX_LENGTH = 200;
        const INVALID_ENTITY_NAME_CHARS = /[<>:"/\\|?*\x00-\x1F]/;

        function getEntityNameValidationError(name, typeLabel) {
            const value = String(name ?? '');
            const trimmed = value.trim();
            const translate = (key, fallback) => window.t ? window.t(key, { type: typeLabel }) : fallback;
            if (!trimmed) {
                return translate('error_entity_name_empty', `${typeLabel}不能为空`);
            }
            if (INVALID_ENTITY_NAME_CHARS.test(value)) {
                return translate('error_entity_name_invalid_chars', `${typeLabel}不能包含 < > : " / \\ | ? * 或控制字符`);
            }
            if (value.endsWith(' ') || value.endsWith('.') || trimmed === '.' || trimmed === '..') {
                return translate('error_entity_name_invalid_ending', `${typeLabel}不能是 . 或 ..，也不能以空格或点号结尾`);
            }
            if (trimmed.length > ENTITY_NAME_MAX_LENGTH) {
                return translate('error_entity_name_too_long', `${typeLabel}不能超过 200 个字符`);
            }
            return '';
        }

        function validateEntityName(name, typeLabel) {
            const error = getEntityNameValidationError(name, typeLabel);
            if (error) showError(error);
            return !error;
        }

        let isCommunityEdition = false;  // 默认为商业版，页面初始化时通过API更新
        let isSharedSpace = false;  // 是否共享空间模式（/api/edition 返回），仅共享模式下管理员侧栏才展示全部用户世界
        let currentFileType = 'worlds';
        let currentEditFile = { fileType: '', fileName: '' };
        let currentEditWorld = { id: '', name: '', description: '', story_type: 'dialogue' };
        let driverStatus = {};  // 驱动可用状态

        // 登录过期只处理一次：页面 init 并发 7+ 个请求，token 失效时会同时收到多份
        // 401——不设防重入会连环 alert，且反复重设跳转目标，会把刚登录成功的用户
        // 又拽回登录页（表现为"登录后进页面仍提示过期"的回环）。
        let tokenExpiredHandled = false;
        let userMismatchHandled = false;

        // X-User-Id 与 token 属主不一致（账号已切换、页面 URL 仍是旧账号的 user_id）：
        // token 本身有效，绝不能走 handleTokenExpired 的「清 token + 跳登录页」——
        // 登录页 redirect_url 会原样带回旧 user_id，重新登录后依旧 mismatch，形成回环。
        // 正确做法是回首页，由首页按当前登录账号重新导航。
        function handleUserMismatch() {
            if (userMismatchHandled) {
                return;
            }
            userMismatchHandled = true;
            alert('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('alert_user_mismatch') : (typeof window !== 'undefined' && window.t ? window.t("legacy_cf0feee02b06") : "当前页面所属账号与登录账号不一致\n\n请从首页重新进入。")));
            window.location.href = window.location.origin + '/';
        }

        async function handleTokenExpired() {
            if (tokenExpiredHandled) {
                return;
            }
            tokenExpiredHandled = true;

            // localStorage 残留的失效 token 会以非空 Bearer 发出，压住服务端 cookie
            // 翻译（该中间件仅在 Authorization 为空时注入 cookie token）。先清掉它再
            // 探测 HttpOnly cookie 会话：cookie 仍有效则刷新页面即可无感自愈（重载后
            // AUTH_TOKEN 为空，空 Bearer 头走 cookie 翻译）；cookie 也失效才提示并
            // 跳登录页。
            localStorage.removeItem('auth_token');
            localStorage.removeItem('token');
            try {
                // 60 秒内只自愈一次，避免 cookie 半失效等极端情况下 reload 循环
                const lastHealAt = parseInt(sessionStorage.getItem('script_writer_cookie_heal_at') || '0', 10);
                const now = Date.now();
                if (now - lastHealAt > 60 * 1000) {
                    const probeResp = await fetch('/api/user/role', { credentials: 'same-origin' });
                    const probeData = await probeResp.json().catch(() => null);
                    if (probeResp.ok && probeData && probeData.code === 0) {
                        sessionStorage.setItem('script_writer_cookie_heal_at', String(now));
                        window.location.reload();
                        return;
                    }
                }
            } catch (e) {
                // 探测失败（网络异常等）：按登录已过期正常引导重新登录
            }
            localStorage.removeItem('logged_in');
            alert('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('alert_login_expired') : (typeof window !== 'undefined' && window.t ? window.t("legacy_fd3f0e9b8d94") : "登录已过期\n\n您的登录信息已过期，请重新登录。")));
            window.location.href = LOGIN_URL;
        }

        function checkTokenExpired(data, response) {
            if (data && (data.token_expired || data.error_code === 'TOKEN_EXPIRED')) {
                handleTokenExpired();
                return true;
            }
            // user_mismatch 有两种载体，都按「账号不一致」处理而不是「登录过期」：
            // - X-User-Id 头与 token 属主不一致 → 401
            // - query/body 里的 user_id 与登录身份不一致 → 403（check_claimed_user_id）。
            //   只判 401 时 403 分支会漏掉：URL 带他人 user_id 的链接打开后页面
            //   一直停在无权状态，不跳转不自愈。
            if (data && data.error_code === 'user_mismatch') {
                handleUserMismatch();
                return true;
            }
            if (response && response.status === 401) {
                handleTokenExpired();
                return true;
            }
            return false;
        }

        const carouselState = {
            currentIndex: 0,
            slides: [],
            indicators: [],
            track: null,
            autoplayInterval: 3000,
            autoplayTimer: null
        };

        // 轮播卡片数据与动态渲染
        const carouselData = [
            { tag_key: 'slide_tag_orchestrator', title_key: 'script_orchestrator', features_key: 'orchestrator_features' },
            { tag_key: 'slide_tag_architect', title_key: 'story_architect', features_key: 'architect_features' },
            { tag_key: 'slide_tag_writer', title_key: 'episode_writer', features_key: 'writer_features' },
            { tag_key: 'slide_tag_reviewer', title_key: 'content_reviewer', features_key: 'reviewer_features' },
            { tag_key: 'slide_tag_splitter', title_key: 'script_splitter', features_key: 'splitter_features' },
            { tag_key: 'slide_tag_designer', title_key: 'character_designer', features_key: 'designer_features' },
            { tag_key: 'slide_tag_visualizer', title_key: 'character_visualizer', features_key: 'visualizer_features' },
            { tag_key: 'slide_tag_scene', title_key: 'scene_designer', features_key: 'scene_designer_features' },
            { tag_key: 'slide_tag_renderer', title_key: 'visual_renderer', features_key: 'renderer_features' },
        ];

        function renderCarousel() {
            const track = document.getElementById('carousel-track');
            if (!track) return;
            const t = window.t || (k => k);
            let html = '';
            carouselData.forEach((item, idx) => {
                const tag = t(item.tag_key);
                const title = t(item.title_key);
                const featuresRaw = t(item.features_key);
                const features = featuresRaw.split(';').map(f => f.trim()).filter(Boolean);
                html += `<div class="carousel-slide${idx === 0 ? ' active' : ''}" data-slide="${idx}">`;
                html += `<p class="slide-tag">${tag}</p>`;
                html += `<h3>${title}</h3>`;
                html += '<ul>';
                features.forEach(f => { html += `<li>${f}</li>`; });
                html += '</ul></div>';
            });
            track.innerHTML = html;
        }

        function initCarousel() {
            const carousel = document.getElementById('agent-carousel');
            if (!carousel) return;

            stopCarouselAutoplay();
            carouselState.currentIndex = 0;

            carouselState.track = carousel.querySelector('.carousel-track');
            carouselState.slides = Array.from(carousel.querySelectorAll('.carousel-slide'));
            carouselState.indicators = Array.from(carousel.querySelectorAll('.indicator'));

            const prevBtn = document.getElementById('carousel-prev');
            const nextBtn = document.getElementById('carousel-next');

            // 移除旧监听器防止重复绑定
            if (carouselState._prevHandler) prevBtn?.removeEventListener('click', carouselState._prevHandler);
            if (carouselState._nextHandler) nextBtn?.removeEventListener('click', carouselState._nextHandler);

            carouselState._prevHandler = () => moveSlide(-1);
            carouselState._nextHandler = () => moveSlide(1);
            prevBtn?.addEventListener('click', carouselState._prevHandler);
            nextBtn?.addEventListener('click', carouselState._nextHandler);

            carouselState.indicators.forEach((indicator, idx) => {
                indicator.addEventListener('click', () => goToSlide(idx));
            });

            updateCarousel();
            startCarouselAutoplay();
        }

        function moveSlide(direction, isAuto = false) {
            const total = carouselState.slides.length;
            carouselState.currentIndex = (carouselState.currentIndex + direction + total) % total;
            updateCarousel();
            if (!isAuto) {
                resetCarouselAutoplay();
            }
        }

        function goToSlide(index) {
            carouselState.currentIndex = index;
            updateCarousel();
            resetCarouselAutoplay();
        }

        function updateCarousel() {
            const offset = -carouselState.currentIndex * 100;
            if (carouselState.track) {
                carouselState.track.style.transform = `translateX(${offset}%)`;
            }

            carouselState.slides.forEach((slide, idx) => {
                slide.classList.toggle('active', idx === carouselState.currentIndex);
            });

            carouselState.indicators.forEach((indicator, idx) => {
                indicator.classList.toggle('active', idx === carouselState.currentIndex);
            });
        }

        function startCarouselAutoplay() {
            if (carouselState.autoplayTimer || carouselState.slides.length <= 1) return;
            carouselState.autoplayTimer = setInterval(() => moveSlide(1, true), carouselState.autoplayInterval);
        }

        function stopCarouselAutoplay() {
            if (carouselState.autoplayTimer) {
                clearInterval(carouselState.autoplayTimer);
                carouselState.autoplayTimer = null;
            }
        }

        function resetCarouselAutoplay() {
            stopCarouselAutoplay();
            startCarouselAutoplay();
        }

        // 在 DOM 加载前恢复语言设置（避免中文闪现）
        const savedLocale = localStorage.getItem('zjt_locale') || 'zh-CN';
        document.documentElement.lang = savedLocale;
        document.documentElement.dir = savedLocale === 'ar' ? 'rtl' : 'ltr';

        function isBlankUserId(value) {
            const text = String(value == null ? '' : value).trim();
            return !text || text === 'null' || text === 'undefined';
        }

        function readApiErrorText(data) {
            const unknown = window.t ? window.t('error_unknown') : '未知错误';
            if (!data || typeof data !== 'object') return unknown;
            const direct = [data.message, data.error];
            if (typeof data.detail === 'string') direct.push(data.detail);
            for (let i = 0; i < direct.length; i++) {
                if (typeof direct[i] === 'string' && direct[i].trim()) return direct[i].trim();
            }
            if (Array.isArray(data.detail)) {
                const parts = data.detail.map(function (item) {
                    if (!item) return '';
                    if (typeof item === 'string') return item.trim();
                    if (typeof item.msg === 'string') return item.msg.trim();
                    if (typeof item.message === 'string') return item.message.trim();
                    return '';
                }).filter(Boolean);
                if (parts.length) return parts.join('；');
            }
            if (data.detail && typeof data.detail === 'object') {
                const nested = data.detail.message || data.detail.error || data.detail.msg;
                if (typeof nested === 'string' && nested.trim()) return nested.trim();
            }
            return unknown;
        }

        async function resolveLoggedInUserId() {
            try {
                const headers = {};
                if (AUTH_TOKEN) {
                    headers.Authorization = AUTH_TOKEN.startsWith('Bearer ')
                        ? AUTH_TOKEN
                        : `Bearer ${AUTH_TOKEN}`;
                }
                const resp = await fetch('/api/user/role', {
                    headers: headers,
                    credentials: 'same-origin',
                });
                const data = await resp.json().catch(function () { return null; });
                const resolved = data && data.code === 0 && data.data ? data.data.id : null;
                if (resp.ok && !isBlankUserId(resolved)) {
                    const id = String(resolved).trim();
                    try { localStorage.setItem('user_id', id); } catch (e) { /* 隐私模式忽略 */ }
                    return id;
                }
            } catch (e) {
                // 角色接口失败时退回登录时写入的 user_id
            }
            const cached = localStorage.getItem('user_id');
            return isBlankUserId(cached) ? '' : String(cached).trim();
        }

        // 分享链接或旧书签可能带上别人的 user_id。页面身份若继续用这个值，
        // 后续世界/会话请求都会 403，用户停在当前页无法操作。入口处改成登录身份并刷新；
        // 其余参数（world_id/workflow_id 等）原样保留，分享带出的世界上下文不丢
        //（无权访问该世界时页面会展示世界的真实错误，用户可自行切换）。
        async function reconcileScriptWriterUserId() {
            const authUserId = await resolveLoggedInUserId();
            if (!authUserId) return false;
            const params = new URLSearchParams(window.location.search);
            const urlUserId = (params.get('user_id') || '').trim();
            if (!isBlankUserId(urlUserId) && urlUserId === authUserId) return false;
            params.set('user_id', authUserId);
            const qs = params.toString();
            window.location.replace(window.location.pathname + (qs ? `?${qs}` : ''));
            return true;
        }

        document.addEventListener('DOMContentLoaded', async () => {
            if (await reconcileScriptWriterUserId()) {
                return;
            }

            // i18n 初始化
            try {
                // 初始化所有所需的命名空间
                await ZJTi18n.init(['common', 'index']);

                // 确保当前语言设置正确（从 localStorage 读取）
                const currentLocale = ZJTi18n.getLocale();
                if (currentLocale !== savedLocale) {
                    await ZJTi18n.setLocale(savedLocale, ['common', 'index']);
                }

                // 扫描并翻译所有 data-i18n 属性的 DOM 元素
                if (window.ZJTi18nDOM && window.ZJTi18nDOM.scanDOM) {
                    window.ZJTi18nDOM.scanDOM(document);
                }
                // 初始化语言切换器
                await initLanguageSwitcher();
                if (window.ScriptWriterVideo) {
                    window.ScriptWriterVideo.refreshTranslations();
                }
            } catch (e) {
                console.warn('[i18n] 初始化失败，使用中文:', e);
            }

            // 意见反馈入口 / 二维码（不阻塞后续主流程）
            applyFeedbackVisibilityFromServer().catch(() => {});

            // 检查是否缺少 user_id 参数
            if (!USER_ID || USER_ID === 'null' || USER_ID === '') {
                alert('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('alert_missing_params') : (typeof window !== 'undefined' && window.t ? window.t("legacy_e064ea5a7ef4") : "缺少关键参数\n\n请回到画布列表后，再进入。")));
                const baseUrl = window.location.origin;
                const redirectUrl = baseUrl + '/video-workflow-list';
                window.location.href = redirectUrl;
                return;
            }

            configureMarked();
            // 画风识别：初始化模型下拉监听 + 拖放区（区块仅「世界」tab 可见，首次切到时懒加载模型）
            initStyleModelSelectListener();
            initStyleDropZone();
            // 获取版本信息，用于社区版功能标注（如 Ollama / 画风识别「限时免费」）及共享空间判断
            try {
                const editionResp = await fetch('/api/edition');
                const editionResult = await editionResp.json();
                if (editionResult.code === 0 && editionResult.data) {
                    isCommunityEdition = editionResult.data.mode === 'community';
                    isSharedSpace = editionResult.data.shared_space === true;
                }
            } catch (e) {
                isCommunityEdition = true;
            }
            updateStyleRecognizeEditionBadge();
            await loadVendors();
            await loadWorldDefaultModels();
            await loadAvailableModels();
            await loadDriverStatus();
            await loadTextToImageModels();
            await loadComputingPower();
            await loadCurrentUserRole();
            loadPowerBudgetPreference();
            await loadUserWorlds();
            bindWorldSearchEvents();
            // 加载任务配置（用于多角度图生成）
            if (window.TaskConfig) {
                await window.TaskConfig.load();
                // 检测 runninghub 配置状态，禁用/启用生成多角度图按钮
                checkRunningHubForMultiAngle();
            }

            renderCarousel();
            initCarousel();
            restoreInterventionLevel();
            initCustomModelSelectMenus();
            initImportDropZone();
            // 上滑阅读历史时的「下方有新内容」箭头：点击回到底部，自行滚回底部则隐藏
            initNewContentHint();

            // 设置发送按钮事件监听器
            const sendButton = document.getElementById('send-btn');
            if (sendButton) {
                sendButton.addEventListener('click', function(e) {
                    e.preventDefault();
                    e.stopPropagation();
                    console.log('Send button clicked, disabled:', this.disabled);
                    if (!this.disabled) {
                        sendMessage();
                    }
                });
            }

            // 设置 Debug 测试按钮事件监听器
            const debugTestBtn = document.getElementById('debug-test-btn');
            if (debugTestBtn) {
                debugTestBtn.addEventListener('click', function(e) {
                    e.preventDefault();
                    e.stopPropagation();
                    testAskUserFeature();
                });
            }

            // 设置输入框事件监听器
            const messageInput = document.getElementById('message-input');
            if (messageInput) {
                messageInput.addEventListener('input', function() {
                    this.style.height = 'auto';
                    this.style.height = Math.min(this.scrollHeight, 120) + 'px';
                    syncSendBtnLayout();
                });

                // 发送快捷键：默认 Ctrl+Enter 发送（Enter 换行），
                // 用户可点击状态栏切换按钮改回 Enter 发送；偏好持久化 localStorage
                const SEND_SHORTCUT_STORAGE_KEY = 'script_writer_send_shortcut';
                const sendShortcutI18n = (key, fallback) => {
                    // ZJTi18n.t 对缺失 key 返回键本身，需显式识别后走 fallback
                    let value = null;
                    try {
                        value = window.ZJTi18n && ZJTi18n.t(key);
                    } catch (e) {
                        value = null;
                    }
                    return (value && value !== key) ? value : fallback;
                };
                const getSendShortcutMode = () =>
                    localStorage.getItem(SEND_SHORTCUT_STORAGE_KEY) === 'ctrl_enter' ? 'ctrl_enter' : 'enter';
                const applySendShortcutUI = () => {
                    const mode = getSendShortcutMode();
                    const toggleBtn = document.getElementById('send-shortcut-toggle');
                    if (toggleBtn) {
                        toggleBtn.textContent = mode === 'enter'
                            ? sendShortcutI18n('send_shortcut_enter', 'Enter 发送')
                            : sendShortcutI18n('send_shortcut_ctrl_enter', 'Ctrl+Enter 发送');
                    }
                    const input = document.getElementById('message-input');
                    if (input) {
                        input.placeholder = mode === 'enter'
                            ? sendShortcutI18n('placeholder_message', '输入消息... (Shift+Enter 换行，Enter 发送)')
                            : sendShortcutI18n('placeholder_message_ctrl_enter', '输入消息... (Enter 换行，Ctrl+Enter 发送)');
                    }
                };

                messageInput.addEventListener('keydown', function(e) {
                    if (e.key !== 'Enter') return;
                    // Safari 组词确认 Enter：isComposing=false 且 keyCode=229
                    if (e.isComposing || e.keyCode === 229) return;
                    const mode = getSendShortcutMode();
                    if (mode === 'enter') {
                        // 旧习惯：Enter 发送，Shift+Enter 换行
                        if (!e.shiftKey) {
                            e.preventDefault();
                            sendMessage();
                        }
                    } else {
                        // 默认：Ctrl+Enter / Cmd+Enter（macOS）发送，Enter / Shift+Enter 换行
                        if (e.ctrlKey || e.metaKey) {
                            e.preventDefault();
                            sendMessage();
                        }
                    }
                });

                applySendShortcutUI();
                const shortcutToggleBtn = document.getElementById('send-shortcut-toggle');
                if (shortcutToggleBtn) {
                    shortcutToggleBtn.addEventListener('click', () => {
                        const next = getSendShortcutMode() === 'enter' ? 'ctrl_enter' : 'enter';
                        localStorage.setItem(SEND_SHORTCUT_STORAGE_KEY, next);
                        applySendShortcutUI();
                    });
                }
                // 语言切换后刷新按钮与 placeholder 文案
                if (window.ZJTi18n && typeof ZJTi18n.on === 'function') {
                    ZJTi18n.on('locale-changed', applySendShortcutUI);
                }
                // 首屏：单行居中
                syncSendBtnLayout();
            }
            
            // 检查是否缺少world_id
            if (!WORLD_ID || WORLD_ID === 'null' || WORLD_ID === '') {
                // 缺少world_id，自动弹出世界选择侧边栏
                showWorldSelectionPrompt();
                return; // 不继续初始化其他功能
            }
            
            // 首次进入默认激活「世界」tab，需主动触发一次画风识别区块显隐
            //（switchFileTab 仅在用户点击 tab 时触发，首屏直接调 loadFiles 会绕过它）
            updateStyleRecognizeVisibility('worlds');
            restoreStyleRecognizeCollapseState();

            // 核心初始化流程：加载世界名称、初始化会话、加载文件
            // 使用 try-catch 防止快速刷新时 fetch 被取消导致异常中断后续流程
            try {
                await loadCurrentWorldName();
                await initOrReuseSession();
                await loadFiles('worlds');
            } catch (error) {
                // 快速刷新时 fetch 会被页面导航取消，抛出 TypeError: Failed to fetch
                // 这是正常行为，不需要创建新会话或做其他处理
                if (error.name === 'AbortError' || (error.message && error.message.includes('Failed to fetch'))) {
                    console.log('[初始化] 页面导航取消了正在进行的请求，忽略此次初始化');
                } else {
                    console.error('[初始化] 核心初始化流程出错:', error);
                }
                return; // 如果初始化被中断，不继续执行后续UI更新
            }

            // 有世界时显示需求选择界面
            const requirementSelector = document.getElementById('requirement-selector');
            if (requirementSelector) {
                requirementSelector.style.display = 'block';
            }
            // 更新欢迎提示文字
            const welcomeHint = document.querySelector('.welcome-hint');
            if (welcomeHint) {
                welcomeHint.textContent = window.t ? window.t('welcome_hint_select') : '选择下方需求或直接输入，开始您的创作之旅！';
            }
            if (messageInput) messageInput.focus();
        });

        function getHistoryVerificationId(item) {
            if (!item) return null;
            if (item.verification_id) return item.verification_id;

            let content = item.content;
            if (typeof content === 'string') {
                try { content = JSON.parse(content); } catch (e) { return null; }
            }
            return content && typeof content === 'object' ? (content.verification_id || null) : null;
        }

        function restorePendingVerificationFromHistory(history) {
            const answeredVerificationIds = new Set();
            let latestPending = null;

            for (const item of history || []) {
                const verificationId = getHistoryVerificationId(item);
                if (!verificationId) continue;
                const content = item.content && typeof item.content === 'object' ? item.content : {};
                const status = item.verification_status || content.status || '';
                if (status && status !== 'pending') {
                    answeredVerificationIds.add(verificationId);
                    if (latestPending?.verificationId === verificationId) latestPending = null;
                    continue;
                }

                if (item.message_type === 'verification_answer') {
                    answeredVerificationIds.add(verificationId);
                    if (latestPending?.verificationId === verificationId) latestPending = null;
                    continue;
                }

                if ((item.role === 'verification' || item.message_type === 'verification_request')
                    && !answeredVerificationIds.has(verificationId)) {
                    latestPending = {
                        verificationId,
                        data: { ...content, verification_id: verificationId }
                    };
                }
            }

            pendingVerificationId = latestPending?.verificationId || null;
            pendingVerificationData = latestPending?.data || null;
            return pendingVerificationId;
        }

        async function loadAndDisplayHistory(sessionId) {
            try {
                const response = await fetch(`/api/session/${sessionId}/history`, {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                const history = data.success && Array.isArray(data.history) ? data.history : [];
                restorePendingVerificationFromHistory(history);
                const verificationAnswersById = new Map();
                history.forEach(item => {
                    if (item.message_type !== 'verification_answer') return;
                    const verificationId = getHistoryVerificationId(item);
                    const answer = typeof item.content === 'object' ? item.content?.text : item.content;
                    if (verificationId && typeof answer === 'string' && answer) {
                        verificationAnswersById.set(verificationId, answer);
                    }
                });
                const verificationAnswerTexts = new Set(verificationAnswersById.values());

                if (history.length > 0) {
                    console.log(`加载历史消息: ${history.length} 条`);
                    
                    // 显示历史消息
                    history.forEach(msg => {
                        // 不显示系统提示
                        if (msg.role === 'system') {
                            return;
                        }

                        // 不显示 context_summary 消息（已在后端排除，此处双重保障）
                        if (msg.message_type === 'context_summary') {
                            return;
                        }

                        // 特殊处理 tool 消息：只显示 ask_user 的用户回答
                        if (msg.role === 'tool') {
                            const content = msg.content;
                            if (typeof content === 'object') {
                                // 检查是否是 ask_user 工具的结果
                                if (content.name === 'ask_user' && content.content) {
                                    // 尝试解析 content
                                    let result;
                                    try {
                                        result = typeof content.content === 'string'
                                            ? JSON.parse(content.content)
                                            : content.content;
                                    } catch (e) {
                                        result = content.content;
                                    }

                                    // 提取用户的回答
                                    let userAnswer = null;
                                    if (typeof result === 'object') {
                                        userAnswer = result.user_input || result.success;
                                    } else if (typeof result === 'string') {
                                        userAnswer = result;
                                    }

                                    if (userAnswer && !verificationAnswerTexts.has(String(userAnswer))) {
                                        addMessage('user', `我的回答：${userAnswer}`);
                                    }
                                }
                            }
                            return;
                        }

                        // 显示历史中的 verification 问题（样式与对话中保持一致）
                        if (msg.role === 'verification') {
                            const vContent = msg.content;
                            const desc = vContent.description || '';
                            const options = vContent.options || [];
                            const vStatus = msg.verification_status || vContent.status || '';
                            const expired = vStatus === 'cancelled' || vStatus === 'timeout';
                            const vId = vContent.verification_id || '';
                            const selectedAnswer = verificationAnswersById.get(vId) || '';
                            const answered = vStatus === 'approved' || vStatus === 'rejected' || !!selectedAnswer;
                            const vIdAttr = vId && window.escapeHtmlAttr
                                ? ` data-verification-id="${window.escapeHtmlAttr(vId)}"`
                                : '';

                            if (vId && vId === pendingVerificationId) {
                                handleHumanVerification({ ...vContent, verification_id: vId });
                                return;
                            }

                            let vHtml = `<div class="verification-question history-mode${expired ? ' is-expired' : ''}${answered ? ' is-answered' : ''}"${vIdAttr}>`;
                            vHtml += `<strong class="verification-title">${escapeHtml(vContent.title || (typeof window !== 'undefined' && window.t ? window.t('ai_question') : 'AI 提问'))}</strong>`;
                            vHtml += `<p class="verification-description">${escapeHtml(desc)}</p>`;
                            if (options.length > 0) {
                                vHtml += `<div class="verification-options">`;
                                options.forEach(opt => {
                                    const optionText = normalizeAskOption(opt);
                                    if (!optionText) return;
                                    const selected = answered && optionText === selectedAnswer;
                                    vHtml += `<span class="option-btn${selected ? ' is-selected' : ''}" aria-disabled="true">${escapeHtml(optionText)}</span>`;
                                });
                                vHtml += `</div>`;
                            }
                            if (expired) {
                                vHtml += `<p class="verification-expired-badge">${escapeHtml(typeof window !== 'undefined' && window.t ? window.t('verification_expired_hint') : '提问已超时，选项已失效')}</p>`;
                            }
                            vHtml += `</div>`;
                            addMessage('assistant', vHtml);
                            return;
                        }

                        if (msg.message_type === 'verification_answer') {
                            const answer = typeof msg.content === 'object' ? msg.content?.text : msg.content;
                            if (answer) addMessage('user', `我的回答：${answer}`);
                            return;
                        }

                        // 处理其他角色的 content
                        let content = msg.content;

                        if (typeof content === 'object') {
                            if (content.tool_calls && Array.isArray(content.tool_calls)) {
                                content = content.text || '';
                            } else if (Array.isArray(content)) {
                                // 如果是数组，提取所有 text 类型的内容，过滤掉 tool_use
                                const textItems = content.filter(item => item.type === 'text');
                                if (textItems.length === 0) {
                                    // 如果没有文本内容（只有函数调用），跳过这条消息
                                    return;
                                }
                                content = textItems.map(item => item.text).join('\n');
                            } else if (content.text) {
                                // 如果是对象且有 text 属性
                                content = content.text;
                            } else {
                                // 尝试转为字符串
                                content = String(content);
                            }
                        }

                        // 如果 content 为空或只有空白字符，跳过
                        if (!content || !content.trim()) {
                            return;
                        }

                        addMessage(msg.role, content);
                    });
                    
                    if (!pendingVerificationId) {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_loaded_history', {count: history.length}) : `已加载 ${history.length} 条历史消息`);
                    }
                } else {
                    console.log('没有历史消息');
                }

                // 历史加载完成后确保输入区可用（发送按钮始终可点；仅未选世界时保持禁用）
                restoreInputControlsAfterHistory();
            } catch (error) {
                console.error('加载历史消息失败:', error);
                restoreInputControlsAfterHistory();
            }
        }

        /**
         * 按输入框高度切换发送按钮垂直布局：
         * - 单行：CSS top:50% 居中
         * - 多行（is-expanded）：贴右下
         * 阈值略大于单行自然高度，避免亚像素抖动。
         */
        function syncSendBtnLayout() {
            const input = document.getElementById('message-input');
            const container = input && input.closest
                ? input.closest('.input-container')
                : document.querySelector('.input-container');
            if (!input || !container) return;
            const expanded = input.offsetHeight > 56;
            container.classList.toggle('is-expanded', expanded);
        }

        /**
         * 历史消息渲染后恢复底部输入/发送控件。
         * 宽内容曾会把 flex 布局撑出视口导致发送按钮被裁切；同时避免 isProcessing 残留导致按钮一直 disabled。
         * 窄屏兜底：确保输入条滚入视口，避免加载长历史后发送按钮“看不见”。
         */
        function restoreInputControlsAfterHistory() {
            if (!window.WORLD_ID) return;
            const input = document.getElementById('message-input');
            const sendBtn = document.getElementById('send-btn');
            if (input) {
                input.disabled = false;
            }
            // 仅当当前没有进行中的任务/验证时恢复发送按钮，避免打断流式回复
            if (sendBtn && !isProcessing && !pendingVerificationId) {
                sendBtn.disabled = false;
                sendBtn.classList.remove('sending');
            }
            syncSendBtnLayout();
            // 窄屏：输入区应始终在聊天列底部；极端布局下再 scrollIntoView 兜底
            const inputSection = document.querySelector('.input-section');
            if (inputSection && typeof inputSection.scrollIntoView === 'function') {
                try {
                    inputSection.scrollIntoView({ block: 'end', behavior: 'instant' });
                } catch (_) {
                    // Safari 旧版不支持 behavior:'instant'
                    inputSection.scrollIntoView(false);
                }
            }
        }

        async function initOrReuseSession() {
            try {
                // 先尝试获取当前用户的最新活跃会话
                const response = await fetch(`/api/sessions?user_id=${USER_ID}&world_id=${WORLD_ID}&session_type=1&limit=1`, {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                if (data.success && data.sessions && data.sessions.length > 0) {
                    // 找到活跃会话，复用它
                    const latestSession = data.sessions[0];
                    sessionId = latestSession.session_id;
                    
                    const sessionIdElement = document.getElementById('session-id');
                    if (sessionIdElement) {
                        sessionIdElement.textContent = sessionId.substring(0, 8) + '...';
                    }
                    
                    console.log(`复用已有会话: ${sessionId}`);
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_orchestrator_ready_reuse') : '剧本编排系统已就绪（复用已有会话）');
                    
                    // 加载并显示历史消息
                    await loadAndDisplayHistory(sessionId);
                    await recoverActiveTaskStream(sessionId);

                    // 会话复用后，按会话草稿恢复生图模型选择（读 chat_sessions.text_to_image_model_id），
                    // 再决定是否需要把世界默认写入草稿（autoSetTextToImageModel 内部会判断草稿已存在则跳过）。
                    await restoreSavedImageModel(sessionId);
                    await autoSetTextToImageModel();
                } else {
                    // 没有活跃会话，创建新的
                    console.log('没有找到活跃会话，创建新会话');
                    await createSession();
                }
            } catch (error) {
                // 快速刷新时 fetch 会被页面导航取消，抛出 TypeError: Failed to fetch
                // 这种情况下不应该创建新会话，直接向上抛出让外层 try-catch 处理
                if (error.name === 'AbortError' || (error.message && error.message.includes('Failed to fetch'))) {
                    console.log('[初始化] 会话初始化请求被页面导航取消，跳过');
                    return; // 不创建新会话
                }
                console.error('初始化会话失败:', error);
                // 只有非网络中断的错误才尝试创建新会话
                await createSession();
            }
        }

        async function createSession(systemPrompt = null) {
            try {
                // 使用全局变量 AUTH_TOKEN
                const selector = document.getElementById('model-selector');
                const selectedModel = selector ? selector.value : null;
                
                const response = await fetch('/api/session/create', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + AUTH_TOKEN
                    },
                    body: JSON.stringify({
                        system_prompt: systemPrompt,
                        // 会话归属以登录身份为准（服务端按 token 校验），不回传 URL user_id：
                        // 链接里的 user_id 可能是他人的（2026-10-12 课堂事故），回传会触发
                        // user_mismatch 403，导致无法自愈建会话。
                        world_id: WORLD_ID,
                        auth_token: AUTH_TOKEN,
                        session_type: 1
                    })
                });

                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                if (data.success) {
                    sessionId = data.session_id;
                    const sessionIdElement = document.getElementById('session-id');
                    if (sessionIdElement) {
                        sessionIdElement.textContent = sessionId.substring(0, 8) + '...';
                    }

                    // 显示差异文件警告
                    const hasSkippedFiles = data.skipped_files && data.skipped_files.length > 0;
                    const hasLocalOnlyFiles = data.local_only_files && data.local_only_files.length > 0;
                    
                    if (hasSkippedFiles || hasLocalOnlyFiles) {
                        let warningMsg = window.t ? window.t('alert_file_diff_warning') : '⚠️ 检测到本地文件与数据库存在差异：\n\n';

                        if (hasSkippedFiles) {
                            const fileList = data.skipped_files.join('\n  • ');
                            warningMsg += window.t ? window.t('alert_file_diff_skipped', { files: fileList }) : `📝 内容差异文件（本地修改已保留）：\n  • ${fileList}\n\n`;
                        }

                        if (hasLocalOnlyFiles) {
                            const localOnlyList = data.local_only_files.join('\n  • ');
                            warningMsg += window.t ? window.t('alert_file_diff_local_only', { files: localOnlyList }) : `📁 本地独有文件（数据库中不存在）：\n  • ${localOnlyList}\n\n`;
                        }

                        warningMsg += window.t ? window.t('alert_file_diff_hint') : '💡 提示：这些文件的本地内容已保留，不会被数据库覆盖。如需同步，请使用"提交"按钮。';

                        alert(warningMsg);
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_orchestrator_ready_local') : '剧本编排系统已就绪（检测到未提交的本地修改）');
                    } else {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_orchestrator_ready') : '剧本编排系统已就绪');
                    }
                    // 会话创建成功后，自动设置生图模型到后端
                    await autoSetTextToImageModel();
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_create_session_failed', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_881e6876489f") : "创建会话失败: ") + data.error));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_create_session_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_881e6876489f") : "创建会话失败: ") + error.message));
            }
        }

        // 会话失效自愈：创建任务返回 404（会话不存在/非本人会话，例如页面链接带了他人的
        // user_id 导致复用了别人的会话、或会话已被清理）时，丢弃旧会话、新建会话并重发当前消息。
        // 只允许 sendMessage 的 404 分支进入；重试请求带 skipSessionRecovery，最多自愈一次。
        async function recoverBrokenSession(message, isSystemMessage) {
            hideTypingIndicator();
            hideToolCalls();
            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_session_recreating') : '会话不可用，正在新建会话...');
            console.warn('[会话自愈] 创建任务返回 404，丢弃不可用会话并重建:', sessionId);
            sessionId = null;
            try {
                await createSession();
            } catch (error) {
                console.error('[会话自愈] 新建会话失败:', error);
            }
            if (!sessionId) {
                // 重建失败：把消息放回输入框（系统触发的 customMessage 无输入框可回填），交还用户
                isProcessing = false;
                const sendBtn = document.getElementById('send-btn');
                if (sendBtn) {
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                }
                if (!isSystemMessage) {
                    const input = document.getElementById('message-input');
                    if (input && !input.value.trim()) {
                        input.value = message;
                        syncSendBtnLayout();
                    }
                }
                showError(typeof window !== 'undefined' && window.t ? window.t('error_session_recreate_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_1e7a1af32bd2") : "会话重建失败，消息已放回输入框，请稍后重试"));
                return;
            }
            // 移除刚才失败尝试的用户气泡，重发时重新入列，避免气泡重复
            removeLastUserBubble();
            isProcessing = false;
            return await sendMessage(message, isSystemMessage, { skipSessionRecovery: true });
        }

        function removeLastUserBubble() {
            const messagesDiv = document.getElementById('chat-messages');
            const bubbles = messagesDiv.querySelectorAll('.message.user-message');
            if (bubbles.length > 0) {
                bubbles[bubbles.length - 1].remove();
            }
        }

        async function newSession() {
            const confirmMessage = window.t ? window.t('confirm_reset_session') : '⚠️ 确定要删除暂存并重置会话吗？\n\n这将会：\n1. 删除本地所有未提交到数据库的文件\n2. 从数据库同步最新数据到本地\n3. 清空当前对话历史\n\n⚠️ 请确保已将重要内容提交到数据库！\n\n是否继续？';
            
            if (confirm(confirmMessage)) {
                try {
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_syncing_from_db') : '正在从数据库同步文件...');
                    const response = await fetch('/api/sync-files', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer ' + AUTH_TOKEN
                        },
                        body: JSON.stringify({ user_id: USER_ID, world_id: WORLD_ID })
                    });
                    
                    const data = await response.json();
                    if (!data.success) {
                        showError((typeof window !== 'undefined' && window.t ? window.t('error_sync_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7cbe91e0b7f7") : "同步失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ready') : '就绪');
                        return;
                    }
                    
                    const _t = window.t || (k => k);
                    document.getElementById('chat-messages').innerHTML = `
                        <div class="welcome-card">
                            <div class="welcome-icon">🎬</div>
                            <h2 class="welcome-title">${_t('welcome_title')}</h2>
                            <p class="welcome-desc">${_t('welcome_desc')}</p>
                            <div class="agent-carousel" id="agent-carousel">
                                <div class="carousel-track" id="carousel-track"></div>
                                <div class="carousel-controls">
                                    <button class="carousel-btn prev" id="carousel-prev" aria-label="${_t('prev_page')}"><span>←</span></button>
                                    <button class="carousel-btn next" id="carousel-next" aria-label="${_t('next_page')}"><span>→</span></button>
                                </div>
                                <div class="carousel-indicators" id="carousel-indicators">
                                    ${Array.from({length: 9}, (_, idx) => `<button class="indicator${idx === 0 ? ' active' : ''}" data-target="${idx}" aria-label="${_t('page_indicator', {page: idx + 1})}"></button>`).join('')}
                                </div>
                            </div>
                            <p class="welcome-hint">${_t('welcome_hint')}</p>
                        </div>
                    `;
                    renderCarousel();
                    
                    
                    await createSession();
                    initCarousel();
                    await loadFiles(currentFileType);
                    updateStatus((typeof window !== 'undefined' && window.t ? window.t('status_synced_reset') : '已从数据库同步文件，会话已重置'));
                } catch (error) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_operation_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7faecbc6743e") : "操作失败: ") + error.message));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ready') : '就绪');
                }
            }
        }

        async function refreshFiles() {
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_refreshing') : '正在刷新文件...');
                await loadFiles(currentFileType);
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_files_refreshed') : '文件已刷新');
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_refresh_files_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_5e69900fd6c6") : "刷新文件失败: ") + error.message));
            }
        }

        async function refreshPage() {
            if (confirm(typeof window !== 'undefined' && window.t ? window.t('confirm_new_session') : (typeof window !== 'undefined' && window.t ? window.t("legacy_73f7539355fb") : "⚠️ 确定要新建会话吗？\n\n这将会刷新页面并清空当前对话历史。\n\n本地文件不会被删除，但对话上下文会丢失。\n\n是否继续？"))) {
                try {
                    // 如果有当前会话，先清空会话历史
                    if (sessionId) {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_clearing_history') : '正在清空对话历史...');
                        const response = await fetch(`/api/session/${sessionId}/clear`, {
                            method: 'POST',
                            headers: {
                                'Authorization': `Bearer ${AUTH_TOKEN}`
                            }
                        });
                        
                        const data = await response.json();
                        if (data.success) {
                            console.log('会话历史已清空');
                        } else {
                            console.warn('清空会话历史失败:', data.error);
                        }
                    }
                } catch (error) {
                    console.error('清空会话历史失败:', error);
                }
                
                // 刷新页面
                window.location.reload();
            }
        }

        async function compressHistory() {
            if (!sessionId) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_no_active_session') : (typeof window !== 'undefined' && window.t ? window.t("legacy_1c5d60d0f492") : "没有活跃的会话，无法压缩历史"));
                return;
            }

            if (!confirm(typeof window !== 'undefined' && window.t ? window.t('confirm_compress_history') : (typeof window !== 'undefined' && window.t ? window.t("legacy_bd8536d4c992") : "🗜️ 确定要压缩对话历史吗？\n\n这将会：\n• 保留关键决策和重要信息\n• 删除冗余对话内容\n• 减少上下文长度以节省 token\n\n压缩后无法恢复原始历史，是否继续？"))) {
                return;
            }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_compressing_history') : '正在压缩对话历史...');
                const response = await fetch(`/api/session/${sessionId}/compress`, {
                    method: 'POST',
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });

                const data = await response.json();
                if (data.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_history_compressed_detail', {before: data.before_count, after: data.after_count}) : `✓ 对话历史已压缩：${data.before_count} → ${data.after_count} 条消息`);
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_history_compressed', {count: data.reduced}) : `对话历史已压缩，减少 ${data.reduced} 条消息`);

                    // 添加系统消息到聊天窗口显示压缩结果
                    addSystemMessage(`对话历史已压缩`,
                        `原始消息：${data.before_count} 条\n` +
                        `压缩后：${data.after_count} 条\n` +
                        `摘要：${data.summary || '无'}`,
                        'info'
                    );
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_compress_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_27836208d7d7") : "压缩失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_compress_failed') : '压缩失败');
                }
            } catch (error) {
                console.error('压缩对话历史失败:', error);
                showError((typeof window !== 'undefined' && window.t ? window.t('error_compress_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_27836208d7d7") : "压缩失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_compress_failed') : '压缩失败');
            }
        }

        // 添加系统消息到聊天窗口
        function addSystemMessage(title, content, type = 'info') {
            const chatMessages = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const messageDiv = document.createElement('div');
            messageDiv.className = `system-message ${type}`;
            messageDiv.innerHTML = `
                <div class="system-message-header">
                    <span class="system-message-icon">${type === 'info' ? 'ℹ️' : '⚠️'}</span>
                    <span class="system-message-title">${escapeHtml(title)}</span>
                </div>
                <div class="system-message-content">${escapeHtml(content).replace(/\n/g, '<br>')}</div>
            `;
            chatMessages.appendChild(messageDiv);
            scrollToBottom({ shouldStick });
        }

        // 提交状态标志，防止重复提交
        let isSubmitting = false;
        let submitSuccessTimer = null;

        /**
         * 控制右上角「提交」按钮环绕 loading 状态。
         * loading=true 时显示环绕转圈，整次提交结束前不得提前关闭。
         * success=true 时短暂展示绿色成功环。
         */
        function setSubmitButtonLoading(loading, { success = false } = {}) {
            const submitBtn = document.getElementById('submit-to-db-btn')
                || document.querySelector('.header-action-btn.primary');
            if (!submitBtn) return submitBtn;

            const textEl = submitBtn.querySelector('.btn-text');

            if (submitSuccessTimer) {
                clearTimeout(submitSuccessTimer);
                submitSuccessTimer = null;
            }

            if (loading) {
                submitBtn.classList.add('is-submitting');
                submitBtn.classList.remove('submit-success', 'disabled');
                submitBtn.disabled = true;
                submitBtn.setAttribute('aria-busy', 'true');
                if (textEl) {
                    textEl.textContent = window.t
                        ? (window.t('submitting_data') || window.t('status_submitting'))
                        : '提交中...';
                }
            } else {
                submitBtn.classList.remove('is-submitting', 'disabled');
                submitBtn.disabled = false;
                submitBtn.setAttribute('aria-busy', 'false');
                if (textEl) {
                    textEl.textContent = window.t ? window.t('submit_data') : '提交';
                }
                if (success) {
                    submitBtn.classList.add('submit-success');
                    submitSuccessTimer = setTimeout(() => {
                        if (submitBtn.isConnected) {
                            submitBtn.classList.remove('submit-success');
                        }
                        submitSuccessTimer = null;
                    }, 500);
                } else {
                    submitBtn.classList.remove('submit-success');
                }
            }
            return submitBtn;
        }

        async function submitToDatabase() {
            // 防止重复提交
            if (isSubmitting) {
                console.log('[提交] 已有提交任务进行中，跳过');
                return;
            }

            // 检查是否选择了世界
            if (!WORLD_ID) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_world_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"));
                return;
            }

            // 设置提交状态并开启按钮环绕 loading（贯穿整次请求）
            isSubmitting = true;
            setSubmitButtonLoading(true);
            let submitOk = false;

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_submitting_data') : '正在提交数据...');
                const response = await fetch('/api/submit-to-database', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + AUTH_TOKEN
                    },
                    body: JSON.stringify({ user_id: USER_ID, world_id: WORLD_ID })
                });

                const data = await response.json();
                if (data.success) {
                    submitOk = true;
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_submit_detail', {total: data.total}) : `✓ 提交成功！共保存 ${data.total} 个文件到数据库`);
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_data_submitted') : '数据已提交到数据库');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_1aa29a088da7") : "提交失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_submit_failed') : '提交失败');
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_1aa29a088da7") : "提交失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_submit_failed') : '提交失败');
            } finally {
                // 仅在整次提交结束后关闭 loading；成功时附加短暂成功反馈
                isSubmitting = false;
                setSubmitButtonLoading(false, { success: submitOk });
            }
        }

        // ========== 自动提交功能 ==========
        let autoSubmitTimer = null;
        let countdownInterval = null;
        let nextSubmitTime = null;

        // ========== 自动刷新暂存文件功能 ==========
        let autoRefreshTimer = null;
        const AUTO_REFRESH_MIN_INTERVAL = 67000; // 67秒
        const AUTO_REFRESH_MAX_INTERVAL = 83000; // 83秒

        // ========== 算力定时刷新功能 ==========
        let computingPowerRefreshTimer = null;
        const COMPUTING_POWER_REFRESH_MIN_INTERVAL = 30000; // 30秒
        const COMPUTING_POWER_REFRESH_MAX_INTERVAL = 45000; // 45秒

        function toggleAutoSubmit() {
            const switchEl = document.getElementById('auto-submit-switch');
            if (switchEl.checked) {
                startAutoSubmit();
            } else {
                stopAutoSubmit();
            }
            saveAutoSubmitSettings();
        }

        function startAutoSubmit() {
            scheduleNextSubmit();
        }

        function stopAutoSubmit() {
            if (autoSubmitTimer) {
                clearTimeout(autoSubmitTimer);
                autoSubmitTimer = null;
            }
            if (countdownInterval) {
                clearInterval(countdownInterval);
                countdownInterval = null;
            }
            nextSubmitTime = null;
            updateCountdownDisplay();
        }

        function scheduleNextSubmit() {
            // 先清除已有的定时器，避免重复
            if (autoSubmitTimer) {
                clearTimeout(autoSubmitTimer);
                autoSubmitTimer = null;
            }

            const baseInterval = 60 * 1000; // 固定1分钟
            const randomDelay = Math.floor(Math.random() * 30000); // 0-30秒随机延迟

            const totalDelay = baseInterval + randomDelay;
            nextSubmitTime = Date.now() + totalDelay;

            console.log(`[自动提交] 已调度，${Math.round(totalDelay/1000)}秒后执行`);

            autoSubmitTimer = setTimeout(async () => {
                const switchEl = document.getElementById('auto-submit-switch');
                try {
                    console.log('[自动提交] 开始执行提交...');
                    await submitToDatabase();
                    console.log('[自动提交] 提交完成');
                } catch (error) {
                    console.error('[自动提交] 提交出错:', error);
                } finally {
                    // 无论成功失败，只要开关仍然开启，继续调度下一次
                    if (switchEl && switchEl.checked) {
                        scheduleNextSubmit();
                    }
                }
            }, totalDelay);

            updateCountdownDisplay();
            startCountdownUpdater();
        }

        function startCountdownUpdater() {
            if (countdownInterval) {
                clearInterval(countdownInterval);
            }
            countdownInterval = setInterval(updateCountdownDisplay, 1000);
        }

        function updateCountdownDisplay() {
            const countdownEl = document.getElementById('auto-submit-countdown');
            if (countdownEl) {
                countdownEl.style.display = 'none';
            }
        }

        function saveAutoSubmitSettings() {
            const switchEl = document.getElementById('auto-submit-switch');
            const enabled = switchEl.checked;
            
            // 使用cookie保存，设置1年有效期
            const expires = new Date();
            expires.setFullYear(expires.getFullYear() + 1);
            document.cookie = `autoSubmitEnabled=${enabled}; expires=${expires.toUTCString()}; path=/`;
            
            console.log(`[自动提交] 设置已保存: ${enabled}`);
        }

        function loadAutoSubmitSettings() {
            // 从cookie读取设置
            const cookies = document.cookie.split(';');
            let enabled = null;
            
            for (const cookie of cookies) {
                const [name, value] = cookie.trim().split('=');
                if (name === 'autoSubmitEnabled') {
                    enabled = value === 'true';
                    break;
                }
            }
            
            // 如果有保存的设置，恢复状态
            if (enabled !== null) {
                const switchEl = document.getElementById('auto-submit-switch');
                switchEl.checked = enabled;
                if (enabled) {
                    startAutoSubmit();
                }
                console.log(`[自动提交] 已恢复设置: ${enabled}`);
            }
            
            // 启动自动刷新暂存文件功能
            startAutoRefresh();
            // 启动算力定时刷新功能
            startComputingPowerRefresh();
        }

        function startAutoRefresh() {
            // 清除现有定时器
            if (autoRefreshTimer) {
                clearTimeout(autoRefreshTimer);
            }
            
            // 生成随机间隔时间 (67-83秒)
            const randomInterval = AUTO_REFRESH_MIN_INTERVAL + 
                Math.random() * (AUTO_REFRESH_MAX_INTERVAL - AUTO_REFRESH_MIN_INTERVAL);
            
            console.log(`[自动刷新] 已调度，${Math.round(randomInterval/1000)}秒后刷新暂存文件`);
            
            autoRefreshTimer = setTimeout(async () => {
                try {
                    console.log('[自动刷新] 开始刷新暂存文件...');
                    await refreshFiles();
                    console.log('[自动刷新] 暂存文件刷新完成');
                } catch (error) {
                    console.error('[自动刷新] 刷新暂存文件出错:', error);
                } finally {
                    // 无论成功失败，继续调度下一次刷新
                    startAutoRefresh();
                }
            }, randomInterval);
        }

        function stopAutoRefresh() {
            if (autoRefreshTimer) {
                clearTimeout(autoRefreshTimer);
                autoRefreshTimer = null;
                console.log('[自动刷新] 已停止');
            }
        }

        function startComputingPowerRefresh() {
            // 清除现有定时器
            if (computingPowerRefreshTimer) {
                clearTimeout(computingPowerRefreshTimer);
            }

            // 生成随机间隔时间 (30-45秒)
            const randomInterval = COMPUTING_POWER_REFRESH_MIN_INTERVAL +
                Math.random() * (COMPUTING_POWER_REFRESH_MAX_INTERVAL - COMPUTING_POWER_REFRESH_MIN_INTERVAL);

            console.log(`[算力刷新] 已调度，${Math.round(randomInterval/1000)}秒后刷新算力`);

            computingPowerRefreshTimer = setTimeout(async () => {
                try {
                    console.log('[算力刷新] 开始刷新算力...');
                    await loadComputingPower();
                    console.log('[算力刷新] 算力刷新完成');
                } catch (error) {
                    console.error('[算力刷新] 刷新算力出错:', error);
                } finally {
                    // 无论成功失败，继续调度下一次刷新
                    startComputingPowerRefresh();
                }
            }, randomInterval);
        }

        function stopComputingPowerRefresh() {
            if (computingPowerRefreshTimer) {
                clearTimeout(computingPowerRefreshTimer);
                computingPowerRefreshTimer = null;
                console.log('[算力刷新] 已停止');
            }
        }

        // 页面加载完成后恢复设置
        document.addEventListener('DOMContentLoaded', () => {
            setTimeout(loadAutoSubmitSettings, 500);
            
            // 添加页面卸载事件监听器，清理定时器
            window.addEventListener('beforeunload', () => {
                stopAutoRefresh();
                stopAutoSubmit();
            });
        });

        // ===== 用户消息排队机制 =====
        // AI 正在吞吐时，用户新输入不丢弃：进入队列并堆叠显示在输入框上方（不进聊天历史），
        // 当前任务 done/error 后自动按序发送，不打断正在进行的任务。
        const pendingUserMessages = [];
        let pendingDrainScheduled = false;
        let pendingDrainInFlight = false;
        let pendingQueueSendFailed = false;
        let pendingQueuedUserBubble = null;

        function enqueueUserMessage(message) {
            pendingUserMessages.push(message);
            renderPendingQueue();
            updateStatus(window.t
                ? window.t('status_message_queued', { count: pendingUserMessages.length })
                : `消息已加入队列（共 ${pendingUserMessages.length} 条），当前任务完成后自动发送`);
        }

        // 排队消息堆叠在输入框上方：内容再多也能看到将要发送什么；× 可随时移除
        function renderPendingQueue() {
            const container = document.getElementById('pendingQueueContainer');
            if (!container) return;
            container.innerHTML = '';
            pendingUserMessages.forEach((msg, index) => {
                const item = document.createElement('div');
                item.className = 'pending-queue-item';
                item.dataset.queuedMessage = msg;

                const text = document.createElement('button');
                text.type = 'button';
                text.className = 'pending-queue-text';
                text.textContent = msg;
                // 仅队首在发送失败后可点重试，其余保持只读展示
                text.disabled = !(index === 0 && pendingQueueSendFailed);
                if (!text.disabled) {
                    text.title = window.t ? window.t('retry_queued_message') : '发送失败，点击重试';
                }
                text.onclick = () => retryPendingUserMessage(msg);

                const removeBtn = document.createElement('button');
                removeBtn.type = 'button';
                removeBtn.className = 'pending-queue-remove';
                removeBtn.title = window.t ? window.t('remove_queued_message') : '移除该排队消息';
                removeBtn.textContent = '×';
                removeBtn.onclick = () => removePendingUserMessage(msg);

                item.appendChild(text);
                item.appendChild(removeBtn);
                container.appendChild(item);
            });
            container.style.display = pendingUserMessages.length ? 'flex' : 'none';
        }

        function removePendingUserMessage(message) {
            const idx = pendingUserMessages.indexOf(message);
            if (idx !== -1) {
                pendingUserMessages.splice(idx, 1);
                if (idx === 0) pendingQueueSendFailed = false;
            }
            renderPendingQueue();
        }

        function dequeueUserMessage(message) {
            const idx = pendingUserMessages.indexOf(message);
            if (idx !== -1) {
                pendingUserMessages.splice(idx, 1);
                if (idx === 0) pendingQueueSendFailed = false;
            }
            renderPendingQueue();
        }

        // 排队消息发送失败时撤掉本次未送达的用户气泡（气泡仅在发送时才进入聊天历史）
        function discardPendingQueuedUserBubble() {
            if (pendingQueuedUserBubble) pendingQueuedUserBubble.remove();
            pendingQueuedUserBubble = null;
        }

        // 队首发送失败后由用户点击重试：仅队首可点，且不与进行中任务/提问并发
        function retryPendingUserMessage(message) {
            if (!pendingQueueSendFailed || pendingUserMessages[0] !== message
                || isProcessing || pendingVerificationId) return;
            pendingQueueSendFailed = false;
            renderPendingQueue();
            schedulePendingDrain();
        }

        // 任务进入终态后延迟发送队首消息；任务创建成功才出队，失败时保留并等待用户点击重试
        function schedulePendingDrain() {
            if (pendingDrainScheduled || pendingDrainInFlight || pendingQueueSendFailed
                || pendingUserMessages.length === 0) return;
            pendingDrainScheduled = true;
            setTimeout(async () => {
                pendingDrainScheduled = false;
                if (pendingDrainInFlight || pendingQueueSendFailed || isProcessing || pendingVerificationId) return;
                const next = pendingUserMessages[0];
                if (next === undefined) return;
                pendingDrainInFlight = true;
                try {
                    // 队列消息发送时才以正常用户气泡进入聊天历史
                    const result = await sendMessage(next);
                    if (result && result.accepted) {
                        dequeueUserMessage(next);
                        pendingQueuedUserBubble = null;
                    } else {
                        discardPendingQueuedUserBubble();
                        if (pendingUserMessages[0] === next) {
                            pendingQueueSendFailed = true;
                            renderPendingQueue();
                            updateStatus(window.t
                                ? window.t('status_queued_message_send_failed')
                                : '排队消息发送失败，点击排队内容重试');
                        }
                    }
                } catch (err) {
                    console.error('发送排队消息失败:', err);
                    discardPendingQueuedUserBubble();
                    if (pendingUserMessages[0] === next) {
                        pendingQueueSendFailed = true;
                        renderPendingQueue();
                        updateStatus(window.t
                            ? window.t('status_queued_message_send_failed')
                            : '排队消息发送失败，点击排队内容重试');
                    }
                } finally {
                    pendingDrainInFlight = false;
                    if (!isProcessing && !pendingVerificationId && !pendingQueueSendFailed) {
                        schedulePendingDrain();
                    }
                }
            }, 400);
        }

        // recoveryOptions.skipSessionRecovery：会话自愈重发的请求不再二次自愈，防止递归
        async function sendMessage(customMessage = null, isSystemMessage = false, recoveryOptions = null) {
            console.log('sendMessage called, isProcessing:', isProcessing, 'pendingVerificationId:', pendingVerificationId);

            // Disable send button immediately to prevent multiple clicks
            const sendBtn = document.getElementById('send-btn');
            if (sendBtn) {
                sendBtn.disabled = true;
                sendBtn.classList.add('sending');
                console.log('Button disabled and sending class added');
            }

            if (!sessionId) {
                console.log('No sessionId, re-enabling button');
                if (sendBtn) {
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                }
                return;
            }

            // 如果有待处理的验证，优先走验证提交路由（不受 isProcessing 限制）
            if (pendingVerificationId) {
                let message;
                let fromInput = false;
                if (customMessage) {
                    message = customMessage;
                } else {
                    const input = document.getElementById('message-input');
                    message = input.value.trim();
                    if (!message) {
                        if (sendBtn) {
                            sendBtn.disabled = false;
                            sendBtn.classList.remove('sending');
                        }
                        return;
                    }
                    // 成功后再清空，避免提交失败时丢失草稿
                    fromInput = true;
                }
                // 保持 isProcessing = true，Expert 仍在处理中
                await submitVerificationAnswer(message, { fromInput });
                // 提交失败时恢复发送按钮，便于用户重试
                if (sendBtn && pendingVerificationId) {
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                }
                return;
            }

            if (isProcessing || (pendingUserMessages.length > 0 && !pendingDrainInFlight)) {
                console.log('Already processing or messages pending, queueing user message');
                // 当前任务运行或已有排队消息时，新输入按序入队；队列自行发送时跳过此分支
                if (customMessage) {
                    // 按钮等系统触发（如「重新生成形象图」）：同样入队展示，发送时以普通气泡呈现
                    enqueueUserMessage(customMessage);
                } else {
                    const input = document.getElementById('message-input');
                    const queued = input.value.trim();
                    if (queued) {
                        input.value = '';
                        input.style.height = 'auto';
                        syncSendBtnLayout();
                        enqueueUserMessage(queued);
                    }
                }
                if (!isProcessing) schedulePendingDrain();
                if (sendBtn) {
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                }
                return;
            }

            // 立即设置 isProcessing 为 true，防止重复调用
            isProcessing = true;
            console.log('isProcessing set to true');

            const hasVideoAttachment = !!(window.ScriptWriterVideo && window.ScriptWriterVideo.hasVideo());
            const hasVideoDraft = !!(window.ScriptWriterVideo && window.ScriptWriterVideo.hasAttachment());
            let videoUrlForTask = '';
            let videoUrlForDisplay = '';
            let extractedScriptForTask = '';
            if (hasVideoDraft && !hasVideoAttachment) {
                showError(typeof window !== 'undefined' && window.t ? window.t('script_video_not_ready') : (typeof window !== 'undefined' && window.t ? window.t("legacy_d4cf1733ddaa") : "视频尚未上传完成，请等待成功或移除后重试"));
                isProcessing = false;
                schedulePendingDrain();
                sendBtn.disabled = false;
                sendBtn.classList.remove('sending');
                return;
            }
            if (hasVideoAttachment) {
                videoUrlForDisplay = window.ScriptWriterVideo.getVideoUrl();
                videoUrlForTask = videoUrlForDisplay;
                extractedScriptForTask = window.ScriptWriterVideo.getExtractedScript();
            }
            let message;
            if (customMessage) {
                message = customMessage;
            } else {
                const input = document.getElementById('message-input');
                message = input.value.trim();
                if (!message && !hasVideoAttachment) {
                    // Re-enable button if no message and no video
                    isProcessing = false;
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                    return;
                }
                input.value = '';
                input.style.height = 'auto';
                syncSendBtnLayout();
            }
            if (!message && hasVideoAttachment) {
                message = tOr('prompt_video_rewrite', '请分析这个视频并改写为剧本，保留核心剧情，优化节奏、对白和画面表现');
            }
            const displayMessage = message;

            let sentUserBubble;
            if (isSystemMessage) {
                sentUserBubble = addMessage('user', `🔄 ${displayMessage}`, videoUrlForDisplay);
            } else {
                sentUserBubble = addMessage('user', displayMessage, videoUrlForDisplay);
            }
            // 队列排空发送时记下气泡，发送失败要撤掉，避免留下未送达的气泡
            if (pendingDrainInFlight) pendingQueuedUserBubble = sentUserBubble;
            if (hasVideoAttachment) {
                window.ScriptWriterVideo.completeSent();
            }

            showTypingIndicator();
            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ai_thinking') : 'AI 思考中...');

            let timeoutId;
            let hasStartedReceiving = false;
            let taskCreated = false;
            
            try {
                const controller = new AbortController();

                // 使用全局变量 AUTH_TOKEN
                const selector = document.getElementById('model-selector');
                const selectedOption = selector?.options[selector.selectedIndex];
                const modelId = selectedOption?.dataset?.modelId;
                const vendorId = selectedOption?.dataset?.vendorId;

                if (!modelId) {
                    hideTypingIndicator();
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_model_unavailable') : (typeof window !== 'undefined' && window.t ? window.t("legacy_4b43003ad693") : "当前模型不可用，请重新加载模型列表"));
                    isProcessing = false;
                    schedulePendingDrain();
                    const sendBtn = document.getElementById('send-btn');
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                    return;
                }

                // 本轮对话选中的生图模型写入任务请求，创建 agent_tasks 快照时作为 request 级来源。
                // 下一条消息生效；当前已运行任务不受影响。
                const imageModelSelector = document.getElementById('text-to-image-model-selector');
                const imageModelTaskId = imageModelSelector?.value
                    ? parseInt(imageModelSelector.value, 10)
                    : null;
                const imageModelName = imageModelSelector?.options?.[imageModelSelector.selectedIndex]?.dataset?.conciseName
                    || imageModelSelector?.options?.[imageModelSelector.selectedIndex]?.textContent || '';
                const imagePreferences = {};
                if (imageModelTaskId && !Number.isNaN(imageModelTaskId)) {
                    imagePreferences.task_id = imageModelTaskId;
                }
                if (imageModelName) {
                    imagePreferences.model_name = imageModelName;
                }

                if (hasVideoAttachment) {
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('script_video_preparing') : '正在理解视频并准备改写素材...');
                    message = await window.ScriptWriterVideo.prepareMessage(message, videoUrlForTask, extractedScriptForTask);
                }

                // 5 分钟守卫只覆盖「任务创建请求 + SSE 首包」，必须在视频提取完成之后才启动：
                // 提取（关键帧/ASR/VL 生成）是分钟级等待，自带进度展示与 30 分钟轮询上限；
                // 提前挂表会在提取阶段误报「请求超时」并 abort 尚未发出的任务请求，
                // 前端锁死而后端仍在跑（2026-12-08 视频改写超时事故）。
                timeoutId = setTimeout(() => {
                    if (!hasStartedReceiving) {
                        controller.abort();
                        hideTypingIndicator();
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_timeout_retry') : (typeof window !== 'undefined' && window.t ? window.t("legacy_acd97886e8c4") : "请求超时，请稍后重试。"));
                    }
                }, 300000);

                const taskResponse = await fetch(`/api/session/${sessionId}/task`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + AUTH_TOKEN
                    },
                    body: JSON.stringify({
                        message,
                        ...(videoUrlForTask ? { video_urls: [videoUrlForTask] } : {}),
                        ...(AUTH_TOKEN ? { auth_token: AUTH_TOKEN } : {}),
                        model: selector?.value || '',
                        model_id: modelId,
                        vendor_id: vendorId ? parseInt(vendorId) : 1,
                        language: localStorage.getItem('zjt_locale') || 'zh-CN',
                        ...(Object.keys(imagePreferences).length > 0
                            ? { image_preferences: imagePreferences }
                            : {}),
                        ...getThinkingParams(),
                        intervention_level: getInterventionLevel()
                    }),
                    signal: controller.signal
                });

                const taskData = await taskResponse.json();
                
                if (!taskResponse.ok || !taskData.success) {
                    // 检查 token 是否过期
                    if (checkTokenExpired(taskData, taskResponse)) {
                        hideTypingIndicator();
                        isProcessing = false;
                        const sendBtn = document.getElementById('send-btn');
                        sendBtn.disabled = false;
                        sendBtn.classList.remove('sending');
                        return;
                    }
                    // 检查是否是算力不足错误
                    if (taskData.error === '算力不足' || taskData.message?.includes('算力不足')) {
                        alert('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('alert_insufficient_power') : (typeof window !== 'undefined' && window.t ? window.t("legacy_60ffbe5e70cb") : "算力不足\n\n您的算力不足，请充值后继续使用。")));
                        hideTypingIndicator();
                        isProcessing = false;
                        const sendBtn = document.getElementById('send-btn');
                        if (sendBtn) { sendBtn.disabled = false; sendBtn.classList.remove('sending'); }
                        schedulePendingDrain();
                        return;
                    }
                    // 会话不可用（404：会话不存在或非本人会话——例如复用了他人会话、会话已被清理）：
                    // 自愈一次，新建会话并原样重发当前消息；重试请求不再自愈，避免循环
                    if (taskResponse.status === 404 && !hasVideoAttachment && !(recoveryOptions && recoveryOptions.skipSessionRecovery)) {
                        clearTimeout(timeoutId); // 本次请求已结束，防止旧的超时定时器稍后误报
                        return await recoverBrokenSession(message, isSystemMessage);
                    }
                    // 其他错误
                    throw new Error(taskData.message || taskData.error || `HTTP ${taskResponse.status}: ${taskResponse.statusText}`);
                }
                const taskId = taskData.task_id;
                taskCreated = true;

                // 本轮回复的气泡容器：整次任务只创建一次，message 事件向其中累加。
                // 不可移入下方 onMessage 回调——progress/tool_call/heartbeat 等每条
                // SSE 事件都会触发回调，误建气泡会堆积空白白点并顶走提问选项卡片。
                const messageDiv = addMessage('assistant', '');
                let contentDiv = messageDiv.querySelector('.message-content');

                // 重置全局 fullText 变量
                fullText = '';
                let startTime = Date.now();

                const eventSource = SSEClient.createEventStream(`/api/task/${taskId}/stream`, {
                    onMessage: async (data) => {
                        if (!hasStartedReceiving) {
                            hasStartedReceiving = true;
                            hideTypingIndicator(); // 收到第一个消息时才移除打字指示器
                            const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
                            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ai_replying', {elapsed: elapsed}) : `AI 正在回复... (等待了 ${elapsed}s)`);
                            clearTimeout(timeoutId);
                        }
                        
                        if (data.type === 'message') {
                            hideToolCalls(); // 收到文本消息时隐藏工具调用指示器
                            if (data.content) {
                                // 如果 verification 出现过，创建新 div（此时 verification 已在 DOM 中）
                                if (needsNewMessageDiv) {
                                    const newDiv = addMessage('assistant', '');
                                    contentDiv = newDiv.querySelector('.message-content');
                                    fullText = '';
                                    needsNewMessageDiv = false;
                                }
                                const shouldStick = isChatNearBottom();
                                fullText += data.content + '\n\n';
                                contentDiv.innerHTML = renderMarkdown(fullText);
                                scrollToBottom({ shouldStick });
                            }
                        } else if (data.type === 'progress') {
                            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_executing', {step: data.step || ''}) : `执行中: ${data.step || ''}`);
                        } else if (data.type === 'tool_call') {
                            // 实时显示工具调用
                            if (data.tool_names && data.tool_names.length > 0) {
                                showToolCalls(data.tool_names);
                                markGeneratingOnImageTools(data.tool_names);
                            }
                        } else if (data.type === 'context_compression') {
                            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_context_compressed') : '上下文已自动压缩，继续回复中...');
                            console.log('[SSE] 上下文压缩事件:', data.reason);
                        } else if (data.type === 'done') {
                            eventSource.close();
                            hideTypingIndicator(); // 确保移除打字指示器
                            hideToolCalls(); // 确保移除工具调用指示器
                            // 终态统一走 resetProcessingState()：立即排空排队消息，不再等文件接口
                            resetProcessingState();
                            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_done') : '完成');
                            // 刷新算力显示
                            loadComputingPower();
                            // 文件刷新与排队消息排空解耦，避免文件接口延迟阻塞下一轮对话
                            try {
                                refreshFiles().catch(err => console.error('刷新文件列表失败:', err));
                            } catch (err) {
                                console.error('调用refreshFiles失败:', err);
                            }
                        } else if (data.type === 'error') {
                            eventSource.close();
                            hideToolCalls(); // 确保移除工具调用指示器
                            showError((typeof window !== 'undefined' && window.t ? window.t('error_task_execution', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_b57d1c91b12b") : "任务执行错误: ") + data.error));
                            resetProcessingState();
                        } else if (data.type === 'human_verification_required') {
                            hideToolCalls(); // ask_user 工具调用完成，隐藏指示器
                            const verification = data.verification || {};
                            console.log('[SSE] Received human_verification_required:', verification);
                            handleHumanVerification(verification);
                        } else if (data.type === 'verification_timeout') {
                            console.log('[SSE] Received verification_timeout:', data);
                            handleVerificationTimeout(data.verification_id);
                        } else if (data.type === 'status') {
                            if (data.status) updateStatus(data.status);
                        }
                    },
                    onError: (error) => {
                        // 关闭当前连接
                        eventSource.close();

                    // 检查后端任务状态，确认是否真的完成
                    checkTaskStatus(taskId).then(taskStatus => {
                        if (taskStatus === 'completed' || taskStatus === 'failed' || taskStatus === 'cancelled') {
                            // 任务已结束，安全重置状态
                            resetProcessingState();
                            if (!hasStartedReceiving) {
                                showError(typeof window !== 'undefined' && window.t ? window.t('error_connection_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_cad261b3ba9e") : "连接失败，请重试"));
                            }
                        } else {
                            // 任务仍在运行，保持旋转状态并尝试重连
                            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_reconnecting') : '连接中断，正在重连...');
                            setTimeout(() => {
                                reconnectSSE(taskId, messageDiv, contentDiv, startTime, 0, eventSource.getLastEventId());
                            }, 2000);
                        }
                    }).catch(() => {
                        // If status lookup also fails, the backend is likely unavailable.
                        // End the local sending state so the user is not trapped in loading.
                        hideTypingIndicator();
                        hideToolCalls();
                        resetProcessingState();
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_connection_lost') : '连接中断，请刷新页面后重试');
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_connection_lost') : (typeof window !== 'undefined' && window.t ? window.t("legacy_9bf4351c5d51") : "连接中断，无法确认任务状态，请刷新页面后重试"));
                    });
                    }
                });

                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ready') : '就绪');
                // 任务已创建并挂上 SSE：排队排空据此出队（失败路径不返回 accepted）
                return { accepted: true, taskId };
            } catch (error) {
                hideTypingIndicator();
                clearTimeout(timeoutId);
                if (error && error.authExpired) {
                    // 登录过期 / 账号不一致：handleTokenExpired / handleUserMismatch 已接管
                    //（自动续期刷新页面或跳登录页），这里只收尾，不再叠加报错
                    isProcessing = false;
                    const sendBtn = document.getElementById('send-btn');
                    sendBtn.disabled = false;
                    sendBtn.classList.remove('sending');
                    return;
                }
                // 用户在视频提取等待中移除了附件（error.cancelled）：按「未发送」收尾，不弹错误
                if (!(error && error.cancelled)) {
                    if (error.name === 'AbortError') {
                        showError(tOr('error_orchestrator_timeout', (typeof window !== 'undefined' && window.t ? window.t("legacy_93a4a142e79d") : "请求超时。剧本编排系统需要较长时间处理，请稍后重试。")));
                    } else {
                        showError(tOr('error_send_message_failed', (typeof window !== 'undefined' && window.t ? window.t("legacy_20058901602b") : "发送消息失败: {error}"), { error: error.message }));
                    }
                }
                if (hasVideoAttachment && !taskCreated) {
                    removeLastUserBubble();
                    if (!customMessage && !isSystemMessage) {
                        const input = document.getElementById('message-input');
                        if (input && !input.value.trim()) {
                            input.value = displayMessage;
                            input.style.height = 'auto';
                            syncSendBtnLayout();
                        }
                    }
                }
                updateStatus(tOr('status_ready', '就绪'));
                // 只在 catch 中重置状态，不用 finally（因为 EventSource 是异步的）
                isProcessing = false;
                const sendBtn = document.getElementById('send-btn');
                sendBtn.disabled = false;
                sendBtn.classList.remove('sending');
                // 发送失败时队列里可能还有待发消息：继续排空（队首失败由排空逻辑保留并等待重试）
                schedulePendingDrain();
            }
        }

        // 检查任务状态
        async function checkTaskStatus(taskId) {
            const response = await fetch(`/api/task/${taskId}/status`, {
                headers: { 'Authorization': 'Bearer ' + AUTH_TOKEN }
            });
            if (!response.ok) throw new Error('Failed to check task status');
            const data = await response.json();
            return data.task?.status;
        }

        async function recoverActiveTaskStream(currentSessionId) {
            try {
                const response = await fetch(`/api/session/${currentSessionId}/latest-task`, {
                    headers: { 'Authorization': 'Bearer ' + AUTH_TOKEN }
                });
                const data = await response.json();
                if (checkTokenExpired(data, response) || !response.ok || !data.success || !data.task) return;

                const task = data.task;
                if (!['running', 'pending', 'waiting_human'].includes(task.status)) return;

                isProcessing = true;
                restoreSendButtonIdle();
                reconnectSSE(
                    task.task_id,
                    null,
                    null,
                    Date.now(),
                    0,
                    Number(task.last_event_id) || 0
                );
            } catch (error) {
                console.error('恢复活跃任务流失败:', error);
            }
        }

        // 重置处理状态
        function resetProcessingState() {
            isProcessing = false;
            pendingVerificationId = null;
            pendingVerificationData = null;
            restoreSendButtonIdle();
            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ready') : '就绪');
            // 终态兜底：清除图片生成中标识 + 尝试排空排队消息（幂等）
            clearAllImageGenerating();
            schedulePendingDrain();
        }

        // 重连SSE（最多重连5次）
        function reconnectSSE(taskId, messageDiv, contentDiv, startTime, retryCount = 0, lastEventId = 0) {
            const MAX_RETRIES = 5;
            let hasStartedReceiving = false;

            if (retryCount >= MAX_RETRIES) {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_reconnect_failed') : '重连失败，请刷新页面重试');
                resetProcessingState();
                showError(typeof window !== 'undefined' && window.t ? window.t('error_connection_lost') : (typeof window !== 'undefined' && window.t ? window.t("legacy_fcdb336ac8d8") : "连接中断，已尝试重连5次失败，请刷新页面"));
                return null;
            }

            const newEventSource = SSEClient.createEventStream(`/api/task/${taskId}/stream`, {
                onMessage: async (data) => {
                    if (!hasStartedReceiving) {
                        hasStartedReceiving = true;
                        hideTypingIndicator();
                        const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ai_replying', {elapsed: elapsed}) : `AI 正在回复... (等待了 ${elapsed}s)`);
                    }

                    if (data.type === 'message') {
                        hideToolCalls();
                        if (data.content) {
                            // 首连尚未收到任何消息就断线时 contentDiv 为空，同样需要新建气泡
                            if (!contentDiv || needsNewMessageDiv) {
                                const newDiv = addMessage('assistant', '');
                                contentDiv = newDiv.querySelector('.message-content');
                                fullText = '';
                                needsNewMessageDiv = false;
                            }
                            const shouldStick = isChatNearBottom();
                            fullText += data.content + '\n\n';
                            contentDiv.innerHTML = renderMarkdown(fullText);
                            scrollToBottom({ shouldStick });
                        }
                    } else if (data.type === 'progress') {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_executing', {step: data.step || ''}) : `执行中: ${data.step || ''}`);
                    } else if (data.type === 'tool_call') {
                        if (data.tool_names && data.tool_names.length > 0) {
                            showToolCalls(data.tool_names);
                            markGeneratingOnImageTools(data.tool_names);
                        }
                    } else if (data.type === 'context_compression') {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_context_compressed') : '上下文已自动压缩，继续回复中...');
                    } else if (data.type === 'done') {
                        newEventSource.close();
                        hideToolCalls();
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_done') : '完成');
                        resetProcessingState();
                        loadComputingPower();
                        try {
                            refreshFiles().catch(err => console.error('刷新文件列表失败:', err));
                        } catch (err) {
                            console.error('调用refreshFiles失败:', err);
                        }
                    } else if (data.type === 'error') {
                        newEventSource.close();
                        hideToolCalls();
                        showError((typeof window !== 'undefined' && window.t ? window.t('error_task_execution', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_b57d1c91b12b") : "任务执行错误: ") + data.error));
                        resetProcessingState();
                    } else if (data.type === 'human_verification_required') {
                        hideToolCalls();
                        const verification = data.verification || {};
                        handleHumanVerification(verification);
                    } else if (data.type === 'verification_timeout') {
                        handleVerificationTimeout(data.verification_id);
                    } else if (data.type === 'status') {
                        if (data.status) updateStatus(data.status);
                    }
                },
                onError: (error) => {
                    newEventSource.close();
                checkTaskStatus(taskId).then(taskStatus => {
                    if (taskStatus === 'completed' || taskStatus === 'failed' || taskStatus === 'cancelled') {
                        resetProcessingState();
                    } else {
                        updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_reconnect_retry', {count: retryCount + 1, max: MAX_RETRIES}) : `重连失败，2秒后再次尝试 (${retryCount + 1}/${MAX_RETRIES})...`);
                        setTimeout(() => {
                            reconnectSSE(taskId, messageDiv, contentDiv, startTime, retryCount + 1, newEventSource.getLastEventId());
                        }, 2000);
                    }
                }).catch(() => {
                    hideTypingIndicator();
                    hideToolCalls();
                    resetProcessingState();
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_reconnect_final') : '重连失败，请刷新页面');
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_connection_lost') : (typeof window !== 'undefined' && window.t ? window.t("legacy_674e0553be6b") : "重连失败，无法确认任务状态，请刷新页面后重试"));
                });
                }
            }, { lastId: lastEventId });

            return newEventSource;
        }

        function configureMarked() {
            if (typeof marked !== 'undefined') {
                const renderer = new marked.Renderer();
                renderer.link = function(href, title, text) {
                    const url = href.href || '';
                    const safeUrl = /^(https?:\/\/|mailto:|\/)/.test(url) ? escapeHtml(url) : '#';
                    const safeTitle = title ? ` title="${escapeHtml(title)}"` : '';
                    return `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer"${safeTitle}>${escapeHtml(href.text || '')}</a>`;
                };
                renderer.image = function(href, title, text) {
                    const url = href.href || href || '';
                    const safeUrl = /^(https?:\/\/|\/|data:)/.test(url) ? escapeHtml(url) : '#';
                    const safeAlt = escapeHtml(text || '');
                    const safeTitle = title ? ` title="${escapeHtml(title)}"` : '';
                    return `<img src="${safeUrl}" alt="${safeAlt}"${safeTitle}>`;
                };

                marked.setOptions({
                    renderer: renderer,
                    highlight: function(code, lang) {
                        if (typeof hljs !== 'undefined' && lang && hljs.getLanguage(lang)) {
                            try {
                                return hljs.highlight(code, { language: lang }).value;
                            } catch (err) {}
                        }
                        // 确保代码被正确转义，防止HTML标签破坏页面结构
                        return code.replace(/&/g, '&amp;')
                                   .replace(/</g, '&lt;')
                                   .replace(/>/g, '&gt;')
                                   .replace(/"/g, '&quot;')
                                   .replace(/'/g, '&#39;');
                    },
                    breaks: true,
                    gfm: true
                });
            }
        }

        // 净化统一走 window.secureSanitize（web/js/security.js，DOMPurify 白名单）。
        // 旧的正则版 sanitizeHtml 存在多处绕过（无引号 javascript:、实体编码、
        // "/" 属性分隔绕过 on* 移除等），已删除，勿再恢复。
        function renderMarkdown(content) {
            if (typeof marked !== 'undefined' && typeof window.secureSanitize === 'function' && typeof window.DOMPurify !== 'undefined') {
                try {
                    return window.secureSanitize(marked.parse(content));
                } catch (error) {
                    return escapeHtml(content);
                }
            }
            return escapeHtml(content);
        }

        function getUserMessageTextForDisplay(content) {
            return String(content || '')
                .replace(/\r\n/g, '\n')
                .replace(/\n*\[输出语言要求\]\s*\n[\s\S]*?(?=\n\n\[|$)/g, '')
                .replace(/\n*\[(?:用户图片偏好|用户视频偏好)\]\s*[^\n]*/g, '')
                .replace(/\n{3,}/g, '\n\n')
                .trim();
        }

        function addMessage(role, content, videoUrl = '') {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const welcome = messagesDiv.querySelector('.welcome-card');
            if (welcome) {
                stopCarouselAutoplay();
                welcome.remove();
            }

            const messageDiv = document.createElement('div');
            messageDiv.className = `message ${role}-message`;

            let renderedContent;
            if (role === 'assistant') {
                renderedContent = renderMarkdown(content);
            } else {
                renderedContent = escapeHtml(getUserMessageTextForDisplay(content));
            }

            let videoHtml = '';
            if (videoUrl) {
                const safeUrl = escapeHtmlAttr(videoUrl);
                videoHtml = `<div class="message-video"><video controls playsinline preload="metadata" src="${safeUrl}"></video></div>`;
            }

            messageDiv.innerHTML = `<div class="message-content">${videoHtml}${renderedContent}</div>`;
            messagesDiv.appendChild(messageDiv);
            scrollToBottom({ force: role === 'user', shouldStick });
            return messageDiv;
        }

        function showTypingIndicator() {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const indicator = document.createElement('div');
            indicator.className = 'typing-indicator';
            indicator.id = 'typing-indicator';
            indicator.innerHTML = `
                <div class="typing-dots">
                    <span></span><span></span><span></span>
                </div>
                <span class="typing-text">剧本编排中...</span>
            `;
            messagesDiv.appendChild(indicator);
            scrollToBottom({ shouldStick });
        }

        function hideTypingIndicator() {
            const indicator = document.getElementById('typing-indicator');
            if (indicator) indicator.remove();
        }

        // ===== 工具调用实时显示 =====
        const TOOL_NAME_MAP = {
            'call_agent': '🤖 调用专家',
            'ask_user': '❓ 向用户提问',
            'load_sop': '📋 加载流程',
            'write_file': '📝 写入文件',
            'read_file': '📖 读取文件',
            'list_files': '📂 列出文件',
            'generate_text_to_image': '🎨 生成图片',
            'generate_text_to_video': '🎬 生成视频',
            'image_to_video': '🎬 图生视频',
            'edit_image': '✏️ 编辑图片',
            'fetch_image_as_base64': '🖼️ 获取图片',
            'submit_video_project': '📤 提交视频任务',
            'search_web': '🔍 搜索网络',
        };

        function getToolDisplayName(toolName) {
            return TOOL_NAME_MAP[toolName] || `🔧 ${toolName}`;
        }

        function showToolCalls(toolNames) {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            // 移除已有的工具调用指示器
            const existing = document.getElementById('tool-call-indicator');
            if (existing) existing.remove();

            const indicator = document.createElement('div');
            indicator.className = 'tool-call-indicator';
            indicator.id = 'tool-call-indicator';

            let html = '';
            for (const name of toolNames) {
                html += `<div class="tool-call-item">
                    <div class="tool-spinner"></div>
                    <span class="tool-name">${escapeHtml(getToolDisplayName(name))}</span>
                </div>`;
            }
            indicator.innerHTML = html;
            messagesDiv.appendChild(indicator);
            scrollToBottom({ shouldStick });
        }

        function hideToolCalls() {
            const indicator = document.getElementById('tool-call-indicator');
            if (indicator) {
                indicator.classList.add('fade-out');
                setTimeout(() => indicator.remove(), 500);
            }
        }

        const CHAT_NEAR_BOTTOM_PX = 100;
        const CHAT_NEW_CONTENT_BTN_ID = 'chat-new-content-btn';

        function isChatNearBottom() {
            const messagesDiv = document.getElementById('chat-messages');
            if (!messagesDiv) return true;
            return messagesDiv.scrollHeight - messagesDiv.scrollTop - messagesDiv.clientHeight <= CHAT_NEAR_BOTTOM_PX;
        }

        // 「下方有新内容」箭头（钉在输入区顶边，持续向下浮动）
        function setNewContentHintVisible(visible) {
            const hint = document.getElementById(CHAT_NEW_CONTENT_BTN_ID);
            if (hint) hint.classList.toggle('is-visible', visible);
        }

        // 用户自行滚回底部后新内容已可见，撤掉箭头
        function handleChatScroll() {
            if (isChatNearBottom()) setNewContentHintVisible(false);
        }

        function scrollToBottom(options) {
            const messagesDiv = document.getElementById('chat-messages');
            if (!messagesDiv) return;
            const force = options === true || (options && options.force === true);
            const hasFollowDecision = options && typeof options === 'object' && 'shouldStick' in options;
            const shouldStick = force || (hasFollowDecision ? options.shouldStick : isChatNearBottom());
            if (!shouldStick) {
                // 用户正在阅读历史：不抢视野，只亮箭头提醒下方有新内容
                setNewContentHintVisible(true);
                return;
            }
            setNewContentHintVisible(false);
            messagesDiv.scrollTop = messagesDiv.scrollHeight;
        }

        function initNewContentHint() {
            const messagesDiv = document.getElementById('chat-messages');
            if (messagesDiv) {
                messagesDiv.addEventListener('scroll', handleChatScroll, { passive: true });
            }
            const hint = document.getElementById(CHAT_NEW_CONTENT_BTN_ID);
            if (hint) {
                hint.addEventListener('click', () => scrollToBottom({ force: true }));
            }
        }

        function updateStatus(text) {
            const statusElement = document.getElementById('status-text');
            if (statusElement) {
                statusElement.textContent = text;
            }
        }

        function restoreSendButtonIdle() {
            const sendBtn = document.getElementById('send-btn');
            if (sendBtn) {
                sendBtn.disabled = false;
                sendBtn.classList.remove('sending');
            }
        }

        function findVerificationCard(verificationId) {
            if (verificationId) {
                const escaped = (window.CSS && typeof CSS.escape === 'function')
                    ? CSS.escape(String(verificationId))
                    : String(verificationId).replace(/["\\]/g, '\\$&');
                const card = document.querySelector(`.verification-question[data-verification-id="${escaped}"]`);
                if (card) return card;
            }
            const cards = document.querySelectorAll('.verification-question:not(.is-expired)');
            return cards.length ? cards[cards.length - 1] : null;
        }

        function expireVerificationUI(verificationId) {
            const card = findVerificationCard(verificationId);
            if (!card) return;
            card.classList.add('is-expired');
            card.querySelectorAll('.option-btn').forEach((btn) => {
                btn.disabled = true;
                btn.setAttribute('aria-disabled', 'true');
            });
            if (!card.querySelector('.verification-expired-badge')) {
                const badge = document.createElement('p');
                badge.className = 'verification-expired-badge';
                badge.textContent = window.t ? window.t('verification_expired_hint') : '提问已超时，选项已失效';
                card.appendChild(badge);
            }
        }

        function handleVerificationTimeout(verificationId) {
            expireVerificationUI(verificationId || pendingVerificationId);
            if (!pendingVerificationId || !verificationId || pendingVerificationId === verificationId) {
                pendingVerificationId = null;
                pendingVerificationData = null;
                const input = document.getElementById('message-input');
                if (input) {
                    input.placeholder = window.t ? window.t('placeholder_message') : '输入消息...';
                }
                isProcessing = false;
                restoreSendButtonIdle();
                clearAllImageGenerating();
                schedulePendingDrain();
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_ready') : '就绪');
            }
            showError(typeof window !== 'undefined' && window.t ? window.t('error_verification_timeout') : (typeof window !== 'undefined' && window.t ? window.t("legacy_19389e4e3242") : "验证已超时，请重新发送消息"));
        }

        function isVerificationCardActive(card, verificationId) {
            if (!pendingVerificationId) return false;
            if (verificationId && pendingVerificationId !== verificationId) return false;
            if (card && card.classList.contains('is-expired')) return false;
            return true;
        }

        function handleHumanVerification(verification) {
            // 隐藏 typing indicator
            hideTypingIndicator();

            // 标记：后续 message 事件需要创建新 div（延迟到 message 到达时创建，确保在 verification 之后）
            needsNewMessageDiv = true;

            // 设置待处理验证信息
            pendingVerificationId = verification.verification_id;
            pendingVerificationData = verification;

            // 显示验证问题
            const messageDiv = addMessage('assistant', '');
            const contentDiv = messageDiv.querySelector('.message-content');
            const verificationIdAttr = window.escapeHtmlAttr
                ? window.escapeHtmlAttr(verification.verification_id || '')
                : String(verification.verification_id || '');

            // 构造 HTML（innerHTML 直写以保留 button；文案均已转义）
            let html = `<div class="verification-question" data-verification-id="${verificationIdAttr}">`;
            html += `<strong class="verification-title">${escapeHtml(verification.title)}</strong>`;
            html += `<p class="verification-description">${escapeHtml(verification.description)}</p>`;

            // 如果有选项，显示选择按钮
            if (verification.options && verification.options.length > 0) {
                html += `<p class="verification-click-hint">${escapeHtml(typeof window !== 'undefined' && window.t ? window.t('verification_click_hint') : '请点击下方选项作答')}</p>`;
                html += `<div class="verification-options">`;
                verification.options.forEach((option, index) => {
                    const optionText = normalizeAskOption(option);
                    // 归一化后为空（模型返回了无法识别的结构）时跳过，避免出现空白/[object Object]按钮
                    if (!optionText) return;
                    const escapedOption = escapeHtml(optionText);
                    html += `<button type="button" class="option-btn" data-option-index="${index}">`;
                    html += `${escapedOption}</button>`;
                });
                // 添加"其他"按钮
                html += `<button type="button" class="option-btn option-other-btn" data-option-other="true">`;
                html += `${window.t ? window.t('btn_other') : '其他'}</button>`;
                html += `</div>`;
            }

            html += `</div>`;

            contentDiv.innerHTML = html;

            // 为选项按钮添加事件监听器
            const optionBtns = contentDiv.querySelectorAll('.option-btn');
            const input = document.getElementById('message-input');
            const sendBtn = document.getElementById('send-btn');
            const card = contentDiv.querySelector('.verification-question');

            optionBtns.forEach(btn => {
                btn.addEventListener('click', (e) => {
                    const target = e.currentTarget;
                    if (!isVerificationCardActive(card, verification.verification_id)) {
                        return;
                    }
                    const isOther = target.dataset.optionOther === 'true';

                    if (isOther) {
                        // 点击"其他"按钮，焦点转移到下方的消息输入框
                        input.placeholder = window.t ? window.t('placeholder_custom_answer') : '请输入您的自定义答案...';
                        input.focus();
                        restoreSendButtonIdle();
                        updateStatus('💬 ' + (typeof window !== 'undefined' && window.t ? window.t('status_custom_answer') : '请在下方输入框中输入您的自定义答案'));
                        console.log('[VERIFICATION] 用户选择"其他"，等待自定义输入');
                    } else {
                        // 点击预设选项，直接提交（无需用户再输入）
                        // fromInput=false：不清理输入框草稿
                        const index = target.dataset.optionIndex;
                        const option = verification.options[index];
                        // 提交归一化后的文案而非原始元素：options 若为对象，原样提交会把
                        // 整个对象存进会话记录（[object Object] 事故的一部分）
                        const optionText = option ? normalizeAskOption(option) : '';
                        if (optionText) {
                            console.log('[VERIFICATION] 用户选择选项:', optionText);
                            // 提交中禁用按钮，避免重复点击
                            if (sendBtn) {
                                sendBtn.disabled = true;
                                sendBtn.classList.add('sending');
                            }
                            submitVerificationAnswer(optionText, { fromInput: false }).finally(() => {
                                // 失败仍 pending：恢复以便重试；成功保持 sending 等 AI 继续
                                if (pendingVerificationId) {
                                    restoreSendButtonIdle();
                                }
                            });
                        }
                    }
                });
            });

            // 启用输入框与发送按钮：原始 sendMessage 在发起任务时会把按钮置为 disabled+sending，
            // ask_user 出现后若不恢复，按钮会一直半透明，选中输入框后看起来像“消失”
            if (input) {
                input.disabled = false;
                input.placeholder = verification.options && verification.options.length > 0
                    ? (typeof window !== 'undefined' && window.t ? window.t('placeholder_select_or_custom') : '点击上方选项或选择"其他"输入自定义答案')
                    : (typeof window !== 'undefined' && window.t ? window.t('placeholder_enter_answer') : '请输入您的回答...');
            }
            restoreSendButtonIdle();

            updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_waiting_answer') : '等待您的回答...');
        }

        /**
         * 提交 human_verification / ask_user 的用户答案。
         * @param {string} userInput 答案内容
         * @param {{fromInput?: boolean}} [options]
         *   - fromInput: true 表示答案来自底部输入框，成功后才清空输入框；
         *     false（默认）表示来自预设选项点击，保留输入框草稿不被覆盖。
         */
        async function submitVerificationAnswer(userInput, { fromInput = false } = {}) {
            if (!pendingVerificationId) {
                console.error('No pending verification');
                restoreSendButtonIdle();
                return;
            }

            const submittedVerificationId = pendingVerificationId;

            try {
                const response = await axios.post(
                    `/api/verification/${pendingVerificationId}`,
                    {
                        approved: true,
                        user_input: userInput
                    },
                    {
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${AUTH_TOKEN}`
                        }
                    }
                );

                if (response.data.success) {
                    console.log('[VERIFICATION] Answer submitted successfully');

                    const answeredCard = findVerificationCard(submittedVerificationId);
                    if (answeredCard) {
                        answeredCard.classList.add('is-answered');
                        answeredCard.querySelectorAll('.option-btn').forEach((btn) => {
                            btn.disabled = true;
                            const optionIndex = btn.dataset.optionIndex;
                            const option = pendingVerificationData?.options?.[optionIndex];
                            if (option && normalizeAskOption(option) === normalizeAskOption(userInput)) {
                                btn.classList.add('is-selected');
                            }
                        });
                    }

                    // 清除验证状态
                    pendingVerificationId = null;
                    pendingVerificationData = null;

                    // 显示用户回答
                    addMessage('user', `我的回答：${userInput}`);

                    // 仅当答案来自输入框时清空；选项点击保留用户草稿
                    const input = document.getElementById('message-input');
                    if (input) {
                        if (fromInput) {
                            input.value = '';
                            input.style.height = 'auto';
                            syncSendBtnLayout();
                        }
                        input.placeholder = window.t ? window.t('placeholder_message') : '输入消息...';
                    }

                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_waiting_ai') : '等待 AI 继续处理...');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_verification_submit_failed_detail', {error: response.data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_41e6a7dd0a75") : "验证提交失败：") + response.data.error + (typeof window !== 'undefined' && window.t ? window.t("legacy_bc8161a1caef") : "，请重新输入")));
                    // 保持 pendingVerificationId，允许用户重试；失败不清空输入框
                    const input = document.getElementById('message-input');
                    input?.focus();
                }
            } catch (error) {
                console.error('Failed to submit verification:', error);
                const input = document.getElementById('message-input');

                // 401: token 过期 / 身份不一致
                if (error.response && error.response.status === 401) {
                    pendingVerificationId = null;
                    pendingVerificationData = null;
                    if (error.response.data && error.response.data.error_code === 'user_mismatch') {
                        handleUserMismatch();
                    } else {
                        handleTokenExpired();
                    }
                    return;
                }

                // 400 算力不足：清除验证状态，提醒用户充值（保留输入框内容便于后续使用）
                if (error.response && error.response.status === 400 && error.response.data?.error_code === 'INSUFFICIENT_POWER') {
                    pendingVerificationId = null;
                    pendingVerificationData = null;
                    restoreSendButtonIdle();
                    if (input) {
                        input.placeholder = window.t ? window.t('placeholder_message') : '输入消息...';
                    }
                    showError(error.response.data.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_503b6e186e7d") : "您的算力不足，请充值后再试"));
                    return;
                }

                // 如果是 404/410，说明验证已过期（超时/已完成/已取消），清除状态让用户继续对话
                if (error.response && (error.response.status === 404 || error.response.status === 410)) {
                    expireVerificationUI(submittedVerificationId);
                    pendingVerificationId = null;
                    pendingVerificationData = null;
                    isProcessing = false;
                    restoreSendButtonIdle();
                    // 验证已失效且本轮不会再收到终态事件：主动排空，否则排队消息会一直卡住
                    schedulePendingDrain();
                    if (input) {
                        input.placeholder = window.t ? window.t('placeholder_message') : '输入消息...';
                    }
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_verification_expired') : (typeof window !== 'undefined' && window.t ? window.t("legacy_dcfff45d1f38") : "验证已过期，请重新发送消息"));
                } else {
                    // 其他错误（网络问题等），保持状态与输入内容，允许用户重试
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_verification_error_detail', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_f1fc7f388ece") : "提交验证时出错：") + error.message + (typeof window !== 'undefined' && window.t ? window.t("legacy_bc8161a1caef") : "，请重新输入")));
                    input?.focus();
                }
            }
        }

        function openFeedbackModal() {
            const modal = document.getElementById('feedback-modal');
            modal?.classList.add('show');
        }

        function closeFeedbackModal() {
            const modal = document.getElementById('feedback-modal');
            modal?.classList.remove('show');
        }

        function closeFeedbackFab() {
            const fabContainer = document.getElementById('feedback-fab-container');
            if (fabContainer) {
                fabContainer.style.display = 'none';
            }
        }

        /**
         * 意见反馈：按 server-config 隐藏入口或替换二维码 URL。
         * 与官方微信群引导无关；失败时默认保持开启。
         */
        async function applyFeedbackVisibilityFromServer() {
            const fabContainer = document.getElementById('feedback-fab-container');
            const modal = document.getElementById('feedback-modal');
            const img = modal ? modal.querySelector('img.qr-image') : null;
            let enabled = true;
            let qrUrl = '/files/二维码.jpg';
            try {
                const res = await fetch('/api/system/server-config');
                const data = await res.json();
                if (data && data.code === 0 && data.data) {
                    if (data.data.show_feedback_qr === false) enabled = false;
                    if (data.data.feedback_qr_url) qrUrl = data.data.feedback_qr_url;
                }
            } catch (e) { /* 默认开启 */ }
            if (!enabled) {
                if (fabContainer) {
                    fabContainer.style.display = 'none';
                    fabContainer.setAttribute('hidden', 'true');
                }
                if (modal) {
                    modal.classList.remove('show');
                    modal.style.display = 'none';
                    modal.setAttribute('hidden', 'true');
                }
                return;
            }
            if (img && qrUrl) img.setAttribute('src', qrUrl);
        }

        function showError(message) {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const errorDiv = document.createElement('div');
            errorDiv.className = 'error-toast';
            errorDiv.textContent = message;
            messagesDiv.appendChild(errorDiv);
            scrollToBottom({ shouldStick });
            setTimeout(() => errorDiv.remove(), 5000);
        }

        function showSuccess(message) {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const successDiv = document.createElement('div');
            successDiv.className = 'success-toast';
            successDiv.textContent = message;
            messagesDiv.appendChild(successDiv);
            scrollToBottom({ shouldStick });
            setTimeout(() => successDiv.remove(), 3000);
        }

        function showInfo(message) {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const infoDiv = document.createElement('div');
            infoDiv.className = 'info-toast';
            infoDiv.textContent = message;
            messagesDiv.appendChild(infoDiv);
            scrollToBottom({ shouldStick });
            setTimeout(() => infoDiv.remove(), 3000);
        }

        function showWarning(message) {
            const messagesDiv = document.getElementById('chat-messages');
            const shouldStick = isChatNearBottom();
            const warningDiv = document.createElement('div');
            warningDiv.className = 'warning-toast';
            warningDiv.textContent = message;
            messagesDiv.appendChild(warningDiv);
            scrollToBottom({ shouldStick });
            setTimeout(() => warningDiv.remove(), 5000);
        }

        async function loadComputingPower() {
            try {
                const response = await fetch('/api/user/computing_power', {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                const powerValue = document.getElementById('power-value');
                if (data.success && powerValue) {
                    const power = data.data?.computing_power || 0;
                    powerValue.textContent = power.toLocaleString();
                    
                    // 根据算力值设置颜色
                    const powerDisplay = document.getElementById('computing-power-display');
                    if (!powerDisplay) return;
                    if (power < 100) {
                        powerDisplay.classList.add('low-power');
                        powerDisplay.classList.remove('medium-power', 'high-power');
                    } else if (power < 1000) {
                        powerDisplay.classList.add('medium-power');
                        powerDisplay.classList.remove('low-power', 'high-power');
                    } else {
                        powerDisplay.classList.add('high-power');
                        powerDisplay.classList.remove('low-power', 'medium-power');
                    }
                } else if (powerValue) {
                    powerValue.textContent = '--';
                }
            } catch (error) {
                console.error('加载算力失败:', error);
                const powerValue = document.getElementById('power-value');
                if (powerValue) {
                    powerValue.textContent = '--';
                }
            }
        }

        // ===== 单次任务算力上限（PowerBudget） =====
        let powerBudgetDefault = null;
        let powerBudgetIsCustom = false;
        // 最近一次从服务端成功加载/保存的生效值，保存失败时据此回显输入框
        let powerBudgetCurrent = null;

        function updatePowerBudgetResetVisibility() {
            const resetBtn = document.getElementById('power-budget-reset');
            if (resetBtn) resetBtn.style.display = powerBudgetIsCustom ? '' : 'none';
        }

        function applyPowerBudgetHint(defaultLimit) {
            const icon = document.getElementById('power-budget-icon');
            const input = document.getElementById('power-budget-input');
            if (!icon && !input) return;
            const hint = window.t
                ? window.t('power_budget_hint', { value: defaultLimit ?? '--' })
                : `单次任务累计消耗达到该上限时自动暂停，发送消息可继续。平台默认 ${defaultLimit ?? '--'}，0 表示不限制`;
            if (icon) icon.title = hint;
            if (input) input.title = hint;
        }

        async function loadPowerBudgetPreference() {
            try {
                const response = await fetch('/api/user/power-budget', {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) {
                    return;
                }
                const payload = data?.data || {};
                const input = document.getElementById('power-budget-input');
                if (input && typeof payload.limit === 'number') {
                    input.value = payload.limit;
                }
                powerBudgetCurrent = typeof payload.limit === 'number' ? payload.limit : null;
                powerBudgetDefault = typeof payload.default_limit === 'number' ? payload.default_limit : null;
                powerBudgetIsCustom = !!payload.is_custom;
                updatePowerBudgetResetVisibility();
                applyPowerBudgetHint(powerBudgetDefault);
            } catch (error) {
                console.error('加载单次任务算力上限失败:', error);
            }
        }

        async function savePowerBudgetLimit(limit) {
            const response = await fetch('/api/user/power-budget', {
                method: 'PUT',
                headers: {
                    'Authorization': `Bearer ${AUTH_TOKEN}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ limit })
            });
            const data = await response.json().catch(() => null);
            if (!response.ok) {
                const detail = data?.detail || data?.error || `HTTP ${response.status}`;
                const error = new Error(detail);
                error.status = response.status;
                error.data = data;
                throw error;
            }
            return data;
        }

        async function onPowerBudgetChange() {
            const input = document.getElementById('power-budget-input');
            if (!input) return;
            const raw = (input.value || '').trim();
            // 清空输入框 = 删除自定义偏好，回退平台默认
            if (raw === '') {
                await resetPowerBudget();
                return;
            }
            const limit = Number(raw);
            if (!Number.isInteger(limit) || limit < 0) {
                showError('⚠ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_invalid') : (typeof window !== 'undefined' && window.t ? window.t("legacy_9d6233b6fc77") : "算力上限必须是非负整数（0 表示不限制）")));
                input.value = powerBudgetCurrent ?? '';
                return;
            }
            try {
                const data = await savePowerBudgetLimit(limit);
                if (checkTokenExpired(data)) {
                    return;
                }
                if (data?.code === 0) {
                    const payload = data.data || {};
                    powerBudgetIsCustom = !!payload.is_custom;
                    if (typeof payload.limit === 'number') {
                        input.value = payload.limit;
                        powerBudgetCurrent = payload.limit;
                    }
                    updatePowerBudgetResetVisibility();
                    updateStatus('✓ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_saved') : '已保存本次任务算力上限'));
                } else {
                    showError('⚠ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_save_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_6309a3bb5ba4") : "保存失败")));
                    input.value = powerBudgetCurrent ?? '';
                }
            } catch (error) {
                if (error?.status === 401) {
                    checkTokenExpired(error.data, { status: 401 });
                    return;
                }
                console.error('保存单次任务算力上限失败:', error);
                const detail = error?.message ? `：${error.message}` : '';
                showError('⚠ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_save_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_6309a3bb5ba4") : "保存失败")) + detail);
                // 保存失败时回显为上次生效值，避免误以为修改已生效
                input.value = powerBudgetCurrent ?? '';
            }
        }

        async function resetPowerBudget() {
            const input = document.getElementById('power-budget-input');
            try {
                const response = await fetch('/api/user/power-budget', {
                    method: 'DELETE',
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                const data = await response.json().catch(() => null);
                if (checkTokenExpired(data, response)) {
                    return;
                }
                if (response.ok && data?.code === 0) {
                    const payload = data.data || {};
                    powerBudgetIsCustom = false;
                    if (input && typeof payload.limit === 'number') {
                        input.value = payload.limit;
                        powerBudgetCurrent = payload.limit;
                    }
                    updatePowerBudgetResetVisibility();
                    applyPowerBudgetHint(powerBudgetDefault);
                    updateStatus('✓ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_saved') : '已保存本次任务算力上限'));
                } else {
                    const detail = data?.detail ? `：${data.detail}` : '';
                    showError('⚠ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_save_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_6309a3bb5ba4") : "保存失败")) + detail);
                }
            } catch (error) {
                console.error('恢复默认算力上限失败:', error);
                showError('⚠ ' + (typeof window !== 'undefined' && window.t ? window.t('power_budget_save_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_6309a3bb5ba4") : "保存失败")));
            }
        }

        async function loadVendors() {
            try {
                const response = await fetch('/api/vendors');
                const data = await response.json();
                if (data.success && data.vendors) {
                    data.vendors.forEach(v => {
                        const key = v.vendor_name.toUpperCase().replace(/[^A-Z0-9_]/g, '_');
                        LLMVendor[key] = v.vendor_name;
                        vendorIcons[v.vendor_name.toLowerCase()] = v.icon || '📦';
                    });
                    console.log('[供应商加载] LLMVendor:', LLMVendor, 'vendorIcons:', vendorIcons);
                }
            } catch (e) {
                console.warn('[供应商加载] 失败，使用空映射:', e);
            }
        }

        async function loadAvailableModels() {
            try {
                const response = await fetch('/api/models?scene=llm.chat', {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                const selector = document.getElementById('model-selector');
                selector.innerHTML = '';

                if (!data.success) {
                    const option = document.createElement('option');
                    option.value = '';
                    option.textContent = window.t ? window.t('error_model_load_failed') : '模型加载失败';
                    selector.appendChild(option);
                    showError(data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_813bec599861") : "获取模型列表失败"));
                    return;
                }

                if (!data.models || data.models.length === 0) {
                    const option = document.createElement('option');
                    option.value = '';
                    option.textContent = '暂无可用模型';
                    selector.appendChild(option);
                    return;
                }

                llmModelCatalog = data.catalog || null;
                const catalogApi = window.ModelCatalog;
                const collapsed = catalogApi
                    ? catalogApi.collapseLlmModels(data.models, 'llm.chat', llmModelCatalog)
                    : [];
                const vendorGroups = {};
                const vendorOrder = [];  // 保持 vendor 顺序
                data.models.forEach(model => {
                    const vendorId = model.vendor_id || 1;
                    const vendorName = model.vendor_name || 'unknown';
                    if (!vendorGroups[vendorId]) {
                        vendorGroups[vendorId] = {
                            vendorName: vendorName,
                            models: []
                        };
                        vendorOrder.push(vendorId);
                    }
                    vendorGroups[vendorId].models.push(model);
                });

                // 计算 input_token_threshold 倍数（threshold 越小越贵，以最大的 threshold 为基准 x1）
                const validThresholds = data.models
                    .map(m => m.input_token_threshold)
                    .filter(v => v && v > 0);
                const maxThreshold = validThresholds.length > 0 ? Math.max(...validThresholds) : null;

                // 调试日志：输出所有模型的费用信息
                console.log('[模型加载] 模型费用倍率计算:');
                console.log('  有效的 threshold 值:', validThresholds);
                console.log('  最大 threshold (基准):', maxThreshold);
                data.models.forEach(m => {
                    const threshold = m.input_token_threshold;
                    const multiplier = maxThreshold && threshold && threshold > 0
                        ? (maxThreshold / threshold).toFixed(2).replace(/\.00$/, '').replace(/(\.\d)0$/, '$1')
                        : '不可用';
                    console.log(`  ${m.model_name} (vendor: ${m.vendor_name}): threshold=${threshold}, multiplier=${multiplier}x`);
                });

                // 记录排序后的第一个作为默认选中
                let firstEnabledModel = null;

                // 创建选项的辅助函数
                const createModelOption = (model) => {
                    const option = document.createElement('option');
                    const modelName = model.model_name || model.name || '';
                    const modelDesc = model.note || model.description || '';
                    // 判断是否为本地服务模型（Ollama / vLLM）：vendor_name 命中或 id 带 "vendor:" 前缀
                    const localVendors = ['ollama', 'vllm'];
                    const isLocalService = localVendors.includes(model.vendor_name) ||
                        localVendors.some(v => String(model.id || '').startsWith(v + ':'));
                    // 本地服务模型使用 "vendor:模型名" 前缀（供后端路由），其他模型使用 model_name
                    option.value = isLocalService ? `${model.vendor_name}:${modelName}` : modelName;
                    option.dataset.conciseName = modelName;

                    let displayName = modelName;
                    // 改进费用倍率显示：确保有效数据时必须显示倍率
                    if (maxThreshold && model.input_token_threshold && model.input_token_threshold > 0) {
                        const multiplier = (maxThreshold / model.input_token_threshold)
                            .toFixed(2)
                            .replace(/\.00$/, '')
                            .replace(/(\.\d)0$/, '$1');
                        displayName = `${modelName} x${multiplier}`;  // 加上 x 使倍率更清晰
                    } else if (model.input_token_threshold === undefined || model.input_token_threshold === null) {
                        // 调试：标记缺少费用信息的模型
                        console.warn(`[模型加载] 模型 "${modelName}" 缺少 input_token_threshold 信息`);
                    }

                    option.textContent = displayName;
                    // model_id 用于获取 context_window 等信息
                    const dbModelId = model.model_id ?? '';
                    if (dbModelId) {
                        option.dataset.modelId = dbModelId;
                    }
                    if (model.context_window) {
                        option.dataset.contextWindow = model.context_window;
                    }
                    option.dataset.recommended = model.recommended ? 'true' : 'false';
                    option.dataset.vendorId = model.vendor_id || 1;
                    option.dataset.vendorName = model.vendor_name || 'jiekou';
                    option.dataset.supportsThinking = model.supports_thinking ? 'true' : 'false';
                    return option;
                };

                if (collapsed.length) {
                    const recommendedGroup = document.createElement('optgroup');
                    recommendedGroup.label = '推荐';
                    collapsed.filter((item) => item.track === 'value' || item.track === 'quality').forEach((item) => {
                        const option = createModelOption(item.defaultRoute || item.routes[0]);
                        const badge = item.track === 'value' ? '性价比' : '效果';
                        option.textContent = `${item.name}（${badge}）`;
                        if (!option.disabled && !firstEnabledModel) firstEnabledModel = option;
                        recommendedGroup.appendChild(option);
                    });
                    if (recommendedGroup.children.length) selector.appendChild(recommendedGroup);

                    const familyGroups = {};
                    collapsed.forEach((item) => {
                        if (item.track === 'value' || item.track === 'quality') return;
                        const family = item.family || '其它';
                        if (!familyGroups[family]) familyGroups[family] = [];
                        familyGroups[family].push(item);
                    });
                    Object.keys(familyGroups).forEach((family) => {
                        const optGroup = document.createElement('optgroup');
                        optGroup.label = family;
                        familyGroups[family].forEach((item) => {
                            const option = createModelOption(item.defaultRoute || item.routes[0]);
                            if (!option.disabled && !firstEnabledModel) firstEnabledModel = option;
                            optGroup.appendChild(option);
                        });
                        selector.appendChild(optGroup);
                    });

                    const extraRoutes = [];
                    collapsed.forEach((item) => {
                        const def = item.defaultRoute;
                        item.routes.forEach((route) => {
                            if (!def) return;
                            if (String(route.vendor_id) === String(def.vendor_id)
                                && String(route.model_id || route.id) === String(def.model_id || def.id)) {
                                return;
                            }
                            extraRoutes.push(route);
                        });
                    });
                    if (extraRoutes.length) {
                        const extraGroup = document.createElement('optgroup');
                        extraGroup.label = '换供应商';
                        extraRoutes.forEach((route) => {
                            const option = createModelOption(route);
                            // 供应商不内嵌文本，由自定义菜单按 dataset.vendorName 统一渲染徽标
                            option.textContent = route.name || route.model_name;
                            extraGroup.appendChild(option);
                        });
                        selector.appendChild(extraGroup);
                    }
                } else {
                    vendorOrder.forEach(vendorId => {
                        const group = vendorGroups[vendorId];
                        if (group.models.length > 0) {
                            const optGroup = document.createElement('optgroup');
                            const icon = vendorIcons[group.vendorName.toLowerCase()] || '📦';
                            const isOllamaGroup = group.vendorName.toLowerCase() === 'ollama';
                            const suffix = (isOllamaGroup && isCommunityEdition) ? '（限时免费）' : '';
                            optGroup.label = `${icon} ${group.vendorName}${suffix}`;
                            group.models.forEach(model => {
                                const option = createModelOption(model);
                                if (!option.disabled && !firstEnabledModel) {
                                    firstEnabledModel = option;
                                }
                                optGroup.appendChild(option);
                            });
                            selector.appendChild(optGroup);
                        }
                    });
                }

                let defaultModel = null;
                if (catalogApi && collapsed.length) {
                    const valueItem = catalogApi.findCollapsedByTrack(collapsed, 'value');
                    if (valueItem && valueItem.defaultRoute) {
                        const wantedVendor = String(valueItem.defaultRoute.vendor_id || '');
                        const wantedName = valueItem.canonical;
                        defaultModel = Array.from(selector.querySelectorAll('option')).find((option) => (
                            !option.disabled
                            && option.value
                            && option.value.includes(wantedName)
                            && String(option.dataset.vendorId || '') === wantedVendor
                        )) || null;
                    }
                }
                if (!defaultModel && firstEnabledModel) {
                    defaultModel = firstEnabledModel;
                    console.log(`[模型选择] 未找到推荐模型，选择第一个启用的模型: ${firstEnabledModel.value}`);
                }

                if (defaultModel) {
                    defaultModel.selected = true;
                }

                // 选中优先级：localStorage 上次选择 → 世界默认 LLM → 系统推荐
                // （世界默认仅作为"新会话种子"，不应覆盖用户在本页的显式选择）
                let appliedPreferred = false;
                const savedModelRaw = localStorage.getItem('lastSelectedLlmModel');
                if (savedModelRaw) {
                    try {
                        const saved = JSON.parse(savedModelRaw);
                        const savedModelName = saved.model || saved;
                        // 新格式 {model, model_id, vendor_id}；兼容旧 {model, vendorId}
                        const savedModelId = saved.model_id ?? saved.modelId ?? '';
                        const savedVendorId = saved.vendor_id ?? saved.vendorId ?? '';
                        const options = selector.querySelectorAll('option');
                        let matched = false;
                        // 数值 ID 对精确匹配（model_id + vendor_id 同中才命中）
                        if (savedModelId) {
                            for (let i = 0; i < options.length; i++) {
                                if (!options[i].disabled
                                    && options[i].dataset.modelId === String(savedModelId)
                                    && (!savedVendorId || options[i].dataset.vendorId === String(savedVendorId))) {
                                    selector.selectedIndex = i;
                                    console.log(`[模型记忆] 自动选中上次模型: ${savedModelName} (model_id: ${savedModelId})`);
                                    matched = true;
                                    break;
                                }
                            }
                        }
                        if (!matched && savedVendorId) {
                            for (let i = 0; i < options.length; i++) {
                                if (options[i].value === savedModelName && !options[i].disabled
                                    && options[i].dataset.vendorId === String(savedVendorId)) {
                                    selector.selectedIndex = i;
                                    console.log(`[模型记忆] 自动选中上次模型: ${savedModelName} (vendor_id: ${savedVendorId})`);
                                    matched = true;
                                    break;
                                }
                            }
                        }
                        if (!matched) {
                            for (let i = 0; i < options.length; i++) {
                                if (options[i].value === savedModelName && !options[i].disabled) {
                                    selector.selectedIndex = i;
                                    console.log(`[模型记忆] 自动选中上次模型(回退匹配): ${savedModelName}`);
                                    matched = true;
                                    break;
                                }
                            }
                        }
                        appliedPreferred = matched;
                    } catch (e) {
                        const options = selector.querySelectorAll('option');
                        for (let i = 0; i < options.length; i++) {
                            if (options[i].value === savedModelRaw && !options[i].disabled) {
                                selector.selectedIndex = i;
                                console.log(`[模型记忆] 自动选中上次模型(旧格式): ${savedModelRaw}`);
                                appliedPreferred = true;
                                break;
                            }
                        }
                    }
                }
                if (!appliedPreferred) {
                    const worldLlm = worldDefaultModels.llm;
                    if (worldLlm && worldLlm.model) {
                        const options = selector.querySelectorAll('option');
                        for (let i = 0; i < options.length; i++) {
                            const opt = options[i];
                            if (opt.disabled || opt.value !== worldLlm.model) continue;
                            if (worldLlm.vendor_id != null && worldLlm.vendor_id !== '' && opt.dataset.vendorId
                                && String(opt.dataset.vendorId) !== String(worldLlm.vendor_id)) {
                                continue;
                            }
                            selector.selectedIndex = i;
                            appliedPreferred = true;
                            console.log('[模型选择] 使用世界默认对话模型:', worldLlm.model);
                            break;
                        }
                    }
                }

                updateModelSelectorDisplay();
                updateModelTooltip();
                updateThinkingModeUI();

                // 确保选中的模型可用，否则自动切换
                ensureValidModelSelected();
            } catch (error) {
                console.error('加载模型列表失败:', error);
                showError(typeof window !== 'undefined' && window.t ? window.t('error_load_models_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_b94ebe61a25c") : "加载模型列表失败，请稍后重试"));
            }
        }

        /**
         * 确保当前选中的模型可用
         * 如果选中了 disabled 的模型，自动切换到第一个可用模型
         * 如果所有模型都不可用，将 select 设为红色提醒用户
         */
        function ensureValidModelSelected() {
            const selector = document.getElementById('model-selector');
            if (!selector) return;

            const selectedOption = selector.options[selector.selectedIndex];
            // 当前选中项可用，清除红色样式
            if (selectedOption && !selectedOption.disabled) {
                selector.style.borderColor = '';
                selector.title = '选择 AI 模型';
                updateModelTooltip();
                return;
            }

            // 当前选中项被禁用，尝试切换到第一个可用模型
            let firstEnabled = null;
            for (let i = 0; i < selector.options.length; i++) {
                if (!selector.options[i].disabled && selector.options[i].value) {
                    firstEnabled = i;
                    break;
                }
            }

            if (firstEnabled !== null) {
                selector.selectedIndex = firstEnabled;
                selector.style.borderColor = '';
                selector.title = '选择 AI 模型';
                console.log(`[模型自动切换] 切换到可用模型: ${selector.options[firstEnabled].value}`);
            } else {
                // 所有模型都不可用，设为红色提醒
                selector.style.borderColor = '#ff4444';
                selector.style.boxShadow = '0 0 0 1px #ff4444';
                selector.title = '所有模型均不可用，请检查配置';
                console.warn('[模型自动切换] 所有模型均不可用');
            }
            updateModelTooltip();
        }

        function updateModelSelectorDisplay() {
            const selector = document.getElementById('model-selector');
            const display = document.getElementById('model-selector-display');
            if (!selector || !display) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) return;

            const conciseName = selectedOption.dataset.conciseName || selectedOption.value || selectedOption.textContent;
            // 闭合态带上供应商短后缀（如「glm-5.3-flash · 智谱」）；display 有
            // ellipsis，超长自动截断，不会撑破选择器宽度
            const vendorLabel = getVendorShortLabel(selectedOption.dataset.vendorName);
            display.textContent = vendorLabel ? `${conciseName} · ${vendorLabel}` : conciseName;
            display.style.color = '';
        }

        let activeCustomModelSelect = null;
        let customModelSelectListenersReady = false;

        function closeCustomModelSelectMenu() {
            if (!activeCustomModelSelect) return;
            activeCustomModelSelect.menu.remove();
            activeCustomModelSelect.wrapper.classList.remove('custom-select-open');
            activeCustomModelSelect.wrapper.setAttribute('aria-expanded', 'false');
            activeCustomModelSelect = null;
        }

        function getDefaultScopeForSelector(selector) {
            if (!selector) return '';
            if (selector.id === 'model-selector') return 'llm';
            if (selector.id === 'text-to-image-model-selector') return 'image';
            return selector.dataset.defaultScope || '';
        }

        function isOptionWorldDefault(selector, option) {
            const scope = getDefaultScopeForSelector(selector);
            if (!scope || !option) return false;
            if (scope === 'llm') {
                const d = worldDefaultModels.llm;
                if (!d || !d.model) return false;
                if (option.value !== d.model) return false;
                if (d.vendor_id != null && d.vendor_id !== '' && option.dataset.vendorId) {
                    return String(option.dataset.vendorId) === String(d.vendor_id);
                }
                return true;
            }
            if (scope === 'image') {
                const d = worldDefaultModels.image;
                return !!(d && d.task_id != null && String(option.value) === String(d.task_id));
            }
            return false;
        }

        function getWorldDefaultLabel(scope) {
            if (scope === 'llm') {
                const d = worldDefaultModels.llm;
                return d ? (d.name || d.model || '') : '';
            }
            if (scope === 'image') {
                const d = worldDefaultModels.image;
                return d ? (d.name || String(d.task_id || '')) : '';
            }
            return '';
        }

        function isCurrentSelectionWorldDefault(selector) {
            const opt = selector?.options?.[selector.selectedIndex];
            return isOptionWorldDefault(selector, opt);
        }

        /** i18n 取值；缺 key 时用 fallback，避免直接露出 set_default_xxx 这类 key */
        function tOr(key, fallback, params) {
            if (!window.t) return fallback;
            const translated = params ? window.t(key, params) : window.t(key);
            if (translated == null || translated === '' || translated === key) {
                if (params && typeof fallback === 'string') {
                    return fallback.replace(/\{(\w+)\}/g, (_, k) => (
                        params[k] != null ? String(params[k]) : ''
                    ));
                }
                return fallback;
            }
            return translated;
        }

        function appendCustomModelSelectOption(list, selector, option, optionIndex) {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'custom-model-select-option';
            const baseText = option.textContent || option.value;
            const isDefault = isOptionWorldDefault(selector, option);
            const nameSpan = document.createElement('span');
            nameSpan.className = 'model-option-name';
            nameSpan.textContent = isDefault
                ? `${baseText}（${tOr('default_badge', '默认')}）`
                : baseText;
            item.appendChild(nameSpan);
            // 供应商标识：统一由 dataset.vendorName 驱动渲染 pill 徽标，
            // 选项文本内不再内嵌供应商名（避免与徽标重复）
            const vendorLabel = getVendorShortLabel(option.dataset.vendorName);
            if (vendorLabel) {
                const badge = document.createElement('span');
                badge.className = 'model-vendor-badge';
                badge.textContent = vendorLabel;
                item.appendChild(badge);
                item.title = `${baseText} · ${vendorLabel}`;
            } else {
                item.title = baseText;
            }
            item.disabled = option.disabled;
            if (option.selected) {
                item.classList.add('selected');
            }
            if (isDefault) {
                item.classList.add('is-world-default');
            }
            item.addEventListener('click', (event) => {
                event.preventDefault();
                event.stopPropagation();
                if (option.disabled) return;
                selector.selectedIndex = optionIndex;
                closeCustomModelSelectMenu();
                selector.dispatchEvent(new Event('change', { bubbles: true }));
            });
            list.appendChild(item);
        }

        function appendCustomModelSelectOptions(list, selector, children) {
            Array.from(children).forEach((child) => {
                if (child.tagName === 'OPTGROUP') {
                    const label = document.createElement('div');
                    label.className = 'custom-model-select-group';
                    label.textContent = child.label;
                    list.appendChild(label);
                    appendCustomModelSelectOptions(list, selector, child.children);
                    return;
                }
                if (child.tagName !== 'OPTION') return;
                const optionIndex = Array.prototype.indexOf.call(selector.options, child);
                appendCustomModelSelectOption(list, selector, child, optionIndex);
            });
        }

        function appendSetDefaultFooter(menu, selector) {
            const scope = getDefaultScopeForSelector(selector);
            if (!scope) return;

            const footer = document.createElement('div');
            footer.className = 'custom-model-select-footer';

            const hint = document.createElement('div');
            hint.className = 'set-default-model-hint';
            const defaultLabel = getWorldDefaultLabel(scope);
            hint.textContent = defaultLabel
                ? tOr('current_default_label', `当前默认：${defaultLabel}`, { name: defaultLabel })
                : tOr('current_default_unset', '当前默认：未设置');

            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'set-default-model-btn';
            const already = isCurrentSelectionWorldDefault(selector);
            const hasValue = !!(selector.value && !selector.options[selector.selectedIndex]?.disabled);
            if (scope === 'llm') {
                btn.textContent = already
                    ? tOr('already_default', '✓ 已是默认')
                    : tOr('set_default_llm', '☆ 设为默认对话模型');
            } else {
                btn.textContent = already
                    ? tOr('already_default', '✓ 已是默认')
                    : tOr('set_default_image_model', '☆ 设为默认生图模型');
            }
            btn.disabled = already || !hasValue || !USER_ID || !WORLD_ID;
            btn.addEventListener('click', async (event) => {
                event.preventDefault();
                event.stopPropagation();
                if (btn.disabled) return;
                btn.disabled = true;
                try {
                    if (scope === 'llm') {
                        await setWorldDefaultLlmFromSelector();
                    } else if (scope === 'image') {
                        await setWorldDefaultImageFromSelector();
                    }
                    closeCustomModelSelectMenu();
                } catch (err) {
                    btn.disabled = false;
                }
            });

            footer.appendChild(btn);
            footer.appendChild(hint);
            menu.appendChild(footer);
        }

        function openCustomModelSelectMenu(selector) {
            const wrapper = selector.closest('.model-select-wrapper');
            if (!wrapper) return;
            if (activeCustomModelSelect && activeCustomModelSelect.selector === selector) {
                closeCustomModelSelectMenu();
                return;
            }
            closeCustomModelSelectMenu();

            const rect = wrapper.getBoundingClientRect();
            const menu = document.createElement('div');
            menu.className = 'custom-model-select-menu';
            menu.style.top = `${rect.bottom + 6}px`;
            menu.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - rect.width - 8))}px`;
            menu.style.width = `${Math.max(rect.width, 260)}px`;
            menu.style.maxHeight = `${Math.max(160, Math.min(420, window.innerHeight - rect.bottom - 18))}px`;

            const list = document.createElement('div');
            list.className = 'custom-model-select-list';
            appendCustomModelSelectOptions(list, selector, selector.children);
            menu.appendChild(list);
            appendSetDefaultFooter(menu, selector);

            document.body.appendChild(menu);

            wrapper.classList.add('custom-select-open');
            wrapper.setAttribute('aria-expanded', 'true');
            activeCustomModelSelect = { selector, wrapper, menu };
        }

        function initCustomModelSelectMenus() {
            document.querySelectorAll('.model-select-wrapper .model-select').forEach((selector) => {
                const wrapper = selector.closest('.model-select-wrapper');
                const display = wrapper?.querySelector('.model-select-display');
                if (!wrapper || !display || wrapper.dataset.customSelectReady === 'true') return;
                wrapper.dataset.customSelectReady = 'true';
                const scope = getDefaultScopeForSelector(selector);
                if (scope) {
                    wrapper.dataset.defaultScope = scope;
                    selector.dataset.defaultScope = scope;
                }
                wrapper.tabIndex = 0;
                wrapper.setAttribute('role', 'combobox');
                wrapper.setAttribute('aria-haspopup', 'listbox');
                wrapper.setAttribute('aria-expanded', 'false');
                selector.tabIndex = -1;
                selector.setAttribute('aria-hidden', 'true');

                const openMenu = (event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    openCustomModelSelectMenu(selector);
                };
                display.addEventListener('click', openMenu);
                wrapper.addEventListener('keydown', (event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                        openMenu(event);
                    } else if (event.key === 'Escape') {
                        closeCustomModelSelectMenu();
                    }
                });
            });

            if (customModelSelectListenersReady) return;
            customModelSelectListenersReady = true;
            document.addEventListener('click', (event) => {
                if (!activeCustomModelSelect) return;
                if (activeCustomModelSelect.menu.contains(event.target) || activeCustomModelSelect.wrapper.contains(event.target)) return;
                closeCustomModelSelectMenu();
            });
            window.addEventListener('resize', closeCustomModelSelectMenu);
            window.addEventListener('scroll', (event) => {
                if (!activeCustomModelSelect) return;
                // 菜单自身（或其内部）滚动时不应关闭；仅当滚动发生在菜单/触发元素外部时才关闭
                const target = event.target;
                if (target instanceof Node) {
                    if (activeCustomModelSelect.menu.contains(target) || activeCustomModelSelect.wrapper.contains(target)) {
                        return;
                    }
                }
                closeCustomModelSelectMenu();
            }, true);
        }

        function updateModelTooltip() {
            const selector = document.getElementById('model-selector');
            if (!selector) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) return;

            // 清除红色样式
            selector.style.color = '';

            // 更新 LLM 模型图标的 hover 提示
            updateLlmModelIcon();
            updateModelSelectorDisplay();
        }

        function updateLlmModelIcon() {
            const selector = document.getElementById('model-selector');
            const icon = document.getElementById('llm-model-icon');
            if (!selector || !icon) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) {
                icon.title = 'AI 模型';
                return;
            }

            const modelName = selectedOption.textContent;
            icon.title = `AI 模型: ${modelName}`;
        }

        // ==================== 思考模式 ====================
        function updateThinkingModeUI() {
            const selector = document.getElementById('model-selector');
            const wrapper = document.getElementById('thinking-mode-wrapper');
            if (!selector || !wrapper) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) {
                wrapper.style.display = 'none';
                return;
            }

            const supportsThinking = selectedOption.dataset.supportsThinking === 'true';
            wrapper.style.display = supportsThinking ? 'flex' : 'none';

            // 如果支持思考模式，恢复缓存的状态
            if (supportsThinking) {
                restoreThinkingState();
            } else {
                // 如果不支持思考模式，重置开关
                const toggle = document.getElementById('thinking-toggle');
                if (toggle) toggle.checked = false;
                updateThinkingEffortVisibility();
            }
        }

        function saveThinkingState(isUserAction = false) {
            const toggle = document.getElementById('thinking-toggle');
            const effortSelect = document.getElementById('thinking-effort');
            if (!toggle) return;

            const state = {
                enabled: toggle.checked,
                effort: effortSelect ? effortSelect.value : 'medium',
                // 记录用户是否明确关闭了思考模式（只有用户手动切换时才更新此字段）
                explicitlyDisabled: isUserAction ? !toggle.checked : ((function() { try { return JSON.parse(localStorage.getItem('lastThinkingState') || '{}'); } catch(e) { return {}; } })().explicitlyDisabled || false)
            };
            localStorage.setItem('lastThinkingState', JSON.stringify(state));
        }

        function restoreThinkingState() {
            const savedStateRaw = localStorage.getItem('lastThinkingState');
            const toggle = document.getElementById('thinking-toggle');
            const effortSelect = document.getElementById('thinking-effort');
            if (!toggle) return;

            // 获取当前选中模型的信息
            const selector = document.getElementById('model-selector');
            const selectedOption = selector?.options?.[selector.selectedIndex];
            const vendorName = (selectedOption?.dataset?.vendorName || '').toLowerCase();
            const modelValue = (selectedOption?.value || '').toLowerCase();
            const conciseName = (selectedOption?.dataset?.conciseName || '').toLowerCase();

            // 判断是否为 DeepSeek 模型（使用多种方式判断，确保可靠性）
            const isDeepSeek = vendorName === 'deepseek' ||
                modelValue.includes('deepseek') ||
                conciseName.includes('deepseek') ||
                (LLMVendor.DEEPSEEK && vendorName === LLMVendor.DEEPSEEK.toLowerCase());

            console.log('[思考模式] restoreThinkingState:', {
                savedStateRaw,
                vendorName,
                modelValue,
                conciseName,
                isDeepSeek,
                LLMVendor_DEEPSEEK: LLMVendor.DEEPSEEK,
                selectedOptionValue: selectedOption?.value
            });

            if (savedStateRaw) {
                try {
                    const state = JSON.parse(savedStateRaw);
                    // 对于 DeepSeek 模型，如果用户没有明确设置过不开启思考模式，默认开启
                    // 只有当 state.explicitlyDisabled 为 true 时，才保持关闭
                    if (isDeepSeek && !state.explicitlyDisabled) {
                        toggle.checked = true;
                        console.log('[思考模式] DeepSeek 模型默认开启思考模式');
                    } else {
                        toggle.checked = state.enabled || false;
                    }
                    if (effortSelect && state.effort) {
                        effortSelect.value = state.effort;
                    }
                    updateThinkingEffortVisibility();
                } catch (e) {
                    console.warn('[思考模式] 恢复状态失败:', e);
                    // 恢复失败时，对于 DeepSeek 模型默认开启
                    if (isDeepSeek) {
                        toggle.checked = true;
                    }
                }
            } else {
                // 无缓存：DeepSeek 模型默认开启思考模式
                if (isDeepSeek) {
                    toggle.checked = true;
                    console.log('[思考模式] DeepSeek 模型无缓存，默认开启思考模式');
                }
                updateThinkingEffortVisibility();
                saveThinkingState();
            }
        }

        function onThinkingToggleChange() {
            saveThinkingState(true);  // 传入 true 表示是用户手动切换
            updateThinkingEffortVisibility();
        }

        function updateThinkingEffortVisibility() {
            const toggle = document.getElementById('thinking-toggle');
            const effortSelect = document.getElementById('thinking-effort');
            const selector = document.getElementById('model-selector');
            if (!toggle || !effortSelect || !selector) return;

            const selectedOption = selector.options[selector.selectedIndex];
            const vendorName = selectedOption?.dataset?.vendorName || '';
            const modelValue = (selectedOption?.value || '').toLowerCase();
            // effort 档位选择：volcengine（doubao 系）与 glmcn（GLM 系）均支持，
            // GLM 的 thinking_effort 由后端 GLM_REASONING_EFFORT_MAP 映射
            const isDoubao = vendorName === 'volcengine'
                || vendorName === 'glmcn'
                || modelValue.startsWith('doubao')
                || modelValue.startsWith('glm-');

            // 只在开关打开且是 Doubao 模型时显示 effort 选择
            effortSelect.style.display = (toggle.checked && isDoubao) ? 'inline-block' : 'none';
        }

        function onThinkingEffortChange() {
            saveThinkingState();
        }

        function getThinkingParams() {
            const toggle = document.getElementById('thinking-toggle');
            const effortSelect = document.getElementById('thinking-effort');
            if (!toggle || !toggle.checked) {
                return { enable_thinking: false, thinking_effort: 'medium' };
            }
            return {
                enable_thinking: true,
                thinking_effort: effortSelect ? effortSelect.value : 'medium'
            };
        }

        // ==================== AI 介入程度 ====================
        const INTERVENTION_LEVEL_I18N_KEYS = {
            balanced: 'intervention_balanced',
            concise: 'intervention_concise',
            detailed: 'intervention_detailed'
        };

        function onInterventionLevelChange() {
            const selector = document.getElementById('intervention-level-selector');
            if (!selector) return;
            localStorage.setItem('lastInterventionLevel', selector.value);
            updateInterventionLevelDisplay();
        }

        function updateInterventionLevelDisplay() {
            const selector = document.getElementById('intervention-level-selector');
            const display = document.getElementById('intervention-level-display');
            if (!selector || !display) return;
            const fallbackLabels = {
                balanced: '标准',
                concise: '简洁·少提问',
                detailed: '精细·多确认'
            };
            const value = selector.value || 'balanced';
            const translationKey = INTERVENTION_LEVEL_I18N_KEYS[value] || INTERVENTION_LEVEL_I18N_KEYS.balanced;
            display.textContent = window.t ? window.t(translationKey) : (fallbackLabels[value] || fallbackLabels.balanced);
        }

        function restoreInterventionLevel() {
            const saved = localStorage.getItem('lastInterventionLevel');
            const selector = document.getElementById('intervention-level-selector');
            if (!selector) return;
            if (saved && ['balanced', 'concise', 'detailed'].includes(saved)) {
                selector.value = saved;
            } else {
                selector.value = 'balanced';
            }
            updateInterventionLevelDisplay();
        }

        function getInterventionLevel() {
            const selector = document.getElementById('intervention-level-selector');
            return selector ? selector.value : 'balanced';
        }

        // ==================== 窄屏暂存区切换 ====================
        function toggleFileSidebar() {
            const sidebar = document.getElementById('file-sidebar');
            const overlay = document.getElementById('file-sidebar-overlay');
            if (!sidebar || !overlay) return;
            const isOpen = sidebar.classList.contains('open');
            if (isOpen) {
                sidebar.classList.remove('open');
                overlay.classList.remove('active');
                document.body.style.overflow = '';
            } else {
                sidebar.classList.add('open');
                overlay.classList.add('active');
                document.body.style.overflow = 'hidden';
            }
        }

        function openModelSettingsPanel() {
            const card = document.getElementById('model-selector-card');
            const overlay = document.getElementById('model-settings-overlay');
            const button = document.querySelector('.model-settings-toggle-btn');
            if (!card || !overlay) return;
            card.classList.add('compact-open');
            overlay.classList.add('active');
            if (button) button.setAttribute('aria-expanded', 'true');
        }

        function closeModelSettingsPanel() {
            const card = document.getElementById('model-selector-card');
            const overlay = document.getElementById('model-settings-overlay');
            const button = document.querySelector('.model-settings-toggle-btn');
            if (!card || !overlay) return;
            card.classList.remove('compact-open');
            overlay.classList.remove('active');
            if (button) button.setAttribute('aria-expanded', 'false');
        }

        function toggleModelSettingsPanel() {
            const card = document.getElementById('model-selector-card');
            if (card && card.classList.contains('compact-open')) {
                closeModelSettingsPanel();
            } else {
                openModelSettingsPanel();
            }
        }

        function updateImageModelIcon() {
            const selector = document.getElementById('text-to-image-model-selector');
            const icon = document.getElementById('image-model-icon');
            if (!selector || !icon) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) {
                icon.title = '生图模型';
                return;
            }

            const modelName = selectedOption.dataset.conciseName || selectedOption.textContent;
            icon.title = `生图模型: ${modelName}`;
            // 同步自定义下拉框的显示文本（与 LLM 模型的 updateModelSelectorDisplay 保持一致）
            updateImageModelDisplay();
        }

        function updateImageModelDisplay() {
            const selector = document.getElementById('text-to-image-model-selector');
            const display = document.getElementById('image-model-selector-display');
            if (!selector || !display) return;

            const selectedOption = selector.options[selector.selectedIndex];
            if (!selectedOption) return;

            const conciseName = selectedOption.dataset.conciseName || selectedOption.textContent || selectedOption.value;
            // 闭合态带上供应商短后缀（与 LLM 模型选择器口径一致）
            const vendorLabel = getVendorShortLabel(selectedOption.dataset.vendorName);
            display.textContent = vendorLabel ? `${conciseName} · ${vendorLabel}` : conciseName;
            display.style.color = '';
        }


        async function changeModel() {
            const selector = document.getElementById('model-selector');
            const selectedOption = selector.options[selector.selectedIndex];
            const model = selector.value;
            const modelId = selectedOption?.dataset?.modelId;

            // 保存选中的模型和供应商到 localStorage（无论会话是否已创建，先记住用户选择）。
            // 格式与 storyboard / world-defaults 对齐：{model, model_id, vendor_id}（snake_case），
            // 读端兼容旧 {model, vendorId}（无 model_id）
            const vendorId = selectedOption?.dataset?.vendorId || '';
            localStorage.setItem('lastSelectedLlmModel', JSON.stringify({
                model,
                model_id: modelId !== '' && modelId !== undefined && !isNaN(Number(modelId)) ? Number(modelId) : null,
                vendor_id: vendorId !== '' && !isNaN(Number(vendorId)) ? Number(vendorId) : null,
            }));

            updateModelTooltip();
            updateLlmModelIcon();
            updateThinkingModeUI();

            if (!sessionId) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_create_session_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_56839d49ffca") : "请先创建会话"));
                return;
            }

            // 本地模型（Ollama / vLLM）检测和警告
            const vendorName = selectedOption?.dataset?.vendorName || '';
            const isLocalModel = ['ollama', 'vllm'].includes(vendorName);

            if (isLocalModel) {
                showWarning('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('warn_ollama_local', {model: LLMModel.QWEN_3_5_PLUS}) : '本地模型提示：本地模型（Ollama/vLLM）为本地运行，存在不稳定情况。推荐使用 ' + LLMModel.QWEN_3_5_PLUS + ' 模型以获得更好的体验。'));
            }

            // 其他模型不推荐提示
            const modelValue = model || '';
            if (modelValue === LLMModel.GEMINI_3_1_PRO) {
                showWarning('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('warn_expensive_model', {model: LLMModel.GEMINI_3_FLASH}) : '该模型价格较贵，推荐使用 ' + LLMModel.GEMINI_3_FLASH + ' 以获得更好的性价比。'));
            } else if (modelValue.includes('flash-lite')) {
                showWarning('⚠️ ' + (typeof window !== 'undefined' && window.t ? window.t('warn_weak_model', {model: LLMModel.GEMINI_3_FLASH}) : '该模型实际表现不够智能，可能无法胜任复杂任务，谨慎选择。推荐使用 ' + LLMModel.GEMINI_3_FLASH + ' 以获得更好的效果。'));
            }

            if (!AUTH_TOKEN) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_auth_missing') : (typeof window !== 'undefined' && window.t ? window.t("legacy_51e76f8ae222") : "缺少认证信息，请重新登录"));
                return;
            }


            try {
                const response = await fetch(`/api/session/${sessionId}/model`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ 
                        model: model,
                        model_id: modelId,
                        vendor_id: selectedOption?.dataset?.vendorId ? parseInt(selectedOption.dataset.vendorId, 10) : null,
                        auth_token: AUTH_TOKEN
                    })
                });
                const data = await response.json();
                if (data.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_switched_to', {name: selector.options[selector.selectedIndex].text}) : `已切换到 ${selector.options[selector.selectedIndex].text}`);
                } else {
                    // 如果返回了有效模型列表，显示更详细的错误信息
                    if (data.valid_models && data.valid_models.length > 0) {
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_switch_model_detail', {error: data.error, models: data.valid_models.join(', ')}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_6e5b5a562454", { value0: data.error, value1: data.valid_models.join(', ') }) : `切换模型失败: ${data.error}
可用模型: ${data.valid_models.join(', ')}`));
                    } else {
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_switch_model_failed', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_c52e633e0c01") : "切换模型失败: ") + data.error);
                    }
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_switch_model_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_c52e633e0c01") : "切换模型失败: ") + error.message));
            }
        }

        async function loadDriverStatus() {
            try {
                const response = await fetch('/api/computing-power-config', {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                if (data.success && data.data) {
                    driverStatus = data.data.driver_status || {};
                }
            } catch (error) {
                console.error('获取驱动状态失败:', error);
            }
        }

        async function loadTextToImageModels() {
            try {
                const response = await fetch('/api/text-to-image-models?scene=image.script_writer', {
                    headers: {
                        'Authorization': `Bearer ${AUTH_TOKEN}`
                    }
                });
                const data = await response.json();

                if (checkTokenExpired(data, response)) {
                    return;
                }

                const selector = document.getElementById('text-to-image-model-selector');
                selector.innerHTML = '';

                if (!data.success) {
                    const option = document.createElement('option');
                    option.value = '';
                    option.textContent = window.t ? window.t('error_model_load_failed') : '模型加载失败';
                    selector.appendChild(option);
                    showError(data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_6b289f9c052a") : "获取生图模型列表失败"));
                    return;
                }

                const models = data.models;
                if (!models || models.length === 0) {
                    const option = document.createElement('option');
                    option.value = '';
                    option.textContent = '暂无可用模型';
                    selector.appendChild(option);
                    return;
                }

                imageModelCatalog = data.catalog || null;
                const catalogApi = window.ModelCatalog;
                const ordered = catalogApi
                    ? catalogApi.sortTaskOptions(models.map((m) => ({
                        ...m,
                        value: m.short_key || String(m.task_id),
                        label: m.name,
                    })), 'image.script_writer', imageModelCatalog)
                    : models;
                let defaultTaskId = data.default_task_id;
                const valueTask = catalogApi
                    ? catalogApi.findTaskByTrack(ordered, 'image.script_writer', imageModelCatalog, 'value')
                    : null;
                if (valueTask && valueTask.task_id != null) defaultTaskId = valueTask.task_id;

                ordered.forEach((model) => {
                    const option = document.createElement('option');
                    option.value = model.task_id;
                    option.dataset.shortKey = model.short_key || model.canonical || '';
                    option.dataset.track = model.track || '';
                    // display 层显示纯模型名；档位与算力只在下拉 option 中展示
                    option.dataset.conciseName = model.name || '';
                    const taskTypeKey = String(model.task_id);
                    const status = driverStatus[taskTypeKey];
                    const isAvailable = !status || status.available !== false;
                    // 徽标合并进一个括号：Name（性价比 · 5算力）
                    const badge = model.track === 'value' ? '性价比' : (model.track === 'quality' ? '效果' : '');
                    const power = Number(model.computing_power) || 0;
                    const powerLabel = power > 0 ? `${power}算力` : '';
                    const extras = [badge, powerLabel].filter(Boolean).join(' · ');
                    const suffix = extras ? `（${extras}）` : '';
                    if (!isAvailable) {
                        option.textContent = `${model.name}${suffix} (未配置)`;
                        option.disabled = true;
                    } else {
                        option.textContent = `${model.name}${suffix}`;
                        if (String(model.task_id) === String(defaultTaskId)) {
                            option.selected = true;
                        }
                    }
                    selector.appendChild(option);
                });

                // 显示选择器
                selector.style.display = '';

                // 恢复后端已保存的生图模型选择。
                // 初始化阶段 sessionId 可能尚未确定（会话恢复在后），这里先读世界默认；
                // 会话复用/创建成功后会再调用 restoreSavedImageModel(sessionId) 读会话草稿覆盖。
                await restoreSavedImageModel(null);

                // 包装在 .model-select-wrapper 后，同步自定义显示层的文本
                updateImageModelDisplay();
                updateImageModelIcon();
                // 注意：自动设置模型逻辑已移至 createSession() 成功后执行。
            } catch (error) {
                console.error('加载生图模型列表失败:', error);
                const selector = document.getElementById('text-to-image-model-selector');
                if (selector) {
                    selector.innerHTML = `<option value="">${window.t ? window.t('error_model_load_failed') : '模型加载失败'}</option>`;
                }
                showError(typeof window !== 'undefined' && window.t ? window.t('error_load_image_models_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_403b5d0aab9d") : "加载生图模型列表失败，请稍后重试"));
            }
        }

        async function restoreSavedImageModel(targetSessionId) {
            /** 从后端恢复生图模型选中状态。

            读取优先级：会话草稿（targetSessionId 对应）> localStorage 上次选择 > 世界默认。
            返回 'session' 表示从会话草稿恢复（说明用户已在本对话设置过，无需 auto-set 覆盖），
            返回 'local' 表示采用 localStorage 记忆，
            返回 'world_default' 或 null 表示读取的是世界默认/未恢复。
            */
            const selector = document.getElementById('text-to-image-model-selector');
            if (!selector || !USER_ID || !WORLD_ID) return null;
            try {
                const params = new URLSearchParams({
                    user_id: USER_ID,
                    world_id: WORLD_ID
                });
                if (targetSessionId) params.set('session_id', targetSessionId);
                const currentResp = await fetch(
                    `/api/text-to-image-model?${params.toString()}`,
                    { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` } }
                );
                const currentData = await currentResp.json();
                if (currentData.success && currentData.scope === 'session' && currentData.task_id != null) {
                    const savedId = String(currentData.task_id);
                    const matchOption = Array.from(selector.options).find(
                        (opt) => opt.value === savedId && !opt.disabled
                    );
                    if (matchOption) {
                        selector.value = savedId;
                        updateImageModelDisplay();
                        updateImageModelIcon();
                        return 'session';
                    }
                }
                // 无会话草稿：优先采用 localStorage 上次选择（用户显式切换过）
                const savedLocal = localStorage.getItem('lastSelectedImageModel');
                if (savedLocal) {
                    const matchLocal = Array.from(selector.options).find(
                        (opt) => opt.value === savedLocal && !opt.disabled
                    );
                    if (matchLocal) {
                        selector.value = savedLocal;
                        updateImageModelDisplay();
                        updateImageModelIcon();
                        console.log('[生图模型] 使用 localStorage 上次选择:', savedLocal);
                        return 'local';
                    }
                }
                if (currentData.success && currentData.task_id != null) {
                    const savedId = String(currentData.task_id);
                    const matchOption = Array.from(selector.options).find(
                        (opt) => opt.value === savedId && !opt.disabled
                    );
                    if (matchOption) {
                        selector.value = savedId;
                        updateImageModelDisplay();
                        updateImageModelIcon();
                        return currentData.scope || 'world_default';
                    }
                }
            } catch (restoreErr) {
                console.warn('[生图模型] 恢复已保存选择失败:', restoreErr);
            }
            return null;
        }

        async function autoSetTextToImageModel() {
            /** 会话创建后自动设置生图模型到后端 */
            const selector = document.getElementById('text-to-image-model-selector');
            if (!selector || !sessionId) return;

            // 若该会话已存在草稿（用户此前在本对话切换过模型），不要用世界默认覆盖。
            // restoreSavedImageModel 已把草稿回显到 selector，这里直接采用即可。
            try {
                const params = new URLSearchParams({
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    session_id: sessionId
                });
                const resp = await fetch(
                    `/api/text-to-image-model?${params.toString()}`,
                    { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` } }
                );
                const data = await resp.json();
                if (data.success && data.scope === 'session' && data.task_id != null) {
                    const savedId = String(data.task_id);
                    const matchOption = Array.from(selector.options).find(
                        (opt) => opt.value === savedId && !opt.disabled
                    );
                    if (matchOption) {
                        selector.value = savedId;
                        updateImageModelDisplay();
                        updateImageModelIcon();
                        console.log('[生图模型] 会话草稿已存在，跳过自动设置');
                        return;
                    }
                }
            } catch (e) {
                console.warn('[生图模型] 检查会话草稿失败，继续自动设置:', e);
            }

            let selectedModel = selector.value;

            // 如果没有选中的模型，尝试智能选择：优先 GPT IMAGE 2，其次 Seedream 5.0
            if (!selectedModel) {
                // 查找可用的模型
                let gptImage2Option = null;
                let seedreamOption = null;
                let firstAvailableOption = null;

                for (const option of selector.options) {
                    if (option.value && !option.disabled) {
                        if (!firstAvailableOption) {
                            firstAvailableOption = option;
                        }
                        if (option.value === '26') {  // GPT IMAGE 2 的 task_id
                            gptImage2Option = option;
                        }
                        if (option.textContent.includes('Seedream 5.0')) {
                            seedreamOption = option;
                        }
                    }
                }

                // 按优先级选择
                if (gptImage2Option) {
                    selectedModel = gptImage2Option.value;
                    selector.value = selectedModel;
                } else if (seedreamOption) {
                    selectedModel = seedreamOption.value;
                    selector.value = selectedModel;
                } else if (firstAvailableOption) {
                    selectedModel = firstAvailableOption.value;
                    selector.value = selectedModel;
                } else {
                    // 没有可用模型
                    return;
                }
            }

            if (!selectedModel) return;

            console.log('[DEBUG] 自动设置生图模型:', selector.options[selector.selectedIndex].text, 'task_id:', selectedModel);
            try {
                const response = await fetch('/api/text-to-image-model', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        model_id: selectedModel,
                        auth_token: AUTH_TOKEN,
                        session_id: sessionId,
                        scope: 'session'
                    })
                });
                const data = await response.json();
                console.log('[DEBUG] 设置生图模型响应:', data);
                if (data.success) {
                    console.log('[DEBUG] 生图模型已保存(session):', data.model_name);
                }
            } catch (err) {
                console.error('[DEBUG] 设置生图模型异常:', err);
            }
            updateImageModelIcon();
        }

        async function loadWorldDefaultModels() {
            if (!USER_ID || !WORLD_ID) return;
            try {
                const [llmResp, imageResp] = await Promise.all([
                    fetch(
                        `/api/world-defaults/llm?user_id=${encodeURIComponent(USER_ID)}&world_id=${encodeURIComponent(WORLD_ID)}`,
                        { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` } }
                    ),
                    fetch(
                        `/api/text-to-image-model?user_id=${encodeURIComponent(USER_ID)}&world_id=${encodeURIComponent(WORLD_ID)}`,
                        { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` } }
                    ),
                ]);
                const llmData = await llmResp.json().catch(() => ({}));
                const imageData = await imageResp.json().catch(() => ({}));
                // URL 带他人 user_id 时（reconcile 未生效的兜底路径），这两个请求
                // 返回 403 user_mismatch。不处理会静默失败，用户停在无权页面。
                if (checkTokenExpired(llmData, llmResp) || checkTokenExpired(imageData, imageResp)) {
                    return;
                }
                if (llmData.success && llmData.default) {
                    worldDefaultModels.llm = {
                        model: llmData.default.model,
                        model_id: llmData.default.model_id,
                        vendor_id: llmData.default.vendor_id,
                        name: llmData.default.name || llmData.default.model,
                    };
                }
                if (imageData.success && imageData.task_id != null) {
                    worldDefaultModels.image = {
                        task_id: imageData.task_id,
                        name: imageData.model_name || String(imageData.task_id),
                    };
                }
            } catch (err) {
                console.warn('[世界默认] 加载失败:', err);
            }
        }

        async function setWorldDefaultLlmFromSelector() {
            const selector = document.getElementById('model-selector');
            const opt = selector?.options?.[selector.selectedIndex];
            if (!selector?.value || !opt || opt.disabled) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_llm_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_7637c32520d2") : "请先选择一个 LLM 模型"));
                throw new Error('no llm selected');
            }
            if (!USER_ID || !WORLD_ID) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_missing_ids') : (typeof window !== 'undefined' && window.t ? window.t("legacy_0bdebaa69a63") : "缺少用户ID或世界ID"));
                throw new Error('missing ids');
            }
            const payload = {
                user_id: USER_ID,
                world_id: WORLD_ID,
                model: selector.value,
                model_id: opt.dataset.modelId ? parseInt(opt.dataset.modelId, 10) : null,
                vendor_id: opt.dataset.vendorId ? parseInt(opt.dataset.vendorId, 10) : null,
                name: opt.dataset.conciseName || opt.textContent || selector.value,
            };
            const resp = await fetch('/api/world-defaults/llm', {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${AUTH_TOKEN}`,
                    'X-User-Id': String(USER_ID),
                },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (!data.success) {
                showError(data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_92a058789f35") : "设置默认对话模型失败"));
                throw new Error(data.error || 'set default llm failed');
            }
            worldDefaultModels.llm = {
                model: data.default?.model || payload.model,
                model_id: data.default?.model_id ?? payload.model_id,
                vendor_id: data.default?.vendor_id ?? payload.vendor_id,
                name: data.default?.name || payload.name,
            };
            localStorage.setItem('lastSelectedLlmModel', JSON.stringify({
                model: worldDefaultModels.llm.model,
                model_id: worldDefaultModels.llm.model_id ?? null,
                vendor_id: worldDefaultModels.llm.vendor_id || null,
            }));
            showSuccess(tOr(
                'success_set_default_llm',
                `已设为世界默认对话模型：${worldDefaultModels.llm.name}（新会话将使用；当前对话不受影响）`,
                { name: worldDefaultModels.llm.name }
            ));
        }

        async function setWorldDefaultImageFromSelector() {
            const selector = document.getElementById('text-to-image-model-selector');
            const opt = selector?.options?.[selector.selectedIndex];
            if (!selector?.value || !opt || opt.disabled) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f9c37be70bfe") : "请先选择生图模型"));
                throw new Error('no image model');
            }
            if (!USER_ID || !WORLD_ID) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_missing_ids') : (typeof window !== 'undefined' && window.t ? window.t("legacy_0bdebaa69a63") : "缺少用户ID或世界ID"));
                throw new Error('missing ids');
            }
            const resp = await fetch('/api/text-to-image-model', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    model_id: selector.value,
                    auth_token: AUTH_TOKEN,
                    scope: 'world_default',
                }),
            });
            const data = await resp.json();
            if (!data.success) {
                showError(data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_cb2c2de6f049") : "设置默认生图模型失败"));
                throw new Error(data.error || 'set default image failed');
            }
            worldDefaultModels.image = {
                task_id: data.task_id,
                name: data.model_name || opt.dataset.conciseName || opt.textContent || String(data.task_id),
            };
            showSuccess(tOr(
                'success_set_default_image',
                `已设为世界默认生图模型：${worldDefaultModels.image.name}（新会话将使用；当前对话不受影响）`,
                { name: worldDefaultModels.image.name }
            ));
        }


        async function changeTextToImageModel() {
            const selector = document.getElementById('text-to-image-model-selector');
            const model = selector.value;

            if (!model) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_1ef6345e5979") : "请选择生图模型"));
                return;
            }

            // 无论会话是否已创建，先记住用户选择（localStorage），避免刷新丢失
            localStorage.setItem('lastSelectedImageModel', String(model));
            updateImageModelIcon();
            updateImageModelDisplay();

            if (!sessionId) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_create_session_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_56839d49ffca") : "请先创建会话"));
                return;
            }

            if (!USER_ID || !WORLD_ID) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_missing_ids') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f69a259b3310") : "缺少用户ID或世界ID，请刷新页面重试"));
                return;
            }

            if (!AUTH_TOKEN) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_auth_missing') : (typeof window !== 'undefined' && window.t ? window.t("legacy_51e76f8ae222") : "缺少认证信息，请重新登录"));
                return;
            }

            try {
                const response = await fetch('/api/text-to-image-model', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        model_id: model,
                        auth_token: AUTH_TOKEN,
                        session_id: sessionId,
                        scope: 'session'
                    })
                });
                const data = await response.json();
                if (data.success) {
                    const name = selector.options[selector.selectedIndex].text;
                    showSuccess(tOr(
                        'success_switched_session_image',
                        `本对话已切换到 ${name}（下一条消息生效）`,
                        { name }
                    ));
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_switch_image_model_failed', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7382df72c550") : "切换生图模型失败: ") + data.error));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_switch_image_model_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7382df72c550") : "切换生图模型失败: ") + error.message));
            }
            updateImageModelIcon();
            updateImageModelDisplay();
        }

        function getScriptEpisodeNumber(file) {
            if (!file) return '';
            const direct = file.episode_number || file.json_data?.episode_number;
            if (direct) return direct;
            const source = `${file.display_name || ''} ${file.file_name || ''} ${file.name || ''}`;
            const match = source.match(/(?:第\s*)?(\d+)\s*(?:集|episode|ep)?/i);
            return match ? match[1] : '';
        }

        async function openStoryboardFromScript(scriptId, episodeNumber) {
            const currentWorldId = window.currentWorldId || WORLD_ID;
            if (!currentWorldId) {
                alert((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"));
                return;
            }

            const ep = parseInt(episodeNumber, 10);
            if (!ep) {
                alert((typeof window !== 'undefined' && window.t ? window.t("legacy_6d26d5387548") : "该剧本没有集数信息"));
                return;
            }

            // 进入故事板前检查当前世界是否已有角色图和场景图
            const assetsStatus = await checkAssetsComplete();
            const charCount = assetsStatus.character_image_count || 0;
            const locCount = assetsStatus.location_image_count || 0;
            if (charCount === 0 || locCount === 0) {
                let message = '';
                if (charCount === 0 && locCount === 0) {
                    message = window.t ? window.t('storyboard_entry_no_character_and_location_image') : '⚠️ 当前世界还没有角色参考图和场景参考图';
                } else if (charCount === 0) {
                    message = window.t ? window.t('storyboard_entry_no_character_image') : '⚠️ 当前世界还没有角色参考图';
                } else {
                    message = window.t ? window.t('storyboard_entry_no_location_image') : '⚠️ 当前世界还没有场景参考图';
                }
                message += window.t ? window.t('storyboard_entry_submit_hint') : '\n💡 提示：请点击上方的「提交」按钮提交数据后再进入故事板';
                alert(message);
                return;
            }

            const params = new URLSearchParams({
                world_id: currentWorldId,
                episode_number: ep,
            });
            if (scriptId) params.set('script_id', scriptId);
            // 不拼 user_id：storyboard 页面身份只取 localStorage 登录态，URL 里的 user_id 转发后会触发身份一致性 401
            if (WORKFLOW_ID) params.set('workflow_id', WORKFLOW_ID);
            // 注意：不再把 auth_token 放到 URL 中（避免敏感信息暴露），storyboard 会从 localStorage 读取（参考本文件实现）
            window.location.href = `/storyboard?${params.toString()}`;
        }


        function switchFileTab(fileType, evt) {
            currentFileType = fileType;
            document.querySelectorAll('.tab-btn').forEach(tab => tab.classList.remove('active'));
            var target = (evt || event).target;
            if (target) target.closest('.tab-btn').classList.add('active');
            // 新建按钮：世界标签页 / 已入库模式不显示
            const addBtn = document.getElementById('add-file-btn');
            if (addBtn) {
                if (fileType === 'worlds' || (window.ScriptWriterLibrary && window.ScriptWriterLibrary.isLibrary())) {
                    addBtn.style.display = 'none';
                } else {
                    addBtn.style.display = 'flex';
                    const addBtnConfig = {
                        'scripts': { onclick: 'showNewScriptModal()', title: '新建剧本' },
                        'characters': { onclick: 'showNewCharacterModal()', title: '新建角色' },
                        'locations': { onclick: 'showNewLocationModal()', title: '新建场景' },
                        'props': { onclick: 'showNewPropModal()', title: '新建道具' }
                    };
                    const cfg = addBtnConfig[fileType];
                    if (cfg) {
                        addBtn.setAttribute('onclick', cfg.onclick);
                        addBtn.title = cfg.title;
                    }
                }
            }
            // 画风识别区块：仅在「世界」tab 显示
            updateStyleRecognizeVisibility(fileType);
            loadFiles(fileType);
        }

        async function exportWorld() {
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_packing_world') : '正在打包并上传世界数据...');
                const response = await fetch(`/api/export-world?user_id=${USER_ID}&world_id=${WORLD_ID}`);
                const result = await response.json().catch(() => ({}));
                if (!response.ok) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: result.error || response.statusText}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + (result.error || response.statusText)));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
                    return;
                }
                if (!result.success || !result.download_url) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: result.error || (typeof window !== 'undefined' && window.t ? window.t('error_no_download_link') : (typeof window !== 'undefined' && window.t ? window.t("legacy_58247beaf820") : "未获取到下载链接"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_58247beaf820") : "未获取到下载链接"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
                    return;
                }
                const a = document.createElement('a');
                a.href = result.download_url;
                a.download = result.filename || `world_export_${WORLD_ID}_${new Date().toISOString().slice(0,19).replace(/[-T:]/g, '')}.zip`;
                a.target = '_blank';
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_world_exported') : '✓ 世界数据导出成功，已生成下载链接');
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_done') : '导出完成，可通过图床链接下载');
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
            }
        }

        async function exportWorldDoc() {
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_packing_world_doc') : '正在生成并上传 Word 文档...');
                const response = await fetch(`/api/export-world-doc?user_id=${USER_ID}&world_id=${WORLD_ID}`);
                const result = await response.json().catch(() => ({}));
                if (!response.ok) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: result.error || response.statusText}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + (result.error || response.statusText)));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
                    return;
                }
                if (!result.success || !result.download_url) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: result.error || (typeof window !== 'undefined' && window.t ? window.t('error_no_download_link') : (typeof window !== 'undefined' && window.t ? window.t("legacy_58247beaf820") : "未获取到下载链接"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_58247beaf820") : "未获取到下载链接"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
                    return;
                }
                const a = document.createElement('a');
                a.href = result.download_url;
                a.download = result.filename || `world_doc_${WORLD_ID}_${new Date().toISOString().slice(0,19).replace(/[-T:]/g, '')}.docx`;
                a.target = '_blank';
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_world_doc_exported') : '✓ Word 文档导出成功，已生成下载链接');
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_done') : '导出完成，可通过图床链接下载');
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_export_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_export_failed') : '导出失败');
            }
        }

        function triggerImportWorld() {
            document.getElementById('import-world-file').click();
        }

        async function importWorldFromFile(file) {
            if (!file) return;
            if (!file.name.endsWith('.zip')) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_zip_only') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f8eacffabf03") : "请选择 .zip 格式的文件"));
                return;
            }
            if (!confirm(typeof window !== 'undefined' && window.t ? window.t('confirm_import_world', {name: file.name}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_b9307e3cabbf", { value0: file.name }) : `确定要导入 "${file.name}" 吗？\n\n导入会覆盖当前世界的同名数据，请确认。`))) {
                return;
            }
            try {
                // 大文件链路：前端直传七牛 → 后端限速下载 → 后台解包 → 轮询
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_importing_world') : '正在导入世界数据...');
                showWorldImportProgress(typeof window !== 'undefined' && window.t ? window.t('world_import_stage_uploading') : '上传中…', 0);

                // 1) 颁发上传 token
                const tokenResp = await fetch(`/api/world-upload-token`, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                    body: new URLSearchParams({
                        world_id: WORLD_ID,
                        filename: file.name,
                        size: String(file.size),
                    })
                });
                const tokenData = await tokenResp.json().catch(() => ({}));
                if (!tokenResp.ok || !tokenData.success) {
                    throw new Error(tokenData.error || tokenResp.statusText || '获取上传凭证失败');
                }

                // 2) 前端直传七牛（XHR 带 upload.onprogress）
                const key = await uploadWorldZipToQiniu(
                    tokenData.upload_url,
                    tokenData.token,
                    tokenData.key,
                    file
                );

                // 3) 触发后端导入（立即返回 job_id）
                const importResp = await fetch(`/api/import-world-from-cloud`, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                    body: new URLSearchParams({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        key: key,
                    })
                });
                const importData = await importResp.json().catch(() => ({}));
                if (importResp.status === 429) {
                    throw new Error(importData.error || '当前导入任务过多，请稍后再试');
                }
                if (!importResp.ok || !importData.success) {
                    throw new Error(importData.error || importResp.statusText || '创建导入任务失败');
                }

                // 4) 轮询任务进度
                const result = await pollWorldImportStatus(importData.job_id);
                showSuccess('✓ ' + (result.message || (typeof window !== 'undefined' && window.t ? window.t('status_import_done') : '导入完成')));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_import_done') : '导入完成');
                await loadFiles(currentFileType);
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_import_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_5f841acfe5be") : "导入失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_import_failed') : '导入失败');
            } finally {
                hideWorldImportProgress();
            }
        }

        /**
         * 前端直传七牛云（带进度回调）。返回上传后的 key。
         * 用 XHR 而非 fetch，因为需要 xhr.upload.onprogress。
         */
        function uploadWorldZipToQiniu(uploadUrl, token, key, file) {
            return new Promise((resolve, reject) => {
                const xhr = new XMLHttpRequest();
                xhr.open('POST', uploadUrl, true);
                xhr.responseType = 'json';

                xhr.upload.onprogress = (e) => {
                    if (e.lengthComputable) {
                        const pct = Math.round(e.loaded * 100 / e.total);
                        showWorldImportProgress(
                            window.t ? window.t('world_import_stage_uploading') : '上传中…',
                            pct
                        );
                    }
                };

                xhr.onload = () => {
                    if (xhr.status >= 200 && xhr.status < 300) {
                        // 七牛 form 上传成功响应体：{"key":"...","hash":"..."}（取决于 token returnBody）
                        // key 以我们传入的为准
                        resolve(key);
                    } else {
                        let detail = '';
                        try { detail = JSON.stringify(xhr.response || xhr.responseText); } catch (_) { detail = xhr.responseText || ''; }
                        reject(new Error(`上传到云端失败 (HTTP ${xhr.status}): ${detail}`));
                    }
                };

                xhr.onerror = () => reject(new Error('上传到云端失败：网络错误'));
                xhr.ontimeout = () => reject(new Error('上传到云端超时'));

                const formData = new FormData();
                formData.append('token', token);
                formData.append('key', key);
                formData.append('file', file);
                xhr.send(formData);
            });
        }

        /** 轮询后端导入任务状态直到 done/failed */
        async function pollWorldImportStatus(jobId) {
            const stageI18n = {
                downloading: window.t ? window.t('world_import_stage_downloading') : '云端下载中…',
                unpacking: window.t ? window.t('world_import_stage_unpacking') : '解包导入中…',
                done: window.t ? window.t('world_import_stage_done') : '导入完成',
                pending: window.t ? window.t('world_import_stage_pending') : '排队中…',
                failed: window.t ? window.t('world_import_stage_failed') : '导入失败',
            };
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                let resp;
                try {
                    resp = await fetch(`/api/world-import-status?job_id=${encodeURIComponent(jobId)}`);
                } catch (e) {
                    // 网络抖动：继续重试
                    continue;
                }
                if (resp.status === 404) {
                    // job 文件已过 TTL 被清理，或 job_id 不存在
                    throw new Error('导入任务不存在或已过期，请重试');
                }
                const data = await resp.json().catch(() => ({}));
                if (!resp.ok || !data.success) {
                    throw new Error(data.error || '查询导入状态失败');
                }
                const stageLabel = stageI18n[data.stage] || data.stage || '';
                showWorldImportProgress(stageLabel, data.progress || 0, data.status);
                if (data.status === 'done') {
                    return data;
                }
                if (data.status === 'failed') {
                    throw new Error(data.error || '导入失败');
                }
            }
        }

        /** 显示/更新导入进度条。status 可选：done/failed 用于变色 */
        function showWorldImportProgress(stageText, pct, status) {
            const box = document.getElementById('worldImportProgress');
            const stageEl = document.getElementById('worldImportProgressStage');
            const pctEl = document.getElementById('worldImportProgressPct');
            const fillEl = document.getElementById('worldImportProgressFill');
            if (!box) return;
            box.hidden = false;
            if (stageText !== undefined) stageEl.textContent = stageText;
            const p = Math.max(0, Math.min(100, Math.round(pct || 0)));
            pctEl.textContent = p + '%';
            fillEl.style.width = p + '%';
            box.classList.toggle('done', status === 'done');
            box.classList.toggle('error', status === 'failed');
        }

        function hideWorldImportProgress() {
            const box = document.getElementById('worldImportProgress');
            if (!box) return;
            // 延迟隐藏，让用户看到完成/失败状态
            setTimeout(() => {
                box.hidden = true;
                box.classList.remove('done', 'error');
            }, 1500);
        }

        function handleImportWorld(event) {
            const fileInput = event.target;
            const file = fileInput.files[0];
            importWorldFromFile(file).finally(() => {
                fileInput.value = '';
            });
        }

        function initImportDropZone() {
            const dropZone = document.getElementById('importDropZone');
            if (!dropZone) return;

            ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(eventName => {
                dropZone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                }, false);
            });

            ['dragenter', 'dragover'].forEach(eventName => {
                dropZone.addEventListener(eventName, () => {
                    dropZone.classList.add('drag-over');
                }, false);
            });

            ['dragleave', 'drop'].forEach(eventName => {
                dropZone.addEventListener(eventName, (e) => {
                    // dragleave 仅在真正离开 dropZone 时移除高亮，避免进入子元素时闪烁
                    if (eventName === 'dragleave' && dropZone.contains(e.relatedTarget)) {
                        return;
                    }
                    dropZone.classList.remove('drag-over');
                }, false);
            });

            dropZone.addEventListener('drop', (e) => {
                const file = e.dataTransfer.files[0];
                importWorldFromFile(file);
            }, false);
        }

        async function loadFiles(fileType) {
            if (window.ScriptWriterLibrary && window.ScriptWriterLibrary.isLibrary()) {
                return window.ScriptWriterLibrary.loadLibraryFiles(fileType);
            }
            const fileItemsContainer = document.getElementById('file-items-container');
            try {
                const apiMap = {
                    'worlds': '/api/world-files',
                    'characters': '/api/characters-files',
                    'scripts': '/api/scripts-files',
                    'locations': '/api/locations-files',
                    'props': '/api/props-files'
                };

                // 添加 raw_json=true 参数以获取完整的JSON数据（包括reference_image）
                const response = await fetch(`${apiMap[fileType]}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();

                if (checkTokenExpired(data, response)) {
                    return;
                }

                // 兼容两种返回格式: {success, xxx:[]} 和 {code:0, data:{data:[]}}
                const isSuccess = data.success || data.code === 0;
                if (isSuccess) {
                    // 优先从 data.data.data 获取（server.py格式），否则从对应字段获取（script_writer_api格式）
                    let files = data.data?.data || data.worlds || data.characters || data.scripts || data.locations || data.props || [];

                    // 对于世界文件，只显示当前世界的文件
                    if (fileType === 'worlds') {
                        files = files.filter(file => file.name === `world_${WORLD_ID}.json`);
                        // 如果没有世界文件，创建一个虚拟的世界文件条目
                        if (files.length === 0) {
                            files = [{ name: `world_${WORLD_ID}.json`, exists: false }];
                        }
                    }
                    if (fileType === 'scripts') {
                        files = files.sort((a, b) => {
                            const episodeA = parseInt(a.episode_number) || 0;
                            const episodeB = parseInt(b.episode_number) || 0;
                            return episodeA - episodeB;
                        });
                    }

                    if (files.length === 0) {
                        fileItemsContainer.innerHTML = '<div class="file-empty">暂无文件</div>';
                        return;
                    }

                    fileItemsContainer.innerHTML = '';
                    files.forEach(file => {
                        const fileItem = document.createElement('div');
                        fileItem.className = 'file-item';
                        fileItem.dataset.fileType = fileType;

                        // 对于角色、场景、道具、剧本，添加图片预览图标和删除按钮
                        let imageIconHtml = '';
                        let voiceIconHtml = '';
                        let deleteButtonHtml = '';
                        let storyboardButtonHtml = '';

                        // 角色、场景、道具显示图片预览图标（无图时也保持可点：角色打开参考图片快捷弹窗）
                        if (['characters', 'locations', 'props'].includes(fileType)) {
                            // reference_image 在 json_data 对象里
                            const referenceImage = file.json_data?.reference_image || file.reference_image;
                            const hasImage = referenceImage && referenceImage.trim() !== '';
                            const iconClass = hasImage ? 'has-image' : 'no-image';
                            const iconTitle = hasImage ? '预览图片' : '暂无参考图，点击设置';
                            imageIconHtml = `
                                <button class="file-btn image-preview-btn ${iconClass}" data-action="preview-image" data-file-type="${escapeHtmlAttr(fileType)}" data-file-name="${escapeHtmlAttr(file.name || '')}" title="${iconTitle}">
                                    ${IMAGE_PREVIEW_ICON_SVG}
                                </button>
                            `;
                            // 图片生成中：预览图标替换为 loading 圈（不含文字，避免挤占名称宽度）
                            if (imageGeneratingKeys.has(assetGeneratingKey(fileType, file.name || ''))) {
                                fileItem.classList.add('image-generating');
                            }
                        }

                        // 角色显示音色播放按钮（无声时也保持可点：打开参考音频快捷弹窗设置音色）
                        if (fileType === 'characters') {
                            const defaultVoice = file.json_data?.default_voice || '';
                            const hasVoice = defaultVoice && defaultVoice.trim() !== '';
                            const voiceClass = hasVoice ? 'has-voice' : 'no-voice';
                            const voiceTitle = hasVoice ? '播放音色' : '暂无音色，点击设置';
                            voiceIconHtml = `
                                <button class="file-btn voice-play-btn ${voiceClass}" data-action="play-voice" data-file-name="${escapeHtmlAttr(file.name || '')}" title="${voiceTitle}">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
                                        <path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>
                                        <path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>
                                    </svg>
                                </button>
                            `;
                        }
                        
                        // 角色、场景、道具、剧本都显示删除按钮
                        if (['characters', 'locations', 'props', 'scripts'].includes(fileType)) {
                            // 从 file_path 提取相对路径（script_writer 之后的部分）
                            let relativePath = '';
                            if (file.file_path) {
                                // 兼容 Windows 反斜杠和 Unix 正斜杠
                                const normalizedPath = file.file_path.replace(/\\/g, '/');
                                const pathMatch = normalizedPath.match(/script_writer\/(.*)/)
                                if (pathMatch) {
                                    relativePath = pathMatch[1];
                                } else {
                                    // fallback: 从文件名构造完整路径（包含前缀和扩展名）
                                    const fileName = file.file_path.split(/[/\\]/).pop();
                                    relativePath = `${USER_ID}/${WORLD_ID}/${fileType}/${fileName}`;
                                }
                            } else {
                                // 如果没有 file_path，构造默认路径
                                relativePath = `${USER_ID}/${WORLD_ID}/${fileType}/${file.name}`;
                            }
                            // 转义路径中的特殊字符
                            deleteButtonHtml = `
                                <button class="file-btn delete-btn" data-action="delete" data-file-path="${escapeHtmlAttr(relativePath)}" title="删除" data-i18n-title="title_delete">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <polyline points="3 6 5 6 21 6"/>
                                        <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>
                                        <line x1="10" y1="11" x2="10" y2="17"/>
                                        <line x1="14" y1="11" x2="14" y2="17"/>
                                    </svg>
                                </button>
                            `;
                        }
                        
                        if (fileType === 'scripts') {
                            storyboardButtonHtml = `
                                <button class="file-btn storyboard-btn" data-action="open-storyboard" data-script-id="${escapeHtmlAttr(file.id || file.script_id || '')}" data-episode-number="${escapeHtmlAttr(getScriptEpisodeNumber(file))}" title="打开故事板">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <rect x="3" y="4" width="18" height="16" rx="2"/>
                                        <path d="M8 4v16M3 9h18M3 15h18"/>
                                    </svg>
                                </button>
                            `;
                        }

                        // 剧本使用 display_name 展示，其他类型使用 name
                        const displayName = (fileType === 'scripts' && file.display_name) ? file.display_name : file.name;
                        // 剧本使用 file_name 作为 API 键，其他类型使用 name
                        const fileKey = (fileType === 'scripts' && file.file_name) ? file.file_name : file.name;

                        fileItem.innerHTML = `
                            <div class="file-name">${escapeHtml(displayName)}</div>
                            <div class="file-actions">
                                ${imageIconHtml}
                                ${voiceIconHtml}
                                ${storyboardButtonHtml}
                                ${deleteButtonHtml}
                                <button class="file-btn view-btn" data-action="view" data-file-type="${escapeHtmlAttr(fileType)}" data-file-key="${escapeHtmlAttr(fileKey)}" title="查看" data-i18n-title="title_view">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>
                                        <circle cx="12" cy="12" r="3"/>
                                    </svg>
                                </button>
                                <button class="file-btn edit-btn" data-action="edit" data-file-type="${escapeHtmlAttr(fileType)}" data-file-key="${escapeHtmlAttr(fileKey)}" title="编辑" data-i18n-title="title_edit">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                        <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>
                                        <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>
                                    </svg>
                                </button>
                            </div>
                        `;
                        fileItemsContainer.appendChild(fileItem);
                    });

                    // 渲染完成后应用图片生成中标识（预览图标 → loading 圈）
                    applyImageGeneratingBadges();

                    // Event delegation for file action buttons (replaces inline onclick for XSS safety)
                    if (!fileItemsContainer._delegationBound) {
                        fileItemsContainer._delegationBound = true;
                        fileItemsContainer.addEventListener('click', function(e) {
                            var btn = e.target.closest('[data-action]');
                            if (!btn) return;
                            var action = btn.dataset.action;
                            if (action === 'preview-image') {
                                // 角色无参考图时：点击打开参考图片快捷弹窗（与编辑界面同构）；有图维持预览
                                if (btn.dataset.fileType === 'characters' && btn.classList.contains('no-image')) {
                                    openCharacterAssetModal(btn.dataset.fileName, 'image');
                                } else {
                                    previewItemImage(btn.dataset.fileType, btn.dataset.fileName);
                                }
                            } else if (action === 'play-voice') {
                                // 角色无声时：点击打开参考音频快捷弹窗（与编辑界面同构）；有声维持播放
                                if (btn.classList.contains('no-voice')) {
                                    openCharacterAssetModal(btn.dataset.fileName, 'voice');
                                } else {
                                    playCharacterVoice(btn.dataset.fileName);
                                }
                            } else if (action === 'delete') {
                                deleteStagingFile(btn.dataset.filePath);
                            } else if (action === 'open-storyboard') {
                                openStoryboardFromScript(btn.dataset.scriptId, btn.dataset.episodeNumber);
                            } else if (action === 'view') {
                                viewFile(btn.dataset.fileType, btn.dataset.fileKey);
                            } else if (action === 'edit') {
                                editModalSectionFocus = null;
                                editFile(btn.dataset.fileType, btn.dataset.fileKey);
                            }
                        });
                    }
                } else {
                    fileItemsContainer.innerHTML = '<div class="file-empty">加载失败</div>';
                }
            } catch (error) {
                fileItemsContainer.innerHTML = '<div class="file-empty">加载失败</div>';
            }
        }

        async function viewFile(fileType, fileName) {
            try {
                const apiMap = {
                    'worlds': '/api/world-files',
                    'characters': '/api/characters-files',
                    'scripts': '/api/scripts-files',
                    'locations': '/api/locations-files',
                    'props': '/api/props-files'
                };
                
                const response = await fetch(`${apiMap[fileType]}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                if (data.success) {
                    document.querySelectorAll('.view-form').forEach(form => form.style.display = 'none');
                    
                    let jsonData = data.world?.json_data || data.character?.json_data || data.location?.json_data || data.prop?.json_data || data.script?.json_data || {};
                    
                    if (!jsonData || Object.keys(jsonData).length === 0) {
                        const content = data.world?.content || data.character?.content || data.script?.content || data.location?.content || data.prop?.content || data.content || '';
                        try {
                            if (content.trim()) {
                                jsonData = JSON.parse(content);
                            } else {
                                jsonData = {};
                            }
                        } catch (e) {
                            showTextViewer(fileName, content);
                            document.getElementById('view-modal').classList.add('show');
                            return;
                        }
                    }
                    
                    if (fileType === 'worlds') {
                        showWorldViewer(fileName, jsonData);
                    } else if (fileType === 'characters') {
                        showCharacterViewer(fileName, jsonData);
                    } else if (fileType === 'locations') {
                        showLocationViewer(fileName, jsonData);
                    } else if (fileType === 'props') {
                        showPropViewer(fileName, jsonData);
                    } else if (fileType === 'scripts') {
                        showScriptViewer(fileName, jsonData);
                    } else {
                        const content = data.character?.content || data.script?.content || data.content || '';
                        showTextViewer(fileName, content);
                    }
                    
                    document.getElementById('view-modal').classList.add('show');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_view_file_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_e91efbfdb834") : "查看文件失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_view_file_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_e91efbfdb834") : "查看文件失败: ") + error.message));
            }
        }

        function showWorldViewer(fileName, data) {
            data.story_type = normalizeStoryType(data.story_type);
            document.getElementById('view-modal-title').textContent = `🌍 查看世界 - ${fileName}`;
            document.getElementById('world-view-form').style.display = 'block';
            document.getElementById('view-world-name').textContent = data.name || '未设置';
            document.getElementById('view-world-user-id').textContent = data.user_id || '未设置';
            document.getElementById('world-story-type-view').textContent = getStoryTypeLabel(data.story_type);
            document.getElementById('view-world-description').textContent = data.description || '未设置';
            document.getElementById('view-world-story-outline').textContent = data.story_outline || '未设置';
            document.getElementById('view-world-visual-style').textContent = data.visual_style || '未设置';
            document.getElementById('view-world-era-environment').textContent = data.era_environment || '未设置';
            document.getElementById('view-world-color-language').textContent = data.color_language || '未设置';
            document.getElementById('view-world-created').textContent = data.create_time || '未设置';
            document.getElementById('view-world-updated').textContent = data.update_time || '未设置';
        }

        function showCharacterViewer(fileName, data) {
            document.getElementById('view-modal-title').textContent = `👤 查看角色 - ${fileName}`;
            document.getElementById('character-view-form').style.display = 'block';
            document.getElementById('view-char-name').textContent = data.name || '未设置';
            document.getElementById('view-char-age').textContent = data.age || '未设置';
            document.getElementById('view-char-identity').textContent = data.identity || '未设置';
            document.getElementById('view-char-appearance').textContent = data.appearance || '未设置';
            document.getElementById('view-char-personality').textContent = data.personality || '未设置';
            document.getElementById('view-char-behavior').textContent = data.behavior || '未设置';
            document.getElementById('view-char-other').textContent = data.other_info || '未设置';
            
            const imageContainer = document.getElementById('view-char-image-container');
            displayImage(imageContainer, data.reference_image);
        }

        function showLocationViewer(fileName, data) {
            document.getElementById('view-modal-title').textContent = `🏛️ 查看场景 - ${fileName}`;
            document.getElementById('location-view-form').style.display = 'block';
            document.getElementById('view-loc-name').textContent = data.name || '未设置';
            const parentLabel = resolveParentName(data) || '无';
            document.getElementById('view-loc-parent').textContent = parentLabel;
            document.getElementById('view-loc-description').textContent = data.description || '未设置';

            const imageContainer = document.getElementById('view-loc-image-container');
            displayImage(imageContainer, data.reference_image);

            // 「3D 空间」入口（location_3d_space_design.md §5.2）：查看弹窗只读
            setupLocationWorldEntry('view-loc', data, fileName, { readonly: true });
        }

        // ==================== 场景 3D 空间入口（查看弹窗 / 编辑表单） ====================
        /** 入口解析序号：只让最后一次解析结果生效（快速切换场景时旧结果作废） */
        let locationWorldEntrySeq = 0;

        function locationWorldText(key, fallback) {
            const text = window.t ? window.t(key) : '';
            return (text && text !== key) ? text : fallback;
        }

        /** 解析场景的数据库行上下文：已入库数据带 db_id 直接用；暂存文件数据不带，
         *  按场景名反查 DB 行（uk_world_name 同名唯一）。查不到返回 null。
         *  §30 彻底替换：场景 3D 以 glb_url（GLB）+ anchor_json（编辑器锚点）
         *  为唯一权威，three_scene_code 世界代码不再读取。 */
        async function resolveLocationWorldContext(data, fileName) {
            const name = String((data && data.name) || fileName || '').trim();
            if (!name) return null;
            let row = null;
            if (data && data.db_id != null && data.db_id !== '') {
                row = {
                    id: data.db_id,
                    user_id: data.user_id,
                    glb_url: data.glb_url,
                    anchor_json: data.anchor_json,
                    reference_image: data.reference_image,
                };
            } else {
                const response = await fetch(
                    `/api/locations?page=1&page_size=5&world_id=${WORLD_ID}&keyword=${encodeURIComponent(name)}`,
                    { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}`, 'X-User-Id': String(USER_ID || '') } },
                );
                const result = await response.json();
                const rows = ((result || {}).data || {}).data || [];
                row = rows.find((item) => String((item || {}).name || '').trim() === name) || null;
            }
            if (!row || !row.id) return null;
            return {
                id: Number(row.id),
                userId: row.user_id,
                name,
                // 场景 3D 资产（GLB 唯一权威）：入口状态行与编辑器宿主共用
                glbUrl: String((row || {}).glb_url || '').trim(),
                anchors: (row || {}).anchor_json || null,
                // 默认图：场景底图（编辑器参考），不再作为「生成」输入
                referenceImage: String((row || {}).reference_image || '').trim(),
            };
        }

        function renderLocationWorldStatus(statusEl, context) {
            const summary = window.LocationWorldEditor.summarizeSceneAsset({
                glbUrl: context.glbUrl,
                anchors: context.anchors,
            });
            statusEl.className = 'lwe-entry-status' + (summary.hasScene ? ' is-present' : '');
            if (summary.hasScene) {
                statusEl.textContent = window.LocationWorldEditor.describeScene({
                    glbUrl: context.glbUrl,
                    anchors: context.anchors,
                });
            } else {
                statusEl.textContent = locationWorldText(
                    'lwe_entry_absent_editor',
                    '暂无 3D 空间（在 3D 空间编辑器中建模或导入 GLB 后保存）',
                );
            }
        }

        /** 各入口最近一次解析出的上下文：编辑器保存/删除/生成后，按新的世界
         *  状态重渲染按钮与状态行（前缀 view-loc / loc → {context, readonly}） */
        const locationWorldEntryContexts = {};

        /** 「3D 空间」入口（location_3d_space_design.md §5.2）：布景世界存在
         *  location 数据库行上。按前缀定位容器/按钮/状态行（view-loc / loc），
         *  解析出 DB 行后显示入口；查不到（未入库）时整行不显示。
         *  查看弹窗只读；编辑表单仅创建者可改（与后端保存接口同口径）。
         *  §30 彻底替换：打开即网页版 3D 编辑器（GLB 唯一权威），无「生成」变体。 */
        async function setupLocationWorldEntry(prefix, data, fileName, options) {
            const readonly = !!(options && options.readonly);
            const container = document.getElementById(`${prefix}-3d-container`);
            if (!container) return;
            const seq = ++locationWorldEntrySeq;
            delete locationWorldEntryContexts[prefix];
            container.style.display = 'none';
            delete container.dataset.locationId;
            let context = null;
            try {
                context = await resolveLocationWorldContext(data, fileName);
            } catch (error) {
                console.warn('3D 空间入口：场景反查失败（入口保持隐藏）', error);
            }
            if (seq !== locationWorldEntrySeq) return;
            if (!context) return;
            applyLocationWorldEntry(prefix, context, { readonly });
        }

        /** 按当前场景 3D 资产（GLB）状态渲染入口（按钮文案 / 点击行为 + 状态行）。
         *  §30 彻底替换：不再有「✨ 生成 3D 空间」变体——建模/导入在编辑器内完成，
         *  入口只区分可编辑（创建者）/只读。 */
        function applyLocationWorldEntry(prefix, context, options) {
            const readonly = !!(options && options.readonly);
            const container = document.getElementById(`${prefix}-3d-container`);
            const button = document.getElementById(`${prefix}-3d-btn`);
            const status = document.getElementById(`${prefix}-3d-status`);
            const editor = window.LocationWorldEditor;
            if (!container || !button || !status || !editor) return;
            const canEdit = !readonly && String(context.userId) === String(USER_ID);
            locationWorldEntryContexts[prefix] = { context, readonly };
            container.dataset.locationId = String(context.id);
            container.dataset.referenceImage = context.referenceImage ? '1' : '0';
            container.style.display = 'block';
            renderLocationWorldStatus(status, context);
            button.textContent = canEdit
                ? locationWorldText('lwe_btn_edit', '🌍 编辑 3D 空间')
                : locationWorldText('lwe_btn_view', '🌍 查看 3D 空间');
            button.classList.toggle('btn-primary', canEdit);
            button.classList.toggle('btn-secondary', !canEdit);
            button.onclick = () => editor.open({
                locationId: context.id,
                locationName: context.name,
                authToken: AUTH_TOKEN,
                userId: USER_ID,
                readonly: !canEdit,
            });
        }

        // 场景 3D 资产保存后（编辑器内保存 → scene-asset 落库 → 宿主广播），
        // 按新的 GLB/锚点状态重渲染各入口
        document.addEventListener('location-world-changed', (event) => {
            const detail = event && event.detail;
            if (!detail || !window.LocationWorldEditor) return;
            for (const prefix of ['loc', 'view-loc']) {
                const entry = locationWorldEntryContexts[prefix];
                if (!entry || String(entry.context.id) !== String(detail.locationId)) continue;
                // detail 携带编辑器回传的最新资产；旧会话晚到回调不改写入口
                if (detail.glbUrl !== undefined) entry.context.glbUrl = String(detail.glbUrl || '').trim();
                if (detail.anchors !== undefined) entry.context.anchors = detail.anchors;
                applyLocationWorldEntry(prefix, entry.context, { readonly: entry.readonly });
            }
        });

        // ==================== 场景父级（仅顶级可选） ====================
        /** 缓存本世界场景 JSON 列表：[{name, parent_name, parent_id, ...}] */
        let cachedLocationJsonList = [];

        /** 无父引用 = 顶级（未落库只看文件字段，不查 DB） */
        function isTopLevelLocation(locJson) {
            if (!locJson || typeof locJson !== 'object') return true;
            const parentName = String(locJson.parent_name ?? '').trim();
            if (parentName) return false;
            const pid = locJson.parent_id;
            if (pid === null || pid === undefined || pid === '') return true;
            return false;
        }

        /**
         * 解析父场景名称（兼容 parent_name / 数字 parent_id / 名称字符串 parent_id）
         * @param {object} locJson
         * @param {Array} [allLocs]
         */
        function resolveParentName(locJson, allLocs) {
            if (!locJson || typeof locJson !== 'object') return null;
            const pn = String(locJson.parent_name ?? '').trim();
            if (pn) return pn;
            const pid = locJson.parent_id;
            if (pid === null || pid === undefined || pid === '') return null;
            const pidStr = String(pid).trim();
            if (!pidStr) return null;
            // 纯数字：尝试在列表中用 id 反查 name（历史同步残留）
            if (/^\d+$/.test(pidStr) && Array.isArray(allLocs)) {
                const byId = allLocs.find((l) => String(l.id) === pidStr || String(l.db_id) === pidStr);
                if (byId && byId.name) return String(byId.name).trim();
            }
            // 非纯数字或反查失败：当作名称
            if (!/^\d+$/.test(pidStr)) return pidStr;
            return pidStr;
        }

        /** 拉取本世界场景 JSON 列表（含 json_data） */
        async function fetchLocationJsonList() {
            try {
                const response = await fetch(
                    `/api/locations-files?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`,
                    { headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` } }
                );
                const data = await response.json();
                const locs = data.locations || data.data?.data || [];
                cachedLocationJsonList = locs.map((l) => {
                    const jd = l.json_data && typeof l.json_data === 'object' ? l.json_data : l;
                    return {
                        name: jd.name || l.name || '',
                        parent_name: jd.parent_name ?? null,
                        parent_id: jd.parent_id ?? null,
                        id: jd.id ?? null,
                        ...jd,
                    };
                }).filter((l) => l.name);
                return cachedLocationJsonList;
            } catch (e) {
                console.warn('获取场景列表失败:', e);
                cachedLocationJsonList = [];
                return [];
            }
        }

        /**
         * 填充父级场景下拉：仅顶级场景
         * @param {HTMLSelectElement} selectEl
         * @param {{ excludeName?: string, selectedParentName?: string|null }} [opts]
         */
        async function loadTopLevelParentOptions(selectEl, opts = {}) {
            if (!selectEl) return;
            const excludeName = (opts.excludeName || '').trim();
            const selectedParentName = (opts.selectedParentName || '').trim();
            const list = await fetchLocationJsonList();
            const tops = list.filter((l) => isTopLevelLocation(l) && l.name !== excludeName);

            selectEl.innerHTML = '';
            const emptyOpt = document.createElement('option');
            emptyOpt.value = '';
            emptyOpt.textContent = '无（顶层场景）';
            selectEl.appendChild(emptyOpt);

            tops.forEach((loc) => {
                const opt = document.createElement('option');
                opt.value = loc.name;
                opt.textContent = loc.name;
                if (selectedParentName && loc.name === selectedParentName) {
                    opt.selected = true;
                }
                selectEl.appendChild(opt);
            });

            // 历史父级已非顶级或已删除：保留可见但禁用，避免静默丢失
            if (selectedParentName && !tops.some((t) => t.name === selectedParentName)) {
                const stale = document.createElement('option');
                stale.value = selectedParentName;
                stale.textContent = `${selectedParentName}（已非顶级或已删除，请重选）`;
                stale.disabled = true;
                stale.selected = true;
                selectEl.appendChild(stale);
            }
        }

        function showPropViewer(fileName, data) {
            document.getElementById('view-modal-title').textContent = `🎁 查看道具 - ${fileName}`;
            document.getElementById('prop-view-form').style.display = 'block';
            document.getElementById('view-prop-name').textContent = data.name || '未设置';
            document.getElementById('view-prop-type').textContent = data.type || '未设置';
            document.getElementById('view-prop-description').textContent = data.description || '未设置';
            
            const imageContainer = document.getElementById('view-prop-image-container');
            displayImage(imageContainer, data.reference_image);
        }

        function showScriptViewer(fileName, data) {
            const epLabel = data.episode_number ? `第${data.episode_number}集：` : '';
            document.getElementById('view-modal-title').textContent = `📜 查看剧本 - ${epLabel}${data.title || fileName}`;
            document.getElementById('script-view-form').style.display = 'block';
            document.getElementById('view-script-title').textContent = data.title || '未设置';
            document.getElementById('view-script-episode').textContent = data.episode_number || '未设置';
            document.getElementById('view-script-content').textContent = data.content || '未设置';
            document.getElementById('view-script-created').textContent = data.create_time || '未设置';
            document.getElementById('view-script-updated').textContent = data.update_time || '未设置';
        }

        function showTextViewer(fileName, content) {
            document.getElementById('view-modal-title').textContent = `📄 ${fileName}`;
            document.getElementById('text-view-form').style.display = 'block';
            document.getElementById('view-modal-content').textContent = content;
        }

        function displayImage(container, imageUrl) {
            container.innerHTML = '';
            
            if (!imageUrl || imageUrl.trim() === '') {
                container.innerHTML = '<div class="view-field">未设置</div>';
                return;
            }
            
            if (imageUrl.startsWith('http://') || imageUrl.startsWith('https://') || imageUrl.startsWith('/')) {
                const img = document.createElement('img');
                img.src = imageUrl;
                img.className = 'preview-image';
                img.alt = '参考图片';
                img.onerror = function() {
                    container.innerHTML = `<div class="view-field">图片加载失败<br><small>${escapeHtml(imageUrl)}</small></div>`;
                };
                container.appendChild(img);
            } else {
                container.innerHTML = `<div class="view-field">${escapeHtml(imageUrl)}</div>`;
            }
        }

        function closeViewModal() {
            document.getElementById('view-modal').classList.remove('show');
        }

        // 剧本全屏查看
        let _fullscreenFontSize = 14;
        let _fullscreenEditMode = false;

        function openScriptFullscreen() {
            _fullscreenEditMode = false;
            const content = document.getElementById('view-script-content').textContent || '';
            const title = document.getElementById('view-modal-title').textContent || '📜 剧本内容';
            document.getElementById('fullscreen-title').textContent = title;
            document.getElementById('fullscreen-script-content').textContent = content;
            document.getElementById('fullscreen-script-content').style.display = '';
            document.getElementById('fullscreen-script-textarea').style.display = 'none';
            _fullscreenFontSize = 14;
            updateFullscreenFontSize();
            document.getElementById('script-fullscreen-overlay').classList.add('show');
            document.addEventListener('keydown', _fullscreenKeyHandler);
        }

        function openScriptFullscreenFromEdit() {
            _fullscreenEditMode = true;
            const content = document.getElementById('script-content').value || '';
            const title = document.getElementById('script-title').value || '剧本内容';
            document.getElementById('fullscreen-title').textContent = '📜 ' + title;
            document.getElementById('fullscreen-script-textarea').value = content;
            document.getElementById('fullscreen-script-content').style.display = 'none';
            document.getElementById('fullscreen-script-textarea').style.display = '';
            _fullscreenFontSize = 14;
            updateFullscreenFontSize();
            document.getElementById('script-fullscreen-overlay').classList.add('show');
            document.getElementById('fullscreen-script-textarea').focus();
            document.addEventListener('keydown', _fullscreenKeyHandler);
        }

        function closeScriptFullscreen() {
            if (_fullscreenEditMode) {
                const edited = document.getElementById('fullscreen-script-textarea').value || '';
                document.getElementById('script-content').value = edited;
            }
            document.getElementById('script-fullscreen-overlay').classList.remove('show');
            document.removeEventListener('keydown', _fullscreenKeyHandler);
        }

        function _fullscreenKeyHandler(e) {
            if (e.key === 'Escape') closeScriptFullscreen();
        }

        function changeFullscreenFontSize(delta) {
            _fullscreenFontSize = Math.max(12, Math.min(32, _fullscreenFontSize + delta));
            updateFullscreenFontSize();
        }

        function updateFullscreenFontSize() {
            document.getElementById('fullscreen-script-content').style.fontSize = _fullscreenFontSize + 'px';
            document.getElementById('fullscreen-script-textarea').style.fontSize = _fullscreenFontSize + 'px';
            document.getElementById('fullscreen-font-size').textContent = _fullscreenFontSize + 'px';
        }

        async function editFile(fileType, fileName) {
            try {
                const apiMap = {
                    'worlds': '/api/world-files',
                    'characters': '/api/characters-files',
                    'scripts': '/api/scripts-files',
                    'locations': '/api/locations-files',
                    'props': '/api/props-files'
                };
                
                const response = await fetch(`${apiMap[fileType]}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                
                if (checkTokenExpired(data, response)) {
                    return;
                }
                
                if (data.success) {
                    currentEditFile.fileType = fileType;
                    currentEditFile.fileName = fileName;
                    currentEditFile.source = 'staging';
                    currentEditFile.id = null;
                    
                    document.querySelectorAll('.edit-form').forEach(form => form.style.display = 'none');
                    
                    let jsonData = data.world?.json_data || data.character?.json_data || data.location?.json_data || data.prop?.json_data || data.script?.json_data || {};
                    
                    if (!jsonData || Object.keys(jsonData).length === 0) {
                        const content = data.world?.content || data.character?.content || data.script?.content || data.location?.content || data.prop?.content || data.content || '';
                        try {
                            if (content.trim()) {
                                jsonData = JSON.parse(content);
                            } else {
                                jsonData = {};
                            }
                        } catch (e) {
                            showTextEditor(fileName, content);
                            document.getElementById('edit-modal').classList.add('show');
                            return;
                        }
                    }
                    
                    if (fileType === 'worlds') {
                        showWorldEditor(fileName, jsonData);
                    } else if (fileType === 'characters') {
                        showCharacterEditor(fileName, jsonData);
                    } else if (fileType === 'locations') {
                        showLocationEditor(fileName, jsonData);
                    } else if (fileType === 'props') {
                        showPropEditor(fileName, jsonData);
                    } else if (fileType === 'scripts') {
                        showScriptEditor(fileName, jsonData);
                    } else {
                        showTextEditor(fileName, content);
                    }
                    
                    document.getElementById('edit-modal').classList.add('show');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_read_file_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_0541fcf758ab") : "读取文件失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_edit_file_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_b70aa50bdaaa") : "编辑文件失败: ") + error.message));
            }
        }

        // 编辑弹窗区块聚焦模式：null=完整编辑弹窗；'voice'/'image'=角色资产快捷弹窗
        // （复用编辑弹窗，仅显示参考音频/参考图片区块，交互与编辑界面完全一致）
        let editModalSectionFocus = null;

        async function openCharacterAssetModal(fileName, section) {
            if (!fileName) return;
            editModalSectionFocus = (section === 'image') ? 'image' : 'voice';
            await editFile('characters', fileName);
        }

        function applyEditModalSectionFocus() {
            const groups = document.querySelectorAll('#character-edit-form .form-group');
            groups.forEach(function (g) { g.style.display = ''; });
            if (!editModalSectionFocus) return;
            const targetId = editModalSectionFocus === 'image' ? 'char-form-group-image' : 'char-form-group-voice';
            groups.forEach(function (g) {
                if (g.id !== targetId) g.style.display = 'none';
            });
            const modalBody = document.querySelector('#edit-modal .modal-body');
            if (modalBody) modalBody.scrollTop = 0;
        }

        function showCharacterEditor(fileName, data) {
            const focusTitle = editModalSectionFocus === 'voice' ? '🎙️ 参考音频'
                : (editModalSectionFocus === 'image' ? '🖼️ 参考图片' : '✏️ 编辑角色');
            document.getElementById('edit-modal-title').textContent = `${focusTitle} - ${fileName}`;
            document.getElementById('character-edit-form').style.display = 'block';
            document.getElementById('char-name').value = data.name || '';
            document.getElementById('char-age').value = data.age || '';
            document.getElementById('char-identity').value = data.identity || '';
            document.getElementById('char-appearance').value = data.appearance || '';
            document.getElementById('char-personality').value = data.personality || '';
            document.getElementById('char-behavior').value = data.behavior || '';
            document.getElementById('char-other').value = data.other_info || '';
            document.getElementById('char-default-voice').value = data.default_voice || '';
            document.getElementById('char-voice-desc').value = data.voice_desc || '';
            updateVoiceDescButtonState();
            document.getElementById('char-image').value = data.reference_image || '';

            showCharacterDefaultVoicePreview(data.default_voice || '');

            // 如果有图片，显示预览
            if (data.reference_image) {
                showImagePreview('char-image', data.reference_image);
            } else {
                removeImagePreview('char-image');
            }

            // 填充多服装参考图
            const multiImageList = document.getElementById('char-multi-image-list');
            multiImageList.innerHTML = '';
            if (data.reference_images && Array.isArray(data.reference_images)) {
                data.reference_images.forEach(img => {
                    addCharMultiImageItem(multiImageList, img.label || '服装', img.url, img.id);
                });
            }
            // 记录打开时是否带变体格子：保存时据此决定要不要对 reference_images 表态
            // （键缺失=不表态，[]=显式清空；无条件输出 [] 会把 DB 里没进文件仓的变体图清掉）
            multiImageList.dataset.openedWithVariants =
                multiImageList.querySelectorAll('[data-multi-char-image]').length > 0 ? '1' : '0';

            // 快捷弹窗模式：仅显示目标区块（参考音频/参考图片）
            applyEditModalSectionFocus();
        }

        function showCharacterDefaultVoicePreview(audioUrl) {
            const preview = document.getElementById('char-default-voice-preview');
            const audio = preview.querySelector('audio');
            if (!audioUrl) {
                preview.style.display = 'none';
                audio.removeAttribute('src');
                return;
            }
            audio.src = audioUrl;
            preview.style.display = 'block';
        }

        function clearCharacterDefaultVoice() {
            document.getElementById('char-default-voice').value = '';
            showCharacterDefaultVoicePreview('');
            updateVoiceDescButtonState();
        }

        // 音色描述「自动生成」按钮：有参考音频才可点击（指纹与音频同源，
        // 音频是声音的最终事实）。参考音频输入框为 readonly，仅在
        // 打开编辑器 / 上传 / 生成 / 清空这四个入口变化，各处调用本函数刷新状态。
        function updateVoiceDescButtonState() {
            const hasVoice = !!document.getElementById('char-default-voice').value.trim();
            document.getElementById('generate-voice-desc-btn').disabled = !hasVoice;
        }

        // ==================== 公共音色库选择（角色参考音频） ====================
        // 与 index.html 声音页「音色合成-参考音频-从音色库选择」同源（GET /api/tts/voices），
        // 仅保留 provider='reference_audio' 的 AI 合成预置音色，火山（豆包）音色不展示、不可选。
        let voiceLibraryVoices = [];
        let voiceLibraryLoaded = false;
        let voiceLibraryLoading = false;
        let voiceLibraryPlayingAudio = null;
        let voiceLibraryPlayingBtn = null;

        function openCharacterVoiceLibrary() {
            document.getElementById('voice-library-modal').classList.add('show');
            if (!voiceLibraryLoaded && !voiceLibraryLoading) {
                loadCharacterVoiceLibrary();
            } else {
                renderVoiceLibraryList();
            }
        }

        function closeCharacterVoiceLibrary() {
            document.getElementById('voice-library-modal').classList.remove('show');
            stopVoiceLibraryPreview();
        }

        async function loadCharacterVoiceLibrary() {
            const listEl = document.getElementById('voice-library-list');
            voiceLibraryLoading = true;
            listEl.innerHTML = '';
            const loadingTip = document.createElement('div');
            loadingTip.className = 'voice-lib-empty';
            loadingTip.textContent = window.t ? window.t('voice_library_loading') : '正在加载音色库...';
            listEl.appendChild(loadingTip);
            try {
                const response = await fetch('/api/tts/voices?page_size=300', {
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) {
                    listEl.innerHTML = '';
                    return;
                }
                if (!data.success) {
                    throw new Error(data.error || data.detail || 'load failed');
                }
                voiceLibraryVoices = (data.voices || []).filter(function (v) {
                    return v && v.provider === 'reference_audio' && v.audio_url;
                });
                voiceLibraryVoices.sort(function (a, b) { return (a.sort_order || 0) - (b.sort_order || 0); });
                voiceLibraryLoaded = true;
                renderVoiceLibraryList();
            } catch (error) {
                listEl.innerHTML = '';
                const failTip = document.createElement('div');
                failTip.className = 'voice-lib-empty';
                failTip.textContent = window.t ? window.t('error_voice_library_load_failed') : '音色库加载失败';
                listEl.appendChild(failTip);
            } finally {
                voiceLibraryLoading = false;
            }
        }

        function renderVoiceLibraryList() {
            if (!voiceLibraryLoaded) return;
            const listEl = document.getElementById('voice-library-list');
            stopVoiceLibraryPreview();
            const keyword = (document.getElementById('voice-library-search').value || '').trim().toLowerCase();
            const gender = document.getElementById('voice-library-gender').value || '';
            const filtered = voiceLibraryVoices.filter(function (v) {
                if (gender && (v.gender || '') !== gender) return false;
                if (keyword) {
                    const haystack = ((v.name || '') + ' ' + (v.style || '')).toLowerCase();
                    if (haystack.indexOf(keyword) === -1) return false;
                }
                return true;
            });
            listEl.innerHTML = '';
            if (!filtered.length) {
                const empty = document.createElement('div');
                empty.className = 'voice-lib-empty';
                empty.textContent = window.t ? window.t('voice_library_empty') : '没有匹配的音色';
                listEl.appendChild(empty);
                return;
            }
            filtered.forEach(function (voice) {
                listEl.appendChild(buildVoiceLibraryItem(voice));
            });
        }

        function buildVoiceLibraryItem(voice) {
            const t = window.t ? window.t : function (k) { return k; };
            const item = document.createElement('div');
            item.className = 'voice-lib-item';

            const info = document.createElement('div');
            info.className = 'voice-lib-info';
            const title = document.createElement('div');
            title.className = 'voice-lib-title';
            const nameSpan = document.createElement('span');
            nameSpan.className = 'voice-lib-name';
            nameSpan.textContent = voice.name || '';
            title.appendChild(nameSpan);
            if (voice.style) {
                const styleBadge = document.createElement('span');
                styleBadge.className = 'voice-lib-style';
                styleBadge.textContent = voice.style;
                title.appendChild(styleBadge);
            }
            info.appendChild(title);
            if (voice.description) {
                const desc = document.createElement('div');
                desc.className = 'voice-lib-desc';
                desc.textContent = voice.description;
                desc.title = voice.description;
                info.appendChild(desc);
            }

            const actions = document.createElement('div');
            actions.className = 'voice-lib-actions';

            const previewBtn = document.createElement('button');
            previewBtn.type = 'button';
            previewBtn.className = 'btn btn-secondary btn-sm';
            previewBtn.textContent = t('voice_library_preview');
            previewBtn.onclick = function () { toggleVoiceLibraryPreview(voice, previewBtn); };

            const selectBtn = document.createElement('button');
            selectBtn.type = 'button';
            selectBtn.className = 'btn btn-primary btn-sm';
            selectBtn.textContent = t('voice_library_select');
            selectBtn.onclick = function () { selectVoiceLibraryPreset(voice, selectBtn); };

            actions.appendChild(previewBtn);
            actions.appendChild(selectBtn);

            item.appendChild(info);
            item.appendChild(actions);
            return item;
        }

        function stopVoiceLibraryPreview() {
            if (voiceLibraryPlayingAudio) {
                voiceLibraryPlayingAudio.pause();
                voiceLibraryPlayingAudio = null;
            }
            if (voiceLibraryPlayingBtn) {
                voiceLibraryPlayingBtn.textContent = window.t ? window.t('voice_library_preview') : '试听';
                voiceLibraryPlayingBtn = null;
            }
        }

        function toggleVoiceLibraryPreview(voice, btn) {
            const audioUrl = voice.audio_url || voice.sample_url || '';
            if (!audioUrl) return;
            const absUrl = /^https?:\/\//.test(audioUrl) ? audioUrl : window.location.origin + audioUrl;
            // 再次点击正在播放的同一试听 → 停止
            if (voiceLibraryPlayingBtn === btn && voiceLibraryPlayingAudio) {
                stopVoiceLibraryPreview();
                return;
            }
            stopVoiceLibraryPreview();
            const audio = new Audio(absUrl);
            voiceLibraryPlayingAudio = audio;
            voiceLibraryPlayingBtn = btn;
            btn.textContent = window.t ? window.t('voice_library_stop') : '停止';
            audio.addEventListener('ended', function () {
                if (voiceLibraryPlayingAudio === audio) stopVoiceLibraryPreview();
            });
            audio.play().catch(function () {
                stopVoiceLibraryPreview();
            });
        }

        async function selectVoiceLibraryPreset(voice, btn) {
            const t = window.t ? window.t : function (k) { return k; };
            btn.disabled = true;
            const originalText = btn.textContent;
            btn.textContent = t('voice_library_selecting');
            try {
                const response = await fetch('/api/script-writer/characters/preset-voice', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        voice_id: voice.id,
                        world_id: parseInt(WORLD_ID)
                    })
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) {
                    return;
                }
                if (!data.success) {
                    throw new Error(data.error || 'select failed');
                }
                // 与「上传音频」同一入口契约：回填 readonly 输入框 + 刷新预览，由用户点「保存」落库
                document.getElementById('char-default-voice').value = data.url;
                showCharacterDefaultVoicePreview(data.url);
                // 音色描述自动填入（后端按预置音色 style/gender 确定性推导，无需 LLM 识别）；
                // 选中的音频即声音事实，指纹随之刷新，用户仍可手动修改
                if (data.voice_desc) {
                    document.getElementById('char-voice-desc').value = data.voice_desc;
                }
                updateVoiceDescButtonState();
                closeCharacterVoiceLibrary();
                showSuccess(t('success_preset_voice_applied'));
            } catch (error) {
                const prefix = t('error_voice_library_apply_failed');
                showError(error && error.message ? prefix + ': ' + error.message : prefix);
            } finally {
                btn.disabled = false;
                btn.textContent = originalText;
            }
        }

        // 按角色人设自动生成声学音色描述（character.voice_desc）。
        // 只回填输入框，随角色卡保存链路持久化；用户可手改。
        async function generateCharacterVoiceDesc() {
            if (!currentEditFile || currentEditFile.fileType !== 'characters') {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_open_character_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_d6f7f48b03e7") : "请先打开一个角色进行编辑"));
                return;
            }
            const voiceUrl = document.getElementById('char-default-voice').value.trim();
            if (!voiceUrl) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_voice_desc_need_audio') : (typeof window !== 'undefined' && window.t ? window.t("legacy_fca9ea89da1f") : "请先生成或上传参考音频"));
                return;
            }
            const characterName = document.getElementById('char-name').value.trim();
            if (!characterName) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_character_name_required') : (typeof window !== 'undefined' && window.t ? window.t("legacy_fce51865cefd") : "角色名称不能为空"));
                return;
            }
            const btn = document.getElementById('generate-voice-desc-btn');
            const originalText = btn.textContent;
            btn.disabled = true;
            btn.textContent = '生成中...';
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_generating_voice_desc') : '正在生成音色描述...');
                const modelSelector = document.getElementById('model-selector');
                const selectedModelOption = modelSelector?.options[modelSelector.selectedIndex];
                const response = await fetch('/api/script-writer/characters/voice-desc', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: parseInt(WORLD_ID),
                        character_name: characterName,
                        character_data: JSON.parse(collectCharacterData()),
                        model: modelSelector?.value || '',
                        model_id: selectedModelOption?.dataset?.modelId ? parseInt(selectedModelOption.dataset.modelId) : null,
                        vendor_id: selectedModelOption?.dataset?.vendorId ? parseInt(selectedModelOption.dataset.vendorId) : null
                    })
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) {
                    return;
                }
                if (!data.success) {
                    throw new Error(data.error || '生成失败');
                }
                document.getElementById('char-voice-desc').value = data.voice_desc || '';
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_voice_desc_generated') : '音色描述已生成，可手动修改后保存');
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_voice_desc_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_3854b238f74a") : "生成音色描述失败: ") + error.message));
            } finally {
                btn.textContent = originalText;
                updateVoiceDescButtonState();
            }
        }

        function triggerCharacterVoiceUpload() {
            const fileInput = document.getElementById('char-voice-file');
            fileInput.click();
        }

        async function handleCharacterVoiceUpload(event) {
            const file = event.target.files[0];
            if (!file) return;

            const allowedExtensions = ['.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac', '.wma'];
            const fileExtension = file.name.substring(file.name.lastIndexOf('.')).toLowerCase();
            if (!allowedExtensions.includes(fileExtension)) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_audio_file') : (typeof window !== 'undefined' && window.t ? window.t("legacy_206cb4361fbe") : "请选择支持的音频格式文件"));
                event.target.value = '';
                return;
            }

            // 统一读后端下发的生效值（不写死 20MB）
            const maxSize = uploadAudioLimitMb * 1024 * 1024;
            if (file.size > maxSize) {
                showError(typeof window !== 'undefined' && window.t ? window.t("legacy_21ef041eecd6", { value0: uploadAudioLimitMb }) : `音频大小不能超过${uploadAudioLimitMb}MB`);
                event.target.value = '';
                return;
            }

            showInfo('正在上传音频...');

            const formData = new FormData();
            formData.append('file', file);
            formData.append('user_id', USER_ID);
            formData.append('world_id', WORLD_ID);
            formData.append('auth_token', AUTH_TOKEN);

            try {
                const response = await fetch('/api/upload-character-audio', {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: formData
                });

                const data = await response.json();
                if (data.success) {
                    document.getElementById('char-default-voice').value = data.url;
                    showCharacterDefaultVoicePreview(data.url);
                    updateVoiceDescButtonState();
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_audio_uploaded') : '音频上传成功');
                } else {
                    showError(uploadErrorText(data.error));
                }
            } catch (error) {
                showError(uploadErrorText(error.message));
            }

            event.target.value = '';
        }

        async function generateCharacterReferenceAudio() {
            if (!currentEditFile || currentEditFile.fileType !== 'characters') {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_open_character_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_d6f7f48b03e7") : "请先打开一个角色进行编辑"));
                return;
            }
            const characterName = document.getElementById('char-name').value.trim();
            if (!characterName) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_character_name_required') : (typeof window !== 'undefined' && window.t ? window.t("legacy_fce51865cefd") : "角色名称不能为空"));
                return;
            }
            const btn = document.getElementById('generate-character-voice-btn');
            const originalText = btn.textContent;
            btn.disabled = true;
            btn.textContent = '生成中...';
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_generating_audio') : '正在生成角色参考音频...');
                // 获取当前选择的 LLM 模型信息
                const modelSelector = document.getElementById('model-selector');
                const selectedModelOption = modelSelector?.options[modelSelector.selectedIndex];
                const response = await fetch('/api/script-writer/characters/reference-audio', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: parseInt(WORLD_ID),
                        character_name: characterName,
                        character_data: JSON.parse(collectCharacterData()),
                        model: modelSelector?.value || '',
                        model_id: selectedModelOption?.dataset?.modelId ? parseInt(selectedModelOption.dataset.modelId) : null,
                        vendor_id: selectedModelOption?.dataset?.vendorId ? parseInt(selectedModelOption.dataset.vendorId) : null
                    })
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) {
                    return;
                }
                if (!data.success) {
                    throw new Error(data.error || '生成失败');
                }
                document.getElementById('char-default-voice').value = data.default_voice || data.result_url || '';
                showCharacterDefaultVoicePreview(data.default_voice || data.result_url || '');
                // 音频重新生成 → 音色指纹同步刷新（同一次音色分析的产物）
                if (data.voice_desc) {
                    document.getElementById('char-voice-desc').value = data.voice_desc;
                }
                updateVoiceDescButtonState();
                await saveEditedFile();
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_audio_generated') : '角色参考音频生成成功');
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_audio_generated') : '角色参考音频已生成');
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_generate_audio_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_3acde55c45ce") : "生成参考音频失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_audio_failed') : '生成参考音频失败');
            } finally {
                btn.disabled = false;
                btn.textContent = originalText;
            }
        }

        // 场景编辑器打开时的 reference_images 原始快照（每次 showLocationEditor 重置）。
        // collectLocationData 以它为底写回：删掉的格子按 url 去掉，落在对面半圈
        // 时再去掉全部对面图（scene_plate_t2i，不限画幅）。留下的格子保留原始
        // 条目完整字段，不降级成简化对象。
        let locationEditorOriginalRefImages = [];

        async function showLocationEditor(fileName, data) {
            document.getElementById('edit-modal-title').textContent = `✏️ 编辑场景 - ${fileName}`;
            document.getElementById('location-edit-form').style.display = 'block';
            document.getElementById('loc-name').value = data.name || '';
            document.getElementById('loc-description').value = data.description || '';
            document.getElementById('loc-image').value = data.reference_image || '';

            const parentSelect = document.getElementById('loc-parent');
            const selectedParent = resolveParentName(data, cachedLocationJsonList);
            await loadTopLevelParentOptions(parentSelect, {
                excludeName: data.name || '',
                selectedParentName: selectedParent,
            });

            // 如果有图片，显示预览
            if (data.reference_image) {
                showImagePreview('loc-image', data.reference_image);
            } else {
                removeImagePreview('loc-image');
            }

            // 填充多角度参考图
            const multiImageList = document.getElementById('loc-multi-image-list');
            multiImageList.innerHTML = '';
            // 打开编辑器时的原始 reference_images 快照（含桶图条目完整字段）。
            // 保存时以它为底做删除写回：见 web/js/location_ref_images.js 与
            // docs/storyboard/scene_plate_angle_cache.md §0.10。
            locationEditorOriginalRefImages = Array.isArray(data.reference_images)
                ? JSON.parse(JSON.stringify(data.reference_images))
                : [];
            if (data.reference_images && Array.isArray(data.reference_images)) {
                data.reference_images.forEach(img => {
                    addLocMultiImageItem(multiImageList, img.label || img.angle || '正面', img.url, img.angle || 'front', img.id, img);
                });
            }

            // 如果切换到的场景不是正在生成的场景，清除生成状态
            const statusSpan = document.getElementById('generate-multi-angle-status');
            const btn = document.getElementById('generate-loc-multi-angle-btn');
            if (generatingLocationName && generatingLocationName !== data.name) {
                if (statusSpan) statusSpan.textContent = '';
                if (btn) {
                    btn.disabled = false;
                    btn.classList.remove('disabled');
                }
            }

            // 「3D 空间」入口（location_3d_space_design.md §5.2）：仅创建者可改
            setupLocationWorldEntry('loc', data, fileName, { readonly: false });
        }

        // 触发场景多角度图片上传
        function triggerLocMultiImageUpload() {
            const fileInput = document.getElementById('loc-multi-image-file');
            fileInput.click();
        }

        // 处理场景多角度图片上传
        async function handleLocMultiImageUpload(event) {
            const file = event.target.files[0];
            if (!file) return;

            // 验证文件类型
            if (!file.type.startsWith('image/')) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_file') : (typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"));
                event.target.value = '';
                return;
            }

            // 验证文件大小（上限来自 server-config 动态配置）
            if (!checkImageFileSize(file)) {
                event.target.value = '';
                return;
            }

            const angleSelect = document.getElementById('loc-multi-image-angle');
            const labelInput = document.getElementById('loc-multi-image-label');
            const list = document.getElementById('loc-multi-image-list');
            const angle = angleSelect.value;
            const label = labelInput.value.trim() || angleSelect.options[angleSelect.selectedIndex].text;

            showInfo('正在上传图片...');

            const formData = new FormData();
            formData.append('file', file);
            formData.append('user_id', USER_ID);
            formData.append('world_id', WORLD_ID);
            formData.append('item_type', 2); // 2=location
            formData.append('auth_token', AUTH_TOKEN);

            try {
                const response = await fetch('/api/upload-image', {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: formData
                });

                const data = await response.json();
                if (data.success) {
                    addLocMultiImageItem(list, label, data.url, angle, undefined);
                    labelInput.value = '';
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_image_uploaded') : '图片上传成功');
                } else {
                    showError(uploadErrorText(data.error));
                }
            } catch (error) {
                showError(uploadErrorText(error.message));
            }

            event.target.value = '';
        }

        function addLocMultiImageItem(container, label, url, angle, imgId, rawEntry) {
            const wrapper = document.createElement('div');
            wrapper.dataset.multiLocImage = '';
            wrapper.dataset.id = imgId || '';
            wrapper.dataset.label = label;
            wrapper.dataset.angle = angle;
            wrapper.dataset.url = url;
            // 该格子对应的原始条目（新上传/资产库选入为空）。保存写回时用 raw
            // 恢复桶图条目完整字段，并识别被删角度；dataset.angle 对桶图是编辑器
            // 补的 front，不能参与角度判定（见 location_ref_images.js）。
            wrapper.dataset.raw = rawEntry && typeof rawEntry === 'object' ? JSON.stringify(rawEntry) : '';
            wrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
            wrapper.innerHTML = `
                <img src="${escapeHtml(url)}" style="width:100%;height:100%;object-fit:cover;" onerror="this.style.display='none'" />
                <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
                <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除" data-i18n-title="title_delete">&times;</button>
            `;
            wrapper.querySelector('button').addEventListener('click', () => wrapper.remove());
            container.appendChild(wrapper);
        }

        // 从共享资产库选择图片，作为场景多角度参考图加入列表（与 handleLocMultiImageUpload 成功分支同口径：
        // 标签为空时回退到当前角度中文文案，加入后清空标签输入）。
        function pickLocMultiImageFromAssetLibrary() {
            if (!window.AssetLibrary) return;
            window.AssetLibrary.openModal({
                title: '从资产库选择图片',
                onPick: function (asset) {
                    if (!asset || !asset.file_url) return;
                    const angleSelect = document.getElementById('loc-multi-image-angle');
                    const labelInput = document.getElementById('loc-multi-image-label');
                    const list = document.getElementById('loc-multi-image-list');
                    if (!angleSelect || !labelInput || !list) return;
                    const angle = angleSelect.value;
                    const label = labelInput.value.trim() || angleSelect.options[angleSelect.selectedIndex].text;
                    addLocMultiImageItem(list, label, asset.file_url, angle, undefined);
                    labelInput.value = '';
                }
            });
        }
        window.pickLocMultiImageFromAssetLibrary = pickLocMultiImageFromAssetLibrary;

        function showPropEditor(fileName, data) {
            document.getElementById('edit-modal-title').textContent = `✏️ 编辑道具 - ${fileName}`;
            document.getElementById('prop-edit-form').style.display = 'block';
            document.getElementById('prop-name').value = data.name || '';
            document.getElementById('prop-type').value = data.type || '';
            document.getElementById('prop-description').value = data.description || '';
            document.getElementById('prop-image').value = data.reference_image || '';
            
            // 如果有图片，显示预览
            if (data.reference_image) {
                showImagePreview('prop-image', data.reference_image);
            } else {
                removeImagePreview('prop-image');
            }
        }

        function showScriptEditor(fileName, data) {
            const epLabel = data.episode_number ? `第${data.episode_number}集：` : '';
            document.getElementById('edit-modal-title').textContent = `✏️ 编辑剧本 - ${epLabel}${data.title || fileName}`;
            document.getElementById('script-edit-form').style.display = 'block';
            document.getElementById('script-title').value = data.title || '';
            document.getElementById('script-episode').value = data.episode_number || '';
            document.getElementById('script-content').value = data.content || '';
            document.getElementById('script-created').value = data.create_time || '';
            document.getElementById('script-updated').value = data.update_time || '';
        }

        function showTextEditor(fileName, content) {
            document.getElementById('edit-modal-title').textContent = `✏️ 编辑 ${fileName}`;
            document.getElementById('text-edit-form').style.display = 'block';
            document.getElementById('edit-modal-content').value = content;
        }

        function closeEditModal() {
            document.getElementById('edit-modal').classList.remove('show');
            currentEditFile = { fileType: '', fileName: '' };
            editModalSectionFocus = null;
        }

        // 多图预览全局状态
        let previewImages = [];  // 当前预览的多图列表
        let previewImageIndex = 0;  // 当前显示的图片索引
        let previewImageFileType = '';  // 当前预览的文件类型
        let previewImageFileName = '';  // 当前预览的文件名
        let previewMainImage = '';  // 预览弹窗中场景的主图
        let previewDescription = '';  // 预览弹窗中场景的描述
        let previewLocationName = '';  // 预览弹窗中场景的名称

        function selectPreviewImage(index) {
            previewImageIndex = index;
            document.getElementById('preview-image').src = previewImages[index].url;
            renderImageThumbnails();
        }

        function renderImageThumbnails() {
            const container = document.getElementById('image-preview-thumbnails');
            container.innerHTML = '';
            previewImages.forEach((img, idx) => {
                const item = document.createElement('div');
                item.className = 'thumbnail-item' + (idx === previewImageIndex ? ' active' : '');
                item.dataset.index = idx;
                item.onclick = () => selectPreviewImage(idx);

                // 非主图且是场景类型，显示单独生成按钮
                const showGenerateBtn = idx > 0 && previewImageFileType === 'locations';

                item.innerHTML = `
                    <img src="${escapeHtml(img.url)}" alt="${escapeHtml(img.label || '')}">
                    <div class="thumbnail-label">${escapeHtml(img.label || '')}</div>
                    ${showGenerateBtn ? `<button class="thumbnail-generate-btn" data-index="${idx}" onclick="event.stopPropagation(); regeneratePreviewSingleAngle(${idx})">${window.t ? window.t('btn_generate') : '生成'}</button>` : ''}
                `;
                container.appendChild(item);
            });

            // 显示/隐藏生成多角度按钮区域
            const generateSection = document.getElementById('preview-generate-section');
            if (previewImageFileType === 'locations' && previewMainImage) {
                generateSection.style.display = 'block';
                // 根据 runninghub 配置状态更新预览按钮
                checkRunningHubForMultiAngle();
            } else {
                generateSection.style.display = 'none';
            }

            // 显示/隐藏「重新生成形象图 / 历史形象图 / 资产库」区域（角色完整功能；道具仅资产库按钮）
            const regenerateSection = document.getElementById('preview-regenerate-section');
            if (regenerateSection) {
                const isCharacter = previewImageFileType === 'characters';
                const isProp = previewImageFileType === 'props';
                regenerateSection.style.display = (isCharacter || isProp) ? 'block' : 'none';
                ['preview-regenerate-image-btn', 'preview-image-history-btn', 'preview-regenerate-status'].forEach(id => {
                    const el = document.getElementById(id);
                    if (el) el.style.display = isCharacter ? '' : 'none';
                });
            }

            // 显示/隐藏「设为当前形象图」恢复区（仅角色历史视图；恢复的是当前选中大图）
            const restoreSection = document.getElementById('preview-restore-section');
            if (restoreSection) {
                restoreSection.style.display = previewViewingHistory && previewImageFileType === 'characters' ? 'block' : 'none';
            }
        }

        async function previewItemImage(fileType, fileName) {
            try {
                const apiMap = {
                    'characters': '/api/characters-files',
                    'locations': '/api/locations-files',
                    'props': '/api/props-files'
                };

                const response = await fetch(`${apiMap[fileType]}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();

                if (checkTokenExpired(data, response)) {
                    return;
                }

                if (data.success) {
                    let jsonData = data.character?.json_data || data.location?.json_data || data.prop?.json_data || {};

                    if (!jsonData || Object.keys(jsonData).length === 0) {
                        const content = data.character?.content || data.location?.content || data.prop?.content || '';
                        try {
                            if (content.trim()) {
                                jsonData = JSON.parse(content);
                            } else {
                                jsonData = {};
                            }
                        } catch (e) {
                            showError(typeof window !== 'undefined' && window.t ? window.t('error_parse_file_data') : (typeof window !== 'undefined' && window.t ? window.t("legacy_3dd13b9629f6") : "无法解析文件数据"));
                            return;
                        }
                    }

                    // 收集所有图片
                    previewImages = [];
                    previewImageFileType = fileType;
                    previewImageFileName = fileName;

                    // 存储场景信息（用于生成多角度图）
                    if (fileType === 'locations') {
                        previewMainImage = jsonData.reference_image || '';
                        previewDescription = jsonData.description || '';
                        previewLocationName = fileName;
                    } else {
                        previewMainImage = '';
                        previewDescription = '';
                        previewLocationName = '';
                    }

                    // 主图
                    if (jsonData.reference_image && jsonData.reference_image.trim() !== '') {
                        previewImages.push({ url: jsonData.reference_image, label: '主图' });
                    }

                    // 多角度/多服装参考图（场景和角色）
                    if (fileType === 'locations' && jsonData.reference_images && Array.isArray(jsonData.reference_images)) {
                        jsonData.reference_images.forEach(img => {
                            if (img.url && img.url.trim() !== '') {
                                previewImages.push({
                                    url: img.url,
                                    label: img.label || img.angle || '角度图'
                                });
                            }
                        });
                    } else if (fileType === 'characters' && jsonData.reference_images && Array.isArray(jsonData.reference_images)) {
                        jsonData.reference_images.forEach((img, idx) => {
                            if (img.url && img.url.trim() !== '') {
                                previewImages.push({
                                    url: img.url,
                                    label: img.label || `服装${idx + 1}`
                                });
                            }
                        });
                    }

                    if (previewImages.length === 0) {
                        showInfo('该项目暂无参考图');
                        return;
                    }

                    // 显示图片预览弹窗
                    const typeNames = {
                        'characters': '角色',
                        'locations': '场景',
                        'props': '道具'
                    };
                    previewImageIndex = 0;
                    resetPreviewHistoryViewState();
                    document.getElementById('image-preview-title').textContent = `${typeNames[fileType]}参考图 - ${fileName}`;
                    document.getElementById('preview-image').src = previewImages[0].url;

                    // 渲染缩略图网格
                    renderImageThumbnails();

                    document.getElementById('image-preview-modal').classList.add('show');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_fetch_data_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_e30ede49e2b2") : "获取数据失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_preview_image_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_bb09ec1fdbef") : "预览图片失败: ") + error.message));
            }
        }

        function closeImagePreviewModal() {
            document.getElementById('image-preview-modal').classList.remove('show');
            // 关闭弹窗时退出历史视图并还原标题，避免下次打开残留
            if (previewViewingHistory) {
                previewViewingHistory = false;
                previewCurrentImages = [];
                const titleEl = document.getElementById('image-preview-title');
                if (titleEl?.dataset.originTitle) {
                    titleEl.textContent = titleEl.dataset.originTitle;
                    delete titleEl.dataset.originTitle;
                }
                resetPreviewHistoryViewState();
            }
        }

        // ===== 暂存区资产图片「生成中」标识（内存级瞬态状态，任务终态后清除） =====
        // key 形如 `${fileType}||${name}`；来源：重新生成按钮（精确）与 SSE tool_call 生图工具（弱推断）
        const imageGeneratingKeys = new Set();
        const IMAGE_GENERATING_TOOL_NAMES = new Set([
            'generate_text_to_image',
            'generate_4grid_images',
            'generate_4grid_character_images',
            'generate_character_variant_image',
            'generate_9grid_location_images',
            'generate_4grid_location_images_i2i',
            'edit_image',
        ]);

        // 图片预览按钮的默认图标（生成中会被 loading 圈替换，恢复时写回）
        const IMAGE_PREVIEW_ICON_SVG = `
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
                <circle cx="8.5" cy="8.5" r="1.5"/>
                <polyline points="21 15 16 10 5 21"/>
            </svg>
        `;

        function assetGeneratingKey(fileType, name) {
            return `${fileType}||${name || ''}`;
        }

        function markAssetImageGenerating(fileType, name) {
            imageGeneratingKeys.add(assetGeneratingKey(fileType, name));
            applyImageGeneratingBadges();
        }

        // AI 在本次任务中调用了生图工具：将当前 tab 下「还没有参考图」的资产标记为生成中
        //（典型场景：角色形象设计师扫描缺图资产批量补图；任务结束统一清除，误标无副作用）
        function markGeneratingOnImageTools(toolNames) {
            if (!Array.isArray(toolNames)) return;
            const hasImageTool = toolNames.some(name => IMAGE_GENERATING_TOOL_NAMES.has(name));
            if (!hasImageTool) return;
            if (!['characters', 'locations', 'props'].includes(currentFileType)) return;
            const items = document.querySelectorAll('#file-items-container .file-item');
            let changed = false;
            items.forEach(item => {
                const nameEl = item.querySelector('.file-name');
                const previewBtn = item.querySelector('.image-preview-btn');
                if (!nameEl || !previewBtn) return;
                if (previewBtn.classList.contains('has-image')) return; // 已有图：本次大概率不在补图范围
                imageGeneratingKeys.add(assetGeneratingKey(currentFileType, nameEl.textContent.trim()));
                changed = true;
            });
            if (changed) applyImageGeneratingBadges();
        }

        function clearAllImageGenerating() {
            if (imageGeneratingKeys.size === 0) return;
            imageGeneratingKeys.clear();
            applyImageGeneratingBadges();
        }

        // 列表渲染后调用：生成中的条目把图片预览按钮的图标替换为 loading 圈（不加文字，避免挤占名称宽度）
        function applyImageGeneratingBadges() {
            const items = document.querySelectorAll('#file-items-container .file-item');
            items.forEach(item => {
                const nameEl = item.querySelector('.file-name');
                const previewBtn = item.querySelector('.image-preview-btn');
                if (!nameEl || !previewBtn) return;
                const type = item.dataset.fileType || currentFileType;
                const generating = imageGeneratingKeys.has(assetGeneratingKey(type, nameEl.textContent.trim()));
                item.classList.toggle('image-generating', generating);
                if (generating) {
                    if (!previewBtn.querySelector('.image-generating-spinner')) {
                        previewBtn.innerHTML = '<span class="image-generating-spinner"></span>';
                        previewBtn.classList.add('is-generating');
                        previewBtn.title = window.t ? window.t('image_generating_badge') : '图片生成中';
                    }
                } else if (previewBtn.querySelector('.image-generating-spinner')) {
                    previewBtn.innerHTML = IMAGE_PREVIEW_ICON_SVG;
                    previewBtn.classList.remove('is-generating');
                    previewBtn.title = '预览图片';
                }
            });
        }

        // ===== 重新生成角色形象图（预览弹窗 / 编辑弹窗共用） =====
        function buildCharacterImageRegenerationPrompt(characterName) {
            return `请为角色「${characterName}」重新生成角色形象参考图：` +
                `先读取该角色的现有设定（外貌、身份、性格）与世界设定中的画面风格（visual_style），` +
                `然后调用角色形象设计师重新生成该角色的 reference_image 主形象图——` +
                `保持角色核心外貌特征一致（可优化画质与画风贴合度），风格必须与世界画面风格统一，` +
                `生成完成后把新图写入角色 JSON 的 reference_image 字段并保存。` +
                `注意：本次无需重新生成参考音频，也不要改动角色其他设定字段。`;
        }

        function requestCharacterImageRegeneration(characterName) {
            if (!characterName) return;
            const prompt = buildCharacterImageRegenerationPrompt(characterName);
            // 发送给 AI；若 AI 正在吞吐，sendMessage 会自动将任务压入队列
            sendMessage(prompt, true);
            markAssetImageGenerating('characters', characterName);
            showInfo(typeof window !== 'undefined' && window.t ? window.t('regenerate_image_dispatched') : '已发送重新生成请求，AI 将更新该角色的形象图');
        }

        function regenerateCharacterImageFromPreview() {
            if (previewImageFileType !== 'characters' || !previewImageFileName) return;
            const characterName = previewImageFileName;
            closeImagePreviewModal();
            requestCharacterImageRegeneration(characterName);
        }

        function regenerateCharacterImageFromEditor() {
            if (currentEditFile.fileType !== 'characters' || !currentEditFile.fileName) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_open_character_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_d6f7f48b03e7") : "请先打开一个角色进行编辑"));
                return;
            }
            const characterName = document.getElementById('char-name').value.trim() || currentEditFile.fileName;
            closeEditModal();
            requestCharacterImageRegeneration(characterName);
        }

        // ===== 角色形象图历史（后端在替换/删除 reference_image 时自动归档到 image_history） =====
        // 预览弹框内切换「当前形象图 ↔ 历史形象图」视图
        let previewViewingHistory = false;
        let previewCurrentImages = [];

        function resetPreviewHistoryViewState() {
            previewViewingHistory = false;
            previewCurrentImages = [];
            resetRestoreStatus();
            const historyBtn = document.getElementById('preview-image-history-btn');
            if (historyBtn) {
                const label = historyBtn.querySelector('span:last-child');
                if (label) label.textContent = window.t ? window.t('view_image_history') : '历史形象图';
                historyBtn.title = window.t ? window.t('title_image_history') : '查看历史形象图';
            }
        }

        // 「设为当前形象图」状态文案复位：上次恢复操作的「正在恢复…」若残留
        // （如请求期间关闭弹窗），再次进入历史视图会吓到用户——每次进出历史
        // 视图都重置回默认引导提示，并解除按钮禁用态。
        function resetRestoreStatus() {
            const statusEl = document.getElementById('preview-restore-status');
            if (statusEl) {
                statusEl.textContent = window.t
                    ? window.t('restore_history_image_hint')
                    : '在下方缩略图中选择后，当前大图将被恢复为角色形象图';
            }
            const restoreBtn = document.getElementById('preview-restore-image-btn');
            if (restoreBtn) restoreBtn.disabled = false;
        }

        function enterPreviewHistoryView(historyUrls) {
            previewCurrentImages = previewImages.slice();
            previewViewingHistory = true;
            resetRestoreStatus();
            previewImages = historyUrls.map((url, idx) => ({ url, label: idx === 0 ? '最近归档' : `历史 ${idx + 1}` }));
            previewImageIndex = 0;
            document.getElementById('preview-image').src = previewImages[0].url;
            renderImageThumbnails();
            const historyBtn = document.getElementById('preview-image-history-btn');
            if (historyBtn) {
                const label = historyBtn.querySelector('span:last-child');
                if (label) label.textContent = window.t ? window.t('back_to_current_image') : '返回当前形象图';
                historyBtn.title = window.t ? window.t('back_to_current_image') : '返回当前形象图';
            }
        }

        function exitPreviewHistoryView() {
            previewViewingHistory = false;
            previewImages = previewCurrentImages.length ? previewCurrentImages : previewImages;
            previewCurrentImages = [];
            previewImageIndex = 0;
            document.getElementById('preview-image').src = previewImages[0]?.url || '';
            // 恢复原标题（进入历史视图前记录在 dataset.originTitle）
            const titleEl = document.getElementById('image-preview-title');
            if (titleEl?.dataset.originTitle) {
                titleEl.textContent = titleEl.dataset.originTitle;
                delete titleEl.dataset.originTitle;
            }
            renderImageThumbnails();
            resetPreviewHistoryViewState();
        }

        async function viewCharacterImageHistory() {
            if (previewImageFileType !== 'characters' || !previewImageFileName) return;
            // 历史视图下再点按钮：返回当前形象图
            if (previewViewingHistory) {
                exitPreviewHistoryView();
                return;
            }
            try {
                const response = await fetch(`/api/characters-files/${encodeURIComponent(previewImageFileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                if (checkTokenExpired(data, response)) return;
                if (!data.success) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_fetch_data_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_e30ede49e2b2") : "获取数据失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    return;
                }
                let jsonData = data.character?.json_data || {};
                if (!jsonData || Object.keys(jsonData).length === 0) {
                    const content = data.character?.content || '';
                    try {
                        jsonData = content.trim() ? JSON.parse(content) : {};
                    } catch (e) {
                        jsonData = {};
                    }
                }
                const history = Array.isArray(jsonData.image_history) ? jsonData.image_history : [];
                const urls = history.filter(u => typeof u === 'string' && u.trim() !== '');
                if (urls.length === 0) {
                    showInfo(typeof window !== 'undefined' && window.t ? window.t('image_history_empty') : '该角色暂无历史形象图（替换形象图后会自动归档到历史）');
                    return;
                }
                const typeTitle = document.getElementById('image-preview-title');
                typeTitle.dataset.originTitle = typeTitle.textContent;
                typeTitle.textContent = `👤 ${window.t ? window.t('image_history_title') : '历史形象图'} - ${previewImageFileName}`;
                enterPreviewHistoryView(urls);
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_preview_image_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_bb09ec1fdbef") : "预览图片失败: ") + error.message));
            }
        }

        // 将历史视图中当前选中的形象图恢复为角色主形象图（reference_image）。
        // 复用角色保存接口：后端归档逻辑自动完成双向整理——旧主图进历史、被恢复图从历史移出。
        async function restoreCharacterImageFromHistory() {
            if (previewImageFileType !== 'characters' || !previewImageFileName || !previewViewingHistory) return;
            const url = previewImages[previewImageIndex]?.url;
            if (!url) return;
            const btn = document.getElementById('preview-restore-image-btn');
            const statusEl = document.getElementById('preview-restore-status');
            const originalHint = statusEl ? statusEl.textContent : '';
            if (btn) btn.disabled = true;
            try {
                if (statusEl) statusEl.textContent = window.t ? window.t('restoring_history_image') : '正在恢复…';
                // 读取角色完整 JSON
                const resp = await fetch(`/api/characters-files/${encodeURIComponent(previewImageFileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await resp.json();
                if (checkTokenExpired(data, resp)) return;
                if (!data.success) {
                    throw new Error(data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : '未知错误'));
                }
                let jsonData = data.character?.json_data || {};
                if (!jsonData || Object.keys(jsonData).length === 0) {
                    const content = data.character?.content || '';
                    jsonData = content.trim() ? JSON.parse(content) : {};
                }
                if ((jsonData.reference_image || '') === url) {
                    showInfo(typeof window !== 'undefined' && window.t ? window.t('restore_image_already_current') : '该图已是当前形象图');
                    return;
                }
                jsonData.reference_image = url;
                const saveResp = await fetch(`/api/characters-files/${encodeURIComponent(previewImageFileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({
                        content: JSON.stringify(jsonData),
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        auth_token: AUTH_TOKEN
                    })
                });
                const saveData = await saveResp.json();
                if (checkTokenExpired(saveData, saveResp)) return;
                if (!saveResp.ok || !saveData.success) {
                    throw new Error(saveData.error || saveData.message || `HTTP ${saveResp.status}`);
                }
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('restore_image_success') : '已恢复为当前形象图');
                closeImagePreviewModal();
                loadFiles('characters');
                notifyAgentAssetUpdated(`系统通知：角色卡 "${previewImageFileName}" 的形象图已被用户从历史形象图恢复，请重新读取最新内容。`);
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('restore_image_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_02c27c783d91") : "恢复失败: ") + error.message));
                if (statusEl) statusEl.textContent = originalHint;
            } finally {
                if (btn) btn.disabled = false;
            }
        }

        // 将当前预览大图加入资产库；切换缩略图后始终使用当前选中的图片。
        function addPreviewImageToAssetLibrary() {
            const currentImage = previewImages[previewImageIndex];
            if (!currentImage || !currentImage.url) {
                showError(typeof window !== 'undefined' && window.t ? window.t('add_preview_image_unavailable') : (typeof window !== 'undefined' && window.t ? window.t("legacy_e8ec2bbcb0b9") : "当前没有可加入资产库的图片"));
                return;
            }
            const sourceUrl = currentImage.url.trim();
            if (/^(data|blob):/i.test(sourceUrl)) {
                showError(typeof window !== 'undefined' && window.t ? window.t('add_preview_image_local_unsupported') : (typeof window !== 'undefined' && window.t ? window.t("legacy_c029917a169c") : "本地临时图片暂不支持加入资产库，请先上传或生成图片"));
                return;
            }
            if (!window.AssetLibrary || typeof window.AssetLibrary.promptAdd !== 'function') {
                showError(typeof window !== 'undefined' && window.t ? window.t('asset_library_unavailable') : (typeof window !== 'undefined' && window.t ? window.t("legacy_818c5873ee18") : "资产库功能暂不可用"));
                return;
            }
            const name = [previewImageFileName, currentImage.label].filter(Boolean).join('-').slice(0, 200);
            window.AssetLibrary.promptAdd({ sourceUrl, name });
        }
        window.addPreviewImageToAssetLibrary = addPreviewImageToAssetLibrary;

        // 从资产库选择图片并设为当前预览对象（角色/场景/道具）的主图（reference_image）。
        // 复用各自保存接口；主图统一存相对路径（AI/生图消费链对相对/绝对均认）。
        function pickPreviewImageFromAssetLibrary() {
            if (!window.AssetLibrary || !['characters', 'locations', 'props'].includes(previewImageFileType)) return;
            const title = previewImageFileType === 'locations'
                ? '从资产库选择场景主图'
                : (typeof window !== 'undefined' && window.t ? window.t('pick_image_from_asset_library_title') : '从资产库选择形象图');
            window.AssetLibrary.openModal({
                title,
                onPick: function (asset) {
                    if (asset && asset.file_url) applyAssetAsPreviewImage(asset.file_url);
                }
            });
        }

        async function applyAssetAsPreviewImage(url) {
            const fileType = previewImageFileType;
            const fileName = previewImageFileName;
            const saveTargets = {
                'characters': { apiBase: '/api/characters-files', entityKey: 'character', typeLabel: '角色卡', imageLabel: '形象图' },
                'locations': { apiBase: '/api/locations-files', entityKey: 'location', typeLabel: '场景', imageLabel: '主参考图' },
                'props': { apiBase: '/api/props-files', entityKey: 'prop', typeLabel: '道具', imageLabel: '形象图' }
            };
            const target = saveTargets[fileType];
            if (!target || !fileName) return;
            const { apiBase, entityKey, typeLabel, imageLabel } = target;
            try {
                const resp = await fetch(`${apiBase}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await resp.json();
                if (checkTokenExpired(data, resp)) return;
                if (!data.success) {
                    throw new Error(data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : '未知错误'));
                }
                let jsonData = data[entityKey]?.json_data || {};
                if (!jsonData || Object.keys(jsonData).length === 0) {
                    const content = data[entityKey]?.content || '';
                    jsonData = content.trim() ? JSON.parse(content) : {};
                }
                if ((jsonData.reference_image || '') === url) {
                    showInfo(typeof window !== 'undefined' && window.t ? window.t('restore_image_already_current') : '该图已是当前形象图');
                    return;
                }
                jsonData.reference_image = url;
                const saveResp = await fetch(`${apiBase}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({
                        content: JSON.stringify(jsonData),
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        auth_token: AUTH_TOKEN
                    })
                });
                const saveData = await saveResp.json();
                if (checkTokenExpired(saveData, saveResp)) return;
                if (!saveResp.ok || !saveData.success) {
                    throw new Error(saveData.error || saveData.message || `HTTP ${saveResp.status}`);
                }
                showSuccess(typeof window !== 'undefined' && window.t ? window.t('restore_image_success') : '已恢复为当前形象图');
                closeImagePreviewModal();
                loadFiles(fileType);
                notifyAgentAssetUpdated(`系统通知：${typeLabel} "${fileName}" 的${imageLabel}已被用户从资产库设置，请重新读取最新内容。`);
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('restore_image_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_91394c295ae6") : "设置形象图失败: ") + error.message));
            }
        }
        window.pickPreviewImageFromAssetLibrary = pickPreviewImageFromAssetLibrary;

        // 生成场景多角度图片（90°, 180°, 270°）
        // 多角度生图任务轮询状态
        let multiAnglePollInterval = null;
        let generatingLocationName = null;  // 当前正在生成的场景名称

        // 检测 runninghub 配置状态，禁用/启用生成多角度图按钮
        function checkRunningHubForMultiAngle() {
            if(window.TaskConfig && !window.TaskConfig.isLoaded()) {
                window.TaskConfig.onLoaded(() => checkRunningHubForMultiAngle());
                return;
            }

            const btn = document.getElementById('generate-loc-multi-angle-btn');
            const statusSpan = document.getElementById('generate-multi-angle-status');
            const previewBtn = document.getElementById('preview-generate-multi-angle-btn');
            const previewStatusSpan = document.getElementById('preview-generate-status');

            const isConfigured = window.TaskConfig && window.TaskConfig.isRunningHubConfigured();

            // 编辑表单按钮
            if (btn) {
                if (!isConfigured) {
                    btn.disabled = true;
                    btn.title = '该功能依赖runninghub接口，请配置密钥';
                    btn.classList.add('disabled');
                    if (statusSpan) {
                        statusSpan.textContent = '该功能依赖runninghub接口，请配置密钥';
                        statusSpan.style.color = '#ef4444';
                    }
                } else {
                    btn.disabled = false;
                    btn.title = '';
                    btn.classList.remove('disabled');
                    if (statusSpan) {
                        statusSpan.textContent = '';
                    }
                }
            }

            // 预览弹窗按钮
            if (previewBtn) {
                if (!isConfigured) {
                    previewBtn.disabled = true;
                    previewBtn.title = '该功能依赖runninghub接口，请配置密钥';
                    previewBtn.classList.add('disabled');
                    if (previewStatusSpan) {
                        previewStatusSpan.textContent = '该功能依赖runninghub接口，请配置密钥';
                        previewStatusSpan.style.color = '#ef4444';
                    }
                } else {
                    previewBtn.disabled = false;
                    previewBtn.title = '';
                    previewBtn.classList.remove('disabled');
                    if (previewStatusSpan) {
                        previewStatusSpan.textContent = '';
                    }
                }
            }
        }

        async function generateLocMultiAngleImages() {
            const btn = document.getElementById('generate-loc-multi-angle-btn');
            const statusSpan = document.getElementById('generate-multi-angle-status');

            // 获取当前场景的主图和描述
            const mainImage = document.getElementById('loc-image').value.trim();
            const locationDesc = document.getElementById('loc-description').value.trim();
            const locationName = document.getElementById('loc-name').value.trim();

            if (!mainImage) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_upload_main_image_first') : (typeof window !== 'undefined' && window.t ? window.t("legacy_50bcd897ff0a") : "请先上传主图"));
                return;
            }

            if (!locationDesc) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_fill_scene_desc') : (typeof window !== 'undefined' && window.t ? window.t("legacy_2aeb976c5e7d") : "请先填写场景描述"));
                return;
            }

            if (!locationName) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_fill_scene_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_013ed86be6d2") : "请先填写场景名称"));
                return;
            }

            // 检查是否已选择生图模型
            const textToImageModelSelect = document.getElementById('text-to-image-model-selector');
            if (!textToImageModelSelect || !textToImageModelSelect.value) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f9c37be70bfe") : "请先选择生图模型"));
                return;
            }

            // 定义要生成的角度
            const angles = ANGLES_CONFIG;

            // 记录当前正在生成的场景
            generatingLocationName = locationName;

            // 禁用按钮，显示状态
            btn.disabled = true;
            btn.classList.add('disabled');
            statusSpan.textContent = `[${locationName}] 正在提交多角度生图任务...`;

            try {
                // 1. 提交任务到后端队列
                const response = await fetch('/api/location-multi-angle-tasks', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        location_name: locationName,
                        main_image: mainImage,
                        description: locationDesc,
                        angles: angles,
                        model: textToImageModelSelect.value,
                        auth_token: AUTH_TOKEN
                    })
                });

                const result = await response.json();

                if (!result.success) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_task_failed', {error: result.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_aa7b122c8e0e") : "提交任务失败: ") + result.error));
                    statusSpan.textContent = `[${locationName}] 提交失败`;
                    btn.disabled = false;
                    btn.classList.remove('disabled');
                    generatingLocationName = null;
                    return;
                }

                const taskKey = result.task_key;
                statusSpan.textContent = `[${locationName}] 任务已提交，等待处理...`;
                showInfo(`[${locationName}] 多角度生图任务已提交，后台正在处理中`);

                // 2. 开始轮询任务状态
                startMultiAnglePoll(taskKey, statusSpan, btn, locationName);

            } catch (error) {
                console.error('提交多角度生图任务出错:', error);
                statusSpan.textContent = `[${locationName}] 提交失败`;
                showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_task_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_aa7b122c8e0e") : "提交任务失败: ") + error.message));
                btn.disabled = false;
                btn.classList.remove('disabled');
                generatingLocationName = null;
            }
        }

        // 轮询任务状态
        async function startMultiAnglePoll(taskKey, statusSpan, btn, locationName) {
            // 清除之前的轮询
            if (multiAnglePollInterval) {
                clearInterval(multiAnglePollInterval);
            }

            const existingGeneratedUrls = new Set();
            // 记录已有的图片URL，避免重复添加
            document.querySelectorAll('#loc-multi-image-list [data-multi-loc-image]').forEach(item => {
                existingGeneratedUrls.add(item.dataset.url);
            });

            multiAnglePollInterval = setInterval(async () => {
                try {
                    const response = await fetch(
                        `/api/location-multi-angle-tasks/${encodeURIComponent(taskKey)}?user_id=${USER_ID}&world_id=${WORLD_ID}`,
                        {
                            headers: {
                                'Authorization': AUTH_TOKEN,
                                'X-User-Id': USER_ID
                            }
                        }
                    );

                    const result = await response.json();

                    if (!result.success || !result.task) {
                        console.warn('查询任务状态失败');
                        return;
                    }

                    const task = result.task;
                    const angles = task.angles || [];
                    const generatedImages = task.generated_images || [];
                    const currentIndex = task.current_angle_index;

                    // 更新状态显示
                    if (task.status === 0) {  // QUEUED
                        statusSpan.textContent = `[${locationName}] 任务排队中...`;
                    } else if (task.status === 1) {  // PROCESSING
                        const currentAngle = angles[currentIndex];
                        if (currentAngle) {
                            statusSpan.textContent = `[${locationName}] 正在生成 ${currentAngle.label}... (${currentIndex + 1}/${angles.length})`;
                        } else {
                            statusSpan.textContent = `[${locationName}] 处理中... (${currentIndex + 1}/${angles.length})`;
                        }
                    } else if (task.status === 2) {  // COMPLETED
                        // 任务完成
                        clearInterval(multiAnglePollInterval);
                        multiAnglePollInterval = null;
                        generatingLocationName = null;

                        // 添加所有生成的图片到 DOM
                        const listEl = document.getElementById('loc-multi-image-list');
                        generatedImages.forEach(img => {
                            if (!existingGeneratedUrls.has(img.url)) {
                                addLocMultiImageItem(listEl, img.label || img.angle, img.url, img.angle || 'front', null);
                                existingGeneratedUrls.add(img.url);
                            }
                        });

                        if (generatedImages.length > 0) {
                            statusSpan.textContent = `[${locationName}] 完成！已生成 ${generatedImages.length} 张多角度图`;
                            showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_multi_angle_done', {name: locationName, count: generatedImages.length}) : `[${locationName}] 多角度生图完成！共 ${generatedImages.length} 张图片已保存到暂存区`);
                        } else {
                            statusSpan.textContent = `[${locationName}] 任务完成但无图片`;
                            showWarning(typeof window !== 'undefined' && window.t ? window.t('warn_no_images_generated') : '任务完成，但未生成任何图片');
                        }

                        btn.disabled = false;
                        btn.classList.remove('disabled');
                    } else if (task.status === -1) {  // FAILED
                        clearInterval(multiAnglePollInterval);
                        multiAnglePollInterval = null;
                        generatingLocationName = null;

                        // 添加已生成的图片
                        const listEl = document.getElementById('loc-multi-image-list');
                        generatedImages.forEach(img => {
                            if (!existingGeneratedUrls.has(img.url)) {
                                addLocMultiImageItem(listEl, img.label || img.angle, img.url, img.angle || 'front', null);
                                existingGeneratedUrls.add(img.url);
                            }
                        });

                        statusSpan.textContent = `[${locationName}] 失败: ${task.error_message || '未知错误'}`;
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_multi_angle_failed_named', {name: locationName, error: task.error_message || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_13046421c719", { value0: locationName, value1: task.error_message || '未知错误' }) : `[${locationName}] 多角度生图失败: ${task.error_message || '未知错误'}`));
                        btn.disabled = false;
                        btn.classList.remove('disabled');
                    }

                } catch (error) {
                    console.error('轮询任务状态出错:', error);
                }
            }, 37000);  // 每 37 秒轮询一次
        }

        // 停止轮询
        function stopMultiAnglePoll() {
            if (multiAnglePollInterval) {
                clearInterval(multiAnglePollInterval);
                multiAnglePollInterval = null;
            }
        }

        // ========== 预览弹窗中的多角度生成功能 ==========

        // 预览弹窗中生成多角度图片
        async function generatePreviewMultiAngleImages() {
            const btn = document.getElementById('preview-generate-multi-angle-btn');
            const statusSpan = document.getElementById('preview-generate-status');

            if (!previewMainImage) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_no_main_image') : (typeof window !== 'undefined' && window.t ? window.t("legacy_a3c1cf42f855") : "主图信息不存在，无法生成"));
                return;
            }

            if (!previewDescription) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_empty_scene_desc') : (typeof window !== 'undefined' && window.t ? window.t("legacy_4c069dc75a22") : "场景描述为空，无法生成"));
                return;
            }

            if (!previewLocationName) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_empty_scene_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_2f031afd5ae0") : "场景名称为空，无法生成"));
                return;
            }

            const textToImageModelSelect = document.getElementById('text-to-image-model-selector');
            if (!textToImageModelSelect || !textToImageModelSelect.value) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f9c37be70bfe") : "请先选择生图模型"));
                return;
            }

            const angles = ANGLES_CONFIG;

            btn.disabled = true;
            btn.classList.add('disabled');
            statusSpan.textContent = '正在提交多角度生图任务...';

            try {
                const response = await fetch('/api/location-multi-angle-tasks', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        location_name: previewLocationName,
                        main_image: previewMainImage,
                        description: previewDescription,
                        angles: angles,
                        model: textToImageModelSelect.value,
                        auth_token: AUTH_TOKEN
                    })
                });

                const result = await response.json();

                if (!result.success) {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_task_failed', {error: result.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_aa7b122c8e0e") : "提交任务失败: ") + result.error));
                    statusSpan.textContent = '提交失败';
                    btn.disabled = false;
                    btn.classList.remove('disabled');
                    return;
                }

                const taskKey = result.task_key;
                statusSpan.textContent = '任务已提交，等待处理...';
                showInfo('多角度生图任务已提交，后台正在处理中');

                // 开始轮询预览弹窗中的任务
                startPreviewMultiAnglePoll(taskKey, statusSpan, btn);

            } catch (error) {
                console.error('提交多角度生图任务出错:', error);
                statusSpan.textContent = '提交失败';
                showError((typeof window !== 'undefined' && window.t ? window.t('error_submit_task_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_aa7b122c8e0e") : "提交任务失败: ") + error.message));
                btn.disabled = false;
                btn.classList.remove('disabled');
            }
        }

        // 预览弹窗中轮询多角度任务状态
        async function startPreviewMultiAnglePoll(taskKey, statusSpan, btn) {
            if (multiAnglePollInterval) {
                clearInterval(multiAnglePollInterval);
            }

            multiAnglePollInterval = setInterval(async () => {
                try {
                    const response = await fetch(
                        `/api/location-multi-angle-tasks/${encodeURIComponent(taskKey)}?user_id=${USER_ID}&world_id=${WORLD_ID}`,
                        {
                            headers: {
                                'Authorization': AUTH_TOKEN,
                                'X-User-Id': USER_ID
                            }
                        }
                    );

                    const result = await response.json();

                    if (!result.success || !result.task) {
                        console.warn('查询任务状态失败');
                        return;
                    }

                    const task = result.task;
                    const angles = task.angles || [];
                    const generatedImages = task.generated_images || [];
                    const currentIndex = task.current_angle_index;

                    if (task.status === 1) {  // PROCESSING
                        if (currentIndex !== undefined && currentIndex < angles.length) {
                            const currentAngle = angles[currentIndex];
                            if (currentAngle) {
                                statusSpan.textContent = `正在生成 ${currentAngle.label}... (${currentIndex + 1}/${angles.length})`;
                            }
                        } else {
                            statusSpan.textContent = `处理中... (${currentIndex + 1}/${angles.length})`;
                        }
                    } else if (task.status === 2) {  // COMPLETED
                        clearInterval(multiAnglePollInterval);
                        multiAnglePollInterval = null;

                        // 使用 dict 风格按 label 更新图片
                        const existingByLabel = {};
                        previewImages.forEach((img, idx) => {
                            if (idx > 0) { // 跳过主图
                                existingByLabel[img.label] = idx;
                            }
                        });

                        generatedImages.forEach(img => {
                            const label = img.label || img.angle || '角度图';
                            if (existingByLabel.hasOwnProperty(label)) {
                                // 替换已有图片
                                const idx = existingByLabel[label];
                                previewImages[idx] = { url: img.url, label: label };
                            } else {
                                // 添加新图片
                                previewImages.push({ url: img.url, label: label });
                            }
                        });

                        // 更新主图显示
                        if (previewImages.length > 0) {
                            document.getElementById('preview-image').src = previewImages[previewImageIndex].url;
                        }

                        renderImageThumbnails();

                        if (generatedImages.length > 0) {
                            statusSpan.textContent = `完成！已生成 ${generatedImages.length} 张多角度图`;
                            showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_multi_angle_done_short', {count: generatedImages.length}) : `多角度生图完成！共 ${generatedImages.length} 张图片已保存到暂存区`);
                        } else {
                            statusSpan.textContent = '任务完成但无图片';
                            showWarning(typeof window !== 'undefined' && window.t ? window.t('warn_no_images_generated') : '任务完成，但未生成任何图片');
                        }

                        btn.disabled = false;
                        btn.classList.remove('disabled');
                    } else if (task.status === -1) {  // FAILED
                        clearInterval(multiAnglePollInterval);
                        multiAnglePollInterval = null;

                        statusSpan.textContent = `失败: ${task.error_message || '未知错误'}`;
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_multi_angle_failed', {error: task.error_message || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_928de2ed2f47", { value0: task.error_message || '未知错误' }) : `多角度生图失败: ${task.error_message || '未知错误'}`));
                        btn.disabled = false;
                        btn.classList.remove('disabled');
                    }

                } catch (error) {
                    console.error('轮询任务状态出错:', error);
                }
            }, 37000);
        }

        // 预览弹窗中单独生成某个角度的图片
        async function regeneratePreviewSingleAngle(index) {
            const img = previewImages[index];
            if (!img || index === 0) return;

            // 更灵活的角度匹配
            // 使用统一的 ANGLE_LABEL_MAP 匹配
            let angleInfo = ANGLE_LABEL_MAP[img.label];

            if (!angleInfo) {
                // 尝试从 label 中提取角度数字
                const angleMatch = img.label.match(/(\d+)/);
                if (angleMatch) {
                    angleInfo = ANGLE_LABEL_MAP[angleMatch[1]];
                }
            }

            if (!angleInfo) {
                console.warn('未匹配的角度标签:', img.label);
                showError(typeof window !== 'undefined' && window.t ? window.t('error_unsupported_angle', {label: img.label}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_75f6bb813f33") : "不支持的角度标签: ") + img.label);
                return;
            }

            if (!previewMainImage) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_no_main_image') : (typeof window !== 'undefined' && window.t ? window.t("legacy_a3c1cf42f855") : "主图信息不存在，无法生成"));
                return;
            }

            const textToImageModelSelect = document.getElementById('text-to-image-model-selector');
            if (!textToImageModelSelect || !textToImageModelSelect.value) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f9c37be70bfe") : "请先选择生图模型"));
                return;
            }

            const btn = document.querySelector(`.thumbnail-generate-btn[data-index="${index}"]`);
            if (btn) {
                btn.textContent = '生成中...';
                btn.disabled = true;
            }

            try {
                const response = await fetch('/api/location-multi-angle-tasks', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        location_name: previewLocationName,
                        main_image: previewMainImage,
                        description: previewDescription,
                        angles: [{ ...angleInfo, label: img.label }],
                        model: textToImageModelSelect.value,
                        auth_token: AUTH_TOKEN
                    })
                });

                const result = await response.json();
                if (result.success) {
                    await pollPreviewSingleAngleTask(result.task_key, index, img.label, btn);
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_generate_failed', {error: result.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d2b740fbeecc") : "生成失败: ") + result.error));
                    if (btn) { btn.textContent = '生成'; btn.disabled = false; }
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_generate_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d2b740fbeecc") : "生成失败: ") + error.message));
                if (btn) { btn.textContent = '生成'; btn.disabled = false; }
            }
        }

        // 轮询预览弹窗中单个角度生成任务
        async function pollPreviewSingleAngleTask(taskKey, imageIndex, originalLabel, btn) {
            const maxWait = 300000;
            const startTime = Date.now();

            const poll = async () => {
                if (Date.now() - startTime > maxWait) {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_generate_timeout') : (typeof window !== 'undefined' && window.t ? window.t("legacy_b60976e35087") : "生成超时"));
                    if (btn) { btn.textContent = '生成'; btn.disabled = false; }
                    return;
                }

                try {
                    const response = await fetch(
                        `/api/location-multi-angle-tasks/${encodeURIComponent(taskKey)}?user_id=${USER_ID}&world_id=${WORLD_ID}`,
                        { headers: { 'Authorization': AUTH_TOKEN, 'X-User-Id': USER_ID } }
                    );
                    const result = await response.json();

                    if (!result.success) {
                        console.warn('查询任务失败:', result);
                        setTimeout(poll, 5000);
                        return;
                    }

                    const task = result.task;
                    if (task.status === 2) {  // COMPLETED
                        const generatedImages = task.generated_images || [];
                        if (generatedImages.length > 0) {
                            previewImages[imageIndex] = {
                                url: generatedImages[0].url,
                                label: originalLabel
                            };
                            document.getElementById('preview-image').src = generatedImages[0].url;
                            renderImageThumbnails();
                            showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_generated') : '生成成功');
                        }
                        if (btn) { btn.textContent = '生成'; btn.disabled = false; }
                    } else if (task.status === -1) {  // FAILED
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_generate_failed', {error: task.error_message || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d2b740fbeecc") : "生成失败: ") + (task.error_message || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")));
                        if (btn) { btn.textContent = '生成'; btn.disabled = false; }
                    } else if (task.status === 1) {  // PROCESSING
                        const currentIdx = task.current_angle_index;
                        const total = task.angles?.length || 1;
                        if (btn) { btn.textContent = `生成中... (${currentIdx + 1}/${total})`; }
                        setTimeout(poll, 5000);
                    } else {
                        setTimeout(poll, 5000);
                    }
                } catch (error) {
                    console.error('轮询出错:', error);
                    setTimeout(poll, 5000);
                }
            };

            poll();
        }

        // 根据角度获取方向描述（参考 camera_control_node.js 的逻辑）
        function getDirectionPromptFromAngle(angle) {
            angle = parseInt(angle);
            if (angle >= 337.5 || angle < 22.5) {
                return 'front view';
            } else if (angle >= 22.5 && angle < 67.5) {
                return 'front-right quarter view';
            } else if (angle >= 67.5 && angle < 112.5) {
                return 'right side view';
            } else if (angle >= 112.5 && angle < 157.5) {
                return 'back-right quarter view';
            } else if (angle >= 157.5 && angle < 202.5) {
                return 'back view';
            } else if (angle >= 202.5 && angle < 247.5) {
                return 'back-left quarter view';
            } else if (angle >= 247.5 && angle < 292.5) {
                return 'left side view';
            } else if (angle >= 292.5 && angle < 337.5) {
                return 'front-left quarter view';
            }
            return 'front view';
        }

        // 上传失败提示：透传后端具体原因（i18n 文案含 {error} 占位符），后端未返回原因时兜底“未知错误”
        function uploadErrorText(rawError) {
            const detail = rawError || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : '未知错误');
            return window.t ? window.t('error_upload_failed', {error: detail}) : '上传失败: ' + detail;
        }

        // 上传大小限制（MB）：统一读 /api/system/server-config 下发的生效值
        // （后端 = min(动态配置, 安全硬上限)），拉取失败退回与后端一致的默认值
        let uploadImageLimitMb = 10;
        let uploadAudioLimitMb = 20;

        async function fetchUploadImageLimit() {
            try {
                const response = await fetch('/api/system/server-config');
                const result = await response.json();
                const data = result && result.data ? result.data : {};
                const imageMb = Number(data.max_image_size_mb);
                if (Number.isFinite(imageMb) && imageMb > 0) {
                    uploadImageLimitMb = imageMb;
                }
                const audioMb = Number(data.max_audio_size_mb);
                if (Number.isFinite(audioMb) && audioMb > 0) {
                    uploadAudioLimitMb = audioMb;
                }
            } catch (error) {
                // 拉取失败保持默认限制，不阻塞上传
            }
        }

        function formatFileSize(bytes) {
            const mb = bytes / (1024 * 1024);
            if (mb >= 1) return mb.toFixed(1) + 'MB';
            return Math.max(1, Math.round(bytes / 1024)) + 'KB';
        }

        // 统一图片大小预检：超限直接提示后端配置的上限与文件实际大小，不发无效请求
        function checkImageFileSize(file) {
            if (file.size > uploadImageLimitMb * 1024 * 1024) {
                const actual = formatFileSize(file.size);
                showError(window.t
                    ? window.t('error_image_too_large', {size: uploadImageLimitMb, actual: actual})
                    : (typeof window !== 'undefined' && window.t ? window.t("legacy_ddd256afc5f9") : "图片大小不能超过") + uploadImageLimitMb + (typeof window !== 'undefined' && window.t ? window.t("legacy_e94aafa77c61") : "MB，当前文件") + actual);
                return false;
            }
            return true;
        }

        fetchUploadImageLimit();

        function triggerImageUpload(inputId, itemType) {
            const fileInputId = inputId + '-file';
            const fileInput = document.getElementById(fileInputId);
            if (!fileInput) return;
            fileInput.setAttribute('data-item-type', itemType);
            fileInput.click();
        }

        // 统一图片上传（file input / 拖放 共用）
        async function uploadImageFile(file, inputId, itemType) {
            if (!file) return false;

            if (!file.type || !file.type.startsWith('image/')) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_file') : (typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"));
                return false;
            }

            if (!checkImageFileSize(file)) {
                return false;
            }

            showInfo('正在上传图片...');

            const formData = new FormData();
            formData.append('file', file);
            formData.append('user_id', USER_ID);
            formData.append('world_id', WORLD_ID);
            formData.append('item_type', itemType);
            formData.append('auth_token', AUTH_TOKEN);

            try {
                const response = await fetch('/api/upload-image', {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: formData
                });

                const data = await response.json();
                if (data.success) {
                    const inputEl = document.getElementById(inputId);
                    if (inputEl) inputEl.value = data.url;
                    showImagePreview(inputId, data.url);
                    if (inputId === 'style-image') {
                        updateRecognizeStyleBtn();
                        // 画风参考图：上传成功后自动识别并弹出确认框，无需再点「识别画风」
                        await autoRecognizeStyleAfterUpload();
                    } else {
                        showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_image_uploaded') : '图片上传成功');
                    }
                    return true;
                }
                showError(uploadErrorText(data.error));
                return false;
            } catch (error) {
                showError(uploadErrorText(error.message));
                return false;
            }
        }

        async function handleImageUpload(event, inputId, itemType) {
            const file = event.target.files && event.target.files[0];
            if (!file) return;
            await uploadImageFile(file, inputId, itemType);
            event.target.value = '';
        }

        function showImagePreview(inputId, imageUrl) {
            const previewBox = document.getElementById(inputId + '-preview');
            if (!previewBox) return;
            const img = previewBox.querySelector('.preview-thumbnail');
            if (img) img.src = imageUrl;
            previewBox.style.display = 'block';
            if (inputId === 'style-image') {
                const zone = document.getElementById('styleDropZone');
                if (zone) zone.classList.add('has-image');
            }
        }

        /**
         * 从共享资产库选择图片，回填参考图输入框（角色/道具编辑表单通用）。
         * 资产库列表仅返回当前用户可见的图片资产（自己的/公开的/被指派的，
         * 见 services/asset_library_service.py _visible_where），满足引用权限要求。
         */
        function pickImageFromAssetLibrary(inputId) {
            if (!window.AssetLibrary) return;
            window.AssetLibrary.openModal({
                title: '从资产库选择图片',
                onPick: function (asset) {
                    if (!asset || !asset.file_url) return;
                    const inputEl = document.getElementById(inputId);
                    if (inputEl) inputEl.value = asset.file_url;
                    showImagePreview(inputId, window.AssetLibrary.absoluteUrl(asset.file_url));
                }
            });
        }

        // 暴露给内联 onclick（IIFE 内函数默认全局可见，显式挂 window 保险）
        window.pickImageFromAssetLibrary = pickImageFromAssetLibrary;

        function removeImagePreview(inputId) {
            const inputEl = document.getElementById(inputId);
            if (inputEl) inputEl.value = '';
            const previewBox = document.getElementById(inputId + '-preview');
            if (previewBox) {
                previewBox.style.display = 'none';
                const img = previewBox.querySelector('.preview-thumbnail');
                if (img) img.removeAttribute('src');
            }
            if (inputId === 'style-image') {
                const zone = document.getElementById('styleDropZone');
                if (zone) zone.classList.remove('has-image');
            }
        }

        function clearImageInput(inputId) {
            removeImagePreview(inputId);
            // 画风识别图：清空时同步禁用按钮
            if (inputId === 'style-image') {
                updateRecognizeStyleBtn();
            }
        }

        // ===== 画风识别相关（暂存区「世界」tab 底部） =====

        // 缓存上一次拉取到的 vl 模型列表，供确认写入时回填 vendor_id
        let cachedStyleModels = [];
        let styleModelsLoading = false;

        // 显隐画风识别区块：仅在「世界」tab 显示，并按需懒加载模型列表
        function updateStyleRecognizeVisibility(fileType) {
            const section = document.getElementById('styleRecognizeSection');
            if (!section) return;
            if (window.ScriptWriterLibrary && window.ScriptWriterLibrary.isLibrary()) {
                section.setAttribute('hidden', '');
                return;
            }
            if (fileType === 'worlds') {
                section.removeAttribute('hidden');
                updateStyleRecognizeEditionBadge();
                if (!cachedStyleModels.length && !styleModelsLoading) {
                    loadStyleModels();
                }
            } else {
                section.setAttribute('hidden', '');
            }
        }

        // ===== 画风识别区块折叠/展开（状态记忆在 localStorage） =====
        const STYLE_RECOGNIZE_COLLAPSE_KEY = 'script_writer_styleRecognizeCollapsed';

        function toggleStyleRecognizeCollapse() {
            const section = document.getElementById('styleRecognizeSection');
            if (!section) return;
            const collapsed = section.classList.toggle('is-collapsed');
            try {
                localStorage.setItem(STYLE_RECOGNIZE_COLLAPSE_KEY, collapsed ? '1' : '0');
            } catch (e) { /* 隐私模式等场景下忽略持久化失败 */ }
            syncStyleRecognizeCollapseState(section);
        }

        function syncStyleRecognizeCollapseState(section) {
            const btn = document.getElementById('styleRecognizeCollapseBtn');
            if (!btn) return;
            const collapsed = section.classList.contains('is-collapsed');
            btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            btn.title = collapsed
                ? (typeof window !== 'undefined' && window.t ? window.t('style_recognize_expand') : '展开画风识别')
                : (typeof window !== 'undefined' && window.t ? window.t('style_recognize_collapse') : '收起画风识别');
        }

        function restoreStyleRecognizeCollapseState() {
            const section = document.getElementById('styleRecognizeSection');
            if (!section) return;
            let collapsed = false;
            try {
                collapsed = localStorage.getItem(STYLE_RECOGNIZE_COLLAPSE_KEY) === '1';
            } catch (e) { collapsed = false; }
            section.classList.toggle('is-collapsed', collapsed);
            syncStyleRecognizeCollapseState(section);
        }

        // 开源/社区版显示「限时免费」角标；商业版（enterprise 等）不显示
        function updateStyleRecognizeEditionBadge() {
            const badge = document.getElementById('styleRecognizeFreeBadge');
            if (!badge) return;
            if (isCommunityEdition) {
                badge.removeAttribute('hidden');
            } else {
                badge.setAttribute('hidden', '');
            }
        }

        // 拉取可用 vl 模型并填充下拉框（同源过滤：仅已配置密钥的 vendor；分组展示对齐上方 LLM 选择器）
        async function loadStyleModels() {
            const select = document.getElementById('style-model-select');
            if (!select) return;
            // 切换识别模型即保存为用户 VL 偏好（赋值方式幂等，可重复绑定）
            select.onchange = onStyleModelChange;
            styleModelsLoading = true;
            select.innerHTML = `<option value="">${window.t ? window.t('style_recognize_loading_models') : '加载模型中…'}</option>`;
            try {
                const qs = (typeof WORLD_ID !== 'undefined' && WORLD_ID) ? `?world_id=${encodeURIComponent(WORLD_ID)}` : '';
                const response = await fetch(`/api/style-models${qs}`, {
                    headers: { 'Authorization': AUTH_TOKEN, 'X-User-Id': USER_ID }
                });
                const data = await response.json();
                if (data.success && Array.isArray(data.models) && data.models.length) {
                    cachedStyleModels = data.models;
                    select.innerHTML = '';

                    // 按 vendor 分组（保持后端已排好的相对顺序）
                    const vendorGroups = {};
                    const vendorOrder = [];
                    data.models.forEach(model => {
                        const vendorId = model.vendor_id || 0;
                        const vendorName = model.vendor_name || 'unknown';
                        if (!vendorGroups[vendorId]) {
                            vendorGroups[vendorId] = { vendorName, models: [] };
                            vendorOrder.push(vendorId);
                        }
                        vendorGroups[vendorId].models.push(model);
                    });

                    let preferredOption = null;
                    let firstOption = null;
                    const prefVendor = (data.preferred_vendor || 'volcengine').toLowerCase();
                    const prefModel = (data.preferred_model || 'doubao-seed-2-0-lite').toLowerCase();

                    vendorOrder.forEach(vendorId => {
                        const group = vendorGroups[vendorId];
                        if (!group || !group.models.length) return;
                        const optGroup = document.createElement('optgroup');
                        const icon = (typeof vendorIcons !== 'undefined' && vendorIcons[group.vendorName.toLowerCase()])
                            ? vendorIcons[group.vendorName.toLowerCase()]
                            : '📦';
                        optGroup.label = `${icon} ${group.vendorName}`;

                        group.models.forEach(model => {
                            const option = document.createElement('option');
                            const name = model.name || '';
                            option.value = name;
                            option.dataset.modelId = model.model_id ?? '';
                            option.dataset.vendorId = model.vendor_id ?? '';
                            option.dataset.vendorName = model.vendor_name || '';
                            option.dataset.recommended = model.recommended ? 'true' : 'false';
                            option.textContent = model.recommended ? `${name} ⭐` : name;
                            optGroup.appendChild(option);

                            if (!firstOption) firstOption = option;
                            const isPreferred = model.recommended
                                || (
                                    (model.vendor_name || '').toLowerCase() === prefVendor
                                    && name.toLowerCase().includes(prefModel)
                                );
                            if (isPreferred && !preferredOption) {
                                preferredOption = option;
                            }
                        });
                        select.appendChild(optGroup);
                    });

                    // 默认选中优先级：用户已存 VL 偏好 > VL_MODEL_PREFERRED_DEFAULT（须在列表中）
                    // > 推荐⭐/preferred 匹配 > 第一个可用
                    const savedModel = (data.saved_preference && data.saved_preference.model) ? String(data.saved_preference.model).toLowerCase() : '';
                    const defaultVlModel = (data.vl_model_default || '').toLowerCase();
                    const savedOption = (savedModel || defaultVlModel)
                        ? Array.from(select.querySelectorAll('option')).find(opt => {
                            const name = (opt.value || '').toLowerCase();
                            return (savedModel && name === savedModel) || (!savedModel && name === defaultVlModel);
                        }) || null
                        : null;
                    const defaultOpt = savedOption || preferredOption || firstOption;
                    if (defaultOpt) {
                        defaultOpt.selected = true;
                    }
                } else {
                    cachedStyleModels = [];
                    select.innerHTML = `<option value="">${window.t ? window.t('style_recognize_no_models') : '无可用视觉模型（需配置密钥）'}</option>`;
                }
            } catch (e) {
                cachedStyleModels = [];
                select.innerHTML = `<option value="">${window.t ? window.t('style_recognize_no_models') : '无可用视觉模型（需配置密钥）'}</option>`;
            } finally {
                styleModelsLoading = false;
            }
            updateRecognizeStyleBtn();
        }

        // 「识别画风」按钮可用性：需要已选模型 + 已上传图片
        function updateRecognizeStyleBtn() {
            const btn = document.getElementById('recognizeStyleBtn');
            const select = document.getElementById('style-model-select');
            const imgInput = document.getElementById('style-image');
            if (!btn || !select || !imgInput) return;
            const hasModel = !!select.value && !!cachedStyleModels.length;
            const hasImage = !!(imgInput.value && imgInput.value.trim());
            btn.disabled = !(hasModel && hasImage);
        }

        // 切换识别模型：保存为用户 VL 偏好（画风识别与资产检查专家共用同一模型）
        function onStyleModelChange() {
            const select = document.getElementById('style-model-select');
            if (!select || !select.value) return;
            const opt = select.options[select.selectedIndex];
            if (!opt) return;
            saveStyleModelPreference({
                model: select.value,
                model_id: opt.dataset.modelId || null,
                vendor_id: opt.dataset.vendorId || null
            });
        }

        async function saveStyleModelPreference({ model, model_id, vendor_id }) {
            if (typeof USER_ID === 'undefined' || typeof WORLD_ID === 'undefined' || !USER_ID || !WORLD_ID) return;
            try {
                await fetch('/api/style-models/preference', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': AUTH_TOKEN, 'X-User-Id': USER_ID },
                    body: JSON.stringify({
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        model,
                        model_id: model_id ? parseInt(model_id, 10) : null,
                        vendor_id: vendor_id ? parseInt(vendor_id, 10) : null
                    })
                });
            } catch (e) {
                console.warn('保存 VL 模型偏好失败（不影响本次识别）:', e);
            }
        }

        // 监听模型下拉变化，刷新按钮状态
        function initStyleModelSelectListener() {
            const select = document.getElementById('style-model-select');
            if (!select) return;
            select.addEventListener('change', updateRecognizeStyleBtn);
        }

        // 拖放区：点击空白处上传；已有图时点击空白不重新弹窗（用 × 移除后再点）
        function onStyleDropZoneClick(event) {
            if (event && event.target && event.target.closest && event.target.closest('.preview-remove-btn')) {
                return;
            }
            const imgInput = document.getElementById('style-image');
            if (imgInput && imgInput.value && imgInput.value.trim()) {
                // 已有预览图时，再次点击允许替换
            }
            triggerImageUpload('style-image', 4);
        }

        function initStyleDropZone() {
            const zone = document.getElementById('styleDropZone');
            if (!zone || zone.dataset.dropBound === '1') return;
            zone.dataset.dropBound = '1';

            ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(eventName => {
                zone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                });
            });

            ['dragenter', 'dragover'].forEach(eventName => {
                zone.addEventListener(eventName, () => {
                    zone.classList.add('drag-over');
                });
            });

            ['dragleave', 'drop'].forEach(eventName => {
                zone.addEventListener(eventName, (e) => {
                    if (eventName === 'dragleave' && zone.contains(e.relatedTarget)) {
                        return;
                    }
                    zone.classList.remove('drag-over');
                });
            });

            zone.addEventListener('drop', async (e) => {
                const files = e.dataTransfer && e.dataTransfer.files;
                if (!files || !files.length) return;
                const file = files[0];
                await uploadImageFile(file, 'style-image', 4);
            });
        }

        // 移除画风识别预览图（× 按钮）
        function removeStyleImagePreview() {
            removeImagePreview('style-image');
            updateRecognizeStyleBtn();
        }

        // 「查看更多画风」：跳转前提示进入后查看「其他」分类（即梦分类不落 URL，
        // 同源策略也禁止操控跨域页面，无法自动选中）。取消则不跳转，
        // 确认后按链接默认行为（target="_blank"）新标签页打开。
        function confirmJimengExplore(event) {
            const ok = confirm(
                (typeof window !== 'undefined' && window.t ? window.t("legacy_3421d83de293") : "即将打开即梦AI探索页。\n\n") +
                (typeof window !== 'undefined' && window.t ? window.t("legacy_02a931a5b3be") : "提示：进入后点击顶部「其他」标签，即可看到可参考的画风。")
            );
            if (!ok) {
                if (event) event.preventDefault();
                return false;
            }
            return true;
        }

        // 上传/拖入成功后：确保模型列表就绪，再自动识别并弹确认框
        async function autoRecognizeStyleAfterUpload() {
            if (!cachedStyleModels.length) {
                await loadStyleModels();
            }
            updateRecognizeStyleBtn();
            const select = document.getElementById('style-model-select');
            if (!select || !select.value || !cachedStyleModels.length) {
                showError(typeof window !== 'undefined' && window.t ? window.t('style_recognize_no_models') : (typeof window !== 'undefined' && window.t ? window.t("legacy_93e01973d251") : "无可用视觉模型（需配置密钥）"));
                return;
            }
            await recognizeStyle();
        }

        // 调用 vl 模型识别画风（上传后自动调用；也可换模型后手动再点「识别画风」）
        async function recognizeStyle() {
            const select = document.getElementById('style-model-select');
            const imgInput = document.getElementById('style-image');
            const btn = document.getElementById('recognizeStyleBtn');
            const model = select && select.value;
            const imageUrl = imgInput && imgInput.value.trim();
            if (!model) {
                showError(typeof window !== 'undefined' && window.t ? window.t('style_recognize_no_models') : (typeof window !== 'undefined' && window.t ? window.t("legacy_1e434c136e44") : "请先选择识别模型"));
                return;
            }
            if (!imageUrl) {
                showError(typeof window !== 'undefined' && window.t ? window.t('style_recognize_upload') : (typeof window !== 'undefined' && window.t ? window.t("legacy_c09bb84a76d2") : "请先上传画风参考图"));
                return;
            }
            const selectedOption = select.options[select.selectedIndex];
            const payload = {
                user_id: USER_ID, world_id: WORLD_ID, auth_token: AUTH_TOKEN,
                image_url: imageUrl, model,
                model_id: selectedOption ? (selectedOption.getAttribute('data-model-id') || null) : null,
                vendor_id: selectedOption ? (selectedOption.getAttribute('data-vendor-id') || null) : null,
            };
            // 防止连点 / 上传与手动识别并发
            if (btn && btn.dataset.recognizing === '1') return;
            const prevText = btn ? btn.textContent : '';
            if (btn) {
                btn.dataset.recognizing = '1';
                btn.disabled = true;
                btn.textContent = window.t ? window.t('style_recognize_loading') : '识别中…';
            }
            try {
                const response = await fetch('/api/recognize-style', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID,
                    },
                    body: JSON.stringify(payload),
                });
                const data = await response.json();
                if (data.success) {
                    showStyleConfirmModal(data);
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('style_recognize_failed', {error: data.error}) : ((typeof window !== 'undefined' && window.t ? window.t("legacy_94a80ed37901") : "画风识别失败: ") + (data.error || ''))));
                }
            } catch (e) {
                showError((typeof window !== 'undefined' && window.t ? window.t('style_recognize_failed', {error: e.message}) : ((typeof window !== 'undefined' && window.t ? window.t("legacy_94a80ed37901") : "画风识别失败: ") + e.message)));
            } finally {
                if (btn) {
                    btn.dataset.recognizing = '0';
                    btn.textContent = prevText;
                }
                updateRecognizeStyleBtn();
            }
        }

        // 弹出确认框（识别结果可编辑）
        function showStyleConfirmModal(data) {
            const pending = {
                model: data.model,
                vendor_id: data.vendor_id,
                image_url: (document.getElementById('style-image').value || '').trim(),
            };
            window.__pendingStyleRecognition = pending;
            document.getElementById('confirm-visual-style').value = data.visual_style || '';
            document.getElementById('style-confirm-modal').classList.add('show');
        }

        function closeStyleConfirmModal() {
            document.getElementById('style-confirm-modal').classList.remove('show');
        }

        // 资产被用户侧修改后，通知剧本智能体重新读取（系统消息，会创建一轮任务）
        async function notifyAgentAssetUpdated(message) {
            if (!sessionId || !message) return;
            try {
                await sendMessage(message, true);
            } catch (error) {
                console.error('发送资产更新通知失败:', error);
            }
        }

        // 确认写入 world.json
        async function applyRecognizedStyle() {
            const pending = window.__pendingStyleRecognition || {};
            const visualStyle = (document.getElementById('confirm-visual-style').value || '').trim();
            if (!visualStyle) {
                showError(typeof window !== 'undefined' && window.t ? window.t('style_confirm_empty') : (typeof window !== 'undefined' && window.t ? window.t("legacy_ddcf6771a535") : "画面风格不能为空"));
                return;
            }
            const payload = {
                user_id: USER_ID, world_id: WORLD_ID, auth_token: AUTH_TOKEN,
                visual_style: visualStyle,
                image_url: pending.image_url || '',
                model: pending.model || '', vendor_id: pending.vendor_id ?? null,
            };
            try {
                const response = await fetch('/api/world-style', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID,
                    },
                    body: JSON.stringify(payload),
                });
                const data = await response.json();
                if (data.success) {
                    closeStyleConfirmModal();
                    showSuccess(data.message || (typeof window !== 'undefined' && window.t ? window.t('style_recognize_success') : '✓ 已更新世界画风设定，本次识别已记录'));
                    // 刷新暂存区世界列表，让 world.json 文件变化可见
                    if (typeof loadFiles === 'function' && currentFileType === 'worlds') {
                        loadFiles('worlds');
                    }
                    // 通知剧本智能体：画风已更新（对齐角色/世界设定编辑后的系统通知）
                    const notificationMessage = [
                        '系统通知：世界画风已被用户通过「画风识别」更新，请重新读取世界设定最新内容。',
                        `画面风格(visual_style)：${visualStyle}`,
                    ].join('\n');
                    await notifyAgentAssetUpdated(notificationMessage);
                } else {
                    showError(data.error || (typeof window !== 'undefined' && window.t ? window.t('style_recognize_failed', {error: ''}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_f11e4f82a1eb") : "写入失败")));
                }
            } catch (e) {
                showError((typeof window !== 'undefined' && window.t ? window.t('style_recognize_failed', {error: e.message}) : ((typeof window !== 'undefined' && window.t ? window.t("legacy_275c4871418b") : "写入失败: ") + e.message)));
            }
        }

        async function playCharacterVoice(characterName) {
            try {
                const response = await fetch(`/api/characters-files/${encodeURIComponent(characterName)}?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();

                if (checkTokenExpired(data, response)) {
                    return;
                }

                if (!data.success) {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_fetch_character_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_b9041e24ca8b") : "获取角色信息失败"));
                    return;
                }

                let jsonData = data.character?.json_data || {};
                if (!jsonData || Object.keys(jsonData).length === 0) {
                    const content = data.character?.content || '';
                    try {
                        if (content.trim()) {
                            jsonData = JSON.parse(content);
                        } else {
                            showError(typeof window !== 'undefined' && window.t ? window.t('error_empty_character_data') : (typeof window !== 'undefined' && window.t ? window.t("legacy_76b4799ef50e") : "角色数据为空"));
                            return;
                        }
                    } catch (e) {
                        showError(typeof window !== 'undefined' && window.t ? window.t('error_parse_character_data') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f83cea24df45") : "无法解析角色数据"));
                        return;
                    }
                }

                const defaultVoice = jsonData.default_voice || '';
                if (!defaultVoice || defaultVoice.trim() === '') {
                    showInfo('该角色暂无音色');
                    return;
                }

                const audio = new Audio(defaultVoice);
                audio.onerror = () => {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_audio_load_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_f511d1c67ad4") : "音频加载失败"));
                };
                audio.play().catch(err => {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_play_failed', {error: err.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_b6a1a003b78d") : "播放失败：") + err.message);
                });

                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_playing_voice', {name: characterName}) : `正在播放 ${characterName} 的音色`);
            } catch (error) {
                console.error('播放角色音色失败:', error);
                showError(typeof window !== 'undefined' && window.t ? window.t('error_play_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_20cca83dc94e") : "播放失败"));
            }
        }

        async function deleteStagingFile(relativePath) {
            // 从相对路径提取文件类型和文件名
            const pathParts = relativePath.split('/');
            if (pathParts.length < 4) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_invalid_file_path') : (typeof window !== 'undefined' && window.t ? window.t("legacy_555fba237f54") : "无效的文件路径"));
                return;
            }
            
            const fileType = pathParts[2];  // user_id/world_id/file_type/filename
            const fileName = pathParts[pathParts.length - 1];
            
            // 确认提示
            const typeNames = {
                'characters': '角色',
                'locations': '场景',
                'props': '道具',
                'scripts': '剧本'
            };
            const typeName = typeNames[fileType] || '文件';
            
            const confirmed = confirm(
                (typeof window !== 'undefined' && window.t ? window.t("legacy_f76c16d83bd5", { value0: typeName }) : `⚠️ 删除暂存区${typeName}\n\n`) +
                (typeof window !== 'undefined' && window.t ? window.t("legacy_a24339651d35", { value0: fileName }) : `确定要删除 "${fileName}" 吗？\n\n`) +
                (typeof window !== 'undefined' && window.t ? window.t("legacy_e87b705234bb", { value0: typeName }) : `提示：此操作只会删除暂存区的文件，画布中的${typeName}不会被删除。`)
            );
            
            if (!confirmed) {
                return;
            }
            
            try {
                showInfo('正在删除...');
                
                const response = await fetch(`/api/staging-file?user_id=${USER_ID}&world_id=${WORLD_ID}&relative_path=${encodeURIComponent(relativePath)}`, {
                    method: 'DELETE',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                
                const data = await response.json();
                
                if (data.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_deleted') : '删除成功');
                    // 重新加载文件列表
                    loadFiles(fileType);
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_delete_failed', {error: data.error}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_48477dd59e05") : "删除失败: ") + data.error));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_delete_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_48477dd59e05") : "删除失败: ") + error.message));
            }
        }

        let isSavingEditedFile = false;  // 防重入：保存请求进行中时忽略再次点击，避免重复保存与重复通知

        async function saveEditedFile() {
            if (isSavingEditedFile) return;
            if (window.ScriptWriterLibrary && currentEditFile && currentEditFile.source === 'database') {
                await window.ScriptWriterLibrary.saveLibraryAsset();
                return;
            }
            // closeEditModal() 会把 currentEditFile 重置为 {'',''}，必须在任何 await 之前快照，
            // 否则并发保存时成功回调读到空值，会向智能体发出「系统通知：undefined ""」畸形消息
            const fileType = currentEditFile.fileType;
            const fileName = currentEditFile.fileName;
            if (!fileType || !fileName) return;
            const editedNameFields = {
                characters: ['char-name', 'label_character_name', '角色名称'],
                locations: ['loc-name', 'label_scene_name', '场景名称'],
                scripts: ['script-title', 'label_script_title', '剧本标题']
            };
            const nameField = editedNameFields[fileType];
            if (nameField) {
                const typeLabel = window.t ? window.t(nameField[1]) : nameField[2];
                if (!validateEntityName(document.getElementById(nameField[0]).value, typeLabel)) return;
            }
            isSavingEditedFile = true;
            let newContent = '';

            if (document.getElementById('world-edit-form').style.display !== 'none') {
                newContent = collectWorldData();
            } else if (document.getElementById('character-edit-form').style.display !== 'none') {
                newContent = collectCharacterData();
            } else if (document.getElementById('location-edit-form').style.display !== 'none') {
                newContent = collectLocationData();
            } else if (document.getElementById('prop-edit-form').style.display !== 'none') {
                newContent = collectPropData();
            } else if (document.getElementById('script-edit-form').style.display !== 'none') {
                newContent = collectScriptData();
            } else if (document.getElementById('text-edit-form').style.display !== 'none') {
                newContent = document.getElementById('edit-modal-content').value;
            }

            try {
                if (!newContent.trim()) {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_file_content_empty') : (typeof window !== 'undefined' && window.t ? window.t("legacy_627f9607db6e") : "文件内容不能为空"));
                    return;
                }

                const apiMap = {
                    'worlds': '/api/world-files',
                    'characters': '/api/characters-files',
                    'scripts': '/api/scripts-files',
                    'locations': '/api/locations-files',
                    'props': '/api/props-files'
                };

                const response = await fetch(`${apiMap[fileType]}/${encodeURIComponent(fileName)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({
                        content: newContent,
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        auth_token: AUTH_TOKEN
                    })
                });

                const data = await response.json();
                if (data.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_file_updated', {name: fileName}) : `✓ 文件已更新: ${fileName}`);
                    closeEditModal();
                    await loadFiles(fileType);

                    const fileTypeMap = {
                        'characters': '角色卡',
                        'locations': '场景',
                        'props': '道具',
                        'scripts': '剧本',
                        'worlds': '世界设定'
                    };
                    const notificationMessage = `系统通知：${fileTypeMap[fileType]} "${fileName}" 已被用户编辑更新，请重新读取最新内容。`;
                    await notifyAgentAssetUpdated(notificationMessage);
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_save_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_84bd3b614686") : "保存失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_save_file_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_03af09fa2750") : "保存文件失败: ") + error.message));
            } finally {
                isSavingEditedFile = false;
            }
        }

        function collectCharacterData() {
            const data = {
                name: document.getElementById('char-name').value.trim(),
                age: document.getElementById('char-age').value.trim(),
                identity: document.getElementById('char-identity').value.trim(),
                appearance: document.getElementById('char-appearance').value.trim(),
                personality: document.getElementById('char-personality').value.trim(),
                behavior: document.getElementById('char-behavior').value.trim(),
                other_info: document.getElementById('char-other').value.trim(),
                default_voice: document.getElementById('char-default-voice').value.trim(),
                voice_desc: document.getElementById('char-voice-desc').value.trim(),
                reference_image: document.getElementById('char-image').value.trim()
            };
            // 收集多服装参考图：打开时有格子或保存时有格子才输出该键
            // （键缺失=未表态不动 DB；[]=显式清空）
            const multiImageList = document.getElementById('char-multi-image-list');
            const multiImageItems = multiImageList.querySelectorAll('[data-multi-char-image]');
            if (multiImageItems.length > 0 || multiImageList.dataset.openedWithVariants === '1') {
                data.reference_images = [];
                multiImageItems.forEach(item => {
                    const imgData = {
                        label: item.dataset.label || '默认',
                        url: item.dataset.url
                    };
                    if (item.dataset.id) {
                        imgData.id = item.dataset.id;
                    }
                    data.reference_images.push(imgData);
                });
            }
            return JSON.stringify(data, null, 2);
        }

        // 触发角色多图片上传
        function triggerCharMultiImageUpload() {
            const fileInput = document.getElementById('char-multi-image-file');
            fileInput.click();
        }

        // 处理角色多图片上传
        async function handleCharMultiImageUpload(event) {
            const file = event.target.files[0];
            if (!file) return;

            // 验证文件类型
            if (!file.type.startsWith('image/')) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_select_image_file') : (typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"));
                event.target.value = '';
                return;
            }

            // 验证文件大小（上限来自 server-config 动态配置）
            if (!checkImageFileSize(file)) {
                event.target.value = '';
                return;
            }

            const labelInput = document.getElementById('char-multi-image-label');
            const list = document.getElementById('char-multi-image-list');
            const label = labelInput.value.trim() || '服装';

            showInfo('正在上传图片...');

            const formData = new FormData();
            formData.append('file', file);
            formData.append('user_id', USER_ID);
            formData.append('world_id', WORLD_ID);
            formData.append('item_type', 1); // 1=character
            formData.append('auth_token', AUTH_TOKEN);

            try {
                const response = await fetch('/api/upload-image', {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: formData
                });

                const data = await response.json();
                if (data.success) {
                    addCharMultiImageItem(list, label, data.url, undefined);
                    labelInput.value = '';
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_image_uploaded') : '图片上传成功');
                } else {
                    showError(uploadErrorText(data.error));
                }
            } catch (error) {
                showError(uploadErrorText(error.message));
            }

            event.target.value = '';
        }

        function addCharMultiImageItem(container, label, url, imgId) {
            const wrapper = document.createElement('div');
            wrapper.dataset.multiCharImage = '';
            wrapper.dataset.id = imgId || '';
            wrapper.dataset.label = label;
            wrapper.dataset.url = url;
            wrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
            wrapper.innerHTML = `
                <img src="${escapeHtml(url)}" style="width:100%;height:100%;object-fit:cover;" onerror="this.style.display='none'" />
                <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
                <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除" data-i18n-title="title_delete">&times;</button>
            `;
            // 删除按钮 - 阻止冒泡
            wrapper.querySelector('button').addEventListener('click', (e) => {
                e.stopPropagation();
                wrapper.remove();
            });
            // 点击缩略图打开详情弹窗
            wrapper.addEventListener('click', () => {
                openOutfitDetailModal(wrapper);
            });
            container.appendChild(wrapper);
        }

        // ========== 多服装/造型详情弹窗 ==========
        let outfitDetailItems = [];  // 当前弹窗中的所有服装项
        let outfitDetailIndex = 0;   // 当前显示索引

        function openOutfitDetailModal(clickedWrapper) {
            const list = document.getElementById('char-multi-image-list');
            const allItems = list.querySelectorAll('[data-multi-char-image]');
            outfitDetailItems = [];
            let clickedIdx = 0;
            allItems.forEach((item, idx) => {
                outfitDetailItems.push({
                    label: item.dataset.label || '默认',
                    url: item.dataset.url
                });
                if (item === clickedWrapper) clickedIdx = idx;
            });
            if (outfitDetailItems.length === 0) return;
            outfitDetailIndex = clickedIdx;
            renderOutfitDetail();
            // 渲染缩略图
            renderOutfitThumbs();
            // 更新导航按钮状态
            updateOutfitNavButtons();
            document.getElementById('outfit-detail-modal').classList.add('show');
        }

        function closeOutfitDetailModal() {
            document.getElementById('outfit-detail-modal').classList.remove('show');
            outfitDetailItems = [];
            outfitDetailIndex = 0;
        }

        function renderOutfitDetail() {
            const item = outfitDetailItems[outfitDetailIndex];
            if (!item) return;
            document.getElementById('outfit-detail-image').src = item.url;
            document.getElementById('outfit-detail-label').textContent = item.label;
            document.getElementById('outfit-detail-title').textContent = item.label + ' - 服装/造型详情';
            // 更新缩略图高亮
            document.querySelectorAll('#outfit-detail-thumbs .outfit-thumb-item').forEach((thumb, idx) => {
                thumb.classList.toggle('active', idx === outfitDetailIndex);
            });
            updateOutfitNavButtons();
        }

        function renderOutfitThumbs() {
            const container = document.getElementById('outfit-detail-thumbs');
            container.innerHTML = '';
            if (outfitDetailItems.length <= 1) {
                container.style.display = 'none';
                return;
            }
            container.style.display = 'flex';
            outfitDetailItems.forEach((item, idx) => {
                const thumb = document.createElement('div');
                thumb.className = 'outfit-thumb-item' + (idx === outfitDetailIndex ? ' active' : '');
                thumb.innerHTML = `<img src="${escapeHtml(item.url)}" alt="${escapeHtml(item.label || '')}" onerror="this.style.display='none'" />`;
                thumb.addEventListener('click', () => {
                    outfitDetailIndex = idx;
                    renderOutfitDetail();
                });
                container.appendChild(thumb);
            });
        }

        function navigateOutfitDetail(direction) {
            const newIdx = outfitDetailIndex + direction;
            if (newIdx < 0 || newIdx >= outfitDetailItems.length) return;
            outfitDetailIndex = newIdx;
            renderOutfitDetail();
        }

        function updateOutfitNavButtons() {
            const prevBtn = document.getElementById('outfit-nav-prev');
            const nextBtn = document.getElementById('outfit-nav-next');
            if (outfitDetailItems.length <= 1) {
                prevBtn.style.display = 'none';
                nextBtn.style.display = 'none';
                return;
            }
            prevBtn.style.display = '';
            nextBtn.style.display = '';
            prevBtn.disabled = outfitDetailIndex === 0;
            nextBtn.disabled = outfitDetailIndex === outfitDetailItems.length - 1;
        }

        // 键盘左右切换支持
        document.addEventListener('keydown', (e) => {
            const modal = document.getElementById('outfit-detail-modal');
            if (!modal.classList.contains('show')) return;
            if (e.key === 'ArrowLeft') { e.preventDefault(); navigateOutfitDetail(-1); }
            if (e.key === 'ArrowRight') { e.preventDefault(); navigateOutfitDetail(1); }
            if (e.key === 'Escape') { closeOutfitDetailModal(); }
        });

        function collectLocationData() {
            const parentName = (document.getElementById('loc-parent').value || '').trim() || null;
            const data = {
                name: document.getElementById('loc-name').value.trim(),
                // 文件层主字段：父场景名称；parent_id 过渡期双写同名，同步时按名称解析
                parent_name: parentName,
                parent_id: parentName,
                description: document.getElementById('loc-description').value.trim(),
                reference_image: document.getElementById('loc-image').value.trim()
            };
            // 收集多角度参考图。写回以打开编辑器时的原始条目为底
            // （locationEditorOriginalRefImages）：删掉的格子按 url 去掉；若删的是
            // 对面图或对面半圈（|Δ|≥90°）的手传图，再去掉全部 scene_plate_t2i。
            // 留下的格子保留原始条目完整字段；本次新上传/资产库选入的格子按
            // label/angle/url/id 追加。空列表也要显式带 []——
            // PATCH /api/locations/{id} 是 exclude_unset 语义，省略字段会保留旧值，
            // 被删的对面图会继续被 find_reusable_plate 复用（2026-11-21 修复）。
            const refImageCells = [];
            document.querySelectorAll('#loc-multi-image-list [data-multi-loc-image]').forEach(item => {
                let raw = null;
                if (item.dataset.raw) {
                    try { raw = JSON.parse(item.dataset.raw); } catch (e) { raw = null; }
                }
                refImageCells.push({
                    label: item.dataset.label || '',
                    angle: item.dataset.angle || 'front',
                    url: item.dataset.url || '',
                    id: item.dataset.id || '',
                    raw: raw
                });
            });
            if (window.LocationRefImages) {
                data.reference_images = window.LocationRefImages.buildWritebackList(locationEditorOriginalRefImages, refImageCells);
            } else {
                // 模块缺失兜底：至少保留原始条目完整字段并恒输出列表（不做角度级删除）
                data.reference_images = refImageCells.map(item => {
                    if (item.raw) return item.raw;
                    const entry = { label: item.label, angle: item.angle, url: item.url };
                    if (item.id) entry.id = item.id;
                    return entry;
                });
            }
            return JSON.stringify(data, null, 2);
        }

        function collectPropData() {
            const data = {
                name: document.getElementById('prop-name').value.trim(),
                type: document.getElementById('prop-type').value.trim(),
                description: document.getElementById('prop-description').value.trim(),
                reference_image: document.getElementById('prop-image').value.trim()
            };
            return JSON.stringify(data, null, 2);
        }

        function collectScriptData() {
            const now = new Date().toISOString();
            const data = {
                title: document.getElementById('script-title').value.trim(),
                episode_number: parseInt(document.getElementById('script-episode').value) || null,
                content: document.getElementById('script-content').value.trim(),
                create_time: document.getElementById('script-created').value || now,
                update_time: now
            };
            return JSON.stringify(data, null, 2);
        }

        function showWorldEditor(fileName, data) {
            console.log('showWorldEditor called with data:', data); // 调试日志
            data.story_type = normalizeStoryType(data.story_type);
            document.getElementById('edit-modal-title').textContent = `✏️ 编辑世界 - ${fileName}`;
            document.getElementById('world-edit-form').style.display = 'block';
            
            // 确保所有字段都有值，使用空字符串作为默认值
            document.getElementById('world-name').value = data.name || '';
            document.getElementById('world-user-id').value = data.user_id || USER_ID;
            document.getElementById('world-story-type').value = data.story_type;
            document.getElementById('world-description').value = data.description || '';
            document.getElementById('world-story-outline').value = data.story_outline || '';
            document.getElementById('world-visual-style').value = data.visual_style || '';
            document.getElementById('world-era-environment').value = data.era_environment || '';
            document.getElementById('world-color-language').value = data.color_language || '';
            document.getElementById('world-created').value = data.create_time || '';
            document.getElementById('world-updated').value = data.update_time || '';
        }

        function collectWorldData() {
            const now = new Date().toISOString();
            const data = {
                id: parseInt(WORLD_ID),
                name: document.getElementById('world-name').value.trim(),
                user_id: parseInt(document.getElementById('world-user-id').value) || parseInt(USER_ID),
                story_type: normalizeStoryType(document.getElementById('world-story-type').value),
                description: document.getElementById('world-description').value.trim(),
                story_outline: document.getElementById('world-story-outline').value.trim(),
                visual_style: document.getElementById('world-visual-style').value.trim(),
                era_environment: document.getElementById('world-era-environment').value.trim(),
                color_language: document.getElementById('world-color-language').value.trim(),
                create_time: document.getElementById('world-created').value || now,
                update_time: now
            };
            return JSON.stringify(data, null, 2);
        }

        // 缓存世界列表，用于侧边栏搜索
        let cachedWorlds = [];
        // 侧栏列表模式：active=正常 | deleted=已隐藏（接口参数仍是 visibility=deleted）
        let worldListMode = 'active';

        function updateWorldDeletedToggleUI() {
            const btn = document.getElementById('world-deleted-toggle');
            if (!btn) return;
            const label = worldListMode === 'deleted'
                ? (typeof window !== 'undefined' && window.t ? window.t('back_to_world_list') : '返回世界列表')
                : (typeof window !== 'undefined' && window.t ? window.t('view_deleted_worlds') : '查看已隐藏的世界');
            btn.innerHTML = `<span>${label}</span>`;
            btn.classList.toggle('active-mode', worldListMode === 'deleted');
        }

        function renderWorldList(worlds) {
            const worldList = document.getElementById('world-list');
            if (!worldList) return;
            const isDeletedMode = worldListMode === 'deleted';

            if (worlds.length === 0) {
                const searchInput = document.getElementById('world-search-input');
                const hasKeyword = searchInput && searchInput.value.trim();
                let emptyText;
                if (isDeletedMode) {
                    emptyText = hasKeyword
                        ? (typeof window !== 'undefined' && window.t ? window.t('no_deleted_worlds_found') : '未找到匹配的已隐藏世界')
                        : (typeof window !== 'undefined' && window.t ? window.t('no_deleted_worlds') : '暂无已隐藏的世界');
                } else {
                    emptyText = hasKeyword
                        ? (typeof window !== 'undefined' && window.t ? window.t('no_worlds_found') : '未找到匹配的世界')
                        : (typeof window !== 'undefined' && window.t ? window.t('no_worlds') : '暂无世界');
                }
                worldList.innerHTML = `<div class="world-empty">${emptyText}</div>`;
                return;
            }

            worldList.innerHTML = '';
            worlds.forEach(world => {
                const worldItem = document.createElement('div');
                worldItem.className = 'world-item'
                    + (world.id == WORLD_ID && !isDeletedMode ? ' active' : '')
                    + (isDeletedMode ? ' deleted' : '');

                const worldInfo = document.createElement('div');
                worldInfo.className = 'world-info';
                if (!isDeletedMode) {
                    worldInfo.onclick = () => switchWorld(world.id);
                }

                const worldName = document.createElement('div');
                worldName.className = 'world-name';
                worldName.textContent = world.name;
                worldInfo.appendChild(worldName);

                // 管理员查看他人世界时展示归属标记，便于区分
                const isOwnWorld = String(world.user_id) === String(USER_ID);
                if (isAdminUser() && !isOwnWorld) {
                    const ownerTag = document.createElement('div');
                    ownerTag.className = 'world-owner-tag';
                    const ownerName = String(world.owner_nickname || '').trim();
                    ownerTag.textContent = window.t
                        ? window.t('world_owner_badge', { name: ownerName || String(world.user_id) })
                        : `${ownerName || ('用户' + world.user_id)} 创建`;
                    worldInfo.appendChild(ownerTag);
                }

                if (world.description) {
                    const worldDesc = document.createElement('div');
                    worldDesc.className = 'world-desc';
                    worldDesc.textContent = world.description;
                    worldInfo.appendChild(worldDesc);
                }

                const worldActions = document.createElement('div');
                worldActions.className = 'world-actions';

                if (isDeletedMode) {
                    const restoreBtn = document.createElement('button');
                    restoreBtn.className = 'world-restore-btn';
                    restoreBtn.title = window.t ? window.t('restore_world') : '恢复显示';
                    restoreBtn.onclick = (e) => {
                        e.stopPropagation();
                        restoreWorld(world.id, world.name);
                    };
                    restoreBtn.innerHTML = `
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <polyline points="1 4 1 10 7 10"/>
                            <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/>
                        </svg>
                    `;
                    worldActions.appendChild(restoreBtn);
                } else {
                    const editBtn = document.createElement('button');
                    editBtn.className = 'world-edit-btn';
                    editBtn.title = '编辑世界';
                    editBtn.onclick = (e) => {
                        e.stopPropagation();
                        showEditWorldModal(world.id, world.name, world.description || '', world.story_type);
                    };
                    editBtn.innerHTML = `
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>
                            <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>
                        </svg>
                    `;

                    const hideBtn = document.createElement('button');
                    hideBtn.className = 'world-hide-btn';
                    hideBtn.title = window.t ? window.t('hide_world') : '隐藏世界';
                    hideBtn.onclick = (e) => {
                        e.stopPropagation();
                        hideWorld(world.id, world.name);
                    };
                    hideBtn.innerHTML = `
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <rect x="2" y="3" width="20" height="5" rx="1"/>
                            <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/>
                            <path d="M10 12h4"/>
                        </svg>
                    `;

                    worldActions.appendChild(editBtn);
                    worldActions.appendChild(hideBtn);

                    // 管理员可永久删除自己或他人的世界（物理删除，区别于「隐藏」）
                    if (isAdminUser()) {
                        const deleteBtn = document.createElement('button');
                        deleteBtn.className = 'world-delete-btn';
                        deleteBtn.title = window.t ? window.t('delete_world_admin') : '永久删除（管理员）';
                        deleteBtn.onclick = (e) => {
                            e.stopPropagation();
                            adminDeleteWorld(world.id, world.name);
                        };
                        deleteBtn.innerHTML = `
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <polyline points="3 6 5 6 21 6"/>
                                <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
                                <path d="M10 11l4 4M14 11l-4 4"/>
                                <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>
                            </svg>
                        `;
                        worldActions.appendChild(deleteBtn);
                    }
                }

                worldItem.appendChild(worldInfo);
                worldItem.appendChild(worldActions);
                worldList.appendChild(worldItem);
            });
        }

        function filterWorlds(keyword) {
            const normalized = (keyword || '').toLowerCase().trim();
            if (!normalized) {
                renderWorldList(cachedWorlds);
                return;
            }
            const filtered = cachedWorlds.filter(world => {
                const name = (world.name || '').toLowerCase();
                const desc = (world.description || '').toLowerCase();
                return name.includes(normalized) || desc.includes(normalized);
            });
            renderWorldList(filtered);
        }

        function bindWorldSearchEvents() {
            const searchInput = document.getElementById('world-search-input');
            const clearBtn = document.getElementById('world-search-clear');
            if (!searchInput) return;

            searchInput.addEventListener('input', (e) => {
                filterWorlds(e.target.value);
                if (clearBtn) {
                    clearBtn.style.display = e.target.value ? 'flex' : 'none';
                }
            });

            if (clearBtn) {
                clearBtn.addEventListener('click', () => {
                    searchInput.value = '';
                    filterWorlds('');
                    clearBtn.style.display = 'none';
                    searchInput.focus();
                });
            }
            updateWorldDeletedToggleUI();
        }

        async function loadUserWorlds() {
            try {
                const visibility = worldListMode === 'deleted' ? 'deleted' : 'active';
                // 仅共享空间模式下管理员才拉取全部用户的世界（后端独立空间模式同样会强制回退 user 范围）
                const scopeParam = (isAdminUser() && isSharedSpace) ? '&scope=all' : '';
                const response = await fetch(
                    `/api/worlds?page=1&page_size=100&visibility=${encodeURIComponent(visibility)}${scopeParam}`,
                    {
                        headers: {
                            'Authorization': AUTH_TOKEN,
                            'X-User-Id': USER_ID
                        }
                    }
                );
                const data = await response.json();

                // URL 带他人 user_id 时 X-User-Id 头与登录身份不一致 → 401/403
                // user_mismatch。不接 checkTokenExpired 会只显示「加载失败」，
                // 用户停在无权页面无法自愈。
                if (checkTokenExpired(data, response)) {
                    return;
                }

                // 兼容后端返回格式: {code: 0, data: {data: [...]}}
                const worlds = data.data?.data || data.worlds || [];
                if (data.code === 0 || data.success) {
                    cachedWorlds = worlds;
                    // 应用当前搜索关键字过滤（如果有）
                    const searchInput = document.getElementById('world-search-input');
                    filterWorlds(searchInput ? searchInput.value : '');
                } else {
                    cachedWorlds = [];
                    document.getElementById('world-list').innerHTML = '<div class="world-empty">加载失败</div>';
                }
                updateWorldDeletedToggleUI();
            } catch (error) {
                console.error('加载世界列表失败:', error);
                cachedWorlds = [];
                document.getElementById('world-list').innerHTML = '<div class="world-empty">加载失败</div>';
            }
        }

        async function toggleDeletedWorldsView() {
            worldListMode = worldListMode === 'deleted' ? 'active' : 'deleted';
            updateWorldDeletedToggleUI();
            // 切换模式时清空搜索，避免两套列表关键字串味
            const searchInput = document.getElementById('world-search-input');
            const clearBtn = document.getElementById('world-search-clear');
            if (searchInput) searchInput.value = '';
            if (clearBtn) clearBtn.style.display = 'none';
            await loadUserWorlds();
        }

        async function hideWorld(worldId, worldName) {
            const confirmMsg = window.t
                ? window.t('confirm_hide_world', { name: worldName || '' })
                : `确定隐藏世界「${worldName || ''}」吗？隐藏后不会出现在列表中，可在「已隐藏的世界」中恢复。数据不会丢失。`;
            if (!confirm(confirmMsg)) return;

            try {
                const response = await fetch(`/api/worlds/${worldId}/hide`, {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const data = await response.json();
                if (data.code === 0 || data.success) {
                    showSuccess(
                        window.t
                            ? window.t('success_world_hidden', { name: worldName || '' })
                            : `✓ 世界「${worldName || ''}」已隐藏`
                    );
                    // 隐藏当前正在使用的世界 → 退出到未选世界状态
                    if (String(worldId) === String(WORLD_ID)) {
                        let newUrl = `${window.location.pathname}?user_id=${USER_ID}`;
                        if (WORKFLOW_ID) {
                            newUrl += `&workflow_id=${WORKFLOW_ID}`;
                        }
                        window.location.href = newUrl;
                        return;
                    }
                    await loadUserWorlds();
                } else {
                    const errorText = readApiErrorText(data);
                    showError(
                        window.t
                            ? window.t('error_hide_world_failed', { error: errorText })
                            : (typeof window !== 'undefined' && window.t ? window.t("legacy_ee0430dc7e76", { value0: errorText }) : `隐藏世界失败: ${errorText}`)
                    );
                }
            } catch (error) {
                console.error('隐藏世界失败:', error);
                showError(
                    window.t
                        ? window.t('error_hide_world_failed', { error: error.message })
                        : (typeof window !== 'undefined' && window.t ? window.t("legacy_ee0430dc7e76", { value0: error.message }) : `隐藏世界失败: ${error.message}`)
                );
            }
        }

        // 管理员硬删除世界（含自己的；世界下仍有角色/场景/道具时后端会拒绝）
        async function adminDeleteWorld(worldId, worldName) {
            const confirmMsg = window.t
                ? window.t('confirm_delete_world_admin', { name: worldName || '' })
                : `【管理员操作】确定永久删除世界「${worldName || ''}」吗？\n\n该操作将物理删除世界记录，不可恢复；世界下仍存在角色、场景或道具时会被拒绝。`;
            if (!confirm(confirmMsg)) return;

            try {
                const response = await fetch(`/api/worlds/${worldId}`, {
                    method: 'DELETE',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const data = await response.json();
                if (data.code === 0 || data.success) {
                    showSuccess(
                        window.t
                            ? window.t('success_world_deleted', { name: worldName || '' })
                            : `✓ 世界「${worldName || ''}」已删除`
                    );
                    // 删除的是当前正在使用的世界 → 退出到未选世界状态
                    if (String(worldId) === String(WORLD_ID)) {
                        let newUrl = `${window.location.pathname}?user_id=${USER_ID}`;
                        if (WORKFLOW_ID) {
                            newUrl += `&workflow_id=${WORKFLOW_ID}`;
                        }
                        window.location.href = newUrl;
                        return;
                    }
                    await loadUserWorlds();
                } else {
                    const errorText = readApiErrorText(data);
                    showError(
                        window.t
                            ? window.t('error_delete_world_failed', { error: errorText })
                            : (typeof window !== 'undefined' && window.t ? window.t("legacy_a541dcb7b305", { value0: errorText }) : `删除世界失败: ${errorText}`)
                    );
                }
            } catch (error) {
                console.error('删除世界失败:', error);
                showError(
                    window.t
                        ? window.t('error_delete_world_failed', { error: error.message })
                        : (typeof window !== 'undefined' && window.t ? window.t("legacy_a541dcb7b305", { value0: error.message }) : `删除世界失败: ${error.message}`)
                );
            }
        }

        async function restoreWorld(worldId, worldName) {
            try {
                const response = await fetch(`/api/worlds/${worldId}/restore`, {
                    method: 'POST',
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const data = await response.json();
                if (data.code === 0 || data.success) {
                    showSuccess(
                        window.t
                            ? window.t('success_world_restored', { name: worldName || '' })
                            : `✓ 世界「${worldName || ''}」已恢复显示`
                    );
                    await loadUserWorlds();
                } else {
                    const msg = readApiErrorText(data);
                    showError(
                        window.t
                            ? window.t('error_restore_world_failed', { error: msg })
                            : (typeof window !== 'undefined' && window.t ? window.t("legacy_e8146bff552f", { value0: msg }) : `恢复世界失败: ${msg}`)
                    );
                }
            } catch (error) {
                console.error('恢复世界失败:', error);
                showError(
                    window.t
                        ? window.t('error_restore_world_failed', { error: error.message })
                        : (typeof window !== 'undefined' && window.t ? window.t("legacy_e8146bff552f", { value0: error.message }) : `恢复世界失败: ${error.message}`)
                );
            }
        }

        function toggleWorldSidebar() {
            const sidebar = document.getElementById('world-sidebar');
            const overlay = document.getElementById('world-sidebar-overlay');
            sidebar.classList.toggle('open');
            overlay.classList.toggle('active');
        }

        function switchWorld(worldId) {
            if (worldId == WORLD_ID) {
                toggleWorldSidebar();
                return;
            }
            
            // auth_token 已在 localStorage 中，无需通过 URL 传递
            // 保留workflow_id参数，确保切换世界后仍能跳转到制作工坊
            let newUrl = `${window.location.pathname}?user_id=${USER_ID}&world_id=${worldId}`;
            if (WORKFLOW_ID) {
                newUrl += `&workflow_id=${WORKFLOW_ID}`;
            }
            window.location.href = newUrl;
        }

        async function loadCurrentWorldName() {
            try {
                const response = await fetch('/api/worlds?page=1&page_size=100', {
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const data = await response.json();
                
                // 兼容后端返回格式: {code: 0, data: {data: [...]}}
                const worlds = data.data?.data || data.worlds || [];
                if (data.code === 0 || data.success) {
                    const currentWorld = worlds.find(w => w.id == WORLD_ID);
                    const worldNameDisplay = document.getElementById('world-name-display');
                    
                    if (currentWorld && worldNameDisplay) {
                        worldNameDisplay.textContent = currentWorld.name;
                    } else if (worldNameDisplay) {
                        worldNameDisplay.textContent = '';
                    }
                }
            } catch (error) {
                console.error('加载世界名称失败:', error);
                const worldNameDisplay = document.getElementById('world-name-display');
                if (worldNameDisplay) {
                    worldNameDisplay.textContent = '';
                }
            }
        }

        // 新建世界相关函数
        // 「新建世界」弹窗行内错误：模态框会遮挡聊天区，showError 写入 #chat-messages 时用户看不到，
        // 因此重名/失败等提示改为直接在弹窗内输入框下方展示，并标红聚焦。
        function showNewWorldFormError(message) {
            const nameInput = document.getElementById('new-world-name');
            const errorEl = document.getElementById('new-world-error');
            if (errorEl) {
                errorEl.textContent = message || '创建失败';
                errorEl.style.display = 'block';
            }
            if (nameInput) {
                nameInput.style.borderColor = '#ef4444';
                nameInput.focus();
            }
        }

        function clearNewWorldFormError() {
            const nameInput = document.getElementById('new-world-name');
            const errorEl = document.getElementById('new-world-error');
            if (errorEl && errorEl.style.display !== 'none') {
                errorEl.style.display = 'none';
                errorEl.textContent = '';
            }
            if (nameInput) {
                nameInput.style.borderColor = '';
            }
        }

        function showNewWorldModal() {
            document.getElementById('new-world-name').value = '';
            document.getElementById('new-world-description').value = '';
            document.getElementById('new-world-story-type').value = 'dialogue';
            // 世界描述默认折叠，需用户点击后再编辑
            const descSection = document.getElementById('new-world-desc-section');
            const toggleBtn = document.getElementById('toggle-new-world-desc-btn');
            if (descSection) descSection.style.display = 'none';
            if (toggleBtn) {
                toggleBtn.textContent = window.t ? window.t('expand_world_desc') : '展开填写世界描述（可选）';
            }
            clearNewWorldFormError();
            document.getElementById('new-world-modal').classList.add('show');
            document.getElementById('new-world-name').focus();
        }

        function toggleNewWorldDescSection() {
            const section = document.getElementById('new-world-desc-section');
            const btn = document.getElementById('toggle-new-world-desc-btn');
            if (!section || !btn) return;
            const isHidden = section.style.display === 'none' || !section.style.display;
            if (isHidden) {
                section.style.display = 'block';
                btn.textContent = window.t ? window.t('collapse_world_desc') : '收起世界描述';
                const ta = document.getElementById('new-world-description');
                if (ta) ta.focus();
            } else {
                section.style.display = 'none';
                btn.textContent = window.t ? window.t('expand_world_desc') : '展开填写世界描述（可选）';
            }
        }

        function closeNewWorldModal() {
            clearNewWorldFormError();
            document.getElementById('new-world-modal').classList.remove('show');
        }

        async function createNewWorld() {
            const name = document.getElementById('new-world-name').value.trim();
            const description = document.getElementById('new-world-description').value.trim();
            const storyType = normalizeStoryType(document.getElementById('new-world-story-type').value);

            if (!name) {
                showNewWorldFormError(typeof window !== 'undefined' && window.t ? window.t('error_enter_world_name') : '请输入世界名称');
                return;
            }

            clearNewWorldFormError();
            const createBtn = document.querySelector('#new-world-modal .btn-primary');
            const originText = createBtn ? createBtn.textContent : '';
            if (createBtn) { createBtn.disabled = true; createBtn.textContent = '创建中...'; }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_creating_world') : '正在创建世界...');
                const response = await fetch('/api/worlds', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${AUTH_TOKEN}`,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        name: name,
                        description: description,
                        story_type: storyType
                    })
                });

                const data = await response.json().catch(() => ({}));
                if (data.code === 0) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_world_created_detail', {name: name}) : `✓ 世界 "${name}" 创建成功！`);
                    closeNewWorldModal();
                    // 新建世界一定出现在正常列表；若当前在「已隐藏」视图则切回
                    worldListMode = 'active';
                    updateWorldDeletedToggleUI();
                    await loadUserWorlds();
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_world_created') : '世界创建完成');

                    // 自动选中新创建的世界
                    if (data.data && data.data.id) {
                        switchWorld(data.data.id);
                    }
                } else {
                    // 后端业务错误（含重名「该世界已经存在，请选择其他名称」）原样透传，行内展示
                    const fallback = window.t ? window.t('error_unknown') : '未知错误';
                    showNewWorldFormError(data.message || fallback);
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_create_failed') : '创建失败');
                }
            } catch (error) {
                showNewWorldFormError(error && error.message ? error.message : '网络异常，创建世界失败');
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_create_failed') : '创建失败');
            } finally {
                if (createBtn) { createBtn.disabled = false; createBtn.textContent = originText || '创建世界'; }
            }
        }

        // 用户修正名称后，及时清除行内错误（避免红框/红字残留）
        (function bindNewWorldErrorClear() {
            const nameInput = document.getElementById('new-world-name');
            if (nameInput) nameInput.addEventListener('input', clearNewWorldFormError);
        })();

        // 新建剧本相关函数
        let existingEpisodes = []; // 缓存已有集数

        function showNewScriptModal() {
            document.getElementById('new-script-title').value = '';
            document.getElementById('new-script-episode').value = '';
            document.getElementById('new-script-content').value = '';
            const hint = document.getElementById('episode-hint');
            hint.style.display = 'none';
            hint.textContent = '';
            // 加载已有集数列表用于校验
            fetchExistingEpisodes();
            document.getElementById('new-script-modal').classList.add('show');
            document.getElementById('new-script-title').focus();
        }

        function closeNewScriptModal() {
            document.getElementById('new-script-modal').classList.remove('show');
        }

        async function fetchExistingEpisodes() {
            try {
                const response = await fetch(`/api/scripts-files?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                const scripts = data.scripts || data.data?.data || [];
                existingEpisodes = scripts
                    .map(s => parseInt(s.episode_number))
                    .filter(n => !isNaN(n));
            } catch (e) {
                console.warn('获取已有剧本集数失败:', e);
                existingEpisodes = [];
            }
        }

        function checkEpisodeDuplicate() {
            const episodeInput = document.getElementById('new-script-episode');
            const hint = document.getElementById('episode-hint');
            const value = parseInt(episodeInput.value);

            if (!episodeInput.value) {
                hint.style.display = 'none';
                hint.textContent = '';
                return;
            }

            if (isNaN(value) || value < 1) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = '集数必须为正整数';
                return;
            }

            if (existingEpisodes.includes(value)) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = `第 ${value} 集已存在，请选择其他集数`;
            } else {
                hint.style.display = 'block';
                hint.style.color = 'var(--success-color, #27ae60)';
                hint.textContent = `第 ${value} 集可用`;
            }
        }

        async function createNewScript() {
            const title = document.getElementById('new-script-title').value.trim();
            const episodeValue = document.getElementById('new-script-episode').value;
            const content = document.getElementById('new-script-content').value.trim();
            const episode = parseInt(episodeValue);

            if (!title) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_enter_script_title') : (typeof window !== 'undefined' && window.t ? window.t("legacy_4dcf57501e80") : "请输入剧本标题"));
                return;
            }
            const scriptTitleLabel = window.t ? window.t('label_script_title') : '剧本标题';
            if (!validateEntityName(title, scriptTitleLabel)) return;
            if (!episodeValue || isNaN(episode) || episode < 1) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_invalid_episode_num') : (typeof window !== 'undefined' && window.t ? window.t("legacy_8a39a0e4928a") : "请输入有效的集数（正整数）"));
                return;
            }
            if (existingEpisodes.includes(episode)) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_episode_exists', {episode: episode}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_94f72592d771", { value0: episode }) : `第 ${episode} 集已存在，请选择其他集数`));
                return;
            }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_creating_script') : '正在创建剧本...');
                const now = new Date().toISOString();
                const scriptData = JSON.stringify({
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    title: title,
                    episode_number: episode,
                    content: content || '',
                    create_time: now,
                    update_time: now
                }, null, 2);

                const response = await fetch(`/api/scripts-files/${encodeURIComponent(episode)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({
                        content: scriptData,
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        auth_token: AUTH_TOKEN
                    })
                });

                const data = await response.json();
                if (data.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_script_created_detail', {title: title, episode: episode}) : `✓ 剧本 "${title}"（第${episode}集）创建成功！`);
                    closeNewScriptModal();
                    await loadFiles('scripts');
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_script_created') : '剧本创建完成');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_create_script_failed', {error: data.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_5559f828a988") : "创建剧本失败: ") + (data.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_create_failed') : '创建失败');
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_create_script_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_5559f828a988") : "创建剧本失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_create_failed') : '创建失败');
            }
        }

        // ==================== 新建角色 ====================
        let existingCharacters = [];

        async function fetchExistingCharacters() {
            try {
                const response = await fetch(`/api/characters-files?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                const chars = data.characters || data.data?.data || [];
                existingCharacters = chars.map(c => c.name).filter(Boolean);
            } catch (e) {
                console.warn('获取已有角色列表失败:', e);
                existingCharacters = [];
            }
        }

        function checkCharacterNameDuplicate() {
            const nameInput = document.getElementById('new-char-name');
            const hint = document.getElementById('char-name-hint');
            const value = nameInput.value.trim();
            if (!value) { hint.style.display = 'none'; return; }
            const typeLabel = window.t ? window.t('label_character_name') : '角色名称';
            const nameError = getEntityNameValidationError(value, typeLabel);
            if (nameError) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = nameError;
                return;
            }
            if (existingCharacters.includes(value)) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = `角色"${value}"已存在，请使用其他名称`;
            } else {
                hint.style.display = 'block';
                hint.style.color = 'var(--success-color, #27ae60)';
                hint.textContent = `名称"${value}"可用`;
            }
        }

        function showNewCharacterModal() {
            ['new-char-name','new-char-age','new-char-identity'].forEach(id => document.getElementById(id).value = '');
            ['new-char-appearance','new-char-personality','new-char-behavior','new-char-other'].forEach(id => document.getElementById(id).value = '');
            const hint = document.getElementById('char-name-hint');
            hint.style.display = 'none'; hint.textContent = '';
            fetchExistingCharacters();
            document.getElementById('new-character-modal').classList.add('show');
            document.getElementById('new-char-name').focus();
            // 绑定实时校验
            document.getElementById('new-char-name').oninput = checkCharacterNameDuplicate;
        }

        function closeNewCharacterModal() {
            document.getElementById('new-character-modal').classList.remove('show');
        }

        async function createNewCharacter() {
            const name = document.getElementById('new-char-name').value.trim();
            if (!name) { showError(typeof window !== 'undefined' && window.t ? window.t('error_enter_character_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_089ccdbcd684") : "请输入角色名称")); return; }
            const characterNameLabel = window.t ? window.t('label_character_name') : '角色名称';
            if (!validateEntityName(name, characterNameLabel)) return;
            if (existingCharacters.includes(name)) { showError(typeof window !== 'undefined' && window.t ? window.t('error_character_exists', {name: name}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_00509de357a7", { value0: name }) : `角色"${name}"已存在`)); return; }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_creating_character') : '正在创建角色...');
                const now = new Date().toISOString();
                const data = {
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    name: name,
                    age: document.getElementById('new-char-age').value.trim(),
                    identity: document.getElementById('new-char-identity').value.trim(),
                    appearance: document.getElementById('new-char-appearance').value.trim(),
                    personality: document.getElementById('new-char-personality').value.trim(),
                    behavior: document.getElementById('new-char-behavior').value.trim(),
                    other_info: document.getElementById('new-char-other').value.trim(),
                    reference_image: '',
                    reference_images: [],
                    create_time: now,
                    update_time: now
                };
                const response = await fetch(`/api/characters-files/${encodeURIComponent(name)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({ content: JSON.stringify(data, null, 2), user_id: USER_ID, world_id: WORLD_ID, auth_token: AUTH_TOKEN })
                });
                const result = await response.json();
                if (result.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_character_created_detail', {name: name}) : `✓ 角色"${name}"创建成功！`);
                    closeNewCharacterModal();
                    await loadFiles('characters');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_create_character_failed', {error: result.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7b46d710925a") : "创建角色失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_create_character_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_7b46d710925a") : "创建角色失败: ") + error.message));
            }
        }

        // ==================== 新建场景 ====================
        let existingLocations = [];

        async function fetchExistingLocations() {
            try {
                const list = await fetchLocationJsonList();
                existingLocations = list.map((l) => l.name).filter(Boolean);
            } catch (e) {
                console.warn('获取已有场景列表失败:', e);
                existingLocations = [];
            }
        }

        function checkLocationNameDuplicate() {
            const nameInput = document.getElementById('new-loc-name');
            const hint = document.getElementById('loc-name-hint');
            const value = nameInput.value.trim();
            if (!value) { hint.style.display = 'none'; return; }
            const typeLabel = window.t ? window.t('label_scene_name') : '场景名称';
            const nameError = getEntityNameValidationError(value, typeLabel);
            if (nameError) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = nameError;
                return;
            }
            if (existingLocations.includes(value)) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = `场景"${value}"已存在，请使用其他名称`;
            } else {
                hint.style.display = 'block';
                hint.style.color = 'var(--success-color, #27ae60)';
                hint.textContent = `名称"${value}"可用`;
            }
        }

        async function showNewLocationModal() {
            document.getElementById('new-loc-name').value = '';
            document.getElementById('new-loc-description').value = '';
            const hint = document.getElementById('loc-name-hint');
            hint.style.display = 'none'; hint.textContent = '';
            await fetchExistingLocations();
            await loadTopLevelParentOptions(document.getElementById('new-loc-parent'), {
                selectedParentName: '',
            });
            document.getElementById('new-location-modal').classList.add('show');
            document.getElementById('new-loc-name').focus();
            document.getElementById('new-loc-name').oninput = checkLocationNameDuplicate;
        }

        function closeNewLocationModal() {
            document.getElementById('new-location-modal').classList.remove('show');
        }

        async function createNewLocation() {
            const name = document.getElementById('new-loc-name').value.trim();
            if (!name) { showError(typeof window !== 'undefined' && window.t ? window.t('error_enter_scene_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_6ee935a6956c") : "请输入场景名称")); return; }
            const locationNameLabel = window.t ? window.t('label_scene_name') : '场景名称';
            if (!validateEntityName(name, locationNameLabel)) return;
            if (existingLocations.includes(name)) { showError(typeof window !== 'undefined' && window.t ? window.t('error_scene_exists', {name: name}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_2dd2099cd171", { value0: name }) : `场景"${name}"已存在`)); return; }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_creating_scene') : '正在创建场景...');
                const now = new Date().toISOString();
                const parentName = (document.getElementById('new-loc-parent').value || '').trim() || null;
                const data = {
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    name: name,
                    parent_name: parentName,
                    parent_id: parentName,
                    description: document.getElementById('new-loc-description').value.trim(),
                    reference_image: '',
                    reference_images: [],
                    create_time: now,
                    update_time: now
                };
                const response = await fetch(`/api/locations-files/${encodeURIComponent(name)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({ content: JSON.stringify(data, null, 2), user_id: USER_ID, world_id: WORLD_ID, auth_token: AUTH_TOKEN })
                });
                const result = await response.json();
                if (result.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_scene_created_detail', {name: name}) : `✓ 场景"${name}"创建成功！`);
                    closeNewLocationModal();
                    await loadFiles('locations');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_create_scene_failed', {error: result.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d66c0c627048") : "创建场景失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_create_scene_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d66c0c627048") : "创建场景失败: ") + error.message));
            }
        }

        // ==================== 新建道具 ====================
        let existingProps = [];

        async function fetchExistingProps() {
            try {
                const response = await fetch(`/api/props-files?user_id=${USER_ID}&world_id=${WORLD_ID}&raw_json=true`, {
                    headers: { 'Authorization': `Bearer ${AUTH_TOKEN}` }
                });
                const data = await response.json();
                const props = data.props || data.data?.data || [];
                existingProps = props.map(p => p.name).filter(Boolean);
            } catch (e) {
                console.warn('获取已有道具列表失败:', e);
                existingProps = [];
            }
        }

        function checkPropNameDuplicate() {
            const nameInput = document.getElementById('new-prop-name');
            const hint = document.getElementById('prop-name-hint');
            const value = nameInput.value.trim();
            if (!value) { hint.style.display = 'none'; return; }
            if (existingProps.includes(value)) {
                hint.style.display = 'block';
                hint.style.color = 'var(--error-color, #e74c3c)';
                hint.textContent = `道具"${value}"已存在，请使用其他名称`;
            } else {
                hint.style.display = 'block';
                hint.style.color = 'var(--success-color, #27ae60)';
                hint.textContent = `名称"${value}"可用`;
            }
        }

        function showNewPropModal() {
            ['new-prop-name','new-prop-type'].forEach(id => document.getElementById(id).value = '');
            document.getElementById('new-prop-description').value = '';
            const hint = document.getElementById('prop-name-hint');
            hint.style.display = 'none'; hint.textContent = '';
            fetchExistingProps();
            document.getElementById('new-prop-modal').classList.add('show');
            document.getElementById('new-prop-name').focus();
            document.getElementById('new-prop-name').oninput = checkPropNameDuplicate;
        }

        function closeNewPropModal() {
            document.getElementById('new-prop-modal').classList.remove('show');
        }

        async function createNewProp() {
            const name = document.getElementById('new-prop-name').value.trim();
            if (!name) { showError(typeof window !== 'undefined' && window.t ? window.t('error_enter_prop_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_0a4c1ff9c251") : "请输入道具名称")); return; }
            if (existingProps.includes(name)) { showError(typeof window !== 'undefined' && window.t ? window.t('error_prop_exists', {name: name}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_d8778a823153", { value0: name }) : `道具"${name}"已存在`)); return; }

            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_creating_prop') : '正在创建道具...');
                const now = new Date().toISOString();
                const data = {
                    user_id: USER_ID,
                    world_id: WORLD_ID,
                    name: name,
                    type: document.getElementById('new-prop-type').value.trim(),
                    description: document.getElementById('new-prop-description').value.trim(),
                    reference_image: '',
                    create_time: now,
                    update_time: now
                };
                const response = await fetch(`/api/props-files/${encodeURIComponent(name)}?user_id=${USER_ID}&world_id=${WORLD_ID}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${AUTH_TOKEN}` },
                    body: JSON.stringify({ content: JSON.stringify(data, null, 2), user_id: USER_ID, world_id: WORLD_ID, auth_token: AUTH_TOKEN })
                });
                const result = await response.json();
                if (result.success) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_prop_created_detail', {name: name}) : `✓ 道具"${name}"创建成功！`);
                    closeNewPropModal();
                    await loadFiles('props');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_create_prop_failed', {error: result.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_1ef1103dca66") : "创建道具失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_create_prop_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_1ef1103dca66") : "创建道具失败: ") + error.message));
            }
        }

        // 编辑世界相关函数
        function showEditWorldModal(worldId, worldName, worldDescription = '', storyType = 'dialogue') {
            currentEditWorld.id = worldId;
            currentEditWorld.name = worldName;
            currentEditWorld.description = worldDescription;
            currentEditWorld.story_type = normalizeStoryType(storyType);
            
            document.getElementById('edit-world-name').value = worldName;
            document.getElementById('edit-world-description').value = worldDescription;
            document.getElementById('edit-world-story-type').value = currentEditWorld.story_type;
            document.getElementById('edit-world-modal').classList.add('show');
            document.getElementById('edit-world-name').focus();
        }

        function closeEditWorldModal() {
            document.getElementById('edit-world-modal').classList.remove('show');
            currentEditWorld = { id: '', name: '', description: '', story_type: 'dialogue' };
        }

        function openComputingPowerLogsModal() {
            if (!AUTH_TOKEN) {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_auth_missing') : '缺少认证信息', 'error');
                return;
            }
            
            const modal = document.getElementById('computing-power-logs-modal');
            const iframe = document.getElementById('computing-power-logs-iframe');
            
            // iframe 与父页面同源，共享 localStorage，无需通过 URL 传递 auth_token
            iframe.src = `/computing_power_logs.html`;
            
            modal.classList.add('show');
        }

        function closeComputingPowerLogsModal() {
            const modal = document.getElementById('computing-power-logs-modal');
            const iframe = document.getElementById('computing-power-logs-iframe');
            
            // 关闭时清空 iframe src
            iframe.src = '';
            
            modal.classList.remove('show');
        }

        // 打开算力充值弹窗（与首页相同：算力直付 + 月度订阅）
        async function handleRechargeClick() {
            if (window.RechargeCenter && typeof window.RechargeCenter.open === 'function') {
                await window.RechargeCenter.open({
                    onPaid: function () {
                        if (typeof loadComputingPower === 'function') loadComputingPower();
                    }
                });
                return;
            }
            // 检查是否本地模式
            try {
                const response = await fetch('/api/system/server-config');
                const data = await response.json();
                if (data.data && data.data.is_local) {
                    alert(typeof window !== 'undefined' && window.t ? window.t('alert_cloud_only_payment') : (typeof window !== 'undefined' && window.t ? window.t("legacy_df9de02d65ad") : "只有云端环境才能开启二维码支付。本地模式下，管理员用户请进入后台增加算力，非管理员用户请通知管理员。"));
                    return;
                }
            } catch (e) {
                console.error('获取配置失败:', e);
            }

            // 显示充值弹窗
            const modal = document.getElementById('recharge-power-modal');
            modal.classList.add('show');

            // 加载充值套餐
            loadRechargePackages();
        }

        // 关闭充值弹窗
        function closeRechargeModal() {
            const modal = document.getElementById('recharge-power-modal');
            modal.classList.remove('show');
        }

        // 加载充值套餐
        async function loadRechargePackages() {
            const body = document.getElementById('rechargeModalBody');
            body.innerHTML = '<div style="text-align: center; padding: 40px;"><div class="loading-spinner"></div><p style="margin-top: 16px; color: #6b7280;">加载套餐中...</p></div>';

            try {
                // token 走 Authorization 头，不再拼进 URL（防 Referer/日志/历史记录泄漏）
                const authToken = localStorage.getItem('auth_token') || '';
                const reqHeaders = authToken ? { 'Authorization': `Bearer ${authToken}` } : {};
                const response = await fetch('/api/recharge/packages', { headers: reqHeaders });
                const data = await response.json();

                if (data.packages && data.packages.length > 0) {
                    let html = '<div style="display: flex; flex-direction: column; gap: 12px;">';
                    data.packages.forEach(pkg => {
                        // 优先展示扣邀请佣金后的实际到账算力（与 index.html / 后端 settle 口径一致）
                        const power = Number(pkg.granted_computing_power ?? pkg.computing_power) || 0;
                        const price = Number(pkg.price) || 0;
                        const unit = power > 0 ? (price / power * 100).toFixed(2) : '--';
                        html += `
                            <div class="package-item" data-pkg-id="${pkg.package_id}" data-pkg-desc="${escapeHtml(pkg.description || '')}" data-pkg-power="${power}" data-pkg-price="${price}" onclick="selectRechargePackage(Number(this.dataset.pkgId), this.dataset.pkgDesc, Number(this.dataset.pkgPower), Number(this.dataset.pkgPrice))" style="padding: 16px; border: 1px solid #e5e7eb; border-radius: 8px; cursor: pointer; transition: all 0.2s;">
                                <div style="display: flex; justify-content: space-between; align-items: center;">
                                    <div>
                                        <div style="font-weight: 600; color: #0f172a;">${escapeHtml(pkg.description)}</div>
                                        <div style="font-size: 12px; color: #6b7280; margin-top: 4px;">${power} 算力</div>
                                    </div>
                                    <div style="text-align: right;">
                                        <div style="font-size: 20px; font-weight: 600; color: #ef4444;">¥${price}</div>
                                        <div style="font-size: 11px; color: #9ca3af;">${unit}元/百算力</div>
                                    </div>
                                </div>
                            </div>
                        `;
                    });
                    html += '</div>';
                    body.innerHTML = html;
                } else {
                    body.innerHTML = '<div style="text-align: center; padding: 40px; color: #6b7280;">暂无可用套餐</div>';
                }
            } catch (e) {
                console.error('加载充值套餐失败:', e);
                body.innerHTML = '<div style="text-align: center; padding: 40px; color: #ef4444;">加载失败，请重试</div>';
            }
        }

        // 选择充值套餐
        async function selectRechargePackage(packageId, description, computingPower, price) {
            const body = document.getElementById('rechargeModalBody');
            body.innerHTML = `
                <div style="text-align: center; margin-bottom: 20px;">
                    <div style="font-size: 16px; font-weight: 600; color: #0f172a;">${description}</div>
                    <div style="font-size: 14px; color: #6b7280; margin-top: 8px;">${computingPower} 算力 - ¥${price}</div>
                </div>
                <div id="rechargeQrCode" style="text-align: center; padding: 20px;">
                    <div class="loading-spinner"></div>
                    <p style="margin-top: 16px; color: #6b7280;">正在生成支付二维码...</p>
                </div>
            `;

            try {
                // 获取用户 IP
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
                        user_id: USER_ID,
                        package_id: packageId,
                        auth_token: AUTH_TOKEN,
                        is_wechat_browser: false,
                        payment_ip: paymentIp
                    })
                });

                const data = await response.json();
                if (data.code_url) {
                    // 使用 QR Server API 将 weixin:// 协议转换为二维码图片
                    const qrCodeUrl = window.buildPaymentQrUrl(data.code_url, 200);
                    body.innerHTML = `
                        <div style="text-align: center;">
                            <div style="font-weight: 600; font-size: 14px; margin-bottom: 16px;">请使用微信扫码完成支付</div>
                            <div style="background: #fff; padding: 12px; border-radius: 12px; display: inline-block;">
                                <img src="${qrCodeUrl}" alt="微信支付二维码" style="width: 200px; height: 200px;" />
                            </div>
                            <div style="font-size: 12px; color: #6b7280; margin-top: 16px; line-height: 1.6;">
                                请打开微信"扫一扫"完成支付<br/>
                                如果已支付，请稍等片刻系统会自动到账
                            </div>
                            <div style="margin-top: 16px;">
                                <button class="btn btn-secondary" onclick="loadRechargePackages()" data-i18n="btn_return_select_package">返回选择套餐</button>
                            </div>
                        </div>
                    `;
                } else {
                    throw new Error(data.error || '创建支付订单失败');
                }
            } catch (e) {
                console.error('创建支付订单失败:', e);
                body.innerHTML = `
                    <div style="text-align: center; padding: 20px;">
                        <p style="color: #ef4444; margin-bottom: 16px;">${escapeHtml(e.message)}</p>
                        <button class="btn btn-secondary" onclick="loadRechargePackages()">返回选择套餐</button>
                    </div>
                `;
            }
        }

        async function saveEditedWorld() {
            const name = document.getElementById('edit-world-name').value.trim();
            const description = document.getElementById('edit-world-description').value.trim();
            const storyType = normalizeStoryType(document.getElementById('edit-world-story-type').value);
            
            if (!name) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_enter_world_name') : (typeof window !== 'undefined' && window.t ? window.t("legacy_3849087dffef") : "请输入世界名称"));
                return;
            }
            
            if (!currentEditWorld.id) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_invalid_world_id') : (typeof window !== 'undefined' && window.t ? window.t("legacy_e1f54c308047") : "无效的世界ID"));
                return;
            }
            
            try {
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_saving_world') : '正在保存世界信息...');
                const response = await fetch(`/api/worlds/${currentEditWorld.id}`, {
                    method: 'PUT',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${AUTH_TOKEN}`,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({
                        name: name,
                        description: description,
                        story_type: storyType
                    })
                });

                const data = await response.json().catch(() => ({}));
                if (data.code === 0) {
                    showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_world_updated_detail', {name: name}) : `✓ 世界 "${name}" 更新成功！`);
                    closeEditWorldModal();
                    await loadUserWorlds();
                    await loadCurrentWorldName();
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_world_updated') : '世界信息已更新');
                } else {
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_update_world_failed', {error: data.message || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_4e255e558615") : "更新世界失败: ") + (data.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_update_failed') : '更新失败');
                }
            } catch (error) {
                showError((typeof window !== 'undefined' && window.t ? window.t('error_update_world_failed', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_4e255e558615") : "更新世界失败: ") + error.message));
                updateStatus(typeof window !== 'undefined' && window.t ? window.t('status_update_failed') : '更新失败');
            }
        }

        // 键盘事件处理
        document.addEventListener('keydown', function(e) {
            // 新建世界弹窗中按 Enter 键创建世界
            if (e.key === 'Enter' && document.getElementById('new-world-modal').classList.contains('show')) {
                if (e.target.id === 'new-world-name' || e.target.id === 'new-world-description') {
                    e.preventDefault();
                    createNewWorld();
                }
            }
            
            // 编辑世界弹窗中按 Enter 键保存
            if (e.key === 'Enter' && document.getElementById('edit-world-modal').classList.contains('show')) {
                if (e.target.id === 'edit-world-name' || e.target.id === 'edit-world-description') {
                    e.preventDefault();
                    saveEditedWorld();
                }
            }
            
            // 按 Escape 键关闭弹窗
            if (e.key === 'Escape') {
                closeCustomModelSelectMenu();
                if (document.getElementById('new-world-modal').classList.contains('show')) {
                    closeNewWorldModal();
                }
                if (document.getElementById('edit-world-modal').classList.contains('show')) {
                    closeEditWorldModal();
                }
            }
        });

        // 处理需求选择
        function handleRequirementSelect(option) {
            const messageInput = document.getElementById('message-input');
            if (!messageInput) return;

            // 隐藏需求选择区域
            const requirementSelector = document.getElementById('requirement-selector');
            if (requirementSelector) {
                requirementSelector.style.display = 'none';
            }

            let promptText = '';
            switch(option) {
                case 1:
                    // 隐藏需求选择区域
                    if (requirementSelector) {
                        requirementSelector.style.display = 'none';
                    }
                    openImportScriptModal();
                    return;
                case 2:
                    promptText = window.t ? window.t('prompt_continuation') : '我想进行剧本续写，请继续之前的剧情发展';
                    break;
                case 3:
                    promptText = window.t ? window.t('prompt_new_script') : '我想新建一个剧本';
                    break;
                case 4:
                    promptText = window.t ? window.t('prompt_video_rewrite') : '请分析这个视频并改写为剧本，保留核心剧情，优化节奏、对白和画面表现';
                    if (window.ScriptWriterVideo) {
                        window.ScriptWriterVideo.choose();
                    }
                    break;
                case 5:
                    promptText = window.t ? window.t('prompt_rewrite_script') : '我想改写已有剧本，请帮我优化剧情节奏、台词和画面表现';
                    break;
                case 6:
                    promptText = '';
                    // 其他选项不自动填充，让用户自己输入
                    break;
                default:
                    return;
            }

            if (promptText) {
                messageInput.value = promptText;
            }

            // 将光标移到末尾
            messageInput.focus();
            messageInput.setSelectionRange(messageInput.value.length, messageInput.value.length);
        }

        // 显示世界选择提示
        function showWorldSelectionPrompt() {
            // 自动打开世界选择侧边栏
            const sidebar = document.getElementById('world-sidebar');
            const overlay = document.getElementById('world-sidebar-overlay');
            sidebar.classList.add('open');
            overlay.classList.add('active');
            
            // 更新欢迎卡片内容，显示世界选择提示
            const chatMessages = document.getElementById('chat-messages');
            chatMessages.innerHTML = `
                <div class="welcome-card world-selection-prompt">
                    <div class="welcome-icon">🌍</div>
                    <h2 class="welcome-title" data-i18n="no_world_selected">请选择一个世界开始创作</h2>
                    <p class="welcome-desc" data-i18n="select_world_desc">您需要先选择一个世界才能开始使用剧本智能创作系统</p>
                    <div class="world-selection-actions">
                        <div class="selection-step">
                            <span class="step-icon">←</span>
                            <span class="step-text" data-i18n="select_world_step">左侧侧边栏中选择一个现有世界</span>
                        </div>
                        <div class="selection-divider" data-i18n="or_divider">或</div>
                        <div class="selection-step">
                            <button class="btn btn-primary" onclick="showNewWorldModal()">
                                <span class="btn-icon">➕</span>
                                <span class="btn-text" data-i18n="create_new_world_btn">创建新世界</span>
                            </button>
                        </div>
                    </div>
                    <div class="selection-note">
                        <span class="note-icon">ℹ️</span>
                        <span data-i18n="world_desc">世界是您的创作空间，包含角色、场景、道具和剧本等内容</span>
                    </div>
                </div>
            `;

            // 翻译新添加的 data-i18n 元素
            if (window.ZJTi18nDOM && window.ZJTi18nDOM.scanDOM) {
                window.ZJTi18nDOM.scanDOM(chatMessages);
            }

            // 禁用输入区域
            const messageInput = document.getElementById('message-input');
            const sendBtn = document.getElementById('send-btn');
            if (messageInput) {
                messageInput.disabled = true;
                messageInput.placeholder = window.t ? window.t('world_placeholder') : '请先选择一个世界...';
            }
            if (sendBtn) {
                sendBtn.disabled = true;
            }

            // 更新状态显示
            updateStatus(typeof window !== 'undefined' && window.t ? window.t('no_world_selected') : '请选择一个世界开始创作');
            
            // 更新世界名称显示
            const worldNameDisplay = document.getElementById('world-name-display');
            if (worldNameDisplay) {
                worldNameDisplay.textContent = window.t ? window.t('world_not_selected') : '未选择世界';
                worldNameDisplay.style.color = 'var(--warning-color)';
            }
        }
        
        // ========== 左侧导览条相关函数 ==========
        // 导览条现在是悬浮模式，通过CSS hover自动展开/收起，无需JavaScript控制
        
        // 检查资产完成状态
        async function checkAssetsComplete() {
            if (!WORLD_ID) {
                return { hasScript: false, missingAssets: [] };
            }
            
            try {
                const response = await fetch('/api/check-assets-complete', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    },
                    body: JSON.stringify({ world_id: parseInt(WORLD_ID) })
                });
                
                const data = await response.json();
                
                if (data.code === 0) {
                    return {
                        hasScript: data.data.has_script,
                        missingAssets: data.data.missing_assets || [],
                        character_image_count: data.data.character_image_count || 0,
                        location_image_count: data.data.location_image_count || 0
                    };
                } else {
                    console.error('检查资产状态失败:', data.message);
                    return { hasScript: true, missingAssets: [], character_image_count: 0, location_image_count: 0 };
                }
            } catch (error) {
                console.error('检查资产状态请求失败:', error);
                return { hasScript: true, missingAssets: [], character_image_count: 0, location_image_count: 0 };
            }
        }
        
        // 显示资产检查确认弹窗
        function showAssetConfirmModal(hasScript, missingAssets) {
            return new Promise((resolve) => {
                let message = window.t ? window.t('asset_confirm_title') : '检测到以下问题：\n\n';

                // 检查剧本
                if (!hasScript) {
                    message += window.t ? window.t('asset_confirm_no_script') : '⚠️ 当前世界还没有剧本\n';
                }

                // 检查资产图片
                if (missingAssets && missingAssets.length > 0) {
                    message += window.t ? window.t('asset_confirm_missing_images') : '\n以下资产图片尚未生成：\n';
                    missingAssets.forEach(asset => {
                        const typeLabel = window.t ? window.t(`label_${asset.type}`) || asset.type : asset.type;
                        message += `【${typeLabel}】${asset.items.slice(0, 3).join(typeof window !== 'undefined' && window.t ? window.t('separator_comma') || '、' : '、')}`;
                        if (asset.items.length > 3) {
                            message += window.t ? window.t('asset_confirm_item_count', { count: asset.items.length }) : ` 等${asset.items.length}项`;
                        }
                        message += '\n';
                    });
                    message += window.t ? window.t('asset_confirm_hint') : '\n💡 提示：请点击「提交」按钮生成资产图片后再进入制作工坊\n';
                }

                message += window.t ? window.t('asset_confirm_enter_workflow') : '\n是否仍要进入制作工坊？';

                if (confirm(message)) {
                    resolve(true);
                } else {
                    resolve(false);
                }
            });
        }
        
        function showModeSelection() {
            let modal = document.getElementById('mode-selection-modal');
            if (!modal) {
                modal = document.createElement('div');
                modal.id = 'mode-selection-modal';
                modal.className = 'sw-modal-overlay';
                modal.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,0.6);display:none;align-items:center;justify-content:center;z-index:9999;';
                modal.innerHTML = `
                    <div style="background:#1e1e2e;border-radius:12px;padding:32px;max-width:480px;width:90%;box-shadow:0 8px 32px rgba(0,0,0,0.4);">
                        <h2 style="color:#e8e8e8;margin:0 0 8px;font-size:20px;">选择制作模式</h2>
                        <p style="color:#a0a0b0;margin:0 0 24px;font-size:14px;">选择你想使用的短剧制作方式</p>
                        <div style="display:flex;gap:16px;">
                            <div onclick="selectMode('canvas')" style="flex:1;background:#0f3460;border:2px solid transparent;border-radius:10px;padding:20px;cursor:pointer;text-align:center;transition:all 0.2s;" onmouseenter="this.style.borderColor='#4f46e5'" onmouseleave="this.style.borderColor='transparent'">
                                <div style="font-size:36px;margin-bottom:8px;">🎨</div>
                                <h3 style="color:#e8e8e8;margin:0 0 6px;font-size:16px;">画布模式</h3>
                                <p style="color:#a0a0b0;margin:0;font-size:12px;">节点式画布，自由连接各类处理节点</p>
                            </div>
                            <div onclick="selectMode('storyboard')" style="flex:1;background:#0f3460;border:2px solid transparent;border-radius:10px;padding:20px;cursor:pointer;text-align:center;transition:all 0.2s;" onmouseenter="this.style.borderColor='#4f46e5'" onmouseleave="this.style.borderColor='transparent'">
                                <div style="font-size:36px;margin-bottom:8px;">📋</div>
                                <h3 style="color:#e8e8e8;margin:0 0 6px;font-size:16px;">故事板模式</h3>
                                <p style="color:#a0a0b0;margin:0;font-size:12px;">分镜式编辑，按场景逐帧生成图片和视频</p>
                            </div>
                        </div>
                        <div style="text-align:center;margin-top:16px;">
                            <button onclick="closeModeSelection()" style="background:none;border:1px solid #555;color:#a0a0b0;padding:6px 20px;border-radius:6px;cursor:pointer;font-size:13px;">取消</button>
                        </div>
                    </div>
                `;
                document.body.appendChild(modal);
            }
            modal.style.display = 'flex';
        }

        function closeModeSelection() {
            const modal = document.getElementById('mode-selection-modal');
            if (modal) modal.style.display = 'none';
        }

        async function selectMode(mode) {
            closeModeSelection();
            if (mode === 'canvas') {
                await goToWorkflowCanvas();
            } else if (mode === 'storyboard') {
                await goToStoryboard();
            }
        }

        async function goToStoryboard() {
            const assetsStatus = await checkAssetsComplete();
            const hasProblems = !assetsStatus.hasScript || assetsStatus.missingAssets.length > 0;
            if (hasProblems) {
                const confirmed = await showAssetConfirmModal(assetsStatus.hasScript, assetsStatus.missingAssets);
                if (!confirmed) return;
            }

            const currentWorldId = window.currentWorldId || WORLD_ID;
            if (!currentWorldId) {
                alert((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"));
                return;
            }

            let episodeNumber = 1;
            const episodeInput = document.getElementById('script-episode');
            if (episodeInput && episodeInput.value) {
                episodeNumber = parseInt(episodeInput.value, 10) || 1;
            }

            let scriptId = null;
            try {
                const resp = await fetch(`/api/scripts?world_id=${encodeURIComponent(currentWorldId)}&page_size=100&order_by=episode_number&order_direction=ASC`, {
                    headers: {
                        'Authorization': AUTH_TOKEN,
                        'X-User-Id': USER_ID
                    }
                });
                const result = await resp.json();
                const scripts = result?.data?.data || [];
                const matched = scripts.find(item => parseInt(item.episode_number, 10) === episodeNumber);
                scriptId = matched ? matched.id : null;
            } catch (e) {
                console.warn('获取当前剧本ID失败，故事板后端将按集数兜底:', e);
            }

            const params = new URLSearchParams({
                world_id: currentWorldId,
                episode_number: episodeNumber,
            });
            if (scriptId) params.set('script_id', scriptId);
            // 不拼 user_id：storyboard 页面身份只取 localStorage 登录态，URL 里的 user_id 转发后会触发身份一致性 401
            if (WORKFLOW_ID) params.set('workflow_id', WORKFLOW_ID);
            // 注意：不再把 auth_token 放到 URL 中（避免敏感信息暴露），storyboard 会从 localStorage 读取（参考本文件实现）
            window.location.href = `/storyboard?${params.toString()}`;
        }

        // 跳转到画布
        async function goToWorkflowCanvas() {
            // 如果没有WORKFLOW_ID，尝试从当前世界获取关联的画布
            if (!WORKFLOW_ID && window.currentWorldId) {
                // 可以在这里添加获取世界关联画布的逻辑
                console.log('当前世界ID:', window.currentWorldId);
            }
            
            // 检查资产完成状态（不在跳转时提交暂存，避免协作者把未确认的数据写入共享库）
            const assetsStatus = await checkAssetsComplete();
            
            // 如果有问题（没有剧本或资产缺失图片），弹出确认提示
            const hasProblems = !assetsStatus.hasScript || assetsStatus.missingAssets.length > 0;
            if (hasProblems) {
                const confirmed = await showAssetConfirmModal(assetsStatus.hasScript, assetsStatus.missingAssets);
                if (!confirmed) {
                    return;
                }
            }
            
            // 跳转到画布
            if (WORKFLOW_ID) {
                // 传递当前世界ID，供画布页面自动同步世界配置
                const currentWorldId = window.currentWorldId || WORLD_ID;
                let url = `/video-workflow?id=${WORKFLOW_ID}`;
                if (currentWorldId) {
                    url += `&from_world_id=${currentWorldId}`;
                }
                // 传递 auto_load_script 参数，让画布自动打开剧本选择框
                url += `&auto_load_script=true`;
                window.location.href = url;
            } else {
                // 没有WORKFLOW_ID，跳转到画布列表
                alert(typeof window !== 'undefined' && window.t ? window.t('alert_no_workflow') : (typeof window !== 'undefined' && window.t ? window.t("legacy_60ed16c77574") : "未找到关联的画布，请先创建画布"));
                window.location.href = '/video-workflow-list';
            }
        }

        // ========== 导入剧本弹窗 ==========
        let importScriptFileContent = '';

        function openImportScriptModal() {
            importScriptFileContent = '';
            document.getElementById('import-script-content').value = '';
            document.getElementById('import-script-file').value = '';
            document.getElementById('drop-zone-text').innerHTML = window.t ? window.t('drop_zone_text') : '拖拽 TXT 文件到此处，或<span class="drop-zone-link">点击选择文件</span>';
            document.getElementById('script-drop-zone').classList.remove('has-file');
            document.getElementById('import-script-modal').classList.add('show');
        }

        function closeImportScriptModal() {
            document.getElementById('import-script-modal').classList.remove('show');
            importScriptFileContent = '';
        }

        async function submitImportScript() {
            const textareaContent = document.getElementById('import-script-content').value.trim();
            const content = textareaContent || importScriptFileContent;

            if (!content) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_no_script_content') : (typeof window !== 'undefined' && window.t ? window.t("legacy_a0754b23d596") : "请上传文件或输入剧本内容"));
                return;
            }

            closeImportScriptModal();
            const message = `${window.t ? window.t('msg_import_script_prompt') : '请帮我导入以下已有剧本内容：'}\n\n---\n${content}\n---`;
            await sendMessage(message);
        }

        function readScriptFile(file) {
            if (!file) return;
            if (!file.name.toLowerCase().endsWith('.txt')) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_txt_only') : (typeof window !== 'undefined' && window.t ? window.t("legacy_a3e67d505e40") : "仅支持 TXT 文件"));
                return;
            }
            if (file.size > 5 * 1024 * 1024) {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_file_too_large') : (typeof window !== 'undefined' && window.t ? window.t("legacy_e283a498b657") : "文件大小不能超过5MB"));
                return;
            }

            const reader = new FileReader();
            reader.onload = function(e) {
                importScriptFileContent = (e.target.result || '').trim();
                if (!importScriptFileContent) {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_file_empty') : (typeof window !== 'undefined' && window.t ? window.t("legacy_b28abd77b8a0") : "文件内容为空"));
                    return;
                }
                document.getElementById('drop-zone-text').innerHTML = `${window.t ? window.t('msg_file_selected') : '已选择'}: <strong>${escapeHtml(file.name)}</strong>`;
                document.getElementById('script-drop-zone').classList.add('has-file');
            };
            reader.onerror = function() {
                showError(typeof window !== 'undefined' && window.t ? window.t('error_read_file_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_0fec6e87c85a") : "读取文件失败"));
            };
            reader.readAsText(file, 'UTF-8');
        }

        // Debug: 测试 ask_user 功能
        async function testAskUserFeature() {
            const debugBtn = document.getElementById('debug-test-btn');
            if (!debugBtn) return;

            debugBtn.disabled = true;
            debugBtn.textContent = '⏳ 测试中...';

            try {
                console.log('🧪 开始测试 ask_user 功能...');

                // 获取当前选择的模型
                const modelSelector = document.getElementById('model-selector');
                if (!modelSelector || !modelSelector.value) {
                    showError(typeof window !== 'undefined' && window.t ? window.t('error_select_llm_model') : (typeof window !== 'undefined' && window.t ? window.t("legacy_7637c32520d2") : "请先选择一个 LLM 模型"));
                    debugBtn.disabled = false;
                    debugBtn.textContent = '🧪 测试';
                    return;
                }

                const selectedOption = modelSelector.options[modelSelector.selectedIndex];
                const model = modelSelector.value;
                const vendor_id = selectedOption?.dataset?.vendorId || 1;
                const model_id = selectedOption?.dataset?.modelId || 1;
                const modelDisplay = selectedOption?.text || model;

                console.log('📋 使用模型:', {
                    model: model,
                    vendor_id: vendor_id,
                    model_id: model_id,
                    display: modelDisplay
                });

                // 1. 触发测试端点
                const taskResp = await fetch('/api/test/ask-user', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        session_id: 'test_' + Date.now(),
                        user_id: USER_ID,
                        world_id: WORLD_ID,
                        auth_token: '',
                        model: model,
                        vendor_id: parseInt(vendor_id),
                        model_id: parseInt(model_id)
                    })
                }).then(r => r.json());

                if (!taskResp.success) {
                    console.error('❌ 测试任务创建失败:', taskResp);
                    showError((typeof window !== 'undefined' && window.t ? window.t('error_test_failed', {error: taskResp.error || (typeof window !== 'undefined' && window.t ? window.t('error_unknown') : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_8f41c4b41809") : "测试失败: ") + (taskResp.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误"))));
                    return;
                }

                console.log('✅ 任务已创建:', taskResp);
                alert('✅ ' + (typeof window !== 'undefined' && window.t ? window.t('alert_test_created', {taskId: taskResp.task_id}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_19e176ac1795", { value0: taskResp.task_id }) : `测试任务已创建！\n\n📋 任务ID: ${taskResp.task_id}\n\n现在 LLM 将向你提问，请在前端回答，然后观察 LLM 的回复。\n\n💡 提示：打开浏览器控制台（F12）可以看到更详细的 SSE 消息日志。`)));

                // 2. 监听 SSE
                let hasQuestion = false;
                let hasReply = false;

                const es = SSEClient.createEventStream(`/api/task/${taskResp.task_id}/stream`, {
                    onMessage: async (data) => {
                        console.log('📨 SSE消息:', data.type, data);

                        if (data.type === 'human_verification_required') {
                            hasQuestion = true;
                            const verification = data.verification || {};
                            console.log('📢 LLM提问:', verification.description);
                            console.log('   验证ID:', verification.verification_id);
                            handleHumanVerification(verification);
                        }

                        if (data.type === 'message') {
                            hasReply = true;
                            console.log('💬 LLM回复:', data.content);
                            // 也显示 LLM 的回复消息
                            addMessage('assistant', data.content || '');
                        }

                        if (data.type === 'done') {
                            es.close();
                            console.log('✅ 测试完成！');

                            // 验证链路
                            if (hasQuestion && hasReply) {
                                console.log('🎉 完整链路验证成功：LLM 成功提问并基于回答生成了内容！');
                                showSuccess(typeof window !== 'undefined' && window.t ? window.t('success_test_passed') : '🎉 测试成功！LLM 完整链路验证通过！');
                            } else {
                                console.warn('⚠️ 链路验证不完整:', { hasQuestion, hasReply });
                            }
                        }
                    },
                    onError: (e) => {
                        console.error('❌ SSE 连接错误:', e);
                        es.close();
                    }
                });

            } catch (error) {
                console.error('❌ 测试过程发生错误:', error);
                showError((typeof window !== 'undefined' && window.t ? window.t('error_test_error', {error: error.message}) : (typeof window !== 'undefined' && window.t ? window.t("legacy_f9fa4d4be27c") : "测试过程发生错误: ") + error.message));
            } finally {
                debugBtn.disabled = false;
                debugBtn.textContent = '🧪 测试';
            }
        }

        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                const sidebar = document.getElementById('file-sidebar');
                const overlay = document.getElementById('file-sidebar-overlay');
                if (sidebar && sidebar.classList.contains('open')) {
                    sidebar.classList.remove('open');
                    overlay.classList.remove('active');
                    document.body.style.overflow = '';
                }
                closeModelSettingsPanel();
            }
        });

        document.addEventListener('DOMContentLoaded', () => {
            const dropZone = document.getElementById('script-drop-zone');
            const fileInput = document.getElementById('import-script-file');

            if (dropZone && fileInput) {
                fileInput.addEventListener('change', (e) => {
                    readScriptFile(e.target.files[0]);
                    e.target.value = '';
                });

                dropZone.addEventListener('dragover', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropZone.classList.add('drag-over');
                });

                dropZone.addEventListener('dragleave', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropZone.classList.remove('drag-over');
                });

                dropZone.addEventListener('drop', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropZone.classList.remove('drag-over');
                    const file = e.dataTransfer.files[0];
                    readScriptFile(file);
                });
            }
        });

        // ========== 语言切换器初始化 ==========
        async function initLanguageSwitcher() {
            const container = document.getElementById('i18n-switcher-container');
            if (!container) return;
            if (!window.ZJTi18nSwitcher) {
                await new Promise((resolve, reject) => {
                    const script = document.createElement('script');
                    script.src = `/i18n/i18n-switcher.js?v=${window.__STATIC_VERSION || ''}`;
                    script.onload = resolve;
                    script.onerror = reject;
                    document.head.appendChild(script);
                });
            }
            window.ZJTi18nSwitcher.render(container);
            window.ZJTi18n.on('locale-changed', () => {
                renderCarousel();
                initCarousel();
            });
        }

        // 监听语言变化事件，更新动态设置的文本值
        if (window.ZJTi18n) {
            window.ZJTi18n.on('locale-changed', () => {
                updateInterventionLevelDisplay();
                // 如果没有选择世界，更新占位符和状态文本
                if (!window.WORLD_ID) {
                    const messageInput = document.getElementById('message-input');
                    if (messageInput && messageInput.disabled) {
                        messageInput.placeholder = window.t('world_placeholder');
                    }
                    // 更新状态显示
                    updateStatus(window.t('no_world_selected'));
                    // 更新世界名称显示
                    const worldNameDisplay = document.getElementById('world-name-display');
                    if (worldNameDisplay) {
                        worldNameDisplay.textContent = window.t('world_not_selected');
                    }
                }
            });
        }

