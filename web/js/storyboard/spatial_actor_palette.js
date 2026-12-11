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

// 12 色：前 5 个沿用历史色值（存量分镜观感不变），后 7 个补高区分度色；
// 色相 + 明度都拉开，深色背景（0x101826）下都能看清。
export const ACTOR_PALETTE = [
    0x4f8ef7, // 蓝
    0xe8915a, // 橙
    0x34c38f, // 绿
    0xb57de8, // 紫
    0xe8b34d, // 金
    0x22d3ee, // 青
    0xf472b6, // 粉
    0xef4444, // 红
    0xa3e635, // 青柠
    0xb45309, // 棕
    0xe879f9, // 洋红
    0xf1f5f9, // 银白
];

// 与 ACTOR_PALETTE 一一对应的中文色名（图例与替换提示词用）
export const ACTOR_COLOR_NAMES = ['蓝', '橙', '绿', '紫', '金', '青', '粉', '红', '青柠', '棕', '洋红', '银白'];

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
            'moveActor', 'moveProp', 'setCamera', 'setAnchor',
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
        );
    } catch (error) {
        // 预扫描失败不影响配色：与重放一致（重放同样在异常处中断本镜），继续下一镜
    }
}

/** 记录器 helper：只把 makeActor 的角色名记进 alive（startScene 清场，与重放一致）。 */
function makeDryHelpers(alive, mark) {
    return {
        startScene: () => { alive.clear(); },
        makeStage: () => {},
        makeActor: (name) => {
            const key = String(name);
            if (!key) return;
            mark(key);
            alive.add(key);
        },
        makeProp: () => {},
        moveActor: () => {},
        moveProp: () => {},
        setCamera: () => {},
        setAnchor: () => {},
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
    let i = index;
    while (
        i >= 0
        && isCodePreview(previews[i])
        && !previews[i].three_scene.is_sequence_start
    ) {
        i--;
    }
    return (i >= 0 && isCodePreview(previews[i])) ? i : i + 1;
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
 * 贪心着色：按首次出现顺序，每个名字取第一个不与「任何同镜在场角色」冲突的
 * 色板色；12 色用尽仍有冲突（单镜角色数超过 12）时取冲突最少的颜色并记 warning。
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
    const warnings = [];
    for (const name of order) {
        const conflictCount = new Array(ACTOR_PALETTE.length).fill(0);
        for (const other of neighbors.get(name) || []) {
            const got = colors.get(other);
            if (got) conflictCount[got.index] += 1;
        }
        let index = conflictCount.findIndex((count) => count === 0);
        if (index < 0) {
            // 色板用尽：取冲突最少的颜色（并列取序号最小）
            index = conflictCount.indexOf(Math.min(...conflictCount));
            warnings.push(`角色「${name}」与同镜角色颜色重复（单镜角色数超过 ${ACTOR_PALETTE.length}）`);
        }
        colors.set(name, {
            index,
            hex: ACTOR_PALETTE[index],
            colorName: ACTOR_COLOR_NAMES[index],
        });
    }
    return { colors, warnings };
}

/**
 * 预扫描漏网角色的兜底取色：返回第一个未被 usedHexes 占用的色板色；
 * 全部占用时返回色板第一色（此时同镜必然撞色，仅保证不抛错）。
 */
export function pickFallbackColor(usedHexes) {
    const used = new Set([...(usedHexes || [])].map(Number));
    const free = ACTOR_PALETTE.find((hex) => !used.has(hex));
    return free === undefined ? ACTOR_PALETTE[0] : free;
}
