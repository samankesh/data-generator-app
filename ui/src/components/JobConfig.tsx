import React, { useState, useMemo } from "react";
import type { FieldBinding, GeneratorSchema, FieldDistribution, JobCreate, JobStatus, SinkConfig } from "../types";
import { defaultSink } from "../types";
import { createJob, startJob, generatePreview } from "../api/client";
import DistributionEditor from "./DistributionEditor";
import DataPreview from "./DataPreview";
import SinkEditor from "./SinkEditor";
import BindingEditor from "./BindingEditor";
import type { PreviewResult } from "../types";

interface Props {
  schema: GeneratorSchema;
  allJobs: JobStatus[];
  onCreated: () => void;
  onBack: () => void;
}

const JobConfig: React.FC<Props> = ({ schema, allJobs, onCreated, onBack }) => {
  const [step, setStep] = useState(1);

  // Step 1 state
  const [jobName, setJobName] = useState(`${schema.name}_job`);
  const [sink, setSink] = useState<SinkConfig>({ ...defaultSink(), table: `main.demos.${schema.name}` });
  const [mode, setMode] = useState<"batch" | "continuous">("batch");
  const [rowsPerBatch, setRowsPerBatch] = useState(1000);
  const [intervalSeconds, setIntervalSeconds] = useState(60);

  // Step 2 state: distributions (keyed by field name)
  const [distributions, setDistributions] = useState<Record<string, FieldDistribution>>(
    () => ({ ...schema.distributions })
  );

  // Step 3 state: correlation bindings
  const [bindings, setBindings] = useState<Record<string, FieldBinding>>({});

  // Step 4 state
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const defaults = useMemo(() => schema.distributions, [schema]);

  const handleDistChange = (fieldName: string, dist: FieldDistribution) => {
    setDistributions((prev) => ({ ...prev, [fieldName]: dist }));
  };

  const handleReset = (fieldName: string) => {
    setDistributions((prev) => ({ ...prev, [fieldName]: defaults[fieldName] }));
  };

  const handlePreview = async () => {
    setPreviewLoading(true);
    setError(null);
    try {
      const result = await generatePreview(schema.name, distributions, 20);
      setPreview(result);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const cfg: JobCreate = {
        name: jobName,
        generator: schema.name,
        distributions,
        sink,
        mode,
        rows_per_batch: rowsPerBatch,
        interval_seconds: mode === "continuous" ? Math.max(intervalSeconds, 2) : intervalSeconds,
        bindings,
      };
      const job = await createJob(cfg);
      await startJob(job.id);
      onCreated();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <button style={styles.backBtn} onClick={onBack}>
        &larr; Back to generators
      </button>

      <h2 style={styles.title}>
        Configure Job: <span style={{ color: "#60a5fa" }}>{schema.name.replace(/_/g, " ")}</span>
      </h2>
      <p style={styles.description}>{schema.description}</p>

      {/* Stepper */}
      <div style={styles.stepper}>
        {["Output & Mode", "Distribution Tuning", "Correlation Bindings", "Preview & Launch"].map((label, i) => (
          <div
            key={i}
            style={{
              ...styles.stepItem,
              color: step === i + 1 ? "#f8fafc" : "#64748b",
              borderBottom: step === i + 1 ? "2px solid #3b82f6" : "2px solid transparent",
            }}
            onClick={() => setStep(i + 1)}
          >
            <span style={styles.stepNum}>{i + 1}</span> {label}
          </div>
        ))}
      </div>

      {error && <div style={styles.error}>{error}</div>}

      {/* Step 1 */}
      {step === 1 && (
        <div style={styles.stepContent}>
          <div style={styles.formGroup}>
            <label style={styles.label}>Job Name</label>
            <input
              style={styles.input}
              value={jobName}
              onChange={(e) => setJobName(e.target.value)}
              placeholder="my_generation_job"
            />
          </div>
          <div style={styles.formGroup}>
            <label style={styles.label}>Output Sink</label>
            <SinkEditor sink={sink} onChange={setSink} />
          </div>
          <div style={styles.formGroup}>
            <label style={styles.label}>Write Mode</label>
            <div style={styles.toggleGroup}>
              <button
                style={mode === "batch" ? styles.toggleActive : styles.toggleBtn}
                onClick={() => setMode("batch")}
              >
                Batch
              </button>
              <button
                style={mode === "continuous" ? styles.toggleActive : styles.toggleBtn}
                onClick={() => setMode("continuous")}
              >
                Continuous
              </button>
            </div>
          </div>
          <div style={styles.formGroup}>
            <label style={styles.label}>Rows per Batch</label>
            <input
              type="number"
              style={styles.input}
              value={rowsPerBatch}
              min={1}
              onChange={(e) => setRowsPerBatch(parseInt(e.target.value) || 1)}
            />
          </div>
          <div style={styles.formGroup}>
            <label style={styles.label}>
              {mode === "continuous" ? "Interval Between Batches (seconds)" : "Interval Between Batches (seconds)"}
            </label>
            <input
              type="number"
              style={styles.input}
              value={intervalSeconds}
              min={mode === "continuous" ? 2 : 1}
              onChange={(e) => setIntervalSeconds(parseInt(e.target.value) || 5)}
            />
            {mode === "continuous" && (
              <span style={styles.hint}>
                Target throughput: ~{Math.round(rowsPerBatch / intervalSeconds).toLocaleString()} rows/sec
              </span>
            )}
          </div>
          <button style={styles.primaryBtn} onClick={() => setStep(2)}>
            Next: Tune Distributions
          </button>
        </div>
      )}

      {/* Step 2 */}
      {step === 2 && (
        <div style={styles.stepContent}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
            <span style={{ color: "#94a3b8", fontSize: 13 }}>
              Adjust distribution parameters per field. Changes affect generated data shape.
            </span>
            <button
              style={styles.secondaryBtn}
              onClick={() => setDistributions({ ...defaults })}
            >
              Reset All to Defaults
            </button>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {schema.fields.map((field) => (
              <DistributionEditor
                key={field.name}
                field={field}
                distribution={distributions[field.name] || field.distribution}
                onChange={(dist) => handleDistChange(field.name, dist)}
                onReset={() => handleReset(field.name)}
              />
            ))}
          </div>
          <div style={{ display: "flex", gap: 12, marginTop: 20 }}>
            <button style={styles.secondaryBtn} onClick={() => setStep(1)}>
              Back
            </button>
            <button style={styles.primaryBtn} onClick={() => setStep(3)}>
              Next: Correlation Bindings
            </button>
          </div>
        </div>
      )}

      {/* Step 3: Correlation Bindings */}
      {step === 3 && (
        <div style={styles.stepContent}>
          <BindingEditor
            fields={schema.fields}
            allJobs={allJobs}
            bindings={bindings}
            onChange={setBindings}
          />
          {Object.keys(bindings).length > 0 && (
            <div style={styles.bindingSummary}>
              {Object.keys(bindings).length} field{Object.keys(bindings).length !== 1 ? "s" : ""} linked
            </div>
          )}
          <div style={{ display: "flex", gap: 12, marginTop: 20 }}>
            <button style={styles.secondaryBtn} onClick={() => setStep(2)}>
              Back
            </button>
            <button style={styles.primaryBtn} onClick={() => setStep(4)}>
              Next: Preview & Launch
            </button>
          </div>
        </div>
      )}

      {/* Step 4 */}
      {step === 4 && (
        <div style={styles.stepContent}>
          <div style={styles.summaryGrid}>
            <SummaryItem label="Job Name" value={jobName} />
            <SummaryItem label="Generator" value={schema.name} />
            <SummaryItem label="Sink Type" value={sink.type.toUpperCase()} />
            <SummaryItem label="Destination" value={
              sink.type === "delta"  ? sink.table :
              sink.type === "file"   ? sink.volume_path :
              sink.type === "zeromq" ? `${sink.endpoint} [${sink.zmq_pattern}]` : "—"
            } />
            <SummaryItem label="Mode" value={mode} />
            <SummaryItem label="Rows/Batch" value={rowsPerBatch.toLocaleString()} />
            <SummaryItem label="Interval" value={`${intervalSeconds}s`} />
            <SummaryItem
              label="Correlated Fields"
              value={Object.keys(bindings).length > 0
                ? Object.keys(bindings).join(", ")
                : "none"}
            />
          </div>

          <div style={{ display: "flex", gap: 12, margin: "20px 0" }}>
            <button style={styles.secondaryBtn} onClick={handlePreview} disabled={previewLoading}>
              {previewLoading ? "Generating..." : "Generate Preview (20 rows)"}
            </button>
          </div>

          <DataPreview preview={preview} loading={previewLoading} />

          <div style={{ display: "flex", gap: 12, marginTop: 24 }}>
            <button style={styles.secondaryBtn} onClick={() => setStep(3)}>
              Back
            </button>
            <button style={styles.primaryBtn} onClick={handleSubmit} disabled={submitting}>
              {submitting ? "Creating..." : "Create & Start Job"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

const SummaryItem: React.FC<{ label: string; value: string | number }> = ({ label, value }) => (
  <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
    <span style={{ fontSize: 11, color: "#64748b", textTransform: "uppercase", fontWeight: 600 }}>
      {label}
    </span>
    <span style={{ fontSize: 14, color: "#f8fafc", fontWeight: 500 }}>{value}</span>
  </div>
);

const styles: Record<string, React.CSSProperties> = {
  backBtn: {
    background: "transparent",
    border: "none",
    color: "#94a3b8",
    cursor: "pointer",
    fontSize: 13,
    padding: 0,
    marginBottom: 16,
  },
  title: { fontSize: 22, fontWeight: 700, margin: 0, color: "#f8fafc" },
  description: { color: "#94a3b8", margin: "6px 0 20px", fontSize: 14 },
  stepper: {
    display: "flex",
    gap: 0,
    borderBottom: "1px solid #334155",
    marginBottom: 24,
  },
  stepItem: {
    padding: "12px 20px",
    fontSize: 13,
    fontWeight: 500,
    cursor: "pointer",
    display: "flex",
    alignItems: "center",
    gap: 8,
  },
  stepNum: {
    width: 22,
    height: 22,
    borderRadius: "50%",
    background: "#334155",
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    fontSize: 12,
    fontWeight: 700,
  },
  stepContent: {},
  formGroup: { marginBottom: 20 },
  label: { display: "block", fontSize: 13, fontWeight: 600, color: "#94a3b8", marginBottom: 6 },
  input: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "10px 14px",
    fontSize: 14,
    width: "100%",
    maxWidth: 420,
    boxSizing: "border-box",
  },
  hint: { display: "block", fontSize: 12, color: "#64748b", marginTop: 4 },
  toggleGroup: { display: "flex", gap: 0 },
  toggleBtn: {
    background: "#0f172a",
    border: "1px solid #334155",
    color: "#94a3b8",
    padding: "8px 20px",
    cursor: "pointer",
    fontSize: 13,
    fontWeight: 500,
  },
  toggleActive: {
    background: "#3b82f6",
    border: "1px solid #3b82f6",
    color: "#fff",
    padding: "8px 20px",
    cursor: "pointer",
    fontSize: 13,
    fontWeight: 600,
  },
  primaryBtn: {
    background: "#3b82f6",
    color: "#fff",
    border: "none",
    borderRadius: 6,
    padding: "10px 24px",
    fontSize: 14,
    fontWeight: 600,
    cursor: "pointer",
  },
  secondaryBtn: {
    background: "transparent",
    color: "#94a3b8",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "10px 24px",
    fontSize: 14,
    fontWeight: 500,
    cursor: "pointer",
  },
  bindingSummary: {
    marginTop: 12,
    fontSize: 12,
    color: "#60a5fa",
    fontWeight: 500,
  },
  error: {
    background: "#7f1d1d",
    border: "1px solid #991b1b",
    color: "#fecaca",
    borderRadius: 6,
    padding: "10px 16px",
    fontSize: 13,
    marginBottom: 16,
  },
  summaryGrid: {
    display: "grid",
    gridTemplateColumns: "repeat(3, 1fr)",
    gap: 16,
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: 20,
  },
};

export default JobConfig;
