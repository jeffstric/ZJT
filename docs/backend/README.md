# 后端配置文档

本目录包含与后端配置、驱动管理、任务队列相关的文档。

## 文档列表

| 文档 | 说明 |
|------|------|
| [driver_config_requirements.md](./driver_config_requirements.md) | 驱动配置参数要求（API Token 配置） |
| [dynamic_config_management.md](./dynamic_config_management.md) | 动态配置管理（数据库配置优先级） |
| [ollama_local_model.md](./ollama_local_model.md) | Ollama 本地模型配置 |
| [vllm_local_model.md](./vllm_local_model.md) | vLLM 本地推理配置（Qwen4-35B-A3B / 历史 qwen3.8:27b） |
| [quick-config-guide.md](./quick-config-guide.md) | 快速配置指南 |
| [runninghub_concurrency_control.md](./runninghub_concurrency_control.md) | RunningHub 并发控制机制 |
| [task_queue_management.md](./task_queue_management.md) | 任务队列管理机制（重试、过期处理） |
| [reasoning_content_passthrough.md](./reasoning_content_passthrough.md) | 推理模型 reasoning_content 回传机制 |
| [pipeline_steps.md](./pipeline_steps.md) | AI Tools 流水线步骤机制（预处理、失败重试） |
| [implementation_lock.md](./implementation_lock.md) | 用户固定供应商：失败不切换实现方 |
| [wx_group_guide.md](./wx_group_guide.md) | 注册后官方微信群引导（开关、触点、常驻入口） |
| [frontend_ui_visibility.md](./frontend_ui_visibility.md) | 社交图标 / 意见反馈个人微信二维码可配置隐藏与换图 |
| [invite_commission.md](./invite_commission.md) | 邀请算力奖励、渠道佣金门控（管理员开启）与提现 |
| [model_catalog_and_recommendations.md](./model_catalog_and_recommendations.md) | 场景模型目录：性价比/效果双档与供应商折叠 |
| [implementation_power_frontend_dispatch.md](./implementation_power_frontend_dispatch.md) | 实现方算力前端下发机制与用户偏好分档价格扁平化修复 |
| [wechat_openid_relay.md](./wechat_openid_relay.md) | 微信内 openid 中转（固定出口 IP）：主站配置、squid 部署、巡检与运维 |
| [wechat_openid_relay_enable.md](./wechat_openid_relay_enable.md) | 微信内 openid 中转：开启操作手册（前置条件、配置、巡检、开启、回滚） |
| 用户模块（接口模块） | 商业版能力：代码、测试与设计文档位于 enterprise 仓
  `doc/user_modules*.md`（运行时 `enterprise/module_runtime/`，路由 `enterprise/routes/`，
  服务 `enterprise/services/user_module_*`）。核心仅保留接缝：常量与 ABI 契约
  （`config/constant.py`、`config/user_module_abi.json`）、alembic 迁移、
  `dashboard features.user_modules` 开关与前端锁定卡片。 |
