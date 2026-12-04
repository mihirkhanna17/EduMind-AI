"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type PointerEvent } from "react";
import {
  ApiError, askReaderPage, attachReaderOriginal, getReaderDocument, getReaderPage, login,
  type PageRegion, type ReaderDocument, type ReaderPage, type ReaderTurn,
} from "@/lib/api";
import { mdToHtml } from "@/lib/markdown";
import { loadUser, saveUser } from "@/lib/session";
import styles from "./MaterialReader.module.css";

interface Props {
  documentId: number;
  filename: string;
  initialPage?: number;
  onClose: () => void;
}

type Point = [number, number];

function box(start: Point, end: Point): PageRegion {
  return [
    Math.min(start[0], end[0]), Math.min(start[1], end[1]),
    Math.abs(start[0] - end[0]), Math.abs(start[1] - end[1]),
  ];
}

function pointerPoint(event: PointerEvent<HTMLDivElement>): Point {
  const rect = event.currentTarget.getBoundingClientRect();
  const clamp = (value: number) => Math.max(0, Math.min(1, value));
  return [clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)];
}

export default function MaterialReader({ documentId, filename, initialPage = 1, onClose }: Props) {
  const titleId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const pageInput = useRef<HTMLInputElement>(null);
  const preview = useRef<HTMLDivElement>(null);
  const extractedText = useRef<HTMLDivElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const questionInput = useRef<HTMLTextAreaElement>(null);
  const request = useRef<AbortController | null>(null);
  const drag = useRef<Point | null>(null);
  const [user, setUser] = useState(loadUser);
  const [token, setToken] = useState(user?.access_token ?? "");
  const [password, setPassword] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [document, setDocument] = useState<ReaderDocument | null>(null);
  const [page, setPage] = useState(initialPage);
  const [loaded, setLoaded] = useState<{ number: number; data: ReaderPage } | null>(null);
  const [retry, setRetry] = useState(0);
  const [viewError, setViewError] = useState("");
  const [attachError, setAttachError] = useState("");
  const [attaching, setAttaching] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [areaMode, setAreaMode] = useState(false);
  const [region, setRegion] = useState<PageRegion | null>(null);
  const [drawing, setDrawing] = useState<PageRegion | null>(null);
  const [quote, setQuote] = useState("");
  const [question, setQuestion] = useState("");
  const [askError, setAskError] = useState("");
  const [pending, setPending] = useState<{ page: number; question: string } | null>(null);
  const [chats, setChats] = useState<Record<number, ReaderTurn[]>>({});
  const data = loaded?.number === page ? loaded.data : null;
  const messages = chats[page];
  const unit = document?.source_type === "pdf" ? "Page" : "Slide";
  const selection = drawing ?? region;

  useEffect(() => {
    const modal = dialog.current;
    modal?.showModal();
    return () => {
      modal?.close();
      request.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    getReaderDocument(token, documentId, controller.signal).then((result) => {
      setPage((number) => Math.min(number, result.page_count));
      setDocument(result);
    }).catch((error: Error) => {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) setToken("");
      else setViewError(error.message);
    });
    return () => controller.abort();
  }, [token, documentId, retry]);

  useEffect(() => {
    if (!token || !document) return;
    const controller = new AbortController();
    getReaderPage(token, documentId, page, controller.signal).then((result) => {
      setLoaded({ number: page, data: result });
    }).catch((error: Error) => {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) {
        setDocument(null);
        setLoaded(null);
        setToken("");
      } else setViewError(error.message);
    });
    return () => controller.abort();
  }, [token, documentId, document, page]);

  useEffect(() => {
    if (thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [page, messages, pending]);

  function goTo(number: number) {
    if (!document || !Number.isFinite(number)) return;
    const next = Math.max(1, Math.min(document.page_count, number));
    if (pageInput.current) pageInput.current.value = String(next);
    if (next === page) return;
    setViewError("");
    setAreaMode(false);
    setRegion(null);
    setDrawing(null);
    drag.current = null;
    setQuote("");
    setQuestion("");
    setAskError("");
    preview.current?.scrollTo(0, 0);
    setPage(next);
  }

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!user || signingIn) return;
    setSigningIn(true);
    setViewError("");
    try {
      const authenticated = await login(user.email, password);
      saveUser(authenticated);
      setUser(authenticated);
      setPassword("");
      setToken(authenticated.access_token ?? "");
    } catch (error) {
      setViewError((error as Error).message);
    } finally {
      setSigningIn(false);
    }
  }

  async function restore(file: File) {
    if (!document || attaching) return;
    setAttaching(true);
    setAttachError("");
    try {
      const result = await attachReaderOriginal(token, documentId, file);
      setViewError("");
      setLoaded(null);
      setDocument({ ...document, ...result });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setLoaded(null);
        setDocument(null);
        setToken("");
      } else setAttachError((error as Error).message);
    } finally {
      setAttaching(false);
    }
  }

  function selectText() {
    const selected = window.getSelection();
    const body = extractedText.current;
    if (!selected?.rangeCount || selected.isCollapsed || !body) return;
    const range = selected.getRangeAt(0);
    if (!body.contains(range.startContainer) || !body.contains(range.endContainer)) return;
    const text = selected.toString().trim().slice(0, 2500);
    if (!text) return;
    setQuote(text);
    setRegion(null);
    setAreaMode(false);
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = question.trim();
    if (!value || pending || !data) return;
    const controller = new AbortController();
    request.current = controller;
    setPending({ page, question: value });
    setAskError("");
    try {
      const history = (messages ?? []).slice(-8).map((turn) => ({ ...turn, content: turn.content.slice(0, 6000) }));
      const reply = await askReaderPage(token, documentId, page, {
        question: value, quote: quote || undefined, region: region ?? undefined, history,
      }, controller.signal);
      setChats((previous) => ({
        ...previous,
        [page]: [...(previous[page] ?? []), { role: "user", content: value }, { role: "bot", content: reply.answer }],
      }));
      setQuestion((current) => current.trim() === value ? "" : current);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) {
        setLoaded(null);
        setDocument(null);
        setToken("");
      } else setAskError((error as Error).message);
    } finally {
      if (!controller.signal.aborted) setPending(null);
    }
  }

  return (
    <dialog ref={dialog} className={styles.reader} aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <header className={styles.header}>
        <h2 id={titleId}>{document?.filename ?? filename}</h2>
        <button type="button" className="btn" onClick={onClose}>Close reader</button>
      </header>

      {!token ? (
        <form className={styles.signIn} onSubmit={signIn}>
          <p>Sign in to open your study material{user ? " as " + user.email : ""}.</p>
          {user && (
            <>
              <input type="password" className="input" aria-label="Account password" autoComplete="current-password"
                value={password} onChange={(event) => setPassword(event.target.value)} required />
              <button className="btn btn-primary" disabled={signingIn}>{signingIn ? "Signing in…" : "Sign in"}</button>
            </>
          )}
          {viewError && <p role="alert" className={styles.error}>{viewError}</p>}
        </form>
      ) : !document ? (
        <div className={styles.signIn}>
          {viewError ? (
            <>
              <p role="alert" className={styles.error}>{viewError}</p>
              <button className="btn" onClick={() => { setViewError(""); setRetry((count) => count + 1); }}>Retry</button>
            </>
          ) : <p role="status">Opening study material…</p>}
        </div>
      ) : (
        <div className={styles.workspace}>
          <section className={styles.document} aria-label="Document preview">
            <div className={styles.toolbar}>
              <button className="btn" type="button" aria-label={"Previous " + unit.toLowerCase()}
                disabled={page <= 1} onClick={() => goTo(page - 1)}>‹</button>
              <form className={styles.pagination} onSubmit={(event) => {
                event.preventDefault();
                const entered = pageInput.current?.valueAsNumber;
                if (entered !== undefined) goTo(entered);
              }}>
                <label htmlFor={titleId + "-page"}>{unit}</label>
                <input key={page} ref={pageInput} className="input" id={titleId + "-page"} type="number"
                  min={1} max={document.page_count} defaultValue={page} onBlur={(event) => goTo(event.target.valueAsNumber)} />
                <span>of {document.page_count}</span>
              </form>
              <button className="btn" type="button" aria-label={"Next " + unit.toLowerCase()}
                disabled={page >= document.page_count} onClick={() => goTo(page + 1)}>›</button>
              {data?.image && (
                <>
                  <select className={"input " + styles.zoom} aria-label="Preview zoom" value={zoom}
                    onChange={(event) => setZoom(Number(event.target.value))}>
                    <option value={75}>75%</option><option value={100}>Fit width</option>
                    <option value={125}>125%</option><option value={150}>150%</option><option value={200}>200%</option>
                  </select>
                  <button type="button" className={"btn" + (areaMode ? " btn-primary" : "")} aria-pressed={areaMode}
                    onClick={() => setAreaMode((enabled) => !enabled)}>Select area</button>
                </>
              )}
            </div>

            <div className={styles.preview} ref={preview}>
              {viewError && (
                <div className={styles.notice}>
                  <p role="alert" className={styles.error}>{viewError}</p>
                  <button className="btn" onClick={() => { setViewError(""); setRetry((count) => count + 1); }}>Retry</button>
                </div>
              )}
              {!viewError && !data && <p className={styles.notice} role="status">Loading {unit.toLowerCase()} {page}…</p>}
              {data?.image && (
                <>
                  {areaMode && <p className={styles.hint}>Drag a box around the part you want to ask about.</p>}
                  <div className={styles.paper} style={{ width: zoom + "%" }} data-selecting={areaMode}
                    onPointerDown={(event) => {
                      if (!areaMode || event.button !== 0 || !event.isPrimary) return;
                      event.preventDefault();
                      event.currentTarget.setPointerCapture(event.pointerId);
                      drag.current = pointerPoint(event);
                      setDrawing(box(drag.current, drag.current));
                    }}
                    onPointerMove={(event) => {
                      if (drag.current && event.isPrimary) setDrawing(box(drag.current, pointerPoint(event)));
                    }}
                    onPointerUp={(event) => {
                      if (!drag.current || !event.isPrimary) return;
                      const extent = box(drag.current, pointerPoint(event));
                      drag.current = null;
                      setDrawing(null);
                      if (extent[2] < 0.005 || extent[3] < 0.005) return;
                      setRegion(extent);
                      setQuote("");
                      setAreaMode(false);
                      questionInput.current?.focus();
                    }}
                    onPointerCancel={() => { drag.current = null; setDrawing(null); }}>
                    {/* The authenticated reader returns a page encoded as a PNG. */}
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={"data:image/png;base64," + data.image} alt={unit + " " + page + " of " + document.filename}
                      draggable={false} />
                    {selection && <div className={styles.selection} style={{
                      left: selection[0] * 100 + "%", top: selection[1] * 100 + "%",
                      width: selection[2] * 100 + "%", height: selection[3] * 100 + "%",
                    }} />}
                  </div>
                </>
              )}
              {data && !data.image && (
                <div className={styles.notice}>
                  <p>{document.has_original
                    ? "The visual preview is unavailable for this file. You can study and ask about its extracted text below."
                    : "This earlier upload has saved text. Attach the original file to see the full page or slide."}</p>
                  {!document.has_original && (
                    <label className={styles.attach}>
                      {attaching ? "Attaching original…" : "Attach original file"}
                      <input type="file" accept=".pdf,.ppt,.pptx" disabled={attaching} onChange={(event) => {
                        const file = event.currentTarget.files?.[0];
                        if (file) void restore(file);
                        event.currentTarget.value = "";
                      }} />
                    </label>
                  )}
                  {attachError && <p role="alert" className={styles.error}>{attachError}</p>}
                </div>
              )}
              {data?.text && (
                <details key={page} className={styles.extracted} open={!data.image ? true : undefined}>
                  <summary>Extracted text</summary>
                  <p className={styles.hint}>Highlight a passage to attach it to your question.</p>
                  <div ref={extractedText} tabIndex={0} className={styles.pageText}
                    onPointerUp={selectText} onKeyUp={selectText}>{data.text}</div>
                </details>
              )}
            </div>
          </section>

          <section className={styles.tutor} aria-label="Page tutor">
            <header className={styles.tutorHeader}><h3>Ask EduMind</h3><span>{unit} {page}</span></header>
            <div className={styles.thread} ref={thread} role="log" aria-label={"Discussion for " + unit.toLowerCase() + " " + page}>
              {!messages?.length && pending?.page !== page && (
                <p className={styles.hint}>Ask about this {unit.toLowerCase()}, or select an area or passage to focus your question.</p>
              )}
              {messages?.map((turn, index) => turn.role === "bot" ? (
                <div key={index} className={"markdown " + styles.answer} dangerouslySetInnerHTML={{ __html: mdToHtml(turn.content) }} />
              ) : <p key={index} className={styles.question}>{turn.content}</p>)}
              {pending?.page === page && (
                <>
                  <p className={styles.question}>{pending.question}</p>
                  <p role="status" className={styles.hint}>EduMind is answering…</p>
                </>
              )}
            </div>
            <form className={styles.composer} onSubmit={ask}>
              {(quote || region) && (
                <div className={styles.context}>
                  <span>{region ? "Selected area" : quote}</span>
                  <button className="btn btn-ghost" type="button" onClick={() => { setQuote(""); setRegion(null); }}>
                    Clear selection
                  </button>
                </div>
              )}
              <textarea className="input" aria-label={"Question about this " + unit.toLowerCase()}
                placeholder={"What would you like to understand?"} rows={2} maxLength={2000} ref={questionInput}
                value={question} onChange={(event) => setQuestion(event.target.value)} />
              {askError && <p role="alert" className={styles.error}>{askError}</p>}
              <button className="btn btn-primary" disabled={!!pending || !question.trim() || (!data?.text && !data?.image)}>
                Ask about this {unit.toLowerCase()}
              </button>
            </form>
          </section>
        </div>
      )}
    </dialog>
  );
}
