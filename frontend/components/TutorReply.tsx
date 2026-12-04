"use client";

import { useRef, useState, type CSSProperties, type FormEvent } from "react";
import { mdToHtml } from "@/lib/markdown";

export type ReplyBranch = (question: string, selectedText: string, reply: string) => Promise<void>;

interface Props {
  content: string;
  onBranch: ReplyBranch;
  style?: CSSProperties;
  citationCount?: number;
  onCitation?: (index: number) => void;
}

/** A selectable tutor reply with a question attached to the selection or the whole reply. */
export default function TutorReply({ content, onBranch, style, citationCount, onCitation }: Props) {
  const body = useRef<HTMLDivElement>(null);
  const [selectedText, setSelectedText] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function captureSelection() {
    const selection = window.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return;
    const range = selection.getRangeAt(0);
    if (!body.current?.contains(range.startContainer) || !body.current.contains(range.endContainer)) return;
    const quote = selection.toString().trim().slice(0, 1800);
    if (quote.length < 3) return;
    setSelectedText(quote);
    setError(null);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim() || busy || selectedText === null) return;
    setBusy(true);
    setError(null);
    try {
      const reply = content.length > 12000 ? `${content.slice(0, 9900)}\n…\n${content.slice(-2000)}` : content;
      await onBranch(question.trim(), selectedText, reply);
      setQuestion("");
      setSelectedText(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={style}>
      <div
        ref={body}
        className="markdown"
        onPointerUp={captureSelection}
        onKeyUp={captureSelection}
        onClick={onCitation ? (event) => {
          const citation = (event.target as HTMLElement).closest<HTMLButtonElement>("button[data-citation]");
          if (citation) onCitation(Number(citation.dataset.citation) - 1);
        } : undefined}
        dangerouslySetInnerHTML={{ __html: mdToHtml(content, citationCount) }}
      />
      {selectedText === null ? (
        <button type="button" className="btn btn-ghost" style={{ fontSize: 12, marginTop: 6 }}
          onClick={() => { setSelectedText(""); setError(null); }}>
          Ask about this
        </button>
      ) : (
        <form onSubmit={submit} style={{ marginTop: 10 }}>
          {selectedText && (
            <blockquote style={{ margin: "0 0 8px", paddingLeft: 10, borderLeft: "2px solid var(--accent)", color: "var(--ink-2)", fontSize: 13 }}>
              {selectedText}
            </blockquote>
          )}
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <input className="input" aria-label="Question about this reply" placeholder="Ask about this…"
              value={question} onChange={(event) => setQuestion(event.target.value)}
              style={{ flex: "1 1 140px", minWidth: 0, padding: "7px 10px", fontSize: 13 }} />
            <button type="submit" className="btn btn-primary" disabled={busy || !question.trim()} style={{ fontSize: 12 }}>
              {busy ? "Opening…" : "Open branch"}
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} style={{ fontSize: 12 }}
              onClick={() => { setSelectedText(null); setQuestion(""); }}>
              Cancel
            </button>
          </div>
          {error && <p role="alert" style={{ color: "var(--critical)", fontSize: 13 }}>{error}</p>}
        </form>
      )}
    </div>
  );
}
