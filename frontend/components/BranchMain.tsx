"use client";

import { useEffect, useRef, useState } from "react";
import { branchHistory, continueBranch } from "@/lib/api";
import { mdToHtml } from "@/lib/markdown";
import type { BranchInfo } from "@/lib/types";
import TutorReply, { type ReplyBranch } from "./TutorReply";

interface Props {
  branch: BranchInfo & { response?: string };
  onBack: () => void; // return to the lesson
  onBranch: ReplyBranch;
}

/** A branch promoted to the main conversation — full-width thread with its
 * own input; the lesson is one click away and unchanged (separate thread). */
export default function BranchMain({ branch, onBack, onBranch }: Props) {
  const [messages, setMessages] = useState<{ role: string; content: string }[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    setMessages([
      { role: "user", content: branch.question },
      ...(branch.response ? [{ role: "bot", content: branch.response }] : []),
    ]);
    branchHistory(branch.branch_id)
      .then((r) => {
        if (active && r.messages.length > 1) {
          setMessages((current) => current.length <= 2 ? r.messages : current);
        }
      })
      .catch(() => {});
    return () => { active = false; };
  }, [branch.branch_id, branch.question, branch.response]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setError(null);
    setMessages((m) => [...m, { role: "user", content: text }]);
    setBusy(true);
    try {
      const r = await continueBranch(branch.branch_id, text);
      setMessages((m) => [...m, { role: "bot", content: r.response }]);
    } catch (err) {
      setMessages((current) => current.slice(0, -1));
      setInput((current) => current || text);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "14px 18px 10px" }}>
        <button className="btn" onClick={onBack} style={{ fontSize: 13 }}>
          ← Lesson
        </button>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.09em", textTransform: "uppercase", color: "var(--accent-strong)" }}>
            ⑂ branch
          </div>
          <div style={{ fontSize: 14.5, fontWeight: 650, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {branch.question}
          </div>
        </div>
      </div>

      <div ref={scroller} style={{ flex: 1, overflowY: "auto", padding: "8px 18px", display: "flex", flexDirection: "column", gap: 10 }}>
        {messages.map((m, i) => (
          <div
            key={i}
            style={{
              alignSelf: m.role === "user" ? "flex-end" : "flex-start",
              maxWidth: "86%",
              padding: "10px 14px",
              borderRadius: 12,
              fontSize: 14,
              background: m.role === "user" ? "var(--accent-dim)" : "var(--surface)",
              border: m.role === "user" ? "none" : "1px solid var(--border)",
              color: m.role === "user" ? "var(--accent-strong)" : "var(--ink-2)",
            }}
          >
            {m.role === "bot" ? (
              <TutorReply content={m.content} onBranch={onBranch} />
            ) : (
              <div className="markdown" dangerouslySetInnerHTML={{ __html: mdToHtml(m.content) }} />
            )}
          </div>
        ))}
        {busy && <div style={{ fontSize: 13, color: "var(--ink-3)" }}>thinking…</div>}
        {error && <p role="alert" style={{ color: "var(--critical)", fontSize: 13 }}>{error}</p>}
      </div>

      <div style={{ display: "flex", gap: 8, padding: 14, borderTop: "1px solid var(--border)" }}>
        <input
          className="input"
          autoFocus
          placeholder="Continue this branch…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && send()}
        />
        <button className="btn btn-primary" onClick={send} disabled={busy || !input.trim()}>
          ↑
        </button>
      </div>
    </div>
  );
}
