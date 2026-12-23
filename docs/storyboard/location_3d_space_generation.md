# 场景（location）级 3D 空间：生成与修复（商业实现）

> **迁回说明（2026-12-13）**：本文档描述的 3D 空间实现已整体回迁社区仓（`services/storyboard_spatial/` 与 `services/shot_conformity/`，经 `services/storyboard_spatial/commercial_provider.py` 注册、许可证门控不变），本文随之自主企业仓 `enterprise/doc/` 迁入；文内实现路径已改写为主仓路径，对仍留在企业仓的文档（如 `enterprise/doc/spatial_docs_migration.md`）的引用保持原样。


> 本文是 3D 空间商业能力中「场景 3D 空间生成」的**商业实现口径**：双锚点推导
> 算法、入口完整性的生成条款与几何判定、按默认图生成场景 3D 空间的 VL 链路、
> 拆分链路里的世界生成/上提编排，以及相关实施记录。
>
> 数据契约（字段、接口语义、诊断码）、预览与手动编辑、界面可见行为与已知边界
> 仍以主仓 `docs/storyboard/location_3d_space_design.md` 为准——本文只写「怎么算
> 出来的、怎么生成的」。分层与代码归属见 `spatial_docs_migration.md` §3。

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

## 0. 索引与代码归属

主仓章节 ↔ 本文节：

| 主仓章节 | 本文节 | 内容 |
| --- | --- | --- |
| §2.4 | §2.4 | 双锚点（default/opposite）的推导算法、阈值与退化分支 |
| §2.5 | §2.5 | 入口完整性：生成侧条款 + `audit_entrance` 判定算法与阈值 |
| §4.6 | §4.6 | 按默认图生成场景 3D 空间（VL 生成链路、提示词、失败回退） |
| §8 | §8 | 拆分/LLM 链路的生成侧细节（世界绑定注入、落库上提、企业侧读侧消费者） |
| §10 | §10 | 按默认图生成链路的商业测试用例 |
| §12 | §12 | 商业生成/修复算法的实施记录（界面与编辑器交互段落仍留主仓） |

代码归属速查：

| 能力 | 归属 |
| --- | --- |
| 锚点推导 / 入口审计纯函数 | 主仓 `services/storyboard_spatial/three_code.py`（公共层，纯几何无 IO） |
| 照片机位推导（VL） | 企业包 `services/storyboard_spatial/photo_camera_solver.py` |
| 按默认图生成世界 | 企业包 `services/storyboard_spatial/location_world_generate.py` |
| 拆分 / 生成提示词条款 | 企业包 `services/storyboard_spatial/split_prompts.py` |
| 企业侧读侧消费者 | 企业包 `services/storyboard_spatial/`（`desc_side_reconciler.py` / `three_space_review.py` / `three_collision.py`） |
| 主仓委托门面 | 主仓 `services/storyboard_spatial/__init__.py`（老商业包缺入口时返回 `None` / 跳过，不抛 `enterprise_only`） |

## 2.4 双锚点机位：锚点推导算法

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

主仓 §2.4 保留锚点的**字段结构**（world 代码末尾的惰性 `setAnchor(name, ...)`、
沙箱只写 `ctx.anchors`、代码即真源）与**消费方**（`reference_yaw` 初始化、
180° 桶图机位、鸟瞰红标、预览/编辑器 gizmo）；本文只写锚点**怎么算出来**。

### 2.4.1 摆放约束与阈值

保存/拖拽时校验，violation 只出 warning 不阻断：

1. 在布景包围盒（XZ）**内缩 ≥0.5m** 的内部，且不嵌进任何体块；
2. 处于**边缘带**：距某面墙 ≤ 包围盒短边 × 25%——贴边拍摄视场覆盖全屋，
   分镜机位大概率落在场景图可见范围内；
3. 两锚点**相互水平距离 ≥ max(2m, 对角线 × 40%)**——不许是同一个点，
   0° 与 180° 要看到屋子两端，两张参考图才有互补价值；
4. 朝向相对：`opposite` yaw = `default` yaw ± 180°（±30° 容差），target
   在屋内；eye 高度 1.5~1.6m（站姿眼高），fov 45（与景别距离表同口径）。

> 约束的**校验实现**在主仓 `services/storyboard_spatial/three_code.py`
> （`audit_anchor_constraints`）；外景/开放场景的放宽口径与阈值变更见 §12.7。

### 2.4.2 default 锚点：照片机位推导（VL）

**生成规则（LLM 契约不变，锚点由系统写）**：

- `default`（**2026-11-20 口径升级**）：分解上提时由**多模态模型看场景
  照片推导**（企业包 `services/storyboard_spatial/photo_camera_solver.py`
  的 `solve_photo_camera_sync`）——照片 + 程序化布局清单（`build_layout_brief`：
  坐标系标注 + 墙段/门洞缺口/高窗/靠墙物逐行坐标）→ VL 输出 JSON 机位 →
  几何校验钳制（`sanitize_photo_camera`：eye 钳进内缩 0.5m 边缘带、高度
  1.2~2.2、视线距离 ≥1m，越界钳拉、非法拒绝）。**旧口径废除**：取段首镜
  `setCamera` 的实现假设「拆分 LLM 给首镜写机位时参照照片」不成立——
  LLM 首镜机位是叙事机位，真机故事板15 与照片视角反向 180°（用户
  真机发现 0° 蓝标反向）。VL 失败/照片缺失/结果非法一律 fail-open
  回退段首镜机位（诊断 `location_anchor_from_photo` /
  `location_anchor_fallback_first_shot`），绝不阻断拆分；服务重启须
  重启后生效。VL 通道复用主仓 `services/vl_gateway.py`（偏好
  `IMAGE_DESCRIBE_PREFERRED_*`，超时常量 `PHOTO_CAMERA_*` 在主仓
  `config/constant.py`）。

### 2.4.3 opposite 锚点：包围盒推进与退化分支

- `opposite`：`derive_opposite_anchor(world_code)` 自动推导（主仓
  `services/storyboard_spatial/three_code.py`，纯几何、无 IO、可单测）——
  沿 default 视线方向推进到包围盒远端边缘（内缩 0.5m），朝向回看 default；
  小房间/异形房间退化取**离 default 最远的包围盒角**（内缩），朝向屋心；
  编辑器可手动拖改。
- 推进分支的墙体裁剪、退化分支朝向、以及外景下的阈值放宽见 §12.7（口径升级，
  本节文字为 2026-11-20 基线）。

## 2.5 入口完整性：生成与判定

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

主仓 §2.5 保留入口的**字段契约**（`location.entrances` 的 JSON 结构、迁移
no_169）、诊断码（`entrance_missing`）与编辑器标注行为；本文只写生成条款与
判定算法。

### 2.5.1 生成侧：提示词条款

- **生成侧**（`THREE_SCENE_CODE_REQUIREMENTS` 增一条，仅「生成 3D 导演台」
  开启时注入）：封闭房间至少留一个门洞——两段墙拼出 ≥0.8m 的地面缺口
  （或画门框体块），门口地面留可站人的空隙，门洞不被大件道具堵死；门洞
  位置服务于入场动线（角色从门洞走位进屋）。

> 条款原文属商业提示词资产，在企业包
> `services/storyboard_spatial/split_prompts.py`
> （`THREE_SCENE_CODE_REQUIREMENTS`）；主仓 `llm/script_parser.py` 经
> `_spatial_prompt_asset` 取用，不另存副本。

### 2.5.2 校验侧：`audit_entrance` 几何判定

- **校验侧**（纯几何，`audit_entrance(world_code)`，无 IO 可单测；实现见主仓
  `services/storyboard_spatial/three_code.py`）：
  - 场景含 ≥3 个墙状块（贴包围盒边、薄而长、高 ≥1.2m）才判定为「房间类」；
    否则（室外/开放/车内/楼梯）跳过；
  - 汇合每条包围盒边的**地面覆盖区间**（墙体块沿边投影合并；抬高的块如
    门楣 `y>0` 不计地面覆盖）：存在 ≥0.8m 地面缺口 → 入口候选（记录缺口
    位置，供编辑器标注）；无缺口但存在「短门块」（沿边长度 ≤1.4m 且两侧
    接 ≥1.5m 长墙段）→ 视为门体，也算有入口；
  - 全封闭且无门体 → `entrance_missing`（warning，fail-open，不阻断拆分）。

### 2.5.3 浮点容差修复（2026-11-21）

同日 `audit_entrance` 两处修复：

- 边覆盖排除矮块（地面端点距包围盒边恰 0.1m 时靠浮点噪声决定是否吞缺口）；
- `_is_wall_like` / `_gap_in_covered` 浮点容差（1.5m 墙段 span 卡线被排除）；
- 边端开放不遮蔽两段墙之间的真缺口。

## 4.6 根据默认图生成场景 3D 空间

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

`POST /api/locations/{location_id}/spatial/generate`（`server.py`，逻辑在
企业包 `services/storyboard_spatial/location_world_generate.py`）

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
| 代码要求 | **2026-12-11 起改用布景世界专用条款** `build_location_world_requirements()`（企业包 `location_world_generate_prompts.py`）；此前原样带入 `THREE_SCENE_CODE_REQUIREMENTS`（企业包 `split_prompts.py`） | 坐标系、照片→世界映射、门洞规则、`makeStage` 语义仍沿用拆分条款原文（删减而非改写）；专用条款另加贴墙零间隙/楼梯归属（规则 12~13 + 正例）、尺度标尺（规则 10）、隔壁房间只建门洞（规则 11）。拆分链路不受影响，仍用 `THREE_SCENE_CODE_REQUIREMENTS`——**改专用条款只影响场景 3D 空间生成，不再牵动拆分** |
| 附图说明 | `scene_ref_image_caption`（主仓 `services/storyboard_spatial/scene_ref_images.py`） | 拆分附图的同一份文案；经 `vl_gateway.call_vl(image_caption=)` 带入，消息形状与 `scene_ref_message_content` 一致 |
| 回复提取 | `extract_three_scene_code_reply` / `strip_json_code_fence`（主仓 `services/storyboard_spatial/three_code.py`） | `strip_json_code_fence` 由 `parse_script_to_shots` 的内联围栏剥离抽出，两处共用 |
| 分解 / 锚点 | `split_world_and_camera` / `solve_photo_camera` / `append_anchor_lines` | 与 `decompose_parsed_three_codes`「空则上提」分支同一组函数、同一顺序 |
| 落库 | `persist_generated_world` | 世界 / 初始副本 / 门位登记；`reference_yaw` 仅空写入 |

本模块只多一层薄包装（主仓 `config/location_world_generate_constants.py`）：
任务形态（不拆分、只生成布景世界）、模型挑选、无效输出重试、落库。

> 提示词资产原文（`GENERATE_SYSTEM_PROMPT` / `GENERATE_USER_PROMPT_TMPL`）当前
> 落在主仓 `config/location_world_generate_constants.py`——按分层约定它属商业
> 提示词资产，随提示词迁入企业包时改址。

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
  单次生成调用 240 秒、取图 30 秒（主仓 `config/constant.py`）。
- 真机：世界 3「保安更衣室」默认图，`deepseek-v4-flash` 26.5 秒一次成功，
  13～17 个体块，左右手性与照片一致（更衣柜在 +X 照片左、洗手台在 -X
  照片右），照片机位锚点由 VL 推导。

## 8 拆分 / LLM 链路的生成侧细节

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

主仓 §8 保留 LLM 契约总述、落库形态（每镜「段内增量 + `setCamera`」）与读侧
消费者改造清单；本文只写**生成侧**链路细节。

### 8.1 生成侧世界绑定（LLM 契约注入）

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

### 8.2 落库顺序：生成侧步骤

主仓 §8.1 的落库流程原样（LLM 原始链 → 物化审计/守卫/回看 → 描述方位校对 →
分解落库）见主仓文档；下面只列**与世界生成/上提相关**的分解步骤（步骤号沿用
主仓 §8.1）：

```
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
      5. 新建 world 时按 §2.4 追加双锚点：default 取段首镜 setCamera、
         opposite 由 `derive_opposite_anchor` 自动推导（LLM 不写锚点）；
      6. 新建 world 时跑 `audit_entrance`（§2.5），封闭无门出
         `entrance_missing` warning（不阻断，用户在场景编辑器补画）。
```

> 步骤 3、4（每镜 `prompt_json.three_scene_code` = 段内增量 + 本镜
> `setCamera`、`three_scene_code_initial` 同步）属落库形态与数据契约，留在主仓
> §8.1。步骤 5 的 default 锚点口径已于 2026-11-20 升级为照片机位推导，见
> §2.4.2。

### 8.3 发布链追加步骤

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

### 8.4 企业侧读侧消费者改造

主仓 §8.2 的读侧改造清单里，下面这些消费者随实现迁入企业包，改造细节属商业
实现：

| 消费者 | 位置 | 改造 |
| --- | --- | --- |
| 描述方位校对 `desc_side_reconciler._collect_desc_shots`（`previous_three_scene_code` 播种 → `build_composition_directive` 投影） | 企业包 `services/storyboard_spatial/desc_side_reconciler.py` | 播种改为 world_code + 段链，投影人位才不会空 |
| 空间回看 digest/复验 | 企业包 `services/storyboard_spatial/three_space_review.py` | 同上 |
| 朝向档位 `replay_actor_facings` | 企业包 `services/storyboard_spatial/three_collision.py` | world 无演员，朝向由段链决定；隐式创建语义（spatial §18.4）不变 |
| 人偶颜色身份行（后端唯一颜色表 `actor_palette`） | 主仓 `services/storyboard_spatial/actor_palette.py` → `scene_context` / 审查 `build_review_inputs` | 后端纯 Python 统一分配 12 色并下发 `/spatial-previews` 供前端染色；颜色行只取后端颜色表 `prompt_colors`，且仅在机位截图通过统一新鲜度门（`capture_ver`/`code_hash`/`actor_colors_hash`）时输出，否则省略身份行且不传旧截图 |

## 10 测试（商业生成链路）

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

- 根据默认图生成（2026-11-24）：`tests/services/test_location_world_generate.py`
  （29 例——回复提取与拆分共用 / `strip_json_code_fence` 与 `parse_script_to_shots`
  原内联逻辑逐分支等价 / 世界构建与无效原因 / 提示词带入拆分条款原文 /
  附图说明与拆分同一份文案 / 模型提示解析（含未指定 vendor 哨兵）/ 重试一次 /
  锚点来源两级 / 各失败分支错误码 / 落库字段）；`tests/api/test_location_spatial_generate.py`
  （10 例——创建者生成并落库 / 请求指定模型跳过世界默认查询 / 已有世界必须
  显式 `overwrite=true` / 非创建者 403 / 不存在 404 / 缺 user_id 400 / 生成错误
  码透传且不落库 / 超时 504 / 畸形请求体按空处理）。

> 主仓侧保留接口门控与降级行为的验证；生成服务与提示词口径的测试用例随
> 实现迁入企业包（企业仓 `enterprise/tests/`）。

## 12 实施记录（商业生成/修复部分）

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

主仓 §12 的实施记录里，描述**界面行为、编辑器交互、契约变化**的段落留在主仓；
下面只收商业生成/修复算法、参数与失败模式相关的段落。

### 12.3 追加（2026-11-24）：根据默认图生成 3D 空间

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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

> 路径归属：`location_world_generate.py` 与 `photo_camera_solver.py` 已迁企业包
> （`services/storyboard_spatial/`）；常量与提示词仍在主仓
> `config/location_world_generate_constants.py` / `config/constant.py`。

### 12.4 追加（2026-12-01）：真机缺陷修复——门墙错位 / y 语义漂移 / 挂件同色

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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

### 12.5 追加（2026-12-01）：编辑器初始视角对齐 0° 照片机位（配套生成侧小修）

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

本节主体（编辑器初始视角 `frameAll` 修复、验证结论）描述界面行为，留在主仓
§12.5；下面只收与生成侧相关的配套小修：

- 305室内床体贴墙（x -1.9→-2.0，原与墙留 0.19m 缝，照片里床架贴墙）；
- `GENERATE_SYSTEM_PROMPT` 机位条款去歧义：「入口一端」改为「照片拍摄者
  所在的位置」——拍照者常站房内背对/侧对入口把门拍进画面，旧措辞会把
  机位推向门那一端，与 §12.4「照片可见之门必须在机位前方」条款冲突。

### 12.6 追加（2026-12-01）：家具按「所靠的墙」归位——305室内 书桌/便签错墙修复

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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
- **算法修复**（主仓 `services/storyboard_spatial/three_code.py`，拆分与世界生成共用）：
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

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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

> 本节自 2026-12-08 自主仓 `docs/storyboard/location_3d_space_design.md` 迁入（商业实现细节不随社区仓分发）。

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

### 12.10 追加（2026-12-11）：布景世界专用代码要求——瘦身 + 贴墙/尺度/单场景规则

**背景**：`build_generation_prompts` 的 `{requirements}` 原样带入拆分首镜条款
`THREE_SCENE_CODE_REQUIREMENTS`（10,617 字符）。实测那份条款约 64% 讲分镜的
角色站位/道具/朝向/景别/竖屏同框/画面描述写法/增量镜/分镜正例——场景布景世界里
不存在这些对象（没有剧本、没有角色、没有分镜、没有画面描述），且与 system 的
「不要 makeActor/makeProp」直接矛盾（条款里 makeProp 出现 11 次并规定布景件用
`fixture_` 序号，模型照条款写，落库代码带着 2 个 makeProp）。真机 world320
「夏朋捷府邸门厅」6 次生成，楼梯全部离左墙 0.6~1.0 米，而条款里「贴墙」0 次、
「间隙」0 次、「楼梯」1 次。

**改动**：`location_world_generate_prompts.py` 新增布景世界专用条款
`build_location_world_requirements()`（3,041 字符，原条款的 29%），
`build_generation_prompts` 改用它；拆分链路仍用 `THREE_SCENE_CODE_REQUIREMENTS`。
规则顺序：1~9 基础（沿用拆分条款原文，删减而非改写）→ 10 尺度标尺 →
11 隔壁房间只建门洞 → 12~13 贴墙零间隙/楼梯归属 + 1 个布景正例。
门洞宽区间仍走 `__ENTRANCE_GAP_RANGE__` 占位（与拆分条款同一真源）。

**A/B 实测**（同一张照片、deepseek-v4-flash、temperature=0.2，每变体 3~6 次）：

| 变体 | 条款字符 | 楼梯贴墙（\|间隙\|≤0.1） | 间隙均值 | 扶手在正确一侧 | 隔壁家具落进本场景 |
| --- | --- | --- | --- | --- | --- |
| 原条款 | 10,617 | 0/3 | 0.71 m | 0/2 | 0/2 |
| 纯瘦身 | 1,491 | 0/6 | 1.32 m | 0/6 | 2/3 |
| +贴墙规则+正例 | 2,624 | 0/6 | 0.39 m | 6/6 | 1/3 |
| +尺度标尺 | 2,872 | 4/6 | 0.07 m | 6/6 | 5/6 |
| +隔壁房间只建门洞 | 3,040 | 2/6 | 0.33 m | 6/6 | 0/6 |
| **重排（贴墙+正例放最后）= 现行** | **3,041** | **4/6** | **0.12 m** | **6/6** | **0/6** |

两个反直觉结论：① 纯瘦身反而更差（房间从 4.2m 放大到 6m、楼梯从 1.6m 放大到
2.4m）——被删掉的分镜条款里那些数字（景别距离表、人偶 0.35 米）客观上起了尺度
锚点的作用，所以必须把尺度标尺显式写回来；② 贴墙规则放条款末尾比放中间贴墙率
更高（4/6 vs 2/6）。

**已知边界**：贴墙率仍不是 100%（4/6 贴墙，其余留 0.3~0.6 米）。单次 VL 调用
无法稳定完成「照片透视 → 地面坐标」换算，要稳定贴墙仍需生成后的确定性吸附或
渲染回看闭环，本条只把「每次都错」变成「多数时候对」。

验证：`test_location_world_generate.py` 等 57 例通过（提示词断言改为专用条款）。

### 12.11 追加（2026-12-11）：提示词从 0 重写——四步工作法 + layout 先推理后作答

**背景**：§12.10 的精简版仍是「任务包装 + 条款」的旧结构，坐标系约定沿用
「照片左物体 x 为正」的**画面平面映射**，模型把「楼梯在画面正中」直接映射成
「楼梯在房间正中」。实测：楼梯贴墙率最高只到 4/6，且**门 6/6 被建在相机背后**
（提示词明令禁止，无人校验）、房间宽度按描述建成 4.2m（照片实测约 3.2m）。

**改动**：`location_world_generate_prompts.py` 整体重写为自包含提示词
（system 3.6k 字符，user 只带场景名/描述/任务指令），要点：

1. **四步工作法**：读照片定墙和相机 → 逐件判贴墙 → 定尺度 → 写代码；
   不再给画面→坐标的平面映射。
2. **贴墙判据换成「看得到地面吗」**：构件与墙之间看得到地面/墙脚线 = 有空隙；
   看不到 = 贴墙、间隙 0。
3. **输出增加 `layout` 字段**（先推理后作答）：模型必须先逐件写明贴哪面墙 /
   间隙 / 判断依据，再写 `three_scene_code`；解析器只取代码，多余字段忽略，
   `layout` 可落库做诊断。
4. **尺度用标尺反推**（门高 2.1 / 踏步 0.17×0.3 / 桌高 0.75 / 人高 1.75），
   房间宽度按最宽大件在画面里的占比反推，**不照搬描述里的「约X米见方」**。
5. 不再带 `scene_ref_image_caption`（那份文案的平面映射是事故根源之一）。
6. 保留旧版的「只建照片展示的局部空间」原则，并补「室外/开放场景不凑四面墙」。

**A/B 实测**（门厅照片 × 6 次，deepseek-v4-flash，temperature=0.2）：

| 版本 | 楼梯贴左墙且零间隙 | 门在相机身后 | 房间宽 | 隔壁家具进本场景 |
| --- | --- | --- | --- | --- |
| 原条款 | 0/6 | 6/6 错 | 4.2 m | 0 |
| §12.10 精简版 | 4/6 | 6/6 错 | 4.2 m | 0/6 |
| **v5 四步工作法** | **4/6** | **0/6** | **3.0~3.6 m** | 0/6 |

迭代记录：v1 楼梯被建成整块 → v2 补「逐级踏步 + 扶手立柱」；v2 踏步穿出远墙
5/6 → v3 补「踏步不出房间 + 补近墙」；v4 加「写完自检清单」反而让楼梯贴到
**右墙** 3/6（自检让模型为满足检查项重新判断贴墙，丢了左右锚定）→ v5 改成
「四面墙必须在 layout 里各占一条 + 贴墙侧与画面左右绑定」。

**已知边界**：贴墙率仍非 100%（4/6，其余留 0.2~0.4 m）；1/6 把楼梯贴到右墙；
2/6 踏步穿出远墙。要稳定仍需生成后的确定性后处理（贴墙吸附 / 踏步截断 /
手性校验）。

验证：`test_location_world_generate.py` 等 57 例通过（提示词与附图说明断言
改为 v5 契约）。
