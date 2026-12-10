# 构图倾向下线（composition_preference）

> 状态：**已实施**（阶段 1 + 2 + 3）。DB 列未删，数据仍在，可一键回滚。
> 日期：2026-12-08 ｜ 分支：`develop_f1124b`

## 1. 背景

`composition_preference`（构图倾向）是**世界级常驻后缀**，拼到该世界每个分镜的
生图 / 生视频提示词末尾。它不参与剧本拆分（`services/script_split_engine.py` 只读
`world.name` / `world_code`），唯一用途就是拼提示词。

逐项与分镜级权威信息的关系：

| 构图倾向里的项 | 分镜级权威来源 | 关系 |
|---|---|---|
| 镜头角度（低角度/仰拍/俯拍） | 3D 机位（构图指令「机位高 1.5 米、微俯」） | 抢方向盘 |
| 构图方式（对称/主体偏左偏右/留白） | 3D 站位（「赵志高位于画面右侧」） | 抢方向盘 |
| 景别 | 分镜描述的景别词 + 3D 机位 | 抢方向盘 |
| 景深（浅景深） | 3D 取景范围 | 冲突 |

项目既定原则是「3D 空间是唯一标准」。

## 2. 决策依据（A/B 实测）

4 轮 A/B（详见 `/tmp/sb15150/`，重启会丢）里第 4 轮专门测了「构图倾向与 3D 构图指令
四维冲突」：用户判读 **C0 与 C1 无区别**。前 3 轮（提示词去重 / 角色外观锚点）
证明提示词文本本身对身份串味影响很大，但构图倾向不在这条链路上。

> 噪声量级：4 次/臂的噪声约 ±2 张，「无差异」只说明差异小于噪声，不等于完全等价。

## 3. 实施范围（阶段 1 + 2 + 3，DB 列保留）

### 阶段 1：停止注入（后端 + 前端）

| 层 | 位置 | 改动 |
|---|---|---|
| 提示词拼装 | `services/storyboard_reference_prompt_service.py` | `append_storyboard_visual_suffix` 由总开关控制是否拼「构图倾向：」行；开关关闭时**主动清理**历史提示词里已落库的「构图倾向：」块 |
| 前端注入 | `web/js/shot_frame_generator.js`、`web/js/nodes.js`、`web/js/shot_frame_video_generator.js` | 三条注入路径全部删除（后端之外的第二/三条路径） |

**总开关**：`config/constant.py` → `StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED`
（默认 `False`）。置 `True` 即恢复旧行为，是唯一的运行时回滚手段。

**为什么还要「主动清理」**：老 storyboard 的画面提示词是带着「构图倾向：」块落库的，
只停注入不清理的话，旧分镜重新生图时那块仍然生效——等于没下线。

### 阶段 2：前端表单下线

| 文件 | 改动 |
|---|---|
| `web/script_writer.html` | 世界设置表单的构图倾向输入框 + 详情展示行 |
| `web/js/script_writer.js` | 三处赋值（`showWorldViewer` / `showWorldEditor` / `collectWorldData`） |
| `web/js/script_writer_library.js` | 世界 JSON 写入时不再带该字段 |
| `web/video_workflow.html` + `web/js/workflow.js` | 画风弹窗的构图倾向输入框 + 读写 + 继承世界 |
| `web/js/world.js`、`web/js/state.js` | 继承世界画风时不再带构图倾向 |
| `web/js/storyboard/{state,render,events}.js` | 故事板 app 的全局风格弹窗只保留画风 |
| `web/i18n/locales/{zh-CN,en}/*.json` | 清理 `label_composition_preference` / `label_composition` / `style_composition_*` 等键 |

> ⚠️ **删 HTML 元素必须同时删赋值代码**：删掉 `#view-world-composition-preference`
> 却留着 `getElementById(...).textContent = ...`，`getElementById` 返回 `null` →
> `null.textContent` 抛 TypeError → 整个 `showWorldViewer` 中断。

### 阶段 3：后端 API / 模型 / 生成侧清理

| 层 | 位置 | 改动 |
|---|---|---|
| 模型 | `model/world.py`、`model/storyboard.py` | `to_dict()` 不再返回该字段；`create()` / `update()` 不再写该列；`CREATE_TABLE_SQL` 去掉该列；**ORM 属性保留为只读**（回滚开关的取值来源） |
| API | `api/storyboard.py` | `build_storyboard_defaults` 不再继承；智能体上下文模板去掉「构图倾向」行；`StoryboardImageAgentRunner` 去掉该参数 |
| API | `api/storyboard_conversion.py`、`api/script_writer.py`、`server.py` | 请求/响应模型与参数清理 |
| 智能体工具 | `script_writer_core/mcp_tool.py` | `read_world` / `update_world` 的字段与 schema 去掉该字段 |
| 智能体上下文 | `script_writer_core/file_manager.py` | 不再把构图倾向拼进上下文 |
| 导出 | `script_writer_core/world_docx.py` | 世界 Word 导出不再有「构图偏好」行 |
| 生成侧 | `script_writer_core/skills/plot-analyzer/SKILL.md` 等 8 个 SKILL.md | 不再采集 / 生成 / 检查构图倾向 |
| 宫格提示词 | `script_writer_core/mcp_tool.py` | `global_visual_guidance` 只允许 `image_style` / `application_rule` |

### 阶段 4（未做）：DB 删列

`world.composition_preference` 与 `storyboard.composition_preference` 两列**保留**，
113 个世界的历史数据仍在。

- 不可逆：数据消失后 `downgrade` 只能加回列、加不回数据。
- 存在证据缺口：第 4 轮只测了「有 3D 构图指令」的场景，纯文生图 / 社区版（无导演台）
  / 未开 3D 的故事板没有测过——那些镜头没有构图指令，构图倾向曾是唯一的构图指导。
- 观察到非 3D 镜头质量下降时，列和数据都还在，可以直接恢复。

## 4. 回滚

| 场景 | 操作 |
|---|---|
| 只想恢复提示词注入（推荐） | `config/constant.py` 把 `COMPOSITION_PREFERENCE_SUFFIX_ENABLED` 置 `True` → 重启 |
| 恢复全部功能 | `git revert` 本次提交（DB 列与数据从未删除，revert 后原样可用） |
| 删列（阶段 4） | 需要新迁移脚本 `DROP COLUMN`；**禁止**对存量库执行 `alembic stamp` |

## 5. 已知边界

- `enterprise/` 目录**不在 git 跟踪内**（`.gitignore` 第 33 行），本次未改。
  其中 `enterprise/services/storyboard_quality_sequence/prompt_policy.py` 的
  `global_visual_guidance()` 读 `storyboard.get("composition_preference")`——
  阶段 3 把该字段从 `Storyboard.to_dict()` 移除后，这里自然取不到值，
  宫格提示词不再带构图倾向，无需改 enterprise 代码。
  同文件的 `rewriter_instruction()` 文案里仍提到 `composition_preference`
  （只是「不要复制到单格」的约束），属无害残留。
- 存量 world.json 文件里仍有 `composition_preference` 字段；`file_manager.py`
  不再把它拼进智能体上下文，`mcp_tool.update_world` 也不再写它。
- `api/script_writer.py` 的画风识别链路仍保留「模型若回了 composition_preference
  一律丢弃」的守卫——那是防 LLM 多输出字段，与本字段是否下线无关。
