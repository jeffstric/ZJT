"""
GPT Image 2 多米供应商 v1 版本驱动实现
支持文生图任务，基于多米 API 平台
"""
from typing import Dict, Any, Optional
import traceback
from .base_video_driver import BaseVideoDriver, request_never_reached_upstream
from config.config_util import get_config, get_dynamic_config_value
from utils.sentry_util import SentryUtil, AlertLevel
from utils.content_moderation_error import build_user_error_from_api_error


class GptImageDuomiV1Driver(BaseVideoDriver):
    """
    GPT Image 2 多米供应商 v1 版本驱动
    支持文生图任务
    """

    agent_hint = "提示词长度请控制在5000字符以内，超出将被API拒绝。请精简描述，避免冗余。"

    # 尺寸映射：image_size + ratio -> 显式像素（宽x高）
    # 多米 API 约束：宽高均需被 16 整除，单边范围 [16, 3840]，
    # 像素预算 655,360 <= 宽x高 <= 8,294,400。
    SIZE_MAPPING = {
        '1k': {
            '1:1': '1024x1024',
            '3:2': '1536x1024',
            '2:3': '1024x1536',
            '16:9': '1280x720',
            '9:16': '720x1280',
        },
        '2k': {
            '1:1': '2048x2048',
            '3:2': '2048x1360',
            '2:3': '1360x2048',
            '16:9': '2048x1152',
            '9:16': '1152x2048',
        },
        '4k': {
            '1:1': '2880x2880',
            '3:2': '3520x2352',
            '2:3': '2352x3520',
            '16:9': '3840x2160',
            '9:16': '2160x3840',
        },
    }

    # 默认模型
    DEFAULT_MODEL = "gpt-image-2"

    def __init__(self, driver_type: int = 25):
        super().__init__(driver_name="duomi_gpt_image_v1", driver_type=driver_type)

        # 加载配置
        self._token = get_dynamic_config_value("duomi", "token", default="")
        self._base_url = "https://duomiapi.com"
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)

        # 是否为本地环境
        self._is_local = get_dynamic_config_value("server", "is_local", default=False)
        self._config = get_config()

        self._validate_required({
            "Duomi API Token": self._token,
        })

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None):
        """
        发送报警信息

        Args:
            alert_type: 报警类型，如 "INVALID_RESPONSE_FORMAT", "UNEXPECTED_EXCEPTION"
            message: 报警消息
            context: 上下文信息（可选）
        """
        SentryUtil.send_alert(
            alert_type=alert_type,
            message=message,
            level=AlertLevel.ERROR,
            context=context
        )

    def _extract_business_error(self, result: Any) -> Optional[tuple]:
        """
        识别多米的业务错误响应，如密钥不正确/额度不足等

        多米网关的错误响应结构固定为：
        {
            "code": 403,
            "data": null,
            "exec_time": 0.1,
            "ip": "...",
            "msg": "请求密钥KEY不正确！"
        }

        结构有效（code+msg 齐全），不应误判为响应格式错误触发
        INVALID_RESPONSE_FORMAT 报警（配置类问题不是代码 bug，Sentry 降噪）；
        错误消息透传给用户。成功响应以 'id' 字段为准，先于本方法判定，
        不会落到这里。

        Returns:
            Optional[tuple]: (错误描述, 是否致命)；
            401/403 认证类为致命（重试无意义），其余 code 视为瞬态；
            非业务错误（真正的格式异常）返回 None
        """
        if not isinstance(result, dict) or 'id' in result:
            return None
        msg = result.get('msg')
        code = result.get('code')
        if msg and code is not None:
            # 403/401 类密钥错误补充配置指引，且重试无意义
            if code in (401, 403):
                return f"{msg}（code={code}），请检查 duomi.token 配置", True
            return f"多米API错误(code={code}): {msg}", False
        return None

    def _validate_submit_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """
        验证 submit_task API 响应格式

        Args:
            result: API 响应结果

        Returns:
            tuple[bool, Optional[str]]: (是否有效, 错误信息)

        期望的正确响应格式:
        {
            "id": "task_123456789",
            "state": "pending",
            ...
        }
        """
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"

        if "id" not in result:
            return False, f"响应缺少 'id' 字段，实际字段: {list(result.keys())}"

        return True, None

    def _validate_status_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """
        验证 check_status API 响应格式

        Args:
            result: API 响应结果

        Returns:
            tuple[bool, Optional[str]]: (是否有效, 错误信息)

        期望的正确响应格式:
        {
            "id": "task_123",
            "state": "succeeded",
            "data": {
                "images": [{"url": "...", "file_name": "..."}]
            },
            ...
        }
        """
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"

        if "id" not in result:
            return False, f"响应缺少 'id' 字段，实际字段: {list(result.keys())}"

        if "state" not in result:
            return False, f"响应缺少 'state' 字段，实际字段: {list(result.keys())}"

        return True, None

    def _map_size(self, image_size: str, ratio: str) -> str:
        """
        根据分辨率档位和比例映射为多米 API 的显式像素尺寸

        Args:
            image_size: 分辨率档位，如 "1k", "2k", "4k"（大小写不敏感）
            ratio: 前端传入的比例，如 "1:1", "16:9", "9:16"

        Returns:
            显式像素尺寸（宽x高），满足多米约束：宽高被 16 整除、
            单边 [16, 3840]、像素预算 [655360, 8294400]
        """
        # 标准化 image_size（宫格链路传入的是 "2K"/"4K" 大写）
        image_size = (image_size or '1k').lower()

        # 获取对应分辨率的映射
        size_dict = self.SIZE_MAPPING.get(image_size)
        if not size_dict:
            self.logger.warning(f"未知的分辨率 '{image_size}'，使用默认分辨率 1k")
            size_dict = self.SIZE_MAPPING['1k']

        # 获取对应比例的尺寸
        size = size_dict.get(ratio)
        if not size:
            self.logger.warning(f"未知的比例 '{ratio}'，使用默认比例 1:1")
            size = size_dict['1:1']

        return size

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        """
        构建创建 GPT Image 2 任务的完整请求参数

        Args:
            ai_tool: AITool 对象
                - prompt: 提示词
                - ratio: 图片比例（支持 1:1, 2:3, 3:2, 16:9, 9:16）
                - image_size: 分辨率档位（支持 1k/2k/4k，大小写不敏感）

        Returns:
            Dict[str, Any]: 请求参数字典
        """
        # 准备图片URL列表 - 支持参考图（可选）
        image_urls = None
        if ai_tool.image_path:
            image_urls = ai_tool.image_path.split(',') if ',' in ai_tool.image_path else [ai_tool.image_path]

        # 上传图片到CDN图床，确保外部API可访问
        if image_urls:
            image_urls = self.ensure_public_urls(image_urls)

        # 映射为显式像素尺寸（多米支持自定义 宽x高，2K/4K 需显式指定像素）
        api_size = self._map_size(ai_tool.image_size, ai_tool.ratio or "1:1")

        payload = {
            "model": self.DEFAULT_MODEL,
            "prompt": ai_tool.prompt,
            "size": api_size,
            # moderation=low：duomi 网关内容审核按 auto 最严判，纯文字构图指令
            # 的分镜（人物蹲坐修南瓜灯）多次被「内容审核未通过」误拒（task
            # 384-404 连续 8 次），i2i 带参考图同 prompt 正常——与
            # gpt_image_common_v1_driver 的 edit 表单对齐降低误拒率（2026-11-04）。
            "moderation": "low",
        }

        # 添加参考图（如果有）
        if image_urls:
            payload["image"] = image_urls

        return {
            "url": f"{self._base_url}/v1/images/generations?async=true",
            "method": "POST",
            "json": payload,
            "headers": {
                "Content-Type": "application/json",
                "Authorization": self._token
            }
        }

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        """
        构建查询 GPT Image 2 任务状态的完整请求参数

        Args:
            project_id: 任务ID

        Returns:
            Dict[str, Any]: 请求参数字典
        """
        return {
            "url": f"{self._base_url}/v1/tasks/{project_id}",
            "method": "GET",
            "json": None,
            "headers": {
                "Authorization": self._token
            }
        }

    def submit_task(self, ai_tool) -> Dict[str, Any]:
        """
        提交 GPT Image 2 图片生成任务

        Args:
            ai_tool: AITool 对象
                - prompt: 提示词
                - ratio: 图片比例（支持 1:1, 2:3, 3:2, 16:9, 9:16）
                - image_size: 分辨率档位（支持 1k/2k/4k，大小写不敏感）
                - image_path: 输入图片路径（可选，作为参考图）

        Returns:
            Dict[str, Any]: 提交结果
        """
        try:
            self.logger.info(f"Submitting GPT Image 2 task: prompt='{ai_tool.prompt[:50]}...', ratio={ai_tool.ratio}")

            # 构建请求参数
            request_params = self.build_create_request(ai_tool)

            # 调用统一请求方法
            try:
                result = self._request(**request_params)
            except (ConnectionError, TimeoutError) as network_error:
                # 网络异常，允许重试
                self.logger.warning(f"Network error during GPT Image 2 task submission: {str(network_error)}")
                submit_failure = {
                    "success": False,
                    "error": "网络连接异常，请稍后重试",
                    "error_type": "USER",
                    "retry": True
                }
                # 建连阶段就失败（DNS 解析失败/连接被拒/连接超时）：请求确定没到上游。
                # 调度器据此对该类提交失败单独计数，到数即判失败并可切换实现方，
                # 不再空耗 max_retry_count 的轮询预算。读超时等「可能已送达」的不标记。
                if request_never_reached_upstream(network_error):
                    submit_failure["request_sent"] = False
                return submit_failure

            self.logger.info(f"GPT Image 2 API response: {result}")

            # 多米业务错误（密钥不正确/额度不足等）：结构有效，转用户错误
            # 不报警（修复前被 _validate_submit_response 误判为格式错误，
            # 每次密钥失效都触发 INVALID_RESPONSE_FORMAT Sentry 报警）
            biz = self._extract_business_error(result)
            if biz:
                biz_error, is_fatal = biz
                self.logger.warning(f"Duomi GPT Image 2 业务错误: {biz_error}")
                return {
                    "success": False,
                    "error": biz_error,
                    "error_type": "USER",
                    "retry": not is_fatal
                }

            # 验证响应格式
            is_valid, validation_error = self._validate_submit_response(result)
            if not is_valid:
                # 格式错误，发送报警，不重试
                self._send_alert(
                    alert_type="INVALID_RESPONSE_FORMAT",
                    message=f"GPT Image 2 submit_task 响应格式错误: {validation_error}",
                    context={
                        "api": "create_image",
                        "response": result,
                        "ai_tool_id": ai_tool.id
                    }
                )
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": f"API响应格式错误: {validation_error}",
                    "retry": False
                }

            task_id = result.get("id")
            if not task_id:
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": "GPT Image 2 API未返回任务ID",
                    "retry": False
                }

            return {
                "success": True,
                "project_id": task_id
            }

        except Exception as e:
            # 非网络异常，发送报警，不重试
            self.logger.error(f"Unexpected exception in GPT Image 2 submit_task: {str(e)}")
            self.logger.error(traceback.format_exc())

            # HTTP 4xx/5xx 时响应体已挂到异常上（base_video_driver._request），
            # 优先解析其中的业务错误（内容审核/额度不足等），避免被笼统的"服务异常"掩盖
            response_body = getattr(e, "response_body", None)
            http_error_info = response_body.get("error") if isinstance(response_body, dict) else None
            if http_error_info:
                user_error = build_user_error_from_api_error(http_error_info, fallback_prefix="任务提交失败")
                self.logger.warning(f"GPT Image 2 API HTTP error: {http_error_info} -> {user_error}")
                return {
                    "success": False,
                    "error": user_error,
                    "error_type": "USER",
                    "retry": False
                }

            self._send_alert(
                alert_type="UNEXPECTED_EXCEPTION",
                message=f"GPT Image 2 submit_task 发生未预期异常: {str(e)}",
                context={
                    "exception": str(e),
                    "traceback": traceback.format_exc(),
                    "ai_tool_id": ai_tool.id
                }
            )

            return {
                "success": False,
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": f"未预期异常: {str(e)}",
                "retry": False
            }

    def check_status(self, project_id: str) -> Dict[str, Any]:
        """
        检查 GPT Image 2 任务状态

        Args:
            project_id: 任务ID

        Returns:
            Dict[str, Any]: 状态检查结果
        """
        try:
            self.logger.info(f"Checking GPT Image 2 task status: project_id={project_id}")

            # 构建请求参数并调用统一请求方法
            request_params = self.build_check_query(project_id)

            try:
                raw_result = self._request(**request_params)
            except (ConnectionError, TimeoutError) as network_error:
                # 网络异常，允许重试
                self.logger.warning(f"Network error during GPT Image 2 status check: {str(network_error)}")
                return {
                    "status": "RUNNING",
                    "message": "网络连接异常，稍后将重试"
                }

            self.logger.info(f"GPT Image 2 status API response: {raw_result}")

            # 多米业务错误（密钥被撤销/欠费等运行期失效）：结构有效，不报警
            # 401/403 认证类判 FAILED（重试无意义）；其余 code 视为瞬态继续轮询
            biz = self._extract_business_error(raw_result)
            if biz:
                biz_error, is_fatal = biz
                self.logger.warning(f"Duomi GPT Image 2 轮询业务错误: {biz_error}")
                if is_fatal:
                    return {
                        "status": "FAILED",
                        "error": biz_error,
                        "error_type": "USER"
                    }
                return {
                    "status": "RUNNING",
                    "message": "上游返回业务错误，稍后继续轮询"
                }

            # 验证响应格式
            is_valid, validation_error = self._validate_status_response(raw_result)
            if not is_valid:
                # 格式错误，发送报警
                self._send_alert(
                    alert_type="INVALID_RESPONSE_FORMAT",
                    message=f"GPT Image 2 check_status 响应格式错误: {validation_error}",
                    context={
                        "api": "get_task_status",
                        "response": raw_result,
                        "project_id": project_id
                    }
                )
                return {
                    "status": "FAILED",
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": f"API响应格式错误: {validation_error}"
                }

            # 解析状态
            state = raw_result.get("state", "")

            if state == "succeeded":
                # 成功，获取图片URL
                data = raw_result.get("data", {})
                images = data.get("images", [])
                if images and len(images) > 0:
                    media_url = images[0].get("url")
                    return {
                        "status": "SUCCESS",
                        "result_url": media_url
                    }
                else:
                    return {
                        "status": "FAILED",
                        "error": "任务成功但未返回图片URL",
                        "error_type": "SYSTEM"
                    }
            elif state == "error":
                # 失败：透传上游失败原因（若有），内容审核特征由下游 _normalize_failure_reason 统一归一
                upstream_message = raw_result.get("message") or ""
                error_text = f"图片生成失败: {upstream_message}" if upstream_message else "图片生成失败"
                return {
                    "status": "FAILED",
                    "error": error_text,
                    "error_type": "USER"
                }
            elif state in ["pending", "running"]:
                # 处理中
                return {
                    "status": "RUNNING",
                    "message": "任务处理中..."
                }
            else:
                # 未知状态
                self.logger.warning(f"Unknown state: {state}")
                return {
                    "status": "RUNNING",
                    "message": "任务处理中..."
                }

        except Exception as e:
            # 非网络异常，发送报警
            self.logger.error(f"Unexpected exception in GPT Image 2 check_status: {str(e)}")
            self.logger.error(traceback.format_exc())

            self._send_alert(
                alert_type="UNEXPECTED_EXCEPTION",
                message=f"GPT Image 2 check_status 发生未预期异常: {str(e)}",
                context={
                    "exception": str(e),
                    "traceback": traceback.format_exc(),
                    "project_id": project_id
                }
            )

            return {
                "status": "FAILED",
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": f"未预期异常: {str(e)}"
            }
