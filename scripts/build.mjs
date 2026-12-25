/**
 * 构建：把 src/web 的 ESM 模块打包成单文件 IIFE，写入酒馆导入包。
 *
 * 零第三方依赖。只支持本项目约定的模块语法：
 *   import { a, b } from './x.js';
 *   export { a, b };
 */
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ENTRY = join(ROOT, 'src/web/main.js');
const OUT_JS = join(ROOT, 'dist/st-thief-book.js');
const OUT_JSON = join(ROOT, 'st-thief-book.json');

const IMPORT_RE = () => /^[ \t]*import\s*\{[\s\S]*?\}\s*from\s*['"]([^'"]+)['"];?[ \t]*$/gm;
const EXPORT_RE = () => /^[ \t]*export\s*\{[\s\S]*?\};?[ \t]*$/gm;
const DECL_RE = () => /^(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)/gm;

function readVersion() {
  const js = readFileSync(join(ROOT, 'src/web/version.js'), 'utf8');
  const py = readFileSync(join(ROOT, 'src/desktop_bar/__init__.py'), 'utf8');
  const jsVer = js.match(/VERSION\s*=\s*['"]([\d.]+)['"]/)?.[1];
  const pyVer = py.match(/__version__\s*=\s*['"]([\d.]+)['"]/)?.[1];
  if (!jsVer || !pyVer) throw new Error('无法读取版本号（src/web/version.js / src/desktop_bar/__init__.py）');
  if (jsVer !== pyVer) throw new Error(`版本不一致: Web v${jsVer} / Desktop v${pyVer}`);
  return jsVer;
}

const order = [];
const seen = new Map();
const visiting = [];

function visit(file, from) {
  if (seen.has(file)) return;
  if (visiting.includes(file)) {
    throw new Error(`检测到循环依赖: ${[...visiting, file].map(f => relative(ROOT, f)).join(' -> ')}`);
  }
  visiting.push(file);
  const source = readFileSync(file, 'utf8');
  for (const match of source.matchAll(IMPORT_RE())) {
    visit(resolve(dirname(file), match[1]), file);
  }
  visiting.pop();
  seen.set(file, source);
  order.push(file);
}

function stripModuleSyntax(source) {
  return source
    .replace(IMPORT_RE(), '')
    .replace(EXPORT_RE(), '')
    .replace(/^[ \t]*export\s+(?=(?:async\s+)?function|class|const|let|var)/gm, '')
    .split('\n')
    .map(line => (line.startsWith('  ') ? line.slice(2) : line))
    .join('\n')
    .trim();
}

const version = readVersion();
visit(ENTRY, null);

const declared = new Map();
const chunks = [];
for (const file of order) {
  const code = stripModuleSyntax(seen.get(file));
  for (const match of code.matchAll(DECL_RE())) {
    const name = match[1];
    if (declared.has(name)) {
      throw new Error(`顶层标识符重复: ${name}（${relative(ROOT, declared.get(name))} 与 ${relative(ROOT, file)}）`);
    }
    declared.set(name, file);
  }
  chunks.push(`  // ========================================================\n  // ${relative(ROOT, file).replace(/\\/g, '/')}\n  // ========================================================\n${code.split('\n').map(line => (line ? '  ' + line : line)).join('\n')}`);
}

const banner = `/*!
 * ST-Thief-Book (v${version}) — 酒馆助手隐蔽摸鱼阅读与回复工具
 * 构建产物，请勿直接编辑；源码在 src/web/，运行 node scripts/build.mjs 重新生成。
 */`;

const bundled = `${banner}\n(function () {\n  'use strict';\n\n${chunks.join('\n\n')}\n\n})();\n`;

mkdirSync(dirname(OUT_JS), { recursive: true });
writeFileSync(OUT_JS, bundled, 'utf8');

const pkg = JSON.parse(readFileSync(OUT_JSON, 'utf8'));
pkg.content = bundled;
writeFileSync(OUT_JSON, JSON.stringify(pkg, null, 2).replace(/\n/g, '\r\n'));

const kb = (Buffer.byteLength(bundled, 'utf8') / 1024).toFixed(1);
console.log(`已构建 dist/st-thief-book.js（v${version}，${kb} KB，${order.length} 个模块）`);
console.log(`已同步 st-thief-book.json 的 content 字段`);
