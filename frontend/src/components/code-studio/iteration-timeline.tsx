"use client";

import { ArrowRightLeft, CornerDownRight, Wrench } from "lucide-react";
import { StatusBadge } from "./status-badge";
import type { CodeStreamEvent, Iteration } from "@/types/code-improvement";

const TITLES: Record<number, string> = { 1: "Initial improvement", 2: "Refinement", 3: "Final refinement" };
const CATEGORY_LABELS: Record<string, string> = {
  syntax: "Syntax error", runtime_error: "Runtime error", test_failure: "Test failure",
  type_regression: "Type-check regression", llm_output_invalid: "Invalid model output",
  dependency_missing: "Missing dependency", missing_input: "Missing input file", resource_limit: "Resource limit",
  sandbox_restriction: "Sandbox restriction", environment_unavailable: "Sandbox unavailable", sandbox_error: "Sandbox error",
};

export function categoryLabel(c: string | null | undefined) {
  return c ? CATEGORY_LABELS[c] ?? c : "—";
}

interface Props {
  iterations: Iteration[];
  sessionStatus: string;
  currentIteration: number;
  events: CodeStreamEvent[];
}

/** Live status of the three automatic iterations, each with up to three execution attempts. */
export function IterationTimeline({ iterations, sessionStatus, currentIteration, events }: Props) {
  const byNumber = new Map(iterations.map((i) => [i.iteration_number, i]));
  return (
    <ol className="grid gap-4 lg:grid-cols-3" aria-label="Improvement iterations">
      {[1, 2, 3].map((n) => {
        const it = byNumber.get(n);
        const live = [...events].reverse().find((e) => e.iteration === n && e.type === "code_improvement");
        const running = sessionStatus === "running" && (currentIteration === n && (!it || it.status === "running"));
        const state = it && it.status !== "running" ? (it.validation_status ?? it.status) : running ? "running" : "waiting";
        const attempts = it?.attempts ?? [];
        return (
          <li key={n} data-testid={`iteration-card-${n}`}
            className={`glass-card p-5 flex flex-col gap-4 ${running ? "ring-1 ring-violet-400/30" : ""}`}>
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-widest text-white/35">Iteration {n}</p>
                <p className="text-sm font-semibold text-white/90 mt-0.5">{TITLES[n]}</p>
              </div>
              <StatusBadge status={state} />
            </div>

            {/* attempts: up to 3 */}
            <div>
              <p className="text-[11px] text-white/40 mb-1.5">Execution attempts {attempts.length}/3</p>
              <div className="flex gap-1.5">
                {[1, 2, 3].map((k) => {
                  const a = attempts.find((x) => x.attempt_number === k);
                  return a ? <StatusBadge key={k} size="xs" status={a.execution_status} label={`#${k}`} />
                    : <span key={k} className="px-1.5 py-0.5 text-[10px] rounded-md border border-dashed border-white/[0.08] text-white/25">#{k}</span>;
                })}
              </div>
            </div>

            {running && live?.message && (
              <p className="text-xs text-violet-200/80 leading-relaxed" aria-live="polite">{live.message}</p>
            )}

            {it?.carried_in_errors && it.carried_in_errors.length > 0 && (
              <div className="text-xs text-amber-300/90 flex gap-1.5">
                <CornerDownRight className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                <span>Carried in: {it.carried_in_errors.map((e) => `${categoryLabel(e.category)}${e.environment ? " (environment)" : ""}`).join(", ")}</span>
              </div>
            )}

            {attempts.filter((a) => a.error_type).map((a) => (
              <div key={a.id} className="text-xs text-white/55 flex gap-1.5">
                <Wrench className="w-3.5 h-3.5 mt-0.5 shrink-0 text-white/35" />
                <span>
                  <span className="text-white/75">#{a.attempt_number} {categoryLabel(a.error_type)}</span>
                  {a.repairable ? " — sent back for repair" : " — environment issue, not repaired by rewriting code"}
                </span>
              </div>
            ))}

            {it?.change_summary && <p className="text-xs text-white/60 leading-relaxed line-clamp-5">{it.change_summary}</p>}
            {it?.no_change_reason && (
              <p className="text-xs text-white/50 italic">Kept unchanged: {it.no_change_reason}</p>
            )}

            {it?.diff_stats && (
              <div className="mt-auto flex items-center gap-3 text-xs text-white/50 pt-2 border-t border-white/[0.05]">
                <ArrowRightLeft className="w-3.5 h-3.5" />
                <span className="text-emerald-400">+{it.diff_stats.lines_added}</span>
                <span className="text-red-400">−{it.diff_stats.lines_removed}</span>
                <span>{Math.round(it.diff_stats.similarity * 100)}% similar to input</span>
              </div>
            )}
            {it?.unresolved_errors && it.unresolved_errors.length > 0 && (
              <p className="text-xs text-red-300/90">
                Unresolved → {n < 3 ? `iteration ${n + 1}` : "final report"}: {it.unresolved_errors.map((e) => categoryLabel(e.category)).join(", ")}
              </p>
            )}
          </li>
        );
      })}
    </ol>
  );
}
