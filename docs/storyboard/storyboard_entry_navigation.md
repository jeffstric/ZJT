# 故事板入口与文件夹列表

## 目标

将故事板作为短剧制作的独立入口接入平台：

- 首页 `web/index.html` 增加“故事板”入口，进入 `/storyboard-list`。
- 剧本智能体 `web/script_writer.html` 的剧本列表中，每个剧本条目增加“进入故事板”按钮。
- 一个剧本对应一个故事板文件夹，文件夹键为 `world_id + episode_number`。

## 页面与路由

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 故事板列表 | `GET /storyboard-list` | 文件夹格式展示剧本对应的故事板 |
| 故事板编辑器 | `GET /storyboard` | 打开或幂等创建某集故事板 |

新增文件：

- `web/storyboard_list.html`
- `web/css/storyboard_list.css`
- `web/js/storyboard_list.js`

## 聚合接口

`GET /api/storyboard/folders?world_id={optional}&scope={optional}&owner={optional}`

`scope` 不传时沿用原列表。管理员在列表页和编辑器集数面板里会显式传 `scope`。

| scope | 谁能用 | 结果 |
| --- | --- | --- |
| 不传 | 所有人 | 原列表。独立空间的故事板只含当前用户；剧本仍按世界聚合，不按 `script.user_id` 过滤。带 `world_id` 时校验世界查看权限。 |
| `mine` | 所有人 | 只看自己的已入库剧本和故事板。共享空间也同样只留当前用户。 |
| `all` | 仅管理员 | 全部用户。同一世界同一集按创建者拆开。非管理员回退为不传 scope。 |
| `user` | 仅管理员 | `owner` 为昵称、手机号或邮箱。手机号和邮箱精确匹配；昵称先精确，没有再按包含匹配。空输入返回「请输入昵称或账号」，没有匹配用户返回「未找到该用户」。 |

返回字段核心结构：

```json
{
  "success": true,
  "total": 1,
  "scope": "mine",
  "folders": [
    {
      "folder_key": "7:1",
      "world_id": 7,
      "world_name": "示例世界",
      "episode_number": 1,
      "script_id": 11,
      "script_title": "第一集",
      "storyboard_id": 31,
      "storyboard_title": "第一集故事板",
      "scene_count": 6,
      "status": "created",
      "owner_user_id": 14,
      "owner_nickname": "远方",
      "update_at": "2026-06-24T10:00:00"
    }
  ]
}
```

`owner_nickname` 取用户昵称，去空白后为空则显示「用户{id}」。前端用 `escapeHtml` 写入页面。

文件夹键：

- 不传 scope 或只看当前用户的故事板时，键是 `world_id:episode_number`。
- `scope=all` 或 `scope=user` 时，键是 `world_id:episode_number:owner_user_id`，避免不同用户的同一集并成一条。

状态规则（只看 `script` 表里的已入库行，不读剧本智能体暂存文件）：

- `created`：该文件夹键有已入库剧本，且已有故事板。
- `not_created`：该文件夹键有已入库剧本，故事板尚未创建。
- `orphan`：故事板存在，但同一世界同一集没有任何属主的已入库剧本（只在暂存区，或剧本已删除）。按创建者拆开时（`scope=all` / `scope=user`），故事板属主与剧本属主不同也能借助跨属主索引匹配到剧本，不会误判为 `orphan`。

同一文件夹键有多行入库剧本时，保留 `id` 最小的那一行。

查询范围：

- 请求带 `world_id`：只取该世界。不传 scope 时入口校验世界查看权限。`scope=all` / `scope=user` / `scope=mine` 按创建者过滤，不再用世界查看权限挡住管理员。
- 请求不带 `world_id`（列表页跨世界展示）：不传 scope 时，世界范围与世界列表一致。独立空间是当前用户的世界，含伪删除；共享空间是当前可见的全部世界。再取这些世界里的全部已入库剧本。故事板仍按原规则过滤（独立空间只看当前用户的故事板）。

列表页 `web/storyboard_list.html` 在卡片标题下展示 `owner_nickname`。管理员在文件夹上方看到三个范围：只看自己、查看全部、查看指定用户。指定用户可输入昵称、手机号或邮箱。普通用户不显示这组范围，请求也不带 `scope`。他人的故事板不显示删除按钮。管理员可以打开他人故事板查看；编辑和删除仍只允许创建者。

后端实现约束：

- 不新增数据库表，文件夹由 `world_id + episode_number` 临时聚合；按创建者拆开时再加 `owner_user_id`。
- 文件夹查询使用 `ScriptModel.list_for_folders`，只取 `id / world_id / user_id / title / episode_number / update_time / create_time`，不读正文，不按 100 条截断。指定用户时改走 `ScriptModel.list_for_owner_folders`。
- Web 接口内的同步 DB 查询必须使用 `asyncio.to_thread()` 包装，避免阻塞事件循环。
- 不通过 URL 传递 `auth_token`，前端从 `localStorage` 读取并通过 Header 发送。
- ~~`storyboard.composition_preference`~~：**构图倾向已于 2026-12-08 整体下线**，不再继承、不再进接口响应、不再拼进图片提示词（DB 列保留，见 `docs/storyboard/composition_preference_removal.md`）。
- `storyboard.version` 是主表版本字段，默认 `1`，用于后续故事板结构升级和兼容判断。
- `storyboard_scene`、`storyboard_dialogue`、`storyboard_dialogue_audio`、`storyboard_scene_asset` 表对应的实体和 CRUD 分别拆分到同名 model 文件；`model/storyboard.py` 只保留主表模型，并继续 re-export 这些子表模型以兼容旧导入。
- 故事板首次创建不再按段落自动拆分剧本；只有用户在空故事板弹框中确认后，才调用后端接口解析剧本并事务写入分镜/对话数据。

## 编辑器内切换集数

故事板编辑器 header 副标题中的「第 N 集」可点击，展开集数选择器：

1. 列表数据来自 `GET /api/storyboard/folders?world_id={当前世界}`（与列表页同源）。每条集数下面显示创建者昵称。
2. 管理员在面板顶部有同样的三个范围：只看自己、查看全部、查看指定用户。普通用户不显示范围按钮。
3. 点某一集：跳转  
   `/storyboard?world_id=…&episode_number=…&script_id?=…&id?=…&workflow_id?=…`  
   - 已有 `storyboard_id` 时带 `id` 直接打开。**URL 不再携带 `user_id`**：页面身份只取 `localStorage` 登录态，链接里的 `user_id` 是链接生成者的身份，转发给他人会触发后端 X-User-Id 一致性校验返回 401（`x_user_id_consistency_middleware`）。  
   - **无故事板**时不传 `id`，由 `bootstrap` → `POST /api/storyboard/create` **幂等 get-or-create** 新建后进入。  
4. 「其他集数」可输入任意正整数进入（列表中不存在也可），同样走 create 新建。同一集有多位创建者时，优先进入自己的故事板。  
5. 前端：`render.js` 集数按钮/面板，`events.js` `navigateToEpisode` / `ensureEpisodeFoldersLoaded`，`api.listStoryboardFolders`。

## 媒体导出

素材包 / 完整视频导出见 [storyboard_export.md](./storyboard_export.md)（zip/mp4 上传 CDN，返回 `download_url`）。

## 新建故事板标题（title）

`storyboard.title` 为库表字段（`VARCHAR(255)`），创建时写入：

| 优先级 | 来源 |
|--------|------|
| 1 | Body 显式非空 `title` |
| 2 | 关联剧本 `script.title`（`resolve_storyboard_script_id` 解析到的剧本） |
| 3 | 兜底 `第{episode_number}集故事板`（与前端 `buildStoryboardTitle` 一致） |

实现：`api/storyboard.py` → `resolve_storyboard_create_title` + `create_storyboard`。  
get-or-create 命中已有故事板时**不改** title。历史空 title 不自动回填。

## 入口行为

### 首页

`web/js/pages/list_page.js` 的 `handleStoryboardListClick()`：

1. 检查 `localStorage.auth_token` 和 `localStorage.user_id`。
2. 未登录提示登录。
3. 已登录跳转 `/storyboard-list`。

### 剧本列表

`openStoryboardFromScript(scriptId, episodeNumber)`：

1. 使用当前 `world_id` 和剧本 `episode_number` 定位文件夹。
2. 调用 `POST /api/check-assets-complete` 校验当前世界的资产图片：
   - 要求 `character_image_count > 0` 且 `location_image_count > 0`。
   - 若角色图或场景图为空，弹出 `alert` 提示用户先点击上方的「提交」按钮提交数据，并**阻止跳转**。
3. 校验通过后，如果能拿到 `script_id`，附加到 URL。
4. 跳转 `/storyboard?world_id=...&episode_number=...&script_id=...`；若已知故事板 ID，也会同时带 `id`。
5. 故事板页调用 `POST /api/storyboard/create` 幂等创建或打开。
6. 加载或创建成功后，前端通过 `history.replaceState` 将真实故事板 ID 写入地址栏 `id` 参数，并保留 `world_id`、`episode_number`、`script_id` 等原有参数。因此即使入口 URL 未带 `id`，页面就绪后复制、收藏或刷新得到的 URL 也能直接定位到该故事板。实现见 `web/js/storyboard/state.js` 的 `syncStoryboardIdToUrl`。

> `/api/check-assets-complete` 在原有 `has_script` / `missing_assets` 基础上，额外返回 `character_count`、`character_image_count`、`location_count`、`location_image_count`，供前端判断。

### 故事板编辑器

`web/storyboard.html` 左上角 `.header-logo` 使用 `data-route="storyboard-list"` 接入现有路由事件代理，点击后跳转 `/storyboard-list`，返回故事板列表页。

头部页签为「剧本策划 / 画布 / 故事板」，当前页签的文案键为 `btn_editor_mode`。

头部「画布」按钮（`data-route="canvas"`）：已关联画布（`state.workflowId`）直接跳 `/video-workflow?id=...`；未关联时调用 `POST /api/storyboard/{id}/to-workflow` 把当前故事板内容转换为画布后跳转（仅首次创建，见 `docs/storyboard/storyboard_workflow_conversion.md`）。画布顶栏另有「转故事板」按钮，走 `POST /api/storyboard/from-workflow` 反向增量同步。

### 空故事板生成分镜

进入 `web/storyboard.html` 后，如果当前故事板没有任何 `storyboard_scene`，前端会显示确认弹框（`renderGenerateFromScriptDialog`）：
如果用户在编辑器中删除了最后一个分镜，前端也会重新进入同一个拆分分镜弹框，方便直接从剧本重新生成分镜。

- 取消：关闭弹框，保留空故事板，用户仍可手动添加分镜。
- 确认：调用 `POST /api/storyboard/{storyboard_id}/generate-from-script`，由后端一次性完成剧本解析和数据落库。

弹框中可配置以下剧本拆分参数（与视频画布的剧本节点保持一致，选项会持久化到 UI 配置，刷新后保留）：

| 参数 | 控件 | 默认值 | 说明 |
|------|------|--------|------|
| `video_gen_mode` | 视频生成方式 | `first_last_frame` | `first_last_frame` 首帧生视频；`multi_reference` 参考生视频（不生分镜图，单镜尽量拉满模型时长） |
| `max_group_duration` / `max_shot_duration` | 单镜最长时长 | 模型 max | 随拆分弹窗所选视频模型 `supported_durations`；参考生时组上限与单镜上限相同 |
| `force_medium_shot` | 对话禁止全景 开关 | 开 | 对话镜头强制使用近景/中景，避免全景对话效果不佳 |
| `no_bg_music` | 不生成背景音乐 开关 | 开 | 不在任何字段（含场景与镜头描述）生成背景音乐/配乐内容，方便后期调音（2026-12-22 起 shot 级 `background_music` 已从拆分提示词退役） |
| `split_multi_dialogue` | 拆分多人对话镜头 开关 | 关 | 多人对话镜头按对话顺序拆成多个单人镜头，遵守 180 度轴线原则 |

> 这些参数在 `web/js/storyboard/state.js`（`maxGroupDuration`/`forceMediumShot`/`noBgMusic`/`splitMultiDialogue`）中维护，由 `events.js` 的 `generate-from-script-confirm` 读取后透传给后端。两套入口（视频画布剧本节点 / 故事板详情页弹框）共用同一个 `parse_script_to_shots` 后端逻辑。

前端 state（`state.js`）：`maxGroupDuration`/`forceMediumShot`/`noBgMusic`/`splitMultiDialogue`，通过 `serializeUiConfig`/`restoreUiConfig` 持久化（含取值合法性校验）。弹框渲染见 `render.js` 的 `renderScriptSplitOptions`，事件处理见 `events.js` 的 `generate-from-script-confirm` 与 `toggle-force-medium-shot` 等 action。

接口行为：

1. 后端校验故事板归属和编辑权限。
2. 如果故事板已存在分镜，返回 `409`，防止重复生成。
3. 根据 `storyboard.script_id` 或 `world_id + episode_number` 解析出剧本。
4. 调用 `llm.script_parser.parse_script_to_shots()`，复用视频画布的剧本拆分核心逻辑。
5. 将解析出的 `shot_groups[].shots[]` 转换为 `storyboard_scene`，将 `shot.dialogue[]` 转换为 `storyboard_dialogue`。
6. 使用 `StoryboardModel.create_scenes()` 在一个事务中写入所有分镜和对话，并更新 `storyboard.total_duration`。

字段映射：

- `shot.duration` → `storyboard_scene.duration`
- `shot.opening_frame_description` + `shot.scene_detail` → `prompt_json.scene_desc`
- `shot.camera_angle` + `shot.shot_type` → `prompt_json.perspective`
- `shot.description` + `shot.scene_detail` + `shot.action` + `shot.narrative_purpose` → `storyboard_scene.video_prompt`
- `dialogue.character_id` 通过解析结果中的 `character_db_id` 映射到 `storyboard_dialogue.character_id`

## 验证

相关测试：

- `tests/storyboard/test_storyboard_folders.py`
- `tests/storyboard/test_storyboard_generate_from_script.py`
- `tests/js/test_storyboard_list_static.js`
