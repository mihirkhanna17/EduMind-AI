import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  generateRoadmap,
  listCourseDocuments,
  uploadDocument,
  type CourseDocument,
  type MaterialTopic,
} from "@/lib/api";
import { saveSubject } from "@/lib/session";
import MaterialReader from "./MaterialReader";

const FILES_PER_ROADMAP = 10;

interface Props {
  userId: number;
  subject: string;
  onTopicsChanged?: () => void;
  onContinue?: (documentIds: number[]) => void;
  initialSelection?: number[];
}

export default function CourseMaterials({ userId, subject, onTopicsChanged, onContinue, initialSelection }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [documents, setDocuments] = useState<CourseDocument[]>([]);
  const [readerDocument, setReaderDocument] = useState<CourseDocument | null>(null);
  const [selected, setSelected] = useState<number[]>(initialSelection ?? []);
  const [topics, setTopics] = useState<MaterialTopic[]>([]);
  const [progress, setProgress] = useState<string | null>("Loading study material…");
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    listCourseDocuments(userId, subject)
      .then((result) => {
        if (active) {
          setDocuments(result.documents);
          setSelected((previous) => previous.filter((id) =>
            result.documents.some((document) => document.document_id === id && document.has_indexed_text),
          ));
        }
      })
      .catch((err: Error) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setProgress(null);
      });
    return () => { active = false; };
  }, [userId, subject]);

  async function upload(files: File[]) {
    if (progress || !files.length) return;
    setUploadErrors([]);
    setError(null);
    const failed = [];
    for (const [index, file] of files.entries()) {
      setProgress(`Indexing file ${index + 1} of ${files.length}…`);
      try {
        const document = await uploadDocument(userId, subject, file);
        setDocuments((current) => [
          document, ...current.filter((item) => item.document_id !== document.document_id),
        ]);
        setSelected((current) =>
          !document.has_indexed_text || current.includes(document.document_id) || current.length >= FILES_PER_ROADMAP
            ? current
            : [...current, document.document_id],
        );
      } catch (err) {
        failed.push(`${file.name} — ${(err as Error).message}`);
      }
    }
    setUploadErrors(failed);
    setProgress(null);
  }

  async function buildRoadmap() {
    if (progress || !selected.length) return;
    if (onContinue) {
      onContinue(selected);
      return;
    }
    setError(null);
    setProgress(`Building your roadmap from ${selected.length} ${selected.length === 1 ? "file" : "files"}…`);
    try {
      const result = await generateRoadmap(userId, selected, subject);
      setTopics(result.topics);
      setDocuments((current) => current.map((document) =>
        selected.includes(document.document_id) ? { ...document, subject } : document,
      ));
      onTopicsChanged?.();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setProgress(null);
    }
  }

  return (
    <>
      <p style={{ fontSize: 13.5, color: "var(--ink-2)", marginTop: 0 }}>
        Upload PDFs or PowerPoint files, then select up to 10 files to build a study roadmap for {subject}.
      </p>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button type="button" className="btn" onClick={() => input.current?.click()} disabled={!!progress}>
          Upload files
        </button>
        <input
          ref={input}
          type="file"
          aria-label="Upload study material"
          accept=".pdf,.ppt,.pptx"
          multiple
          hidden
          disabled={!!progress}
          onChange={(event) => {
            void upload(Array.from(event.currentTarget.files ?? []));
            event.currentTarget.value = "";
          }}
        />
        <button
          type="button"
          className="btn btn-primary"
          disabled={!!progress || !selected.length}
          onClick={() => void buildRoadmap()}
        >
          {onContinue ? "Use selected files" : "Build study roadmap"}{selected.length > 0 ? ` (${selected.length})` : ""}
        </button>
      </div>
      {progress && <p role="status" style={{ fontSize: 13, color: "var(--ink-2)" }}>{progress}</p>}
      {error && <p role="alert" style={{ fontSize: 13, color: "var(--critical)" }}>{error}</p>}
      {uploadErrors.length > 0 && (
        <ul role="alert" style={{ color: "var(--critical)", fontSize: 13 }}>
          {uploadErrors.map((message, index) => <li key={index}>{message}</li>)}
        </ul>
      )}
      {documents.length > 0 && (
        <fieldset style={{ display: "grid", gap: 8, margin: "16px 0 0", padding: 12, border: "1px solid var(--border)" }}>
          <legend style={{ fontSize: 13, color: "var(--ink-2)" }}>Saved materials</legend>
          {documents.map((document) => {
            const checked = selected.includes(document.document_id);
            return (
              <div key={document.document_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <label style={{ display: "flex", gap: 8, alignItems: "baseline", fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={!document.has_indexed_text || !!progress || (!checked && selected.length >= FILES_PER_ROADMAP)}
                  onChange={(event) => {
                    const isChecked = event.currentTarget.checked;
                    setSelected((current) => isChecked
                      ? [...current, document.document_id]
                      : current.filter((id) => id !== document.document_id));
                  }}
                />
                <span style={{ overflowWrap: "anywhere" }}>{document.filename}</span>
                {!document.has_indexed_text && <span style={{ color: "var(--ink-3)" }}>Reader only</span>}
                {!document.subject && <span style={{ color: "var(--ink-3)" }}>Unassigned</span>}
              </label>
              <button type="button" className="btn btn-ghost" style={{ padding: "4px 8px" }}
                aria-label={`Read ${document.filename}`} onClick={() => setReaderDocument(document)}>
                Read
              </button>
              </div>
            );
          })}
        </fieldset>
      )}
      {readerDocument && (
        <MaterialReader documentId={readerDocument.document_id} filename={readerDocument.filename}
          onClose={() => setReaderDocument(null)} />
      )}
      {topics.length > 0 && (
        <div style={{ marginTop: 18 }}>
          <h3 style={{ fontSize: 14, margin: "0 0 8px" }}>Topics from your material</h3>
          <ol style={{ display: "grid", gap: 6, paddingLeft: 24, margin: 0, fontSize: 13.5 }}>
            {topics.map((topic) => (
              <li key={topic.id}>
                <Link href={`/learn?concept=${topic.id}`} onClick={() => saveSubject(userId, subject)}>
                  {topic.name}
                </Link>
              </li>
            ))}
          </ol>
        </div>
      )}
    </>
  );
}
