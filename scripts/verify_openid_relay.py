# -*- coding: utf-8 -*-
"""openid 中转节点巡检脚本（主站执行）。

用法：
    comfyui_env=prod python scripts/verify_openid_relay.py
    comfyui_env=prod python scripts/verify_openid_relay.py --relay-ssh aliyun1
    python scripts/verify_openid_relay.py --proxy-url http://user:pass@中转IP:端口 \
        --app-id wx... --app-secret ... --expected-egress-ip 1.2.3.4

检查项：
  1. 经中转用【假 code】调 sns/oauth2/access_token：
     - 40029 → 正常（中转出口 IP 在公众号白名单内、AppSecret 有效）
     - 40164 → 中转出口 IP 不在公众号「API IP 白名单」（从 errmsg 解析微信侧看到的
       来源 IP，并与 expected_egress_ip 比对）
     - 407 / 连接失败 / 超时 → 中转不可达或凭据失效
  2. 用有效凭据 CONNECT 非微信目标（example.com:443）→ 必须被 squid 拒绝
     （目标域名白名单回归检查，防止中转被当通用跳板）
  3. 明文 HTTP 走代理 → 必须被拒绝（只放行 CONNECT）
  4. （可选 --relay-ssh）登录中转执行 curl 取出口 IP，与 expected_egress_ip 比对

说明：中转只放行 CONNECT api.weixin.qq.com:443，因此**无法**经中转访问 IP 回显
服务；出口 IP 需靠检查项 1（40164 报文里的来源 IP）或检查项 4（中转侧直连查询）确认。

退出码：0 = 已执行检查全部正常；1 = 存在失败项；2 = 缺参数/配置无法巡检。

安全：脚本不打印代理凭据、AppSecret、code、openid、access_token。
"""

import argparse
import asyncio
import os
import re
import ssl
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx

WECHAT_OPENID_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"
FAKE_CODE = "verify_openid_relay_fake_code"
NON_WECHAT_HTTPS_URL = "https://example.com/"
NON_WECHAT_HTTP_URL = "http://example.com/"
ERRCODE_INVALID_CODE = 40029
ERRCODE_IP_NOT_IN_WHITELIST = 40164
# 配置问题（与中转无关）：appId / appSecret 无效
ERRCODE_INVALID_APPID = 40013
ERRCODE_INVALID_APPSECRET = 40125
RELAY_TIMEOUT_SECONDS = 15.0
SSH_TIMEOUT_SECONDS = 20
IP_IN_ERRMSG_RE = re.compile(r"invalid ip ([0-9.]+)")


def _mask_proxy_url(proxy_url: str) -> str:
    """脱敏代理地址中的凭据，避免凭据进终端/日志。"""
    try:
        parts = urlsplit(proxy_url)
    except ValueError:
        return "<invalid proxy url>"
    if parts.username or parts.password:
        host = parts.hostname or ""
        if parts.port:
            host = "%s:%s" % (host, parts.port)
        return urlunsplit((parts.scheme, "***:***@" + host, parts.path, parts.query, parts.fragment))
    return proxy_url


def _build_proxy(proxy_url: str, ca_bundle: str):
    """与 server.py::get_wechat_openid 保持一致：https 代理跳用自签 CA 校验。"""
    if proxy_url.startswith("https://"):
        return httpx.Proxy(proxy_url, ssl_context=ssl.create_default_context(cafile=ca_bundle or None))
    return proxy_url


async def _check_wechat(proxy, app_id: str, app_secret: str):
    """经中转用假 code 调微信接口。返回 (ok, 说明, 微信侧看到的来源 IP 或 '')。"""
    params = {
        "appid": app_id,
        "secret": app_secret,
        "code": FAKE_CODE,
        "grant_type": "authorization_code",
    }
    try:
        async with httpx.AsyncClient(proxy=proxy, timeout=RELAY_TIMEOUT_SECONDS) as client:
            response = await client.get(WECHAT_OPENID_URL, params=params)
    except httpx.TransportError as exc:
        return False, "中转不可达或凭据失效（%s）" % type(exc).__name__, ""

    if response.status_code == 407:
        return False, "中转返回 407：代理认证失败（凭据错误或未携带）", ""
    if response.status_code != 200:
        return False, "中转返回非 200（HTTP %s），微信接口未被调用" % response.status_code, ""
    try:
        result = response.json()
    except ValueError:
        return False, "中转返回的响应不是 JSON", ""

    if "openid" in result:
        return False, "假 code 竟然换到了 openid（不应发生，请检查脚本参数）", ""

    errcode = result.get("errcode")
    errmsg = result.get("errmsg", "") or ""
    if errcode == ERRCODE_INVALID_CODE:
        return True, "40029 invalid code：中转出口 IP 已通过白名单、AppSecret 有效", ""
    if errcode == ERRCODE_IP_NOT_IN_WHITELIST:
        matched = IP_IN_ERRMSG_RE.search(errmsg)
        seen_ip = matched.group(1) if matched else ""
        return (
            False,
            "40164：中转出口 IP 不在公众号「API IP 白名单」（微信侧看到来源 IP=%s）"
            % (seen_ip or "未知"),
            seen_ip,
        )
    if errcode == ERRCODE_INVALID_APPID:
        return False, "40013 invalid appid：配置的 pay.wxpay.appId 无效（配置问题，无法据此判断白名单）", ""
    if errcode == ERRCODE_INVALID_APPSECRET:
        return False, "40125 invalid appsecret：配置的 pay.wxpay.appSecret 无效（配置问题，无法据此判断白名单）", ""
    return False, "微信返回未预期错误：errcode=%s" % errcode, ""


async def _check_non_wechat_https_denied(proxy):
    """用有效凭据 CONNECT 非微信目标：必须被拒（否则中转可被当通用跳板）。"""
    try:
        async with httpx.AsyncClient(proxy=proxy, timeout=RELAY_TIMEOUT_SECONDS) as client:
            response = await client.get(NON_WECHAT_HTTPS_URL)
    except httpx.TransportError as exc:
        return True, "非微信目标被拒绝（%s）：目标域名白名单生效" % type(exc).__name__
    return (
        False,
        "危险：非微信目标 example.com 未被拒绝（HTTP %s），中转可被当通用跳板！"
        % response.status_code,
    )


async def _check_plain_http_denied(proxy):
    """明文 HTTP 走代理：必须被拒（只放行 CONNECT）。"""
    try:
        async with httpx.AsyncClient(proxy=proxy, timeout=RELAY_TIMEOUT_SECONDS) as client:
            response = await client.get(NON_WECHAT_HTTP_URL)
    except httpx.TransportError as exc:
        return True, "明文 HTTP 被拒绝（%s）：只放行 CONNECT" % type(exc).__name__
    if response.status_code in (403, 407):
        return True, "明文 HTTP 被拒绝（HTTP %s）：只放行 CONNECT" % response.status_code
    return False, "危险：明文 HTTP 未被拒绝（HTTP %s）" % response.status_code


def _check_relay_egress_ip(ssh_alias: str, expected: str):
    """可选：登录中转直连查询出口 IP（不经代理，中转自身出网）。"""
    remote_cmd = "curl -s -m 10 https://ifconfig.me || curl -s -m 10 https://ipinfo.io/ip"
    cmd = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10",
        ssh_alias,
        remote_cmd,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=SSH_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False, "SSH 取出口 IP 超时"
    except OSError as exc:
        return False, "无法执行 ssh：%s" % exc

    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0 or not stdout:
        return False, "SSH 取出口 IP 失败（exit=%s）" % proc.returncode
    ip = stdout.splitlines()[-1].strip()
    if expected and ip != expected:
        return False, "中转出口 IP=%s 与 expected_egress_ip=%s 不一致（白名单需更新）" % (ip, expected)
    if expected:
        return True, "中转出口 IP=%s（与 expected_egress_ip 一致）" % ip
    return True, "中转出口 IP=%s（未配置 expected_egress_ip，仅记录）" % ip


def _report(tag: str, ok: bool, message: str) -> bool:
    print("[%s] %s" % (tag, message))
    return ok


async def _main_async(args) -> int:
    from config.config_util import get_dynamic_config_value

    def _cfg(key, default=""):
        return get_dynamic_config_value("pay", "wxpay", "openid_relay", key, default=default)

    proxy_url = (args.proxy_url or str(_cfg("proxy_url") or "")).strip()
    ca_bundle = (args.ca_bundle or str(_cfg("ca_bundle") or "")).strip()
    app_id = (args.app_id or str(get_dynamic_config_value("pay", "wxpay", "appId", default="") or "")).strip()
    app_secret = (args.app_secret or str(get_dynamic_config_value("pay", "wxpay", "appSecret", default="") or "")).strip()
    expected_ip = (args.expected_egress_ip or str(_cfg("expected_egress_ip") or "")).strip()
    enabled_raw = _cfg("enabled", False)

    print("中转开关 pay.wxpay.openid_relay.enabled = %r" % (enabled_raw,))
    if not proxy_url:
        print("[SKIP] 未配置 proxy_url（也未传 --proxy-url），无法巡检")
        return 2
    print("中转代理：%s" % _mask_proxy_url(proxy_url))
    if expected_ip:
        print("期望出口 IP：%s" % expected_ip)

    try:
        proxy = _build_proxy(proxy_url, ca_bundle)
    except (ValueError, OSError, ssl.SSLError) as exc:
        print("[FAIL] 代理地址或 CA 配置无效：%s" % type(exc).__name__)
        return 1

    failures = 0

    if not app_id or not app_secret:
        print("[SKIP] 未取到 pay.wxpay.appId/appSecret，跳过微信接口检查（可用 --app-id/--app-secret 覆盖）")
    else:
        ok, message, seen_ip = await _check_wechat(proxy, app_id, app_secret)
        if not _report("OK" if ok else "FAIL", ok, "微信 openid 接口：%s" % message):
            failures += 1
        if seen_ip and expected_ip and seen_ip != expected_ip:
            print("[FAIL] 微信侧看到的来源 IP=%s 与 expected_egress_ip=%s 不一致（白名单需更新）"
                  % (seen_ip, expected_ip))
            failures += 1

    ok, message = await _check_non_wechat_https_denied(proxy)
    if not _report("OK" if ok else "FAIL", ok, "目标域名白名单：%s" % message):
        failures += 1

    ok, message = await _check_plain_http_denied(proxy)
    if not _report("OK" if ok else "FAIL", ok, "只放行 CONNECT：%s" % message):
        failures += 1

    if args.relay_ssh:
        ok, message = _check_relay_egress_ip(args.relay_ssh, expected_ip)
        if not _report("OK" if ok else "FAIL", ok, "中转出口 IP：%s" % message):
            failures += 1

    if failures:
        print("\n巡检结果：%d 项失败" % failures)
        return 1
    print("\n巡检结果：全部正常")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="openid 中转节点巡检（主站执行）")
    parser.add_argument("--proxy-url", default="", help="覆盖配置中的中转代理地址（含凭据）")
    parser.add_argument("--ca-bundle", default="", help="覆盖配置中的中转自签 CA 路径")
    parser.add_argument("--app-id", default="", help="覆盖配置中的公众号 appId")
    parser.add_argument("--app-secret", default="", help="覆盖配置中的公众号 appSecret")
    parser.add_argument("--expected-egress-ip", default="", help="覆盖配置中的期望中转出口 IP")
    parser.add_argument("--relay-ssh", default="", help="可选：SSH 别名/地址，用于在中转上直连查询出口 IP")
    args = parser.parse_args()
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    sys.exit(main())
