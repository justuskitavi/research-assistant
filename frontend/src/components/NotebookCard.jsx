import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { MoreHorizontal } from "lucide-react";
import { timeAgo } from "../lib/time";

export default function NotebookCard({ nb, onRename, onDelete }) {
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(nb.title);
  const root = useRef(null);
  const cancelled = useRef(false);

  useEffect(() => {
    if (!menu) return;
    const outside = (e) => { if (!root.current?.contains(e.target)) setMenu(false); };
    const esc = (e) => { if (e.key === "Escape") setMenu(false); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", esc);
    };
  }, [menu]);

  const startRename = () => {
    cancelled.current = false;
    setDraft(nb.title);
    setMenu(false);
    setEditing(true);
  };
  const commit = () => {
    if (cancelled.current) return;
    const t = draft.trim();
    setEditing(false);
    if (t && t !== nb.title) onRename(nb.id, t);
  };

  const n = nb.sourceCount;
  return (
    <li className="nb" ref={root}>
      {editing ? (
        <input
          className="nb-edit"
          autoFocus
          maxLength={80}
          value={draft}
          aria-label="Notebook name"
          onFocus={(e) => e.target.select()}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") commit();
            if (e.key === "Escape") { cancelled.current = true; setEditing(false); }
          }}
        />
      ) : (
        <Link className="nb-title" to={`/n/${nb.id}`}>
          <span className="clamp">{nb.title}</span>
        </Link>
      )}
      <div className="nb-meta">
        {n} source{n === 1 ? "" : "s"} · {timeAgo(nb.openedAt)}
      </div>
      <button
        className="nb-menu"
        aria-label={`Options for ${nb.title}`}
        aria-haspopup="menu"
        aria-expanded={menu}
        onClick={() => setMenu((m) => !m)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {menu && (
        <div className="nb-pop" role="menu">
          <button role="menuitem" onClick={startRename}>Rename</button>
          <button role="menuitem" className="danger" onClick={() => { setMenu(false); onDelete(nb); }}>Delete</button>
        </div>
      )}
    </li>
  );
}