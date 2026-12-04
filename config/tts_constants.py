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
