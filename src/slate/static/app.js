// Addresses, all under BASE: /p/<project>, /p/<project>/backlog,
// /p/<project>/activity (all projects), /p/<project>/idea/<name>/<kind>
const BASE = "/slate";
const KINDS = ["notes", "research", "spec", "plan"];
const FIRST_SHOWN = ["spec", "notes", "research", "plan"];
const FINISHED = new Set(["done", "dropped"]);
const BUILDING = new Set(["approved", "in progress"]);   // where progress on the checks matters
const INBOX = "Inbox";
const REFRESH_MS = 5000;

const $ = (id) => document.getElementById(id);
const main = $("main");
let board = null;      // the last /api/board answer
let boardText = "";    // the same as text, to see whether anything changed
let activity = null;   // the last /api/activity answer: {days, text, entries, more}
let found = { q: "" };  // the last search: {q, project, hits}
let doc = null;        // the document on screen: {key, modified, ...}
let path = "";         // the address on screen
let shown = 0;         // counts navigations, so a slow answer can't overwrite a newer page

// Text always goes in as text; only HTML rendered by the server uses `html`.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === false) continue;
    if (key === "html") node.innerHTML = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}

const memory = {};   // for a browser that doesn't keep anything
const remember = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem("slate." + key)) ?? memory[key] ?? fallback; }
    catch { return memory[key] ?? fallback; }
  },
  set(key, value) {
    memory[key] = value;
    try { localStorage.setItem("slate." + key, JSON.stringify(value)); } catch { /* full */ }
  },
};

async function get(url, options) {
  let response;
  try { response = await fetch(BASE + url, options); }
  catch { throw new Error("Slate isn't running. Start it with: systemctl --user start slate (or: uv run slate)"); }
  const text = await response.text();
  if (response.ok) return text;
  let detail = text;
  try { detail = JSON.parse(text).detail; } catch { /* not JSON */ }
  throw new Error(typeof detail === "string" ? detail : text);
}

const url = (...parts) => BASE + "/p/" + parts.map(encodeURIComponent).join("/");

function route() {
  const parts = location.pathname.slice(BASE.length).split("/").slice(2).filter(Boolean).map(decodeURIComponent);
  const [project, view, idea, kind] = parts;
  if (view === "idea" && idea) return { project, view, idea, kind };
  return { project, view: ["backlog", "activity"].includes(view) ? view : "board" };
}

function go(address) {
  history.pushState(null, "", address);
  show(true);
}

function day(iso) {
  const date = new Date(iso + "T00:00:00");
  if (isNaN(date)) return iso;
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return date.toLocaleDateString("en-GB",
    { day: "numeric", month: "short", year: sameYear ? undefined : "numeric" });
}

// ---- pages

async function show(moved) {
  const turn = ++shown;
  const at = route();
  path = location.pathname;
  try {
    const projects = JSON.parse(await get("/api/projects"));
    if (turn !== shown) return;
    fillProjects(projects, at.project);
    if (!projects.length) return welcome();
    if (!at.project) {
      const last = remember.get("project");
      history.replaceState(null, "", url(projects.some((p) => p.name === last) ? last : projects[0].name));
      return show(moved);
    }
    const text = await get(`/api/board?project=${encodeURIComponent(at.project)}`);
    if (turn !== shown) return;
    let changed = text !== boardText;
    if (changed) { board = JSON.parse(text); boardText = text; firstVisit(); }
    if (at.view === "activity") {
      const days = activity?.days ?? 14;
      const lines = await get(`/api/activity?days=${days}`);
      if (turn !== shown) return;
      if (lines !== activity?.text) { changed = true; activity = { days, text: lines, ...JSON.parse(lines) }; }
    }
    remember.set("project", at.project);
    if (at.view === "idea") await showIdea(at, moved, changed, turn);
    else if (moved || changed || main.dataset.failed) { doc = null; draw(at); search(true); }
    if (turn !== shown) return;
    delete main.dataset.failed;
    if (moved) { main.focus({ preventScroll: true }); place(); }
  } catch (error) {
    if (turn !== shown) return;
    fail(error.message);
  }
}

function fail(message) {
  if (main.dataset.failed === message) return;
  main.dataset.failed = message;
  boardText = ""; doc = null;
  document.body.classList.remove("reading");
  $("warnings").replaceChildren();
  main.replaceChildren(el("div", { class: "empty" },
    el("h1", {}, "The board can't be shown"), el("p", {}, message)));
}

function welcome() {
  if (main.dataset.failed === "welcome") return;
  main.dataset.failed = "welcome";
  boardText = ""; doc = null;
  document.title = "Slate";
  document.body.classList.remove("reading");
  $("views").replaceChildren();
  $("warnings").replaceChildren();
  main.replaceChildren(el("div", { class: "empty" }, el("h1", {}, "Add your first repo"),
    el("p", {}, "Slate shows the ideas in a repo's docs/ideas folder."),
    el("button", { type: "button", class: "button primary", onclick: () => openSettings(true) }, "Add a repo")));
}

function place() {
  const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (target) target.scrollIntoView(); else scrollTo(0, 0);
  if (route().view === "idea") showMatches(target);
}

function fillProjects(projects, current) {
  const state = JSON.stringify([projects, current]);
  if ($("repos").dataset.state === state) return;
  $("repos").dataset.state = state;
  $("repo-name").textContent = current ?? "No repo";
  $("repo-list").replaceChildren(...projects.map((p) =>
    el("a", { href: url(p.name), "aria-current": p.name === current ? "true" : undefined },
      el("strong", {}, p.name),
      p.waiting ? el("span", { class: "tag" }, `${p.waiting} waiting for you`) : null,
      el("small", {}, p.found ? p.folder : "No docs/ideas folder yet"))));
}

function drawBar(at) {
  const link = (label, address, current) =>
    el("a", { href: address, "aria-current": current ? "page" : undefined }, label);
  $("views").replaceChildren(
    link("Board", url(at.project), at.view === "board"),
    link("Backlog", url(at.project, "backlog"), at.view === "backlog"),
    link("Activity", url(at.project, "activity"), at.view === "activity"));
  document.body.classList.toggle("reading", at.view === "idea");
}

function drawWarnings(problems) {
  const open = $("warnings").querySelector("details")?.open;
  $("warnings").replaceChildren(...(problems.length ? [el("details", { open },
    el("summary", {}, problems.length === 1 ? "1 warning" : `${problems.length} warnings`),
    el("ul", {}, problems.map((p) => el("li", {}, p))))] : []));
}

function draw(at) {
  drawBar(at);
  drawWarnings(board.problems);
  document.title = `${at.project} | Slate`;
  ({ backlog: drawBacklog, activity: drawActivity, board: drawBoard })[at.view]();
}

// ---- what changed since the user last looked, kept per device

const keyOf = (idea) => `${idea.home}/${idea.name}`;
const isNew = (idea) => remember.get("seen", {})[keyOf(idea)] !== idea.stamp;

function markSeen(idea) {
  remember.set("seen", { ...remember.get("seen", {}), [keyOf(idea)]: idea.stamp });
}

// The first time a board is opened everything on it would be new, so nothing is.
function firstVisit() {
  const visited = remember.get("visited", []);
  if (visited.includes(board.project)) return;
  const seen = remember.get("seen", {});
  for (const idea of board.ideas) seen[keyOf(idea)] ??= idea.stamp;
  remember.set("seen", seen);
  remember.set("visited", [...visited, board.project]);
}

// ---- search: names and summaries at once, the documents when the server answers

let searching;
function search(again) {
  const q = wanted(), at = route();
  clearTimeout(searching);
  if (at.view !== "board" || q.length < 2) return;
  if (!again && found.q === q && found.project === at.project) return;
  searching = setTimeout(async () => {
    try {
      const hits = JSON.parse(await get(`/api/search?${new URLSearchParams({ project: at.project, q })}`));
      const now = route();
      if (wanted() !== q || now.view !== "board" || now.project !== at.project) return;
      const same = found.q === q && found.project === at.project && JSON.stringify(found.hits) === JSON.stringify(hits);
      found = { q, project: at.project, hits };
      if (!same) drawBoard();
    } catch { /* the regular refresh reports it */ }
  }, again ? 0 : 200);
}

const hitsOf = (idea) =>
  found.q === wanted() && found.project === board.project ? found.hits[keyOf(idea)] : undefined;

// Marks the search text in the open document, and goes to the first match after `from`.
function showMatches(from) {
  const q = wanted(), text = main.querySelector(".doc");
  CSS.highlights?.delete("found");
  if (q.length < 2 || !text) return;
  const ranges = [];
  const walk = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode, lower = node.data.toLowerCase();
    for (let i = lower.indexOf(q); i >= 0; i = lower.indexOf(q, i + q.length)) {
      const range = new Range();
      range.setStart(node, i);
      range.setEnd(node, Math.min(i + q.length, node.length));
      ranges.push(range);
    }
  }
  if (!ranges.length) return;
  if (window.Highlight) CSS.highlights?.set("found", new Highlight(...ranges));
  const first = from
    ? ranges.find((r) => from.contains(r.startContainer)
        || from.compareDocumentPosition(r.startContainer) & Node.DOCUMENT_POSITION_FOLLOWING)
    : ranges[0];
  first?.startContainer.parentElement.scrollIntoView({ block: "center" });
}

const wanted = () => $("filter").value.trim().toLowerCase();

function drawBoard() {
  const want = wanted();
  const ideas = board.ideas
    .filter((i) => `${i.name} ${i.summary}`.toLowerCase().includes(want) || hitsOf(i))
    .sort((a, b) => (b.last ?? "").localeCompare(a.last ?? ""));
  if (!board.ideas.length) {
    main.replaceChildren(el("div", { class: "empty" }, el("h1", {}, "No ideas here yet"),
      el("p", {}, `Slate looks for them in ${board.folder}`)));
    return;
  }
  const scrolled = main.querySelector(".board")?.scrollLeft ?? 0;
  const toggled = remember.get("columns", {});
  main.replaceChildren(el("div", { class: "board" }, board.columns.map((status) => {
    const cards = ideas.filter((i) => i.status === status);
    const open = cards.length > 0 && (want !== "" || (toggled[status] ?? !FINISHED.has(status)));
    const toggle = () => {
      remember.set("columns", { ...remember.get("columns", {}), [status]: !open });
      drawBoard();
      main.querySelector(`[data-status="${CSS.escape(status)}"]`)?.focus({ preventScroll: true });
    };
    return el("section", { class: `column${open ? "" : " strip"}`, "data-stage": status },
      el("h2", {}, el("button", { type: "button", "data-status": status, "aria-expanded": String(open),
        disabled: !cards.length || want !== "", onclick: toggle },
        el("span", { class: "name-part" }, status), el("span", { class: "count" }, String(cards.length)),
        !open && cards.some(isNew) ? el("span", { class: "fresh-dot", role: "img", "aria-label": "Has updates", title: "Has updates" }) : null)),
      open ? cards.map(card) : null);
  })));
  main.querySelector(".board").scrollLeft = scrolled;
  fixLinks(main, board.project, board.ideas);
}

function card(idea) {
  const at = (kind) => url(board.project, "idea", idea.name, kind);
  const kinds = KINDS.filter((k) => k in idea.docs);
  const first = FIRST_SHOWN.find((k) => k in idea.docs);
  const fresh = isNew(idea), hits = hitsOf(idea), { done, total } = idea.checks;
  const node = el("article", { class: fresh ? "card fresh" : "card" },
    el("h3", {}, first ? el("a", { href: at(first) }, idea.name) : idea.name,
      fresh ? el("span", { class: "fresh-dot", role: "img", "aria-label": "Updated", title: "Updated since you last looked" }) : null),
    idea.summary ? el("p", {}, idea.summary) : null,
    hits ? el("div", { class: "hits" }, hits.hits.map((h) =>
      el("a", { href: at(h.doc) + (h.anchor ? "#" + encodeURIComponent(h.anchor) : "") },
        el("span", { class: "in" }, h.doc), " ", h.before, el("mark", {}, h.match), h.after)),
      hits.total > hits.hits.length ? el("p", {}, `${hits.total - hits.hits.length} more in its documents`) : null) : null,
    idea.waiting ? el("div", { class: "waiting" }, el("span", { class: "tag" }, "Waiting for you"),
      el("p", { html: idea.waiting })) : null,
    BUILDING.has(idea.status) && total ? el("div", { class: "checks" },
      el("progress", { value: String(done), max: String(total), "aria-label": "Acceptance checks" }),
      `${done} of ${total} checks`) : null,
    idea.home !== board.project ? el("p", {}, `Kept in ${idea.home}`) : null,
    idea.problems.length ? el("p", { class: "warn", title: idea.problems.join("\n") },
      idea.problems.length === 1 ? "1 warning" : `${idea.problems.length} warnings`) : null,
    el("footer", {}, kinds.map((k) => el("a", { href: at(k) }, k)),
      idea.last ? el("time", { datetime: idea.last, title: "Last log entry" }, day(idea.last)) : null));
  if (fresh) {   // a mouse that only passes by doesn't count as looking
    let timer;
    const looked = () => {
      markSeen(idea);
      node.classList.remove("fresh");
      node.querySelector(".fresh-dot")?.remove();
    };
    node.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") timer = setTimeout(looked, 250); });
    node.addEventListener("pointerleave", () => clearTimeout(timer));
    node.addEventListener("click", looked);
  }
  return node;
}

const opened = new Set();   // log lines the user opened on the activity page

function drawActivity() {
  const want = wanted(), y = scrollY;
  const days = new Map();   // date -> idea -> its lines
  for (const e of activity.entries) {
    const line = el("div", { class: "text", html: e.html });
    if (!`${e.project} ${e.idea} ${line.textContent}`.toLowerCase().includes(want)) continue;
    if (!days.has(e.date)) days.set(e.date, new Map());
    const ideas = days.get(e.date), key = `${e.project}/${e.idea}`;
    if (!ideas.has(key)) ideas.set(key, { ...e, lines: [] });
    ideas.get(key).lines.push(el("div", { class: "entry", "data-key": `${key} ${e.date} ${e.html}` }, line));
    fixLinks(line, e.project, board.project === e.project ? board.ideas : []);
  }
  const older = el("button", { type: "button", class: "button", onclick: () => {
    activity = { ...activity, days: activity.days * 4 };
    show(false);
  } }, "Show older");
  main.replaceChildren(el("div", { class: "activity" },
    [...days].map(([date, ideas]) => el("section", {}, el("h2", {}, longDay(date)),
      [...ideas.values()].map((i) => el("div", { class: "row" },
        el("div", { class: "what" }, el("a", { href: url(i.project, "idea", i.idea, i.doc) }, i.idea),
          el("small", {}, `${i.project}, ${i.status}`)),
        el("div", {}, i.lines))))),
    days.size ? null : el("p", { class: "quiet" }, want ? "Nothing matches the search."
      : `No log lines in the last ${activity.days} days.`),
    activity.more ? older : null));
  // Measure all first, then change: faster than taking turns.
  const long = [...main.querySelectorAll(".entry")].filter((n) => n.firstChild.scrollHeight > n.firstChild.clientHeight + 4);
  for (const node of long) foldable(node, want !== "");
  scrollTo(0, y);
}

// An entry shows its first line; a click on it, or its button, opens the rest.
function foldable(node, searching) {
  const key = node.dataset.key;
  const button = el("button", { type: "button", "aria-label": "Show the whole entry" });
  const set = (open) => {
    node.classList.toggle("open", open);
    button.setAttribute("aria-expanded", String(open));
  };
  node.classList.add("long");
  node.prepend(button);
  set(searching || opened.has(key));
  node.addEventListener("click", (event) => {
    if (event.target.closest("a") || String(getSelection())) return;   // following a link, copying text
    const open = !node.classList.contains("open");
    if (open) opened.add(key); else opened.delete(key);
    set(open);
  });
}

function longDay(iso) {
  const date = new Date(iso + "T00:00:00"), today = new Date().setHours(0, 0, 0, 0);
  if (isNaN(date)) return iso;
  const name = date.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long",
    year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
  const ago = Math.round((today - date) / 864e5);
  return ago === 0 ? `Today, ${name}` : ago === 1 ? `Yesterday, ${name}` : name;
}

function drawBacklog() {
  const { backlog } = board;
  const want = wanted();
  if (!backlog.found) {
    main.replaceChildren(el("div", { class: "empty" }, el("h1", {}, "No backlog here yet"),
      el("p", {}, `Add a backlog.md with "- " items under "## " headings to ${board.folder}`)));
    return;
  }
  const groups = backlog.groups.map((g) => {
    const items = g.items.map((html) => el("li", { html }))
      .filter((li) => li.textContent.toLowerCase().includes(want));
    return items.length || !want ? el("section", {},
      el("h2", {}, g.title, el("span", { class: "count" }, String(items.length))),
      g.lead && !want ? el("div", { class: "lead", html: g.lead }) : null,
      el("ul", { class: "items" }, items)) : null;
  }).filter(Boolean);
  main.replaceChildren(el("div", { class: "backlog" },
    want ? null : el("div", { class: "intro", html: backlog.intro }),
    groups.length ? el("div", { class: "groups" }, groups) : el("p", {}, "Nothing matches the search.")));
  fixLinks(main, board.project, board.ideas);
}

async function showIdea(at, moved, changed, turn) {
  const idea = board.ideas.find((i) => i.name === at.idea && i.home === at.project)
    ?? board.ideas.find((i) => i.name === at.idea);
  if (!idea) throw new Error(`There is no idea called ${at.idea} in ${at.project}.`);
  const kind = at.kind ?? FIRST_SHOWN.find((k) => k in idea.docs);
  if (!(kind in idea.docs)) throw new Error(`${idea.name} has no ${kind ?? ""} document.`);
  const key = `${idea.home}/${idea.name}/${kind}`;
  if (doc?.key !== key || doc.modified !== idea.docs[kind]) {
    const query = new URLSearchParams({ project: idea.home, idea: idea.name, kind });
    const loaded = JSON.parse(await get(`/api/doc?${query}`));
    if (turn !== shown) return;
    doc = { key, modified: idea.docs[kind], ...loaded };
  } else if (!moved && !changed) return;

  markSeen(idea);
  const y = scrollY;
  drawBar(at);
  drawWarnings(idea.problems);
  document.title = `${idea.name} ${kind} | Slate`;
  const text = el("article", { class: "doc", html: doc.html });
  for (const table of text.querySelectorAll("table")) {
    const box = el("div", { class: "scroll" });
    table.replaceWith(box);
    box.append(table);
  }
  const heads = [...text.querySelectorAll("h2, h3")];
  text.append(el("p", { class: "path" }, doc.file));
  const timeline = el("aside", { class: "timeline", "aria-label": "Timeline" },
    el("h2", {}, "Timeline"),
    idea.log.length ? el("ol", {}, idea.log.map(entry)) : el("p", {}, "No dated log lines yet."));
  main.replaceChildren(el("div", { class: "idea" },
    el("header", {},
      el("h1", {}, idea.name),
      idea.summary ? el("p", {}, idea.summary) : null,
      el("dl", { class: "facts" },
        el("div", {}, el("dt", {}, "Status"), el("dd", {}, idea.status)),
        idea.repos.length ? el("div", {}, el("dt", {}, "Repos"), el("dd", {}, idea.repos.join(", "))) : null,
        idea.checks.total ? el("div", {}, el("dt", {}, "Checks"), el("dd", {}, `${idea.checks.done} of ${idea.checks.total}`)) : null,
        idea.home !== at.project ? el("div", {}, el("dt", {}, "Kept in"), el("dd", {}, idea.home)) : null),
      idea.waiting ? el("div", { class: "waiting" }, el("span", { class: "tag" }, "Waiting for you"),
        el("p", { html: idea.waiting })) : null,
      el("nav", { class: "tabs", "aria-label": "Documents" }, KINDS.filter((k) => k in idea.docs).map((k) =>
        el("a", { href: url(at.project, "idea", idea.name, k), "aria-current": k === kind ? "page" : undefined }, k)))),
    el("nav", { class: "toc", "aria-label": "Contents" }, heads.length ? el("h2", {}, "Contents") : null,
      heads.map((h) => el("a", { href: "#" + encodeURIComponent(h.id), class: h.tagName === "H3" ? "sub" : undefined }, h.textContent))),
    text, timeline));
  fixLinks(text, at.project, board.ideas);
  fixLinks(timeline, at.project, board.ideas);
  for (const box of timeline.querySelectorAll(".text")) shorten(box);
  if (!moved) { scrollTo(0, y); }
}

function entry(e) {
  return el("li", {}, el("div", {}, el("time", { class: "when", datetime: e.date }, day(e.date)),
    el("span", { class: "from" }, ` in ${e.doc}`)), el("div", { class: "text", html: e.html }));
}

function shorten(box) {
  box.classList.add("short");
  if (box.scrollHeight <= box.clientHeight + 24) { box.classList.remove("short"); return; }
  const button = el("button", { type: "button", "aria-expanded": "false", onclick() {
    const short = box.classList.toggle("short");
    button.textContent = short ? "Show all" : "Show less";
    button.setAttribute("aria-expanded", String(!short));
  } }, "Show all");
  box.after(button);
}

// Links between an idea's files open here; links to other files in the repo can't, so
// they become text that shows the path.
function fixLinks(root, project, ideas) {
  for (const a of root.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href");
    if (href.startsWith("#") || href.startsWith(BASE + "/p/")) continue;
    if (/^(https?|mailto):/i.test(href)) { a.target = "_blank"; a.rel = "noreferrer"; continue; }
    const [file, hash] = href.replace(/^\.\//, "").split("#");
    const m = decodeURI(file).match(/^([^/]+?)(?:\.(notes|research|plan))?\.md$/);
    const kind = m?.[2] ?? "spec";
    if (m && ideas.some((i) => i.name === m[1] && kind in i.docs)) {
      a.setAttribute("href", url(project, "idea", m[1], kind) + (hash ? "#" + hash : ""));
    } else if (file === "backlog.md") a.setAttribute("href", url(project, "backlog"));
    else if (file === "INDEX.md") a.setAttribute("href", url(project));
    else a.replaceWith(el("span", { class: "outside", title: `Not in the ideas folder: ${href}` }, ...a.childNodes));
  }
}

// ---- adding to the backlog

function openNote() {
  if (!board) return;
  const groups = board.backlog.groups.map((g) => g.title);
  if (!groups.some((g) => g.toLowerCase() === INBOX.toLowerCase())) groups.push(INBOX);
  const last = remember.get("groups", {})[board.project];
  $("note-title").textContent = `Add to the ${board.project} backlog`;
  $("note-group").replaceChildren(...groups.map((g) => el("option", { value: g }, g)));
  $("note-group").value = groups.includes(last) ? last : groups.find((g) => g.toLowerCase() === INBOX.toLowerCase());
  $("note-error").textContent = "";
  $("note").showModal();
  $("note-text").focus();   // text that wasn't added yet is still there
}

let toasting;
function toast(message) {
  $("toast").textContent = message;
  clearTimeout(toasting);
  toasting = setTimeout(() => { $("toast").textContent = ""; }, 4000);
}

$("open-note").addEventListener("click", openNote);
$("close-note").addEventListener("click", () => $("note").close());
$("note-text").addEventListener("keydown", (event) => {   // an item is one line
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("note-form").requestSubmit();
  }
});
$("note-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.target.querySelector("[type=submit]");
  if (button.disabled) return;
  button.disabled = true;
  const project = board.project, group = $("note-group").value;
  try {
    await change("/api/backlog", { method: "POST", body: JSON.stringify({ project, group, text: $("note-text").value }) });
    remember.set("groups", { ...remember.get("groups", {}), [project]: group });
    $("note-text").value = "";
    $("note").close();
    toast(`Added to ${group} in ${project}`);
    show(false);
  } catch (error) { $("note-error").textContent = error.message; }
  button.disabled = false;
});

// ---- settings

const change = (address, options) =>
  get(address, { ...options, headers: { "X-Slate": "1", "Content-Type": "application/json" } });

function openSettings(adding) {
  $("repos").hidePopover();
  $("add-error").textContent = "";
  $("add").reset();
  $("settings").showModal();
  if (adding) $("add-folder").focus();
  fillSettings();
}

async function fillSettings() {
  try {
    const [projects, nearby] = (await Promise.all([get("/api/projects"), get("/api/nearby")])).map(JSON.parse);
    $("shown").replaceChildren(...projects.map((p) => el("li", {},
      el("div", {}, el("strong", {}, p.name), el("small", {}, p.found ? p.folder : `${p.folder} (doesn't exist yet)`)),
      el("button", { type: "button", class: "button", "aria-label": `Remove ${p.name}`,
        onclick: (event) => removeRepo(event.currentTarget, p.name) }, "Remove"))));
    $("shown-none").hidden = projects.length > 0;
    $("nearby-part").hidden = !nearby.length;
    $("nearby").replaceChildren(...nearby.map((r) => el("li", {},
      el("div", {}, el("strong", {}, r.name), el("small", {}, r.ideas ? r.folder : `${r.folder} (no docs/ideas yet)`)),
      el("button", { type: "button", class: "button", "aria-label": `Add ${r.name}`,
        onclick: () => addRepo(r.folder, "") }, "Add"))));
  } catch (error) { $("add-error").textContent = error.message; }
}

async function addRepo(folder, name) {
  $("add-error").textContent = "";
  try {
    const added = JSON.parse(await change("/api/projects", { method: "POST", body: JSON.stringify({ folder, name }) }));
    $("add").reset();
    $("settings").close();
    go(url(added.name));
  } catch (error) { $("add-error").textContent = error.message; }
}

async function removeRepo(button, name) {
  if (!button.dataset.sure) {   // the first click only asks
    button.dataset.sure = "1";
    button.textContent = "Confirm remove";
    button.setAttribute("aria-label", `Confirm removing ${name}`);
    return;
  }
  try {
    await change(`/api/projects?name=${encodeURIComponent(name)}`, { method: "DELETE" });
    if (route().project === name) go(BASE + "/"); else show(false);
    await fillSettings();
    $("add-folder").focus();
  } catch (error) { $("add-error").textContent = error.message; }
}

$("open-settings").addEventListener("click", () => openSettings(false));
$("add-repo").addEventListener("click", () => openSettings(true));
$("close-settings").addEventListener("click", () => $("settings").close());
$("settings").addEventListener("click", (event) => {   // a click beside the window
  if (event.target === $("settings")) $("settings").close();
});
$("add").addEventListener("submit", (event) => {
  event.preventDefault();
  addRepo($("add-folder").value, $("add-name").value);
});
const theme = document.forms.look.elements.theme;
theme.value = window.slateTheme.read();
document.forms.look.addEventListener("change", () => {
  remember.set("theme", theme.value);
  window.slateTheme.apply(theme.value);
});

$("repos").addEventListener("toggle", (event) => {
  if (event.newState === "open") ($("repo-list").querySelector("[aria-current]") ?? $("add-repo")).focus();
});
$("repos").addEventListener("keydown", (event) => {
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step) return;
  event.preventDefault();
  const items = [...$("repos").querySelectorAll("a, button")];
  items[(items.indexOf(document.activeElement) + step + items.length) % items.length].focus();
});

// ---- events

document.addEventListener("click", (event) => {
  const a = event.target.closest("a[href]");
  if (!a || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const href = a.getAttribute("href");
  if (a.closest("#repos")) $("repos").hidePopover();
  if (href.startsWith(BASE + "/p/")) { event.preventDefault(); go(href); }
});
$("filter").addEventListener("input", () => {
  if (!board || main.dataset.failed || route().view === "idea") return;
  draw(route());
  search(false);
});
addEventListener("popstate", () => {
  // A click on a contents link also lands here; the browser scrolls for those.
  if (location.pathname !== path) show(true);
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) show(false); });
setInterval(() => { if (!document.hidden) show(false); }, REFRESH_MS);
show(true);
