// All data access lives here. Components never fetch directly, so swapping the
// mock for real calls only touches this file.
// Shapes used by the UI:
//   source:   { id, title, meta, kind: "yours" | "found", status: "queued"|"processing"|"ready"|"failed", error?, landingUrl?, on }
//   search:   { local: Paper[], international: Paper[] }   Paper = { ref, title, meta, abstract, year }
//   answer:   { kind: "answer" | "none", paragraphs: [{ text, cite? }] }
//             cite = { n, sourceId, section, pages, quote }

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const CATALOG = [
  { ref: "k1", local: true, year: 2022, title: "Satellite-based malaria risk mapping in East Africa", meta: "University of Nairobi, 2022", abstract: "Combines rainfall and land-surface data to map malaria risk across highland and lowland counties." },
  { ref: "k2", local: true, year: 2021, title: "Maize yield response to rainfall variability in Kenya", meta: "Egerton University, 2021", abstract: "Estimates yield sensitivity to seasonal rainfall across 14 counties using ten years of records." },
  { ref: "k3", local: true, year: 2023, title: "Low-cost solar irrigation for smallholder farms", meta: "JKUAT, 2023", abstract: "Compares pump sizing and payback periods for small-scale irrigation." },
  { ref: "i1", local: false, year: 2017, title: "Attention Is All You Need", meta: "Vaswani et al., 2017", abstract: "Introduces the Transformer, an architecture based entirely on attention." },
  { ref: "i2", local: false, year: 2020, title: "Retrieval-Augmented Generation for Knowledge-Intensive NLP", meta: "Lewis et al., 2020", abstract: "Combines a retriever with a generator for open-domain question answering." },
  { ref: "i3", local: false, year: 2012, title: "A Programmable Dual-RNA-Guided DNA Endonuclease", meta: "Jinek et al., 2012", abstract: "Shows Cas9 can be programmed with RNA to cut specific DNA sequences." },
];

export const api = {
  async search(query) {
    await wait(500);
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const hit = (p) => !words.length || words.some((w) => (p.title + p.abstract).toLowerCase().includes(w));
    const found = CATALOG.filter(hit);
    return { local: found.filter((p) => p.local), international: found.filter((p) => !p.local) };
  },

  // Calls onUpdate({status, ...}) as the paper moves through its states.
  track(item, onUpdate) {
    setTimeout(() => onUpdate({ status: "processing" }), 700);
    setTimeout(() => {
      if (/fail/i.test(item.title)) {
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
