import React, { useState, useEffect, useCallback } from "react";
import type { GeneratorInfo, JobStatus, GeneratorSchema } from "./types";
import { listGenerators, listJobs, getGeneratorSchema } from "./api/client";
import GeneratorSelector from "./components/GeneratorSelector";
import JobConfig from "./components/JobConfig";
import JobList from "./components/JobList";
import ConfigManager from "./components/ConfigManager";
import ConfigEditorPage from "./components/ConfigEditorPage";
import ProfilerPage from "./components/ProfilerPage";

type View = "generators" | "job-config" | "jobs" | "configs" | "config-editor" | "profiler";

const App: React.FC = () => {
  const [view, setView] = useState<View>("generators");
  const [generators, setGenerators] = useState<GeneratorInfo[]>([]);
  const [jobs, setJobs] = useState<JobStatus[]>([]);
  const [selectedSchema, setSelectedSchema] = useState<GeneratorSchema | null>(null);
  const [totalRows, setTotalRows] = useState(0);
  // Config editor state
  const [editingConfig, setEditingConfig] = useState<{ name: string; isNew: boolean }>({ name: "", isNew: true });

  const fetchGenerators = useCallback(async () => {
    try { setGenerators(await listGenerators()); } catch (e) { console.error(e); }
  }, []);

  const fetchJobs = useCallback(async () => {
    try {
      const j = await listJobs();
      setJobs(j);
      setTotalRows(j.reduce((acc, job) => acc + job.total_rows_written, 0));
    } catch (e) { console.error(e); }
  }, []);

  useEffect(() => {
    fetchGenerators();
    fetchJobs();
    const interval = setInterval(fetchJobs, 5000);
    return () => clearInterval(interval);
  }, [fetchGenerators, fetchJobs]);

  const handleSelectGenerator = async (name: string) => {
    const schema = await getGeneratorSchema(name);
    setSelectedSchema(schema);
    setView("job-config");
  };

  const handleJobCreated = () => {
    fetchJobs();
    setView("jobs");
  };

  const handleOpenConfigEditor = (name: string, isNew: boolean) => {
    setEditingConfig({ name, isNew });
    setView("config-editor");
  };

  const handleConfigSaved = () => {
    // Refresh generators list (new config may have been added)
    fetchGenerators();
    setView("configs");
  };

  const runningCount = jobs.filter((j) => j.status === "running").length;
  const isConfigsView = view === "configs" || view === "config-editor" || view === "profiler";
  const isGeneratorsView = view === "generators" || view === "job-config";

  return (
    <div style={styles.root}>
      {/* Header */}
      <header style={styles.header}>
        <div style={styles.headerLeft}>
          <span style={styles.logo}>Data Generator</span>
        </div>
        <div style={styles.headerStats}>
          <span style={styles.stat}>
            <span style={styles.statValue}>{jobs.length}</span> Jobs
          </span>
          <span style={styles.stat}>
            <span style={{ ...styles.statValue, color: runningCount > 0 ? "#22c55e" : "#94a3b8" }}>
              {runningCount}
            </span>{" "}Running
          </span>
          <span style={styles.stat}>
            <span style={styles.statValue}>{totalRows.toLocaleString()}</span> Rows
          </span>
          <span style={styles.stat}>
            <span style={styles.statValue}>{generators.length}</span> Generators
          </span>
        </div>
      </header>

      <div style={styles.body}>
        {/* Sidebar */}
        <nav style={styles.sidebar}>
          <button
            style={isGeneratorsView ? styles.navActive : styles.navBtn}
            onClick={() => setView("generators")}
          >
            Generators
          </button>
          <button
            style={view === "jobs" ? styles.navActive : styles.navBtn}
            onClick={() => setView("jobs")}
          >
            Jobs{jobs.length > 0 && <span style={styles.badge}>{jobs.length}</span>}
          </button>
          <button
            style={isConfigsView ? styles.navActive : styles.navBtn}
            onClick={() => setView("configs")}
          >
            Configs
            <span style={{ ...styles.badge, background: "#475569" }}>{generators.length}</span>
          </button>
        </nav>

        {/* Main */}
        <main style={styles.main}>
          {view === "generators" && (
            <GeneratorSelector generators={generators} onSelect={handleSelectGenerator} />
          )}
          {view === "job-config" && selectedSchema && (
            <JobConfig
              schema={selectedSchema}
              allJobs={jobs}
              onCreated={handleJobCreated}
              onBack={() => setView("generators")}
            />
          )}
          {view === "jobs" && <JobList jobs={jobs} onRefresh={fetchJobs} />}
          {view === "configs" && (
            <ConfigManager
              onEdit={handleOpenConfigEditor}
              onProfile={() => setView("profiler")}
            />
          )}
          {view === "profiler" && (
            <ProfilerPage
              onSaved={(name) => { fetchGenerators(); setView("configs"); }}
              onBack={() => setView("configs")}
            />
          )}
          {view === "config-editor" && (
            <ConfigEditorPage
              editingName={editingConfig.name}
              isNew={editingConfig.isNew}
              onSaved={handleConfigSaved}
              onBack={() => setView("configs")}
            />
          )}
        </main>
      </div>
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  root: {
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Oxygen, Ubuntu, sans-serif',
    background: "#0f172a",
    color: "#e2e8f0",
    minHeight: "100vh",
    display: "flex",
    flexDirection: "column",
    margin: 0,
  },
  header: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "0 24px",
    height: 56,
    background: "#1e293b",
    borderBottom: "1px solid #334155",
    flexShrink: 0,
  },
  headerLeft: { display: "flex", alignItems: "center", gap: 12 },
  logo: { fontSize: 18, fontWeight: 700, color: "#f8fafc", letterSpacing: -0.5 },
  headerStats: { display: "flex", gap: 24 },
  stat: { fontSize: 13, color: "#94a3b8" },
  statValue: { fontWeight: 700, color: "#f8fafc", marginRight: 4, fontSize: 15 },
  body: { display: "flex", flex: 1, overflow: "hidden" },
  sidebar: {
    width: 200,
    background: "#1e293b",
    borderRight: "1px solid #334155",
    padding: "16px 0",
    display: "flex",
    flexDirection: "column",
    gap: 4,
    flexShrink: 0,
  },
  navBtn: {
    background: "transparent", border: "none", color: "#94a3b8",
    padding: "10px 20px", textAlign: "left", cursor: "pointer",
    fontSize: 14, fontWeight: 500, display: "flex", alignItems: "center", gap: 8,
  },
  navActive: {
    background: "#334155", border: "none", color: "#f8fafc",
    padding: "10px 20px", textAlign: "left", cursor: "pointer",
    fontSize: 14, fontWeight: 600, borderRight: "3px solid #3b82f6",
    display: "flex", alignItems: "center", gap: 8,
  },
  badge: {
    background: "#3b82f6", color: "#fff", borderRadius: 10,
    padding: "1px 7px", fontSize: 11, fontWeight: 700,
  },
  main: { flex: 1, overflow: "auto", padding: 32 },
};

export default App;
