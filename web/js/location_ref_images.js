/**
 * location_ref_images.js — 场景多角度参考图（reference_images）编辑写回收集。
 *
 * 背景（2026-11-21 修复）：剧本创作页「已入库 → 编辑场景」删除多角度图格子后，
 * 旧实现只拿掉页面缩略图——collectLocationData 仅在还剩格子时输出简化对象
 * （label/angle/url/id），全部删光时干脆省略字段；PATCH /api/locations/{id}
 * 的 exclude_unset 便保留旧列，对面图条目（source=scene_plate_t2i）原样留在
 * location.reference_images 里，下一次偏角 |Δ|≥90° 的分镜又被 find_reusable_plate
 * 复用。
 *
 * 写回语义（详见 docs/storyboard/scene_plate_angle_cache.md §0.10）：
 * - 以本次打开编辑器时的原始 reference_images 为底；仍留在页面上的格子按原始
 *   条目写回（source/ratio/generated_at/material_caption_version 等字段不得丢失）；
 * - 用户删掉的每个格子（= 原始条目在页面上已无对应格子）：
 *   1) 去掉与该格子同一个 url 的条目；
 *   2) 若该条目是对面图（source=scene_plate_t2i），或它的角度落在对面半圈
 *      （|Δ|≥90°，含正好 ±90°；120°/180°/240° 都是这一张），再去掉该场景全部
 *      对面图（不限画幅，旧 60° 桶号也不再分开保留）。手传图只按 url 去掉，
 *      不因同半圈连带删另一张手传图；
 * - 全部删光时写回 []（请求必须显式携带该字段，不能省略/写 null）；
 * - 本次新上传/资产库选入的格子按 label/angle/url/id 追加；它们被删除时
 *   不影响任何原始条目（原始条目的格子还在页面上）。
 *
 * 角度识别优先级（对原始条目）：bucket_center_delta → label 里的度数
 * （如「朝向桶2(120°)」→120）→ 条目自己的 angle（90/180/270 或 right/back/left）。
 * 刻意不识别 front：编辑器给无 angle 的对面图格子补的 dataset.angle=front
 * 不是用户选择的角度，不能当 0° 参与删除判定。标签「对面」本身没有度数，
 * 靠 source=scene_plate_t2i 识别。
 */
(function (global) {
    'use strict';

    var SCENE_PLATE_SOURCE = 'scene_plate_t2i';
    // 条目 angle 字段可识别的方位词（°→度）。front/custom 不识别（见文件头说明）。
    var ANGLE_WORD_DEG = { right: 90, back: 180, left: 270 };

    /** 归一化到 [0, 360)，非法返回 null。 */
    function normalizeDeg(value) {
        var n = Math.round(Number(value));
        if (!isFinite(n)) return null;
        return ((n % 360) + 360) % 360;
    }

    /** label 里的度数：取第一个「N°」，如「朝向桶2(120°)」→ 120。 */
    function labelDegree(label) {
        var m = String(label == null ? '' : label).match(/(\d+)\s*°/);
        if (!m) return null;
        return normalizeDeg(m[1]);
    }

    /** angle 字段值 → 度：数字 / "90" / "90°" / right|back|left。 */
    function angleValueDegree(value) {
        if (value == null) return null;
        if (typeof value === 'number') return normalizeDeg(value);
        var s = String(value).trim();
        if (!s) return null;
        var word = ANGLE_WORD_DEG[s.toLowerCase()];
        if (word != null) return word;
        var m = s.match(/^(\d+)\s*°?$/);
        if (m) return normalizeDeg(m[1]);
        return null;
    }

    /** 原始条目的角度：bucket_center_delta 优先，其次 label 度数，再次 angle 字段。 */
    function entryAngleDegree(entry) {
        if (!entry || typeof entry !== 'object') return null;
        var bcd = entry.bucket_center_delta;
        if (bcd != null && String(bcd).trim() !== '') {
            var d = normalizeDeg(bcd);
            if (d != null) return d;
        }
        var ld = labelDegree(entry.label);
        if (ld != null) return ld;
        return angleValueDegree(entry.angle);
    }

    /** 折到 (-180, 180]。与 scene_plate_angle_cache.normalize180 同口径，±180 记成 180。 */
    function normalize180(deg) {
        var n = normalizeDeg(deg);
        if (n == null) return null;
        if (n > 180) n -= 360;
        if (n === -180) n = 180;
        return n;
    }

    /** |Δ|≥90° 属于对面半圈（含正好 ±90°）。无角度返回 false。 */
    function isOppositeHalf(deg) {
        var n = normalize180(deg);
        if (n == null) return false;
        return Math.abs(n) >= 90;
    }

    function isScenePlate(entry) {
        return !!entry && String(entry.source || '') === SCENE_PLATE_SOURCE;
    }

    /** 键序无关的 JSON 规范化字符串，用于原始条目与格子 raw 的多重集匹配。 */
    function stableKey(value) {
        if (value === null || typeof value !== 'object') return String(JSON.stringify(value));
        if (Array.isArray(value)) return '[' + value.map(stableKey).join(',') + ']';
        var keys = Object.keys(value).sort();
        return '{' + keys.map(function (k) {
            return JSON.stringify(k) + ':' + stableKey(value[k]);
        }).join(',') + '}';
    }

    function isPlainObject(value) {
        return !!value && typeof value === 'object' && !Array.isArray(value);
    }

    /** 本次新上传/资产库选入的格子 → 追加条目（与旧 collectLocationData 输出同构）。 */
    function newCellEntry(cell) {
        var entry = {
            label: String(cell.label || ''),
            angle: String(cell.angle || 'front'),
            url: String(cell.url || '')
        };
        if (cell.id) entry.id = String(cell.id);
        return entry;
    }

    /**
     * 构建保存时的 reference_images 写回列表（纯函数，便于单测）。
     *
     * @param {Array} originalEntries 打开编辑器时的原始 reference_images
     * @param {Array} remainingCells  页面还留着的格子，元素形如
     *   {label, angle, url, id, raw}；raw 是该格子对应的原始条目（新格子为 null）
     * @returns {Array} 写回列表；全部删光时为 []
     */
    function buildWritebackList(originalEntries, remainingCells) {
        var originals = Array.isArray(originalEntries)
            ? originalEntries.filter(isPlainObject)
            : [];
        var cells = Array.isArray(remainingCells) ? remainingCells : [];

        // 原始条目多重集：仍留在页面上的格子按 raw 消费掉自己那条，
        // 剩下的（count>0）就是被用户删掉的格子对应的原始条目。
        var unconsumed = new Map();
        originals.forEach(function (entry) {
            var key = stableKey(entry);
            var slot = unconsumed.get(key);
            if (slot) slot.count += 1;
            else unconsumed.set(key, { count: 1, entry: entry });
        });

        var appended = [];
        cells.forEach(function (cell) {
            var raw = cell && isPlainObject(cell.raw) ? cell.raw : null;
            if (raw) {
                var key = stableKey(raw);
                var slot = unconsumed.get(key);
                if (slot && slot.count > 0) {
                    slot.count -= 1;
                    return;
                }
                // 防御：快照里找不到完全一致的条目（理论上不发生），按新格子追加
                appended.push(Object.assign({}, raw));
                return;
            }
            appended.push(newCellEntry(cell));
        });

        // 被删格子的删除动作：同一 url 的条目全部去掉。
        // 对面半圈是一张图：删掉任意一条 scene_plate_t2i，或删掉落在
        // |Δ|≥90° 的手传图，则全部对面图（不限画幅、不限旧 60° 桶号）去掉。
        // 手传图只按 url 去掉。
        var removedUrls = new Set();
        var removedOpposite = false;
        unconsumed.forEach(function (slot) {
            while (slot.count > 0) {
                slot.count -= 1;
                var url = String((slot.entry && slot.entry.url) || '').trim();
                if (url) removedUrls.add(url);
                if (isScenePlate(slot.entry) || isOppositeHalf(entryAngleDegree(slot.entry))) {
                    removedOpposite = true;
                }
            }
        });

        var result = originals.filter(function (entry) {
            var url = String(entry.url || '').trim();
            if (url && removedUrls.has(url)) return false;
            if (removedOpposite && isScenePlate(entry)) return false;
            return true;
        });

        appended.forEach(function (entry) { result.push(entry); });
        return result;
    }

    var api = {
        buildWritebackList: buildWritebackList,
        entryAngleDegree: entryAngleDegree,
        isOppositeHalf: isOppositeHalf,
        labelDegree: labelDegree,
        angleValueDegree: angleValueDegree,
        stableKey: stableKey,
        SCENE_PLATE_SOURCE: SCENE_PLATE_SOURCE
    };

    if (typeof window !== 'undefined') {
        window.LocationRefImages = api; // script_writer.js 等经典脚本经 window 使用
    }
    if (typeof global !== 'undefined' && global !== window) {
        global.LocationRefImages = api;
    }
})(typeof window !== 'undefined' ? window : globalThis);
