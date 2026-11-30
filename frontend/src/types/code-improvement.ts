// ── Code Improvement Studio types (mirror backend/app/schemas/code_improvement.py) ──

export type CodeLanguage = "python" | "javascript" | "typescript";
export type CodeSessionStatus = "pending" | "running" | "completed" | "failed" | "interrupted";
export type FinalStatus = "validated" | "partially_validated" | "failed_validation" | "execution_unavailable";
export type ValidationStatus = "passed" | "failed" | "environment_blocked" | "unvalidated";
export type CheckStatus = "passed" | "failed" | "skipped" | "unavailable";

export interface CodeSession {
  id: string;
  title: string | null;
  original_filename: string;
  programming_language: CodeLanguage;
  file_size_bytes: number;
  line_count: number;
  task_prompt: string;
  technical_methodology: string | null;
  analytical_methodology: string | null;
  status: CodeSessionStatus;
  stage: string | null;
  current_iteration: number;
  final_status: FinalStatus | null;
  error_message: string | null;
  upload_warnings: string[] | null;
  total_llm_calls: number;
  created_at: string;
  updated_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface CheckResult {
  status: CheckStatus;
  summary: string;
  error_count: number | null;
  details?: {
    tool?: string;
    issues?: Array<{ line?: number; rule?: string | null; code?: number; message?: string; severity?: string }>;
    stdout?: string;
    stderr?: string;
    exit_code?: number | null;
    duration_seconds?: number;
    peak_memory_mb?: number | null;
    timed_out?: boolean;
    [key: string]: unknown;
  };
}

export interface MetricValue {
  value: number | null;
  unit: string;
  source: string;
  available: boolean;
  note: string | null;
}

export interface ValidationSummary {
  status: ValidationStatus;
  error_category: string | null;
  error_message: string | null;
  checks: Record<string, CheckResult>;
  metrics: Record<string, MetricValue>;
  runtime?: { stdout?: string; stderr?: string; exit_code?: number | null };
}

export interface ComparativeRow {
  metric: string;
  label: string;
  unit: string;
  source?: string;
  values: Record<string, number | null>;
  change: "improved" | "regressed" | "unchanged" | "unavailable" | "changed";
}

export interface IterationSummary {
  iteration_number: number;
  status: string;
  validation_status: ValidationStatus | null;
  attempts: number;
  lines_added: number | null;
  lines_removed: number | null;
  unresolved_errors: number;
}

export interface Capability {
  id: string;
  title: string;
  modelled_on: string;
  description: string;
  reason: string;
  selected_by: string;
  mandatory: boolean;
}

export interface EnvironmentInfo {
  language?: string;
  required_runtime?: string;
  imports?: string[];
  dependencies?: {
    standard_library: string[];
    third_party_available: string[];
    missing: string[];
    unverified?: string[];
    local_imports: string[];
  };
  sandbox?: string;
  sandbox_available?: boolean;
  sandbox_reason?: string;
  python_version?: string | null;
  node_version?: string | null;
  tools?: Record<string, string | null>;
  runtime_limit_seconds?: number;
  memory_limit_mb?: number | null;
  network?: string;
  dependency_installation?: string;
  notes?: string[];
  domain?: string;
  domain_label?: string;
}

export interface CodeSessionDetail extends CodeSession {
  environment: EnvironmentInfo | null;
  capabilities: Capability[] | null;
  original_assessment: Record<string, unknown> | null;
  baseline_validation: ValidationSummary | null;
  comparative_metrics: { versions: Array<{ version: number; label: string; validation_status: string | null }>; rows: ComparativeRow[] } | null;
  iterations: IterationSummary[];
  report_status: string | null;
  has_pdf: boolean;
}

export interface ExecutionAttempt {
  id: string;
  attempt_number: number;
  is_baseline: boolean;
  source: string;
  execution_status: ValidationStatus;
  stdout: string | null;
  stderr: string | null;
  exit_code: number | null;
  error_type: string | null;
  error_message: string | null;
  repairable: boolean;
  validation_results: Record<string, CheckResult> | null;
  environment_details: Record<string, unknown> | null;
  repair_diagnosis: string | null;
  duration_seconds: number | null;
  peak_memory_mb: number | null;
  created_at: string;
}

export interface CarriedError {
  iteration: number;
  category: string;
  message: string;
  environment: boolean;
  resolved_in_iteration?: number;
}

export interface Iteration {
  id: string;
  iteration_number: number;
  input_version: number;
  status: string;
  validation_status: ValidationStatus | null;
  change_summary: string | null;
  improvement_rationale: string | null;
  no_change_reason: string | null;
  methodology_adherence: Array<{ instruction?: string; status?: string; evidence?: string }> | null;
  methodology_conflicts: Array<{ instruction?: string; problem?: string; alternative?: string }> | null;
  carried_in_errors: CarriedError[] | null;
  unresolved_errors: CarriedError[] | null;
  resolved_errors: CarriedError[] | null;
  diff_stats: DiffStats | null;
  metrics: Record<string, MetricValue> | null;
  llm_error: string | null;
  started_at: string;
  completed_at: string | null;
  attempts: ExecutionAttempt[];
}

export interface IterationsResponse {
  baseline: ExecutionAttempt | null;
  iterations: Iteration[];
}

export interface CodeVersion {
  version: number;
  key: string;
  label: string;
  source: string;
  validation_status: string | null;
}

export interface DiffStats {
  lines_added: number;
  lines_removed: number;
  hunks_added: number;
  hunks_removed: number;
  hunks_modified: number;
  similarity: number;
}

export interface DiffBlock {
  tag: "equal" | "replace" | "delete" | "insert";
  old_start: number;
  old_end: number;
  new_start: number;
  new_end: number;
}

export interface ChangeRecord {
  id: string;
  iteration_number: number;
  origin: "diff_measured" | "llm_described";
  change_type: string;
  file_reference: string | null;
  line_reference: string | null;
  old_code: string | null;
  new_code: string | null;
  explanation: string | null;
  rationale: string | null;
}

export interface HistoryResponse {
  changes: ChangeRecord[];
  diffs: Array<{ iteration: number | null; from: string; to: string; identical: boolean; stats: DiffStats; blocks: DiffBlock[]; unified: string }>;
}

export interface Recommendation {
  title: string;
  what: string;
  why: string;
  expected_benefit: string;
  approach: string;
  priority: "essential" | "optional";
}

export interface CodeReport {
  session_id: string;
  status: string;
  report_markdown: string | null;
  recommendations: Recommendation[] | null;
  error_message: string | null;
  has_pdf: boolean;
  updated_at: string | null;
}

export interface CodeStreamEvent {
  type: "connected" | "code_improvement";
  event?: string;
  status?: string;
  message?: string;
  iteration?: number | null;
  attempt?: number | null;
  data?: Record<string, unknown>;
  timestamp?: string;
  session_id?: string;
}
