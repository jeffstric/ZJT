# 剧本拆分质检

## 概述

在「从剧本生成分镜」时可开启 **拆分质检**：每个语义分段生成后，先执行实体/空间引用校验，再交给 `qc_agent` 执行现有规则质检；不通过时带着「上一轮结果 + 问题列表」只重拆当前段。最多 N 轮仍不通过时，普通 QC 可强制采用最后一轮已经成功解析的完整 JSON，继续后续拆分、合并和发布，避免单段质检永久阻塞任务。

角色完整名称与图片/视频提示词合法性属于独立的**角色提示词硬门禁**，不受拆分质检开关控制，也绝不允许强制接纳。详见“角色提示词硬门禁”。

默认 **关闭**。开启会 **大幅增加时间与算力**（最坏约 N 次拆分 + N 次质检）。

## 前端

拆分弹框：

- 勾选「开启拆分质检」+ 橙色提示  
- 「质检最大循环次数」1–5（默认 2），标题右侧显示“限时免费”标签；标签仅说明当前次数费用政策，不改变质检开关与循环逻辑。  

请求字段：

```json
{
  "enable_script_split_qc": true,
  "script_split_qc_max_rounds": 2
}
```

## 后端

- `api/storyboard.py`：接收并持久化质检开关和最大轮数  
- `services/script_split_engine.py`：逐段执行本地校验、`qc_agent` 和定向重试  
- `llm/script_split_qc_agent.py`：规则质检 + `QcReport`  
- `llm/script_parser.py`：`previous_parsed_result` / `qc_feedback` 注入 user prompt  
- `config/constant.py`：`ScriptSplitQcConstants`

### 质检重点

1. **语言**：对话 / 提示词是否与 `dialogue_language` / `prompt_language` 一致（中英启发式）  
2. **结构**：空首帧、多人却 digital_human、组时长超限、角色未进首帧描述等  

对白语言检查只读取 `dialogue[].text`，不会把 `opening_frame_description`、`description` 等中文画面提示误判为中文对白。中文与英语采用两级检查：较长对白逐句定位；低于单句长度阈值的短对白会在当前段内聚合后再次判断。这样在要求英语时，多条“你先走”“我不走”之类的短中文对白也会产生 `LANG_DIALOGUE_NOT_TARGET` error，并随现有 QC 反馈踢回当前段修正。要求中文时对多条短英语对白执行对称检查。没有对白的段不会触发该错误，少量专有名词或混合字符仍受比例阈值保护。

无对白镜头占比仍会写入 QC 报告的 `stats.empty_dialogue_ratio`，仅用于诊断和观测，不设通过阈值，也不会产生 `TOO_MANY_EMPTY_DIALOGUE_SHOTS` 错误。压抑氛围、默剧或纯视觉叙事可以包含任意比例的无对白镜头。

P0 以规则预检为主；LLM 语义质检可后续打开 `use_llm=True`。

### 开关语义

- `enable_qc=false`：跳过 `_validate_segment` 和 `qc_agent`，可解析结果直接保存为段检查点；网络、超时和 JSON 解析失败仍按基础容错规则重试。
- `enable_qc=true`：两套检查都执行且不短路，错误合并后一次性反馈给下一轮 LLM。
- `qc_max_rounds` 只限制已经获得可解析结果后的质检修正轮数，不吞掉网络调用重试预算。
- 两条任务创建入口（`server.py`、`api/storyboard.py`）在 `enable_qc=false` 时都会把 `qc_max_rounds` 强制置为 1，与请求里填写的值无关。效果模式的段仍会执行企业版策略的确定性校验（`validate_segment_result`，含 `three_code_missing`、`spatial_*` 等），其 error 在 `qc_max_rounds=1` 下**首次失败即达到上限并强制采用**，没有修正轮；修正轮数只在 `enable_qc=true` 时生效。（2026-11-24 故事板 18 分镜 6/7/8：这条路径放行了 3 条 `three_code_missing`，见下文「three_scene_code 缺失诊断」。）
- **例外·3D 代码链 error 保底 1 轮修正（2026-12-22）**：判定为 `requested`（见下文「判定同源」）且本轮错误含 3D 代码链审计 error（`_audit_segment_three_code_chain` 产出，带 `ThreeCodeGateConstants.CHAIN_ERROR_TAG` 标记，含 `three_code_missing` / `three_code_camera_missing` / `three_code_scene_build_missing` / `three_code_sequence_start_empty`）时，本段轮数上界抬到 `ThreeCodeGateConstants.CORRECTION_FLOOR_ROUNDS`（2）——`enable_qc=false` 下也保底给 **1 轮**带 `qc_feedback` 的重拆修正，第 2 轮仍不合规才强制采用，任务不会挂死。成本上界 = 每个违规段至多 1 次额外付费调用；用户显式配置的更高轮数不被压低。非代码链 error、判定非 `requested`（导演台关闭 / 商业资产缺失 / 许可证失效 / 异步 3D 接管）时零行为变化。实现见 `services/script_split_engine.py` 的 `_effective_qc_max_rounds`，落库路径与检查点恢复分支同口径（标记随 `validation_errors` 持久化）。回归断言见 `tests/services/test_script_split_three_code_chain_gate.py`。

### 质检重试日志

启用 `ScriptParserConstants.DIAGNOSTIC_LOGGING_ENABLED`（`config/constant.py`，默认关闭；模块内别名 `ENABLE_SCRIPT_PARSER_LOGGING`）后，发生质检重试时会在 `logs/script_parser` 额外生成：

- `script_parser_{timestamp}_03_qc_feedback.json`：原始结构化质检反馈；`QcReport` 会转换为字典，纯文本反馈保存到 `text` 字段。
- `script_parser_{timestamp}_03_qc_retry_prompt.txt`：实际注入用户提示词的质检重试块，包含格式化反馈和上一轮压缩 JSON。

原有 `script_parser_{timestamp}_02_user_prompt.txt` 继续保存最终完整用户提示词。文件统一使用 UTF-8，日志不写入 `auth_token`、请求头或其他认证信息；关闭解析日志或没有重试上下文时不会生成上述两个 `_03` 文件。

每次调用另存 `script_parser_{timestamp}_04_meta.json`（响应与推理内容长度、`finish_reason`、实际 `max_tokens`）和 `script_parser_{timestamp}_04b_reasoning.txt`（模型推理内容，有才生成）；解析总结 `_00_SUMMARY.txt` 的 Max Tokens 取实际调用值。`finish_reason=length` 表示输出被 `max_tokens` 截断，可据此区分「模型没写」与「写了但被截断」。

段级业务校验失败后，下一轮会携带最近一次可解析的当前段完整 JSON，不再使用 `{}` 丢失上一轮结果。重试输出必须包含 `characters`、`locations`、`props`、`spatial_world` 和 `shot_groups`。

### three_scene_code 缺失诊断

效果模式拆分要求 LLM 每镜输出 `three_scene_code`——它承载的是人物站位/走位、手持道具和 `setCamera`；场景布景在场景的权威 3D 布景世界里，不由拆分生成。2026-11-24 故事板 18 分镜 6/7/8：某段 LLM 整段未输出该字段，段校验报 `three_code_missing` 后仍被强制采用发布，而提示词正文、原始响应、推理过程都没有落盘，事后无法判定漏写诱因。事后用库内数据重建当时的提示词，实测到三个提示词侧因素——「必须严格按照」的 JSON 输出示例不含该字段、权威世界小节与上一镜代码各被重复注入两遍、段首镜要不要 `startScene` 的规则互相矛盾——已于同日修复（见 [3D 空间预览设计](spatial_3d_preview_design.md) §2.2）。为此在 `llm/script_parser.py` 加了两层日志，触发条件与 3D 条款注入同源（`services/storyboard_spatial/three_code_gate.py` 的 `three_code_gate` 三态判定，2026-12-22 起为唯一真源；仅 `requested` 产生摘要与快照）：

1. **形态摘要**（每次调用一条 INFO，前缀 `[split-three-diag]`，值为 JSON）：
   - `prompt`：system / user 提示词长度、3D 条款块长度、条款起点到 user prompt 结尾的距离、system prompt 与 JSON 输出示例是否提及 `three_scene_code`、是否带上一镜代码及其长度、注入的权威世界清单、是否有上游 handoff、尾部摘要镜数、场景参考图张数；
   - `response`：响应长度、推理内容长度、结束原因；
   - `shots` / `missing_shots`：逐镜代码字符数，以及缺代码的镜。
   - `three_code_gate`：判定三态（`requested` / `asset_missing` / `not_requested`，见下文「判定同源」）。
2. **缺代码现场快照**（仅当判定为 `requested` 且本段有镜缺代码时写）：一条 WARNING 指出缺代码的镜，并在 `logs/script_parser/three_code_missing/`（`ThreeCodeDiagConstants.SNAPSHOT_SUBDIR`，`config/three_scene_constants.py`）写入前缀为 `task{任务}_{段}_{时间戳}_` 的 `meta.json`、`system_prompt.txt`、`user_prompt.txt`（纯文字，不含 base64 图）、`response.txt`、`reasoning.txt`（有推理内容才生成）。

快照**不受** `DIAGNOSTIC_LOGGING_ENABLED` 门控——只在出错时写，量小；单文件超过 `SNAPSHOT_MAX_CHARS` 时截断并标注原长。日志与快照都不写入 `auth_token`；落盘在线程中执行，失败只记 WARNING，不影响解析结果。

诊断只记录、不改变放行行为：缺代码的段仍由段校验裁决（见「质检耗尽」）。

**缺码双保险**（2026-12-18 故事板 11 分镜 2：段内 LLM 响应里该镜整个缺失 `three_scene_code` 键，同段其余镜正常；当时链路只记诊断快照不补救 → 前端常驻缺码横幅、3D 预览回退布局示意图）。两层都 fail-open，且只在异步 3D 管线关闭时生效（`SPATIAL_PROMPT_ENABLED` 与 `SPATIAL_3D_ASYNC_ENABLED` 同时开启时由 `spatial_3d_task` 全量负责，不重复补）：

- **② 解析处定向补写**（`llm/script_parser.py` `_retry_missing_three_codes`）：解析收尾、上述诊断之前，对本段缺代码的镜追加一次定向生成调用。提示词带 3D 条款、上一镜代码（链式续接）与缺码镜的画面信息（`shot_id`、镜号、`location_id`、在场角色、视角/景别/机位、首帧画面、场景细节），只要求输出 `{"codes": [{"shot_id", "three_scene_code"}]}`；每镜代码须含 `setCamera` 才采纳并写回 `parsed_data`。补写成功 → 对账缺码为空，不再落快照；响应非法、代码不合格或调用异常只告警（`[split-three-retry]`），解析结果原样保留。触发条件与诊断同源（`_three_code_requested`）。
- **① 发布后自动补建**（`services/script_split_engine.py` `_backfill_missing_three_codes`，开关 `SpatialPromptConstants.SPATIAL_MISSING_CODE_BACKFILL_ENABLED`，默认开）：拆分发布收尾时 fire-and-forget 起后台任务，不阻塞完成路径。按 `sort_order` 扫全板（读库在线程中执行），全板都无代码的故事板（旧 JSON 存量、关闭 3D 导演台拆分）不算缺失；对缺代码的镜逐镜调 `supplement_scene_three_scene`（沿用任务的 `auth_token` / `user_id`），单镜失败只告警、其余继续；任何异常都不影响拆分 `completed`。只对故事板来源的任务运行。

**缺码根因修复（2026-12-22）**：2026-12-11 空间提示词改造把 JSON 示例的 `three_scene_code` 注入随拆分侧 3D 契约一起移除，但异步 3D 管线关闭时旧同步路径仍要求拆分 LLM 每镜直出该字段——线上 2026-12-17~19 共 8 起缺码现场（7 起整段全缺、1 起单镜缺），8/8 的 `json_example_mentions_three_code` 为 false、注入条款自称「3D 生成任务产物约定」并引用拆分根本不要求的 `spatial_prompt`。修复两处（`services/storyboard_spatial/split_prompts.py`）：

- 拆分侧改注入 `SPLIT_THREE_SCENE_CODE_REQUIREMENTS`（由 3D 生成任务真源派生的拆分口径；锚点缺失只告警不阻断）；
- JSON 输出示例恢复 `_inject_three_code_example` 注入。

回归断言见 `tests/services/test_split_prompts_three_code_clause.py`；自此诊断摘要的 `json_example_mentions_three_code` 应为 true。

**判定同源（2026-12-22）**：同一问题「本次是否要求 LLM 每镜输出 `three_scene_code`」此前散在 6 处各自回答——解析器 `_three_code_requested`（段上下文 + 许可证）、条款/示例注入分支（`SpatialPromptConstants` 常量）、编排层下发与合并剥离（`request_config`）、下游角色补写/道具 id 锁定/空间回看（只看段上下文）。任意两处漂移都不报错，只会表现为模型没写、诊断误报缺码、写完被合并阶段删掉。现收敛到 `services/storyboard_spatial/three_code_gate.py` 的 `three_code_gate()`（三态，常量见 `config/three_scene_constants.py` 的 `ThreeCodeGateConstants`）：

- `not_requested`：不要求（速度/均衡模式、导演台关闭、异步 3D 接管、社区版或许可证失效）——不注入条款与示例、不附场景参考图、不做缺码诊断、不做 3D 后处理；
- `asset_missing`：要求但必需商业资产缺失（`SPLIT_THREE_SCENE_CODE_REQUIREMENTS` / `inject_three_code_example` / `apply_three_code_desc_style_example`）——同样不注入，但只记一条 WARNING 明确「未要求」，**不落缺码快照**（此前与「模型自己漏写」在快照里完全一样，事后无法区分）；
- `requested`：要求且资产齐备——注入条款与示例、附场景参考图、缺码时落现场快照。

配套修复：

- 商业资产读取统一走 `three_code_gate.provider_asset`（取不到返回 `None`，解析器 `_spatial_prompt_asset` 归一成空串）；所有 `资产(...)` 调用点改用 `_call_spatial_asset`，资产缺失不再触发 `TypeError: 'str' object is not callable` 导致段解析 500；
- 「生成 3D 导演台」开关在 `_build_segment_context` 判定一次并固化到 `segment_plan_json.director_stage_enabled`（键常量 `ScriptSplitConstants.PLAN_KEY_DIRECTOR_STAGE`），合并阶段剥离与发布阶段分解/道具回收只读固化值，不再重判 `request_config`；老任务无该键时回退实时判定；
- 诊断摘要新增 `three_code_gate` 字段；回归断言见 `tests/services/test_three_code_gate.py`。

## 角色提示词硬门禁

> 默认放行：`ScriptSplitConstants.CHARACTER_CONTRACT_STRICT_MODE = False` 时，本节描述的所有校验不匹配项仅记录 warning 日志，不再阻塞或暂停拆分任务；置为 `True` 恢复严格硬门禁。

### 角色契约真值

创建拆分任务时，服务端按 `world_id` 分页读取**完整角色列表**，生成角色契约快照并持久化到任务内部配置 `_character_contract`。快照至少包含 `character_db_id` 与 `canonical_name`；例如数据库名称是 `奶昔_Milkshake`，后续只能使用该完整名称。

- 客户端传入的 `_character_contract` 会在计算幂等键前被删除，不能伪造或覆盖服务端真值。
- 解析器使用同一份任务快照提供角色上下文，避免任务执行期间角色改名导致各 segment 使用不同名称。
- 升级前的存量任务若没有快照，仅从任务已接受角色注册表构造兼容契约，不在 worker 中重新访问或改写角色库。

### 确定性校验规则

校验器不调用 LLM，也不依赖普通 QC。对于每个 segment：

1. `characters[].character_db_id` 存在时，`name` 必须与快照中的 `canonical_name` 完全一致（Unicode NFC 归一化后比较）。
2. 对 `中文名_EnglishName` 形式的库角色，`中文名` 被识别为受控短别名，不能作为新角色绕过校验。
3. 所有角色标记必须是闭合的 `【【完整角色名】】`；短名称、未知名称、空名称、首尾空格和未闭合标记均失败。
4. `characters_present` 中的每个角色必须同时出现在：
   - 图片提示词组合：`opening_frame_description + scene_detail`；
   - 视频提示词组合：`description + scene_detail + action`。

因此 `【【奶昔】】` 对应契约 `奶昔_Milkshake` 时会产生 `character_prompt_name_invalid`，并同时报告图片或视频组合缺少 `【【奶昔_Milkshake】】`。

当前版本的匹配边界如下：

- `character_db_id=null` 且名称未命中数据库角色受控短别名时，按任务内新角色处理；这里只允许拆分结果继续，不会自动向角色库新建记录。
- 只有完整双层标记 `【【名称】】` 参与角色契约匹配；普通文本或单层括号（如 `【奶昔】`）不视为已匹配的数据库角色引用。
- 上述边界是当前产品约定。未来若启用拆分过程自动创建角色，需要另行收紧新角色与数据库角色的相似名称判定。

### 三层拦截与恢复

| 阶段 | 行为 |
|------|------|
| segment 生成 | 把结构化错误反馈给当前段重生成，独立最多 3 轮；耗尽后暂停任务，错误码 `character_prompt_contract_invalid` |
| merge | 对合并、重排、全局编号后的最终提示词复检；失败时把错误映射回来源 segment、重开该段并暂停 |
| publish | 写入 `storyboard_scene` 前最后复检；失败时清空 `final_result_json`、重开来源 segment 并暂停，不允许任何非法提示词落库 |

暂停任务的状态接口会返回精简的 `validation_errors`，前端优先展示具体的 `error_message`。用户修复外部根因后可显式恢复任务；无论 `enable_script_split_qc` 是否开启，硬门禁都不能走 `_forced_accept`。

## 质检耗尽

达到 `qc_max_rounds` 后仍未通过普通 QC 时，当前段保存为 `completed`，采用最后一轮已经成功解析的完整 JSON。最后一轮普通质检问题继续保存在 `script_split_segment.validation_errors`，每项带 `_forced_accept=true`，日志同时记录任务 ID、段序号、轮数和问题 code，便于追踪“未通过 QC 但按上限规则采用”的结果。角色提示词硬门禁错误不适用本规则。

对于升级前已经因 `segment_qc_failed` 留下的耗尽检查点，只要其中存在完整的 `parsed_result_json`，调度器会直接强制接纳该候选，不再额外调用 LLM，也不会再次进入同一暂停状态。

强制接纳只适用于“已经获得合法候选，但普通业务质检仍未通过”。角色提示词硬门禁、模型超时、调用异常、认证失败、用户取消或没有合法 JSON 候选时，仍按各自的重试和暂停规则处理。

`three_code_missing` 属于会被强制采用的普通校验 error（判定为 `requested` 时先享 1 轮保底修正，见「开关语义」的例外条目；修正后仍缺才强制采用）：该镜落库后没有 `three_scene_code`，3D 预览退回旧版 `spatial_layout` 示意图（不叠加场景世界），生图也拿不到 3D 截图参考与构图指令。发生时解析层先做一次定向补写、仍缺则落现场快照，发布后再由兜底自动补建，见「three_scene_code 缺失诊断」；前端会在分镜卡与 3D 预览弹窗里把这类分镜明确标成「缺 3D 代码」，见 [3D 空间预览设计](spatial_3d_preview_design.md) §19。
