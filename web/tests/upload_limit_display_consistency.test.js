import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// 前端显示值必须来自后端下发的「生效上限」（/api/system/server-config：
// min(动态配置 upload.max_*_size_mb, 安全硬上限)），不得再写死数字。
// 后端侧一致性由 tests/utils/test_upload_limit_unified.py 守护。

const root = path.resolve(import.meta.dirname, '../..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

describe('上传限制显示值与后端生效上限一致', () => {
  it('画布 events.js 统一读 server-config，不再读 /api/config/upload', () => {
    const src = read('web/js/events.js');
    expect(src).toContain("fetch('/api/system/server-config')");
    expect(src).not.toContain("fetch('/api/config/upload'");
  });

  it('画布 uploadConfig 兜底默认值与后端默认一致', () => {
    const src = read('web/js/events.js');
    const block = src.match(/let uploadConfig = \{([\s\S]*?)\};/);
    expect(block).toBeTruthy();
    expect(block[1]).toMatch(/max_image_size_mb:\s*10/);
    expect(block[1]).toMatch(/max_video_size_mb:\s*50/);
    expect(block[1]).toMatch(/max_audio_size_mb:\s*20/);
    expect(block[1]).toMatch(/max_video_duration_seconds:\s*30/);
  });

  it('画布音频预检不再写死 10MB', () => {
    const src = read('web/js/events.js');
    expect(src).not.toContain('const maxSize = 10 * 1024 * 1024');
    expect(src).toContain('uploadConfig.max_audio_size_mb');
  });

  it('剧本智能体音频预检不再写死 20MB', () => {
    const src = read('web/js/script_writer.js');
    expect(src).not.toContain('const maxSize = 20 * 1024 * 1024');
    expect(src).toContain('uploadAudioLimitMb');
    expect(src).toContain('data.max_audio_size_mb');
  });

  it('生视频页兜底默认值与后端默认一致（音频 20MB）', () => {
    const src = read('web/js/pages/image_to_video.js');
    const block = src.match(/mediaUploadLimits: \{([\s\S]*?)\},/);
    expect(block).toBeTruthy();
    expect(block[1]).toMatch(/image:\s*10/);
    expect(block[1]).toMatch(/video:\s*50/);
    expect(block[1]).toMatch(/audio:\s*20/);
    expect(block[1]).toMatch(/durationSeconds:\s*30/);
  });

  it('营销 Agent 对下发值做数值校验（不再用 truthy 判断）', () => {
    const src = read('web/js/marketing_agent.js');
    expect(src).toContain('applyLimit(cfg.data?.max_image_size_mb, maxImageSizeMB)');
    expect(src).toContain('applyLimit(cfg.data?.max_audio_size_mb, maxAudioSizeMB)');
    expect(src).not.toContain('if (cfg.data?.max_image_size_mb) {');
  });

  it('音频超限提示词典用占位符，不再硬编码数字（全部语言）', () => {
    const localesDir = path.join(root, 'web/i18n/locales');
    const locales = fs.readdirSync(localesDir)
      .filter((name) => fs.statSync(path.join(localesDir, name)).isDirectory());
    expect(locales.length).toBeGreaterThan(0);
    for (const locale of locales) {
      const dict = JSON.parse(read(`web/i18n/locales/${locale}/common.json`));
      expect(dict.legacy_8a41c869cf63, locale).toContain('{value0}');
      expect(dict.legacy_21ef041eecd6, locale).toContain('{value0}');
    }
  });

  it('生视频页同时读取音频生效上限', () => {
    const src = read('web/js/pages/image_to_video.js');
    expect(src).toContain('config.max_audio_size_mb');
  });

  it('营销灵感页不再写死 100MB，改读 server-config 生效值', () => {
    const src = read('web/js/marketing_inspiration.js');
    expect(src).not.toContain('100 * 1024 * 1024');
    expect(src).toContain("fetch('/api/system/server-config')");
    expect(src).toContain('mediaUploadLimits.video');
    expect(src).toContain('mediaUploadLimits.image');
  });

  it('画布角色参考音频裁剪提示读后端下发值，不再写死 20 秒', () => {
    const src = read('web/js/events.js');
    expect(src).not.toContain('const maxDuration = 20;');
    expect(src).toContain('uploadConfig.character_voice_max_duration');
    expect(src).not.toContain("typeof uploadConfig !== 'undefined'");
  });
});
