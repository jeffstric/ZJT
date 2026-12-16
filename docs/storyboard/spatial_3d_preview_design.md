# 分镜 3D 空间：LLM 直出 three.js 代码方案（v2，现行）

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。
>
> **文档分层（2026-12-08）**：本文的**修复算法、提示词资产原文、阈值参数与商业编排步骤**已迁入企业包文档（`docs/storyboard/spatial_3d_preview_repair.md` 与 `docs/storyboard/spatial_axis_repair.md`），本文只保留数据契约、几何测量口径、预览/手动编辑与普通生图链路。迁走的章节**保留原编号占位**（见各节指针块），因此本文的 `§N` 交叉引用仍可解析；分层判据见 `enterprise/doc/spatial_docs_migration.md`。

- 状态：已实施（第二期，替代第一期「结构化 JSON + 确定性转换」方案；
  机位编辑见 §9）
- 日期：2026-10-15（§9 机位编辑 2026-10-16；§9.3 返回初始 2026-11-17）
- 适用范围：效果模式（`sequence_mode=quality`）拆分链路；故事板编辑器
  （`web/storyboard.html`）分镜卡片「3D 空间」预览
- 相关文档：
  - `docs/script/script_split_quality_spatial_dependency_design.md`（效果模式空间依赖调度）
  - `docs/script/script_split_quality_incremental_spatial_state_design.md`
  - `docs/storyboard/location_3d_space_design.md`（**场景级 3D 空间，已实施
    2026-11-20，空间真源已上提到场景级**：`location.three_scene_code` 持有
    布景世界、分镜只留段内增量 + setCamera；本文档的渲染/机位/沙箱契约
    原样复用，逐镜完整序列成为存量数据的回退态——本文档描述的「每镜
    three_scene_code = 完整空间状态」口径对拆分链路（分解前的 LLM 原始链）
    继续成立，落库后的数据形态以场景级方案 §2.3 合成语义为准）

## 1. 决策记录：空间表达载体改为 three.js 代码（用户指令）

第一期曾采纳「LLM 输出结构化 spatial_layout JSON、后端确定性转换为 three.js
场景 JSON、前端只渲染不执行」的方案（理由：安全红线、下游可消费、确定性校验、
token）。**该决策已被用户否决并反转**：空间表达必须直接是 three.js 代码——

1. **第一个分镜（空间序列首镜）必须按场景描述摆出大块**：地面范围、墙、门、
   窗、柱，以及这一镜能看见的灯列或南瓜列。每一盏灯、每一个南瓜各自一个
   `makeProp` id。只写体块，不贴图。然后是角色站位（makeActor）和机位
   （setCamera）。用户打开 3D 空间生成时，拆分会附上剧本里点到名字的场景参考图
   （最多两张）。附图说明对任何场景通用，具体家具与陈设一切以照片为准、文案不写死场景特有清单：照片里的大块按相对位置摆——画面左/右/深处对应视线左/右/远端，大件分段、不与墙合成一体；长条家具长轴写 makeStage 的「深」、短轴写「宽」。门的位置以照片为准：照片里看得到门/门框在哪面墙（含贴画面边缘的近处门）就写在哪面墙，照片看不到门时才默认放镜头这一端（近墙两段加门楣，中间留门洞），露天无墙场景不硬造门，不要把入口那一端整面省掉。叙事机位不抄照片机位，照片也不当贴图。
2. **每个分镜必须确定镜头位置**：每镜必须调用 `setCamera(...)`。
3. **空间关系保持的下一个分镜必须基于前一个分镜增量调整**（如人物运动
   `moveActor`），禁止重建场景；场景切换（硬切）才以 `startScene(...)` 重建
   新序列。

第一期结构化 JSON 契约（spatial_intent / spatial_layout / canonical_state
状态机物化）**继续保留**，负责角色/道具逻辑空间状态与质检；three.js 代码是
空间表达与预览的唯一渲染真源，两者由同一次 LLM 输出并行产生，语义必须一致。

## 2. 数据契约

### 2.1 每镜字段 `three_scene_code`（字符串，JavaScript）

LLM 在效果模式拆分时为每个 shot 输出。执行环境（沙箱）注入：

| 名称 | 类型 | 说明 |
| --- | --- | --- |
| `THREE` | 命名空间 | three.js（r128 UMD） |
| `scene` | `THREE.Group` | 世界根节点（对象挂载处） |
| `camera` | `PerspectiveCamera` | 本镜相机 |
| `actors` / `props` / `stage` | 对象表 | 已注册实体（如 `actors.林晓`） |
| `startScene(label)` | helper | 开始新空间序列：清空世界并重建 |
| `makeStage(name,w,d,x,z,{h,y,color})` | helper | 场景体块（车/桌/墙），落地 |
| `makeActor(name,x,z,{facing,pose})` | helper | 角色站位人偶；facing 度（0=+Z，90=+X）。`pose` 是身体高度相对站姿的比例：站着 `1`，蹲着约 `0.62`，坐着约 `0.55`。预览按这个数摆人偶，不从画面文字猜蹲或坐。旧代码里的 `蹲` / `坐` 仍能用。**不接受 `color`**：人偶颜色由预览端按角色名统一分配，显式传入会被忽略（见 §5.1） |
| `makeProp(name,x,z,{id,y,hold,hand,aim,build})` | helper | 道具。`id` 是唯一身份（优先用 props 数组的 `prop_001` 这类 id）。`build(group)` 用 three.js 在局部坐标画出外形，原点是道具中心。最大边长限制在 2cm～80cm。没写 `build` 时，旧的 `shape`（sphere/rod/box）仍可用；都没有则画圆球并提示。道具名牌不常驻，鼠标指向时才显示。`{y}` 是离地的中心高度。`hold` 是握着它的角色名，`hand` 为 `right` 或 `left`；写了就把道具放到该手掌心，不再用 y 冒充手的高度。`aim` 是尖端要贴住的另一件道具的 id，由模型决定，预览不从文字猜 |
| `moveActor(name,x,z,{facing})` | helper | 人物运动（增量镜） |
| `moveProp(id,x,z,{y,hold,hand})` | helper | 按道具 id 移动。没有 id 的旧代码仍用显示名。仍握在手里时要带上 `hold` 和 `hand`；不写 `hold` 就是放下，道具回到坐标点 |
| `setCamera(ex,ey,ez,tx,ty,tz,fov=50)` | helper | **每镜必须调用**：机位+朝向+fov |

坐标系：three.js 常规 Y-up，地面 y=0，单位约米。序列首镜判定标记：代码含
`startScene(`（前后端同一判定，见 `services/storyboard_spatial/three_code.py`
`SCENE_START_MARKER`）。

### 2.2 prompt 契约（`llm/script_parser.py`）

- `THREE_SCENE_CODE_REQUIREMENTS`：效果模式分段 prompt 硬约束块（规则 +
  正例），v2/v3 链路共用，随 `segment_context_block` 注入。
- 上一镜 `three_scene_code`（来自 spatial handoff）与「场景权威 3D 布景世界」小节
  （重拆场景才有）都注入 three.js 代码条款块内，顺序为 条款 → 上一镜代码 → 世界
  小节 → 道具锁；要求继承段首镜基于上一镜增量调整、不写 `startScene`。v2/v3 共用
  这一处（2026-11-24 去重：此前 `_build_incremental_spatial_prompt` 末尾还有一份
  重复的世界小节与上一镜代码；该函数现在只声明二维空间意图）。
- v2 链路：handoff JSON 序列化文本中自然携带上游末镜代码。
- 效果模式且开 3D 时，JSON 输出示例的两个示例镜头各补一行 `three_scene_code`
  （`_inject_three_code_example`，首镜 startScene、后续镜增量，都以 setCamera 收尾）；
  非 3D 调用不做替换，示例逐字节不变。system prompt（script-parser SKILL.md）本身
  不提该字段，示例是模型判断「必须输出哪些字段」的依据之一。
- 道具外形不靠把历史 `build` 源码反复塞进 prompt。效果模式且「生成 3D 导演台」开启时，`_build_segment_context` 按已完成段的顺序登记每件道具的唯一 id，prompt 只追加「id + 显示名」（`locked_prop_entries`）。网格源码留在 `locked_prop_builds`，供 `script_split_engine._lock_prop_builds` 在实体 ID 改写之后、取景守卫之前写回：同一 id 的后续镜改成 `moveProp`，换场 `startScene` 则填回第一次的 `build`。模型没写 id 时补 `p3d_N`，并避开本镜已经写出的 id。同一镜里如果先 `makeProp` 再用中文名 `moveProp`，会改成刚才那个 id。同名且不止一件时不按名字猜测；换场时同一个旧名字只接回一次，多出来的同名道具另给新 id。导演台关闭时不登记、不改写。
- **道具 id 命名空间（2026-12-08）**：沙箱/后端共用的注册键规则 = `options.id` 非空取 id，否则取 `makeProp` 首参显示名。`prop_NNN` 是剧本道具（props 数组）专用；`p3d_N` 是道具外形注册表给没写 id 的道具自动补的；`fixture_NNN` 是布景件（世界代码里的非手持摆件）专用前缀（见 location_3d_space_design.md §2.3）。提示词契约要求 `moveProp` 按 id 移动、不写中文名。

### 2.3 透传链路

```
LLM shot.three_scene_code
  → spatial handoff（enterprise .../spatial_handoff.py，段间交接上一镜代码）
  → v3 物化（spatial_materializer.py：代码链校验诊断，缺码/缺相机=error 质检拦截）
  → 合并结果 shot 字段保留
  → build_storyboard_scenes_from_parsed_script（api/storyboard.py）
    → prompt_json.three_scene_code（规范化 markdown 围栏后落库）
```

### 2.4 「生成 3D 导演台」开关（`enable_director_stage`，默认关闭）

three_scene_code 是故事板「3D」预览与视频工作流「导演台」节点的唯一数据源。
产品层新增独立开关控制是否生成该数据（2026-10-26，用户决策：默认关闭、
关闭时连预览入口一并隐藏；仅效果模式消费，速度/均衡模式天然无此产物）：

- **入口**（三个，最终都汇入 `create_split_task` 的 `request_config` 归一化）：
  故事板「生成分镜」弹窗内嵌效果模式卡片（「生成3D空间」，勾选即选中
  效果模式；社区版随卡片锁定禁用）、视频工作流剧本节点配置（分镜拆分模式旁，
  存 `node.data.enableDirectorStage`）、agent/CLI 拆分命令（split-from-script
  请求直接带 `enable_director_stage` 与 `sequence_mode`；2026-11-17 `2c828cb3`
  修复透传缺口——此前 agent/CLI 拆分永远拿不到 3D 产物）。
- **后端链路**：三个入口透传 `enable_director_stage` → `create_split_task`
  的 `request_config`（`_normalize_request_config` 归一为 bool，缺省取
  `ScriptSplitConstants.ENABLE_DIRECTOR_STAGE_DEFAULT=False`，避免 active_key
  漂移）→ `_build_segment_context` 下发 `enable_three_scene_code=False`（同时
  不再注入上一镜代码）→ `llm/script_parser.py` 跳过
  `THREE_SCENE_CODE_REQUIREMENTS` 注入 → 企业版 `materialize_segment`
  （`audit_three_scene_codes=False`）跳过代码链校验（否则缺码判 error 触发
  质检重拆）→ 合并阶段 `_strip_three_scene_code` 确定性兜底剥离 LLM 偶发
  产出。spatial_layout 空间一致性约束不受影响，效果模式照常工作。
- **故事板侧展示门控**：生成接口把 `directorStageGenerated` 写入故事板
  `config_json`；前端分镜卡「3D」按钮渲染条件为
  `state.directorStageGenerated !== false && hasSpatialLayout(scene)`
  ——旧故事板无该字段时保持展示（向后兼容）。
- **工作流侧**：分镜帧「创建导演台」按钮只认 `shotJson.three_scene_code`，
  不生成即不显示；「+」菜单手动新建空白导演台节点不受此开关影响。

## 3. 校验（`services/storyboard_spatial/three_code.py`，社区/企业通用）

字符串级确定性校验（无 IO、无许可证门禁）：

| code | severity | 含义 |
| --- | --- | --- |
| `three_code_missing` | error | 分镜缺少 three_scene_code |
| `three_code_camera_missing` | error | 未调用 setCamera（每镜必须确定镜头位置） |
| `three_code_scene_build_missing` | error | 序列首镜未以 startScene 构建 |
| `three_code_sequence_start_empty` | error | startScene 后无任何构建 |
| `three_code_too_long` | warning | 代码超 8000 字符 |
| `three_code_no_upstream_scene` | warning | 增量镜无上游代码基座 |

v3 物化器按整段代码链校验（`audit_three_scene_codes_for_shots`）：段首镜是否
必须自建序列由依赖类型决定（`strategy.materialize_segment_result`：继承段且
上游末镜带代码 → 增量；否则 → 必须 startScene）。error 诊断进入
`_spatial_diagnostics`，`validate_materialized_segment` 收集后触发质检重拆。

是否真的重拆取决于拆分任务的质检配置：`enable_qc=false`（默认）时
`qc_max_rounds` 被强制为 1，error **首次失败即被强制采用、不重拆**
（2026-11-24 故事板 18 分镜 6/7/8 的 3 条 `three_code_missing` 即走此路径）。
此类 error 落库后，对应分镜在 3D 预览里退回旧版 `spatial_layout` 示意图且不叠加
场景世界。诊断日志与放行规则见
[剧本拆分质检](storyboard_script_split_qc.md)的「开关语义」「质检耗尽」
「three_scene_code 缺失诊断」。

## 4. API

`GET /api/storyboard/{storyboard_id}/spatial-previews`（`storyboard:view`）：

- 优先返回代码载荷：`previews[].three_scene = {kind: "three_code", code,
  is_sequence_start, diagnostics}`；`diagnostic_summary` 汇总 error/warning。
- 存量分镜（只有结构化 spatial_layout，无代码）回退第一期 JSON 载荷。转换
  是纯确定性几何计算（`services/storyboard_spatial/three_scene.py`，相机投影
  推导画面左右 + 世界点/锚点解析），**社区版/企业版行为一致，不进 edition
  分发**（facade 直接导出，与 three_code 同惯例；2026-11-30 修复：此前经
  facade 分发到企业包，老投递包缺 three_scene 模块导致接口 AttributeError
  500）。站位解析顺序：`position_3d` → `point_id`（世界
  `space_units[].points` 规划值）→ 内联 `position_2d` → `anchor_id` →
  `container_id(+slot_id)` 经世界 points 精确/同容器唯一匹配（真机分镜 1-5：
  slot 只有容器引用且槽位名与规划点不一致，如 doorstep → door_outside），
  二维坐标按 §7.5 视为本局部空间 z=0 平面；手持道具（`holder_character_id`）
  无自身坐标时继承持有角色站位；世界 points 同时作为空间标记输出（存量
  anchors 兼容）。真实数据里 `position_3d` 常缺省（物化器明确禁止伪造坐标），
  2D + point_id 是主体形态（2026-11-30 真机修复：旧实现只认 position_3d，
  真实分镜实体全部无法定位 → 场景空白；同日复修容器引用型 slot 的定位）。
- 纯计算经 `asyncio.to_thread` 包装（非阻塞红线）。

## 5. 前端预览（`web/js/storyboard/spatial_3d_preview.js`）

- **重放执行**：查看第 N 镜时，从该镜往前找最近的 `startScene` 序列起点，
  将起点→第 N 镜的代码在 `new Function` 作用域沙箱内**按序执行**（只注入
  THREE/scene/camera/对象表/helper，不暴露 window/document），得到该镜完整
  空间状态——「下一镜基于前镜调整」由此天然成立。存量 JSON 镜头即链边界。
- **渲染**：世界对象（角色人偶为 LibTV 风格胶囊小人——蛋形无脸头、
  面甲深色带指示朝向、球关节四肢；道具由 `build` 画出，没有外形时退回圆球；半透明场景体块）
  + 机位视锥取景框（对焦中心是面向相机的中空十字，另有一条从机位到焦点的虚线，不再画实心黄球）
  + **镜头视角画中画**（用本镜 setCamera 的相机经 setScissor 分屏
  渲染，右下角取景器，DOM 只画边框标题）。切镜时主视图也对准本镜
  `setCamera`（位置和 fov），所以分镜 2 的膝头特写不会还停在分镜 1 的环绕中景。
  拖动或滚轮后主视图回到自由观察，机位方块才显示出来供拖拽。道具不使用世界库参考图：预览和
  机位截图都不把道具贴图做成面向相机的立牌放进场景。取景画幅跟随故事板
  `workflowRatio`（9:16 竖屏故事板 → 竖屏 PiP 与竖窄视锥），空镜可见性
  检查同比例；不得硬编码 16:9。
- **侧栏**：空间对象清单（站位坐标，角色行带色块）+ 本镜 three.js 代码（`escapeHtml` 转义
  展示）+ 序列信息（首镜/基于第 X 镜累计重放 N 段）+ 诊断（含代码执行异常、配色告警）
  + **图例**（按当前镜角色动态生成，见 §5.1）。
  道具按 `options.id` 登记，没有 id 时用显示名。侧栏显示名字；id 与名字不同时把 id 附在后面，两件同名道具不会叠成一件。悬停提示仍只显示名字。
- **手里的道具**：`makeProp` / `moveProp` 写了 `hold: '角色名', hand: 'right'|'left'` 时，重放结束后把该道具的中心放到这只手的掌心（GLB 人偶先把该侧手臂摆到身前，再用手骨的实测位置；没有手骨时按 `pose` 数字选回退掌心（约 0.62 弯膝、约 0.55 坐下、1 站立；旧的蹲/坐写法仍换算成同样的高度））。代码里的 y 不再叠加上去。画面描述里的「握着 / 拿着」不会自动变成手持，必须由模型写 `hold`。后续镜 `moveProp` 不带 `hold` 表示放下。尖端要碰到另一件道具时，由模型在 `makeProp` / `moveProp` 写 `aim: '目标道具 id'`。预览只认这个 id，把尖端贴到那件道具表面，杆身从手指向它，不从画面文字猜动词。没写 `aim` 就不转向。预览不会把道具从角色身后搬到面前：角色能看见、膝上搁着或被杖尖抵住的道具，必须由 `three_scene_code` 摆在 `facing` 的前方（水平前方 `(sin(facing°), cos(facing°))`，约 0.25～0.55 米）。放到朝向反方向就是屁股后面，禁止。画面左/右相对镜头，不能为了凑画面左右把道具甩到身后。蹲姿膝上的道具要露在膝盖上方或小腿前方，不能放在胯下或两腿之间，否则会被角色自己的腿挡住。已经在脸前方的道具，预览不再把它拉向身体中心。这次外推按真实几何判定：只有道具的渲染几何与人偶相交（道具中心落在人偶盒内，或 25% 以上体积相交）才外推；布景世界的固定件（墙上的通知/标牌、吊灯）不参与（§26）。接口没返回 `scene_desc` 时，用当前故事板里该镜的画面描述补上。
- 交互与生命周期同第一期：轨道旋转/平移/缩放、←/→ 切镜、关闭时完整 dispose。
  只点标题栏 × 关闭。点周围遮罩，或在画面里按下后把指针拖出弹框再松开，都不关闭。
- **打开防重入 + destroy 幂等（2026-12-09 修复）**：`openSpatial3dPreview` 的
  `activePreview` 赋值晚于取预览/加载 THREE/预载人偶等多个 `await`，防重入用
  模块级 `openingPreview` 标志在首个 `await` 前置位（双击曾两次穿过
  `if (activePreview)` 检查，后开会话顶掉 `activePreview`、先开会话变孤儿）；
  `destroy()` 按会话自身 `_destroyed` 标志幂等（此前比对 `activePreview !== this`
  直接 return，孤儿会话的遮罩与监听永远无法清理——冻结全屏遮罩锁死页面，
  Escape/× 命中孤儿自身的监听即可自行关闭）。

### 5.1 角色配色（`web/js/storyboard/spatial_actor_palette.js`）

3D 机位截图会作为构图参考图喂给生图模型（§13），人偶颜色必须满足
**同镜不撞色** + **同一角色全片同色**——历史实现是 5 色按 `makeActor` 序号
轮转，角色一多就回绕撞色；LLM 显式传 `color` 也会撞色，参考图里两个同色
人偶无法区分谁是谁。

- **色板**：12 色（`ACTOR_PALETTE` + `ACTOR_COLOR_NAMES` 中文色名），前 5 色
  沿用历史色值，新增青/粉/红/青柠/棕/洋红/银白；色相与明度都拉开，深色背景
  下可辨。
- **分配**：`fetchSpatialPreviews` 拿到载荷后调 `assignActorColors(previews)`
  预扫描全部镜头（轻量记录器只取 `makeActor` 的角色名，链语义与
  `replayToIndex` 同口径：世界布景 ⊕ 段内增量链 / 完整序列），按首次出现顺序
  **贪心着色**——每个名字取第一个不与「任何同镜在场角色」冲突的色板色。结果
  由代码内容唯一确定，无需持久化；同名角色跨镜头、跨序列、跨 location 段同色。
- **共用一份映射**：映射存模块级 `actorColorMap`，`createReplayContext` 默认
  取用——预览弹窗、空间参考图快照（`spatial_snapshot.js`）、顶视图抓拍
  （`three_topview_capture.js`）、镜头抓拍（`three_shot_capture.js`）都走
  `fetchSpatialPreviews` + `replayToIndex`，参考图与预览里的颜色一致。
- **单一真源**：`makeActor` 只从映射取色，**显式忽略 `options.color`**；
  `startScene` 不再重置颜色序号；预扫描漏网的名字回退到「本镜未占用的第一个
  色板色」（`pickFallbackColor`）。
- **图例**：侧栏图例按当前镜角色动态生成（色块 + 色名 + 角色名），空间对象
  清单的角色行带同色色块；存量 JSON 回退路径的角色同样按名字取色（保留
  offscreen 半透明语义）。
- **告警**：单镜角色数超过 12（色板用尽）时取冲突最少的颜色，并在诊断区报
  warning。
- **提示词侧**：`THREE_SCENE_CODE_REQUIREMENTS` 属商业拆分提示词资产
  （`enterprise` 包，不在本仓库），未同步改写「禁止传 color」条款；前端忽略
  已足够，资产侧可另行补一句。

## 6. 安全边界（相对第一期决策的调整说明）

第一期以「执行不可信代码风险高」为由拒绝代码方案。本期按用户指令采纳代码
方案，同时收敛执行面：代码在 `Function` 作用域沙箱内执行，仅注入渲染所需
变量与 helper；不经 innerHTML 注入 DOM；执行异常被捕获并作为诊断展示。
该边界变更由用户明确指令授权（2026-10-15）。

## 7. 测试

- `tests/services/test_storyboard_spatial_three_code.py`：15 例——围栏规范化、
  序列起点判定、逐镜/整段校验、断链重建设定、继承段增量首镜、预览载荷、
  落库透传、handoff 携带代码。
- `enterprise/tests/services/test_script_split_spatial_materializer.py`：夹具
  带代码链，新增 4 例物化器集成（缺码 error、缺相机 error、首镜缺构建、
  继承段免自建）。
- `tests/services/test_storyboard_spatial_three_scene.py`：第一期 JSON 转换器
  测试保留（存量回退路径仍用）。实现为社区确定性模块
  `services/storyboard_spatial/three_scene.py`（唯一真源，不进 edition 分发），
  测试直接导入模块 + facade 导出，全版本环境（含 Community CI）执行；
  `TestFacadeExport` 为 facade 回归用例：断言 facade 直接导出社区实现
  （`assertIs` 恒等），防止再被改回 edition 分发导致企业老包 500
  （2026-11-30 真机事故回归）。
- `web/tests/spatial_actor_palette.test.js`：18 例——12 色互不相同、同名跨镜
  /跨序列/跨 location 段同色、同镜 8/12 个角色不撞色、LLM 传 color 不影响
  分配、预扫描链语义（世界布景 ⊕ 段内增量链）、非法代码不抛错、超 12 色告警、
  存量 JSON 取名、预览接线（无 `options.color`/`actorColorIndex`、图例动态生成）。
- 注意：涉及企业版门禁的用例在无许可证本地环境会 `LicenseAccessDenied`
  （预存行为，与本功能无关）。

## 8. 已知边界

- 结构化 spatial_layout 与 three_scene_code 由同一 LLM 输出并行产生，二者
  语义一致性目前靠 prompt 约束 + 人工核对（画中画取景器即核对工具），未做
  代码↔布局的自动交叉校验。**例外**：3D 预览与导演台转换均已内置「空镜
  检查」（`cameraSeesActors` 视锥投影，重放后计算角色是否在机位视野内；
  实测 LLM 会产出"机位背对所有角色"的空镜，如分镜机位先行等待角色走位
  的规划），空镜时预览一致性诊断报 warning、导演台转换 toast 提示。
- 代码沙箱可访问注入对象的原型链（three.js 对象方法），不做深度隔离；预览
  为只读场景，风险面收敛在渲染函数内部。
- 快速模式（fast）不产出 three_scene_code，无 3D 入口（`hasSpatialLayout`
  同时认代码与存量 spatial_layout）。
- LLM 偶发引用未创建实体（如 moveProp 引用没有 makeProp 过的道具），重放
  按契约报错收集（预览诊断/导演台 console.warn），不中断后续镜头。
- 效果模式开了 3D 拆分的故事板里，个别分镜可能因拆分漏写而没有
  `three_scene_code`（校验报 `three_code_missing` 后仍被强制采用发布，见
  [剧本拆分质检](storyboard_script_split_qc.md)「质检耗尽」）。这类镜仍走存量
  JSON 渲染路径、生图不带 3D 参考；界面上的明确标识见 §19。

### 8.1 遗留清单（2026-11-19 汇总）

接力时优先翻这里，避免散落各期实验记录：

- **前后→左右（叙事顺序，E2 待落地）**：生图宫格 vs 单镜实验（§13.1）的遗留项；
- **520 类 3D 缺摆人**：该类素材 3D 空间里角色缺摆（隐式创建的极端形态）；
- **服装 makeProp**：服装尚不能以道具形式摆进 3D 空间；
- **同脸两人**：同脸角色的区分未处理；
- **存量测试待同步**：projection / 首帧宫格基线失败（见 §16.4），随本体系
  后续重构处理。

## 9. 机位编辑（第三期，2026-10-16）

预览从只读升级为可编辑：**手动控制 + 对话调整**，二者共用同一条保存管线。
`setCamera` 行是机位唯一真源——所有修改都是改写本镜 `three_scene_code`
的最后一个 `setCamera(...)` 调用参数并保存（`PUT /scene/{id}/prompt`），
增量链下游镜头不受影响（每镜必调 setCamera，改本镜只影响本镜取景）。

### 9.1 手动控制（参考导演台 `director_stage_editor.js`）

- **主视图拖拽**：机位 gizmo 的相机方块（`userData.dragKind='camera'`）
  在 `y=eye.y` 水平面拖动改位置。对焦标记与导演台相同，是面向相机的中空十字
  （`makeFocusMarkerSprite`，深色描边 + `depthTest: false`，不和道具球体重叠），
  另有一条虚线连接机位与焦点。十字和更大的不可见拾取球都标 `'focus'`，
  在 `y=target.y` 平面拖动改朝向。未命中 gizmo 仍是轨道观察，互不干扰。
- **侧栏「机位控制」**：FOV / 机位高度 / 焦点高度 / 焦点前后 / 焦点左右
  五滑杆 + 11 个预设机位（正面平视/近景/全景、3/4 侧、左右侧、背面、
  仰拍、俯拍、顶摄；预设相对场景包围盒中心计算，移植导演台
  `CAMERA_PRESETS` 并适配任意焦点）。
- **保存**：滑杆 change / 拖拽松手 / 预设点击 → 600ms 防抖
  `rewriteSetCamera` 改写 → 保存 → 失败回滚缓存；切镜与关闭前强制
  flush（防串镜）。旧 JSON 方案分镜不开放机位编辑。

### 9.2 对话改机位（入口：弹窗底部输入条）

```
输入指令 + 当前 cameraInfo + 重放对象清单（actors/props/stage 坐标与朝向）
  → POST /api/storyboard/scene/{id}/camera-chat（storyboard:update）
  → services/storyboard_camera_chat.py：单轮文本 LLM 参数提取
    （SYSTEM_PROMPT 摄影指导契约，get_llm_client + asyncio.to_thread 非阻塞）
  → 返回 {success, camera:{eye,target,fov}, reason}
  → 前端 _applyShotCamera 应用（画中画/gizmo 即时更新）+ 同 §9.1 保存管线
```

- 服务模式仿 `director_stage_env_fit.py`（单轮提取 + JSON 解析 + clamp
  + 失败降级文案）；超时/范围常量在 `config/constant.py`
  `SB_CAMERA_CHAT_*`。
- API 不落库：解析与保存解耦，机位写入仍走统一的 setCamera 改写管线，
  保证「代码唯一真源」不被第二条写路破坏。
- 模型取故事板当前选中的对话模型（`resolveSelectedLlmModel`）；3D 预览弹窗
  底部对话条自带模型下拉，见 §9.2.1.1。

### 9.2.1 对话调整站位/机位（2026-12-01，输入条扩展）

同一输入条升级为「对话调整站位/机位」：指令既可以是机位（原能力），
也可以是实体移动——「让张三站到李四的左边」「把黄铜猫眼道具挪到门边」。

```
输入指令 + 当前 cameraInfo + 重放对象清单（actors 含朝向、props 含落点 y；
  带 id 道具显示名保留「label (id)」复合形态，结构化附带注册键 id=key）
  → POST /api/storyboard/scene/{id}/three-scene-chat（storyboard:update）
  → services/storyboard_scene_adjust_chat.py：单轮文本 LLM 提取补丁
    {moves:[{name,kind,x,z,facing?,pose?,y?}], camera?, reason}
    相对语义（左/右/靠近）由 LLM 用清单坐标 + 当前机位投影换算成绝对坐标
  → 确定性校验：实体白名单（只许动清单内实体，防 LLM 发明新实体）、
    坐标 clamp ±30m、道具 y∈[0,3]、facing 归一 0~360、
    pose 归一到 1=站/0.62=蹲/0.55=坐、moves ≤ 8；
    只改 facing/pose/y 而省略 x/z 时用清单当前坐标兜底（空 move 仍丢弃）；
    道具白名单按显示名通过后，服务端把清单实体的注册键写进 move.id
    （canonical id，LLM 自报 id 一律不信任）
  → 前端 applyEntityMovesToCode（web/js/storyboard/three_scene_code_edit.js，
    纯函数）：本镜已有 makeActor/moveActor/makeProp/moveProp 就地改写坐标
    （保留其余 options），链上实体插增量 moveActor/moveProp 到 setCamera 前；
    道具按注册键（options.id || 首参）匹配 canonical id，写回保留原首参
    只改坐标，无调用插 moveProp(canonicalKey)——复合名不再被当成新道具
    造占位球；无 id 按裸显示名；裸名对应多个不同注册 id 时不猜不造占位球
  → rewriteSetCamera 带上新机位（如有）→ 一次 _enqueuePromptSave 落盘
    → show(index) 重放刷新（3D 场景即时呈现新站位）
```

- 机位-only 指令走同一补丁（moves=[] + camera），原 camera-chat 端点保留
  （导演台等其它调用方在用）。
- 常量在 `config/constant.py` `SB_SCENE_ADJUST_*`；测试
  `tests/services/test_storyboard_scene_adjust_chat.py`（14 例）+
  `web/tests/three_scene_code_edit.test.js`（22 例）+
  `web/tests/spatial_prop_id.test.js`（复合名真实 replay 无占位球回归）。

### 9.2.1.1 罗盘方位约定（2026-12-10，东西南北 + 俯仰 + 距离）

对话调整链路引入**全链路统一的罗盘语言**（此前机位/朝向只有裸坐标和裸角度，
导演说「移到东边」「人物朝南」时 LLM 只能自己猜轴含义，口径不稳定）：

- **约定（唯一真源）**：`services/storyboard_spatial/compass.py` ——
  北=+Z、东=+X、南=-Z、西=-X；方位角 0~360°（0=北、90=东、180=南、270=西），
  **与角色 facing 完全同口径**（facing 0=+Z 即朝北），facing 角度本身就是
  罗盘方位角，零换算成本。约定文本 `COMPASS_PROMPT_NOTE` 由两个 chat service
  共用注入 SYSTEM_PROMPT，改口径只改一处。
- **上下/斜向**：罗盘只管水平分量；俯仰角（仰+/俯−）+ 水平距离 + eye 高度
  三件套与方位角一起覆盖任意方向（「机位在焦点东南 40° 方向、仰 10°、
  距离 4m、eye 高 2m」唯一确定机位，斜上/斜下/东北高机位无死角）。
- **prompt 注入方位快照**（换算在本端确定性完成，LLM 不用开三角函数）：
  `build_*_messages()` 里机位行附 `（在注视点东南40°方向、仰7°、距离4m、
  eye高1.5m）`（`describe_camera`，兼容 eye/target 的 [x,y,z] 与 {x,y,z} 两
  形态），角色朝向写 `朝向90°(东)`（`compass_name`）。
- **reason 升级**：两个 SYSTEM_PROMPT 要求 reason 用「方位角+俯仰+距离+高度」
  详细方位话术、人物朝向写罗盘方位，前端聊天气泡直接展示；JSON 补丁结构
  （moves/camera 坐标）**零改动**。
- **视口空间方位球**：3D 预览视口右上角常驻三维方位球（`spatial3d-compass`，
  `spatial_3d_preview.js _renderCompass`，类 Blender 导航球）——独立小场景
  只画方位轴（不放空间本体），叠加相机姿态每帧与主视图同步，拖拽/滚轮/
  对话改机位时实时跟转；北（红，+Z）/东（绿，+X）/南/西（灰）/上（蓝，+Y）
  五根 3D 轴，俯仰直观可见，透明叠加在主画布上。把对话调整用的方位约定
  可视化到编辑现场。
  **2026-12-16**：实现抽成可复用模块 `web/js/storyboard/three_compass_overlay.js`
  （`createCompassOverlay`，THREE 与渲染器由宿主注入），场景 3D 编辑器共用同一份
  （见 `location_3d_space_design.md` §5.2 / §12.14）；本预览行为不变，补了
  「画完还原视口 / 裁剪 / 清除色」与关闭时 `dispose()`，单测见
  `web/tests/three_compass_overlay.test.js`。
- **人物姿态三档（2026-12-10）**：对话支持「站/蹲/坐」调整。moves 的 actor
  增加 `pose`，只取 `1`（站立）/`0.62`（蹲）/`0.55`（坐），与前端
  `resolvePose` 的身体高度比例同口径；后端 `_parse_pose` 兼容中英文别名
  （站/蹲/坐、stand/crouch/sit）与近似数值（0.6→0.62，偏差 >0.15 不猜），
  常量集中在 `config/constant.py` `SB_SCENE_ADJUST_POSE_*`。前端
  `_collectEntities` 上报当前 pose（缺省 1），`three_scene_code_edit.js`
  在 makeActor/moveActor 上 upsert `pose`（数字与旧代码的 `pose:'蹲'`
  字符串都能替换，保留其余 options）；重放时 GLB 人偶站/蹲/坐任意两档
  互切由 `rebuildActorOnBendChange` 按 `resolvePose().kind` 重建骨骼
  （旧实现只比 bend，站↔坐不重建且坐姿无骨骼预设）。
- **真机兜底：LLM 把 pose 当枚举编号（2026-12-10）**：真机「让物业师傅蹲下」
  LLM 返回 `pose:2`，被严格校验丢弃，x/z/facing 又与原值相同 → 代码零差异、
  姿态不变。修复：prompt 明确「pose 是身体高度比例、不是 0/1/2 枚举」；
  `_infer_pose_from_instruction` 在 pose 非法/漏传时按导演原话推断——优先
  匹配含角色名的分句（「张三蹲下，李四坐下」各取各的），整句只有一种姿态
  时才全局套用；「站到李四左边」这类位置指令不匹配裸「站」，不会误把坐姿
  角色拉成站姿。
- 测试：`tests/services/test_storyboard_compass.py`（方位/词表/话术冒烟）+
  `test_storyboard_scene_adjust_chat.py`（pose 三档/别名/省略坐标兜底）+
  `web/tests/three_scene_code_edit.test.js`（pose upsert/增量插入）。

### 9.2.1.2 弹窗内选模型 + 陈旧模型判失效（2026-12-07）

真机案例：弹窗里发指令 → 后端 502「模型调用失败，请重试或手动调整」。两个原因：

1. 弹窗是全屏遮罩，底部对话条没有任何模型选择入口，模型只能取故事板
   「模型配置」里的对话模型，打开弹窗时改不了；
2. `resolveLlmModelSelection`（`web/js/storyboard/state.js`）对目录里
   **已不存在**的持久化选择原样透传，localStorage / `config_json` 里残留的
   `mimo-v2.5`（`/api/models` 只剩 mimo-v2.6-*）每次都被当成有效选择发给
   后端；bootstrap 的默认兜底只在「未选」时生效，永远纠正不了。

修复口径：

- 对话条上方新增「对话模型」下拉（`data-spatial3d-chat-model`），选项由纯函数
  `chatModelOptionsHtml`（`web/js/storyboard/spatial_3d_preview.js`）生成：
  分组同「模型配置」弹窗（推荐 / 家族 / 换供应商，复用
  `window.ModelCatalog.collapseLlmModels`），模型名一律 `escapeHtml`。
  切换即写 `state.selectedLlmModel` + `resolveSelectedLlmModel()` +
  `localStorage['storyboard_lastSelectedLlmModel']`（与 events.js
  `data-config-select="dialogue"` 同口径）→「重新生成3D场景」等同步生效。
  `show()` 每次切镜刷新选项；目录为空时显示「暂无对话模型」并禁用。
  下拉聚焦时方向键/Esc 不再被全局快捷键抢走（切镜/关闭）。
- 陈旧选择判失效：目录**已加载**（非空）却匹配不到 ⇒ 该模型已下线 / 供应商未
  配置 / 被禁用，清空并立即回落到目录默认（`pickDefaultLlmModel` /
  `applyDefaultLlmModelSelection`，口径同原 bootstrap：性价比档 →
  deepseek-v4-flash → qwen3.5-plus → 首个）。目录为空（请求失败/超时/未返回）
  保持原透传，不误伤本来可用的模型。
- 回落放在 `setModels({llm_models})` 里同步完成，**不留 null 窗口**：null 会被
  `serializeUiConfig` / `persistUiConfig` 原样写回服务端 `config_json`，
  覆盖掉用户原来的选择。拆分模型同样判失效，回落对话模型。
- 后端 `three-scene-chat` 仍要求显式传 `model` / `model_id`，不加后端兜底
  （前端选择是唯一入口）。
- 测试：`web/tests/storyboard_llm_stale_selection.test.js`（陈旧选择/回落/
  空目录透传）+ `web/tests/spatial_chat_model_select.test.js`（下拉选项分组、
  选中标记、转义）。

### 9.2.2 重新生成 3D 场景（2026-12-01，弹窗头部按钮）

头部工具栏新增「重新生成3D场景」（仅代码方案分镜可见）：

```
确认（覆盖提示）→ POST /api/storyboard/scene/{id}/regenerate-three-scene
  （storyboard:generate，与补建共用 supplement_scene_three_scene(force=True)）
  → 本镜画面描述/场景权威布景世界/段内链式上下文不变，重跑生成契约
    + 校验 + 碰撞/取景/槽位锚定守卫链
  → 只原子写入 prompt_json.three_scene_code / three_scene_code_initial
    （JSON_SET 字段级 patch，不用生成前的旧 dict 整列覆盖 prompt_json；
    生成期间底图落库、用户改描述等并发修改保持不动）
  → 前端清挂起的机位保存定时器（旧代码 + 旧机位不能在新代码落库后再写
    回去）→ 更新 scene._fullPrompt/preview → show(index) 重放
```

- Body `{model, model_id, vendor_id}` 均可选：缺省按故事板
  `config_json.selectedScriptSplitLlmModel` → 服务端默认拆分模型。
- force=True 跳过补建的「已有代码幂等 reused」短路（幂等保护仍在
  force=False 缺省路径）；响应带 `regenerated=true`。
- `StoryboardSceneModel.patch_prompt_json` 允许键严格限定为上述两个 3D 键，
  非法键拒绝；测试覆盖 force 覆盖并刷新 initial 基准、force=False 幂等，
  以及生成期间并发写入底图/用户描述时字段不丢失。

### 9.3 返回初始（2026-11-17）

顶栏「返回初始」，只对 three.js 代码分镜显示。
轨道拖动和滚轮不落库，回到初始对准的是已保存的 `setCamera`，不是观察角度。

- 基线字段是 `prompt_json.three_scene_code_initial`，整段代码一份，不是只记机位。
  新拆分在 `build_storyboard_scenes_from_parsed_script` 里与 `three_scene_code`
  写成同一份（景别取景与空间复核已经写回 `shot["three_scene_code"]` 之后）。
  之后机位保存只改 `three_scene_code`，不覆盖这份。
- 功能上线前已经改过机位的分镜，没有更早的原稿。第一次打开 3D 空间时，
  若字段为空，用当时落库的 `_fullPrompt.three_scene_code` 记一份并保存一次。
  预览接口里的站位碰撞可能改响应代码，那份不拿来当初始。
- 比较用最后一个 `setCamera`，容差 0.011，避免 `fmtNum` 两位小数看起来像改过。
  与基线相同则按钮禁用。确认后把预览代码和落库代码都写回基线整段并重放。
  这样一次机位保存若带上了碰撞插入的站位，也会一起回到初始代码。
  恢复不重跑景别取景守卫。
- 同一分镜的 prompt 写入走会话内队列，执行时再展开最新 `_fullPrompt`。
  「记下初始」和随后的机位保存按顺序落库，避免后完成的初始写入把刚改的机位盖回去。
- 旧 JSON 方案分镜不显示该按钮。复制分镜会连同 `prompt_json` 复制基线；
  智能插入不写 `three_scene_code`，因此也没有基线。

### 9.4 测试

- `web/tests/spatial_camera_edit.test.js`：
  `findLastSetCameraCall` 定位/跨行/fov 省略/防 resetCamera 误匹配、
  `rewriteSetCamera` 替换与追加/幂等、clamp、预设计算，
  以及 `ensureThreeSceneCodeInitial` / `sameSetCamera`。
  同文件还有空镜可见性与画幅用例。
- `tests/services/test_storyboard_camera_chat.py`（8 例）：消息组装
  （机位/实体清单/截断）、JSON 解析（围栏/超界 clamp/缺字段）、缺模型降级。
- `tests/services/test_storyboard_spatial_three_code.py`：
  发布分镜时 `three_scene_code_initial` 与 `three_scene_code` 相同。

### 9.5 导出至导演台（工作流画布）

故事板 → 工作流转换时 `three_scene_code` 随 shotJson 透传到分镜帧节点；
分镜帧「🎬 打开导演台（3D 空间）」按钮经轻量记录器重放（不依赖
three.js）把该镜空间映射为导演台人偶与机位，首次点击自动创建导演台
节点并连线。详见
`docs/storyboard/storyboard_workflow_conversion.md` §3D 空间 → 导演台；
实现 `web/js/director_stage_from_storyboard.js`，测试
`web/tests/director_stage_from_storyboard.test.js`（13 例）。

**画布导演台也支持对话改机位**：编辑器视口左下对话条（模型下拉 + 输入
+ 发送），走 `POST /api/video-workflow/camera-chat`（与故事板共用
`parse_camera_instruction`；LLM 输入注入导演台人偶坐标）。应用后随
工作流 400ms 防抖自动保存落库。机位 eye/target 双格式（数组/对象）
在前后端全链路兼容。
## 10. 人偶形象统一：导演台同款 GLB 人台（第四期，2026-10-27）

预览人偶从程序化几何体（胶囊四肢+蛋形头，1.55m）升级为工作流导演台
同款 `manny_mannequin.glb` 蒙皮人台（UE5 Manny，CC-BY 4.0 © sketchpunk，1.75m），两处人偶形象完全一致：

- **加载**（`web/js/storyboard/spatial_mannequin_glb.js`）：幂等单例
  `ensureMannequinTemplate`（three.min.js → GLTFLoader/SkeletonUtils
  懒注入 → GLB 拉取），失败返回 null 且允许下次重试；
  `getReadyMannequinTemplate` 同步读就绪模板（沙箱 makeActor 无法 await）。
  本模块静态 `import { loadThree } from './spatial_3d_preview.js'`，
  `loadThree` 必须带 `export`，否则 ES Module 链接期 SyntaxError，
  `bootstrap.js` 整条模块图失败，故事板详情永久卡在「正在打开故事板...」。
- **构建**（`buildGlbMannequin`，静态立正简版，不含导演台的关节组重挂
  与头骨手术）：SkeletonUtils.clone 共享模板 → 染色树脂材质
  （MeshPhysicalMaterial 同导演台 body 参数，r128 显式 `skinning=true`）→
  归一化（面向 +Z、1.75m、脚底贴地、水平居中）→ 上臂从 T-pose 旋成
  垂臂微外张（与导演台同一目标向量 `(0,-1,±0.07)`）→ 头顶 label。
  蹲姿弯膝后，蒙皮包围盒仍是站姿盒子，不能用来贴地。站姿脚骨离地的高度就是鞋底厚度，蹲姿把脚骨降回同一高度，鞋底回到 y=0。
- **换 pose 必须重建**（2026-11-18 `760ea421`，`rebuildActorOnBendChange`）：
  GLB 人偶的蹲/坐骨骼只在创建时烘入，`moveActor` 只改站位与朝向，对 GLB
  骨骼是 no-op——增量镜把站姿角色改蹲姿，人偶仍站立（程序化回退人偶靠
  scale 近似已生效，无此问题）。`moveActor` 检测到 bend 变化即销毁并按新
  pose 重建该人偶：保留位置/朝向/色号，更新 `ctx.actors[name]` 引用，
  dispose 契约同上（只回收独立材质，不碰共享 geometry）。重放结束
  `placeHeldProps` 按最新引用统一放掌心，手持道具自动跟随重建。画中画与
  机位截图走同一沙箱重放，重建自动同步；生图截图 `refresh:true` 时按重建
  后的人偶重截。
- **回退**：模板未就绪/构建失败回退原程序化人偶（`buildMannequin`），
  预览不阻塞。
- **dispose 契约**：克隆实例共享模板 geometry（整棵子树打
  `userData.isGlbMannequin` 标记），预览销毁只回收每偶独立的材质/贴图，
  禁止 dispose 共享 geometry。
- **镜头视角净化**：机位 gizmo（视锥/机位方块/对焦十字/视线虚线/机位标签）打
  `userData.isCameraGizmo` 标记，画中画渲染前隐藏、渲染后还原——
  编辑辅助不进镜头画面。
- **入口预载**：3D 预览弹窗打开会先 `ensureMannequinTemplate`，
  保证 GLB 形象一致。
- 测试：`web/tests/spatial_mannequin_glb.test.js`（vitest：模板加载
  幂等/失败重试、构建归一化/立正/子树标记、预览链路接线、`loadThree` 必须 export）。

## 11. 景别取景守卫（第五期，2026-11-01）

> **商业实现细节不在本文**：景别取景守卫的修复算法、后退限位、救援分支与竖屏同框约束。已迁入企业包文档

### 11.1 问题与决策

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」对应小节。


### 11.2 取景几何界定

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」对应小节。


### 11.3 修复算法（`repair_camera_framing`）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」对应小节。


### 11.4 挂点

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」对应小节。


### 11.5 测试与验证

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「A. 景别取景守卫（第五期，2026-11-01）」。

## 12. 站位碰撞守卫（第六期，2026-11-02）

> **商业实现细节不在本文**：站位碰撞判定与修复算法、槽位锚定守卫、守卫链修补。已迁入企业包文档

### 12.1 问题与决策

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.2 几何界定（按预览实际渲染取值）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.3 修复算法（`plan_push_apart` / `repair_collision_step`）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.4 提示词配套

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.5 测试与验证

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.6 体块碰撞演进（2026-11-21，站立角色不穿家具）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.7 判定升级（2026-12-01，手穿门板案）与存量收敛

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.8 防再现（2026-12-01，故事板8 分镜15/16 世界漂移再现案）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.9 站位-槽位锚定守卫（2026-12-01，故事板8 分镜15/16 站位写飞案）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。


### 12.10 守卫链修补（2026-12-04）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「B. 站位碰撞守卫与站位-槽位锚定（第六期起）」。

## 13. 3D 空间 → 分镜生图：机位截图构图参考（2026-11-03）

### 13.1 问题与实验依据

用户报告「生图效果不是 3D 参考图的效果」（哈利波特故事板：3D 预览特写对准角色头部，
生图却是南瓜灯道具特写+人物无头）。对照实验定位根因：

- **E1**（单镜直出，同 prompt 同参考图各 3 次，A 含道具图/B 去道具图）：9/9 构图正确；
- **E2**（同参考图 + 历史 2x2 宫格 JSON，3 次）：3/3 复现崩坏——格 1 正常，格 2+ 被
  参考图带偏（道具特写吃掉人物）、格 4 主体全丢。宫格多格拼图对构图服从度随格子
  序号衰减，是直接根因；
- three_scene_code 的空间数据（机位/站位）**零进生图链路**（`_compose_image_prompt`
  只拼 title+scene_desc+perspective+lighting），是结构性缺口。

### 13.2 方案：按镜分流 + 3D 机位截图构图参考

**生图模式**（`storyboard_agent_cli_service._process_one_image_batch_job`）：

- quality 首帧批任务**按批分流**（2026-11-19 定稿；建议先读 §13.6 了解整批分流
  的来由——同日早间的按镜分流中间形态存在双路竞态事故，已由本开关根治）：
  批内存在 `three_scene_code` 镜（`_collect_three_scene_ids` 非空）→ **整批单镜直出，
  宫格路径整体退出**——不调用 `grid_service.process_job`，全部场景走单镜循环
  （3D 镜带 3D 截图参考，无 3D 镜挂前一镜依赖、用前一镜成图作参考）；整批无 3D →
  保持首帧宫格（含降级链）。开关 `QUALITY_3D_SINGLE_DIRECT_ONLY=False` 回退按镜分流
  旧行为；`QUALITY_GRID_FIRST_FRAME_ENABLED=False` 为整批强制单镜的实验临时态。

**构图参考传递**（文字构图指令与机位截图一起用；截图只进图片参考图）：

- 前端 `web/js/storyboard/three_shot_capture.js`：离屏 WebGL（720px 宽、底色
  0xeef1f6、灯光与预览弹窗一致、GLB 人偶模板预载）重放 three_scene_code 链到
  本镜。道具按 `build` 画出的网格渲染，没有外形时退回圆球，都不把世界库参考图贴进场景。按 `setCamera`
  （读取侧若修过站位碰撞，截图用修复后的代码；机位仍是模型写的 `setCamera`）渲染一帧 → 上传
  （`/api/upload-agent-image`）→ URL 写回 `prompt_json.three_shot_ref_image`
  （经 `sceneToPromptPayload` 全量写回，three_scene_code 不丢）。同一次渲染还按
  真实角色网格顶点做视锥检测（蒙皮人偶先经 `boneTransform` 取当前姿态），写回
  `prompt_json.three_shot_actor_visibility = {camera, aspect, actors}`——不再用
  固定人宽猜「中心出画但身体可能入画」；
- ensure 时机：批量生成（`submitMissingFirstFrameBatch`，仅补缺失）+ 单镜直填生图
  （`sendDirectImage`）+ 3D 预览之外的任何生图入口都会自动补齐；
- 服务端 `generate_image` 把该截图插到**图片链路参考图首位**+图例「图1是3D空间构图：
  本镜机位视角」。**注入在图片链路而非共享的 scene_context**——防止 3D 人偶截图
  混进视频 multi_reference 参考图。
- 文字构图指令（`three_composition.py`）只写测量：到焦点的米数、高低、
  人和道具的画面左右。不写「右前 / 右后」（旧词表把脸前方误写成右后方），
  不按距离写成特写或中景，不按距离写成在手中或在身旁，
  也不要求离焦点最近的人物当构图中心。画面描述里的三分线不能把左右改到另一侧。
  角色可见性优先消费 `three_shot_actor_visibility`（机位与画幅新鲜校验通过才用）；
  缺失或过期时只按角色中心点投影，不再复用取景守卫的 `FRAMING_ACTOR_HALF_WIDTH`
  猜人体轮廓——该常量仍只服务取景修复。图1的图例要求成图左右跟这张 3D 截图，
  场景图只提供材质和气氛。
  指令尾部禁则（2026-11-30 缺陷修复：成图人物悬浮/机位偏移）：
  ①落地——每个人物脚底接触地面（或所站家具顶面）、重心落在双脚之间，
  不得悬浮/漂浮/离地、不得半截陷入地面或家具，前后遮挡符合实际站位；
  ②机位锚定——拍摄视角以本镜机位为准，不得抬降视点、绕到另一侧或切换成
  场景参考图的视角站位。

### 13.3 测试

- `tests/services/test_quality_first_frame_three_split.py`：分流集合、process_job
  skip 排除、_three_shot_ref_item（缺一返回 None）、scene_context 不泄漏（视频防
  污染回归）、generate_image 首位注入、按批分流三态（3D 批零宫格 / 纯宫格批回归 /
  回滚开关）。15 例中 14 过 + 1 例存量环境 error（`test_collect_three_scene_ids_mixed`
  tmp_path 权限坑，与本功能无关）；
- 真实链路：scene 107/118 带 3D 截图生图 2 轮，构图与 3D 机位对齐（前景背影/双人
  中景完整）；图例正确；视频参考负验证通过；
- 前端端到端（浏览器内动态 import 实测）：截图→上传→写回→three_scene_code 保留。
  开发中修复 3 个 BUG：state 默认导入、ctx.root 挂载（无 ctx.scene）、GLB 模板预载。

### 13.4 分镜图直接参考场景库照片和 3D 截图

已有场景库 `reference_image` 时，人物图批次不再另生成一张去掉人的场景图。效果模式不再按视线夹角出空镜，速度模式和均衡模式也不再提交 `item_type=9` 的 2×2 空镜宫格。分镜上已经写下的 `scene_background_plate` 不参与出图，不顶替场景库照片，也不写回 `location.reference_image`。

每个分镜图同时参考两张：场景库里已有的场景图，和这一镜的 3D 截图 `three_shot_ref_image`。截图插在图片参考图首位，场景库照片留在参考图里。缺截图时只留场景图和文字构图指令。不改已保存的 `three_scene_code`。

预览弹窗的「生成参考图」按钮已于 2026-12-10 移除（与自动链路重复：单镜生图
提交前 `ensureSpatialSnapshotsQuiet` 自动生成/保鲜快照，见 9.2 链路；
批量补图链路另有 3D 构图截图 `three_shot_ref_image` 与俯视鸟瞰覆盖）。
这一镜已有 `three_shot_ref_image` 时，人物图不再附上这张旧快照。没有 3D 截图时，新鲜快照仍按参考图注入。
效果模式和均衡模式里，写了 `three_scene_code` 的镜头不挂前一镜依赖，参考图不附前一镜成图。没有机位的镜头仍等待并引用前一镜，前一镜带机位时也一样。
代码在 `services/storyboard_agent_cli_service.py` 的 `generate_image`。重启 Python 后，新的人物图批次才按这条规则出图。

### 13.5 场景朝向分桶缓存：机位大偏角换该朝向专属空场景图（2026-11-19）

> **商业实现细节不在本文**：场景朝向分桶缓存、quality 首帧双路出图、对面图机位隔离与同名角色幂等替换。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「C. 生图侧商业出图链路（场景朝向分桶 / quality 双路 / 对面图机位隔离）」。

### 13.6 quality 批双路出图：当日补丁与根治（2026-11-19）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「C. 生图侧商业出图链路」。

### 13.7 对面图镜机位归属通道：鸟瞰 shot 绿标 + 机位隔离指令 + VL 自检（2026-11-22）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「C. 生图侧商业出图链路」。

### 13.8 同名角色幂等替换（2026-11-24）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「C. 生图侧商业出图链路」。

## 14. 空间回看（2026-11-07）

> **商业实现细节不在本文**：空间回看的 LLM 补丁策略、入画复验与回看拒收规则。已迁入企业包文档

### 14.1 入画实测与确定性复验（2026-11-18）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「D. 空间回看（2026-11-07）」对应小节。


### 14.2 竖屏同框事实与场景范围（2026-11-25）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「D. 空间回看（2026-11-07）」对应小节。


### 14.3 回看补丁的「镜头嵌入人物」拒收（2026-11-28）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「D. 空间回看（2026-11-07）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「D. 空间回看（2026-11-07）」。

## 15. 描述方位校对（2026-11-14，LLM 语义级，无词表）

> **商业实现细节不在本文**：描述方位校对的提示词规则、描述-布景可见性一致性判定。已迁入企业包文档

### 15.1 为什么不用词表（第一版被否决的教训）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。


### 15.2 生成侧根治：描述禁写画面方位

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。


### 15.3 拆分链路校对（llm/desc_side_reconciler.py）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。


### 15.4 撤销的挂点

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。


### 15.5 测试

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。


### 15.6 布景可见性：描述-布景一致性（2026-11-28，故事板19分镜1 病根）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「E. 描述方位校对与描述-布景一致性（2026-11-14 起）」。

## 16. 双参考 + tan_h 归一化投影 + 守卫景别距离上限（2026-11-16）

### 16.1 主生图链路 tan_h 漏传修复

双参考实验 dry-run 发现全部镜的构图指令人物都落「画面中央」：`scene_context`
调 `build_directive_for_scene` 时漏传 `tan_h`，`screen_side` 退化为绝对角度
模式（0.3≈17°），4.5m 机位下 1.8m 横向 band 的投影角全部小于阈值，左右排布
信号整条丢失。修复：调用点按本镜机位 fov + `workflow_ratio` 画幅算
`tan_h_from` 传入；修复后投影与 3D 机位截图逐人一致（分镜2 李左/王中偏右/
赵右）。上轮参数化只改了校对器调用点漏了主链路——改函数签名必须 grep 全部
调用方（与 TypeError 被吃事故同型教训）。

### 16.2 双参考：场景库照片和 3D 机位截图一起传

分镜出图不再生成空镜底图，也不再读取 `storyboard_spatial.pass_three_shot_ref_on_plated`。有 `three_shot_ref_image` 的镜一律把截图放在图片参考图首位，场景库照片留在后面。指令的「站位身份标识」颜色行在截图存在时写上。注入仍在图片链路（`generate_image`），不进 `scene_context`，视频 multi_reference 不收人偶截图。YAML 里的旧开关键可以留着，出图不读它。

### 16.3 取景守卫：拉远受景别距离上限钳制（方案A）

> **商业实现细节不在本文**：取景守卫拉远受景别距离上限钳制的实现。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「F. 取景守卫景别距离上限（方案A，2026-11-16）」。

### 16.4 测试

- `tests/services/test_storyboard_spatial_three_framing.py`：拉远钳制 2 例
  （近景 2.2m 钳制用真机 463 数据、中景 4.0m 钳制），25/25 过；
- `tests/llm/test_desc_side_reconciler.py`：tan_h 新语义断言同步（远景 14.6m
  埃文视觉居中、颜色行 fixture 改 16:9 tan_h 适配竖屏出画、tail 文案）；
- 存量豁免（2026-11-19 复核）：`test_storyboard_spatial_projection.py` 3 例
  （均 `LicenseAccessDenied`，无许可证环境的预存行为，见 §7）、首帧宫格
  grid service 12 例，为改动前基线失败（stash 对比一致），随本体系后续
  重构处理。

### 16.5 落库机位是唯一真源（2026-11-17）

落库的 `three_scene_code`（`setCamera`）是机位唯一真源。`repair_framing_sequence`
只在拆分落库前跑一次质检；此后预览、前端截图、构图指令、描述校对、生图
全部使用落库原机位。

改动前的矛盾：前端 3D 截图按落库机位渲染，生图文字指令和描述校对却按守卫
重摆后的机位投影，模型收到两个矛盾的机位信号。生图
`scene_context` 与校对器 `_collect_desc_shots` 已去掉守卫调用。预览响应不再
把守卫结果写回 `three_scene.code`，诊断（`framing_repaired`）仍挂上，供用户
在 3D 编辑器里手动调整。`tan_h`（fov + 画幅）保留，那是投影归一化。

§16.3 的景别距离上限仍约束**拆分落库前**那一次守卫，不在读取侧或生图侧重跑。

### 16.6 后退不出房间 + 竖屏同框约束（2026-11-25）

> **商业实现细节不在本文**：后退限位与竖屏同框约束的守卫实现。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「G. 后退不出房间 + 竖屏同框约束（2026-11-25）」。

## 17. 描述-3D 入画一致性闭环（2026-11-18）

> **商业实现细节不在本文**：描述与 3D 入画一致性检测器与提示词对齐。已迁入企业包文档

### 17.1 问题：拆分 LLM 同次输出内部不自洽，生图模型被迫仲裁

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「H. 描述-3D 入画一致性闭环（2026-11-18）」对应小节。


### 17.2 方案：肇事者自修 + 兜底对齐，同一检测器

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「H. 描述-3D 入画一致性闭环（2026-11-18）」对应小节。


### 17.3 边界

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「H. 描述-3D 入画一致性闭环（2026-11-18）」对应小节。


### 17.4 测试

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「H. 描述-3D 入画一致性闭环（2026-11-18）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「H. 描述-3D 入画一致性闭环（2026-11-18）」。

## 18. 构图指令的「水平镜头角度」朝向档位（2026-11-18）

### 18.1 问题：朝向是唯一没有文字信号的构图维度

真机分镜10（更衣室，scene 628）：3D 里李卫国 `facing:-90°`、机位在其东北侧
（夹角 137.6°，截图是标准背影），成图却是正脸翻包。生图提示词里朝向信号
为零：构图指令只写位置与距离，描述只写「身体侧向储物柜方向」（镜头相对
朝向无陈述，校对器规则还明确不动脸的朝向），参考图说明只锚左右——朝向
唯一载体是机位截图的像素。GPT Image 2 同时收到正面肖像参考图（图2 是角色），
人脸偏置压过截图信号，把后侧 3/4 画成正脸。对照：人物的左右位置有数字 +
颜色身份行 + 截图三重冗余，朝向却是单通道。

### 18.2 方案：五档机位进构图指令（确定性测量）

摄影惯例的水平镜头角度分五档，档界取相邻档中点 ±22.5°：

| 档位 | 夹角 | 说明 |
| --- | --- | --- |
| 正位 | < 22.5° | 面向镜头 |
| 前侧 3/4 位 | 22.5°~67.5° | 露左脸/露右脸 |
| 侧位 | 67.5°~112.5° | 正侧，露左脸/露右脸 |
| 后侧 3/4 位 | 112.5°~157.5° | 露左脸/露右脸 |
| 背位 | > 157.5° | 背对镜头 |

- 夹角 = 角色前向（`facing` 的 rotation.y，前向 = (sinθ, cosθ)）与「角色→
  机位」向量的夹角；露脸侧由叉积符号判定（角色局部 +X 是左侧，
  与 three_space_review 骨骼实测同口径）；
- 链重放复刻前端沙箱语义：`replay_actor_facings`（three_collision）——
  makeActor 不带 facing = 0，moveActor 不带 facing = 沿用，startScene 清空；
- `build_directive_for_scene` 自动把朝向表传入 `build_composition_directive`，
  每个画面内角色的站位句尾追加档位（如「李卫国位于画面中央、距机位约
  3.1 米、后侧 3/4 位（露左脸）」），出画角色不标注（不画）；
- 指令尾部追加一句档位词汇表锚定（与颜色行同思路），防止模型把术语当
  装饰文字忽略；
- 参考图说明（`_three_shot_ref_item`）同步补「人物朝向以图与档位标注为准」。

向后兼容：`build_composition_directive` 的 `actor_facings` 为可选参数——
校对器（desc_side_reconciler）与回看复验（verify_frame_coverage）照旧不传，
它们的投影事实不需要朝向；只有生图主链路（scene_context →
build_directive_for_scene）输出档位。

### 18.3 测试

`tests/services/test_storyboard_spatial_facing.py`（8 例）：五档与正负侧、
±22.5° 档界、退化输入、链语义（makeActor 默认/moveActor 沿用/startScene
清空）、真机分镜10 几何指令集成、链内改朝向生效、不传 facings 的旧形态。

### 18.4 分镜4 真机复查带出的两个配套修复（2026-11-18）

> **商业实现细节不在本文**：朝向档位配套修复的守卫与提示词调整。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「I. 分镜4 真机复查带出的两个配套修复（2026-11-18）」。

## 19. 缺 3D 空间代码的界面标识（2026-11-25）

**问题**：效果模式开了 3D 导演台的故事板，某段拆分 LLM 整段漏写
`three_scene_code` 而被强制采用发布（2026-11-24 故事板 18 分镜 6/7/8，根因见
[剧本拆分质检](storyboard_script_split_qc.md)「质检耗尽」）。这类分镜只有
`spatial_layout`，`hasSpatialLayout` 仍为真 → 3D 入口照常显示，点开后走 §5 的
存量 JSON 渲染路径（圆柱 + 球头占位、不叠加场景世界），观感与相邻分镜完全不同，
界面上却没有任何说明。

**判定**（`isMissingThreeSceneCode(scene, scenes)` 与
`markMissingThreeCode(previews)`，同一口径的两份数据源——前者读分镜的
`_fullPrompt`，后者读 `/spatial-previews` 条目的 `three_scene.kind`）：

- 自身没有 `three_scene_code`（不是代码方案），只有布局数据；
- 同一故事板里**另有**带代码的分镜。

后半条用来区分「拆分漏写」与两种正常情况：旧 JSON 方案时代的存量故事板、关闭
3D 导演台拆分的故事板——这两种全板都没有代码，不属于缺失，不标。接口只返回
携带空间数据的镜，所以预览侧「不是代码方案」等价于「只有布局数据」。

**标识位置**：

1. 分镜卡状态行：`missingThreeCodeBadge`（`web/js/storyboard/render.js`）→
   `<span class="status failed">缺 3D 代码</span>`，hover 说明后果；文案走
   i18n `label_shot_missing_three_code` / `title_shot_missing_three_code`
   （中英均已登记）。
2. 3D 预览弹窗（`web/js/storyboard/spatial_3d_preview.js`）：
   - 视口顶部常驻警示条 `.spatial3d-missing-code`（文案
     `MISSING_THREE_CODE_NOTICE`，不拦截指针，不挡视口拖拽）；
   - 「一致性诊断」面板补一条 error 级记录「缺失 …」（`diagnosticsHtml`）——
     后端没有代码可诊断，这条由前端补上，避免显示「未发现空间矛盾」；
   - 头部角标计数含这一条（`_syncBadge`：原先 `show()` 与
     `_refreshDiagnostics()` 两处重复的角标逻辑合并于此）。

**范围**：只做标识。不改变放行规则（缺代码的段仍被强制采用）、预览渲染（仍走
存量 JSON 路径）与生图行为（仍不带 3D 参考）。

> 2026-12-01 起新增**补建**通道：补全分镜图前的 3D 覆盖检测会对缺代码的目标镜
> 调 `POST /scene/{id}/supplement-three-scene` 按需补建 3D 场景（复用拆分同一套
> 生成契约与守卫链），补建后该镜走 3D 单镜直出。本节标识口径不变（仍按
> `isMissingThreeSceneCode` 判定并展示「缺 3D 代码」徽标），补建成功后徽标随
> `_fullPrompt.three_scene_code` 写回而消失。详见
> [storyboard_auto_missing_images.md](storyboard_auto_missing_images.md)
> 「分镜 3D 场景补建接口」。

**测试**：`web/tests/spatial_missing_code.test.js`——判定真值表、预览标记与缓存、
诊断面板输出、界面挂点源码约定、中英 key 登记。上线前用真实库数据核对过：
重拆前的故事板 18 恰好标出分镜 6/7/8（分镜 4 不标），重拆后的故事板 18 与故事板
5/6（全部带代码）一个都不标。

## 20. 成图 3D 一致性审查（独立模块，2026-11-26）

> **商业实现细节不在本文**：成图一致性审查模块的判定与编排。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「J. 成图 3D 一致性审查（独立模块，2026-11-26）」。

## 21. 正反面矛盾：「声明正前方」落地背位（2026-11-28，故事板24 分镜2/3/5/7 病根）

> **商业实现细节不在本文**：正反面矛盾检测器、四件套修复与回看提示词。已迁入企业包文档

### 21.1 调查结论（先于修复）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「K. 正反面矛盾：「声明正前方」落地背位（2026-11-28）」对应小节。


### 21.2 四件套

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「K. 正反面矛盾：「声明正前方」落地背位（2026-11-28）」对应小节。


### 21.3 测试与真机验证

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「K. 正反面矛盾：「声明正前方」落地背位（2026-11-28）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「K. 正反面矛盾：「声明正前方」落地背位（2026-11-28）」。

## 22. 结构化角色环位（orbit_degrees，2026-11-29）

§21 的四件套能发现「描述要脸、机位在背后」，但修复仍依赖 3D 回看 LLM 输出
坐标补丁；任务88 的回看已在推理中算出正确机位，却因输出 token 耗尽正文为空，
错误第一稿继续落库。根因是机位语义仍由 `setCamera eye` 和自由文本
`camera_anchor.relative_to_character.position` 双通道承载。本次把角色相对
机位改成结构化字段，后端确定性求解，不再靠 `scene_desc` 正则判断是否「要脸」。

### 22.1 字段契约

`prompt_json.spatial_layout.camera_anchor.relative_to_character`：

```json
{
  "character_id": "char_001",
  "name": "李卫国",
  "orbit_degrees": -30,
  "distance_m": 1.5,
  "eye_height_m": 1.55
}
```

- `orbit_degrees` 必填：0°=角色脸正前方，正值=角色右侧，负值=角色左侧，
  ±45°=前侧 3/4，±90°=侧位，±135°=后侧 3/4，±180°=正背面；归一区间
  `(-180, 180]`。
- `distance_m` / `eye_height_m` 可选：缺省时沿用当前 `setCamera` 到角色的
  水平距离与 eyeY。`target/fov` 仍由 `setCamera` 承载。
- 自由文本 `position` / `distance` 不再作为机位真源；背影镜写 ±180°，
  不会被误改成正面。
- 无在场角色（`characters_present` 为空）的镜头没有可锚定的角色，必须**整个
  省略** `relative_to_character` 键；提示词明确禁止写 `{}` / `null` / 空字符串
  （`llm/script_parser.py` 与商业 3D 条款第 10 条同步）。服务端把空对象 `{}`
  与 `null`、缺字段一律按「无 orbit 意图」处理，与求解器
  `get_camera_orbit_anchor()` 的 `if not relative: return None` 同口径。

### 22.2 确定性求解与挂点

> **商业实现细节不在本文**：结构化角色环位的确定性求解与挂点。已迁入企业包文档
> `docs/storyboard/spatial_3d_preview_repair.md` 的「L. orbit 环位确定性求解（2026-11-29）」。

### 22.3 测试

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「L. orbit 环位确定性求解（2026-11-29）」。

## 23. 跨 location 段边界穿透修复（2026-12-03，world2 故事板3 分镜9-13）

> **商业实现细节不在本文**：守卫链跨场景注入的修复与同类写侧缺陷。已迁入企业包文档

### 23.1 事故现象

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」对应小节。


### 23.2 根因

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」对应小节。


### 23.3 修复（双保险）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」对应小节。


### 23.4 测试

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」对应小节。


### 23.5 写侧同类缺陷：守卫链跨场景注入 `moveActor`（2026-12-07，world311 第2集 分镜14）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「M. 跨 location 段边界穿透修复（2026-12-03）」。

## 24. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03，故事板3 分镜5）

> **商业实现细节不在本文**：姿态继承与截图保鲜的守卫实现。已迁入企业包文档

### 24.1 事故链

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「N. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03）」对应小节。


### 24.2 修复

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「N. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03）」对应小节。


### 24.3 存量与验证

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「N. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「N. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03）」。

## 25. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03 傍晚，故事板3 分镜6-12）

> **商业实现细节不在本文**：orbit 机位穿门墙的通用守卫与画缘约束。已迁入企业包文档

### 25.1 根因

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「O. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03）」对应小节。


### 25.2 通用修复（对所有新故事板生效）

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「O. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03）」对应小节。


### 25.3 存量与验证

> 已迁入企业包文档 `docs/storyboard/spatial_3d_preview_repair.md` 的「O. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03）」对应小节。

> `docs/storyboard/spatial_3d_preview_repair.md` 的「O. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03）」。

## 26. 重放收尾误搬不相交的道具：改按真实几何判定（2026-12-08，world300 第1集 分镜6「贴纸浮空」）

### 26.1 现象

分镜6 的 3D 预览/机位截图里，左墙上的两张拆迁通知变成两块又高又大的红/白
竖板，悬在程野身前半空并遮住他半边身体。场景世界代码里通知明明贴墙
（`makeProp('拆迁通知新', 0.72, 3.1, …)`，左墙内表面 x=0.75）。同板分镜5
（从程野背后拍王姨）红色通知悬在走廊正中、程野面前。

### 26.2 根因

重放收尾 `finishReplay → liftHandheldProps`（`spatial_3d_preview.js`）的本意是：
角色 0.5 米内、没写 `hold` 的道具若钻进身体前方 0.34 米以内，就推到小腿前方，
免得被自己的腿挡住。但触发条件只看「水平距离 ≤ 0.5 米」且「沿朝向的前向投影
< 0.34 米」，于是：

- 分镜5 `moveActor('程野', 0.25, 3.1, {facing: 180})` 后，「拆迁通知新」
  (0.72, 3.1) 距程野 0.47 米，通知在他正侧方（front=0 < 0.34）→ 命中；
- 横向偏移 0.47 米被钳到 0.12，再推到前方 0.34 → 落到 (0.37, 2.76)，离墙
  38 厘米悬空；
- 「拆迁通知旧」(0.72, 2.9) 距程野 0.511 米，刚好超过 0.5 米阈值，留在墙上——
  所以只浮起来一张。

同一镜段链上分镜3 自己 `makeProp('拆迁通知', 0.7, 3.0, {id: 'prop_002'})` 建的
剧本道具同样被搬走（它不是世界布景件，只按 id 命名空间修不行）。

三条出图通道（机位截图 `three_shot_ref_image`、空间快照、本镜绿标鸟瞰）都走
`replayToIndex`，所以浮空通知一并进了生图参考图。后端守卫只读代码坐标，
不知道这次渲染期位移。

### 26.3 修复：改按真实几何相交判定

`liftHandheldProps`（`spatial_3d_preview.js`）的触发条件从「水平距离 ≤0.5 米 +
前向投影 <0.34 米」换成真实几何：

- `posedLocalBox`：把网格顶点（蒙皮人偶取当前姿态顶点）变换到人偶自身坐标系求
  紧凑包围盒。在人偶自己的坐标系里比较，朝向任意角度都不失真；人偶盒一次
  重放里每个角色只算一遍。
- `measurePropBodyOverlap`：道具盒与人偶盒相交后给出相交体积、相交体积占道具
  体积的比例、道具中心是否落在人偶盒内。按渲染出来的样子算——没写 `build`
  的道具是占位球，也按球的体积参与；薄片等零体积网格只要相交就按全量算。
- 触发外推须同时满足：
  1. 道具没写 `hold`，且不是布景世界固定件（`isWorldClone`，位置由世界代码定）；
  2. 道具中心在角色身前 0.34 米以内（沿角色朝向的前向投影 <0.34）。已在身前
     0.34 米以外的不动，与原行为一致；
  3. 道具盒与人偶盒相交，且「道具中心落在人偶盒内」或「相交体积 ≥ 道具体积
     的 25%」。
- 同时被多个角色挡住时，推到相交体积最大的那个角色身前（原行为按最近角色）。
  推送位置不变：身前 0.34 米、横向 ≤0.12 米。
- 粗筛：道具与角色原点水平相距超过 1.5 米不参与。没有几何能力的引擎桩
  （vitest 假 THREE）直接跳过，代码坐标是真源；判定抛错时保留代码位置并记一条
  `replayWarnings`，不中断重放。

### 26.4 影响面与验证

- dev 库全量（真实 `replayToIndex` 重放 10 个故事板 165 个 3D 分镜，无头
  Chromium + 真实 three.js + GLB 人台）：
  - 旧阈值判据外推 97 个「分镜×道具」组合（6 个故事板 58 镜）；新判据外推
    65 个（5 个故事板 40 镜），其中世界布景件 0 个。
  - world300 分镜5/6 的三张通知留在墙上（x=0.68~0.73，距墙面 2~3 厘米）。
    修复前 6 镜渲染与线上机位截图逐像素差 ≤0.1%，复现可信。
  - 新增的几何计算使单次重放耗时中位 0.9→6.3 毫秒、P90 2.0→14.3 毫秒、
    最大 5.0→32.9 毫秒（5 个角色的镜头）。
- 测试：`web/tests/spatial_lift_props.test.js`，THREE 桩带几何（顶点、world
  矩阵、Box3/Matrix4），9 例：桩自检、贴墙通知不搬、世界件不搬、相交 ≥25%
  外推、相交 <25% 不外推、中心在盒内即外推、身前 0.34 米以外不动、朝向 90°
  不失真、以实际相交的角色为准。对实现做 7 处人为破坏（门槛改 0/50%、去掉
  中心条件、去掉身前守卫、世界件参与、退回旧判定、不进人偶坐标系）均有对应
  用例变红。
- 存量截图不会自动重拍：`three_shot_ref_code_hash` 只覆盖本镜自身代码，批量
  补图（`refresh: false`）会继续复用旧截图；单镜生图与手动审查会强制重拍
  （`refresh: true`）。

### 26.5 为什么不是「中心偏移」判据（2026-12-08 复核记录）

第一版修复按「道具中心在体宽以外（侧向 >0.25 米）不搬」排除。用真实几何
复核（方法同 §26.3）发现它过粗。样本为角色 2 米内的 185 个「分镜×道具」组合：

| 阈值判定（修复前） | 与人偶相交 | 不相交 |
| --- | --- | --- |
| 搬动（97） | 83 | 14 |
| 不搬（88） | 3 | 85 |

- 真正没碰到人偶的误伤只有 14 处（含 world300 通知：与人偶盒间隙 0.218 米）。
- 「中心偏移」判据停止外推的 41 处里，27 处仍与人偶相交（占道具体积
  9%~37%）：道具自身有体积，中心在体宽外，盒体仍伸进了人偶范围；其中绝大
  多数是没写 `build` 的 32 厘米占位球。对这 27 处属过度排除。
- 人偶包围盒（自身坐标系）：站姿半肩宽 0.25 米、前后 -0.21~+0.23 米；坐/蹲
  及持物摆臂后前向到 +0.47~+0.59 米。

所以最终采用「真实相交」判据：按上表它只停止那 14 处误伤，保留相交道具的
外推。

已知边界：

- 包围盒相交是近似：人偶盒有空角（如坐姿两膝与躯干之间），道具可能「碰到
  盒」而没碰到身体；25% 门槛与「中心在盒内」用于过滤擦碰。
- 判定发生在 `placeHeldProps` 之前，持物摆臂不改变本次判定用的人偶盒。
- 存量 legacy 全链数据（段首带 `startScene`）里的布景件没有 `isWorldClone`
  标记，只能靠「不相交」保护。

## 27. 相邻镜越轴（180° 轴线）判定（2026-12-08，world311 第1集分镜4→5）

### 27.1 病根：既有守卫全是「单镜内部」检查

真机 2026-12-08 world311 第1集（storyboard 136）：分镜4 机位 `eye=(0.22,1.6,5.21)`、
分镜5 机位 `eye=(2.55,1.5,-0.71)`，两镜共同在画角色都是赵志高、王小胖，机位分居
两人连线轴线两侧 3.11m / 3.20m，绕焦点方位角相差 **176.8°**——观众看到的角色左右
关系整体翻转。

既有守卫（站位碰撞、景别取景、orbit、槽位锚定、`desc_facing_back_conflict` 正反面
诊断）**从不比较相邻两镜的机位关系**，所以这条路径无人拦截；拆分提示词的
「180 度轴线原则」只约束首帧描述文本，不约束 `setCamera`。

### 27.2 判定口径（社区公共层 `services/storyboard_spatial/three_axis.py`）

本节只描述**测量与判定**（社区保留能力：预览要能显示越轴诊断）。**修复策略
（机位镜像、30° 推开、三重校验）是商业实现，随 3D 商业包迁入 enterprise**
（`services/storyboard_spatial/three_axis_repair.py`），社区经
Provider 委托调用；商业修复不可用时只出诊断、不改机位。分层与既有先例一致：
`three_framing`（公共测量层）/ `three_framing_repair`（商业修复层）。

- **轴线选取**（解析不出即 fail-open 跳过）：两镜共同在画角色 ≥2 → 两人连线
  （`kind='pair'`，名字排序固定方向，防角色互换站位假翻转）；恰好 1 人 → 该角色
  facing 视线直线（`kind='single`）；无共同在画角色 / 跨 location 段 / 跨
  `startScene` / 无代码镜 → 豁免。
- **在画口径**：建轴只认「声明且真实在画」的角色——`characters_present` /
  `character_desc` 常把机位身后的角色也列进去（真机分镜6 `character_desc` 写了
  李卫国，但他站在机位背后），拿声明名单直接建轴会凭空造出轴线并误报。
- **越轴判据**：两镜相机相对各自轴线的带符号侧相反，且两侧离轴距离都
  > `MIN_SIDE_DIST_M`（骑轴豁免）。
- **不按视线夹角判**：正反打两镜视线方向天然接近 180°，但相机始终在轴线同侧，
  是合法机位；按视线判会把正反打全部误伤。
- **轴线旋转豁免**：两镜之间轴线方向自身旋转超限（角色站位重组或本人大幅转身，
  真机分镜3→4：赵志高 facing 247°→40°，机位环位 +45.5°→+55.0° 均在脸前）属新
  机位关系，不判。

阈值常量在 `config/three_scene_constants.py` 的 `ThreeSceneAxisConstants`（配置
常量集中管理，企业实现只读取这些常量）。

### 27.3 修复（商业实现）

> **商业实现细节不在本文**：越轴的机位镜像修复、30° 规则推开与候选机位三重校验。已迁入企业包文档
> `docs/storyboard/spatial_axis_repair.md`。

### 27.4 挂点与界面（社区侧）

- **3D 预览读侧**（`api/storyboard._repair_preview_framing_chain`）：只诊断不改
  机位（落库 `setCamera` 是机位唯一真源），诊断码 `axis_crossing` 进预览诊断面板。
  商业修复段（碰撞站位改写/景别诊断，门面 `_delegate`）在能力不可用（社区版/
  许可证失效）时整段跳过；越轴诊断是公共判定层（`three_axis.detect_axis_crossings`），
  无商业能力也照常执行（2026-12-09 修复：此前第一段商业调用抛异常会把社区版
  越轴诊断一起带走）。
- **拆分发布终检**（`script_split_engine._repair_axis_crossing`）：唯一写回挂点，
  必须在 `_repair_three_scene_framing`（碰撞/取景/orbit）**之后**——那些守卫都会
  移动机位，越轴只能在最终机位上收敛。诊断挂 `shot['location_diagnostics']` 随
  `build_storyboard_scenes` 落库。
- **界面**：3D 预览叠加**上一镜机位幽灵视锥**（紫色虚线视锥 + 半透明机位块 +
  「上一镜机位」标签，`makePrevCameraGizmo`；纯函数 `prevShotCamera` /
  `parseSetCamera` 在 `spatial_camera_edit.js`）——越轴只有同时看到相邻两镜机位才
  一眼可辨；头部角标遇 `axis_crossing` 直接显示「越轴 · …」，诊断面板条目短标签
  「越轴 / 已修 / 跳切」。

### 27.5 测试与真机验证

- `tests/services/test_storyboard_spatial_axis.py`（12 例，社区）：轴线选取、真实
  分镜4/5 越轴检出、正反打不误伤、骑轴/轴线旋转/主体不同豁免、序列级只诊断、
  无代码镜与 `startScene` 断链。
- 修复策略用例随商业实现迁入 `enterprise/tests/services/`。
- 真机复核（world311 第1集，8 镜）：仅分镜4→5 判越轴（3.11m / 3.20m，方位角
  183°）；其余 6 个相邻镜对全部合法（含方位角差 143.8° 的分镜3→4）。

### 27.6 已知边界

- 存量已发布故事板不会自动收敛（本次按用户决策不做历史数据修复）；预览读侧会
  报 `axis_crossing`，由用户在 3D 编辑器里调整，或重拆时由发布终检修复。
- 轴线锚点取两人连线中点（单人取角色站位），30° 规则以它为圆心度量；两镜焦点
  相差很大时「30°」是相对锚点的角度，不是相对各自 target 的角度。
- 单人轴线用 facing 视线直线：角色本人转身超过阈值即豁免，此时不做判定。

> **修复策略（商业实现）不在本文**：机位镜像、30° 规则推开、三重校验（仍在画 /
> 不新增拍后脑 / 不穿墙不出界视线被挡）、越轴提示词条款的完整口径，见企业包文档
> `docs/storyboard/spatial_axis_repair.md`。

## 28. 链上在画角色照抄成人偶：生图补外观依据（2026-12-10，故事板144 分镜19/25）

### 28.1 事故现象与根因

真机 2026-12-10 zjt-dev 故事板144（福尔摩斯·血字的研究）分镜19：成图画面左侧出现一个
白色人形机器人（成图 3D 一致性审查同时判 fail：「将镜头正前方的军帽替换为3D空间
不存在的科幻机器人」）。分镜25 同形态复现（审查写「银色盔甲」）。

三处各自合理的口径叠加成了缺口：

1. **链上滞留角色**：男仆在分镜10 `makeActor('男仆', 1.04, -1.16)` 建在门口，此后再没
   被移动，也没再被任何描述提到；同一门厅段一直延续到分镜30，他始终在链上。分镜19
   的机位 `setCamera(0.76, 1.45, -1.43, 0.63, 1.5, -0.54, 38)` 离他 0.39 米。
2. **构图指令如实投影**（§13.2：3D 空间是唯一标准，不按描述过滤实体）：机位看得见的
   链上角色全部写进指令，画缘角色还带「可见身体局部必须保留，不得省略」，外加
   「绿色人偶=男仆（画面左侧）」的身份行。
3. **角色参考图只按提示词 `【【名】】` 收集**：本镜描述只标了夏朋捷太太，参考图只有
   她一张；男仆又是拆分自动登记的群演（角色库 `reference_image` 为空，只有一句
   `appearance`）。

于是生图模型被要求「必须画出男仆的局部身体、去掉人偶颜色、外观以角色参考图为准」，
却没有任何外观依据，只能把 3D 截图里挤在画缘的绿色人偶去色照抄成白色机器人。

既有守卫都不覆盖这一类：取景守卫把 0.35–0.8 米内的角色当作合法的「越肩前景」放行
（`three_framing_repair` 的 `FRAMING_OTS_*`，不校验这个肩膀是谁、有没有外观依据）；
成图一致性审查只记录结论、不触发重画。同一门厅段里，男仆「3D 可见但描述没提到」的
镜头共 14 个（分镜11–29），并非个例。

### 28.2 止血：生图时给在画链上角色补外观依据

**触发条件**（`scene_context` → `three_chain_frame_actors`，名单计算在
`storyboard_reference_prompt_service.chain_frame_actors_to_supplement`）：构图指令判
在画（站位条目未以「角色名 + 位于画面外 / 位于相机后方」开头；按「、」「；」「】」
切出的条目整词比对，角色名里的「.」「・」或空格不会把名字截断）、画面描述与视频
提示词都没提到（归一化比较，「约瑟夫·斯坦杰逊」与「约瑟夫.斯坦杰逊」算同一个）、
也没带角色参考图的链上角色。描述已经点名的镜头行为完全不变（分镜10 改动前后
逐字一致）。

**补什么**（`generate_image._chain_actor_supplement_block`，只进图片链路）：

| 角色库情况 | 处理 |
|---|---|
| 有本站 `/upload/` 参考图，且本镜本来就送参考图 | 参考图插到既有角色项之后，图例与外观锚点自动带出 |
| 没有可用参考图 | 角色库 `appearance` 写进提示词（压成一行，超 80 字截断） |
| 角色库查不到 | 只列名字 |

并追加一段固定提示词（段头「【画内角色补充】」）：说明这些角色按 3D 站位在画面内、
必须画成真人、外观设定只取体貌与穿着，以及禁则「不得把 3D 构图参考图里的人偶、素色
体块原样画进成图，也不得画成人偶、机器人或没有五官的塑料人形」。

**边界与防回归**：

- 只补图片链路，共享的 `scene_context.reference_image_items` 不变（与 3D 机位截图同
  口径，视频 multi_reference 不收）。
- 本镜原本没有参考图时不补图，只补文本——不把文生图翻成图生图（换模型与计费口径）。
- 只收本站 `/upload/` 图片：生图提交口会整单拒绝非本站链接，补充不能让原本能出的图失败。
- 与既有参考图同 URL / 同名的跳过，图例编号与送出的图片队列保持一一对应。
- 名单按距机位由近到远封顶 4 个（贴机位的画缘人偶最容易被照抄）。
- 任何一步失败都不阻断生图（fail-open）；名单计算失败不会连带丢掉构图指令。
- 提示词回灌（UI 直填 / 宫格回退）时，旧补充段按段头整段剔除再重拼，只留最新一份。
- 回滚开关 `StoryboardFeatureFlags.THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED`
  （False = 回到只按 `【【名】】` 带角色参考图的旧行为）。

### 28.3 测试与验证

- `tests/services/test_three_chain_actor_supplement.py`（31 例）：纯函数（名单筛选 /
  参考图项 / 插入位与去重 / 提示词段 / 幂等回灌 / 外链拒收）+ 挂点（真机分镜19 落库
  代码出名单、`generate_image` 补图补文本、外观锚点联动、不翻生图模式、开关回滚、
  失败不阻断、名单失败不丢构图指令）。社区检出无商业包时挂点用例跳过、纯函数用例照常跑。
- 只读真机复核（假提交器拦截，未发起生图）：分镜19 参考图 3→4 张（补斯坦杰逊定妆图），
  提示词新增补充段与两人外观锚点；分镜25 参考图 3→5 张；分镜18 只补男仆外观文本；
  分镜10 逐字不变。
- **未做真机出图 A/B**（要花算力）：提示词对 GPT Image 2 的实际效果，待上线后重出
  分镜19 验证。

### 28.4 已知边界与后续

- 存量成图不会自动修复，需重新生图；服务重启后新代码才生效。
- 成图一致性审查的 `actor_refs` 仍取共享上下文的角色项，不含这里补的参考图（审查对
  这类角色仍按名字与人数判断身份）。
- 这是止血不是治本：链上滞留角色仍在原地。治本要解决「本镜没提到的链上角色落在机位
  近身带时让位」（拆分写侧要求 `moveActor`，或确定性后处理），会动到 2026-11-15
  「不按描述过滤实体」的决策，需单独评估。
