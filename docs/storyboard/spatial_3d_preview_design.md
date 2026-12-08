# 分镜 3D 空间：LLM 直出 three.js 代码方案（v2，现行）

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约、预览、手动编辑与普通生图，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。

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
| `makeActor(name,x,z,{facing,pose})` | helper | 角色站位人偶；facing 度（0=+Z，90=+X）。`pose` 是身体高度相对站姿的比例：站着 `1`，蹲着约 `0.62`，坐着约 `0.55`。预览按这个数摆人偶，不从画面文字猜蹲或坐。旧代码里的 `蹲` / `坐` 仍能用 |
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
- **侧栏**：空间对象清单（站位坐标）+ 本镜 three.js 代码（`escapeHtml` 转义
  展示）+ 序列信息（首镜/基于第 X 镜累计重放 N 段）+ 诊断（含代码执行异常）。
  道具按 `options.id` 登记，没有 id 时用显示名。侧栏显示名字；id 与名字不同时把 id 附在后面，两件同名道具不会叠成一件。悬停提示仍只显示名字。
- **手里的道具**：`makeProp` / `moveProp` 写了 `hold: '角色名', hand: 'right'|'left'` 时，重放结束后把该道具的中心放到这只手的掌心（GLB 人偶先把该侧手臂摆到身前，再用手骨的实测位置；没有手骨时按 `pose` 数字选回退掌心（约 0.62 弯膝、约 0.55 坐下、1 站立；旧的蹲/坐写法仍换算成同样的高度））。代码里的 y 不再叠加上去。画面描述里的「握着 / 拿着」不会自动变成手持，必须由模型写 `hold`。后续镜 `moveProp` 不带 `hold` 表示放下。尖端要碰到另一件道具时，由模型在 `makeProp` / `moveProp` 写 `aim: '目标道具 id'`。预览只认这个 id，把尖端贴到那件道具表面，杆身从手指向它，不从画面文字猜动词。没写 `aim` 就不转向。预览不会把道具从角色身后搬到面前：角色能看见、膝上搁着或被杖尖抵住的道具，必须由 `three_scene_code` 摆在 `facing` 的前方（水平前方 `(sin(facing°), cos(facing°))`，约 0.25～0.55 米）。放到朝向反方向就是屁股后面，禁止。画面左/右相对镜头，不能为了凑画面左右把道具甩到身后。蹲姿膝上的道具要露在膝盖上方或小腿前方，不能放在胯下或两腿之间，否则会被角色自己的腿挡住。已经在脸前方的道具，预览不再把它拉向身体中心。这次外推按真实几何判定：只有道具的渲染几何与人偶相交（道具中心落在人偶盒内，或 25% 以上体积相交）才外推；布景世界的固定件（墙上的通知/标牌、吊灯）不参与（§26）。接口没返回 `scene_desc` 时，用当前故事板里该镜的画面描述补上。
- 交互与生命周期同第一期：轨道旋转/平移/缩放、←/→ 切镜、关闭时完整 dispose。
  只点标题栏 × 关闭。点周围遮罩，或在画面里按下后把指针拖出弹框再松开，都不关闭。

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
    {moves:[{name,kind,x,z,facing?,y?}], camera?, reason}
    相对语义（左/右/靠近）由 LLM 用清单坐标 + 当前机位投影换算成绝对坐标
  → 确定性校验：实体白名单（只许动清单内实体，防 LLM 发明新实体）、
    坐标 clamp ±30m、道具 y∈[0,3]、facing 归一 0~360、moves ≤ 8；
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

### 9.2.1.1 弹窗内选模型 + 陈旧模型判失效（2026-12-07）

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

顶栏「返回初始」在「生成参考图」左侧，只对 three.js 代码分镜显示。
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

### 11.1 问题与决策

效果模式 LLM 直出的 `setCamera` 曾经经常过近。早期用景别词
（特写、近景、中景、全景、远景）和背位说法去改写机位，会把模型已经写好的
焦点换成固定的身体高度，道具特写也会被拉到人头上。这个改写已经去掉。

1. **提示词**：`THREE_SCENE_CODE_REQUIREMENTS` 告诉模型自己写 `setCamera`。
   焦点对准这一镜真正要拍的东西，环位相对脸来摆。预览不扫描这些词。
2. **读取侧**（`services/storyboard_spatial/three_framing.py`）：
   `repair_code_sequence` 只修站位碰撞，不改 `setCamera`。
   `repair_framing_sequence` 仍按景别 band 计算修正机位，但**只在拆分落库前**
   把结果写回 `three_scene_code`。预览、生图构图指令、描述校对都读落库机位。

### 11.2 取景几何界定

- **身高按预览人偶实际渲染值 1.75m**（`spatial_mannequin_glb.js` 归一化，
  `makeActor` 无身高参数，所有角色渲染同高）：守卫保证「渲染出来的主体」
  完整，与渲染自洽。真实成片景别走 shot_type 文字提示词、不消费
  setCamera，不受影响。角色身高差异（小孩按 h 缩小人偶）属后续契约扩展
  （makeActor `{h}` 三端同步：prompt 契约 / 前端沙箱 / 守卫区间按 h 缩放）。
- **修复距离不写死**：由「区间高度 + 角色水平分布 + fov + 画幅」经视锥
  投影公式反推最小距离。
- 景别词只在拆分落库前驱动 `repair_framing_sequence` 改写机位。落库之后，
  预览、生图构图指令、描述校对都读落库 `setCamera`，不再按景别重摆。

### 11.3 修复算法（`repair_camera_framing`）

视锥覆盖检查与前端 `cameraSeesActors` 同一投影数学（相机基 + tan 半角），
采样点为必须入画角色的「(x±0.35, y0/y1, z)」四角，安全边 12%。不满足时：
1. 某**整个角色**区间采样点全部出画 → 焦点水平对准角色质心（局部出画
   不触发，保留原构图）；
2. 焦点高度对准景别区间中心；
`repair_code_sequence` 只做站位碰撞，不改 `setCamera`，也不按「背影 / 背对」
把机位从背后转到面前。`repair_camera_framing` / `repair_framing_sequence`
仍按景别 band 计算修正。唯一把修正写回代码的挂点是拆分落库前。预览把
`framing_repaired` 诊断挂到响应上，不改响应里的 `setCamera`。

### 11.4 挂点

> **2026-11-21 取景下限不变量与「0 人可见」救援（scene_3d_world_binding_
> design.md P0-B/P1-D/P1-E）**：
> - **新口径纯函数** `three_framing.visible_actor_count(camera, positions,
>   aspect)`：每角色躯干代表点 `(x, 1.1, z)` 单点、无余量（tan=tan(fov/2)、
>   tan_h=tan×aspect）、近深复用 `FRAMING_MIN_DEPTH`——与前端
>   `cameraSeesActors`（spatial_camera_edit.js:211）同公式，两侧同步义务同
>   `_frustum_tans` 镜像惯例。与「完整入画」（band 四角 + 1.12 余量）是两个
>   口径，只服务不变量与诊断，不改 band 修复几何。
> - **救援语义**（既有拍板全部不动）：OTS 整镜跳过分支与「全员贴机位」
>   分支前先探可见数——≥1 维持现状；==0 进救援：贴肩者（<0.8m）从 band
>   名单剔除，剩余（或全员）走 aimed+后退，**景别上限 SHOT_TYPE_MAX_DIST
>   触顶后不停止**，继续放宽后退直到躯干可见或 `FRAMING_MAX_EYE_DIST`(28m)；
>   退满仍 0 → target 对准最近角色重探一轮；仍 0 → error 诊断。
>   取舍记录：宁破坏贴肩构图不出空景（`test_ots_all_foreground_fail_open`
>   预期已翻转为 changed=True）；部分覆盖保留、OTS 豁免（躯干可见时）、
>   screen_side 0.35m 口径、「非空则复用」全部不变；真实成片景别走
>   shot_type 文字提示词、不消费 setCamera，放宽后退不影响成片。
> - **发布整链终检**：`step_publish` 在分解显式执行后、落库前对 final_result
>   （真实落库链）全链重放 `repair_code_sequence + repair_framing_sequence`
>   （幂等、零 LLM）——预览/守卫当年验证的链与发布落库链（裁镜后）在此
>   对齐。
> - **诊断码清单**（随分解/发布经 `prompt_json['location_diagnostics']` 落库
>   + logger.info，预览诊断面板自动可达）：
>   | 码 | 级别 | 含义 |
>   | --- | --- | --- |
>   | `framing_visibility_relaxed` | warning | 景别上限触顶后画面内无角色，放宽后退保证主体可见（2026-11-25 起到墙时带「(已到墙体)」） |
>   | `framing_embedded_actor_pushed` | warning | 2026-11-28 新增：镜头嵌入人物（角色距机位 <0.35m），已推离到 0.75m 前景位，请到 3D 编辑器核对构图 |
>   | `framing_rescue_retargeted` | warning | 2026-11-25 新增：场景范围内无法同框，机位改为只拍离原焦点最近的一名角色，其余在画外 |
>   | `framing_visibility_rescued` | warning | 2026-11-25 新增：只把焦点对准角色质心就有人完整入画，机位未后退 |
>   | `framing_no_actor_in_frame` | error | 救援到墙/退满仍无任何必须入画角色完整入画（文案点明是否被墙体挡住） |
>   | `location_stage_conflict` | error | world 已存在而段首镜仍写 makeStage（LLM 违约重摆布景，剥离照旧） |
>   | `location_actor_out_of_bounds` | warning | 站位超出 world_bounds 内缩 0.2m |
>   | `location_camera_outside_world` | warning | 机位 eye 超出地面 bounds 外扩 0.5m（穿墙机位）。**注意**：该诊断在发布终检之前算，终检改过的机位不重算（2026-11-25 未改，见 scene_3d_world_binding_design.md §2.2.1 末） |
>   | `desc_facing_back_conflict` | warning | 2026-11-28 新增：描述要拍某角色的脸/表情但机位在其背后约180°（只能拍到后脑），成图会与 3D 相反；应把机位绕到该角色脸前或按叙事转身（§21） |
>   | `axis_crossing` | warning | 2026-12-08 新增：与上一镜越轴（相机分居轴线两侧），且自动镜像修复被拒；应把机位移到上一镜同侧（§27） |
>   | `axis_repaired` | info | 2026-12-08 新增：检出越轴并已把机位关于轴线镜像到上一镜同侧（§27） |
>   | `axis_jump_cut_risk` | warning | 2026-12-08 新增：越轴已修复，但与上一镜机位方位角仍 <30°，有同机位跳切风险（§27） |
>   | `prop_build_reinstated` | info | 被裁镜丢失的 makeProp 定义已从段检查点回收注入 |
>   | `collision_actor_in_stage` | warning | 站立角色嵌 makeStage 家具体块（§12.6 体块碰撞，2026-11-21） |
>   加既有 `location_world_created` / `location_world_reused(_drift)` /
>   `location_anchor_from_photo` / `entrance_missing` 等。
>
> **2026-11-25 后退限位与入画口径统一（真机故事板18 分镜4/5 机位被推出房间，
> 详见 scene_3d_world_binding_design.md §2.2.1）**：
> - **后退不出房间**：主路径拉远与救援共用 `retreat_limit_dist`——沿视线水平
>   反方向后退，射线遇到挡视线的布景体块（墙/高柜，按竖直区间与视线高度带
>   是否相交判）即停在其内侧 0.1m；限位不低于起始距离（模型原本写在墙外的
>   机位只许停、不往前挪）。体块由 `item['stage_blocks']` 提供：拆分侧
>   `_attach_stage_blocks_to_items`，预览侧 `_repair_preview_framing_chain` 自
>   本次起传入段头 world 的体块（两侧诊断同口径）；拿不到体块 = 不限制。
> - **一把尺子** `covered_actor_count`（band 完整入画的角色数）：主路径
>   「部分覆盖保留」与救援停止条件同读；进救援的条件 = 躯干可见数为 0
>   **且** 完整入画数为 0（紧特写只拍到头肩不再被拉远）。过远推进每一步
>   都必须仍全员完整入画（真实画框口径），否则停。守卫对同一输入幂等。

| 挂点 | 位置 | 画幅来源 | 说明 |
| --- | --- | --- | --- |
| 拆分落库（唯一改写机位） | `script_split_engine._repair_three_scene_framing`（实体 ID 改写、道具 id 锁定之后） | `workflow_ratio`（generate-from-script 注入 request_config → `_build_segment_context.three_code_aspect`；直连拆分缺省按 9:16 保守） | 落库前 `repair_framing_sequence` 改写 `setCamera`。坏机位在用户看到 3D 之前修好。跨段继承首镜用 `previous_three_scene_code` 播种 |
| 预览诊断 | `get_storyboard_spatial_previews` → `_repair_preview_framing_chain` | `storyboard.workflow_ratio` | 站位碰撞仍就地修响应（**不动库**、不改 `setCamera`）。景别守卫照算，只把 `framing_repaired` 等诊断写入响应，不改写 `three_scene.code` |
| 生图构图指令 | `storyboard_agent_cli_service.scene_context` | `workflow_ratio` 只用于 `tan_h` | 不调用守卫。`build_directive_for_scene` 的机位是落库 `three_scene_code`。`tan_h` 是投影归一化，不是机位改写 |
| 描述校对 | `llm/desc_side_reconciler._collect_desc_shots` | 段 `three_code_aspect` 只用于 `tan_h` | 不调用守卫。投影与生图指令同一落库机位 |
| 导演台转换 | `storyboard_conversion._repair_scene_three_framing` | `storyboard.workflow_ratio` | 只跑 `repair_code_sequence` 修站位碰撞，不改 `setCamera`，不落库 |

`workflow_ratio` 进 generate-from-script 的 request_config（即 active_key）：
改画幅即视为新生成意图，幂等键语义正确。

> **2026-11-28 镜头嵌入人物：OTS 豁免的下限（板23 分镜3）**：
> 豁免的前提是「贴机位角色只占画面边缘的前景肩膀」；角色贴到镜头上
> （< `FRAMING_OTS_EMBEDDED_DIST`(0.35m)，真机 0.21m，人偶占满 3D 截图）
> 时前提不成立，跳过守卫等于把「镜头怼进身体」原样落库。`repair_framing_sequence`
> 在 OTS 判定前先把嵌入角色沿「机位→角色」方向推离到 `FRAMING_OTS_PUSH_DIST`
> (0.75m，严格留在 OTS 带内 → 下一轮幂等跳过)；推后若仍在视轴中央
> （|x_norm| < 0.75）再横向挪到画缘成前景肩膀。写回形态与碰撞守卫同
> （增量 `moveActor`），朝向/姿态不动，方向退化 fail-open。
> 配套两处口径：①构图指令 `screen_side` 贴机位带（前方 ≤0.3m）只认实体
> 中心是否压到视轴——压上改判新档 `SIDE_NEAR_LENS`「镜头正前方（贴脸遮挡画面）」，
> 横向已离开视锥的贴脸实体（从镜头旁经过）仍判画面外；后续修订（板24 分镜5）
> 又把一般横向出画从「固定人宽近侧边缘」改为中心点兜底 + 截图链路真实网格
> 实测覆盖，避免把取景安全余量当成人体轮廓；②3D 回看补丁落地前校验「镜头嵌入人物」：
> 角色坐标距机位 <0.35m 或机位补丁贴进任意在场角色 <0.35m → 该条拒收
> （fail-open，其余照常），system prompt 同步写明会被拒收（§14.3）。
> 测试：`test_embedded_actor_is_pushed_off_the_lens`（含幂等）、
> `test_embedded_on_axis_actor_is_nudged_to_frame_edge`、
> `test_screen_side_near_lens_axis_vs_off_axis`、
> `test_directive_near_lens_phrase_not_marked_offscreen`、
> `test_review_patch_rejects_actor_landed_on_lens`、
> `test_review_patch_rejects_camera_landed_on_actor`。

### 11.5 测试与验证

- `tests/services/test_storyboard_spatial_three_framing.py`：景别提取/
  画幅换算、链解析 fail-open、setCamera 改写、真实素材回归（task 9 竖屏
  原始机位 → 修复后覆盖达标）、幂等、跨段播种、名字匹配回退、提示词新
  正例零改动。
- task 9 全量离线验证：19/19 镜修复后景别区间完整入画、无触顶、幂等。
- 已知边界：双人近景在竖屏下几何上需要 ~5m（水平 1.3m 间距 + 头肩宽度），
  守卫按「主体完整」优先拉远，成片景别感由提示词距离参考引导 LLM 前置
  校正（人物站位摆近或改用中景）。

## 12. 站位碰撞守卫（第六期，2026-11-02）

### 12.1 问题与决策

LLM 直出的 `three_scene_code` 会把两个角色站位写到几乎重合（storyboard 4
真实素材：分镜8 起潘西·帕金森与德拉科站位 0.10m，预览人偶含手臂半宽
0.35m，两偶完全穿模且持续多镜）。与景别取景守卫（§11）同构，新增服务端
确定性守卫 `services/storyboard_spatial/three_collision.py`（纯函数无 IO），
并串接进 `three_framing.repair_code_sequence` 主循环——取景守卫的三挂点
（拆分落库 / 预览接口兜底 / 导演台转换）自动全部生效，零新挂点。

**守卫顺序**：先修站位碰撞，再按修复后的站位校验机位取景（取景几何必须
消费修复后位置，否则把已推开的角色当仍在原位而过度拉远）。

### 12.2 几何界定（按预览实际渲染取值）

| 参数 | 值 | 依据 |
| --- | --- | --- |
| 人-人碰撞阈值 | 中心距 < 0.65m | 人偶半宽 0.35m×2=0.70，留 5cm 紧贴余量 |
| 推开目标 | 0.70m | 肩并肩不穿模 |
| 人-道具嵌身提示 | < 0.12m | 按道具中心距。缺省外形是半径 0.16m 球，rod/box 不改变这条距离判断 |
| 体块（makeStage） | **站立角色参与**（2026-11-21 演进，见 §12.6；坐姿豁免 + y 区间预筛 + 贴地薄块豁免） | 原拍板「不参与」（容器语义）由用户指令「避免物体出现碰撞」更新，案例=故事板16 分镜1 站立进长凳 |

**人-道具不做自动修复**：手持/拿起是合法贴身语义（真实素材魔杖@哈利
0.16m 就是「手捏魔杖」），与穿模在坐标上不可分，只出 warning 提示
（`collision_prop_embedded`，链内同 (道具, 角色) 对只报一次），交用户判断。

### 12.3 修复算法（`plan_push_apart` / `repair_collision_step`）

1. 链重放（与前端沙箱同语义），每镜结束检测链状态中全部碰撞对（按距离
   升序，最严重先修）；
2. mover 选择：只有一方是本镜 `makeActor/moveActor` 触及的 → 移动该方
   （贴上去的是本镜剧情动作，微调其落点）；双方都触及（首镜双人写太近）
   或都不触及（seed 上游带入）→ 沿连线对半推开；
3. 改写：touched 角色改写其在本镜最后一次调用参数（`rewrite_actor_call`，
   归一化名 + 互相包含匹配，镜像 `match_actor_names`）；无调用点（链存量/
   seed 带入）→ 在最后一个 `setCamera` 前插入增量 `moveActor` 行；
4. 迭代 ≤3 轮解连锁碰撞（推开后压到第三方）；耗尽仍有残余出
   `collision_unresolved` 提示人工处理；
5. 修复位置写回链状态：同镜取景按修复后站位校验，后续镜继承修复结果
   （不重复修复）；诊断 `collision_actors_repaired` 汇总各对间距变化。
6. 2026-11-21 增补：体块守卫（站立角色嵌家具）在**人-人修复之前**先跑
   （家具是物理落位前提），人-人推开后**再重查一轮体块**（推开方向可能
   把站立角色压回家具），返回值合并顺序=执行顺序（同人以最后一次触碰
   为准，防止链状态 update 把正确位置覆写回旧值）。

诊断 code：`collision_actors_repaired` / `collision_prop_embedded` /
`collision_prop_relocated` / `collision_unresolved` /
`collision_actor_in_stage`（§12.6 新增，均 warning，前端诊断列表通用
渲染，无前端改动）。

### 12.4 提示词配套

`llm/script_parser.py` `THREE_SCENE_CODE_REQUIREMENTS` 第 8 条站位间距
硬规则：两角色站位水平距离 ≥0.8m（对谈 1.2~2m，严禁 <0.65m）。手里的道具
写 `hold` / `hand`，由预览放到掌心，不要再写成脚边 0.3~0.5m 的地面点。
没写 `hold` 的道具（膝上、桌面、地面）不得与角色站位重合，并放在该角色
脸朝向的前方。第 9 条写明朝向：水平前方是 `(sin(facing°), cos(facing°))`，
角色正在看、膝上搁着或杖尖抵住的道具必须在这个方向前方 0.25～0.55 米，
禁止放到背后。正例里哈利 `facing: 0`（看向 +Z），南瓜在站位点前方约 0.4 米。
第 10 条是镜头语言：机位 = 景别 × 垂直角度 × 水平环位。环位相对脸，
0° 在脸的正前方，45° 前侧 3/4 适合讲情节，180° 背位能看见后脑。
预览不扫描这些词，机位以模型写的 `setCamera` 为准。正例里的 `setCamera` 都落在脸的前方。
2026-11-21 第 8 条**追加**（不改既有文案）：站立角色不穿家具——pose 为 1
或未写（默认站立）的角色站位禁止落在任何 makeStage 家具体块范围内
（长凳/椅/柜/桌等），与体块边缘至少留人偶半宽 0.35 米；只有坐/蹲（pose<1）
才允许把站位写进坐具（凳/椅/沙发/床）范围；写进家具会被守卫自动挪出并
产生返工。

### 12.5 测试与验证

- `tests/services/test_storyboard_spatial_collision.py`：解析（含 color
  十六进制不污染、fail-open）、改写（末次调用、facing 保留、setCamera
  不受影响、归一化名匹配）、推开策略（单方/对半/连锁/无解保底）、手持
  道具不误伤、道具提示链内去重、startScene 重置、与取景守卫串接顺序、
  seed 播种。40/40 通过（含原取景守卫 21 用例无回归）。
- 真实数据（storyboard 4，19 镜 9:16）：分镜8 潘西~德拉科 0.10m→0.71m
  （首现修复，分镜9~14 链继承不再报）、分镜15/16 哈利~德拉科 0.64m→0.71m；
  魔杖@哈利 0.16m 全程未误伤；取景守卫 18/19 镜修复不受影响；修复仅体现
  在接口响应，DB 逐字节无写。UI 弹窗角标「提示 3」、画中画人偶明显分开。
- `tests/services/test_storyboard_spatial_collision.py`：解析（含 color
  十六进制不污染、fail-open）、改写（末次调用、facing 保留、setCamera
  不受影响、归一化名匹配）、推开策略（单方/对半/连锁/无解保底）、手持
  道具不误伤、道具提示链内去重、startScene 重置、与取景守卫串接顺序、
  seed 播种、体块碰撞（§12.6：本案回归夹具/坐姿豁免/y 区间豁免/地面
  豁免/连锁推出/无解保底/写回形态/预览只诊断/零回归门）。31/31 通过
  （含原 22 用例无回归）。
- 真实数据（storyboard 4，19 镜 9:16）：分镜8 潘西~德拉科 0.10m→0.71m
  （首现修复，分镜9~14 链继承不再报）、分镜15/16 哈利~德拉科 0.64m→0.71m；
  魔杖@哈利 0.16m 全程未误伤；取景守卫 18/19 镜修复不受影响；修复仅体现
  在接口响应，DB 逐字节无写。UI 弹窗角标「提示 3」、画中画人偶明显分开。
- 已知边界：人-道具手持语义不可判（守卫不自动修）；站位无解挤在 <1.3m
  间隙时保留部分推开并提示人工调整；体块碰撞见 §12.6（坐姿豁免是
  宁漏勿误伤的硬边界，楼梯/车内容器语义靠 y 区间与贴地豁免放行，
  仍误伤时按真机实测微调豁免线）。

### 12.6 体块碰撞演进（2026-11-21，站立角色不穿家具）

**拍板更新**：原「体块（makeStage）不参与碰撞」（容器语义：车内/楼梯
站位必然嵌在体块里）由用户指令「避免物体出现碰撞」更新为**站立角色 vs
体块参与碰撞**。实锤案例：故事板16（world 3 第1集）scene 800 分镜1，
`makeActor('李卫国', 0.4, -0.5, {pose: 1})` 站位中心落在长凳
`makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45})` 盒内（x∈[-0.1,0.7]、
z∈[-0.9,1.7]），1.75m 站立人偶下半身插进 0.45m 凳体——「脚在椅子里」。
**关键对照**：分镜2/3 `moveActor('李卫国', 0.4, 0.3, {pose: 0.55})` 坐
同一条长凳是合法语义（坐着换衣服），任何「一刀切禁止站位进体块」的
口径都会把坐姿镜改坏——这是本演进的最高设计约束。

**判定口径**（按序短路，全部 fail-open；`three_collision.py` 模块内
常量）：

1. **坐姿豁免（硬边界）**：pose < 1（坐/蹲）豁免全部体块 XZ 判定——
   「坐在上面」与「嵌进去」在只有 XZ 盒的几何里不可分，第一期宁漏勿
   误伤。站立判定 = pose ≥ 1 **或链上无 pose 记录**（未写按站立渲染，
   与前端沙箱 makeActor 缺省同口径；姿态链经 `apply_actor_pose_events`
   增量维护，`repair_code_sequence` 逐镜重放，moveActor 不带 pose 沿用）。
2. **y 区间预筛**：体块 y 区间 `[y, y+h]` 与人偶区间 `[0, 1.75×pose]`
   不相交 → 豁免。顶灯（y 2.78）、窗（y 1.75 起）、门楣（y 2.5）自动
   豁免，不需要名字黑名单。
3. **贴地薄块豁免**：`h ≤ 0.15 且 y ≤ 0.15`（`STAGE_GROUND_MAX_H/Y`）
   ——地面（本案 h=0.06、4.2×6 全屋）是承载面不是碰撞物；豁免线取
   0.15 覆盖本案地面 0.06 与常见地台 0.1~0.15，太高会把矮垫/地垫当
   碰撞物，可按真机实测微调。
4. **站立判定**：站位**中心点**落在体块 XZ 盒内 → 碰撞。中心嵌入=
   明显穿模，边缘接触=贴靠合法（不用半宽外扩，避免误伤贴靠构图）。
5. **推出修复**：沿「体块中心→站位点」方向推到体外缘 + 人偶半宽余量
   （0.35 = `ACTOR_HALF_WIDTH`）；该方向落进另一体块时改选位移最小的
   可行边（四边轴向候选，落点不嵌任何其他可碰撞体块）；全部受阻
   fail-open 保留主方向，重查迭代 ≤ `COLLISION_MAX_ITERS`，耗尽仍嵌出
   `collision_unresolved`。facing/pose 选项原样保留；房间 bounds 不在
   守卫输入内，「出房间」不判（由 `location_actor_out_of_bounds` 等
   世界一致性诊断兜底）。站位修复后**机位不重摆**：取景守卫
   `repair_framing_sequence` 在碰撞守卫之后跑，既有顺序天然兜底。

**体块解析（C-1）**：`three_code.parse_stage_blocks(code)` 公开函数，
返回每块 `{name, min_x, max_x, min_z, max_z, h, y, w, d}`（名字被
`_args_after_name` 剥掉，此处保留）。h/y 一律**按 options key 读**
（`_stage_option_number`）：LLM 可能换序 `{y: 1.75, h: 0.9}`，旧实现按
`NUM_RE` 位置抓 nums[4]/nums[5] 会把 y 当 h，且 `color 0x9aa0a5` 的
杂散数字同污染——按 key 读一并规避（字符串字面量先清空防键名出现在
串值里）。options 缺失回退位置参数（旧契约兼容）。
`_stage_geometry_from_world` 改为委托它（消费方 world_bounds /
audit_entrance / 墙状块判定自动受益于换序修复）。

**数据流（C-3，挂点顺序重要）**：

| 挂点 | 体块来源 | 说明 |
| --- | --- | --- |
| 发布终检（必做保底） | `step_publish` 分解后每镜 `db_location_id` 已知 → `_load_stage_blocks_by_location`（to_thread 查各 location 的 `three_scene_code` 解析成 `{location_id: [blocks]}` 纯数据）→ `segment_context['location_blocks']` → `_repair_three_scene_framing` 逐镜命中 | 作用于真实落库链（与 P1-C 同挂点），修复写回 final_result 后入库 |
| 段生成守卫（尽力做） | `_attach_stage_blocks_to_items`：链上代码自带 makeStage（首拆段首镜布景，startScene 重置链累积）+ `segment_context['location_worlds']`（重拆场景 P0-A 注入，按镜 location 名对应） | 拿不到传空（fail-open）；发布路径未命中（未资产化场景）同样回落链源 |
| 预览诊断（C-5） | 段头 `world_code`（预览分段 = startScene ∪ location 变更，一段一世界）`parse_stage_blocks` | **只诊断不改坐标**（`stage_diagnose_only=True`）：守卫写回挂点唯一（拆分落库前/发布终检），落库代码是生图构图指令与 3D 所见的唯一真源；legacy 段（无 world_code）跳过 |
| 导演台转换 | 不传体块（缺省空） | 行为与既有版本一致 |

**签名兼容（C-2，最大回归风险面）**：`repair_collision_step` /
`repair_code_sequence` 新增关键字参数 `stage_blocks=()` /
`pose_state=None` / `stage_diagnose_only=False`（缺省全部关闭体块守卫，
既有行为逐字节一致——含人-人推开语义、道具嵌身提示、道具重合偏移）。
导演台转换等未传体块的调用点零影响。

**诊断**：`collision_actor_in_stage`（warning，含角色名/体块名/前后
坐标；预览口径消息为「重拆/发布时守卫会自动挪出」）经既有
`prompt_json['location_diagnostics']` 通道落库 + logger.info，预览诊断
面板自动可达；体块残余未解复用 `collision_unresolved`。

**测试**（`tests/services/test_storyboard_spatial_collision.py` +9、
`tests/services/test_script_split_world_binding.py` +2）：本案回归夹具
（推出到长凳盒外 0.35、facing/pose 保留、诊断出现）、坐姿豁免（同坐标
零改写零诊断）、y 区间豁免（顶灯/门楣盒心）、地面豁免（全屋地面中心）、
连锁推出（柜阵 fail-open 主方向→重查二次推出）、无解保底（5×5 柱阵
迭代耗尽 unresolved）、写回形态（本镜改写调用 / seed 带入 setCamera 前
插入增量行）、预览只诊断（代码与链状态零改动）、零回归门（缺省空对
本案夹具不触发）、发布终检面（12 镜夹具 mock LocationModel，站立嵌
家具镜修复、坐姿镜不变、镜级幂等）。

**遗留与已知边界**：楼梯/车内等容器体块在 y 区间与贴地豁免下仍可能
误伤（单一实心大楼梯块 h>0.15），出现时优先微调豁免线或按体块名加
坐具词扩展豁免（第一期未做名字黑名单，见下）；坐具词（凳|椅|沙发|床）
增强豁免（坐姿仅豁免坐具、非坐具仍判）暂不实施——需先核实坐姿镜在
非坐具体块上的真实分布，避免第二期误伤。

### 12.7 判定升级（2026-12-01，手穿门板案）与存量收敛

**真机案例**：故事板3（world 2 第1集）分镜16，程婉
`moveActor('程婉', 0.3, 2.9, {facing: -25, pose: 0.8})`「半蹲半站伸手触
门把」——站位中心在门板盒（x∈[-0.25,0.65]、z∈[3.02,3.08]）**外** 0.12m，
旧口径（中心在盒内才判 + pose<1 全豁免）双重放行，GLB 人偶前伸手
z+0.33~0.39，整条前臂穿进门板模型，3D 预览肉眼可见。

**判定升级**（`three_collision.py`，两层）：

1. **躯干嵌入线**（`STAGE_TORSO_RADIUS=0.20`）：站位中心在盒外、但到盒面
   距离 < 躯干半径即判碰撞（身体躯干/前伸手已穿进体块表面）；手指轻触
   （≥0.20m）不触发，贴靠合法不误伤。盒内嵌入深度按负距离并入同一判据
   （`_signed_dist_to_stage_block`）。
2. **坐姿豁免收窄**（`STAGE_SEAT_TOP_MAX=0.80`）：pose<1 不再全豁免，仅豁免
   「坐具级矮块」（块顶 ≤0.8m：凳/椅/沙发/床/桌面）；门/墙/高柜等高块
   pose<1 仍参与碰撞（本案 pose 0.8 被旧全豁免放行）。§12.6 关键对照
   （分镜2/3 坐长凳 pose 0.55、块顶 0.45）仍是合法语义，活体回归夹具不动。

推出目标口径不变（体块表面外 + 人偶半宽余量 0.35，含手臂/前伸手）；盒外
触发的推出方向为「盒面最近点→站位点」（`_plan_stage_escape_target` 两形态
落点一致）。人-人 0.65/0.70、道具嵌身只提示、道具重合偏移、预览只诊断
（`stage_diagnose_only=True`）等既有拍板全部不动。

**提示词预防（C-4 同步升级）**：`llm/script_parser.py`
`THREE_SCENE_CODE_REQUIREMENTS` 第 8 条追加——站位中心距任何体块表面
≥0.35m（躯干厚约 0.4m、前伸手约 0.4m）；伸手触门把/按门铃/够墙上物件时
角色站目标前 0.4~0.6m 靠伸手够到，不要整个人贴上去；pose<1 只豁免坐具级
矮块。

**存量收敛**：守卫写回挂点唯一（拆分落库前/发布终检），升级前已发布的
故事板 DB 仍是坏站位且不再经过终检——一次性脚本
`scripts/repair_storyboard_stage_collision.py` 按发布终检同一守卫链
（`repair_code_sequence` + `stage_diagnose_only=False`，体块取段头
world_code ⊕ 链上 makeStage 累积）收敛存量：默认 dry-run 报告，`--execute`
写回 `prompt_json.three_scene_code`（`three_scene_code_initial`「返回初始」
副本不动），写库前自动备份原码到 `data/runtime/stage_collision_backup_*.json`；
幂等（修复达不动点后重复运行零改动）。支持 `--storyboard-id` /
`--world-id [--episode-number]` / `--all`。

**测试**（`tests/services/test_storyboard_spatial_collision.py` +5）：
盒外躯干嵌入真机回归（本案 0.12m 触发并推出到盒面外 0.35）、手指轻触
（≥0.20m）不触发、半径边界恰等不触发、坐姿贴高块（门/墙）不再豁免、
坐具高度边界（块顶 0.8 豁免 / 更高不豁免）。

**持握前伸层（2026-12-01 第三层，故事板6 分镜12 陆鸣持握穿门案）**：
躯干半径 0.20 只覆盖身体——持握角色扬起的前伸手掌（GLB 实测掌距站位
0.37~0.45m，`mannequin_landmarks.json` raised hand；2026-12-04 起为
Manny 实测，旧 male_base_mesh 为 0.36~0.43m）越盒面即穿模
（陆鸣 facing -90 距门 0.32m，躯干不触发，右手掌 (-0.69,1.60) 穿进
307墨绿门）。判定：角色持有道具（hold 链与前端 assignHold/clearHold 同
语义——moveProp 不带 hold = 放下）+ 体块 y 区间与手臂带相交（站
[0.80,1.30] / 坐 [0.40,0.90]：站姿伸手越过桌面不判、坐姿伸向坐具由
坐具豁免放行）+ 手掌（GLB raised hand 局部坐标按 facing 旋转）落入体块
XZ 盒 → 推出 = 手掌沿「体块中心→手掌」射线出盒 + 净距 0.05，角色同步
平移（手臂保持前伸）。落点验收看**手掌**（窄走廊门/墙/门框 z 向相邻，
沿墙推会在块间震荡——真机回归夹具）：手掌仍嵌他块或站位躯干嵌他块时
改选位移最小的可行边（含垂直墙面整体后撤的 X 边）。链状态经
`apply_actor_facing_events` / `apply_prop_hold_events` 逐镜重放
（`repair_code_sequence` 与姿态链同挂点）。`three_collision._HOLD_HAND_LOCAL`
镜像 JSON raised hand 的 (x, z)，由
`test_hold_hand_local_mirrors_mannequin_landmarks_json` 锁死同步。测试 +9：
真机回归（推出后手掌零命中、facing/pose/hold 保留）、未持握不触发、
背向不触发、坐姿坐具豁免、站姿越过桌面不触发、moveProp 放下链语义、
预览只诊断、seed 链继承、窄走廊防震荡。

### 12.8 防再现（2026-12-01，故事板8 分镜15/16 世界漂移再现案）

**真机案例**：故事板8（world 2 第3集）分镜15/16，程婉被发布终检挪到
(0.21, 1.11)——对**当时**的 309门前 世界合法；15 分钟后该 location 的共享
3D 世界被再次保存（`location.update_time` 14:48 > 分镜发布 14:33，门框体块
改名/挪位），已发布站位对**新世界**重新变成穿模（躯干圈 1.11+0.20 > 门
z=1.28），3D 预览肉眼可见。同板分镜5~7 则暴露另两个收敛缺陷（见下）。

**根因三条与修复**：

1. **世界漂移无重守卫**：场景 3D 世界的保存通道（`PUT /api/locations/{id}`
   编辑器保存、`POST /api/locations/{id}/spatial/generate` 覆盖重建）只写
   location 行，引用它的已发布分镜不会重跑守卫。修复：两通道落库后自动
   `reguard_storyboards_for_location_world(location_id)`
   （`api/storyboard.py`，`asyncio.to_thread` 执行、失败 fail-open 不影响
   保存）——按 `prompt_json.location.id` 反查全部引用故事板
   （`StoryboardSceneModel.list_storyboard_ids_by_location`），逐板跑守卫链
   并写回 `three_scene_code`，响应附 `stage_reguard` 统计；自动生成通道
   （`location_world_generate` 后台任务，世界空→非空——按「无世界」盲排的
   已发布分镜对新体块同样会穿模）落库后同钩子。拆分上提（发布流程内世界
   空才写入）由发布终检的链上体块守卫覆盖，不另挂钩。
2. **躯干逃逸落点验收与检测不同口径（震荡）**：旧验收只查「落点不在其他
   体块**盒内**」，但检测口径是躯干半径 0.20 贴面圈——落点贴到相邻墙/桌
   0.20m 圈内仍被接受，下一轮重查又触发推出，两相邻体块间 A→B→A 震荡至
   迭代上限，遗留「未完全解开」坏站位直接发布（分镜5~7 旧木桌/远端墙左段
   夹缝 `(1,1.69)→(1,1.85)→(1,1.69)` 实锤）。修复
   （`three_collision._plan_stage_escape_target` / `plan_stage_block_escapes`）：
   主方向与四边候选统一按**躯干净空**验收（不嵌任何可碰撞体块、不在任何
   贴面圈内），受阻改选位移最小的躯干净空边（含沿墙横滑）；再加逐角色
   落点**访问集**，重访即停推该角色（unresolved 诊断兜底），保证有界收敛。
   持握前伸 `_landing_ok` 同步把被逃逸块自身纳入躯干验收。
3. **守卫链单趟不达不动点**：单趟内「人-人推开 → 体块二查」之后不再重查
   人-人，且本镜改写改变下游镜继承的链状态——单趟输出再重放仍可能有残余
   （程婉被端墙二次挪走后与韩露间距再度越线 0.48m）。修复
   （`three_framing.repair_code_sequence`）：写回模式按趟重放至无改动
   （不动点）或 `STAGE_REPAIR_MAX_PASSES=3` 上限，诊断跨趟累积去重；
   预览 `stage_diagnose_only=True` 仍单趟。发布终检/重守卫/存量脚本
   共用此函数，全部自动获得不动点语义。

**存量脚本重构**：`scripts/repair_storyboard_stage_collision.py` 的守卫计算
改为复用 `api.storyboard.compute_storyboard_stage_collision_repairs`（与
自动重守卫同一实现，防双份逻辑漂移），CLI/备份/写库职责不变。

**测试**（`test_storyboard_spatial_collision.py` +2）：桌墙夹缝横滑一次收敛
（旧代码返回震荡落点 (1,1.85)）、同现场走单镜修复链无 unresolved 遗留；
5×5 柱阵密封无解仍 fail-open 出 unresolved（既有夹具，访问集下行为不变）。

### 12.9 站位-槽位锚定守卫（2026-12-01，故事板8 分镜15/16 站位写飞案）

**真机案例**：故事板8（world 2 第3集）分镜15/16，spatial_layout 指派程婉
「309门体表面/猫眼外侧」（剧本=手机压在猫眼上），three_scene_code 却写在
(1.42, 1.02) 走廊侧墙边——同板分镜18 同槽位 (0.18, 0.92) 正确，同板自相
矛盾；纯靠 LLM 空间回看自修不可复现（回看摘要没有装置坐标可对照）。同两
镜与分镜19 还有一类确定性可判的违背：把世界里定义的门上「黄铜猫眼」
(prop_001) 写进程婉手里（hold）——世界 makeProp 是布景固定件，被当手机
抓起。

**方案**（`services/storyboard_spatial/three_slot_anchor.py`，常量
`config/three_scene_constants.py` `ThreeSlotAnchorConstants`）：

- **触碰类槽位锚定**：槽位文本（容器名 + slot_id + spatial_world 槽位
  label）按关键词规则（猫眼/门把/门铃）绑世界 fixture（makeStage 体块 +
  makeProp 落点），**唯一匹配**才成立；期望站位 = fixture 盒四边外扩
  `TOUCH_REACH_METERS=0.30` 的边中点，过滤落入实心体块（h≥0.45，外扩
  0.05）或不在地面类体块（h<0.45）内的候选（墙外没有可站的空间）。可见
  角色实测落点距最近有效候选 > `REPAIR_TOLERANCE_METERS=0.45` 时，增量
  `moveActor`（带 facing 指向 fixture）插在 setCamera 前，与碰撞守卫同形态。
- **布景道具抓持撤销**：本镜 `moveProp` 把世界 makeProp 定义的道具写上
  `hold` 时，撤销 hold/hand 并还原世界落点。只处理 moveProp——makeProp
  是新定义（哪怕 id 撞名）不碰。
- **刻意收窄的口径**：家具邻接类（床/桌/柜）与泛容器（门前区域/走廊）
  **不做自动修正**——真人坐位/走位途中与家具有正当距离变化，硬锚会误伤
  （真机 305室内：程婉拉椅子去抵门，途中坐标离电脑桌一米是剧情）。这些
  只进回看摘要事实，交给回看模型语义自修；画外角色入画同理只出诊断。

**挂点**（与碰撞/取景/orbit 守卫同链，锚定跑最后看最终站位）：
拆分守卫链 `_repair_three_scene_framing`（段生成 + 发布终检 + 回看恢复）、
3D 空间回看（`build_space_digest` 注入每镜「槽位指派」事实行——含装置名
与实测坐标、`SPACE_REVIEW_SYSTEM` 加指派一致性规则、补丁后
`verify_slot_anchor_conflicts` 复验告警）、补建
（`shot_three_scene_generate`）、世界保存自动重守卫
（`reguard_storyboards_for_location_world` 并跑碰撞+锚定两条链，双命中
先碰撞后锚定）、存量收敛脚本
`scripts/repair_storyboard_slot_anchor.py`（dry-run 默认，--execute 写库
前备份 data/runtime/slot_anchor_backup_<id>.json）。

**存量收敛结果**（2026-12-01）：全库 6 板 81 镜扫描，11 镜修复——故事板8
分镜15/16/19（3 镜，站位锚定 + 猫眼抓持）已写库；故事板4（5 镜）/故事板6
（6 镜）全部为布景道具抓持撤销，待确认后同样脚本收敛。

**测试**（`test_storyboard_spatial_slot_anchor.py` 15 例）：fixture 解析
与分类、peephole→猫眼唯一绑定、多义不绑、泛容器不绑、候选点唯一有效性
（门内/门框内/门板内被排除）、真机案复现修复、容差内不动、画外槽位跳过、
链上无站位出诊断、链继承不误伤、无世界 fail-open、moveProp 抓持撤销、
makeProp 新定义不碰、摘要事实行、复验偏离/缺站位。

### 12.10 守卫链修补（2026-12-04）

- **`repair_code_sequence` changed 口径**：道具重合偏移
  （`collision_prop_relocated`）等只改代码、不出站位诊断的修复，旧口径
  `changed=False` 但 code 已变——消费端（拆分落库
  `script_split_engine._repair_three_scene_framing`、预览
  `api.storyboard._repair_preview_framing_chain`、转换
  `api.storyboard_conversion._repair_scene_three_framing`）按 `changed`
  决定采纳与否，修复代码被静默丢弃。修复：内层 `result.changed` 与
  「代码与输入不同」任一为真即置位（不动点迭代语义不变）。测试 +5：
  prop-only changed/幂等 + 拆分/预览/转换三消费端回归。
- **`_find_last_actor_call` 两档匹配（张伟/张伟杰案）**：旧实现精确 +
  互相包含单档混排取最后——链上同时有「张伟」与「张伟杰」时，修张伟
  会命中位置更靠后的张伟杰调用（归一化包含），把别人的站位改写掉。
  修复：精确档（归一化相等）优先，包含档只在精确档缺席时兜底，档内
  仍取最后一次调用。`rewrite_actor_call` 与槽位锚定守卫共用此函数。
  测试 +4：精确优先/多个精确取最后/仅包含兜底/完整
  `repair_code_sequence` 张伟张伟杰回归。
- **`mannequin_landmarks.json` 换源 Manny 实测**：旧 JSON 按已下线的
  male_base_mesh.glb 手工测量（无头骨、头=颈切蒙皮顶点中心），与现役
  `manny_mannequin.glb` 不一致；`spatial_mannequin_glb.js` 同时在
  `container.position.set` 后补 `updateMatrixWorld(true)`（立正旋臂读
  `forearm.matrixWorld` 前矩阵已过期）。新 JSON 由
  `web/tests/spatial_mannequin_landmarks.test.js` 用真实 r128 GLTFLoader
  × 生产 `buildGlbMannequin` 实测生成（三位小数；默认逐字段校验，
  `WRITE_MANNEQUIN_LANDMARKS=1` 重写），`_HOLD_HAND_LOCAL` 同步镜像
  （见 §12.7），空间回看 digest 期望值随新头/膝/脚坐标更新（见 §14）。
- **道具链重放键口径与沙箱对齐（2026-12-08，分镜7「笔记本应在画面外」
  误判案）**：碰撞守卫与构图指令的道具链重放（`repair_collision_step` /
  `replay_prop_chain`）旧实现只取 `makeProp/moveProp` 首参当键、不读
  `options.id`——`makeProp('笔记本电脑', …, {id: 'prop_002'})` 登记为
  「笔记本电脑」，后续 `moveProp('prop_002', …)` 另起一条裸 id 条目，
  道具被拆成两条、真实位置挂在裸 id 上，构图指令据此把画面中央的笔记本
  判成「画面外、镜头拍不到」，成图审查跟着误判 fail。修复：新增
  `PropChainState`（enterprise/services/storyboard_spatial/three_collision.py），
  与沙箱 `propKey = options.id || 首参` 完全同口径——makeProp 同键整条
  覆盖；moveProp 先按注册键解析、键不命中按显示名唯一匹配（兼容无 id
  旧道具）、再不命中隐式新建（记 `implicit_creates`）；moveProp 不带
  `hold` 即放下；`startScene` 清空。对外输出用显示名（重名时「显示名
  （注册键）」），指令不再出现裸 id 条目；解析统一走
  `prop_build_registry.list_prop_calls`（正确跳过注释与字符串）。顺带修
  两个同源问题：道具重合偏移的写回原 `if _find_last_prop_call(…) is not None`
  恒真（返回 bool），继承道具（本镜无调用点）的插入分支从不执行——改为
  返回调用位置或 None，插入的增量 `moveProp` 带上原有 `y/hold/hand`（否则
  手持道具会被插入行变成放下）；`insert_move_actor_before_camera` /
  `insert_move_prop_before_camera` 带 options 时缺逗号（生成非法 JS）一并
  修复。测试：`tests/services/test_storyboard_spatial_prop_chain.py`（+15）。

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

预览弹窗「生成参考图」仍可写入 `prompt_json.spatial_reference_image`。这一镜已有 `three_shot_ref_image` 时，人物图不再附上这张旧快照。没有 3D 截图时，新鲜快照仍按参考图注入。
效果模式和均衡模式里，写了 `three_scene_code` 的镜头不挂前一镜依赖，参考图不附前一镜成图。没有机位的镜头仍等待并引用前一镜，前一镜带机位时也一样。
代码在 `services/storyboard_agent_cli_service.py` 的 `generate_image`。重启 Python 后，新的人物图批次才按这条规则出图。

### 13.5 场景朝向分桶缓存：机位大偏角换该朝向专属空场景图（2026-11-19）

13.4 的场景库照片只有单张、朝向固定。分镜机位与照片朝向差异大（90°~270°）时，
照片的空间方位会误导生图模型（真机案例：分镜13/14 与照片朝向差约 180°，成图朝向错乱；
image_edit 模式下照片像素构图锚定不可撼动，连顶视平面图和画面内勿画清单都拦不住）。

方案（2026-11-21）：|Δyaw| < 90° 走 13.4 原行为（同向偏角的照片误导可接受）；
≥90° 的镜，参考图里的场景项替换为这一张对面空场景图。**每场景 (location × 画幅)
只保留一张**，标签「对面」，已有则复用，绝不另建（纯生成无共同视觉锚，多张必然
互相矛盾）。60° 六格只是 v1 的起名方式，不再参与判定或库存。生成机位用布景世界的
opposite 锚点（没有锚点才回退触发镜），方位清单程序化，材质描述文本缓存，并带
前端渲染的 **opposite 平视 3D 截图**作构图真源、**3D 俯视鸟瞰图**辅助墙门窗布局、
默认照片只锚定材质（无 3D 或失败单项降级；只有照片时纯 t2i）。
`ensureOppositeViewUrl` 只返回上传 URL，**不写**本镜
`prompt_json.spatial_reference_image`，避免把 opposite 机位误记为本镜机位。
机位截图与文字构图指令不变——「人物站位与朝向以 3D 空间构图为基准，场景图只提供
材质与结构」的分工不变。坐标约定见
[world_chirality_convention.md](./world_chirality_convention.md)。

细节（数据契约、prompt 模板、API、测试、v1 真机记录与 v2 决策）见
[scene_plate_angle_cache.md](./scene_plate_angle_cache.md) §0 实施记录（当前口径 §0.6）。
偏角的取值范围和俯视读图见同文档 §0.9，图文件
[`yaw-delta.png`](./yaw-delta.png)。

### 13.6 quality 批双路出图：当日补丁与根治（2026-11-19）

真机事故（故事板12 分镜13/14）：同一镜既提交首帧宫格（1 实镜 + 3 黑占位 2×2）又提交
单镜直出，时间线上出现两张图；宫格图全部白烧算力。两个叠加缺陷：

1. **双路竞态**：`_process_one_image_batch_job` 的按镜分流里，`grid_service.process_job`
   已把无 3D 镜 item 置 RUNNING（DB），但下方单镜循环用的是 tick 开始时的旧列表
   （内存仍 PENDING）——依赖已完成的无 3D 镜被再交一张单图。
2. **黑占位宫格必败**：1 实镜 + 3 黑占位的 2×2 宫格，黑格无纹理使几何校验的分割线
   检测必然失败（separator coverage 0.58~0.68 < 0.75），重试全败（真机各 12 try）。

资产绑定未受影响（每镜仅单图被绑定为选中首帧）；宫格孤儿图留在 `/upload/cache/`。

**当天两个临时补丁（均已随根治下线）**：补丁 A = 宫格调用后重拉 `list_by_job` 再进
循环；补丁 B = `allow_single_fallback=True` 时单镜 chunk 不交黑占位宫格。

**根治（用户决策，已实施）**：开启 3D 的批整批单镜直出、宫格路径退出分流批——
`QUALITY_3D_SINGLE_DIRECT_ONLY=True` 时 `_collect_three_scene_ids(job)` 非空就不调
`grid_service.process_job`，单写者（单镜循环）按构造消除双路竞态；补丁 A/B 不再被
默认路径触发（A 仅随回滚开关保留，B 整体移除）。整批无 3D 的故事板保持宫格 + 降级链。
见 [quality_first_frame_3d_single_direct_plan.md](./quality_first_frame_3d_single_direct_plan.md)（含实施记录）。

### 13.7 对面图镜机位归属通道：鸟瞰 shot 绿标 + 机位隔离指令 + VL 自检（2026-11-22）

13.5 的对面图机制遗留问题：远档全景镜（人物占幅小、无锚定力）成图机位被对面图
带偏（真机 storyboard16 分镜6/1291 实锤：真机位紧邻洗手台、方镜在身后，成图却
把对面图元素全景搬进画面）。用户拍板路线A（不新增每镜专属空场景图、选图逻辑
不动），三件套实施（细节与数据契约见
[scene_plate_angle_cache.md](./scene_plate_angle_cache.md) §0.11）：

1. **鸟瞰 shot 绿标**（`three_topview_capture.js`）：`buildAnchorMarkers` 支持第三
   shot 标（绿 0x22c55e，与蓝 default/红 opposite 同款地面圆片+朝向短线）；带
   `shotCamera`/`legendText` 的渲染走 2D canvas 图例叠加（「绿=本镜机位；
   蓝/红=写实照片机位（仅材质）」）。分镜级链路 `ensureShotTopViewUrl`：上传后
   写回 `prompt_json.shot_top_view_image = {url, camera, generated_at}`，缓存 key
   `location|sceneId|机位摘要`（机位摘要两位小数，机位改过自动失效防串图），
   重载复原走保鲜契约（快照 camera 与代码最后 setCamera 一致直接复用，与
   `spatial_reference_image` 同约定）。location 级无 shot 标鸟瞰（对面图 ensure
   用）行为不变；shot 标只进离屏 scene，预览/取景框/机位截图零影响。
2. **机位隔离指令**（后端程序化，不经 LLM）：点名机位身后/身旁不可见实体
   （布景世界+本镜 setCamera 几何判定），追加到生图 prompt 尾部（最高优先级
   声明 + scene_desc 矛盾句显式覆盖）。注入序 = [3D构图截图, 鸟瞰, 对面图,
   角色, 道具]（G2' 实验验证序），图例与指令图号联动。
3. **VL 自检兜底**（`plate_isolation_check.py`）：成图后 VL 判定点名实体是否入画，
   FAIL 重试一次、仍 FAIL 降级不传写实图（宁缺毋错）；判定元数据与结果存
   `ai_tools.extra_config.plate_isolation`，幂等可查，fail-open。

### 13.8 同名角色幂等替换（2026-11-24）

**事故**：storyboard18 分镜5（scene830）的图1 3D 机位截图出现蓝/橙两个李卫国。
分镜4（scene829）原始段首代码含 `startScene + makeActor('李卫国')`；发布分解复用已有
location 世界时剥离 `startScene`，同 location 的后续重放因此保留旧链。旧前端
`makeActor` 只覆盖 `ctx.actors[name]`，没有把旧人偶从 `ctx.root` 移除；后端字典又按
名字覆盖，导致图片有两偶而文字只描述最新橙色人偶。

**规则**：一个角色名在同一空间中只允许一个实例。`makeActor` 对同名调用执行
**替换而非新增**：新人偶构建成功后，从 root 移除旧实例并调用 `disposeGlbSafe`
（GLB 模板共享 geometry 不释放，独立材质正常释放），再登记最新位置、朝向、姿态与
颜色，并写 `replayWarnings`。手持道具仍由 `ctx.props` 独立管理，不随旧人偶释放。
`startScene` 原有清场语义不变；不同角色仍可正常共存；道具的同名多实例规则不受影响。
后端 `replay_actor_chain` 本来就是同名最后覆盖，因此图文两侧现在语义一致。

**回归**：`web/tests/spatial_world_compose.test.js` 新增 storyboard18「分镜1创建 →
分镜4剥离 startScene 后再次创建 → 分镜5移动」全链重放，断言 root 只有李卫国/王小胖
两个实例、最新坐标生效、旧蓝色李卫国不残留。本文件 8/8 passed；空间/截图/导演台
相关前端回归 130 passed。已有上传截图不会被代码修改，需在页面刷新后重拍才会消失。

## 14. 空间回看（2026-11-07）

第一稿不必一次写准身体上的高度。效果模式且开启 3D 导演台时，段生成写出 `three_scene_code` 后先落检查点，下一个调度 tick 只做一次回看。这样一次调度里仍然只有一次模型调用，不会和段生成抢 `WORKER_STEP_TIMEOUT_SECONDS`。

回看不渲染截图。`three_space_review.py` 按链重放 `makeActor` / `moveProp` / `setCamera`，用 `mannequin_landmarks.json` 里的 GLB 实测（站姿、贴地后的蹲姿）换算髋、膝、脚、手、头的世界坐标，连同道具中心到这些点的距离、机位、画面描述一起发回。头取 `head_0` 头骨位置（2026-12-04 起：现役 Manny 人台自带头部骨骼；旧 male_base_mesh 无头骨时曾用颈切以上蒙皮顶点中心近似）。该 JSON 由 `web/tests/spatial_mannequin_landmarks.test.js` 用真实 r128 GLTFLoader × 生产 `buildGlbMannequin` 从现役 `manny_mannequin.glb` 实测生成（`WRITE_MANNEQUIN_LANDMARKS=1` 重写），换模型/改骨骼角度后必须重新生成。模型只返回坐标 JSON。服务端把它写成 `moveActor` / `moveProp` / `setCamera`，外形和 `build` 不动。手里的道具中心在掌心，坐标补丁不移动它。调用失败、补丁为空或无法解析时保留第一稿。

焦点高度跟这一镜真正在拍的实测点走。拍脸或头部就靠近头，拍灯、膝上的道具或其他物体就靠近那件东西。回看不扫描「脸、低头、特写」来改机位，也不套用记过的眼高。拆分提示里不再写站姿约 1.5、蹲姿约 0.9、坐姿约 1.0，也不再给「对准脸、焦点 y=0.75」的蹲姿正例。提示词不再写「蹲姿膝上 y≈0.45」。正例里的 y 只是第一稿。已生成的分镜不会自动改写，要重新拆分才会走过回看。

同一段里，画面信息不同的两镜不要写成同一个机位。眼睛只挪几厘米，或移动不到本镜拍摄距离的两成、焦点仍是同一个点，观众看到的还是同一个画面。要分开就换距离、高度，或站到主体另一侧。只有这一镜明确延续上一镜、没有新的视觉信息时，才沿用那一镜的眼睛和焦点。一镜内部的「镜头固定」只表示不要在这一镜里推拉。回看会写出本镜眼睛、焦点离上一镜多远；如果更早的某一镜比上一镜更近，把那个距离也写上。模型自己决定改不改 `setCamera`，服务端不按景别词改机位。

场景参考图只附在生成 `three_scene_code` 的那一次拆分上，空间回看不附。条件是效果模式、3D 导演台开启、并且当前拆分模型 `supports_vl=1`。图片来自数据库场景的 `reference_image`（没有单图时用 `reference_images` 的第一张），场景名必须出现在本段剧本里，同一地址只附一次，最多两张。更长的场景名优先；短名如果是某个更长已匹配名字的子串就略过。上一镜已经用过的场景不再附图：用上一段最后一镜的 `location_id` 对照已接受场景注册表，同名或同一个 `location_db_id` 都视为没换场。本段正文里点到的新场景才附图。第一段没有上一镜，仍按名字附图。读取本机 `upload` 目录，解析时不传 `user_id`，避免被限制到 `upload/workflow/{用户}`。压缩复用营销 Agent `fetch_image_as_base64` 的口径：`compress_local_image_to_base64`，`SCENE_REF_IMAGE_MAX_PIXELS=250000`、`SCENE_REF_IMAGE_MAX_SIZE_MB=2.0`，超时用 `IMAGE_STYLE_COMPRESS_TIMEOUT`。交给模型的是 `image_url` 的 data URL，不是 localhost 链接。压缩失败、文件不在本机、或模型不支持视觉时保持纯文字，拆分不因此失败。附图说明要求房间纵深按照片摆（长凳长轴与门口视线平行，较大尺寸写在 makeStage 的「深」上、不要写在「宽」上；默认照片左物体 x 为正、右物体 x 为负、近处 z 为负、深处 z 为正），叙事机位不抄照片机位。已生成的分镜不会自动改写，要重新拆分并重启 Python 后才会带上场景图。已有布景世界的场景重新拆分不会覆盖 `three_scene_code`，要看到新轴线须先清空该场景的布景世界。

### 14.1 入画实测与确定性复验（2026-11-18）

拆分模型常想多人同框却算不出竖屏视锥（真机第1集分镜1：描述三人中景，
9:16 机位 4m 只横向覆盖 ±0.94m，李/赵完全出画，成图被生图模型自行仲裁
画出三人）。回看的实测 digest 每镜追加「入画实测」行：按当前机位与画幅
（`aspect` 缺失时只做相机后方判定，与校对器退化语义一致）标出每个角色
的画内方位或完全出画、以及焦点距离处的横向可视宽度——只报数不判断。
系统 prompt 指引模型：描述写进画面的角色完全出画时，给该镜写
`camera`（换距离/高度/角度）或 `actors`（收紧站位）补丁把人摆回画面内，
多人同场优先收紧站位而非无限后退机位；描述里本来就是画外交代的出画角色
不要动（肇事者自修，模型握着叙事意图）。

补丁落地后 `verify_frame_coverage` 做确定性复验（与校对器预筛共用检测器
`mentioned_frame_conflicts`：描述【【】】提及 ∩ 指令标注出画）：剩余矛盾
不再回交模型（一个 tick 一次 LLM 的预算不变），交由描述方位校对兜底对齐。
落库不变量：**描述声称在场的角色 ⊆ 3D 机位画面**。

### 14.2 竖屏同框事实与场景范围（2026-11-25）

真机故事板18 分镜4/5：拆分模型把两人摆成一近一远（长凳旁 / 门口，纵深差
4.3 米），9:16 下分居视轴两侧各 30°，中景内同不了框。空间回看那次其实已经
算出「两人相距 4.7 米要同框得退到 10 米、应收紧站位」，但推理 11421 字符
耗尽了 4096 的输出额度，正文 0 字符——补丁为空，静默成「无需修改」。四处修订：

- **摘要头部补两条事实**（`build_space_digest` 新增可选参数 `scene_worlds` /
  `ratio_text`，不传时摘要与原来逐字节一致）：
  1. 竖屏同框数字——画幅已知且为竖屏时写 `portrait_coframe_hint(aspect,
     ratio_text, staging_only=True)`：FOV45 水平视野约 26°、画面宽度 ≈ 0.47×
     机位距离、中景 4 米处约 1.9 米宽、两人并肩同框机位要 3.2 米以外、
     间距 0.8～1.2 米、两人到机位距离差不超过 1 米（数值与取景守卫同源，
     见 §16.6）。回看只能改坐标，文案不提拆镜。
  2. 场景布景范围——`segment_context['location_worlds']` 的 `world_bounds`
     （含墙厚）：机位 eye 与站位都不得出这个范围。取不到世界（首拆）不写。
- **系统 prompt** 把「优先收紧站位」写成具体做法：把出画的人挪到另一人相对
  机位的侧边，不是往镜头跟前挪，也不要靠把机位一路退远凑同框；机位不得写出
  场景布景范围；用户消息给了数字以它为准。
- **输出额度** `ScriptSplitConstants.SPACE_REVIEW_MAX_OUTPUT_TOKENS` 4096 →
  16384（推理模型的思维链计入 `max_tokens`；与描述校对的段级调用同档）。
- **空补丁告警**：`_call_space_review_llm` 在正文为空时记 warning
  「3D 空间回看返回空补丁（推理 N 字符，输出上限 M tokens），保留第一稿」，
  不再与「模型认为无需修改」混为一谈。

测试：`tests/services/test_storyboard_spatial_space_review.py`（摘要两条事实、
横屏/未传世界不写同框数字、系统 prompt 文案）、`tests/services/
test_script_split_engine.py`（回看摘要收到画幅与场景范围、空补丁告警与
输出额度）。

**2026-11-29 输出额度再提高 10 倍**：任务88 seg_0001 在 16384 额度下再次出现
同类空补丁——模型已在 45939 字符推理中算出分镜2/3的前侧机位，但正文 JSON
未输出便封顶，系统保留第一稿。`SPACE_REVIEW_MAX_OUTPUT_TOKENS` 因此由 16384
调为 **163840**。该值只是本端请求预算，供应商自身最大输出上限仍需以其接口
能力为准；空补丁告警与「保留第一稿」行为不变。

### 14.3 回看补丁的「镜头嵌入人物」拒收（2026-11-28）

真机板23 分镜3：回看提示词明令「不是把他往镜头跟前挪」，模型仍把王小胖
挪到镜头正前方 0.21m（提示词是软约束）。`apply_review_response` 落地补丁前
按确定性校验把关：角色坐标距机位 eye(xz) < `FRAMING_OTS_EMBEDDED_DIST`
(0.35m)、或机位补丁 eye 贴进任意在场角色 <0.35m → **只拒收该条坐标**
（fail-open，同补丁其余条目照常落地），logger.warning 汇总拒收明细；
system prompt 同步写明「会被系统拒收」。拒收后站位保留原值，出画矛盾由
描述校对兜底（描述对齐到 3D）。取景守卫的推离修复见 §11.4 2026-11-28 块。

## 15. 描述方位校对（2026-11-14，LLM 语义级，无词表）

拆分 LLM 同一次输出的画面描述（`opening_frame_description` / `scene_detail`）
与 `three_scene_code` 机位投影可能左右相反。真机 15 轮对照测试实锤（哈利波
特故事板分镜1，scene 344）：描述写「画面左下前景」，代码机位投影却在「画面
右侧」，构图指令的「不改到另一侧」声明挡不住描述里的具体方位短语——生图模
型真机 2/2 服从描述方位词，成图与 3D 空间左右相反。

### 15.1 为什么不用词表（第一版被否决的教训）

第一版实现硬编码方位短语正则词表（枚举「画面左下/画框右侧/中部偏左……」+
朝向动词表），实测存在覆盖缺口（「左下角」「左方」「半边」「靠X」等形态漏
网），且本仓库已有旧词表教训（three.js 坐标系里 +Z 被旧词表当成"正右方"，
把脸前方的机位说成右后方）。**自然语言方位表述无法枚举完备——方位表述的语
义判断交给 LLM，方位事实交给确定性代码**，各自做擅长的事。

### 15.2 生成侧根治：描述禁写画面方位

`THREE_SCENE_CODE_REQUIREMENTS` 第 11 条（llm/script_parser.py）：
`opening_frame_description` / `scene_detail` 等**画面描述文本不写人或物在
画面中的左/右位置**——方位由 `setCamera` 机位与站位唯一决定，服务端按机位
投影生成构图指令注入生图。描述只写叙事、动作、光影与景别氛围。新拆分数据
由此自洽，矛盾源头消除。

### 15.3 拆分链路校对（llm/desc_side_reconciler.py）

挂点分两处（2026-11-18 起，见 §17）：不进 3D 回看的段在段生成后（取景守卫
之后）直接校对；进入回看的段等回看补丁落地后再校对——回看会动机位/站位，
先校对会被补丁作废。

- **确定性投影**：链重放（含 `previous_three_scene_code` 播种）+ 本镜落库
  `setCamera` → `build_composition_directive`（与生图 `scene_context` 同源：
  都读落库机位，不经 `repair_framing_sequence` 重摆）；
- **LLM 语义校对**：一次段级调用（拆分同款 model/vendor/model_id/auth_token），
  逐镜比较描述与投影事实；只处理「位置声明」（人在画面哪一侧/哪一角），
  不动身体部位（左手/右手）、视线朝向（转向画框右侧）；环境布局句按
  「布景可见性事实」对齐（§15.6，2026-11-28 起，旧口径「环境布局不动」
  已废止——它正是故事板19分镜1 病根之一）；
  矛盾时最小改写，返回 JSON；
- **角色标记**：改写落库前，把投影在场角色和原文 `【【角色名】】` 的单层/多层括号收成正好两层。方位校对模型常把标记收成 `【角色名】`，分镜页会因此对不上角色库；
- **fail-open**：LLM 失败/响应不可解析时保留原描述返回 0，拆分不中断；
- **预筛**（四条任一命中即送 LLM，全为确定性检测）：
  - 描述含「左/右」二字素 → 可能有横向方位矛盾（字素级完备、非短语枚举）；
  - 3D 在场角色未在描述提及 → 可能有缺席角色（补齐）；
  - 描述以【【】】提及的角色被投影判完全出画 → 描述-3D 矛盾（检测器
    `mentioned_frame_conflicts`，2026-11-18 新增——真机第1集分镜1：机位
    只框一人、描述三人中景且无方位词，旧两条预筛整镜跳过，「画他」与
    「不要画」同时进生图提示词）；
  - 描述点名的布景大件按真实视锥不在画面内/只露一角 → 描述-布景矛盾
    （检测器 `desc_stage_conflicts`，§15.6）。

改写就地更新 `shot.opening_frame_description` / `shot.scene_detail`（随拆分
结果落库），生图侧无需任何改写逻辑。

### 15.4 撤销的挂点

第一版的生图链路内存改写（`_compose_image_prompt` 的 scene_desc_override）
与 spatial-previews 的 desc_side_conflict 诊断一并撤销——校对前移到拆分
时刻，生图与预览热路径零改动、零词表。

### 15.5 测试

`tests/llm/test_desc_side_reconciler.py`（25 例，LLM 全 mock）：投影打包
（分镜1 真实数据，埃文投影画面右侧）、预筛（字素/缺席/**提及角色出画**
及其未传画幅的安全退化）、链推进（跳过镜仍累计链状态）、JSON 应用、坏
JSON/LLM 异常 fail-open、无候选不调 LLM、提示词规则静态防漂移。LLM 判断
质量不可单测，走真实拆分验证。

### 15.6 布景可见性：描述-布景一致性（2026-11-28，故事板19分镜1 病根）

真机故事板19分镜1（scene 914，9:16 竖屏、绿标机位距人物 7.3m）：描述写
「房间中央横着长凳」「前方沿墙排开储物柜」「远端墙上开高窗」，竖屏 FOV 45
水平全视场仅约 26°——储物柜列/长凳全在画外（长凳只露右下一角）、高窗/洗手台
在机位身后；成图跟着描述画，3D 一致性审查 fail（同板 10 镜仅 2 镜 pass）。
三道防线全部漏过：构图指令只投影角色/手持道具、隔离点名是 180° 半平面口径、
校对预筛三条全不触发（描述无左右字素、角色都在场且入画）。拆分提示词自身
还互相矛盾：JSON 字段说明与第 6 条要求描述「写场景布局/构图信息」，第 11 条
只禁左右方位词——两条都照做的结果就是凭想象写布局。

四处改动（共享一个确定性几何核）：

1. **布景可见性纯函数**（`three_composition.py`）：`stage_block_visibility`
   逐件 makeStage 体块按本镜机位 + fov×画幅真实视锥投影，三档
   `in_frame`（可见采样占比 ≥0.5，带画面位置词）/ `edge`（露出一角）/
   `off_frame`（机位身后/视野外）；`stage_visibility_fact_lines` 按基名
   分组出「布景可见性事实」行；`desc_stage_conflicts` 判「描述点名（基名
   或成员名子串）但该组无任何成员入画」——有成员入画即放行（横屏全景的
   「沿墙排开储物柜」是事实，不误伤）。缺画幅/缺世界 fail-open 空表。
   已知局限：描述叫法与世界块名不同源（「高窗」vs「窗框」）时子串不命中，
   漏检由生图侧构图指令兜底。
2. **校对器扩围**（§15.3 已更新）：payload 增「布景可见性事实」；预筛加
   第四条；system prompt 增第 4 条「环境布局对齐」（画外布景删除或改为
   以角色身体为参照的画外交代；擦边布景改写为边缘表述；矛盾构图词一并删）。
3. **引擎落库诊断**：`_store_parsed_segment` 开头（回看/直落两条路径共用）
   跑 `_append_desc_stage_conflict_diagnostics`——校对器是 LLM 可能
   fail-open，落库前用纯几何复核，残留冲突挂
   `shot.location_diagnostics`（`code=desc_stage_conflict`、severity
   `warning`，按 message 幂等去重），前端 3D 预览诊断列表直接显示。
4. **拆分提示词消解**（`script_parser.py`）：3D 条款新增第 12 条「画面描述
   与 3D 机位的分工」（不写布局构图词、环境以角色身体为参照、机位落点只进
   `camera_anchor`、声明优先于第 6 条相关要求）；第 6 条加让位指针；3D 模式
   下 JSON 示例的 `opening_frame_description` 字段说明按锚点替换成 3D 口径
   （`_apply_three_code_desc_style_example`，锚点失效只告警）。非 3D 提示词
   逐字节不变（没有机位代码时构图只能靠描述承载）。

测试：`tests/services/test_stage_block_visibility.py`（7 例，scene 914 真实
几何；已随商业实现迁入 `enterprise/tests/services/`）、
`tests/llm/test_desc_side_reconciler.py` 追加 6 例（预筛第 4 条/
横屏放行/fail-open/payload 事实/系统提示词；同迁
`enterprise/tests/llm/`）、
`tests/services/test_desc_stage_conflict_diagnostics.py`（5 例：追加/幂等
去重/保留既有诊断/fail-open/横屏零诊断；主仓保留——测的是引擎编排函数，
商业几何经 Provider 取，文件内 autouse fixture 注册真实 Provider 并放行
许可证 gate）、
`tests/llm/test_script_parser_three_prompt.py` 追加 5 例（第 12 条/第 6 条
指针/字段说明切换与非 3D 不变/锚点告警）。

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

9:16 竖屏水平视场窄（tan_h = tan(fov/2)×0.5625），多人 band（1.8~2.7m 横向）
在近景距离必然横向溢出，拉远分支只管「全员入画」会把近景一路拉成全景
（真机 463：1.73m→4.82m、465：1.51m→5.02m，指令距离与景别词自相矛盾）。
`three_framing.py` 新增 `SHOT_TYPE_MAX_DIST`（特写 1.2/近景 2.2/中景 4.0/
全景 7.0/远景不设限，与提示词第 7 条景别-距离参考表一致）：明确景别时后退
不得超过上限，触顶仍未完整入画则接受部分出画（构图指令如实标注「画面外」，
与 3D 唯一标准自洽——近景本就只该拍主体）。诊断 info 加
`capped_by_shot_type`。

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

真机故事板18 分镜4/5 的机位被守卫推出房间（右墙外 4.8 米、9.47 米）并在
「救援后退 9 米 ↔ 过远推进 4.5 米」之间每跑一次翻一次——根因是救援不读墙
且救援与主路径用了两套入画口径，详见 §11.4 的 2026-11-25 段与
[scene_3d_world_binding_design.md](scene_3d_world_binding_design.md) §2.2.1。
守卫侧（`retreat_limit_dist` / `covered_actor_count` / 推进保护）不改提示词语义，
本节只记**源头侧**：

- **拆分提示词规则 7 改口**：旧句「画幅可能是竖屏，水平视野窄，主体多、离得
  远时把机位拉远，避免裁切你选定的主体」与同条的景别-距离自洽、§16.3 的景别
  上限、§11.4 的后退限位直接冲突，改为「同框的两人相对机位横向并排（各自到
  机位的距离接近）；竖屏里装不下就只让这一镜的主体入画，不要靠拉远机位凑
  同框」。
- **按画幅注入「多人同框硬约束」**（`_build_incremental_spatial_prompt`，紧跟
  静态代码条款、在上一镜代码之前）：`portrait_coframe_hint(three_code_aspect,
  workflow_ratio)`——画幅已知且为竖屏才注入，横屏 / 画幅未知零开销（静态
  条款常量对任何画幅逐字节不变）。9:16 下的文案：FOV45 水平视野约 26°、画面
  宽度 ≈ 0.47 × 机位距离、中景 4 米处约 1.9 米宽、两人并肩同框机位要 3.2 米
  以外、间距 0.8～1.2 米、两人到机位距离差不超过 1 米；保留纵深站位就只让
  近处一人完整入画或拆成两个单人镜。末尾给规则 8 的「阶梯分布」消歧：只用于
  避免互相遮挡，不是让同框的人一近一远。
- **数值真源**：`config/three_scene_constants.py` 的 `ThreeSceneFramingConstants`
  （`PROMPT_FOV_DEG` 45 与规则 7 景别-距离表同口径、`COFRAME_DEPTH_DIFF_MAX`
  1.0、`COFRAME_MIN_SEPARATION` 0.8 与规则 8 的 0.8 米同源），画面宽度与中景
  上限在 `three_framing.portrait_coframe_facts` 里按 `SHOT_TYPE_MAX_DIST` /
  `FRAMING_ACTOR_HALF_WIDTH` 现算——提示词与守卫改一处即同步。
- **画幅原文下发**：`_build_segment_context` 在 `three_code_aspect` 之外另带
  `workflow_ratio`（宽高比拼不回「9:16」这样的原文）。

提示词效果属软约束，需真机重拆验证（守卫侧已有真机几何重放，见
scene_3d_world_binding_design.md §2.2.1）。测试：`tests/llm/
test_script_parser_three_prompt.py`（竖屏注入一次且落在代码条款内、横屏/未知
画幅不注入、无画幅原文时标签退化、规则 7 不再出现「把机位拉远」）。

## 17. 描述-3D 入画一致性闭环（2026-11-18）

### 17.1 问题：拆分 LLM 同次输出内部不自洽，生图模型被迫仲裁

拆分 LLM 的 `three_scene_code` 机位与 `scene_desc` 描述由同一次调用产出，
但机位几何不符合它的叙事意图（真机第1集分镜1，竖屏 9:16）：描述写
「三人中景」，机位 fov45、距焦点 4m，水平只覆盖 ±0.94m，三人横向展开
3m+ → 李/赵完全出画，3D 预览与机位截图里只剩王小胖。而生图提示词里
**构图指令如实标注「李/赵位于画面外、不要画」**（3D 唯一标准，§16.5），
**scene_desc 又写三人同台**——两组矛盾指令同时进 GPT Image 2，模型选择
服从描述画出三人，成图与 3D 空间不一致。

既有防线为什么全部漏过：

- **景别取景守卫**：后退到 4.03m 触中景上限（§16.3）即按「部分出画是
  构图语义」放行——它只动机位不动站位，竖屏下三人横向 3m 靠后退永远
  框不进中景（需 8~10m）；
- **描述方位校对预筛**：只查「描述含左/右」与「在场角色被描述漏写」。
  分镜1 描述全员提及、无方位词 → 整镜跳过（同段分镜3 因漏写李卫国被
  预筛命中、校对成功改写成王小胖主体——机制存在，覆盖面有洞）；
- **空间回看**：只管道具 landmark 坐标精度，不看机位覆盖。

### 17.2 方案：肇事者自修 + 兜底对齐，同一检测器

定性：**肇事者是拆分 LLM 自己**（它想要三人同框却算不出竖屏视锥），
修复应让生成侧闭环，不把问题转嫁给用户或生图模型。两处改动共用一个
确定性检测器 `mentioned_frame_conflicts`（`three_composition.py`：描述
【【】】提及 ∩ 构图指令标注出画，名称经 normalize_entity_name 规范化）：

1. **空间回看带入画实测（治根）**：digest 每镜追加投影实测行（谁完全
   出画、焦点处横向可视多少米，只报数不判断，§14.1），prompt 指引模型
   给矛盾镜写 `camera`/`actors` 补丁——收紧站位或调机位，由它自己决定
   （它握着「这镜要不要三人同场」的叙事意图；守卫替它修只会动机位）。
   补丁落地后 `verify_frame_coverage` 确定性复验。
2. **校对预筛选路（兜底）**：预筛加第三条件——【【】】提及的角色被投影
   判完全出画即送校对，`subject_warning` 机制现成（改写主体为画面内角色、
   后校验防倒退）。回看是 LLM 调用、fail-open，修不动时落库前仍保证
   描述与 3D 一致。
3. **校对挂点后移**：进入 3D 回看的段，描述校对从「回看调度前」移到
   「回看补丁落地后」——回看会动机位/站位，先校对会被补丁作废。

横向上这是两层互补：回看负责「3D 没框住想要的 → 修 3D」，校对负责
「描述写了拍不到的 → 修描述」。落库不变量唯一：**描述声称在场的角色
⊆ 3D 机位画面**。合法出画（OTS 越肩、前景遮挡、画缘取景、画外交代）
不受影响：相关角色要么部分在画内，要么描述没把其写进画面（
`mentioned_frame_conflicts` 只认【【】】提及），2026-11-17 分镜5 案例
（左缘前景遮挡）不会误伤。

### 17.3 边界

- 运行时（前端手改 3D 再点重新生图）不走拆分链路，本闭环管不到；其方向
  应是「描述跟随用户的 3D 编辑」，有实际诉求再单独立项；
- 检测与复验依赖画幅（`three_code_aspect`）：缺失时退化为只做相机后方
  判定（安全退化，与校对器同口径），横向出画检不出——不猜画幅；
- 剩余矛盾只打警告日志（`_run_three_space_review`），不阻断拆分
  （fail-open 哲学与校对器一致）。

### 17.4 测试

- `tests/llm/test_desc_side_reconciler.py` +2：提及角色出画选路（9:16
  真机几何）、未传画幅安全退化；
- `tests/services/test_storyboard_spatial_space_review.py` +5：入画实测
  （含画幅退化）、复验标出/补丁后清零、未提及出画不算矛盾、prompt 指引。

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

分镜4（SB12，scene 639）复查明细：王小胖 `facing:210°`、机位在其东北
1.9m（夹角 166.6°，背位），3D 截图是标准背影，指令也如实标了
「背位（背对镜头）」——GPT Image 2 仍画出正脸。文字档位 + 背部截图双通道
仍压不过正面角色参考图的人脸偏置（分镜10 同模式复现，说明光靠标注不够，
参考图降权/生成后朝向校验等待后续方案）。同案带出两个确定性 bug，已修：

1. **人偶颜色链漏隐式创建**：王小胖在分镜3 才以 `moveActor` 首次登场
   （从未 makeActor）。前端沙箱 moveActor 对未创建角色隐式 makeActor、
   消耗一个色号（紫）；后端 `replay_actor_colors` 旧逻辑只数显式
   makeActor → 「站位身份标识」行漏掉王小胖（只剩橙色人偶=赵志高），
   颜色锚定少一人。修复：moveActor 遇到未登记名字按隐式创建消耗色号
   （已存在不消耗，与前端一致）。
2. **垂直档位吞低机位**：指令垂直描述旧版按机位绝对高度分档
   （0.9~1.9m 一律「视线高度」），分镜4 机位 eye 1.2m、target 1.55m
   （7.6° 仰角）被报成平视，与描述「微仰机位强化压迫感」矛盾，模型选
   平视、成图丢微仰。修复：改输出「机位高 X.Y 米」+ 俯仰档
   （|仰俯角| ≥5° 微仰/微俯，≥20° 仰拍/俯拍；`_vertical_label`）。
   scene_plate_prompt 仍用旧 `_vertical_name`（底板 prompt 不关心俯仰），
   两处刻意不同步。

回归测试：`test_replay_actor_colors_implicit_move_actor_create`、
`test_vertical_label_pitch_buckets`、
`test_directive_shot4_real_chain_vertical_facing_and_color`（整链集成：
微仰档 + 背位标注 + 紫色人偶身份行）。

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

§13 的生图链路之后新增一道**由视觉大模型判断**的审查：对照本镜 3D 机位截图
（§13.2 `three_shot_ref_image`）、场景图（§13.5）与角色参考图，判断分镜成图是否
符合 3D 空间——人不对或多出人、机位视角不对（照抄了场景图视角）、多出 / 缺失物品
等。判定规则全在提示词里，代码不含任何判定逻辑。

界面：分镜卡状态行多一个徽标（不符3D / 有瑕疵 / 符合3D / 3D审查中 /
3D已改·待复审 / 3D审查失败，2026-11-28 新增黄色 `flawed` 档）；本弹窗侧栏在
「一致性诊断」之前多一个「成图一致性审查（3D 空间）」
面板，头部多一个「审查成图」按钮（点击：先落盘挂起的机位修改 → 重拍本镜 3D 截图
→ 调视觉模型）。审查之后用户再改机位，旧结论标成「待复审」（§9 机位保存处对账）。

实现为**可整体搬走的独立模块**（`services/shot_conformity/` +
`web/js/storyboard/shot_conformity.js`），对 3D 链路只读复用（`scene_context`
参考图清单、`build_directive_for_scene` 构图指令、本镜 3D 截图），现有代码里只有
带 `[shot-conformity]` 标记的挂点。设计、数据契约与迁移步骤见
[shot_conformity_review.md](shot_conformity_review.md)。
## 21. 正反面矛盾：「声明正前方」落地背位（2026-11-28，故事板24 分镜2/3/5/7 病根）

### 21.1 调查结论（先于修复）

真机板24（拆分任务 84，8 镜）与全库统计（4 个带 3D 代码的故事板、78 个画面
内角色样本，`temp/_invest_facing/stats_facing.py` 可复跑）钉死：

- **拆分 LLM 的意图是拍正脸，是 3D 落地摆反了**——LLM 在
  `spatial_layout.camera_anchor` 声明「机位在角色正前方」的 38 个样本里
  19 个（50%）的 `three_scene_code` 实际把机位写进角色背后（`facing: 0` +
  机位在 -Z 侧 → `facing_camera_label` 判背位、3D 截图人偶后脑对镜头）；
  声明「后方」的 4 个里 2 个实际正位。几何规律干净：`facing: 0` + 机位在
  角色 -Z 侧 19/19 背位，+Z 侧 20/20 露脸——渲染/后端/沙箱三方约定一致，
  不存在前后算反。
- 病根不是「LLM 抱着一套相反的约定」：按「LLM 把 facing 0 当成面向 -Z」
  解读的自洽率仅 62%——它对 `facing: 0` 朝哪边**没有稳定认知**。提示词
  规则 10「环位从角色的脸量起，避免机位跑到后脑」自 2026-11-13 就在，
  之后四个板反转率始终五成上下——口头警告对该模型无效。土壤（推测）：
  「照片机位在 -Z 侧 ⇒ 面向照片机位写 `facing: 180`」这条对照从未显式写出；
  环位角（0°/180°）与 `facing` 值共用同一组数字易串线；JSON 输出示例两镜的
  机位都被写在角色背后（`ring_degrees` 实算 -145.8°/173.7°），示例被逐字
  模仿。
- **链路此前零校验**：`three_framing.ring_degrees` / 
  `swing_back_camera_to_front`（背后机位绕到脸前）自引入起只有测试调用，
  生产零挂点；3D 回看实测行只给角色世界朝向角、不给「机位在谁背后」；
  校对器不传朝向且规则 3 明文不动脸朝向。
- 连带修正 2026-11-18 §18 的归因：至少板5 的 12 例、板24 的 5 例里
  「3D 背影」本身就是误摆，成图画正脸是**跟着正确的描述**走；朝向档位
  指令越强越是在拿 3D 的错误压描述。

修复原则（与「描述对齐到 3D」的边界）：3D 摆反时**修 3D，不改描述**——
把「面部特写」改写成「后脑勺特写」会固化摆错的机位、毁掉叙事（板24 分镜3
的 narrative_purpose 明写「通过面部特写揭示锐利气质」）；描述保真 + 3D 修正
后，成图自然两边都对；3D 没修成时终检诊断让矛盾对人可见（审查照常 fail，
flag 的是真问题）。

### 21.2 四件套

1. **终检诊断**（确定性，不阻断）：`three_composition.desc_facing_back_conflicts`
   ——描述以【【】】点名且含脸/表情字素（脸/面/眼/笑/眸/眉/神情/表情/目光/
   眼神/回头/正脸/侧脸，宽召回立场：诊断只告警）的在画角色中，机位环位角
   （`three_framing.ring_degrees`，0=脸正前方）|角| > `RING_BACK_DEG`(115°，
   后侧 3/4 深区与背位) 即冲突，返回 `[{name, ring_degrees}]`。引擎
   `_append_desc_facing_back_diagnostics`（与 `_append_desc_stage_conflict_diagnostics`
   同两挂点：`_store_parsed_segment` 开头 + 发布整链终检后；链重放与校对器
   同口径，段首镜用 `previous_three_scene_code` 播种；按 message 幂等去重）
   追加 `desc_facing_back_conflict`(warning)：message 点名角色与环位度数，
   给出修法（机位绕到脸前 / 按叙事转身）。回看修好的镜不报。
2. **3D 回看扩围**（肇事者自修）：`_coverage_lines` 的「入画实测」每画面内
   角色追加朝向档位（复用构图指令 `facing_camera_label` 五档，出画角色不标）；
   `SPACE_REVIEW_SYSTEM` 新规则——描述明显在拍某人的脸而档位是后侧/背位
   ⇒ 机位被写到了他背后，写 camera 补丁把机位**绕到脸前**（保持距离/高度/
   fov 只改水平方位，不拉远）；描述明确要背影而档位是正位 ⇒ actors 补丁
   转身（facing）。要脸动机位、要背影转身，由描述叙事裁决；描述没提正反面
   不为朝向本身动补丁。
3. **提示词补漏**（`THREE_SCENE_CODE_REQUIREMENTS`）：规则 9 与规则 10 各补
   对照——「默认照片机位在 -Z 侧：要面对照片机位/面向镜头写 `facing: 180`，
   `facing: 0` 是背对照片机位」「环位角与 `facing` 数值无关：机位在脸正前方
   就是 0° 正位，与 facing 无关」。JSON 输出示例两镜机位改到角色脸前
   （环位约 17°/4°，`test_three_code_examples_camera_in_front_of_actor`
   用 `ring_degrees` 断言，改示例坐标必须同步）。
4. **校对器防护**：`_collect_desc_shots` 投影事实带朝向档位（P0-A，
   `actor_facings=replay_actor_facings`，**不新增正反面预筛**）；system
   prompt 规则 3 加「正反面矛盾不改描述」——该修的是 3D（回看/终检诊断），
   描述改写成背影会固化摆错、毁叙事。

### 21.3 测试与真机验证

- `tests/services/test_desc_facing_back_diagnostics.py`：引擎诊断挂
  location_diagnostics、幂等去重、不覆盖既有诊断、fail-open（缺画幅/缺描述/
  无机位/不播种）、段间播种、背影叙述不报。主仓保留（测引擎编排函数），
  文件内 autouse fixture 注册真实 Provider 并放行许可证 gate。
- `tests/services/test_storyboard_spatial_facing.py` 追加（已随商业实现迁入
  `enterprise/tests/services/`）：检测器板24 分镜3
  夹具命中/正位不命中/无脸词不命中/未点名不命中/出画不报/多人只报冲突者、
  回看实测行档位、回看 system 规则文案、板24 环位几何锚。
- `tests/llm/test_desc_side_reconciler.py`：payload 带背位档位；正反面矛盾
  不预筛送检（整镜跳过）；system prompt 防护句断言。
- `tests/llm/test_script_parser_spatial_layout_prompt.py`：规则 9/10 文案；
  JSON 示例环位断言。
- 回归：tests/services 23F+37E、tests/llm 3F+40E，失败集合与 HEAD 基线
  diff 一致（全部存量）；lint R4/R6/R7 零违例。
- 真机验证：重拆板24（或任意板）后①拆分日志/分镜诊断出现
  `desc_facing_back_conflict` 的镜数应较重拆前显著下降（回看修掉大部分）；
  ②复跑 `temp/_invest_facing/stats_facing.py` 看「声明前实际后」比例；
  ③审查不再出现「expected 背位 / actual 正脸」类 actor_position fail。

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

新增 `services/storyboard_spatial/three_orbit.py`：

```text
forward = (sin(facing°), cos(facing°))
right   = (-cos(facing°), sin(facing°))
eye     = actor + distance × (cos(orbit°) × forward + sin(orbit°) × right)
```

- 首稿：`_repair_three_scene_framing()` 的顺序为碰撞修复 → 景别取景修复 →
  `apply_orbit_sequence()`。orbit 最后执行，保证使用最终 actor 站位/facing；
  `rewrite_set_camera()` 只改 eye，target/fov 保留。
- 校验：`validate_camera_orbit_structure()` 在 `_store_parsed_segment()` 硬门禁
  中执行；`relative_to_character` 存在但缺/错 `orbit_degrees` 时走既有 QC/重试，
  不静默落库。**空对象 `{}` 不参与硬门禁**（2026-12-07 修复）：真机 task 313
  段 10 s001 是无人物镜头，模型用 `{}` 占位，此前被 `camera_orbit_actor_missing`
  硬门禁把整段任务暂停（`enable_qc=false` 时零重试）。现在只对「写了部分意图」
  的 `relative_to_character`（如 `{"name": ""}`、缺 `orbit_degrees`）报错。
- 3D 回看：`SPACE_REVIEW_SYSTEM` 要求带「机位意图」的镜头用
  `camera.orbit={orbit_degrees,distance_m,eye_height_m}` 表达水平环位；
  `apply_review_response()` 先应用 actor/raw camera 补丁，再按 orbit 重算 eye，
  并把补丁写回 `spatial_layout`，避免代码与意图字段分裂。raw `eye` 与 orbit
  同时出现时 orbit 优先；非角色相对机位仍可用 raw `eye/target/fov`。
- 回看摘要同时给出当前环位实测（`ring_degrees()`）与结构化 orbit 意图，
  模型不需要从 eye/target 自行反推「机位在谁背后」。

### 22.3 测试

- `tests/services/test_storyboard_spatial_orbit.py`：角度符号、缺省距离/高度、
  链重放、fail-open、硬校验。
- `tests/services/test_storyboard_spatial_orbit_review.py`：回看摘要、orbit
  补丁写回代码与 `spatial_layout`、orbit 优先于 raw eye、actor 补丁后的最终
  站位参与求解。
- `tests/services/test_script_split_engine.py`：首稿错误机位被 orbit 重写、
  缺 orbit 触发校验错误。
- `tests/llm/test_script_parser_spatial_layout_prompt.py` /
  `tests/llm/test_script_parser_three_prompt.py`：JSON 示例字段、五档定义与
  「后端重写 setCamera eye」说明。

## 23. 跨 location 段边界穿透修复（2026-12-03，world2 故事板3 分镜9-13）

### 23.1 事故现象

同故事板出现 `305室内(loc6) → 305门前(loc11) → 305室内(loc6)` 的三段
结构后：①切回 305室内的分镜13，3D 房间里残留只在 305门前段出场的
「物业师傅」；②305门前段分镜9-12 出现 305室内段的手机/便签/笔道具
体块，门与配电箱附近观感错位。

### 23.2 根因

`replayToIndex` 的 composed 分支回溯段首时，循环只判定「前一镜是否
段首」，漏判「**当前镜自身就是段首**」。段首镜于是继续向前吞并，直到
撞上更早一段的段首并把它也并入链：在**当前镜所属 location 的世界克隆体**
上重放了别的 location 段的全部增量。composed 模式下 world 的
`startScene` 只在世界模板构建时执行一次，克隆体重放不清场，跨段
`makeActor`/`makeProp` 便永久留在本世界。后端下发的 `is_segment_start`
与 `location_id` 经真实载荷复算均正确，缺陷纯在前端重放入口。

### 23.3 修复（双保险）

1. 当前镜 `three_scene.is_segment_start === true` 时不进入回退循环，
   `chainStart = index`、`chainLength = 1`；
2. 回退循环内追加 `location_id` 变化兜底：相邻镜 location 不同即切段，
   即使后端段首标记异常缺失也不跨段重放。

所有重放消费方（预览弹窗、`spatial_snapshot`、`three_shot_capture`、
`three_topview_capture`）共用 `replayToIndex`，一处修复全覆盖。后端
链构建（`_segment_chain_codes`、`_compose_location_chain_for_scene`）
本就按 location 变更 break——但**发布终检/段生成的守卫链
（`script_split_engine._repair_three_scene_framing`）不在此列**，它整链
重放三个守卫，2026-12-07 真机证实有同类缺陷，见 §23.5。

### 23.4 测试

- `web/tests/spatial_world_compose.test.js` 新增
  `cross-location segment boundary` 描述块（4 例）：段首镜不吞并前段、
  段内镜正常回退、段首标记缺失时 location_id 兜底切段；
- 真机 16 镜载荷端到端对拍（临时测试，验证后移除）：分镜13 actors
  恰为 `['程婉']`、分镜9 无 `prop_003/005/006` 泄漏、分镜12 段链
  `chainStart=8/chainLength=4`；旧代码同载荷 5 例失败、修复后全绿。

### 23.5 写侧同类缺陷：守卫链跨场景注入 `moveActor`（2026-12-07，world311 第2集 分镜14）

**现象**：分镜14（凌云大厦门口）画面提示词只有李卫国，3D 空间却多出
苏雨晴；3D 机位参考图里两个人偶并排站在入口台阶上。落库代码被插入
`moveActor('苏雨晴', 2, 1.15)`，而 LLM 原始产出只有
`makeActor('李卫国', 1.5, 1.15)` + `setCamera`。

**根因**：场景级方案把 `startScene` 上提到 location 后，分镜代码不再有链
清空点；`script_split_engine._repair_three_scene_framing`（段生成 / 3D 回看
后 / 发布终检三处挂点）仍把全部镜摊平成一条链重放 `repair_code_sequence`
→ `repair_framing_sequence` → `apply_orbit_sequence`，链状态只在
`startScene(` 清空。于是分镜13（天台）创建的苏雨晴留在链状态里进入分镜14；
体块碰撞守卫按**本镜 location 的世界**判定，苏雨晴 (2.0, 3.8) 嵌在
「入口平台」(h=0.18 > 贴地豁免 0.15) → 挪到 (2, 1.15) 并往分镜14 插入
`moveActor`；人-人守卫再把李卫国从 1.5 推到 1.29（间距 0.50→0.71m）。
同故事板 55 镜共 19 处同类注入（跨场景角色写进后续分镜）。

**修复**：段起点口径抽成公共纯函数
`services/storyboard_spatial/three_code.location_segment_starts`
（与读侧 `_build_location_segment_map` 逐条对齐），写侧按段切片：

- `_repair_three_scene_framing` 逐段跑三个守卫（`previous_three_scene_code`
  只播种第一段），段首清空链状态；
- `_attach_stage_blocks_to_items` 体块链按段重置；
- `_append_desc_facing_back_diagnostics` 链按段重置（防跨场景角色产生假
  「正反面矛盾」告警）；
- `_reinstate_prop_builds_from_checkpoints` 的 `defined` 按段重置（道具定义
  不跨场景继承）；
- 新增发布期诊断 `three_code_entity_not_in_segment`（warning，不改代码）：
  本镜 `moveActor`/`moveProp` 引用本段链上没创建过的实体即报，防同类问题
  静默复发，同时暴露 LLM 自己写错的跨段增量。

**测试**：`tests/services/test_script_split_segment_chain.py`（5 例：换场景
不注入、同段继承仍生效、诊断正反例、世界道具算已创建）；
`tests/services/test_storyboard_spatial_three_code.py` 补
`location_segment_starts` / `list_actor_calls` 纯函数用例。

**未覆盖（后续）**：`scene_plate_job.chain_plate_prompts` /
`scene_plate_angle_service._replay_codes_for_scene` 取「本镜之前的全部镜」
作前缀，同样不认 location 段边界——3D 底图文案链路上的同类隐患，本次未改。


## 24. 机位截图可读性命脉：姿态继承、景别守卫与截图保鲜（2026-12-03，故事板3 分镜5）

### 24.1 事故链

用户投诉分镜5 成图人物位置与 3D 不符、门被画成敞开，而相符审查未拦截。
逐层取证发现不是单一 bug，而是一条失效链：

1. 分镜1–3 程婉坐姿 `pose:0.55`；分镜4/5 的 `scene_desc` 已明确「站在门框
   内侧书写」，但 `moveActor` 未写 `pose:1`，于是坐姿被继承。
2. `repair_framing_sequence` 用 `pose_state` 缩放景别 band，中景下界被放到
   约 0.25–0.4m；分镜5 的 `target y=0.62` 因此被误判为「符合坐姿中景」，
   机位未修（单镜无 pose 继承时会修到 y≈1.12）。
3. 3D 机位截图只有程婉被裁切的下半身，场景/便签墙/门几乎不可见；可见性
   测量又是「任一顶点在视锥内即 visible」，仍标记 `visible=true`。
4. `ensureThreeShotRefImage` 只要已有 `three_shot_ref_image` 就永不重拍，
   机位修正后坏截图也会继续复用。
5. 生图（image_edit）把坏 3D 截图放在首位，模型无法读取位置关系，转而
   照抄场景默认图——默认图里门是敞开的——于是人物被放到门边、门敞开。
6. 相符审查的场景维度没有明确检查门窗开闭状态，且仍把不可读的 3D 截图
   当作可靠对照，存在误判 pass 的空间。

### 24.2 修复

- **姿态连续性**：`repair_framing_sequence` 读取 items 的 `scene_text`；
  文本含「站/起身」且不含「坐/蹲」时，对继承 `pose<0.9` 的角色把最后一次
  actor 调用改写为 `pose:1`（本镜无调用则插入增量），再按站姿 band 修机位。
  含坐/蹲冲突词的描述保持 fail-open。
- **补建/重新生成路径补齐景别守卫**：`shot_three_scene_generate` 此前只有
  碰撞 + 槽位锚定，现在在碰撞后调用 `repair_framing_sequence`，输入
  `perspective`、`character_desc`/`【【名】】` 与 `scene_desc`，与拆分同链。
- **截图保鲜**：`three_shot_capture.js` 新增 `hashThreeSceneCode`，截图写回
  `three_shot_ref_code_hash`；只有 hash 与当前代码一致才复用。2026-12-03
  之前的旧截图没有 hash，下次生图前一律自动重拍，避免坏图长期污染。
- **参考图优先级**：`append_reference_legend` 对 `three_shot` 与
  `spatial_reference` 两类 3D 截图统一追加优先级说明——3D 决定机位/站位/
  构图，角色图决定身份外观，场景图只提供材质色调，不得改变结构、人物位置、
  门窗位置与开闭状态。agent CLI 的归一化参考 items 保留 `source_type`，
  否则 `three_shot` 会漏掉该说明。
- **审查口径**（`config/shot_conformity_constants.py`）：门窗开闭状态纳入
  场景空间一致性；3D 截图严重裁切/不可读时 verdict 最多 flawed、不得
  pass；场景照片不得作为门开闭与人物位置依据。

### 24.3 存量与验证

- 故事板3 全板按 location 段重跑景别守卫：7 镜改写机位/姿态；分镜5
  （scene 288）`target y 0.62→1.12`，站姿修复后与旧木椅的碰撞由守卫把
  x 1.2→0.9，复算碰撞/槽位均为 0。
- 相关 Python 235 例通过（framing/collision/补建/参考图/相符审查/首帧分流），
  `three_shot_capture.test.js` 5 例通过；lint 0 error。
- 旧 3D 截图不手动删：hash 缺失会在下次生图前自动重拍。

## 25. orbit 机位穿门墙通用守卫 + 画缘角色/镜像约束（2026-12-03 傍晚，故事板3 分镜6-12）

### 25.1 根因

分镜7/10 等成图与 3D 站位、机位严重不符。审查报告与构图指令显示：

- 程婉 facing=90（朝 +X 看物业师傅），orbit 按「前侧 3/4」把 eye 放到
  +X/+Z，但 +Z 是 z≈6.4 的门墙。`camera_from_orbit` 不看墙体，eye 被写到
  z=6.8/6.48（门墙另一侧），分镜6 甚至到 z=7.7。
- `retreat_limit_dist` 只阻止继续后退，`_retreat_limit_for` 对「本来就在
  墙外」的机位取 `max(wall, start_dist)`，不会把它拉回。于是构图指令出现
  「305门扇位于程婉与镜头之间、最近处距机位 0.2/0.6 米」的错误遮挡事实，
  模型只能把门画开、把人物挪到门边。
- 分镜8 程婉只有右臂在画面右缘，模型直接漏掉该角色；分镜12 出现人物
  左右手/指向镜像。
- 14:49 的旧 3D 截图在机位修正后仍可能被 CLI 生图链路复用；前端 hash 保鲜
  覆盖不到无人值守的 agent CLI 提交。

### 25.2 通用修复（对所有新故事板生效）

- `three_framing.ensure_camera_clear_of_stage`：从 target→eye 射线求第一个
  挡视线高体块；eye 已越过它时，绕 target 按 0/±20/…/±180° 搜索新方向，
  优先保持 ≥80% 原距离且偏转最小，必要时允许回到走廊内侧（180°）；都不可
  行才沿原方向钳到墙前。兼容 tuple 与 dict 两种坐标形态。
- 挂点：`apply_orbit_sequence`（orbit 重算后）与 `repair_framing_sequence`
  （景别修复后）都调用，诊断 `camera_wall_clamped`。拆分、补建/重新生成、
  发布终检等传入 `stage_blocks` 的链路自动覆盖；无体块时 fail-open。
- `_three_shot_ref_item` 比较 `three_shot_actor_visibility.camera` 与当前
  `setCamera`，不一致直接返回 None；`include_color_identity` 同步以「截图
  实际可用」为准，避免文字提到不存在的彩色人偶。
- 构图指令：实测可见但位于左/右侧的角色追加「可见身体局部必须保留，不得
  省略（即使只剩部分身体或手臂）」；新增「人物自身左右手不得镜像，面向
  镜头时右手在画面左侧、左手在画面右侧」通用禁则。

### 25.3 存量与验证

- loc11 段修复 scene289/290/293：eye 分别调整为 (1.42,4.60)、(0.84,5.65)、
  (0.09,6.23)，均不再穿门；全段复算无新增碰撞。
- 真实数据复验：三镜构图指令不再含「门扇位于程婉与镜头之间」，旧截图均被
  判定过期并跳过。
- 相关 Python 185 例通过（framing/orbit/参考图/首帧/审查），lint 0 error；
  13010 于 17:31 重启，页面 200。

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

## 27. 相邻镜越轴（180° 轴线）判定与机位镜像修复（2026-12-08，world311 第1集分镜4→5）

### 27.1 病根：既有守卫全是「单镜内部」检查

真机 2026-12-08 world311 第1集（storyboard 136）：分镜4 机位 `eye=(0.22,1.6,5.21)`、
分镜5 机位 `eye=(2.55,1.5,-0.71)`，两镜共同在画角色都是赵志高、王小胖，机位分居
两人连线轴线两侧 3.11m / 3.20m，绕焦点方位角相差 **176.8°**——观众看到的角色左右
关系整体翻转。

既有守卫（站位碰撞、景别取景、orbit、槽位锚定、`desc_facing_back_conflict` 正反面
诊断）**从不比较相邻两镜的机位关系**，所以这条路径无人拦截；拆分提示词的
「180 度轴线原则」只约束首帧描述文本，不约束 `setCamera`。

### 27.2 判定：按「机位相对轴线的侧」，不按视线夹角

实现：`services/storyboard_spatial/three_axis.py`（社区纯几何层，不 import 商业修复
实现，预览读侧与拆分终检共用）；阈值唯一真源 `config/three_scene_constants.py`
的 `ThreeSceneAxisConstants`。

- **轴线选取**（解析不出即 fail-open 跳过）：两镜共同在画角色 ≥2 → 两人连线
  （`kind='pair'`，名字排序固定方向，防角色互换站位假翻转）；恰好 1 人 → 该角色
  facing 视线直线（`kind='single`）；无共同在画角色 / 跨 location 段 / 跨
  `startScene` / 无代码镜 → 豁免。
- **在画口径**：建轴只认「声明且真实在画」的角色——`characters_present` /
  `character_desc` 常把机位身后的角色也列进去（真机分镜6 `character_desc` 写了
  李卫国，但他站在机位背后），拿声明名单直接建轴会凭空造出轴线并误报。
- **越轴判据**：两镜相机相对各自轴线的带符号侧相反，且两侧离轴距离都
  > `MIN_SIDE_DIST_M`（0.3m，骑轴豁免）。
- **不按视线夹角判**：正反打两镜视线方向天然接近 180°，但相机始终在轴线同侧，
  是合法机位；按视线判会把正反打全部误伤。
- **轴线旋转豁免**：两镜之间轴线方向自身旋转 > `MAX_AXIS_ROTATION_DEG`（60°）说明
  站位重组或角色本人大幅转身（真机分镜3→4：赵志高 facing 247°→40°，机位环位
  +45.5°→+55.0° 均在脸前），属新机位关系，不判。

### 27.3 修复：镜像 + 30° 规则 + 三重校验（失败只落诊断）

对越轴那一镜（本例分镜5）按优先级试候选机位：

1. 机位（eye 与 target）关于轴线**水平镜像** → 落到上一镜同侧，高度/距离/fov 不变；
2. 镜像落点与上一镜绕轴线锚点的方位角不足 30° 时，沿圆弧推开到
   `MIN_SEPARATION_DEG + SEPARATION_MARGIN_DEG`（30°+1°）。**这一步是真机验证补的**：
   纯镜像落点 `eye=(-0.48,1.50,4.93)` 与分镜4 只差 13.5°、间距 0.76m——越轴没了，
   但变成同机位跳切；1° 余量用于吸收 `rewrite_set_camera` 两位小数取整的角度损失
   （不留余量时落库机位实测只有 29.93°）。
3. 候选必须过**三重校验**（`validate_camera`）：原机位在画的角色仍在画；不新增
   「拍后脑」（原机位就在背后的角色不追究）；不穿墙/不出界（eye 不嵌体块、不出
   `world_bounds` 外扩 0.5m、eye→target 视线不被体块遮挡）。
4. 全部候选被拒 → **保留原机位，只落 `axis_crossing` 诊断**（fail-open，绝不产出更差
   的机位）；修复后与上一镜方位角仍 <30° 时追加 `axis_jump_cut_risk`。

链式：修复后的机位作为下一镜的比较基准；`repair_axis_sequence` 纯函数、幂等、
零 LLM。

### 27.4 挂点与界面

- **拆分发布整链终检**（`script_split_engine._repair_axis_crossing`）：唯一写回挂点，
  必须在 `_repair_three_scene_framing`（碰撞/取景/orbit）**之后**——那些守卫都会移动
  机位，越轴只能在最终机位上收敛。修复写回 `final_result`，诊断挂
  `shot['location_diagnostics']` 随 `build_storyboard_scenes` 落库。
- **3D 预览读侧**（`api/storyboard._repair_preview_framing_chain`）：`diagnose_only=True`
  只诊断不改机位（落库 `setCamera` 是机位唯一真源，与景别守卫同口径）。
- **提示词**：`llm/script_parser.py` 在 3D 条款后追加
  `ThreeSceneAxisConstants.PROMPT_CLAUSE`（相邻镜同侧、换侧只能靠走位或过渡镜、
  方位角至少差 30°）。
- **界面**：3D 预览叠加**上一镜机位幽灵视锥**（紫色虚线视锥 + 半透明机位块 +
  「上一镜机位」标签，`makePrevCameraGizmo`；纯函数 `prevShotCamera` /
  `parseSetCamera` 在 `spatial_camera_edit.js`）——越轴只有同时看到相邻两镜机位才
  一眼可辨；头部角标遇 `axis_crossing` 直接显示「越轴 · …」，诊断面板条目短标签
  「越轴 / 已修 / 跳切」。

### 27.5 测试与真机验证

- `tests/services/test_storyboard_spatial_axis.py`（21 例）：轴线选取、真实分镜4/5
  越轴检出、正反打不误伤、骑轴/轴线旋转/主体不同豁免、镜像保距、30° 推开、
  幂等、无代码镜与 `startScene` 断链、三重校验各分支、全部候选被拒时只落诊断。
- `web/tests/spatial_camera_edit.test.js` 追加 `parseSetCamera` / `prevShotCamera` 用例。
- 真机复核（world311 第1集，8 镜）：仅分镜4→5 判越轴（3.11m / 3.20m，方位角 183°），
  修复为 `setCamera(-1.17, 1.5, 4.23, 1.45, 1.07, 2.34, 40)`，与分镜4 方位角差 31°；
  其余 6 个相邻镜对全部合法（含方位角差 143.8° 的分镜3→4——共同在画只有赵志高且
  他本人转身）。

### 27.6 已知边界

- 存量已发布故事板不会自动收敛（本次按用户决策不做历史数据修复）；预览读侧会
  报 `axis_crossing`，由用户在 3D 编辑器里调整，或重拆时由发布终检修复。
- 轴线锚点取两人连线中点（单人取角色站位），30° 规则以它为圆心度量；两镜焦点
  相差很大时「30°」是相对锚点的角度，不是相对各自 target 的角度。
- 单人轴线用 facing 视线直线：角色本人转身超过 60° 即豁免，此时不做判定。
