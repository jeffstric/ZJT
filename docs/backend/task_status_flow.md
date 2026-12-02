# AI Tools 任务状态与流水线步骤完整流转文档

## 1. ai_tools 状态流转图

```mermaid
stateDiagram-v2
    [*] --> PENDING : API 创建任务

    PENDING --> WAITING_PARAM_PREPARE : 有 param_prepare 步骤
    PENDING --> PROCESSING : 无步骤 / sync_mode=False
    PENDING --> SYNC_QUEUED : sync_mode=True

    WAITING_PARAM_PREPARE --> PENDING : 所有 param_prepare 步骤完成\n（apply 结果到 ai_tools）
    WAITING_PARAM_PREPARE --> FAILED : param_prepare 步骤失败\n（整个任务失败+退算力）

    PROCESSING --> COMPLETED : driver.check_status()\n→ SUCCESS
    PROCESSING --> _Failure : driver.check_status()\n→ FAILED

    SYNC_QUEUED --> COMPLETED : SyncExecutor 成功
    SYNC_QUEUED --> _Failure : SyncExecutor 失败

    _Failure --> WAITING_BEFORE_FINISH : 有替代供应商\n（创建 before_finish 步骤）
    _Failure --> FAILED : 无替代供应商\n（退算力）

    WAITING_BEFORE_FINISH --> PENDING : retry driver 执行成功\n（设新 implementation）
    WAITING_BEFORE_FINISH --> FAILED : 所有重试耗尽\n（退算力）

    COMPLETED --> [*]
    FAILED --> [*]

    note right of PENDING
        ai_tools=0, tasks=0
        主调度器(5s)拾取
    end note

    note right of PROCESSING
        ai_tools=1, tasks=1
        主调度器轮询状态
    end note

    note right of SYNC_QUEUED
        ai_tools=3, tasks=3
        SyncExecutor 子进程处理
    end note

    note right of WAITING_PARAM_PREPARE
        ai_tools=4, tasks=4
        流水线调度器(13s)分发步骤
    end note

    note right of WAITING_BEFORE_FINISH
        ai_tools=5, tasks=5
        流水线调度器(13s)分发步骤
    end note
```

## 2. 双表状态对照

系统使用 `ai_tools` 和 `tasks` 两张表跟踪任务状态，**两者必须保持同步**。主调度器仅查询 `tasks.status IN (0, 1)` 来获取待处理任务。

| ai_tools.status | tasks.status | 常量名 | 说明 |
|:-:|:-:|---|---|
| 0 | 0 | PENDING / QUEUED | 待处理 |
| 1 | 1 | PROCESSING | 处理中（已提交到外部 API） |
| 2 | 2 | COMPLETED | 处理完成 |
| -1 | -1 | FAILED | 处理失败 |
| 3 | 3 | SYNC_QUEUED | 已提交到同步任务进程池 |
| 4 | 4 | WAITING_PARAM_PREPARE | 等待参数预处理流水线完成 |
| 5 | 5 | WAITING_BEFORE_FINISH | 等待失败重试流水线完成 |

## 3. Pipeline Step 生命周期

```mermaid
flowchart TD
    subgraph 创建
        A[任务失败] --> B{有替代供应商?}
        B -->|是| C[选择优先级最高的一个未尝试供应商]
        B -->|否| D["FAILED(-1) + 退算力"]
        C --> E["顺序写入：当前 attempt=FAILED\nai_tools/tasks=WAITING_BEFORE_FINISH\n最后创建唯一 retry 步骤"]
    end

    subgraph 流水线调度器_13s
        E --> G[dispatch 唯一 retry 步骤]
        G --> I[retry driver.execute]
        I --> K["顺序写入：\n1. ai_tools.implementation = 新供应商\n2. ai_tools.status = PENDING(0)\n3. 创建新 attempt\n4. tasks.status = QUEUED(0)\n5. retry step = COMPLETED(2)"]
    end

    subgraph 主调度器_5s_重新拾取
        K --> M[_submit_new_task]
        M --> N{ai_tool.implementation 已设置?}
        N -->|是| O["create_driver_by_implementation\n使用新供应商"]
        N -->|否| P["create_driver_by_type\n用户偏好"]
        O --> Q[提交任务]
        P --> Q
    end
```

### 步骤状态

| 状态值 | 常量名 | 说明 |
|:-:|---|---|
| 0 | PENDING | 待处理 |
| 1 | PROCESSING | 处理中 |
| 2 | COMPLETED | 完成 |
| -1 | FAILED | 失败 |
| -2 | TIMEOUT | 超时 |

### 流水线阶段与步骤类型

| 阶段 | 步骤类型 | 说明 |
|---|---|---|
| param_prepare | face_mask | 人脸遮盖预处理（任务提交前） |
| before_finish | implementation_retry | 切换供应商重试（任务失败后） |

### 关键逻辑

- **不重复已尝试供应商**：候选选择按配置优先级遍历，并排除 `implementation_attempts` 中已经实际尝试过的所有供应商
- **跳过不可用的供应商**：创建步骤时检查 `is_enabled()` 和 `create_driver_by_implementation()` 能否成功
- **一次只创建一个候选**：每次供应商真实失败后，只创建优先级最高的一个备用供应商；该供应商也失败后才创建下一个
- **备用次数上限**：按 implementation attempt 去重计数，初始供应商之外最多使用 3 个不同备用供应商（`A → B → C → D`）
- **等待状态先于步骤发布**：先写当前 attempt 失败和 `ai_tools/tasks` 等待状态，最后创建唯一 retry step；Pipeline 抓到步骤时任务已经停止被主调度器处理
- **QUEUED 最后开放**：retry driver 先切换 implementation、更新 `ai_tools` 并创建新 attempt，最后更新 `tasks.status=QUEUED`；主调度器不会用旧供应商提交
- **旧数据兼容**：升级前遗留的多个 PENDING retry 步骤只执行第一个，其余标记 `legacy_multiple_candidates`

## 4. 完整任务处理流程（含同步/异步分流）

```mermaid
flowchart TD
    START(["API 创建 ai_tool\nstatus=PENDING"]) --> SCHED{"主调度器 5s\n拾取 tasks.status IN 0,1"}

    SCHED --> PP{"ai_tools.status = ?"}

    PP -->|"PENDING (0)"| SUB[_submit_new_task]

    PP -->|"PROCESSING (1)"| CHECK["_check_task_status\ndriver.check_status"]

    PP -->|"WAITING_PARAM_PREPARE (4)"| PIPE_CHECK1["_check_pipeline_stage\nPARAM_PREPARE"]

    PP -->|"WAITING_BEFORE_FINISH (5)"| PIPE_CHECK2["_check_pipeline_stage\nBEFORE_FINISH"]

    %% === 提交流程 ===
    SUB --> HAS_PREP{"有 param_prepare 步骤?"}
    HAS_PREP -->|是| WAIT_PREP["ai_tools=4, tasks=4\nWAITING_PARAM_PREPARE"]
    HAS_PREP -->|否| GET_IMPL

    %% MiniMax H3 图生视频(type=34) 创建时即 attach h3_prompt_optimize，先进入 WAITING_PARAM_PREPARE

    GET_IMPL["获取 implementation\n优先 retry 设置 → 用户偏好"]
    GET_IMPL --> SYNC_CHECK{"sync_mode?"}

    SYNC_CHECK -->|是| SYNC_SUB["提交到 SyncExecutor\nai_tools=3, tasks=3"]
    SYNC_CHECK -->|否| CREATE_DRV["创建 driver\nsubmit_task"]

    CREATE_DRV --> SUBMIT_OK{"提交结果?"}
    SUBMIT_OK -->|成功| SET_PROC["ai_tools=1, tasks=1\nPROCESSING\n记录 project_id"]
    SUBMIT_OK -->|失败| FAIL_HANDLER

    %% === 同步任务流程 ===
    SYNC_SUB --> SYNC_EXEC["_execute_sync_task 子进程\n创建 driver\n优先 ai_tool.implementation"]
    SYNC_EXEC --> SYNC_RESULT{"SyncTaskResult"}
    SYNC_RESULT -->|成功| SYNC_SUCCESS["下载缓存\nai_tools=2, tasks=2\nCOMPLETED"]
    SYNC_RESULT -->|失败| SYNC_FAIL["_handle_task_failure\n→ visual_task._handle_task_failure\n→ enterprise retry handler"]
    SYNC_FAIL --> FAIL_HANDLER

    %% === 状态轮询 ===
    CHECK --> POLL_RESULT{"check_status 结果"}
    POLL_RESULT -->|SUCCESS| SUCCESS["下载缓存\nai_tools=2, tasks=2\nCOMPLETED"]
    POLL_RESULT -->|FAILED| FAIL_HANDLER
    POLL_RESULT -->|RUNNING| SCHED

    %% === 流水线阶段检查 ===
    PIPE_CHECK1 --> PIPE_DONE1{"步骤完成?"}
    PIPE_DONE1 -->|全部完成| APPLY["apply_results\nai_tools=0, tasks=0\n回到 PENDING"]
    PIPE_DONE1 -->|有失败| FAIL_DIRECT["ai_tools=-1, tasks=-1\nFAILED + 退算力"]
    PIPE_DONE1 -->|进行中| SCHED

    PIPE_CHECK2 --> PIPE_DONE2{"步骤状态?"}
    PIPE_DONE2 -->|retry 成功| BACK_PENDING["ai_tools 已被 retry driver\n设为 PENDING(0), tasks=0"]
    PIPE_DONE2 -->|全部失败| FAIL_FINAL["ai_tools=-1, tasks=-1\nFAILED + 退算力"]
    PIPE_DONE2 -->|进行中| SCHED

    APPLY --> SCHED

    %% === 失败处理 ===
    FAIL_HANDLER --> ENTERPRISE{"enterprise retry handler"}
    ENTERPRISE -->|有替代供应商| CREATE_STEPS["先设置 WAITING，最后创建唯一 before_finish 步骤\nai_tools=5, tasks=5"]
    ENTERPRISE -->|无替代供应商| FAIL_FINAL2["ai_tools=-1, tasks=-1\nFAILED + 退算力"]

    CREATE_STEPS --> PIPE_SCHED{"流水线调度器 13s"}
    PIPE_SCHED --> DISPATCH["分发步骤\nretry driver 执行"]
    DISPATCH --> RETRY_OK{"切换成功?"}
    RETRY_OK -->|是| BACK_PENDING2["ai_tools.implementation=新供应商\nai_tools=0, tasks=0\nPENDING"]
    RETRY_OK -->|否| RETRY_FAIL["步骤 FAILED"]
    RETRY_FAIL --> PIPE_DONE2

    BACK_PENDING2 --> SCHED

    SUCCESS --> END_NODE([结束])
    SYNC_SUCCESS --> END_NODE
    FAIL_DIRECT --> END_NODE2([结束])
    FAIL_FINAL --> END_NODE3([结束])
    FAIL_FINAL2 --> END_NODE4([结束])

    style START fill:#4CAF50,color:#fff
    style END_NODE fill:#2196F3,color:#fff
    style END_NODE2 fill:#f44336,color:#fff
    style END_NODE3 fill:#f44336,color:#fff
    style END_NODE4 fill:#f44336,color:#fff
    style FAIL_HANDLER fill:#FF9800,color:#fff
    style CREATE_STEPS fill:#9C27B0,color:#fff
    style SYNC_EXEC fill:#00BCD4,color:#fff
```

## 5. 三个调度器协作时序

```mermaid
sequenceDiagram
    participant API as API请求
    participant MAIN as 主调度器(5s)
    participant PIPE as 流水线调度器(13s)
    participant SYNC as SyncExecutor(5s)
    participant DB as 数据库

    Note over API,DB: ── 异步任务正常流程 ──
    API->>DB: 创建 ai_tool(status=0) + task(status=0)
    MAIN->>DB: 查询 tasks.status IN (0,1)
    MAIN->>DB: ai_tools.status=PENDING → _submit_new_task()
    MAIN->>DB: implementation=29, status→PROCESSING(1)

    loop 每 5s 轮询
        MAIN->>DB: check_status(project_id)
    end
    MAIN->>DB: status→COMPLETED(2)

    Note over API,DB: ── 异步任务失败+重试流程 ──
    MAIN->>DB: check_status → FAILED
    MAIN->>DB: _handle_task_failure → enterprise handler
    MAIN->>DB: 顺序写入：attempt=FAILED → ai_tools/tasks=5 → 创建唯一 pipeline_step(status=0)

    PIPE->>DB: 查询 PENDING 步骤
    PIPE->>DB: dispatch 唯一步骤 → retry driver 执行
    PIPE->>DB: 顺序写入：implementation=30，ai_tools=0，创建 attempt，最后 tasks=0，step=COMPLETED

    MAIN->>DB: 查询 tasks.status IN (0,1) → 拾取
    MAIN->>DB: 检测 ai_tool.implementation=30
    MAIN->>DB: create_driver_by_implementation(30) → 提交

    Note over API,DB: ── 同步任务流程 ──
    MAIN->>DB: 检测 sync_mode=True
    MAIN->>SYNC: executor.submit(task_id, type)
    MAIN->>DB: ai_tools=3, tasks=3 (SYNC_QUEUED)

    SYNC->>DB: 子进程: implementation→创建 driver
    SYNC->>DB: 子进程: submit_task → 结果

    SYNC->>DB: check_results() 处理结果
    SYNC->>DB: 成功→COMPLETED(2) / 失败→_handle_task_failure
```

## 6. 调度器体系

| 调度器 | 间隔 | 功能 | 入口函数 |
|---|---|---|---|
| 主任务调度器 | 5s | 查询 `tasks.status IN (0,1)` 的任务，根据 `ai_tools.status` 分发处理 | `process_task_with_retry` → `process_generate_video` |
| 流水线步骤调度器 | 13s | 分发 PENDING 步骤、检查 PROCESSING 步骤、推进 ai_tools 状态 | `PipelineProcessor.process_all_pending_steps` |
| 同步任务结果检查器 | 5s | 检查同步进程池中已完成任务的结果 | `SyncTaskExecutor.check_results` |
| 孤儿任务恢复 | 20min | 重置卡在 PROCESSING 的超时任务 | `_reset_orphan_processing_tasks` |
| RunningHub 异步轮询 | 10s | 轮询**已提交** RunningHub 异步任务状态（`external_task_id` 非空） | `process_runninghub_async_tasks` |
| 异步任务提交重试 | 7s | 槽位满时重试提交；顺带清理耗尽重试的僵尸 QUEUED | `process_pending_async_task_submissions` |
| RunningHub 槽位清理 | 30min | 清理超时槽位 | `cleanup_runninghub_slots` |

## 7. 各状态下调度器行为

| ai_tools.status | 主调度器(5s) | 流水线调度器(13s) | SyncExecutor(5s) |
|---|---|---|---|
| PENDING (0) | `_submit_new_task()` | - | - |
| PROCESSING (1) | `_check_task_status()` | - | - |
| SYNC_QUEUED (3) | 不处理 | - | `check_results()` |
| WAITING_PARAM_PREPARE (4) | `_check_pipeline_stage(PARAM_PREPARE)` | 分发/轮询步骤 | - |
| WAITING_BEFORE_FINISH (5) | `_check_pipeline_stage(BEFORE_FINISH)` | 分发/轮询步骤 | - |
| COMPLETED (2) | 不进入调度 | - | - |
| FAILED (-1) | 不进入调度 | - | - |

> **注意**：主调度器通过 `tasks.status IN (0, 1)` 查询，因此 WAITING_PARAM_PREPARE(4)、WAITING_BEFORE_FINISH(5)、SYNC_QUEUED(3) 的任务**不会**被主调度器拾取。它们由各自的专用处理器推进。

### 7.0 认领后重查与条件写入（2026-12-02）

同一 job 的轮次会重叠（`generate_video_xgy` 的 `max_instances` 大于 1），循环开头的队列快照
只用来决定认领谁。被认领的任务按下面的顺序处理，详见
`docs/drivers/xiangongyun_comfyui_api_config.md` 的「调度与并行」：

1. 按主键重查（`TasksModel.list_by_type_and_status(..., record_id=)`）：期间被取消、推迟到未来、
   切到另一条实现方队列的记录直接跳过；读库异常也只跳过。
2. 先读 `ai_tools`：已是 COMPLETED / FAILED / CANCELLED 时，只把 `tasks` 行补齐到对应终态
   （`TasksModel.update(id, status=..., expected_statuses=TASK_STATUS_ACTIVE_STATUSES)`），
   不分发、不退费、不计成功。上表中「不进入调度」因此多了一层含义：`tasks` 仍停留在活跃态的
   历史差异记录会被拾取一次，但只做补齐。
3. `QUEUED → PROCESSING` 用带状态前置条件的更新，命中才分发；未命中按最新状态收尾。
4. 调度循环内的其余写入——过期 / 超限失败、退避、异常退避、槽位延时和末尾的卡死恢复——同样
   按 `tasks.id` 写入并带状态前置条件，只有写入命中才记事件。不按 `task_id` 写：`tasks` 表混存
   多种业务行，`task_id` 数值会跨业务重合。处理函数内部对 `tasks` 的写入仍是按 `task_id` 的存量写法。

### 7.1 主调度器 process_func 返回值契约

`process_task_with_retry` 依据 process_func（`process_generate_video`）的返回值统计与调度（常量定义于 `task/visual_task.py` 模块级）：

| 返回值 | 含义 | 调度循环行为 |
|---|---|---|
| `PROCESS_RESULT_SUCCESS` | 任务到达成功终态（COMPLETED/DOWNLOADING） | 计入 `success_count`，打 `Task completed successfully` |
| `PROCESS_RESULT_FAILED` | 已被 `_handle_task_failure` 处理为终态失败（社区版标 FAILED+退费，或企业版接管进入重试流水线） | 不干预、不再安排退避重试 |
| `PROCESS_RESULT_IN_FLIGHT` | 提交/流转成功但在途（pipeline 转入/sync 提交/异步提交/拥堵重排队/轮询宽限/孤儿重置） | 不干预，处理函数已自行维护状态与 `next_trigger` |
| `False` / `None` | transient 失败或仍在轮询（RUNNING/未知状态） | `try_count+1` 并按退避延迟再调度（写入限定 `tasks` 仍是到期的排队/处理中）；若此时 `ai_tools` 已是终态，则只补齐 `tasks` 状态，不涨 `try_count`、不记 `RETRY_SCHEDULED` |
| `True`（遗留兼容） | 旧调用点 | 按成功计（新代码勿再返回裸 `True`） |

> 事故背景：此前 `_handle_task_failure` 处理完的终态失败、提交成功在途、pipeline 流转、
> 轮询宽限/孤儿重置全部返回裸 `True`，调度循环把 `True` 一律当成功——失败任务
> （如 driver 创建失败已标 FAILED+退款）打 `Task completed successfully` 且 Summary
> 的 succeeded 虚高；对已 FAILED 任务还会虚增 `try_count` 并打 `RETRY_SCHEDULED` 假重试日志。

## 8. 核心代码路径索引

| 场景 | 文件 | 函数 |
|---|---|---|
| 任务提交 | `task/visual_task.py` | `_submit_new_task()` |
| 任务状态轮询 | `task/visual_task.py` | `_check_task_status()` |
| 流水线阶段检查 | `task/visual_task.py` | `_check_pipeline_stage()` |
| 统一失败处理 | `task/visual_task.py` | `_handle_task_failure()` |
| 任务成功处理 | `task/visual_task.py` | `_handle_task_success()` |
| 任务调度入口 | `task/visual_task.py` | `process_task_with_retry()` → `process_generate_video()` |
| 流水线编排 | `task/pipeline_processor.py` | `PipelineProcessor.process_all_pending_steps()` |
| 步骤创建规则 | `task/pipeline_drivers/__init__.py` | `PipelineDriverFactory.create_before_finish_steps()` |
| 供应商重试驱动 | `task/pipeline_drivers/implementation_retry_driver.py` | `ImplementationRetryPipelineDriver.execute()` |
| 企业版失败处理 | `enterprise/task/retry_handler.py` | `handle_failure_with_retry()`；固定供应商任务跳过 `implementation_retry`（见 `docs/backend/implementation_lock.md`） |
| 同步任务执行 | `task/sync_task_executor.py` | `_execute_sync_task()` / `SyncTaskExecutor.check_results()` |

## 9. 故障恢复机制

| 机制 | 间隔 | 说明 |
|---|---|---|
| 孤儿任务恢复 | 20min | 重置 `tasks.status=PROCESSING` 的超时任务为 PENDING |
| WAITING_BEFORE_FINISH 恢复 | 每次调度 | `process_task_with_retry()` 末尾检测卡在 WAITING_BEFORE_FINISH 的任务，根据 ai_tools.status 修复 tasks.status |
| 流水线步骤完成检测 | 13s | `_check_ai_tool_stage_completion()` 检测所有步骤完成后推进 ai_tools 状态 |
| 同步任务兜底 | 5s | `check_results()` 异常时强制标记 FAILED，防止永久卡住 |
| worker 初始化看门狗 | 90s | initializer 超时未完成则 worker 自杀，`submit()` 清理死进程并补 fork（见 9.2） |
| 无 project_id 的 PROCESSING 任务 | 5s | `_check_task_status()` 检测孤儿任务并重置；**带 300s 宽限保护**（见 9.1） |

### 9.1 同步任务终态落库时序红线（f668）

**背景事故**：sync_mode 任务（如 gpt_image_common 系列驱动）上游成功出图后，曾出现单次任务
对同一供应商连续计费调用 3 次。根因是 `check_results()` 先把 task_id 从内存字典 `_futures`
移除、后写数据库终态，两个动作之间存在时序窗口；窗口内任务呈现
「`PROCESSING` + 无 project_id + 不在同步执行器」的组合，与子进程崩溃无法区分，
被孤儿恢复误判后重置 PENDING，调度器用**同一实现方**重新提交 → 重复计费。
慢 DB（Windows 个人电脑 + 本地 MySQL）与多任务串行收割（`check_results` 一轮
tick 的结果逐个处理）会把窗口拉长到秒级，与 5s 主调度周期的碰撞概率显著上升。

**时序红线（改动约束，修改相关代码时必须保持）**：

1. `SyncTaskExecutor` 的结果处理必须走 `_handle_result_then_cleanup()`：
   **先**`_safe_handle_task_result()` 写终态（COMPLETED/FAILED 落库），
   **再**在 `finally` 中清理 `_futures` 等内存元数据。任何「先清理内存、后写库」
   的顺序都会重新打开孤儿误判窗口。
2. `_kill_stale_worker()`（stale 强杀）不再自行清理元数据，refund 路径的清理
   统一交由上述 helper；`force_release_task()` 同理。
3. `_check_task_status()` 的孤儿恢复带时间宽限：`ai_tools.update_time` 距今
   超过 `sync_task.orphan_grace_seconds`（默认 `SYNC_ORPHAN_GRACE_SECONDS_DEFAULT=300`，
   动态配置可覆盖，0=禁用）才允许重置。宽限期内返回 True（本轮无需重试计数）。
   真孤儿（子进程崩溃，update_time 长期停滞）在宽限到期后仍正常恢复；
   服务重启场景由启动时 `_reset_orphan_sync_tasks()` 处理，不受宽限影响。

**回归测试**：`tests/task/test_sync_task_stale_recovery.py::test_cleanup_happens_only_after_result_persisted`
（落库期间 `is_task_running()` 必须为 True）、
`tests/task/test_visual_task_orphan_grace.py`（宽限跳过/到期重置/禁用/脏数据四个分支）。

### 9.2 池 worker 初始化死锁防护（看门狗 + 死进程清理）

**背景事故**：2026-09-08 19:20 服务重启后，19:50 任务洪峰触发 `ProcessPoolExecutor`
一次性 fork 12 个 worker，其中 11 个死锁。根因是 fork 的固有缺陷：**只复制调用线程，
但复制所有锁的当前状态**——fork 瞬间调度主进程的任何线程正持有某把锁（日志 handler、
DB 连接池、第三方 SDK 内部锁等），子进程就继承一把永远无人释放的锁。死锁 worker 卡在
initializer 阶段从未领取任务，但一直占用进程池名额；存活 worker 独木支撑，
所有 sync_mode 任务（seedream5 等）退化为串行，且卡死线程内的七牛上传连 HTTP 请求
都未发出（`_sync_upload_file` 第一行日志即阻塞），上层 `asyncio.wait_for` 只能等
`IMAGE_UPLOAD_STORAGE_UPLOAD_TIMEOUT=120s` 超时，表现为连环
「图片上传到CDN超时」任务失败（详见事故日志 19:52~20:01 两波，波及 6 个任务）。

**防护机制（两层，代码位于 `task/sync_task_executor.py`）**：

1. **主动重置**：initializer 第一步调用 `_reset_inherited_logging_locks()` 重建
   logging 模块锁与全部 handler 锁（必须先于任何日志调用）。
2. **看门狗兜底**：`_start_init_watchdog()` 启动 daemon 线程，initializer 超过
   `SYNC_WORKER_INIT_WATCHDOG_TIMEOUT=90s`（`config/constant.py`）未完成即
   `os._exit(70)` 自杀——fork 继承的死锁无法逐一枚举，任何未知锁卡死都由此兜底。
   父进程 `submit()` 路径每次先经 `_purge_dead_workers_locked()` 清理死亡 worker
   （3.10 的 ProcessPoolExecutor 不回收死亡进程名额），使原生
   `_adjust_process_count` 按存活数自动补 fork；若活 worker 清零则走既有
   `_pool_broken → _rebuild_pool_locked` 全量重建。由此形成自愈闭环：
   fork 撞锁 → 看门狗自杀 → 清理补 fork → 直至 fork 出健康 worker。
3. **旧池回收**（2026-09-12 EMFILE 事故补全，详见
   `docs/backend/incidents/2026-09-12-scheduler-emfile-pool-leak.md`）：
   上述闭环的看门狗自杀会把卡死 worker 变成猝死，频繁触发
   `BrokenProcessPool → _rebuild_pool_locked`；而 `shutdown(wait=False)` 无法
   通知卡死在废弃 call queue 上的 worker 退出，旧池 worker 进程与队列管道随
   每次重建累积（生产实测一天重建 46 次 → 996 根管道 → 打满 1024 FD 全进程
   EMFILE）。`_rebuild_pool_locked`/`shutdown` 现经 `_reclaim_workers_locked()`
   对旧池全部 worker 显式 `terminate → join(宽限) → kill → join`（常量
   `SYNC_WORKER_RECLAIM_*`，`config/constant.py`），进程与管道均被回收；
   `shutdown(wait=True)` 对 broken 池改走非阻塞路径，避免 cleanup 永久挂死
   在 join 卡死 worker 上。回归测试：`tests/task/test_sync_task_pool_reclaim.py`。

**改动约束（修改相关代码时必须保持）**：

1. `_reset_inherited_logging_locks()` 必须是 initializer 内**第一行**，先于一切
   日志调用（包括 `logger.info`），否则防护自身会先被死锁卡死。
2. `_start_init_watchdog()` 必须先于一切可能阻塞的初始化步骤（enterprise
   bootstrap、DB 访问等），且 initializer 无论正常/短路/异常路径都必须
   `set()` 完成事件（现为 `finally` 保证），否则健康 worker 会被误杀。
3. `_purge_dead_workers_locked()` 只移除 `is_alive()` 为假的进程；对状态未知
   （`is_alive()` 抛异常）的进程保守视为存活，避免误触发会取消队列任务的
   全量重建。

**回归测试**：`tests/task/test_sync_task_worker_init.py`（锁重建去重、initializer
完成事件、看门狗超时自杀、死进程清理/全死标记 broken/空池容错）。

## 10. 监控 SQL

```sql
-- 1. 查看任务状态分布
SELECT a.status, COUNT(*) as cnt
FROM ai_tools a
WHERE a.created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR)
GROUP BY a.status;

-- 2. 查看双表状态不一致
SELECT t.task_id, t.status as task_status, a.status as ai_tool_status
FROM tasks t
JOIN ai_tools a ON t.task_id = a.id
WHERE t.status != a.status
  AND a.created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR);

-- 3. 查看 WAITING_BEFORE_FINISH 卡住的任务
SELECT a.id, a.status, a.implementation, a.message, t.status as task_status
FROM ai_tools a
JOIN tasks t ON t.task_id = a.id
WHERE a.status = 5
  AND a.created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR);

-- 4. 查看流水线步骤状态分布
SELECT stage, step_type, status, COUNT(*) as cnt
FROM ai_tool_pipeline_steps
WHERE created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR)
GROUP BY stage, step_type, status;

-- 5. 查看某 ai_tool 的所有流水线步骤
SELECT id, stage, step_type, step_order, status,
       JSON_EXTRACT(params, '$.target_implementation') as target,
       JSON_EXTRACT(result_data, '$.new_implementation') as new_impl,
       created_at, updated_at
FROM ai_tool_pipeline_steps
WHERE ai_tool_id = ?
ORDER BY id;

-- 6. 查看实现方重试成功率
SELECT
    JSON_EXTRACT(params, '$.failed_implementation') as failed_impl,
    JSON_EXTRACT(params, '$.target_implementation') as target_impl,
    status,
    COUNT(*) as cnt
FROM ai_tool_pipeline_steps
WHERE stage = 'before_finish'
  AND step_type = 'implementation_retry'
  AND created_at > DATE_SUB(NOW(), INTERVAL 7 DAY)
GROUP BY failed_impl, target_impl, status
ORDER BY cnt DESC;
```

## 11. 失败原因写入约束

外部视频驱动返回失败时，`result["error"]` 可能是字符串，也可能是类似 `{"code": "...", "message": "..."}` 的对象。统一失败入口 `_handle_task_failure()` 会先通过 `_normalize_failure_reason()` 将失败原因转换为字符串，再写入 `implementation_attempts.error_message` 和 `ai_tools.message`。

新增或修改驱动时建议优先返回字符串错误；如果必须返回对象，需要确保对象中包含可读的 `message` 字段，便于落库和前端展示。不要将 dict/list 等 Python 对象直接作为 PyMySQL 参数写入文本字段，否则会触发 `dict can not be used as parameter`。
