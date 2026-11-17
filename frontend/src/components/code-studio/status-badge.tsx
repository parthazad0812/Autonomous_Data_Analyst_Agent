"use client";

import { AlertTriangle, CheckCircle2, CircleDashed, CircleSlash, Clock, Loader2, MinusCircle, XCircle } from "lucide-react";

type Tone = "good" | "bad" | "warn" | "neutral" | "info";

const TONES: Record<Tone, { color: string; bg: string; border: string }> = {
  good: { color: "#34d399", bg: "rgba(16,185,129,0.10)", border: "rgba(16,185,129,0.25)" },
  bad: { color: "#f87171", bg: "rgba(239,68,68,0.10)", border: "rgba(239,68,68,0.25)" },
  warn: { color: "#fbbf24", bg: "rgba(245,158,11,0.10)", border: "rgba(245,158,11,0.25)" },
  neutral: { color: "#a1a1aa", bg: "rgba(255,255,255,0.04)", border: "rgba(255,255,255,0.08)" },
  info: { color: "#a78bfa", bg: "rgba(139,92,246,0.12)", border: "rgba(139,92,246,0.3)" },
};

const STATUS: Record<string, { tone: Tone; label: string; icon: React.ElementType }> = {
  // checks & attempts
  passed: { tone: "good", label: "Passed", icon: CheckCircle2 },
  failed: { tone: "bad", label: "Failed", icon: XCircle },
  skipped: { tone: "neutral", label: "Skipped", icon: MinusCircle },
  unavailable: { tone: "neutral", label: "Unavailable", icon: CircleSlash },
  environment_blocked: { tone: "warn", label: "Environment-blocked", icon: AlertTriangle },
  unvalidated: { tone: "neutral", label: "Unvalidated", icon: CircleSlash },
  // final status
  validated: { tone: "good", label: "Validated", icon: CheckCircle2 },
  partially_validated: { tone: "warn", label: "Partially validated", icon: AlertTriangle },
  failed_validation: { tone: "bad", label: "Failed validation", icon: XCircle },
  execution_unavailable: { tone: "neutral", label: "Execution unavailable", icon: CircleSlash },
  // sessions & iterations
  pending: { tone: "neutral", label: "Pending", icon: Clock },
  running: { tone: "info", label: "Running", icon: Loader2 },
  completed: { tone: "good", label: "Completed", icon: CheckCircle2 },
  interrupted: { tone: "warn", label: "Interrupted", icon: AlertTriangle },
  waiting: { tone: "neutral", label: "Waiting", icon: CircleDashed },
};

export function statusTone(status: string | null | undefined): Tone {
  return STATUS[status ?? ""]?.tone ?? "neutral";
}

/** Status pill — always icon + text, never colour alone. */
export function StatusBadge({ status, label, size = "sm" }: { status: string | null | undefined; label?: string; size?: "xs" | "sm" }) {
  const cfg = STATUS[status ?? ""] ?? { tone: "neutral" as Tone, label: status ?? "—", icon: CircleDashed };
  const tone = TONES[cfg.tone];
  const Icon = cfg.icon;
  return (
    <span
      data-testid="status-badge"
      data-status={status ?? ""}
      className={`inline-flex items-center gap-1.5 rounded-md border font-medium whitespace-nowrap ${size === "xs" ? "px-1.5 py-0.5 text-[10px]" : "px-2 py-1 text-xs"}`}
      style={{ color: tone.color, background: tone.bg, borderColor: tone.border }}
    >
      <Icon className={`${size === "xs" ? "w-3 h-3" : "w-3.5 h-3.5"} ${status === "running" ? "animate-spin" : ""}`} />
      {label ?? cfg.label}
    </span>
  );
}
