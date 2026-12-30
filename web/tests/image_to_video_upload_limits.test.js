import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/pages/image_to_video.js'), 'utf8');

function loadComponent(overrides = {}) {
    const sandbox = {
        console,
        alert: vi.fn(),
        ...overrides,
    };
    vm.createContext(sandbox);
    vm.runInContext(`${source}\nglobalThis.__imageToVideo = ImageToVideo;`, sandbox);
    return { component: sandbox.__imageToVideo, sandbox };
}

function methodContext(component, overrides = {}) {
    return {
        mediaUploadLimits: { image: 10, video: 50, audio: 50, durationSeconds: 30 },
        mediaItems: [],
        validateMediaFileSize: component.methods.validateMediaFileSize,
        ...overrides,
    };
}

describe('image_to_video 上传大小限制', () => {
    it.each([
        ['image', 10, '图片大小不能超过 10MB'],
        ['video', 50, '视频大小不能超过 50MB'],
        ['audio', 50, '音频大小不能超过 50MB'],
    ])('%s 超限时不上传且提示具体上限', async (type, limitMB, message) => {
        const { component, sandbox } = loadComponent();
        const context = methodContext(component);
        await component.methods.uploadAndAddMedia.call(
            context,
            { size: limitMB * 1024 * 1024 + 1 },
            type,
        );
        expect(context.mediaItems).toHaveLength(0);
        expect(sandbox.alert).toHaveBeenCalledWith(message);
    });

    it.each([
        ['image', 10],
        ['video', 50],
        ['audio', 50],
    ])('%s 恰好等于上限时允许上传', (type, limitMB) => {
        const { component, sandbox } = loadComponent();
        const context = methodContext(component);
        const valid = component.methods.validateMediaFileSize.call(
            context,
            { size: limitMB * 1024 * 1024 },
            type,
        );
        expect(valid).toBe(true);
        expect(sandbox.alert).not.toHaveBeenCalled();
    });

    it('独立参考图入口也拦截超限图片', () => {
        const { component, sandbox } = loadComponent();
        const context = {
            referenceFiles: [],
            validateMediaFileSize: component.methods.validateMediaFileSize,
            mediaUploadLimits: { image: 10 },
        };
        const event = {
            target: {
                files: [{ size: 10 * 1024 * 1024 + 1 }],
                value: 'selected',
            },
        };
        component.methods.onReferenceFile.call(context, event);
        expect(context.referenceFiles).toHaveLength(0);
        expect(event.target.value).toBe('');
        expect(sandbox.alert).toHaveBeenCalledWith('图片大小不能超过 10MB');
    });
});

describe('image_to_video 上传配置与错误提示', () => {
    it('从 server-config 读取图片、视频和时长上限', async () => {
        const axios = {
            get: vi.fn().mockResolvedValue({
                data: {
                    data: {
                        max_image_size_mb: 10,
                        max_video_size_mb: 50,
                        max_video_duration_seconds: 30,
                    },
                },
            }),
        };
        const { component } = loadComponent({ axios });
        const context = methodContext(component);
        await component.methods.fetchMediaUploadLimits.call(context);
        expect(context.mediaUploadLimits).toEqual({
            image: 10,
            video: 50,
            audio: 50,
            durationSeconds: 30,
        });
    });

    it('400 响应优先展示后端 message', async () => {
        class FakeFormData {
            append() {}
        }
        const axios = {
            post: vi.fn().mockRejectedValue({
                response: { data: { code: -1, message: '文件大小超过限制（50MB）' } },
                message: 'Request failed with status code 400',
            }),
        };
        const { component, sandbox } = loadComponent({
            axios,
            FormData: FakeFormData,
            localStorage: { getItem: vi.fn().mockReturnValue(null) },
        });
        const context = methodContext(component, { authToken: '' });
        await component.methods.uploadAndAddMedia.call(
            context,
            { size: 1024 },
            'video',
        );
        expect(sandbox.alert).toHaveBeenCalledWith('视频1 上传失败: 文件大小超过限制（50MB）');
    });

    it('时长验证携带认证信息并使用动态 30 秒配置', async () => {
        class FakeFormData {
            constructor() {
                this.values = {};
            }
            append(key, value) {
                this.values[key] = value;
            }
        }
        const axios = {
            post: vi.fn().mockResolvedValue({
                data: {
                    data: {
                        valid: true,
                        audio_duration: 5,
                        video_duration: 0,
                        max_duration: 30,
                    },
                },
            }),
        };
        const { component } = loadComponent({
            axios,
            FormData: FakeFormData,
            localStorage: {
                getItem: vi.fn(key => key === 'user_id' ? '1' : null),
            },
        });
        const context = {
            audioMediaItems: [{ fileUrl: '/upload/audio.mp3' }],
            videoMediaItems: [],
            mediaUploadLimits: { durationSeconds: 30 },
            mediaValidating: false,
            audioValidationError: '',
            videoValidationError: '',
            authToken: 'test-token',
        };
        const valid = await component.methods.validateMediaDuration.call(context);
        expect(valid).toBe(true);
        const [url, form, options] = axios.post.mock.calls[0];
        expect(url).toBe('/api/media/validate-duration?max_duration_seconds=30');
        expect(form.values.max_duration_seconds).toBe(30);
        expect(options.headers.Authorization).toBe('test-token');
        expect(options.headers['X-User-Id']).toBe('1');
        expect(source).not.toContain("form.append('max_duration_seconds', 15)");
    });
});
