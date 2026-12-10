# 2026-12-10 剧本提取只覆盖开头约 1.5 分钟且台词角色错乱

## 现象

- video_workflow 剧本提取节点，253.5s / 76 镜视频，生成结果只覆盖约前 1.5 分钟剧情，之后凭空消失。
- 台词说话人错乱：角色 A 的台词被安到角色 B 头上。

## 根因

### 1. 正文被输出上限截断且静默落库

- `doubao-seed-2-0-pro` 已映射到 `doubao-seed-2-1-pro-260915`，该模型服务端**默认深度思考且无法关闭**（`enable_thinking=False` 传了也不生效）。
- 实测 usage：`output_token=23565`，其中大量为思考 token；`LLM_MAX_TOKENS=8000` 只够约束正文，分镜级全剧本（76 镜）约需 22000+ token，正文在预算耗尽处被 `finish_reason=length` 中途截断。
- `video_script_extract_service._generate_script` 取 `message.content` 后直接清洗落库，**不检查 `is_truncated`**——半截剧本被当成功结果返回（思考流日志还停在「前 76 个镜头整理完毕，将继续完成剩余条目」）。

### 2. ASR 转写稿严重稀疏导致说话人错配

- meta `transcript=767`：253.5s 视频仅 20 个转写段 / 767 字符，5 个分段无失败日志、其中 3 段恰好 `segments=5`，疑似外部 SenseVoice 服务单请求只返回有限条 VAD 段（或 BGM 下大面积漏识）。
- 转写稿只注入起始时间戳，LLM 无法判断一句话何时说完、跨分镜台词归谁；关键帧间隔 ~10s，一次口型证据覆盖多句台词，只能靠猜 → 说话人错配。

## 修复

| 修复 | 位置 |
|---|---|
| `LLM_MAX_TOKENS` 8000 → 48000（6 倍） | `config/constant.py` |
| `LLM_TIMEOUT_MAX` 960 → 3600（覆盖 48000 token @ ~20 token/s + 思考余量） | `config/constant.py` |
| 截断检测：`is_truncated` 为真显式失败，绝不落库半截剧本 | `video_script_extract_service._generate_script` |
| `MAX_SCRIPT_CHARS` 30000 → 180000（同步 6 倍，避免字符层二次静默截断），前端 textarea maxlength / i18n 文案同步 | `nodes.js` / `script_node.js` / `script_extract_node.js` / `web/i18n/locales/*/video_workflow.json` |

ASR 侧（切片缩短、转写稿注入起止时间戳）本次不改动，计划后续更换 ASR 模型时一并解决台词错乱问题（见根因 2）。

## 遗留观察项

- 外部 SenseVoice 服务（47.98.190.124:60000）单请求 VAD 段数疑似有上限（实测 5 段切片中 3 段恰好 segments=5）：换 ASR 模型时一并验证；在此之前台词说话人错配问题仍可能复现。
- 48000 token + 深度思考下单次任务耗时可达 30 分钟以上，前端轮询等待期较长；若体验不可接受，考虑对超长视频分批生成或提示词精简每镜条目。
