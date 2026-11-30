"use client";

import { useCallback, useRef, useState } from "react";
import { FileCode2, Loader2, Sparkles, Upload, X, XCircle } from "lucide-react";
import {
  LANGUAGE_BY_EXT, MAX_FILE_KB, MAX_TEXT_CHARS, SUPPORTED_EXTENSIONS, fileExtension, formatBytes, validateSourceFile,
} from "@/lib/code-improvement";

export interface CodeUploadValues {
  file: File;
  taskPrompt: string;
  technicalMethodology: string;
  analyticalMethodology: string;
}

interface Props {
  onSubmit: (values: CodeUploadValues) => Promise<void>;
  busy?: boolean;
  serverError?: string | null;
}

const TASK_EXAMPLES = [
  "Improve the computational efficiency of this implementation.",
  "Refactor this code without changing its existing functionality.",
  "Improve the statistical accuracy of this analysis.",
  "Improve modularity and maintainability.",
];

function TextArea({ id, label, hint, value, onChange, placeholder, rows = 3, required }: {
  id: string; label: string; hint: string; value: string; onChange: (v: string) => void;
  placeholder: string; rows?: number; required?: boolean;
}) {
  const over = value.length > MAX_TEXT_CHARS;
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="input-label">{label}{required ? " *" : " (optional)"}</label>
        <span className={`text-[11px] tabular-nums ${over ? "text-red-400" : "text-white/30"}`}>
          {value.length}/{MAX_TEXT_CHARS}
        </span>
      </div>
      <textarea id={id} value={value} rows={rows} placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)} className="input-field resize-y min-h-[72px]" />
      <p className="text-[11px] text-white/35 leading-relaxed">{hint}</p>
    </div>
  );
}

export function CodeUploadForm({ onSubmit, busy = false, serverError }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [task, setTask] = useState("");
  const [technical, setTechnical] = useState("");
  const [analytical, setAnalytical] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const choose = useCallback((f: File | undefined | null) => {
    if (!f) return;
    const err = validateSourceFile(f);
    setFileError(err);
    setFile(err ? null : f);
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (!file) return setFormError("Choose a source file to improve.");
    if (task.trim().length < 3) return setFormError("Describe what the improvement should achieve.");
    if ([task, technical, analytical].some((t) => t.length > MAX_TEXT_CHARS))
      return setFormError(`Each text field is limited to ${MAX_TEXT_CHARS} characters.`);
    await onSubmit({ file, taskPrompt: task.trim(), technicalMethodology: technical.trim(), analyticalMethodology: analytical.trim() });
  }

  const ext = file ? fileExtension(file.name) : "";
  const lang = LANGUAGE_BY_EXT[ext];

  return (
    <form onSubmit={submit} className="space-y-6" aria-label="Code improvement configuration">
      {/* File */}
      <div>
        <p className="input-label mb-2">Source file *</p>
        {!file ? (
          <div
            role="button"
            tabIndex={0}
            data-testid="code-dropzone"
            onClick={() => input.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files?.[0]); }}
            className={`rounded-xl border border-dashed px-6 py-8 text-center cursor-pointer transition-colors ${dragging
              ? "border-violet-400/60 bg-violet-500/[0.06]" : "border-white/[0.1] hover:border-white/[0.2] hover:bg-white/[0.02]"}`}
          >
            <Upload className="w-6 h-6 mx-auto text-white/40 mb-3" />
            <p className="text-sm text-white/70 font-medium">Drop one source file here or click to browse</p>
            <p className="text-xs text-white/35 mt-1">{SUPPORTED_EXTENSIONS.join(", ")} · up to {MAX_FILE_KB} KB · single file only</p>
          </div>
        ) : (
          <div className="flex items-center gap-3 rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-3">
            <div className="w-9 h-9 rounded-lg bg-violet-500/10 flex items-center justify-center shrink-0">
              <FileCode2 className="w-4 h-4 text-violet-300" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-white/90 truncate" data-testid="selected-filename">{file.name}</p>
              <p className="text-xs text-white/45">
                <span data-testid="detected-language">{lang?.label ?? "Unknown"}</span> · {formatBytes(file.size)}
              </p>
            </div>
            <button type="button" onClick={() => setFile(null)} aria-label="Remove file"
              className="p-2 rounded-lg text-white/40 hover:text-white hover:bg-white/[0.05]">
              <X className="w-4 h-4" />
            </button>
          </div>
        )}
        <input ref={input} type="file" className="hidden" data-testid="code-file-input"
          accept={SUPPORTED_EXTENSIONS.join(",")} onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }} />
        {fileError && (
          <p role="alert" className="mt-2 text-xs text-red-400 flex items-start gap-1.5">
            <XCircle className="w-3.5 h-3.5 mt-0.5 shrink-0" />{fileError}
          </p>
        )}
      </div>

      <div className="space-y-2">
        <TextArea id="task-prompt" label="Task" required value={task} onChange={setTask} rows={3}
          placeholder="e.g. Improve the computational efficiency of this implementation."
          hint="Explain the intended outcome. This instruction is applied in all three iterations." />
        <div className="flex flex-wrap gap-1.5">
          {TASK_EXAMPLES.map((ex) => (
            <button key={ex} type="button" onClick={() => setTask(ex)}
              className="text-[11px] px-2 py-1 rounded-md border border-white/[0.06] text-white/45 hover:text-white/80 hover:border-white/[0.15] transition-colors">
              {ex}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-5 md:grid-cols-2">
        <TextArea id="technical-methodology" label="Technical methodology" value={technical} onChange={setTechnical} rows={5}
          placeholder="Algorithms, conventions, architecture, libraries, performance or type-safety requirements, constraints…"
          hint="Binding constraint. If it conflicts with correctness or safety, the conflict is reported — never silently replaced." />
        <TextArea id="analytical-methodology" label="Analytical methodology" value={analytical} onChange={setAnalytical} rows={5}
          placeholder="Statistical methods, models, hypothesis-testing approach, evaluation techniques, assumptions…"
          hint="Binding constraint carried through every iteration and assessed in the final report." />
      </div>

      {(formError || serverError) && (
        <div role="alert" className="rounded-xl px-4 py-3 text-sm text-red-400 bg-red-500/10 border border-red-500/20 flex items-start gap-2">
          <XCircle className="w-4 h-4 mt-0.5 shrink-0" />{formError || serverError}
        </div>
      )}

      <button type="submit" disabled={busy} className="btn-brand w-full py-3" data-testid="upload-submit">
        {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
        {busy ? "Uploading…" : "Upload & configure"}
      </button>
    </form>
  );
}
