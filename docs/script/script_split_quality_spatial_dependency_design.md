# 效果模式 Segment 空间依赖调度设计

## 1. 文档状态

- 状态：设计已确认，尚未实施
- 日期：2026-07-16
- 适用范围：企业版效果模式（`sequence_mode=quality`）的阶段二剧本分镜解析
- 相关流程：`step_plan → step_generate_segment → step_merge → step_publish`
- 相关文档：
  - `docs/script/script_parser_incremental_split_design.md`
  - `docs/storyboard/storyboard_quality_strict_act_sequence_design.md`
  - 商业实现细节（企业包文档）：`enterprise/doc/script_split_quality_spatial_dependency.md`

## 2. 背景与问题

效果模式当前采用两阶段拆分：

1. `step_plan` 由 LLM 将剧本规划为多个语义 segment，同时生成全局实体、`spatial_world` 和各段的 `continuity_in/state_changes/continuity_out`。
2. `step_generate_segment` 每批最多并发调用 3 个 `parse_script_to_shots`，生成每段的完整 `shot_groups`。

现有并发实现假设阶段一空间契约足以维持段间连续性。实际并非如此。阶段一契约当前主要描述角色的：

- `space_unit_id`
- `container_id`
- `slot_id`

而阶段二实际生成的 `spatial_layout` 还包含：

- `space_unit_refs`
- `camera_pose`
- `camera_anchor`
- `location_path`
- `containers`、`slots`
- `position_3d`
- `physical_position`
- `position_basis`
- `loose_positions`
- 镜头外角色状态
- `continuity.unchanged_slots`
- `continuity.changed_positions`
- `screen_axis_mapping`
- `screen_composition`
- `visibility`、`framing_role`、`pose`

> 2026-12-22 起：`location_path`、`continuity.unchanged_slots`/`notes`、`containers[].props_db_id`/`position_in_location`、`changed_positions` 的 `from_slot`/`to_slot`/`change_type`/`reason` 已从拆分提示词退役，不再要求模型输出；读侧与物化器保留，字段缺失按 fail-open 处理。

效果模式并发子任务目前还会主动清空 `previous_tail_summary`，并把 `continuity_state` 替换为阶段一规划契约。因此，下一个 segment 无法看到上一个 segment 实际生成的机位、空间容器、角色三维位置和镜头外连续性。

这会造成以下问题：

- 同一走廊或房间中的角色左右关系发生跳变。
- 容器、槽位或空间锚点被重新发明。
- 上一段仍在空间中的镜头外角色在下一段消失。
- 下一段无法参考上一段真实机位选择新的合理机位。
- 合并阶段只能事后修复部分字段，无法可靠恢复生成时已经丢失的空间语义。

## 3. 设计目标

1. 由阶段一决定 segment 之间是否存在实际空间继承关系。
2. 没有空间依赖的 segment 继续并发，保留效果模式的性能收益。
3. 存在空间依赖的 segment 必须等待上游 segment 完成。
4. 下游调用 `parse_script_to_shots` 前，必须取得上游最后镜头实际生成的完整 `spatial_layout`。
5. 角色、道具、容器、空间锚点和物理位置保持连续。
6. 上游 `camera_pose` 只作为参考，下游允许根据剧情调整机位、景别和构图。
7. 依赖错误、循环依赖或无可运行节点必须明确失败，不能永久等待。
8. 效果模式专属判断、契约编译和校验实现必须位于 `enterprise/`。
9. 不改变 `speed`、`balanced` 模式的现有串行行为。

## 4. 非目标

- 不要求相邻 segment 使用相同相机坐标或相同景别。
- 不要求所有效果模式 segment 全部串行。
- 不把合并阶段修复作为主要连续性来源。
- 不修改后续首帧宫格严格按幕串行的既有设计。
- 不为本方案新增数据库表或字段。

## 5. 核心方案

阶段一输出空间依赖图，阶段二执行依赖感知调度。

```text
阶段一规划 segment + spatial_dependency
                ↓
后端编译并校验有向无环依赖图
                ↓
阶段二寻找当前 ready segments
├─ 无依赖：立即 ready
├─ 依赖已 completed：提取实际 spatial handoff 后 ready
└─ 依赖未完成：waiting
                ↓
每轮最多并发 3 个 ready segments
                ↓
段完成后写入完整 parsed_result_json
                ↓
下一调度周期解锁依赖该段的下游 segment
```

同一批次内不会同时执行具有上下游关系的两个 segment。即使上游在本批次中先返回，下游也必须等待下一次调度周期，以数据库完成检查点作为唯一就绪依据。

## 6. 阶段一规划契约

### 6.1 Segment 新增字段

> **商业实现细节不在本文**：本节讲 `spatial_dependency` 的两段示例结构。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「Segment 新增字段」。

### 6.2 字段含义

> **商业实现细节不在本文**：本节讲 `spatial_dependency` 各字段的类型与约束。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「字段含义」。

### 6.3 规划判断原则

> **商业实现细节不在本文**：本节讲何时输出 `inherit` / `none` 的规划判断原则。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「规划判断原则」。

## 7. 计划编译和依赖校验

### 7.1 不兼容旧计划（开发阶段）

> **商业实现细节不在本文**：本节讲旧计划缺少 `spatial_dependency` 时的非法处理策略。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「不兼容旧计划（开发阶段）」。

## 8. 阶段二依赖感知调度

### 8.1 Ready 条件

segment 满足以下**全部**条件时为 ready：

1. **自身状态为 `pending` 或 `failed`**（`failed` = 中间失败等待重试，见 model 注释）。  
   `completed` / `generating` **不得**进入 ready。  
   `failed` **必须**可再次进入 ready，以便跨 tick 质检修正（`qc_max_rounds`）与 force-accept；预算由 engine 的 `_qc_round` / `_call_failure_count` 控制，调度器不把 `failed` 当终态。  
   > **僵尸 `generating`：** worker 崩溃/重启后段可能长期停在 `generating`，永不进 ready，下游 inherit 一直 waiting，UI 假进度而 llm 无新调用。须在 **任务租约 claim 独占之后** 回收为 `failed` 再调度；细节与租约是否续租见 [任务租约与僵尸段回收](./script_split_lease_and_stale_segment_recovery.md)。
2. 依赖条件满足（二选一）：
   - `mode=none`；或
   - `mode=inherit`，且 `from_segment_id` 对应检查点状态为 `completed`，并存在可读取的 `parsed_result_json`。

   > 依赖成立后的空间交接物化规则（handoff 提取、继承字段、压缩口径）见企业包文档
   > `enterprise/doc/script_split_quality_spatial_dependency.md` 的「运行时 Spatial Handoff」。

> **⚠️ 不得复用 `get_uncompleted()` 作为唯一输入：** 该方法（`model/script_split_segment.py`）的 SQL 是 `status != 'completed'`，会把 `generating` 也取出来且无法表达依赖图。`select_ready_segments` 的输入必须是 `ScriptSplitSegmentModel.get_all(task_id)`，再在策略层按 runnable（pending/failed）+ 依赖条件过滤。

以下情况不能运行（不进 ready）：

- 自身为 `completed` / `generating`；
- 上游为 `pending` / `generating` / `failed`（下游应 **waiting**，等上游完成或重试结束）；
- 上游标记 `completed` 但缺少合法 `parsed_result_json`（下游 **blocked**）；
- 依赖目标不存在（下游 **blocked**）。

### 8.2 调度算法

每次 `_step_generate_parallel_batch()`：

1. 用 `ScriptSplitSegmentModel.get_all(task_id)` 读取当前任务的**全部** segment 检查点（含 completed/failed，供依赖判定）。**不要用 `get_uncompleted()` 替代全量读取**。
2. 交给企业版策略 `select_ready_segments(plan, all_segments, limit)` 计算 ready 集合（内部按 §8.1：`pending|failed` 且依赖已满足）。
3. **入口分流（关键，避免误 FAILED）**：按 ready 集合与全量段状态决定动作，**绝不复用旧的 `if not segments: step_merge` 路径**：
   - `ready 非空`：按 `segment_index` 稳定排序，取前 `QUALITY_SEGMENT_PARALLELISM` 个，`asyncio.gather()` 并发执行。
   - `ready 为空 且 全部 segment 已 completed`（`len(completed) == total`）：调 `step_merge(task)`。
   - `ready 为空 且 仍有 waiting 段`（含上游 pending/generating/**failed 重试中**）：**直接 return，不调 `step_merge`**，让出 tick。
   - `ready 为空 且 存在 blocked 段`（上游缺失或 completed 无候选）：抛 `quality_dependency_blocked`（见 §8.3）。
4. 本批次完成后统一根据数据库真实状态更新进度。
5. 下一调度周期重新计算依赖。

> **⚠️ 为何不能复用旧路径**：现状 `engine.py:610-612` 是 `if not segments: await step_merge(task); return`，而 `step_merge`（`engine.py:674`）在 `len(completed) != expected` 时抛 `invalid_segment_checkpoint_state`，该错误码在 `task/script_split_task.py:79-83` 属于 terminal_codes → **直接 STATUS_FAILED**。新逻辑下"ready 为空但段在 waiting"是正常状态，若误走 step_merge 会把正常等待的任务判成 FAILED。必须在上游分流，不能依赖 step_merge 兜底。

示例：

```text
seg_1: none
seg_2: inherit(seg_1)
seg_3: none
seg_4: inherit(seg_2)

第一批：seg_1 + seg_3
第二批：seg_2
第三批：seg_4
```

### 8.3 无 Ready 节点

若仍有未完成 segment，但 ready 集合为空：

- 存在合法未完成上游（pending/generating/**failed 等待重试**）：正常 **waiting**，不报错，`_step_generate_parallel_batch` 直接 return 让出 tick；同时上游 failed 段自身应进入 ready 在同批或下一批被调度。
- 依赖目标**缺失**，或上游 `completed` 却无可解析 `parsed_result`：抛出 `quality_dependency_blocked`；
- 检测到不可能推进的依赖图：抛出 `quality_dependency_deadlock`。

> **反例（已修）**：若把中间 `failed` 当成终态并禁止进 ready，则质检第 1 轮失败后会立刻 `quality_dependency_blocked`，`qc_max_rounds` 与 force-accept 永不生效。

不得通过空批次反复占用任务而没有状态变化。

## 9. 运行时 Spatial Handoff

### 9.1 数据来源

> **商业实现细节不在本文**：本节讲上游 `parsed_result_json` 的提取内容与运行时交接结构。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「数据来源」。

### 9.2 上下文字段

> **商业实现细节不在本文**：本节讲 `segment_context` 的 handoff 注入字段。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「上下文字段」。

### 9.3 上下文大小控制

> **商业实现细节不在本文**：本节讲交接 JSON 的结构化压缩口径与禁止截断字段。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「上下文大小控制」。

## 10. 继承策略

### 10.1 硬连续性字段

> **商业实现细节不在本文**：本节讲必须逐字段继承的硬连续性字段与坐标比较容差。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「硬连续性字段」。

### 10.2 参考字段

> **商业实现细节不在本文**：本节讲只作参考、不要求逐字段相等的字段。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「参考字段」。

### 10.3 允许的空间变化

> **商业实现细节不在本文**：本节讲 `state_changes` 作为空间变化唯一授权来源的规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「允许的空间变化」。

## 11. 提示词设计

### 11.1 与已提交的 spatial_contract_block 的关系（避免职责重叠）

> **商业实现细节不在本文**：本节讲 handoff 与 `spatial_contract_block` 的职责分叉规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「与已提交的 spatial_contract_block 的关系（避免职责重叠）」。

### 11.2 依赖段（mode=inherit）的 handoff 提示词块

> **商业实现细节不在本文**：本节讲依赖段 handoff 提示词块原文。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「依赖段（mode=inherit）的 handoff 提示词块」。

### 11.3 冲突处理：以 handoff 为准（不报错卡住）

> **商业实现细节不在本文**：本节讲规划契约与真实 handoff 冲突时的处理。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「冲突处理：以 handoff 为准（不报错卡住）」。

### 11.4 `props_present` 与画面描述一致（2026-12-08 文本兜底）

> **商业实现细节不在本文**：本节讲 `props_present` 文本兜底与配套两层防线。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「`props_present` 与画面描述一致（2026-12-08 文本兜底）」。

## 12. 跨 Segment 空间校验

### 12.1 规范化比较

> **商业实现细节不在本文**：本节讲跨段比较前的实体物理状态规范化。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「规范化比较」。

### 12.2 校验规则

> **商业实现细节不在本文**：本节讲跨段校验规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「校验规则」。

失败错误码（社区侧可查）：`quality_cross_segment_spatial_mismatch`、
`quality_dependency_source_missing`。

## 13. 检查点、重试与恢复

> **商业实现细节不在本文**：本节讲依赖就绪判定、handoff 重建与空间相关检查点字段语义。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「检查点、重试与恢复」。

## 14. 合并阶段

> **商业实现细节不在本文**：本节讲合并阶段全局空间连续性修复的防御层边界。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「合并阶段的空间物化」。

## 15. 企业版代码边界

效果模式专属实现放置在：

```text
enterprise/services/script_split_quality/
├── contract.py                 # 编译和校验 spatial_dependency
├── planner.py                  # 阶段一依赖规划提示词
├── strategy.py                 # ready 选择、handoff 构建入口
├── dependency_scheduler.py     # 依赖图和 ready 计算
├── spatial_handoff.py          # 提取与结构化压缩
└── validator.py                # 段内及跨段空间校验
```

核心仓库只负责：

- 读取通用 segment 检查点。
- 调用企业版策略取得 ready segments。
- 对 ready segments 使用现有 `asyncio.gather()`。
- 把策略生成的上下文传给 `parse_script_to_shots`。
- 保存成功、失败和进度检查点。

不得把效果模式的依赖判断、空间字段继承规则或跨段校验细节放入通用调度器。

上列企业模块中的商业实现细节（依赖契约与编译校验、handoff 提取与压缩、继承策略、
依赖段提示词条款、跨段校验规则）已迁入企业包文档
`enterprise/doc/script_split_quality_spatial_dependency.md`。

## 16. 可观测性

每个调度批次记录：

- `task_id`
- ready segment IDs
- waiting segment IDs
- 每个 waiting segment 的依赖目标及目标状态
- 实际并发数量
- handoff 来源 segment/shot
- handoff 原始大小和压缩后大小
- 跨段校验错误码和字段路径

建议日志示例：

```text
[quality-segment-deps] task=39 ready=[seg_0001,seg_0003] waiting={seg_0002:seg_0001}
[quality-spatial-handoff] task=39 target=seg_0002 source=seg_0001/s014 bytes=8231
```

日志中不得记录鉴权 token。

handoff 结构化压缩阈值等参数常量在主仓 `config/constant.py` 维护，其取值口径见企业包文档
`enterprise/doc/script_split_quality_spatial_dependency.md` 的「上下文大小控制」。

## 17. 测试方案

### 17.1 计划契约测试

> **商业实现细节不在本文**：本组用例只测商业空间依赖编译。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「计划契约测试」。

### 17.2 调度测试

> **商业实现细节不在本文**：本组用例只测商业空间依赖调度。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「调度测试」。

### 17.3 Handoff 测试

> **商业实现细节不在本文**：本组用例只测商业空间 handoff 物化。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「Handoff 测试」。

### 17.4 跨段校验测试

> **商业实现细节不在本文**：本组用例只测商业跨段空间校验。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「跨段校验测试」。

### 17.5 回归测试

- `speed/balanced` 行为不变。
- quality 单段任务正常运行。
- quality 全独立段仍可并发。
- quality 全依赖链退化为严格串行。
- segment 重试、强制接纳、暂停和恢复逻辑不变。
- 后续首帧宫格仍严格按幕串行。

## 18. 验收标准

1. 阶段一的每个新 quality segment 都有合法 `spatial_dependency`。
2. 存在依赖关系的两个 segment 从不同时调用 `parse_script_to_shots`。
3. 下游提示词包含上游最后镜头的真实完整空间交接。
4. 下游可以改变 `camera_pose`，但不能无声明改变角色物理位置。
5. 没有依赖的 segment 仍能维持最多 3 个并发。
6. 缺少 `spatial_dependency` 的旧计划在编译期即失败（不静默并发，见 §7.1）。
7. 依赖错误不会造成永久 `generating` 或空调度循环。
8. 所有效果模式专属实现位于 `enterprise/`。
9. 文档、单元测试、集成测试和阻塞调用检查全部通过。

## 19. 已确认的设计决策

- 阶段一负责决定是否需要继承实际空间布局。
- 阶段二根据依赖图选择可并发的 segment。
- 依赖下游必须等待上游检查点完成。
- 下游接收上游最后镜头的完整 `spatial_layout`。
- 角色、道具、容器、锚点和物理位置属于硬连续性。
- `camera_pose` 和构图属于参考信息，允许下一段调整。
- 无依赖段允许并发，不采用全局强制串行。

## 20. 已知约束与实现陷阱

### 20.1 看门狗与单段墙钟上限（现状代码结构，本方案不改变）

worker 单步看门狗为 `WORKER_STEP_TIMEOUT_SECONDS=1080s`（`task/script_split_task.py`，`asyncio.wait_for` 包住整个 `_advance_one_step`；2026-12-20 随段级输出额度 128K token 由 540s 翻倍）。但一个 parallel_child 段在一个 tick 内跑**两个串行的 wait_for**：

1. `parse_script_to_shots`：timeout = `LLM_CALL_TIMEOUT_SECONDS=960s`（`engine.py`）
2. 段级 QC `run_script_split_qc`：timeout = `WORKER_STEP_TIMEOUT_SECONDS=1080s`（`engine.py`）

因此单段墙钟理论上限 = 960 + 1080 = **2040s**，超过 1080s 看门狗。当 LLM 偏慢（接近 960s）且 QC 也占用可观时间时，看门狗可能先触发，把任务误杀进 `paused(step_watchdog_timeout)`。

**缓和因素**：当前 QC `use_llm=False`（纯规则校验，正常毫秒级），实际触发概率低。若要根治，应将段级 QC 的 timeout 调整为独立的小值常量（如 30s），而非复用 `WORKER_STEP_TIMEOUT_SECONDS`。

超时层级（秒，2026-12-20 起整链翻倍）：HTTP/transport **900** < 段级 LLM call **960** < worker step **1080** < 任务租约 **1440**。

### 20.2 接口命名：build_runtime_segment_context 是新建，不是改造现有

> **商业实现细节不在本文**：本节讲企业包内三个相近接口的职责边界与调用点。已迁入企业包文档
> `enterprise/doc/script_split_quality_spatial_dependency.md` 的「已知实现陷阱：接口命名」。
