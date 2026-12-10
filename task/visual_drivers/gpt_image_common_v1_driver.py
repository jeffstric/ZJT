"""
GPT Image 2 通用供应商 v1 版本驱动实现
基于zjt api 平台，使用 OpenAI 标准格式
支持文生图和图片编辑（图生图）

API 文档: https://platform.openai.com/docs/api-reference/images/create
"""
from typing import Dict, Any, Optional
import traceback
import base64
import json
import os
import re
import requests
from .base_video_driver import BaseVideoDriver
from config.config_util import get_config, get_dynamic_config_value
from config.unified_config import DriverImplementation
from utils.sentry_util import SentryUtil, AlertLevel
from utils.network_utils import is_local_file_path
from utils.image_upload_utils import try_map_url_to_local_file, upload_local_images_to_cdn_sync, ensure_fresh_image_url_sync
from utils.media_mapping_util import extract_local_path_from_url
from utils.project_path import get_project_root, resolve_upload_url_to_local_path
from utils.media_cache import get_cache_manager
from .exceptions import ImageExpiredError
from utils.content_moderation_error import build_user_error_from_api_error


class GptImageCommonV1Driver(BaseVideoDriver):
    """
    GPT Image 2 通用供应商 v1 版本驱动（基类）
    使用 OpenAI 标准 API 格式进行图片生成/编辑
    
    特点：
    - 同步接口，直接返回结果，无需轮询
    - 支持 base64 编码的图片输入
    - 支持图片编辑（图生图）
    
    注意：这是基类，不应该直接实例化，应该使用具体的站点类
    """

    # 尺寸映射：image_size + ratio -> OpenAI size 格式
    # 支持 1K、2K、4K 分辨率
    SIZE_MAPPING = {
        '1k': {
            '1:1': '1024x1024',
            '3:2': '1536x1024',
            '2:3': '1024x1536',
            # 官方 Image API 支持任意 16 倍数自定义尺寸（宽高比 1:3~3:1），
            # 16:9 / 9:16 使用真比例自定义尺寸，不再复用 3:2 / 2:3 预设
            '16:9': '1536x864',
            '9:16': '864x1536',
        },
        '2k': {
            '1:1': '2048x2048',
            '3:2': '2048x1152',
            '2:3': '1152x2048',
            '16:9': '2048x1152',
            '9:16': '1152x2048',
        },
        '4k': {
            '1:1': '2048x2048',
            '3:2': '3840x2160',
            '2:3': '2160x3840',
            '16:9': '3840x2160',
            '9:16': '2160x3840',
        }
    }

    # 默认模型
    DEFAULT_MODEL = "gpt-image-2-c"
    EDIT_MODEL = "gpt-image-2-c"
    DEFAULT_EDIT_COUNT = 1
    VALID_QUALITIES = {"low", "medium", "high", "auto"}
    VALID_BACKGROUNDS = {"opaque", "auto", "transparent"}
    VALID_MODERATIONS = {"low", "auto"}
    # 输出格式（OpenAI gpt-image 标准）；2.6 系列子类扩展支持 gif/svg
    VALID_OUTPUT_FORMATS = {"png", "jpeg", "webp"}
    # GIF 帧参数合法范围（上游 gpt-image-2.6：2~16 帧、单帧 20ms~2s）
    GIF_FRAME_COUNT_RANGE = (2, 16)
    GIF_FRAME_DURATION_MS_RANGE = (20, 2000)
    # GIF 帧表安全帧格边长上限（任务 158/159/160 实测）：帧表=帧格×固定网格模板
    # （9 帧 3x3、4/6 帧 4x2/2x4），受上游「帧表最长边 ≤3840 + 像素预算 ~829 万」双重
    # 限制：3x3 要求帧格 ≤960（像素），4x2 要求帧格 ≤960（边长），取 928 留余量
    # （16 的倍数；9 帧帧表 2784x2784=7.75MP，4x2 帧表 3712x1856 均可通过）
    GIF_MAX_CELL_EDGE = 928

    def __init__(self, site_id: str, impl_name: str = None):
        """
        初始化驱动（基类）

        Args:
            site_id: API 聚合站点ID（如 site_1, site_2, ... site_5）
                     对应配置 api_aggregator.site_X
            impl_name: 实现方名称，需与 IMPLEMENTATION_TO_ID 映射一致
        """
        self._site_id = site_id
        driver_name = impl_name or f"gpt_image_common_{site_id}"
        super().__init__(driver_name=driver_name, driver_type=25)

        # 从 api_aggregator.{site_id} 加载配置
        self._api_key = get_dynamic_config_value("api_aggregator", site_id, "api_key", default="")
        self._base_url = get_dynamic_config_value("api_aggregator", site_id, "base_url", default="")
        self._site_name = get_dynamic_config_value("api_aggregator", site_id, "name", default=site_id)
        # sync_request_timeout 为纯秒语义（可能 ×2 放大），跳过 coerce 的
        # ≥1000 毫秒启发式，防大秒值被误除 1000（#8）
        self._skip_timeout_coerce = True
        self._timeout = get_dynamic_config_value("timeout", "sync_request_timeout", default=300) * 2

        self._is_local = get_dynamic_config_value("server", "is_local", default=False)
        self._config = get_config()

        self._validate_required({
            f"API Aggregator {site_id} API Key": self._api_key,
            f"API Aggregator {site_id} Base URL": self._base_url,
        })

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None):
        """
        发送报警信息

        Args:
            alert_type: 报警类型
            message: 报警消息
            context: 上下文信息（可选）
        """
        SentryUtil.send_alert(
            alert_type=alert_type,
            message=message,
            level=AlertLevel.ERROR,
            context=context
        )

    def _read_local_file_as_base64(self, file_path: str) -> tuple[str, str]:
        """
        读取本地文件并转换为 base64 编码

        Args:
            file_path: 本地文件路径

        Returns:
            tuple[str, str]: (base64_data, mime_type)
        """
        try:
            ext = os.path.splitext(file_path)[1].lower()
            mime_types = {
                '.jpg': 'image/jpeg',
                '.jpeg': 'image/jpeg',
                '.png': 'image/png',
                '.gif': 'image/gif',
                '.webp': 'image/webp'
            }
            mime_type = mime_types.get(ext, 'image/jpeg')

            with open(file_path, 'rb') as f:
                file_content = f.read()
            base64_data = base64.b64encode(file_content).decode('utf-8')
            return base64_data, mime_type

        except Exception as e:
            self.logger.error(f"Failed to read local file: {file_path}, error: {str(e)}")
            raise

    def _download_image_as_base64(self, image_url: str) -> tuple[str, str]:
        """
        下载图片并转换为 base64 编码

        Args:
            image_url: 图片 URL

        Returns:
            tuple[str, str]: (base64_data, mime_type)
        """
        try:
            response = requests.get(image_url, timeout=30)
            if response.status_code in (404, 410):
                # 源文件已被清理（upload/cache 定期清理后资产仍引用旧 URL），重试无法自愈
                self.logger.warning(f"下载图片失败（源文件不存在）: {image_url}, status={response.status_code}")
                raise ImageExpiredError(
                    f"参考图片已失效（原文件可能已被清理），请重新上传或更换参考图后重试: {image_url[:80]}"
                )
            response.raise_for_status()

            content_type = response.headers.get('Content-Type', 'image/jpeg')
            if 'png' in content_type.lower():
                mime_type = 'image/png'
            elif 'gif' in content_type.lower():
                mime_type = 'image/gif'
            elif 'webp' in content_type.lower():
                mime_type = 'image/webp'
            else:
                mime_type = 'image/jpeg'

            base64_data = base64.b64encode(response.content).decode('utf-8')
            return base64_data, mime_type

        except ImageExpiredError:
            # 用户侧错误（参考图已失效），上方已记 warning，不再记笼统 error
            raise
        except Exception as e:
            self.logger.error(f"Failed to download image: {image_url}, error: {str(e)}")
            raise

    def _map_size(self, image_size: str, ratio: str) -> str:
        """
        根据分辨率和比例映射为 OpenAI size 格式

        Args:
            image_size: 分辨率，如 "1k", "2k", "4k"
            ratio: 前端传入的比例，如 "1:1", "16:9", "9:16"

        Returns:
            OpenAI size 格式
        """
        # 标准化 image_size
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
            size = size_dict.get('1:1', '1024x1024')
        
        return size

    def _resolve_local_path(self, image_path: str) -> str:
        """解析本地文件路径：/upload/ 开头的 Web 相对路径映射到项目根目录。

        前端传入的参考图常是 `/upload/location/pic/xxx.png` 这类 Web 相对路径，
        并非磁盘绝对路径（Windows 下会被当成驱动器相对路径而 FileNotFoundError）。
        仅当字面路径不存在且映射候选存在时才重映射，避免误伤真实绝对路径。
        """
        if os.path.exists(image_path):
            return image_path
        local_rel = extract_local_path_from_url(image_path)
        if local_rel:
            # 先通过统一解析器做 traversal 校验；实际映射仍基于项目根目录，
            # 兼容测试、便携部署及历史调用约定。
            resolve_upload_url_to_local_path(image_path)
            candidate = os.path.realpath(os.path.join(get_project_root(), local_rel))
            upload_root = os.path.realpath(os.path.join(get_project_root(), "upload"))
            if os.path.commonpath((candidate, upload_root)) != upload_root:
                raise ValueError("非法的上传路径")
            if os.path.exists(candidate):
                self.logger.info(f"Web相对路径映射到本地文件: {image_path} -> {candidate}")
                return candidate
        elif "/upload/" in str(image_path).replace("\\", "/"):
            # 明确拒绝伪装成本地 upload URL 的非法路径，不能回退为普通本地路径。
            resolve_upload_url_to_local_path(image_path)
        return image_path

    def _prepare_image_data(self, image_path: str) -> tuple[str, str]:
        """
        准备图片数据（本地文件或URL）

        Args:
            image_path: 图片路径或URL

        Returns:
            tuple[str, str]: (base64_data, mime_type)
        """
        if is_local_file_path(image_path):
            return self._read_local_file_as_base64(self._resolve_local_path(image_path))
        # URL：先刷新签名(自有CDN重签名/第三方探测)，再尝试本地映射，最后HTTP下载
        fresh = ensure_fresh_image_url_sync(image_path, self._config)
        local_file = try_map_url_to_local_file(fresh, self._config)
        if not local_file:
            # /upload/ 本地映射兜底（与域名无关）
            local_rel = extract_local_path_from_url(fresh)
            if local_rel:
                candidate = self._resolve_local_path(fresh)
                if os.path.exists(candidate):
                    local_file = candidate
        if local_file:
            self.logger.info(f"URL映射到本地文件: {image_path} -> {local_file}")
            return self._read_local_file_as_base64(local_file)
        self.logger.info(f"通过HTTP下载图片: {fresh}")
        return self._download_image_as_base64(fresh)

    def _prepare_image_file(self, image_path: str) -> tuple[bytes, str, str]:
        """
        准备图片文件用于 multipart/form-data 上传

        Args:
            image_path: 图片路径或URL

        Returns:
            tuple[bytes, str, str]: (文件内容, 文件名, MIME类型)
        """
        # 确定实际文件路径
        if is_local_file_path(image_path):
            actual_path = self._resolve_local_path(image_path)
            self.logger.info(f"准备上传本地文件: {actual_path}")
        else:
            # URL：先刷新签名(自有CDN重签名/第三方探测)，再尝试本地映射
            fresh = ensure_fresh_image_url_sync(image_path, self._config)
            local_file = try_map_url_to_local_file(fresh, self._config)
            if not local_file:
                # /upload/ 本地映射兜底（与域名无关）
                local_rel = extract_local_path_from_url(fresh)
                if local_rel:
                    candidate = self._resolve_local_path(fresh)
                    if os.path.exists(candidate):
                        local_file = candidate
            if local_file:
                actual_path = local_file
                self.logger.info(f"URL映射到本地文件: {image_path} -> {local_file}")
            else:
                # 下载远程图片（用 fresh URL）
                self.logger.info(f"下载远程图片用于上传: {fresh}")
                response = requests.get(fresh, timeout=30)
                if response.status_code in (404, 410):
                    # 参考图源文件已被清理（如 upload/cache 定期清理后资产仍引用旧 URL），
                    # 重试无法自愈：按用户侧错误处理，提示重新上传，不触发系统告警
                    self.logger.warning(f"准备图片文件失败（源文件不存在）: {fresh}, status={response.status_code}")
                    raise ImageExpiredError(
                        f"参考图片已失效（原文件可能已被清理），请重新上传或更换参考图后重试: {fresh[:80]}"
                    )
                response.raise_for_status()

                # 从 URL 提取文件名
                from urllib.parse import urlparse
                parsed = urlparse(fresh)
                filename = os.path.basename(parsed.path) or "image.png"

                # 从 Content-Type 获取 MIME 类型
                content_type = response.headers.get('Content-Type', 'image/png')
                if 'jpeg' in content_type or 'jpg' in content_type:
                    mime_type = 'image/jpeg'
                elif 'webp' in content_type:
                    mime_type = 'image/webp'
                else:
                    mime_type = 'image/png'

                return response.content, filename, mime_type

        # 读取本地文件
        ext = os.path.splitext(actual_path)[1].lower()
        mime_types = {
            '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg',
            '.png': 'image/png',
            '.gif': 'image/gif',
            '.webp': 'image/webp'
        }
        mime_type = mime_types.get(ext, 'image/png')
        filename = os.path.basename(actual_path)

        with open(actual_path, 'rb') as f:
            file_content = f.read()

        return file_content, filename, mime_type

    def _parse_extra_config(self, ai_tool) -> Dict[str, Any]:
        """
        解析 AITool.extra_config，兼容 JSON 字符串和字典。
        """
        extra_config = getattr(ai_tool, 'extra_config', None)
        if not extra_config:
            return {}

        if isinstance(extra_config, dict):
            return extra_config

        try:
            config = json.loads(extra_config)
            return config if isinstance(config, dict) else {}
        except (json.JSONDecodeError, TypeError):
            self.logger.warning(f"无法解析 extra_config: {extra_config}")
            return {}

    def _get_edit_count(self, config: Dict[str, Any]) -> str:
        """
        获取图片编辑生成数量，API 要求 1 到 10。
        """
        raw_count = config.get("n", self.DEFAULT_EDIT_COUNT)
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            self.logger.warning(f"无效的 n 值: {raw_count}，使用默认值 {self.DEFAULT_EDIT_COUNT}")
            count = self.DEFAULT_EDIT_COUNT

        if count < 1 or count > 10:
            self.logger.warning(f"n 值超出范围: {count}，使用默认值 {self.DEFAULT_EDIT_COUNT}")
            count = self.DEFAULT_EDIT_COUNT

        return str(count)

    def _append_optional_form_value(
        self,
        form_data: Dict[str, Any],
        config: Dict[str, Any],
        key: str,
        valid_values: set[str],
    ) -> None:
        value = config.get(key)
        if not value:
            return

        value = str(value)
        if value in valid_values:
            form_data[key] = value
        else:
            self.logger.warning(f"无效的 {key} 值: {value}，有效值: {valid_values}，已忽略")

    def _append_output_format(self, form_data: Dict[str, Any], config: Dict[str, Any]) -> None:
        """
        追加 output_format 字段：值小写化、jpg 归一为 jpeg，仅透传合法值。
        文生图（JSON body）与图片编辑（multipart 表单）共用。
        """
        value = config.get("output_format")
        if not value:
            return

        value = str(value).strip().lower()
        if value == "jpg":
            value = "jpeg"
        if value in self.VALID_OUTPUT_FORMATS:
            form_data["output_format"] = value
        else:
            self.logger.warning(
                f"无效的 output_format 值: {value}，有效值: {self.VALID_OUTPUT_FORMATS}，已忽略"
            )

    def _append_gif_frame_params(self, payload: Dict[str, Any], config: Dict[str, Any]) -> None:
        """
        GIF 帧参数透传（frame_count / frame_duration_ms，转 int），仅在 gif 输出时生效。

        上游默认 9 帧拼帧表（如 3x3），1K 尺寸下帧表 3072x3072 超出像素预算直接 400
        （任务 158 事故），必须把帧数控制权交给调用方；非 gif 格式忽略这两个参数。
        """
        if payload.get("output_format") != "gif":
            return

        ranges = (
            ("frame_count", *self.GIF_FRAME_COUNT_RANGE),
            ("frame_duration_ms", *self.GIF_FRAME_DURATION_MS_RANGE),
        )
        for key, lo, hi in ranges:
            raw = config.get(key)
            if raw is None or raw == "":
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                self.logger.warning(f"无效的 {key} 值: {raw}，已忽略")
                continue
            if lo <= value <= hi:
                payload[key] = value
            else:
                self.logger.warning(f"{key} 值超出范围: {value}（合法 {lo}~{hi}），已忽略")

    def _clamp_size_for_gif(self, size: str, output_format: Optional[str]) -> str:
        """
        GIF 帧表安全帧格收敛（仅 gif 生效）：帧格任一边超 GIF_MAX_CELL_EDGE 时，
        按最长边等比缩小并对齐 16 的倍数（上游尺寸约束），保持宽高比。

        帧表由帧格 × 固定网格模板拼成（9 帧 3x3、4/6 帧 4x2/2x4），受上游
        「帧表最长边 ≤3840 + 像素预算 ~829 万」双重限制（任务 158/159/160 实测：
        1K/1024 帧格下 9 帧超像素预算、4/6 帧超长边，全部 400）。
        """
        if output_format != "gif":
            return size
        try:
            w_str, h_str = str(size).lower().split("x", 1)
            w, h = int(w_str), int(h_str)
        except (ValueError, AttributeError):
            return size
        if w <= self.GIF_MAX_CELL_EDGE and h <= self.GIF_MAX_CELL_EDGE:
            return size

        scale = self.GIF_MAX_CELL_EDGE / max(w, h)
        new_w = max(16, int(w * scale) // 16 * 16)
        new_h = max(16, int(h * scale) // 16 * 16)
        adjusted = f"{new_w}x{new_h}"
        if adjusted != size:
            self.logger.warning(
                f"GIF 帧表尺寸限制：帧格 {size} 等比缩小为 {adjusted}（安全边长 ≤{self.GIF_MAX_CELL_EDGE}）"
            )
        return adjusted

    def _build_edit_form_data(self, ai_tool, size: str) -> Dict[str, Any]:
        """
        构建 /v1/images/edits 表单字段。
        """
        config = self._parse_extra_config(ai_tool)
        form_data = {
            "prompt": ai_tool.prompt or "",
            "model": str(config.get("model") or self.EDIT_MODEL),
            "n": self._get_edit_count(config),
            "size": size,
        }

        self._append_optional_form_value(form_data, config, "quality", self.VALID_QUALITIES)
        self._append_optional_form_value(form_data, config, "background", self.VALID_BACKGROUNDS)
        # moderation 默认 low：与 t2i（build_create_request）对齐。i2i edit
        # 此前仅在 extra_config 显式配置时才带该参数，缺失时走网关默认 auto
        # （最严判）——真人风角色参考图+人物名触发「内容审核未通过」大面积
        # 拒绝（2026-11-14 第2集 10 镜仅场景参考图镜 1 例通过，其余 9 例全灭；
        # 同批 11-08 底图+缺角色参考图镜 6/7 通过）。extra_config 显式配置
        # auto 可覆盖此默认。
        moderation_value = str(config.get("moderation") or "").strip()
        if moderation_value in self.VALID_MODERATIONS:
            form_data["moderation"] = moderation_value
        else:
            form_data["moderation"] = "low"
        self._append_output_format(form_data, config)

        return form_data

    def _build_edit_files(self, image_paths: list[str], config: Dict[str, Any]) -> list[tuple[str, tuple[str, bytes, str]]]:
        """
        构建 /v1/images/edits multipart 文件字段。
        """
        files = []
        image_field = "image[]" if len(image_paths) > 1 else "image"
        for i, img_path in enumerate(image_paths):
            try:
                file_content, filename, mime_type = self._prepare_image_file(img_path)
                files.append((image_field, (filename, file_content, mime_type)))
                self.logger.info(f"已准备上传图片 [{i+1}/{len(image_paths)}]: {filename}")
            except Exception as e:
                self.logger.error(f"准备图片文件失败: {img_path}, error: {str(e)}")
                raise

        mask_path = config.get("mask")
        if mask_path:
            file_content, filename, mime_type = self._prepare_image_file(str(mask_path))
            files.append(("mask", (filename, file_content, mime_type)))
            self.logger.info(f"已准备上传遮罩图片: {filename}")

        return files

    def _warn_if_response_size_mismatch(self, request_params: Dict[str, Any], result: Dict[str, Any]) -> None:
        expected_size = (request_params.get("request_context") or {}).get("mapped_size")
        actual_size = result.get("size") if isinstance(result, dict) else None
        if expected_size and actual_size and actual_size != expected_size:
            self.logger.warning(
                "GPT Image 2 返回尺寸与请求尺寸不一致: expected_size=%s, response_size=%s, context=%s",
                expected_size,
                actual_size,
                request_params.get("request_context"),
            )

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        """
        创建 GPT Image 任务的完整请求参数

        Args:
            ai_tool: AITool 对象

        Returns:
            Dict[str, Any]: 请求参数字典
        """
        # 获取分辨率和比例
        image_size = getattr(ai_tool, 'image_size', None) or '1k'
        ratio = ai_tool.ratio or '1:1'
        
        # 映射到 OpenAI size 格式
        size = self._map_size(image_size, ratio)

        # 构建请求体（仅用于文生图，不包含 image 字段）
        # moderation=low：与 i2i edit 表单对齐（_build_edit_form_data 会读
        # extra_config.moderation）；t2i 此前缺失该参数走网关默认 auto，
        # 内容审核最严——分镜2 的文生图连续被「内容审核未通过」拒绝而 i2i
        # 同 prompt 正常（task 384-389 vs 290），即此差异所致（2026-11-04）。
        payload = {
            "model": self.DEFAULT_MODEL,
            "prompt": ai_tool.prompt or "",
            "n": 1,
            "size": size,
            "moderation": "low",
        }

        # 透传 extra_config 中的可选参数（quality / output_format，
        # 如 gpt-image-2.6 的 xhigh/max 质量档与 gif/svg 输出格式）
        config = self._parse_extra_config(ai_tool)
        self._append_optional_form_value(payload, config, "quality", self.VALID_QUALITIES)
        self._append_output_format(payload, config)
        self._append_gif_frame_params(payload, config)
        # GIF 帧表尺寸限制：帧格超出安全边长时等比缩小（仅 gif 生效，保持比例、16 的倍数）
        payload["size"] = self._clamp_size_for_gif(payload["size"], payload.get("output_format"))

        return {
            "url": f"{self._base_url}/v1/images/generations",
            "method": "POST",
            "json": payload,
            "headers": {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {self._api_key}"
            },
            "request_context": {
                "mode": "create",
                "ratio": ratio,
                "image_size": image_size,
                "mapped_size": payload["size"],
            },
        }

    def build_edit_request(self, ai_tool) -> Dict[str, Any]:
        """
        构建图片编辑请求参数（multipart/form-data 格式）

        Args:
            ai_tool: AITool 对象
                - prompt: 文本描述
                - image_path: 输入图片路径（支持多张，逗号分隔）
                - ratio: 图片比例
                - image_size: 图片分辨率

        Returns:
            Dict[str, Any]: 请求参数字典，包含 files 和 data
        """
        # 获取分辨率和比例
        image_size = getattr(ai_tool, 'image_size', None) or '1k'
        ratio = ai_tool.ratio or '1:1'
        size = self._map_size(image_size, ratio)

        # 解析图片路径列表
        image_paths = [path.strip() for path in ai_tool.image_path.split(',') if path.strip()]
        if not image_paths:
            raise ValueError("图片编辑模式需要至少一张输入图片")

        config = self._parse_extra_config(ai_tool)
        files = self._build_edit_files(image_paths, config)
        form_data = self._build_edit_form_data(ai_tool, size)

        return {
            "url": f"{self._base_url}/v1/images/edits",
            "method": "POST",
            "files": files,
            "data": form_data,
            "headers": {
                "Accept": "application/json",
                "Authorization": f"Bearer {self._api_key}"
            },
            "request_context": {
                "mode": "edit",
                "ratio": ratio,
                "image_size": image_size,
                "mapped_size": size,
                "image_count": len(image_paths),
            },
        }

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        """
        构建查询任务状态的完整请求参数

        注意：这是同步接口，此方法仅用于接口兼容
        """
        return {
            "url": "",
            "method": "GET",
            "json": None,
            "headers": {}
        }

    def _truncate_response_for_log(self, response: dict, max_b64_length: int = 100) -> dict:
        """
        截断响应中的 base64 数据用于日志输出，避免日志过长

        Args:
            response: API 响应
            max_b64_length: base64 数据最大显示长度

        Returns:
            截断后的响应副本
        """
        import copy
        truncated = copy.deepcopy(response)
        
        # 处理 data 数组或对象中的 b64_json
        if "data" in truncated and isinstance(truncated["data"], list):
            for item in truncated["data"]:
                if isinstance(item, dict) and "b64_json" in item:
                    b64_data = item["b64_json"]
                    if isinstance(b64_data, str) and len(b64_data) > max_b64_length:
                        item["b64_json"] = f"{b64_data[:max_b64_length]}...[truncated {len(b64_data)} chars]"
        elif "data" in truncated and isinstance(truncated["data"], dict):
            b64_data = truncated["data"].get("b64_json")
            if isinstance(b64_data, str) and len(b64_data) > max_b64_length:
                truncated["data"]["b64_json"] = f"{b64_data[:max_b64_length]}...[truncated {len(b64_data)} chars]"
        
        return truncated

    @staticmethod
    def _sniff_base64_image_mime(b64_data: str) -> str:
        """
        通过 base64 前缀的字节魔数识别图片 MIME 类型。

        images/generations 的 b64_json 响应不携带格式信息，gpt-image-2.6
        支持 gif/svg 输出后无法靠字段区分真实格式，按字节签名识别，
        识别失败回退 png（保持历史行为）。
        """
        try:
            prefix_b64 = b64_data[:44]
            prefix_b64 += "=" * (-len(prefix_b64) % 4)
            prefix = base64.b64decode(prefix_b64)
        except Exception:
            return "image/png"
        if prefix.startswith(b"\x89PNG"):
            return "image/png"
        if prefix.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if prefix.startswith(b"GIF8"):
            return "image/gif"
        if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
            return "image/webp"
        if prefix.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
            return "image/svg+xml"
        return "image/png"

    def _wrap_b64_as_data_url(self, b64_data: str) -> str:
        """将 b64_json 包装为带真实 MIME 的 data URL（按魔数识别格式）。"""
        return f"data:{self._sniff_base64_image_mime(b64_data)};base64,{b64_data}"

    @staticmethod
    def _friendly_api_error(error_info: Any) -> Optional[str]:
        """
        对已知参数类上游错误给出可操作的中文提示（上游 raw message 为英文）。

        目前覆盖：GIF 帧表超出像素预算（openlux/gpt-image-2.6，任务 158 事故）。
        """
        if not isinstance(error_info, dict):
            return None
        message = str(error_info.get("message") or "").lower()
        if "pixel budget" in message or "no supported sheet" in message:
            return (
                "GIF 帧表尺寸超出上游限制：帧表由帧拼图而成，需同时满足"
                "「最长边 ≤ 3840」与像素预算（实测 1K 下 9 帧帧表 3072x3072 超预算、"
                "4/6 帧帧表 4096x2048 超边长）。请先改用 2 帧，或降低分辨率后重试"
            )
        return None

    def _extract_image_from_response(self, response: dict) -> Optional[str]:
        """
        从 OpenAI API 响应中提取图片 URL 或 base64 数据

        支持三种格式：
        1. images/generations 格式：{ "data": [{ "url": "..." }] }
        2. yunwu edits 格式：{ "data": { "b64_json": "..." } }
        3. chat completions 格式：{ "choices": [{ "message": { "content": "..." } }] }

        Args:
            response: API 响应

        Returns:
            Optional[str]: 图片 URL 或 data URL
        """
        try:
            # 1. 尝试处理 images/generations 格式
            data = response.get("data", [])
            if data and isinstance(data, dict):
                if data.get("url"):
                    return data["url"]
                if "b64_json" in data:
                    return self._wrap_b64_as_data_url(data["b64_json"])

            if data and isinstance(data, list) and len(data) > 0:
                first_item = data[0]
                if isinstance(first_item, dict):
                    # 优先获取 url 字段（需非空，部分 API 会返回 url=""）
                    if first_item.get("url"):
                        return first_item["url"]
                    # 其次获取 b64_json 字段
                    if "b64_json" in first_item:
                        return self._wrap_b64_as_data_url(first_item["b64_json"])

            # 2. 尝试处理 chat completions 格式
            choices = response.get("choices", [])
            if choices and isinstance(choices, list) and len(choices) > 0:
                first_choice = choices[0]
                if isinstance(first_choice, dict):
                    message = first_choice.get("message", {})
                    if isinstance(message, dict):
                        content = message.get("content", "")
                        if content:
                            # content 可能包含图片 URL 或 base64 数据
                            if isinstance(content, str):
                                if content.startswith("http"):
                                    return content
                                elif content.startswith("data:"):
                                    return content
                                else:
                                    # 可能是 markdown 格式的图片链接
                                    import re
                                    url_match = re.search(r'!\[.*?\]\((.*?)\)', content)
                                    if url_match:
                                        return url_match.group(1)
                                    # 直接返回 content（可能是 URL）
                                    return content

            return None

        except Exception as e:
            self.logger.error(f"Failed to extract image from response: {str(e)}")
            return None

    def _save_base64_to_cache(self, data_url: str, task_id: str) -> Optional[str]:
        """
        将 data URL (base64) 保存到本地缓存

        Args:
            data_url: data URL 格式的数据
            task_id: 任务ID

        Returns:
            本地URL路径，失败返回None
        """
        try:
            cache_manager = get_cache_manager()
            return cache_manager.save_data_url_to_cache(data_url, int(task_id))
        except Exception as e:
            self.logger.error(f"保存 base64 到缓存失败: {str(e)}")
            return None

    def submit_task(self, ai_tool) -> Dict[str, Any]:
        """
        提交 GPT Image 2 图片生成/编辑任务

        注意：这是同步接口，会直接返回结果

        Args:
            ai_tool: AITool 对象
                - prompt: 提示词
                - ratio: 图片比例
                - image_path: 输入图片路径（可选，用于图片编辑）

        Returns:
            Dict[str, Any]: 提交结果
        """
        try:
            # 判断是文生图还是图片编辑
            is_edit_mode = bool(ai_tool.image_path and ai_tool.image_path.strip())
            mode_str = "图片编辑" if is_edit_mode else "文生图"
            self.logger.info(f"Submitting GPT Image 2 task ({mode_str}): prompt='{ai_tool.prompt[:50] if ai_tool.prompt else ''}...', ratio={ai_tool.ratio}")

            # 根据模式构建请求参数
            if is_edit_mode:
                # 图片编辑模式：使用 multipart/form-data
                request_params = self.build_edit_request(ai_tool)
            else:
                # 文生图模式：使用 JSON
                request_params = self.build_create_request(ai_tool)

            # 调用 API（同步接口）
            try:
                result = self._request(timeout=self._timeout, **request_params)
            except Exception as network_error:
                # 捕获所有网络相关异常（包括 requests.exceptions.ReadTimeout, ConnectionError 等）
                error_str = str(network_error).lower()
                if "timeout" in error_str or "connection" in error_str or "timed out" in error_str:
                    self.logger.warning(f"Network error during GPT Image 2 task submission: {str(network_error)}")
                    return {
                        "success": False,
                        "error": "网络连接异常，请稍后重试",
                        "error_type": "USER",
                        "retry": True
                    }
                # 其他异常重新抛出
                raise

            # 截断 base64 数据后输出日志
            truncated_result = self._truncate_response_for_log(result)
            self.logger.info(f"GPT Image 2 API response: {truncated_result}")
            self._warn_if_response_size_mismatch(request_params, result)

            # 检查是否有错误
            if "error" in result:
                error_info = result.get("error", {})
                error_msg = error_info.get("message", "未知错误") if isinstance(error_info, dict) else str(error_info)
                user_error = self._friendly_api_error(error_info) or \
                    build_user_error_from_api_error(error_info, fallback_prefix="任务提交失败")
                self.logger.warning(f"GPT Image 2 API returned error: {error_msg} -> {user_error}")
                return {
                    "success": False,
                    "error": user_error,
                    "error_type": "USER",
                    "retry": False
                }

            # 提取图片
            image_data = self._extract_image_from_response(result)
            if not image_data:
                self._send_alert(
                    alert_type="INVALID_RESPONSE_FORMAT",
                    message="GPT Image 2 API 未返回图片数据",
                    context={
                        "api": "images/generations",
                        "response_keys": list(result.keys()) if isinstance(result, dict) else str(type(result)),
                        "ai_tool_id": ai_tool.id
                    }
                )
                return {
                    "success": False,
                    "error": "服务异常，图片生成失败",
                    "error_type": "SYSTEM",
                    "error_detail": "API 未返回图片数据",
                    "retry": False
                }

            # 如果是 data URL (base64)，保存到本地缓存
            result_url = image_data
            if image_data.startswith("data:"):
                cached_url = self._save_base64_to_cache(image_data, str(ai_tool.id))
                if not cached_url:
                    self.logger.error(f"保存 base64 到缓存失败")
                    return {
                        "success": False,
                        "error": "服务异常，图片保存失败",
                        "error_type": "SYSTEM",
                        "error_detail": "无法保存生成的图片到缓存",
                        "retry": False
                    }
                result_url = cached_url

            # 同步接口：直接返回成功结果
            return {
                "success": True,
                "sync_mode": True,
                "result_url": result_url
            }

        except ImageExpiredError as e:
            # 第三方图床签名过期，无法恢复：友好提示用户重新上传
            self.logger.warning(f"输入图片已过期: {str(e)}")
            return {
                "success": False,
                "error": str(e),
                "error_type": "USER",
                "retry": False
            }

        except Exception as e:
            self.logger.error(f"Unexpected exception in GPT Image 2 submit_task: {str(e)}")
            self.logger.error(traceback.format_exc())

            # HTTP 4xx/5xx 时响应体已挂到异常上（base_video_driver._request），
            # 优先解析其中的业务错误（内容审核/额度不足等），避免被笼统的"服务异常"掩盖
            response_body = getattr(e, "response_body", None)
            http_error_info = response_body.get("error") if isinstance(response_body, dict) else None
            if http_error_info:
                user_error = self._friendly_api_error(http_error_info) or \
                    build_user_error_from_api_error(http_error_info, fallback_prefix="任务提交失败")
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

        注意：这是同步接口，此方法仅用于接口兼容

        Args:
            project_id: 任务ID

        Returns:
            Dict[str, Any]: 状态检查结果
        """
        return {
            "status": "SUCCESS",
            "message": "同步接口已完成"
        }


# ============ 具体站点实现类 ============

class GptImageCommonSite0V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 0 v1 版本驱动

    固定YWAPI官方站点，base_url为 https://yw.perseids.cn
    对应配置 api_aggregator.site_0
    """

    def __init__(self):
        super().__init__(site_id="site_0", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE0_V1)


class GptImageCommonSite1V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 1 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_1", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE1_V1)


class GptImageCommonSite2V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 2 v1 版本驱动

    针对 comfly.chat 反代站点，复用基类的 /v1/images/edits 表单格式。
    """

    def __init__(self):
        super().__init__(site_id="site_2", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE2_V1)

    def build_edit_request(self, ai_tool) -> Dict[str, Any]:
        return super().build_edit_request(ai_tool)


class GptImageCommonSite3V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 3 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_3", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE3_V1)


class GptImageCommonSite4V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 4 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_4", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE4_V1)


class GptImageCommonSite5V1Driver(GptImageCommonV1Driver):
    """GPT Image Common Site 5 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_5", impl_name=DriverImplementation.GPT_IMAGE_COMMON_SITE5_V1)


# ============ GPT Image 2.5 具体站点实现类（仅上游模型名不同，每个模型对应一个站点实现方） ============

class GptImage25CommonSunburstV1Driver(GptImageCommonV1Driver):
    """GPT Image 2.5（sunburst）通用供应商驱动基类，复用 OpenAI 标准格式，仅替换上游模型名"""

    DEFAULT_MODEL = "gpt-image-2.5-sunburst"
    EDIT_MODEL = "gpt-image-2.5-sunburst"


class GptImage25CommonFlareV1Driver(GptImageCommonV1Driver):
    """GPT Image 2.5（flare）通用供应商驱动基类，复用 OpenAI 标准格式，仅替换上游模型名"""

    DEFAULT_MODEL = "gpt-image-2.5-flare"
    EDIT_MODEL = "gpt-image-2.5-flare"


class GptImage25CommonSunburstSite0V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 0 v1 版本驱动（固定YWAPI官方站点）"""

    def __init__(self):
        super().__init__(site_id="site_0", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1)


class GptImage25CommonSunburstSite1V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 1 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_1", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1)


class GptImage25CommonSunburstSite2V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 2 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_2", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1)


class GptImage25CommonSunburstSite3V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 3 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_3", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1)


class GptImage25CommonSunburstSite4V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 4 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_4", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1)


class GptImage25CommonSunburstSite5V1Driver(GptImage25CommonSunburstV1Driver):
    """GPT Image 2.5 Sunburst Site 5 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_5", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1)


class GptImage25CommonFlareSite0V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 0 v1 版本驱动（固定YWAPI官方站点）"""

    def __init__(self):
        super().__init__(site_id="site_0", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1)


class GptImage25CommonFlareSite1V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 1 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_1", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1)


class GptImage25CommonFlareSite2V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 2 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_2", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1)


class GptImage25CommonFlareSite3V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 3 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_3", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1)


class GptImage25CommonFlareSite4V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 4 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_4", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1)


class GptImage25CommonFlareSite5V1Driver(GptImage25CommonFlareV1Driver):
    """GPT Image 2.5 Flare Site 5 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_5", impl_name=DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1)


# ============ GPT Image 2.6 具体站点实现类（与 2.5 同构：仅上游模型名不同，每个模型对应一个站点实现方） ============

class GptImage26CommonSunburstV1Driver(GptImageCommonV1Driver):
    """GPT Image 2.6（sunburst）通用供应商驱动基类，复用 OpenAI 标准格式，仅替换上游模型名

    2.6 系列接口扩展（openlux 文档）：quality 支持 xhigh/max；
    output_format 在 png/jpeg/webp 基础上扩展支持 gif/svg（flare 定位快速 GIF 帧）。
    """

    DEFAULT_MODEL = "gpt-image-2.6-sunburst"
    EDIT_MODEL = "gpt-image-2.6-sunburst"
    VALID_QUALITIES = GptImageCommonV1Driver.VALID_QUALITIES | {"xhigh", "max"}
    VALID_OUTPUT_FORMATS = GptImageCommonV1Driver.VALID_OUTPUT_FORMATS | {"gif", "svg"}


class GptImage26CommonFlareV1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6（flare）通用供应商驱动基类，与 Sunburst 仅上游模型名不同"""

    DEFAULT_MODEL = "gpt-image-2.6-flare"
    EDIT_MODEL = "gpt-image-2.6-flare"


class GptImage26CommonSunburstSite0V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 0 v1 版本驱动（固定YWAPI官方站点）"""

    def __init__(self):
        super().__init__(site_id="site_0", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1)


class GptImage26CommonSunburstSite1V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 1 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_1", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1)


class GptImage26CommonSunburstSite2V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 2 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_2", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1)


class GptImage26CommonSunburstSite3V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 3 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_3", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1)


class GptImage26CommonSunburstSite4V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 4 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_4", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1)


class GptImage26CommonSunburstSite5V1Driver(GptImage26CommonSunburstV1Driver):
    """GPT Image 2.6 Sunburst Site 5 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_5", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1)


class GptImage26CommonFlareSite0V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 0 v1 版本驱动（固定YWAPI官方站点）"""

    def __init__(self):
        super().__init__(site_id="site_0", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1)


class GptImage26CommonFlareSite1V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 1 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_1", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1)


class GptImage26CommonFlareSite2V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 2 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_2", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1)


class GptImage26CommonFlareSite3V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 3 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_3", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1)


class GptImage26CommonFlareSite4V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 4 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_4", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1)


class GptImage26CommonFlareSite5V1Driver(GptImage26CommonFlareV1Driver):
    """GPT Image 2.6 Flare Site 5 v1 版本驱动"""

    def __init__(self):
        super().__init__(site_id="site_5", impl_name=DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1)
