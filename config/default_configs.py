"""
Default configurations for dynamic config system
默认可热更新配置定义
"""
from typing import List, Dict, Any

# 默认配置列表
# 每个配置包含：key, value_type, description, editable, is_sensitive
# 可选字段：quick_config - 标记是否为快速配置项（在快速配置弹窗中显示）
# 可选字段：user_module_grantable - 是否允许经发布审批后注入用户模块
#   （module_runtime/secret_resolver 自动生成密钥规范名映射，如 runninghub.api_key → RUNNINGHUB_API_KEY；
#    模块 manifest secret_names 只能取这些规范名，未标记的配置模块不可访问）
DEFAULT_CONFIGS: List[Dict[str, Any]] = [
    # ==================== 版本空间配置 ====================
    {
        'key': 'edition.shared_space',
        'value_type': 'bool',
        'description': '商业版是否使用共享空间模式（true=所有用户共享数据，false=按用户隔离）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 用户注册配置 ====================
    {
        'key': 'user_registration.require_admin_approval',
        'value_type': 'bool',
        'description': '用户注册后是否需要管理员审核才能登录',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'email.enabled',
        'value_type': 'bool',
        'description': '是否启用邮箱注册/登录功能（关闭后仅支持手机号）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'captcha.enabled',
        'value_type': 'bool',
        'description': '是否启用阿里云 CAPTCHA 2.0 人机验证（启用后发送邮箱验证码前需通过验证）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 任务队列配置 ====================
    {
        'key': 'task_queue.max_retry_count',
        'value_type': 'int',
        'description': '任务最大重试次数，超过后任务将被标记为失败',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'task_queue.submit_retry_count',
        'value_type': 'int',
        'description': (
            '提交任务时未送达供应商（DNS 解析失败/连接被拒/连接超时）的连续失败次数上限，'
            '达到即判定失败并按失败流程处理（企业版可切换备用供应商）。'
            '仅统计请求确定未发出的提交失败；已提交后等结果的重试不受此影响。'
            '热更新生效（约 30 秒内）。默认 3，合法范围 1-30'
        ),
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'task_queue.task_expire_days',
        'value_type': 'int',
        'description': '任务过期天数，创建后超过此天数的任务将被自动失败',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'task_queue.enable_expire_check',
        'value_type': 'bool',
        'description': '是否启用任务过期检查',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 故事板批量生图调度配置 ====================
    {
        'key': 'storyboard.batch_scheduler_job_limit',
        'value_type': 'int',
        'description': (
            '故事板批量生图调度器每轮推进的活跃批次上限（按创建时间取最老 N 个）。'
            '高峰期活跃批次超过该值时，新发起的批次会排队等待（界面表现为一直不出图），'
            '可适当调大缓解排队。热更新生效（约 30 秒内），无需重启服务。'
            '默认 10，合法范围 1-200'
        ),
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 下载队列健康检查 ====================
    {
        'key': 'download_queue_health.enabled',
        'value_type': 'bool',
        'description': '是否启用 download_queue 积压/零进展健康检查（默认开）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'download_queue_health.stale_minutes',
        'value_type': 'int',
        'description': '处理中行创建超过该分钟数仍未完成则告警（积压停滞，默认 30）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'download_queue_health.zero_progress_minutes',
        'value_type': 'int',
        'description': '存在待处理/处理中行但该分钟数内无成功完成则告警（零进展，默认 10）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'download_queue_health.alert_interval_minutes',
        'value_type': 'int',
        'description': 'DOWNLOAD_QUEUE_STALLED 告警最小间隔分钟数（默认 30）',
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== 上传配置 ====================
    {
        'key': 'upload.max_image_size_mb',
        'value_type': 'int',
        'description': '角色、场景、道具的参考图片最大大小限制（MB）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'upload.max_video_size_mb',
        'value_type': 'int',
        'description': 'Agent 对话模式上传视频最大大小限制（MB）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'upload.max_video_duration_seconds',
        'value_type': 'int',
        'description': 'Agent 对话模式上传视频/音频总时长平台级上限（秒），超时长的视频将被截断；前端实际生效值另与所选模型最大生成时长取小',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'upload.max_audio_size_mb',
        'value_type': 'int',
        'description': 'Agent 对话模式上传音频最大大小限制（MB）',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 前端配置 ====================
    {
        'key': 'frontend.debug_password',
        'value_type': 'string',
        'description': '前端 Debug 模式密码',
        'editable': True,
        'is_sensitive': True
    },
    
    # ==================== 工作流配置 ====================
    {
        'key': 'workflow.poll_status_interval',
        'value_type': 'int',
        'description': '工作流节点状态轮询间隔（秒），默认60秒',
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== 超时配置 ====================
    {
        'key': 'timeout.request_timeout',
        'value_type': 'int',
        'description': '单次 HTTP 请求超时（秒）。库存值大于等于 1000 仍按毫秒换算，例如 10000 等于 10 秒',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'timeout.sync_request_timeout',
        'value_type': 'int',
        'description': '同步请求超时时间（秒），用于火山引擎等同步接口',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'timeout.status_check_timeout',
        'value_type': 'int',
        'description': '状态检查超时时间（秒）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'timeout.status_check_interval',
        'value_type': 'int',
        'description': '状态检查间隔时间（秒）',
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== Agent 算力确认 ====================
    {
        'key': 'agent.power_confirm_threshold',
        'value_type': 'int',
        'description': 'Agent 生成操作自动确认软阈值（算力）。用户未自定义时，单次或本轮累计超过此值需用户确认',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'agent.power_confirm_hard_threshold',
        'value_type': 'int',
        'description': 'Agent 生成操作硬阈值（算力）。用户选择「本次对话不再询问」后，单次或累计超过此值仍须确认',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 测试模式配置 ====================
    {
        'key': 'test_mode.enabled',
        'value_type': 'bool',
        'description': '是否启用测试模式',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_videos.image_to_video',
        'value_type': 'string',
        'description': '图生视频的测试视频URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_videos.text_to_video',
        'value_type': 'string',
        'description': '文生视频的测试视频URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.image_edit',
        'value_type': 'string',
        'description': '图片编辑的测试图片URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.text_to_image',
        'value_type': 'string',
        'description': '文生图的测试图片URL',
        'editable': True,
        'is_sensitive': False
    },

    # ---- test_mode 行为开关 ----
    {
        'key': 'test_mode.inject_failure_rate',
        'value_type': 'int',
        'description': '失败注入概率(0-100)，0=不注入（Phase3 错误注入用）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.inject_failure_scenario',
        'value_type': 'string',
        'description': '失败注入场景，如 submit/poll/timeout（Phase3 错误注入用）',
        'editable': True,
        'is_sensitive': False
    },

    # ---- test_mode.mock_images 扩展 ----
    {
        'key': 'test_mode.mock_images.comfyui_text_to_image',
        'value_type': 'string',
        'description': 'ComfyUI 工具直调文生图预设URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.comfyui_image_edit',
        'value_type': 'string',
        'description': 'ComfyUI 工具直调图片编辑预设URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.grid_image',
        'value_type': 'string',
        'description': '四宫格整图预设URL(2x2真实图)',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.multi_angle_front',
        'value_type': 'string',
        'description': '多角度-正面图预设URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.multi_angle_side',
        'value_type': 'string',
        'description': '多角度-侧面图预设URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_images.multi_angle_back',
        'value_type': 'string',
        'description': '多角度-背面图预设URL',
        'editable': True,
        'is_sensitive': False
    },

    # ---- test_mode.mock_videos 扩展 ----
    {
        'key': 'test_mode.mock_videos.digital_human',
        'value_type': 'string',
        'description': '数字人预设视频URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_videos.face_mask',
        'value_type': 'string',
        'description': '人脸遮盖预设视频URL（必须本地真实mp4）',
        'editable': True,
        'is_sensitive': False
    },

    # ---- test_mode.mock_audio 扩展 ----
    {
        'key': 'test_mode.mock_audio.tts',
        'value_type': 'string',
        'description': 'Index TTS 预设音频URL',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'test_mode.mock_audio.character_audio',
        'value_type': 'string',
        'description': 'RunningHub 角色音频预设URL',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 图片配置 ====================
    {
        'key': 'image.enable_download',
        'value_type': 'bool',
        'description': '是否启用图片下载',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'image.max_retry_count',
        'value_type': 'int',
        'description': '图片生成失败后自动重试次数（ComfyUI返回FAILED时自动重新提交，0=不重试）',
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== RunningHub 配置 ====================
    {
        'key': 'runninghub.host',
        'value_type': 'string',
        'description': 'RunningHub 服务地址',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'runninghub.api_key',
        'value_type': 'string',
        'description': 'RunningHub API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'runninghub.max_concurrent_slots',
        'value_type': 'int',
        'description': 'RunningHub 最大并发槽位数量，该值根据runninghub账号的 并发数决定，可以查看 https://www.runninghub.cn/vip-rights/2 查看并发数，注意，必须支持api调用的套餐才能使用 26年3月 基础版为1 专业版为3 专业Plus版为5 Max 为20',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'runninghub.upstream_congest_retry_delay',
        'value_type': 'int',
        'description': 'RunningHub 上游并发超限(api queue limit reached / TASK_QUEUE_MAXED 等)时的自动重试延迟秒数，命中即不消耗用户重试次数、不退算力，仅延迟后重新排队提交。默认30秒。',
        'editable': True,
        'is_sensitive': False
    },

    {
        'key': 'pipeline.seedance_face_mask_enabled',
        'value_type': 'bool',
        'description': '是否启用 Seedance 2.0 / 2.0 Fast / 2.0 Mini / 2.5 图片和视频输入的人脸遮盖前置处理',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.h3_prompt_optimize_enabled',
        'value_type': 'bool',
        'description': '是否在 MiniMax H3 图生视频提交前按 I2VA/FL2VA 规范优化提示词',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.h3_prompt_optimize_model',
        'value_type': 'string',
        'description': 'H3 提示词优化使用的聊天模型名（默认 deepseek-v4-flash）。密钥未配置时依次回退：故事板对话模型 → 本项 → JIEKOU 在线模型 gemini-3.5-flash，全部未配置则回退原文',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.h3_prompt_optimize_vendor_id',
        'value_type': 'int',
        'description': 'H3 提示词优化使用的供应商 ID；0 或空则按模型名路由',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.kling_prompt_optimize_enabled',
        'value_type': 'bool',
        'description': '是否在可灵 4.5 Preview 文生/图生视频提交前，将原文转换为官方示例风格的镜头提示词；关闭或失败时使用确定性模板',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.kling_prompt_optimize_model',
        'value_type': 'string',
        'description': '可灵提示词优化使用的聊天模型名（默认 deepseek-v4-flash），支持故事板对话模型和 JIEKOU 在线模型回退',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'pipeline.kling_prompt_optimize_vendor_id',
        'value_type': 'int',
        'description': '可灵提示词优化使用的供应商 ID；0 或空则按模型名路由',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    
    # ==================== Duomi 配置 ====================
    {
        'key': 'duomi.token',
        'value_type': 'string',
        'description': '多米 API Token',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    
    # ==================== Vidu 配置 ====================
    {
        'key': 'vidu.token',
        'value_type': 'string',
        'description': 'Vidu API Token',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },

    # ==================== 可灵官方配置 ====================
    {
        'key': 'kling_official.api_key',
        'value_type': 'string',
        'description': '可灵官方开放平台 API Key（Kling 4.5 Preview）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'kling_official.base_url',
        'value_type': 'string',
        'description': '可灵官方 API 基础地址（默认 https://api-singapore.klingai.com；国内可配置 https://api-beijing.klingai.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 智剧通配置 ====================
    {
        'key': 'zjt.token',
        'value_type': 'string',
        'description': '智剧通 API Token',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },

    # ==================== 火山引擎配置 ====================
    {
        'key': 'volcengine.api_key',
        'value_type': 'string',
        'description': '火山引擎 API Key（Seedream 5.0 文生图）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'volcengine.human_asset_mode',
        'value_type': 'string',
        'description': '火山引擎真人素材处理模式：face_mask=本地人脸遮盖（默认） / asset_library=官方私域素材库透传（素材上传加白后以 asset:// 引用，需另配 access_key + secret_key）；非法值回落 face_mask',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'volcengine.access_key',
        'value_type': 'string',
        'description': '火山引擎 Access Key（私域素材库 Action 接口 AK/SK 签名鉴权用，与视频 api_key 独立，见控制台 API 访问密钥管理）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'volcengine.secret_key',
        'value_type': 'string',
        'description': '火山引擎 Secret Key（与 volcengine.access_key 配对使用，素材库签名鉴权用）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'volcengine.asset_base_url',
        'value_type': 'string',
        'description': '火山引擎私域素材库 Action 接口地址（asset_library 模式使用；缺省回落 https://ark.cn-beijing.volces.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 火山引擎语音合成（豆包语音） ====================
    # 新版控制台单 API Key 鉴权（X-Api-Key），见 docs/audio/volcengine_tts.md
    {
        'key': 'volcengine_tts.api_key',
        'value_type': 'string',
        'description': '火山引擎语音合成 API Key（豆包语音控制台，TTS 快速合成+音色库）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },

    # ==================== 自托管 VoxCPM2（角色参考音频生成） ====================
    # 文字音色设计替换 RunningHub 音频 App，地址与 Key 都有内置默认值、开箱即用。
    # 见 docs/audio/voxcpm2_reference_audio_migration_handoff.md
    {
        'key': 'tts.voxcpm_api_url',
        'value_type': 'string',
        'description': 'VoxCPM2 语音合成服务地址（角色参考音频生成；留空用内置公网入口，内网直连免鉴权）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'tts.voxcpm_api_key',
        'value_type': 'string',
        'description': 'VoxCPM2 语音合成 API Key（公网入口鉴权头 X-API-Key；已内置默认值，一般无需填写）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'tts.reference_audio_provider',
        'value_type': 'string',
        'description': '参考音频生成通道：voxcpm（自托管 VoxCPM2，缺省）/ runninghub（RunningHub 音频 App，应急回退），修改后热生效',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 火山引擎海外版配置 ====================
    {
        'key': 'volcengine_oversea.api_key',
        'value_type': 'string',
        'description': '火山引擎海外版 API Key（Seedream/Seedance 海外版）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'volcengine_oversea.base_url',
        'value_type': 'string',
        'description': '火山引擎海外版 API 基础 URL（代码自动拼接 /api/v3）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== kkidc 网关配置 ====================
    {
        'key': 'kkidc.api_key',
        'value_type': 'string',
        'description': 'kkidc 网关 API Key（Seedance 系列视频）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'kkidc.base_url',
        'value_type': 'string',
        'description': 'kkidc API 基础 URL（默认 https://ai-api.kkidc.com/v1）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== huimengi 网关配置 ====================
    {
        'key': 'huimengi.api_key',
        'value_type': 'string',
        'description': 'huimengi 网关 API Key（Seedance 2.0 系列 / Grok 视频）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'huimengi.base_url',
        'value_type': 'string',
        'description': 'huimengi API 基础 URL（默认 https://api.huimengi.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'huimengi.human_asset_mode',
        'value_type': 'string',
        'description': 'huimengi 真人素材处理模式：face_mask=本地人脸遮盖 / asset_library=官方真人库透传（需另配 asset_base_url） / param_pass=human_review 参数直传（默认，网关内置真人审核）；非法值回落 face_mask。注意：Grok 视频走 huimengi 网关但不支持 human_review，恒为本地遮盖',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'huimengi.asset_base_url',
        'value_type': 'string',
        'description': 'huimengi 真人库素材 Action 接口地址（asset_library 模式使用；缺省回落 huimengi.base_url，两者同址时无需配置）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== TopenRouter 网关配置（Seedance / HappyWan 视频） ====================
    {
        'key': 'topenrouter.api_key',
        'value_type': 'string',
        'description': 'TopenRouter API Key（Seedance、HappyWan、HappyWan Prime 视频，sk- 开头）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'topenrouter.base_url',
        'value_type': 'string',
        'description': 'TopenRouter API 基础 URL（默认 https://tp-api.chinadatapay.com:8000）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'topenrouter.model_aliases',
        'value_type': 'string',
        'description': 'TopenRouter 模型名映射 JSON（火山原生名 → 平台名，覆盖默认映射；平台仅明确 doubao-seedance-2.0，fast/mini/2.5 为惯例推测，404 时在此修正）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'topenrouter.asset_api_key',
        'value_type': 'string',
        'description': 'TopenRouter 素材 Action 接口 Token（缺省回落 topenrouter.api_key，两者相同时无需配置）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'topenrouter.asset_base_url',
        'value_type': 'string',
        'description': 'TopenRouter 真人库素材 Action 接口地址（asset_library 模式使用；缺省回落 topenrouter.base_url，两者同址时无需配置）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== AutoDL.Art 配置（H3 ComfyUI 工作流 / Autodl特惠广场，两套独立密钥） ====================
    {
        'key': 'autodl.api_key',
        'value_type': 'string',
        'description': 'AutoDL.Art ComfyUI API Token（MiniMax H3 ComfyUI 工作流专用；获取：autodl.art 令牌管理 https://www.autodl.art/large-model/tokens，分组必须选 ComfyUI，非 AutoDL Pro）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'autodl.base_url',
        'value_type': 'string',
        'description': 'AutoDL.Art API 基础 URL（默认 https://autodl.art）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== Autodl特惠广场通用密钥（当前用于万相3.0，独立于 H3 ComfyUI 工作流） ====================
    {
        'key': 'autodl_cheap.api_key',
        'value_type': 'string',
        'description': 'Autodl特惠广场通用 API Token（当前供 AutoDL.Art 万相3.0 转发使用，与 H3 ComfyUI 工作流的 autodl.api_key 相互独立；获取：autodl.art 令牌管理 https://www.autodl.art/large-model/tokens，非 AutoDL Pro）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },

    # ==================== 晨羽智云工作流 API 配置 ====================
    {
        'key': 'chenyu.api_key',
        'value_type': 'string',
        'description': '晨羽智云 API Key（Minimax-H3 图生视频等；获取：chenyu.cn 控制台「API 服务」页创建）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'chenyu.base_url',
        'value_type': 'string',
        'description': '晨羽智云 API 基础 URL（默认 https://www.chenyu.cn）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 仙宫云自托管 ComfyUI 配置 ====================
    {
        'key': 'xiangongyun.api_key',
        'value_type': 'string',
        'description': '仙宫云 API Token（H3 参考生视频自托管实例；获取：www.xiangongyun.com 控制台 → 账号管理 → 访问令牌 → 新增令牌）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'xiangongyun.base_url',
        'value_type': 'string',
        'description': '仙宫云 API 基础 URL（默认 https://api.xiangongyun.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'xiangongyun.instance_uuid',
        'value_type': 'string',
        'description': '仙宫云固定实例 UUID（需预装 ComfyUI + H3 模型；一键开通默认部署的镜像见 xiangongyun.provision.image；驱动按需开机、空闲自动关机停费，不销毁实例）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'xiangongyun.disabled',
        'value_type': 'string',
        'description': f'仙宫云实例池主实例（槽位 0）是否禁用（1=禁用，不再分配新任务，配置保留）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.pool.strategy',
        'value_type': 'string',
        'description': '仙宫云实例池分配策略：least_busy（最少忙碌优先，默认）或 round_robin（轮询）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    *[
        {
            'key': f'xiangongyun.pool.{slot}.instance_uuid',
            'value_type': 'string',
            'description': f'仙宫云实例池扩展成员 {slot} UUID（全池含主实例最多 8 台）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'xiangongyun.pool.{slot}.note',
            'value_type': 'string',
            'description': f'仙宫云实例池扩展成员 {slot} 备注（卡型/用途）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'xiangongyun.pool.{slot}.disabled',
            'value_type': 'string',
            'description': f'仙宫云实例池扩展成员 {slot} 是否禁用（1=禁用，不再分配新任务，配置保留）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    {
        'key': 'xiangongyun.idle_shutdown_minutes',
        'value_type': 'string',
        'description': '仙宫云实例空闲多少分钟后自动关机停费（默认 10 分钟，热更新）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.idle_shutdown_enabled',
        'value_type': 'string',
        'description': '是否启用仙宫云空闲自动关机（1=启用，0=关闭）。关闭后实例不会因空闲自动关机、会持续计费（仙宫云欠费自动销毁前的缓冲），请自行到控制台关机',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.provision.image',
        'value_type': 'string',
        'description': '仙宫云一键开通部署的镜像 ID。须是终端用户自己的 Token 也能部署的镜像'
                       '（社区/公共镜像；私有镜像只有所有者账号能部署）。默认 fec1c28f，仅支持 H3 '
                       '参考生/首帧参考；四工作流镜像 10dce1bb 需先在仙宫云控制台分享为社区镜像，'
                       '且它的图生视频要 48G 显存档才跑得动',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.provision.image_type',
        'value_type': 'string',
        'description': '仙宫云一键开通镜像类型：public（公共）/ community（社区）/ private（私有），'
                       '默认 community；填了这三个以外的值按默认处理',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.provision.gpu_model',
        'value_type': 'string',
        'description': '仙宫云一键开通的 GPU 型号，须用平台长格式名：NVIDIA GeForce RTX 4090 D'
                       '（24G 显存，默认，¥1.59/时）/ NVIDIA GeForce RTX 4090 D 48G（¥2.59/时，'
                       'H3 图生视频 i2v 需要这一档）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'xiangongyun.provision.data_center_id',
        'value_type': 'string',
        'description': '仙宫云数据中心 ID（默认 1=浙江一区）。必传，缺省时平台会误报「可用GPU不足」',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },

    # ==================== AutoDL Pro 自托管 ComfyUI 配置 ====================
    # 注意：与 AutoDL.Art 托管工作流 API（autodl.* 前缀，impl 108/109）是两套平台，
    # 本段前缀 autodl_pro.* 指 AutoDL.com 容器实例 Pro（api.autodl.com），严禁混用。
    {
        'key': 'autodl_pro.api_key',
        'value_type': 'string',
        'description': 'AutoDL 开发者 Token（H3 参考生视频自托管 Pro 实例；获取：www.autodl.com 控制台 → 账号 → 设置 → 开发者 Token，需个人实名认证）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'autodl_pro.base_url',
        'value_type': 'string',
        'description': 'AutoDL 开放 API 基础 URL（默认 https://api.autodl.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'autodl_pro.instance_uuid',
        'value_type': 'string',
        'description': 'AutoDL 容器实例 Pro UUID（pro- 开头；实例内需预装 ComfyUI(6006 端口) + H3 模型；驱动按需开机、空闲自动关机停费，不销毁实例）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'autodl_pro.disabled',
        'value_type': 'string',
        'description': f'AutoDL Pro实例池主实例（槽位 0）是否禁用（1=禁用，不再分配新任务，配置保留）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        # 缺失会导致管理页保存策略时 batch_update_system_configs 报「配置不存在且无默认定义」
        'key': 'autodl_pro.pool.strategy',
        'value_type': 'string',
        'description': 'AutoDL Pro 实例池分配策略：least_busy（最少忙碌优先，默认）或 round_robin（轮询）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    *[
        {
            'key': f'autodl_pro.pool.{slot}.instance_uuid',
            'value_type': 'string',
            'description': f'AutoDL Pro 实例池扩展成员 {slot} 实例 UUID（全池含主实例最多 8 台）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'autodl_pro.pool.{slot}.note',
            'value_type': 'string',
            'description': f'AutoDL Pro 实例池扩展成员 {slot} 备注（卡型/用途）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'autodl_pro.pool.{slot}.disabled',
            'value_type': 'string',
            'description': f'AutoDL Pro 实例池扩展成员 {slot} 是否禁用（1=禁用，不再分配新任务，配置保留）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    {
        'key': 'autodl_pro.idle_shutdown_minutes',
        'value_type': 'string',
        'description': 'AutoDL Pro 实例空闲多少分钟后自动关机停费（默认 10 分钟，热更新）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'autodl_pro.idle_shutdown_enabled',
        'value_type': 'string',
        'description': '是否启用 AutoDL Pro 空闲自动关机（1=启用，0=关闭）。关闭后实例不会因空闲自动关机、会持续计费，请自行到控制台关机或设置定时关机；余额告警不受影响',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'autodl_pro.min_balance_yuan',
        'value_type': 'string',
        'description': 'AutoDL 余额防护阈值（元）：开机前余额低于阈值拒绝开机；运行期低于阈值持续告警；≤0 禁用闸门。AutoDL 欠费不会自动停机，请保持余额充足（默认 2.0）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },

    # ==================== 智剧一键通（任务式托管 API，H3 四能力） ====================
    # 独立项目由第三方实现，契约见docs/drivers/《对外接口文档-智剧一键通H3视频接口.md》。
    # 后台「快速配置」卡片只暴露密钥；base_url 仅配置文件/系统配置可改（quick_config=False），
    # 供应商就绪后填写，留空时驱动在提交阶段报明确错误（不设兜底域名）。
    {
        'key': 'yijiantong.api_key',
        'value_type': 'string',
        'description': '智剧一键通 API Key（H3 参考生 / 首尾帧 / 首帧参考 / 视频人物替换；任务式托管 API）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'yijiantong.base_url',
        'value_type': 'string',
        'description': '智剧一键通 API 基础 URL（供应商提供；留空时提交任务会明确报错，不使用兜底域名）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    # 参考生「真人质感（去油腻）」LoRA 强度（契约选填字段 realism_lora_strength）：0 = 关闭，建议 0.6。
    # 未随迁移种入 DB 行：值经 YAML 兜底直接生效；要在后台调整需先点一次「初始化配置」生成该行。
    {
        'key': 'yijiantong.realism_lora_strength',
        'value_type': 'float',
        'description': '智剧一键通 H3 参考生「去油腻 LoRA」强度（0-1：0=关闭，建议 0.6；1.0 质感最强但脸型略收窄、镜头偏特写；仅参考生能力，需网关支持该字段）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },

    # ==================== 优云智算（Compshare）自托管 ComfyUI 配置 ====================
    # UCloud 旗下 GPU 云（api.compshare.cn）：凭据是控制台「账户中心 → API 密钥」的
    # AccessKey ID/Secret（键名沿用 public_key/private_key，仅内部标识）
    {
        'key': 'compshare.public_key',
        'value_type': 'string',
        'description': '优云智算 AccessKey ID（H3 四工作流自托管实例；获取：console.compshare.cn 控制台 → 账户中心 → API 密钥 → 创建 AccessKey）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'compshare.private_key',
        'value_type': 'string',
        'description': '优云智算 AccessKey Secret（与 AccessKey ID 配对使用；只在创建时展示一次，请妥善保存）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'compshare.base_url',
        'value_type': 'string',
        'description': '优云智算 API 基础 URL（默认 https://api.compshare.cn）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'compshare.instance_uuid',
        'value_type': 'string',
        'description': '优云智算固定实例 ID（uhost- 开头；实例内需预装 ComfyUI(8188 端口) + H3 模型，社区镜像 compshareImage-1y50vmx6jtie 开箱即用；驱动按需开机、空闲自动关机停费，不销毁实例）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'compshare.disabled',
        'value_type': 'string',
        'description': '优云智算实例池主实例（槽位 0）是否禁用（1=禁用，不再分配新任务，配置保留）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.project_id',
        'value_type': 'string',
        'description': '优云智算项目 ID（留空 = 使用凭据所属账号的默认项目；换账号一般无需填写，控制台 GetProjectList 可查）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.region',
        'value_type': 'string',
        'description': '优云智算地域（默认 cn-wlcb 华北二）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.zone',
        'value_type': 'string',
        'description': '优云智算可用区（默认 cn-wlcb-01 华北二A；开关机/销毁等接口必传 Zone）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.pool.strategy',
        'value_type': 'string',
        'description': '优云智算实例池分配策略：least_busy（最少忙碌优先，默认）或 round_robin（轮询）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    *[
        {
            'key': f'compshare.pool.{slot}.instance_uuid',
            'value_type': 'string',
            'description': f'优云智算实例池扩展成员 {slot} 实例 ID（全池含主实例最多 8 台）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'compshare.pool.{slot}.note',
            'value_type': 'string',
            'description': f'优云智算实例池扩展成员 {slot} 备注（卡型/用途）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    *[
        {
            'key': f'compshare.pool.{slot}.disabled',
            'value_type': 'string',
            'description': f'优云智算实例池扩展成员 {slot} 是否禁用（1=禁用，不再分配新任务，配置保留）',
            'editable': True,
            'is_sensitive': False,
            'quick_config': False
        }
        for slot in range(1, 8)
    ],
    {
        'key': 'compshare.idle_shutdown_minutes',
        'value_type': 'string',
        'description': '优云智算实例空闲多少分钟后自动关机停费（默认 10 分钟，热更新；Postpay 关机不收计算费）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.idle_shutdown_enabled',
        'value_type': 'string',
        'description': '是否启用优云智算空闲自动关机（1=启用，0=关闭）。关闭后实例不会因空闲自动关机、会持续计费，请自行到控制台关机',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.ssh_password',
        'value_type': 'string',
        'description': '优云智算实例 SSH root 密码（端口 23）：开机后经 SSH 拉起 ComfyUI（镜像容器不自启）必须用到；一键开通也会用该密码创建实例',
        'editable': True,
        'is_sensitive': True,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.image_id',
        'value_type': 'string',
        'description': '优云智算一键开通部署的社区镜像 ID（默认 compshareImage-1y50vmx6jtie：ComfyUI 0.43.2 + H3 四模型 190G，四条工作流开箱即跑）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.gpu_type',
        'value_type': 'string',
        'description': '优云智算一键开通 GPU 型号：4090（24G 显存，默认——产品以参考生为主，24G 够用）/ 4090_48G（48G 显存 + 96G 主机内存，约 ¥3.61/时，跑 i2v 时改用这一档）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.cpu',
        'value_type': 'string',
        'description': '优云智算一键开通 CPU 核数（默认 16，4090 各档位单卡实测均为 16 核）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.memory_mb',
        'value_type': 'string',
        'description': '优云智算一键开通主机内存（MB，默认 96256=94G，4090 24G 档区间 64–94G 的上限；改用 4090_48G 档时固定 98304=96G）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.disk_size_gb',
        'value_type': 'string',
        'description': '优云智算一键开通系统盘大小（GB，默认 300；镜像 190G，¥0.09/时）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },
    {
        'key': 'compshare.provision.name_prefix',
        'value_type': 'string',
        'description': '优云智算一键开通实例名前缀（拼接部署日期便于控制台辨认，默认 zjt-auto-compshare）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },

    # ==================== API 聚合站配置（部分兼容comfly 等中转站）====================
    {
        'key': 'api_aggregator.site_0.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点0 API Key（预留槽位，未启用）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_1.base_url',
        'value_type': 'string',
        'description': 'API 聚合站站点1基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_1.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点1 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_1.name',
        'value_type': 'string',
        'description': 'API 聚合站站点1名称',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_2.base_url',
        'value_type': 'string',
        'description': 'API 聚合站站点2基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_2.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点2 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_2.name',
        'value_type': 'string',
        'description': 'API 聚合站站点2名称',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_3.base_url',
        'value_type': 'string',
        'description': 'API 聚合站站点3基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_3.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点3 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_3.name',
        'value_type': 'string',
        'description': 'API 聚合站站点3名称',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'api_aggregator.site_4.base_url',
        'value_type': 'string',
        'description': 'API 聚合站站点4基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_4.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点4 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_4.name',
        'value_type': 'string',
        'description': 'API 聚合站站点4名称',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_5.base_url',
        'value_type': 'string',
        'description': 'API 聚合站站点5基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'api_aggregator.site_5.api_key',
        'value_type': 'string',
        'description': 'API 聚合站站点5 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'api_aggregator.site_5.name',
        'value_type': 'string',
        'description': 'API 聚合站站点5名称',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 微信支付配置 ====================
    {
        'key': 'pay.wxpay.appId',
        'value_type': 'string',
        'description': '微信支付公众账号ID',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.mchId',
        'value_type': 'string',
        'description': '微信支付商户号',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.api_key',
        'value_type': 'string',
        'description': '微信支付商户API证书序列号',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'pay.wxpay.APIv3_key',
        'value_type': 'string',
        'description': '微信支付APIv3密钥',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'pay.wxpay.api_v2_key',
        'value_type': 'string',
        'description': '微信支付APIv2密钥(委托代扣XML接口签名用)',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'pay.wxpay.appSecret',
        'value_type': 'string',
        'description': '微信支付appSecret',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'pay.wxpay.dev_skip_callback_sign',
        'value_type': 'string',
        'description': (
            '【开发联调专用·默认留空】微信支付回调验签旁路确认串：填入'
            'DEV-OK-I-KNOW-THE-RISK 才生效，且仅在验签密钥缺失（V3 缺'
            '平台公钥文件/V2 缺 api_v2_key）时放行回调；密钥存在但签名'
            '错误仍拒绝。生产环境严禁配置（可绕过回调来源认证，伪造通知'
            '可免费入账算力）'
        ),
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== 微信内 openid 中转（固定出口 IP）====================
    {
        'key': 'pay.wxpay.openid_relay.enabled',
        'value_type': 'bool',
        'description': (
            '微信内换 openid 是否经固定出口 IP 的中转节点（squid 正向代理，仅放行 '
            'CONNECT api.weixin.qq.com:443）。false/未配置=完全走现有直连路径，行为零变化；'
            '开启后 proxy_url 必须配置，否则接口返回 503（绝不静默直连）'
        ),
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.openid_relay.proxy_url',
        'value_type': 'string',
        'description': (
            'openid 中转代理地址，如 http://user:pass@中转IP:端口；中转启用 TLS 监听时为 '
            'https://...（含代理凭据，属敏感信息：禁止提交到 git、禁止打印到日志）'
        ),
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'pay.wxpay.openid_relay.ca_bundle',
        'value_type': 'string',
        'description': '中转自签服务端证书的 CA 路径（仅 proxy_url 为 https:// 时需要；留空=用系统 CA）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.openid_relay.timeout_seconds',
        'value_type': 'int',
        'description': '含中转一跳的请求超时秒数（仅中转开启时生效，默认 30；关闭时固定 30s 与改动前一致）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.openid_relay.fallback_direct',
        'value_type': 'bool',
        'description': '中转故障时是否回落直连（默认 false 不回落，避免掩盖「IP 不在白名单」等真因）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'pay.wxpay.openid_relay.expected_egress_ip',
        'value_type': 'string',
        'description': '巡检用：中转访问微信时的出口 IP（应等于公众号「API IP 白名单」里填的那个）',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== Google/Gemini 配置 ====================
    {
        'key': 'llm.google.api_key',
        'value_type': 'string',
        'description': 'Google Gemini API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.google.gemini_base_url',
        'value_type': 'string',
        'description': 'Gemini API 基础URL',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== Claude 配置 ====================
    {
        'key': 'llm.claude.api_key',
        'value_type': 'string',
        'description': 'Claude API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.claude.base_url',
        'value_type': 'string',
        'description': 'Claude API 基础URL（默认 https://api.jiekou.ai/openai）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 阿里云百炼（Qwen）配置 ====================
    {
        'key': 'llm.qwen.api_key',
        'value_type': 'string',
        'description': '阿里云百炼 API Key（通义千问，大模型与生图/生视频共用）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.qwen.base_url',
        'value_type': 'string',
        'description': '阿里云百炼基础 URL（只填基础地址即可：大模型自动追加 /compatible-mode/v1，生图/生视频自动追加 /api/v1）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== Wan3.0 / HappyWan 视频模型配置 ====================
    # 说明：workspace_id 通常无需填写——llm.qwen.base_url 填密钥弹窗中的 API Host
    # （如 https://llm-xxx.cn-beijing.maas.aliyuncs.com）时，驱动会自动解析出业务空间 ID 和地域
    {
        'key': 'wan3.workspace_id',
        'value_type': 'string',
        'description': '阿里云百炼业务空间 ID（Wan3.0 / HappyWan 视频模型，可留空：llm.qwen.base_url 填 API Host 时自动解析；手动填写时取 API Host 第一个点号前的部分）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'wan3.endpoint_region',
        'value_type': 'string',
        'description': '阿里云百炼业务空间地域（默认 cn-beijing，可选 ap-southeast-1 / ap-northeast-1 / eu-central-1 / us-east-1 / cn-hongkong）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': False
    },

    # ==================== Ollama 配置 ====================
    {
        'key': 'llm.ollama.enabled',
        'value_type': 'bool',
        'description': '是否启用 Ollama 本地模型',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.base_url',
        'value_type': 'string',
        'description': 'Ollama 服务地址',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.temperature',
        'value_type': 'float',
        'description': 'Ollama 温度参数 (0.0-2.0)',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.top_p',
        'value_type': 'float',
        'description': 'Ollama 核采样概率 (0.0-1.0)',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.top_k',
        'value_type': 'int',
        'description': 'Ollama Top-K 采样',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.min_p',
        'value_type': 'float',
        'description': 'Ollama 最小概率阈值',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.presence_penalty',
        'value_type': 'float',
        'description': 'Ollama 存在惩罚',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.repetition_penalty',
        'value_type': 'float',
        'description': 'Ollama 重复惩罚',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.ollama.enable_thinking',
        'value_type': 'bool',
        'description': 'Ollama 是否启用思维链（默认开启，对齐 Qwen3.8 官方思考模式）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== vLLM 配置 ====================
    {
        'key': 'llm.vllm.enabled',
        'value_type': 'bool',
        'description': '是否启用 vLLM 本地推理服务',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.base_url',
        'value_type': 'string',
        'description': 'vLLM 服务地址（默认 http://vllm-host:8000 为占位，部署时须改为实际 vLLM 地址；本机自建需错开主服务 8000 端口）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.temperature',
        'value_type': 'float',
        'description': 'vLLM 温度参数 (0.0-2.0，默认 1.0 对齐 Qwen3.8 思考模式)',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.top_p',
        'value_type': 'float',
        'description': 'vLLM 核采样概率 (0.0-1.0，默认 0.95)',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.top_k',
        'value_type': 'int',
        'description': 'vLLM Top-K 采样（默认 20）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.min_p',
        'value_type': 'float',
        'description': 'vLLM 最小概率阈值（默认 0.0）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.presence_penalty',
        'value_type': 'float',
        'description': 'vLLM 存在惩罚（默认 0.0）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.repetition_penalty',
        'value_type': 'float',
        'description': 'vLLM 重复惩罚（默认 1.0）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'llm.vllm.enable_thinking',
        'value_type': 'bool',
        'description': 'vLLM 是否启用思维链（默认开启，对齐 Qwen3.8 官方思考模式）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== DeepSeek 配置 ====================
    {
        'key': 'llm.deepseek.api_key',
        'value_type': 'string',
        'description': 'DeepSeek API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.deepseek.base_url',
        'value_type': 'string',
        'description': 'DeepSeek API 基础URL（默认 https://api.deepseek.com）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== Agnes 配置 ====================
    {
        'key': 'llm.agnes.api_key',
        'value_type': 'string',
        'description': 'Agnes AI API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.agnes.base_url',
        'value_type': 'string',
        'description': 'Agnes API 基础URL（默认 https://api.agnes-ai.cn/v1）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 小米 MiMo 配置（Token Plan 套餐） ====================
    {
        'key': 'llm.mimo.api_key',
        'value_type': 'string',
        'description': '小米 MiMo API Key（Token Plan 套餐）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.mimo.base_url',
        'value_type': 'string',
        'description': '小米 MiMo API 基础URL（默认 https://token-plan-cn.xiaomimimo.com/v1）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 信息采集供应商（article-to-video 图文抓取）====================
    {
        'key': 'article_fetch.tikhub_api_key',
        'value_type': 'string',
        'description': 'TikHub API Key（信息采集供应商：公众号受限文章/评论/小红书笔记，可选）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True
    },
    {
        'key': 'article_fetch.wechat_provider',
        'value_type': 'string',
        'description': '公众号抓取通道：空=跟随key状态/self=仅自研/auto=自研优先TikHub兜底/tikhub=全部TikHub',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },
    {
        'key': 'article_fetch.xhs_provider',
        'value_type': 'string',
        'description': '小红书抓取通道：空=关闭（默认）/tikhub=启用',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 智谱 BigModel 国内站配置 ====================
    {
        'key': 'llm.glmcn.api_key',
        'value_type': 'string',
        'description': '智谱 BigModel API Key（国内站 open.bigmodel.cn）',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.glmcn.base_url',
        'value_type': 'string',
        'description': '智谱 BigModel API 基础URL（默认 https://open.bigmodel.cn/api/paas/v4）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 中国移动一站式模型服务平台配置 ====================
    {
        'key': 'llm.china_mobile.api_key',
        'value_type': 'string',
        'description': '中国移动一站式模型服务平台 API Key',
        'editable': True,
        'is_sensitive': True,
        'quick_config': True,
        'user_module_grantable': True
    },
    {
        'key': 'llm.china_mobile.base_url',
        'value_type': 'string',
        'description': '中国移动一站式模型服务平台 API 基础URL（默认 https://vip.moma.cmecloud.cn/v1）',
        'editable': True,
        'is_sensitive': False,
        'quick_config': True
    },

    # ==================== 七牛云存储配置 ====================
    {
        'key': 'file_storage.qiniu.access_key',
        'value_type': 'string',
        'description': '七牛云 Access Key',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'file_storage.qiniu.secret_key',
        'value_type': 'string',
        'description': '七牛云 Secret Key',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'file_storage.qiniu.bucket_name',
        'value_type': 'string',
        'description': '七牛云存储空间名称',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'file_storage.qiniu.cdn_domain',
        'value_type': 'string',
        'description': '七牛云 CDN 加速域名',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 七牛云长期存储配置（AI Tools 结果同步到 CDN）====================
    {
        'key': 'file_storage.qiniu_long_term.access_key',
        'value_type': 'string',
        'description': '七牛云长期存储 Access Key',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'file_storage.qiniu_long_term.secret_key',
        'value_type': 'string',
        'description': '七牛云长期存储 Secret Key',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'file_storage.qiniu_long_term.bucket_name',
        'value_type': 'string',
        'description': '七牛云长期存储空间名称',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'file_storage.qiniu_long_term.cdn_domain',
        'value_type': 'string',
        'description': '七牛云长期存储 CDN 加速域名',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== Sentry 配置 ====================
    {
        'key': 'sentry.dsn',
        'value_type': 'string',
        'description': 'Sentry DSN（含 token）',
        'editable': True,
        'is_sensitive': True
    },
    {
        'key': 'sentry.environment',
        'value_type': 'string',
        'description': 'Sentry 环境标识',
        'editable': True,
        'is_sensitive': False
    },
    
    # ==================== 媒体文件缓存配置 ====================
    {
        'key': 'media_cache.enabled',
        'value_type': 'bool',
        'description': '是否启用媒体文件缓存',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'media_cache.cache_dir',
        'value_type': 'string',
        'description': '缓存目录（相对于项目根目录）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'media_cache.max_days',
        'value_type': 'int',
        'description': '文件保留天数（0=不限制）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'media_cache.max_size_gb',
        'value_type': 'int',
        'description': '最大缓存容量GB（0=不限制）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'media_cache.cleanup_on_startup',
        'value_type': 'bool',
        'description': '启动时执行清理',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'media_cache.cleanup_interval_hours',
        'value_type': 'int',
        'description': '定时清理间隔（小时）',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== CDN 存储配置（AI Tools 专用，已迁移到 file_storage.qiniu_long_term）====================

    # ==================== 同步任务进程池配置 ====================
    {
        'key': 'sync_task.max_workers',
        'value_type': 'int',
        'description': '同步任务进程池最大并发数',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'sync_task.check_interval',
        'value_type': 'int',
        'description': '同步任务结果检查间隔（秒）',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'sync_task.worker_start_method',
        'value_type': 'string',
        'description': '同步任务 worker 进程池启动方式：spawn（默认，全新解释器，根治 fork 继承线程池/锁导致的假超时与死锁）/ fork（旧行为，Windows 不支持自动回落 spawn）。环境变量 SYNC_TASK_WORKER_START_METHOD 优先级更高（应急开关）。⚠️修改后需重启服务或等下次进程池重建生效',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'sync_task.stale_detection_enabled',
        'value_type': 'bool',
        'description': '是否启用同步任务 stale future 检测与 worker 回收',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'sync_task.stale_timeout.seedream5_volcengine_v1',
        'value_type': 'int',
        'description': 'Seedream 国内同步任务 stale 超时时间（秒），0 表示禁用',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'sync_task.stale_timeout.seedream5_volcengine_oversea_v1',
        'value_type': 'int',
        'description': 'Seedream 海外同步任务 stale 超时时间（秒），0 表示禁用',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 剧本分段拆分多 worker 配置 ====================
    {
        'key': 'script_split.worker_total',
        'value_type': 'int',
        'description': '剧本分段拆分独立 worker 进程数；0=主调度器单进程(兼容旧行为)，>0=由 N 个独立 worker 进程分片接管(id MOD N = index)。⚠️修改后需重启服务生效：运行中的 worker 进程数在启动时固定，热更新 DB 不会自动增减进程',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 每日签到配置 ====================
    {
        'key': 'checkin.enabled',
        'value_type': 'bool',
        'description': '是否启用每日签到功能',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'checkin.base_reward',
        'value_type': 'int',
        'description': '每日签到基础奖励算力值',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'checkin.streak_bonus_enabled',
        'value_type': 'bool',
        'description': '是否启用连续签到额外奖励',
        'editable': True,
        'is_sensitive': False
    },
    {
        'key': 'checkin.streak_bonus_config',
        'value_type': 'json',
        'description': '连续签到奖励配置，格式: {"3": 5, "7": 15, "14": 30, "30": 50}',
        'editable': True,
        'is_sensitive': False
    },

    # ==================== 模型目录推荐配置 ====================
    {
        'key': 'model_catalog.scene_recos',
        'value_type': 'json',
        'description': '各场景推荐模型（性价比/效果双档）管理员覆盖，格式: {"llm.chat": {"value": {"canonical": "deepseek-v4-flash", "preferred_vendors": ["deepseek"], "reason": "..."}, "quality": {...}}}；未覆盖的场景/档位使用 config/model_catalog.py 的 SCENE_RECOS 代码默认值',
        'editable': True,
        'is_sensitive': False
    },
]


def get_default_config_by_key(key: str) -> Dict[str, Any]:
    """
    根据 key 获取默认配置定义

    Args:
        key: 配置键，如 'task_queue.max_retry_count'

    Returns:
        配置定义字典，未找到返回 None
    """
    for config in DEFAULT_CONFIGS:
        if config['key'] == key:
            return config
    return None


def should_skip_history(config_key: str) -> bool:
    """
    判断某配置项是否应跳过 system_config_history 记录。

    用于纯运行态配置（如密钥池的 fail_count/circuit_status/next_probe_at/last_used_at），
    这些项更新频繁、无审计价值，写历史会污染审计日志。

    判定规则：满足以下任一即跳过
      1. default_configs 中该 key 定义了 'skip_history': True
      2. key 匹配运行态前缀模式（如 runninghub.key.{N}.fail_count 等）
         —— 兼容未在 default_configs 预注册的密钥槽位 (N=2~10)

    Args:
        config_key: 配置键，如 'runninghub.key.3.fail_count'

    Returns:
        True 表示跳过历史记录
    """
    # 规则1：default_configs 显式标记
    config_def = get_default_config_by_key(config_key)
    if config_def and config_def.get('skip_history', False):
        return True

    # 规则2：运行态前缀模式（兼容未预注册的密钥槽位）
    # 匹配 runninghub.key.{N}.(fail_count|circuit_status|next_probe_at|last_used_at|last_congested_at)
    rt_suffixes = (
        '.fail_count', '.circuit_status', '.next_probe_at',
        '.last_used_at', '.last_congested_at',
    )
    if config_key.startswith('runninghub.key.') and config_key.endswith(rt_suffixes):
        return True

    return False


def get_all_config_keys() -> List[str]:
    """
    获取所有默认配置的 key 列表
    """
    return [config['key'] for config in DEFAULT_CONFIGS]


def get_quick_configs() -> List[Dict[str, Any]]:
    """
    获取快速配置项列表（用于快速配置弹窗）
    
    Returns:
        快速配置项列表，每项包含 key, description, is_sensitive
    """
    return [
        {
            'key': config['key'],
            'description': config['description'],
            'is_sensitive': config.get('is_sensitive', False)
        }
        for config in DEFAULT_CONFIGS
        if config.get('quick_config', False)
    ]


def init_default_configs(env: str, updated_by: int = None) -> int:
    """
    初始化默认配置到数据库
    仅插入数据库中不存在的配置
    
    Args:
        env: 环境标识
        updated_by: 操作人 user_id
        
    Returns:
        新插入的配置数量
    """
    from model.system_config import SystemConfigModel
    from config.config_util import get_config_value
    
    inserted_count = 0
    
    for config_def in DEFAULT_CONFIGS:
        key = config_def['key']
        
        # 检查是否已存在
        existing = SystemConfigModel.get_by_key(env, key)
        if existing:
            continue
        
        # 从 YAML 获取当前值
        keys = key.split('.')
        yaml_value = get_config_value(*keys, default=None)
        
        if yaml_value is None:
            continue
        
        # 转换值为字符串
        value_type = config_def['value_type']
        if value_type == 'bool':
            config_value = 'true' if yaml_value else 'false'
        elif value_type == 'json':
            import json
            config_value = json.dumps(yaml_value, ensure_ascii=False)
        else:
            config_value = str(yaml_value)
        
        # 插入配置
        SystemConfigModel.create(
            env=env,
            config_key=key,
            config_value=config_value,
            value_type=value_type,
            description=config_def['description'],
            editable=1 if config_def['editable'] else 0,
            is_sensitive=1 if config_def['is_sensitive'] else 0,
            updated_by=updated_by
        )
        inserted_count += 1
    
    return inserted_count
