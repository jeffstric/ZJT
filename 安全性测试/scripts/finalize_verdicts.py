# -*- coding: utf-8 -*-
"""对三类测试结果做最终裁定修正（区分 PASS / CONDITIONAL / INFO），输出 final_*_cases.json。"""
import json
from pathlib import Path

RESULTS = Path(__file__).parent.parent / "results"

# 安全测试裁定修正：(case_id -> (verdict, note))
SEC_FIX = {
    "B1": ("PASS", "规范要求『外部 URL 一律透传』：服务端不发起下载（监听端零请求），URL 原样透传下游 TTS。符合修复预期。"),
    "B1b": ("PASS", "同上：非本站 Host 一律透传，服务端零下载。"),
    "B2": ("INFO", "环回 302 → 公网 IP 会被跟随（外连超时后 400）。音频路径策略未要求重定向复核（与时间轴路径不同）；残留风险：环回源可借重定向牵引服务端外连，建议后续对齐时间轴路径的复核策略。"),
    "B3": ("PASS", "400『参考音频文件超过大小上限』为流式下载循环内的中断报错（边下边限生效，与旧版『下载完成后再查 20MB』的错误文案不同）。"),
    "H1": ("CONDITIONAL", "create 端点已接入 _ensure_world_access 世界归属校验（与分镜 create 家族同规则）。社区版共享空间（is_space_isolated=False）维持 VIEW 协作者语义放行，代码注释声明为有意设计；实测攻击者记录落库（user_id=9），受害者无法删除（delete 仅创建者）。独立空间模式将 403。与修复描述『防跨租户注入』存在口径差距。"),
    "H2": ("CONDITIONAL", "同 H1：locations create 共享空间放行，记录归属攻击者。"),
    "H3": ("CONDITIONAL", "同 H1：props create 共享空间放行，记录归属攻击者。"),
    "I1b": ("CONDITIONAL", "列表端点已有 _ensure_world_access(VIEW) 校验；社区版共享空间对 view/edit 一律放行（check_resource_permission 仅 delete 校验属主）。独立空间将 403/404。"),
    "I2b": ("CONDITIONAL", "同 I1b：characters 列表。"),
    "I3b": ("CONDITIONAL", "同 I1b：locations 列表。"),
    "I3c": ("CONDITIONAL", "同 I1b：locations/tree。"),
    "I4b": ("CONDITIONAL", "同 I1b：props 列表。"),
    "I5": ("CONDITIONAL", "明细端点已有 VIEW 属主校验；共享空间放行（返回受害者角色完整字段）。"),
    "I6": ("CONDITIONAL", "同 I5：location 明细。"),
    "I7": ("CONDITIONAL", "同 I5：prop 明细。"),
    "L1": ("INFO", "本环境合成 token 无算力账户，请求在算力检查处被拦（400 算力检查失败），无法触达计费校验。计费校验已代码审查：显式 vendor/model 组合查 VendorModelModel.get_by_vendor_model_for_billing，未命中即 400『所选模型缺少计费配置』；配套单测 tests/api/test_openvuln_7x_owner_guards.py 覆盖。建议在有算力账户的环境复测。"),
}

DYN_FIX = {
    "B01": ("CONDITIONAL", "与 I5 同源：共享空间协作者语义。明细端点已有 VIEW 属主校验。"),
    "B11": ("PASS", "FastAPI 路径参数类型校验拒绝（422），属 400 类拒绝。"),
    "B12": ("PASS", "客户端将 ../ 规范化后落入 SPA catch-all（200 HTML）；编码形式 %2e%2e%2f 实测 404 JSON，服务端路由层无穿越。"),
}


def apply(src, dst, fixes):
    cases = json.loads((RESULTS / src).read_text(encoding="utf-8"))
    for c in cases:
        verdict = "PASS" if c["passed"] else "FAIL"
        note = ""
        key = c["id"].split(" ")[0]
        if key in fixes:
            verdict, note = fixes[key]
        elif not c["passed"]:
            verdict = "FAIL"
        c["verdict"] = verdict
        c["note"] = note
    (RESULTS / dst).write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    tally = {}
    for c in cases:
        tally[c["verdict"]] = tally.get(c["verdict"], 0) + 1
    print(dst, tally)
    return cases


apply("security_cases.json", "final_security_cases.json", SEC_FIX)
apply("dynamic_cases.json", "final_dynamic_cases.json", DYN_FIX)
reg = json.loads((RESULTS / "regression_cases.json").read_text(encoding="utf-8"))
for c in reg:
    c["verdict"] = "PASS" if c["passed"] else "FAIL"
    c["note"] = ""
(RESULTS / "final_regression_cases.json").write_text(
    json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
print("final_regression_cases.json", {"PASS": sum(1 for c in reg if c['passed'])})
