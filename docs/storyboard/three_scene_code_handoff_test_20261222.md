# three_scene_code 缺码修复 · 移交测试手册（develop_f1396c）

> 日期：2026-12-22。本手册说明**为什么不采用 `develop_f1369b`**，以及**如何测试 `develop_f1396c`**。
>
> 分支名勘误：沟通中提到的 `f1396b` / `f1396c`，远端实际只有 `develop_f1369b` / `develop_f1369c` / `develop_f1369d`；本次按要求新建的分支是 **`develop_f1396c`**。下文一律用远端真实分支名。

## 0. 分支对照

| 分支 | HEAD | 内容 | 处置 |
| --- | --- | --- | --- |
| `origin/develop_f1369b` | `b5eecf05` | 编辑器多材质修复 + 「缺码双保险」（解析处定向补写 + 发布后自动补建） | ❌ 不采用，见 §1 |
| `origin/develop_f1369c` | `31f53541` | 根因修复：拆分 JSON 示例恢复 `three_scene_code` 注入 + 拆分口径 3D 条款 | ✅ 已作为本次分支的基底 |
| `origin/develop_f1369d` | `e3b94780` | 编辑器多材质修复（从 `159306a5` 单独摘出，独立评审） | ✅ 单独合入 |
| `origin/develop_f1396c` | 本次 | 判定同源 + 代码链 error 保底 1 轮修正 + 两个 P1 | ✅ **本手册测试对象** |

## 1. 为什么 `develop_f1369b` 不佳

`b5eecf05` 的「缺码双保险」= ① 发布后自动补建 + ② 解析处定向补写（`llm/script_parser.py` +175 行、`services/script_split_engine.py` +106 行、新增 `tests/services/test_script_split_missing_code_backfill.py`）。不采用的六条理由：

1. **成本失控**：① 是逐镜调 LLM 补建，N 镜 N 次付费调用；本次方案把成本上界压到「每个违规段至多 1 次额外调用」。
2. **② 拿不到正确上下文**：解析阶段还没有 `scene_id`，补建时拿不到该镜所属场景的权威 3D 布景世界。
3. **② 有截断风险**：一次调用补全部镜，长输出容易被 `max_tokens` 截断，截断后的半截代码比不写更危险。
4. **② 验收过松**：只检查 `setCamera`，缺 `startScene`／角色站位／道具的代码会被当合格放行——正是 2026-12-17「空舞台」事故的形态。
5. **② 没有独立开关**：无法灰度、无法单独回滚，出问题只能整体 revert。
6. **提交混杂**：`b5eecf05` 把双保险与编辑器修复（`159306a5`）混在同一条分支上，既无法单独评审也无法单独回滚。编辑器修复已单独摘到 `develop_f1369d`。

另外，线上长期 `SPATIAL_PROMPT_ENABLED=False`、`SPATIAL_3D_ASYNC_ENABLED=False`（异步 3D 管线未启用），双保险假设的「后台补建」链路在当前配置下并不成立。

**本次方案的取舍**：不新增任何补建链路。缺码概率靠提示词根因修复（f1369c）降低，残留风险靠「放行前保底 1 轮修正」兜住，行为可一键回滚（把 `CORRECTION_FLOOR_ROUNDS` 改回 1 即完全失效）。

## 2. `develop_f1396c` 改了什么（测试对象）

| 块 | 内容 | 关键位置 |
| --- | --- | --- |
| A 根因修复 | 拆分 JSON 示例恢复 `three_scene_code` 注入；改注入拆分口径条款 `SPLIT_THREE_SCENE_CODE_REQUIREMENTS` | `services/storyboard_spatial/split_prompts.py`（来自 f1369c） |
| B 判定同源 | 新增三态真源 `three_code_gate`（`not_requested` / `asset_missing` / `requested`）；条款与示例注入、场景参考图、缺码诊断、角色补写、道具 id 锁定、代码链审计、空间回看、合并剥离、发布分解全部改读同源判定；导演台开关在拆分时固化到 `segment_plan_json.director_stage_enabled` | `services/storyboard_spatial/three_code_gate.py`（新增）、`llm/script_parser.py`、`services/script_split_engine.py`、`services/storyboard_spatial/three_space_review.py` |
| C 保底修正轮 | 判定为 `requested` 且本轮含代码链 error 时，轮数上界抬到 2（首次生成 + 保底 1 轮修正） | `services/script_split_engine.py` 的 `_effective_qc_max_rounds`、两处强制采用点 |
| D 资产空值保护 | `provider_asset` 归一为 `None`，`_call_spatial_asset` 修掉 6 处 `""(...)` 的 `TypeError` | `llm/script_parser.py` |
| E P1-a | 陈旧源码断言改为同源口径（原来断言的字面量早已不存在） | `tests/storyboard/test_script_split_llm.py` |
| F P1-b | 商业泄漏 lint 显式 UTF-8 解码，修掉 Windows GBK 崩溃 | `scripts/lint_commercial_leak.py` |

## 3. 测试前置

- **商业版 + 有效许可证**：3D 走企业包 provider。社区版或许可证失效时判定为 `not_requested`，B/C 两块都不生效——这本身是用例 T9。
- **保持线上长期配置**：`config/constant.py` 的 `SpatialPromptConstants.SPATIAL_PROMPT_ENABLED=False`、`SPATIAL_3D_ASYNC_ENABLED=False`，测试期间不要改。
- **拆分请求必须同时传** `sequence_mode=quality` **和** `enable_director_stage=true`（只传其一拿不到 3D；`enable_director_stage` 默认 false）。
- **`enable_script_split_qc` 保持默认 false**：这是本次修复的关键场景——该开关关闭时入口会把 `qc_max_rounds` 强制置 1，改动前缺码首次校验失败即被强制采用发布。

## 4. 手工用例

### T1 基线：正常效果模式拆分

效果模式 + 导演台开，跑一次完整拆分。

- 预期：每镜都有 `three_scene_code`；3D 预览正常渲染；`logs/script_parser/three_code_missing/` 无新增快照；诊断摘要 `three_code_gate=requested`、`json_example_mentions_three_code=true`。

### T2 保底修正轮（核心用例）

**制造缺码**：测试环境临时把 `llm/script_parser.py` 里 `three_code_block = _spatial_prompt_asset("SPLIT_THREE_SCENE_CODE_REQUIREMENTS")` 这一行改成 `three_code_block = ""`（模型看不到 3D 条款，大概率整段不写代码），跑一次拆分，**测完还原**。

- 第 1 轮预期：日志出现 `命中 3D 代码链 error，保底修正轮生效（1 → 2），下一 tick 带 qc_feedback 重拆本段`；段 `status=failed`、任务未发布；`script_split_segment.validation_errors` 里该 error 带 `_three_code_chain: true` 与 `_qc_round: 1`。
- 第 2 轮预期（修好）：段 `completed`，`validation_errors` 无 `_forced_accept`；拆出的镜有 `three_scene_code`。
- 第 2 轮预期（仍缺）：日志 `质检修正已达到上限 2 轮，强制采用当前最后候选`，`validation_errors` 每项带 `_forced_accept: true`，**任务继续走合并/发布，不暂停、不挂死**。

### T3 判定同源：导演台关闭

`sequence_mode=quality` + `enable_director_stage=false`。

- 预期：不注入 3D 条款与示例、不附场景参考图、不做缺码诊断、代码链审计恒空（零开销）；诊断摘要 `three_code_gate=not_requested`；拆分正常完成。

### T4 判定同源：商业资产缺失

临时让企业包取不到 `SPLIT_THREE_SCENE_CODE_REQUIREMENTS`（改名或让 provider 抛错）。

- 预期：`three_code_gate=asset_missing`；只记一条 WARNING 明确「未要求」，**不落缺码快照**（此前与「模型自己漏写」在快照里完全一样，事后无法区分）；不注入条款。

### T5 非代码链 error 零回归

让某段引用未登记实体（`entity_*` 类普通 error），`enable_script_split_qc=false`。

- 预期：`qc_max_rounds=1` 下**首次失败即强制采用**，与改动前完全一致——保底轮只对代码链 error 生效，不外溢。

### T6 前端标识仍然生效

接 T2 的「仍缺」分支，强制采用发布后打开故事板。

- 预期：缺码分镜仍显示「缺 3D 代码」徽标；3D 预览弹窗顶部有常驻警示条；一致性诊断面板补一条 error 级「缺失 …」。

### T7 速度 / 均衡模式零影响

`sequence_mode=speed` 与 `balanced` 各跑一次。

- 预期：判定恒为 `not_requested`，全部行为与改动前一致，无 3D 注入、无代码链审计、无保底轮。

### T8 导演台开关固化

一个任务拆分完成后，把 `request_config.enable_director_stage` 改成相反值，再触发合并/发布。

- 预期：合并剥离与发布分解**只读拆分时固化的 `segment_plan_json.director_stage_enabled`**，不受事后改配置影响；老任务无该键时回退实时判定。

### T9 社区版 / 许可证失效

- 预期：判定 `not_requested`，不注入、不审计、不落快照、不做 3D 后处理；任务正常完成。

## 5. 自动化验证（可直接执行）

```powershell
python -m pytest tests/services/test_three_code_gate.py tests/llm/test_script_parser_three_code_diag.py tests/llm/test_script_parser_three_prompt.py tests/llm/test_script_parser_scene_ref.py tests/services/test_script_split_three_code_chain_gate.py tests/services/test_storyboard_spatial_space_review.py tests/api/test_spatial_facade_fail_open.py tests/services/test_split_prompts_three_code_clause.py tests/services/test_script_split_engine.py tests/services/test_env_glb_binding.py tests/storyboard/test_script_split_llm.py -q --basetemp=temp/pytest_verify
python scripts/lint_blocking_calls.py
python scripts/lint_commercial_leak.py
python scripts/lint_frontend_xss.py
```

- 预期：11 个测试套件全过；`lint_blocking_calls.py` exit 0（仅仓库既有 R5 advisory）；`lint_commercial_leak.py` 输出 `commercial leak lint: OK`（改动前在 Windows 上直接 GBK 崩溃）；`lint_frontend_xss.py` 输出 `frontend xss lint: OK`。

## 6. 观察点

- **日志**：`命中 3D 代码链 error，保底修正轮生效（1 → 2），下一 tick 带 qc_feedback 重拆本段`；强制采用时 `质检修正已达到上限 2 轮，强制采用当前最后候选`。
- **快照**：`logs/script_parser/three_code_missing/`（仅 `requested` 且本段有镜缺码时写；`asset_missing` 不写）。
- **数据库**：`script_split_segment.validation_errors` 的三个私有键——`_three_code_chain`（代码链 error 标记）、`_qc_round`（已用轮次）、`_forced_accept`（强制采用）。这些键不外泄：`api/script_split.py` 对外只按白名单字段返回。
- **成本**：每个违规段至多 1 次额外付费 LLM 调用；`enable_qc=true` 且用户配置了更高轮数时不被压低。

## 7. 已知事项

- `tests/services/test_script_split_engine.py::test_step_budget_helpers_share_absolute_deadline` 偶发失败（`300.0000000000009 == 300`，`loop.time()` 量级敏感的浮点断言），单独重跑即通过，与本次改动无关，未在本分支处理。
- 编辑器多材质修复（`develop_f1369d`）只做了静态校验与逐字节比对，**未做浏览器实测**，建议单独安排。
- 上一轮列的 P3 清理项未做：`llm/script_parser.py` 的 `SpatialPromptConstants` 导入已无引用（删除前需确认无字符串打桩）；`_load_location_worlds_for_task` / `_load_env_glbs_for_task` 拆分时仍直读 cfg，未走 gate。
- 在途回看检查点消费路径仍只按 `_spatial_enabled()` 判定，是刻意保留（避免许可证/资产状态中途变化导致在途任务卡死）。

## 8. 回滚方式

- **只回滚保底修正轮**：把 `config/three_scene_constants.py` 的 `ThreeCodeGateConstants.CORRECTION_FLOOR_ROUNDS` 改回 `1`，行为即与改动前完全一致。
- **整体回滚**：`git revert` 本分支提交，或把服务切回 `origin/develop_f1369c`。
- 三个常量都在 `config/three_scene_constants.py`，无数据库结构变更、无迁移脚本，回滚不涉及数据。
