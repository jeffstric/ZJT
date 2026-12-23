"""3D 场景（three_scene_code）门位/入口检测专用常量。

独立于 config/constant.py 维护（AGENTS.md 规则 5 的"必要时新增"分支，
惯例同 volcengine_tts_constants.py）：门洞阈值曾散落在拆分提示词、
audit_entrance 校验、对面图门洞行三处且数值互相矛盾（文案 0.8~1.4 vs
校验 0.9/1.3），是「拆分认可的门」与「对面图画出的门」口径漂移的根源。
本文件是唯一真源——三处全部引用这里，改一处即全局同步。

语义说明（2026-11-21 门位纠偏）：
- GAP_MIN/GAP_MAX 与拆分提示词「中间留 0.8～1.4 米门洞」同源：LLM 按提示
  写出的门洞（≥GAP_MIN）在 audit_entrance 一定被认可为入口候选，不会再
  被 entrance_missing 误告警；
- WALL_* 是「墙状块」几何判定（audit 与对面图门洞行共用），与门洞宽无
  直接关系；DOOR_NEIGHBOR_MIN 语义=「邻墙也算墙」的最短长度，与
  WALL_LONG_MIN 同概念同值；
- 浮点比较一律带 FLOAT_EPS：1.5m 墙段的包围盒 span 实测会算出
  1.4999999999999996，裸比较会卡线误判（真机更衣室近墙段即如此）。

按功能面分类（每面一个类）：门位/入口检测 ThreeSceneEntranceConstants、
构图关系行 ThreeSceneStageRelationConstants、拆分缺代码诊断 ThreeCodeDiagConstants、
取景守卫后退限位与竖屏同框 ThreeSceneFramingConstants、
存量布局转换 ThreeSceneLayoutConvConstants、分镜 3D 代码补建 ShotThreeSceneGenerateConstants、
GLB 场景参照物锚定 ThreeObjectAnchorConstants。
"""


class ThreeSceneEntranceConstants:
    """门位/入口检测阈值（audit_entrance、extract_entrances、对面图门洞行共用）。"""
    _CONSTANT_GROUP = True

    # —— 墙状块判定：薄而长、高达标、落地（y≤0.2 由调用处固定，不在配置）——
    WALL_HEIGHT_MIN = 1.2      # 地面 0.05 / 台面 0.85 / 长凳 0.45 都不是墙
    WALL_THIN_MAX = 0.6        # 薄边上限：墙体常规 0.2，柜体 0.7 起排除
    WALL_LONG_MIN = 1.5        # 长边下限：短于此视为柱/小块，不是墙段
    ROOM_WALL_MIN_COUNT = 3    # 少于此墙状块视为室外/开放/车内，跳过审计

    # —— 缺口/门体宽度：与拆分提示词「0.8～1.4 米门洞」同源 ——
    GAP_MIN = 0.8              # 入口候选最小缺口宽（两段墙之间）
    GAP_MAX = 1.4              # 门体（短门块）宽度上限：超宽是开放侧不是门
    DOOR_NEIGHBOR_MIN = 1.5    # 门体两侧邻墙的最短长度（= WALL_LONG_MIN 语义）

    # —— 贴边与浮点容差 ——
    EDGE_TOL = 0.1             # 体块端点距包围盒边 ≤ 此值视为「贴该条边」
    FLOAT_EPS = 1e-6           # 浮点比较容差（span 卡线/缺口宽度的统一容差）

    # —— 对面图门洞行（scene_plate_angle_cache 消费侧）——
    DOOR_LINE_NAME_TOL = 0.15  # 缺口两侧墙段名反查的贴边容差（audit 0.1 + 解析浮点差）
    DOOR_LINE_WIDTH_MAX = 3.5  # 超宽视为整面开放侧（房间缺一面墙），不是门
    DOOR_LINE_MAX = 2          # 单场景最多输出的门洞行数（多入口防噪）


class ThreeSceneStageRelationConstants:
    """构图指令「人物与家具关系行」常量（three_composition 消费，2026-11-23）。

    背景（真机 2026-11-23 分镜2/scene808 嵌凳事故）：构图指令只翻 actors+props，
    makeStage 家具（长凳）零文字锚定，生图模型在「侧视横贯近景前景家具 + 人物
    贴家具后方」构成下把 0.45m 凳面画到人物髋部、吞掉双腿（成图凳齐髋 0.85m vs
    正确透视 0.38~0.70m，误差 0.43m≈凳画高 2 倍）。A/B 实验：尾部加一句家具
    关系行 2/2 翻正（G0 对照 2/2 复现）。
    """
    _CONSTANT_GROUP = True

    # 站立者参考身高（米）：与前端 GLB 人偶 GLB_MANNEQUIN_HEIGHT 同源
    # （web/js/storyboard/spatial_mannequin_glb.js），档词按「凳面齐站立者哪里」换算。
    MANNEQUIN_HEIGHT = 1.75

    # 块顶高度 → 档词（凳面高约X米、约到站立者的Y）：上界闭区间，命中即返。
    # 覆盖常见体块：长凳 0.45→膝盖，台面/桌面 0.85→大腿中部，吧台 1.1→腰部。
    HEIGHT_LABELS = (
        (0.25, "脚踝"),
        (0.60, "膝盖"),
        (0.95, "大腿中部"),
        (1.30, "腰部"),
        (float("inf"), "胸口"),
    )

    # 单镜最多输出的家具关系块数（防噪：全屋 10+ 体块时只报与人物构成
    # 前景遮挡的前 N 个，按近缘距机位从近到远排序）。
    MAX_BLOCKS_PER_SCENE = 2

    # 角色身体高度采样比例（脚底→小腿→躯干→头顶）：机位到这些高度的三维
    # 射线必须与家具体积相交，且交点落在当前视锥内，才判前景遮挡。
    # 只看脚底会漏掉高台面对上半身的遮挡；只看头顶会漏掉矮凳对下肢的遮挡。
    ACTOR_HEIGHT_SAMPLE_RATIOS = (0.0, 0.3, 0.6, 1.0)

    # 视线参数容差：块进入点须明显先于角色（t_enter < t_actor - EPS）才算
    # 前景遮挡；贴着角色中心的重合由碰撞守卫管辖，不在这里出关系句。
    T_EPS = 1e-3


class ThreeCodeDiagConstants:
    """拆分 LLM 漏写 three_scene_code 的诊断日志常量（llm/script_parser.py）。

    背景（真机 2026-11-24 故事板18 分镜6/7/8）：效果模式某段 LLM 整段未输出
    three_scene_code，段校验当场报 three_code_missing 却被强制采用发布；事后
    提示词正文、原始响应、推理过程均未落盘，漏写诱因无法判定。本组控制
    「缺代码现场快照」——仅在对账失败时写，不受 DIAGNOSTIC_LOGGING_ENABLED
    门控（后者每次调用全量落盘、磁盘占用大，默认关闭）。
    """
    _CONSTANT_GROUP = True

    # 快照子目录：位于 ScriptParserConstants.DIAGNOSTIC_LOG_DIR 之下，
    # 与全量诊断日志分开存放，便于单独清理。
    SNAPSHOT_SUBDIR = "three_code_missing"

    # 单个快照文件的字符上限。提示词各块自带截断上限（注册表 8 万、尾部
    # 摘要 2 万…），推理内容受 max_tokens 约束，正常远低于此值；只防异常膨胀。
    SNAPSHOT_MAX_CHARS = 600_000


class ThreeCodeGateConstants:
    """「本次是否要求 LLM 每镜输出 three_scene_code」的同源判定常量。

    背景（2026-12-22）：该判定此前散在 6 处各自回答（解析器段上下文+许可证、
    条款/示例注入分支的 config 常量、编排层下发与合并剥离的 request_config、
    下游补写/道具锁定/回看只看段上下文），任意两处漂移都不报错，只会表现为
    模型没写、诊断误报缺码、写完被合并阶段删掉。判定真源收敛到
    ``services/storyboard_spatial/three_code_gate.py``，本组定义其三态与必需资产。
    """
    _CONSTANT_GROUP = True

    # 不要求：速度/均衡模式、导演台关闭、异步 3D 接管、社区版或许可证失效。
    # 不注入条款与示例、不附场景参考图、不做缺码诊断、不做 3D 后处理。
    NOT_REQUESTED = "not_requested"
    # 要求但商业资产缺失：同样不注入，但诊断明确记「未要求」而非「要求但缺码」，
    # 避免与模型自己漏写混淆（快照形态完全一样，事后无法区分）。
    ASSET_MISSING = "asset_missing"
    # 要求且资产齐备：注入条款与示例、附场景参考图、缺码时落现场快照。
    REQUESTED = "requested"

    # 拆分口径 3D 链路必需的三个商业资产（缺任一即 ASSET_MISSING）。
    CLAUSE_ASSET = "SPLIT_THREE_SCENE_CODE_REQUIREMENTS"
    EXAMPLE_ASSET = "inject_three_code_example"
    DESC_STYLE_ASSET = "apply_three_code_desc_style_example"
    REQUIRED_ASSETS = (CLAUSE_ASSET, EXAMPLE_ASSET, DESC_STYLE_ASSET)

    # 代码链 error 的保底修正轮数下界（2026-12-22）：判定为 REQUESTED 时，即使
    # enable_qc=false 把 qc_max_rounds 强制为 1（server.py / api/storyboard.py），
    # 缺码/断链的段也至少给 1 轮带 qc_feedback 的重拆修正机会——「首次生成 +
    # 保底 1 轮修正」= 2。该值只抬升下界、不改 qc_max_rounds 自身的上限语义：
    # 第 2 轮仍不合规即强制采用，成本上界 = 每个违规段至多 1 次额外付费调用。
    CORRECTION_FLOOR_ROUNDS = 2

    # 标记键：_audit_segment_three_code_chain 产出的 error 带此键，编排层据此识别
    # 「3D 代码链 error」并套用 CORRECTION_FLOOR_ROUNDS。标记随 validation_errors
    # 一起 JSON 落库，检查点恢复分支同样能识别（与 _qc_round 等私有键同口径）。
    CHAIN_ERROR_TAG = "_three_code_chain"


class ThreeSceneFramingConstants:
    """取景守卫（three_framing）后退限位与拆分/空间回看提示词共用的竖屏同框常量。

    背景（真机 2026-11-25 故事板18 分镜4/5）：9:16 竖屏水平视场只有约 26°，
    两人一近一远相距 4.3 米时分居视轴两侧各 30°，「0 人可见救援」沿视线放宽
    后退且不读墙体，机位被推出右墙 4.8 米、退到 9.47 米；拆分模型与空间回看
    模型也都缺少「竖屏同框要横向并排」的量化约束。
    """
    _CONSTANT_GROUP = True

    # 机位后退到「挡视线体块」（墙/高柜/隔断）内侧的水平留距（米）。eye 不
    # 贴体块面——贴面会渲染进墙体里侧。只阻止继续后退，不把原机位往前挪。
    RETREAT_WALL_CLEARANCE = 0.1

    # —— 提示词侧竖屏同框参考（three_framing.portrait_coframe_* 消费）——
    # 参考视场角（度）：与拆分提示词第 7 条景别-距离表的「FOV 45」同口径。
    PROMPT_FOV_DEG = 45.0
    # 同框的两人到机位的距离差上限（米）：超过即「一近一远」，竖屏里拍不到一起。
    COFRAME_DEPTH_DIFF_MAX = 1.0
    # 同框两人站位间距下限（米）：与拆分提示词第 8 条「任意两个站位 ≥0.8 米」
    # 同源；上限由画面宽度反推（画面宽度 − 一人占位宽 2×FRAMING_ACTOR_HALF_WIDTH）。
    COFRAME_MIN_SEPARATION = 0.8


class ThreeSceneLayoutConvConstants:
    """存量 spatial_layout JSON → three_scene 场景载荷转换常量（three_scene.py）。

    three_scene 转换为纯确定性几何计算，社区版/企业版行为一致、不进 edition
    分发（facade 直接导出社区实现，2026-11-30 起为唯一真源）；常量供测试与
    实现共用同一契约数值。
    """
    _CONSTANT_GROUP = True

    # camera_pose.fov 词汇（LLM 输出的字符串）→ 垂直视场角（度）。
    # medium=50 与 three.js 代码契约 setCamera 默认 fov 同源；数值型 fov 原样
    # 采用并 clamp 到 [MIN, MAX]（与 storyboard_camera_chat 的机位参数范围同源）。
    FOV_DEG_CLOSE = 35.0       # close / closeup / narrow / 特写
    FOV_DEG_MEDIUM = 50.0      # medium / 中景
    FOV_DEG_WIDE = 65.0        # wide / 全景
    FOV_DEG_MIN = 15.0
    FOV_DEG_MAX = 120.0

    # 推导画面方位「中央」带：|screen_x| ≤ CENTER_TAN × depth 判中央（约 ±5.7°
    # 死区，避免贴视轴抖动），超出按符号判左/右；边界两侧的对立诊断
    # （screen_position_conflict=error、screen_position_center_mismatch=warning）
    # 由 three_scene.py 依据 written/derived 两侧是否含中央分别发出。
    CENTER_TAN = 0.1
    FLOAT_EPS = 1e-6


class ShotThreeSceneGenerateConstants:
    """既有分镜 three_scene_code 补建（shot_three_scene_generate）生成参数。

    背景：效果模式拆分（「生成3D空间」）为每镜产出 three_scene_code；个别分镜
    因拆分漏写而缺失（「缺 3D 代码」徽标口径 isMissingThreeSceneCode）。补全
    分镜图前检测覆盖，缺失镜先按本组参数补建 3D 场景再生成图片。生成契约复用
    拆分同一套（THREE_SCENE_CODE_REQUIREMENTS / 回复提取 / 校验 / 守卫链），
    本组只控生成与重试预算。
    """
    _CONSTANT_GROUP = True

    # 生成温度：空间布局要稳定可复现，取低值（与按默认图生成世界同源）。
    TEMPERATURE = 0.2
    # 单次生成的输出 token 上限：单镜代码通常 <1KB，留足余量防截断。
    MAX_OUTPUT_TOKENS = 8192
    # 生成尝试上限：模型输出不构成有效代码（缺 setCamera / 序列首镜未
    # startScene 等 audit error）时带错误原因重试；传输层失败同样占次数。
    MAX_ATTEMPTS = 2
    # 单次 LLM 调用超时（秒）：文本生成，远小于世界生成（含图像）。
    LLM_TIMEOUT_SECONDS = 180
    # 画面描述/角色描述注入提示词的长度上限（字符）：超长截断防撑爆提示词。
    DESC_MAX_CHARS = 800
    # 对白注入条数上限：只取前 N 条帮助理解站位，避免长对白撑爆提示词。
    DIALOGUE_MAX_LINES = 6


class ThreeSceneFixtureIdConstants:
    """布景件（fixture）id 命名空间常量（location_3d_space_design.md §2.3/§8.1）。

    背景（2026-12-08 world311 分镜7「笔记本应在画面外」案·根因 3）：拆分模型
    给布景件（吊灯/灯列等摆件）编 `prop_数字` id，与剧本道具撞号——布景世界
    的吊灯与第一镜的扫帚在沙箱里共用 prop_001，扫帚被 moveProp 挪到吊灯位置。
    本组是「布景件 id 前缀 / 剧本道具 id 形态 / 诊断 code」的唯一真源，供
    归一函数（three_code.namespace_fixture_prop_ids）、世界审计
    （audit_world_code）与复用冲突检测（api/storyboard.decompose_parsed_three_codes）
    共用。
    """
    _CONSTANT_GROUP = True

    # 布景件 id 前缀：世界代码里非手持、不随剧情移动的摆件用 fixture_序号
    FIXTURE_ID_PREFIX = "fixture_"
    # 剧本道具 id 形态（props 数组专用命名空间）
    SCRIPT_PROP_ID_RE = r"prop_\d+"
    # 布景件 id 形态
    FIXTURE_ID_RE = r"fixture_\d+"
    # 诊断 code（location_diagnostics / world_warnings 通用渲染）
    DIAG_NORMALIZED = "location_world_prop_id_normalized"          # info：上提时发生了布景件 id 归一
    DIAG_AMBIGUOUS_REFERENCE = "fixture_prop_id_ambiguous_reference"  # warning：旧 id 同时是剧本道具 id，未改写引用
    DIAG_CONFLICT = "location_world_prop_id_conflict"              # error：复用既有世界时布景件 id 与剧本道具 id 相撞
    DIAG_IN_SCRIPT_NAMESPACE = "location_world_prop_id_in_script_namespace"  # warning：audit_world_code 世界代码用了 prop_数字 id
    # 文案里最多列出的 id 数（防噪）
    MAX_LISTED_IDS = 5


class ThreeSlotAnchorConstants:
    """站位-槽位锚定守卫（three_slot_anchor）参数。

    背景：拆分 LLM 直出 three_scene_code 的站位坐标无确定性锚点，模型常把
    角色写到离其 spatial_layout 指派槽位（如「309门体表面/猫眼外侧」）一米
    开外（真机 2026-12-01 故事板8 分镜15/16：程婉指派贴猫眼，代码写在
    (1.42, 1.02) 墙边；同板分镜18 同槽位 (0.18, 0.92) 正确——同板自相矛盾）。
    本组常量控槽位→世界固定装置（fixture）的关键词绑定、期望站位候选生成
    与修复容差；只认「唯一匹配」的强绑定，模糊一律 fail-open 不动坐标。
    """
    _CONSTANT_GROUP = True

    # makeProp 落点按点 fixture 处理时的默认半宽（米）：道具是小件，候选站位
    # 从落点外该距离处起算（与 world_bounds 的 ±0.25m 道具边界同理取小值）。
    PROP_FIXTURE_RADIUS = 0.12
    # 贴靠类槽位（猫眼/门把/门铃——角色要碰到它）的期望站位距 fixture 面距离。
    TOUCH_REACH_METERS = 0.30
    # 邻近类槽位（床/桌/柜/沙发——角色坐/站边上）的期望站位距 fixture 面距离。
    ADJACENT_REACH_METERS = 0.55
    # 修复容差（米）：角色当前站位与任一有效候选的距离 ≤ 该值视为已到位，
    # 不挪动（候选本身已含 reach 距离，容差只吸收朝向差异带来的横向偏移）。
    REPAIR_TOLERANCE_METERS = 0.45
    # 站位候选点判定：体块高度 ≥ 该值为实心体块（墙/门/家具），候选点
    # 不得落在其内（外扩 SOLID_MARGIN）；低于该值视为地面类（地板/地垫），
    # 候选点须至少落在一块地面类体块范围内（墙外没有可站的空间）。
    SOLID_MIN_HEIGHT = 0.45
    FLOOR_MAX_HEIGHT = 0.20
    SOLID_MARGIN = 0.05
    # 「坐姿/卧姿在家具上」判定的槽位 pose 关键词：命中后期望位置是 fixture
    # 盒内（坐进家具），而非盒外候选点（站去旁边）。
    ON_FURNITURE_POSE_KEYWORDS = ("坐", "躺", "卧", "倚", "靠坐", "蜷缩", "蜷")
    # 出画推移：布局标记 offscreen 的角色入画判定已收窄为「只看事实、不自动
    # 推移」（three_slot_anchor 只出诊断与回看摘要事实，自动推移在 16:9 宽画幅
    # 下对画外连续性角色误伤率高，真机 2026-12-01 验证后移除）。


class ThreeSceneAxisConstants:
    """相邻镜越轴（180° 轴线）判定与机位修复参数（three_axis 消费）。

    背景（真机 2026-12-08 world311 第1集分镜4→5）：既有守卫全是**单镜内部**
    检查（入画/穿墙/拍后脑），从不相邻两镜比较机位关系，分镜4 机位在
    赵志高-王小胖轴线一侧 3.11m、分镜5 在另一侧 3.20m（绕焦点方位角相差
    176.8°），观众看到的左右关系整体翻转。本组是判定阈值与修复候选的唯一
    真源；判定用「相机相对轴线的侧」而不是「视线夹角」——正反打两镜视线
    天然接近 180° 但相机在轴同侧，按视线判会误伤。
    """

    _CONSTANT_GROUP = True

    # 骑轴豁免：相机到轴线的水平距离 ≤ 该值（米）视为贴着轴线/正顶视，
    # 侧符号不稳定，不判越轴（真机分镜6→7：环位 0.0°→29.9°，两侧都在脸前）。
    # 取 0.3：真机分镜6 的机位距「李卫国-苏雨晴」连线仅 0.18m（贴轴），
    # 0.15 的旧值会把它当有效侧，叠加上「不在画角色参与建轴」就会误报。
    MIN_SIDE_DIST_M = 0.3

    # 轴线自身旋转上限（度，按无向直线折叠到 0~90）：两镜之间轴线方向转了
    # 这么大，说明角色站位重组或角色本人大幅转身，属于新机位关系，不判越轴
    # （真机分镜3→4：赵志高 facing 247°→40°，机位环位 +45.5°→+55.0° 均在脸前）。
    MAX_AXIS_ROTATION_DEG = 60.0

    # 30° 规则：修复后的机位与上一镜绕轴线锚点的方位角至少差这么多。
    # 真机分镜5 纯镜像后落点与分镜4 只差 13.5°（间距 0.76m）——越轴没了但
    # 变成同机位跳切，必须沿圆弧推开。
    MIN_SEPARATION_DEG = 30.0
    # 推开时在 30° 之上再留的余量（度）：修复结果要经 rewrite_set_camera 写回
    # 代码，坐标保留两位小数，机位半径 3 米左右时取整会带来约 0.2° 的角度
    # 损失——不留余量，落库机位实测只有 29.93°，等于规则没生效。
    SEPARATION_MARGIN_DEG = 1.0

    # 双人轴线最小间距（米）：两人几乎重合时连线方向不稳定，不建轴。
    MIN_PAIR_DIST_M = 0.3

    # 「在画」判定的身体采样高度（米）：任一采样点落在视锥内即算在画。
    VISIBLE_SAMPLE_HEIGHTS = (0.2, 1.0, 1.6)
    # 视锥判定余量（1.05 = 画面边缘外 5% 仍算在画，吸收人偶肩宽）。
    FRUSTUM_MARGIN = 1.05
    # 采样点到相机的最小纵深（米）：贴脸/身后不算在画。
    MIN_DEPTH_M = 0.2

    # 修复候选的穿墙复核：eye 距体块盒外扩该值（米）视为嵌入体块。
    BLOCK_MARGIN_M = 0.05
    # 视线遮挡复核：eye→target 连线上的采样点数与取值区间（避开两端，
    # 终点常落在墙面/道具上，属正常构图）。
    SIGHT_SAMPLES = 12
    SIGHT_T_RANGE = (0.15, 0.9)

    # 诊断 code（location_diagnostics / 预览诊断面板通用）
    DIAG_CROSSING = "axis_crossing"          # warning：检出越轴且未能修复
    DIAG_REPAIRED = "axis_repaired"          # info：检出越轴并已镜像修复
    DIAG_JUMP_CUT = "axis_jump_cut_risk"     # warning：修复后与上一镜方位角仍 < 30°

    # 提示词条款全文属**商业提示词资产**，随 3D 商业包迁入 enterprise
    # （enterprise/services/storyboard_spatial/split_prompts.py 的
    # THREE_SCENE_AXIS_REQUIREMENTS），社区不保留副本——社区拆分链路拿不到
    # 商业包时按「不注入」处理，行为与注入前一致。


class ThreeObjectAnchorConstants:
    """GLB 场景参照物锚定守卫（glb_object_anchor）参数。

    背景（真机 2026-12-20 画布工作流 14）：拆分提示词带着 GLB 场景的空间元数据
    （房间 5.02×4.5m、卷帘门在 z=-2.17），模型仍把「站在卷帘闸下」的角色摆到
    z=2.6——越界钳制只能拉回房间内，修不了「点名了参照物却站反」。守卫不猜
    参照物：模型在角色调用 options 里显式写 near: '<物体名>'，这里只定「声明
    与坐标差多远算不自洽」与吸附落点；提示词条款文案同源引用本组数值。
    """
    _CONSTANT_GROUP = True

    # 声明参照物后，站位离该物体占地（XZ 矩形）超过该距离（米）视为坐标写反/
    # 写飞，吸附到物体旁；以内一律不动（走位途中与家具的距离有正当变化；模型
    # 把 near 写松时也不至于把本来站对的人挪走——误报比漏报代价高）。取值依据
    # （2026-12-20 库内 14 个带元数据的 GLB 场景、176 件非贴地物体）：房间摆反
    # 的偏差中位数 3.3~4.3 米，2.5 米覆盖约六到七成；事故镜（画布工作流 14）
    # 的偏差是 4.69 米。
    MAX_ANCHOR_DISTANCE_METERS = 2.5
    # 吸附落点距物体占地的余量（米）：贴墙薄物件沿进深轴、方桌按角色所在侧。
    ANCHOR_REACH_METERS = 0.5
    # 房间范围已知时吸附落点距墙的最小余量（米，与越界钳制 margin 同值）：
    # 角色当前所在一侧的落点贴墙/出房间时改落到另一侧。
    ROOM_EDGE_MARGIN_METERS = 0.3
    # 翻转判定：吸附前后站位分居房间中心两侧、且两侧离中心都不小于该值（米）
    # 才视为「模型把房间摆反了」，朝向沿该轴镜像（背朝卷帘门面向房间 → 仍面向房间）。
    FLIP_MIN_OFFSET_METERS = 0.3
    # 贴地薄物件（地毯/地垫：高度 ≤ 该值且底面贴地）的「旁边」= 站到它上面
    # （占地内离角色最近的点），而不是占地外。
    FLOOR_MAX_HEIGHT = 0.20
