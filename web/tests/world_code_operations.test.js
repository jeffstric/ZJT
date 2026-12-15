/**
 * location 布景世界对话调整：applyWorldOperations 测试。
 *
 * 守护点：makeStage 改的是 width/depth 之后的 x/z（第 4/5 个参数），
 * makeProp 改第 2/3 个参数；按 options.id || 首参精确匹配；删除多行 build
 * 调用时不留下残缺代码；新增 stage/prop 语句插在 setAnchor 双锚点之前；
 * 任何操作都不重写/删除锚点与无关对象；找不到目标时跳过而不是猜一个对象。
 */
import { describe, expect, it } from 'vitest';

import {
  applyWorldOperations,
  findDeleteGroupRelations,
} from '../js/storyboard/three_scene_code_edit.js';

const ANCHORS = [
  "setAnchor('default', 0, 1.6, -4, 0, 1.2, 0, 45);",
  "setAnchor('opposite', 0, 1.6, 4, 0, 1.2, 0, 45);",
].join('\n');

const WORLD = [
  "startScene('咖啡店');",
  "makeStage('地面', 8, 6, 0, 0, {h: 0.06, y: 0, color: 0x888888});",
  "makeStage('左墙', 0.2, 6, -4, 0, {h: 3.2});",
  "makeProp('咖啡桌', 1.2, 0.5, {id: 'fixture_table', y: 0.4, build: (holder) => {",
  "  const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 0.08, 0.6), new THREE.MeshLambertMaterial());",
  "  holder.add(mesh);",
  "}});",
  "makeProp('纸箱', -2, 1.5, {id: 'fixture_box_1', y: 0.2, shape: 'box'});",
  ANCHORS,
].join('\n');

describe('applyWorldOperations - move', () => {
  it('移动 makeStage：改写 x/z，保留宽深与 h/color 等 options', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'move', kind: 'stage', target: '左墙', x: -3.5, z: 0.8 },
    ]);
    expect(result.applied).toHaveLength(1);
    expect(result.code).toContain(
      "makeStage('左墙', 0.2, 6, -3.5, 0.8, {h: 3.2});",
    );
    expect(result.code).toContain("makeStage('地面', 8, 6, 0, 0");
    expect(result.code).toContain("setAnchor('default'");
  });

  it('按 options.id 移动 prop，并 upsert y，完整保留 build 外形函数', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'move', kind: 'prop', target: 'fixture_table', x: 2.4, z: -0.6, y: 0.55 },
    ]);
    expect(result.applied).toHaveLength(1);
    expect(result.code).toContain("makeProp('咖啡桌', 2.4, -0.6,");
    expect(result.code).toMatch(/id: 'fixture_table', y: 0.55/);
    expect(result.code).toContain('new THREE.BoxGeometry(1, 0.08, 0.6)');
  });

  it('只给 y 时保持原 x/z', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'move', kind: 'prop', target: '纸箱', x: -2, z: 1.5, y: 0.8 },
    ]);
    expect(result.code).toContain("makeProp('纸箱', -2, 1.5, {id: 'fixture_box_1', y: 0.8, shape: 'box'});");
  });

  it('目标不存在时跳过且代码不变', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'move', kind: 'prop', target: '不存在的桌子', x: 9, z: 9 },
    ]);
    expect(result.applied).toHaveLength(0);
    expect(result.skipped).toHaveLength(1);
    expect(result.code).toBe(WORLD);
  });
});

describe('applyWorldOperations - delete', () => {
  it('删除多行 build 的 makeProp 时整条语句移除，不留下残缺括号', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'delete', kind: 'prop', target: 'fixture_table' },
    ]);
    expect(result.applied).toHaveLength(1);
    expect(result.code).not.toContain('咖啡桌');
    expect(result.code).not.toContain('BoxGeometry(1, 0.08, 0.6)');
    // 其他物件与双锚点保留
    expect(result.code).toContain("makeProp('纸箱'");
    expect(result.code).toContain("setAnchor('default'");
    expect(result.code).toContain("setAnchor('opposite'");
    expect(() => new Function(result.code.replace(/setAnchor\([^;]*\);?/g, ''))).not.toThrow();
  });

  it('删除 stage 独占行', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'delete', kind: 'stage', target: '左墙' },
    ]);
    expect(result.code).not.toContain("makeStage('左墙'");
    expect(result.code).toContain("makeStage('地面'");
  });
});

describe('applyWorldOperations - add', () => {
  it('新增 stage：参数化盒体插在 setAnchor 之前', () => {
    const result = applyWorldOperations(WORLD, [
      {
        action: 'add', kind: 'stage', name: '台阶',
        x: 0, z: 3, width: 4, depth: 1.2, h: 0.18, y: 0,
      },
    ]);
    expect(result.applied).toHaveLength(1);
    const addIndex = result.code.indexOf("makeStage('台阶'");
    const anchorIndex = result.code.indexOf("setAnchor('default'");
    expect(addIndex).toBeGreaterThan(-1);
    expect(addIndex).toBeLessThan(anchorIndex);
    expect(result.code).toContain(
      "makeStage('台阶', 4, 1.2, 0, 3, {h: 0.18, y: 0});",
    );
  });

  it('新增 prop：缺省 id 自动分配不冲突的 fixture_chat_N', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'add', kind: 'prop', name: '绿植', x: 3, z: 2, y: 0.4, shape: 'sphere' },
    ]);
    expect(result.code).toContain("makeProp('绿植', 3, 2, {id: 'fixture_chat_1', y: 0.4, shape: 'sphere'});");
  });

  it('已有 fixture_chat_1 时递增，且名称中的单引号被转义', () => {
    const code = "makeProp('旧', 0, 0, {id: 'fixture_chat_1'});";
    const result = applyWorldOperations(code, [
      { action: 'add', kind: 'prop', name: '顾客\'s 箱子', x: 1, z: 1 },
    ]);
    expect(result.code).toContain("id: 'fixture_chat_2'");
    expect(result.code).toContain("顾客\\'s 箱子");
    expect(result.code).toContain("shape: 'box'");
  });

  it('没有锚点时新增 prop 追加到末尾', () => {
    const code = "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);";
    const result = applyWorldOperations(code, [
      { action: 'add', kind: 'prop', name: '纸箱', x: 1, z: 1 },
    ]);
    expect(result.code.endsWith(
      "makeProp('纸箱', 1, 1, {id: 'fixture_chat_1', y: 0.3, shape: 'box'});\n",
    )).toBe(true);
  });
});

describe('applyWorldOperations - 桌椅成组联动', () => {
  const FURNITURE = [
    "makeStage('黑色折叠桌', 1.1, 0.7, 0, 1.2, {h: 0.72, y: 0});",
    "makeStage('折叠椅左', 0.5, 0.5, -0.95, 1.2, {h: 0.45, y: 0});",
    "makeStage('折叠椅右', 0.5, 0.5, 0.95, 1.2, {h: 0.45, y: 0});",
    "makeStage('行道树', 0.35, 0.35, -2.2, 2.2, {h: 4.5, y: 0});",
  ].join('\n');

  it('桌子左移时两把紧邻椅子按相同 dx 联动，其他物不动', () => {
    const result = applyWorldOperations(FURNITURE, [
      { action: 'move', kind: 'stage', target: '黑色折叠桌', x: -0.8, z: 1.2, y: 0 },
    ]);
    expect(result.code).toContain("makeStage('黑色折叠桌', 1.1, 0.7, -0.8, 1.2");
    expect(result.code).toContain("makeStage('折叠椅左', 0.5, 0.5, -1.75, 1.2");
    expect(result.code).toContain("makeStage('折叠椅右', 0.5, 0.5, 0.15, 1.2");
    expect(result.code).toContain("makeStage('行道树', 0.35, 0.35, -2.2, 2.2");
    const linked = result.applied.filter((item) => item.linked);
    expect(linked.map((item) => item.name)).toEqual(['折叠椅左', '折叠椅右']);
    expect(result.applied[0].from).toEqual({ x: 0, z: 1.2 });
    expect(result.applied[0].to).toEqual({ x: -0.8, z: 1.2 });
  });

  it('移动非桌子对象不联动旁边的椅子', () => {
    const result = applyWorldOperations(FURNITURE, [
      { action: 'move', kind: 'stage', target: '行道树', x: -2, z: 2.2 },
    ]);
    expect(result.applied).toHaveLength(1);
    expect(result.applied[0].linked).toBe(false);
    expect(result.code).toContain("makeStage('折叠椅左', 0.5, 0.5, -0.95, 1.2");
    expect(result.code).toContain("makeStage('折叠椅右', 0.5, 0.5, 0.95, 1.2");
  });

  it('距离较远的椅子不联动', () => {
    const code = FURNITURE.replace(
      "makeStage('折叠椅右', 0.5, 0.5, 0.95, 1.2",
      "makeStage('折叠椅右', 0.5, 0.5, 2.5, 1.2",
    );
    const result = applyWorldOperations(code, [
      { action: 'move', kind: 'stage', target: '黑色折叠桌', x: -0.8, z: 1.2 },
    ]);
    const linked = result.applied.filter((item) => item.linked);
    expect(linked.map((item) => item.name)).toEqual(['折叠椅左']);
    expect(result.code).toContain("makeStage('折叠椅右', 0.5, 0.5, 2.5, 1.2");
  });

  it('明确移动单把椅子时不带动桌子和另一把椅子', () => {
    const result = applyWorldOperations(FURNITURE, [
      { action: 'move', kind: 'stage', target: '折叠椅左', x: -1.2, z: 1.2 },
    ]);
    expect(result.applied).toHaveLength(1);
    expect(result.code).toContain("makeStage('黑色折叠桌', 1.1, 0.7, 0, 1.2");
    expect(result.code).toContain("makeStage('折叠椅左', 0.5, 0.5, -1.2, 1.2");
    expect(result.code).toContain("makeStage('折叠椅右', 0.5, 0.5, 0.95, 1.2");
  });
});

describe('findDeleteGroupRelations（删除前二次确认）', () => {
  const code = [
    "makeStage('黑色折叠桌', 1.1, 0.7, 0, 1.2, {h: 0.72, y: 0});",
    "makeStage('折叠椅左', 0.5, 0.5, -0.95, 1.2, {h: 0.45, y: 0});",
    "makeStage('折叠椅右', 0.5, 0.5, 0.95, 1.2, {h: 0.45, y: 0});",
    "makeStage('行道树', 0.35, 0.35, -2.2, 2.2, {h: 4.5, y: 0});",
  ].join('\n');

  it('删除桌子时列出邻近椅凳（供确认文案提示“会保留”）', () => {
    const relations = findDeleteGroupRelations(code, [
      { action: 'delete', kind: 'stage', target: '黑色折叠桌' },
    ]);
    expect(relations).toHaveLength(1);
    expect(relations[0].name).toBe('黑色折叠桌');
    expect(relations[0].related.map((item) => item.name)).toEqual(['折叠椅左', '折叠椅右']);
  });

  it('删除椅子时列出邻近桌子', () => {
    const relations = findDeleteGroupRelations(code, [
      { action: 'delete', kind: 'stage', target: '折叠椅左' },
    ]);
    expect(relations).toHaveLength(1);
    expect(relations[0].related.map((item) => item.name)).toEqual(['黑色折叠桌']);
  });

  it('删除非桌椅对象也返回删除项（related 为空），供 UI 统一二次确认', () => {
    const relations = findDeleteGroupRelations(code, [
      { action: 'delete', kind: 'stage', target: '行道树' },
    ]);
    expect(relations).toHaveLength(1);
    expect(relations[0].name).toBe('行道树');
    expect(relations[0].related).toEqual([]);
  });
});

describe('applyWorldOperations - 批量', () => {
  it('按顺序执行移动、新增、删除，并汇总 applied/skipped', () => {
    const result = applyWorldOperations(WORLD, [
      { action: 'move', kind: 'prop', target: 'fixture_box_1', x: -1, z: 0 },
      { action: 'add', kind: 'prop', name: '盆栽', x: 0, z: 2.8, shape: 'sphere' },
      { action: 'delete', kind: 'stage', target: '左墙' },
      { action: 'delete', kind: 'prop', target: '不存在' },
    ]);
    expect(result.applied.map((item) => item.action)).toEqual(['move', 'add', 'delete']);
    expect(result.skipped).toHaveLength(1);
    expect(result.code).toContain("makeProp('纸箱', -1, 0");
    expect(result.code).toContain("makeProp('盆栽'");
    expect(result.code).not.toContain("makeStage('左墙'");
  });
});
