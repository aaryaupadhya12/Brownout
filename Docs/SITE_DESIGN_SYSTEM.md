# Brownout Web Design System (`MASTER`)

> Extracted and unified using **Taste Skill** (anti-slop editorial discipline) and **UI/UX Pro Max** (accessibility, 8px spatial rhythm, stepped dark-mode luminance, desaturated semantic colors), preserving zero-latency static delivery.

## 1. Selected Direction: Precision Industrial Research Lab
- **Why this fits Brownout:** Brownout is a private (closed until results are published) RLM reward-hacking, red-teaming, and 2D-gradable RL harness. Generic SaaS templates (centered heroes, uniform 3-card feature grids, eyebrow badges above every heading, pure-black neon palettes) undercut scientific credibility. The site instead adopts an **asymmetric Swiss editorial + precision lab instrument** system:
  - **Primary Product Surface (Dark-to-Lighter-Grey Stepped Luminance):** No pure `#000000` (prevents halation) and no neon saturation. Deep slate base (`#0F1116`) lifting smoothly to lighter cool graphite (`#2A2F3B`), with stepped solid surfaces (`#151821` → `#1C202B` → `#242937`).
  - **Editorial Blog Surface (High-Key Studio):** Luminous gallery white-to-silver backdrop (`#FAFBFD` → `#EEF1F6`) with pure-white elevated exhibit cards (`#FFFFFF`) and crisp charcoal ink (`#14171F`).

## 2. Color & Luminance Tokens (UI/UX Pro Max Compliant)
| Role | Dark Surface Token | High-Key Surface Token | Notes |
|---|---|---|---|
| Canvas Base | `#0F1116` → `#2A2F3B` | `#FAFBFD` → `#E9EDF4` | Smooth atmospheric gradient, no `background-attachment: fixed` |
| Surface L1 (Panels/Tables) | `#151821` | `#FFFFFF` | Zero `backdrop-filter` blur overhead |
| Surface L2 (Hover/Elevated) | `#1D212D` | `#F6F8FB` | Distinct luminance step without heavy shadows |
| Primary Ink | `rgba(241, 244, 249, 0.94)` | `#14171F` | Off-white prevents corneal halation on dark |
| Secondary Ink | `rgba(241, 244, 249, 0.64)` | `rgba(20, 23, 31, 0.66)` | Opacity-stepped hierarchy |
| Tertiary Ink | `rgba(241, 244, 249, 0.42)` | `rgba(20, 23, 31, 0.45)` | Indices, gutters, timestamps |
| Primary Accent | `#D4764B` (desaturated copper) | `#B24C21` | Restrained signal accent |
| Semantic OK / Info / Warn / Bad | `#6BC792` / `#74B9DF` / `#D9B25F` / `#DF7E8C` | `#166534` / `#075985` / `#92400E` / `#9F1239` | Desaturated for dark-mode legibility |

## 3. Typography & Anti-Slop Copy Discipline (Taste Skill)
- **Pairings (Zero Network Latency):** Native high-character editorial serif (`Iowan Old Style`, `Palatino Linotype`, `Georgia`) for display headings + geometric UI sans (`Segoe UI Variable`, `Inter`, system-ui) for body + tabular monospace (`Cascadia Code`, `JetBrains Mono`, `Consolas`) for metrics, telemetry, and IDE code windows.
- **Scale & Measure:**
  - Display headings: `1.04`–`1.14` line-height, `-0.02em` tracking, max `18ch`.
  - Body prose: `15px` / `1.65` line-height, `58ch`–`64ch` max measure.
  - Strictly 2–3 weights (`400`, `500`, `600`).
- **Banned Tropes:** No eyebrow badge stacked above every heading; no uniform 3-card feature rows repeated down the page; no em-dash overuse (`—`); no markdown `<pre>` walls for interactive quickstarts.

## 4. Layout Rhythm & Structural Patterns (8px Grid)
- **Spacing scale:** `8, 16, 24, 32, 48, 64, 80px`.
- **Front Page Rhythm (Asymmetric, Zero Card Fatigue):**
  1. **Asymmetric Hero (`1.05fr / 0.95fr`)**: Editorial thesis + interactive **3D Exploded View** (4 architectural planes).
  2. **Hairline Telemetry Strip (No Boxy KPI Cards)**: 4 tabular figures separated by `1px` vertical dividers.
  3. **PyTorch-Style Matrix + Tabbed IDE Code Editor**: `Benchmark × Transport × Workflow` selector driving real line-numbered, syntax-highlighted `run.sh` / `tools.py` / `verifier.py` views.
  4. **Sticky Split Ledger (2-Column Spec)**: Left sticky overview + right numbered hairline rows (`01`–`05`) for the 5 RLM Red-Team & Infra axes.
  5. **Asymmetric Dossier Grid**: Featured `MuSiQue`, `FinQA`, and `HiL-Bench` release slots with clean top status bars.
  6. **Asymmetric Bento Showcase (`1.45fr / 0.85fr`)**: Bitmap-cached **Interactive Photo Ripples** plate paired with a compact live verification trace + editorial findings ledger.

## 5. Accessibility & Low-Latency Engineering Pledges
- **Accessibility:** Skip-to-main link, visible `2px` `:focus-visible` focus rings on every interactive element, `>= 38px–44px` control heights with `>= 8px` spacing, proper `aria-label`/`aria-live`/`role` attributes.
- **Performance:** Zero external font/script requests, zero `backdrop-filter` / `feTurbulence` / `background-attachment: fixed`, bitmap-cached `16×10` photo ripples, 3D neighbor culling in the Spatial Gallery, `⚡ 3D: Full / Lite` toggle, `content-visibility: auto`, lazy dashboard tab rendering, and pagination on every multi-row table.
