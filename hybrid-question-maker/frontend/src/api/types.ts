/** Shapes of the documented /api/v1 contract (see docs/API.md and shared/contracts). */
export interface ApiErrorBody {
  code: string;
  message: string;
  request_id: string | null;
}
export type ApiEnvelope<T> = { ok: true; data: T } | { ok: false; error: ApiErrorBody; data?: unknown };

export interface HealthData {
  status: string;
  service: string;
  api_version: string;
  version: string;
  time: string;
}

export type JobStatus = "queued" | "running" | "retrying" | "succeeded" | "failed" | "cancelled";
export type PipelineName = "auto" | "normal_pdf" | "scanned_pdf" | "image" | "ai";

export interface JobError {
  code: string;
  message: string;
  retryable: boolean;
  details?: Record<string, unknown>;
}
export interface JobStep {
  name: string;
  engine?: string;
  operation?: string;
  page?: number;
  status: "pending" | "running" | "succeeded" | "failed" | "skipped";
  attempts?: number;
  done?: number;
  total?: number;
  duration_ms?: number;
  warnings?: string[];
  error?: JobError;
}
export interface OutputRef {
  id: string;
  kind: "image" | "json" | "file";
  media_type?: string;
  size_bytes?: number;
  page?: number;
  url: string;
}
export interface Job {
  job_id: string;
  status: JobStatus;
  engine: string;
  operation: string;
  attempts: number;
  created_at: string;
  updated_at: string;
  error?: JobError;
  pipeline?: PipelineName;
  progress?: { percent: number; stage: string; steps?: JobStep[] };
  files?: { name: string; kind: "pdf" | "image"; size_bytes: number }[];
  output_refs?: OutputRef[];
  result?: Record<string, unknown>;
  result_available: boolean;
  warnings?: string[];
  cancel_requested?: boolean;
  retry_of?: string;
  options?: Record<string, unknown>;
}

export interface EngineInfo {
  name: string;
  version: string;
  language: string;
  protocol_version: string;
  operations: string[];
  planned_operations: string[];
  max_concurrency: number;
  timeout_ms: number;
  status: "ok" | "down" | "unknown";
  latency_ms?: number;
  error_code?: string;
  checked_at?: string;
}
export interface EnginesData {
  engines: EngineInfo[];
  pipelines: { name: PipelineName; description: string }[];
}

export interface OcrWord {
  text: string;
  confidence: number;
  uncertain: boolean;
}
export interface OcrLine {
  id: string;
  text: string;
  confidence: number;
  uncertain: boolean;
  bbox: [number, number, number, number];
  words?: OcrWord[];
}
export interface MathExpression {
  id: string;
  text: string;
  latex: null;
  status: "approximate" | "uncertain" | "unsupported";
  reason: string;
  confidence: number;
  needs_review: true;
  source: { image: string; bbox: number[]; crop_ref_id?: string };
}
export interface ContentPage {
  file_index: number;
  file_name: string;
  page_number: number;
  text: string;
  text_source: "pdf_text" | "ocr" | "none" | "input";
  classification?: string;
  confidence?: number;
  needs_review: boolean;
  review_reasons?: string[];
  uncertain_words?: number;
  language?: string;
  image_ref?: string;
  lines?: OcrLine[];
  math?: MathExpression[];
  figures?: unknown[];
  figure_crops?: string[];
  error?: { step: string; code: string; message: string };
}
export interface AiResult {
  understanding?: Record<string, unknown>;
  operation?: string;
  result?: Record<string, unknown>;
  error?: { step: string; code: string; message: string };
  validated: boolean;
}
export interface StructuredContent {
  schema_version: 1;
  job_id: string;
  pipeline: PipelineName;
  files: { index: number; name: string; kind: string; page_count: number }[];
  pages: ContentPage[];
  warnings: string[];
  stats: Record<string, number>;
  ai?: AiResult;
}

export interface JobOptions {
  pipeline?: PipelineName;
  pages?: number[];
  languages?: string;
  dpi?: number;
  math?: boolean;
  auto_orient?: boolean;
  min_confidence?: number;
  ai?: { operation: string; params?: Record<string, unknown> };
  text?: string;
  content_job_id?: string;
  /** Automatic workflow: extract -> AI -> MCQ validation -> question bank. Every field is optional. */
  mcq?: { instructions?: string; subject?: string; set_name?: string };
}

/** ---- question bank (Phase 3) ---- */
export type ValidationStatus = "valid" | "needs_review" | "invalid";
export type OptionKey = "A" | "B" | "C" | "D";
/** Where a question came from; never replaced by a generic value. */
export type Origin = "extracted" | "converted" | "generated" | "manual";
export type ProcessingStatus = "ready" | "needs_review" | "invalid" | "waiting_for_image";
/** The single answer state the teacher sees (derived by the MCQ engine). */
export type AnswerStatus = "independently_verified" | "source_matched" | "source_not_matched" | "answer_mismatch" | "verification_uncertain" | "no_source_answer" | "teacher_confirmed" | "answer_set";
export type AnswerSource = "source_inline" | "source_key" | "ai" | "teacher" | "none" | "unknown" | "";
export interface ValidationIssue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
}
export interface TeacherImage {
  id: number;
  url: string;
  name?: string;
  attached_at: string;
}
export interface Question {
  id: string;
  set_id: string;
  job_id: string;
  question_text: string;
  options: Record<OptionKey, string>;
  extra_options?: string[];
  correct_option: OptionKey | null;
  explanation: string;
  subject: string | null;
  topic: string | null;
  difficulty: string;
  language: string;
  requires_image: boolean;
  image_requirement_note: string | null;
  teacher_image: TeacherImage | null;
  source_figure_refs: { ref_id: string; file_name?: string; page_number?: number }[];
  source: { file_name: string | null; page_number: number | null };
  confidence: number | null;
  flags: string[];
  /** INDEPENDENT verification only (SymPy / independent solve). An answer that merely came from the source is not "verified". */
  answer_verified: boolean;
  source_answer?: string | null;
  source_answer_found?: boolean;
  answer_source?: AnswerSource;
  answer_match_status?: "matched" | "not_matched" | "mismatch" | "none" | "";
  answer_status?: AnswerStatus | "";
  verification_method?: string;
  verification_confidence?: number | null;
  verification_issues?: string[];
  ai_provider?: string | null;
  ai_model?: string | null;
  ai_level?: "llm" | "basic" | null;
  original_text?: string | null;
  metadata_source?: string;
  also_found_in?: { file_name: string | null; page_number: number | null; job_id: string }[];
  /** Derived by the server from the stored facts; a missing image / missing answer is never "ready". */
  processing_status?: ProcessingStatus;
  importable?: boolean;
  import_blocker?: string;
  validation_status: ValidationStatus;
  validation_issues: ValidationIssue[];
  origin: Origin;
  teacher_reviewed: boolean;
  saved: boolean;
  teacher_edited: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}
export interface QuestionSet {
  id: string;
  job_id: string;
  name: string;
  source_files: string[];
  counts: { total: number; valid: number; needs_review: number; invalid: number; requires_image: number; duplicates_skipped: number; ready?: number; failed?: number };
  status: "complete" | "partial" | "failed";
  chunks?: { index: number; status: string; page_numbers: number[]; files?: string[]; reason?: string }[];
  history: { at: string; type: string; message: string }[];
  created_at: string;
  updated_at: string;
}
export interface SessionInfo {
  session_token: string;
  expires_at: string;
  teacher: { id: string; name: string };
}
export interface QuestionPatch {
  question_text?: string;
  options?: Record<OptionKey, string>;
  correct_option?: OptionKey | "";
  explanation?: string;
  subject?: string;
  topic?: string;
  difficulty?: string;
  requires_image?: boolean;
  saved?: boolean;
  teacher_reviewed?: boolean;
  version?: number;
}

/** What the question stage reports in job.result.mcq (all optional: older jobs have fewer fields). */
export interface McqSummary {
  set_id?: string;
  set_name?: string;
  status?: "complete" | "partial" | "failed";
  counts?: Record<string, number>;
  providers_used?: string[];
  chunks_total?: number;
  chunks_done?: number;
  pending_pages?: string;
  notices?: { code: string; count?: number; done?: number; total?: number }[];
  api_calls?: number;
  usage?: { input_tokens?: number | null; output_tokens?: number | null; thinking_tokens?: number | null; total_tokens?: number | null; available?: boolean };
  estimated_input_tokens?: number;
  ai?: { provider?: string; model?: string; kind?: string; elapsed_ms?: number; fallback_used?: boolean; original_provider?: string; fallback_reason?: { provider?: string; code?: string; message?: string } | null; diagnostics?: Record<string, unknown> };
  failed_chunks?: { index?: number; page_numbers?: number[]; error?: { code?: string; message?: string; provider_code?: string }; diagnostics?: Record<string, unknown> }[];
  resumed?: boolean;
  saved_this_run?: number;
}
