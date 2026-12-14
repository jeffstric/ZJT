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

// ============ location 布景世界：对话移动 / 删除 / 新增 ============
//
// 与上面的分镜实体移动不同：这里只改 location.three_scene_code 里的
// makeStage（体块）与 makeProp（物件）定义，不插入 moveProp/moveActor
// 叙事态调用，也不碰 setAnchor。后端返回的 operations 已经过 target 白名单
// 与数值校验；前端仍按当前代码重新定位调用，避免用户手改后误改其他对象。

const WORLD_CALL_RE = /(?<![A-Za-z0-9_$])(makeStage|makeProp)\s*\(/g;
const ANCHOR_CALL_RE = /(?<![A-Za-z0-9_$])setAnchor\s*\(/g;

function collectWorldCalls(src) {
  const calls = [];
  WORLD_CALL_RE.lastIndex = 0;
  for (let m = WORLD_CALL_RE.exec(src); m; m = WORLD_CALL_RE.exec(src)) {
    const openIndex = m.index + m[0].length - 1;
    const closeIdx = matchingParen(src, openIndex);
    if (closeIdx < 0) continue;
    const body = src.slice(openIndex + 1, closeIdx);
    const kind = m[1] === 'makeStage' ? 'stage' : 'prop';
    const parts = splitTopLevelArgs(body);
    const name = firstStringArg(body);
    const key = kind === 'prop' ? (optionsIdArg(body) || name) : name;
    calls.push({ match: m, index: m.index, openIndex, closeIdx, body, parts, kind, name, key });
  }
  return calls;
}

/** target 匹配：优先注册键（prop 的 options.id / 首参），其次显示名。
 *  跨 kind 同名且调用方未指定 kind 时不猜，返回 null。 */
function findWorldCall(calls, op) {
  const target = String(op.target || op.id || op.name || '').trim();
  if (!target) return null;
  const kind = op.kind === 'stage' || op.kind === 'prop' ? op.kind : '';
  const candidates = calls.filter((call) => !kind || call.kind === kind);
  let matched = candidates.filter((call) => call.key === target);
  if (!matched.length) matched = candidates.filter((call) => call.name === target);
  if (!matched.length) return null;
  const distinct = new Set(matched.map((call) => `${call.kind}:${call.key}`));
  if (!kind && distinct.size > 1) return null;
  // 同名重复定义时最后一次生效（与沙箱注册表覆盖口径一致）
  return matched[matched.length - 1];
}

function replaceWorldCall(src, call, parts) {
  return rewriteCallAt(src, call.match, call.closeIdx, parts);
}

/** 删除调用语句：独占一行时连同缩进、分号与行尾注释整行删除；同一行还有
 *  其他语句时只删调用片段。多行 build 函数由 matchingParen 保证整体删除。 */
function deleteWorldCall(src, call) {
  const lineStart = src.lastIndexOf('\n', call.index - 1) + 1;
  const before = src.slice(lineStart, call.index);
  let end = call.closeIdx + 1;
  if (src[end] === ';') end += 1;
  const lineEnd = src.indexOf('\n', end);
  const rest = src.slice(end, lineEnd === -1 ? src.length : lineEnd);
  if (before.trim() === '' && /^\s*(?:\/\/.*)?$/.test(rest)) {
    const start = lineStart;
    if (lineEnd === -1) return src.slice(0, start);
    return src.slice(0, start) + src.slice(lineEnd + 1);
  }
  return src.slice(0, call.index) + src.slice(end);
}

function optionsPartIndex(parts, minIndex) {
  for (let i = minIndex; i < parts.length; i += 1) {
    if (parts[i].trim().startsWith('{')) return i;
  }
  return -1;
}

function applyWorldMove(src, call, op) {
  const parts = call.parts.slice();
  const xIndex = call.kind === 'stage' ? 3 : 1;
  const zIndex = xIndex + 1;
  if (parts.length <= zIndex) return src;
  if (Number.isFinite(Number(op.x))) parts[xIndex] = fmtCoord(op.x);
  if (Number.isFinite(Number(op.z))) parts[zIndex] = fmtCoord(op.z);
  if (Number.isFinite(Number(op.y))) {
    const optIndex = optionsPartIndex(parts, zIndex + 1);
    if (optIndex >= 0) {
      parts[optIndex] = upsertOption(parts[optIndex], 'y', op.y);
    } else {
      parts.push(`{y: ${fmtCoord(op.y)}}`);
    }
  }
  return replaceWorldCall(src, call, parts);
}

// ---- 桌椅成组联动 ----
// 移动桌子时，紧邻的椅/凳按相同 dx/dz 一起平移，避免桌子单独滑进椅子里。
// 只按名称识别椅/凳，并要求移动前两者的 AABB 间隙足够小、底部高度相近；
// 行道树/护栏/小屋等即使离得近也不会被带走。
const TABLE_NAME_RE = /桌|table|desk/i;
const CHAIR_NAME_RE = /椅|凳|chair|stool/i;
const GROUP_LINK_MAX_GAP = 1.2;        // 水平 AABB 间隙上限（米，含桌椅间通道）
const GROUP_LINK_MAX_Y_DELTA = 0.3;   // stage 底部 y 差上限（米）
const GROUP_LINK_MAX_COUNT = 8;

function readOptionNumber(call, key, fallback) {
  const options = call.parts.find((part) => part.trim().startsWith('{')) || '';
  const re = new RegExp(
    `\\b${key}\\s*:\\s*([-+]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][-+]?\\d+)?)`,
  );
  const match = re.exec(options);
  if (!match) return fallback;
  const value = Number(match[1]);
  return Number.isFinite(value) ? value : fallback;
}

/** 调用的近似占地与高度；解析失败返回 null。prop 没有尺寸参数，按 0.5m 估算。 */
function callGeometry(call) {
  if (call.kind === 'stage') {
    const x = Number(call.parts[3]);
    const z = Number(call.parts[4]);
    if (!Number.isFinite(x) || !Number.isFinite(z)) return null;
    return {
      kind: 'stage',
      target: call.key,
      name: call.name,
      x,
      z,
      width: Math.abs(Number(call.parts[1])) || 1,
      depth: Math.abs(Number(call.parts[2])) || 1,
      y: readOptionNumber(call, 'y', 0),
    };
  }
  const x = Number(call.parts[1]);
  const z = Number(call.parts[2]);
  if (!Number.isFinite(x) || !Number.isFinite(z)) return null;
  return {
    kind: 'prop',
    target: call.key,
    name: call.name,
    x,
    z,
    width: 0.5,
    depth: 0.5,
    y: readOptionNumber(call, 'y', 0.3),
  };
}

function aabbGap(a, b) {
  const aMinX = a.x - a.width / 2;
  const aMaxX = a.x + a.width / 2;
  const aMinZ = a.z - a.depth / 2;
  const aMaxZ = a.z + a.depth / 2;
  const bMinX = b.x - b.width / 2;
  const bMaxX = b.x + b.width / 2;
  const bMinZ = b.z - b.depth / 2;
  const bMaxZ = b.z + b.depth / 2;
  const gapX = Math.max(aMinX - bMaxX, bMinX - aMaxX, 0);
  const gapZ = Math.max(aMinZ - bMaxZ, bMinZ - aMaxZ, 0);
  return Math.hypot(gapX, gapZ);
}

function findLinkedChairs(calls, tableCall, tableGeometry) {
  const linked = [];
  for (const call of calls) {
    if (call === tableCall || !CHAIR_NAME_RE.test(call.name || '')) continue;
    const geometry = callGeometry(call);
    if (!geometry) continue;
    // stage 的 y 是底部高度；prop 的 y 是外形中心高度，两者口径不同，
    // 因此只对 stage 椅子做底部高度过滤。
    if (call.kind === 'stage' && Math.abs(geometry.y - tableGeometry.y) > GROUP_LINK_MAX_Y_DELTA) {
      continue;
    }
    if (aabbGap(tableGeometry, geometry) > GROUP_LINK_MAX_GAP) continue;
    linked.push({ call, geometry });
    if (linked.length >= GROUP_LINK_MAX_COUNT) break;
  }
  return linked;
}

/**
 * 删除前分析（供 UI 统一二次确认）：返回所有成功定位的 delete 项。
 * - 删桌子：related 为邻近椅/凳；
 * - 删椅子：related 为邻近桌子；
 * - 其他对象：related 为空，但仍返回该项，UI 一样要弹删除确认。
 * 只分析关联对象，不扩大实际删除范围。
 */
export function findDeleteGroupRelations(code, operations) {
  const calls = collectWorldCalls(code);
  const relations = [];
  for (const op of operations || []) {
    if (!op || op.action !== 'delete') continue;
    const call = findWorldCall(calls, op);
    if (!call) continue;
    const geometry = callGeometry(call);
    const isTable = call.kind === 'stage' && TABLE_NAME_RE.test(call.name || '');
    const isChair = CHAIR_NAME_RE.test(call.name || '');
    const related = [];
    if (geometry && isTable) {
      for (const chair of findLinkedChairs(calls, call, geometry)) {
        related.push({ kind: chair.call.kind, target: chair.call.key, name: chair.call.name });
      }
    } else if (geometry && isChair) {
      for (const other of calls) {
        if (other === call || other.kind !== 'stage' || !TABLE_NAME_RE.test(other.name || '')) continue;
        const otherGeometry = callGeometry(other);
        if (!otherGeometry) continue;
        if (Math.abs(otherGeometry.y - geometry.y) > GROUP_LINK_MAX_Y_DELTA) continue;
        if (aabbGap(otherGeometry, geometry) > GROUP_LINK_MAX_GAP) continue;
        related.push({ kind: 'stage', target: other.key, name: other.name });
      }
    }
    relations.push({
      target: call.key,
      name: call.name,
      kind: call.kind,
      isTable,
      isChair,
      related,
    });
  }
  return relations;
}

function jsStringLiteral(value) {
  return `'${String(value == null ? '' : value)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/[\r\n]+/g, ' ')
    .trim()}'`;
}

function nextFixtureId(src) {
  const used = new Set(collectWorldCalls(src).map((call) => call.key));
  let index = 1;
  while (used.has(`fixture_chat_${index}`)) index += 1;
  return `fixture_chat_${index}`;
}

function anchorInsertPosition(src) {
  ANCHOR_CALL_RE.lastIndex = 0;
  const first = ANCHOR_CALL_RE.exec(src);
  if (!first) return src.length;
  return src.lastIndexOf('\n', first.index - 1) + 1;
}

function insertWorldStatement(src, statement) {
  const position = anchorInsertPosition(src);
  if (position >= src.length) {
    const newline = src && !src.endsWith('\n') ? '\n' : '';
    return `${src}${newline}${statement}\n`;
  }
  return src.slice(0, position) + `${statement}\n` + src.slice(position);
}

function buildAddStatement(src, op) {
  const name = String(op.name || '').trim();
  if (!name || (op.kind !== 'stage' && op.kind !== 'prop')) return '';
  const x = fmtCoord(Number(op.x) || 0);
  const z = fmtCoord(Number(op.z) || 0);
  if (op.kind === 'stage') {
    const yValue = Number(op.y);
    const y = fmtCoord(Number.isFinite(yValue) ? yValue : 0);
    const width = fmtCoord(Number(op.width) || 1);
    const depth = fmtCoord(Number(op.depth) || 1);
    const h = fmtCoord(Number(op.h) || 1);
    const options = [`h: ${h}`, `y: ${y}`];
    if (Number.isFinite(Number(op.color))) options.push(`color: ${Math.trunc(Number(op.color))}`);
    return `makeStage(${jsStringLiteral(name)}, ${width}, ${depth}, ${x}, ${z}, {${options.join(', ')}});`;
  }
  const yValue = Number(op.y);
  const y = fmtCoord(Number.isFinite(yValue) ? yValue : 0.3);
  const requestedId = String(op.id || '').trim();
  const id = requestedId || nextFixtureId(src);
  const options = [`id: ${jsStringLiteral(id)}`, `y: ${y}`];
  const shape = ['box', 'sphere', 'rod'].includes(String(op.shape || '').toLowerCase())
    ? String(op.shape).toLowerCase() : 'box';
  options.push(`shape: ${jsStringLiteral(shape)}`);
  if (['x', 'y', 'z'].includes(String(op.dir || '').toLowerCase())) {
    options.push(`dir: ${jsStringLiteral(String(op.dir).toLowerCase())}`);
  }
  return `makeProp(${jsStringLiteral(name)}, ${x}, ${z}, {${options.join(', ')}});`;
}

/**
 * 批量应用布景操作。
 * @param {string} code 当前编辑器世界代码
 * @param {Array} operations 后端校验过的 move/delete/add
 * @returns {{code: string, applied: Array, skipped: Array}}
 */
export function applyWorldOperations(code, operations) {
  let next = String(code || '');
  const applied = [];
  const skipped = [];
  for (const op of operations || []) {
    if (!op || !op.action) continue;
    if (op.action === 'add') {
      const statement = buildAddStatement(next, op);
      if (!statement) {
        skipped.push({ action: 'add', target: op.name || '' });
        continue;
      }
      next = insertWorldStatement(next, statement);
      applied.push({ action: 'add', kind: op.kind, target: op.name || '', name: op.name || '' });
      continue;
    }
    if (op.action !== 'move' && op.action !== 'delete') continue;
    const call = findWorldCall(collectWorldCalls(next), op);
    if (!call) {
      skipped.push({ action: op.action, target: op.target || op.name || '' });
      continue;
    }
    if (op.action === 'delete') {
      next = deleteWorldCall(next, call);
      applied.push({ action: 'delete', kind: call.kind, target: call.key, name: call.name });
      continue;
    }

    // move：先算位移，再决定是否联动紧邻椅子（仅桌子主对象触发）
    const geometry = callGeometry(call);
    const toX = Number.isFinite(Number(op.x)) ? Number(op.x) : (geometry ? geometry.x : NaN);
    const toZ = Number.isFinite(Number(op.z)) ? Number(op.z) : (geometry ? geometry.z : NaN);
    const dx = geometry && Number.isFinite(toX) ? toX - geometry.x : 0;
    const dz = geometry && Number.isFinite(toZ) ? toZ - geometry.z : 0;
    let linkedChairs = [];
    if (geometry && call.kind === 'stage' && TABLE_NAME_RE.test(call.name || '')
      && (Math.abs(dx) > 1e-6 || Math.abs(dz) > 1e-6)) {
      linkedChairs = findLinkedChairs(collectWorldCalls(next), call, geometry);
    }

    next = applyWorldMove(next, call, op);
    applied.push({
      action: 'move',
      kind: call.kind,
      target: call.key,
      name: call.name,
      linked: false,
      from: geometry ? { x: geometry.x, z: geometry.z } : null,
      to: Number.isFinite(toX) && Number.isFinite(toZ) ? { x: toX, z: toZ } : null,
    });

    for (const chair of linkedChairs) {
      // 每次改写后调用索引会变，按 canonical target 在最新代码里重新定位
      const chairCall = findWorldCall(collectWorldCalls(next), {
        kind: chair.call.kind,
        target: chair.call.key,
        name: chair.call.name,
      });
      if (!chairCall) continue;
      const chairX = Number(fmtCoord(chair.geometry.x + dx));
      const chairZ = Number(fmtCoord(chair.geometry.z + dz));
      next = applyWorldMove(next, chairCall, { x: chairX, z: chairZ });
      applied.push({
        action: 'move',
        kind: chair.call.kind,
        target: chair.call.key,
        name: chair.call.name,
        linked: true,
        from: { x: chair.geometry.x, z: chair.geometry.z },
        to: { x: chairX, z: chairZ },
      });
    }
  }
  return { code: next, applied, skipped };
}
