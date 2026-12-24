# 任务队列管理机制

## 概述

本文档说明任务队列的管理机制，包括任务重试、过期处理和丢弃策略。

## 配置说明

在 `config.yml` 中配置任务队列管理参数：

```yaml
task_queue:
  max_retry_count: 30  # 最大重试次数，超过后任务将被标记为失败
  task_expire_days: 7  # 任务过期天数，创建后超过此天数的任务将被自动失败
  enable_expire_check: true  # 是否启用任务过期检查
  submit_retry_count: 3  # 提交时未送达供应商的连续失败次数上限，达到即判失败（见「提交阶段未送达」）
```

### 配置参数说明

- **max_retry_count**: 任务失败后的最大重试次数
  - 默认值：30
  - 当任务重试次数达到此值时，任务将被标记为失败（status=-1）
  - 适用于所有任务类型（视频生成、音频生成等）
  - 会自动退还算力并释放资源
  - ⚠️ 它比较的 `tasks.try_count` 是**调度轮次**，不是失败次数：任务已提交、等结果时每轮询一次也会 +1。
    所以 30 轮实际是「任务最长能活多久」的预算（退避封顶 96s，约 41~48 分钟），不能调小——
    调成 3 等于任务最多活 21 秒，近 7 天 89.5% 的生图、100% 的视频任务会被误判失败

- **submit_retry_count**: 提交时未送达供应商的连续失败次数上限
  - 默认值：3（合法范围 1-30，越界/非法值钳制并告警）
  - 只统计「请求确定没发出去」的提交失败（DNS 解析失败 / 连接被拒 / 连接超时）
  - 达到即按明确失败收口：企业版可切换备用实现方，无备用时失败终态并退款
  - 已提交后等结果的重试不受影响（仍走 `max_retry_count`）
  - 支持管理后台热更新（约 30 秒内生效）

- **task_expire_days**: 任务过期天数
  - 默认值：7天
  - 从任务创建时间（created_at）开始计算
  - 超过此天数的任务将被自动标记为失败

- **enable_expire_check**: 是否启用过期检查
  - 默认值：true
  - 设置为 false 可以禁用任务过期检查

## 任务处理流程

### 1. 任务查询

系统每隔固定时间（视频任务11秒，音频任务7秒）查询待处理任务：

```python
# 查询状态为 0（队列中）或 1（处理中）的任务
# 且 next_trigger <= NOW() 的任务
tasks = TasksModel.list_by_type_and_status(task_type, status_list=[0, 1])
```

### 2. 任务过期检查

在处理每个任务前，首先检查是否过期：

```python
if _check_task_expiration(task):
    # 标记任务为失败
    TasksModel.update_by_task_id(task.task_id, status=-1)
    AIToolsModel.transition_status(
        task.task_id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
        message="任务已过期", completed_time=datetime.now(),
    )
```

**过期判断逻辑**：
- 计算任务年龄：`task_age = datetime.now() - task.created_at`
- 如果 `task_age.days >= TASK_EXPIRE_DAYS`，则任务过期

### 3. 重试次数检查

检查任务是否超过最大重试次数：

```python
if _check_max_retry_exceeded(task):
    # 标记任务为失败
    TasksModel.update_by_task_id(task.task_id, status=-1)
    AIToolsModel.transition_status(
        task.task_id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
        message=f"超过最大重试次数({MAX_RETRY_COUNT})", completed_time=datetime.now(),
    )

    # 退还算力
    # 释放 RunningHub 槽位
```

**重试判断逻辑**：
- 如果 `task.try_count >= MAX_RETRY_COUNT`，则标记为失败

**自动处理**：
- 标记任务为失败状态（status=-1）
- 自动退还用户算力
- 释放 RunningHub 槽位（如适用）

### 4. 任务处理

通过过期和重试检查后，执行实际的任务处理逻辑。

### 5. 失败重试

任务处理失败时，增加重试计数并设置下次触发时间：

```python
new_try_count = (task.try_count or 0) + 1
delay_seconds = calculate_next_retry_delay(new_try_count)
next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
```

**重试延迟策略**（指数退避，RUNNING 轮询与失败重试共用）：
- 基础延迟：3秒
- 延迟计算：`delay = 3 * (2 ^ (try_count - 1))`
- 最大延迟：`VIDEO_TASK_RETRY_DELAY_MAX_SECONDS` = 96秒（`config/constant.py`）

| 重试次数 | 延迟时间 |
|---------|---------|
| 1       | 3秒     |
| 2       | 6秒     |
| 3       | 12秒    |
| 4       | 24秒    |
| 5       | 48秒    |
| 6+      | 96秒    |

> 封顶从 360s 降为 96s 的原因：上游轮询返回 RUNNING 时 `process_func` 返回 False，
> 同样走本退避。360s 封顶时代，上游任务完成到被调度器发现之间的空窗最坏达数分钟
> （实测 MiniMax H3 Task 104 成片 19:55 跑完、19:57:35 才被发现，轮询间隔已爬到 195s），
> 分镜长时间停在「生成中」。封顶 96s 后完成发现延迟 ≤96s，代价是 30 次重试约 48 分钟
> 耗尽（原约 2.9 小时），终态失败与退费更快。

### 6. 提交阶段「请求未送达」的快速判失败

上面的退避对「已提交、等结果」是合理的，但对「连供应商都没连上」的提交失败过于漫长。

**背景（2026-12-20 生产 DNS 故障）**：生产机 5.5 小时解析不了供应商域名，提交时请求根本
没发出去，单次尝试 0.13 秒即失败。驱动把它归为「网络异常，可重试」，调度器照上面的退避
重试——79 个任务各空等 43 分钟（30 次尝试合计只花了 3.8 秒）才判失败，期间同一角色组合的
重新提交一直被去重保护拒绝。

**机制**：驱动明确声明 `request_sent=False` 的提交失败在 `tasks.submit_retry_count` 单独计数，
连续达到 `task_queue.submit_retry_count` 即不再退避，直接走 `_handle_task_failure`，且
`allow_implementation_retry=True`：

| | 修复前 | 修复后 |
|---|---|---|
| 判失败时机 | 第 30 次调度轮次，约 43 分钟 | 第 3 次提交失败，约 15 秒（两次退避 3s + 6s，加调度周期；按故障日志实测） |
| 期间能否切换实现方 | 否（重试耗尽路径不经过切换入口） | 是（有备用实现方即切换重提） |
| 计数器 | `tasks.try_count`（与轮询共用） | `tasks.submit_retry_count`（独立） |

计数在两处清零：切换实现方（`ImplementationRetryPipelineDriver`，新实现方拿到完整的 3 次机会）、
孤儿重置（`_check_task_status` 里 PROCESSING 且无 project_id 的任务被重置重新提交）。
提交成功后不再进入提交分支，无需清零。

**驱动返回值契约**（`submit_task`，`task/visual_task.py` 的 `_submit_new_task` 消费）：

```python
# 建连阶段就失败：请求确定没到上游
return {"success": False, "error": "网络连接异常，请稍后重试",
        "error_type": "USER", "retry": True, "request_sent": False}
```

| `request_sent` | 含义 | 调度器行为 |
|---|---|---|
| `False` | 请求确定未发出 | 按 `submit_retry_count` 快速判失败，允许切换实现方 |
| 缺省 / `None` | 驱动未声明 | 保持旧行为：按 `try_count` 退避重试到 `max_retry_count` |
| `True` | 请求可能已发出 | 同上。**不得标成 False**：上游可能已受理，跨供应商重提会重复生成、重复扣费 |

判定用 `task/visual_drivers/base_video_driver.py` 的 `request_never_reached_upstream(network_error)`，
只认建连阶段的三类异常（`NameResolutionError` / `NewConnectionError` / `ConnectTimeoutError` /
requests 的 `ConnectTimeout`）。读超时、复用连接上中断（`ProtocolError` / `RemoteDisconnected`）、
TLS 握手失败一律返回 False（视为「可能已送达」）：

```python
try:
    result = self._request(**request_params)
except (ConnectionError, TimeoutError) as network_error:
    failure = {"success": False, "error": "网络连接异常，请稍后重试",
               "error_type": "USER", "retry": True}
    if request_never_reached_upstream(network_error):
        failure["request_sent"] = False
    return failure
```

**已接入的驱动**：

- `gpt_image_duomi_v1_driver`（多米 GPT Image 2）；
- `gemini_duomi_v1_driver`（多米 Gemini 系列；`gemini_nano_banana_3_duomi_v1_driver` 继承其
  `submit_task`，随父类一并接入）；
- `grok_duomi_v1_driver`（多米 Grok）；
- `kling_duomi_v1_driver`（多米 Kling）；
- `sora2_duomi_v1_driver`（多米 Sora2）；
- `veo3_duomi_v1_driver`（多米 VEO3）。

多米 GPT Image 2.5 / 2.6 驱动继承 `gpt_image_duomi_v1_driver` 的 `submit_task`，也已覆盖。
其余驱动未声明 `request_sent`，行为与修复前完全一致；接入方式即在上面那段 `except` 里加两行。

**降级保护**：计数不可用时（调度行缺失、已被并发推进、读写异常——例如代码先于迁移
`no_190` 生效导致列不存在）一律退回旧行为（照常退避），不会把任务误判失败。
`ai_tools_log` 的 `upstream_failed` 事件 `detail.request_sent` 记录每次提交失败的送达判定
（`None` = 驱动未声明），可直接用于事后归因。

## 任务状态说明

- **status = 0**: 队列中（待处理）
- **status = 1**: 处理中
- **status = 2**: 处理完成（成功）
- **status = -1**: 处理失败

## 同步任务进程池恢复

部分同步实现方会通过 `task/sync_task_executor.py` 进入独立 `ProcessPoolExecutor`，避免同步 API 请求阻塞主调度器。进程池默认以 **spawn** 方式创建 worker（全新解释器，根治 fork 继承线程池/锁导致的假超时与死锁，详见 `docs/backend/sync_worker_spawn_cutover.md`）；可用动态配置 `sync_task.worker_start_method`（spawn/fork，默认 spawn）回退，修改后重启或等下次池重建生效。Windows/macOS 默认本就是 spawn，该配置实际只影响 Linux。任务提交成功后：

- `ai_tools.status = SYNC_QUEUED`
- `tasks.status = SYNC_QUEUED`

执行器保存 task id、implementation、提交时间和 future。结果检查时：

- 已完成 future 使用 `future.result(timeout=0)` 读取结果。
- 未完成 future 只对配置了 `sync_task.stale_timeout.<implementation>` 的白名单实现做 stale 检测；stale 时钟从 submit 起算，spawn worker 冷启动（池创建/重建后首个任务，秒级）计入其中。
- 默认不 kill 未配置 timeout 的实现，避免误杀 GPT/Gemini 等合法长耗时任务。
- Seedance、RunningHub、Happy Horse 等提交后轮询的异步任务不属于 SyncTask stale future 回收范围。

stale timeout 触发时，执行器会释放对应 future/worker，标记进程池需要重建，并进入统一失败处理。如果 before_finish 或备用实现方重试接管，则保持原扣费继续重试；只有最终终态失败才退款。

孤儿恢复与 stale timeout 不同。调度器启动或恢复 processing orphan 时，会先调用 `force_release_task(..., refund=False)` 释放执行器内残留 future/worker，再把数据库状态重置回 `PENDING / QUEUED`。该路径不退款，避免“退款后继续重试”的免费重执行。

## 日志输出

系统会输出详细的任务处理日志：

```
2026-01-29 20:00:00 - task.video_task - INFO - Found 5 tasks to process for type: generate_video
2026-01-29 20:00:00 - task.video_task - INFO - Start processing task: task_id=4495, table_id=123, status=0, try_count=5
2026-01-29 20:00:00 - task.video_task - WARNING - Task 4495 expired (created 8 days ago)
2026-01-29 20:00:00 - task.video_task - INFO - Task 4495 marked as expired
2026-01-29 20:00:00 - task.video_task - INFO - Summary: processed=4, succeeded=3, delayed=0, expired=1
```

## 特殊处理

### RunningHub 任务

对于 RunningHub 任务（type=10 LTX2.0, type=11 Wan2.2），在标记为过期或失败时会自动释放槽位：

```python
from model.runninghub_slots import RunningHubSlot

if ai_tool.type in [10, 11]:
    if ai_tool.project_id:
        RunningHubSlotsModel.release_slot_by_project_id(ai_tool.project_id)
    else:
        RunningHubSlotsModel.release_slot(task.id, source=RunningHubSlot.SOURCE_TASK)
```

### 队列已满错误

当 RunningHub 返回 `TASK_QUEUE_MAXED` 错误时：
- 延迟60秒后重试
- 不增加重试计数（因为这不是任务本身的问题）

## 监控建议

### 1. 监控过期任务数量

定期检查被标记为过期的任务数量：

```sql
SELECT COUNT(*) FROM ai_tools 
WHERE status = -1 
AND message = '任务已过期'
AND DATE(update_time) = CURDATE();
```

### 2. 监控高重试次数任务

检查重试次数较高的任务：

```sql
SELECT task_id, try_count, status, next_trigger 
FROM tasks 
WHERE try_count >= 20 
ORDER BY try_count DESC;
```

### 3. 监控长时间未完成任务

检查创建时间较早但仍未完成的任务：

```sql
SELECT t.task_id, t.try_count, t.status, t.created_at, 
       DATEDIFF(NOW(), t.created_at) as days_old
FROM tasks t
WHERE t.status IN (0, 1)
AND DATEDIFF(NOW(), t.created_at) >= 3
ORDER BY t.created_at ASC;
```

## 孤儿任务恢复机制

### 问题场景

当同步任务（sync_mode=True，如 Seedream 文生图）通过 `SyncTaskExecutor` 提交到进程池后，子进程会将 `ai_tools.status` 设为 `PROCESSING`（1），但此时 `project_id` 为 NULL。如果子进程完成后结果处理失败（如 DB 连接异常导致双重异常），任务会卡在 `status=1, project_id=NULL` 的状态。

### 恢复策略（三层防护）

1. **即时恢复（`_check_task_status`）**：当调度器检查到 `status=PROCESSING` 但 `project_id=NULL` 且任务不在同步执行器中时，立即重置为 `PENDING`（status=0），让调度器重新提交任务。

2. **定时恢复（`_reset_orphan_processing_tasks`，每10分钟）**：作为兜底机制，定期扫描 `status=1, project_id=NULL, update_time` 超过20分钟的任务，重置为 `PENDING`。

3. **异常保护（`SyncTaskExecutor.check_results`）**：对 `_handle_task_failure` 加了 try/except 保护，即使失败处理函数本身抛异常，也会通过兜底逻辑确保任务状态被更新为 `FAILED`。

### 监控孤儿任务

```sql
-- 检查当前是否有孤儿任务（status=PROCESSING 但无 project_id）
SELECT id, type, status, project_id, update_time,
       TIMESTAMPDIFF(MINUTE, update_time, NOW()) as stuck_minutes
FROM ai_tools
WHERE status = 1
  AND project_id IS NULL
  AND result_url IS NULL
ORDER BY update_time ASC;
```

## 故障排查

### 问题：任务长时间未处理

**可能原因**：
1. `next_trigger` 被设置到很久之后
2. 任务重试次数过多，延迟时间很长
3. 接口改动导致任务无法成功
4. 同步任务子进程完成后结果处理失败，任务卡在 `status=1, project_id=NULL`

**排查步骤**：
1. 检查任务的 `try_count` 和 `next_trigger`
2. 查看任务处理日志，确认失败原因
3. 如果是接口改动，需要手动清理或修复旧任务
4. 检查是否有孤儿任务（见上方监控 SQL）

### 问题：任务被意外标记为过期

**可能原因**：
1. `task_expire_days` 配置过短
2. 任务创建后长时间未被处理

**解决方案**：
1. 调整 `task_expire_days` 配置
2. 检查任务处理器是否正常运行
3. 检查是否有大量任务积压

## 最佳实践

1. **合理设置过期时间**：根据业务需求设置 `task_expire_days`，建议不少于3天
2. **监控重试次数**：定期检查高重试次数的任务，及时发现问题
3. **日志分析**：定期分析任务处理日志，了解任务失败原因
4. **接口变更**：接口改动后，及时清理或修复不兼容的旧任务
5. **容量规划**：根据任务量和处理速度，合理配置 RunningHub 槽位数量

## 相关文档

- [RunningHub 并发控制](./runninghub_concurrency_control.md)
- [测试模式指南](./test_mode_guide.md)
