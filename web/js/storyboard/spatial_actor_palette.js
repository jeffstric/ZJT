/**
 * 分镜 3D 预览「角色配色」色板常量与色名查询模块。
 *
 * 角色颜色由后端 services/storyboard_spatial/actor_palette.py 统一分配，
 * 并经 GET /api/storyboard/{id}/spatial-previews 下发（actor_colors /
 * actor_colors_hash / actor_color_warnings），前端只消费这份映射，
 * 不再自行预扫描角色或运行分配算法。
 *
 * 本模块只提供：
 * - 色板常量（ACTOR_PALETTE / ACTOR_COLOR_NAMES / ACTOR_SHOT_MIN_COLOR_DISTANCE，
 *   与后端色板保持一致）以及 Lab / CIEDE2000 色差、CSS 色值、中文色名查询；
 * - pickFallbackColor：仅作「后端颜色表未覆盖的运行时动态角色名」的本地兜底。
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

/**
 * 后端颜色表未覆盖的运行时动态角色名的本地兜底取色：优先未被同镜使用且
 * 感知色差达标的颜色；仍有空闲色但都不达标时选最小感知距离最大的颜色；
 * 同镜色板全部占用时复用使用次数最少的颜色。两种降级都写入如实告警。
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
