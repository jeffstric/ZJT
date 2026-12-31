# 贵州数据宝 HappyWan / HappyWan Prime 驱动

## 配置与模型归属

贵州数据宝沿用现有 `TopenRouter` 实现方名称和 `topenrouter` 配置组：

- `topenrouter.api_key`：数据宝网关 Token，必填。
- `topenrouter.base_url`：默认 `https://tp-api.chinadatapay.com:8000`。
- `timeout.request_timeout`：查询任务超时；创建任务使用 `TOPENROUTER_SUBMIT_TIMEOUT_SECONDS`。

驱动文件为 `task/visual_drivers/happywan_topenrouter_v1_driver.py`。标准版与 Prime 保留独立任务和实现方，不互相切换：

| 模型 | 能力 | 任务类型 | 实现名称 | 实现 ID |
|---|---|---:|---|---:|
| HappyWan | 首尾帧 | 59 | `happywan_topenrouter_v1` | 159 |
| HappyWan | 参考生 | 60 | `happywan_topenrouter_r2v_v1` | 160 |
| HappyWan | 文生 | 61 | `happywan_topenrouter_t2v_v1` | 161 |
| HappyWan Prime | 首尾帧 | 63 | `happywan_prime_topenrouter_v1` | 162 |
| HappyWan Prime | 参考生 | 64 | `happywan_prime_topenrouter_r2v_v1` | 163 |
| HappyWan Prime | 文生 | 65 | `happywan_prime_topenrouter_t2v_v1` | 164 |

每个任务的 `implementations` 和 `DRIVER_IMPLEMENTATION_MAPPING` 均同时包含原阿里云百炼实现与对应 TopenRouter 实现。实现方显示名为 `TopenRouter`，`required_config_keys` 为 `['topenrouter.api_key']`。

## 接口协议

创建与查询均使用 `Authorization: Bearer <topenrouter.api_key>`：

- 创建：`POST /api/v1/services/aigc/video-generation/video-synthesis`
- 查询：`GET /api/v1/tasks/{task_id}`
- 创建请求体中的模型 ID 分别为 `happywan` 和 `happywan-prime`。
- 客户端只发送 `Content-Type: application/json` 与 `Authorization`，`X-DashScope-Async: enable` 由数据宝网关添加。
- 创建成功后保存 `output.task_id`；成功结果读取 `output.video_url`。

驱动复用 HappyWan 百炼版本的参数构造和素材校验：首尾帧使用 `reference_task_type=auto`，参考生使用 `reference`，支持参考图、参考视频和参考音频。本地素材通过现有 CDN 上传逻辑转换为上游可下载地址。

## 参数与状态

- 分辨率：480P、720P、1080P，默认 1080P。
- 比例：`adaptive`、`21:9`、`16:9`、`4:3`、`1:1`、`3:4`、`9:16`。
- 后台时长档位：2、3、5、8、10、15、20、25、30、35、40、45 秒。
- 可选参数：`audio`、`watermark`、`return_last_frame`、`output_format`（`mp4` / `mov`）。
- 参考图最多 50 张；参考视频、参考音频分别最多 10 段，各自总时长不超过 45 秒。
- `PENDING` / `RUNNING` 映射为处理中，`SUCCEEDED` 映射为成功，`FAILED` / `CANCELED` / `UNKNOWN` 映射为失败。
- 上游绿网图片审核返回的 `DataInspectionFailed` / `Green net check rejected image (input)` 会归一为中文违规原因，并在前端同时显示 `DataInspectionFailed / 400`，不再只展示原始 400 JSON。

默认算力与对应百炼实现一致：标准版 17 算力/秒，Prime 25 算力/秒，分辨率倍率为 480P 0.5、720P 1.0、1080P 2.0。数据宝按账户费率及实际输入、输出视频秒数结算，可在实现方管理中按真实账单覆盖默认值。

## 常量参考

admin「常量参考」通过 `config/constants_registry.py` 自动展示：

- `HappyWanTopenrouterConfig`：两个模型 ID、创建路径和查询路径。
- `DriverImplementation` 中 6 个 TopenRouter 实现名称。
- `DriverImplementationId` 中 ID 159–164。
- `DriverImplementation <-> ID` 映射表中的 6 条对应关系。

## 测试

```bash
.venv/Scripts/python -m pytest tests/drivers/test_happywan_dashscope_v1_driver.py tests/drivers/test_happywan_topenrouter_v1_driver.py -q
```

测试使用模拟配置、HTTP 和 CDN 响应，不调用真实计费接口。
