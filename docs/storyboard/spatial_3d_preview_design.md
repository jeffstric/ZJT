# 分镜 3D 空间：LLM 直出 three.js 代码方案（v2，现行）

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
   （最多两张）。图只用来判断这些大块在哪一侧，不抄照片机位，也不当贴图。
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
- v3 增量链：`_build_incremental_spatial_prompt` 注入上一镜
  `three_scene_code`（来自 spatial handoff），要求继承段首镜基于它增量调整。
- v2 链路：handoff JSON 序列化文本中自然携带上游末镜代码。
- 道具外形不靠把历史 `build` 源码反复塞进 prompt。效果模式且「生成 3D 导演台」开启时，`_build_segment_context` 按已完成段的顺序登记每件道具的唯一 id，prompt 只追加「id + 显示名」（`locked_prop_entries`）。网格源码留在 `locked_prop_builds`，供 `script_split_engine._lock_prop_builds` 在实体 ID 改写之后、取景守卫之前写回：同一 id 的后续镜改成 `moveProp`，换场 `startScene` 则填回第一次的 `build`。模型没写 id 时补 `p3d_N`，并避开本镜已经写出的 id。同一镜里如果先 `makeProp` 再用中文名 `moveProp`，会改成刚才那个 id。同名且不止一件时不按名字猜测；换场时同一个旧名字只接回一次，多出来的同名道具另给新 id。导演台关闭时不登记、不改写。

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

## 4. API

`GET /api/storyboard/{storyboard_id}/spatial-previews`（`storyboard:view`）：

- 优先返回代码载荷：`previews[].three_scene = {kind: "three_code", code,
  is_sequence_start, diagnostics}`；`diagnostic_summary` 汇总 error/warning。
- 存量分镜（只有结构化 spatial_layout，无代码）回退第一期 JSON 载荷
  （企业版空间引擎转换，无许可证 403——预存行为）。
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
- **手里的道具**：`makeProp` / `moveProp` 写了 `hold: '角色名', hand: 'right'|'left'` 时，重放结束后把该道具的中心放到这只手的掌心（GLB 人偶先把该侧手臂摆到身前，再用手骨的实测位置；没有手骨时按 `pose` 数字选回退掌心（约 0.62 弯膝、约 0.55 坐下、1 站立；旧的蹲/坐写法仍换算成同样的高度））。代码里的 y 不再叠加上去。画面描述里的「握着 / 拿着」不会自动变成手持，必须由模型写 `hold`。后续镜 `moveProp` 不带 `hold` 表示放下。尖端要碰到另一件道具时，由模型在 `makeProp` / `moveProp` 写 `aim: '目标道具 id'`。预览只认这个 id，把尖端贴到那件道具表面，杆身从手指向它，不从画面文字猜动词。没写 `aim` 就不转向。预览不会把道具从角色身后搬到面前：角色能看见、膝上搁着或被杖尖抵住的道具，必须由 `three_scene_code` 摆在 `facing` 的前方（水平前方 `(sin(facing°), cos(facing°))`，约 0.25～0.55 米）。放到朝向反方向就是屁股后面，禁止。画面左/右相对镜头，不能为了凑画面左右把道具甩到身后。蹲姿膝上的道具要露在膝盖上方或小腿前方，不能放在胯下或两腿之间，否则会被角色自己的腿挡住。已经在脸前方的道具，预览不再把它拉向身体中心。接口没返回 `scene_desc` 时，用当前故事板里该镜的画面描述补上。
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
  测试保留（存量回退路径仍用）。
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
- 模型取故事板顶栏当前选中的对话模型（`resolveSelectedLlmModel`）。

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

| 挂点 | 位置 | 画幅来源 | 说明 |
| --- | --- | --- | --- |
| 拆分落库（唯一改写机位） | `script_split_engine._repair_three_scene_framing`（实体 ID 改写、道具 id 锁定之后） | `workflow_ratio`（generate-from-script 注入 request_config → `_build_segment_context.three_code_aspect`；直连拆分缺省按 9:16 保守） | 落库前 `repair_framing_sequence` 改写 `setCamera`。坏机位在用户看到 3D 之前修好。跨段继承首镜用 `previous_three_scene_code` 播种 |
| 预览诊断 | `get_storyboard_spatial_previews` → `_repair_preview_framing_chain` | `storyboard.workflow_ratio` | 站位碰撞仍就地修响应（**不动库**、不改 `setCamera`）。景别守卫照算，只把 `framing_repaired` 等诊断写入响应，不改写 `three_scene.code` |
| 生图构图指令 | `storyboard_agent_cli_service.scene_context` | `workflow_ratio` 只用于 `tan_h` | 不调用守卫。`build_directive_for_scene` 的机位是落库 `three_scene_code`。`tan_h` 是投影归一化，不是机位改写 |
| 描述校对 | `llm/desc_side_reconciler._collect_desc_shots` | 段 `three_code_aspect` 只用于 `tan_h` | 不调用守卫。投影与生图指令同一落库机位 |
| 导演台转换 | `storyboard_conversion._repair_scene_three_framing` | `storyboard.workflow_ratio` | 只跑 `repair_code_sequence` 修站位碰撞，不改 `setCamera`，不落库 |

`workflow_ratio` 进 generate-from-script 的 request_config（即 active_key）：
改画幅即视为新生成意图，幂等键语义正确。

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
| 体块（makeStage） | 不参与 | 容器语义（车内/楼梯站位必然嵌在体块里），几何判定必误伤 |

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

诊断 code：`collision_actors_repaired` / `collision_prop_embedded` /
`collision_unresolved`（均 warning，前端诊断列表通用渲染，无前端改动）。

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
- 已知边界：人-道具手持语义不可判（守卫不自动修）；站位无解挤在 <1.3m
  间隙时保留部分推开并提示人工调整；体块容器语义不做碰撞。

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
  （经 `sceneToPromptPayload` 全量写回，three_scene_code 不丢）；
- ensure 时机：批量生成（`submitMissingFirstFrameBatch`，仅补缺失）+ 单镜直填生图
  （`sendDirectImage`）+ 3D 预览之外的任何生图入口都会自动补齐；
- 服务端 `generate_image` 把该截图插到**图片链路参考图首位**+图例「图1是3D空间构图：
  本镜机位视角」。**注入在图片链路而非共享的 scene_context**——防止 3D 人偶截图
  混进视频 multi_reference 参考图。
- 文字构图指令（`three_composition.py`）只写测量：到焦点的米数、高低、
  人和道具的画面左右。不写「右前 / 右后」（旧词表把脸前方误写成右后方），
  不按距离写成特写或中景，不按距离写成在手中或在身旁，
  也不要求离焦点最近的人物当构图中心。画面描述里的三分线不能把左右改到另一侧。
  图1的图例要求成图左右跟这张 3D 截图，场景图只提供材质和气氛。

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

方案：按朝向分 6 桶（60°/桶，桶 0 以 `location.reference_yaw` 为中心）。**v2 口径
（2026-11-19 第三轮）**：|Δyaw| < 90° 走 13.4 原行为（同向偏角的照片误导可接受）；
≥90° 的镜，参考图里的场景项替换为空场景图。**每场景 (location × 画幅) 只保留一张
桶图**——已有任意桶图直接复用（优先桶3/180° 对面视角），绝不新建（纯生成无共同
视觉锚，多张必然互相矛盾）；首张按触发镜机位生成（方位清单程序化 + 材质描述文本
缓存），并带前端渲染的 **3D 俯视鸟瞰图**作 image_edit 参考图锚定空间结构（无鸟瞰
或失败降级纯 t2i；场景照片仍绝不进链路）。机位截图（图1）与文字构图指令不变——
「人物站位与朝向以 3D 空间构图为基准，场景图只提供材质与结构」的分工在桶图下依然成立。

细节（数据契约、prompt 模板、API、测试、v1 真机记录与 v2 决策）见
[scene_plate_angle_cache.md](./scene_plate_angle_cache.md) §0 实施记录（当前口径 §0.6）。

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

## 14. 空间回看（2026-11-07）

第一稿不必一次写准身体上的高度。效果模式且开启 3D 导演台时，段生成写出 `three_scene_code` 后先落检查点，下一个调度 tick 只做一次回看。这样一次调度里仍然只有一次模型调用，不会和段生成抢 `WORKER_STEP_TIMEOUT_SECONDS`。

回看不渲染截图。`three_space_review.py` 按链重放 `makeActor` / `moveProp` / `setCamera`，用 `mannequin_landmarks.json` 里的 GLB 实测（站姿、贴地后的蹲姿）换算髋、膝、脚、手、头的世界坐标，连同道具中心到这些点的距离、机位、画面描述一起发回。头是颈切以上蒙皮顶点的中心：这套人偶没有头骨，头颈权重在 `spine005`。模型只返回坐标 JSON。服务端把它写成 `moveActor` / `moveProp` / `setCamera`，外形和 `build` 不动。手里的道具中心在掌心，坐标补丁不移动它。调用失败、补丁为空或无法解析时保留第一稿。

焦点高度跟这一镜真正在拍的实测点走。拍脸或头部就靠近头，拍灯、膝上的道具或其他物体就靠近那件东西。回看不扫描「脸、低头、特写」来改机位，也不套用记过的眼高。拆分提示里不再写站姿约 1.5、蹲姿约 0.9、坐姿约 1.0，也不再给「对准脸、焦点 y=0.75」的蹲姿正例。提示词不再写「蹲姿膝上 y≈0.45」。正例里的 y 只是第一稿。已生成的分镜不会自动改写，要重新拆分才会走过回看。

同一段里，画面信息不同的两镜不要写成同一个机位。眼睛只挪几厘米，或移动不到本镜拍摄距离的两成、焦点仍是同一个点，观众看到的还是同一个画面。要分开就换距离、高度，或站到主体另一侧。只有这一镜明确延续上一镜、没有新的视觉信息时，才沿用那一镜的眼睛和焦点。一镜内部的「镜头固定」只表示不要在这一镜里推拉。回看会写出本镜眼睛、焦点离上一镜多远；如果更早的某一镜比上一镜更近，把那个距离也写上。模型自己决定改不改 `setCamera`，服务端不按景别词改机位。

场景参考图只附在生成 `three_scene_code` 的那一次拆分上，空间回看不附。条件是效果模式、3D 导演台开启、并且当前拆分模型 `supports_vl=1`。图片来自数据库场景的 `reference_image`（没有单图时用 `reference_images` 的第一张），场景名必须出现在本段剧本里，同一地址只附一次，最多两张。更长的场景名优先；短名如果是某个更长已匹配名字的子串就略过。上一镜已经用过的场景不再附图：用上一段最后一镜的 `location_id` 对照已接受场景注册表，同名或同一个 `location_db_id` 都视为没换场。本段正文里点到的新场景才附图。第一段没有上一镜，仍按名字附图。读取本机 `upload` 目录，解析时不传 `user_id`，避免被限制到 `upload/workflow/{用户}`。压缩复用营销 Agent `fetch_image_as_base64` 的口径：`compress_local_image_to_base64`，`SCENE_REF_IMAGE_MAX_PIXELS=250000`、`SCENE_REF_IMAGE_MAX_SIZE_MB=2.0`，超时用 `IMAGE_STYLE_COMPRESS_TIMEOUT`。交给模型的是 `image_url` 的 data URL，不是 localhost 链接。压缩失败、文件不在本机、或模型不支持视觉时保持纯文字，拆分不因此失败。已生成的分镜不会自动改写，要重新拆分并重启 Python 后才会带上场景图。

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
  不动身体部位（左手/右手）、视线朝向（转向画框右侧）、环境布局（墙在左侧）；
  矛盾时最小改写，返回 JSON；
- **角色标记**：改写落库前，把投影在场角色和原文 `【【角色名】】` 的单层/多层括号收成正好两层。方位校对模型常把标记收成 `【角色名】`，分镜页会因此对不上角色库；
- **fail-open**：LLM 失败/响应不可解析时保留原描述返回 0，拆分不中断；
- **预筛**（三条任一命中即送 LLM，全为确定性检测）：
  - 描述含「左/右」二字素 → 可能有横向方位矛盾（字素级完备、非短语枚举）；
  - 3D 在场角色未在描述提及 → 可能有缺席角色（补齐）；
  - 描述以【【】】提及的角色被投影判完全出画 → 描述-3D 矛盾（检测器
    `mentioned_frame_conflicts`，2026-11-18 新增——真机第1集分镜1：机位
    只框一人、描述三人中景且无方位词，旧两条预筛整镜跳过，「画他」与
    「不要画」同时进生图提示词）。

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
