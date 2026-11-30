import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }), useParams: () => ({}) }));

const upload = vi.fn();
const sessions = vi.fn();
vi.mock("@/lib/code-improvement", async (orig) => {
  const actual = await orig<typeof import("@/lib/code-improvement")>();
  return { ...actual, codeApi: { ...actual.codeApi, upload: (...a: unknown[]) => upload(...a), sessions: () => sessions() } };
});

import CodeStudioPage from "./page";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("Code Improvement Studio page", () => {
  it("uploads the file with the prompt and methodologies, then opens the session", async () => {
    sessions.mockResolvedValue({ data: { sessions: [], total: 0 } });
    upload.mockResolvedValue({ data: { id: "sess-1" } });
    render(<CodeStudioPage />);
    expect(await screen.findByText("No improvement sessions yet.")).toBeTruthy();

    fireEvent.change(screen.getByTestId("code-file-input"), { target: { files: [new File(["print(1)\n"], "job.py")] } });
    fireEvent.change(screen.getByLabelText(/^Task/), { target: { value: "Refactor without changing behaviour" } });
    fireEvent.change(screen.getByLabelText(/Technical methodology/), { target: { value: "Use dataclasses" } });
    fireEvent.click(screen.getByTestId("upload-submit"));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/code-studio/sess-1"));
    const [file, task, technical, analytical] = upload.mock.calls[0];
    expect((file as File).name).toBe("job.py");
    expect(task).toBe("Refactor without changing behaviour");
    expect(technical).toBe("Use dataclasses");
    expect(analytical).toBe("");
  });

  it("shows the server's validation message when the upload is rejected", async () => {
    sessions.mockResolvedValue({ data: { sessions: [], total: 0 } });
    upload.mockRejectedValue({ response: { data: { detail: "File has 9000 lines. Maximum supported: 4000 lines" } } });
    render(<CodeStudioPage />);
    fireEvent.change(screen.getByTestId("code-file-input"), { target: { files: [new File(["x = 1\n"], "big.py")] } });
    fireEvent.change(screen.getByLabelText(/^Task/), { target: { value: "Improve it" } });
    fireEvent.click(screen.getByTestId("upload-submit"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Maximum supported: 4000 lines/);
    expect(push).not.toHaveBeenCalled();
  });

  it("lists previous sessions with their validation outcome", async () => {
    sessions.mockResolvedValue({ data: { total: 1, sessions: [{
      id: "s9", original_filename: "etl.ts", programming_language: "typescript", line_count: 120, task_prompt: "Speed up",
      status: "completed", final_status: "partially_validated", created_at: "2026-11-17T10:00:00Z",
    }] } });
    render(<CodeStudioPage />);
    expect(await screen.findByText("etl.ts")).toBeTruthy();
    expect(screen.getByText("Partially validated")).toBeTruthy();
    fireEvent.click(screen.getByText("etl.ts"));
    expect(push).toHaveBeenCalledWith("/code-studio/s9");
  });
});
