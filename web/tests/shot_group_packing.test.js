const {
  packShotGroupsByGrid,
  packParsedDataByGrid,
} = require('../js/shot_group_packing.js');

function makeGroup(index, shotCount, duration) {
  return {
    group_id: `grp_old_${index}`,
    group_name: `场景${index}`,
    group_type: '因果组',
    shots: Array.from({ length: shotCount }, (_, shotIndex) => ({
      shot_id: `s_${index}_${shotIndex}`,
      shot_number: index * 100 + shotIndex + 1,
      ...(duration === undefined ? {} : { duration }),
    })),
  };
}

function shotIds(groups) {
  return groups.map((group) => group.shots.map((shot) => shot.shot_id));
}

describe('shot group grid packing', () => {
  test('4 宫格：把多个单镜幕顺序合并为 4 + 2', () => {
    const groups = Array.from({ length: 6 }, (_, index) => makeGroup(index + 1, 1));
    const packed = packShotGroupsByGrid(groups, 4);

    expect(packed.map((group) => group.shots.length)).toEqual([4, 2]);
    expect(packed[0].shots.map((shot) => shot.shot_id)).toEqual(
      groups.slice(0, 4).map((group) => group.shots[0].shot_id)
    );
    expect(packed[1].shots.map((shot) => shot.shot_id)).toEqual(
      groups.slice(4).map((group) => group.shots[0].shot_id)
    );
    expect(packed.map((group) => group.group_id)).toEqual(['grp_001', 'grp_002']);
    expect(packed[0].group_name).toContain('等4段');
    expect(groups).toHaveLength(6, '不得修改原始分组');
  });

  test('9 宫格：跨原场景边界填满 9 镜，剩余镜头单独成幕', () => {
    const groups = Array.from({ length: 6 }, (_, index) => makeGroup(index + 1, 2));
    const packed = packShotGroupsByGrid(groups, 9);

    expect(packed.map((group) => group.shots.length)).toEqual([9, 3]);
    expect(packed[0].shots[0].shot_id).toBe('s_1_0');
    expect(packed[0].shots[8].shot_id).toBe('s_5_0');
    expect(packed[1].shots[2].shot_id).toBe('s_6_1');
  });

  test('超过容量的长幕会拆分，并保留片段编号', () => {
    const packed = packShotGroupsByGrid([makeGroup(1, 10)], 4);

    expect(packed.map((group) => group.shots.length)).toEqual([4, 4, 2]);
    expect(packed.map((group) => group.group_name)).toEqual([
      '场景1 - 片段1/3',
      '场景1 - 片段2/3',
      '场景1 - 片段3/3',
    ]);
  });

  test('已经符合容量的分组保持原对象和 group_id', () => {
    const groups = [makeGroup(1, 4), makeGroup(2, 3)];
    expect(packShotGroupsByGrid(groups, 4)).toBe(groups);

    const separateFullGroups = [makeGroup(1, 4), makeGroup(2, 4)];
    expect(packShotGroupsByGrid(separateFullGroups, 4)).toBe(separateFullGroups);
  });

  test('非法容量或空镜头不改变原数据', () => {
    const groups = [makeGroup(1, 1)];
    expect(packShotGroupsByGrid(groups, 0)).toBe(groups);
    expect(packShotGroupsByGrid(groups, null)).toBe(groups);
    expect(packShotGroupsByGrid([], 9)).toEqual([]);
  });

  test('单幕总时长不超过镜头组上限，并在限制内尽量多装', () => {
    const groups = Array.from({ length: 6 }, (_, index) => makeGroup(index + 1, 1, 4));
    const packed = packShotGroupsByGrid(groups, 9, 10);

    expect(packed.map((group) => group.shots.length)).toEqual([2, 2, 2]);
    packed.forEach((group) => {
      const total = group.shots.reduce((sum, shot) => sum + shot.duration, 0);
      expect(total).toBeLessThanOrEqual(10);
    });
  });

  test('时长边界允许刚好等于上限，单个超长镜头不拆碎', () => {
    const exact = packShotGroupsByGrid(
      [makeGroup(1, 1, 5), makeGroup(2, 1, 5), makeGroup(3, 1, 5)], 9, 10,
    );
    expect(exact.map((group) => group.shots.length)).toEqual([2, 1]);

    const overlong = packShotGroupsByGrid(
      [makeGroup(1, 1, 12), makeGroup(2, 1, 4)], 9, 10,
    );
    expect(overlong.map((group) => group.shots.length)).toEqual([1, 1]);
    expect(overlong[0].shots[0].duration).toBe(12);
  });

  test('parsed data 同步幕数元数据，其他字段不变', () => {
    const parsed = {
      title: '测试剧本',
      characters: [{ id: 1 }],
      shot_groups: [makeGroup(1, 1), makeGroup(2, 1)],
      metadata: { total_shot_groups: 2, total_shots: 2 },
    };
    const packed = packParsedDataByGrid(parsed, 4);

    expect(packed.title).toBe('测试剧本');
    expect(packed.characters).toBe(parsed.characters);
    expect(packed.metadata).toEqual({ total_shot_groups: 1, total_shots: 2 });
    expect(parsed.metadata.total_shot_groups).toBe(2);
    expect(shotIds(packed.shot_groups)[0]).toHaveLength(2);
    expect(packParsedDataByGrid(parsed, 1)).toBe(parsed);
  });
});
