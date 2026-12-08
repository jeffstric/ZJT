# 场景（location）级 3D 空间：空间上提到场景，分镜只留机位

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约、预览、手动编辑与普通生图，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。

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
- **段边界不可跨越（重放硬约束）**：段首镜的增量链只含本镜，向前回溯段首
  时不得穿过 location 段边界。composed 模式的 world `startScene` 只在世界
  模板构建时执行一次，克隆体重放增量不再清场，一旦把别的 location 段的
  增量并进本段，那些镜的 `makeActor`/`makeProp` 会直接建到本世界里。
  真机事故（world2 故事板3，2026-12-03）：305室内→305门前→切回305室内
  三段结构下，段首镜回退循环只看「前一镜是否段首」而漏判「本镜自身即段首」，
  ①切回 305室内的分镜13 残留 305门前段的物业师傅；②305门前段分镜9-12
  错位出现 305室内段的手机/便签/笔道具体块（观感为门/配电箱附近体块错位）。
  前端 `replayToIndex` 双保险：本镜 `is_segment_start=true` 直接不回退；
  标记异常缺失时再按相邻镜 `location_id` 变化兜底切段。
- **写侧同样不可跨越**（2026-12-07 补齐）：本约束原先只落在读侧/重放端，
  写侧「整链重放」的路径没有落实——`script_split_engine` 的守卫链
  （`_repair_three_scene_framing`：段生成 / 3D 回看后 / 发布终检三处挂点）、
  体块链（`_attach_stage_blocks_to_items`）、正反面诊断链
  （`_append_desc_facing_back_diagnostics`）、道具 build 回收注入
  （`_reinstate_prop_builds_from_checkpoints` 的 `defined`）都跨 location 累积
  链状态。真机事故（world311 第2集，2026-12-07）：分镜13（天台）创建的
  苏雨晴留在链状态里进入分镜14（凌云大厦门口），体块碰撞守卫按本镜世界
  判定她嵌在「入口平台」，挪出后往分镜14 插入 `moveActor('苏雨晴', 2, 1.15)`
  ——画面提示词只有李卫国，3D 空间多出一个人偶（同板 55 镜共 19 处）。
  修复：段起点判定抽成公共纯函数
  `services/storyboard_spatial/three_code.location_segment_starts`（与读侧
  `_build_location_segment_map` 逐条对齐：startScene ∪ 首镜/无代码镜 ∪
  location 变更，location 缺失不切段），上述写侧路径全部按段切片、段首清空
  链状态；并新增发布期诊断 `three_code_entity_not_in_segment`（本镜增量引用
  本段链上没创建过的实体 → warning）。详见
  `spatial_3d_preview_design.md` §23.5。
- **布景件 id 命名空间（2026-12-08）**：世界代码里的 `makeProp` 分两类——
  剧本道具本体（id 形如 `prop_数字`，须与 props 数组登记一致）与**布景件**
  （灯列、吊灯等非手持、不随剧情移动的摆件，id 用 `fixture_序号`）。拆分
  模型曾给布景件编 `prop_数字`（首镜条款只说「每盏灯用自己的 makeProp id」，
  布景件无 id 可用），与剧本道具在沙箱撞键——真机 world311：吊灯 `prop_001`
  与第一镜扫帚 `prop_001` 撞号，`moveProp('prop_001')` 把扫帚挪到吊灯位置。
  自动写入口归一：拆分上提（`decompose_parsed_three_codes`）与按默认图生成
  世界（`build_world_from_generated_code`）落库前调用
  `three_code.namespace_fixture_prop_ids`——非手持 `makeProp` 的 `prop_数字`
  id 且不属于本次剧本道具（id 已登记且显示名同名才算「属于」）→ 改写
  `fixture_00N`，id 缺失补写；手持 makeProp（叙事态）永不动；编号从已有
  `fixture_` 最大序号加一起（幂等）。同段后续镜对旧 id 的 `moveProp('/`
  `aim: '` 引用一并改写；旧 id 同时是剧本道具 id 时保持指向剧本道具并出
  `fixture_prop_id_ambiguous_reference` warning。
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
  - `default`（**2026-11-20 口径升级**）：分解上提时由**多模态模型看场景
    照片推导**（`photo_camera_solver.solve_photo_camera_sync`）——照片 +
    程序化布局清单（`build_layout_brief`：坐标系标注 + 墙段/门洞缺口/
    高窗/靠墙物逐行坐标）→ VL 输出 JSON 机位 → 几何校验钳制
    （`sanitize_photo_camera`：eye 钳进内缩 0.5m 边缘带、高度 1.2~2.2、
    视线距离 ≥1m，越界钳拉、非法拒绝）。**旧口径废除**：取段首镜
    `setCamera` 的实现假设「拆分 LLM 给首镜写机位时参照照片」不成立——
    LLM 首镜机位是叙事机位，真机故事板15 与照片视角反向 180°（用户
    真机发现 0° 蓝标反向）。VL 失败/照片缺失/结果非法一律 fail-open
    回退段首镜机位（诊断 `location_anchor_from_photo` /
    `location_anchor_fallback_first_shot`），绝不阻断拆分；服务重启须
    重启后生效。VL 通道复用 `vl_gateway`（偏好 `IMAGE_DESCRIBE_PREFERRED_*`，
    超时常量 `PHOTO_CAMERA_*` 在 `config/constant.py`）；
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
    > **⚠️ 2026-12-07 起**：**分镜级**鸟瞰（`ensureShotTopViewUrl`，进生图
    > 参考图的那张）**只画绿色本镜机位标记**，蓝/红不再画——用户反馈蓝/红
    > 两点对生图是冗余信号。蓝/红仅保留在 **location 级**鸟瞰
    > （`ensureTopViewUrl`，对面图 t2i 建图参考通道），因为
    > `SCENE_PLATE_TOPVIEW_LEGEND` 的图例文案依赖红/蓝语义。
    > 详见 `docs/storyboard/scene_photo_topview.md` §4。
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
    门楣 `y>0` 不计地面覆盖）：存在 ≥0.8m 地面缺口 → 入口候选（记录缺口
    位置，供编辑器标注）；无缺口但存在「短门块」（沿边长度 ≤1.4m 且两侧
    接 ≥1.5m 长墙段）→ 视为门体，也算有入口；
  - 全封闭且无门体 → `entrance_missing`（warning，fail-open，不阻断拆分）。

> **✅ 门位登记 entrances（2026-11-21 门位纠偏追加）**：入口候选不再只是
> 诊断信息——拆分落库（`api/storyboard.py` 空则上提分支）与场景编辑器保存
> （`server.py` PUT /api/locations/{id}）时经 `extract_entrances(world_code)`
> 把入口候选固化成 `location.entrances`（JSON：{code_hash, entries[
> {edge,from,to,center,width,kind}]}，迁移 no_169）。对面图生成
> （`scene_plate_angle_cache.build_orientation_lines(stored_entrances=)`）
> 优先读登记快照确定门的位置并输出显式门洞行，code_hash 与布景代码一致才
> 采用、否则回退实时 `audit_entrance`——「拆分时认可的门」与「对面图画出的
> 门」永久同口径，场景被编辑过绝不用过期门位。同日 audit_entrance 两处修复：
> 边覆盖排除矮块（地面端点距包围盒边恰 0.1m 时靠浮点噪声决定是否吞缺口）、
> `_is_wall_like`/`_gap_in_covered` 浮点容差（1.5m 墙段 span 卡线被排除）+
> 边端开放不遮蔽两段墙之间的真缺口。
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
- **换行统一 LF 落库**（2026-11-24）：浏览器用 FormData（multipart/form-data）
  发文本字段时，规范要求把换行统一成 CRLF，而拆分上提的世界是 LF。同一份
  世界若以 CRLF 落库，textarea 读出恒为 LF，编辑器「与库中代码逐字比较」
  的判定（未保存修改 / 已是初始世界）永远不成立。保存前过
  `three_code.unify_code_newlines`（只在世界保存的写路径调用；读路径的
  `normalize_three_scene_code` 不动，存量 CRLF 世界解析不受影响）。
- **`three_scene_code` 传空 = 删除 3D 空间**（2026-11-24）：与 §4.5 同一
  语义（世界 / 初始副本 / 门位登记整体回到 NULL）。旧实现只把
  `three_scene_code` 置空，初始副本与门位登记残留。

> 世界编辑的**前端入口**见 §5。后端保存通道复用现有 `LocationModel.update`
> （`model/location.py:391`），无需新表。

**布景件 id 告警（2026-12-08）**：保存时 `audit_world_code` 对「世界代码的
`makeProp` 使用了 `prop_数字` id」出 warning
（`location_world_prop_id_in_script_namespace`）——人工保存**只告警、不改写
用户文本**（决策点 #5）；自动写入口（拆分上提/自动生成世界）已在落库前归一
为 `fixture_序号`，此告警主要面向手编世界与存量。
### 4.2.1 世界漂移自动重守卫（2026-12-01，故事板8 穿模再现案）

世界非空保存（本节 PUT 通道）与 `POST /{id}/spatial/generate` 覆盖重建后，
`asyncio.to_thread(reguard_storyboards_for_location_world, location_id)`
（`api/storyboard.py`）：按 `prompt_json.location.id` 反查引用本场景的全部
故事板（`StoryboardSceneModel.list_storyboard_ids_by_location`），逐板重跑
站位碰撞守卫链并写回 `three_scene_code`——已发布分镜的站位是按**旧世界**
修复的，体块挪位/增删会把它重新变成穿模（真机：309门前 世界在分镜发布
15 分钟后再次保存，门框改名/挪位，分镜15/16 程婉重新穿门）。响应附
`stage_reguard` 统计；守卫失败 fail-open 不影响保存。自动生成通道
（保存场景默认图后世界空→非空，`location_world_generate` 后台任务）落库后
同样重守卫——此前按「无世界」盲排的已发布分镜站位可能与新体块穿模；拆分
上提（发布流程内世界空才写入）由发布终检的链上体块守卫覆盖，不另挂钩。
判定/收敛细节见 `spatial_3d_preview_design.md` §12.8。

同钩子并跑**站位-槽位锚定守卫**（`compute_storyboard_slot_anchor_repairs`，
spatial_3d_preview_design.md §12.9）：门/猫眼等装置随世界挪位后，贴装置
的指派站位（贴猫眼/按门把）同样会漂离——双命中先碰撞后锚定，与拆分守卫
链顺序一致。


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

### 4.5 删除场景 3D 空间（新增，2026-11-24）

`DELETE /api/locations/{location_id}/spatial`

- 权限：仅创建者可删（`owner_user_id_matches`，与 `DELETE /api/locations/{id}`
  同口径）。
- 语义：场景回到「从未上提世界」的状态——
  `three_scene_code` / `three_scene_code_initial` / `entrances` 三字段整体回到
  NULL（`three_code.cleared_world_fields`）。三者同源同版本，只清
  `three_scene_code` 会留两处残留：旧初始副本占住「初始副本仅首次写入」
  判定，下次保存世界后「返回初始」会恢复出已删除的旧世界；旧门位登记让
  对面图生成读到已删除世界的门。
- **不动** `reference_yaw` / `reference_image` / `reference_images`：朝向基准
  与参考图是场景照片资产。新世界上提后 `reference_yaw` 按 default 锚点
  自愈（差值超 1° 即改写，见 `scene_plate_angle_service._photo_reference_yaw`）。
- 幂等：本就无世界也返回成功，响应 `cleared=false`。
- 响应：`{code: 0, message, data: <location.to_dict()>, world_updated: true,
  cleared: <bool>}`；`world_updated` 与世界编辑保存同形，前端据此失效
  previewCache / worldReplayCache / 鸟瞰缓存。
- 对存量故事板的影响：引用本场景的分镜 3D 预览显示空世界
  （`location_world_missing`），直到重新拆分按「空则上提」从段首镜布景重建
  世界（§8.1）。已落库的分镜 `setCamera` 机位不受影响。
- 典型用途：用户对拆分上提的世界不满意时「清世界重拆」——非空则复用
  （决策点 #5）意味着不删就永远换不掉。

### 4.6 根据默认图生成场景 3D 空间（新增，2026-11-24）

`POST /api/locations/{location_id}/spatial/generate`（`server.py`，逻辑在
`services/storyboard_spatial/location_world_generate.py`）

剧本工作台场景编辑处一键按**场景默认图**（`reference_image`）生成布景世界，
不再依赖剧本拆分上提——拆分之前就能有 3D 空间，拆分时按「非空则复用」
直接使用。

```
默认图 + 场景名称/描述 ──VL──▶ 世界代码 ──校验──▶ 布景世界
                                                 │
           照片机位 default 锚点（VL 推导，失败回退代码里的 setCamera）
                                                 │
                     append_anchor_lines（双锚点）+ 入口/锚点审计
```

**生成逻辑复用效果模式拆分（`storyboard.html`「生成3D空间」）的同一套，
不另立契约**（用户指令：提取代码要复用拆分生成场景 3D 空间的逻辑）：

| 环节 | 复用的拆分逻辑 | 说明 |
| --- | --- | --- |
| 代码要求 | `THREE_SCENE_CODE_REQUIREMENTS`（`llm/script_parser.py`） | 坐标系、照片→世界映射、门洞规则、`makeStage` 语义的单一真源，原样带入用户提示词 |
| 附图说明 | `scene_ref_image_caption`（`scene_ref_images.py`） | 拆分附图的同一份文案；经 `vl_gateway.call_vl(image_caption=)` 带入，消息形状与 `scene_ref_message_content` 一致 |
| 回复提取 | `extract_three_scene_code_reply` / `strip_json_code_fence`（`three_code.py`） | `strip_json_code_fence` 由 `parse_script_to_shots` 的内联围栏剥离抽出，两处共用 |
| 分解 / 锚点 | `split_world_and_camera` / `solve_photo_camera` / `append_anchor_lines` | 与 `decompose_parsed_three_codes`「空则上提」分支同一组函数、同一顺序 |
| 落库 | `persist_generated_world` | 世界 / 初始副本 / 门位登记；`reference_yaw` 仅空写入 |

本模块只多一层薄包装（`config/location_world_generate_constants.py`）：任务
形态（不拆分、只生成布景世界）、模型挑选、无效输出重试、落库。

- 权限：仅创建者（`owner_user_id_matches`，与 §4.5 同口径）。
- **保存后自动生成（2026-11-30 新增）**：「生成完场景」同步出 3D 空间——
  场景行写库（默认图非空 + 世界为空）即由
  `schedule_auto_generate_world`（同模块）后台触发一次生成，
  fire-and-forget 不阻塞保存接口。挂接点覆盖全部「场景生成完」路径：
  `POST /api/locations`（创建带图）、`PATCH /api/locations/{id}`（保存含
  `reference_image`/`reference_images` 字段）、剧本
  `POST /api/script-writer/submit-to-database`（文件提交入库的 Phase A
  upsert 后）。防护：进程内 inflight 集合防同场景并发双跑；批量生成走
  全局信号量限流（`LOCATION_WORLD_GEN_AUTO_MAX_CONCURRENT=2`）；worker
  拉行复核触发条件，落库前再复核世界仍为空（手动/并发先到则放弃）；
  失败仅记日志，编辑器仍可手动生成/覆盖。手动端点在自动生成进行中返回
  409 `error_code=world_generating`。模型口径与手动一致：世界默认对话
  模型（不支持视觉回退首选 VL）。
- 请求体（JSON，均可选）：
  - `overwrite`：场景**已有世界时必须显式 `true`**，否则返回 409
    `error_code=world_exists`（用户手编过的世界不被一键静默替换；前端二次
    确认后才带）；
  - `model` / `model_id` / `vendor_id`：指定生成模型。未指定时用**世界默认
    对话模型**（`api.script_writer.get_default_llm_model`），不支持视觉则
    回退首选 VL（`IMAGE_DESCRIBE_PREFERRED_*`）——只在 `supports_vl` 的模型
    里选（`pick_vl_model`）。
- 输入：`location.reference_image`（没有返回 400 `no_reference_image`）+
  场景名称 + 描述（截断到 800 字符）。取的是**库里已保存**的默认图，不看
  编辑表单里未保存的改动。描述只用于理解用途与剧情必需的固定设施；提示词
  明确「照片中看不到、又不是描述明确点名的设施不要建；冲突以照片为准」。
- 输出格式：要求模型只回一个 JSON 对象 `{"three_scene_code": "..."}`（与拆分
  「three_scene_code 是 JSON 字符串字段」同口径）；回复不是 JSON 时退回按
  代码原文处理（`normalize_three_scene_code` 剥 ```js 围栏）。
- **照片取景边界（最高优先级）**：世界生成专用 system prompt 声明只建默认
  照片展示的局部空间，优先于通用首镜条款里的「完整地面/所有墙/封闭房间
  必须留入口/总览整个空间」。门墙近景不得扩写成 8~9m 长走廊、两侧长墙或
  照片外的对面墙/窗；描述里的「对面/另一侧/深处」按字面所属墙面落位，
  无法确定归属的物件宁可不建（2026-12-03 305门前事故，§12.8）。
- 校验（`build_world_from_generated_code`）：有 `startScene`、`makeStage`
  体块 ≥2（地面之外还要有墙或陈设）、尺寸/跨度不超真实范围（60 米，拦把
  厘米当米的数量级错误）。不通过则带上具体原因重试，`MAX_ATTEMPTS=2` 次仍
  无效返回 502 `invalid_output`；传输失败同样占用尝试次数。
- **重新生成的坐标连续性（保护既有分镜）**：已有世界时，先把旧布景代码作为
  「上一版布局 · 坐标锁定」注入提示词，要求保留主门/主墙位置与朝向、地面
  原点和拍摄方向，只做局部增删；生成后再由
  `align_world_to_previous` 做确定性兜底——识别新旧主门扇（排除门墙、门框、
  门楣、配电箱等），整体平移所有 `makeStage`/`makeProp` 与回退机位，使门
  中心重合。位移 >20m 不强移，门轴方向变化给 warning。对齐结果以 info
  `location_world_coordinate_aligned` 展示。**注意：不要再用 VL 的
  `layout_issues` 审查驱动重试**——2026-12-03 实测它会把正对镜头的端墙门
  误判成侧墙门、否决正确第一稿（§12.9）。
- 后处理：首行场景名统一成本场景的名字（模型常按照片描述另起名）→
  `split_world_and_camera` 取布景 → VL 照片机位 default 锚点（失败回退生成
  代码里的 `setCamera`）→ `append_anchor_lines` 补双锚点 →
  `audit_world_code` / `audit_anchor_constraints` / `audit_entrance`。
- 响应：`{code: 0, message, data: <location.to_dict()>, world_updated: true,
  world_warnings: [...], generated: {model, attempts, camera_source,
  stage_count}}`。`world_warnings` 含 info（生成摘要、锚点来源）、warning
  （锚点约束 / 封闭无门）、error。
- 计费：带用户 `auth_token`（剥 Bearer）与 `model_id` 调用，由 LLM 客户端
  上报用量（算力计费，与拆分等调用同口径）。
- 执行模型：**同步请求**（与「对话改机位」同先例），整体超时
  `LOCATION_WORLD_GEN_TOTAL_TIMEOUT`（420 秒）→ 504 `generate_timeout`；
  单次生成调用 240 秒、取图 30 秒（`config/constant.py`）。
- 真机：世界 3「保安更衣室」默认图，`deepseek-v4-flash` 26.5 秒一次成功，
  13～17 个体块，左右手性与照片一致（更衣柜在 +X 照片左、洗手台在 -X
  照片右），照片机位锚点由 VL 推导。

## 5. 前端

### 5.1 复用与改造（`web/js/storyboard/`）

- **回放**：`spatial_3d_preview.js` 的 `replayToIndex`（`:1079`）支持
  「world_code + 段内增量链 + camera」合成（§2.3）：先重放 `world_code` 建
  worldGroup（**按 location id 缓存**），再按段起点→本镜顺序重放各镜增量，
  最后应用本镜 `setCamera`。段起点判定同 §2.3（旧数据按 `startScene`，
  新数据按 location 变更）；旧数据（完整序列）走原路径。
  **段首镜不向前回退**（本镜 `is_segment_start=true` 时 `chainStart=index`、
  `chainLength=1`），并以相邻镜 `location_id` 变化作标记缺失的兜底切段——
  所有重放消费方（3D 预览弹窗、`spatial_snapshot` 对话调整、
  `three_shot_capture` 机位截图、`three_topview_capture` 鸟瞰/俯视图）
  都走这一个入口，段边界约束自动全覆盖；回归用例见
  `web/tests/spatial_world_compose.test.js` 的
  `cross-location segment boundary` 描述块。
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
  > **⚠️ 2026-12-07 起**：**分镜级**鸟瞰（`ensureShotTopViewUrl`）只画绿色
  > 本镜机位标记，蓝/红仅保留在 location 级鸟瞰（`ensureTopViewUrl`）。见
  > `docs/storyboard/scene_photo_topview.md` §4。
- 机位编辑、gizmo、对话改机位、生成参考图（`spatial_snapshot.js`）逻辑
  不变；截图（`three_shot_capture.js` / `three_topview_capture.js`）渲染的
  仍是「世界 + 本镜机位」，但输入源变了——**必须改走同一条合成重放路径**，
  不得再各自按镜重放分镜代码（否则拿到空世界）。
- **世界编辑后的失效**：场景世界保存后，前端 previewCache 失效；已落库的
  `three_shot_ref_image`（生图机位截图）是旧世界像素——保存响应带
  `world_updated: true`，前端提示「本场景 N 个分镜的 3D 截图已过期，
  建议重新生成」（按需 `refresh:true` 重截，不自动批量重烧算力）。

### 5.2 场景 3D 编辑器入口（新增；2026-11-24 按真机验收重做）

- 位置：剧本工作台 `web/script_writer.html` 两处入口，都由
  `web/js/script_writer.js` 的 `setupLocationWorldEntry` 接线：
  - **「查看场景」弹窗**（`showLocationViewer`）：按钮「查看 3D 空间」，
    编辑器以**只读**模式打开（可旋转/缩放/平移、看世界代码与诊断；无保存 /
    删除 / 返回初始）；
  - **「编辑场景」表单**（`showLocationEditor`）：按钮「编辑 3D 空间」，仅
    创建者可改（与 `DELETE /spatial` 同口径）；非创建者退化为「查看」。
    **场景还没有 3D 空间且有默认图时，按钮直接是主样式的「✨ 生成 3D 空间」**
    ——打开编辑器并带 `autoGenerate`，加载完成后自动按默认图生成（§4.6）；
    没有默认图时状态行提示「需先上传并保存默认图才能生成」。
  - 入口旁状态行：`已有 3D 空间（布景 N · 道具 M）` / `暂无 3D 空间` /
    `暂无 3D 空间（需先上传并保存默认图才能生成）`。
- 入口上下文解析（`resolveLocationWorldContext`）：已入库列表行自带
  `db_id` / `user_id` / `three_scene_code` / `reference_image`
  （`script_writer_library.toViewerData` 透传）直接用；暂存草稿文件数据不带
  db id，按场景名反查 DB 行（`uk_world_name` 同名唯一）；查不到（未入库）时
  整行不显示。解析带序号，快速切换场景时旧结果作废。入口渲染拆成「解析」
  （`setupLocationWorldEntry`）与「按当前世界状态渲染」
  （`applyLocationWorldEntry`）两步，世界变更后按钮文案一起刷新。
- **鉴权上下文由入口显式传入**（`opts.authToken` / `opts.userId`，缺 token
  回退 localStorage）。`script_writer.js` 的 `AUTH_TOKEN` / `USER_ID` 是经典
  脚本顶层 `const`（词法作用域，**不挂 window**）——编辑器读
  `window.AUTH_TOKEN` 只会得到 `undefined`，拼出 `Bearer undefined` 被服务端
  当作无效 token 且跳过 cookie 翻译（2026-11-23 真机复现：`GET /spatial`
  422、弹窗全黑）。`buildAuthHeaders` 保证没有 token 就不带 Authorization、
  没有 user_id 就不带 `X-User-Id`。
- 编辑器（`web/js/storyboard/location_world_editor.js`，样式独立在
  `web/css/location_world_editor.css`，文案走 `lwe_*` i18n 键）：
  - 渲染：复用 `spatial_3d_preview.js` 的 `replayWorldCode` 沙箱重放；左键
    旋转 / 滚轮缩放 / 右键或 Shift 拖拽平移 / 「复位视角」取景到布景包围盒；
  - 双锚点 gizmo（§2.4）可拖：眼高点位放透明大球做拖拽把手（`dragKind` 与
    `anchorName` 写在把手自身 userData 上，不依赖 gizmo 子节点顺序），拖拽
    沿「眼高」水平面改 eye 的 XZ、target 不动，实时写回 `setAnchor` 行。
    边缘带 / 相互距离等约束**在保存时由后端校验**并以诊断显示（拖拽过程不
    实时校验）；
  - 世界代码文本编辑 = 布景增删移，「重放预览」即时出图。空态 / 锚点提示看
    **代码框当前内容**而非库中状态（空态场景手写布景后预览不盖浮层）；
  - 「保存世界」`PUT /api/locations/{id}`（§4.2），以服务端规范化后的世界
    回填（自动补齐双锚点）；世界代码清空后保存 = 删除（二次确认）；
  - 「返回初始」载入 `three_scene_code_initial`（尚未保存）；已是初始时只
    提示不重放；
  - 「删除 3D 空间」`DELETE /api/locations/{id}/spatial`（§4.5，二次确认）；
  - 「生成 3D 空间 / 按默认图重新生成」`POST /api/locations/{id}/spatial/generate`
    （§4.6）：工具栏最左侧的主按钮，没有默认图时禁用（悬停提示先上传默认图）。
    已有世界、或代码框有未保存修改时先走二次确认条；生成中按钮显示「生成中」、
    其余编辑按钮禁用、画布盖加载浮层（说明通常 30～90 秒）；失败时回到生成前
    的画面（库没变）。生成中允许关闭弹窗——请求在后台继续，完成后照样落库并
    通知入口刷新。成功后以服务端落库的世界回填并重放，状态行给出所用模型与
    体块数；
  - 暂无 3D 空间的空态：引导「生成 3D 空间」，或重新拆分自动上提 / 手写布景；
  - 有未保存修改时关闭 / Esc 走二次确认（放弃修改）；比较前换行归一化
    （§4.2），存量 CRLF 世界不误判；
  - 诊断：`GET /spatial` 的 `diagnostics` 与保存 / 生成响应的 `world_warnings`
    显示在画布左下，按严重级别分色——`error` 红、`warning` 黄、`info` 灰
    （入口候选、锚点来源等说明；此前 info 被降级成 warning 渲染成黄色告警）；
    操作结果写弹窗内状态行（本页没有 `showToast`，旧实现的提示全部静默落到
    控制台）；
  - 渲染器只建一次并复用：每次打开都 `new WebGLRenderer` 会在同一 canvas
    上累积 WebGL 上下文，反复开关后浏览器会强制回收最旧的上下文。
- **会话隔离（2026-12-04，§12.10）**：SESSION 全局共享，`epoch` 单调递增
  （open/close 都递增）；open/ensureEngine/空间 GET/replay/generate/save/delete
  发起时捕获 `{epoch, locationId}`，每个 await 后先校验会话仍是同一个再写——
  旧会话晚到的回调不得写新会话的代码框/savedCode/诊断/状态行/root/RAF/
  busy/generating（finally 只清自己会话状态）；请求 URL 一律用捕获的
  locationId；缓存失效与 `location-world-changed` 显式携带捕获的
  locationId/worldCode 照发（生成中允许关闭的语义不变），但不读 SESSION、
  不触碰新会话 UI。
- 变更通知：保存 / 删除 / 生成后在 `document` 上派发 `location-world-changed`
  （`detail.locationId / action / hasWorld / worldCode`），入口按新的世界状态
  重渲染按钮与状态行。
- **未做**：§2.5 入口候选的绿色标注——当前只在诊断行文字提示，画布内无标注。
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

> **2026-11-21 生成侧世界绑定（scene_3d_world_binding_design.md P0-A）修订**：
> 「LLM 契约基本不变」仅在**首拆**（world 空）场景下成立。重拆（world 已存在）
> 时，`script_split_engine._build_segment_context` 新增注入
> `location_worlds`（该 world 下 three_scene_code 非空的 location 全量，
> 单个 world_code 超 8192 字符截断告警，`enable_three_scene_code=False` 零开销
> 跳过），`llm/script_parser.py` 据此追加「场景权威 3D 布景世界」上下文小节：
> 已列出场景禁止重摆布景（段首镜只写 startScene 行 + makeActor/setCamera）、
> 坐标必须落在世界地面内、门洞=世界代码相邻墙段地面缺口、setAnchor 禁写、
> 场景照片降级为材质参考（优先级：世界代码 > 照片）；未列出场景维持原条款。
> 静态 `THREE_SCENE_CODE_REQUIREMENTS` 文本不改（行为对未注入场景完全一致）。
> 动机：真机分镜5（scene 796）空景——LLM 拆分全程看不到 world，按照片重新
> 发明房间，发布「非空则复用」丢弃新布景却保留坐标，世界坐标系脱钩。
> 分解剥离逻辑对「段首镜无布景可剥」（只有 startScene 行）天然 fail-open 兼容。
>
> **2026-11-24 再修订**：世界小节与「上一镜 three_scene_code」只注入一处（three.js
> 代码条款内，此前 v3 增量空间意图块里还有一份重复）；「段首镜只写 startScene 行」改为
> 「只有空间序列首镜写 startScene，与上一镜同场景连续的本段第一镜只写增量」——与本文
> 核心语义（段起点 = location 变更）一致。详见 scene_3d_world_binding_design.md §2.1
> 的 2026-11-24 修订。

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
      2a. **布景件 id 归一（2026-12-08，§2.3）**：分解前对段首镜代码调用
         `namespace_fixture_prop_ids(code, 剧本道具 id, id→名)`——非手持
         `makeProp` 的 `prop_数字` id 且不属于本次剧本道具 → `fixture_00N`、
         id 缺失补写，手持不动；出 `location_world_prop_id_normalized`
         info 诊断；同段后续镜对旧 id 的 `moveProp('/`aim: '` 引用改写为
         新 id（`rewrite_fixture_prop_references`），旧 id 同时是剧本道具
         id 时保持指向剧本道具并出 `fixture_prop_id_ambiguous_reference`
         warning。复用世界分支另做撞号检测：既有世界 `makeProp` 的 id 与
         本次剧本道具 id 有交集 → `location_world_prop_id_conflict` error
         （提示重新生成场景 3D 空间或在编辑器改 id；世界本体不改）。
      3. 每镜 `prompt_json.three_scene_code` = 段内增量 + 本镜 setCamera
         （布景与 startScene 移除）；
      4. `three_scene_code_initial` 同步为本镜「段内增量 + setCamera」
         的初始副本；
      5. 新建 world 时按 §2.4 追加双锚点：default 取段首镜 setCamera、
         opposite 由 `derive_opposite_anchor` 自动推导（LLM 不写锚点）；
      6. 新建 world 时跑 `audit_entrance`（§2.5），封闭无门出
         `entrance_missing` warning（不阻断，用户在场景编辑器补画）。
```

> **2026-11-21 发布链追加步骤（scene_3d_world_binding_design.md P1-C/P1-D/
> P1-E/P2-F）**：分解从 `build_storyboard_scenes_from_parsed_script` 内部
> 拆出来在 `step_publish` 显式执行（`decompose_parsed_three_codes`），
> 随后、落库 `build_storyboard_scenes_from_parsed_script(decompose_locations=
> False)` 之前追加三步，全部作用于**分解后的真实落库链**：
> ① **发布整链终检**（P1-C）：`_repair_three_scene_framing(final_result,
> {'three_code_aspect': workflow_ratio 画幅})` 全链重放
> `repair_code_sequence + repair_framing_sequence`（纯函数、幂等、零 LLM、
> to_thread）——发布合并裁镜/QC 修正轮/回看补丁等一切写路径在真实落库
> 链上闭环；含 P0-B「整镜 0 人可见」救援（触顶后放宽后退）。
> ② **道具 makeProp 回收注入**（P2-F）：`_reinstate_prop_builds_from_
> checkpoints` 从各段 checkpoint accepted parsed_result 重建
> `PropBuildRegistry`，对链上「moveProp 引用但无 makeProp 定义」的道具在
> 首次引用镜注入 makeProp（含 build）；找不到 build 保持现状（占位球）。
> 修复/注入写回 `final_result_json` 检查点（发布中断重入幂等）。
> ③ **诊断落库**（P1-D）：分解/一致性诊断写入每镜
> `prompt_json['location_diagnostics']` 并逐条 logger.info（此前只挂内存
> shot 字典，落库不含该字段；预览诊断面板读侧既有，落库即自动可达）。
> P1-E 世界一致性校验（`location_stage_conflict` error / 
> `location_actor_out_of_bounds` / `location_camera_outside_world` warning，
> world_bounds 内缩 0.2m / 外扩 0.5m，fail-open 只诊断不改坐标）在分解循环
> 内对 world 非空场景**每镜**追加，经同一通道落库。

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
- 删除 3D 空间 / 保存语义（2026-11-24）：`tests/api/test_location_spatial_delete.py`
  （10 例——删除清三字段 / 不碰照片资产 / 幂等 / 非创建者 403 / 不存在 404 /
  缺 user_id 400 / PUT 空代码同语义 / PUT 非空保持初始副本与门位同版本 /
  PUT 落库 LF / `unify_code_newlines`）；编辑器纯逻辑
  `web/tests/location_world_editor.test.js`（29 例，含 `Bearer undefined`
  回归锚、FastAPI 422 错误体扁平化、换行归一化、世界概览、诊断级别保留 info、
  生成按钮状态、生成请求与错误码映射）。
- 根据默认图生成（2026-11-24）：`tests/services/test_location_world_generate.py`
  （29 例——回复提取与拆分共用 / `strip_json_code_fence` 与 `parse_script_to_shots`
  原内联逻辑逐分支等价 / 世界构建与无效原因 / 提示词带入拆分条款原文 /
  附图说明与拆分同一份文案 / 模型提示解析（含未指定 vendor 哨兵）/ 重试一次 /
  锚点来源两级 / 各失败分支错误码 / 落库字段）；`tests/api/test_location_spatial_generate.py`
  （10 例——创建者生成并落库 / 请求指定模型跳过世界默认查询 / 已有世界必须
  显式 `overwrite=true` / 非创建者 403 / 不存在 404 / 缺 user_id 400 / 生成错误
  码透传且不落库 / 超时 504 / 畸形请求体按空处理）。
- 编辑器会话隔离（2026-12-04，§12.10）：`web/tests/location_world_editor_session.test.js`
  （6 例，deferred Promise 精确控制响应顺序——A/B 空间 GET 乱序、ensureEngine
  晚到不启动 RAF/不发 GET、A 生成晚到不写 B UI 但缓存失效与事件携带 A 的
  id/代码、A/B 生成 finally 交错不解 B 的 generating 锁、stale 失败不回写
  B 代码框与状态行、B 保存 PUT 用捕获 locationId 且提交 B 的代码）。

## 11. 已知边界 / 风险

- **链式继承靠段链保留**：`makeActor`/`moveActor`/`moveProp` 全部留在分镜
  （§2.3），world ⊕ 段链合成的结果与旧全链重放等价（§10 对拍测试锚定）；
  world 只提供布景基座，不承载演员状态。段首 `startScene` 被剥离后，同 location
  新段再次 `makeActor` 同名角色表示**幂等替换旧实例**，不是新增人物；前端必须同时
  从 root 移除旧人偶，不能只覆盖注册表（2026-11-24 scene830 双李卫国修复，详见
  `spatial_3d_preview_design.md` §13.8）。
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
  用户手编过的世界不受任何拆分影响。想换掉上提的世界只能先在场景 3D
  编辑器「删除 3D 空间」（§4.5）再重拆。
- **删除 3D 空间后的存量故事板**：引用该场景的分镜 3D 预览立即变成空世界
  （`location_world_missing`），已落库的 `three_shot_ref_image` 是旧世界像素，
  重拆前这些分镜的 3D 参考图不可信。对面桶图（`reference_images` 里
  `source=scene_plate_t2i`）是按旧世界俯视图渲染的，删除不连带清理——新
  世界布景变化大时需手动删掉该条目才会重新生成。
- **存量 CRLF 世界**：2026-11-24 之前经编辑器保存的世界在库里是 CRLF
  （§4.2）。解析不受影响，编辑器比较前归一化；重新保存一次即落成 LF，
  不做批量迁移。
- **按默认图生成是单视角估计**（§4.6）：只有一张照片，房间进深、被遮挡的
  墙面和拍摄者身后的部分靠模型按常识补全，体块尺寸是粗估——产出是白模
  体块世界，供分镜定位用，不是精确测绘。真机两次生成（同一张照片）进深都
  估成 9 米（拆分上提的旧世界是 6 米），左右手性两次都正确。尺寸明显不对时
  在编辑器里改代码或拖锚点。
- **生成的左右手性依赖提示词契约**：照片左 = +X 的映射写在
  `THREE_SCENE_CODE_REQUIREMENTS` 与 `scene_ref_image_caption` 里（单一真源，
  `world_chirality_convention.md`）。改这两处文案时生成与拆分会同时变——
  这是刻意的，两边不许分叉。
- **生成必须用支持视觉的模型**：世界默认对话模型不支持视觉时回退首选 VL
  （`IMAGE_DESCRIBE_PREFERRED_*`），一个可用视觉模型都没有则 400
  `no_vl_model`。
- **同步请求的长等待**：§4.6 是一次 HTTP 请求等到生成完成（真机 26.5 秒；
  重试 + 照片机位推导最坏数分钟，上限 420 秒）。部署必须是 uvicorn 直出或
  网关读超时足够长；部署在有 60 秒默认读超时的反向代理后面会先于服务端
  断开（此时服务端仍会完成并落库，刷新页面即可看到）。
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
| 1 schema | `alembic/versions/no_173_20261119_add_location_three_scene_code.py`（`three_scene_code` + `three_scene_code_initial` 两列，幂等）；`model/location.py` 四件套同步 |
| 2 纯函数 | `services/storyboard_spatial/three_code.py`：`split_world_and_camera` / `world_of_sequence` / `compose_chain` / `segment_start_of_chain` / `extract_anchor_cameras` / `derive_opposite_anchor` / `append_anchor_lines` / `audit_anchor_constraints` / `audit_entrance` / `audit_world_code` / `world_bounds`；单测 `tests/services/test_storyboard_spatial_location_world.py`（19 例，含 compose_chain 对拍锚） |
| 3 读路径 | `_build_location_segment_map` / `_build_spatial_scene_preview`（§4.3 三态载荷）/ `_repair_preview_framing_chain`（按段分组 + world seed）/ `_split_preview_segments`；`desc_side_reconciler` 与 `three_space_review` 加 `seed_chain_codes`（compose_chain 归一化链头）；`scene_context` 走 `_compose_location_chain_for_scene`（段内回溯 + world 链头）；`storyboard_conversion._location_segment_start_ids` + `_repair_scene_three_framing` 段分组 + `_scene_to_shot` 的 seq_start 双口径；`GET /api/locations/{id}/spatial`（server.py） |
| 4 落库分解 | `api/storyboard.py `decompose_parsed_three_codes``（§8.1 全部 6 步：段首识别/空则上提/非空复用绝不覆盖/双锚点/entrance 审计/three_scene_code_initial）；双锚点 default 2026-11-20 起由 `photo_camera_solver.solve_photo_camera_sync` 看场景照片推导（失败回退段首镜机位，见 §2.4 口径升级）；挂 `build_storyboard_scenes_from_parsed_script(decompose_locations=)`，仅拆分 publish（`script_split_engine`，`_director_stage_enabled(cfg)`）开启；`THREE_SCENE_CODE_REQUIREMENTS` 第 1 条补封闭房间留门洞规则 |
| 5 前端 | `spatial_3d_preview.js`：沙箱 `setAnchor`（写 `ctx.anchors` 不碰渲染相机）；`replayToIndex` 合成路径（`world_code` → world ⊕ 段链）；`worldReplayCache` 按 location 缓存布景重放模板 + `cloneWorldForShot` 克隆隔离（`isWorldClone` 标记，dispose 跳过共享 geometry/material）；`makeAnchorGizmo` 蓝/红锚点标记（`isCameraGizmo` 不进 PiP）；`finishReplay` 收尾两路径共用；截图/快照/鸟瞰三条链路统一走 `replayToIndex` 零改动接入 |
| 6 场景编辑器 | `web/js/storyboard/location_world_editor.js`（新）：世界渲染/双锚点 3D 拖拽（XZ 平面改 eye，拖改实时写回 setAnchor 行）/代码文本编辑（布景增删移）/「返回初始」/保存 PUT（响应 `world_updated` → 失效 previewCache + worldReplayCache + resetTopViewCache + 过期截图提示）；`PUT /api/locations/{id}` 加 `three_scene_code`（校验全 warning + `reference_yaw` 仅空写入）；`script_writer.html` 按钮入口 + `script_writer.js showLocationViewer` 注入 |
| 7 桶图+鸟瞰 | `scene_plate_angle_service.ensure_scene_plate_phase1`：桶3 触发时机位改用 opposite 锚点（缺失回退现行为），orientation 布景状态取世界代码；`three_topview_capture.js buildAnchorMarkers`（双机位标注：蓝=default / 红=opposite，只进离屏 scene 不进 root/取景框；2026-11-20 双参考增强见 scene_plate_angle_cache.md §0.7）；锚点拖改保存后 `resetTopViewCache()` |
| 8 文档 | 本文档状态改已实施；`spatial_3d_preview_design.md` 头部交叉引用（空间真源改场景级）；`scene_plate_angle_cache.md` 顶部指针改已生效 |

测试：pytest 新增 30 例（`test_storyboard_spatial_location_world` 19 + `test_decompose_locations` 5 + `test_spatial_preview_compose` 6）全过；vitest 新增 16 例（`spatial_world_compose` 6 + `location_world_editor` 3 + 鸟瞰红标 2 + 既有）；桶图 75 例、three_code 25 例既有零回归。

### 12.2 追加（2026-11-24）：入口真机修复 + 删除 3D 空间

起因：用户在剧本工作台打不开场景 3D 空间（弹窗全黑）。真机复现 `GET /api/locations/10/spatial` 带 `Bearer undefined` 返回 422——上表第 6 步的编辑器只做过注入冒烟（整页未在真机验证），实际有五处缺陷：

| # | 缺陷 | 修法 |
| --- | --- | --- |
| 1 | 鉴权头读 `window.AUTH_TOKEN` / `window.USER_ID`（经典脚本顶层 `const` 不挂 window，实为 `undefined`）→ `Bearer undefined` 被当无效 token 且跳过 cookie 翻译 → 422 | 入口显式传 `authToken` / `userId`（§5.2），`buildAuthHeaders` 缺值不带头 |
| 2 | 提示走 `window.showToast`（本页不存在）→ 所有反馈静默落控制台 | 弹窗内状态行 + 画布诊断浮层 |
| 3 | 锚点拖拽失效：`anchorName` 写在 gizmo 组上，命中的是子节点 pin → `undefined` 直接 return | 透明大球把手，`dragKind` / `anchorName` 写在把手自身 |
| 4 | 弹窗 `display:block` + 通用 `.modal-dialog` `max-width:700px` → 贴左上角且被压窄；内联样式 | `.modal.show` 居中 + `.lwe-dialog` 1080px；样式独立 `location_world_editor.css` |
| 5 | 每次打开 `new WebGLRenderer` 不释放，反复开关累积 WebGL 上下文 | 渲染器只建一次复用 |

同批新增：

- `DELETE /api/locations/{id}/spatial`（§4.5）+ 编辑器「删除 3D 空间」；`PUT`
  传空代码走同一语义（旧实现残留初始副本与门位登记）。
- 「编辑场景」表单加入口（之前只有「查看场景」有）；查看=只读、编辑=可改。
- 空态（暂无 3D 空间）提示；手写布景后重放 / 保存。
- 未保存修改关闭二次确认。
- 保存落库换行统一 LF（§4.2）——浏览器 FormData 发文本字段换行即 CRLF，
  用户保存过一次的世界再打开就会被误判「有未保存修改」。
- i18n：`label_scene_3d_space` / `hint_scene_3d_space` / `lwe_*` 共 46 键
  （zh-CN + en `index.json`）。

验证：pytest 新增 10 例 + 空间相关回归；vitest 全量 140 文件 1467 例；
四个红线 lint 通过。真机（新前端 + 新后端临时实例 + 真实库）走通查看 /
编辑 / 锚点拖拽 / 未保存保护 / 删除 / 空态手写保存 / 返回初始 / 清空保存；
并用该功能删除了世界 3「保安更衣室」(location 10) 的 3D 空间。

落地文件：`server.py`（DELETE 路由、PUT 空代码与换行归一化）、
`services/storyboard_spatial/three_code.py`（`cleared_world_fields` /
`unify_code_newlines`）、`web/js/storyboard/location_world_editor.js`（重写）、
`web/css/location_world_editor.css`（新）、`web/script_writer.html`、
`web/js/script_writer.js`（`setupLocationWorldEntry`）、
`web/js/script_writer_library.js`（`toViewerData` 透传 `db_id`）、
`web/i18n/locales/{zh-CN,en}/index.json`。

### 12.3 追加（2026-11-24）：根据默认图生成 3D 空间

用户指令：场景要能**基于已有的默认图生成 3D 空间**，不再依赖剧本拆分时才
重建；并且「提取代码要复用 `storyboard.html` 生成场景 3D 空间的逻辑」——
不另写一套提示词和正则提取。

为此先做了三处**抽公共函数的复用改造**（行为不变，既有测试零回归）：

| 抽出的公共函数 | 原位置 | 现在的使用方 |
| --- | --- | --- |
| `three_code.strip_json_code_fence` | `parse_script_to_shots` 内联的围栏剥离 | 拆分解析 + `extract_three_scene_code_reply` |
| `three_code.extract_three_scene_code_reply` | （新） | 按默认图生成：JSON 取字段 / 裸代码走 `normalize_three_scene_code` |
| `scene_ref_images.scene_ref_image_caption` | `scene_ref_message_content` 内联的附图说明 | 拆分附图 + 按默认图生成（`call_vl(image_caption=)`） |
| `vl_gateway.call_vl` 的 `image_caption` 参数 | （新，可选） | 消息形状与拆分附图一致；其余调用方不变 |
| `photo_camera_solver.solve_photo_camera`（异步版） | `solve_photo_camera_sync` 的函数体 | 同步版委托给它；按默认图生成直接 `await` |

新增：`config/location_world_generate_constants.py`（参数 + 薄包装提示词）、
`config/constant.py`（`LOCATION_WORLD_GEN_*` 超时）、
`services/storyboard_spatial/location_world_generate.py`、
`POST /api/locations/{id}/spatial/generate`（§4.6）、入口与编辑器的「生成」
按钮（§5.2）、i18n 新增 17 键（另有空态说明 1 键文案更新）。

验证：pytest 新增 39 例（服务 29 + 接口 10）；空间相关回归 411 例、
`tests/llm` 273 例通过（3 例「许可证尚未启动」门控失败，未改动的基线上同样
失败）；vitest 全量 140 文件 1477 例；四个红线 lint 通过。真机（临时实例 +
真实库 + 临时场景）接口直调一次成功，界面走通「入口行生成 → 自动生成 →
重新生成覆盖确认（取消不发请求 / 确认后重新生成）」，两次生成的左右手性均与
照片一致。

测试集已知顺序串扰（非本次引入，未改动基线上可复现）：
`tests/services/test_vl_gateway.py` / `test_photo_camera_solver.py` 在主线程跑
过 `asyncio.run` 后，同批后面的 `tests/llm/test_desc_side_reconciler.py` 8 例会
报 `There is no current event loop in thread 'MainThread'`；分开运行全绿。

### 12.4 追加（2026-12-01）：真机缺陷修复——门墙错位 / y 语义漂移 / 挂件同色

真机核对参考照片发现三个系统性生成缺陷（影响世界代码的数据正确性，
渲染器忠实重放错误数据，不是渲染 bug）：

1. **门墙错位**：LLM 把照片里清晰可见的门（305室内、309室内端墙正中的门、
   403室左墙的门）写到了 -Z 近墙——即 default 锚点机位（=照片拍摄点）正
   背后，照片根本拍不到的位置；309室内的报纸墙也随之挂错墙。
2. **y 语义漂移**：部分世界（403室木门/电视机、309室内门板、309门前、
   305门前的墙+门）把 makeStage 的 `y` 按**中心高度**写，渲染器按**底面
   高度**解析 → 门和墙悬空约 1 米。根因：代码要求条款里 makeProp 写明
   「y 为中心高度」而 makeStage 只写「默认落地」，未显式定义 y 语义。
3. **挂件同色**：305室内便签墙颜色与墙面完全一致（0x8a8578 vs 0x9a958c），
   渲染不可见（用户视角=「便签位置不对」）。

处置：

- **提示词加固**（`THREE_SCENE_CODE_REQUIREMENTS`，拆分与世界生成共用真源）：
  makeStage 条款显式定义「`y` 是体块底面离地高度，落地体块一律 y:0 或省略」
  并给出反例警示；门洞条款追加「严禁把照片里清晰可见的门写到 -Z 近墙
  （=摄影师背后）」与「墙上挂件颜色必须与墙面明显对比（便签用黄色系）」。
- **存量数据修复**（11 个世界逐一几何审计 + 参考照片核对）：修复 305室内
  （门→远端墙、便签墙→黄色 0xd8b84a）、309室内（门→远端墙、门板落地、
  报纸墙→远端墙门两侧、窗框提对比色）、403室（门→西墙塑料布衣柜后、
  木门/电视机落地）、309门前与 305门前（全部悬空体块落地）；配电房、
  404室、安和里楼道、楼外楼道口、三层走廊、3号楼楼下核对无误未动。
- **过期派生缓存清理**：世界代码按旧错误世界渲染的派生物，保鲜判定只看
  机位看不出世界变更——清掉受影响场景的 `scene_plate` /
  `shot_top_view_image` / `three_shot_ref_image`（13 分镜）与受影响场景的
  location 级「对面」桶（reference_images，3 场景），下次 ensure 按新世界重建。

### 12.5 追加（2026-12-01）：编辑器初始视角对齐 0° 照片机位

真机投诉「305室内 3D 场景与参考图相反（桌右床左）、0°/180° 视角颠倒」——
排查确认**世界数据几何正确**（§12.4 修复后门在远端墙、桌左床右，与照片逐
项吻合），根因是**编辑器初始机位**：`location_world_editor.js frameAll` 固定
`theta=0.6`，从 (+X,+Z) 对角看房间——与 0° 照片机位恰好相对，正确的数据
呈现 180° 旋转的镜像观感（故事板预览无此问题：它用 `orbitPoseFromCamera`
把主视图对准本镜 setCamera）。

修复：`frameAll` 初始方位角改由 `initialOrbitTheta(defaultAnchorEye, 中心)`
推导——**从 0° 锚点（照片拍摄点）一侧看进房间**，与故事板预览/参考照片
左右一致；无 default 锚点回退原 0.6。纯函数进 `__lweInternals` + 3 例
vitest（±Z 端锚点、退化回退）。配套小修：

- 305室内床体贴墙（x -1.9→-2.0，原与墙留 0.19m 缝，照片里床架贴墙）；
- `GENERATE_SYSTEM_PROMPT` 机位条款去歧义：「入口一端」改为「照片拍摄者
  所在的位置」——拍照者常站房内背对/侧对入口把门拍进画面，旧措辞会把
  机位推向门那一端，与 §12.4「照片可见之门必须在机位前方」条款冲突。

验证：编辑器/鸟瞰/对面图 vitest 86 例通过；世界生成服务测试 52 例通过；
`check_esm_imports` 38 模块匹配。前端静态资源按 mtime 指纹失效缓存，刷新
剧本工作台页面即可看到正确的初始视角。

### 12.6 追加（2026-12-01）：家具按「所靠的墙」归位——305室内 书桌/便签错墙修复

真机投诉「305室内 生成 3D 场景与参考图不符：桌子应在门的左边**且贴着门
所在的那面墙**、便签也在那面墙上，3D 里却离得很远」。复核照片确认用户
正确：门、书桌、便签、椅子、显示器全部在**同一面端墙**（相机正对的深处
墙），沿墙从左到右为 [书桌+便签]→[门]→[挂画]。此前两轮修复（§12.4 门
移远端墙、§12.5 编辑器视角）后，门已正确而书桌簇仍留在 -Z 近端——因为
**生成时 LLM 按「画面左侧」把书桌映射到了 +X 侧墙近端**，与门隔了一整
面墙。

根因：照片→坐标映射文案（`scene_ref_image_caption`，拆分附图与世界生成
共用真源；`THREE_SCENE_CODE_REQUIREMENTS` 第 1 条同款）只写了「照片左
=x 正、右=x 负、近=z 负、深=z 正」，未说明**家具归属按「它贴着哪面墙」
判定**——画面占比大的家具容易被误读为「离相机近」。

处置：

- **存量数据**：305室内 书桌/木椅/显示器/台灯/便签墙/拖鞋 全部移至门
  所在远端墙（z≈2.6~3.14，与门同一面墙，便签墙贴墙上沿改为宽在 X）；
  床/窗/行李箱/门保持 §12.4 修复不变。清理 12 个分镜的过期派生缓存。
- **提示词加固**（两处文案同步）：新增「判断家具属于哪面墙，看它贴着
  哪面墙、与谁同墙，不按画面左/右直接映射侧墙：与门同墙的家具写到门那
  面端墙上（与门同一个 z、沿 X 排开）；判断远近以门、床等已知大件为参照，
  不要只看画面占比——大家具显大不等于离相机近」。
- **影响面**：305室内 的 12 个已拆分镜里，「坐在桌前戴耳机」等 7 镜的
  角色站位绑定的是旧书桌位置——**需重新拆分**剧本以对齐修正后的布局
  （门边机位类分镜不受影响）。其他场景世界（309室内/403室等）复核无
  同类问题。

验证：修正后 305室内 布局逐项对照照片（0° 机位朝 +z：远端墙左→右=
书桌+黄色便签→门→拖鞋，右墙=床+窗+行李箱）；相关测试 66 通过，失败
 6 例与基线完全一致（预存）；lint 0 error。

### 12.7 追加（2026-12-01）：外景立面/台阶建模与 opposite 锚点推导修复——3号楼楼下

真机投诉「3号楼楼下 3D 场景错位、180° 视角错位」。对照参考照片（夜晚
老居民楼单元门口：台阶向上通向抬高的入口、门上有暖灯、自行车在门右侧）
逐项排查，确认四类缺陷，其中两类是**系统推导算法**问题（非 LLM 数据）：

1. **立面构件埋进墙体**（数据）：楼体是一面 14m 实心墙，单元门洞
   （深色块 z∈[0.8,1.0]）整体埋在墙体（z∈[0.6,1.8]）内部，立面看不见门；
   门洞左侧/右侧墙与主墙重复叠加。
2. **台阶反向**（数据）：最高一级（0.48m）在离门最远端、最低级贴门，
   物理上是反坡；且门写在地面上（y=0），入口未随台阶抬高。
3. **opposite 锚点甩到远角**（算法）：`derive_opposite_anchor` 的推进
   分支要求推进距离 ≥ max(2m, 对角线×40%)——外景大地面把包围盒撑到
   14×8.8m，阈值变 6.6m，推进点（3.6m）被判「太近」落入退化分支「取
   最远包围盒角、朝包围盒中心」→ 相机甩到院子对角 (-6.5,-6.5) 斜看，
   与 default 相对偏角 119°（审计告警实锤）；且推进分支不做墙体裁剪，
   推进点本会埋进 1.2m 厚楼体。
4. **审计规则室内导向**（算法）：「贴边拍摄边缘带」「对角线×40% 间距」
   对站院子中央拍楼体的外景默认机位必然误报（截图两条黄色告警）。

处置：

- **存量数据**（location id=10）：楼体拆左右段+门楣墙成真门洞，单元门
  移到洞口平面（z=0.72，y=0.5 从平台面起算）；新增 0.5m 高门口平台，
  台阶改为向门逐级升高（0.38/0.25/0.12，最低级离门最远）；送奶箱移出
  平台区；default 锚点拉到 z=-4.0 微仰拍对齐照片构图；opposite 用修复
  后算法重推（停在门洞口 (0.02,1.5,0.12) 回看 default，审计零告警）。
  该场景尚无引用分镜与派生缓存，无需清理。
- **算法修复**（`three_code.py`，拆分与世界生成共用）：
  - `derive_opposite_anchor` 推进分支新增 `_first_tall_block_t` 墙体
    裁剪——沿视线在第一个高体块（h≥1.2m，墙/楼体）前 0.35m 停下，
    外景不再把 180° 相机埋进楼体；推进接受阈值降为 2m 绝对值（与审计
    下限同口径）；退化分支由「朝包围盒中心」改为「回看 default」，
    保证 ±30° 容差内（远角朝屋心实测偏 119°）。
  - `audit_anchor_constraints` 复用入口审计的封闭房间判定
    （`_is_wall_like` ≥3）：非封闭（外景/开放）场景跳过边缘带告警、
    间距阈值降为 2m 绝对值；眼高与 ±30° 朝向检查对所有场景保留。
- **提示词加固**（`THREE_SCENE_CODE_REQUIREMENTS`）：新增室外立面
  条款——带门洞的墙必须拆左右段+门楣真开洞、立面构件贴墙外皮（禁止
  整体埋进墙体）、台阶沿走向逐级升高且最高级贴入口平台（门 y=平台
  高），禁止反坡；各附真机反例。

验证：新增外景立面推导测试（墙前停下/回看 default/≥2m/审计放宽）+
退化分支回看 default 断言更新，锚点相关 20 例通过；相关批次 191 通过、
6 失败与 stash 基线完全一致（预存）；其余带台阶场景（楼外楼道口/安和
里楼道等）复核方向正确未动；lint 0 error。

### 12.8 追加（2026-12-03）：门前局部场景过度构建 + 守卫互搏幂等修复——305门前

真机投诉「305门前 3D 空间与参考图误差较大」。参考图是门墙近景（防盗门 +
门右侧小电盒 + 深绿墙裙 + 水磨石地面），生成结果却是 **3.2m × 9m 的长走廊**：
两侧 9m 长墙与墙裙、远端另一端墙、左墙中段还挂了一扇照片与剧情都没有的
「蒙灰小窗/窗框」；default 机位距门约 8m，编辑器初始视角像一条隧道。

**根因（生成端）**：

1. 通用首镜条款面向完整房间，要求摆全地面/墙/门窗、封闭房间留入口、机位
   总览空间；世界生成专用包装没有「只建照片可见局部」的反向约束，模型为
   满足完整性把「一小段走廊」扩写成 9m 封闭通道。
2. `location.description` 写有「对面一侧是斑驳墙皮与蒙灰小窗」，模型把
   「对面」错误落到走廊纵墙中段，照片不可见的内容被当成建模依据；缺少
   照片对照审查，错误直接落库。

**处置（生成端）**：

- `GENERATE_SYSTEM_PROMPT` 新增最高优先级「照片取景边界原则」：只建照片
  实际可见局部 + 描述明确点名的剧情必需固定设施；门墙近景地面向镜头方向
  通常 2~4m；禁止为凑「封闭房间/留入口」延长通道、新建对面墙或窗；描述
  方位词必须按所属墙面落位，无法判断则不建。`GENERATE_USER_PROMPT_TMPL`
  同时声明「描述与照片冲突时以照片为准」。
- 当时曾加入 `solve_photo_camera_with_review` + `world_scope_span_issue`
  的 VL 布局审查重试；**同日下午真机复现证明该审查的方位判断不可靠，已
  整体废止并移除**，改为旧世界坐标锁定 + 主门中心对齐（§12.9）。

**存量数据（location id=11）**：世界收缩为 3.2m × 5.2m，门墙补深绿墙裙、
猫眼、地垫与右侧门铃底盒；删除无依据的小窗/窗框；剧情明确需要的配电箱、
走廊顶灯、远端门框保留；default 锚点移到距门约 3m 的近景机位。旧「对面」
桶图引用清除（物理文件保留，下次按需重建）；分镜279 经碰撞守卫微调
（x 0.20→0.09）避开远端门框。

**附带修复（重守卫互搏，非本次截图直接问题）**：重跑世界漂移守卫时发现
碰撞守卫与槽位锚定守卫对故事板8 分镜220/221 的同一站位互相覆盖——碰撞守卫
把猫眼锚定点 `(0.18,0.86)` 改写回 `(0.2,0.31)`，槽位锚定又以
`insert_move_actor_with_facing` 在 `setCamera` 前插入新行，每轮净增一条
重复 `moveActor`（今天此前 6 轮世界重生成已累积各 11 条）。修复：

- 槽位锚定发现本镜已有该角色调用时，改用
  `three_collision.rewrite_actor_call(..., facing=)` **改写最后一次调用**
  （同步更新 facing、保留 pose），只有角色仅来自前镜时才插入增量；
- `reguard_storyboards_for_location_world` 在最终代码与落库值一致时跳过
  写库；
- 220/221 的连续重复行去重（各删 10 条），终态仍为 `(0.18,0.86)`；清理后
  两条守卫的最终输出与库中代码完全一致，序列不再增长。

验证：世界生成/照片审查/槽位锚定/碰撞/自动生成等 144 例通过；真实库上
220/221 守卫结果 `final == db` 且行数恒定；`lint_blocking_calls.py` exit 0。

### 12.9 追加（2026-12-03 下午）：VL 布局审查废止 + 重新生成坐标锁定——305门前二次事故

§12.8 的范围约束生效（不再生成 9m 长廊），但用户连续多次「重新生成」后
出现更严重的错位。复查 13:33–13:37 的真实 LLM 日志确认两个独立根因：

1. **VL 审查指鹿为马**：审查模型（doubao-seed-2-0-lite）反复把「门在 +Z
   端墙、x≈0」的正确第一稿判成「门应在 ±X 侧纵墙」，并要求把照片外的
   走廊建得更长。第一次输出（13:36:24：门居中端墙、门铃在照片右侧、配电箱
   在左侧、3.2×4.2m）本已基本可用，却被审查否决；第二稿被带偏到门组整体
   移至 x≈-1.1，最终落库的三条 warning 也都是错误方位判断，直接展示给用户
   形成「生成逻辑重大问题」的观感。
2. **重新生成没有坐标连续性**：每次生成都会另起一套坐标。门墙从旧世界
   z≈6.4 漂移到 z≈2.7/1.5，而故事板3 分镜270–278 的演员仍在 z≈4.3–4.55，
   全部落到新地面/门墙之外；只有分镜279 被碰撞守卫局部推动。世界本身即使
   好看，也与既有分镜链彻底脱节。

处置：

- **废止 VL `layout_issues` 审查**：生成流程恢复为「有效候选即采用 + 既有
  数量级校验」，照片 VL 只负责 default 机位推导，不再参与结构对错判断、
  重试或 warning。相关 `solve_photo_camera_with_review` /
  `world_scope_span_issue` / `location_world_photo_mismatch` 全部移除。
- **旧世界坐标锁定（prompt）**：重新生成时把旧布景代码作为
  「上一版布局 · 坐标锁定」注入，明确主门/主墙位置与朝向、地面原点、
  拍摄方向不得改变，只允许局部删除/缩短/修正。
- **主门中心对齐（确定性兜底）**：`align_world_to_previous` 从新旧世界识别
  主门扇（高 ≥1.8m、薄板、宽 0.6–1.8m；排除门墙/门框/门楣/配电箱等），
  计算 dx/dz 后平移全部 `makeStage`/`makeProp`，回退 `setCamera` 同步平移；
  位移 >20m 不强移，门轴由 X 变 Z（端墙↔侧墙）时给 warning。真机第一稿
  复算：旧门 `(-0.55, 6.22)`、新门 `(0, 2.56)`，平移 `(-0.55, +3.66)` 后
  精确重合。
- **提示词再收紧**：描述中位于「对面/另一侧/远处/走廊深处」的物件一律不建，
  不得为其补墙或挪到可见侧墙；正对门/主墙时门、门框、门铃、配电箱必须在
  同一端墙沿 X 排开，门居中与否按照片，禁止整体偏到一侧或拆到互相垂直的
  两面墙。
- **存量恢复**：location 11 恢复为 3.2×5.2m、门 z≈6.2 的版本（与分镜
  z≈4.3–5.1 同坐标系），当前错误版本备份在 `temp/reguard_backup/
  loc11_world_bad_1337.txt`；恢复后故事板3 碰撞/槽位守卫均零修复。

验证：`test_location_world_generate.py` 34 例通过（含主门识别排除门墙、
makeStage/makeProp 两类参数平移、相机平移、无门 fail-open、重新生成 prompt
锁定与端到端对齐）；相关碰撞/槽位/自动生成测试同批通过。

> 运维注意：本地 13010 的 uvicorn 未开 `--reload`，修改 Python 后必须重启
> 应用进程树（run_prod/uvicorn）才生效。2026-12-03 14:06 的「重新生成」仍在
> 走已删除的审查逻辑，就是因为服务进程启动于 13:31、晚于代码修改但未重启；
> 重启后新进程 14:28 启动，日志与行为才切换到坐标锁定版本。

### 12.10 追加（2026-12-04）：编辑器 SESSION 会话隔离——A 晚到不写 B

**事故链**：「生成 A → 关闭弹窗 → 打开 B → A 的生成响应晚到」。编辑器
SESSION 全局共享，旧实现的异步回调直接 `applyPersisted` / `writeEditorCode`
/ `setStatus` / `replayWorld`，把 A 的世界写进 B 的编辑器（代码框、
savedCode、诊断、状态行、画布 root）；用户此时点「保存世界」会把 A 的
世界 PUT 到 B 的 locationId 上，覆盖 B 的 3D 空间。同类竞态存在于空间
GET（A/B 乱序）、ensureEngine（晚到多起一个 RAF）、生成 finally（A 的
finally 清掉 B 的 busy/generating）与失败回写（A 的 catch 把代码框回写成
savedCode，冲掉 B 的未保存修改）。

修复（`web/js/storyboard/location_world_editor.js`）：

- SESSION 增加单调 `epoch`，open/close 都递增；所有跨 await 操作
  （open/ensureEngine/空间 GET/replay/generate/save/delete）发起时
  `captureSession()` 捕获 `{epoch, locationId}`，每个 await 后先
  `isCurrentSession()` 校验再写 UI/SESSION；`replayWorld` 在动态 import
  前捕获世界代码；POST/PUT/GET 的 URL 一律用捕获的 locationId；finally
  只清自己会话的 busy/generating。
- 缓存失效（`invalidateCaches(locationId)`）与 `location-world-changed`
  （`notifyChanged(action, {locationId, hasWorld, worldCode})`）显式携带
  捕获值照发——「生成中允许关闭、完成后照样落库并通知入口刷新」的语义
  不变（服务端已落库），但不读 SESSION、不触碰新会话 UI。

测试：`web/tests/location_world_editor_session.test.js` 6 例，全部用
deferred Promise 精确控制响应顺序（A/B 空间 GET 乱序 / ensureEngine 晚到 /
A 生成晚到 / A/B 生成 finally 交错 / stale 失败 / B 保存仍提交 B 代码），
既有 `location_world_editor.test.js` 32 例零回归。注意一个测试侧陷阱：
两个并发 `await import()` 的解析顺序不保证 FIFO，用
`mockImplementationOnce` 模拟「A 的引擎挂起」前必须先 flush 微任务让 A
确定挂在 loadThree 上。

### 12.11 追加（2026-12-08）：布景件独立 id 命名空间——world311 分镜7「笔记本应在画面外」误判案

分镜7 的成图审查 fail（「笔记本电脑应在画面外」），而 3D 空间里笔记本就在
苏雨晴手里、画面正中。三个同源根因中的**根因 3** 在本方案处理：布景世界
`makeProp('水晶吊灯', …, {id: 'prop_001'})` 与第一镜剧本道具扫帚
`prop_001` 撞号——沙箱按注册键（`options.id || 首参`）登记，扫帚覆盖吊灯后
又被 `moveProp('prop_001', 0, 2)` 挪到吊灯位置。布景件此前没有可用的 id
命名空间（首镜条款要求每盏灯有自己的 makeProp id，`makeProp` 条款又要求
id 必须是剧本道具 id）。

本节改动（常量真源 `config/three_scene_constants.py`
`ThreeSceneFixtureIdConstants`）：

1. **提示词**（enterprise `split_prompts.py`）：`makeProp` 条款补「布景件
   `id` 用 `fixture_序号`，禁止写 `prop_数字`」；首镜条款改为「每盏灯用
   自己的 makeProp，id 用 fixture_序号」；世界注入硬性规则块加第 6 条
   （fixture 固定件不得 moveProp/hold，prop_数字 只对应剧本道具）。
2. **自动写入口归一**（纯函数幂等，见 §2.3/§8.1）：拆分上提与按默认图生成
   世界落库前调用 `namespace_fixture_prop_ids`。
3. **人工保存只告警**：`audit_world_code` 新增
   `location_world_prop_id_in_script_namespace` warning（§4.2）。
4. **复用世界冲突检测**：`decompose_parsed_three_codes` 复用分支新增
   `location_world_prop_id_conflict` error（§8.1 步骤 2a）。

配套修复（另见 `spatial_3d_preview_design.md` §12.10、
`script_split_quality_spatial_dependency_design.md` §11.4）：后端道具链
重放按沙箱注册键对齐（根因 1）、`props_present` 文本兜底（根因 2）。
重拆前需重新生成一次撞号场景（如大堂 location 6901）的 3D 空间，才能
看到完整效果——这是验证前提，不是数据订正（开发环境不处理历史数据）。
