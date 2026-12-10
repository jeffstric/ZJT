# Storyboard Image Batch Sequence Modes

`auto-generate-missing-images` creates an orchestration batch for missing storyboard frame images. The orchestration batch controls ordering and dependencies, while each ready item still calls the existing `generate_image()` path. Auth and computing-power deduction therefore remain on the same path as manual frontend generation.

## Modes

- `speed`: submit all missing images up to `limit` without previous-frame references.
- `balanced`: default. **组间并发、组内串行依赖**：每个解析组内第一个就绪场景立即提交，同组后续场景必须等前一个场景出图后，把该结果作为 `source_image` 走 `image_edit` 提交；不同组之间互不等待、并发提交。注意这不是"全部并行提交"——同组内存在前后依赖链。写了 `three_scene_code` 的镜头不写 `dependency_scene_id`，不等前一镜，也不把前一镜成图附进参考图。同组没有机位的镜头仍按组内串行；它排在有机位镜头后面时，继续等待并引用那一镜。
- `quality`: enterprise-only for first-frame generation. When `StoryboardFeatureFlags.QUALITY_GRID_FIRST_FRAME_ENABLED` is enabled, ready scenes in the same parsed group (`storyboard_image_batch_item.group_key` / `prompt_json.source.group_id`) are submitted as 2x2 or 3x3 storyboard first-frame grids and then split back to each scene; `act_name` is display/fallback metadata and must not merge multiple parsed groups into one grid. The old global previous-frame chain is only the fallback path when this feature flag is disabled. 宫格终态失败（几何校验失败/超时/FAILED 等，`error_code=grid_first_frame_failed`）时，若 `StoryboardFeatureFlags.GRID_FIRST_FRAME_SINGLE_FALLBACK_ENABLED` 开启（默认），失败 item 会降级为**逐场景单图直出**（复用批任务锁定的模型快照与前一幕参考图，`extra_json.degraded_from_grid_to_single=True`），后续组照常推进；降级提交也失败才以 `grid_fallback_submit_failed` 收口并触发下游级联。详见 `docs/storyboard/storyboard_auto_missing_images.md` 的"宫格失败降级单图直出"一节。带 `three_scene_code` 的镜头同样不写 `dependency_scene_id`：不等空镜，人物图同时参考场景库照片和本镜 3D 截图。没有机位的镜头仍走整集前一镜链；前一镜若带机位，无 3D 镜头继续依赖它。速度模式不建依赖。

## Frontend Dialog Copy

When `storyboard.html` opens a storyboard without any scenes, the "generate from script" dialog shows three user-facing modes. The dialog uses a two-column layout for model config and split options, followed by a full-width image generation mode section; it collapses to a single column on narrow screens. Each mode is a single clickable card that both explains and selects the mode (no separate button row). The currently selected mode card is visually highlighted. Switching a card only toggles the `active` class via `syncSequenceModeIntroCards()` and must not rebuild the modal, so `.gfs-body` keeps its scroll position. Other dialog controls that still call `rerenderModals()` restore `.gfs-body` scroll inside `syncModals()`. `quality` remains enterprise-only in the existing click handling.

- 速度模式 (`speed`): 快速拆分剧本，适合草稿预览和方案试跑；标签：先出结果。
- 均衡模式 (`balanced`): 兼顾生成速度与分镜质量，质量与效率折中；标签：质量和效率折中。
- 效果模式 (`quality`): 为长篇连续叙事打造，锁定场景、光影与角色站位一致性，呈现影院级镜头质感；标签：影院级一致性。商业版专属，非商业版用户点击会提示购买。

## 前端视觉规范

三张模式卡片采用 A“柔和高级感”方案，保持统一结构并让 `quality`（影院级一致性）成为唯一视觉强调点：

- 卡片统一使用“标题行 → 描述 → 底部 meta 标签”结构和相同高度，避免标题、radio、标签因通用 `span` 规则形成多层胶囊。
- 每张卡片标题左侧保留 `.sequence-mode-radio`：未选中为空心圆，选中后用 4px 主色圆环表达状态；`balanced` / `speed` 使用产品主蓝，`quality` 使用暖金色。
- `balanced` / `speed` 使用浅灰白底 `#f8fafc`；普通选中态使用主蓝细边框与低透明度蓝底，不增加循环动画。
- `quality`（`.sequence-mode-intro-card--cinema`）使用淡金背景 `#fff8e7`、暖金边框 `#e6b94f` 和低强度阴影；标题行只保留简洁 `PRO` 徽章，底部保留“影院级一致性”标签。
- 已移除深紫黑背景、皇冠、渐变标题、脉冲发光和流光扫过，避免高级能力卡片与现有浅色弹框割裂。
- 社区版锁定态（`.sequence-mode-intro-card.is-locked`）保持完整可读性，在底部 meta 行显示锁图标和“商业版”。卡片仍可点击并沿用 `events.js` 的商业版提示与拦截逻辑，不写入 state、不持久化。

商业版门控的前后端约定保持不变：前端拦截（`events.js` + `state.js` 加载回退）与后端 `enterprise_only`（HTTP 403）双门控。视觉层仅增强表达，不改变门控语义。

Inserted scenes without parsed group metadata inherit the previous scene's group. If the first scene has no group metadata, it uses a temporary manual group.

Existing completed scenes participate in dependencies. If A1 already has a first frame and A2 is missing, A2 references A1 without regenerating A1. Existing running scenes also participate; dependent scenes wait until the selected asset has a result URL.

When a dependent scene uses the previous scene image, that previous image is appended after the scene's described reference images. This keeps prompt legends aligned: if the prompt says Image #1 is a character and Image #2 is a location, those images remain at the front of the image-edit queue, while the previous storyboard frame is an extra continuity reference at the tail. The previous-frame item is also described in the reference legend as `图N是前一分镜。` (no name after the colon), so the legend image numbers stay strictly aligned with the image-edit URL queue. If the previous-frame URL coincides with an existing role/prop/location reference, it is de-duplicated and not described twice.

## Existing asset policy (`existing_policy`)

`auto-generate-missing-images` 的 `existing_policy` 控制**已有生成结果的场景**如何处理。注意它只作用于补图阶段，与剧本拆分的 `scenes_exist`（故事板已有场景、拒绝重复拆分）无关：

- `skip`（默认）：已有 `result_url` 的场景跳过、不重生；已在运行中的场景复用其任务，依赖它的下游场景继续等待其结果。
- `regenerate`：清空旧资产重新生成。必须显式传 `scene_ids` 指定要重生的场景（未传会被拒绝），其余场景仍走 `skip` 逻辑。

`existing_policy` 与 `sequence_mode` 正交：`sequence_mode` 控制新图之间的提交顺序与依赖，`existing_policy` 控制已有图是否参与重生。

## CLI

```bash
python -m scripts.storyboard_agent_cli auto-generate-missing-images \
  --storyboard-id 10 \
  --user-id 1 \
  --auth-token "<auth_token>" \
  --asset-type first_frame \
  --limit 5 \
  --sequence-mode balanced
```

The command returns `batch_id`. Query it with:

```bash
python -m scripts.storyboard_agent_cli storyboard-image-batch-status \
  --batch-id <batch_id> \
  --user-id 1
```

## HTTP

```bash
curl -X POST "$BASE_URL/api/storyboard/10/auto-generate-missing-images" \
  -H "Authorization: Bearer <auth_token>" \
  -H "Content-Type: application/json" \
  -d '{"asset_type":"first_frame","mode":"auto","limit":5,"sequence_mode":"balanced"}'
```

```bash
curl "$BASE_URL/api/storyboard/image-batches/<batch_id>/status" \
  -H "Authorization: Bearer <auth_token>"
```

The response status includes `pending`, `running`, `completed`, `failed`, and `partial`.

## 失败项手动重试与跨标签页恢复

会话等待、排队位次和 `queue_state` 的完整说明见 `docs/storyboard/storyboard_auto_missing_images.md`。本节补充手动恢复入口：

- `POST /api/storyboard/image-batches/<batch_id>/retry`，可选 body `{"item_ids":[...]}`。接口使用当前登录会话鉴权，并校验批次归属。
- 重试只重置 `failed` item，不触碰 `pending/running/completed`；旧 `asset_id/ai_tool_id/project_ids/result_url` 与错误信息会清空，避免调度对账再次读到旧失败资产。
- `grid_fallback_submit_failed` 保留 `degraded_from_grid_to_single=True`，继续走单图兜底；`grid_first_frame_failed`、普通提交失败和依赖失败清除该标记，重新走正常宫格/单图主路径。
- 重试同时清除 job 的 `extra_json.session_waiting/session_waiting_since`，使批次重新进入 `list_active` 调度名额；若当前仍无有效会话，调度器会再次进入等待。返回体在 status 结构上增加 `retried_count`。
- 前端在批次终态且存在失败项时显示“重试失败图片 N 项”；`batchId` 同时写入 `sessionStorage` 与 `localStorage`（含 `userId`，换账号自动丢弃），新标签页/重开页面也可恢复。
- `multi_reference` 只阻止自动提交缺失首帧，不再阻止已有批次的状态恢复；恢复异常、轮询连续失败或长时间无进展都会给出可见提示。

## Script splitting behavior

The same `sequence_mode` is submitted when generating storyboard scenes from a script. `speed` and `balanced` retain the existing serial segment checkpoint path. Enterprise `quality` first asks the planning LLM for a schema v2 global physical-space contract, then generates up to three independent script segments concurrently. Segment boundaries remain semantic LLM decisions and every generated source segment is hard-limited to 1500 characters.

The quality planner and spatial validation implementation live under `enterprise/services/script_split_quality/`. Community builds reject `quality`; they do not import or contain the quality planning algorithm.
