// 统一验证入口: node tests/run_all.mjs
// 顺序：构建 → 语法检查 → JS 单测 → Python 单测（任一失败则退出码 1）
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { readdirSync } from 'node:fs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const node = process.execPath;

// 逐模块校验 Web 源码（ESM 语法/重复导出），避免打包器剥离 import/export 后掩盖源级错误。
function listSourceModules(dir, prefix = 'src/web') {
  const out = [];
  for (const entry of readdirSync(resolve(ROOT, dir), { withFileTypes: true })) {
    const rel = `${dir}/${entry.name}`;
    if (entry.isDirectory()) out.push(...listSourceModules(rel, prefix));
    else if (entry.name.endsWith('.js')) out.push(rel);
  }
  return out;
}
const esmSourceCheck = listSourceModules('src/web')
  .map(file => `"${node}" --check "${file}"`)
  .join(' && ');

// 托盘助手/桌面端依赖 tkinter；优先挑一个带 tkinter 的解释器（py -3 通常指向系统 Python）。
function detectPython() {
  if (process.env.PYTHON) return process.env.PYTHON;
  for (const candidate of ['py -3', 'python']) {
    const probe = spawnSync(`${candidate} -c "import tkinter"`, { cwd: ROOT, shell: true, stdio: 'ignore' });
    if (probe.status === 0) return candidate;
  }
  return 'python';
}

const python = detectPython();
const pyEnv = { PYTHONIOENCODING: 'utf-8', ST_THIEF_OFFLINE: '1' };
const steps = [
  ['构建 Web 单文件', `"${node}" scripts/build.mjs`, {}],
  ['Web 源码 ESM 语法检查', esmSourceCheck, {}],
  ['JS 语法检查', `"${node}" --check dist/st-thief-book.js`, {}],
  ['Python 语法检查', `${python} -m compileall -q src/desktop_bar`, pyEnv],
  ['过滤引擎单测', `"${node}" tests/test_filter_engine.mjs`, {}],
  ['楼层可读性单测', `"${node}" tests/test_floor_resync.mjs`, {}],
  ['桌面桥接协议回归', `"${node}" tests/test_bridge_protocol.mjs`, { ST_THIEF_PYTHON: python }],
  ['桥接协议 v2（刷新/旧桌面兼容）', `"${node}" tests/test_bridge_v2.mjs`, {}],
  ['v4.10.17 桥接事务/持久化/混版回归', `"${node}" tests/test_v41017_bridge.mjs`, { ST_THIEF_PYTHON: python }],
  ['v4.10.17 桌面端 pending/配置来源/绑定回归', `${python} tests/test_v41017_desktop.py`, pyEnv],
  ['v4.10.18 桥接长期幂等/协议矩阵回归', `"${node}" tests/test_v41018_bridge.mjs`, { ST_THIEF_PYTHON: python }],
  ['v4.10.18 迁移台账/双向混版回归', `${python} tests/test_v41018_regressions.py`, pyEnv],
  ['v4.10.19 发送状态与恢复体验回归', `${python} tests/test_v41019_ux.py`, pyEnv],
  ['桌面配置/密钥单测', `${python} tests/test_desktop_config.py`, pyEnv],
  ['评审缺陷回归（伪装/回执/目录回退）', `${python} tests/test_review_regressions.py`, pyEnv],
  ['协议兼容/重启恢复/配置来源回归', `${python} tests/test_protocol_compat.py`, pyEnv],
  ['分屏阅读单测', `${python} tests/test_paged_reading.py`, pyEnv],
  ['live 功能模块单测', `${python} tests/test_live_features.py`, pyEnv],
  ['WS 认证实测', `${python} tests/test_ws_auth.py`, pyEnv],
];

const failed = [];
for (const [name, command, env] of steps) {
  console.log(`\n=== ${name} ===`);
  const r = spawnSync(command, {
    cwd: ROOT,
    stdio: 'inherit',
    env: { ...process.env, ...env },
    shell: true,
  });
  if (r.error || r.status !== 0) failed.push(name);
}

if (failed.length) {
  console.error(`\n失败 ${failed.length}/${steps.length}: ${failed.join('、')}`);
  process.exit(1);
}
console.log(`\n全部 ${steps.length} 项检查通过（Python: ${python}）`);
