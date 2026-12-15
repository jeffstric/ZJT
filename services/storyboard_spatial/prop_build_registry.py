"""道具外形注册表。

每件道具用唯一 id 锁定第一次写出的 build。后续分镜只拿到「id + 显示名」，
不重复发送 three.js 网格源码。id 相同才是同一件；名字相近但不能共用 id。
没有 id 的旧代码仍用显示名作为键。
"""

from typing import Dict, List, Optional, Tuple

import re

from services.storyboard_spatial.three_code import is_sequence_start_code, normalize_three_scene_code

_PROP_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$])(makeProp|moveProp)\s*\(")
_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


class PropCall:
    def __init__(
        self, start, end, kind, name, name_literal, x_src, z_src, y_src,
        build_expr, prop_id, hold_actor="", hand="", aim="",
    ):
        self.start = start
        self.end = end
        self.kind = kind
        self.name = name
        self.name_literal = name_literal
        self.x_src = x_src
        self.z_src = z_src
        self.y_src = y_src
        self.build_expr = build_expr
        self.prop_id = prop_id
        self.hold_actor = hold_actor or ""
        self.hand = hand or ""
        self.aim = aim or ""


class PropBuildRegistry:
    """id → 第一次 build。没有 id 的旧道具用显示名当键。build 为 None 表示锁定成缺省圆球。"""

    def __init__(self):
        self._builds: Dict[str, Optional[str]] = {}
        self._names: Dict[str, str] = {}
        self._order: List[str] = []

    def names(self) -> List[str]:
        return list(self._order)

    def entries(self) -> List[Tuple[str, str]]:
        return [(key, self._names[key]) for key in self._order]

    def to_context_list(self) -> List[list]:
        return [[key, self._names[key], self._builds[key]] for key in self._order]

    @classmethod
    def from_context_list(cls, items) -> "PropBuildRegistry":
        registry = cls()
        for item in items or []:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            prop_id = str(item[0] or "").strip()
            name = str(item[1] or "").strip()
            if not prop_id or prop_id in registry._builds:
                continue
            build = item[2] if len(item) > 2 else None
            registry._builds[prop_id] = str(build) if build else None
            registry._names[prop_id] = name or prop_id
            registry._order.append(prop_id)
        return registry

    def remember_code(self, code: str) -> None:
        """只登记代码里已经写出的道具，不发明源码中没有的 p3d id。"""
        normalized = normalize_three_scene_code(code)
        for call in _iter_prop_calls(normalized):
            if call.kind != "make":
                continue
            if call.prop_id:
                if call.prop_id not in self._builds:
                    self._store(call.prop_id, call)
                continue
            if call.name in self._builds:
                continue
            if any(self._names.get(key) == call.name for key in self._order):
                continue
            self._store(call.name, call)

    def rewrite(self, code: str) -> str:
        """已锁定的道具：普通镜改成按 id 的 moveProp；换场镜填回原来的 build。

        没写 id 的新道具分配 p3d_N。同一段代码里两件同名道具各得一个 id。
        只在「本段代码之前已锁定、且显示名唯一」时，才用显示名对上旧道具。
        """
        normalized = normalize_three_scene_code(code)
        starts = is_sequence_start_code(normalized)
        calls = _iter_prop_calls(normalized)
        prior = set(self._order)
        claimed = set()
        reserved = {call.prop_id for call in calls if call.prop_id}
        parts: List[str] = []
        cursor = 0
        for call in calls:
            parts.append(normalized[cursor:call.start])
            parts.append(self._rewrite_call(
                call, normalized[call.start:call.end], starts, prior, claimed, reserved,
            ))
            cursor = call.end
        parts.append(normalized[cursor:])
        return "".join(parts)

    def _rewrite_call(self, call: PropCall, original: str, starts: bool, prior, claimed, reserved) -> str:
        known = self._known_key(call, prior, claimed)
        if call.kind == "make" and known and not call.prop_id:
            claimed.add(known)
        if call.kind == "move":
            if known and (call.prop_id or call.name) != known:
                return _render_move(call, known)
            return original
        if known:
            if starts:
                return _render_locked_make(call, known, self._builds[known])
            return _render_move(call, known)
        prop_id = call.prop_id or self._alloc_id(reserved)
        self._store(prop_id, call)
        if call.prop_id:
            return original
        return _render_new_make(call, prop_id)

    def _store(self, prop_id: str, call: PropCall) -> None:
        if prop_id in self._builds:
            return
        self._builds[prop_id] = call.build_expr
        self._names[prop_id] = call.name
        self._order.append(prop_id)

    def _known_key(self, call: PropCall, prior=None, claimed=None) -> Optional[str]:
        if call.prop_id and call.prop_id in self._builds:
            return call.prop_id
        if call.prop_id:
            return None
        if call.kind == "move":
            matched = [
                key for key in self._order
                if key == call.name or self._names.get(key) == call.name
            ]
            if len(matched) == 1:
                return matched[0]
            return None
        pool = self._order if prior is None else prior
        taken = claimed or set()
        matched = [
            key for key in pool
            if key not in taken and self._names.get(key) == call.name
        ]
        if len(matched) == 1:
            return matched[0]
        return None

    def _alloc_id(self, reserved=()) -> str:
        number = 1
        while f"p3d_{number}" in self._builds or f"p3d_{number}" in reserved:
            number += 1
        return f"p3d_{number}"


def format_locked_prop_prompt(entries) -> str:
    """只列出 id 和显示名，不附带 build 源码。"""
    lines = []
    for item in entries or []:
        if isinstance(item, str):
            name = item.strip()
            if name:
                lines.append(f"- {name}")
            continue
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        prop_id = str(item[0] or "").strip()
        name = str(item[1] or "").strip()
        if not prop_id:
            continue
        if prop_id == name or not name:
            lines.append(f"- {prop_id}")
        else:
            lines.append(f"- {prop_id} {name}")
    if not lines:
        return ""
    return f"""
【已锁定道具】
下面每行是「唯一 id + 显示名」。后一个分镜只能用这个 id 对应道具，不要按外形或相近名字猜测。
两件长得像的道具 id 不同，不能并成一件，也不能共用 id。网格再复杂也挂在这个 id 上，不要重写 three.js。
同一空间里移动已有道具，写 moveProp('prop_001', x, z)。引号里必须是下面某一行的 id，不要写成中文名，也不要照抄 prop_001（除非列表里真有它）。
换场 startScene 之后如果要重新摆这件道具，写 makeProp('显示名', x, z, {{id: 'prop_001', y}})，id 换成列表里的那个，不要自己写 build。
没有单独 id 的旧道具，moveProp 仍用列表里的那个显示名。
新道具的 id 必须使用 props 数组里的道具 id（如 prop_003）。两件新道具用两个 id。
{chr(10).join(lines)}
"""


def _iter_prop_calls(code: str) -> List[PropCall]:
    calls: List[PropCall] = []
    source = code or ""
    index = 0
    length = len(source)
    while index < length:
        if source.startswith("//", index):
            newline = source.find("\n", index)
            index = length if newline < 0 else newline + 1
            continue
        if source.startswith("/*", index):
            end = source.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        if source[index] in ("'", '"'):
            string = _read_string(source, index)
            if string is None:
                break
            index = string[2]
            continue
        match = _PROP_CALL_RE.match(source, index)
        if match is None or match.start() != index:
            index += 1
            continue
        open_index = match.end() - 1
        close_index = _matching_paren(source, open_index)
        if close_index is None:
            index = match.end()
            continue
        parsed = _parse_prop_args(source[open_index + 1:close_index])
        if parsed is not None:
            name, name_literal, x_src, z_src, y_src, build_expr, prop_id, hold_actor, hand, aim = parsed
            kind = "move" if match.group(1) == "moveProp" else "make"
            calls.append(PropCall(
                match.start(), close_index + 1, kind, name, name_literal,
                x_src, z_src, y_src, build_expr, prop_id, hold_actor, hand, aim,
            ))
        index = close_index + 1
    return calls


def list_prop_calls(code: str) -> List[PropCall]:
    """解析代码里的 makeProp/moveProp 调用（公开入口）。

    P2-F 发布链道具回收扫描（script_split_engine._reinstate_prop_builds_
    from_checkpoints）用：需要拿到每个调用的 kind/key/位置来定位「moveProp
    引用但无 makeProp 定义」的道具并在行前注入定义。
    """
    return _iter_prop_calls(normalize_three_scene_code(code or ""))


def _parse_prop_args(args: str):
    index = _skip_ws(args, 0)
    string = _read_string(args, index)
    if string is None:
        return None
    name, name_literal, index = string
    name = name.strip()
    if not name:
        return None
    index = _skip_comma(args, index)
    number = _read_number(args, index)
    if number is None:
        return None
    x_src, index = number
    index = _skip_comma(args, index)
    number = _read_number(args, index)
    if number is None:
        return None
    z_src, index = number
    index = _skip_ws(args, index)
    y_src = None
    build_expr = None
    prop_id = None
    hold_actor = ""
    hand = ""
    aim = ""
    if index < len(args) and args[index] == ",":
        index = _skip_ws(args, index + 1)
        if index < len(args) and args[index] == "{":
            obj = _read_balanced(args, index, "{", "}")
            if obj is None:
                return None
            obj_src, _index = obj
            y_src = _object_number(obj_src, "y")
            build_expr = _object_build(obj_src)
            prop_id = _object_string(obj_src, "id")
            hold_actor = _object_string(obj_src, "hold") or ""
            hand = _object_string(obj_src, "hand") or ""
            aim = _object_string(obj_src, "aim") or ""
    return name, name_literal, x_src, z_src, y_src, build_expr, prop_id, hold_actor, hand, aim


def _js_string(value: str) -> str:
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )
    return "'" + escaped + "'"


def _hold_fields(call: PropCall) -> List[str]:
    fields = []
    if call.hold_actor:
        fields.append(f"hold: {_js_string(call.hold_actor)}")
    if call.hand:
        fields.append(f"hand: {_js_string(call.hand)}")
    if call.aim:
        fields.append(f"aim: {_js_string(call.aim)}")
    return fields


def _render_move(call: PropCall, prop_id: str) -> str:
    literal = _js_string(prop_id)
    fields = []
    if call.y_src:
        fields.append(f"y: {call.y_src}")
    fields.extend(_hold_fields(call))
    if fields:
        return f"moveProp({literal}, {call.x_src}, {call.z_src}, {{{', '.join(fields)}}})"
    return f"moveProp({literal}, {call.x_src}, {call.z_src})"


def _render_locked_make(call: PropCall, prop_id: str, build_expr: Optional[str]) -> str:
    parts = []
    if prop_id != call.name:
        parts.append(f"id: {_js_string(prop_id)}")
    if build_expr:
        parts.append(f"build: {build_expr}")
    if call.y_src:
        parts.append(f"y: {call.y_src}")
    parts.extend(_hold_fields(call))
    if parts:
        return f"makeProp({call.name_literal}, {call.x_src}, {call.z_src}, {{{', '.join(parts)}}})"
    return f"makeProp({call.name_literal}, {call.x_src}, {call.z_src})"


def _render_new_make(call: PropCall, prop_id: str) -> str:
    parts = [f"id: {_js_string(prop_id)}"]
    if call.build_expr:
        parts.append(f"build: {call.build_expr}")
    if call.y_src:
        parts.append(f"y: {call.y_src}")
    parts.extend(_hold_fields(call))
    return f"makeProp({call.name_literal}, {call.x_src}, {call.z_src}, {{{', '.join(parts)}}})"


def _object_number(obj_src: str, key: str) -> Optional[str]:
    inner = obj_src[1:-1]
    index = 0
    while index < len(inner):
        index = _skip_ws_and_comments(inner, index)
        if index >= len(inner):
            break
        if inner[index] in "{[(":
            closer = {"{": "}", "[": "]", "(": ")"}[inner[index]]
            balanced = _read_balanced(inner, index, inner[index], closer)
            if balanced is None:
                return None
            _src, index = balanced
            continue
        if inner[index] in ("'", '"'):
            string = _read_string(inner, index)
            if string is None:
                return None
            _value, _literal, index = string
            continue
        ident = _read_ident(inner, index)
        if ident and ident[0] == key:
            index = _skip_ws_and_comments(inner, ident[1])
            if index < len(inner) and inner[index] == ":":
                index = _skip_ws_and_comments(inner, index + 1)
                number = _read_number(inner, index)
                if number:
                    return number[0]
            return None
        if ident:
            index = ident[1]
            continue
        index += 1
    return None


def _object_string(obj_src: str, key: str) -> Optional[str]:
    inner = obj_src[1:-1]
    index = 0
    while index < len(inner):
        index = _skip_ws_and_comments(inner, index)
        if index >= len(inner):
            break
        if inner[index] in "{[(":
            closer = {"{": "}", "[": "]", "(": ")"}[inner[index]]
            balanced = _read_balanced(inner, index, inner[index], closer)
            if balanced is None:
                return None
            _src, index = balanced
            continue
        if inner[index] in ("'", '"'):
            string = _read_string(inner, index)
            if string is None:
                return None
            _value, _literal, index = string
            continue
        ident = _read_ident(inner, index)
        if ident and ident[0] == key:
            index = _skip_ws_and_comments(inner, ident[1])
            if index < len(inner) and inner[index] == ":":
                string = _read_string(inner, index + 1)
                if string and string[0].strip():
                    return string[0].strip()
            return None
        if ident:
            index = ident[1]
            continue
        index += 1
    return None


def _object_build(obj_src: str) -> Optional[str]:
    inner = obj_src[1:-1]
    index = 0
    while index < len(inner):
        index = _skip_ws_and_comments(inner, index)
        if index >= len(inner):
            break
        if inner[index] in "{[(":
            closer = {"{": "}", "[": "]", "(": ")"}[inner[index]]
            balanced = _read_balanced(inner, index, inner[index], closer)
            if balanced is None:
                return None
            _src, index = balanced
            continue
        if inner[index] in ("'", '"'):
            string = _read_string(inner, index)
            if string is None:
                return None
            _value, _literal, index = string
            continue
        ident = _read_ident(inner, index)
        if ident and ident[0] == "build":
            index = _skip_ws_and_comments(inner, ident[1])
            if index >= len(inner) or inner[index] != ":":
                return None
            index = _skip_ws_and_comments(inner, index + 1)
            return _read_function_expr(inner, index)
        if ident:
            index = ident[1]
            continue
        index += 1
    return None


def _read_function_expr(code: str, index: int) -> Optional[str]:
    index = _skip_ws_and_comments(code, index)
    if code.startswith("function", index) and _boundary(code, index + 8):
        cursor = _skip_ws_and_comments(code, index + 8)
        ident = _read_ident(code, cursor)
        if ident:
            cursor = ident[1]
        cursor = _skip_ws_and_comments(code, cursor)
        if cursor >= len(code) or code[cursor] != "(":
            return None
        paren = _read_balanced(code, cursor, "(", ")")
        if paren is None:
            return None
        _src, cursor = paren
        cursor = _skip_ws_and_comments(code, cursor)
        if cursor >= len(code) or code[cursor] != "{":
            return None
        body = _read_balanced(code, cursor, "{", "}")
        if body is None:
            return None
        return code[index:body[1]]
    return None


def _boundary(code: str, index: int) -> bool:
    return index >= len(code) or not (code[index].isalnum() or code[index] in "_$")


def _skip_comma(code: str, index: int) -> int:
    index = _skip_ws_and_comments(code, index)
    if index < len(code) and code[index] == ",":
        return _skip_ws_and_comments(code, index + 1)
    return index


def _skip_ws(code: str, index: int) -> int:
    while index < len(code) and code[index] in " \t\r\n":
        index += 1
    return index


def _skip_ws_and_comments(code: str, index: int) -> int:
    while index < len(code):
        index = _skip_ws(code, index)
        if code.startswith("//", index):
            newline = code.find("\n", index)
            index = len(code) if newline < 0 else newline + 1
            continue
        if code.startswith("/*", index):
            end = code.find("*/", index + 2)
            index = len(code) if end < 0 else end + 2
            continue
        break
    return index


def _read_ident(code: str, index: int) -> Optional[Tuple[str, int]]:
    if index >= len(code) or not (code[index].isalpha() or code[index] in "_$"):
        return None
    cursor = index + 1
    while cursor < len(code) and (code[cursor].isalnum() or code[cursor] in "_$"):
        cursor += 1
    return code[index:cursor], cursor


def _read_number(code: str, index: int) -> Optional[Tuple[str, int]]:
    index = _skip_ws_and_comments(code, index)
    match = _NUMBER_RE.match(code, index)
    if not match:
        return None
    return match.group(0), match.end()


def _read_string(code: str, index: int) -> Optional[Tuple[str, str, int]]:
    index = _skip_ws_and_comments(code, index)
    if index >= len(code) or code[index] not in ("'", '"'):
        return None
    quote = code[index]
    cursor = index + 1
    chars: List[str] = []
    while cursor < len(code):
        ch = code[cursor]
        if ch == "\\":
            if cursor + 1 >= len(code):
                return None
            chars.append(code[cursor + 1])
            cursor += 2
            continue
        if ch == quote:
            return "".join(chars), code[index:cursor + 1], cursor + 1
        chars.append(ch)
        cursor += 1
    return None


def _read_balanced(code: str, index: int, open_ch: str, close_ch: str) -> Optional[Tuple[str, int]]:
    if index >= len(code) or code[index] != open_ch:
        return None
    depth = 0
    cursor = index
    while cursor < len(code):
        if code.startswith("//", cursor):
            newline = code.find("\n", cursor)
            cursor = len(code) if newline < 0 else newline + 1
            continue
        if code.startswith("/*", cursor):
            end = code.find("*/", cursor + 2)
            cursor = len(code) if end < 0 else end + 2
            continue
        ch = code[cursor]
        if ch in ("'", '"'):
            string = _read_string(code, cursor)
            if string is None:
                return None
            _value, _literal, cursor = string
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return code[index:cursor + 1], cursor + 1
        cursor += 1
    return None


def _matching_paren(code: str, open_index: int) -> Optional[int]:
    balanced = _read_balanced(code, open_index, "(", ")")
    if balanced is None:
        return None
    return balanced[1] - 1
