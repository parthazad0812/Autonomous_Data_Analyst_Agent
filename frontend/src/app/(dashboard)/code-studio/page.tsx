"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Code2, FileCode2, Loader2, Trash2 } from "lucide-react";
import { motion } from "framer-motion";
import { CodeUploadForm, type CodeUploadValues } from "@/components/code-studio/code-upload-form";
import { StatusBadge } from "@/components/code-studio/status-badge";
import { SkeletonCard } from "@/components/skeleton";
import { codeApi, errorDetail } from "@/lib/code-improvement";
import { toast } from "@/hooks/use-toast";
import type { CodeSession } from "@/types/code-improvement";

function formatDate(iso: string) {
  return new Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
}

export default function CodeStudioPage() {
  const router = useRouter();
  const [sessions, setSessions] = useState<CodeSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  useEffect(() => {
    codeApi.sessions()
      .then((r) => setSessions(r.data.sessions))
      .catch(() => { /* empty list on failure */ })
      .finally(() => setLoading(false));
  }, []);

  async function handleSubmit(v: CodeUploadValues) {
    setUploading(true);
    setServerError(null);
    try {
      const r = await codeApi.upload(v.file, v.taskPrompt, v.technicalMethodology, v.analyticalMethodology);
      toast.success("Source file validated. Review the configuration and start the improvement.");
      router.push(`/code-studio/${r.data.id}`);
    } catch (err) {
      setServerError(errorDetail(err, "Upload failed. Please try again."));
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(id: string) {
    setDeleting(id);
    try {
      await codeApi.remove(id);
      setSessions((s) => s.filter((x) => x.id !== id));
    } catch (err) {
      toast.error(errorDetail(err, "Could not delete the session."));
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="space-y-8 animate-in">
      <header>
        <div className="flex items-center gap-2.5 mb-2">
          <div className="w-9 h-9 rounded-lg bg-violet-500/10 border border-violet-400/20 flex items-center justify-center">
            <Code2 className="w-4 h-4 text-violet-300" />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Code Improvement Studio</h1>
        </div>
        <p className="text-sm text-white/45 max-w-3xl leading-relaxed">
          Upload one source file, describe the outcome you want and the methodology to respect. The studio improves it
          through three automatic iterations, validates every version in an isolated sandbox (up to three attempts each,
          with self-repair) and produces a measured technical report.
        </p>
      </header>

      <div className="grid gap-8 lg:grid-cols-[1fr_360px]">
        <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} className="glass-card-elevated p-6 sm:p-7">
          <CodeUploadForm onSubmit={handleSubmit} busy={uploading} serverError={serverError} />
        </motion.div>

        <aside className="space-y-4">
          <h2 className="text-[11px] font-bold text-white/40 uppercase tracking-widest px-1">Recent sessions</h2>
          {loading ? Array.from({ length: 3 }).map((_, i) => <SkeletonCard key={i} />) : sessions.length === 0 ? (
            <div className="glass-card border-dashed p-8 text-center">
              <FileCode2 className="w-5 h-5 text-white/30 mx-auto mb-3" />
              <p className="text-sm text-white/45">No improvement sessions yet.</p>
            </div>
          ) : sessions.slice(0, 12).map((s) => (
            <div key={s.id} role="link" tabIndex={0} onClick={() => router.push(`/code-studio/${s.id}`)}
              onKeyDown={(e) => e.key === "Enter" && router.push(`/code-studio/${s.id}`)}
              className="group relative p-4 rounded-xl border border-white/[0.06] bg-white/[0.02] hover:bg-white/[0.04] cursor-pointer transition-colors">
              <div className="flex items-start justify-between gap-2 pr-8">
                <p className="text-sm font-semibold text-white/85 truncate">{s.original_filename}</p>
                <StatusBadge status={s.status === "completed" ? s.final_status ?? s.status : s.status} size="xs" />
              </div>
              <p className="text-xs text-white/40 truncate mt-1">{s.task_prompt}</p>
              <p className="text-[11px] text-white/30 mt-1.5">{s.programming_language} · {s.line_count} lines · {formatDate(s.created_at)}</p>
              {s.status !== "running" && (
                <button aria-label={`Delete ${s.original_filename}`} onClick={(e) => { e.stopPropagation(); handleDelete(s.id); }}
                  className="absolute right-3 top-3 p-1.5 rounded-md text-white/25 opacity-0 group-hover:opacity-100 hover:text-red-400 hover:bg-red-500/10 transition-all">
                  {deleting === s.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                </button>
              )}
            </div>
          ))}
        </aside>
      </div>
    </div>
  );
}
