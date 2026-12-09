import { useEffect, useRef, useState } from "react";

const SUGGESTIONS = ["Summarise the main contribution", "Compare the methods used", "What are the limitations?"];

function Message({ m, onCite, onRetry }) {
  if (m.role === "user") return <div className="msg u">{m.text}</div>;
  if (m.kind === "none")
    return (
      <div className="msg a">
        <div className="note">
          I couldn’t find this in the sources you selected. Tick more sources on the left, or add a paper that covers it.
        </div>
      </div>
    );
  if (m.kind === "error")
    return (
      <div className="msg a">
        <div className="note">Something went wrong getting an answer. <button className="link" onClick={() => onRetry(m.retryText)}>Try again</button></div>
      </div>
    );
  return (
    <div className="msg a">
      {m.paragraphs.map((p, i) => (
        <p key={i}>
          {p.text}
          {p.cite && (
            <button className="cite" onClick={() => onCite(p.cite)} aria-label={`Open source ${p.cite.n}`}>
              {p.cite.n}
            </button>
          )}
        </p>
      ))}
    </div>
  );
}

export default function Chat({ messages, busy, sources, onAsk, onCite, onSearch, onFiles }) {
  const [text, setText] = useState("");
  const end = useRef(null);
  const ready = sources.filter((s) => s.on && s.status === "ready").length;

  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, busy]);

  const send = () => { onAsk(text); setText(""); };

  return (
    <>
      <div className="chat">
        <div className="col">
          {messages.length === 0 && (
            <div className="hello">
              <h2>What are you trying to understand?</h2>
              <p>{sources.length === 0 ? "Add a paper to get started. Answers come only from your sources, with a link back to each one." : "Answers come only from the sources you tick on the left, with a link back to each one."}</p>
              {sources.length === 0 ? (
                <div className="sug">
                  <button onClick={onSearch}>Find papers</button>
                  <label className="sugbtn">
                    Upload a PDF
                    <input type="file" accept=".pdf" hidden onChange={(e) => onFiles(e.target.files)} />
                  </label>
                </div>
              ) : (
                <div className="sug">{SUGGESTIONS.map((s) => <button key={s} onClick={() => onAsk(s)}>{s}</button>)}</div>
              )}
            </div>
          )}
          {messages.map((m, i) => <Message key={i} m={m} onCite={onCite} onRetry={onAsk} />)}
          {busy && <div className="msg a" aria-live="polite"><div className="skel" /><div className="skel short" /></div>}
          <div ref={end} />
        </div>
      </div>
      <div className="composer">
        <div className="box">
          <textarea
            rows={1}
            value={text}
            placeholder="Ask about your sources"
            aria-label="Ask about your sources"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
          />
          <button className="send" disabled={busy || !text.trim()} onClick={send}>Ask</button>
        </div>
        <div className="hint">{ready ? `Answering from ${ready} source${ready > 1 ? "s" : ""}` : "No sources selected. Add or tick a source to get cited answers."}</div>
      </div>
    </>
  );
}