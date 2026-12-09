import { useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import { api } from "../api";

function Group({ title, items, addedTitles, onAdd }) {
  if (!items.length) return null;
  return (
    <section className="group">
      <h3>{title}</h3>
      <ul>
        {items.map((p) => {
          const added = addedTitles.includes(p.title);
          return (
            <li key={p.ref} className="card">
              <div>
                <div className="t">{p.title}</div>
                <div className="m">{p.meta}</div>
                <p className="abs">{p.abstract}</p>
              </div>
              <button className="outline" disabled={added} onClick={() => onAdd(p)}>{added ? "Added" : "Add"}</button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export default function SearchPanel({ addedTitles, addedCount = 0, onAdd, onClose, initialQuery }) {
  const [q, setQ] = useState(initialQuery ?? "");
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(Boolean(initialQuery));
  const [err, setErr] = useState(false);

  const run = async (query) => {
    setLoading(true); setErr(false);
    try { setRes(await api.search(query)); } catch { setErr(true); } finally { setLoading(false); }
  };
  const go = () => run(q);

  // Arriving from the home page with a topic: show its results straight away.
  // (`loading` already starts true in that case, so nothing to set before the request.)
  useEffect(() => {
    if (!initialQuery) return;
    let stale = false;
    api.search(initialQuery)
      .then((r) => { if (!stale) setRes(r); })
      .catch(() => { if (!stale) setErr(true); })
      .finally(() => { if (!stale) setLoading(false); });
    return () => { stale = true; };
  }, [initialQuery]);
  const none = res && !res.local.length && !res.international.length;
  const pending = res ? [...res.local, ...res.international].filter((p) => !addedTitles.includes(p.title)) : [];

  return (
    <>
    <div className="chat">
      <div className="col">
        <div className="search-h">
          <h2>Find papers</h2>
          {addedCount === 0 && (
            <button className="ghost closebtn" onClick={onClose}>Skip to chat<ArrowRight size={14} aria-hidden="true" /></button>
          )}
        </div>
        <div className="box">
          <input
            className="plain"
            autoFocus
            value={q}
            placeholder="Search by topic, for example “maize rainfall”"
            aria-label="Search papers"
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && go()}
          />
          <button className="send" disabled={loading} onClick={go}>Search</button>
        </div>
        {loading && <div className="skel" style={{ marginTop: 20 }} />}
        {err && <div className="note" style={{ marginTop: 20 }}>Search failed. <button className="link" onClick={go}>Try again</button></div>}
        {none && <div className="note" style={{ marginTop: 20 }}>No papers matched. Try a broader keyword.</div>}
        {res && !loading && (
          <>
            {pending.length >= 2 && (
              <div className="results-h">
                <span className="m">{pending.length} papers not yet in this trail</span>
                <button className="outline" onClick={() => pending.forEach(onAdd)}>Add all ({pending.length})</button>
              </div>
            )}
            <Group title="Kenya and East Africa" items={res.local} addedTitles={addedTitles} onAdd={onAdd} />
            <Group title="International" items={res.international} addedTitles={addedTitles} onAdd={onAdd} />
          </>
        )}
      </div>
    </div>
    {addedCount > 0 && (
      <div className="addbar-wrap">
        <div className="addbar">
          <span>{addedCount} paper{addedCount === 1 ? "" : "s"} added</span>
          <button className="send" onClick={onClose}>Ask questions</button>
        </div>
      </div>
    )}
    </>
  );
}