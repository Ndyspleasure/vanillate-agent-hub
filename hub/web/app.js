"use strict";

const $ = (id) => document.getElementById(id);
const ns = "http://www.w3.org/2000/svg";
const isLocalServer = document.body.dataset.live === "true";

const groups = {
  mint: { color: "#72e2c0", name: "Komponen", icon: "layers" },
  blue: { color: "#8dbbff", name: "Repositori", icon: "repo" },
  amber: { color: "#efc47f", name: "Dokumen", icon: "doc" },
  purple: { color: "#c8a7ed", name: "Portal & CMS", icon: "shield" }
};

const paths = {
  layers: "M3 7l9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5",
  link: "M9 15l6-6 M8 17l-1 1a4 4 0 01-6-6l5-5a4 4 0 016 0 M16 7l1-1a4 4 0 016 6l-5 5a4 4 0 01-6 0",
  doc: "M6 2h8l4 4v16H6z M14 2v5h4 M9 12h6 M9 16h6",
  repo: "M5 4h14v16H6a2 2 0 010-4h13 M8 7h7",
  box: "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10",
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M14 14h7v7h-7z M3 14h7v7H3z",
  shield: "M12 2l8 4v6c0 5.2-3.4 9.8-8 11-4.6-1.2-8-5.8-8-11V6z",
  key: "M15 7a4 4 0 10-3.2 6.4L7 18.2V21h3v-2h2v-2l1.8-1.8A4 4 0 0015 7z",
  form: "M5 3h14a2 2 0 012 2v14a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2z M8 8h8 M8 12h8 M8 16h5"
};

function svg(tag, attrs = {}, content) {
  const item = document.createElementNS(ns, tag);
  Object.entries(attrs).forEach(([k, v]) => item.setAttribute(k, v));
  if (content !== undefined) item.textContent = content;
  return item;
}

function icon(key) {
  const art = svg("svg", {
    viewBox: "0 0 24 24",
    width: 21,
    height: 21,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": 1.6,
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
    "aria-hidden": "true"
  });
  art.append(svg("path", { d: paths[key] || paths.box }));
  return art;
}

document.querySelectorAll("[data-icon]").forEach((el) => el.append(icon(el.dataset.icon)));

function html(tag, value, cls) {
  const el = document.createElement(tag);
  if (value !== undefined) el.textContent = value;
  if (cls) el.className = cls;
  return el;
}

function group(kind) {
  if (/document|specification|form/i.test(kind)) return "amber";
  if (/repo/i.test(kind)) return "blue";
  if (/component|api|worker|service|database/i.test(kind)) return "mint";
  return "purple";
}

const demoEntries = [
  ["api", "Hub API", "component", "hub/api.py", "API mengatur akses proyek, event, dan tinjauan Founder."],
  ["repo", "Repositori Hub", "repository", "github.com/Ndyspleasure/vanillate-agent-hub", "Repositori implementasi dan dokumentasi Hub."],
  ["db", "Database Hub", "database", "hub/schema.sql", "Penyimpanan khusus untuk peta, pekerjaan, dan riwayat."],
  ["brief", "Project Brief", "document", "docs/PROJECT_BRIEF.md", "Arahan proyek dan kewenangan Founder."],
  ["mcp", "MCP Server", "component", "hub/mcp_server.py", "Antarmuka baca untuk klien MCP."],
  ["worker", "Worker Ollama", "component", "hub/worker.py", "Worker lokal mengirim usulan ringkasan untuk ditinjau."],
  ["adr", "Keputusan teknis", "document", "docs/adr/0001-initial-slice.md", "Pertimbangan arsitektur untuk implementasi awal."]
];

const demo = {
  id: "demo",
  name: "Vanillate Agent Hub (Contoh)",
  nodes: demoEntries.map(([id, name, kind, locator, summary]) => ({
    id,
    name,
    kind,
    locator,
    summary,
    source: "docs/ARCHITECTURE.md",
    authority: id === "brief" ? "APPROVED_SPECIFICATION" : "TECHNICAL_OBSERVATION"
  })),
  links: [
    ["api", "repo", "implemented_in"],
    ["api", "db", "uses"],
    ["api", "brief", "documented_by"],
    ["mcp", "api", "calls"],
    ["worker", "api", "calls"],
    ["api", "adr", "documented_by"]
  ].map(([origin, target, kind]) => ({ origin, target, kind, evidence: "brief" }))
};

let offlineMaps = [demo];
let data = demo;
let selection = "api";
let center = "api";
let asList = false;
let signedIn = false;
let revision = 0;
let feed = null;

let portalCatalog = null;
let selectedCategory = "all";
let otpTargetEmail = "";

/* ── Top-level Accessible Tab Switcher (Pusat Admin vs Atlas) ── */
const viewTabs = [$("tab-portals"), $("tab-atlas")];
const viewPanels = {
  "tab-portals": $("panel-portals"),
  "tab-atlas": $("panel-atlas")
};

function activateViewTab(tab, moveFocus = false) {
  for (const item of viewTabs) {
    const active = item === tab;
    item.setAttribute("aria-selected", String(active));
    item.tabIndex = active ? 0 : -1;
    const panel = viewPanels[item.id];
    if (active) {
      panel.removeAttribute("hidden");
    } else {
      panel.setAttribute("hidden", "until-found");
    }
  }
  const isPortals = tab.id === "tab-portals";
  $("crumbCurrent").textContent = isPortals ? "Pusat Admin & Link Login" : "Atlas & Peta Arsitektur";
  document.title = (isPortals ? "Main Hub Admin" : "Atlas Proyek") + " · Vanillate Agent Hub";
  if (moveFocus) tab.focus();
  tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  if (!isPortals) render();
}

viewTabs.forEach((tab, idx) => {
  tab.addEventListener("click", () => activateViewTab(tab, false));
  tab.addEventListener("keydown", (e) => {
    let nextIdx = null;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % viewTabs.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + viewTabs.length) % viewTabs.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = viewTabs.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      activateViewTab(viewTabs[nextIdx], true);
    }
  });
});

Object.entries(viewPanels).forEach(([tabId, panel]) => {
  panel.addEventListener("beforematch", () => {
    const tab = $(tabId);
    if (tab) activateViewTab(tab, false);
  });
});

/* Keyboard shortcut '/' to jump to active search input */
document.addEventListener("keydown", (e) => {
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
  const activeTag = document.activeElement?.tagName;
  if (activeTag === "INPUT" || activeTag === "TEXTAREA" || activeTag === "SELECT") return;
  if ($("hubApp").hidden) return;
  const onPortals = $("tab-portals").getAttribute("aria-selected") === "true";
  const target = onPortals ? $("portalSearch") : (!asList ? null : $("filter"));
  if (target && !target.closest("[hidden]")) {
    e.preventDefault();
    target.focus();
  }
});

/* ── Portal Launcher Rendering ── */
const statusLabels = {
  live: "Live · Aktif",
  local: "Loopback PC",
  staged: "Siap Deploy",
  paused: "Supabase Dijeda"
};

function matchesPortalQuery(item, catLabel, query) {
  if (!query) return true;
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shortcutText = (item.shortcuts || []).map((s) => `${s.label} ${s.url}`).join(" ");
  const hay = `${item.name} ${item.badge} ${item.url} ${item.login_url} ${item.auth} ${item.repo} ${item.summary} ${catLabel} ${shortcutText}`.toLowerCase();
  return terms.every((t) => hay.includes(t));
}

async function copyText(url, btn) {
  try {
    await navigator.clipboard.writeText(url);
    const prev = btn.textContent;
    btn.textContent = "Tersalin ✓";
    $("liveNotice").textContent = "Tautan disalin: " + url;
    setTimeout(() => {
      btn.textContent = prev;
    }, 1800);
  } catch {
    $("liveNotice").textContent = "Gagal menyalin tautan secara otomatis.";
  }
}

function renderPortalStats(categories) {
  const byId = new Map(categories.map((c) => [c.id, c.items.length]));
  const total = categories.reduce((acc, c) => acc + c.items.length, 0);
  $("pTotalCount").textContent = String(total);
  $("pCmsCount").textContent = String(byId.get("cms") || 0);
  $("pLoginCount").textContent = String(byId.get("logins") || 0);
  $("pFormCount").textContent = String(byId.get("forms") || 0);
}

function renderCategoryFilters(categories) {
  const bar = $("categoryFilters");
  bar.replaceChildren();
  const total = categories.reduce((acc, c) => acc + c.items.length, 0);
  const defs = [{ id: "all", label: `Semua (${total})` }, ...categories.map((c) => ({ id: c.id, label: `${c.label} (${c.items.length})` }))];
  for (const def of defs) {
    const btn = html("button", def.label, "cat-btn");
    btn.type = "button";
    btn.setAttribute("aria-pressed", String(selectedCategory === def.id));
    btn.onclick = () => {
      selectedCategory = def.id;
      renderPortals();
    };
    bar.append(btn);
  }
}

function createPortalCard(item) {
  const card = html("article", undefined, "portal-card");

  const top = html("div", undefined, "card-top");
  const pill = html("span", item.badge, `tone-pill tone-${item.tone || "mint"}`);
  const st = html("span", statusLabels[item.status] || item.status, `status-dot status-${item.status || "live"}`);
  top.append(pill, st);

  const title = html("h3", item.name);
  const urlLink = html("a", item.url, "portal-url");
  urlLink.href = item.url;
  urlLink.target = "_blank";
  urlLink.rel = "noopener noreferrer";

  const summary = html("p", item.summary, "portal-summary");

  const meta = html("div", undefined, "portal-meta");
  const authLine = html("div");
  authLine.append(html("strong", "Login: "), document.createTextNode(item.auth));
  meta.append(authLine);

  if (item.repo) {
    const repoLine = html("div");
    repoLine.append(html("strong", "Repo: "));
    const repoA = html("a", item.repo);
    repoA.href = "https://github.com/" + item.repo;
    repoA.target = "_blank";
    repoA.rel = "noopener noreferrer";
    repoLine.append(repoA);
    meta.append(repoLine);
  }

  card.append(top, title, urlLink, summary, meta);

  if (Array.isArray(item.shortcuts) && item.shortcuts.length > 0) {
    const chips = html("div", undefined, "shortcut-list");
    for (const sc of item.shortcuts) {
      const chip = html("a", sc.label.trim(), "shortcut-chip");
      chip.href = sc.url;
      chip.target = "_blank";
      chip.rel = "noopener noreferrer";
      chips.append(chip);
    }
    card.append(chips);
  }

  const actions = html("div", undefined, "card-actions");
  const openBtn = html("a", "Buka ↗", "action-link primary");
  openBtn.href = item.url;
  openBtn.target = "_blank";
  openBtn.rel = "noopener noreferrer";
  openBtn.setAttribute("aria-label", `Buka ${item.name}`);
  actions.append(openBtn);

  if (item.login_url && item.login_url !== item.url) {
    const loginBtn = html("a", "Halaman Login ↗", "action-link");
    loginBtn.href = item.login_url;
    loginBtn.target = "_blank";
    loginBtn.rel = "noopener noreferrer";
    loginBtn.setAttribute("aria-label", `Halaman Login ${item.name}`);
    actions.append(loginBtn);
  }

  const copyBtn = html("button", "Salin Link", "copy-btn");
  copyBtn.type = "button";
  copyBtn.setAttribute("aria-label", `Salin link ${item.name}`);
  copyBtn.onclick = () => copyText(item.url, copyBtn);
  actions.append(copyBtn);

  card.append(actions);
  return card;
}

function renderPortals() {
  const wrap = $("portalSections");
  wrap.replaceChildren();

  if (!portalCatalog || !Array.isArray(portalCatalog.categories)) {
    $("localPortalLock").hidden = !isLocalServer || signedIn;
    $("portalContent").hidden = true;
    return;
  }

  $("localPortalLock").hidden = true;
  $("portalContent").hidden = false;

  const categories = portalCatalog.categories;
  renderPortalStats(categories);
  renderCategoryFilters(categories);

  const query = $("portalSearch").value.trim();
  let shownCount = 0;

  for (const cat of categories) {
    if (selectedCategory !== "all" && selectedCategory !== cat.id) continue;
    const matched = cat.items.filter((item) => matchesPortalQuery(item, cat.label, query));
    if (!matched.length) continue;
    shownCount += matched.length;

    const section = html("section", undefined, "cat-section");
    section.append(html("h2", cat.label), html("p", cat.description, "cat-desc"));

    const grid = html("div", undefined, "portal-grid");
    for (const item of matched) {
      grid.append(createPortalCard(item));
    }
    section.append(grid);
    wrap.append(section);
  }

  if (!shownCount) {
    wrap.append(html("p", "Tidak ada layanan, CMS, form, atau link login yang cocok dengan pencarian tersebut.", "empty-state"));
  }
}

$("portalSearch").addEventListener("input", renderPortals);

/* ── Atlas Graph & Resource Inspector ── */
function connected(id) {
  return data.links.filter((l) => l.origin === id || l.target === id);
}

function selectNode(id) {
  selection = id;
  render();
}

function renderGraph() {
  const graph = $("graph");
  graph.replaceChildren();
  if (!data.nodes.length) {
    graph.setAttribute("viewBox", "0 0 720 320");
    graph.append(svg("text", { x: 30, y: 80, fill: "#a6b8c9" }, "Belum ada sumber daya."));
    return;
  }
  const byId = new Map(data.nodes.map((n) => [n.id, n]));
  if (!byId.has(center)) center = data.nodes[0].id;
  if (!byId.has(selection)) selection = center;

  const neighbors = [...new Set(connected(center).map((l) => (l.origin === center ? l.target : l.origin)))].filter(
    (id) => id !== center && byId.has(id)
  );
  const others = [
    ...neighbors,
    ...data.nodes.map((n) => n.id).filter((id) => id !== center && !neighbors.includes(id))
  ].slice(0, 6);
  const left = others.slice(0, Math.ceil(others.length / 2));
  const right = others.slice(left.length);
  const positions = new Map([[center, [360, 171]]]);
  [left, right].forEach((side, i) =>
    side.forEach((id, k) => positions.set(id, [i ? 596 : 124, 171 + (k - (side.length - 1) / 2) * 105]))
  );

  graph.setAttribute("viewBox", "0 0 720 342");
  const defs = svg("defs");
  const marker = svg("marker", {
    id: "arrow",
    viewBox: "0 0 10 10",
    refX: 9,
    refY: 5,
    markerWidth: 6,
    markerHeight: 6,
    orient: "auto-start-reverse"
  });
  marker.append(svg("path", { d: "M0 0 L10 5 L0 10", fill: "#7892a4" }));
  defs.append(marker);
  graph.append(defs);

  data.links.forEach((l) => {
    const a = positions.get(l.origin);
    const b = positions.get(l.target);
    if (!a || !b) return;
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    let path;
    if (!dx && !dy) path = "M " + a[0] + " " + (a[1] - 24) + " c -50 -47 50 -47 20 0";
    else if (!dx) path = "M " + a[0] + " " + (a[1] + 24 * Math.sign(dy)) + " L " + b[0] + " " + (b[1] - 24 * Math.sign(dy));
    else {
      const x = a[0] + 89 * Math.sign(dx);
      const end = b[0] - 89 * Math.sign(dx);
      const mid = (x + end) / 2;
      path = "M " + x + " " + a[1] + " C " + mid + " " + a[1] + " " + mid + " " + b[1] + " " + end + " " + b[1];
    }
    const line = svg("path", { d: path, class: "edge", "marker-end": "url(#arrow)" });
    line.append(svg("title", {}, l.origin + " · " + l.kind + " · " + l.target));
    graph.append(line);
  });

  positions.forEach(([x, y], id) => {
    const n = byId.get(id);
    const g = groups[group(n.kind)];
    const active = selection === id;
    const v = svg("g", {
      class: "vertex",
      role: "button",
      tabindex: "0",
      "aria-label": n.name,
      "aria-pressed": String(active),
      transform: "translate(" + x + " " + y + ")"
    });
    v.append(
      svg("title", {}, n.name),
      svg("rect", {
        x: -88,
        y: -23,
        width: 176,
        height: 46,
        rx: 9,
        fill: active ? "#193b3b" : "#142334",
        stroke: active ? "#72e2c0" : "#3a5164",
        "stroke-width": active ? 2 : 1.2
      })
    );
    const image = icon(g.icon);
    image.setAttribute("x", -75);
    image.setAttribute("y", -10);
    image.style.color = g.color;
    v.append(image, svg("text", { x: -46, y: 5 }, n.name.length > 15 ? n.name.slice(0, 14) + "…" : n.name));
    v.onclick = () => selectNode(id);
    v.onkeydown = (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        selectNode(id);
        $("detail").scrollIntoView({ block: "nearest" });
      } else if (e.key === " ") {
        e.preventDefault();
      }
    };
    v.onkeyup = (e) => {
      if (e.key === " ") {
        e.preventDefault();
        selectNode(id);
        $("detail").scrollIntoView({ block: "nearest" });
      }
    };
    graph.append(v);
  });
}

function renderDetail() {
  const panel = $("detail");
  panel.replaceChildren();
  const n = data.nodes.find((item) => item.id === selection);
  if (!n) {
    panel.append(html("p", "Belum ada sumber daya untuk ditampilkan."));
    return;
  }
  const key = group(n.kind);
  const title = html("div", undefined, "resource-title");
  const avatar = html("div", undefined, "avatar " + key);
  avatar.append(icon(groups[key].icon));
  title.append(avatar, html("strong", n.name));
  panel.append(title, html("p", n.summary, "summary"));

  const meta = html("dl", undefined, "meta");
  const fields = [
    ["Jenis", n.kind],
    ["Lokasi", n.locator],
    ["Sumber", n.source],
    ["Kewenangan", n.authority]
  ];
  if (n.provider) fields.push(["Penyedia", n.provider]);
  if (n.environment) fields.push(["Lingkungan", n.environment]);
  if (n.observed) {
    fields.push(
      ["Dicatat", new Date(n.observed * 1000).toLocaleString("id-ID")],
      ["Kesegaran", n.changed ? "Perlu ditinjau" : "Sesuai registrasi"]
    );
  }
  for (const [k, v] of fields) {
    const dd = html("dd", v);
    if ((k === "Lokasi" || k === "Sumber") && /^https:\/\//.test(v)) {
      const a = html("a", v);
      a.href = v;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      dd.replaceChildren(a);
    }
    meta.append(html("dt", k), dd);
  }
  panel.append(meta);

  const links = connected(n.id);
  panel.append(html("small", "RELASI (" + links.length + ")"));
  links.forEach((l) => {
    const target = l.origin === n.id ? l.target : l.origin;
    const peer = data.nodes.find((item) => item.id === target);
    const btn = html("button", undefined, "linkrow");
    btn.type = "button";
    btn.append(html("b", peer?.name || target), html("span", l.kind));
    btn.onclick = () => {
      center = target;
      selectNode(target);
    };
    panel.append(btn);
  });
}

function render() {
  $("ncount").textContent = String(data.nodes.length);
  $("lcount").textContent = String(data.links.length);
  $("dcount").textContent = String(data.nodes.filter((n) => /document|specification/i.test(n.kind)).length);
  $("mapTab").setAttribute("aria-pressed", String(!asList));
  $("listTab").setAttribute("aria-pressed", String(asList));
  $("filterWrap").hidden = !asList;
  $("list").hidden = !asList;
  $("plot").hidden = asList;
  if (asList) {
    const list = $("list");
    list.replaceChildren();
    const term = $("filter").value.trim().toLowerCase();
    data.nodes
      .filter((n) => [n.name, n.id, n.summary, n.locator, n.kind].some((v) => String(v || "").toLowerCase().includes(term)))
      .forEach((n) => {
        const btn = html("button", n.name);
        btn.type = "button";
        btn.append(html("span", n.kind));
        btn.onclick = () => {
          selection = center = n.id;
          asList = false;
          render();
        };
        list.append(btn);
      });
    if (!list.childElementCount) list.append(html("p", "Tidak ada sumber daya yang cocok."));
  } else {
    renderGraph();
  }
  renderDetail();
  $("status").textContent =
    !asList && data.nodes.length > 7
      ? "Graf menampilkan maksimal tujuh sumber daya di sekitar fokus aktif. Gunakan tab Daftar untuk mencari semua node."
      : "";
}

function setMap(map) {
  $("filter").value = "";
  data = map || { nodes: [], links: [] };
  const degrees = new Map(data.nodes.map((n) => [n.id, 0]));
  data.links.forEach((l) => {
    if (degrees.has(l.origin)) degrees.set(l.origin, degrees.get(l.origin) + 1);
    if (degrees.has(l.target)) degrees.set(l.target, degrees.get(l.target) + 1);
  });
  center = selection = [...degrees].sort((a, b) => b[1] - a[1])[0]?.[0] || "";
  render();
}

function options(projects) {
  $("projects").replaceChildren(...projects.map((p) => new Option(p.name, p.id)));
}

function closeFeed() {
  if (feed) feed.close();
  feed = null;
}

async function api(path, init = {}) {
  const res = await fetch(path, { cache: "no-store", redirect: "error", ...init });
  if (!res.ok) {
    let msg =
      res.status === 401
        ? "Sesi atau kredensial tidak berlaku."
        : res.status === 403
          ? "Akses ditolak."
          : "Permintaan gagal (" + res.status + ").";
    try {
      const body = await res.json();
      if (body && typeof body.error === "string") msg = body.error;
    } catch {
      /* ignore non-JSON */
    }
    const error = Error(msg);
    error.status = res.status;
    throw error;
  }
  return res.json();
}

function showEvents(events) {
  $("recent").hidden = false;
  $("eventList").replaceChildren(
    ...events.map((e) =>
      html(
        "li",
        new Date(e.observed * 1000).toLocaleString("id-ID") +
          " · " +
          e.resource +
          " · " +
          e.kind +
          " · " +
          e.version.slice(0, 12)
      )
    )
  );
  if (!events.length) $("eventList").append(html("li", "Belum ada event tercatat."));
}

/* ── Computer Availability Probe ── */
let probeSequence = 0;
let lastOnline = null;

async function checkComputer() {
  const sequence = ++probeSequence;
  let state = "unknown";
  if (signedIn) {
    try {
      const response = await fetch("/api/computer-status", {
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(6000)
      });
      if (response.ok) {
        const result = await response.json();
        const expected = isLocalServer ? "vanillate-local-hub" : "vanillate-status";
        if (result.service === expected && ["online", "offline", "unknown"].includes(result.status)) {
          state = result.status;
        }
      } else if (isLocalServer && [502, 503, 504].includes(response.status)) {
        state = "offline";
      }
    } catch (error) {
      if (isLocalServer && (error.name === "TypeError" || error.name === "TimeoutError")) {
        state = "offline";
      }
    }
  }
  if (sequence !== probeSequence) return;
  if (state === "online") lastOnline = new Date();
  const label = {
    online: "Online",
    offline: "Offline · PC Hub tidak terjangkau (Direktori Admin tetap aktif)",
    unknown: "Belum diketahui (Direktori Admin tetap aktif)"
  };
  $("pcState").textContent =
    "Komputer Hub · " +
    label[state] +
    (lastOnline && state !== "online" ? " · terakhir online " + lastOnline.toLocaleTimeString("id-ID") : "");
  $("gitGuide").hidden = state === "online";
}

setInterval(() => {
  if (!document.hidden && signedIn) checkComputer();
}, 30000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && signedIn) checkComputer();
});

/* ── Local FastAPI Hub Flow ── */
function resetLocal() {
  closeFeed();
  revision++;
  signedIn = false;
  portalCatalog = null;
  $("recent").hidden = true;
  options(offlineMaps);
  $("mode").textContent = "Data contoh";
  $("connect").textContent = "Hubungkan Hub";
  setMap(offlineMaps[0]);
  renderPortals();
  activateViewTab($("tab-atlas"), false);
  checkComputer();
}

function openLocalProject() {
  closeFeed();
  const generation = ++revision;
  const id = $("projects").value;
  setMap({ nodes: [], links: [] });
  showEvents([]);
  if (!id) {
    $("mode").textContent = "Belum ada proyek";
    return;
  }
  const base = "/projects/" + encodeURIComponent(id);
  let first = true;
  let sequence = 0;
  feed = new EventSource(base + "/stream");
  feed.onmessage = async () => {
    const seq = ++sequence;
    try {
      const map = await api(base + "/map");
      if (generation !== revision || seq !== sequence) return;
      if (first || !map.nodes.some((n) => n.id === center) || !map.nodes.some((n) => n.id === selection)) setMap(map);
      else {
        data = map;
        render();
      }
      showEvents(map.events);
      first = false;
      $("mode").textContent = "Sinkron langsung";
    } catch (err) {
      if (generation === revision) {
        if (err.status === 401) resetLocal();
        $("status").textContent = err.message;
      }
    }
  };
  feed.addEventListener("expired", () => {
    if (generation === revision) resetLocal();
  });
  feed.onerror = async () => {
    if (generation !== revision) return;
    $("mode").textContent = "Sinkronisasi terputus";
    try {
      await api("/api/computer-status");
    } catch (err) {
      if (err.status === 401 && generation === revision) resetLocal();
    }
  };
}

async function resumeLocal() {
  const generation = revision;
  const [projects, portals] = await Promise.all([api("/projects"), api("/portals")]);
  if (generation !== revision) return;
  signedIn = true;
  portalCatalog = portals;
  renderPortals();
  options(projects);
  $("connect").textContent = "Putuskan";
  $("mode").textContent = "Menyinkronkan";
  activateViewTab($("tab-portals"), false);
  openLocalProject();
  checkComputer();
}

/* ── Hosted Vercel Main Hub Admin Flow (dashboard.vanillate.id) ── */
function setAuthFeedback(errorMsg = "", infoMsg = "") {
  const errEl = $("authError");
  const infoEl = $("authInfo");
  errEl.textContent = errorMsg;
  errEl.hidden = !errorMsg;
  infoEl.textContent = infoMsg;
  infoEl.hidden = !infoMsg;
}

function showHostedGate() {
  signedIn = false;
  portalCatalog = null;
  $("adminBadge").hidden = true;
  $("hostedLogout").hidden = true;
  $("hubApp").hidden = true;
  $("authGate").hidden = false;
}

async function loadHostedHub(user) {
  const bundle = await api("/api/hub-data");
  signedIn = true;
  portalCatalog = bundle.portals;
  offlineMaps = Array.isArray(bundle.atlas) && bundle.atlas.length ? bundle.atlas : [demo];

  const label = (user.display_name || user.username || user.email || "Admin") + " · " + String(user.role || "admin").toUpperCase();
  $("adminBadge").textContent = label;
  $("adminBadge").hidden = false;
  $("hostedLogout").hidden = false;
  $("authGate").hidden = true;
  $("hubApp").hidden = false;

  $("mode").textContent = "Katalog Terverifikasi";
  options(offlineMaps);
  setMap(offlineMaps[0]);
  renderPortals();
  activateViewTab($("tab-portals"), false);
  checkComputer();
}

async function initHosted() {
  try {
    const session = await api("/api/admin-session");
    if (session && session.authenticated && session.user) {
      await loadHostedHub(session.user);
      return;
    }
  } catch {
    /* Not logged in yet */
  }
  showHostedGate();
}

$("switchToOtp").onclick = () => {
  setAuthFeedback();
  $("adminLoginForm").hidden = true;
  $("adminOtpWrap").hidden = false;
  $("otpRequestForm").hidden = false;
  $("otpVerifyForm").hidden = true;
  $("otpEmail").value = $("adminIdentifier").value.includes("@") ? $("adminIdentifier").value.trim() : "";
  $("otpEmail").focus();
};

$("switchToPassword").onclick = () => {
  setAuthFeedback();
  $("adminOtpWrap").hidden = true;
  $("adminLoginForm").hidden = false;
  $("adminIdentifier").focus();
};

$("adminLoginForm").onsubmit = async (e) => {
  e.preventDefault();
  setAuthFeedback();
  const btn = $("adminLoginBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/admin-auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action: "password",
        identifier: $("adminIdentifier").value.trim(),
        password: $("adminPassword").value,
        remember: $("adminRemember").checked
      })
    });
    $("adminPassword").value = "";
    await loadHostedHub(res.user);
  } catch (err) {
    setAuthFeedback(err.message);
  } finally {
    btn.disabled = false;
  }
};

$("otpRequestForm").onsubmit = async (e) => {
  e.preventDefault();
  setAuthFeedback();
  const btn = $("otpSendBtn");
  btn.disabled = true;
  try {
    const email = $("otpEmail").value.trim();
    await api("/api/admin-auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "send-otp", email })
    });
    otpTargetEmail = email;
    $("otpRequestForm").hidden = true;
    $("otpVerifyForm").hidden = false;
    setAuthFeedback("", "Jika email terdaftar sebagai admin CMS, kode sekali pakai telah dikirim.");
    $("otpCode").focus();
  } catch (err) {
    setAuthFeedback(err.message);
  } finally {
    btn.disabled = false;
  }
};

$("otpVerifyForm").onsubmit = async (e) => {
  e.preventDefault();
  setAuthFeedback();
  const btn = $("otpVerifyBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/admin-auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action: "verify-otp",
        email: otpTargetEmail,
        code: $("otpCode").value.trim(),
        remember: $("otpRemember").checked
      })
    });
    $("otpCode").value = "";
    await loadHostedHub(res.user);
  } catch (err) {
    setAuthFeedback(err.message);
  } finally {
    btn.disabled = false;
  }
};

$("hostedLogout").onclick = async () => {
  try {
    await api("/api/admin-auth", { method: "DELETE" });
  } catch {
    /* Clear UI regardless */
  }
  showHostedGate();
};

/* ── Shared Controls & Bootstrap ── */
$("projects").onchange = () => {
  if (isLocalServer && signedIn) openLocalProject();
  else setMap(offlineMaps.find((m) => m.id === $("projects").value) || offlineMaps[0]);
};
$("mapTab").onclick = () => {
  asList = false;
  render();
};
$("listTab").onclick = () => {
  asList = true;
  render();
};
$("filter").oninput = render;

const loginDialog = $("login");
$("connect").hidden = !isLocalServer;
$("connect").onclick = async () => {
  if (signedIn) {
    try {
      await api("/session", { method: "DELETE" });
      resetLocal();
    } catch (err) {
      if (err.status === 401) resetLocal();
      else $("status").textContent = err.message;
    }
    return;
  }
  $("error").textContent = "";
  loginDialog.showModal();
  $("token").focus();
};
$("cancel").onclick = () => loginDialog.close();
loginDialog.onclose = () => {
  loginDialog.returnValue = "";
  $("token").value = "";
};
$("form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("/session?remember=" + $("remember").checked, {
      method: "POST",
      headers: { Authorization: "Bearer " + $("token").value.trim() }
    });
    await resumeLocal();
    loginDialog.close();
  } catch (err) {
    $("error").textContent = err.message;
  }
};

if (isLocalServer) {
  $("hubApp").hidden = false;
  resetLocal();
  resumeLocal().catch((err) => {
    if (err.status !== 401) $("status").textContent = err.message;
  });
} else {
  initHosted();
}
