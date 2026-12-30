# 快速配置指南

本文档说明如何使用管理后台的「快速配置」功能，一次性配置多个 API 密钥。

---

## 首次安装引导

**系统会自动引导首位用户完成配置：**

1. 第一个注册的用户自动成为**管理员**
2. 注册成功后自动跳转到管理后台的「快速配置」页面
3. 完成配置后，系统会引导查看[使用手册](https://bq3mlz1jiae.feishu.cn/wiki/W1h2wCK3mi1CgDk36LEcVqggnLe)

---

## 功能入口

1. 登录管理后台（需要管理员权限）
2. 点击左侧菜单「系统配置」
3. 点击页面顶部的「🚀 快速配置」按钮

---

## 配置项说明

### 1. 多媒 (Duomi) 配置

| 配置项 | 必填 | 说明 |
|--------|------|------|
| Token | ✅ | Duomi API 访问令牌 |

**影响的服务：**
- Nano Banana 图片编辑（标准版）
- Nano Banana Pro 图片编辑（加强版）
- Sora2 视频生成
- Kling 可灵视频生成
- Veo3 Google Veo 视频生成

**获取方式：** 访问 [duomiapi.com](https://duomiapi.com) 注册账号获取 Token

---

### 2. Google/Gemini 配置

| 配置项 | 必填 | 说明 |
|--------|------|------|
| API Key | ✅ | Google API 密钥 |
| Base URL | ❌ | API 代理地址（可选，默认使用第三方代理） |

**影响的服务：**
- 剧本创作（AI 剧本生成）
- AI 对话交互

**获取方式：** 
- 官方：访问 [Google AI Studio](https://aistudio.google.com/) 获取 API Key
- 代理：使用第三方代理服务，填写对应的 Base URL

**测试连接：** 填写 API Key 后，可点击「🔗 测试连接」验证配置是否正确

---

### 3. RunningHub 配置

| 配置项 | 必填 | 说明 |
|--------|------|------|
| API Key | ✅ | RunningHub API 密钥 |

**影响的服务：**
- LTX2.3 视频生成
- MiniMax H3 视频生成（首尾帧 / 参考生视频）
- 数字人合成
- （LTX2.0 / Wan2.2 图生视频已关闭，配置保留但不可新建任务）

**获取方式：** 访问 [runninghub.cn](https://www.runninghub.cn) 注册账号获取 API Key

### 4. DeepSeek 配置

| 配置项 | 必填 | 说明 |
|--------|------|------|
| API Key | ✅ | DeepSeek API 密钥 |
| Base URL | ❌ | API 代理地址（可选，默认 `https://api.deepseek.com`） |

**影响的服务：**
- 剧本创作（AI 剧本生成）
- AI 对话交互
- 剧本拆分

**获取方式：** 访问 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys) 获取 API Key

---

### 5. 火山引擎（多媒体）真人库开关

「火山引擎（多媒体）」卡片在填写 API Key 后会展开「真人库（私域素材库）」开关：

| 配置项 | 必填 | 说明 |
|--------|------|------|
| 真人库开关 | ❌ | 开启 = 真人参考图上传火山官方私域素材库加白（`asset://` 引用）；关闭 = 本地人脸遮盖（默认） |
| Access Key (AK) | 开启时必填 | 素材库 Action 接口 AK/SK 签名凭据，与视频 API Key 相互独立（火山控制台「API 访问密钥」获取） |
| Secret Key (SK) | 开启时必填 | 与 AK 配对 |
| 素材库接口地址 | ❌ | 缺省回落 `https://ark.cn-beijing.volces.com` |

另：huimengi 卡片提供真人库素材接口地址（可选）配置项；TopenRouter 为完整卡片
（API Key / Base URL / 素材接口 Token / 素材库地址），真人素材模式代码写死为
asset_library（配置项已移除），无需选择。

---

## 推荐方案与快速选择

智剧通 API 正在逐步下线，卡片上已不再显示「推荐」标签。

弹窗右上角的 **「快速选择」** 会一键选中当前推荐组合：

| 服务商 | 分类 | 说明 |
|--------|------|------|
| DeepSeek | 大模型 | 剧本创作、AI 对话、剧本拆分 |
| 多米 (Duomi) | 生图 + 生视频 | 共用同一 Token，覆盖 Nano Banana、Sora2、Kling、Veo3 等 |
| 可灵官方 | 多媒体 | 配置独立 API Key 与 Base URL，覆盖可灵 4.5 Preview 文生/图生视频 |

也可在左侧手动勾选其他服务商（含智剧通 API、火山引擎、Qwen 等）。

---

## 使用步骤

1. **打开快速配置弹窗**
   - 点击「🚀 快速配置」按钮

2. **选择服务商（可选）**
   - 点击右上角「快速选择」自动选中 DeepSeek + 多米
   - 或在左侧按分类手动勾选服务商（大模型 / 多媒体，多媒体合并生图+生视频+其他；每个分类内推荐供应商优先排在最前）
   - 点击已选中的卡片不会取消选中，而是联动右侧定位到对应配置卡片；取消选中请用右侧卡片右上角的 ✕
   - 若后端已有某服务商的必填配置（如多米 Token），打开弹窗时会自动勾选；共享同一配置键的条目（如 `volcengine.api_key` 对应的火山大模型与多媒体条目）会同时勾选

3. **填写配置**
   - 填写各服务的 API Key/Token
   - 可只填写需要的配置项，留空的配置不会被修改

4. **测试连接（可选）**
   - 对于 Google / Qwen 配置，可点击「测试连接」验证 API Key 有效性

5. **保存配置**
   - 点击「保存所有配置」一次性保存
   - 或点击右侧单个配置卡片上的「保存」按钮
   - 配置立即生效，无需重启服务
   - 保存后若某服务商的密钥（API Key/Token）为空，左侧选中会自动撤销（右侧配置卡片随之移除）；共享同一密钥的条目（如火山大模型/多媒体）按 `baseName` 整组一并撤销，可再次点击左侧卡片选中并重新填写

---

## 注意事项

1. **首次使用前需初始化配置**
   - 如果是新安装的系统，需要先点击「初始化配置」按钮，将默认配置导入数据库

2. **敏感配置自动脱敏**
   - API Key/Token 等敏感配置在列表中会脱敏显示（如 `abcd****wxyz`）
   - 可通过「👁️ 查看」按钮查看完整值

3. **配置修改记录**
   - 所有配置修改都会记录历史，可通过「历史」按钮查看

---

## API 参考

### 批量更新配置

**请求**
```
PUT /api/admin/config/batch
Authorization: Bearer <token>
Content-Type: application/json

{
  "configs": [
    { "key": "duomi.token", "value": "your_token" },
    { "key": "llm.google.api_key", "value": "your_api_key" },
    { "key": "llm.google.gemini_base_url", "value": "https://api.jiekou.ai" },
    { "key": "runninghub.api_key", "value": "your_api_key" }
  ]
}
```

**响应**
```json
{
  "code": 0,
  "message": "批量更新完成，成功更新 3 条配置",
  "data": {
    "results": [
      { "key": "duomi.token", "status": "updated" },
      { "key": "llm.google.api_key", "status": "updated" },
      { "key": "runninghub.api_key", "status": "unchanged" }
    ],
    "errors": []
  }
}
```

### 测试 Google 连接

**请求**
```
POST /api/admin/config/test-google
Authorization: Bearer <token>
Content-Type: application/json

{
  "api_key": "your_google_api_key",
  "base_url": "https://api.aicodemirror.com"  // 可选
}
```

**响应（成功）**
```json
{
  "code": 0,
  "message": "连接成功",
  "data": {
    "success": true,
    "model_count": 15,
    "sample_models": ["gemini-pro", "gemini-pro-vision", ...]
  }
}
```

**响应（失败）**
```json
{
  "code": 1,
  "message": "API Key 无效",
  "data": {
    "success": false,
    "error": "Invalid API Key"
  }
}
```
