# 效果模式剧本拆分：增量空间状态设计（B+）

## 1. 文档状态

- 状态：评审修订完成，待用户确认
- 日期：2026-07-17
- 适用范围：效果模式（`sequence_mode=quality`）
- 核心代码边界：`enterprise/services/script_split_quality/`
- 社区版影响：仅增加可选策略钩子，不承载效果模式实现
- 商业实现细节（企业包文档）：`enterprise/doc/script_split_quality_incremental_spatial_state.md`

## 2. 背景

当前效果模式要求分镜 LLM 在长 JSON 中同时完成：镜头创作、全量空间状态抄写、ID 复用、首尾契约匹配、段内移动声明和引用白名单校验。历史错误高度集中在以下类型：

- `quality_continuity_in/out_mismatch`
- `ref_prop_unknown` / `ref_anchor_unknown`
- `quality_undeclared_spatial_change`
- `location_id_not_reserved`
- 长输出导致的超时、截断和多轮修正失败

问题不是单纯的模型能力不足，而是“高维硬约束 × 重复状态输出 × 提示盲区 × 规划波动”叠加。当前实现还存在两处规则错位：

1. 规划提示要求所有相邻段 `continuity_out == continuity_in`，但编译器实际只对 `mode=inherit` 强制。
2. `inherit` 段提示模型以真实 `upstream_spatial_handoff` 为准，但段级 validator 仍同时校验规划期 `continuity_in/out`，形成双重真源。

## 3. 目标与非目标

### 3.1 目标

1. LLM 负责镜头艺术设计和明确发生的空间变化，不再逐镜重复完整世界状态。
2. 后端确定性继承未变化状态，并为每个镜头生成完整规范快照。
3. 下一镜头和下一依赖段始终接收上一镜头的真实完整快照。
4. 降低输出 token、漏字段、ID 幻觉和无意义 QC 重试。
5. 保持现有发布、宫格生图、首帧生成和 handoff 消费方看到的仍是完整 `spatial_layout`。
6. 独立 segment 保持并发；存在空间继承的 segment 保持串行。

### 3.2 非目标

- 后端不解析自然语言来猜测角色是否离开、移动或拿起道具。
- 后端不决定景别、机位、构图、表演和可见主体。
- 本方案不改变速度/均衡模式。
- 本方案不把效果模式核心代码下沉到社区目录。
- 本期不引入新的数据库表；状态继续保存在任务检查点和分镜 JSON 中。

## 4. 方案选择

### 4.1 备选方案

| 方案 | 做法 | 结论 |
|---|---|---|
| A：逐镜完整快照 | 每个镜头都让 LLM 输出所有角色、道具和位置 | 重复字段多，仍容易漏写、超时和前后矛盾 |
| B：纯增量 | LLM 只输出变化，后端仅保存增量 | 下游需要理解增量，兼容成本高 |
| B+：增量输入、完整落盘 | LLM 输出艺术意图和变化；后端物化完整快照 | **采用**，兼顾低负担、可追溯和下游兼容 |

### 4.2 核心原则

> LLM 负责变化，后端负责状态；每个镜头保存完整快照，跨 segment 传递真实快照。

## 5. 总体架构

```text
阶段一规划
  输出：实体、空间目录、segment、依赖、独立段初始状态、计划变化
                              ↓
阶段二 LLM
  输出：镜头艺术字段 + 可见实体 + 当前镜头状态变化
                              ↓
企业版空间状态物化器
  读取上一个规范快照 → 应用变化 → 补齐未变化/画外实体/稳定 ID
                              ↓
确定性校验 → 可选 QC Agent
                              ↓
保存完整 spatial_layout + 最后一镜真实 handoff
```

通用引擎只增加可选策略钩子：

```python
strategy.materialize_segment_result(parsed, segment_context)
```

社区策略保持 no-op；效果模式实现位于：

```text
enterprise/services/script_split_quality/spatial_state.py
enterprise/services/script_split_quality/spatial_materializer.py
enterprise/services/script_split_quality/spatial_validator.py
```

## 6. 阶段一规划契约

### 6.1 新计划版本

> **商业实现细节不在本文**：本节讲 v3 计划 Schema 与 `initial_spatial_state` / `planned_state_changes` 契约。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「新计划版本」。

### 6.2 规划提示修正

> **商业实现细节不在本文**：本节讲规划提示必须写死的条款。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「规划提示修正」。

## 7. 阶段二增量输出

### 7.1 LLM 负责的字段

> **商业实现细节不在本文**：本节讲 `spatial_intent` 增量输出格式与可见性真源。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「LLM 负责的字段」。

### 7.2 支持的变化操作

> **商业实现细节不在本文**：本节讲首期支持的状态变化操作。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「支持的变化操作」。

### 7.3 提示词必须包含的正例

> **商业实现细节不在本文**：本节讲提示词必须包含的正例原文。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「提示词必须包含的正例」。

### 7.4 段内提示投影格式

> **商业实现细节不在本文**：本节讲段内提示的扁平状态投影格式。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「段内提示投影格式」。

### 7.5 多局部二维空间与 segment point scope

> **商业实现细节不在本文**：本节讲多局部二维空间与 segment point scope 规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「多局部二维空间与 segment point scope」。

## 8. 规范空间状态

### 8.1 内部扁平状态

> **商业实现细节不在本文**：本节讲内部扁平规范状态结构与可见性写入规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「内部扁平状态」。

### 8.2 坐标规则

> **商业实现细节不在本文**：本节讲 `position_3d` 的继承与派生规则。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「坐标规则」。

### 8.3 独立段初始状态硬门禁

> **商业实现细节不在本文**：本节讲独立段初始状态的编译期硬门禁。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「独立段初始状态硬门禁」。

## 9. 状态物化算法

### 9.1 镜头顺序物化

> **商业实现细节不在本文**：本节讲镜头顺序物化步骤与纯函数约束。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「镜头顺序物化」。

### 9.2 状态操作语义

> **商业实现细节不在本文**：本节讲各状态操作的前置条件与状态结果。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「状态操作语义」。

### 9.3 物化字段矩阵

> **商业实现细节不在本文**：本节讲 `spatial_layout` 字段职责矩阵。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「物化字段矩阵」。

## 10. 空间目录与 ID 规范化

> **商业实现细节不在本文**：本节讲 `SpatialCatalog` 的构建来源、ID 规范化规则与别名匹配口径。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「空间目录与 ID 规范化」。

## 11. 校验与 QC 分层

### 11.1 执行顺序

> **商业实现细节不在本文**：本节讲确定性校验与 QC Agent 的执行顺序。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「执行顺序」。

### 11.2 自动修复，不占 QC 轮次

> **商业实现细节不在本文**：本节讲不占 QC 轮次的自动修复范围。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「自动修复，不占 QC 轮次」。

### 11.3 Warning

> **商业实现细节不在本文**：本节讲 warning 级诊断码语义。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「Warning」。

### 11.4 Error

> **商业实现细节不在本文**：本节讲 error 级诊断码语义。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「Error」。

### 11.5 强制接纳

> **商业实现细节不在本文**：本节讲空间 QC 强制接纳后的降级语义。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「强制接纳」。

诊断码（社区侧可查）：`spatial_alias_normalized`、`spatial_optional_anchor_dropped`、
`spatial_unplanned_change`、`spatial_planned_change_missing`、
`spatial_position_3d_unavailable`、`spatial_visibility_text_conflict`、
`spatial_reference_ambiguous`、`spatial_entity_unknown`、`spatial_transition_invalid`、
`spatial_destination_missing`、`spatial_prop_ownership_conflict`、
`quality_cross_segment_spatial_mismatch`、`quality_segment_has_no_shots`。

## 12. 与现有 validator 的调整

### 12.1 现有模块替换关系

> **商业实现细节不在本文**：本节讲现有模块在 v2 / v3 下的替换关系。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「现有模块替换关系」。

### 12.2 调用边界

> **商业实现细节不在本文**：本节讲 `spatial_state_version=1` 的调用边界与唯一合法顺序。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「调用边界」。

## 13. 并发与 handoff

> **商业实现细节不在本文**：本节讲并发段的状态隔离与真实 handoff 传递语义。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「并发与 handoff」。

## 14. 兼容与发布

### 14.1 旧任务

- v2 计划继续走旧契约适配器。
- v2 运行中 checkpoint 不升级；任务从规划到发布始终使用创建时的 plan/schema 版本。
- 已有 `spatial_layout` 的历史结果不回填、不迁移。
- 新建 quality 任务使用 v3 + `spatial_state_version=1`。

### 14.2 下游兼容

- 发布前已经物化为完整 `spatial_layout`。
- 宫格生图、首帧队列、分镜编辑器和视频生成无需理解 `spatial_intent`。
- 日志同时保存原始 intent、物化后结果和 diagnostics，方便排查。

### 14.3 失败回滚

新计划带版本字段。若需回滚，只停止生成 v3 计划；v2 读取路径保留一个发布周期，不需要回滚数据库。

## 15. 测试设计

### 15.1 单元测试

> **商业实现细节不在本文**：本组用例只测商业空间状态机与物化器。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「单元测试」。

### 15.2 集成测试

> **商业实现细节不在本文**：本组用例只测商业空间物化与 handoff 集成。已迁入企业包文档
> `enterprise/doc/script_split_quality_incremental_spatial_state.md` 的「集成测试」。

### 15.3 回归测试

- 速度/均衡模式提示词与结果不变。
- 场景层级硬门禁不变。
- 对话语言 QC、实体 ID 校验和发布流程不变。

## 16. 验收标准

1. quality 模式不再因未出镜但未离开的角色产生 `char_xxx:missing`。
2. `inherit` 段不存在 handoff 与规划期 continuity 的双重真源。
3. LLM 原始输出中未变化空间字段显著减少，发布结果仍为完整快照。
4. `ref_anchor_unknown` 不再因空白名单和可选 anchor 大量触发重试。
5. 单段平均输出 token 和空间类 QC 重试次数较上线前下降。
6. 跨段首镜仍能从上游最后镜恢复角色、关键道具和稳定位置。
7. 所有效果模式核心状态机、物化和校验代码均位于 enterprise 目录。
8. 监控每镜 LLM 输入/输出字符数以及 spatial 字段占比，确认输入没有因重复完整快照膨胀。
9. 监控 `spatial_alias_normalized`、`spatial_unplanned_change`、`spatial_planned_change_missing` 和 `_spatial_degraded` 发生率。
10. 监控 present 实体缺少 `position_3d` 的比例及其首帧投影 fallback 比例。

`location_id_not_reserved` 属于并发 registry/ID 预留问题，不把它作为本方案的直接成功指标；仅确认本方案不会增加该错误，根治仍由实体 ID 预留方案负责。

## 17. 实施顺序

1. 先实现 `SpatialCatalog`、规范状态、纯函数转换和黄金测试，不改 LLM 提示。
2. 增加 v3 计划 Schema、`initial_spatial_state` 编译期校验与 v2 固定分流。
3. 实现镜头级 intent 物化、字段矩阵覆盖和完整 `spatial_layout` 回写。
4. 立即联调 `none → inherit → inherit`、degraded handoff 和并发隔离。
5. 接入 quality strategy 钩子；同一改动中替换旧 repair/validator 路径并修复 `_shot_positions.position_3d`。
6. 更新阶段一、阶段二和 QC 提示词、扁平上下文投影及日志。
7. 完成单元、集成和回归测试，以新任务启用 v3，观察错误码、重试次数、token、degraded 与无 3D 比例。

## 18. 实现状态（2026-07-17）

本方案已完成代码接入。实际调用顺序固定为：

```text
阶段一 v3 规划
  → L0 规划编译：对照世界场景树绑定 locations + 新顶层硬门禁
  → 阶段二 LLM 输出艺术字段 + spatial_intent
  → enterprise materializer 按镜头应用规范状态机
  → L1 场景结构硬门禁（locations + space_unit/registry 引用）
  → 段级/跨段确定性校验
  → enable_qc 控制的规则 QC
  → 保存完整 spatial_layout 与规范 handoff
  → 全段完成后 L2 合并全量结构校验（兜底）
```

新顶层提前门禁细节见 `docs/script/script_split_early_new_root_location_gate.md`。

实现边界：

- `enterprise/services/script_split_quality/spatial_state.py`：`SpatialCatalog`、初始状态规范化及 `enter/move/exit/pickup/put_down/transfer` 纯函数状态转换。
- `enterprise/services/script_split_quality/spatial_materializer.py`：使用 `characters_present`/`props_present` 作为唯一可见性真源，保留摄影机与表演字段，确定性生成完整布局和兼容 `changed_positions`。
- `enterprise/services/script_split_quality/contract.py`：按 `schema_version` 固定分流；v2 不升级，v3 编译 `initial_spatial_state` 与 `planned_state_changes`。
- `enterprise/services/script_split_quality/strategy.py`：构建紧凑上下文、真实 handoff、物化钩子和诊断日志。
- `services/script_split_engine.py`：只调用通用策略钩子，不包含效果模式状态机；物化严格早于全部校验与 QC。
- `llm/script_parser.py`：`spatial_state_version=1` 时输出/记录原始 intent 并跳过旧空间 repair。

v3 检查点会保留 `_spatial_final_state`、`_spatial_diagnostics`、`_spatial_degraded` 和 `_spatial_degraded_hops`，供依赖段恢复和 handoff 使用；合并器只发布实体、空间世界和 `shot_groups`，这些内部字段不会进入最终故事板结果。

诊断语义：

- 非法引用或状态变化产生 error，该变化被跳过，最后有效状态不受污染，并标记 degraded。
- 合法但未规划的变化产生 `spatial_unplanned_change` warning，仍按实际镜头应用。
- 规划变化未被任何镜头消费产生 `spatial_planned_change_missing` warning；后端不会替模型执行。
- `spatial_*` warning 会并入规则 QC 报告供观察和后续智能 QC 判断，但 warning 本身不把 `report.passed` 改为 false。
- `planned_state_changes.change_id` 仅用于覆盖核对，`continuity.changed_positions` 只从实际接纳的 intent 单向生成。

日志位于 `logs/script_parser/`：

- `*_08_spatial_intent_raw.json`：LLM 清洗后的 v3 原始 intent。
- `script_split_task_*_spatial_materialized.json`：后端物化后的完整段 JSON。
- `script_split_task_*_spatial_diagnostics.json`：状态机与计划覆盖诊断。
- 既有 `*_01_system_prompt.txt`、`*_02_user_prompt.txt`、`*_03_qc_*` 保持不变。

验证结果：聚焦的契约、状态机、物化、handoff、引擎顺序、提示词与日志测试 79 项通过；扩展的拆分任务、租约恢复、空间投影、首帧宫格与 enterprise 服务测试 98 项通过。静态编译、阻塞调用红线检查和两个仓库的 `git diff --check` 均通过；阻塞检查仍会报告项目原有 R5 advisory warning，但没有新增 R4/R6 违规。
