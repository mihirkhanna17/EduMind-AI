"use client";

import { AnimatePresence, motion } from "framer-motion";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  chat,
  fetchWebImage,
  generateDiagram,
  getPlan,
  getSimulation,
  getStoredLesson,
  openBranch,
  streamLesson,
  uploadImage,
  type PlanEntry,
  type VisualSuggestion,
} from "@/lib/api";
import { mdToHtml } from "@/lib/markdown";
import type { Diagram, LessonBlock, MaterialSource } from "@/lib/types";
import type { PlacedNode } from "./canvas/layout";
import type { PanelItem } from "./SidePanel";
import AssessmentPanel from "./AssessmentPanel";
import DiagramViewer from "./DiagramViewer";
import MaterialReader from "./MaterialReader";
import TutorReply from "./TutorReply";

const BLOCK_LABELS: Record<string, string> = {
  intuition: "Intuition",
  analogy: "Analogy",
  theory: "Theory",
  real_world_example: "In the real world",
  counter_example: "Where it breaks",
  interactive_question: "Your turn",
  summary: "Takeaways",
};

interface Props {
  userId: number;
  sessionId: number;
  subject: string;
  concept: PlacedNode | null;
  onSpawnExtra: (extra: Omit<PanelItem, "key">) => void;
  onGraphChanged: () => void;
  onSelectConcept: (conceptId: number) => void;
  onSelectConceptByName: (name: string) => void;
  onOpenMap: () => void;
  onBlocksReady: (firstBlockId: number | null) => void;
}

export default function LessonPanel({
  userId,
  sessionId,
  subject,
  concept,
  onSpawnExtra,
  onGraphChanged,
  onSelectConcept,
  onSelectConceptByName,
  onOpenMap,
  onBlocksReady,
}: Props) {
  const [tab, setTab] = useState<"lesson" | "quiz">("lesson");
  const [blocks, setBlocks] = useState<LessonBlock[]>([]);
  const [sources, setSources] = useState<MaterialSource[]>([]);
  const [readerSource, setReaderSource] = useState<MaterialSource | null>(null);
  const [hasMaterial, setHasMaterial] = useState(false);
  const [lessonError, setLessonError] = useState<string | null>(null);
  const [restored, setRestored] = useState(false);
  const [streamText, setStreamText] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [visualQ, setVisualQ] = useState("");
  const [visualOpen, setVisualOpen] = useState(false);
  const [chatLog, setChatLog] = useState<{ role: "user" | "bot"; content: string }[]>([]);
  const [sendingChat, setSendingChat] = useState(false);
  const [chatInput, setChatInput] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [plan, setPlan] = useState<PlanEntry[]>([]);
  const [visualSuggestion, setVisualSuggestion] = useState<VisualSuggestion | null>(null);
  const [inlineDiagrams, setInlineDiagrams] = useState<Diagram[]>([]);
  const pendingTeach = useRef(false);
  const lessonRequest = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const chatEnd = useRef<HTMLDivElement>(null);
  const chatKey = `edumind.chat.${userId}.${subject}`;

  /* ── persistence: chat survives reloads; lessons restore from the DB ── */

  useEffect(() => {
    try {
      const saved = localStorage.getItem(chatKey);
      const parsed = saved ? JSON.parse(saved) : [];
      setChatLog(Array.isArray(parsed) ? parsed.filter(
        (message) => message && (message.role === "user" || message.role === "bot") && typeof message.content === "string",
      ) : []);
    } catch {
      setChatLog([]);
    }
  }, [chatKey]);

  const refreshPlan = useCallback(() => {
    getPlan(userId, subject).then((r) => setPlan(r.plan)).catch(() => {});
  }, [userId, subject]);

  useEffect(refreshPlan, [refreshPlan]);

  // On selecting a concept: restore its last stored lesson (no model call),
  // or auto-teach if the "Continue" flow queued it.
  useEffect(() => {
    setBlocks([]);
    setSources([]);
    setHasMaterial(false);
    setLessonError(null);
    setStreaming(false);
    setRestored(false);
    setInlineDiagrams([]);
    setVisualSuggestion(null);
    onBlocksReady(null);
    if (!concept) return;
    const cancel = () => {
      lessonRequest.current?.abort();
      lessonRequest.current = null;
    };
    if (pendingTeach.current) {
      pendingTeach.current = false;
      void teach(concept.id);
      return cancel;
    }
    const request = new AbortController();
    lessonRequest.current = request;
    getStoredLesson(userId, concept.id, request.signal)
      .then((r) => {
        if (request.signal.aborted) return;
        setHasMaterial(r.has_material);
        setSources(r.sources);
        if (r.blocks.length) {
          setBlocks(r.blocks);
          setRestored(true);
          onBlocksReady(r.blocks[0].id);
        }
      })
      .catch(() => {});
    return cancel;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [concept?.id, userId, sessionId]);

  useEffect(() => {
    chatEnd.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatLog, sendingChat]);

  async function teach(conceptId?: number, refresh = false) {
    const id = conceptId ?? concept?.id;
    if (!id) return;
    lessonRequest.current?.abort();
    const request = new AbortController();
    lessonRequest.current = request;
    setBlocks([]);
    setSources([]);
    setLessonError(null);
    setRestored(false);
    setStreamText("");
    setVisualSuggestion(null);
    onBlocksReady(null);
    setStreaming(true);
    try {
      const done = await streamLesson(
        userId,
        sessionId,
        id,
        (text, replace) => {
          if (!request.signal.aborted) setStreamText((prev) => (replace ? text : prev + text));
        },
        (suggestion) => {
          if (request.signal.aborted) return;
          // the agent judges image & simulation independently — both can fire
          if (suggestion.image) {
            void autoFetchDiagram(suggestion.image_query, id, request.signal);
          }
          if (suggestion.simulation) {
            setVisualSuggestion(suggestion); // simulations are heavier → one-click chip
          }
        },
        request.signal,
        refresh,
      );
      if (request.signal.aborted) return;
      setBlocks(done.blocks);
      setSources(done.sources);
      setHasMaterial(done.sources.length > 0);
      setStreamText("");
      if (done.blocks.length) onBlocksReady(done.blocks[0].id);
      onGraphChanged();
      refreshPlan();
    } catch (e) {
      if (!request.signal.aborted) setLessonError((e as Error).message);
    } finally {
      if (!request.signal.aborted) setStreaming(false);
    }
  }

  /* auto-sourced visual: try a real web image, fall back to drawing a schematic */
  async function autoFetchDiagram(query: string, conceptId: number, signal: AbortSignal) {
    setBusy("visual");
    try {
      let d: Diagram;
      try {
        d = await fetchWebImage(query, conceptId);
      } catch {
        if (signal.aborted) return;
        d = await generateDiagram(query, conceptId);
      }
      if (signal.aborted) return;
      setInlineDiagrams((ds) => [...ds, d]); // straight into the main chat
      onSpawnExtra({ kind: "diagram", conceptId, diagram: d }); // and the workspace
    } catch {
      /* visual is a bonus — never fail the lesson over it */
    } finally {
      setBusy(null);
    }
  }

  /* the visualization-need agent suggested a simulation — one click accepts */
  async function acceptVisual() {
    if (!visualSuggestion || !concept) return;
    setVisualSuggestion(null);
    await simulate();
  }

  /* crop/region "Go deeper" → real branch anchored to this lesson */
  async function branchFromContext(context: string) {
    if (!blocks.length) return;
    setBusy("branch");
    try {
      const r = await openBranch({
        user_id: userId,
        session_id: sessionId,
        parent_block_id: blocks[0].id,
        question: `Go deeper on this part of the diagram — ${context.slice(0, 300)}`,
      });
      onSpawnExtra({ kind: "branch", conceptId: concept?.id, branch: r });
    } finally {
      setBusy(null);
    }
  }

  function teachByName(name: string) {
    if (concept?.name.toLowerCase() === name.toLowerCase()) {
      void teach(concept.id);
      return;
    }
    pendingTeach.current = true;
    onSelectConceptByName(name);
  }

  async function branchFromReply(question: string, quote: string, reply: string, blockId?: number) {
    const branch = await openBranch({
      user_id: userId,
      session_id: sessionId,
      concept_id: concept?.id,
      parent_block_id: blockId,
      source_text: quote || undefined,
      source_reply: blockId ? undefined : reply,
      question,
    });
    onSpawnExtra({ kind: "branch", conceptId: concept?.id, branch });
  }

  async function simulate() {
    if (!concept) return;
    setBusy("sim");
    setLessonError(null);
    try {
      const sim = await getSimulation(userId, concept.id);
      onSpawnExtra({ kind: "simulation", conceptId: concept.id, simulation: sim });
    } catch (e) {
      setLessonError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function visual(kind: "fetch" | "generate") {
    const q = visualQ.trim() || concept?.name || "";
    if (!q) return;
    setBusy("visual");
    try {
      const d =
        kind === "fetch"
          ? await fetchWebImage(q, concept?.id)
          : await generateDiagram(q, concept?.id);
      onSpawnExtra({ kind: "diagram", conceptId: concept?.id, diagram: d });
      setVisualOpen(false);
      setVisualQ("");
    } catch (e) {
      setLessonError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function onUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy("visual");
    setLessonError(null);
    try {
      const d = await uploadImage(file, concept?.id);
      onSpawnExtra({ kind: "diagram", conceptId: concept?.id, diagram: d });
    } catch (err) {
      setLessonError((err as Error).message);
    } finally {
      setBusy(null);
      e.target.value = "";
    }
  }

  async function sendChat() {
    const text = chatInput.trim();
    if (!text || sendingChat) return;
    const pending = [...chatLog, { role: "user" as const, content: text }];
    setChatInput("");
    setChatLog(pending);
    setSendingChat(true);
    setLessonError(null);
    try {
      const result = await chat({
        user_id: userId,
        session_id: sessionId,
        subject,
        message: text,
        concept_id: concept?.id ?? null,
        history: chatLog.slice(-10).map((message) => ({ ...message, content: message.content.slice(-24000) })),
        lesson_context: blocks.map((block) => block.content).join("\n\n").slice(0, 16000),
      });
      const next = [...pending, { role: "bot" as const, content: result.response }].slice(-60);
      setChatLog(next);
      try { localStorage.setItem(chatKey, JSON.stringify(next)); } catch {}
      if (result.mode === "assess") setTab("quiz");
      if (["assess", "revise", "end_session"].includes(result.mode)) onGraphChanged();
    } catch (e) {
      setChatLog(chatLog);
      setChatInput((current) => current || text);
      setLessonError((e as Error).message);
    } finally {
      setSendingChat(false);
    }
  }

  /* "what next" from the deterministic plan */
  const upNext = plan.filter((p) => p.status === "ready" && p.concept_id !== concept?.id).slice(0, 3);

  function continueTo(entry: PlanEntry) {
    pendingTeach.current = true;
    onSelectConcept(entry.concept_id);
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      {/* header */}
      <div style={{ padding: "14px 18px 0" }}>
        <div style={{ fontSize: 11.5, fontWeight: 700, letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--ink-3)" }}>
          {concept ? concept.name : "No concept selected"}
        </div>
        <div style={{ display: "flex", gap: 6, margin: "10px 0" }}>
          {(["lesson", "quiz"] as const).map((t) => (
            <button
              key={t}
              className="btn"
              onClick={() => setTab(t)}
              style={{
                padding: "5px 14px",
                fontSize: 13,
                background: tab === t ? "var(--accent-dim)" : "transparent",
                borderColor: tab === t ? "var(--accent)" : "var(--border)",
                color: tab === t ? "var(--accent-strong)" : "var(--ink-2)",
              }}
            >
              {t === "lesson" ? "Lesson" : "Diagnostic"}
            </button>
          ))}
        </div>
      </div>

      {/* body */}
      <div style={{ flex: 1, overflowY: "auto", padding: "0 18px 18px" }}>
        {tab === "quiz" ? (
          <AssessmentPanel
            userId={userId}
            subject={subject}
            onFinished={() => {
              onGraphChanged();
              refreshPlan();
            }}
            onTeach={(name) => {
              setTab("lesson");
              teachByName(name);
            }}
          />
        ) : (
          <>
            {/* study plan strip — always visible so "what next" needs no asking */}
            {upNext.length > 0 && (
              <div className="card" style={{ padding: "10px 12px", marginBottom: 12 }}>
                <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ink-3)", marginBottom: 7 }}>
                  Up next in your plan
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {upNext.map((p, i) => (
                    <button
                      key={p.concept_id}
                      className="chip"
                      onClick={() => continueTo(p)}
                      title={p.prerequisites.length ? `builds on ${p.prerequisites.join(", ")}` : "no prerequisites"}
                      style={{
                        cursor: "pointer",
                        border: "1px solid",
                        borderColor: i === 0 ? "var(--accent)" : "transparent",
                        background: i === 0 ? "var(--accent-dim)" : "var(--surface-3)",
                        color: i === 0 ? "var(--accent-strong)" : "var(--ink-2)",
                        padding: "6px 12px",
                      }}
                    >
                      {i === 0 ? "▶ " : ""}{p.name}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {!concept ? (
              <div style={{ color: "var(--ink-2)", fontSize: 14 }}>
                Hit <b>▶</b> above and Edumind walks you through your plan in order — or{" "}
                <button className="btn" onClick={onOpenMap} style={{ padding: "3px 10px", fontSize: 13 }}>
                  🗺 open the map
                </button>{" "}
                to pick a concept yourself.
              </div>
            ) : (
              <>
                {/* action bar */}
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
                  <button
                    className="btn btn-primary"
                    onClick={() => teach(undefined, blocks.length > 0)}
                    disabled={streaming}
                    title={blocks.length ? "Generate a brand-new lesson for this topic" : undefined}
                    style={{ fontSize: 13 }}
                  >
                    {streaming ? "Teaching…" : blocks.length ? "↻ Start fresh" : hasMaterial ? "Teach from my materials" : "Teach me this"}
                  </button>
                  <button className="btn" onClick={simulate} disabled={busy === "sim"} style={{ fontSize: 13 }}>
                    {busy === "sim" ? "Building…" : "⚙ Simulate"}
                  </button>
                  <button className="btn" onClick={() => setVisualOpen((v) => !v)} style={{ fontSize: 13 }}>
                    ◫ Visualize
                  </button>
                </div>


                {sources.length > 0 && (
                  <div className="card" style={{ padding: "12px 14px", marginBottom: 12, fontSize: 13 }}>
                    <h3 style={{ fontSize: 14, margin: "0 0 6px" }}>Course material used</h3>
                    {sources.map((source, index) => (
                      <button key={source.chunk_id} type="button" className="material-citation"
                        onClick={() => setReaderSource(source)}>
                        [{index + 1}] {source.filename}
                        {source.location !== null && ` · ${source.source_type === "pdf" ? "Page" : "Slide"} ${source.location}`}
                      </button>
                    ))}
                  </div>
                )}
                {readerSource && (
                  <MaterialReader documentId={readerSource.document_id} filename={readerSource.filename}
                    initialPage={readerSource.location ?? 1} onClose={() => setReaderSource(null)} />
                )}

                <AnimatePresence>
                  {visualOpen && (
                    <motion.div
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: "auto" }}
                      exit={{ opacity: 0, height: 0 }}
                      className="card"
                      style={{ padding: 12, marginBottom: 12, overflow: "hidden" }}
                    >
                      <input
                        className="input"
                        placeholder={`e.g. "${concept.name} labelled diagram"`}
                        value={visualQ}
                        onChange={(e) => setVisualQ(e.target.value)}
                        style={{ fontSize: 13, marginBottom: 8 }}
                      />
                      <div style={{ display: "flex", gap: 6 }}>
                        <button className="btn" onClick={() => visual("fetch")} disabled={busy === "visual"} style={{ fontSize: 12.5 }}>
                          Fetch real image
                        </button>
                        <button className="btn" onClick={() => visual("generate")} disabled={busy === "visual"} style={{ fontSize: 12.5 }}>
                          Draw schematic
                        </button>
                        <button className="btn" onClick={() => fileInput.current?.click()} disabled={busy === "visual"} style={{ fontSize: 12.5 }}>
                          Upload
                        </button>
                        <input ref={fileInput} type="file" accept="image/*" hidden onChange={onUpload} />
                      </div>
                      {busy === "visual" && (
                        <div style={{ fontSize: 12.5, color: "var(--ink-3)", marginTop: 8 }}>
                          Sourcing & segmenting regions (one-time vision pass)…
                        </div>
                      )}
                    </motion.div>
                  )}
                </AnimatePresence>

                {restored && blocks.length > 0 && (
                  <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 8 }}>
                    ↺ Restored your last lesson on this concept
                  </div>
                )}

                {streaming && (
                  <div className="card markdown" style={{ padding: 14, fontSize: 14, color: "var(--ink-2)", maxHeight: 300, overflowY: "auto" }}
                    dangerouslySetInnerHTML={{ __html: mdToHtml(streamText.replace(/<<<\s*section_\d+\s*>>>/g, "") || "Planning your lesson…") }} />
                )}

                {!streaming &&
                  blocks.map((b, i) => (
                    <motion.div
                      key={b.id}
                      initial={{ opacity: 0, y: 12 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: i * 0.05 }}
                      className="card"
                      style={{ padding: "14px 16px", marginBottom: 10, position: "relative" }}
                    >
                      {b.type !== "section" && (
                        <div style={{ fontSize: 11, fontWeight: 700, color: "var(--ink-3)", marginBottom: 6 }}>
                          {BLOCK_LABELS[b.type] ?? b.type}
                        </div>
                      )}
                      <TutorReply content={b.content} style={{ fontSize: 14, color: "var(--ink-2)" }}
                        citationCount={sources.length} onCitation={(index) => setReaderSource(sources[index] ?? null)}
                        onBranch={(question, quote, reply) => branchFromReply(question, quote, reply, b.id)} />
                    </motion.div>
                  ))}

                {/* the visualization-need agent thinks this is better seen */}
                <AnimatePresence>
                  {!streaming && visualSuggestion && (
                    <motion.div
                      initial={{ opacity: 0, y: 8 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0 }}
                      className="card"
                      style={{
                        padding: "10px 14px",
                        marginBottom: 10,
                        display: "flex",
                        alignItems: "center",
                        gap: 10,
                        borderColor: "var(--accent)",
                        background: "var(--accent-dim)",
                      }}
                    >
                      <span style={{ fontSize: 13.5, color: "var(--accent-strong)" }}>
                        This topic is better <b>seen</b> than read — want an interactive simulation?
                      </span>
                      <button
                        className="btn btn-primary"
                        onClick={acceptVisual}
                        disabled={busy === "visual" || busy === "sim"}
                        style={{ marginLeft: "auto", fontSize: 12.5, padding: "5px 12px" }}
                      >
                        {busy === "visual" || busy === "sim" ? "Building…" : "Show me"}
                      </button>
                      <button className="btn btn-ghost" onClick={() => setVisualSuggestion(null)} style={{ padding: "2px 8px", fontSize: 13 }}>
                        ×
                      </button>
                    </motion.div>
                  )}
                </AnimatePresence>

                {/* auto-sourced diagrams — shown right in the main chat */}
                {!streaming && busy === "visual" && (
                  <div className="card" style={{ padding: "10px 14px", marginBottom: 10, fontSize: 13, color: "var(--ink-3)" }}>
                    ◫ This topic teaches better with a diagram — fetching one…
                  </div>
                )}
                {!streaming &&
                  inlineDiagrams.map((d) => (
                    <motion.div
                      key={d.diagram_id}
                      initial={{ opacity: 0, y: 12 }}
                      animate={{ opacity: 1, y: 0 }}
                      className="card"
                      style={{ padding: 12, marginBottom: 10 }}
                    >
                      <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.09em", textTransform: "uppercase", color: "var(--series-3)", marginBottom: 8 }}>
                        ◫ visual — sourced automatically ({d.source})
                      </div>
                      <DiagramViewer diagram={d} onBranch={branchFromContext} />
                    </motion.div>
                  ))}

                {/* continue flow — the plan drives the next step automatically */}
                {!streaming && blocks.length > 0 && upNext.length > 0 && (
                  <button className="btn" onClick={() => continueTo(upNext[0])} style={{ width: "100%", justifyContent: "center", fontSize: 13.5, marginTop: 4 }}>
                    Continue → {upNext[0].name}
                  </button>
                )}
              </>
            )}

            {lessonError && <p role="alert" style={{ color: "var(--critical)", fontSize: 13 }}>{lessonError}</p>}
            {/* chat transcript */}
            {chatLog.length > 0 && (
              <div style={{ marginTop: 14, display: "flex", flexDirection: "column", gap: 8 }}>
                {chatLog.map((message, index) => (
                  <div key={index} style={{
                    alignSelf: message.role === "user" ? "flex-end" : "flex-start",
                    maxWidth: "92%",
                    padding: "8px 12px",
                    borderRadius: 10,
                    fontSize: 13.5,
                    background: message.role === "user" ? "var(--accent-dim)" : "var(--surface-2)",
                    color: message.role === "user" ? "var(--accent-strong)" : "var(--ink-2)",
                  }}>
                    {message.role === "bot" ? (
                      <TutorReply content={message.content} onBranch={branchFromReply} />
                    ) : (
                      <div className="markdown" dangerouslySetInnerHTML={{ __html: mdToHtml(message.content) }} />
                    )}
                  </div>
                ))}
                {sendingChat && <div role="status" style={{ fontSize: 12.5, color: "var(--ink-3)" }}>Working through your question?</div>}
                <div ref={chatEnd} />
              </div>
            )}
          </>
        )}
      </div>

      {/* chat bar */}
      <div style={{ display: "flex", gap: 8, padding: 14, borderTop: "1px solid var(--border)" }}>
        <input
          className="input"
          placeholder="Ask anything — on-topic or not, Edumind answers what you asked…"
          value={chatInput}
          onChange={(e) => setChatInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && sendChat()}
        />
        <button className="btn btn-primary" onClick={sendChat} disabled={sendingChat || !chatInput.trim()}>
          ↑
        </button>
      </div>
    </div>
  );
}
