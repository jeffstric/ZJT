"""IndexTTS 远端合成音频「本地加标」下载常量。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支），
参考 config/volcengine_tts_constants.py 的风格。

背景（2026-11-28 移交文档 temp/tts_aigc_local_marking_handoff_20261128.md）：
TTS 合成委托给远端 IndexTTS 服务，WAV 在远端落盘，Windows 本机从来没有
音频文件，导致 AIGC 两层标识（元数据 + 开头节奏提示音）、CDN mapping
注册、分镜时长探测三步在本机全部静默跳过。修复方式是 process_audio_task
成功分支补一步「下载回本地标准 upload 目录」，再走既有加标链路。
"""


class TtsAudioDownloadConstants:
    """TTS 音频远端下载回本机落盘的防护常量。

    下载源为 tts.upload_url + <filename>（公网 URL，实测可下载），
    落盘目标为 resolve_upload_url_to_local_path(result_url)，
    即 <项目根>/upload/tts/result_audio/<filename>。
    """
    # 单次下载显式超时（秒）：应用到 httpx 连接/读取/写入/池四个阶段。
    # 样本实测 107KB 级；长文本配音也难超数 MB，120s 已含足够裕量。
    TIMEOUT_SECONDS = 120

    # 响应体大小上限（字节）：防远端异常产物（错误页/超大文件）拖垮磁盘
    # 与事件循环。100MB 远超正常配音 WAV 体量（10 分钟 32kHz/16bit ≈ 38MB）。
    MAX_BYTES = 100 * 1024 * 1024

    # 流式下载分块大小（字节）：小块写盘，避免一次性占住大内存。
    CHUNK_SIZE = 64 * 1024


class ReferenceAudioConstants:
    """角色参考音频生成（VoxCPM2 声音设计）的通道选择与通用常量。

    三个业务入口（角色编辑页 REST、角色 MCP 工具、通用 MCP 工具）统一按动态配置
    ``tts.reference_audio_provider`` 选择异步任务实现方，缺省全部走自托管 VoxCPM2。
    说明见 docs/audio/voxcpm2_reference_audio_migration_handoff.md。
    """
    PROVIDER_CONFIG_SECTION = "tts"
    PROVIDER_CONFIG_KEY = "reference_audio_provider"

    PROVIDER_VOXCPM = "voxcpm"           # 自托管 VoxCPM2（control_instruction 音色设计）
    PROVIDER_RUNNINGHUB = "runninghub"   # RunningHub AI App（仅作应急回退）
    # 缺省走 VoxCPM2：默认 Key 已由迁移 no_183 种入（代码另有内置兜底），部署即用、无需额外配置；
    # RunningHub 不再默认使用，需要回退时在管理后台快速配置里切回
    PROVIDER_DEFAULT = PROVIDER_VOXCPM

    # 通用默认音色描述（五要素规范）：调用方未传 style_prompt 且 LLM 音色分析失败时兜底
    DEFAULT_STYLE_PROMPT = (
        '一位成年人的自然声音，音色真实干净，语气平静亲和，吐字清晰，语速适中，'
        '录音干净清晰，像在耳边近距离说话'
    )


class VoxCpm2Constants:
    """自托管 VoxCPM2 TTS 服务（nano-vLLM 引擎）调用常量。

    /generate 是流式返回音频的同步接口：提交阶段直接把 mp3 落盘到
    upload/character/voice/，轮询阶段按 project_id 与文件名的同名约定直接判成功。
    对接见 docs/audio/voxcpm2_reference_audio_migration_handoff.md §2。
    """
    # 服务地址兜底（公网入口，与 IndexTTS 同机）；可经动态配置 tts.voxcpm_api_url 覆盖，
    # 内网可达时改用 http://192.168.10.101:6010（免鉴权）
    DEFAULT_API_URL = "http://47.98.190.124:6010"
    CONFIG_SECTION = "tts"
    API_URL_CONFIG_KEY = "voxcpm_api_url"
    API_KEY_CONFIG_KEY = "voxcpm_api_key"       # 鉴权头 X-API-Key
    # 公网入口的默认 Key：随产品开箱即用，迁移 no_183 把它种入 system_config，
    # 未配置/留空时代码也回退到它；更换 Key 时在管理后台覆盖即可
    DEFAULT_API_KEY = "c9f4cb0ad8110f69848e5b25eeecbcf6a2726d4fb0af1272"
    GENERATE_PATH = "/generate"

    # 公网必用 mp3（192kbps 48kHz，前端 <audio> 与下游克隆均兼容）；pcm 仅内网
    RESPONSE_FORMAT = "mp3"
    # design 模式稳定性权重（服务端建议区间 1.5~2.0）
    CFG_VALUE = 2.0

    HEADER_API_KEY = "X-API-Key"
    # 响应回显头：design/clone/default；design 模式回显实际种子（同描述同 seed 同音色）
    HEADER_GENERATION_MODE = "X-Generation-Mode"
    HEADER_SEED = "X-Seed"
    GENERATION_MODE_DESIGN = "design"

    # 单次生成的整体时限（秒）：提交阶段同步等待流式音频，超时按可重试失败处理。
    # 参考音频为短文本、实测 12~16s；300s 兜住服务端排队（16 并发以外自动排队）
    GENERATE_TIMEOUT_SECONDS = 300
    HTTP_CONNECT_TIMEOUT_SECONDS = 10
    # 流式响应的读超时（秒）：首包等待与包间隔共用。首包要等服务端排队
    # （16 并发以外的请求自动排队不拒绝），所以给得比生成耗时宽
    HTTP_READ_TIMEOUT_SECONDS = 120

    # 这些状态码视为瞬时故障，留在重试队列走指数退避（503=模型加载中，重启后约 60~70s）
    RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})

    # project_id 与落盘文件的同名约定：voxcpm_<uid> ↔ upload/character/voice/vox_voice_<uid>.mp3
    PROJECT_ID_PREFIX = "voxcpm"
    FILENAME_PREFIX = "vox_voice"
    AUDIO_EXTENSION = ".mp3"
    # 流式接收期间先写临时文件，成功后原子改名；半截文件不会被轮询误判为成功
    PARTIAL_FILE_SUFFIX = ".part"
    # uid 只允许时间戳 + 十六进制段，杜绝 project_id 拼路径时夹带目录分隔符
    FILE_UID_PATTERN = r"[0-9A-Za-z_]+"
