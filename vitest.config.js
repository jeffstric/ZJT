import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

// 浏览器页面的动态 import 用部署根路径（/js/storyboard/...，见
// location_world_editor.js），vitest 里映射到仓库相对文件，让纯逻辑
// 测试能副作用加载 IIFE 模块。
const webRoot = fileURLToPath(new URL('./web/', import.meta.url));

export default defineConfig({
  resolve: {
    alias: [
      { find: /^\/js\//, replacement: webRoot + 'js/' },
    ],
  },
  test: {
    environment: 'jsdom',
    include: ['web/**/*.test.js'],
    globals: true,
    setupFiles: ['web/tests/setup.js'],
  },
});
