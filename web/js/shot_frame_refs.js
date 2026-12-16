/**
 * 分镜帧「场景 / 道具」引用解析（纯函数，供 shot_frame_node.js 与 vitest 使用）。
 *
 * 背景（2026-12-10 画布流缺陷）：故事板 → 画布转换的 shotJson 只带
 * db_location_id/location_name 与 props_present（ID 列表），不带
 * allLocationInfo / scriptData，前端初始化只认这两个附加字段，导致
 * 「场景 / 道具」标签识别不到对应的 3D 空间场景与场景内道具。
 *
 * 本模块提供与数据形态无关的兜底解析，优先级：
 * 场景：allLocationInfo → db_location_id/location_name（显式字段）→
 *       3D 布景世界 startScene('场景名') → 画面/视频提示词文本匹配世界场景名。
 * 道具：shot.props（显式对象）→ props_present（经剧本道具池 / 世界道具池
 *       把 ID 解析成名称）→ 3D 代码 makeProp('道具名')（场景内实际存在的道具）。
 *
 * ID 口径：数据库 ID（location.id / props.db_id）与脚本 ID（prop_001）可能
 * 同时出现，统一按字符串比较（sameId）；worldProps/worldLocations 的 id 是
 * 数据库 ID，scriptData.props 同时携带脚本 id 与 props_db_id。
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.ShotFrameRefs = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  /** 统一 ID 比较：数字 / 字符串 / 前后空白都归一后比较（空值永不相等）。 */
  function sameId(a, b) {
    if (a === null || a === undefined || b === null || b === undefined) return false;
    var x = String(a).trim();
    var y = String(b).trim();
    return x !== '' && x === y;
  }

  function normText(v) {
    if (v === null || v === undefined) return '';
    return String(v).trim();
  }

  /** 第一个非空值（保留原始类型，仅按文本判断是否为空）。 */
  function firstText() {
    for (var i = 0; i < arguments.length; i++) {
      var v = arguments[i];
      if (v !== null && v !== undefined && String(v).trim() !== '') return v;
    }
    return '';
  }

  /** 去掉 JS 行/块注释，避免注释里的 startScene/makeProp 被当成实体。 */
  function stripJsComments(code) {
    return String(code || '')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/\/\/[^\n\r]*/g, '');
  }

  /** 3D 代码 startScene('场景名') 的第一个场景名（无则空串）。 */
  function extractStartSceneName(code) {
    var cleaned = stripJsComments(code);
    // 前面不能是标识符字符（排除 my_startScene），允许成员调用 obj.startScene
    var re = /(?<![A-Za-z0-9_$])startScene\s*\(\s*(['"])([^'"]+)\1/g;
    var m = re.exec(cleaned);
    return m ? normText(m[2]) : '';
  }

  /** 3D 代码 makeProp('道具名', …) 的去重道具名列表（按出现顺序）。 */
  function extractMakePropNames(code) {
    var cleaned = stripJsComments(code);
    var re = /(?<![A-Za-z0-9_$])makeProp\s*\(\s*(['"])([^'"]+)\1/g;
    var names = [];
    var m;
    while ((m = re.exec(cleaned)) !== null) {
      var name = normText(m[2]);
      if (name && names.indexOf(name) === -1) names.push(name);
    }
    return names;
  }

  /** 内部 ID 形态（prop_001 / LOC_3 / 纯数字）——不宜直接当显示名。 */
  function looksLikeInternalId(key) {
    var v = normText(key);
    if (!v) return true;
    return /^(?:prop|char|loc|location|item|scene|role)[_-]?\d+$/i.test(v) || /^\d+$/.test(v);
  }

  function findLocation(locations, id, name) {
    var list = Array.isArray(locations) ? locations : [];
    var byId = null;
    for (var i = 0; i < list.length; i++) {
      if (sameId(list[i] && list[i].id, id)) { byId = list[i]; break; }
    }
    if (byId) return byId;
    if (!name) return null;
    for (var j = 0; j < list.length; j++) {
      if (list[j] && list[j].name === name) return list[j];
    }
    return null;
  }

  function locationPic(loc) {
    if (!loc) return '';
    return firstText(loc.reference_image, loc.pic, loc.image_url, loc.cover_image);
  }

  function locationRef(loc, fallbackName) {
    return {
      id: loc ? loc.id : null,
      name: (loc && loc.name) || fallbackName || '',
      pic: locationPic(loc),
    };
  }

  /**
   * 解析分镜的场景引用。返回 {id, name, pic} 或 null（完全无法识别时）。
   *
   * @param {Object} params.shot        shotJson（含历史附加字段）
   * @param {Array}  params.locations   state.worldLocations（世界场景资产）
   */
  function resolveSceneRef(params) {
    params = params || {};
    var shot = params.shot || {};
    var locations = Array.isArray(params.locations) ? params.locations : [];

    // 1) allLocationInfo（剧本拆分链路注入的最权威来源）
    var all = shot.allLocationInfo;
    var candidates = Array.isArray(all) ? all : (all && typeof all === 'object' ? [all] : []);
    for (var i = 0; i < candidates.length; i++) {
      var c = candidates[i];
      if (!c) continue;
      var cName = normText(c.name);
      var cId = normText(c.id);
      if (!cName && !cId) continue;
      var world = findLocation(locations, c.id, cName);
      return {
        id: (world && world.id != null) ? world.id : (c.id || null),
        name: (world && world.name) || cName,
        pic: locationPic(world) || normText(c.pic) || normText(shot.db_location_pic),
      };
    }

    // 2) 显式字段：故事板 → 画布转换只带 db_location_id / location_name
    var locObj = (shot.location && typeof shot.location === 'object') ? shot.location : {};
    var rawName = firstText(shot.location_name, locObj.name,
      typeof shot.location === 'string' ? shot.location : '', shot.db_location_name);
    var rawId = firstText(shot.db_location_id, shot.location_db_id, locObj.id,
      locObj.location_db_id, shot.location_id);
    if (rawName || rawId) {
      var world2 = findLocation(locations, rawId, rawName);
      if (world2) {
        return locationRef(world2, rawName);
      }
      if (rawName) {
        return {
          id: rawId || null,
          name: rawName,
          pic: normText(shot.db_location_pic) || locationPic(locObj),
        };
      }
    }

    // 3) 3D 布景世界 / 分镜代码的 startScene('场景名')
    var sceneName = extractStartSceneName(shot.three_scene_world)
      || extractStartSceneName(shot.three_scene_code);
    if (sceneName) {
      var world3 = findLocation(locations, null, sceneName);
      return locationRef(world3, sceneName);
    }

    // 4) 画面/视频提示词文本中匹配世界场景名（取最长命中，避免短名误配）
    var text = [
      shot.description, shot.scene_detail, shot.opening_frame_description,
      shot.videoPromptText, shot.video_prompt, shot.scene_desc,
    ].map(normText).filter(Boolean).join('\n');
    if (text) {
      var hits = [];
      for (var k = 0; k < locations.length; k++) {
        var l = locations[k];
        if (l && l.name && normText(l.name).length >= 2 && text.indexOf(l.name) !== -1) {
          hits.push(l);
        }
      }
      if (hits.length) {
        hits.sort(function (a, b) { return String(b.name).length - String(a.name).length; });
        return locationRef(hits[0], hits[0].name);
      }
    }
    return null;
  }

  /** 剧本/世界道具池中按脚本 id、db id 或名称查找。 */
  function findPropInList(list, key) {
    var arr = Array.isArray(list) ? list : [];
    if (!normText(key)) return null;
    for (var i = 0; i < arr.length; i++) {
      var p = arr[i] || {};
      if (sameId(p.id, key) || sameId(p.props_db_id, key) || sameId(p.db_id, key)) return p;
    }
    for (var j = 0; j < arr.length; j++) {
      if (arr[j] && arr[j].name === key) return arr[j];
    }
    return null;
  }

  /**
   * 归一成 refProp：{id, name, props_db_id, reference_image}。
   * source: 'script'（scriptData.props，id 是脚本 id）| 'world'（worldProps，id 是 db id）| 'raw'
   */
  function toPropRef(p, source) {
    p = p || {};
    var dbId = firstText(p.props_db_id, p.db_id, source === 'world' ? p.id : '');
    var ref = {
      id: p.id !== undefined && p.id !== null ? p.id : (dbId || null),
      name: normText(p.name),
      props_db_id: dbId || null,
      reference_image: normText(p.reference_image) || normText(p.pic),
    };
    if (source === 'world' && !ref.id) ref.id = dbId || null;
    return ref;
  }

  /** 按 name 合并多条 refProp 列表：保留已有项，空字段被后续同名项补全。 */
  function mergePropRefs() {
    var out = [];
    var byName = {};
    for (var i = 0; i < arguments.length; i++) {
      var list = Array.isArray(arguments[i]) ? arguments[i] : [];
      for (var j = 0; j < list.length; j++) {
        var p = list[j];
        if (!p || !normText(p.name)) continue;
        var existing = byName[p.name];
        if (!existing) {
          existing = {
            id: p.id !== undefined && p.id !== null ? p.id : null,
            name: p.name,
            props_db_id: p.props_db_id || null,
            reference_image: p.reference_image || '',
          };
          byName[p.name] = existing;
          out.push(existing);
        } else {
          if (existing.props_db_id === null && p.props_db_id !== null && p.props_db_id !== undefined) {
            existing.props_db_id = p.props_db_id;
          }
          if (existing.id === null && p.id !== null && p.id !== undefined) {
            existing.id = p.id;
          }
          if (!existing.reference_image && p.reference_image) {
            existing.reference_image = p.reference_image;
          }
        }
      }
    }
    return out;
  }

  /**
   * 解析分镜的道具引用列表。
   *
   * @param {Object} params.shot        shotJson
   * @param {Array}  params.scriptProps 剧本道具池（shotJson.scriptData.props ∪ 分镜组）
   * @param {Array}  params.worldProps  state.worldProps（世界道具资产）
   */
  function resolvePropRefs(params) {
    params = params || {};
    var shot = params.shot || {};
    var scriptProps = Array.isArray(params.scriptProps) ? params.scriptProps : [];
    var worldProps = Array.isArray(params.worldProps) ? params.worldProps : [];

    var refs = [];

    // 1) shot.props 显式对象（历史工作流 / 用户在分镜组手动添加）
    var explicit = Array.isArray(shot.props) ? shot.props : [];
    for (var i = 0; i < explicit.length; i++) {
      var ep = explicit[i];
      if (typeof ep === 'string') {
        refs.push({ id: null, name: normText(ep), props_db_id: null, reference_image: '' });
      } else if (ep) {
        var key = firstText(ep.id, ep.props_db_id, ep.name);
        var scriptHit = findPropInList(scriptProps, key);
        var worldHit = scriptHit ? null : findPropInList(worldProps, key);
        var hit = scriptHit || worldHit || ep;
        refs.push(toPropRef(hit, scriptHit ? 'script' : (worldHit ? 'world' : 'raw')));
      }
    }

    // 2) props_present：可见性真源（脚本 id 列表），经道具池解析出名称
    var present = Array.isArray(shot.props_present) ? shot.props_present : [];
    for (var k = 0; k < present.length; k++) {
      var pid = normText(present[k]);
      if (!pid) continue;
      var sp = findPropInList(scriptProps, pid);
      var wp = sp ? null : findPropInList(worldProps, pid);
      var chosen = sp || wp;
      if (chosen) {
        refs.push(toPropRef(chosen, sp ? 'script' : 'world'));
      } else if (!looksLikeInternalId(pid)) {
        // props_present 里直接写道具名（旧数据形态）
        refs.push({ id: null, name: pid, props_db_id: null, reference_image: '' });
      }
    }

    // 3) 3D 代码 makeProp('道具名')：场景内实际存在的道具（布景世界 + 分镜增量）
    var codeNames = extractMakePropNames(shot.three_scene_world)
      .concat(extractMakePropNames(shot.three_scene_code));
    for (var n = 0; n < codeNames.length; n++) {
      var name = codeNames[n];
      var scriptHit2 = findPropInList(scriptProps, name);
      var worldHit2 = scriptHit2 ? null : findPropInList(worldProps, name);
      var byName = scriptHit2 || worldHit2;
      refs.push(byName ? toPropRef(byName, scriptHit2 ? 'script' : 'world')
        : { id: null, name: name, props_db_id: null, reference_image: '' });
    }

    return mergePropRefs(refs);
  }

  return {
    sameId: sameId,
    extractStartSceneName: extractStartSceneName,
    extractMakePropNames: extractMakePropNames,
    resolveSceneRef: resolveSceneRef,
    resolvePropRefs: resolvePropRefs,
    mergePropRefs: mergePropRefs,
    looksLikeInternalId: looksLikeInternalId,
  };
});
