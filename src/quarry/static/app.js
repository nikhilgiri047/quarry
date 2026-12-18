/* Quarry dashboard.
   No framework, no build step, no CDN. Everything here is about giving a search engine a
   UI that answers the three questions a demo must answer immediately:
   "did it understand me?", "why is this first?", "what else is in here?". */

(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const state = {
    index: null,
    settings: null,
    indexes: [],
    q: "",
    filter: "",
    facets: [],
    sort: "",
    limit: 20,
    offset: 0,
    total: 0,
    hits: [],
    selected: -1,
    key: localStorage.getItem("quarry.key") || "",
    controller: null,
    suggestController: null,
    latencies: [],
    maxScore: 1,
  };

  class ApiError extends Error {
    constructor(message, payload) {
      super(message);
      this.payload = payload || {};
    }
  }

  // ---------------------------------------------------------------- transport
  async function api(path, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.key) headers["X-Quarry-Key"] = state.key;
    const response = await fetch(path, { ...options, headers });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (response.status === 401) {
      state.key = "";
      localStorage.removeItem("quarry.key");
      openKeyDialog();
      throw new ApiError("Authentication required", data && data.error);
    }
    if (!response.ok) {
      const message = (data && data.error && data.error.message) || response.statusText;
      throw new ApiError(message, (data && data.error) || {});
    }
    return data;
  }

  // ---------------------------------------------------------------- utilities
  const escapeHtml = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));

  const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

  let toastTimer = null;
  function toast(message) {
    const node = $("#toast");
    node.textContent = message;
    node.classList.add("is-shown");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove("is-shown"), 1800);
  }

  function quoteFacetValue(field, value) {
    const numericFields = new Set(["year", "rating", "runtime", "price"]);
    if (numericFields.has(field) && /^-?\d+(\.\d+)?$/.test(value)) return value;
    if (value === "true" || value === "false") return value;
    return JSON.stringify(value);
  }

  function combinedFilter() {
    const parts = [];
    const typed = state.filter.trim();
    if (typed) parts.push(`(${typed})`);
    for (const facet of state.facets) {
      parts.push(`${facet.field} = ${quoteFacetValue(facet.field, facet.value)}`);
    }
    return parts.join(" AND ");
  }

  // ---------------------------------------------------------------- bootstrap
  async function boot() {
    setTheme(localStorage.getItem("quarry.theme") || (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"), false);
    wireEvents();

    try {
      const data = await api("/api/v1/indexes");
      state.indexes = data.results || [];
    } catch (error) {
      if (error instanceof ApiError && error.payload?.code) return; // key dialog is up
    }

    if (!state.indexes.length) {
      $("#resultCount").textContent = "No indexes yet";
      $("#hits").innerHTML = "";
      $("#empty").hidden = false;
      $("#emptyBody").textContent = "Create an index or restart with QUARRY_SEED_DEMO=true.";
      return;
    }

    state.index = state.indexes.some((item) => item.uid === "catalog")
      ? "catalog"
      : state.indexes[0].uid;
    renderIndexPicker();
    await loadIndex(state.index);
  }

  function renderIndexPicker() {
    const select = $("#indexSelect");
    select.innerHTML = state.indexes
      .map((item) => `<option value="${escapeHtml(item.uid)}"${item.uid === state.index ? " selected" : ""}>${escapeHtml(item.uid)}</option>`)
      .join("");
  }

  async function loadIndex(uid) {
    state.index = uid;
    state.offset = 0;
    state.selected = -1;
    try {
      const info = await api(`/api/v1/indexes/${encodeURIComponent(uid)}`);
      state.settings = info.settings;
      const stats = info.stats;
      $("#statDocs").textContent = stats.numberOfDocuments.toLocaleString();
      $("#statTerms").textContent = stats.numberOfTerms.toLocaleString();
      const facetNames = Object.entries(state.settings.fields || {})
        .filter(([, spec]) => spec.facet)
        .map(([name]) => name);
      const example = facetNames.filter((name) => !["year", "rating", "runtime"].includes(name))[0];
      $("#filter").placeholder = example
        ? `${example} = "…" AND year >= 2000`
        : "rating >= 8 AND year BETWEEN 1990 AND 2010";
    } catch (error) {
      toast(error.message);
    }
    await runSearch({ resetOffset: true });
  }

  function facetFields() {
    const fields = state.settings?.fields || {};
    return Object.entries(fields)
      .filter(([, spec]) => spec.facet)
      .sort((a, b) => (b[1].weight || 0) - (a[1].weight || 0))
      .slice(0, 5)
      .map(([name]) => name);
  }

  // ---------------------------------------------------------------- searching
  async function runSearch({ resetOffset = false, keepSelection = false } = {}) {
    if (!state.index) return;
    if (resetOffset) state.offset = 0;
    if (!keepSelection) state.selected = -1;

    state.controller?.abort();
    const controller = new AbortController();
    state.controller = controller;
    showSkeleton();
    // The strata canvas compresses its contour lines for a moment: the page "digs".
    window.dispatchEvent(new CustomEvent("quarry:dig"));

    const payload = {
      q: state.q,
      filter: combinedFilter() || null,
      facets: facetFields(),
      sort: state.sort ? [state.sort] : [],
      limit: state.limit,
      offset: state.offset,
      explain: true,
      attributesToHighlight: ["title", "description", "tagline"],
    };

    try {
      const data = await api(`/api/v1/indexes/${encodeURIComponent(state.index)}/search`, {
        method: "POST",
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      render(data);
    } catch (error) {
      if (error.name === "AbortError") return;
      if (error.payload?.code === "invalid_filter") {
        showFilterError(error.payload.message);
        $("#hits").innerHTML = "";
        return;
      }
      if (error instanceof ApiError && error.payload?.code) return;
      toast(error.message);
    }
  }

  function showFilterError(message) {
    $("#filterError").textContent = message || "";
    $(".filter-row").classList.add("is-invalid");
  }

  function clearFilterError() {
    $("#filterError").textContent = "";
    $(".filter-row").classList.remove("is-invalid");
  }

  function showSkeleton() {
    $("#empty").hidden = true;
    $("#hits").innerHTML = Array.from({ length: 3 })
      .map(() => '<li class="skeleton"><i></i><i></i><i></i></li>')
      .join("");
  }

  function render(data) {
    state.hits = data.hits || [];
    state.total = data.total || 0;
    state.maxScore = state.hits.reduce((max, hit) => Math.max(max, hit.rankingScore || 0), 0) || 1;
    state.latencies.push(data.processingTimeMs || 0);
    if (state.latencies.length > 20) state.latencies.shift();

    clearFilterError();
    renderCount(data);
    renderHits(data);
    renderFacets(data.facets || {}, data.facetStats || {});
    renderChips();
    renderPager();
    renderInspector();
    renderLatency(data.processingTimeMs || 0);
    renderSuggestions(data.expansions || {});
    renderStats(data);
  }

  function renderLatency(ms) {
    const node = $("#latency");
    node.textContent = `${ms.toFixed(ms < 10 ? 2 : 1)} ms`;
    node.classList.toggle("is-fast", ms < 5);
    const average = state.latencies.reduce((a, b) => a + b, 0) / (state.latencies.length || 1);
    $("#statLatency").textContent = average.toFixed(1);
  }

  function renderCount(data) {
    const from = state.total ? state.offset + 1 : 0;
    const to = Math.min(state.offset + state.hits.length, state.total);
    const query = state.q ? ` for <strong>${escapeHtml(state.q)}</strong>` : "";
    $("#resultCount").innerHTML = `<strong>${state.total.toLocaleString()}</strong> result${state.total === 1 ? "" : "s"}${query} · showing ${from}–${to}`;
  }

  function renderHits(data) {
    const list = $("#hits");
    if (!state.hits.length) {
      list.innerHTML = "";
      $("#empty").hidden = false;
      $("#emptyBody").textContent = state.q
        ? "Try a shorter word — or one with a typo, we will still find it."
        : "This index is empty. Add documents through the API or the CLI.";
      return;
    }
    $("#empty").hidden = true;
    list.innerHTML = state.hits.map((hit, index) => hitMarkup(hit, index)).join("");

    $$(".hit", list).forEach((node) => {
      node.addEventListener("click", () => selectHit(Number(node.dataset.index)));
    });
    // Animate the score bars after insertion so the fill is visible.
    requestAnimationFrame(() => {
      $$(".score-fill", list).forEach((bar) => {
        bar.style.width = bar.dataset.width || "0%";
      });
    });
  }

  function hitMarkup(hit, index) {
    const doc = hit.document || {};
    const formatted = hit.formatted || {};
    const title = formatted.title || escapeHtml(doc.title || hit.primaryKey);
    const snippet = formatted.description || formatted.tagline ||
      escapeHtml((doc.description || doc.tagline || "").slice(0, 220));
    const genre = Array.isArray(doc.genre) ? doc.genre : doc.genre ? [doc.genre] : [];
    const meta = [
      doc.year ? `<span>${doc.year}</span>` : "",
      doc.director ? `<span>${escapeHtml(doc.director)}</span>` : "",
      doc.language ? `<span>${escapeHtml(doc.language)}</span>` : "",
      isNumber(doc.rating) ? `<span>★ ${doc.rating.toFixed(1)}</span>` : "",
      doc.runtime ? `<span>${doc.runtime} min</span>` : "",
    ].filter(Boolean).join('<i class="dot"></i>');

    const matchTags = (hit.matches || [])
      .filter((match) => match.distance > 0 || match.prefix)
      .slice(0, 3)
      .map((match) =>
        match.distance > 0
          ? `<span class="tag typo">${escapeHtml(match.term)} → ${escapeHtml(match.matchedTerm)}</span>`
          : `<span class="tag prefix">${escapeHtml(match.term)}…</span>`,
      )
      .join("");

    const genreTags = genre.slice(0, 3).map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("");
    const width = Math.max(6, Math.round(((hit.rankingScore || 0) / state.maxScore) * 100));

    return `
      <li class="hit" data-index="${index}" tabindex="0" style="--i:${index}">
        <div class="hit-rank">${String(state.offset + index + 1).padStart(2, "0")}</div>
        <div>
          <h3 class="hit-title">${title}</h3>
          <div class="hit-meta">${meta || `<span>${escapeHtml(hit.primaryKey)}</span>`}</div>
          <p class="hit-snippet">${snippet}</p>
          <div class="hit-foot">
            ${genreTags}${matchTags}
            ${state.q || state.filter || state.facets.length ? `<span class="score" title="BM25F ranking score">
              score ${(hit.rankingScore || 0).toFixed(3)}
              <span class="score-track"><span class="score-fill" data-width="${width}%"></span></span>
            </span>` : ""}
          </div>
        </div>
      </li>`;
  }

  function renderFacets(facets, stats) {
    const container = $("#facets");
    const names = Object.keys(facets);
    if (!names.length) {
      container.innerHTML = "";
      return;
    }
    container.innerHTML = names.map((name) => {
      const values = Object.entries(facets[name]);
      const max = values.reduce((peak, [, count]) => Math.max(peak, count), 1);
      const active = state.facets.find((item) => item.field === name);
      const options = values.slice(0, 8).map(([value, count]) => {
        const on = state.facets.some((item) => item.field === name && item.value === value);
        return `
          <button class="facet-option${on ? " is-on" : ""}" type="button"
                  data-field="${escapeHtml(name)}" data-value="${escapeHtml(value)}" aria-pressed="${on}">
            <span class="label">${escapeHtml(value)}</span>
            <span class="n">${count}</span>
            <span class="facet-bar"><i style="width:${Math.round((count / max) * 100)}%"></i></span>
          </button>`;
      }).join("");
      const stat = stats[name];
      // Only numeric facets have a meaningful caption; a distinct-value count next to
      // the field name reads like a result count and confuses people.
      const caption = stat ? `<span>${stat.min}–${stat.max}</span>` : "";
      return `
        <div class="facet-group">
          <p class="facet-title">${escapeHtml(name)} ${active ? "· filtered" : ""} ${caption}</p>
          ${options}
        </div>`;
    }).join("");

    $$(".facet-option", container).forEach((button) => {
      button.addEventListener("click", () => toggleFacet(button.dataset.field, button.dataset.value));
    });
  }

  function toggleFacet(field, value) {
    const index = state.facets.findIndex((item) => item.field === field && item.value === value);
    if (index >= 0) state.facets.splice(index, 1);
    else state.facets.push({ field, value });
    runSearch({ resetOffset: true, keepSelection: true });
  }

  function renderChips() {
    const container = $("#activeFilters");
    if (!state.facets.length) {
      container.innerHTML = "";
      return;
    }
    container.innerHTML = state.facets.map((facet, index) => `
      <span class="chip">
        ${escapeHtml(facet.field)}: ${escapeHtml(facet.value)}
        <button type="button" data-chip="${index}" aria-label="Remove filter">✕</button>
      </span>`).join("");
    $$("[data-chip]", container).forEach((button) => {
      button.addEventListener("click", () => {
        state.facets.splice(Number(button.dataset.chip), 1);
        runSearch({ resetOffset: true, keepSelection: true });
      });
    });
  }

  function renderSuggestions(expansions) {
    const container = $("#suggestions");
    const entries = Object.entries(expansions).slice(0, 3);
    if (!entries.length) {
      container.innerHTML = "";
      return;
    }
    container.innerHTML = entries.map(([term, options]) => {
      const best = options[0];
      const label = best.prefix ? `“${escapeHtml(best.term)}…”` : `“${escapeHtml(best.term)}”`;
      const kind = best.distance > 0 ? "did you mean" : "matching";
      return `<button class="suggestion" type="button" data-suggest="${escapeHtml(best.term)}">
        ${kind} <b>${label}</b></button>`;
    }).join("");
    $$("[data-suggest]", container).forEach((button) => {
      button.addEventListener("click", () => {
        $("#q").value = button.dataset.suggest;
        state.q = button.dataset.suggest;
        runSearch({ resetOffset: true });
      });
    });
  }

  function renderPager() {
    const pager = $("#pager");
    const pages = Math.ceil(state.total / state.limit);
    if (pages <= 1) {
      pager.innerHTML = "";
      return;
    }
    const current = Math.floor(state.offset / state.limit);
    const buttons = [];
    if (current > 0) buttons.push(`<button class="sort-btn" data-page="${current - 1}">← prev</button>`);
    buttons.push(`<span class="sort-btn is-active">${current + 1} / ${pages}</span>`);
    if (current + 1 < pages) buttons.push(`<button class="sort-btn" data-page="${current + 1}">next →</button>`);
    pager.innerHTML = buttons.join("");
    $$("[data-page]", pager).forEach((button) => {
      button.addEventListener("click", () => {
        state.offset = Number(button.dataset.page) * state.limit;
        state.selected = -1;
        runSearch();
        window.scrollTo({ top: $(".workspace").offsetTop - 90, behavior: "smooth" });
      });
    });
  }

  function renderStats(data) {
    const latencies = state.latencies;
    if (!latencies.length) return;
    $("#statLatency").textContent = (latencies.reduce((a, b) => a + b, 0) / latencies.length).toFixed(1);
  }

  // ---------------------------------------------------------------- inspector
  function selectHit(index) {
    state.selected = index;
    $$(".hit").forEach((node, position) => node.classList.toggle("is-selected", position === index));
    renderInspector();
  }

  function renderInspector() {
    const empty = $("#inspectorEmpty");
    const body = $("#inspectorBody");
    const hit = state.hits[state.selected];
    if (!hit) {
      empty.hidden = false;
      body.hidden = true;
      return;
    }
    empty.hidden = true;
    body.hidden = false;
    const doc = hit.document || {};
    const explain = hit.explain || {};
    const contributions = explain.contributions || [];
    const maxContribution = contributions.reduce((max, item) => Math.max(max, item.score), 0) || 1;

    const rules = [
      ["typo penalty", explain.typos ?? 0],
      ["matched words", `${explain.matchedWords ?? 0}`],
      ["proximity", explain.proximity ?? 0],
      ["attribute rank", explain.attributeRank ?? 0],
      ["exact matches", explain.exactMatches ?? 0],
      ["BM25F score", (explain.score ?? hit.rankingScore ?? 0).toFixed(4)],
    ];

    body.innerHTML = `
      <p class="eyebrow">ranking explanation</p>
      <h2>${escapeHtml(doc.title || hit.primaryKey)}</h2>
      <p class="doc-id">${escapeHtml(hit.primaryKey)}</p>
      <ul class="rules">
        ${rules.map(([label, value]) => `<li><span>${label}</span><b>${escapeHtml(value)}</b></li>`).join("")}
      </ul>
      <div class="contrib">
        ${contributions.map((item) => {
          const width = Math.max(4, Math.round((item.score / maxContribution) * 100));
          return `
            <div class="contrib-row${item.distance > 0 ? " is-typo" : ""}">
              <div class="contrib-head">
                <span>${escapeHtml(item.queryTerm)} → ${escapeHtml(item.matchedTerm)}</span>
                <span>${item.score.toFixed(3)}</span>
              </div>
              <div class="contrib-track"><i style="width:${width}%"></i></div>
            </div>`;
        }).join("") || '<p class="muted small">No term contributions (browse mode).</p>'}
      </div>
      <div class="inspector-actions">
        <button class="ghost-btn small" id="copyCurl" type="button">copy as cURL</button>
        <button class="ghost-btn small" id="copyJson" type="button">copy JSON</button>
      </div>`;

    $("#copyCurl").addEventListener("click", () => {
      const payload = {
        q: state.q,
        filter: combinedFilter() || null,
        facets: facetFields(),
        limit: state.limit,
        offset: state.offset,
        explain: true,
      };
      const curl = `curl -s ${location.origin}/api/v1/indexes/${state.index}/search \\
  -H 'Content-Type: application/json' ${state.key ? `\\\n  -H 'X-Quarry-Key: $QUARRY_KEY' ` : ""}\\
  -d '${JSON.stringify(payload)}'`;
      copy(curl, "cURL copied");
    });
    $("#copyJson").addEventListener("click", () => {
      copy(JSON.stringify(hit, null, 2), "Result JSON copied");
    });
  }

  async function copy(text, message) {
    try {
      await navigator.clipboard.writeText(text);
      toast(message);
    } catch {
      toast("Clipboard blocked by the browser");
    }
  }

  // ---------------------------------------------------------------- key dialog
  function openKeyDialog() {
    const dialog = $("#keyDialog");
    $("#keyError").textContent = "";
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }

  // ---------------------------------------------------------------- theme
  function setTheme(theme, persist = true) {
    const apply = () => {
      document.documentElement.dataset.theme = theme;
      if (persist) localStorage.setItem("quarry.theme", theme);
    };
    // A cross-fade between themes instead of a hard flip, where the browser can do it.
    if (persist && typeof document.startViewTransition === "function") {
      document.startViewTransition(apply);
      return;
    }
    apply();
  }

  // ---------------------------------------------------------------- events
  function wireEvents() {
    const input = $("#q");
    let debounce = null;

    input.addEventListener("input", () => {
      state.q = input.value;
      $("#clearBtn").hidden = !input.value;
      clearTimeout(debounce);
      debounce = setTimeout(() => runSearch({ resetOffset: true }), 140);
    });

    $("#searchForm").addEventListener("submit", (event) => {
      event.preventDefault();
      clearTimeout(debounce);
      runSearch({ resetOffset: true });
    });

    $("#clearBtn").addEventListener("click", () => {
      input.value = "";
      state.q = "";
      $("#clearBtn").hidden = true;
      input.focus();
      runSearch({ resetOffset: true });
    });

    let filterTimer = null;
    $("#filter").addEventListener("input", (event) => {
      state.filter = event.target.value;
      clearTimeout(filterTimer);
      filterTimer = setTimeout(() => runSearch({ resetOffset: true, keepSelection: true }), 320);
    });

    $("#filterHelp").addEventListener("click", () => {
      const pop = $("#filterHelpPop");
      pop.hidden = !pop.hidden;
    });

    $("#keyBtn").addEventListener("click", openKeyDialog);

    $("#keyForm").addEventListener("submit", (event) => {
      const submitter = event.submitter;
      if (submitter && submitter.value === "cancel") return;
      event.preventDefault();
      const value = $("#keyInput").value.trim();
      if (!value) {
        $("#keyError").textContent = "Paste a key first.";
        return;
      }
      state.key = value;
      localStorage.setItem("quarry.key", value);
      const dialog = $("#keyDialog");
      if (dialog.open) dialog.close();
      boot();
    });

    $("#indexSelect").addEventListener("change", (event) => {
      loadIndex(event.target.value);
    });

    $$("#sortControls .sort-btn").forEach((button) => {
      button.addEventListener("click", () => {
        state.sort = button.dataset.sort;
        $$("#sortControls .sort-btn").forEach((node) => node.classList.toggle("is-active", node === button));
        runSearch({ resetOffset: true, keepSelection: true });
      });
    });

    $("#themeToggle").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      setTheme(next);
    });

    document.addEventListener("keydown", (event) => {
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
      if (event.key === "/" && !typing) {
        event.preventDefault();
        input.focus();
        input.select();
        return;
      }
      if (event.key === "Escape") {
        $("#filterHelpPop").hidden = true;
        if (state.selected >= 0) {
          state.selected = -1;
          $$(".hit").forEach((node) => node.classList.remove("is-selected"));
          renderInspector();
        }
        return;
      }
      if ((event.key === "ArrowDown" || event.key === "ArrowUp") && state.hits.length) {
        if (document.activeElement === input && event.key === "ArrowUp") return;
        event.preventDefault();
        const delta = event.key === "ArrowDown" ? 1 : -1;
        const next = Math.min(state.hits.length - 1, Math.max(0, state.selected + delta));
        selectHit(next);
        const node = $$(".hit")[next];
        node?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    });
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
