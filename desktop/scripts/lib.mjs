// scripts/lib.mjs — small shared helpers for the desktop scripts.
//
// Kept separate from setup.mjs/build.mjs so both scripts use the same
// download/extract/hash code and neither needs a shell tool (curl, tar,
// Expand-Archive) that behaves differently across Windows installs.

import crypto from 'node:crypto';
import fs from 'node:fs';
import https from 'node:https';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/** Follow redirects and write the response body to `dest`. */
export function download(url, dest, onProgress) {
  return new Promise((resolve, reject) => {
    const go = (current, redirects = 0) => {
      if (redirects > 8) {
        reject(new Error('too many redirects'));
        return;
      }
      https
        .get(current, { headers: { 'user-agent': 'lens-harness-desktop-setup' } }, (res) => {
          if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
            const next = new URL(res.headers.location, current).toString();
            res.resume();
            go(next, redirects + 1);
            return;
          }
          if (res.statusCode !== 200) {
            res.resume();
            reject(new Error(`HTTP ${res.statusCode} for ${current}`));
            return;
          }
          const total = Number(res.headers['content-length'] || 0);
          let got = 0;
          const out = fs.createWriteStream(dest);
          res.on('data', (chunk) => {
            got += chunk.length;
            if (onProgress) onProgress(got, total);
          });
          res.pipe(out);
          out.on('finish', () => out.close(() => resolve()));
          out.on('error', reject);
          res.on('error', reject);
        })
        .on('error', reject);
    };
    go(url);
  });
}

/** sha256 of a file as lowercase hex. */
export function sha256(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

/** Extract a zip archive with the pure-JS extract-zip package. */
export async function extractZip(zipPath, destDir) {
  const { default: extract } = await import('extract-zip');
  fs.mkdirSync(destDir, { recursive: true });
  await extract(path.resolve(zipPath), { dir: path.resolve(destDir) });
}

/** Copy a file or directory tree, creating parents. */
export function copyTree(src, dest) {
  fs.cpSync(src, dest, { recursive: true, dereference: true });
}

/** Recursively delete a path if it exists. */
export function rmrf(p) {
  fs.rmSync(p, { recursive: true, force: true });
}

/** Recursively walk a directory, yielding absolute file paths. */
export function* walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) yield* walk(full);
    else if (entry.isFile()) yield full;
  }
}

export function sizeMB(dir) {
  let total = 0;
  for (const file of walk(dir)) total += fs.statSync(file).size;
  return total / 1048576;
}

export { fileURLToPath };
