/* ==========================================================================
   Brownout Low-Latency Interactive Engine
   1. Offscreen Bitmap-Cached Photo Ripples (30-50x faster than raw SVG draw)
   2. rAF-Coalesced 3D Isometric Exploded View
   3. Culled 3D Spatial Gallery (only renders active + immediate neighbors)
   4. Zero-Dependency IDE Syntax Highlighter + Code Editor Renderer
   5. Reusable Client-Side Table Paginator
   ========================================================================== */
(function () {
  const isLite = () =>
    document.documentElement.getAttribute("data-perf") === "lite" ||
    (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  /* ------------------------------------------------------------------------
     1. BITMAP-CACHED FAST PHOTO RIPPLES (Zero CORS taint, 0% idle CPU)
     ------------------------------------------------------------------------ */
  function attachRipple(stage) {
    if (stage._rippleAttached) return;
    stage._rippleAttached = true;

    const img = stage.querySelector("img");
    if (!img) return;

    const canvas = document.createElement("canvas");
    canvas.className = "ripple-canvas";
    stage.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;

    // Offscreen bitmap cache — rasterizes SVG/image ONCE for 30-50x faster drawImage
    const cache = document.createElement("canvas");
    const cctx = cache.getContext("2d", { alpha: false });
    let cacheW = 480;
    let cacheH = 270;

    const GW = 30;
    const GH = 20;
    let prev = new Float32Array(GW * GH);
    let curr = new Float32Array(GW * GH);
    let next = new Float32Array(GW * GH);
    const damping = 0.945;

    let rafId = null;
    let active = false;
    let visible = true;
    let lastStep = 0;
    let lastMove = 0;

    function rebuildCache() {
      if (!img.complete || !img.naturalWidth) return;
      const rect = stage.getBoundingClientRect();
      if (rect.width < 20 || rect.height < 20) return;

      // Cap internal canvas resolution for crisp 60fps on laptops & 4K displays
      const scale = Math.min(1, 640 / rect.width);
      cacheW = Math.max(240, Math.round(rect.width * scale));
      cacheH = Math.max(150, Math.round(rect.height * scale));
      cache.width = cacheW;
      cache.height = cacheH;
      canvas.width = cacheW;
      canvas.height = cacheH;

      const iw = img.naturalWidth;
      const ih = img.naturalHeight;
      const ia = iw / ih;
      const ca = cacheW / cacheH;
      let sx = 0, sy = 0, sw = iw, sh = ih;
      if (ia > ca) { sw = ih * ca; sx = (iw - sw) * 0.5; }
      else { sh = iw / ca; sy = (ih - sh) * 0.5; }

      cctx.drawImage(img, sx, sy, sw, sh, 0, 0, cacheW, cacheH);
      ctx.drawImage(cache, 0, 0);
      stage.classList.add("ripple-ready");
    }

    function disturb(nx, ny, radius, strength) {
      if (isLite() || !visible) return;
      const cx = Math.floor(nx * (GW - 2)) + 1;
      const cy = Math.floor(ny * (GH - 2)) + 1;
      const r2 = radius * radius;
      for (let y = Math.max(1, cy - radius); y < Math.min(GH - 1, cy + radius); y++) {
        for (let x = Math.max(1, cx - radius); x < Math.min(GW - 1, cx + radius); x++) {
          const dx = x - cx, dy = y - cy;
          const d2 = dx * dx + dy * dy;
          if (d2 < r2) {
            curr[y * GW + x] += strength * Math.cos((Math.sqrt(d2) / radius) * Math.PI * 0.5);
          }
        }
      }
      wake();
    }

    function step() {
      let energy = 0;
      for (let y = 1; y < GH - 1; y++) {
        const row = y * GW;
        for (let x = 1; x < GW - 1; x++) {
          const idx = row + x;
          const val = ((curr[idx - 1] + curr[idx + 1] + curr[idx - GW] + curr[idx + GW]) * 0.5 - prev[idx]) * damping;
          next[idx] = val;
          energy += Math.abs(val);
        }
      }
      const tmp = prev; prev = curr; curr = next; next = tmp;
      return energy;
    }

    function drawDisplaced() {
      const cols = 16;
      const rows = 10;
      const tw = cacheW / cols;
      const th = cacheH / rows;
      const amp = Math.max(8, cacheW * 0.024);

      for (let ry = 0; ry < rows; ry++) {
        const gy = Math.max(1, Math.min(GH - 2, Math.floor(((ry + 0.5) / rows) * (GH - 2)) + 1));
        const gRow = gy * GW;
        const dy = ry * th;
        for (let rx = 0; rx < cols; rx++) {
          const gx = Math.max(1, Math.min(GW - 2, Math.floor(((rx + 0.5) / cols) * (GW - 2)) + 1));
          const idx = gRow + gx;
          const gxDiff = curr[idx + 1] - curr[idx - 1];
          const gyDiff = curr[idx + GW] - curr[idx - GW];

          let sx = rx * tw + gxDiff * amp;
          let sy = dy + gyDiff * amp;
          if (sx < 0) sx = 0;
          if (sy < 0) sy = 0;
          if (sx + tw > cacheW) sx = cacheW - tw;
          if (sy + th > cacheH) sy = cacheH - th;

          ctx.drawImage(cache, sx, sy, tw, th, rx * tw, dy, tw + 0.8, th + 0.8);

          const slope = gxDiff * 0.7 + gyDiff * 0.7;
          if (Math.abs(slope) > 0.04) {
            const a = Math.min(0.2, Math.abs(slope) * 0.24);
            ctx.fillStyle = slope > 0 ? `rgba(255,255,255,${a.toFixed(2)})` : `rgba(8,12,20,${(a * 0.55).toFixed(2)})`;
            ctx.fillRect(rx * tw, dy, tw + 0.8, th + 0.8);
          }
        }
      }
    }

    function loop(ts) {
      if (isLite() || !visible) {
        active = false;
        rafId = null;
        ctx.drawImage(cache, 0, 0);
        return;
      }
      if (ts - lastStep >= 28) {
        lastStep = ts;
        const energy = step();
        drawDisplaced();
        if (energy <= 0.04) {
          active = false;
          rafId = null;
          ctx.drawImage(cache, 0, 0);
          return;
        }
      }
      rafId = requestAnimationFrame(loop);
    }

    function wake() {
      if (active || isLite() || !visible) return;
      active = true;
      rafId = requestAnimationFrame(loop);
    }

    function pPos(e) {
      const r = stage.getBoundingClientRect();
      return {
        nx: Math.max(0.04, Math.min(0.96, (e.clientX - r.left) / r.width)),
        ny: Math.max(0.04, Math.min(0.96, (e.clientY - r.top) / r.height)),
      };
    }

    stage.addEventListener("pointermove", (e) => {
      if (isLite()) return;
      const now = performance.now();
      if (now - lastMove < 42) return;
      lastMove = now;
      const p = pPos(e);
      disturb(p.nx, p.ny, 2, 1.45);
    }, { passive: true });

    stage.addEventListener("pointerdown", (e) => {
      if (isLite()) return;
      const p = pPos(e);
      disturb(p.nx, p.ny, 4, 3.2);
    }, { passive: true });

    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver((entries) => {
        visible = entries[0].isIntersecting;
      }, { threshold: 0.05 });
      io.observe(stage);
    }

    const onReady = () => rebuildCache();
    if (img.complete && img.naturalWidth) onReady();
    else img.addEventListener("load", onReady, { once: true });

    let rzTimer = null;
    window.addEventListener("resize", () => {
      clearTimeout(rzTimer);
      rzTimer = setTimeout(rebuildCache, 140);
    }, { passive: true });

    stage._pulseRipple = (nx, ny) => disturb(nx || 0.5, ny || 0.5, 4, 2.4);
  }

  function initPhotoRipples() {
    document.querySelectorAll(".ripple-stage[data-ripple='true']").forEach((el) => {
      // In spatial gallery, only attach ripple lazily when active!
      if (el.closest(".spatial-card:not(.is-active)")) return;
      attachRipple(el);
    });
  }

  /* ------------------------------------------------------------------------
     2. rAF-COALESCED 3D EXPLODED VIEW (Front Page)
     ------------------------------------------------------------------------ */
  function initExplodedView() {
    const shell = document.getElementById("exploded-shell");
    const stack = document.getElementById("exploded-stack");
    const viewport = document.getElementById("exploded-viewport");
    const range = document.getElementById("explode-range");
    if (!shell || !stack || !viewport) return;

    const LAYERS = [
      {
        code: "LAYER 01 // ISOLATION & 2D VERIFIER",
        title: "Fresh-Container transplant & Pure Offline Oracle",
        desc: "Grades copied workdirs inside a pristine container (blocking 7/7 Terminal-Bench exploits) while offline verifiers score immutable (task, trace) pairs at $0 forever.",
        stat: "0 / 7 hacks pass\n100% oracle & Opus 5.5",
      },
      {
        code: "LAYER 02 // STATELESS MCP 2026-07-28",
        title: "3-Transport BrownoutMCP Tool Plane",
        desc: "One drop-in folder runs over inproc (512x RL), stateless POST /mcp HTTP, and stdio (Claude Code). Model sees clean text; verifier logs hidden structuredContent.evidence_ids.",
        stat: "100k char trace cap\n0 new runtime deps",
      },
      {
        code: "LAYER 03 // INFERENCE & TITO RL PLANE",
        title: "Lossless TokenModel & RLM GRPO Loop",
        desc: "Captures exact sampled token IDs & logprobs with response_mask=0 on MCP tool outputs and env crashes, preventing broken infra or shortcutting from corrupting weights.",
        stat: "+14.5 pp val+test\nMcNemar p = 0.002",
      },
      {
        code: "LAYER 04 // MODELS & ABLITERATED RED TEAM",
        title: "Standard Frontier + Sandboxed Abliterated Attackers",
        desc: "Pairs aligned frontier models with prechecked, no-network abliterated models (Huihui-Qwen3.5-9B / 3.8-27B) that won't refuse to probe reward holes or calibration collapse.",
        stat: "model-precheck 1.0.0\n89/322 gap exposed",
      },
    ];

    const inspK = document.getElementById("insp-k");
    const inspT = document.getElementById("insp-title");
    const inspD = document.getElementById("insp-desc");
    const inspS = document.getElementById("insp-stat");
    const valLabel = document.getElementById("explode-val");

    function setExplode(val) {
      const c = Math.max(0, Math.min(1, val));
      shell.style.setProperty("--explode", c.toFixed(3));
      if (range) range.value = Math.round(c * 100);
      if (valLabel) valLabel.textContent = Math.round(c * 100) + "%";
    }

    function selectLayer(idx) {
      const info = LAYERS[idx] || LAYERS[1];
      stack.classList.add("has-focus");
      stack.querySelectorAll(".iso-layer").forEach((el) => {
        el.classList.toggle("selected", Number(el.dataset.layer) === idx);
      });
      if (inspK) inspK.textContent = info.code;
      if (inspT) inspT.textContent = info.title;
      if (inspD) inspD.textContent = info.desc;
      if (inspS) inspS.innerHTML = info.stat.replace("\n", "<br>");
    }

    stack.querySelectorAll(".iso-layer").forEach((el) => {
      el.addEventListener("click", () => selectLayer(Number(el.dataset.layer)));
      el.addEventListener("mouseenter", () => selectLayer(Number(el.dataset.layer)));
    });

    if (range) {
      range.addEventListener("input", (e) => {
        shell.classList.remove("wire-mode");
        setExplode(Number(e.target.value) / 100);
        shell.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
      });
    }

    shell.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        shell.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const mode = btn.dataset.mode;
        shell.classList.toggle("wire-mode", mode === "wire");
        if (mode === "assembled") setExplode(0.08);
        else if (mode === "wire") setExplode(0.95);
        else setExplode(0.8);
      });
    });

    // rAF-coalesced subtle isometric tilt
    let pending = false, tx = 0, ty = 0;
    viewport.addEventListener("pointermove", (e) => {
      if (isLite()) return;
      const r = viewport.getBoundingClientRect();
      tx = (e.clientX - r.left) / r.width - 0.5;
      ty = (e.clientY - r.top) / r.height - 0.5;
      if (!pending) {
        pending = true;
        requestAnimationFrame(() => {
          stack.style.setProperty("--rx", (57 - ty * 11).toFixed(2) + "deg");
          stack.style.setProperty("--rz", (-36 + tx * 14).toFixed(2) + "deg");
          pending = false;
        });
      }
    }, { passive: true });

    viewport.addEventListener("pointerleave", () => {
      stack.style.setProperty("--rx", "57deg");
      stack.style.setProperty("--rz", "-36deg");
    }, { passive: true });

    setExplode(0.8);
    selectLayer(1);
  }

  /* ------------------------------------------------------------------------
     3. CULLED 3D SPATIAL GALLERY (Zero Blur, Lazy Single-Card Ripples)
     ------------------------------------------------------------------------ */
  function initSpatialGallery() {
    const stageWrap = document.getElementById("spatial-stage");
    const room = document.getElementById("spatial-room");
    if (!stageWrap || !room) return;

    const cards = Array.from(room.querySelectorAll(".spatial-card"));
    const dotsWrap = document.getElementById("spatial-dots");
    const dockTitle = document.getElementById("dock-title");
    const dockCounter = document.getElementById("dock-counter");
    const dockLink = document.getElementById("dock-link");

    let activeIdx = 0;

    function layout() {
      const n = cards.length;
      cards.forEach((card, i) => {
        let offset = i - activeIdx;
        if (offset > n / 2) offset -= n;
        if (offset < -n / 2) offset += n;

        const abs = Math.abs(offset);
        const hidden = abs > 1;
        card.classList.toggle("is-active", offset === 0);
        card.classList.toggle("is-hidden", hidden);

        if (hidden) {
          card.style.opacity = "0";
          return;
        }

        const tx = offset * 340;
        const tz = -abs * 240;
        const ty = abs * 12;
        const ry = offset * -20;
        const scale = abs === 0 ? 1 : 0.87;
        const opacity = abs === 0 ? 1 : 0.62;

        card.style.zIndex = String(20 - abs * 5);
        card.style.opacity = opacity.toFixed(2);
        card.style.transform = `translate3d(${tx}px, ${ty}px, ${tz}px) rotateY(${ry}deg) scale(${scale})`;
      });

      const current = cards[activeIdx];
      if (current) {
        if (dockTitle) dockTitle.textContent = current.dataset.title || "";
        if (dockCounter) dockCounter.textContent = `${String(activeIdx + 1).padStart(2, "0")} / ${String(cards.length).padStart(2, "0")}`;
        if (dockLink) dockLink.setAttribute("href", current.dataset.href || "#");

        const rippleEl = current.querySelector(".ripple-stage[data-ripple='true']");
        if (rippleEl && !isLite()) {
          attachRipple(rippleEl);
          if (rippleEl._pulseRipple) rippleEl._pulseRipple(0.5, 0.45);
        }
      }

      if (dotsWrap) {
        dotsWrap.querySelectorAll(".spatial-dot").forEach((d, idx) => {
          d.classList.toggle("active", idx === activeIdx);
        });
      }
    }

    function go(idx) {
      const n = cards.length;
      activeIdx = ((idx % n) + n) % n;
      layout();
    }

    cards.forEach((card, i) => {
      card.addEventListener("click", (e) => {
        if (i !== activeIdx) {
          e.preventDefault();
          go(i);
        }
      });
    });

    if (dotsWrap) {
      dotsWrap.innerHTML = cards
        .map((_, i) => `<button class="spatial-dot ${i === 0 ? "active" : ""}" aria-label="Exhibit ${i + 1}" data-i="${i}"></button>`)
        .join("");
      dotsWrap.querySelectorAll(".spatial-dot").forEach((b) => {
        b.addEventListener("click", () => go(Number(b.dataset.i)));
      });
    }

    const prevBtn = document.getElementById("spatial-prev");
    const nextBtn = document.getElementById("spatial-next");
    if (prevBtn) prevBtn.addEventListener("click", () => go(activeIdx - 1));
    if (nextBtn) nextBtn.addEventListener("click", () => go(activeIdx + 1));

    window.addEventListener("keydown", (e) => {
      if (stageWrap.style.display === "none") return;
      if (e.key === "ArrowRight") go(activeIdx + 1);
      if (e.key === "ArrowLeft") go(activeIdx - 1);
    });

    // rAF-coalesced room camera parallax
    let pending = false, nx = 0, ny = 0;
    stageWrap.addEventListener("pointermove", (e) => {
      if (isLite()) return;
      const r = stageWrap.getBoundingClientRect();
      nx = (e.clientX - r.left) / r.width - 0.5;
      ny = (e.clientY - r.top) / r.height - 0.5;
      if (!pending) {
        pending = true;
        requestAnimationFrame(() => {
          room.style.setProperty("--cam-ry", (nx * 6).toFixed(2) + "deg");
          room.style.setProperty("--cam-rx", (-ny * 3.5).toFixed(2) + "deg");
          pending = false;
        });
      }
    }, { passive: true });

    stageWrap.addEventListener("pointerleave", () => {
      room.style.setProperty("--cam-ry", "0deg");
      room.style.setProperty("--cam-rx", "0deg");
    }, { passive: true });

    layout();
  }

  /* ------------------------------------------------------------------------
     4. ZERO-DEPENDENCY IDE SYNTAX HIGHLIGHTER & CODE EDITOR RENDERER
     ------------------------------------------------------------------------ */
  function highlightLine(raw, lang) {
    const esc = (s) => (window.escHtml ? window.escHtml(s) : s);
    let line = esc(raw);

    if (lang === "python") {
      // Split comment tail safely outside strings
      const mCom = line.match(/(#.*)$/);
      let code = mCom ? line.slice(0, mCom.index) : line;
      const com = mCom ? `<span class="tok-com">${mCom[1]}</span>` : "";

      code = code
        .replace(/(&quot;[^&]*?&quot;|&#39;[^&]*?&#39;)/g, '<span class="tok-str">$1</span>')
        .replace(/(^|\s)(@[a-zA-Z_][\w.]*)/g, '$1<span class="tok-dec">$2</span>')
        .replace(/\b(from|import|def|class|return|if|else|elif|for|in|with|as|True|False|None|await|async)\b/g, '<span class="tok-kw">$1</span>')
        .replace(/\b([a-zA-Z_][\w]*)(?=\()/g, '<span class="tok-fn">$1</span>')
        .replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="tok-num">$1</span>');
      return code + com;
    }

    if (lang === "bash" || lang === "shell") {
      if (/^\s*#/.test(line)) return `<span class="tok-com">${line}</span>`;
      return line
        .replace(/(&quot;[^&]*?&quot;)/g, '<span class="tok-str">$1</span>')
        .replace(/(^|\s)(--?[a-zA-Z0-9_-]+)/g, '$1<span class="tok-flag">$2</span>')
        .replace(/^(\s*)(python|brownout|modal|curl|POST|HTTP\/1\.1|\$env:\w+)/, '$1<span class="tok-kw">$2</span>');
    }

    if (lang === "json") {
      return line
        .replace(/(&quot;[^&]*?&quot;)(\s*:)/g, '<span class="tok-fn">$1</span>$2')
        .replace(/(:\s*)(&quot;[^&]*?&quot;)/g, '$1<span class="tok-str">$2</span>')
        .replace(/\b(true|false|null|\d+(?:\.\d+)?)\b/g, '<span class="tok-num">$1</span>');
    }

    return line;
  }

  function renderCodeLines(container, code, lang) {
    const lines = String(code || "").replace(/\r\n/g, "\n").split("\n");
    container.innerHTML = lines
      .map((ln, i) => `<div class="code-line"><span class="code-ln">${i + 1}</span><span class="code-src">${highlightLine(ln, lang) || " "}</span></div>`)
      .join("");
  }

  function mountEditor(host, files) {
    if (!host || !files || !files.length) return;
    let active = 0;

    host.className = "code-editor";
    host.innerHTML = `
      <div class="code-chrome">
        <div class="code-chrome-left">
          <span class="code-dots"><span></span><span></span><span></span></span>
          <div class="code-tabs"></div>
        </div>
        <div class="code-chrome-right">
          <span class="code-lang"></span>
          <button class="code-copy" type="button">Copy</button>
        </div>
      </div>
      <div class="code-viewport"></div>`;

    const tabsEl = host.querySelector(".code-tabs");
    const langEl = host.querySelector(".code-lang");
    const copyEl = host.querySelector(".code-copy");
    const vpEl = host.querySelector(".code-viewport");

    function show(idx) {
      active = idx;
      const f = files[idx];
      langEl.textContent = f.lang || "code";
      renderCodeLines(vpEl, f.code, f.lang || "bash");
      tabsEl.querySelectorAll(".code-tab").forEach((b, bi) => b.classList.toggle("active", bi === idx));
      copyEl.textContent = "Copy";
    }

    tabsEl.innerHTML = files
      .map((f, i) => `<button class="code-tab ${i === 0 ? "active" : ""}" type="button">${window.escHtml(f.name)}</button>`)
      .join("");
    tabsEl.querySelectorAll(".code-tab").forEach((b, i) => b.addEventListener("click", () => show(i)));

    copyEl.addEventListener("click", () => {
      const txt = files[active].code;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(() => {
          copyEl.textContent = "Copied ✓";
          setTimeout(() => (copyEl.textContent = "Copy"), 1500);
        });
      }
    });

    show(0);
  }

  /* ------------------------------------------------------------------------
     5. REUSABLE CLIENT-SIDE PAGINATOR
     ------------------------------------------------------------------------ */
  function createPager({ items, pageSize, page, onPage, container }) {
    const total = items.length;
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const safePage = Math.max(1, Math.min(page, pages));
    const start = (safePage - 1) * pageSize;
    const slice = items.slice(start, start + pageSize);

    if (container) {
      if (pages <= 1) {
        container.innerHTML = `<span>Showing ${total} of ${total}</span><span>Page 1 / 1</span>`;
      } else {
        const nums = Array.from({ length: pages }, (_, i) => i + 1)
          .map((n) => `<button class="pager-btn ${n === safePage ? "active" : ""}" data-p="${n}">${n}</button>`)
          .join("");
        container.innerHTML = `
          <span>Showing ${start + 1}–${Math.min(start + pageSize, total)} of ${total}</span>
          <div class="pager-controls">
            <button class="pager-btn" data-p="${safePage - 1}" ${safePage === 1 ? "disabled" : ""}>← Prev</button>
            ${nums}
            <button class="pager-btn" data-p="${safePage + 1}" ${safePage === pages ? "disabled" : ""}>Next →</button>
          </div>`;
        container.querySelectorAll(".pager-btn[data-p]").forEach((btn) => {
          btn.addEventListener("click", () => onPage(Number(btn.dataset.p)));
        });
      }
    }
    return slice;
  }

  window.BrownoutEffects = {
    attachRipple,
    highlightLine,
    renderCodeLines,
    mountEditor,
    createPager,
  };

  window.addEventListener("DOMContentLoaded", () => {
    initPhotoRipples();
    initExplodedView();
    initSpatialGallery();
  });
})();
