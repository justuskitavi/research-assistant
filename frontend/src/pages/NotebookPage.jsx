import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { House } from "lucide-react";
import { api, uid } from "../api";
import { ThemeToggle } from "../components/theme";
import Sidebar from "../components/Sidebar";
import Chat from "../components/Chat";
import SearchPanel from "../components/SearchPanel";
import CitationPanel from "../components/CitationPanel";
import Toast from "../components/Toast";
import { useDropZone } from "../hooks/useDropZone";
import { fileToSource, skippedNotice, splitPdfs } from "../lib/files";
import Brand from "../components/Brand";
import { PRODUCT_NAME } from "../config";

export default function NotebookPage(props) {
  const { id } = useParams();
  return <Notebook key={id} id={id} {...props} />;
}

function Notebook({ id, theme, onToggleTheme }) {
  const initial = useLocation().state ?? {};
  const [status, setStatus] = useState("loading"); // "loading" | "ready" | "missing"
  const [title, setTitle] = useState("");
  const [sources, setSources] = useState([]);
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState(initial.view === "search" ? "search" : "chat"); // "chat" | "search"
  const [citation, setCitation] = useState(null);
  const [drawer, setDrawer] = useState(false);
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("ra.sidebar.collapsed") === "1"; } catch { return false; }
  });
  const collapse = (on) => {
    setCollapsed(on);
    try { localStorage.setItem("ra.sidebar.collapsed", on ? "1" : "0"); } catch { /* storage blocked */ }
  };
  const [toast, setToast] = useState(initial.notice ? { message: initial.notice } : null);
  const closeToast = useCallback(() => setToast(null), []);

  const patch = useCallback((sid, p) => setSources((s) => s.map((x) => (x.id === sid ? { ...x, ...p } : x))), []);

  // Load the notebook, and resume any source that was still being processed when it was last open.
  useEffect(() => {
    let stale = false;
    api.notebooks.get(id).then((nb) => {
      if (stale) return;
      if (!nb) { setStatus("missing"); return; }
      setTitle(nb.title);
      setSources(nb.sources);
      setMessages(nb.messages);
      setStatus("ready");
      nb.sources
        .filter((s) => s.status === "queued" || s.status === "processing")
        .forEach((s) => api.track(s, (u) => patch(s.id, u)));
    });
    return () => { stale = true; };
  }, [id, patch]);

  useEffect(() => {
    document.title = title ? `${title} · ${PRODUCT_NAME}` : PRODUCT_NAME;
  }, [title]);

  // Save on every change once loaded.
  useEffect(() => {
    if (status === "ready") api.notebooks.save(id, { sources, messages });
  }, [status, id, sources, messages]);

  const addSource = (item) => {
    const src = { id: uid(), on: true, status: "queued", ...item };
    setSources((s) => [...s, src]);
    api.track(src, (u) => patch(src.id, u));
  };
  const addFiles = (files) => {
    const { pdfs, skipped } = splitPdfs(files);
    pdfs.forEach((f) => addSource(fileToSource(f)));
    const notice = skippedNotice(skipped);
    if (notice) setToast({ message: notice });
  };
  const retry = (src) => {
    patch(src.id, { status: "queued", error: null });
    api.track(src, (u) => patch(src.id, u));
  };
  const remove = (sid) => setSources((s) => s.filter((x) => x.id !== sid));
  const setAll = (on) => setSources((s) => s.map((x) => ({ ...x, on })));

  const ask = async (text) => {
    const q = text.trim();
    if (!q || busy) return;
    const used = sources.filter((s) => s.on && s.status === "ready");
    setMessages((m) => [...m, { role: "user", text: q }]);
    setBusy(true);
    try {
      const res = await api.ask(q, used);
      setMessages((m) => [...m, { role: "assistant", ...res }]);
    } catch {
      setMessages((m) => [...m, { role: "assistant", kind: "error", paragraphs: [], retryText: q }]);
    } finally {
      setBusy(false);
    }
  };

  const [dragging, dropProps] = useDropZone(addFiles);

  if (status === "loading") return null;

  if (status === "missing")
    return (
      <div className="home-page">
        <header className="top">
          <Brand />
          <ThemeToggle theme={theme} onToggle={onToggleTheme} />
        </header>
        <main className="home">
          <div className="home-col" style={{ textAlign: "center" }}>
            <h2 className="home-title">This trail isn’t here</h2>
            <p className="m">It may have been deleted, or it was opened in a different browser.</p>
            <Link className="ghost" to="/">Back to home</Link>
          </div>
        </main>
      </div>
    );

  return (
    <div className="app" {...dropProps}>
      <Sidebar
        sources={sources}
        open={drawer}
        onClose={() => setDrawer(false)}
        onFiles={addFiles}
        onToggle={(sid, on) => patch(sid, { on })}
        onRemove={remove}
        onRetry={retry}
        onSelectAll={setAll}
        onSearch={() => { setView("search"); setDrawer(false); }}
        searching={view === "search"}
        collapsed={collapsed}
        onCollapse={collapse}
      />
      <main className="main">
        <header className="top">
          <button className="ghost menu" onClick={() => setDrawer(true)}>Sources</button>
          <Link className="ghost back" to="/" aria-label="Back to home">
            <House size={14} aria-hidden="true" />
            <span className="back-text">Home</span>
          </Link>
          <h1>{title}</h1>
          <ThemeToggle theme={theme} onToggle={onToggleTheme} />
        </header>
        {view === "search" ? (
          <SearchPanel
            initialQuery={initial.query}
            addedTitles={sources.map((s) => s.title)}
            addedCount={sources.length}
            onAdd={(p) => addSource({ title: p.title, meta: p.meta, kind: "found", ingestRef: p.ingestRef })}
            onClose={() => setView("chat")}
          />
        ) : (
          <Chat
            messages={messages}
            busy={busy}
            sources={sources}
            onAsk={ask}
            onCite={setCitation}
            onSearch={() => setView("search")}
            onFiles={addFiles}
          />
        )}
      </main>
      {citation && <CitationPanel citation={citation} source={sources.find((s) => s.id === citation.sourceId)} onClose={() => setCitation(null)} />}
      {dragging && <div className="overlay">Drop papers to add them as sources</div>}
      <Toast toast={toast} onClose={closeToast} />
    </div>
  );
}