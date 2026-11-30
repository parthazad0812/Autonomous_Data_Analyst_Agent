import { api } from "@/lib/api";
import type { Directive, DirectivesDoc, MethodRequests } from "@/types/directives";

export const directivesApi = {
  get: (sessionId: string) => api.get<DirectivesDoc>(`/analysis/${sessionId}/directives`),
  update: (sessionId: string, body: MethodRequests & { query?: string }) =>
    api.put<DirectivesDoc>(`/analysis/${sessionId}/directives`, body),
};

/** Append the optional method-request fields to an upload form (empty fields are left out). */
export function appendRequests(form: FormData, requests: MethodRequests): void {
  (["eda_methods", "stat_tests", "charts"] as const).forEach((k) => {
    const v = requests[k].trim();
    if (v) form.append(k, v);
  });
  if (requests.scope !== "augment") form.append("directive_scope", requests.scope);
}

export const AGENT_LABELS: Record<string, string> = { eda: "EDA", statistician: "Statistics", visualizer: "Chart" };

type Tone = { label: string; color: string; bg: string };

/** Badge for a directive: its verified outcome after a run, its validation before one. */
export function directiveBadge(d: Directive): Tone {
  switch (d.outcome) {
    case "fulfilled": return { label: "Fulfilled", color: "#10B981", bg: "rgba(16,185,129,0.12)" };
    case "partially_fulfilled": return { label: "Partially fulfilled", color: "#F59E0B", bg: "rgba(245,158,11,0.12)" };
    case "unverified": return { label: "Done (unverified)", color: "#A78BFA", bg: "rgba(167,139,250,0.12)" };
    case "not_performed": return { label: "Not performed", color: "#F97316", bg: "rgba(249,115,22,0.12)" };
    case "failed": return { label: "Failed", color: "#EF4444", bg: "rgba(239,68,68,0.12)" };
    case "rejected": return { label: "Rejected", color: "#EF4444", bg: "rgba(239,68,68,0.12)" };
  }
  switch (d.validation) {
    case "adjusted": return { label: "Accepted (adjusted)", color: "#38BDF8", bg: "rgba(56,189,248,0.12)" };
    case "best_effort": return { label: "Best effort", color: "#A78BFA", bg: "rgba(167,139,250,0.12)" };
    default: return { label: "Accepted", color: "#10B981", bg: "rgba(16,185,129,0.12)" };
  }
}

/** "Mann-Whitney U test · salary by gender · alpha=0.01" */
export function describeDirective(d: Directive): string {
  const parts: string[] = [d.method_label];
  const cols = d.columns.length ? d.columns.join(", ") : "";
  if (d.target) parts.push(`${d.target} ~ ${cols || "predictors"}`);
  else if (cols || d.group_by) parts.push([cols, d.group_by && `by ${d.group_by}`].filter(Boolean).join(" "));
  if (d.datetime_column) parts.push(`over ${d.datetime_column}`);
  const params = Object.entries(d.parameters).map(([k, v]) => `${k}=${v}`);
  if (params.length) parts.push(params.join(", "));
  return parts.join(" · ");
}

export function hasRequests(r: MethodRequests): boolean {
  return Boolean(r.eda_methods.trim() || r.stat_tests.trim() || r.charts.trim());
}
