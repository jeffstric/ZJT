# 上传素材接入 CDN mapping 方案

## 背景

生产带宽调查（2026-09，access.log 全量统计）发现：`/upload/` 请求中约 79% 已通过
`cdn_redirect_middleware` 302 到七牛 CDN，但仍有两类链路 **100% 本地直出**（从本机经
frp 隧道全量吐出，挤占 ECS 5~8.3Mbps 出带宽）：

| 链路 | 直出请求数 | 原因 |
|---|---|---|
| `/upload/workflow/{uid}/`（用户上传素材） | 20,339 | 上传接口保存文件后直接返回本地 URL，从不建 `media_file_mapping` |
| `/upload/tts/result_audio/`（TTS 配音结果） | 14,855 | `audio_task.py` 拼完 `result_url` 入库即结束，无 mapping 链路 |

## 改动内容

### 1. `model/media_file_mapping.py`

`MediaFileEntity` 新增枚举 `TTS = 7`（配音音频），`get_entity_name` / `from_entity_name`
同步补充。纯代码层枚举，无表结构变更，无需迁移。

### 2. `utils/media_mapping_util.py` 新增 `register_uploaded_file_mapping()`

上传素材落盘后的通用注册入口：

- 门控：`server.auto_upload_to_cdn` 关闭时直接返回 `None`（与既有链路一致）
- 查重：同 `local_path` 已有 mapping 则复用返回（防御性兜底）
- `MediaFileMappingModel.create(cloud_path=None)` → `CDNUtil.trigger_cdn_upload()`（模块级
  线程池 fire-and-forget，不阻塞调用方）
- **整体 try/except：任何失败只记 warning，绝不影响上传主流程**

### 3. `server.py` `_save_user_asset()`

workflow 素材写盘后用 `utils/media_mapping_util.upload_local_path()` 计算规范相对路径
（**相对项目根、带 `upload/` 前缀的 POSIX 路径**，如 `upload/workflow/12/xxx.png`），
注册 `entity_type=WORKFLOW`、`policy_code=NEVER_EXPIRE`（用户长期资产）。
该函数经 `asyncio.to_thread` 在工作线程执行，同步 DB 调用不阻塞事件循环。

> **路径前缀约定（事故教训）**：中间件查询（请求 path `lstrip("/")`）与
> `trigger_cdn_upload`（项目根拼接定位文件）都要求 `upload/` 前缀。曾因用 upload 根
> 做 `relpath` 基准导致前缀缺失，注册永不命中、CDN 上传定位不到文件，整条卸载链路
> 静默失效。该口径已收敛到 `upload_local_path()` 单一出口，
> `tests/cdn/test_upload_local_path.py` 用真实文件系统做三方约定回归。

### 4. `task/audio_task.py` TTS 结果

`result_url` 拼好后用 `extract_local_path_from_url()` 提取 `upload/tts/result_audio/xxx`
（`tts.upload_url` 配置为 `/upload/` 形式 URL 时才非空），以 `entity_type=TTS`、
`policy_code=NEVER_EXPIRE` 注册；async 上下文用 `asyncio.to_thread` 包裹。
source_id 记录 ai_audio 的 task_id。

> **部署前提（共享卷）**：配音音频由远端 TTS 服务落盘（`audio_task.py` 的
> `UPLOAD_DIR`），本服务须经共享卷/符号链接让 `<项目根>/upload/tts/result_audio/`
> 读到同一批文件，`trigger_cdn_upload` 才能上传成功。本地文件不存在时注册被跳过
> （避免产出 `cloud_path` 永远为 NULL 的死记录），日志输出
> `TTS 音频本地不可读...跳过 CDN 注册` 提示检查共享卷配置；播放仍走本地直出回退，
> 不影响配音任务。无共享卷环境（Windows 本机开发、独立部署）由第 8 节的
> 「本地加标」下载回退补齐：注册前先把远端音频下载回该目录。

### 5. `server.py` `/api/download` 本站 `/upload/` URL 改写为 CDN（2026-10）

**事故背景**：火山 TTS（`build_public_audio_url`）返回
`http://{server.host}/upload/tts/volcengine/xxx.mp3` 完整 URL。前端
`downloadWithAuth` 调 `/api/download` 时，该 URL 三个分支全不命中：
本地分支只认 `/upload/cache/` 相对路径、CDN 分支只认七牛域名，落入代理
下载分支后 httpx 默认不跟随 `cdn_redirect_middleware` 的 302，
`raise_for_status()` 直接抛 `Redirect response '302 Found'`——下载必败；
即使跟随，也是"服务器从七牛拉回全量字节再吐给浏览器"，违背本方案初衷。

**改动**：新增 `_rewrite_site_upload_url_to_cdn()`（server.py），在
`download_image` 入口处调用：

- 判定与中间件同款：path 以 `/upload/` 开头 + host 属于本站
  （`server.host` 或请求 Host 头，协议无关）+ mapping 存在且 `cloud_path`
  非空（DB 查询经 `asyncio.to_thread`，不阻塞事件循环）
- 命中则改写为 `https://{qiniu_long_term.cdn_domain}/{cloud_path}`，交给
  既有"CDN 重签名（attname 参与签名）→ 302 / format=json"分支，
  浏览器直连七牛下载（带 `Content-Disposition: attachment`），媒体流量不过本服务
- 未命中（未注册/上传未完成/非本站域名）原样返回。磁盘上存在的本站
  `/upload/` 文件（相对路径，或 `localhost` / `127.0.0.1` / `::1` /
  `0.0.0.0` 绝对地址，含时间轴素材包 `/upload/draft/` 与成品视频
  `/upload/timeline_video_export/`）由本地分支 `FileResponse` 直接返回，
  **不再代理环回地址**（代理会被 SSRF 收口拒绝，400「不允许代理内网/环回/保留地址」）。
  环回地址文件不存在返回 404，路径穿越返回 400。公网本站地址且本地无文件时
  仍降级代理；代理遇 302 由 `_safe_proxy_fetch` 逐跳复核后再跟随

测试：`tests/api/test_download_site_upload_url.py`（5 用例：改写后签名返回 /
cloud_path 作 key / 无映射走代理 / 非本站域名不查库 / 相对路径回归）。

### 6. 前端 `downloadWithAuth` 本站 `/upload/` 路径改走重签名通道（2026-10，develop_f1090）

**事故背景**：视频工作流图片节点，上传图点"下载"会跳转到标签页展示图片而非下载。
上传接口返回的本站绝对 URL（`http://{host}/upload/workflow/{uid}/x.jpg`）经
`unwrapMediaUrl` 归一为相对路径后命中 `<a download>` 直下分支；但
`cdn_redirect_middleware` 会把该请求 302 到跨域 CDN，浏览器对跨域重定向
丢弃 `download` 属性，直接导航展示。图片节点"生成结果"另有第二个问题：
结果名（"生成结果1"）无扩展名，CDN `attname` 原样透传，下载出的文件无后缀。

**改动**（`web/js/download_attachment.js`）：

- `/upload/` 开头的同源相对路径不再 `<a download>` 直下，统一改走
  `/api/download?format=json` 重签名通道（后端 `_rewrite_site_upload_url_to_cdn`
  改写 CDN 域名 + attname 强制附件下载）；其余同源相对路径（如 `/files/*.pdf`）
  保持直下不受影响
- 进 `/api/download` 的相对路径补全为绝对 URL（后端改写分支需要 netloc）；
  唯 `/upload/cache/` 保持相对路径——后端本地文件分支按该前缀识别，
  FileResponse 自带 attachment 头，映射缺失时省一次全量代理
- 新增 `ensureDownloadExtension(name, url, fallbackExt)` 并挂到 `window`：
  文件名无图片扩展名时依次从 URL 路径段提取、按 fallback（png）兜底。
  图片节点下载按钮已接入（`web/js/image_node.js`）

测试：`web/js/download_attachment.test.js`（9 用例，vitest：通道选择 5 +
扩展名兜底 4）。

### 7. 工作流素材前端直传七牛（2026-11，省服务器进出带宽 + 根治播放换源竞态）

**事故背景**（2026-11-02 线上调查）：multipart 上传返回 plain URL 后，
异步七牛上传约 2s 才置位 `cloud_path`，视频元素播放会话内经历
"本地 206（经 frp）→ 突然 302 到 CDN"的服务中换源，Chromium 媒体管线在该
窗口内加载失败后不自恢复，且前端 play()/error 全部静默吞错——用户看到
"上传成功但无法播放"。同时用户上传 18MB（frp 入）+ 服务器传七牛 18MB
（ECS 出，计费大头）双份带宽都花在了中转上。

**方案**（浏览器直传，服务器只做确认与落主副本）：

```
upload-token（token 绑定 key + fsizeLimit + insertOnly + returnBody，30min 过期）
  → 浏览器 XHR 直传七牛（进度可观测，不经服务器）
  → upload-confirm：七牛 stat 核实 → 签名 URL 流式回源下载到本地素材目录
    （临时文件 + 大小上限 + 魔数校验 + os.replace 原子落盘）
    → 落盘成功才插入 media_file_mapping（cloud_path 直接置位）
    → 返回与 multipart 同款的本站永久 URL（永不过期）
```

- **本地为主副本、CDN 为加速层**：用户要求"下载到本地后才入库"，保证
  `media_file_mapping.local_path` 永远有本地文件兜底（七牛丢文件/CDN 故障时
  plain URL 仍可本地直出），mapping 语义与 multipart 链路完全一致
- **竞态根治**：mapping 建立时 CDN 上已有文件，首个播放请求直接 302 命中，
  不存在"本地 206→302"中途换源窗口
- **带宽账**：服务器出带宽（上传七牛）18MB→0，frp 入（用户上传）18MB→0，
  服务器入（回源下载，云厂商入方向廉价）18MB
- **降级链**：`server.auto_upload_to_cdn=false` 时 token 返回
  `data.direct_upload=false`（reason=cdn_disabled），前端走原有 multipart；
  TIFF 同样降级（reason=tiff_unsupported，转码只能发生在回源下载后，key 已
  固定 .tif 会与转码产物脱节）；token/XHR/confirm 任一环节失败前端均静默
  降级 multipart（console.warn 留痕），旧服务端 404 亦自然降级（滚动发布兼容）

**改动**：

- `config/constant.py`：`WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT`（回源下载
  wait_for 硬上限 300s）、`WORKFLOW_DIRECT_DOWNLOAD_HTTP_TIMEOUT`（httpx 单次
  读空闲超时 60s——注意非总时长，线程不可取消只能靠它收敛）
- `utils/file_storage/`（**端点层面向接口，不绑定存储品牌**）：
  - `BaseFileStorage` 新增两个默认方法：`stat()`（返回 None）、
    `get_browser_upload_info(key, max_bytes, expires)`（返回 None = 该后端
    不支持浏览器直传，端点自动降级 multipart）。换 OSS/S3 等后端只需实现
    `get_browser_upload_info`（OSS PostObject / S3 presigned PUT），端点零改动
  - `QiniuFileStorage.get_browser_upload_info()`：颁发绑定 key + fsizeLimit +
    insertOnly + returnBody 的 form 直传凭证。insertOnly=1 禁止覆盖同一 key：
    confirm 成功后 `cdn_redirect_middleware` 按 cloud_path 302，不再重做魔数
    校验。七牛协议细节（UC 区域查询 URL、占位符语法、
    `DEFAULT_BROWSER_UPLOAD_HOST`）全部封装在本实现内
  - `QiniuFileStorage._resolve_browser_upload_host()`：构造参数 `upload_host`
    覆盖 → 七牛 UC `GET /v4/query` 按 `hosts[0].up.domains`（空则 `up.old`）
    解析上传域名（进程内按 (AK, bucket) 二元组缓存，同 AK 不同桶区域可能不同；
    非 2xx、旧版 `up.acc.main` 或没有域名时不写缓存）→ 默认华东
    `upload.qiniup.com`（UC 失败且桶不在华东时直传会 400，前端自动降级
    multipart 兜底；可用 `file_storage.{section}.upload_host` 配置固定，
    factory 透传构造）
  - `QiniuFileStorage.stat()`：BucketManager 核实文件存在/大小，防伪造 confirm
  - `factory.py`：透传 section 配置的 `upload_host`。`_load_config` 的 DB
    动态覆盖包含 `upload_host`，实例缓存键也包含它，只改直传域名会换新实例
- confirm 回源统一走 `cdn_domain` 私有下载 URL（`get_download_url(key, expires=...)`，
  签名本地计算，不发网络请求），每次 confirm 产生一次 CDN 下行。下载 URL 构造失败时
  confirm 返回 502。**源站方案已废弃**（2026-12-30，develop_1230_fix_cdn）：曾用七牛源站
  管理下载（`GET https://<ioHost>/getfile/<urlsafe_b64(bucket:key)>` +
  `Authorization: QBox <token_of_request>`，io 域名取 `Region.get_io_host` 按 bucket 缓存），
  但 `iovip.qbox.me` / `iovip-z1` / `iovip-z2` 已被七牛下线，恒定返回
  `404 {"error":"no such domain"}`，自 2026-11-04 上线起 confirm 100% 失败
  （dev 358 次、生产 1165 次失败，零成功）。UC v4 另有 `io_src` 源站域名
  `<bucket>.kodo-<region_alias>.qiniucs.com`（不产生 CDN 下行，但计 Kodo 外网流出流量），
  其签名有效期必须 < 300s（≥360s 报 `RequestExpiresTooSkewed`），与 confirm 超时同量级、
  边界过紧，未采用。
- 调度任务 `cleanup_orphan_workflow_uploads`（默认 6 小时）先把
  `upload/workflow/` 前缀、没有 `media_file_mapping`、且 putTime 早于 24 小时的对象
  挪到 `wait_delete/YYYY-MM-DD/<原 key>`，不覆盖已存在的目标。满 7 天后才按目录日期
  真正删除。单次列举上限 2000，挪走和删除各自上限 200。putTime 缺失、日期解析不了，
  或查询 mapping 失败的对象不动。移动失败时原文件留在原地。
- `server.py`：`POST /api/video-workflow/upload-token`（key=`upload/workflow/{uid}/...`
  绑定登录用户 + 扩展名白名单 + 大小预校验（含 size<=0 拒绝）+ `getattr`
  防御鸭子类型存储，同 world-upload-token 先例）、
  `POST /api/video-workflow/upload-confirm`（key 归属校验防跨用户/路径穿越、
  stat 核实、回源下载、幂等）、`_download_cdn_asset_to_local()`（同步实现，
  `asyncio.wait_for(loop.run_in_executor(专用线程池, ...))` 包裹；**confirm
  专用长寿线程池**隔离默认执行器——线程不可取消，慢速滴流下载存活超 wait_for
  不会拖累其他 to_thread；临时文件名带 uuid，同 key 并发 confirm 不互写）
- `utils/media_mapping_util.py`：`register_direct_uploaded_mapping()`——
  cloud_path 直接置位、不触发 `trigger_cdn_upload`、幂等复用
- `web/js/api.js`：`uploadFile()` 优先 `uploadFileDirectToCdn()`（token → XHR
  直传 → confirm），失败降级走原 multipart 路径；认证仍走 Authorization 头
  （红线14），上传凭证只进存储 form 体（直传协议要求）

测试：`tests/api/test_workflow_direct_upload.py`（18 用例：token 降级/颁发/
白名单/超限/非法 size/TIFF/不支持后端、confirm 跨用户/穿越/白名单/stat 缺失/
成功落盘注册/下载 URL 构造失败 502/幂等/超限）+ `tests/cdn/test_register_direct_uploaded_mapping.py`
（5 用例）+ `tests/utils/test_qiniu_storage.py`（直传信息颁发含 insertOnly/
基类默认 None/域名解析覆盖/UC v4 domains 缓存/domains 为空走 up.old/
旧版 up.acc.main 不解析且不缓存/UC 失败回退）。

### 8. TTS 配音「本地加标」：远端音频补下载回本机（2026-11-28，develop_f1251）

**背景**：TTS 合成委托给远端 IndexTTS 服务（`tts.api_url`，Linux ECS），
WAV 在远端落盘（`audio_task.py` 的 `UPLOAD_DIR` 是发给远端的指令路径），
Windows 本机/无共享卷环境从来没有音频文件。此前 §4 的 AIGC 两层标识
（隐式元数据 + 开头节奏提示音）、CDN mapping 注册、分镜时长探测三步全部
静默跳过（日志「文件不存在」「烧录跳过」「跳过 CDN 注册」）。播放不受影响
（`result_url` 由远端 nginx 直出），但带标文件缺失意味着成片导出与 CDN
分发源未携带 AIGC 标识。

**改动**（`task/audio_task.py`，在 AIGC 标识挂点之前插入补下载，不新建平行链路）：

- `result_url` 构造提前到标识前，成功分支调用
  `_ensure_local_tts_audio()`：本机已有文件（共享卷/本机落盘部署）原样返回；
  否则调用 `_download_tts_audio_to_local()` 下载
  `tts.upload_url + <filename>` 到
  `resolve_upload_url_to_local_path(result_url)`（即
  `<项目根>/upload/tts/result_audio/<filename>`，含拒绝绝对路径/dot
  segment/反斜杠的安全校验）
- 下载实现：异步 `httpx.AsyncClient` 流式下载（非阻塞红线，禁止同步
  requests），显式 `httpx.Timeout`（常量 `config/tts_constants.py`
  `TtsAudioDownloadConstants.TIMEOUT_SECONDS=120`），响应体大小上限
  `MAX_BYTES=100MB`（Content-Length 预检 + 流式累计双保险），临时文件 +
  `os.replace` 原子落盘（先例 `aigc_marking._atomic_replace`），
  try/finally 清理临时文件
- **降级口径**：HTTP 错误/超时/落盘失败/URL 非法只打 WARNING 返回 None，
  `audio_file_path` 保持原值，后续 mark/burn/register 的「文件不存在则
  跳过」既有逻辑自然兜底，不阻断配音交付
- 下载无条件执行（在 `AIGC_MARK_ENABLED`/opt-out 判断之前）：即使标识
  被跳过，CDN 注册与分镜时长探测仍受益于本地文件
- 成功后既有链路零改动全部生效：隐式标识（wav 元数据）、显式开头节奏
  提示音（重编码只发生在本机副本，远端原始文件与 `result_url` 落库值
  均不变）、CDN mapping 注册（`_tts_file_exists` 为 True）、ffprobe
  时长探测（顺带修复 Windows 上探测失败）。公网试听 URL 返回的远端原始
  文件保持无标（试听属交互场景，边界用户已接受）
- 新增常量 `config/tts_constants.py`（参考 `volcengine_tts_constants.py`
  风格）；`UPLOAD_DIR` 硬编码保持不动（仍是发给远端 TTS 的指令路径）

测试：`tests/task/test_audio_task_tts_download.py`（15 用例，mock httpx
不真发网络请求：下载成功落盘/HTTP 404/超时/落盘异常/超上限/本地已有短路/
穿越 URL 拒绝/显式超时常量、挂点三分支切换语义、真实
`resolve_upload_url_to_local_path` 映射与穿越拒绝）。

### 9. upsert 返回 0 导致 CDN mapping 互相覆盖（2026-12-11 修复）

**现象**：`submit-to-database` 反复调用时，同一批道具/角色图片被反复上传七牛云
（当日 27885 次上传，去重后仅 512 个文件，单文件最高 463 次）。

**根因链**：

1. `PropsModel` / `CharacterModel` / `LocationModel` 的 `create_or_update` 用
   `INSERT ... ON DUPLICATE KEY UPDATE` + `execute_insert()` 取 `cursor.lastrowid`。
   MySQL 在**更新已有行**时不刷新 `LAST_INSERT_ID()`，而本项目用 DBUtils 连接池
   （连接复用），`lastrowid` 实测恒为 **0**。
2. `api/script_writer.py` 把这个 0 当 `entity_id` 传给 `ensure_entity_image_mapping`。
   该函数以 `(entity_type, source_id, label)` 为键，local_path 不同即「删旧建新」，
   于是同一 entity_type 下的所有媒体共用 `(entity_type, 0, label)`、互相删除。
3. 上传完成时 `update_cloud_path` 找不到已被删除的记录 → `affected rows: 0`，
   文件永远无法标记为已上传，下一轮调用重新创建 mapping 并重新上传。

**修复**：

- 三个 `create_or_update` 的 `ON DUPLICATE KEY UPDATE` 增加 `id = LAST_INSERT_ID(id)`，
  让更新分支也返回真实主键（写法与 `model/chat_messages.py` 的幂等插入一致）。
- `utils/media_mapping_util.py` 新增纯函数 `is_valid_entity_id()`，
  `ensure_entity_image_mapping` 创建 mapping 前校验 `entity_id > 0`，非法直接跳过
  并记 warning——宁可少一条 mapping，也不让脏键污染映射表。

**回归测试**：`tests/utils/test_media_mapping_util.py`（`TestIsValidEntityId` 7 例、
`TestUpsertKeepsLastInsertId` 3 例、`TestEnsureEntityImageMappingRejectsInvalidEntityId` 4 例）。

**遗留**：`POST /api/submit-to-database` 的调用方（内网 `192.168.10.187`）仍会反复
提交整批数据。本修复只消除重复上传，不消除无效调用，需另行排查调用方。

### 10. CDN 关闭后历史映射任务被轮询报成「处理中」（2026-12-16 修复）

**现象**：`GET /api/video-workflow/{id}/poll-status` 对「有 project_id 但 url 为空」的
节点回查 `ai_tools`。任务已完成且带 `media_mapping_id`，但环境关闭了 CDN
（`server.auto_upload_to_cdn=false`，或开关为 true 而 `file_storage.qiniu_long_term`
配置不完整）时，节点被报成「处理中」且没有结果地址，一直不恢复。按此条件统计，
关闭 CDN 后 trial3 有 16 个任务会落入此情形（dev2 若关闭则有 24 个）。

**根因**：`CDNUtil.get_cdn_url()` 在「云端文件还没上传完」和「CDN 未启用 / 配置不完整」
两种情况下都返回 `None`；`get_media_url()` 把 `None` 一律当作 `PENDING` 返回，
`poll_workflow_node_status` 又把 `PENDING` 映射成处理中。代码只覆盖了「CDN 一直开着」
的路径，关闭 CDN 后历史上已建映射的任务就卡在这个误判上。

**修复**（`utils/cdn_util.py`）：`get_media_url()` 在查映射之前先调
`CDNUtil._get_cdn_storage()` 判断 CDN 是否可用——未启用直接返回
`(local_url, NOT_ENABLED)`；开关为 true 但存储配置不完整（抛 `ValueError`）记 warning
并返回 `(local_url, ERROR)`。两种情况都不再查映射、不再签名。`PENDING` 从此只在
「CDN 已启用、映射已建、云端文件未就绪」时返回。调用方（`poll_workflow_node_status`）
无需改动：`NOT_ENABLED` / `ERROR` 落入既有的「使用本地 URL」分支。

**测试**：`tests/utils/test_cdn_util.py::TestGetMediaUrl`（7 例）。原有 3 例显式 mock
`_get_cdn_storage` 为已启用，新增 2 例覆盖未启用与配置不完整（断言
`get_cdn_url` 不被调用）。

**运维注意（共用桶的多环境互删，同日排查）**：`cleanup_orphan_workflow_uploads`
只查**本环境数据库**的 `media_file_mapping`。多套环境把 `file_storage.qiniu_long_term`
指向同一个七牛桶、且都开 `auto_upload_to_cdn` 时，每套环境的清理任务都会把其他环境
已确认的直传对象当成孤儿挪进 `wait_delete/`，7 天后永久删除。**一个七牛桶同一时间
只能由一套环境开启 `auto_upload_to_cdn`**；其余共用该桶的环境必须同时关闭
`server.auto_upload_to_cdn` 并移除 `file_storage.qiniu_long_term`（含后台「系统配置」
`system_config` 表里的同名覆盖项——数据库值优先于 YAML）。清理任务启动时只校验
`qiniu_long_term` 四项凭证是否齐全，不读 `auto_upload_to_cdn`，所以只关开关、不删凭证时
清理任务照常运行。

## 生效链路

```
上传接口/TTS 完成 → 文件落盘 → register_uploaded_file_mapping
  → media_file_mapping 插入(status=active, cloud_path=NULL)
  → 线程池异步上传七牛(qiniu_long_term 桶) → update_cloud_path 回写
  → 用户访问 /upload/... → cdn_redirect_middleware 按 path hash 查到 mapping
    且 cloud_path 非空 → 302 到七牛签名 URL（不占 frp 带宽）
  → 前端点下载 /api/download?url=http://{server.host}/upload/...
    → _rewrite_site_upload_url_to_cdn 改写为七牛域名
    → 重签名(attname) → 302 / format=json redirect_url（不占 frp 带宽）
```

上传完成前的 PENDING 窗口内访问仍本地直出（与 `/upload/cache/` 既有行为一致）。

前端直传链路（CDN 开启时的新增通路，见第 7 节）无 PENDING 窗口：
confirm 返回时本地文件与 CDN 文件均已就绪，首个访问即 302 命中。

## 明确不接入的链路

- `/upload/temp/`：临时目录每天定时清理（保留 2 天），上 CDN 会造成"本地已删、
  七牛残留"的语义混乱
- `/upload/assert/`：静态引导图，体积小、低频访问

## 测试

`tests/cdn/test_register_uploaded_file_mapping.py`（8 个用例，全部 mock，无需 DB）：
开关门 / 正常注册 / 查重复用 / 空路径 / create 与 trigger 异常不阻断 / TTS 枚举 /
TTS URL 提取。运行：`python3 -m pytest tests/cdn/test_register_uploaded_file_mapping.py -v`。

## 运维注意

- `scripts/tools/upload_pending_cdn.py` 批次 B 会对 cloud_path 为空的记录重试上传，
  对 PENDING 中的新记录会与首次上传并发——七牛同 key 覆盖，幂等无害
- 回退：revert 本次提交即可，注册是纯增量行为，无存量数据影响
