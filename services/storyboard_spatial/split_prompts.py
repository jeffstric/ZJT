"""效果模式拆分的商业提示词资产（从 llm/script_parser.py 迁入）。

每镜 three_scene_code 硬约束全文、场景权威世界小节、增量空间契约小节、
JSON 示例的 3D 注入与画面描述口径切换。沙箱 API 与
web/js/storyboard/spatial_3d_preview.js replaySequence 注入的 helper
一一对应，两端需同步修改。

主仓拆分编排经 Provider（EnterpriseStoryboardSpatialProvider 白名单）
读取本模块；社区版不注入这些条款。

makeActor/moveActor 的 options 键 `near`（2026-12-20，参照物锚定）：站位所依据的
固定件名，只是给服务端校验站位用的声明（glb_object_anchor）——沙箱与前端 helper
不读它，无需两端同步；条款见 glb_object_anchor.build_glb_anchor_clause。

空间提示词改造（storyboard_spatial_prompt_plan.md，2026-12-11）：
- THREE_SCENE_CODE_REQUIREMENTS 不再进拆分 prompt（3D 由独立异步任务
  生成），保留为 3D 生成 prompt 的代码要求单一真源
  （location_world_generate.py / shot_three_scene_generate.py 引用）；
- 拆分侧新增 SPATIAL_PROMPT_REQUIREMENTS：每镜输出 spatial_prompt
  （机位/人物空间/背景/接触/门窗开闭），叙事字段禁写空间事实；
- orbit_degrees（环位）条款删除（D3）：机位相对角色脸的环位角由 3D
  派生（ring_degrees），不再让 LLM 写数值 orbit_degrees 重写机位。

缺码修复（2026-12-22）：异步 3D 管线关闭时旧同步路径仍要求拆分 LLM 每镜
直出 three_scene_code，但 12-11 改造后该字段既不在「必须严格按照」的 JSON
示例里、条款又自称「3D 生成任务产物约定」→ 模型整段/整镜省略（线上
2026-12-17~19 共 8 起缺码现场，8/8 的 json_example_mentions_three_code=false）。
- 拆分侧改注入 SPLIT_THREE_SCENE_CODE_REQUIREMENTS（由单一真源派生的拆分口径：
  标题不再自称 3D 生成任务产物、去掉对 spatial_prompt 的引用——默认配置下
  拆分根本不要求该字段）；
- JSON 输出示例恢复 three_scene_code 字段注入（_inject_three_code_example）。
"""
import json
import logging
from typing import Any, Dict, Optional

from config.three_scene_constants import ThreeSceneEntranceConstants
from services.storyboard_spatial.env_glbs import format_spatial_meta_prompt

logger = logging.getLogger(__name__)

# three.js 空间代码硬约束（3D 生成任务的产物约定；不再是拆分 prompt 的一部分）。
# 沙箱 API 与 web/js/storyboard/spatial_3d_preview.js replaySequence 注入的
# helper 一一对应，两端需同步修改。
_THREE_SCENE_CODE_REQUIREMENTS_RAW = """

**【three.js 3D 空间代码（3D 生成任务产物约定）】**
本次任务为分镜生成 `three_scene_code` 字符串——用 three.js 代码表达该镜的完整空间状态。代码在受控沙箱内顺序执行（从空间序列首镜重放到本镜），可用变量与 API：

- `THREE`：three.js 命名空间；`scene`：当前场景；`camera`：本镜相机；`actors` / `props` / `stage`：已注册对象表（如 `actors.林晓`）。
- `startScene('场景名')`：开始新的空间序列（清空并重建）。
- `makeStage('名字', 宽, 深, x, z, {h, y, color})`：场景体块（桌/车/沙发/墙），默认落地。宽沿横向（X），深沿纵深（Z）；默认照片约定 -Z 近、+Z 远。顺着视线的长条家具，较大的数写在深，不要写在宽。**`y` 是体块底面（落地那一面）的离地高度，不是中心高度**——落地的东西（墙、门、落地家具）一律写 `y: 0` 或省略 `y`；只有确实架空的体块才写 `y`（门楣=门顶上方、吊顶、吊柜、挂在墙上的便签/海报/窗框，此时 y=下沿离地高度）。把 y 写成中心高度会让门和墙悬空约一米（真机返工实锤）。
- `makeActor('角色名', x, z, {facing, pose, near})`：创建角色站位（人偶）；facing 为朝向角度（度，0=+Z，90=+X）。`pose` 是身体高度相对站姿的比例，写数字：站着 `1`，蹲着约 `0.62`（会弯膝），坐着约 `0.55`。预览按这个数摆人偶，不从画面文字里猜蹲或坐。旧代码里的 `蹲` / `坐` 仍能用。`near` 是可选的站位参照声明：写站位所依据的那件固定件的名字（见下方「场景参照物锚定」条款），沙箱不读它、只供系统校验站位，没有参照依据就不写。**名字契约**：`makeActor`/`moveActor` 的 `'角色名'` 与 `makeProp` 的 `hold: '角色名'` 必须与角色卡全名（下方「在场角色」名单里的名字）**逐字一致**，禁止写对白里的称呼/昵称（如对白带「辉哥」而名单全名是「张兆辉」，必须写「张兆辉」）；同一人跨镜也沿用同一全名，链上 moveActor 引用同一名字。
- `makeProp('道具名', x, z, {id, y, hold, hand, aim, build})`：创建道具。`id` 必须等于本段 props 数组里的道具 id（如 `prop_001`），同一件道具在整段空间序列里只用这一个 id。两件外形相近或显示名相同的道具必须用两个 id，不能共用，也不能靠名字并成一件。**布景件（非手持、不随剧情移动的摆件，如灯列、吊灯）不属于剧本道具**，`id` 用 `fixture_序号`（如 `fixture_001`、`fixture_002`），**禁止写 `prop_数字`**——那是剧本道具专用命名空间，撞号会让移动指令指错件。y 为中心高度（可选，默认 0.3）。桌面按桌面高度写。相对身体的高度先按常识估，不要写死膝高或眼高；拆分后系统会把这套人偶的髋、膝、脚、手、头实测坐标发回，你再改一版坐标。**手里握着/拿着的道具必须写 `hold: '角色名', hand: 'right'`（左手写 `'left'`）**。预览会把这件道具放到该角色这只手的掌心，不要用脚边坐标或一个固定高度冒充手持。这根道具的尖端要碰到另一件道具时，由你写 `aim: '目标道具的 id'`（例如 `aim: 'prop_001'`）。预览只认这个 id，把尖端贴到那件道具表面，杆身从手指向它。不从画面文字猜，所以换语言也不用维护说法列表。没写 `aim` 就不转向。后续镜仍要指向时，`moveProp` 继续带上 `aim`。被指向的道具必须先摆在角色面前，预览不会把身后的道具搬到面前。x,z 写在角色身侧约 0.25 米，只作为没有手骨时的回退。**外形必须写 `build: function (group) { ... }`**，在 group 的局部坐标里用 three.js 网格画出这件道具的真实大小和形状（原点就是道具中心）。糖果可以是半径 0.025 的小球，南瓜可以是半径 0.12 的球，魔杖可以是细圆柱再 `rotation.x = Math.PI / 2` 放倒。只允许 `THREE.Mesh`、`SphereGeometry`、`BoxGeometry`、`CylinderGeometry`、`ConeGeometry`、`MeshLambertMaterial`。禁止 `scene.add`、`TextureLoader`、贴图、外部加载。人用 `makeActor`，桌/墙/车/台阶用 `makeStage`。
- `moveActor('角色名', x, z, {facing, pose, near})`：人物运动（后续镜修改已有角色位置/朝向/姿态，姿态取值同 makeActor）。
- `moveProp('prop_001', x, z, {y, hold, hand})`：按道具 id 移动。第一个参数必须是这件道具的 id，与 `makeProp` 里的 `id` 相同，不要写中文名。不改外形，外形只在第一次 `makeProp` 的 `build` 里写。没有单独 id 的旧道具才把显示名当作 id。道具仍握在手里时必须带上原来的 `hold` 和 `hand`；放下或改放到桌上/地上时不要写 `hold`。
- `setCamera(eyeX, eyeY, eyeZ, targetX, targetY, targetZ, fov)`：**每镜必须调用**，确定镜头位置与朝向（fov 默认 50）。
- `loadEnv('GLB地址', {x, y, z, rotationY, scale})`：加载现成 3D 房间环境（GLB 模型：墙/地板/门窗/固定家具已内置，Y-up、米制、原点在地板中心）。**只有下方给出「现成 3D 环境（GLB）清单」且列出了本场景时才允许写**：空间序列首镜 `startScene('场景名')` 之后紧跟 `loadEnv('<该场景的URL>')`，并且**此后禁止再写 `makeStage`、`addGround`、固定 `makeProp`（fixture_）等任何布景行**——房间以 GLB 环境为准，再写体块会在 GLB 房间里双重渲染出体块房。之后照常 `makeActor` 写角色站位、手持道具 `makeProp`（带 `hold`）、`setCamera`。未列出的场景仍按条款用 `makeStage` 自建布景。`x, y, z, rotationY, scale` 均可选（默认 0/0/0/0/1），一般什么都不写；环境加载是异步的，预览会等加载完成再摆人物与机位，不用考虑时序。

必须遵守：
1. **空间序列首镜**（本段第一镜且上一镜与它同场景连续时不适用；剧本第一镜、场景切换后的第一镜、或下方给出「上一镜代码」但剧情硬切换场景时）：必须以 `startScene(...)` 开头。按该场景描述里的大块用 `makeStage` 摆出地面范围、墙、门、窗、柱，以及这一镜能看见的重复灯列或南瓜列；每一盏灯、每一个南瓜用自己的 `makeProp`，`id` 用 `fixture_序号`（如 `fixture_001`、`fixture_002`），不要共用，不要用 `prop_数字`。只写体块，不雕刻、不贴图。然后用 `makeActor` 给出**全部在场角色的站位**，最后 `setCamera`。如果本消息附了场景参考图，房间轴线以照片为准，不要为了这一镜的叙事机位把房间转 90 度。这段照片说明对任何场景通用（内景/外景都适用）；具体有哪些家具和陈设，一切以照片为准，提示词不列举任何场景特有的家具。照片里可见的大块（墙、门窗、固定陈设）按照片里的相对位置摆：照片左物体 x 为正、照片右物体 x 为负、近处 z 为负、深处 z 为正。**判断家具属于哪面墙，看它贴着哪面墙、与谁同墙，不按画面左/右直接映射侧墙**：与门在同一面墙的家具（门边的桌子、门旁/门上方的便签海报）写到门那面端墙上——与门同一个 z、沿 X 排开贴着同一面墙（端墙 = 深处 +Z 那面）；只有确实贴在两侧墙上的家具才写 ±X 侧墙。判断远近以门、床等已知大件为参照（与门同墙 = 在深处 +Z 端），不要只看画面占比——大家具显大不等于离相机近（真机实锤：与门同墙的书桌被错放到 -Z 近端一整面墙之外）。画面左侧的沿 +X 从近到远排开（指确实贴在左墙的家具，分成多段，颜色与墙明显不同，不要和墙合成同一块浅色长方体），画面右侧的贴 -X 侧的墙，画面深处的靠 +Z 远端；照片里没有的大件不要发明，照片里明显的大件不要漏掉。makeStage 的第一个尺寸是宽（横向，X），第二个尺寸是深（纵深，Z）。顺着视线的长条家具长轴写在深上，短轴写在宽上，例如 makeStage('长凳', 0.6, 2.4, 0, 0, {h: 0.45})，不要写成 makeStage('长凳', 2.4, 0.6, 0, 0)（长凳只是写法示例，不是要求每个场景都摆长凳）。门的位置以照片为准：照片里能看到门或门框在哪面墙（包括贴着画面左右边缘的近处门、端墙正中的门），就把门洞写在哪面墙上；**严禁把照片里清晰可见的门写到 -Z 近墙（=摄影师背后那一面）**——照片拍的是"摄影师眼前"的景象，门出现在照片里，门就必须在摄影师视线前方的墙上（远端墙/左墙/右墙）；把门放近墙等于让它长在摄影师背后，与照片直接矛盾，判不合格重出。只有照片里完全看不到门时，才把门洞默认放在镜头这一端——近墙拆成左右两段，中间留 __ENTRANCE_GAP_RANGE__ 米门洞，并写门楣或门框；露天或没有墙的场景自然没有门，不需要硬造。室外建筑立面（居民楼、单元门口、沿街房）同理且必须真开洞：带门洞的墙拆成洞口左右两段加门楣，门扇写在洞口平面上；门、窗、空调、雨棚、信箱等立面构件贴在墙体朝向相机的外皮面上（允许半嵌，禁止整体埋进墙体内部——埋进去渲染不可见，真机实锤：单元门埋进 1.2m 厚楼体、整面实心墙盖住门洞）。有台阶/楼梯时沿走向逐级升高：最高一级紧贴入口平台或门槛，最低一级在离入口最远端，入口平台面与最高一级齐平、门从平台面起算（门的 y=平台高）；禁止写成离入口越近越矮的反坡（真机实锤：单元门口台阶反向）。墙上挂件（便签、海报、报纸、画框、窗框）的颜色必须与所在墙面**明显对比**（便签用黄色系），禁止与墙同色或近色——渲染里同色挂件会融进墙面不可见（真机返工实锤）。封闭房间必须至少留一个入口，禁止把入口那一端整面墙省掉、做成没有墙的开放侧。`setCamera` 仍写这一镜自己的叙事机位，不要把照片机位原样抄进 `setCamera`，也不要把照片贴到体块上。**封闭房间必须留门洞**：房间类场景（有 ≥3 面墙）至少留一个入口。入口那一端的墙必须留下，拆成左右两段再加门楣或门框，中间留 __ENTRANCE_GAP_RANGE__ 米门洞；禁止把入口这一端整面墙省掉，变成没有墙的开放侧。门口地面留可站人的空隙，门洞不被大件道具堵死，位置服务于角色入场动线（角色从门洞走位进屋，不能凭空出现在屋内）。
2. **空间关系保持的后续镜**（含与上一镜同场景连续的**本段第一镜**）：**禁止** `startScene`、禁止用同一个 id 重建已有道具；只写增量调整——人物运动用 `moveActor(...)`，道具移动用 `moveProp('prop_001', ...)`（引号里是该道具自己的 id），新角色入场用 `makeActor(...)`，新道具才 `makeProp` 并带上自己的 id；然后必须 `setCamera(...)`。这一镜要拍的东西、动作或充满画面的部位，和本段已经写过的镜头不同时，机位必须能一眼分开：距离、高度，或站到主体的另一侧，至少明显变一项。同一只眼睛、同一个焦点上只挪几厘米，或眼睛移动不到本镜拍摄距离的两成，仍是同一个画面。只有这一镜明确延续上一镜、没有新的视觉信息时，才沿用那一镜的眼睛和焦点。一镜内部的「镜头固定」只表示这一镜不要推拉，不是去抄另一镜的机位。
3. 坐标系：世界采用 Three.js Y-up，地面 y=0，单位为米。默认照片机位位于 -Z 侧，朝 +Z 看：默认照片左侧 = +X，默认照片右侧 = -X；照片近处/相机这一端 = -Z，照片深处/远端 = +Z。俯视图另有自己的屏幕方向：+X=图右，+Z=图下。其他叙事机位的画面左右必须由各自 eye/target 投影决定，不能套用「+X 永远是画面左」。角色站位在 (x, z) 平面；机位高度用 eyeY 表达，对准这一镜要拍的部位。
4. 场景里只保留这些大块，不要堆灰尘、纸屑这类碎屑。道具外形写在 `makeProp` 的 `build` 里，可以因此多几行几何。**禁止** import、requestAnimationFrame、DOM、window、console.log、新建 Renderer、`scene.add`、贴图和 `TextureLoader`。
5. 站位与机位必须与本镜 `spatial_prompt` 的空间语义一致（机位在哪/朝哪、谁在谁前后左右、机位在车内还是车外）。
6. `three_scene_code` 是 JSON 字符串字段，换行用 \\n 转义；角色名/道具名与剧本一致（中文原名）。
7. **机位由你写定**：`setCamera` 的焦点对准这一镜真正要拍的东西。拍角色的脸就对准头，拍道具或两件道具的接触处就对准那个点，**距离必须与景别文字自洽**——机位距焦点（主体）的距离参考（人偶身高 1.75 米、FOV 45）：特写 0.6～1.2 米、近景 1.2～2.2 米、中景 2.2～4.0 米、全景 4～7 米、远景 7 米以上。写「中景」却把机位放在 6 米外，成图会变成全景——景别词与距离不符是最常见的返工原因，写完 setCamera 回头核对一遍距离。预览不会因为景别文字里有「特写、近景、中景、全景、远景」而改写机位，也不会因为画面里没有「背影」就把背后的机位转到面前。垂直角度跟画面走：微俯就是机位略高于主体往下看。画幅可能是竖屏，水平视野窄：同一镜要同框的两个人必须相对机位横向并排（各自到机位的距离接近），不要一人贴着镜头、另一人在纵深深处；竖屏里装不下就只让这一镜的主体入画，不要靠拉远机位凑同框（会破坏景别）。画幅已知且是竖屏时，下方另给同框的量化硬约束。同一段里，画面信息不同的两镜不要写成同一个机位。
8. **站位间距硬规则**：预览人偶肩宽约 0.7 米——任意两个角色站位的水平距离必须 ≥0.8 米（正面对谈 1.2~2 米），**严禁两个站位重叠或小于 0.65 米**（人偶会互相穿模）；多角色同场时站位拉开阶梯分布。手里的道具用 `hold` 和 `hand` 交到掌心，不要放在脚边地面。桌面、地面、膝上、以及角色正在看或用杖尖抵住的道具，放在该角色脸朝向的前方并写对 y，不要写 `hold`，不要放到背后。**没有 hold 的道具坐标不得与角色站位重合**。不同道具的 (x, z) 不要写在几乎同一点；需要挨在一起时（南瓜在膝上、糖在灯里）用各自的真实尺寸，避免两个同样大的球叠在一起。**站立角色不穿家具**：`pose` 为 1 或未写（默认站立）的角色站位，禁止落在任何 `makeStage` 家具体块范围内（长凳/椅/柜/桌等），与体块边缘至少留人偶半宽 0.35 米；只有坐/蹲（pose<1）才允许把站位写进坐具（凳/椅/沙发/床）范围。站立站位写进家具会被守卫自动挪出并产生返工。**身体也不许贴穿体块表面**（门/墙/柜面）：站位中心距任何体块表面至少 0.35 米——人偶躯干厚约 0.4 米、前伸手约 0.4 米，贴门站会让躯干和手臂穿进门板（真机返工实锤：伸手按门把的角色写在门前 0.12 米，整条前臂穿门）。伸手触门把/按门铃/够墙上物件时，角色站在目标前 0.4～0.6 米、靠伸手够到，不要整个人贴上去。pose<1 同样只豁免坐具级矮块（块顶 ≤0.8 米的凳/椅/沙发/床/桌面）；半蹲半站嵌进门、墙、高柜仍判穿模，会被守卫自动挪出并产生返工。
9. **人与道具的朝向**：`facing` 是脸看的方向。水平前方是 `(sin(facing°), cos(facing°))`：0 看向 +Z，90 看向 +X（默认照片机位在 -Z 侧：角色要面对照片机位、面向镜头，写 `facing: 180`；`facing: 0` 是背对照片机位）。角色能看见、低头看、膝上搁着、用手指向或杖尖抵住的道具，中心必须在这个方向前方 0.25～0.55 米（蹲姿膝上取 0.3～0.5 米）。放到朝向的反方向就是屁股后面，角色看不见，禁止。先按画面定 `facing`，让脸朝向他正在看的那件道具，再把道具摆到面前。画面左/右是相对镜头的，不能为了凑画面左右把道具甩到角色身后。角色自己的腿、手臂和躯干会挡住道具：膝头搁着、低头看着、杖尖抵着的东西必须露在肢体外面。蹲姿放在膝盖上方或小腿前方（沿脸的前方约 0.35～0.5 米，中心大约在膝盖高度），让角色自己和镜头都看得见。禁止放在胯下、两腿之间或屁股下面。
10. **镜头语言（环位由 facing + setCamera 决定）**：机位绕到角色脸的哪一面（正位/侧位/背位），由角色 `facing` 与你写的 `setCamera` eye 共同决定——机位落在脸前方 `(sin(facing°), cos(facing°))` 方向上就是正位，落到反方向就是背位。要拍脸就把机位放到脸前方，要拍背影就放到身后；系统不再读取任何「环位角」结构化字段，也不会按数值重写 eye，`setCamera` 就是最终机位。垂直默认平视：机位高度靠近这一镜要拍的部位，视线接近水平。拍脸时对准头，不要套用记过的眼高。俯视、仰视只在画面要表现弱势或权威时用，默认倾角约 45°。不要用接近头顶的 90° 俯拍当普通镜头。
11. **画面描述禁写画面方位**：`opening_frame_description` / `scene_detail` 等画面描述文本**不要写人或物在画面中的左/右位置**（「画面左下」「画框右侧」「中部偏左」「占右下三分之一」这类）。人在画面中的左右由 `setCamera` 机位与站位唯一决定，服务端按机位投影生成构图指令注入生图——描述写相反方位时生图模型会跟着描述走，成图与 3D 空间不一致（真机实锤）。描述只写叙事、动作、光影与景别氛围；景别（远景/特写）与镜头倾向可以写。写偏了服务端会让校对模型按投影改回，不要依赖这道兜底。**物体自身的左右同样禁写**：「沙发左座」「沙发左侧」「床的右边」「桌子左手边」这类以物体自身为参照的左右，生图模型会当成画面左右来画；而镜头正对物体时，物体自身的左往往正好落在画面右侧（真机 2026-12-10 故事板144分镜3：描述写「太太坐沙发左座、爱莉丝坐右座」，3D 站位与之一致，机位正对沙发，成图左右与 3D 相反）。一律改用不含左右的参照：「靠壁炉一侧」「靠窗一侧」「靠近门口的那头」。

正例（空间序列首镜，面包车双人坐姿对话——坐着写 pose: 0.55，中景双人完整入画）：
```
startScene('面包车驾驶室');
makeStage('车壳', 2.4, 1.5, 0, 0, {h: 1.6, color: 0x8a8f98});
makeStage('中控台', 0.5, 1.2, 0, -0.1, {h: 0.7, y: 0.35});
makeActor('奶酪', -0.55, 0.3, {facing: 90, pose: 0.55});
makeActor('奶昔', 0.55, 0.2, {facing: -90, pose: 0.55});
setCamera(0, 1.15, 3.8, 0, 1.05, 0.25, 45);
```
正例（右手握着魔杖，蹲着看面前膝上的南瓜。facing 0 表示脸朝 +Z；南瓜在站位点前方约 0.4 米、略偏角色右手。魔杖写 hold，南瓜不写 hold。正例里的 y 只是第一稿，不是这套人偶的膝盖高度）：
```
makeActor('哈利·波特', -1.2, -0.6, {facing: 0, pose: 0.62});
makeProp('被踩瘪的南瓜灯', -1.32, -0.2, {id: 'prop_001', y: 0.6, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.12, 14, 10), new THREE.MeshLambertMaterial({ color: 0xc4692a })));
}});
makeProp('哈利的魔杖', -1.35, -0.15, {id: 'prop_004', y: 0.5, hold: '哈利·波特', hand: 'right', aim: 'prop_001', build: function (group) {
  var mesh = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.01, 0.36, 8), new THREE.MeshLambertMaterial({ color: 0x6b3f1d }));
  mesh.rotation.x = Math.PI / 2;
  group.add(mesh);
}});
setCamera(-2.9, 1.0, 1.1, -1.2, 0.7, -0.6, 40);
```
正例（道具外形由 build 画出真实大小：糖果远小于南瓜，魔杖是放倒的细柱；每件道具有自己的 id。下面这组没有角色握持，所以不写 hold）：
```
makeProp('包糖纸的糖果', 1.0, 17.5, {id: 'prop_002', y: 0.5, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), new THREE.MeshLambertMaterial({ color: 0xe85d4c })));
}});
makeProp('被踩瘪的南瓜灯', 1.05, 17.65, {id: 'prop_001', y: 0.6, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.12, 14, 10), new THREE.MeshLambertMaterial({ color: 0x3dba8b })));
}});
makeProp('魔杖', 1.15, 17.8, {id: 'prop_003', y: 0.55, build: function (group) {
  var mesh = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.01, 0.36, 8), new THREE.MeshLambertMaterial({ color: 0x6b3f1d }));
  mesh.rotation.x = Math.PI / 2;
  group.add(mesh);
}});
```
正例（后续镜只按 id 移动，不重写外形）：
```
moveProp('prop_001', 0.9, 18.75, {y: 0.6});
setCamera(2.9, 1.45, 20.2, 1.0, 1.05, 18.8, 38);
```
正例（后续镜，奶酪下车走向车尾，机位切到车尾全身景）：
```
moveActor('奶酪', -1.2, 1.6, {facing: 180});
setCamera(0, 1.6, 4.6, -0.8, 1.0, 1.2, 45);
```
12. **画面描述与 3D 机位的分工（本条优先于前文对画面描述的「场景布局/构图信息/相机位置/画面落点」相关要求）**：镜头从哪里朝哪里拍、人与家具落在画面什么位置，由 `three_scene_code` 的 `setCamera` 与站位唯一决定，服务端按机位投影生成构图事实注入生图；你无法从 `setCamera` 的数字推算当前画幅里装得下什么，凭想象写的布局几乎必然与机位投影相反（真机实锤：竖屏机位下长凳只在画面角落露出一角，描述却写「房间中央横着长凳」，成图跟着描述画错，3D 审查 fail）。因此画面描述（opening_frame_description / scene_detail）：
   - **不写布局与构图**：不写「房间中央」「沿墙排开」「远端墙上」「纵深处」「前景」「贯穿画面」「三分线」「透视线条」这类画面位置/构图表述；
   - 环境只写**镜头看得到的大件**，并以角色身体为参照（「他身后的门洞」「他手边的长凳一端」）；画幅为竖屏时水平视野只有约 26°（FOV 45、9:16），沿房间长轴取景时两侧墙上的大件多半在画面外，更不要逐件罗列；
   - 机位位置、拍摄方向、主要角色的画面落点**只由你输出的 `setCamera` 与站位承载**（生成任务输入的 `spatial_prompt` 是空间依据，不是要抄进描述的文本）；画面描述是既有叙事输入，不要复述其中的空间句；
   - 画面描述写：角色动作、姿态、表情、手中物件、光影与景别氛围。
13. **单场景硬约束（一个 three_scene_code 只表达一个场景）**：本镜代码里的 `startScene` 场景、全部 `makeStage` 布景、全部 `makeActor` 站位必须属于**同一个物理空间**——即本镜 `location_id` 绑定的那个场景。系统按单场景建模 3D（一个场景一套布景世界），**严禁**把另一场景的角色 `makeActor` 进当前场景、或把另一场景的家具 `makeStage` 进来——3D 只能建当前场景的布景，另一场景的人会被连人带姿势压进当前布景里（真机实锤 2026-12-11 故事板155分镜2：镜头绑门厅，客厅沙发上抬头的母女被写进同一镜，3D 把两人摆成「坐在门厅空气沙发里」）。剧本同一节拍横跨两个场景（如门厅的人与客厅的人隔空呼应）时，必须按场景拆成多个镜头各自出代码，本镜只写本场景那一半；另一场景角色的反应留给绑定那个场景的镜头，禁止在本镜代码里用「隔壁房间」「客厅方向」之类的理由给他们排站位。
"""

def _entrance_gap_range_text() -> str:
    """门洞宽区间文案(单一真源 config/three_scene_constants.py;:g 去尾零)。"""
    return (
        f"{ThreeSceneEntranceConstants.GAP_MIN:g}～"
        f"{ThreeSceneEntranceConstants.GAP_MAX:g}"
    )


THREE_SCENE_CODE_REQUIREMENTS = _THREE_SCENE_CODE_REQUIREMENTS_RAW.replace(
    "__ENTRANCE_GAP_RANGE__", _entrance_gap_range_text())


# ---- 拆分侧专用 3D 条款（异步 3D 管线关闭、拆分内联产 three_scene_code 时注入）----
# 单一真源仍是 THREE_SCENE_CODE_REQUIREMENTS（3D 生成任务在用），这里只按拆分口径
# 派生、不复制全文：拆分模型读到「3D 生成任务产物约定」会判定该字段不属于本次
# 输出而整段不写（线上 2026-12-17~19 共 8 起缺码现场）。锚点缺失只告警不阻断，
# 由 tests/services/test_split_prompts_three_code_clause.py 断言全部命中。
_SPLIT_CLAUSE_REPLACEMENTS = (
    (
        "（3D 生成任务产物约定）",
        "（每镜必须输出 three_scene_code）",
    ),
    (
        "本次任务为分镜生成 `three_scene_code` 字符串",
        "本次剧本拆分必须为**每一个分镜**输出 `three_scene_code` 字符串",
    ),
    (
        "与本镜 `spatial_prompt` 的空间语义一致",
        "与本镜的画面描述一致",
    ),
    (
        "（生成任务输入的 `spatial_prompt` 是空间依据，不是要抄进描述的文本）",
        "",
    ),
)


def _split_clause_text() -> str:
    """按拆分口径派生 3D 条款（避免与 3D 生成任务真源漂移）。"""
    text = THREE_SCENE_CODE_REQUIREMENTS
    for anchor, replacement in _SPLIT_CLAUSE_REPLACEMENTS:
        if anchor not in text:
            logger.warning(
                "拆分侧 3D 条款锚点未命中，口径切换缺一条: %r", anchor[:48],
            )
            continue
        text = text.replace(anchor, replacement, 1)
    return text


SPLIT_THREE_SCENE_CODE_REQUIREMENTS = _split_clause_text()



# 相邻镜机位同侧（180° 轴线）条款：与静态条款分开，便于按商业包版本单独
# 迭代（社区拆分链路拿不到本资产时不注入，行为与注入前一致）。
# 口径与修复实现同源（services/storyboard_spatial/three_axis_repair.py
# + 主仓公共判定层 services/storyboard_spatial/three_axis.py）。
THREE_SCENE_AXIS_REQUIREMENTS = """
【相邻镜机位同侧（180° 轴线）硬约束】
- 相邻两镜若共同拍到同一对角色，两个机位必须留在**两人连线的同一侧**；共同拍到的只有一人时，留在该角色视线（facing 方向）的同一侧。
- 判据是**机位位置**，不是镜头朝向：正反打两镜的视线方向可以相差接近 180°，但两个机位必须在轴线同侧。
- 需要换侧时，只能靠角色走位或插入一个过渡镜；禁止把机位直接甩到轴线另一侧。
- 相邻两镜机位绕拍摄主体的水平方位角至少差 30°（避免同机位跳切），但不得越过轴线。
- 场景切换（换 location / startScene）不受此约束。
"""


def _build_location_worlds_prompt(
    location_worlds: Any,
) -> str:
    """P0-A「场景权威 3D 布景世界」上下文小节（scene_3d_world_binding_design.md §2.1）。

    location_worlds: [{'name': 场景名, 'world_code': world 代码全文}]，由
    script_split_engine._load_location_worlds_for_task 注入（world 为空的
    场景不在表内）。对已列出的场景：世界 = 唯一布景真源，禁止重摆布景；
    对未列出的场景（world 空的首拆/新场景）：维持静态首镜条款
    「按照片自建布景」完全不变——本函数返回空串时行为与现状逐字节一致。
    与静态 THREE_SCENE_CODE_REQUIREMENTS 的冲突消解由小节显式声明：
    对注入场景，首镜「摆出布景」条款不适用（静态文本不改）。
    """
    items: List[Tuple[str, str]] = []
    for item in location_worlds or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        code = str(item.get("world_code") or "").strip()
        if not code:
            continue
        items.append((name or "（未命名场景）", code))
    if not items:
        return ""
    world_sections = "\n\n".join(
        f"—— 场景「{name}」权威世界代码：\n```js\n{code}\n```"
        for name, code in items
    )
    listed_names = "、".join(name for name, _ in items)
    return f"""

【场景权威 3D 布景世界（优先级最高，覆盖首镜摆布景条款）】
下列场景在系统中**已有权威 3D 布景世界**（用户确认过的房间，坐标唯一真源）：{listed_names}。
对**这些场景**，上方 three.js 空间代码条款第 1 条中「用 makeStage 摆出地面范围、墙、门、窗、柱……」的要求**不适用**，改按下面给出的世界代码与硬性规则执行；对**未列出**的场景（新场景 / 世界为空的首拆），维持原条款不变。

{world_sections}

已列出场景的硬性规则（违反会导致站位错位、穿墙、空景，发布时你写的布景会被丢弃而坐标保留，是最严重的返工原因）：
1. **空间序列首镜**（剧本第一镜、场景切换后的第一镜、或上一镜没有代码时）仍以 `startScene('场景名')` 开头，但**之后禁止写任何 `makeStage`、固定 `makeProp`、`addGround` 等布景行**——渲染时系统会把世界自动叠加到该场景的每一镜；直接写 `makeActor`（全部在场角色站位）、手持道具 `makeProp`（带 `hold`）、`setCamera`。**与上一镜同场景连续的本段第一镜不是序列首镜**：不写 `startScene`，与其它后续镜一样只写增量（人物运动 `moveActor`、新角色入场才 `makeActor`），再 `setCamera`，与上方代码条款第 2 条一致。
2. 所有站位与机位坐标必须落在世界地面范围内（上面世界代码中地面/墙体体块围出的 XZ 范围）；**门洞 = 世界代码中相邻墙段之间的地面缺口**，家具方位一律以世界代码为准，不要按场景照片重新推断。
3. 角色入场动线必须经过该门洞（从门洞走位进屋），禁止凭空出现在屋内。
4. `setAnchor` 由系统管理，**禁止 LLM 写**。
5. 场景照片降级为材质/氛围/家具样式参考，**不再作为房间轴线与门位依据**（优先级：世界代码 > 照片）。
6. 世界代码里 `id: 'fixture_序号'` 的是**布景固定件**（灯列、吊灯等摆件，不属于剧本道具）：**不得对它们写 `moveProp` 或 `hold`**；`prop_数字` 的 id 只对应 props 数组里的剧本道具。对布景件写移动/持握会让剧本道具指错件，是最严重的坐标错乱来源。
"""


def _build_env_glb_prompt(
    env_glbs: Any,
) -> str:
    """【现成 3D 环境（GLB）清单】上下文小节（spatial_3d_preview_design.md §29）。

    env_glbs: [{'name': 场景名, 'glb_url': GLB 地址}]，由
    script_split_engine._load_env_glbs_for_task 注入（glb_url 为空/非法的
    场景不在表内）。对已列出的场景：首镜 startScene + loadEnv 替代
    makeStage 房间布景，且 GLB 优先于「场景权威 3D 布景世界」（两者同在时
    不叠写世界布景）；对未列出的场景返回空串，行为与现状逐字节一致。
    静态 loadEnv helper 条款（THREE_SCENE_CODE_REQUIREMENTS）只定义语法，
    本小节定义哪些场景可用与冲突消解优先级。
    """
    items: List[Tuple[str, str, str]] = []
    for item in env_glbs or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("glb_url") or "").strip()
        if not url:
            continue
        # 世界坐标空间元数据（编辑器保存落库 spatial_json，Image #81）：
        # 有元数据的场景附布局文本块，LLM 站位/机位按真实布局落点
        meta_text = format_spatial_meta_prompt(item.get("spatial"))
        items.append((name or "（未命名场景）", url, meta_text))
    if not items:
        return ""
    env_lines = "\n".join(f"- 场景「{name}」：`{url}`" for name, url, _ in items)
    listed_names = "、".join(f"「{name}」" for name, _, _ in items)
    meta_blocks = "\n\n".join(
        f"—— 场景「{name}」世界坐标空间元数据（Y-up 米制、原点=地板中心）：\n{meta_text}"
        for name, _, meta_text in items if meta_text
    )
    # 有元数据才附加小节与优先级规则；无元数据零回归（与旧行为逐字节一致）
    meta_section = (
        f"""

{meta_blocks}

带元数据场景的房间尺寸、门位与家具方位/朝向以上述世界坐标元数据为准；角色站位与机位必须避开元数据列出的家具占位、落在房间 XZ 范围内（优先级：空间元数据 > 场景参考图与常识）。"""
        if meta_blocks else ""
    )
    extra_rule = (
        "6. 给出世界坐标空间元数据的场景，房间尺寸与门位/家具方位以该元数据为准"
        "（第 3 条「以场景参考图和常识为准」对已给元数据的场景让位）。\n"
        if meta_blocks else ""
    )
    return f"""

【现成 3D 环境（GLB）清单（优先级最高，覆盖布景世界与首镜摆布景条款）】
下列场景在系统中**已有现成 3D 房间环境**（GLB 模型：墙/地板/门窗/固定家具已内置，Y-up、米制、原点在地板中心）：{listed_names}。
{env_lines}{meta_section}

对**这些场景**，上方 three.js 空间代码条款第 1 条中「用 makeStage 摆出地面范围、墙、门、窗、柱……」的要求**不适用**，且「场景权威 3D 布景世界」小节（如同时给出）对这些场景**同样不适用**——GLB 环境优先，禁止再叠写体块世界布景；对**未列出**的场景，两条条款均维持原样。

已列出场景的硬性规则（违反会导致 GLB 房间内双重渲染体块房、站位穿墙、机位在墙外）：
1. **空间序列首镜**（剧本第一镜、场景切换后的第一镜、或上一镜没有代码时）以 `startScene('场景名')` 开头，紧接着写 `loadEnv('<该场景清单里的URL>')`，然后 `makeActor` 给出**全部在场角色的站位**、手持道具 `makeProp`（带 `hold`）、`setCamera`。**`loadEnv` 之后禁止写任何 `makeStage`、`addGround`、固定 `makeProp`（`fixture_` id）布景行**——房间以 GLB 环境为准。
2. **与上一镜同场景连续的后续镜**（含本段第一镜）不是序列首镜：**不写 `startScene`、不写 `loadEnv`**，只写增量（人物运动 `moveActor`、新角色入场 `makeActor`、道具 `moveProp`/新道具 `makeProp`）+ `setCamera`，与上方代码条款第 2 条一致——环境由系统在序列首镜加载后自动保留。
3. 角色站位与机位必须落在该 GLB 环境的**真实房间范围内**（GLB 原点=地板中心、地面 y=0；房间大小与门窗位置以场景参考图和常识为准），站位与机位不得穿进墙体或落到房间外；角色入场动线经过环境的真实门位。
4. 场景照片降级为材质/氛围/家具样式参考，房间轴线、门位与房间尺寸以 GLB 环境为准（优先级：GLB 环境 > 布景世界 > 照片）。
5. `setAnchor` 由系统管理，**禁止 LLM 写**。
{extra_rule}"""


def _build_incremental_spatial_prompt(
    segment_context: Dict[str, Any],
) -> str:
    previous_state = json.dumps(
        segment_context.get("previous_state") or {},
        ensure_ascii=False,
    )
    allowed_ids = json.dumps(
        segment_context.get("spatial_catalog_prompt") or {},
        ensure_ascii=False,
        indent=2,
    )
    planned_changes = json.dumps(
        segment_context.get("planned_state_changes") or [],
        ensure_ascii=False,
        indent=2,
    )
    previous_camera = json.dumps(
        segment_context.get("previous_camera_summary") or {},
        ensure_ascii=False,
        indent=2,
    )
    # 「上一镜 three_scene_code」与「场景权威 3D 布景世界」只在 three.js 代码条款
    # （parse_script_to_shots 的 three_code_block）里注入一次——本块声明的是二维
    # 空间意图（point/container/slot），用不到 three.js 米制代码。此前两处各注入
    # 一份，同一条提示词里世界代码与上一镜代码各出现两遍（2026-11-24 故事板 18
    # 排查实测：每段多出约 7000 字符，且两处的 startScene 口径互相矛盾）。
    return f"""

**【效果模式 v3 · 增量空间意图】**
后端已保存完整物理状态。你负责镜头艺术创作，并只声明剧情中真实发生的空间变化；不要逐镜抄写未变化实体的位置。

每个镜头必须输出 `spatial_intent.state_changes` 数组；没有移动时输出空数组。支持 enter、move、exit、pickup、put_down、transfer。实体和目标只能引用下方允许 ID；anchors 为空时省略 anchor_id，禁止自造 anchor_id。

**二维固定点（优先使用）**：`points` 是完整剧本规划阶段生成的稳定物理点。发生入场或移动时，如果目标存在于 points，`to` 只需输出 `point_id`，不要重复生成或修改 `position_2d`。同一 `point_id` 在所有 segment 中代表同一物理位置；不得因构图变化交换驾驶座/副驾驶座、沙发左右位或柜台内外侧。`entity_points` 是上一段实体当前所在点。没有合适 point 时才使用允许的 container+slot/anchor；普通姿态调整不属于移动。

**道具持有（极易错，必须遵守）**：
- `pickup`：持有人写在 `to.holder_character_id`（推荐）；也可写 change 顶层 `holder_character_id`。不要只把 container/slot 写进 to 却漏 holder。
- `put_down`：`from.holder_character_id` 必须是当前真实持有人；`to` 为放下后的物理落点（container+slot 或 anchor）。
- `transfer`：`from.holder_character_id` 为交出方，`to.holder_character_id` 为接收方（接收方也可写顶层 holder）。
- 角色**提着/拿着道具入场**：`enter` 道具时可在 `to` 或顶层写 `holder_character_id`（持有人须已在场或同一镜更早 enter）；后端会记为手持，不必再单独 pickup。
- 手持中的道具随持有人移动；不要对已手持道具再写无 holder 的自由 move 到台面——应使用 `put_down`。

`characters_present 和 props_present 是唯一可见性真源`：它们只表示当前画面能看见什么，不代表角色/道具离开物理世界。不要新增其他重复的可见性列表。画面描述里写到角色手里拿着、抱着或身上带着的道具，必须同时列入 `props_present`——漏列会被物化器按镜头外处理，发布道具清单与成图审查都会丢件。

正例：上一镜林晓在沙发左侧、陈总在右侧；当前是林晓特写，陈总未出镜且没有离开。characters_present 只写林晓，spatial_intent.state_changes=[]。后端会把陈总保留为 offscreen_continuity；禁止为了不出镜而声明 exit。

【上一段或本独立段的规范入点状态（紧凑只读）】
```json
{previous_state}
```
【当前 segment 空间作用域、允许 ID 与二维固定点】
```json
{allowed_ids}
```
【规划期剧情变化（参考，不得由后端代执行）】
```json
{planned_changes}
```
【上一镜摄影机摘要（仅艺术参考）】
```json
{previous_camera}
```"""


# 空间提示词改造（D1/D3）：拆分 LLM 的唯一空间意图字段。契约靠条款约束
# （不靠词表）：空间事实（机位/人物空间/背景/接触/门窗开闭）一律写进
# spatial_prompt；叙事字段只写动作、姿态、表情、手中物件、光影质感与
# 景别氛围。非 3D 模式同样输出（D1：原样进生图 prompt，无 3D 可冲突）。
SPATIAL_PROMPT_REQUIREMENTS = """

**【空间提示词（每镜必须输出 spatial_prompt 字段·硬性要求）】**
`spatial_prompt` 是本镜的**空间意图声明**，是后续 3D 空间生成与构图派生的唯一空间依据。每镜必须输出非空 `spatial_prompt` 字符串（中文陈述句，事实间用分号分隔），写清下列空间事实——有哪些写哪些，画面外/不存在的事实不要编：
1. **机位**：相机站在场景里的什么位置（用大件/门窗作参照物，如「站在楼梯上」「在门厅大门一侧」）、朝哪个方向拍（如「朝大门方向」「对着餐桌」）、拍多远（景别）与机位高度（平视/俯视/仰视）。
2. **人物空间**：每个在场角色在哪里（用大件作参照，如「站在楼梯口」「坐在床边」）、面朝哪个方向；多角色时写清**谁在谁的前/后/左/右**（世界方位，如「B 在 A 的左后方」「两人隔着餐桌相对」）。
3. **背景**：本镜相机方向的画面背景是什么（最远的大件/墙体/门窗，如「背景是通向大门的门厅」）。
4. **接触与家具**：角色触碰/倚靠/坐/站在哪件家具或道具上；关键道具摆在哪里（如「糖在灯座里」「魔杖握在右手」）。
5. **门窗开闭**：剧情时刻门/窗是开着还是关着（如「入户门关着」「窗半开」）；没有明确状态可不写。
6. **单场景硬约束**：spatial_prompt 只写**本镜 `location_id` 绑定场景内**的空间事实——机位、人物、背景大件、家具、门窗必须全部属于同一个场景。系统按单场景建模 3D 空间（一个场景一套布景世界），把另一场景的人或物写进来，3D 会把他们压进当前场景的布景里（如客厅的人连人带沙发姿势被压进门厅），并沿整段空间序列延续。剧本同一节拍横跨两个场景时，按场景拆成多个镜头，各自绑定各自的场景，本镜只写本场景那一半；另一场景角色的反应留给绑定那个场景的镜头，禁止用「背景是隔壁客厅/远处是xx间」这类跨场景背景句把别场景大件拖进本镜。

**叙事字段与 spatial_prompt 的分工（靠契约，不靠词表）**：
- `opening_frame_description` / `scene_detail` / `description` / `action` 只写动作、姿态、表情、手中物件、光影质感、景别氛围与镜头过程；**凡「在哪里 / 朝哪里 / 谁在谁前后左右 / 背景是什么 / 碰哪件家具 / 门窗开闭」的空间事实一律只写进 spatial_prompt**，禁止写进叙事字段；同理，叙事字段也**不得出现其他场景**的人物、家具或房间名——画面里只有本镜场景的内容；
- spatial_prompt 可以写世界方位（门在楼梯上方、桌在窗边、B 在 A 左后方），**不要写画面方位**（「画面左侧」「画框右边」「前景」「纵深处」）——画面落点由机位派生，写了必与机位投影冲突；
- spatial_prompt 不写构图术语（三分法、景深、透视线条），不写心理活动与剧情解释；
- 角色名写中文名即可，不需要【【】】包裹（画面点名仍由叙事字段的【【角色名】】承担）。

正例：`"spatial_prompt": "机位站在楼梯上方，朝大门方向俯视拍全景；女主站在楼梯第一级，背对镜头面朝大门；男主在大门内侧门厅，面朝楼梯方向；背景是通向大门的门厅与大门；大门关着"`——对应的叙事字段只写「女主攥紧扶手，男主抬头望来」这类动作与神态，不再写谁站在哪里。
"""


# JSON 示例的空间提示词改造（SPATIAL_PROMPT_ENABLED 时应用；开关关闭时
# 示例逐字节不变）。锚点失效时只告警不阻断（同 _apply_three_code_desc_
# style_example 的防御口径）——示例模板改动后须同步核对本函数锚点。
_EXAMPLE_SPATIAL_LAYOUT_START = '          "spatial_layout": {'
_EXAMPLE_AUDIO_NOTES_TAIL = '          "audio_notes": "音频备注"'
_EXAMPLE_AUDIO_NOTES_LAST = '          "audio_notes": "音频备注"\n        }\n      ]'

# 精简版 spatial_layout 示例（缩进与主仓 JSON_FORMAT_EXAMPLE 的 s001 对齐）：
# 保留 schema_version / space_unit_refs / camera_anchor.screen_axis_mapping
# （非 3D 宫格二维左右核对用）/ location_path / containers[].slots 的 art
# 字段；删除 camera_pose、camera_anchor 自由文本与 relative_to_character
# （orbit_degrees）、slots 位置类字段、loose_positions、continuity 位置
# 字段——空间由 spatial_prompt 声明、由物化器/3D 任务派生。
_EXAMPLE_SPATIAL_LAYOUT_V2 = '''          "spatial_prompt": "机位在车外左侧车窗外约2.5米处，穿过左侧车窗向车内驾驶台方向平视拍摄；【【奶酪_Cheese】】坐在驾驶室左侧座位，面朝右侧方向盘；背景是车内驾驶台与前挡风玻璃；左手搭在车窗框上",
          "spatial_layout": {
            "schema_version": 2,
            "space_unit_refs": ["space_prop_001_cabin"],
            "camera_anchor": {
              "screen_axis_mapping": {
                "container_left": "screen_left",
                "container_right": "screen_right",
                "container_front": "screen_depth_front",
                "container_rear": "screen_depth_back"
              }
            },
            "location_path": [
              {
                "location_id": "loc_001",
                "location_db_id": 123,
                "name": "真实场景名称",
                "role": "current_scene"
              }
            ],
            "containers": [
              {
                "container_type": "prop",
                "prop_id": "prop_001",
                "props_db_id": 456,
                "name": "真实道具名称",
                "area": "容器内区域，如驾驶室",
                "position_in_location": "该容器在当前场景中的位置",
                "slots": [
                  {
                    "space_unit_id": "space_prop_001_cabin",
                    "anchor_id": "front_passenger_seat",
                    "slot_id": "front_left_seat",
                    "slot": "驾驶室左侧座位",
                    "occupant_type": "character",
                    "character_id": "char_001",
                    "character_db_id": 789,
                    "name": "角色名",
                    "pose": "当前镜头姿态或动作",
                    "visibility": "visible/partial/offscreen/occluded",
                    "framing_role": "primary_subject/secondary_continuity/background/offscreen_continuity"
                  }
                ]
              }
            ]
          },
'''

# s002 示例（无 spatial_layout 块）在数组收尾前补一行 spatial_prompt。
_EXAMPLE_S002_SPATIAL_PROMPT = (
    '          "spatial_prompt": "机位在驾驶室正前方仪表台上，朝车后座方向平视近景；'
    '【【奶酪_Cheese】】在驾驶室左侧座位，面朝镜头方向；背景是车窗外掠过的公路护栏",\n'
)


def apply_spatial_prompt_example(example: str) -> str:
    """把 JSON 输出示例切换到空间提示词口径（新增 spatial_prompt、精简 spatial_layout）。

    对主仓 JSON_FORMAT_EXAMPLE 做三处锚点改造：
    1. s001 的 spatial_layout 整块替换为精简版（前置 spatial_prompt 字段）；
    2. s002（无 spatial_layout）在 audio_notes 前补一行 spatial_prompt；
    锚点未命中只告警并跳过该处（示例模板漂移不阻断拆分）。
    """
    start = example.find(_EXAMPLE_SPATIAL_LAYOUT_START)
    if start >= 0:
        end = example.find(_EXAMPLE_AUDIO_NOTES_TAIL, start)
        if end > start:
            example = (
                example[:start]
                + _EXAMPLE_SPATIAL_LAYOUT_V2
                + example[end:]
            )
        else:
            logger.warning(
                "JSON 输出示例锚点未命中（spatial_layout 尾锚），精简版未替换: %r",
                _EXAMPLE_AUDIO_NOTES_TAIL[:48],
            )
    else:
        logger.warning(
            "JSON 输出示例锚点未命中（spatial_layout 头锚），精简版未替换: %r",
            _EXAMPLE_SPATIAL_LAYOUT_START[:48],
        )
    if _EXAMPLE_AUDIO_NOTES_LAST in example:
        example = example.replace(
            _EXAMPLE_AUDIO_NOTES_LAST,
            _EXAMPLE_S002_SPATIAL_PROMPT + _EXAMPLE_AUDIO_NOTES_LAST,
            1,
        )
    else:
        logger.warning(
            "JSON 输出示例锚点未命中（s002 收尾），spatial_prompt 未注入: %r",
            _EXAMPLE_AUDIO_NOTES_LAST[:48],
        )
    return example


# JSON 示例 opening_frame_description 字段说明的 3D 口径替换（2026-11-28
# 故事板19分镜1 病根）：基础示例要求描述「场景布局、物品摆放…构图信息如
# 三分法」，与 3D 条款第 12 条（布局构图由机位代码承载）冲突且无消解——
# 拆分 LLM 两条都照做，凭想象写布局，与自身 setCamera 投影相反。空间提示词
# 改造后两种模式的描述都不写布局（空间一律进 spatial_prompt），应用改为
# 无条件（SPATIAL_PROMPT_ENABLED 门控；关闭时维持旧口径逐字节不变）。
# 锚点失效时只告警不阻断（与 apply_spatial_prompt_example 同款防御）。
_DESC_EXAMPLE_ANCHOR = (
    "镜头起始画面的详细描述（用于AI生成首帧图像,必须详细到能让AI准确还原画面,包括："
    "画面中所有在场角色（用【【角色名】】格式）的位置、姿态、表情或动作"
    "（固有外貌如发型/体型/标志服装不要写，交给角色库）；场景布局、物品摆放、"
    "光线方向和强度；构图信息如三分法、景深、视角等。"
)
_DESC_EXAMPLE_3D = (
    "镜头起始画面的详细描述（用于AI生成首帧图像,必须详细到能让AI准确还原画面,包括："
    "画面中所有在场角色（用【【角色名】】格式）的位置、姿态、表情或动作"
    "（固有外貌如发型/体型/标志服装不要写，交给角色库）；镜头看得到的环境大件、"
    "光线方向和强度（空间事实（谁在哪里/背景是什么/门窗开闭）一律写进 "
    "spatial_prompt 字段，本字段不写布局与构图词）；"
    "景别与氛围。"
)


def _apply_three_code_desc_style_example(example: str) -> str:
    """把 JSON 示例的 opening_frame_description 字段说明换成纯叙事口径。"""
    if _DESC_EXAMPLE_ANCHOR not in example:
        logger.warning(
            "JSON 输出示例锚点未命中，画面描述字段说明未切换 3D 口径: %r",
            _DESC_EXAMPLE_ANCHOR[:48],
        )
        return example
    return example.replace(_DESC_EXAMPLE_ANCHOR, _DESC_EXAMPLE_3D, 1)


# ---- JSON 示例的 three_scene_code 字段注入（拆分侧，异步 3D 管线关闭时）----
# 2026-12-11 随拆分侧 3D 契约一起移除，2026-12-22 恢复：拆分仍要求 LLM 每镜直出
# 代码时，「必须严格按照」的输出示例里没有该字段，模型就会整段/整镜省略。
_THREE_CODE_EXAMPLE_FIRST_SHOT = (
    "startScene('泡泡蒸汽车驾驶室');\\n"
    "makeActor('奶酪_Cheese', -0.55, 0.25, {facing: 90, pose: 0.55});\\n"
    "setCamera(1.6, 1.2, 0.9, -0.55, 0.9, 0.25, 45);"
)
_THREE_CODE_EXAMPLE_NEXT_SHOT = (
    "moveActor('奶酪_Cheese', 0.2, 0.8, {facing: 180});\\n"
    "setCamera(0.3, 1.5, -0.8, 0.2, 1.0, 0.8, 45);"
)
# (锚点, 示例代码)：锚点取示例镜头结尾的 audio_notes 行（s001 后跟下一镜、s002 后跟数组结束）
_THREE_CODE_EXAMPLE_SLOTS = (
    (
        '\n          "audio_notes": "音频备注"\n        },\n        {',
        _THREE_CODE_EXAMPLE_FIRST_SHOT,
    ),
    (
        '\n          "audio_notes": "音频备注"\n        }\n      ]',
        _THREE_CODE_EXAMPLE_NEXT_SHOT,
    ),
)


def _inject_three_code_example(example: str) -> str:
    """给 JSON 输出示例的每个示例镜头补一行 three_scene_code（首镜 startScene、后续镜增量，都以 setCamera 收尾）。"""
    for anchor, code in _THREE_CODE_EXAMPLE_SLOTS:
        if anchor not in example:
            # 示例模板改动后锚点失效：只告警不阻断，条款正文仍在
            logger.warning(
                "JSON 输出示例锚点未命中，three_scene_code 示例字段未注入: %r", anchor[:48],
            )
            continue
        field = '\n          "three_scene_code": "' + code + '",'
        example = example.replace(anchor, field + anchor, 1)
    return example
