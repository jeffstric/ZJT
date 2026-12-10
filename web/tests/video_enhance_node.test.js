import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

const require = createRequire(import.meta.url);
const enhance = require('../js/video_enhance_node.js');
const root = path.resolve(import.meta.dirname, '../..');
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8');

describe('视频高清修复节点时长与输入校验', () => {
  it('与后端一致：向上取整、下限 4、超过 15 秒拒绝', () => {
    expect(enhance.resolveEnhanceDuration(3)).toEqual({ known: true, tier: 4, outOfRange: false });
    expect(enhance.resolveEnhanceDuration(7.1)).toEqual({ known: true, tier: 8, outOfRange: false });
    expect(enhance.resolveEnhanceDuration(15)).toEqual({ known: true, tier: 15, outOfRange: false });
    expect(enhance.resolveEnhanceDuration(15.1)).toEqual({ known: true, tier: 16, outOfRange: true });
    expect(enhance.resolveEnhanceDuration(null)).toEqual({ known: false, tier: null, outOfRange: false });
  });

  it('只接受已上传的 http(s)/站内视频地址', () => {
    expect(enhance.isUsableVideoUrl('/upload/a.mp4')).toBe(true);
    expect(enhance.isUsableVideoUrl('https://cdn.example.com/a.mp4')).toBe(true);
    expect(enhance.isUsableVideoUrl('blob:http://localhost/a')).toBe(false);
    expect(enhance.isUsableVideoUrl('data:video/mp4;base64,xxx')).toBe(false);
    expect(enhance.isUsableVideoUrl('')).toBe(false);
  });

  it('识别正向输入与反向输出连线，并排除已生成的结果节点', () => {
    const nodes = [{ id: 1, type: 'video' }, { id: 2, type: 'video' }];
    const incoming = { id: 11, from: 1, to: 9, portType: 'video-in' };
    const outgoing = { id: 12, from: 9, to: 1 };

    const direct = enhance.findVideoSourceConnection(9, null, [incoming], nodes);
    expect(direct.direction).toBe('incoming');
    expect(direct.node.id).toBe(1);

    const reverse = enhance.findVideoSourceConnection(9, null, [outgoing], nodes);
    expect(reverse.direction).toBe('outgoing');
    expect(reverse.connection.id).toBe(12);

    const excluded = enhance.findVideoSourceConnection(9, 1, [outgoing], nodes);
    expect(excluded).toBeNull();
  });

  it('提取后端校验错误明细', () => {
    expect(enhance.readErrorDetail({ detail: '时长超限' })).toBe('时长超限');
    expect(enhance.readErrorDetail({ detail: [{ msg: '参数非法' }] })).toBe('参数非法');
    expect(enhance.readErrorDetail({ message: '提交失败' })).toBe('提交失败');
  });
});

describe('视频高清修复画布接线', () => {
  it('视频菜单、脚本和样式均已接入', () => {
    const html = read('web/video_workflow.html');
    expect(html).toContain('id="menuAddVideoEnhance"');
    expect(html).toContain('id="menuAddVideoEnhanceText"');
    expect(html).toContain('updateVideoEnhanceMenuI18n');
    expect(html).toContain('/js/video_enhance_node.js');
    expect(html).toContain('/css/video_enhance_node.css');
  });

  it('菜单点击创建节点，并允许输出连接到视频节点', () => {
    const events = read('web/js/events.js');
    const videoNode = read('web/js/video_node.js');
    expect(events).toContain("getElementById('menuAddVideoEnhance')");
    expect(events).toContain('createVideoEnhanceNode()');
    expect(events).toContain("getElementById('menuAddVideoEnhanceText')");
    expect(events).toContain("translated !== 'video_enhance'");
    expect(events).toContain("window.ZJTi18n.on('locale-changed', window.updateVideoEnhanceMenuI18n)");
    expect(events).toContain("fromNode.type === 'video_enhance'");
    expect(videoNode).toContain("fromNode.type === 'video_enhance'");
  });

  it('节点注册到节点管理面板并使用视频缩略图', () => {
    const panel = read('web/js/node_asset_panel.js');
    expect(panel).toContain("video_enhance:  { labelKey: 'video_enhance'");
    expect(panel).toContain('video_enhance: 1');
  });

  it('提交走既有 /api/video-enhance，并轮询回填结果；重载可续轮询', () => {
    const src = read('web/js/video_enhance_node.js');
    expect(src).toContain("type: 'video_enhance'");
    expect(src).toContain("fetch('/api/video-enhance'");
    expect(src).toContain("formData.append('video_url', url)");
    expect(src).toContain("formData.append('params'");
    expect(src).toContain('pollVideoStatus(');
    expect(src).toContain('applyTaskResult');
    expect(src).toContain('registerNodeType(\'video_enhance\'');
    expect(src).toContain('createNodeWithDataFactory');
    expect(src).toContain('node.startResultPolling = startResultPolling');
    // 反向连线提交时自动纠正为视频 → 修复节点
    expect(src).toContain("sourceInfo.direction === 'outgoing'");
    expect(src).toContain('from: source.id');
    expect(src).toContain('to: node.id');
    // 动态节点文案直接走 textOf 中文兜底，避免旧语言包缺 key 时显示原始 key
    expect(src).not.toContain('data-i18n="video_enhance_');
  });
});
