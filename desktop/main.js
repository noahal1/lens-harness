// lens-harness desktop — Electron main process.
//
// The desktop app is a thin shell around the same local HTTP server the
// browser workflow uses (`python -m lens_harness serve`).  Electron's only
// jobs are:
//
//   1. start the bundled Python kernel (desktop/launcher.py) on a free
//      loopback port,
//   2. wait for the ready file it writes once the socket is bound,
//   3. open a window on http://127.0.0.1:<port>/,
//   4. stop the kernel when the window closes.
//
// Everything the user sees — Studio, Lens, compare, docs, the SSE trace
// stream — is served by the kernel, unchanged.  Keeping the page behind HTTP
// (not file://) is deliberate: the built Studio page loads its assets from
// absolute `/assets/...` URLs and its trace view opens an EventSource on
// `/events`, so a real origin is required.
//
// Layout at runtime:
//   packaged:  <install>/lens-harness.exe, resources/payload/..., resources/python/...
//   dev:       desktop/main.js, desktop/.cache/python-embed/..., repo root as payload
//
// Logging goes to <userData>/logs/kernel.log and main.log.  The kernel is
// started with its stdio pointed at the log file (not a pipe) on purpose:
// it keeps logging working when Electron is launched without a console, and
// it avoids Node's spawn-pipe path entirely.

'use strict';

const { app, BrowserWindow, Menu, dialog, shell, nativeImage } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');

const APP_NAME = 'lens-harness';
const READY_TIMEOUT_MS = 30000;
const READY_POLL_MS = 100;

// `--self-test` runs the whole kernel boot/health/shutdown path without
// creating a window, and writes a JSON report.  It exists so CI and sandboxed
// environments (where a GUI window cannot be created) can still verify that
// the bundled payload, Python interpreter and HTTP server work together.
const SELF_TEST = process.argv.includes('--self-test');
const SELF_TEST_OUT = (() => {
  const i = process.argv.indexOf('--self-test-out');
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : null;
})();

//: The kernel child process, or null before it is started / after it exits.
let kernel = null;
//: The one browser window.
let mainWindow = null;
//: Path of the ready file the launcher writes (also removed on shutdown).
let readyFile = null;
//: Resolved runtime paths, filled by resolvePaths().
let paths = null;

function resolvePaths() {
  const packaged = app.isPackaged;
  const desktopDir = __dirname;
  // In a packaged build, extraResource puts the payload next to the exe under
  // resources/; in dev, the repo root is the payload (lens_harness/ + webapp/dist).
  const payloadRoot = packaged
    ? path.join(process.resourcesPath, 'payload')
    : path.resolve(desktopDir, '..');
  const pythonExe = packaged
    ? path.join(process.resourcesPath, 'python', 'python.exe')
    : path.join(desktopDir, '.cache', 'python-embed', 'python.exe');
  const launcher = packaged
    ? path.join(payloadRoot, 'launcher.py')
    : path.join(desktopDir, 'launcher.py');
  const iconPath = packaged
    ? path.join(process.resourcesPath, 'icon.png')
    : path.join(desktopDir, 'build', 'icon.png');
  return { packaged, desktopDir, payloadRoot, pythonExe, launcher, iconPath };
}

function userDataDir() {
  // app.getPath('userData') is %APPDATA%/lens-harness on Windows.  Keeping
  // traces, checkpoints and plugin state under it means the app never writes
  // into the install directory (which may be read-only) or the user's home.
  return app.getPath('userData');
}

function logsDir() {
  return path.join(userDataDir(), 'logs');
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function logMain(message) {
  try {
    ensureDir(logsDir());
    fs.appendFileSync(
      path.join(logsDir(), 'main.log'),
      `${new Date().toISOString()} ${message}\n`,
    );
  } catch {
    /* logging must never take the app down */
  }
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf-8'));
  } catch {
    return null;
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** GET a local URL and resolve to {status, body}. */
function httpGet(url, timeoutMs = 3000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => resolve({ status: res.statusCode, body }));
    });
    req.setTimeout(timeoutMs, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}

/** Is something already listening on host:port? */
function portInUse(host, port) {
  return new Promise((resolve) => {
    const socket = net.connect({ host, port });
    socket.once('connect', () => { socket.destroy(); resolve(true); });
    socket.once('error', () => resolve(false));
  });
}

/**
 * Start the Python kernel and wait until it reports its bound port.
 *
 * The launcher writes `<readyFile>` atomically once the HTTP socket is bound.
 * We poll the file instead of parsing stdout so the kernel log stays a plain
 * log and the protocol is one JSON document.
 */
async function startKernel() {
  const dataDir = path.join(userDataDir(), 'data');
  ensureDir(dataDir);
  ensureDir(logsDir());
  readyFile = path.join(userDataDir(), 'server.json');
  try { fs.unlinkSync(readyFile); } catch { /* stale or absent */ }

  const logPath = path.join(logsDir(), 'kernel.log');
  const logFd = fs.openSync(logPath, 'a');
  const args = [
    paths.launcher,
    '--payload', paths.payloadRoot,
    '--data-dir', dataDir,
    '--ready-file', readyFile,
    '--host', '127.0.0.1',
    '--port', '0', // let the OS pick a free loopback port
  ];
  logMain(`starting kernel: ${paths.pythonExe} ${args.join(' ')}`);
  kernel = spawn(paths.pythonExe, args, {
    cwd: paths.payloadRoot,
    windowsHide: true,
    stdio: ['ignore', logFd, logFd],
  });
  kernel.on('error', (err) => logMain(`kernel spawn error: ${err.message}`));
  kernel.on('exit', (code, signal) => {
    logMain(`kernel exited code=${code} signal=${signal}`);
    kernel = null;
  });
  // The child owns its copy of the descriptor; close ours so the log can be
  // rotated/deleted after shutdown.
  fs.closeSync(logFd);

  const deadline = Date.now() + READY_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const rec = readJson(readyFile);
    if (rec && rec.ok === true && rec.url) return rec;
    if (rec && rec.ok === false) throw new Error(rec.error || 'kernel startup failed');
    if (!kernel) throw new Error('kernel exited before it became ready');
    await sleep(READY_POLL_MS);
  }
  throw new Error(
    `kernel did not become ready within ${READY_TIMEOUT_MS / 1000}s ` +
    `(see ${logPath})`,
  );
}

function stopKernel() {
  if (!kernel) return;
  const child = kernel;
  kernel = null;
  try {
    child.kill();
  } catch (err) {
    logMain(`kernel kill error: ${err.message}`);
  }
  logMain('kernel stopped');
}

function createWindow(serverUrl) {
  const win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1024,
    minHeight: 640,
    show: false,
    backgroundColor: '#0a0d14',
    title: APP_NAME,
    icon: paths.iconPath,
    autoHideMenuBar: false,
    webPreferences: {
      // The page is the kernel's own Studio UI; it needs no Node access.
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
    },
  });
  win.once('ready-to-show', () => win.show());
  win.on('closed', () => { mainWindow = null; });

  // Links that leave the local server open in the system browser; the app
  // window itself only ever shows local pages.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(serverUrl)) return { action: 'allow' };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(serverUrl)) {
      event.preventDefault();
      if (/^https?:/i.test(url)) shell.openExternal(url);
    }
  });
  win.webContents.on('did-fail-load', (_e, code, desc, url) => {
    logMain(`load failed (${code}) ${desc} ${url}`);
  });

  win.loadURL(serverUrl);
  mainWindow = win;
  return win;
}

function buildMenu(serverUrl) {
  const template = [
    {
      label: 'File',
      submenu: [
        {
          label: 'Open Data Folder',
          click: () => shell.openPath(path.join(userDataDir(), 'data')),
        },
        { type: 'separator' },
        { role: 'quit', label: 'Quit' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'reload' },
        { role: 'forceReload' },
        { role: 'toggleDevTools' },
        { type: 'separator' },
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: 'Go',
      submenu: [
        { label: 'Studio', click: () => mainWindow && mainWindow.loadURL(`${serverUrl}studio`) },
        { label: 'Lens (trace)', click: () => mainWindow && mainWindow.loadURL(`${serverUrl}lens`) },
        { label: 'Compare', click: () => mainWindow && mainWindow.loadURL(`${serverUrl}compare`) },
        { label: 'Docs', click: () => mainWindow && mainWindow.loadURL(`${serverUrl}docs`) },
        { label: 'Overview', click: () => mainWindow && mainWindow.loadURL(`${serverUrl}overview/`) },
      ],
    },
    {
      label: 'Help',
      submenu: [
        {
          label: 'About lens-harness',
          click: () => dialog.showMessageBox(mainWindow, {
            type: 'info',
            title: `About ${APP_NAME}`,
            message: `${APP_NAME} ${app.getVersion()}`,
            detail:
              `A local visual workbench for agent orchestration.\n\n` +
              `Kernel: ${serverUrl}\n` +
              `Data: ${path.join(userDataDir(), 'data')}\n` +
              `Logs: ${logsDir()}`,
          }),
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

/** Boot the kernel, verify its health endpoint, return the server URL. */
async function bootKernel() {
  const ready = await startKernel();
  const serverUrl = ready.url;
  const health = await httpGet(`${serverUrl}api/health`);
  const payload = JSON.parse(health.body || '{}');
  if (health.status !== 200 || payload.ok !== true) {
    throw new Error(`kernel health check failed: ${health.status} ${health.body}`);
  }
  logMain(`kernel ready at ${serverUrl} trace=${ready.trace}`);
  return { ready, serverUrl };
}

/** Headless verification path for CI / sandboxed machines. */
async function runSelfTest() {
  const report = { ok: false, steps: [], errors: [] };
  const step = (name, ok, detail) => {
    report.steps.push({ name, ok, detail });
    if (!ok) report.errors.push(`${name}: ${detail}`);
  };
  try {
    step('python exists', fs.existsSync(paths.pythonExe), paths.pythonExe);
    step('payload exists', fs.existsSync(path.join(paths.payloadRoot, 'lens_harness')), paths.payloadRoot);
    const { ready, serverUrl } = await bootKernel();
    step('kernel ready', true, `${serverUrl} trace=${ready.trace}`);

    const health = await httpGet(`${serverUrl}api/health`);
    step('GET /api/health', health.status === 200, health.body.trim());

    const studio = await httpGet(`${serverUrl}/`);
    step('GET /', studio.status === 200 && studio.body.includes('root'), `${studio.status} ${studio.body.length} bytes`);

    const traces = await httpGet(`${serverUrl}/api/studio_traces`);
    let runs = [];
    try { runs = JSON.parse(traces.body).runs || []; } catch { /* reported below */ }
    step('GET /api/studio_traces', traces.status === 200 && runs.length > 0, `${runs.length} runs`);

    const lens = await httpGet(`${serverUrl}/lens?studio=latest`);
    step('GET /lens?studio=latest', lens.status === 200 && lens.body.includes('EventSource'), `${lens.status} ${lens.body.length} bytes`);

    report.ok = report.errors.length === 0;
  } catch (err) {
    step('boot', false, err.stack || String(err));
    report.ok = false;
  } finally {
    stopKernel();
  }
  const text = JSON.stringify(report, null, 2);
  if (SELF_TEST_OUT) fs.writeFileSync(SELF_TEST_OUT, text);
  console.log(text);
  return report.ok ? 0 : 1;
}

// Only one copy of the app may run: the kernel holds a single Studio session
// and the ready file is per-user, so a second instance would race on both.
if (!SELF_TEST && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    paths = resolvePaths();
    if (SELF_TEST) {
      const ok = await runSelfTest();
      app.exit(ok ? 0 : 1);
      return;
    }
    try {
      const { serverUrl } = await bootKernel();
      buildMenu(serverUrl);
      createWindow(serverUrl);
    } catch (err) {
      logMain(`startup failed: ${err.stack || err}`);
      dialog.showErrorBox(
        `${APP_NAME} failed to start`,
        `${err.message}\n\nLogs: ${logsDir()}`,
      );
      stopKernel();
      app.exit(1);
    }
  });

  app.on('window-all-closed', () => {
    app.quit();
  });

  app.on('before-quit', () => {
    stopKernel();
  });

  // If Electron itself is killed on Windows, `before-quit` does not fire;
  // the kernel would keep the port open as an orphan.  The launcher watches
  // for this only indirectly, so also hook the process-exit path.
  process.on('exit', () => stopKernel());
}

// Keep the icon referenced so a missing icon is a visible warning in the log
// rather than a silent default.
app.whenReady().then(() => {
  try {
    if (paths && !fs.existsSync(paths.iconPath)) logMain(`icon missing: ${paths.iconPath}`);
  } catch { /* ignore */ }
});
