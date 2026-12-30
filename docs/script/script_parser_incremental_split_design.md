# 剧本分段拆分与断点续传设计

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。

## 1. 文档信息

- 日期：2026-07-13
- 状态：已实施（后端核心 + 前端适配），2026-07-14
- 核心实现：`llm/script_parser.py`
- Web 入口：`POST /api/parse-script`
- 故事板入口：`POST /api/storyboard/{storyboard_id}/generate-from-script`
- 前端入口：视频工作流剧本节点、故事板“从剧本生成分镜”弹窗

## 2. 背景与问题

当前 `parse_script_to_shots()` 将完整剧本一次性提交给大模型，并要求一次性返回包含角色、场景、道具、空间世界和全部分镜组的完整 JSON。长剧本会产生非常大的响应，存在以下问题：

1. 任意位置出现未转义引号等 JSON 语法错误，整份结果无法解析。
2. 模型达到输出上限时，最后一个镜头可能在任意字段中间被截断。
3. 当前末尾补括号修复只能处理极少数纯截断情况，无法修复前部语法错误。
4. 失败后只能重新请求完整结果，已经正确生成的几十个镜头无法复用。
5. `/api/parse-script` 和故事板生成接口需要等待整个 LLM 调用及后处理完成，容易超过浏览器、反向代理或网关超时。
6. 故事板质检重试仍要求重新输出完整 JSON，进一步放大耗时、token 消耗和失败概率。

`logs/script_parser/script_parser_20260713_221538_07_fixed_attempt.txt` 同时出现了前部未转义引号和第 64 镜中途截断，说明仅提高 `max_tokens` 或补全末尾括号无法从根本上解决问题。

## 3. 设计目标

1. 使用模型理解剧本语义并规划分段，不按固定字符数机械切割。
2. 每一段独立调用现有剧本拆分逻辑并独立验证。
3. 已通过的段持久化为检查点，失败时只重新生成当前段。
4. 服务重启、页面刷新或 HTTP 请求结束后仍可继续。
5. 两个现有入口统一改为异步任务和前端轮询。
6. 所有分段通过并完成全局合并校验后，才一次性创建前端节点或故事板分镜。
7. 最大限度复用 `llm/script_parser.py` 中已有提示词、参数、资产匹配、清理、空间连续性修复、分组重排和质检逻辑。
8. 保持最终 `parsed_data` 格式兼容现有下游。

## 4. 非目标

首版不实现 LLM 流式 NDJSON，不要求模型在一条长连接中持续推送镜头。不同供应商的流式协议差异较大，而且单条 JSON 内部仍可能发生语法错误。首版采用多次短请求，每次返回一个完整且可独立验证的 JSON。

首版不在单段完成后立即创建前端节点。前端只显示进度，最终合并校验通过后再物化节点，避免出现半成品工作流。

## 5. 总体架构

系统分为两个模型阶段和一个最终发布阶段：

```text
提交任务
  -> 阶段一：模型规划语义分段
  -> 校验并持久化分段计划
  -> 阶段二：按顺序调用现有 script_parser 生成每一段
       -> 单段解析
       -> 单段验证
       -> 保存检查点
       -> 失败时只重试当前段
  -> 合并全部分段
  -> 全局规范化与质检
  -> 发布最终结果
```

阶段一模型只决定“从哪里分段”，不生成角色、场景、道具、空间世界或具体分镜。阶段二继续使用现有剧本拆分能力，避免维护第二套分镜提示词和字段协议。

## 6. 阶段一：模型语义分段

### 6.1 稳定文本锚点

后端不决定分段边界，只对原始剧本建立稳定锚点，供模型返回可验证的边界。

锚点优先使用自然段；对没有自然段的文本，可以按现有换行、场景标记、镜头标记和完整句子建立更细粒度锚点。锚点化不得改变原文内容或顺序，也不得根据固定字符数直接决定最终分段。

**超长 block 兜底切分**：单个自然段（或无空行整篇）超过 `SEGMENT_MAX_SOURCE_CHARS`（1500，见 `config/constant.py`）时，按自然边界（空行 > 换行 > 句读）切细为多个 block，内容与顺序不变，切细产生的多个 block 共享原 block 行号范围（仅辅助元数据，无下游消费）。这是硬性兜底而非可选优化：block 是规划模型不可再分的引用单元——分段校验要求每个 block 恰好归属一个 segment，而 quality 编译（`enterprise/services/script_split_quality/contract.py`）要求每个 segment 原文不超过该上限，超长 block 会让规划陷入无解死锁（重试必败；2026-11-02 task 286/287 事故：docx 粘贴剧本空行丢失，整篇 2526 字成单 block，任务暂停在规划阶段 5%）。速度/均衡模式 `plan_to_segments` 的 `_part_XX` 切分是计划通过后的第二层兜底，两层各自独立生效。

示例：

```json
[
  {
    "block_id": "block_0001",
    "start_line": 1,
    "end_line": 4,
    "content_sha256": "...",
    "char_count": 21,
    "content": "## 场景1：星湖湾别墅·主卧 - 清晨"
  },
  {
    "block_id": "block_0002",
    "start_line": 5,
    "end_line": 12,
    "content_sha256": "...",
    "char_count": 12,
    "content": "晨光透过白纱窗帘……"
  }
]
```

**char_count（2026-12-24 起）**：每个 block 额外记录 `char_count`（`len(content)`，含空白与换行），由后端精确计算，供规划模型直接累加判断段容量，避免模型自行数字符产生误差。段原文字符数口径必须与后端拼接方式一致：`sum(char_count) + 2 ×（block 数 − 1)`，因为 quality 编译（`enterprise/services/script_split_quality/contract.py`）与 `plan_to_segments` 都用空行拼接各 block 后再 `len()` 硬校验 `SEGMENT_MAX_SOURCE_CHARS`。口径不一致会导致模型算出来不超限、后端却判超限（`segment {id} exceeds 1500 characters` → `quality_plan_invalid` → 规划重试耗尽后 paused）。

### 6.2 分段规划提示词

规划模型获得完整锚点化剧本，并按照以下语义判断分段（判定条款原文属商业提示词资产）：

> **商业实现细节不在本文**：分段规划的判定条款原文（分段语义条款全文）。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「分段规划提示词的空间条款原文」。

不能用“每 N 个字符一段”代替语义分段规划。模型仍根据剧情语义选择主要边界；为保证后续分镜生成稳定性，每段原文同时受 1500 字硬上限约束。该上限由后端按 `char_count` 口径精确校验（见 6.1），规划模型只需按公式累加、不必自行数字符。

规划提示词同时给出“单段最大输出 token”和“原文不超过 1500 字”。模型仍必须优先保持语义完整。后端在还原原文时执行最终硬检查：多 block 超限段优先沿 block 边界继续切细，单 block 超限时依次寻找空行、换行和句末标点，最后才按字符上限兜底。该后处理只收紧模型已经确定的段内范围，不跨模型语义边界重新组合文本。规划阶段不预估镜头数量，实际镜头数完全由后续分镜生成模型决定。

**非正文 block 排除（2026-09-04 起）**：剧本头部的剧名/集标题、爽点/概要/风格/基调等元信息说明、`---` 分隔线、创作备注不构成剧情，由规划模型在分段的同时输出顶层 `excluded_block_ids` 一并排除——这些 block 不进入任何 segment、不生成分镜。判定指引由 `llm/script_segment_planner.py:build_exclusion_instruction` 统一维护：speed 模式内嵌于默认提示词；quality 等策略自定义提示词（`prompt_override`）在 `plan_segments` 必经点统一追加注入（enterprise 代码不进 git，无法也无需单独修改）。对白、旁白、括号动作描述、`[场景 …]` 声明行、`场景编号：` 行属于正文，提示词明确禁止排除。背景：此类“纯标题段”曾导致阶段二拆分模型为无剧情段落凭空编造分镜、与后续段落内容重复（线上事故，工作流 1646 / 任务 656）。被排除 block 中首个 `#{1,3}` 标题行由 `extract_script_title_from_excluded` 提取，持久化于 `plan.metadata.script_title`，合并阶段 `_merge_segments` 未取到剧名时回填。`plan.metadata` 非 dict（模型输出 `null`/`[]` 等）时按缺省重置为 `{}`（`_ensure_metadata_dict` 兜底，规划/合并/发布阶段统一走该函数），不会把已成功的规划拖成 failed——`setdefault` 不会覆盖已存在的非 dict 值，直接对 `null` 赋键会 TypeError。

**分段内容下限（2026-12-19 起）**：与上面的排除指引互补——排除指引管「哪些 block 不进任何 segment」，本指引管「哪些 block 不得单独成段」。`anchorize_script` 按空行切自然段，剧本的场景头（`[场景 …]` + `场景编号：2-2`）恰好独立成一个 block；这类元信息 block 属于正文（排除指引明确禁止排除），但**单独成段**会让阶段二因没有可拍的剧情内容而凭空编造分镜。判定指引由 `llm/script_segment_planner.py:build_segment_content_instruction` 统一维护，注入方式与排除指引一致（speed 内嵌、`prompt_override` 必经点追加），排在全部共享指引最后以获得最高权重。背景：2026-12-19 故事板 180 事故——quality 规划把 23 字符的场景头单独切成 seg_0001（标题「焦黑库房现场开场」），阶段二凭空编造 4 个镜头 31 秒；与 2026-09「纯标题段」事故（工作流 1646 / 任务 656）同型，那次同样用纯提示词修好。本指引**不设代码门禁**：`validate_segment_plan` 仍只做结构校验，模型违反时不会被拦截——先上线观察，复现再补门禁（`segment_without_narrative` 错误码 + 规划重试）。

**分段容量与空间边界（2026-12-24 起）**：`build_segment_content_instruction` 在保留空壳段防护的基础上，明确 segment 是供下游拆镜的大段原文批次，同一物理空间内的对白轮次、动作—反应、线索揭示和情绪变化不再作为碎切依据。同空间相邻内容按单一合并判据处理：合并后 ≤1300 字优先合并，>1300 且 ≤1500 字硬上限仍可合并但切点须落在语义停顿处，>1500 字必须拆段；目标单段约 700～1300 字、非跨空间边界段软下限约 400 字（整篇单空间且不超过硬上限时允许 1 段超出该目标上限）；全篇只有一个物理空间时，正文不超过 1500 字优先 1 段，>1500 且 ≤1800 字优先 2 段。不同物理空间默认按空间切换边界分段，跨空间依赖使用 `mode='none'`，避免错误继承并形成可并发的独立段；连续 2～3 个无复杂调度的极短过场允许受控合并，但必须写全 `spatial_world.space_units`、`primary_space_unit_id`、`related_space_unit_ids`、`allowed_point_ids` 及空间状态字段，无法写全时仍按空间拆段。默认 speed 提示词同步改为“同一物理空间内的连续剧情尽量合并成大段，对白轮次与动作细节交由下游拆成镜头组”。这些规则仍属于规划提示词软约束，不新增后端最小分段字数门禁，也不改变 `shot_group` 分组、镜头组合并或参考生图逻辑。

**移除空间继承依赖硬规则（2026-12-24）**：共享指引原第五节「空间继承依赖（`spatial_dependency`）硬规则」整节删除。
该节对 speed 是死规则——speed 的计划是 schema v1，输出 JSON 模板不含 `spatial_dependency`，
`services/script_split_planner.py` 全文无 `spatial_*` 字段引用，模型照写后字段被后端直接忽略；
对 quality 则是方向冲突——它与 enterprise `build_quality_planning_prompt` 的「无法判断时保守选择 inherit」相反
（本节原话为「不确定上下游空间状态能否严格对齐时，优先 `mode='none'`，不要强行 inherit」），
两条同时进入 quality 的 prompt 会给模型相反建议。删除后 quality 的 inherit/none 判定完全由 enterprise 提示词负责
（`mode=none` 必须给 `initial_spatial_state`、`mode=inherit` 禁止输出、首段必须 `none`、
`from_segment_id` 指向更早段、`camera_pose_policy` 固定 `reference`、`reason` 必填）。
第四节第 2 条、第六节第 3 条、第七节第 3/4 条与示例 B/C 仍保留，属冗余但无害。
`build_segment_content_instruction` docstring 已注明勿再加回。

**移除 continuity 字段要求（2026-12-24 复核）**：共享指引已删除对 `continuity_in` / `continuity_out` 的全部要求，包括「后一段 `continuity_in` 必须与上游 `continuity_out` 保持一致」与合并段的「`initial_spatial_state` / `continuity_in` 取首段开场状态、`continuity_out` 取末段结束状态」。这两个字段属于 v2 契约，v3 编译期由 `enterprise/services/script_split_quality/contract.py` 直接 `pop` 丢弃，enterprise v3 提示词也明确禁止输出；继续要求只会与主提示词对撞，并诱导 inherit 段填写 `initial_spatial_state`（`mode=inherit must not define initial_spatial_state` 编译硬失败 → `quality_plan_invalid` → 规划重试耗尽后 paused）。默认 speed 提示词的 `continuity_notes` 同步移除（全仓无后端消费方）。企业提示词的防御指令同步加强为「任何 segment 都禁止输出 `continuity_in` / `continuity_out` / `state_changes` 等 v2 废弃字段」，契约层保持 `pop` 宽容兜底不变（v2 历史 plan 续跑仍依赖这两个字段）。

### 6.3 分段计划协议

```json
{
  "schema_version": 1,
  "excluded_block_ids": ["block_0001", "block_0002"],
  "segments": [
    {
      "segment_id": "seg_0001",
      "block_ids": ["block_0003", "block_0004"],
      "title": "主卧清晨",
      "summary": "苏晚醒来观察熟睡的林诚"
    }
  ]
}
```

`excluded_block_ids` 为非正文 block（头部元信息），与 `segments` 的 `block_ids` 合计覆盖全部锚点；整个剧本都是正文时输出空数组（旧模型输出无该字段，后端按空集处理，行为不变）。

### 6.4 后端计划校验

后端不替模型重新分段，只验证：

1. `segment_id` 唯一且顺序稳定。
2. 所有 `block_id` 均来自原始锚点集合。
3. 每个锚点恰好出现一次（归属某个 segment 或 `excluded_block_ids`）。
4. 分段顺序与原文一致。
5. 单个分段的 `block_id` 连续，不允许跨过未包含的文本。
6. 不允许空分段。
7. `excluded_block_ids` 只做结构校验：id 合法、不重复、不与分段重复包含；合计与 segments 覆盖全部锚点。block 是否属于非正文由规划模型判断，后端不做内容审核。

如果计划 JSON 或覆盖校验失败，只重试阶段一。规划成功后将计划持久化，正常执行路径不重复调用规划模型。1500 字硬限制在计划持久化之前完成，因此阶段二不再自动触发局部再规划，也不会删除并重建已经存在的 segment 检查点。

**空计划错误码区分（2026-10-15 起）**：`segments` 缺失/为空时，若全部锚点都被 `excluded_block_ids` 排除，说明模型认为剧本没有任何正文（全部是标题/概要/占位文本），重试不会改变结论——报专门错误码 `plan_all_blocks_excluded`（消息提示"请检查剧本内容是否完整"），替代含糊的 `plan_no_segments`。内容信息不足的主拦截点在任务创建前：正文（strip 后）低于 `ScriptSplitConstants.MIN_SCRIPT_SPLIT_CHARS`（20 字）直接 4xx `script_content_insufficient`，不创建任务（见 `docs/script/script_split_precondition_and_time_suffix.md`）。

**规划重试跨 tick 检查点（2026-09-04 起）**：阶段一规划同样严格遵守"一次 scheduler tick 最多一次 LLM 调用"。效果模式（v3 空间连续性规划）+ thinking 模型单次规划调用可达数分钟，若在同一个 `step_plan()` 内循环重试，多轮调用会共享 `WORKER_STEP_TIMEOUT_SECONDS`（2026-12-20 起为 1080s）看门狗预算：第 1 次尝试校验失败后，第 2 次尝试会在看门狗到点时被整体取消，任务被误标为 `step_watchdog_timeout` 暂停且丢失全部规划进度（历史事故：2800 字剧本 + 效果模式 + 深度思考反复命中该误杀）。现在每次校验失败后将 `{"attempt": N, "last_errors": [...]}` 检查点持久化到 `request_config[_plan_checkpoint]`（常量 `PLAN_CHECKPOINT_CONFIG_KEY`）并正常结束当前 tick、释放租约；下一 tick 携带 feedback 定向重试。达到 `PLAN_MAX_RETRIES` 上限后以最后一轮首个错误进入 `paused(plan_failed 或具体校验码)`。用户显式 resume（恢复目标为 `queued`，即无已持久化计划）时清除该检查点给满重试预算，与段级 `reset_retry_budget` 语义一致；`step_plan` 的 L0 复检清空旧计划重规划时同样重置检查点。

阶段二发生 `MAX_TOKENS`、重复截断或调用失败时，只在当前分段的有限重试范围内处理。调用重试达到上限时，如果检查点中已经存在最近一次成功解析的完整 `parsed_result_json`，则强制保存该候选为 `completed`，并在最后一次错误上保留 `_forced_accept=true` 后继续合并发布；只有从未得到任何可解析候选时，当前段才保留为 `failed`、根任务进入 `paused`。质检失败采用相同的可用候选优先原则：拆分与质检最多循环 `qc_max_rounds` 次，仍不通过时采用最后一轮完整 JSON。该线性失败路径避免 `planning/replan → generating → planning` 循环和检查点重建复杂度，同时不会让非致命质检问题或后续修正调用异常永久阻塞拆分。

场景父级结构是上述 forced-accept 的明确例外。`new_root_location_forbidden`、`location_parent_invalid` 带 `_hard_gate=true`，无论 `enable_qc`、修正轮数或调用重试是否耗尽都不得强制接纳。段级、合并级和发布前会分别重跑结构硬门禁；合并发现历史完成段非法时原子重开具体段并按数据库实际状态校准 `completed_segment_count`，发布前失败则禁止调用 location bootstrap 和创建分镜。

**`unreachable_root` 已取消（2026-08-18）**：政策已允许新顶层落库后，父链链端是「待落库的新顶层」视为合法，不再报「父级链无法到达已有数据库场景」。`location_parent_invalid` 仍拦截真正的结构错误（`cycle` / `missing_parent`）。存量因旧 `unreachable_root` 暂停的任务 error code 仍是 `location_parent_invalid`，修复上线后需 force resume 一次。

**已绑定 `location_db_id` 的场景（2026-07-17 起）**：段生成提示要求 LLM 禁止乱写 parent；`sanitize_parsed_location_references` 在确认 `location_db_id` 对应真实 DB 行后，会按数据库 `parent_id` 回写或清空规划 `parent_id`，使“库中顶层场景被模型写成子场景”不再触发 `location_parent_conflict`。

**父级冲突降级（2026-07-30 起）**：`location_parent_conflict` 不再是硬门禁。**显式 `location_db_id` 或规范化精确同名**匹配到 DB 场景但父级不一致时，`sanitize_parsed_location_references` 照常绑定该 DB 场景并按数据库层级回写/清空 `parent_id`（不信 LLM 写的父级），冲突仅记入 `metadata.location_parent_auto_aligned` 警告；`validate_full_location_structure` 对任何入口残留的父级不一致也就地按数据库对齐并记 warning，不再返回错误阻断拆分。该码同时移出 `RESUME_BLOCKED_ERROR_CODES`。**后缀模糊匹配（如“阳台”撞上“酒店A阳台”）且父级不同的除外**：视为不同物理场景，L0 `bind_planned_locations` 与 sanitizer 均拒绝绑定、保留为新场景等待 bootstrap，避免镜头引用错误资产。L0 复检（`_planned_location_hard_errors`）会把对齐后的 bound locations 回写 `compiled_registry` 并由调用方持久化 `segment_plan_json`、按 id 同步 `accepted_registry_json`，避免旧层级继续随规划下发段生成。

**生成进度展示（2026-07-17 起）**：`progress` 在 `segment_generation` 阶段按段表实时 `count(completed)/total` 计算（`10 + 75 * completed/total`，上限 84），并对历史 progress **只增不减**，避免硬门禁重开段后 UI 从 80%+ 掉回 40%。轮询 `to_public_status` 同步用段表推导 `completed_segments` 与当前未完成段序号（`get_first_uncompleted`），避免出现「第 6/6 段但仅完成一半」的错位文案。

**同一物理场景不因时间复制（2026-07-17 起）**：段生成与效果模式规划提示均要求：剧本中同一地点在不同时段（如「前台-深夜十二点」）必须复用同一 location / location_db_id；禁止新建「前台（深夜版）」等时间变体场景；时间只写在分镜的画面与氛围描述中（2026-12-22 起 `time_of_day` 已从拆分提示词退役，见 §30）。

**全局 ID 临时键（2026-07-17 起）**：段生成提示要求——已有实体复用 registry 中的 `char_/loc_/prop_`；**新建实体使用本段唯一临时 id**（`loc_tmp_xxx` / `prop_tmp_xxx` / `char_tmp_xxx`），不要自行从 001 重开或占用已用号段。引擎在校验前调用 `rewrite_segment_entity_ids`：按 **name / \*_db_id** 匹配 registry 强制复用；未命中则按预留游标发号，并改写段内全部精确 id 引用，从而消化 `*_id_should_reuse` 与 `*_id_not_reserved` 类常见模型错误。

段级生成严格遵守“一次 scheduler tick 最多一次 LLM 调用”。本轮解析成功但 QC 未通过时，segment 立即持久化最近一次完整 `parsed_result_json`、结构化 `validation_errors` 和重试计数，然后正常结束当前 tick、释放租约；下一 tick 再把这些检查点作为 `previous_parsed_result + qc_feedback` 发起一次定向修复。网络失败计数与 QC 修正轮次分别保存在错误元数据中，互不挤占预算。禁止在一个 `step_generate_segment()` 内循环发起多次模型请求，否则多轮请求会错误共享同一个 worker watchdog 时限。

## 7. 阶段二：复用现有 script_parser 逐段拆分

### 7.1 复用原则

保留 `parse_script_to_shots()` 作为核心拆分函数，不另写一套分镜字段定义。需要做的改造以参数化和函数提取为主：

1. 继续使用 system prompt：主源为 skill `script-parser`（`get_script_parser_system_prompt(user_id)`，支持用户级自定义），缺失时回退内置 FALLBACK。
2. 继续使用现有数据库角色、场景和道具加载逻辑。
3. 继续使用语言、模型、思考模式、多人对白拆分、强制中景、无背景音乐等参数。
4. 继续使用现有 JSON 示例和业务规则（user prompt 仍在 `script_parser.py` 内拼装）。
5. 继续使用 `sanitize_parsed_prop_references()`。
6. 继续使用 `sanitize_parsed_location_references()`。
7. 继续使用 `repair_spatial_layout_continuity()`。
8. 继续使用 `reorganize_shot_groups()`。
9. 继续使用 `script_split_qc_agent`，但将问题映射到对应分段后局部重试。

### 7.2 建议增加的可选上下文

为 `parse_script_to_shots()` 增加可选的分段上下文，默认值为空，保证原调用兼容：

```python
segment_context: Optional[Dict[str, Any]] = None
strict_json: bool = False
```

不新增 `retry_feedback`。分段重试复用现有的 `previous_parsed_result` 和 `qc_feedback`：

- JSON 根本无法解析时，没有合法的 previous result，只传结构化 `qc_feedback`。
- JSON 可解析但业务校验失败时，把当前段合法 JSON 作为 `previous_parsed_result`，把段级问题列表作为 `qc_feedback`。
- 全局质检定位到某段时，同样通过这两个现有参数重拆该段。

实现中，段级生成循环会保留最近一次可解析的当前段 JSON。业务校验失败后的下一轮同时传入该 JSON 和 `qc_feedback`；超时、网络失败或 JSON 解析失败不会用空值覆盖此前可用结果。重试提示要求返回包含 `characters`、`locations`、`props`、`spatial_world`、`shot_groups` 的当前段完整 JSON，而不是只返回 `shot_groups`。

现有 `qc_retry_block` 需要增加“当前为单段修复，只输出当前 segment”的模式说明，但不建立第二套反馈注入机制。

`segment_context` 包含：

```json
{
  "task_id": 123,
  "segment_id": "seg_0003",
  "segment_index": 3,
  "total_segments": 8,
  "accepted_registry": {
    "characters": [],
    "locations": [],
    "props": [],
    "spatial_world": {}
  },
  "previous_tail_summary": [],
  "continuity_state": {},
  "id_reservations": {
    "character_start": "char_007",
    "location_start": "loc_011",
    "prop_start": "prop_005"
  },
  "source_block_ids": ["block_0010", "block_0011"]
}
```

现有普通调用不传这些参数时，行为保持不变。持久化分段任务传入上下文后，提示词会增加分段作用域、历史摘要使用、实体 ID 复用与编号重排等约束（条款原文属商业提示词资产）：

> **商业实现细节不在本文**：段生成提示词中上下文注入与实体复用等条款原文。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「spatial 上下文注入」。

### 7.3 上下文控制

后续请求不携带所有历史完整 JSON，只携带：

- 已合并的精简资产注册表。
- 上一段最后一至两个镜头摘要。
- 已完成分段 ID。
- 当前失败段的结构化错误反馈。

其中空间上下文的注入细节属商业实现：

> **商业实现细节不在本文**：注入的空间块构成与渲染口径。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「spatial 上下文注入」。

这样可以利用历史记录继续生成，同时避免输入上下文随分段数量无限增长。

### 7.4 单段输出

为了最大限度复用，单段仍返回现有完整顶层格式：

```json
{
  "script_title": "...",
  "total_duration": 32,
  "style": "...",
  "characters": [],
  "locations": [],
  "props": [],
  "spatial_world": {},
  "shot_groups": []
}
```

任务从第一段开始维护唯一的 `accepted_registry`。后续模型必须直接复用其中的全局 ID；后端不在合并阶段对深层空间结构做无约束的通用 ID 重写。

实体处理规则：

1. 数据库主键相同或规范化名称相同的实体必须复用已有全局 ID。
2. 新实体只能使用当前段预留的下一组 `char_NNN`、`loc_NNN`、`prop_NNN` ID。
3. 当前段校验通过后，新实体才原子加入 `accepted_registry`，预留游标随之推进。
4. 模型给同一实体分配新 ID、复用已占用 ID，或引用未登记 ID 时，拒绝当前段并通过 `qc_feedback` 要求重输出。
5. 只在最终阶段重排 `group_id`、`shot_id` 和 `shot_number`；角色、场景、道具、空间单元、锚点和槽位 ID 一旦接受便保持稳定。

空间引用校验使用只读的“`accepted_registry` + 当前候选段顶层实体”联合视图。这样当前段新声明的角色、地点和道具可以被本段 `spatial_layout` 引用，但不会提前写入正式 registry；实体 ID 规则与空间引用规则全部通过后才执行原子提交。未在历史 registry 或当前段声明的 ID 仍按 unknown 引用拒绝。

### 7.5 `spatial_world` 与 `spatial_layout` 的统一 ID 策略

> **商业实现细节不在本文**：`spatial_world`/`spatial_layout` 的统一 ID 策略（物化器的 ID 规则与空间引用完整性校验口径）。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「`spatial_world` 与 `spatial_layout` 的统一 ID 策略」。

## 8. 单段校验与重试

每段生成后按顺序执行：

1. JSON 语法解析。
2. 基于 `shot_groups` 的顶层必需字段验证。
3. `shot_groups`、`shots` 类型和空值验证。
4. 必填镜头字段验证。
5. 角色、场景和道具引用验证。
6. 分镜组时长验证。
7. 对话、景别、`presentation` 等现有业务规则验证。
8. 与上一段连续性状态校验。
9. 资产清理、空间修复和分组重排。

规则质检中的角色首帧检查以 `characters_present` 的全局 ID 为输入，但不直接在描述文本中搜索 `char_NNN`。执行时先合并任务级 `accepted_registry.characters` 与当前候选段的 `characters`，建立 ID 到角色名称的映射，再严格检查 `opening_frame_description` 是否包含 `【【角色名】】`。这样既保持镜头引用使用稳定 ID，也支持后续分段引用此前已经接受、当前段不再重复声明的角色。

拆分不再自动产出对口型（develop_f1212 起）：发布场景时 `services/storyboard_scene_type.py` 一律推断为 `video`（单人画内对白近景也不再启发式归为对口型）。develop_f1396c 起提示词与 JSON 示例**不再要求模型输出 `presentation` / `presentation_reason`**——这两个字段落库值一直由 `resolve_scene_video_type` 规则重算（模型输出从未被读取），规则 QC 仅在模型仍输出 `presentation=digital_human` 时报 `DH_AUTO_SPLIT_DISABLED` 打回（自定义旧技能可能残留该字段），不输出则静默通过。同一批退役的零消费字段见 `docs/storyboard/spatial_3d_preview_design.md` §22.4。保留两条边界：硬规则（多说话人/无人出镜/说话者不在画内/强动作）仍强制 `video`；显式存储的 `video_type`（用户在分镜详情手动切换后经反向转换往返携带）经 `_explicit_video_type` 优先采信，手动选择在往返中保真。对口型分镜的唯一入口是用户手动切换（`services/storyboard_video_type_service.py`）。

无对白镜头占比只保留为 QC 诊断统计，不作为质检失败条件，也不再推断原剧本是否含对白。这样不会误伤压抑氛围、默剧或纯视觉叙事。质检问题进入重拆提示时必须保留原始 `severity`、`shot_ref` 和 `field`，便于模型只修复准确镜头与字段。

持久化任务使用 `strict_json=True`，不接受通过“查找最后一个 `]` 再补 `}`”得到的部分结果。语法错误和截断都必须重试当前段，防止把不完整分镜误判为成功。

合并阶段读取分段列表时，`ScriptSplitSegmentModel.get_all()` 和 `get_completed()` 必须显式使用数据库封装的 `fetch_all=True`。`execute_query()` 默认不抓取结果集；遗漏该参数会把数据库中真实存在的完成检查点误读为空列表，并错误产生 `invalid_segment_checkpoint_state: completed=0`。

现有 `validate_parsed_script()` 仍校验旧的顶层 `shots` 结构，仓库中没有其他调用方。实施时直接将它修正为当前 `characters + locations + shot_groups[].shots[]` 协议，并拆出可复用的段级/全局校验选项，不再另写一套互相漂移的验证器。

现有兼容修复分支在补括号成功后会提前 `return`，跳过资产清理、空间修复、分组重排和 metadata。实施时必须同时修正：

- `strict_json=True`：完全禁用末尾补括号，解析失败交给当前段重试。
- `strict_json=False`：保留兼容修复能力，但补全成功后只能给 `parsed_data` 赋值，必须继续执行与正常 JSON 相同的完整校验和后处理，禁止提前返回。

重试分为：

- JSON、Schema、业务错误：携带错误列表立即重试当前段。
- LLM 限流、网络异常：指数退避后重试当前段。
- 鉴权失效：任务进入 `waiting_auth`，用户恢复页面后使用新 token 继续。
- 达到单段最大尝试次数：已有可解析候选则强制接纳并继续；没有候选才进入 `paused`，保留全部已完成段。
- 上述规则不适用于场景父级结构硬错误；只要 `_hard_gate=true` 的错误仍存在，即使已有可解析候选也进入可恢复 `paused`，绝不 forced-accept。
- 模型返回 `MAX_TOKENS`、连续截断或重复校验失败：当前段在有限次数内携带反馈重试，耗尽后优先复用最近一次完整候选，不重建分段计划。

单次段级 LLM coroutine 使用 `LLM_CALL_TIMEOUT_SECONDS`，底层 HTTP 使用 `LLM_HTTP_TIMEOUT_SECONDS`，整个调度步骤使用更大的 `WORKER_STEP_TIMEOUT_SECONDS`。三者满足 `HTTP < LLM call < worker step`，为异常转换、检查点写入和租约释放保留余量。worker watchdog 触发时根任务进入可恢复的 `paused` 并保留 `active_key` 和 segment 检查点，不再进入终态 `failed`。

**单步统一预算与 3D 回看 post-processing 检查点（2026-12-04 起）**：worker 单步开始即建立 `loop.time() + WORKER_STEP_TIMEOUT_SECONDS` 的绝对 deadline（`task/script_split_task.py:_advance_claimed_step`），串行与 quality 并行子任务共享同一值；看门狗 2026-12-20 随段级输出额度提升到 128K token（`SEGMENT_MAX_OUTPUT_TOKENS=131072`，见 §超时常量）由 540s 整链翻倍到 1080s（单段生成墙钟需求约 7~8 分钟），层级数值见 §17。

**角色定向补写 post-processing 检查点（2026-12-10 起）**：效果模式且开启 3D 导演台时，段生成落回看 pending 检查点后，下一 tick 先做一次**角色定向补写**——确定性检测「提示词提到但本场景段 3D 链上没有」的角色（`services/storyboard_spatial/three_actor_presence.detect_missing_actors`），有候选才调用一次模型逐角色判定是否物理在场（**提到 ≠ 在场**，不在场只留诊断），在场才按确定性验收插入 `makeActor`。补写后重跑守卫链，用 `save_post_processing_checkpoint` 落 `space_actor_fill_done` 标记后 return，回看推到再下一 tick（回看摘要因此能看到补进去的人偶）。失败/超时/解析失败一律 fail-open 保留第一稿并落 done，不重试、不重复付费；老商业包缺入口时整段跳过。设计口径见 `docs/storyboard/location_3d_space_design.md` §2.3 / §12.12。

> **商业实现细节不在本文**：空间回看、角色定向补写与描述方位校对在单步 deadline 内的预算切分、检查点落库与失败重试策略。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「单段校验与重试中的空间部分」。

`BaseLLMClient.call_api` 及各生产实现（OpenAI 兼容/Ollama/vLLM 用 `client.with_options(max_retries=...)`，Gemini 仅签名对齐、行为不变）新增可选 `request_max_retries`，默认 `None` 保持各客户端既有重试行为。

> **租约与僵尸段：** 任务租约在 claim 时写入、步结束时 `release_lease`；**正常运行中当前不会自动续租**（`renew_lease` 未接入调度路径）。段状态卡在 `generating` 时效果模式 ready 不会调度，可导致 UI 假进度而 llm 无新日志。详见 [任务租约与僵尸段回收](./script_split_lease_and_stale_segment_recovery.md)。

用户点击继续后根据持久化检查点恢复：已有最终结果或发布阶段错误恢复到 `publishing`；已有分段计划恢复到 `generating`，只续跑未完成段；尚无计划才恢复到 `queued` 重新规划。对于因重试耗尽进入 `paused` 的生成阶段任务，若当前段已有 `parsed_result_json`，恢复动作保留耗尽计数，使下一 tick 直接强制接纳该候选；没有可解析候选的段则把 `_qc_round` 和 `_call_failure_count` 重置为 0，开启新的重试周期。`parsed_result_json`、错误反馈和全生命周期 `attempt_count` 始终保留用于定向修复与诊断。显式的零值计数不会再被历史 `attempt_count` 覆盖。重试提示要求模型重新输出当前段完整 JSON，不输出 diff。

**恢复时逐段重置（2026-12-11 起）**：`reset_retry_budget` 遍历**全部**未完成段并逐段判定——无完整候选的段一律重置周期计数（含 `_stale_recovery_count`）并写回 `pending`；有完整候选的段仅第一个未完成段在未要求保留时重置，其余保持不动（耗尽时由引擎下一 tick 直接强制接纳，不再调用 LLM）。此前只重置第一个未完成段：效果模式多段并行，外部故障（如 LLM 欠费熔断）会让同批多个段同时耗尽，排在其后的耗尽段恢复后在下一 tick 零调用直接再次 `paused`，每点一次「继续」只能推进一段。

## 9. 分段合并与全局校验

全部段成功后，按 `segment_index` 合并：

1. 按 `accepted_registry` 汇总角色、场景、道具和 `spatial_world`。
2. 验证所有镜头已经直接引用任务级稳定 ID，不在此阶段深层改写空间 ID。
3. 按原文顺序拼接 `shot_groups`。
4. **效果模式**：以 `compiled_registry` 为真源，在 `_merge_entity_collection` 内对角色/场景/道具合并时，name 冲突按先来后到收敛为单一 canonical ID（不再抛致命错误），累积 `id_map` 后精确重写整棵树的 ID 引用（消除并发段 ID 不一致，详见 §24）。
5. 统一生成 `group_id`、`shot_id` 和 `shot_number`。
6. 重新计算总时长和 metadata。
7. 再执行一次资产清理、空间连续性修复和分组重排。
8. 验证原始 `block_id` 完整覆盖。
9. 执行现有拆分质检。

场景引用清理不能只依赖分段 JSON。进入合并阶段后，worker 必须根据任务的
`world_id` 异步加载该世界的完整场景树，并把它传给
`sanitize_parsed_location_references()`：数据库中真实存在的
`location_db_id` 与对应 `shot.location_id` 必须保留；`location_db_id=null`
的新场景继续保留，交给发布阶段的场景资产化逻辑创建；只有无法在当前世界中
核实的非空数据库 ID 才按模型幻觉清除。同步数据库查询通过
`asyncio.to_thread()` 执行，不能阻塞 Web 或调度器的事件循环。

道具引用清理同理（2026-07-28 修复）：合并阶段必须同时加载世界道具列表
（`PropsModel.list_by_world`，分页大小 `ScriptSplitConstants.MERGE_PROPS_PAGE_SIZE`）
并把 `db_props` 与任务级 `script_content` 一起传给
`sanitize_parsed_prop_references()`；否则 DB 匹配与剧本文本兜底都失效，
所有道具会被误判成幻觉清空（`props=[]`、`props_present` 置空），
视频工作流前端因 `scriptData.props` 为空无法匹配任何道具。

合并重排（`renumber_global`）后统一回填 shot 级场景字段
（`_enrich_shot_location_fields`）：按 `shot.location_id` →
`locations[].location_db_id` 映射（未命中时沿 `parent_id` 向上递归，对齐旧
`_match_location_to_db` 行为），把 `db_location_id` / `location_name` /
`db_location_pic` 写到每个 shot 上。视频工作流来源不经过 §15 发布阶段的
场景资产化 bootstrap（该阶段才回填 storyboard 用 shot 字段），前端
`syncShotFramesToShots` 只能依赖这些 shot 级字段匹配世界场景，因此该回填
必须在合并阶段对全部来源完成；故事板来源幂等无害。名称/参考图直接取合并
阶段已加载的 DB 场景树，不做逐 shot 查库。

每个内部镜头在最终发布前保留来源信息：

```json
{
  "_segment_id": "seg_0003",
  "_source_block_ids": ["block_0010", "block_0011"]
}
```

质检问题由 `shot_id` 映射回分段：

- 单段字段问题只重新生成对应段。
- 跨段连续性问题从最早受影响段重新生成。
- 纯编号、排序和 metadata 问题由后端修复，不调用模型。

最终对外返回前移除内部来源字段，保持下游协议兼容。

## 10. 为什么必须改为异步任务

即使单次 LLM 调用设置了 300 秒超时，多个分段串行执行的总时间也可能达到数分钟。继续让浏览器等待一个 HTTP 请求会面临：

- 浏览器主动取消。
- Nginx、网关或负载均衡器超时。
- 应用进程重启导致连接断开。
- 用户刷新页面后无法获取已完成进度。

因此 Web 请求不能等待所有分段完成。提交接口只创建持久化任务并返回 `202`，前端定期轮询状态。

## 11. 持久化数据模型

采用专用表，不直接复用 `async_tasks`。虽然 `async_tasks` 名义上是通用异步任务表，但当前实际 driver 协议是“提交外部服务 -> 保存 `external_task_id` -> 轮询外部 `project_id` -> 产出 `result_url`”，`task/runninghub_async_task.py` 的 `DRIVER_MAP` 也只注册 RunningHub 外部任务。

剧本拆分属于内部多阶段编排，需要分段检查点、规划版本、真实进度、连续性状态、活动任务幂等键、协作式取消和故事板发布状态。若复用 `async_tasks`，仍需向通用表加入这些专属字段并改造外部 driver 生命周期，耦合成本高于专用根任务表。因此采用 `script_split_task + script_split_segment`，但调度方式复用现有 APScheduler。

### 11.1 `script_split_task`

```text
id
user_id
source_type                  video_workflow / storyboard / cli
source_id
source_node_key
active_key
script_sha256
script_content
request_config
status
phase
progress
plan_revision
segment_plan_json
current_segment_index
total_segment_count
completed_segment_count
accepted_registry_json
continuity_state_json
final_result_json
last_error_code
last_error_message
auth_token
cancel_requested
worker_id
lease_until
create_at
update_at
completed_at
```

状态：

```text
queued
planning
generating
merging
validating
publishing
completed
paused
waiting_auth
cancelling
failed
cancelled
```

`active_key` 根据用户、来源、剧本哈希和拆分配置生成，并建立 `UNIQUE KEY uk_script_split_active_key(active_key)`。任务进入 `completed/failed/cancelled` 等不可恢复终态时将 `active_key` 置为 `NULL`，利用 MySQL 允许多个 `NULL` 的特性保留历史记录。

提交接口直接尝试插入；并发冲突时通过唯一键捕获并回查已有任务，或使用不覆盖任务参数的 `INSERT ... ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)`。不能仅使用“先查询再插入”，否则并发请求仍会创建重复任务。

### 11.2 `script_split_segment`

```text
id
task_id
segment_index
segment_id
source_block_ids
source_content
source_sha256
status
attempt_count
raw_response
parsed_result_json
validation_errors
continuity_in_json
continuity_out_json
create_at
update_at
completed_at
```

唯一约束：

```text
UNIQUE(task_id, segment_index)
UNIQUE(task_id, segment_id)
```

实施时必须新增 Alembic 迁移，并同步新增 model 文件及文件末尾建表 SQL。JSON 和文本字段使用 `utf8mb4`，保证中文和表情符号安全。

两个新表统一使用 `create_at/update_at`，遵循故事板和 `download_queue` 相邻模型惯例；终态时间使用任务表中普遍存在的 `completed_at`。

## 12. APScheduler 执行与崩溃恢复

不能只使用 FastAPI `BackgroundTasks` 或内存中的 `asyncio.create_task`，因为进程重启后内存任务会丢失。也不新增独立常驻 Worker 进程。

剧本拆分消费者注册到现有 `task/scheduler.py:init_scheduler()`。由于处理函数是异步函数，注册方式沿用现有任务的 `_run_async_task` 包装，而不是让 `BackgroundScheduler` 直接调用 coroutine：

```text
script_split_job = partial(
    _run_async_task,
    process_script_split_tasks,
)
scheduler.add_job(
    script_split_job,
    IntervalTrigger(seconds=配置值),
    id="process_script_split_tasks",
    max_instances=1,
    coalesce=True
)
```

单调度器模式由仓库根目录 `scheduler.lock` 保证唯一；多 worker 模式则依赖数据库租约。`worker_id` 保存 `hostname-pid-claim_uuid` 形式的每次领取唯一令牌，所有可执行状态（包括 `queued`）统一要求租约为空或过期。续租、释放和僵尸段回收都必须匹配该令牌，旧 worker 无法操作新 owner 的租约。

每次 scheduler tick 最多推进一个任务的一个有限步骤：

1. 原子领取一个租约为空/过期且状态可执行的任务，写入唯一 `worker_id/lease_until`。
2. claim 后在同一租约保护下集中回收上个进程遗留的 `generating` 段。
3. 启动续租守护，只执行规划、一个分段、合并校验或发布中的一个步骤。
4. 步骤完成后立即保存检查点，并按 `task_id + worker_id` 条件释放租约。
5. 下一次 tick 再推进后续步骤。

这样避免一个 APScheduler job 连续占用数十分钟，也让取消、暂停和进度查询能在段间及时生效。续租周期不超过租期三分之一；续租失败或 owner 已变化时立即取消当前 coroutine，不再覆盖新 owner 状态。僵尸段连续回收达到 3 次后进入可恢复 `paused(segment_repeatedly_interrupted)`。该计数只针对真实中断（进程崩溃、看门狗超时）：`TaskPaused` / `WaitingAuth` 是单步已结束的确定性暂停，worker 写入任务状态前先把残留的 `generating` 段还原为 `failed`（`release_generating_segments`，只翻状态、检查点不变），避免被下一次回收误计为「生成中断」。

所有异步 Web 接口中的同步数据库访问使用 `asyncio.to_thread()`。现有同步 LLM 客户端在线程中调用，并使用 `config/constant.py` 中明确的请求超时。禁止无超时的 `Future.result()`，也不使用临时 `ThreadPoolExecutor` 包装 `asyncio.run()`。

## 13. API 设计

### 13.1 视频工作流提交

保留：

```http
POST /api/parse-script
```

响应改为：

```json
{
  "code": 0,
  "message": "剧本拆分任务已创建",
  "data": {
    "task_id": 123,
    "status": "queued",
    "status_url": "/api/script-split/tasks/123"
  }
}
```

HTTP 状态码为 `202 Accepted`。

`enable_director_stage`（请求体，缺省 false）与 `workflow_ratio`：画布直连拆分同样把
「生成 3D 导演台」开关透传进 `request_config`（语义同下节故事板提交）。**2026-12-19
修复**：本接口在 `server.py` 里的 `request_config` 是手写字段清单，此前漏了
`enable_director_stage`——前端勾选后被静默丢弃、按默认关闭处理，画布拆分从不产出
`three_scene_code`（分镜帧既没有「创建导演台」按钮，也不会自动跟随创建）。画幅
`workflow_ratio` 由前端在开启 3D 导演台时携带（3D 空间代码的景别取景守卫与竖屏同框
提示按它换算，故事板链路同样注入）；缺省不写该键，未开 3D 的请求幂等键保持不变，
引擎按竖屏保守口径。回归用例 `tests/api/test_parse_script_director_stage.py`。

**发布终检（2026-12-20）**：画布直拆不物化分镜（节点由前端自行生成），但任务标记
completed 之前同样过一遍发布终检——越界钳制（角色/道具站位移入场景房间包围盒，GLB
场景取 `spatial_json.room`）、整链取景复检、越轴守卫、道具定义回收与终检后诊断，有改动
才写回 `final_result_json`；故事板专用的世界分解与资产化不在其列，终检异常放行。此前
非故事板来源直接标记完成、守卫从不执行（画布工作流 14：GLB 房间外的角色进了导演台）。
回归用例 `tests/services/test_script_split_publish_final_check.py`，机制见
`docs/storyboard/scene_3d_world_binding.md` §2.3。

**参照物锚定（2026-12-20）**：越界钳制修不了「点名了参照物却站反」（同一事故：卷帘门在
z=-2.17，模型把角色摆到 z=2.6，钳到 z=1.95 后仍在房间另一头、朝向也反）。GLB 场景带空间
元数据时，拆分主调用与单镜补建共用的 3D 条款在「世界坐标空间元数据」小节之后追加
「场景参照物锚定」条款：角色站位以清单里某件物体为依据时，在该角色 `makeActor/moveActor`
的 options 里写 `near: '<物体名>'`。发布终检最前面按声明校验站位，离所点名的物体占地超过
2.5 米即吸附到物体旁（房间摆反时朝向镜像），之后才轮到取景复检与越界钳制；点名的物体
不在清单里只出告警。存量代码没有 `near`，不回溯，
要重新拆分才生效；模型是否照约定写 `near` 须经真实拆分验证，看发布日志
`参照物锚定：GLB 场景镜 N、角色调用 N、点名 near N`。机制与阈值取舍见
`docs/storyboard/scene_3d_world_binding.md` §2.3。

### 13.2 故事板提交

保留：

```http
POST /api/storyboard/{storyboard_id}/generate-from-script
```

同样返回 `202` 和任务 ID。相同故事板已有活跃任务时返回原任务，而不是重复生成。

`enable_director_stage`（请求体，缺省 false）：「生成 3D 导演台」开关，透传进拆分任务
`request_config`，仅效果模式（quality）消费——关闭时拆分不产出每镜 `three_scene_code`
（故事板 3D 预览 / 工作流导演台的数据源），速度/均衡模式天然无此产物。归一化与引擎
行为见 `docs/storyboard/spatial_3d_preview_design.md` §2.4。生成接口同时把
`directorStageGenerated` 写入故事板 `config_json`，供前端隐藏分镜「3D」预览入口。

### 13.3 通用任务接口

```http
GET  /api/script-split/tasks/{task_id}
GET  /api/script-split/tasks/{task_id}/result
GET  /api/script-split/active-task?source_type={type}&source_id={id}&source_node_key={key}
POST /api/script-split/tasks/{task_id}/resume
POST /api/script-split/tasks/{task_id}/cancel
```

活跃任务查询使用独立静态路径，避免与 `/tasks/{task_id}` 的动态路由匹配顺序冲突。

通用任务接口的身份唯一可信来源是 `Authorization: Bearer <auth_token>`（Agent 使用
交换后的短期 token，浏览器使用登录 token）。`X-User-Id` 头仅作一致性参考：
携带时必须与 token 属主一致，不一致返回 `401 user_mismatch`；token 缺失/无效
返回 `401`，**不再回退 X-User-Id 自报头**（"伪主人"漏洞修复；全站由
`x_user_id_consistency_middleware` 统一收口，见 docs/backend/auth_unification.md）。
身份解析后仍必须校验任务所有权。

`resume` 不统一回到 `queued`：发布检查点恢复 `publishing`，分段计划检查点恢复 `generating`，无计划任务恢复 `queued`。`waiting_auth` 在刷新 token 后也遵循同一规则，避免已有计划的任务重新进入 `planning` 后空转。

故事板进度弹框中的“重试”会先回到拆分配置页。用户再次确认生成时，后端仍按 `active_key` 幂等提交：如果配置未变化且命中 `paused/waiting_auth` 任务，则刷新当前请求的 token，并复用上述检查点规则自动恢复原任务；如果命中的是正在执行的任务，则只返回原任务而不重置状态；如果配置发生变化，则 `active_key` 不同，正常创建新任务。这样既允许修改拆分配置，也不会让未修改配置的旧任务永久停留在 `paused`。

状态响应保持轻量：

```json
{
  "task_id": 123,
  "status": "generating",
  "phase": "segment_generation",
  "progress": 46,
  "completed_segments": 4,
  "total_segments": 9,
  "current_segment": 5,
  "message": "正在拆分第 5/9 段",
  "poll_after_ms": 3000
}
```

最终大 JSON 只通过 `/result` 获取，避免每次轮询重复传输完整结果。

### 13.4 协作式取消

`cancel` 接口只设置 `cancel_requested=1`，不尝试强杀正在执行同步 HTTP 请求的线程。调度步骤在以下位置检查取消标记：

- 领取任务后、调用模型前。
- 模型调用返回后、解析和保存结果前。
- 合并前和故事板发布前。

如果取消发生在单次 LLM 调用中，状态返回 `cancelling`；最迟在该调用正常返回或 transport timeout 后生效。当前响应会被丢弃，不写入已完成段，也不会启动下一段。若取消发生时任务未持有租约，worker 会在下一个 tick 领取 `cancelling` 并直接转为 `cancelled`，不能将其当作未知状态跳过。进入 `cancelled` 后清空 `active_key` 并释放 `worker_id/lease_until`。

## 14. 视频工作流剧本节点适配

`web/js/script_node.js` 中“拆分幕”和“拆分幕 + 宫格生图”目前各自包含一次完整 `/api/parse-script` 调用。实施时抽取独立文件：

```text
web/js/script_split_task.js
```

负责提交、轮询、恢复、继续、获取结果和幂等物化节点。`video_workflow.html` 只增加独立脚本引用，避免继续增加 HTML 内联逻辑。

剧本节点持久化：

```json
{
  "splitTask": {
    "taskId": 123,
    "mode": "split_and_generate_grid",
    "status": "generating",
    "progress": 46,
    "completedSegments": 4,
    "totalSegments": 9,
    "resultApplied": false,
    "postActionStarted": false
  }
}
```

任务创建成功后立即 `safeAutoSave()`。`createScriptNodeWithData()` 恢复节点时：

- 未完成任务自动恢复轮询。
- `paused` 显示“继续拆分”。
- 已完成但未应用结果时获取 `/result`。
- 已应用结果时不重复创建节点。

最终创建的幕和分镜节点记录 `scriptSplitTaskId`、`sourceSegmentId` 和稳定的 `sourceGroupKey`。如果节点物化中途刷新，重新执行时只创建缺失节点，不生成重复节点。

“拆分幕 + 宫格生图”必须等拆分结果全部应用后才启动宫格任务，并通过 `postActionStarted` 防止刷新后重复提交。

**刷新恢复路径完整重放宫格流程（2026-10-14 修复）**：宫格模式拆分期间刷新页面，恢复轮询的
`onComplete` 此前只能降级调用 `applyParsedData(autoGenerateFrames: false)`——只物化幕节点、
不生成分镜，却立即置 `splitTaskResultApplied = true`，导致之后永远跳过恢复，画布上
“只有幕、没有分镜”。现在 `runGridFlow` 定义在剧本节点创建作用域并暴露为 `node.runGridFlow`
（`web/js/script_node.js`），恢复路径优先完整重放宫格流程（创建幕 → 生成分镜 → 收集参考图 →
宫格确认弹窗），与活动会话行为一致；仅旧节点未暴露该方法时才退回“仅物化幕”降级。
无论活动会话还是恢复路径，宫格流程抛错时都回滚 `splitTaskPostActionStarted` 且不置
`splitTaskResultApplied`，下次刷新自动重试。

**幕节点恢复保真（2026-10-14 修复）**：`workflow.js` 的 `createShotGroupNodeWithData`
重建幕节点时必须透传 `scriptNodeId` / `scriptContent`（分镜帧恢复已有
`node.data = {...node.data, ...nodeData.data}` 合并保真，幕节点此前没有）。
缺失时 `createShotGroupNode` 的 `opts.scriptNodeId || ''` 会把关联抹成空串，
刷新+保存后幕与剧本节点失联：`hasExistingShotGroup` 等幂等判断失效，
再次拆分/宫格流程会复制出整套重复幕（实测 36 幕画布刷新后重跑复制出 36 个新幕）。

### 14.1 paused 态按钮：继续拆分 / 放弃并重新拆分（2026-09-16 实现）

任务进入 `paused / waiting_auth` 时（典型根因：LLM 欠费熔断，见
`docs/backend/llm_arrears_breaker_and_input_cache.md`）：

- 两个拆分按钮文案动态改为「继续拆分」「继续拆分 + 宫格生图」。点击后原样重提请求，
  后端 `create_or_get_active` 按 active_key 幂等命中原任务并从持久化检查点自动恢复
  （`_resume_task_from_checkpoint`），已完成分段不重跑、不重复计费。
- 对应状态行追加「放弃并重新拆分」小按钮：确认后调用 `/tasks/{id}/cancel` 并轮询至
  终态（active_key 唯一索引在 `update_status` 终态分支置 NULL 后才释放），随后重新
  触发原按钮完整流程，创建全新任务重新计费。页面刷新恢复路径（workflow.js）同享该入口。

辅助函数收敛在 `web/js/script_split_task.js`：`applyPausedSplitButtonUI` /
`attachResplitButton` / `removeResplitButton` / `cancelAndWaitTerminal` / `tt`。
文案键：`script_split_continue_btn`、`script_split_grid_continue_btn`、`script_resplit_*`
（`web/i18n/locales/{zh-CN,en}/video_workflow.json`）。

## 15. 故事板入口适配

故事板任务完成前不创建任何 `storyboard_scene`。前端轮询真实状态，不再使用固定 5 秒推进的模拟进度。

完整状态流程：

```text
planning -> generating -> merging -> validating -> publishing -> completed
```

发布阶段：

1. 再次检查故事板是否已有分镜。
2. 执行场景资产化。
3. 构造 `scenes_payload`。
4. 幂等创建分镜和对白。
5. 标记发布成功。
6. 再启动配音、子场景宫格等非关键后处理。

页面刷新后，故事板页面通过通用 active 查询接口按 storyboard ID 查找活跃任务并恢复轮询。视频工作流节点同时持久化 `task_id`；工作流重新加载时优先按该 ID 恢复，ID 丢失时再按 `source_type + source_id + source_node_key` 查找。只有发布完成后才重新加载故事板并触发自动补全首帧。

为保证发布中断后的幂等性，首版必须修改 `storyboard_scene`，不能只作为后续建议：

```text
script_split_task_id  BIGINT UNSIGNED NULL
source_shot_key       VARCHAR(128) NULL
UNIQUE KEY uk_storyboard_scene_split_source(script_split_task_id, source_shot_key)
```

`StoryboardModel.create_scenes()` 当前已经在一个数据库事务中创建 scenes 和 dialogues；实施时扩展其入参和 INSERT 字段，保证每个最终 shot 都写入稳定 `source_shot_key`。如果事务已经提交但任务状态尚未更新，发布重试先按 `script_split_task_id` 回查：

- 已存在数量及 source key 与最终结果完全一致：直接把任务推进为已发布。
- 存在用户手工分镜、其他任务分镜或集合不完整：停止发布并返回明确冲突，不静默追加重复镜头。

对应字段、唯一索引、model 属性和文件末尾 SQL 必须与任务表迁移同步更新。

### 15.1 `split-from-script` agent 命令收敛到同一 worker

`POST /api/storyboard/agent/commands/split-from-script`（`services/storyboard_agent_cli_service.py` `split_from_script`）原为同步路径，会在线程池中阻塞约 7 分钟跑完完整 LLM 拆分才返回，占用 asyncio 默认 ThreadPoolExecutor 拖垮共享线程池吞吐。现已与 `POST /api/storyboard/{id}/generate-from-script` 收敛到同一异步基础设施：

- 保留前置快速校验（storyboard 存在、已有分镜报 `scenes_exist`、`script_id` 解析、剧本内容非空）同步返回。
- 构造 `request_config`（`source=storyboard`、`storyboard_id`、模型三元组等）后调用 `api.script_split.create_split_task`（`SOURCE_TYPE_STORYBOARD`），`asyncio.run` 安全（service 已在 `to_thread` 子线程，无活动事件循环）。
- 立即返回 `{success, task_id, status_url, status:"queued"}`；LLM 解析、资产化、`create_scenes`、子场景九宫格全部由 worker 的 `step_publish` 推进（见 §15 发布阶段）。
- 调用方轮询 `GET /api/script-split/tasks/{task_id}` 直到终态，再用 `list-scenes` 查询结果。

模型解析同步修正：`config_json.selectedScriptSplitLlmModel` 在前端可能存成 dict（`{model,model_id,vendor_id}`）而非字符串。`_resolve_split_model_context` 统一解包为 `(model, model_id, vendor_id)` 三元组（逻辑与 `storyboard_first_frame_grid_service._llm_model_context` 对齐），避免旧实现 `str(dict)` 把 dict repr 当模型名拼进 Gemini URL 触发 404。异步路径另有 `api.script_split._normalize_request_config` 兜底 dict→str，但同步直调仍需此解包保证 DB 精确路由（`vendor_id`）生效。

## 16. 进度计算

进度使用真实阶段和分段数量计算：

- 语义分段规划：0%～10%。
- 逐段拆分：10%～85%。
- 合并与全局校验：85%～95%。
- 故事板发布或视频工作流结果准备：95%～100%。

逐段拆分进度根据 `completed_segment_count / total_segment_count` 计算，不使用定时器伪造。

前端按 `poll_after_ms` 轮询。建议正常状态约 3 秒；连续网络错误时指数退避，但恢复页面可立即查询一次。

故事板拆分弹框在四阶段卡片上方显示总体进度仪表：进度条和百分比直接使用状态响应的 `progress`，当前阶段文案使用 `message`。首次提交与页面刷新恢复共用 `applyGenerateProgressStatus(statusData)` 写入 UI 状态，并由现有 `pollScriptSplitTask()` 的 `onUpdate` 驱动刷新；不创建第二个定时器，也不模拟进度。前端将异常进度限制在 `0～100`，进度条提供 `role="progressbar"` 和完整 ARIA 数值。

## 17. 超时与鉴权

异步任务解决的是浏览器和网关的总请求超时。Worker 内部的每一次模型调用仍必须有明确超时，防止单段永久占用租约。

相关常量统一放入 `config/constant.py`，包括：

```text
SCRIPT_SPLIT_PLAN_MAX_RETRIES
SCRIPT_SPLIT_PLAN_CHECKPOINT_CONFIG_KEY
SCRIPT_SPLIT_SEGMENT_MAX_RETRIES
SCRIPT_SPLIT_SEGMENT_ATTEMPT_HARD_LIMIT
SCRIPT_SPLIT_SEGMENT_MAX_OUTPUT_TOKENS
SCRIPT_SPLIT_LLM_TIMEOUT_SECONDS
SCRIPT_SPLIT_LLM_CALL_TIMEOUT_SECONDS
SCRIPT_SPLIT_WORKER_STEP_TIMEOUT_SECONDS
SCRIPT_SPLIT_DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
SCRIPT_SPLIT_SEGMENT_STORE_QC_RESERVE_SECONDS
SCRIPT_SPLIT_WORKER_STEP_BUDGET_MARGIN_SECONDS
SCRIPT_SPLIT_TASK_LEASE_SECONDS
SCRIPT_SPLIT_SCHEDULER_INTERVAL_SECONDS
SCRIPT_SPLIT_DEFAULT_POLL_MS
SCRIPT_SPLIT_HISTORY_TAIL_SHOTS
```

单步统一预算的层级约束（2026-12-04，测试保证）：`DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS`（描述校对两次尝试共享的总预算）与 `SPACE_REVIEW_TIMEOUT_SECONDS`（3D 回看上限）各自加上 `SEGMENT_STORE_QC_RESERVE_SECONDS`（落库/QC 预留）与 `WORKER_STEP_BUDGET_MARGIN_SECONDS`（安全余量）都必须小于 `WORKER_STEP_TIMEOUT_SECONDS`，确保「回看补丁落库 → 描述校对 → 校验/QC → 写检查点」在 1080s 看门狗（2026-12-20 由 540s 翻倍）到点前完成。`ACTOR_FILL_TIMEOUT_SECONDS`（角色定向补写上限，2026-12-10）与 `ACTOR_FILL_MAX_OUTPUT_TOKENS` 遵循同一层级约束，helper `_actor_fill_timeout_seconds` 与回看同款收口（剩余预算不足时跳过付费补写，fail-open 保留第一稿并落 done）。

回看 done 检查点的跨失败存活（2026-12-09 修复）：`ScriptSplitSegmentModel.save_failure` 的 `validation_errors` 是整体替换写入，但会合并保留旧行里的 `space_review_done` 阶段标记——回看完成后若角色硬校验/场景结构/QC 失败走 save_failure，标记不再被新错误列表冲掉，恢复时凭它跳过回看直接续跑，不二次付费（`pending` 标记不保留，由 `should_schedule_space_review` 重新判定）。2026-12-10 起同一机制扩展到 `space_actor_fill_done`（方法更名为 `_preserve_stage_done_markers`）。同批配套：`llm/openai_base_client.py` 代理直连重试重建 client 后重新应用 `request_max_retries`（此前 SDK 默认 2 次隐式重试静默恢复，回看单步预算被击穿为 3×timeout）。

回看 done 恢复分支必须传持久化 QC 轮次（2026-12-11 修复，任务 345 事故）：`step_generate_segment` 的 done / pending 两个恢复分支调用 `_store_parsed_segment` 时，`qc_rounds` 曾写死为 `0`。由于 2026-12-09 的 done 标记保留机制使这两个分支**每个 tick 都会再次命中**，落库的 `_qc_round` 永远是 `0 + 1 = 1`：既到不了 `qc_max_rounds`（强制接纳），也到不了 `SEGMENT_MAX_RETRIES`（`_call_failure_count` 恒为 0，因为失败发生在校验而非 LLM 调用）。段因此永远保持 `failed`，被 `claim_next_task` 每个 tick 重新领取，每轮都重跑付费的描述校对与 QC。线上表现：任务 345 单段重试 8397 次、消耗 2992 算力，直到余额扣成负数被欠费熔断拦截才停止扣费，而循环本身仍在空转。现两处均改为传持久化的 `qc_rounds`，与正常生成路径同口径。

单段全生命周期尝试次数硬上界（2026-12-11 纵深防御）：`SEGMENT_ATTEMPT_HARD_LIMIT = 30` 配合 `ERROR_SEGMENT_ATTEMPT_LIMIT = "segment_attempt_limit"`。`attempt_count` 由 `save_failure` 每次落库 +1 且 resume 不归零，是唯一单调递增、能观测「段被无限重新领取」的计数器；正常单周期上界约 14（`SEGMENT_MAX_RETRIES` 3 + `qc_max_rounds` ≤5 + `CHARACTER_PROMPT_VALIDATION_MAX_RETRIES` 3 + `STALE_SEGMENT_MAX_RECOVERIES` 3），30 约为其 2 倍余量。守卫 `_guard_segment_attempt_limit` 位于 `step_generate_segment` 取得 `seg` 之后、任何付费 LLM 调用之前，触顶即抛 `TaskPaused`，保证任何内部计数器失灵时最多再付 30 次调用的代价。该错误码已加入 `RESUME_BLOCKED_ERROR_CODES`：attempt_count 在 resume 时不归零，盲目 resume 只会继续累加并再次触顶，需 `force:true` 排查该段反复失败的根因。回归测试见 `tests/services/test_script_split_engine.py`（`test_space_review_done_branch_preserves_qc_round_counter` 等 4 条）。

`SEGMENT_MAX_SOURCE_CHARS=1500` 是不可绕过的输入硬上限，而不是主要分段算法。`TARGET_SHOTS` 和 `MAX_OUTPUT_TOKENS` 仍是给规划模型的输出软预算；后端只对模型返回的超限范围继续切细，并优先选择自然边界。

当前统一 LLM Response 没有对外保存 `finish_reason`，Gemini 客户端只在内部日志识别 `MAX_TOKENS`。实施时应在 `BaseLLMClient.Response/Choice` 中统一暴露 `finish_reason`，并让 Gemini、OpenAI 兼容客户端和 Ollama 驱动填充该字段，供 engine 精确识别截断原因。

各 provider 原始取值不一致，必须在基类层归一化，否则 engine 判断截断时要分别处理多种字符串：

- OpenAI / Ollama / OpenAI 兼容供应商：`stop`、`length`、`tool_calls`、`content_filter`。
- Gemini：`STOP`、`MAX_TOKENS`、`SAFETY` 等（驼峰 key `finishReason`，值全大写）。

统一约定：

- 字段名沿用 `finish_reason`（与 OpenAI 生态一致），取值统一为小写下划线风格。
- Gemini 驱动在 `_convert_gemini_response` 已读取 `finishReason` 的位置做映射：`MAX_TOKENS → length`、`STOP → stop`，其余按小写规则降级。
- 在 `BaseLLMClient.Choice` 上提供只读属性 `is_truncated`，返回 `finish_reason == "length"`，engine 只依赖该布尔值判断“是否因输出上限被截断”，不直接比较字符串。
- 现有 5 个 OpenAI 兼容子类（Aliyun / Volcengine / Claude / ZJT / DeepSeek）不 override `call_api` 的响应处理，基类读取 `choice.finish_reason` 后自动透传，无需逐个子类改动。

改动集中在 `base_llm_client.py`（`Choice`/`_create_response`）、`openai_base_client.py`（响应解析处）、`ollama_client.py`（响应解析处）、`gemini_client.py`（`_convert_gemini_response` 内映射并传入）约 4 个文件、15 行级改动，向后兼容，不影响现有 `response.choices[0].message.content` 调用方。

为处理 lint R5：

1. `server.py:/api/parse-script` 和 `api/storyboard.py:generate-from-script` 改为创建任务后，不再直接 `await parse_script_to_shots()`。
2. scheduler 中每个异步步骤使用 `asyncio.wait_for()` 包裹，外层超时必须大于底层 LLM HTTP transport timeout。
3. `parse_script_to_shots()` 内部的 `asyncio.to_thread(llm_client.call_api, ...)` 同样增加 `wait_for`；底层 `call_api` 增加可选 request timeout，确保外层取消前同步请求会先结束。
4. worker 步骤用 `try/finally` 释放租约、记录状态和清理本步骤资源，避免超时后遗留 processing 状态。

持久化任务需要用户 token 记录模型用量。token 不得出现在日志、任务状态或错误响应中。token 失效时进入 `waiting_auth`，前端使用当前登录 token 调用恢复接口后继续。

## 18. 代码组织建议

```text
llm/script_parser.py
    保留现有拆分提示词、LLM 调用、解析和后处理主逻辑

llm/script_segment_planner.py
    只负责模型语义分段计划及计划协议解析

services/script_split_engine.py
    两阶段编排、上下文构建、分段合并、局部重试

services/script_split_task_service.py
    任务创建、查询、恢复、取消和权限校验

task/script_split_task.py
    单次 scheduler tick 的任务领取与单步骤推进

task/scheduler.py
    注册 process_script_split_tasks IntervalTrigger

model/script_split_task.py
model/script_split_segment.py

web/js/script_split_task.js
    视频工作流剧本节点任务客户端

web/js/storyboard/api.js
    增加拆分任务状态、结果、继续和取消接口

web/js/storyboard/polling.js
    复用现有轮询基础设施，增加 pollScriptSplitTask

web/js/storyboard/state.js
    保存故事板拆分任务的当前状态
```

> **商业实现细节不在本文**：只服务商业 3D 空间的模块清单（效果模式空间契约编译、物化器、空间修复与提示词资产等）不在本文代码组织清单内。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「只服务商业 3D 空间的模块清单」。

`parse_script_to_shots()` 保持兼容门面。普通内部调用仍可得到最终字典；两个 Web 入口改用持久化任务服务，避免 HTTP 长时间等待。

需要特别注意 `/api/parse-script` 实际定义在仓库根目录的 `server.py`，不是 `api/` 包；实施时在 `server.py` 中把原同步等待逻辑替换为任务创建。故事板侧不新增一套平行 polling 文件，而是在已有 `web/js/storyboard/polling.js` 上扩展，沿用其 4 秒轮询、失败退避和 timer 去重模式；任务恢复状态可参考 `auto_missing_images_state.js` 的 sessionStorage 与 409 接管实现。

## 19. 实施顺序

1. 先为现有 `script_parser.py` 补回归测试，再提取可复用的提示词构建、严格 JSON 解析、当前协议校验和统一后处理入口。
2. 新增任务表、分段表、故事板发布幂等字段、Alembic 迁移及 model SQL。
3. 以纯函数实现模型语义分段计划解析、覆盖校验、全局 ID 注册表和空间引用完整性校验，并用内存数据完成单元测试。
4. 实现分段上下文、现有 `qc_feedback` 局部重试及最终合并。
5. 在 `task/scheduler.py` 注册单步骤任务消费者，实现 `worker_id/lease_until` 领取和崩溃恢复。
6. 实现任务查询、结果、恢复、取消 API，并把 `server.py:/api/parse-script` 改为异步提交。
7. 适配视频工作流两个拆分按钮、节点幂等物化及工作流重载。
8. 改造故事板生成接口，在现有 `polling.js` 上接入真实进度和刷新恢复。
9. 将现有质检循环改为按来源分段局部修复，完成故事板幂等发布。
10. 运行完整自动化测试、`scripts/lint_blocking_calls.py` 并同步相关功能文档。

## 20. 测试方案

### 20.1 单元测试

- 锚点化保持原文内容和顺序。
- 模型计划覆盖所有 block，无遗漏、重复或乱序。
- 非法计划只重试规划阶段。
- 规划模型给出过大段后，后端在持久化前按自然边界收紧到 1500 字以内；阶段二不再重建计划。
- 单段 JSON 未转义引号时只重试该段。
- 单段响应中途截断时只重试该段。
- `strict_json=False` 补全成功后仍执行全部后处理，不再提前返回。
- 现有 `validate_parsed_script()` 正确校验 `shot_groups[].shots[]`。
- 新实体使用预留全局 ID，重复实体错误分配新 ID 时当前段被拒绝。
- 合并后镜号、组号、总时长正确。
- 连续性上下文只包含受控历史摘要。
- 各 provider `finish_reason` 经基类归一化后 `Choice.is_truncated` 正确识别截断：OpenAI `"length"`、Gemini `"MAX_TOKENS"` 映射后、Ollama `"length"` 均判为截断；`"stop"` 不判为截断。
- 角色定向补写（2026-12-10，`tests/services/test_script_split_actor_presence.py` + `test_script_split_engine.py`）：提示词提到但链上没有的角色被检出（含跨段、`moveActor` 隐式创建不误报、模型已判不在场不重复报）；模型判在场才插入 `makeActor`，越界/过近/名单外一律拒收；补写占用独立 tick 并落 `space_actor_fill_done`，失败 fail-open 保留第一稿、下一 tick 照常回看；`save_failure` 保留该标记。
- 角色定向补写的候选配对（2026-12-11，同上文件）：同一角色在两个场景段各缺一次时，两条候选按（名字, 锚点镜）各自补到自己的锚点镜；老格式回复（不带 `anchor_shot_ref`）遇到同名多条不猜；模型漏答或锚点镜写错的候选留 `three_actor_fill_failed` 诊断并进 `unhandled`，不静默丢弃。

> **商业实现细节不在本文**：只测商业空间实现的用例（空间物化、空间引用校验与空间回看相关用例）不在本文测试清单内。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「只测商业空间实现的测试用例」。

### 20.2 任务测试

- 重复提交返回同一活跃任务。
- 同配置重复提交命中 `paused/waiting_auth` 时按检查点自动恢复，命中执行中任务时不重置状态。
- 并发提交由 `active_key` 唯一索引保证只产生一条任务。
- 每段成功后立即保存检查点。
- APScheduler 每个 tick 只推进一个有限步骤，`max_instances=1/coalesce=True` 不发生重叠。
- 调度器中断后通过 `worker_id/lease_until` 从第一个未完成段恢复。
- 达到重试上限且没有任何可解析候选时进入 `paused`；已有候选时标记 `_forced_accept=true` 并继续。
- 同一生成 tick 最多调用一次 LLM；QC 失败候选在下一 tick 作为修复上下文恢复（阶段一规划重试同样跨 tick 检查点恢复，见 §6.4）。
- 单次调用超时先于 worker watchdog；watchdog 触发后任务进入可继续的 `paused`。
- 执行中取消先进入 `cancelling`，当前 LLM 调用结束后丢弃响应并进入 `cancelled`。
- 新 token 可以恢复 `waiting_auth` 任务。
- 用户不能查询其他用户的任务。

### 20.3 前端与接口测试

- `/api/parse-script` 快速返回 202，不等待 LLM。
- 故事板提交快速返回 202。
- 视频工作流刷新后恢复轮询。
- 节点物化中途刷新不会重复创建。
- 两个剧本节点按钮都使用同一任务客户端。
- 宫格生图只在拆分完成后启动一次。
- 故事板完成前不产生半成品分镜。
- 故事板页面刷新后恢复真实进度。
- 故事板拆分进行中：点遮罩**不得**关闭进度弹窗，也**不得**停止前端轮询（否则空故事板无法再进入进度）。
- 若进度弹窗因错误被关闭，空态提供「查看拆分进度」入口（`reopen-generate-progress`），可恢复弹窗并重挂轮询。
- 故事板发布事务已提交但任务状态未更新时，按 `script_split_task_id + source_shot_key` 恢复且不重复插入。

### 20.4 回归测试

使用 `script_parser_20260713_221538` 失败样例构造回归测试：模拟某一段出现未转义引号，后续再次模拟输出截断，验证系统只重试失败段，并最终合并出完整 64 镜结果。

运行 `scripts/lint_blocking_calls.py`，确认没有异步接口调用同步阻塞函数、无超时 `Future.result()` 或违规线程池包装。

## 21. 验收标准

1. 主要分段边界由模型根据语义决定；后端保证任何实际生成段不超过 1500 字。
2. 阶段二继续使用 `parse_script_to_shots()` 的现有核心能力。
3. 任一单段失败不会重新生成已通过段。
4. Web 提交接口快速返回任务 ID。
5. 浏览器刷新和服务重启后都能恢复。
6. 两个视频工作流按钮和故事板入口都完成异步适配。
7. 全部段完成并通过全局校验前，不创建任何最终节点或故事板分镜。
8. 最终 JSON 与当前下游结构兼容。
9. 相关常量、数据库迁移、模型 SQL、测试和文档全部同步。

## 22. 第一阶段分段规划诊断日志

剧本拆分进入 `script_parser.py` 逐段生成分镜 JSON 之前，会先由
`script_segment_planner.py` 把锚点化剧本规划为连续的语义小段。该阶段的每次初始规划、
校验失败重试和局部再分段，都会在 `logs/script_parser/` 下生成一组独立日志：

```text
script_segment_planner_task_{task_id}_{plan_kind}_{timestamp}_attempt_{attempt}_01_anchors.json
script_segment_planner_task_{task_id}_{plan_kind}_{timestamp}_attempt_{attempt}_02_prompt.txt
script_segment_planner_task_{task_id}_{plan_kind}_{timestamp}_attempt_{attempt}_03_raw_response.txt
script_segment_planner_task_{task_id}_{plan_kind}_{timestamp}_attempt_{attempt}_04_parsed_plan.json
script_segment_planner_task_{task_id}_{plan_kind}_{timestamp}_attempt_{attempt}_05_validation.json
```

- `plan_kind=initial` 表示首次完整语义分段及其校验重试。
- `attempt` 从 1 开始；初始规划校验失败后递增，局部再分段使用下一次
  `plan_revision` 作为尝试序号。
- `_01` 保存本次实际送入模型的 anchors；局部再分段只包含目标 block。
- `_02` 保存最终完整 user prompt，包括上一轮校验反馈或局部再分段说明。
- `_03` 保存模型原始正文；模型调用失败或超时时为空文件。
- `_04` 仅在响应成功解析为 JSON 后存在，内容尚未经过业务覆盖校验。
- `_05` 保存 `validate_segment_plan()` 的通过状态、错误列表、结束原因和分段摘要。

所有目录创建和文件写入都通过 `asyncio.to_thread()` 离开事件循环执行。日志写入失败
只记录 warning，不改变任务原有结果；日志不记录 `auth_token`、API Key 或请求头，也不
参与断点恢复。开关 `ScriptSplitConstants.PLANNER_DIAGNOSTIC_LOGGING_ENABLED` 默认关闭（减少磁盘占用），
排查分段规划问题时改为 `True`；日志目录由 `ScriptSplitConstants.PLANNER_DIAGNOSTIC_LOG_DIR` 配置。

## 23. 段级 QC 诊断日志

开启 `enable_qc` 后，每一段、每一轮 QC 都在 `logs/script_parser/` 生成一组同前缀日志：

```text
script_split_qc_task_{task_id}_segment_{segment_index}_{segment_id}_{timestamp}_round_{round}_01_system_prompt.txt
script_split_qc_task_{task_id}_segment_{segment_index}_{segment_id}_{timestamp}_round_{round}_02_input.json
script_split_qc_task_{task_id}_segment_{segment_index}_{segment_id}_{timestamp}_round_{round}_03_report.json
```

- `_01_system_prompt.txt` 记录实际执行模式。当前 `script_split_qc_agent` 使用确定性规则、没有调用 LLM，因此该文件明确标记 `execution_mode=rule_only` 和“未调用 LLM”，不会伪造一份未发送的 system prompt。
- `_02_input.json` 保存本轮实际检查的段落原文、完整 `parsed_data`、任务级 `known_characters`、语言和时长参数，以及 task/segment/round 关联信息。
- `_03_report.json` 保存完整 `QcReport`，包括 `passed`、统计数据以及每条 issue 的 `severity/shot_ref/field/evidence`。
- 如果规则执行本身抛出异常，则以同前缀写入 `_03_error.json`，随后保持原异常处理流程。

QC 日志开关为 `ScriptSplitQcConstants.DIAGNOSTIC_LOGGING_ENABLED`，目录为 `ScriptSplitQcConstants.DIAGNOSTIC_LOG_DIR`，默认关闭并指向 `logs/script_parser`（排查 QC 时改为 `True`）。文件写入统一通过 `asyncio.to_thread()` 离开事件循环；失败只记录 warning，不改变 QC 结论。日志输入由明确字段组装，不写入 `auth_token`、API Key 或请求头。

第二阶段 `script_parser` 的详细诊断（system/user prompt、原始响应、解析 JSON 等）由
`ScriptParserConstants.DIAGNOSTIC_LOGGING_ENABLED` 控制，默认关闭；目录为
`ScriptParserConstants.DIAGNOSTIC_LOG_DIR`。模块内仍保留别名 `ENABLE_SCRIPT_PARSER_LOGGING` 供测试 monkeypatch。

> **商业实现细节不在本文**：效果模式的 3D 代码对账日志（`three_scene_code` 缺失诊断的现场快照）与竖屏同框硬约束（按画幅现算的同框数值与注入条款）属商业实现。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「§8 3D 代码对账日志与竖屏同框硬约束（社区 §23）」。

## 24. 效果模式：空间契约前置与并发拆分

> **商业实现细节不在本文**：效果模式（quality）的空间契约前置、并发分段的空间连续性约束与并发合并的 ID 收敛算法（商业专属路径）。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「效果模式：空间契约前置与并发拆分」。

## 25. 多 worker 分片扩展（id MOD N = index）

### 25.1 背景与动机

单进程模式下，`process_script_split_tasks` 注册到 APScheduler 的 `max_instances=1` job。quality 模式的单次 tick 内会通过 `asyncio.gather` 并发生成多个段并做多轮质检重试，单次执行可能耗时数分钟，远超 5 秒 tick 间隔，导致大量 misfire（job 被 "maximum number of running instances reached" 跳过），队列被单个慢任务长时间独占。

为横向扩展消费能力，引入「id 分片 + 独立 worker 进程」机制：N 个 worker 进程并行消费，每个只领取 `id MOD N = index` 的任务。

### 25.2 分片原理

`ScriptSplitConstants` 新增两个类属性：

- `WORKER_TOTAL`：总分片数，默认 `0`（不分片，兼容旧行为）
- `WORKER_INDEX`：本进程分片下标，默认 `0`

`claim_next_task`（`model/script_split_task.py`）在 `WORKER_TOTAL > 0` 时，于 SELECT 的 WHERE 追加 `AND id MOD %s = %s`，参数为 `(WORKER_TOTAL, WORKER_INDEX)`。与既有 `FOR UPDATE` + `worker_id` + `lease_until` 租约机制叠加，从源头缩小每个 worker 的扫描范围，并保证同一行不会被两个事务同时领走。

### 25.3 进程模型

```
start.bat / linux_start_prod.sh
  └─ run_prod.py（管理器，注册 SIGTERM/SIGINT/SIGHUP cleanup）
       ├─ run_scheduler.py        （核心：主调度器，worker_total>0 时跳过 script split job）
       ├─ uvicorn / gunicorn      （核心：Web 服务）
       └─ run_script_split_worker.py 0 N  ┐
         run_script_split_worker.py 1 N  ├ worker_total=N 时拉起 N 个
         ...                              │
         run_script_split_worker.py N-1 N┘
```

- worker 由 `run_prod.py`/`run_dev.py` 统一拉起并纳入 `cleanup`，与核心进程（scheduler/web）同生共死。**重启服务时 worker 随核心进程一起 terminate，不会残留孤儿进程、不会重复新建进程。**
- worker 放在独立 `worker_processes[]` 列表，与核心进程的 `processes[]` 分离：单个 worker 崩溃只记录告警日志，**不触发共存亡**，不影响 Web/scheduler 运行。
- `linux_start_prod.sh` 仅调用 `run_prod.py`，无需单独适配。

### 25.4 配置（三层优先级）

`script_split.worker_total` 按以下优先级读取（`run_prod.py` 启动时一次性读取，改后需重启生效）：

1. **数据库 `system_config` 表**（最高，可后台热更新，`get_dynamic_config_value` 读取）
2. **user yaml**（`config_prod.yml`，被 gitignore，本地私有）
3. **base yaml**（`config_prod.base.yaml`，进 git，默认值兜底）

各文件默认值：

| 文件 | 默认值 | 说明 |
|------|--------|------|
| `config_prod.base.yaml` | `script_split.worker_total: 0` | 生产 base，进 git |
| `config_dev.base.yml` | `script_split.worker_total: 0` | **新建**，dev 环境补齐 base 兜底（原先 dev 无 base 文件） |
| `config/default_configs.py` | 注册为可热更新配置项 | 声明该 key 可在后台 DB 修改 |

> `worker_total=0` 完全回退单进程旧行为（主调度器内跑原版不分片 job），**向后兼容**。

#### 25.4.1 ⚠️ 修改后必须重启服务生效（不支持运行期热更新进程数）

虽然 `worker_total` 注册在 DB `system_config` 表里、可后台编辑，但**它只在服务启动时被读取一次**，运行期不会重读。三处读取点都不在循环内：

| 读取点 | 文件 | 时机 | 作用 |
|--------|------|------|------|
| 拉起 worker 的循环 | `run_prod.py` / `run_dev.py` 的 `main()` | 管理进程启动 | 决定 `Popen` 几个 worker（`range(worker_total)`） |
| worker 分片注入 | `run_script_split_worker.py` 的 `main()` | worker 进程启动 | 写入进程内存的 `WORKER_TOTAL/INDEX`，决定 claim 哪些 id |
| 主调度器开关 | `task/scheduler.py` 的 `init_scheduler` | scheduler 启动 | 决定是否注册 script split job |

因此：**后台改了 `worker_total` 后，必须重启服务（start.bat / linux_start_prod.sh）才会按新值拉起 worker。** 运行中的 worker 进程数不会自动增减。

为什么这样设计是安全的：进程数属于「部署拓扑」而非「运行参数」，进程的创建/销毁必须由管理进程（`run_prod.py`）统一编排（纳入 cleanup、文件锁、监控隔离），无法由某个 worker 自行分裂或退出。后台编辑该值只是修改了「下次启动时生效的配置」，不会破坏当前运行的进程。

**好消息**：即使 DB 改了不重启，已运行的 worker 也不会让任务卡死。每个 worker 启动时把 `total` 和 `index` 一起注入了进程内存，二者自洽——`index ∈ {0..total-1}` 恰好覆盖所有整数取模结果，任意 `id MOD total` 必落在某个 worker 的分片里。所以已运行的 worker 仍会消费掉全部任务，只是进程数仍停留在旧值。

### 25.5 worker 进程入口（`scripts/running/run_script_split_worker.py`）

- 接收命令行参数 `<index> <total>`，校验 `0 <= index < total`
- **不调用 `init_scheduler`**，绕开全局 `scheduler.lock`；用 per-index 文件锁 `<root>/script_split_worker_<index>.lock` 防止同 index 重复启动（复用 `msvcrt`/`fcntl` + 残留死锁检测，强制 kill 后 OS 锁自动释放）
- 启动时注入 `ScriptSplitConstants.WORKER_TOTAL/WORKER_INDEX`
- **商业能力进程初始化**（非社区版）：独立 worker 不 import `server`、不跑 FastAPI lifespan，须在 tick 循环前调用 enterprise 的后台 bootstrap（与主调度器一致）；未初始化时 quality 等商业策略 fail-closed。实现见 `run_script_split_worker.py` / `run_scheduler.py`；细节仅在 enterprise 私有文档维护
- **商业许可证周期续租**（非社区版，2026-09-20 事故补丁）：worker 不启动 APScheduler，2026-09-15 事故修复的 `commercial_license_rebootstrap` 定时 job 只覆盖 scheduler 进程；worker 进程内 `LicenseStateStore` 在启动 bootstrap 拿到的 24h 租约到期后无人续租，`require_commercial_license` 持续抛「商业授权租约已经过期」——段生成后处理（空间修复）与 quality 策略实例化全部失败，线上表现为「段 N 达到重试上限 3」连续暂停。修复：主循环每 tick 调 `_maybe_rebootstrap_license()`，复用 `task/license_rebootstrap_task` 门面（`license_rebootstrap.enabled` 动态开关、Web 进程判重、异常自吞、Sentry 告警限频均由门面/Provider 内置），按 `license_rebootstrap.interval_seconds`（数据库 system_config 优先 + YAML 兜底，默认 `LICENSE_REBOOTSTRAP_INTERVAL_SECONDS`=6h）节流，社区版直接跳过；dev2 环境在 `config_dev.yml` 配 300s 便于观察验证
- 主循环：`while True: asyncio.run(process_script_split_tasks()); sleep(SCHEDULER_INTERVAL_SECONDS)`，复用既有单步推进 + 看门狗 + 租约逻辑，单次异常捕获防拖垮进程
- 日志写入 `logs/app.YYYY-MM-DD.log`（import `utils.logger_config` 自动配置）

### 25.6 故障恢复与边界

| 场景 | 行为 |
|------|------|
| worker 进程崩溃 | 最后一次续租后等待 `TASK_LEASE_SECONDS` 租约过期；重启 worker claim 后自动把遗留 `generating` 段回收到 `failed`，保留检查点后重试 |
| worker 被 SIGKILL | OS 级文件锁自动释放；残留锁文件下次启动被无害截断覆盖 |
| 同 index 重复启动 | per-index 文件锁拒绝第二个进程（退出码 3） |
| 进程数变更（N=2→3） | 改配置后重启全部 worker；分片变更期间少数跨片任务靠租约回收兜底 |
| DB 未就绪读配置 | `get_dynamic_config_value` 安全回退到 YAML |
| 许可证租约到期（非社区版） | 主循环 tick 节流巡检自动续租（见 25.5）；授权服务器不可达时续租失败仅告警不拖垮循环，租约到期内商业策略 fail-closed，恢复后下一巡检窗口自愈 |

### 25.7 不依赖关系（已确认）

worker 进程与以下系统解耦，多开不会冲突：

- **不依赖 FastAPI app**：`process_script_split_tasks` 无参，认证/配置全从 DB task 行读取
- **不经 `SyncTaskExecutor` 进程池**：script split 的 LLM 调用走 `asyncio.to_thread`，不与视觉任务的 `ProcessPoolExecutor` 共享
- **不与主调度器竞争**：`worker_total>0` 时主调度器通过开关跳过 script split job

## 26. 效果模式分镜质检失败根因与提示词加固

> **商业实现细节不在本文**：效果模式分镜质检失败根因（空间契约错误分布）与提示词加固条款（空间契约由参考提升为硬约束）。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「效果模式分镜质检失败根因与提示词加固」。

### 26.1 背景：质检错误高度集中

已迁入 enterprise（见企业包文档「效果模式分镜质检失败根因与提示词加固」）。

### 26.2 根因：空间契约"生成时不约束，出错后才告知"

已迁入 enterprise（见企业包文档「效果模式分镜质检失败根因与提示词加固」）。

### 26.3 修复：把空间契约从"参考"提升为"硬约束"（仅改提示词渲染）

已迁入 enterprise（见企业包文档「效果模式分镜质检失败根因与提示词加固」）。

### 26.4 边界与限制

已迁入 enterprise（见企业包文档「效果模式分镜质检失败根因与提示词加固」）。

## 27. 效果模式 v3：增量空间状态（取代 26.3 的新任务路径）

> **商业实现细节不在本文**：效果模式 v3 的增量空间状态（空间意图的确定性物化、增量空间状态契约与段间 handoff 规则）。已迁入企业包文档
> `enterprise/doc/script_split_spatial_materialize.md` 的「效果模式 v3：增量空间状态」。

## 28. 角色完整名称与图片/视频提示词硬契约

### 28.1 问题与不变量

模型可能把数据库角色 `奶昔_Milkshake` 缩写成 `奶昔`，并写入图片或视频提示词。普通 QC 可关闭且有耗尽强制接纳语义，不能承担此类数据完整性约束。

系统新增如下不可绕过的不变量：数据库角色按 `character_db_id` 锁定完整名称；镜头中的角色引用必须使用精确的 `【【canonical_name】】`；每个在场角色必须同时覆盖图片提示词组合与视频提示词组合。任何违反都不得把 segment 标记为完成，也不得进入分镜落库。

### 28.2 创建期不可变快照

`api/script_split.py::create_split_task` 删除客户端传入的内部字段后，通过 `asyncio.to_thread` 分页读取 world 的全部角色，构建 `_character_contract` 并随任务保存。幂等键在注入快照前计算，因此数据库角色在任务运行期间变更不会造成同一活跃任务漂移；客户端伪造快照也不会影响幂等键或校验真值。

`llm/script_parser.py` 使用任务快照生成角色上下文，不再同步查询固定前 50 个角色。场景和道具的同步模型查询也通过 `asyncio.to_thread` 执行，避免阻塞 Web 事件循环。

### 28.3 校验器与编排

`services/script_split_character_contract.py` 提供无数据库、无 LLM 的确定性校验器，输出带 `_hard_gate=true`、`_hard_gate_type=character_prompt` 的结构化错误。契约按以下顺序取真值：

1. 数据库快照中的 `character_db_id -> canonical_name`；
2. 跨段已接受角色注册表中的稳定 ID 与名称；
3. 不与数据库受控短别名冲突的任务内新角色名称。

当前不自动创建角色资产：模型返回 `character_db_id=null` 且名称未命中受控短别名时，只作为任务内新角色继续处理。普通文本和单层括号不参与数据库角色契约匹配；只有 `【【名称】】` 是可校验的角色引用。若后续开放自动创建角色，需要扩展相似名称冲突规则，防止已有角色被错误拆成新角色。

校验分别执行于 segment 候选生成后、merge 全局重排后和 publish 落库前。segment 有独立的 3 轮修复预算（`ScriptSplitConstants.CHARACTER_PROMPT_VALIDATION_MAX_RETRIES`），与普通 QC 轮数和网络调用重试预算分离。预算耗尽后用 `character_prompt_contract_invalid` 暂停；merge/publish 发现遗漏时会重开来源段，publish 还会清空最终结果，保证恢复后重新经历合并。

`ScriptSplitConstants.CHARACTER_CONTRACT_STRICT_MODE` 控制校验严格性。默认 `False`（放行模式）：校验器复用同一套检查逻辑，但所有不匹配项（名称不一致、简称、未登记名称、缺标记等）仅逐条记录 warning 日志并返回空错误列表，segment/merge/publish 三个阶段均不再因此阻塞或暂停——LLM 使用纯中文简称（如"莫德里奇"对应库中"卢卡莫德里奇"）时拆分可正常完成。置为 `True` 恢复上述严格全等硬门禁行为。

`llm/script_split_qc_agent.py` 的角色名称索引让数据库已知角色覆盖模型返回的同 ID 角色，避免短名称在普通 QC 层反向覆盖完整名称。普通 QC 的 `_forced_accept` 只接纳非角色硬门禁问题。

### 28.4 可观测性与兼容性

暂停状态接口只在 `character_prompt_contract_invalid` 时附带当前段的精简 `validation_errors`，字段包括错误码、镜头、提示词字段、实际名称和期望名称；前端优先显示具体错误消息。

新任务始终保存完整角色快照。存量检查点没有快照时，仅依据任务已接受角色注册表继续校验，不在 worker 中读取当前角色库，以免历史任务因为库内容已删除或改名而引入不可重现的真值。

## 29. 角色形象变化变体（发布不等待终态，落库后回填）

拆分开启 `enable_character_variant`（默认开）时，LLM 在 `shot.character_appearance_changes` 输出角色形象"变化点"（换装/变身等持续造型改变，仅数据库角色）；merge 末尾由 `sanitize_and_propagate_appearance_changes` 清洗并向前传播持续状态到 `shot._effective_appearance_changes`。发布阶段在幂等恢复检查与场景冲突检查之后、结构硬门禁之前，按 `(character_db_id, label)` 去重建计划并复用 item_type=7 角色变体图生图管线自动生成新形象参考图：发布**不等待**变体图终态——第一次推进只提交尚未提交的变体并保存 `final_result.metadata.character_variant_plan` 检查点；场景资产化之后、构造 scenes_payload 之前再推进一轮，已完成的变体写入各分镜 `prompt_json.reference_selections`，仍未终态的记入 `prompt_json.pending_reference_selections` 待回填标记，随后照常落库、配音入队、完成任务。宫格任务 item_type=7 终态时由 `grid_image_task` 回填：成功写 `{url, label}` 并删该 pending（有人工选择不覆盖）；FAILED/TIMEOUT/CANCELLED/DOWNLOAD_FAILED 只删 pending。单变体失败/超时/缺主图一律降级用主参考图，不阻塞拆分。详见 `docs/storyboard/script_split_character_variant.md`。


### 工作流剧本拆分的模型计费

`POST /api/parse-script` 从登录凭据确定任务属主。模型名称、模型 ID 与供应商 ID 在任务创建前按已启用的模型及计费配置解析，显式组合不匹配或缺少计费配置时返回 HTTP 400。未指定模型时，服务端解析默认模型对应的注册记录。持久化任务使用解析出的模型名称和计费 ID，历史复合模型 ID 仍可解析为注册记录。

## 30. 拆分提示词侧第二批字段退役（2026-12-22，develop_f1396c）

第一批（`presentation` / `presentation_reason` / `focus_character_ids` / 环位四字段 / `schema_version` / `view_direction`）见 `docs/storyboard/spatial_3d_preview_design.md` §22.4。本批按同一判据（生产代码是否真读）退役**中低风险**字段，只改提示词侧（SKILL 正文 + 用户提示词模板 + JSON 示例 + 商业精简示例），**读侧代码全部保留**以兼容历史数据。

| 字段 | 退役依据 |
|---|---|
| `metadata` 的 7 个子字段（`created_at`/`default_shot_duration`/`total_shots`/`total_characters`/`total_locations`/`genre`/`style`） | 零读取；计数由 `script_split_registry.renumber_global` 与 `script_parser` 重算或自建。**`metadata` 容器必须保留**（服务端往里写 `total_duration_control`、变体计划、`total_shots`） |
| `script_title` / `total_duration` | 发布侧无消费；分段路径由规划阶段剧名回填、按 shots 求和 |
| `locations[].background_music` / `level` | 零读取（`level` 只被重置为 0） |
| `props[].description` / `category` | 无道具落库服务，零读取 |
| `spatial_world.space_units[].owner_type` | 零读取（guard 只用 `owner_id`） |
| shot 级 `time_of_day` / `weather` | 拆分发布路径不写 `prompt_json`（只有智能插入写，且不共用本示例） |
| shot 级 `environment_sound` / `background_music` | 无下游拼接（下游只用 `locations[]` 级）；QC 语言校验对空值跳过 |
| `dialogue[].character_name` | `api/storyboard.py` 有 `character_id`→`name_map` 兜底，再兜底「旁白」 |
| `spatial_layout.location_path`（整块） | 仅 registry 引用校验，字段缺失即跳过（fail-open） |
| `containers[].props_db_id` / `position_in_location` | 零读取 |
| `continuity.unchanged_slots` / `notes` | 服务端自写、只写不读 / 仅透传 |
| `changed_positions[].from_slot` / `to_slot` / `change_type` / `reason` | 零读取；**必须保留 `character_id` 与 `from_container_id`/`to_container_id`**，否则 `storyboard_spatial/continuity.py` 会把所有角色判为「未变化」，真实换座被静默抹平 |

**本批暂缓**（高风险，需先处理）：shot 级 `audio_notes`（商业示例注入锚点，删字段会使 `spatial_prompt` / `three_scene_code` 示例注入失配，触发 QC `EMPTY_SPATIAL_PROMPT`）、`slots[].physical_position` / `position_basis`（企业包效果模式 v3 的规划提示、handoff、物化器与规范空间状态在用）。

条款同步：`no_bg_music` 由「background_music 置空」改为「不在任何字段生成背景音乐/配乐内容」；时间相关条款去掉 `time_of_day`（时间只写画面与氛围描述）；九列分镜表映射与输出语言清单去掉已退役的声音字段；`changed_positions` 条款只保留角色与容器 id。回归用例：`tests/llm/test_script_parser_spatial_layout_prompt.py::test_script_parser_prompt_drops_retired_low_risk_fields`。
