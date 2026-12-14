import { beforeEach, describe, expect, it } from 'vitest';

import state, {
  currentVideoFrameUrls,
  syncVideoMediaFromScene,
} from '../js/storyboard/state.js';

describe('故事板首尾帧提交槽位', () => {
  beforeEach(() => {
    state.videoImageMode = 'first_last_frame';
    state.videoMediaItems = [];
    state.videoFirstFrameDismissedSceneId = null;
    state.videoLastFrameDismissedSceneId = null;
  });

  it('保留尚未写回分镜资产的用户上传首帧', () => {
    state.videoMediaItems = [{
      id: 'upload-first',
      role: 'first_frame',
      source: 'upload',
      url: '/upload/storyboard/pic/uploaded-first.png',
      thumbnailUrl: '/upload/storyboard/pic/uploaded-first.png',
      uploading: false,
    }];

    syncVideoMediaFromScene({
      id: 8,
      firstFrameUrl: '',
      lastFrameUrl: '',
    }, { resetUploads: false });

    const frames = currentVideoFrameUrls();
    expect(frames.frame_first_url).toContain('/upload/storyboard/pic/uploaded-first.png');
    expect(state.videoMediaItems.find(item => item.role === 'first_frame')?.source).toBe('upload');
  });

  it('同步分镜首尾帧，并在用户移除首帧后保持空槽', () => {
    const scene = {
      id: 8,
      firstFrameUrl: '/upload/storyboard/pic/scene-first.png',
      lastFrameUrl: '/upload/storyboard/pic/scene-last.png',
    };
    syncVideoMediaFromScene(scene, { resetUploads: false });
    expect(currentVideoFrameUrls().frame_first_url).toContain('scene-first.png');
    expect(currentVideoFrameUrls().frame_last_url).toContain('scene-last.png');

    state.videoFirstFrameDismissedSceneId = 8;
    syncVideoMediaFromScene(scene, { resetUploads: false });
    const frames = currentVideoFrameUrls();
    expect(frames.frame_first_url).toBe('');
    expect(frames.frame_last_url).toContain('scene-last.png');
  });
});
