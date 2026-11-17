"use client";

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Download, FileDown, FileText, ListChecks, Loader2, Lightbulb, RefreshCw } from "lucide-react";
import { StatusBadge } from "./status-badge";
import type { ChangeRecord, CodeReport, CodeVersion, ComparativeRow } from "@/types/code-improvement";

interface Props {
  versions: CodeVersion[];
  report: CodeReport | null;
  changes: ChangeRecord[];
  metrics: ComparativeRow[];
  metricVersions: Array<{ version: number; label: string }>;
  onDownload: (path: string, name: string) => Promise<void>;
  onRegenerate?: () => Promise<void>;
}

const CHANGE_COLORS: Record<string, string> = {
  added: "text-emerald-300", removed: "text-red-300", modified: "text-amber-300",
  bug_fix: "text-red-200", error_fix: "text-red-200", performance: "text-sky-300", refactor: "text-violet-300",
  methodology_change: "text-fuchsia-300", methodology_deviation: "text-amber-200",
};

function fmt(v: number | null, unit: string) {
  if (v == null) return <span className="text-white/30">unavailable</span>;
  const n = Number.isInteger(v) ? v : Number(v.toFixed(3));
  return <>{n}{unit && !["lines", "issues", "errors", "tests"].includes(unit) ? ` ${unit}` : ""}</>;
}

export function ResultsPanel({ versions, report, changes, metrics, metricVersions, onDownload, onRegenerate }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [origin, setOrigin] = useState<"all" | "llm_described" | "diff_measured">("llm_described");
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try { await fn(); } finally { setBusy(null); }
  };
  const shown = changes.filter((c) => origin === "all" || c.origin === origin);
  const recs = report?.recommendations ?? [];

  return (
    <div className="space-y-5">
      <section className="glass-card p-5">
        <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3 flex items-center gap-2"><FileDown className="w-3.5 h-3.5" />Downloads</h3>
        <div className="flex flex-wrap gap-2">
          {versions.map((v) => (
            <button key={v.key} className="btn-secondary text-xs py-2 px-3" disabled={busy !== null}
              onClick={() => run(v.key, () => onDownload(`/download/${v.key}`, v.label))} data-testid={`download-${v.key}`}>
              {busy === v.key ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              {v.label}
              {v.version > 0 && <StatusBadge status={v.validation_status} size="xs" />}
            </button>
          ))}
          {versions.length > 1 && (
            <button className="btn-primary text-xs py-2 px-3" disabled={busy !== null} data-testid="download-final"
              onClick={() => run("final", () => onDownload("/download/final", "final"))}>
              <Download className="w-3.5 h-3.5" />Final source
            </button>
          )}
          {report && (
            <button className="btn-brand text-xs py-2 px-3" disabled={busy !== null || !report.has_pdf} data-testid="download-pdf"
              onClick={() => run("pdf", () => onDownload("/report/pdf", "report.pdf"))}>
              {busy === "pdf" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileText className="w-3.5 h-3.5" />}PDF report
            </button>
          )}
        </div>
        {report?.status === "failed" && (
          <div className="mt-3 text-xs text-amber-300/90 flex flex-wrap items-center gap-3">
            Report generation failed: {report.error_message}. All code versions are preserved.
            {onRegenerate && (
              <button className="btn-ghost text-xs" onClick={() => run("regen", onRegenerate)}>
                <RefreshCw className={`w-3.5 h-3.5 ${busy === "regen" ? "animate-spin" : ""}`} />Regenerate report
              </button>
            )}
          </div>
        )}
      </section>

      {metrics.length > 0 && (
        <section className="glass-card p-5 overflow-x-auto">
          <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3">Measured comparison</h3>
          <table className="w-full text-xs" data-testid="metrics-table">
            <thead><tr className="text-left text-white/40">
              <th className="py-1.5 pr-3 font-medium">Metric</th>
              {metricVersions.map((v) => <th key={v.version} className="py-1.5 pr-3 font-medium">{v.label}</th>)}
              <th className="py-1.5 font-medium">Original → Final</th>
            </tr></thead>
            <tbody className="divide-y divide-white/[0.04]">
              {metrics.map((r) => (
                <tr key={r.metric}>
                  <td className="py-1.5 pr-3 text-white/70" title={r.source}>{r.label}</td>
                  {metricVersions.map((v) => <td key={v.version} className="py-1.5 pr-3 text-white/60 tabular-nums">{fmt(r.values[String(v.version)], r.unit)}</td>)}
                  <td className={`py-1.5 ${r.change === "improved" ? "text-emerald-400" : r.change === "regressed" ? "text-red-400" : "text-white/40"}`}>{r.change}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-[11px] text-white/35">All values are measured. Timing and memory are single sandbox runs; changes under 15% are reported as “within noise”.</p>
        </section>
      )}

      <section className="glass-card p-5">
        <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3 flex items-center gap-2"><Lightbulb className="w-3.5 h-3.5" />Future recommendations (not implemented)</h3>
        {recs.length === 0 ? <p className="text-sm text-white/40">No recommendations available.</p> : (
          <ol className="grid gap-3 md:grid-cols-2">
            {recs.map((r, i) => (
              <li key={i} className="rounded-lg border border-white/[0.06] p-4 bg-white/[0.01]">
                <div className="flex items-start justify-between gap-2 mb-2">
                  <p className="text-sm font-semibold text-white/85">{r.title}</p>
                  <span className={`text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded border ${r.priority === "essential"
                    ? "text-amber-300 border-amber-400/30" : "text-white/45 border-white/10"}`}>{r.priority}</span>
                </div>
                <dl className="text-xs space-y-1 text-white/60">
                  {[["What", r.what], ["Why", r.why], ["Benefit", r.expected_benefit], ["Approach", r.approach]].map(([k, v]) => v ? (
                    <div key={k}><dt className="inline text-white/35">{k}: </dt><dd className="inline">{v}</dd></div>) : null)}
                </dl>
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="glass-card p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 flex items-center gap-2"><ListChecks className="w-3.5 h-3.5" />Change history</h3>
          <div className="flex gap-1">
            {([["llm_described", "Described"], ["diff_measured", "Measured diff"], ["all", "All"]] as const).map(([k, l]) => (
              <button key={k} onClick={() => setOrigin(k)} className={`text-[11px] px-2 py-1 rounded-md ${origin === k ? "bg-white/[0.08] text-white" : "text-white/45 hover:text-white/75"}`}>{l}</button>
            ))}
          </div>
        </div>
        {shown.length === 0 ? <p className="text-sm text-white/40">No changes recorded.</p> : (
          <div className="overflow-x-auto max-h-96">
            <table className="w-full text-xs" data-testid="change-history">
              <thead><tr className="text-left text-white/40"><th className="py-1.5 pr-3 font-medium">Iter.</th><th className="py-1.5 pr-3 font-medium">Type</th>
                <th className="py-1.5 pr-3 font-medium">Lines</th><th className="py-1.5 font-medium">Explanation</th></tr></thead>
              <tbody className="divide-y divide-white/[0.04]">
                {shown.map((c) => (
                  <tr key={c.id} className="align-top">
                    <td className="py-1.5 pr-3 text-white/50">{c.iteration_number}</td>
                    <td className={`py-1.5 pr-3 whitespace-nowrap ${CHANGE_COLORS[c.change_type] ?? "text-white/70"}`}>{c.change_type.replace(/_/g, " ")}</td>
                    <td className="py-1.5 pr-3 text-white/45 whitespace-nowrap">{c.line_reference ?? "—"}</td>
                    <td className="py-1.5 text-white/65">{c.explanation}{c.rationale && <span className="text-white/40"> — {c.rationale}</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {report?.report_markdown && (
        <section className="glass-card p-6">
          <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-4 flex items-center gap-2"><FileText className="w-3.5 h-3.5" />Report preview</h3>
          {/* No raw HTML: report text includes model output and is treated as untrusted. */}
          <div className="report-content max-w-none text-sm"><ReactMarkdown remarkPlugins={[remarkGfm]}>{report.report_markdown}</ReactMarkdown></div>
        </section>
      )}
    </div>
  );
}
