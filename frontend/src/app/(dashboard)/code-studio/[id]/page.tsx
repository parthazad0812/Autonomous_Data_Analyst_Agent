"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { AlertTriangle, ArrowLeft, FileCode2, Loader2, Play, Radio, Sparkles } from "lucide-react";
import { IterationTimeline } from "@/components/code-studio/iteration-timeline";
import { DiffViewer } from "@/components/code-studio/diff-viewer";
import { ChecksGrid, ValidationPanel } from "@/components/code-studio/validation-panel";
import { ResultsPanel } from "@/components/code-studio/results-panel";
import { StatusBadge } from "@/components/code-studio/status-badge";
import { SkeletonAnalysisPage } from "@/components/skeleton";
import { useCodeImprovementStream } from "@/hooks/use-code-improvement-stream";
import { codeApi, downloadFile, errorDetail, formatBytes } from "@/lib/code-improvement";
import { toast } from "@/hooks/use-toast";
import type {
  CodeReport, CodeSessionDetail, CodeStreamEvent, CodeVersion, HistoryResponse, IterationsResponse,
} from "@/types/code-improvement";

type Tab = "progress" | "compare" | "validation" | "results";
const TABS: Array<{ id: Tab; label: string }> = [
  { id: "progress", label: "Live workspace" }, { id: "compare", label: "Code comparison" },
  { id: "validation", label: "Execution & validation" }, { id: "results", label: "Results & report" },
];

interface Snapshot {
  detail: CodeSessionDetail | null;
  iterations: IterationsResponse;
  versions: CodeVersion[];
  history: HistoryResponse;
  report: CodeReport | null;
  notFound: boolean;
}

/** Everything the page shows, read from the API (the database is the source of truth). */
async function fetchSnapshot(id: string): Promise<Snapshot | null> {
  try {
    const detail = (await codeApi.session(id)).data;
    const [it, vs, hs] = await Promise.all([codeApi.iterations(id), codeApi.versions(id), codeApi.history(id)]);
    let report: CodeReport | null = null;
    if (detail.report_status) {
      try { report = (await codeApi.report(id)).data; } catch { report = null; }
    }
    return { detail, iterations: it.data, versions: vs.data, history: hs.data, report, notFound: false };
  } catch (err) {
    const status = (err as { response?: { status?: number } }).response?.status;
    return status === 404 ? { detail: null, iterations: { baseline: null, iterations: [] }, versions: [],
      history: { changes: [], diffs: [] }, report: null, notFound: true } : null;
  }
}

export default function CodeSessionPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [detail, setDetail] = useState<CodeSessionDetail | null>(null);
  const [iterations, setIterations] = useState<IterationsResponse>({ baseline: null, iterations: [] });
  const [versions, setVersions] = useState<CodeVersion[]>([]);
  const [history, setHistory] = useState<HistoryResponse>({ changes: [], diffs: [] });
  const [report, setReport] = useState<CodeReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [starting, setStarting] = useState(false);
  const [tab, setTab] = useState<Tab>("progress");
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const apply = useCallback((s: Snapshot | null) => {
    setLoading(false);
    if (!s) return; // transient error: keep showing the last good state
    setNotFound(s.notFound);
    setDetail(s.detail);
    setIterations(s.iterations);
    setVersions(s.versions);
    setHistory(s.history);
    setReport(s.report);
  }, []);

  const loadAll = useCallback(() => (id ? fetchSnapshot(id).then(apply) : Promise.resolve()), [id, apply]);

  useEffect(() => {
    if (id) fetchSnapshot(id).then(apply);
  }, [id, apply]);

  const status = detail?.status;
  const isRunning = status === "running";

  // Polling fallback while running (live events are best-effort; the database is the source of truth).
  useEffect(() => {
    if (!isRunning) return;
    const t = setInterval(loadAll, 8000);
    return () => clearInterval(t);
  }, [isRunning, loadAll]);

  const onEvent = useCallback((e: CodeStreamEvent) => {
    if (e.type !== "code_improvement") return;
    clearTimeout(refreshTimer.current);
    refreshTimer.current = setTimeout(loadAll, 500);
    if (e.event === "session_completed") toast.success(e.message ?? "Improvement complete.");
    if (e.event === "session_failed") toast.error(e.message ?? "Improvement failed.");
  }, [loadAll]);

  const { connected, events } = useCodeImprovementStream({
    sessionId: id ?? "", enabled: !!id && (status === "pending" || status === "running"), onEvent, onConnect: loadAll,
  });

  async function start() {
    if (!id) return;
    setStarting(true);
    try {
      await codeApi.start(id);
      toast.info("Improvement started — three iterations will run automatically.");
      await loadAll();
    } catch (err) {
      toast.error(errorDetail(err, "Could not start the improvement."));
    } finally {
      setStarting(false);
    }
  }

  const download = useCallback(async (path: string, name: string) => {
    try { await downloadFile(path.startsWith("/") ? `/${id}${path}` : path, name); }
    catch (err) { toast.error((err as Error).message); }
  }, [id]);

  const regenerate = useCallback(async () => {
    if (!id) return;
    try { setReport((await codeApi.regenerateReport(id)).data); toast.success("Report regenerated."); }
    catch (err) { toast.error(errorDetail(err, "Report regeneration failed.")); }
  }, [id]);

  if (loading) return <SkeletonAnalysisPage />;
  if (notFound || !detail) return <div className="text-center py-16 text-white/50">Session not found.</div>;

  const language = detail.programming_language;
  const assessment = detail.original_assessment as { purpose?: string; problems?: Array<{ title?: string; severity?: string }>; error?: string } | null;
  const latestEvents = events.filter((e) => e.type === "code_improvement").slice(-40).reverse();

  return (
    <div className="space-y-6 animate-in">
      {/* Header */}
      <div className="glass-card p-5 flex flex-wrap items-center gap-4">
        <button onClick={() => router.push("/code-studio")} aria-label="Back to Code Studio"
          className="p-2.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-white/50 hover:text-white transition-all">
          <ArrowLeft className="w-4 h-4" />
        </button>
        <div className="w-10 h-10 rounded-lg bg-violet-500/10 flex items-center justify-center"><FileCode2 className="w-5 h-5 text-violet-300" /></div>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-bold text-white truncate">{detail.original_filename}</h1>
          <p className="text-xs text-white/45">
            {language} · {detail.line_count} lines · {formatBytes(detail.file_size_bytes)}
            {detail.environment?.domain_label ? ` · ${detail.environment.domain_label}` : ""}
            {detail.total_llm_calls ? ` · ${detail.total_llm_calls} model calls` : ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {(status === "pending" || isRunning) && (
            <span className={`text-[11px] flex items-center gap-1 ${connected ? "text-emerald-400" : "text-white/30"}`}>
              <Radio className="w-3 h-3" />{connected ? "live" : "offline"}
            </span>
          )}
          <StatusBadge status={status} />
          {detail.final_status && <StatusBadge status={detail.final_status} />}
        </div>
        {status === "pending" && (
          <button onClick={start} disabled={starting} className="btn-brand py-2.5 px-5" data-testid="start-improvement">
            {starting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}Start improvement
          </button>
        )}
      </div>

      {(detail.upload_warnings?.length ?? 0) > 0 && (
        <div className="rounded-xl border border-amber-400/20 bg-amber-500/[0.06] px-4 py-3 text-xs text-amber-200/90 space-y-1">
          {detail.upload_warnings!.map((w) => <p key={w} className="flex gap-2"><AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />{w}</p>)}
        </div>
      )}
      {detail.error_message && (
        <div className="rounded-xl border border-red-400/20 bg-red-500/[0.06] px-4 py-3 text-xs text-red-200/90">{detail.error_message}</div>
      )}

      {/* Configuration */}
      <section className="grid gap-4 md:grid-cols-3">
        {[["Task", detail.task_prompt], ["Technical methodology", detail.technical_methodology], ["Analytical methodology", detail.analytical_methodology]].map(([k, v]) => (
          <div key={k} className="glass-card p-4">
            <p className="text-[11px] font-semibold uppercase tracking-widest text-white/35 mb-1.5">{k}</p>
            <p className="text-sm text-white/70 whitespace-pre-wrap leading-relaxed">{v || <span className="text-white/30">Not specified</span>}</p>
          </div>
        ))}
      </section>

      {status !== "pending" && (
        <>
          <div role="tablist" aria-label="Session views" className="flex flex-wrap gap-1 border-b border-white/[0.06]">
            {TABS.map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                className={`px-4 py-2.5 text-sm -mb-px border-b-2 transition-colors ${tab === t.id
                  ? "border-violet-400 text-white" : "border-transparent text-white/45 hover:text-white/75"}`}>
                {t.label}
              </button>
            ))}
          </div>

          {tab === "progress" && (
            <div className="space-y-5">
              <IterationTimeline iterations={iterations.iterations} sessionStatus={status ?? ""}
                currentIteration={detail.current_iteration} events={events} />
              <div className="grid gap-4 xl:grid-cols-2">
                <section className="glass-card p-5">
                  <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3 flex items-center gap-2"><Sparkles className="w-3.5 h-3.5" />Assessment & capabilities</h3>
                  {assessment?.purpose && <p className="text-sm text-white/70 mb-3">{assessment.purpose}</p>}
                  {assessment?.error && <p className="text-xs text-white/40 mb-3">{assessment.error}</p>}
                  {assessment?.problems?.length ? (
                    <ul className="text-xs text-white/60 space-y-1 mb-4 list-disc pl-4">
                      {assessment.problems.slice(0, 6).map((p, i) => <li key={i}>{p.title} <span className="text-white/35">({p.severity})</span></li>)}
                    </ul>
                  ) : null}
                  <div className="flex flex-wrap gap-1.5">
                    {(detail.capabilities ?? []).map((c) => (
                      <span key={c.id} title={`${c.description} — ${c.reason}`}
                        className="text-[11px] px-2 py-1 rounded-md border border-white/[0.08] text-white/60">
                        {c.title} <span className="text-white/30">· {c.modelled_on}</span>
                      </span>
                    ))}
                  </div>
                  {detail.baseline_validation && (
                    <div className="mt-4">
                      <p className="text-[11px] text-white/35 mb-1">Baseline validation of the original (not counted as an attempt)</p>
                      <ChecksGrid checks={detail.baseline_validation.checks} />
                    </div>
                  )}
                </section>
                <section className="glass-card p-5">
                  <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3">Live activity</h3>
                  {latestEvents.length === 0 ? (
                    <p className="text-sm text-white/40">{isRunning ? "Waiting for events…" : "Live events appear here while a session runs. Persisted results are shown in the other tabs."}</p>
                  ) : (
                    <ol className="space-y-1.5 max-h-96 overflow-auto text-xs" aria-live="polite" data-testid="live-log">
                      {latestEvents.map((e, i) => (
                        <li key={i} className="flex gap-2">
                          <span className="text-white/25 tabular-nums shrink-0">{e.timestamp ? new Date(e.timestamp).toLocaleTimeString() : ""}</span>
                          <span className={e.status === "failed" ? "text-red-300" : e.status === "passed" || e.status === "completed" ? "text-emerald-300/90" : "text-white/65"}>{e.message}</span>
                        </li>
                      ))}
                    </ol>
                  )}
                </section>
              </div>
            </div>
          )}
          {tab === "compare" && <DiffViewer versions={versions} diffs={history.diffs} language={language} />}
          {tab === "validation" && <ValidationPanel environment={detail.environment} baseline={iterations.baseline} iterations={iterations.iterations} />}
          {tab === "results" && (
            <ResultsPanel versions={versions} report={report} changes={history.changes}
              metrics={detail.comparative_metrics?.rows ?? []} metricVersions={detail.comparative_metrics?.versions ?? []}
              onDownload={download} onRegenerate={regenerate} />
          )}
        </>
      )}
    </div>
  );
}
