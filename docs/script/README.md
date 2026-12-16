# 剧本与分镜文档

本目录包含与剧本解析、分镜节点相关的功能文档。

## 剧本解析系统提示词（skill）

`llm/script_parser.py` 的 **system prompt** 已迁到技能文件，可在 AI 工具箱 → **技能配置** 中按用户自定义：

| 项 | 说明 |
|----|------|
| 默认文件 | `script_writer_core/skills/script-parser/SKILL.md` |
| skill 名 | `script-parser`（`ScriptParserConstants.SKILL_NAME`） |
| 加载方式 | `get_script_parser_system_prompt(user_id)`：用户 DB 自定义 → 文件系统默认 → 内置极简 FALLBACK |
| 调用透传 | 分段拆分引擎传入 `task.user_id`，使自定义对拆分生效 |
| 未迁出部分 | user prompt、条件开关文案、QC/分段动态块仍在 `script_parser.py` 内拼装 |

## 文档列表

| 文档 | 说明 |
|------|------|
| [script_auto_split_improvement.md](./script_auto_split_improvement.md) | 剧本节点自动拆分分镜功能改进 |
| [script_parser_incremental_split_design.md](./script_parser_incremental_split_design.md) | 模型语义分段、逐段拆分、断点续传与异步轮询设计 |
| [script_split_total_duration_control.md](./script_split_total_duration_control.md) | 总分镜时长控制：倍率×剧本估算时长限制分镜总时长（段级预算 + 合并归一化） |
| [script_split_pacing_single_frame_dialogue_token.md](./script_split_pacing_single_frame_dialogue_token.md) | 分镜密度随剧情权重（重点详拆/过渡快过）、首帧提示词单一画面防宫格守卫、台词内角色名不加【【】】及后处理兜底、手部动作预算制两层防护（拆分规则+生图肢体守卫；正则质检兜底已被否决勿再引入）、场景图无人空镜守卫（抽取禁人+SCENE_NO_PEOPLE_GUARD） |
| [script_split_field_roles.md](./script_split_field_roles.md) | description/action/scene_detail 三字段各司其职（核心事件/动作节拍/环境变化，严禁互相复述）与台词单处书写硬规则，含 bigram 重叠度量化验证 |
| [script_split_total_duration_control_test_plan.md](./script_split_total_duration_control_test_plan.md) | 总分镜时长控制测试文档（智能体移交版：L1~L4 分层步骤/验收标准/存量失败基线） |
| [shot_frame_references.md](./shot_frame_references.md) | 分镜节点引用显示功能（场景/道具/角色） |
| [auto_submit_feature.md](./auto_submit_feature.md) | 自动提交数据库功能（定时自动保存）与提交按钮环绕 Loading |
| [world_export_import.md](./world_export_import.md) | 世界导出与导入接口说明 |
| [world_soft_delete.md](./world_soft_delete.md) | 世界伪删除（隐藏）/ 恢复显示 |
| [character_matching.md](./character_matching.md) | 剧本解析角色匹配功能 |
| [character_voice_dimensions.md](./character_voice_dimensions.md) | 角色五维声音（对白身份指纹）：盖住名字也能认出谁在说话 |
| [script_language_sync.md](./script_language_sync.md) | 剧本节点语言联动功能 |
| [script_writer_sse_disconnect.md](./script_writer_sse_disconnect.md) | script_writer SSE 断线恢复；ask_user 选项点击不误清输入框 |
| [location_multi_angle_task.md](./location_multi_angle_task.md) | 场景多角度生图任务：状态机、提交失败重试与终态判定 |
| [../backend/reference_images_ownership.md](../backend/reference_images_ownership.md) | reference_images 字段所有权与桥接写入规则（提交入库 / 新会话同步按条目合并；暂存区 → DB 只经「提交入库」） |

## 剧本诊断日志开关

`logs/script_parser/` 下的详细诊断文件（prompt、原始响应、解析 JSON 等）默认**关闭**，
避免日常运行占满磁盘。排查拆分/规划/质检问题时，在 `config/constant.py` 中按需打开：

| 开关 | 作用 | 文件前缀 |
|------|------|----------|
| `ScriptParserConstants.DIAGNOSTIC_LOGGING_ENABLED` | 第二阶段 script_parser 解析诊断 | `script_parser_{timestamp}_*` |
| `ScriptSplitConstants.PLANNER_DIAGNOSTIC_LOGGING_ENABLED` | 第一阶段语义分段规划诊断 | `script_segment_planner_task_{task_id}_*` |
| `ScriptSplitQcConstants.DIAGNOSTIC_LOGGING_ENABLED` | 段级 QC 诊断 | `script_split_qc_task_{task_id}_*` |

三者默认均为 `False`；日志目录均可分别配置为对应 `*_LOG_DIR` 常量（默认 `logs/script_parser`）。

## 剧本语义小段规划日志

剧本拆分分为两个阶段：第一阶段先规划连续的语义小段，第二阶段才由
`script_parser.py` 把每个小段生成分镜 JSON。开启规划诊断开关后，日志位于：

```text
logs/script_parser/
```

调查指定任务时，按以下前缀查找：

```text
script_segment_planner_task_{task_id}_*
```

同一次尝试最多包含 `_01_anchors.json`、`_02_prompt.txt`、
`_03_raw_response.txt`、`_04_parsed_plan.json`、`_05_validation.json` 五个文件。
如果没有 `_04`，表示模型正文未成功解析为 JSON；查看 `_03` 的原始响应和 `_05` 的
错误摘要。如果 `_04` 存在但 `_05.passed=false`，表示 JSON 可解析，但没有通过 block
覆盖、顺序或连续性等业务校验。

## 资产完成状态检查 API

### 接口说明

**POST** `/api/check-assets-complete`

检查世界资产完成状态，用于从剧本资产页面跳转到制作工坊前的预检查。

### 请求参数

```json
{
  "world_id": 123
}
```

### 响应格式

```json
{
  "code": 0,
  "data": {
    "has_script": true,
    "character_count": 5,
    "character_image_count": 3,
    "location_count": 4,
    "location_image_count": 2,
    "missing_assets": [
      {"type": "characters", "items": ["角色名1", "角色名2"]},
      {"type": "locations", "items": ["场景名1"]},
      {"type": "props", "items": ["道具名1"]}
    ]
  }
}
```

### 检查项

1. **剧本检查**: 检查世界是否存在剧本，如果没有剧本则 `has_script` 为 `false`
2. **角色参考图**: 只要至少一个角色有参考图（`reference_image` 或 `reference_images`）即通过；仅当所有角色均无图时才列入 `missing_assets`
3. **场景参考图**: 只要至少一个场景有参考图（`reference_image` 或 `reference_images`）即通过；仅当所有场景均无图时才列入 `missing_assets`
4. **道具参考图**: 检查所有道具是否有 `reference_image`，缺图的道具列入 `missing_assets`
