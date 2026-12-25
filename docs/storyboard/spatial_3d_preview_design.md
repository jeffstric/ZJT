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

- `SPLIT_THREE_SCENE_CODE_REQUIREMENTS`（2026-12-22 起）：效果模式分段 prompt 硬约束块
  （规则 + 正例），v2/v3 链路共用，随 `segment_context_block` 注入。它由
  `THREE_SCENE_CODE_REQUIREMENTS`（3D 生成任务真源）派生：标题不再自称「3D 生成任务
  产物约定」、去掉对 `spatial_prompt` 的引用（默认配置下拆分根本不要求该字段）。
- 上一镜 `three_scene_code`（来自 spatial handoff）与「场景权威 3D 布景世界」小节
  （重拆场景才有）都注入 three.js 代码条款块内，顺序为 条款 → 上一镜代码 → 世界
  小节 → 道具锁；要求继承段首镜基于上一镜增量调整、不写 `startScene`。v2/v3 共用
  这一处（2026-11-24 去重：此前 `_build_incremental_spatial_prompt` 末尾还有一份
  重复的世界小节与上一镜代码；该函数现在只声明二维空间意图）。
- v2 链路：handoff JSON 序列化文本中自然携带上游末镜代码。
- 效果模式且开 3D 时，JSON 输出示例的两个示例镜头各补一行 `three_scene_code`
  （`split_prompts._inject_three_code_example`，首镜 startScene、后续镜增量，都以
  setCamera 收尾）；非 3D 调用不做替换，示例逐字节不变。system prompt（script-parser
  SKILL.md）本身不提该字段，示例是模型判断「必须输出哪些字段」的依据之一。
  2026-12-11 空间提示词改造曾随拆分侧 3D 契约一起移除该注入，2026-12-22 恢复：示例里
  没有该字段时，模型照「必须严格按照」的示例输出就会整段/整镜省略（线上 2026-12-17~19
  共 8 起缺码现场，8/8 的 `json_example_mentions_three_code` 为 false）。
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
  2026-12-22 起判定同源：是否要求该字段只由 `services/storyboard_spatial/three_code_gate.py`
  的 `three_code_gate()` 三态决定（条款/示例注入、场景参考图、缺码诊断、代码链审计、
  角色补写、道具 id 锁定、空间回看共用），且开关在 `_build_segment_context` 判定一次后
  固化到 `segment_plan_json.director_stage_enabled`，合并/发布阶段不再重判 `request_config`
  （见 [拆分质检](storyboard_script_split_qc.md)「判定同源」）。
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
`qc_max_rounds` 被强制为 1，普通 error **首次失败即被强制采用、不重拆**
（2026-11-24 故事板 18 分镜 6/7/8 的 3 条 `three_code_missing` 即走此路径）。
**2026-12-22 起**：本节这组代码链 error 在判定为 `requested` 时保底给 1 轮带
`qc_feedback` 的重拆修正（轮数上界抬到 2），修正后仍不合规才强制采用。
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

### 5.1 角色配色（后端唯一颜色表 `services/storyboard_spatial/actor_palette.py`）

3D 机位截图会作为构图参考图喂给生图模型（§13），人偶颜色要求**同镜尽量不撞色、
感知色差尽量达标** + **同一角色跨镜同色**。**2026-12-23 起颜色分配的唯一计算方是
后端纯 Python 模块 `actor_palette.py`**，不再由前端各浏览器标签页各自分配、也不再由
后端读截图回写的颜色表（旧 `three_shot_actor_colors` 与前端 `assignActorColors` 已退役）。

- **色板**：12 色 `SpatialPromptConstants.THREE_SHOT_ACTOR_PALETTE`（顺序即分配优先级）：
  蓝 `#2563eb`、橙 `#f97316`、绿 `#4d7c0f`、粉 `#f9a8d4`、青 `#2dd4bf`、紫 `#c026d3`、
  黄 `#fbbf24`、天蓝 `#38bdf8`、红 `#e11d48`、青柠 `#a3e635`、灰 `#737373`、银白 `#f8fafc`。
  色值层面全板两两 CIEDE2000 ≥25，前五色两两 ≥35.4（跨端源码对拍测试防漂移）。
- **同镜色差门槛**：`SpatialPromptConstants.ACTOR_SHOT_MIN_COLOR_DISTANCE = 35`。
  色板最多 5 色两两 ≥35：常规 2～5 人组合优先取不重复且 ΔE00 ≥35 的颜色；受跨镜约束或
  人数容量限制无完全达标候选时，先避免重复色号，再最大化最小感知距离（跨镜全局约束
  在枢纽角色身上仍可能产生低色差或重复，由后端输出合并告警如实提示）。
- **LAB 立方根的 Python 3.10 兼容（2026-12-25 修复）**：`_color_lab` 的 `f(t)` 曾用
  `math.cbrt`（Python 3.11+ 才有），项目锁定 3.10（`pyproject` `requires-python == 3.10.*`、
  CI `python:3.10-slim`）下抛 `AttributeError`，配色计算整体失败——`/spatial-previews`
  下发、`scene_context` 颜色行与截图链路（`three_shot_ref_image` /
  `three_shot_ref_actor_color_hash` 落库）全部异常。现改为 `t ** (1.0 / 3.0)`（该分支
  `t > 0.008856` 恒正），与 `math.cbrt`、前端 `Math.cbrt`
  （`web/js/storyboard/spatial_actor_palette.js`）数值等价（差异 ~1e-16，远小于跨端对拍
  容差 `abs=1e-5`）。新增标准库 API 前须先确认 3.10 可用。
- **角色扫描**：后端 `color_scan_previews_from_scenes` 基于 DB 场景行（与
  `StoryboardSceneModel.list_by_storyboard` 同序）按语句扫描掩码注释/字符串后的
  `startScene`（语句位置清场）、`makeActor` / `moveActor`（含隐式创建、首参带空格也认），
  链起点与段边界对齐 `replayToIndex`（含 `world_code` 种子、legacy `is_sequence_start`、
  非代码镜切段与存量 `entities` 角色）。不做 JS `if` 求值——宁多收不漏收，多收只会
  让配色约束更保守，不会像前端干跑 Proxy 那样因 `if (!actors.X)` 漏扫导致同镜同色。
  同名角色跨镜头、跨空间序列同色。
- **统一下发与消费**：`GET /api/storyboard/{id}/spatial-previews` 响应新增顶层
  `actor_colors`（`{角色名: {index, hex, colorName}}`）、`actor_colors_hash`（颜色表内容
  sha1 前 16 位）、`actor_color_warnings`。前端 `fetchSpatialPreviews` 把
  `actor_colors` 转成 `Map`（挂在返回 `previews` 数组的不可枚举属性 `actorColors` /
  `actorColorsHash` 上并缓存），预览弹窗、`spatial_snapshot.js`、`three_topview_capture.js`、
  `three_shot_capture.js` 重放时显式传给 `replayToIndex(..., actorColors)` 按表染色；
  跨 `await` 持有数组时用的是该数组携带的同一张表，不串别的故事板全局色表。
- **前端只染色、不分配**：前端已删除 `assignActorColors` / `scanActorNames` 与干跑扫描器。
  `makeActor` 优先取 `actorColors.get(name)`，**忽略 `options.color`**；仅对后端表未覆盖的
  运行时动态名字（如拼字符串循环生成名）调用 `pickFallbackColor(usedHexes)` 兜底
  （排除同名待替换旧实例；耗尽时复用同镜使用次数最少的颜色并写 `replayWarnings`）。
  存量 JSON `entityColor` 同理。
- **后端提示词同源**：后端生图（`scene_context`）与审查（`build_review_inputs`）用同一份
  DB `scenes` 调 `compute_storyboard_actor_palette` 得到与前端逐字节相同的 `hash` 和
  `prompt_colors`（`{角色名: "蓝色"}` 等），传给 `build_directive_for_scene` 的
  `actor_color_names` 生成「站位身份标识」。**颜色身份只来自这张后端表**，不再回读
  `three_shot_actor_colors`（前端截图写回时也把它写成 `null` 清理历史键）。
- **截图与颜色表同代绑定（新鲜度门）**：前端截图重放使用同一次 `fetchSpatialPreviews`
  的 `actorColors`，写回 `three_shot_ref_image`、`three_shot_ref_code_hash`（本镜落库
  代码原文的 djb2，且与写回的 `three_scene_code` 强制同串）、`three_shot_ref_capture_ver`
  （`CAPTURE_VER = 5`，缺房间超时时写 `null` 覆盖 DB 旧 ver，不用 `delete`）、
  `three_shot_ref_actor_color_hash`。后端 `is_three_shot_ref_usable`（生图
  `_three_shot_ref_item` 与审查 `build_review_inputs` 共用）强制校验：
  图 URL 与代码存在、`capture_ver == THREE_SHOT_CAPTURE_VER`（5）、`code_hash` 匹配、
  `three_shot_ref_actor_color_hash` 等于后端当前算出的颜色表 `hash`、`visibility.camera`
  （若有）匹配当前机位。任一不符：**既不传该截图也不写颜色身份行**，只保留文字站位
  指令，等前端下一次 ensure 重拍（颜色表变化但本镜代码没变时，也会因 `actor_color_hash`
  不一致自动重拍截图）。若后端配色表计算异常，fail-open 为不带截图/不带颜色行的文字生图。
- **纯 CLI / 无浏览器边界**：`three_shot` 截图目前仍由前端离屏 WebGL 产生；纯 API/CLI
  从没生成过截图时，`_three_shot_ref_item` 为 None，生图走场景图/角色图 + 文字站位指令，
  审查走 `has_three_ref=false` 降级，**不会写颜色身份行**。DB 里旧 `capture_ver` 截图在
  后端也会被新鲜度门拒用（不再依赖前端先 ensure）。纯 CLI 的服务端 3D 参考图生成留后续
  专项 issue 解决，本期不引入 PIL 示意图或后端 headless Chrome。
- **审查提示词自洽**：`shot_conformity` 的 `SYSTEM_PROMPT` 明确「有『站位身份标识』则
  颜色对应以它为准；没有该行则禁止按人偶颜色猜角色姓名」；若 `three_ref` 图片读取失败
  未装入审查，剔除 facts 里的「站位身份标识」段，避免与「无 3D 截图」说明冲突。
- **鸟瞰同色同步**：带彩色人偶的本镜鸟瞰 `TOPVIEW_VER` 升到 3，写超时帧也写
  `capture_ver: null`（覆盖 DB 旧值）；后端 `build_shot_top_view_item` 同步校验
  `capture_ver == SpatialPromptConstants.TOPVIEW_VER`，避免旧色人偶鸟瞰与新截图同传。
- **GLB 人偶材质色**：`spatial_mannequin_glb.js` 的 `mat.color = new THREE.Color(color)`
  不做额外 `convertSRGBToLinear()`，喂给材质的 hex 与后端 `actor_colors` 完全一致。
  注意渲染器仍是 r128 默认 Linear 输出且保留 GLB 贴图相乘，屏幕像素观感会比输入 hex
  偏暗/饱和度略压；本期不改渲染管线，材质染色参数与颜色表一致是本期保证的边界。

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
- `tests/services/test_actor_palette.py`：后端唯一配色模块与链路透传——12 色板
  CIEDE2000（前五色 ≥35.4）、五人镜不重复、条件守卫 `if (!actors.X)` 不漏扫、
  注释/字符串掩码与语句级 `startScene` 清场、`moveActor` 隐式创建、location/无代码
  段边界、world 种子与 legacy 隔离、存量 JSON 角色取名、颜色表 hash 确定性与
  随配色变化而变、world resolver 缓存/GLB 优先/异常 fail-open、`/spatial-previews`
  下发契约、`scene_context` 用后端 `prompt_colors` 且截图配色 hash 过期时图与颜色行
  都不传。另 `test_scene_context` 相关门控在 `test_shot_conformity_review.py` 覆盖。
- `web/tests/spatial_actor_palette.test.js` + `web/tests/spatial_missing_code.test.js`：
  前端色板常量、`pickFallbackColor` 兜底（空闲色/最远色/耗尽复用最少使用色及告警）、
  `fetchSpatialPreviews` 消费后端 `actor_colors`/`actor_colors_hash` 并以不可枚举属性
  挂到数组、前端不再调 `assignActorColors` 的接线断言。
- `web/tests/spatial_mannequin_glb.test.js`：断言 GLB 材质色不做额外
  sRGB→linear 转换。
- `web/tests/three_shot_capture.test.js` + `tests/services/test_storyboard_reference_prompt_service.py`：
  截图写回 `three_shot_ref_actor_color_hash` 且旧 `three_shot_actor_colors` 写 `null`；
  超时帧 `capture_ver` 写 `null`；`three_scene_code` 与 `code_hash` 同串写库；
  `is_three_shot_ref_usable` 拒绝过期 `capture_ver`/代码 hash/配色 hash/机位；
  `build_shot_top_view_item` 校验 `TOPVIEW_VER`；Python 测试直接读取 JS 色板与
  `CAPTURE_VER`/`TOPVIEW_VER` 做跨端防漂移；`judge_review` 在无身份行/无截图时
  提示词与 facts 不自相矛盾。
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
  `three_scene_code`（校验报 `three_code_missing`、用尽 1 轮保底修正后仍缺，
  最终被强制采用发布，见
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
  **2026-12-18 起以 3D 场景世界元数据为准**：北=-Z、东=+X、南=+Z、西=-X；
  方位角 0~360°（0=北、90=东、180=南、270=西）。
  角色 facing（three.js rotation.y）：0=+Z 即朝**南**、90=东、180=北、270=西，
  facing → 罗盘方位词用 `facing_compass_name`（180−f），不再与方位角同数。
  约定文本 `COMPASS_PROMPT_NOTE` 由两个 chat service 共用注入 SYSTEM_PROMPT，
  改口径只改一处。
  - **历史（2026-12-10 ~ 2026-12-17）**：北=+Z、东=+X、南=-Z、西=-X，与 facing
    完全同口径（facing 角度本身就是罗盘方位角）。翻转依据：网页版编辑器 GLB
    墙节点名的实测几何方位（墙_北在 -Z 侧、墙_东在 +X 侧，§30）。翻转只影响
    对话里的「东西南北」换算（机位偏转角取的是相对基准锚点的 yaw 差，不受影响）。
  - **场景朝向元数据优先**：场景自带朝向（前端从 GLB 墙名解析的北 / 东世界
    单位向量，`normalize_world_compass`）时以它为准，默认轴向只是缺省回退。
  - **机位 yaw 同口径（2026-12-19，§30.7.30）**：对面图 / 锚点链路的
    `camera_yaw_deg`、`three_code._yaw_deg` 与库内 `location.reference_yaw`
    一律改用 `compass.azimuth_deg`（此前为 atan2(dx, dz)：0=+Z、逆时针），
    全链路只剩这一套角度口径；存量 reference_yaw 由 alembic
    `no_191_20261219_ref_yaw_compass` 换算（新值 = (180° − 旧值) mod 360，
    方向不变）。
  - **取图不带 user_id**（2026-12-19）：拆分上提处调 `solve_photo_camera_sync`
    不再透传场景归属用户的 `user_id`——场景照片在共享目录
    `/upload/location/pic`，VL 链取图带 `user_id` 只放行该用户的
    `upload/workflow/<uid>/`，相对路径照片会报「非法的图片路径」而静默回退
    首镜机位（GLB 锚点通道同款事故，见 §30.7.31）。
  - **遗留**：`photo_camera_solver.py` 的 VL 提示词仍按旧口径标注（+Z=远端=北），
    只影响该次 VL 调用内部的文字标注，不影响坐标，待统一。
- **上下/斜向**：罗盘只管水平分量；俯仰角（仰+/俯−）+ 水平距离 + eye 高度
  三件套与方位角一起覆盖任意方向（「机位在焦点东南 40° 方向、仰 10°、
  距离 4m、eye 高 2m」唯一确定机位，斜上/斜下/东北高机位无死角）。
- **prompt 注入方位快照**（换算在本端确定性完成，LLM 不用开三角函数）：
  `build_*_messages()` 里机位行附 `（在注视点东南40°方向、仰7°、距离4m、
  eye高1.5m）`（`describe_camera`，兼容 eye/target 的 [x,y,z] 与 {x,y,z} 两
  形态），角色朝向写 `朝向90°(东)`（`facing_compass_name`）。
- **reason 升级**：两个 SYSTEM_PROMPT 要求 reason 用「方位角+俯仰+距离+高度」
  详细方位话术、人物朝向写罗盘方位，前端聊天气泡直接展示；JSON 补丁结构
  （moves/camera 坐标）**零改动**。
- **视口空间方位球**：3D 预览视口右上角常驻三维方位球（`spatial3d-compass`，
  `spatial_3d_preview.js _renderCompass`，类 Blender 导航球）——独立小场景
  只画方位轴（不放空间本体），叠加相机姿态每帧与主视图同步，拖拽/滚轮/
  对话改机位时实时跟转；北（红，默认 -Z）/东（绿，+X）/南/西（灰）/上（蓝，+Y）
  五根 3D 轴，俯仰直观可见，透明叠加在主画布上。把对话调整用的方位约定
  可视化到编辑现场。
  **2026-12-16**：实现抽成可复用模块 `web/js/storyboard/three_compass_overlay.js`
  （`createCompassOverlay`，THREE 与渲染器由宿主注入），补了
  「画完还原视口 / 裁剪 / 清除色」与关闭时 `dispose()`，单测见
  `web/tests/three_compass_overlay.test.js`。
  **2026-12-18（§30 合入）**：模块支持场景朝向元数据——`createCompassOverlay`
  的 `basis`（北 / 东的世界 XZ 单位向量）与 `setBasis()`（轴向变了才重建场景）。
  本预览在 GLB 环境加载完成后按墙名解析场景朝向（`_collectWorldCompass` →
  `_worldCompassBasis` → `_syncCompassBasis`）重建方位轴，并随对话请求上传
  `world_compass` 供服务端做方位换算；无 GLB / 墙不足回退默认轴向（北=-Z）。
  场景 3D 编辑器已整体换成 iframe 宿主的网页版编辑器（`editor.html`，右上角
  自带方位指示器），不再在页内挂罗盘（原「场景 3D 编辑器共用」的接入随之移除）。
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
  `prompt_json.three_shot_actor_visibility = {camera, aspect, actors}`（无可见性时写 `null`
  覆盖 DB 旧值）——不再用固定人宽猜「中心出画但身体可能入画」；重放染色用本次
  `fetchSpatialPreviews` 下发的后端 `actor_colors`，并把同一张表的 `actor_colors_hash`
  写入 `prompt_json.three_shot_ref_actor_color_hash`（旧 `three_shot_actor_colors` 写 `null`
  清理，后端不再读取它）。`three_shot_ref_capture_ver` 正常写 `CAPTURE_VER`（5），缺房间
  超时写 `null` 覆盖 DB 旧值；
- ensure 时机：批量生成（`submitMissingFirstFrameBatch`，仅补缺失）+ 单镜直填生图
  （`sendDirectImage`）+ 3D 预览之外的任何生图入口都会自动补齐（**纯后端 CLI/批任务**
  不跑前端 ensure；后端只消费已通过新鲜度门的现存截图，无新鲜截图则纯文字降级，
  纯 CLI 服务端截图生成留后续 issue）；
- 服务端 `generate_image` 把该截图插到**图片链路参考图首位**+图例「图1是3D空间构图：
  本镜机位视角」。**注入在图片链路而非共享的 scene_context**——防止 3D 人偶截图
  混进视频 multi_reference 参考图。插入前 `_three_shot_ref_item` 与 `scene_context`
  颜色行共用后端 `is_three_shot_ref_usable` 新鲜度门，截图与颜色行始终同进同退。
- 文字构图指令（`three_composition.py`）只写测量：到焦点的米数、高低、
  人和道具的画面左右。不写「右前 / 右后」（旧词表把脸前方误写成右后方），
  不按距离写成特写或中景，不按距离写成在手中或在身旁，
  也不要求离焦点最近的人物当构图中心。画面描述里的三分线不能把左右改到另一侧。
  角色可见性优先消费 `three_shot_actor_visibility`（机位与画幅新鲜校验通过才用）；
  缺失或过期时只按角色中心点投影，不再复用取景守卫的 `FRAMING_ACTOR_HALF_WIDTH`
  猜人体轮廓——该常量仍只服务取景修复。【站位身份标识】只消费后端唯一颜色表的
  `prompt_colors`，且仅在截图通过统一新鲜度门（`capture_ver`、`code_hash`、
  `three_shot_ref_actor_color_hash` 与当前表一致、机位一致）时输出；否则省略身份行
  且不附过期截图，绝不回退 5 色循环或旧表颜色。图1的图例要求成图左右跟这张 3D 截图，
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

**范围**：只做标识。不改变放行规则（缺代码的段在保底修正轮用尽后仍被强制采用）、预览渲染（仍走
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

### 22.4 拆分提示词侧退役（2026-12-22，develop_f1396c）

§22.1 的字段契约与拆分提示词互相矛盾：商业 3D 条款第 10 条称「系统不再读取任何环位角
结构化字段」，而 `llm/script_parser.py` 用户提示词第 6 节仍要求 `relative_to_character`
存在时必须写数值 `orbit_degrees`，代码侧 `apply_orbit_sequence()` 也仍在读并重写
`setCamera` 的 eye——模型既要写 `orbit_degrees` 又要写 `setCamera`，两者不一致时后者
被覆盖。本次把这一组字段连同其它零消费字段从拆分提示词（SKILL 正文 + 用户提示词模板
+ JSON 示例）中一并退役：

| 字段 | 退役依据 | 读侧现状 |
|---|---|---|
| `camera_anchor.relative_to_character`（含 `orbit_degrees` / `distance_m` / `eye_height_m`） | 与 `setCamera` 争同一机位语义；环位由 3D 派生（§D3） | 求解器缺字段返回 None，`apply_orbit_sequence()` 跳过重算（fail-open） |
| `camera_anchor.view_direction` | 仅在 `api/storyboard.py` 的 `anchor_keys` 里被拷贝，无逻辑读取 | 同左，缺则不拷 |
| `spatial_layout.schema_version` | 仅透传（落库 `or 1` 兜底），无按值分支 | 效果模式由物化器自行写入 |
| `focus_character_ids` | 全仓无生产消费点（仅 ID 重写时顺带改写） | 镜头焦点改由单句 `dialogue` + `slots[].framing_role=primary_subject` 表达 |
| `presentation` / `presentation_reason` | 落库走 `resolve_scene_video_type` 规则重算，模型输出从未被读取 | 见 `docs/script/script_parser_incremental_split_design.md` |

**读侧代码全部保留**（求解器、`validate_camera_orbit_structure()` 硬门禁、ID 重写），
用于兼容历史数据与 3D 回看回写的补丁；缺字段一律按「无 orbit 意图」处理。硬门禁只对
「写了部分意图」的 `relative_to_character`（有 `name` 但缺/错 `orbit_degrees`）报错，
因此用户若仍沿用自定义的旧版 script-parser 技能，理论上仍可能触发——实测（deepseek-v4-flash，
旧技能正文 + 新示例，普通/效果模式各 1 次）模型以「必须严格按照」的 JSON 示例为准，
退役字段 0 输出、门禁通过。

同等输入下提示词体积实测（字符，同一剧本 world 15 / script 40）：输入侧系统提示词
13,623 → 12,735，用户提示词普通模式 22,556 → 21,462、效果模式 37,771 → 36,677（最小段
上下文）；输出侧改动前代码这 9 个字段每次拆分约占 4.0k 字符（12 镜 × 约 335 字符，
约为响应长度的 6~7%），改动后为 0。真实任务（普通 12 镜 / 效果 12 镜）发布落库后：
模型输出的退役字段 0 处、`video_type` 与 `presentation_reason` 均为规则值域、效果模式
`three_scene_code` 12/12 且机位环位全部在主体正脸 ±14° 内。验证脚本与原始输出留在
本机 `temp/f1396c_*`（不入仓）。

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
  （`refresh: true`）。例外是**渲染契约版本**门（`three_shot_ref_capture_ver`，
  §30.7.29）：渲染链路修复时上调版本，旧截图即使代码 hash 一致也会在批量
  路径重拍一次自愈。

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

## 29. 现成 3D 环境（GLB）（环境层替换 + 场景绑定，2026-12-16）

`makeStage` 体块只有示意感；本期把 Blender 项目建模的真实房间 GLB 接入
同一重放沙箱，替换场景序列首镜的环境（人偶/机位/增量重放逻辑不变），
并支持后端按场景绑定现成环境（`location.glb_url`），拆分与补全 prompt
由后端驱动注入，避免 LLM 幻觉环境名。

### 29.1 前端环境层（沙箱 `loadEnv`）

- **沙箱 helper `loadEnv(nameOrUrl, {x, y, z, rotationY, scale})`**：
  `spatial_env_glb.js` 提供注册表（`ENV_GLB_REGISTRY`：场景中文名 →
  `/assets/scenes/*.glb`）、http(s)/根相对 URL 直通、URL 级模板缓存
  （同一 GLB 只 fetch+解析一次，每镜拿到共享 geometry/material 的 clone）、
  GLTFLoader 懒注入（与人偶模块同一 vendor 脚本，r128 经典 script）。
- **异步契约**：`loadEnv` 同步把任务挂入 `ctx.envPending`；`show()` 检测到
  挂起任务显示 loading，`Promise.allSettled` 后重定取景（`_frameWorld`，
  从原 show 内联块提取）并刷新诊断（`_awaitEnvGroups`，切镜/关闭带 stale
  守卫）。环境在 `startScene` 时加载一次、序列内后续镜天然复用——与
  「增量镜禁止重建」契约一致。离屏截图/快照链路渲染前同样要等——见
  §30.7.29（`awaitEnvGroups`，带超时 fail-open）。
- **dispose 契约**：clone 整棵子树打 `userData.isEnvGlb` 标记；
  `disposeChildren`（startScene 重建）与 `_disposeObject`（切镜/关闭）两条
  路径均跳过标记节点的 geometry 与材质（模板共享，销毁即破坏后续镜头缓存；
  人偶材质仍每偶独立回收，语义不变）。
- **失败回退**：未注册名/加载失败记入 `ctx.replayErrors`（侧栏诊断可见），
  不阻塞沙箱其余场景；失败不保留缓存条目，下次调用可重试自愈。
- **资产**：`web/assets/scenes/{xiapengjie_hall, victorian_room,
  baker_221b_bedroom}.glb`（Blender 项目 web_editor 场景导出；Y-up/米制/
  地面 y=0 与沙箱坐标一致，不做归一化）。
- **验证**：`web/tests/spatial_env_glb.test.js`（11 例：注册表解析/URL 直通/
  模板缓存/clone 标记/失败自愈/预览接线源码断言）；`web/env_glb_demo.html`
  独立验证页（注册表下拉 + 迷你轨道控制 + 包围盒/三角面统计，与沙箱
  `loadEnv` 同一契约，经 ZJT 静态服务或任意 http 服务打开）。

### 29.2 后端场景绑定（`location.glb_url`，GLB 优先于体块世界）

- **字段与迁移**：`location` 表新增 `glb_url varchar(500)`（alembic
  `no_185_20261216_add_location_glb_url.py`，幂等加列、downgrade 空实现
  ——避免误删用户绑定）；`LocationModel` create/update/to_dict 同步。
  所有查询 `SELECT *`，迁移前的行缺该键 → normalize fail-open，
  未绑定场景行为与现状逐字节一致。
- **URL 口径**（`services/storyboard_spatial/env_glbs.py`，与前端
  `resolveEnvUrl` 对齐）：站内 `/assets/scenes/xxx.glb` 或
  `http(s)://.../xxx.glb`；path 部分须以 `.glb` 结尾（大小写不敏感，
  query/fragment 保留原样）；协议相对 `//` 拒绝。脏数据只丢该场景的
  GLB 绑定，绝不让拆分、补全、预览中断。
- **GLB 优先（防双重渲染，4 个消费点）**：拆分引擎世界装载器跳过该场景
  （`_load_location_worlds_for_task`）、发布终检装载器跳过
  （`_load_stage_blocks_by_location` / `_load_location_worlds_by_id`）、
  补全路径 `world_code` 置空（`supplement_scene_three_scene`）、预览段图
  `world_code` 置空（`_build_location_segment_map`）。GLB 场景的房间由
  序列首镜代码里的 `loadEnv` 承载；段首带 startScene+loadEnv 的存量形态
  走前端 legacy 全链重放，无需前端改动。存量 composed 镜 + 后绑定的
  GLB：预览按空世界渲染并给 `location_env_glb_without_loadenv` 告警
  （重新生成本镜代码即按 GLB 出首镜布景）。
- **prompt 注入**：拆分侧 `_load_env_glbs_for_task` 收集清单 →
  `split_prompts._build_env_glb_prompt` 注入【现成 3D 环境（GLB）清单】
  （声明 GLB 优先于「场景权威 3D 布景世界」小节与首镜摆布景条款，经
  Provider `build_env_glb_prompt` 走商业白名单）；补全侧
  `_build_user_prompt(env_glb=...)` 两分支（首镜 startScene+loadEnv+
  makeActor+setCamera / 同场景连续只写增量）；静态条款
  `THREE_SCENE_CODE_REQUIREMENTS` 增加 `loadEnv` helper 文档（只在清单
  列出本场景时才允许写）。
- **审计口径**：`loadEnv(` 计入 `SCENE_BUILD_MARKERS`（首镜构建检查把
  GLB 首镜当有效构建）；**不**计入 `WORLD_BUILD_MARKERS`——环境加载
  留在分镜链，decompose 不把 loadEnv 上提到场景世界。
- **写入路径**：MCP `create_location_json` / `update_location_json` 接受
  `glb_url`（`validate_glb_url` 校验，空串=清除绑定）；发布 Phase A
  `build_location_publish_fields` 只在文件仓有合法值时覆盖（草稿所有，
  清除走 DB/API 专用路径）；location-creator SKILL.md 已文档化（通常
  不填，仅系统/用户明确提供时填）。
- **测试**：`tests/services/test_env_glb_binding.py`（18 例：URL 口径
  fail-open / 清单收集与 DB 异常兜底 / prompt 小节与优先级声明 / 审计
  marker / 补全两分支 / 发布所有权 / 预览段图与 GLB 诊断 / legacy 全链
  含 loadEnv / segment_context 透传）。

### 29.3 机位遮挡自检（GLB 房间 mesh 射线检测，2026-12-16）

- **问题**：绑定现成 3D 环境后，房间是真实几何——LLM 机位可能落在
  墙外/墙内/家具里，预览整幅被墙 mesh 挡死，且画面里看不出来（用户
  以为渲染坏了）。
- **方案**：`spatial_3d_preview.js` 导出纯函数
  `checkEnvCameraOcclusion(THREE, cameraInfo, envRoots)`——机位眼点→
  注视点发射线（`Raycaster(eye, dir, 0, dist-0.15)`），命中环境网格
  返回 `[{distance, message}]`。只检测 `ctx.envGroups` 留存的 GLB
  group（loadEnv 成功时一并存入）；`makeStage` 体块是示意表达不参与。
- **口径**：注视点近端 0.15m 缓冲（脚位小误差不算遮挡）；眼点=注视点
  退化射线直接跳过；只报最近一条命中；**不自动改机位**——机位是创作
  决策，前端只暴露矛盾（与 §8 空镜诊断同一姿态）。入参缺失 /
  Raycaster 异常一律 `[]`（fail-open，自检失败不影响预览）。
- **接线（4 个刷新点）**：`_envOcclusionWarnings()` 会话方法统一取告警；
  `diagnosticsHtml` 第 5 参渲染 `env_camera_occluded` 条目（角标标签
  「遮挡」）；`_awaitEnvGroups` 环境 settle 后改走 `_refreshDiagnostics`
  统一重刷（取景+空镜+遮挡+角标）；`_syncBadge` 告警计数纳入遮挡条数。
  机位编辑/切镜同路径重算。
- **测试**：`web/tests/spatial_env_occlusion.test.js`（13 例：fake
  THREE 覆盖射线参数（near/far 缓冲/方向归一）、命中告警文案与距离、
  多命中只报最近、全部 fail-open 分支、接线源码断言）。

### 29.4 导演台 GLB 环境类型（loadEnv 迁移 + 环境类型，2026-12-16）

- **问题**：①之后 GLB 场景的分镜代码带 `loadEnv(...)`，而工作流导演台的
  轻量重放器（`director_stage_from_storyboard.js`）不注入 loadEnv——
  ReferenceError **中断整段代码**，其后的 setCamera 停摆（与 moveActor
  隐式创建同类的真机 bug 模式）；且迁移后环境恒为空。
- **转换桥**：记录器注入 `loadEnv(nameOrUrl, options)`——只记
  `{key, options}`（URL 解析在编辑器侧做），startScene 清环境（序列隔离，
  与预览重放语义一致）；`buildDirectorData` 映射
  `environment{type:'glb', name, yaw(=options.rotationY), options{x,y,z,scale}}`，
  迁移 toast 提示环境已带过去。
- **编辑器环境类型**：`directorData.environment` 双类型——全景（默认，
  无 type 字段，旧数据兼容）与 `type:'glb'`。`setupEnvironment` 分发；
  GLB 分支 dynamic import `spatial_env_glb.js` 复用同一加载契约
  （resolveEnvUrl 注册表/直通、模板缓存、共享 geometry 的 clone——**移除
  只摘节点不 dispose**）；异步完成校验 `_envGlbKey`（加载期间被顶替则
  丢弃）。`hasEnvData` 双口径：全景须有 url，GLB 场景名即可。
- **变换口径**：旋转（yaw）作用环境根节点；场景比例/贴地走人偶路径
  （`applyPuppetTransform` 读 getEnvSceneScale/getEnvGroundY），与全景
  同语义。GLB 面板无地平线/智能对齐（图像贴球专用）/全景刷新；真实
  房间自带地面——默认地面/站位圆台隐藏、网格自动关（与全景同规则）。
- **入口打通**：打开恢复/撤销重建/外部 syncEnvironment/节点壳环境徽标
  四处都认 GLB 环境；序列化 `serializeEnvironment` 按类型分支（GLB 不落
  地平线/智能对齐字段）。
- **测试**：`web/tests/director_stage_glb_env.test.js`（15 例：loadEnv
  不断链/序列隔离/环境映射/buildDirectorData、编辑器与节点壳接线断言、
  i18n 键）；导演台既有 10 个套件无回归。

## 30. GLB 唯一权威彻底替换：网页编辑器 + 双锚点落库 + 对话改建模（2026-12-16）

旧网页简易 Blender（blender_building_projects `web_editor`）退役：场景的
3D 空间表达彻底替换为「`location.glb_url`（GLB）唯一权威 + 编辑器摆点
双锚点」。3D 空间面板改为 iframe 宿主 ZJT 自有的 `/web/editor.html`，
保存一律走 `POST /api/locations/{id}/scene-asset`；
`three_scene_code` / `three_scene_code_initial` 保留列但全链路停读写。
四步迁移①编辑器 iframe + 保存链 ②✨生成 3D 场景 spec→buildSceneFromSpec
③下游消费切换 GLB/锚点 ④回归 + 本文档，均已完成。

### 30.1 权威与数据契约

- **唯一权威**：`location.glb_url`（场景 GLB，§29 环境层同源）+
  `location.anchor_json`（alembic `no_186_20261216_add_location_anchor_json`，
  `{default, opposite}` 同构 `three_code.extract_anchor_cameras` 输出）。
- **双锚点语义**：`default` = 0°「场景照片」机位，`opposite` = 180°
  「桶图」机位——即故事板/画布版工作流下游消费的两张参考图机位
  （`services/storyboard_spatial/location_anchors.py`；编辑器 UI 以
  `ANCHOR_USE` 常量在按钮提示/状态行标明该对应）。
- **统一读取入口** `resolve_location_anchors(location)`：anchor_json 有值
  即权威；空时仅**未绑定 GLB** 的存量场景**迁移期**回退 `three_scene_code`
  世界代码末尾的 setAnchor 行。绑定合法 glb_url 的场景不回退（2026-12-19，
  §30.7.30）：体块世界与 GLB 是两套世界，anchor_json 为空即无锚点。行对象与
  dict（`to_dict` 结果）均可。fail-open 口径与 `extract_anchor_cameras` 一致：
  单侧脏数据只让该侧为 None。
- **锚点生成通道**（`services/storyboard_spatial/glb_anchor_service.py`，
  2026-12-19，§30.7.31）：绑定 GLB 却没有 anchor_json 的场景由系统按世界
  元数据补双锚点——`default` = VL 看场景照片 + `spatial_json` 布局清单
  推导的照片机位（罗盘俯视坐标），`opposite` = 几何推导；生成一次即锁定
  （只在 anchor_json 为空时写入，永不覆盖）。触发点是创建者保存场景
  （「摆完再首次保存」），读取不触发。
- **世界代码列**：`three_scene_code` / `three_scene_code_initial` 保留在
  库但停读写；`GET /spatial` 仍返回二者仅为迁移期兼容，编辑器与下游渲染
  不消费（无世界时为空串，不报错）。

### 30.2 API 面（server.py）

| 端点 | 语义 |
| --- | --- |
| `POST /api/locations/{id}/scene-asset` | 编辑器保存的**唯一落库路径**：glb_file（可选，落盘 `upload/scene/glb/` 写 glb_url）+ anchor_json（可选，校验后写列），至少给一个；仅创建者；世界代码不在此路径读写。保存后仍无锚点时后台补锚点（摆完再首次保存，唯一的自动触发点），响应 `data.anchor_generation`（§30.7.31） |
| `GET /api/locations/{id}/spatial` | 读权威源 glb_url/anchor_json/anchors（resolve 口径）+ 迁移期兼容字段；不触发锚点生成，只回报 `anchor_generation` = ready / pending / skipped 供面板轮询（§30.7.31） |
| `POST /api/locations/{id}/anchors/generate` | 显式补锚点：VL 照片机位 + 几何对面推导，写 anchor_json 并同步朝向基准；已有锚点返回 ready 不重算；仅创建者；同步等待，超时 504；`data.status` = ready / generated / skipped / failed（§30.7.31） |
| `DELETE /api/locations/{id}/spatial` | 回「从未绑定」态：`cleared_world_fields()` 清 glb_url + anchor_json + 退役中的体块世界三件套；仅创建者；幂等（本就无空间 cleared=false） |
| `PUT /api/locations/{id}` | 世界代码保存通道**退役**：非空世界代码 → 400 `world_code_channel_retired`（防写第二权威）；空/纯空白 = 忽略（旧「清空=删除」语义迁到 DELETE /spatial） |
| `POST /api/locations/{id}/spatial/generate` | 体块世界生成通道保留但设防：GLB 绑定场景拒绝（须先 DELETE 解绑），未绑定场景仍可手动生成恢复 |
| `POST /api/locations/{id}/scene-spec` | 场景默认图 → 场景规格 JSON（VLM，只生成不落库），✨生成 3D 场景用 |
| `POST /api/locations/{id}/editor-chat` | 对话改建模入队 `{text, images[], spec, new_scene}` → `{id}`（仅创建者；串行单在途） |
| `GET /api/locations/{id}/editor-chat/{rid}` | 轮询 `{status, reply, spec, shot_ts, images[], ...}`（`images[]` 为附图 URL；附图规划后即删，届时为空，前端不消费，§30.7.23） |
| `POST /api/locations/{id}/editor-chat/{rid}/shot` | 视口截图回传 `{data(dataURL png)}` |

### 30.3 网页编辑器（`web/editor.html`）

- **iframe 宿主 + postMessage 握手**：`zjt-editor-ready`（要鉴权）/
  `zjt-editor-auth`（父页下发 token/userId/已存锚点/照片宽高比，token 不进
  URL 避免落访问日志）/ `zjt-editor-saved`（保存成功父页刷新）/
  `zjt-editor-anchors`（父页推送锚点）。同源约束：须由 ZJT web 静态服务
  直出。只读查看模式隐藏保存/摆锚点。未保存提醒与照片画幅另有四条
  （§30.7.32）：`zjt-editor-dirty`（编辑器上报未保存状态）/
  `zjt-editor-query-dirty` ↔ `zjt-editor-dirty-state`（关闭前查询）/
  `zjt-editor-save-request` ↔ `zjt-editor-save-failed`（关闭前保存）/
  `zjt-editor-photo-aspect`（场景照片宽高比）。
- **能力**：建模（立方体/球/圆柱/圆锥 + 变换）、导入/导出 GLB、截图 PNG、
  双锚点两段式摆点（第一次=机位眼点 raycast+1.6m 眼高，第二次=注视目标，
  fov 45；标记在 `anchorRoot` 不随 GLB 导出）、💾 保存场景（导出 GLB +
  锚点 → scene-asset）。
- **✨生成 3D 场景 / 重新生成**：POST scene-spec 拿规格 → 前端
  `buildSceneFromSpec` 拼装（房间/地面墙色/objects 组合部件轮廓）→ 用户
  微调 → scene-asset 落库；规格不落列。
- **没有 3D 空间时的画布空状态**（§30.7.34）：场景未绑 GLB 且画布为空时，画布中央显示「✨ 生成 3D 空间」大按钮（与左侧面板同一条生成路径）；只读查看不显示。
- **视角方位指示器**：东南西北 + 上下（与建模墙面命名同口径：墙_北=-z、
  墙_南=+z、墙_东=+x、墙_西=-x）；亮球=当前视角朝向，点击 6 方位球移视角。
- **对话改建模**（协议移植自旧 web 编辑器 chat_requests 队列 +
  `chat_worker.py`，适配为站内链路）：对话坞（文字 + 附图 ≤4 + 当前视口
  场景规格）入队 `upload/editor_chat/<rid>/`（message.json 状态机
  pending→processing→done/failed + img_N.*（附图，规划读入内存后即删，
  §30.7.23）/ spec.json / shot.png /
  agent_log.txt / error_log.txt）；规划走站内 VLM（
  `services/storyboard_spatial/editor_chat.py`，`vl_gateway.call_vl` 多图，
  复用 `parse_scene_spec` 清洗校验），产物为 buildSceneFromSpec 同形规格；
  前端轮询 done 后重建场景 + 视口截图回传对话框；`asyncio.create_task`
  后台处理（无独立 worker 进程），串行单在途，陈旧 processing 35 分钟复位。
- **规格序列化** `serializeSceneToSpec()`：当前视口场景 → 规格（逐 mesh
  局部（未旋转）几何包围盒 + 世界中心 + `rotation_y`，跳过地板/墙，≤40 件），
  朝向单独进 `rotation_y`，未提及部件才能原样往返重建；GLB/手工搭建场景
  同样可对话改；空场景序列化不出家具 → spec=null → 后端自动转新建模式
  按描述生成（`new_scene` 参数保留兼容）。
- **最小改动硬校验** `_reconcile_modify()`（2026-12-17 用户实测 bug：只让
  电视机旋转 90°，VLM 把其他家具朝向一并改了、甚至把「90°」脑补成
  「90 年代出租屋」整体换色）：modify 模式解析新规格后对着
  `spec_snapshot` 逐项硬校验——原话未提及的家具按快照逐字回滚（被改回滚、
  被删补回；名字子串/共享字符容忍 VLM 轻微改名），原话提及的接受 VLM 新值
  （含删除），墙/壳类大块头（最大边 ≥2.5m）清理与否交给 VLM；
  room/地墙色仅原话含空间/颜色关键词才接受改动；回滚发生时 summary 追加
  「未提及部件已按原样保留」。提示词同步收紧（只改原话明确指出的部件、
  「90°」是角度不是年代）。
- **落库纪律**：对话产物确认满意后仍走「💾 保存场景」（scene-asset），
  编辑器不另开落库通道。

### 30.4 下游消费切换

- `scene_plate_angle_service`（0° 场景照 / 180° 桶图机位偏角与专属空场景图）、
  `three_composition`（机位朝向与背景段偏转角、双锚点）、
  `spatial_3d_task_service`（基准锚点）统一改读
  `resolve_location_anchors`，不再自行解析世界代码。
- §29 的 GLB 环境层（`loadEnv` 注册表/模板缓存、绑定与 prompt 注入、
  机位遮挡自检、导演台 glb 环境类型）是本期的环境层底座：GLB 场景的房间
  几何即沙箱/导演台渲染源。

### 30.5 回归与验证（2026-12-16）

- 后端 11 文件 **225 passed**：editor-chat API 11 例 + service 10 例、
  `test_location_anchors`（resolve 优先级/fail-open）、
  `test_location_spatial_delete`（cleared_world_fields 覆盖五字段 +
  retired 400）、`test_env_glb_binding` 18 例、`test_scene_spec_generate`、
  `test_spatial_3d_task_service`、spatial generate/adjust、
  `test_scene_plate_angle_cache`、`test_storyboard_spatial_location_world`。
- 前端 `web/tests/location_world_editor.test.js` 18 passed；editor.html
  全部内联脚本 `node --check` 通过。
- 安全约束沿用：owner 校验全端点同口径（缺 X-User-Id 400 / 非创建者 403 /
  跨 location rid 404）；截图/附图 dataURL 大小上限校验。

### 30.6 迁移计划与遗留

1. **移除世界代码锚点回退**：存量场景在编辑器重新摆点、anchor_json 全量
   落库后（回退分支不再命中），删除 `resolve_location_anchors` 里
   `extract_anchor_cameras(three_scene_code)` 回退分支及对应测试用例。
   **2026-12-19 起该回退只对未绑定 GLB 的存量场景生效**（GLB 绑定场景
   不回退，§30.7.30）——回退分支的命中面已收缩到纯体块世界场景；GLB 场景
   的锚点改由生成通道补齐（§30.7.31）。
2. **列退役**：`three_scene_code` / `three_scene_code_initial` 当前保留作
   回滚底；回退移除且确认无存量消费后可在后续 alembic 迁移 drop 列。
3. **保真度后续**：场景规格作为 scene-plate prompt 的布局摘要注入；
   建模精细度按 modeling-detail 规则持续调优。
4. **旧链路退役**：blender_building_projects 的 `web_editor` +
   `chat_requests` worker 不再维护；对话改建模以站内 editor_chat 为准。

### 30.7 增量修复：对话改建模最小改动（2026-12-17）

- **bug 现象**：对话「电视机旋转90°」「桌子向南移动0.6米」后整屋重建，
  未提及家具朝向/位置跟着变（用户两张截图指认；回复文案露馅：「已生成新
  场景规格…依据参考图…还原九十年代老出租屋」= 走了新建模式）。
- **根因一（主因）**：`serializeSceneToSpec` 旧实现只扫 `modelRoot.children`
  第一层 Mesh。已保存场景重开走 GLB 导入：`modelRoot.add(gltf.scene)` 嵌套
  层级 + 多材质合并部件在 GLB 往返后被拆成「命名 Group（家具名在 Group 上）
  + 部件 Mesh」→ 第一层一件家具都扫不到 → spec=null → 后端误判新建模式 →
  VLM 按参考图整屋重生成。
- **根因二（modify 通道自身）**：VLM 整份重写规格，未提及部件顺手被改，
  提示词「原样保留」约束不可靠；且旧序列化丢 `rotation_y`，朝向靠猜。
- **修复**：前端序列化重写为「家具节点」语义——直接子级 Mesh（✨拼装形态）
  或命名 Group（GLB 形态）各算一件；未命名包装节点（gltf.scene/AuxScene/
  Scene.gltf/Object3D）继续下钻；`rotation_y` 取世界四元数 Y 分量（嵌套也
  成立）；Mesh 尺寸=局部包围盒×世界缩放。后端 `_reconcile_modify` 硬校验
  （§30.3）作为 modify 通道双保险。新增 `web/tests/cdp_serialize.js`：
  无头真机「建场景 → GLTFExporter 导出 → 清空 → GLTFLoader.parse 回灌 →
  序列化」双形态断言（名字齐全 + rotation_y=1.57 往返）。
- **验证**：`cdp_serialize.js` 双形态 ok（EXIT 0）；
  `test_editor_chat_service` 14 passed（含 2 例硬校验守护：未提及逐字回滚/
  补回、提及接受、壳类允许清理、room 关键词门控）；
  `test_editor_chat` + `test_scene_spec_generate` 29 passed；前端
  `location_world_editor.test.js` 18 passed；editor.html 内联脚本
  `node --check` 通过。

#### 30.7.1 增量修复：选择/大纲/属性统一「家具节点」语义（2026-12-17）

- **bug 现象**：用户截图指认「按键功能没有全部实现」——GLB 重开的场景里
  点选选中部件 Mesh（`mesh_9_1`），大纲刷出一堆 `mesh_5/mesh_5_1…`，
  属性面板只有部件名；复制/删除实际只作用于单个部件而非整件家具。
  按钮接线本身齐全（addCube/addSph/addCyl/addCone/dup/del/import/export/
  shot/锚点/生成/保存 + Ctrl+D/Del 快捷键均有 handler），问题在语义。
- **修复**（`web/editor.html`，与 §30.7 序列化同一语义来源，共用
  `WRAPPERS` 常量）：
  - 新增 `furnitureNode(obj)`：命中节点向上找到最外层家具节点（部件
    Mesh → 所属家具 Group；独立家具 Mesh → 自身）；
  - `pick()` 命中解析到家具节点后再选中（xray 穿透循环也按家具去重）；
  - `renderOutliner()` 改用 `listFurnitureNodes()`（树序，含地板/墙方便
    👁 隐藏，不含部件 Mesh）；
  - `renderProps()` 材质段收集家具节点下全部材质（Group/多材质 Mesh 也
    能改颜色/粗糙度/金属度/自发光/透明度，整体生效）；
  - 复制/删除/gizmo 随选中对象自动升级为整件家具，无需改动。
- **验证**：`cdp_serialize.js` 增补断言——GLB 回灌后 `listFurnitureNodes()`
  无 `mesh_*`、`furnitureNode(mesh_5)` 解析回 Group「床」（EXIT 0）；
  `location_world_editor.test.js` 18 passed；内联脚本 `node --check` 通过。

#### 30.7.2 增量修复：modify 不整屋重建 + 删除按钮 r128 兼容（2026-12-17）

- **bug 现象（用户第三轮实测）**：modify 回复前缀正确、只改提及部件，但视口
  里整屋精细模型被换成方块近似——「问题更大了」。根因：pollChat done 后
  `buildSceneFromSpec(d.spec)` 清空整屋按方块规格重建，已保存 GLB 的精细
  部件全降级。另发现 vendored three r128 **无 `Object3D.removeFromParent`**
  （r129+ 才有），`deleteSel()` 一点就抛 TypeError——删除按钮静默失效，是
  「按键功能没有全部实现」的另一半。
- **修复**：
  - 新增 `applyModifySpec(oldSpec, newSpec)`：名字匹配（精确→子串模糊）的
    部件在**原节点**上应用差量（位置差 / Y 角绝对值 / 尺寸比缩放 / 颜色），
    精细部件零重建；新增件 `buildObjectEntry` 单件搭建；原先有现在没有的
    节点移除。`sendChat` 记录 `lastSentSpec`，pollChat done 后据此分流：
    modify=差量应用（异常回退整屋重建兜底），新建=整屋重建。后端回复文案
    分模式措辞（`editor_chat.py`）。
  - `deleteSel` 与差量移除改用 `parent.remove(n)`（r128 兼容）。
- **验证**：`cdp_serialize.js` 增补差量守护——旋转电视 0.7 + 删除桌子后：
  `applied=2`、电视部件数 3→3（未重建）、床位置不动、桌子节点移除
  （EXIT 0）；`test_editor_chat_service` + `test_scene_spec_generate`
  34 passed；`location_world_editor.test.js` 18 passed。

#### 30.7.3 增量修复：属性面板旋转字段 + 快捷旋转按钮（2026-12-17）

- **bug 现象（用户第四轮实测）**：选中家具后属性面板只显示到「位置X」就
  断了，没有任何旋转操作入口。根因：vendored three r128 的 **`Euler` 没有
  `getComponent`/`setComponent`**（Vector3 有、Euler 没有），`renderProps()`
  渲染旋转字段时第一行就抛 TypeError，整个变换区块被截断——旋转输入框
  从来就没出现过。
- **修复**（`web/editor.html`）：
  - `renderProps()` 变换区块改用 `AX = ['x','y','z']` 直接属性访问
    （`selected.rotation[AX[i]]`，读写都走 `.x/.y/.z`），不再依赖 Euler
    的 getComponent/setComponent；位置/旋转/缩放/材质全套字段恢复渲染。
  - 新增 4 个快捷旋转按钮（复制/删除按钮行之后）：`⟲ 90°` / `⟳ 90°` /
    `⟲ 15°` / `⟳ 15°`，绕 Y 轴累加旋转当前选中家具节点（`rotSelY(deg)`：
    `selected.rotation.y += degToRad(deg)` + updateBox + renderProps），
    未选中时状态栏提示「先选中物件再旋转」。精确角度仍可用属性面板或
    gizmo。
  - `cdp_serialize.js` 的 PAGE_URL 加时间戳防 Chrome 启发式缓存（editor.html
    无 Cache-Control，headless profile 内会复用旧副本导致改动不生效的
    假阴性）。
- **验证**：`cdp_serialize.js` 增补 rotCheck——属性面板 label 含
  旋转X(°)/旋转Y(°)/旋转Z(°)/缩放全套；点 `rotP90` 后 rotation.y
  0.7 → 2.271（差 1.571 ≈ π/2）；EXIT 0。`location_world_editor.test.js`
  18 passed。

#### 30.7.4 增量修复：空心球轨迹球手动旋转 + 「⇆ 移动/旋转」切换键（2026-12-17）

- **需求（用户第六张截图）**：TransformControls 的旋转圆环太细不好抓，
  要「空心的球状」手动旋转方式；并在工具栏加一个按钮在默认移动/旋转两
  种模式之间切换。
- **实现**（`web/editor.html`）：
  - `rotSphere`：线框半透明空心球（`SphereGeometry(1,20,14)` + wireframe
    材质，opacity 0.28），旋转模式下罩在选中物件外（包围盒中心 + 外接球
    半径×1.15）。`refreshRotateHandle()` 统一调度：旋转模式=detach
    TransformControls + 显示球；其余模式=attach gizmo + 隐藏球；选择/
    模式/摄像机模式变化后都调用。
  - 轨迹球拖拽：pointerdown 命中球面 → 关 orbit 进入 `sphereDrag`；
    pointermove 增量 → `trackballStep(dx,dy)`：屏幕拖拽映射到相机空间轴
    （右拖=绕相机 Y、上拖=绕相机 X，手感=抓住球面跟鼠标转），世界空间
    左乘四元数，灵敏度 `SPHERE_K=0.008` 弧度/像素；pointerup 恢复 orbit +
    刷新属性面板。
  - 工具栏新增 `⇆ 移动/旋转` 按钮（`mToggle`）：`gizmo.mode !== 'rotate'`
    → 切旋转，否则切回移动。
  - `__editorDebug` 增补 `applySphereDrag` / `rotSphere` / `gizmoMode` /
    `camera` / `canvas` 测试缝（canvas 注意：`#view` 里第一个 canvas 是
    方位指示器 axisGizmo，必须取 renderer.domElement）。
- **验证**：`cdp_serialize.js` 增补 sphereCheck（旋转模式球可见、
  applySphereDrag 改四元数、⇆ 键双向切换）+ realDrag（CDP
  `Input.dispatchMouseEvent` 真鼠标按住球面横扫 → 四元数变化、状态
  「已手动旋转」；命中点用网格 raycast 反查防投影出屏）；EXIT 0。
  `location_world_editor.test.js` 18 passed。

#### 30.7.5 增量修复：选中默认移动 + 左栏模式按钮 + 空心球可见度（2026-12-17）

- **需求（用户第七张截图）**：①选中物体默认移动模式；②移动/旋转两个
  按钮要更醒目；③旋转模式的手动旋转要「类似 Blender」且空心球要看得见。
  用户截图里空心球 opacity 0.28 亮背景下几乎不可见、无选中时进旋转模式
  无任何反馈，容易被当成「没实现」。
- **修复**（`web/editor.html`）：
  - `select(obj)`：选中即 `setMode('translate')`——默认移动模式；
  - 左栏「物体操作」新增 `移动 / 旋转` 两按钮（`lmMove`/`lmRot`），与
    工具栏 mMove/mRot 高亮同步（`syncModeButtons()`）；
  - 空心球材质 opacity 0.28→0.5、`depthTest: false`（手柄类叠加绘制，
    亮背景/墙后也可见）；
  - 进旋转模式必给状态提示：有选中=「拖动空心球自由旋转 X」，无选中
    =「先点选物件，再拖空心球旋转（类似 Blender）」；
  - 快速旋转按钮标签 ⟲/→ 改 −/＋（用户系统字形回退成圆圈看不出方向）。
- **验证**：`cdp_serialize.js` 增补 modeCheck（lmRot 进旋转、选中回移动、
  左栏按钮高亮同步、lmMove 可用），全 9 项 EXIT 0；18 passed。

#### 30.7.6 增量修复：空心球去花哨化——薄纱球壳 + 旋转方向环标注（2026-12-17）

- **反馈（用户第八张截图）**：线框球（SphereGeometry wireframe 三角网格）
  太花，挡住被调物体；只需把旋转方向大致标注在球体上即可。
- **修复**（`web/editor.html`）：
  - 球壳改 smooth 低透明：`opacity 0.1`、无 wireframe、`depthTest:false`
    ——薄纱感，物体清晰可见，仍作拖拽命中面；
  - 球面加 Blender 惯例旋转方向标注：X 红 / Y 绿 / Z 蓝三个
    `TorusGeometry(1, 0.015, 8, 48)` 环（`setFromUnitVectors(Z, axis)`
    定向）+ 环上切向小锥箭头（`cross(axis, radial)` 定向），作为 rotSphere
    子节点随球缩放/显隐；环非递归 raycast，不作拖拽面（拖球壳任意位置即可）。
- **验证**：CDP sphereCheck 增补 `rings >= 6` 断言（3 环+3 箭头），全 9 项
  EXIT 0；18 passed；`Page.captureScreenshot` 目视确认物体不被遮挡、环清晰。

#### 30.7.7 用户定稿：旋转操作只留四个大致角度（2026-12-17）

- **反馈**：「只需要保留四个大致的旋转角度即可」——球面方向环/箭头也嫌
  多，最终定稿：旋转操作 = 左栏四个大致角度按钮（−90°/+90°/−15°/+15°，
  绕 Y 轴）+ 属性面板精确 XYZ；旋转模式下仅保留薄纱球壳（opacity 0.1，
  零标注）作拖拽自由旋转命中面，不增加视觉杂乱。
- **验证**：CDP sphereCheck 断言改为 `rings === 0`（球面零标注），全 9 项
  EXIT 0；18 passed。

#### 30.7.8 用户定稿 v2：四个方向角显示在球面 + 旋转只保留 4 方向（2026-12-17）

- **反馈**：「旋转的四个方向角还是要在球体上显示的，对应的旋转功能也
  只需要保留4个方向的就行」——§30.7.7 的零标注切过头了。最终形态：
  球面显示四个方向角，旋转功能只保留这 4 个方向（取消自由轨迹球拖拽）。
- **实现**（`web/editor.html`）：
  - 薄纱球壳（opacity 0.1）保留，子节点挂 4 个方向手柄：
    `TorusGeometry(1, 0.02, 8, 32, arc)` 弧段（弧长随角度：90° 档 1.9 rad、
    15° 档 0.55 rad）+ 切向 `ConeGeometry` 箭头；−90/+90 大弧放赤道
    （经度 0/π，橙/青），−15/+15 微调弧倾斜 ±0.7 rad 错开（浅橙/浅蓝）。
  - 每个手柄组加 canvas 贴图 `Sprite` 角度文字标注（−90°/+90°/−15°/+15°，
    `depthTest:false`），与弧段同组：点标签=点该方向箭头。
  - **点按=步进旋转**：旋转模式 pointerdown 对 `rotHandles` 递归 raycast，
    上溯 `userData.deg` → `rotateSelDir(deg)`（绕 Y 轴 ±deg，与左栏四按钮
    共用同一函数）。`handleHit` 标记让随后的 pointerup 点选逻辑跳过，
    避免选中跳到球后物件（CDP 真鼠标事件抓到的真实 bug：点手柄后
    状态被「已选: 地板」覆盖）。
  - 自由轨迹球拖拽（`sphereDrag`/`trackballStep`/`SPHERE_K`/
    `applySphereDrag`）整体移除；旋转功能收敛为 4 方向。
- **验证**：CDP sphereCheck 断言 `handles===4` + `degs===[-90,-15,15,90]`
  + `rotateSelDir(90)→dy≈π/2`；realDrag 改为真鼠标点按球面手柄（网格
  raycast 反查手柄弧段命中点）→ 状态「已旋转 -15°: 电视机」且选中不变；
  全 EXIT 0；18 passed；1600×1200 截图目视四个角度文字清晰、球面不花。

#### 30.7.9 移动指向标方向与实际移动不符：vendored TransformControls 三元写反（2026-12-17）

- **反馈**（Image #65）：「旋转调整到另一个角度进行移动，圆柱形的指向标
  位置不对」；用户澄清：「从东南转到西南时，圆锥尖指向的方向不是对应的
  移动方向」——物件旋转后再拖箭头，箭头朝向与实际移动轴不一致。
- **根因**（`web/assets/vendor/three-examples/controls/TransformControls.js`
  第 961 行，`TransformControlsGizmo.updateMatrixWorld`）：vendored 版把
  朝向三元写反成 `this.mode === 'scale' ? this.space : 'local'`，即
  平移/旋转 gizmo 的显示朝向**恒按物件自身旋转**（worldQuaternion），
  而拖拽位移数学（`pointerMove`，第 267 行 `let space = this.space`）按
  坐标空间设置走 → 世界坐标下拖 X 箭头沿世界 X 移动，箭头却随物件旋转
  偏到物件局部轴上。官方 r128 为 `this.mode === 'scale' ? 'local' :
  this.space`（scale 恒局部朝向，平移/旋转跟随空间设置）。
- **修复**：第 961 行恢复为
  `const space = this.mode === 'scale' ? 'local' : this.space;`
  （注释说明：平移/旋转跟随空间设置，使箭头方向==移动轴）。`space`
  属性经 `defineProperty` 同步到内层 `_gizmo`/`_plane`，补丁位置生效。
- **验证**（CDP，403 室用户 GLB，`web/tests/.verify_gizmo.js` 临时脚本）：
  壁挂洗手池 `rotateSelDir(90)` 后世界坐标下 X/Y/Z 箭头世界方向
  == (1,0,0)/(0,1,0)/(0,0,1)（修补前会偏到旋转后的局部轴）；真鼠标
  按住 X 箭头拖拽 → 位移 Δ=(1.26, 0, 0) 纯世界 X，箭头方向==移动方向；
  切局部坐标后 X 箭头世界方向==(0,0,-1)（跟随物件 +90° 旋转），与局部
  拖拽数学一致。1600×1200 截图目视箭头平行房间世界轴。回归：CDP 套件
  ok:true EXIT 0、vitest 18 passed、`node --check` vendored 文件通过。
- **注意**：内层 gizmo 句柄经 `D.gizmo._gizmo.gizmo.translate.children`
  访问（外层 controls 的 `gizmo` 属性不存在，`_gizmo` 才是
  TransformControlsGizmo 实例）；raycast 拖拽命中点应只打
  `_gizmo.picker.*`（helper 线会挡射线导致「拖了不动」假象）。

#### 30.7.10 用户定稿：箭头随物件转——默认局部坐标（2026-12-17）

- **反馈**（Image #66）：§30.7.9 修好后用户仍反馈问题存在；经确认用户
  期望「箭头应随物件转」——物件旋转到新朝向后，圆锥尖也要跟着转到
  新朝向，拖拽沿圆锥尖方向移动（即局部坐标语义），而非世界轴固定。
- **实现**（`web/editor.html`）：
  - `gizmo.setSpace('local')` 设为默认（初始化处），按钮初始文字改
    「局部坐标 T」；点按切换世界/局部（原有 `mSpace` 逻辑不变）。
  - 未旋转时局部=世界，常规操作不受影响；需要沿房间墙方向移动时
    点 T 切世界坐标。
  - vendor 脚本加 `?v=20261217` 缓存破坏参数，避免浏览器启发式缓存
    继续服务旧 TransformControls.js。
- **验证**（CDP，403 室用户 GLB，布衣柜）：默认 `space==='local'`、
  按钮文字「局部坐标 T」；`rotateSelDir(90)` 后 X 箭头世界方向
  ==(0,0,-1) 随物件旋转；真鼠标拖 X 箭头 Δ=(0,0,-0.758) 沿圆锥尖
  （物件局部 X）而非世界 X；点 T 后回世界：按钮「世界坐标 T」、X 箭头
  ==(1,0,0)。回归：vitest 18 passed、CDP 套件 EXIT 0、内联脚本
  `node --check` 通过。

#### 30.7.11 走廊场景缺陷修复：门朝向、楼梯护栏、外壳跳建（2026-12-17）

- **反馈**（Image #68）：「这个走廊 场景做出来的门完全不懂，且少做了楼梯扶手」
  （「不懂」=「不对」）。解析旧走廊 GLB（`scene_glb_1d734fd4…`）确认三个根因：
  1. **门朝向**：12 樘门节点矩阵为单位旋转——门宽沿 X、薄边沿 Z，而门贴的是
     东西侧墙（墙法线沿 X）→ 门垂直插出墙面，走廊里成一排「立板」。
  2. **护栏无轮廓规则**：`furnitureParts` 没有护栏/扶手分支，「楼梯护栏」回退
     成单块 2.3×1×0.1 平板（无立柱/竖杆/横杆）。
  3. **自动外壳盖开口**：`buildSceneFromSpec` 无条件满铺自动地板（y=-0.025），
     spec 自带分片地板留的楼梯开口被盖死；且兜底夹取 `Math.max(0, y)` 使下沉
     踏步全被抬到 y=0（踏步方案放弃，开口以地板缝隙+护栏围合表达）。
  另：`vividifyObjectColor` 对饱和度 <0.28 的灰主色按名字哈希换调色盘色 →
  四片地板/四面墙/三段护栏各换一色拼色（灰地板渲染出青+粉块）。
- **修复**：
  - `web/editor.html` `furnitureParts` 新增「护栏/扶手/栏杆」分支：顶部扶手 +
    两道横杆 + 端柱（w>1.4 加中柱）+ 均布竖杆（≤11 根），全在 size 包络内、
    深件槽；另加「踏步/台阶」分支（踏板+踢面+侧板，备用）。
  - `buildSceneFromSpec`：spec.objects 含「地板/墙_」外壳件时跳过自动地板+
    单面墙（`hasShellParts`），普通家具 spec 行为不变。
  - `__editorDebug` 挂 `exportGLBBlob`（无头验证导出链路用）。
  - `services/storyboard_spatial/editor_chat.py` 两条 worker 提示词加固：
    _NEW 第 3 条加门朝向硬条款（侧墙门 rotation_y=±π/2，严禁 0）+ 新 3b 条
    （楼梯口空间 spec 自带分片地板+墙_ 件、楼梯护栏段规格、不建下沉踏步、
    大面积件用够鲜明主色防拼色）；_MODIFY 第 4 条加门朝向与护栏保留条款。
- **产物**：修正版走廊 GLB `upload/scene/glb/scene_glb_anheli_corridor_v2.glb`
  （24 物件：4 墙+4 分片地板留开口+12 樘门贴墙+3 段护栏围合+通风窗；
  217KB），桌面副本 `安和里楼道_修正版_v2.glb`，用户「导入 GLB→保存场景」
  或重启服务后点「重新生成」。
- **验证**（CDP 无头）：
  - 门矩阵：侧墙门 x 轴 (0,0,±1) 宽沿墙、z 轴 (±1,0,0) 薄边垂直墙面 ✓；
  - 开口射线探针：(0.8, 3.2) 垂直下射线零命中=真洞，周边四片地板命中 y=0.03 ✓；
  - 回载 `?glb=` 往返：156 物体、24 命名节点齐全，截图门贴墙、护栏竖杆横杆
    可辨、开口黑色井洞 ✓；
  - GLB 材质 baseColorFactor 与 spec 色一致（墙 #d2c290/地板 #8a7657/
    护栏 #4a6a48/玻璃 α0.45），拼色消失；地板青灰为 HemisphereLight
    0x8899aa 天色正常着色（与用户旧截图同调）。
  - 回归：vitest 18 passed、CDP 序列化套件 EXIT 0、内联脚本 `node --check`、
    `py_compile` editor_chat.py 通过。

#### 30.7.12 门状态代码级强制：生成门朝向恒贴最近墙（2026-12-17）

用户定稿：「后面我都需要确保生成的门状态是正确的，需要把这个写进skills，
临时替换不是长久之计」。放弃「临时把已保存资产切到 v2 GLB」的路线
（auto mode 亦判定绕过创建者专用 scene-asset 接口的直写 DB 不妥），
改为代码级确定性归正，保证任何 spec 拼装出的场景门朝向恒正确。

- **强制**（`web/editor.html`，`buildSceneFromSpec` 前置）：
  - `isRoomDoorName`：房间门 = 名字含「门」且不含 柜/橱/抽/窗/把手/锁/
    护栏/栏杆/扶/帘（家具子部件走 `furnitureParts`，不归这里管）；
  - 基准面：spec 自带外壳件（地板/墙_）时取其范围，否则取房间半幅；
  - `doorRotationForNearestWall`：西墙 +π/2、东墙 −π/2、北墙 0、南墙 π
    ——门面（+Z，含把手侧）恒朝房间内部，与修正版 GLB 约定一致；
  - 只归正朝向、不吸附位置（外壳内外侧面有歧义，吸附易把门埋进墙）；
    非门物件 rotation_y 原样保留。
- **三层保障**：① 代码级归正（上条，立即生效、无需重启后端，新建/对话
  改/本地重建凡走 `buildSceneFromSpec` 全过这道）；② worker 提示词硬条款
  （`editor_chat.py`，需重启后端生效，仅作提示层）；③ 验证步骤（下条）。
- **skill**：用户级 skill `modeling-detail` 增「门状态强制」节（规则 +
  三层保障 + 验证法），description 同步提及门状态。
- **验证**（CDP 无头，spec 故意给错朝向）：左门 rotation_y=0 → 归正
  +π/2 贴西墙；右门 0 → −π/2 贴东墙；北墙门 1.5708 → 0；南墙封闭门
  0 → π；衣柜 0.7 原样（非门不动）；无页面错误；截图四门贴墙、无垂直
  墙面的鳍状突出。回归：vitest 18 passed、CDP 序列化套件 EXIT 0、
  内联脚本 `node --check` 通过。

#### 30.7.13 楼外楼道口立面：大致轮廓 GLB + 立面部件分支 + 外景提示词条款（2026-12-17）

用户反馈（Image #70/#71）：「楼外楼梯口的建模与参考图差距太大了，至少得把大致
轮廓做出啦」+ 定稿：「涉及到外景的大建模，只需要将大致外景的建模完成即可，
不需要像室内建模那样精致，这条写在skills中」。

- **根因**：spec 管线对外景参考图生成「室内盒子 + 悬浮平板」（提示词以房间为
  导向）；`furnitureParts` 无立面部件分支；`room.height` 夹取上限 10 米，
  6 层立面（≈17.4m）被 y 夹取压扁。
- **修复**：
  - `web/editor.html`：高度夹取 10→30 米（室内 spec 恒给 2.8~3.5，不受影响）；
    `furnitureParts` 新增三分支：空调外机（机体+格栅/百叶+双支脚+顶管头）、
    雨棚/门檐（顶板+前封檐板+双后立柱）、落水管（主管+三道管箍）。
  - 手工立面 spec（75 物件：6 层×8 开间窗格 46 樘、中央两开间让位入口、
    空调外机 20、单元门+雨棚+三级台阶、双落水管、立面主墙、室外地坪）→
    CDP 建景 → 导出 GLB `upload/scene/glb/scene_glb_anheli_facade_v1.glb`
    （729KB），桌面副本 `安和里楼道口_立面_v1.glb`。
  - `editor_chat.py` 新增 3c 外景条款：不建室内四墙壳；立面主墙+窗格+入口+
    空调外机+落水管+室外地坪；room.height 写楼体真实高度（上限 30 米）；
    外景只要求大致轮廓。
  - 用户级 skill `modeling-detail` 增「外景/大场景：大致轮廓即可」节。
- **验证**（CDP 无头）：斜视+正视截图 6 层立面、窗格、空调外机、双落水管、
  中央入口（门+雨棚+台阶）齐全，拼色消失、无页面错误；GLB 回检 76 节点
  （75 命名，窗_1_4/窗_1_5 缺=入口让位正确）；回归 vitest 18 passed、
  `node --check`、`py_compile` 通过。
- **用户操作**：面板「导入 GLB」选桌面 `安和里楼道口_立面_v1.glb` → 「保存
  场景」；或重启后端后点「重新生成」（3c 为提示词层，VLM 非确定，立面 GLB
  为已验证兜底）。⚠️ Ctrl+F5 强刷后再操作。

### 30.7.14 外景守卫：四周墙舍弃、只保楼正面大致轮廓（2026-12-17）

- **触发**：用户复测（Image #72）面板「✨生成/🔄重新生成」仍出「室内盒 + 浮窗板」；
  用户新规则原话：「只需要照顾楼正面的大致建模就也可以了，涉及到室外场景建模时，
  四周的墙都可以舍弃不强制保留（这个记入skills）」。
- **根因**：按钮走 `/api/locations/{id}/scene-spec` → `scene_spec_generate.py`，
  其 SYSTEM_PROMPT 是纯室内契约（层高 2.6~3.2、家具清单），**没有外景条款**——
  3c 只加在 `editor_chat.py`（对话坞链路），漏了这条；spec 无外壳件 → 编辑器自动
  外壳补四墙；且 `parse_scene_spec` room.height 夹取 10 米压楼高、
  `_settle_to_supports` 把外机/雨棚等挂墙件拍回地面、`_MAX_OBJECTS` 40 截断立面窗格。
- **修复**：
  - `web/editor.html` 代码层守卫（不信任 VLM）：`isOutdoorSpec`（summary/房间描述含
    立面|室外|街景|街巷|院子|天台|露台|楼顶，或物件名带 _立面/_室外/路灯）命中后
    ① 过滤墙_北..墙_东、跳过自动四墙壳（地板仍加当地坪）；② spec 无「立面」件且
    窗 ≥2 樘时按窗包围盒在窗后合成一面墙_立面（`facadeWallSpec`）。室内零回归。
  - `scene_spec_generate.py`：第 7 条外景条款（禁四墙壳；立面主墙+窗格+入口+外机+
    落水管+室外地坪；高度=楼体真实高度上限 30）；room.height 夹取 10→30；
    _MAX_OBJECTS 40→80；`_EXT_WALL_MOUNT_RE` 豁免挂墙件落位拍地。
  - `editor_chat.py` 3c 补「四周墙壳件可以舍弃、不强制保留」；物件上限 40→80。
  - skill `modeling-detail` 外景节：用户补充 directive 原话 + 代码层守卫 +
    「提示词层两条链路都要改」事故教训。
- **验证**：CDP 探针——外景 spec 节点名 `墙_立面|地板|窗×4|单元楼道门|路灯|台阶`
  （无墙_北..墙_东）；室内 spec 地板+四墙零回归；外景截图=独立立面墙+嵌窗格+
  入口门+地坪。回归 vitest 18 passed、pytest 35 passed（新增
  `test_parse_objects_cap_80`、`test_parse_outdoor_height_and_wall_mounts`）、
  `node --check`、`py_compile` 通过。
- **用户操作**：Ctrl+F5 后点「重新生成」（editor 守卫代码层立即生效）；提示词层
  第 7 条需重启后端；立面 GLB 仍为确定性兜底。Git 提交仍暂缓。

### 30.7.15 外景窗格代码层合成（2026-12-17）

- **触发**：用户复测（Image #74）后端重启后 VLM 已按第 7 条出外景词汇（墙_立面/
  窗_排列_*/空调外机/落水管/室外地坪，房间 28×12×18），但窗只给两三樘底层样件、
  尺寸偏小——与参考图（Image #75：6 排 × 8 开间窗格）差距过大。用户原话：
  「过于粗糙了，和参考图差距过大，至少要把窗户做一下」。
- **修复（editor.html 代码层，不信任 VLM）**：外景分支在立面主墙确定后
  ① 丢弃 VLM 全部窗_* 样件（避免与合成格重复）；② `windowGridForFacade` 按立面墙
  宽高校算格排：开间距 2.6m、层高 2.85m、底层窗台 2.2m、窗 1.4×1.5×0.12 贴立面
  正面 +0.06，列数 = clamp(⌊宽/2.6⌋,3,8)、排数 = clamp(⌊(高−2.2)/2.85⌋,2,6)，
  第 0 排离单元门 ±2m 内的窗让位（入口）；③ 无地板件时显式补「地板_室外」地坪
  （立面件会让 hasShellParts 为真、自动外壳不再补地板）。窗走窗分支
  （框+玻璃+中梃组合轮廓）。
- **提示词层**：`scene_spec_generate.py` 第 7 条与 `editor_chat.py` 3c 的窗格改为
  「可省略（编辑器自动合成，提交的窗件会被丢弃避免重复）」，省 VLM token。
- **验证**：CDP 探针（模拟 Image #74 的稀疏窗样 spec）→ 节点名含 窗_1_1..窗_5_8
  共 38 樘（首排入口让位 2 樘）、VLM 窗样件已丢弃、单元门/台阶/外机/落水管/
  路灯/地坪保留；截图=完整窗格排布立面；回归 vitest 18 passed、pytest 35 passed、
  `node --check`、`py_compile` 通过。
- **用户操作**：Ctrl+F5 后「重新生成」即生效（代码层）；提示词层改动需重启后端。
  Git 提交仍暂缓。

### 30.7.16 室内逐面外壳补全 + 外景标记词修正（Image #76 复测，2026-12-17）

- **触发**：用户复测（Image #76）「安和里楼道」室内场景丢墙——「再生成室内场景时，
  因为之前的室外场景缘故，导致室内的场景变成也不受限制了，室内还是要四周墙壁的，
  需要被限制（这个记在skills中，与室外场景区分）」。
- **根因（两处）**：
  1. `OUTDOOR_MARKER_RE` 含「街巷」，与室内走廊 summary 里的「楼道」子串匹配 →
     室内场景被误判外景，四墙壳被过滤、还合成立面；
  2. 潜伏缺陷：旧自动外壳是二值 `hasShellParts` 门（spec 带任一地板/墙_ 件就
     整体跳过自动外壳），VLM 的「部分壳」spec（走廊只给墙_走廊尽头）被放过，
     南/西/东墙缺失。
- **修复（editor.html 代码层）**：
  - 标记词删「街巷」，只留无歧义词（立面|室外|街景|院子|天台|露台|楼顶），
    标记词定义处加事故警示注释（楼道/街巷/大厅是室内高频词）。
  - `!outdoor` 分支改逐面补全：扫边界处墙_ 薄板标记四覆盖，只补缺失面（单面内向
    PlaneGeometry；尽头墙已覆盖北则北不补）；地板无地板名件才补；`hasShellParts`
    降级为门朝向归正基准面。
- **验证**：CDP 探针室内走廊 spec → `地板,墙_南,墙_西,墙_东,墙_走廊尽头,门_左1,
  门_左2,门_右1,护栏_楼梯口前侧,旧婴儿车`（缺面补全、VLM 尽头墙保留、无误判）；
  室外最小 spec 仍走外景分支（墙_立面 + 34 樘窗格）；走廊截图墙面+门板+护栏齐全；
  vitest 18 passed、`node --check` 通过。
- **用户操作**：Ctrl+F5 后「重新生成」即生效（纯代码层，本条无需重启后端）。
  Git 提交仍暂缓。

### 30.7.17 老式壁挂洗手池归正（Image #77 复测，2026-12-17）

- **触发**：用户复测（Image #77 对照参考图 #78）403室「壁挂洗手池」：「洗手池和
  参考图的擦句较大，高度都不合适」——场景里是一块浮空绿板、无落水管、高度不符。
- **根因**：VLM 给扁包络（如 0.55×0.18×0.45 挂墙高）；furnitureParts 洗手池分支
  的「柱」按 h 比例画（0.18×0.6≈0.1m 薄片）、落水管到不了地面。参考图是老式壁挂池：
  盆沿 ~0.8m + 明落水管/存水弯到地 + 墙挂龙头。
- **修复（editor.html 代码层，不信任 VLM，同门朝向归正套路）**：
  - `isSinkName`（洗手|洗漱|洗脸|面盆|台盆，排柜/橱）：包络归正 1.0m（地面→盆沿
    0.8m + 龙头区）、中心 y=0.5，x/z 保留；朝向同门约定（龙头 −Z 贴最近墙）。
  - furnitureParts 洗手池分支重构：盆体+沿口、明落水管+存水弯到地、墙侧龙头立管+
    出水嘴+双把手（比例按 h 写，兼容任意包络高度）。
- **验证**：CDP 探针（故意给扁高位包络）→ 洗手池 y=0.5、rot=+π/2（西墙）、局部
  bb y∈[−0.5,+0.5]（落水管到地、盆沿 0.8m）；其余物件零变化；截图盆+龙头+落水管
  轮廓齐全；vitest 18 passed、`node --check` 通过。
- **用户操作**：Ctrl+F5 后「重新生成」或手动重建即生效（纯代码层）。Git 提交仍暂缓。

### 30.7.18 保存→重载大纲塌缩修复：AuxScene 包装层剥离（Image #79 复测，2026-12-17）

- **触发**：用户复测（Image #79，一楼配电房）：「编辑完保存后，下面的所有东西都变成了
  这一个，无法再次修改」——大纲塌缩成单条 `AuxScene_1`，整景无法再按家具编辑。
- **根因链**：
  1. r128 GLTFExporter `processObjects` 把输入包进名为 `AuxScene` 的新 Scene
     （vendored GLTFExporter.js:1793-1806）→ 每个导出 GLB 的 scene 根都叫 'AuxScene'，
     内层留一个无名节点（旧 modelRoot）。
  2. 旧版 `loadGlbUrl`/`importGlbFile` 直接 `modelRoot.add(gltf.scene)` → 包装层在持久
     图里累积；保存→重载每轮多套一层。
  3. r128 GLTFLoader `createUniqueName`（GLTFLoader.js:2689-2701）同次 parse 名字撞车
     追加 `_1`/`_2`：scene 名 'AuxScene' 先占（:3279），节点名随后（:3145）→ 内层
     leftover 'AuxScene' 撞车变 'AuxScene_1'。
  4. `WRAPPERS` 白名单只有精确 'AuxScene' → 'AuxScene_1' 被当一整棵巨大家具节点
     （listFurnitureNodes 推它、furnitureNode 任意命中返回它）→ 大纲单条、整景不可编辑。
- **修复（editor.html 代码层）**：
  - 新增 `AUX_SCENE_RE = /^AuxScene(_\d+)?$/` + `isWrapperName(nm)`（WRAPPERS 精确 ∪
    正则）；furnitureNode / listFurnitureNodes / serializeSceneToSpec 三处下钻统一改用。
  - 新增 `flattenGltfScene(scene)`：加载时递归剥包装层（非 Mesh、有 children、名字命中
    isWrapperName），直接取家具子节点；`loadGlbUrl`/`importGlbFile` 改为
    `flattenGltfScene(gltf.scene).forEach(o => modelRoot.add(o))`，modelRoot 不再含
    包装层 → 保存→重载不再套娃。
  - 已存坏的资产（一楼配电房等烘焙了套娃的 GLB）加载时被 isWrapperName 正则自动救回，
    无需重保存。
- **验证**：CDP 往返探针（build→export→parse→flatten→大纲）：names0==names1（保存→重载
  家具清单完全一致）；最坏情况（手工套 name=AuxScene 包装层再导出）hasInnerAux=true
  （GLB 内确有 AuxScene 节点）、parse 后 flatten 完 anyAux=false 且大纲恢复全部物件；
  vitest 18 passed、`node --check` 通过。
- **用户操作**：Ctrl+F5 后重开 3D 空间面板即生效（纯代码层；已坏资产加载时自动救回，
  无需重保存）。Git 提交仍暂缓。

### 30.7.19 锚点头/尾拖拽微调 + 「↺ 原位」恢复（Image #80，2026-12-17）

- **触发**：用户（Image #80，403室面板）：「这两个锚点的修改方式过于单一，需要改成可
  拖拽头/尾进行调整，并且有恢复原位的选项」——此前唯一改锚点方式是两段点击摆点
  （anchorPlacement stage 'eye'→'target'），摆错只能整侧重摆。
- **新增交互（editor.html 代码层）**：
  - 锚点标记球直接可拖：**大球（头，r=0.12）=机位眼点**，在「过眼点、垂直视线的面向
    相机平面」上随屏幕平移（自由 3D 移动）；**小球（尾，r=0.07）=注视点**，射线-球相交
    （球心=眼点、半径=拖拽开始时的 eye→target 距离）只改朝向、距离不变；脱球时取射线
    最近点投回球面。
  - 拖拽期间 `orbit.enabled=false` 暂停转视角，pointerup 恢复；`userData.anchorHandle`
    标记 + `anchorHandleHit` 标志让选择逻辑的 pointerup 跳过手柄命中，拖完不误选物件。
  - 每侧新增「↺ 0° 原位」「↺ 180° 原位」按钮（`#anchorResetRow`，嵌入非只读时显示）：
    恢复 = 加载/两段摆点完成/保存成功三个时点 `snapshotAnchors()` 的深拷贝快照；无快照
    时按钮 disabled；「清除锚点」不刷新快照，清除后仍可一键回原位。
- **退化教训**：头拖拽最初用水平面（y=eye.y）求交——默认相机高 1.6m 与眼点同高时射线
  与平面共面，`intersectPlane` 病态返回原点，眼点瞬移到相机处（探针实测 eye1==(2.5,
  1.6,3.5)）。改面向相机平面后修复。另：THREE.Line 的 raycast 阈值是 1 世界单位，探针
  射线「命中 Line」属预期噪声，须按 `userData.anchorHandle` 过滤。
- **工程约束**：`bindAnchorDrag()` 必须在 `init()` 末尾调用——renderer 在 init 内才创建，
  IIFE 顶层注册监听会 TDZ 崩溃；`handleHit` 从 init 局部提升到模块级供两处共用。
- **验证**：CDP 真指针拖拽探针（Input.dispatchMouseEvent）全绿：头拖 (1,1.6,1)→
  (1.345,1.497,0.768)；尾拖朝向改变且 L0==L2==2.485（距离保持）；「↺」恢复深比较相等；
  无快照侧 disabled；`location_id=1` 嵌入态恢复行显示、PAGE_ERRORS []；vitest 18
  passed、`node --check` 通过。测试缝：`__editorDebug.setAnchorForTest` /
  `anchorHandleScreen`（投影手柄到屏幕坐标供真指针拖拽）。
- **用户操作**：Ctrl+F5 后重开 3D 空间面板即生效（纯代码层，后端无需重启）；拖拽结果
  随「保存锚点」落库。Git 提交仍暂缓。

### 30.7.20 世界坐标空间元数据 spatial_json 全链路（Image #81，2026-12-17）

- **触发**：用户（Image #81，403室面板，红圈「局部坐标 T」按钮，批注「功能没有实现，
  导致接下来转到故事板拆分镜的3D场景图人物站位都是混乱的」）：「需将世界坐标的数据
  作为空间元数据，不然会导致后面故事板和画布工作流无法生成准确的3D分镜场景」。
- **T 按钮核实**：`#mSpace` 切换 `gizmo.setSpace('local'/'world')` + 标签文案，代码层
  一直在且工作（CDP 探针实测 local↔world 双向往返、`__editorDebug.gizmo.space` 同步）；
  站位混乱的真根因不在按钮，而在下游拿不到房间/家具的真实世界布局。
- **根因链**：GLB 唯一权威（§30）后，拆分/补写 prompt 只给 LLM 一个 GLB URL，没有任何
  布局数据；`_build_env_glb_prompt` 规则 3 还写着「房间大小与门窗位置以场景参考图和常识
  为准」→ LLM 凭常识猜 `makeActor` 站位与 `setCamera` 机位 → 故事板 3D 分镜与画布工作流
  （消费同一份 three_scene_code）站位混乱。
- **实现（五段链）**：
  1. **编辑器发**：`sendBackToZJT` 导出回调把 `serializeSceneToSpec()` 的结果作为
     `spatial_json` FormData 字段随保存上送（世界口径：房间世界 AABB 尺寸 + 家具世界
     中心/尺寸/rotation_y，跳地板/墙_*、上限 40 件、碎片 <0.15m 不计）。
  2. **落库列**：alembic no_187（`20261217_add_location_s`，down=no_186）幂等
     `ALTER TABLE location ADD COLUMN spatial_json text`；downgrade pass（数据迁移）。
  3. **模型**：`model/location.py` __init__ / to_dict（JSON 串解析）/ update 白名单 +
     dict→json 特例 / CREATE_TABLE_SQL 同步。
  4. **端点**：`POST /api/locations/{id}/scene-asset` 增 `spatial_json` Form 参数——
     非法 JSON / 非对象 → 400；合法 → `update_kwargs['spatial_json']`；响应 data 回带。
  5. **消费注入**：`env_glbs.normalize_spatial_meta`（fail-open {}、房间维度钳 ≥0.5、
     脏件丢弃、40 件截断）+ `format_spatial_meta_prompt`（「房间约 Wm(宽)×Dm(深)×Hm(高)」
     + 家具布局行 `名称 @ (x,y,z) 宽×高×深，rotN°`）；`collect_env_glbs_by_world` 条目
     附 `spatial` 键；`split_prompts._build_env_glb_prompt` 追加元数据块 + 优先级声明
     + 规则 6（「空间元数据 > 场景参考图与常识」，规则 3 常识条款对已给元数据场景让位）；
     `shot_three_scene_generate` 增 `_location_spatial_meta`（get_by_id fail-open）+
     `_build_user_prompt(spatial_meta=)` 注入【场景世界坐标空间元数据】段。
- **零回归口径**：无 spatial_json（未落库/脏/旧行）→ 元数据小节与规则 6 全空 → prompt
  与旧行为逐字节一致；既有零回归测试 + 新增 12 条空间测试共同守护。
- **验证**：pytest `test_env_glb_binding.py` 33 passed + `test_shot_three_scene_generate.py`
  15 passed（server2 venv `-I` 跑，分进程防导入泄漏）；vitest 18 passed；`node --check`
  内联 JS 通过；CDP 探针 14/14：T 按钮双向往返、保存 FormData 的 spatial_json 与
  `serializeSceneToSpec()` 输出 byte-equal、glb_file(.glb)/anchor_json(eye/target/fov=45)
  齐全、状态「✅ 已保存」、PAGE_ERRORS []。探针口径教训：serialize 的 room.height 是
  世界 AABB 含地板板厚（spec 2.8 → 2.85，容差 0.1）；anchor eye/target 是 `{x,y,z}`
  对象非数组（`anchorPoint` 口径）。
- **用户操作**：Ctrl+F5 编辑器 + **后端重启**（prompt 注入层生效；auto_migrate 开时
  no_187 随重启自动建列，否则手跑 `alembic upgrade head`）；**每个场景重新保存一次**
  才把 spatial_json 落库（存量场景无元数据时维持旧行为，不报错）。Git 提交仍暂缓。

### 30.7.21 「锚点生成后不可移动」真根因：iframe 启发式缓存拿旧 editor.html（2026-12-17）

- **触发**：用户对 §30.7.20 的更正——「更正，这两个锚点是无法修改的，无法被改动的，
  生成出来之后就不可移动」。Image #81 红圈指的是**锚点拖拽（§30.7.19 Arc F）在用户
  真实浏览器里不生效**，不是 T 按钮。
- **排查（代码层排除）**：拖拽代码完整——`bindAnchorDrag` 守卫（EMBED_READONLY/
  anchorPlacement/camView/button）、eye 面向相机平面拖拽、target 射线-球拖拽、
  pointermove 每帧 `renderAnchorMarkers()` 实时跟随、pointerup「已调整 …锚点」收尾、
  `applyAnchorsFromParent` 正常渲染标记；运行中的 localhost:13018 确认在发**新版**
  editor.html（200，119828 字节，bindAnchorDrag/anchorHandle/spatial_json 全在）。
- **真根因（分发层缓存）**：`serve_spa` 的协商缓存分支只覆盖 `.js/.css/.json`，
  **`.html` 走 FileResponse 默认头（etag+last-modified、无 Cache-Control）→ 浏览器
  启发式缓存**（新鲜度 ≈ (now−Last-Modified)×10%，可达数小时不重验）。3D 面板 iframe
  地址 `/editor.html?location_id=…` 由宿主 JS **动态拼接、无指纹参数**，且
  **Ctrl+F5 只强化顶层文档资源树、不覆盖动态 iframe 导航** → 用户浏览器一直拿
  Arc F 之前的旧 editor.html：锚点能渲染（旧功能）、无拖拽绑定、无 ↺原位 → 表现即
  「生成出来之后就不可移动」。与 Image #44（304 旧代码）同族二次事故。
- **修复（双侧）**：
  1. **服务端** `server.py serve_spa`：协商缓存分支扩为 `.js/.css/.json/.html`——
     裸 .html URL 强制 `Cache-Control: no-cache` + ETag 304 协商（带 `?v=` 指纹者
     保持启发式缓存），注释记录本事故根因。
  2. **宿主端** `location_world_editor.js buildEditorFrameSrc`：iframe URL 恒拼
     `v=<Date.now()>` 缓存指纹——该 JS 本身带 `?v=` 静态指纹会自动送达用户，
     每次打开面板 URL 必变，**彻底击穿存量旧缓存条目**（不依赖用户 Ctrl+F5、
     不依赖启发式过期）。editor.html 对未知参数无感（已实测）。
- **验证**：pytest `test_static_cache_headers.py` 10 passed（原 5 + 新 5：.html
  no-cache / ETag 304 / 陈旧 ETag 回 200 / 带指纹不强制 / cache_bust 关回 no-store）；
  vitest `location_world_editor.test.js` 19 passed（原 18 + 新 1：假时钟推进 v= 必变；
  原 3 条 URL 精确断言改为 stripV 口径）；`node --check` 通过；**CDP 真指针拖拽探针
  14/14**（无头 Chrome Input.dispatchMouseEvent 实拖：pointerdown 命中头手柄进拖拽态、
  eye 位移 Δ=1.075m 且 target 不动、尾拖拽 Δ=2.802m 且 eye 不动、状态栏「已调整」/
  「已恢复」、↺原位一键回快照、PAGE_ERRORS []；带 `&v=` 参数复跑仍 14/14）。
  探针口径教训：`buildSceneFromSpec` 后相机矩阵未刷新时 `anchorHandleScreen` 投影是
  过期值（首轮把 eye 手柄投到底部工具栏遮挡区、pointerdown 被面板吞掉致 11/14）——
  读坐标前须等一帧 rAF（sleep 400ms）。
- **结论**：现行拖拽代码在真实浏览器引擎中完好，问题纯在分发缓存；服务端重启后 +
  用户正常刷新（无需 Ctrl+F5）即永久修复。Git 提交仍暂缓。
- **后注（同日 Image #82）**：用户随后澄清「锚点生成出来之后不可移动」是**需求**而非
  缺陷——Arc F 拖拽/↺原位与整个锚点编辑 UI 已按需求整体撤回（见 §30.7.22）。本节
  的缓存修复（.html 协商缓存 + iframe v= 指纹）**继续有效且必要**：editor.html 本体
  的每次变更都靠它送达用户，与锚点功能无关。

### 30.7.22 锚点锁定定稿：撤回 Arc F 拖拽/原位 + 移除锚点编辑 UI + 保存不上送 anchor_json（Image #82，2026-12-17）

- **触发**：用户更正（Image #82 红框）：「千问姐你理解错我的意思了，是让这两个锚点
  不能被改动，之前有关的改动也需要撤回，包括这些功能也不需要」。「更正，这两个锚点
  是无法修改的，无法被改动的，生成出来之后就不可移动」是**功能需求**：0°/180° 锚点
  为生成后锁定的机位，编辑器内不得有任何改动入口；红框内全部 UI（⚓ 0° 锚点 /
  ⚓ 180° 锚点 / ↺ 0° 原位 / ↺ 180° 原位 / 锚点状态行 / 清除）整体移除。
- **锁死机制（选最硬的一层）**：`POST /api/locations/{id}/scene-asset` 仅在
  anchor_json 字段**存在且非空**时才校验并更新库内锚点（server.py :11810 双空 400 /
  :11831 非空才写）——编辑器保存**彻底不上送 anchor_json**（字段缺省 → `(None or
  '').strip()` 为空 → 跳过更新），DB 锚点对编辑器保存**物理不可变**，服务端零改动。
  附带收益：消除宿主漏发锚点时「空锚点覆盖库」的既有风险面。
- **editor.html 撤回清单**：
  - HTML：anchorRow / anchorResetRow / anchorStateRow 三行整体删除；sendBackBtn
    title、底部 hint（去「拖锚点球=头/尾」）、空场景状态文案、重新生成确认文案同步改写；
  - 逻辑：Arc F 拖拽块（anchorDrag/anchorHandleHit/bindAnchorDrag/pointermove/
    endAnchorDrag/pointerup）+ 原位快照（anchorOriginal/snapshotAnchors/restoreAnchor/
    updateAnchorResetButtons）+ 测试缝（setAnchorForTest/anchorHandleScreen）+
    updateAnchorStateText + 摆点逻辑（anchorPlacement/toggleAnchorPlacement/
    cancelAnchorPlacement/anchorClick/anchorPoint/EYE_HEIGHT/ANCHOR_LABELS/ANCHOR_USE）
    全删；选择 pointerup / Esc / init 接线中的锚点分支全清；__editorDebug 移除
    setAnchorForTest/anchorHandleScreen/anchorOriginal/anchorDrag 四个缝；
  - 保留（只读链路）：anchorState / ANCHOR_FOV / ANCHOR_COLORS / renderAnchorMarkers
    （静态标记，去掉 userData.anchorHandle 拖拽命中元数据）/ applyAnchorsFromParent
    （宿主 postMessage 下发 → `if (changed) renderAnchorMarkers()`）；pick() 只打
    modelRoot.children，锚点球本就不会被选中；
  - 保存链路：sendBackToZJT 改为 hasScene-only 守卫，FormData 仅 glb_file +
    spatial_json；postSceneAsset 去掉保存成功后的 snapshotAnchors()。
- **宿主/文案**：location_world_editor.js 头注释与骨架注释改写；lwe_note_edit
  zh-CN/en + JS 兜底同步为「锚点为生成后锁定的机位，编辑器内不可改动」。
- **验证**：`node --check`（内联 JS 提取）通过；悬挂引用 grep 0 残留（28 个已删
  标识符全查）；vitest location_world_editor 19 passed；pytest
  test_static_cache_headers 10 passed；**新增 CDP 探针 `web/tests/cdp_anchor_lock.js`
  4/4**（① 9 个锚点 UI 元素 id 全不存在；② postMessage 下发双锚点 → anchorRoot
  6 个子对象静态标记渲染、anchorState 双侧置位；③ 保存 FormData 键 = glb_file +
  spatial_json，**无 anchor_json**，状态「✅ 已保存」；④ PAGE_ERRORS []，hint 无
  「锚点」字样。fetch 全桩不落库，location_id=999999 哨兵）。
- **下游安全**：库内既有锚点原样保留；无锚点的新场景走迁移期 resolve_location_anchors
  的世界代码兜底（§30.6 遗留项不变）。Arc G spatial_json 世界坐标链路不受影响。
- **结论**：锚点 = 生成后锁定的机位，编辑器只读展示；改动入口与上送通道双断。
  Git 提交仍暂缓（待用户人工确认后统一提交）。

### 30.7.23 附图用完即删 + 补建人偶名对账的链上约束（2026-12-18）

- **触发**：develop_f1369 评审两项遗留。① 对话改建模的附图 `img_N.*` 落盘后
  无人清理，`upload/editor_chat/` 随对话条数无限增长（每条最多 4 张约 8MB）；
  ② 故事板 8 真机案：分镜补建的人偶名对账只作用于当前这一镜——上游按称呼
  `makeActor('辉哥')` 建了人偶，续镜补建被对账成 `moveActor('张兆辉')`，沙箱
  `moveActor` 对不认识的名字隐式新建（`spatial_3d_preview.js`），同一个人变成
  两个人偶、原人偶停在旧位置（真机复现：`actors=["辉哥","张兆辉"]` + 警告
  「角色未 makeActor，已隐式创建」）。
- **附图生命周期**（`editor_chat.py` `purge_attachments`）：附图只在规划
  （`_collect_images` → VLM）时读一次，之后没有任何读者（编辑器对话坞缩略图用
  本地 data URL，不读 GET 的 `images[]`）。
  - 正常路径：读入内存（重试复用内存里的 `urls`，不再读盘）后即删，
    `message.images` 同步清空并写回；
  - 失败路径：`_fail()`（规划前失败 / VLM 多次非法 / 漏网异常兜底）终态时删；
  - 巡检兜底：`reset_stale_processing`（每次建请求前跑）对**已终态**请求、
    以及创建超过 `EDITOR_CHAT_ATTACHMENT_TTL_SECONDS`（`config/constant.py`，
    默认 7 天）仍没终态的遗弃请求（进程被杀、旧版本遗留）删附图——收尾上线前
    的存量与漏网的；新鲜的 pending / 在途 processing 不动；
  - 安全口径：只删 `message.images` 登记过的裸文件名（`create_request` 生成），
    含路径分隔符的登记项原样保留，不会删到请求目录之外；`spec.json` /
    `shot.png` / 日志不碰；单个文件删不掉只记 warning、登记项保留待下次巡检
    （fail-open）。裸文件名判定（`_is_plain_file_name`）**与平台无关**：含
    `/`、`\`、`..`、空字节的登记项在 Windows / Linux / macOS 上一律保留——
    首版用 `os.path.basename(name) == name` 判，反斜杠在 Linux 上不是分隔符，
    `..\x` 被当成合法文件名，MR !995 的 CI（Linux）实挂 1 例后改掉；
  - 删除的磁盘 IO 一律在 `asyncio.to_thread` 里（AGENTS.md 规则 1；协程 AST
    守卫 `_SYNC_IO_FUNCS` 已含 `purge_attachments`）。
- **对账链上约束**（`actor_name_reconcile.py` + `shot_three_scene_generate.py`）：
  `reconcile_actor_names` / `build_name_mapping` 新增 `established_names`
  （缺省空，旧调用方行为不变）；补建把上游链代码（`seed_codes` = 世界 +
  段首→上一镜，与守卫 seed 同口径）里的人偶名 `extract_actor_names` 后传入，
  代码名（归一后）在其中的不改，只对账本镜新入场的称呼；上游若用的是全名、
  本镜写称呼，照常对账回全名。口径详见 `storyboard_three_scene_ops.md` §3。
- **验证**：`tests/services/test_editor_chat_attachment_lifecycle.py`（unittest
  15 例，CI 会跑：正常 / 规划前失败 / VLM 非法 / 漏网异常四路删除、巡检收尾存量
  与遗弃请求、新鲜请求不动、只删登记裸文件名、裸文件名判定与平台无关、删不掉
  fail-open、巡检幂等不重写、
  协程 AST 守卫、server.py 接口层源码守卫——CI 单测按 `tests/` 子目录分类发现，
  `tests/api` 不在分类内，接口层守卫放这里才进 CI）；`tests/services/test_actor_name_reconcile_chain.py`（unittest
  7 例）；`test_shot_three_scene_generate.py` 接线 3 例（变异验证：去掉
  `established_names` 传参，「续镜保留链上称呼」即挂，另两条是不变行为护栏）。
- **遗留**：
  1. 请求目录本身（message.json / spec.json / shot.png / 日志）与
     `upload/scene/glb/` 仍只增不删——本轮只清附图，整目录按 TTL 清理需另行
     拍板；`reset_stale_processing` 每次建请求全量读一遍历史 `message.json`
     是原有口径，本轮未加重。
  2. 对账取的是**最小修复**（链上已建立的名字不改），不是整条链统一成全名：
     段首镜用了称呼的链，续镜的人偶标签 / 角色卡对账仍按称呼显示；单独
     「重新生成」段首镜时上游链为空、称呼照常对账成全名，已落库的续镜若仍按
     旧称呼引用会断，需自段首起依次重新生成；修复前已落库的续镜（已被改成
     全名）不会自动回写，对该镜「重新生成」一次即按新口径落回称呼。要彻底
     消除需链级统一改名（整段回写），另行设计。
  3. 续镜里 LLM 若**直接写全名**（而非称呼），对账不反向改回链上的称呼——
     段首镜是称呼的链上仍会隐式新建；同属遗留 2 的链级统一问题。

### 30.7.24 多材质物件 Ctrl+D 复制报错：`o.material.clone is not a function`（2026-12-23）

- **现象**：剧本工作台「场景 3D 空间 — 四楼走廊」（location 165）里选中物件按
  Ctrl+D（或点左栏「复制」）报 `Uncaught TypeError: o.material.clone is not a
  function`，堆栈落在 `editor.html` 的 `duplicateSel`。
- **根因**：`duplicateSel()` 是 `web/editor.html` 里**唯一没兼容多材质数组**的
  地方——复制体遍历时直接 `o.material = o.material.clone()`，而 ✨生成 / 拼装
  家具（`mergePartsToMesh` 按部件分材质槽，门 / 窗 / 空调等 2～6 槽）与 glTF
  多图元 Mesh 的 `material` 是**数组**，数组没有 `.clone()`。同文件其余 5 处
  （X 光透视、属性面板、场景序列化、modify 差量改色）都做了 `Array.isArray`
  判断，只有复制漏了。
- **修复**（`web/editor.html` `duplicateSel`）：复制体逐 Mesh 脱钩材质——数组
  逐槽克隆、单材质直接克隆；同一材质在副本内被多个 Mesh 共用时**只克隆一次**
  （保持原件的共用关系，避免一件家具复制出几十份材质）；材质对象没有 `clone`
  的异常数据沿用原引用、不抛错。geometry 仍共享、偏移 +0.25、命名 `_copy`
  等行为不变。
- **验证**：内置无头 Chrome 打开真实 `/editor.html`（调试模式，无 `location_id`
  → 保存 / 对话坞关闭，不落库），`__editorDebug.buildSceneFromSpec` 造多材质
  「门_走廊」（6 槽）→ 旧表达式在同对象上复现 `o.material.clone is not a
  function` → 真实 Ctrl+D 键入后 `modelRoot` 子节点 8→9、副本仍是 6 槽数组、
  与原件共享材质 0 个、改副本颜色原件不变；单材质「地板」复制无回归；两个
  Mesh 共用一个材质的 Group 复制后副本内仍共用同一新材质；控制台 0 报错。
- **遗留**：X 光透视（Alt+Z）开启时复制，副本材质克隆的是透视态且未登记进
  `matSave`，关掉 X 光后副本不会恢复不透明——既有行为，非本次报错，本轮未改。

### 30.7.25 对话改建模收尾报错：`Assignment to constant variable`（2026-12-23）

- **现象**：四楼走廊（location 165）对话改建模跑完后控制台抛
  `Uncaught (in promise) TypeError: Assignment to constant variable. at pollChat`。
  状态行已提示「✅ 对话改建模完成（应用 3 处改动，场景细节保留）」，但对话气泡
  一直停在「处理中」，模型的回复与建模结果图都不显示。
- **根因**：`pollChat()` 用 `const changed = …` 声明，随后在 `done` 分支末尾
  `changed = true`（强制重绘气泡）——对 const 赋值。抛出点在 fetch 的
  `try/catch` 之外、又在 `renderChat()` 之前，所以**改动已应用、截图已回传**
  （`/shot` POST 已发出），只是 UI 不重绘；`chatBusyRid` 已在应用改动前清空，
  轮询下一拍自动停掉，不会自愈。
- **修复**（`web/editor.html` `pollChat`）：`const changed` → `let changed`，并
  注释说明必须是 `let`。
- **同类排查**：用 `@babel/parser` 对 `editor.html` 内联脚本做作用域感知的
  const 重新赋值扫描（373 个 const 绑定），确认全文件仅此一处，无同类隐患。
- **验证**：内置无头 Chrome 打开真实 `/editor.html?location_id=999999`，把
  `/editor-chat` 的 fetch 换成桩（不落库、不调模型），真实键入 + Enter 发送。
  修复前复现同一报错、气泡卡「待处理 / 处理中」且无回复无结果图；修复后两轮
  轮询（processing → done）气泡「处理中」→「已完成」、回复与 PNG 结果图正常
  渲染、`/shot` 回传正常、未处理拒绝 0。
- **注意**：已卡住的那条气泡不会补渲染（对话状态只在页面内存里），重新打开
  3D 空间面板后新对话即正常。

### 30.7.28 GLB 场景生图：本镜入画清单 + 3D 场景平面图（2026-12-19）

GLB 唯一权威后，绑定 GLB 的场景没有体块世界，两样东西跟着失效：构图指令
【机位朝向与背景】段算不出入画事实（只剩「布景缺口」）；前端按布景世界渲染的
俯视鸟瞰图几乎空白，只剩人偶名字和机位绿标。处理办法是让这两处也改读 GLB：

- `services/storyboard_spatial/glb_layout.py`：把场景 GLB 解析成「一件物体一个盒」
  （分类 + 成文名；名字里的「左侧 / 右侧」按世界坐标换成「西侧 / 东侧」）。
- `services/storyboard_spatial/frame_list.py`：物体盒 + 本镜机位 → 「本镜入画
  清单」，接进【机位朝向与背景】段。
- `services/storyboard_spatial/plan_figure.py`：同一份物体盒 + 机位 + 人物站位
  → 「3D 场景平面图」（PNG，内容寻址落在 `upload/three_plan/`），生图时顶替
  鸟瞰图位；审查模型对照同一张。

未绑定 GLB 的场景三项都不生效，逐字节保持老行为。规则、常量、实验依据与已知
局限见 `spatial_prompt_design.md` §7。

### 30.7.29 截图链路等待 GLB 环境 + 渲染契约版本（2026-12-19）

- **现象**：GLB 绑定场景的 3D 机位截图、俯视鸟瞰、空间快照只有人偶和空网格，
  没有房间（真机：故事板 9 分镜 147、故事板 14 分镜 1——后者代码完整，含
  `startScene` + `loadEnv` + 3 个 `makeActor` + `setCamera`，与「缺码双保险」
  无关）。根因：`loadEnv` 把 GLB 加载挂在 `ctx.envPending` 异步进行，三条离屏
  链路重放后**同步立即渲染**，永远跑在加载完成的微任务之前；GLB 模板缓存
  命中时同理。只有 3D 预览弹窗 `_awaitEnvGroups` 在等。
- **等待环境**（`spatial_env_glb.js` `awaitEnvGroups(ctx, timeoutMs)`）：三条
  链路（`three_shot_capture.js` `captureShotRef`、`three_topview_capture.js`
  `ensureTopViewUrl` / `ensureShotTopViewUrl` / `ensureOppositeViewUrl`、
  `spatial_snapshot.js` `generateSpatialSnapshotForScene`）重放后、渲染前
  `await awaitEnvGroups(ctx)`。无挂起任务（非 GLB 场景、加载失败）立即返回；
  挂起任务 `allSettled`（单个 reject 不阻断）。
- **超时 fail-open**：等待上限 `ENV_AWAIT_TIMEOUT_MS`（8 秒）。网络卡住时到点
  放行、按缺房间继续渲染——截图链路跑在生图之前的批量 ensure 与一致性审查
  里，不能无限期挂起。超时的帧在 `ctx.envAwaitTimedOut` 置位，调用方把版本字段
  **显式写成 `null`**（机位截图 `three_shot_ref_capture_ver: null`；本镜鸟瞰
  `capture_ver: null`——后端 `JSON_SET` 只增改不删，写 `null` 才能覆盖 DB 旧 ver，
  旧代码用 `delete`/`undefined` 会让 DB 残留旧 `capture_ver` 造成永不重拍），
  下一次前端 ensure 与后端 `is_three_shot_ref_usable` 都判不新鲜，重拍自愈。
- **渲染契约版本 + 配色表版本双门**（让存量错图/旧色截图自愈）：
  - 机位截图：`CAPTURE_VER = 5`（v5：切到后端唯一颜色表 `actor_colors` 染色并记录
    `three_shot_ref_actor_color_hash`；v4 曾是前端自分配色 + 截图回写颜色表），写
    `prompt_json.three_shot_ref_capture_ver`。前端 `shouldRecaptureShotRef` 在
    「强制刷新 / 缺图 / 代码 hash 过期 / `ver !== 5` / 缺 `three_shot_ref_actor_color_hash`
    / 与入参当前 `actorColorsHash` 不等」任一成立时重拍；后端 `is_three_shot_ref_usable`
    独立校验同一组条件（`THREE_SHOT_CAPTURE_VER = 5` + 后端现算的颜色表 `hash`），
    因此无浏览器 CLI/后端审查也不会误用旧色截图，截图与颜色身份行始终同进同退。
  - 本镜鸟瞰：`TOPVIEW_VER = 3`（v3：人偶染色切到后端颜色表），写
    `shot_top_view_image.capture_ver`；前端 `shotTopViewFresh` 与后端
    `build_shot_top_view_item` 都在「url 存在 + 机位一致」之外要求 ver 现行。
  - 重拍时机：成图一致性审查（`shot_conformity.js` `reviewShotConformity`）
    先强制重拍机位截图（`refresh: true`），再对本镜鸟瞰做保鲜
    （`ensureShotTopViewUrl`，ver 过期才重渲，否则复用）——审查输入里的鸟瞰
    取自落库的 `shot_top_view_image`，不在这里 ensure 就一直沿用修复前的旧图
    （2026-12-19 真机：故事板 14 分镜 1 机位截图 12:33 已重拍出房间，鸟瞰仍是
    11:54 的空网格）；单镜生图、单镜手动重拍（`events.js`）同样会重拍。批量
    补图（`auto_missing_images.js`，`refresh: false`）只处理缺图待生成的镜，
    这些镜的旧截图即使 hash 一致也会因 ver 过期重拍一次。
  - **审查路径的鸟瞰保鲜此前从不生效（2026-12-19 晚修复）**：上一条写了审查
    会对本镜鸟瞰保鲜，实际一直静默跳过——`reviewShotConformity` 先
    `String(sceneId)` 再调 `ensureShotTopViewUrl`，而函数内
    `state.scenes.find(item => item.id === sceneId)` 严格相等；接口给的分镜 id
    是数字，字符串永远找不到 → 直接返回空串（应用日志坐实：19:25:15 手动
    审查只上传了机位截图一张，没有第二张，审查用的仍是 11:54 的空网格鸟瞰）。
    生图路径传的是 `current.id`（数字），批量路径传 `scene.id`，都不受影响——
    所以同一故事板里批量重渲过的分镜鸟瞰带房间，手动审查过的分镜一直是旧图。
    修复：三个 ensure 入口（`ensureTopViewUrl` / `ensureShotTopViewUrl` /
    `ensureOppositeViewUrl`）统一改用类型无关的 `findSceneById`（按字符串比较）。
- **验证**：`web/tests/spatial_env_glb.test.js`（`awaitEnvGroups` 5 例：settle
  后返回同一 ctx、reject 不阻断、fail-open 三态、超时放行并置标记、按时
  settle 清旧标记）；`web/tests/three_shot_capture.test.js`（`shouldRecaptureShotRef`
  6 例 + ver 契约 3 例：旧截图重拍写回新 ver、超时帧不落 ver仍判需重拍、
  渲染前确实等待环境）；`web/tests/three_topview_capture.test.js`（ver 门：
  无 ver / 旧 ver 不新鲜，机位一致 + ver 现行才复用；字符串 id 进渲染链路
  回归 + `findSceneById` 数字 / 字符串双形态）。
- **遗留**：location 级鸟瞰（`ensureTopViewUrl`）与空间快照（`spatial_reference_image`）
  只补了等待，没有版本门——修复前渲出的存量图要等各自既有的失效条件（场景
  世界代码变化 / 手动刷新）才重渲。

### 30.7.30 朝向口径统一 + GLB 绑定场景以世界元数据为准（2026-12-19）

- **触发**：用户让排查故事板 14 分镜 14「当前 3D 场景的方位角度是否与 3D
  空间的世界元数据一致」，随后拍板「保持口径一致，以世界元数据为准」。
  排查结论：罗盘口径本身一致（大堂 GLB 墙_北 z=-6 / 墙_东 x=+4 解析出
  north=(0,-1)/east=(1,0)，机位罗盘方位角 236.7°、自北左转 123.3°，与平面
  示意图、预览截图、落库鸟瞰三方对得上）；但查出两类不一致：
  1. **两套角度口径**：`scene_plate_angle_cache.camera_yaw_deg` 与
     `three_code._yaw_deg` 用 atan2(dx, dz)（0=+Z、逆时针），与罗盘
     `compass.azimuth_deg`（0=北=-Z、顺时针）是镜像关系，关系为
     方位角 = (180° − yaw) mod 360。
  2. **旧体块世界当权威**：绑定 GLB 但 `anchor_json` 为空的场景（本机库
     14 个场景里 9 个，含大堂 location 13），`resolve_location_anchors`
     迁移期回退到 `three_scene_code` 体块世界的 setAnchor——体块世界与 GLB
     是两套世界（大堂：体块世界公案在 +Z、GLB 在 -Z，差 180°），
     `reference_yaw=0°` 与默认/对面锚点全是旧世界口径。对面图分桶对大堂
     15 镜全部反向（分镜 1 与照片同向却判偏差 168.8°，分镜 14 差 123°
     却判 56.7°）。当前未影响出图：`SCENE_PLATE_INJECTION_ENABLED=False`
     （2026-12-07 起），实际生图 15 镜带的都是照片顶视图。
- **口径统一**：`camera_yaw_deg` 改为委托 `compass.azimuth_deg`（名称保留，
  导出与 Provider 映射不动），`three_code._yaw_deg` 同；`yaw_delta` 的正值
  语义随之变为「机位在基准顺时针侧（右手边）」，对面图判定只看 |Δ| 不受
  影响；`audit_anchor_constraints` 取 abs，不受影响。存量数据由 alembic
  `no_191_20261219_ref_yaw_compass` 换算：`reference_yaw = (180 − 旧值)
  mod 360`（自反，downgrade 同一条 SQL）+ 列注释同步；`model/location.py`
  CREATE_TABLE_SQL 注释同口径。真机数据只读对账：有 anchor_json 的 5 个
  场景换算值与权威锚点方位角一致（差 <0.2°）。
- **以世界元数据为准**（绑定合法 glb_url 的场景）：
  - `location_anchors.resolve_location_anchors`：只认 `anchor_json`，不回退
    体块世界码；新增行对象 / dict 双形态支持。未绑定 GLB 的存量场景维持
    迁移期回退（命中面收缩到纯体块世界场景）。
  - `scene_plate_angle_service`：没有 `anchor_json` 的 default 锚点即**无
    朝向基准**——`_init_reference_yaw` 不再拿首镜机位猜、`_photo_reference_yaw`
    不沿用库内遗留值（多半是旧体块世界写的），phase1 返回
    `not_needed/no_reference_yaw`；有 opposite 锚点时方位清单经
    `location_world_code` 取世界码（GLB 场景为空 → `no_orientation`
    fail-open），门位登记 `entrances` 对 GLB 场景不再消费。
  - `scene_plate_angle_cache.resolve_scene_plate_override`（生图注入侧）同
    口径：无权威 default 锚点不注入，且不重放体块世界算隔离实体。
  - `three_composition.background_segment_text`：调用方传入已解析的
    `anchors`（dict）时只认它——没有 default 就不注「反打/侧打」，不再回退
    链码 setAnchor；传 None 才回退（迁移期口径不变）。这是现行活跃链路
    （3D 镜视频 prompt 的【机位朝向与背景】派生段）：此前 9 个场景的偏转角
    都是对着旧体块世界锚点算的。
  - 新增 `env_glbs.env_glb_of(location)`：行对象或 dict 的归一 glb_url，
    朝向类消费点判「是否以 GLB 为权威」统一用它。
- **行为变化须知**：无 `anchor_json` 的 GLB 场景从此没有朝向基准——对面图
  不启用（顺带省掉按错基准触发的空场景图生成），视频派生段不再出现偏转角
  提示。宁缺勿错：此前这些场景的偏转角是反的。补齐通道见 §30.7.31
  （锚点生成后，对面图与视频派生段对这些场景恢复可用）。
- **验证**：`tests/services/test_scene_plate_angle_cache.py` 79 例（存量 20 例
  按新口径更新断言；新增 GLB 无锚点无基准、GLB 不重放体块世界/不消费门位、
  注入侧同口径 3 例）、`test_location_anchors.py`（新增 GLB 绑定不回退、dict
  形态 2 例）、`test_background_facts_derived.py`（新增已解析 anchors 无 default
  不回退链码 1 例）；另按新口径更新 `test_location_world_generate.py`（体块
  世界生成写入的 reference_yaw）、`test_scene_plate_prompt.py`（注入侧夹具），
  并补齐 `test_spatial_3d_task_service.py` 里漏收 `anchors` 参数的过期 fake
  （此前 TypeError 被吞、派生段恒为空串）。引用到 yaw / 锚点的 11 个测试文件
  共 282 例通过；`scripts/lint_migration_names.py`（单头）/ `lint_blocking_calls.py` /
  `lint_tool_executor_signature.py` 通过。全量 `tests/services` 本机回归另有 20
  例环境性失败（许可证未启动 `LicenseAccessDenied`、unit 环境连不上 MySQL、
  缺 `config_unit.yml`、过期 fake），失败栈不经过本次改动的函数，未处理。
- **遗留**：`photo_camera_solver.py` 与体块世界生成提示词仍是旧口径
  （+Z=远端=北），只作用于已退役的体块世界生成通道（§9.2.1.1 遗留项）；
  本机库 9 个无锚点 GLB 场景的朝向基准由 §30.7.31 的生成通道补齐。
- **用户操作**：后端重启（auto_migrate 开时 `no_191` 随启动自动执行，否则手跑
  `alembic upgrade head`；换算只跑一次，勿手工重跑 upgrade()）。

### 30.7.31 GLB 场景锚点生成通道（以世界元数据为准，2026-12-19）

- **触发**：§30.7.30 起 GLB 绑定场景只认 `anchor_json`，本机库 14 个场景里
  9 个（含大堂 location 13）没有锚点 → 对面图不启用、视频派生段不出偏转角。
  编辑器自 §30.7.22 起不上送锚点，新建场景同样一直没有锚点。用户回复
  「继续」推进补齐。
- **方案**（`services/storyboard_spatial/glb_anchor_service.py`）：把 GLB 的
  世界元数据 `spatial_json`（房间尺寸 + 家具世界坐标）转成 VL 可读的布局
  清单，按**罗盘俯视坐标**（北=-Z 在上、南=+Z 在下、东=+X 在右、西=-X 在
  左，与 `compass.py` 世界元数据约定、系统俯视鸟瞰同手性）让 VL 看场景照片
  推导照片机位，落到 GLB 坐标：
  - `build_glb_layout_brief(meta)`：房间四面墙坐标 + 家具逐行「位置、
    旋转后的轴对齐占地、高度、离地、贴墙 / 三分区方位注记」；
  - `default`（0° 照片机位）= VL 推导（提示词无「照片从哪边拍」的预设，
    先认照片深处主体 → target 落其位置，拍摄者站在对侧后退）→
    `parse_camera_json` 容错解析 → `sanitize_photo_camera` 几何钳制
    （包围盒只取地面：站位严格在房间内缩 0.5 米范围，高度钳制，视线距离
    下限）；
  - `opposite`（180° 对面机位）= `derive_opposite_anchor` 几何推导（沿
    default 视线推进到内缩房间边缘 / 挡视线物体前 0.35 米，回看 default）；
  - VL 链复用 `photo_camera_solver`：`_solve_photo_camera` 增加可选
    `system_prompt` / `user_text`，新增 `solve_camera_with_prompts` 入口
    （同一组 `PHOTO_CAMERA_*` 超时）。体块世界自己的提示词（+Z=远端=北）
    不动。
- **遮挡码**（`occluder_world_code`）：`derive_opposite_anchor` 的「途中第一面
  高体块前停下」为体块世界的墙段设计，只看 h≥1.2 不看竖直范围。GLB 家具里
  顶面低于眼高的矮柜不挡视线，直接套用会把 180° 机位逼到「退化取远角」分支
  （真机修表铺：1.3 米展示柜 → 对面机位偏到西南角、偏轴 30°）。推对面时传
  遮挡码：竖直范围覆盖 default 眼高（含容差）且高过墙高阈值的物体保留原高，
  其余压成矮块。修表铺修正后对面机位回到轴线（工作台与挂钟墙之间）。
- **生成一次即锁定 + 宁缺勿错**：`anchor_json` 只在为空时写入（已有任一侧
  锚点返回 ready，永不覆盖，与 §30.7.22 同口径）；落库前重读确认仍无锚点
  （并发触发只锁一次）。因为锁定不可改，以下情形**不生成**、留给下次触发：
  VL 失败 / 返回非法、站位落进挡眼高的物体里（`eye_inside_occluder`）、布局
  里一件家具都没有（空房间没有可对的照片主体）。
- **触发点**（2026-12-19 用户定稿「**摆完再首次保存**」：锚点在创建者摆完
  布局后**首次保存**时生成，保存时机由用户掌握；读取场景 3D 空间 / 打开
  3D 面板**不触发**——否则回来接着建模时一打开面板就可能锁到半成品布局。
  编辑器里「生成」本就不落库，只有点「💾 保存场景」才调 `/scene-asset`，
  所以「首次保存」天然是用户的主动动作）：
  | 位置 | 方式 | 权限 |
  | --- | --- | --- |
  | `POST /api/locations/{id}/scene-asset` | **唯一的自动触发点**：保存后仍无锚点 → 后台排程（先清失败退避），响应 `data.anchor_generation` | 仅创建者 |
  | `POST /api/locations/{id}/anchors/generate` | 同步等待，`data.status` = ready / generated / skipped(reason) / failed(reason)，超时 504 | 仅创建者 |
  | `POST /scene/{id}/scene-plate/ensure` | phase1 判 `no_reference_yaw` 时先补锚点，补上后重判一次；补不上按原状态返回 | 分镜 EDIT（与该接口写 reference_yaw / material_caption 同口径） |
  | `GET /api/locations/{id}/spatial` | 不触发，只回报 `anchor_generation`（供面板轮询生成结果） | 任何可读者 |
  `anchor_generation`：ready = 已有锚点；pending = 已排程或正在生成（进程内
  单飞表）；skipped = 没有锚点且不在生成。生成成功后调
  `scene_plate_angle_service.sync_reference_yaw_to_default_anchor` 把朝向基准
  对齐到新 default 锚点（与对面图 ensure 共用这一条规则）。
- **取图不带 user_id**（2026-12-19 晚真机事故「锚点生成失效」）：VL 链的
  `image_url_to_base64` / `resolve_upload_path` 一旦收到 `user_id`，就把可读
  范围限定到该用户的 `upload/workflow/{user_id}` 目录；场景照片在共享目录
  `/upload/location/pic`，首版把触发方的 `user_id` 透传了进去，相对路径照片
  全部报「照片读取失败: 非法的图片路径」——茶寮、库房保存四次都失败，只有
  大堂靠绝对 URL 的远程下载兜底碰巧通过。修复：`solve_glb_photo_camera` /
  `generate_glb_anchors` 不再收 `user_id`（计费归因走 auth_token），与体块
  世界链路同样传 None；公共入口仍接受 `user_id` 仅作调用方统一传参。干跑
  没暴露是因为独立进程里没带 `user_id`，单测没拦住是因为把 VL 链整体打了桩
  ——新增 `test_relative_scene_photo_fetch_ignores_user` 走**真实**取图链路
  （只打桩压缩 / 选模型 / VL 调用），按线上调用形态带 `user_id` 触发。修复后
  只读复现（未落库）：茶寮 24.8 秒、库房 37.2 秒、面馆 14.8 秒、走廊 25.2 秒
  均推导成功。**同款坑一并修复**（仓库里对面图隔离检查、角色外观锚定早已
  各自在调用处改成不传并留有注释）：① `api/storyboard.py` 拆分上提处的体块
  世界照片机位推导（`solve_photo_camera_sync`）此前透传场景归属用户的
  `user_id`，相对路径照片的场景 VL 推导静默失败、default 锚点退回「段首镜
  机位」——只影响未绑定 GLB 的体块世界场景；② 同文件对面图 ensure 的材质
  描述识图（`describe_image(..., purpose='location_material')`）同病：真机上
  只有照片是绝对地址的大堂有 `material_caption`，其余 13 个相对路径场景全无
  （确定性复现：带 `user_id` 报「非法的图片路径」，不带则取图通过）。两处都
  改为 `user_id=None`（图片取自场景行，是可信的服务端资产）。**保留不动**：
  通用识图接口（`POST /api/video-workflow/describe-image`，图片 URL 由用户
  自填、多为用户自己 workflow 目录下的图）继续带 `user_id`——那里是真实的
  用户目录隔离边界。
- **单飞与退避**（进程内）：同一场景同时只跑一个生成任务，排程时同步占位
  （并发的触发不会再排一个任务白打一次 VL）；VL 失败按
  `GLB_ANCHOR_ENSURE_RETRY_SECONDS`（600 秒）退避（显式接口与对面图 ensure
  前置直接调服务，受它保护：一批分镜连续 ensure 时首个失败后其余不再各打
  一次 VL）。场景保存（`/scene-asset`）排程前先清退避：保存可能改了布局，
  应立刻重试。多进程部署下各进程各一份，最坏多推导一次，重读保证只锁一次。
  显式接口整体超时 `GLB_ANCHOR_GENERATE_API_TIMEOUT`（120 秒）。
- **前端**（`location_world_editor.js`）：编辑器保存后（尚无锚点）或面板打开
  时若 `anchor_generation=pending`，每 3 秒轮询 `/spatial`（最多 40 次 ≈
  120 秒，盖住 VL 整链最坏耗时——真机单次 15~37 秒、链路总超时 100 秒）；
  锚点到手即经 `zjt-editor-anchors` 下发 iframe（编辑器重画静态标记）、失效
  3D 缓存并广播 `location-world-changed`；服务端回报不在生成时收手并提示
  「在编辑器里重新保存场景即可重试」，轮询到头仍在生成则提示「仍在生成」。
  决策逻辑 `anchorPollDecision` 纯函数化（vitest）。
- **真机干跑**（只读、不写库；VL = doubao-seed-2-0-lite，单次 13~17 秒）：
  | 场景 | default（eye → target） | opposite |
  | --- | --- | --- |
  | 13 余杭县衙大堂 | (0, 1.6, 2.5) → (0, 1.2, −3.2) 公案桌，方位角 0°（站南侧朝北） | (0, 1.6, −5.5) 贴北墙回看 |
  | 9 周伯修表铺 | (0, 1.6, 1.8) → (0, 1.5, −2.1) 挂钟墙 | (0, 1.6, −1.76) |
  | 6 303室案发现场 | (0, 1.6, 2.4) → (0, 1.2, 0.5) 麻将桌 | (0, 1.6, −2.44) 阳台推拉门前 |
  三个场景方位角都是 0°（站南侧朝北）：编辑器按照片建模时约定「照片深处 =
  北」，属预期，不是 VL 偷懒。
- **验证**：新增 `tests/services/test_glb_anchor_service.py` 47 例（布局清单
  罗盘坐标与方位注记、等价体块代码、遮挡码、对面推导含矮柜不拦回归、
  solve / generate fail-open、真实取图链路不带 user_id 回归、ensure 全部分支、
  单飞 / 失败退避 / 保存清退避即重试 / 排程）、`tests/api/test_location_anchor_generate.py` 25 例（显式接口、
  `/spatial` 只回报状态不排程、`/scene-asset` 保存触发、对面图 ensure 前置）；
  `web/tests/location_world_editor.test.js` 增 3 例（共 29 例通过）。受影响的
  19 个服务 / 接口测试文件回归 402 例：401 通过，1 例
  `test_scene_plate_batch.py` 为单测环境连不上 MySQL 的环境性失败（用户查询
  处抛连接拒绝，栈不经过本次改动的函数）。`lint_migration_names` /
  `lint_blocking_calls` / `lint_tool_executor_signature` / `lint_frontend_xss`
  通过。
- **注意与遗留**：
  - 锚点生成后布局再改，锚点不跟着变（与编辑器锚点「生成后锁定」同口径）；
    没有「重新生成」入口——用户明确「其他的先不动」，暂不提供。
  - 新建场景：摆完布局再点首次保存即生成并锁定；保存时布局为空（一件家具
    都没有）不生成，摆完再保存一次即可。
  - 存量 9 个无锚点场景在后端重启后**不会自动补齐**（读取不触发）：由创建者
    在编辑器里各保存一次，或调显式接口；给这些场景的分镜生图时，对面图
    ensure 也会自动补。补齐前它们仍无朝向基准（§30.7.30 的宁缺勿错行为
    不变）。

### 30.7.32 3D 空间面板：关闭前未保存提醒 + 0° 照片视角覆盖范围（2026-12-23）

用户定稿两件事（3D 空间编辑弹窗）：① 已生成/修改场景但没点保存就关弹窗时要
提醒；② 3D 空间里要能看到场景照片对应的视角覆盖范围。实现全在前端
（`web/editor.html` 编辑器 + `web/js/storyboard/location_world_editor.js` 宿主
+ `web/css/location_world_editor.css` 确认框样式 + `lwe_*` i18n 键），后端零改动。

**未保存提醒（保存 / 不保存 / 取消）**

- 覆盖**所有**改场景内容的操作：✨生成 / 重新生成、对话改建模（modify 与新建
  两条分支）、手动增删复制、四方向旋转、拖拽/旋转/缩放（gizmo `objectChange`）、
  大纲可见性、属性面板（名称/颜色/自发光/位置/旋转/缩放）、导入 GLB。只读查看
  不置标记（不能保存，问了也没用）。
- 编辑器侧：`markSceneDirty()` 置标记并向宿主上报 `zjt-editor-dirty`；保存成功
  `clearSceneDirty(version)` 清标记——**保存期间又有改动**（版本号变了）则不清，
  仍是未保存状态；前置校验没过（缺 location_id / 只读 / 空场景）、导出失败、
  落库失败一律回 `zjt-editor-save-failed`（带原因）；保存进行中重复请求不重复发。
- 宿主侧：`requestClose()`（✕ / 遮罩 / Esc 三个入口共用）改为异步——先发
  `zjt-editor-query-dirty`，等 `zjt-editor-dirty-state`（800ms 超时；超时时按
  编辑器最近一次上报兜底，曾报过 dirty 就当作有未保存，宁可多问一次也不静默丢
  改动）；`dirty && canSave` 才弹确认框。**保存** → `zjt-editor-save-request`
  （复用编辑器「💾 保存场景」同一条落库路径），等 `zjt-editor-saved` 才真正
  关闭；`zjt-editor-save-failed` 或 90 秒超时 → 弹窗保持打开并在状态行提示。
  **不保存** → 直接关。**取消** / 确认框开着时按 Esc → 保持打开。关闭流程进行中
  忽略重复触发；任何一步回来会话已换（弹窗被别处关掉）即收手；
  `closeLocationWorldEditor()` 仍是同步函数（外部直接调用行为不变）。

**0° 照片视角覆盖范围（半透明视锥体 + 地面覆盖扇形）**

- 只画 0°（default）照片机位；180° 保持现有球 + 连线。
- 画幅：宿主打开面板时读场景照片 `reference_image`（0° 锚点即由它推导）的
  `naturalWidth/naturalHeight` 下发（随 `zjt-editor-auth`，照片尺寸迟到时走
  `zjt-editor-photo-aspect`）；读不到尺寸时编辑器按 16:9 兜底。
- fov 口径与下游一致：three.js 的 fov 是**垂直**视场角，水平半视场正切 =
  `tan(fov/2) × 画幅宽高比`（`three_axis.py` / `frame_list.py` 同式）。
- 几何：视锥（4 个侧面半空间 + 过 eye 的近平面）按 Sutherland–Hodgman 裁剪到
  房间包围盒 `Box3.setFromObject(modelRoot)`——四个侧面 + 四面墙/顶上的落点面
  （内缩 1cm 防共面闪烁）+ 地面覆盖扇形（视锥 ∩ 可见地面；可见地面用 9 根自上
  而下的射线取最低命中面，避开 5cm 地板厚度把扇形埋在板内，画在地面上方 1.2cm）。
  「延伸到房间边界」即此裁剪：机位平视时地面扇形从下缘射线落地点开始、一直到墙。
- 渲染：体积半透明（0.10）+ 被墙/家具挡住的部分留一层不做深度测试的极淡轮廓
  （0.04）+ 轮廓线（0.55）+ 地面扇形更亮（0.30）+ 扇形描边。挂在 `anchorRoot`
  下：不随 GLB 导出、`pick()` 打不到；重画前释放旧几何体。
- 重画时机：锚点变化、画幅下发、GLB 载入完成、生成/导入/对话改建模完成；拖拽类
  改动由渲染循环按 300ms 节流重画（房间包围盒变了才需要）。

**验证**

- `web/tests/location_world_editor.test.js` 增 8 例（照片宽高比、照片地址、关闭
  决策、保存回执判定）、`web/tests/location_world_editor_session.test.js` 增 7 例
  （无改动直接关 / 取消 / 不保存 / 保存等回执才关 / 保存失败保持打开 / 确认框 Esc /
  查询超时兜底）；两份共 46 例通过。
- 真机（内置浏览器，真实宿主脚本 + 真实编辑器 iframe，临时验收页已删除）：4:3
  假照片 → 编辑器拿到 4:3 画幅（非 16:9 兜底）并渲染出视锥 + 地面扇形；点 ✕ 弹
  「保存 / 不保存 / 取消」；取消保持打开、不保存直接关、保存失败保持打开并提示
  原因、保存成功才关闭且未保存标记清除；控制台无告警。
- 四项 lint（migration / blocking / tool_executor_signature / frontend_xss）通过。

**注意与遗留**

- 覆盖范围是**几何示意**：按锚点机位 + 画幅 + 房间包围盒算，不含家具遮挡（被家具
  挡住的部分仍画在范围内）。
- 照片尺寸读不到（无照片 / 加载失败 / 8 秒超时）时按 16:9 画，不是照片真实画幅。
- 面板打开期间场景照片被替换不会重新下发画幅（锚点同样锁定，不重算）。

### 30.7.34 没有 3D 空间时的画布空状态（2026-12-23）

用户反馈：场景还没有 3D 空间时，打开 3D 空间面板只有一片黑色空白，找不到创建入口。
定稿：**画布中央空状态**放一个「✨ 生成 3D 空间」大按钮；**只读查看不显示**。

- **显示条件**（`editor.html` 的 `refreshEmptyState()`）：有 `location_id` + 非只读 + 未绑 GLB
  （`?glb=` 为空）+ 画布里一个物体都没有 + 不在生成中。绑了 GLB 却加载失败、用户自己
  把场景清空，都不算「没有 3D 空间」，不显示（状态条已有提示）。
- **行为**：按钮与左侧面板的「✨ 生成 3D 场景」同一条路径（`generateScene(false)` →
  `POST /scene-spec` → `buildSceneFromSpec`）；生成中由 `#genOverlay` 浮层盖住并收起按钮，
  生成失败后场景仍空、按钮自动回来可直接重试，生成成功后场景非空、按钮自动收起。
- **刷新时机**：`renderOutliner()`（增/删/复制/清空/生成/对话改建模都会走）、`emptyScene()`、
  导入 GLB、`generateScene()` 开始与结束。容器 `pointer-events:none`、只有按钮可点，
  不挡拖拽转视角。
- **位置**：卡片在右侧视角按钮列（方位指示器 / 初始视角 / 摄像机 / X 光，占右侧 104px）以左的
  空白区居中，窄视口自动收窄，不压按钮（弹窗内画布只有约 568px 宽，单纯居中会压住按钮）。
- **只读查看**（`readonly=1`，「🌍 查看 3D 空间」入口）保持不显示：只读不能生成也不能保存。
- **验证**：`web/tests/editor_empty_state.test.js` 源码不变量（位置在画布、只读不显示、
  未绑 GLB 且空场景才显示、按钮走生成、各变更点刷新）。

