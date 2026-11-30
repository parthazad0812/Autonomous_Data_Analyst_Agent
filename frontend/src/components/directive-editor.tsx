"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, ListChecks } from "lucide-react";
import type { MethodRequests } from "@/types/directives";
import { hasRequests } from "@/lib/directives";

const MAX = 2000;

const FIELDS = [
  {
    key: "charts" as const,
    label: "Charts",
    placeholder: "e.g. violin plot of salary by department; histogram of age with 30 bins",
  },
  {
    key: "stat_tests" as const,
    label: "Statistical tests",
    placeholder: "e.g. Mann-Whitney U test of salary by gender at 1% significance",
  },
  {
    key: "eda_methods" as const,
    label: "EDA techniques",
    placeholder: "e.g. k-means with 4 clusters on age and income; Spearman correlation matrix",
  },
];

interface Props {
  value: MethodRequests;
  onChange: (next: MethodRequests) => void;
  /** Start expanded (used when editing existing requests). */
  defaultOpen?: boolean;
  disabled?: boolean;
}

/**
 * Optional, structured method requests next to the free-text goal. Everything here is optional:
 * techniques named in the goal text are understood too.
 */
export function DirectiveEditor({ value, onChange, defaultOpen = false, disabled = false }: Props) {
  const [open, setOpen] = useState(defaultOpen || hasRequests(value));
  const set = (patch: Partial<MethodRequests>) => onChange({ ...value, ...patch });

  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02]">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="w-full flex items-center justify-between gap-3 px-4 py-3 text-left"
      >
        <span className="flex items-center gap-2 text-sm font-semibold text-white/80">
          <ListChecks className="w-4 h-4 text-white/50" />
          Specify methods (optional)
        </span>
        {open ? <ChevronDown className="w-4 h-4 text-white/40" /> : <ChevronRight className="w-4 h-4 text-white/40" />}
      </button>

      {open && (
        <div className="px-4 pb-4 space-y-4">
          <p className="text-xs text-white/45 leading-relaxed">
            Name the exact charts, tests or techniques you want. They are checked against your columns before
            the run, carried out by the matching agent, and verified afterwards. You can also write them in the
            goal box above.
          </p>

          {FIELDS.map((f) => (
            <div key={f.key} className="space-y-1.5">
              <label htmlFor={`req-${f.key}`} className="input-label">{f.label}</label>
              <textarea
                id={`req-${f.key}`}
                value={value[f.key]}
                onChange={(e) => set({ [f.key]: e.target.value.slice(0, MAX) } as Partial<MethodRequests>)}
                placeholder={f.placeholder}
                rows={2}
                maxLength={MAX}
                disabled={disabled}
                className="input-field resize-none text-sm"
              />
            </div>
          ))}

          <fieldset className="space-y-2" disabled={disabled}>
            <legend className="input-label">Scope</legend>
            {([
              ["augment", "Requested methods + standard analysis", "Your requests are done first; the agents still run their usual analysis."],
              ["only", "Only what I requested", "Agents without a request are skipped. Faster, and uses fewer AI calls."],
            ] as const).map(([scope, title, hint]) => (
              <label key={scope} className="flex items-start gap-2.5 cursor-pointer">
                <input
                  type="radio"
                  name="directive-scope"
                  value={scope}
                  checked={value.scope === scope}
                  onChange={() => set({ scope })}
                  className="mt-1 accent-violet-500"
                />
                <span>
                  <span className="block text-sm text-white/80">{title}</span>
                  <span className="block text-xs text-white/40">{hint}</span>
                </span>
              </label>
            ))}
          </fieldset>
        </div>
      )}
    </div>
  );
}
