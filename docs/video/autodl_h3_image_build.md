# AutoDL MiniMax H3 四合一 ComfyUI 镜像构建（2026-11-27/28）

> 对齐 Compshare 守护版镜像 `compshareImage-1y7cc1543q2f` 的经验，在 AutoDL.com 上构建
> MiniMax H3 四合一（ref2v / kfref / i2v / dh）ComfyUI 镜像。驱动与模板与仙宫云/Compshare
> 完全同一套（`task/visual_drivers/*xiangongyun*`），换平台只换「实例地址从哪来」。
> 构建依据：`temp/autodl_h3_image_prompt.md`；平台 API 契约：https://www.autodl.com/docs/instance_pro_api/。

## 一、结论速览

| 项 | 结论 |
|---|---|
| 产出镜像 | 见第六节（保存镜像 = 整个系统盘快照，含 143G 模型，即开即用） |
| 构建实例 | `pro-7957865c7d30`（西北B区，4080(S)-32G，62GB 内存固定档，230G 系统盘） |
| **swap** | **不可行**（与 Compshare 同级限制，证据见第四节） |
| **i2v 内存底线** | 62G 档 + `--cache-none` **可跑 5s 480P**（峰值 58.7G 压线）；720P/长时长建议 48G 显存 + 96G 内存档 |
| 4090D | 全平台无货（仅北京B区有此规格、空闲 0）——构建期实测 |

## 二、实例与镜像信息

- 构建实例：`pro-7957865c7d30`（实例名 zjt-h3-image-build-20261127）
  - 规格：4080(S)-32G（RTX 4080 SUPER 32760MiB，驱动 595.91.07）/ 16 vCPU (Xeon 8352V) / **62GB 内存（规格绑定值，非区间）** / 系统盘 30G 基础 + 200G 扩容 = 230G
  - 计费：按量 ¥1.68/时（会员 ¥1.77/时）；扩容 ¥0.012/日/GB + 基础 ¥0.10/日
  - 底座镜像：Miniconda / conda3 / Python 3.10(ubuntu22.04) / CUDA 11.8
- 保存镜像规则（官方文档+实测）：**只含系统盘**（不含数据盘——Pro 无数据盘）；须关机后保存；共享=定向共享给指定用户 ID（无公开市场）；不支持导入自定义镜像；镜像费 ¥0.01/GB/日（30G 以下免费）
- SSH：`ssh -p 28486 root@connect.weste.seetacloud.com`（密码经 snapshot API 取，不落库）；对外服务端口 **6006**（8188 外部不可达），`service_6006_domain` 经 snapshot API 查询

## 三、环境搭建（可复现）

### 3.1 系统与 Python

- Ubuntu 22.04.1（容器），128 核宿主；git/apt 自带，ffmpeg/aria2 需 apt 装
- Python：Miniconda base `/root/miniconda3/bin/python`（3.10.8），无需 create env
- **torch 2.11.0+cu130 + torchaudio 2.11.0+cu130**（清华源成对装；cu128 索引 download.pytorch.org 被墙，pypi 版拉 cu13 变体依赖，驱动 595 支持；**torchaudio 停更于 2.11，无 2.12/2.13**）
- transformers 固定 `>=4.57.0,<=5.8.1`（RH 包上限，实测 5.8.1）；comfy-aimdo 0.6.1（ComfyUI 0.43.2 硬依赖，**AutoDL 默认 aliyun 源无此包，须清华源**）；sageattention + triton 3.6.0（KJNodes PathchSageAttentionKJ 必需，**漏装会四流全挂**——2026-11-28 实测踩坑）

### 3.2 ComfyUI 0.43.2 与节点包

```
/root/ComfyUI（git clone --depth 1 --branch v0.43.2）
custom_nodes/：ComfyUI-KJNodes、rgthree-comfy、ComfyUI-VideoHelperSuite、
  ComfyUI_RH_MinMaxH3、audio-separation-nodes-comfyui、
  comfyui-vrgamedevgirl（必须 12adc26 定版 zip，裁 Workflows/）、
  zjt-audio-length（自研单文件，源码见 setup 脚本）
RH 包软链补丁 ×4（temp/xgy_migration/patches/，路径 /root/ComfyUI 原样可用）
requirements：comfyui-workflow-templates 子依赖单独宽松补装（同 Compshare 坑）
```

### 3.3 模型（143G，ModelScope aria2 直抓）

与 `xiangongyun_h3_workflows.md` 第四节逐字相同（9 件权重 + diffusers 配置）：
- 官方仓 4 件（pruned 20.97G / TE 15.69G / 双 VAE 5.41G）→ `models/` 对应子目录
- Gluttony10 四件（FL2VA 33.98G / qwen3-vl 27.14G / 双 VAE 5.41G）→ `models/MiniMax-H3/`
- 非 pruned DiT 33.98G → `models/diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors`（下到 models 外再改名挪入）
- 下载后逐件验头：**字节数与官方精确相等** + safetensors 8 字节头 + JSON 头合法 + 末字节可读
- 串行 ~10MB/s（100Mbps 带宽上限）；**2-3 文件并行 aria2 可提速 ~40%**（本次实测采用）
- ⚠️ 验头阈值坑：ModelScope 文件尺寸是十进制 GB（20.97G），用 GiB 阈值会假报 TOO SMALL

### 3.4 启动（守护脚本 `/root/start_comfy_guard.sh`，start_command 总入口 `/root/autodl_start.sh`）

```bash
python main.py --enable-cors-header --listen 0.0.0.0 --port 6006 \
  --mmap-torch-files --disable-pinned-memory --cache-none
```

- **`--cache-none` 是 62G 内存档跑 i2v 的生存开关**（见 5.3 实测）；代价 = 每单冷读模型 +1~3 分钟
- **不锁配置**：≥96G 内存档（48G 显存 4090-48G 等）可去掉 `--cache-none`，模型驻留缓存、多单连跑最快，720P×10s 无压力（ref2v 主机内存峰值估算 35~45G）
- 空闲自杀守护 `/root/autodl_idle_shutdown.py`：**2026-12-01 起停用**（镜像不再自动关机）。
  旧行为是 15 分钟空闲 → `bash /usr/bin/shutdown`（`/usr/bin/shutdown` 缺 shebang，须 bash 调起）。
  停用原因：与智剧通看门狗（10 分钟）双重关机语义、实例自行关机后平台侧/管理页无法解释。
  现在文件里是**停用存根**（启动打印一行即退出），自动关机只由智剧通
  `autodl_pro.idle_shutdown_minutes` 看门狗负责；代价是智剧通服务死亡时实例不自停。
- 开机自启两层：Pro API `power_on` 的 `start_command` 参数（`bash /root/autodl_start.sh`）+ 幂等入口兜底（管理器 SSH 反复调用安全：守护活着 `GUARD_ALIVE` 秒回）
- **create 也必须带 `start_command`**（2026-12-01 起 `temp/autodl_build_image.py` 已加）：
  `start_command` 只在 create/power_on 时进平台，控制台手动开机走的是创建时持久化的命令。
  漏传的后果：平台状态 running 但实例内 ComfyUI 不启动（`/root/autodl_start.sh` 没被执行），
  智剧通侧会表现为任务反复「实例启动失败/就绪超时」而实例 GPU 利用率 0% 空烧。
- ⚠️ 填充脚本已知缺陷（**存镜像前先修**）：`autodl_fill_models.sh` 的 stage2 非 pruned DiT
  先下到 `/root/ms_np/MiniMax-H3-Ref2VA-int8_convrot.safetensors` 再 `mv` 改名成
  `models/diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors`，而 `dl()` 只检查
  中转名——只要 `stage2_done` 标记不在（换台新实例/标记被清），就会**重下 34G，且落在
  30G 系统盘上**（2026-12-01 实测下载到 20G 即会写满盘）。修法：`dl()` 之前先判最终目标
  `$M/diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors` 存在则 SKIP。
  把 `stage1_done`/`stage2_done` 标记烙进镜像可绕过该路径，但标记是「文件已就绪」的
  断言——**只对同区、且 autodl-fs 已有模型的实例成立**，换区实例会因模型缺失而失败。
  ⚠️ 2026-12-01 实测踩坑（任务 577）：从西北B区实例存出的镜像含两个完成标记，在**北京B区**
  新实例上被沿用 → 启动脚本跳过填充、ComfyUI 空模型起来 → `/prompt` 400
  `vae_name ... not in ['pixel_space']`，任务终态失败。
  **存镜像前删掉 `/root/autodl_fill_stage*_done`**（填充脚本按文件存在性跳过，同区开机补跑
  约 1 分钟），或在新区实例先手工跑 `/root/autodl_fill_models.sh` 完成填充。
  驱动侧已加提交前模型预检（`/object_info/VAELoader` 只剩 `pixel_space` 即拒绝提交并换机），
  详见 `docs/drivers/xiangongyun_comfyui_api_config.md`「提交前模型预检」。

## 四、平台坑实录（构建过程实测）

1. **UI 创建实例的「扩容」参数静默丢失**（详情页显示付费 0GB）——须在**关机态**对存量实例点详情「扩容」补；el-input-number 须原生 setter+dispatchEvent（Playwright fill/type 不触发 Vue 校验）
2. **扩容+开关机过程中部分上层数据不一致**（根因未考实，Pro 存算分离网络存储）：pip 装的 torch、custom_nodes 目录、**ComfyUI 主仓源码**都曾丢失；而 models/、apt 包、/root 脚本穿越存活。全部重装/恢复。**教训：保存镜像后必须部署一台全新实例验证镜像完整性**
3. **开关机极慢**：starting/shutting_down 各卡 10-25 分钟（网络存储卷操作）；扩容任务与开关机排队互斥
4. **实例外网极差且不稳**：GitHub 直连/ghfast/gitclone.com 三路 clone 全灭（HTTP2 framing 错、131s 超时、DNS 解析失败）——**一律走海外机中转**（`ssh tencent_shouer` clone 后 tar.gz，经本地 ssh cat 中转最稳；腾讯云 http.server 直拉被安全组拦）
5. **间歇性 DNS**：/etc/resolv.conf 只读且 timeout:1 attempts:1 极脆——解析 6 关键域名钉 /etc/hosts（可写）
6. **aria2 吃满 100Mbps 时 pip 只有 14KB/s 且 wheel 下到一半损坏**——pip 前须 `pkill -STOP aria2c`，装完 `pkill -CONT`（断点续传不丢进度）
7. **pkill/pgrep 自匹配**：同条 bash -c 里 pgrep 会匹配到自身命令行误判 RUNNING——写脚本文件或 `[r]` 防自匹配模式
8. **清华源无 torch 2.11.1**（有 2.11.0/2.14.1；2.14.1 无配套 torchaudio 不能用）——torch==2.11.0 + torchaudio==2.11.0 成对装
9. **`/usr/bin/shutdown` 缺 shebang**（内容为杀 supervisord 关容器的脚本）——`bash /usr/bin/shutdown` 调用
10. SSH 隧道：实例 SSH 是密码登录，本地 `ssh -L` 命令行会挂在交互密码提示（subprocess stdin 丢失）——用 paramiko/sshtunnel 编程传密码
11. **pro/create 的 `gpu_spec_uuid` 必须用 API 规格ID（官方文档附录），UI 显示名全报「算力配置规格不存在」**：4080(S)-32G=`v-32g-p`、4090-48G=`v-48g`、4090D=`4090D`、PRO6000-96G=`pro6000-p`；`data_center_list` 有效值仅 `westDC3`（西北）/`beijingDC2`（北京），其余报参数错误。⚠️ **`cuda_v_from` 会过滤库存**：torch 是 cu130 wheel 理论上下限应为 130，但 130/121 都把 4080S 报「暂无库存」（主机驱动不满足被剔除），**118 才有货**（本镜像构建主机驱动 595.71.05 实测可跑 cu130）
12. **前端 1.57.4（comfyui_frontend_package）侧栏「加载 .json」只认图格式**（`nodes` 数组）：API/prompt 格式（含 `{"nodes":{字典}}` 包装）加载报 `TypeError: e is not iterable`（`loadGraphData→buildSubgraphExecutionPaths` 把 nodes 当数组迭代）。**官方转换器存在但侧栏入口不调用**：`app.loadApiJson(裸API格式)` 能完整建图（节点/连线/widget 全对），但其后 `afterLoadNewGraph→openWorkflow→isActive` 的 UI 记账有崩溃（读 undefined.path）——**图已完全配置，捕获异常后 `graph.serialize()` 即得图格式**；用 `graphToPrompt()` 与原 API 模板逐节点比对证明无损往返（唯一差异：widget 浮点规范化 0.7000000000000001→0.7）
13. **镜像烘焙前的状态清理是产品级红线**（v2 实测翻车三项）：①烘焙机运行过守护/填充 → **陈旧 pidfile（comfyui_guard.pid/autodl_fill.pid）被烘进镜像**，新容器 pid 复用撞上 `kill -0` → 守护假 GUARD_ALIVE（首开永不拉起 ComfyUI）/空闲自杀守护永久失明；②**stage 标记若烘进镜像 → 用户首开跳过模型下载**（v2 幸好 stage2 标记未烙入）；③构建残留（zjt_setup*/mem_hog/日志/patch_upload/.modelscope 会话凭据）必须全清——公开发布的镜像内容 = 用户可见

## 五、验证记录（2026-11-28）

### 5.1 模型完整性

9 件权重全部：字节数与官方**精确相等**（pruned 20,970,379,616 / 非 pruned 与 FL2VA 各 33,982,530,325 / TE 15,687,142,551 / qwen3-vl 27,141,373,256 / 双 VAE 4.85G+0.56G）+ safetensors 头 JSON 合法 + 末字节可读；diffusers 配置目录完整。

### 5.2 部署态校验（/root/deploy_check.py，口径同 temp/compshare/check_deploy.py）

- 四模板 **35 个 class_type 全部存在**
- UNETLoader 含 pruned 与非 pruned 两个文件名
- RH 四加载器下拉项全部 = 原始文件名（软链补丁生效）
- **RESULT: ALL OK**

### 5.3 i2v 内存峰值实测（用户拍板的 cache-none 方案）

实例 62G 内存（cgroup memory.max=62GiB）+ 4080S 32G 显存，ComfyUI 带 `--cache-none`：

| 配置 | 主机内存峰值（VmHWM） | 结果 |
|---|---|---|
| Compshare 88G 档无 cache-none（基线） | ~73-79G | ✅ 出片 |
| Compshare 压水位模拟 64G 档无 cache-none | 58.7G 即被 OOM killer 杀 | ❌ |
| **本机 62G 档 + --cache-none（5s 480P i2vfl 类）** | **58.7G（60140MB）** | ✅ **出片 428s** |

- 峰值构成：编码阶段 ~44G → **60.1G 尖峰（VAE 解码与 DiT 尾段重叠）** → 稳态 50G
- 两个压峰值杠杆：**4080S 32G 大显存**（FL2VA DiT 34G 大部分驻留显存，主机 offload 从 13.7G 降到几 G）+ **cache-none**（文本编码器 25.6G 冷页/qwen3-vl 用完即走）
- ⚠️ 余量仅 3.3G（5.2%）：**5s 480P 验证口径**；更长时长/更高分辨率（如 720P×10s、15s）建议 48G 显存+96G 内存档（该档不用 cache-none，估算 ref2v 720P 10s 主机峰值 35~45G）
- 出片：480×864 / 124帧@24fps / AAC / 5.17s；相邻帧差 5.41/107.0（有运动，与仙宫云基线 5.51/79.7 同档）

### 5.4 四工作流真实 E2E（temp/xgy_image_build/e2e_probe.py 经 SSH 隧道直驱）

全部在 62G 内存 + `--cache-none` 模式（=最终镜像配置）跑通：

| 用例 | 耗时 | 成片 | 相邻帧差 avg/max | 判定 |
|---|---|---|---|---|
| i2v（5s 480P 9:16） | 428s | 480×864 / 124帧@24fps / AAC | 5.41 / 107.0 | ✅ 有运动（基线 5.51/79.7） |
| ref2v（5s 480P） | 237s | 同上 | 6.18 / 13.9 | ✅（基线 5.89） |
| kfref（5s 480P） | 227s | 同上 | 5.99 / 12.5 | ✅（基线 5.99） |
| dh（5s 480P max_edge=720，**pruned**） | 157s | 704×384 / 124帧 | 0.51 / 1.8 | ✅ **与 pruned 基线 0.51/1.9 逐字吻合**——低帧差是固定机位口播的天然特征（已知判据假阳性），非 pruned 噪声才是 2.77 假象；成片留档待人工目视终审 |

- 首轮三条全挂于缺 sageattention（KJNodes PathchSageAttentionKJ）——补装后全过。**教训：装机清单必须含 sageattention**（triton 随 torch 自带即可）
- i2v 首轮 428s 与补装后第二轮 361s 的差异 = 宿主 page cache 冷热

### 5.4.1 ref2v 720P × 10s 锚点（用户提出档位问题后的实测）

- **1280×704 / 243帧@24fps / AAC / 10.12s，1050s（17.5 分钟）出片**，帧差 3.89/46.5 有运动
- **主机内存峰值仅 8.3G**（VmHWM 8344MB）——pruned DiT 21G + TE 15.7G 在 32G 显存上**逐个独占**（cache-none 保证不同时驻留），全程几乎不占主机内存
- 结论：**ref2v 的内存约束远比 i2v 宽松**；73-79G 内存噩梦是 i2v 特有（FL2VA 34G + qwen3-vl 27G 塞不进 32G 显存才倒主机内存）。62G/32G 档即可跑 ref2v 720P×10s；48G+96G 档的价值在**解锁 i2v 免 cache-none + 更快**，而非 ref2v 的硬需求

### 5.5 守护验收

| 验证 | 结果 |
|---|---|
| 幂等 3 连调 | ✅ 首调 GUARD_STARTED，后续 GUARD_ALIVE，终态 ComfyUI×1 + 守护循环×1 无重复 |
| kill -9 ComfyUI | ✅ guard.log 记 `code=137`（rc=$? 先存修复生效），**16 秒恢复** /system_stats 200 |
| 真实 OOM（8G 占位压水位） | ✅ 未触发 OOM——工作集 58.7G→48.1G 被内核回收摊平，出片正常（`high` 计数 130 万次） |
| 真实 OOM（20G 占位极限压） | ✅ 仍零 OOM（`oom=0, oom_kill=0`），但**容器整体冻结 ~20 分钟**（SSH/采样全断），压力源退出后自愈、ComfyUI 存活 |
| 占位进程坑 | 容器缺 CAP_SYS_NICE → `oom_score_adj` 写入 Permission denied（mem_hog 须容错跳过；cgroup OOM 按 RSS 选 victim，ComfyUI 本就是首选） |

**OOM 不可触发的根因**：`--mmap-torch-files` + `--cache-none` 组合下，模型内存是**可回收的文件页**——压力下内核按需回收+重读（变慢/极端时冻结）而不是 OOM 杀。**失效模式 = 优雅降级，优于 Compshare 的 OOM 死亡模式**；守护重启路径已由 kill -9（同 code=137 路径）充分验证。运维边界：62G 档勿超载（720P i2v / 长时长走 96G+ 档），否则可能分钟级冻结。

### 5.6 v3 交付验收（2026-11-28 16:xx，烘焙实例 pro-79587aab6467 从 v2 镜像部署）

| 验证项 | 结果 |
|---|---|
| v2 镜像部署 + autodl-fs 挂载（134G 模型可见） | ✅（4080S 595.71.05，cu130 torch 正常） |
| **四工作流前端加载**（Playwright headless Chrome 走真实侧栏路径） | ✅ 27/27/15/25 节点全对、missing=0、**问题徽标 0**（ref2v/kfref/i2v/dh 四条全绿） |
| 格式转换无损往返（graphToPrompt vs 原 API 模板逐节点比对） | ✅ 四条全等（唯一差异 megapixels 浮点规范化，语义相同） |
| 守护三件套 v3 修复（pidfile cmdline 校验 / fill trap+stage2 rc 门 / idle 失明修复） | ✅ GUARD_STARTED 正常、kill 后 5s 自动重启 |
| 占位素材（example.png/wav + 3 哈希名 PNG + 554e wav） | ✅ 加载零「缺少输入」警告；input 目录 E2E 残留已清 |
| comfyui-workflow-templates 0.11.63→0.11.121（阿里源，连带 media-assets-02） | ✅ Version Compatibility Warning 消除 |
| 凭据扫描 | ✅ 删除 `/root/.modelscope/credentials/session`（构建期残留）；唯一 JWT 命中为 ComfyUI 上游测试夹具假 token |
| **补装 ComfyUI 官方 .git**（art 发布审核标准「/root 含对应 Git 仓库」） | ✅ 构建期 tar 中转丢了 .git——本地 `git clone --depth 1 --branch v0.43.2` 官方仓后仅打包 .git（13MB）SFTP 上传解压；修属主 + `git config --global --add safe.directory /root/ComfyUI` + 重建索引（消 CRLF 假差异 1286→39，39 项均为可解释环境差异：占位图/软链 models/output 清理）；`git describe`=v0.43.2、remote=官方仓 |
| 烘焙前状态清理 | ✅ markers/pidfile/日志/构建残留（zjt_comfy 55M、patch_upload、mem_hog 等）全清；系统盘 7.4G/30G |

- v3 内容变更 = v2 + ①侧栏四工作流（**图格式**，`user/default/workflows/`）②API/prompt 格式副本（`/root/zjt_h3_api_templates/`）③README-H3.md ④守护三件套 v3 修复 ⑤占位素材 ⑥workflow-templates 升级
- 前端测试脚本与产物：temp/autodl_v3_frontend_test.py、temp/autodl_v3_api2graph.py、temp/autodl_v3_frontend_shots/

## 六、实例价格与出片费用模型（2026-11-28 控制台实价）

### 6.1 AutoDL 实例挂牌价（控制台 `/create/pro` 实测，原价口径；会员 95 折=小数）

| 规格 | 显存 | 内存 | 原价 | 库存（2026-11-28 西北B区） | 备注 |
|---|---|---|---|---|---|
| 4090D-24G | 24G | 50~80G | **¥1.98/时** | 北京B区有货 | ref2v 主力档（对标仙宫云 4090D） |
| **4090-48G** | 48G（单卡） | 64~100G | **¥3.03/时** | 西北B区 8 台 | **i2v 解锁档**（TE 27G/DiT 34G 逐个独占显存） |
| 4080(S)-32G | 32G | **62G 固定** | ¥1.77/时 | 114 台 | 本镜像构建档（¥1.68/时 实付） |
| 5090D-32G | 32G | 60~100G | ¥3.14/时 | 26 台 | 余量档 |
| 6000D-84G | 84G | 90~120G | ¥6.80/时 | 18 台 | 全装下超配 |
| PRO6000-96G | 96G | 100~120G | ¥8.80/时 | 105 台 | 超配 |
| 4090D-24G（北京B区） | 24G | 50~80G | ¥1.98/时 | — | 内存比 4080S 档可能更低（50G 档），i2v 更不可行 |

### 6.2 生成速度锚点（实测推导，4090D/4090 同级算力）

- ref2v 720P×5s ≈ **300s** 纯生成（仙宫云 4090D 24G 实测「720P 约 5 分钟」，VRAM 23.8G 压线无 offload）
- ref2v 480P×5s ≈ **100s**（仙宫云实测 95~100s）
- 720P×10s ≈ **600s**（帧数线性）；24G 卡因 243 帧 activation 超 24G → offload 罚 ~20% → **720s**
- 任务间隔按用户口径 **5s**；实例常驻时模型驻留内存缓存、任务间零重读（pruned 系 24G 也不需要 cache-none）

### 6.3 费用矩阵（720P 固定，跑满 1 小时）

| 方案 | 单条耗时 | 条/h | 产出秒/h | **每秒视频成本** | 每条成本 |
|---|---|---|---|---|---|
| **24G · ref2v · 5s** | 305s | 11.8 | 59s | **¥0.034/秒** | ¥0.168 |
| **24G · ref2v · 10s** | 725s（offload 罚） | 5.0 | 50s | **¥0.040/秒** | ¥0.399 |
| **48G · ref2v · 5s** | 305s | 11.8 | 59s | **¥0.051/秒** | ¥0.257 |
| **48G · ref2v · 10s** | 605s | 6.0 | 60s | **¥0.051/秒** | ¥0.510 |
| 48G · **i2v** · 5s（估算） | 505s | 7.1 | 36s | **¥0.085/秒** | ¥0.425 |
| （对照）24G · ref2v · **480P** · 5s | 105s | 34.3 | 172s | **¥0.012/秒** | ¥0.058 |

### 6.4 三个结论

1. **720P ref2v 用 24G 更便宜**（¥0.034~0.040/秒 vs 48G ¥0.051/秒）——4090D 价格折扣（-35%）大于 offload 罚（5s 零罚、10s 罚 20%）。**48G 买的是 i2v 能力与余量，不是 ref2v 性价比**
2. **时长翻倍几乎不推高每秒成本**（48G 5s/10s 均 ¥0.051/秒）——生成时间与帧数线性；仅 24G 在 720P×10s 因 offload 罚贵 18%
3. **i2v 比 ref2v 贵 2.7 倍**（¥0.085 vs ¥0.034~0.051/秒）且只有 48G+ 显存能跑（62G 内存的 i2v 瓶颈解法是升显存不是升内存）

### 6.5 产品分档建议

- ref2v/kfref/dh 主力 → **4090D-24G**（¥1.98/时；720P 5s ≈ ¥0.17/条、480P 5s ≈ ¥0.06/条）
- i2v 单独路由 → **4090-48G**（¥3.03/时；720P 5s ≈ ¥0.43/条）
- 480P 低成本档 = 720P 的 1/3 价
- 口径备注：纯 GPU 计算费，不含文件存储 ¥1.43/日 与系统盘费摊销（跑满时可忽略）、不含开机后首条冷读（常驻实例摊薄）；仙宫云 24G 档实测与本表互印（±10%）

## 七、镜像与共享（最终架构：环境镜像 + 文件存储）

> ⚠️ 平台硬限制：Pro 保存镜像 **30G 上限**（API 与控制台双确认），143G 模型进镜像不可行
> （与 Compshare 190G / 仙宫云 173G 镜像是根本差异）。最终架构改为**环境镜像 + autodl-fs 挂载**。

### 7.1 瘦身环境镜像（v3 最终版）

- **镜像 ID：见 7.6 资产终态**（`MiniMax-H3四合一ComfyUI0.43.2守护版v3-含四工作流(模型挂autodl-fs)`）
  - v3 新增：①**侧栏四工作流**（`user/default/workflows/01~04_*.json`，**图格式**——前端 1.57.4
    只认图格式，见坑 12；由官方 `loadApiJson`+`graph.serialize` 从 API 模板转换并做过无损往返
    校验）②API/prompt 格式副本 `/root/zjt_h3_api_templates/`（程序化提交用，与侧栏版逐节点等价）
    ③`README-H3.md`（四工作流说明/首开填充/档位表/API 口径）④**守护三件套 v3 修复**（幂等入口
    校验 pidfile cmdline 防陈旧 pidfile 假 GUARD_ALIVE；fill 脚本 trap 清 pidfile + stage2 失败不落
    标记；空闲守护 fill 检测改 cmdline 校验，见坑 13）⑤占位素材（input/ 下 example.png/wav +
    3 哈希名 PNG + 554e wav，加载零警告）⑥comfyui-workflow-templates 0.11.63→0.11.121（兼容性
    警告消除）
  - 前置版本 `image-9ad824f240`（v2，8.1G：环境+首开填充逻辑）、`image-acc9580d22`（v1，7.7G，
    无填充逻辑）均被 v3 取代
- 内容：conda py3.10 + torch 2.11.0+cu130 + ComfyUI 0.43.2 + 8 节点包 + RH 补丁 ×4 +
  守护三件套（fill-aware）+ 四工作流 + deploy_check 脚本；**不含模型**（模型层见 7.2）
- 计费：<30G 免费额度内 = **¥0**
- ⚠️ **autodl-fs 按账号隔离**：共享镜像给他人时，对方实例挂载的是**对方自己的空文件存储** →
  v2 起的首开填充就是为此设计（首次开机自动从 ModelScope 拉全量模型，约 3 小时 + 一次性 GPU
  计费；幂等，二次开机秒过）

### 7.2 文件存储（模型层）

- 143G 模型 + diffusers 配置存 `/root/autodl-fs/zjt-h3-models/`（西北B区，200G 上限）
- **同区实例开机自动挂载**，`models -> /autodl-fs/data/zjt-h3-models` 软链已烘进镜像
- 计费：**¥1.43/日**；跨实例共享、实例释放不丢

### 7.3 一键开通全链（已端到端验证）

```
API create（image_uuid=image-9ad824f240, start_command="bash /root/autodl_start.sh"）
  → 开机自动挂载 autodl-fs → start_command 拉起幂等守护（ComfyUI 6006）
  → 部署校验 35/35 ALL OK → 出片
```

⚠️ API create 坑（2026-11-28 v3 烘焙时更新）：`gpu_spec_uuid` 必须用**API 规格ID**
（附录对照：4080(S)-32G=`v-32g-p`、4090-48G=`v-48g`），UI 显示名 `4080(S)-32G` 等全报
「算力配置规格不存在」；`cuda_v_from` 文档标注必填，且**会过滤库存**（130/121 下 4080S
「暂无库存」，118 才有货，见坑 11）；`data_center_list` 仅 westDC3/beijingDC2 有效，
省略时自动选区。v3 烘焙实例即用 `v-32g-p + cuda_v_from=118 + westDC3` 创建成功。

### 7.4 新实例验证记录（pro-795841508419，4080S，从 v1 image-acc9580d22 部署，验完已销毁；v2 仅差填充脚本，填充幂等路径已在烘焙机实测）

| 验证项 | 结果 |
|---|---|
| autodl-fs 自动挂载 + 134G 模型可见 | ✅ |
| start_command 开机自启（守护+ComfyUI） | ✅ |
| 部署态校验（35 节点类 + RH 下拉项） | ✅ ALL OK |
| 冒烟出片 ref2v 480P 5s | ✅ **347s**（本地盘基线 237s，+110s = autodl-fs 冷读 ~160MB/s vs 本地 ~270MB/s） |
| IO 结论 | **可接受**：仅开机首条冷读变慢 ~1.8 分钟，page cache 变热后加速；实例常驻模式无感 |

### 7.5 分发模型（autodl.art 公开发布为主渠道）

- **主渠道（2026-11-28 定案）：autodl.art 应用市场公开发布**——发布入口 = autodl.art
  页头「+ 发布」→「镜像」（下拉实测**只有镜像档，无应用档**），三步表单=基本信息→导入
  镜像→镜像 README。市场部署即用户自己计费。**AutoDL.com 站内本身无公开镜像市场**（仅
  定向共享用户 ID）。
- ⚠️ **【2026-11-28 实测根因】art 只同步「经典容器实例」保存的镜像，Pro 实例保存的镜像
  对 art 不可见**——Pro 线的 v1/v2/v3 三个 finished 镜像在发布表单「选择镜像」列表中
  始终为空（`GET /api/v1/image/autodl` 持续返回 null；账号 uid/uuid/钱包双向同步正常，
  排除账号问题）。**解法=用经典实例开机 v3 镜像 → 原样再保存一次 → 「test」镜像
  （image-efff8a744b）立即出现在 art 列表**。经典实例无创建 API（api.autodl.com 全 404），
  只能控制台 UI 创建；经典线可以选私有镜像开机（Pro 保存的镜像可被经典实例引导）。
- **发布信息（已提交，2026-11-28 进入平台审核）**：GitHub=`comfyanonymous/ComfyUI`、
  名称=`MiniMax_H3_ComfyUI_v3`、镜像=test(image-efff8a744b)、PyTorch 2.11.0、CUDA 13.0、
  磁盘 200G、README=构建文档（对齐审核标准：基本环境/构建过程/环境验证代码）+ 使用说明。
  手动提交信息留档 `temp/autodl_v3_art_manual_submit.md`。审核通过后默认参与创作激励
  （¥0.1/小时运行时长，满 100 元提现）。
- UX 备选（未实施）：经典线系统盘可扩容（≤500G），可烘 **>30G 大镜像**（模型进镜像、
  用户开机即用免 3h 下载）；代价=镜像存储费（¥0.01/GB/日 口径待核实）+ 用户拉 155G 镜像
  时间。若审核通过后用户反馈 3h 体验差，作为 v2 版本更新发布。
- 镜像定向共享（备渠道）：控制台「镜像」页 → 「共享」→ 填对方**用户 ID**。共享前置 =
  镜像里已烘首开填充（对方 autodl-fs 为空 → 首次开机自动拉 143G 模型 ~3h，花对方的钱，
  二次开机幂等秒过）。
- ⚠️ 未验证项：共享镜像能否被**对方 API create** 直接引用（调研文档 T1 项）；art 发布的
  「选择镜像」列表是否也要求镜像 region 与部署 region 一致。

### 7.6 资产终态（2026-11-28 18:30 art 发布提交后）

- 环境镜像 **v3（Pro 线，art 不可见）**：`image-4fb63793e4`（7.77G，finished）
- 环境镜像 **v3 经典版（art 发布用）**：**`image-efff8a744b`**（镜像名 `test`，7.9G，finished，
  内容=v3 原样；由经典实例 588a499a63-3191a1ba（3080Ti 西北B）从 v3 开机后原样保存）
- 环境镜像 v2：`image-9ad824f240`、v1：`image-acc9580d22`——保留不删
- 文件存储：143G 模型（¥1.43/日）
- 实例：经典实例 588a499a63-3191a1ba 已关机（无 GPU 费；15 天后自动释放，或手动释放）；
  其余全部已释放
- 持续费用合计：**¥1.43/日**（+ 经典实例磁盘费 ~¥0.3/日 至其释放）

## 八、开销留痕（2026-11-27 20:04 ~ 2026-11-28 11:00）

| 项 | 数值 |
|---|---|
| 本 session 实际花费（余额差 102.37→87.85） | **¥14.52** |
| 构成 | 构建实例 GPU ~6h × ¥1.68 + 首台 62G 实例 ~1h + 验证实例 ~0.5h × ¥1.77 + 系统盘费 2 天 + 杂项 |
| 持续费用 | 文件存储 ¥1.43/日 + 环境镜像 ¥0.08/日 + 构建实例系统盘 ¥2.50/日（若释放构建实例则总持续费 ¥1.51/日） |
| 出片消耗 | E2E 全流程 ~10 条（4 工作流×多轮 + OOM 实验×3 + 720P 锚点）+ 冒烟 1 条 |

## 九、遗留事项

- i2v 720P/长时长档位：按估算口径记录（48G 显存解锁，详见 6.3/6.4）；如需精确数字可在 4090-48G 实测一条
- 构建物料本地留档：temp/autodl_*.py、temp/autodl_*.sh、temp/autodl_comfy.tar.gz、temp/autodl_vrgdg.zip、temp/autodl_nodes.tar.gz（可重传重建）；v3 烘焙新增 temp/autodl_v3_*（create/upload/save_image/kill_and_check/tunnel/api2graph/frontend_test + upload 目录 + 前端截图）
- ~~构建实例去留~~ **已释放（2026-11-28 用户确认）**；v2/v3 烘焙临时实例均已释放——当前无运行实例，持续费仅文件存储 ¥1.43/日
- ~~共享镜像目标账号 ID~~ **分发改走 autodl.art 公开发布**（用户确认，见 7.5）；定向共享作备渠道
- v3 交付口径：侧栏四工作流为**图格式**（前端可编辑），API 格式在镜像 `/root/zjt_h3_api_templates/`；后端驱动用的模板仍是仓库内 API 格式原版（`task/visual_drivers/templates/`），不受影响
- autodl.art 发布信息（名称/描述/启动命令）与审核状态：见移交文档第四节，发布后回填本节
