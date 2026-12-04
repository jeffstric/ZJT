# -*- coding: utf-8 -*-
"""安全测试公共助手：DB 直连、合成账号、HTTP 请求、监听端日志读取。"""
import hashlib
import json
import secrets
import time
from pathlib import Path

import pymysql
import requests

BASE = "http://127.0.0.1:13099"
LISTENER_LOG = Path(__file__).parent.parent / "results" / "listener_requests.jsonl"
DB_CONF = dict(host="127.0.0.1", port=13302, user="root",
               password="your_password_here", database="zjt", charset="utf8mb4")


def db():
    return pymysql.connect(**DB_CONF, cursorclass=pymysql.cursors.DictCursor, connect_timeout=5)


def insert_verify_code(phone, code="135790", vtype="register"):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO verify_codes (phone, code, type, expire_time, used) "
                "VALUES (%s, %s, %s, DATE_ADD(NOW(), INTERVAL 10 MINUTE), 0)",
                (phone, code, vtype))
        conn.commit()
    finally:
        conn.close()


def register_and_login(phone, password="Test@123456"):
    """社区版有激活用户配额（默认 1 个），注册接口会被拒；
    测试账号直接写入 users/user_tokens（合成 199 号段），返回 (user_id, token)。"""
    import bcrypt
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE phone=%s", (phone,))
            row = cur.fetchone()
            if row:
                uid = row["id"] if isinstance(row, dict) else row[0]
            else:
                pwd_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
                cur.execute(
                    "INSERT INTO users (phone, nickname, password_hash, status, terms_agreed, invite_code) "
                    "VALUES (%s, %s, %s, 1, 1, %s)",
                    (phone, f"sec-test-{phone[-4:]}", pwd_hash, f"SEC{phone[-6:]}"))
                uid = cur.lastrowid
            cur.execute("DELETE FROM user_tokens WHERE user_id=%s", (uid,))
            token = hashlib.sha256(
                f"{uid}:{int(time.time()*1000)}:{secrets.token_hex(16)}:".encode()).hexdigest()
            cur.execute(
                "INSERT INTO user_tokens (user_id, token, expire_time, device_uuid) "
                "VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL 7 DAY), 'sec-test')",
                (uid, token))
        conn.commit()
    finally:
        conn.close()
    return uid, token


def auth(token, uid=None):
    h = {"Authorization": f"Bearer {token}"}
    if uid is not None:
        h["X-User-Id"] = str(uid)
    return h


def listener_reset():
    if LISTENER_LOG.exists():
        LISTENER_LOG.unlink()


def listener_hits():
    if not LISTENER_LOG.exists():
        return []
    hits = []
    with open(LISTENER_LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                hits.append(json.loads(line))
    return hits


def listener_paths():
    return [h["path"] for h in listener_hits()]


def reached_listener():
    return len(listener_hits()) > 0


class CaseRecorder:
    def __init__(self):
        self.cases = []

    def add(self, cid, area, name, expected, actual, passed, evidence=""):
        self.cases.append({
            "id": cid, "area": area, "name": name, "expected": expected,
            "actual": actual, "passed": bool(passed), "evidence": str(evidence)[:500],
        })
        mark = "PASS" if passed else "FAIL"
        print(f"[{mark}] {cid} {name} | 预期={expected} 实际={actual} {evidence[:120]}")

    def save(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.cases, f, ensure_ascii=False, indent=2)

    def summary(self):
        p = sum(1 for c in self.cases if c["passed"])
        return p, len(self.cases) - p
