/** 时间轴展开后，节点管理/失物找回入口必须跟随 minimap 上移，不能被面板覆盖。 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const css = fs.readFileSync(path.join(root, 'web/css/timeline_tracks.css'), 'utf8');
const js = fs.readFileSync(path.join(root, 'web/js/timeline_tracks.js'), 'utf8');

describe('timeline canvas entry offsets', () => {
  it('asset entries move above minimap with the expanded panel', () => {
    const match = css.match(/\.canvas-container\.timeline-visible \.minimap-asset-entry\s*\{([^}]*)\}/);
    expect(match).toBeTruthy();
    expect(match[1]).toContain('bottom: calc(var(--tt-panel-h, 340px) + 152px)');
  });

  it('panel max height reserves space for minimap and entry buttons', () => {
    const start = js.indexOf('function ttClampPanelHeight');
    const end = js.indexOf('function ttInitPanelHeight', start);
    const src = js.slice(start, end);
    const factory = new Function(
      'TT_PANEL_H_MIN',
      'window',
      `${src}\nreturn { ttClampPanelHeight };`,
    );
    const clamp = (height, innerHeight) => factory(200, { innerHeight }).ttClampPanelHeight(height);

    expect(clamp(900, 1080)).toBe(760);
    expect(clamp(900, 800)).toBe(480);
    expect(clamp(900, 500)).toBe(200);
  });
});
