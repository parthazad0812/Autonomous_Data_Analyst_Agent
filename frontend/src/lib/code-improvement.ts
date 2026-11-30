import { api } from "@/lib/api";
import type {
  CodeReport, CodeSession, CodeSessionDetail, CodeVersion, HistoryResponse, IterationsResponse,
} from "@/types/code-improvement";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const BASE = "/code-improvement";

export const SUPPORTED_EXTENSIONS = [".py", ".js", ".mjs", ".cjs", ".ts"] as const;
export const MAX_FILE_KB = 512;
export const MAX_TEXT_CHARS = 4000;

export const LANGUAGE_BY_EXT: Record<string, { language: string; label: string }> = {
  py: { language: "python", label: "Python" },
  js: { language: "javascript", label: "JavaScript" },
  mjs: { language: "javascript", label: "JavaScript (ESM)" },
  cjs: { language: "javascript", label: "JavaScript (CommonJS)" },
  ts: { language: "typescript", label: "TypeScript" },
};

export function fileExtension(name: string): string {
  const i = name.lastIndexOf(".");
  return i === -1 ? "" : name.slice(i + 1).toLowerCase();
}

/** Client-side pre-check; the backend re-validates everything. Returns an error message or null. */
export function validateSourceFile(file: File): string | null {
  const ext = fileExtension(file.name);
  if (ext === "ipynb") return "Jupyter notebooks are not supported yet. Export the notebook as a .py script first.";
  if (!LANGUAGE_BY_EXT[ext]) return `Unsupported file type ".${ext || "none"}". Supported: ${SUPPORTED_EXTENSIONS.join(", ")}`;
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_FILE_KB * 1024) return `File too large (${(file.size / 1024).toFixed(1)} KB). Maximum: ${MAX_FILE_KB} KB.`;
  return null;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

export function errorDetail(err: unknown, fallback: string): string {
  const e = err as { response?: { data?: { detail?: unknown } } };
  const d = e.response?.data?.detail;
  return typeof d === "string" ? d : fallback;
}

export const codeApi = {
  upload(file: File, taskPrompt: string, technical: string, analytical: string) {
    const form = new FormData();
    form.append("file", file);
    form.append("task_prompt", taskPrompt);
    form.append("technical_methodology", technical);
    form.append("analytical_methodology", analytical);
    return api.post<CodeSession>(`${BASE}/upload`, form, { headers: { "Content-Type": "multipart/form-data" } });
  },
  sessions: () => api.get<{ sessions: CodeSession[]; total: number }>(`${BASE}/sessions`),
  session: (id: string) => api.get<CodeSessionDetail>(`${BASE}/${id}`),
  start: (id: string) => api.post(`${BASE}/${id}/start`),
  iterations: (id: string) => api.get<IterationsResponse>(`${BASE}/${id}/iterations`),
  versions: (id: string) => api.get<CodeVersion[]>(`${BASE}/${id}/versions`),
  history: (id: string) => api.get<HistoryResponse>(`${BASE}/${id}/history`),
  report: (id: string) => api.get<CodeReport>(`${BASE}/${id}/report`),
  regenerateReport: (id: string) => api.post<CodeReport>(`${BASE}/${id}/report/regenerate`),
  remove: (id: string) => api.delete(`${BASE}/${id}`),
};

/** Authenticated file download (PDF report or a source version). */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const token = typeof window !== "undefined" ? localStorage.getItem("access_token") ?? "" : "";
  const res = await fetch(`${API_BASE}/api/v1${BASE}${path}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) {
    let detail = `Download failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* not JSON */ }
    throw new Error(detail);
  }
  const disposition = res.headers.get("content-disposition") ?? "";
  const match = disposition.match(/filename="([^"]+)"/);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = match?.[1] ?? fallbackName;
  a.click();
  URL.revokeObjectURL(url);
}

export function wsUrl(sessionId: string, token: string): string {
  const raw = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000";
  const base = raw.replace(/\/ws\/?$/, "").replace(/\/$/, "");
  return `${base}/ws/code-improvement/${sessionId}?token=${encodeURIComponent(token)}`;
}
