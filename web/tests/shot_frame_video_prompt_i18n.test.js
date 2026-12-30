// 分镜视频提示词文本的 i18n 兜底与存量脏数据自愈测试
//
// 背景：i18n 词典是异步加载的，早期版本在词典就绪前就用 t() 生成 videoPromptText，
// t() 回落成裸 key（如 video_prompt_scene）并随自动保存落库，刷新也不会自愈。
// 这里覆盖两道防线：生成期硬兜底（绝不产出裸 key）与恢复期自愈。

function createStubEl(id) {
  const el = document.createElement('div');
  el.id = id;
  el.classList = { add: () => {}, remove: () => {}, contains: () => false };
  el.setAttribute = () => {};
  el.removeAttribute = () => {};
  el.addEventListener = () => {};
  el.querySelector = () => null;
  el.querySelectorAll = () => [];
  el.appendChild = () => {};
  el.style = {};
  el.src = '';
  el.textContent = '';
  el.value = '';
  document.body.appendChild(el);
  globalThis[id] = el;
  return el;
}

const modalIds = [
  'videoModal', 'videoModalClose', 'videoModalPlayer',
  'imageModal', 'imageModalClose', 'imageModalImg',
  'shotGroupModal', 'shotGroupModalClose', 'shotGroupModalContent', 'shotGroupModalTitle', 'shotGroupModalEditBtn',
  'shotDetailModal', 'shotDetailModalClose', 'shotDetailModalContent', 'shotDetailModalTitle',
  'shotGroupEditModal', 'shotGroupEditModalContent', 'shotGroupEditModalClose', 'shotGroupEditSaveBtn', 'shotGroupEditCancelBtn',
  'locationModal', 'locationModalClose', 'locationWorldSelect', 'locationSearchInput'
];
modalIds.forEach(id => createStubEl(id));

globalThis.state = { nodes: [], connections: [], style: { name: '' }, ratio: '16:9', debugMode: false };
globalThis.canvasEl = { querySelector: () => null, getBoundingClientRect: () => ({ left: 0, top: 0, width: 1200, height: 800 }) };
globalThis.canvasContainer = { getBoundingClientRect: () => ({ left: 0, top: 0 }) };
globalThis.connectionsSvg = {};
globalThis.connDeleteBtn = { style: {} };
globalThis.getDriverStatusConfig = () => ({});
globalThis.showToast = () => {};
globalThis.safeAutoSave = () => {};
globalThis.renderAllConnections = () => {};
globalThis.getViewportNodePosition = () => ({ x: 100, y: 100 });
globalThis.findNearestAvailablePosition = (x, y) => ({ x, y });
globalThis.findPositionRightward = (x, y) => ({ x, y });
globalThis.bringNodeToFront = () => {};
globalThis.setSelected = () => {};
globalThis.removeNode = () => {};
globalThis.initNodeDrag = () => {};
globalThis.openVideoModal = () => {};
globalThis.addToTimeline = () => {};
globalThis.uploadFile = async () => '';
globalThis.proxyDownloadUrl = (url) => url;
globalThis.addDebugButtonToNode = () => {};
globalThis.getAudioDuration = async () => 5;
globalThis.addAudioToTimeline = () => {};
globalThis.proxyImageUrl = (url) => url;
globalThis.buildDownloadUrl = (url) => url;
globalThis.openImageModal = () => {};
globalThis.getAuthToken = () => '';
globalThis.getUserId = () => '';
globalThis.TaskConfig = { getTaskIdByKey: () => null, isLoaded: () => false, getModelOptionsForCategory: () => [] };
globalThis.escapeHtml = (v) => String(v || '');

const {
  convertVideoPromptToText,
  isRawI18nKeyPromptText,
  healShotFrameVideoPromptText
} = require('../js/nodes.js');

const SHOT = {
  duration: 4.342,
  location_name: '304室',
  shot_type: '中景',
  camera_movement: '固定',
  description: '镜头1：0~3.2S，【【苏晚】】把最后一箱〖〖纸箱〗〗放到门边的纸箱堆上',
  scene_detail: '中景：昏暗的房间里，【【苏晚】】半蹲在门边的纸箱堆旁'
};

const RAW_KEY_TEXT = [
  'video_prompt_duration',
  'video_prompt_scene',
  'video_prompt_shot_type',
  'video_prompt_camera_movement',
  'video_prompt_description',
  'video_prompt_scene_detail',
  ''
].join('\n');

afterEach(() => {
  delete globalThis.window.t;
});

describe('convertVideoPromptToText 硬兜底', () => {
  test('词典未加载（t 返回裸 key）时使用中文兜底，绝不产出裸 key', () => {
    // 模拟 i18n 词典未加载：t() 原样返回 key，且不做占位符替换
    globalThis.window.t = (key) => key;

    const text = convertVideoPromptToText(JSON.stringify(SHOT));

    expect(text).not.toContain('video_prompt_');
    expect(text).toContain('时长：4.342秒');
    expect(text).toContain('场景：304室');
    expect(text).toContain('镜头类型：中景');
    expect(text).toContain('运镜：固定');
    expect(text).toContain('视频提示词：镜头1');
    expect(text).toContain('场景细节：中景：昏暗的房间里');
  });

  test('词典已加载时优先使用词典文案', () => {
    globalThis.window.t = (key, params) => {
      const dict = {
        video_prompt_duration: '时长：{value}秒',
        video_prompt_scene: '场景：{value}',
        video_prompt_shot_type: '镜头类型：{value}',
        video_prompt_camera_movement: '运镜：{value}',
        video_prompt_description: '描述：{value}',
        video_prompt_scene_detail: '场景细节：{value}'
      };
      const tpl = dict[key];
      return tpl ? tpl.replace('{value}', params.value) : key;
    };

    const text = convertVideoPromptToText(JSON.stringify(SHOT));

    expect(text).toContain('描述：镜头1');
    expect(text).not.toContain('视频提示词：');
    expect(text).not.toContain('video_prompt_');
  });

  test('window.t 不存在时同样走兜底', () => {
    const text = convertVideoPromptToText(JSON.stringify(SHOT));
    expect(text).toContain('场景：304室');
    expect(text).not.toContain('video_prompt_');
  });

  test('非法 JSON 原样返回（不抛异常）', () => {
    expect(convertVideoPromptToText('not-json')).toBe('not-json');
  });
});

describe('isRawI18nKeyPromptText', () => {
  test('整段裸 key 判为脏数据', () => {
    expect(isRawI18nKeyPromptText(RAW_KEY_TEXT)).toBe(true);
    expect(isRawI18nKeyPromptText('video_prompt_scene')).toBe(true);
  });

  test('正常文本与用户编辑过的文本不判为脏数据', () => {
    expect(isRawI18nKeyPromptText('场景：304室\n描述：镜头1')).toBe(false);
    expect(isRawI18nKeyPromptText('video_prompt_scene 手动补充的说明')).toBe(false);
    expect(isRawI18nKeyPromptText('')).toBe(false);
    expect(isRawI18nKeyPromptText(null)).toBe(false);
  });
});

describe('healShotFrameVideoPromptText 存量自愈', () => {
  test('裸 key 文本用 shotJson 重新格式化', () => {
    const node = { type: 'shot_frame', data: { videoPromptText: RAW_KEY_TEXT, shotJson: SHOT } };

    expect(healShotFrameVideoPromptText(node)).toBe(true);
    expect(node.data.videoPromptText).not.toContain('video_prompt_');
    expect(node.data.videoPromptText).toContain('场景：304室');
    expect(node.data.videoPromptText).toContain('镜头类型：中景');
  });

  test('用户编辑过的提示词不被改动', () => {
    const edited = '场景：304室\n描述：我自己改过的提示词';
    const node = { type: 'shot_frame', data: { videoPromptText: edited, shotJson: SHOT } };

    expect(healShotFrameVideoPromptText(node)).toBe(false);
    expect(node.data.videoPromptText).toBe(edited);
  });

  test('缺少 shotJson 时保持原样', () => {
    const node = { type: 'shot_frame', data: { videoPromptText: RAW_KEY_TEXT } };

    expect(healShotFrameVideoPromptText(node)).toBe(false);
    expect(node.data.videoPromptText).toBe(RAW_KEY_TEXT);
  });

  test('自愈后再次调用不再重复修复（幂等）', () => {
    const node = { type: 'shot_frame', data: { videoPromptText: RAW_KEY_TEXT, shotJson: SHOT } };

    expect(healShotFrameVideoPromptText(node)).toBe(true);
    const healed = node.data.videoPromptText;
    expect(healShotFrameVideoPromptText(node)).toBe(false);
    expect(node.data.videoPromptText).toBe(healed);
  });
});
