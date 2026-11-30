// ── User-directed analysis: requested methods and their verified outcomes ────

export type DirectiveAgent = "eda" | "statistician" | "visualizer";
export type DirectiveValidation = "accepted" | "adjusted" | "rejected" | "best_effort";
export type DirectiveOutcome =
  | "pending"
  | "fulfilled"
  | "partially_fulfilled"
  | "unverified"
  | "not_performed"
  | "failed"
  | "rejected";
export type DirectiveScope = "augment" | "only";

export interface Directive {
  id: string;
  agent: DirectiveAgent;
  method: string | null;
  method_label: string;
  columns: string[];
  group_by: string | null;
  target: string | null;
  datetime_column: string | null;
  parameters: Record<string, string | number | boolean>;
  source_text: string;
  source_field: "query" | "eda_methods" | "stat_tests" | "charts";
  validation: DirectiveValidation;
  notes: string[];
  reason: string | null;
  outcome: DirectiveOutcome;
  outcome_reason: string | null;
  finding_ids: string[];
  checks: Record<string, unknown>;
  repair_attempted: boolean;
}

export interface DirectiveInputs {
  query?: string;
  eda_methods?: string;
  stat_tests?: string;
  charts?: string;
}

export interface DirectivesDoc {
  input: DirectiveInputs;
  scope: DirectiveScope;
  interpreter: "llm" | "rules" | null;
  interpreted_at: string | null;
  warnings: string[];
  directives: Directive[];
  summary: Record<string, number> | null;
  editable: boolean;
}

export interface MethodRequests {
  eda_methods: string;
  stat_tests: string;
  charts: string;
  scope: DirectiveScope;
}

export const EMPTY_REQUESTS: MethodRequests = { eda_methods: "", stat_tests: "", charts: "", scope: "augment" };
