# 4宫格图片生成逻辑（Agent 工具链路）

## 功能概述

本文档描述 AI Agent 通过 MCP 工具批量生成**角色/场景/道具 4宫格参考图**的后端链路。与前端分镜组的宫格生图（`docs/image/grid_image_generation.md`）不同，本链路面向 Agent 工作流：

- **输入**：4 个项目的名称 + 4 条提示词
- **输出**：1 张高分辨率 2x2 大图，后台自动切分为 4 张子图，分别写入对应 JSON 的 `reference_image` 字段
- **用途**：为世界观下的角色、场景、道具快速生成统一的参考图

**核心差异对比**：

| 维度 | Agent 4宫格（本文档） | 前端分镜组宫格（另见文档） |
|---|---|---|
| 入口 | MCP 工具函数（`generate_4grid_character_images` 等） | 前端按钮点击 |
| 目标 | 角色/场景/道具的 `reference_image` | 分镜节点的分镜图 |
| 切分后写入 | JSON 文件（`characters/xxx.json`） | 数据库节点数据 + 文件系统 |
| 状态查询 | `grid_image_tasks` 表轮询 | 前端 `pollVideoStatus` + `pollWorkflowNodeStatus` |

---

## 整体调用链路

```text
Agent (ToolExecutor)
    |
    v
generate_4grid_character_images / generate_4grid_location_images / generate_4grid_prop_images
    |
    v
generate_4grid_images                           -- 构建 2x2 JSON prompt
    |
    v
generate_text_to_image (requests.post)          -- 同步 HTTP 请求
    |
    v
POST /api/text-to-image (server.py)             -- 创建 AI 工具任务
    |
    v
返回 project_ids → 创建 grid_image_tasks 记录
    |
    v
APScheduler 每 10 秒轮询 (task/scheduler.py)
    |
    v
process_grid_image_tasks (task/grid_image_task.py)
    |
    v
GET /api/get-status/{ai_tool_id}
    |
    v
SUCCESS → 下载大图 → ImageGridSplitter 切分 2x2
    |
    v
分别 update_character_json / update_location_json / update_prop_json
    |
    v
更新 JSON 文件的 reference_image 字段
```

---

## MCP 工具函数层

### 0. 算力感知工具（新增）

**位置**：`script_writer_core/mcp_tool.py`

| 函数 | 说明 |
|---|---|
| `get_text_to_image_model_info` | 获取当前用户选中的生图模型信息：名称、算力、支持尺寸、是否支持宫格等 |
| `get_user_computing_power` | 查询用户剩余算力余额 |

这两个工具供 Agent 在生图前预估成本、检查余额，避免提交后因算力不足而失败。

### 1. 角色变体图生成函数

**位置**：`script_writer_core/mcp_tool.py`

| 函数 | item_type | 说明 |
|---|---|---|
| `generate_character_variant_image` | `7`（角色变体图） | 基于主参考图做图片编辑，生成指定造型/服装的三视角变体图 |

**与主图生成的关键差异**：
- **主图走文生图**（`generate_text_to_image` / 4宫格）；**变体图走图生图**（内部调用 `edit_image`，源图为角色 `reference_image`）
- 变体图写入角色的 `reference_images` 数组（而非 `reference_image` 字段）
- `item_name` 使用复合格式 `"角色名|变体标签"`（如 `"豆包|黑化形态"`）
- 前置条件：角色必须已存在且已有主参考图(reference_image)，且 URL 为 http/https
- 变体图不能使用4宫格/文生图批量生成，必须逐个调用，以保证脸部/身份一致性
- **绑定任务必须创建成功**：`edit_image` 在传入 `item_type=7` 时若 `grid_image_tasks` 写入失败会返回 `success=false`（避免图已生成却无回写）
- **回写解析**：`get_character_json` / `update_character_json` 通过 `resolve_character_file_path` 按文件名与 JSON 内 `name` 字段定位角色文件
- 完成后请**重新打开**角色编辑弹窗查看「多形象」列表（异步生成完成时前端不会自动刷新已打开的表单）

**调用链路**：
```text
generate_character_variant_image(character_name, variant_label, variant_prompt)
    |
    v
edit_image(
  prompt=variant_prompt,
  image_url=角色.reference_image,
  item_type=7,
  item_name="角色名|变体标签"
)
    |
    v
POST /api/image-edit → 创建 grid_image_tasks 记录 (item_type=7)
    |
    v
APScheduler 轮询 → SUCCESS → 下载图片
    |
    v
cron_task_manager: item_type==7 分支
    |
    v
解析 item_name → character_name + variant_label
    |
    v
追加 {id, label, url} 到角色 JSON 的 reference_images 数组
```

### 1.1 角色卡统一版式约束（2026-12-10 更新）

角色主参考图、角色四宫格和造型变体图统一采用以下单角色版式：

- 左侧约 1/4：清晰、无遮挡的头肩面部特写，是全图唯一显示清晰五官的区域。
- 右侧约 3/4：依次为正面、90 度侧面、背面全身图，服装、体型和身份一致，完整显示头部、发型轮廓、颈部、身体和脚部。
- 正面与侧面全身图必须保留完整头部，仅以平坦、均匀、不透明的中性纯灰色区域覆盖面部，遮住眼睛、鼻子和嘴巴；灰色区域无纹理、无五官细节，不得颈部裁切，不得使用马赛克、像素化、模糊、黑色横条或其他图案。
- 背面保留完整后脑但不显示五官，无需灰色覆盖。
- 使用干净的浅灰摄影棚背景，不增加其他人物、额外视角或装饰面板。

该约束不再只依赖 `character-image-designer` 技能文档。`script_writer_core/mcp_tool.py` 在生图入口通过 `_enforce_character_reference_layout` 自动追加 `CHARACTER_REFERENCE_LAYOUT_GUARD_TEXT`（常量位于 `config/constant.py`）：

| 生成方式 | 入口与类型 | 处理方式 |
|---|---|---|
| 角色主图 | `generate_text_to_image`，`item_type=1` | 在自由文本提示词末尾追加版式约束 |
| 角色四宫格文生图 | `generate_text_to_image`，`item_type=4` | 解析宫格 JSON，逐格追加到 `shots[].prompt_text` |
| 角色四宫格图生图 | `submit_grid_image_task`，`item_type=4` | 序列化宫格 JSON 前逐格追加 |
| 角色造型变体 | `edit_image`，`item_type=7` | 在编辑提示词末尾追加相同版式约束 |

约束追加是幂等的；入口会先通过 `_remove_legacy_character_layout_instructions` 移除旧版 `HEADLESS`、`cropped at the neck, no head`、马赛克等冲突指令，再追加新版灰色遮脸规则，避免新旧提示词同时生效。`placeholder` 名、`pure black background` 和纯黑占位提示词不会被修改。场景、道具、分镜宫格及通用生图均不受影响。提示词接近模型长度上限时不追加，避免超限。该机制约束生图模型的构图和灰色遮脸外观，不在生成后检测人脸或修改图片像素；最终画面仍需通过实际生图验收。

### 1.2 三个4宫格包装函数

**位置**：`script_writer_core/mcp_tool.py`

| 函数 | 行号 | item_type | 返回字段名 |
|---|---|---|---|
| `generate_4grid_character_images` | `:2829` | `4`（角色四宫格） | `characters` |
| `generate_4grid_location_images` | `:2862` | `5`（场景四宫格） | `locations` |
| `generate_4grid_prop_images` | `:2895` | `6`（道具四宫格） | `props` |

这三个函数是**完全一致的包装逻辑**：
- 验证 `item_names` 和 `prompts` 各为 4 个元素
- 调用 `generate_4grid_images`，传入对应 `item_type`
- 对返回结果做字段名转换（`items` → `characters`/`locations`/`props`）

### 2. generate_4grid_images（核心函数）

**位置**：`script_writer_core/mcp_tool.py:2705`

**关键逻辑**：
1. 参数校验：必须是 4 个名称 + 4 个提示词
2. **防覆盖检查**：遍历 4 个名称，若 JSON 中已有 `reference_image`，直接拒绝（`force_update_exist_image=False`）
   - 例外：名称为 `placeholder` 或 `pure black background` 时跳过检查
3. **构建 JSON prompt**：
   ```json
   {
     "grid_layout": "2x2",
     "grid_aspect_ratio": "16:9",
     "global_watermark": "",
     "shots": [
       {"shot_number": "Shot 1", "prompt_text": "..."},
       {"shot_number": "Shot 2", "prompt_text": "..."},
       {"shot_number": "Shot 3", "prompt_text": "..."},
       {"shot_number": "Shot 4", "prompt_text": "..."}
     ]
   }
   ```
4. 将 4 个名称用逗号拼接为 `combined_item_name`
5. 调用 `generate_text_to_image(is_grid=True, grid_size=GridConfig.SIZE_2X2, grid_layout="2x2", grid_item_names=item_names)`
   - 注意：`grid_size` / `grid_layout` 为数据库 NOT NULL 列，必须显式传入；
     漏传会导致 `None` 穿透到 INSERT，绕过 DB DEFAULT 与模型默认值，触发 `Column 'grid_size' cannot be null`。

> **兜底保障（2026-07 修复）**：`GridImageTasksModel.create`（`model/grid_image_tasks.py`）在构造 INSERT 前对
> `grid_size`/`grid_layout` 做了 `None` 兜底（缺省归一化为 `GridConfig.SIZE_2X2` / `'2x2'`，与 DB DEFAULT 一致）。
> 因此**所有上游路径**（普通单图 item_type=1/2/3、通用任务 item_type=0、宫格 item_type=4/5/6/8、图生图 edit_image）
> 均不再可能写入 NULL，上述报错在底层被彻底拦截。上游调用方仍应显式传参以保持语义清晰，但底层兜底确保即使漏传也不会报错。
> 安全性说明：对普通单图/通用任务兜底为 4 不影响行为——下游切图回写的权威开关是
> `ItemType.is_grid(item_type)`（仅 item_type=4/5/6/8 为宫格），`grid_size` 在非宫格路径上是不参与判断的死值，
> 且 4 本就是这些任务的历史既定值。

### 3. generate_text_to_image（底层生图函数）

**位置**：`script_writer_core/mcp_tool.py:2491`

**流程**：
1. 读取用户配置的生图模型 `task_id`（`_get_text_to_image_task_id`）
2. 校验 `auth_token`、`prompt`、`item_type`（必须是 1-6）
3. 单图类型（1/2/3）且非宫格时，打印警告提示建议使用 4宫格函数
4. 检查是否已有正在进行的任务（`is_item_generating`）
5. 检查是否已存在参考图（除非 `force_update_exist_image=True`）。该参数已在 MCP 工具 `inputSchema` 中暴露（默认 `false`），Agent 在用户确认后可传 `true` 覆盖单图；**4宫格工具不暴露、不支持该能力**
6. 获取 `comfyui_base_url_inner`（避免内网无法访问问题）
7. **确定 `image_size`**：
   - `is_grid=True`：取模型 `supported_sizes[-1]`（最大尺寸，如 4K/3K/2K）
   - Agent 指定 `image_size`：校验是否在 `supported_sizes` 中
   - 未指定且非宫格：不设置，使用模型默认尺寸
8. **计算预估算力**：通过 `get_computing_power_for_task(task_id, context={'resolution': image_size})`
9. **发起 HTTP 请求**：
   ```python
   request_data = {
       'prompt': prompt,
       'task_id': text_to_image_task_id,
       'aspect_ratio': aspect_ratio,
       'count': count,
       'user_id': user_id,
       'auth_token': auth_token,
       'image_size': ...  # 按上述逻辑确定
   }
   ```
10. 请求成功返回 `project_ids`，返回值包含 `computing_power_required`、`computing_power_total`、`image_size_used`
11. 若指定了 `item_type` 和 `item_name`，调用 `TaskManager.create_image_task` 创建后台任务
12. 请求失败（如算力不足）：解析错误信息，返回结构化的 `computing_power_required`、`computing_power_available`、`shortage`

**画幅（`aspect_ratio`）解析**：

- 非宫格：`_resolve_image_ratio_and_size_from_prefs` 按优先级解析——任务快照 `ratio`（故事板 `workflow_ratio` 等）> 世界图片偏好 `ratio` > 调用方传参（默认 `16:9`）。
- **资产参考图画幅锁定（2026-12-07）**：绑定到角色/场景/道具的图（`item_type` 1/2/3 单图、4/5/6 宫格、7 角色变体）在解析之后由 `_lock_asset_reference_ratio` **强制回 `16:9`**（常量 `ASSET_REFERENCE_IMAGE_ASPECT_RATIO`），上面的快照/偏好/LLM 传参对其一律不生效——即使故事板是竖屏，资产参考图仍是 16:9 横屏。原请求画幅不是 16:9 的自由文本提示词会追加一句横向构图声明（`ASSET_REFERENCE_LANDSCAPE_GUARD_TEXT`，幂等；宫格 JSON 提示词不追加；原提示词过长时不追加）。
- 同一锁定也作用于 `edit_image`（`item_type` 1/2/3/7）、`submit_grid_image_task`（`item_type` 4/5/6，含 i2i 分支）和 `generate_character_variant_image`（经 `edit_image`，`item_type=7`）。
- **不受影响**：分镜首帧/空镜底图宫格（`item_type` 8/9）与不绑定 item 的通用生图（营销、故事板对话改图等）仍跟随故事板画幅/界面偏好。
- 事故背景：竖屏短剧世界里，PM 在给场景设计师的任务描述里写了「构图：竖屏 9:16」，设计师显式传 `aspect_ratio=9:16`，场景参考图出成竖图（world 286 / project 14903）。提示词层的配套约束见 `location-prop-image-designer` / `character-image-designer` / `script-orchestrator` 三个技能文档；回归测试 `tests/script_writer_core/test_mcp_tool_asset_reference_ratio_lock.py`。

---

## HTTP 请求与认证

| 项目 | 说明 |
|---|---|
| HTTP 库 | `requests`（**同步调用**） |
| Method | `POST` |
| URL | `{comfyui_base_url_inner}/api/text-to-image` |
| 请求格式 | `Form` 表单（`data=`，非 `json=`） |
| 超时 | 30 秒 |

### 请求参数

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `prompt` | str | 是 | 图片描述，4宫格时为 JSON 字符串 |
| `task_id` | int | 是 | 生图模型配置 ID |
| `aspect_ratio` | str | 否 | 默认 `"16:9"`；绑定资产（`item_type` 1-7）时强制 `16:9`，其他值不生效 |
| `count` | int | 否 | 默认 `1` |
| `user_id` | str | 是 | 用户 ID |
| `auth_token` | str | 是 | 认证令牌 |
| `image_size` | str | 否 | 4宫格时自动传入模型最大尺寸；单图时可由 Agent 指定（如 `"1K"`/`"2K"`/`"3K"`/`"4K"`） |

### auth_token 流转

```text
前端传入 → ChatSession 存储 → Agent 执行工具时传入
    → MCP Tool 作为 Form 参数 → 后端 /api/text-to-image
    → 存入 grid_image_tasks 表 → 轮询时作为 query param 调用 /api/get-status
```

**⚠️ 注意**：`generate_text_to_image` 在异步上下文中使用 `requests.post` 同步请求，会阻塞事件循环。这是当前已知实现，后续改造需重点优化。

---

## 后端接口处理

### POST /api/text-to-image

**位置**：`server.py`

**关键参数**（FastAPI Form）：
- `prompt`, `task_id`, `aspect_ratio`, `image_size`, `count`, `user_id`, `auth_token`

**处理流程**：
1. 通过 `UnifiedConfigRegistry.get_by_id(task_id)` 获取模型配置
2. 验证任务分类为 `TEXT_TO_IMAGE`
3. 算力检查与扣除
4. 创建数据库记录：`AIToolsModel.create`、`TasksModel.create`
5. 返回 `{"project_ids": [...]}`

### GET /api/get-status/{ai_tool_id}

**用途**：后台调度器轮询查询任务状态

**请求**：
```
GET {comfyui_base_url}/api/get-status/{ai_tool_id}?auth_token={auth_token}
```

**响应关键字段**：
```json
{
  "tasks": [
    {
      "status": "SUCCESS" | "FAILED",
      "results": [{"file_url": "..."}]
    }
  ]
}
```

---

## 任务系统

### 数据库表：grid_image_tasks

**模型文件**：`model/grid_image_tasks.py`
**迁移文件**：`alembic/versions/20260325_094948_create_grid_image_tasks_table.py`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | 主键 |
| `task_key` | varchar(255) | 唯一键：`{user_id}_{item_type}_{item_name}` |
| `project_id` | varchar(100) | ComfyUI 返回的任务 ID |
| `item_type` | tinyint | `4`=角色四宫格, `5`=场景四宫格, `6`=道具四宫格 |
| `item_name` | varchar(255) | 逗号分隔的 4 个名称 |
| `user_id` / `world_id` | varchar | 用户/世界观 ID |
| `comfyui_base_url` | varchar(500) | ComfyUI 服务地址 |
| `auth_token` | varchar(500) | 认证令牌 |
| `status` | tinyint | `0`=队列中, `1`=处理中, `2`=完成, `-1`=失败, `-2`=超时, `-3`=取消, `-4`=下载失败 |
| `try_count` / `max_attempts` | int | 尝试次数 / 最大尝试次数（默认 120，见 `GridConfig.MAX_ATTEMPTS`） |
| `result_url` | varchar(1000) | 结果图片 URL |
| `local_file_path` | varchar(1000) | 本地文件路径 |
| `update_success` | tinyint | 是否成功更新到 item |
| `created_at` / `updated_at` / `completed_at` / `failed_at` | datetime | 时间戳 |

### 状态机

```
QUEUED (0) → PROCESSING (1)
                  |
      ┌──────────┼──────────┐
      v          v          v
  COMPLETED   FAILED    TIMEOUT
    (2)        (-1)      (-2)
```

### 僵死任务心跳检测（2026-11-30，2026-12-04 加固）

scheduler 每轮轮询都会对取出的任务做 `increment_try_count` 条件 CAS
（`task_key` + `status IN (QUEUED,PROCESSING)` + 快照 `updated_at` + 快照
`try_count`），CAS 命中才刷新 `updated_at` 作为心跳、继续发上游请求；
CAS=0 说明任务已被其他进程刷新或终态化，本轮直接跳过（不发请求、不做
任何下游联动）。若 `updated_at` 冻结超过
`GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS`（默认 1800 秒），说明轮询链
已断（scheduler 重启丢任务/进程卡死/任务行沦为孤儿），继续占着「生成中」
互斥只会把重新提交永久挡在门外（真机事故：任务 `2_309门前` 卡在
running、`update_time` 冻结，用户重提被拒「该项目正在生成图片中」）。

落锤统一走单行原子 CAS `GridImageTasksModel.mark_stale_task_if_frozen`
（`status=PROCESSING` + 原 `updated_at` + 原 `try_count` + `updated_at`
冻结超阈值才 UPDATE，affected=1 才算标记成功），SELECT 到 UPDATE 之间被
心跳刷新/终态化的任务不会被误杀。**只处理 PROCESSING**：QUEUED 是
「排队待轮询」的正常状态（公平轮询保证有限轮次内被调度接管），老 QUEUED
不误杀。

两处自愈：

- **提交侧**：`TaskManager.is_item_generating` 发现 PROCESSING 任务心跳
  冻结时，先 CAS 落锤 TIMEOUT（同步状态文件）再返回 `False` 放行重新提交；
  CAS 未命中时重读一次——已终态放行，仍活跃（刚被其他进程心跳刷新）则
  拒绝重复提交；
- **调度侧**：`task/grid_image_task.py::process_grid_image_tasks` 每轮开头调用
  `GridImageTasksModel.mark_stale_processing_tasks` 扫描候选并逐行 CAS 落锤，
  仅对落锤成功的任务联动状态文件、分镜 batch item 失败回写、角色变体
  pending 清理。

### 公平轮询（2026-12-04）

`get_pending_tasks` 按 `updated_at ASC, id ASC` 排序取前 50：成功心跳刷新
`updated_at` 后任务排到队尾，等待最久的任务优先被轮询。修复前按
`created_at ASC` 排序，前 50 个任务每轮刷新 `updated_at` 仍稳居队首，
第 51+ 个积压任务永远轮不到（饿死）。

### 任务创建

**位置**：`script_writer_core/mcp_tool.py:2641`

`generate_text_to_image` 在获得 `project_ids` 后，调用：
```python
task_manager.create_image_task(
    project_id=project_ids[0],
    item_type=item_type,
    item_name=item_name,
    comfyui_base_url=comfyui_base_url,
    auth_token=auth_token,
    user_id=user_id,
    world_id=world_id
)
```

实现位于 `script_writer_core/cron_task_manager.py`（`TaskManager` 类）。

---

## 调度器与轮询

### 调度器配置

**位置**：`task/scheduler.py:295`

使用 APScheduler `BackgroundScheduler`，每隔 **10 秒**执行一次：

```python
scheduler.add_job(
    func=process_grid_image_tasks,
    trigger=IntervalTrigger(seconds=10),
    id='process_grid_image_tasks',
    max_instances=1,
    coalesce=True
)
```

调度器通过文件锁（`scheduler.lock`）保证多进程下仅有一个实例运行。

### 任务处理器

**位置**：`task/grid_image_task.py:280`

`process_grid_image_tasks(app)` 的核心逻辑：

1. 从数据库获取 `status IN (0, 1)` 的待处理任务（按 `updated_at ASC, id ASC`
   公平排序，上限 50）
2. 对每个任务：
   - `increment_try_count` 条件 CAS 心跳：CAS=1 才 `try_count += 1` 继续；
     CAS=0（任务已被刷新/终态化）跳过本轮，不发上游请求
   - 若 `try_count > max_attempts`（默认 120，约 20 分钟，见 `GridConfig.MAX_ATTEMPTS`），标记为 `TIMEOUT`
   - 第一次尝试时更新状态为 `PROCESSING`
   - 发送 HTTP GET 查询 `/api/get-status/{ai_tool_id}?auth_token={auth_token}`
   - **SUCCESS** → 调用 `_handle_task_success(task, comfyui_task_data)`
   - **FAILED** → 记录 `reason`，更新为 `FAILED`
   - 网络异常（`requests.RequestException`）→ **不更新状态**，下次轮询继续重试
3. 清理 7 天前的已完成/失败任务

### 成功处理逻辑

**位置**：`task/grid_image_task.py:123`

`_handle_task_success`：
1. 从 `results[0].file_url` 获取图片地址
2. **下载图片**：`_download_and_store_image`
   - 若 `image.enable_download=True`，下载到本地；否则直接使用远程 URL
   - 4宫格类型（4/5/6）强制下载逻辑已存在
   - 原始大图存入 `upload/{character|location|props}/temp`
3. **4宫格切分**：
   - 解析 `item_name` 为 4 个名称
   - 调用 `ImageGridSplitter.split_2x2_grid`
   - 子图保存到 `upload/{character|location|props}/pic`
   - 文件名使用 UUID
4. **更新 JSON**：
   - 依次调用 `mcp_tool.update_character_json` / `update_location_json` / `update_prop_json`
   - 为每个项目写入 `reference_image` 字段
5. 更新数据库状态为 `COMPLETED`
6. 同步状态到文件系统：`{user_id}/{world_id}/task_status/task_status.json`

---

## 图片下载与 4宫格切分

### 下载与存储

**位置**：`task/grid_image_task.py:21`

`_download_and_store_image(file_url, item_type, comfyui_base_url)`：

| item_type | 临时目录（原始大图） |
|---|---|
| `4`（角色四宫格） | `upload/character/temp` |
| `5`（场景四宫格） | `upload/location/temp` |
| `6`（道具四宫格） | `upload/props/temp` |

- 支持本地路径和远程 URL 两种来源
- 本地路径会做安全校验（禁止 `..`、限制在项目根目录内）

### 4宫格切分

**位置**：`script_writer_core/image_grid_splitter.py:14`

`ImageGridSplitter.split_2x2_grid(grid_image_path, output_dir, output_names, output_format)`：

- 使用 PIL 打开大图
- 按宽高各半切分为 4 个子图
- 顺序：**左上（Shot 1）、右上（Shot 2）、左下（Shot 3）、右下（Shot 4）**
- 子图保存为 PNG 格式
- 返回切分后的 4 个文件路径列表

```python
regions = [
    (0, 0, sub_width, sub_height),              # 左上 (Shot 1)
    (sub_width, 0, width, sub_height),          # 右上 (Shot 2)
    (0, sub_height, sub_width, height),         # 左下 (Shot 3)
    (sub_width, sub_height, width, height)      # 右下 (Shot 4)
]
```

---

## 驱动与模型

### 驱动架构

- **基类**：`task/visual_drivers/base_video_driver.py` — `BaseVideoDriver`
- **工厂**：`task/visual_drivers/driver_factory.py` — `VideoDriverFactory`
- **注册位置**：`config/unified_config.py`

### 支持宫格生图的模型

以下模型配置中 `supports_grid_image=True`：

| 模型名称 | task_id | 供应商 | 驱动类 | 同步/异步 |
|---|---|---|---|---|
| nano-banana-Pro (Gemini 3 Pro) | 7 | 多米 | `GeminiDuomiV1Driver` | 异步（需轮询） |
| nano-banana-2 (Gemini 3.1 Flash) | 17 | 多米 | `GeminiDuomiV1Driver` | 异步（需轮询） |
| nano-banana-2.1 | 51 | 多米 | `GeminiDuomiV1Driver` | 异步（需轮询） |
| Seedream 5.0 | 16 | 火山引擎 | `Seedream5VolcengineV1Driver` | 同步 |
| Seedream 4.5 | 18 | 火山引擎 | `Seedream5VolcengineV1Driver` | 同步 |
| GPT Image 2 | 25/26 | 多米/聚合 | `GptImageDuomiV1Driver` | 视站点而定 |

**驱动差异**：
- **Gemini**：异步 API，提交后返回 `task_id`，需通过 `check_status` 轮询
- **Seedream**：同步 API，一次请求直接返回图片 URL
- **GPT Image 2**：根据具体站点配置，可能同步或异步

4宫格生图通过 `is_grid=True` 自动传入 `image_size` 为模型支持的最大尺寸（如 4K/3K/2K，取决于所选模型），确保大图有足够分辨率供切分。

---

## 类型常量

**位置**：`script_writer_core/constant.py:7`

```python
class ItemType:
    CHARACTER = 1       # 角色
    LOCATION = 2        # 场景
    PROP = 3            # 道具
    CHARACTER_GRID = 4  # 角色四宫格
    LOCATION_GRID = 5   # 场景四宫格
    PROP_GRID = 6       # 道具四宫格
    CHARACTER_VARIANT = 7  # 角色变体图

    GRID_MAP = {
        4: {'name': 'character_grid', 'name_cn': '角色四宫格', 'base_type': 1},
        5: {'name': 'location_grid', 'name_cn': '场景四宫格', 'base_type': 2},
        6: {'name': 'prop_grid',   'name_cn': '道具四宫格', 'base_type': 3},
    }
```

`base_type` 用于映射宫格类型到单图类型，以便在 `_handle_task_success` 中调用对应的 `update_xxx_json`。

---

## 任务状态查询

### get_task_status

**位置**：`script_writer_core/mcp_tool.py:93`

```python
def get_task_status(user_id, world_id, auth_token, item_type, item_name)
```

**⚠️ 重要限制**：该函数仅支持**单图生成任务**（`generate_text_to_image` 生成单张角色/场景/道具图）的状态查询，**不支持 4宫格任务查询**。

**原理**：
- 读取文件系统状态：`{user_id}/{world_id}/task_status/task_status.json`
- 查找指定 `item_type` + `item_name` 的状态记录

4宫格任务的状态需直接查询 `grid_image_tasks` 表，或通过观察 JSON 文件中 `reference_image` 字段是否被更新来判断。

---

## 自动重试机制

### 概述

宫格生图支持两级重试机制：

1. **实现方切换**（企业版）：当一个实现方（供应商）失败时，自动尝试下一个可用实现方。复用 `visual_task.py` 的 enterprise retry pipeline（`retry_handler.py` → `implementation_retry_driver.py`），无需额外配置。
2. **任务重试**（兜底）：当所有实现方都失败后，`process_grid_image_tasks` 自动创建新的 ai_tools 重新提交，直到达到最大重试次数。

### 重试流程

```
ai_tools 失败
    ↓
visual_task.py: _check_task_status → _handle_task_failure → enterprise handler
    ↓ 有替代实现方?
YES → 创建 before_finish pipeline steps
    → ai_tools.status = WAITING_BEFORE_FINISH
    → implementation_retry_driver 切换实现方
    → ai_tools.status = PENDING → 重新提交
    ↓
grid_image_task.py 轮询 → 检测到 WAITING_BEFORE_FINISH → 跳过（避免竞争）
    ↓ 新实现方成功
grid_image_task.py 轮询到 SUCCESS → 更新 JSON 文件
    ↓ 所有实现方都失败
_handle_task_failure 直接标记 FAILED + 退费
    ↓
grid_image_task.py 检测到 FAILED（非 WAITING_BEFORE_FINISH）
    ↓ retry_count < max_retries 且 prompt/task_config_id 存在?
YES → _resubmit_image_request → POST /api/text-to-image → 新建 ai_tools（扣费）
    → grid_image_tasks.reset_for_retry(new_project_id)
    → 继续监控新 ai_tools
    ↓ NO
grid_image_tasks 标记为终态 FAILED
```

### 两个调度器的竞争处理

`visual_task.py`（每5秒）和 `grid_image_task.py`（每10秒）都轮询同一任务。当任务 FAILED 时：
- `visual_task.py` 先检测到 → 触发 enterprise retry → `ai_tools.status = WAITING_BEFORE_FINISH`
- `grid_image_task.py` 后检测到 → 检查 `ai_tools.status == WAITING_BEFORE_FINISH` → 跳过处理

### 数据库字段（迁移：`no_93_20260604_add_image_auto_retry.py`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `prompt` | text | 生图提示词（用于重试时重新提交） |
| `task_config_id` | varchar(100) | 生图模型配置 ID |
| `aspect_ratio` | varchar(20) | 图片宽高比 |
| `image_size` | varchar(20) | 图片尺寸 |
| `is_grid` | tinyint | 是否为宫格生成（0/1） |
| `retry_count` | int | 已重试次数（默认 0） |
| `max_retries` | int | 最大重试次数（默认 0=不重试） |

### 相关代码

| 文件 | 函数/方法 | 说明 |
|---|---|---|
| `enterprise/task/retry_handler.py` | `handle_failure_with_retry` | 企业版失败处理器，创建 before_finish 重试步骤 |
| `task/pipeline_drivers/implementation_retry_driver.py` | `execute` | 切换实现方并重置 ai_tools 状态 |
| `task/grid_image_task.py` | `_resubmit_image_request` | 调用 `/api/text-to-image` 创建新 ai_tools（兜底重试） |
| `task/grid_image_task.py` | `process_grid_image_tasks` | 检测 FAILED 并触发重试；检测 WAITING_BEFORE_FINISH 时跳过 |
| `model/grid_image_tasks.py` | `reset_for_retry` | 重置任务状态、更新 project_id |
| `task/visual_task.py` | `_handle_task_failure` | 统一失败处理入口 |

---

## 注意事项与已知问题

1. **同步阻塞风险**：`generate_text_to_image` 使用 `requests.post` 同步发起 HTTP 请求。若该 MCP 工具在异步事件循环中被调用，会阻塞整个事件循环。这是后续改造的首要优化点。

2. **状态查询局限**：`get_task_status` 不支持 4宫格任务，Agent 无法通过现有工具查询 4宫格生成进度。

3. **覆盖保护**：4宫格入口中 `force_update_exist_image` 固定为 `False`，**多宫格不支持强制覆盖**。若 4 个项目中任意一个已有 `reference_image`，整个请求会被拒绝。人工确认后须走单图接口 `generate_text_to_image(..., force_update_exist_image=true)` 逐个覆盖；该参数已暴露在 MCP `inputSchema` 中供 Agent 调用。

4. **占位符跳过**：名称为 `placeholder` 或 `pure black background` 的项目在覆盖检查中被跳过，允许后续替换。

5. **图片下载配置**：`image.enable_download` 默认关闭，但 4宫格类型强制启用下载（否则无法本地切分）。

6. **单进程调度**：`task/scheduler.py` 使用文件锁确保多进程部署时只有一个 scheduler 实例运行宫格任务轮询。

7. **Agent 算力感知**：Agent 在生图前应调用 `get_text_to_image_model_info` 和 `get_user_computing_power` 预估成本。生成成功后返回值包含 `computing_power_required` 和 `computing_power_total`；算力不足时返回结构化的 `shortage` 信息。

8. **模型动态切换**：用户可在前端切换生图模型（如 GPT Image 2 → Seedream 5.0），不同模型的算力价格和支持尺寸不同。Agent 对话中切换后 **下一条消息新建的 `agent_tasks`** 写入新的 `generation_snapshots`；工具执行优先读任务快照（`scoped_media_generation_snapshots`），而非运行中任务的 live 偏好。script_writer 发送任务时应携带 `image_preferences.task_id`，后端另以 `chat_sessions.text_to_image_model_id` 作会话草稿回退。

9. **宫格切分污染（质检闭环）**：生图模型偶发不规整宫格（角色跨格、一格混入两个角色、边缘裁切），切分后单个资产的 `reference_image` 会是污染图。几何校验 `validate_grid_image` 只能拦"整图不是 N×N 网格"，拦不住"格内内容错位"。质检闭环见下节。

---

## 宫格切分污染检测与坏图清理（2026-08-30）

### 问题

4宫格大图本身可能不规整（例：一格内出现双人互动、面部特写与三视角不是同一角色、人物贴边被裁切）。切分后这些坏图被当作正常资产写入 `reference_image`，后续视频制作会把"角色A的图片"用作"角色B"，导致角色资产完全错误。

### 质检闭环设计

检查动作放在 **asset-readiness-checker（资产就绪检查专家）**，新增为「五步检查法」的第三步（见 `script_writer_core/skills/asset-readiness-checker/SKILL.md`）：

1. **看图**：对每个 `reference_image` 非空的资产调用 MCP 工具 `fetch_image_as_base64(image_url=...)`，图片经 `expert_agent.py` 的多模态注入机制以 user 消息进入对话，专家（须为 VL 模型）直接目检。
2. **判定**：单一角色（面部特写+三视角同一人）、无边缘裁切 → 合格；多角色混切 / 特写与三视图不同人 / 边缘残缺 / 占位黑格残留 → 污染。
3. **删除**：调用新工具 `delete_asset_reference_image(asset_type, name, reason)` 置空 `reference_image`，并在 JSON 中留 `reference_image_quality_log` 质检日志。
4. **重生成**：报告中列出「已删除坏图、待重新生成」清单，PM 智能体据专家路由表重新调用 `character-image-designer` / `location-prop-image-designer`（删除后资产回到缺图状态，4宫格入口的覆盖保护不再拦截，可直接批量重生成）。

### 关键实现点

| 环节 | 位置 | 说明 |
|---|---|---|
| 新 MCP 工具 | `script_writer_core/mcp_tool.py` `delete_asset_reference_image()` | 角色/场景/道具通用；只清空字段不删图片文件；DB 侧由用户「提交数据」统一同步 |
| 工具注册 | `agents/tool_executor.py`（tool_map + mcp_tool_names）、`mcp_tool.py`（MCP_TOOLS schema） | 自动注入 user_id/world_id/auth_token |
| VL 模型 | 用户级偏好 `user_preferences.pref_type='vl_model'`，默认 `deepseek-v4-flash-vision-exp`（`config/constant.py` `VL_MODEL_PREFERRED_DEFAULT`） | 画风识别「识别模型」下拉与资产检查专家**共用同一偏好**；解析顺序：用户偏好 → agents_config 默认（`use_config_model: true`）→ 用户会话模型（仅前两者均失效时，打 warning） |
| 降级 | 模型不支持视觉时跳过内容检查 | 报告注明「未验证，建议人工抽查」 |

---

## 相关文件清单

### 核心代码

| 文件 | 说明 |
|---|---|
| `script_writer_core/mcp_tool.py:2829` | `generate_4grid_character_images` |
| `script_writer_core/mcp_tool.py:2862` | `generate_4grid_location_images` |
| `script_writer_core/mcp_tool.py:2895` | `generate_4grid_prop_images` |
| `script_writer_core/mcp_tool.py:2705` | `generate_4grid_images`（核心函数） |
| `script_writer_core/mcp_tool.py:2491` | `generate_text_to_image`（底层生图） |
| `script_writer_core/mcp_tool.py` | `generate_character_variant_image`（角色变体图生成） |
| `script_writer_core/mcp_tool.py:93` | `get_task_status`（状态查询，不支持4宫格） |
| `script_writer_core/mcp_tool.py` | `get_text_to_image_model_info`（模型信息查询） |
| `script_writer_core/mcp_tool.py` | `get_user_computing_power`（用户算力余额查询） |
| `script_writer_core/agents/tool_executor.py` | 工具执行器，工具名到函数映射 |
| `script_writer_core/constant.py:7` | `ItemType` 常量定义 |
| `script_writer_core/image_grid_splitter.py:14` | `ImageGridSplitter` 切分工具 |
| `script_writer_core/cron_task_manager.py` | `TaskManager` 任务创建与管理 |

### 任务调度

| 文件 | 说明 |
|---|---|
| `task/scheduler.py:295` | APScheduler 配置，每 10 秒轮询宫格任务 |
| `task/grid_image_task.py:280` | `process_grid_image_tasks` 处理器 |
| `task/grid_image_task.py:123` | `_handle_task_success` 成功回调 |
| `task/grid_image_task.py:21` | `_download_and_store_image` 下载逻辑 |

### 后端接口

| 文件 | 说明 |
|---|---|
| `server.py` | `POST /api/text-to-image`、`GET /api/get-status/{ai_tool_id}` |
| `api/script_writer.py` | FastAPI Router，Agent 任务入口 |

### 数据模型

| 文件 | 说明 |
|---|---|
| `model/grid_image_tasks.py` | `GridImageTasksModel` 数据库模型 |
| `alembic/versions/20260325_094948_create_grid_image_tasks_table.py` | 迁移脚本 |

### 驱动与配置

| 文件 | 说明 |
|---|---|
| `config/unified_config.py` | 模型配置、算力、驱动映射 |
| `task/visual_drivers/base_video_driver.py` | 驱动基类 |
| `task/visual_drivers/driver_factory.py` | 驱动工厂 |
| `task/visual_drivers/gemini_duomi_v1_driver.py` | Gemini 驱动 |
| `task/visual_drivers/seedream_volcengine_v1_driver.py` | Seedream 驱动 |
| `task/visual_drivers/gpt_image_duomi_v1_driver.py` | GPT Image 2 驱动 |

---

## 更新记录

- **2026-05-06**：初版文档，整理 Agent 4宫格生图完整链路
- **2026-05-06**：新增算力感知工具（`get_text_to_image_model_info`、`get_user_computing_power`），更新 `generate_text_to_image` 支持 `image_size` 参数和算力返回，修正 "4k" 硬编码描述
- **2026-06-04**：新增自动重试机制文档；grid image 跳过 pipeline before_finish 重试，由 `process_grid_image_tasks` 独立管理
- **2026-06-08**：移除 grid image 跳过逻辑，宫格生图现在支持失败后自动切换实现方；增加两个调度器竞争处理说明
- **2026-08-03**：`generate_text_to_image` 的 MCP schema 补齐 `force_update_exist_image`；明确多宫格不支持 force，覆盖已有主图只能单图 + 用户确认
- **2026-08-30**：新增宫格切分污染检测与坏图清理闭环（`delete_asset_reference_image` 工具 + asset-readiness-checker VL 目检，详见对应章节）
- **2026-12-04**：宫格轮询僵死修复——`get_pending_tasks` 改 `updated_at ASC, id ASC` 公平排序；`increment_try_count` 改条件 CAS（同秒双心跳仅一方命中，CAS=0 不发上游请求）；僵死落锤统一为单行原子 CAS `mark_stale_task_if_frozen`，只处理 PROCESSING（老 QUEUED 不误杀），提交侧 CAS 失败重读后按真实状态放行/拒绝
