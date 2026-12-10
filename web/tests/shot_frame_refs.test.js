/**
 * shot_frame_refs 纯函数测试：画布分镜帧「场景 / 道具」引用兜底解析。
 *
 * 缺陷背景（2026-12-10）：故事板 → 画布转换的 shotJson 只带
 * db_location_id / location_name / props_present，不带 allLocationInfo /
 * scriptData，导致分镜帧「场景 / 道具」标签识别不到 3D 空间场景与场景内道具。
 */
const {
  sameId,
  extractStartSceneName,
  extractMakePropNames,
  resolveSceneRef,
  resolvePropRefs,
  mergePropRefs,
  looksLikeInternalId,
} = require('../js/shot_frame_refs.js');

const WORLD_LOCATIONS = [
  { id: 3, name: '审讯室', reference_image: '/files/loc3.jpg' },
  { id: 12, name: '审讯室外走廊', reference_image: '/files/loc12.jpg' },
];
const WORLD_PROPS = [
  { id: 9, name: '审讯桌', reference_image: '/files/prop9.jpg' },
  { id: 10, name: '冷白顶灯', reference_image: '/files/prop10.jpg' },
];

describe('sameId / 工具函数', () => {
  test('数字与字符串 ID 统一比较；空值永不相等', () => {
    expect(sameId(3, '3')).toBe(true);
    expect(sameId(' prop_001 ', 'prop_001')).toBe(true);
    expect(sameId(null, 3)).toBe(false);
    expect(sameId('', '')).toBe(false);
    expect(sameId(0, '0')).toBe(true);
  });

  test('looksLikeInternalId 识别内部 ID 形态', () => {
    expect(looksLikeInternalId('prop_001')).toBe(true);
    expect(looksLikeInternalId('42')).toBe(true);
    expect(looksLikeInternalId('')).toBe(true);
    expect(looksLikeInternalId('审讯桌')).toBe(false);
  });
});

describe('3D 代码提取', () => {
  test('startScene 场景名提取', () => {
    expect(extractStartSceneName("startScene('审讯室');\nmakeStage('地面', 3, 4, 0, 0);")).toBe('审讯室');
    expect(extractStartSceneName('startScene("天台")')).toBe('天台');
    expect(extractStartSceneName('')).toBe('');
  });

  test('makeProp 道具名去重提取，忽略注释与非调用', () => {
    const code = "makeProp('水晶吊灯', 0, 2, {id: 'prop_009', y: 4.6});\n"
      + "// makeProp('注释里的不算', 1, 1);\n"
      + "makeProp('扫帚', 0.7, 2.6, {id: 'prop_002'});\n"
      + "makeProp('水晶吊灯', 0, 3, {id: 'prop_010'});";
    expect(extractMakePropNames(code)).toEqual(['水晶吊灯', '扫帚']);
    // 前缀标识符不算调用（my_makeProp / obj.makeProp）
    expect(extractMakePropNames("my_makeProp('a', 1, 1); obj.makeProp('b', 1, 1);")).toEqual(['b']);
  });
});

describe('resolveSceneRef 场景兜底', () => {
  test('allLocationInfo 优先，并与世界场景补全参考图', () => {
    const scene = resolveSceneRef({
      shot: {
        allLocationInfo: [{ id: 3, name: '审讯室', pic: '' }],
        db_location_id: 99,
        location_name: '错误场景',
      },
      locations: WORLD_LOCATIONS,
    });
    expect(scene).toEqual({ id: 3, name: '审讯室', pic: '/files/loc3.jpg' });
  });

  test('只有 db_location_id + location_name（故事板→画布转换形态）也能识别', () => {
    const scene = resolveSceneRef({
      shot: { db_location_id: '3', location_name: '审讯室' },
      locations: WORLD_LOCATIONS,
    });
    expect(scene).toEqual({ id: 3, name: '审讯室', pic: '/files/loc3.jpg' });
  });

  test('location 未资产化（无 db id）时按名称关联世界场景补全 id/参考图', () => {
    const scene = resolveSceneRef({
      shot: { location_name: '审讯室' },
      locations: WORLD_LOCATIONS,
    });
    expect(scene).toEqual({ id: 3, name: '审讯室', pic: '/files/loc3.jpg' });
    // 世界资产里没有该名称时，仍保留显示名
    const fallback = resolveSceneRef({ shot: { location_name: '临时搭建的仓库' }, locations: WORLD_LOCATIONS });
    expect(fallback).toEqual({ id: null, name: '临时搭建的仓库', pic: '' });
  });

  test('location_name 缺失时从 3D 布景世界 startScene 提取并关联世界场景', () => {
    const scene = resolveSceneRef({
      shot: {
        three_scene_world: "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0);",
        three_scene_code: "makeActor('苏敏', 0.85, 0.3);",
      },
      locations: WORLD_LOCATIONS,
    });
    expect(scene).toEqual({ id: 3, name: '审讯室', pic: '/files/loc3.jpg' });
  });

  test('最后兜底：画面/视频提示词文本匹配世界场景名（取最长命中）', () => {
    const scene = resolveSceneRef({
      shot: {
        description: '【苏敏】端坐在审讯室外走廊的长桌前……',
        videoPromptText: '场景：审讯室外走廊',
      },
      locations: WORLD_LOCATIONS,
    });
    expect(scene.id).toBe(12);
    expect(scene.name).toBe('审讯室外走廊');
  });

  test('完全无法识别时返回 null', () => {
    expect(resolveSceneRef({ shot: {}, locations: WORLD_LOCATIONS })).toBeNull();
    expect(resolveSceneRef({ shot: { description: '无关文本' }, locations: [] })).toBeNull();
  });
});

describe('resolvePropRefs 道具兜底', () => {
  test('props_present 经剧本道具池解析名称（storyboard→画布新形态：帧自带 scriptData）', () => {
    const refs = resolvePropRefs({
      shot: { props_present: ['prop_001'] },
      scriptProps: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }],
      worldProps: WORLD_PROPS,
    });
    expect(refs).toEqual([
      { id: 'prop_001', name: '审讯桌', props_db_id: 9, reference_image: '' },
    ]);
  });

  test('scriptData 缺失时从分镜组道具池 / 世界道具池解析', () => {
    const refs = resolvePropRefs({
      shot: { props_present: ['prop_001', '10'] },
      scriptProps: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }],
      worldProps: WORLD_PROPS,
    });
    expect(refs.map(p => p.name).sort()).toEqual(['冷白顶灯', '审讯桌']);
  });

  test('props_present 是可读名称（旧数据）时直接展示', () => {
    const refs = resolvePropRefs({
      shot: { props_present: ['笔记本电脑'] },
      scriptProps: [],
      worldProps: [],
    });
    expect(refs).toEqual([
      { id: null, name: '笔记本电脑', props_db_id: null, reference_image: '' },
    ]);
  });

  test('内部 ID 解析不到道具池时不展示原始 ID', () => {
    const refs = resolvePropRefs({
      shot: { props_present: ['prop_042'] },
      scriptProps: [],
      worldProps: [],
    });
    expect(refs).toEqual([]);
  });

  test('3D 代码 makeProp 补充场景内道具，并与世界道具合并参考图', () => {
    const refs = resolvePropRefs({
      shot: {
        three_scene_world: "startScene('审讯室');\nmakeProp('冷白顶灯', 0, 2, {id: 'fixture_001', y: 4.6});",
        three_scene_code: "makeProp('档案袋', 0.6, 0.9, {id: 'prop_005'});",
      },
      scriptProps: [],
      worldProps: WORLD_PROPS,
    });
    expect(refs.map(p => p.name).sort()).toEqual(['冷白顶灯', '档案袋']);
    const lamp = refs.find(p => p.name === '冷白顶灯');
    expect(lamp).toMatchObject({ id: 10, props_db_id: 10, reference_image: '/files/prop10.jpg' });
    const bag = refs.find(p => p.name === '档案袋');
    expect(bag).toMatchObject({ id: null, name: '档案袋' });
  });

  test('shot.props 显式对象 + 同名去重合并', () => {
    const refs = resolvePropRefs({
      shot: {
        props: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }],
        props_present: ['prop_001'],
      },
      scriptProps: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }],
      worldProps: [],
    });
    expect(refs).toHaveLength(1);
    expect(refs[0]).toMatchObject({ name: '审讯桌', props_db_id: 9 });
  });
});

describe('mergePropRefs', () => {
  test('同名合并：空字段被补全，不同名都保留', () => {
    const merged = mergePropRefs(
      [{ id: 'prop_001', name: '审讯桌', props_db_id: null, reference_image: '' }],
      [{ id: 9, name: '审讯桌', props_db_id: 9, reference_image: '/p.jpg' },
       { id: null, name: '档案袋', props_db_id: null, reference_image: '' }],
    );
    expect(merged).toHaveLength(2);
    expect(merged[0]).toEqual({ id: 'prop_001', name: '审讯桌', props_db_id: 9, reference_image: '/p.jpg' });
  });
});

describe('缺陷复现场景（world3 审讯室 · 故事板→画布转换）', () => {
  test('场景与道具都能识别（转换帧已带 allLocationInfo + scriptData）', () => {
    const shot = {
      shot_id: 's001',
      db_location_id: 3,
      location_name: '审讯室',
      db_location_pic: '',
      allLocationInfo: [{ id: 3, name: '审讯室', pic: '' }],
      props_present: ['prop_001'],
      scriptData: { props: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }], characters: [] },
      three_scene_world: "startScene('审讯室');\nmakeStage('地面', 3.5, 4.0, 0, 0);",
    };
    const scene = resolveSceneRef({ shot, locations: WORLD_LOCATIONS });
    expect(scene).toEqual({ id: 3, name: '审讯室', pic: '/files/loc3.jpg' });
    const refs = resolvePropRefs({
      shot,
      scriptProps: shot.scriptData.props,
      worldProps: WORLD_PROPS,
    });
    expect(refs.map(p => p.name)).toContain('审讯桌');
  });

  test('存量画布（无附加字段）也能识别：名称兜底 + 3D 道具', () => {
    const shot = {
      db_location_id: 3,
      location_name: '审讯室',
      props_present: ['prop_001'],
      three_scene_world: "startScene('审讯室');\nmakeProp('冷白顶灯', 0, 2, {id: 'fixture_001'});",
      three_scene_code: "makeActor('苏敏', 0.85, 0.3);",
    };
    const scene = resolveSceneRef({ shot, locations: WORLD_LOCATIONS });
    expect(scene.name).toBe('审讯室');
    const refs = resolvePropRefs({
      shot,
      scriptProps: [{ id: 'prop_001', name: '审讯桌', props_db_id: 9 }],
      worldProps: WORLD_PROPS,
    });
    expect(refs.map(p => p.name).sort()).toEqual(['冷白顶灯', '审讯桌']);
  });
});
