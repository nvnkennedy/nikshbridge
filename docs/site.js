/* NikShBridge site. Plain script, no build step. Used by every page;
   each part runs only where its elements exist.
   Parts: theme, copy, the three-ways strip, picture zoom, the display sketch,
   and the releases read from GitHub.                                      */
(function () {
  "use strict";

  var REPO = "nvnkennedy/nikshbridge";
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
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }

  /* ── theme ────────────────────────────────────────────────────── */
  function theme() { return document.documentElement.getAttribute("data-theme"); }
  function showTheme() {
    $$("[data-theme-set]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-theme-set") === theme()));
    });
  }
  function setTheme(t) {
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem("nikb-theme", t); } catch (e) {}
    showTheme();
  }
  $$("[data-theme-set]").forEach(function (b) {
    b.addEventListener("click", function () { setTheme(b.getAttribute("data-theme-set")); });
  });
  /* the switch in the top bar is one icon: a moon on the White theme, a sun on the Black one */
  var toggle = $("#theme-toggle");
  if (toggle) toggle.addEventListener("click", function () {
    toggle.classList.remove("turn"); void toggle.offsetWidth; toggle.classList.add("turn");
    setTheme(theme() === "black" ? "white" : "black");
  });
  var showThemeWas = showTheme;
  showTheme = function () {
    showThemeWas();
    if (toggle) toggle.setAttribute("aria-label", theme() === "black" ? "Switch to the White theme" : "Switch to the Black theme");
  };
  showTheme();

  /* the top bar marks the page you are on */
  var here = (location.pathname.split("/").pop() || "index.html").toLowerCase();
  $$(".nav-links a").forEach(function (a) {
    if ((a.getAttribute("href") || "").toLowerCase() === here) a.setAttribute("aria-current", "page");
  });

  /* on a page with a list of sections at the side, the list marks the one in view */
  if ($(".doc-toc") && "IntersectionObserver" in window) (function () {
    var links = {};
    $$(".doc-toc a").forEach(function (a) { links[a.getAttribute("href").slice(1)] = a; });
    var spy = new IntersectionObserver(function (seen) {
      seen.forEach(function (s) {
        if (!s.isIntersecting) return;
        Object.keys(links).forEach(function (k) { links[k].classList.toggle("here", k === s.target.id); });
      });
    }, { rootMargin: "-90px 0px -65% 0px" });
    Object.keys(links).forEach(function (k) { var t = document.getElementById(k); if (t) spy.observe(t); });
  })();

  /* ── copy ─────────────────────────────────────────────────────── */
  $$("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var done = function () {
        var slot = $(".copied", b);
        if (slot) { slot.textContent = "copied"; setTimeout(function () { slot.textContent = ""; }, 1400); return; }
        var was = b.textContent; b.textContent = "Copied"; b.classList.add("ok");
        setTimeout(function () { b.textContent = was; b.classList.remove("ok"); }, 1400);
      };
      try { navigator.clipboard.writeText(b.getAttribute("data-copy")).then(done, function () {}); } catch (e) {}
    });
  });

  /* ── a picture opens in full size ─────────────────────────────── */
  var box = $("#lightbox");
  if (box) {
    $$(".zoom").forEach(function (b) {
      b.addEventListener("click", function () {
        var src = (theme() === "black" && b.getAttribute("data-full-black")) || b.getAttribute("data-full");
        var shown = (theme() === "black" && $(".only-black", b)) || $("img", b);
        $("img", box).src = src;
        $("img", box).alt = shown ? shown.alt : "";
        if (box.showModal) box.showModal(); else window.open(src, "_blank");
      });
    });
    box.addEventListener("click", function (e) { if (e.target === box) box.close(); });
  }

  /* ── three ways to use it ───────────────────────────────────────
     The commands are the README's own. In the Python lines "device" is an ADBHandler
     and "board" an SSHHandler, as the README opens them, and "port" a SerialHandler. */
  if ($("#ways")) (function () {
    var TASKS = [
      { name: "read a device's model", gui: ["New session", "ADB", "Terminal"],
        cli: "nikshbridge adb -s SERIAL shell \\\n  getprop ro.product.model",
        py: 'device.shell(\n    "getprop ro.product.model").stdout' },
      { name: "run a command on a board", gui: ["New session", "SSH", "Terminal"],
        cli: "nikshbridge ssh run --host 10.0.0.5 \\\n  --user root --password uname -a",
        py: 'board.run("uname -a").stdout' },
      { name: "take a screenshot of a device", gui: ["Device", "Screenshot"],
        cli: "nikshbridge adb -s SERIAL screenshot screen.png",
        py: 'device.screenshot("screen.png")' },
      { name: "fetch a log file from a board", gui: ["SSH session", "Files"],
        cli: "nikshbridge ssh pull --host 10.0.0.5 \\\n  --user root /var/log/messages .",
        py: 'board.pull("/var/log/messages", "messages.txt")' },
      { name: "watch a serial port", gui: ["New session", "Serial"],
        cli: "nikshbridge ssh serial-monitor \\\n  --port COM5 --baud 115200",
        py: "port.stream(on_line=print)" }
    ];
    var wName = $("#way-name"), wGui = $("#way-gui"), wCli = $("#way-cli"), wPy = $("#way-py");
    var run = 0, current = 0, touched = false, seen = false;

    function type(into, text, mine) {
      into.textContent = "";
      var out = el("span", "caret"); into.appendChild(out);
      var i = 0;
      return new Promise(function (ok) {
        (function step() {
          if (mine !== run) return ok();
          out.textContent = text.slice(0, i);
          if (i++ >= text.length) { out.classList.remove("caret"); return ok(); }
          setTimeout(step, text[i - 1] === "\n" ? 90 : 14);
        })();
      });
    }
    function show(i, animate) {
      var t = TASKS[i], mine = ++run;
      current = i;
      wName.textContent = t.name;
      wGui.textContent = "";
      t.gui.forEach(function (name, n) {
        if (n) wGui.appendChild(el("s", "", "›"));
        var b = el("b", animate ? "" : "in", name); wGui.appendChild(b);
        if (animate) setTimeout(function () { if (mine === run) b.classList.add("in"); }, 120 + n * 180);
      });
      if (!animate) { wCli.textContent = t.cli; wPy.textContent = t.py; return Promise.resolve(); }
      wCli.textContent = ""; wPy.textContent = "";
      return wait(250 + t.gui.length * 180)
        .then(function () { return type(wCli, t.cli, mine); })
        .then(function () { return wait(200); })
        .then(function () { return type(wPy, t.py, mine); });
    }
    $("#way-next").addEventListener("click", function () {
      touched = true;
      show((current + 1) % TASKS.length, !calm);
    });
    show(0, false);
    /* it walks through the examples by itself while it is on screen, until someone asks for the next */
    function walk() {
      if (touched || calm) return;
      if (!seen || document.hidden) { setTimeout(walk, 1500); return; }
      show((current + 1) % TASKS.length, true).then(function () { setTimeout(walk, 4200); });
    }
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (en) { seen = en[0].isIntersecting; }, { threshold: 0.6 }).observe($("#ways"));
      setTimeout(walk, 4500);
    }
  })();

  /* ── the display sketch ───────────────────────────────────────── */
  if ($("#displays")) (function () {
    var recTimer = null, recStart = 0;
    function stopRec(d) {
      d.classList.remove("recording"); clearInterval(recTimer); recTimer = null;
      var r = $(".rec", d); if (r) r.textContent = "Record";
    }
    $$(".disp").forEach(function (d) {
      var go = $(".go", d), rec = $(".rec", d);
      go.addEventListener("click", function () {
        var on = d.classList.toggle("live");
        go.textContent = on ? "Stop" : "Start";
        if (!on) stopRec(d);
      });
      if (!rec) return;
      var clock = $(".rectime", d);
      rec.addEventListener("click", function () {
        if (d.classList.contains("recording")) return stopRec(d);
        d.classList.add("recording"); rec.textContent = "Recording"; recStart = Date.now(); clock.textContent = "00:00";
        recTimer = setInterval(function () {
          var s = Math.floor((Date.now() - recStart) / 1000);
          clock.textContent = two(Math.floor(s / 60)) + ":" + two(s % 60);
        }, 500);
      });
      $(".recstop", d).addEventListener("click", function () { stopRec(d); });
    });
    /* the centre stack starts by itself once, so the sketch is not three black boxes */
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (en, ob) {
        if (!en[0].isIntersecting) return;
        var c = $('.disp[data-disp="centre"]');
        if (!c.classList.contains("live")) $(".go", c).click();
        ob.disconnect();
      }, { threshold: 0.5 }).observe($("#displays"));
    }
  })();

  /* ── releases, read from GitHub ───────────────────────────────────
     One request to GitHub's public API gives every release with its
     date, notes and files. The newest fills the version, the download
     and "What's new" on every page, and the Releases page lists them
     all, so a new release shows here without anyone touching the site.
     The answer is kept for 20 minutes. If GitHub does not answer, the
     copy in releases.json is used, and failing that the page's own text. */
  if (!$("[data-rel]") && !$("#rel-all")) return;

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function inline(s) {
    return esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  }
  /* where the notes stop being changes: what is not proven yet, what is known, how to install */
  var AFTER = /^(Not proven|Not yet|Known|Windows: download)\b/;
  /* release notes are Markdown: headings, lists, bold, code and links are all they use */
  function markdown(src) {
    var out = [], para = [], item = null, inList = false;
    function endPara() { if (para.length) { out.push("<p>" + inline(para.join(" ")) + "</p>"); para = []; } }
    function endItem() { if (item != null) { out.push("<li>" + inline(item) + "</li>"); item = null; } }
    function endList() { endItem(); if (inList) { out.push("</ul>"); inList = false; } }
    var lines = String(src).replace(/\r/g, "").split("\n");
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i], m;
      if (/^#{1,6}\s+Install\s*$/i.test(line) || /^Windows: download /.test(line)) break;   /* the site has its own install page */
      if ((m = /^#{1,6}\s+(.*)$/.exec(line))) { endPara(); endList(); out.push("<h4>" + inline(m[1]) + "</h4>"); }
      else if ((m = /^\s{0,3}[-*]\s+(.*)$/.exec(line))) { endPara(); endItem(); if (!inList) { out.push("<ul>"); inList = true; } item = m[1]; }
      else if (!line.trim()) { endPara(); endItem(); }
      else if (item != null) item += " " + line.trim();
      else { endList(); para.push(line.trim()); }
    }
    endPara(); endList();
    return out.join("");
  }
  /* the changes of the notes, each as one item */
  function changes(body) {
    var items = [], item = null, lines = String(body).replace(/\r/g, "").split("\n");
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i], m;
      if (/^#{1,6}\s+(Fixed|Install|Not yet)/i.test(line) || AFTER.test(line)) break;
      if ((m = /^\s{0,3}[-*]\s+(.*)$/.exec(line))) { if (item != null) items.push(item); item = m[1]; }
      else if (!line.trim() || /^#/.test(line)) { if (item != null) items.push(item); item = null; }
      else if (item != null) item += " " + line.trim();
    }
    if (item != null) items.push(item);
    return items;
  }
  /* the first changes of the notes, each cut to its first sentence */
  function headlines(body, most) {
    /* a remark quoted in brackets, and a bracket the cut left open, are for the full notes */
    function tidy(s) {
      s = s.replace(/\s*\("[^"]*"\)/g, "");
      var open = s.lastIndexOf("(");
      if (open > 0 && s.indexOf(")", open) < 0) s = s.slice(0, open).trim().replace(/[.,;:]$/, "") + ".";
      return s;
    }
    /* short ones only: a change that needs a paragraph is for the full notes */
    return changes(body).map(function (t) {
      var whole = /^(.+?\.)(\s|$)/.exec(t), first = whole ? whole[1] : t;
      if (first.length <= 132) return tidy(first);
      var lead = /^(.{24,120}?):\s/.exec(t);
      return lead ? tidy(lead[1] + ".") : "";
    }).filter(Boolean).slice(0, most);
  }
  function ver(r) { return r.tag_name.replace(/^v/, ""); }
  function day(r) {
    return new Date(r.published_at).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
  }
  function file(r, re) { return (r.assets || []).filter(function (a) { return re.test(a.name); })[0]; }
  function mb(a) { return Math.round(a.size / 1e6) + " MB"; }

  /* the newest release fills the version, size and download link wherever a page names them */
  function showNewest(r) {
    var zip = file(r, /win64\.(zip|exe)$/);
    $$('[data-rel="ver"]').forEach(function (e) { e.textContent = ver(r); });
    $$('[data-rel="date"]').forEach(function (e) { e.textContent = " from " + day(r); });
    $$('[data-rel="day"]').forEach(function (e) { e.textContent = day(r); });
    if (zip) {
      $$('[data-rel="size"]').forEach(function (e) { e.textContent = mb(zip); });
      $$('[data-rel="zipname"]').forEach(function (e) { e.textContent = zip.name; });
      $$('[data-rel="zip"]').forEach(function (a) { a.href = zip.browser_download_url; });
    }
    var heads = headlines(r.body || "", 4), list = $("#release-list");
    if (heads.length && list) {
      list.textContent = "";
      heads.forEach(function (h) { var li = el("li"); li.innerHTML = inline(h); list.appendChild(li); });
    }
  }
  /* the Releases page: every release, the newest open */
  function showAll(list, live) {
    var all = $("#rel-all"), status = $("#rel-status");
    if (!all) return;
    if (status) {
      status.className = "rel-status " + (live ? "live" : "saved");
      status.textContent = live
        ? list.length + " releases, read from GitHub. A new release shows up here by itself."
        : "GitHub did not answer, so this is the copy saved with the page.";
    }
    all.textContent = "";
    list.forEach(function (r, i) {
      var d = el("details", "rel"); d.id = "v" + ver(r).replace(/\./g, "-");
      if (i === 0) d.open = true;
      var sum = el("summary");
      sum.appendChild(el("b", "", ver(r)));
      sum.appendChild(el("time", "", day(r)));
      if (i === 0) sum.appendChild(el("span", "tag-new", "newest"));
      d.appendChild(sum);

      var get = el("p", "rel-get");
      function link(text, href, small) {
        var a = el("a", "", text); a.href = href;
        if (small) a.appendChild(el("small", "", " " + small));
        get.appendChild(a);
      }
      var zip = file(r, /win64\.(zip|exe)$/), wheel = file(r, /\.whl$/), src = file(r, /\.tar\.gz$/);
      if (zip) link("Windows app", zip.browser_download_url, mb(zip));
      if (wheel) link("Wheel", wheel.browser_download_url);
      if (src) link("Source", src.browser_download_url);
      var pypi = /https:\/\/pypi\.org\/project\/nikshbridge\/[0-9][^\s/)]*\/?/.exec(r.body || "");
      if (pypi) link("On PyPI", pypi[0]);
      if (r.html_url) link("On GitHub", r.html_url);
      d.appendChild(get);

      var notes = el("div", "md"); notes.innerHTML = markdown(r.body || ""); d.appendChild(notes);
      all.appendChild(d);
    });
    /* a link to one release (releases.html#v1-3-0) opens it */
    var want = location.hash && document.getElementById(location.hash.slice(1));
    if (want && want.tagName === "DETAILS") { want.open = true; want.scrollIntoView(); }
  }
  function got(list, live) {
    list = list.filter(function (r) { return !r.draft && !r.prerelease && r.tag_name; })
      .sort(function (a, b) { return a.published_at < b.published_at ? 1 : -1; });
    if (!list.length) return false;
    showNewest(list[0]);
    showAll(list, live);
    /* rich.js draws the timeline and the other release sketches from the same list */
    window.nikbReleases = list;
    window.nikbChanges = changes;
    try { document.dispatchEvent(new CustomEvent("nikb:releases", { detail: list })); } catch (e) {}
    return true;
  }
  function trim(list) {
    return list.map(function (r) {
      return { tag_name: r.tag_name, published_at: r.published_at, html_url: r.html_url, body: r.body || "",
        draft: r.draft, prerelease: r.prerelease,
        assets: (r.assets || []).map(function (a) { return { name: a.name, size: a.size, browser_download_url: a.browser_download_url }; }) };
    });
  }
  var cached = null;
  try { cached = JSON.parse(localStorage.getItem("nikb-releases")); } catch (e) {}
  if (cached && cached.list && Date.now() - cached.t < 20 * 60 * 1000 && got(cached.list, true)) return;
  if (!window.fetch) return;
  fetch("https://api.github.com/repos/" + REPO + "/releases?per_page=100", { headers: { Accept: "application/vnd.github+json" } })
    .then(function (r) { if (!r.ok) throw 0; return r.json(); })
    .then(function (list) {
      list = trim(list);
      if (!got(list, true)) throw 0;
      try { localStorage.setItem("nikb-releases", JSON.stringify({ t: Date.now(), list: list })); } catch (e) {}
    })
    .catch(function () {
      return fetch("releases.json").then(function (r) { if (!r.ok) throw 0; return r.json(); })
        .then(function (list) { got(list, false); });
    })
    .catch(function () {
      var status = $("#rel-status"), all = $("#rel-all");
      if (status) status.textContent = "";
      if (all) {
        all.textContent = "";
        var p = el("p", "", "The releases could not be read right now. They are all on ");
        var a = el("a", "", "GitHub"); a.href = "https://github.com/" + REPO + "/releases"; p.appendChild(a);
        p.appendChild(document.createTextNode("."));
        all.appendChild(p);
      }
    });
})();
