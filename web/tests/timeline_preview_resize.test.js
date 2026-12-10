/** 时间轴预览区宽度：随面板高度和画幅比例联动，同时限制最小/最大宽度。 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/timeline_tracks.js'), 'utf8');

const start = source.indexOf('function ttParseAspectRatio');
const end = source.indexOf('// 预览窗宽度跟随面板高度', start);
if (start < 0 || end < 0) throw new Error('preview width helpers not found');
const helperSrc = source.slice(start, end);

const load = () => {
  const factory = new Function(
    'TT_PREVIEW_MIN_W',
    'TT_PREVIEW_MAX_W',
    'TT_PREVIEW_MAX_VW',
    'window',
    `${helperSrc}\nreturn { ttParseAspectRatio, ttComputePreviewWidth };`,
  );
  return factory(140, 680, 0.46, { innerWidth: 1920 });
};

describe('ttComputePreviewWidth', () => {
  const { ttParseAspectRatio, ttComputePreviewWidth } = load();

  it('横屏 16:9：预览高度增加时宽度同步增加', () => {
    expect(ttComputePreviewWidth(260, '16:9', 1920)).toBe(462);
    expect(ttComputePreviewWidth(520, '16:9', 1920)).toBe(680);
  });

  it('竖屏 9:16：宽度按比例收窄，避免左右大黑边', () => {
    expect(ttComputePreviewWidth(260, '9:16', 1920)).toBe(146);
  });

  it('低高度时保留最小可用宽度', () => {
    expect(ttComputePreviewWidth(80, '9:16', 1920)).toBe(140);
  });

  it('宽面板/大高度也不超过 680px', () => {
    expect(ttComputePreviewWidth(1000, '16:9', 1920)).toBe(680);
  });

  it('小视口下按 46vw 限制，避免挤压轨道', () => {
    expect(ttComputePreviewWidth(500, '16:9', 1000)).toBe(460);
  });

  it('无法识别的比例回退 16:9', () => {
    expect(ttParseAspectRatio('bad-ratio')).toBeCloseTo(16 / 9, 5);
    expect(ttComputePreviewWidth(180, null, 1920)).toBe(320);
  });
});
