# 自托管 ComfyUI 实例池（平台无关）

## 目标与定位

`task/visual_drivers/comfyui_instance_pool.py` 提供平台无关的多实例调度能力：成员解析、
原子预留、least_busy / round_robin 选择、实例级熔断与拥堵冷却、任务-实例绑定、独立
空闲看门狗和 fork 安全。平台（仙宫云、优云智算 CompShare、AutoDL Pro 等）只需实现
状态查询、开关机与 ComfyUI 地址解析 hook，不复制池算法。

首个生产 adapter 为 `task/visual_drivers/xiangongyun_instance_manager.py`；本文件描述
通用契约，平台专属 API/镜像/计费见对应平台文档（如
[xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md)）。

新建自托管 H3 任务使用实现方 ID `128–137`，GPT Image 2.6 沿用已发布的 `112–125`。
Alembic `no_171` 保留原 revision，升级和回滚均为无数据变更的操作。早期开发分支若曾用
冲突编号写入测试任务，不能仅凭实现方数字识别来源。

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
- `_ensure_service_started(member, cfg, comfyui_base)`：**平台 running 但 ComfyUI 未就绪时的
  兜底拉起**（`ensure_instance_running` 在平台状态已是 running 的分支调用）。返回当前是否
  已就绪；实现方必须自带冷却闸门（就绪轮询每 `status_poll_interval` 走一轮）。默认 no-op。
  AutoDL Pro 用 SSH 执行镜像内幂等入口（2026-12-01 事故：控制台手动开机的实例不会执行
  `start_command`，平台 running 但服务永远不起、且因状态恒为 running 而不自愈）；
  优云智算在 `_resolve_comfyui_base` 内已实现同等兜底（含端口放行三态判定），未接入本 hook。
- `_on_comfyui_unreachable(member, cfg, base, consecutive_checks)`：看门狗判定服务死亡
  （连续 N 次 `/queue` 探不通）时的告警扩展，关机动作由通用层执行。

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

锁函数（`comfyui_instance_pool_db_lock`）的实现约束：

- 连接池（`model/database.py`）固定 `DictCursor`，查询结果是 dict：`GET_LOCK` 结果经
  `AS acquired` 别名按列名读取，禁止 `row[0]` 下标访问。
- 未获锁（`GET_LOCK` 返回 0=等待超时、NULL=出错）直接抛 503，此时本会话不持锁；
  获锁后的全部路径经 `finally` 执行 `RELEASE_LOCK`。命名锁不随事务回滚释放，
  任何在获锁之后、`finally` 之前抛出的异常，都会让锁随池连接长期泄漏。
- 锁内读配置走同线程嵌套取连接：持锁连接不在空闲缓存里，嵌套查询必然拿到另一条
  物理连接（`test_nested_pool_query_inside_lock_does_not_reuse_lock_connection`）。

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

### 永久性故障（实例在平台侧已不存在）

熔断指数退避只适用于**瞬时**故障。实例被释放/销毁属**不可重试**故障：重试永远不会
成功，若按瞬时故障处理会被退避拖成数小时的「假活跃任务」（2026-12-01 事故：AutoDL Pro
槽位 0 的死实例让任务 #569 重试 30 次、跨 17 小时才落终态，同期管理端改槽位被 409
锁死）。

判定与处置链路：

1. 平台 adapter 覆写 `_is_permanent_failure(exc)` 声明自己的口径：
   - AutoDL Pro：`AutodlProApiError.code == "RecordNotFoundError"`，或 msg 含
     「未查询到相关实例」。
   - 仙宫云：`XiangongyunApiError.msg` 含「不存在/not found/已删除/已销毁」，或 HTTP 404。
   - 优云智算：`CompshareApiError` 含「实例不存在/不存在或不可见」。
2. 通用层 `query_instance_status` 命中后调 `_mark_dead()` 置 `permanently_dead`，
   抛 `InstancePoolDeadError`（`InstancePoolUnavailableError` 子类，
   **与可重试的 `InstancePoolBusyError` 严格分开**）。
3. 已标记 dead 的实例：候选选择跳过、看门狗跳过（不再刷「状态查询失败」日志）、
   `report_instance_failure` 直接返回（不再重开熔断）。
4. 池内**全部**实例 dead → `_reserve_candidate` 抛 `InstancePoolDeadError`；驱动把它翻成
   `retry=False`，调度器走 `_handle_task_failure`：CAS 置 FAILED + 退算力 + 释放绑定，
   用户约 1 分钟内看到失败与退款。
5. 提交后在途任务轮询期遇到 dead → `_handle_unreachable` 立即判 `TASK_LOST`，不等
   `XGY_DEAD_CONFIRM_ROUNDS`。
6. 管理员在管理页重新保存该槽位（`register_provisioned_instance`）会清除 dead 标记，
   允许重新探测——对应「已在平台侧重建同名实例」的场景。

### 拥堵回队的边界

`retry_reason=UPSTREAM_CONGESTED` 回队（`task/visual_task.py:_requeue_upstream_congested`）
**不消耗 try_count**、不退算力——平台忙/池满不是用户的失败。因此这条路径必须由
「池内是否还有可用实例」来兜底：全部 dead 时抛 DeadError 直接判死，不会无限回队。
仍会「池内有活实例但全忙」而反复回队（真实容量不足），保持现状语义。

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

轮询判死（2026-11-27，仙宫云 base 驱动先行；ComfyUI queue/history 为内存态、
进程重启即清零）：`/history` 无条目时用 `/queue` 双查区分「在跑」与「已丢」，
两处均无 / 网关 5xx（实例 running）/ 实例非 running，连续 2 轮确认即判 FAILED
并告警释放实例；提交后 30 分钟绝对时限兜底。**轮询期不再 ensure_instance_running**
（running 实例的 120s 就绪等待是白等，关机实例的在途任务已必丢）——开机拉起只属于
提交路径。判死逻辑已随 base 驱动泛化：机制在 `SelfHostedComfyBaseDriver`
（self_hosted_comfy_base_driver.py，2026-12-02 拆出，provider 中立），provider 归属
（实例管理器/告警前缀/文案/绑定 provider）全部是 provider 层类属性，优云智算经
`CompshareComfyBaseDriver` 覆盖归属后整机制复用（判死观测表独立一份，两池解耦）；
Compshare 镜像内守护重启 ComfyUI 同样清内存态队列/历史，判死语义与仙宫云完全一致。
详见 xiangongyun_comfyui_api_config.md「状态轮询与判死」与
compshare_comfyui_api_config.md「驱动对接」。

## 看门狗

一个池一个 daemon 线程，逐实例独立判断：无活跃/预留计数、平台 running、空闲超时、
ComfyUI `/queue` 空，才执行平台关机；关机前在实例锁与池锁内复查计数。单实例异常
不阻断其他实例；fork 子进程必须先 pid 守卫，不碰共享锁、不启动看门狗。

### 「探不通」≠「繁忙」（2026-12-01 修正）

`/queue` 查询分三态：**深度 >0** = 繁忙（刷新 `last_activity`，不关机）；**深度 =0** =
空闲（走关机）；**查询失败（None）** = 服务探不通。旧实现把探不通并入繁忙，导致
「实例开着但 ComfyUI 已死」永远不会被空闲关机，实例空烧计费（真实事故：AutoDL Pro
¥1.68/时，GPU 利用率 0%）。

现行为：探不通**不刷新** `last_activity`，`InstanceState.queue_unreachable_checks` 连续
累加，达到 `COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS`（3 tick × 60s）后判定服务
死亡 → 调 `_on_comfyui_unreachable` 告警（平台可覆写）→ 执行关机；期间只要有一次
可读即清零。平台若在看门狗前自己拉起服务（如 compshare `_on_watchdog` 未就绪抛错
跳过关机），不会进入该判定。

### 自动关机总开关

`{prefix}.idle_shutdown_enabled`（缺省启用；`0/false/off/no` 关闭，热更新）。关闭后
看门狗在空闲阈值到达时只执行平台扩展 hook（余额告警等），**不探测 `/queue`、不关机**；
实例会持续计费直到人工/控制台关机。当前仅 AutoDL Pro 注册了该配置键
（`autodl_pro.idle_shutdown_enabled`），其它 provider 读取同名字段、缺省仍为启用。

**管理界面**：「自托管实例池」页面设置行有「空闲自动关机」勾选框 + 「空闲阈值（分钟）」
输入框，与分配策略一起通过
`PUT /api/admin/comfyui-instance-pools/{provider}/settings` 保存（请求体
`{strategy, idle_shutdown_enabled, idle_shutdown_minutes}`，三者均可单独提交）；
写入走 `batch_update_system_configs` upsert，键未落库时会自动创建，因此也同步出现在
后台「系统配置」列表里。关闭后页面会展示持续计费告警文案。

## 管理界面与 provider 注册

`task/visual_drivers/comfyui_instance_pool_registry.py` 维护 provider 注册表；管理后台
「自托管实例池」页面和 `/api/admin/comfyui-instance-pools*` API 都从注册表解析 provider，
不写死仙宫云。注册字段包括：

- `provider/config_prefix/label/pool_max`。
- `legacy_implementation_id`：用于识别未写入实例绑定的旧任务（如仙宫云参考生 128）。
- `capabilities`：声明 `provision/destroy` 能力及 provider 特有端点模板/前端动作。

仙宫云、优云智算（compshare，2026-11-26 接入）与 AutoDL Pro（autodl_pro，2026-11-30
接入；开发者 Token 凭据 + `_before_boot` 开机前余额闸门 + `_on_watchdog` 余额告警，
四 hook 之外无平台特例；capabilities 全 False——一键开通/销毁端点落地前管理页无
开通/销毁按钮）在注册表模块加载时自动注册。新增
provider 的套路：实现四个平台 hook（平台特有逻辑放子类，如 compshare 的 SSH 拉起与
端口自愈），创建自己的开通/销毁端点，然后注册一条 `PoolProviderSpec` 即可出现在同一个
管理页面；不要修改通用选择、熔断、看门狗或管理 API（compshare 接入全程通用层零改动，
仅凭据闸门通过 `_read_config` 把公钥+私钥映射进 `api_key`；AutoDL Pro 亦零改动，
`_read_config` 在通用配置之上追加 `min_balance_yuan`）。平台细节见
`compshare_comfyui_api_config.md` 与 `autodl_pro_comfyui_api_config.md`。

管理页支持：8 槽位成员列表、实例 ID/备注编辑、策略切换、运行态展示、重置熔断、
从池移除、能力内的平台销毁。「从池移除」只清除本系统绑定，绝不调用云平台销毁。
添加/编辑成员的弹窗内含平台字段：新建时可直接切换目标平台（切换后按目标平台
同槽位状态重建表单），编辑时平台只读（实例已绑定该平台，更换平台需移除后重加）。

### 「平台状态」与「ComfyUI 服务」分开展示（2026-12-01）

- **平台状态**列 = `runtime.status_cache`，即云平台 `/status` 原值（`running`/`shutdown`），
  语义只是「机器开着」。
- **ComfyUI 服务**列 = `runtime.comfyui_ready`（`comfyui_base` 是否已探活成功缓存）：
  就绪 / 未就绪 / —。平台 running 但该列为「未就绪」即为「实例开着、服务没起」，
  通常是控制台手动开机后实例内启动脚本未经 `start_command` 执行。

### 并发任务数口径

页面「活跃任务」列与顶部「本池并发任务 N」都用 **DB 跨进程计数**
（`AIToolsModel.list_active_comfyui_instance_tasks` / `count_active_comfyui_instance_tasks`），
与 409 拦截判定**完全同口径**。`runtime.active_tasks` 只是本进程内存计数，两者可能不同
（多 worker / fork 子进程场景），不要拿它判断「为什么改不了槽位」。
payload 字段：每个 member 带 `active_tasks_db` + `active_task_ids`，快照带
`active_tasks_total`。

### 实例禁用

`{prefix}.disabled`（槽位 0）与 `{prefix}.pool.{slot}.disabled`（扩展槽位）为字符串
配置（`1`/`0`），三家 provider 均已注册。禁用后：

- `_reserve_candidate` 跳过该实例，不再分配新任务；
- 实例仍留在池里、配置与运行态都保留；
- 全部实例被禁用 → 抛 `InstancePoolUnavailableError`（可重试，等管理员恢复），
  **不是** DeadError（不能因为管理员禁用就判死用户任务）。

典型用法：把实例设为禁用 → 等在途任务跑完（并发归 0）→ 手动关机省 GPU 费。

### 手动关机（与销毁的区别）

`POST /api/admin/comfyui-instance-pools/{provider}/members/{slot}/shutdown` →
`BaseComfyUIInstanceManager.shutdown_instance()`：

| 操作 | 平台侧效果 | 数据 | 可恢复 |
|---|---|---|---|
| 手动关机 | 停机，GPU 停止计费 | 保留 | 可再次开机 |
| 从池移除 | 平台侧无动作 | 保留 | 重新添加即可 |
| 销毁实例 | 真实释放云资源 | **丢失** | 不可恢复 |

关机前置校验：DB 跨进程活跃任务数与本进程内存计数**都**必须为 0，否则 409 并列出任务号。
已处于非运行状态时返回 `shutdown: false`（幂等，不报错）。

### 强制解绑摘池

`PUT .../members/{slot}`（body `force: true`）与 `DELETE .../members/{slot}?force=true`
在实例仍有活跃任务时不再直接 409，而是：

1. 列出阻塞任务号（`#569` 形式）；
2. 探测实例在平台侧是否还存在（`_is_permanent_failure` 通路），在 409 文案里明确
   「该实例在平台侧已不存在，建议强制摘池」/「仍存在，可等待任务完成或强制解绑」；
3. 管理员二次确认后带 `force` 重试：对每个活跃任务
   `release_instance` 归还计数 + 从 `extra_config` 删除 `comfyui_instance` 绑定，
   **不改任务 status**；
4. 任务下一轮重试重新 acquire，可改派到池内其他实例；若原实例已 dead，
   由永久失效判定负责最终收敛（置 FAILED + 退款）。

## 静态局域网实例（jeffS7，2026-11-25 机器侧就绪）

LAN 常开机（无开关机语义）是第四类平台形态：四个 hook 退化为最小实现——
`_query_instance_status` 恒 `running`、`_request_boot/_request_shutdown` no-op（**必须
no-op，否则空闲看门狗会去"关机"**；或把 `idle_shutdown_minutes` 配成极大值）、
`_resolve_comfyui_base` 直接返回 `http://192.168.10.112:8188`；`_read_config` 仍走
`{prefix}.*` 动态配置且 `api_key` 需非空占位（`is_configured`/`acquire_instance` 闸门）。
注册 `PoolProviderSpec` 时 `capabilities` 全 False（无开通/销毁 UI）。范本即
`tests/base/test_comfyui_instance_pool.py` 的 `FakeInstanceManager`。

机器（appuser 账号，`ssh -i ~/.ssh/appuser_rsa -p 8887 appuser@ssh.perseids.cn`）：
ComfyUI 0.46.0 + torch 2.15 cu132，systemd user unit `comfyui.service`（:8188，0.0.0.0，
`Restart=always`）；节点包 12 个（KJNodes/rgthree/VHS/Impact/Essentials/Comfyroll/mtb/
audio-sep/SoundFlow/QwenVL/vrgamedevgirl）；H3 权重 sha256 校验齐备
（ref2va/fl2va pruned int8_convrot 21G×2 + qwen3vl nvfp4 15.7G + 双 VAE）。
**同机 vLLM 已停用**（显存互斥，回滚见 servers/jeffS7.md）。

四条在用工作流原生模板（`task/visual_drivers/templates/`）：参考生
`minimax_h3_xiangongyun_ref2v_api.json`（27 节点，XGY E2E 同款）；图生视频
`minimax_h3_i2v_api.json`（2026-11-25 新建，官方 Comfy-Org i2v 子图展平，
`MiniMaxH3ImageToVideo` 直收首/尾帧槽）；数字人 `minimax_h3_dh_locked_api.json`
（2026-11-25 新建，RH 图剥离 UI 节点，`VRGDG_MiniMaxH3AudioDrive` 锁源音频，
**mtb 节点入参名是 `input` 不是 `value`**）；首帧参考与参考生同模板（槽位语义
137=首帧/156=角色参考/187=尾帧）。冒烟记录（704×1280，S7 A6000 48G）：
ref2v/i2v/kfref/dh 全部 h264+aac 通过，详见 servers/jeffS7.md 变更记录。

驱动接入注意：模板 132/136/137 等节点号的注入语义与 RunningHub webapp 不同，
打补丁按本仓库模板的 API 字段直写（width/height 字面量、`values.a` 帧数表达式、
seed 可在驱动侧随机化——当前模板 seed 固定，同提示词复现同片）。

## 故障排查

只读排查命令：

```sql
-- NULL=空闲；非空为持锁连接 ID
SELECT IS_USED_LOCK('xiangongyun_instance_pool_config');
-- 必须带 env 列：system_config 按 env 分行（唯一键 uk_env_key）
SELECT env, config_key, config_value FROM system_config
WHERE config_key LIKE 'xiangongyun%' ORDER BY config_key, env;
```

| 现象 | 判读 |
| --- | --- |
| 任务提交即失败，提示「服务异常，请联系技术支持」，`project_id` 为空且 `extra_config` 无 `comfyui_instance` | 失败在 acquire 阶段（未绑定实例）。看 `仙宫云提交异常` 的 traceback 末行 |
| 日志出现 `Database connection error: ...` | 这是 `get_db_connection` 对 with 体内**任何**异常的兜底日志，不代表连接故障；以其中的异常类型为准（`KeyError`/`HTTPException` 均非 DB 错误） |
| 只有 `Task failed: <id>, retry count: N` 而无 ERROR，`ai_tools.status=4` | 任务在等 param_prepare 流水线步骤（如 h3_prompt_optimize 调 LLM），是正常轮询退避，不是失败；这些轮次会消耗 `tasks.try_count` |
| 池键 `xiangongyun.pool.*` 每键多行 | 按设计每个已存在的 env 各一行（迁移 `no_167` 幂等种入），不是重复数据 |
| `IS_USED_LOCK` 长期非空且当前无在途变更 | 命名锁被泄漏，持锁连接仍在某进程的池里。修复代码后须重启该进程；`KILL <连接 ID>` 可即时释放 |

事故记录（2026-11-24，任务 561，池化上线后首个真实任务）：锁函数用 `row[0]` 读
`DictCursor` 结果抛 `KeyError: 0`，每次 acquire 必失败，兜底日志把它包装成
`Database connection error: 0` 把排查带向连接池/启动方式；且异常先于 `RELEASE_LOCK`，
调度器进程的池连接一直持有命名锁；管理端走同一把锁的 7 处调用同样抛 `KeyError`（HTTP 500）。
修复为 `AS acquired` 按列名取值，并由 `tests/base/test_comfyui_instance_pool_db_lock.py` 在
真实测试库上执行锁函数——其余池测试都把锁替换为 `nullcontext`，覆盖不到这条路径。

修复后真实 E2E（2026-11-25，标准 `start.bat` 启动，任务 562，复刻 561 的提交：
multi_reference / 480P / 2 图）全链路通过：acquire 持锁并落库绑定（00:10:45）→ 开机与
ComfyUI 就绪约 2 分钟 → 上传 2 张参考图（png 经本地 URL 下载 + webp）并提交 → ComfyUI
执行 93.7s → 转存 CDN → 下载队列落盘 480×864 / 124 帧 / H.264+AAC（00:16:09 完成）→
空闲 10 分钟后看门狗自动关机（00:26:46，平台当秒停止 GPU 计费）；管理端持锁接口
`reset-circuit` 返回 200。

轮询提示：RUNNING 轮询与失败重试共用 `calculate_next_retry_delay`（`3×2^(n-1)`，封顶
`VIDEO_TASK_RETRY_DELAY_MAX_SECONDS=96`），所以上游完成后最晚约 96s 才被发现，属既定设计。

## 测试

- `tests/base/test_comfyui_instance_pool_db_lock.py`：真实测试库 + 真实连接池执行锁函数
  （获取/释放、临界区异常释放、锁被占 503、缓存失效、561 的 acquire 调用栈）。
- `tests/base/test_comfyui_instance_pool.py`：fake adapter 覆盖成员解析、并发预留、
  策略、熔断/半开、busy 独立、回调顺序、恢复计数与看门狗；**另覆盖永久失效
  （dead 标记 / 跳过分配 / 全 dead 抛 DeadError / 不重开熔断 / 看门狗跳过 /
  重新保存清除标记）、禁用实例（跳过 / 全禁用抛 Unavailable 而非 Dead）与
  手动关机（成功 / 有活跃任务拒绝 / 已停机幂等）**。
- `tests/base/test_comfyui_instance_pool_registry.py`：provider 注册/查询/重复注册。
- `tests/api/test_admin_comfyui_instance_pool.py`：fake provider 复用通用管理 API，
  证明界面与接口未绑定仙宫云；**另覆盖 409 带任务号与平台存活判定、force 解绑摘池
  （任务 status 不变）、disabled 写入（含槽位 0 不覆盖 instance_uuid）、
  `active_tasks_db`/`active_task_ids` 口径、手动关机的并发校验**。
- `tests/task/test_visual_task_pool_congested_requeue.py`：拥堵回队契约——
  不消耗 try_count、延迟取 `COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS`、
  DeadError 与 BusyError 语义分离（2026-12-01 事故补覆盖）。
- `tests/base/test_xiangongyun_instance_manager.py` / `tests/api/test_admin_xgy_provision.py`：
  仙宫云 adapter 与开通/销毁端点。
- `tests/base/test_autodl_pro_instance_manager.py`：AutoDL Pro adapter（四 hook 契约、
  开机前余额闸门、看门狗余额告警节流、https→http 协议降级、销毁、注册表 capabilities
  全 False；**另覆盖 `RecordNotFoundError` → DeadError**）。
- `tests/base/test_autodl_pro_drivers.py` 覆盖 AutoDL Pro ref2v 和 i2v 的 provider 归属、
  注册链路和构造时的配置校验，并验证 ref2v 的 queue/history 双查判死；
  **另验证 `InstancePoolDeadError` → `retry=False`（不可重试）**。
- `web/tests/admin_self_hosted_instance_pool.test.js`：管理页 provider 切换（含切换后
  重新拉取槽位）、槽位编辑（含 disabled/force 字段）、摘池/销毁分流与策略保存；
  **另覆盖 409 二次确认后带 force 重试（PUT 与 DELETE 两条）、并发非 0 拒绝关机、
  并发为 0 调用关机端点、禁用/启用提交 disabled**。
- `tests/task/test_visual_task_uncertain_submission.py`：结果未知时禁止企业版跨实现方
  重试。
