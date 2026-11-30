"use client";

import { useState } from "react";
import { AlertTriangle, Info, ListChecks, Loader2, Pencil, RefreshCw } from "lucide-react";
import type { Directive, DirectivesDoc, MethodRequests } from "@/types/directives";
import { AGENT_LABELS, describeDirective, directiveBadge, directivesApi } from "@/lib/directives";
import { DirectiveEditor } from "@/components/directive-editor";

interface Props {
  sessionId: string;
  doc: DirectivesDoc;
  /** Called with the re-interpreted document after a successful edit. */
  onUpdated?: (doc: DirectivesDoc) => void;
  /** "review" before the run (shows how requests were understood), "results" after it. */
  mode: "review" | "results";
}

function DirectiveRow({ d, mode }: { d: Directive; mode: Props["mode"] }) {
  const badge = directiveBadge(d);
  const detail = d.outcome !== "pending" ? (d.outcome_reason ?? d.reason) : d.reason;
  return (
    <li className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-4 space-y-2" data-testid={`directive-${d.id}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] font-bold uppercase tracking-widest text-white/35">
            {d.id} · {AGENT_LABELS[d.agent] ?? d.agent}
          </p>
          <p className="text-sm font-semibold text-white/90 mt-0.5 break-words">{describeDirective(d)}</p>
          {d.source_text && (
            <p className="text-xs text-white/40 mt-1 italic break-words">&ldquo;{d.source_text}&rdquo;</p>
          )}
        </div>
        <span
          className="shrink-0 text-[11px] font-bold px-2.5 py-1 rounded-full whitespace-nowrap"
          style={{ color: badge.color, background: badge.bg }}
        >
          {badge.label}
        </span>
      </div>
      {detail && (
        <p className="text-xs leading-relaxed text-white/60 flex gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-px text-amber-400/80" />
          <span>{detail}</span>
        </p>
      )}
      {mode === "review" && d.notes.length > 0 && (
        <ul className="text-xs text-sky-300/70 space-y-0.5">
          {d.notes.map((n) => <li key={n} className="flex gap-1.5"><Info className="w-3.5 h-3.5 shrink-0 mt-px" />{n}</li>)}
        </ul>
      )}
      {mode === "results" && d.finding_ids.length > 0 && (
        <p className="text-xs text-white/40">Result: {d.finding_ids.join(", ")}</p>
      )}
    </li>
  );
}

export function DirectivePanel({ sessionId, doc, onUpdated, mode }: Props) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<MethodRequests>({
    eda_methods: doc.input.eda_methods ?? "",
    stat_tests: doc.input.stat_tests ?? "",
    charts: doc.input.charts ?? "",
    scope: doc.scope,
  });

  const counts = doc.directives.reduce<Record<string, number>>((acc, d) => {
    const k = directiveBadge(d).label;
    acc[k] = (acc[k] ?? 0) + 1;
    return acc;
  }, {});

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const res = await directivesApi.update(sessionId, draft);
      onUpdated?.(res.data);
      setEditing(false);
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: string } } };
      setError(e.response?.data?.detail ?? "Could not update your requests. Please try again.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="space-y-4" aria-label="Requested analyses">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <ListChecks className="w-4 h-4 text-white/50" />
            {mode === "review" ? "Your requests, as understood" : "Requested analyses"}
          </h3>
          <p className="text-xs text-white/45 mt-1">
            {mode === "review"
              ? "Checked against your columns. Rejected items will not run; edit them before starting."
              : "Each status is verified from the code that was executed and the results it produced."}
            {doc.scope === "only" && " Only requested methods run."}
          </p>
        </div>
        {mode === "review" && doc.editable && !editing && (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="shrink-0 text-xs font-semibold text-white/70 hover:text-white bg-white/[0.05] hover:bg-white/[0.1] px-3 py-1.5 rounded-lg flex items-center gap-1.5"
          >
            <Pencil className="w-3.5 h-3.5" /> Edit
          </button>
        )}
      </div>

      {doc.warnings.map((w) => (
        <p key={w} className="text-xs text-amber-300/80 bg-amber-500/10 border border-amber-500/20 rounded-lg px-3 py-2">{w}</p>
      ))}

      {editing ? (
        <div className="space-y-3">
          <DirectiveEditor value={draft} onChange={setDraft} defaultOpen disabled={saving} />
          {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setEditing(false)} disabled={saving}
              className="text-xs font-semibold text-white/60 hover:text-white px-3 py-2">Cancel</button>
            <button type="button" onClick={save} disabled={saving}
              className="btn-primary text-xs px-4 py-2 rounded-lg flex items-center gap-1.5">
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
              Check again
            </button>
          </div>
        </div>
      ) : doc.directives.length === 0 ? (
        <p className="text-xs text-white/40">No specific methods requested.</p>
      ) : (
        <>
          {mode === "results" && (
            <p className="text-xs text-white/55" data-testid="directive-summary">
              {Object.entries(counts).map(([k, n]) => `${n} ${k.toLowerCase()}`).join(" · ")}
            </p>
          )}
          <ul className="space-y-3">
            {doc.directives.map((d) => <DirectiveRow key={d.id} d={d} mode={mode} />)}
          </ul>
        </>
      )}
    </section>
  );
}
