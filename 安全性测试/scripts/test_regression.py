# -*- coding: utf-8 -*-
"""回归测试：九项安全修复涉及接口的正常路径不受影响。"""
import io
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, CaseRecorder, auth, db

ENV = json.loads((Path(__file__).parent.parent / "results" / "env.json").read_text(encoding="utf-8"))
AT, VT = ENV["attacker"], ENV["victim"]
WORLD_ID, CHAR_ID = ENV["world_id"], ENV["character_id"]
CHAR_NAME = f"sec-victim-character-{ENV['victim_project_id'].split('-')[-1]}" if False else None
rec = CaseRecorder()
S = requests.Session()

MP3_OK = b"ID3\x04\x00\x00\x00\x00\x00\x3f" + b"\xff\xfb\x90\x00" * 256
WAV_OK = b"RIFF" + (36 + 800).to_bytes(4, "little") + b"WAVEfmt " + b"\x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x80\x3e\x00\x00\x02\x00\x10\x00data" + b"\x00\x00" * 400


def audio_post(files=None, data=None, token=None):
    d = {"text": "回归测试音频", "user_id": data.pop("user_id", None) if data else None,
         "auth_token": token}
    if data:
        d.update(data)
    return S.post(f"{BASE}/api/audio-generate", files=files, data=d,
                  headers={"Authorization": f"Bearer {token}"}, timeout=60)


print("=== 回归：上传/下载正常路径 ===")
# R1 合法 mp3 multipart 上传 → 提交成功
r = audio_post(files={"ref_audio": ("ref.mp3", MP3_OK, "audio/mpeg")}, token=AT["token"], data={"user_id": AT["id"]})
rec.add("R1", "回归", "合法mp3上传", "200 submitted", r.status_code,
        r.status_code == 200 and r.json().get("status") == "submitted", r.text[:120])
# R2 站内相对路径 /voice_presets/preset_001.mp3 → 本地复制成功
r = audio_post(data={"user_id": AT["id"], "ref_audio_url": "/voice_presets/preset_001.mp3"}, token=AT["token"])
rec.add("R2", "回归", "站内相对路径音色样例", "200 submitted", r.status_code,
        r.status_code == 200 and r.json().get("status") == "submitted", r.text[:160])
# R3 emo_ref_audio 合法 wav
r = audio_post(files={"emo_ref_audio": ("emo.wav", WAV_OK, "audio/wav")}, token=AT["token"], data={"user_id": AT["id"]})
rec.add("R3", "回归", "合法wav情感参考", "200 submitted", r.status_code,
        r.status_code == 200 and r.json().get("status") == "submitted", r.text[:120])
# R4 外部 URL 透传（不受服务端下载影响）
r = audio_post(data={"user_id": AT["id"], "ref_audio_url": "https://allowed.example.com/voice/a.mp3"}, token=AT["token"])
rec.add("R4", "回归", "外部URL透传", "200 submitted", r.status_code,
        r.status_code == 200 and r.json().get("status") == "submitted", r.text[:120])

print("=== 回归：资产家族正常路径（受害者本人）===")
VH = auth(VT["token"], VT["id"])
# R5 受害者列本人角色
r = S.get(f"{BASE}/api/characters", params={"world_id": WORLD_ID}, headers=VH, timeout=20)
ok = r.status_code == 200 and any(c.get("id") == CHAR_ID for c in r.json().get("data", {}).get("data", []))
rec.add("R5", "回归", "本人列角色", "200 含本人角色", r.status_code, ok, r.text[:120])
# R6 本人角色明细
r = S.get(f"{BASE}/api/characters/{CHAR_ID}", headers=VH, timeout=20)
rec.add("R6", "回归", "本人角色明细", "200", r.status_code, r.status_code == 200, r.text[:100])
# R7 character/search 本人精确搜索（先查名字）
conn = db()
with conn.cursor() as cur:
    cur.execute("SELECT name FROM `character` WHERE id=%s", (CHAR_ID,))
    char_name = cur.fetchone()["name"]
conn.close()
r = S.get(f"{BASE}/api/character/search", params={"world_id": WORLD_ID, "name": char_name},
          headers=VH, timeout=20)
rec.add("R7", "回归", "本人character/search", "200 返回角色", r.status_code,
        r.status_code == 200 and r.json().get("data"), r.text[:150])
# R8 本人世界列表
r = S.get(f"{BASE}/api/worlds", headers=VH, timeout=20)
rec.add("R8", "回归", "本人世界列表", "200", r.status_code, r.status_code == 200, r.text[:100])
# R9 本人建/列场景、道具
r = S.get(f"{BASE}/api/locations", params={"world_id": WORLD_ID}, headers=VH, timeout=20)
rec.add("R9", "回归", "本人列场景", "200", r.status_code, r.status_code == 200, r.text[:100])
r = S.get(f"{BASE}/api/props", params={"world_id": WORLD_ID}, headers=VH, timeout=20)
rec.add("R10", "回归", "本人列道具", "200", r.status_code, r.status_code == 200, r.text[:100])
# R11 scripts 列表（本人世界可能无剧本：200 或 403/404 属正常权限语义；记录实际）
r = S.get(f"{BASE}/api/scripts", params={"world_id": WORLD_ID}, headers=VH, timeout=20)
rec.add("R11", "回归", "本人列剧本", "200(或权限语义码)", r.status_code, r.status_code == 200, r.text[:100])

print("=== 回归：营销发布正常路径 ===")
# 准备受害者 COMPLETED ai_tool
from config_helper import set_completed
ai_id = ENV["victim_ai_tool_id"]
set_completed(ai_id)
r = S.post(f"{BASE}/api/marketing-publications", json={"ai_tool_id": ai_id, "title": "sec 回归测试"},
           headers=VH, timeout=30)
rec.add("R12", "回归", "本人创建营销发布", "200/400(资产提升失败可接受)", r.status_code,
        r.status_code in (200, 400), r.text[:160])
if r.status_code == 200:
    pub_id = r.json().get("data", {}).get("id")
    r = S.get(f"{BASE}/api/marketing-publications/my", headers=VH, timeout=20)
    rec.add("R13", "回归", "本人 publications/my", "200", r.status_code, r.status_code == 200, r.text[:120])
    if pub_id:
        r = S.post(f"{BASE}/api/marketing-publications/{pub_id}/cancel", headers=VH, timeout=20)
        rec.add("R14", "回归", "本人 cancel 发布", "200", r.status_code, r.status_code == 200, r.text[:120])

print("=== 回归：reduce-violation / parse-script 登录路径 ===")
r = S.post(f"{BASE}/api/reduce-violation", json={"prompt": "一个阳光明媚的海边小镇"},
           headers=auth(AT["token"], AT["id"]), timeout=60)
rec.add("R15", "回归", "登录调用reduce-violation", "200 改写成功(或供应商配置错误)", r.status_code,
        r.status_code == 200, r.text[:160])
r = S.post(f"{BASE}/api/parse-script",
           json={"script_content": "场景一：清晨，主角推开窗。"},
           headers=auth(AT["token"], AT["id"]), timeout=60)
rec.add("R16", "回归", "parse-script 默认模型", "200(或算力/供应商配置错误)", r.status_code,
        r.status_code in (200, 400), r.text[:160])

print("=== 回归：时间轴导出错误处理 ===")
r = S.post(f"{BASE}/api/export_timeline_assets",
           json={"video_clips": [{"url": "/upload/expired/file.mp4", "name": "x", "duration": 1}],
                 "audio_clips": [], "workflow_name": "sec"},
           headers=auth(AT["token"], AT["id"]), timeout=30)
rec.add("R17", "回归", "导出已清理素材的可行动报错", "400 带提示", r.status_code,
        r.status_code == 400 and "清理" in r.text, r.text[:200])

out = Path(__file__).parent.parent / "results" / "regression_cases.json"
rec.save(out)
p, f = rec.summary()
print(f"\n===== 回归测试完成: PASS={p} FAIL={f} 总计={p+f} -> {out}")
