// scripts/setup.mjs — download and unpack the two runtime inputs.
//
// The desktop app needs exactly two things that are not in the repo:
//
//   * the Electron runtime zip (the window + Chromium + Node), and
//   * an embeddable CPython (the kernel is pure stdlib, so the ~20 MB embed
//     build is enough — no pip, no virtualenv).
//
// Both are cached under desktop/.cache and are downloaded with Node's own
// https module, not curl/Invoke-WebRequest: those are unreliable on Windows
// behind proxies and the project should not depend on a shell tool.
//
// Usage:  node scripts/setup.mjs [--force]
// Exit 0 when both are present; non-zero with a clear message otherwise.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { download, extractZip, sha256 } from './lib.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const cache = path.join(desktop, '.cache');
const force = process.argv.includes('--force');

// Pinned versions.  Electron matches devDependencies.electron; Python is the
// newest 3.13 embed build that the kernel's tests ran on.
export const ELECTRON_VERSION = '38.2.0';
export const PYTHON_VERSION = '3.13.7';
const ARCH = process.platform === 'win32' && process.arch === 'x64' ? 'win32-x64' : null;

// Download mirrors, tried in order.  npmmirror is a full mirror of the
// electron release assets; the GitHub URL is the canonical fallback.
const ELECTRON_URLS = [
  `https://cdn.npmmirror.com/binaries/electron/${ELECTRON_VERSION}/electron-v${ELECTRON_VERSION}-win32-x64.zip`,
  `https://github.com/electron/electron/releases/download/v${ELECTRON_VERSION}/electron-v${ELECTRON_VERSION}-win32-x64.zip`,
];
const PYTHON_URLS = [
  `https://www.python.org/ftp/python/${PYTHON_VERSION}/python-${PYTHON_VERSION}-embed-amd64.zip`,
  `https://mirrors.huaweicloud.com/python/${PYTHON_VERSION}/python-${PYTHON_VERSION}-embed-amd64.zip`,
];

async function ensureZip(label, zipPath, urls, expectedSha) {
  if (!force && fs.existsSync(zipPath) && fs.statSync(zipPath).size > 1024) {
    console.log(`[setup] ${label}: cached ${path.relative(desktop, zipPath)}`);
    return;
  }
  let lastErr = null;
  for (const url of urls) {
    try {
      console.log(`[setup] ${label}: downloading ${url}`);
      await download(url, zipPath, (got, total) => {
        if (total) process.stdout.write(`\r[setup] ${label}: ${(got / 1048576).toFixed(1)}/${(total / 1048576).toFixed(1)} MB`);
      });
      process.stdout.write('\n');
      if (expectedSha) {
        const actual = sha256(zipPath);
        if (actual !== expectedSha) throw new Error(`sha256 mismatch: ${actual} != ${expectedSha}`);
      }
      console.log(`[setup] ${label}: saved ${fs.statSync(zipPath).size} bytes`);
      return;
    } catch (err) {
      lastErr = err;
      console.warn(`[setup] ${label}: ${url} failed: ${err.message}`);
      try { fs.rmSync(zipPath, { force: true }); } catch { /* ignore */ }
    }
  }
  throw new Error(`could not download ${label}: ${lastErr && lastErr.message}`);
}

async function main() {
  if (!ARCH) {
    throw new Error(`unsupported platform ${process.platform}/${process.arch}; this build targets Windows x64`);
  }
  fs.mkdirSync(cache, { recursive: true });

  // @electron/packager looks for electron-v<ver>-<platform>-<arch>.zip in
  // electronZipDir, so the cache file must carry exactly that name.
  const electronZip = path.join(cache, `electron-v${ELECTRON_VERSION}-win32-x64.zip`);
  const electronDir = path.join(cache, 'electron-dist');
  await ensureZip('electron', electronZip, ELECTRON_URLS);
  if (force || !fs.existsSync(path.join(electronDir, 'electron.exe'))) {
    console.log('[setup] electron: extracting');
    fs.rmSync(electronDir, { recursive: true, force: true });
    await extractZip(electronZip, electronDir);
  }
  if (!fs.existsSync(path.join(electronDir, 'electron.exe'))) {
    throw new Error('electron zip did not contain electron.exe');
  }
  console.log('[setup] electron: ready');

  const pythonZip = path.join(cache, 'python-embed.zip');
  const pythonDir = path.join(cache, 'python-embed');
  await ensureZip('python', pythonZip, PYTHON_URLS);
  if (force || !fs.existsSync(path.join(pythonDir, 'python.exe'))) {
    console.log('[setup] python: extracting');
    fs.rmSync(pythonDir, { recursive: true, force: true });
    await extractZip(pythonZip, pythonDir);
  }
  if (!fs.existsSync(path.join(pythonDir, 'python.exe'))) {
    throw new Error('python embed zip did not contain python.exe');
  }
  // The embeddable distribution ships a `python313._pth` that makes it ignore
  // PYTHONPATH.  That is fine: launcher.py inserts the payload root into
  // sys.path itself, so nothing here needs to be edited.
  console.log('[setup] python: ready');
  console.log('[setup] done. Next: npm run dist');
}

main().catch((err) => {
  console.error(`[setup] FAILED: ${err.message}`);
  process.exit(1);
});
