# 分镜「空间提示词」改造（spatial_prompt）

> 依据：`storyboard_spatial_prompt_plan.md`（2026-12-11，仓库根目录）。
> 状态：**已实现，默认全关（灰度开关未打开）**。本文同步自实施提交。

## 1. 背景与根因

故事板 144 分镜4（scene 3233）：3D 机位站在楼梯上、镜头朝大门，成图背景却是楼梯，
3D 一致性审查判 `pass/high`（漏报）。根因链：

1. 拆分 LLM 同一次输出自相矛盾（描述「楼梯在后方」vs `camera_anchor`/机位代码朝大门）；
2. 描述校对器被 `max_tokens` 截断（已另行修复，48000 额度）；
3. 确定性诊断子串匹配漏报；
4. **构图指令只含人物事实，没有任何机位朝向/背景事实；`scene_desc` 原样进 prompt**；
5. 3D 机位截图被前景人偶遮挡、布景缺前墙。

重拆复现（故事板 152，task 355，33 镜）：`desc_stage_conflict` 10 条 / 8 镜、
`desc_facing_back_conflict` 6 条 / 4 镜、校对改写 10/30 镜、17 镜被拒——
靠「多写字段 + 事后 LLM 校对」堵不住。基线数据见 `temp/_baseline_spatial.md`
（可 `python temp/spatial_baseline_stats.py` 重跑）。

## 2. 三个已拍板决策

| 决策 | 内容 |
|---|---|
| D1 | 非 3D 模式也写 `spatial_prompt`，并原样进生图 prompt（无 3D 可冲突） |
| D2 | 3D 生成走**独立异步调用**——拆分发布完即返回，3D 由后台任务生成 |
| D3 | 删除 `orbit_degrees`；机位相对角色脸的环位角由 3D 派生（`ring_degrees`） |

## 3. 字段与生命周期

- `spatial_prompt`（新增，shot 级）：机位在哪/朝哪、谁在哪、谁在谁前后左右、
  背景是什么、触碰哪件家具、门窗开闭。**唯一 LLM 空间意图字段**。
- 叙事字段（`opening_frame_description` / `scene_detail` / `description` / `action`）：
  契约收紧为纯叙事（动作、姿态、表情、手中物件、光影质感、景别氛围）。
- 冻结判定不引入状态字段：`prompt_json.three_scene_code` 非空 ⇒ `spatial_prompt` 冻结
  （PUT /scene/{id}/prompt 改 `spatial_prompt` 返回 409 `spatial_prompt_frozen`）。
- 3D 镜生图/视频 prompt 的空间层 **100% 来自派生**（构图指令 +【机位朝向与背景】），
  不读 `spatial_prompt`；非 3D 镜的 prompt 直接拼 `spatial_prompt` 原文。

## 4. 实施清单（对应计划 P0-P5）

### P0 开关与基线
- `config/constant.py` 新增 `SpatialPromptConstants`：
  - `SPATIAL_PROMPT_ENABLED = False`（总开关：新 schema + 消费侧隔离）
  - `SPATIAL_3D_ASYNC_ENABLED = False`（异步 3D 任务，依赖总开关）
  - `SPATIAL_INTENT_AUDIT_ENABLED = True` / `SPATIAL_INTENT_AUDIT_MAX_RETRIES = 2`
  - `SPATIAL_3D_TASK_TIMEOUT_SECONDS` / `SPATIAL_3D_LLM_TIMEOUT_SECONDS` /
    `SPATIAL_3D_MAX_OUTPUT_TOKENS` / `SHOT_STEP_BUDGET_SECONDS`
  - `SPATIAL_DERIVED_FACTS_MAX_ITEMS`（派生事实条数上限）/ `SPATIAL_DERIVED_FACTS_ENABLED`（派生段单独开关）
- 基线脚本 `temp/spatial_baseline_stats.py` + `temp/_baseline_spatial.md`。

### P1 拆分侧（llm/script_parser.py + 企业包 split_prompts.py）
- JSON 示例改造（企业包 `apply_spatial_prompt_example`，锚点 surgery）：每镜补
  `spatial_prompt`；`spatial_layout` 精简为 space_unit_refs /
  `camera_anchor.screen_axis_mapping`（保留）/ containers[].slots
  的 art 字段；删除 `camera_pose`、camera_anchor 自由文本与
  `relative_to_character`（orbit）、slots 位置类字段、`loose_positions`、
  `continuity.unchanged_slots/notes` 示例。
  （2026-12-22 起 `schema_version`、`location_path` 与 `containers[].props_db_id`/
  `position_in_location` 也已从主仓示例与本精简示例退役，见
  `docs/script/script_parser_incremental_split_design.md` §30。）
- `THREE_SCENE_CODE_REQUIREMENTS` 退出拆分 prompt（保留为 3D 生成 prompt 的
  单一真源）：标题改「3D 生成任务产物约定」；第 10 条环位（orbit）改写为
  「环位由 facing + setCamera 决定」；第 5/12 条的机位语义来源改为 spatial_prompt。
  **2026-12-22 缺码修复**：异步 3D 关闭的旧同步路径改注入由它派生的
  `SPLIT_THREE_SCENE_CODE_REQUIREMENTS`（标题改回拆分口径、去掉 spatial_prompt 引用），
  并恢复 JSON 示例的 `three_scene_code` 注入——见
  [拆分质检](storyboard_script_split_qc.md)「three_scene_code 缺失诊断」。
- 新增 `SPATIAL_PROMPT_REQUIREMENTS` 拆分条款（契约约束，不靠词表）。
- 模板 `camera_anchor` 四条机位要求 → spatial_prompt 口径（锚点替换表）。
- QC（`llm/script_split_qc_agent.py`）：新增 `EMPTY_SPATIAL_PROMPT`（新 schema 每镜必填）；
  `CHAR_NOT_IN_FRAME` / `PROP_DESCRIBED_NOT_PRESENT` 点名文本并入 spatial_prompt；
  删除从未实现的「LLM 复核」空分支。
- 物化器（企业包 `spatial_materializer.py`）：`_CREATIVE_LAYOUT_FIELDS` 在新模式下
  只透传 `camera_anchor.screen_axis_mapping`；修复 `_shot_presence_texts` 读错层级
  （`shot["spatial_layout"]["camera_anchor"]`，此前 `screen_composition` 从未参与兜底）。
- 发布落库（`api/storyboard.py` build_storyboard_scenes）：`prompt_payload` 增加
  `spatial_prompt`；异步模式下拆分不产出 `three_scene_code`（落库自然为空）。
- 引擎：空间引用校验（`validate_segment_spatial_references`）默认跑（不再仅在
  `enable_qc=True` 时经 QC 间接执行）；异步模式下拆分段内跳过描述方位校对。

### P2 异步 3D 生成任务
- 新表 `spatial_3d_task`（迁移 `no_177_20261211_create_spatial_3d_task.py`，
  head 单链）+ `model/spatial_3d_task.py`（模型末尾含 CREATE_TABLE_SQL）。
  补迁移 `no_179_20261215_spatial_3d_active_key.py`：`active_key` 唯一索引
  （`uk_spatial_3d_active_key`）落实「同板同时只允许一个活跃任务」——active_key
  取 storyboard_id 字符串形态，进入终态置 NULL（唯一索引允许多个 NULL），
  与 `script_split_task.active_key` 同一模式；存量同板多活跃任务在迁移内去重
  （保留 id 最大的一条，其余置 failed/superseded）；回填时与列比较统一转二进制（`CAST(... AS BINARY)`），规避表级 utf8mb4_unicode_ci 与连接 utf8mb4_0900_ai_ci 混用报 1267。
- worker：`services/spatial_3d_task_service.py`——领取/续租/释放沿用
  script_split_task 模式；**一 tick 一镜**（段内串行的最简形态：上一镜代码写回
  后才生成下一镜）；进度逐镜落库，崩溃后下个 tick 续跑。
- 行形态契约（2026-12-16 复核修复）：`StoryboardSceneModel.list_by_storyboard`
  返回 `to_dict()` 后的 **dict 行**（`prompt_json` 已解析成 dict、`update_at` 是
  ISO 串），`get_by_id` 返回 `StoryboardScene` 实体。worker 曾整链用 `getattr`
  读 dict——全板分镜 id 折叠成 0：任务只建 1 镜、逐镜生成恒报「分镜不存在」、
  首镜失败后余镜共享 progress 键全被跳过、状态接口只剩键 0、派生视频段恒空
  （此前被 `SimpleNamespace` mock 掩盖，开关默认关闭故未暴露）。现统一经
  `_scene_field`（dict 走 `.get`、实体走 `getattr`，口径同
  `shot_three_scene_generate._sort_key`）。连带修复 `_derived_video_segment`
  的导入来源：`replay_actor_chain` / `replay_stage_blocks` 定义在
  `three_composition`（`three_framing` 从未导出），此前 `ImportError` 被
  fail-open 兜底吞掉、派生段恒返回空串。回归测试用真实
  `StoryboardScene(**row).to_dict()` 造行（`tests/services/test_spatial_3d_task_service.py`）。
- 快照字面量：修复后任务快照不再是空串，写回保护的 `WHERE update_at = %s`
  分支真正生效。快照经 `_update_at_snapshot` 统一成 MySQL 字面量
  `'YYYY-MM-DD HH:MM:SS'`（dict 行的 `T` 分隔 ISO 串 / 实体的 datetime 都归一），
  不依赖服务端对 `T` 分隔符的支持；解析不了的原样保留。
- 领取契约：queued **与 running 中间态**都可领取（租约未持有/已过期，
  `lease_until IS NULL OR < NOW()`），候选在事务内 `FOR UPDATE` 取
  （2026-12-15 复核：曾只认 queued 且无行锁，导致多镜任务推进一镜后永久停在
  「running 1/N」，并发 tick 还可能双领同一镜重复生成）。
- 生成调用复用补建链路：企业包 `shot_three_scene_generate.supplement_scene_three_scene`
  扩展 `write_back` / `spatial_prompt` / `prompt_suffix` 参数——**不读叙事字段**，
  空间意图只来自 `spatial_prompt`（回退：场景自身 spatial_prompt，再退叙事）。
- 守卫链不变（碰撞 → 取景 band → 槽位锚定 → 越轴）。
- **3D-vs-意图审核**（企业包 `spatial_intent_audit.py`，新）：对照冻结的
  `spatial_prompt` + 派生事实（`build_intent_fact_lines`：环位五档 + 入画/机位身后
  体块清单）逐条判定 `[{claim, ok}]`；不一致带反馈重生成 ≤
  `SPATIAL_INTENT_AUDIT_MAX_RETRIES`；仍不一致落
  `location_diagnostics[spatial_intent_unmet]` 并保留最后一版代码。
- 写回保护：`StoryboardSceneModel.patch_prompt_json_if_unchanged`——存在性 +
  `update_at` 快照（任务创建时逐镜记录）+ `location_diagnostics` 重算 +
  `video_prompt` 派生空间段补写，单条原子 SQL（`WHERE id = %s AND update_at = %s`，
  参数与占位符同序；2026-12-15 复核修正了曾写反的参数顺序——写反时有快照的
  写回恒不匹配、恒报 scene_modified）。
- 失败处理：单镜重试 `SHOT_MAX_ATTEMPTS`；仍失败留空 + 诊断；用户可点
  「重新生成 3D」（`POST /scene/{id}/regenerate-three-scene`，输入自动改为
  分镜自身的 `spatial_prompt`）。
- 商业授权门：worker 领取后再判一次 provider（fail-closed）。
- 状态接口：`GET /api/storyboard/{id}/spatial-3d-status`（total/done/failed + 逐镜状态）。
- 调度注册：`task/scheduler.py` `process_spatial_3d_tasks`（开关关闭时首行返回，job 常驻）。
- 引擎钩子：`_reconcile_voiceover_and_finalize` 完成后 `create_for_storyboard` 入队
  （仅 storyboard 来源；入队失败不回滚拆分完成态）。

### P3 消费侧
- 企业包 `three_composition.py` 新增派生函数：
  - `build_background_facts(camera, actors, stage_blocks, aspect)` → 入画大件
    （**可见包围盒中心**位置词）/ 每个在画角色身后的背景物（胸口射线，
    打空报布景缺口）/ 机位身后清单；
  - `background_segment_text(facts, camera, chain_codes)` →【机位朝向与背景】段
    （含对 location `setAnchor('default')` 的机位偏转角：≥120° 反打、≥45° 侧打；
    尾注「画面描述与本段冲突时以本段为准」）。
- `build_directive_for_scene` 增加 `aspect` 参数并自动组装背景段；
  `build_composition_directive` 增加 `background_segment` 参数（受
  `SPATIAL_DERIVED_FACTS_ENABLED` 门控，关闭时旧指令逐字节不变）。
- 生图组装（`storyboard_agent_cli_service._compose_image_prompt`）：非 3D 镜在
  scene_desc 后拼 `spatial_prompt`；3D 镜不读。
- 宫格（`storyboard_first_frame_grid_service`）：`_camera_anchor_prompt` 改读
  `spatial_prompt`；改写器 `camera_anchor_integrity_rule` 与二维核对修复指令的
  文本来源按开关切换。
- 视频 prompt（`api/storyboard.py`）：非 3D 镜拼 `spatial_prompt`；3D 镜由异步
  任务写回时把派生段补进 `video_prompt` 列（幂等，标记【机位朝向与背景】）。
- 角色契约：`rename_character_tokens` 全树递归天然覆盖 shot 级 `spatial_prompt`
  （docstring 已同步）。
- 成图 3D 一致性审查（企业包 `shot_conformity/`）：`ReviewInputs` 新增
  `checklist`——3D 镜把冻结的 `spatial_prompt` 逐条拆成断言；清单非空时
  `scene_desc` 不再传入（叙事空间词退出审查）、judge 走
  `USER_TEXT_CHECKLIST_TMPL` + `CHECKLIST_ADDENDUM`（机位/场景两项改逐条
  yes/no，机位身后清单直接进事实）。构造用例（分镜4：断言「机位在楼梯上、
  朝大门」而 3D 机位在大门侧）由清单判定 no → major → fail。

### P4 写入侧与 UI
- `PUT /scene/{id}/prompt`：改 `patch_prompt_json_keys`（按 key 原子 JSON_SET，
  不再整列写回）；冻结校验（3D 已生成改 `spatial_prompt` → 409）。
- 3D 编辑器（`spatial_3d_preview.js`）：`_syncInitialButton` 改比整段代码
  （旧口径只比机位，角色站位/朝向改动后按钮误禁用）；侧栏顶部只读展示
  `spatial_prompt`（生成依据）。
- 分镜编辑器（`render.js` / `events.js`）：新空间提示词卡片——3D 镜只读 +
  「生成依据 · 空间以 3D 为准」+「去 3D 调整」；非 3D 镜可编辑（保存类型
  `spatial`）。渲染统一走 `escapeHtml`。
- 分镜列表 3D 徽标（`spatial_3d_status.js` 新模块）：未生成/生成中/失败；
  故事板级「3D 生成中 n/m」（15s 轮询，全板终态即停）。
- Agent 空间约束 `_build_storyboard_spatial_constraints`：新模式下
  `compact_anchor` 只保留 `screen_axis_mapping`，机位/背景语义改带 `spatial_prompt`。

### P5 清理
- 删除死代码 `llm/script_parser._repair_shot_spatial_layout_from_previous`
  及其 6 个仅它使用的私有 helper（活实现在企业包 continuity.py）。
- 门窗开闭：`scene_text_for_doors` 并入 `spatial_prompt`（开/关状态改由
  空间提示词声明；`_closed_door_state_lines` 几何判定不变）。
- **叙事净化**（desc_side_reconciler 新职责，3D 镜）：拆分段内投影校对在异步
  模式下跳过；worker 写回后逐镜调 `purify_shot_narrative`（语义判断非词表，
  防倒递：净化不得删掉【【角色】】点名；fail-open）。
- 计划中「删除 orbit 全链路 / continuity.unchanged_slots / pose 词表降级」
  **暂缓**：这些机制是 `SPATIAL_3D_ASYNC_ENABLED=False` 回退路径的组成部分
  （P6 要求旧链路可回退）；等灰度确认后按计划的多个小 PR 逐个删除。

### P6 灰度
- 灰度顺序：P3（消费隔离）→ P1/P2（新拆分）→ P4/P5。开关见 §5。
- 观察指标对比 `temp/_baseline_spatial.md`。

## 5. 开关矩阵

| SPATIAL_PROMPT_ENABLED | SPATIAL_3D_ASYNC_ENABLED | 行为 |
|---|---|---|
| False（默认） | False | 旧链路逐字节不变 |
| True | False | 拆分写 spatial_prompt + 仍同步产 3D 代码（P1 过渡态）；消费侧隔离生效 |
| True | True | 全量新链路：拆分发布即返回，3D 异步生成 + 审核 + 守卫写回 |

`SPATIAL_DERIVED_FACTS_ENABLED`：单独关闭【机位朝向与背景】派生段（P3 回退位）。

`SpatialPromptConstants.SPATIAL_FRAME_LIST_ENABLED`（默认开）：GLB 场景「本镜入画清单」
总开关（§7.2）。清单是【机位朝向与背景】段的一部分，`SPATIAL_DERIVED_FACTS_ENABLED=False`
时一并关闭。

`StoryboardFeatureFlags.SHOT_PLAN_FOR_GLB_ENABLED`（默认开）：绑定 GLB 的场景生图时是否
用「3D 场景平面图」顶替鸟瞰图位（§7.3）；False = 回滚到只注入前端鸟瞰图。

## 6. 已知边界

- 审核材料无前端渲染沙箱截图时用「代码 + 世界代码 + 派生事实」文本判定
  （`snapshot_image` 参数已预留，前端离屏渲染接入后即可传图）。
- 逐镜净化是 per-shot 一次 LLM（计划为段级一次）；换取 worker 崩溃续跑简单性。
- 存量分镜不迁移（附录 D）：老 desc 的空间句由 P3 隔离兜住。
- 布景世界「入口端墙」审计（附录 B 最后一条）未在本批实施，另行跟进。

## 7. GLB 场景的「本镜入画清单」与「3D 场景平面图」（2026-12-19）

GLB 唯一权威（spatial_3d_preview_design.md §30）之后，绑定 `glb_url` 的场景没有旧体块
世界：`build_background_facts` 拿不到任何体块，【机位朝向与背景】段只剩「布景缺口」；
前端按布景世界渲染的俯视鸟瞰图也几乎空白（只剩人偶名字和机位绿标）。本节两项都只对
**绑定 GLB 的场景**生效，未绑定场景逐字节保持老行为；数据源是同一份——`glb_layout`
从场景 GLB 解析出的物体盒（与 3D 机位截图同源；不用 `spatial_json`，它与 GLB 是两次
保存的结果，14 个场景里 5 个对不上）。

### 7.1 物体盒：`services/storyboard_spatial/glb_layout.py`
- `parse_glb_boxes`：纯标准库读 GLB 的 JSON 块，按 mesh 的 POSITION accessor min/max
  × 累乘节点变换求包围盒，并到所属的具名节点上（编辑器导出结构：无名根 → 具名物体
  → `mesh_N` 子网格）。字段与 `parse_stage_blocks` 同形，另附 `kind` / `label`。
- `classify_box`：名字关键词 + 尺寸 → fixture / door / pillar / window / sign / rail /
  shell / major / minor（吊灯吊扇是 fixture：平视拍不到，不进任何清单；台基、台阶、
  棚顶、梁都算 shell）。`shell_role` 再把围护结构分成墙 / 面 / 不画。
- `display_label`：去序号与 `_copy` 后缀；名字里的「左侧 / 右侧」是编辑器按照片视角
  起的相对方位，按 GLB 世界坐标换成「西侧 / 东侧」（罗盘口径 +X = 东，见
  compass.py）。物体中心离房间中轴不足 0.3 m 时按编辑器约定（左 = 西）。
- `load_location_glb_boxes(location)`：按场景行的 `glb_url` 读文件，进程内缓存
  （路径 + mtime + size 失效，每次返回逐件拷贝）；未绑定、文件缺失、解析失败一律
  None。本模块不依赖模型层。
- 两类站内地址都要能落到本地文件（`_glb_local_path`，前缀常量见
  `SpatialPromptConstants.GLB_UPLOAD_URL_PREFIXES` / `GLB_ASSET_URL_PREFIXES`）：
  `/upload/…` 是 3D 编辑器导出的随机名 GLB（落 upload 根）；`/assets/scenes/…` 是
  随仓库分发的现成房间（`web/assets/scenes`，web 静态服务直出，前端 `ENV_GLB_REGISTRY`
  与 MCP 绑定入口用的就是这个形态）。其余前缀、越出对应根目录、后缀不是 `.glb`
  一律 None——读不到物体盒只让本镜不带清单，**不报错也不告警**，所以前缀漏配是静默失效。

### 7.2 本镜入画清单：`frame_list.py`
接在构图指令【机位朝向与背景】段里（`background_segment_text(frame_list=…)`，收尾句
之前；清单自带句号，拼接时不再加「；」）。`build_directive_for_scene(glb_boxes=…)`
传入物体盒即追加；没有角色也没有道具的空镜原本不出构图指令，**清单非空时**单独成段
（清单为空——未绑定 GLB、物体盒读不到、`SPATIAL_FRAME_LIST_ENABLED` 关着——仍不出，
体块世界空镜的行为逐字节不变）。
- 位置只给粗分档（画面左侧 / 中部偏左 / 中部 / 中部偏右 / 右侧，贴边写「贴着画面
  左 / 右缘」），不给百分比。
- 「应有」第一批只列立柱与门洞（`SPATIAL_FRAME_LIST_IN_KINDS`）。
- 「不该有」只列大件、立牌与门（`SPATIAL_FRAME_LIST_OUT_KINDS`），而且只列出界 30°
  以内、或沿机位朝向 1 米以内的（补「在镜头左 / 右手边」）、或在机位身后的。
  少提——列多了反而把东西「提」进画面。
- 柱子按圆柱算轮廓：角度范围整个落在更近的柱子里的物体不写进「应有」；柱心离机位
  不足 0.5 米的入画柱子写「紧贴镜头左 / 右侧，占据画面左 / 右缘」。
- 机位落在物体范围里的不写；同一个名字整段只说一处（楼道里几扇门都叫「西侧门」，
  既写「西侧门贴着画面右缘」又写「不该有——西侧门」会自相矛盾）。
- 依据：2026-12-19 余杭县衙大堂三镜八轮对照（40 张）——加清单后不该入画的公案
  0/20 入画（不加 14/20），立柱位置 18/20、入口 17/20 相符；只换新截图、不加清单的
  对照组与不加几乎一样。
- 产品链路复核（2026-12-19 晚，ai_tools 303–332，报告在桌面
  `分镜12_14_产品对照_入画清单与平面图_20261219.html`）：载荷是干跑产品「生成分镜图」
  入口截下来的（不带全景图、不是手写提示词），分镜 12、14 × 现状 / 加清单 / 加清单 +
  平面图 × 各 5 张。只加清单对现状（各 10 张）：公案 / 官帽椅 / 牌匾不出现 9 对 6、
  立牌位置 10 对 4、立柱位置 9 对 5，10 张没有一张明显画错（现状 2 张）。**副作用：
  加了清单，分镜 14 就会自己补门**——现状 5 张里 2 张有门，加清单后 10 张全有（3D
  场景里这镜看不到门）。只加清单的 5 张门都补在左缘（大堂正门那一侧）。
- 补测「机位身后的门不点名」（2026-12-19 晚，ai_tools 333–337，报告在桌面
  `分镜14_机位身后的门不点名_对照_20261219.html`）：同一份清单只删掉「、后方侧门」
  五个字，分镜 14 再出 5 张。**不成立**：门并没有少（5/5 都有门），反而从左缘挪到了
  画面中间和右边（点名 5/5 在左缘，不点名 1/5 在左缘、4/5 在明显不对的位置），立柱
  也更容易多画（干净的 1/5 对 4/5）。所以规则**保留点名**，代码已撤回原样，并留了
  一条单测防止再改。门的原因不明（不是清单点了门的名字），没验证过的方向：给大堂
  GLB 补正门节点让清单能说清入口在哪；在清单里正面写一句画面深处是实墙。
- 调用方：生图 `StoryboardAgentCliService.scene_context`、一致性审查
  `shot_conformity.inputs.build_review_inputs`——同一函数、同一场景行，审查核对的
  事实就是生图时下发的那些。视频链路（`_derived_video_segment`）未接。
- 已知局限：只算了柱子遮挡，人物和家具的遮挡没算；GLB 里没有节点的东西（兵器架、
  堂鼓一类）清单管不到；大堂 / 茶寮 / 库房的 GLB 没有入口门节点，这三处暂时没有
  「入口」这一条。

### 7.3 3D 场景平面图：`plan_figure.py`
绑定 GLB 的场景生图时，鸟瞰图位改放后端画的平面示意 PNG：`build_shot_plan_item` 在
`scene_context` 里备好（与构图指令共用同一份物体盒），`generate_image` 用它顶替
`shot_top_view_image`；画不出来回退鸟瞰图。
- 朝向：**本镜拍摄方向朝上**——图的上方 = 画面深处，左右与成图一致；蓝色扇形是
  成图拍到的范围（水平视角按 fov 与画幅算，与 `frame_list.FrameCamera` 同式），裁在
  房间之内。
- 每件物体按四个角点投影成多边形（平面图随机位旋转；用屏幕外接矩形画会把斜着的
  墙撑成盖住房间的大方块）。名字先给扇形内的物体，放得下才写。
- 名字不叠字（画法版本 2）：写的先后顺序是机位名字 → 陈设名字 → 人物名字，谁先写
  谁挑位置。人物站位只有几个又必须写出来，所以最后挑——紧邻的四个位置都被占时
  向外一圈圈找空位并画一条引线连回圆点，不压在别的字、圆点、指北针上（版本 1 兜底
  是「找不到就写在右边」，分镜 14 的「宋怀远」就这样叠在了「知县公案桌」上）。写在
  物体里的名字只查记号不查邻居的色块：斜着的物体外接矩形偏大，按它查会把公案桌的
  名字整个查掉。单测用分镜 12 / 14 的真实几何钉住「任何两处文字不重叠」。
- 产物按内容寻址落在 `upload/three_plan/plan_<sha1>.png`：机位、人物站位、物体盒、
  画幅、画法版本（`SPATIAL_PLAN_VERSION`，改画法时 +1）任一变化都是另一张图，
  不存在「过期」问题；目录只增不删，可按 mtime 清理。
- 提示词：图例「图N是3D场景平面图。」+ `SHOT_PLAN_USAGE_NOTE`（蓝点 = 机位、
  扇形 = 拍摄范围、只说明布局、不得画成俯视构图）。
- 审查侧：`ReviewInputs.top_view_kind = "plan"`，judge 图注换 `CAPTION_PLAN`，
  审查对照的就是生图时注入的那一张（按需现画，内容寻址复用同一文件——存量镜
  不必重新生图，打开审查弹窗就有）；弹窗图注 `shot_conformity_dialog_plan`。
  弹窗里这张图按 `.scf-topview--plan` 放大显示（鸟瞰图的 240px 上限会把标注
  压糊），与对比图一样可点开看原图。审查弹窗只有这一张平面图，不另画第二套。
- 生图对照（2026-12-19 晚，与 §7.2 同一轮）：**在清单之上再加平面图，没有带来可测的
  改善**。平面图组对只加清单组（各 10 张）：公案 10 对 9、立柱 8 对 9、立牌 10 对 10、
  人物站位 9 对 8；整张没有明显错误的 5 张对 10 张——错的 5 张全是门画错了位置（分镜
  12 有 2 张门画到右边，分镜 14 有 3 张门补到了不对的地方）。10 张没有一张照抄平面图
  （没有俯视构图、没有线条色块文字），说明使用说明起作用，但图本身没帮上忙。每组只有
  5 张，不能据此断言有害；结论是「没证据说明有用」。开关默认值待定：上线前要么再跑
  一轮更大的样本，要么先关着（`SHOT_PLAN_FOR_GLB_ENABLED=False`，审查弹窗不受影响，
  那里按需现画）。

## 8. GLB 场景参照物锚定（2026-12-20）

真机画布工作流 14：拆分提示词带着 GLB 场景的世界坐标空间元数据（卷帘门在 z=-2.17），模型
仍按「门在南墙」把角色摆到 z=2.6——人在房间的另一头，朝向也反。元数据只给了「物体在哪」，
没有要求模型把「站位依据的是哪件物体」写出来，服务端也就无从校验坐标是否照着元数据落。

**输出约定（提示词条款 `glb_object_anchor.build_glb_anchor_clause`）**：场景带空间元数据时，
在「世界坐标空间元数据」小节之后要求——角色站位以清单里某件物体为依据时，在该角色
`makeActor/moveActor` 的 options 里写 `near: '<物体名>'`（名称与清单逐字一致），坐标由该物体
的位置与尺寸推算；没有参照依据的角色不写。拆分主调用与单镜补建两处同条款。

**服务端校验**：站位离所点名的物体占地超过 2.5 米即吸附到物体旁（房间摆反时朝向镜像），
点名的物体对不上只出告警；挂在发布终检最前、取景守卫之前。机制、阈值取舍与可观测性见
`docs/storyboard/scene_3d_world_binding.md` §2.3。

---

## 9. 场景宽幅环境参考图（21:9 球面展开全景风格，严格无人）

> 2026-12-23 新增（分支 `develop_f1381b`）。定位：**叠加在顶视图之后的陈设/材质/色调补充图**，
> 不替代机位截图、3D 场景平面图/鸟瞰或入画清单。初版为直线透视左右扩写，同日按用户验收意见
> 改为与画布「360° 全景节点」同款的**球面展开（equirectangular）全景风格**，并硬性要求画面无人物。

### 9.1 是什么、投影口径与边界

- 以场景**默认照片**（`location.reference_image`）为场景参考，经 `edit_image` 生成 **21:9**
  全景环境图一张，**location 级一张**，同场景所有分镜复用。
- **画法对齐画布全景节点**：提示词末尾拼 `panorama_node.js` 在宽比 ≥2 时使用的原样英文技术后缀
  `360 degree equirectangular panorama, spherical projection, seamless horizontal wrap, horizon at the vertical center, VR ready`，
  因此产出类似画布全景图的球面展开外观（梁架/地面带投影弯曲畸变、试图表达环绕视野）。
- **严格禁止任何人物**：提示词含中文【硬性禁人】条款与英文 `no people, no persons, no human figures,
  no silhouettes, no crowds, empty scene without people`，并要求即使参考照片里有人也全部移除，
  只保留空房间与家具陈设。注意禁人约束目前由提示词保证，代码未接人物检测器复检；抽样人工/VL 核查。
- **21:9 只是外框比例**：画布全景 21:9 与本图同为 2.33:1 外框，但投影画法由提示词决定，二者同为
  球面展开画法；直线透视扩写版会平直，球面展开版弯曲是正常投影特征。
- **诚实边界**：代码校验落库文件**真实宽高比 ≈ 21:9**（±5%），但**不校验首尾像素是否严格无缝**，
  也不校验模型是否精确环绕 360°——它与画布全景节点一样属于「模型生成的球面展开风格图」。
- **分工不变**：只补陈设、材质、色调；本镜透视、构图、人物站位和物体是否入画仍由 3D 机位截图、
  构图指令与 GLB 入画清单负责。

### 9.2 存储、生成、保鲜与画法换代

- 条目存 `location.reference_images`，`source = "scene_photo_wide"`
  （`StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE`），字段含 `url / label / ratio /
  source / source_photo_url / generated_at / style_version`。已登记进
  `ReferenceImagesConstants.SYSTEM_ENTRY_SOURCES`，入库发布按系统条目保留、不被草稿覆盖。
- **双重保鲜/失效键**：
  - `source_photo_url`：与当前默认照片归一化值不一致即失效；落库前重读场景行复核，生成期间换过照片则放弃落库。
  - `style_version`：`StoryboardAutoGenerateConstants.SCENE_WIDE_STYLE_VERSION`（当前
    `equirect_no_people_v1`）。`find_scene_photo_wide` 要求版本完全一致，旧的无 `style_version`
    直线扩写条目**自动判为不可用**，下次生图/ensure/保存触发后台重做，`merge_scene_photo_wide`
    写入新条目时按 `source` 整体替换旧条目，**无需手工清库**。
- **生成参数与模型锁定**：`task_type = SCENE_WIDE_TASK_TYPE_ID`（默认 `TaskTypeId.NANO_BANANA_3_IMAGE`
  = 62，nano-banana-3 支持 21:9），`aspect_ratio="21:9"`、`count=1`、`image_size="1K"`、
  `lock_ratio=True`、`lock_count=True`，**不传 `item_type`**。不传 `task_type` 会落到默认 GPT Image 2
  （不支持 21:9，驱动把未知比例回退成 1:1 方图），提交前检查模型启用且 `supported_ratios` 含 `'21:9'`，
  不符返回 `skipped` 不扣算力。提交身份复用顶视图 `_submit_identity`（内部统一剥离可选 `Bearer `
  前缀并校验令牌有效性，**只使用请求者本人的有效令牌；不再回退场景主人 `location.user_id` 的 DB
  token**，令牌缺失/失效直接跳过本次生成不扣任何账户算力）。提交前确认默认照片本机存在
  （`resolve_upload_path(photo, user_id=None)`）再扣算力。
- **像素比例验收**：压缩后用 PIL 读取 `final_path` 实际宽高，宽高比与 21:9 相对偏差超过
  `SCENE_WIDE_RATIO_TOLERANCE`（5%）或 `w <= h` 时抛错按失败处理，`finally` 清理本次临时文件，
  绝不写入 `reference_images`（防止非 21:9 图片顶着 `ratio="21:9"` 标签被长期复用）。
- **落盘与压缩**：结果复制/下载到 `upload/location/wide/scene_photo_wide_<uuid>.png`，
  `compress_image_to_limit` 按体积保质压缩（上限 `SCENE_WIDE_MAX_SIZE_MB=10MB`，质量 95→最低 75），
  原图未超体积时原样保留扩展名（可能出现 `.png` 后缀内容为 JPEG，消费端按内容解码不受影响）。
- **超时与并发 / 跨进程防重**：单张提交+轮询硬超时 `SCENE_WIDE_GENERATE_TIMEOUT_SECONDS`（600s），轮询间隔
  `SCENE_WIDE_POLL_INTERVAL_SECONDS_BACKEND`（5s）；后台并发上限 `SCENE_WIDE_AUTO_MAX_CONCURRENT=2`
  （作用于 async 调度分支）。所有 DB/下载/压缩/生图调用同步执行、由异步层 `to_thread` 包裹。
  **跨进程防重（适配 `run_prod.py` gunicorn 多 worker + scheduler 多进程）**：真正执行生成的后台线程统一经
  `_run_scene_wide_locked` 持有 `location_id` 级 OS 非阻塞文件锁（`data/runtime/scene_wide_locks/loc_<id>.lock`，
  Linux/macOS `fcntl.flock(LOCK_EX|LOCK_NB)`、Windows `msvcrt.locking(LK_NBLCK)` 锁远端 1MB 偏移字节）。
  同一场景已被任一进程/worker 持锁生成时，其他进程立即返回 `skipped` 不重复提交扣费；不同 `location_id` 互不阻塞。
  锁文件永不删除，锁由干活线程 `finally` 释放（外层协程取消不会提前放锁），进程崩溃/被杀由 OS 内核自动释放，
  无 TTL 强删残留死锁。`is_scene_wide_inflight` 以试抢该文件锁探测（抢不到=True，抢到立即释放=False），
  保证 ensure 与前端 `trigger=false` 只读轮询在任意 worker 上都能看到全局真实「生成中」状态，不误提前放行。

### 9.3 生成时机（无全局 scheduler 扫库任务）

1. **预生成（主路径）**：创建场景（`/api/locations`）、更新场景带 `reference_image` / `reference_images`、
   剧本提交入库 `submit_to_database` 带默认图的场景，在顶视图排程旁调 `schedule_auto_generate_scene_wide`
   （经 `services.storyboard_spatial` 社区版安全门面）。后台 worker 复核默认照片非空且尚无可用新画法
   条目才真正生成，已有新版本条目直接复用不重复扣费。
2. **生图前 ensure（首次触发 + 前端只读短轮询）**：`POST /api/storyboard/location/{location_id}/scene-wide/ensure`
   （权限 `location:update`，`ensure_resource_access(..., Action.EDIT, "场景")`）支持查询参数
   `trigger: bool = True`（默认 true）。`trigger=true` 时幂等返回 `ready`（带 `url` 与后端统一下发的
   `usage_note`）/ `generating`（后台未在生成则触发一次生成后返回）/ `disabled`，立即返回不等待；
   `trigger=false` 为**轮询只读模式**：只在 `ready` / `disabled` / `generating`（inflight 中）间返回，
   若后台已结束但未产出可用图（失败或预检跳过）则返回 `missing` 且**绝不调用 schedule 重复下单**。
   前端 `web/js/storyboard/scene_wide_cache.js` 首次请求默认 `trigger=true` 触发一次生成，后续沿用
   `PHOTO_TOPVIEW_POLL_INTERVAL_MS`（3s）间隔调 `trigger=false` 只读轮询，预算上限
   `PHOTO_TOPVIEW_WAIT_TIMEOUT_MS`（180s）：单镜与顶视图并行 ensure；批量按 location 去重并行 ensure。
   轮询收到 `missing`（后台已失败/未在跑）在 3s 内提前按 `skipped` 放行（不空等 180s、不连环扣费）；
   持续 `generating` 满 180s 超时提示后放行，异常（`skipped`）与 `disabled` 同样放行。
3. **注入侧自愈**：`generate_image` 未读到可用条目时不加图、不等待，fire-and-forget 触发后台生成
   （无事件循环时降级守护线程），CLI/scheduler 入口也能自愈补齐。

### 9.4 注入顺序、使用说明、降级规则与隔离边界

- **注入顺序**：3D 机位截图 → 鸟瞰 / 3D 场景平面图 → 场景顶视图 → **场景宽幅环境图** → 角色 / 道具。
  `build_scene_wide_item` 构造 `source_type = "scene_photo_wide"`、图例类型 `场景宽幅环境图`，叠加而非
  替换顶视图。只发生在 `generate_image` 本地 `reference_items` 副本上，不写入
  `scene_context.reference_image_items`，视频 `multi_reference` 等视频链路天然不带它。
- **画布分镜节点「生成分镜图」（`web/js/shot_frame_generator.js` 的 `generateShotFrameImage`）**：
  前端直调 `/api/image-edit` 链路，单独在图片提交前调一次 `scene-wide/ensure`（不轮询），**仅在返回 `ready`
  时**把宽幅图插在场景默认照片之后、道具之前，`promptSuffix` 图号统一重排并拼后端 `usage_note`；
  `generating` 本次不加并 toast 提示（后台生成已触发）、`disabled` 不加；**非 200（401/403/400/5xx 等）
  或网络异常也一律返回 `null` 不加**（无本地兜底，确保总开关 `SCENE_WIDE_REFERENCE_ENABLED` 与
  `style_version` 只由后端判定，避免绕过开关或注入已失效版本条目），绝不阻断本次生图。
  上限取 `min(模型档位上限, IMAGE_EDIT_MAX_REFERENCE_IMAGES=10)`，超限先丢宽幅再截尾项。`ready` 缺
  `usage_note` 时的兜底文案常量 `SCENE_WIDE_FALLBACK_USAGE_NOTE` 与后端 `SCENE_WIDE_USAGE_NOTE` 同文。
  视频共用的 `collectShotFrameRefImages` 未改，画布生视频不带宽幅图。画布剧本/幕宫格生图不在覆盖范围内。
- **球面展开专用 `SCENE_WIDE_USAGE_NOTE`**：明确告知模型该图是球面展开全景、画面弯曲属投影变形、
  严禁照抄弯曲透视，只参考陈设样式/材质/色调，本镜透视构图与入画仍以 3D 机位、构图指令与入画清单为准，
  与 3D 空间冲突时以 3D 空间为准。旧的「不是360°全景图/两端不要入画（直线图）」说明已废弃。
- **一致性审查同图与图注**：`ReviewInputs.wide_scene_url` **只认当次生成任务实际发出的参考图**
  （`service.py` 从目标 `ai_tools.image_path` 解析传入 `build_review_inputs` 的 `generation_ref_urls`），
  按落库 URL 前缀 `StoryboardAutoGenerateConstants.SCENE_WIDE_URL_PREFIX`（`/upload/location/wide/`）
  归一化匹配识别其中的宽幅图；不现查 `find_usable_scene_wide`、不复刻生图剪枝。因此「生图时 wide 未就绪
  本次未带、审查前才落库」「超上限/门结构剪枝/suppress 摘除」「生图后换源重做」都不会让审查或弹窗带上
  当次未发送的 wide，弹窗 `wide_scene_url` 与 `generation.ref_images` 严格一致。`judge.plan_images`
  带 `CAPTION_WIDE_SCENE`（注明球面投影弯曲与只取陈设材质），审查弹窗复用顶视图 `<figure class="scf-topview">`
  展示通道。
- **任何失败 fail-open**：开关 `SCENE_WIDE_REFERENCE_ENABLED=False`、社区版无 Provider、许可证未放行、
  生成/比例校验失败或超时，均回到没有宽幅图之前的原行为，绝不阻断生图。
- **剪枝与上限**：`suppress_scene_plate=True` 时不注入且移除 location；3D 门/空间结构冲突剪枝同时摘掉
  `location` 与宽幅图（顶视图豁免），被剪枝后不残留图例与使用说明；参考图超 10 张上限时首个丢弃宽幅图。
