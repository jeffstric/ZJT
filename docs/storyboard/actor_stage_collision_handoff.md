# 移交提示词:实施「分镜 3D 站位与布景体块碰撞守卫(站立角色不穿家具)」

> 使用方式:把本文件全文作为提示词发给实施智能体(新会话)。

---

你是本项目(G:\code\comfyui_server3,一个 FastAPI + three.js 的剧本分镜生产系统)的实施智能体。
请完整实施下述方案骨架并自行细化设计,不得顺手重构无关代码。
遇到「现状与本文件冲突」或「方案骨架存在几何上不可判定的歧义」时:**停下,在报告里写明冲突点**,不要自行改变拍板语义。

## 背景与真机案例(已实锤,数字如下)

用户报告:`http://localhost:13003/storyboard?world_id=3&episode_number=1` 分镜1 中,
**李卫国的脚在椅子里**。几何实锤(2026-11-21 查库):

- 故事板16「第1集_新来的保安有点怪」(storyboard_id=16, world_id=3),scene 800(分镜1),
  location 10「保安更衣室」。
- 世界布景(location.three_scene_code):`makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45})`
  → XZ 包围盒 x∈[-0.1, 0.7]、z∈[-0.9, 1.7],y 区间 [0, 0.45]。
- 分镜1 代码:`makeActor('李卫国', 0.4, -0.5, {facing: 0, pose: 1})` ——**站立**(pose:1)
  在 (0.4, -0.5),站位中心恰落在长凳盒内(x 0.4 ∈ [-0.1,0.7]、z -0.5 ∈ [-0.9,1.7],深向中段)。
  预览人偶 1.75m 站立、脚 y=0,下半身直接插进 0.45m 高的长凳体块 → 「脚在椅子里」。
- **关键对照**:分镜2/3 `moveActor('李卫国', 0.4, 0.3, {pose: 0.55})` ——**坐**(pose:0.55)
  在同一条长凳上,是合法语义(坐着换衣服)。即:同一坐标,站立=穿模、坐姿=合法。
  任何「一刀切禁止站位进体块」的口径都会把分镜2/3 改坏,这是本方案最大的设计约束。

## 现状缺口(代码证据)

`services/storyboard_spatial/three_collision.py` docstring 明写历史拍板:
「**体块(makeStage)不参与碰撞**:体块是场景容器语义(车内/楼梯上的站位必然嵌在体块里),
几何判定必然误伤」。该拍板针对的误伤形态(车内/楼梯)确实存在,但「完全不参与」把
站立角色嵌进家具(本案长凳、更衣柜)也放行了。现有守卫覆盖:人-人中心距(<0.65m 推开)、
道具嵌身(<0.12m 仅提示)、道具与人完全重合(<0.15m 偏移)——唯独 **actor-vs-体块 为零检查**。

## 第一步:必读材料(按序,全部读完再动手)

1. `AGENTS.md`(项目全部红线,逐条遵守;全程请说中文)
2. `services/storyboard_spatial/three_collision.py` 全文(现有碰撞守卫:链重放语义、
   修复写回机制 `rewrite_actor_call` / `insert_move_actor_before_camera`、诊断码惯例)
3. `docs/storyboard/spatial_3d_preview_design.md` §12(站位碰撞守卫章节)与 §11.4
   的 2026-11-21 增补段(「0 人可见」救援 + `location_*` 诊断码清单——本方案的诊断
   经同一 `prompt_json['location_diagnostics']` 通道落库)
4. `docs/storyboard/scene_3d_world_binding_design.md` §2.1/§2.3(P0-A 世界注入与
   P1-C 发布终检——本方案的体块数据流依赖这两处既有结构)
5. `services/storyboard_spatial/three_code.py` 的 `_stage_geometry_from_world`(:564,
   体块解析现状:返回 min/max_x/z + h/y/w/d,**无名字**、h/y 按 NUM_RE 顺序抓取——
   见红线 6 的解析坑)
6. `config/three_scene_constants.py`(墙状块几何判定 WALL_* 常量,可选参考)

## 第二步:按序实施(每项完成后立即自测再进下一项)

| 序 | 内容 | 主要文件 |
|---|---|---|
| C-1 | 体块解析增强:`three_code.py` 公开 `parse_stage_blocks(code) -> List[dict]`(复用/扩展 `_stage_geometry_from_world`):每块含 XZ 盒 + y 底 + h 高 + **名字**(名字被 `_args_after_name` 剥掉,需保留);h/y 改按 options key 读取(见红线 6)。段链与 world 代码同源可用 | `services/storyboard_spatial/three_code.py` |
| C-2 | 碰撞判定与修复:`three_collision.py` `repair_collision_step` / `repair_code_sequence` 新增关键字参数 `stage_blocks=()`(默认空 → **行为与现状逐字节一致**),判定口径见下「推荐口径」;站立角色嵌体块 → 沿逃离方向推出(目标=体外缘+人偶半宽余量)并写回(本镜有调用用 `rewrite_actor_call`,上游带入用 `insert_move_actor_before_camera`,链状态同步更新——全部复用人-人修复既有机制);推出后重查全部体块,迭代 ≤ `COLLISION_MAX_ITERS`,仍嵌 → `collision_unresolved`;诊断 `collision_actor_in_stage`(warning,含角色名/体块名/前后坐标) | `services/storyboard_spatial/three_collision.py` |
| C-3 | 守卫输入接通(两处,顺序重要):①**发布终检(必做保底)**——`script_split_engine.step_publish` 的 P1-C 终检处,分解已完成、每镜 `db_location_id` 已知:先在 to_thread 中查各 location 的 `three_scene_code` 并解析成 `{location_id: [blocks]}` 纯数据,再把对应 blocks 传进 `_repair_three_scene_framing → repair_code_sequence`;②**段生成守卫(尽力做)**——`_repair_three_scene_framing` 从两处取体块:链上 code 文本直接 `parse_stage_blocks`(首拆场景段首镜自带布景)+ `segment_context['location_worlds']`(重拆场景,P0-A 已注入;按段首镜 location 名对应);拿不到就传空(fail-open) | `services/script_split_engine.py`、`services/storyboard_spatial/three_collision.py` |
| C-4 | 提示词预防(全局规则,可直接改静态文本):`llm/script_parser.py` `THREE_SCENE_CODE_REQUIREMENTS` 第 8 条「站位间距硬规则」**追加**(不删既有文案,既有测试断言全保留):站立(pose=1 或未写)角色站位禁止落在任何 makeStage 家具体块范围内(长凳/椅/柜/桌等),至少留人偶半宽 0.35m;只有坐/蹲(pose<1)才允许把站位写进坐具(凳/椅/沙发/床)范围;写进家具会被守卫自动挪出并产生返工 | `llm/script_parser.py` |
| C-5 | 预览诊断(只诊断不改数据):`_repair_preview_framing_chain`(api/storyboard.py:4005 一带)复用同一守卫时传入体块(blocks 来源:该镜 location 的 world,预览链路本就持有 location 数据——核实取数路径,拿不到就跳过),使诊断面板可显示 `collision_actor_in_stage`;预览**不写回**任何坐标(方案A 既有口径) | `api/storyboard.py` |

### C-2 推荐判定口径(按序短路,全部 fail-open)

1. **y 区间预筛**:体块 y 区间 `[y, y+h]` 与人偶 y 区间 `[0, 1.75×pose]`(站姿 pose=1;
   坐/蹲按 pose 缩放)不相交 → 豁免。顶灯(y 2.78)、窗(y 1.75 起)、门楣(y 2.5)自动豁免,
   不需要名字黑名单。
2. **贴地薄块豁免**:`h ≤ 0.15 且 y ≤ 0.15` 的体块豁免——「地面」(本案 h=0.06、4.2×6 全屋,
   站立站位中心必然落在里面)是承载面不是碰撞物;豁免线太高会把矮垫/地垫当碰撞物,太低放行厚地板,0.15 是按本案地面 0.06 与常见地台 0.1~0.15 取的安全值,可按实测微调但**必须在报告里写明取值依据**。
3. **坐姿豁免**:`pose < 1` 的角色豁免全部体块 XZ 判定(本案分镜2/3 坐长凳是合法语义;
   「坐在上面」与「嵌进去」在只有 XZ 盒的几何里不可分,第一期宁漏勿误伤)。可选增强
   (不做硬依赖,有余力再做):体块名含坐具词(凳|椅|沙发|床|榻|bench|chair|sofa)时
   坐姿豁免、非坐具仍判——做不做都要在报告写明取舍。
4. **站立判定**:角色 pose==1 **或本镜代码/链状态无 pose 记录**(未写 pose 按站立渲染,
   预览同口径——核实 `parse_actor_poses` 缺省值后对齐)。站立角色站位中心点 (x,z) 落在
   体块 XZ 盒内 → 碰撞。用中心点而不是半宽外扩:中心嵌入=明显穿模,边缘接触=贴靠合法。
5. **推出修复**:沿「体块中心→站位点」方向推到体外缘+半宽余量(0.35,同
   `ACTOR_HALF_WIDTH`);该方向受阻(出房间/撞进另一体块)时改选位移最小的可行边;
   推出后重查全部体块连锁迭代;保持 facing/pose 不变;链上后续镜继承修复后位置
   (与人-人修复的链语义一致)。
6. **机位不重摆**:站位修复可能让原机位构图失真——本方案**不改机位**(取景守卫
   `repair_framing_sequence` 在碰撞守卫之后跑,既有顺序天然兜底;终检链同序重放),
   只在报告里说明这个依赖关系。

## 实施红线(违反任何一条即返工)

1. **旧拍板「体块不参与碰撞」由本需求更新**(用户 2026-11-21 指令:「避免物体出现
   碰撞」,案例=站立进长凳):docstring 改写为「站立角色 vs 体块参与碰撞 + 坐姿豁免」
   并记录演进。但**以下既有拍板全部不动**:人-人 0.65/0.70 推开语义、道具嵌身只提示
   (<0.12)、道具重合偏移(<0.15)、守卫写回挂点唯一(拆分落库前/发布终检;预览只诊断)、
   机位唯一真源=落库 setCamera、fail-open 总原则。
2. `repair_collision_step` / `repair_code_sequence` **不传 stage_blocks(默认空)时行为
   与现状逐字节一致**——`tests/services/test_storyboard_spatial_collision.py` 既有用例
   零改动全过(除新增用例外);这是本次最大的回归风险面。
3. 坐姿(含蹲)豁免是硬边界:任何坐姿镜不得被本守卫改写(本案分镜2/3 是活体回归夹具)。
4. **h/y 解析必须按 options key 读**:`makeStage` options 形如 `{h, y, color}` 但 LLM
   可能换序(`{y: 1.75, h: 0.9}`),`_stage_geometry_from_world` 现状按 NUM_RE 顺序抓
   nums[4]/nums[5] 会把 y 当 h——参照 `prop_build_registry._object_number` 按 key 读
   的既有做法;`color 0x9aa0a5` 会被 NUM_RE 抓成杂散数字,同样只能按 key 读规避。
5. AGENTS.md 全部规则:非阻塞(异步函数内禁同步 DB,location.world 读取放 to_thread)、
   碰撞阈值常量沿既有惯例放 `three_collision.py` 模块内(体块相关新阈值可进
   `config/three_world_binding_constants.py`)、超时红线(R4/R6/R7)、
   本次**无表结构变更、无迁移脚本**、功能改动同步 docs。
6. 不要重启生产服务(端口 13003,PID 会变)、不清任何数据、不动 scene 800/801/802
   存量、不重拆、不 push、不提交(改完本地待用户验收)。
7. 静态提示词第 8 条是**追加**不是改写:既有文案(含 0.8m 间距、0.65m 严禁重叠、
   hold 交掌心等)逐字保留,`tests/llm/test_script_parser_scene_ref.py` 既有断言不破。

## 测试要求

- 新增用例(建议落 `tests/services/test_storyboard_spatial_collision.py` + engine 面):
  1. **本案回归夹具**:体块=长凳(0.6×2.6@(0.4,0.4) h0.45)+`makeActor('李卫国', 0.4, -0.5, {pose: 1})` → 修复后站位在全部体块盒外+半宽、facing/pose 保留、`collision_actor_in_stage` 出现;
  2. **坐姿豁免**:同坐标 `pose: 0.55` → 零改写零诊断;
  3. **y 区间豁免**:站位嵌顶灯/窗/门楣 XZ 盒 → 不触发;
  4. **地面豁免**:站立在全屋地面块中心(本案 4.2×6) → 不触发;
  5. **连锁推出**:体块阵列夹具(参照本案更衣柜六连排 -1.75 列)推出后撞另一柜 → 二次推出或 `collision_unresolved`;
  6. **写回形态**:本镜 moveActor 修复写回该调用;上游带入角色追加 moveActor 行(setCamera 前);
  7. **零回归门**:`stage_blocks=()` 缺省时,既有全部碰撞用例原样通过,且对本案站立夹具也**不**触发(无体块输入时 fail-open);
  8. **发布终检面**:12 镜夹具含站立嵌家具镜 → 终检修复(blocks 从 location.world 数据流传入,mock LocationModel)。
- 回归面:`test_storyboard_spatial_collision.py`、`test_storyboard_spatial_three_framing.py`、
  `test_script_split_world_binding.py`、`tests/api/test_decompose_locations.py`、
  `tests/llm/test_script_parser_scene_ref.py` 全过;
- 判定标准:新旧失败集合 diff 一致(本机存在与代码无关的存量失败——license 门控/
  pytest tmp_path 权限坑/视频解析工具/desc_side_reconciler 顺序污染等,见 git 历史
  与记忆),不是无脑全绿。
- 前端零改动;vitest 如有受影响断言需在报告说明。

## 交付物(全部完成后一次性汇报)

1. 代码 + 测试(本地未提交);
2. 文档同步:`spatial_3d_preview_design.md` §12(体块参与碰撞的新语义、判定口径、
   诊断码、数据流)逐节更新;
3. 实施报告:C-1…C-5 逐项落地说明、判定口径取值依据(贴地豁免线/坐具词取舍)、
   测试运行结果(通过数/失败数/与存量失败的 diff)、遗留与风险;
4. **真机验证清单**原样转交用户执行(你不做真机验证,只把清单和重启提醒交给用户):
   ① 重启服务;② 打开 `http://localhost:13003/storyboard?world_id=3&episode_number=1`
   逐镜 3D 预览:站立角色(分镜1 李卫国)脚/身体不再嵌家具,坐姿镜(分镜2/3 坐长凳)
   保持不变;③ 重拆任一故事板,拆分日志/诊断面板核对 `collision_actor_in_stage`;
   ④ 生图构图指令与 3D 所见一致(站位修复后投影同步)。
