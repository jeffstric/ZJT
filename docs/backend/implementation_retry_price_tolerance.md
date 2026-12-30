# 自动替换实现方价格差异上限（用户级）

首页「用户设置 → 服务商偏好」顶部的用户级开关。实现方失败自动重试
（`implementation_retry`，见 [implementation_lock.md](implementation_lock.md)）
换供应商时，限制候选实现方的算力（价格）差异：

- **差异百分比** = (候选算力 − 基准算力) / 基准算力 × 100%。例：基准 10、候选 20
  → 差异 100%（"贵了一倍"）。
- **基准** = 任务**首次提交时实际使用的实现方**的算力（`implementation_attempts`
  中 `attempt_number` 最小一条；无记录时回退当前失败实现方）。
  锚定首次实现方而非"当前失败的"，多轮重试（A→B→C）基准不会越漂越贵。
- **阈值**：10 ~ 1000000 的整数（常量 `RETRY_PRICE_TOLERANCE_MIN/MAX_PERCENT`，
  `config/constant.py`）。100 = 最多贵一倍；数字越大限制越松，关闭开关 = 不限制
  （默认，旧行为）。**默认档 130%**（`RETRY_PRICE_TOLERANCE_DEFAULT_PERCENT`，
  2026-12-15 用户拍板）：从没存过阈值的用户开启开关时，前端预填/接口缺省即 130。
- **比较**：整数运算 `candidate * 100 <= baseline * (100 + threshold)`（含等号）。
- **价格口径**：`get_computing_power_for_task(task_type, duration, implementation, context)`
  + `build_context_from_task_record(ai_tool)`——与实际扣费同一口径（时长档位、
  分辨率/image_mode 等修饰符一致），仅实现方不同。

## 容错边界（全部放行 = 不过滤，价格数据缺失不阻断重试）

| 场景 | 行为 |
|------|------|
| 偏好未开启 / 未设置 / 值非法 / 读取异常 | 不过滤 |
| `user_id` 缺失 | 不查偏好，不过滤 |
| 基准算力取不到（首次记录无 + 失败实现方解析不出，或算力为 0） | 不过滤 |
| 候选算力取不到（0） | 该候选放行 |

## 过滤位置

`PipelineDriverFactory.select_before_finish_retry_candidate`
（`task/pipeline_drivers/__init__.py`），候选循环内位于「已启用检查」之后、
「驱动实例化 / 输入兼容校验」之前。跳过时打 INFO 日志（含基准/候选算力与阈值）。

`enterprise/task/retry_handler.py` 调用时透传 `user_id`。

生效后创建的重试步骤 `params` 附审计字段：`price_tolerance_percent`、
`price_baseline_power`（当时生效的阈值与基准算力，便于事后排查"为什么跳过/为什么选它"）。

与其他门控的关系（在既有门控之上叠加，全部满足才能成为候选）：

```
管理端 retry_settings.global_enabled
extra_config.implementation_lock / 用户 lock   （固定供应商：不切换）
重试次数上限（_MAX_RETRY_IMPLEMENTATIONS = 3）
已尝试过的实现方跳过
实现方已启用
本开关：价格差异 ≤ 阈值          ← 新增
驱动可实例化（有 key 等配置）
输入契约兼容（validate_input_compatibility）
```

## 存储

`user_preferences` 表（无需 Alembic 迁移，`pref_type` 数据行）：

- `user_id` = 用户，`world_id` = `PREF_WORLD_ID_GLOBAL`（"_global"）
- `pref_type` = `retry_price_tolerance`（`model/user_preferences.py::PREF_TYPE_RETRY_PRICE_TOLERANCE`）
- `config_value` = `{"enabled": true, "threshold": 150}`；关闭时
  `{"enabled": false, "threshold": <上次输入>}`（threshold 保留便于重新开启兜底）

## API

`GET /api/user/retry-price-tolerance` → `{"enabled": bool, "threshold": int|null}`；
存储值非法时回退关闭态，接口不报错。

`PUT /api/user/retry-price-tolerance`：

```json
{ "enabled": true, "threshold": 150 }
```

`threshold` 须为 10 ~ 1000000 的整数（bool 拒绝），否则 400 且不落库。
请求体缺省 `threshold` 时取默认档 130。
社区版（`api/user.py`）与商业版（`enterprise/routes/user.py`）同款实现，
共享 `api/user.py` 的校验与 payload，行为一致。

## 前端

`web/index.html` 服务商偏好 tab 顶部：复选框「限制失败自动替换时的算力增幅」
+ 百分比数字输入（min=10，开启时显示，未存过阈值时预填默认档 130）。用户侧
将基准称为「任务开始时使用的供应商」，并展示随阈值联动的总倍率与 10 算力示例；
默认 130 对应最高 2.3 倍、示例上限 23 算力。折叠的详细规则说明算力口径、低价
候选放行及算力数据缺失时的容错行为。社区版（`isCommunityEdition`）与保存中禁用，
保存失败回滚开关状态。
JS：`web/js/index_app.js`（计算属性 `retryPriceToleranceExample` 生成示例；
`loadRetryPriceTolerance` / `handleRetryPriceToleranceChange` 随
`loadImplementationPreferences` 一并加载）。用户设置的固定文案、保存反馈和统计时长使用
`web/i18n/locales/<locale>/user_settings.json` 中的词条，支持全部 13 种界面语言。

作用范围同实现方偏好：同一 `user_id` 的任务失败重试都会遵守，与入口无关
（分镜 / 营销智能体 / 工作流 / CLI）。

## 测试

- `tests/task/test_retry_price_tolerance.py` — 过滤语义（跳过/边界/基准锚定/容错降级）
- `tests/api/test_user_retry_price_tolerance_api.py` — GET/PUT 校验与落库
- `tests/model/test_implementation_attempts.py` — `get_first_attempt_implementation`
- `tests/api/test_retry_price_tolerance_threshold.py` — 最小阈值 10 与非法值校验
- `web/tests/index_retry_price_tolerance.test.js` — 前端渲染与校验/回滚逻辑
