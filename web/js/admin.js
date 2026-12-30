/**
 * 管理后台 JavaScript
 */

// ==================== 服务商配置定义 ====================

// 生图/生视频/其他合并为「多媒体」，信息采集（可选第三方抓取通道）单独一类
const CATEGORY_LABELS = {
    llm: '大模型',
    multimedia: '多媒体',
    article_fetch: '信息采集'
};

/**
 * 服务商配置定义
 * 每个服务商包含：基本信息、分类、字段定义、后端配置键映射
 */
const PROVIDER_DEFINITIONS = [
    // ===== 大模型服务商 =====
    {
        id: 'huoshan',
        nameKey: 'provider_huoshan_name',
        descKey: 'provider_huoshan_desc',
        category: 'llm',
        icon: '🔥',
        docUrl: 'https://console.volcengine.com/ark',
        lazyRecommended: false,
        displayOrder: 4,
        baseName: 'huoshan',
        isOfficialAPI: false,
        impactsKey: 'provider_huoshan_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true, helpTextKey: 'field_api_key_help_volcengine' }
        ],
        configKeyMap: { api_key: 'volcengine.api_key' },
        testEndpoint: null
    },
    {
        id: 'ywapi',
        nameKey: 'provider_ywapi_name',
        descKey: 'provider_ywapi_desc',
        category: 'llm',
        icon: '☁️',
        docUrl: 'https://yw.perseids.cn/register?aff=hE0h',
        docUrlLabelKey: 'btn_legacy_user_login',
        // 智剧通API 逐步下线，不再作为推荐供应商，也不再展示「ZJT官方API」徽章；排序置于各分类末尾
        lazyRecommended: false,
        displayOrder: 99,
        baseName: 'ywapi',
        isOfficialAPI: false,
        showInCategories: ['llm', 'multimedia'],
        impactsKey: 'provider_ywapi_impacts',
        fields: [
            { id: 'name', labelKey: 'field_ywapi_name_label', type: 'text', placeholderKey: 'field_ywapi_name_placeholder', required: false, readOnly: true, defaultValue: '智剧通API' },
            { id: 'base_url', label: 'Base URL', type: 'text', placeholder: 'https://yw.perseids.cn', required: true, readOnly: true, defaultValue: 'https://yw.perseids.cn' },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_0.name', base_url: 'api_aggregator.site_0.base_url', api_key: 'api_aggregator.site_0.api_key' },
        testEndpoint: null
    },
    {
        id: 'google',
        nameKey: 'provider_google_name',
        descKey: 'provider_google_desc',
        category: 'llm',
        icon: '✨',
        docUrl: 'https://jiekou.ai/user/register?invited_code=119T5V',
        lazyRecommended: false,
        displayOrder: 5,
        baseName: 'google',
        isOfficialAPI: false,
        impactsKey: 'provider_google_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_google', required: true, helpTextKey: 'field_api_key_help_third_party' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.jiekou.ai', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.google.api_key', base_url: 'llm.google.gemini_base_url' },
        testEndpoint: 'google'
    },
    {
        id: 'claude',
        nameKey: 'provider_claude_name',
        descKey: 'provider_claude_desc',
        category: 'llm',
        icon: '🟣',
        docUrl: 'https://jiekou.ai/user/register?invited_code=119T5V',
        lazyRecommended: false,
        displayOrder: 6,
        baseName: 'claude',
        isOfficialAPI: false,
        impactsKey: 'provider_claude_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_claude', required: true, helpTextKey: 'field_api_key_help_third_party' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.jiekou.ai/openai', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.claude.api_key', base_url: 'llm.claude.base_url' },
        testEndpoint: null
    },
    {
        id: 'qwen',
        nameKey: 'provider_qwen_name',
        descKey: 'provider_qwen_desc',
        category: 'llm',
        icon: '🧠',
        docUrl: 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
        lazyRecommended: false,
        displayOrder: 3,
        baseName: 'qwen',
        isOfficialAPI: false,
        impactsKey: 'provider_qwen_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_qwen', required: true },
            { id: 'base_url', labelKey: 'field_api_host_label_optional', type: 'url', placeholder: 'llm-xxx.cn-beijing.maas.aliyuncs.com', required: false, helpTextKey: 'field_base_url_help_qwen', helpImage: 'assets/guide/aliyun_api_key_api_host.png' },
            { id: 'workspace_id', label: '业务空间 ID（万相3.0 / HappyWan，一般留空）', type: 'text', placeholder: '如 llm-xxxxxxxx', required: false, helpText: '一般无需填写：上方 API Host 填密钥弹窗中的地址即可自动识别。手动填写时，取 API Host（如 llm-xxx.cn-beijing.maas.aliyuncs.com）第一个点号前的部分' },
            { id: 'endpoint_region', label: '业务空间地域（可选）', type: 'text', placeholder: 'cn-beijing', required: false, helpText: '万相3.0 / HappyWan 视频模型用，默认 cn-beijing；可选 ap-southeast-1 / ap-northeast-1 / eu-central-1 / us-east-1 / cn-hongkong' }
        ],
        configKeyMap: { api_key: 'llm.qwen.api_key', base_url: 'llm.qwen.base_url', workspace_id: 'wan3.workspace_id', endpoint_region: 'wan3.endpoint_region' },
        testEndpoint: 'qwen'
    },
    {
        id: 'deepseek',
        nameKey: 'provider_deepseek_name',
        descKey: 'provider_deepseek_desc',
        category: 'llm',
        icon: '🔍',
        docUrl: 'https://platform.deepseek.com/api_keys',
        lazyRecommended: true,
        displayOrder: 2,
        baseName: 'deepseek',
        isOfficialAPI: false,
        impactsKey: 'provider_deepseek_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_deepseek', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.deepseek.com', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.deepseek.api_key', base_url: 'llm.deepseek.base_url' },
        testEndpoint: null
    },
    {
        id: 'agnes',
        nameKey: 'provider_agnes_name',
        descKey: 'provider_agnes_desc',
        category: 'llm',
        icon: '✨',
        docUrl: 'https://platform.agnes-ai.cn/login',
        lazyRecommended: false,
        displayOrder: 7,
        baseName: 'agnes',
        isOfficialAPI: false,
        impactsKey: 'provider_agnes_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_agnes', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.agnes-ai.cn/v1', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.agnes.api_key', base_url: 'llm.agnes.base_url' },
        testEndpoint: null
    },
    {
        id: 'mimo',
        nameKey: 'provider_mimo_name',
        descKey: 'provider_mimo_desc',
        category: 'llm',
        icon: '📱',
        docUrl: 'https://platform.xiaomimimo.com?ref=WGMLTN',
        lazyRecommended: false,
        displayOrder: 8,
        baseName: 'mimo',
        isOfficialAPI: false,
        impactsKey: 'provider_mimo_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_mimo', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://token-plan-cn.xiaomimimo.com/v1', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.mimo.api_key', base_url: 'llm.mimo.base_url' },
        testEndpoint: null
    },
    {
        id: 'glmcn',
        nameKey: 'provider_glmcn_name',
        descKey: 'provider_glmcn_desc',
        category: 'llm',
        icon: '🤖',
        docUrl: 'https://open.bigmodel.cn/usercenter/apikeys',
        lazyRecommended: false,
        displayOrder: 9,
        baseName: 'glmcn',
        isOfficialAPI: false,
        impactsKey: 'provider_glmcn_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_glmcn', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://open.bigmodel.cn/api/paas/v4', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.glmcn.api_key', base_url: 'llm.glmcn.base_url' },
        testEndpoint: null
    },

    {
        id: 'china_mobile',
        nameKey: 'provider_china_mobile_name',
        descKey: 'provider_china_mobile_desc',
        category: 'llm',
        icon: '📡',
        docUrl: 'https://ecloud.10086.cn/op-help-center/doc/article/90655',
        lazyRecommended: false,
        displayOrder: 10,
        baseName: 'china_mobile',
        isOfficialAPI: false,
        impactsKey: 'provider_china_mobile_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://vip.moma.cmecloud.cn/v1', required: false, helpTextKey: 'field_base_url_placeholder' }
        ],
        configKeyMap: { api_key: 'llm.china_mobile.api_key', base_url: 'llm.china_mobile.base_url' },
        testEndpoint: null
    },

    // ===== 生图/生视频共享键供应商 =====
    // 多米、火山引擎（多媒体）、火山引擎海外版、阿里云百炼（多媒体）、聚合站 1-5 的生图与生视频共用同一配置键，
    // 各仅保留一个条目，选中即同时覆盖生图与生视频实现方
    {
        id: 'duomi',
        nameKey: 'provider_duomi_name',
        descKey: 'provider_duomi_desc',
        category: 'multimedia',
        icon: '🎨',
        docUrl: 'https://duomiapi.com/user/register?cps=U4GgW1Fx',
        // 快速选择推荐方案：DeepSeek 大模型 + 多米（生图/生视频）
        lazyRecommended: true,
        displayOrder: 4,
        baseName: 'duomi',
        isOfficialAPI: false,
        impactsKey: 'provider_duomi_impacts',
        fields: [
            { id: 'token', label: 'Token', type: 'text', placeholderKey: 'field_token_placeholder_duomi', required: true, helpTextKey: 'field_token_help_quick_register' }
        ],
        configKeyMap: { token: 'duomi.token' },
        testEndpoint: null
    },
    {
        id: 'kling_official',
        nameKey: 'provider_kling_official_name',
        descKey: 'provider_kling_official_desc',
        category: 'multimedia',
        icon: 'K',
        docUrl: 'https://kling.ai/document-api/api/get-started/authentication',
        lazyRecommended: false,
        displayOrder: 5,
        baseName: 'kling_official',
        isOfficialAPI: false,
        impactsKey: 'provider_kling_official_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api-singapore.klingai.com', defaultValue: 'https://api-singapore.klingai.com', required: false }
        ],
        configKeyMap: { api_key: 'kling_official.api_key', base_url: 'kling_official.base_url' },
        testEndpoint: null
    },
    {
        id: 'huoshan_image',
        nameKey: 'provider_huoshan_name',
        descKey: 'provider_huoshan_media_desc',
        category: 'multimedia',
        icon: '🔥',
        docUrl: 'https://console.volcengine.com/ark',
        lazyRecommended: true,
        displayOrder: 1,
        baseName: 'huoshan',
        isOfficialAPI: false,
        impactsKey: 'provider_huoshan_media_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true, helpTextKey: 'field_api_key_help_volcengine' },
            // 真人库开关：配置 api_key 后出现；开启 = asset_library（官方私域素材库透传），关闭 = face_mask（本地遮盖）
            { id: 'human_asset_mode', labelKey: 'field_human_asset_switch_label', type: 'switch', checkedValue: 'asset_library', uncheckedValue: 'face_mask', required: false, visibleIf: { field: 'api_key', truthy: true }, helpTextKey: 'field_human_asset_switch_help_volcengine' },
            { id: 'access_key', labelKey: 'field_access_key_label', type: 'text', placeholderKey: 'field_access_key_placeholder', required: false, visibleIf: { field: 'human_asset_mode', equals: 'asset_library' }, helpTextKey: 'field_access_key_help' },
            { id: 'secret_key', labelKey: 'field_secret_key_label', type: 'text', placeholderKey: 'field_secret_key_placeholder', required: false, visibleIf: { field: 'human_asset_mode', equals: 'asset_library' } },
            { id: 'asset_base_url', labelKey: 'field_asset_base_url_label', type: 'url', placeholder: 'https://ark.cn-beijing.volces.com', required: false, visibleIf: { field: 'human_asset_mode', equals: 'asset_library' }, helpTextKey: 'field_asset_base_url_help' }
        ],
        configKeyMap: {
            api_key: 'volcengine.api_key',
            human_asset_mode: 'volcengine.human_asset_mode',
            access_key: 'volcengine.access_key',
            secret_key: 'volcengine.secret_key',
            asset_base_url: 'volcengine.asset_base_url'
        },
        testEndpoint: null,
        _sharedWith: 'huoshan'
    },
    {
        id: 'huoshan_oversea_image',
        nameKey: 'provider_huoshan_oversea_name',
        descKey: 'provider_huoshan_oversea_desc',
        category: 'multimedia',
        icon: '🌍',
        docUrl: 'https://console.volcengine.com/ark',
        lazyRecommended: false,
        displayOrder: 2,
        baseName: 'huoshan_oversea',
        isOfficialAPI: false,
        impactsKey: 'provider_huoshan_oversea_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://ark.ap-southeast.bytepluses.com', required: false }
        ],
        configKeyMap: { api_key: 'volcengine_oversea.api_key', base_url: 'volcengine_oversea.base_url' },
        testEndpoint: null
    },
    {
        // 火山引擎语音合成（豆包语音）：TTS 快速合成 + 音色库。
        // 新版控制台为单 API Key 鉴权（X-Api-Key），见 docs/audio/volcengine_tts.md
        id: 'huoshan_tts',
        nameKey: 'provider_huoshan_tts_name',
        descKey: 'provider_huoshan_tts_desc',
        category: 'multimedia',
        icon: '🔊',
        docUrl: 'https://console.volcengine.com/speech/new/setting/apikeys?projectName=default',
        docUrlLabelKey: 'provider_huoshan_tts_doc_label',
        lazyRecommended: false,
        displayOrder: 2,
        baseName: 'huoshan_tts',
        isOfficialAPI: false,
        impactsKey: 'provider_huoshan_tts_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_huoshan_tts', required: true, helpTextKey: 'field_api_key_help_huoshan_tts' }
        ],
        configKeyMap: { api_key: 'volcengine_tts.api_key' },
        testEndpoint: null
    },
    {
        // 自托管 VoxCPM2 语音合成：角色参考音频生成（文字音色设计），替代 RunningHub 音频应用。
        // 服务地址与 Key 都有内置默认值，开箱即用；公网入口带 X-API-Key，内网直连免鉴权。
        // 通道下拉缺省 VoxCPM2（未配置时选中首项），RunningHub 仅作应急回退。
        // 见 docs/audio/voxcpm2_reference_audio_migration_handoff.md
        id: 'voxcpm_audio',
        nameKey: 'provider_voxcpm_name',
        descKey: 'provider_voxcpm_desc',
        category: 'multimedia',
        icon: '🎙️',
        lazyRecommended: false,
        displayOrder: 3,
        baseName: 'voxcpm',
        isOfficialAPI: false,
        impactsKey: 'provider_voxcpm_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_voxcpm', required: false, helpTextKey: 'field_api_key_help_voxcpm' },
            { id: 'api_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'http://47.98.190.124:6010', required: false, helpTextKey: 'field_api_url_help_voxcpm' },
            { id: 'reference_audio_provider', labelKey: 'field_reference_audio_provider_label', type: 'select', required: false, helpTextKey: 'field_reference_audio_provider_help',
              options: [
                  { value: 'voxcpm', labelKey: 'option_reference_audio_provider_voxcpm' },
                  { value: 'runninghub', labelKey: 'option_reference_audio_provider_runninghub' }
              ] }
        ],
        configKeyMap: {
            api_key: 'tts.voxcpm_api_key',
            api_url: 'tts.voxcpm_api_url',
            reference_audio_provider: 'tts.reference_audio_provider'
        },
        testEndpoint: null
    },
    {
        // 阿里云百炼（多媒体）：与大模型条目 qwen 共享配置，生图/生视频自动追加 /api/v1
        id: 'qwen_media',
        nameKey: 'provider_qwen_name',
        descKey: 'provider_qwen_media_desc',
        category: 'multimedia',
        icon: '🧠',
        docUrl: 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
        lazyRecommended: false,
        displayOrder: 3,
        baseName: 'qwen',
        isOfficialAPI: false,
        impactsKey: 'provider_qwen_media_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_qwen', required: true },
            { id: 'base_url', labelKey: 'field_api_host_label_optional', type: 'url', placeholder: 'llm-xxx.cn-beijing.maas.aliyuncs.com', required: false, helpTextKey: 'field_base_url_help_qwen', helpImage: 'assets/guide/aliyun_api_key_api_host.png' },
            { id: 'workspace_id', label: '业务空间 ID（万相3.0 / HappyWan，一般留空）', type: 'text', placeholder: '如 llm-xxxxxxxx', required: false, helpText: '一般无需填写：上方 API Host 填密钥弹窗中的地址即可自动识别。手动填写时，取 API Host（如 llm-xxx.cn-beijing.maas.aliyuncs.com）第一个点号前的部分' },
            { id: 'endpoint_region', label: '业务空间地域（可选）', type: 'text', placeholder: 'cn-beijing', required: false, helpText: '万相3.0 / HappyWan 视频模型用，默认 cn-beijing；可选 ap-southeast-1 / ap-northeast-1 / eu-central-1 / us-east-1 / cn-hongkong' }
        ],
        configKeyMap: { api_key: 'llm.qwen.api_key', base_url: 'llm.qwen.base_url', workspace_id: 'wan3.workspace_id', endpoint_region: 'wan3.endpoint_region' },
        testEndpoint: 'qwen',
        _sharedWith: 'qwen'
    },
    {
        id: 'site_1_image',
        nameKey: 'provider_site_name',
        nameKeyParams: { n: 1 },
        descKey: 'provider_site_desc',
        // 实例站点与注册引导链接：出现在描述文案中的 exampleName 会被渲染为指向 exampleUrl 的超链接（缺省不展示链接）
        exampleName: 'openlux',
        exampleUrl: 'https://www.openlux.ai/register?aff=OIt4',
        category: 'multimedia',
        icon: '🔗',
        lazyRecommended: false,
        displayOrder: 10,
        baseName: 'site_1',
        isOfficialAPI: false,
        impactsKey: 'provider_site_impacts',
        fields: [
            { id: 'name', labelKey: 'field_site_name_label', type: 'text', placeholderKey: 'field_site_name_placeholder', placeholderParams: { n: 1 }, required: false, helpTextKey: 'field_site_name_help' },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://api.example.com', required: true },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_1.name', base_url: 'api_aggregator.site_1.base_url', api_key: 'api_aggregator.site_1.api_key' },
        testEndpoint: null
    },
    {
        id: 'site_2_image',
        nameKey: 'provider_site_name',
        nameKeyParams: { n: 2 },
        descKey: 'provider_site_desc',
        category: 'multimedia',
        icon: '🔗',
        lazyRecommended: false,
        displayOrder: 11,
        baseName: 'site_2',
        isOfficialAPI: false,
        impactsKey: 'provider_site_impacts',
        fields: [
            { id: 'name', labelKey: 'field_site_name_label', type: 'text', placeholderKey: 'field_site_name_placeholder', placeholderParams: { n: 2 }, required: false, helpTextKey: 'field_site_name_help' },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://api.example.com', required: true },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_2.name', base_url: 'api_aggregator.site_2.base_url', api_key: 'api_aggregator.site_2.api_key' },
        testEndpoint: null,
        commercialOnly: true
    },
    {
        id: 'site_3_image',
        nameKey: 'provider_site_name',
        nameKeyParams: { n: 3 },
        descKey: 'provider_site_desc',
        category: 'multimedia',
        icon: '🔗',
        lazyRecommended: false,
        displayOrder: 12,
        baseName: 'site_3',
        isOfficialAPI: false,
        impactsKey: 'provider_site_impacts',
        fields: [
            { id: 'name', labelKey: 'field_site_name_label', type: 'text', placeholderKey: 'field_site_name_placeholder', placeholderParams: { n: 3 }, required: false, helpTextKey: 'field_site_name_help' },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://api.example.com', required: true },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_3.name', base_url: 'api_aggregator.site_3.base_url', api_key: 'api_aggregator.site_3.api_key' },
        testEndpoint: null,
        commercialOnly: true
    },
    {
        id: 'site_4_image',
        nameKey: 'provider_site_name',
        nameKeyParams: { n: 4 },
        descKey: 'provider_site_desc',
        category: 'multimedia',
        icon: '🔗',
        lazyRecommended: false,
        displayOrder: 13,
        baseName: 'site_4',
        isOfficialAPI: false,
        impactsKey: 'provider_site_impacts',
        fields: [
            { id: 'name', labelKey: 'field_site_name_label', type: 'text', placeholderKey: 'field_site_name_placeholder', placeholderParams: { n: 4 }, required: false, helpTextKey: 'field_site_name_help' },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://api.example.com', required: true },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_4.name', base_url: 'api_aggregator.site_4.base_url', api_key: 'api_aggregator.site_4.api_key' },
        testEndpoint: null,
        commercialOnly: true
    },
    {
        id: 'site_5_image',
        nameKey: 'provider_site_name',
        nameKeyParams: { n: 5 },
        descKey: 'provider_site_desc',
        category: 'multimedia',
        icon: '🔗',
        lazyRecommended: false,
        displayOrder: 14,
        baseName: 'site_5',
        isOfficialAPI: false,
        impactsKey: 'provider_site_impacts',
        fields: [
            { id: 'name', labelKey: 'field_site_name_label', type: 'text', placeholderKey: 'field_site_name_placeholder', placeholderParams: { n: 5 }, required: false, helpTextKey: 'field_site_name_help' },
            { id: 'base_url', label: 'Base URL', type: 'url', placeholder: 'https://api.example.com', required: true },
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { name: 'api_aggregator.site_5.name', base_url: 'api_aggregator.site_5.base_url', api_key: 'api_aggregator.site_5.api_key' },
        testEndpoint: null,
        commercialOnly: true
    },

    // ===== 纯生视频服务商 =====
    // 多媒体分类统一编号：共享键供应商 1-14，纯视频 15-25，其他 26 起
    {
        id: 'runninghub',
        nameKey: 'provider_runninghub_name',
        descKey: 'provider_runninghub_desc',
        category: 'multimedia',
        icon: '🚀',
        docUrl: 'https://www.runninghub.cn/?inviteCode=quacwnzc',
        lazyRecommended: true,
        displayOrder: 16,
        baseName: 'runninghub',
        isOfficialAPI: false,
        impactsKey: 'provider_runninghub_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_runninghub', required: true, helpTextKey: 'field_token_help_quick_register' }
        ],
        configKeyMap: { api_key: 'runninghub.api_key' },
        testEndpoint: null
    },
    {
        id: 'kkidc_video',
        nameKey: 'provider_kkidc_name',
        descKey: 'provider_kkidc_video_desc',
        category: 'multimedia',
        icon: '🔌',
        docUrl: 'https://ai.kkidc.com',
        lazyRecommended: false,
        displayOrder: 19,
        baseName: 'kkidc',
        isOfficialAPI: false,
        impactsKey: 'provider_kkidc_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true }
        ],
        configKeyMap: { api_key: 'kkidc.api_key' },
        testEndpoint: null
    },
    {
        id: 'huimengi_video',
        nameKey: 'provider_huimengi_name',
        descKey: 'provider_huimengi_video_desc',
        category: 'multimedia',
        icon: '🔌',
        docUrl: 'https://api.huimengi.com',
        lazyRecommended: false,
        displayOrder: 20,
        baseName: 'huimengi',
        isOfficialAPI: false,
        impactsKey: 'provider_huimengi_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true },
            { id: 'asset_base_url', labelKey: 'field_asset_base_url_label', type: 'url', placeholder: 'https://api.huimengi.com', required: false, helpTextKey: 'field_asset_base_url_help_gateway' }
        ],
        configKeyMap: { api_key: 'huimengi.api_key', asset_base_url: 'huimengi.asset_base_url' },
        testEndpoint: null
    },
    {
        // TopenRouter（火山方舟同构协议网关）：视频与素材接口协议同构，
        // 素材接口地址独立可配（asset_base_url，与视频 base_url 同址时可留空）。
        // 真人素材模式恒为官方真人库透传（asset_library），由配置基线写死，不提供选择
        id: 'topenrouter_video',
        nameKey: 'provider_topenrouter_name',
        descKey: 'provider_topenrouter_desc',
        category: 'multimedia',
        icon: '🔗',
        docUrl: 'https://topenrouter.chinadatapay.com/#/auth/register?aff=kGjU',
        lazyRecommended: false,
        displayOrder: 21,
        baseName: 'topenrouter',
        isOfficialAPI: false,
        impactsKey: 'provider_topenrouter_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder', required: true },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://tp-api.chinadatapay.com:8000', required: false, helpTextKey: 'field_base_url_help_topenrouter' },
            { id: 'asset_api_key', labelKey: 'field_asset_api_key_label', type: 'text', placeholderKey: 'field_asset_api_key_placeholder', required: false, helpTextKey: 'field_asset_api_key_help' },
            { id: 'asset_base_url', labelKey: 'field_asset_base_url_label', type: 'url', placeholder: 'https://tp-api.chinadatapay.com:8000', required: false, helpTextKey: 'field_asset_base_url_help_gateway' }
        ],
        configKeyMap: {
            api_key: 'topenrouter.api_key',
            base_url: 'topenrouter.base_url',
            asset_api_key: 'topenrouter.asset_api_key',
            asset_base_url: 'topenrouter.asset_base_url'
        },
        testEndpoint: null
    },
    {
        // AutoDL.Art ComfyUI 工作流 API：H3 多图多音频生视频等。
        // Token 在 autodl.art 令牌管理页创建，分组必须选 ComfyUI
        id: 'autodl_video',
        nameKey: 'provider_autodl_name',
        descKey: 'provider_autodl_video_desc',
        category: 'multimedia',
        icon: '🎨',
        docUrl: 'https://www.autodl.art/large-model/tokens',
        lazyRecommended: false,
        displayOrder: 22,
        baseName: 'autodl',
        isOfficialAPI: false,
        impactsKey: 'provider_autodl_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_autodl', required: true, helpTextKey: 'field_api_key_help_autodl' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://autodl.art', required: false, helpTextKey: 'field_base_url_help_autodl' }
        ],
        configKeyMap: { api_key: 'autodl.api_key', base_url: 'autodl.base_url' },
        testEndpoint: null
    },
    {
        // Autodl特惠广场：通用 Token，当前用于 AutoDL.Art 万相3.0 转发。
        // baseName=autodl_cheap + 独立配置键 autodl_cheap.api_key，与 H3 ComfyUI 工作流卡片
        // （baseName=autodl）各自保存；两种 Token 不可混用，也不使用 AutoDL Pro。
        id: 'autodl_wan3_video',
        nameKey: 'provider_autodl_wan3_name',
        descKey: 'provider_autodl_wan3_desc',
        category: 'multimedia',
        icon: '🎬',
        docUrl: 'https://docs.autodl.art/model/model/wan',
        lazyRecommended: false,
        displayOrder: 22.1,
        baseName: 'autodl_cheap',
        isOfficialAPI: false,
        impactsKey: 'provider_autodl_wan3_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_autodl_wan3', required: true, helpTextKey: 'field_api_key_help_autodl_wan3' }
        ],
        configKeyMap: { api_key: 'autodl_cheap.api_key' },
        testEndpoint: null
    },
    {
        // 晨羽智云工作流 API：Minimax-H3 图生视频（仅首帧）。
        // API Key 在 chenyu.cn 控制台「API 服务」页创建
        id: 'chenyu_video',
        nameKey: 'provider_chenyu_name',
        descKey: 'provider_chenyu_video_desc',
        category: 'multimedia',
        icon: '🪶',
        docUrl: 'https://www.chenyu.cn/console/login?invitationCode=SQRTZE',
        lazyRecommended: false,
        displayOrder: 23,
        baseName: 'chenyu',
        isOfficialAPI: false,
        impactsKey: 'provider_chenyu_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_chenyu', required: true, helpTextKey: 'field_api_key_help_chenyu' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://www.chenyu.cn', required: false, helpTextKey: 'field_base_url_help_chenyu' }
        ],
        configKeyMap: { api_key: 'chenyu.api_key', base_url: 'chenyu.base_url' },
        testEndpoint: null
    },

    {
        // 仙宫云自托管 ComfyUI：H3 参考生视频（固定实例按需开关机，空闲自动关机停费）。
        // Token 在 www.xiangongyun.com 控制台 → 账号管理 → 访问令牌 → 新增令牌
        id: 'xiangongyun_video',
        nameKey: 'provider_xiangongyun_name',
        descKey: 'provider_xiangongyun_video_desc',
        category: 'multimedia',
        icon: '☁️',
        docUrl: 'https://www.xiangongyun.com/c/help',
        lazyRecommended: false,
        displayOrder: 24,
        baseName: 'xiangongyun',
        isOfficialAPI: false,
        impactsKey: 'provider_xiangongyun_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_xiangongyun', required: true, helpTextKey: 'field_api_key_help_xiangongyun' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.xiangongyun.com', required: false, helpTextKey: 'field_base_url_help_xiangongyun' }
        ],
        // instance_uuid 不在快速配置管理：主实例（槽位 0）统一由「自托管实例池」页
        // 管理（添加/编辑/一键开通），写同一个配置键 xiangongyun.instance_uuid。
        configKeyMap: { api_key: 'xiangongyun.api_key', base_url: 'xiangongyun.base_url' },
        testEndpoint: null
    },

    {
        // 优云智算（Compshare，UCloud 旗下 GPU 云）自托管 ComfyUI：H3 四工作流
        // （固定实例按需开关机，空闲自动关机停费）。AccessKey ID/Secret 在
        // console.compshare.cn 控制台 → 账户中心 → API 密钥 创建（非裸 token）
        id: 'compshare_video',
        nameKey: 'provider_compshare_name',
        descKey: 'provider_compshare_video_desc',
        category: 'multimedia',
        icon: '⚡',
        docUrl: 'https://www.compshare.cn',
        lazyRecommended: false,
        displayOrder: 25,
        baseName: 'compshare',
        isOfficialAPI: false,
        impactsKey: 'provider_compshare_video_impacts',
        fields: [
            { id: 'public_key', labelKey: 'field_compshare_public_key_label', type: 'text', placeholderKey: 'field_public_key_placeholder_compshare', required: true, helpTextKey: 'field_public_key_help_compshare' },
            { id: 'private_key', labelKey: 'field_compshare_private_key_label', type: 'text', placeholderKey: 'field_private_key_placeholder_compshare', required: true, helpTextKey: 'field_private_key_help_compshare' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.compshare.cn', required: false, helpTextKey: 'field_base_url_help_compshare' }
        ],
        // instance_uuid 不在快速配置管理：主实例（槽位 0）统一由「自托管实例池」页
        // 管理（添加/编辑/一键开通），写同一个配置键 compshare.instance_uuid。
        configKeyMap: { public_key: 'compshare.public_key', private_key: 'compshare.private_key', base_url: 'compshare.base_url' },
        testEndpoint: null
    },
    {
        // AutoDL Pro 自托管 ComfyUI（api.autodl.com 容器实例 Pro，自托管实例池 provider
        // autodl_pro）：与上面的 AutoDL.Art 托管工作流 API（autodl.*，impl 108/109）是
        // 两套平台，前缀严禁混用（本卡片 autodl_pro.*）。开发者 Token 需个人实名认证；
        // AutoDL 欠费不停机，管理器有开机前余额闸门（autodl_pro.min_balance_yuan）。
        id: 'autodl_pro_video',
        nameKey: 'provider_autodl_pro_name',
        descKey: 'provider_autodl_pro_video_desc',
        category: 'multimedia',
        icon: '🖥️',
        docUrl: 'https://www.autodl.com/console/center/settings/token',
        lazyRecommended: false,
        displayOrder: 26,
        baseName: 'autodl_pro',
        isOfficialAPI: false,
        impactsKey: 'provider_autodl_pro_video_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_autodl_pro', required: true, helpTextKey: 'field_api_key_help_autodl_pro' },
            { id: 'base_url', labelKey: 'field_base_url_label_optional', type: 'url', placeholder: 'https://api.autodl.com', required: false, helpTextKey: 'field_base_url_help_autodl_pro' }
        ],
        // instance_uuid 不在快速配置管理：主实例（槽位 0）统一由「自托管实例池」页
        // 管理（添加/编辑），写同一个配置键 autodl_pro.instance_uuid。
        configKeyMap: { api_key: 'autodl_pro.api_key', base_url: 'autodl_pro.base_url' },
        testEndpoint: null
    },
    {
        // 智剧一键通（任务式托管 API：提交 + 轮询；H3 参考生 / 首尾帧 / 首帧参考混合 /
        // 视频人物替换）。形态对齐「智剧通API」：卡片**只暴露密钥**，base_url 仅在
        // config.example.yml / config_*.base.yml（或「系统配置」）配置，后台不暴露。
        // 契约见docs/drivers/《对外接口文档-智剧一键通H3视频接口.md》（第三方供应商实现）。
        id: 'yijiantong',
        nameKey: 'provider_yijiantong_name',
        descKey: 'provider_yijiantong_desc',
        category: 'multimedia',
        icon: '⚡',
        docUrl: null,
        lazyRecommended: false,
        displayOrder: 28,
        baseName: 'yijiantong',
        isOfficialAPI: false,
        impactsKey: 'provider_yijiantong_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_yijiantong', required: true, helpTextKey: 'field_api_key_help_yijiantong' }
        ],
        // base_url 不在快速配置管理：仅配置文件 / 「系统配置」可改（yijiantong.base_url）
        configKeyMap: { api_key: 'yijiantong.api_key' },
        testEndpoint: null
    },

    // ===== 其他推荐服务 =====
    {
        id: 'vidu',
        nameKey: 'provider_vidu_name',
        descKey: 'provider_vidu_desc',
        category: 'multimedia',
        icon: '🎬',
        docUrl: 'https://platform.vidu.cn/api-keys',
        lazyRecommended: false,
        displayOrder: 27,
        baseName: 'vidu',
        isOfficialAPI: false,
        impactsKey: 'provider_vidu_impacts',
        fields: [
            { id: 'token', label: 'Token', type: 'text', placeholderKey: 'field_token_placeholder_vidu', required: true, helpTextKey: 'field_token_help_quick_register' }
        ],
        configKeyMap: { token: 'vidu.token' },
        testEndpoint: null
    },

    // ===== 信息采集供应商（企业版专属，可选）=====
    // 图文转视频的第三方抓取通道：不配置时公众号走自研免登录通道（免费）；
    // 小红书抓取、受限文章兜底、评论抓取需要配置本供应商（TikHub 按次计费约 $0.01/次）。
    // 图文转视频整体为企业版专属（开源/工作室不支持），社区版禁用本配置卡片
    {
        id: 'tikhub',
        nameKey: 'provider_tikhub_name',
        descKey: 'provider_tikhub_desc',
        category: 'article_fetch',
        icon: '📥',
        docUrl: 'https://tikhub.io',
        lazyRecommended: false,
        displayOrder: 30,
        baseName: 'tikhub',
        isOfficialAPI: false,
        commercialOnly: true,
        impactsKey: 'provider_tikhub_impacts',
        fields: [
            { id: 'api_key', labelKey: 'field_api_key_label', type: 'text', placeholderKey: 'field_api_key_placeholder_tikhub', required: true, helpTextKey: 'field_api_key_help_tikhub' },
            { id: 'wechat_provider', labelKey: 'field_wechat_provider_label', type: 'select', required: false, helpTextKey: 'field_wechat_provider_help',
              options: [
                  { value: '', labelKey: 'option_wechat_provider_default' },
                  { value: 'auto', labelKey: 'option_wechat_provider_auto' },
                  { value: 'tikhub', labelKey: 'option_wechat_provider_tikhub' },
                  { value: 'self', labelKey: 'option_wechat_provider_self' }
              ] },
            { id: 'xhs_provider', labelKey: 'field_xhs_provider_label', type: 'select', required: false, helpTextKey: 'field_xhs_provider_help',
              options: [
                  { value: '', labelKey: 'option_xhs_provider_off' },
                  { value: 'tikhub', labelKey: 'option_xhs_provider_tikhub' }
              ] }
        ],
        configKeyMap: {
            api_key: 'article_fetch.tikhub_api_key',
            wechat_provider: 'article_fetch.wechat_provider',
            xhs_provider: 'article_fetch.xhs_provider'
        },
        testEndpoint: null
    }
];

// 翻译 provider 定义中的 i18n key
function translateProvider(p, tFn) {
    const translated = { ...p };
    translated.name = p.nameKey ? tFn(p.nameKey, p.nameKeyParams || {}) : (p.name || '');
    translated.description = p.descKey ? tFn(p.descKey, p.descKeyParams || {}) : (p.description || '');
    translated.impacts = p.impactsKey ? tFn(p.impactsKey).split(',').map(s => s.trim()) : (p.impacts || []);
    translated.docUrlLabel = p.docUrlLabelKey ? tFn(p.docUrlLabelKey) : (p.docUrlLabel || '');
    translated.exampleName = p.exampleName || '';
    translated.exampleUrl = p.exampleUrl || '';
    // 描述中的实例站点名渲染为超链接（静态 i18n 文案 + 常量 URL，无用户输入，直接拼接）
    translated.descriptionHtml = '';
    if (translated.exampleName && translated.exampleUrl && translated.description.includes(translated.exampleName)) {
        translated.descriptionHtml = translated.description.replace(
            translated.exampleName,
            `<a href="${translated.exampleUrl}" target="_blank" rel="noopener noreferrer" class="qc-example-link">${translated.exampleName}</a>`
        );
    }
    translated.fields = p.fields.map(f => ({
        ...f,
        label: f.labelKey ? tFn(f.labelKey) : (f.label || ''),
        placeholder: f.placeholderKey ? tFn(f.placeholderKey, f.placeholderParams || {}) : (f.placeholder || ''),
        helpText: f.helpTextKey ? tFn(f.helpTextKey) : (f.helpText || '')
    }));
    return translated;
}

// 构建 configKey -> [{ providerId, fieldId }, ...] 的反向映射（一对多）
// 同一配置键可被多个供应商共享（如 volcengine.api_key 属于火山大模型与多媒体两条目），需全部映射
const CONFIG_KEY_TO_PROVIDER_FIELD = {};
PROVIDER_DEFINITIONS.forEach(provider => {
    Object.entries(provider.configKeyMap).forEach(([fieldId, configKey]) => {
        if (!CONFIG_KEY_TO_PROVIDER_FIELD[configKey]) {
            CONFIG_KEY_TO_PROVIDER_FIELD[configKey] = [];
        }
        CONFIG_KEY_TO_PROVIDER_FIELD[configKey].push({ providerId: provider.id, fieldId });
    });
});

// 仙宫云一键开通：进行中的部署记录（sessionStorage——刷新页面可恢复续轮询，
// 关闭标签页自动清除；token 是敏感凭据，不进 localStorage）
const XGY_PROVISION_PENDING_KEY = 'xgy_provision_pending';
// 优云智算一键开通总超时：实例创建成功但一直未就绪（如公网 8188 未放行）时停止轮询，
// 避免无限空转；实例不销毁，按提示处理后可手动填 ID 或重试
const COMPSHARE_PROVISION_TIMEOUT_MS = 20 * 60 * 1000;
// 平台实例终态失败关键字（deploy 提交后可能因无货/校验失败被平台终止）
const XGY_PROVISION_FAILED_STATUS_HINTS = ['fail', 'error', 'destroy', 'expire'];

const AdminApp = {
    mixins: [window.UserModulesAdminMixin, window.UserGroupsAdminMixin, window.UserMembersAdminMixin, window.ReportsAdminMixin].filter(Boolean),
    data() {
        return {
            // 认证
            authToken: '',
            adminUser: null,
            // 后台身份（GET /api/admin/me）：全局管理员，或只能进「用户分组」页的分组管理员
            adminMe: null,
            // 身份校验结束前不渲染主内容区，避免分组管理员先闪一下仪表盘骨架
            authReady: false,

            // 版本号
            appVersion: '',

            // i18n locale (reactive for computed properties)
            locale: localStorage.getItem('zjt_locale') || 'zh-CN',

            // 当前页面
            currentPage: 'dashboard',
            
            // 仪表盘数据
            dashboard: {
                totalUsers: 0,
                // 激活用户数与上限（maxActiveUsers 为 null 表示不限，∞ 展示）
                activeUsers: null,
                maxActiveUsers: null,
                activeWorkflows3d: 0,
                loading: true,
                monthlyActiveUsers: {
                    count: null,
                    year: null,
                    month: null,
                    loading: false
                },
                modelAnalysis: {
                    days: 7,
                    startDate: '',
                    endDate: '',
                    selectedTypes: [],
                    // 趋势图默认展示数量（可选 both 混合 / rate 成功率 / count 数量）
                    chartMode: 'count',
                    loading: false,
                    models: [],
                    daily: [],
                    expandedTypes: {},
                    charts: {
                        trend: null,
                        stacked: null,
                        rose: null
                    }
                },
                // 每日统计：各用户每日算力消耗
                dailyPowerStats: {
                    days: 7,
                    startDate: '',
                    endDate: '',
                    loading: false,
                    daily: [],
                    expandedUsers: {},
                    charts: {
                        trend: null
                    }
                },
                queues: {
                    loading: true,
                    error: false,
                    overall: 'ok',
                    generatedAt: '',
                    list: []
                }
            },
            queueBacklogTimer: null,
            
            // 用户列表
            users: {
                list: [],
                total: 0,
                page: 1,
                pageSize: 20,
                loading: false,
                keyword: '',
                statusFilter: '',
                roleFilter: ''
            },

            // 敏感字段可见性控制（手机号、邮箱的小眼睛切换）
            visibleFields: {},

            marketingPublications: {
                list: [],
                total: 0,
                page: 1,
                pageSize: 20,
                statusFilter: 'pending',
                mediaTypeFilter: '',
                loading: false
            },
            
            // 算力调整弹窗
            powerModal: {
                show: false,
                userId: null,
                userName: '',
                currentPower: 0,
                amount: 0,
                reason: '',
                loading: false
            },

            // 资产库容量设置弹窗（见 docs/backend/asset_library.md）
            assetQuotaModal: {
                show: false,
                userId: null,
                userName: '',
                quotaGB: 2,
                usedText: '',
                assetCount: 0,
                assets: [],
                assetsLoading: false,
                purgingId: null,
                loading: false,
                enabled: false,
                originalEnabled: false
            },

            // 资产管理页（功能开关/全员权限/总磁盘上限，system_config 热生效）
            // 总磁盘上限管理界面以 MB 为单位滑块调节（10MB~1GB）；后端接口/存储
            // 口径仍为 total_quota_gb（GB float），读入 ×1024、保存 ÷1024 换算。
            // 「不限制」勾选对应存量 0=不限语义（滑块无法表达 0）。
            assetLib: {
                loading: false,
                saving: false,
                enabled: false,
                allowAllUsers: false,
                totalQuotaMB: 10,
                quotaUnlimited: false,
                usedText: ''
            },

            // 用户备注编辑弹窗
            remarkModal: {
                show: false,
                userId: null,
                userName: '',
                remark: '',
                loading: false
            },

            // 任务时间线（管理员排查用）
            taskTimeline: {
                queryType: 'project_id',  // project_id | ai_tool_id
                keyword: '',
                list: [],
                meta: null,
                expandedIdx: null,
                loading: false,
                error: ''
            },

            // 品牌定制（仅商业版）
            branding: {
                loading: false,
                saving: false,
                resetting: false,
                uploadingLogo: false,
                uploadingFavicon: false,
                uploadingTermsZh: false,
                uploadingTermsEn: false,
                uploadingWxGroupQr: false,
                isLogoCustom: false,
                isFaviconCustom: false,
                isTermsZhCustom: false,
                isTermsEnCustom: false,
                isWxGroupQrCustom: false,
                form: {
                    siteName: '',
                    logoUrl: '',
                    faviconUrl: '',
                    termsUrlZh: '',
                    termsUrlEn: '',
                    wxGroupQrUrl: ''
                }
            },

            // 智剧通Token有效期调整弹窗
            zjtExpireModal: {
                show: false,
                userId: null,
                userName: '',
                currentExpireAt: null,
                currentExpireAtDisplay: '',
                newExpireAt: '',
                loading: false
            },
            zjtDatePicker: null,

            // 用户详情弹窗
            userDetailModal: {
                show: false,
                user: null,
                loading: false
            },
            
            // 系统配置列表
            config: {
                list: [],
                total: 0,
                page: 1,
                pageSize: 50,
                loading: false,
                keyword: '',
                initLoading: false,
                reloadLoading: false
            },
            
            // 配置编辑弹窗
            configEditModal: {
                show: false,
                configId: null,
                configKey: '',
                value: '',
                originalValue: '',
                boolValue: false,
                valueType: 'string',
                description: '',
                isSensitive: false,
                loading: false
            },

            // RunningHub 密钥池
            runninghubKeyPool: {
                list: [],
                loading: false,
                loaded: false,
                globalApiKeyConfigured: true
            },

            // RunningHub 密钥编辑弹窗
            rhKeyEditModal: {
                show: false,
                index: null,
                apiKey: '',
                apiKeyMasked: '',
                label: '',
                maxSlots: 1,
                enabled: true,
                keyType: 'standard', // standard=普通密钥, wallet=钱包密钥（并发满时兜底）
                loading: false
            },

            // 通用自托管 ComfyUI 实例池（provider 注册表驱动）
            selfHostedPools: {
                providers: [],
                providersLoading: false,
                currentProvider: '',
                label: '',
                list: [],
                loading: false,
                saving: false,
                strategy: 'least_busy',
                // 空闲自动关机设置（后端 snapshot 下发；关闭后实例不会自动关机、持续计费）
                idleShutdownEnabled: true,
                idleShutdownMinutes: 10,
                apiKeyConfigured: false,
                poolMax: 8,
                capabilities: {},
                activeTasksTotal: 0,
                editModal: {
                    show: false,
                    slot: null,
                    instanceId: '',
                    note: '',
                    disabled: false,
                    loading: false
                },
                destroyConfirm: {
                    show: false,
                    slot: null,
                    instanceId: '',
                    loading: false
                }
            },
            
            // 配置历史弹窗
            configHistoryModal: {
                show: false,
                configKey: '',
                list: [],
                loading: false
            },
            
            // 敏感配置值查看弹窗
            sensitiveValueModal: {
                show: false,
                configKey: '',
                value: ''
            },
            
            // 快速配置弹窗（两栏模式）
            quickConfigModal: {
                show: false,
                loading: false,
                activeCategory: 'llm',
                selectedProviderIds: [],
                providerFormData: {},    // { providerId: { fieldId: value } }
                originalValues: {},      // { providerId: { fieldId: originalValue } }
                testLoading: {},         // { providerId: boolean }
                testResults: {},         // { providerId: { success: boolean, message: string } }
                saveLoading: {},         // { providerId: boolean }
                secretRevealed: {},      // { baseName::fieldId: boolean } 密钥毛玻璃是否已揭开
                leftPanelOpen: true,
                userSwitchedCategory: false  // 用户是否在配置加载期间手动切换过分类 tab
            },

            // 仙宫云一键开通弹窗（deploy 公开镜像 → 轮询就绪 → 自动写配置）
            xgyProvisionModal: {
                show: false,
                phase: 'idle',           // idle → deploying → polling → done / error
                token: '',               // 用户自己的仙宫云访问令牌（敏感，仅内存+sessionStorage）
                loading: false,          // deploy 提交请求进行中
                confirmLoading: false,   // 轮询请求进行中（防重入）
                instanceUuid: '',
                startedAt: null,         // Date.now() 提交成功时刻（用于已耗时展示与恢复）
                elapsedSeconds: 0,
                statusText: '',          // 平台实例状态（booting/running/...）
                error: '',
                force: false,            // 当前开通是否经二次确认；confirm 轮询需保持同一语义
                conflictUuid: '',        // 409 幂等提示：已绑定的实例 uuid（非空显示确认条）
                conflictPoolSize: 0,
                conflictMaxInstances: 8,
                conflictPoolFull: false,
                destroyConfirm: false,   // 销毁入口两段确认的第二段
                destroyLoading: false,   // 销毁请求进行中
                boundUuid: '',           // 当前绑定的主实例 UUID（打开弹窗时从配置实时加载）
                pollTimer: null,
                elapsedTimer: null
            },

            // 优云智算一键开通轻流程（无弹窗：运营方 AccessKey ID/Secret 已在系统配置，无需用户输入，
            // 用 confirm 二次确认 + toast 汇报进度；admin.html 零改动）
            compshareProvisionFlow: {
                submitting: false,       // create 提交请求进行中
                instanceId: '',
                startedAt: null,
                confirmLoading: false,   // 轮询请求进行中（防重入）
                pollTimer: null,
                failedPolls: 0           // 连续失败计数（超上限停止轮询，避免无限空转）
            },

            // 字段示例图灯箱（快速配置字段 helpImage 点击放大查看）
            imagePreviewModal: {
                show: false,
                src: ''
            },

            // 使用手册引导弹窗
            guideModal: {
                show: false,
                showWxGroup: false
            },

            // 官方微信群引导（来自 server-config）
            wxGroupGuideEnabled: false,
            wxGroupQrUrl: '',
            wxGroupQrProxyPath: '/api/system/wx-group-qr',

            // 实现方管理
            implementations: {
                groups: [],  // 分组数据
                loading: false,
                keyword: '',
                updating: null,  // 正在更新的实现方名称
                dragSort: {
                    driverKey: '',
                    implementationName: '',
                    targetName: '',
                    saving: false
                },
                retryGlobalEnabled: false  // 供应商自动切换总开关
            },

            // 模型管理
            models: {
                list: [],
                loading: false,
                expanded: {},          // { modelId: true }
                billing: {},           // { modelId: billingPayload }
                billingLoading: {},    // { modelId: true }
                vendors: [],           // 供应商列表（添加档位用）
                updating: null         // 'tier-{id}'
            },

            // 大模型分段计费档位弹窗（主输入：元/百万）
            billingTierModal: {
                show: false,
                loading: false,
                modelId: null,
                modelName: '',
                tierId: null,
                vendor_id: null,
                unlimited: true,
                raw_token_threshold: null,
                input_yuan_per_m: 1,
                out_yuan_per_m: 2,
                cache_yuan_per_m: 0.2,
                commission_percent: 0,
                time_period: 'normal'
            },

            // AI 改档
            // 模型管理页：本地推理服务（Ollama / vLLM）聚合配置
            localInference: {
                loading: false,
                saving: false,
                ollama: { enabled: false, base_url: 'http://localhost:11434' },
                vllm: { enabled: false, base_url: 'http://vllm-host:8000' },
            },
            billingAi: {
                instruction: '',
                filterVendorId: null,
                llmKey: '',
                llmOptions: [],
                loading: false,
                applying: false,
                confirmShow: false,
                proposal: null,
                targetModelId: null,
                // AI 改档目标计费模式：normal=通用价格 / peak_valley=高峰低谷
                targetMode: 'normal'
            },

            // 推荐模型档位（各场景性价比/效果），对应 system_config: model_catalog.scene_recos
            modelRecos: {
                loading: false,
                saving: null,   // 正在保存的场景 key
                scenes: []      // 每项含 draft.value/draft.quality 编辑态
            },

            // 实现方编辑弹窗
            implEditModal: {
                show: false,
                implementation: null,
                display_name: '',
                enabled: true,
                sort_order: 0,
                loading: false
            },

            // 实现方算力配置弹窗
            implPowerModal: {
                show: false,
                implementation: null,
                computing_power: 0,
                duration: null,
                loading: false,
                durationOptions: []  // 支持的时长选项
            },

            // 使用手册链接
            userManualUrl: 'https://bq3mlz1jiae.feishu.cn/wiki/W1h2wCK3mi1CgDk36LEcVqggnLe',
            
            // Toast消息
            toast: {
                show: false,
                message: '',
                type: 'success'
            },

            // 签到管理
            checkin: {
                enabled: false,
                baseReward: 10,
                streakBonusEnabled: false,
                streakBonuses: [], // { days, reward }
                loading: false
            },

            // 媒体缓存管理（缓存目录 media_cache.cache_dir 不开放给用户配置）
            mediaCache: {
                enabled: false,
                maxDays: 30,
                maxSizeGb: 10,
                cleanupOnStartup: false,
                cleanupIntervalHours: 24,
                loading: false
            },

            // 默认按社区版处理，避免 dashboard 尚未返回时闪现商业入口。
            isCommunityEdition: true,
            runninghubKeyPoolAvailable: false,
            userModulesAvailable: false,
            brandingAvailable: false,
            // 佣金管理/供应商自动切换为 commercial.base 商业能力：
            // 许可证未激活时显示锁定 UI（与密钥池同源 features 上报）。
            commissionAvailable: false,
            vendorAutoSwitchAvailable: false,

            // 商业包状态与许可证状态分离：包成功导入决定是否展示卡片，
            // 完整注册决定是否允许提交 Token、刷新、恢复或注销。
            enterpriseStatus: {
                package_available: false,
                registration_ready: false,
                license_control_available: false,
                registration_failed: false,
                failure_reason: '',
                enterprise_version: null,
            },

            // 许可证状态轮询：仅用于改善前端显示及时性，不是安全边界。
            // 真正的权限边界由品牌 Provider 和品牌 API 的后端 403 保证。
            licensePollTimer: null,
            licenseStatusInFlight: false,

            // 许可证状态卡片（dashboard 顶部）：展示后端派生的 state/edition/revision，
            // 让管理员能自助诊断"为什么企业版却看不到品牌入口"等问题。
            licenseStatus: {
                loading: false,
                state: null,
                reason: '',
                enforcement_mode: '',
                capabilities: null,
                license: null,
                user_quota: null,
                credential_configured: false,
            },
            // 激活表单输入框（激活成功后清空，失败时保留方便重试）。
            activateTokenInput: '',

            // 通知中心
            notifications: [],
            versionUpdate: null,
            missingBinaries: [],
            unreadCount: 0,
            typeLabels: {
                announcement: '公告',
                maintenance: '维护',
                feature: '新功能',
                security: '安全'
            },
            notificationsPollTimer: null,

            // 公告管理（本站公告，管理员配置）
            announcements: {
                list: [],
                total: 0,
                page: 1,
                pageSize: 20,
                loading: false
            },
            announcementModal: {
                show: false,
                isEdit: false,
                editId: null,
                loading: false,
                uploading: false
            },
            announcementForm: {
                title: '',
                content: '',
                level: 'info',
                popup: false,
                link_url: '',
                link_text: '',
                images: [],
                publish_at: '',
                expire_at: ''
            },

            // 常量参考
            constants: {
                groups: [],
                mappings: [],
                loading: false,
                searchKeyword: '',
                groupFilter: '',
                typeFilter: ''
            },

            // 佣金管理
            commission: {
                list: [],
                total: 0,
                page: 1,
                pageSize: 20,
                loading: false,
                statusFilter: null  // null=全部, 0=待审核, 1=已打款, 2=已驳回
            },

            // 佣金审核弹窗
            commissionReviewModal: {
                show: false,
                action: '',  // 'approve' or 'reject'
                withdrawNo: '',
                amount: 0,
                method: '',
                account: '',
                rejectReason: '',
                loading: false
            }
        };
    },
    
    computed: {
        totalPages() {
            return Math.ceil(this.users.total / this.users.pageSize);
        },

        // 签到奖励阶梯预览：与后端 checkin_service 的发放语义保持一致——
        // 达到第 N 天（含当天）起，每日奖励 = 基础 + 该档每日额外奖励，直至断签。
        // 纯前端实时计算，供管理员保存前核对跳档日，避免"一次性奖励"误读。
        checkinPreviewSegments() {
            if (!this.checkin.streakBonusEnabled) return [];
            const base = Number(this.checkin.baseReward) || 0;
            const tierMap = {};
            (this.checkin.streakBonuses || []).forEach(item => {
                const days = parseInt(item.days, 10);
                if (Number.isFinite(days) && days >= 1) {
                    const reward = parseInt(item.reward, 10);
                    tierMap[days] = Number.isFinite(reward) ? reward : 0;
                }
            });
            const thresholds = Object.keys(tierMap).map(Number).sort((a, b) => a - b);
            if (!thresholds.length) return [];
            const segments = [];
            let lower = 1;
            let bonus = 0;
            thresholds.forEach(day => {
                if (day > lower) {
                    segments.push({ from: lower, to: day - 1, reward: base + bonus, bonus, base });
                }
                bonus = tierMap[day];
                lower = day;
            });
            segments.push({ from: lower, to: null, reward: base + bonus, bonus, base });
            return segments;
        },

        // 激活用户数超过上限时在仪表盘顶部展示警告条：未激活商业版本（社区版
        // 上限 1 人）存量超限、或许可证过期回落社区口径后存量仍超上限。
        // 注意用严格大于：等于上限是"满员"（新增已被注册/启用卡点拦截，
        // 存量合法），只有超过上限才需要购买商业版或禁用用户。
        // maxActiveUsers 为 null（企业Pro/显式不限）时不警告。
        showActiveUsersQuotaWarning() {
            return (
                this.dashboard.maxActiveUsers != null &&
                this.dashboard.activeUsers != null &&
                this.dashboard.activeUsers > this.dashboard.maxActiveUsers
            );
        },

        annTotalPages() {
            return Math.ceil(this.announcements.total / this.announcements.pageSize) || 1;
        },

        enterprisePackageAvailable() {
            return Boolean(this.enterpriseStatus.package_available);
        },

        licenseControlAvailable() {
            return Boolean(this.enterpriseStatus.license_control_available);
        },

        // 激活表单显示条件：未配置凭据，或状态属于需要重新激活的异常态。
        // 已正常激活（credential_configured=true 且状态正常）时折叠隐藏。
        showActivateForm() {
            if (!this.licenseControlAvailable) return false;
            if (!this.licenseStatus.credential_configured) return true;
            return ['auth_required', 'denied', 'uninitialized'].includes(
                this.licenseStatus.state
            );
        },

        configTotalPages() {
            return Math.ceil(this.config.total / this.config.pageSize);
        },

        maskedPhone() {
            if (!this.adminUser || !this.adminUser.phone) return '';
            const phone = this.adminUser.phone;
            if (phone.length !== 11) return phone;
            return phone.substring(0, 3) + '****' + phone.substring(7);
        },

        // 仅分组管理员：没有全局管理员权限，只开放「用户管理」一个模块
        // （成员 / 分组两个页签，页面标识仍是 userGroups）。
        // 这里只收窄导航与入口，真正的边界仍由各接口的鉴权保证。
        groupAdminOnly() {
            return Boolean(this.adminMe && this.adminMe.is_group_admin && !this.adminMe.is_global_admin);
        },

        filteredImplementationGroups() {
            let groups = this.implementations.groups;

            if (this.implementations.keyword) {
                const keyword = this.implementations.keyword.toLowerCase();
                groups = groups.map(group => ({
                    ...group,
                    implementations: group.implementations.filter(item =>
                        item.name.toLowerCase().includes(keyword) ||
                        item.display_name.toLowerCase().includes(keyword)
                    )
                })).filter(group => group.implementations.length > 0);
            }

            return groups;
        },

        // 顶部全局「负责模型」当前展示名
        billingAiCurrentLabel() {
            const opts = this.billingAi.llmOptions || [];
            const cur = opts.find(o => o.key === this.billingAi.llmKey);
            return cur ? cur.label : (this.billingAi.llmKey || 'deepseek-v4-pro');
        },

        filteredConstantsClasses() {
            let allClasses = [];
            for (const group of this.constants.groups) {
                if (this.constants.groupFilter && group.group_id !== this.constants.groupFilter) continue;
                for (const cls of group.classes) {
                    if (this.constants.typeFilter) {
                        const hasType = cls.members.some(m => m.type === this.constants.typeFilter);
                        if (!hasType) continue;
                    }
                    if (this.constants.searchKeyword) {
                        const kw = this.constants.searchKeyword.toLowerCase();
                        const match = cls.class_name.toLowerCase().includes(kw)
                            || cls.description.toLowerCase().includes(kw)
                            || cls.members.some(m => m.name.toLowerCase().includes(kw) || String(m.value).toLowerCase().includes(kw) || (m.label && m.label.toLowerCase().includes(kw)));
                        if (!match) continue;
                    }
                    allClasses.push(cls);
                }
            }
            return allClasses;
        },

        minDate() {
            const today = new Date();
            const year = today.getFullYear();
            const month = String(today.getMonth() + 1).padStart(2, '0');
            const day = String(today.getDate()).padStart(2, '0');
            return `${year}-${month}-${day}`;
        },

        /**
         * HTTPS 页面 + HTTP 外链图 → 走后端同源代理，避免混合内容拦截
         */
        wxGroupQrDisplayUrl() {
            const url = this.wxGroupQrUrl;
            if (!url) return '';
            if (url.startsWith('/')) return url;
            try {
                const isHttpsPage = window.location && window.location.protocol === 'https:';
                if (isHttpsPage && /^http:\/\//i.test(url)) {
                    return this.wxGroupQrProxyPath || '/api/system/wx-group-qr';
                }
            } catch (e) {
                // ignore
            }
            return url;
        },

        // ===== 快速配置相关计算属性 =====

        providersByCategory() {
            // 推荐供应商（lazyRecommended，带 ★ 徽章）优先排在前面，同组内再按 displayOrder 排序
            const sortByOrder = (items) => [...items].sort((a, b) => {
                const recDiff = (b.lazyRecommended ? 1 : 0) - (a.lazyRecommended ? 1 : 0);
                return recDiff !== 0 ? recDiff : (a.displayOrder || 999) - (b.displayOrder || 999);
            });
            const result = {};
            Object.keys(CATEGORY_LABELS).forEach(cat => {
                // 支持 showInCategories 属性，让一个 provider 可以在多个分类中显示
                result[cat] = sortByOrder(PROVIDER_DEFINITIONS.filter(p =>
                    p.category === cat || (p.showInCategories && p.showInCategories.includes(cat))
                ).map(p => translateProvider(p, this.t.bind(this))));
            });
            return result;
        },

        lazyRecommendedProviderIds() {
            return PROVIDER_DEFINITIONS.filter(p => p.lazyRecommended).map(p => p.id);
        },

        selectedProvidersDetail() {
            // 依赖 locale 使其在语言切换时响应式更新
            const _ = this.locale;
            // 按 baseName 分组，合并同组的字段和配置
            const groups = {};
            const fieldIds = {};
            const impactSets = {};

            this.quickConfigModal.selectedProviderIds.forEach(id => {
                const p = PROVIDER_DEFINITIONS.find(d => d.id === id);
                if (!p) return;
                const base = p.baseName || p.id;

                if (!groups[base]) {
                    groups[base] = { ...p, fields: [...p.fields], configKeyMap: { ...p.configKeyMap } };
                    fieldIds[base] = new Set(p.fields.map(f => f.id));
                    impactSets[base] = new Set(p.impactsKey ? this.t(p.impactsKey).split(',').map(s => s.trim()) : (p.impacts || []));
                } else {
                    // 合并字段（按 field.id 去重）
                    p.fields.forEach(field => {
                        if (!fieldIds[base].has(field.id)) {
                            groups[base].fields.push(field);
                            groups[base].configKeyMap[field.id] = p.configKeyMap[field.id];
                            fieldIds[base].add(field.id);
                        }
                    });
                    // 合并 impacts
                    const pImpacts = p.impactsKey ? this.t(p.impactsKey).split(',').map(s => s.trim()) : (p.impacts || []);
                    pImpacts.forEach(imp => impactSets[base].add(imp));
                    groups[base].impacts = [...impactSets[base]];
                }
            });

            // 翻译并返回
            const tFn = this.t.bind(this);
            return Object.values(groups).map(g => translateProvider(g, tFn)).sort((a, b) =>
                (a.displayOrder || 999) - (b.displayOrder || 999)
            );
        },

        categoryStatus() {
            const status = {};
            Object.keys(CATEGORY_LABELS).forEach(cat => { status[cat] = false; });
            this.quickConfigModal.selectedProviderIds.forEach(id => {
                const provider = PROVIDER_DEFINITIONS.find(p => p.id === id);
                if (!provider) return;
                // 支持 showInCategories 属性
                if (provider.showInCategories && provider.showInCategories.length > 0) {
                    provider.showInCategories.forEach(cat => { status[cat] = true; });
                } else if (provider.category) {
                    status[provider.category] = true;
                }
            });
            return status;
        },

        // 与右侧配置卡片一致：按 baseName 去重（火山大模型/多媒体等跨分类共享键只算 1 个）
        selectedCount() {
            return this.selectedProvidersDetail.length;
        },

        configuredCount() {
            return this.selectedProvidersDetail.filter(p => this.isProviderConfigured(p.id)).length;
        },

        configuredProgress() {
            const total = this.selectedCount;
            if (total === 0) return 0;
            return Math.round((this.configuredCount / total) * 100);
        },

        progressBarWidth() {
            return this.configuredProgress + '%';
        },

        // 暴露常量给模板
        categoryLabels() {
            // 依赖 locale 使其在语言切换时响应式更新
            const _ = this.locale;
            return {
                llm: this.t('category_llm'),
                multimedia: this.t('category_multimedia'),
                article_fetch: this.t('category_article_fetch')
            };
        },
        categoryDescriptions() {
            const _ = this.locale;
            return {
                llm: this.t('category_llm_desc'),
                multimedia: this.t('category_multimedia_desc'),
                article_fetch: this.t('category_article_fetch_desc')
            };
        },

        commissionTotalPages() {
            return Math.ceil(this.commission.total / this.commission.pageSize);
        }
    },
    
    mounted() {
        this.initI18n().then(() => {
            this.initModelAnalysisDates();
            this.initDailyPowerStatsDates();
            window.addEventListener('resize', this.resizeModelAnalysisCharts);
                const authReady = this.initAuth();
                this.fetchServerConfig();
                this.pollNotifications();
                this.notificationsPollTimer = setInterval(() => this.pollNotifications(), 30000);
                // 许可证状态轮询：管理员身份验证在 initAuth 内完成，
                // 这里仅启动定时器；首次拉取在 initAuth 成功后触发。
                // 仅分组管理员无权访问许可证接口（403 会被当成失去后台权限），不启动。
                Promise.resolve(authReady).then(() => {
                    if (this.groupAdminOnly) return;
                    this.licensePollTimer = setInterval(() => this.pollLicenseStatus(), 60000);
                });
        });
    },

    unmounted() {
        window.removeEventListener('resize', this.resizeModelAnalysisCharts);
        if (this.notificationsPollTimer) clearInterval(this.notificationsPollTimer);
        if (this.licensePollTimer) clearInterval(this.licensePollTimer);
        this.stopQueueBacklogPoll();
        this.stopXgyProvisionTimers();
        Object.values(this.dashboard.modelAnalysis.charts || {}).forEach(chart => {
            if (chart) chart.dispose();
        });
        Object.values(this.dashboard.dailyPowerStats.charts || {}).forEach(chart => {
            if (chart) chart.dispose();
        });
    },

    methods: {
        // 认证错误处理（401 清除本地存储并跳转登录；403 为"已登录但非管理员"，保留登录态仅跳转）
        handleAuthError(status) {
            if (status === 401) {
                localStorage.removeItem('auth_token');
                localStorage.removeItem('phone');
                localStorage.removeItem('email');
                localStorage.removeItem('user_id');
                localStorage.removeItem('invite_code');
                window.location.href = '/index.html';
            } else if (status === 403) {
                window.location.href = '/index.html';
            }
        },

        // i18n 翻译方法（引用 this.locale 使其响应式）
        t(key, params = {}) {
            // this.locale 是响应式依赖，语言切换时会触发模板重新渲染
            const _ = this.locale;
            if (window.ZJTi18n) {
                return window.ZJTi18n.t(key, params) || key;
            }
            return key;
        },

        // 初始化 i18n
        async initI18n() {
            if (window.ZJTi18n) {
                const locale = localStorage.getItem('zjt_locale') || 'zh-CN';
                await window.ZJTi18n.setLocale(locale, ['admin', 'common']);
                this.locale = locale;

                // 监听语言变化事件（由切换器触发）
                window.ZJTi18n.on('locale-changed', (data) => {
                    this.locale = data.locale || window.ZJTi18n.getLocale();
                    this.$nextTick(() => {
                        if (window.ZJTi18nDOM) {
                            window.ZJTi18nDOM.scanDOM(document.body);
                        }
                    });
                });

                this.$nextTick(() => {
                    if (window.ZJTi18nDOM) {
                        window.ZJTi18nDOM.scanDOM(document.body);
                    }
                    if (window.ZJTi18nSwitcher) {
                        window.ZJTi18nSwitcher.render('i18nSwitcher');
                    }
                });
            }
        },

        // 初始化智剧通日期选择器
        initZjtDatePicker() {
            const elem = document.getElementById("zjtExpireDatePicker");
            if (!elem) {
                console.error("zjtExpireDatePicker element not found");
                return;
            }

            // 如果已存在实例，先销毁
            if (this.zjtDatePicker) {
                this.zjtDatePicker.destroy();
                this.zjtDatePicker = null;
            }

            // 创建新实例，使用中文配置
            this.zjtDatePicker = flatpickr(elem, {
                dateFormat: "Y-m-d",
                allowInput: true,
                minDate: "today",
                disableMobile: true,
                locale: "zh",
                onChange: (selectedDates, dateStr) => {
                    this.zjtExpireModal.newExpireAt = dateStr || '';
                }
            });
        },
        // 获取服务器配置（版本号）
        async fetchServerConfig() {
            try {
                const response = await axios.get('/api/system/server-config');
                if (response.data.code === 0) {
                    this.appVersion = response.data.data.version || '';
                    this.wxGroupGuideEnabled = !!response.data.data.wx_group_guide_enabled;
                    this.wxGroupQrUrl = response.data.data.wx_group_qr_url || '';
                    this.wxGroupQrProxyPath = response.data.data.wx_group_qr_proxy_path
                        || '/api/system/wx-group-qr';
                }
            } catch (error) {
                console.error('Failed to fetch server config:', error);
            }
        },

        // 初始化认证
        initAuth() {
            // 兼容期双写：优先读 localStorage.auth_token；无 token 时 verifyAdmin
            // 仍可走 cookie 翻译（管理接口走 Authorization 头）。
            this.authToken = localStorage.getItem('auth_token') || '';

            // 验证管理员权限
            return this.verifyAdmin();
        },
        
        // 验证管理员权限
        async verifyAdmin() {
            try {
                // 先确认后台身份：全局管理员加载完整后台；仅分组管理员只进入
                // 「用户管理」模块。两者都不是时 /me 返回 403，走下方的无权限处理。
                const meResponse = await axios.get('/api/admin/me', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (meResponse.data.code !== 0 || !meResponse.data.data) {
                    // /me 只会返回「200 + 身份」或 401/403；异常响应一律按无权限处理
                    throw Object.assign(new Error('unexpected /me response'), {
                        response: { status: 403, data: {} },
                    });
                }
                this.adminMe = meResponse.data.data;
                this.adminUser = { phone: localStorage.getItem('phone') || '' };

                if (this.groupAdminOnly) {
                    // 分组管理员：不请求仪表盘、全量用户、报表等全局接口；
                    // 默认停在「成员」页签（范围内成员的平铺列表）
                    this.currentPage = 'userGroups';
                    this.userGroupTab = 'members';
                    await this.loadUserGroups(true);
                    await this.loadScopeMembers(true);
                    return;
                }

                const response = await axios.get('/api/admin/dashboard', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                
                if (response.data.code === 0) {
                    // 获取当前用户信息
                    const phone = localStorage.getItem('phone') || '';
                    this.adminUser = { phone };
                    
                    // 加载仪表盘数据
                    this.dashboard.totalUsers = response.data.data.total_users;
                    this.dashboard.activeUsers = response.data.data.active_users ?? null;
                    this.dashboard.maxActiveUsers = response.data.data.max_active_users ?? null;
                    this.dashboard.activeWorkflows3d = response.data.data.active_workflows_3d;
                    this.dashboard.loading = false;

                    this.isCommunityEdition = Boolean(
                        response.data.data.is_community_edition
                    );
                    this.applyEnterpriseStatus(response.data.data.enterprise);
                    this.runninghubKeyPoolAvailable = Boolean(
                        response.data.data.features?.runninghub_key_pool
                    );
                    // 佣金管理与供应商自动切换跟随许可证激活状态
                    this.commissionAvailable = Boolean(
                        response.data.data.features?.commission
                    );
                    this.vendorAutoSwitchAvailable = Boolean(
                        response.data.data.features?.vendor_auto_switch
                    );
                    // 接口模块（用户模块）随商业版 enterprise 包提供，社区版显示锁定卡片
                    this.userModulesAvailable = Boolean(
                        response.data.data.features?.user_modules
                    );
                    // 品牌定制可用性由后端 features.branding 派生，前端不重复实现授权规则。
                    this.applyBrandingAvailability(response.data.data.features?.branding);

                    // 默认加载用户列表
                    this.loadUsers();

                    // 默认加载模型成功率分析
                    this.loadModelAnalysis();

                    // 默认加载每日统计（各用户每日算力消耗）
                    this.loadDailyPowerStats();

                    // 首页队列积压看板（15s 轮询，切走页面后停止）
                    this.loadQueueBacklog(false);
                    this.startQueueBacklogPoll();

                    // 检查 URL 参数，是否需要自动打开快速配置
                    this.checkQuickConfigParam();

                    // 首次拉取许可证状态（不等待第一个 60 秒），
                    // 用于在管理员打开页面后立即同步最新的品牌权限。
                    this.pollLicenseStatus();
                }
            } catch (error) {
                console.error('Admin verification failed:', error);
                const detail = error?.response?.data?.detail || '';
                if (detail.includes('管理员权限') || error?.response?.status === 403) {
                    this.showToast(this.t('toast_no_admin_permission'), 'error');
                    setTimeout(() => {
                        window.location.href = '/';
                    }, 1500);
                } else if (error?.response?.status === 401) {
                    this.showToast(this.t('toast_login_expired'), 'error');
                    setTimeout(() => {
                        window.location.href = '/?login=1&redirect_url=/admin';
                    }, 1500);
                } else {
                    this.showToast(this.t('toast_load_failed') + ': ' + detail, 'error');
                }
            } finally {
                // 无论身份校验成功与否都放出主内容区：失败路径靠上方 toast + 跳转收尾
                this.authReady = true;
            }
        },

        // 统一应用品牌定制可用性。dashboard 接口和许可证状态轮询都调用它，
        // 避免在不同入口重复实现授权判断。当可用性从 true 变 false 且用户
        // 正停留在品牌页时，自动切回仪表盘并提示。
        applyBrandingAvailability(available) {
            const wasAvailable = this.brandingAvailable;
            this.brandingAvailable = Boolean(available);

            if (
                wasAvailable &&
                !this.brandingAvailable &&
                this.currentPage === 'branding'
            ) {
                this.currentPage = 'dashboard';
                this.loadDashboard();
                this.startQueueBacklogPoll();
                this.showToast(this.t('branding_permission_revoked'), 'warning');
            }
        },

        applyEnterpriseStatus(data) {
            this.enterpriseStatus = {
                package_available: Boolean(data?.package_available),
                registration_ready: Boolean(data?.registration_ready),
                license_control_available: Boolean(
                    data?.license_control_available
                ),
                registration_failed: Boolean(data?.registration_failed),
                failure_reason: data?.failure_reason || '',
                enterprise_version: data?.enterprise_version || null,
            };

            // 控制面不可用时不得保留旧的许可证/品牌可用状态，也不得继续轮询。
            if (!this.enterpriseStatus.license_control_available) {
                this.licenseStatus = {
                    loading: false,
                    state: null,
                    reason: '',
                    enforcement_mode: '',
                    capabilities: null,
                    license: null,
                    user_quota: null,
                    credential_configured: false,
                };
                this.applyBrandingAvailability(false);
            }
        },

        // 许可证 edition 的展示名（i18n key：license_edition_<value>）。
        // 未知值原样展示，便于排查新 edition 未同步 i18n 的情况。
        editionLabel(edition) {
            if (!edition) return '-';
            const key = 'license_edition_' + edition;
            const translated = this.t(key);
            return translated === key ? edition : translated;
        },

        // 统一把后端 status 响应应用到本地：同时刷新状态卡片和品牌可用性，
        // 保证 dashboard 卡片、菜单可见性、轮询三者数据一致。
        applyLicenseStatus(data) {
            this.licenseStatus = {
                loading: false,
                state: data?.state || null,
                reason: data?.reason || '',
                enforcement_mode: data?.enforcement_mode || '',
                capabilities: data?.capabilities || null,
                license: data?.license || null,
                user_quota: data?.user_quota || null,
                credential_configured: Boolean(data?.credential_configured),
            };
            this.applyBrandingAvailability(data?.capabilities?.branding);
        },

        // 许可证状态卡片样式类（按 state 着色）：直接用 licenseStatus.state，
        // 模板里 :class="licenseStatus.state || 'uninitialized'"，无需此方法。

        // 显式加载一次许可证状态（用于切到 dashboard 时刷新卡片）。
        async loadLicenseStatus() {
            if (!this.licenseControlAvailable) return;
            if (!this.authToken && localStorage.getItem('logged_in') !== '1') return;
            this.licenseStatus.loading = true;
            try {
                const response = await axios.get(
                    '/api/admin/commercial-license/status',
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data?.code === 0) {
                    this.applyLicenseStatus(response.data.data);
                }
            } catch (error) {
                const status = error?.response?.status;
                if (status === 401 || status === 403) {
                    this.handleAuthError(status);
                }
            } finally {
                this.licenseStatus.loading = false;
            }
        },

        // 许可证状态轮询：读取后端派生的 capabilities.branding（单一数据源），
        // 不在前端解析 edition/claims。临时网络错误保持上次结果；
        // 401/403 走现有认证失效流程。
        async pollLicenseStatus() {
            // 仅分组管理员无权访问许可证接口，403 会被 handleAuthError 当成失去后台权限
            if (this.groupAdminOnly) return;
            // 许可证控制面未完整注册时跳过，避免社区版和注册失败状态打 404。
            if (!this.licenseControlAvailable) return;
            if (this.licenseStatusInFlight) return;
            if (!this.authToken && localStorage.getItem('logged_in') !== '1') return;
            this.licenseStatusInFlight = true;
            try {
                const response = await axios.get(
                    '/api/admin/commercial-license/status',
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data?.code === 0) {
                    this.applyLicenseStatus(response.data.data);
                }
            } catch (error) {
                const status = error?.response?.status;
                if (status === 401 || status === 403) {
                    this.handleAuthError(status);
                }
                // 其它（网络/超时/5xx）保持上次结果，安全边界由品牌 API 403 兜底。
            } finally {
                this.licenseStatusInFlight = false;
            }
        },

        // 立即刷新租约（不等后台 60s 轮询）。用于确认是否已取得新 revision。
        async refreshLicense() {
            await this._postLicenseAction('/api/admin/commercial-license/refresh', 'license_btn_refresh');
        },

        // 恢复许可证：清除本地注销标记并重新 lease。
        // 这是解决"企业版却看不到品牌入口（因本地已注销）"问题的关键入口。
        async reactivateLicense() {
            await this._postLicenseAction('/api/admin/commercial-license/reactivate', 'license_btn_reactivate');
        },

        // 注销许可证：本地注销并停止后台刷新。会再次触发"看不到品牌入口"现象，
        // 因此需要二次确认。
        async confirmDeactivateLicense() {
            if (!confirm(this.t('license_deactivate_confirm'))) return;
            await this._postLicenseAction('/api/admin/commercial-license/deactivate', 'license_btn_deactivate');
        },

        // 三个操作的公共实现：POST 后用最新 status 覆盖本地状态并提示。
        async _postLicenseAction(url, actionKey) {
            if (!this.licenseControlAvailable) return;
            if ((!this.authToken && localStorage.getItem('logged_in') !== '1') || this.licenseStatusInFlight) return;
            this.licenseStatusInFlight = true;
            try {
                const response = await axios.post(url, null, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                });
                if (response.data?.code === 0) {
                    this.applyLicenseStatus(response.data.data);
                    this.showToast(this.t('license_action_done'), 'success');
                }
            } catch (error) {
                const status = error?.response?.status;
                if (status === 401 || status === 403) {
                    this.handleAuthError(status);
                } else {
                    this.showToast(
                        this.t('license_action_failed') + ': ' + (error?.response?.data?.detail || ''),
                        'error'
                    );
                }
            } finally {
                this.licenseStatusInFlight = false;
            }
        },

        // 用候选 Token 原子化激活许可证。后端会先试 lease+验签（不落盘），
        // 成功后才落盘、清注销标记、刷新状态；失败时保留旧凭据、不清空输入框。
        async activateLicense() {
            if (!this.licenseControlAvailable) return;
            const token = (this.activateTokenInput || '').trim();
            if (!token) {
                this.showToast(this.t('license_activate_empty'), 'warning');
                return;
            }
            if ((!this.authToken && localStorage.getItem('logged_in') !== '1') || this.licenseStatusInFlight) return;
            this.licenseStatusInFlight = true;
            try {
                const response = await axios.post(
                    '/api/admin/commercial-license/activate',
                    { account_token: token },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data?.code === 0) {
                    this.applyLicenseStatus(response.data.data);
                    // 成功后清空输入框（敏感信息不应在前端残留）。
                    this.activateTokenInput = '';
                    // 按 edition 区分提示，避免工作室/企业Lite 用户以为激活失败。
                    const edition = response.data.data?.license?.edition;
                    if (edition === 'studio' || edition === 'studio_lite') {
                        this.showToast(this.t('license_activate_success_studio'), 'warning');
                    } else if (edition === 'enterprise_lite') {
                        this.showToast(this.t('license_activate_success_enterprise_lite'), 'warning');
                    } else {
                        this.showToast(this.t('license_activate_success_enterprise'), 'success');
                    }
                }
            } catch (error) {
                const status = error?.response?.status;
                if (status === 401 || status === 403) {
                    this.handleAuthError(status);
                } else {
                    // 失败不清空输入框，方便用户修改后重试；不改动本地状态。
                    this.showToast(
                        this.t('license_activate_failed') + ': ' + (error?.response?.data?.detail || ''),
                        'error'
                    );
                }
            } finally {
                this.licenseStatusInFlight = false;
            }
        },

        // 检查 URL 参数是否需要打开快速配置
        checkQuickConfigParam() {
            const urlParams = new URLSearchParams(window.location.search);
            if (urlParams.get('quick_config') === '1') {
                // 切换到系统配置页面
                this.switchPage('config');
                // 延迟打开快速配置弹窗（等待配置列表加载）
                setTimeout(() => {
                    this.openQuickConfigModal();
                    // 显示欢迎提示
                    this.showToast(this.t('toast_welcome_admin'), 'success');
                }, 500);
                // 清除 URL 参数
                window.history.replaceState({}, document.title, '/admin');
            }
        },
        
        // 切换页面
        switchPage(page) {
            // 仅分组管理员只能停留在「用户管理」页（导航已收窄，这里兜住手输/残留调用）。
            if (this.groupAdminOnly && page !== 'userGroups') return;
            // 品牌页前置拒绝：避免缓存残留导致无权限用户进入品牌页。
            // 真正的安全边界仍由品牌 API 的 403 保证。
            if (page === 'branding' && !this.brandingAvailable) {
                this.currentPage = 'dashboard';
                this.loadDashboard();
                this.startQueueBacklogPoll();
                return;
            }
            this.currentPage = page;
            if (page === 'dashboard') {
                this.loadDashboard();
                // 切到仪表盘时刷新许可证状态卡片（商业版才有数据）。
                this.loadLicenseStatus();
                this.startQueueBacklogPoll();
            } else {
                this.stopQueueBacklogPoll();
            }
            if (page === 'users') {
                this.loadUsers();
            } else if (page === 'assetlib') {
                this.loadAssetLibConfig();
            } else if (page === 'config') {
                this.loadConfigs();
            } else if (page === 'checkin') {
                this.loadCheckinConfig();
            } else if (page === 'mediaCache') {
                this.loadMediaCacheConfig();
            } else if (page === 'implementations') {
                this.loadImplementations();
            } else if (page === 'userModules') {
                if (this.userModulesAvailable) this.loadUserModules();
            } else if (page === 'userGroups') {
                this.loadUserGroups();
                // 分组管理员的「成员」页签与分组列表一起懒加载
                if (this.groupAdminOnly) this.loadScopeMembers();
            } else if (page === 'reports') {
                this.loadMonthlyGroupReport();
            } else if (page === 'runninghubKeyPool') {
                if (this.runninghubKeyPoolAvailable) {
                    this.loadRunninghubKeyPool();
                }
            } else if (page === 'selfHostedPools') {
                this.loadSelfHostedPoolProviders();
            } else if (page === 'marketingPublications') {
                this.loadMarketingPublications();
            } else if (page === 'announcements') {
                this.loadAnnouncements();
            } else if (page === 'models') {
                this.loadModels();
                this.loadLocalInferenceConfig();
                this.loadModelRecos();
            } else if (page === 'constants') {
                this.loadConstants();
            } else if (page === 'commission') {
                if (this.commissionAvailable) {
                    this.loadCommissionWithdrawals();
                }
            } else if (page === 'taskTimeline') {
                // 任务时间线：按需手动查询，不自动加载
            } else if (page === 'branding') {
                if (this.brandingAvailable) {
                    this.loadBranding();
                }
            }
        },

        async loadTaskTimeline() {
            const kw = (this.taskTimeline.keyword || '').trim();
            if (!kw) {
                this.taskTimeline.error = this.t('timeline_input_required');
                this.taskTimeline.list = [];
                this.taskTimeline.meta = null;
                return;
            }
            this.taskTimeline.loading = true;
            this.taskTimeline.error = '';
            this.taskTimeline.expandedIdx = null;
            try {
                const params = {};
                if (this.taskTimeline.queryType === 'project_id') {
                    params.project_id = kw;
                } else {
                    const id = parseInt(kw, 10);
                    if (isNaN(id) || id <= 0) {
                        this.taskTimeline.error = this.t('timeline_invalid_ai_tool_id');
                        this.taskTimeline.list = [];
                        this.taskTimeline.meta = null;
                        return;
                    }
                    params.ai_tool_id = id;
                }
                const response = await axios.get('/api/admin/ai-tools/timeline', {
                    params,
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                const data = (response.data && response.data.data) || {};
                this.taskTimeline.list = data.timeline || [];
                this.taskTimeline.meta = {
                    ai_tool_id: data.ai_tool_id,
                    project_id: data.project_id,
                    status: data.status
                };
            } catch (err) {
                this.taskTimeline.error = (err && err.response && err.response.data && (err.response.data.detail || err.response.data.message)) || this.t('timeline_load_failed');
                this.taskTimeline.list = [];
                this.taskTimeline.meta = null;
            } finally {
                this.taskTimeline.loading = false;
            }
        },
        toggleTimelineDetail(idx) {
            this.taskTimeline.expandedIdx = (this.taskTimeline.expandedIdx === idx) ? null : idx;
        },
        timelineEventLabel(type) {
            const map = {
                record_created: '记录创建', task_started: '开始处理', slot_delayed: '槽位延迟',
                implementation_selected: '选定实现方', submitted: '已提交', status_check: '状态轮询',
                upstream_succeeded: '上游成功', upstream_failed: '上游失败', download_started: '开始下载',
                download_completed: '下载完成', cdn_uploaded: 'CDN上传', retry_scheduled: '安排重试',
                max_retry_exceeded: '重试上限', task_completed: '任务完成', exception: '异常', pipeline_step: '流水线步骤'
            };
            return map[type] || type;
        },

        // ==================== 品牌定制（仅商业版） ====================

        async loadBranding() {
            this.branding.loading = true;
            try {
                const response = await axios.get('/api/admin/branding', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data && response.data.code === 0) {
                    const d = response.data.data;
                    this.branding.form.siteName = d.site_name || '';
                    this.branding.form.logoUrl = d.logo_url || '';
                    this.branding.form.faviconUrl = d.favicon_url || '';
                    this.branding.form.termsUrlZh = d.terms_url_zh || '';
                    this.branding.form.termsUrlEn = d.terms_url_en || '';
                    this.branding.form.wxGroupQrUrl = d.wx_group_qr_url || '';
                    this.branding.isLogoCustom = !!d.is_logo_custom;
                    this.branding.isFaviconCustom = !!d.is_favicon_custom;
                    this.branding.isTermsZhCustom = !!d.is_terms_zh_custom;
                    this.branding.isTermsEnCustom = !!d.is_terms_en_custom;
                    this.branding.isWxGroupQrCustom = !!d.is_wx_group_qr_custom;
                }
            } catch (err) {
                const msg = (err && err.response && err.response.data && (err.response.data.detail || err.response.data.message)) || this.t('branding_load_failed');
                this.showToast(msg, 'error');
            } finally {
                this.branding.loading = false;
            }
        },

        async saveBranding() {
            this.branding.saving = true;
            try {
                const response = await axios.put('/api/admin/branding', {
                    site_name: this.branding.form.siteName
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data && response.data.code === 0) {
                    this.showToast(response.data.message || this.t('branding_save_success'), 'success');
                } else {
                    this.showToast((response.data && response.data.message) || this.t('branding_save_failed'), 'error');
                }
            } catch (err) {
                const msg = (err && err.response && err.response.data && (err.response.data.detail || err.response.data.message)) || this.t('branding_save_failed');
                this.showToast(msg, 'error');
            } finally {
                this.branding.saving = false;
            }
        },

        async uploadBrandingAsset(assetType, event) {
            const file = event.target.files && event.target.files[0];
            if (!file) return;
            // 清空 input value 以便重复选择同一文件
            event.target.value = '';

            // 设置对应上传中状态
            const uploadingKey = {
                logo: 'uploadingLogo',
                favicon: 'uploadingFavicon',
                terms_zh: 'uploadingTermsZh',
                terms_en: 'uploadingTermsEn',
                wx_group_qr: 'uploadingWxGroupQr'
            }[assetType];
            if (uploadingKey) this.branding[uploadingKey] = true;

            const formData = new FormData();
            formData.append('file', file);
            formData.append('asset_type', assetType);

            try {
                const response = await axios.post('/api/admin/branding/upload', formData, {
                    headers: {
                        'Authorization': `Bearer ${this.authToken}`,
                        'Content-Type': 'multipart/form-data'
                    }
                });
                if (response.data && response.data.code === 0) {
                    // 刷新全部配置（拿到新的 URL 和 is_*_custom 标志）
                    await this.loadBranding();
                    this.showToast(response.data.message || this.t('branding_upload_success'), 'success');
                } else {
                    this.showToast((response.data && response.data.message) || this.t('branding_upload_failed'), 'error');
                }
            } catch (err) {
                const msg = (err && err.response && err.response.data && (err.response.data.detail || err.response.data.message)) || this.t('branding_upload_failed');
                this.showToast(msg, 'error');
            } finally {
                if (uploadingKey) this.branding[uploadingKey] = false;
            }
        },

        async resetBranding() {
            if (!confirm(this.t('branding_reset_confirm'))) return;
            this.branding.resetting = true;
            try {
                const response = await axios.post('/api/admin/branding/reset', {}, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data && response.data.code === 0) {
                    await this.loadBranding();
                    this.showToast(response.data.message || this.t('branding_reset_success'), 'success');
                } else {
                    this.showToast((response.data && response.data.message) || this.t('branding_reset_failed'), 'error');
                }
            } catch (err) {
                const msg = (err && err.response && err.response.data && (err.response.data.detail || err.response.data.message)) || this.t('branding_reset_failed');
                this.showToast(msg, 'error');
            } finally {
                this.branding.resetting = false;
            }
        },

        async loadMarketingPublications(page = 1) {
            this.marketingPublications.loading = true;
            this.marketingPublications.page = page;
            try {
                const response = await axios.get('/api/admin/marketing-publications', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params: {
                        page: this.marketingPublications.page,
                        page_size: this.marketingPublications.pageSize,
                        status: this.marketingPublications.statusFilter || undefined,
                        media_type: this.marketingPublications.mediaTypeFilter || undefined
                    }
                });
                if (response.data.code === 0) {
                    const data = response.data.data || {};
                    this.marketingPublications.list = data.data || [];
                    this.marketingPublications.total = data.total || 0;
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('marketing_review_load_failed'), 'error');
            } finally {
                this.marketingPublications.loading = false;
            }
        },

        async reviewMarketingPublication(item, action) {
            const note = action === 'reject' ? window.prompt(this.t('marketing_review_reject_reason'), '') : '';
            if (action === 'reject' && note === null) return;
            try {
                const response = await axios.post(
                    `/api/admin/marketing-publications/${item.id}/${action}`,
                    { review_note: note || '' },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('operation_success'), 'success');
                    this.loadMarketingPublications(this.marketingPublications.page);
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        applyMarketingReviewVideoAspect(event) {
            const video = event && event.target;
            if (!video || !video.videoWidth || !video.videoHeight) return;
            if (video.videoHeight <= video.videoWidth) return;
            const wrap = video.closest('.marketing-review-thumb-wrap');
            if (wrap) {
                wrap.style.height = 'auto';
                wrap.style.aspectRatio = `${video.videoWidth} / ${video.videoHeight}`;
            }
        },

        getMarketingStatusText(status) {
            const map = {
                pending: this.t('marketing_status_pending'),
                approved: this.t('marketing_status_approved'),
                rejected: this.t('marketing_status_rejected'),
                hidden: this.t('marketing_status_hidden'),
                cancelled: this.t('marketing_status_cancelled')
            };
            return map[status] || status;
        },
        
        // 加载仪表盘
        async loadDashboard() {
            this.dashboard.loading = true;
            try {
                const response = await axios.get('/api/admin/dashboard', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.isCommunityEdition = Boolean(
                        response.data.data.is_community_edition
                    );
                    this.applyEnterpriseStatus(response.data.data.enterprise);
                    this.dashboard.totalUsers = response.data.data.total_users;
                    this.dashboard.activeUsers = response.data.data.active_users ?? null;
                    this.dashboard.maxActiveUsers = response.data.data.max_active_users ?? null;
                    this.dashboard.activeWorkflows3d = response.data.data.active_workflows_3d;
                    // dashboard 的 features.branding 由后端动态派生，这里同步一次
                    this.userModulesAvailable = Boolean(
                        response.data.data.features?.user_modules
                    );
                    // 品牌可用性，避免在许可证状态轮询暂时失败时菜单停留在旧状态。
                    // 安全边界仍由品牌 API 的后端 403 保证，此处仅为缩短前端陈旧窗口。
                    this.applyBrandingAvailability(response.data.data.features?.branding);
                }
            } catch (error) {
                console.error('Load dashboard failed:', error);
                this.showToast(this.t('toast_load_dashboard_failed'), 'error');
            } finally {
                this.dashboard.loading = false;
            }

            // 同步加载模型成功率分析、队列积压
            this.loadModelAnalysis();
            this.loadDailyPowerStats();
            this.loadQueueBacklog(false);
        },

        startQueueBacklogPoll() {
            this.stopQueueBacklogPoll();
            this.queueBacklogTimer = setInterval(() => {
                if (this.currentPage === 'dashboard') {
                    this.loadQueueBacklog(false);
                }
            }, 15000);
        },

        stopQueueBacklogPoll() {
            if (this.queueBacklogTimer) {
                clearInterval(this.queueBacklogTimer);
                this.queueBacklogTimer = null;
            }
        },

        async loadQueueBacklog(manual) {
            const firstLoad = !this.dashboard.queues.list.length;
            if (manual || firstLoad) {
                this.dashboard.queues.loading = true;
            }
            try {
                const response = await axios.get('/api/admin/dashboard/queues', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    const data = response.data.data || {};
                    this.dashboard.queues.overall = data.overall || 'ok';
                    this.dashboard.queues.generatedAt = data.generated_at || '';
                    this.dashboard.queues.list = Array.isArray(data.queues) ? data.queues : [];
                    this.dashboard.queues.error = false;
                }
            } catch (error) {
                console.error('Load queue backlog failed:', error);
                this.dashboard.queues.error = true;
                const status = error?.response?.status;
                if (status === 401 || status === 403) {
                    this.handleAuthError(status);
                } else if (manual) {
                    this.showToast(this.t('queue_backlog_load_failed'), 'error');
                }
            } finally {
                this.dashboard.queues.loading = false;
            }
        },

        // 加载月活跃用户
        async loadMonthlyActiveUsers() {
            this.dashboard.monthlyActiveUsers.loading = true;
            try {
                const response = await axios.get('/api/admin/dashboard/monthly-active-users', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.dashboard.monthlyActiveUsers.count = response.data.data.active_user_count;
                    this.dashboard.monthlyActiveUsers.year = response.data.data.year;
                    this.dashboard.monthlyActiveUsers.month = response.data.data.month;
                }
            } catch (error) {
                console.error('Load monthly active users failed:', error);
                this.showToast(this.t('toast_query_monthly_failed'), 'error');
            } finally {
                this.dashboard.monthlyActiveUsers.loading = false;
            }
        },

        // 加载模型分析数据
        async loadModelAnalysis() {
            this.dashboard.modelAnalysis.loading = true;
            let shouldRenderCharts = false;
            try {
                const params = { days: this.dashboard.modelAnalysis.days };
                if (this.dashboard.modelAnalysis.startDate) {
                    params.start_date = this.dashboard.modelAnalysis.startDate;
                }
                if (this.dashboard.modelAnalysis.endDate) {
                    params.end_date = this.dashboard.modelAnalysis.endDate;
                }

                const response = await axios.get('/api/admin/dashboard/model-analysis', {
                    params,
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    const models = response.data.data.models || [];
                    this.dashboard.modelAnalysis.models = models;
                    this.dashboard.modelAnalysis.daily = response.data.data.daily || [];

                    const availableTypes = models.map(model => model.type);
                    const selectedTypes = (this.dashboard.modelAnalysis.selectedTypes || [])
                        .filter(type => availableTypes.includes(type));
                    this.dashboard.modelAnalysis.selectedTypes = selectedTypes.length ? selectedTypes : availableTypes;
                    shouldRenderCharts = true;
                }
            } catch (error) {
                console.error('Load model analysis failed:', error);
                this.showToast(this.t('toast_load_model_failed'), 'error');
            } finally {
                this.dashboard.modelAnalysis.loading = false;
            }

            // 在 loading 设为 false 之后渲染图表，使用 setTimeout 确保 v-else-if 的 DOM 已完全就绪
            if (shouldRenderCharts) {
                setTimeout(() => this.renderModelAnalysisCharts(), 100);
            }
        },

        // 切换模型分析时间范围
        setModelAnalysisDays(days) {
            this.dashboard.modelAnalysis.days = days;
            this.setModelAnalysisDateRangeFromDays(days);
            this.dashboard.modelAnalysis.expandedTypes = {};
            this.dashboard.modelAnalysis.daily = [];
            this.loadModelAnalysis();
        },

        initModelAnalysisDates() {
            this.setModelAnalysisDateRangeFromDays(this.dashboard.modelAnalysis.days || 1);
        },

        setModelAnalysisDateRangeFromDays(days) {
            const end = new Date();
            const start = new Date();
            start.setDate(end.getDate() - Math.max(days - 1, 0));
            this.dashboard.modelAnalysis.startDate = this.formatDateInput(start);
            this.dashboard.modelAnalysis.endDate = this.formatDateInput(end);
        },

        formatDateInput(date) {
            const year = date.getFullYear();
            const month = String(date.getMonth() + 1).padStart(2, '0');
            const day = String(date.getDate()).padStart(2, '0');
            return `${year}-${month}-${day}`;
        },

        handleModelAnalysisDateChange() {
            const { startDate, endDate } = this.dashboard.modelAnalysis;
            if (startDate && endDate) {
                const start = new Date(startDate);
                const end = new Date(endDate);
                if (start > end) {
                    this.dashboard.modelAnalysis.endDate = startDate;
                } else {
                    const diffMs = end.getTime() - start.getTime();
                    this.dashboard.modelAnalysis.days = Math.min(Math.floor(diffMs / 86400000) + 1, 30);
                }
            }
            this.dashboard.modelAnalysis.expandedTypes = {};
            this.loadModelAnalysis();
        },

        // 加载每日统计（各用户每日算力消耗）
        async loadDailyPowerStats() {
            this.dashboard.dailyPowerStats.loading = true;
            let shouldRenderChart = false;
            try {
                const params = { days: this.dashboard.dailyPowerStats.days };
                if (this.dashboard.dailyPowerStats.startDate) {
                    params.start_date = this.dashboard.dailyPowerStats.startDate;
                }
                if (this.dashboard.dailyPowerStats.endDate) {
                    params.end_date = this.dashboard.dailyPowerStats.endDate;
                }

                const response = await axios.get('/api/admin/dashboard/daily-power-stats', {
                    params,
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.dashboard.dailyPowerStats.daily = response.data.data.daily || [];
                    this.dashboard.dailyPowerStats.expandedUsers = {};
                    shouldRenderChart = true;
                }
            } catch (error) {
                console.error('Load daily power stats failed:', error);
                this.showToast(this.t('daily_power_load_failed'), 'error');
            } finally {
                this.dashboard.dailyPowerStats.loading = false;
            }

            // 在 loading 设为 false 之后渲染图表，使用 setTimeout 确保 v-else 的 DOM 已完全就绪
            if (shouldRenderChart) {
                setTimeout(() => this.renderDailyPowerChart(), 100);
            }
        },

        // 切换每日统计时间范围
        setDailyPowerDays(days) {
            this.dashboard.dailyPowerStats.days = days;
            this.setDailyPowerDateRangeFromDays(days);
            this.dashboard.dailyPowerStats.expandedUsers = {};
            this.dashboard.dailyPowerStats.daily = [];
            this.loadDailyPowerStats();
        },

        initDailyPowerStatsDates() {
            this.setDailyPowerDateRangeFromDays(this.dashboard.dailyPowerStats.days || 7);
        },

        setDailyPowerDateRangeFromDays(days) {
            const end = new Date();
            const start = new Date();
            start.setDate(end.getDate() - Math.max(days - 1, 0));
            this.dashboard.dailyPowerStats.startDate = this.formatDateInput(start);
            this.dashboard.dailyPowerStats.endDate = this.formatDateInput(end);
        },

        handleDailyPowerDateChange() {
            const { startDate, endDate } = this.dashboard.dailyPowerStats;
            if (startDate && endDate) {
                const start = new Date(startDate);
                const end = new Date(endDate);
                if (start > end) {
                    this.dashboard.dailyPowerStats.endDate = startDate;
                } else {
                    const diffMs = end.getTime() - start.getTime();
                    this.dashboard.dailyPowerStats.days = Math.min(Math.floor(diffMs / 86400000) + 1, 30);
                }
            }
            this.dashboard.dailyPowerStats.expandedUsers = {};
            this.loadDailyPowerStats();
        },

        // 按用户聚合的算力消耗汇总（由每日明细计算，按总消耗降序）
        getDailyPowerUserSummary() {
            const map = new Map();
            (this.dashboard.dailyPowerStats.daily || []).forEach(day => {
                (day.users || []).forEach(item => {
                    let user = map.get(item.user_id);
                    if (!user) {
                        user = {
                            user_id: item.user_id,
                            // 有管理员备注时优先展示备注（后端 display_name 已做回退）
                            nickname: item.display_name || item.nickname,
                            total_power: 0,
                            record_count: 0,
                            active_days: 0,
                            daily: {}
                        };
                        map.set(item.user_id, user);
                    }
                    user.total_power += item.power || 0;
                    user.record_count += item.count || 0;
                    user.active_days += 1;
                    user.daily[day.date] = (user.daily[day.date] || 0) + (item.power || 0);
                });
            });
            return Array.from(map.values()).sort((a, b) => b.total_power - a.total_power);
        },

        getDailyPowerSummary() {
            const daily = this.dashboard.dailyPowerStats.daily || [];
            const totalPower = daily.reduce((sum, day) => sum + (day.total_power || 0), 0);
            return {
                totalPower,
                totalUsers: this.getDailyPowerUserSummary().length,
                avgPerDay: daily.length ? Math.round(totalPower / daily.length) : 0
            };
        },

        toggleDailyPowerUserExpand(userId) {
            this.dashboard.dailyPowerStats.expandedUsers[userId] = !this.dashboard.dailyPowerStats.expandedUsers[userId];
        },

        ensureDailyPowerChart() {
            if (!window.echarts) {
                this.showToast(this.t('model_chart_dependency_missing'), 'error');
                return null;
            }
            const el = this.$refs.dailyPowerChart;
            if (!el) return null;
            const cached = this.dashboard.dailyPowerStats.charts.trend;
            if (cached && cached.getDom() !== el) {
                cached.dispose();
                this.dashboard.dailyPowerStats.charts.trend = null;
            }
            if (!this.dashboard.dailyPowerStats.charts.trend) {
                const chart = window.echarts.init(el);
                this.dashboard.dailyPowerStats.charts.trend = Vue.markRaw ? Vue.markRaw(chart) : chart;
            }
            return this.dashboard.dailyPowerStats.charts.trend;
        },

        // 每日用户算力消耗堆叠柱状图：Top10 用户 + 其他用户
        renderDailyPowerChart() {
            const chart = this.ensureDailyPowerChart();
            if (!chart) return;
            const daily = this.dashboard.dailyPowerStats.daily || [];
            const userSummary = this.getDailyPowerUserSummary();
            const topUsers = userSummary.slice(0, 10);
            const topIds = new Set(topUsers.map(user => user.user_id));
            const series = topUsers.map((user, index) => ({
                name: user.nickname,
                type: 'bar',
                stack: 'power',
                barMaxWidth: 42,
                itemStyle: { color: this.getModelColor(index), borderRadius: [3, 3, 0, 0] },
                data: daily.map(day => {
                    const item = (day.users || []).find(u => u.user_id === user.user_id);
                    return item ? (item.power || 0) : 0;
                })
            }));

            if (userSummary.length > topUsers.length) {
                series.push({
                    name: this.t('daily_power_other_users'),
                    type: 'bar',
                    stack: 'power',
                    barMaxWidth: 42,
                    itemStyle: { color: '#cbd5e1', borderRadius: [3, 3, 0, 0] },
                    data: daily.map(day => (day.users || [])
                        .filter(u => !topIds.has(u.user_id))
                        .reduce((sum, u) => sum + (u.power || 0), 0))
                });
            }

            chart.setOption({
                ...this.getModelChartBaseOption(),
                tooltip: {
                    trigger: 'axis',
                    axisPointer: { type: 'shadow' },
                    backgroundColor: 'rgba(15, 23, 42, 0.92)',
                    borderWidth: 0,
                    textStyle: { color: '#fff' }
                },
                xAxis: {
                    type: 'category',
                    data: daily.map(day => day.date),
                    axisLine: { lineStyle: { color: '#cbd5e1' } },
                    axisLabel: { color: '#64748b' }
                },
                yAxis: {
                    type: 'value',
                    name: this.t('daily_power_unit'),
                    splitLine: { lineStyle: { color: '#e2e8f0' } }
                },
                series
            }, true);
        },

        resizeDailyPowerChart() {
            const chart = this.dashboard?.dailyPowerStats?.charts?.trend;
            if (chart) chart.resize();
        },

        setModelAnalysisChartMode(mode) {
            this.dashboard.modelAnalysis.chartMode = mode;
            this.$nextTick(() => this.renderModelTrendChart());
        },

        selectAllModelAnalysisTypes() {
            this.dashboard.modelAnalysis.selectedTypes = (this.dashboard.modelAnalysis.models || []).map(model => model.type);
            this.$nextTick(() => this.renderModelAnalysisCharts());
        },

        clearModelAnalysisTypes() {
            this.dashboard.modelAnalysis.selectedTypes = [];
            this.$nextTick(() => this.renderModelAnalysisCharts());
        },

        toggleModelAnalysisType(type) {
            const selected = new Set(this.dashboard.modelAnalysis.selectedTypes || []);
            if (selected.has(type)) {
                selected.delete(type);
            } else {
                selected.add(type);
            }
            this.dashboard.modelAnalysis.selectedTypes = Array.from(selected);
            this.$nextTick(() => this.renderModelAnalysisCharts());
        },

        isModelAnalysisTypeSelected(type) {
            return (this.dashboard.modelAnalysis.selectedTypes || []).includes(type);
        },

        // 展开/折叠模型供应商详情
        toggleModelExpand(type) {
            this.dashboard.modelAnalysis.expandedTypes[type] = !this.dashboard.modelAnalysis.expandedTypes[type];
        },

        // 成功率颜色类
        getRateClass(rate) {
            if (rate >= 90) return 'rate-high';
            if (rate >= 70) return 'rate-medium';
            return 'rate-low';
        },

        getModelAnalysisSummary() {
            const models = this.dashboard.modelAnalysis.models || [];
            const total = models.reduce((sum, model) => sum + (model.total || 0), 0);
            const success = models.reduce((sum, model) => sum + (model.success || 0), 0);
            const fail = models.reduce((sum, model) => sum + (model.fail || 0), 0);
            return {
                total,
                success,
                fail,
                successRate: total > 0 ? (success / total) * 100 : 0
            };
        },

        sortedModelAnalysisModels() {
            return [...(this.dashboard.modelAnalysis.models || [])]
                .filter(model => (model.total || 0) > 0)
                .sort((a, b) => (b.total || 0) - (a.total || 0));
        },

        getDailyTrendItems() {
            return this.dashboard.modelAnalysis.daily || [];
        },

        getSelectedModelAnalysisModels() {
            const selected = new Set(this.dashboard.modelAnalysis.selectedTypes || []);
            return this.sortedModelAnalysisModels().filter(model => selected.has(model.type));
        },

        getModelColor(index) {
            const colors = ['#2563eb', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4', '#f97316', '#14b8a6', '#e11d48', '#64748b'];
            return colors[index % colors.length];
        },

        getDailyModelValue(day, type, field) {
            const item = (day.models || []).find(model => model.type === type);
            return item ? (item[field] || 0) : 0;
        },

        getModelChartBaseOption() {
            return {
                backgroundColor: 'transparent',
                textStyle: {
                    color: '#334155',
                    fontFamily: 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'
                },
                tooltip: {
                    trigger: 'axis',
                    backgroundColor: 'rgba(15, 23, 42, 0.92)',
                    borderWidth: 0,
                    textStyle: { color: '#fff' },
                    axisPointer: { type: 'cross' }
                },
                legend: {
                    type: 'scroll',
                    top: 0,
                    textStyle: { color: '#475569' }
                },
                grid: {
                    left: 48,
                    right: 58,
                    top: 58,
                    bottom: 36,
                    containLabel: true
                }
            };
        },

        ensureModelChart(refName, key) {
            if (!window.echarts) {
                this.showToast(this.t('model_chart_dependency_missing'), 'error');
                return null;
            }
            const el = this.$refs[refName];
            if (!el) return null;
            const cached = this.dashboard.modelAnalysis.charts[key];
            if (cached && cached.getDom() !== el) {
                cached.dispose();
                this.dashboard.modelAnalysis.charts[key] = null;
            }
            if (!this.dashboard.modelAnalysis.charts[key]) {
                const chart = window.echarts.init(el);
                this.dashboard.modelAnalysis.charts[key] = Vue.markRaw ? Vue.markRaw(chart) : chart;
            }
            return this.dashboard.modelAnalysis.charts[key];
        },

        renderModelAnalysisCharts() {
            if (!this.dashboard.modelAnalysis.models.length) return;
            this.renderModelTrendChart();
            this.renderModelStackedChart();
            this.renderModelRoseChart();
        },

        renderModelTrendChart() {
            const chart = this.ensureModelChart('modelTrendChart', 'trend');
            if (!chart) return;
            const daily = this.getDailyTrendItems();
            const models = this.getSelectedModelAnalysisModels();
            const dates = daily.map(day => day.date);
            const mode = this.dashboard.modelAnalysis.chartMode;
            const series = [];

            console.log('[TrendChart] mode:', mode, 'models:', models.length, 'daily:', daily.length);

            models.forEach((model, index) => {
                const color = this.getModelColor(index);
                if (mode === 'rate' || mode === 'both') {
                    const rateData = daily.map(day => this.getDailyModelValue(day, model.type, 'success_rate'));
                    console.log('[TrendChart] Rate series for', model.name, ':', rateData);
                    series.push({
                        name: `${model.name} ${this.t('model_chart_mode_rate')}`,
                        type: 'line',
                        smooth: true,
                        yAxisIndex: 0,
                        symbolSize: 7,
                        lineStyle: { width: 3, color },
                        itemStyle: { color },
                        data: rateData
                    });
                }
                if (mode === 'count' || mode === 'both') {
                    const countData = daily.map(day => this.getDailyModelValue(day, model.type, 'total'));
                    console.log('[TrendChart] Count series for', model.name, ':', countData);
                    series.push({
                        name: `${model.name} ${this.t('model_chart_mode_count')}`,
                        type: 'line',
                        smooth: true,
                        yAxisIndex: 1,
                        symbolSize: 6,
                        lineStyle: { width: 2, type: 'dashed', color },
                        itemStyle: { color },
                        data: countData
                    });
                }
            });

            console.log('[TrendChart] Total series count:', series.length);

            chart.setOption({
                ...this.getModelChartBaseOption(),
                xAxis: {
                    type: 'category',
                    data: dates,
                    boundaryGap: false,
                    axisLine: { lineStyle: { color: '#cbd5e1' } },
                    axisLabel: { color: '#64748b' }
                },
                yAxis: [
                    {
                        type: 'value',
                        name: this.t('model_chart_mode_rate'),
                        min: 0,
                        max: 100,
                        axisLabel: { formatter: '{value}%' },
                        splitLine: { lineStyle: { color: '#e2e8f0' } }
                    },
                    {
                        type: 'value',
                        name: this.t('model_chart_mode_count'),
                        min: 0,
                        axisLabel: { formatter: '{value}' },
                        splitLine: { show: false }
                    }
                ],
                series
            }, true);
        },

        renderModelStackedChart() {
            const chart = this.ensureModelChart('modelStackedChart', 'stacked');
            if (!chart) return;
            const daily = this.getDailyTrendItems();
            const models = this.getSelectedModelAnalysisModels();
            chart.setOption({
                ...this.getModelChartBaseOption(),
                tooltip: {
                    trigger: 'axis',
                    axisPointer: { type: 'shadow' },
                    backgroundColor: 'rgba(15, 23, 42, 0.92)',
                    borderWidth: 0,
                    textStyle: { color: '#fff' }
                },
                xAxis: {
                    type: 'category',
                    data: daily.map(day => day.date),
                    axisLine: { lineStyle: { color: '#cbd5e1' } },
                    axisLabel: { color: '#64748b' }
                },
                yAxis: {
                    type: 'value',
                    name: this.t('model_chart_mode_count'),
                    splitLine: { lineStyle: { color: '#e2e8f0' } }
                },
                series: models.map((model, index) => ({
                    name: model.name,
                    type: 'bar',
                    stack: 'models',
                    barMaxWidth: 42,
                    itemStyle: { color: this.getModelColor(index), borderRadius: [3, 3, 0, 0] },
                    data: daily.map(day => this.getDailyModelValue(day, model.type, 'total'))
                }))
            }, true);
        },

        renderModelRoseChart() {
            const chart = this.ensureModelChart('modelRoseChart', 'rose');
            if (!chart) return;
            const models = this.getSelectedModelAnalysisModels();
            chart.setOption({
                backgroundColor: 'transparent',
                tooltip: {
                    trigger: 'item',
                    backgroundColor: 'rgba(15, 23, 42, 0.92)',
                    borderWidth: 0,
                    textStyle: { color: '#fff' }
                },
                legend: {
                    type: 'scroll',
                    orient: 'vertical',
                    right: 10,
                    top: 20,
                    bottom: 20,
                    textStyle: { color: '#475569' }
                },
                series: [{
                    name: this.t('model_chart_rose_volume'),
                    type: 'pie',
                    roseType: 'radius',
                    radius: ['24%', '72%'],
                    center: ['42%', '52%'],
                    label: {
                        formatter: '{b}: {c}',
                        color: '#334155'
                    },
                    itemStyle: {
                        borderColor: '#fff',
                        borderWidth: 2
                    },
                    data: models.map((model, index) => ({
                        name: model.name,
                        value: model.total || 0,
                        itemStyle: { color: this.getModelColor(index) }
                    }))
                }]
            }, true);
        },

        resizeModelAnalysisCharts() {
            const charts = this.dashboard?.modelAnalysis?.charts || {};
            Object.values(charts).forEach(chart => {
                if (chart) chart.resize();
            });
            this.resizeDailyPowerChart();
        },

        // 格式化耗时（毫秒 → 可读字符串）
        formatDuration(ms) {
            if (ms < 1000) return ms + 'ms';
            const seconds = Math.round(ms / 1000);
            if (seconds < 60) return seconds + 's';
            const minutes = Math.floor(seconds / 60);
            const remainSeconds = seconds % 60;
            return minutes + 'm' + (remainSeconds > 0 ? remainSeconds + 's' : '');
        },

        // 加载用户列表
        async loadUsers() {
            this.users.loading = true;
            try {
                const params = {
                    page: this.users.page,
                    page_size: this.users.pageSize
                };
                
                if (this.users.keyword) {
                    params.keyword = this.users.keyword;
                }
                if (this.users.statusFilter !== '') {
                    params.status = parseInt(this.users.statusFilter);
                }
                if (this.users.roleFilter) {
                    params.role = this.users.roleFilter;
                }
                
                const response = await axios.get('/api/admin/users', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params
                });
                
                if (response.data.code === 0) {
                    this.users.list = response.data.data.data;
                    this.users.total = response.data.data.total;
                }
            } catch (error) {
                console.error('Load users failed:', error);
                this.showToast(this.t('toast_load_users_failed'), 'error');
            } finally {
                this.users.loading = false;
            }
        },
        
        // 搜索用户
        searchUsers() {
            this.users.page = 1;
            this.loadUsers();
        },
        
        // 翻页
        goToPage(page) {
            if (page < 1 || page > this.totalPages) return;
            this.users.page = page;
            this.loadUsers();
        },
        
        // 查看用户详情
        async viewUserDetail(userId) {
            this.userDetailModal.loading = true;
            this.userDetailModal.show = true;
            
            try {
                const response = await axios.get(`/api/admin/users/${userId}`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                
                if (response.data.code === 0) {
                    this.userDetailModal.user = response.data.data;
                }
            } catch (error) {
                console.error('Load user detail failed:', error);
                this.showToast(this.t('toast_load_user_detail_failed'), 'error');
                this.userDetailModal.show = false;
            } finally {
                this.userDetailModal.loading = false;
            }
        },
        
        // 关闭用户详情弹窗
        closeUserDetailModal() {
            this.userDetailModal.show = false;
            this.userDetailModal.user = null;
            // 清理详情弹窗的可见性状态
            delete this.visibleFields['detail_phone'];
            delete this.visibleFields['detail_email'];
        },
        
        // 更新用户状态
        // 审批用户（允许待审核用户登录）
        async approveUser(userId) {
            if (!confirm(this.t('confirm_approve_login'))) {
                return;
            }

            try {
                const response = await axios.put(`/api/admin/users/${userId}/status`,
                    { status: 1 },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    this.showToast(this.t('toast_login_approved'), 'success');
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Approve user failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            }
        },

        async updateUserStatus(userId, currentStatus) {
            const newStatus = currentStatus === 1 ? 0 : 1;
            const actionKey = newStatus === 0 ? 'btn_disable' : 'btn_enable';
            const successKey = newStatus === 0 ? 'toast_disable_success' : 'toast_enable_success';

            if (!confirm(this.t('confirm_user_action', { action: this.t(actionKey) }))) {
                return;
            }

            try {
                const response = await axios.put(`/api/admin/users/${userId}/status`,
                    { status: newStatus },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    this.showToast(this.t(successKey), 'success');
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Update user status failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            }
        },
        
        // 更新用户角色
        async updateUserRole(userId, currentRole) {
            const newRole = currentRole === 'admin' ? 'user' : 'admin';
            const actionKey = newRole === 'admin' ? 'btn_set_admin' : 'btn_set_user';

            if (!confirm(this.t('confirm_action', { action: this.t(actionKey) }))) {
                return;
            }

            try {
                const response = await axios.put(`/api/admin/users/${userId}/role`,
                    { role: newRole },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    this.showToast(this.t('toast_adjust_success'), 'success');
                    if (this.userDetailModal.user && this.userDetailModal.user.user_id === userId) {
                        this.userDetailModal.user.role = newRole;
                    }
                    await this.loadUsers();
                }
            } catch (error) {
                console.error('Update user role failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            }
        },
        
        // 开启/关闭渠道现金佣金（level 2 <-> 0）
        async toggleChannelCommission(user) {
            if (!user || !user.user_id) return;
            const enabled = (user.channel_level || 0) >= 2;
            const newLevel = enabled ? 0 : 2;
            const actionKey = enabled ? 'btn_channel_commission_disable' : 'btn_channel_commission_enable';
            if (!confirm(this.t('confirm_channel_commission', { action: this.t(actionKey) }))) {
                return;
            }
            try {
                const response = await axios.put(
                    `/api/admin/users/${user.user_id}/channel-level`,
                    { level: newLevel },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_channel_commission_updated'), 'success');
                    if (this.userDetailModal.user && this.userDetailModal.user.user_id === user.user_id) {
                        this.userDetailModal.user.channel_level = newLevel;
                    }
                    await this.loadUsers();
                }
            } catch (error) {
                console.error('Update channel level failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            }
        },

        // 打开算力调整弹窗
        openPowerModal(user) {
            this.powerModal.userId = user.user_id;
            this.powerModal.userName = user.phone;
            this.powerModal.currentPower = user.computing_power || 0;
            this.powerModal.amount = 0;
            this.powerModal.reason = '';
            this.powerModal.show = true;
        },
        
        // 关闭算力调整弹窗
        closePowerModal() {
            this.powerModal.show = false;
            this.powerModal.userId = null;
            this.powerModal.userName = '';
            this.powerModal.currentPower = 0;
            this.powerModal.amount = 0;
            this.powerModal.reason = '';
        },
        
        // 提交算力调整
        async submitPowerAdjust() {
            if (!this.powerModal.reason.trim()) {
                this.showToast(this.t('toast_fill_reason'), 'error');
                return;
            }
            
            if (this.powerModal.amount === 0) {
                this.showToast(this.t('toast_amount_cannot_be_zero'), 'error');
                return;
            }
            
            this.powerModal.loading = true;
            
            try {
                const response = await axios.post(
                    `/api/admin/users/${this.powerModal.userId}/power`,
                    {
                        amount: parseInt(this.powerModal.amount),
                        reason: this.powerModal.reason.trim()
                    },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                
                if (response.data.code === 0) {
                    const data = response.data.data;
                    this.showToast(this.t('toast_power_adjusted') + `: ${data.old_power} → ${data.new_power}`, 'success');
                    this.closePowerModal();
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Adjust power failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_adjust_failed');
                this.showToast(detail, 'error');
            } finally {
                this.powerModal.loading = false;
            }
        },

        // 打开资产库容量设置弹窗：先查当前用量与资产列表再展示
        // ===== 资产管理页（功能开关/全员权限/总磁盘上限） =====
        async loadAssetLibConfig() {
            this.assetLib.loading = true;
            try {
                const response = await axios.get(
                    '/api/admin/asset-library/config',
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    const d = response.data.data;
                    this.assetLib.enabled = !!d.enabled;
                    this.assetLib.allowAllUsers = !!d.allow_all_users;
                    // GB → MB：0（或缺失）=不限制；正值换算为整数 MB 展示
                    const gb = Number(d.total_quota_gb) || 0;
                    this.assetLib.quotaUnlimited = gb <= 0;
                    this.assetLib.totalQuotaMB = Math.round(gb * 1024) || 10;
                    this.assetLib.usedText = this.formatBytes(d.used_bytes);
                }
            } catch (error) {
                console.error('Load asset lib config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_load_failed');
                this.showToast(detail, 'error');
            } finally {
                this.assetLib.loading = false;
            }
        },

        async saveAssetLibConfig() {
            if (!this.assetLib.quotaUnlimited
                && (this.assetLib.totalQuotaMB === null || this.assetLib.totalQuotaMB === undefined
                    || Number(this.assetLib.totalQuotaMB) < 0)) {
                this.showToast(this.t('asset_lib_total_quota_hint'), 'error');
                return;
            }
            this.assetLib.saving = true;
            try {
                const response = await axios.put(
                    '/api/admin/asset-library/config',
                    {
                        enabled: !!this.assetLib.enabled,
                        allow_all_users: !!this.assetLib.allowAllUsers,
                        // MB → GB（后端/存储口径不变）；不限制勾选 = 0
                        total_quota_gb: this.assetLib.quotaUnlimited
                            ? 0
                            : (Number(this.assetLib.totalQuotaMB) || 0) / 1024
                    },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_asset_lib_saved'), 'success');
                    await this.loadAssetLibConfig();
                }
            } catch (error) {
                console.error('Save asset lib config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_adjust_failed');
                this.showToast(detail, 'error');
            } finally {
                this.assetLib.saving = false;
            }
        },

        async openAssetQuotaModal(user) {
            this.assetQuotaModal.userId = user.user_id;
            this.assetQuotaModal.userName = user.phone || user.email || user.display_name || `用户${user.user_id}`;
            this.assetQuotaModal.quotaGB = 2;
            this.assetQuotaModal.usedText = '';
            this.assetQuotaModal.assetCount = 0;
            this.assetQuotaModal.assets = [];
            this.assetQuotaModal.assetsLoading = true;
            this.assetQuotaModal.purgingId = null;
            this.assetQuotaModal.loading = false;
            this.assetQuotaModal.enabled = false;
            this.assetQuotaModal.originalEnabled = false;
            this.assetQuotaModal.show = true;
            try {
                const response = await axios.get(
                    `/api/admin/users/${user.user_id}/asset-quota`,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    const data = response.data.data;
                    this.assetQuotaModal.quotaGB = data.quota_bytes > 0
                        ? Math.round(data.quota_bytes / (1024 * 1024 * 1024) * 100) / 100
                        : 0;
                    this.assetQuotaModal.usedText = this.formatBytes(data.used_bytes);
                    this.assetQuotaModal.assetCount = data.asset_count || 0;
                    this.assetQuotaModal.enabled = !!data.enabled;
                    this.assetQuotaModal.originalEnabled = !!data.enabled;
                }
            } catch (error) {
                console.error('Load asset quota failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_load_failed');
                this.showToast(detail, 'error');
                this.assetQuotaModal.show = false;
                return;
            }
            await this.loadAssetQuotaAssets();
        },

        // 拉取该用户的资产库资产（最近 50 条，供清除）
        async loadAssetQuotaAssets() {
            if (this.assetQuotaModal.userId == null) return;
            this.assetQuotaModal.assetsLoading = true;
            try {
                const response = await axios.get(
                    `/api/admin/asset-library/assets`,
                    {
                        params: { user_id: this.assetQuotaModal.userId, page: 1, page_size: 50 },
                        headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.assetQuotaModal.assets = response.data.data.items || [];
                }
            } catch (error) {
                console.error('Load user assets failed:', error);
            } finally {
                this.assetQuotaModal.assetsLoading = false;
            }
        },

        // 清除资产（删文件+删记录+扣减容量；二次确认）
        async purgeAssetLibraryAsset(asset) {
            if (!confirm(this.t('confirm_asset_purge', { name: asset.name }))) return;
            this.assetQuotaModal.purgingId = asset.id;
            try {
                const response = await axios.delete(
                    `/api/asset-library/assets/${asset.id}`,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_asset_purged'), 'success');
                    // 刷新用量与列表（清除会扣减容量记录）
                    const quotaResp = await axios.get(
                        `/api/admin/users/${this.assetQuotaModal.userId}/asset-quota`,
                        { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                    );
                    if (quotaResp.data.code === 0) {
                        const data = quotaResp.data.data;
                        this.assetQuotaModal.usedText = this.formatBytes(data.used_bytes);
                        this.assetQuotaModal.assetCount = data.asset_count || 0;
                    }
                    await this.loadAssetQuotaAssets();
                }
            } catch (error) {
                console.error('Purge asset failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_adjust_failed');
                this.showToast(detail, 'error');
            } finally {
                this.assetQuotaModal.purgingId = null;
            }
        },

        // 关闭资产库容量设置弹窗
        closeAssetQuotaModal() {
            this.assetQuotaModal.show = false;
            this.assetQuotaModal.userId = null;
            this.assetQuotaModal.userName = '';
            this.assetQuotaModal.quotaGB = 2;
            this.assetQuotaModal.usedText = '';
            this.assetQuotaModal.assetCount = 0;
            this.assetQuotaModal.enabled = false;
            this.assetQuotaModal.originalEnabled = false;
        },

        // 提交资产库容量设置（0=不限制）
        async submitAssetQuota() {
            if (this.assetQuotaModal.quotaGB === null || this.assetQuotaModal.quotaGB === undefined
                || this.assetQuotaModal.quotaGB < 0) {
                this.showToast(this.t('modal_asset_quota_hint'), 'error');
                return;
            }
            this.assetQuotaModal.loading = true;
            try {
                const quotaBytes = Math.round(parseFloat(this.assetQuotaModal.quotaGB) * 1024 * 1024 * 1024);
                const response = await axios.put(
                    `/api/admin/users/${this.assetQuotaModal.userId}/asset-quota`,
                    { quota_bytes: quotaBytes },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    // 权限开关有变化时同步提交
                    if (this.assetQuotaModal.enabled !== this.assetQuotaModal.originalEnabled) {
                        await axios.put(
                            `/api/admin/users/${this.assetQuotaModal.userId}/asset-permission`,
                            { enabled: !!this.assetQuotaModal.enabled },
                            { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                        );
                    }
                    this.showToast(this.t('toast_asset_quota_set'), 'success');
                    this.closeAssetQuotaModal();
                }
            } catch (error) {
                console.error('Set asset quota failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_adjust_failed');
                this.showToast(detail, 'error');
            } finally {
                this.assetQuotaModal.loading = false;
            }
        },

        // 字节数可读化（资产库用量展示）
        formatBytes(bytes) {
            const n = Number(bytes) || 0;
            if (n >= 1024 * 1024 * 1024) return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
            if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
            if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
            return n + ' B';
        },

        // 打开用户备注编辑弹窗
        openRemarkModal(user) {
            this.remarkModal.userId = user.user_id;
            this.remarkModal.userName = user.phone || user.email || user.display_name || `用户${user.user_id}`;
            this.remarkModal.remark = user.remark || '';
            this.remarkModal.loading = false;
            this.remarkModal.show = true;
        },

        // 关闭用户备注编辑弹窗
        closeRemarkModal() {
            this.remarkModal.show = false;
            this.remarkModal.userId = null;
            this.remarkModal.userName = '';
            this.remarkModal.remark = '';
            this.remarkModal.loading = false;
        },

        // 保存用户备注（传空串即清除备注）
        async saveUserRemark() {
            this.remarkModal.loading = true;

            try {
                const response = await axios.put(
                    `/api/admin/users/${this.remarkModal.userId}/remark`,
                    { remark: this.remarkModal.remark.trim() },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    this.showToast(this.t('toast_remark_saved'), 'success');
                    this.closeRemarkModal();
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Save user remark failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            } finally {
                this.remarkModal.loading = false;
            }
        },

        // 切换用户智剧通Token启用状态
        async toggleZjtToken(user) {
            const newEnabled = !user.zjt_token_enabled;
            const actionKey = newEnabled ? 'btn_enable' : 'btn_disable';

            if (!confirm(this.t('confirm_zjt_token_action', { action: this.t(actionKey) }))) {
                return;
            }

            try {
                const response = await axios.put(
                    `/api/admin/users/${user.user_id}/zjt-token`,
                    { enabled: newEnabled },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    // 启用时默认设置1年过期
                    if (newEnabled) {
                        const expireDate = new Date();
                        expireDate.setFullYear(expireDate.getFullYear() + 1);
                        const expireAt = expireDate.toISOString().split('T')[0];
                        await axios.put(
                            `/api/admin/users/${user.user_id}/zjt-token-expire`,
                            { expire_at: expireAt },
                            { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                        );
                    }
                    this.showToast(this.t('toast_zjt_token_action', { action: this.t(actionKey) }), 'success');
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Toggle ZJT token failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_action_failed', { action: this.t(actionKey) });
                this.showToast(detail, 'error');
            }
        },

        // 打开智剧通Token有效期调整弹窗
        async openZjtExpireModal(user) {
            this.zjtExpireModal.userId = user.user_id;
            this.zjtExpireModal.userName = user.phone;

            // 获取当前有效期配置
            try {
                const response = await axios.get(
                    `/api/admin/users/${user.user_id}/zjt-token`,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    const expireAt = response.data.data.zjt_token_expire_at;
                    this.zjtExpireModal.currentExpireAt = expireAt;

                    if (expireAt) {
                        // 格式化为日期字符串用于显示
                        const date = new Date(expireAt);
                        this.zjtExpireModal.currentExpireAtDisplay = date.toLocaleString('zh-CN');
                        // 默认新日期为当前过期日期
                        const year = date.getFullYear();
                        const month = String(date.getMonth() + 1).padStart(2, '0');
                        const day = String(date.getDate()).padStart(2, '0');
                        this.zjtExpireModal.newExpireAt = `${year}-${month}-${day}`;
                    } else {
                        this.zjtExpireModal.currentExpireAtDisplay = this.t('status_expire_never');
                        this.zjtExpireModal.newExpireAt = '';
                    }
                }
            } catch (error) {
                console.error('Get ZJT token config failed:', error);
                this.zjtExpireModal.currentExpireAtDisplay = this.t('status_not_set');
                this.zjtExpireModal.newExpireAt = '';
            }

            this.zjtExpireModal.show = true;

            // 等 DOM 渲染后再初始化 flatpickr
            setTimeout(() => {
                this.initZjtDatePicker();
                if (this.zjtDatePicker) {
                    if (this.zjtExpireModal.newExpireAt) {
                        this.zjtDatePicker.setDate(this.zjtExpireModal.newExpireAt);
                    } else {
                        this.zjtDatePicker.clear();
                    }
                }
            }, 100);
        },

        // 关闭智剧通Token有效期调整弹窗
        closeZjtExpireModal() {
            this.zjtExpireModal.show = false;
            this.zjtExpireModal.userId = null;
            this.zjtExpireModal.userName = '';
            this.zjtExpireModal.currentExpireAt = null;
            this.zjtExpireModal.currentExpireAtDisplay = '';
            this.zjtExpireModal.newExpireAt = '';
            this.zjtExpireModal.loading = false;
            if (this.zjtDatePicker) {
                this.zjtDatePicker.clear();
            }
        },

        // 提交智剧通Token有效期调整
        async submitZjtExpireAdjust() {
            if (!confirm(this.t('confirm_adjust_zjt_expire'))) {
                return;
            }

            this.zjtExpireModal.loading = true;

            try {
                const response = await axios.put(
                    `/api/admin/users/${this.zjtExpireModal.userId}/zjt-token-expire`,
                    { expire_at: this.zjtExpireModal.newExpireAt || null },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('toast_zjt_expire_adjusted'), 'success');
                    this.closeZjtExpireModal();
                    this.loadUsers();
                }
            } catch (error) {
                console.error('Adjust ZJT expire failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_save_failed');
                this.showToast(detail, 'error');
            } finally {
                this.zjtExpireModal.loading = false;
            }
        },

        // 退出登录
        async logout() {
            if (!confirm(this.t('confirm_logout'))) {
                return;
            }

            // 先吊销服务端 token 并清除 HttpOnly cookie——只清本地会让 token
            // 在有效期内仍可调用接口（cookie 双通道改造的配套收口）。
            // body 无 token 时（cookie-only 会话）服务端从 Authorization/cookie 取。
            try {
                await axios.post(
                    '/api/auth/logout',
                    { auth_token: this.authToken },
                    {
                        headers: { 'Authorization': `Bearer ${this.authToken}` },
                        timeout: 3000,
                    },
                );
            } catch (error) {
                // 后端登出失败（网络/超时）也不阻塞本地清理，避免把用户困在管理页
                console.error('Logout error:', error);
            }

            localStorage.removeItem('auth_token');
            localStorage.removeItem('phone');
            localStorage.removeItem('user_id');
            localStorage.removeItem('admin_mode');
            window.location.href = '/';
        },
        
        // 显示Toast消息
        showToast(message, type = 'success') {
            this.toast.message = message;
            this.toast.type = type;
            this.toast.show = true;
            
            setTimeout(() => {
                this.toast.show = false;
            }, 3000);
        },
        
        // 格式化日期
        formatDate(dateStr) {
            if (!dateStr) return '-';
            const date = new Date(dateStr);
            const locale = this.locale || 'zh-CN';
            return date.toLocaleString(locale, {
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
                hour: '2-digit',
                minute: '2-digit'
            });
        },

        formatDateOnly(dateStr) {
            if (!dateStr) return '-';
            const date = new Date(dateStr);
            const locale = this.locale || 'zh-CN';
            return date.toLocaleDateString(locale, {
                year: 'numeric',
                month: '2-digit',
                day: '2-digit'
            });
        },
        
        // 格式化手机号
        formatPhone(phone) {
            if (!phone || phone.length !== 11) return phone || '-';
            return phone.substring(0, 3) + '****' + phone.substring(7);
        },

        // 格式化邮箱（掩码处理）
        formatEmail(email) {
            if (!email) return '-';
            const atIndex = email.indexOf('@');
            if (atIndex <= 1) return email;
            const prefix = email.substring(0, Math.min(2, atIndex));
            const suffix = email.substring(atIndex);
            return prefix + '***' + suffix;
        },

        // 切换敏感字段的可见性
        toggleFieldVisibility(fieldKey) {
            this.visibleFields[fieldKey] = !this.visibleFields[fieldKey];
        },
        
        // ==================== 配置管理方法 ====================
        
        // 加载配置列表
        async loadConfigs() {
            this.config.loading = true;
            try {
                const params = {
                    page: this.config.page,
                    page_size: this.config.pageSize
                };
                
                if (this.config.keyword) {
                    params.keyword = this.config.keyword;
                }
                
                const response = await axios.get('/api/admin/config', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params
                });
                
                if (response.data.code === 0) {
                    this.config.list = response.data.data.data;
                    this.config.total = response.data.data.total;
                }
            } catch (error) {
                console.error('Load configs failed:', error);
                this.showToast(this.t('toast_load_config_failed'), 'error');
            } finally {
                this.config.loading = false;
            }
        },
        
        // 搜索配置
        searchConfigs() {
            this.config.page = 1;
            this.loadConfigs();
        },
        
        // 配置翻页
        goToConfigPage(page) {
            if (page < 1 || page > this.configTotalPages) return;
            this.config.page = page;
            this.loadConfigs();
        },
        
        // 初始化配置
        async initConfigs() {
            if (!confirm(this.t('confirm_init_config'))) {
                return;
            }
            
            this.config.initLoading = true;
            try {
                const response = await axios.post('/api/admin/config/init', {}, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                
                if (response.data.code === 0) {
                    this.showToast(response.data.message, 'success');
                    this.loadConfigs();
                }
            } catch (error) {
                console.error('Init configs failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_init_failed');
                this.showToast(detail, 'error');
            } finally {
                this.config.initLoading = false;
            }
        },
        
        // 刷新配置缓存
        async reloadConfigs() {
            this.config.reloadLoading = true;
            try {
                const response = await axios.post('/api/admin/config/reload', {}, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_cache_refreshed'), 'success');
                }
            } catch (error) {
                console.error('Reload configs failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_refresh_failed');
                this.showToast(detail, 'error');
            } finally {
                this.config.reloadLoading = false;
            }
        },
        
        // ==================== 签到管理方法 ====================

        async loadCheckinConfig() {
            this.checkin.loading = true;
            try {
                const keys = [
                    'checkin.enabled',
                    'checkin.base_reward',
                    'checkin.streak_bonus_enabled',
                    'checkin.streak_bonus_config'
                ];
                // 逐个获取配置（或者通过搜索接口）
                const response = await axios.get('/api/admin/config', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params: { keyword: 'checkin.', page: 1, page_size: 50 }
                });

                if (response.data.code === 0) {
                    const list = response.data.data.data || [];
                    const map = {};
                    list.forEach(item => { map[item.config_key] = item.config_value; });

                    this.checkin.enabled = String(map['checkin.enabled']).toLowerCase() === 'true';
                    this.checkin.baseReward = parseInt(map['checkin.base_reward'] || '10', 10);
                    this.checkin.streakBonusEnabled = String(map['checkin.streak_bonus_enabled']).toLowerCase() === 'true';

                    let streakConfig = map['checkin.streak_bonus_config'];
                    if (streakConfig) {
                        try {
                            const parsed = typeof streakConfig === 'string' ? JSON.parse(streakConfig) : streakConfig;
                            this.checkin.streakBonuses = Object.keys(parsed)
                                .map(k => ({ days: parseInt(k, 10), reward: parseInt(parsed[k], 10) }))
                                .sort((a, b) => a.days - b.days);
                        } catch (e) {
                            this.checkin.streakBonuses = [];
                        }
                    } else {
                        this.checkin.streakBonuses = [];
                    }
                }
            } catch (error) {
                console.error('Load checkin config failed:', error);
                this.showToast(this.t('toast_load_checkin_failed'), 'error');
            } finally {
                this.checkin.loading = false;
            }
        },

        addStreakBonus() {
            this.checkin.streakBonuses.push({ days: null, reward: null });
        },

        removeStreakBonus(index) {
            this.checkin.streakBonuses.splice(index, 1);
        },

        async saveCheckinConfig() {
            const configs = [];
            configs.push({ key: 'checkin.enabled', value: this.checkin.enabled ? 'true' : 'false' });
            configs.push({ key: 'checkin.base_reward', value: String(this.checkin.baseReward || 0) });
            configs.push({ key: 'checkin.streak_bonus_enabled', value: this.checkin.streakBonusEnabled ? 'true' : 'false' });

            const streakObj = {};
            for (const item of this.checkin.streakBonuses) {
                if (item.days && item.reward !== null && item.reward !== undefined) {
                    streakObj[String(item.days)] = item.reward;
                }
            }
            configs.push({ key: 'checkin.streak_bonus_config', value: JSON.stringify(streakObj) });

            this.checkin.loading = true;
            try {
                const response = await axios.put('/api/admin/config/batch',
                    { configs },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    const errors = response.data.data.errors || [];
                    if (errors.length > 0) {
                        this.showToast(this.t('toast_partial_save_failed') + `: ${errors.join(', ')}`, 'error');
                    } else {
                        this.showToast(this.t('toast_checkin_saved'), 'success');
                    }
                }
            } catch (error) {
                console.error('Save checkin config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_save_failed');
                this.showToast(detail, 'error');
            } finally {
                this.checkin.loading = false;
            }
        },

        // ==================== 媒体缓存管理方法 ====================

        async loadMediaCacheConfig() {
            this.mediaCache.loading = true;
            try {
                const response = await axios.get('/api/admin/config', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params: { keyword: 'media_cache.', page: 1, page_size: 50 }
                });

                if (response.data.code === 0) {
                    const list = response.data.data.data || [];
                    const map = {};
                    list.forEach(item => { map[item.config_key] = item.config_value; });

                    this.mediaCache.enabled = String(map['media_cache.enabled']).toLowerCase() === 'true';
                    this.mediaCache.maxDays = parseInt(map['media_cache.max_days'] || '30', 10);
                    this.mediaCache.maxSizeGb = parseInt(map['media_cache.max_size_gb'] || '10', 10);
                    this.mediaCache.cleanupOnStartup = String(map['media_cache.cleanup_on_startup']).toLowerCase() === 'true';
                    this.mediaCache.cleanupIntervalHours = parseInt(map['media_cache.cleanup_interval_hours'] || '24', 10);
                }
            } catch (error) {
                console.error('Load media cache config failed:', error);
                this.showToast(this.t('toast_load_media_cache_failed'), 'error');
            } finally {
                this.mediaCache.loading = false;
            }
        },

        async saveMediaCacheConfig() {
            const configs = [];
            configs.push({ key: 'media_cache.enabled', value: this.mediaCache.enabled ? 'true' : 'false' });
            // 故意不写入 media_cache.cache_dir：缓存目录不开放给用户配置
            configs.push({ key: 'media_cache.max_days', value: String(this.mediaCache.maxDays || 0) });
            configs.push({ key: 'media_cache.max_size_gb', value: String(this.mediaCache.maxSizeGb || 0) });
            configs.push({ key: 'media_cache.cleanup_on_startup', value: this.mediaCache.cleanupOnStartup ? 'true' : 'false' });
            configs.push({ key: 'media_cache.cleanup_interval_hours', value: String(this.mediaCache.cleanupIntervalHours || 24) });

            this.mediaCache.loading = true;
            try {
                const response = await axios.put('/api/admin/config/batch',
                    { configs },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    const errors = response.data.data.errors || [];
                    if (errors.length > 0) {
                        this.showToast(this.t('toast_partial_save_failed') + `: ${errors.join(', ')}`, 'error');
                    } else {
                        this.showToast(this.t('toast_media_cache_saved'), 'success');
                    }
                }
            } catch (error) {
                console.error('Save media cache config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_save_failed');
                this.showToast(detail, 'error');
            } finally {
                this.mediaCache.loading = false;
            }
        },

        // 格式化配置值显示
        formatConfigValue(value) {
            if (value === null || value === undefined) return '-';
            const str = String(value);
            if (str.length > 50) {
                return str.substring(0, 50) + '...';
            }
            return str;
        },
        
        // 打开配置编辑弹窗
        openConfigEditModal(item) {
            // 检查是否为社区版本且该配置为商业版专属
            if (this.isCommunityEdition && this.isCommercialOnlyConfig(item.config_key)) {
                this.showToast(this.t('toast_commercial_only_modify'), 'error');
                return;
            }

            // test_mode 配置仅允许通过脚本修改，禁止在管理后台修改（防止生产环境误开启挡板）
            if (this.isTestModeConfig(item.config_key)) {
                this.showToast(this.t('toast_test_mode_modify_forbidden'), 'error');
                return;
            }

            this.configEditModal.configId = item.id;
            this.configEditModal.configKey = item.config_key;
            this.configEditModal.valueType = item.value_type;
            this.configEditModal.description = item.description || '';
            this.configEditModal.isSensitive = item.is_sensitive;

            // 根据类型设置值
            if (item.value_type === 'bool') {
                const val = String(item.config_value).toLowerCase();
                this.configEditModal.boolValue = val === 'true' || val === '1';
                this.configEditModal.value = '';
            } else {
                this.configEditModal.value = item.config_value !== null ? String(item.config_value) : '';
                this.configEditModal.boolValue = false;
            }
            this.configEditModal.originalValue = this.configEditModal.value;

            if (item.config_key === 'runninghub.api_key') {
                void this.ensureRunninghubKeyPoolWarningData(true);
            }
            this.configEditModal.show = true;
        },

        // 判断是否为商业版专属配置
        isCommercialOnlyConfig(configKey) {
            // 聚合站 2-5 为商业版专属配置
            const commercialPatterns = [
                'api_aggregator.site_2',
                'api_aggregator.site_3',
                'api_aggregator.site_4',
                'api_aggregator.site_5'
            ];
            return commercialPatterns.some(pattern => configKey.startsWith(pattern));
        },

        /**
         * 判断是否为 test_mode 配置（E2E 挡板配置，仅允许脚本修改）
         */
        isTestModeConfig(configKey) {
            return configKey && configKey.startsWith('test_mode');
        },

        // 关闭配置编辑弹窗
        closeConfigEditModal() {
            this.configEditModal.show = false;
            this.configEditModal.configId = null;
            this.configEditModal.configKey = '';
            this.configEditModal.value = '';
            this.configEditModal.originalValue = '';
            this.configEditModal.boolValue = false;
            this.configEditModal.valueType = 'string';
            this.configEditModal.description = '';
            this.configEditModal.isSensitive = false;
        },
        
        // 提交配置编辑
        async submitConfigEdit() {
            let value = this.configEditModal.value;
            
            // 布尔类型特殊处理
            if (this.configEditModal.valueType === 'bool') {
                value = this.configEditModal.boolValue ? 'true' : 'false';
            }
            
            // JSON类型校验
            if (this.configEditModal.valueType === 'json') {
                try {
                    JSON.parse(value);
                } catch (e) {
                    this.showToast(this.t('toast_json_invalid'), 'error');
                    return;
                }
            }

            const rhKeyChanged = this.configEditModal.configKey === 'runninghub.api_key'
                && String(value) !== String(this.configEditModal.originalValue || '');
            if (rhKeyChanged && !this.confirmRunninghubGlobalKeySave([
                { key: this.configEditModal.configKey, value },
            ])) {
                return;
            }

            this.configEditModal.loading = true;
            try {
                const response = await axios.put(
                    `/api/admin/config/${this.configEditModal.configKey}`,
                    { value: value },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_config_updated'), 'success');
                    this.closeConfigEditModal();
                    this.loadConfigs();
                }
            } catch (error) {
                console.error('Update config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                this.configEditModal.loading = false;
            }
        },
        
        // 查看配置历史
        async viewConfigHistory(item) {
            this.configHistoryModal.configKey = item.config_key;
            this.configHistoryModal.loading = true;
            this.configHistoryModal.show = true;
            
            try {
                const response = await axios.get(`/api/admin/config/${item.config_key}`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                
                if (response.data.code === 0) {
                    this.configHistoryModal.list = response.data.data.history || [];
                }
            } catch (error) {
                console.error('Load config history failed:', error);
                this.showToast(this.t('toast_load_history_failed'), 'error');
                this.configHistoryModal.show = false;
            } finally {
                this.configHistoryModal.loading = false;
            }
        },
        
        // 关闭配置历史弹窗
        closeConfigHistoryModal() {
            this.configHistoryModal.show = false;
            this.configHistoryModal.configKey = '';
            this.configHistoryModal.list = [];
        },
        
        // 脱敏敏感配置值
        maskSensitiveValue(value) {
            if (!value || value.length <= 8) {
                return '********';
            }
            return value.substring(0, 4) + '****' + value.substring(value.length - 4);
        },

        // ==================== RunningHub 密钥池 ====================

        // 密钥池中已保存的 Key 数量（含停用槽位，因为它们同样应在密钥池维护）
        getRunninghubPoolConfiguredCount() {
            const pool = this.runninghubKeyPool?.list || [];
            return pool.filter(item => item && item.api_key_configured).length;
        },

        // 仅商业版密钥池已有 Key 时，提醒 runninghub.api_key 是全局兜底 Key
        shouldWarnRunninghubGlobalKey(configKey = 'runninghub.api_key') {
            if (configKey !== 'runninghub.api_key') return false;
            if (!this.runninghubKeyPoolAvailable) return false;
            return this.getRunninghubPoolConfiguredCount() > 0;
        },

        isRunninghubGlobalKeyProvider(provider) {
            return provider?.id === 'runninghub';
        },

        // 打开配置入口时按需刷新密钥池；请求失败不阻断原配置流程
        async ensureRunninghubKeyPoolWarningData(force = false) {
            if (!this.runninghubKeyPoolAvailable) return;
            if (this.runninghubKeyPool.loading) return;
            if (this.runninghubKeyPool.loaded && !force) return;
            await this.loadRunninghubKeyPool();
        },

        // 实际修改全局 RH Key 并保存时二次确认；未修改或池为空时不打扰
        confirmRunninghubGlobalKeySave(configs) {
            const changedGlobalKey = (configs || []).some(item => item.key === 'runninghub.api_key');
            if (!changedGlobalKey || !this.shouldWarnRunninghubGlobalKey()) return true;
            const count = this.getRunninghubPoolConfiguredCount();
            return confirm(this.t('rh_global_key_save_confirm', { count }));
        },

        // 关闭配置弹窗并转到 RH 密钥池
        goToRunninghubKeyPool() {
            this.closeQuickConfigModal();
            this.closeConfigEditModal();
            this.switchPage('runninghubKeyPool');
        },

        // 加载密钥池聚合视图
        async loadRunninghubKeyPool() {
            this.runninghubKeyPool.loading = true;
            try {
                const response = await axios.get('/api/admin/runninghub-key-pool', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.runninghubKeyPool.list = response.data.data.pool || [];
                    this.runninghubKeyPool.globalApiKeyConfigured = response.data.data.global_api_key_configured;
                    this.runninghubKeyPool.loaded = true;
                }
            } catch (error) {
                console.error('Load runninghub key pool failed:', error);
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                this.runninghubKeyPool.loading = false;
            }
        },

        // 熔断状态文案映射
        circuitStatusText(status) {
            // 1-正常 0-手动停(此处已单独处理) -1-熔断中 -2-半开探测
            const map = {
                1: this.t('rh_status_enabled'),
                '-1': this.t('rh_status_circuit_open'),
                '-2': this.t('rh_status_half_open')
            };
            return map[String(status)] || this.t('rh_status_enabled');
        },

        // 熔断状态样式映射
        circuitStatusClass(status) {
            const map = {
                1: 'active',
                '-1': 'failed',
                '-2': 'pending'
            };
            return map[String(status)] || 'active';
        },

        // 密钥类型样式映射
        rhKeyTypeClass(keyType) {
            return keyType === 'wallet' ? 'key-type-wallet' : 'key-type-standard';
        },

        // 密钥类型文案映射
        rhKeyTypeText(keyType) {
            return keyType === 'wallet' ? this.t('rh_key_type_wallet') : this.t('rh_key_type_standard');
        },

        // 查看密钥明文
        async viewRunninghubKeyRaw(index) {
            try {
                const response = await axios.get(`/api/admin/runninghub-key-pool/${index}/raw`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    alert(response.data.data.api_key);
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        // 打开密钥编辑弹窗
        openRhKeyEditModal(item) {
            this.rhKeyEditModal.index = item.index;
            this.rhKeyEditModal.apiKey = ''; // 编辑时不回显明文，留空表示不修改
            this.rhKeyEditModal.apiKeyMasked = item.api_key_masked;
            this.rhKeyEditModal.label = item.label || '';
            this.rhKeyEditModal.maxSlots = item.max_slots || 1;
            this.rhKeyEditModal.enabled = item.enabled !== false;
            this.rhKeyEditModal.keyType = item.key_type === 'wallet' ? 'wallet' : 'standard';
            this.rhKeyEditModal.show = true;
        },

        // 关闭密钥编辑弹窗
        closeRhKeyEditModal() {
            this.rhKeyEditModal.show = false;
            this.rhKeyEditModal.index = null;
        },

        // 提交密钥编辑
        async submitRhKeyEdit() {
            if (!this.rhKeyEditModal.maxSlots || this.rhKeyEditModal.maxSlots < 1) {
                this.showToast(this.t('rh_max_slots_invalid'), 'error');
                return;
            }
            this.rhKeyEditModal.loading = true;
            try {
                // 仅传需要更新的字段；apiKey 留空则不修改
                const payload = {
                    max_slots: this.rhKeyEditModal.maxSlots,
                    label: this.rhKeyEditModal.label,
                    enabled: this.rhKeyEditModal.enabled,
                    key_type: this.rhKeyEditModal.keyType
                };
                if (this.rhKeyEditModal.apiKey.trim()) {
                    payload.api_key = this.rhKeyEditModal.apiKey.trim();
                }
                const response = await axios.put(
                    `/api/admin/runninghub-key-pool/${this.rhKeyEditModal.index}`,
                    payload,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('operation_success'), 'success');
                    this.closeRhKeyEditModal();
                    this.loadRunninghubKeyPool();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                this.rhKeyEditModal.loading = false;
            }
        },

        // 删除密钥槽位
        async deleteRunninghubKey(index) {
            if (!confirm(this.t('rh_confirm_delete'))) return;
            try {
                const response = await axios.delete(`/api/admin/runninghub-key-pool/${index}`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.showToast(this.t('operation_success'), 'success');
                    this.loadRunninghubKeyPool();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        // 重置熔断状态
        async resetRunninghubCircuit(index) {
            try {
                const response = await axios.post(
                    `/api/admin/runninghub-key-pool/${index}/reset-circuit`, {},
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('operation_success'), 'success');
                    this.loadRunninghubKeyPool();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },
        
        // ==================== 通用自托管 ComfyUI 实例池 ====================

        async loadSelfHostedPoolProviders() {
            const state = this.selfHostedPools;
            state.providersLoading = true;
            try {
                const response = await axios.get('/api/admin/comfyui-instance-pools', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code !== 0) return;
                state.providers = response.data.data?.providers || [];
                const currentExists = state.providers.some(item => item.provider === state.currentProvider);
                if (!currentExists) {
                    state.currentProvider = state.providers[0]?.provider || '';
                }
                await this.loadSelfHostedPool();
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                state.providersLoading = false;
            }
        },

        async switchSelfHostedPool(provider) {
            // ⚠️ v-model 的 change 监听早于模板 @change 触发，调用方传入的已是新值；
            // 因此这里不能拿 currentProvider 做"没变化就跳过"的判断，否则表格不刷新
            // 且会与当前平台错配。统一按传入值加载。
            if (!provider) return;
            this.selfHostedPools.currentProvider = provider;
            await this.loadSelfHostedPool();
        },

        async loadSelfHostedPool() {
            const state = this.selfHostedPools;
            if (!state.currentProvider) {
                state.list = [];
                state.activeTasksTotal = 0;
                return;
            }
            state.loading = true;
            try {
                const response = await axios.get(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}`,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code !== 0) return;
                const data = response.data.data || {};
                state.label = data.label || state.currentProvider;
                state.list = data.members || [];
                state.strategy = data.strategy || 'least_busy';
                state.idleShutdownEnabled = data.idle_shutdown_enabled !== false;
                const minutes = Number(data.idle_shutdown_minutes);
                state.idleShutdownMinutes = Number.isFinite(minutes) && minutes >= 1 ? minutes : 10;
                state.apiKeyConfigured = !!data.api_key_configured;
                state.poolMax = data.pool_max || 8;
                state.capabilities = data.capabilities || {};
                state.activeTasksTotal = data.active_tasks_total || 0;
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                state.loading = false;
            }
        },

        selfHostedPoolStateText(state) {
            const map = {
                empty: this.t('shp_state_empty'),
                enabled: this.t('shp_state_enabled'),
                busy: this.t('shp_state_busy'),
                circuit_open: this.t('shp_state_circuit_open'),
                half_open: this.t('shp_state_half_open'),
                removing: this.t('shp_state_removing'),
                dead: this.t('shp_state_dead')
            };
            return map[state] || state || '-';
        },

        selfHostedPoolStateClass(state) {
            const map = {
                enabled: 'active',
                busy: 'pending',
                circuit_open: 'inactive',
                half_open: 'pending',
                removing: 'inactive',
                dead: 'inactive'
            };
            return map[state] || '';
        },

        formatSelfHostedPoolTime(epochSeconds) {
            if (!epochSeconds) return '—';
            return this.formatDate(new Date(epochSeconds * 1000).toISOString());
        },

        openSelfHostedPoolEditModal(item) {
            const state = this.selfHostedPools;
            state.editModal = {
                show: true,
                slot: item.slot,
                instanceId: item.instance_id || '',
                note: item.note || '',
                disabled: !!item.disabled,
                isNew: !item.configured,
                provider: state.currentProvider,
                loading: false
            };
        },

        closeSelfHostedPoolEditModal() {
            this.selfHostedPools.editModal.show = false;
        },

        async onSelfHostedPoolEditProviderChange() {
            const state = this.selfHostedPools;
            const modal = state.editModal;
            const target = modal.provider;
            if (!target || target === state.currentProvider) return;
            const slot = modal.slot;
            modal.show = false;
            await this.switchSelfHostedPool(target);
            // 按目标平台的同槽位状态重建弹窗：未配置→新建表单，已配置→编辑表单
            const item = (state.list || []).find(entry => entry.slot === slot);
            if (!item) {
                this.showToast(this.t('operation_failed'), 'error');
                return;
            }
            this.openSelfHostedPoolEditModal(item);
        },

        // 409（实例仍有活跃任务）二次确认：管理员确认后带 force 重试。
        // 语义：只解除任务与该实例的绑定，任务本身继续重试（可改派到池内其他实例）。
        confirmSelfHostedPoolForce(detail, force) {
            if (force) return true;
            const message = detail || this.t('shp_force_confirm');
            return confirm(this.t('shp_force_confirm_with_detail', { detail: message }));
        },

        async submitSelfHostedPoolEdit(force = false) {
            const state = this.selfHostedPools;
            const modal = state.editModal;
            const instanceId = (modal.instanceId || '').trim();
            if (!instanceId) {
                this.showToast(this.t('shp_instance_required'), 'error');
                return;
            }
            modal.loading = true;
            try {
                const response = await axios.put(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/members/${modal.slot}`,
                    {
                        instance_id: instanceId,
                        note: (modal.note || '').trim(),
                        disabled: !!modal.disabled,
                        force: !!force
                    },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('operation_success'), 'success');
                    this.closeSelfHostedPoolEditModal();
                    await this.loadSelfHostedPoolProviders();
                }
            } catch (error) {
                const status = error?.response?.status;
                const detail = error?.response?.data?.detail;
                if (status === 409 && !force) {
                    if (this.confirmSelfHostedPoolForce(detail, force)) {
                        modal.loading = false;
                        await this.submitSelfHostedPoolEdit(true);
                    }
                    return;
                }
                this.showToast(detail || this.t('operation_failed'), 'error');
            } finally {
                modal.loading = false;
            }
        },

        async removeSelfHostedPoolMember(item, force = false) {
            if (!item.configured && !item.note) return;
            if (!force && !confirm(this.t('shp_remove_confirm'))) return;
            const state = this.selfHostedPools;
            const config = { headers: { 'Authorization': `Bearer ${this.authToken}` } };
            if (force) config.params = { force: true };
            try {
                const response = await axios.delete(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/members/${item.slot}`,
                    config
                );
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('operation_success'), 'success');
                    await this.loadSelfHostedPoolProviders();
                }
            } catch (error) {
                const status = error?.response?.status;
                const detail = error?.response?.data?.detail;
                if (status === 409 && !force) {
                    if (this.confirmSelfHostedPoolForce(detail, force)) {
                        await this.removeSelfHostedPoolMember(item, true);
                    }
                    return;
                }
                this.showToast(detail || this.t('operation_failed'), 'error');
            }
        },

        async shutdownSelfHostedPoolMember(item) {
            const state = this.selfHostedPools;
            if (!item.configured) return;
            if ((item.active_tasks_db || 0) > 0) {
                this.showToast(this.t('shp_shutdown_busy', { count: item.active_tasks_db }), 'error');
                return;
            }
            if (!confirm(this.t('shp_shutdown_confirm', { instance_id: item.instance_id }))) return;
            try {
                const response = await axios.post(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/members/${item.slot}/shutdown`,
                    {},
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('operation_success'), 'success');
                    await this.loadSelfHostedPoolProviders();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        async toggleSelfHostedPoolMemberDisabled(item) {
            const state = this.selfHostedPools;
            const nextDisabled = !item.disabled;
            try {
                const response = await axios.put(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/members/${item.slot}`,
                    {
                        instance_id: item.instance_id,
                        note: item.note || '',
                        disabled: nextDisabled
                    },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(
                        nextDisabled ? this.t('shp_disabled_on') : this.t('shp_disabled_off'),
                        'success'
                    );
                    await this.loadSelfHostedPoolProviders();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        async resetSelfHostedPoolCircuit(item) {
            const state = this.selfHostedPools;
            try {
                const response = await axios.post(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/members/${item.slot}/reset-circuit`,
                    {},
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('operation_success'), 'success');
                    await this.loadSelfHostedPool();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            }
        },

        openSelfHostedPoolDestroyConfirm(item) {
            const state = this.selfHostedPools;
            if (!state.capabilities.destroy) {
                this.showToast(this.t('shp_destroy_not_supported'), 'error');
                return;
            }
            state.destroyConfirm = {
                show: true,
                slot: item.slot,
                instanceId: item.instance_id,
                loading: false
            };
        },

        cancelSelfHostedPoolDestroy() {
            this.selfHostedPools.destroyConfirm.show = false;
        },

        async confirmSelfHostedPoolDestroy() {
            const state = this.selfHostedPools;
            const confirmState = state.destroyConfirm;
            const template = state.capabilities.destroy_url_template || '';
            if (!template) return;
            confirmState.loading = true;
            try {
                const url = template.replace('{instance_id}', encodeURIComponent(confirmState.instanceId));
                const response = await axios.post(url, {}, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('operation_success'), 'success');
                    confirmState.show = false;
                    await this.loadSelfHostedPoolProviders();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                confirmState.loading = false;
            }
        },

        async saveSelfHostedPoolStrategy() {
            const state = this.selfHostedPools;
            state.saving = true;
            try {
                const response = await axios.put(
                    `/api/admin/comfyui-instance-pools/${encodeURIComponent(state.currentProvider)}/settings`,
                    {
                        strategy: state.strategy,
                        idle_shutdown_enabled: !!state.idleShutdownEnabled,
                        idle_shutdown_minutes: Number(state.idleShutdownMinutes) || 10,
                    },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('operation_success'), 'success');
                    await this.loadSelfHostedPool();
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('operation_failed'), 'error');
            } finally {
                state.saving = false;
            }
        },

        openSelfHostedPoolProvision() {
            const state = this.selfHostedPools;
            if (state.currentProvider === 'xiangongyun' &&
                state.capabilities.provision_action === 'xgy_provision_modal') {
                this.openXgyProvisionModal();
                return;
            }
            if (state.currentProvider === 'compshare' &&
                state.capabilities.provision_action === 'compshare_provision_flow') {
                this.openCompshareProvisionFlow();
                return;
            }
            this.showToast(this.t('shp_provision_not_supported'), 'error');
        },

        // 弹框显示敏感配置值（从后端获取完整值）
        async showSensitiveValue(item) {
            try {
                const response = await axios.get('/api/admin/config/raw', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params: { key: item.config_key }
                });
                
                if (response.data.code === 0) {
                    this.sensitiveValueModal.configKey = item.config_key;
                    this.sensitiveValueModal.value = response.data.data.config_value || '';
                    this.sensitiveValueModal.show = true;
                }
            } catch (error) {
                console.error('Failed to get raw config value:', error);
                this.showToast(this.t('toast_get_config_value_failed'), 'error');
            }
        },
        
        // 关闭敏感配置值弹窗
        closeSensitiveValueModal() {
            this.sensitiveValueModal.show = false;
            this.sensitiveValueModal.configKey = '';
            this.sensitiveValueModal.value = '';
        },
        
        // 复制敏感配置值
        copySensitiveValue() {
            const input = document.getElementById('sensitiveValueInput');
            if (input) {
                input.select();
                document.execCommand('copy');
                this.showToast(this.t('toast_copied'), 'success');
            }
        },
        
        // ==================== 快速配置方法（两栏模式） ====================

        // 切换分类 tab：记录用户手动切换，配置异步加载完成后不再自动跳转覆盖
        switchQuickConfigCategory(cat) {
            this.quickConfigModal.userSwitchedCategory = true;
            this.quickConfigModal.activeCategory = cat;
        },

        // 打开快速配置弹窗
        async openQuickConfigModal() {
            this.quickConfigModal.show = true;
            this.quickConfigModal.activeCategory = 'llm';
            this.quickConfigModal.selectedProviderIds = [];
            this.quickConfigModal.providerFormData = {};
            this.quickConfigModal.originalValues = {};
            this.quickConfigModal.testLoading = {};
            this.quickConfigModal.testResults = {};
            this.quickConfigModal.saveLoading = {};
            this.quickConfigModal.secretRevealed = {};
            this.quickConfigModal.leftPanelOpen = true;
            this.quickConfigModal.quickSelected = false;
            this.quickConfigModal.userSwitchedCategory = false;

            // 商业版：获取 RH 密钥池状态，用于提醒全局 Key 与池内 Key 的区别
            void this.ensureRunninghubKeyPoolWarningData(true);

            // 从后端加载现有配置值
            try {
                const quickConfigsResp = await axios.get('/api/admin/config/quick-configs', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (quickConfigsResp.data.code === 0) {
                    const configs = quickConfigsResp.data.data.configs || [];

                    for (const config of configs) {
                        try {
                            const response = await axios.get('/api/admin/config/raw', {
                                headers: { 'Authorization': `Bearer ${this.authToken}` },
                                params: { key: config.key }
                            });

                            if (response.data.code === 0) {
                                const value = response.data.data.config_value || '';
                                // 通过反向映射找到对应的 provider 和 field（一对多：共享键映射到多个供应商）
                                const mappings = CONFIG_KEY_TO_PROVIDER_FIELD[config.key] || [];
                                mappings.forEach(({ providerId, fieldId }) => {
                                    // 初始化 provider 的 form data
                                    if (!this.quickConfigModal.providerFormData[providerId]) {
                                        this.quickConfigModal.providerFormData[providerId] = {};
                                    }
                                    if (!this.quickConfigModal.originalValues[providerId]) {
                                        this.quickConfigModal.originalValues[providerId] = {};
                                    }
                                    this.quickConfigModal.providerFormData[providerId][fieldId] = value;
                                    this.quickConfigModal.originalValues[providerId][fieldId] = value;

                                    // 自动选中已有配置的服务商（仅当必填字段有值时才选中）
                                    if (value && !this.quickConfigModal.selectedProviderIds.includes(providerId) && !this.quickConfigModal.quickSelected) {
                                        const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
                                        const field = provider && provider.fields.find(f => f.id === fieldId);
                                        // 只有必填字段（如 api_key）有值才自动选中，忽略 base_url 等可选字段
                                        if (field && field.required) {
                                            this.quickConfigModal.selectedProviderIds.push(providerId);
                                        }
                                    }
                                });
                            }
                        } catch (e) {
                            console.log(`Config ${config.key} not found, will create on save`);
                        }
                    }

                    // 切换到第一个有选中服务商的分类（用户在加载期间已手动切 tab 则尊重其选择）
                    if (!this.quickConfigModal.userSwitchedCategory) {
                        for (const cat of Object.keys(CATEGORY_LABELS)) {
                            const hasSelected = this.quickConfigModal.selectedProviderIds.some(id => {
                                const p = PROVIDER_DEFINITIONS.find(d => d.id === id);
                                return p && p.category === cat;
                            });
                            if (hasSelected) {
                                this.quickConfigModal.activeCategory = cat;
                                break;
                            }
                        }
                    }
                }
            } catch (error) {
                console.error('Failed to load quick config values:', error);
            }
        },

        // 关闭快速配置弹窗
        closeQuickConfigModal() {
            this.quickConfigModal.show = false;
            this.quickConfigModal.loading = false;
            this.quickConfigModal.selectedProviderIds = [];
            this.quickConfigModal.providerFormData = {};
            this.quickConfigModal.originalValues = {};
            this.quickConfigModal.testLoading = {};
            this.quickConfigModal.testResults = {};
            this.quickConfigModal.saveLoading = {};
            this.quickConfigModal.secretRevealed = {};
        },

        // 打开/关闭字段示例图灯箱
        openImagePreview(src) {
            this.imagePreviewModal.src = src;
            this.imagePreviewModal.show = true;
        },

        closeImagePreview() {
            this.imagePreviewModal.show = false;
            this.imagePreviewModal.src = '';
        },

        // 点击左侧服务商卡片：未选中则选中并定位；已选中则不再取消选中
        // （取消入口收敛为右侧配置卡片右上角 ✕），而是联动右侧滚动定位到该服务商的配置卡片
        handleProviderCardClick(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            if (provider && provider.commercialOnly && this.isCommunityEdition) {
                this.showToast(this.t('toast_commercial_only_use'), 'error');
                return;
            }

            if (!this.quickConfigModal.selectedProviderIds.includes(providerId)) {
                this.quickConfigModal.selectedProviderIds.push(providerId);
                // 初始化 form data
                if (!this.quickConfigModal.providerFormData[providerId]) {
                    this.quickConfigModal.providerFormData[providerId] = {};
                }
                if (!this.quickConfigModal.originalValues[providerId]) {
                    this.quickConfigModal.originalValues[providerId] = {};
                }
            }
            this.scrollToProviderCard(providerId);
        },

        // 右侧面板滚动定位到指定服务商的配置卡片（同 baseName 合并为同一张卡）并高亮闪烁
        scrollToProviderCard(providerId) {
            const base = this.getProviderBaseName(providerId);
            this.$nextTick(() => {
                const el = document.getElementById(`qc-config-card-${base}`);
                if (!el) return;
                el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                el.classList.remove('qc-config-card-highlight');
                // 强制重绘以重启动画，连续点击时能再次高亮
                void el.offsetWidth;
                el.classList.add('qc-config-card-highlight');
                clearTimeout(this._qcHighlightTimer);
                this._qcHighlightTimer = setTimeout(() => {
                    el.classList.remove('qc-config-card-highlight');
                }, 1600);
            });
        },

        // 快速设置：选择 DeepSeek 大模型 + 多米（单条目即覆盖生图/生视频，共享同一 Token）
        handleQuickSetup() {
            this.quickConfigModal.quickSelected = true;
            const ids = ['deepseek', 'duomi'];
            this.quickConfigModal.selectedProviderIds = [...ids];
            this.quickConfigModal.originalValues = this.quickConfigModal.originalValues || {};
            ids.forEach(id => {
                if (!this.quickConfigModal.providerFormData[id]) {
                    this.quickConfigModal.providerFormData[id] = {};
                }
                if (!this.quickConfigModal.originalValues[id]) {
                    this.quickConfigModal.originalValues[id] = {};
                }
            });
            this.quickConfigModal.activeCategory = 'llm';
            this.showToast(this.t('toast_auto_selected_recommended'), 'success');
        },

        // 移除已选服务商（同 baseName 的合并项一并取消，如火山大模型/多媒体条目）
        removeProvider(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            const base = provider ? (provider.baseName || provider.id) : providerId;
            this.quickConfigModal.selectedProviderIds = this.quickConfigModal.selectedProviderIds.filter(id => {
                const p = PROVIDER_DEFINITIONS.find(d => d.id === id);
                return !p || (p.baseName || p.id) !== base;
            });
        },

        // 获取服务商 baseName（同 token/api_key 的生图/生视频等归为一组）
        getProviderBaseName(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            return provider ? (provider.baseName || provider.id) : providerId;
        },

        // 同 baseName 下所有 provider id（含未选中的兄弟项，便于读取已加载的配置）
        getProviderIdsByBaseName(baseName) {
            return PROVIDER_DEFINITIONS
                .filter(p => (p.baseName || p.id) === baseName)
                .map(p => p.id);
        },

        // 获取表单字段值（同 baseName 兄弟项共享，如火山大模型与多媒体共用一份 api_key）
        getFormField(providerId, fieldId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            if (provider) {
                const field = provider.fields.find(f => f.id === fieldId);
                if (field && field.readOnly && field.defaultValue) {
                    return field.defaultValue;
                }
            }
            const direct = (this.quickConfigModal.providerFormData[providerId] || {})[fieldId];
            if (direct) return direct;
            const base = this.getProviderBaseName(providerId);
            for (const id of this.getProviderIdsByBaseName(base)) {
                if (id === providerId) continue;
                const v = (this.quickConfigModal.providerFormData[id] || {})[fieldId];
                if (v) return v;
            }
            return '';
        },

        // 更新表单字段值（写入当前 id，并同步到同 baseName 的已选兄弟项，保证计数/保存一致）
        updateFormField(providerId, fieldId, value) {
            if (!this.quickConfigModal.providerFormData[providerId]) {
                this.quickConfigModal.providerFormData[providerId] = {};
            }
            this.quickConfigModal.providerFormData[providerId][fieldId] = value;

            const base = this.getProviderBaseName(providerId);
            this.quickConfigModal.selectedProviderIds.forEach(id => {
                if (id === providerId) return;
                if (this.getProviderBaseName(id) !== base) return;
                if (!this.quickConfigModal.providerFormData[id]) {
                    this.quickConfigModal.providerFormData[id] = {};
                }
                this.quickConfigModal.providerFormData[id][fieldId] = value;
            });
        },

        // 判断服务商是否已配置：同 baseName 任一兄弟有值即算已配置
        isProviderConfigured(providerId) {
            const base = this.getProviderBaseName(providerId);
            return this.getProviderIdsByBaseName(base).some(id => {
                const formData = this.quickConfigModal.providerFormData[id];
                if (!formData) return false;
                return Object.values(formData).some(v => v && String(v).trim());
            });
        },

        // 密钥类字段判定：这类字段默认覆盖毛玻璃遮罩，点击眼睛按钮才显示完整密钥
        // （app_key/access_key 为火山语音合成凭证，private_key 为优云智算 AccessKey Secret，同属敏感密钥）
        isSecretField(field) {
            return !field.readOnly && ['api_key', 'token', 'app_key', 'access_key', 'secret_key', 'asset_api_key', 'private_key'].includes(field.id);
        },

        // 条件显示字段：visibleIf: { field: '<fieldId>', truthy?: true, equals?: '<value>' }
        // 基于当前表单值求值（同 baseName 兄弟卡片共享字段值，见 getFormField）
        isFieldVisible(provider, field) {
            const cond = field.visibleIf;
            if (!cond || !cond.field) return true;
            const val = String(this.getFormField(provider.id, cond.field) || '');
            if (cond.truthy) return val.trim() !== '';
            if ('equals' in cond) return val === cond.equals;
            return true;
        },

        // 密钥字段是否应自动上玻璃遮罩：仅当值来自已保存配置（与打开弹窗时加载的原始值一致，
        // 保存成功后 originalValues 会同步更新）时遮罩；用户正在输入的新值不遮，避免输入被玻璃挡住
        isSecretAutoMasked(providerId, fieldId) {
            const val = String(this.getFormField(providerId, fieldId) || '');
            if (!val.trim()) return false;
            const base = this.getProviderBaseName(providerId);
            return this.getProviderIdsByBaseName(base).some(id => {
                const orig = (this.quickConfigModal.originalValues[id] || {})[fieldId];
                return orig !== undefined && orig !== null && String(orig) === val;
            });
        },

        // 密钥显示状态 key：按 baseName 分组（同组兄弟项共用同一份密钥，眼睛状态保持同步）
        secretStateKey(providerId, fieldId) {
            return `${this.getProviderBaseName(providerId)}::${fieldId}`;
        },

        isSecretRevealed(providerId, fieldId) {
            return !!this.quickConfigModal.secretRevealed[this.secretStateKey(providerId, fieldId)];
        },

        // 切换密钥毛玻璃遮罩：点击眼睛按钮显示完整密钥 / 重新遮住
        toggleSecretReveal(providerId, fieldId) {
            const key = this.secretStateKey(providerId, fieldId);
            this.quickConfigModal.secretRevealed[key] = !this.quickConfigModal.secretRevealed[key];
        },

        // 用户编辑密钥时退出遮罩机制（清掉眼睛状态；值改回原始值后玻璃会自动恢复）
        clearSecretReveal(providerId, fieldId) {
            delete this.quickConfigModal.secretRevealed[this.secretStateKey(providerId, fieldId)];
        },

        // 判断服务商"密钥"（api_key/token/app_key/access_key 等必填字段）是否有值，
        // 与 openQuickConfigModal 的自动选中规则互为正反：打开弹窗时必填字段有值才自动选中，
        // 保存后密钥为空则撤销选中
        isProviderKeyFilled(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            if (!provider) return true;
            const keyField = provider.fields.find(f => f.required && ['api_key', 'token', 'app_key', 'access_key'].includes(f.id))
                || provider.fields.find(f => f.required && !f.readOnly);
            if (!keyField) return true;
            return String(this.getFormField(providerId, keyField.id) || '').trim() !== '';
        },

        // 保存单个服务商的配置
        async saveProviderConfig(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            if (!provider) return;

            const configs = [];
            const formData = this.quickConfigModal.providerFormData[providerId] || {};
            const origData = this.quickConfigModal.originalValues[providerId] || {};

            // ai.comfly.chat 只允许填在聚合站2中
            const baseUrl = (formData['base_url'] || '').trim().toLowerCase();
            if (baseUrl.includes('ai.comfly.chat')) {
                if (provider.baseName !== 'site_2') {
                    this.showToast(this.t('toast_aggregator_site2_only'), 'error');
                    return;
                }
            }

            provider.fields.forEach(field => {
                if (field.readOnly) return;
                const configKey = provider.configKeyMap[field.id];
                if (!configKey) return;
                const currentValue = (formData[field.id] || '').trim();
                const originalValue = (origData[field.id] || '').trim();
                if (currentValue !== originalValue) {
                    configs.push({ key: configKey, value: currentValue });
                }
            });

            if (configs.length === 0) {
                this.showToast(this.t('toast_config_unchanged'), 'success');
                return;
            }

            if (!this.confirmRunninghubGlobalKeySave(configs)) return;

            this.quickConfigModal.saveLoading[providerId] = true;

            try {
                const response = await axios.put('/api/admin/config/batch',
                    { configs },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    const data = response.data.data;
                    const updatedCount = data.results.filter(r => r.status === 'updated').length;
                    this.showToast(this.t('toast_config_saved') + (typeof window !== 'undefined' && window.t ? window.t("legacy_7c05410a2702", { value0: updatedCount }) : ` (${updatedCount} 项更新)`), 'success');
                    // 更新原始值（一对多：同步到所有共享该配置键的供应商，如火山大模型/多媒体条目）
                    configs.forEach(c => {
                        const mappings = CONFIG_KEY_TO_PROVIDER_FIELD[c.key] || [];
                        mappings.forEach(({ providerId, fieldId }) => {
                            // 只更新已初始化的供应商，避免为未选中的项创建空数据
                            if (!this.quickConfigModal.originalValues[providerId]) return;
                            this.quickConfigModal.originalValues[providerId][fieldId] = c.value;
                        });
                    });
                    // 密钥被清空时撤销左侧选中：仅处理同 baseName 整组（共享密钥的兄弟项），
                    // 与 openQuickConfigModal 的自动选中规则互为正反
                    const base = this.getProviderBaseName(providerId);
                    this.quickConfigModal.selectedProviderIds = this.quickConfigModal.selectedProviderIds.filter(id =>
                        this.getProviderBaseName(id) !== base || this.isProviderKeyFilled(id)
                    );
                    this.loadConfigs();
                }
            } catch (error) {
                console.error('Save provider config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_save_failed');
                this.showToast(detail, 'error');
            } finally {
                this.quickConfigModal.saveLoading[providerId] = false;
            }
        },

        // 测试服务商连接
        async testProviderConnection(providerId) {
            const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
            if (!provider || !provider.testEndpoint) return;

            const formData = this.quickConfigModal.providerFormData[providerId] || {};
            this.quickConfigModal.testLoading[providerId] = true;
            this.quickConfigModal.testResults[providerId] = null;

            try {
                const payload = {
                    api_key: formData.api_key || formData.token || '',
                    base_url: formData.base_url || null
                };

                const endpoint = provider.testEndpoint === 'google'
                    ? '/api/admin/config/test-google'
                    : '/api/admin/config/test-qwen';

                const response = await axios.post(endpoint, payload, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.quickConfigModal.testResults[providerId] = {
                        success: true,
                        message: response.data.message
                    };
                } else {
                    this.quickConfigModal.testResults[providerId] = {
                        success: false,
                        message: response.data.message
                    };
                }
            } catch (error) {
                console.error('Test connection failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_test_failed');
                this.quickConfigModal.testResults[providerId] = {
                    success: false,
                    message: detail
                };
            } finally {
                this.quickConfigModal.testLoading[providerId] = false;
            }
        },

        // ==================== 仙宫云一键开通 ====================

        // 打开一键开通弹窗（表单复位 + 恢复进行中的部署）
        openXgyProvisionModal() {
            const m = this.xgyProvisionModal;
            m.show = true;
            m.token = '';
            m.phase = 'idle';
            m.loading = false;
            m.confirmLoading = false;
            m.instanceUuid = '';
            m.startedAt = null;
            m.elapsedSeconds = 0;
            m.statusText = '';
            m.error = '';
            m.force = false;
            m.conflictUuid = '';
            m.conflictPoolSize = 0;
            m.conflictPoolFull = false;
            m.destroyConfirm = false;
            m.destroyLoading = false;
            m.boundUuid = '';
            // 主实例绑定情况从配置实时读取（槽位 0 由自托管池页管理，不在快速配置表单里）
            axios.get('/api/admin/config/raw', {
                headers: { 'Authorization': `Bearer ${this.authToken}` },
                params: { key: 'xiangongyun.instance_uuid' }
            }).then(response => {
                if (response.data.code === 0) {
                    m.boundUuid = (response.data.data.config_value || '').trim();
                }
            }).catch(() => { /* 读取失败仅影响销毁入口可用性，静默降级 */ });
            this.restoreXgyProvisionPending();
        },

        closeXgyProvisionModal() {
            // 关闭弹窗不停止轮询：部署继续在后台推进，完成后 toast + 回填表单；
            // pending 记录保留在 sessionStorage（刷新页面重开仍可恢复）
            this.xgyProvisionModal.show = false;
        },

        stopXgyProvisionTimers() {
            const m = this.xgyProvisionModal;
            if (m.pollTimer) { clearInterval(m.pollTimer); m.pollTimer = null; }
            if (m.elapsedTimer) { clearInterval(m.elapsedTimer); m.elapsedTimer = null; }
        },

        saveXgyProvisionPending() {
            const m = this.xgyProvisionModal;
            if (!m.instanceUuid || !m.token) return;
            try {
                sessionStorage.setItem(XGY_PROVISION_PENDING_KEY, JSON.stringify({
                    instance_uuid: m.instanceUuid,
                    token: m.token,
                    force: !!m.force,
                    started_at: m.startedAt || Date.now()
                }));
            } catch (e) { /* sessionStorage 不可用时忽略：仅影响刷新恢复 */ }
        },

        clearXgyProvisionPending() {
            try { sessionStorage.removeItem(XGY_PROVISION_PENDING_KEY); } catch (e) {}
        },

        restoreXgyProvisionPending() {
            let pending = null;
            try {
                pending = JSON.parse(sessionStorage.getItem(XGY_PROVISION_PENDING_KEY) || 'null');
            } catch (e) { pending = null; }
            if (!pending || !pending.instance_uuid || !pending.token) return;
            // 刷新恢复必须保留 force，否则池满替换会在 confirm 时丢失上下文。
            this.xgyProvisionModal.token = pending.token;
            this.startXgyProvisionPolling(
                pending.instance_uuid, pending.started_at, !!pending.force
            );
        },

        // force 未满表示确认新增入池，满池表示确认替换主绑定。
        async startXgyProvision(force = false) {
            const m = this.xgyProvisionModal;
            const token = (m.token || '').trim();
            if (!token) {
                m.error = this.t('xgy_provision_error_token_required');
                return;
            }
            m.error = '';
            m.force = !!force;
            m.conflictUuid = '';
            m.conflictPoolFull = false;
            m.loading = true;
            m.phase = 'deploying';
            try {
                const response = await axios.post('/api/admin/xiangongyun/provision',
                    { token, force },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    const uuid = response.data.data?.instance_uuid || '';
                    if (uuid) {
                        this.startXgyProvisionPolling(uuid, Date.now(), force);
                    } else {
                        m.phase = 'error';
                        m.error = this.t('xgy_provision_error_generic');
                    }
                } else {
                    m.phase = 'error';
                    m.error = response.data.message || this.t('xgy_provision_error_generic');
                }
            } catch (error) {
                const status = error?.response?.status;
                const detail = error?.response?.data?.detail;
                const msg = typeof detail === 'string' ? detail : (detail?.message || '');
                if (status === 409) {
                    m.phase = 'idle';
                    m.force = false;
                    m.conflictUuid = detail?.existing_uuid || '';
                    m.conflictPoolSize = detail?.pool_size || 0;
                    m.conflictMaxInstances = detail?.max_instances || 8;
                    m.conflictPoolFull = !!detail?.pool_full;
                    if (!m.conflictUuid) {
                        m.error = msg || this.t('xgy_provision_error_generic');
                    }
                } else {
                    m.phase = 'error';
                    m.error = msg || this.t('xgy_provision_error_generic');
                }
            } finally {
                m.loading = false;
            }
        },

        // 进入轮询阶段：立即探测一轮 + 15s 间隔轮询 + 已耗时计时
        startXgyProvisionPolling(instanceUuid, startedAt, force = false) {
            const m = this.xgyProvisionModal;
            m.instanceUuid = instanceUuid;
            m.startedAt = startedAt || Date.now();
            m.force = !!force;
            m.phase = 'polling';
            m.error = '';
            this.saveXgyProvisionPending();
            this.stopXgyProvisionTimers();
            this.pollXgyProvisionConfirm();
            m.pollTimer = setInterval(() => this.pollXgyProvisionConfirm(), 15000);
            m.elapsedTimer = setInterval(() => {
                m.elapsedSeconds = Math.floor((Date.now() - (m.startedAt || Date.now())) / 1000);
            }, 1000);
        },

        // 单轮进度推进：查询实例状态；running 且 ComfyUI 就绪时后端已写配置 → done
        async pollXgyProvisionConfirm() {
            const m = this.xgyProvisionModal;
            if (m.phase !== 'polling' || !m.instanceUuid || !m.token) return;
            if (m.confirmLoading) return;
            m.confirmLoading = true;
            try {
                const response = await axios.post(
                    `/api/admin/xiangongyun/provision/${encodeURIComponent(m.instanceUuid)}/confirm`,
                    { token: m.token, force: !!m.force },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code !== 0) {
                    m.error = response.data.message || this.t('xgy_provision_error_generic');
                    return;
                }
                const data = response.data.data || {};
                if (data.status) m.statusText = data.status;
                const statusStr = String(data.status || '');
                if (statusStr && XGY_PROVISION_FAILED_STATUS_HINTS.some(h => statusStr.includes(h))) {
                    this.stopXgyProvisionTimers();
                    m.phase = 'error';
                    m.error = this.t('xgy_provision_failed_status') + `（${statusStr}）`;
                    this.clearXgyProvisionPending();
                    return;
                }
                if (data.done) {
                    await this.finishXgyProvision(data);
                } else {
                    m.error = '';
                }
            } catch (error) {
                const detail = error?.response?.data?.detail;
                const msg = typeof detail === 'string' ? detail : (detail?.message || '');
                m.error = msg || this.t('xgy_provision_poll_retry_hint');
            } finally {
                m.confirmLoading = false;
            }
        },

        // 开通完成：回填凭据；主实例（槽位 0）由自托管池页管理，这里只刷新销毁入口的绑定显示
        async finishXgyProvision(data = {}) {
            const m = this.xgyProvisionModal;
            this.stopXgyProvisionTimers();
            m.phase = 'done';
            m.error = '';
            this.clearXgyProvisionPending();
            const providerId = 'xiangongyun_video';
            if (!this.quickConfigModal.providerFormData[providerId]) {
                this.quickConfigModal.providerFormData[providerId] = {};
            }
            if (!this.quickConfigModal.originalValues[providerId]) {
                this.quickConfigModal.originalValues[providerId] = {};
            }
            this.quickConfigModal.providerFormData[providerId].api_key = m.token;
            this.quickConfigModal.originalValues[providerId].api_key = m.token;
            if (data.config_key === 'xiangongyun.instance_uuid') {
                m.boundUuid = m.instanceUuid;
            }
            this.showToast(this.t('xgy_provision_done_toast'), 'success');
            this.loadConfigs();
        },

        // 停止追踪：仅停 UI 轮询；实例仍在平台创建，pending 保留供下次打开恢复
        stopTrackingXgyProvision() {
            const m = this.xgyProvisionModal;
            this.stopXgyProvisionTimers();
            m.phase = 'idle';
            m.error = '';
            m.show = false;
        },

        // ==================== 优云智算一键开通（轻流程） ====================
        // 与仙宫云的差异：凭据用运营方 AccessKey（系统配置 compshare.*），无 token 输入
        // 环节，因此不开弹窗——confirm 二次确认计费 + 15s 轮询 + toast 汇报进度。

        stopCompshareProvisionTimers() {
            const f = this.compshareProvisionFlow;
            if (f.pollTimer) { clearInterval(f.pollTimer); f.pollTimer = null; }
        },

        async openCompshareProvisionFlow() {
            const f = this.compshareProvisionFlow;
            if (f.submitting) return;
            // 计费红线：Postpay 按小时后付费归运营方账号，必须二次确认
            if (!confirm(this.t('compshare_provision_confirm_billing'))) return;
            await this.submitCompshareProvision(false);
        },

        async submitCompshareProvision(force) {
            const f = this.compshareProvisionFlow;
            f.submitting = true;
            try {
                const response = await axios.post('/api/admin/compshare/provision',
                    { force },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    const instanceId = response.data.data?.instance_uuid || '';
                    if (!instanceId) {
                        this.showToast(this.t('compshare_provision_error_generic'), 'error');
                        return;
                    }
                    f.instanceId = instanceId;
                    f.startedAt = Date.now();
                    f.failedPolls = 0;
                    this.showToast(this.t('compshare_provision_submitted', { instance_id: instanceId }), 'success');
                    this.stopCompshareProvisionTimers();
                    this.pollCompshareProvisionConfirm();
                    f.pollTimer = setInterval(() => this.pollCompshareProvisionConfirm(), 15000);
                }
            } catch (error) {
                const status = error?.response?.status;
                const detail = error?.response?.data?.detail;
                const msg = typeof detail === 'string' ? detail : (detail?.message || '');
                if (status === 409 && !force) {
                    // 池已有成员/满池：展示后端冲突文案，二次确认后强制继续（语义同仙宫云 force）
                    if (msg && confirm(msg + '\n\n' + this.t('compshare_provision_force_confirm'))) {
                        await this.submitCompshareProvision(true);
                        return;
                    }
                    if (msg) this.showToast(msg, 'error');
                } else {
                    this.showToast(msg || this.t('compshare_provision_error_generic'), 'error');
                }
            } finally {
                f.submitting = false;
            }
        },

        async pollCompshareProvisionConfirm() {
            const f = this.compshareProvisionFlow;
            if (!f.instanceId || f.confirmLoading) return;
            f.confirmLoading = true;
            try {
                const response = await axios.post(
                    `/api/admin/compshare/provision/${encodeURIComponent(f.instanceId)}/confirm`,
                    {},
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code !== 0) {
                    f.failedPolls += 1;
                    if (f.failedPolls >= 20) this.stopCompshareProvisionTimers();
                    return;
                }
                f.failedPolls = 0;
                const data = response.data.data || {};
                // 总超时：超过上限仍未就绪（done）则停止轮询并给出可操作提示
                if (!data.done && f.startedAt && Date.now() - f.startedAt > COMPSHARE_PROVISION_TIMEOUT_MS) {
                    this.stopCompshareProvisionTimers();
                    this.showToast(this.t('compshare_provision_timeout'), 'error');
                    return;
                }
                const statusStr = String(data.status || '');
                if (statusStr && XGY_PROVISION_FAILED_STATUS_HINTS.some(h => statusStr.includes(h))) {
                    this.stopCompshareProvisionTimers();
                    this.showToast(this.t('compshare_provision_failed_status') + `（${statusStr}）`, 'error');
                    return;
                }
                if (data.done) {
                    this.stopCompshareProvisionTimers();
                    // 主实例（槽位 0）由自托管池页管理，开通完成仅提示 + 刷新配置列表
                    this.showToast(this.t('compshare_provision_done_toast', { instance_id: f.instanceId }), 'success');
                    this.loadConfigs();
                }
            } catch (error) {
                // 平台抖动容忍：连续失败超上限才停止轮询
                f.failedPolls += 1;
                if (f.failedPolls >= 20) this.stopCompshareProvisionTimers();
            } finally {
                f.confirmLoading = false;
            }
        },

        // 销毁当前绑定实例（两段确认后的第二段触发；后端会同步清空绑定配置）
        async destroyBoundXgyInstance() {
            const m = this.xgyProvisionModal;
            const uuid = m.boundUuid;
            if (!uuid || m.destroyLoading) return;
            m.destroyLoading = true;
            m.error = '';
            try {
                const response = await axios.post(
                    `/api/admin/xiangongyun/provision/${encodeURIComponent(uuid)}/destroy`,
                    {},
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    m.destroyConfirm = false;
                    // 主槽被清理（扩展槽销毁不清主绑定）：同步刷新销毁入口的绑定显示
                    const removedKeys = (response.data.data || {}).removed_config_keys || [];
                    if (removedKeys.includes('xiangongyun.instance_uuid')) {
                        m.boundUuid = '';
                    }
                    this.showToast(this.t('xgy_destroy_done_toast', { uuid }), 'success');
                    this.loadConfigs();
                } else {
                    m.error = response.data.message || this.t('xgy_provision_error_generic');
                }
            } catch (error) {
                const detail = error?.response?.data?.detail;
                const msg = typeof detail === 'string' ? detail : (detail?.message || '');
                m.error = msg || this.t('xgy_destroy_failed');
            } finally {
                m.destroyLoading = false;
            }
        },

        // 进度三步条（部署提交 → 实例启动 → 服务就绪写配置）的高亮/完成态
        isXgyStepActive(step) {
            const m = this.xgyProvisionModal;
            if (m.phase === 'deploying') return step === 'deploy';
            if (m.phase === 'polling') {
                if (step === 'deploy') return false;
                if (step === 'boot') return m.statusText !== 'running';
                return m.statusText === 'running';
            }
            return false;
        },

        isXgyStepDone(step) {
            const m = this.xgyProvisionModal;
            if (m.phase === 'done') return true;
            if (m.phase === 'polling') {
                if (step === 'deploy') return true;
                if (step === 'boot') return m.statusText === 'running';
                return false;
            }
            return false;
        },

        // 批量保存所有已选服务商的配置
        async submitQuickConfig() {
            // 按 configKey 去重（同 baseName 的多个供应商会产出相同的共享键，后值覆盖）
            const configMap = new Map();

            this.quickConfigModal.selectedProviderIds.forEach(providerId => {
                const provider = PROVIDER_DEFINITIONS.find(p => p.id === providerId);
                if (!provider) return;

                const formData = this.quickConfigModal.providerFormData[providerId] || {};
                const origData = this.quickConfigModal.originalValues[providerId] || {};

                provider.fields.forEach(field => {
                    if (field.readOnly) return;
                    const configKey = provider.configKeyMap[field.id];
                    if (!configKey) return;
                    const currentValue = (formData[field.id] || '').trim();
                    const originalValue = (origData[field.id] || '').trim();
                    if (currentValue !== originalValue) {
                        configMap.set(configKey, currentValue);
                    }
                });
            });

            const configs = [...configMap.entries()].map(([key, value]) => ({ key, value }));

            if (configs.length === 0) {
                this.showToast(this.t('toast_config_unchanged'), 'success');
                this.closeQuickConfigModal();
                return;
            }

            if (!this.confirmRunninghubGlobalKeySave(configs)) return;

            this.quickConfigModal.loading = true;

            try {
                const response = await axios.put('/api/admin/config/batch',
                    { configs },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    const data = response.data.data;
                    const updatedCount = data.results.filter(r => r.status === 'updated').length;
                    const errors = data.errors || [];

                    if (errors.length > 0) {
                        this.showToast(this.t('toast_partial_update_failed') + `: ${errors.join(', ')}`, 'error');
                    } else if (updatedCount > 0) {
                        this.showToast(this.t('toast_success_updated', { count: updatedCount }), 'success');
                    } else {
                        this.showToast(this.t('toast_config_unchanged'), 'success');
                    }

                    this.closeQuickConfigModal();
                    this.loadConfigs();

                    // 显示使用手册引导弹窗；首管注册后可附带官方微信群（次要区块）
                    const pendingWx = sessionStorage.getItem('pending_wx_group_guide');
                    const showWxGroup = this.wxGroupGuideEnabled
                        && !!this.wxGroupQrDisplayUrl
                        && pendingWx === 'admin_after_config';
                    if (pendingWx === 'admin_after_config') {
                        sessionStorage.removeItem('pending_wx_group_guide');
                    }
                    this.guideModal.showWxGroup = showWxGroup;
                    this.guideModal.show = true;
                }
            } catch (error) {
                console.error('Submit quick config failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_save_failed');
                this.showToast(detail, 'error');
            } finally {
                this.quickConfigModal.loading = false;
            }
        },

        // 显示 jiekou 注册提示（保留兼容）
        showJiekouTip() {
            const confirmed = confirm(this.t('confirm_jiekou_tip'));
            if (confirmed) {
                window.open('https://jiekou.ai/user/register?invited_code=119T5V', '_blank');
            }
        },

        // ==================== 模型管理方法 ====================

        // 格式化上下文窗口大小
        formatContextWindow(tokens) {
            if (tokens >= 1000000) {
                return (tokens / 1000000).toFixed(1).replace(/\.0$/, '') + 'M';
            } else if (tokens >= 1000) {
                return (tokens / 1000).toFixed(0) + 'K';
            }
            return tokens.toString();
        },

        // 加载模型列表
        // ==================== 本地推理服务配置（模型管理页聚合） ====================
        async loadLocalInferenceConfig() {
            this.localInference.loading = true;
            const entries = [
                ['ollama', 'llm.ollama.enabled', 'enabled'],
                ['ollama', 'llm.ollama.base_url', 'base_url'],
                ['vllm', 'llm.vllm.enabled', 'enabled'],
                ['vllm', 'llm.vllm.base_url', 'base_url'],
            ];
            try {
                await Promise.allSettled(entries.map(async ([service, key, field]) => {
                    const response = await axios.get(`/api/admin/config/${key}`, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` },
                    });
                    if (response.data.code !== 0) return;
                    const raw = response.data.data.config_value;
                    if (field === 'enabled') {
                        this.localInference[service].enabled = raw === true || String(raw).toLowerCase() === 'true';
                    } else {
                        this.localInference[service].base_url = String(raw || this.localInference[service].base_url);
                    }
                }));
            } catch (error) {
                console.warn('加载本地推理服务配置失败（沿用默认值）:', error);
            } finally {
                this.localInference.loading = false;
            }
        },
        async saveLocalInferenceConfig() {
            this.localInference.saving = true;
            try {
                const li = this.localInference;
                const configs = [
                    { key: 'llm.ollama.enabled', value: li.ollama.enabled ? 'true' : 'false' },
                    { key: 'llm.ollama.base_url', value: li.ollama.base_url.trim() },
                    { key: 'llm.vllm.enabled', value: li.vllm.enabled ? 'true' : 'false' },
                    { key: 'llm.vllm.base_url', value: li.vllm.base_url.trim() },
                ];
                const response = await axios.put('/api/admin/config/batch',
                    { configs },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } },
                );
                if (response.data.code === 0) {
                    const errors = response.data.data.errors || [];
                    if (errors.length > 0) {
                        this.showToast(`${this.t('models_local_inference_save_failed')}: ${errors.join(', ')}`, 'error');
                    } else {
                        this.showToast(this.t('models_local_inference_saved'), 'success');
                    }
                }
            } catch (error) {
                console.error('Save local inference config failed:', error);
                this.showToast(this.t('models_local_inference_save_failed'), 'error');
            } finally {
                this.localInference.saving = false;
            }
        },

        async loadModelRecos() {
            this.modelRecos.loading = true;
            try {
                const response = await axios.get('/api/admin/model-recos', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.modelRecos.scenes = (response.data.data.scenes || []).map((s) => ({
                        ...s,
                        draft: {
                            value: this._recoSlotDraft(s.value),
                            quality: this._recoSlotDraft(s.quality),
                        },
                    }));
                }
            } catch (error) {
                console.error('加载推荐模型配置失败:', error);
                this.showToast(this.t('reco_load_failed'), 'error');
            } finally {
                this.modelRecos.loading = false;
            }
        },
        _recoSlotDraft(slot) {
            return {
                canonical: slot && slot.canonical || '',
                vendor: (slot && slot.preferred_vendors || [])[0] || '',
                reason: slot && slot.reason || '',
            };
        },
        _recoSlotPayload(draft) {
            return {
                canonical: (draft.canonical || '').trim(),
                preferred_vendors: draft.vendor ? [draft.vendor] : [],
                reason: (draft.reason || '').trim(),
            };
        },
        recoVendorOptions(scene, track) {
            // 供应商选项跟随所选模型联动，避免管理员手输出错
            const current = scene.draft[track].canonical;
            const hit = (scene.candidates || []).find(o => o.canonical === current);
            return (hit && hit.vendors) || [];
        },
        onRecoCanonicalChange(scene, track) {
            const opts = this.recoVendorOptions(scene, track);
            if (scene.draft[track].vendor && !opts.includes(scene.draft[track].vendor)) {
                scene.draft[track].vendor = '';
            }
        },
        recoSceneName(scene) {
            const key = 'reco_scene_' + String(scene).replace(/\./g, '_');
            const translated = this.t(key);
            return translated === key ? scene : translated;
        },
        recoOptions(scene, track) {
            // 当前生效值可能已下线（不在候选中），补一个选项避免下拉显示空白
            const options = [...(scene.candidates || [])];
            const current = scene.draft[track].canonical;
            if (current && !options.some(o => o.canonical === current)) {
                options.unshift({ canonical: current, label: `${current} (${this.t('reco_offline_option')})` });
            }
            return options;
        },
        async saveModelReco(scene) {
            const value = this._recoSlotPayload(scene.draft.value);
            const quality = this._recoSlotPayload(scene.draft.quality);
            if (!value.canonical || !quality.canonical) {
                this.showToast(this.t('reco_canonical_required'), 'error');
                return;
            }
            this.modelRecos.saving = scene.scene;
            try {
                const response = await axios.put('/api/admin/model-recos',
                    { scene: scene.scene, value, quality },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } },
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('reco_saved'), 'success');
                    await this.loadModelRecos();
                } else {
                    this.showToast(response.data.message || this.t('reco_save_failed'), 'error');
                }
            } catch (error) {
                const detail = error.response && error.response.data && error.response.data.detail;
                this.showToast(detail || this.t('reco_save_failed'), 'error');
            } finally {
                this.modelRecos.saving = null;
            }
        },
        async resetModelReco(scene) {
            if (!confirm(this.t('reco_reset_confirm'))) return;
            this.modelRecos.saving = scene.scene;
            try {
                const response = await axios.put('/api/admin/model-recos',
                    { scene: scene.scene, reset: true },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } },
                );
                if (response.data.code === 0) {
                    this.showToast(this.t('reco_saved'), 'success');
                    await this.loadModelRecos();
                } else {
                    this.showToast(response.data.message || this.t('reco_save_failed'), 'error');
                }
            } catch (error) {
                const detail = error.response && error.response.data && error.response.data.detail;
                this.showToast(detail || this.t('reco_save_failed'), 'error');
            } finally {
                this.modelRecos.saving = null;
            }
        },

        async loadModels() {
            this.models.loading = true;
            try {
                const response = await axios.get('/api/admin/models', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.models.list = response.data.data;
                    this.refreshBillingAiLlmOptions();
                    // 刷新后若已展开，同步更新摘要；明细按需重新加载
                    const expandedIds = Object.keys(this.models.expanded).filter(id => this.models.expanded[id]);
                    for (const id of expandedIds) {
                        const model = this.models.list.find(m => String(m.id) === String(id));
                        if (model) {
                            await this.loadModelBilling(model, true);
                        }
                    }
                }
            } catch (error) {
                console.error('加载模型列表失败:', error);
                if (error.response?.status === 401 || error.response?.status === 403) {
                    this.handleAuthError(error.response.status);
                } else {
                    this.showToast(this.t('toast_load_models_failed'), 'error');
                }
            } finally {
                this.models.loading = false;
            }
        },

        // 格式化计费摘要
        formatBillingSummary(summary) {
            if (!summary || !summary.tier_count) {
                return this.t('models_billing_not_configured');
            }
            return this.t('models_billing_summary', {
                tiers: summary.tier_count,
                vendors: summary.vendor_count || 0
            });
        },

        // 展开/收起模型计费配置
        async toggleModelBilling(model) {
            const id = model.id;
            if (this.models.expanded[id]) {
                this.models.expanded[id] = false;
                return;
            }
            this.models.expanded[id] = true;
            await this.loadModelBilling(model);
        },

        // 加载模型计费明细
        async loadModelBilling(model, silent = false) {
            const id = model.id;
            this.models.billingLoading[id] = true;
            try {
                const response = await axios.get(`/api/admin/models/${id}/billing`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.models.billing[id] = response.data.data;
                    // 同步列表摘要
                    const tiers = (response.data.data.vendors || []).reduce(
                        (sum, v) => sum + (v.tiers ? v.tiers.length : 0), 0
                    );
                    const vendors = (response.data.data.vendors || []).length;
                    model.billing_summary = { tier_count: tiers, vendor_count: vendors };
                    // 根据已有档位智能预选目标计费模式
                    this.autoSelectBillingAiTargetMode(model);
                }
            } catch (error) {
                console.error('加载模型计费配置失败:', error);
                if (!silent) {
                    if (error.response?.status === 401 || error.response?.status === 403) {
                        this.handleAuthError(error.response.status);
                    } else {
                        this.showToast(this.t('toast_load_billing_failed'), 'error');
                    }
                }
            } finally {
                this.models.billingLoading[id] = false;
            }
        },

        // 加载供应商列表（缓存）
        async ensureVendorsLoaded() {
            if (this.models.vendors && this.models.vendors.length > 0) return;
            try {
                const response = await axios.get('/api/admin/vendors', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.models.vendors = response.data.data || [];
                }
            } catch (error) {
                console.error('加载供应商列表失败:', error);
                this.showToast(this.t('toast_load_vendors_failed'), 'error');
            }
        },

        formatYuan(v) {
            if (v == null || v === '' || isNaN(Number(v))) return '—';
            const n = Number(v);
            if (n >= 1) return n.toFixed(2);
            if (n >= 0.01) return n.toFixed(4);
            return n.toFixed(6);
        },

        // 计费时段 → 本地化标签
        periodLabel(period) {
            const p = (period || 'normal');
            if (p === 'peak') return this.t('models_billing_period_peak');
            if (p === 'off_peak') return this.t('models_billing_period_off_peak');
            return this.t('models_billing_period_normal');
        },

        // AI 改档输入框 placeholder：按目标计费模式动态切换
        billingAiPlaceholder() {
            return this.billingAi.targetMode === 'peak_valley'
                ? this.t('models_billing_ai_placeholder_peak')
                : this.t('models_billing_ai_placeholder_normal');
        },

        // 根据模型已有档位智能预选目标计费模式（有峰谷档→峰谷，否则→通用）
        autoSelectBillingAiTargetMode(model) {
            const billing = this.models.billing[model.id];
            if (!billing || !billing.vendors) {
                this.billingAi.targetMode = 'normal';
                return;
            }
            const hasPeakValley = billing.vendors.some(v =>
                (v.tiers || []).some(t => t.time_period === 'peak' || t.time_period === 'off_peak')
            );
            this.billingAi.targetMode = hasPeakValley ? 'peak_valley' : 'normal';
            // 默认选中第一个供应商（不再提供"全部供应商"，避免 filterVendorId 悬空）
            const stillValid = billing.vendors.some(v => v.vendor_id === this.billingAi.filterVendorId);
            if (!stillValid && billing.vendors[0]) {
                this.billingAi.filterVendorId = billing.vendors[0].vendor_id;
            }
        },

        // 打开档位弹窗（主填元/百万）
        async openBillingTierModal(model, vendor, tier = null) {
            await this.ensureVendorsLoaded();
            this.billingTierModal.show = true;
            this.billingTierModal.modelId = model.id;
            this.billingTierModal.modelName = model.model_name;
            this.billingTierModal.tierId = tier ? tier.id : null;
            this.billingTierModal.vendor_id = vendor ? vendor.vendor_id : null;
            if (tier) {
                if (!this.billingTierModal.vendor_id && this.models.billing[model.id]) {
                    for (const v of this.models.billing[model.id].vendors || []) {
                        if ((v.tiers || []).some(t => t.id === tier.id)) {
                            this.billingTierModal.vendor_id = v.vendor_id;
                            break;
                        }
                    }
                }
                this.billingTierModal.unlimited = tier.raw_token_threshold == null;
                this.billingTierModal.raw_token_threshold = tier.raw_token_threshold;
                this.billingTierModal.input_yuan_per_m = tier.input_yuan_per_m || tier.money?.input?.cost_yuan_per_m || 1;
                this.billingTierModal.out_yuan_per_m = tier.out_yuan_per_m || tier.money?.output?.cost_yuan_per_m || 2;
                this.billingTierModal.cache_yuan_per_m = tier.cache_yuan_per_m || tier.money?.cache?.cost_yuan_per_m || 0.2;
                this.billingTierModal.commission_percent = Math.round((tier.commission_rate || 0) * 100);
                this.billingTierModal.time_period = tier.time_period || 'normal';
            } else {
                this.billingTierModal.vendor_id = vendor ? vendor.vendor_id : null;
                this.billingTierModal.unlimited = true;
                this.billingTierModal.raw_token_threshold = null;
                this.billingTierModal.input_yuan_per_m = 1;
                this.billingTierModal.out_yuan_per_m = 2;
                this.billingTierModal.cache_yuan_per_m = 0.2;
                this.billingTierModal.commission_percent = 0;
                this.billingTierModal.time_period = 'normal';
            }
            this.billingTierModal.loading = false;
        },

        closeBillingTierModal() {
            this.billingTierModal.show = false;
            this.billingTierModal.loading = false;
            this.billingTierModal.tierId = null;
            this.billingTierModal.modelId = null;
        },

        async submitBillingTier() {
            const modal = this.billingTierModal;
            if (!modal.vendor_id) {
                this.showToast(this.t('toast_select_vendor'), 'error');
                return;
            }
            if (!modal.unlimited && (!modal.raw_token_threshold || modal.raw_token_threshold <= 0)) {
                this.showToast(this.t('toast_invalid_raw_threshold'), 'error');
                return;
            }
            for (const [key, labelKey] of [
                ['input_yuan_per_m', 'models_billing_col_input_price'],
                ['out_yuan_per_m', 'models_billing_col_output_price'],
                ['cache_yuan_per_m', 'models_billing_col_cache_price']
            ]) {
                if (!modal[key] || modal[key] <= 0) {
                    this.showToast(this.t('toast_invalid_price_field', { field: this.t(labelKey) }), 'error');
                    return;
                }
            }
            const commission_rate = Math.min(1, Math.max(0, (modal.commission_percent || 0) / 100));

            modal.loading = true;
            const modelId = modal.modelId;
            const tierId = modal.tierId;
            try {
                const raw = modal.unlimited ? null : modal.raw_token_threshold;
                const basePayload = {
                    input_yuan_per_m: modal.input_yuan_per_m,
                    out_yuan_per_m: modal.out_yuan_per_m,
                    cache_yuan_per_m: modal.cache_yuan_per_m,
                    commission_rate,
                    time_period: modal.time_period || 'normal',
                };
                if (tierId) {
                    const payload = {
                        ...basePayload,
                        clear_raw_token_threshold: !!modal.unlimited,
                    };
                    if (!modal.unlimited) payload.raw_token_threshold = raw;
                    const response = await axios.put(`/api/admin/vendor-models/${tierId}`, payload, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });
                    if (response.data.code === 0) {
                        this.showToast(this.t('toast_billing_tier_saved'), 'success');
                        this.closeBillingTierModal();
                        this.models.expanded[modelId] = true;
                        await this.loadModels();
                    }
                } else {
                    const payload = {
                        vendor_id: modal.vendor_id,
                        model_id: modelId,
                        raw_token_threshold: raw,
                        ...basePayload,
                    };
                    const response = await axios.post('/api/admin/vendor-models', payload, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });
                    if (response.data.code === 0) {
                        this.showToast(this.t('toast_billing_tier_created'), 'success');
                        this.closeBillingTierModal();
                        this.models.expanded[modelId] = true;
                        await this.loadModels();
                    }
                }
            } catch (error) {
                console.error('保存计费档位失败:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                this.billingTierModal.loading = false;
            }
        },

        async updateBillingTierYuan(model, tier, field, value) {
            const num = parseFloat(value);
            if (isNaN(num) || num <= 0) {
                this.showToast(this.t('toast_invalid_price'), 'error');
                await this.loadModelBilling(model);
                return;
            }
            if (this.models.updating === `tier-${tier.id}`) return;
            this.models.updating = `tier-${tier.id}`;
            try {
                const response = await axios.put(`/api/admin/vendor-models/${tier.id}`, { [field]: num }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    const d = response.data.data || {};
                    Object.assign(tier, {
                        input_token_threshold: d.input_token_threshold ?? tier.input_token_threshold,
                        out_token_threshold: d.out_token_threshold ?? tier.out_token_threshold,
                        cache_read_threshold: d.cache_read_threshold ?? tier.cache_read_threshold,
                        input_yuan_per_m: d.input_yuan_per_m ?? tier.input_yuan_per_m,
                        out_yuan_per_m: d.out_yuan_per_m ?? tier.out_yuan_per_m,
                        cache_yuan_per_m: d.cache_yuan_per_m ?? tier.cache_yuan_per_m,
                        money: d.money || tier.money,
                        commission_rate: d.commission_rate ?? tier.commission_rate,
                        time_period: d.time_period ?? tier.time_period,
                    });
                    this.showToast(this.t('toast_billing_tier_saved'), 'success');
                } else {
                    await this.loadModelBilling(model);
                }
            } catch (error) {
                console.error('更新单价失败:', error);
                this.showToast(error?.response?.data?.detail || this.t('error_update_failed'), 'error');
                await this.loadModelBilling(model);
            } finally {
                this.models.updating = null;
            }
        },

        async updateBillingTierCommission(model, tier, percentVal) {
            const p = parseFloat(percentVal);
            if (isNaN(p) || p < 0 || p > 100) {
                this.showToast(this.t('toast_invalid_commission'), 'error');
                await this.loadModelBilling(model);
                return;
            }
            if (this.models.updating === `tier-${tier.id}`) return;
            this.models.updating = `tier-${tier.id}`;
            try {
                const rate = p / 100;
                const response = await axios.put(`/api/admin/vendor-models/${tier.id}`, {
                    commission_rate: rate
                }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                if (response.data.code === 0) {
                    const d = response.data.data || {};
                    tier.commission_rate = d.commission_rate ?? rate;
                    tier.money = d.money || tier.money;
                    this.showToast(this.t('toast_billing_tier_saved'), 'success');
                } else {
                    await this.loadModelBilling(model);
                }
            } catch (error) {
                this.showToast(error?.response?.data?.detail || this.t('error_update_failed'), 'error');
                await this.loadModelBilling(model);
            } finally {
                this.models.updating = null;
            }
        },

        async deleteBillingTier(model, tier) {
            const range = tier.range_label || (tier.raw_token_threshold == null
                ? this.t('models_billing_unlimited')
                : String(tier.raw_token_threshold));
            if (!confirm(this.t('confirm_delete_billing_tier', { range }))) {
                return;
            }
            this.models.updating = `tier-${tier.id}`;
            try {
                const response = await axios.delete(`/api/admin/vendor-models/${tier.id}`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_billing_tier_deleted'), 'success');
                    await this.loadModelBilling(model);
                    await this.loadModels();
                }
            } catch (error) {
                console.error('删除计费档位失败:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                this.models.updating = null;
            }
        },

        /**
         * 还原代码默认计费档位。
         * @param {object} model
         * @param {object|null} vendor 传入则只还原该供应商
         */
        async resetBillingDefaults(model, vendor = null) {
            if (!model || !model.id) return;
            const billing = this.models.billing[model.id];
            const hasDefaults = billing && (
                billing.has_defaults
                || (billing.default_vendor_names && billing.default_vendor_names.length)
                || (vendor && (vendor.has_defaults
                    || (billing.default_vendor_names || []).includes(vendor.vendor_name)))
            );
            if (!hasDefaults && !vendor) {
                this.showToast(this.t('models_billing_reset_no_defaults'), 'error');
                return;
            }
            if (vendor) {
                if (!confirm(this.t('models_billing_reset_vendor_confirm', {
                    model: model.model_name,
                    vendor: vendor.vendor_name,
                }))) {
                    return;
                }
            } else if (!confirm(this.t('models_billing_reset_confirm', {
                model: model.model_name,
            }))) {
                return;
            }

            const updatingKey = vendor
                ? `reset-${model.id}-${vendor.vendor_id}`
                : `reset-${model.id}`;
            this.models.updating = updatingKey;
            try {
                const params = {};
                if (vendor && vendor.vendor_id != null) {
                    params.vendor_id = vendor.vendor_id;
                }
                const response = await axios.post(
                    `/api/admin/models/${model.id}/billing/reset-defaults`,
                    null,
                    {
                        headers: { 'Authorization': `Bearer ${this.authToken}` },
                        params,
                    }
                );
                if (response.data.code === 0) {
                    if (response.data.data && response.data.data.billing) {
                        this.models.billing[model.id] = response.data.data.billing;
                    } else {
                        await this.loadModelBilling(model);
                    }
                    await this.loadModels();
                    this.showToast(response.data.message || this.t('toast_billing_reset_ok'), 'success');
                } else {
                    this.showToast(response.data.message || this.t('toast_billing_reset_failed'), 'error');
                }
            } catch (error) {
                console.error('还原默认档位失败:', error);
                this.showToast(
                    error?.response?.data?.detail || this.t('toast_billing_reset_failed'),
                    'error'
                );
            } finally {
                this.models.updating = null;
            }
        },

        // 构建 AI 负责模型下拉：供应商 + 模型（默认 deepseek / deepseek-v4-pro）
        refreshBillingAiLlmOptions() {
            const opts = [];
            let defaultKey = '';
            for (const m of this.models.list || []) {
                if (!m.enabled) continue;
                const vendors = (m.vendors && m.vendors.length)
                    ? m.vendors
                    : [{ vendor_id: null, vendor_name: 'unknown' }];
                for (const v of vendors) {
                    if (v.vendor_id == null) continue;
                    const key = `${v.vendor_id}:${m.id}`;
                    const label = `${v.vendor_name} / ${m.model_name}`;
                    opts.push({
                        key,
                        label,
                        model_id: m.id,
                        model_name: m.model_name,
                        vendor_id: v.vendor_id,
                        vendor_name: v.vendor_name,
                    });
                    // 默认：deepseek 供应商 + deepseek-v4-pro
                    if (
                        m.model_name === 'deepseek-v4-pro'
                        && String(v.vendor_name || '').toLowerCase() === 'deepseek'
                    ) {
                        defaultKey = key;
                    }
                }
            }
            // 若无 deepseek 官方，回退任意 deepseek-v4-pro
            if (!defaultKey) {
                const pro = opts.find(o => o.model_name === 'deepseek-v4-pro');
                if (pro) defaultKey = pro.key;
            }
            this.billingAi.llmOptions = opts;
            // 若当前选中已失效（模型禁用/无供应商），重置
            const stillValid = opts.some(o => o.key === this.billingAi.llmKey);
            if (!this.billingAi.llmKey || !stillValid) {
                this.billingAi.llmKey = defaultKey || (opts[0] && opts[0].key) || '';
            }
        },

        async runBillingAiPropose(model) {
            const instruction = (this.billingAi.instruction || '').trim();
            if (!instruction) {
                this.showToast(this.t('toast_billing_ai_need_instruction'), 'error');
                return;
            }
            if (!this.billingAi.filterVendorId) {
                this.showToast(this.t('toast_billing_ai_need_vendor'), 'error');
                return;
            }
            this.refreshBillingAiLlmOptions();
            this.billingAi.loading = true;
            this.billingAi.targetModelId = model.id;
            try {
                const selected = (this.billingAi.llmOptions || []).find(o => o.key === this.billingAi.llmKey);
                if (!selected || !selected.model_id || !selected.vendor_id) {
                    this.showToast(this.t('toast_billing_ai_need_llm'), 'error');
                    return;
                }
                const payload = {
                    instruction,
                    // 被改价目标模型的供应商筛选（与 AI 引擎供应商无关）
                    vendor_id: this.billingAi.filterVendorId || null,
                    llm_model_id: selected.model_id,
                    llm_vendor_id: selected.vendor_id,
                    // 目标计费模式：决定 AI 生成「通用价格」还是「高峰低谷」档位
                    target_mode: this.billingAi.targetMode || 'normal',
                };
                const response = await axios.post(
                    `/api/admin/models/${model.id}/billing/ai-propose`,
                    payload,
                    { headers: { 'Authorization': `Bearer ${this.authToken}` }, timeout: 90000 }
                );
                if (response.data.code === 0) {
                    this.billingAi.proposal = response.data.data;
                    this.billingAi.confirmShow = true;
                } else {
                    this.showToast(response.data.message || this.t('error_update_failed'), 'error');
                }
            } catch (error) {
                console.error('AI propose failed:', error);
                this.showToast(error?.response?.data?.detail || this.t('toast_billing_ai_failed'), 'error');
            } finally {
                this.billingAi.loading = false;
            }
        },

        async applyBillingAiProposal() {
            const proposal = this.billingAi.proposal;
            if (!proposal || !proposal.ops || !proposal.ops.length) return;
            const hasDelete = proposal.ops.some(o => o.op === 'delete');
            if (hasDelete && !confirm(this.t('confirm_billing_ai_apply_delete'))) {
                return;
            }
            this.billingAi.applying = true;
            try {
                const response = await axios.post(
                    `/api/admin/models/${proposal.model_id}/billing/ai-apply`,
                    { ops: proposal.ops },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );
                if (response.data.code === 0) {
                    this.showToast(response.data.message || this.t('toast_billing_ai_applied'), 'success');
                    this.billingAi.confirmShow = false;
                    this.billingAi.proposal = null;
                    this.billingAi.instruction = '';
                    this.models.expanded[proposal.model_id] = true;
                    await this.loadModels();
                }
            } catch (error) {
                console.error('AI apply failed:', error);
                this.showToast(error?.response?.data?.detail || this.t('error_update_failed'), 'error');
            } finally {
                this.billingAi.applying = false;
            }
        },

        // 加载常量参考
        async loadConstants() {
            if (this.constants.groups.length > 0) return; // 已加载过，不重复请求
            this.constants.loading = true;
            try {
                const response = await axios.get('/api/admin/constants', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.constants.groups = response.data.data.groups || [];
                    this.constants.mappings = response.data.data.mappings || [];
                }
            } catch (error) {
                console.error('加载常量定义失败:', error);
                if (error.response?.status === 401 || error.response?.status === 403) {
                    this.handleAuthError(error.response.status);
                } else {
                    this.showToast(this.t('constants_load_failed'), 'error');
                }
            } finally {
                this.constants.loading = false;
            }
        },

        // 切换模型启用/禁用状态
        async toggleModelEnabled(model) {
            const newEnabled = model.enabled ? 0 : 1;
            try {
                const response = await axios.put(`/api/admin/models/${model.id}/enabled`,
                    { enabled: newEnabled },
                    { headers: { 'Authorization': `Bearer ${this.authToken}` } }
                );

                if (response.data.code === 0) {
                    model.enabled = newEnabled;
                    this.showToast(
                        newEnabled ? this.t('toast_model_enabled') : this.t('toast_model_disabled'),
                        'success'
                    );
                }
            } catch (error) {
                console.error('切换模型状态失败:', error);
                if (error.response?.status === 401 || error.response?.status === 403) {
                    this.handleAuthError(error.response.status);
                } else {
                    this.showToast(this.t('toast_model_toggle_failed'), 'error');
                }
            }
        },

        // ==================== 实现方管理方法 ====================

        // 加载实现方列表
        async loadImplementations() {
            this.implementations.loading = true;
            try {
                const response = await axios.get('/api/admin/implementation-configs', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    console.log('加载实现方数据:', response.data.data);
                    // 后端现在返回分组数据
                    this.implementations.groups = response.data.data;
                    // 读取重试总开关状态
                    this.implementations.retryGlobalEnabled = response.data.retry_global_enabled !== false;
                    console.log('更新后的 groups:', this.implementations.groups);

                    // 强制触发 Vue 响应式更新
                    this.$forceUpdate();
                }
            } catch (error) {
                console.error('Load implementations failed:', error);
                this.showToast(this.t('toast_load_impl_failed'), 'error');
            } finally {
                this.implementations.loading = false;
            }
        },

        // 切换供应商自动切换总开关
        async toggleRetryGlobal() {
            // 商业版特权：社区版或许可证未激活均锁定
            if (!this.vendorAutoSwitchAvailable) {
                this.showToast(this.t('toast_community_feature_locked'), 'warning');
                this.implementations.retryGlobalEnabled = false;
                return;
            }

            try {
                const response = await axios.put('/api/admin/retry-global-enabled', {
                    enabled: this.implementations.retryGlobalEnabled
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.showToast(response.data.message, 'success');
                } else {
                    this.showToast(response.data.detail || this.t('toast_save_failed'), 'error');
                    this.implementations.retryGlobalEnabled = !this.implementations.retryGlobalEnabled;
                }
            } catch (error) {
                console.error('Toggle retry global failed:', error);
                if (error.response && error.response.status === 403) {
                    this.showToast(error.response.data.detail || this.t('toast_community_feature_locked'), 'warning');
                    this.implementations.retryGlobalEnabled = false;
                } else {
                    this.showToast(this.t('toast_save_failed'), 'error');
                    this.implementations.retryGlobalEnabled = !this.implementations.retryGlobalEnabled;
                }
            }
        },

        // 搜索实现方
        searchImplementations() {
            // 前端过滤，无需重新加载
        },

        // ==================== 排序管理方法 ====================

        async reloadImplementationsPreservingScroll() {
            const scrollX = window.scrollX;
            const scrollY = window.scrollY;
            await this.loadImplementations();
            await this.$nextTick();
            window.scrollTo(scrollX, scrollY);
        },

        // 更新单个实现方的排序值
        async updateSortOrder(implementation, newSortOrder, group) {
            const sortOrder = parseInt(newSortOrder);
            if (isNaN(sortOrder) || sortOrder < 0) {
                this.showToast(this.t('toast_invalid_sort_value'), 'error');
                // 恢复原值
                await this.reloadImplementationsPreservingScroll();
                return;
            }

            this.implementations.updating = implementation.name;

            try {
                const response = await axios.post('/api/admin/implementation-configs/sort-order', {
                    updates: [{
                        implementation_name: implementation.name,
                        driver_key: group.driver_key,
                        sort_order: sortOrder
                    }]
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    // 更新本地数据
                    implementation.sort_order = sortOrder;
                    // 重新加载以获取排序后的数据
                    await this.reloadImplementationsPreservingScroll();
                    this.showToast(this.t('toast_sort_updated'), 'success');
                } else {
                    this.showToast(response.data.message || this.t('error_update_failed'), 'error');
                    await this.reloadImplementationsPreservingScroll();
                }
            } catch (error) {
                console.error('Update sort order failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
                await this.reloadImplementationsPreservingScroll();
            } finally {
                this.implementations.updating = null;
            }
        },

        startImplementationDrag(event, implementation, group) {
            if (this.implementations.dragSort.saving) {
                event.preventDefault();
                return;
            }
            const dragSort = this.implementations.dragSort;
            dragSort.driverKey = group.driver_key;
            dragSort.implementationName = implementation.name;
            dragSort.targetName = '';
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', implementation.name);
        },

        dragOverImplementation(event, implementation, group) {
            const dragSort = this.implementations.dragSort;
            if (dragSort.saving
                || dragSort.driverKey !== group.driver_key
                || dragSort.implementationName === implementation.name) {
                return;
            }
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            dragSort.targetName = implementation.name;
        },

        endImplementationDrag() {
            const dragSort = this.implementations.dragSort;
            dragSort.driverKey = '';
            dragSort.implementationName = '';
            dragSort.targetName = '';
        },

        async dropImplementation(event, target, group) {
            const dragSort = this.implementations.dragSort;
            const draggedName = dragSort.implementationName;
            if (dragSort.saving || dragSort.driverKey !== group.driver_key || !draggedName) {
                return;
            }
            event.preventDefault();
            if (draggedName === target.name) {
                this.endImplementationDrag();
                return;
            }

            // 搜索过滤时模板里的 group 是 filteredImplementationGroups 产出的子集副本，
            // 必须回到完整分组上移动并重编号，否则被过滤的行排序值不变，会与可见行的 0..k-1 撞值
            const sourceGroup = this.implementations.groups.find(item => item.driver_key === group.driver_key);
            if (!sourceGroup) {
                this.endImplementationDrag();
                return;
            }

            const items = sourceGroup.implementations;
            const fromIndex = items.findIndex(item => item.name === draggedName);
            const targetIndex = items.findIndex(item => item.name === target.name);
            if (fromIndex < 0 || targetIndex < 0) {
                this.endImplementationDrag();
                return;
            }

            const [dragged] = items.splice(fromIndex, 1);
            items.splice(targetIndex, 0, dragged);
            const updates = items.map((item, index) => {
                item.sort_order = index;
                return {
                    implementation_name: item.name,
                    driver_key: group.driver_key,
                    sort_order: index
                };
            });

            dragSort.saving = true;
            this.endImplementationDrag();
            try {
                const response = await axios.post('/api/admin/implementation-configs/sort-order', {
                    updates
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code !== 0) {
                    throw new Error(response.data.message || this.t('error_update_failed'));
                }
                await this.reloadImplementationsPreservingScroll();
                this.showToast(this.t('toast_sort_updated'), 'success');
            } catch (error) {
                console.error('Drag sort implementations failed:', error);
                await this.reloadImplementationsPreservingScroll();
                const detail = error?.response?.data?.detail || error?.message || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                dragSort.saving = false;
            }
        },

        // 格式化 DriverKey 显示
        formatDriverKey(driverKey) {
            const keyMap = {
                'sora2_text_to_video': 'Sora2 文生视频',
                'sora2_image_to_video': 'Sora2 图生视频',
                'kling_image_to_video': 'Kling 图生视频',
                'gemini_image_edit': 'Gemini 图片编辑 (标准版)',
                'gemini_image_edit_pro': 'Gemini 图片编辑 (Pro版)',
                'gemini_3_1_flash_image_edit': 'Gemini 3.1 Flash 图片编辑',
                'nano_banana_2_1_image_edit': 'Nano Banana 2.1 图片编辑',
                'nano_banana_3_image_edit': 'Nano Banana 3 图片编辑',
                'veo3_image_to_video': 'VEO3 图生视频',
                'ltx2_image_to_video': 'LTX2 图生视频',
                'ltx2_3_image_to_video': 'LTX2.3 图生视频',
                'wan22_image_to_video': 'Wan22 图生视频',
                'digital_human': '数字人',
                'digital_human_ltx2_3_voice': '数字人 LTX2.3 With Voice',
                'digital_human_minimax_h3': '数字人 MiniMax H3',
                'vidu_image_to_video': 'Vidu 图生视频',
                'vidu_q2_image_to_video': 'Vidu Q2 图生视频',
                'seedream_text_to_image': 'Seedream 文生图',
                'gpt_image_2': 'GPT Image 2',
                'seedance_1_5_pro_image_to_video': 'Seedance 1.5 Pro 图生视频',
                'seedance_2_0_fast_image_to_video': 'Seedance 2.0 Fast 图生视频',
                'seedance_2_0_image_to_video': 'Seedance 2.0 图生视频',
                'seedance_2_0_mini_image_to_video': 'Seedance 2.0 Mini 图生视频',
                'grok_image_to_video': 'Grok 图生视频',
                'happy_horse_image_to_video': 'Happy Horse 图生视频',
                'happy_horse_reference_to_video': 'Happy Horse 参考生视频',
                'happywan_image_to_video': 'HappyWan 图生视频',
                'happywan_reference_to_video': 'HappyWan 参考生视频',
                'happywan_text_to_video': 'HappyWan 文生视频',
                'happywan_prime_image_to_video': 'HappyWan Prime 图生视频',
                'happywan_prime_reference_to_video': 'HappyWan Prime 参考生视频',
                'happywan_prime_text_to_video': 'HappyWan Prime 文生视频',
                'qwen_multi_angle_image_edit': 'Qwen 多角度图片编辑',
                'qwen_2_1_image': 'qwenimage2.1',
                'moss_image': 'moss 文生图'
            };
            return keyMap[driverKey] || driverKey;
        },

        // 判断是否为默认使用的实现方（排序最靠前的已启用实现方）
        isDefaultImplementation(implementation, group) {
            // 过滤出该组中所有已启用的实现方
            const enabledImplementations = group.implementations.filter(impl => impl.enabled);
            if (enabledImplementations.length === 0) {
                return false;
            }
            // 按 sort_order 排序，找到排序最靠前的
            enabledImplementations.sort((a, b) => {
                const orderA = a.sort_order ?? 999999;
                const orderB = b.sort_order ?? 999999;
                return orderA - orderB;
            });
            // 判断当前实现方是否是排序最靠前的
            return enabledImplementations[0].name === implementation.name;
        },

        // 打开实现方编辑弹窗
        openImplEditModal(impl, group) {
            this.implEditModal.implementation = impl;
            this.implEditModal.driver_key = group.driver_key;
            this.implEditModal.enabled = impl.enabled;
            this.implEditModal.sort_order = impl.sort_order || 0;
            this.implEditModal.show = true;
        },

        // 关闭实现方编辑弹窗
        closeImplEditModal() {
            this.implEditModal.show = false;
            this.implEditModal.implementation = null;
            this.implEditModal.driver_key = '';
            this.implEditModal.enabled = true;
            this.implEditModal.sort_order = 0;
        },

        // 提交实现方配置编辑
        async submitImplEdit() {
            this.implEditModal.loading = true;
            try {
                const response = await axios.put('/api/admin/implementation-config', {
                    implementation_name: this.implEditModal.implementation.name,
                    driver_key: this.implEditModal.driver_key,
                    enabled: this.implEditModal.enabled,
                    sort_order: this.implEditModal.sort_order
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.showToast(this.t('toast_config_updated'), 'success');
                    this.closeImplEditModal();
                    this.loadImplementations();
                }
            } catch (error) {
                console.error('Update implementation failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                this.implEditModal.loading = false;
            }
        },

        // 快速切换实现方启用状态
        async toggleImplementation(impl, group) {
            const actionKey = impl.enabled ? 'btn_disable' : 'btn_enable';
            const newEnabled = !impl.enabled;

            try {
                const response = await axios.put('/api/admin/implementation-config', {
                    implementation_name: impl.name,
                    driver_key: group.driver_key,
                    enabled: newEnabled
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    impl.enabled = newEnabled;
                    this.showToast(this.t('toast_impl_toggled', { action: this.t(actionKey) }), 'success');
                } else {
                    this.showToast(response.data.message || this.t('toast_impl_action_failed'), 'error');
                }
            } catch (error) {
                console.error('Toggle implementation failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_operation_failed');
                this.showToast(detail, 'error');
            }
        },

        // 打开算力配置弹窗
        openImplPowerModal(impl) {
            this.implPowerModal.implementation = impl;
            
            // 获取当前有效的算力值（优先数据库配置，其次默认值）
            let currentPower = 0;
            
            // 如果有 duration_powers，使用第一个时长的算力值
            if (impl.duration_powers && impl.duration_powers.length > 0) {
                const firstDuration = impl.duration_powers[0];
                if (firstDuration.computing_power !== null && firstDuration.computing_power !== undefined) {
                    currentPower = firstDuration.computing_power;
                }
            } else {
                // 否则使用 default_computing_power
                let defaultPower = impl.default_computing_power;
                if (typeof defaultPower === 'object' && defaultPower !== null) {
                    currentPower = Object.values(defaultPower)[0] || 0;
                } else {
                    currentPower = defaultPower || 0;
                }
            }
            
            this.implPowerModal.computing_power = currentPower;
            // 从后端返回的数据中获取支持的时长列表
            this.implPowerModal.durationOptions = impl.supported_durations || [];
            this.implPowerModal.duration = null;
            this.implPowerModal.show = true;
        },

        // 关闭算力配置弹窗
        closeImplPowerModal() {
            this.implPowerModal.show = false;
            this.implPowerModal.implementation = null;
            this.implPowerModal.computing_power = 0;
            this.implPowerModal.duration = null;
            this.implPowerModal.durationOptions = [];
        },

        // 提交算力配置
        async submitImplPower() {
            if (this.implPowerModal.computing_power < 0) {
                this.showToast(this.t('toast_power_cannot_be_negative'), 'error');
                return;
            }

            this.implPowerModal.loading = true;
            try {
                const payload = {
                    implementation_name: this.implPowerModal.implementation.name,
                    computing_power: this.implPowerModal.computing_power
                };

                if (this.implPowerModal.duration) {
                    payload.duration = this.implPowerModal.duration;
                }

                const response = await axios.post('/api/admin/implementation-power', payload, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    this.showToast(this.t('toast_power_saved'), 'success');
                    this.closeImplPowerModal();
                    this.loadImplementations();
                }
            } catch (error) {
                console.error('Update power failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
            } finally {
                this.implPowerModal.loading = false;
            }
        },

        // 内联更新时长算力配置
        async updateDurationPower(implementation, duration, value, group) {
            const computingPower = parseInt(value);
            if (isNaN(computingPower) || computingPower < 0) {
                this.showToast(this.t('toast_invalid_power_value'), 'error');
                // 恢复原值
                this.loadImplementations();
                return;
            }

            const updateKey = `${implementation.name}-${duration}`;
            this.implementations.updating = updateKey;

            try {
                const payload = {
                    implementation_name: implementation.name,
                    driver_key: group.driver_key,
                    computing_power: computingPower,
                    duration: duration
                };

                const response = await axios.post('/api/admin/implementation-power', payload, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    // 更新本地数据
                    const dp = implementation.duration_powers.find(d => d.duration === duration);
                    if (dp) {
                        dp.computing_power = computingPower;
                    }
                    this.showToast(this.t('toast_duration_power_updated', { duration: duration, power: computingPower }), 'success');
                } else {
                    // 更新失败，恢复原值
                    this.showToast(response.data.message || this.t('error_update_failed'), 'error');
                    this.loadImplementations();
                }
            } catch (error) {
                console.error('Update duration power failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
                // 出错时恢复原值
                this.loadImplementations();
            } finally {
                this.implementations.updating = null;
            }
        },

        sortedResolutionOptions(options) {
            return [...(options || [])].sort((left, right) => {
                const rank = (value) => {
                    const compact = String(value || '').replace(/\s+/g, '');
                    if (/^\d+[Kk]$/.test(compact)) return [0, parseInt(compact, 10)];
                    if (/^\d+[Pp]$/.test(compact)) return [1, parseInt(compact, 10)];
                    return [2, compact.toLowerCase()];
                };
                const leftRank = rank(left);
                const rightRank = rank(right);
                if (leftRank[0] !== rightRank[0]) return leftRank[0] - rightRank[0];
                if (leftRank[1] < rightRank[1]) return -1;
                if (leftRank[1] > rightRank[1]) return 1;
                return 0;
            });
        },

        async updateResolutionMultiplier(implementation, size, group) {
            if (!implementation.resolution_multipliers) implementation.resolution_multipliers = {};
            const raw = implementation.resolution_multipliers[size];
            const multiplier = parseFloat(raw);
            if (isNaN(multiplier) || multiplier <= 0 || multiplier > 100) {
                this.showToast(this.t('toast_invalid_multiplier_value'), 'error');
                this.loadImplementations();
                return;
            }
            implementation.resolution_multipliers[size] = multiplier;
            this.implementations.updating = `${implementation.name}-res`;
            try {
                const values = {};
                (implementation.resolution_options || []).forEach((key) => {
                    const current = parseFloat(implementation.resolution_multipliers[key]);
                    values[key] = isNaN(current) ? 1 : current;
                });
                const response = await axios.post('/api/admin/implementation-power-modifiers', {
                    implementation_name: implementation.name,
                    driver_key: group.driver_key,
                    attribute: 'resolution',
                    values,
                    default: 1,
                }, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                });
                if (response.data.code === 0) {
                    this.showToast(this.t('toast_multiplier_updated', { size, value: multiplier }), 'success');
                } else {
                    this.showToast(response.data.message || this.t('error_update_failed'), 'error');
                    this.loadImplementations();
                }
            } catch (error) {
                console.error('Update resolution multiplier failed:', error);
                this.showToast(error?.response?.data?.detail || this.t('error_update_failed'), 'error');
                this.loadImplementations();
            } finally {
                this.implementations.updating = null;
            }
        },

        async resetResolutionMultipliers(implementation, group) {
            if (!confirm(this.t('confirm_restore_multipliers', { name: implementation.display_name }))) {
                return;
            }
            this.implementations.updating = `${implementation.name}-res`;
            try {
                await axios.delete('/api/admin/implementation-power-modifiers', {
                    data: {
                        implementation_name: implementation.name,
                        driver_key: group.driver_key,
                        attribute: 'resolution',
                    },
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                });
                implementation.resolution_multipliers = {
                    ...(implementation.default_resolution_multipliers || {}),
                };
                this.showToast(this.t('toast_multiplier_restored'), 'success');
            } catch (error) {
                console.error('Reset resolution multipliers failed:', error);
                this.showToast(error?.response?.data?.detail || this.t('error_restore_failed'), 'error');
            } finally {
                this.implementations.updating = null;
            }
        },

        // 更新默认算力配置（固定算力，不按时长区分）
        async updateDefaultPower(implementation, value, group) {
            const computingPower = parseInt(value);
            if (isNaN(computingPower) || computingPower < 0) {
                this.showToast(this.t('toast_invalid_power_value'), 'error');
                // 恢复原值
                this.loadImplementations();
                return;
            }

            this.implementations.updating = implementation.name;

            try {
                const payload = {
                    implementation_name: implementation.name,
                    driver_key: group.driver_key,
                    computing_power: computingPower
                    // 不传 duration，表示固定算力
                };

                const response = await axios.post('/api/admin/implementation-power', payload, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });

                if (response.data.code === 0) {
                    // 更新本地数据
                    implementation.current_default_power = computingPower;
                    this.showToast(this.t('toast_default_power_updated', { power: computingPower }), 'success');
                } else {
                    // 更新失败，恢复原值
                    this.showToast(response.data.message || this.t('error_update_failed'), 'error');
                    this.loadImplementations();
                }
            } catch (error) {
                console.error('Update default power failed:', error);
                const detail = error?.response?.data?.detail || this.t('error_update_failed');
                this.showToast(detail, 'error');
                // 出错时恢复原值
                this.loadImplementations();
            } finally {
                this.implementations.updating = null;
            }
        },

        // 恢复算力到代码默认值
        async resetToDefaultPower(implementation, duration, group) {
            // 获取默认算力值
            let defaultPower = 0;

            if (duration === null) {
                // 恢复默认算力（固定算力）
                defaultPower = implementation.default_computing_power;
                if (typeof defaultPower === 'object' && defaultPower !== null) {
                    defaultPower = Object.values(defaultPower)[0] || 0;
                } else {
                    defaultPower = defaultPower || 0;
                }

                // 确认操作
                if (!confirm(this.t('confirm_restore_power', { name: implementation.display_name, power: defaultPower }))) {
                    return;
                }

                this.implementations.updating = implementation.name;

                try {
                    // 先删除数据库配置
                    await axios.delete('/api/admin/implementation-power', {
                        data: {
                            implementation_name: implementation.name,
                            driver_key: group.driver_key,
                            duration: null
                        },
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });

                    // 更新本地显示
                    implementation.current_default_power = defaultPower;
                    this.showToast(this.t('toast_restored_default_power', { power: defaultPower }), 'success');

                } catch (error) {
                    console.error('Reset default power failed:', error);
                    const detail = error?.response?.data?.detail || this.t('error_restore_failed');
                    this.showToast(detail, 'error');
                } finally {
                    this.implementations.updating = null;
                }

            } else {
                // 恢复特定时长的算力
                if (implementation.default_duration_powers && implementation.default_duration_powers[duration] !== undefined) {
                    defaultPower = implementation.default_duration_powers[duration];
                } else {
                    defaultPower = implementation.default_computing_power;
                    if (typeof defaultPower === 'object' && defaultPower !== null) {
                        defaultPower = Object.values(defaultPower)[0] || 0;
                    } else {
                        defaultPower = defaultPower || 0;
                    }
                }

                // 确认操作
                if (!confirm(this.t('confirm_restore_duration_power', { name: implementation.display_name, duration: duration, power: defaultPower }))) {
                    return;
                }

                const updateKey = `${implementation.name}-${duration}`;
                this.implementations.updating = updateKey;

                try {
                    // 先删除数据库配置
                    await axios.delete('/api/admin/implementation-power', {
                        data: {
                            implementation_name: implementation.name,
                            driver_key: group.driver_key,
                            duration: duration
                        },
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });

                    // 更新本地显示
                    const dp = implementation.duration_powers.find(d => d.duration === duration);
                    if (dp) {
                        dp.computing_power = defaultPower;
                    }
                    this.showToast(this.t('toast_duration_power_restored', { duration: duration, power: defaultPower }), 'success');

                } catch (error) {
                    console.error('Reset duration power failed:', error);
                    const detail = error?.response?.data?.detail || this.t('error_restore_failed');
                    this.showToast(detail, 'error');
                } finally {
                    this.implementations.updating = null;
                }
            }
        },

        // 格式化算力显示
        formatComputingPower(power) {
            if (power === null || power === undefined || power === '') return '-';
            if (typeof power === 'object') {
                const values = Object.values(power);
                if (values.length === 0) return '-';
                if (values.length === 1) return values[0];
                return values.join(' / ');
            }
            return power;
        },

        // ============ 通知中心 ============

        async pollNotifications() {
            try {
                const response = await axios.get('/api/notifications/poll');
                if (response.data.code === 0) {
                    const data = response.data.data;
                    this.versionUpdate = data.version_update || null;
                    this.notifications = data.notifications || [];
                    this.missingBinaries = data.missing_binaries || [];
                    this.unreadCount = data.unread_count || 0;
                }
            } catch (error) {
                console.error('Poll notifications failed:', error);
            }
        },

        async markNotificationRead(id) {
            try {
                const n = this.notifications.find(n => n.id === id);
                if (!n || n.is_read) return;
                const response = await axios.post(`/api/notifications/${id}/read`);
                if (response.data.code === 0) {
                    n.is_read = true;
                    this.unreadCount = Math.max(0, this.unreadCount - 1);
                }
            } catch (error) {
                console.error('Mark read failed:', error);
            }
        },

        async markAllNotificationsRead() {
            try {
                const response = await axios.post('/api/notifications/read-all');
                if (response.data.code === 0) {
                    this.notifications.forEach(n => n.is_read = true);
                    this.unreadCount = 0;
                }
            } catch (error) {
                console.error('Mark all read failed:', error);
            }
        },

        // ==================== 公告管理（本站公告） ====================

        // 加载公告列表
        async loadAnnouncements(page = 1) {
            this.announcements.loading = true;
            this.announcements.page = page;
            try {
                const response = await axios.get('/api/admin/announcements/list', {
                    headers: { 'Authorization': `Bearer ${this.authToken}` },
                    params: {
                        page: this.announcements.page,
                        page_size: this.announcements.pageSize
                    }
                });
                if (response.data.code === 0) {
                    const data = response.data.data || {};
                    this.announcements.list = data.items || [];
                    this.announcements.total = data.total || 0;
                } else {
                    this.showToast(response.data.message || this.t('ann_load_failed'), 'error');
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('ann_load_failed'), 'error');
            } finally {
                this.announcements.loading = false;
            }
        },

        annGoToPage(page) {
            if (page < 1 || page > this.annTotalPages) return;
            this.loadAnnouncements(page);
        },

        // 重置弹窗表单
        resetAnnouncementForm() {
            this.announcementForm.title = '';
            this.announcementForm.content = '';
            this.announcementForm.level = 'info';
            this.announcementForm.link_url = '';
            this.announcementForm.link_text = '';
            this.announcementForm.images = [];
            this.announcementForm.publish_at = '';
            this.announcementForm.expire_at = '';
        },

        openAnnouncementCreateModal() {
            this.announcementModal.isEdit = false;
            this.announcementModal.editId = null;
            this.resetAnnouncementForm();
            this.announcementModal.show = true;
        },

        openAnnouncementEditModal(item) {
            this.announcementModal.isEdit = true;
            this.announcementModal.editId = item.id;
            this.announcementForm.title = item.title || '';
            this.announcementForm.content = item.content || '';
            this.announcementForm.level = item.level || 'info';
            this.announcementForm.popup = !!item.popup;
            this.announcementForm.link_url = item.link_url || '';
            this.announcementForm.link_text = item.link_text || '';
            this.announcementForm.images = Array.isArray(item.images) ? [...item.images] : [];
            // datetime-local 输入框需要 'YYYY-MM-DDTHH:MM' 格式
            this.announcementForm.publish_at = this.toDatetimeLocalValue(item.publish_at);
            this.announcementForm.expire_at = this.toDatetimeLocalValue(item.expire_at);
            this.announcementModal.show = true;
        },

        toDatetimeLocalValue(value) {
            if (!value) return '';
            return String(value).replace(' ', 'T').slice(0, 16);
        },

        closeAnnouncementModal() {
            this.announcementModal.show = false;
        },

        // 提交公告（action: draft=保存草稿 / published=保存并发布 / save=编辑保存）
        async submitAnnouncement(action) {
            const form = this.announcementForm;
            if (!form.title.trim()) {
                this.showToast(this.t('ann_title_required'), 'error');
                return;
            }
            this.announcementModal.loading = true;
            try {
                const payload = {
                    title: form.title.trim(),
                    content: form.content,
                    level: form.level,
                    popup: !!form.popup,
                    link_url: form.link_url.trim() || null,
                    link_text: form.link_text.trim() || null,
                    images: form.images,
                    publish_at: form.publish_at || null,
                    expire_at: form.expire_at || null
                };
                let response;
                if (this.announcementModal.isEdit) {
                    response = await axios.put(`/api/admin/announcements/${this.announcementModal.editId}`, payload, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });
                } else {
                    payload.status = action;
                    response = await axios.post('/api/admin/announcements', payload, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });
                }
                if (response.data.code === 0) {
                    this.showToast(this.t('ann_toast_saved'), 'success');
                    this.closeAnnouncementModal();
                    this.loadAnnouncements(this.announcementModal.isEdit ? this.announcements.page : 1);
                } else {
                    this.showToast(response.data.message || this.t('ann_toast_save_failed'), 'error');
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('ann_toast_save_failed'), 'error');
            } finally {
                this.announcementModal.loading = false;
            }
        },

        // 上传公告图片（多选，逐张上传）
        async uploadAnnouncementImages(event) {
            const files = Array.from(event.target.files || []);
            event.target.value = '';
            if (files.length === 0) return;
            const remaining = 9 - this.announcementForm.images.length;
            if (files.length > remaining) {
                this.showToast(this.t('ann_images_max'), 'error');
                return;
            }
            this.announcementModal.uploading = true;
            try {
                for (const file of files) {
                    const formData = new FormData();
                    formData.append('file', file);
                    const response = await axios.post('/api/admin/announcements/upload-image', formData, {
                        headers: {
                            'Authorization': `Bearer ${this.authToken}`,
                            'Content-Type': 'multipart/form-data'
                        }
                    });
                    if (response.data.code === 0 && response.data.data?.url) {
                        this.announcementForm.images.push(response.data.data.url);
                    } else {
                        this.showToast(response.data.message || this.t('ann_upload_failed'), 'error');
                    }
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('ann_upload_failed'), 'error');
            } finally {
                this.announcementModal.uploading = false;
            }
        },

        removeAnnouncementImage(index) {
            this.announcementForm.images.splice(index, 1);
        },

        async publishAnnouncement(item) {
            await this.setAnnouncementStatus(item, 'publish');
        },

        async offlineAnnouncement(item) {
            await this.setAnnouncementStatus(item, 'offline');
        },

        async setAnnouncementStatus(item, action) {
            try {
                const response = await axios.post(`/api/admin/announcements/${item.id}/${action}`, {}, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.showToast(this.t(action === 'publish' ? 'ann_toast_published' : 'ann_toast_offlined'), 'success');
                    this.loadAnnouncements(this.announcements.page);
                } else {
                    this.showToast(response.data.message || this.t('ann_toast_save_failed'), 'error');
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('ann_toast_save_failed'), 'error');
            }
        },

        async deleteAnnouncement(item) {
            if (!window.confirm(this.t('ann_delete_confirm', { title: item.title }))) return;
            try {
                const response = await axios.delete(`/api/admin/announcements/${item.id}`, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    this.showToast(this.t('ann_toast_deleted'), 'success');
                    // 删除后当前页可能为空，回退一页
                    const maxPage = Math.max(1, Math.ceil((this.announcements.total - 1) / this.announcements.pageSize));
                    this.loadAnnouncements(Math.min(this.announcements.page, maxPage));
                } else {
                    this.showToast(response.data.message || this.t('ann_toast_save_failed'), 'error');
                }
            } catch (error) {
                this.showToast(error.response?.data?.detail || this.t('ann_toast_save_failed'), 'error');
            }
        },

        // ==================== 佣金管理 ====================

        // 加载提现单列表
        async loadCommissionWithdrawals() {
            this.commission.loading = true;
            try {
                let url = `/api/admin/commission/withdrawals?page=${this.commission.page}&page_size=${this.commission.pageSize}`;
                if (this.commission.statusFilter !== null) {
                    url += `&status=${this.commission.statusFilter}`;
                }
                const response = await axios.get(url, {
                    headers: { 'Authorization': `Bearer ${this.authToken}` }
                });
                if (response.data.code === 0) {
                    const data = response.data.data;
                    this.commission.list = data.withdrawals || [];
                    this.commission.total = data.total || 0;
                }
            } catch (error) {
                console.error('Load commission withdrawals failed:', error);
                this.showToast(this.t('toast_commission_load_failed'), 'error');
            } finally {
                this.commission.loading = false;
            }
        },

        // 切换状态筛选
        setCommissionStatusFilter(status) {
            this.commission.statusFilter = status;
            this.commission.page = 1;
            this.loadCommissionWithdrawals();
        },

        // 分页
        goToCommissionPage(page) {
            if (page < 1 || page > this.commissionTotalPages) return;
            this.commission.page = page;
            this.loadCommissionWithdrawals();
        },

        // 打开审核弹窗
        openCommissionReviewModal(item, action) {
            this.commissionReviewModal.show = true;
            this.commissionReviewModal.action = action;
            this.commissionReviewModal.withdrawNo = item.withdraw_no;
            this.commissionReviewModal.amount = item.amount;
            this.commissionReviewModal.method = item.method;
            this.commissionReviewModal.account = this.getCommissionAccount(item);
            this.commissionReviewModal.rejectReason = '';
            this.commissionReviewModal.loading = false;
        },

        // 提交审核
        async submitCommissionReview() {
            this.commissionReviewModal.loading = true;
            try {
                const action = this.commissionReviewModal.action;
                let url = `/api/admin/commission/withdraw/${this.commissionReviewModal.withdrawNo}/${action}`;
                let config = { headers: { 'Authorization': `Bearer ${this.authToken}` } };

                let response;
                if (action === 'approve') {
                    response = await axios.post(url, {}, config);
                } else {
                    // reject: 通过 query 参数传递驳回原因
                    const reason = this.commissionReviewModal.rejectReason || '';
                    response = await axios.post(url + (reason ? `?reject_reason=${encodeURIComponent(reason)}` : ''), {}, config);
                }

                if (response.data.code === 0) {
                    this.showToast(
                        action === 'approve' ? this.t('toast_commission_approve_success') : this.t('toast_commission_reject_success'),
                        'success'
                    );
                    this.commissionReviewModal.show = false;
                    this.loadCommissionWithdrawals();
                } else {
                    this.showToast(response.data.detail || this.t('toast_commission_action_failed'), 'error');
                }
            } catch (error) {
                console.error('Commission review failed:', error);
                this.showToast(error.response?.data?.detail || this.t('toast_commission_action_failed'), 'error');
            } finally {
                this.commissionReviewModal.loading = false;
            }
        },

        // 获取提现方式文本
        getCommissionMethodText(method) {
            if (method === 'alipay') return this.t('commission_method_alipay');
            if (method === 'bank') return this.t('commission_method_bank');
            return method || '-';
        },

        // 获取状态文本
        getCommissionStatusText(status) {
            if (status === 0) return this.t('commission_status_pending');
            if (status === 1) return this.t('commission_status_paid');
            if (status === 2) return this.t('commission_status_rejected');
            return '-';
        },

        // 获取收款账号展示
        getCommissionAccount(item) {
            if (item.method === 'alipay') {
                return item.alipay_account || this.t('commission_no_account');
            }
            if (item.method === 'bank') {
                const parts = [];
                if (item.bank_card_no) parts.push(item.bank_card_no);
                if (item.bank_account_name) parts.push(item.bank_account_name);
                if (item.bank_name) parts.push(item.bank_name);
                return parts.length > 0 ? parts.join(' / ') : this.t('commission_no_account');
            }
            return this.t('commission_no_account');
        }
    }
};

// 初始化Vue应用
Vue.createApp(AdminApp).mount('#app');
