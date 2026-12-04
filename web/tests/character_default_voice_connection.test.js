/**
 * 角色原有 default_voice 音色口 → 生视频参考音频连接回归测试。
 * 不新增重复音频出口，也不影响 develop 已有的 data.audios/char_audio 条目链路。
 */

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8');

describe('角色原音色口连接生视频', () => {
  it('拖动原 voice 口时同时探测 TTS 与生视频音频口，按距离选择', () => {
    const events = read('web/js/events.js');
    expect(events).toContain("fromNode && fromNode.type === 'character'");
    expect(events).toContain("findNearestConnectablePort(toX, toY, 'char_default_voice', 50)");
    expect(events).toContain("findNearestConnectablePort(mouseX, mouseY, 'char_default_voice', PROXIMITY_DIST)");
    expect(events).toContain("videoAudioPort.dist < voicePort.dist");
    // 仍保留 TTS 与已有角色音频条目分支
    expect(events).toContain("window.attachVoiceConnection(fromNode, voicePort)");
    expect(events).toContain("state.connecting.fromPort === 'char_audio'");
  });

  it('连接记录为 char_default_voice，复用原有 voice-output-port', () => {
    const events = read('web/js/events.js');
    const connectionBase = read('web/js/connection_base.js');
    expect(events).toContain("portType: 'char_default_voice'");
    expect(connectionBase).toContain("conn.portType === 'char_default_voice'");
    expect(connectionBase).toContain("return '.port.voice-output-port'");
  });

  it('仅注册到生视频多参考图音频口，不影响数字人等其他音频输入', () => {
    const src = read('web/js/image_to_video_node.js');
    expect(src).toContain("accepts: ['char_default_voice']");
    expect(src).toContain("(n.data.imageMode || 'first_last_frame') === 'multi_reference'");
  });

  it('生成时按连接实时读取 default_voice，并保留 char_audio 条目解析', () => {
    const src = read('web/js/image_to_video_node.js');
    expect(src).toContain("c.portType === 'char_default_voice'");
    expect(src).toContain('fromNode.data.default_voice');
    expect(src).toContain('resolveCharacterAudioUrl(fromNode, c.audioId)');
  });

  it('连线仍走既有 audioConnections 序列化与复制字段，无需数据迁移', () => {
    const workflow = read('web/js/workflow.js');
    const clipboard = read('web/js/canvas_clipboard.js');
    expect(workflow).toContain('audioConnections: state.audioConnections.map');
    expect(workflow).toContain('portType: c.portType');
    expect(clipboard).toContain('portType: c.portType');
    expect(clipboard).toContain('portType: cc.portType');
  });
});
