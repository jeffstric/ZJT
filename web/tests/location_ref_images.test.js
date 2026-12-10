// location_ref_images.test.js — 场景多角度参考图编辑写回（web/js/location_ref_images.js）回归测试。
//
// 修复背景：剧本创作页「已入库 → 编辑场景」删除多角度图格子后，旧实现只拿掉页面
// 缩略图，location.reference_images 里的对面图（source=scene_plate_t2i）原样留下，
// 下一次偏角 |Δ|≥90° 的分镜又被 find_reusable_plate 复用旧图。
//
// 覆盖：
// - 只删一张对面图：90°/180° 手传图原样保留，另一画幅的对面图一并去掉；
// - 只删正面手传图：对面图字段完整保留；
// - 删 90° 或 180° 手传图：全部对面图去掉（120°/180°/240° 都是对面半圈），
//   其它手传图保留；
// - 全部删光：写回 []；
// - 新上传追加、其删除不影响原始条目；
// - 角度识别与对面半圈判定；编辑器补的 front 不参与判定。

let buildWritebackList, entryAngleDegree, isOppositeHalf, labelDegree, angleValueDegree;

beforeAll(() => {
  require('../js/location_ref_images.js');
  ({ buildWritebackList, entryAngleDegree, isOppositeHalf, labelDegree, angleValueDegree } = window.LocationRefImages);
});

function plate(partial) {
  return Object.assign({
    url: '/upload/location/plate/scene_plate_opposite_916.png',
    label: '对面',
    ratio: '9:16',
    source: 'scene_plate_t2i',
    material_caption_version: 1,
    generated_at: '2026-11-21 04:30:59'
  }, partial);
}

function originalEntries() {
  return [
    { label: '右侧 (90°)', angle: 'right', url: '/upload/location/pic/manual_90.png' },
    plate({}),
    { label: '背面', angle: 'back', url: '/upload/location/pic/manual_180.png' },
    { label: '正面', angle: 'front', url: '/upload/location/pic/manual_front.png' }
  ];
}

/** 把原始条目变成页面格子（showLocationEditor 的行为：无 angle 时补 front） */
function cellOf(entry) {
  return {
    label: entry.label || entry.angle || '正面',
    angle: entry.angle || 'front',
    url: entry.url,
    id: entry.id || '',
    raw: entry
  };
}

describe('location_ref_images 写回', () => {
  test('只删对面图：手传图保留，另一画幅的对面图一并去掉', () => {
    const original = originalEntries();
    const wide = plate({
      url: '/upload/location/plate/scene_plate_opposite_169.png',
      ratio: '16:9',
      generated_at: '2026-11-21 04:31:00'
    });
    const all = [...original, wide];
    const cells = [cellOf(all[0]), cellOf(all[2]), cellOf(all[3]), cellOf(wide)];

    const result = buildWritebackList(all, cells);

    expect(result).toEqual([all[0], all[2], all[3]]);
    expect(result.some(e => e.source === 'scene_plate_t2i')).toBe(false);
  });

  test('只删正面手传图：对面图字段完整保留', () => {
    const original = originalEntries();
    const cells = [cellOf(original[0]), cellOf(original[1]), cellOf(original[2])];

    const result = buildWritebackList(original, cells);

    expect(result).toHaveLength(3);
    const kept = result.find(e => e.source === 'scene_plate_t2i');
    expect(kept).toEqual(original[1]);
    expect(kept).not.toHaveProperty('angle');
    expect(result.find(e => e.url === original[0].url)).toEqual(original[0]);
    expect(result.find(e => e.url === original[2].url)).toEqual(original[2]);
  });

  test('删 90° 手传图：对面半圈的全部对面图去掉，其它手传图保留', () => {
    const original = originalEntries();
    const legacy120 = plate({
      url: '/upload/location/plate/scene_plate_120.png',
      label: '朝向桶2(120°)',
      angle_bucket: 2,
      bucket_center_delta: 120,
      ratio: '16:9'
    });
    const all = [...original, legacy120];
    const cells = all.filter(e => e !== original[0]).map(cellOf);

    const result = buildWritebackList(all, cells);

    expect(result.some(e => e.url === original[0].url)).toBe(false);
    expect(result.some(e => e.source === 'scene_plate_t2i')).toBe(false);
    expect(result.find(e => e.url === original[2].url)).toEqual(original[2]);
    expect(result.find(e => e.url === original[3].url)).toEqual(original[3]);
  });

  test('删 180° 手传图：120°/180°/240° 旧桶都是对面半圈，一并去掉', () => {
    const manual90 = { label: '右侧 (90°)', angle: 'right', url: '/upload/location/pic/manual_90.png' };
    const manual180 = { label: '背面', angle: 'back', url: '/upload/location/pic/manual_180.png' };
    const bucket180 = plate({
      url: '/upload/location/plate/scene_plate_180.png',
      label: '朝向桶3(180°)',
      angle_bucket: 3,
      bucket_center_delta: 180
    });
    const bucket120 = plate({
      url: '/upload/location/plate/scene_plate_120.png',
      label: '朝向桶2(120°)',
      angle_bucket: 2,
      bucket_center_delta: 120,
      ratio: '16:9'
    });
    const bucket240 = plate({
      url: '/upload/location/plate/scene_plate_240.png',
      label: '朝向桶4(240°)',
      angle_bucket: 4,
      bucket_center_delta: 240,
      ratio: '16:9'
    });
    const all = [manual90, manual180, bucket180, bucket120, bucket240];
    const cells = all.filter(e => e !== manual180).map(cellOf);

    const result = buildWritebackList(all, cells);

    expect(result).toEqual([manual90]);
  });

  test('全部删光 → 写回 []', () => {
    expect(buildWritebackList(originalEntries(), [])).toEqual([]);
  });
});

describe('location_ref_images 写回追加与保留', () => {
  test('没删任何格子：原始条目按原样写回', () => {
    const original = originalEntries();
    expect(buildWritebackList(original, original.map(cellOf))).toEqual(original);
  });

  test('新上传/资产库选入的格子按 label/angle/url/id 追加', () => {
    const original = originalEntries();
    const cells = original.map(cellOf);
    cells.push({ label: '正门', angle: 'front', url: '/upload/location/pic/new.png', id: 'asset-42', raw: null });
    const result = buildWritebackList(original, cells);
    expect(result).toEqual(original.concat([{
      label: '正门', angle: 'front', url: '/upload/location/pic/new.png', id: 'asset-42'
    }]));
  });

  test('新格子的角度不参与删除判定：留着的新 back 格子不误杀对面图', () => {
    const original = originalEntries();
    const cells = original.map(cellOf);
    cells.push({ label: '背面特写', angle: 'back', url: '/upload/location/pic/new_back.png', id: '', raw: null });
    const result = buildWritebackList(original, cells);
    expect(result).toEqual(original.concat([{
      label: '背面特写', angle: 'back', url: '/upload/location/pic/new_back.png'
    }]));
  });

  test('编辑器补的 dataset.angle=front 不参与判定：删正面手传图仍留对面图', () => {
    const opposite = plate({});
    const front = { label: '正面', angle: 'front', url: '/upload/location/pic/manual_front.png' };
    const result = buildWritebackList([opposite, front], [cellOf(opposite)]);
    expect(result).toEqual([opposite]);
  });

  test('原始条目缺失/形态异常时鲁棒', () => {
    expect(buildWritebackList(null, [])).toEqual([]);
    expect(buildWritebackList('not-a-list', [])).toEqual([]);
    expect(buildWritebackList([null, 'junk', { url: '/a.png', label: '60°' }], [])).toEqual([]);
    expect(buildWritebackList(originalEntries(), null)).toEqual([]);
  });
});

describe('location_ref_images 角度识别', () => {
  test('优先级：bucket_center_delta → label 度数 → angle 字段', () => {
    expect(entryAngleDegree({ bucket_center_delta: 120, label: '朝向桶3(180°)', angle: 'back' })).toBe(120);
    expect(entryAngleDegree({ label: '朝向桶2(120°)', angle: 'back' })).toBe(120);
    expect(entryAngleDegree({ label: '对面' })).toBeNull();
    expect(entryAngleDegree({ angle: 'back' })).toBe(180);
    expect(entryAngleDegree({ angle: 90 })).toBe(90);
    expect(entryAngleDegree({ angle: '270°' })).toBe(270);
  });

  test('对面半圈：|Δ|≥90° 为真，不到 90° 为假', () => {
    expect(isOppositeHalf(89)).toBe(false);
    expect(isOppositeHalf(90)).toBe(true);
    expect(isOppositeHalf(120)).toBe(true);
    expect(isOppositeHalf(180)).toBe(true);
    expect(isOppositeHalf(240)).toBe(true);
    expect(isOppositeHalf(270)).toBe(true);
    expect(isOppositeHalf(0)).toBe(false);
    expect(isOppositeHalf(60)).toBe(false);
    expect(isOppositeHalf(null)).toBe(false);
  });

  test('front/custom 与无角度信息返回 null', () => {
    expect(entryAngleDegree({ label: '朝向桶2(120°)' })).toBe(120);
    expect(entryAngleDegree({ label: '正面', angle: 'front' })).toBeNull();
    expect(entryAngleDegree({ label: '细节图' })).toBeNull();
    expect(entryAngleDegree({})).toBeNull();
    expect(labelDegree('1楼大堂')).toBeNull();
    expect(labelDegree('对面')).toBeNull();
    expect(angleValueDegree('front')).toBeNull();
    expect(angleValueDegree('custom')).toBeNull();
  });

  test('度数归一化', () => {
    expect(labelDegree('朝向桶2(120°)')).toBe(120);
    expect(labelDegree('右侧 (90°)')).toBe(90);
    expect(angleValueDegree(360)).toBe(0);
    expect(angleValueDegree(-180)).toBe(180);
    expect(angleValueDegree('abc')).toBeNull();
  });
});
