# 场景（location）级 3D 空间：空间上提到场景，分镜只留机位

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。
>
> **文档分层（2026-12-08）**：本文的**生成/修复实现细节**已迁入企业包文档 `docs/storyboard/location_3d_space_generation.md`（该路径是运行时 clone 的独立企业仓，社区仓上不可点）。本文只保留**数据契约、接口语义、界面可见行为与已知边界**；迁走的内容在原章节号处留指针块，章节号不重排（其它文档里的 `§N` 交叉引用照常有效）。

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
- **生图链回溯同样不可跨越**（2026-12-15 补齐）：主仓
  `services/storyboard_agent_cli_service.py::_compose_location_chain_for_scene`
  向前回溯段链时**先判 `startScene`、后判 location 变更**——前镜属于**另一个
  location** 且带 `startScene`（旧数据 / 段首未瘦身形态）时，它被当成「本镜的
  段首」整段吞进链，同时因「段首含 startScene」跳过加载本场景世界。真机（故事板
  158 分镜3，2026-12-15）：门厅镜的链头变成客厅段首镜（分镜2）的整段代码，构图
  指令多出客厅的夏朋捷太太 / 爱莉丝两个角色与折扇、布景也整套换成客厅——而 3D
  预览按 location 变更判段首，渲染的是门厅世界 + 2 个人偶，**文字指令与参考图互相
  矛盾**（`shot_conformity` 经 `chain_codes_for_scene` 复用同一函数，审查的「文字
  事实」同样被污染）。修复：回溯时**先判 location 变更（跨段 → 不并入、直接停）、
  再判 `startScene`（同段旧数据段首 → 并入并停）**；世界加载条件不变（改后链头只
  可能是「同段旧数据段首」或「本镜代码」，两种都对）。同 location 段首、location
  缺失、无代码镜三类旧数据行为不变。回归：
  `tests/services/test_quality_first_frame_three_split.py::test_location_chain_stops_at_other_location_segment_head`
  与 `::test_location_chain_keeps_same_location_legacy_segment_head`。
- **角色在场判定与定向补写（2026-12-10）**：段边界清空链之后还有一类缺口——
  「提示词点名、但本段链上根本没有这个角色」。`three_code_entity_not_in_segment`
  只报「代码里 `moveActor` 引用了本段没创建的角色」，回看复验只报「链上有但被
  机位判出画」，**这一类无人覆盖**。真机（故事板 144）：分镜 9 回到门厅时模型
  只写了 `makeActor('夏朋捷太太')`（约瑟夫、德雷伯在 `spatial_layout` 里是
  `offscreen_continuity`），分镜 13-16 又只写 `setCamera`——3D 空间里没有这两个
  人偶，而分镜图提示词里有。新增公共纯函数
  `services/storyboard_spatial/three_actor_presence.detect_missing_actors`：按
  `location_segment_starts` 切段重放（`makeActor` 与 `moveActor` 都算在链上，
  与预览端隐式创建一致，因此「靠 `moveActor` 隐式创建」的镜不会被误报），
  本镜提到的角色（`characters_present` + 画面/视频提示词的 `【【名】】`，只认
  注册表角色，不含对白说话人）不在链上即候选，每个（角色, 段）取最早被标记的
  镜作锚点。**提到 ≠ 在场**：候选只说明「可能在这个场景里」，是否补由模型逐
  角色判定（段级定向补写，回看之前单独占一个 tick，见 §8.1 与企业包
  `spatial_3d_preview_repair.md` §14.4）；模型判不在场只留
  `three_actor_fill_absent` 诊断，后端不替模型决定、也不沿用旧站位静默补位
  （位置只有模型能给，沿用旧位置会污染机位投影与 3D 参考图）。发布期再兜底
  `three_code_actor_not_on_chain` warning（模型已判不在场的不再报）。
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
- **摆放约束**（保存/拖拽时校验，violation 只出 warning 不阻断）：四个约束维度——
  包围盒内缩、边缘带、两锚点相互距离、朝向相对；具体数值阈值见企业包文档。
- **生成规则（LLM 契约不变，锚点由系统写）**：default 由场景照片推导、opposite
  由布景包围盒推导，均由系统写入，LLM 不写锚点。
- **消费方**：
  - `reference_yaw` 初始化 = default 锚点的**罗盘方位角**（§4.2，仅空时写入；
    2026-12-19 起机位 yaw 与本列统一为罗盘口径，见
    `spatial_3d_preview_design.md` §30.7.30 与 `scene_plate_angle_cache.md` §0.13）。
    **绑定 GLB 的场景只认 `location.anchor_json`**，没有即无基准、不回退本节的
    体块世界 setAnchor（体块世界与 GLB 是两套世界）；缺锚点时由 GLB 锚点生成
    通道补齐（VL 看 `spatial_json` 布局清单推照片机位，生成后锁定，
    `spatial_3d_preview_design.md` §30.7.31）；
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

> **商业实现细节不在本文**：本节讲双锚点的推导算法——default 的照片机位推导与几何
> 钳制、opposite 的包围盒推进与退化分支，以及摆放约束的数值阈值。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§2.4 双锚点机位：锚点推导算法」。

### 2.5 入口完整性：封闭房间必须留门洞（角色不能凭空进屋）

布景世界里「房间类」场景必须有合理入口，否则角色入场没有来处——分镜写
「推门进来」，3D 空间却是四面整墙，人偶只能凭空摆在屋内，机位截图与生图
都看不出进门动线。

- **入口诊断**：入口候选（门洞/门体）由系统审计得出；全封闭且无门体时出
  `entrance_missing`（warning，fail-open，不阻断拆分）。

> **✅ 门位登记 entrances（2026-11-21 门位纠偏追加）**：入口候选不再只是
> 诊断信息——拆分落库（`api/storyboard.py` 空则上提分支）与场景编辑器保存
> （`server.py` PUT /api/locations/{id}）时经 `extract_entrances(world_code)`
> 把入口候选固化成 `location.entrances`（JSON：{code_hash, entries[
> {edge,from,to,center,width,kind}]}，迁移 no_169）。对面图生成
> （`scene_plate_angle_cache.build_orientation_lines(stored_entrances=)`）
> 优先读登记快照确定门的位置并输出显式门洞行，code_hash 与布景代码一致才
> 采用、否则回退实时 `audit_entrance`——「拆分时认可的门」与「对面图画出的
> 门」永久同口径，场景被编辑过绝不用过期门位。
- **编辑器**：入口候选在缺口处标注（绿色标记），缺入口时提示补画；
  与 §2.4 双锚点互不干扰。

> **商业实现细节不在本文**：本节讲入口完整性的生成侧提示词条款与 `audit_entrance`
> 几何判定算法（房间类识别、地面覆盖区间汇合、缺口/短门块阈值与浮点容差）。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§2.5 入口完整性：生成与判定」。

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
  与现状「首镜机位反推 reference_yaw」对齐）。yaw 一律是**罗盘方位角**
  （0=北=-Z、90=东=+X，顺时针，2026-12-19 起；存量值由 alembic
  `no_191_20261219_ref_yaw_compass` 换算）。已有值**不自动改**——桶图以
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
  绑定 GLB 的场景没有 `anchor_json` 时不自愈也不沿用库内值——按无基准处理
  （`spatial_3d_preview_design.md` §30.7.30）；创建者在编辑器里重新保存一次
  场景即后台按世界元数据补锚点并对齐基准（打开面板 / 读取不触发，§30.7.31）。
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

> **商业实现细节不在本文**：本节讲按默认图生成场景 3D 空间的 VL 生成链路、提示词
> 与失败回退。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§4.6 根据默认图生成场景 3D 空间」。

### 4.7 对话调整布景（新增，2026-12-11）

`POST /api/locations/{location_id}/spatial/adjust`

在场景 3D 编辑器里用自然语言对**当前世界代码**中的 `makeStage` 体块与
`makeProp` 物件做移动 / 删除，并可新增 `makeStage` 物块（墙、台阶、地面、
柜体等）与 `makeProp` 小型道具。与分镜级
`POST /api/storyboard/scene/{id}/three-scene-chat`（角色站位、道具落点、机位）
的区别：本接口只处理 location 级布景，不涉及演员与逐镜机位。

- 权限：仅创建者；未注册 3D 空间 Provider 时与 `/spatial/generate` 同口径
  返回 403（`enterprise_only`）。
- 请求体（JSON）：
  - `message`：指令，必填，最长
    `LOCATION_WORLD_ADJUST_MAX_MESSAGE_CHARS`（500）；
  - `world_code`：编辑器当前代码（可含未保存修改），可选；缺省读库。
    上限 `LOCATION_WORLD_ADJUST_MAX_CODE_CHARS`；
  - `history`：最近对话 `[{role, content}]`，用于「再往左一点」等指代，
    服务端只保留最近 `LOCATION_WORLD_ADJUST_MAX_HISTORY_TURNS` 条；
  - `model` / `model_id` / `vendor_id`：可选；未指定时读世界默认对话模型
    （`get_default_llm_model`，回退分支含 `asyncio.run`，必须在线程池执行）。
- 响应：`{success, operations, ignored, reason, model}`。`operations` 是经
  服务端校验的**结构化操作**，不是整份世界代码：
  - `move`：`{action, kind, target, x, z, y?}`，绝对坐标；`x/z` 缺省时保持
    原值，`y` 仅在明确要求改高度时返回；
  - `delete`：`{action, kind, target}`；
  - `add`：stage 形如
    `{name, x, z, y, width, depth, h, color?}`，prop 形如
    `{name, x, z, y, shape, dir?, id?}`；尺寸/坐标均按常量 clamp。
- 校验：target 必须命中由当前代码解析出的对象清单（stage 用首参名称，
  prop 用 `options.id || 首参` 注册键）；坐标 / 高度按
  `LOCATION_WORLD_ADJUST_*` 常量 clamp；单次最多
  `LOCATION_WORLD_ADJUST_MAX_OPERATIONS`（12）条，非法操作计入 `ignored`
  并丢弃。prompt 同时注入 0° 锚点的画面 right/forward 单位向量，供 LLM 把
  「向左 / 靠近镜头」换算成世界坐标；无有效锚点时按 from -Z looking +Z
  （forward=(0,1)，right=(-1,0)）。画面 right 取 lookAt 相机基真源
  `three_framing_repair._camera_basis` 的 x 轴（口径见
  `world_chirality_convention.md` §2：水平面上 right = (-fz, fx)，默认照片
  机位画面右 = -X），不手推叉积。
  **2026-12-16 复核修复**：曾写成 `up × forward`（算出来是画面左），带横向
  方位词的指令（「向右移」「靠左」）左右反向执行；现由测试锁定默认机位 /
  正对 -X / 斜看三种几何与真源一致。
  **「前 / 后」默认约定（2026-12-16）**：dev2 实测「楼梯向后移动两米」正确、
  「楼梯向前移动两米」仍往画面深处走——提示词此前只给了 right/forward 向量、
  没定义「前/后」，模型把「向前」直接对应到名为 forward 的向量；带「镜头」
  二字的指令（「向镜头前移」「靠近镜头」）才正确。现提示词明确：
  `向前 / 往前 / 前移 / 靠前` = 靠近镜头（减 forward），`向后 / 往后 / 后移 /
  靠后` = 远离镜头（加 forward）；用户明确说「往深处 / 往里 / 远离镜头」或
  「靠近 / 朝镜头」时以明确说法为准。词表是模块常量
  `TOWARD_CAMERA_WORDS` / `AWAY_FROM_CAMERA_WORDS`，提示词引用它。**当前只有
  提示词层约定，服务端没有方向核对**：模型仍可能偶发反向，是否加「按同一份
  词表核对位移、反向则镜像修正」的确定性校验待定（用户 2026-12-16 明确暂不做）。
  场景编辑器画布右上角同步加了空间方位球（§5.2 / §12.14），用户可直接对照罗盘
  方位判断模型这次的理解是否反了。
- **不落库**：接口只返回操作。前端 `applyWorldOperations`
  （`web/js/storyboard/three_scene_code_edit.js`）按调用精确改写代码框：
  stage 改第 4/5 个位置参数，prop 改第 2/3 个位置参数与 `options.y`；删除
  整条调用（多行 `build` 函数由括号匹配整体删除）；新增语句插在首个
  `setAnchor` 之前，新增 prop 缺省 id 自动分配 `fixture_chat_N`（避开剧本道具
  `prop_数字` 命名空间）。`setAnchor` 双锚点与无关对象保持不动。
- **桌椅成组联动（2026-12-11）**：移动名称含「桌 / table / desk」的
  `makeStage` 时，前端自动寻找名称含「椅 / 凳 / chair / stool」且满足以下
  条件的邻近对象，按相同 `dx/dz` 一起平移（只改 x/z，不改椅子高度）：
  - 移动前与桌子的 AABB 水平间隙 ≤ `1.2m`（`GROUP_LINK_MAX_GAP`，覆盖桌椅间通道）；
  - stage 椅子底部 `y` 与桌子相差 ≤ `0.3m`（`GROUP_LINK_MAX_Y_DELTA`）；
  - 最多联动 `8` 个，行道树 / 护栏 / 小屋等非椅凳对象不会被带走。
  明确移动单把椅子、或移动非桌子对象时不触发联动。`applied` 中联动项标记
  `linked: true` 并携带 `from/to`，对话气泡显示主对象 `x: from → to` 与
  联动椅子名称；LLM prompt 同时要求不要在 operations 里重复列出旁边的椅子。
  背景：街边茶饮摊「咖啡桌左移」时桌子 x `0 → -0.8`，直接撞进 x=-0.95 的
  左椅（半宽之和 0.8m，中心距仅剩 0.15m），视觉上误认为只移动了椅子。
- **删除统一二次确认（2026-12-11）**：对话返回的每个可定位 `delete`（包括
  树、护栏等非家具对象）都先在弹窗内显示确认条，用户点「确认删除」后才应用；
  取消则不删除任何对象。删除桌椅时还会列出邻近但**未被点名、将保留**的关联
  桌椅——确认不会扩大删除范围，仍只执行 LLM 返回且用户明确点名的 delete。
  等待确认期间若用户手改了世界代码，本次操作作废并提示重新发送，避免把旧
  坐标应用到新代码。完全找不到目标的 delete 不弹确认，直接走“未找到”提示。
- 保存语义：对话调整只改代码框并重放预览，**仍需点「保存世界」**走
  `PUT /api/locations/{id}` 才落库并失效分镜缓存；前端保留最近 10 份调整前
  代码快照供「撤销上次调整」。重放出现 JS 执行错误时自动回滚到本次调整前。
- 非阻塞：LLM 初始化与 `client.call_api` 均经 `asyncio.to_thread`，服务层
  `asyncio.wait_for` 超时（`LOCATION_WORLD_ADJUST_LLM_TIMEOUT`），端点整链
  兜底 `LOCATION_WORLD_ADJUST_TOTAL_TIMEOUT`。
- 实现：`services/storyboard_spatial/location_world_adjust_chat.py`；
  对象解析复用 `three_code.parse_stage_blocks` / 新增 `parse_prop_blocks`；
  常量在 `config/constant.py`。测试：
  `tests/services/test_location_world_adjust_chat.py`、
  `tests/api/test_location_spatial_adjust.py`、
  `web/tests/world_code_operations.test.js`。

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
- 机位编辑、gizmo、对话改机位、空间快照保鲜（`spatial_snapshot.js`，自动链路）逻辑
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
  - **空间方位球（2026-12-16）**：画布右上角常驻三维方位球（`#lwe-compass`），
    与分镜 3D 预览同一实现 `web/js/storyboard/three_compass_overlay.js`
    `createCompassOverlay`（见 `spatial_3d_preview_design.md` §9.2.1.1）——
    北（红，+Z）/东（绿，+X）/南/西（灰）/上（蓝，+Y）五根轴随视角实时旋转，
    悬停提示方位口径；编辑器画布不透明（渲染器未开 alpha），罗盘区域用画布
    底色 `0x101826` 清屏。指针事件绑在**画布容器**而非 canvas 上（罗盘盖在
    canvas 上方，绑 canvas 会让它变成拖拽 / 滚轮的死区），左上角图例限宽避开
    罗盘；
    > **2026-12-18 起本节描述的页内编辑器已下线（GLB 唯一权威，见
    > `spatial_3d_preview_design.md` §30）**：场景 3D 编辑器整体换成 iframe 宿主的
    > 网页版编辑器（`editor.html`，右上角自带方位指示器，口径北=-Z / 东=+X），
    > 页内画布 / `#lwe-compass` 罗盘 / 世界代码文本编辑 / `lwe_compass_title`
    > 均已移除。`three_compass_overlay.js` 保留给分镜 3D 预览，并支持场景朝向
    > 元数据（`basis` / `setBasis`，见 `spatial_3d_preview_design.md` §9.2.1.1）。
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
  - 「💬 对话调整布景」`POST /api/locations/{id}/spatial/adjust`（§4.7）：
    位于状态行下方、说明文字上方，支持多轮消息气泡、Enter 发送 /
    Shift+Enter 换行、最近 6 条历史与「撤销上次调整」。LLM 返回的
    move/delete/add 操作由 `three_scene_code_edit.js` 精确应用到代码框并重放；
    调整不落库，确认后仍点「保存世界」。请求期间禁用编辑按钮，允许关闭弹窗，
    晚到响应按会话戳作废；只读模式隐藏整个对话区；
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

> **商业实现细节不在本文**：本节讲拆分链路里**生成侧**的世界绑定注入（重拆时把
> 已生成场景的世界作为上下文注入 LLM 契约）与该条款的 2026-11-24 修订。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§8.1 生成侧世界绑定（LLM 契约注入）」。

### 8.1 落库顺序（写死）

```
LLM 原始链（每镜带 startScene / 增量 / setCamera）
  → v3 物化审计 + 取景守卫 + 碰撞守卫（照旧）
  → 角色定向补写（有候选时单独占一个 tick，回看之前；§2.3）
  → 空间回看（照旧，消费补写后的完整链）
  → 描述方位校对（照旧；进回看的段在回看补丁落地后校对）
  → **分解落库**（新步骤，最后，api/storyboard.py :1088 一带）：
      3. 每镜 `prompt_json.three_scene_code` = 段内增量 + 本镜 setCamera
         （布景与 startScene 移除）；
      4. `three_scene_code_initial` 同步为本镜「段内增量 + setCamera」
         的初始副本；
```

> **商业实现细节不在本文**：本节讲落库分解里的生成侧步骤——段首镜识别、空则上提/
> 非空复用、布景件 id 归一、新建 world 时的双锚点与入口审计。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§8.2 落库顺序：生成侧步骤」。

> **商业实现细节不在本文**：本节讲发布链追加的三步——发布整链终检、道具 makeProp
> 回收注入、诊断落库与世界一致性校验。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§8.3 发布链追加步骤」。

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
| 生图构图投影 `scene_context` → `build_directive_for_scene` | `storyboard_agent_cli_service.py` | 投影改走合成重放 |
| 导演台转换 `_repair_scene_three_framing` | `storyboard_conversion` | 走合成重放 |
| 前端截图 `three_shot_capture.js` / `three_topview_capture.js` | 生图机位/俯瞰截图 | 走前端合成重放（§5.1） |

> **商业实现细节不在本文**：本节讲随实现迁入企业包的读侧消费者——描述方位校对
> （`desc_side_reconciler`）、空间回看（`three_space_review`）、颜色行/朝向档位
> （`three_collision`）的合成重放改造。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§8.4 企业侧读侧消费者改造」。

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
  **2026-12-16 补**（§12.15）：一行到底的分镜代码（语句间只有 `;`）也要剥
  干净；字符串 / 注释里的 `;`、括号、调用名不参与切分与分类；
  `find_world_narrative_calls` 只报真实的叙事态 / 机位调用。上提侧
  `tests/api/test_decompose_locations.py`（单行代码上提干净世界；混有角色
  调用时拒绝上提 + `location_world_has_narrative_calls` 诊断）；生成侧
  `tests/services/test_location_world_generate.py`（单行回复剥干净；漏网时
  `ok=False` 带原因重试）。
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
- 编辑器会话隔离（2026-12-04，§12.10）：`web/tests/location_world_editor_session.test.js`
  （6 例，deferred Promise 精确控制响应顺序——A/B 空间 GET 乱序、ensureEngine
  晚到不启动 RAF/不发 GET、A 生成晚到不写 B UI 但缓存失效与事件携带 A 的
  id/代码、A/B 生成 finally 交错不解 B 的 generating 锁、stale 失败不回写
  B 代码框与状态行、B 保存 PUT 用捕获 locationId 且提交 B 的代码）。

> **商业实现细节不在本文**：本节讲按默认图生成链路的商业测试用例（生成服务 29 例、
> 接口 10 例）。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§10 测试（商业生成链路）」。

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
- **生成提示词已从 0 重写（2026-12-11）**：场景 3D 空间生成不再沿用「任务包装 +
  拆分首镜条款 `THREE_SCENE_CODE_REQUIREMENTS`（1 万字，约 64% 讲分镜的角色/
  道具/站位/景别/画面描述）」，改为自包含的**四步工作法**提示词
  （读照片定墙和相机 → 逐件判贴墙 → 定尺度 → 写代码），并要求模型先在
  `layout` 字段逐件写明贴墙判断与依据、再写 `three_scene_code`（解析器只取代码，
  `layout` 可落库做诊断）。也不带 `scene_ref_image_caption`——那份文案里的
  「照片左物体 x 为正」画面平面映射是 world320 楼梯离墙 0.6~1.0 米事故的根源。
  拆分链路仍用 `THREE_SCENE_CODE_REQUIREMENTS` 与 `scene_ref_image_caption`，
  两者互不影响。详见企业包
  `docs/storyboard/location_3d_space_generation.md` §12.10（精简版）与 §12.11
  （从 0 重写版，含 A/B 实测：门位置 0/6 错、房间宽 3.0~3.6m、楼梯贴墙 4/6）。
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
- **语句切割不解析正则字面量**（2026-12-16，§12.15）：`_split_statements`
  按 `;` / 换行 + 括号深度切语句，字符串与注释先掩码；含引号或分号的正则
  字面量会被当成普通代码而误切。世界代码由沙箱白名单 API 生成，出现概率
  极低；真出现时落库前硬校验会拒绝上提，不会写坏世界。

## 12. 实施记录（2026-11-20）

按 §9 顺序 8 步全部落地，测试全绿（详见各步）。关键落点：

| 步 | 落点 |
| --- | --- |
| 1 schema | `alembic/versions/no_173_20261119_add_location_three_scene_code.py`（`three_scene_code` + `three_scene_code_initial` 两列，幂等）；`model/location.py` 四件套同步 |
| 2 纯函数 | `services/storyboard_spatial/three_code.py`：`split_world_and_camera` / `world_of_sequence` / `compose_chain` / `segment_start_of_chain` / `extract_anchor_cameras` / `derive_opposite_anchor` / `append_anchor_lines` / `audit_anchor_constraints` / `audit_entrance` / `audit_world_code` / `world_bounds`；单测 `tests/services/test_storyboard_spatial_location_world.py`（19 例，含 compose_chain 对拍锚） |
| 3 读路径 | `_build_location_segment_map` / `_build_spatial_scene_preview`（§4.3 三态载荷）/ `_repair_preview_framing_chain`（按段分组 + world seed）/ `_split_preview_segments`；`desc_side_reconciler` 与 `three_space_review` 加 `seed_chain_codes`（compose_chain 归一化链头）；`scene_context` 走 `_compose_location_chain_for_scene`（段内回溯 + world 链头）；`storyboard_conversion._location_segment_start_ids` + `_repair_scene_three_framing` 段分组 + `_scene_to_shot` 的 seq_start 双口径；`GET /api/locations/{id}/spatial`（server.py） |
| 4 落库分解 | `api/storyboard.py `decompose_parsed_three_codes``（分解步骤见 §8.1；段首识别/空则上提/非空复用/布景件 id 归一/双锚点/entrance 审计等**生成侧步骤已迁入 enterprise**，见 §8.1 指针）；双锚点 default 2026-11-20 起由 `photo_camera_solver.solve_photo_camera_sync`（企业包）看场景照片推导（失败回退段首镜机位；推导算法与阈值见 §2.4，已迁入 enterprise）；挂 `build_storyboard_scenes_from_parsed_script(decompose_locations=)`，仅拆分 publish（`script_split_engine`，`_director_stage_enabled(cfg)`）开启；`THREE_SCENE_CODE_REQUIREMENTS` 第 1 条补封闭房间留门洞规则 |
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

> **商业实现细节不在本文**：本节讲按默认图生成链路的实现记录——复用改造、模块落点、验证结论与已知测试串扰。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.3 追加（2026-11-24）：根据默认图生成 3D 空间」。

### 12.4 追加（2026-12-01）：真机缺陷修复——门墙错位 / y 语义漂移 / 挂件同色

> **商业实现细节不在本文**：本节讲生成端系统性缺陷的处置——门墙错位 / y 语义漂移 / 挂件同色的提示词加固与存量修复。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.4 追加（2026-12-01）：真机缺陷修复——门墙错位 / y 语义漂移 / 挂件同色」。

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

> **商业实现细节不在本文**：本节的两条配套小修（305室内床体贴墙的存量数据修复、
> `GENERATE_SYSTEM_PROMPT` 机位条款去歧义）已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.5 追加（2026-12-01）：编辑器初始视角对齐 0° 照片机位（配套生成侧小修）」。

验证：编辑器/鸟瞰/对面图 vitest 86 例通过；世界生成服务测试 52 例通过；
`check_esm_imports` 38 模块匹配。前端静态资源按 mtime 指纹失效缓存，刷新
剧本工作台页面即可看到正确的初始视角。

### 12.6 追加（2026-12-01）：家具按「所靠的墙」归位——305室内 书桌/便签错墙修复

> **商业实现细节不在本文**：本节讲照片→坐标映射的「所靠的墙」归位修复——根因、存量数据修复与提示词加固。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.6 追加（2026-12-01）：家具按「所靠的墙」归位——305室内 书桌/便签错墙修复」。

### 12.7 追加（2026-12-01）：外景立面/台阶建模与 opposite 锚点推导修复——3号楼楼下

> **商业实现细节不在本文**：本节讲外景立面/台阶建模与 opposite 锚点推导的算法修复（墙体裁剪、退化分支朝向、阈值放宽）。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.7 追加（2026-12-01）：外景立面/台阶建模与 opposite 锚点推导修复——3号楼楼下」。

### 12.8 追加（2026-12-03）：门前局部场景过度构建 + 守卫互搏幂等修复——305门前

> **商业实现细节不在本文**：本节讲门前局部场景过度构建的生成端根因与处置，以及重守卫互搏的幂等修复。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.8 追加（2026-12-03）：门前局部场景过度构建 + 守卫互搏幂等修复——305门前」。

### 12.9 追加（2026-12-03 下午）：VL 布局审查废止 + 重新生成坐标锁定——305门前二次事故

> **商业实现细节不在本文**：本节讲 VL 布局审查废止与重新生成的坐标锁定、主门中心对齐兜底。已迁入企业包文档
> `docs/storyboard/location_3d_space_generation.md` 的「§12.9 追加（2026-12-03 下午）：VL 布局审查废止 + 重新生成坐标锁定——305门前二次事故」。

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

### 12.12 追加（2026-12-10）：提示词提到但链上没有的角色——检测 + 定向补写

真机（故事板 144 分镜 13-15）：3D 空间里没有约瑟夫与德雷伯，分镜图提示词里
有。根因是段边界清空链（§2.3）之后，模型在场景切回的第一镜只为「本镜可见」
的角色写了 `makeActor`，后续镜又只写 `setCamera`；而既有守卫只覆盖「代码引用
了段内没创建的角色」与「链上有但被机位判出画」，「提示词点名、链上根本没有」
无人覆盖。

本节改动：

1. **确定性检测**（社区层唯一真源，纯字符串、无 IO）：
   `services/storyboard_spatial/three_actor_presence.detect_missing_actors`
   按 `location_segment_starts` 切段重放（`makeActor` 与 `moveActor` 都算在链上，
   与预览端隐式创建一致），本镜提到的角色不在链上即候选；候选来源是
   `characters_present` + 画面提示词（`opening_frame_description` /
   `scene_detail`）+ 视频提示词（`description` / `action`）里的 `【【名】】`，
   只认 `parsed['characters']` 注册表里的角色，不含 `dialogue[].character_name`
   （画外音）。每个（角色, 段）取最早被标记的镜作锚点。
2. **定向补写**（段级，每段最多一次，回看之前单独占一个 tick）：把候选、锚点镜
   提示词、段内其它提到他的镜、锚点镜链上人偶坐标与场景布景世界代码交给模型，
   **逐角色判定是否物理在场**——提到 ≠ 在场，台词/旁白/画外音里点名、人在别的
   场景都判不在场。系统提示词与摘要属商业资产，见企业包
   `spatial_3d_preview_repair.md` §14.4。
3. **确定性验收**（`apply_actor_fill_response`，只增不改）：（名字, 锚点镜）必须在
   候选名单内（配对口径见下方 2026-12-11 追加）；`present=true` 要有有限数值
   x/z、落在 `world_bounds` 内、与链上人偶间距 ≥ 0.65 m；通过才在锚点镜最后一个
   `setCamera` 前插入 `makeActor('名', x, z, {facing, pose})`。不在场只写
   `three_actor_fill_absent` 诊断（带 `name`，后续检测与发布期告警据此跳过）。
4. **编排**（`services/script_split_engine.py`）：回看 done/pending 两个分支之前
   插入补写子阶段——有候选才占用本 tick 的那一次 LLM 调用，补写后重跑
   `_repair_three_scene_framing`，用 `save_post_processing_checkpoint` 落
   `space_actor_fill_done` 标记后 return，下一 tick 才进回看；超时/异常/解析失败
   一律 fail-open 保留第一稿并落 done（不重试、不重复付费）。老商业包缺入口时
   整段跳过。预算 `ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS` /
   `ACTOR_FILL_MAX_OUTPUT_TOKENS`，helper `_actor_fill_timeout_seconds` 与回看
   同款收口。
5. **标记跨失败存活**：`model/script_split_segment.py` 的
   `_preserve_stage_done_markers`（原 `_preserve_space_review_done`）同时保留
   `space_review_done` 与 `space_actor_fill_done`。
6. **发布期兜底**：`_append_actor_not_on_chain_diagnostics` 与段内链完整性诊断
   同位置，对最终落库链追加 `three_code_actor_not_on_chain` warning。

诊断码：`three_code_actor_not_on_chain`(warning) / `three_actor_fill_added`(info)
 / `three_actor_fill_absent`(info) / `three_actor_fill_failed`(warning)，写进
`shot['location_diagnostics']`，前端 3D 预览诊断列表按既有通道显示
（`web/js/storyboard/spatial_3d_preview.js` 的 `DIAG_LABELS` 补了短标签）。

**追加（2026-12-11）：同名多段候选按（名字, 锚点镜）配对**

真机（故事板 155 分镜2）：一次拆分只有一段、段内有两个客厅场景段，同一角色在
两段各缺一次。`apply_actor_fill_response` 当时用角色名做索引（`by_key[name]`），
后者覆盖前者——分镜2 的两个候选被分镜4/分镜5 的同名候选顶掉，模型回了 5 条只
落地 3 条，分镜2 的 3D 空间一个人偶都没有，且不留任何诊断（补写仍落 done，不
重试）。修复：

- 回复 schema 增加 `anchor_shot_ref`（企业包 `three_actor_fill.py` 的系统提示词与
  摘要：锚点镜编号作为必回字段给出），落码按（归一化角色名, 锚点镜）精确配对；
  老商业包不带该字段时，仅当该名字在候选里唯一才采纳，同名多条不猜。
- 收尾反查：没拿到判定的候选（模型漏答、锚点镜写错、同名无法区分）逐条记
  `three_actor_fill_failed` 并列入返回值 `unhandled`，引擎日志打印「未配对 N 个」，
  不再静默丢弃。
- 测试：`tests/services/test_script_split_actor_presence.py` 锁定「同名两段候选都
  补上」「旧格式回复不猜」「漏答/写错留诊断」。

不做：沿用上一段末位置的静默补位（位置会错，且会污染构图指令与 3D 参考图）；
强制「提到即在场」；道具；模型指定「从本段哪一镜开始在场」；存量数据自动修复
（存量只出告警，需重拆或在 3D 编辑器手工补）。

### 12.13 追加（2026-12-14）：合并 develop_f1333——两套「对话改 3D 空间」收口为对话调整布景

合并时发现：两个分支在 2026-12-11 同一天各给场景 3D 编辑器做了一套「用自然
语言改布景」，且两边文档章节都编号 §4.7：

- 本分支（develop_f1324_open）：`POST /api/locations/{id}/spatial/modify`——LLM
  整段重写世界代码（`services/location_world_modify_chat.py`，见提交 5a61f396）；
- develop_f1333：`POST /api/locations/{id}/spatial/adjust`——结构化
  move/delete/add（`services/storyboard_spatial/location_world_adjust_chat.py`，
  气泡多轮 / 撤销 / 删除二次确认 / 桌椅联动，前端 `three_scene_code_edit.js` 精确改写）。

git 自动合并把两套 UI 直接叠在一起且结果是坏的（`lwe-chat-input` / `lwe-chat-send`
  DOM id 各重复两份、i18n 撞 5 个键且文案不同、`replayWorld` 返回值口径不一致、
  文档出现两个 §4.7）。解冲突先做「两套并存」去重（本方输入条改名 `lwe-modify-*` /
  `lwe_modify_*`、对方章节临时改编号 §4.8）；随后用户拍板**整段改写整套移除**——
  前端输入条先下线，后端（端点 / 服务模块 / `LOCATION_WORLD_MODIFY_*` 常量 /
  `tests/services/test_location_world_modify_chat.py` /
  `tests/api/test_location_spatial_modify.py` /
  `web/tests/location_world_editor_modify.test.js`）一并删除。理由：结构化调整秒级
  完成增/删/移且不动 `build` 外形与双锚点；整段改写独占的改尺寸 / 材质 / 全局重排
  属低频需求，直接编辑世界代码或按默认图重新生成可替代；双入口对用户是困惑而非能力。

最终形态：§4.7 = 对话调整布景（`/spatial/adjust`），章节编号恢复原样；
  `replayWorld` 返回 `{ ...replay, replayErrors }`（唯一消费方 `applyChatOperations`
  读 `ctx.replayErrors`）。将来若要恢复「整段改写」能力，5a61f396 起的历史提交可直接找回。

### 12.14 追加（2026-12-16）：「前 / 后」默认约定 + 空间方位球抽成可复用函数

- **背景**：dev2 实测「楼梯向后移动两米」正确、「楼梯向前移动两米」仍往画面
  深处走（§4.7）。根因是提示词只给了 right/forward 向量、没定义「前/后」，
  模型把「向前」对应到名为 forward 的向量。分镜 3D 预览早有空间方位球，场景
  编辑器没有，用户在画面里看不到方位。
- **提示词层**：按用户拍板的默认约定写进 SYSTEM_PROMPT——`向前 / 往前 / 前移 /
  靠前` = 靠近镜头，`向后 / 往后 / 后移 / 靠后` = 远离镜头；用户明确说
  「往深处 / 往里 / 远离镜头」或「靠近 / 朝镜头」时以明确说法为准。
  **服务端确定性校验（按词表核对位移、反向则镜像修正）与「回复里写明理解
  方式」用户明确暂不做。**
- **方位球复用**：分镜预览里内联的 `_buildCompassScene` 抽成独立模块
  `web/js/storyboard/three_compass_overlay.js`（`createCompassOverlay`：THREE
  与渲染器由宿主注入，圆环定位元素由宿主 CSS 提供，画完还原视口 / 裁剪 /
  清除色，`dispose()` 释放），两个宿主共用（**2026-12-18 起场景编辑器宿主随
  页内编辑器下线，仅剩分镜预览**；默认轴向同日改为北=-Z / 东=+X 并支持场景
  朝向元数据，见 §5.2 注与 `spatial_3d_preview_design.md` §9.2.1.1）：
  - 分镜预览 `spatial_3d_preview.js`：行为不变（透明清屏、76px 圆环），补了关闭
    时释放；
  - 场景编辑器 `location_world_editor.js`：模板加 `#lwe-compass`，`ensureEngine`
    里动态 import 建叠加层（随 renderer 复用，不随弹窗开关重建），`animate` 主
    场景渲完后叠加；指针事件改绑画布容器（否则罗盘是拖拽 / 滚轮死区），图例
    限宽避开罗盘；i18n 键 `lwe_compass_title`（中英）。
- **验证**：模块单测 + 两个宿主的源码接入守卫
  `web/tests/three_compass_overlay.test.js`（10 例）；真 three r128 可视化验证
  ——罗盘改动区域外的像素零差异、像素比 1 / 2 下都落在定位圆环内、4 个机位下
  北轴方向与主场景投影偏差为 0；全量前端 189 文件 / 2045 例通过。

### 12.15 追加（2026-12-16）：一行到底的分镜代码把角色抬进场景世界——按语句切分 + 落库前硬校验

- **现象**：dev2 world 316「夏朋捷府邸客厅」（location 6950）的 3D 世界里出现
  两个角色（夏朋捷太太、爱莉丝·夏朋捷）+ 手持折扇 + `setCamera`。用户没有按
  场景图生成，而是直接拆分剧本——世界由分镜 s002 上提（app 日志
  `location_world_created`）。
- **根因**：`three_code.py::_split_statements` 按**行**切语句（每行括号深度归零
  算一条），`_classify_statement` 只看语句的**第一个调用名**。那次模型把整段
  分镜代码写成一行（语句间只有 `;`），整行被当成一条 `startScene` 语句归为
  布景，角色 / 带 `hold` 的 `makeProp` / `setCamera` 全部抬进场景世界；上提
  路径不校验角色残留。带角色的世界随后又被当成「权威布景」注入后续拆分提示词，
  并触发 `location_world_prop_id_conflict（prop_001）`。
- **修复 1 · 按语句切**：`_split_statements` 改为逐字符扫描——括号（`() [] {}`）
  深度归零处的 `;` 或换行结束一条语句；字符串（`'…'` / `"…"` / `` `…` ``）与
  注释（`//` / `/* */`）先掩码成等长空格，不参与边界与调用名判断（`_mask_non_code`，
  `_statement_call_name` / `_prop_call_has_hold` 同口径）。行尾只剩空白 / 注释时
  整行算一条（注释跟调用走）。按原文切片，不重排、不丢字符；括号配不上的残句
  整段返回（fail-open）。正则字面量不解析（§11）。
- **修复 2 · 落库前硬校验**：`find_world_narrative_calls(world)` 报出世界里
  残留的 `makeActor` / `moveActor` / `moveProp` / `setCamera` / 带 `hold` 的
  `makeProp`（字符串与注释里的不算）。
  - 上提（`decompose_parsed_three_codes`）：命中即**拒绝上提、不剥离**，本镜
    保留完整代码链走 legacy 回退，出 `location_world_has_narrative_calls`
    （error）诊断；
  - 按默认图生成（`build_world_from_generated_code`）：命中即 `ok=False`，
    带原因重试，达上限仍无效才失败——不会落库。
  - 编辑器手工保存仍是 `audit_world_code` 的 warning（人工动作，不拦截）。
- **验证**：`tests/services/test_storyboard_spatial_location_world.py`（单行
  代码剥干净 / 字符串注释不干扰 / 硬校验只报真泄漏）、
  `tests/services/test_location_world_generate.py`（单行回复、漏网拒绝）、
  `tests/api/test_decompose_locations.py`（单行上提干净、泄漏拒绝）；相关
  后端测试 411 条通过。dev2 库当时 92 个有世界的场景仅此一个带角色（已由
  用户重新生成消除），其他环境未排查。
