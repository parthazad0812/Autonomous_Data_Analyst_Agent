"use client";

import { Fragment, useMemo, useState } from "react";
import { ChevronsUpDown, Columns2, Rows3 } from "lucide-react";
import { highlightLines } from "./highlight";
import type { CodeVersion, HistoryResponse } from "@/types/code-improvement";
import "./code-studio.css";

type Diff = HistoryResponse["diffs"][number];

export interface DiffRow {
  kind: "equal" | "added" | "removed" | "modified" | "fold";
  oldNo?: number;
  newNo?: number;
  oldLine?: string;
  newLine?: string;
  hidden?: number;
  foldId?: number;
}

const CONTEXT = 3;

/** Turn backend opcode blocks + the two full texts into side-by-side rows (long unchanged runs folded). */
export function buildRows(oldText: string, newText: string, blocks: Diff["blocks"], expanded: Set<number>): DiffRow[] {
  const a = oldText.split("\n");
  const b = newText.split("\n");
  const rows: DiffRow[] = [];
  blocks.forEach((blk, bi) => {
    if (blk.tag === "equal") {
      const len = blk.old_end - blk.old_start;
      const lines = Array.from({ length: len }, (_, k) => k);
      const foldable = len > CONTEXT * 2 + 2 && !expanded.has(bi);
      const keep = foldable
        ? [...lines.slice(0, bi === 0 ? 0 : CONTEXT), -1, ...lines.slice(len - (bi === blocks.length - 1 ? 0 : CONTEXT))]
        : lines;
      for (const k of keep) {
        if (k === -1) {
          const shown = (bi === 0 ? 0 : CONTEXT) + (bi === blocks.length - 1 ? 0 : CONTEXT);
          rows.push({ kind: "fold", hidden: len - shown, foldId: bi });
        } else {
          rows.push({ kind: "equal", oldNo: blk.old_start + k + 1, newNo: blk.new_start + k + 1,
            oldLine: a[blk.old_start + k], newLine: b[blk.new_start + k] });
        }
      }
      return;
    }
    const oldLen = blk.old_end - blk.old_start;
    const newLen = blk.new_end - blk.new_start;
    for (let k = 0; k < Math.max(oldLen, newLen); k++) {
      const hasOld = k < oldLen, hasNew = k < newLen;
      rows.push({
        kind: blk.tag === "insert" ? "added" : blk.tag === "delete" ? "removed" : "modified",
        oldNo: hasOld ? blk.old_start + k + 1 : undefined, newNo: hasNew ? blk.new_start + k + 1 : undefined,
        oldLine: hasOld ? a[blk.old_start + k] : undefined, newLine: hasNew ? b[blk.new_start + k] : undefined,
      });
    }
  });
  return rows;
}

interface Props {
  versions: CodeVersion[];
  diffs: Diff[];
  language: string;
}

/** Compare Original → Iteration 1 → Iteration 2 → Iteration 3 using the measured backend diffs. */
export function DiffViewer({ versions, diffs, language }: Props) {
  const pairs = useMemo(() => diffs.map((d) => {
    const fromKey = d.from === "original" ? "original" : d.from;   // "v0" is the original
    const from = versions.find((v) => v.key === fromKey || (d.from === "v0" && v.key === "original"));
    const to = versions.find((v) => v.key === d.to);
    const label = d.iteration == null ? `Original → ${to?.label ?? "Final"} (overall)` : `${from?.label ?? d.from} → ${to?.label ?? d.to}`;
    return { d, from, to, label };
  }).filter((p) => p.from && p.to), [diffs, versions]);

  const [selected, setSelected] = useState(0);
  const [mode, setMode] = useState<"split" | "unified">("split");
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const pair = pairs[Math.min(selected, pairs.length - 1)];

  const rows = useMemo(
    () => (pair ? buildRows(pair.from!.source, pair.to!.source, pair.d.blocks, expanded) : []),
    [pair, expanded],
  );
  const hlOld = useMemo(() => (pair ? highlightLines(pair.from!.source, language) : []), [pair, language]);
  const hlNew = useMemo(() => (pair ? highlightLines(pair.to!.source, language) : []), [pair, language]);

  if (!pair) return <p className="text-sm text-white/40">No versions to compare yet.</p>;

  const cell = (html: string | undefined) => <span dangerouslySetInnerHTML={{ __html: html ?? "" }} />;
  const rowClass = (side: "old" | "new", r: DiffRow) => {
    if (r.kind === "equal") return "";
    if (side === "old") return r.oldLine === undefined ? "cs-row-empty" : "cs-row-removed";
    return r.newLine === undefined ? "cs-row-empty" : "cs-row-added";
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Version pair" className="flex flex-wrap gap-1.5">
          {pairs.map((p, i) => (
            <button key={p.label} role="tab" aria-selected={i === selected} onClick={() => { setSelected(i); setExpanded(new Set()); }}
              className={`text-xs px-2.5 py-1.5 rounded-md border transition-colors ${i === selected
                ? "border-violet-400/40 bg-violet-500/10 text-white" : "border-white/[0.06] text-white/50 hover:text-white/80"}`}>
              {p.label}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-3 text-xs">
          <span className="text-emerald-400">+{pair.d.stats.lines_added}</span>
          <span className="text-red-400">−{pair.d.stats.lines_removed}</span>
          <button onClick={() => setMode(mode === "split" ? "unified" : "split")} className="btn-ghost text-xs py-1"
            aria-label={mode === "split" ? "Switch to unified view" : "Switch to side-by-side view"}>
            {mode === "split" ? <Rows3 className="w-3.5 h-3.5" /> : <Columns2 className="w-3.5 h-3.5" />}
            {mode === "split" ? "Unified" : "Side by side"}
          </button>
        </div>
      </div>

      {pair.d.identical ? (
        <p className="text-sm text-white/45 glass-card p-4">No changes between these versions.</p>
      ) : (
        <div className="rounded-xl border border-white/[0.06] bg-[#0a0a0f] overflow-auto max-h-[70vh]" data-testid="diff-table">
          <table className="cs-code w-full border-collapse">
            {mode === "split" && (
              <thead className="sticky top-0 bg-[#0d0d14] text-[11px] text-white/45">
                <tr><th colSpan={2} className="text-left px-3 py-2 font-medium">{pair.from!.label}</th>
                  <th colSpan={2} className="text-left px-3 py-2 font-medium border-l border-white/[0.06]">{pair.to!.label}</th></tr>
              </thead>
            )}
            <tbody>
              {rows.map((r, i) => {
                if (r.kind === "fold") {
                  return (
                    <tr key={i}><td colSpan={mode === "split" ? 4 : 3} className="text-center py-1 bg-white/[0.02]">
                      <button className="text-[11px] text-white/40 hover:text-white/70 inline-flex items-center gap-1"
                        onClick={() => setExpanded(new Set([...expanded, r.foldId!]))}>
                        <ChevronsUpDown className="w-3 h-3" /> {r.hidden} unchanged lines
                      </button>
                    </td></tr>
                  );
                }
                if (mode === "split") {
                  return (
                    <tr key={i} data-kind={r.kind}>
                      <td className={`cs-gutter ${rowClass("old", r)}`}>{r.oldNo ?? ""}</td>
                      <td className={`px-2 whitespace-pre ${rowClass("old", r)}`}>{cell(r.oldNo ? hlOld[r.oldNo - 1] : undefined)}</td>
                      <td className={`cs-gutter border-l border-white/[0.06] ${rowClass("new", r)}`}>{r.newNo ?? ""}</td>
                      <td className={`px-2 whitespace-pre ${rowClass("new", r)}`}>{cell(r.newNo ? hlNew[r.newNo - 1] : undefined)}</td>
                    </tr>
                  );
                }
                // unified: removed lines first, then added lines
                const out = [];
                if (r.kind === "equal") {
                  out.push(<tr key={i}><td className="cs-gutter">{r.oldNo}</td><td className="cs-gutter">{r.newNo}</td>
                    <td className="px-2 whitespace-pre">{cell(hlNew[r.newNo! - 1])}</td></tr>);
                } else {
                  if (r.oldLine !== undefined) out.push(<tr key={`${i}o`} className="cs-row-removed" data-kind="removed"><td className="cs-gutter">{r.oldNo}</td><td className="cs-gutter" />
                    <td className="px-2 whitespace-pre"><span className="cs-marker-removed">- </span>{cell(hlOld[r.oldNo! - 1])}</td></tr>);
                  if (r.newLine !== undefined) out.push(<tr key={`${i}n`} className="cs-row-added" data-kind="added"><td className="cs-gutter" /><td className="cs-gutter">{r.newNo}</td>
                    <td className="px-2 whitespace-pre"><span className="cs-marker-added">+ </span>{cell(hlNew[r.newNo! - 1])}</td></tr>);
                }
                return <Fragment key={i}>{out}</Fragment>;
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
