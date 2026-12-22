/* Monaco bootstrap — vendored (no CDN). Loads AMD loader, exposes lensMonaco({
 *   container, value, language, onChange, height
 * }) -> editor with a lens-dark theme. Falls back to a plain textarea when the
 * vendor bundle is missing or the loader fails (offline resilience). */
(function () {
  var THEME = {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "7f899b", fontStyle: "italic" },
      { token: "string", foreground: "34d399" },
      { token: "keyword", foreground: "5ab9fc", fontStyle: "bold" },
      { token: "number", foreground: "fbbf24" },
      { token: "identifier", foreground: "e9edf3" },
    ],
    colors: {
      "editor.background": "#0a0d14",
      "editor.foreground": "#e9edf3",
      "editorLineNumber.foreground": "#525d70",
      "editorLineNumber.activeForeground": "#93d1ff",
      "editor.selectionBackground": "#5ab9fc33",
      "editor.lineHighlightBackground": "#ffffff07",
      "editorGutter.background": "#0a0d14",
      "scrollbarSlider.background": "#ffffff18",
    },
  };

  var PENDING = [];
  var READY = false;

  function flush() {
    READY = true;
    var jobs = PENDING.splice(0);
    jobs.forEach(function (job) { job(); });
  }

  function whenReady(fn) {
    if (READY) fn();
    else PENDING.push(fn);
  }

  var _queued = [];
  var _timer = null;
  function queue(job) {
    _queued.push(job);
    if (_timer) clearTimeout(_timer);
    _timer = setTimeout(function () {
      _timer = null;
      var batch = _queued.splice(0);
      batch.forEach(function (j) { j(); });
    }, 0);
  }

  function loaderSrc() {
    try { return new URL("vendor/monaco/min/vs/loader.js", document.baseURI).href; }
    catch (e) { return "vendor/monaco/min/vs/loader.js"; }
  }

  function bootstrap() {
    var s = document.createElement("script");
    s.src = loaderSrc();
    s.onload = function () {
      try {
        require.config({
          paths: { vs: (function () {
            try { return new URL("vendor/monaco/min/vs", document.baseURI).href; }
            catch (e) { return "vendor/monaco/min/vs"; }
          })() },
        });
        /* cross-origin-safe worker for offline vendored bundle */
        var base = null;
        try { base = new URL("vendor/monaco/min/vs", document.baseURI).href; } catch (e) {}
        window.MonacoEnvironment = {
          getWorkerUrl: function () {
            var blob = new Blob(
              ["self.MonacoEnvironment={baseUrl:'" + base + "'};importScripts('" + base + "/base/worker/workerMain.js');"],
              { type: "text/javascript" });
            return URL.createObjectURL(blob);
          },
        };
        require(["vs/editor/editor.main"], function () {
          monaco.editor.defineTheme("lens-dark", THEME);
          flush();
        }, function () { fallbackAll(); });
      } catch (e) { fallbackAll(); }
    };
    s.onerror = function () { fallbackAll(); };
    document.head.appendChild(s);
  }

  function fallbackAll() {
    PENDING.splice(0).forEach(fallbackOne);
    READY = true; /* later jobs go straight to fallback */
    PENDING.length = 0;
    var orig = whenReady;
    window._lensMonacoBroken = true;
  }

  function fallbackOne(job) {
    var ta = document.createElement("textarea");
    ta.className = "rt-input";
    ta.spellcheck = false;
    ta.value = job.value || "";
    ta.style.cssText = "width:100%;min-height:120px;font-family:var(--mono);font-size:12.5px;line-height:1.58;" +
      "background:#0a0d14;color:#e9edf3;border:1px solid var(--line-2);border-radius:5px;padding:8px;";
    ta.addEventListener("input", function () { job.onChange && job.onChange(ta.value); });
    job.container.appendChild(ta);
    job._fallback = ta;
  }

  if (!window._lensMonacoBroken) bootstrap();

  /* Public: mount one editor into container */
  window.lensMonaco = function (opts) {
    var api = {
      getValue: function () { return opts.value || ""; },
      dispose: function () {},
    };
    function mount() {
      if (window._lensMonacoBroken || !window.monaco) { fallbackOne(opts); return; }
      var ed = monaco.editor.create(opts.container, {
        value: opts.value || "",
        language: opts.language || "python",
        theme: "lens-dark",
        automaticLayout: true,
        minimap: { enabled: false },
        fontFamily: '"JetBrains Mono", "Cascadia Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, "Microsoft YaHei UI", monospace',
        fontSize: 12.5,
        lineHeight: 19,
        fontLigatures: false,
        scrollBeyondLastLine: false,
        renderLineHighlight: "line",
        padding: { top: 8, bottom: 8 },
        lineNumbersMinChars: 3,
        tabSize: 4,
        scrollbar: { verticalScrollbarSize: 9, horizontalScrollbarSize: 9 },
      });
      ed.onDidChangeModelContent(function () {
        var v = ed.getValue();
        api.value = v;
        opts.onChange && opts.onChange(v);
      });
      api.getValue = function () { return ed.getValue(); };
      api.dispose = function () { ed.dispose(); };
    }
    if (window._lensMonacoBroken) { fallbackOne(opts); }
    else queue(function () { whenReady(mount); });
    return api;
  };
})();
