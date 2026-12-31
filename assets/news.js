/* THE DAILY LIM — frontend. Reads news/data/*.json (static; written by the
   GitHub Actions collector). No build step, no dependencies. */
(() => {
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let data = null, section = "daily", showBm = false;
  const bm = new Set(JSON.parse(localStorage.getItem("dailylim.bm") || "[]"));

  const themePref = localStorage.getItem("dailylim.theme") || "dark";
  document.documentElement.dataset.theme = themePref;
  $("#theme").onclick = () => {
    const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    localStorage.setItem("dailylim.theme", t);
  };

  const fmtDate = iso => new Date(iso).toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
  const fmtAgo = iso => {
    const h = (Date.now() - new Date(iso)) / 3.6e6;
    return h < 1 ? `${Math.max(1, Math.round(h * 60))} min ago` : h < 40 ? `${Math.round(h)} h ago` : new Date(iso).toLocaleDateString();
  };
  const saveBm = () => { localStorage.setItem("dailylim.bm", JSON.stringify([...bm])); $("#bm-count").textContent = bm.size; };

  async function loadArchiveIndex() {
    try {
      const dates = await (await fetch("data/archive-index.json")).json();
      const sel = $("#f-date");
      dates.slice(0, 30).forEach(d => sel.insertAdjacentHTML("beforeend", `<option value="${d}">${d}</option>`));
    } catch (e) { /* archive optional */ }
  }

  async function load() {
    const day = $("#f-date").value;
    const url = day ? `data/archive/${day}.json` : "data/latest.json";
    const r = await fetch(url);
    if (!r.ok) return;
    data = await r.json();
    render();
  }

  function articles() {
    let arts = data.sections[section] || [];
    if (showBm) arts = arts.filter(a => bm.has(a.id));
    const q = $("#search").value.trim().toLowerCase();
    if (q) arts = arts.filter(a => (a.title + " " + a.summary + " " + (a.takeaways || []).join(" ")).toLowerCase().includes(q));
    const tag = $("#f-tag").value; if (tag) arts = arts.filter(a => (a.tags || []).includes(tag));
    const src = $("#f-src").value; if (src) arts = arts.filter(a => a.source === src);
    return arts;
  }

  function populateFilters() {
    const arts = data.sections[section] || [];
    const tags = [...new Set(arts.flatMap(a => a.tags || []))].sort();
    const srcs = [...new Set(arts.map(a => a.source))].sort();
    $("#f-tag").innerHTML = '<option value="">All topics</option>' + tags.map(t => `<option>${esc(t)}</option>`).join("");
    $("#f-src").innerHTML = '<option value="">All publishers</option>' + srcs.map(s => `<option>${esc(s)}</option>`).join("");
  }

  function card(a, i) {
    const on = bm.has(a.id) ? " on" : "";
    const img = a.image && /^https?:/.test(a.image) ? `<img src="${esc(a.image)}" alt="" loading="lazy" onerror="this.remove()">` : "";
    const why = a.why_matters ? `<div class="why">${esc(a.why_matters)}</div>` : "";
    const also = (a.also_from || []).length
      ? `<div class="also">also covered by: ${a.also_from.map(s => `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.source)}</a>`).join(", ")}</div>` : "";
    return `<div class="card" data-id="${esc(a.id)}">
      <button class="bm${on}" title="Bookmark" data-bm="${esc(a.id)}">★</button>
      <div class="kicker">${esc((a.tags || [])[0] || a.source)}</div>
      <h3 data-open="${esc(a.id)}">${esc(a.title)}</h3>
      <div class="meta">${esc(a.source)} · ${fmtAgo(a.published)}<span class="rt">${a.reading_time || 1} min</span></div>
      ${img}<p class="summary">${esc(a.summary)}</p>${why}${also}
      <a class="readmore" href="${esc(a.url)}" target="_blank" rel="noopener">Read at ${esc(a.source)} →</a>
    </div>`;
  }

  function modelPanel() {
    if (section !== "local" || !data.model_tracker?.length) return "";
    const rows = data.model_tracker.map(id => {
      const a = (data.sections.local || []).find(x => x.id === id);
      if (!a) return "";
      return `<tr><td><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a></td>
        <td>${esc(a.source)}</td><td>${fmtAgo(a.published)}</td><td>${esc((a.summary || "").slice(0, 140))}…</td></tr>`;
    }).join("");
    return `<div class="models-panel"><h2>Release tracker</h2>
      <table class="models"><thead><tr><th>Release</th><th>Source</th><th>When</th><th>Notes</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function render() {
    $("#dateline").textContent = fmtDate(data.updated_utc) + " · edition " + data.day;
    $("#updated").textContent = "Last update: " + new Date(data.updated_utc).toLocaleString();
    $("#briefing").hidden = !data.briefing?.top?.length;
    $("#briefing-list").innerHTML = (data.briefing?.top || []).map(t => `<li>${esc(t)}</li>`).join("");
    $("#trending").innerHTML = (data.trending || []).map(t => `<button class="chip" data-topic="${esc(t)}">${esc(t)}</button>`).join("");
    $("#top-list").innerHTML = articles().slice(0, 6).map(a => `<li>${esc(a.title)}</li>`).join("");
    populateFilters();
    const arts = articles();
    const feat = arts[0], rest = arts.slice(1);
    if (feat) {
      $("#featured").hidden = false;
      const img = feat.image && /^https?:/.test(feat.image) ? `<img src="${esc(feat.image)}" alt="" onerror="this.remove()">` : "";
      $("#featured").innerHTML = `<div class="kicker">Featured · ${esc(feat.source)}</div>
        <h2 data-open="${esc(feat.id)}">${esc(feat.title)}</h2>
        <div class="meta">${fmtAgo(feat.published)} · ${feat.reading_time || 1} min read</div>${img}
        <p class="summary">${esc(feat.summary)}</p>
        <a class="readmore" href="${esc(feat.url)}" target="_blank" rel="noopener">Read original →</a>`;
    } else {
      $("#featured").hidden = true;
    }
    $("#grid").innerHTML = modelPanel() + (rest.map(card).join("") || (arts.length ? "" : '<div class="empty">Nothing matches.</div>'));
    if (showBm && !arts.length) $("#grid").innerHTML = '<div class="empty">No bookmarks in this section.</div>';
  }

  function openStory(id) {
    const a = (data.sections[section] || []).find(x => x.id === id);
    if (!a) return;
    const img = a.image && /^https?:/.test(a.image) ? `<img src="${esc(a.image)}" alt="">` : "";
    const tk = (a.takeaways || []).length ? `<h4>Key takeaways</h4><ul>${a.takeaways.map(t => `<li>${esc(t)}</li>`).join("")}</ul>` : "";
    const why = a.why_matters ? `<h4>Why it matters</h4><p class="summary">${esc(a.why_matters)}</p>` : "";
    const also = (a.also_from || []).length ? `<h4>Other sources</h4><ul>${a.also_from.map(s => `<li><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.source)}</a></li>`).join("")}</ul>` : "";
    $("#story-body").innerHTML = `<div class="kicker">${esc(a.source)} · ${fmtAgo(a.published)} · ${a.reading_time || 1} min read</div>
      <h2>${esc(a.title)}</h2>${img}<p class="summary">${esc(a.summary)}</p>${tk}${why}${also}
      <p style="margin-top:16px"><a class="readmore" href="${esc(a.url)}" target="_blank" rel="noopener">Read original at ${esc(a.source)} →</a></p>`;
    $("#overlay").hidden = false;
  }

  document.addEventListener("click", e => {
    const bmv = e.target.closest("[data-bm]");
    if (bmv) { const id = bmv.dataset.bm; bm.has(id) ? bm.delete(id) : bm.add(id); saveBm(); render(); return; }
    const op = e.target.closest("[data-open]");
    if (op) { openStory(op.dataset.open); return; }
    const tp = e.target.closest("[data-topic]");
    if (tp) { $("#search").value = tp.dataset.topic; render(); return; }
    if (e.target.id === "overlay" || e.target.id === "story-close") { $("#overlay").hidden = true; return; }
    const tab = e.target.closest(".tab");
    if (tab) {
      document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t === tab));
      section = tab.dataset.section; showBm = false; render();
    }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") $("#overlay").hidden = true; });

  $("#search").addEventListener("input", render);
  $("#f-tag").addEventListener("change", render);
  $("#f-src").addEventListener("change", render);
  $("#f-date").addEventListener("change", load);
  $("#bookmarks-btn").onclick = () => { showBm = !showBm; $("#bookmarks-btn").classList.toggle("active", showBm); render(); };

  saveBm();
  loadArchiveIndex().then(load);
})();
