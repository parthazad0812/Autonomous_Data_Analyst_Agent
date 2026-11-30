import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";

const update = vi.fn();
vi.mock("@/lib/directives", async (orig) => {
  const actual = await orig<typeof import("@/lib/directives")>();
  return { ...actual, directivesApi: { ...actual.directivesApi, update: (...a: unknown[]) => update(...a) } };
});

import { DirectiveEditor } from "@/components/directive-editor";
import { DirectivePanel } from "@/components/directive-panel";
import { FindingCard } from "@/components/finding-card";
import { appendRequests, describeDirective, directiveBadge } from "@/lib/directives";
import { EMPTY_REQUESTS, type Directive, type DirectivesDoc, type MethodRequests } from "@/types/directives";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

function directive(over: Partial<Directive>): Directive {
  return {
    id: "D1", agent: "statistician", method: "mann_whitney_u", method_label: "Mann-Whitney U test",
    columns: ["salary"], group_by: "gender", target: null, datetime_column: null, parameters: { alpha: 0.01 },
    source_text: "Mann-Whitney of salary by gender at 1%", source_field: "stat_tests", validation: "accepted",
    notes: [], reason: null, outcome: "pending", outcome_reason: null, finding_ids: [], checks: {},
    repair_attempted: false, ...over,
  };
}

function doc(directives: Directive[], over: Partial<DirectivesDoc> = {}): DirectivesDoc {
  return {
    input: { stat_tests: "Mann-Whitney of salary by gender at 1%" }, scope: "augment", interpreter: "llm",
    interpreted_at: null, warnings: [], directives, summary: null, editable: true, ...over,
  };
}

describe("method-request helpers", () => {
  it("describes a directive compactly", () => {
    expect(describeDirective(directive({}))).toBe("Mann-Whitney U test · salary by gender · alpha=0.01");
    expect(describeDirective(directive({ method_label: "Linear regression (OLS)", target: "salary", columns: ["age"], group_by: null, parameters: {} })))
      .toBe("Linear regression (OLS) · salary ~ age");
  });

  it("shows outcome after a run and validation before it", () => {
    expect(directiveBadge(directive({})).label).toBe("Accepted");
    expect(directiveBadge(directive({ validation: "adjusted" })).label).toBe("Accepted (adjusted)");
    expect(directiveBadge(directive({ outcome: "fulfilled" })).label).toBe("Fulfilled");
    expect(directiveBadge(directive({ validation: "rejected", outcome: "rejected" })).label).toBe("Rejected");
  });

  it("only adds non-empty fields and a non-default scope to the upload form", () => {
    const form = new FormData();
    appendRequests(form, { ...EMPTY_REQUESTS, charts: "  box plot of salary  " });
    expect([...form.keys()]).toEqual(["charts"]);
    expect(form.get("charts")).toBe("box plot of salary");
    const only = new FormData();
    appendRequests(only, { ...EMPTY_REQUESTS, stat_tests: "anova", scope: "only" });
    expect(only.get("directive_scope")).toBe("only");
  });
});

describe("DirectiveEditor", () => {
  function Harness({ onValue }: { onValue: (v: MethodRequests) => void }) {
    const [v, setV] = useState(EMPTY_REQUESTS);
    return <DirectiveEditor value={v} onChange={(n) => { setV(n); onValue(n); }} />;
  }

  it("is collapsed by default and edits every field and the scope", () => {
    const onValue = vi.fn();
    render(<Harness onValue={onValue} />);
    expect(screen.queryByLabelText("Charts")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Specify methods/ }));
    fireEvent.change(screen.getByLabelText("Charts"), { target: { value: "violin plot of salary by department" } });
    fireEvent.change(screen.getByLabelText("Statistical tests"), { target: { value: "kruskal of salary by department" } });
    fireEvent.click(screen.getByLabelText(/Only what I requested/));
    expect(onValue).toHaveBeenLastCalledWith({
      eda_methods: "", stat_tests: "kruskal of salary by department",
      charts: "violin plot of salary by department", scope: "only",
    });
  });

  it("opens automatically when there are existing requests", () => {
    render(<DirectiveEditor value={{ ...EMPTY_REQUESTS, charts: "pie of gender" }} onChange={() => {}} />);
    expect((screen.getByLabelText("Charts") as HTMLTextAreaElement).value).toBe("pie of gender");
  });
});

describe("DirectivePanel", () => {
  it("shows how requests were understood, including rejections and notes", () => {
    render(<DirectivePanel sessionId="s1" mode="review" doc={doc([
      directive({ validation: "adjusted", notes: ["'Salary' matched to column 'salary'"] }),
      directive({ id: "D2", method_label: "Independent t-test", group_by: "department", validation: "rejected",
                  outcome: "rejected", reason: "department has 5 groups. Use One-way ANOVA instead." }),
    ], { warnings: ["The AI interpreter was unavailable, so your requests were matched by keyword."] })} />);
    expect(screen.getByText("Your requests, as understood")).toBeTruthy();
    expect(screen.getByText(/matched to column 'salary'/)).toBeTruthy();
    expect(screen.getByTestId("directive-D2").textContent).toMatch(/Rejected.*Use One-way ANOVA instead/);
    expect(screen.getByText(/matched by keyword/)).toBeTruthy();
  });

  it("edits and re-checks requests through the API", async () => {
    const updated = doc([directive({ id: "D1", method_label: "Kruskal-Wallis H test", method: "kruskal_wallis" })]);
    update.mockResolvedValue({ data: updated });
    const onUpdated = vi.fn();
    render(<DirectivePanel sessionId="s1" mode="review" doc={doc([directive({})])} onUpdated={onUpdated} />);
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    fireEvent.change(screen.getByLabelText("Statistical tests"), { target: { value: "kruskal of salary by department" } });
    fireEvent.click(screen.getByRole("button", { name: /Check again/ }));
    await waitFor(() => expect(onUpdated).toHaveBeenCalledWith(updated));
    expect(update).toHaveBeenCalledWith("s1", {
      eda_methods: "", stat_tests: "kruskal of salary by department", charts: "", scope: "augment",
    });
  });

  it("shows the server's message when re-checking fails", async () => {
    update.mockRejectedValue({ response: { data: { detail: "Requested analyses can only be changed before the analysis runs" } } });
    render(<DirectivePanel sessionId="s1" mode="review" doc={doc([directive({})])} />);
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    fireEvent.click(screen.getByRole("button", { name: /Check again/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/only be changed before/);
  });

  it("hides editing when the session is no longer editable", () => {
    render(<DirectivePanel sessionId="s1" mode="review" doc={doc([directive({})], { editable: false })} />);
    expect(screen.queryByRole("button", { name: /Edit/ })).toBeNull();
  });

  it("summarises verified outcomes after the run", () => {
    render(<DirectivePanel sessionId="s1" mode="results" doc={doc([
      directive({ outcome: "fulfilled", finding_ids: ["S001"] }),
      directive({ id: "D2", agent: "visualizer", method_label: "Violin plot", outcome: "not_performed",
                  outcome_reason: "The agent did not perform this analysis." }),
    ])} />);
    expect(screen.getByTestId("directive-summary").textContent).toBe("1 fulfilled · 1 not performed");
    expect(screen.getByText("Result: S001")).toBeTruthy();
    expect(screen.getByTestId("directive-D2").textContent).toMatch(/did not perform/);
  });
});

describe("FindingCard", () => {
  it("marks findings that answer a user request", () => {
    render(<FindingCard id="1" finding_type="hypothesis" title="MWU" description={null}
      evidence={{ directive_id: "D1", p_value: 0.004 }} confidence="high" hypothesis={null}
      visualization_path={null} created_at="2026-11-30" />);
    expect(screen.getByText(/Requested · D1/)).toBeTruthy();
    expect(screen.queryByText(/directive_id/)).toBeNull();
  });
});
