# -*- coding: utf-8 -*-
"""3D 链人偶名 ↔ 角色卡全名对齐（确定性、纯字符串、无 LLM、无 IO）。

背景（2026-12-18 故事板 8 真机案）：角色卡与 character_desc 都是全名
（张兆辉/何秀莲/李健明/苏嘉怡/陈国威），但拆分/补建 LLM 把 makeActor 名字
写成对白里的称呼（辉哥/莲姐/明仔/阿怡/威叔）——预览人偶标签、对话调站位、
角色卡对账全部对不上号。

本模块做确定性名字对齐：代码里不在名单内的实体名，按两条规则映射到名单
全名——① 包含关系（代码名/名单名互为子串，长度 ≥2）；② 称谓剥核（剥掉
小/阿/老/大/哥/姐/叔/仔…称谓字素后，名单全名含该核且唯一）。映射要求
单射（一个称呼只许映射到一个全名），不唯一/不确定一律保留原名（fail-open），
绝不猜错名字。只改写 makeActor/moveActor/removeActor 的字符串名实参
与 makeProp 的 hold 引用，不动其它代码。

链上已建立的名字不改（established_names）：人偶身份是整条重放链共用的，
对账却只作用于当前这一镜——上游各镜已按称呼 makeActor 出来的人偶
（辉哥），本镜被改成 moveActor('张兆辉') 后，沙箱对不认识的名字会隐式新建，
同一个人变成两个人偶、原人偶停在旧位置。所以调用方把上游链代码里出现过
的人偶名传进来，代码名与之相同的保留称呼，只对账本镜新入场、链上没建立过的。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# makeActor/moveActor 字符串名实参（与 three_code._ACTOR_CALL_RE 同口径，
# 另含 removeActor：人偶移除也按名字引用）
_ACTOR_NAME_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor|removeActor)\s*\(\s*(['\"])([^'\"]+)\2",
)

# 手持道具的 hold 引用同样按角色名指人：人偶改名后持握链不能断
_HOLD_NAME_RE = re.compile(r"(hold:\s*)(['\"])([^'\"]+)\2")

# 称谓字素：昵称/称呼里常见的头尾字（小阿、老哥、威叔…）。只用于剥核，
# 不用于改写代码。
_HONORIFIC_CHARS = frozenset("小阿老大姐弟仔子头儿女妹弟伯公婆娘哥叔")

_MIN_NAME_LEN = 2


def _normalize(name: Any) -> str:
    """剥离分隔符/括号后的裸名字（与 three_code.normalize_entity_name 同口径）。"""
    text = str(name or "").strip().strip("【】")
    return re.sub(r"[·•\s\-_/、，,]+", "", text)


def extract_actor_names(code: Any) -> List[str]:
    """按出现顺序列出代码里的 makeActor/moveActor/removeActor 名字（去重）。"""
    text = str(code or "")
    names: List[str] = []
    for match in _ACTOR_NAME_RE.finditer(text):
        name = match.group(3)
        if name and name not in names:
            names.append(name)
    return names


def _honorific_core(name: str) -> str:
    """剥掉头尾称谓字素后的核（明仔→明、阿怡→怡）；剥空返回空串。"""
    text = name
    while len(text) > 1 and text[0] in _HONORIFIC_CHARS:
        text = text[1:]
    while len(text) > 1 and text[-1] in _HONORIFIC_CHARS:
        text = text[:-1]
    return text


def _candidates_for(old: str, roster: Sequence[str]) -> List[str]:
    """一个代码名可映射到的名单全名候选。

    规则优先级（真机 2026-12-18 故事板 8：名单同时有「何秀莲」与
    「莲姐的儿子」两张卡，称呼「莲姐」必须命中何秀莲而不是后者）：
    ②a 称谓剥核后「全名末字=核」（名后缀）唯一 → 取它；
    ① 包含关系（代码名/名单名互为子串）唯一 → 取它；
    ②b 剥核后「全名含核」唯一 → 取它。
    都不唯一一律返回多候选/空，由调用方 fail-open（不猜）。
    """
    norm_old = _normalize(old)
    if not norm_old:
        return []
    # 规则②：称谓剥核（辉哥→辉、莲姐→莲）
    core = _honorific_core(norm_old)
    if core:
        suffix = [
            canon for canon in roster
            if len(_normalize(canon)) >= _MIN_NAME_LEN and _normalize(canon).endswith(core)
        ]
        if len(suffix) == 1:
            return suffix
    # 规则①：包含关系（代码名多带了姓/名/称谓，或名单名多带了修饰）
    found: List[str] = []
    for canon in roster:
        norm_canon = _normalize(canon)
        if len(norm_canon) < _MIN_NAME_LEN:
            continue
        if norm_old in norm_canon or norm_canon in norm_old:
            found.append(canon)
    if len(found) == 1:
        return found
    if core:
        contain = [
            canon for canon in roster
            if len(_normalize(canon)) >= _MIN_NAME_LEN and core in _normalize(canon)
        ]
        if len(contain) == 1:
            return contain
    return found


def build_name_mapping(
    code_names: Iterable[str],
    roster: Iterable[str],
    established_names: Iterable[str] = (),
) -> Dict[str, str]:
    """代码名 → 名单全名 的单射映射；不确定/冲突的不映射（fail-open）。

    established_names：链上（上游各镜代码）已经建立的人偶名；代码名在其中
    的不改（见模块 docstring），避免镜级改写把链上的同一个人拆成两个。
    """
    canon_roster = [str(c).strip() for c in roster if str(c or "").strip()]
    established = {
        _normalize(name) for name in (established_names or ()) if str(name or "").strip()
    }
    mapping: Dict[str, str] = {}
    used: set = set()
    for old in code_names:
        old_text = str(old or "").strip()
        if not old_text:
            continue
        norm_old = _normalize(old_text)
        if any(norm_old == _normalize(c) for c in canon_roster):
            continue  # 已是名单名
        if norm_old in established:
            continue  # 链上已按这个名字建立人偶：改了会让同一个人拆成两个
        candidates = _candidates_for(old_text, canon_roster)
        if len(candidates) != 1:
            continue  # 不唯一：不猜
        canon = candidates[0]
        if canon in used:
            continue  # 单射：一个全名只许接收一个称呼
        used.add(canon)
        mapping[old_text] = canon
    return mapping


def reconcile_actor_names(
    code: Any,
    roster: Iterable[str],
    established_names: Iterable[str] = (),
) -> Tuple[str, Dict[str, str]]:
    """把代码里的人偶称呼改写成名单全名；返回 (新代码, {旧名: 新名})。

    只改写 makeActor/moveActor/removeActor 的字符串名实参；映射为空时
    原样返回（幂等）。名单为空/代码为空直接原样返回（fail-open）。
    established_names：链上已建立的人偶名，代码名在其中的不改（见模块 docstring）。
    """
    text = str(code or "")
    canon_roster = [str(c).strip() for c in roster if str(c or "").strip()]
    if not text or not canon_roster:
        return text, {}
    code_names = extract_actor_names(text)
    mapping = build_name_mapping(code_names, canon_roster, established_names)
    if not mapping:
        return text, {}
    new_code = text

    def _rewrite(match: "re.Match") -> str:
        old = match.group(3)
        canon = mapping.get(old) or mapping.get(_normalize(old))
        if canon is None:
            return match.group(0)
        return f"{match.group(1)}({match.group(2)}{canon}{match.group(2)}"

    def _rewrite_hold(match: "re.Match") -> str:
        old = match.group(3)
        canon = mapping.get(old) or mapping.get(_normalize(old))
        if canon is None:
            return match.group(0)
        return f"{match.group(1)}{match.group(2)}{canon}{match.group(2)}"

    new_code = _HOLD_NAME_RE.sub(_rewrite_hold, _ACTOR_NAME_RE.sub(_rewrite, text))
    if new_code != text:
        logger.info(
            "[actor-name-reconcile] 人偶名对齐角色卡全名：%s",
            "、".join(f"{old}→{canon}" for old, canon in mapping.items()),
        )
    return new_code, mapping