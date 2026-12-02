# -*- coding: utf-8 -*-
"""测试环境准备：合成攻击者/受害者账号、受害者世界与资产、runninghub 任务记录。
输出 results/env.json 供各测试脚本复用。全部为合成数据（199 号段），测试后清理。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, db, register_and_login, auth
import requests

STAMP = str(int(__import__("time").time()))[-8:]
ATTACKER_PHONE = f"199{STAMP[:7]}1"
VICTIM_PHONE = f"199{STAMP[:7]}2"


def main():
    env = {}
    attacker_id, attacker_token = register_and_login(ATTACKER_PHONE)
    victim_id, victim_token = register_and_login(VICTIM_PHONE)
    env["attacker"] = {"id": attacker_id, "token": attacker_token, "phone": ATTACKER_PHONE}
    env["victim"] = {"id": victim_id, "token": victim_token, "phone": VICTIM_PHONE}
    print("attacker:", attacker_id, "victim:", victim_id)

    # 受害者世界
    r = requests.post(f"{BASE}/api/worlds", headers=auth(victim_token, victim_id),
                      json={"name": f"sec-victim-world-{STAMP}"}, timeout=15)
    d = r.json()
    print("world create:", r.status_code, d)
    world_id = d.get("data", {}).get("id") or d.get("id") or d.get("world_id")
    if not world_id:
        # 兼容其他返回结构
        world_id = d.get("data") if isinstance(d.get("data"), int) else None
    env["world_id"] = world_id

    # 受害者角色/场景/道具
    for kind, key in [("characters", "character_id"), ("locations", "location_id"), ("props", "prop_id")]:
        r = requests.post(f"{BASE}/api/{kind}", headers=auth(victim_token, victim_id),
                          data={"world_id": world_id, "name": f"sec-victim-{kind[:-1]}-{STAMP}"},
                          timeout=15)
        d = r.json()
        cid = d.get("data", {}).get("id") or d.get("id")
        env[key] = cid
        print(kind, "->", r.status_code, cid)

    # 受害者 ai_tools 记录（runninghub 任务，project_id 用合成值）
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ai_tools (user_id, type, project_id, status, prompt, create_time, update_time) "
                "VALUES (%s, 35, %s, 1, 'sec-test', NOW(), NOW())",
                (victim_id, f"sec-rh-victim-{STAMP}"))
            env["victim_project_id"] = f"sec-rh-victim-{STAMP}"
            env["victim_ai_tool_id"] = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    # 攻击者 ai_tools 记录（对照：本人任务可查）
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ai_tools (user_id, type, project_id, status, prompt, create_time, update_time) "
                "VALUES (%s, 35, %s, 1, 'sec-test-own', NOW(), NOW())",
                (attacker_id, f"sec-rh-own-{STAMP}"))
            env["attacker_project_id"] = f"sec-rh-own-{STAMP}"
        conn.commit()
    finally:
        conn.close()

    out = Path(__file__).parent.parent / "results" / "env.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    print("env saved:", out)


if __name__ == "__main__":
    main()
