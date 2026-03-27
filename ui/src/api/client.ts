import type {
  GeneratorInfo,
  GeneratorSchema,
  PreviewResult,
  JobStatus,
  JobCreate,
  JobLogs,
  FieldDistribution,
} from "../types";

const BASE = "/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status}: ${body}`);
  }
  return res.json();
}

// Generators
export const listGenerators = () => request<GeneratorInfo[]>("/generators");

export const getGeneratorSchema = (name: string) =>
  request<GeneratorSchema>(`/generators/${name}/schema`);

// Preview
export const generatePreview = (
  generator: string,
  distributions: Record<string, FieldDistribution>,
  n_rows = 20
) =>
  request<PreviewResult>("/preview", {
    method: "POST",
    body: JSON.stringify({ generator, distributions, n_rows }),
  });

// Jobs
export const listJobs = () => request<JobStatus[]>("/jobs");

export const getJob = (id: string) => request<JobStatus>(`/jobs/${id}`);

export const createJob = (cfg: JobCreate) =>
  request<JobStatus>("/jobs", {
    method: "POST",
    body: JSON.stringify(cfg),
  });

export const startJob = (id: string) =>
  request<JobStatus>(`/jobs/${id}/start`, { method: "POST" });

export const stopJob = (id: string) =>
  request<JobStatus>(`/jobs/${id}/stop`, { method: "POST" });

export const deleteJob = (id: string) =>
  request<{ status: string }>(`/jobs/${id}`, { method: "DELETE" });

export const getJobLogs = (id: string) =>
  request<JobLogs>(`/jobs/${id}/logs`);

export const updateJobBindings = (
  id: string,
  bindings: Record<string, import("../types").FieldBinding>
) =>
  request<JobStatus>(`/jobs/${id}/bindings`, {
    method: "PATCH",
    body: JSON.stringify({ bindings }),
  });

// Configs
export const listConfigs = () =>
  request<import("../types").ConfigSummary[]>("/configs");

export const getConfig = (name: string) =>
  request<import("../types").GeneratorConfig>(`/configs/${name}`);

export const createConfig = (config: import("../types").GeneratorConfig) =>
  request<{ name: string; created: boolean }>("/configs", {
    method: "POST",
    body: JSON.stringify({ config }),
  });

export const updateConfig = (name: string, config: import("../types").GeneratorConfig) =>
  request<{ name: string; updated: boolean }>(`/configs/${name}`, {
    method: "PUT",
    body: JSON.stringify({ config }),
  });

export const deleteConfig = (name: string) =>
  request<{ name: string; deleted: boolean }>(`/configs/${name}`, { method: "DELETE" });

// Config export / import
export const exportConfigs = async (names?: string[]): Promise<void> => {
  const qs = names && names.length > 0 ? `?names=${names.join(",")}` : "";
  const res = await fetch(`${BASE}/configs/export${qs}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  const blob = await res.blob();
  const disposition = res.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  const filename = match ? match[1] : "datagen-export.json";
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
};

export const importConfigs = (
  bundle: Record<string, unknown>,
  conflict_resolution: "skip" | "overwrite" | "rename"
) =>
  request<import("../types").ImportResult>("/configs/import", {
    method: "POST",
    body: JSON.stringify({ bundle, conflict_resolution }),
  });

// Table profiler
export const profileTable = (table: string, sample_size = 50_000) =>
  request<import("../types").ProfileResult>("/profile", {
    method: "POST",
    body: JSON.stringify({ table, sample_size }),
  });

// Schema introspection
export const getDistributionSchema = () =>
  request<import("../types").DistributionSchema>("/schema/distributions");

export const getPatternSchema = () =>
  request<import("../types").PatternSchema>("/schema/patterns");

export const getSinkSchema = () =>
  request<import("../types").SinkSchema>("/schema/sinks");
