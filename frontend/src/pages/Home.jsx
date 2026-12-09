import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, uid } from "../api";
import { ThemeToggle } from "../components/theme";
import NotebookCard from "../components/NotebookCard";
import Toast from "../components/Toast";
import { useDropZone } from "../hooks/useDropZone";
import { fileToSource, skippedNotice, splitPdfs } from "../lib/files";
import Brand from "../components/Brand";
import { MAX_RECENT, PRODUCT_NAME, TAGLINE } from "../config";

const STEPS = [
  ["Add papers", "Search for them, or drop your own PDFs."],
  ["Ask a question", "Answers come only from the sources you pick."],
  ["Check the citations", "Every claim links back to the passage it came from."],
];

const titleFromTopic = (q) => {
  const t = q.length > 60 ? `${q.slice(0, 57)}…` : q;
  return t.charAt(0).toUpperCase() + t.slice(1);
};

export default function Home({ theme, onToggleTheme }) {
  const navigate = useNavigate();
  const [notebooks, setNotebooks] = useState(null); // null while loading
  const [loadError, setLoadError] = useState(false);
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const fileInput = useRef(null);
  const closeToast = useCallback(() => setToast(null), []);

  const refresh = useCallback(async () => {
    try {
      setNotebooks(await api.notebooks.list());
      setLoadError(false);
    } catch {
      setLoadError(true);
    }
  }, []);

  useEffect(() => { document.title = PRODUCT_NAME; }, []);

  useEffect(() => {
    api.notebooks.pruneEmpty().catch(() => {}).then(refresh);
  }, [refresh]);

  const open = (nb, state) => navigate(`/n/${nb.id}`, { state });

  const startFromTopic = async (e) => {
    e.preventDefault();
    const q = topic.trim();
    if (!q || busy) return;
    setBusy(true);
    try {
      open(await api.notebooks.create({ title: titleFromTopic(q) }), { view: "search", query: q });
    } catch {
      setBusy(false);
      setToast({ message: "Couldn’t start the trail. Please try again." });
    }
  };

  const startFromFiles = async (files) => {
    const { pdfs, skipped } = splitPdfs(files);
    if (!pdfs.length) {
      setToast({ message: "Only PDF files can be added." });
      return;
    }
    const sources = pdfs.map((f) => ({ id: uid(), on: true, status: "queued", ...fileToSource(f) }));
    const first = sources[0].title;
    try {
      const nb = await api.notebooks.create({
        title: pdfs.length === 1 ? first : `${first} + ${pdfs.length - 1} more`,
        sources,
      });
      open(nb, { notice: skippedNotice(skipped) });
    } catch {
      setToast({ message: "Couldn’t start the trail. Please try again." });
    }
  };

  const startEmpty = async () => {
    try { open(await api.notebooks.create()); } catch { setToast({ message: "Couldn’t create a trail." }); }
  };

  const rename = async (id, title) => {
    await api.notebooks.rename(id, title);
    setNotebooks((l) => l.map((n) => (n.id === id ? { ...n, title } : n)));
  };

  const remove = async (nb) => {
    const removed = await api.notebooks.remove(nb.id);
    setNotebooks((l) => l.filter((n) => n.id !== nb.id));
    setToast({
      message: `Deleted “${nb.title}”.`,
      ms: 8000,
      action: { label: "Undo", run: async () => { await api.notebooks.restore(removed); refresh(); } },
    });
  };

  const [dragging, dropProps] = useDropZone(startFromFiles);
  const hover = typeof window !== "undefined" && window.matchMedia("(hover: hover)").matches;

  return (
    <div className="home-page" {...dropProps}>
      <header className="top">
        <Brand />
        <ThemeToggle theme={theme} onToggle={onToggleTheme} />
      </header>

      <main className="home">
        <div className="home-col">
          <h2 className="home-title">What are you researching today?</h2>
          <p className="home-sub">{TAGLINE}</p>

          <form className="box" role="search" onSubmit={startFromTopic}>
            <input
              className="plain"
              autoFocus={hover}
              value={topic}
              placeholder="Search a topic, e.g. maize rainfall"
              aria-label="Search a topic"
              onChange={(e) => setTopic(e.target.value)}
            />
            <button className="send" type="submit" disabled={busy || !topic.trim()}>Find papers</button>
          </form>

          <div className="or">
            <span>or drop PDFs anywhere</span>
            <button className="pill" type="button" onClick={() => fileInput.current.click()}>Upload a PDF</button>
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,application/pdf"
              multiple
              hidden
              onChange={(e) => { startFromFiles(e.target.files); e.target.value = ""; }}
            />
          </div>

          <section className="recent" aria-labelledby="recent-h">
            {notebooks?.length !== 0 && <h3 id="recent-h">Recent trails</h3>}

            {loadError && (
              <div className="note">
                Couldn’t load your trails. <button className="link" onClick={refresh}>Try again</button>
              </div>
            )}

            {!loadError && notebooks === null && (
              <ul className="nbs" aria-hidden="true">
                {[0, 1, 2].map((i) => <li key={i} className="nb"><div className="skel" /><div className="skel short" /></li>)}
              </ul>
            )}

            {!loadError && notebooks?.length === 0 && (
              <ol className="steps">
                {STEPS.map(([t, d]) => <li key={t}><b>{t}</b><span>{d}</span></li>)}
              </ol>
            )}

            {!loadError && notebooks?.length > 0 && (
              <ul className="nbs">
                <li className="nb new">
                  <button type="button" onClick={startEmpty}>+ New trail</button>
                </li>
                {notebooks.slice(0, MAX_RECENT).map((nb) => (
                  <NotebookCard key={nb.id} nb={nb} onRename={rename} onDelete={remove} />
                ))}
              </ul>
            )}
          </section>
        </div>
      </main>

      {dragging && <div className="overlay">Drop PDFs to start a trail</div>}
      <Toast toast={toast} onClose={closeToast} />
    </div>
  );
}