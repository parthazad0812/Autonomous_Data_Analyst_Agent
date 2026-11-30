"use client";

import { useMemo, useState } from "react";
import { Box, Cpu, Package, ShieldCheck } from "lucide-react";
import { StatusBadge } from "./status-badge";
import { categoryLabel } from "./iteration-timeline";
import type { CheckResult, EnvironmentInfo, ExecutionAttempt, Iteration } from "@/types/code-improvement";

const CHECK_LABELS: Record<string, string> = {
  syntax: "Syntax validation", type_check: "Static type check", lint: "Linting", tests: "Unit tests",
  runtime: "Runtime execution", analytical: "Analytical correctness",
};
const CHECK_ORDER = ["syntax", "type_check", "lint", "tests", "runtime", "analytical"];

interface Props {
  environment: EnvironmentInfo | null;
  baseline: ExecutionAttempt | null;
  iterations: Iteration[];
}

function Section({ title, icon: Icon, children }: { title: string; icon: React.ElementType; children: React.ReactNode }) {
  return (
    <section className="glass-card p-5">
      <h3 className="text-xs font-semibold uppercase tracking-widest text-white/40 mb-3 flex items-center gap-2">
        <Icon className="w-3.5 h-3.5" />{title}
      </h3>
      {children}
    </section>
  );
}

export function ChecksGrid({ checks }: { checks: Record<string, CheckResult> | null }) {
  if (!checks || !Object.keys(checks).length) {
    return <p className="text-sm text-white/40">No checks were run for this attempt (the model returned no usable code).</p>;
  }
  return (
    <ul className="divide-y divide-white/[0.05]" aria-label="Validation checks">
      {CHECK_ORDER.filter((k) => checks[k]).map((k) => {
        const c = checks[k];
        const issues = c.details?.issues ?? [];
        return (
          <li key={k} className="py-2.5" data-testid={`check-${k}`}>
            <div className="flex items-start gap-3">
              <span className="w-44 shrink-0 text-sm text-white/75">{CHECK_LABELS[k] ?? k}</span>
              <StatusBadge status={c.status} size="xs" />
              <span className="text-xs text-white/55 leading-relaxed">{c.summary}</span>
            </div>
            {issues.length > 0 && (
              <ul className="mt-2 ml-44 pl-3 space-y-0.5 text-[11px] font-mono text-white/50 max-h-40 overflow-auto">
                {issues.slice(0, 30).map((i, n) => (
                  <li key={n}>L{i.line ?? "?"} {i.rule || i.code ? `[${i.rule ?? `TS${i.code}`}] ` : ""}{i.message}</li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Environment, dependency inspection and the full attempt history with checks and logs. */
export function ValidationPanel({ environment, baseline, iterations }: Props) {
  const attempts = useMemo(() => {
    const list: Array<{ key: string; label: string; a: ExecutionAttempt }> = [];
    if (baseline) list.push({ key: baseline.id, label: "Baseline (original)", a: baseline });
    for (const it of iterations) for (const a of it.attempts)
      list.push({ key: a.id, label: `Iteration ${it.iteration_number} · attempt ${a.attempt_number}`, a });
    return list;
  }, [baseline, iterations]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const current = attempts.find((x) => x.key === selectedKey) ?? attempts[attempts.length - 1];
  const deps = environment?.dependencies;

  return (
    <div className="grid gap-4 xl:grid-cols-[320px_1fr]">
      <div className="space-y-4">
        <Section title="Runtime environment" icon={Cpu}>
          <dl className="text-xs space-y-1.5">
            {[
              ["Language", environment?.language],
              ["Runtime", environment?.required_runtime],
              ["Sandbox", environment ? `${environment.sandbox} (${environment.sandbox_available ? "available" : "unavailable"})` : undefined],
              ["Python / Node", `${environment?.python_version ?? "—"} / ${environment?.node_version ?? "—"}`],
              ["Network", environment?.network],
              ["Limits", environment?.runtime_limit_seconds ? `${environment.runtime_limit_seconds}s · ${environment.memory_limit_mb ?? "?"} MB` : undefined],
              ["Installs", environment?.dependency_installation],
            ].map(([k, v]) => (
              <div key={k} className="flex gap-2"><dt className="w-24 shrink-0 text-white/35">{k}</dt><dd className="text-white/70 break-words">{v ?? "—"}</dd></div>
            ))}
          </dl>
          {environment?.sandbox_available === false && (
            <p className="mt-3 text-xs text-amber-300/90">{environment.sandbox_reason}</p>
          )}
        </Section>
        <Section title="Dependency inspection" icon={Package}>
          <dl className="text-xs space-y-1.5">
            {[["Standard library", deps?.standard_library], ["Available", deps?.third_party_available],
              ["Missing", deps?.missing], ["Unverified", deps?.unverified], ["Local imports", deps?.local_imports]]
              .filter(([, v]) => v && (v as string[]).length)
              .map(([k, v]) => (
                <div key={k as string} className="flex gap-2">
                  <dt className="w-24 shrink-0 text-white/35">{k as string}</dt>
                  <dd className={`break-words ${k === "Missing" ? "text-red-300" : "text-white/70"}`}>{(v as string[]).join(", ")}</dd>
                </div>
              ))}
          </dl>
          {environment?.notes?.length ? (
            <ul className="mt-3 space-y-1 text-[11px] text-white/45 list-disc pl-4">{environment.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          ) : null}
        </Section>
        <Section title="Tools" icon={Box}>
          <ul className="text-xs text-white/60 space-y-1">
            {Object.entries(environment?.tools ?? {}).map(([k, v]) => <li key={k}><span className="text-white/35">{k}</span> {v ?? "unavailable"}</li>)}
            {environment?.language === "python" && <li><span className="text-white/35">host</span> ast · ruff · radon (static only)</li>}
          </ul>
        </Section>
      </div>

      <Section title="Attempt history" icon={ShieldCheck}>
        {attempts.length === 0 ? <p className="text-sm text-white/40">No execution attempts yet.</p> : (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Execution attempts">
              {attempts.map(({ key, label, a }) => (
                <button key={key} role="tab" aria-selected={current?.key === key} onClick={() => setSelectedKey(key)}
                  className={`text-[11px] px-2 py-1 rounded-md border flex items-center gap-1.5 ${current?.key === key
                    ? "border-violet-400/40 bg-violet-500/10 text-white" : "border-white/[0.06] text-white/50 hover:text-white/80"}`}>
                  {label} <StatusBadge status={a.execution_status} size="xs" label=" " />
                </button>
              ))}
            </div>
            {current && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-3 text-xs text-white/55">
                  <StatusBadge status={current.a.execution_status} />
                  {current.a.error_type && <span className="text-white/75">{categoryLabel(current.a.error_type)}</span>}
                  {current.a.duration_seconds != null && <span>{Number(current.a.duration_seconds).toFixed(1)}s</span>}
                  {current.a.peak_memory_mb != null && <span>{Number(current.a.peak_memory_mb).toFixed(1)} MB peak</span>}
                  {current.a.exit_code != null && <span>exit {current.a.exit_code}</span>}
                </div>
                {current.a.error_message && (
                  <p className="text-xs text-red-300/90 bg-red-500/[0.06] border border-red-500/15 rounded-lg px-3 py-2">{current.a.error_message}</p>
                )}
                {current.a.repair_diagnosis && <p className="text-xs text-white/60"><span className="text-white/35">Diagnosis: </span>{current.a.repair_diagnosis}</p>}
                <ChecksGrid checks={current.a.validation_results} />
                {(current.a.stdout || current.a.stderr) && (
                  <div className="grid gap-3 lg:grid-cols-2">
                    {[["stdout", current.a.stdout], ["stderr / traceback", current.a.stderr]].map(([k, v]) => v ? (
                      <div key={k}>
                        <p className="text-[11px] text-white/35 mb-1">{k}</p>
                        <pre className="text-[11px] font-mono text-white/65 bg-black/40 border border-white/[0.06] rounded-lg p-3 max-h-64 overflow-auto whitespace-pre-wrap">{v}</pre>
                      </div>
                    ) : null)}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </Section>
    </div>
  );
}
