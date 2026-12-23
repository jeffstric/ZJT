/**
 * 时间轴成品视频导出弹窗：仅保留底部「关闭」，且按钮真正关闭弹窗。
 * timeline.js 为纯 IIFE，切片加载导出函数以验证实际 DOM 事件。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const source = fs.readFileSync(
  path.resolve(import.meta.dirname, '../js/timeline.js'),
  'utf8',
);
const functionStart = source.indexOf('function exportTimelineToVideo()');
const functionEnd = source.indexOf('async function exportTimelineAssets()', functionStart);
const exportSource = source.slice(functionStart, functionEnd);

function createExporter() {
  const factory = new Function(
    'state',
    'showToast',
    'getTimelineTotalDuration',
    `${exportSource}; return exportTimelineToVideo;`,
  );
  return factory(
    { timeline: { clips: [{ duration: 57 }] }, ratio: '16:9' },
    vi.fn(),
    () => 57,
  );
}

describe('导出成品视频弹窗', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
  });

  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('只保留底部关闭按钮，点击后关闭并移除弹窗', () => {
    createExporter()();

    const dialog = document.querySelector('.modal.show');
    expect(dialog).not.toBeNull();
    expect(dialog.querySelector('.modal-close')).toBeNull();

    const closeButton = dialog.querySelector('#ttExportVideoCloseBtn');
    expect(closeButton).not.toBeNull();
    expect(closeButton.style.display).not.toBe('none');

    closeButton.click();
    expect(dialog.classList.contains('show')).toBe(false);

    vi.advanceTimersByTime(300);
    expect(document.body.contains(dialog)).toBe(false);
  });
});
