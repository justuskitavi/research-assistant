import { useEffect } from "react";

export default function CitationPanel({ citation, source, onClose }) {
  useEffect(() => {
    const h = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  return (
    <aside className="cite-panel" aria-label="Citation">
      <div className="side-h">
        <h2>Source {citation.n}</h2>
        <button className="ghost close2" onClick={onClose} aria-label="Close citation">×</button>
      </div>
      <div className="cp-body">
        <div className="t">{source ? source.title : "Source removed"}</div>
        <div className="m">{citation.section}, pages {citation.pages}</div>
        <blockquote>{citation.quote}</blockquote>
      </div>
    </aside>
  );
}
