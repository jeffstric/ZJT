/**
 * 分镜 3D 预览「角色配色」纯函数模块。
 *
 * 人偶颜色必须满足两条：同一镜头内任意两个角色颜色不同（3D 空间参考图会作为
 * 生图/替换分镜图的参考图喂给图像模型，同色人偶无法区分谁是谁）；同一角色在
 * 整个故事板内颜色恒定（跨镜头、跨空间序列都不变）。
 *
 * 做法：拿到预览载荷后预扫描全部镜头，只取 makeActor 的角色名（轻量记录器，
 * 不建 three 对象），按首次出现顺序贪心着色——每个名字取第一个不与「任何同镜
 * 在场角色」冲突的色板色。同一份代码结果恒定，无需持久化。
 *
 * 预扫描的链语义与 spatial_3d_preview.js 的 replayToIndex 一一对应
 * （世界布景 ⊕ 段内增量链 / 完整序列链），两端需同步修改。
 *
 * 颜色只有这一个真源：LLM 在 makeActor 里显式传的 color 一律忽略（见
 * spatial_3d_preview.js makeActor）。
 *
 * 本模块不依赖 DOM / three.js，可被 vitest 直接 import 测试。
 */

// 12 个高区分度色：同时使用色相与明度分层，避免亮紫/洋红/粉聚在一起。
// 两两 CIEDE2000 色差 >= 25，且 CIE L* >= 45（深色背景 0x101826 下仍可辨）。
export const ACTOR_PALETTE = [
    0x2563eb, // 蓝
    0xf97316, // 橙
    0x4d7c0f, // 绿（橄榄绿）
    0xf9a8d4, // 粉
    0x2dd4bf, // 青
    0xc026d3, // 紫
    0xfbbf24, // 黄
    0x38bdf8, // 天蓝
    0xe11d48, // 红
    0xa3e635, // 青柠
    0x737373, // 灰
    0xf8fafc, // 银白
];

// 与 ACTOR_PALETTE 一一对应的中文色名（图例与替换提示词用）
export const ACTOR_COLOR_NAMES = ['蓝', '橙', '绿', '粉', '青', '紫', '黄', '天蓝', '红', '青柠', '灰', '银白'];

// 同镜角色不仅色号不同，感知色差也要达到更高门槛；不足时选最远色并告警。
// 前五色（蓝/橙/绿/粉/青）两两 >=35.4，覆盖常见 2～5 人分镜。
export const ACTOR_SHOT_MIN_COLOR_DISTANCE = 35;

/** sRGB 色值转 CIE Lab（D65），供同镜配色与测试共用同一实现。 */
export function actorColorLab(hex) {
    const [r, g, b] = [hex >> 16, (hex >> 8) & 255, hex & 255].map((value) => {
        const channel = value / 255;
        return channel <= 0.04045
            ? channel / 12.92
            : ((channel + 0.055) / 1.055) ** 2.4;
    });
    let x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047;
    let y = r * 0.2126729 + g * 0.7151522 + b * 0.072175;
    let z = (r * 0.0193339 + g * 0.119192 + b * 0.9503041) / 1.08883;
    [x, y, z] = [x, y, z].map((value) => (
        value > 0.008856 ? Math.cbrt(value) : 7.787 * value + 16 / 116
    ));
    return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}

/** CIEDE2000 感知色差。 */
export function actorColorDistance(leftHex, rightHex) {
    const [l1, a1, b1] = actorColorLab(Number(leftHex));
    const [l2, a2, b2] = actorColorLab(Number(rightHex));
    const degrees = (value) => value * Math.PI / 180;
    const radians = (value) => value * 180 / Math.PI;
    const c1 = Math.hypot(a1, b1);
    const c2 = Math.hypot(a2, b2);
    const cMean = (c1 + c2) / 2;
    const g = 0.5 * (1 - Math.sqrt(cMean ** 7 / (cMean ** 7 + 25 ** 7)));
    const ap1 = (1 + g) * a1;
    const ap2 = (1 + g) * a2;
    const cp1 = Math.hypot(ap1, b1);
    const cp2 = Math.hypot(ap2, b2);
    const cpMean = (cp1 + cp2) / 2;
    let hp1 = radians(Math.atan2(b1, ap1));
    let hp2 = radians(Math.atan2(b2, ap2));
    if (hp1 < 0) hp1 += 360;
    if (hp2 < 0) hp2 += 360;
    let dh = cp1 * cp2 ? hp2 - hp1 : 0;
    if (dh > 180) dh -= 360;
    if (dh < -180) dh += 360;
    const dL = l2 - l1;
    const dC = cp2 - cp1;
    const dH = 2 * Math.sqrt(cp1 * cp2) * Math.sin(degrees(dh) / 2);
    const lMean = (l1 + l2) / 2;
    let hMean = hp1 + hp2;
    if (cp1 * cp2) {
        if (Math.abs(hp1 - hp2) > 180) hMean += hp1 + hp2 < 360 ? 360 : -360;
        hMean /= 2;
    }
    const t = 1
        - 0.17 * Math.cos(degrees(hMean - 30))
        + 0.24 * Math.cos(degrees(2 * hMean))
        + 0.32 * Math.cos(degrees(3 * hMean + 6))
        - 0.20 * Math.cos(degrees(4 * hMean - 63));
    const rt = -Math.sin(degrees(60 * Math.exp(-Math.pow((hMean - 275) / 25, 2))))
        * 2 * Math.sqrt(cpMean ** 7 / (cpMean ** 7 + 25 ** 7));
    const sl = 1 + 0.015 * (lMean - 50) ** 2 / Math.sqrt(20 + (lMean - 50) ** 2);
    const sc = 1 + 0.045 * cpMean;
    const sh = 1 + 0.015 * cpMean * t;
    return Math.sqrt(
        (dL / sl) ** 2 + (dC / sc) ** 2 + (dH / sh) ** 2
        + rt * (dC / sc) * (dH / sh),
    );
}

function minActorColorDistance(hex, usedHexes, ignoreOneSame = false) {
    let skippedSame = false;
    const distances = (usedHexes || [])
        .map(Number)
        .filter(Number.isFinite)
        .filter((used) => {
            if (!ignoreOneSame || skippedSame || used !== Number(hex)) return true;
            skippedSame = true;
            return false;
        })
        .map((used) => actorColorDistance(hex, used));
    return distances.length ? Math.min(...distances) : Infinity;
}

/** 0xRRGGBB → '#rrggbb'；非法色值回退中性灰（保证内联 style 始终是合法 CSS）。 */
export function actorColorCss(hex) {
    const value = Number(hex);
    if (!Number.isFinite(value)) return '#94a3b8';
    return `#${value.toString(16).padStart(6, '0')}`;
}

/** 色值 → 中文色名；不在色板内返回空串。 */
export function actorColorName(hex) {
    const index = ACTOR_PALETTE.indexOf(Number(hex));
    return index >= 0 ? ACTOR_COLOR_NAMES[index] : '';
}

function isCodePreview(preview) {
    return !!(preview && preview.three_scene && preview.three_scene.kind === 'three_code');
}

/**
 * 任意属性访问/调用/构造都返回自身的哑对象：预扫描只关心 makeActor 的名字，
 * 不想因为代码里 `actors.X.position.set(...)` 之类在哑表上抛错而漏掉后面的角色。
 */
function makePermissiveDummy() {
    const target = function () {};
    const proxy = new Proxy(target, {
        get: (t, prop) => (prop === Symbol.toPrimitive ? () => 0 : proxy),
        apply: () => proxy,
        construct: () => proxy,
        set: () => true,
        has: () => true,
    });
    return proxy;
}

// 编译缓存：同一段代码只 new Function 一次（预扫描按镜重放整条链）
const runnerCache = new Map();

function getRunner(code) {
    const src = String(code || '');
    let runner = runnerCache.get(src);
    if (!runner) {
        if (runnerCache.size > 4000) runnerCache.clear();
        runner = new Function(
            'THREE', 'scene', 'camera', 'actors', 'props', 'stage',
            'startScene', 'makeStage', 'makeActor', 'makeProp',
            'moveActor', 'moveProp', 'setCamera', 'setAnchor', 'loadEnv',
            `"use strict";\n${src}`,
        );
        runnerCache.set(src, runner);
    }
    return runner;
}

/** 在 Function 作用域沙箱内执行一镜代码（注入项与 runThreeCode 一致，异常吞掉）。 */
function runDryCode(code, helpers) {
    try {
        const dummy = makePermissiveDummy();
        getRunner(code)(
            dummy, dummy, dummy, dummy, dummy, dummy,
            helpers.startScene, helpers.makeStage, helpers.makeActor, helpers.makeProp,
            helpers.moveActor, helpers.moveProp, helpers.setCamera, helpers.setAnchor,
            helpers.loadEnv,
        );
    } catch (error) {
        // 预扫描失败不影响配色：与重放一致（重放同样在异常处中断本镜），继续下一镜
    }
}

/** 记录器 helper：重放 makeActor / moveActor 隐式创建（startScene 清场）。 */
function makeDryHelpers(alive, mark) {
    const ensureActor = (name) => {
        const key = String(name);
        if (!key) return;
        mark(key);
        alive.add(key);
    };
    return {
        startScene: () => { alive.clear(); },
        makeStage: () => {},
        makeActor: ensureActor,
        makeProp: () => {},
        // 与真实重放一致：已存在角色只移动；未创建角色隐式 makeActor。
        moveActor: (name) => {
            const key = String(name);
            if (!key || alive.has(key)) return;
            ensureActor(key);
        },
        moveProp: () => {},
        setCamera: () => {},
        setAnchor: () => {},
        // GLB 场景代码通常先 loadEnv 再建人偶；缺此注入会中断干跑并漏扫角色。
        loadEnv: () => {},
    };
}

/**
 * 本镜重放链的起点下标（与 spatial_3d_preview.js replayToIndex 同口径）：
 * - 带 world_code 的新拆分产物：段首（is_segment_start）或 location 变更处；
 * - 完整序列：往前找最近的 startScene 序列起点。
 */
function chainStartIndex(previews, index) {
    const scene = previews[index].three_scene;
    const worldCode = typeof scene.world_code === 'string' ? scene.world_code.trim() : '';
    if (worldCode) {
        if (scene.is_segment_start) return index;
        let start = index;
        while (start > 0) {
            const prev = previews[start - 1];
            if (!isCodePreview(prev)) break;
            if (prev.three_scene.is_segment_start) { start--; break; }
            if (typeof prev.three_scene.world_code !== 'string') break;
            const prevLocationId = prev.three_scene.location_id;
            if (scene.location_id != null && prevLocationId != null
                && prevLocationId !== scene.location_id) break;
            start--;
        }
        return start;
    }
    let start = index;
    const selfIsStart = Boolean(scene.is_segment_start || scene.is_sequence_start);
    if (!selfIsStart) {
        while (start > 0) {
            const prev = previews[start - 1];
            if (!isCodePreview(prev)) break;
            if (prev.three_scene.is_segment_start || prev.three_scene.is_sequence_start) {
                start--;
                break;
            }
            const prevLocationId = prev.three_scene.location_id;
            if (scene.location_id != null && prevLocationId != null
                && scene.location_id !== prevLocationId) break;
            start--;
        }
    }
    return start;
}

/**
 * 预扫描全部镜头，收集角色名。
 * 返回 { order: 首次出现顺序, shots: 每镜在场角色名集合 }。
 *
 * 每镜按 replayToIndex 的链语义重放「起点..本镜」：
 * 世界布景代码按 location 只扫一次（与重放的世界模板缓存一致），存量 JSON
 * 镜头取实体清单里的角色名（道具不参与配色）。
 */
export function scanActorNames(previews) {
    const list = Array.isArray(previews) ? previews : [];
    const order = [];
    const seen = new Set();
    const shots = [];
    const worldCache = new Map();

    const mark = (key) => {
        if (seen.has(key)) return;
        seen.add(key);
        order.push(key);
    };

    const worldActorNames = (worldCode, locationId) => {
        const cacheKey = `${locationId == null ? '_anon' : locationId}::${worldCode}`;
        if (!worldCache.has(cacheKey)) {
            const alive = new Set();
            runDryCode(worldCode, makeDryHelpers(alive, mark));
            worldCache.set(cacheKey, alive);
        }
        return worldCache.get(cacheKey);
    };

    for (let index = 0; index < list.length; index++) {
        const preview = list[index];
        if (!preview) continue;
        if (!isCodePreview(preview)) {
            const alive = new Set();
            const entities = (preview.three_scene && preview.three_scene.entities) || [];
            for (const entity of entities) {
                if (!entity || entity.kind === 'prop') continue;
                const key = String(entity.name || entity.id || '');
                if (!key) continue;
                mark(key);
                alive.add(key);
            }
            shots.push(alive);
            continue;
        }
        const scene = preview.three_scene;
        const worldCode = typeof scene.world_code === 'string' ? scene.world_code.trim() : '';
        const alive = new Set();
        if (worldCode) {
            for (const name of worldActorNames(worldCode, scene.location_id)) alive.add(name);
        }
        const start = chainStartIndex(list, index);
        const helpers = makeDryHelpers(alive, mark);
        for (let j = start; j <= index; j++) {
            if (!isCodePreview(list[j])) continue;
            runDryCode(list[j].three_scene.code, helpers);
        }
        shots.push(new Set(alive));
    }
    return { order, shots };
}

/**
 * 为故事板全部角色分配固定颜色。
 * 返回 { colors: Map<角色名, {index, hex, colorName}>, warnings: string[] }。
 *
 * 贪心着色：按首次出现顺序，优先取与同镜邻居「色号不同且感知色差达标」的
 * 第一个色板色；无法满足时先避免重复色号，再最大化最小感知色差。
 * 降级告警按「重复 / 过近」两类各合并为一条，不逐角色刷屏。
 * 注意：当前 12 色中最多 5 色能两两 ≥35，同镜超过 5 人时必然进入降级。
 */
export function assignActorColors(previews) {
    const { order, shots } = scanActorNames(previews);

    // 邻接表：每个角色与哪些角色同镜出现过
    const neighbors = new Map();
    for (const shot of shots) {
        for (const name of shot) {
            if (!neighbors.has(name)) neighbors.set(name, new Set());
            const set = neighbors.get(name);
            for (const other of shot) {
                if (other !== name) set.add(other);
            }
        }
    }

    const colors = new Map();
    const duplicated = [];
    const tooClose = [];
    for (const name of order) {
        const conflictCount = new Array(ACTOR_PALETTE.length).fill(0);
        const neighborHexes = [];
        for (const other of neighbors.get(name) || []) {
            const got = colors.get(other);
            if (got) {
                conflictCount[got.index] += 1;
                neighborHexes.push(got.hex);
            }
        }
        const distances = ACTOR_PALETTE.map((hex, candidate) => minActorColorDistance(
            hex, neighborHexes, conflictCount[candidate] > 0,
        ));
        let index = conflictCount.findIndex((count, candidate) => (
            count === 0 && distances[candidate] >= ACTOR_SHOT_MIN_COLOR_DISTANCE
        ));
        if (index < 0) {
            // 无完全满足项：先减少 exact 撞色，再让最近色的感知距离尽量大。
            let bestConflict = Infinity;
            let bestDistance = -1;
            for (let candidate = 0; candidate < ACTOR_PALETTE.length; candidate++) {
                if (
                    conflictCount[candidate] < bestConflict
                    || (conflictCount[candidate] === bestConflict && distances[candidate] > bestDistance)
                ) {
                    index = candidate;
                    bestConflict = conflictCount[candidate];
                    bestDistance = distances[candidate];
                }
            }
            if (conflictCount[index] > 0) duplicated.push(name);
            else if (distances[index] < ACTOR_SHOT_MIN_COLOR_DISTANCE) tooClose.push(name);
        }
        colors.set(name, {
            index,
            hex: ACTOR_PALETTE[index],
            colorName: ACTOR_COLOR_NAMES[index],
        });
    }
    // 多人同镜受色板容量限制是可预期的降级：按类合并告警，避免逐角色刷屏。
    const warnings = [];
    if (duplicated.length) {
        warnings.push(
            `以下角色在同镜中无法避免颜色重复（同镜角色数超过色板容量或全板约束冲突），`
            + `请减少同镜人数或人工核对外观：${duplicated.join('、')}`,
        );
    }
    if (tooClose.length) {
        warnings.push(
            `以下角色与同镜角色颜色区分度不足 ΔE00 ${ACTOR_SHOT_MIN_COLOR_DISTANCE}`
            + `（已选当前最远色，同镜人数较多时属色板容量限制）：${tooClose.join('、')}`,
        );
    }
    return { colors, warnings };
}

/**
 * 预扫描漏网角色的兜底取色：优先未被同镜使用且感知色差达标的颜色；
 * 仍有空闲色但都不达标时选最小感知距离最大的颜色；同镜色板全部占用时
 * 复用使用次数最少的颜色。两种降级都向重放诊断写入如实告警。
 */
export function pickFallbackColor(usedHexes, { actorName = '', warnings = null } = {}) {
    const used = [...(usedHexes || [])].map(Number).filter(Number.isFinite);
    const usedSet = new Set(used);
    const free = ACTOR_PALETTE.filter((hex) => !usedSet.has(hex));
    const freeDistances = free.map((hex) => minActorColorDistance(hex, used));
    const good = free.findIndex((hex, index) => (
        freeDistances[index] >= ACTOR_SHOT_MIN_COLOR_DISTANCE
    ));
    if (good >= 0) return free[good];

    if (!free.length) {
        // 同镜超过色板容量：选谁都必然重复。复用同镜使用次数最少的颜色（并列取
        // 色板顺序靠前的），让同色人数尽量少——这里不存在"最远色"，提示语如实说明。
        const useCount = new Map();
        for (const hex of used) useCount.set(hex, (useCount.get(hex) || 0) + 1);
        let leastUsed = ACTOR_PALETTE[0];
        let least = Infinity;
        for (const hex of ACTOR_PALETTE) {
            const count = useCount.get(hex) || 0;
            if (count < least) {
                least = count;
                leastUsed = hex;
            }
        }
        if (Array.isArray(warnings)) {
            warnings.push(
                `角色「${actorName || '未登记角色'}」同镜色板已用尽（超过 ${ACTOR_PALETTE.length} 人），`
                + `已复用同镜使用次数最少的「${actorColorName(leastUsed)}」色，仍会与现有角色重复`,
            );
        }
        return leastUsed;
    }

    // 仍有空闲色但都不达标：选与已用色最小距离最大的颜色。
    let selected = free[0];
    let bestDistance = freeDistances[0];
    for (let index = 1; index < free.length; index++) {
        if (freeDistances[index] > bestDistance) {
            selected = free[index];
            bestDistance = freeDistances[index];
        }
    }
    if (Array.isArray(warnings) && bestDistance < ACTOR_SHOT_MIN_COLOR_DISTANCE) {
        warnings.push(
            `角色「${actorName || '未登记角色'}」回退配色与同镜角色颜色过近（ΔE00 ${bestDistance.toFixed(1)}，`
            + `目标 ≥${ACTOR_SHOT_MIN_COLOR_DISTANCE}），已选择当前最远色`,
        );
    }
    return selected;
}
