<!-- 感谢你的贡献！请按模板填写，不适用的小节可以删掉。 -->
<!-- Thanks for contributing! Please fill in the template; delete sections that do not apply. -->

## 变更说明 / Description

<!-- 改了什么、为什么改。 / What changed and why. -->

关联 Issue / Related issue: Closes #

## 变更类型 / Type of change

- [ ] Bug 修复 / Bug fix
- [ ] 新功能 / New feature
- [ ] 文档 / Documentation
- [ ] 重构 / Refactor
- [ ] 其他 / Other

## 自检清单 / Checklist

- [ ] 我已阅读[贡献指南](https://github.com/jeffstric/ZJT/blob/main/CONTRIBUTING.md)与[行为准则](https://github.com/jeffstric/ZJT/blob/main/CODE_OF_CONDUCT.md)。 / I have read the [contributing guide](https://github.com/jeffstric/ZJT/blob/main/CONTRIBUTING_EN.md) and the [code of conduct](https://github.com/jeffstric/ZJT/blob/main/CODE_OF_CONDUCT.md).
- [ ] 提交信息符合 `type(scope): 描述` 格式。 / Commit messages follow Conventional Commits.
- [ ] Web 接口中没有在 `async` 函数里调用同步阻塞函数。 / No synchronous blocking calls inside `async` functions.
- [ ] 所有 `Future.result()` 调用都显式传了 `timeout=`；`asyncio.wait_for` 包裹的 coroutine 用 `try/finally` 清理了资源。 / Every `Future.result()` has an explicit `timeout=`; coroutines wrapped by `asyncio.wait_for` clean up in `try/finally`.
- [ ] `import` 语句都在模块顶部。 / All `import` statements are at module level.
- [ ] 如涉及数据库：迁移用 `python scripts/new_migration.py` 生成，保持单一 head，并同步更新了 `model/` 下对应的模型文件。 / If the database is involved: the migration was generated with `scripts/new_migration.py`, there is a single head, and the matching model file was updated.
- [ ] 如给 `execute_tool` 新增了关键字参数：已同步更新所有实现者（含测试中的 fake）。 / If a keyword argument was added to `execute_tool`: every implementer (including test fakes) was updated.
- [ ] 如改动前端：不可信内容经 `secureRenderMarkdown` 渲染，转义使用 `web/js/escape.js`，没有把 `auth_token` 拼进 URL；`video_workflow.html` 新增的节点可在工作流重新加载后复原。 / If the front end changed: untrusted content goes through `secureRenderMarkdown`, escaping uses `web/js/escape.js`, no `auth_token` in URLs, and new workflow nodes survive a reload.
- [ ] 没有提交 `enterprise/` 目录的任何内容、密钥或本地配置文件。 / Nothing from `enterprise/`, no secrets, and no local config files were committed.
- [ ] 已同步更新 `docs/` 下的相关文档。 / Related docs under `docs/` were updated.

## 测试 / Testing

<!-- 写下你运行过的命令和结果。 / List the commands you ran and their results. -->
<!-- 仓库存在一批历史遗留的失败用例：请对比改动前后的失败清单，确认没有新增失败。 -->
<!-- The repository has long-standing failing tests: diff the failure lists before and after your change to confirm there are no new failures. -->

- [ ] 已运行相关的 pytest 用例或 `scripts/testing/run_unit_tests.py` / Relevant pytest cases or `scripts/testing/run_unit_tests.py` were run
- [ ] 如改动前端，已运行 `npm run test` / If the front end changed, `npm run test` was run
- [ ] 已运行 `CONTRIBUTING.md`「提交前自检」中的 lint 脚本 / The lint scripts from the "Pre-submit Checks" section of `CONTRIBUTING.md` were run

## 截图 / Screenshots

<!-- UI 变更请附上改动前后的截图。 / For UI changes, attach before-and-after screenshots. -->
