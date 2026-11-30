import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ReportViewer } from "@/components/report-viewer";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("ReportViewer HTML handling", () => {
  it("shows escaped tag-like text literally and drops unknown raw tags without React errors", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const { container } = render(<ReportViewer showActions={false} markdown={[
      "## Requested Analyses",
      "",
      "| # | Result / reason |",
      "|---|---|",
      "| D1 | Independent t-test of \\<value> by \\<group> |",
      "",
      "Legacy report text with a raw <group> tag.",
    ].join("\n")} />);

    expect(container.textContent).toContain("Independent t-test of <value> by <group>");
    expect(container.querySelector("group, value")).toBeNull();
    expect(errors.mock.calls.flat().join(" ")).not.toMatch(/unrecognized in this browser/);
  });

  it("keeps safe HTML and strips script-capable attributes", () => {
    const { container } = render(<ReportViewer showActions={false}
      markdown={'Line one<br/>line two\n\n<img src="https://example.com/c.png" alt="chart" onerror="alert(1)">'} />);
    expect(container.querySelector("br")).not.toBeNull();
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toBe("https://example.com/c.png");
    expect(img?.getAttribute("onerror")).toBeNull();
  });

  it("still renders Markdown tables", () => {
    render(<ReportViewer showActions={false} markdown={"| a | b |\n|---|---|\n| 1 | 2 |"} />);
    expect(screen.getByRole("table")).toBeTruthy();
  });
});
