import { useEffect } from "react";

export default function CitationPanel({ citation, source, onClose }) {
  useEffect(() => {
    const h = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const pages = citation.pages ? (/[–-]/.test(String(citation.pages)) ? `pages ${citation.pages}` : `page ${citation.pages}`) : null;
  const where = [citation.section, pages].filter(Boolean).join(", ");
  const cut = (citation.quote ?? "").length >= 300;

  return (
    <aside className="cite-panel" aria-label="Citation">
      <div className="side-h">
        <h2>Source {citation.n}</h2>
        <button className="ghost close2" onClick={onClose} aria-label="Close citation">×</button>
      </div>
      <div className="cp-body">
        <div className="t">{source ? source.title : "Source removed"}</div>
        {where && <div className="m">{where}</div>}
        {citation.quote && (
          <>
            <div className="cp-label">Excerpt</div>
            <blockquote>{citation.quote}{cut ? "…" : ""}</blockquote>
          </>
        )}
      </div>
    </aside>
  );
}