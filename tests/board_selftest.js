// Runs inside the board page when the server is started with --selftest (see tests/board_ui_test.py).
// It drags cards the way a browser does: dragstart, dragenter, dragover, and a drop only if dragover
// was accepted (preventDefault), then checks the ledger through the page. Writes JSON into
// <pre id="selftest-result"> for the test to read from the dumped DOM.
(async () => {
  const results = [];
  const check = (name, pass, detail = "") => results.push({name, pass: !!pass, detail: String(detail)});
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = (s, el = document) => el.querySelector(s);
  const col = (lane, c) => q(`.col[data-lane="${lane}"][data-col="${c}"]`);
  const card = key => q(`.card[data-key="${key}"]`);
  const dlg = q("#dlg");

  function drag(src, target, y) {
    const dt = new DataTransfer();
    const r = target.getBoundingClientRect();
    const opts = {bubbles: true, cancelable: true, dataTransfer: dt, clientX: r.left + 10,
                  clientY: y === undefined ? r.bottom - 4 : y};
    src.dispatchEvent(new DragEvent("dragstart", opts));
    target.dispatchEvent(new DragEvent("dragenter", opts));
    const over = new DragEvent("dragover", opts);
    target.dispatchEvent(over);
    const accepted = over.defaultPrevented;
    if (accepted) target.dispatchEvent(new DragEvent("drop", opts));     // a browser drops only when accepted
    src.dispatchEvent(new DragEvent("dragend", opts));
    return accepted;
  }
  // Every POST the page sends is captured, so a test step can wait for exactly that request and its job.
  const posts = [];
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    const p = realFetch(url, opts);
    if (opts && opts.method === "POST") posts.push(p.then(r => r.clone().json()));
    return p;
  };
  async function submit(values = {}) {
    for (const [name, v] of Object.entries(values)) {
      const el = q(`[name="${name}"]`, dlg);
      if (!el) throw new Error(`no field ${name} in dialog: ${dlg.innerHTML.slice(0, 600)}`);
      if (el.type === "checkbox") el.checked = v; else el.value = v;
    }
    const sent = posts.length;
    const closed = new Promise(r => dlg.addEventListener("close", r, {once: true}));
    dlg.close("ok");
    await closed;                                  // the page's own close handler has sent its POST by now
    if (posts.length === sent) throw new Error("the dialog sent no request");
    const reply = await posts[posts.length - 1];
    const outcomes = [];
    if (reply.job) outcomes.push(await (await realFetch(`/api/job/${reply.job}?wait=1`)).json());
    else if (reply.error) outcomes.push({status: "refused", log: reply.error});
    await BOARD.load();
    return outcomes;
  }

  try {
    await ready;
    check("three swimlanes render", document.querySelectorAll(".lane").length === 3);
    const research = BOARD.state.research.map(r => r.slug).sort();
    check("fixture research threads loaded", research.join(",") === "alpha,beta,gamma", research);
    const keyOf = slug => [...document.querySelectorAll('.card[data-key^="RES-"]')]
      .map(c => c.dataset.key).find(k => BOARD.issue(k).id === slug);
    const alpha = keyOf("alpha");

    // 1. drag to an allowed column: dialog, then a ledger update
    check("research card is draggable", card(alpha).getAttribute("draggable") === "true");
    check("Done accepts a research card", drag(card(alpha), col("research", "done")));
    check("drop opens the transition dialog", dlg.open, q("h3", dlg) && q("h3", dlg).textContent);
    let jobs = await submit({note: "moved by selftest"});
    check("move job succeeded", jobs.length && jobs.every(j => j.status === "ok"), jobs.map(j => j.log).join(" | "));
    check("ledger says alpha is done", BOARD.issue(alpha).col === "done", BOARD.issue(alpha).col);
    check("card sits in the Done column", col("research", "done").contains(card(alpha)));

    // 2. drops that must be refused (no dialog, nothing recorded)
    const entries = BOARD.state.chain.entries;
    const env = q('.card[data-key^="ENV-"]');
    check("env card cannot go to 'Changed since check'", !drag(env, col("envs", "changed")) && !dlg.open);
    const planned = q('.card[data-key="REL-0.9.0"]');
    check("planned release cannot drop into research", !drag(planned, col("research", "open")) && !dlg.open);
    check("planned release cannot drop on Planned's neighbour lane", !drag(planned, col("envs", "checked")) && !dlg.open);
    check("released card is not draggable", !q('.col[data-col="released"] .card[draggable="true"]'));

    // 3. cancel records nothing
    check("Dropped accepts", drag(card(alpha), col("research", "dropped")) && dlg.open);
    dlg.close("cancel");
    await sleep(100);
    await BOARD.load();
    check("cancel records nothing", BOARD.state.chain.entries === entries && BOARD.issue(alpha).col === "done");

    // 4. the Move menu in the issue panel does the same as a drag
    card(alpha).click();
    check("issue panel opens on click", q("#panel").classList.contains("open"));
    const sel = q("#panel select");
    sel.value = "dropped";
    sel.dispatchEvent(new Event("change"));
    check("Move menu opens the dialog", dlg.open);
    jobs = await submit({note: "dropped via menu"});
    check("menu move recorded", BOARD.issue(alpha).col === "dropped", BOARD.issue(alpha).col);

    // 5. promoted asks for the release it went into
    check("Promoted accepts", drag(card(alpha), col("research", "promoted")));
    check("promotion asks for a fix version", dlg.open && q('select[name="into"]', dlg));
    jobs = await submit({into: "0.9.0", note: "ships in 0.9.0"});
    const a = BOARD.state.research.find(r => r.slug === "alpha");
    check("promoted into 0.9.0", a.status === "promoted" && a.into === "0.9.0",
          `${a.status} ${a.into} | jobs: ${jobs.map(j => j.status + " " + j.log).join(" | ")} | banner: ${q("#err").textContent}`);

    // 6. reorder inside a column is saved
    const beta = keyOf("beta"), gamma = keyOf("gamma");
    const top = card(beta).getBoundingClientRect().top + 2;
    const sentBefore = posts.length;
    check("same column accepts a reorder", drag(card(gamma), col("research", "open"), top));
    check("reorder is sent to the server", posts.length === sentBefore + 1);
    await posts[posts.length - 1];
    await BOARD.load();
    const order = [...col("research", "open").querySelectorAll(".card")].map(c => BOARD.issue(c.dataset.key).id);
    check("reorder persisted", order.join(",") === "gamma,beta", order);

    // 7. search filters cards
    const qi = q("#q");
    qi.value = "no-such-card"; qi.dispatchEvent(new Event("input"));
    check("search hides non-matching cards", document.querySelectorAll(".card").length === 0);
    qi.value = "beta"; qi.dispatchEvent(new Event("input"));
    check("search finds by slug", document.querySelectorAll(".card").length === 1);
    qi.value = ""; qi.dispatchEvent(new Event("input"));

    check("ledger chain still intact", BOARD.state.chain.ok, BOARD.state.chain.problems);
  } catch (e) {
    check("selftest crashed", false, e && e.stack || e);
  }
  const pre = document.createElement("pre");
  pre.id = "selftest-result";
  pre.textContent = JSON.stringify(results);
  document.body.append(pre);
  document.title = "SELFTEST DONE";
})();
