# 剧本拆分 · 总分镜时长控制

> 测试移交文档：[script_split_total_duration_control_test_plan.md](./script_split_total_duration_control_test_plan.md)
> （分层测试步骤、验收标准、存量失败基线；其中旧口径公式已被本文档取代）

## 背景

剧本拆分（storyboard「从剧本生成分镜」与 video_workflow 剧本节点「拆分幕」）的时长约束曾只有
`max_group_duration`（每个分镜组内镜头时长总和上限）。其后加入的「总分镜时长」控制最初以
**整篇剧本非空白字符数 ÷ 朗读速率** 作为基准：描写文字（场景、动作、神态）也被算成朗读时间，
基准时长严重虚高（实测某任务基准 231 秒，而实际台词仅约 74 秒），拆分结果总时长超出预期。

现改为**台词锚定**：时长预估的文本来源是「阶段一规划 LLM 顺手提炼的台词」（LLM 抽文本准、
数数字不准 → 抽取交给 LLM，数字数与换算全部是后端确定性代码）；启发式行过滤降级为纯兜底。
若剧本头部自带预计总时长标注（如「第1集：《贱婢》（30秒）」「时长：30秒」「预计1分钟」），
则**标注时长优先于一切估算口径**：标注本身就是成片总时长，目标 = 倍率 × 标注秒数，
不再除以对白占比。

### 事故记录：quality 模式 declared 口径丢失（2026-09）

生产事故（storyboard 596）：剧本自述「片长：约3分钟」，实际拆出 531.985 秒（8.9 分钟）。
两层同时失守——① enterprise quality 模式的 `prompt_override` 自定义提示词在
`plan_segments` 只被注入排除指引、漏注入标注总时长提炼指引，规划从不输出
`declared_duration_seconds`；② 正则兜底 `_DECLARED_DURATION_KEYWORD_RE` 不支持
数字前的「约」字。declared 口径彻底丢失后回退台词锚定口径，目标被放大到
台词总时长 ÷ 0.6。修复：`compose_planning_prompt` 对 prompt_override 统一注入
两段共享指引；三处正则（Python + 两处 JS）支持「约/大约/大概/近」前缀与
「左右/上下」后缀。注意：剧本自述时长本身虚标（3 分钟标注配 1842 字口播，
物理下限约 6 分钟）时，declared 生效后仍会因台词朗读下限超出目标并上报
`dialogue_floor_exceeded_seconds`，源头治理需剧本生成侧按片长约束口播字数。

### 后续事故与修复：合并路径 floor 上报假达标 + 生成端预算（2026-09-19）

乌灵胶囊科普验证（storyboard 14）：declared 修复后拆分落库 198.8s（口径
declared、目标 180s，表面达标），但 34 条台词 TTS 真实朗读 393.8s，配音回填
后成片 6 分 34 秒。两处跟进：

1. **合并路径 floor 上报假达标**：兜底合并循环把 total 压进容差
   （`total <= cap`）后，旧实现直接跳过 floor 检查——台词物理下限 346.3s
   未上报。修复：`total <= cap` 且 `dialogue_floor_sum > total`（卡片秒数
   盖不住台词）时上报
   `dialogue_floor_exceeded_seconds = max(0, dialogue_floor_sum - total)`；
   台词下限只是略超 `target`、但已被 `total` 覆盖且 `total` 在容差内，视为
   真达标、不写该字段。`total > cap` 的旧语义（报 `total - cap`）不变。
   注意 `_merge_shot_into` 对 dialogue 按 JSON 去重，完全相同文本的镜头
   合并后不重复累计。
2. **生成端源头治理落地**：story-writer 按目标片长 × 朗读速率约束台词字数，
   速率常量收敛到 `ScriptDurationRateConstants`（`config/constant.py`），
   共享函数在 `utils/script_duration.py`，详见
   [story_writer_duration_budget.md](./story_writer_duration_budget.md)。

## 概念与公式

| 概念 | 定义 |
|------|------|
| 标注总时长 | 剧本自述的成片预计总时长（「（30秒）」「时长：30秒」「预计1分钟」「片长：约3分钟」「总时长45秒左右」等标注，支持数字前「约/大约/大概/近」与单位后「左右/上下」近似修饰），由阶段一规划提炼为 plan 顶层 `declared_duration_seconds`；**最高优先级口径，本身就是成片总时长，不除以对白占比** |
| 段台词时长 | 阶段一规划输出的该段 `dialogue_text` 非空白字符数 ÷ 混合朗读速率 |
| 混合朗读速率 | CJK 4.5 字/秒、拉丁 11 字符/秒，按 CJK 字符占比线性混合（`_script_duration_rate_per_second`） |
| 对白占比 | 台词占成片总时长的经验比例（`TOTAL_DURATION_DIALOGUE_SHARE = 0.6`，可配） |
| 段级预算 | 无标注时：倍率 × 段台词字数 ÷ 混合速率 ÷ 对白占比；有标注时：倍率 × 标注秒数 × 段内容量占比。注入该段拆分 prompt 预算块 |
| 目标总时长 | 有标注时：倍率 × 标注秒数；无标注时：倍率 × 全部镜头台词总时长 ÷ 对白占比（`enforce_total_duration_limit` 锚点） |
| 逐镜锚定 | 有对白镜头 duration = max(台词朗读秒数, 2s)；无对白镜头保留 LLM 预估 |

常量全部位于 `config/constant.py` `ScriptSplitConstants`：
`SCRIPT_DURATION_CJK_CHARS_PER_SECOND`、`SCRIPT_DURATION_LATIN_CHARS_PER_SECOND`、
`SCRIPT_DURATION_MIN_SECONDS`（估算下限 10s）、`SCRIPT_DURATION_DIALOGUE_SHOT_MIN_SECONDS`
（有对白镜头时长下限 2s）、`TOTAL_DURATION_DIALOGUE_SHARE`（对白占比 0.6）、
`SCRIPT_DURATION_DECLARED_MIN/MAX_SECONDS`（标注时长 sanity 区间 5s~3h，超出视为误识别）、
`TOTAL_DURATION_MULTIPLIER_MIN/MAX`（0.5~10）、`TOTAL_DURATION_TOLERANCE`（容差 0.15）、
`TOTAL_DURATION_SHOT_MIN_SECONDS`（无对白镜头压缩下限 1.5s）、
`TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS`（放大单镜头上限 10s）、
`TOTAL_DURATION_EXPAND_MAX_ITERATIONS`、`TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS`（段预算下限 3s）、
`TOTAL_DURATION_MERGE_MAX_ITERATIONS`。
其中朗读速率与对白占比的数值已收敛到同文件 `ScriptDurationRateConstants`
（生成端 story-writer 预算共用，见 `utils/script_duration.py` 与
[story_writer_duration_budget.md](./story_writer_duration_budget.md)），
`ScriptSplitConstants` 保留旧名引用。

## 时长来源与四级回退

```
① 剧本自述标注总时长：阶段一规划模型从标题/头部元信息提炼为 plan 顶层
   declared_duration_seconds（秒；无标注输出 null。prompt 指引见
   llm/script_segment_planner.py build_declared_duration_instruction，
   正文/台词里的时间描述不算；标注常位于被 excluded_block_ids 排除的
   元信息块中，仍需提炼。speed 内置提示词与 enterprise quality 等
   prompt_override 自定义提示词均由 compose_planning_prompt 统一注入
   该指引与排除指引）。plan 字段缺失/超 sanity 区间时，回退
   extract_script_declared_duration_seconds 正则兜底（供无 plan 标注时
   与前端 hint 对齐；支持「约/大约/大概/近」前缀与「左右/上下」后缀，
   如「片长：约3分钟」）
   ↓ 无标注
② 阶段一规划 segments[].dialogue_text（该段全部台词/旁白逐字原文拼接，
   不含角色名/语气标注/画面描写；无台词段输出空字符串。
   随 segment_plan_json 持久化，validate_segment_plan 对该额外字段天然容忍，
   enterprise quality 的 compile_quality_plan 以 deepcopy(raw) 起步故额外字段存活）
   ↓ 字段缺失（企业版自定义 prompt_override 未输出该字段时）
③ 启发式行过滤 estimate_script_dialogue_seconds（llm/script_parser.py）：
   逐行跳过空行、[ / 【 / # / 场景编号 开头行、整行括号包裹行、
   「时间/地点/人物/场景/幕/场/章节/备注/BGM/音效 + 冒号」头部行；
   「角色：台词」行只数第一个冒号后的正文；无冒号非括号行只数成对引号
   （“”、"…"、「」、『』）内的文字，该行无引号则整行计入；
   以动作标记（△/▲/※/＊/*）开头的行按画面描写处理——行内成对引号台词与
   首个冒号后的正文（内心独白等）照常计入，其余不计入
   ↓ 整篇零匹配
④ 旧口径 estimate_script_duration_seconds（整篇非空白字符 ÷ 混合速率）
```

动作标记行规则由 `ScriptDurationRateConstants.STAGE_DIRECTION_MARKERS`
（config/constant.py）收敛，改动必须同步 `web/js/storyboard/render.js` 与
`web/js/script_node.js` 两处前端副本。

`segments[].dialogue_text` 的摘录指引由 `build_dialogue_text_instruction()`
（llm/script_segment_planner.py）收敛，与排除指引、标注总时长指引同理：
默认 speed 提示词内嵌、`prompt_override`（enterprise quality 等）路径由
`compose_planning_prompt` 统一注入，**文案只此一份，避免双处漂移**。
历史缺口：2026-12-19 之前 `prompt_override` 路径只注入排除与标注总时长两段
指引，enterprise quality 规划（`enterprise/services/script_split_quality/planner.py`）
从不输出 `dialogue_text` → `_segment_plan_dialogue_chars` 返回 None → 预算整条
退化为第 ③ 级代码启发式判断。已补齐第三段注入。

> **2026-12-19 故事板 178 事故**：该规则缺失时，14 行「△…」动作描写
> （374 字符，占启发式台词 739 字符的 51%）被整行计入台词，段预算虚高到
> **218.1 秒**——而落库阶段逐镜台词锚定算出的实际目标仅 **106.5 秒**。
> 提示词据此要求 36~72 个镜头，单段输出连续 3 次顶满 65536 token 被截断
> → JSON 解析失败 → 段达到重试上限 3 进入 paused。修复后同一段预算回落到
> 119.5 秒（建议 19~39 镜）。
>
> **后续（2026-12-20）**：同日故事板 180 / 任务 404 在预算口径已修复的情况下，
> quality + 3D 导演台 + thinking 组合仍连续 3 次顶满 65536（第 1 次思维链
> 15.4 万字符耗尽额度、正文 0 字符），确认 65536 是 deepseek-flash thinking
> 模式默认输出额度而非模型上限（模型上限 384K）。`SEGMENT_MAX_OUTPUT_TOKENS`
> 已提升到 131072 并同步翻倍超时链，见
> `docs/script/script_parser_incremental_split_design.md` §17。

段预算与总时长目标都遵守该回退链；段级另有一条规则：规划**明确输出空台词**的段
（`dialogue_chars=0`）直接走旧公式（该段靠画面/动作撑时长，不能用台词口径算出 0 预算）。

## 参数流转

```
前端 totalDurationMultiplier（0/1/2/3）
  ├─ storyboard：POST /api/storyboard/{id}/generate-from-script  body.total_duration_multiplier
  └─ video_workflow：POST /api/parse-script                      body.total_duration_multiplier
→ request_config["total_duration_multiplier"]（JSON 字段，无需迁移；0=不限制）
→ _normalize_request_config 归一化为 float 并夹紧（active_key 幂等不漂移）
→ engine 逐段下发预算 + 合并后逐镜锚定与归一化
```

## 三层执行（按顺序）

### 1. 段级预算注入 prompt（引导 LLM）

`services/script_split_engine.py::step_generate_segment` 在倍率 > 0 时先取标注总时长
（`_plan_declared_duration_seconds`：plan 的 `declared_duration_seconds`，缺失/无效时
`extract_script_declared_duration_seconds` 正则兜底）：

- **有标注**：各段预算按内容量占比分摊（`compute_segment_declared_budget_seconds`：
  倍率 × 标注秒数 × 段内容量 ÷ 全段内容量合计；段内容量 =
  `compute_segment_content_seconds`，即现有段预算口径的未 × 倍率值），
  保证各段预算之和 ≈ 倍率 × 标注秒数；
- **无标注**：`_segment_plan_dialogue_chars` 从阶段一规划取该段 `dialogue_text`
  的非空白字符数（缺失走启发式、空台词段走旧公式；段被 `SEGMENT_MAX_SOURCE_CHARS`
  切成多个 part 时按 part 原文字符占比分摊基段台词字数），再调
  `compute_segment_duration_budget_seconds(script, segment, multiplier, dialogue_chars=...)`。

两种口径的预算都传给 `parse_script_to_shots(duration_budget=...)`。user prompt **末尾**注入
「本段总时长预算·硬性约束」块：预算值（注明按本段台词量估算、台词必须逐字完整呈现）、
±15% 目标区间、镜头数**上限**（`预算 ÷ (shot_cap × 0.8)`，只给上限不给区间下限），
以及**达成方式引导**：达成总时长优先靠让单个镜头承载更长的连续表演，而不是拆出更多镜头
（单镜头目标 6~`shot_cap` 秒、不得超过 `shot_cap`；`shot_cap` 默认取后处理放大上限
`TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS` 10s，multi_reference 模式取 `ref_max`）。
禁止为凑总时长拆分反应镜头/细节特写/氛围空镜等无信息量镜头；时长不足 4 秒的镜头
优先并入相邻镜头；拉长镜头必须靠真实动作与表演展开，禁止注水凑时长。
镜头组时长上限（`max_group_duration`）同时生效。

> **2026-12-24 反碎镜改动**：原「建议拆分约 预算÷6 ~ 预算÷3 个镜头、增加总时长靠拆出
> 更多镜头、单镜保持 3~8 秒」已整体反转。预算不变时镜头数与平均单镜时长成反比，
> 目标是拉长单镜，因此镜头数必然减少（120s 预算由建议 20~40 个改为上限 15 个）。
>
> 同批改动还覆盖 **system prompt 主源** `script_writer_core/skills/script-parser/SKILL.md`：
> 第 2 条（预算达成方式）与第 2.1 条（分镜密度）。「预算达成方式」与「分镜密度」各有两份
> 同文案（SKILL.md 一份 + user prompt 一份），改动时必须同步，否则 system prompt 与
> user prompt 会给出相反指令（历史上 multi_reference `replace` 静默失效即同类问题）。
> 注意 SKILL.md 支持用户在「技能配置」中自定义覆盖，自定义用户不会自动获得新规则。

### 2. 合并阶段：逐镜台词锚定 + 确定性归一化（硬兜底，双向）

`step_merge` 中、倍率 > 0 时，先无条件执行
`apply_dialogue_matched_shot_durations(merged)`：有对白镜头
`duration = round(max(台词朗读秒数, 2s), 1)`，无对白镜头保留 LLM 预估；
再按 `compute_total_duration_target_seconds` 的四级口径（标注 declared →
结构化对白 shots → 启发式 heuristic → 旧口径 full_text）计算目标并调
`enforce_total_duration_limit(parsed, target_seconds, max_shot_seconds)`，
位于 `reorganize_shot_groups` **之前**、`renumber_global` 之前：

1. 总时长在 `target × (1±15%)` 区间内 → 不干预；
2. 超上限 → 所有镜头 duration 等比压缩，单镜头下限 = max(1.5s, 该镜头台词朗读秒数)
   （台词必须念完）；压缩后仍超限 → 迭代把全局最短镜头并入同组相邻镜头
   （`_merge_shot_into`：视频侧文本与 dialogue 追加合并、首帧保留在前镜头、
   duration 取 max），直到达标或无可合并镜头；因台词下限压不到目标、或合并后
   卡片 `total` 仍盖不住台词下限时接受超出，报告
   `dialogue_floor_exceeded_seconds`（对比对象是当前 `total`，不是 `target`）；
3. 低于下限 → 所有镜头 duration 等比放大；单镜头超过 `max_shot_seconds`
   （= `TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS` 10s，与 prompt 的单镜上限 `shot_cap`
   **对齐**：prompt 引导 LLM 直接输出接近 10s 的长镜头，后处理放大不得突破同一上限）
   时截断，保证随后 `reorganize_shot_groups` 能按组上限重新拆组；镜头数不足、全顶上限
   仍低于下限时接受差额，报告 `shortfall_seconds`（后处理不会凭空增加镜头，镜头数量
   只能由 LLM 拆出，由第 1 层镜头数上限引导）。

归一化必须先于 reorganize：放大后组内总时长会超组上限，由 reorganize 拆组恢复；
压缩方向只减时长不会破坏组上限。兜底合并减少镜头数、拆组增加组数后均由
`renumber_global` 重排编号。配音完成后 `task/audio_task.py` 仍用真实 TTS 时长覆盖
scene.duration（本方案不涉及）。

### 3. 结果汇报

归一化报告写入 `final_result.metadata.total_duration_control`：
`{multiplier, estimated_script_seconds, declared_duration_seconds（仅 source=declared 时）,
dialogue_matched_shots, dialogue_seconds_total,
target_source(declared/shots/heuristic/full_text), target_seconds, total_before, total_after,
applied, direction(none/compress/expand), scaled, merged_shots, shot_max_capped,
shortfall_seconds, dialogue_floor_exceeded_seconds}`，并记录 engine info 日志。

## 前端界面

| 页面 | 位置 | 行为 |
|------|------|------|
| storyboard.html | 拆分弹窗「镜头组时长」下方「总分镜时长」下拉 | 打开弹窗时懒加载剧本正文（`fetchScriptContent`），按同规则展示估算 hint；选择随 `config_json` 持久化 |
| video_workflow.html | 剧本节点参数区「镜头组时长」下方同款下拉 + hint | 估算基于节点 textarea 内容实时更新；倍率存 `node.data.totalDurationMultiplier`，随工作流序列化，重载后由 `workflow.js createScriptNodeWithData` 恢复选中项 |

前端估算按口径优先级展示（与后端回退链一致）：

1. **标注口径**（`extractScriptDeclaredDurationSeconds` 命中剧本自述总时长）：
   「剧本标注时长约 X × N倍 → 目标总分镜时长约 X×N」（标注本身就是成片总时长，**不÷0.6**）；
2. **对白口径**（启发式提取到台词）：「剧本对白估算约 X × N倍 → 目标总分镜时长约 Y」，
   其中 Y = X × N ÷ 对白占比（前端 `DIALOGUE_SHARE_OF_TOTAL=0.6`，与后端常量同值）；
3. **整篇回退**（无标注且零台词匹配）：「剧本估算约 X」、Y = X × N（旧口径）。

标注提取的正则规则与后端 `extract_script_declared_duration_seconds` 保持一致
（关键词 时长/预计时长/总时长/成片时长/片长/预计 + N秒/N分钟/N s/N min、
括号包裹纯时长标注、数字前「约/大约/大概/近」与单位后「左右/上下」近似修饰、
取第一个有效匹配、sanity 区间 5s~3h）。
三处人工保持同步：`web/js/storyboard/render.js`、`web/js/script_node.js`、
`llm/script_parser.py`，修改规则或速率常量时需三处同改
（`tests/js/test_storyboard_script_split_static.js` 对两处 JS 的近似修饰
正则片段做静态防漂移断言）。

## 测试

- `tests/llm/test_script_split_total_duration.py`：整篇估算（中/英/空文本/空白忽略）、
  启发式行过滤（标记/括号/头部关键词剔除、冒号后正文、引号式台词、零匹配回退、
  △/▲/※/＊/* 动作标记行不计入台词及其 2026-12-19 故事板 178 事故回归）、
  标注时长提取（标题括号秒、关键词变体、分钟换算、正文时间描述不误判、sanity 区间、
  首个有效匹配）、总目标四级口径回退（declared 优先级高于 shots）、
  段预算（台词字数口径、空台词段回退旧公式、启发式兜底、标注口径按内容量分摊求和≈目标、
  下限与零倍率）、逐镜锚定（覆盖/保留/多角色求和/2s 下限）、
  归一化（容差内不干预/等比压缩/台词下限不穿透/超限差额上报/兜底合并保内容/
  单镜头组只压缩/零目标 no-op/等比放大/放大截断与差额汇报）、
  engine 段台词字数与标注时长查找（含 part 分摊、plan 缺失回退正则）、
  倍率归一化（engine + api）、标注时长近似修饰（约/大约/大概/近/左右/上下，
  含「片长：约3分钟」事故原文回归）。
- `tests/services/test_script_split_planner.py`：`compose_planning_prompt` 对
  prompt_override（enterprise quality 等）统一注入排除 + 标注总时长两段共享指引
  （回归：曾漏注入 declared 指引致 quality 模式 declared 口径丢失）、
  默认提示词保留、反馈拼接顺序。
- `tests/js/test_storyboard_script_split_static.js` §10：前后端接入点静态断言
  （含两处 JS 标注正则近似修饰片段防漂移）。
