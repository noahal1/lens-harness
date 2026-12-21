// scripts/build.mjs — assemble the desktop app into desktop/dist/.
//
// Steps, in order:
//
//   1. make sure the Electron zip and embeddable Python are in desktop/.cache
//      (runs setup.mjs automatically on a fresh checkout),
//   2. stage the *payload* — the Python kernel plus the built web UI, docs,
//      overview site and demo traces — under desktop/.stage/payload,
//   3. stage the embeddable Python under desktop/.stage/python,
//   4. hand both to @electron/packager as extraResource, so the packaged app
//      is a plain folder:
//
//        dist/lens-harness-win32-x64/
//          lens-harness.exe
//          resources/app/            main.js + package.json
//          resources/payload/        lens_harness/, launcher.py, webapp/dist/,
//                                    site/, traces/, examples/
//          resources/python/         python.exe + stdlib zip
//          resources/icon.png
//
// The payload is a directory of ordinary files, not an archive, on purpose:
// the project is about making the orchestration visible, and the desktop
// build keeps the same "you can read everything" property.  Edit a template
// or a trace under resources/payload and restart the app.
//
// Usage:  node scripts/build.mjs [--skip-setup]
// Output: desktop/dist/lens-harness-win32-x64/

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import { copyTree, rmrf, walk, sizeMB } from './lib.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const repoRoot = path.resolve(desktop, '..');
const cache = path.join(desktop, '.cache');
const stage = path.join(desktop, '.stage');
const outDir = path.join(desktop, 'dist');
const APP_NAME = 'lens-harness';
const APP_VERSION = '0.1.0';
const ELECTRON_VERSION = '38.2.0';
const PLATFORM = 'win32';
const ARCH = 'x64';

const skipSetup = process.argv.includes('--skip-setup');

/** Copy a tree, dropping anything whose path matches `skip(relPath)`. */
function copyFiltered(src, dest, skip = () => false) {
  const stat = fs.statSync(src);
  if (stat.isFile()) {
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.copyFileSync(src, dest);
    return;
  }
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const from = path.join(src, entry.name);
    const to = path.join(dest, entry.name);
    const rel = path.relative(src, from).split(path.sep).join('/');
    if (skip(rel, entry)) continue;
    if (entry.isDirectory()) copyFiltered(from, to, skip);
    else if (entry.isFile()) {
      fs.mkdirSync(path.dirname(to), { recursive: true });
      fs.copyFileSync(from, to);
    }
  }
}

/** Stage the Python kernel + web assets the server reads from disk. */
function stagePayload(payloadDir) {
  rmrf(payloadDir);
  fs.mkdirSync(payloadDir, { recursive: true });

  // The kernel package.  __pycache__ is noise; the rest is plain .py.
  copyFiltered(
    path.join(repoRoot, 'lens_harness'),
    path.join(payloadDir, 'lens_harness'),
    (rel) => rel === '__pycache__' || rel.endsWith('.pyc') || rel.includes('__pycache__/'),
  );

  // Built Studio + Docs pages (vite output).  The kernel resolves
  // ../webapp/dist relative to lens_harness/serve.py, so this relative layout
  // is required — not a choice.
  copyFiltered(path.join(repoRoot, 'webapp', 'dist'), path.join(payloadDir, 'webapp', 'dist'));

  // The overview site under /overview/.  .taste-skill is the 163 MB design
  // skill checkout used while building the site, and shots/ are screenshots
  // from the same session; neither is part of the product.
  copyFiltered(
    path.join(repoRoot, 'site'),
    path.join(payloadDir, 'site'),
    (rel) => rel === '.taste-skill' || rel.startsWith('.taste-skill/')
      || rel === 'shots' || rel.startsWith('shots/'),
  );

  // Example graphs; the docs cite them and `lens run` can point at them.
  copyFiltered(
    path.join(repoRoot, 'examples'),
    path.join(payloadDir, 'examples'),
    (rel) => rel === '__pycache__' || rel.includes('__pycache__/') || rel.endsWith('.pyc'),
  );

  // Demo traces: the three pinned runs plus the Studio bundle, minus the
  // developer's LLM key file (user state, never shipped).
  const tracesDst = path.join(payloadDir, 'traces');
  fs.mkdirSync(tracesDst, { recursive: true });
  for (const name of ['r_70b323a6.jsonl', 'r_a0567c7f.jsonl', 'r_c22281d6.jsonl']) {
    const src = path.join(repoRoot, 'traces', name);
    if (fs.existsSync(src)) fs.copyFileSync(src, path.join(tracesDst, name));
  }
  const studioSrc = path.join(repoRoot, 'traces', 'studio');
  if (fs.existsSync(studioSrc)) {
    copyFiltered(
      studioSrc,
      path.join(tracesDst, 'studio'),
      (rel) => rel === '.llm-config.json' || rel.endsWith('.tmp'),
    );
  }

  // launcher.py lives at the payload root so packaged mode and dev mode use
  // the same relative path (desktop/launcher.py in dev == payload/launcher.py
  // packaged).
  fs.copyFileSync(path.join(desktop, 'launcher.py'), path.join(payloadDir, 'launcher.py'));

  const count = [...walk(payloadDir)].length;
  console.log(`[build] payload staged: ${count} files, ${sizeMB(payloadDir).toFixed(1)} MB`);
}

/** Stage the embeddable Python interpreter. */
function stagePython(pythonDir) {
  rmrf(pythonDir);
  fs.mkdirSync(pythonDir, { recursive: true });
  copyFiltered(path.join(cache, 'python-embed'), pythonDir);
  console.log(`[build] python staged: ${sizeMB(pythonDir).toFixed(1)} MB`);
}

async function main() {
  // 1. runtime inputs
  if (!skipSetup) {
    if (!fs.existsSync(path.join(cache, 'electron-dist', 'electron.exe'))
      || !fs.existsSync(path.join(cache, 'python-embed', 'python.exe'))) {
      console.log('[build] runtime inputs missing; running setup');
      execFileSync(process.execPath, [path.join(here, 'setup.mjs')], { stdio: 'inherit' });
    }
  }
  const electronZipDir = cache;
  const electronZip = path.join(electronZipDir, `electron-v${ELECTRON_VERSION}-${PLATFORM}-${ARCH}.zip`);
  if (!fs.existsSync(electronZip)) {
    throw new Error(
      `missing ${electronZip}. Run "node scripts/setup.mjs" (or npm run setup) first.`,
    );
  }
  if (!fs.existsSync(path.join(cache, 'python-embed', 'python.exe'))) {
    throw new Error('missing desktop/.cache/python-embed/python.exe; run npm run setup');
  }

  // 2-3. staging
  const payloadDir = path.join(stage, 'payload');
  const pythonDir = path.join(stage, 'python');
  stagePayload(payloadDir);
  stagePython(pythonDir);
  fs.copyFileSync(path.join(desktop, 'build', 'icon.png'), path.join(stage, 'icon.png'));

  // 4. package
  const { packager } = await import('@electron/packager');
  rmrf(path.join(outDir, `${APP_NAME}-${PLATFORM}-${ARCH}`));
  const appPaths = await packager({
    dir: desktop,
    out: outDir,
    name: APP_NAME,
    executableName: APP_NAME,
    appVersion: APP_VERSION,
    buildVersion: APP_VERSION,
    electronVersion: ELECTRON_VERSION,
    platform: PLATFORM,
    arch: ARCH,
    electronZipDir,
    // No production node_modules: main.js only uses Electron/Node built-ins.
    prune: false,
    asar: false,
    overwrite: true,
    // Stage directly in the output directory: the build never needs the OS
    // temp dir, which is often outside the workspace and read-only under a
    // sandbox.
    tmpdir: false,
    icon: path.join(desktop, 'build', 'icon.ico'),
    extraResource: [payloadDir, pythonDir, path.join(stage, 'icon.png')],
    win32metadata: {
      CompanyName: 'lens-harness',
      FileDescription: 'lens-harness — visual agent orchestration workbench',
      ProductName: APP_NAME,
      InternalName: APP_NAME,
      OriginalFilename: `${APP_NAME}.exe`,
    },
    // Only the Electron entry points belong in resources/app; everything else
    // is either staged as extraResource or is build tooling.
    ignore: [
      /^\/scripts(\/|$)/,
      /^\/build(\/|$)/,
      /^\/\.cache(\/|$)/,
      /^\/\.stage(\/|$)/,
      /^\/dist(\/|$)/,
      /^\/node_modules(\/|$)/,
      /^\/launcher\.py$/,
    ],
  });

  const outPath = appPaths[0];
  console.log(`[build] packaged: ${outPath}`);
  const exe = path.join(outPath, `${APP_NAME}.exe`);
  for (const required of [
    exe,
    path.join(outPath, 'resources', 'app', 'main.js'),
    path.join(outPath, 'resources', 'payload', 'launcher.py'),
    path.join(outPath, 'resources', 'payload', 'lens_harness', 'serve.py'),
    path.join(outPath, 'resources', 'payload', 'webapp', 'dist', 'studio.html'),
    path.join(outPath, 'resources', 'python', 'python.exe'),
  ]) {
    if (!fs.existsSync(required)) throw new Error(`packaged output missing ${required}`);
  }
  console.log(`[build] done: ${sizeMB(outPath).toFixed(0)} MB total`);
  console.log('[build] verify: run the exe with --self-test, e.g.');
  console.log(`        "${exe}" --self-test --self-test-out "${path.join(outDir, 'self-test.json')}"`);
}

main().catch((err) => {
  console.error(`[build] FAILED: ${err.stack || err.message}`);
  process.exit(1);
});
