import { useRef } from "react";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";

const LABEL = { queued: "Waiting in queue…", processing: "Reading and indexing…" };

function SourceRow({ s, onToggle, onRemove, onRetry }) {
  const ready = s.status === "ready";
  return (
    <li className={`src ${s.status}`} id={`src-${s.id}`}>
      <input
        type="checkbox"
        checked={s.on && ready}
        disabled={!ready}
        onChange={(e) => onToggle(s.id, e.target.checked)}
        aria-label={`Use ${s.title}`}
      />
      <div>
        <div className="t">{s.title}</div>
        <div className="m">
          <span className={`tag ${s.kind}`}>{s.kind === "yours" ? "Yours" : "Found"}</span>
          {s.meta}
        </div>
        {LABEL[s.status] && (
          <>
            <div className="bar indeterminate" role="progressbar" aria-label={LABEL[s.status]}><i /></div>
            <div className="m">{LABEL[s.status]}</div>
          </>
        )}
        {s.status === "failed" && (
          <div className="fail" role="alert">
            {s.error}
            <div className="row">
              <button className="link" onClick={() => onRetry(s)}>Try again</button>
              {s.landingUrl && s.kind !== "yours" && <a className="link" href={s.landingUrl} target="_blank" rel="noreferrer">Open original page</a>}
            </div>
          </div>
        )}
      </div>
      <button className="x" aria-label={`Remove ${s.title}`} onClick={() => onRemove(s.id)}>×</button>
    </li>
  );
}

export default function Sidebar({ sources, open, onClose, onFiles, onToggle, onRemove, onRetry, onSelectAll, onSearch, searching, collapsed, onCollapse }) {
  const input = useRef(null);
  const used = sources.filter((s) => s.on && s.status === "ready").length;
  const pending = sources.some((s) => s.status === "queued" || s.status === "processing");
  const failed = sources.some((s) => s.status === "failed");
  return (
    <aside className={`side ${open ? "open" : ""} ${collapsed ? "collapsed" : ""}`} aria-label="Sources">
      <div className="strip">
        <button className="ghost strip-btn" onClick={() => onCollapse(false)} aria-label="Show sources" title="Show sources">
          <PanelLeftOpen size={16} aria-hidden="true" />
        </button>
        <span className="strip-count" aria-label={`${sources.length} sources`}>{sources.length}</span>
        {(pending || failed) && (
          <span
            className={`strip-dot ${pending ? "busy" : "failed"}`}
            role="img"
            aria-label={pending ? "Some papers are still being read" : "Some papers failed"}
            title={pending ? "Some papers are still being read" : "Some papers failed"}
          />
        )}
      </div>
      <div className="side-h">
        <h2>Sources</h2>
        <span className="count">{sources.length ? `${used} of ${sources.length} in use` : ""}</span>
        <button className="ghost collapse" onClick={() => onCollapse(true)} aria-label="Hide sources" title="Hide sources">
          <PanelLeftClose size={16} aria-hidden="true" />
        </button>
        <button className="ghost close" onClick={onClose} aria-label="Close sources">×</button>
      </div>
      <div className="drop">
        <b>Drop PDFs anywhere</b>
        <div>
          or <button className="link" onClick={() => input.current.click()}>browse files</button>
        </div>
        <input ref={input} type="file" accept=".pdf" multiple hidden onChange={(e) => { onFiles(e.target.files); e.target.value = ""; }} />
      </div>
      {(!searching || sources.length > 1) && (
        <div className="tools">
          {!searching && <button className="ghost" onClick={onSearch}>Find papers</button>}
          {sources.length > 1 && (
            <button className="ghost" onClick={() => onSelectAll(used < sources.length)}>
              {used < sources.length ? "Select all" : "Clear all"}
            </button>
          )}
        </div>
      )}
      <ul className="list">
        {sources.length === 0 && <li className="empty">No sources yet.</li>}
        {sources.map((s) => (
          <SourceRow key={s.id} s={s} onToggle={onToggle} onRemove={onRemove} onRetry={onRetry} />
        ))}
      </ul>
    </aside>
  );
}