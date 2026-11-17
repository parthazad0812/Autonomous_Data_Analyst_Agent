import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CodeUploadForm } from "./code-upload-form";
import { IterationTimeline } from "./iteration-timeline";
import { buildRows, DiffViewer } from "./diff-viewer";
import { ChecksGrid } from "./validation-panel";
import { ResultsPanel } from "./results-panel";
import { useCodeImprovementStream } from "@/hooks/use-code-improvement-stream";
import type { CodeVersion, ExecutionAttempt, HistoryResponse, Iteration } from "@/types/code-improvement";

afterEach(cleanup);

function file(name: string, content = "print(1)\n") {
  return new File([content], name, { type: "text/plain" });
}

function pick(f: File) {
  fireEvent.change(screen.getByTestId("code-file-input"), { target: { files: [f] } });
}

// ── Upload & configuration ──────────────────────────────────────────────────

describe("CodeUploadForm", () => {
  it("rejects unsupported files with a clear reason", () => {
    render(<CodeUploadForm onSubmit={vi.fn()} />);
    pick(file("analysis.ipynb", "{}"));
    expect(screen.getByRole("alert").textContent).toMatch(/notebooks are not supported/i);
    pick(file("tool.rb"));
    expect(screen.getByRole("alert").textContent).toMatch(/Unsupported file type ".rb"/);
    pick(file("empty.py", ""));
    expect(screen.getByRole("alert").textContent).toMatch(/empty/);
  });

  it("shows filename, detected language and size for a valid file", () => {
    render(<CodeUploadForm onSubmit={vi.fn()} />);
    pick(file("model.ts", "const x: number = 1;\n"));
    expect(screen.getByTestId("selected-filename").textContent).toBe("model.ts");
    expect(screen.getByTestId("detected-language").textContent).toBe("TypeScript");
    expect(screen.getByText(/21 B/)).toBeTruthy();
  });

  it("requires a task prompt", async () => {
    const onSubmit = vi.fn();
    render(<CodeUploadForm onSubmit={onSubmit} />);
    pick(file("a.py"));
    fireEvent.click(screen.getByTestId("upload-submit"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Describe what the improvement should achieve/);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits the prompt and both methodologies", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<CodeUploadForm onSubmit={onSubmit} />);
    pick(file("stats.py"));
    fireEvent.change(screen.getByLabelText(/^Task/), { target: { value: "  Make it faster  " } });
    fireEvent.change(screen.getByLabelText(/Technical methodology/), { target: { value: "Vectorise with NumPy" } });
    fireEvent.change(screen.getByLabelText(/Analytical methodology/), { target: { value: "Welch's t-test" } });
    fireEvent.click(screen.getByTestId("upload-submit"));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const v = onSubmit.mock.calls[0][0];
    expect(v.file.name).toBe("stats.py");
    expect(v.taskPrompt).toBe("Make it faster");
    expect(v.technicalMethodology).toBe("Vectorise with NumPy");
    expect(v.analyticalMethodology).toBe("Welch's t-test");
  });

  it("fills the task from an example", () => {
    render(<CodeUploadForm onSubmit={vi.fn()} />);
    fireEvent.click(screen.getByText("Improve modularity and maintainability."));
    expect((screen.getByLabelText(/^Task/) as HTMLTextAreaElement).value).toBe("Improve modularity and maintainability.");
  });
});

// ── Progress display ─────────────────────────────────────────────────────────

function attempt(n: number, status: ExecutionAttempt["execution_status"], error: string | null = null, repairable = false): ExecutionAttempt {
  return {
    id: `a${n}${status}`, attempt_number: n, is_baseline: false, source: "", execution_status: status, stdout: null,
    stderr: null, exit_code: null, error_type: error, error_message: error, repairable, validation_results: null,
    environment_details: null, repair_diagnosis: null, duration_seconds: 1, peak_memory_mb: null, created_at: "",
  };
}

function iteration(n: number, partial: Partial<Iteration>): Iteration {
  return {
    id: `it${n}`, iteration_number: n, input_version: n - 1, status: "completed", validation_status: "passed",
    change_summary: null, improvement_rationale: null, no_change_reason: null, methodology_adherence: null,
    methodology_conflicts: null, carried_in_errors: null, unresolved_errors: null, resolved_errors: null,
    diff_stats: { lines_added: 4, lines_removed: 2, hunks_added: 1, hunks_removed: 0, hunks_modified: 1, similarity: 0.8 },
    metrics: null, llm_error: null, started_at: "", completed_at: "", attempts: [], ...partial,
  };
}

describe("IterationTimeline", () => {
  it("shows iteration status, attempt counts, carried errors and live progress", () => {
    const its = [
      iteration(1, { status: "failed", validation_status: "failed",
        attempts: [attempt(1, "failed", "runtime_error", true), attempt(2, "failed", "runtime_error", true), attempt(3, "failed", "runtime_error", true)],
        unresolved_errors: [{ iteration: 1, category: "runtime_error", message: "ZeroDivisionError", environment: false }] }),
      iteration(2, { status: "running", validation_status: null, attempts: [],
        carried_in_errors: [{ iteration: 1, category: "runtime_error", message: "x", environment: false }] }),
    ];
    render(<IterationTimeline iterations={its} sessionStatus="running" currentIteration={2}
      events={[{ type: "code_improvement", event: "ai_analysis", iteration: 2, message: "Iteration 2: AI is reviewing…" }]} />);
    const first = within(screen.getByTestId("iteration-card-1"));
    expect(first.getByText("Execution attempts 3/3")).toBeTruthy();
    expect(first.getByText(/Unresolved → iteration 2: Runtime error/)).toBeTruthy();
    expect(first.getAllByText(/sent back for repair/)).toHaveLength(3);
    const second = within(screen.getByTestId("iteration-card-2"));
    expect(second.getByText(/Carried in: Runtime error/)).toBeTruthy();
    expect(second.getByText("Iteration 2: AI is reviewing…")).toBeTruthy();
    expect(second.getAllByTestId("status-badge")[0].dataset.status).toBe("running");
    const third = within(screen.getByTestId("iteration-card-3"));
    expect(third.getAllByTestId("status-badge")[0].dataset.status).toBe("waiting");
  });

  it("labels environment problems differently from code defects", () => {
    render(<IterationTimeline iterations={[iteration(1, { validation_status: "environment_blocked",
      attempts: [attempt(1, "environment_blocked", "dependency_missing", false)] })]} sessionStatus="completed" currentIteration={3} events={[]} />);
    expect(screen.getByText(/environment issue, not repaired by rewriting code/)).toBeTruthy();
  });
});

// ── Execution logs / validation ──────────────────────────────────────────────

describe("ChecksGrid", () => {
  it("distinguishes passed, failed, skipped and unavailable checks", () => {
    render(<ChecksGrid checks={{
      syntax: { status: "passed", summary: "ok", error_count: 0 },
      type_check: { status: "failed", summary: "2 type errors", error_count: 2,
        details: { issues: [{ line: 3, rule: "reportArgumentType", message: "bad arg" }] } },
      tests: { status: "skipped", summary: "no tests", error_count: null },
      runtime: { status: "unavailable", summary: "sandbox down", error_count: null },
    }} />);
    const status = (k: string) => within(screen.getByTestId(`check-${k}`)).getByTestId("status-badge").dataset.status;
    expect(status("syntax")).toBe("passed");
    expect(status("type_check")).toBe("failed");
    expect(status("tests")).toBe("skipped");
    expect(status("runtime")).toBe("unavailable");
    expect(screen.getByText(/L3 \[reportArgumentType\] bad arg/)).toBeTruthy();
  });

  it("explains attempts without checks", () => {
    render(<ChecksGrid checks={{}} />);
    expect(screen.getByText(/no usable code/)).toBeTruthy();
  });
});

// ── Code comparison ─────────────────────────────────────────────────────────

const V0 = "a = 1\nb = 2\nc = 3\n";
const V1 = "a = 1\nb = 20\nc = 3\nd = 4\n";
const versions: CodeVersion[] = [
  { version: 0, key: "original", label: "Original", source: V0, validation_status: "passed" },
  { version: 1, key: "v1", label: "Iteration 1", source: V1, validation_status: "passed" },
];
const diffs: HistoryResponse["diffs"] = [{
  iteration: 1, from: "v0", to: "v1", identical: false, unified: "",
  stats: { lines_added: 2, lines_removed: 1, hunks_added: 1, hunks_removed: 0, hunks_modified: 1, similarity: 0.8 },
  blocks: [
    { tag: "equal", old_start: 0, old_end: 1, new_start: 0, new_end: 1 },
    { tag: "replace", old_start: 1, old_end: 2, new_start: 1, new_end: 2 },
    { tag: "equal", old_start: 2, old_end: 3, new_start: 2, new_end: 3 },
    { tag: "insert", old_start: 3, old_end: 3, new_start: 3, new_end: 4 },
    { tag: "equal", old_start: 3, old_end: 4, new_start: 4, new_end: 5 },
  ],
}];

describe("DiffViewer", () => {
  it("builds side-by-side rows from measured diff blocks", () => {
    const rows = buildRows(V0, V1, diffs[0].blocks, new Set());
    expect(rows.map((r) => r.kind)).toEqual(["equal", "modified", "equal", "added", "equal"]);
    expect(rows[1]).toMatchObject({ oldLine: "b = 2", newLine: "b = 20", oldNo: 2, newNo: 2 });
    expect(rows[3]).toMatchObject({ newLine: "d = 4", oldLine: undefined });
  });

  it("folds long unchanged runs", () => {
    const old = Array.from({ length: 30 }, (_, i) => `x${i}`).join("\n");
    const rows = buildRows(old, old + "\nnew", [
      { tag: "equal", old_start: 0, old_end: 30, new_start: 0, new_end: 30 },
      { tag: "insert", old_start: 30, old_end: 30, new_start: 30, new_end: 31 },
    ], new Set());
    expect(rows.find((r) => r.kind === "fold")?.hidden).toBe(27);
  });

  it("renders the comparison and switches to unified view", () => {
    render(<DiffViewer versions={versions} diffs={diffs} language="python" />);
    expect(screen.getByRole("tab", { name: "Original → Iteration 1" })).toBeTruthy();
    const table = screen.getByTestId("diff-table");
    expect(table.querySelectorAll('tr[data-kind="modified"]').length).toBe(1);
    expect(table.querySelectorAll('tr[data-kind="added"]').length).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: /unified view/i }));
    expect(screen.getByTestId("diff-table").querySelectorAll('tr[data-kind="removed"]').length).toBe(1);
    expect(screen.getByTestId("diff-table").querySelectorAll('tr[data-kind="added"]').length).toBe(2);
  });
});

// ── Results & downloads ──────────────────────────────────────────────────────

describe("ResultsPanel", () => {
  it("offers every version, the final source and the PDF report", async () => {
    const onDownload = vi.fn().mockResolvedValue(undefined);
    render(<ResultsPanel versions={versions} onDownload={onDownload} changes={[]} metricVersions={[]} metrics={[]}
      report={{ session_id: "s", status: "completed", report_markdown: "# Report", has_pdf: true, error_message: null, updated_at: null,
        recommendations: [{ title: "Add tests", what: "w", why: "y", expected_benefit: "b", approach: "a", priority: "essential" }] }} />);
    fireEvent.click(screen.getByTestId("download-original"));
    await waitFor(() => expect(onDownload).toHaveBeenCalledWith("/download/original", "Original"));
    fireEvent.click(screen.getByTestId("download-final"));
    await waitFor(() => expect(onDownload).toHaveBeenCalledWith("/download/final", "final"));
    fireEvent.click(screen.getByTestId("download-pdf"));
    await waitFor(() => expect(onDownload).toHaveBeenCalledWith("/report/pdf", "report.pdf"));
    expect(screen.getByText("Add tests")).toBeTruthy();
    expect(screen.getByText("essential")).toBeTruthy();
  });

  it("offers report regeneration when the report failed", async () => {
    const onRegenerate = vi.fn().mockResolvedValue(undefined);
    render(<ResultsPanel versions={versions} onDownload={vi.fn()} onRegenerate={onRegenerate} changes={[]} metricVersions={[]} metrics={[]}
      report={{ session_id: "s", status: "failed", report_markdown: null, has_pdf: false, error_message: "boom", updated_at: null, recommendations: [] }} />);
    expect(screen.getByText(/All code versions are preserved/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Regenerate report/ }));
    await waitFor(() => expect(onRegenerate).toHaveBeenCalled());
  });
});

// ── Live stream hook ─────────────────────────────────────────────────────────

class FakeSocket {
  static instances: FakeSocket[] = [];
  url: string;
  onopen?: () => void;
  onmessage?: (e: { data: string }) => void;
  onclose?: (e: { code: number }) => void;
  onerror?: () => void;
  closed = false;
  constructor(url: string) { this.url = url; FakeSocket.instances.push(this); }
  close() { this.closed = true; }
}

describe("useCodeImprovementStream", () => {
  beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeSocket as unknown as typeof WebSocket);
    localStorage.setItem("access_token", "tok123");
  });
  afterEach(() => vi.unstubAllGlobals());

  it("connects with the token, delivers events and re-syncs on connect", () => {
    const onEvent = vi.fn();
    const onConnect = vi.fn();
    const { result, unmount } = renderHook(() => useCodeImprovementStream({ sessionId: "s1", enabled: true, onEvent, onConnect }));
    const ws = FakeSocket.instances[0];
    expect(ws.url).toMatch(/\/ws\/code-improvement\/s1\?token=tok123$/);
    act(() => ws.onopen?.());
    expect(onConnect).toHaveBeenCalled();
    act(() => ws.onmessage?.({ data: JSON.stringify({ type: "code_improvement", event: "iteration_started", iteration: 1 }) }));
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ event: "iteration_started" }));
    expect(result.current.events).toHaveLength(1);
    unmount();
    expect(ws.closed).toBe(true);
  });

  it("does not reconnect after an authorization rejection", () => {
    vi.useFakeTimers();
    renderHook(() => useCodeImprovementStream({ sessionId: "s1", enabled: true }));
    act(() => FakeSocket.instances[0].onclose?.({ code: 4401 }));
    act(() => { vi.advanceTimersByTime(20000); });
    expect(FakeSocket.instances).toHaveLength(1);
    vi.useRealTimers();
  });

  it("reconnects after a network drop", () => {
    vi.useFakeTimers();
    renderHook(() => useCodeImprovementStream({ sessionId: "s1", enabled: true }));
    act(() => FakeSocket.instances[0].onclose?.({ code: 1006 }));
    act(() => { vi.advanceTimersByTime(1100); });
    expect(FakeSocket.instances).toHaveLength(2);
    vi.useRealTimers();
  });
});
