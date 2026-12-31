"""
视频驱动工厂类
根据驱动类型或驱动名称创建相应的驱动实例
"""
from importlib import import_module
from typing import Optional, Tuple, Dict, Any, Union
import json
import logging
from .base_video_driver import BaseVideoDriver
from .exceptions import DriverConfigError
from config.unified_config import UnifiedConfigRegistry, DriverImplementation

logger = logging.getLogger(__name__)


class VideoDriverFactory:
    """
    视频驱动工厂类
    负责创建和管理所有视频生成驱动实例
    
    架构说明：
    1. 任务类型（type） -> 业务驱动名称（business_driver_name）
       例如：3 -> "sora2_image_to_video"
       配置在 VIDEO_DRIVER_MAPPING 中
    
    2. 业务驱动名称 -> 具体实现驱动（implementation_driver_name）
       例如："sora2_image_to_video" -> "sora2_duomi_v1"
       配置在 DRIVER_IMPLEMENTATION_MAPPING 中
    
    3. 具体实现驱动 -> 驱动类实例
       例如："sora2_duomi_v1" -> Sora2VideoDriver()
       通过 register_driver 注册
    
    这样的三层架构允许灵活切换供应商和驱动版本，只需修改配置文件即可
    """
    
    # 已注册的驱动类（实现驱动名称 -> 驱动类）
    _registered_drivers = {}
    
    @classmethod
    def register_driver(cls, driver_name: str, driver_class: type):
        """
        注册驱动类
        
        Args:
            driver_name: 驱动名称
            driver_class: 驱动类（必须继承自 BaseVideoDriver）
        """
        if not issubclass(driver_class, BaseVideoDriver):
            raise ValueError(f"Driver class {driver_class} must inherit from BaseVideoDriver")        
        cls._registered_drivers[driver_name] = driver_class
        logger.debug(f"Registered video driver: {driver_name} -> {driver_class.__name__}")

    @classmethod
    def unregister_driver(cls, driver_name: str):
        """注销驱动类（仅用于用户模块动态实现方的重载卸载）"""
        cls._registered_drivers.pop(driver_name, None)

    @classmethod
    def resolve_human_asset_mode(cls, implementation_name: Optional[str]) -> str:
        """
        解析实现方的真人素材处理模式（face_mask / asset_library / param_pass）。

        server/storyboard 提交闸门与驱动侧分派共用本入口：模式写死的供应商
        （_human_asset_mode_fixed，如 TopenRouter 恒为 asset_library）优先；
        否则组名取驱动类声明的 _human_asset_config_group（唯一事实源），
        未注册驱动/未声明组一律 face_mask。
        """
        driver_class = cls._registered_drivers.get(implementation_name or "")
        fixed_mode = getattr(driver_class, '_human_asset_mode_fixed', None)
        if fixed_mode:
            return fixed_mode
        config_group = getattr(driver_class, '_human_asset_config_group', None)
        from .seedance_human_asset_mixin import read_human_asset_mode
        return read_human_asset_mode(config_group)

    # 存储最近一次创建驱动失败的原因（用于返回更友好的错误信息）
    _last_create_error: Optional[Dict[str, Any]] = None

    @classmethod
    def create_driver_by_type(cls, driver_type: int, user_id: Optional[int] = None) -> Optional[BaseVideoDriver]:
        """
        根据驱动类型创建驱动实例（支持用户偏好）

        Args:
            driver_type: 驱动类型（对应 ai_tools 表的 type 字段）
            user_id: 用户ID（可选），用于获取用户偏好

        Returns:
            BaseVideoDriver: 驱动实例，如果类型不支持或驱动未注册则返回 None

        流程：
            1. 任务类型 -> 业务驱动名称（通过 VIDEO_DRIVER_MAPPING）
            2. 业务驱动名称 -> 实现驱动名称（通过 DRIVER_IMPLEMENTATION_MAPPING 或用户偏好）
            3. 实现驱动名称 -> 驱动类实例（通过 _registered_drivers）
        """
        driver, _error = cls.create_driver_by_type_result(driver_type, user_id)
        return driver

    @classmethod
    def create_driver_by_type_result(
        cls,
        driver_type: int,
        user_id: Optional[int] = None,
    ) -> Tuple[Optional[BaseVideoDriver], Optional[Dict[str, Any]]]:
        """创建驱动，并返回这一次调用自己的失败原因。

        失败原因放在返回值里。不要在调用返回后再读类变量
        ``_last_create_error``：别的请求会把它改掉。
        """
        # 清除上次错误（单线程旧调用仍可读 get_last_create_error）
        cls._last_create_error = None

        # 从统一配置获取任务配置
        config = UnifiedConfigRegistry.get_by_id(driver_type)
        if not config:
            logger.error(f"Unsupported driver type: {driver_type}")
            logger.info(f"Supported types: {[c.id for c in UnifiedConfigRegistry.get_all()]}")
            error = {
                "reason": "UNSUPPORTED_TYPE",
                "message": f"不支持的任务类型: {driver_type}"
            }
            cls._last_create_error = error
            return None, error

        business_driver_name = config.driver_name
        if not business_driver_name:
            logger.error(f"No driver configured for task type: {driver_type}")
            error = {
                "reason": "NO_DRIVER",
                "message": f"任务类型 {driver_type} 未配置驱动"
            }
            cls._last_create_error = error
            return None, error

        # 获取实现驱动名称（考虑用户偏好）和驱动参数
        implementation_driver_name, driver_params, select_error = cls._get_implementation_for_user(
            driver_type, user_id, config,
        )
        if not implementation_driver_name:
            if not select_error:
                logger.error(f"No implementation configured for business driver: {business_driver_name}")
                select_error = {
                    "reason": "NO_IMPLEMENTATION",
                    "message": f"驱动 {business_driver_name} 未配置实现方"
                }
            cls._last_create_error = select_error
            return None, select_error

        # 第三层：根据实现驱动名称获取驱动类
        driver_class = cls._registered_drivers.get(implementation_driver_name)
        if not driver_class:
            logger.error(f"Driver implementation not registered: {implementation_driver_name}")
            logger.info(f"Registered implementations: {list(cls._registered_drivers.keys())}")
            error = {
                "reason": "NOT_REGISTERED",
                "message": f"驱动 {implementation_driver_name} 未注册"
            }
            cls._last_create_error = error
            return None, error

        # 创建驱动实例
        try:
            logger.info(f"Creating driver: type={driver_type} -> business={business_driver_name} -> implementation={implementation_driver_name}")
            # 使用 driver_params 动态创建驱动实例
            return driver_class(**driver_params), None
        except DriverConfigError as e:
            logger.warning(f"Driver {implementation_driver_name} 配置不完整: {e.message}")
            logger.info(f"缺少配置: {', '.join(e.missing_configs)}")
            error = {
                "reason": "CONFIG_MISSING",
                "message": f"驱动配置不完整，缺少: {', '.join(e.missing_configs)}",
                "missing_configs": e.missing_configs
            }
            cls._last_create_error = error
            return None, error
        except Exception as e:
            logger.error(f"Failed to create driver instance for {implementation_driver_name}: {str(e)}")
            error = {
                "reason": "CREATE_FAILED",
                "message": f"驱动创建失败: {str(e)}"
            }
            cls._last_create_error = error
            return None, error

    @classmethod
    def create_driver_by_implementation(cls, implementation_name: str) -> Optional[BaseVideoDriver]:
        """
        根据实现方名称直接创建驱动实例
        用于状态查询时，确保使用任务提交时的相同实现方

        Args:
            implementation_name: 实现方名称（如 'grok_duomi_v1'）

        Returns:
            BaseVideoDriver: 驱动实例，如果未注册则返回 None
        """
        driver, _error = cls.create_driver_by_implementation_result(implementation_name)
        return driver

    @classmethod
    def create_driver_by_implementation_result(
        cls,
        implementation_name: str,
    ) -> Tuple[Optional[BaseVideoDriver], Optional[Dict[str, Any]]]:
        """按实现方创建驱动，并返回这一次调用自己的失败原因。"""
        cls._last_create_error = None

        driver_class = cls._registered_drivers.get(implementation_name)
        if not driver_class:
            logger.error(f"Driver implementation not registered: {implementation_name}")
            error = {
                "reason": "NOT_REGISTERED",
                "message": f"驱动 {implementation_name} 未注册"
            }
            cls._last_create_error = error
            return None, error

        # 获取驱动参数
        driver_params = {}
        impl_config = UnifiedConfigRegistry.get_implementation(implementation_name)
        if impl_config and impl_config.driver_params:
            driver_params = impl_config.driver_params.copy()

        try:
            logger.info(f"Creating driver by implementation: {implementation_name}")
            return driver_class(**driver_params), None
        except DriverConfigError as e:
            logger.warning(f"Driver {implementation_name} 配置不完整: {e.message}")
            error = {
                "reason": "CONFIG_MISSING",
                "message": f"驱动配置不完整，缺少: {', '.join(e.missing_configs)}",
                "missing_configs": e.missing_configs
            }
            cls._last_create_error = error
            return None, error
        except Exception as e:
            logger.error(f"Failed to create driver instance for {implementation_name}: {str(e)}")
            error = {
                "reason": "CREATE_FAILED",
                "message": f"驱动创建失败: {str(e)}"
            }
            cls._last_create_error = error
            return None, error

    @classmethod
    def get_last_create_error(cls) -> Optional[Dict[str, Any]]:
        """
        获取最近一次创建驱动失败的详细原因

        Returns:
            Dict 包含:
                - reason: 错误类型 (UNSUPPORTED_TYPE, NO_DRIVER, NO_IMPLEMENTATION, NOT_REGISTERED, CONFIG_MISSING, CREATE_FAILED)
                - message: 用户友好的错误信息
                - missing_configs: 缺少的配置项列表（仅 CONFIG_MISSING 时存在）
            如果没有错误则返回 None
        """
        return cls._last_create_error

    @classmethod
    def get_implementation_for_user(
        cls,
        task_type: int,
        user_id: Optional[int] = None,
        compatibility_tool=None,
    ) -> Optional[str]:
        """
        获取实现方名称（公开方法，供外部调用）

        Args:
            task_type: 任务类型
            user_id: 用户ID（可选）
            compatibility_tool: 可选。带 video_path 等输入的对象。传入后，
                自动选择会跳过 validate_input_compatibility 不通过的实现方。

        Returns:
            实现方名称，如果不存在返回 None
        """
        impl_name, _error = cls.resolve_implementation_for_user(
            task_type, user_id, compatibility_tool=compatibility_tool,
        )
        return impl_name

    @classmethod
    def resolve_implementation_for_user(
        cls,
        task_type: int,
        user_id: Optional[int] = None,
        compatibility_tool=None,
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """解析实现方，并返回这一次调用自己的失败原因。

        给 HTTP 线程用：``asyncio.to_thread`` 返回后再读类变量，会被另一个请求覆盖。
        """
        config = UnifiedConfigRegistry.get_by_id(task_type)
        if not config:
            error = {
                "reason": "UNSUPPORTED_TYPE",
                "message": f"不支持的任务类型: {task_type}",
            }
            cls._last_create_error = error
            return None, error
        impl_name, _params, error = cls._get_implementation_for_user(
            task_type, user_id, config, compatibility_tool=compatibility_tool,
        )
        return impl_name, error

    @classmethod
    def probe_input_compatibility(cls, impl_name: str, ai_tool) -> Tuple[bool, Optional[str]]:
        """已选中的实现方是否吃得下这次输入。实例化失败或钩子抛错视为不兼容。"""
        return cls._probe_input_compatibility(impl_name, ai_tool)

    @staticmethod
    def tool_has_implementation_lock(ai_tool) -> bool:
        """任务快照是否写了 implementation_lock。固定之后不能因为输入不兼容就换供应商。"""
        raw = getattr(ai_tool, "extra_config", None)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                return False
        return bool(isinstance(raw, dict) and raw.get("implementation_lock"))

    @classmethod
    def _probe_input_compatibility(cls, impl_name: str, ai_tool) -> Tuple[bool, Optional[str]]:
        if ai_tool is None:
            return True, None
        driver_class = cls._registered_drivers.get(impl_name)
        if driver_class is None or not hasattr(driver_class, "validate_input_compatibility"):
            return True, None
        params: Dict[str, Any] = {}
        impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
        if impl_config and impl_config.driver_params:
            params = impl_config.driver_params.copy()
        try:
            driver = driver_class(**params)
        except Exception as exc:
            logger.info("实现方 %s 无法实例化，跳过该候选: %s", impl_name, exc)
            return False, f"实现方 {impl_name} 无法初始化"
        try:
            result = driver.validate_input_compatibility(ai_tool)
        except Exception as exc:
            logger.info("实现方 %s 输入校验异常，跳过该候选: %s", impl_name, exc)
            return False, f"实现方 {impl_name} 输入校验失败"
        if not isinstance(result, tuple) or len(result) != 2:
            return True, None
        ok, reason = result
        if ok:
            return True, None
        return False, reason or "当前输入与该实现方不兼容"

    @classmethod
    def get_agent_hint_for_task(cls, task_id: int, user_id: Optional[int] = None) -> Optional[Dict[str, str]]:
        """
        获取特定任务类型在特定用户下的第一个顺位实现方的 agent_hint。
        走与 create_driver_by_type 相同的实现方选择逻辑（用户偏好 → 排序 → 可用性）。

        Args:
            task_id: 任务类型 ID
            user_id: 用户ID（可选），用于获取用户偏好

        Returns:
            dict or None: {"impl_name": ..., "display_name": ..., "hint": ...}，无 hint 时返回 None
        """
        config = UnifiedConfigRegistry.get_by_id(task_id)
        if not config:
            return None

        impl_name, _, _err = cls._get_implementation_for_user(task_id, user_id, config)
        if not impl_name:
            return None

        driver_class = cls._registered_drivers.get(impl_name)
        if not driver_class:
            return None

        hint = getattr(driver_class, 'agent_hint', '')
        if not hint:
            return None

        display_name = cls._get_display_name_for_impl(impl_name)
        return {
            "impl_name": impl_name,
            "display_name": display_name,
            "hint": hint
        }

    @classmethod
    def _get_display_name_for_impl(cls, impl_name: str) -> str:
        """从统一配置获取实现方的显示名称"""
        impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
        if impl_config:
            return impl_config.display_name or impl_name
        return impl_name

    @classmethod
    def _get_implementation_for_user(
        cls,
        task_type: int,
        user_id: Optional[int],
        config,
        compatibility_tool=None,
    ) -> Tuple[Optional[str], Dict[str, Any], Optional[Dict[str, Any]]]:
        """
        获取实现方名称和驱动参数（考虑用户偏好）

        ⚠️ 三层回退策略：
          1. 用户偏好（需同时通过 _is_driver_available 和 _is_impl_enabled 检查）
          2. 按 sort_order 排序的第一个可用实现方
          3. 配置文件中的默认实现方
        注意：用户偏好不能绕过 admin 禁用（_is_impl_enabled 检查）
        若用户将该任务类型「固定」供应商，偏好不可用时不降级，并写入 _last_create_error。

        Args:
            task_type: 任务类型
            user_id: 用户ID
            config: 任务配置

        Returns:
            (implementation_name, driver_params, error) 元组
            - implementation_name: 实现方名称
            - driver_params: 创建驱动实例需要的额外参数，如 {'site_id': 'site_1'}
            - error: 这一次调用的失败原因；成功时为 None
        """
        impl_name = None
        locked_pref_failed = False
        error = None

        # 1. 检查用户偏好
        if user_id:
            try:
                from model.users import UsersModel
                from config.constant import (
                    DRIVER_ERROR_FIXED_IMPLEMENTATION_UNAVAILABLE,
                    FIXED_IMPLEMENTATION_UNAVAILABLE_MESSAGE,
                    DRIVER_ERROR_FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE,
                    FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE_MESSAGE,
                )
                task_key = config.key
                user_pref = UsersModel.get_implementation_preference(user_id, task_key)
                if user_pref:
                    # 验证用户偏好：配置就绪 且 已启用（admin 禁用的实现方不能被偏好绕过）
                    pref_usable = cls._is_driver_available(user_pref) and cls._is_impl_enabled(user_pref, config.driver_name)
                    incompat_reason = None
                    if pref_usable and compatibility_tool is not None:
                        compatible, incompat_reason = cls._probe_input_compatibility(
                            user_pref, compatibility_tool,
                        )
                        if not compatible:
                            pref_usable = False
                            incompat_reason = incompat_reason or "当前输入与该实现方不兼容"
                    if pref_usable:
                        logger.debug(f"Using user preference for task {task_key}: {user_pref}")
                        impl_name = user_pref
                    elif UsersModel.is_implementation_locked(user_id, task_key):
                        display_name = cls._get_display_name_for_impl(user_pref)
                        if incompat_reason:
                            # 供应商还在，只是这次素材它不支持。不清除固定，也不换成别家。
                            message = FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE_MESSAGE.format(
                                display_name=display_name,
                                reason=incompat_reason,
                            )
                            error = {
                                "reason": DRIVER_ERROR_FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE,
                                "message": message,
                                "implementation": user_pref,
                            }
                            locked_pref_failed = True
                            logger.warning(
                                f"User locked preference {user_pref} rejects this input "
                                f"for task {task_key}: {incompat_reason}"
                            )
                        else:
                            message = FIXED_IMPLEMENTATION_UNAVAILABLE_MESSAGE.format(
                                display_name=display_name
                            )
                            error = {
                                "reason": DRIVER_ERROR_FIXED_IMPLEMENTATION_UNAVAILABLE,
                                "message": message,
                                "implementation": user_pref,
                            }
                            locked_pref_failed = True
                            # 本次任务仍按固定语义失败（不静默换供应商），但该供应商已不可用，
                            # 固定标记留着只会让后续任务持续失败且用户难以解除，顺手清除
                            try:
                                UsersModel.clear_implementation_preference(user_id, task_key)
                                logger.info(
                                    f"Cleared locked preference {user_pref} for user {user_id}, "
                                    f"task {task_key}: implementation unavailable"
                                )
                            except Exception as cleanup_error:
                                logger.warning(
                                    f"Failed to clear locked preference for user {user_id}, "
                                    f"task {task_key}: {cleanup_error}"
                                )
                            logger.warning(
                                f"User locked preference {user_pref} unavailable or disabled "
                                f"for task {task_key}, skip auto-select"
                            )
                    else:
                        if incompat_reason:
                            logger.warning(
                                f"User preference {user_pref} incompatible ({incompat_reason}), will auto-select"
                            )
                        else:
                            logger.warning(f"User preference {user_pref} unavailable or disabled, will auto-select")
            except Exception as e:
                logger.warning(f"Failed to get user preference: {e}")

        # 2. 如果没有用户偏好或偏好不可用（且未固定），根据排序选择排序最靠前的可用实现方。
        #    传入 compatibility_tool 时，跳过吃不下这次输入的实现方（例如无参考视频槽）。
        incompat_messages = []
        if not impl_name and not locked_pref_failed:
            available_impls = config._get_implementations_info()

            def _accepts(candidate: str) -> bool:
                if compatibility_tool is None:
                    return True
                ok, reason = cls._probe_input_compatibility(candidate, compatibility_tool)
                if ok:
                    return True
                incompat_messages.append(reason or "当前输入与该实现方不兼容")
                logger.info(
                    "Skip implementation %s for task %s: input incompatible (%s)",
                    candidate, config.key, reason,
                )
                return False

            for impl in available_impls:
                if not cls._is_driver_available(impl['name']):
                    continue
                if not _accepts(impl['name']):
                    continue
                impl_name = impl['name']
                logger.debug(f"Auto-selected implementation for task {config.key}: {impl_name}")
                break

            # 回退到默认实现方；与偏好路径接受同样的校验（可实例化 + 未被 admin 禁用）。
            # 管理员禁用的实现方绝不能被兜底静默放行，宁可任务失败也要尊重禁用。
            if not impl_name:
                from config.constant import (
                    DRIVER_ERROR_NO_IMPLEMENTATION_AVAILABLE,
                    NO_IMPLEMENTATION_AVAILABLE_MESSAGE,
                    DRIVER_ERROR_INPUT_INCOMPATIBLE,
                )

                default_impl = config.implementation
                default_ok = (
                    default_impl
                    and cls._is_driver_available(default_impl)
                    and cls._is_impl_enabled(default_impl, config.driver_name)
                    and _accepts(default_impl)
                )
                if default_ok:
                    impl_name = default_impl
                elif incompat_messages:
                    error = {
                        "reason": DRIVER_ERROR_INPUT_INCOMPATIBLE,
                        "message": incompat_messages[0],
                        "implementation": default_impl or None,
                    }
                    logger.info(
                        "No input-compatible implementation for task %s: %s",
                        config.key, incompat_messages[0],
                    )
                else:
                    error = {
                        "reason": DRIVER_ERROR_NO_IMPLEMENTATION_AVAILABLE,
                        "message": NO_IMPLEMENTATION_AVAILABLE_MESSAGE.format(task=config.key),
                        "implementation": default_impl or None,
                    }
                    logger.error(
                        f"No available implementation for task {config.key}; default "
                        f"{default_impl!r} is disabled/unavailable/incompatible"
                    )

        # 3. 获取驱动参数
        driver_params = {}
        if impl_name:
            impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
            if impl_config and impl_config.driver_params:
                driver_params = impl_config.driver_params.copy()

        cls._last_create_error = error
        return impl_name, driver_params, error

    @classmethod
    def _is_driver_available(cls, impl_name: str) -> bool:
        """
        检查实现方驱动是否可用（配置已就绪）

        仅校验驱动能否实例化（必需配置键是否有值），**不检查 enabled**。
        若需同时尊重 admin 禁用，请配合 `_is_impl_enabled` 使用（偏好采纳路径必须二者都过）。

        Args:
            impl_name: 实现方名称

        Returns:
            bool: 驱动是否可用
        """
        driver_class = cls._registered_drivers.get(impl_name)
        if not driver_class:
            return False
        try:
            driver_class()
            return True
        except Exception:
            return False

    @classmethod
    def _is_impl_enabled(cls, impl_name: str, driver_key: Optional[str]) -> bool:
        """
        检查实现方是否启用（尊重 admin 在 implementation_power_config 的 enabled 设置）

        用于偏好采纳路径：被 admin 禁用的实现方，即便配置就绪、即便用户偏好指向它，
        也不应被选中。复用 ImplementationConfig.is_enabled（unified_config.py）的 DB 读取。

        Args:
            impl_name: 实现方名称
            driver_key: 业务驱动名（任务配置的 driver_name），用于 DB 查询

        Returns:
            bool: 启用返回 True；未注册/异常/被禁用返回 False（保守，避免禁用失效）
        """
        try:
            impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
            if not impl_config:
                return False
            return impl_config.is_enabled(driver_key)
        except Exception:
            return False
    
    @classmethod
    def get_supported_types(cls) -> list:
        """
        获取所有支持的驱动类型
        
        Returns:
            list: 支持的驱动类型列表
        """
        return [c.id for c in UnifiedConfigRegistry.get_all() if c.driver_name]
    
    @classmethod
    def get_supported_drivers(cls) -> list:
        """
        获取所有已注册的驱动名称
        
        Returns:
            list: 已注册的驱动名称列表
        """
        return list(cls._registered_drivers.keys())
    
    @classmethod
    def is_type_supported(cls, driver_type: int) -> bool:
        """
        检查驱动类型是否支持
        
        Args:
            driver_type: 驱动类型
        
        Returns:
            bool: 是否支持
        """
        config = UnifiedConfigRegistry.get_by_id(driver_type)
        return config is not None and config.driver_name is not None
    
    @classmethod
    def is_driver_registered(cls, driver_name: str) -> bool:
        """
        检查驱动是否已注册
        
        Args:
            driver_name: 驱动名称
        
        Returns:
            bool: 是否已注册
        """
        return driver_name in cls._registered_drivers
    
    @classmethod
    def get_driver_availability(cls) -> dict:
        """
        获取所有 driver 的可用状态
        
        Returns:
            dict: 任务类型 -> 可用状态
                {
                    "3": {"available": True, "missing_configs": []},
                    "10": {"available": False, "missing_configs": ["RunningHub API Key"]},
                    ...
                }
        """
        result = {}
        for config in UnifiedConfigRegistry.get_all():
            if not config.driver_name:
                continue

            task_type = config.id

            # 收集所有需要检查的实现方（默认 + 可选）
            impl_list = list(config.implementations) if config.implementations else []
            if config.implementation and config.implementation not in impl_list:
                impl_list.insert(0, config.implementation)

            if not impl_list:
                result[str(task_type)] = {
                    "available": False,
                    "missing_configs": ["未配置实现驱动"]
                }
                continue

            # 遍历所有实现方，只要有任意一个可用就标记为可用
            available_impl = None
            last_error_configs = ["未配置实现驱动"]

            for impl_name in impl_list:
                driver_class = cls._registered_drivers.get(impl_name)
                if not driver_class:
                    continue
                try:
                    driver_class()  # 尝试创建实例验证配置
                    available_impl = impl_name
                    break
                except DriverConfigError as e:
                    last_error_configs = e.missing_configs
                except Exception as e:
                    logger.warning(f"检查 driver {impl_name} 可用性时出错: {e}")
                    last_error_configs = [str(e)]

            if available_impl:
                result[str(task_type)] = {
                    "available": True,
                    "missing_configs": []
                }
            else:
                result[str(task_type)] = {
                    "available": False,
                    "missing_configs": last_error_configs
                }

        return result

    @staticmethod
    def is_task_available(task_id, driver_status) -> bool:
        """无状态条目视为可用，与首页 `!status || available !== false` 一致。"""
        if not driver_status:
            return True
        status = driver_status.get(str(task_id))
        if not status:
            return True
        return status.get("available") is not False


def register_all_drivers():
    """
    注册所有视频驱动
    此函数应在应用启动时调用

    注意：这里注册的是具体实现驱动（implementation_driver_name），
    而不是业务驱动名称（business_driver_name）
    """
    # 导入所有驱动类并注册
    # 注册格式：实现驱动名称 -> 驱动类
    
    try:
        from .sora2_duomi_v1_driver import Sora2DuomiV1Driver
        # 注册 Sora2 多米供应商 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.SORA2_DUOMI_V1, Sora2DuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Sora2DuomiV1Driver: {e}")

    try:
        from .grok_duomi_v1_driver import GrokDuomiV1Driver
        # 注册 Grok 多米供应商 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.GROK_DUOMI_V1, GrokDuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GrokDuomiV1Driver: {e}")

    try:
        from .kling_duomi_v1_driver import KlingDuomiV1Driver
        # 注册 Kling 多米供应商 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.KLING_DUOMI_V1, KlingDuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import KlingDuomiV1Driver: {e}")

    try:
        from .kling_4_5_preview_official_v1_driver import Kling45PreviewOfficialV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
            Kling45PreviewOfficialV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import Kling45PreviewOfficialV1Driver: {e}")

    # Kling 通用聚合站点驱动注册（无条件注册，配置检查在运行时 _get_implementations_info 中进行）
    try:
        from .kling_common_v1_driver import (
            KlingCommonSite0V1Driver,
            KlingCommonSite1V1Driver,
            KlingCommonSite2V1Driver,
            KlingCommonSite3V1Driver,
            KlingCommonSite4V1Driver,
            KlingCommonSite5V1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.KLING_COMMON_SITE0_V1, KlingCommonSite0V1Driver),
            (DriverImplementation.KLING_COMMON_SITE1_V1, KlingCommonSite1V1Driver),
            (DriverImplementation.KLING_COMMON_SITE2_V1, KlingCommonSite2V1Driver),
            (DriverImplementation.KLING_COMMON_SITE3_V1, KlingCommonSite3V1Driver),
            (DriverImplementation.KLING_COMMON_SITE4_V1, KlingCommonSite4V1Driver),
            (DriverImplementation.KLING_COMMON_SITE5_V1, KlingCommonSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import KlingCommon site drivers: {e}")
    
    try:
        from .gemini_duomi_v1_driver import GeminiDuomiV1Driver
        # 注册 Gemini 多米供应商 v1 版本（标准版）
        VideoDriverFactory.register_driver(DriverImplementation.GEMINI_DUOMI_V1, GeminiDuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GeminiDuomiV1Driver: {e}")

    try:
        from .gemini_nano_banana_3_duomi_v1_driver import GeminiNanoBanana3DuomiV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1,
            GeminiNanoBanana3DuomiV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import GeminiNanoBanana3DuomiV1Driver: {e}")

    try:
        from .gpt_image_duomi_v1_driver import GptImageDuomiV1Driver
        # 注册 GPT Image 多米供应商 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.DUOMI_GPT_IMAGE_V1, GptImageDuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GptImageDuomiV1Driver: {e}")

    # GPT Image 2.5 多米供应商驱动注册（sunburst / flare 两个独立模型）
    try:
        from .gpt_image_2_5_duomi_v1_driver import GptImage25DuomiSunburstV1Driver, GptImage25DuomiFlareV1Driver
        VideoDriverFactory.register_driver(DriverImplementation.DUOMI_GPT_IMAGE_2_5_SUNBURST_V1, GptImage25DuomiSunburstV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.DUOMI_GPT_IMAGE_2_5_FLARE_V1, GptImage25DuomiFlareV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GPT Image 2.5 Duomi drivers: {e}")

    # GPT Image 2.5 通用聚合站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .gpt_image_common_v1_driver import (
            GptImage25CommonSunburstSite0V1Driver,
            GptImage25CommonSunburstSite1V1Driver,
            GptImage25CommonSunburstSite2V1Driver,
            GptImage25CommonSunburstSite3V1Driver,
            GptImage25CommonSunburstSite4V1Driver,
            GptImage25CommonSunburstSite5V1Driver,
            GptImage25CommonFlareSite0V1Driver,
            GptImage25CommonFlareSite1V1Driver,
            GptImage25CommonFlareSite2V1Driver,
            GptImage25CommonFlareSite3V1Driver,
            GptImage25CommonFlareSite4V1Driver,
            GptImage25CommonFlareSite5V1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1, GptImage25CommonSunburstSite0V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1, GptImage25CommonSunburstSite1V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1, GptImage25CommonSunburstSite2V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1, GptImage25CommonSunburstSite3V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1, GptImage25CommonSunburstSite4V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1, GptImage25CommonSunburstSite5V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1, GptImage25CommonFlareSite0V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1, GptImage25CommonFlareSite1V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1, GptImage25CommonFlareSite2V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1, GptImage25CommonFlareSite3V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1, GptImage25CommonFlareSite4V1Driver),
            (DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1, GptImage25CommonFlareSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import GPT Image 2.5 Common site drivers: {e}")

    # GPT Image 2.6 多米供应商驱动注册（sunburst / flare 两个独立模型，与 2.5 同构）
    try:
        from .gpt_image_2_6_duomi_v1_driver import GptImage26DuomiSunburstV1Driver, GptImage26DuomiFlareV1Driver
        VideoDriverFactory.register_driver(DriverImplementation.DUOMI_GPT_IMAGE_2_6_SUNBURST_V1, GptImage26DuomiSunburstV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.DUOMI_GPT_IMAGE_2_6_FLARE_V1, GptImage26DuomiFlareV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GPT Image 2.6 Duomi drivers: {e}")

    # GPT Image 2.6 通用聚合站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .gpt_image_common_v1_driver import (
            GptImage26CommonSunburstSite0V1Driver,
            GptImage26CommonSunburstSite1V1Driver,
            GptImage26CommonSunburstSite2V1Driver,
            GptImage26CommonSunburstSite3V1Driver,
            GptImage26CommonSunburstSite4V1Driver,
            GptImage26CommonSunburstSite5V1Driver,
            GptImage26CommonFlareSite0V1Driver,
            GptImage26CommonFlareSite1V1Driver,
            GptImage26CommonFlareSite2V1Driver,
            GptImage26CommonFlareSite3V1Driver,
            GptImage26CommonFlareSite4V1Driver,
            GptImage26CommonFlareSite5V1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1, GptImage26CommonSunburstSite0V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1, GptImage26CommonSunburstSite1V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1, GptImage26CommonSunburstSite2V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1, GptImage26CommonSunburstSite3V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1, GptImage26CommonSunburstSite4V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1, GptImage26CommonSunburstSite5V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1, GptImage26CommonFlareSite0V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1, GptImage26CommonFlareSite1V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1, GptImage26CommonFlareSite2V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1, GptImage26CommonFlareSite3V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1, GptImage26CommonFlareSite4V1Driver),
            (DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1, GptImage26CommonFlareSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import GPT Image 2.6 Common site drivers: {e}")

    # GPT Image 2 通用聚合站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .gpt_image_common_v1_driver import (
            GptImageCommonSite0V1Driver,
            GptImageCommonSite1V1Driver,
            GptImageCommonSite2V1Driver,
            GptImageCommonSite3V1Driver,
            GptImageCommonSite4V1Driver,
            GptImageCommonSite5V1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.GPT_IMAGE_COMMON_SITE0_V1, GptImageCommonSite0V1Driver),
            (DriverImplementation.GPT_IMAGE_COMMON_SITE1_V1, GptImageCommonSite1V1Driver),
            (DriverImplementation.GPT_IMAGE_COMMON_SITE2_V1, GptImageCommonSite2V1Driver),
            (DriverImplementation.GPT_IMAGE_COMMON_SITE3_V1, GptImageCommonSite3V1Driver),
            (DriverImplementation.GPT_IMAGE_COMMON_SITE4_V1, GptImageCommonSite4V1Driver),
            (DriverImplementation.GPT_IMAGE_COMMON_SITE5_V1, GptImageCommonSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import GPT Image Common site drivers: {e}")

    try:
        from .veo3_duomi_v1_driver import Veo3DuomiV1Driver
        # 注册 VEO3 多米供应商 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.VEO3_DUOMI_V1, Veo3DuomiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Veo3DuomiV1Driver: {e}")

    # VEO3 通用聚合站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .veo3_common_v1_driver import (
            Veo3CommonSite0V1Driver,
            Veo3CommonSite1V1Driver,
            Veo3CommonSite2V1Driver,
            Veo3CommonSite3V1Driver,
            Veo3CommonSite4V1Driver,
            Veo3CommonSite5V1Driver
        )
        for impl_name, driver_class in [
            (DriverImplementation.VEO3_COMMON_SITE0_V1, Veo3CommonSite0V1Driver),
            (DriverImplementation.VEO3_COMMON_SITE1_V1, Veo3CommonSite1V1Driver),
            (DriverImplementation.VEO3_COMMON_SITE2_V1, Veo3CommonSite2V1Driver),
            (DriverImplementation.VEO3_COMMON_SITE3_V1, Veo3CommonSite3V1Driver),
            (DriverImplementation.VEO3_COMMON_SITE4_V1, Veo3CommonSite4V1Driver),
            (DriverImplementation.VEO3_COMMON_SITE5_V1, Veo3CommonSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import Veo3Common site drivers: {e}")
    
    # Gemini API 聚合器站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .gemini_image_preview_common_v1_driver import (
            GeminiImagePreviewSite0V1Driver,
            GeminiImagePreviewSite1V1Driver,
            GeminiImagePreviewSite2V1Driver,
            GeminiImagePreviewSite3V1Driver,
            GeminiImagePreviewSite4V1Driver,
            GeminiImagePreviewSite5V1Driver
        )
        for impl_name, driver_class in [
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1, GeminiImagePreviewSite0V1Driver),
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1, GeminiImagePreviewSite1V1Driver),
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1, GeminiImagePreviewSite2V1Driver),
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1, GeminiImagePreviewSite3V1Driver),
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1, GeminiImagePreviewSite4V1Driver),
            (DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1, GeminiImagePreviewSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import Gemini Image Preview Site drivers: {e}")
    
    try:
        from .ltx2_runninghub_v1_driver import Ltx2RunninghubV1Driver
        # 注册 LTX2 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.LTX2_RUNNINGHUB_V1, Ltx2RunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Ltx2RunninghubV1Driver: {e}")

    try:
        from .ltx2_3_runninghub_v1_driver import Ltx2Dot3RunninghubV1Driver
        # 注册 LTX2.3 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.LTX2_3_RUNNINGHUB_V1, Ltx2Dot3RunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Ltx2Dot3RunninghubV1Driver: {e}")

    try:
        from .wan22_runninghub_v1_driver import Wan22RunninghubV1Driver
        # 注册 Wan22 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.WAN22_RUNNINGHUB_V1, Wan22RunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Wan22RunninghubV1Driver: {e}")
    
    try:
        from .digital_human_runninghub_v1_driver import DigitalHumanRunninghubV1Driver
        # 注册 Digital Human RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.DIGITAL_HUMAN_RUNNINGHUB_V1, DigitalHumanRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import DigitalHumanRunninghubV1Driver: {e}")

    try:
        from .digital_human_ltx2_3_voice_runninghub_v1_driver import Ltx23WithVoiceRunninghubV1Driver
        # 注册 LTX2.3 With Voice RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.LTX2_3_WITH_VOICE_RUNNINGHUB_V1, Ltx23WithVoiceRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Ltx23WithVoiceRunninghubV1Driver: {e}")

    try:
        from .minimax_h3_runninghub_v1_driver import MinimaxH3RunninghubV1Driver
        # 注册 MiniMax H3 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1, MinimaxH3RunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3RunninghubV1Driver: {e}")

    try:
        from .minimax_h3_turbo_runninghub_v1_driver import MinimaxH3TurboRunninghubV1Driver
        # 注册 MiniMax H3 图生视频加速版 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.MINIMAX_H3_TURBO_RUNNINGHUB_V1, MinimaxH3TurboRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3TurboRunninghubV1Driver: {e}")

    try:
        from .minimax_h3_reference_runninghub_v1_driver import MinimaxH3ReferenceRunninghubV1Driver
        # 注册 MiniMax H3 参考生视频 RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1, MinimaxH3ReferenceRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3ReferenceRunninghubV1Driver: {e}")

    try:
        from .minimax_h3_keyframe_ref_runninghub_v1_driver import MinimaxH3KeyframeRefRunninghubV1Driver
        # 注册 MiniMax H3 首帧参考混合生视频。参考模式点名 @首帧图/@尾帧图 时才提交这个任务。
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1,
            MinimaxH3KeyframeRefRunninghubV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3KeyframeRefRunninghubV1Driver: {e}")

    try:
        from .minimax_h3_text_runninghub_v1_driver import MinimaxH3TextRunninghubV1Driver
        # 注册 MiniMax H3 文生视频 RunningHub v1 版本（复用参考生工作流，素材槽位全空）
        VideoDriverFactory.register_driver(DriverImplementation.MINIMAX_H3_TEXT_RUNNINGHUB_V1, MinimaxH3TextRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3TextRunninghubV1Driver: {e}")

    try:
        from .digital_human_minimax_h3_runninghub_v1_driver import DigitalHumanMinimaxH3RunninghubV1Driver
        # 注册 MiniMax H3 数字人 RunningHub v1 版本
        VideoDriverFactory.register_driver(
            DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,
            DigitalHumanMinimaxH3RunninghubV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import DigitalHumanMinimaxH3RunninghubV1Driver: {e}")

    try:
        from .minimax_h3_autodl_v1_driver import (
            MinimaxH3CharReplaceAutodlV1Driver,
            MinimaxH3FirstLastAutodlV1Driver,
            MinimaxH3ReferenceAutodlV1Driver,
        )
        # 注册 MiniMax H3 AutoDL.Art ComfyUI 工作流
        # （参考生 zm_u24 / 首尾帧 lightx2v / 人物替换 zm_titim）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_V1,
            MinimaxH3ReferenceAutodlV1Driver,
        )
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_FIRST_LAST_AUTODL_V1,
            MinimaxH3FirstLastAutodlV1Driver,
        )
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_CHAR_REPLACE_AUTODL_V1,
            MinimaxH3CharReplaceAutodlV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3 Autodl drivers: {e}")

    try:
        from .minimax_h3_chenyu_v1_driver import MinimaxH3ChenyuV1Driver
        # 注册 MiniMax H3 晨羽智云工作流（图生视频仅首帧，wf_fe451b10caa4bf0a7c99）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_CHENYU_V1,
            MinimaxH3ChenyuV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3ChenyuV1Driver: {e}")

    try:
        from .minimax_h3_xiangongyun_v1_driver import MinimaxH3ReferenceXiangongyunV1Driver
        # 注册 MiniMax H3 仙宫云自托管 ComfyUI（固定实例按需开关机，空闲自动关机停费）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
            MinimaxH3ReferenceXiangongyunV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3ReferenceXiangongyunV1Driver: {e}")

    try:
        from .minimax_h3_i2v_xiangongyun_v1_driver import MinimaxH3I2vXiangongyunV1Driver
        # 注册 MiniMax H3 仙宫云标准图生视频（FL2VA 首尾帧工作流自托管）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1,
            MinimaxH3I2vXiangongyunV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3I2vXiangongyunV1Driver: {e}")

    try:
        from .minimax_h3_keyframe_ref_xiangongyun_v1_driver import MinimaxH3KeyframeRefXiangongyunV1Driver
        # 注册 MiniMax H3 仙宫云首帧参考混合生视频（6 图槽 + 2 音频）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,
            MinimaxH3KeyframeRefXiangongyunV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3KeyframeRefXiangongyunV1Driver: {e}")

    try:
        from .digital_human_minimax_h3_xiangongyun_v1_driver import DigitalHumanMinimaxH3XiangongyunV1Driver
        # 注册 MiniMax H3 仙宫云数字人固定镜头（音频驱动口型工作流自托管）
        VideoDriverFactory.register_driver(
            DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
            DigitalHumanMinimaxH3XiangongyunV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import DigitalHumanMinimaxH3XiangongyunV1Driver: {e}")

    try:
        from .minimax_h3_compshare_v1_driver import MinimaxH3ReferenceCompshareV1Driver
        # 注册 MiniMax H3 优云智算自托管 ComfyUI 参考生（与仙宫云同 ref2v 工作流）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_REFERENCE_COMPSHARE_V1,
            MinimaxH3ReferenceCompshareV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3ReferenceCompshareV1Driver: {e}")

    try:
        from .minimax_h3_i2v_compshare_v1_driver import MinimaxH3I2vCompshareV1Driver
        # 注册 MiniMax H3 优云智算标准图生视频（FL2VA 首尾帧工作流自托管）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_I2V_COMPSHARE_V1,
            MinimaxH3I2vCompshareV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3I2vCompshareV1Driver: {e}")

    try:
        from .minimax_h3_keyframe_ref_compshare_v1_driver import MinimaxH3KeyframeRefCompshareV1Driver
        # 注册 MiniMax H3 优云智算首帧参考混合生视频（6 图槽 + 2 音频）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,
            MinimaxH3KeyframeRefCompshareV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3KeyframeRefCompshareV1Driver: {e}")

    try:
        from .digital_human_minimax_h3_compshare_v1_driver import DigitalHumanMinimaxH3CompshareV1Driver
        # 注册 MiniMax H3 优云智算数字人固定镜头（音频驱动口型工作流自托管）
        VideoDriverFactory.register_driver(
            DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,
            DigitalHumanMinimaxH3CompshareV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import DigitalHumanMinimaxH3CompshareV1Driver: {e}")

    try:
        from .minimax_h3_autodl_pro_v1_driver import MinimaxH3ReferenceAutodlProV1Driver
        # 注册 MiniMax H3 AutoDL Pro 自托管 ComfyUI 参考生（与仙宫云同 ref2v 工作流，
        # 实例池 autodl_pro：开发者 Token + 固定实例按需开关机，空闲自动关机停费）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,
            MinimaxH3ReferenceAutodlProV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3ReferenceAutodlProV1Driver: {e}")

    try:
        driver_module = import_module(".minimax_h3_i2v_autodl_pro_v1_driver", __package__)
        # 注册 MiniMax H3 AutoDL Pro 自托管 ComfyUI 首尾帧（复用仙宫云 FL2VA 工作流）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_I2V_AUTODL_PRO_V1,
            driver_module.MinimaxH3I2vAutodlProV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3I2vAutodlProV1Driver: {e}")

    try:
        from .minimax_h3_yijiantong_v1_driver import (
            MinimaxH3CharReplaceYijiantongV1Driver,
            MinimaxH3I2vYijiantongV1Driver,
            MinimaxH3KeyframeRefYijiantongV1Driver,
            MinimaxH3ReferenceYijiantongV1Driver,
        )
        # 注册 MiniMax H3 智剧一键通四能力（任务式托管 API：提交 + 轮询，无实例池；
        # 素材逻辑复用仙宫云子类，仅传输层不同）
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
            MinimaxH3ReferenceYijiantongV1Driver,
        )
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,
            MinimaxH3I2vYijiantongV1Driver,
        )
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
            MinimaxH3KeyframeRefYijiantongV1Driver,
        )
        VideoDriverFactory.register_driver(
            DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
            MinimaxH3CharReplaceYijiantongV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import MinimaxH3*YijiantongV1Driver: {e}")

    try:
        from .video_watermark_runninghub_v1_driver import VideoWatermarkRunninghubV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDEO_WATERMARK_RUNNINGHUB_V1,
            VideoWatermarkRunninghubV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import VideoWatermarkRunninghubV1Driver: {e}")

    try:
        from .video_enhance_runninghub_v1_driver import VideoEnhanceRunninghubV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDEO_ENHANCE_RUNNINGHUB_V1,
            VideoEnhanceRunninghubV1Driver,
        )
    except ImportError as e:
        logger.warning(f"Failed to import VideoEnhanceRunninghubV1Driver: {e}")

    try:
        from .vidu_default_driver import ViduDefaultDriver
        # 注册 Vidu 默认驱动
        VideoDriverFactory.register_driver(DriverImplementation.VIDU_DEFAULT, ViduDefaultDriver)
    except ImportError as e:
        logger.warning(f"Failed to import ViduDefaultDriver: {e}")

    try:
        from .vidu_q2_driver import ViduQ2Driver
        # 注册 Vidu Q2 驱动
        VideoDriverFactory.register_driver(DriverImplementation.VIDU_Q2, ViduQ2Driver)
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ2Driver: {e}")

    try:
        from .seedream_volcengine_v1_driver import Seedream5VolcengineV1Driver
        # 注册 Seedream 5.0 火山引擎 v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.SEEDREAM5_VOLCENGINE_V1, Seedream5VolcengineV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedream5VolcengineV1Driver: {e}")

    try:
        from .seedance_volcengine_v1_driver import (
            Seedance15ProVolcengineV1Driver,
            Seedance20FastVolcengineV1Driver,
            Seedance20VolcengineV1Driver,
            Seedance20MiniVolcengineV1Driver,
            Seedance25VolcengineV1Driver,
            Seedance25FlashVolcengineV1Driver,
            Seedance26VolcengineV1Driver,
            Seedance26FlashVolcengineV1Driver
        )
        # 注册 Seedance 火山引擎 v1 版本（8 个模型）
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_1_5_PRO_VOLCENGINE_V1, Seedance15ProVolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_V1, Seedance20FastVolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1, Seedance20VolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_V1, Seedance20MiniVolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1, Seedance25VolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1, Seedance25FlashVolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1, Seedance26VolcengineV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1, Seedance26FlashVolcengineV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedance drivers: {e}")

    # Seedream 火山引擎海外版驱动注册
    try:
        from .seedream_volcengine_oversea_v1_driver import Seedream5VolcengineOverseaV1Driver
        VideoDriverFactory.register_driver(DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1, Seedream5VolcengineOverseaV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedream5VolcengineOverseaV1Driver: {e}")

    # Seedance 火山引擎海外版驱动注册
    try:
        from .seedance_volcengine_oversea_v1_driver import (
            Seedance20FastVolcengineOverseaV1Driver,
            Seedance20VolcengineOverseaV1Driver,
            Seedance20MiniVolcengineOverseaV1Driver
        )
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1, Seedance20FastVolcengineOverseaV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1, Seedance20VolcengineOverseaV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1, Seedance20MiniVolcengineOverseaV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedance Oversea drivers: {e}")

    # Seedance kkidc 网关驱动注册（火山 Seedance 的二次封装网关）
    try:
        from .seedance_kkidc_v1_driver import (
            Seedance20FastKkidcV1Driver,
            Seedance20KkidcV1Driver,
            Seedance20MiniKkidcV1Driver
        )
        # 注册 Seedance kkidc v1 版本（3 个模型：2.0 / 2.0 Fast / 2.0 Mini）
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_FAST_KKIDC_V1, Seedance20FastKkidcV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_KKIDC_V1, Seedance20KkidcV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_MINI_KKIDC_V1, Seedance20MiniKkidcV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedance kkidc drivers: {e}")

    # Seedance huimengi 网关驱动注册（慧梦，Seedance 2.0 / 2.5 二次封装网关）
    try:
        from .seedance_huimengi_v1_driver import (
            Seedance20FastHuimengiV1Driver,
            Seedance20HuimengiV1Driver,
            Seedance20MiniHuimengiV1Driver,
            Seedance25HuimengiV1Driver,
        )
        # 注册 Seedance huimengi v1 版本（4 个模型：2.0 / 2.0 Fast / 2.0 Mini / 2.5）
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_FAST_HUIMENGI_V1, Seedance20FastHuimengiV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_HUIMENGI_V1, Seedance20HuimengiV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_MINI_HUIMENGI_V1, Seedance20MiniHuimengiV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_5_HUIMENGI_V1, Seedance25HuimengiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedance huimengi drivers: {e}")

    # Seedance TopenRouter 网关驱动注册（火山方舟同构协议，真人素材经平台素材库加白）
    try:
        from .seedance_topenrouter_v1_driver import (
            Seedance20FastTopenrouterV1Driver,
            Seedance20TopenrouterV1Driver,
            Seedance20MiniTopenrouterV1Driver,
            Seedance25TopenrouterV1Driver,
            Seedance25FlashTopenrouterV1Driver,
            Seedance26TopenrouterV1Driver,
            Seedance26FlashTopenrouterV1Driver,
        )
        # 注册 Seedance TopenRouter v1 版本（7 个模型：2.0 / 2.0 Fast / 2.0 Mini / 2.5 / 2.5 Flash / 2.6 / 2.6 Flash）
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_FAST_TOPENROUTER_V1, Seedance20FastTopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_TOPENROUTER_V1, Seedance20TopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_0_MINI_TOPENROUTER_V1, Seedance20MiniTopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_5_TOPENROUTER_V1, Seedance25TopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_5_FLASH_TOPENROUTER_V1, Seedance25FlashTopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_6_TOPENROUTER_V1, Seedance26TopenrouterV1Driver)
        VideoDriverFactory.register_driver(DriverImplementation.SEEDANCE_2_6_FLASH_TOPENROUTER_V1, Seedance26FlashTopenrouterV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import Seedance topenrouter drivers: {e}")

    try:
        from .qwen_multi_angle_runninghub_v1_driver import QwenMultiAngleRunninghubV1Driver
        # 注册 Qwen Multi-Angle RunningHub v1 版本
        VideoDriverFactory.register_driver(DriverImplementation.QWEN_MULTI_ANGLE_RUNNINGHUB_V1, QwenMultiAngleRunninghubV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import QwenMultiAngleRunninghubV1Driver: {e}")

    try:
        from .runninghub_ai_app_image_v1_driver import RunninghubAiAppImageV1Driver
        # 注册 qwenimage2.1（RunningHub AI App 图片 v1，图片编辑 + 文生图）
        VideoDriverFactory.register_driver(DriverImplementation.RUNNINGHUB_AI_APP_IMAGE_V1, RunninghubAiAppImageV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import RunninghubAiAppImageV1Driver: {e}")

    try:
        from .runninghub_ai_app_moss_v1_driver import RunninghubAiAppMossV1Driver
        # 注册 moss 文生图（RunningHub OpenAPI v2 AI App，仅文生图）
        VideoDriverFactory.register_driver(DriverImplementation.RUNNINGHUB_AI_APP_MOSS_V1, RunninghubAiAppMossV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import RunninghubAiAppMossV1Driver: {e}")

    # Grok 通用聚合站点驱动注册（无条件注册，配置检查在运行时进行）
    try:
        from .grok_common_v1_driver import (
            GrokCommonSite0V1Driver,
            GrokCommonSite1V1Driver,
            GrokCommonSite2V1Driver,
            GrokCommonSite3V1Driver,
            GrokCommonSite4V1Driver,
            GrokCommonSite5V1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.GROK_COMMON_SITE0_V1, GrokCommonSite0V1Driver),
            (DriverImplementation.GROK_COMMON_SITE1_V1, GrokCommonSite1V1Driver),
            (DriverImplementation.GROK_COMMON_SITE2_V1, GrokCommonSite2V1Driver),
            (DriverImplementation.GROK_COMMON_SITE3_V1, GrokCommonSite3V1Driver),
            (DriverImplementation.GROK_COMMON_SITE4_V1, GrokCommonSite4V1Driver),
            (DriverImplementation.GROK_COMMON_SITE5_V1, GrokCommonSite5V1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import GrokCommon site drivers: {e}")

    # Grok huimengi 网关驱动注册（慧梦，grok-video-channel）
    try:
        from .grok_huimengi_v1_driver import GrokHuimengiV1Driver
        VideoDriverFactory.register_driver(DriverImplementation.GROK_HUIMENGI_V1, GrokHuimengiV1Driver)
    except ImportError as e:
        logger.warning(f"Failed to import GrokHuimengiV1Driver: {e}")

    try:
        from .happy_horse_dashscope_v1_driver import HappyHorseDashscopeV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.HAPPY_HORSE_DASHSCOPE_V1,
            HappyHorseDashscopeV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import HappyHorseDashscopeV1Driver: {e}")

    try:
        from .happy_horse_dashscope_v1_driver import HappyHorseDashscopeR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.HAPPY_HORSE_DASHSCOPE_R2V_V1,
            HappyHorseDashscopeR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import HappyHorseDashscopeR2VV1Driver: {e}")

    try:
        from .happy_horse_dashscope_v1_driver import HappyHorseDashscopeT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.HAPPY_HORSE_DASHSCOPE_T2V_V1,
            HappyHorseDashscopeT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import HappyHorseDashscopeT2VV1Driver: {e}")

    # Wan3.0 阿里云百炼驱动注册（标准版 / 高速版，配置检查在运行时进行）
    try:
        from .wan3_dashscope_v1_driver import Wan3DashscopeV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_V1,
            Wan3DashscopeV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3DashscopeV1Driver: {e}")

    try:
        from .wan3_dashscope_v1_driver import Wan3DashscopeR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_R2V_V1,
            Wan3DashscopeR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3DashscopeR2VV1Driver: {e}")

    try:
        from .wan3_dashscope_v1_driver import Wan3DashscopeT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_T2V_V1,
            Wan3DashscopeT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3DashscopeT2VV1Driver: {e}")

    try:
        from .wan3_dashscope_v1_driver import Wan3VideoPrimeDashscopeV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_V1,
            Wan3VideoPrimeDashscopeV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeDashscopeV1Driver: {e}")

    try:
        from .wan3_dashscope_v1_driver import Wan3VideoPrimeDashscopeR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1,
            Wan3VideoPrimeDashscopeR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeDashscopeR2VV1Driver: {e}")

    try:
        from .wan3_dashscope_v1_driver import Wan3VideoPrimeDashscopeT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1,
            Wan3VideoPrimeDashscopeT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeDashscopeT2VV1Driver: {e}")

    # Wan3.0 AutoDL.Art 转发驱动注册（使用 autodl_cheap.api_key，协议同 DashScope 版）
    try:
        from .wan3_autodl_v1_driver import Wan3AutodlV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_AUTODL_V1,
            Wan3AutodlV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3AutodlV1Driver: {e}")

    try:
        from .wan3_autodl_v1_driver import Wan3AutodlR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_AUTODL_R2V_V1,
            Wan3AutodlR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3AutodlR2VV1Driver: {e}")

    try:
        from .wan3_autodl_v1_driver import Wan3AutodlT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_AUTODL_T2V_V1,
            Wan3AutodlT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3AutodlT2VV1Driver: {e}")

    # Wan3.0 AutoDL.Art 转发 高速版（wan3.0-video-prime，与标准版同密钥/同端点）
    try:
        from .wan3_autodl_v1_driver import Wan3VideoPrimeAutodlV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_V1,
            Wan3VideoPrimeAutodlV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeAutodlV1Driver: {e}")

    try:
        from .wan3_autodl_v1_driver import Wan3VideoPrimeAutodlR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,
            Wan3VideoPrimeAutodlR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeAutodlR2VV1Driver: {e}")

    try:
        from .wan3_autodl_v1_driver import Wan3VideoPrimeAutodlT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,
            Wan3VideoPrimeAutodlT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import Wan3VideoPrimeAutodlT2VV1Driver: {e}")

    try:
        from .happywan_dashscope_v1_driver import (
            HappyWanDashscopeV1Driver,
            HappyWanDashscopeR2VV1Driver,
            HappyWanDashscopeT2VV1Driver,
            HappyWanPrimeDashscopeV1Driver,
            HappyWanPrimeDashscopeR2VV1Driver,
            HappyWanPrimeDashscopeT2VV1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.HAPPYWAN_DASHSCOPE_V1, HappyWanDashscopeV1Driver),
            (DriverImplementation.HAPPYWAN_DASHSCOPE_R2V_V1, HappyWanDashscopeR2VV1Driver),
            (DriverImplementation.HAPPYWAN_DASHSCOPE_T2V_V1, HappyWanDashscopeT2VV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_V1, HappyWanPrimeDashscopeV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1, HappyWanPrimeDashscopeR2VV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1, HappyWanPrimeDashscopeT2VV1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import HappyWan Dashscope drivers: {e}")

    try:
        from .happywan_topenrouter_v1_driver import (
            HappyWanTopenrouterV1Driver,
            HappyWanTopenrouterR2VV1Driver,
            HappyWanTopenrouterT2VV1Driver,
            HappyWanPrimeTopenrouterV1Driver,
            HappyWanPrimeTopenrouterR2VV1Driver,
            HappyWanPrimeTopenrouterT2VV1Driver,
        )
        for impl_name, driver_class in [
            (DriverImplementation.HAPPYWAN_TOPENROUTER_V1, HappyWanTopenrouterV1Driver),
            (DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1, HappyWanTopenrouterR2VV1Driver),
            (DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1, HappyWanTopenrouterT2VV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1, HappyWanPrimeTopenrouterV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1, HappyWanPrimeTopenrouterR2VV1Driver),
            (DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1, HappyWanPrimeTopenrouterT2VV1Driver),
        ]:
            VideoDriverFactory.register_driver(impl_name, driver_class)
    except ImportError as e:
        logger.warning(f"Failed to import HappyWan TopenRouter drivers: {e}")

    # Vidu Q3 官方驱动注册（turbo / pro，配置检查在运行时进行）
    try:
        from .vidu_q3_driver import ViduQ3TurboV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_I2V_TURBO_V1,
            ViduQ3TurboV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3TurboV1Driver: {e}")

    try:
        from .vidu_q3_driver import ViduQ3ProV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_I2V_PRO_V1,
            ViduQ3ProV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3ProV1Driver: {e}")

    try:
        from .vidu_q3_driver import ViduQ3TurboR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_R2V_TURBO_V1,
            ViduQ3TurboR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3TurboR2VV1Driver: {e}")

    try:
        from .vidu_q3_driver import ViduQ3ProR2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_R2V_PRO_V1,
            ViduQ3ProR2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3ProR2VV1Driver: {e}")

    try:
        from .vidu_q3_driver import ViduQ3TurboT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_T2V_TURBO_V1,
            ViduQ3TurboT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3TurboT2VV1Driver: {e}")

    try:
        from .vidu_q3_driver import ViduQ3ProT2VV1Driver
        VideoDriverFactory.register_driver(
            DriverImplementation.VIDU_Q3_T2V_PRO_V1,
            ViduQ3ProT2VV1Driver
        )
    except ImportError as e:
        logger.warning(f"Failed to import ViduQ3ProT2VV1Driver: {e}")

    logger.info(f"Registered {len(VideoDriverFactory.get_supported_drivers())} video drivers")
