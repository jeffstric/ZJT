"""
Pipeline 驱动工厂
根据 step_type 创建对应的 pipeline 驱动实例。
"""
import json
import logging
from typing import Optional, List, Dict, Any

from model import PipelineStepType, PipelineStepModel, PipelineStage, AIToolsModel
from config.config_util import get_dynamic_config_value
from config.constant import (
    H3_PROMPT_OPTIMIZE_VARIANT_KF_REF,
    H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
    KLING_PROMPT_MODE_MULTI_REFERENCE,
    KLING_PROMPT_MODE_TEXT,
)
from config.unified_config import (
    UnifiedConfigRegistry,
    get_implementation_id,
    get_implementation_name,
    DriverKey,
    SEEDANCE_FACE_MASK_DRIVER_KEYS,
)

from .base_pipeline_driver import BasePipelineDriver
from .face_mask_driver import FaceMaskPipelineDriver
from .image_face_mask_driver import ImageFaceMaskPipelineDriver
from .implementation_retry_driver import ImplementationRetryPipelineDriver
from .storyboard_grid_split_driver import StoryboardGridSplitPipelineDriver
from .h3_prompt_optimize_driver import H3PromptOptimizePipelineDriver
from .kling_prompt_optimize_driver import KlingPromptOptimizePipelineDriver
from .kling_prompt_optimize_util import build_kling_prompt_context
from .h3_prompt_optimize_util import (
    assign_h3_keyframe_ref_pictures,
    parse_extra_config,
    resolve_h3_prompt_variant,
    resolve_h3_reference_asset_counts,
    split_media_paths,
)

logger = logging.getLogger(__name__)


def resolve_face_mask_reference_whitelist(
    extra_config: Any,
    key: Optional[str] = None,
) -> Optional[set]:
    """从 ai_tools.extra_config 解析「允许参与人脸遮盖的参考图 URL 白名单」。

    参考生视频的参考图混合角色/场景/道具/画风等类型，人脸遮盖只对角色参考图
    有意义；提交方把角色参考图 URL 列表写入 extra_config[key]。

    返回语义：
    - 键存在且为列表 → URL 集合（可能为空集：明确声明没有参考图需要遮盖）
    - 键不存在 / extra_config 非法 → None（调用方保持旧行为：全部参考图遮盖）
    """
    from config.constant import FaceMaskPromptConstants
    if key is None:
        key = FaceMaskPromptConstants.REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY
    if not extra_config:
        return None
    try:
        parsed = json.loads(extra_config) if isinstance(extra_config, str) else extra_config
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict) or key not in parsed:
        return None
    value = parsed.get(key)
    if not isinstance(value, list):
        return None
    return {str(item).strip() for item in value if str(item or '').strip()}

# 驱动注册表
_DRIVER_MAP = {
    PipelineStepType.FACE_MASK: FaceMaskPipelineDriver,
    PipelineStepType.IMAGE_FACE_MASK: ImageFaceMaskPipelineDriver,
    PipelineStepType.IMPLEMENTATION_RETRY: ImplementationRetryPipelineDriver,
    PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT: StoryboardGridSplitPipelineDriver,
    PipelineStepType.H3_PROMPT_OPTIMIZE: H3PromptOptimizePipelineDriver,
    PipelineStepType.KLING_PROMPT_OPTIMIZE: KlingPromptOptimizePipelineDriver,
}


class PipelineDriverFactory:
    """Pipeline 驱动工厂"""

    # 走人脸遮盖预处理的 Seedance 任务 DriverKey（单一来源：config/unified_config.py）
    _SEEDANCE_FACE_MASK_KEYS = SEEDANCE_FACE_MASK_DRIVER_KEYS

    # 走 H3 提示词优化（param_prepare）的任务 DriverKey：
    # 图生视频（I2VA/FL2VA）+ 参考生视频（Ref2VA）+ 首帧参考混合（KFRef）
    _H3_PROMPT_OPTIMIZE_KEYS = {
        DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO,
        DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO,
        DriverKey.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO,
    }
    _KLING_PROMPT_OPTIMIZE_KEYS = {DriverKey.KLING_4_5_PREVIEW}

    @staticmethod
    def create_driver(step_type: str) -> Optional[BasePipelineDriver]:
        """
        根据 step_type 创建驱动实例

        Args:
            step_type: 步骤类型（如 'face_mask', 'implementation_retry'）

        Returns:
            驱动实例，未找到返回 None
        """
        driver_class = _DRIVER_MAP.get(step_type)
        if driver_class:
            return driver_class()
        logger.warning(f"Unknown pipeline step type: {step_type}")
        return None

    # ==================== param_prepare 步骤创建规则 ====================

    # 需要人脸遮盖的任务类型（Seedance 2.0 带视频输入）
    # key 为 UnifiedTaskConfig.key，value 为步骤配置
    _PARAM_PREPARE_RULES = {
        DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO: {
            'condition': lambda ai_tool: bool(getattr(ai_tool, 'video_path', None)),
            'steps': [
                {
                    'step_type': PipelineStepType.FACE_MASK,
                    'params_fn': lambda ai_tool: {'video_path': ai_tool.video_path}
                }
            ]
        },
        DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO: {
            'condition': lambda ai_tool: bool(getattr(ai_tool, 'video_path', None)),
            'steps': [
                {
                    'step_type': PipelineStepType.FACE_MASK,
                    'params_fn': lambda ai_tool: {'video_path': ai_tool.video_path}
                }
            ]
        },
    }

    @staticmethod
    def _split_paths(value: Any) -> List[str]:
        """解析逗号分隔路径，过滤空值。"""
        if not value:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return []

    @classmethod
    def _get_reference_images(cls, ai_tool) -> List[str]:
        """解析 ai_tool.reference_images，兼容 JSON 数组和逗号分隔字符串。"""
        raw_value = getattr(ai_tool, 'reference_images', None)
        if not raw_value:
            return []
        if isinstance(raw_value, list):
            return cls._split_paths(raw_value)
        if isinstance(raw_value, str):
            try:
                parsed = json.loads(raw_value)
                if isinstance(parsed, list):
                    return cls._split_paths(parsed)
            except json.JSONDecodeError:
                return cls._split_paths(raw_value)
        return []

    @classmethod
    def _build_seedance_param_prepare_steps(cls, ai_tool) -> List[Dict[str, Any]]:
        """根据 Seedance 输入构建图片/视频人脸遮盖预处理步骤配置。

        受 pipeline.seedance_face_mask_enabled 总开关控制，关闭后图片和视频遮盖步骤均不创建。
        """
        step_configs: List[Dict[str, Any]] = []

        face_mask_enabled = get_dynamic_config_value(
            'pipeline',
            'seedance_face_mask_enabled',
            default=True
        )
        if not face_mask_enabled:
            return step_configs

        from config.constant import FaceMaskPromptConstants
        reference_whitelist = resolve_face_mask_reference_whitelist(
            getattr(ai_tool, 'extra_config', None),
            key=FaceMaskPromptConstants.REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY,
        )

        for video_path in cls._split_paths(getattr(ai_tool, 'video_path', None)):
            step_configs.append({
                'step_type': PipelineStepType.FACE_MASK,
                'params': {'video_path': video_path},
                'target': video_path,
            })

        for idx, image_path in enumerate(cls._split_paths(getattr(ai_tool, 'image_path', None))):
            step_configs.append({
                'step_type': PipelineStepType.IMAGE_FACE_MASK,
                'params': {
                    'image_path': image_path,
                    'field': 'image_path',
                    'index': idx,
                },
                'target': image_path,
            })

        whitelist_hits = 0
        for idx, image_path in enumerate(cls._get_reference_images(ai_tool)):
            # 参考图遮盖白名单：仅角色参考图需要人脸处理；白名单缺失时保持旧行为（全量遮盖）
            if reference_whitelist is not None and image_path not in reference_whitelist:
                continue
            whitelist_hits += 1
            step_configs.append({
                'step_type': PipelineStepType.IMAGE_FACE_MASK,
                'params': {
                    'image_path': image_path,
                    'field': 'reference_images',
                    'index': idx,
                },
                'target': image_path,
            })

        # 白名单非空但零命中：两侧 URL 写法不一致（host/编码/尾斜杠）时全部
        # 参考图会静默跳过遮盖，真人脸素材将以未遮盖状态提交网关——必须可见
        if reference_whitelist and whitelist_hits == 0:
            references = cls._get_reference_images(ai_tool)
            logger.warning(
                "[face-mask] 参考图白名单非空但零命中，参考图均未做人脸遮盖。"
                "ai_tool_id=%s 白名单(%d)=%s 参考图(%d)=%s",
                getattr(ai_tool, 'id', None),
                len(reference_whitelist),
                sorted(reference_whitelist)[:5],
                len(references),
                list(references)[:5],
            )

        return step_configs

    @classmethod
    def is_h3_prompt_optimize_key(cls, task_key: Optional[str]) -> bool:
        """UnifiedTaskConfig.key 是否走 H3 提示词优化（I2VA/FL2VA、Ref2VA、KFRef）。"""
        return bool(task_key) and task_key in cls._H3_PROMPT_OPTIMIZE_KEYS

    @classmethod
    def is_h3_prompt_optimize_type(cls, ai_tool_type: int) -> bool:
        """任务类型是否走 MiniMax H3 提示词优化（I2VA/FL2VA、Ref2VA、KFRef）。"""
        task_config = UnifiedConfigRegistry.get_by_id(ai_tool_type)
        return bool(task_config and cls.is_h3_prompt_optimize_key(task_config.key))

    @staticmethod
    def is_h3_prompt_optimize_enabled() -> bool:
        """H3 提示词优化总开关（pipeline.h3_prompt_optimize_enabled，默认 True）。"""
        return bool(get_dynamic_config_value(
            "pipeline",
            "h3_prompt_optimize_enabled",
            default=True,
        ))

    @classmethod
    def is_kling_prompt_optimize_key(cls, task_key: Optional[str]) -> bool:
        return bool(task_key) and task_key in cls._KLING_PROMPT_OPTIMIZE_KEYS

    @classmethod
    def is_prompt_optimize_key(cls, task_key: Optional[str]) -> bool:
        return cls.is_h3_prompt_optimize_key(task_key) or cls.is_kling_prompt_optimize_key(task_key)

    @classmethod
    def is_kling_prompt_optimize_type(cls, ai_tool_type: int) -> bool:
        task_config = UnifiedConfigRegistry.get_by_id(ai_tool_type)
        return bool(task_config and cls.is_kling_prompt_optimize_key(task_config.key))

    @staticmethod
    def is_kling_prompt_optimize_enabled() -> bool:
        return bool(get_dynamic_config_value(
            "pipeline",
            "kling_prompt_optimize_enabled",
            default=True,
        ))

    @classmethod
    def is_prompt_optimize_enabled(cls, ai_tool_type: int) -> bool:
        if cls.is_h3_prompt_optimize_type(ai_tool_type):
            return cls.is_h3_prompt_optimize_enabled()
        if cls.is_kling_prompt_optimize_type(ai_tool_type):
            return cls.is_kling_prompt_optimize_enabled()
        return False

    @classmethod
    def build_kling_prompt_optimize_step_configs(
        cls,
        ai_tool,
        chat_model: Optional[str] = None,
        chat_vendor_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        if not cls.is_kling_prompt_optimize_enabled():
            return []
        original_prompt = str(getattr(ai_tool, "prompt", None) or "")
        context = build_kling_prompt_context(ai_tool)
        if not original_prompt.strip() and context["mode"] in (
            KLING_PROMPT_MODE_TEXT, KLING_PROMPT_MODE_MULTI_REFERENCE,
        ):
            return []
        params: Dict[str, Any] = {
            "original_prompt": original_prompt,
            "duration": getattr(ai_tool, "duration", None) or 5,
            "context": context,
        }
        if chat_model:
            params["chat_model"] = str(chat_model)
        if chat_vendor_id:
            try:
                params["chat_vendor_id"] = int(chat_vendor_id)
            except (TypeError, ValueError):
                pass
        return [{
            "step_type": PipelineStepType.KLING_PROMPT_OPTIMIZE,
            "params": params,
            "target": params["context"]["mode"],
        }]

    @classmethod
    def build_prompt_optimize_step_configs(
        cls,
        ai_tool,
        chat_model: Optional[str] = None,
        chat_vendor_id: Optional[int] = None,
        task_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if cls.is_kling_prompt_optimize_key(task_key):
            return cls.build_kling_prompt_optimize_step_configs(
                ai_tool, chat_model=chat_model, chat_vendor_id=chat_vendor_id,
            )
        return cls.build_h3_prompt_optimize_step_configs(
            ai_tool, chat_model=chat_model, chat_vendor_id=chat_vendor_id, task_key=task_key,
        )

    @classmethod
    def build_h3_prompt_optimize_step_configs(
        cls,
        ai_tool,
        chat_model: Optional[str] = None,
        chat_vendor_id: Optional[int] = None,
        task_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """MiniMax H3 提交前的提示词优化步骤配置（图生视频 I2VA/FL2VA、参考生视频 Ref2VA）。

        纯函数式：只读 ai_tool 属性 + 查 config，不开数据库连接，可安全在事务内调用。
        chat_model / chat_vendor_id 用于把调用方解析到的对话模型透传给驱动做密钥回退。
        task_key 为 UnifiedTaskConfig.key，参考生视频据此判定 Ref2VA 变体。
        """
        if not cls.is_h3_prompt_optimize_enabled():
            return []
        variant = resolve_h3_prompt_variant(ai_tool, task_key=task_key)
        if not variant:
            return []
        original = getattr(ai_tool, "prompt", None) or ""
        duration = getattr(ai_tool, "duration", None) or 5
        params: Dict[str, Any] = {
            "variant": variant,
            "original_prompt": original,
            "duration": duration,
        }
        if variant in (H3_PROMPT_OPTIMIZE_VARIANT_REF2VA, H3_PROMPT_OPTIMIZE_VARIANT_KF_REF):
            # 参考资产计数。Ref2VA 用来声明 <picture_N>/<video_N>/<audio_N>；
            # KFRef 用来决定 summary 前缀里要不要写 audio reference。
            params["ref_counts"] = resolve_h3_reference_asset_counts(ai_tool)
        if variant == H3_PROMPT_OPTIMIZE_VARIANT_KF_REF:
            # 槽位按提交原文里的「图N是首帧/尾帧」计算。此时 prompt 还没被优化改写。
            params["keyframe_slots"] = assign_h3_keyframe_ref_pictures(
                split_media_paths(getattr(ai_tool, "reference_images", None)),
                original,
            )
            # 分镜画面构成（生成分镜图所用提示词）：说话人绑定句的外观/站位原料。
            # 提交方写入 extra_config.image_prompt_note（分镜直连路径）；批量/画布
            # 链路暂不携带，优化指令自动降级用原文+图例锚定。
            _note = str(parse_extra_config(ai_tool).get("image_prompt_note") or "").strip()
            if _note:
                params["image_prompt_note"] = _note
        if chat_model:
            params["chat_model"] = str(chat_model)
        if chat_vendor_id:
            try:
                params["chat_vendor_id"] = int(chat_vendor_id)
            except (TypeError, ValueError):
                pass
        return [{
            "step_type": PipelineStepType.H3_PROMPT_OPTIMIZE,
            "params": params,
            "target": variant,
        }]

    @classmethod
    def is_seedance_face_mask_type(cls, ai_tool_type: int) -> bool:
        """判断某任务类型（TaskTypeId）是否属于走 param_prepare 人脸遮盖的 Seedance 模型。

        供 server.py 等外部入口查询，避免各处重复维护 Seedance 模型清单。
        """
        task_config = UnifiedConfigRegistry.get_by_id(ai_tool_type)
        return bool(task_config and task_config.key in cls._SEEDANCE_FACE_MASK_KEYS)

    @classmethod
    def create_param_prepare_steps(
        cls,
        ai_tool_id: int,
        ai_tool_type: int
    ) -> List[int]:
        """
        根据任务类型自动创建 param_prepare 步骤

        Args:
            ai_tool_id: ai_tools.id
            ai_tool_type: ai_tools.type（任务类型 ID）

        Returns:
            创建的步骤 ID 列表，无步骤则返回空列表
        """
        task_config = UnifiedConfigRegistry.get_by_id(ai_tool_type)
        if not task_config:
            return []

        rule = cls._PARAM_PREPARE_RULES.get(task_config.key)
        is_seedance_face_mask = task_config.key in cls._SEEDANCE_FACE_MASK_KEYS
        is_h3_prompt_optimize = task_config.key in cls._H3_PROMPT_OPTIMIZE_KEYS
        is_kling_prompt_optimize = task_config.key in cls._KLING_PROMPT_OPTIMIZE_KEYS
        if not rule and not is_seedance_face_mask and not is_h3_prompt_optimize and not is_kling_prompt_optimize:
            return []

        # 获取 ai_tool 对象用于条件判断
        ai_tool = AIToolsModel.get_by_id(ai_tool_id)
        if not ai_tool:
            return []

        if is_seedance_face_mask:
            step_configs = cls._build_seedance_param_prepare_steps(ai_tool)
        elif is_h3_prompt_optimize:
            step_configs = cls.build_h3_prompt_optimize_step_configs(ai_tool, task_key=task_config.key)
        elif is_kling_prompt_optimize:
            step_configs = cls.build_kling_prompt_optimize_step_configs(ai_tool)
        elif rule and rule['condition'](ai_tool):
            step_configs = [
                {
                    'step_type': step_cfg['step_type'],
                    'params': step_cfg['params_fn'](ai_tool) if step_cfg.get('params_fn') else None,
                    'target': None,
                }
                for step_cfg in rule['steps']
            ]
        else:
            return []

        # 创建步骤
        step_ids = []
        for idx, step_cfg in enumerate(step_configs):
            step_id = PipelineStepModel.create(
                ai_tool_id=ai_tool_id,
                stage=PipelineStage.PARAM_PREPARE,
                step_type=step_cfg['step_type'],
                step_order=idx,
                params=step_cfg.get('params'),
                target=step_cfg.get('target')
            )
            step_ids.append(step_id)

        if step_ids:
            logger.info(
                f"Created {len(step_ids)} param_prepare steps for ai_tool {ai_tool_id} "
                f"(type={task_config.key}): {step_ids}"
            )

        return step_ids

    # ==================== before_finish 步骤创建 ====================

    # 最大重试次数（替代实现方数量上限）
    _MAX_RETRY_IMPLEMENTATIONS = 3

    @classmethod
    def _resolve_retry_price_tolerance(cls, user_id) -> Optional[int]:
        """读用户级「自动替换实现方价格差异上限」偏好（user_preferences.retry_price_tolerance）。

        Returns:
            threshold 百分比整数（100 表示最多贵一倍）；未开启 / 未设置 / 值非法 /
            读取异常时返回 None（不过滤，保持旧行为）
        """
        if not user_id:
            return None
        try:
            from model.user_preferences import (
                PREF_TYPE_RETRY_PRICE_TOLERANCE,
                UserPreferencesModel,
            )
            from config.constant import (
                PREF_WORLD_ID_GLOBAL,
                RETRY_PRICE_TOLERANCE_MIN_PERCENT,
                RETRY_PRICE_TOLERANCE_MAX_PERCENT,
            )
            pref = UserPreferencesModel.get(
                str(user_id), PREF_WORLD_ID_GLOBAL, PREF_TYPE_RETRY_PRICE_TOLERANCE,
            )
            value = pref.get_value() if pref else None
            if not isinstance(value, dict) or not value.get("enabled"):
                return None
            threshold = value.get("threshold")
            if not isinstance(threshold, int) or isinstance(threshold, bool):
                return None
            if not (RETRY_PRICE_TOLERANCE_MIN_PERCENT <= threshold <= RETRY_PRICE_TOLERANCE_MAX_PERCENT):
                return None
            return threshold
        except Exception as e:
            logger.warning(f"Failed to resolve retry price tolerance for user {user_id}: {e}")
            return None

    @classmethod
    def _retry_impl_power(cls, impl_name: str, ai_tool, ai_tool_type: int) -> int:
        """按任务实际计费口径（同时长/同修饰符上下文）计算实现方算力；失败返回 0。"""
        try:
            from utils.computing_power import (
                build_context_from_task_record,
                get_computing_power_for_task,
            )
            context = build_context_from_task_record(ai_tool)
            return get_computing_power_for_task(
                ai_tool_type,
                duration=getattr(ai_tool, "duration", None),
                implementation=impl_name,
                context=context,
            ) or 0
        except Exception as e:
            logger.warning(f"Failed to compute retry power for implementation {impl_name}: {e}")
            return 0

    @classmethod
    def _resolve_retry_baseline_power(
        cls, ai_tool, ai_tool_type: int, failed_implementation: int,
    ) -> int:
        """价格差异基准 = 任务首次提交所用实现方的算力。

        ai_tools.implementation 会被重试改写，基准必须锚定首次尝试记录
        （implementation_attempts 中 attempt_number 最小一条），否则多轮重试
        基准会越漂越贵；无首次记录时回退当前失败实现方。基准解析不出或
        算力为 0 时返回 0，调用方据此不过滤（价格数据缺失不阻断重试）。
        """
        baseline_impl_id = None
        try:
            from model.implementation_attempts import ImplementationAttemptModel
            baseline_impl_id = ImplementationAttemptModel.get_first_attempt_implementation(ai_tool.id)
        except Exception as e:
            logger.warning(f"Failed to get first attempt implementation for ai_tool {ai_tool.id}: {e}")
        if not baseline_impl_id:
            baseline_impl_id = failed_implementation
        if not baseline_impl_id:
            return 0
        baseline_impl_name = get_implementation_name(baseline_impl_id)
        if not baseline_impl_name or baseline_impl_name == 'unknown':
            return 0
        return cls._retry_impl_power(baseline_impl_name, ai_tool, ai_tool_type)

    @classmethod
    def select_before_finish_retry_candidate(
        cls,
        ai_tool_id: int,
        ai_tool_type: int,
        failed_implementation: int,
        failure_reason: str,
        user_id=None,
    ) -> Optional[Dict[str, Any]]:
        """选择唯一备用实现方并返回步骤定义；不写数据库。"""
        task_config = UnifiedConfigRegistry.get_by_id(ai_tool_type)
        if not task_config or not task_config.implementations:
            return None

        failed_impl_name = get_implementation_name(failed_implementation)

        # 收集替代实现方：按 sort_order 优先级从头遍历，跳过已尝试过的（包括当前失败的）
        impl_list = [impl['name'] for impl in task_config._get_implementations_info()]

        # 获取该 ai_tool 历史上已尝试过的所有实现方及已消耗备用额度
        attempted_ids = set()
        retry_count = 0
        try:
            from model.implementation_attempts import ImplementationAttemptModel
            attempted_ids = ImplementationAttemptModel.get_attempted_implementations(ai_tool_id)
            retry_count = ImplementationAttemptModel.get_retry_implementation_count(ai_tool_id)
        except Exception as e:
            logger.warning(f"Failed to get attempted implementations for ai_tool {ai_tool_id}: {e}")

        if retry_count >= cls._MAX_RETRY_IMPLEMENTATIONS:
            logger.info(
                f"Retry implementation budget exhausted for ai_tool {ai_tool_id}: "
                f"used={retry_count}, max={cls._MAX_RETRY_IMPLEMENTATIONS}"
            )
            return None

        attempted_names = {get_implementation_name(i) for i in attempted_ids}
        attempted_names.discard(None)
        attempted_names.discard('unknown')
        if failed_impl_name:
            attempted_names.add(failed_impl_name)  # 确保当前失败的也被跳过

        selected_impl = None
        # 输入契约兼容校验需要任务的素材输入（同一任务类型的实现方素材槽位能力可能不同，
        # 如首尾帧双必填 vs 尾帧可选；不校验会把任务切到必然 USER 失败/静默丢素材的实现上）
        ai_tool_for_compat = None
        try:
            ai_tool_for_compat = AIToolsModel.get_by_id(ai_tool_id)
        except Exception as e:
            logger.warning(f"Failed to load ai_tool {ai_tool_id} for compatibility check: {e}")

        # 用户级价格差异上限：开启后候选算力相对基准（首次提交所用实现方）超出
        # threshold% 的直接跳过；偏好未开启或基准算力不可得（0）时不过滤
        price_tolerance = cls._resolve_retry_price_tolerance(user_id)
        baseline_power = 0
        if price_tolerance is not None and ai_tool_for_compat is not None:
            baseline_power = cls._resolve_retry_baseline_power(
                ai_tool_for_compat, ai_tool_type, failed_implementation,
            )
            if baseline_power <= 0:
                logger.info(
                    f"Retry price tolerance enabled for ai_tool {ai_tool_id} "
                    f"but baseline power unavailable, skip filtering"
                )
                price_tolerance = None

        for impl_name in impl_list:
            if impl_name in attempted_names:
                continue
            # 检查实现方是否启用
            impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
            if impl_config and not impl_config.is_enabled(task_config.driver_name):
                logger.info(f"Skipping disabled implementation {impl_name} for retry")
                continue
            # 价格差异过滤：候选算力 > 基准 × (1 + threshold/100) 时跳过。
            # 候选算力取不到（0）时放行——价格数据缺失不应阻断重试
            if price_tolerance is not None and baseline_power > 0:
                candidate_power = cls._retry_impl_power(impl_name, ai_tool_for_compat, ai_tool_type)
                if candidate_power > 0 and candidate_power * 100 > baseline_power * (100 + price_tolerance):
                    logger.info(
                        f"Skipping implementation {impl_name} for retry: price tolerance "
                        f"{price_tolerance}% exceeded (baseline={baseline_power}, candidate={candidate_power})"
                    )
                    continue
            # 检查实现方是否能初始化（是否有关键配置/key）
            try:
                from task.visual_drivers import VideoDriverFactory
                test_driver, create_error = VideoDriverFactory.create_driver_by_implementation_result(impl_name)
                if not test_driver:
                    skip_reason = create_error.get('message', '未知原因') if create_error else '未知原因'
                    logger.info(f"Skipping implementation {impl_name} for retry: cannot initialize ({skip_reason})")
                    continue
                # 检查任务输入与实现方输入契约是否兼容（素材槽位能力，如首尾帧双必填/无视频槽）。
                # hasattr 防御：未继承 BaseVideoDriver 的鸭子驱动无此方法时按兼容处理，
                # 不因能力校验缺失而误跳候选；钩子存在但抛异常时保守跳过该候选
                # （结果不可信，宁可选下一个候选也不切到可能必败的实现）。
                if ai_tool_for_compat is not None and test_driver is not None \
                        and hasattr(test_driver, 'validate_input_compatibility'):
                    try:
                        compatible, incompat_reason = test_driver.validate_input_compatibility(ai_tool_for_compat)
                    except Exception as compat_error:
                        logger.info(
                            f"Skipping implementation {impl_name} for retry: "
                            f"compatibility check error ({compat_error})"
                        )
                        continue
                    if not compatible:
                        logger.info(
                            f"Skipping implementation {impl_name} for retry: "
                            f"input incompatible ({incompat_reason})"
                        )
                        continue
            except Exception as e:
                logger.info(f"Skipping implementation {impl_name} for retry: validation error ({e})")
                continue
            selected_impl = impl_name
            break

        if not selected_impl:
            logger.info(
                f"No alternative implementations for ai_tool {ai_tool_id}: "
                f"all_candidates={impl_list}, attempted={list(attempted_names)}"
            )
            return None

        retry_index = retry_count + 1
        attempt_number = retry_index + 1
        params = {
            'retry_mode': 'single_candidate_v1',
            'retry_index': retry_index,
            'attempt_number': attempt_number,
            'target_implementation': selected_impl,
            'original_failure': failure_reason,
            'failed_implementation': failed_impl_name,
        }
        if price_tolerance is not None:
            # 审计信息：当时生效的价格差异阈值与基准算力（首次提交所用实现方）
            params['price_tolerance_percent'] = price_tolerance
            params['price_baseline_power'] = baseline_power
        return {
            'step_order': retry_count,
            'params': params,
        }

    @classmethod
    def create_before_finish_steps(
        cls,
        ai_tool_id: int,
        ai_tool_type: int,
        failed_implementation: int,
        failure_reason: str,
    ) -> List[int]:
        """选择并创建一个 before_finish 实现方重试步骤。"""
        candidate = cls.select_before_finish_retry_candidate(
            ai_tool_id,
            ai_tool_type,
            failed_implementation,
            failure_reason,
        )
        if not candidate:
            return []
        step_id = PipelineStepModel.create(
            ai_tool_id=ai_tool_id,
            stage=PipelineStage.BEFORE_FINISH,
            step_type=PipelineStepType.IMPLEMENTATION_RETRY,
            step_order=candidate['step_order'],
            params=candidate['params'],
        )
        logger.info(
            f"Created single before_finish retry step for ai_tool {ai_tool_id}: "
            f"step_id={step_id}, target={candidate['params']['target_implementation']}, "
            f"failed={candidate['params']['failed_implementation']}, "
            f"retry_index={candidate['params']['retry_index']}"
        )
        return [step_id]
