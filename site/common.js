/* Shared theme, 3D Lite performance mode & safe HTML escaping helpers */
(function () {
  const THEME_KEY = "brownout_site_theme_v2";
  const PERF_KEY = "brownout_perf_mode_v1";

  const theme = localStorage.getItem(THEME_KEY) || "dark";
  document.documentElement.setAttribute("data-theme", theme);

  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const perf = localStorage.getItem(PERF_KEY) || (reduced ? "lite" : "full");
  document.documentElement.setAttribute("data-perf", perf);

  window.escHtml = function (v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  };

  function syncThemeBtns(mode) {
    document.querySelectorAll(".theme-btn").forEach((b) => {
      b.textContent = mode === "dark" ? "◐ Light" : "◑ Dark";
    });
  }

  function syncPerfBtns(mode) {
    document.querySelectorAll(".perf-btn").forEach((b) => {
      b.textContent = mode === "lite" ? "⚡ 3D: Lite" : "⚡ 3D: Full";
      b.classList.toggle("lite-on", mode === "lite");
      b.title = mode === "lite"
        ? "Low-latency 3D Lite mode active (click for full ripples & tilt)"
        : "Click to switch to low-latency 3D Lite mode";
    });
  }

  window.toggleTheme = function () {
    const cur = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
    const nxt = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", nxt);
    localStorage.setItem(THEME_KEY, nxt);
    syncThemeBtns(nxt);
  };

  window.togglePerfMode = function () {
    const cur = document.documentElement.getAttribute("data-perf") === "lite" ? "lite" : "full";
    const nxt = cur === "lite" ? "full" : "lite";
    document.documentElement.setAttribute("data-perf", nxt);
    localStorage.setItem(PERF_KEY, nxt);
    syncPerfBtns(nxt);
  };

  function sitePrefix() {
    // Compute relative prefix to site/ root cleanly for file://, localhost, and Cloudflare Pages
    const link = document.querySelector('link[href$="styles.css"]');
    if (!link) return "./";
    const href = link.getAttribute("href") || "./styles.css";
    return href.replace(/styles\.css$/, "");
  }

  function initCmdK() {
    const pre = sitePrefix();
    const pages = [
      { title: "Overview & 3D Exploded View", desc: "Core difference, PyTorch-style configurator, 5 audit axes & Jan roadmap", cat: "Page", url: pre + "index.html" },
      { title: "High-Key Spatial Blog Gallery", desc: "6 research dispatches in a culled 3D studio room with photo ripples", cat: "Blog", url: pre + "blog/index.html" },
      { title: "Finding: 89/322 Unconfirmed Cloud-OpsBench Passes", desc: "Nemotron vs DeepSeek strict milestone audit + 1,100 expert paths", cat: "Finding", url: pre + "blog/unconfirmed-passes-cloud-opsbench/index.html" },
      { title: "Walkthrough & 2D Gradable Architecture", desc: "Interactive 2D quadrant diagram & 4-step IDE walkthrough", cat: "Guide", url: pre + "guide/index.html" },
      { title: "Benchmarks: MuSiQue, FinQA, HiL-Bench & 10 Suites", desc: "3 incoming RLM/counterfactual releases + 10 public benchmarks", cat: "Benchmarks", url: pre + "benchmarks/index.html" },
      { title: "Research: Paper 1, Paper 2 & Distributed Async RLM", desc: "CausalProvenanceGRPO, abliterated SVD audits & Jan long-horizon plan", cat: "Research", url: pre + "research/index.html" },
      { title: "Dashboard: Container Tamper Matrix (0/7 transplant)", desc: "Harbor vs Brownout vs Transplant across 7 live reward hacks", cat: "Dashboard", url: pre + "dashboards/index.html#harbor" },
      { title: "Dashboard: Platform Modules", desc: "14 verified core modules & entry points", cat: "Dashboard", url: pre + "dashboards/index.html#prod" },
      { title: "Dashboard: MCP 2026-07-28 Wire Simulator", desc: "Interactive inproc, stateless POST /mcp & stdio inspector", cat: "Dashboard", url: pre + "dashboards/index.html#mcp" },
      { title: "Versions, Prechecked Models & SHA Ledger", desc: "Pinned commits, model-precheck 1.0.0 & hash-chained runs", cat: "Versions", url: pre + "versions/index.html" },
      { title: "Security, Red-Teaming Safety & Privacy Policy", desc: "Strict CSP/HSTS headers, air-gapped sandboxes & security.txt", cat: "Security", url: pre + "security/index.html" },
    ];

    const data = window.BROWNOUT_DATA || {};
    (data.incoming_benchmarks || []).forEach((b) => {
      pages.push({ title: b.name, desc: b.redteam_focus, cat: "Incoming", url: pre + "benchmarks/index.html" });
    });
    (data.prod_cases || []).forEach((c) => {
      pages.push({ title: `${c.id} (v${c.version})`, desc: c.title, cat: "Module", url: pre + "dashboards/index.html#prod" });
    });

    const backdrop = document.createElement("div");
    backdrop.className = "cmdk-backdrop";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-label", "Search Brownout");
    backdrop.innerHTML = `
      <div class="cmdk-dialog">
        <div class="cmdk-head">
          <input class="cmdk-input" id="cmdk-input" type="search" placeholder="Search pages, MuSiQue, FinQA, HiL-Bench, transplant, MCP..." autocomplete="off">
          <button class="pager-btn" type="button" id="cmdk-close">Esc</button>
        </div>
        <div class="cmdk-list" id="cmdk-list"></div>
      </div>`;
    document.body.appendChild(backdrop);

    const input = backdrop.querySelector("#cmdk-input");
    const list = backdrop.querySelector("#cmdk-list");
    const closeBtn = backdrop.querySelector("#cmdk-close");

    function render(q) {
      const needle = (q || "").trim().toLowerCase();
      const hits = pages.filter((p) => !needle || (p.title + " " + p.desc + " " + p.cat).toLowerCase().includes(needle)).slice(0, 10);
      if (!hits.length) {
        list.innerHTML = `<div style="padding:18px;text-align:center;color:var(--muted);font-size:13px">No matching pages or modules.</div>`;
        return;
      }
      list.innerHTML = hits.map((p) => `
        <a class="cmdk-item" href="${p.url}">
          <div><strong>${window.escHtml(p.title)}</strong><small>${window.escHtml(p.desc)}</small></div>
          <span class="cmdk-cat">${window.escHtml(p.cat)}</span>
        </a>`).join("");
    }

    function open() {
      backdrop.classList.add("open");
      input.value = "";
      render("");
      setTimeout(() => input.focus(), 10);
    }
    function close() { backdrop.classList.remove("open"); }

    window.openCmdK = open;
    input.addEventListener("input", () => render(input.value));
    closeBtn.addEventListener("click", close);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        backdrop.classList.contains("open") ? close() : open();
      } else if (e.key === "Escape" && backdrop.classList.contains("open")) {
        close();
      }
    });
  }

  window.addEventListener("DOMContentLoaded", () => {
    initCmdK();
    // Inject compact Cmd+K search + 3D Lite toggle into every nav automatically
    document.querySelectorAll(".nav").forEach((nav) => {
      if (!nav.querySelector(".search-trigger")) {
        const sbtn = document.createElement("button");
        sbtn.className = "search-trigger";
        sbtn.type = "button";
        sbtn.innerHTML = `Search <kbd>Ctrl K</kbd>`;
        sbtn.onclick = window.openCmdK;
        nav.appendChild(sbtn);
      }
      if (!nav.querySelector(".perf-btn")) {
        const btn = document.createElement("button");
        btn.className = "perf-btn";
        btn.type = "button";
        btn.onclick = window.togglePerfMode;
        nav.appendChild(btn);
      }
    });
    syncThemeBtns(document.documentElement.getAttribute("data-theme") || "dark");
    syncPerfBtns(document.documentElement.getAttribute("data-perf") || "full");

    const footer = document.querySelector("footer");
    if (footer && !footer.querySelector(".perf-pledge")) {
      const ms = Math.max(1, Math.round(performance.now()));
      const pill = document.createElement("span");
      pill.className = "perf-pledge";
      pill.textContent = `● Ready in ${ms}ms · 0 external scripts`;
      footer.appendChild(pill);
    }
  });
})();
