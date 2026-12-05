import { useTheme, ThemeToggle } from "./components/theme";
import { useState } from "react";
import { api } from "./api";
import Sidebar from "./components/Sidebar";
import Chat from "./components/Chat";
import SearchPanel from "./components/SearchPanel";
import CitationPanel from "./components/CitationPanel";

let nextId = 1;

export default function App() {
  const [sources, setSources] = useState([]);
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState("chat"); // "chat" | "search"
  const [citation, setCitation] = useState(null);
  const [drawer, setDrawer] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const patch = (id, p) => setSources((s) => s.map((x) => (x.id === id ? { ...x, ...p } : x)));

  const addSource = (item) => {
    const id = nextId++;
    setSources((s) => [...s, { id, on: true, status: "queued", ...item }]);
    api.track(item, (u) => patch(id, u));
  };
  const addFiles = (files) =>
    [...files].forEach((f) =>
      addSource({ title: f.name.replace(/\.[^.]+$/, ""), meta: `${Math.max(1, Math.round(f.size / 1024))} KB`, kind: "yours" })
    );
  const retry = (src) => {
    patch(src.id, { status: "queued", error: null });
    api.track(src, (u) => patch(src.id, u));
  };
  const remove = (id) => setSources((s) => s.filter((x) => x.id !== id));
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

  const onDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
  };
  
  const NEXT = { system: "light", light: "dark", dark: "system" };
  const THEME_LABEL = { system: "Auto", light: "Light", dark: "Dark" };
  return (
    <div
      className="app"
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={(e) => { if (!e.relatedTarget) setDragging(false); }}
      onDrop={onDrop}
    >
      <Sidebar
        sources={sources}
        open={drawer}
        onClose={() => setDrawer(false)}
        onFiles={addFiles}
        onToggle={(id, on) => patch(id, { on })}
        onRemove={remove}
        onRetry={retry}
        onSelectAll={setAll}
        onSearch={() => { setView("search"); setDrawer(false); }}
      />
      <main className="main">
        <header className="top">
          <button className="ghost menu" onClick={() => setDrawer(true)}>Sources</button>
          <h1>Untitled notebook</h1>
          <ThemeToggle theme={theme} onToggle={toggleTheme} />
        </header>
        {view === "search" ? (
          <SearchPanel
            addedTitles={sources.map((s) => s.title)}
            onAdd={(p) => addSource({ title: p.title, meta: p.meta, kind: "found" })}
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
    </div>
  );
}
