"""
视频生成驱动抽象基类
所有视频生成驱动都需要继承此基类并实现其抽象方法
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List, Tuple
import logging
import traceback
from datetime import datetime
import json
import requests
import urllib3.exceptions as urllib3_exceptions
from config.constant import (
    UPSTREAM_HTTP_ERROR_DETAIL_MAX_CHARS,
    coerce_http_timeout_seconds,
)
from .exceptions import DriverConfigError
from utils.logger_config import DailyFileHandler


class ImageMode:
    """图片模式常量"""
    FIRST_LAST_FRAME = 'first_last_frame'      # 首尾帧模式
    MULTI_REFERENCE = 'multi_reference'         # 多参考图模式
    FIRST_LAST_WITH_REF = 'first_last_with_ref' # 首尾帧+参考图模式


logger = logging.getLogger(__name__)


def _setup_api_logger():
    """设置 API 请求日志记录器"""
    api_logger = logging.getLogger("api_requests")
    if not api_logger.handlers:
        # 创建按日期命名的文件处理器
        file_handler = DailyFileHandler('api_requests', encoding='utf-8')
        file_handler.setLevel(logging.INFO)

        # 设置日志格式
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        file_handler.setFormatter(formatter)
        api_logger.addHandler(file_handler)
        api_logger.setLevel(logging.INFO)

    return api_logger


# 初始化 API 日志记录器
api_logger = _setup_api_logger()


# 异常链遍历深度上限：防御异常互相引用成环。
_EXCEPTION_CHAIN_MAX_NODES = 16


def _iter_exception_chain(exc):
    """沿 __cause__ / args / reason 遍历异常链（去重、限深）。

    不走 __context__：那是「处理过程中恰好被捕获的另一个异常」，与本异常的成因无关。
    reason 是 urllib3 MaxRetryError 存放底层失败原因的字段，不在 args 里。
    """
    seen = set()
    stack = [exc]
    while stack and len(seen) < _EXCEPTION_CHAIN_MAX_NODES:
        node = stack.pop()
        if not isinstance(node, BaseException) or id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        stack.append(node.__cause__)
        reason = getattr(node, "reason", None)
        if isinstance(reason, BaseException):
            stack.append(reason)
        stack.extend(arg for arg in node.args if isinstance(arg, BaseException))


def request_never_reached_upstream(network_error) -> bool:
    """网络异常是否发生在建连阶段，即 HTTP 请求确定未送达上游。

    只认三类：DNS 解析失败、TCP 连接失败（拒绝/不可达/重置）、连接超时。它们都在
    请求写出之前失败，上游不可能受理——按失败收口并切换实现方重提不存在重复计费风险，
    调度器据此走快速判失败（task/visual_task.py _count_submit_not_delivered）。

    其余一律返回 False（视为「可能已送达」）：读超时、复用连接上发送或读响应时连接
    中断（ProtocolError / RemoteDisconnected）、TLS 握手失败，上游都可能已收到请求，
    跨供应商重提会重复生成、重复扣费。

    传入的应是 _request 抛出的内置 ConnectionError / TimeoutError：原始 requests 异常
    挂在 __cause__ 上。没有 cause、链里找不到建连阶段异常 → False。
    """
    connect_stage_types = (
        urllib3_exceptions.NameResolutionError,
        urllib3_exceptions.NewConnectionError,
        urllib3_exceptions.ConnectTimeoutError,
        # requests 把纯连接超时包成 ConnectTimeout（同时是 Timeout 子类，
        # _request 因此把它转成内置 TimeoutError 而不是 ConnectionError）
        requests.exceptions.ConnectTimeout,
    )
    return any(
        isinstance(node, connect_stage_types)
        for node in _iter_exception_chain(network_error)
    )


class BaseVideoDriver(ABC):
    """
    视频生成驱动抽象基类

    所有视频生成驱动必须继承此类并实现以下方法：
    - submit_task: 提交任务到外部API
    - check_status: 检查任务状态
    """

    # 智能体提示 - 告知 Agent 该实现方的限制和注意事项
    # 子类按需覆盖，为空则不提示
    agent_hint: str = ""
    
    def __init__(self, driver_name: str, driver_type: int):
        """
        初始化视频驱动

        Args:
            driver_name: 模型名称，如 "sora2", "ltx2", "wan22" 等
            driver_type: 模型类型，对应 ai_tools 表的 type 字段
        """
        self.driver_name = driver_name
        self.driver_type = driver_type
        self.logger = logging.getLogger(f"{__name__}.{driver_name}")

    def _apply_api_key(self, api_key: str):
        """
        运行时切换密钥（多密钥轮换时使用）。

        覆盖 self._api_key 并同步更新 self._storage（RunningHubFileStorage），
        使后续提交/查询/图床上传都使用同一密钥。
        子类若持有 self._api_key 与 self._storage（RunningHub 驱动统一风格），本方法即可生效。

        Args:
            api_key: 密钥明文
        """
        if not api_key:
            return
        if hasattr(self, '_api_key'):
            self._api_key = api_key
        storage = getattr(self, '_storage', None)
        if storage is not None and hasattr(storage, 'set_api_key'):
            storage.set_api_key(api_key)

    def _build_upstream_congested_result(self) -> Dict[str, Any]:
        """
        构造「上游并发超限 / 限流」可重试结果

        用于 RunningHub 返回 api queue limit reached / TASK_QUEUE_MAXED 等临时性拥堵错误时，
        标记任务自动延迟重试，而非直接判失败、退算力。
        调度层（visual_task._submit_new_task_with_driver）会依据 retry_reason=UPSTREAM_CONGESTED
        做不消耗用户重试次数的延迟重试（释放本地槽位 → 状态回 QUEUED → 延迟后重新提交）。
        """
        return {
            "success": False,
            "error": "上游服务繁忙，正在自动排队重试…",
            "error_type": "USER",
            "retry": True,
            "retry_reason": "UPSTREAM_CONGESTED",
        }

    @abstractmethod
    def submit_task(self, ai_tool) -> Dict[str, Any]:
        """
        提交任务到外部API
        
        Args:
            ai_tool: AITool 对象，包含任务所需的所有参数
                - prompt: 提示词
                - image_path: 图片路径（可选）
                - ratio: 视频比例
                - duration: 视频时长
                - 其他模型特定参数
        
        Returns:
            Dict[str, Any]: 返回结果字典
                成功时包含:
                    - success: True
                    - project_id: 外部API返回的任务ID
                    - message: 成功信息（可选）
                失败时包含:
                    - success: False
                    - error: 错误信息（用户可见的友好提示）
                    - error_type: 错误类型，"USER" 或 "SYSTEM"
                        - "USER": 用户可见的错误（如参数错误、业务逻辑错误）
                        - "SYSTEM": 系统级错误（如API格式错误、系统异常）
                    - error_detail: 详细错误信息（仅 error_type="SYSTEM" 时提供，用于内部排查）
                    - retry: 是否需要重试（可选，默认False）
        
        Example:
            成功:
            {
                "success": True,
                "project_id": "task_123456"
            }
            
            用户错误:
            {
                "success": False,
                "error": "网络连接异常，请稍后重试",
                "error_type": "USER",
                "retry": True
            }
            
            系统错误:
            {
                "success": False,
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": "API响应格式错误: 缺少id字段",
                "retry": False
            }
        """
        pass
    
    @abstractmethod
    def check_status(self, project_id: str) -> Dict[str, Any]:
        """
        检查任务状态
        
        Args:
            project_id: 外部API返回的任务ID
        
        Returns:
            Dict[str, Any]: 返回结果字典
                - status: 任务状态
                    - "RUNNING": 处理中
                    - "SUCCESS": 成功
                    - "FAILED": 失败
                - result_url: 结果视频URL（status为SUCCESS时必须提供）
                - error: 错误信息（status为FAILED时提供，用户可见的友好提示）
                - error_type: 错误类型（status为FAILED时提供），"USER" 或 "SYSTEM"
                    - "USER": 用户可见的错误（如业务逻辑错误）
                    - "SYSTEM": 系统级错误（如API格式错误、系统异常）
                - error_detail: 详细错误信息（仅 error_type="SYSTEM" 时提供，用于内部排查）
        
        Example:
            成功:
            {
                "status": "SUCCESS",
                "result_url": "https://example.com/video.mp4"
            }
            
            处理中:
            {
                "status": "RUNNING"
            }
            
            用户错误:
            {
                "status": "FAILED",
                "error": "图片包含真人，无法处理",
                "error_type": "USER"
            }
            
            系统错误:
            {
                "status": "FAILED",
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": "API响应格式错误: 缺少data字段"
            }
        """
        pass
    
    def _request(self, url: str, method: str = "POST", json: dict = None, headers: dict = None, timeout: float = None, **kwargs) -> dict:
        """
        统一 HTTP 请求方法（同步 requests 库）

        ⚠️ 设计说明：使用同步 requests 而非 httpx 异步，因为驱动在 scheduler 进程
        或 sync_task_executor 子进程中运行（非 FastAPI 异步上下文）。
        如果需要在异步上下文中调用，请使用 BaseAsyncDriver 的异步 _request。

        Args:
            url: 请求URL
            method: HTTP方法，默认POST
            json: 请求体（JSON格式）
            headers: 请求头

        Returns:
            dict: API响应的JSON数据

        Raises:
            requests.RequestException: 请求失败时抛出
        """
        request_context = kwargs.pop("request_context", None)

        # 记录请求日志
        request_time = datetime.now().isoformat()
        api_logger.info(f"========== API 请求开始 ==========")
        api_logger.info(f"Driver: {self.driver_name}")
        api_logger.info(f"Time: {request_time}")
        api_logger.info(f"Method: {method}")
        api_logger.info(f"URL: {url}")
        api_logger.info(f"Headers: {self._mask_sensitive_headers(headers)}")
        api_logger.info(f"Payload: {self._mask_sensitive_payload(json)}")
        if request_context:
            api_logger.info(f"Context: {self._mask_sensitive_payload(request_context)}")
        if kwargs.get('data') is not None:
            api_logger.info(f"Form Data: {self._mask_multipart_form_data(kwargs.get('data'))}")
        if kwargs.get('files') is not None:
            api_logger.info(f"Files: {self._summarize_multipart_files(kwargs.get('files'))}")
        if kwargs.get('params'):
            api_logger.info(f"Params: {kwargs['params']}")

        try:
            if timeout is None:
                timeout = getattr(self, '_timeout', None)
            # 配置里的 request_timeout 单位是毫秒，requests 要秒。仅对毫秒语义来源
            # 生效；_skip_timeout_coerce=True 的驱动（timeout.sync_request_timeout
            # 来源，纯秒语义且可能 ×2 放大）跳过换算，防 500×2=1000 被压成 1 秒。
            if not getattr(self, '_skip_timeout_coerce', False):
                timeout = coerce_http_timeout_seconds(timeout)
            response = requests.request(method, url, json=json, headers=headers, timeout=timeout, **kwargs)
            response_time = datetime.now().isoformat()

            # 记录响应日志
            api_logger.info(f"Response Time: {response_time}")
            api_logger.info(f"Status Code: {response.status_code}")
            api_logger.info(f"Response Headers: {dict(response.headers)}")

            try:
                result = response.json()
                api_logger.info(f"Response Body: {self._truncate_base64_in_response(result)}")
            except:
                result = {}
                api_logger.info(f"Response Body (raw): {response.text[:1000]}")

            api_logger.info(f"========== API 请求结束 ==========")

            try:
                response.raise_for_status()
            except requests.exceptions.HTTPError as e:
                # 保留响应体并追加到异常文本：既有驱动即使只在通用 except 中记录
                # str(e)，也不会再把内容审核、参数错误等真实原因吞成笼统系统异常。
                self._attach_upstream_http_error_details(e, response, result)
                raise
            return result

        except Exception as e:
            api_logger.error(f"Request Error: {str(e)}")
            api_logger.error(f"Traceback: {traceback.format_exc()}")
            api_logger.info(f"========== API 请求失败 ==========")
            # 将 requests 异常转换为内置异常，便于所有子类统一用 (ConnectionError, TimeoutError) 捕获
            if isinstance(e, requests.exceptions.Timeout):
                raise TimeoutError(str(e)) from e
            elif isinstance(e, requests.exceptions.ConnectionError):
                raise ConnectionError(str(e)) from e
            raise

    def _format_upstream_error_payload(self, payload: Any) -> str:
        """序列化并截断上游错误载荷，避免大型响应进入异常文本。"""
        if isinstance(payload, (dict, list)):
            payload = self._truncate_base64_in_response(payload)
            try:
                text = json.dumps(payload, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                text = str(payload)
        else:
            text = str(payload or "")
        text = text.strip()
        if len(text) > UPSTREAM_HTTP_ERROR_DETAIL_MAX_CHARS:
            return text[:UPSTREAM_HTTP_ERROR_DETAIL_MAX_CHARS] + "...[truncated]"
        return text

    def _attach_upstream_http_error_details(
        self,
        exc: requests.exceptions.HTTPError,
        response: requests.Response,
        result: Any,
    ) -> None:
        """把上游响应挂到 HTTPError，并让 str(exc) 携带安全截断后的详情。"""
        try:
            raw_text = response.text or ""
        except Exception:
            raw_text = ""
        exc.response_body = result if isinstance(result, dict) else {}
        exc.response_payload = result
        exc.response_text = raw_text[:UPSTREAM_HTTP_ERROR_DETAIL_MAX_CHARS]
        detail = self._format_upstream_error_payload(result or raw_text)
        exc.upstream_error_detail = detail
        if detail:
            exc.args = (f"{str(exc)} | 上游响应: {detail}",) + exc.args[1:]

    def _format_http_exception_detail(self, exc: Exception) -> str:
        """供驱动通用异常分支使用；兼容测试或其他层手动挂接 response_body。"""
        text = str(exc)
        detail = getattr(exc, "upstream_error_detail", "")
        if not detail:
            body = getattr(exc, "response_body", None)
            if isinstance(body, dict) and body:
                detail = self._format_upstream_error_payload(body)
        if detail and detail not in text:
            return f"{text} | 上游响应: {detail}"
        return text

    def _mask_sensitive_headers(self, headers: dict) -> dict:
        """脱敏请求头中的敏感信息"""
        if not headers:
            return {}
        masked = headers.copy()
        for key in masked:
            if key.lower() in ["authorization", "x-api-key", "api-key"]:
                value = masked[key]
                if len(value) > 20:
                    masked[key] = value[:10] + "***" + value[-4:]
                else:
                    masked[key] = "***"
        return masked

    def _mask_sensitive_payload(self, payload: dict) -> dict:
        """脱敏请求体中的敏感信息（递归处理嵌套字典）"""
        if not payload:
            return {}

        sensitive_keys = ["apikey", "api_key", "secret", "password", "token", "key"]
        masked = {}
        for key, value in payload.items():
            if key.lower() in sensitive_keys:
                str_value = str(value)
                if len(str_value) > 10:
                    masked[key] = str_value[:4] + "***" + str_value[-4:]
                else:
                    masked[key] = "***"
            elif key == "inlineData" and isinstance(value, dict):
                # Gemini API 的 inlineData 中包含 base64 图片数据，需要特殊处理
                masked_inline = {}
                for k, v in value.items():
                    if k == "data" and isinstance(v, str) and len(v) > 20:
                        masked_inline[k] = v[:20] + "...[masked]"
                    else:
                        masked_inline[k] = v
                masked[key] = masked_inline
            elif isinstance(value, dict):
                masked[key] = self._mask_sensitive_payload(value)
            elif isinstance(value, list):
                masked[key] = [
                    self._mask_sensitive_payload(item) if isinstance(item, dict) else self._mask_data_uri(item)
                    for item in value
                ]
            else:
                masked[key] = self._mask_data_uri(value)
        return masked

    def _mask_multipart_form_data(self, data: Any) -> Any:
        """脱敏 multipart/form-data 的普通字段，避免日志只显示空 Payload。"""
        if data is None:
            return {}
        if isinstance(data, dict):
            return self._mask_sensitive_payload(data)
        if isinstance(data, (list, tuple)):
            masked_items = []
            for item in data:
                try:
                    key, value = item
                except (TypeError, ValueError):
                    masked_items.append({"field": "unknown", "repr": str(type(item))})
                    continue
                masked_items.append((key, self._mask_data_uri(value)))
            return masked_items
        return self._mask_data_uri(data)

    def _summarize_multipart_files(self, files: Any) -> Any:
        """记录 multipart 文件摘要，禁止把文件二进制内容写入日志。"""
        if not files:
            return []

        if isinstance(files, dict):
            iterable = files.items()
        else:
            iterable = files

        summary = []
        for item in iterable:
            try:
                field, value = item
            except (TypeError, ValueError):
                summary.append({"field": "unknown", "repr": str(type(item))})
                continue

            filename = None
            content_type = None
            size_bytes = None
            if isinstance(value, tuple):
                if len(value) > 0:
                    filename = value[0]
                if len(value) > 1:
                    content = value[1]
                    if isinstance(content, (bytes, bytearray)):
                        size_bytes = len(content)
                    elif hasattr(content, "tell") and hasattr(content, "seek"):
                        try:
                            current = content.tell()
                            content.seek(0, 2)
                            size_bytes = content.tell()
                            content.seek(current)
                        except (OSError, ValueError):
                            size_bytes = None
                if len(value) > 2:
                    content_type = value[2]
            elif isinstance(value, (bytes, bytearray)):
                size_bytes = len(value)

            summary.append({
                "field": field,
                "filename": filename,
                "content_type": content_type,
                "size_bytes": size_bytes,
            })

        return summary

    def _mask_data_uri(self, value: Any, threshold: int = 200) -> Any:
        """
        截断超长的 base64 data URI 字符串，避免把数 MB 的 base64 写入请求日志。

        仅处理以 "data:" 开头且超过阈值长度的字符串，非 data-URI 的真实 URL/普通值原样返回。
        """
        if isinstance(value, str) and value.startswith("data:") and len(value) > threshold:
            return value[:60] + f"...[data-uri {len(value)} chars truncated]"
        return value

    def _truncate_base64_in_response(self, data: Any, max_length: int = 50) -> Any:
        """
        精简响应体中的 base64 数据和大型字段，避免日志过大

        处理 Google Gemini API 返回的图片格式:
        {"candidates": [{"content": {"parts": [{"inlineData": {"data": "base64..."}}]}}]}

        同时也处理 OpenAI 格式的 b64_json 字段
        以及 thoughtSignature 等大型字段
        """
        if isinstance(data, dict):
            result = {}
            for key, value in data.items():
                # 处理 inlineData 中的 data 字段（Gemini API 返回的图片 base64），完全不记录
                if key == "inlineData" and isinstance(value, dict):
                    result[key] = {"mimeType": value.get("mimeType", "unknown"), "data": "[base64 image data masked]"}
                # 处理可能包含 base64 数据的字段
                elif key == "data" and isinstance(value, str) and len(value) > max_length:
                    # 检查是否像 base64 数据
                    if all(c.isalnum() or c in '+/=' for c in value[:100]):
                        result[key] = f"[base64 data {len(value)} chars masked]"
                    else:
                        result[key] = value
                elif key == "b64_json" and isinstance(value, str) and len(value) > max_length:
                    result[key] = "[b64_json masked]"
                # 完全跳过 thoughtSignature 字段（nano banana 响应中的大型签名数据），不记录日志
                elif key == "thoughtSignature":
                    continue
                elif isinstance(value, dict):
                    result[key] = self._truncate_base64_in_response(value, max_length)
                elif isinstance(value, list):
                    result[key] = [self._truncate_base64_in_response(item, max_length) for item in value]
                else:
                    result[key] = value
            return result
        elif isinstance(data, list):
            return [self._truncate_base64_in_response(item, max_length) for item in data]
        else:
            return data

    @abstractmethod
    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        """
        构建创建任务的完整请求参数
        
        Args:
            ai_tool: AITool 对象
        
        Returns:
            Dict[str, Any]: 请求参数字典
                - url: 请求URL
                - method: HTTP方法（通常为POST）
                - json: 请求体（JSON格式）
                - headers: 请求头
        
        Example:
            {
                "url": "https://api.example.com/v1/videos/generations",
                "method": "POST",
                "json": {
                    "model": "sora-2-temporary",
                    "prompt": "测试提示词",
                    "aspect_ratio": "9:16"
                },
                "headers": {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer xxx"
                }
            }
        """
        pass
    
    @abstractmethod
    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        """
        构建查询任务状态的完整请求参数
        
        Args:
            project_id: 外部API返回的任务ID
        
        Returns:
            Dict[str, Any]: 请求参数字典
                - url: 请求URL
                - method: HTTP方法（GET或POST）
                - json: 请求体（可选，仅POST时需要）
                - headers: 请求头
        
        Example (GET):
            {
                "url": "https://api.example.com/v1/videos/tasks/task_123",
                "method": "GET",
                "headers": {
                    "Authorization": "Bearer xxx"
                }
            }
        
        Example (POST):
            {
                "url": "https://api.example.com/task/status",
                "method": "POST",
                "json": {
                    "apiKey": "xxx",
                    "taskId": "task_123"
                },
                "headers": {
                    "Content-Type": "application/json"
                }
            }
        """
        pass
    
    def _validate_required(self, configs: Dict[str, str]) -> None:
        """
        验证必要配置是否存在
        
        Args:
            configs: 配置字典，格式为 {"配置名称": 配置值}
        
        Raises:
            DriverConfigError: 当有配置缺失时抛出
        
        Example:
            self._validate_required({
                "Duomi API Token": self._token,
                "RunningHub API Key": self._api_key,
            })
        """
        missing = [name for name, value in configs.items() if not value]
        if missing:
            raise DriverConfigError(self.driver_name, missing)
    
    def validate_parameters(self, ai_tool) -> tuple[bool, Optional[str]]:
        """
        验证任务参数是否有效
        
        Args:
            ai_tool: AITool 对象
        
        Returns:
            tuple[bool, Optional[str]]: (是否有效, 错误信息)
        
        Note:
            子类可以重写此方法以实现特定的参数验证逻辑
        """
        # 基础验证：检查必需参数
        if not ai_tool.prompt and not ai_tool.image_path:
            return False, "缺少提示词或图片"
        
        return True, None
    
    def validate_input_compatibility(self, ai_tool) -> tuple[bool, Optional[str]]:
        """
        校验任务输入素材与该驱动的输入契约是否兼容（素材槽位能力差异，非参数合法性）

        用途：同一任务类型的多个实现方输入契约可能不同（如首尾帧双必填 vs 尾帧可选、
        有无参考视频槽）。实现方重试候选选择（select_before_finish_retry_candidate）
        与默认实现切换前调用此钩子，避免把任务切到一个必然失败/静默丢素材的实现上。

        与 validate_parameters 的区别：后者校验参数合法性（提交即失败），
        前者是驱动间能力协商（不兼容换下一个候选，不消耗失败次数）。

        Args:
            ai_tool: AITool 对象

        Returns:
            tuple[bool, Optional[str]]: (是否兼容, 不兼容原因)
            默认全部兼容；有素材槽位约束的驱动覆写。
        """
        return True, None

    def get_model_info(self) -> Dict[str, Any]:
        """
        获取模型信息

        Returns:
            Dict[str, Any]: 模型信息字典
        """
        return {
            "driver_name": self.driver_name,
            "driver_type": self.driver_type
        }
    
    # 图片模式处理函数族（按需调用，不要直接组合使用）：
    # - parse_image_mode(ai_tool): 解析 ai_tool.extra_config 中的 imageMode 字符串 → ImageMode 枚举值
    # - get_first_last_frames(ai_tool): 从 ai_tool.image_path 提取首尾帧 URL（仅 FIRST_LAST_FRAME 模式使用）
    # - get_reference_images(ai_tool): 获取 ai_tool.reference_images 关联的参考图列表（仅 MULTI_REFERENCE 模式使用）
    # - get_all_images_by_mode(ai_tool): 统一入口，根据 imageMode 自动调用上述函数组合返回所有图片

    def parse_image_mode(self, ai_tool) -> str:
        """
        从 extra_config 解析图片模式字符串

        解析 ai_tool.extra_config JSON 中的 'image_mode' 字段，
        返回对应的 ImageMode 枚举值。JSON 非法、值不是对象（数组、null 等）
        时返回默认值 'first_last_frame'，避免 list.get 抛 AttributeError
        中断提交和实现方兼容性判断。

        Args:
            ai_tool: AITool 对象，需要有 extra_config 属性

        Returns:
            str: 图片模式字符串，取值见 ImageMode 类常量
                - 'first_last_frame': 首尾帧模式（默认）
                - 'multi_reference': 多参考图模式
                - 'first_last_with_ref': 首尾帧+参考图模式
        """
        if not ai_tool.extra_config:
            return ImageMode.FIRST_LAST_FRAME
        
        try:
            config = json.loads(ai_tool.extra_config) if isinstance(ai_tool.extra_config, str) else ai_tool.extra_config
            if not isinstance(config, dict):
                self.logger.warning(
                    f"extra_config 不是对象，按默认首尾帧模式处理: {ai_tool.extra_config}"
                )
                return ImageMode.FIRST_LAST_FRAME
            return config.get('image_mode', ImageMode.FIRST_LAST_FRAME)
        except (json.JSONDecodeError, TypeError, AttributeError):
            self.logger.warning(f"无法解析 extra_config: {ai_tool.extra_config}")
            return ImageMode.FIRST_LAST_FRAME
    
    def get_first_last_frames(self, ai_tool) -> Tuple[Optional[str], Optional[str]]:
        """
        获取首尾帧图片 URL（仅 FIRST_LAST_FRAME 模式使用）

        从 ai_tool.image_path（逗号分隔的 URL 字符串）中解析首帧和尾帧。
        - 1 张图片：作为首帧，尾帧为 None
        - 2 张图片：第一张为首帧，第二张为尾帧
        - 0 张：返回 (None, None)

        Args:
            ai_tool: AITool 对象，需要有 image_path 属性（逗号分隔的图片 URL）

        Returns:
            Tuple[Optional[str], Optional[str]]: (首帧URL, 尾帧URL)
        """
        if not ai_tool.image_path:
            return None, None
        
        image_urls = [url.strip() for url in ai_tool.image_path.split(',') if url.strip()]
        
        if len(image_urls) == 0:
            return None, None
        elif len(image_urls) == 1:
            return image_urls[0], None
        else:
            return image_urls[0], image_urls[1]
    
    def get_reference_images(self, ai_tool) -> List[str]:
        """
        获取参考图 URL 列表（仅 MULTI_REFERENCE 模式使用）

        从 ai_tool.reference_images（JSON 字符串或列表）中解析参考图列表。
        解析失败时返回空列表。

        Args:
            ai_tool: AITool 对象，需要有 reference_images 属性（JSON 数组字符串或 list）

        Returns:
            List[str]: 参考图 URL 列表，无参考图时返回 []
        """
        if not ai_tool.reference_images:
            return []
        
        try:
            refs = json.loads(ai_tool.reference_images) if isinstance(ai_tool.reference_images, str) else ai_tool.reference_images
            return refs if isinstance(refs, list) else []
        except (json.JSONDecodeError, TypeError):
            self.logger.warning(f"无法解析 reference_images: {ai_tool.reference_images}")
            return []
    
    def get_all_images_by_mode(self, ai_tool) -> Dict[str, Any]:
        """
        根据图片模式获取所有图片信息（统一入口函数）

        自动根据 imageMode 调用 parse_image_mode / get_first_last_frames / get_reference_images，
        组合返回所有图片信息。子类在 submit_task 中调用此方法即可获取所需图片。

        Args:
            ai_tool: AITool 对象

        Returns:
            Dict[str, Any]: 图片信息字典
                - mode: 图片模式（str，取值见 ImageMode）
                - first_frame: 首帧 URL（可选，FIRST_LAST_FRAME 模式有值）
                - last_frame: 尾帧 URL（可选，仅首尾帧模式且有两张图时有值）
                - reference_images: 参考图 URL 列表（可选，MULTI_REFERENCE 模式有值）
        """
        mode = self.parse_image_mode(ai_tool)
        first_frame, last_frame = self.get_first_last_frames(ai_tool)
        reference_images = self.get_reference_images(ai_tool)

        return {
            'mode': mode,
            'first_frame': first_frame,
            'last_frame': last_frame,
            'reference_images': reference_images
        }

    def get_audio_path(self, ai_tool) -> Optional[str]:
        """
        获取参考音频路径

        Args:
            ai_tool: AITool 对象

        Returns:
            Optional[str]: 音频文件路径或URL，未设置时返回 None
        """
        return ai_tool.audio_path if hasattr(ai_tool, 'audio_path') else None

    def get_video_path(self, ai_tool) -> Optional[str]:
        """
        获取参考视频路径

        Args:
            ai_tool: AITool 对象

        Returns:
            Optional[str]: 视频文件路径或URL，未设置时返回 None
        """
        return ai_tool.video_path if hasattr(ai_tool, 'video_path') else None

    def ensure_public_urls(self, urls: List[str]) -> List[str]:
        """
        确保图片/媒体URL可被外部API访问，统一上传到CDN图床

        无论是本地环境还是服务器环境，都上传到CDN以确保外部API可访问。
        upload_local_images_to_cdn_sync 内部已处理：
        - 外网URL直接返回不再上传
        - 本地文件路径会上传到CDN
        - 局域网URL会下载后上传

        Args:
            urls: 图片/媒体路径列表

        Returns:
            List[str]: CDN链接列表
        """
        if not urls:
            return urls

        from utils.image_upload_utils import upload_local_images_to_cdn_sync

        self.logger.info(f"准备上传媒体到CDN图床: {urls}")
        cdn_urls = upload_local_images_to_cdn_sync(urls, self._config)
        self.logger.info(f"CDN上传完成: {cdn_urls}")
        return cdn_urls if cdn_urls else urls

    def __str__(self):
        return f"{self.__class__.__name__}(driver_name={self.driver_name}, driver_type={self.driver_type})"
    
    def __repr__(self):
        return self.__str__()
