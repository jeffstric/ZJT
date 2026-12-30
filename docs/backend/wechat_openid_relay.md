# 微信内 openid 中转（固定出口 IP）

> 状态：主站代码与中转节点已实施（2026-12-24，分支 `develop_3027`）。
> 方案原文见 `wechat_openid_relay_plan.md`；本文是**实际配置 + 运维手册**。安全约定：本文**不记录**真实中转公网 IP 与任何凭据，`<中转公网IP>` 为占位符，实际值只存在于私有部署记录（中转机 `/root/.openid_relay_credential`、主站 `config_prod.yml`）。

## 1. 背景与影响面

微信内（JSAPI）支付必须带 openid，服务端换取 openid 的唯一入口：

- `GET /api/wechat/get-openid` → `server.py::get_wechat_openid`
- 内部调用 `https://api.weixin.qq.com/sns/oauth2/access_token`

该接口属**公众号接口**，受公众号后台「API IP 白名单」约束：白名单非空时，仅白名单内 IP 可调用，否则返回 `40164 invalid ip ... not in whitelist`。主站出口 IP 不固定，一旦漂到白名单外，微信内支付会在「换 openid」这一步失败（用户表现为「点支付没反应」）。

全项目只有这一处调用 `api.weixin.qq.com`。下单（商户证书签名）、回调通知、验签/解密、算力入账**不受**公众号 IP 白名单影响，本方案**未改动**这些链路。

## 2. 架构

```
微信内浏览器          主站（出口 IP 不固定）        中转节点 <中转公网IP>        微信
    │ 1. 授权拿到 code     │                            │                        │
    ├────────────────────>│                            │                        │
    │                     │ 2. HTTP 代理 + CONNECT api.weixin.qq.com:443           │
    │                     │    （强制 Basic 认证；目标域名白名单）                    │
    │                     ├───────────────────────────>│                        │
    │                     │   ══ 端到端 TLS 密文隧道 ══ │ 3. 纯 TCP 转发          │
    │                     │<══════════════════════════>├───────────────────────>│
    │<────────────────────│ 4. openid                  │                        │
```

要点：

- 中转跑 **squid 正向代理**，只放行 `CONNECT api.weixin.qq.com:443`；TLS 由主站与微信**端到端**握手，squid 只转发字节，**看不到 appid / AppSecret / code / openid / access_token**。
- **强制认证 + 目标域名白名单**：即使代理凭据泄露，攻击者也只能转发到微信，无法把中转当通用跳板探测内网或访问其他站点。
- 中转**零密钥、零账户配置** → 天然支持多账户；每个商户主站各自带自己的 appId/AppSecret。
- 中转同时运行 frps：**严禁在中转上配置任何出站限制**（会打断 frp 转发）。目标限制全部由 squid ACL 实现。

## 3. 主站配置

统一走动态配置（DB 优先 + YAML 兜底），键路径 `pay.wxpay.openid_relay.*`，常量定义在 `config/constant.py::WechatOpenidRelayConstants`：

| 键 | 类型 | 默认 | 语义 |
|---|---|---|---|
| `pay.wxpay.openid_relay.enabled` | bool | `false` | **总开关**。false/未配置 = 完全走现有直连路径，行为零变化 |
| `pay.wxpay.openid_relay.proxy_url` | str | `''` | 中转代理地址，如 `http://user:pass@<中转公网IP>:13128`；中转启用 TLS 监听时为 `https://...`（**敏感**，含凭据） |
| `pay.wxpay.openid_relay.ca_bundle` | str | `''` | 中转自签证书的 CA 路径（仅 `proxy_url` 为 `https://` 时需要） |
| `pay.wxpay.openid_relay.timeout_seconds` | int | `30` | 含中转一跳的请求超时（**仅中转开启时生效**；关闭时固定 30s，与改动前一致） |
| `pay.wxpay.openid_relay.fallback_direct` | bool | `false` | 中转故障时是否回落直连，默认**不**回落 |
| `pay.wxpay.openid_relay.expected_egress_ip` | str | `''` | 巡检用：中转访问微信时的出口 IP（= 公众号白名单里填的那个） |

配置方式：

1. **管理台热切换（推荐）**：6 个键已注册在 `config/default_configs.py::DEFAULT_CONFIGS`。部署后调用一次 `POST /api/admin/config/init`（仅插入缺失键，不会覆盖已有值），即可在「系统配置」页编辑；DB 值即时生效（动态缓存 TTL 30s）。
2. **YAML**：`config_prod.base.yaml` 已加空默认值，`config.example.yml` 有带注释示例。真实 `proxy_url`（含凭据）**只写 `config_prod.yml`（已 gitignore），禁止提交**。改 YAML 需重启进程（`get_config()` 对 YAML 是永久缓存）。

### 3.1 行为表（`server.py::get_wechat_openid`）

| 场景 | 行为 |
|---|---|
| `enabled=false`（默认）或未配置 | **与改动前完全一致**：直连、不传 proxy、超时 30s |
| `enabled=true` + `proxy_url` 正常 | 经中转调用；成功则响应结构不变 |
| `enabled=true` 但 `proxy_url` 为空 | **503** + error 日志，**绝不静默直连** |
| 中转不可达 / 超时 / 认证失败（407） | **502**「openid 中转节点不可用」，默认不回落直连；仅 `fallback_direct=true` 才回落并打 WARNING |
| 微信返回 `40164` | 400 + `{"success": false, "message": ...}`，日志点明「中转出口 IP 不在公众号白名单」 |
| 微信返回 `40029`（code 无效） | 正常业务错误，**照旧**返回 |
| 成功 | `{"success": true, "openid", "access_token", "expires_in"}` 结构不变 |

日志约束（已由单测断言）：不打印 `secret`、完整 `params`、`code`、`openid`、`access_token`、代理凭据；只记是否命中中转、耗时、失败分类。

回滚：`pay.wxpay.openid_relay.enabled=false` 即回到现状（DB 动态配置即时生效，YAML 需重启），无需改代码。

## 4. 中转节点实际部署

| 项 | 实际值 |
|---|---|
| 系统 | Ubuntu 24.04.2 LTS，NTP 已同步 |
| squid | 6.14-0ubuntu0.24.04.5（**GnuTLS 构建**，见 §4.4） |
| 出口 IP | `<中转公网IP>`（`curl https://ifconfig.me` 与 `https://ipinfo.io/ip` 双确认） |
| 代理端口 | **TCP 13128**（非标准端口，避开 frp 的 80/443/7000/11442/11443 与常见扫描） |
| 认证 | Basic，账号 `openid_relay`，40 位随机十六进制口令；`/etc/squid/passwd`（`root:proxy` 640） |
| 明文凭据 | `/root/.openid_relay_credential`（600，仅 root 可读，用于轮换/核对） |
| 原始配置备份 | `/etc/squid/squid.conf.orig-openid-relay` |
| 托管 | systemd `squid.service` + `/etc/systemd/system/squid.service.d/override.conf`（`Restart=always`、`RestartSec=5`），已 `enable` |
| 日志 | `/var/log/squid/access.log`（`logfile_rotate 7` + 发行版 `/etc/logrotate.d/squid`）；只记 CONNECT 目标/字节/时间/客户端 IP/用户，**不记 payload** |
| 防爆破 | fail2ban 1.0.2，jail `squid-auth`（见 §4.3） |

### 4.1 实际 `/etc/squid/squid.conf`

```squid
http_port 13128

cache_effective_user proxy
cache_effective_group proxy
coredump_dir /var/spool/squid

dns_nameservers 223.5.5.5 119.29.29.29

# 注意：auth_param 必须定义在 proxy_auth ACL 之前，否则解析报
# "Cannot use proxy auth because no authentication schemes are fully configured."
auth_param basic program /usr/lib/squid/basic_ncsa_auth /etc/squid/passwd
auth_param basic children 5
auth_param basic realm openid-relay
auth_param basic credentialsttl 2 hours

acl SSL_ports port 443
acl CONNECT method CONNECT
acl wechat dstdomain api.weixin.qq.com
acl relay_auth proxy_auth REQUIRED
acl relay_maxconn maxconn 20

# 顺序敏感：deny all 必须放最后，否则等于开放代理
http_access deny !SSL_ports
http_access deny relay_maxconn
http_access allow CONNECT wechat relay_auth
http_access deny all

cache deny all

access_log /var/log/squid/access.log squid
logfile_rotate 7
visible_hostname openid-relay
```

### 4.2 凭据管理

```bash
# 轮换口令（会覆盖 /etc/squid/passwd 中该账号）
openssl rand -hex 20 > /root/.openid_relay_credential && chmod 600 /root/.openid_relay_credential
htpasswd -b -m /etc/squid/passwd openid_relay "$(tr -d '\r\n' < /root/.openid_relay_credential)"
systemctl reload squid        # 或 restart
# 轮换后必须同步更新主站 pay.wxpay.openid_relay.proxy_url

# 新增账户（按账户分发凭据，避免单点泄露牵连全部账户）
htpasswd -b -m /etc/squid/passwd <新账号> "$(openssl rand -hex 20)"

# 查看当前账号
cut -d: -f1 /etc/squid/passwd
```

### 4.3 fail2ban

- filter `/etc/fail2ban/filter.d/squid-auth.conf`：匹配 `TCP_DENIED/407`（认证失败），`datepattern = {^LN-BEG}EPOCH`（squid 默认日志为行首 epoch 时间戳）。
- jail `/etc/fail2ban/jail.d/openid-relay.local`：`maxretry=10`、`findtime=10m`、`bantime=30m`、`port=13128`、`banaction=nftables`、`backend=polling`。

```ini
# /etc/fail2ban/filter.d/squid-auth.conf
[Definition]
failregex = (?:^|\s)<HOST>\s+TCP_DENIED/407\s
datepattern = {^LN-BEG}EPOCH
ignoreregex =
```

```ini
# /etc/fail2ban/jail.d/openid-relay.local
[squid-auth]
enabled   = true
filter    = squid-auth
logpath   = /var/log/squid/access.log
backend   = polling
port      = 13128
protocol  = tcp
maxretry  = 10
findtime  = 10m
bantime   = 30m
banaction = nftables
ignoreip  = 127.0.0.1/8 ::1

# 本次不改动 SSH 现有行为：显式关闭发行版默认启用的 sshd jail
[sshd]
enabled = false
```
- **封禁范围已验证只作用于代理端口**：实际 nft 规则为
  `tcp dport 13128 ip saddr @addr-set-squid-auth reject with icmp port-unreachable`
  → frp（80/443/7000/11442/11443）与 SSH **不受影响**。
- 发行版默认启用的 `sshd` jail 已在本次**显式关闭**（不改动 SSH 现有行为）；需要 SSH 防爆破时把 `[sshd] enabled` 改为 `true`。
- 停用：`systemctl disable --now fail2ban`。
- 注意：主站出口 IP 不固定，若主站凭据配错反复 407，该出口 IP 会被临时封禁 30 分钟（属预期保护；凭据修好后换 IP 或 `fail2ban-client set squid-auth unbanip <ip>`）。

### 4.4 安全边界与可选加固

防线优先级：**认证（必须） > 目标域名白名单（必须） > 限速/审计（已做 maxconn + fail2ban） > 代理跳 TLS（可选）**。

- 代理那一跳当前是**明文**（Basic 头 + CONNECT 目标可见；业务数据仍在隧道内端到端 TLS，中转看不到）。方案评估为可接受。
- 若要加密代理跳（squid `https_port 13129 cert=... key=...`）：本机 squid 为 **GnuTLS 构建**（`squid -v` 显示 `--with-gnutls`），启用前必须先 `squid -k parse` 验证该构建是否支持 `https_port`；主站侧把 `proxy_url` 改为 `https://user:pass@中转:13129` 并配 `ca_bundle`（`server.py` 已支持 `httpx.Proxy(url, ssl_context=...)`）。**不引入 mTLS**。
- 定期看 `access.log`：**出现非 `api.weixin.qq.com` 的目标、或陌生用户名 = 入侵信号**（正常情况下被 ACL 拒绝；若出现成功记录说明配置有漏）。

### 4.5 端口与白名单（需登记项）

| 项 | 要求 | 状态 |
|---|---|---|
| 中转云安全组入站 | **TCP 13128 放行**。主站出口 IP 不固定 → 源建议 `0.0.0.0/0`（或主站出口 IP 段），防护靠认证 + 目标白名单 | **待开通**（从外部实测不通） |
| 公众号「API IP 白名单」 | 把 **`<中转公网IP>`** 加入**每个**相关公众号后台 | **待用户操作** |
| 中转出站 | **不做任何限制**（frp 依赖） | 已保持 |
| 中转入站其他端口 | 22（SSH）+ frp 80/443/7000/11442/11443 保持不变；未开放任何 squid 管理/统计端口 | 已确认 |

## 5. 上线步骤（生产）

1. 中转云安全组放行 **TCP 13128 入站**。
2. 各公众号后台把 `<中转公网IP>` 加入「API IP 白名单」。
3. 生产主站配置 `pay.wxpay.openid_relay.proxy_url`（管理台动态配置或 `config_prod.yml`），`expected_egress_ip` 填 `<中转公网IP>`，先保持 `enabled=false`。
4. 跑巡检脚本确认（见 §6）：期望 `40029` + 非微信目标被拒 + 出口 IP 一致。
5. 灰度：`enabled=true`，观察日志中 `openid 换取成功（relay=True，耗时 …）` 与失败分类。
6. 微信内实测 JSAPI 支付能拉起支付窗口并完成支付。

## 6. 巡检

```bash
# 主站执行（读配置；DB 不可用时自动回落 YAML）
comfyui_env=prod python scripts/verify_openid_relay.py
# 追加：中转侧直连查询出口 IP 并与 expected_egress_ip 比对
comfyui_env=prod python scripts/verify_openid_relay.py --relay-ssh aliyun1
# 不改配置临时验证
python scripts/verify_openid_relay.py --proxy-url http://user:pass@中转:13128 --app-id wx... --app-secret ...
```

判定：

| 结果 | 含义 |
|---|---|
| `40029 invalid code` | **正常**：中转出口 IP 在白名单内、AppSecret 有效 |
| `40164 invalid ip ... not in whitelist` | 中转出口 IP 不在公众号白名单（脚本会从 errmsg 解析微信侧看到的来源 IP 并与 `expected_egress_ip` 比对） |
| `40013` / `40125` | 配置问题：`pay.wxpay.appId` / `appSecret` 无效（**无法据此判断白名单**） |
| `407` / 连接失败 / 超时 | 中转不可达或凭据失效 |
| 非微信目标（`example.com`）**未被拒绝** | **危险**：目标域名白名单失效，中转可被当通用跳板，立即修 squid ACL |

退出码：`0` 全部正常；`1` 存在失败项；`2` 缺配置无法巡检。脚本不打印代理凭据、AppSecret、code、openid、access_token。

> **与方案 §7 的差异（实施时修正）**：方案要求「经中转访问 IP 回显服务比对 `expected_egress_ip`」，但中转只放行 `CONNECT api.weixin.qq.com:443`，经中转访问 `ifconfig.me` / `ipinfo.io` **必然被拒**（这是目标白名单的预期行为）。因此出口 IP 改由两种方式确认：① 微信 `40164` 报文里的来源 IP；② `--relay-ssh` 在中转上直连查询。**没有为巡检放宽目标白名单**（避免削弱「只能转发到微信」这一核心防线）。

## 7. 故障处理

| 现象 | 排查 |
|---|---|
| 微信内支付「点支付没反应」，日志 `40164` | 中转出口 IP 不在白名单：确认公众号后台白名单含 `<中转公网IP>`；中转上 `curl https://ifconfig.me` 复核出口 IP 是否变更 |
| 接口 502「openid 中转节点不可用」 | 中转不可达/凭据失效：主站 `curl -x` 复测；中转 `systemctl status squid`、`tail /var/log/squid/access.log`；确认 407 → 凭据是否已轮换未同步 |
| 接口 503 | `enabled=true` 但 `proxy_url` 为空，补配置 |
| 主站日志出现 `relay=False` 且此前开着中转 | 触发了 `fallback_direct=true` 回落，查 WARNING |
| 中转 access.log 出现非微信目标/陌生用户 | 入侵信号：立即轮换凭据、检查 squid ACL 与 fail2ban 状态 |

应急：`fallback_direct=true` 可临时回落直连（会掩盖「IP 不在白名单」类真因，排查完记得关回）；建议主备两个中转，故障时改 `proxy_url` 热切（DB 动态配置即时生效）。

## 8. 本次实施验证记录（2026-12-24）

已验证：

- 中转本机：无凭据 → 407；错误凭据 → 407；正确凭据 + 微信目标 → `TCP_TUNNEL/200`（微信正常应答）；正确凭据 + 非微信目标 CONNECT → 403；明文 HTTP → 403。
- 出口 IP：`<中转公网IP>`（中转直连双服务确认）。
- frp：`frps` active，80/443/7000/11442/11443 全部正常监听；中转未配置任何出站限制。
- fail2ban：filter 命中 407 行、epoch 时间戳可解析；试封 `203.0.113.7` 后 nft 规则仅 `dport 13128`，解封后规则清零。
- 主站单测 `tests/api/test_wechat_openid_relay.py` 13 项全绿（关闭零变化 / 开启传 proxy / https 代理带 ssl_context / 503 / 502 不回落 / fallback 回落 + WARNING / 40164 / 40029 / 成功结构 / 日志无敏感值）。
- 回归：`tests/utils/test_wechat_pay_callback_verify.py`、`tests/api/test_wechat_payment_callback_retry.py` 全绿；CI lint（`lint_blocking_calls.py`、`lint_migration_names.py`、`lint_tool_executor_signature.py`、`lint_frontend_xss.py`）通过。
- 端到端（经 SSH 本地转发模拟主站→中转）：主站 `httpx` 代理路径打通，非微信目标被拒、明文 HTTP 被拒、中转出口 IP 与期望一致。

未验证 / 待办：

- **外网 TCP 13128 入站未放行**（云安全组），从主站/外部直连不通。
- **公众号白名单未加 `<中转公网IP>`**；本机 `config_prod.yml` 的 appId/appSecret 为占位值（8 位 `wxfc****`），本地无法验证 `40029`/`40164`。
- 生产主站尚未配置 `proxy_url`、未开启 `enabled`；微信内 JSAPI 实付未验证。
- 可选：代理跳 TLS（`https_port`）未启用（见 §4.4）。

## 9. 相关文件

| 文件 | 说明 |
|---|---|
| `server.py::get_wechat_openid` | 唯一改动点：中转代理 + 错误分类 |
| `config/constant.py::WechatOpenidRelayConstants` | 键名/默认值/微信错误码/状态码/文案 + `parse_bool` |
| `config/default_configs.py` | 6 个配置键注册（管理台热切换） |
| `config.example.yml` / `config_prod.base.yaml` | 示例与空默认值 |
| `requirements.txt` | `httpx>=0.26.0`（`proxy=` 参数自 0.26 起） |
| `tests/api/test_wechat_openid_relay.py` | 行为表单测 |
| `scripts/verify_openid_relay.py` | 巡检脚本 |
| 中转 `/etc/squid/squid.conf` | 代理配置（备份：`squid.conf.orig-openid-relay`） |
| 中转 `/etc/fail2ban/{filter.d/squid-auth.conf,jail.d/openid-relay.local}` | 防爆破 |
