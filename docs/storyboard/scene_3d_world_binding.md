# 场景级 3D:生成侧世界绑定 + 取景「至少一人可见」不变量(商业实现)

> **迁回说明（2026-12-13）**：本文档描述的 3D 空间实现已整体回迁社区仓（`services/storyboard_spatial/` 与 `services/shot_conformity/`，经 `services/storyboard_spatial/commercial_provider.py` 注册、许可证门控不变），本文随之自主企业仓 `enterprise/doc/` 迁入；文内实现路径已改写为主仓路径，对仍留在企业仓的文档（如 `enterprise/doc/spatial_docs_migration.md`）的引用保持原样。


> **迁移说明(2026-12-08)**:本文是商业实现细节的承载文档,内容自社区主仓
> `docs/storyboard/scene_3d_world_binding_design.md` 迁入(该文档属社区仓,不随商业包
> 分发)。分层判据见本仓 `doc/spatial_docs_migration.md`:社区保留数据契约、几何测量
> 口径、预览与手动编辑、普通生图链路;**生成链路编排、守卫修复算法、提示词资产原文、
> 阈值参数**留在本文。
>
> 迁入时**保持原文措辞**(搬移而非改写),只补充节首迁入标注与路径归属说明。
> 原章节号在社区文档中保留占位(指针块),因此社区文档里的 `§N` 交叉引用仍可解析。

社区文档保留了**结果层**:诊断码语义、字段结构、界面可见行为、用户可见的一般限制;
本文写的是**怎么算出来的、怎么修的**。

路径归属标注:`主仓 ...` 指社区仓根,`企业包 enterprise/...` 指本企业仓(本仓根)。

## 代码归属索引（主仓 / 企业包）

> 本节为迁入时补的索引（不占原文编号；原文 §0 起自下一节）。

| 本文章节 | 主题 | 主要实现(主仓 / 企业包) |
| --- | --- | --- |
| §0 | 生成侧世界脱钩与取景守卫缺兜底的三层根因、证据与连带缺陷 | 主仓 `api/storyboard.py`、`services/script_split_engine.py`、`llm/script_parser.py`;企业包 `services/storyboard_spatial/` |
| §1 | 三条目标不变量(世界绑定 / 取景下限 / 诊断可达) | 主仓 `services/storyboard_spatial/`(解析与测量公共层) |
| §2 | 改动设计总则与实施状态(2026-11-21) | 主仓 `services/script_split_engine.py`、`api/storyboard.py`;企业包 `services/storyboard_spatial/` |
| §2.1 | P0-A 生成侧世界注入(上下文块 + 提示词小节) | 主仓 `services/script_split_engine.py`、`llm/script_parser.py`;提示词资产原文在企业包 `services/storyboard_spatial/split_prompts.py` |
| §2.2 | P0-B 取景守卫「0 人可见」救援(含 2026-11-25 修订) | 企业包 `services/storyboard_spatial/three_framing_repair.py`;测量公共层在主仓 `services/storyboard_spatial/three_framing.py` |
| §2.3 | P1-C 发布整链终检(按 location 段切片) | 主仓 `services/script_split_engine.py`;企业包 `three_framing_repair.py` / `three_orbit.py` / `three_space_review.py` |
| §2.4 | P1-D 诊断可见性 | 主仓 `api/storyboard.py` |
| §2.5 | P1-E 世界一致性几何校验 | 主仓 `api/storyboard.py`;阈值常量在主仓 `config/three_world_binding_constants.py` |
| §2.6 | P2-F 道具 makeProp 回收注入 | 主仓 `services/script_split_engine.py`;企业包 `services/storyboard_spatial/prop_build_registry.py` |
| §2.7 | 布景件 id 与剧本道具 id 冲突检测 | 主仓 `services/storyboard_spatial/three_code.py`、`api/storyboard.py`;企业包 `services/storyboard_spatial/location_world_generate.py` |
| §2.8 | 存量数据处置 | 主仓 `api/storyboard.py`(存量分镜不自动改) |
| §3 | 实施红线(属商业判定的条目) | 企业包 `services/storyboard_spatial/three_framing_repair.py` |
| §4 | 测试清单(守卫与生成侧) | 企业包 `enterprise/tests/services/`;主仓 `tests/api/test_decompose_locations.py` |
| §5 | 真机验证清单(依赖商业守卫的项) | 企业包实现 |

> 主仓侧只保留解析与测量公共层(`services/storyboard_spatial/three_code.py` /
> `three_framing.py` / `three_axis.py`)与编排入口(`services/storyboard_spatial/__init__.py`
> 委托到企业包 Provider);取景修复(`three_framing_repair`)、站位碰撞(`three_collision`)、
> 提示词资产(`split_prompts`)、空间回看(`three_space_review`)、世界自动生成
> (`location_world_generate` / `world_builder`)、道具 build 注册表(`prop_build_registry`)
> 都在企业包。

**引用路径归属对照**(下文表格与正文里的模块名按此读):

- 主仓 `services/storyboard_spatial/three_framing.py`——解析/测量公共层(band 查表、画幅归一、投影);
- 企业包 `services/storyboard_spatial/three_framing_repair.py`——取景修复实现(拉远/后退/救援/可见数);
- 主仓 `services/storyboard_spatial/three_code.py`——代码解析与归一、布景件 id 命名空间;
- 主仓 `services/script_split_engine.py`——拆分与发布编排;
- 主仓 `llm/script_parser.py`——提示词装配(资产原文在企业包 `split_prompts.py`);
- 主仓 `api/storyboard.py`——分解/落库/诊断落库;
- 主仓 `config/three_scene_constants.py`、`config/three_world_binding_constants.py`——阈值常量;
- 主仓 `web/js/storyboard/spatial_3d_preview.js`、`web/js/storyboard/spatial_camera_edit.js`、
  `web/js/storyboard/three_shot_capture.js`——前端;
- 企业包 `services/storyboard_spatial/`——`split_prompts`(提示词资产)、
  `three_orbit`、`three_space_review`、`prop_build_registry`、`location_world_generate`、
  `world_builder`。

---

## 0. 背景与根因(已定谳,证据齐全)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**案例**:故事板16 分镜5(storyboard_scene id=796,拆分任务69,2026-11-21)——3D 预览看不到任何角色。

**证据脚本**(一次性排查脚本,只读可弃,**不随仓库分发**,原写在主仓 `temp/` 下):
`inv_scene796_framing.py`、`inv_prop_distribution.py`、`inv_scene_plate_20261121.py`。

### 0.1 现象

分镜5 的 3D 预览看不到两个角色:画面只余头顶名字牌、道具占位球、贴机位角色的一只手臂;
机位在旧世界尽头墙**外 0.76m**(eye z=3.76 > 墙 z=3.0)穿墙看屋。
生图构图指令把两名角色标为「画面左侧/右侧(画内)」,与预览观感矛盾;3D 机位截图(three_shot_capture.js
按落库 setCamera 渲染)同样无角色像素,且【站位身份标识】颜色行与画面矛盾。

### 0.2 三层根因

| 层 | 根因 | 关键证据 |
|---|---|---|
| ① 取景语义缺口 | LLM 原始机位 eye(-0.6,1.55,2.6)→target(0.8,1.3,0.5) 指向两人之间空地,李卫国画外左 23.5°、王小胖画外右 24.7°(9:16+fov45 水平视场仅 ±13.1°)→ 守卫 aimed+后退到中景上限 4.0m **触顶**(app.log:48395/48485「后退达到上限」),落库机位 (-1.46,1.55,3.76)→(0.93,1.12,0.55) 与修复算法逐步复算**逐位吻合**;触顶后两人夹角仍 16.9°/14.8° > 13.1°,中心出画 0.26m/0.14m。既定语义「景别上限优先于全员入画,触顶接受部分出画」(`three_framing.py:78-90`,2026-11-16 拍板)对「画面内 0 人」**没有任何兜底**;两人相距 2.33m,中景档内几何无解(同时入画需 6.4m) | 守卫修复日志存在(修正此前「静默放行」误判);回看续跑路径有复跑守卫(`script_split_engine.py:806`),QC 重生成候选均过守卫 |
| ② 生成侧与世界脱钩 | **LLM 拆分全程看不到 location.three_scene_code**:段上下文唯一空间代码是 `previous_three_scene_code`=本任务上一段尾镜(`script_split_engine.py:2612-2620`),首段无 handoff。LLM 按「场景描述+场景照片」重新发明房间(照片确实附了,app.log 16:59:52;提示词 `llm/script_parser.py:568`「房间轴线以照片为准」)——本次发明 6×8、门在前墙 z=+4;发布「非空则复用」(`api/storyboard.py:962-985`,决策点#5)丢弃新布景但**保留坐标**;渲染世界是 4.2×6、门在近墙 z=-3 的旧房间 → 王小胖「跨进门槛」站在房间中部、机位退到墙外 | DB world vs seg1 物化布景一手对照;scene 792 prompt_json **无 location_diagnostics 键** |
| ③ 判定口径差掩盖矛盾 | 守卫/构图指令 `screen_side` 带 **0.35m 身体半宽余量**(`three_composition.py:177-224`)→ 出画角色标「画面左/右侧(画内)」、颜色行照常输出;前端空景诊断 cameraDiag 用**躯干点无余量**口径(`spatial_3d_preview.js:1956-1965` 镜像 `spatial_camera_edit.js:211-255`)→ 实际会报「机位视野内无角色」,但只提示、不拦、不修(方案A:落库 setCamera 唯一真源) | 17:34 生图构图指令 vs 预览截图;守卫 band 口径(±0.35 半角点+1.12 余量)与躯干点口径结论相反 |

### 0.3 连带缺陷

- **道具定义随裁镜丢失**:任务69 的 12 候选镜仅 8 镜落库(seg1 s002、seg3 s002、seg4 s002、seg5 s002),
  prop_003 衬衫 / 004 领带 / 005 眼镜 / 006 保安制服的 `makeProp`(含 build)在被裁镜里;在库镜只剩
  `moveProp` → 前端隐式创建回退 **0.16m 青绿占位球**(`spatial_3d_preview.js:802-811`)。
  实测:发布链仅「保安帽」(792)、「半根香蕉」(796) 有真实外形。
- **诊断链路断裂**:`location_world_reused` / `location_world_reused_drift`(面积偏差 25.2㎡ vs 48㎡ ≈90%,
  远超 30% 阈值)挂在内存 shot 字典的 `location_diagnostics`(`api/storyboard.py:944`),**prompt_json 落库
  不含该字段、日志不打**——「由用户在场景编辑器裁决」(设计文档 §8 跨集布景漂移条)这一环从未发生。

---

## 1. 目标不变量

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

1. **世界绑定**(用户要求:「剧本拆分时,使用的场景必须和世界中的场景一模一样」):
   重拆(该场景 world 已存在)时,LLM 生成的分镜代码必须与世界同坐标系——LLM 看得到世界代码、
   以世界为唯一布景、站位/机位落在世界地面范围内。首拆(world 空)维持「发明→上提」契约不变。
2. **取景下限**:任何落库分镜的 3D,画面内**至少 1 名必须入画角色躯干可见**(口径与前端
   cameraSeesActors 一致)。守卫确定性放宽也要做到;确实做不到时必须产出 error 诊断。
3. **诊断可达**:世界漂移/重摆布景/站位越界/机位出界/空景等一致性诊断必须同时可达:
   发布日志 + 落库 prompt_json + 预览诊断面板。

---

## 2. 改动设计(P0 → P2,按序实施)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

> **实施状态(2026-11-21)**:P0-A/P0-B/P1-C/P1-D/P1-E/P2-F 全部落地,新增测试
> 全部通过(守卫 34、engine 世界绑定 7、parser 场景参考 11、分解落库 10),
> handoff 回归面 5 个失败均为存量(与改动无关,stash 对比失败集合一致)。
> P2-F 数据源核实结论(真机任务 69):段 checkpoint accepted parsed_result
> 保留全部 12 镜(含未落库镜),prop_002 帆布包 build 可完整回收 → 选**完整注入**;
> prop_006 保安制服连被裁镜也未写出定义 → 保持现状(占位球 + 既有隐式创建诊断)。
> P1-C 挂点微调:终检与 P2-F 注入放在**分解显式执行之后**(build 之前)——
> 发布分解从 build_storyboard_scenes_from_parsed_script 内部拆出来先跑,
> 终检/注入作用于**分解后的真实落库链**(若在分解前,验证的不是落库产物,
> 且注入的 makeProp 定义写进段首镜布景区会被「非空则复用」剥离丢弃)。

### 2.1 P0-A 生成侧世界注入(不变量 1)——✅ 已实施

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `services/script_split_engine.py`(`_build_segment_context`、注入与截断)、
主仓 `llm/script_parser.py`(上下文块装配与挂点);**提示词资产原文**在企业包
`services/storyboard_spatial/split_prompts.py`(`_build_location_worlds_prompt`)。

**数据流**——`script_split_engine.py` `_build_segment_context`(约 :2600-2668)新增键 `location_worlds`:

```python
context["location_worlds"] = [
    {"name": <场景名>, "world_code": <location.three_scene_code 全文>}
    for 该 world_id 下 three_scene_code 非空的 location
]
```

- DB 读取放 `asyncio.to_thread`(AGENTS.md 规则1);
- `enable_three_scene_code=False` 时跳过(零开销);
- 数量控制:全部注入(单剧本场景数有限);**单个 world_code > 8KB 时截断并 logger.warning**
  (防异常膨胀;正常 1.5KB 级;阈值常量在主仓 `config/three_world_binding_constants.py`);
- 首段同样注入(首段无 handoff,world 是它唯一的房间依据——这正是修复点)。

**提示词**——`llm/script_parser.py`:

- 空间上下文块构建处(:647-670 一带;segment_context_block 组装 :2254-2256)新增
  「场景权威 3D 布景世界」小节,逐场景输出 world 代码全文,并附规则文案:
  - 已列出场景 = 已有权威世界:**段首镜 `startScene('场景名')` 行之后禁止写任何
    `makeStage` / 固定 `makeProp` / `addGround`**(渲染时世界自动叠加);直接写
    `makeActor` / `moveActor` / `moveProp`(手持) / `setCamera`;
  - 所有站位与机位坐标必须落在世界地面范围内;**门洞 = 世界代码中相邻墙段之间的地面缺口**,
    家具方位以世界代码为准;
  - 角色入场动线必须经过该门洞,禁止凭空出现在屋内;
  - `setAnchor` 由系统管理,**禁止 LLM 写**;
  - 场景照片降级为材质/氛围/家具样式参考,**不再作为房间轴线与门位依据**
    (优先级:世界代码 > 照片);
  - **未列出**的场景(world 空的首拆)维持现条款:按照片自建布景。
- 与静态 `THREE_SCENE_CODE_REQUIREMENTS`(:568)的冲突消解:由上下文块显式声明
  「对下列场景,首镜条款中『摆出布景』的要求不适用,只保留 startScene 行」;
  静态条款文本不改(保持无上下文时的行为完全一致,script_parser 既有测试不破)。

**分解兼容**——`api/storyboard.py` 分解循环(:893-1066):

- world 非空分支的剥离逻辑必须兼容「段首镜无布景可剥」(有则剥、无则跳过,天然 fail-open;
  实施时核对现剥离实现并对「无布景」路径补测试);
- LLM 违约仍写布景 → 照旧剥离,并追加 error 诊断 `location_stage_conflict`(见 2.5)。

**链语义影响面(逐项确认为零改动)**:

- 取景/碰撞守卫:`parse_three_code` 只取 actors+camera,不消费布景;段首镜仍写 startScene 行,
  链 reset 语义保持(**2026-11-24 起不再成立,见本节末修订**);
- 坐标回看 digest(`three_space_review._replay`)、QC 空间校验:同上,不依赖布景行;
- 预览分段判定 = `startScene` ∪ location 变更(`api/storyboard.py:3864-3869`),不受影响;
- 渲染 = world ⊕ 段内增量,与现状分解后完全一致。

> **2026-11-24 修订(故事板 18 分镜 6/7/8 事故排查)**——本节提示词部分有三处与原设计不同:
>
> 1. **世界小节只注入一处。** 原实现把 `_build_location_worlds_prompt` 同时挂在
>    `_build_incremental_spatial_prompt`(v3 增量空间意图块末尾)和 three.js 代码条款
>    (`three_code_block`)两处,世界代码全文与规则在每条提示词里各出现两遍(任务 76 实测
>    每段多出约 6500 字符)。v3 块声明的是二维空间意图,用不到 three.js 米制代码,现只保留
>    代码条款内的一份;继承段的「上一镜 three_scene_code」原本也是两份,同理只留一份。
> 2. **「段首镜仍以 startScene 开头」改为「空间序列首镜」。** 原文与静态条款第 1 条
>    (本段第一镜与上一镜同场景连续时不是序列首镜)、第 2 条(后续镜禁止 startScene)、
>    物化校验(继承段且上游带代码时首镜不要求 startScene)互相矛盾,模型行为分裂
>    (全库 131 个继承段首镜:73% 不写、27% 写;两头都踩的如任务 72 段 2 首镜写成
>    「startScene + 只有 moveActor」——清空了上游种子状态又不重建角色)。现统一为:只有
>    空间序列首镜(剧本第一镜 / 场景切换后的第一镜 / 上一镜没有代码)写 startScene;与
>    上一镜同场景连续的本段第一镜不写,只写增量。不写 startScene 时上游尾镜的种子状态
>    得以保留;未经 makeActor 的角色由重放的隐式创建语义兜住(`three_collision.
>    replay_actor_colors` 注释与 2026-11-18 真机案例),段内守卫因种子不全而漏掉的
>    角色由发布前整链终检(无种子、从首镜重放)兜住。
> 3. **「下方 three.js 空间代码条款」改为「上方」**:去重后世界小节只出现在代码条款之后。
>
> 另:效果模式且开 3D 时,JSON 输出示例的两个示例镜头各补一行 `three_scene_code`
> (`_inject_three_code_example`;此前 system prompt 与「必须严格按照」的示例都不含该
> 字段),非 3D 调用的示例不变。

### 2.2 P0-B 取景守卫「0 人可见」救援(不变量 2)——✅ 已实施

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:企业包 `services/storyboard_spatial/three_framing_repair.py`
(`visible_actor_count` / `covered_actor_count` / `repair_camera_framing` /
`repair_framing_sequence`;主仓 `services/storyboard_spatial/__init__.py` 委托到企业包 Provider);
主仓 `services/storyboard_spatial/three_framing.py` 提供 band 查表与投影公共层。

**新增纯函数**(`three_framing.py`):`visible_actor_count(camera, positions, aspect) -> int`

- 每角色躯干代表点 `(x, 1.1, z)`,单点、无余量、近深复用 `FRAMING_MIN_DEPTH`;
- 投影公式与前端 `cameraSeesActors`(`spatial_camera_edit.js:211-255`)一致,
  注明两侧同步义务(与 `_frustum_tans` 既有镜像惯例同,three_framing.py:20-22);
- 注意:与「完整入画」(band 四角 + 1.12 余量)是**两个口径**——本函数只服务不变量与诊断,
  不改动 band 修复几何。

**`repair_camera_framing` / `repair_framing_sequence` 改动**:

1. OTS 整镜跳过分支(:711-729)与「全员贴机位 fail-open」分支前先探可见数:
   **≥1 → 一切维持现状**(2026-11-17 跨肩构图、部分覆盖保留等全部拍板不动);**==0 → 进入救援**;
2. 救援路径:贴肩者(<0.8m)从 band 名单剔除(前景肩膀语义保留,不纳入 band),剩余(或全员)
   走既有 aimed+后退;**后退到达 `SHOT_TYPE_MAX_DIST` 触顶后不再停止**——继续沿视线后退,
   直到 `visible_actor_count ≥ 1` 或 `FRAMING_MAX_EYE_DIST`(28m);退满仍 0 可见(角色全在
   相机后方等极端)→ target 对准最近角色质心重新后退探测;
3. 诊断:
   - 救援成功 → warning `framing_visibility_relaxed`:「〈景别〉上限 X 米触顶后画面内无角色,
     放宽后退至 Y 米保证主体可见」;
   - 救援后仍 0 → error `framing_no_actor_in_frame`(shot_ref 定位)。
4. 依据:真实成片景别走 shot_type 文字提示词、**不消费 setCamera**(three_framing.py:15-17
   既有注释)——放宽后退不破坏成片景别,只把 3D 预览/生图构图参考拉回「有主体」。

#### 2.2.1 2026-11-25 修订:后退限位 + 入画口径统一(真机故事板18 分镜4/5)——✅ 已实施

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**事故**:任务77 seg_0002 两镜中景双人,李卫国 (1.35,0.6) 在长凳旁、王小胖 (0.2,-3.6) 在门口,
纵深相距 4.3 米;大模型原稿机位在室内(分镜5 eye(-2.5,1.6,0),距焦点 3.35m),9:16 竖屏
(FOV45 水平半视场 13.1°)下两人分居视轴 +30°/-32°、全出画。救援沿视线放宽后退且不读墙,
把机位推出右墙(x=-3)外 4.8m、退到 9.47m;同一镜又在救援与主路径之间来回翻转
(9.30 → 4.52 → 9.47,每跑一次翻一次),描述被校对器改写成「画面中暂无人入画」却挂着两句对白。

**修订**(全部在 `three_framing.py`,纯函数;常量在 `config/three_scene_constants.py`
的 `ThreeSceneFramingConstants`):

1. **后退限位** `retreat_limit_dist`:机位沿视线水平反方向后退时,射线遇到「挡视线的布景体块」
   (竖直区间与 eye 高度→焦点高度的视线高度带相交:墙/高柜/隔断;地面、长凳、台面、门楣不挡)
   即停在其内侧 `RETREAT_WALL_CLEARANCE`(0.1m)。主路径拉远与救援共用;限位不低于起始距离——
   原机位本来就在墙外(模型写的)只许停、不许被往前挪。体块来自 `item['stage_blocks']`
   (拆分侧 `_attach_stage_blocks_to_items`,预览侧 `_repair_preview_framing_chain` 补传);
   拿不到体块(legacy 段 / 容器场景)= 不限制(fail-open)。
2. **入画口径统一** `covered_actor_count`(band 完整入画的角色数):主路径「部分覆盖保留」与
   救援停止条件读同一个数(≥1 = 构图成立)。此前救援按 `visible_actor_count`(躯干单点、
   真实画框)停在画缘细条,主路径按 band 判「太远」再推近 → 翻转。
3. **空景判定**:进救援的条件从「躯干可见数 == 0」改为「躯干可见数 == 0 **且** 完整入画数 == 0」。
   紧特写只拍到头肩时躯干点 (y=1.1) 在画框下方、band 却完整入画——不是空景,不再被救援拉远。
4. **过远推进保护**:推近每一步都必须仍全员完整入画(按不放宽的真实画框
   `FRAMING_PUSH_GUARD_MARGIN` 判,比入画判定的 1.12 放宽视锥多留一圈回滞带,防落库两位
   小数漂移);再近一步就有人出画则停,一步都推不动 = 保留原机位。
5. **出口兜底**:主路径产物若是空景(重瞄 + 触顶/到墙后全员出画),对产物再走一次救援——与
   下一轮守卫看到这台机位时做的完全相同,保证同一输入每轮结果一致(幂等)。
6. **同框无解时**:到墙/退满仍无人完整入画 → 焦点改对**离原焦点最近**的角色(原焦点 = 模型认定
   的「这一镜真正要拍的东西」;按重瞄后的质心选人在分镜4/5 上是 3mm 之差的平局),只拍他,
   其余在画外。

**诊断变化**:

| 诊断码 | 级别 | 触发 |
|---|---|---|
| `framing_visibility_relaxed` | warning | 不变;到墙时文案带「(已到墙体)」 |
| `framing_rescue_retargeted`(新增) | warning | 场景范围内无法同框,机位改为只拍离原焦点最近的一名角色,点名画外角色 |
| `framing_visibility_rescued`(新增) | warning | 只把焦点对准角色质心就成立,机位没动(此前报成「后退至 X 米」) |
| `framing_no_actor_in_frame` | error | 到墙/退满仍无人完整入画;文案点明「被场景墙体挡住」 |
| `framing_repaired` | warning | 不变;到墙时尾注「(已退至墙体)」 |

**真机几何重放**(主仓 `temp/_invest_sb18_shot5/replay_fixed.py`,一次性排查脚本、**不随仓库分发**;
任务77 seg_0002 三镜 + location 10
世界):分镜4 机位留在原位 eye(-1.8,1.5,-2.2)、改拍王小胖(2.51m);分镜5 留在 eye(-2.5,1.6,0)、
改拍李卫国(3.92m);第 2 轮起三镜零改动。

**未做(用户未选)**:一致性诊断(`location_camera_outside_world` 等)仍在发布终检**之前**算,
终检改过的机位不会重算诊断——分镜5 落库机位在墙外却没有出界告警即此因。

### 2.3 P1-C 发布整链终检(覆盖合并/裁镜后的真实链)——✅ 已实施(挂点微调见 §2 开头)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `services/script_split_engine.py`(`step_publish` 挂点、终检调用、纯函数入
`to_thread`);企业包 `services/storyboard_spatial/three_framing_repair.py`
(`repair_code_sequence` / `repair_framing_sequence`)、`three_orbit.py`(`apply_orbit_sequence`)、
`three_space_review.py`(正反面诊断链)。

**动机**:发布合并会裁镜(12→8),被裁镜的 moveActor/makeProp 从链上消失,后镜继承的链状态
与守卫当年验证的版本不同;对**真实落库链**复验才能闭环全部写路径(QC 修正轮、回看补丁、裁镜、
未来新增写路径)。

**挂点**:`script_split_engine.py` `step_publish`(:1995),在结构硬门禁(:2100-2108)之后、
`build_storyboard_scenes_from_parsed_script`(:2166 调用)之前:

- 对 final_result 全部镜头按发布顺序整链重放 `repair_code_sequence` + `repair_framing_sequence`
  (纯函数、幂等、零 LLM)；
- items 的 shot_type / in_frame_names 从 final_result shot 字段取(复用 `_in_frame_names_for_shot`
  的 characters 映射逻辑,publish 时 characters 在 final_result.characters)；
- aspect = storyboard.workflow_ratio(:2196 已取 sb)；
- 2026-11-21 增补(actor_stage_collision_handoff.md C-3①):终检输入追加体块数据——
  分解后每镜 `db_location_id` 已知,`_load_stage_blocks_by_location`(to_thread 查库)把各
  location 的布景世界解析成 `{location_id: [blocks]}` 传入,守卫据此判定「站立角色嵌家具」
  (判定口径/诊断码/数据流详见 spatial_3d_preview_design.md §12.6)；
- 修复写回 final_result(随后入库),诊断逐条 logger.info；
- 纯函数放 `to_thread`,不阻塞事件循环。

> **2026-12-07 修订:终检按 location 段切片(段首清空链状态)。** 原实现把全部镜摊平成
> 一条链重放,而分解后分镜代码已无 `startScene(`——链状态只在 `startScene(` 清空,于是
> 上一个场景的角色会留在链状态里进入下一个场景:体块守卫按**本镜 location 的世界**判定
> 「嵌家具」,把泄漏角色挪出来并往本镜**插入 `moveActor`**(真机 world311 第2集分镜14:
> 分镜13 天台的苏雨晴被写进分镜14 凌云大厦门口,同板 55 镜共 19 处;详见
> spatial_3d_preview_design.md §23.5)。现按
> `three_code.location_segment_starts`(与读侧 `_build_location_segment_map` 同口径)
> 切段,逐段跑 `repair_code_sequence` → `repair_framing_sequence` →
> `apply_orbit_sequence`;同段的体块链(`_attach_stage_blocks_to_items`)、正反面诊断链
> (`_append_desc_facing_back_diagnostics`)、道具 build 回收注入
> (`_reinstate_prop_builds_from_checkpoints` 的 `defined`)一并按段重置,并新增发布期
> 诊断 `three_code_entity_not_in_segment`(本镜增量引用本段链上没创建过的实体 → warning)。
> 回归:`tests/services/test_script_split_segment_chain.py`。

> **2026-12-20 修订:发布终检对非故事板来源(画布直拆)同样执行。** `step_publish` 对
> `source != "storyboard"` 的任务(视频工作流直拆)原先在函数开头直接标记完成,本节的
> 终检与越界钳制、越轴守卫、道具回收注入都挂在其后,画布直拆从不执行(真机 2026-12-20
> 画布工作流 14:GLB 房间进深 4.5m,拆分模型把角色摆到 z=2.6,导演台人偶站在墙外;同一
> 代码干跑 `_clamp_three_scene_bounds` 可修,只是没被调到)。现把终检拆成与任务来源
> 无关的两段:`_run_publish_guard_repairs`(参照物锚定 → 整链取景复检 → 越界钳制 → 越轴守卫 →
> 道具回收注入;只读库,修复就地写回 final_result)与 `_append_publish_final_diagnostics`
> (终检后口径的四项诊断,带去重)。故事板路径的调用顺序与落库时机不变(世界分解 →
> 守卫 → 有修复才落库 → 诊断 → 物化分镜);画布直拆经 `_finalize_non_storyboard_split`
> 在标记 completed **之前**过一遍,有改动才落库 `final_result_json`(最终结果接口只在
> completed 后可取,前端拿到的即终检后代码),终检异常 fail-open 放行。世界分解
> `decompose_parsed_three_codes` 有 DB 副作用,仍只在故事板路径执行。回归:
> `tests/services/test_script_split_publish_final_check.py`。注意:钳制只保证
> 「不出房间」,不修正语义上的站错侧(上例的卷帘门在 z≈-2.17)——由下一条修订处理。

> **2026-12-20 修订:GLB 场景参照物锚定守卫(`services/storyboard_spatial/glb_object_anchor.py`)。**
> 同一事故里提示词带着「顶部卷帘门在 z=-2.17」的世界坐标元数据,模型仍按「门在南墙」把
> 角色摆到 z=2.6:钳到 z=1.95 后人还在房间的另一头,朝向也是反的。体块世界的固定件锚定
> (`three_slot_anchor`)靠关键词从槽位文本猜 fixture,刻意只认触碰类、不做家具邻接修正
> (怕误伤走位);GLB 场景的固定件只存在于 `spatial_json`,同样不能猜。本守卫改为
> **由模型显式点名、服务端只校验自洽**:
>
> - **约定**:场景带空间元数据时,拆分主调用、缺码补写(`_retry_missing_three_codes`)与
>   单镜补建(`shot_three_scene_generate`)的 3D 条款在「世界坐标空间元数据」小节之后追加
>   `build_glb_anchor_clause()`:角色站位以清单里某件物体为依据时,在该角色
>   `makeActor/moveActor` 的 options 里写 `near: '<物体名>'`(名称与清单逐字一致),坐标由
>   该物体的位置与尺寸推算;没有参照依据的角色不写 `near`。
> - **校验与吸附**(`snap_code_actor_anchors`,纯函数、幂等、零 LLM):每个角色只看本镜
>   **最后一次** `makeActor/moveActor`。声明 `near` 的站位离该物体占地(XZ 矩形,旋转
>   物件按其局部坐标)超过 `ThreeObjectAnchorConstants.MAX_ANCHOR_DISTANCE_METERS`(2.5 米)
>   → 视为坐标写反/写飞,吸附到物体旁:占地外 0.5 米,沿角色偏得更远的那根轴;落在角色
>   当前一侧,房间范围已知而该侧出房间时改落另一侧;贴地薄物件(地垫)直接站到它上面。
>   吸附前后分居房间中心两侧(模型把房间摆反了)→ 朝向沿该轴镜像(「背朝卷帘门、面向
>   房间」吸附到真实的卷帘门后仍面向房间)。
> - **不动的情形**:已在物体旁;没写 `near`;`near` 的值不是引号字符串;点名的物体不在
>   清单或匹配到多件(先归一后精确匹配,再做唯一包含匹配:「卷帘门」↔「顶部卷帘门」)。
>   后三种出告警 `three_code_anchor_object_unresolved`。吸附出 `three_code_anchor_snapped` /
>   `three_code_anchor_facing_mirrored`(warning,不阻断落库),挂 `shot.location_diagnostics`。
> - **挂点与顺序**:发布终检 `_run_publish_guard_repairs` 的最前(参照物锚定 → 整链取景
>   复检 → 越界钳制 → 越轴守卫 → 道具回收注入)——人先挪到位、机位再对准;故事板与画布
>   直拆共用,只收 `glb_url` 非空的场景(`_load_glb_anchor_objects_by_location`,同步查库
>   走 `to_thread`)。单镜补建/重新生成路径在守卫链最前同口径执行。
> - **阈值取舍**:误报(模型把 `near` 写松、把本来站对的人挪走)比漏报代价高。2026-12-20
>   库内 14 个带元数据的 GLB 场景、176 件非贴地物体:房间摆反的偏差中位数 3.3~4.3 米,
>   2.5 米覆盖约六到七成(2 米约七到八成);事故镜偏差 4.69 米。
> - **可观测性**:模型不写 `near` 时坐标一律不动,守卫无从校正。发布日志
>   `参照物锚定:GLB 场景镜 N、角色调用 N、点名 near N、有诊断 N 镜`,点名数明显少于
>   调用数即模型没按约定写。**存量代码没有 `near`,本守卫对已拆分的结果不生效**(不
>   回溯);提示词是否足以让模型照约定写,须经真实拆分验证。

### 2.4 P1-D 诊断可见性(不变量 3)——✅ 已实施

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `api/storyboard.py`(分解循环的 shot_diagnostics 组装与
`prompt_json['location_diagnostics']` 写入、逐条 `logger.info`);守卫诊断复用既有通道,
前端零改动。

- **分解诊断落库**:`api/storyboard.py` 分解循环的 shot_diagnostics(:926-1066 一带:
  world_created / world_reused / world_reused_drift / anchor 来源 / 2.5 新增项)在
  prompt_json 组装点(:1214+)写入每镜 `prompt_json['location_diagnostics']`,
  并逐条 `logger.info`(当前两处皆无——scene 792 实测无此键);
- 守卫新诊断(`framing_visibility_relaxed` / `framing_no_actor_in_frame`)经既有通道自动进
  预览面板(`_repair_preview_framing_chain`,api/storyboard.py:4005-4088 复用同一守卫函数)
  与拆分/发布日志,前端零改动。

### 2.5 P1-E 世界一致性几何校验(新诊断,warning 起步,fail-open)——✅ 已实施

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `api/storyboard.py`(分解循环 world 非空分支追加诊断);
阈值常量在主仓 `config/three_world_binding_constants.py`(`ThreeWorldBindingConstants`:
`ACTOR_BOUNDS_INSET` / `CAMERA_OUTSIDE_MARGIN`)。

分解时(world 非空分支)对每镜追加:

| 诊断码 | 级别 | 条件 |
|---|---|---|
| `location_stage_conflict` | error | world 已存在而本镜仍写 `makeStage`(LLM 违约;剥离照旧) |
| `location_actor_out_of_bounds` | warning | makeActor/moveActor 的 x/z 超出 `world_bounds(existing_world)` 内缩 0.2m |
| `location_camera_outside_world` | warning | 最后 setCamera 的 eye 超出地面 bounds 外扩 0.5m(墙外机位) |

全部随 2.4 落库 + 日志;只诊断不改坐标(与全案 fail-open 口径一致)。

### 2.6 P2-F 道具 makeProp 回收注入(占位球根因)——✅ 已实施(完整注入,核实结论见 §2 开头)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `services/script_split_engine.py`(`_reinstate_prop_builds_from_checkpoints`);
企业包 `services/storyboard_spatial/prop_build_registry.py`(`PropBuildRegistry`)。

- 发布时重建 `PropBuildRegistry`:数据源 = 各段 checkpoint 的 accepted parsed_result
  (`ScriptSplitSegmentModel.get_parsed_result`,含被后续候选改写掉的 build);
- 扫描发布链:凡 `moveProp('X')` 引用的道具在链上无 `makeProp` 定义、且 registry 持有其 build
  → 在**首次引用该道具的镜**里、该 moveProp 行之前注入 `makeProp('名', x, z, {id, build})`;
- 找不到 build → 保持现状(占位球 + 既有隐式创建诊断);
- **实施前先核实**:registry 数据在发布时点的可获得性与完整度(候选改写/裁镜后残留定义),
  按核实结果决定「完整注入」或降级「仅诊断」;核实结论写进实施报告。

### 2.7 布景件 id 与剧本道具 id 冲突检测（2026-12-08）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:主仓 `services/storyboard_spatial/three_code.py`(`namespace_fixture_prop_ids`、
`find_fixture_prop_id_conflicts`)、主仓 `api/storyboard.py`(复用分支检测与自动写入口归一);
企业包 `services/storyboard_spatial/location_world_generate.py`(新世界落库前归一)。

「非空则复用」（决策点 #5，§3 红线 4）意味着**既有世界的布景件与本次剧本
道具可能撞号**：旧拆分上提的布景件用 `prop_数字` id（当时布景件没有独立
命名空间），新拆分的剧本道具恰好分到同一 id 时，`moveProp('<id>')` 按契约
指向剧本道具、3D 里布景件却渲染在同 id 的旧坐标上——注册键撞键，位置/持握
互相覆盖（真机 world311：吊灯 `prop_001` 与扫帚 `prop_001`）。

复用分支的检测（`decompose_parsed_three_codes`，每段首镜一次）：

- `three_code.find_fixture_prop_id_conflicts(existing_world, 剧本道具 id)`：
  世界 `makeProp` 的 id 与本次剧本道具 id 的交集；
- 交集非空 → 段首镜 error 诊断 `location_world_prop_id_conflict`，提示
  **重新生成场景 3D 空间**或在场景 3D 编辑器里把布景件 id 改为 `fixture_序号`；
- **世界本体永不自动改**（决策点 #5）——检测只诊断，修复靠用户重生成或
  手改；重新生成路径落库前走 `namespace_fixture_prop_ids` 归一，新世界不再
  产生 `prop_数字` 布景件。

配套（自动写入口已在源头消除撞号）：拆分上提时 `namespace_fixture_prop_ids`
把非剧本道具的 `prop_数字` 布景件改写为 `fixture_00N`，同段后续镜引用一并
改写；旧 id 同时是剧本道具 id 时保持指向剧本道具（契约含义）并出
`fixture_prop_id_ambiguous_reference` warning。人工保存只告警
（`location_world_prop_id_in_script_namespace`，见
location_3d_space_design.md §4.2）。

测试：`tests/api/test_decompose_locations.py`（复用冲突 error / 引用改写 /
ambiguous warning）、enterprise
`tests/services/test_storyboard_spatial_location_world.py`（归一/幂等/
audit 告警/冲突检测/自动生成世界落库前归一）。

### 2.8 存量数据处置

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

- scene 796 等存量分镜**不自动改**;供用户二选一:
  ① 3D 编辑器手动机位保存(诊断面板的空景提示会指向它);
  ② 方案上线后重拆一次(新契约下自然正确)。
- 本方案**无表结构变更、无迁移脚本**。

---

## 3. 明确保持的既有拍板(实施红线)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**实现归属**:企业包 `services/storyboard_spatial/three_framing_repair.py`
(第 1、2 条的守卫判定)、企业包 `services/storyboard_spatial/three_composition.py`
(第 3 条的 `screen_side` 口径)。

1. 「部分覆盖保留」(≥1 角色完整入画即保留机位,`three_framing.py:466-484`,2026-11-17 拍板)
   **不变**——本方案只在空景时救援(2026-11-25 起空景 = 无躯干可见且无人完整入画,见 §2.2.1);
2. OTS 贴肩豁免语义不变——贴肩者仍不参与 band,只有整镜空景才触发救援;
   `test_ots_foreground_does_not_trigger_reposition` 预期不变(其夹具中赵志高躯干可见)。
   **2026-11-28 增补下限**:豁免只保护合法贴肩(0.35m≤距离<0.8m);角色贴到镜头上
   (<0.35m,板23 分镜3 真机 0.21m)不再是「前景肩膀」,取景守卫先推离到 0.75m
   前景位再走豁免,回看补丁同阈值拒收——见 spatial_3d_preview_design.md §11.4
   2026-11-28 块与 §14.3;
3. 构图指令 `screen_side` 0.35m 半宽口径**不变**(如实投影,含边缘情况);

> 原文第 4–7 条（「非空则复用」不变、首拆「发明→上提」契约不变、机位唯一真源 =
> 落库 setCamera、真实成片景别由 shot_type 文字决定）属**结果层契约**,留在社区文档
> `docs/storyboard/scene_3d_world_binding_design.md` 的「§3 明确保持的既有拍板(实施红线)」。

---

## 4. 测试清单

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

**three_framing**(企业包 `enterprise/tests/services/test_storyboard_spatial_three_framing.py`):
1. `visible_actor_count` 口径单测(锥内/相机后方/横向外/纵深近);
2. 触顶后 0 人可见 → 放宽后退至可见(用分镜5 真实数字做夹具:两角色 (-0.15,0.1)/(2.0,1.0),
   原始机位 eye(-0.6,1.55,2.6)→(0.8,1.3,0.5) fov45,断言最终机位可见数 ≥1);
3. 触顶后 ≥1 人可见 → 维持触顶机位(现语义,`test_pullback_respects_shot_type_max_dist` 回归);
4. OTS + 其余角色全出画 → 救援(贴肩者不入 band);
5. 全员贴机位 + 0 人可见 → 救援(翻转 `test_ots_all_foreground_fail_open` 预期为 changed=True,
   注释记录取舍「宁破坏贴肩构图不出空景」);
6. 救援后仍 0 可见 → error 诊断断言(2026-11-25 起夹具改为 `covered_actor_count` 恒 0;
   真几何失败另见第 16 条)。

**2026-11-25 修订(§2.2.1)**:
12. 后退限位 `retreat_limit_dist`:墙面入射距离 − 留距、不挡视线体块不限制、焦点在体块内该块不计、
    无体块返回 None;
13. 主路径拉远到墙即停(对照:不传体块时穿出房间);诊断尾注「(已退至墙体)」;
14. 真机分镜5 几何回归:机位留在室内原位、只拍李卫国、`framing_rescue_retargeted`;
    不给布景体块的对照 = 退到右墙外(旧行为);
15. 幂等:同一输入连跑 4 轮,第 2 轮起零改动;
16. 真几何救援失败(小房间、相机背贴墙、角色在身后):error `framing_no_actor_in_frame` + 「墙体」;
17. 紧特写躯干点在画框下方、band 完整入画 → 不动;
18. 过远推进保护:再近一步有人出画 → 不推进;仍有余量 → 照常推进到占比达标;
19. `covered_actor_count` 口径(完整入画角色数、空表/退化不抛错);
20. `portrait_coframe_hint` 数值与横屏/未知画幅门控。

**engine / script_parser**(主仓 `tests/llm/test_script_parser_scene_ref.py` 与
主仓 `tests/api/test_decompose_locations.py`):
7. `_build_segment_context` 注入 `location_worlds`(mock LocationModel;world 空场景不注入);
8. 提示词块含世界代码与「禁止重摆布景」文案;未列出场景维持旧条款(script_parser 既有断言不破);
9. 发布终检:构造 12→8 裁镜夹具,断言终检把链状态漂移导致的坏机位修复;
10. 分解诊断落库:prompt_json 含 location_diagnostics(world_reused/drift)。

**P2-F**:
11. 道具回收注入用例(链上引用未定义道具 + registry 有 build → 注入 makeProp;无 build → 现状)。

**2026-12-20 修订(发布终检对画布直拆生效 + 参照物锚定)**:
21. `tests/services/test_script_split_publish_final_check.py`:画布来源钳制/吸附落库先于
    completed、无改动不落库、守卫异常 fail-open、不调世界分解、故事板路径顺序不变;
22. `tests/services/test_glb_object_anchor.py`:清单解析、事故形态吸附+朝向镜像、已在旁边
    不动、阈值按到占地的距离、点名对不上/多件/near 未加引号只告警、唯一包含匹配、落点
    几何(轴向、所在侧、该侧出房间才翻转、旋转物件、贴地物件、吸附后不出房间)、只看
    最后一次调用、其余 options 保留、幂等、角色名带数字、遵守率统计;
23. `tests/services/test_shot_three_scene_generate.py` / `test_env_glb_binding.py` /
    `tests/llm/test_script_parser_three_code_diag.py`:补建提示词带条款、单镜路径吸附后落库、
    拆分主调用与缺码补写提示词带条款、缺码补写明细带场景名。

**回归**:企业包 `enterprise/tests/services/test_storyboard_spatial_three_framing.py` /
`enterprise/tests/services/test_storyboard_spatial_space_review.py`、主仓
`tests/services/test_storyboard_spatial_three_code.py` /
`tests/llm/test_script_parser_scene_ref.py` 相关面全过;
前端零改动,vitest 不动(如有快照断言变化需说明)。

## 5. 真机验证清单(实施完成后交用户执行)

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_3d_world_binding_design.md` 迁入(商业实现细节不随社区仓分发)。

1. 重启服务,重拆故事板16(或任一 9:16 故事板);
2. 抽查分镜 prompt_json:重拆场景的段首镜**无自造布景**(makeStage 仅存在于 world);
3. 3D 预览逐镜:PiP 画面内至少一名角色;无穿墙机位(eye 在房间内);
4. 预览诊断面板:无 `framing_no_actor_in_frame` error;
5. 生图构图指令:颜色行非空、与 3D 所见一致;
6. 青绿占位球消失(P2-F 后);
7. 门位叙事:「跨进门槛」的角色位于世界门洞处。

> 社区文档保留了本清单里的两条社区可自检项(重拆操作、`prompt_json.location_diagnostics`
> 字段存在),其余判定依赖企业包守卫与生成链路,验收以本文为准。
