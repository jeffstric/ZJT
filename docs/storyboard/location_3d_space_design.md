# 场景（location）级 3D 空间：空间上提到场景，分镜只留机位

- 状态：已实施（2026-11-20，按 §9 顺序 8 步全部落地）
- 日期：2026-11-19（实施 2026-11-20）
- 适用范围：场景/地点（`location`）的持久化 3D 空间；故事板编辑器
  （`web/storyboard.html`）分镜 3D 预览的数据源改造；剧本工作台
  （`web/script_writer.html`）场景编辑处的 3D 入口
- 相关文档：
  - `docs/storyboard/spatial_3d_preview_design.md`（分镜 3D：LLM 直出 three.js 代码，本方案复用其渲染/机位/沙箱）
  - `docs/storyboard/storyboard_subscene_location_asset.md`（子场景 → location 资产化、`location_db_id` 回填）
  - `docs/script/script_split_quality_spatial_dependency_design.md`（效果模式空间依赖）

## 1. 决策记录：3D 空间从「逐分镜」上提到「场景级」（用户指令）

现状是**逐分镜**存 `prompt_json.three_scene_code`：一段 three.js 序列，空间
序列首镜 `startScene(...)` 建整个世界，后续镜增量调整，每镜 `setCamera(...)`
确定机位；预览端要从序列起点逐镜重放才能还原空间。

问题：同一个场景（location）被很多分镜、跨集、跨故事板引用，空间被**重复
存了很多份**，改一处空间要改一堆分镜；同一场景在不同分镜间空间还可能漂移
不一致。

**本决策**：3D 空间（世界）上提到场景层级持久化，分镜不再各自持有世界，
只保留自己的机位。

> **场景（location）持有唯一的 3D 世界（`three_scene_code`）；分镜只持有
> 自己的机位（`setCamera`）。分镜的 3D = 读取所属场景的世界 + 套用本镜机位。**

收益：

1. 一个场景的所有分镜（跨集、跨故事板）**共享同一份空间**，一处编辑全局
   生效——即「分镜图 3D 从场景直接读取」。
2. 预览端重放成本大降：世界重放（体块/道具构建，最重部分）按 location 缓存
   一次；切镜只重放**段内增量链**（轻量 `moveActor`/`moveProp`）再换本镜
   机位，不再重建世界（合成语义见 §2.3；增量链非空时并非「只换相机」，
   但远比重建世界便宜）。
3. 与既有方向一致：`setCamera` 是分镜机位唯一真源（见
   `spatial_3d_preview_design.md` §9），本方案把「空间世界」归位到它本来的
   层级——场景。

```
现状：  shot.prompt_json.three_scene_code = [完整世界] + setCamera_i   （每镜一份世界）
改后：  location.three_scene_code        = 布景世界（startScene + makeStage/makeProp …
                                         + 双锚点 setAnchor，不含演员站位）
        shot 保留 = 段内增量（makeActor/moveActor/moveProp …）+ setCamera_i
        预览 = replay(world) ⊕ replay(段内增量链 段首..i) + setCamera_i（§2.3）
```

## 2. 数据契约

### 2.1 `location` 表新增 `three_scene_code`（text）

语义：**该场景的布景世界代码**——`startScene(场景名)` + `makeStage` /
`makeProp`（**只含静态布景与陈设，不含演员站位，不含逐镜机位**）。布景须含
合理入口：封闭房间必须留门洞（§2.5），角色入场才有来处。末尾由
**系统**追加两条惰性锚点机位 `setAnchor(...)`（0° 默认 / 180° 对面，见
§2.4；不进渲染相机，不要求 LLM 输出）。

> **为什么不含 `makeActor`**（决策点 #2 的关键约定）：演员站位是叙事态——
> 同一 location 跨集/跨故事板共享时，世界若带第一集的角色站位（甚至第一集
> 才有的角色），第二集重放会卡司错乱。布景（墙/灯列/南瓜列/桌）才是场景
> 的物理不变量；演员站位与带 `hold` 的手持道具留在分镜段链里（§2.3）。

完全复用 `spatial_3d_preview_design.md` §2.1 的 three.js 代码契约与沙箱
helper（`startScene`/`makeStage`/`makeActor`/`makeProp`/`moveActor`/
`moveProp`），白模体块 + GLB 人偶，与分镜 3D 渲染零差异 → 前端渲染代码直接
复用，无需新增渲染能力。

DDL 注释建议：

```
`three_scene_code` text COLLATE utf8mb4_unicode_ci
  COMMENT '3D 布景世界代码：该场景的静态布景（体块/道具，不含演员站位），分镜 3D 读取此世界叠加段内增量与各自 setCamera'
```

配套改动（AGENTS.md 第 7 条；迁移用 `python scripts/new_migration.py` 脚手架
生成，`no_<N>_<YYYYMMDD>_<描述>.py` 单头并挂唯一 head，见 AGENTS.md 第 12 条）：

- `alembic/versions` 新增迁移：`ALTER TABLE location ADD COLUMN three_scene_code ...`
- `model/location.py` 末尾 `CREATE_TABLE_SQL` 同步该列。
- `Location.update` 白名单 `allowed_fields`（`model/location.py:406`）加
  `three_scene_code`；`create` / `create_or_update` 视需要加参数。
- `Location.to_dict`（`model/location.py:31`）加 `three_scene_code` 字段。

### 2.2 分镜代码存储（决策点 #1，推荐 A）

分镜从「整段 three_scene_code」瘦身为「只有机位」。两种落法：

- **A（推荐，改动最小）**：`prompt_json.three_scene_code` 保留**本镜段内
  增量（`makeActor` / `moveActor` / `moveProp` …）+ 本镜 `setCamera(...)`**
  （布景部分移除）。现有 `extract_last_set_camera` /
  `findLastSetCameraCall` / `rewriteSetCamera` 全部继续可用（它们只认
  `setCamera` 行，增量行不影响），存量数据天然兼容（旧数据仍有完整世界，
  走回退路径）。注意 A 不是「只剩机位一行」——段内增量是链式继承语义的
  载体（§2.3），必须留在分镜里。
- **B（更干净）**：新增结构化字段 `prompt_json.camera = {eye, target, fov}`，
  `three_scene_code` 退役为兼容字段。

倾向 **A**：不动表结构、复用现有字符串解析、向后兼容存量。

### 2.3 场景世界与分镜的合成语义（核心）

- `location.three_scene_code` = **布景世界**（world）：`startScene` + 体块/
  道具，可选锚点 `setCamera`。
- `shot.prompt_json.three_scene_code` = **段内增量 + 本镜机位**：
  `makeActor` / `moveActor` / `moveProp` … + 一条 `setCamera(...)`。
- **分镜 3D 真源 = world ⊕ 段内增量链（段首..本镜）⊕ 本镜 `setCamera`**。

> **不能简化成 world ⊕ 本镜代码**：现状是链式继承（下一镜基于前镜增量，
> `spatial_3d_preview_design.md` §1.3），且有真机反证——碰撞守卫修复
> 分镜8 站位后「分镜9~14 链继承不再报」，那些镜自身代码不含站位
> （`spatial_3d_preview_design.md` §12.5）。丢掉段链，凡靠继承的角色
> 站位/朝向/pose/手持都会回退到世界初始状态。
- **段起点重定义**：`startScene` 从分镜剥离后，`SCENE_START_MARKER` 判定
  失效。新口径：**同故事板内本镜 `prompt_json.location.id` ≠ 前一镜的
  → 本镜是 location 段起点**（`api/storyboard.py:4195` 一带已有 prev/next
  location 对照逻辑可复用）；旧数据仍按 `startScene` 判段（§4.3 回退）。
- 世界按 `location.id` 缓存 worldGroup；段内增量每镜重放（轻量）；
  机位按 `shot.id` 各自持有。

### 2.4 双锚点机位：0° 默认 + 180° 对面（场景图的拍摄点）

场景参考图有两个来源，各自对应空间里的一个拍摄点。两个拍摄点都必须
**落在场景边缘区域、朝向屋内**，让任意分镜机位能与「场景图从哪拍的」
建立确定的空间关系（同侧/对面、距离多远），而不是对着一张拍摄点在图外
的参考图，逼生图模型自行脑补视角（真机更衣室例：蓝点在门墙边缘、
红点在对面洗手台墙边缘，两点分居对角）：

| 锚点 | 对应场景图 | 记录 |
| --- | --- | --- |
| `default`（0°，**蓝**色标记） | 场景库照片 `reference_image` / `reference_yaw`（0 号桶中心） | `setAnchor('default', ex,ey,ez, tx,ty,tz, fov)` |
| `opposite`（180°，**红**色标记） | 朝向分桶的桶图（桶3/180° 对面视角，见 `scene_plate_angle_cache.md`） | `setAnchor('opposite', ...)` |

- **载体**：world 代码末尾的惰性 helper `setAnchor(name, ...)`——沙箱只把它
  记进 `ctx.anchors`，**不影响渲染相机**（与 `setCamera` 严格区分）；后端
  `extract_anchor_cameras(world_code)` 字符串级提取。代码是真源，不另设列。
- **摆放约束**（保存/拖拽时校验，violation 只出 warning 不阻断）：
  1. 在布景包围盒（XZ）**内缩 ≥0.5m** 的内部，且不嵌进任何体块；
  2. 处于**边缘带**：距某面墙 ≤ 包围盒短边 × 25%——贴边拍摄视场覆盖全屋，
     分镜机位大概率落在场景图可见范围内；
  3. 两锚点**相互水平距离 ≥ max(2m, 对角线 × 40%)**——不许是同一个点，
     0° 与 180° 要看到屋子两端，两张参考图才有互补价值；
  4. 朝向相对：`opposite` yaw = `default` yaw ± 180°（±30° 容差），target
     在屋内；eye 高度 1.5~1.6m（站姿眼高），fov 45（与景别距离表同口径）。
- **生成规则（LLM 契约不变，锚点由系统写）**：
  - `default`：分解时取**段首镜 `setCamera`**（与现状「首镜机位反推
    `reference_yaw`」对齐）；场景编辑器可手动拖改；
  - `opposite`：`derive_opposite_anchor(world_code)` 自动推导——沿 default
    视线方向推进到包围盒远端边缘（内缩 0.5m），朝向回看 default；小房间/
    异形房间退化取**离 default 最远的包围盒角**（内缩），朝向屋心；编辑器
    可手动拖改。
- **消费方**：
  - `reference_yaw` 初始化 = default 锚点 yaw（§4.2，仅空时写入）；
  - 桶图生成（`scene_plate_angle_cache`）：**180° 桶图机位改用 opposite
    锚点**（现按触发镜机位生成，首张不稳定）——桶图从此与触发镜解耦、
    跨故事板稳定复用；锚点缺失时回退现行为；
  - **鸟瞰图红标（方案 A，2026-11-19 拍板）**：`three_topview_capture.js`
    渲染鸟瞰图时读 `ctx.anchors.opposite`，在该坐标贴红色地面圆片 + 朝向
    短线（可选「180°」小字）——只加进离屏渲染 scene、**不进
    `replayCtx.root`**：默认 3D 预览、取景框（`collectContentObjects` 只
    遍历 root）、机位截图三条路径零影响。桶图生成的 image_edit 参考图从此
    同时承载「空间结构 + 180° 拍摄点」。前置：沙箱绑定 `setAnchor` 写
    `ctx.anchors`（本节载体约定）；用户拖改锚点/保存世界后
    `resetTopViewCache()` 使鸟瞰缓存失效重渲染；
  - 预览/场景编辑器：蓝/红两个锚点 gizmo（颜色沿用本节约定）。

### 2.5 入口完整性：封闭房间必须留门洞（角色不能凭空进屋）

布景世界里「房间类」场景必须有合理入口，否则角色入场没有来处——分镜写
「推门进来」，3D 空间却是四面整墙，人偶只能凭空摆在屋内，机位截图与生图
都看不出进门动线。

- **生成侧**（`THREE_SCENE_CODE_REQUIREMENTS` 增一条，仅「生成 3D 导演台」
  开启时注入）：封闭房间至少留一个门洞——两段墙拼出 ≥0.8m 的地面缺口
  （或画门框体块），门口地面留可站人的空隙，门洞不被大件道具堵死；门洞
  位置服务于入场动线（角色从门洞走位进屋）。
- **校验侧**（纯几何，`audit_entrance(world_code)`，无 IO 可单测）：
  - 场景含 ≥3 个墙状块（贴包围盒边、薄而长、高 ≥1.2m）才判定为「房间类」；
    否则（室外/开放/车内/楼梯）跳过；
  - 汇合每条包围盒边的**地面覆盖区间**（墙体块沿边投影合并；抬高的块如
    门楣 `y>0` 不计地面覆盖）：存在 ≥0.9m 地面缺口 → 入口候选（记录缺口
    位置，供编辑器标注）；无缺口但存在「短门块」（沿边长度 ≤1.3m 且两侧
    接 ≥1.5m 长墙段）→ 视为门体，也算有入口；
  - 全封闭且无门体 → `entrance_missing`（warning，fail-open，不阻断拆分）。
- **编辑器**：入口候选在缺口处标注（绿色标记），缺入口时提示补画；
  与 §2.4 双锚点互不干扰。

## 3. 纯函数：序列分解（`services/storyboard_spatial/three_code.py`）

新增**无 IO、无第三方依赖、可单测**的字符串级函数（社区/企业通用）：

- `split_world_and_camera(code) -> (world_code, camera)`：
  - `world_code`：`startScene(...)` 起的**布景构建调用**（`makeStage` /
    不带 `hold` 的 `makeProp` / `addGround` 等），**剥离** `setCamera` 行，
    **剥离 `makeActor` / `moveActor` / 带 `hold` 的 `makeProp`**（演员与
    手持属叙事态，留段链，见 §2.1）。
  - `camera`：`extract_last_set_camera(code)`（已存在，取最后一次
    `setCamera`）→ 只作 world 锚点；分镜侧机位仍由本镜代码自带。
  - 对「首镜=完整世界+机位、后续镜=增量+机位」的序列：world 取自**序列首镜**
    （含 `startScene` 的那镜）；其余镜只做增量不上提。
- `world_of_sequence(shot_codes) -> world_code`：给定同一 location 的分镜
  代码序列，返回首镜的布景构建部分（供落库上提复用）。
- 判定/解析沿用现有 `SCENE_START_MARKER` / `CAMERA_MARKERS` /
  `extract_last_set_camera`（分解**前**的 LLM 原始链仍带 `startScene`，
  这些标记对分解前链继续有效；分解后的段边界按 §2.3 location 变更判定，
  前后端同口径）。
- `extract_anchor_cameras(world_code) -> {default, opposite}`：提取 §2.4
  双锚点（惰性 `setAnchor` 行），缺失项返回 None（fail-open）。
- `derive_opposite_anchor(world_code) -> setAnchor 行`：按 §2.4 规则从布景
  包围盒 + default 锚点自动推导对面锚点（纯几何，无 IO，可单测）。
- `audit_entrance(world_code) -> 入口候选列表`：§2.5 入口完整性纯几何校验
  （墙状块识别 → 地面覆盖区间汇合 → 缺口/短门块判定），
  `entrance_missing` 以诊断形式返回，不抛错。

> 注：段内所有 `makeActor` / `moveActor` / `moveProp`（含带 `hold` 的
> `makeProp`）是叙事态，**全部留在分镜里**（表达「本镜谁在哪、动到哪里、
> 手里拿什么」）；上提到 location 的只有布景（体块/不带 `hold` 的道具）。
> 增量链的段间依赖靠 §2.3 的「world ⊕ 段内增量链」合成保留，不因上提丢失。

## 4. API

### 4.1 场景 3D 读取（新增）

`GET /api/locations/{location_id}/spatial`

- 权限：`location` 归属 world 的可读校验（复用现有 location 接口权限逻辑）。
- 响应：
  ```json
  {
    "success": true,
    "location": { "id": ..., "name": ..., "parent_id": ... },
    "three_scene_code": "<世界代码>",
    "reference_image": "...",
    "reference_images": [...],
    "reference_yaw": 12.0,
    "children": [ { "id": ..., "name": ..., "reference_image": "..." } ]
  }
  ```
- `three_scene_code` 为空时直接返回空世界（调用方按
  `location_world_missing` 处理）；功能未上线无存量，不做历史数据回填。

### 4.2 场景世界编辑（新增/扩展现有）

`PUT /api/locations/{location_id}`（现有，`server.py:10965`）

- 请求体新增 `three_scene_code`（世界代码）；保存前校验 §2.4 双锚点约束
  （包围盒内缩/边缘带/相互距离/朝向相对），violation 出 warning 不阻断。
- `reference_yaw` **仅空时写入**：default 锚点（§2.4）的 yaw 在
  `reference_yaw` 为空时写入（复用
  `services/storyboard_spatial/scene_plate_angle_service.py` 的 yaw 计算，
  与现状「首镜机位反推 reference_yaw」对齐）。已有值**不自动改**——桶图以
  `reference_yaw` 为 0 号桶中心，锚点一改已生成桶图全部错位（见
  `scene_plate_angle_cache.md` §0.6）；锚点与世界明显不一致时出 warning
  诊断，由用户决定是否重置朝向缓存。

> 世界编辑的**前端入口**见 §5。后端保存通道复用现有 `LocationModel.update`
> （`model/location.py:391`），无需新表。

### 4.3 分镜 3D 预览改造（现有端点语义变化）

`GET /api/storyboard/{storyboard_id}/spatial-previews`（`api/storyboard.py:3713`）

改 `_build_spatial_scene_preview`（`api/storyboard.py:3595`）：

1. 由分镜 `prompt_json.location.id` 取 location，读 `location.three_scene_code`
   作为 `world_code`（同 storyboard 内同 location 只读一次，缓存）。
2. 读分镜 `prompt_json.three_scene_code` 的 `setCamera` 作为本镜 `camera`。
3. `three_scene` 载荷改为：
   ```json
   {
     "kind": "three_code",
     "world_code": "<location 布景世界>",
     "code": "本镜段内增量 + setCamera(...)",
     "camera": { "eye": {...}, "target": {...}, "fov": 50.0 },
     "is_segment_start": true,
     "diagnostics": [...]
   }
   ```
   `is_segment_start`：本镜是否 location 段起点（§2.3 口径：location 变更
   或无前镜；旧数据路径仍按 `startScene` 判段，字段从 `is_sequence_start`
   改名以区分两套段语义）。
4. 诊断：
   - `location_world_missing`（warning）：场景无世界（或分镜无 location 行）
     且无 `startScene` 链可回退——前端显示空世界提示，不阻断；
   - `location_world_reused`（info/warning）：拆分/预览时场景已有世界，
     本故事板段首镜布景被剥离、复用共享世界；段首镜布景与共享世界差异大时
     升 warning，提示用户到场景编辑器对齐（布景差异正是本功能要消除的
     漂移，但用户需要知道发生了复用）。

**回退兼容（按段判定）**：预览组装时对每镜回溯段起点，段起点形态决定整段
路径：

1. 段起点**带 `startScene`**（存量完整序列）→ 整段保持现状逐镜重放；
2. 段起点**不带 `startScene`**（新拆分产物，`startScene` 已剥离）→
   整段走「world ⊕ 段内增量链 ⊕ 机位」合成；
3. 新形态但 **location 无世界或无 location 行**（场景从未资产化，见
   `storyboard_subscene_location_asset.md` 的资产化回填语义）→
   空世界 + `location_world_missing`（warning），不报错。

平滑过渡，存量数据不强制迁移。

### 4.4 分镜机位回写（语义不变）

- `PUT /api/storyboard/scene/{scene_id}/prompt`（`api/storyboard.py:4490`）：
  3D 弹窗里拖机位 → 只写本镜 `setCamera`（`rewriteSetCamera`），世界不动
  （在 location 上）。
- `POST /api/storyboard/scene/{scene_id}/camera-chat`（`api/storyboard.py:4515`）：
  不变，单轮 LLM 提取 `{eye, target, fov}` 不落库，前端应用后走上一条。

## 5. 前端

### 5.1 复用与改造（`web/js/storyboard/`）

- **回放**：`spatial_3d_preview.js` 的 `replayToIndex`（`:1079`）支持
  「world_code + 段内增量链 + camera」合成（§2.3）：先重放 `world_code` 建
  worldGroup（**按 location id 缓存**），再按段起点→本镜顺序重放各镜增量，
  最后应用本镜 `setCamera`。段起点判定同 §2.3（旧数据按 `startScene`，
  新数据按 location 变更）；旧数据（完整序列）走原路径。
- **数据获取**：`fetchSpatialPreviews`（`:107`）的载荷按 §4.3 新结构解析
  `world_code` / `camera` / `is_segment_start`。
- **锚点 gizmo**：预览主视图显示 §2.4 蓝（0° `default`）/红（180°
  `opposite`）两个锚点机位标记（即场景库照片与桶图的拍摄点），打
  `userData.isCameraGizmo` 同款标记不进 PiP 画面；预览只读展示，编辑在
  场景编辑器（§5.2）。
- **鸟瞰图红标**：`three_topview_capture.js` 渲染时把 `ctx.anchors.opposite`
  画成红色地面标记（§2.4 方案 A：只进离屏 scene，不进 `root`、不进取景框，
  默认预览与机位截图零影响）；锚点拖改/世界编辑保存后 `resetTopViewCache()`
  使鸟瞰缓存失效。
- 机位编辑、gizmo、对话改机位、生成参考图（`spatial_snapshot.js`）逻辑
  不变；截图（`three_shot_capture.js` / `three_topview_capture.js`）渲染的
  仍是「世界 + 本镜机位」，但输入源变了——**必须改走同一条合成重放路径**，
  不得再各自按镜重放分镜代码（否则拿到空世界）。
- **世界编辑后的失效**：场景世界保存后，前端 previewCache 失效；已落库的
  `three_shot_ref_image`（生图机位截图）是旧世界像素——保存响应带
  `world_updated: true`，前端提示「本场景 N 个分镜的 3D 截图已过期，
  建议重新生成」（按需 `refresh:true` 重截，不自动批量重烧算力）。

### 5.2 场景 3D 编辑器入口（新增）

- 位置：剧本工作台 `web/script_writer.html` 场景查看/编辑
  （`web/js/script_writer.js` 的 `showLocationViewer` :4920 /
  `showLocationEditor` :5698）加一个「3D 空间」按钮。
- 复用 `spatial_3d_preview.js` 的渲染 / 机位 gizmo / GLB 人偶
  （`spatial_mannequin_glb.js`），新增一个 **location 级世界编辑模式**（或从
  `Spatial3dSession` 抽出可复用的世界编辑会话，避免分镜会话的逐镜耦合）。
- 可编辑：体块/布景道具的增删移、**双锚点机位**（§2.4：蓝 0° default /
  红 180° opposite 两个可拖 gizmo，拖拽实时校验边缘带/相互距离约束；
  不含演员——演员站位在分镜里，§2.1）。入口候选按 §2.5 在缺口处绿色标注，
  封闭无门时提示补画。
- 保存：`PUT /api/locations/{location_id}`，body 带 `three_scene_code`
  （世界代码）；保存时 `three_code.py` 校验世界（`audit_three_scene_code` 的
  布景构建部分，无 `setCamera` 不报错；残留 `makeActor` 出 warning 提示
  移入分镜）；锚点缺失时自动补齐——`opposite` 恒可从包围盒推导，
  `default` 无来源（世界无任何机位）时跳过并出 warning。
- **世界初始快照**：机位有「返回初始」（`three_scene_code_initial`），
  世界同理——location 首次写入世界时存一份初始副本（location 加列或
  prompt 侧车，实施时定），世界编辑器提供「返回初始」；若本期不做，
  须在文档与 UI 写明「手编后无法一键回退」。
- `three.js` 仍用本地 r128 UMD（`web/assets/vendor/three.min.js`），
  `loadThree()` 懒加载不变。

### 5.3 独立页面 vs 复用（规模决策，见 §7 #3）

推荐**复用**现有渲染/机位/gizmo，新增 location 级入口与一个世界编辑会话；
边界清晰、代码量最小。是否要单独轻量编辑器由决策点 #3 定。

## 6. 回填 / 迁移：无（2026-11-19 用户决策）

本功能未上线，**无存量数据需要考虑**——`location.three_scene_code` 视为
从空开始，只由拆分落库分解（§8.1）新建。一次性脚本与惰性幂等回填方案
均不做。

已上线分镜级方案（`spatial_3d_preview_design.md`）产生的旧故事板保持
逐镜完整序列原样：走 §4.3 回退态 1 自身全链重放，不迁移、不改写；
重拆后才切换到 location 世界（§11 回退兼容期）。

## 7. 决策点（待拍板）

| # | 决策 | 推荐 | 理由 |
| --- | --- | --- | --- |
| 1 | 分镜存什么 | **A：`prompt_json.three_scene_code` 留「段内增量 + `setCamera` 行」** | 不动表、复用现有解析、兼容存量；段链保住链式继承语义（§2.3） |
| 2 | 世界内容与来源 | **落库时从序列首镜「分解」上提，但只上提布景（`makeStage`/不带 `hold` 的 `makeProp`）；演员站位与手持留段链**（LLM 契约不变） | 布景是场景物理不变量；演员是叙事态，上提会跨集携带错误卡司 |
| 3 | 场景 3D 编辑器 | **复用 spatial 渲染+gizmo，在 script_writer 场景编辑处加入口** | 复用最大，边界清晰 |
| 4 | 场景被多集引用时 | **共享同一布景世界**（改一处全局生效） | 本功能核心价值 |
| 5 | 拆分遇已有世界 | **空则上提、非空则复用**（剥离新段首镜布景调用、复用共享世界、差异出诊断），绝不静默覆盖；用户手编过的世界永不自动改 | 共享语义的一致执行；布景差异本就是要消除的漂移 |
| 6 | 双锚点机位（0°/180° 场景图拍摄点） | **world 内惰性 `setAnchor`（系统生成，LLM 不写）；default 取段首镜机位、opposite 自动推导+编辑器可拖改；180° 桶图改用 opposite 锚点** | 代码唯一真源；桶图与触发镜解耦、跨故事板稳定复用；拍摄点钉在场景边缘，分镜机位可定位到图内（§2.4） |
| 7 | 入口完整性 | **生成侧提示词一条规则 + `audit_entrance` 纯几何校验（warning）+ 编辑器缺口标注** | 角色入场要有来处；封闭无门只告警由人裁决，不做自动改写（fail-open，与全案口径一致） |

> 原决策点 #3（存量回填）已移除：功能未上线无存量，见 §6。

## 8. 拆分 / LLM 链路改动（最小化，决策点 #2/#5）

**LLM 契约基本不变**——仍让 LLM 按现状逐镜输出 three.js 序列
（`llm/script_parser.py` 的 `THREE_SCENE_CODE_REQUIREMENTS` 仅增 §2.5 入口
一条，其余不动）。变化只在
**落库时做「分解」**，且分解必须排在守卫与审计**之后**：

### 8.1 落库顺序（写死）

```
LLM 原始链（每镜带 startScene / 增量 / setCamera）
  → v3 物化审计 + 取景守卫 + 碰撞守卫 + 空间回看（全部照旧，消费完整链）
  → 描述方位校对（照旧；进回看的段在回看补丁落地后校对）
  → **分解落库**（新步骤，最后，api/storyboard.py :1088 一带）：
      1. 按本故事板分镜顺序识别每个 location 的段首镜（含 startScene）；
      2. 段首镜的布景构建部分（startScene + makeStage/不带 hold 的
         makeProp，剥离 setCamera、剥离 makeActor/moveActor/带 hold 的
         makeProp）→ 仅当 `location.three_scene_code` 为空时上提
         （`LocationModel.update`）；
         非空 → 复用共享世界（决策点 #5），本故事板分镜照常剥离布景调用，
         出 `location_world_reused` 诊断；
      3. 每镜 `prompt_json.three_scene_code` = 段内增量 + 本镜 setCamera
         （布景与 startScene 移除）；
      4. `three_scene_code_initial` 同步为本镜「段内增量 + setCamera」
         的初始副本；
      5. 新建 world 时按 §2.4 追加双锚点：default 取段首镜 setCamera、
         opposite 由 `derive_opposite_anchor` 自动推导（LLM 不写锚点）；
      6. 新建 world 时跑 `audit_entrance`（§2.5），封闭无门出
         `entrance_missing` warning（不阻断，用户在场景编辑器补画）。
```

分解**前**的链是现有全部校验器/守卫的输入：物化器
`audit_three_scene_codes_for_shots` 的 startScene 语义、
`three_code_scene_build_missing` / `three_code_sequence_start_empty` 等
**零改动**；分解**后**的数据形态不再是它们的输入——读侧一律走 §8.2
合成重放。拆分链路守卫零回归，是本方案守卫改动量为零的关键。

同一 location 的后续分镜不再各自带布景 → 天然去重，空间归位到场景层级。

### 8.2 读侧消费者改造清单（共享合成重放入口）

落库形态变了，所有「重放落库分镜代码」的读侧消费者都要改走**同一个后端
合成重放入口**（建议 `three_code.py` 或新模块提供
`compose_chain(world_code, segment_codes) -> 链状态`，与前端
`replayToIndex` 同语义；world 为空的段按空世界处理）：

| 消费者 | 位置 | 改造 |
| --- | --- | --- |
| 预览站位碰撞兜底 `_repair_preview_framing_chain` | `api/storyboard.py:3637` | 合成 world + 段链；碰撞修复仍写分镜（演员增量在分镜） |
| 描述方位校对 `desc_side_reconciler._collect_desc_shots`（`previous_three_scene_code` 播种 → `build_composition_directive` 投影） | `llm/desc_side_reconciler.py:118` | 播种改为 world_code + 段链，投影人位才不会空 |
| 空间回看 digest/复验 | `three_space_review.py:931` | 同上 |
| 颜色行/朝向档位 `replay_actor_colors` / `replay_actor_facings` | `three_collision.py:281` | world 无演员，色号/朝向全由段链决定；隐式创建语义（spatial §18.4）不变 |
| 生图构图投影 `scene_context` → `build_directive_for_scene` | `storyboard_agent_cli_service.py` | 投影改走合成重放 |
| 导演台转换 `_repair_scene_three_framing` | `storyboard_conversion` | 走合成重放 |
| 前端截图 `three_shot_capture.js` / `three_topview_capture.js` | 生图机位/俯瞰截图 | 走前端合成重放（§5.1） |

不改的：`scene_plate_angle_service`（yaw 只读 `setCamera`，纯机位）；
取景守卫 `repair_framing_sequence` / `repair_code_sequence`（分解前跑，§8.1，
零改动）。

## 9. 实施顺序（建议）

1. **schema**：alembic 迁移（`python scripts/new_migration.py` 脚手架，
   `no_<N>` 单头，AGENTS.md 第 7/12 条）+ `model/location.py`
   （`three_scene_code` 列 + `CREATE_TABLE_SQL` + `Location.update` 白名单 +
   `to_dict`；世界初始快照列随同定）。
2. **纯函数**：`three_code.py` 加 `split_world_and_camera` /
   `world_of_sequence` / 后端 `compose_chain` / `extract_anchor_cameras` /
   `derive_opposite_anchor` / `audit_entrance` + 单测（与现有 `three_code`
   测试同目录）。
3. **读路径**：`compose_chain` 接入 §8.2 全部消费者（投影/校对/回看/预览
   守卫/导演台转换）；`_build_spatial_scene_preview` 改为「world ⊕ 段内
   增量链 ⊕ 本镜机位」合成 + §4.3 三态回退；新增
   `GET /api/locations/{id}/spatial`。
4. **落库分解**：拆分落库尾挂分解（§8.1 顺序：守卫/审计照旧 → 分解）；
   空则上提、非空则复用；`three_scene_code_initial` 同步；「生成 3D 导演台」
   提示词注入 §2.5 入口规则一条（同步 `spatial_3d_preview_design.md` §12.4
   的条目记录）。
5. **前端复用**：`spatial_3d_preview.js` replay 支持「world_code + 段内
   增量链 + camera」合成；world 按 location 缓存；旧数据走原序列重放；
   截图链路改走同一合成；世界保存后的 previewCache/截图失效提示。
6. **场景 3D 编辑器**：script_writer 场景编辑加「3D 空间」入口 + 世界编辑
   保存（`PUT /api/locations/{id}`）+ `reference_yaw` 仅空写入 + 双锚点
   拖拽编辑与约束校验（§2.4）。
7. **桶图机位切换 + 鸟瞰红标**：`scene_plate_angle_cache` 的 180° 桶图生成
   改用 opposite 锚点（缺失回退现行为）；`three_topview_capture.js` 鸟瞰图
   渲染 opposite 红标（§2.4 方案 A，只进离屏 scene，不进 root/取景框）；
   锚点拖改后清鸟瞰会话缓存；同步更新
   `scene_plate_angle_cache.md`（AGENTS.md 第 2 条）。
8. **文档**：本文档 + `spatial_3d_preview_design.md` 交叉引用（空间真源改为
   场景级）；AGENTS.md 第 2 条要求同步 docs。

## 10. 测试

- `three_code.py` 单测：`split_world_and_camera` 对（首镜完整/增量/仅机位/
  空代码/含围栏）各形态，并断言 `makeActor`/带 `hold` 的 `makeProp` 留在
  分镜侧；`world_of_sequence` 取首镜布景、增量镜不污染。
- `compose_chain` 单测：world + 段链重放 == 旧全链重放（同素材对拍——
  链式继承语义不丢的回归锚，选碰撞守卫「分镜8 修复 → 分镜9~14 继承」类
  素材）；空世界段行为。
- 校验器双形态：分解前链过现有审计（startScene 语义零改动）；分解后载荷
  不再进审计。
- API：`GET /api/locations/{id}/spatial` 空世界返回 + `location_world_missing`；
  拆分遇已有世界不覆盖（复用 + 诊断）；spatial-previews 新世界合成 /
  旧数据回退 / 无 location 行三路径。
- 锚点：`extract_anchor_cameras` 提取与缺失 fail-open；
  `derive_opposite_anchor` 常规/小房间/异形退化；双锚点约束校验
  （内缩/边缘带/相互距离/朝向相对）；180° 桶图机位用 opposite 锚点、
  锚点缺失回退现行为；鸟瞰红标只进离屏 scene、不进 `root`/取景框
  （`renderTopViewImage` 挂接断言）。
- 入口：`audit_entrance` 对（四面整墙无门 → 告警 / 两段墙留缺口 → 候选 /
  短门块 → 门体 / 门楣抬高不计覆盖 / 室外开放场景跳过 / 非房间类跳过）
  各形态。
- 前端：同 location 多分镜切换 worldGroup 不重建；场景编辑器保存后分镜 3D
  同步更新、previewCache 失效、过期截图提示；存量数据（完整序列）3D 预览
  不回归。

## 11. 已知边界 / 风险

- **链式继承靠段链保留**：`makeActor`/`moveActor`/`moveProp` 全部留在分镜
  （§2.3），world ⊕ 段链合成的结果与旧全链重放等价（§10 对拍测试锚定）；
  world 只提供布景基座，不承载演员状态。
- **跨集布景漂移**：同 location 跨集段首镜布景不同时，按决策点 #5 处理——
  先到者为共享世界，后拆方复用并出诊断；真差异由用户在场景编辑器裁决。
  后续如需「每集独立世界」需再引入 (location, 集) 维度——当前先做
  location 单世界。
- **世界被多故事板共享**：编辑某场景世界会影响所有引用它的故事板与分镜
  （跨故事板范围）——这是特性也是风险，场景 3D 编辑器保存时需提示
  「将影响该场景下所有故事板的分镜」；权限沿用 location 归属 world 的
  写校验。
- **回退兼容期**：功能上线前已生成的分镜仍是完整序列（含 `startScene`），
  前端 replay 永远同时支持两条路径：旧故事板走自身全链重放，上线后的新
  拆分走合成路径。旧故事板重拆后才切换到 location 世界——两轨长期并存
  属预期（无回填、不迁移，§6）。用户在场景编辑器改的世界不会反映到旧
  故事板的 3D 预览，重拆后生效。
- **世界无自动覆盖**：拆分永远「空则上提、非空则复用」（决策点 #5），
  用户手编过的世界不受任何拆分影响。
- **双锚点退化**：小房间/异形房间（L 形等）包围盒推导可能放不出满足全部
  约束的 opposite 锚点——放宽到「包围盒内缩 + 距 default 尽量远」，
  violation 只 warning（fail-open，与全案口径一致）；存量 world 无锚点时
  桶图走现行为（触发镜机位），不阻断。
- **入口判定是几何启发式**：斜墙/弧形墙/非常规门位可能漏判或误判
  `entrance_missing`——只告警人工裁决，不做自动改写；车内/楼梯等容器语义
  场景天然跳过（与碰撞守卫「体块不参与」§12.2 同思路）。

## 12. 实施记录（2026-11-20）

按 §9 顺序 8 步全部落地，测试全绿（详见各步）。关键落点：

| 步 | 落点 |
| --- | --- |
| 1 schema | `alembic/versions/no_168_20261119_add_location_three_scene_code.py`（`three_scene_code` + `three_scene_code_initial` 两列，幂等）；`model/location.py` 四件套同步 |
| 2 纯函数 | `services/storyboard_spatial/three_code.py`：`split_world_and_camera` / `world_of_sequence` / `compose_chain` / `segment_start_of_chain` / `extract_anchor_cameras` / `derive_opposite_anchor` / `append_anchor_lines` / `audit_anchor_constraints` / `audit_entrance` / `audit_world_code` / `world_bounds`；单测 `tests/services/test_storyboard_spatial_location_world.py`（19 例，含 compose_chain 对拍锚） |
| 3 读路径 | `_build_location_segment_map` / `_build_spatial_scene_preview`（§4.3 三态载荷）/ `_repair_preview_framing_chain`（按段分组 + world seed）/ `_split_preview_segments`；`desc_side_reconciler` 与 `three_space_review` 加 `seed_chain_codes`（compose_chain 归一化链头）；`scene_context` 走 `_compose_location_chain_for_scene`（段内回溯 + world 链头）；`storyboard_conversion._location_segment_start_ids` + `_repair_scene_three_framing` 段分组 + `_scene_to_shot` 的 seq_start 双口径；`GET /api/locations/{id}/spatial`（server.py） |
| 4 落库分解 | `api/storyboard.py `decompose_parsed_three_codes``（§8.1 全部 6 步：段首识别/空则上提/非空复用绝不覆盖/双锚点/entrance 审计/three_scene_code_initial）；挂 `build_storyboard_scenes_from_parsed_script(decompose_locations=)`，仅拆分 publish（`script_split_engine`，`_director_stage_enabled(cfg)`）开启；`THREE_SCENE_CODE_REQUIREMENTS` 第 1 条补封闭房间留门洞规则 |
| 5 前端 | `spatial_3d_preview.js`：沙箱 `setAnchor`（写 `ctx.anchors` 不碰渲染相机）；`replayToIndex` 合成路径（`world_code` → world ⊕ 段链）；`worldReplayCache` 按 location 缓存布景重放模板 + `cloneWorldForShot` 克隆隔离（`isWorldClone` 标记，dispose 跳过共享 geometry/material）；`makeAnchorGizmo` 蓝/红锚点标记（`isCameraGizmo` 不进 PiP）；`finishReplay` 收尾两路径共用；截图/快照/鸟瞰三条链路统一走 `replayToIndex` 零改动接入 |
| 6 场景编辑器 | `web/js/storyboard/location_world_editor.js`（新）：世界渲染/双锚点 3D 拖拽（XZ 平面改 eye，拖改实时写回 setAnchor 行）/代码文本编辑（布景增删移）/「返回初始」/保存 PUT（响应 `world_updated` → 失效 previewCache + worldReplayCache + resetTopViewCache + 过期截图提示）；`PUT /api/locations/{id}` 加 `three_scene_code`（校验全 warning + `reference_yaw` 仅空写入）；`script_writer.html` 按钮入口 + `script_writer.js showLocationViewer` 注入 |
| 7 桶图+鸟瞰 | `scene_plate_angle_service.ensure_scene_plate_phase1`：桶3 触发时机位改用 opposite 锚点（缺失回退现行为），orientation 布景状态取世界代码；`three_topview_capture.js buildOppositeAnchorMarker`（红标只进离屏 scene 不进 root/取景框）；锚点拖改保存后 `resetTopViewCache()` |
| 8 文档 | 本文档状态改已实施；`spatial_3d_preview_design.md` 头部交叉引用（空间真源改场景级）；`scene_plate_angle_cache.md` 顶部指针改已生效 |

测试：pytest 新增 30 例（`test_storyboard_spatial_location_world` 19 + `test_decompose_locations` 5 + `test_spatial_preview_compose` 6）全过；vitest 新增 16 例（`spatial_world_compose` 6 + `location_world_editor` 3 + 鸟瞰红标 2 + 既有）；桶图 75 例、three_code 25 例既有零回归。
