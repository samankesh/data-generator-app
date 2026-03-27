import React, { useState } from "react";
import type { FieldBinding, JobStatus, JobLogs } from "../types";
import {
  startJob as apiStartJob,
  stopJob as apiStopJob,
  deleteJob as apiDeleteJob,
  getJobLogs,
  getGeneratorSchema,
  updateJobBindings,
} from "../api/client";
import type { FieldSchema } from "../types";
import BindingEditor from "./BindingEditor";

interface Props {
  jobs: JobStatus[];
  onRefresh: () => void;
}

const STATUS_COLORS: Record<string, { bg: string; text: string }> = {
  running: { bg: "#064e3b", text: "#34d399" },
  stopped: { bg: "#1e293b", text: "#94a3b8" },
  created: { bg: "#1e293b", text: "#60a5fa" },
  error: { bg: "#7f1d1d", text: "#fca5a5" },
};

const JobList: React.FC<Props> = ({ jobs, onRefresh }) => {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [logs, setLogs] = useState<string[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);
  const [actionLoading, setActionLoading] = useState<string | null>(null);

  // Bindings edit panel state
  const [bindingJobId, setBindingJobId] = useState<string | null>(null);
  const [bindingFields, setBindingFields] = useState<FieldSchema[]>([]);
  const [bindingsDraft, setBindingsDraft] = useState<Record<string, FieldBinding>>({});
  const [bindingsSaving, setBindingsSaving] = useState(false);
  const [bindingsError, setBindingsError] = useState<string | null>(null);

  const toggleExpand = async (id: string) => {
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
    setLogsLoading(true);
    try {
      const result = await getJobLogs(id);
      setLogs(result.logs);
    } catch {
      setLogs(["Failed to load logs."]);
    } finally {
      setLogsLoading(false);
    }
  };

  const openBindings = async (job: JobStatus) => {
    setBindingsError(null);
    if (bindingJobId === job.id) {
      setBindingJobId(null);
      return;
    }
    try {
      const schema = await getGeneratorSchema(job.generator_name);
      setBindingFields(schema.fields);
      setBindingsDraft({ ...job.bindings });
      setBindingJobId(job.id);
    } catch (e: any) {
      setBindingsError(e.message);
    }
  };

  const saveBindings = async (jobId: string) => {
    setBindingsSaving(true);
    setBindingsError(null);
    try {
      await updateJobBindings(jobId, bindingsDraft);
      onRefresh();
      setBindingJobId(null);
    } catch (e: any) {
      setBindingsError(e.message);
    } finally {
      setBindingsSaving(false);
    }
  };

  const handleAction = async (
    action: "start" | "stop" | "delete",
    id: string
  ) => {
    setActionLoading(id);
    try {
      if (action === "start") await apiStartJob(id);
      else if (action === "stop") await apiStopJob(id);
      else if (action === "delete") await apiDeleteJob(id);
      onRefresh();
    } catch (e: any) {
      console.error(e);
    } finally {
      setActionLoading(null);
    }
  };

  if (jobs.length === 0) {
    return (
      <div>
        <h2 style={styles.title}>Jobs</h2>
        <div style={styles.empty}>
          No jobs yet. Go to <strong>Generators</strong> to create one.
        </div>
      </div>
    );
  }

  return (
    <div>
      <h2 style={styles.title}>Jobs</h2>
      <p style={styles.subtitle}>
        Auto-refreshes every 5 seconds. Click a row to view logs.
      </p>

      <div style={styles.tableContainer}>
        <table style={styles.table}>
          <thead>
            <tr>
              <th style={styles.th}>Name</th>
              <th style={styles.th}>Generator</th>
              <th style={styles.th}>Status</th>
              <th style={styles.th}>Sink</th>
              <th style={styles.th}>Mode</th>
              <th style={styles.th}>Rows Written</th>
              <th style={styles.th}>Batches</th>
              <th style={styles.th}>Last Run</th>
              <th style={styles.th}>Bindings</th>
              <th style={styles.th}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((job) => {
              const sc = STATUS_COLORS[job.status] || STATUS_COLORS.stopped;
              const isExpanded = expandedId === job.id;
              return (
                <React.Fragment key={job.id}>
                  <tr
                    style={{
                      ...styles.row,
                      cursor: "pointer",
                      background: isExpanded ? "#1a2744" : undefined,
                    }}
                    onClick={() => toggleExpand(job.id)}
                  >
                    <td style={styles.td}>
                      <span style={{ fontWeight: 600, color: "#f8fafc" }}>{job.name}</span>
                    </td>
                    <td style={styles.td}>{job.generator_name}</td>
                    <td style={styles.td}>
                      <span
                        style={{
                          background: sc.bg,
                          color: sc.text,
                          padding: "3px 10px",
                          borderRadius: 12,
                          fontSize: 12,
                          fontWeight: 600,
                        }}
                      >
                        {job.status}
                      </span>
                    </td>
                    <td style={styles.td}>
                      <span style={sinkBadgeStyle(job.sink?.type)}>
                        {job.sink?.type ?? "delta"}
                      </span>
                      <code style={{ fontSize: 11, color: "#94a3b8", display: "block", marginTop: 2 }}>
                        {job.sink?.type === "delta"  ? job.sink.table :
                         job.sink?.type === "file"   ? job.sink.volume_path :
                         job.sink?.type === "zeromq" ? job.sink.endpoint : "—"}
                      </code>
                    </td>
                    <td style={styles.td}>{job.mode}</td>
                    <td style={styles.td}>
                      <span style={{ fontWeight: 600, color: "#f8fafc" }}>
                        {job.total_rows_written.toLocaleString()}
                      </span>
                    </td>
                    <td style={styles.td}>{job.batches_completed}</td>
                    <td style={styles.td}>
                      {job.last_run_at
                        ? new Date(job.last_run_at).toLocaleTimeString()
                        : "--"}
                    </td>
                    <td style={styles.td} onClick={(e) => e.stopPropagation()}>
                      {Object.keys(job.bindings || {}).length > 0 ? (
                        <span style={styles.bindingsBadge}>
                          {Object.keys(job.bindings).length} field{Object.keys(job.bindings).length !== 1 ? "s" : ""}
                        </span>
                      ) : (
                        <span style={{ color: "#475569", fontSize: 12 }}>none</span>
                      )}
                    </td>
                    <td style={styles.td} onClick={(e) => e.stopPropagation()}>
                      <div style={{ display: "flex", gap: 6 }}>
                        {job.status !== "running" && (
                          <button
                            style={styles.actionBtn}
                            onClick={() => handleAction("start", job.id)}
                            disabled={actionLoading === job.id}
                          >
                            Start
                          </button>
                        )}
                        {job.status === "running" && (
                          <button
                            style={{ ...styles.actionBtn, borderColor: "#f59e0b", color: "#f59e0b" }}
                            onClick={() => handleAction("stop", job.id)}
                            disabled={actionLoading === job.id}
                          >
                            Stop
                          </button>
                        )}
                        <button
                          style={{ ...styles.actionBtn, borderColor: "#a78bfa", color: "#a78bfa" }}
                          onClick={() => openBindings(job)}
                        >
                          Bindings
                        </button>
                        <button
                          style={{ ...styles.actionBtn, borderColor: "#ef4444", color: "#ef4444" }}
                          onClick={() => handleAction("delete", job.id)}
                          disabled={actionLoading === job.id}
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                  {bindingJobId === job.id && (
                    <tr>
                      <td colSpan={10} style={{ padding: 0, background: "#0c1322" }}>
                        <div style={styles.bindingsPanel}>
                          <div style={styles.bindingsPanelHeader}>
                            Edit Correlation Bindings
                            <span style={{ color: "#64748b", fontWeight: 400, fontSize: 11, marginLeft: 8 }}>
                              Changes take effect on the next batch
                            </span>
                          </div>
                          {bindingsError && (
                            <div style={{ color: "#fca5a5", fontSize: 12, padding: "4px 0" }}>
                              Error: {bindingsError}
                            </div>
                          )}
                          <BindingEditor
                            fields={bindingFields}
                            allJobs={jobs.filter((j) => j.id !== job.id)}
                            bindings={bindingsDraft}
                            onChange={setBindingsDraft}
                          />
                          <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
                            <button
                              style={styles.saveBtnPrimary}
                              onClick={() => saveBindings(job.id)}
                              disabled={bindingsSaving}
                            >
                              {bindingsSaving ? "Saving…" : "Save Bindings"}
                            </button>
                            <button
                              style={styles.saveBtnSecondary}
                              onClick={() => setBindingJobId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                  {isExpanded && (
                    <tr>
                      <td colSpan={10} style={styles.logsTd}>
                        <div style={styles.logsHeader}>
                          Logs — {job.name}
                          {job.error_message && (
                            <span style={styles.errorMsg}>Error: {job.error_message}</span>
                          )}
                        </div>
                        <div style={styles.logsContainer}>
                          {logsLoading ? (
                            <div style={{ color: "#64748b" }}>Loading...</div>
                          ) : logs.length === 0 ? (
                            <div style={{ color: "#64748b" }}>No logs yet.</div>
                          ) : (
                            logs.map((line, i) => (
                              <div key={i} style={styles.logLine}>
                                {line}
                              </div>
                            ))
                          )}
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};

const SINK_BADGE_COLORS: Record<string, { bg: string; text: string }> = {
  delta:  { bg: "#1d4ed8", text: "#bfdbfe" },
  file:   { bg: "#065f46", text: "#a7f3d0" },
  zeromq: { bg: "#92400e", text: "#fde68a" },
};

const sinkBadgeStyle = (type?: string): React.CSSProperties => {
  const col = SINK_BADGE_COLORS[type ?? "delta"] ?? SINK_BADGE_COLORS.delta;
  return {
    background: col.bg, color: col.text,
    fontSize: 10, fontWeight: 700, padding: "1px 7px",
    borderRadius: 4, letterSpacing: 0.5, textTransform: "uppercase" as const,
  };
};

const styles: Record<string, React.CSSProperties> = {
  title: { fontSize: 22, fontWeight: 700, margin: 0, color: "#f8fafc" },
  subtitle: { color: "#94a3b8", margin: "6px 0 20px", fontSize: 14 },
  empty: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: 40,
    textAlign: "center",
    color: "#94a3b8",
    fontSize: 14,
  },
  tableContainer: {
    overflow: "auto",
    border: "1px solid #334155",
    borderRadius: 8,
  },
  table: {
    width: "100%",
    borderCollapse: "collapse",
    fontSize: 13,
  },
  th: {
    background: "#1e293b",
    color: "#94a3b8",
    fontWeight: 600,
    textAlign: "left",
    padding: "10px 14px",
    borderBottom: "1px solid #334155",
    whiteSpace: "nowrap",
    fontSize: 12,
    textTransform: "uppercase",
    letterSpacing: 0.5,
  },
  row: {
    borderBottom: "1px solid #1e293b",
  },
  td: {
    padding: "10px 14px",
    color: "#cbd5e1",
    whiteSpace: "nowrap",
  },
  actionBtn: {
    background: "transparent",
    border: "1px solid #334155",
    color: "#94a3b8",
    borderRadius: 4,
    padding: "4px 10px",
    cursor: "pointer",
    fontSize: 12,
    fontWeight: 500,
  },
  logsTd: {
    padding: 0,
    background: "#0c1322",
  },
  bindingsBadge: {
    background: "#312e81",
    color: "#a78bfa",
    fontSize: 11,
    fontWeight: 600,
    padding: "2px 8px",
    borderRadius: 4,
  },
  bindingsPanel: {
    padding: "16px 20px",
    borderBottom: "1px solid #1e293b",
  },
  bindingsPanelHeader: {
    fontSize: 13,
    fontWeight: 600,
    color: "#a78bfa",
    marginBottom: 14,
  },
  saveBtnPrimary: {
    background: "#3b82f6",
    color: "#fff",
    border: "none",
    borderRadius: 6,
    padding: "8px 20px",
    fontSize: 13,
    fontWeight: 600,
    cursor: "pointer",
  },
  saveBtnSecondary: {
    background: "transparent",
    color: "#94a3b8",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "8px 20px",
    fontSize: 13,
    cursor: "pointer",
  },
  logsHeader: {
    padding: "8px 14px",
    fontSize: 12,
    fontWeight: 600,
    color: "#64748b",
    borderBottom: "1px solid #1e293b",
    display: "flex",
    alignItems: "center",
    gap: 12,
  },
  errorMsg: {
    color: "#fca5a5",
    fontWeight: 500,
    fontSize: 12,
  },
  logsContainer: {
    padding: "8px 14px",
    maxHeight: 200,
    overflow: "auto",
    fontFamily: '"SF Mono", "Fira Code", "Consolas", monospace',
    fontSize: 12,
    lineHeight: 1.6,
  },
  logLine: {
    color: "#94a3b8",
    whiteSpace: "pre-wrap",
    wordBreak: "break-all",
  },
};

export default JobList;
