import { useEffect } from "react";

// toast = { message, action?: { label, run }, ms? }. Parent passes a stable onClose.
export default function Toast({ toast, onClose }) {
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(onClose, toast.ms ?? 6000);
    return () => clearTimeout(t);
  }, [toast, onClose]);

  if (!toast) return null;
  return (
    <div className="toast" role="status">
      <span>{toast.message}</span>
      {toast.action && (
        <button className="link" onClick={() => { toast.action.run(); onClose(); }}>
          {toast.action.label}
        </button>
      )}
      <button className="x" aria-label="Dismiss" onClick={onClose}>×</button>
    </div>
  );
}