import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');
const zh = JSON.parse(fs.readFileSync(path.join(root, 'web/i18n/locales/zh-CN/marketing_agent.json'), 'utf8'));
const en = JSON.parse(fs.readFileSync(path.join(root, 'web/i18n/locales/en/marketing_agent.json'), 'utf8'));

describe('marketing_agent 统一上传入口', () => {
    it('拖拽上传复用 processSelectedFiles', () => {
        const start = source.indexOf('function handleDrop(e)');
        const end = source.indexOf('const PASTE_IMAGE_EXTENSIONS', start);
        const block = source.slice(start, end);
        expect(start).toBeGreaterThanOrEqual(0);
        expect(block).toContain('processSelectedFiles(e.dataTransfer.files)');
        expect(block).not.toContain('file.size');
        expect(block).not.toContain('uploadAgentImage');
    });

    it('独立参考图入口执行动态图片大小校验', () => {
        const start = source.indexOf('function handleReferenceFileChange(e)');
        const end = source.indexOf('function removeReferenceImage', start);
        const block = source.slice(start, end);
        expect(block).toContain('f.size > maxImageSizeMB.value * 1024 * 1024');
        expect(block).toContain("window.t('file_too_large', { name: f.name, size: maxImageSizeMB.value })");
    });
});

describe('marketing_agent 动态上传限制', () => {
    it('视频和时长默认值与服务端配置一致', () => {
        expect(source).toContain('const maxVideoSizeMB = ref(50)');
        expect(source).toContain('const maxVideoDurationSeconds = ref(30)');
    });

    it('音频大小从 server-config 读取并用于所有校验', () => {
        expect(source).toContain('const maxAudioSizeMB = ref(20)');
        expect(source).toContain('applyLimit(cfg.data?.max_audio_size_mb, maxAudioSizeMB)');
        expect(source.match(/file\.size > maxAudioSizeMB\.value \* 1024 \* 1024/g)).toHaveLength(2);
        expect(source).not.toContain('file.size > 20 * 1024 * 1024');
        expect(source).toContain('maxAudioSizeMB,');
    });

    it.each([zh, en])('音频提示使用动态大小参数', (locale) => {
        expect(locale.audio_size_limit).toContain('{size}');
        expect(locale.audio_file_too_large).toContain('{size}');
        expect(locale.audio_size_limit).not.toContain('20MB');
        expect(locale.audio_file_too_large).not.toContain('20MB');
    });

    it('视频后端错误优先透传具体原因', () => {
        expect(source).toContain("showError(data.error || window.t('video_upload_failed_retry'))");
    });
});
