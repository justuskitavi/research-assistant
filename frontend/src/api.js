// All data access lives here. Components never fetch directly, so swapping the
// mock for real calls only touches this file.
// Shapes used by the UI:
//   source:   { id, title, meta, kind: "yours" | "found", status: "queued"|"processing"|"ready"|"failed", error?, landingUrl?, on }
//   search:   { local: Paper[], international: Paper[] }   Paper = { ref, title, meta, abstract, year }
//   answer:   { kind: "answer" | "none", paragraphs: [{ text, cite? }] }
//             cite = { n, sourceId, section, pages, quote }
//   notebook: { id, title, createdAt, openedAt, sources: source[], messages: message[] }
//   summary:  { id, title, openedAt, sourceCount }   (what the home page lists)

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const CATALOG = [
  { ref: "k1", local: true, year: 2022, title: "Satellite-based malaria risk mapping in East Africa", meta: "University of Nairobi, 2022", abstract: "Combines rainfall and land-surface data to map malaria risk across highland and lowland counties." },
  { ref: "k2", local: true, year: 2021, title: "Maize yield response to rainfall variability in Kenya", meta: "Egerton University, 2021", abstract: "Estimates yield sensitivity to seasonal rainfall across 14 counties using ten years of records." },
  { ref: "k3", local: true, year: 2023, title: "Low-cost solar irrigation for smallholder farms", meta: "JKUAT, 2023", abstract: "Compares pump sizing and payback periods for small-scale irrigation." },
  { ref: "i1", local: false, year: 2017, title: "Attention Is All You Need", meta: "Vaswani et al., 2017", abstract: "Introduces the Transformer, an architecture based entirely on attention." },
  { ref: "i2", local: false, year: 2020, title: "Retrieval-Augmented Generation for Knowledge-Intensive NLP", meta: "Lewis et al., 2020", abstract: "Combines a retriever with a generator for open-domain question answering." },
  { ref: "i3", local: false, year: 2012, title: "A Programmable Dual-RNA-Guided DNA Endonuclease", meta: "Jinek et al., 2012", abstract: "Shows Cas9 can be programmed with RNA to cut specific DNA sequences." },
];

export const uid = () =>
  globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;

// Notebooks are kept in localStorage until the backend has notebook endpoints.
// Every function is async so the real calls can replace these without touching the UI.
const NB_KEY = "ra.notebooks.v1";
let memoryCopy = null; // used when storage is blocked, so the app still works this session

function readAll() {
  try {
    const raw = localStorage.getItem(NB_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return memoryCopy ?? [];
  }
}
function writeAll(list) {
  memoryCopy = list;
  try { localStorage.setItem(NB_KEY, JSON.stringify(list)); } catch { /* blocked or full */ }
}

const notebooks = {
  async list() {
    return readAll()
      .sort((a, b) => b.openedAt - a.openedAt)
      .map(({ id, title, openedAt, sources }) => ({ id, title, openedAt, sourceCount: sources.length }));
  },
  // Opening a notebook counts as "last opened".
  async get(id) {
    const all = readAll();
    const nb = all.find((n) => n.id === id);
    if (!nb) return null;
    nb.openedAt = Date.now();
    writeAll(all);
    return nb;
  },
  async create({ title = "Untitled trail", sources = [] } = {}) {
    const now = Date.now();
    const nb = { id: uid(), title, createdAt: now, openedAt: now, sources, messages: [] };
    writeAll([nb, ...readAll()]);
    return nb;
  },
  async save(id, patch) {
    writeAll(readAll().map((n) => (n.id === id ? { ...n, ...patch } : n)));
  },
  async rename(id, title) {
    writeAll(readAll().map((n) => (n.id === id ? { ...n, title } : n)));
  },
  // Returns the removed notebook so the UI can offer Undo.
  async remove(id) {
    const all = readAll();
    const gone = all.find((n) => n.id === id) ?? null;
    writeAll(all.filter((n) => n.id !== id));
    return gone;
  },
  async restore(nb) {
    if (nb && !readAll().some((n) => n.id === nb.id)) writeAll([nb, ...readAll()]);
  },
  // A notebook with no sources and no questions is just a leftover from "New notebook" or a search
  // the student walked away from. Clean those up whenever the home page opens.
  async pruneEmpty() {
    writeAll(readAll().filter((n) => n.sources.length || n.messages.length));
  },
};

// Backend PaperResult -> the shape the UI uses. `ingestRef` is what POST /papers/ingest will need later.
function toPaper(r) {
  const ref = r.ingest_ref;
  const lead = r.institution || (r.authors?.[0] ? `${r.authors[0]}${r.authors.length > 1 ? " et al." : ""}` : "");
  return {
    ref: ref.catalog_paper_id ?? `${ref.source}:${ref.source_record_id}`,
    title: r.title,
    meta: [lead, r.year].filter(Boolean).join(", "),
    abstract: r.abstract ?? "",
    year: r.year,
    local: r.is_local,
    landingUrl: r.landing_page_url,
    ingestRef: ref,
  };
}

async function mockSearch(query) {
  await wait(500);
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const hit = (p) => !words.length || words.some((w) => (p.title + p.abstract).toLowerCase().includes(w));
  const found = CATALOG.filter(hit);
  return { local: found.filter((p) => p.local), international: found.filter((p) => !p.local) };
}

export const api = {
  notebooks,

  // Real backend search (POST /search). Uses the sample catalogue when no API_URL is configured.
  async search(query) {
    if (!import.meta.env.VITE_LIVE_API) return mockSearch(query);
    const q = query.trim();
    if (q.length < 2) return { local: [], international: [] }; // the backend rejects shorter queries
    const res = await fetch("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q, page_size: 10 }),
    });
    if (!res.ok) throw new Error(`search failed (${res.status})`);
    const data = await res.json();
    return { local: data.local.items.map(toPaper), international: data.international.items.map(toPaper) };
  },
  // Calls onUpdate({status, ...}) as the paper moves through its states.
  track(item, onUpdate) {
    setTimeout(() => onUpdate({ status: "processing" }), 700);
    setTimeout(() => {
      // Demo only: a paper FOUND in search whose title contains "fail" shows the publisher-login error.
      // Files the student uploads never fail here, whatever they are called.
      if (item.kind !== "yours" && /fail/i.test(item.title)) {
        onUpdate({ status: "failed", error: "The publisher requires a login to download this PDF.", landingUrl: "https://example.org/paper" });
      } else onUpdate({ status: "ready" });
    }, 2800);
  },

  async ask(question, sources) {
    await wait(900);
    if (!sources.length) return { kind: "none", paragraphs: [] };
    const sec = ["Introduction", "Methods", "Results", "Discussion"];
    const pick = (i) => sources[i % sources.length];
    const cite = (n, i) => ({ n, sourceId: pick(i).id, section: sec[(i + 1) % 4], pages: `${3 + i * 2}–${4 + i * 2}`, quote: "Placeholder passage the answer was grounded in. The real one comes from the retrieved chunk." });
    return {
      kind: "answer",
      paragraphs: [
        { text: "The main idea is a design that is simpler to train in parallel than earlier approaches.", cite: cite(1, 0) },
        { text: "The authors report gains over their baselines, though the evaluation covers a narrow set of tasks.", cite: cite(sources.length > 1 ? 2 : 1, 1) },
      ],
    };
  },
};