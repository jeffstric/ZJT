# 场景顶视图（Scene Photo Top View）实现方案

> 交接文档 ｜ 2026-12-07 ｜ 需求来源：用户验收（任务 14925 / 14926 参考图差异排查）

## 0. 背景：为什么做这件事

排查「为什么任务 14926 生成分镜图时没有像 14925 那样传一张 3D 空间参考图」时发现，
14925（scene 2827）传了 4 张参考图、14926（scene 2825）只传了 3 张，差的是
**3D 俯视鸟瞰图**。

根因不是链路断裂，而是设计使然：鸟瞰图被做成了「|Δyaw| ≥ 90° 对面图镜专属」的
辅助信号——

- 前端 `web/js/storyboard/scene_plate_cache.js` 在服务端 `ensureScenePlate` 返回
  `not_needed` 时提前 `return`，导致后面的 `ensureShotTopViewUrl()` 根本不执行；
- 后端 `services/storyboard_agent_cli_service.py` 又把鸟瞰注入整段嵌在
  `if plate_override:` 里。

2825 的机位没有偏到场景基准的对面半圈，于是前后端双双跳过。

用户据此提出三条改动：

1. **3D 鸟瞰图必传**，无论是否对面机位；
2. 鸟瞰图**去掉蓝/红两个标记，只留绿色本镜机位标记，且绿点要足够显眼**；
3. **场景图仍要传，但不再传默认场景照片**，改传「由场景默认照片 AI 生成的顶视图」，
   生成方式极简——提示词就一句「我需要本图的顶视图」。

同时**停用对面图**（scene_plate）。

## 1. 目标态参考图清单（所有分镜统一，不再按机位分叉）

```
图1  3D空间构图（本镜机位视角）    prompt_json.three_shot_ref_image
图2  3D俯视鸟瞰（绿点=本镜机位）   prompt_json.shot_top_view_image    ← 必传
图3  场景顶视图（照片衍生）         location.reference_images[scene_photo_top_view]
图4+ 角色 / 道具 / 前一分镜
```

回退：场景顶视图未就绪 / 生成失败 → **场景项回退传默认场景照片**（不阻断生图）。

> 同属「照片衍生的场景参考图」的还有**场景宽幅环境参考图**（`source=scene_photo_wide`，
> 由默认照片生成 21:9 球面展开 equirectangular 风格全景、严格禁人物）：它**叠加**在场景顶视图之后、
> 只补陈设/材质/色调，不替换顶视图也不代表本镜透视与构图，详见 `docs/storyboard/spatial_prompt_design.md` §9。

## 2. 两种「俯视图」务必分清

| | 3D 俯视鸟瞰 | 场景顶视图（本方案） |
|---|---|---|
| 来源 | 前端按 `location.three_scene_code` 重放 WebGL 渲染 | 由场景**默认照片**经 `image_edit` AI 生成 |
| 语义 | **真实布局**（3D 世界代码是唯一真源） | 材质 / 陈设外观参考，布局靠 3D 鸟瞰 |
| 粒度 | 分镜级（每镜机位不同，绿标随镜变） | **location 级一张**（跨故事板共享） |
| 存储 | `prompt_json.shot_top_view_image = {url, camera, generated_at}` | `location.reference_images[source=scene_photo_top_view]` |
| 保鲜键 | `camera` 与代码最后一次 `setCamera` 一致 | `source_photo_url` 与当前 `location.reference_image` 一致 |
| 注入 | `build_shot_top_view_item` | `build_scene_photo_topview_item` |

⚠️ 命名上避开已被占用的 `shot_top_view` / `scene_top_view` / `top_view_url`
（前者是分镜级 3D 鸟瞰，后者是 `scene_plate_angle_cache.py` 里一个从未写入的死常量）。

## 3. 改动一：3D 鸟瞰图全镜必传

### 3.1 前端

- `web/js/storyboard/scene_plate_cache.js`：`runScenePlateEnsure` 把
  `await ensureShotTopViewUrl(sceneId)` **提到服务端 `not_needed` 判定之前**，
  返回值带上 `topviewUrl`（失败为空串，fail-open 不阻断）。
- `ensureScenePlatesQuiet` 统计新增 `topview` 计数。
- **批量补图路径**（2026-12-07 补齐，修复任务 15012）：
  `ensureShotTopViewUrl` 的唯一调用点原本在 `scene_plate_cache.js` 的
  `runScenePlateEnsure` 里，而该链只被 `events.js` 的**单镜生图**触发；
  `auto_missing_images.js` 只调 `ensureThreeShotRefImages`，从不进这条链 →
  `prompt_json.shot_top_view_image` 永远不存在 → 后端不注入鸟瞰。
  现在 `three_topview_capture.js` 新增批量版 `ensureShotTopViewUrls(scenes, {onProgress})`
  （与 `ensureThreeShotRefImages` 同构：逐镜串行、已有新鲜快照直接复用、单镜失败
  fail-open），在 `auto_missing_images.js` 里 `ensureThreeShotRefImages` 之后、
  `api.autoGenerateMissingImages(...)` 提交之前 `await` 调用。
  > ⚠️ **3D 鸟瞰只能前端 WebGL 渲染，后端无法生成、无法自愈**——这与场景顶视图
  > （后端 `edit_image` 就能生成，见 §5.3 C）不同。批量路径必须在提交前补齐。

### 3.2 后端

`services/storyboard_agent_cli_service.py` `generate_image`：
`build_shot_top_view_item` 从 `if plate_override:` 里**提出来**，与 `three_ref` 同级
成为独立注入分支（`insert_at = 1 if three_ref else 0`）。

保鲜契约不变：快照 `camera` 与代码最后一次 `setCamera` 不一致（用户改过机位未重渲）
时返回 `None`，宁可不传也不传错构图。**「必传」的前提是快照存在**——前端渲染失败
时仍然 fail-open 跳过。

### 3.3 prompt 说明段（必须）

「绿点 = 本镜机位」的语义原先靠 scene_plate 的「机位归属」隔离指令段传达，对面图
停用后该段不再生成。新增常驻说明段 `config/constant.py: SHOT_TOP_VIEW_USAGE_NOTE`，
由 `_append_reference_prompt_suffix` 在参考图含 `shot_top_view` 项时追加。

## 4. 改动二：鸟瞰图只留绿标 + 放大提亮

`web/js/storyboard/three_topview_capture.js`

### 4.1 只留绿标

`buildAnchorMarkers(THREE, default, opposite, shotCamera, options)`：
**传了 `shotCamera`（分镜级鸟瞰）→ 只画绿标**；没传（location 级鸟瞰，供对面图
t2i 建图参考）→ 保留蓝/红。

⚠️ 不要全局删蓝/红：`scene_plate_angle_cache.py` 的 `SCENE_PLATE_TOPVIEW_LEGEND`
明确写了「红色标记是本次成图要用的拍摄机位」，全局删会让那条 prompt 指向不存在的
标记（该路径随对面图停用而不再被调用，但代码保留）。

### 4.2 绿点放大 + 提亮

现状问题（已看图确认 `upload/storyboard/pic/20261207140657_3980118c.png`）：整图近白场景 +
浅底 `#eef1f6`，绿点淡到几乎看不见，蓝/红只剩两根细线、圆片基本被地面吃掉。

| 项 | 旧 | 新 |
|---|---|---|
| 圆片半径 | 固定 `0.5` | `shotMarkerRadius(maxSpan)` = `clamp(maxSpan × 0.04, 0.35, 2.5)` |
| 不透明度 | `0.85` | `1.0` |
| 深度 | 默认 `depthTest` | `depthTest: false` + `renderOrder: 999`（**发灰主因是被地板/家具遮挡**） |
| 描边 | 无 | 白色底环（半径 × `1.28`），白地板/深地板都醒目 |
| 朝向短线 | 宽 `0.12`、长 ≤ `1.2`、**从圆心起画** | 从**圆片边缘**起画、长 `min(norm − radius, maxSpan × 0.22)`、宽 `max(0.2, radius × 0.4)`、`renderOrder` 比圆片高 1 |
| 图例 | `绿=本镜机位；蓝/红=写实照片机位（仅材质）` | `绿=本镜机位（圆点=位置，短线=朝向）` |

`maxSpan = max(boxSize.x, boxSize.z)`，在 `renderTopViewImage` 里按内容包围盒算好
后透传。

> **⚠️ 2026-12-07 二次真机校准**（第一版 ratio 0.055 / MIN 0.9 / 短线从圆心起画）：
> 1. **圆片过大**：6.4m 的房间比例算出 0.35m，被下限抬到 0.9m → 直径占画幅 28%，
>    还把朝向短线整根盖住（短线 1.02m、圆片半径 0.9m，只露出 0.12m）。
>    现改为 ratio 0.04 / MIN 0.35 / MAX 2.5，圆片直径稳定在画幅 6%~11%
>    （vitest 有断言）。
> 2. **朝向看不出**：短线改为从**圆片边缘**起画，且 `renderOrder` 高于圆片 1
>    （原来两者同为 1000，绘制顺序不确定）。
> 3. **圆片被画幅裁切**：机位常站在内容包围盒之外（门口/走廊），取景时并入
>    机位水平位置 + 标记半径余量，避免绿点被边缘切掉一半。
> 4. **人偶不显示**：`ensureShotTopViewUrl` 原先优先走 `replayWorldCode`
>    （只重放 location 布景世界，**不含 `makeActor`**）并 `concealTopViewActors`。
>    那套口径是 2026-11-20 为「对面图 t2i 必须空场景」定的；对面图已停用，
>    分镜级鸟瞰是给生图看站位的，人偶必须显示。现改为 `replayToIndex`
>    （世界 ⊕ 段内增量链 ⊕ 本镜机位，含人偶）且不 conceal。
>    **location 级鸟瞰（`ensureTopViewUrl`）与 opposite 平视
>    （`ensureOppositeViewUrl`）保持 conceal**——对面图 t2i 的代码仍保留，仍需空场景。


### 4.3 后端文案同步

`build_plate_isolation_prompt` 去掉「蓝色/红色标记只是写实照片的拍摄机位」一句。
`services/shot_conformity/constants.py` 的 `CAPTION_TOP_VIEW` 本来就只提
绿标，无需改。

## 5. 改动三：场景顶视图（照片衍生）

### 5.1 数据契约

- `location.reference_images` 条目，`source = scene_photo_top_view`
  （常量在 `config/constant.py: StoryboardAutoGenerateConstants`）。
- 条目结构（`scene_photo_topview_record`）：
  `{url, label:"顶视图", ratio:"16:9", source, source_photo_url, generated_at}`。
- **保鲜键 `source_photo_url`**：与当前 `location.reference_image` 不一致即视为过期，
  读取侧返回 `None` 并重新触发生成（否则会把旧布局的材质带进新场景）。
- 合并 `merge_scene_photo_topview`：**只清自己的 source**，`scene_plate_t2i`、手传
  多角度图、迁移遗留条目一律保留（与 `merge_bucket_plate` 清所有画幅桶图不同）。
- ⚠️ `LocationModel.update` 是纯 `SET`、无原子 JSON 合并、无行锁（既有风险，沿用）。

### 5.2 生成

```python
edit_image(
    user_id=..., world_id=..., auth_token=...,
    prompt="我需要本图的顶视图",
    image_url=location.reference_image,
    aspect_ratio="16:9", count=1, image_size="1K",
    lock_ratio=True, lock_count=True,   # 防世界级偏好覆盖画幅/张数
)   # 不传 item_type：绑定资产会因已有 reference_image 短路，且回写会覆盖默认照片
```

落盘 `upload/location/topview/`，随后 merge 写回 `location.reference_images`。

### 5.3 三条触发路径

**A. 预生成（主路径，fire-and-forget）**
`schedule_auto_generate_photo_top_view(location_id, auth_token=)`，照
`location_world_generate.schedule_auto_generate_world` 范式（inflight set 防重入 +
semaphore 限并发 + 落库前复核触发条件）。挂载点：

- `server.py` `PATCH /api/locations/{id}`（保存含 `reference_image` / `reference_images`）
- `server.py` `POST /api/locations`（创建即带默认图）
- `api/script_writer.py` `submit-to-database`（剧本入库带默认照片的场景）

⚠️ `edit_image` 内部是同步 httpx，后台 worker 必须 `asyncio.to_thread` 包装
（AGENTS.md #1）；轮询与落库都带显式 `timeout=`（#9/#10）。

⚠️ **无事件循环时降级为 daemon 线程**（2026-12-07 修）：生图注入侧
`generate_image` 跑在 `asyncio.to_thread` 的 worker 线程里，
`asyncio.get_running_loop()` 抛 `RuntimeError`。最初实现只记日志跳过，导致批量
补图路径永远拿不到顶视图（真机任务 15012 日志：「当前线程没有事件循环，跳过」）。
现在改为起 `threading.Thread(daemon=True)` 跑 `generate_photo_top_view_sync`
（同步、自带 `PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS` 硬超时）。不用
`ThreadPoolExecutor`——AGENTS.md #10 禁止 `with` 上下文管理器形态
（退出时 `shutdown(wait=True)` 会让 `.result(timeout=)` 变假超时）。

**B. 生图前兜底（唯一兜底路径）**
`POST /api/storyboard/location/{location_id}/photo-top-view/ensure`（幂等三态
`ready` / `generating` / `disabled`）。前端 `web/js/storyboard/photo_topview_cache.js`
在 `events.js`（单镜生图）与 `auto_missing_images.js`（批量补图）两条链里都调，
`generating` 时短轮询最多 **180s**，超时放行。

> **⚠️ 等待预算 180s 的由来（2026-12-07 实测校准）**：单张 `edit_image` 从提交到
> 落库约 **155 秒**（20:19:43 提交 → 20:22:18 落库）。初版设 60s 必然超时 →
> 首次生图踩空（没有场景参考图、各分镜纹理不一致）。现 180s 留 25s 余量。
> 常量双端对齐：`config/constant.py: PHOTO_TOPVIEW_WAIT_SECONDS` ↔
> `web/js/storyboard/photo_topview_cache.js: PHOTO_TOPVIEW_WAIT_TIMEOUT_MS`。

**C. 后端注入侧自愈（关键）**
`generate_image` 读不到可用顶视图时 fire-and-forget 触发一次生成、**本次直接回退
默认照片**。这样 CLI / scheduler 等不走前端 ensure 链的入口也自动生效，且零阻塞。

**D. 后台补齐 —— 已删除（2026-12-07）**

曾有 scheduler 定时任务（`task/location_photo_topview_task.py`，每 5 分钟）扫描
「有 `reference_image` 但无可用顶视图」的场景串行补齐，**现已整体删除**
（任务文件、scheduler 注册、`SCENE_PHOTO_TOPVIEW_BACKFILL_ENABLED` 开关、
`LocationModel.list_with_reference_image` 一并移除）。

> **为什么删**：scheduler 是**全局任务、没有请求上下文**——不知道「当前用户是谁、
> 当前世界是哪个」，所以**必然跨用户、跨世界**，也就必然在用户不知情下扣其算力。
> 真机事故（2026-12-07 任务 15123，用户质问「我明明是这个保安有点怪，为什么弄到
> 不是这个世界的场景」）：
> 1. **扣别人算力**：`edit_image(user_id=location.user_id)`，日志
>    `算力扣除成功 - 用户ID: 2, 9693 -> 9691`。
> 2. **扫到别的世界**：收窄口径三易其稿都对不上——v1 无过滤扫全库 571 个场景 /
>    101 个世界；v2「世界里有故事板」仍有 320 个（别的用户的世界也有故事板）；
>    v3「被 `storyboard_scene` 实际引用」162 个，语义正确但**仍然跨用户**。
> 3. **源图大面积不可用**：200 个里 186 个的 `reference_image` 是指向别的环境的
>    历史绝对 URL，本机没有对应文件 → 扣完算力才报「本地图片文件不存在」。
> 4. **失败永久占名额**：`ORDER BY id ASC` + 每轮 3 个，失败的永远占满。
>
> 删掉 D 后的影响面：场景顶视图**只由 A（场景保存时预生成）和 B（生图前 ensure）
> 两条有用户上下文的路径触发**。B 的 180s 预算覆盖了实测 155s 的生成耗时，所以
> 「首次生图踩空」不再发生；极端情况（生成超 180s）那一次仍走回退，但 C 已触发
> 生成，同一场景下次生图即有。

### 5.4 注入与降级

`StoryboardAgentCliService._apply_scene_photo_topview`：

```
topview 就绪 → 摘掉 source_type=="location" 项，在 insert_at 插入「场景顶视图」项
未就绪/失败 → 保留默认场景照片（回退）+ fire-and-forget 触发生成
```

顶视图的 `source_type` 与 `location` 分键，**门状态/空间结构冲突剪枝**（只摘
`location`）不会误删它——顶视图是俯视布局图，没有平视视角的构图/门状态误导风险。

prompt 侧追加 `SCENE_PHOTO_TOPVIEW_USAGE_NOTE`：只提供材质与陈设外观，不得覆盖
3D 空间结构与本镜机位。

## 6. 改动四：停用对面图（软停用，不删代码）

`StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED = False`

- 后端 `generate_image` 的 `plate_override` 与 `_collect_reference_image_items` 的
  `resolve_scene_plate_override` 调用都受该 flag 门控；`suppress_scene_plate` 参数与
  `_stamp_plate_isolation_meta` 随之失效（代码保留）。
- 前端 `ensureScenePlatesQuiet` 仍会调 `ensureScenePlate`（服务端返回 `not_needed`
  或 `ready`，不影响鸟瞰），保留可回滚。
- **顺带消掉的既有缺陷**：原 `build_plate_isolation_prompt` 按
  [3D构图→鸟瞰→对面图] 写死「图3（写实空场景参考图）」，但门状态剪枝会把写实图删掉、
  角色图号前移，导致 14925 实测 prompt 说「图3是写实空场景」而实际图3是角色·苏雨晴。
  停用后该段不再生成，图号错位问题随之消失。

置 `True` 即完整回滚到 2026-12-07 之前的行为。

## 7. 开关一览（`config/constant.py: StoryboardFeatureFlags`）

| flag | 默认 | 置反的效果 |
|---|---|---|
| `SCENE_PLATE_INJECTION_ENABLED` | `False` | 回滚到「对面图 + 机位隔离指令段」 |
| `SHOT_TOP_VIEW_ALWAYS_INJECT` | `True` | 回滚到「仅对面图镜注入鸟瞰」 |
| `SCENE_PHOTO_TOPVIEW_ENABLED` | `True` | 始终回退默认场景照片（等同功能未上线） |

## 8. 关键文件

**后端**
- `config/constant.py`（flag / 说明段文案 / 超时 / 资产常量）
- `services/storyboard_reference_prompt_service.py`（`build_shot_top_view_item`、
  `build_scene_photo_topview_item`、`has_*_item`）
- `services/storyboard_agent_cli_service.py`（`generate_image` 注入重排、
  `_apply_scene_photo_topview`、`_append_reference_prompt_suffix`）
- `services/storyboard_spatial/__init__.py` + `provider.py`（社区安全门面，不抛
  `enterprise_only`）
- `services/storyboard_spatial/scene_plate_angle_cache.py`（record / find / merge）
- `services/storyboard_spatial/scene_photo_topview_service.py`（生成/落库/调度）
- `enterprise/services/storyboard_spatial/provider.py`（`_COMMERCIAL_EXPORTS` 白名单）
- `api/storyboard.py`（`POST /location/{id}/photo-top-view/ensure`）

**前端**
- `web/js/storyboard/three_topview_capture.js`（绿标改动 + 批量 `ensureShotTopViewUrls`）
- `web/js/storyboard/scene_plate_cache.js`（鸟瞰必传）
- `web/js/storyboard/auto_missing_images.js`（批量补图接入 `ensureShotTopViewUrls`）
- `web/js/storyboard/photo_topview_cache.js`（顶视图兜底 ensure）
- `web/js/storyboard/events.js`（生图前 ensure 链）
- `web/js/storyboard/api.js`（`ensureLocationPhotoTopView`）

## 9. 验证

1. 单测：`tests/services/` + `enterprise/tests/services/` + `web/tests/`（vitest）。
2. 鸟瞰图目视：同 scene 重新生成鸟瞰，确认只剩绿标、绿点明显变大、白色描边可见、
   不被地面遮挡、图例只提绿标。
3. 同向镜端到端：对 scene 2825 重跑生图，确认清单变成
   `[3D构图, 3D鸟瞰, 场景顶视图, 角色×2]`，prompt 含新的鸟瞰说明段。
4. **批量补图路径**（回归重点）：走「一键补图」，确认前端日志出现
   `[shot-topview] 已为 N 镜生成 3D 俯视鸟瞰图`，且每镜的
   `prompt_json.shot_top_view_image` 已落库、后端注入清单含鸟瞰
   （真机回归：任务 15012 / scene 2888 只传了 3 张参考图）。
5. **单镜生图路径**：点单镜生图，确认同样注入鸟瞰（该路径改动后尚未真机验证过）。
6. 回退路径：临时改掉某场景的 `scene_photo_top_view` 条目，重跑生图，确认回退默认
   场景照片且不阻断。
7. 保鲜：改 `location.reference_image` 后重跑，确认旧顶视图失效并重新生成。
8. 合规：`scripts/lint_blocking_calls.py`（R4/R6/R7）、`scripts/lint_frontend_xss.py`。

## 10. 风险

- **图号变化**：参考图清单顺序变了，所有 prompt 图例随之变化，成图一致性可能短期
  波动——建议先在 1–2 个故事板灰度。
- **场景顶视图质量**：AI 由单张照片推顶视图，照片拍不到的背面/盲区会被模型脑补，
  可能与 3D 鸟瞰（真实布局）冲突。缓解：prompt 声明「不得覆盖 3D 空间结构与本镜机位」。
- **算力成本**：每个场景新增一次 `edit_image`（location 级一次性）。
- **`LocationModel.update` 非原子**：并发写 `reference_images` 有覆盖风险（既有风险）。另：整字段覆盖（提交入库清掉顶视图条目）已于 2026-12-14 修复——入库按所有权合并，系统条目以 DB 为准，见 docs/backend/reference_images_ownership.md。
- **软停用留死代码**：scene_plate 的 ensure/status API、VL 自检、手性检查无人调用。

## 11. 2026-12-11 真机修复（故事板 155：整批生图没有场景顶视图）

真机现象：故事板 155（世界 316）17 个分镜的首帧（batch 281，14:29）实际传入模型的
参考图只有 `3D 构图截图 + 3D 鸟瞰 + 角色 + 道具`——**场景项一张都没有**；两个场景的
顶视图直到 14:43 才触发生成、14:46/14:47 才落库，比生图晚 15~18 分钟。

根因是三条触发路径同时落空（不是链路断裂）：

| 路径 | 落空原因 |
| --- | --- |
| B 生图前兜底（前端批量 ensure） | **传参类型错**：`auto_missing_images.js` 把分镜**对象数组**传给 `ensurePhotoTopViewsQuiet(sceneIds)`，它内部 `sceneLocationId` 用 `state.scenes.find(item => item.id === sceneId)` 匹配，对象永远匹配不上 → 全部 skip（就绪 0/0）→ 批量路径从未真正等过/触发过顶视图 |
| C 注入侧自愈（后端 `generate_image`） | **跨用户提交被拒**：故事板属于 user 2、场景属于 user 111。`generate_photo_top_view_sync` 固定用 `location.user_id` 提交却带请求者令牌，`/api/image-edit` 校验 `user_id_from_token != user_id` → 400「用户ID不匹配」→ 只记一行日志。user 2 的两批（11:59、14:29）没有产生任何顶视图任务，user 111 的三批（11:21、11:32、14:43）各产生一个 |
| A 入库预生成 | 世界 316 从世界 312 复制而来（原世界同名场景 12-10 15:20 就有顶视图），新世界场景行既没沿用旧条目，入库时也没生成 |

回退后果：没有顶视图 → 回退默认场景照片 → 又被「门状态/空间结构冲突剪枝」摘掉
（prompt 带【本镜硬约束】即剪枝发生）→ 完全没有场景参考。

### 11.1 改动

1. **前端批量 ensure 传 id**（`web/js/storyboard/auto_missing_images.js`）：
   `ensurePhotoTopViewsQuiet(topviewTargets.map((scene) => scene.id))`。
   回归测试 `web/tests/auto_missing_images_photo_topview.test.js`（旧代码下 2/3 用例失败）。
2. **提交身份改为请求者**（`services/storyboard_spatial/scene_photo_topview_service.py`）：
   `_location_token` 换成 `_submit_identity(location, auth_token) -> (user_id, token)`——
   **只使用请求者本人的有效令牌**（内部用 `normalize_authorization_token` 兼容裸 token 与
   `Bearer ` 前缀并返回裸 token，`user_id` 取该令牌属主）。**不再回退场景主人
   `location.user_id` 的 DB token**（主人非发起人，回退会越权扣主人算力）；请求令牌缺失/失效
   一律返回 `("", "")`，调用方记日志后跳过本次生成、不调用 `edit_image`、不扣费（顶视图回退
   默认照片、宽幅图本次不加，fail-open 不阻断主流程）。
   测试 `tests/services/test_scene_photo_topview_identity.py`（与 wide 共用 `_submit_identity`）。
3. **未就绪给出可见提示**（不再静默降级）：
   - 后端 `_apply_scene_photo_topview` 返回 `{"status": ready|fallback|skipped|disabled, ...}`，
     `generate_image` 在 fallback 时把 `scene_photo_topview` 写进提交结果并打 warning 日志；
     测试 `tests/services/test_scene_photo_topview_injection.py`。
   - 前端批量（`auto_missing_images.js`）/ 单镜（`events.js`）在 ensure 未就绪时 toast 提示
     「顶视图尚未就绪，本次生图先回退场景默认照片；后台生成中，下次生图自动生效」。

### 11.2 仍未查清

11:21、11:32 两次（user 111 触发）顶视图都生成成功，但条目没留在
`location.reference_images`（11:32、14:43 的再次触发说明当时库里没有可用条目）。
是落库失败还是被后续写 `reference_images` 覆盖，需要服务器日志里的
`[photo-topview] location=6951 …` 才能定。

> 2026-12-14 悬念闭环：是**被后续写覆盖**——「提交入库」桥把文件仓 JSON 整字段
覆盖进 DB，顶视图条目（带 source=scene_photo_top_view）被清。该桥已改为按
所有权条目级合并（系统条目以 DB 为准），见 docs/backend/reference_images_ownership.md。
