"""
VoxCPM2 自托管音频生成驱动

走 VoxCPM2 的「文字音色设计」：style_prompt 原样作为 control_instruction 传入，
与 RunningHub 工作流的同名输入语义一致，描述文本无需改造。

/generate 同步流式返回音频，没有可轮询的远端任务，所以本驱动的「提交」阶段就完成
生成并落盘，「轮询」阶段只确认产物文件是否还在。对外仍保持 submit_task /
check_status 的异步驱动形状，复用统一的 async_tasks 表与轮询器。

project_id 与落盘文件同名约定：voxcpm_<uid> ↔ upload/character/voice/vox_voice_<uid>.mp3
"""
import asyncio
import logging
import os
import re
import traceback
from datetime import datetime
from http import HTTPStatus
from typing import Any, Dict, Optional, Tuple
from uuid import uuid4

import httpx

from config.constant import UploadPathConstants
from config.tts_constants import VoxCpm2Constants
from config.unified_config import AsyncTaskImplementationId
from utils.project_path import get_project_root, get_upload_subdir
from utils.reference_audio_util import get_voxcpm_config

from .base_async_driver import BaseAsyncDriver

logger = logging.getLogger(__name__)

# 错误响应体最多截取的字符数（服务端错误为 {"detail": "..."}，防异常页面刷屏）
_ERROR_DETAIL_MAX_CHARS = 200


class VoxCpm2HttpError(Exception):
    """VoxCPM2 /generate 返回非 2xx。"""

    def __init__(self, status_code: int, detail: str):
        super().__init__(f"HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


def new_file_uid() -> str:
    """落盘文件名与 project_id 共用的唯一段，形如 20261217_143025_a1b2c3d4。"""
    return f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}"


def build_project_id(file_uid: str) -> str:
    """由文件唯一段生成 project_id（即 async_tasks.external_task_id）。"""
    return f"{VoxCpm2Constants.PROJECT_ID_PREFIX}_{file_uid}"


def _build_filename(file_uid: str) -> str:
    return f"{VoxCpm2Constants.FILENAME_PREFIX}_{file_uid}{VoxCpm2Constants.AUDIO_EXTENSION}"


def _to_int_seed(seed: Optional[str]) -> Optional[int]:
    """X-Seed 回显的是十进制种子字符串，转成 int 存档。"""
    return int(seed) if seed and seed.isdigit() else seed


def resolve_local_path(project_id: str) -> Optional[str]:
    """由 project_id 还原落盘相对路径（无前导 /）；不是本驱动的 project_id 时返回 None。"""
    prefix = f"{VoxCpm2Constants.PROJECT_ID_PREFIX}_"
    if not isinstance(project_id, str) or not project_id.startswith(prefix):
        return None
    file_uid = project_id[len(prefix):]
    # project_id 会拼进文件路径，只放行时间戳 + 十六进制段，杜绝目录分隔符等字符
    if not re.fullmatch(VoxCpm2Constants.FILE_UID_PATTERN, file_uid):
        return None
    return "/".join(
        (UploadPathConstants.UPLOAD_ROOT, UploadPathConstants.CHARACTER_VOICE_DIR, _build_filename(file_uid))
    )


def _to_abs_path(local_path: str) -> str:
    return os.path.join(get_project_root(), *local_path.split("/"))


def _write_bytes(file_path: str, data: bytes) -> None:
    with open(file_path, "wb") as f:
        f.write(data)


def _remove_quietly(file_path: str) -> None:
    try:
        os.remove(file_path)
    except OSError:
        pass


class VoxCpm2AudioDriver(BaseAsyncDriver):
    """
    VoxCPM2 自托管音频生成驱动

    submit_task() 内同步完成「文字音色设计」生成并把 mp3 落盘到 upload/character/voice/；
    check_status() 按同名约定找到文件即返回 SUCCESS，成功后处理复用音频任务的通用逻辑
    （_handle_audio_task_success 对本地路径直通，不再下载）。
    """

    def __init__(self):
        super().__init__("voxcpm_audio")

    @property
    def impl_id(self) -> int:
        return AsyncTaskImplementationId.VOXCPM_AUDIO

    async def submit_task(self, style_prompt: str, text: str) -> Dict[str, Any]:
        """
        生成音频并落盘（async，供 scheduler 使用）

        Returns:
            Dict[str, Any]:
                成功: {'success': True, 'project_id': 'voxcpm_<uid>',
                       'result_data': {'seed': 实际种子, 'generation_mode': 'design'}}
                失败: {'success': False, 'error': 用户可见提示, 'error_type': 'SYSTEM',
                       'retry': 是否留在重试队列（503 冷启动/网络抖动为 True）}
        """
        file_uid = new_file_uid()
        project_id = build_project_id(file_uid)
        local_path = resolve_local_path(project_id)
        # 确保目录存在后再写临时文件（与最终文件同目录，保证 os.replace 原子生效）
        part_path = os.path.join(
            get_upload_subdir(UploadPathConstants.CHARACTER_VOICE_DIR),
            _build_filename(file_uid) + VoxCpm2Constants.PARTIAL_FILE_SUFFIX,
        )
        payload = {
            "target_text": text,
            "control_instruction": style_prompt,
            "cfg_value": VoxCpm2Constants.CFG_VALUE,
            "response_format": VoxCpm2Constants.RESPONSE_FORMAT,
        }

        try:
            audio, generation_mode, seed = await asyncio.wait_for(
                self._stream_generate(get_voxcpm_config(), payload, part_path),
                timeout=VoxCpm2Constants.GENERATE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.error(f"VoxCPM2 audio submit timeout after {VoxCpm2Constants.GENERATE_TIMEOUT_SECONDS}s")
            return self._failure('语音生成超时，请稍后重试', retry=True)
        except VoxCpm2HttpError as e:
            return self._http_failure(e)
        except httpx.TransportError as e:
            logger.error(f"VoxCPM2 audio submit transport error: {e}")
            return self._failure('语音服务连接异常，请稍后重试', retry=True)
        except Exception as e:
            logger.error(f"VoxCPM2 audio submit error: {e}\n{traceback.format_exc()}")
            return self._failure(f'提交语音生成任务失败: {e}', error_detail=traceback.format_exc())

        if not audio:
            _remove_quietly(part_path)
            return self._failure('语音服务返回空音频，请稍后重试', retry=True)

        # 临时文件原子改名为最终文件。写盘与改名都用同步调用：参考音频仅数百 KB、
        # 耗时毫秒级，换来两步之间没有可被取消的空隙，不会留下半截或孤儿文件
        try:
            os.replace(part_path, _to_abs_path(local_path))
        except OSError:
            _remove_quietly(part_path)
            raise

        if generation_mode != VoxCpm2Constants.GENERATION_MODE_DESIGN:
            # 只传 control_instruction 时服务端必走 design 模式，偏离说明请求或服务端变了
            logger.warning(f"VoxCPM2 unexpected generation mode: {generation_mode}")
        logger.info(f"VoxCPM2 audio generated: /{local_path} mode={generation_mode} seed={seed}")
        return {
            'success': True,
            'project_id': project_id,
            # 音色复现凭证：同 control_instruction + 同 seed 再请求即同一音色
            'result_data': {'seed': _to_int_seed(seed), 'generation_mode': generation_mode},
        }

    async def check_status(self, project_id: str) -> Dict[str, Any]:
        """
        确认提交阶段落盘的音频是否仍在（async，供 scheduler 使用）

        Returns:
            Dict[str, Any]:
                SUCCESS: {"status": "SUCCESS", "result_url": "/upload/character/voice/vox_voice_*.mp3"}
                FAILED:  {"status": "FAILED", "error": "...", "error_type": "SYSTEM"}
        """
        local_path = resolve_local_path(project_id)
        if not local_path:
            return {
                'status': 'FAILED',
                'error': f'无效的 VoxCPM2 任务 ID: {project_id}',
                'error_type': 'SYSTEM',
            }

        if not os.path.isfile(_to_abs_path(local_path)):
            return {
                'status': 'FAILED',
                'error': '生成的音频文件不存在，可能已被清理',
                'error_type': 'SYSTEM',
            }

        return {'status': 'SUCCESS', 'result_url': f'/{local_path}'}

    async def _stream_generate(
        self,
        config: Dict[str, str],
        payload: Dict[str, Any],
        part_path: str,
    ) -> Tuple[bytes, Optional[str], Optional[str]]:
        """流式接收 /generate 的音频写入临时文件，返回 (音频字节, generation_mode, seed)。

        任何失败（含被外层整体超时取消）都会清掉临时文件，不留半截产物。
        """
        url = f"{config['api_url']}{VoxCpm2Constants.GENERATE_PATH}"
        # 内网直连免鉴权：未配置 key 时不带鉴权头
        headers = {VoxCpm2Constants.HEADER_API_KEY: config['api_key']} if config['api_key'] else {}
        timeout = httpx.Timeout(
            VoxCpm2Constants.HTTP_READ_TIMEOUT_SECONDS,
            connect=VoxCpm2Constants.HTTP_CONNECT_TIMEOUT_SECONDS,
        )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code != HTTPStatus.OK:
                        raise VoxCpm2HttpError(
                            response.status_code, await self._read_error_detail(response)
                        )
                    audio = bytearray()
                    async for chunk in response.aiter_bytes():
                        audio.extend(chunk)
                    generation_mode = response.headers.get(VoxCpm2Constants.HEADER_GENERATION_MODE)
                    seed = response.headers.get(VoxCpm2Constants.HEADER_SEED)

            # 音频在内存里拼接完再一次性写临时文件：参考音频仅数百 KB，同步写盘耗时可忽略，
            # 且与外层改名之间不留可被取消的空隙（用 to_thread 写盘时被取消会与清理竞态）
            _write_bytes(part_path, bytes(audio))
        except BaseException:
            _remove_quietly(part_path)
            raise

        return bytes(audio), generation_mode, seed

    @staticmethod
    async def _read_error_detail(response: httpx.Response) -> str:
        """提取服务端错误详情：优先取 JSON 的 detail，否则截取原始响应体。"""
        body = (await response.aread()).decode("utf-8", errors="replace")
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        return str(detail or body[:_ERROR_DETAIL_MAX_CHARS])

    @staticmethod
    def _http_failure(err: VoxCpm2HttpError) -> Dict[str, Any]:
        """把 /generate 的非 2xx 响应转成提交失败结果。"""
        if err.status_code in VoxCpm2Constants.RETRYABLE_STATUS_CODES:
            return VoxCpm2AudioDriver._failure(
                f'语音服务暂不可用（HTTP {err.status_code}），稍后自动重试',
                retry=True,
                error_detail=err.detail,
            )
        if err.status_code == HTTPStatus.UNAUTHORIZED:
            # 公网入口必须带 X-API-Key；内网直连免鉴权
            return VoxCpm2AudioDriver._failure(
                'VoxCPM2 鉴权失败，请在系统设置的快速配置中填写 '
                f'{VoxCpm2Constants.CONFIG_SECTION}.{VoxCpm2Constants.API_KEY_CONFIG_KEY}',
                error_detail=err.detail,
            )
        return VoxCpm2AudioDriver._failure(
            f'语音生成请求被服务端拒绝（HTTP {err.status_code}）：{err.detail}',
            error_detail=err.detail,
        )

    @staticmethod
    def _failure(
        error: str,
        retry: bool = False,
        error_detail: Optional[str] = None,
    ) -> Dict[str, Any]:
        """构造提交失败结果（error_type 恒为 SYSTEM：失败来自服务端或网络，非用户输入）"""
        result: Dict[str, Any] = {
            'success': False,
            'error': error,
            'error_type': 'SYSTEM',
            'retry': retry,
        }
        if error_detail:
            result['error_detail'] = error_detail
        return result
