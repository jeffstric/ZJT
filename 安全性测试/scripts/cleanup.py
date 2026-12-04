# -*- coding: utf-8 -*-
"""清理合成测试数据：DB 记录 + 临时文件。只清理由 sec 测试创建的资产。"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import db

APP = Path(r"D:/code/comfyui_server2")
ENV = json.loads((Path(__file__).parent.parent / "results" / "env.json").read_text(encoding="utf-8"))
ATTACKER, VICTIM = ENV["attacker"]["id"], ENV["victim"]["id"]
WORLD = ENV["world_id"]

conn = db()
removed = {}
with conn.cursor() as cur:
    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='zjt'")
    existing = {r["TABLE_NAME"] for r in cur.fetchall()}

    def run(label, sql, args):
        cur.execute(sql, args)
        removed[label] = cur.rowcount

    # 音频任务与队列：先取 id 再删 tasks，最后删 ai_audio
    cur.execute("SELECT id FROM ai_audio WHERE user_id IN (%s, %s)", (ATTACKER, VICTIM))
    audio_ids = [r["id"] for r in cur.fetchall()]
    if audio_ids:
        ph = ",".join(["%s"] * len(audio_ids))
        run("tasks(audio)", f"DELETE FROM tasks WHERE task_id IN ({ph})", tuple(audio_ids))
    run("ai_audio", "DELETE FROM ai_audio WHERE user_id IN (%s, %s)", (ATTACKER, VICTIM))
    # ai_tools 及营销发布
    cur.execute("SELECT id FROM ai_tools WHERE user_id IN (%s, %s)", (ATTACKER, VICTIM))
    tool_ids = [r["id"] for r in cur.fetchall()]
    if tool_ids:
        ph = ",".join(["%s"] * len(tool_ids))
        run("marketing_publications", f"DELETE FROM marketing_publications WHERE ai_tool_id IN ({ph})", tuple(tool_ids))
        if "media_mapping" in existing:
            run("media_mapping", f"DELETE FROM media_mapping WHERE ai_tool_id IN ({ph})", tuple(tool_ids))
        run("ai_tools", f"DELETE FROM ai_tools WHERE id IN ({ph})", tuple(tool_ids))
    # 世界资产与世界
    run("character", "DELETE FROM `character` WHERE user_id IN (%s, %s) OR world_id=%s", (ATTACKER, VICTIM, WORLD))
    run("location", "DELETE FROM location WHERE user_id IN (%s, %s) OR world_id=%s", (ATTACKER, VICTIM, WORLD))
    run("props", "DELETE FROM props WHERE user_id IN (%s, %s) OR world_id=%s", (ATTACKER, VICTIM, WORLD))
    run("script", "DELETE FROM script WHERE world_id=%s", (WORLD,))
    run("world", "DELETE FROM world WHERE id=%s", (WORLD,))
    # 登录态与账号
    run("user_tokens", "DELETE FROM user_tokens WHERE user_id IN (%s, %s)", (ATTACKER, VICTIM))
    run("login_logs", "DELETE FROM login_logs WHERE user_id IN (%s, %s)", (ATTACKER, VICTIM))
    run("verify_codes", "DELETE FROM verify_codes WHERE phone LIKE %s", ("199%",))
    run("users", "DELETE FROM users WHERE id IN (%s, %s)", (ATTACKER, VICTIM))
conn.commit()
conn.close()
print("DB removed:", removed)

# 临时文件
n = 0
for pattern in ["ref_audio_*.mp3", "ref_audio_*.wav", "ref_dl_*.mp3", "ref_dl_*.wav"]:
    for f in (APP / "files/tmp/tts/tmp_ref_audio").rglob(pattern):
        f.unlink()
        n += 1
print("tmp ref audio files removed:", n)
for d in [APP / "files/public/uploads/marketing"]:
    if d.exists():
        for sub in d.iterdir():
            if sub.is_dir():
                shutil.rmtree(sub)
                print("removed public dir:", sub)
