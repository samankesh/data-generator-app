export interface FieldDistribution {
  type: string;
  params: Record<string, any>;
}

export interface FieldSchema {
  name: string;
  type: string;
  distribution: FieldDistribution;
}

export interface GeneratorInfo {
  name: string;
  description: string;
  field_count: number;
}

export interface GeneratorSchema {
  name: string;
  description: string;
  fields: FieldSchema[];
  distributions: Record<string, FieldDistribution>;
}

export interface PreviewResult {
  columns: string[];
  rows: any[][];
  row_count: number;
}

// ---- Sink configuration ----

export interface SinkConfig {
  type: string;           // delta | file | zeromq
  // delta
  table: string;
  // file
  volume_path: string;
  file_format: string;
  // zeromq
  endpoint: string;
  zmq_pattern: string;
  topic: string;
  message_format: string;
}

export const defaultSink = (): SinkConfig => ({
  type: "delta",
  table: "",
  volume_path: "",
  file_format: "json",
  endpoint: "",
  zmq_pattern: "push_bind",
  topic: "",
  message_format: "json",
});

export interface SinkParamMeta {
  type: string;
  required?: boolean;
  default?: any;
  placeholder?: string;
  description: string;
  options?: string[];
  option_labels?: Record<string, string>;
}

export interface SinkTypeMeta {
  label: string;
  icon: string;
  description: string;
  params: Record<string, SinkParamMeta>;
}

export type SinkSchema = Record<string, SinkTypeMeta>;

// ---- Correlation bindings ----

export type CorrelationType = "shared_pool" | "statistical" | "time_signal" | "causal";

export interface FieldBinding {
  source_job_id: string;
  source_field: string;
  correlation_type: CorrelationType;
  params: Record<string, any>;
}

export const CORRELATION_TYPE_META: Record<CorrelationType, { label: string; description: string }> = {
  shared_pool: {
    label: "Shared Pool",
    description: "Sample values from the source field's distinct value pool — ensures referential integrity (FK relationships).",
  },
  statistical: {
    label: "Statistical",
    description: "Generate values with an approximate Pearson correlation to the source field (Gaussian copula).",
  },
  time_signal: {
    label: "Time Signal",
    description: "Scale this job's batch size proportionally to the source job's configured throughput. Field values are still generated independently.",
  },
  causal: {
    label: "Causal",
    description: "Row-aligned parent→child dependency: this field receives values sampled from the source field's recent output.",
  },
};

export interface JobStatus {
  id: string;
  name: string;
  generator_name: string;
  distributions: Record<string, FieldDistribution>;
  sink: SinkConfig;
  mode: string;
  rows_per_batch: number;
  interval_seconds: number;
  status: string;
  total_rows_written: number;
  batches_completed: number;
  created_at: string;
  last_run_at: string | null;
  error_message: string | null;
  bindings: Record<string, FieldBinding>;
}

export interface JobCreate {
  name: string;
  generator: string;
  distributions: Record<string, FieldDistribution>;
  sink: SinkConfig;
  mode: string;
  rows_per_batch: number;
  interval_seconds: number;
  bindings: Record<string, FieldBinding>;
}

export interface JobLogs {
  job_id: string;
  logs: string[];
}

// ---- Config management ----

export interface ConfigSummary {
  file: string;
  name: string;
  description: string;
  field_count: number;
  transform_count: number;
  config: GeneratorConfig;
  error?: string;
}

export interface GeneratorConfig {
  name: string;
  description: string;
  fields: ConfigField[];
  transforms: ConfigTransform[];
  output_fields: string[];
}

export interface ConfigField {
  name: string;
  type: string;
  distribution: FieldDistribution;
  internal?: boolean;
  post?: PostOp[];
}

export interface PostOp {
  op: string;
  [key: string]: any;
}

export interface ConfigTransform {
  pattern: string;
  params: Record<string, any>;
}

// ---- Table profiler ----

export interface ColumnProfile {
  name: string;
  databricks_type: string;
  generator_type: string | null;
  distribution: FieldDistribution | null;
  stats: Record<string, any>;
  skipped: boolean;
  skip_reason?: string;
}

export interface ProfileResult {
  table: string;
  row_count: number;
  sampled_rows: number;
  columns: ColumnProfile[];
  config: GeneratorConfig;
  warnings: string[];
}

// ---- Config export / import ----

export interface ImportResult {
  imported:    string[];
  skipped:     string[];
  overwritten: string[];
  renamed:     Record<string, string>;   // original → new name
  errors:      Array<{ name: string; reason: string }>;
}

// ---- Schema introspection ----

export interface ParamMeta {
  type: string;
  default?: any;
  description: string;
  min?: number;
  max?: number;
  options?: string[];
  required?: boolean;
}

export interface DistributionMeta {
  description: string;
  params: Record<string, ParamMeta>;
}

export interface PatternMeta {
  description: string;
  params: Record<string, ParamMeta>;
}

export type DistributionSchema = Record<string, DistributionMeta>;
export type PatternSchema = Record<string, PatternMeta>;
