"""拆分链路的「描述-3D 一致性对齐」——LLM 语义判断，无词表。

拆分 LLM 同次输出的画面描述（opening_frame_description / scene_detail）与
three_scene_code 机位投影可能不一致（真机案例：①哈利波特分镜1 描述
「画面左下前景」vs 投影「画面右侧」，生图 2/2 服从描述方位词；②第2集
分镜6 赵志高在 3D 大厅挡在镜头前方，描述只写苏雨晴/李卫国，成图无赵）。
第一版方案用硬编码方位短语词表做检测改写，被用户否决：自然语言方位表述
无法枚举完备（角/方/半边/靠X 等形态漏网），且本仓库已有旧词表教训。

**方向反转（用户拍板 2026-11-15：3D 空间是唯一标准）**：不一致时改
**描述**对齐到 3D，而不是过滤 3D 迁就描述——排除声明式过滤会让预览与
成图不一致、用户调 3D 无反馈。本模块把对齐判断与改写交给 LLM：每段一次
调用，输入 = 各镜描述 + 服务端从机位代码**确定性**算出的投影事实（复用
three_composition 构图指令，与生图注入同源同口径），由模型做语义级的
对齐改写。投影事实是确定性几何，语义解释交给模型——没有短语枚举。

生成侧配套规则：THREE_SCENE_CODE_REQUIREMENTS 第 11 条要求新拆分的描述
不写画面方位词（方位由机位代码承载）。本模块是该规则的执行保障，同时
兜住存量数据与偶发违反。调用失败 fail-open（保留原描述，不阻断拆分）。
"""
import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence

from config.constant import ScriptSplitConstants
from llm.llm_client_factory import get_llm_client
from services.storyboard_reference_prompt_service import normalize_character_mention_tokens

from services.storyboard_spatial.three_code import (
    compose_chain,
    normalize_entity_name,
    normalize_three_scene_code,
)
from .three_collision import replay_actor_facings
from .three_composition import (
    build_composition_directive,
    desc_stage_conflicts,
    directive_offscreen_names,
    mentioned_frame_conflicts,
    replay_actor_chain,
    replay_prop_chain,
    stage_block_visibility,
    stage_visibility_fact_lines,
    tan_h_from,
)
from services.storyboard_spatial.three_framing import parse_three_code

logger = logging.getLogger(__name__)

# 预筛：横向方位的中文表述必含「左」或「右」二字素之一（左/右/偏左/右侧/
# 左下角/右半边……全部含其中之一），两个字都没有就不可能存在方位矛盾，
# 直接跳过 LLM 调用。这是字素级完备检测——语言中不存在第五个横向方位
# 字——不是业务短语词表枚举。
_SIDE_GLYPHS = ("左", "右")

_RECONCILE_SYSTEM_PROMPT = """你是分镜画面描述的对齐员。**3D 空间是唯一标准**：分镜系统从每镜的 three_scene_code 机位代码**确定性**算出两类事实——「3D投影事实」（画面中每个角色/道具的左右方位、距机位远近、是否出画，画面内角色还带相对镜头的水平朝向档位：正位/前侧 3/4 位/侧位/后侧 3/4 位/背位）与「布景可见性事实」（每件布景大件在本镜机位与画幅下：入画的画面位置、仅在边缘露出一角、或不在画面内及原因）。画面描述必须与两类事实一致，否则生图模型跟着描述走，成图与 3D 空间不一致。

任务：逐镜把画面描述对齐到事实：
1. **补齐在场的缺席角色**：投影里「在画面内」、但描述完全没提的角色——用弱化方式补写一句（「背景中站着X」「画面边缘的X」），位置与投影一致，不抢已有主体的戏、不新增动作台词。生图模型面对「指令说他在画面里、描述没他」会不画，导致成图与 3D 不一致（真机案例：3D 里赵志高挡在镜头前方，成图却没有赵）。
2. **删除/改写「投影说不在画面内」却被描述写进画面的角色**：投影标注「位于相机后方、不在画面内」的角色，描述却写他在画面中——删掉该处表述或改写为画面外的交代。
3. **方位对齐**：描述写人或物在画面中的左右位置、且与投影相反——改写该处方位表述与投影一致。不要动：角色身体部位（左手/右手）、视线或脸的朝向（转向画框右侧）。**物体自身的左右按画面左右处理**：「沙发左座」「沙发左侧」「床的右边」这类以物体自身为参照的左右，生图模型会当成画面左右来画——投影给出的画面左右与它相反时必须改写（改成与投影一致的画面方位，或改成不含左右的参照如「靠壁炉一侧」）；不要因为「沙发左座挨着沙发左扶手」就判为无矛盾（真机 2026-12-10 故事板144分镜3：投影「夏朋捷太太位于画面中偏右、沙发左扶手位于画面右侧」，描述「坐沙发左座」，校对判为一致无需改，成图与机位相反）。**正反面矛盾不改描述**：投影标某角色「背位（背对镜头）」而描述写他的脸/表情/眼神（或相反）时，描述保持原样——正反面由 3D 空间代码（facing 与机位环位）决定，系统另有环节修正 3D（回看/终检诊断）；把描述改写成背影会固化摆错的机位、毁掉叙事（真机 2026-11-28 板24 分镜3：声明「正前方拍面部特写」的镜被机位代码摆成背位，该修的是 3D 不是描述）。
4. **环境布局对齐（对照「布景可见性事实」）**：
   - 事实标注某布景「不在画面内（机位身后/视野外）」而描述把它写成画面中的景物（居中、横贯、沿纵深、远端墙上等）——删去该处景物表述；它若承载角色动作（手搭在门上、坐在长凳上），保留动作并改成以角色身体为参照的画外交代（「他身旁的长凳」「他身后的门洞」）。
   - 事实标注「仅在画面某侧露出一角/一条」——改写成与事实一致的边缘表述（如「画面右缘露出储物柜的一角」），不得写成完整阵列、贯穿前景或置于画面中央。
   - 与事实矛盾的构图词（画面实际只有一面墙和一个人时，「纵深透视线条」「三分线交叉处」）一并删去；与事实不矛盾的可保留。
   - 不要新增事实里没有的布景。
5. **主体替换（优先于一切保守规则）**：描述的构图中心人物在投影里标注「不在画面内 / 相机后方」时，把描述主体替换为投影中「在画面内」的角色（构图指令里距机位最近且居中的那个），动作与表情描写迁移到新主体或删去，不要硬保留一个镜头拍不到的人当主体（真机案例：投影唯一在画面内的是赵志高，描述却以李卫国为中心，成图主体错置）。这一条优先于「最小改动」。
6. **不新增**动作、表情、情节、道具；主体无需替换时不改变叙事顺序与主体焦点；改动最小。拿不准就不改。
7. **保留角色标记**：角色名必须继续写成 `【【角色名】】`（正好两层方括号）。不要改成单层 `【角色名】`，也不要写成三层及以上。新补上的在场角色同样用 `【【角色名】】`。

只输出 JSON（不要 markdown 围栏、不要解释）：
{"fixed": {"<shot_number>": {"opening_frame_description": "<改写后完整文本>", "scene_detail": "<改写后完整文本>"}}, "unchanged": ["<shot_number>"]}
未列入 fixed 的镜头保持原样；列入 fixed 的镜头两个字段必须完整返回（未改动的字段原文返回）。"""


def _has_side_glyph(text: str) -> bool:
    return "左" in text or "右" in text


def _reconcile_mention_names(item: Dict[str, Any]) -> List[str]:
    """校对改写要保住的角色全名：投影在场角色 + 原文已有的【【名】】。

    不把任意单层括号（如【扫帚】）收成角色标记。
    """
    names: List[str] = []
    for name in item.get("in_frame_names") or []:
        cleaned = str(name or "").strip().strip("【】").strip()
        if cleaned and cleaned not in names:
            names.append(cleaned)
    for raw in re.findall(r"【【([^】]+)】】", str(item.get("desc") or "")):
        cleaned = str(raw or "").strip().strip("【】").strip()
        if cleaned and cleaned not in names:
            names.append(cleaned)
    return names


def _strip_json_fence(content: str) -> str:
    cleaned = (content or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    if cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    return cleaned.strip()


def _collect_desc_shots(
    parsed: Dict[str, Any],
    seed_chain_code: Optional[str],
    aspect: Optional[float] = None,
    seed_chain_codes: Optional[Sequence[str]] = None,
    stage_blocks_by_location: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """按镜序收集需要 LLM 对齐的镜，链重放算投影。

    预筛（字素/名字级/投影级检测，非词表枚举）：
    - 描述含「左/右」二字素之一 → 可能有方位矛盾；
    - 3D 在场角色的名字未出现在描述里 → 可能有缺席角色（补齐）；
    - 描述以【【】】提及的角色被投影判完全出画 → 描述-3D 矛盾
      （检测器 mentioned_frame_conflicts，纯函数）。真机 2026-11-18 第1集
      分镜1：机位竖屏只框住一人、描述三人中景且无方位词，旧两条预筛整镜
      跳过，「画他」与「不要画」同时进生图提示词，成图与 3D 不一致。
    - 描述点名的布景大件按真实视锥（fov×画幅）不在画面内/只露一角 →
      描述-布景矛盾（检测器 desc_stage_conflicts，纯函数）。真机 2026-11-28
      故事板19分镜1：竖屏 26° 视场下描述写「房间中央横着长凳」「沿墙排开
      储物柜」，长凳/储物柜全在画外，前三条预筛全不触发，成图跟着描述画。
    四者任一命中即送 LLM 对齐。投影事实带每人的水平朝向档位（P0-A，
    actor_facings=replay_actor_facings），但**正反面矛盾不在此校对也不预筛
    送检**（2026-11-28 调查 temp/_invest_facing/：拆分 LLM 声明「正前方」
    落地背位约五成，3D 本身摆反时该修 3D——回看实测行带朝向档位 + 终检
    desc_facing_back_conflict 诊断；系统提示词规则 3 明文「正反面矛盾不改
    描述」，把描述改写成背影会固化摆错的机位）。投影读落库 three_scene_code 的 setCamera，
    与生图 scene_context 同口径，不经取景守卫重摆。aspect：画幅宽高比
    （'9:16' → 0.5625），与本镜机位 fov 一起算水平视半角（tan_h_from），
    供构图指令的横向出画判定；未传时只做相机后方判定。链状态跨镜保持
    （startScene 清空语义与前端沙箱一致）；段首镜继承上游时用
    previous_three_scene_code 播种。无机位的镜跳过校对但仍推进链状态。
    seed_chain_codes（列表）：合成重放的链头输入（location_3d_space_design.md
    §8.2）——读侧消费落库分解后数据时传 [world_code, *段内链]；拆分段内
    播种仍传单个 seed_chain_code（分解前完整链），两者兼容。
    stage_blocks_by_location：{归一化场景名: makeStage 体块}（引擎
    _stage_blocks_by_location_name 的产物）；缺失或本镜场景无世界时该镜
    不出布景事实（fail-open）。
    """
    items: List[Dict[str, Any]] = []
    seed_codes = [c for c in (seed_chain_codes or []) if str(c or "").strip()]
    if not seed_codes and seed_chain_code:
        seed_codes = [seed_chain_code]
    # 归一化链头（world ⊕ 段链 与 旧 seed 单链 同一入口；startScene reset
    # 语义由链重放端统一处理）
    chain: List[str] = compose_chain(None, seed_codes)
    location_names = {
        str(location.get("id")): normalize_entity_name(str(location.get("name") or ""))
        for location in (parsed.get("locations") or [])
        if isinstance(location, dict) and location.get("id")
    }
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            code = str(shot.get("three_scene_code") or "")
            if not code.strip():
                continue
            desc = "\n".join(
                str(shot.get(key) or "")
                for key in ("opening_frame_description", "scene_detail")
            ).strip()
            desc_norm = normalize_entity_name(desc)
            actors_now = replay_actor_chain(chain + [code]) if code.strip() else {}
            missing_actor = any(
                normalize_entity_name(name) not in desc_norm
                for name in (actors_now or {})
            )
            frame_conflicts: List[str] = []
            directive = None
            stage_facts: List[str] = []
            stage_conflicts: List[Dict[str, Any]] = []
            if desc:
                try:
                    codes = [c for c in chain if normalize_three_scene_code(c)]
                    codes.append(code)
                    # 投影口径与生图 scene_context 一致：读落库 setCamera。
                    # 取景守卫只在拆分落库前改写机位；这里再跑会和生图指令、
                    # 3D 截图分裂成两个机位。
                    camera = parse_three_code(code)["camera"]
                    tan_h = tan_h_from(camera.get("fov"), aspect) if camera else None
                    if camera:
                        directive = build_composition_directive(
                            camera, actors_now, replay_prop_chain(codes), tan_h=tan_h,
                            actor_facings=replay_actor_facings(codes),
                        )
                        frame_conflicts = mentioned_frame_conflicts(desc, directive)
                    # 布景可见性（与投影同一机位/画幅口径）：场景世界体块命中
                    # 才算，缺世界/缺画幅 fail-open（stage_block_visibility 空表）。
                    loc_name = location_names.get(str(shot.get("location_id") or ""))
                    blocks = (stage_blocks_by_location or {}).get(loc_name or "")
                    if camera and blocks:
                        vis_list = stage_block_visibility(camera, blocks, aspect)
                        stage_facts = stage_visibility_fact_lines(vis_list)
                        stage_conflicts = desc_stage_conflicts(desc, vis_list)
                except Exception:
                    logger.exception(
                        "desc_side_reconciler: directive build failed for shot %s",
                        shot.get("shot_number"),
                    )
            need_check = bool(desc) and (
                _has_side_glyph(desc) or missing_actor or bool(frame_conflicts)
                or bool(stage_conflicts)
            )
            if need_check and directive:
                # 确定性主体警告：描述提及的角色全部出画时，LLM 面对「删主体」
                # 与「最小改动」的张力会保守保留原文主体（真机 2026-11-16
                # scene 514 反复复现：投影唯一画内是赵志高，LLM 仍以李卫国为
                # 中心改写）。显式警告把主体替换从「推断」变成「指令」。
                offscreen_names = directive_offscreen_names(directive)
                in_frame_names = [
                    name for name in (actors_now or {})
                    if normalize_entity_name(name) not in {normalize_entity_name(n) for n in offscreen_names}
                ]
                mentioned = re.findall(r"【【(.+?)】】", desc)
                subject_warning = None
                if mentioned and in_frame_names:
                    in_norm = {normalize_entity_name(n) for n in in_frame_names}
                    # 主体 = 描述首个提及的角色（叙事顺序决定主体的强构图习惯，
                    # 单因子实验 E0/E2 已实证）；主体出画即警告——次要提及
                    # （画面内角色被顺带提到）不触发。
                    subject = mentioned[0]
                    if normalize_entity_name(subject) not in in_norm:
                        subject_warning = (
                            f"描述主体「{subject}」不在画面内（投影标注出画）；"
                            f"画面内只有：{'、'.join(in_frame_names)}。"
                            f"必须把描述主体替换为画面内角色（{'、'.join(in_frame_names)}），"
                            f"原主体的人物描写删除或迁移，出画角色不要写成出现在画面里。"
                        )
                items.append({
                    "shot_number": str(
                        shot.get("shot_number") or shot.get("shot_id") or ""
                    ),
                    "desc": desc,
                    "directive": directive,
                    "shot": shot,
                    "subject_warning": subject_warning,
                    "in_frame_names": in_frame_names,
                    "stage_facts": stage_facts,
                    "stage_conflicts": stage_conflicts,
                })
            chain.append(code)
    return items


async def reconcile_desc_sides(
    parsed: Dict[str, Any],
    *,
    seed_chain_code: Optional[str] = None,
    aspect: Optional[float] = None,
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    temperature: float = 0.2,
    enable_thinking: bool = False,
    thinking_effort: str = "medium",
    seed_chain_codes: Optional[Sequence[str]] = None,
    stage_blocks_by_location: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    total_budget_seconds: Optional[float] = None,
) -> int:
    """段级描述方位校对：LLM 判断描述 vs 投影矛盾并就地改写 shot 字段。

    aspect：画幅宽高比（'9:16' → 0.5625），与本镜机位 fov 一起算水平视
    半角，供投影的横向出画判定；未传时投影只做相机后方判定。
    seed_chain_code：拆分段内播种（分解前完整链，script_split_engine）；
    seed_chain_codes：合成重放链头列表（world_code + 段链，读侧消费
    落库分解后数据时用，见 location_3d_space_design.md §8.2）。
    stage_blocks_by_location：{归一化场景名: makeStage 体块}——提供时逐镜
    生成「布景可见性事实」（真实视锥投影）并按「描述点名画外布景」扩预筛
    （2026-11-28 故事板19分镜1 病根：布景层矛盾不触发旧预筛）。
    total_budget_seconds：两次应用层尝试共享的总预算（秒），None 时用
    ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS；engine 会按
    单步剩余 deadline 收窄后传入。
    返回改写镜头数；无候选镜 / 预筛跳过 / LLM 失败 / 解析失败 / 预算耗尽时
    返回 0（fail-open，parsed 保持原样——拆分链路不因校对失败中断）。
    """
    items = _collect_desc_shots(
        parsed, seed_chain_code, aspect=aspect, seed_chain_codes=seed_chain_codes,
        stage_blocks_by_location=stage_blocks_by_location,
    )
    if not items:
        return 0

    if not model:
        # 与 parse_script_to_shots 同口径：空 model 按前缀路由会错配，先补默认。
        model = "deepseek-v4-flash"

    payload = []
    for it in items:
        entry = {
            "shot_number": it["shot_number"],
            "3D投影事实": it["directive"],
            "画面描述": it["desc"],
        }
        if it.get("stage_facts"):
            entry["布景可见性事实"] = it["stage_facts"]
        if it.get("subject_warning"):
            entry["主体警告"] = it["subject_warning"]
        payload.append(entry)
    messages = [
        {"role": "system", "content": _RECONCILE_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    llm_client = get_llm_client(model, vendor_id=vendor_id)
    data = None
    last_exc: Optional[Exception] = None
    # 空响应/坏 JSON 重试一次：deepseek 偶发返回空串（真机 2026-11-16 task 42
    # 第 1 段 2 镜因 JSONDecodeError fail-open，出画角色保留在描述里直接导致
    # 生图把「画面外」角色画进画面）。重试覆盖瞬时抖动，仍失败才 fail-open。
    #
    # 两次应用层尝试共享同一个总 deadline（2026-12-04 单步统一预算）：
    # 每次尝试把剩余预算作为传输层 request_timeout 下发，并显式
    # request_max_retries=0 禁掉 OpenAI SDK 的隐式重试——注意
    # asyncio.wait_for 并不能强杀 to_thread 里的同步 HTTP 线程（Python 限制），
    # 真正的时间边界只能靠传输 timeout + 禁隐式重试保证；否则隐式重试叠加
    # 单次 timeout 会把校对拖过 worker 单步看门狗，恢复后重复付费。
    budget = total_budget_seconds
    if budget is None:
        budget = ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
    loop = asyncio.get_running_loop()
    # 预算 <= 0 时首次 remaining 检查即 break（fail-open），不会再发起调用
    deadline = loop.time() + float(budget)
    for attempt in range(2):
        remaining = deadline - loop.time()
        if remaining <= 0:
            logger.warning("desc_side_reconciler: 校对总预算耗尽，保留原描述")
            break
        try:
            response = await asyncio.to_thread(
                llm_client.call_api,
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=ScriptSplitConstants.DESC_RECONCILE_MAX_OUTPUT_TOKENS,
                auth_token=auth_token,
                vendor_id=vendor_id,
                model_id=model_id,
                enable_thinking=enable_thinking,
                thinking_effort=thinking_effort,
                request_timeout=remaining,
                request_max_retries=0,
            )
            content = response.choices[0].message.content if response.choices else ""
            data = json.loads(_strip_json_fence(content))
            break
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "desc_side_reconciler: LLM 调用或解析失败（第 %d 次）",
                attempt + 1,
                exc_info=True,
            )
    if data is None:
        # fail-open：LLM 失败/响应不可解析时保留原描述，拆分不因校对中断
        logger.warning("desc_side_reconciler: 重试后仍失败，保留原描述: %s", last_exc)
        return 0
    fixed = data.get("fixed") if isinstance(data, dict) else None
    if not isinstance(fixed, dict):
        return 0

    applied = 0
    for it in items:
        patch = fixed.get(it["shot_number"])
        if not isinstance(patch, dict):
            continue
        # 方位校对模型常把【【角色】】收成单层【角色】。先按已知全名收回两层，
        # 后面的主体/在场校验和落库都看收回后的文本。
        mention_names = _reconcile_mention_names(it)
        for field in ("opening_frame_description", "scene_detail"):
            new_text = patch.get(field)
            if isinstance(new_text, str) and new_text:
                patch[field] = normalize_character_mention_tokens(new_text, mention_names)
        shot = it["shot"]
        # 程序化后校验（防倒退）：LLM 改写后描述主体（首个【【名】】）仍标注
        # 出画 → 拒绝采纳该镜改写（保留原描述）。主体替换是 LLM 的服从度
        # 短板（真机 514 在警告+规则双重显式指令下仍不执行，temperature=0
        # 亦然），宁可 fail-open 也不让改写把「已对齐」的描述改坏。
        new_opening = patch.get("opening_frame_description")
        if it.get("subject_warning") and isinstance(new_opening, str) and new_opening.strip():
            new_subject = re.findall(r"【【(.+?)】】", new_opening)
            offscreen_names = directive_offscreen_names(it["directive"])
            if new_subject and new_subject[0] in offscreen_names:
                logger.warning(
                    "desc_side_reconciler: 镜 %s 改写后主体 %s 仍在画面外，拒绝采纳",
                    it["shot_number"], new_subject[0],
                )
                continue
        # 后校验第二向：改写后 desc 丢失了投影「画面内」的角色 → 拒绝采纳
        # （职责 1 要求画面内角色至少弱化提及；LLM 有时过度删减——真机
        # 2026-11-16 scene 522：李在画面内中偏左 4.5m，改写把「画面中偏左的
        # 后方李卫国蹲着」整句删掉，成图丢李）。
        new_all = " ".join(
            str(patch.get(f) or "")
            for f in ("opening_frame_description", "scene_detail")
        )
        new_norm = normalize_entity_name(new_all)
        if new_norm:
            in_frame_lost = [
                name for name in (it.get("in_frame_names") or [])
                if normalize_entity_name(name) not in new_norm
            ]
            if in_frame_lost:
                logger.warning(
                    "desc_side_reconciler: 镜 %s 改写后丢失画面内角色 %s，拒绝采纳",
                    it["shot_number"], in_frame_lost,
                )
                continue
        changed = False
        for field in ("opening_frame_description", "scene_detail"):
            new_text = patch.get(field)
            if isinstance(new_text, str) and new_text.strip() and new_text != shot.get(field):
                shot[field] = new_text
                changed = True
        if changed:
            applied += 1

    if applied:
        logger.info(
            "desc_side_reconciler: 模型 %s 改写 %d/%d 镜描述方位",
            model, applied, len(items),
        )
    return applied


# ============ 叙事净化（storyboard_spatial_prompt_plan.md P5） ============
#
# 3D 镜职责翻转：拆分不再产出 three_scene_code（异步 3D 任务生成），本模块
# 原职责「把描述对齐到 3D 投影」在拆分段内失去投影事实（引擎挂点已按
# SPATIAL_3D_ASYNC_ENABLED 跳过）。3D 镜的新职责是**叙事净化**：3D 生成前
# 把叙事字段里的空间句改写成非空间表述——空间事实只允许活在 spatial_prompt
# （生图空间层 100% 来自派生，叙事空间句是污染源）。语义判断（哪些句子是
# 空间句、怎么改写不失叙事），不做词表枚举；预筛 _has_side_glyph /
# _DESC_FACE_GLYPH_RE 不再作为 3D 镜的入口条件。非 3D 镜不跑（无派生空间
# 层可冲突，且描述里的机位语义本就要写清）。调用方：异步 3D 任务 worker
# （services/spatial_3d_task_service.py，写回成功后逐镜净化，fail-open）。

_PURIFY_SYSTEM_PROMPT = """你是分镜画面描述的净化员。分镜的空间事实（机位在哪/朝哪、人物站位与相对方位、
背景是什么、门窗开闭）已由「空间提示词」字段单独承载，并由 3D 空间派生；画面描述
（opening_frame_description / scene_detail）只应写动作、姿态、表情、手中物件、光影
质感与景别氛围。

任务：逐镜检查画面描述，**把其中的空间句改写成非空间表述**：
1. 判定靠语义，不靠词表：一句话的核心信息是「谁在哪里/朝哪里/背景是什么/碰哪件
家具/门窗开着还是关着」即为空间句——改写它。
2. 改写方式：删除空间信息、只保留动作与状态（「他站在楼梯口攥紧扶手」→「他攥紧
扶手」）；或改成不含空间指向的参照（「门开着」→ 删除或改为动作「他望向门口」）。
3. 空间句承载的剧情信息（角色在场、望向某处）尽量以动作/视线保留，不得整句删到
角色从描述中消失。
4. 非空间句一律原文保留；不改写动作、表情、台词、光影与景别；不新增任何内容；
改动最小。角色名标记 `【【角色名】】` 必须原样保留（两层方括号）。

只输出 JSON（不要 markdown 围栏、不要解释）：
{"fixed": {"opening_frame_description": "<改写后完整文本或原文>", "scene_detail": "<改写后完整文本或原文>"}}
"""


def _strip_json_fence(content: str) -> str:
    text = str(content or "").strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline >= 0:
            text = text[first_newline + 1:]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


async def purify_shot_narrative(
    *,
    opening_frame_description: str,
    scene_detail: str,
    spatial_prompt: str,
    character_desc: str = "",
    model: str = "",
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    enable_thinking: bool = False,
    thinking_effort: str = "medium",
    timeout_seconds: float = 120.0,
) -> Dict[str, Optional[str]]:
    """单镜叙事净化（异步 3D 任务写回后调用；fail-open）。

    返回 {"opening_frame_description": 改写文本或 None, "scene_detail": 同}；
    None = 该字段无需/未能改写，调用方保持原样。LLM 失败或输出不可解析时
    返回空表（叙事保留原文——生图空间层已由派生隔离兜底）。
    """
    payload = {
        "opening_frame_description": str(opening_frame_description or ""),
        "scene_detail": str(scene_detail or ""),
        "spatial_prompt": str(spatial_prompt or ""),
        "character_desc": str(character_desc or ""),
    }
    if not payload["opening_frame_description"] and not payload["scene_detail"]:
        return {}
    client = get_llm_client(model, vendor_id=vendor_id)
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(
                client.call_api,
                model=model,
                messages=[
                    {"role": "system", "content": _PURIFY_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                temperature=0.1,
                max_tokens=ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS,
                auth_token=auth_token,
                vendor_id=vendor_id,
                model_id=model_id,
                enable_thinking=enable_thinking,
                thinking_effort=thinking_effort,
                request_timeout=timeout_seconds,
                request_max_retries=0,
            ),
            timeout=timeout_seconds + 15,
        )
    except Exception as exc:
        logger.warning("purify_shot_narrative: LLM 调用失败（fail-open 保留原文）: %s", exc)
        return {}
    try:
        data = json.loads(_strip_json_fence(
            response.choices[0].message.content if response.choices else ""
        ))
        fixed = data.get("fixed") if isinstance(data, dict) else None
        if not isinstance(fixed, dict):
            raise ValueError("fixed 不是对象")
    except Exception as exc:
        logger.warning("purify_shot_narrative: 输出不可解析（fail-open 保留原文）: %s", exc)
        return {}

    result: Dict[str, Optional[str]] = {}
    for field, original in (
        ("opening_frame_description", payload["opening_frame_description"]),
        ("scene_detail", payload["scene_detail"]),
    ):
        new_text = fixed.get(field)
        if isinstance(new_text, str) and new_text.strip() and new_text != original:
            # 防倒退：净化不得删掉原有【【角色】】点名（角色从描述消失会让
            # 生图丢人）——点名集合必须保持。
            if set(re.findall(r"【【([^】]+)】】", original)) - set(
                re.findall(r"【【([^】]+)】】", new_text)
            ):
                logger.warning(
                    "purify_shot_narrative: 净化后丢失角色点名 %s，拒绝采纳",
                    field,
                )
                continue
            result[field] = new_text
    return result


__all__ = [
    "purify_shot_narrative",
    "reconcile_desc_sides",
]
