/* NikShBridge site: motion, and the sketches each page lets you try.
   Loaded after site.js on every page; each part runs only where its elements exist.
   The sketches behave like the program but are drawn for the site, with made-up names
   and addresses. What a sketch prints as a command's output was recorded from the
   released program (runs.js and cli-help.js, written by scripts/site/record_runs.py);
   the user folder in it is replaced.                                               */
(function () {
  "use strict";

  var calm = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var el = function (tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, calm ? 0 : ms); }); }
  function copy(text, then) {
    try { navigator.clipboard.writeText(text).then(then || function () {}, function () {}); } catch (e) {}
  }
  var toastEl = null, toastTimer = null;
  function toast(text) {
    if (!toastEl) { toastEl = el("div", "toast"); toastEl.setAttribute("role", "status"); document.body.appendChild(toastEl); }
    toastEl.textContent = text;
    toastEl.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove("on"); }, 1800);
  }
  /* type text into a node, a character at a time; `alive` says whether this run still counts */
  function typeInto(node, text, alive, speed) {
    if (calm) { node.textContent = text; return Promise.resolve(); }
    node.classList.add("caret");
    var i = 0;
    return new Promise(function (ok) {
      (function step() {
        if (!alive()) { node.classList.remove("caret"); return ok(); }
        node.textContent = text.slice(0, i);
        if (i++ >= text.length) { node.classList.remove("caret"); return ok(); }
        setTimeout(step, speed || 22);
      })();
    });
  }
  function onSeen(node, fn, part) {
    if (!node) return;
    if (!("IntersectionObserver" in window)) return fn();
    new IntersectionObserver(function (en, ob) {
      if (en[0].isIntersecting) { ob.disconnect(); fn(); }
    }, { threshold: part || 0.4 }).observe(node);
  }
  function clock() { var d = new Date(); return two(d.getHours()) + ":" + two(d.getMinutes()) + ":" + two(d.getSeconds()); }

  /* what was recorded from the program: a few runs that need no device, and every command's --help */
  var RUNS = window.nikbRuns || {}, REAL = RUNS.real || {}, HELP = window.nikbHelp || {};
  function recorded(key) { var r = REAL[key]; return r ? [r.out, r.err].filter(Boolean).join("\n") : ""; }
  var VERSION = RUNS.version || ($('[data-rel="ver"]') || {}).textContent || "";
  /* a page names the version its recordings are from */
  if (RUNS.version) $$('[data-rec="ver"]').forEach(function (e) { e.textContent = RUNS.version; });

  /* the three front-ends have an icon each: a window, a prompt, a pair of braces;
     and so have the four kinds of session: a prompt, a phone, a server, a plug */
  var ICON = {
    gui: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M10 12.5l5.5 2-2.4 1-1 2.4z"/>',
    cli: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 10l3 2.5L7 15"/><path d="M12.5 15H17"/>',
    py: '<path d="M8 4c-2 0-3 1-3 3v2c0 1.5-1 2.5-2 3 1 .5 2 1.5 2 3v2c0 2 1 3 3 3"/><path d="M16 4c2 0 3 1 3 3v2c0 1.5 1 2.5 2 3-1 .5-2 1.5-2 3v2c0 2-1 3-3 3"/>',
    console: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 10l3 2.5L7 15"/><path d="M12.5 15H17"/>',
    adb: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18h2"/>',
    ssh: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
    serial: '<path d="M9 2v5M15 2v5"/><path d="M6 7h12v4a6 6 0 0 1-12 0z"/><path d="M12 17v5"/>'
  };
  var IS_KIND = { console: 1, adb: 1, ssh: 1, serial: 1 };
  function icon(kind) {
    var s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
    s.setAttribute("class", IS_KIND[kind] ? "ic ic-kind k-" + kind : "ic ic-" + kind);
    s.innerHTML = ICON[kind];
    return s;
  }
  /* <i data-ic="adb"></i> in a page becomes that icon */
  $$("i[data-ic]").forEach(function (i) { i.parentNode.replaceChild(icon(i.getAttribute("data-ic")), i); });

  /* GUI, CLI and Python: a card each, with its icon. The GUI steps are numbered, and the
     names of buttons and menus look like buttons. CLI and Python sit side by side when
     their lines are short enough. */
  $$(".mode").forEach(function (m) {
    var t = $(".tag", m); if (!t) return;
    var kind = t.classList.contains("gui") ? "gui" : t.classList.contains("cli") ? "cli" : t.classList.contains("py") ? "py" : "";
    m.setAttribute("data-kind", kind);
    if (!kind) return;
    m.classList.add("card");
    t.insertBefore(icon(kind), t.firstChild);
    var pre = $("pre", m);
    if (pre && Math.max.apply(null, pre.textContent.split("\n").map(function (l) { return l.length; })) > 56) m.classList.add("long");
    /* a path written as "A › B › C" becomes three button names */
    var step = kind === "gui" && $(".step", m);
    if (step && !$("b", step) && step.textContent.indexOf("›") >= 0) {
      var parts = step.textContent.split("›"); step.textContent = "";
      parts.forEach(function (p, i) {
        if (i) step.appendChild(el("s", "", "›"));
        step.appendChild(el("b", "", p.trim()));
      });
    }
  });
  $$(".mode.card").forEach(function (m) {
    if (m.parentNode.classList.contains("ways3")) return;
    var box = el("div", "ways3"), n = m, codes = 0, long = false;
    m.parentNode.insertBefore(box, m);
    while (n && n.classList && n.classList.contains("mode")) {
      var next = n.nextElementSibling;
      if (n.getAttribute("data-kind") !== "gui") { codes++; if (n.classList.contains("long")) long = true; }
      box.appendChild(n); n = next;
    }
    if (long || codes !== 2) box.classList.add("stack");
  });
  [["gui", ".dot-gui"], ["cli", ".dot-cli"], ["py", ".dot-py"]].forEach(function (p) {
    $$(p[1]).forEach(function (d) { d.parentNode.replaceChild(icon(p[0]), d); });
  });

  /* ══ on every page ═════════════════════════════════════════════════ */

  /* sections come in as you reach them; what is on screen at the start is left alone */
  var reveal = function () {};
  if (!calm && "IntersectionObserver" in window) {
    var spy = new IntersectionObserver(function (seen) {
      seen.forEach(function (s) { if (s.isIntersecting) { s.target.classList.add("rv-in"); spy.unobserve(s.target); } });
    }, { rootMargin: "0px 0px -8% 0px" });
    reveal = function (nodes) {
      nodes.forEach(function (n) {
        if (n.classList.contains("rv") || n.getBoundingClientRect().top < innerHeight * 0.92) return;
        n.classList.add("rv"); spy.observe(n);
      });
    };
    reveal($$(".feature, .pair, .ways-grid, .install-grid > div, .release-grid > *, .band.closing"));
  }

  /* how far down a long page you are, and a way back up */
  if (document.documentElement.scrollHeight > innerHeight * 2.2) {
    var bar = el("div", "progress"); document.body.appendChild(bar);
    var up = el("button", "totop", "Top"); up.type = "button"; up.setAttribute("aria-label", "Back to the top");
    up.addEventListener("click", function () { scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" }); });
    document.body.appendChild(up);
    var tick = false;
    addEventListener("scroll", function () {
      if (tick) return; tick = true;
      requestAnimationFrame(function () {
        tick = false;
        var max = document.documentElement.scrollHeight - innerHeight;
        bar.style.width = (max > 0 ? scrollY / max * 100 : 0) + "%";
        up.classList.toggle("on", scrollY > innerHeight);
      });
    }, { passive: true });
  }

  /* every block of commands gets a Copy button */
  $$(".code").forEach(function (box) {
    if ($(".copy", box) || !$("pre", box)) return;
    var b = el("button", "copy", "Copy"); b.type = "button";
    b.addEventListener("click", function () {
      copy($("pre", box).textContent, function () {
        b.textContent = "Copied"; b.classList.add("ok");
        setTimeout(function () { b.textContent = "Copy"; b.classList.remove("ok"); }, 1400);
      });
    });
    /* in a GUI / CLI / Python card the button sits in the card's header */
    var card = box.closest(".mode.card"), head = card && $(".tag", card);
    if (head) head.appendChild(b); else box.insertBefore(b, box.firstChild);
  });

  /* the top bar's height, for what sticks under it */
  var nav = $(".nav");
  function navHeight() { if (nav) document.documentElement.style.setProperty("--navh", nav.offsetHeight + "px"); }
  navHeight(); addEventListener("resize", navHeight);

  /* a row of choices that sets one word on a box: <div class="seg" data-sets="#box" data-as="data-where"> */
  $$(".seg[data-sets]").forEach(function (seg) {
    var box = $(seg.getAttribute("data-sets")), as = seg.getAttribute("data-as");
    if (!box) return;
    $$("button", seg).forEach(function (b) {
      b.addEventListener("click", function () {
        box.setAttribute(as, b.value);
        $$("button", seg).forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
      });
    });
  });

  /* ══ the window: sessions of four kinds as tabs ════════════════════ */

  /* the names and lines of the kinds are the program's own; the sessions are made up */
  var KINDS = {
    console: { name: "Console", line: "PowerShell or cmd on this PC", tab: "PowerShell", where: "this PC", pages: [],
      chips: [["PowerShell", "blue", 1], ["this PC", "grey"], ["C:\\Users\\you", "teal"]] },
    adb: { name: "ADB", line: "Phone or head unit", tab: "Head unit", where: "R5CT30ABCDE",
      pages: ["Terminal", "Logcat", "Files", "Remote", "Apps", "Displays"],
      chips: [["ADB session", "green", 1], ["Head unit", "purple", 1], ["R5CT30ABCDE", "grey"]] },
    ssh: { name: "SSH", line: "Linux, QNX or a server", tab: "QNX board", where: "root@10.0.0.5",
      pages: ["Terminal", "Files", "Logs"],
      chips: [["SSH session", "green", 1], ["QNX board", "purple", 1], ["root@10.0.0.5:22", "grey"]] },
    serial: { name: "Serial", line: "A COM port, here or over SSH", tab: "Boot console", where: "COM5", pages: [],
      chips: [["Serial session", "amber", 1], ["Boot console", "purple", 1], ["COM5 · 115200", "grey"]] }
  };
  var ORDER = ["console", "adb", "ssh", "serial"];
  var PAGE_SAYS = {
    "adb/Logcat": "Logs (logcat).", "adb/Files": "The device's files.",
    "adb/Remote": "The device's screen with scrcpy, keys and controls.", "adb/Apps": "The device's apps.",
    "adb/Displays": "The displays of a head unit. A phone has the page Phone in this place.",
    "ssh/Files": "Files (SFTP).", "ssh/Logs": "Logs of the target."
  };
  /* the three lines a terminal opens with: the program's name and version, the session as chips, what it is */
  function intro(chips) {
    var box = el("div", "intro"), row = el("span");
    box.setAttribute("data-top", "• NikShBridge" + (VERSION ? " " + VERSION : "") + " •");
    chips.forEach(function (c) { row.appendChild(el("em", "c-" + c[1] + (c[2] ? " b" : ""), c[0])); });
    box.appendChild(row);
    return box;
  }
  function tile(key, pick) {
    var k = KINDS[key], b = el("button", "win-tile k-" + key); b.type = "button";
    b.appendChild(icon(key)); b.appendChild(document.createTextNode(k.name)); b.appendChild(el("small", "", k.line));
    b.addEventListener("click", function () { pick(key); });
    return b;
  }

  $$(".win[data-win]").forEach(function (win) {
    var open = [], active = null, before = null, split = false, page = {}, typed = false, run = 0;
    var menu = el("div", "win-menu"), side = el("div", "win-side"), main = el("div", "win-main"),
      tabs = el("div", "win-tabs"), body = el("div", "win-body"), status = el("div", "win-status");
    ["File", "View", "Device", "Session", "Tools", "Help"].forEach(function (m) { menu.appendChild(el("span", "", m)); });
    tabs.setAttribute("role", "tablist");
    side.appendChild(el("h4", "", "Sessions"));
    var head = el("p", "", "Pinned"); head.appendChild(el("span", "", "3")); side.appendChild(head);
    var pins = {};
    ["adb", "ssh", "serial"].forEach(function (key) {
      var b = el("button", "k-" + key); b.type = "button";
      b.appendChild(icon(key)); b.appendChild(document.createTextNode(KINDS[key].tab)); b.appendChild(el("small", "", KINDS[key].where));
      b.addEventListener("click", function () { show(key); });
      pins[key] = b; side.appendChild(b);
    });
    main.appendChild(tabs); main.appendChild(body);
    win.appendChild(menu); win.appendChild(side); win.appendChild(main); win.appendChild(status);

    function show(key) {
      if (key && open.indexOf(key) < 0) open.push(key);
      if (key !== active) before = active;
      active = key;
      draw();
    }
    function close(key) {
      open.splice(open.indexOf(key), 1);
      if (active === key) active = open.length ? open[open.length - 1] : null;
      if (before === key) before = null;
      draw();
    }
    function pane(key) {
      var k = KINDS[key], p = el("div", "win-pane k-" + key), now = page[key] || "Terminal";
      if (k.pages.length) {
        var bar = el("div", "win-pages"); bar.setAttribute("role", "tablist");
        k.pages.forEach(function (name) {
          var b = el("button", "", name); b.type = "button"; b.setAttribute("role", "tab");
          b.setAttribute("aria-selected", String(name === now));
          b.addEventListener("click", function () { page[key] = name; draw(); });
          bar.appendChild(b);
        });
        p.appendChild(bar);
      }
      var term = el("div", "win-term"); p.appendChild(term);
      if (now !== "Terminal") {
        term.appendChild(el("div", "win-note", PAGE_SAYS[key + "/" + now] + " The sketch does not draw this page."));
        return p;
      }
      term.appendChild(intro(k.chips));
      if (key !== "console") {
        term.appendChild(el("div", "win-note", "Nothing is connected in this sketch, so the terminal stays empty."));
        return p;
      }
      var said = recorded("version");
      term.appendChild(el("span", "t-p", "PS C:\\Users\\you> "));
      var cmd = el("span"); term.appendChild(cmd);
      function rest() {
        if (said) { term.appendChild(document.createTextNode("\n")); term.appendChild(el("span", "t-o", said + "\n")); }
        else term.appendChild(document.createTextNode("\n"));
        term.appendChild(el("span", "t-p", "PS C:\\Users\\you> ")); term.appendChild(el("span", "caret"));
      }
      if (typed) { cmd.textContent = "nikshbridge --version"; rest(); return p; }
      typed = true;
      var mine = run;
      typeInto(cmd, "nikshbridge --version", function () { return mine === run && cmd.isConnected; }, 26)
        .then(function () { if (cmd.isConnected) { cmd.textContent = "nikshbridge --version"; rest(); } });
      return p;
    }
    function draw() {
      run++;
      tabs.textContent = ""; body.textContent = "";
      open.forEach(function (key) {
        var t = el("button", "win-tab k-" + key); t.type = "button"; t.setAttribute("role", "tab");
        t.setAttribute("aria-selected", String(key === active));
        t.appendChild(icon(key)); t.appendChild(document.createTextNode(KINDS[key].tab));
        var x = el("i", "", "×"); x.setAttribute("role", "button"); x.setAttribute("aria-label", "Close " + KINDS[key].tab);
        x.addEventListener("click", function (e) { e.stopPropagation(); close(key); });
        t.appendChild(x);
        t.addEventListener("click", function () { show(key); });
        tabs.appendChild(t);
      });
      var add = el("button", "win-new", "+ New"); add.type = "button";
      add.addEventListener("click", function () { show(null); });
      tabs.appendChild(add);
      var both = el("button", "win-split", "Side by side"); both.type = "button";
      both.hidden = open.length < 2;
      both.setAttribute("aria-pressed", String(split));
      both.addEventListener("click", function () { split = !split; if (!active) active = open[open.length - 1]; draw(); });
      tabs.appendChild(both);

      if (!active) {
        var start = el("div", "win-start");
        start.appendChild(el("b", "", "NikShBridge")); start.appendChild(el("span", "", "What do you want to open?"));
        var grid = el("div", "win-tiles");
        ORDER.forEach(function (key) { grid.appendChild(tile(key, show)); });
        start.appendChild(grid); body.appendChild(start);
      } else {
        body.appendChild(pane(active));
        if (split && open.length > 1) {
          var other = before && before !== active && open.indexOf(before) >= 0 ? before
            : open.filter(function (k) { return k !== active; }).pop();
          body.appendChild(pane(other));
        }
      }
      Object.keys(pins).forEach(function (key) { pins[key].classList.toggle("on", key === active); });
      status.textContent = "";
      status.appendChild(el("span", "", "Ready"));
      status.appendChild(el("i", "", "ADB ready"));
      status.appendChild(el("i", "", open.length + (open.length === 1 ? " session open" : " sessions open")));
      status.appendChild(el("i", "", "Log"));
    }
    draw();

    /* the keys of the README's table, as buttons */
    if (win.hasAttribute("data-keys")) {
      var keys = el("div", "win-keys");
      [["Ctrl+T", "new session", function () { show(null); }],
        ["Ctrl+Tab", "next tab", function () {
          if (!open.length) return toast("No session is open yet.");
          show(open[(open.indexOf(active) + 1) % open.length]);
        }],
        ["Ctrl+B", "show or hide the list of sessions", function () { win.classList.toggle("noside"); }],
        ["F11", "work area only", function () { win.classList.toggle("work"); }]
      ].forEach(function (k) {
        var b = el("button"); b.type = "button";
        b.appendChild(el("kbd", "", k[0])); b.appendChild(document.createTextNode(k[1]));
        b.addEventListener("click", k[2]);
        keys.appendChild(b);
      });
      win.parentNode.insertBefore(keys, win.nextSibling);
    }
    /* it opens one session by itself, so the sketch is seen to work */
    onSeen(win, function () { setTimeout(function () { if (!open.length) show("console"); }, calm ? 0 : 1400); }, 0.5);
  });

  /* ══ a connection says its state ═══════════════════════════════════
     The lines are the program's: connection lost, reconnected and how long it was away,
     closed. The program tries for 30 s; the sketch gives up after 10. */
  if ($("#link-out")) (function () {
    var out = $("#link-out"), power = $("#link-power"), typeBtn = $("#link-type"), again = $("#link-again");
    var board = true, state = "up", lostAt = 0, timer = null, tries = 0;
    var WINDOW = calm ? 600 : 10000;
    function rule(text, cls) { out.appendChild(el("div", "t-rule" + (cls ? " " + cls : ""), text)); out.scrollTop = out.scrollHeight; }
    function prompt() {
      $$(".caret", out).forEach(function (c) { c.classList.remove("caret"); });
      out.appendChild(el("span", "t-p", "# ")); out.appendChild(el("span", "t-c caret"));
    }
    function away() { var s = Math.floor((Date.now() - lostAt) / 1000); return Math.floor(s / 60) + ":" + two(s % 60); }
    function sync() {
      power.textContent = board ? "Switch the board off" : "Switch the board on";
      again.disabled = state !== "closed";
    }
    function back() {
      clearTimeout(timer); state = "up";
      rule("reconnected " + clock() + " · was away " + away(), "ok");
      prompt(); sync();
    }
    function trying(mine) {
      /* the board answers within a second once it is on; after the time given, the session is closed */
      timer = setTimeout(function () {
        if (state !== "lost" || mine !== tries) return;
        state = "closed";
        rule("SSH closed " + clock() + " · Shift+R reconnects", "bad");
        sync();
      }, WINDOW);
      if (board) setTimeout(function () { if (state === "lost" && mine === tries) back(); }, calm ? 0 : 900);
    }
    function lose() {
      $$(".caret", out).forEach(function (c) { c.classList.remove("caret"); });
      out.appendChild(document.createTextNode("\n"));
      state = "lost"; lostAt = Date.now();
      rule("connection lost " + clock() + " · reconnecting for 30 s");
      trying(++tries); sync();
    }
    power.addEventListener("click", function () {
      board = !board;
      if (!board && state === "up") lose();
      else if (board && state === "lost") setTimeout(function () { if (state === "lost") back(); }, calm ? 0 : 900);
      sync();
    });
    typeBtn.addEventListener("click", function () {
      if (state !== "up") {
        out.appendChild(el("div", "t-dim", "  not sent - no connection now; type again once it is reconnected"));
        out.scrollTop = out.scrollHeight;
        return;
      }
      var c = $(".caret", out);
      if (c) { c.classList.remove("caret"); c.textContent = "cd /tmp"; }
      out.appendChild(document.createTextNode("\n"));
      prompt(); out.scrollTop = out.scrollHeight;
    });
    function reconnect() {
      if (state !== "closed") return;
      state = "lost";
      rule("reconnecting " + clock() + " · for 30 s");
      trying(++tries); sync();
    }
    again.addEventListener("click", reconnect);
    out.parentNode.addEventListener("keydown", function (e) {
      if (e.shiftKey && (e.key === "R" || e.key === "r")) { e.preventDefault(); reconnect(); }
    });
    out.appendChild(intro(KINDS.ssh.chips));
    prompt(); sync();
  })();

  /* ══ one list for every kind of session ════════════════════════════ */
  if ($("#slist")) (function () {
    var box = $("#slist"), find = $(".slist-find", box), rowsEl = $(".slist-rows", box);
    var FOLDERS = ["Bench A", "Bench B"];
    var all = [
      { k: "adb", n: "Head unit", w: "R5CT30ABCDE", pin: true, f: "" },
      { k: "ssh", n: "QNX board", w: "root@10.0.0.5", pin: true, f: "" },
      { k: "serial", n: "Boot console", w: "COM5", pin: false, f: "Bench A" },
      { k: "adb", n: "Phone", w: "192.168.1.50:5555", pin: false, f: "Bench A" },
      { k: "ssh", n: "Build server", w: "user@target", pin: false, f: "" },
      { k: "console", n: "PowerShell", w: "this PC", pin: false, f: "" }
    ];
    function row(s, inFolder) {
      var r = el("div", "slist-row k-" + s.k + (inFolder ? " in" : ""));
      r.appendChild(icon(s.k));
      var name = el("b", "", s.n); name.appendChild(el("small", "", s.w)); r.appendChild(name);
      var pin = el("button", "", s.pin ? "Unpin" : "Pin to the top"); pin.type = "button";
      pin.setAttribute("aria-pressed", String(s.pin));
      pin.addEventListener("click", function () { s.pin = !s.pin; draw(); });
      r.appendChild(pin);
      var move = el("select"); move.setAttribute("aria-label", "Move " + s.n + " to a folder");
      ["No folder"].concat(FOLDERS).forEach(function (f) {
        var o = el("option", "", f === "No folder" ? f : "Folder: " + f); o.value = f === "No folder" ? "" : f;
        o.selected = o.value === s.f; move.appendChild(o);
      });
      move.addEventListener("change", function () { s.f = move.value; draw(); });
      r.appendChild(move);
      return r;
    }
    function group(title, list) {
      var p = el("p", "", title); p.appendChild(el("span", "", String(list.length))); rowsEl.appendChild(p);
    }
    function draw() {
      var q = find.value.trim().toLowerCase();
      var shown = all.filter(function (s) { return !q || (s.n + " " + s.w).toLowerCase().indexOf(q) >= 0; });
      var pinned = shown.filter(function (s) { return s.pin; }), others = shown.filter(function (s) { return !s.pin; });
      rowsEl.textContent = "";
      if (!shown.length) { rowsEl.appendChild(el("div", "slist-none", "No session matches.")); return; }
      if (pinned.length) { group("Pinned", pinned); pinned.forEach(function (s) { rowsEl.appendChild(row(s, false)); }); }
      if (others.length) {
        group(pinned.length ? "Other saved" : "Saved", others);
        FOLDERS.forEach(function (f) {
          var inside = others.filter(function (s) { return s.f === f; });
          if (!inside.length) return;
          rowsEl.appendChild(el("p", "folder", f));
          inside.forEach(function (s) { rowsEl.appendChild(row(s, true)); });
        });
        others.filter(function (s) { return !s.f; }).forEach(function (s) { rowsEl.appendChild(row(s, false)); });
      }
    }
    find.addEventListener("input", draw);
    draw();
  })();

  /* sessions side by side */
  $$("#tiles [data-n]").forEach(function (b) {
    b.addEventListener("click", function () {
      var box = $("#tiles"); box.setAttribute("data-n", b.getAttribute("data-n"));
      $$("[data-n]", box).forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
      $$(".tile", box).forEach(function (t) { t.style.animation = "none"; void t.offsetWidth; t.style.animation = ""; });
    });
  });

  /* ══ install ═══════════════════════════════════════════════════════ */

  /* your system: picked from the browser, and yours to change */
  if ($("#ospick")) (function () {
    var p = ((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "").toLowerCase();
    var guess = /win/.test(p) ? "windows" : /mac|iphone|ipad/.test(p) ? "macos" : "linux";
    var note = $("#os-note");
    function set(os, mine) {
      document.documentElement.setAttribute("data-os-now", os);
      $$("[data-os-set]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-os-set") === os)); });
      $$("tr[data-os-row]").forEach(function (r) { r.classList.toggle("mine", r.getAttribute("data-os-row") === os); });
      if (note) note.textContent = mine ? "" : "picked from your browser";
    }
    $$("[data-os-set]").forEach(function (b) { b.addEventListener("click", function () { set(b.getAttribute("data-os-set"), true); }); });
    set(guess, false);
  })();

  /* download, unzip, start: the line fills as you reach it */
  $$(".stepline").forEach(function (s) { onSeen(s, function () { s.classList.add("run"); }, 0.6); });

  /* the first start: which parts to show. The words are the program's own. */
  if ($("#firststart")) (function () {
    var body = $("#firststart .fs-body"), back = $("#fs-again");
    var CHOICES = [
      ["console", "Everything", "Console, ADB, SSH and Serial", ["console", "adb", "ssh", "serial"]],
      ["adb", "Console + ADB", "Phones and head units: terminal, screen, files, apps", ["console", "adb"]],
      ["ssh", "Console + SSH and Serial", "Linux, QNX, servers and COM ports", ["console", "ssh", "serial"]]
    ];
    function ask() {
      body.textContent = "";
      var card = el("div", "fs-card");
      card.appendChild(el("b", "", "Welcome to NikShBridge"));
      card.appendChild(el("span", "", "Choose the parts you need. Settings › Parts changes it at any time."));
      CHOICES.forEach(function (c) {
        var b = el("button", "win-tile k-" + c[0]); b.type = "button";
        b.appendChild(icon(c[0])); b.appendChild(document.createTextNode(c[1])); b.appendChild(el("small", "", c[2]));
        b.addEventListener("click", function () { start(c[3]); });
        card.appendChild(b);
      });
      var take = el("div", "fs-take");
      take.appendChild(el("b", "", "Coming from ADB Central and Shell Central?"));
      [["Take over my saved sessions, quick commands and settings", true], ["and the passwords saved with them", false]].forEach(function (t) {
        var l = el("label"), c = el("input"); c.type = "checkbox"; c.checked = t[1];
        l.appendChild(c); l.appendChild(document.createTextNode(t[0])); take.appendChild(l);
      });
      take.appendChild(document.createTextNode("ADB Central and Shell Central stay as they are."));
      card.appendChild(take);
      body.appendChild(card);
      back.hidden = true;
    }
    function start(kinds) {
      body.textContent = "";
      var card = el("div", "fs-card");
      card.appendChild(el("b", "", "NikShBridge"));
      card.appendChild(el("span", "", "What do you want to open?"));
      var grid = el("div", "win-tiles");
      kinds.forEach(function (key) { grid.appendChild(tile(key, function () { toast("The sketch of the window is on the Features page."); })); });
      card.appendChild(grid);
      body.appendChild(card);
      back.hidden = false;
    }
    back.addEventListener("click", ask);
    ask();
  })();

  /* a first session, replayed from a real one */
  if ($("#replay-out")) (function () {
    var SESSION = [];
    function add(cmd, key) {
      SESSION.push(["c", cmd]);
      var text = key === "pip" ? RUNS.pip : recorded(key);
      if (text) SESSION.push(["o", text]);
    }
    add('pip install "nikshbridge[all]"', "pip");
    add("nikshbridge --version", "version");
    add("nikshbridge --help", "help");
    add("nikshbridge adb doctor", "adb doctor");
    add("nikshbridge ssh check-update", "ssh check-update");
    SESSION.push(["c", "nikshbridge"]);
    var out = $("#replay-out"), again = $("#replay-again"), run = 0;
    function play() {
      var mine = ++run, n = 0;
      out.textContent = "";
      (function next() {
        if (mine !== run || n >= SESSION.length) return;
        var kind = SESSION[n][0], text = SESSION[n][1]; n++;
        if (kind === "o") { out.appendChild(el("span", "t-o", text.replace(/\n+$/, "") + "\n")); return setTimeout(next, calm ? 0 : 500); }
        out.appendChild(el("span", "t-p", "PS> "));
        var s = el("span", "t-c"); out.appendChild(s);
        typeInto(s, text, function () { return mine === run; }, 28).then(function () {
          out.appendChild(document.createTextNode("\n")); setTimeout(next, calm ? 0 : 350);
        });
      })();
    }
    again.addEventListener("click", play);
    onSeen(out, play, 0.4);
  })();

  /* ══ guide ═════════════════════════════════════════════════════════ */

  /* what do you want to open? the start page's question, and the same thing as a command and in Python */
  if ($("#open") && $(".guide-toc") && !$("#rel-all") && !$("#ospick")) (function () {
    var WAYS = {
      console: { gui: ["New session", "Console"], cli: "", py: "" },
      adb: { gui: ["New session", "ADB", "Whichever device is plugged in"],
        cli: "nikshbridge adb -s SERIAL shell getprop ro.product.model",
        py: 'with ADBHandler(ADBConfig(serial="SERIAL")) as device:\n    print(device.shell("getprop ro.product.model").stdout)' },
      ssh: { gui: ["New session", "SSH"],
        cli: "nikshbridge ssh run --host 10.0.0.5 --user root --password uname -a",
        py: 'with SSHHandler(SSHConfig(host="10.0.0.5", username="root", password="…")) as board:\n    print(board.run("uname -a").stdout)' },
      serial: { gui: ["New session", "Serial"],
        cli: "nikshbridge ssh serial-monitor --port COM5 --baud 115200",
        py: 'with SerialHandler("COM5", baudrate=115200) as port:\n    port.stream(on_line=print)' }
    };
    var NONE = "A Console is this PC's own shell, in the window. There is no command for it.";
    var box = el("div", "con picker try"), barEl = el("div", "con-bar");
    barEl.appendChild(el("label", "", "What do you want to open?"));
    var rows = el("div", "pad-out picker-out"), run = 0, outs = {}, lines = {};
    [["gui", "GUI"], ["cli", "CLI"], ["py", "Python"]].forEach(function (r) {
      var row = el("div"), label = el("span");
      label.appendChild(icon(r[0])); label.appendChild(document.createTextNode(r[1]));
      outs[r[0]] = el("code"); lines[r[0]] = row; row.appendChild(label); row.appendChild(outs[r[0]]); rows.appendChild(row);
    });
    function pick(key, animate) {
      var w = WAYS[key], mine = ++run;
      $$("button", barEl).forEach(function (b) { b.setAttribute("aria-pressed", String(b._key === key)); });
      outs.gui.textContent = w.gui.join(" › ");
      lines.py.hidden = !w.py;
      if (!w.cli) { outs.cli.textContent = NONE; outs.py.textContent = ""; return; }
      if (!animate) { outs.cli.textContent = w.cli; outs.py.textContent = w.py; return; }
      outs.py.textContent = "";
      typeInto(outs.cli, w.cli, function () { return mine === run; }, 12)
        .then(function () { return typeInto(outs.py, w.py, function () { return mine === run; }, 12); });
    }
    ORDER.forEach(function (k) {
      var b = el("button", "k-" + k); b.type = "button"; b._key = k;
      b.appendChild(icon(k)); b.appendChild(document.createTextNode(" " + KINDS[k].name));
      b.addEventListener("click", function () { pick(k, true); });
      barEl.appendChild(b);
    });
    box.appendChild(barEl); box.appendChild(rows);
    var desc = $("#open .desc");
    desc.parentNode.insertBefore(box, desc.nextSibling);
    var note = el("p", "try-note", "Pick one, as on the start page. The command and the Python lines are the README's.");
    box.parentNode.insertBefore(note, box.nextSibling);
    pick("adb", false);
  })();

  /* show one front-end only: on the guide and the features page */
  if ($(".mode .tag.cli") && $(".mode .tag.py") && $(".guide-hero") && !$("#ospick")) (function () {
    $$(".mode").forEach(function (m) {
      var t = $(".tag", m);
      m.setAttribute("data-kind", !t ? "" : t.classList.contains("gui") ? "gui" : t.classList.contains("cli") ? "cli" : t.classList.contains("py") ? "py" : "");
    });
    var strip = el("div", "filterbar"), wrap = el("div", "wrap"), seg = el("div", "seg");
    wrap.appendChild(el("span", "", "Show"));
    var saved = "all";
    try { saved = localStorage.getItem("nikb-show") || "all"; } catch (e) {}
    function set(v) {
      if (v === "all") document.body.removeAttribute("data-show"); else document.body.setAttribute("data-show", v);
      $$("button", seg).forEach(function (b) { b.setAttribute("aria-pressed", String(b._v === v)); });
      try { localStorage.setItem("nikb-show", v); } catch (e) {}
    }
    [["all", "All three"], ["gui", "GUI"], ["cli", "CLI"], ["py", "Python"]].forEach(function (o) {
      var b = el("button"); b.type = "button"; b._v = o[0];
      if (ICON[o[0]]) b.appendChild(icon(o[0]));
      b.appendChild(document.createTextNode(o[1]));
      b.addEventListener("click", function () { set(o[0]); });
      seg.appendChild(b);
    });
    wrap.appendChild(seg); strip.appendChild(wrap);
    var hero = $(".guide-hero");
    hero.parentNode.insertBefore(strip, hero.nextSibling);
    document.body.classList.add("has-filter");
    set(saved);
  })();

  /* ══ CLI: a search, and a terminal that plays what you click ═══════ */
  if ($("#cli-search")) (function () {
    var input = $("#cli-search"), rows = $$("tr[data-cmd]"), groups = $$(".cli-group"), count = $("#cli-count"), none = $("#no-match");

    /* the two families of commands */
    var fam = "all";
    $$(".fam").forEach(function (b) {
      b.addEventListener("click", function () {
        fam = b.value;
        if (fam === "all") document.body.removeAttribute("data-fam"); else document.body.setAttribute("data-fam", fam);
        $$(".fam").forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
        filter();
      });
    });

    /* what the search found is marked in the rows */
    function unmark(row) {
      $$("mark.hit", row).forEach(function (m) { m.parentNode.replaceChild(document.createTextNode(m.textContent), m); });
      row.normalize();
    }
    function mark(row, q) {
      var walk = document.createTreeWalker(row, NodeFilter.SHOW_TEXT, null), nodes = [], n;
      while ((n = walk.nextNode())) if (n.parentNode.tagName !== "BUTTON") nodes.push(n);
      nodes.forEach(function (t) {
        var at = t.nodeValue.toLowerCase().indexOf(q);
        if (at < 0) return;
        var hit = t.splitText(at); hit.splitText(q.length);
        var m = el("mark", "hit", hit.nodeValue); hit.parentNode.replaceChild(m, hit);
      });
    }
    /* what a row says, without the link that every row has */
    rows.forEach(function (row) {
      var says = "";
      $$("td", row).forEach(function (td) { says += " " + td.textContent; });
      row._says = says.replace(/Reference\s*$/, "").toLowerCase();
    });
    function filter() {
      var q = input.value.trim().toLowerCase(), shown = 0, inFam = 0;
      rows.forEach(function (row) {
        unmark(row);
        var mine = fam === "all" || row.getAttribute("data-cmd").indexOf(fam + " ") === 0;
        var hit = mine && (!q || row._says.indexOf(q) >= 0);
        row.hidden = !hit;
        if (mine) inFam++;
        if (hit) { shown++; if (q.length > 1) mark(row, q); }
      });
      groups.forEach(function (g) { g.hidden = !!q && !$("tr[data-cmd]:not([hidden])", g); });
      count.textContent = q ? shown + " of " + inFam + " commands" : inFam + " commands";
      if (none) none.style.display = q && !shown ? "block" : "none";
    }
    input.addEventListener("input", filter);
    addEventListener("keydown", function (e) {
      if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); input.focus(); input.select(); }
    });

    /* the drawer at the bottom of the window */
    var dock = el("div", "dock"), head = el("div", "dock-head"), title = el("b", "", "Terminal"),
      hint = el("span", "", "recorded from NikShBridge" + (RUNS.version ? " " + RUNS.version : "") + " on Windows, with no device connected"),
      shut = el("button", "", "Hide"), body = el("pre", "dock-out");
    shut.type = "button";
    head.appendChild(title); head.appendChild(hint); head.appendChild(shut);
    dock.appendChild(head); dock.appendChild(body); document.body.appendChild(dock);
    var run = 0;
    function open(yes) { dock.classList.toggle("on", yes); shut.textContent = yes ? "Hide" : "Show"; }
    shut.addEventListener("click", function () { open(!dock.classList.contains("on")); });
    function exec(cmd, said, code) {
      var mine = ++run;
      open(true);
      body.appendChild(el("span", "t-p", "PS> "));
      var s = el("span", "t-c"); body.appendChild(s);
      body.scrollTop = body.scrollHeight;
      typeInto(s, cmd, function () { return mine === run; }, 14).then(function () {
        s.textContent = cmd;
        body.appendChild(document.createTextNode("\n"));
        return wait(240);
      }).then(function () {
        var from = body.scrollHeight;
        body.appendChild(el("span", "t-o", said.replace(/\n+$/, "") + "\n"));
        if (code) body.appendChild(el("span", "t-o", "(exit code " + code + ")\n"));
        /* a long answer is shown from its first line */
        body.scrollTop = Math.max(0, from - 40);
      });
    }
    function real(key) { var r = REAL[key]; exec(r.cmd, [r.out, r.err].filter(Boolean).join("\n"), r.code); }
    var withHelp = 0, withRun = 0;
    rows.forEach(function (row) {
      var cmd = row.getAttribute("data-cmd"), cell = row.cells[0], name = $("code", cell);
      if (name) {
        name.title = "Click to copy";
        name.addEventListener("click", function () {
          copy("nikshbridge " + cmd, function () { toast("Copied: nikshbridge " + cmd); });
        });
      }
      if (REAL[cmd]) {
        withRun++;
        var b = el("button", "runbtn", "Run"); b.type = "button";
        b.setAttribute("aria-label", "Play a recorded run of " + cmd + " in the terminal below");
        b.addEventListener("click", function () { real(cmd); });
        cell.appendChild(b);
      }
      if (HELP[cmd]) {
        withHelp++;
        var h = el("button", "runbtn help", "Help"); h.type = "button";
        h.setAttribute("aria-label", "Show the recorded --help of " + cmd + " in the terminal below");
        h.addEventListener("click", function () { exec("nikshbridge " + cmd + " --help", HELP[cmd], 0); });
        cell.appendChild(h);
      }
    });
    $$("[data-run]").forEach(function (b) {
      if (!REAL[b.getAttribute("data-run")]) { b.hidden = true; return; }
      b.addEventListener("click", function () { real(b.getAttribute("data-run")); });
    });
    var note = el("p", "cli-hint");
    note.appendChild(el("kbd", "", "/"));
    note.appendChild(document.createTextNode(" goes to the search. A click on a command's name copies it." +
      (withHelp ? " Help plays the command's own --help in the terminal at the bottom (" + withHelp + " commands)." : "") +
      (withRun ? " Run plays a recorded run, made with no device, host or port; " + withRun + " commands have one." : "")));
    count.parentNode.insertBefore(note, count.nextSibling);
    filter();
    /* it shows itself once, so the terminal is not a secret */
    if (REAL.version) setTimeout(function () { real("version"); }, calm ? 0 : 1200);
  })();

  /* ══ releases ══════════════════════════════════════════════════════ */
  function releasesReady(list) {
    var all = $("#rel-all");
    if (!all || !list || !list.length) return;
    function ver(r) { return r.tag_name.replace(/^v/, ""); }
    function idOf(r) { return "v" + ver(r).replace(/\./g, "-"); }
    function jump(r) {
      var d = document.getElementById(idOf(r)); if (!d) return;
      d.hidden = false; d.open = true; d.classList.remove("flash"); void d.offsetWidth; d.classList.add("flash");
      d.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
    }

    /* how many changes each release lists */
    list.forEach(function (r) {
      var d = document.getElementById(idOf(r)); if (!d || $(".counts", d)) return;
      var n = window.nikbChanges ? window.nikbChanges(r.body || "").length : 0;
      if (!n) return;
      var box = el("span", "counts");
      box.appendChild(el("i", "c-changed", n + (n === 1 ? " change" : " changes")));
      $("summary", d).appendChild(box);
    });
    reveal($$(".rel", all));

    /* all of them on one line of time */
    var line = $("#rel-time");
    if (line) {
      line.textContent = "";
      var times = list.map(function (r) { return new Date(r.published_at).getTime(); });
      var lo = Math.min.apply(null, times), hi = Math.max.apply(null, times), span = Math.max(1, hi - lo);
      var x = function (t) { return 3 + 94 * Math.min(1, Math.max(0, (t - lo) / span)); };
      line.appendChild(el("div", "axis"));
      var lastTick = -99, lastDot = -99, level = 0, width = line.clientWidth || 900;
      /* releases of a few days are told apart by the hour, others by the day */
      var hours = span < 3 * 864e5;
      var when = hours ? { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short" };
      list.slice().reverse().forEach(function (r, i) {
        var t = new Date(r.published_at).getTime(), left = x(t);
        /* releases closer together than a dot is wide stand above each other */
        level = (left - lastDot) / 100 * width < 30 ? level + 1 : 0;
        lastDot = left;
        if ((left - lastTick) / 100 * width > (hours ? 110 : 58)) {
          var tk = el("span", "tick", new Date(t).toLocaleString("en-GB", when));
          tk.style.left = left + "%"; line.appendChild(tk); lastTick = left;
        }
        var b = el("button", /\.0$/.test(ver(r)) ? "big" : ""); b.type = "button";
        if (r === list[0]) b.classList.add("newest");
        b.style.left = left + "%"; b.style.bottom = (20 + level * 24) + "px";
        b.style.animationDelay = (calm ? 0 : 0.5 + i * 0.07) + "s";
        b.setAttribute("aria-label", "Release " + ver(r));
        b.appendChild(el("span", "tip", ver(r)));
        b.addEventListener("click", function () { jump(r); });
        line.appendChild(b);
      });
    }

    /* a search through all the notes */
    var find = $("#rel-find input"), found = $("#rel-find span");
    if (find && !find._on) {
      find._on = true;
      find.addEventListener("input", function () {
        var q = find.value.trim().toLowerCase(), n = 0, items = $$(".rel", all);
        items.forEach(function (d) {
          var hit = !q || d.textContent.toLowerCase().indexOf(q) >= 0;
          d.hidden = !hit; d.classList.add("rv-in");
          if (hit) n++;
        });
        found.textContent = q ? n + " of " + items.length + " releases mention it" : "";
      });
    }

    /* the program's own way to a new version: a note in the status bar, and Help › Check for updates.
       The words are the program's. */
    var note = $("#upd-note");
    if (note && !note._on) {
      note._on = true;
      var newest = ver(list[0]), older = list[1] ? ver(list[1]) : newest, have = older, hiddenFor = "", busy = false;
      var msg = $("#upd-msg"), said = $("#upd-said"), chip = $("#upd-chip"), shown = $("#upd-ver"), fill = $("#upd-fill"),
        ask = $("#upd-ask"), words = $("#upd-text"), info = $("#upd-info"), now = $("#upd-now"), later = $("#upd-later");
      function start() {
        shown.textContent = have; msg.textContent = "Ready"; ask.hidden = true; note.hidden = true;
        chip.classList.toggle("fresh", have === newest);
        /* at the start the program asks in the background, and says nothing unless a newer version is out */
        wait(900).then(function () {
          if (have !== newest && hiddenFor !== newest) { said.textContent = "NikShBridge " + newest + " is out"; note.hidden = false; }
        });
      }
      function check() {
        if (busy) return;
        busy = true; ask.hidden = true; msg.textContent = "Checking for updates…";
        wait(800).then(function () {
          busy = false; msg.textContent = "Ready"; ask.hidden = false;
          if (have === newest) {
            words.textContent = "You're on the latest version of NikShBridge (" + have + ").";
            info.textContent = ""; now.hidden = true; later.textContent = "OK";
            return;
          }
          words.textContent = "A new version of NikShBridge is available.\n\n    Installed:  " + have + "\n    Latest:     " + newest;
          info.textContent = "Update now? NikShBridge will close, update, and reopen.";
          now.hidden = false; later.textContent = "Later";
        });
      }
      $("#upd-new").addEventListener("click", function () { jump(list[0]); });
      $("#upd-go").addEventListener("click", check);
      $("#upd-check").addEventListener("click", check);
      $("#upd-hide").addEventListener("click", function () { hiddenFor = newest; note.hidden = true; });
      later.addEventListener("click", function () { ask.hidden = true; });
      now.addEventListener("click", function () {
        busy = true; ask.hidden = true; note.hidden = true; fill.style.width = "0";
        msg.textContent = "NikShBridge closes, updates and reopens…";
        wait(60).then(function () { fill.style.width = "70%"; return wait(1100); })
          .then(function () { fill.style.width = "100%"; return wait(700); })
          .then(function () { busy = false; have = newest; fill.style.width = "0"; start(); });
      });
      $("#upd-reset").addEventListener("click", function () { if (busy) return; have = older; hiddenFor = ""; start(); });
      start();
    }
  }
  if (window.nikbReleases) releasesReady(window.nikbReleases);
  document.addEventListener("nikb:releases", function (e) { releasesReady(e.detail); });
})();
