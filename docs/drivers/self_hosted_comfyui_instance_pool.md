# 自托管 ComfyUI 实例池（平台无关）

## 目标与定位

`task/visual_drivers/comfyui_instance_pool.py` 提供平台无关的多实例调度能力：成员解析、
原子预留、least_busy / round_robin 选择、实例级熔断与拥堵冷却、任务-实例绑定、独立
空闲看门狗和 fork 安全。平台（仙宫云、后续优云智算 CompShare、AutoDL Pro 等）只需实现
状态查询、开关机与 ComfyUI 地址解析 hook，不复制池算法。

首个生产 adapter 为 `task/visual_drivers/xiangongyun_instance_manager.py`；本文件描述
通用契约，平台专属 API/镜像/计费见对应平台文档（如
[xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md)）。

## 平台 adapter 契约

子类继承 `BaseComfyUIInstanceManager`，设置：

- `config_prefix`：动态配置前缀，例如 `xiangongyun`。
- `provider_name`：绑定与跨进程锁使用的 provider 名。
- 平台超时：boot、ComfyUI 就绪、状态缓存、空闲轮询间隔等。

必须实现：

- `_query_instance_status(member, cfg) -> str | None`
- `_request_boot(member, cfg)`
- `_request_shutdown(member, cfg)`
- `_resolve_comfyui_base(member, cfg)`

可选 hook：

- `_before_boot`：开机前置检查（如 AutoDL 余额闸门）。
- `_on_watchdog`：看门狗平台扩展，不得改变通用空闲关机判定。
- `_on_shutdown_error`：关机失败告警。

通用层负责 `/system_stats` 就绪探测与 `/queue` 深度查询；平台 hook 返回的具体地址
可带端口/协议差异。

## 配置形态

成员 0 保留为旧单实例兼容入口；扩展槽为字符串键位：

```yaml
<prefix>:
  instance_uuid: ""        # 成员 0
  pool:
    strategy: "least_busy" # least_busy | round_robin
    "1": {instance_uuid: "", note: ""}
    # ...
```

默认全池上限 `COMFYUI_INSTANCE_POOL_MAX=8`（包含成员 0）。成员按 slot 稳定排序、
去空、按实例 ID 去重；热更新时保留仍存在成员的运行态。仅配置一台时，acquire 保留
旧 ComfyUI 排队语义，不因 `/queue` 非空拒绝任务；多台时默认每台一个活跃生成任务。

## 并发与锁

每实例独立 `lifecycle_lock`，状态字段、任务映射由池锁保护；平台/ComfyUI 网络请求
不持池锁。`acquire_instance(task_key, exclude=(), on_reserved=None)`：

1. 获取按 provider 命名的 MySQL 锁（`services/comfyui_instance_pool_db.py`）。
2. 在该锁内重新读配置并原子选择、预留实例。
3. 调用 `on_reserved(instance_id)`，通常由驱动同步持久化任务绑定；失败会立即释放预留。
4. 释放 DB 锁后才执行开机、就绪和队列检查。

Admin 的入池、替换、销毁也使用同一把 provider 锁，因此调度器「已预留+绑定落库」与
管理端「活跃检查+配置变更/销毁」互斥。Web/事件循环线程必须经 `asyncio.to_thread`
进入管理器。

## 熔断、拥堵与失败语义

- 连续基础设施失败达到 `COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD` 后熔断；冷却到期
  只允许一个 half-open 探测，探测失败指数退避并封顶，成功才复位。
- ComfyUI `/queue` 深度超阈值只设置 `busy_until`，不增加 fail_count；半开实例忙碌会
  释放探测位，冷却后可再次探测。
- 实例就绪不等于提交成功：`fail_count` 只在驱动获得有效 `prompt_id` 后清零。
- 所有实例忙碌/冷却时抛 `InstancePoolBusyError`，上层应按 `UPSTREAM_CONGESTED`
  延迟重试且不得消耗任务失败次数。
- 平台连接错误可安全换实例；HTTP 响应或读写超时等“结果未知”场景不得换实例，也不得
  跨供应商切换实现方。

## 任务绑定与重启恢复

驱动在 acquire 的 `on_reserved` 回调内把通用绑定写入 `ai_tools.extra_config`：

```json
{
  "comfyui_instance": {
    "provider": "<provider>",
    "instance_id": "<平台实例 ID>"
  }
}
```

提交成功后，调度器在 CAS 中一次写入 `project_id + extra_config`。轮询前驱动读取该
绑定并恢复管理器内存映射；服务重启后仍必须轮询原实例，不能跨实例查 `prompt_id`。
恢复绑定只计数一次，release 按 `task_key` 扣减自己的预留，终态重复释放为幂等 no-op。

## 看门狗

一个池一个 daemon 线程，逐实例独立判断：无活跃/预留计数、平台 running、空闲超时、
ComfyUI `/queue` 空，才执行平台关机；关机前在实例锁与池锁内复查计数。单实例异常
不阻断其他实例；fork 子进程必须先 pid 守卫，不碰共享锁、不启动看门狗。

## 管理界面与 provider 注册

`task/visual_drivers/comfyui_instance_pool_registry.py` 维护 provider 注册表；管理后台
「自托管实例池」页面和 `/api/admin/comfyui-instance-pools*` API 都从注册表解析 provider，
不写死仙宫云。注册字段包括：

- `provider/config_prefix/label/pool_max`。
- `legacy_implementation_id`：仅迁移期平台需要（如仙宫云 112）。
- `capabilities`：声明 `provision/destroy` 能力及 provider 特有端点模板/前端动作。

仙宫云在注册表模块加载时自动注册。后续 CompShare/优云智算接入时：实现四个平台 hook，
创建自己的开通/销毁端点，然后注册一条 `PoolProviderSpec` 即可出现在同一个管理页面；
不要修改通用选择、熔断、看门狗或管理 API。

管理页支持：8 槽位成员列表、实例 ID/备注编辑、策略切换、运行态展示、重置熔断、
从池移除、能力内的平台销毁。「从池移除」只清除本系统绑定，绝不调用云平台销毁。

## 测试

- `tests/base/test_comfyui_instance_pool.py`：fake adapter 覆盖成员解析、并发预留、
  策略、熔断/半开、busy 独立、回调顺序、恢复计数与看门狗。
- `tests/base/test_comfyui_instance_pool_registry.py`：provider 注册/查询/重复注册。
- `tests/api/test_admin_comfyui_instance_pool.py`：fake provider 复用通用管理 API，
  证明界面与接口未绑定仙宫云。
- `tests/base/test_xiangongyun_instance_manager.py` / `tests/api/test_admin_xgy_provision.py`：
  仙宫云 adapter 与开通/销毁端点。
- `web/tests/admin_self_hosted_instance_pool.test.js`：管理页 provider 切换、槽位编辑、
  摘池/销毁分流与策略保存。
- `tests/task/test_visual_task_uncertain_submission.py`：结果未知时禁止企业版跨实现方
  重试。
