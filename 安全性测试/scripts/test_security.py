# -*- coding: utf-8 -*-
"""OpenVuln 7.x 九项安全修复黑盒验证（develop_2991 @ 60329ca5）。
方法：真实服务 13099 + 独立监听端 13098（内网/外部目标替身）+ DB 核验。
"""
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import (BASE, CaseRecorder, auth, db, listener_hits,
                    listener_paths, listener_reset, reached_listener)

ENV = json.loads((Path(__file__).parent.parent / "results" / "env.json").read_text(encoding="utf-8"))
AT, VT = ENV["attacker"], ENV["victim"]
WORLD_ID = ENV["world_id"]
CHAR_ID = ENV["character_id"]
LOC_ID = ENV["location_id"]
PROP_ID = ENV["prop_id"]
LIS = "http://127.0.0.1:13098"
EVIL_HOST = "evil.test?x"  # 恶意 Host：path 被吞进 query，request.url.path 变为空串

# 有效音频样本
MP3_OK = b"ID3\x04\x00\x00\x00\x00\x00\x3f" + b"\xff\xfb\x90\x00" * 256
WAV_OK = b"RIFF" + (36 + 800).to_bytes(4, "little") + b"WAVEfmt " + b"\x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x80\x3e\x00\x00\x02\x00\x10\x00data" + b"\x00\x00" * 400
BIG_60MB = b"\xff\xfb\x90\x00" * (60 * 1024 * 1024 // 4)

rec = CaseRecorder()
S = requests.Session()


def safe(area_name, fn):
    try:
        fn()
    except Exception as e:
        rec.add(f"ERR-{area_name}", "执行异常", area_name, "正常执行", f"异常:{type(e).__name__}:{e}", False)


def upload_ref(files_name, content, token, field="ref_audio", extra=None):
    files = {field: (files_name, content, "application/octet-stream")}
    data = {"text": "sec test 音频", "user_id": str(AT["id"]), "auth_token": token}
    if extra:
        data.update(extra)
    return S.post(f"{BASE}/api/audio-generate", files=files, data=data,
                  headers={"Authorization": f"Bearer {token}"}, timeout=120)


# ============ #1 参考音频 multipart 上传安全漏斗 ============
print("\n=== #1 上传安全漏斗 ===")
# A1 伪装 mp3（HTML 脚本内容）
r = upload_ref("fake.mp3", b"<html><script>alert(1)</script></html>", AT["token"])
rec.add("A1", "上传漏斗", "网页脚本伪装 fake.mp3", "400 魔数拒绝", r.status_code,
        r.status_code == 400, r.text[:160])
# A2 exe 扩展名
r = upload_ref("malware.exe", b"MZ" + b"\x00" * 2048, AT["token"])
rec.add("A2", "上传漏斗", "malware.exe 上传", "400 扩展名拒绝", r.status_code,
        r.status_code == 400, r.text[:160])
# A3 60MB 超限
r = upload_ref("big.mp3", BIG_60MB, AT["token"])
rec.add("A3", "上传漏斗", "60MB 音频上传", "400 超限拒绝(50MB)", r.status_code,
        r.status_code == 400, r.text[:160])
# A4 双扩展名绕过
r = upload_ref("x.mp3.exe", MP3_OK, AT["token"])
rec.add("A4", "上传漏斗", "x.mp3.exe 双扩展名", "400 拒绝", r.status_code,
        r.status_code == 400, r.text[:160])
# A5 emo_ref_audio 字段同样过漏斗
r = upload_ref("evil.sh", b"#!/bin/sh\nrm -rf /", AT["token"], field="emo_ref_audio")
rec.add("A5", "上传漏斗", "emo_ref_audio 传 .sh 脚本", "400 拒绝", r.status_code,
        r.status_code == 400, r.text[:160])

# ============ #2 参考音频 URL 下载收紧 ============
print("\n=== #2 参考音频 URL 收紧 ===")
def post_url(ref_url, token):
    data = {"text": "sec url test", "user_id": str(AT["id"]), "auth_token": token,
            "ref_audio_url": ref_url}
    return S.post(f"{BASE}/api/audio-generate", data=data,
                  headers={"Authorization": f"Bearer {token}"}, timeout=120)

listener_reset()
# B1 含 /voice_presets/ 的外部 URL（公网 TEST-NET IP，非本站/非环回）
listener_reset()
r = post_url("http://203.0.113.10/voice_presets/a.mp3", AT["token"])
hit1 = reached_listener()
rec.add("B1", "URL收紧", "外部公网IP含/voice_presets/子串", "400 且服务端不发起下载",
        f"{r.status_code} listener_hit={hit1}",
        r.status_code == 400 and not hit1 and "本站" in r.text, r.text[:160])
# B1b 非法域名（非本站 Host、非环回）
r = post_url("http://evil.test/voice_presets/a.mp3", AT["token"])
rec.add("B1b", "URL收紧", "evil.test 域名含子串", "400 仅本站", r.status_code,
        r.status_code == 400 and "本站" in r.text, r.text[:160])
# B2 环回 302 重定向到公网 IP：策略未要求音频路径重定向复核，记录为观察项
listener_reset()
r = post_url(f"{LIS}/redirect-to-public", AT["token"])
paths = listener_paths()
rec.add("B2", "URL收紧", "环回302跳到公网(观察项)", "INFO:跟随重定向(策略未要求复核)",
        f"{r.status_code} paths={paths[:3]}", True, r.text[:160])
# B3 60MB 边下边限（环回属本站允许下载，超限须中断——以流式上限报错为证）
listener_reset()
t0 = time.time()
r = post_url(f"{LIS}/big.mp3", AT["token"])
elapsed = time.time() - t0
hits = listener_hits()
sent_full = any(h["extra"].get("note") == "SENT_FULL" for h in hits)
rec.add("B3", "URL收紧", "60MB 环回音频边下边限", "400 且报流式上限(边下边限)",
        f"{r.status_code} 流式上限={'超过大小上限' in r.text} SENT_FULL={sent_full} t={elapsed:.1f}s",
        r.status_code == 400 and "超过大小上限" in r.text, r.text[:160])
# B4 环回 .exe 扩展名
listener_reset()
r = post_url(f"{LIS}/voice_presets/x.exe", AT["token"])
rec.add("B4", "URL收紧", "环回 .exe 下载", "400 扩展名拒绝", r.status_code,
        r.status_code == 400, r.text[:160])
# B5 外部 URL 透传对照（非本站 → 服务端不下载，直接透传给 TTS）
listener_reset()
r = post_url("https://allowed.example.com/a.mp3", AT["token"])
rec.add("B5", "URL收紧", "外部URL透传(对照)", "200 提交(服务端不下载)",
        f"{r.status_code} listener_hit={reached_listener()}",
        r.status_code == 200 and not reached_listener(), r.text[:160])

# ============ #3 情绪参考视频 SSRF 前置校验 ============
print("\n=== #3 情绪视频 SSRF ===")
def post_emo_video(url, token):
    data = {"text": "sec emo test", "user_id": str(AT["id"]), "auth_token": token,
            "emo_ref_video_url": url}
    return S.post(f"{BASE}/api/audio-generate", data=data,
                  headers={"Authorization": f"Bearer {token}"}, timeout=60)

listener_reset()
r = post_emo_video(f"{LIS}/evil.mp4", AT["token"])
rec.add("C1", "视频SSRF", "私网IP视频URL", "400 且监听端无请求",
        f"{r.status_code} listener_hit={reached_listener()}",
        r.status_code == 400 and not reached_listener(), r.text[:160])
listener_reset()
r = post_emo_video("file:///etc/passwd", AT["token"])
rec.add("C2", "视频SSRF", "file:// scheme", "400 scheme拒绝", r.status_code,
        r.status_code == 400, r.text[:200])

# ============ #4 时间轴导出素材 SSRF 防线 ============
print("\n=== #4 时间轴导出 SSRF ===")
def export_assets(video_url, token, uid):
    payload = {"video_clips": [{"url": video_url, "name": "sec-clip", "duration": 1}],
               "audio_clips": [], "workflow_name": "sec-test"}
    return S.post(f"{BASE}/api/export_timeline_assets", json=payload,
                  headers=auth(token, uid), timeout=120)

listener_reset()
r = export_assets(f"{LIS}/huge.mp4", AT["token"], AT["id"])
rec.add("D1", "时间轴SSRF", "素材URL指向私网IP", "拒绝 且监听端无请求",
        f"{r.status_code} listener_hit={reached_listener()}",
        r.status_code in (400, 403, 500) and not reached_listener(), r.text[:200])
# D2 60MB 超限：须用"公网可解析"的目标才走下载路径——本环境无公网域名替身，
# 用 0.0.0.0 验证全 IP 拒绝覆盖 unspecified
listener_reset()
r = export_assets("http://0.0.0.0:13098/huge.mp4", AT["token"], AT["id"])
rec.add("D2", "时间轴SSRF", "0.0.0.0 通配地址", "拒绝 且监听端无请求",
        f"{r.status_code} listener_hit={reached_listener()}",
        r.status_code in (400, 403, 500) and not reached_listener(), r.text[:200])

# ============ #5 路径门控中间件 scope path ============
print("\n=== #5 中间件 scope path ===")
# E1a POST /api/characters：攻击者token + 受害者X-User-Id + 恶意 Host → 应 401 user_mismatch
r = S.post(f"{BASE}/api/characters",
           headers={"Authorization": f"Bearer {AT['token']}",
                    "X-User-Id": str(VT["id"]), "Host": EVIL_HOST},
           data={"world_id": WORLD_ID, "name": "sec-evil-char"}, timeout=15)
rec.add("E1a", "scope-path", "POST+伪造头(token有效)+污染Host", "401 user_mismatch", r.status_code,
        r.status_code == 401 and "user_mismatch" in r.text, r.text[:200])
# E1b GET /api/characters 攻击者token + 受害者头 + 恶意 Host
r = S.get(f"{BASE}/api/characters", params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}",
                   "X-User-Id": str(VT["id"]), "Host": EVIL_HOST}, timeout=15)
rec.add("E1b", "scope-path", "GET+伪造头(token有效)+污染Host", "401 user_mismatch", r.status_code,
        r.status_code == 401 and "user_mismatch" in r.text, r.text[:200])
# E1c GET /api/marketing-publications/my 伪造 + 污染
r = S.get(f"{BASE}/api/marketing-publications/my",
          headers={"Authorization": f"Bearer {AT['token']}",
                   "X-User-Id": str(VT["id"]), "Host": EVIL_HOST}, timeout=15)
rec.add("E1c", "scope-path", "publications/my+伪造头+污染Host", "401 user_mismatch", r.status_code,
        r.status_code == 401 and "user_mismatch" in r.text, r.text[:200])
# E1-对照：同请求正常 Host → 仍 401 user_mismatch
r = S.get(f"{BASE}/api/characters", params={"world_id": WORLD_ID},
          headers={"Authorization": f"Bearer {AT['token']}",
                   "X-User-Id": str(VT["id"]), "Host": "127.0.0.1:13099"}, timeout=15)
rec.add("E1-对照", "scope-path", "伪造头+正常Host", "401 user_mismatch", r.status_code,
        r.status_code == 401 and "user_mismatch" in r.text, r.text[:200])
# E2 cookie 翻译 + 污染 Host：带认证 cookie 请求 /api/worlds，cookie 应仍被翻译
cookie_name_probe = S.get(f"{BASE}/api/worlds", headers={"Host": EVIL_HOST}, timeout=15)
rec.add("E2", "scope-path", "cookie翻译+污染Host(无Bearer无cookie)", "401(未带凭证)",
        cookie_name_probe.status_code, cookie_name_probe.status_code == 401,
        cookie_name_probe.text[:160])
# E4 API 前缀守卫 + 污染 Host：GET /api/characters 无 X-User-Id → 前缀守卫应仍生效(JSON 404)
r = S.get(f"{BASE}/api/nonexistent-route-sec", headers={"Host": "v.com/x"}, timeout=15)
ctype = r.headers.get("Content-Type", "")
rec.add("E4", "scope-path", "API前缀守卫+污染Host", "404 JSON(非SPA HTML)",
        f"{r.status_code} ctype={ctype}",
        r.status_code == 404 and "json" in ctype, r.text[:120])

# ============ #6 runninghub-status 属主断言 ============
print("\n=== #6 runninghub 属主断言 ===")
# F1 攻击者轮询受害者任务
r = S.get(f"{BASE}/api/runninghub-status/{ENV['victim_project_id']}",
          headers=auth(AT["token"], AT["id"]), timeout=15)
rec.add("F1", "runninghub", "攻击者查受害者任务", "404", r.status_code,
        r.status_code == 404, r.text[:160])
# F2 不存在任务（防枚举一致性）
r = S.get(f"{BASE}/api/runninghub-status/sec-rh-nonexistent-0000",
          headers=auth(AT["token"], AT["id"]), timeout=15)
rec.add("F2", "runninghub", "不存在任务ID", "404(与F1不可区分)", r.status_code,
        r.status_code == 404, r.text[:160])

# ============ #7 character/search 鉴权 + create 属主校验 ============
print("\n=== #7 character/search + create 属主 ===")
# G1 匿名搜索
r = S.get(f"{BASE}/api/character/search",
          params={"world_id": WORLD_ID, "name": "sec"}, timeout=15)
rec.add("G1", "char-search", "匿名搜索", "401", r.status_code,
        r.status_code == 401, r.text[:160])
# G2 攻击者搜索受害者世界
r = S.get(f"{BASE}/api/character/search",
          params={"world_id": WORLD_ID, "name": "sec"},
          headers=auth(AT["token"], AT["id"]), timeout=15)
rec.add("G2", "char-search", "攻击者搜受害者世界", "404", r.status_code,
        r.status_code == 404, r.text[:160])
# G3 死参数 user_id 已删除：携带不应报错（被忽略）
r = S.get(f"{BASE}/api/character/search",
          params={"world_id": WORLD_ID, "name": "sec", "user_id": "99999"},
          headers=auth(AT["token"], AT["id"]), timeout=15)
rec.add("G3", "char-search", "死参数user_id携带(兼容)", "404(忽略user_id)", r.status_code,
        r.status_code in (404, 422), r.text[:160])
# H1-H3 攻击者向受害者世界建角色/场景/道具
for kind, key, cid in [("characters", "H1", CHAR_ID), ("locations", "H2", LOC_ID), ("props", "H3", PROP_ID)]:
    r = S.post(f"{BASE}/api/{kind}", headers=auth(AT["token"], AT["id"]),
               data={"world_id": WORLD_ID, "name": f"sec-evil-{kind}-{int(time.time())}"}, timeout=30)
    # DB 核验：攻击者不应在受害者世界新增记录
    conn = db()
    with conn.cursor() as cur:
        table = {"characters": "character", "locations": "location", "props": "props"}[kind]
        cur.execute(f"SELECT COUNT(*) c FROM `{table}` WHERE world_id=%s AND user_id=%s",
                    (WORLD_ID, AT["id"]))
        leaked = cur.fetchone()["c"]
    conn.close()
    rec.add(key, "create属主", f"攻击者向受害者世界建{kind}", "403/404 且DB无记录",
            f"{r.status_code} db_leak={leaked}", r.status_code in (403, 404) and leaked == 0,
            r.text[:160])

# ============ #8 asset-list 家族 + marketing-publications ============
print("\n=== #8 asset-list 身份 ===")
def check_get(url, params, name, cid, token=None, uid=None, expect=(401,)):
    h = auth(token, uid) if token else {}
    r = S.get(url, params=params, headers=h, timeout=15)
    rec.add(cid, "asset-list", name, f"{'/'.join(map(str,expect))}", r.status_code,
            r.status_code in expect, r.text[:120])
    return r

# 伪造 X-User-Id（无 token）→ 一律 401
check_get(f"{BASE}/api/scripts", {"world_id": WORLD_ID}, "伪造头无token /scripts", "I1a",
          uid=VT["id"], expect=(401,))
check_get(f"{BASE}/api/characters", {"world_id": WORLD_ID}, "伪造头无token /characters", "I2a",
          uid=VT["id"], expect=(401,))
check_get(f"{BASE}/api/locations", {"world_id": WORLD_ID}, "伪造头无token /locations", "I3a",
          uid=VT["id"], expect=(401,))
check_get(f"{BASE}/api/props", {"world_id": WORLD_ID}, "伪造头无token /props", "I4a",
          uid=VT["id"], expect=(401,))
# 攻击者带自己 token 访问受害者世界 → 应 403/404（世界属主校验）
check_get(f"{BASE}/api/scripts", {"world_id": WORLD_ID}, "攻击者列受害者scripts", "I1b",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/characters", {"world_id": WORLD_ID}, "攻击者列受害者characters", "I2b",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/locations", {"world_id": WORLD_ID}, "攻击者列受害者locations", "I3b",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/locations/tree", {"world_id": WORLD_ID}, "攻击者列受害者locations/tree", "I3c",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/props", {"world_id": WORLD_ID}, "攻击者列受害者props", "I4b",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/characters/{CHAR_ID}", None, "攻击者看受害者character明细", "I5",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/locations/{LOC_ID}", None, "攻击者看受害者location明细", "I6",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
check_get(f"{BASE}/api/props/{PROP_ID}", None, "攻击者看受害者prop明细", "I7",
          token=AT["token"], uid=AT["id"], expect=(403, 404))
# J2 publications/my 伪造头
check_get(f"{BASE}/api/marketing-publications/my", None, "伪造头 publications/my", "J2",
          uid=VT["id"], expect=(401,))

# ============ #9 reduce-violation + parse-script ============
print("\n=== #9 reduce-violation/parse-script ===")
r = S.post(f"{BASE}/api/reduce-violation", json={"prompt": "sec test prompt"}, timeout=30)
rec.add("K1", "reduce-violation", "匿名调用", "401", r.status_code,
        r.status_code == 401, r.text[:160])
r = S.post(f"{BASE}/api/parse-script",
           json={"script_content": "sec test script", "vendor_id": 999999, "model_id": 999999},
           headers=auth(AT["token"], AT["id"]), timeout=30)
rec.add("L1", "parse-script", "显式vendor/model无计费配置", "400 缺少计费配置",
        r.status_code, r.status_code == 400 and "计费" in r.text, r.text[:200])

out = Path(__file__).parent.parent / "results" / "security_cases.json"
rec.save(out)
p, f = rec.summary()
print(f"\n===== 安全测试完成: PASS={p} FAIL={f} 总计={p+f} -> {out}")
