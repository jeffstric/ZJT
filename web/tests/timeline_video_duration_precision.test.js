/**
 * 时间轴视频时长必须保留毫秒，禁止 Math.round 到整秒。
 * 整秒会把 2.4s/3.4s 等视频的尾部动作截掉，短分镜密集时尤其明显。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/timeline.js'), 'utf8');
const start = source.indexOf('function getVideoDuration(url)');
const end = source.indexOf('// 从时间轴移除片段', start);
const durationSrc = source.slice(start, end);

const loadDurationFn = (mediaDuration) => {
  class FakeVideo {
    constructor() {
      this.duration = mediaDuration;
      this.listeners = {};
    }

    addEventListener(event, callback) {
      this.listeners[event] = callback;
    }

    set src(value) {
      if (value) {
        queueMicrotask(() => this.listeners.loadedmetadata?.());
      }
    }
  }

  const document = { createElement: () => new FakeVideo() };
  const factory = new Function(
    'document',
    'proxyDownloadUrl',
    `${durationSrc}\nreturn getVideoDuration;`,
  );
  return factory(document, (url) => url);
};

describe('getVideoDuration：保留毫秒', () => {
  it.each([
    [4.376, 4.376],
    [2.4, 2.4],
    [5.04, 5.04],
  ])('源时长 %ss 返回 %ss，而不是整秒', async (raw, expected) => {
    const getVideoDuration = loadDurationFn(raw);
    await expect(getVideoDuration('https://cdn.example.com/v.mp4')).resolves.toBe(expected);
  });
});
