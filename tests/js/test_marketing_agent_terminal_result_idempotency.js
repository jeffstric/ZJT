const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const html = fs.readFileSync(
  path.join(__dirname, '../../web/js/marketing_agent.js'),
  'utf8'
);

// 背景（2026-11-26 会话 ae0435d2 事故）：视频/图片任务失败后，切换会话或刷新页面时
// recoverVideoTasksFromAssistantMessages / recoverPendingTasks 会把已终结任务重新拉起
// 轮询，get-status 秒回 FAILED 终态，pending 行早已被替换 → fallback append 又写一条
// 「视频生成失败」，刷新几次冒几条。修复：terminalGenerationKeys 终态幂等集合——
// 终态只处理一次，恢复入口拒绝已终结任务（跨刷新由后端 replace-pending-task
// duplicate 判重兜底，见 tests/api/test_script_writer_replace_pending_dedupe.py）。

// 1. 终态幂等集合声明
assert.equal(
  html.includes('const terminalGenerationKeys = new Set()'),
  true,
  'terminalGenerationKeys set should be declared'
);

// 2. 切换会话时随其他轮询状态一起重置
const clearStart = html.indexOf('function clearAllTaskIntervals');
assert.notEqual(clearStart, -1, 'clearAllTaskIntervals should exist');
const clearEnd = html.indexOf('}', html.indexOf('directGenerationTasks.clear()', clearStart));
assert.ok(
  html.slice(clearStart, clearEnd).includes('terminalGenerationKeys.clear()'),
  'clearAllTaskIntervals should reset terminalGenerationKeys'
);

// 3. Agent 轮询终态分支幂等：先查重再写入集合
for (const fnName of ['function pollAgentVideoStatus', 'function pollAgentImageStatus']) {
  const fnStart = html.indexOf(fnName);
  assert.notEqual(fnStart, -1, `${fnName} should exist`);
  const fnEnd = html.indexOf('\n            function ', fnStart + fnName.length);
  const body = html.slice(fnStart, fnEnd === -1 ? undefined : fnEnd);
  const guardIdx = body.indexOf('if (terminalGenerationKeys.has(pollKey)) return;');
  assert.notEqual(guardIdx, -1, `${fnName} terminal branch should check terminalGenerationKeys before writing`);
  assert.ok(
    body.indexOf('terminalGenerationKeys.add(pollKey);', guardIdx) !== -1,
    `${fnName} terminal branch should mark the pollKey as terminal`
  );
}

// 4. 直连模式轮询终态分支幂等（成功/失败两个分支都守卫 task.pollKey）
const directStart = html.indexOf('async function checkDirectGenerationStatus');
assert.notEqual(directStart, -1, 'checkDirectGenerationStatus should exist');
const directEnd = html.indexOf('async function checkImageStatus', directStart);
const directBody = html.slice(directStart, directEnd);
const directGuardCount = (directBody.match(/if \(terminalGenerationKeys\.has\(task\.pollKey\)\) return;/g) || []).length;
assert.ok(
  directGuardCount >= 2,
  `checkDirectGenerationStatus should guard both success and failure terminal branches (got ${directGuardCount})`
);
const directAddCount = (directBody.match(/terminalGenerationKeys\.add\(task\.pollKey\)/g) || []).length;
assert.ok(
  directAddCount >= 2,
  `checkDirectGenerationStatus should mark both terminal branches (got ${directAddCount})`
);

// 5. 任务提交入口拒绝已终结任务（恢复路径不再重启轮询）
for (const fnName of ['function handleVideoTaskSubmitted', 'function handleImageTaskSubmitted']) {
  const fnStart = html.indexOf(fnName);
  assert.notEqual(fnStart, -1, `${fnName} should exist`);
  const fnEnd = html.indexOf('activeGenerationPollKeys.add(pollKey);', fnStart);
  assert.ok(
    html.slice(fnStart, fnEnd).includes('if (terminalGenerationKeys.has(pollKey)) return;'),
    `${fnName} should reject already-terminal tasks before restarting polling`
  );
}

// 6. 历史 pending 恢复路径同样幂等
const recoverStart = html.indexOf('async function recoverPendingTasks');
assert.notEqual(recoverStart, -1, 'recoverPendingTasks should exist');
const recoverEnd = html.indexOf('// 选择会话', recoverStart);
const recoverBody = html.slice(recoverStart, recoverEnd === -1 ? undefined : recoverEnd);
assert.ok(
  recoverBody.includes('if (terminalGenerationKeys.has(pollKey)) continue;'),
  'recoverPendingTasks terminal branch should skip already-terminal tasks'
);
assert.ok(
  recoverBody.includes('terminalGenerationKeys.add(pollKey);'),
  'recoverPendingTasks terminal branch should mark the pollKey as terminal'
);

console.log('test_marketing_agent_terminal_result_idempotency: all assertions passed');
