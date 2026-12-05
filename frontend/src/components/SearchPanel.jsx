import { useState } from "react";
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

export default function SearchPanel({ addedTitles, onAdd, onClose }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState(false);

  const go = async () => {
    setLoading(true); setErr(false);
    try { setRes(await api.search(q)); } catch { setErr(true); } finally { setLoading(false); }
  };
  const none = res && !res.local.length && !res.international.length;

  return (
    <div className="chat">
      <div className="col">
        <div className="search-h">
          <h2>Find papers</h2>
          <button className="ghost" onClick={onClose}>Back to chat</button>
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
            <Group title="Kenya and East Africa" items={res.local} addedTitles={addedTitles} onAdd={onAdd} />
            <Group title="International" items={res.international} addedTitles={addedTitles} onAdd={onAdd} />
          </>
        )}
      </div>
    </div>
  );
}
