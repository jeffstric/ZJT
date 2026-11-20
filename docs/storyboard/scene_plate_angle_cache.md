# 场景朝向分桶缓存（Scene Plate Angle Cache）实现方案

> 交接文档 ｜ 2026-11-19 ｜ 需求来源：用户验收通过 t2i 生成"该镜专属场景图"的实验结论
> 实验证据（勿重复踩坑）：`.tmp_e2e/` 下 `scene_plate14_v*.png`（v1/v2/v3 同向失败、v4 翻转成功）、
> `annot14.html/png`（方位清单渲染器）、`plan14.html/png`（顶视平面图）、`gen_scene_plate14_v4.py`（t2i 参考实现）
>
> **⚠️ 当前生效口径以 §0.6（v2，2026-11-19 第三轮）为准**：阈值 90°、每场景一张
> （优先桶3 复用）、3D 鸟瞰图作生成参考。§1-8 的 30°/每桶一张/纯 t2i 为 v1 历史方案。
>
> **✅ 计划变更（已生效，2026-11-20 实施）**：180° 桶图机位已改用 location 的
> opposite 锚点（0°/180° 双锚点，场景边缘拍摄点），与触发镜机位解耦——见
> `location_3d_space_design.md` §2.4 / 决策点 #6。落地：
> `scene_plate_angle_service.ensure_scene_plate_phase1` 在触发镜落在桶3
> （180° 对面）且 location 世界带 opposite 锚点时，机位/方位清单直接从
> `setAnchor('opposite', ...)` 推导（布景状态取 location 世界代码）；锚点
> 缺失（存量 world 无 setAnchor）回退本节现行为（触发镜机位）。
> 鸟瞰图另画 opposite 红标（`three_topview_capture.js`
> `buildOppositeAnchorMarker`，只进离屏渲染 scene、不进 root/取景框）。

---

## 0. 实施记录（2026-11-19 已落地）

### 0.1 已实现清单

| 层 | 文件 | 内容 |
|---|---|---|
| 迁移 | `alembic/versions/no_167_20261119_location_scene_plate_fields.py` | location 加 `reference_yaw` / `material_caption`（幂等，information_schema 判存） |
| 模型 | `model/location.py` | 两新字段进 `__init__`/`to_dict`/`update` 白名单/末尾建表 SQL |
| 常量 | `config/constant.py` | `StoryboardAutoGenerateConstants.SCENE_PLATE_BUCKET_DEG=60`、`SCENE_PLATE_DELTA_MIN=30`、`SCENE_PLATE_T2I_WAIT_TIMEOUT_SECONDS=300` |
| 纯函数 | `services/storyboard_spatial/scene_plate_angle_cache.py` | 角度换算（桶 0 以基准为中心）/ 桶图条目与合并 / 方位清单（程序化）/ prompt 组装 / 简化材质兜底 / `resolve_scene_plate_override`（生图注入侧校验） |
| 编排 | `services/storyboard_spatial/scene_plate_angle_service.py` | `ensure_scene_plate_phase1`（判定+复用）/ `ensure_scene_plate_submit`（t2i 提交）/ `scene_plate_status`（轮询终态+落盘+写回）/ `update_scene_plate_meta` |
| VLM | `services/image_describe.py` | 新 purpose `location_material`：材质描述（家具清单/颜色/材质/光照，100~200 字） |
| API | `api/storyboard.py` | `POST /scene/{id}/scene-plate/ensure`、`GET /scene/{id}/scene-plate/status`、`PATCH /location/{id}/scene-plate-meta`（全部 `asyncio.to_thread` 包装，非阻塞） |
| 注入 | `services/storyboard_agent_cli_service.py` | `_collect_reference_image_items`：`prompt_json.scene_plate` 命中时场景项替换为桶图 + 图例注明；过期/桶不匹配/桶被清时保持默认照片 |
| 前端 | `web/js/storyboard/scene_plate_cache.js`（新） | `ensureScenePlateForScene` / `ensureScenePlatesQuiet`（防重入）/ `saveScenePlateRecord`（幂等写 `prompt_json.scene_plate`） |
| 前端 | `web/js/storyboard/api.js` | `ensureScenePlate` / `getScenePlateStatus` |
| 前端 | `web/js/storyboard/events.js` | 单镜生图前 `await ensureScenePlatesQuiet([sceneId])`（首次建桶 toast 说明约 1 分钟） |
| 前端 | `web/js/storyboard/auto_missing_images.js` | 批量生图前 fire-and-forget 预热（不阻塞批次提交；先落桶的镜即用，未赶上的降级默认照片） |
| 测试 | `tests/services/test_scene_plate_angle_cache.py`（26 例） | 桶边界/复用优先（第二次 ensure t2i 调用次数 0）/方位清单/覆盖判定/CLI 替换 |
| 测试 | `web/tests/scene_plate_cache.test.js`（11 例） | ensure 全链/幂等/轮询/静默降级/防重入 |

### 0.2 与 §6 草图的差异（实现决策，勿"纠正"回去）

1. **t2i 提交放后端**（草图写前端提交）：前端故事板 UI 无独立文生图模型槽位；
   服务端走 `generate_text_to_image`（`script_writer_core/mcp_tool.py`，
   令牌回退链 = 请求头令牌 → 故事板主人未过期令牌；模型解析 = 用户偏好 → 默认 GPT Image 2，
   与 §5.3 的 GptImageDuomiV1Driver 实验一致）。前端只做 ensure 调用 + 轮询 + 写分镜级缓存。
2. **方位清单在后端生成**：后端已有 Python 重放积木（`replay_plate_state` /
   `_camera_basis` / `_stage_placement`），可用 pytest 穷举验证；前端沙箱重放保留为 3D 预览能力，不参与本机制。
3. **桶号公式修正**：§3.1 的 `floor(((delta+180)%360)/60)` 会把 delta=0 映射到桶 3，
   与同节"0 号桶中心 = reference_yaw、abs(delta)<30 走默认照片"矛盾。以文字定义为准：
   `bucket = floor(((delta + 30) % 360) / 60)`（桶 0 以基准为中心，桶 k 覆盖 delta ∈ [60k-30, 60k+30)）。
4. **左右方位真源**：`annot14.html` 的 `right = cross(fwd, up).negate()` 与 three.js
   lookAt 基相反（相机右侧应为 `_camera_basis` 的 x 轴 = `cross(up, eye-target)`）。
   v4 实验 prompt 为手写，该 overlay 缺陷未暴露。移植时以 `_camera_basis` 为真源。
5. **长体块可见性**：墙/走廊中心点可能在机位背后而边缘在画面里，方位判定沿用
   `scene_plate_prompt._stage_placement` 的沿长边采样口径（任一采样点在前方即可见），
   避免整段长墙被误标"背后勿画"。
6. **图例不硬编码"图1"**：`SCENE_PLATE_LEGEND_NOTE` 用"…以3D空间构图参考为准"——
   3D 构图是否为图1取决于该镜是否带机位截图，硬编码图号会误导。

### 0.3 验收对照（§7）

1. ✅ 与基准差 ≥60° 的镜生图时 location 项替换为该朝向桶专属图（`test_collect_swaps_location_item_with_bucket_plate`）
2. ✅ 同 storyboard 第二个同向镜直接复用，t2i 调用次数为 0（`test_first_ensure_submits_t2i_then_reuse_never_resubmits`）
3. ✅ 与基准同向（<30°）镜 `not_needed`，行为与现状完全一致（`test_phase1_not_needed_when_same_direction` + 前端 not_needed 直接跳过）
4. ✅ t2i 失败/超时静默降级默认照片，生图流程不中断（前端 failed 不写缓存、不抛错；后端 `_collect` 无 scene_plate 时原行为）
5. ✅ vitest 全量 1281 绿 + 相关 pytest 147 绿；本文档已同步

### 0.4 真机验证（2026-11-19 01:19 重启后，故事板 12《新来的保安有点怪》）

ensure/status 全链路在运行中的服务器上真机走通（14 镜、双场景）：

| 镜 | 场景 | Δyaw | 结果 |
|---|---|---|---|
| 分镜8 (s657) | 保安更衣室首镜 | 0（基准锚到自己） | not_needed → 默认照片 |
| 分镜9 (s658) | 保安更衣室 | -90.6° | 桶 5 t2i 出图 → 落库 |
| 分镜10 (s659) | 保安更衣室 | -62.9° | 桶 4 t2i 出图 → 落库 |
| 复用轮 | 同上 | 同上 | 二次 ensure 均 ready+reused，t2i 调用 0 次 |
| 分镜1-7 | 大厦大堂 | — | 同向镜 not_needed（零回归） |
| 分镜11-14 | 保安更衣室 | — | **无 three_scene_code → not_needed**（按设计不介入，走前一镜成图链） |

材质描述 VLM 一次生成缓存，两个桶的 prompt 材质段逐字一致（防漂移核心生效）；桶图
（9:16 更衣室空镜）材质/布局与方位清单吻合。

**真机首轮暴露 4 个缺陷（已修 + 回归测试，见 §0.5）：**
1. 🔴 `merge_bucket_plate` 不接受 JSON 字符串 → 每次写回整组覆盖，桶 2 条目被桶 1 丢失；
2. 🟠 `scene_plate_status` 非幂等 → 完成态重复 poll 重拷文件 + 覆盖条目（URL 漂移）；
3. 🟠 基准锚到**全板首镜** → 首镜属于另一场景时（本例大堂）锚错基准 → 改锚同 location 首镜；
4. 🟡 方位清单质量：横跨画面的长体块误标单侧（储物柜行标"右侧"）、贴机位带实体（f=0.44m）
   被标"右侧"、内部 ID 名（prop_003）泄入 prompt → 加横跨措辞/贴机位带剔除/ID 名过滤。

**另（与桶机制无关的批次问题）**：该批次分镜12/13/14 生图失败是登录令牌过期
（401×3 → 降级单图也报"登录已过期"，13/14 依赖连锁失败）；分镜11/12 的图实际已生成
（tool 1085/1088 有结果文件）但下载绑定被令牌过期打断，UI 显示"免分镜图"——重新补图即可。

### 0.5 首轮真机缺陷修复（2026-11-19 第二轮）

- `merge_bucket_plate`：兼容 JSON 字符串输入（`LocationModel.get_by_id` 返回原始 text）；
- `scene_plate_status`：桶已存在时幂等短路，直接返回既有地址（不再拷贝文件）；
- `_init_reference_yaw(storyboard_id, location_id)`：基准锚定改为**同 location 首镜**
  （照片朝向语义）；全板首镜属于其他场景时不再错锚；
- `build_orientation_lines`：横跨体块（`_stage_placement.spans`）单列
  `{名称}横在画面里，左右都占到`；贴机位带（最近前向 < 0.6m）不进清单；
  纯 ASCII ID 形态名（`prop_003`）跳过。

回归测试：`tests/services/test_scene_plate_angle_cache.py` 32 例全绿
（含字符串 merge / status 幂等 / 同场景基准 / 横跨措辞 / 贴机位剔除 / ID 名过滤）。

已知限制（沿用 §8）：批量调度走前端 fire-and-forget 预热，未赶上的镜该批次降级默认照片
（服务端批量调度器级 gating 为后续课题）；`material_caption_version` 判废为二期。

### 0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张（2026-11-19 第三轮）

真机复盘（故事板13，11 镜双场景）暴露三个问题：①桶图为纯 t2i、各桶独立生成，
无共同视觉锚——60° 与 120° 两张桶图场景结构完全对不上；②阈值 30° 太激进，
30~90° 同向偏角的镜也建桶图，图多反而乱；③每桶一张，图数量膨胀。用户拍板三项改造：

1. **阈值 30° → 90°**（`SCENE_PLATE_DELTA_MIN`）：|Δ|<90° 直接用默认照片
   （照片同向偏角的方位误导可接受）；≥90° 才进桶图机制。桶宽 60° 不变（180°=桶3）。
2. **每场景 (location, 画幅) 一张桶图**：新 `find_reusable_plate`——已有任意同画幅
   桶图时直接复用（优先桶3/180° 对面视角，与默认照片互补性最强），绝不新建第二张
   （桶图间无共同视觉锚，多张必然互相矛盾）。首张桶图按触发镜机位生成（方位清单
   按实机位算才准）。`resolve_scene_plate_override` 注入侧同步放宽：删「重算桶号=
   记录桶号」校验，改判 |Δ|≥DELTA_MIN + 任意桶图存在；图例文案改中性
   「同场景的空场景参考图」（桶图可能来自其他桶的触发镜视角）。
3. **3D 俯视鸟瞰图作生成参考**：前端新 `three_topview_capture.js`——重放场景代码后
   把相机放到**内容包围盒**正上方（`collectContentObjects` 剔除地面网格/名牌标签/
   机位辅助后取景，`topViewCameraPose` 按最长边外扩 12% 铺满画幅；2026-11-19 修复：
   旧对角线取景被 startScene 的 12m 网格撑大，6m 房间只占画幅约 1/3，生图模型
   看不清。+Z 0.02m 防 lookAt 退化，浅底 1024×1024），渲染上传，随 ensure 请求带
   `top_view_url`。
   服务端 `ensure_scene_plate_submit` 带鸟瞰时走 `edit_image`（prompt 头部加图例
   「图1是俯视布局示意图：只定墙/门/窗/固定陈设的空间位置关系，成图必须是平视
   机位照片级空场景」），无鸟瞰、edit 抛错（含 image_edit 槽位未配模型）或返回
   失败 → 降级纯 t2i（prompt 同步去掉图例——图例与参考图必须同进退）。
   **铁律边界重申**：场景**照片**仍绝不进链路（v1/v2/v3 实验失败的是照片像素锚定）；
   鸟瞰是程序渲染示意图，属新用法，真机效果待验证。

存档佐证（真机故事板13，ai_tools 1101/1113-1116）：桶图任务 `reference_images=NULL`
且 prompt 为纯文字——印证 v1 纯 t2i 无参考的现状，即桶间漂移根因。

测试：pytest `test_scene_plate_angle_cache.py` 41 例全绿（新增 find_reusable_plate
优先桶3/任意回退、phase1 跨桶复用、|Δ|=60 not_needed、submit 鸟瞰三分支、prompt
图例、override 跨桶接受/|Δ|<90 拒绝）；vitest `three_topview_capture.test.js` +
`scene_plate_cache.test.js` 24 例全绿（机位纯函数、location 键口径、降级路径、
top_view_url 透传）。真机验收（image_edit 服从度 + 桶间一致性）待重启后执行。

---

---

## 1. 背景与已验证结论（实验数据）

问题：场景库 location 只有单张参考照片（`location.reference_image`），全部分镜共用。
当某镜机位与该照片朝向差异大（90°~270°）时，照片的空间方位会误导生图模型
（真机案例：分镜13/14 朝向差约 180° 却共用同一张照片，生成分镜图朝向错乱）。

**实验结论（4 轮 A/B，同一场景同一模型 gpt-image-2）：**

| 尝试 | 模式 | 输入 | 结果 |
|---|---|---|---|
| v1 | image_edit | 照片+three_shot+去人空镜 | 同向（照抄照片构图） |
| v2 | image_edit | +顶视平面图 | 同向（示意图输给照片像素锚） |
| v3 | image_edit | +画面内文字"勿画清单" | 同向（连红字禁画清单都拦不住） |
| **v4** | **text_to_image** | **纯文字：方位清单+材质描述** | **翻转成功，方位清单 5/5 命中** |

铁律：**image_edit 模式下输入照片的像素构图不可撼动；朝向控制必须走 t2i。**

次生结论：
- three.js 直渲"去人空镜"对特写/过肩镜几乎全白（机位怼人+体块稀疏），不能当场景图，只能当辅助输入
- 方位信息必须**程序化生成**（从 three_scene_code 重放状态算相机系方位词），不能依赖 LLM 手编

## 2. 目标

1. 机位朝向与场景基准差异 ≥ 阈值的分镜，生成分镜图前拥有**该朝向专属的写实空场景图**（t2i 生成）
2. **复用优先**：同一 location 的同一"朝向桶"永远只有一张图；桶已存在直接复用，**绝不重建**（防场景漂移）
3. 桶不存在时才新建；新建失败降级为现有行为（用默认照片），不阻断生图

## 3. 核心机制：朝向分桶 + 复用优先

### 3.1 角度桶

- 每个 location 独立分桶；以 `location.reference_yaw`（该场景照片的朝向基准，度）为 0 号桶中心
- 桶宽 `SCENE_PLATE_BUCKET_DEG = 60`（常量入 `config/unified_config.py`），六桶
- 换算：`delta = normalize180(yaw_shot - reference_yaw)`；`bucket = floor(((delta + 180) % 360) / 60)`，0..5
  - `abs(delta) < 30` 视为 0 号桶 → **走现有单图逻辑**（`location.reference_image`），不进本机制
- 桶 key 附加画幅：`bucket + ':' + ratio`（不同 workflow_ratio 各建各的图）

### 3.2 复用判定（伪代码）

```
ensure_scene_plate(location, shot_yaw, ratio):
    if abs(normalize180(shot_yaw - location.reference_yaw)) < 30:
        return None                      # 用默认照片（现有逻辑）
    key = bucket_key(shot_yaw, reference_yaw, ratio)
    hit = location.reference_images.find(bucket == key)
    if hit: return hit.url               # 复用，不重建 ← 防漂移核心
    prompt, list_meta = build_scene_plate_prompt(...)   # 见 §5
    url = text_to_image(prompt, ratio)                   # gpt-image-2 t2i（参考 gen_scene_plate14_v4.py）
    if not url: return None              # 降级：调用方回退默认照片
    upload 并写回 location.reference_images（含 bucket/meta，见 §4）
    return url
```

### 3.3 漂移控制三原则

1. **桶内永远一张图**：同桶请求直接复用，机位在桶内变化不触发重建
2. **材质描述文本化并缓存**：t2i prompt 的材质段来自 `location.material_caption`（一次性生成、存库、可手改），**禁止每次现编**——否则新桶之间材质漂移
3. **方位清单程序化**：由 three_scene_code 重放状态计算（算法见 §5.2），不经 LLM

## 4. 数据契约

`location` 表扩展（`model/location.py` 同步）：

- `reference_yaw FLOAT NULL` — 朝向基准（度）。首次启用时取该 storyboard 首条 setCamera 的 yaw 写入；已有角度图时以其为准
- `material_caption TEXT NULL` — 材质描述（100~200 字：家具清单/颜色/材质/光照风格）。首次需要时由 VLM/LLM 对 `reference_image` 生成并缓存；可人工修改
- `reference_images JSON NULL`（字段已存在）— 元素结构扩展：
```json
{
  "url": "/upload/location/plate/xxx.png",
  "label": "朝向桶1(60°)",
  "angle_bucket": 1,
  "bucket_center_delta": 60,
  "ratio": "9:16",
  "source": "scene_plate_t2i",
  "material_caption_version": 1,
  "generated_at": "2026-11-19 00:10:00"
}
```
判废规则（可选二期）：`material_caption_version` 与当前 `material_caption` 版本不一致 → 桶图视为过期可重建。

## 5. t2i 生成（阶段A 正式化）

### 5.1 Prompt 模板

```
写实摄影风格，{location_name}内景空场景，画面中没有任何人物。
机位视角与画面构图按以下清单严格组织：
{orientation_lines}
{material_caption}
照片级真实感，竖构图 {ratio}。
```

### 5.2 方位清单生成算法（移植自 `.tmp_e2e/annot14.html`）

1. 重放该镜及之前全部 `three_scene_code`（前端沙箱 `replayToIndex` 已有此能力），得到最终场景状态与最后一条 `setCamera`
2. 对每个 makeStage 体块/非手持 makeProp 道具，计算相机水平坐标系下的方位：
   - `fwd = normalize(target-eye)`（水平投影）、`right = fwd × up`
   - `f = dot(rel, fwd)`，`r = dot(rel, right)`；`f < 0` → "背后勿画"；
     `|r|/f < 0.5` → "前方/正前"；否则 → "左侧/右侧"（按 r 符号）
3. 清单行：
   - 可见物：`{名称}（{方位词}）`
   - 背后物单独成行：`{名称}位于相机背后，一律不要出现在画面中`
   - （"地面/地板"跳过；"门"等名称直接用场景代码里的中文名）

### 5.3 调用参数

复用 `GptImageDuomiV1Driver`（`task/visual_drivers/gpt_image_duomi_v1_driver.py`）：
t2i = `build_create_request` 时 `image_path` 传空（payload 不含 image 即文生图），
model `gpt-image-2`，size 按 ratio 走 `SIZE_MAPPING['1k']`（与分镜图同规格，直接当背景）。

## 6. 调用链路与改动点

```
用户点生图 / 批量调度
  └─ 前端 ensure 阶段（新模块 scene_plate_cache.js，仿 spatial_snapshot.js）
       ├─ 已有该镜 prompt_json.scene_plate？→ 校验 ratio/桶 仍匹配 → 直接用
       ├─ 否则调后端 ensure 接口：后端判定复用/需新建
       │     ├─ 复用：返回桶图 URL
       │     └─ 需新建：前端重放场景代码生成方位清单 → 提交 t2i → 上传 → 写回 reference_images → 返回 URL
       └─ 写 prompt_json.scene_plate = {url, bucket, generated_at}（按镜缓存，幂等）
  └─ 后端 StoryboardAgentCliService._collect_reference_image_items
       └─ prompt_json 带 scene_plate 时：location 项替换为该图，legend 注明
          "本镜机位方向的空场景（材质与场景库一致），人物站位与朝向以图1(3D空间构图)为准"
```

**前端**：
- 新 `web/js/storyboard/scene_plate_cache.js`：`ensureScenePlate(sceneId)` / 方位清单生成 / 上传写回
- `web/js/storyboard/events.js` 生图前 ensure 链路接入（模式参考 `ensureSpatialSnapshotsQuiet`）
- 顶视平面图渲染（`plan14.html` 逻辑）作为可选调试/兜底输入，不进 v1 必需路径

**后端**：
- `api/storyboard.py`：location `reference_images`/`reference_yaw`/`material_caption` 读写端点（或并入现有 location 更新接口）
- `services/storyboard_agent_cli_service.py`：`_collect_reference_image_items` 读 `prompt_json.scene_plate` 替换默认照片项 + legend 更新
- `model/location.py`：新字段 + reference_images 结构化读写

**配置**（`config/unified_config.py` + `config/constant.py`）：
`SCENE_PLATE_BUCKET_DEG=60`、`SCENE_PLATE_DELTA_MIN=30`、t2i task_type 快照键

**测试**（vitest + pytest）：
- 角度→桶换算边界（±180/360/负角/恰在桶边界）
- 复用优先：同桶二次请求 t2i 调用次数为 0（mock）
- legend 替换与编号连续性
- 降级：t2i 失败 → 默认照片路径不变

## 7. 验收标准

1. 分镜14（或任意与基准差 ≥60° 的镜）生图时，参考图序列里 location 项为**该朝向桶的专属图**，不再是公共照片
2. 同 storyboard 第二个同向镜生图时，**直接复用**同一张桶图（network 无 t2i 调用）
3. 与基准同向（<30°）的镜行为与现状完全一致（零回归）
4. t2i 失败时静默降级默认照片，生图流程不中断
5. 全量 vitest + pytest 绿；docs 同步（本文档 + `docs/storyboard/spatial_3d_preview_design.md` 相关段落）

## 8. 已知限制与后续

- **AI 补全幻觉**：180° 场景的细节（柜子数量/窗位）是模型推测，非真实布局；3D 体块越稀疏推测越多。治本需提升拆分 LLM 的场景代码丰富度（独立课题）
- **material_caption 二期**：v1 可先用"场景代码 makeStage 的颜色词 + location 名称"拼简化材质段；VLM caption 作为增强
- **算力**：每桶一次性 2 点算力（gpt-image-2），六桶全建 = 12 点/location，一次性成本
- **跨 storyboard 共享**：桶图存 location 级，多故事板共用同一场景自动共享同一套角度图（防漂移的天然收益）
- 效果模式（quality）门控与否由产品定；建议 v1 不门控（均衡/速度模式同样受益）
