/**
 * three_scene_code 实体站位改写（纯函数，供对话调整站位/机位与测试使用）。
 *
 * 语义：moves 是对话 LLM 提取的绝对坐标补丁（services/storyboard_scene_adjust_chat
 * 输出），应用进本镜 three_scene_code——
 * - actor：本镜代码已有该角色的 makeActor/moveActor → 就地改写 x/z（保留
 *   options 其余字段，facing 给出时 upsert）；链上角色而本镜无其调用 →
 *   增量 moveActor 插在最后一个 setCamera 前（与后端守卫同形态，后镜
 *   继承、预览重放生效）；
 * - prop：按注册键（options.id || 第一个参数）匹配本镜 makeProp/moveProp
 *   改写 x/z（y 给出时 upsert），注册键来自服务端写入的 move.id（canonical）
 *   或复合显示名「label (id)」括号；无 id 按裸显示名匹配首参；写回保留原
 *   首参只改坐标；本镜无该道具调用 → 增量 moveProp(canonicalKey) 插在
 *   setCamera 前（道具在世界里/链上已定义时语义正确）；裸显示名对应多个
 *   不同注册 id 时不猜不造占位球（原样跳过）。
 * three.js 代码是空间唯一真源（见 docs/storyboard/spatial_3d_preview_design.md）。
 */

/** 与后端 _fmt 同口径：保留两位、去尾零。 */
export function fmtCoord(value) {
  const rounded = Math.round(Number(value) * 100) / 100;
  return String(rounded);
}

const ACTOR_CALL_RE = /(?<![A-Za-z0-9_$])(makeActor|moveActor)\s*\(/g;
const PROP_CALL_RE = /(?<![A-Za-z0-9_$])(makeProp|moveProp)\s*\(/g;
const SET_CAMERA_RE = /(?<![A-Za-z0-9_$])setCamera\s*\(/g;

function matchingParen(text, openIndex) {
  let depth = 1;
  let i = openIndex + 1;
  while (i < text.length && depth) {
    if (text[i] === '(') depth += 1;
    else if (text[i] === ')') depth -= 1;
    i += 1;
  }
  return depth === 0 ? i - 1 : -1;
}

/** 解析调用体第一个字符串参数（实体名/道具 id）。 */
function firstStringArg(body) {
  const m = /^\s*(['"])([^'"]*)\1\s*,/.exec(body);
  return m ? m[2] : '';
}

/** 顶层逗号切分（忽略括号/花括号嵌套内的逗号）。 */
function splitTopLevelArgs(text) {
  const parts = [];
  let depth = 0;
  let cur = '';
  for (const ch of text) {
    if (ch === '(' || ch === '{' || ch === '[') depth += 1;
    else if (ch === ')' || ch === '}' || ch === ']') depth -= 1;
    if (ch === ',' && depth === 0) {
      parts.push(cur.trim());
      cur = '';
    } else {
      cur += ch;
    }
  }
  if (cur.trim()) parts.push(cur.trim());
  return parts;
}

/** 解析调用体 options 里的 id 字段（makeProp/moveProp 的注册键覆盖项）。 */
function optionsIdArg(body) {
  const parts = splitTopLevelArgs(body);
  for (let i = 3; i < parts.length; i += 1) {
    const m = /\bid\s*:\s*(['"])([^'"]*)\1/.exec(parts[i]);
    if (m) return m[2];
  }
  return '';
}

/**
 * 道具 move 的目标键解析：
 * - 优先结构化 move.id（服务端按清单实体注册键写入的 canonical id）；
 * - 其次复合显示名「label (id)」括号里的 id（_collectEntities 的展示形态，
 *   兼容旧服务端/LLM 直接回显复合名）；
 * - 都没有则按裸显示名。
 * 返回 { label, id }：label 为裸显示名，id 为 canonical 注册键（可空）。
 */
function propMoveTarget(move) {
  const raw = String(move.name || '').trim();
  const moveId = String(move.id || '').trim();
  const m = /^(.+\S)\s+\(([^()]+)\)$/.exec(raw);
  const label = m ? m[1].trim() : raw;
  const parenId = m ? m[2].trim() : '';
  return { label, id: moveId || parenId };
}

/** 调用的注册键：options.id 优先，缺省首参（与沙箱 propKey 同口径）。 */
function propCallKey(body) {
  return optionsIdArg(body) || firstStringArg(body);
}

/** 在 options 文本（'{...}' 或空串）里 upsert 数字字段。 */
function upsertOption(options, key, value) {
  const rendered = `${key}: ${fmtCoord(value)}`;
  if (!options || !options.trim().startsWith('{')) {
    return `{${rendered}}`;
  }
  // 同时匹配数字（facing/pose/y 标准形态）与旧代码里的字符串值（pose:'蹲'）
  const re = new RegExp(`(\\b${key}\\s*:\\s*)(?:[-+]?[0-9.]+|'[^']*'|"[^"]*")`);
  if (re.test(options)) {
    return options.replace(re, `$1${fmtCoord(value)}`);
  }
  const inner = options.trim().replace(/\}$/, '').trim();
  return `${inner}${inner.endsWith('{') ? '' : ', '}${rendered}}`;
}

function rewriteCallAt(code, callMatch, closeIdx, parts) {
  return code.slice(0, callMatch.index)
    + `${callMatch[1]}(${parts.join(', ')})`
    + code.slice(closeIdx + 1);
}

/**
 * 把一条 move 应用进代码；返回新代码（无匹配且无法插入时原样返回）。
 * move: {name, kind: 'actor'|'prop', x, z, facing?, pose?, y?, id?}
 * 道具匹配：以 options.id || 首参 得到调用的注册键，与 move 的 canonical
 * id（move.id 或复合名括号里的 id）比对；无 id 时按裸显示名匹配首参。
 * 写回保留原首参只改坐标；本镜无调用时插 moveProp(canonicalKey)。
 * 裸显示名对应多个不同注册 id 时不猜（原样返回）——改写任一个都可能动错
 * 道具，插增量 moveProp 又会隐式创建占位球。
 */
export function applyEntityMove(code, move) {
  const src = String(code || '');
  const name = String(move.name || '').trim();
  const x = fmtCoord(move.x);
  const z = fmtCoord(move.z);
  if (!name || !Number.isFinite(Number(move.x)) || !Number.isFinite(Number(move.z))) {
    return src;
  }
  const re = move.kind === 'prop' ? PROP_CALL_RE : ACTOR_CALL_RE;
  re.lastIndex = 0;
  const propTarget = move.kind === 'prop' ? propMoveTarget(move) : null;
  const calls = [];
  for (let m = re.exec(src); m; m = re.exec(src)) {
    const openIndex = m.index + m[0].length - 1;
    const closeIdx = matchingParen(src, openIndex);
    if (closeIdx < 0) continue;
    const body = src.slice(openIndex + 1, closeIdx);
    calls.push({ m, openIndex, closeIdx, body });
  }
  let last = null;
  if (move.kind === 'prop') {
    let candidates;
    if (propTarget.id) {
      // canonical id 匹配注册键（options.id || 首参）
      candidates = calls.filter((c) => propCallKey(c.body) === propTarget.id);
    } else {
      // 无 id 按裸显示名匹配首参（旧行为）
      candidates = calls.filter((c) => firstStringArg(c.body) === propTarget.label);
      const distinctKeys = new Set(candidates.map((c) => propCallKey(c.body)));
      if (distinctKeys.size > 1) return src;   // 一名多 id：不猜也不造占位球
    }
    last = candidates[candidates.length - 1] || null;
  } else {
    for (const c of calls) {
      if (firstStringArg(c.body) === name) last = c;
    }
  }
  if (last) {
    const parts = splitTopLevelArgs(last.body);
    if (parts.length < 2) return src;
    // 首参保留原样（显示名/id 均可——匹配已按注册键完成），只改坐标
    parts[1] = x;
    parts[2] = z;
    let options = parts.length >= 4 ? parts.slice(3).join(', ') : '';
    if (move.kind === 'actor') {
      if (move.facing !== undefined && move.facing !== null) {
        options = upsertOption(options, 'facing', move.facing);
      }
      if (move.pose !== undefined && move.pose !== null) {
        options = upsertOption(options, 'pose', move.pose);
      }
    } else if (move.y !== undefined && move.y !== null) {
      options = upsertOption(options, 'y', move.y);
    }
    const rebuilt = [parts[0], x, z];
    if (options.trim()) rebuilt.push(options);
    return rewriteCallAt(src, last.m, last.closeIdx, rebuilt);
  }
  // 本镜无该实体调用：增量插在最后一个 setCamera 前
  const cameraMatch = (() => {
    let lastCam = null;
    SET_CAMERA_RE.lastIndex = 0;
    for (let m = SET_CAMERA_RE.exec(src); m; m = SET_CAMERA_RE.exec(src)) {
      lastCam = m;
    }
    return lastCam;
  })();
  const api = move.kind === 'prop' ? 'moveProp' : 'moveActor';
  // 道具插 canonical 注册键（链上已登记的 id），无 id 退回显示名
  const insertName = move.kind === 'prop' && propTarget.id ? propTarget.id : name;
  const options = [];
  if (move.kind === 'actor' && move.facing !== undefined && move.facing !== null) {
    options.push(`facing: ${fmtCoord(move.facing)}`);
  }
  if (move.kind === 'actor' && move.pose !== undefined && move.pose !== null) {
    options.push(`pose: ${fmtCoord(move.pose)}`);
  }
  if (move.kind === 'prop' && move.y !== undefined && move.y !== null) {
    options.push(`y: ${fmtCoord(move.y)}`);
  }
  const stmt = `${api}('${insertName}', ${x}, ${z}${options.length ? `, {${options.join(', ')}}` : ''});`;
  if (!cameraMatch) {
    const nl = src.endsWith('\n') || !src ? '' : '\n';
    return `${src}${nl}${stmt}\n`;
  }
  const lineStart = src.lastIndexOf('\n', cameraMatch.index - 1) + 1;
  const indent = /^\s*$/.test(src.slice(lineStart, cameraMatch.index))
    ? src.slice(lineStart, cameraMatch.index) : '';
  return src.slice(0, lineStart) + `${indent}${stmt}\n` + src.slice(lineStart);
}

/** 批量应用 moves；返回 {code, applied: number}。 */
export function applyEntityMovesToCode(code, moves) {
  let next = String(code || '');
  let applied = 0;
  for (const move of moves || []) {
    if (!move || !move.name) continue;
    const updated = applyEntityMove(next, move);
    if (updated !== next) {
      next = updated;
      applied += 1;
    }
  }
  return { code: next, applied };
}
