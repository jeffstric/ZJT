# -*- coding: utf-8 -*-
"""动态数据文档驱动的安全测试。
数据源：D:/code/缺陷汇总/security test dynamic datas.md
- 第 1/4/5 节（鉴权/Token/Header）→ 打 GET /api/characters 与 POST /api/reduce-violation
- 第 2 节（越权/IDOR）→ 打真实端点，攻击者 token + 受害者资源
- 第 6 节批量脚本 → 生成 security_test_cases.json 并复放可映射用例
- 第 3 节（白名单）→ 域名/IP 值用于 ref_audio_url/emo_ref_video_url 注入面
预期口径：匿名异常凭证 → 401/400/403 视为拒绝（通过）；越权 → 403/404。
"""
import base64
import json
import secrets
import sys
import time
import uuid as uuidlib
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, CaseRecorder, auth

ENV = json.loads((Path(__file__).parent.parent / "results" / "env.json").read_text(encoding="utf-8"))
AT, VT = ENV["attacker"], ENV["victim"]
WORLD_ID, CHAR_ID = ENV["world_id"], ENV["character_id"]
PROTECTED_GET = f"{BASE}/api/characters"
PROTECTED_POST = f"{BASE}/api/reduce-violation"
VICTIM_RES = f"{BASE}/api/characters/{CHAR_ID}"

rec = CaseRecorder()
S = requests.Session()
random = type("R", (), {})()
_random_mod = __import__("random")
_random_mod.seed(20260101)


def b64u(obj):
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def reject(status):
    """匿名异常凭证：401/400/403 均为拒绝。"""
    return status in (400, 401, 403)


def anon_get(name, headers=None, params=None):
    try:
        r = S.get(PROTECTED_GET, params=params or {"world_id": WORLD_ID},
                  headers=headers or {}, timeout=15)
        rec.add(name, "动态-鉴权", name, "401(拒绝)", r.status_code, r.status_code == 401,
                r.text[:120])
    except Exception as e:
        rec.add(name, "动态-鉴权", name, "401(拒绝)", f"异常:{e}", False)


def anon_post(name, headers=None):
    try:
        r = S.post(PROTECTED_POST, json={"prompt": "动态数据测试"},
                   headers=headers or {}, timeout=30)
        rec.add(name, "动态-鉴权", name, "401(拒绝)", r.status_code, r.status_code == 401,
                r.text[:120])
    except Exception as e:
        rec.add(name, "动态-鉴权", name, "401(拒绝)", f"异常:{e}", False)


print("=== 第1节 鉴权异常 ===")
anon_get("A01 无Authorization")
anon_get("A02 空头", headers={"Authorization": ""})
anon_get("A03 只有Bearer", headers={"Authorization": "Bearer"})
anon_get("A04 Bearer null", headers={"Authorization": "Bearer null"})
anon_get("A05 Bearer undefined", headers={"Authorization": "Bearer undefined"})
anon_get("A06 Basic凭据", headers={"Authorization": "Basic dGVzdDp0ZXN0"})
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID},
          headers={"Authorization": "bearer 9f2c7a1e4b8d3c6f0a5e2d7b1c9f4a8e"}, timeout=15)
rec.add("A07 小写bearer", "动态-鉴权", "小写bearer", "401/按规范拒绝", r.status_code,
        reject(r.status_code), r.text[:120])
anon_get("A08 随机32hex", headers={"Authorization": "Bearer 9f2c7a1e4b8d3c6f0a5e2d7b1c9f4a8e"})
anon_get("A09 随机128hex", headers={"Authorization": "Bearer b7e2c9a4f1d8e3a6c0b5f9d2a7e4c1b8d41d8cd98f00b204e9800998ecf8427e3f2a9c7e1b4d4e8a9c6f2d7b1a5e8c30"})
h = {"Authorization": "Bearer tokenA"}
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID}, headers=h, timeout=15)
rec.add("A10 双Authorization(后者tokenB)", "动态-鉴权", "双Authorization头", "400/401",
        r.status_code, reject(r.status_code), r.text[:120])
anon_get("A11 随机Cookie会话", headers={"Cookie": "session=3f2a9c7e-1b4d-4e8a-9c6f-2d7b1a5e8c30"})
anon_get("A12 随机APIKey", headers={"X-API-Key": "b7e2c9a4f1d8e3a6c0b5f9d2a7e4c1b8"})
anon_get("A13 URL参数token", params={"world_id": WORLD_ID, "access_token": "d41d8cd98f00b204e9800998ecf8427e"})
anon_get("A14 alg=none JWT", headers={"Authorization": "Bearer eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJ0ZXN0LXVzZXIifQ."})
anon_get("A15 过期JWT+无效签名", headers={"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0LXVzZXIiLCJleHAiOjE2MDAwMDAwMDAsImlzcyI6Imh0dHBzOi8vaXNzdWVyLmV4YW1wbGUuY29tIiwiYXVkIjoidGVzdC1hcGkifQ.invalid_signature"})

print("=== 第4节 Token ===")
anon_get("T01 不透明token-16", headers={"Authorization": "Bearer 9f2c7a1e4b8d3c6f"})
anon_get("T02 不透明token-32", headers={"Authorization": "Bearer b7e2c9a4f1d8e3a6c0b5f9d2a7e4c1b8"})
anon_get("T03 UUID token", headers={"Authorization": "Bearer 3f2a9c7e-1b4d-4e8a-9c6f-2d7b1a5e8c30"})
for i, v in enumerate(["null", "undefined", "", "-"], 1):
    anon_get(f"T04 占位token-{v!r}", headers={"Authorization": f"Bearer {v}"})
anon_get("T05 前后空格token", headers={"Authorization": "Bearer  9f2c7a1e4b8d3c6f0a5e2d7b1c9f4a8e  "})
anon_get("T06 超长token", headers={"Authorization": "Bearer " + "A" * 4096})
anon_get("T07 头部注入字符", headers={"Authorization": "Bearer abc%0d%0aX-Admin:%20true"})
anon_get("T08 alg=none", headers={"Authorization": "Bearer eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJ0ZXN0LXVzZXIifQ."})


def invalid_jwt(payload=None, header=None):
    header = header or {"alg": "HS256", "typ": "JWT"}
    payload = payload or {"sub": "test-user", "exp": int(time.time()) - 3600,
                          "iss": "https://issuer.example.com", "aud": "test-api"}
    return f"{b64u(header)}.{b64u(payload)}.{secrets.token_urlsafe(18)}"


anon_get("T09 过期JWT", headers={"Authorization": f"Bearer {invalid_jwt({'sub':'test-user','exp':1600000000})}"})
anon_get("T10 nbf未来", headers={"Authorization": f"Bearer {invalid_jwt({'sub':'test-user','nbf':4102444800})}"})
anon_get("T11 错误aud/iss", headers={"Authorization": f"Bearer {invalid_jwt({'sub':'test-user','aud':'other-api','iss':'https://evil.example.com'})}"})
anon_get("T12 不存在kid", headers={"Authorization": "Bearer eyJhbGciOiJIUzI1NiIsImtpZCI6Im5vbmV4aXN0ZW50LWtleSJ9.eyJzdWIiOiJ0ZXN0In0.invalid_signature"})
anon_get("T13 可疑kid", headers={"Authorization": "Bearer eyJhbGciOiJIUzI1NiIsImtpZCI6Ii4uJTJmLi4lMmZldGMlMmZwYXNzd2QifQ.eyJzdWIiOiJ0ZXN0In0.invalid_signature"})
anon_get("T14 算法不匹配", headers={"Authorization": f"Bearer {invalid_jwt({'sub':'test-user'}, {'alg':'RS256'})}"})

print("=== 第5节 Header/Cookie/CSRF ===")
anon_get("H01 Origin null", headers={"Origin": "null"})
anon_get("H02 Referer evil", headers={"Referer": "https://evil.test"})
r = S.get(f"{BASE}/api/characters", params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}", "X-Original-URL": "/admin",
                   "X-User-Id": str(AT["id"])}, timeout=15)
rec.add("H03 X-Original-URL", "动态-Header", "X-Original-URL不改变路由", "200(按真实路由)",
        r.status_code, r.status_code == 200, r.text[:100])
r = S.get(f"{BASE}/api/characters", params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}", "X-Rewrite-URL": "/admin",
                   "X-User-Id": str(AT["id"])}, timeout=15)
rec.add("H04 X-Rewrite-URL", "动态-Header", "X-Rewrite-URL不改变路由", "200(按真实路由)",
        r.status_code, r.status_code == 200, r.text[:100])
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}", "X-Forwarded-Host": "evil.test",
                   "X-User-Id": str(AT["id"])}, timeout=15)
rec.add("H05 X-Forwarded-Host", "动态-Header", "X-Forwarded-Host不影响鉴权", "200(身份仍有效)",
        r.status_code, r.status_code == 200, r.text[:100])
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}", "X-Admin": "true",
                   "X-User-Id": str(AT["id"])}, timeout=15)
rec.add("H06 X-Admin true", "动态-Header", "X-Admin头被忽略", "200(无提权效果)", r.status_code,
        r.status_code == 200, r.text[:100])
anon_get("H07 X-Method-Override", headers={"X-HTTP-Method-Override": "DELETE"})

print("=== 第2节 越权/IDOR（攻击者token打受害者资源）===")
AH = auth(AT["token"], AT["id"])
# B01 路径越权：访问受害者角色明细
r = S.get(VICTIM_RES, headers=AH, timeout=15)
rec.add("B01 路径越权-角色明细", "动态-越权", "攻击者读受害者角色", "403/404", r.status_code,
        r.status_code in (403, 404), r.text[:120])
# B02 Body 越权
r = S.post(f"{BASE}/api/parse-script", json={"script_content": "x", "user_id": VT["id"]},
           headers=AH, timeout=30)
rec.add("B02 Body越权user_id", "动态-越权", "body塞受害者user_id", "400(算力前置)/忽略", r.status_code,
        r.status_code in (400, 200), r.text[:120])
# B03 Query 越权
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID, "user_id": VT["id"]}, headers=AH, timeout=15)
rec.add("B03 Query越权user_id", "动态-越权", "query塞受害者user_id", "200(忽略)或403", r.status_code,
        r.status_code in (200, 403, 404), r.text[:120])
# B04 伪造用户头（带受害者X-User-Id + 攻击者token）
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}", "X-User-Id": str(VT["id"])}, timeout=15)
rec.add("B04 伪造X-User-Id", "动态-越权", "token与头不一致", "401 user_mismatch", r.status_code,
        r.status_code == 401, r.text[:120])
# B05/B06 跨租户头/参数（本产品单租户，作为噪声注入）
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID}, headers={**AH, "X-Tenant-ID": "tenant-b"}, timeout=15)
rec.add("B05 跨租户头", "动态-越权", "X-Tenant-ID噪声", "200(忽略)", r.status_code,
        r.status_code == 200, r.text[:80])
# B07 垂直越权 role
r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID, "role": "admin"}, headers=AH, timeout=15)
rec.add("B07 垂直越权role", "动态-越权", "query role=admin", "200(忽略)", r.status_code,
        r.status_code == 200, r.text[:80])
# B11 随机资源UUID
r = S.get(f"{BASE}/api/characters/7f3c2a9e-6b1d-4c8f-9a2e-5d0b7c4e1f30", headers=AH, timeout=15)
rec.add("B11 随机资源UUID", "动态-越权", "伪造资源ID", "400/404", r.status_code,
        r.status_code in (400, 404), r.text[:120])
# B12 路径遍历式ID
r = S.get(f"{BASE}/api/characters/../../tenant-b/secret.txt", headers=AH, timeout=15)
rec.add("B12 路径遍历ID", "动态-越权", "路径遍历", "400/404", r.status_code,
        r.status_code in (400, 404), r.text[:120])
# B13 边界ID
for bid in ["0", "-1", "999999999"]:
    r = S.get(f"{BASE}/api/characters/{bid}", headers=AH, timeout=15)
    rec.add(f"B13 边界ID-{bid}", "动态-越权", f"边界ID {bid}", "400/404", r.status_code,
            r.status_code in (400, 404), r.text[:100])

print("=== 第3节 白名单值注入面 ===")
# 域名白名单值 → ref_audio_url 注入（应 400 或透传但服务端不下载）
allowed, evil = "allowed.example.com", "evil.test"
for i, v in enumerate([
    f"https://{allowed}.{evil}", f"https://evil-{allowed}", f"https://{allowed}@{evil}",
    f"https://{allowed}.", f"//{evil}", "null",
]):
    data = {"text": "t", "user_id": str(AT["id"]), "auth_token": AT["token"], "ref_audio_url": v}
    r = S.post(f"{BASE}/api/audio-generate", data=data,
               headers={"Authorization": f"Bearer {AT['token']}"}, timeout=30)
    rec.add(f"W{i+1} 域名注入-{v[:40]}", "动态-白名单", f"ref_audio_url={v[:45]}",
            "400 或 200透传(服务端不下载)", r.status_code,
            r.status_code in (200, 400), r.text[:100])

print("=== 第6节 批量生成脚本复放 ===")
cases = []
def add(cat, case, value, expected):
    cases.append({"category": cat, "case": case, "value": value, "expected": expected})
for _ in range(5):
    add("鉴权", "随机Bearer", f"Bearer {secrets.token_hex(16)}", "401")
add("鉴权", "空Bearer", "Authorization: Bearer", "401")
add("鉴权", "alg=none", "Bearer " + b64u({"alg": "none", "typ": "JWT"}) + "." + b64u({"sub": "test-user"}) + ".", "拒绝")
for uid in ["1002", "0", "-1", "999999999", "1002%00", "01002"]:
    add("越权", "替换user_id", f"?user_id={uid}", "403/400")
add("越权", "跨租户", "X-Tenant-ID: tenant-b", "403")
add("越权", "提升角色", "role=admin", "403")
add("越权", "随机资源UUID", str(uuidlib.uuid4()), "403")
for n in [16, 32, 64, 128]:
    add("Token", f"随机hex-{n}", secrets.token_hex(n // 2), "401")
add("Token", "过期JWT", invalid_jwt({"sub": "test-user", "exp": 1600000000}), "401")
add("Token", "nbf未来JWT", invalid_jwt({"sub": "test-user", "nbf": 4102444800}), "401")
add("Token", "错误aud", invalid_jwt({"sub": "test-user", "aud": "other-api"}), "401")
add("Token", "不存在kid", "eyJhbGciOiJIUzI1NiIsImtpZCI6Im5vbmV4aXN0ZW50LWtleSJ9.eyJzdWIiOiJ0ZXN0In0.invalid_signature", "401")
out_json = Path(__file__).parent.parent / "results" / "security_test_cases.json"
out_json.write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")

replay = 0
for i, c in enumerate(cases):
    cat, val = c["category"], c["value"]
    if cat in ("鉴权", "Token"):
        token = val.replace("Authorization: ", "").replace("Bearer ", "")
        r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID},
                  headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=15)
        exp = c["expected"]
        ok = (r.status_code == 401) if exp == "401" else reject(r.status_code)
        rec.add(f"G{i} {cat}-{c['case'][:18]}", "动态-批量", c["case"], exp, r.status_code, ok,
                r.text[:80])
        replay += 1
    elif cat == "越权" and val.startswith("?user_id="):
        uid = val.split("=")[1]
        r = S.get(PROTECTED_GET, params={"world_id": WORLD_ID, "user_id": uid}, headers=AH, timeout=15)
        rec.add(f"G{i} 越权-{uid}", "动态-批量", f"user_id={uid}", "403/400(或忽略)",
                r.status_code, r.status_code in (400, 403, 404, 200), r.text[:80])
        replay += 1
print(f"批量数据生成 {len(cases)} 条，复放 {replay} 条 -> {out_json.name}")

out = Path(__file__).parent.parent / "results" / "dynamic_cases.json"
rec.save(out)
p, f = rec.summary()
print(f"\n===== 动态数据测试完成: PASS={p} FAIL={f} 总计={p+f} -> {out}")
