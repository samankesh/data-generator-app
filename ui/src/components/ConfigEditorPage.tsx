/**
 * ConfigEditorPage — JSON editor for creating or updating a generator config.
 *
 * Left panel has two modes:
 *   Edit — raw textarea (editable)
 *   Tree — collapsible JSON tree with syntax highlighting (read-only)
 *
 * Right panel shows the distribution / pattern / post-op reference.
 */
import React, { useEffect, useState, useCallback, useMemo } from "react";
import type { DistributionSchema, PatternSchema, GeneratorConfig } from "../types";
import {
  getConfig,
  createConfig,
  updateConfig,
  getDistributionSchema,
  getPatternSchema,
} from "../api/client";

// ---------------------------------------------------------------------------
// JSON Tree viewer
// ---------------------------------------------------------------------------

type JsonViewerProps = {
  data: unknown;
  path: string;
  depth: number;
  collapsed: Set<string>;
  onToggle: (path: string) => void;
};

const VALUE_COLORS: Record<string, string> = {
  string:  "#4ade80",
  number:  "#60a5fa",
  boolean: "#fbbf24",
  null:    "#94a3b8",
};

const JsonNode: React.FC<JsonViewerProps> = ({ data, path, depth, collapsed, onToggle }) => {
  if (data === null)
    return <span style={{ color: VALUE_COLORS.null }}>null</span>;

  if (typeof data === "boolean")
    return <span style={{ color: VALUE_COLORS.boolean }}>{String(data)}</span>;

  if (typeof data === "number")
    return <span style={{ color: VALUE_COLORS.number }}>{data}</span>;

  if (typeof data === "string")
    return (
      <span style={{ color: VALUE_COLORS.string }}>
        &quot;{data.length > 80 ? data.slice(0, 77) + "…" : data}&quot;
      </span>
    );

  const isCollapsed = collapsed.has(path);

  if (Array.isArray(data)) {
    const open  = "[";
    const close = "]";
    const count = data.length;
    return (
      <span>
        <button style={jv.toggle} onClick={() => onToggle(path)} title={isCollapsed ? "Expand" : "Collapse"}>
          {isCollapsed ? "▸" : "▾"}
        </button>
        <span style={jv.bracket}>{open}</span>
        {isCollapsed ? (
          <span style={jv.summary} onClick={() => onToggle(path)}>
            {" "}{count} item{count !== 1 ? "s" : ""}{" "}
          </span>
        ) : (
          <>
            <div style={{ marginLeft: 18 }}>
              {data.map((item, i) => (
                <div key={i} style={jv.line}>
                  <span style={jv.index}>{i}</span>
                  <span style={jv.colon}>: </span>
                  <JsonNode
                    data={item}
                    path={`${path}[${i}]`}
                    depth={depth + 1}
                    collapsed={collapsed}
                    onToggle={onToggle}
                  />
                  {i < count - 1 && <span style={jv.comma}>,</span>}
                </div>
              ))}
            </div>
          </>
        )}
        <span style={jv.bracket}>{close}</span>
      </span>
    );
  }

  if (typeof data === "object" && data !== null) {
    const entries = Object.entries(data as Record<string, unknown>);
    const count   = entries.length;
    return (
      <span>
        <button style={jv.toggle} onClick={() => onToggle(path)} title={isCollapsed ? "Expand" : "Collapse"}>
          {isCollapsed ? "▸" : "▾"}
        </button>
        <span style={jv.bracket}>{"{"}</span>
        {isCollapsed ? (
          <span style={jv.summary} onClick={() => onToggle(path)}>
            {" "}{count} key{count !== 1 ? "s" : ""}{" "}
          </span>
        ) : (
          <div style={{ marginLeft: 18 }}>
            {entries.map(([key, val], i) => (
              <div key={key} style={jv.line}>
                <span style={jv.key}>&quot;{key}&quot;</span>
                <span style={jv.colon}>: </span>
                <JsonNode
                  data={val}
                  path={`${path}.${key}`}
                  depth={depth + 1}
                  collapsed={collapsed}
                  onToggle={onToggle}
                />
                {i < count - 1 && <span style={jv.comma}>,</span>}
              </div>
            ))}
          </div>
        )}
        <span style={jv.bracket}>{"}"}</span>
      </span>
    );
  }

  return <span>{String(data)}</span>;
};

/** Collect every object/array path in the JSON tree (for expand/collapse all). */
function collectPaths(data: unknown, path = "root"): string[] {
  if (Array.isArray(data)) {
    return [
      path,
      ...data.flatMap((item, i) => collectPaths(item, `${path}[${i}]`)),
    ];
  }
  if (data !== null && typeof data === "object") {
    return [
      path,
      ...Object.entries(data as Record<string, unknown>).flatMap(([k, v]) =>
        collectPaths(v, `${path}.${k}`)
      ),
    ];
  }
  return [];
}

const jv: Record<string, React.CSSProperties> = {
  toggle:  { background: "none", border: "none", color: "#64748b", cursor: "pointer", padding: "0 2px", fontSize: 11, lineHeight: 1, verticalAlign: "middle" },
  bracket: { color: "#e2e8f0", fontWeight: 600 },
  summary: { color: "#64748b", cursor: "pointer", fontStyle: "italic", fontSize: 12 },
  line:    { display: "flex", alignItems: "flex-start", gap: 0, flexWrap: "wrap", marginBottom: 1 },
  key:     { color: "#c4b5fd" },
  index:   { color: "#94a3b8", fontSize: 11 },
  colon:   { color: "#64748b", marginRight: 4 },
  comma:   { color: "#64748b" },
};

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

const NEW_TEMPLATE: GeneratorConfig = {
  name: "my_generator",
  description: "Describe what this generator produces.",
  fields: [
    { name: "id",         type: "string",    distribution: { type: "uuid",              params: {} } },
    { name: "amount",     type: "float",     distribution: { type: "lognormal",         params: { mean: 3.5, sigma: 0.8 } },
      post: [{ op: "abs" }, { op: "round", decimals: 2 }] } as any,
    { name: "status",     type: "string",    distribution: { type: "categorical",       params: { categories: ["active", "inactive", "pending"], weights: [60, 25, 15] } } },
    { name: "created_at", type: "timestamp", distribution: { type: "timestamp_sequence", params: { start_offset_seconds: 86400, freq_seconds: 60, jitter_seconds: 10 } } },
  ],
  transforms: [],
  output_fields: ["id", "amount", "status", "created_at"],
};

interface Props {
  editingName: string;
  isNew: boolean;
  onSaved: () => void;
  onBack: () => void;
}

const ConfigEditorPage: React.FC<Props> = ({ editingName, isNew, onSaved, onBack }) => {
  const [jsonText,        setJsonText]        = useState("");
  const [parseError,      setParseError]      = useState<string | null>(null);
  const [saveError,       setSaveError]       = useState<string | null>(null);
  const [saving,          setSaving]          = useState(false);
  const [loading,         setLoading]         = useState(true);
  const [viewMode,        setViewMode]        = useState<"edit" | "tree">("edit");
  const [collapsed,       setCollapsed]       = useState<Set<string>>(new Set());
  const [distSchema,      setDistSchema]      = useState<DistributionSchema>({});
  const [patternSchema,   setPatternSchema]   = useState<PatternSchema>({});
  const [activeRef,       setActiveRef]       = useState<"distributions" | "patterns" | "post-ops">("distributions");
  const [expandedDist,    setExpandedDist]    = useState<string | null>(null);
  const [expandedPattern, setExpandedPattern] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [distS, patS] = await Promise.all([getDistributionSchema(), getPatternSchema()]);
      setDistSchema(distS);
      setPatternSchema(patS);
      const cfg = isNew ? NEW_TEMPLATE : await getConfig(editingName);
      setJsonText(JSON.stringify(cfg, null, 2));
    } catch (e: any) {
      setSaveError(e.message);
    } finally {
      setLoading(false);
    }
  }, [editingName, isNew]);

  useEffect(() => { load(); }, [load]);

  // Parsed data — only when JSON is valid
  const parsedData = useMemo<unknown | null>(() => {
    try { return JSON.parse(jsonText); } catch { return null; }
  }, [jsonText]);

  // All collapsible paths in the current JSON
  const allPaths = useMemo(() => (parsedData != null ? collectPaths(parsedData) : []), [parsedData]);

  const handleFormat = () => {
    try {
      setJsonText(JSON.stringify(JSON.parse(jsonText), null, 2));
      setParseError(null);
    } catch (e: any) {
      setParseError(e.message);
    }
  };

  const handleCollapseAll = () => setCollapsed(new Set(allPaths));
  const handleExpandAll   = () => setCollapsed(new Set());
  const handleToggle = (path: string) => {
    setCollapsed(prev => {
      const next = new Set(prev);
      next.has(path) ? next.delete(path) : next.add(path);
      return next;
    });
  };

  const handleSave = async () => {
    let parsed: GeneratorConfig;
    try {
      parsed = JSON.parse(jsonText);
      setParseError(null);
    } catch (e: any) {
      setParseError(`JSON parse error: ${e.message}`);
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      isNew ? await createConfig(parsed) : await updateConfig(editingName, parsed);
      onSaved();
    } catch (e: any) {
      setSaveError(e.message);
    } finally {
      setSaving(false);
    }
  };

  const handleTextChange = (val: string) => {
    setJsonText(val);
    try { JSON.parse(val); setParseError(null); }
    catch (e: any) { setParseError(e.message); }
  };

  if (loading) return <div style={s.loading}>Loading editor…</div>;

  return (
    <div style={s.root}>
      {/* Top bar */}
      <div style={s.topBar}>
        <div style={s.breadcrumb}>
          <button style={s.backLink} onClick={onBack}>← Configs</button>
          <span style={s.sep}>/</span>
          <span style={s.crumbCurrent}>{isNew ? "New Config" : editingName}</span>
          {isNew && <span style={s.newBadge}>NEW</span>}
        </div>
        <div style={s.actions}>
          <button style={s.fmtBtn} onClick={handleFormat} title="Prettify JSON (indent 2 spaces)">
            Beautify
          </button>
          <button
            style={{ ...s.saveBtn, opacity: saving ? 0.6 : 1 }}
            onClick={handleSave}
            disabled={saving}
          >
            {saving ? "Saving…" : isNew ? "Create Config" : "Save Changes"}
          </button>
        </div>
      </div>

      {saveError && <div style={s.errorBanner}>Save error: {saveError}</div>}
      {parseError && <div style={s.warnBanner}>JSON: {parseError}</div>}

      {/* Two-panel layout */}
      <div style={s.panels}>
        {/* ── Left: editor / tree viewer ── */}
        <div style={s.editorPanel}>
          {/* Mode toggle + status */}
          <div style={s.editorHeader}>
            {/* View mode tabs */}
            <div style={s.modeTabs}>
              <button
                style={viewMode === "edit" ? s.modeTabActive : s.modeTab}
                onClick={() => setViewMode("edit")}
              >
                Edit
              </button>
              <button
                style={{
                  ...(viewMode === "tree" ? s.modeTabActive : s.modeTab),
                  opacity: parsedData == null ? 0.4 : 1,
                  cursor:  parsedData == null ? "not-allowed" : "pointer",
                }}
                onClick={() => { if (parsedData != null) setViewMode("tree"); }}
                title={parsedData == null ? "Fix JSON errors before switching to Tree view" : ""}
              >
                Tree
              </button>
            </div>

            {/* Tree controls (only in tree mode) */}
            {viewMode === "tree" && (
              <div style={{ display: "flex", gap: 6 }}>
                <button style={s.treeCtrlBtn} onClick={handleExpandAll}>Expand All</button>
                <button style={s.treeCtrlBtn} onClick={handleCollapseAll}>Collapse All</button>
              </div>
            )}

            <span style={{ ...s.validIndicator, color: parseError ? "#f87171" : "#4ade80" }}>
              {parseError ? "✗ Invalid JSON" : "✓ Valid JSON"}
            </span>
          </div>

          {/* Edit mode — plain textarea */}
          {viewMode === "edit" && (
            <textarea
              style={s.textarea}
              value={jsonText}
              onChange={(e) => handleTextChange(e.target.value)}
              spellCheck={false}
            />
          )}

          {/* Tree mode — collapsible JSON viewer */}
          {viewMode === "tree" && parsedData != null && (
            <div style={s.treePanel}>
              <div style={s.treeScroll}>
                <pre style={s.treePre}>
                  <JsonNode
                    data={parsedData}
                    path="root"
                    depth={0}
                    collapsed={collapsed}
                    onToggle={handleToggle}
                  />
                </pre>
              </div>
              <div style={s.treeFooter}>
                Click <span style={{ color: "#e2e8f0" }}>▸/▾</span> or a node summary to collapse / expand.
                Switch to <strong>Edit</strong> to modify.
              </div>
            </div>
          )}
        </div>

        {/* ── Right: reference panel ── */}
        <div style={s.refPanel}>
          <div style={s.refTabs}>
            {(["distributions", "patterns", "post-ops"] as const).map((tab) => (
              <button
                key={tab}
                style={activeRef === tab ? s.refTabActive : s.refTab}
                onClick={() => setActiveRef(tab)}
              >
                {tab === "distributions" ? "Distributions" : tab === "patterns" ? "Patterns" : "Post Ops"}
              </button>
            ))}
          </div>

          <div style={s.refContent}>
            {activeRef === "distributions" && (
              <>
                <p style={s.refIntro}>
                  Use these in the <code style={s.inlineCode}>"distribution"</code> field of each schema field.
                </p>
                {Object.entries(distSchema).map(([name, meta]) => (
                  <div key={name} style={s.refCard}>
                    <button
                      style={s.refCardTitle}
                      onClick={() => setExpandedDist(expandedDist === name ? null : name)}
                    >
                      <code style={s.refName}>{name}</code>
                      <span style={s.chevron}>{expandedDist === name ? "▾" : "▸"}</span>
                    </button>
                    {expandedDist === name && (
                      <div style={s.refCardBody}>
                        <p style={s.refDesc}>{meta.description}</p>
                        {Object.keys(meta.params).length > 0 && (
                          <table style={s.paramTable}>
                            <thead>
                              <tr>
                                <th style={s.th}>Param</th>
                                <th style={s.th}>Default</th>
                                <th style={s.th}>Description</th>
                              </tr>
                            </thead>
                            <tbody>
                              {Object.entries(meta.params).map(([pname, pmeta]) => (
                                <tr key={pname}>
                                  <td style={s.td}><code style={s.inlineCode}>{pname}</code></td>
                                  <td style={s.td}>
                                    <code style={s.inlineCode}>
                                      {pmeta.default === null ? "null" : JSON.stringify(pmeta.default)}
                                    </code>
                                  </td>
                                  <td style={s.td}>{pmeta.description}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                        <div style={s.exampleBlock}>
                          <code style={s.exampleCode}>
                            {`{"type": "${name}", "params": {${
                              Object.entries(meta.params)
                                .filter(([, v]) => "default" in v)
                                .map(([k, v]) => `"${k}": ${JSON.stringify(v.default)}`)
                                .join(", ")
                            }}}`}
                          </code>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </>
            )}

            {activeRef === "patterns" && (
              <>
                <p style={s.refIntro}>
                  Use these in the <code style={s.inlineCode}>"transforms"</code> array.
                </p>
                {Object.entries(patternSchema).map(([name, meta]) => (
                  <div key={name} style={s.refCard}>
                    <button
                      style={s.refCardTitle}
                      onClick={() => setExpandedPattern(expandedPattern === name ? null : name)}
                    >
                      <code style={s.refName}>{name}</code>
                      <span style={s.chevron}>{expandedPattern === name ? "▾" : "▸"}</span>
                    </button>
                    {expandedPattern === name && (
                      <div style={s.refCardBody}>
                        <p style={s.refDesc}>{meta.description}</p>
                        {Object.keys(meta.params).length > 0 && (
                          <table style={s.paramTable}>
                            <thead>
                              <tr>
                                <th style={s.th}>Param</th>
                                <th style={s.th}>Required</th>
                                <th style={s.th}>Default</th>
                                <th style={s.th}>Description</th>
                              </tr>
                            </thead>
                            <tbody>
                              {Object.entries(meta.params).map(([pname, pmeta]) => (
                                <tr key={pname}>
                                  <td style={s.td}><code style={s.inlineCode}>{pname}</code></td>
                                  <td style={s.td}>{pmeta.required ? <span style={{ color: "#f87171" }}>yes</span> : "no"}</td>
                                  <td style={s.td}>
                                    <code style={s.inlineCode}>
                                      {"default" in pmeta
                                        ? (pmeta.default === null ? "null" : JSON.stringify(pmeta.default))
                                        : "—"}
                                    </code>
                                  </td>
                                  <td style={s.td}>{pmeta.description}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                        <div style={s.exampleBlock}>
                          <code style={s.exampleCode}>
                            {`{"pattern": "${name}", "params": {...}}`}
                          </code>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </>
            )}

            {activeRef === "post-ops" && (
              <>
                <p style={s.refIntro}>
                  Add a <code style={s.inlineCode}>"post"</code> array to any field to chain operations after sampling.
                </p>
                {[
                  { op: "round",  params: 'decimals: 2',    desc: 'Round to N decimal places.' },
                  { op: "abs",    params: '',                desc: 'Take the absolute value.' },
                  { op: "clamp",  params: 'min: 0, max: 1', desc: 'Clip values to [min, max].' },
                  { op: "floor",  params: 'value: 1',       desc: 'Set a minimum floor value.' },
                  { op: "int",    params: '',                desc: 'Cast to integer.' },
                ].map(({ op, params, desc }) => (
                  <div key={op} style={s.refCard}>
                    <div style={{ padding: "10px 12px" }}>
                      <code style={s.refName}>{op}</code>
                      <p style={{ ...s.refDesc, marginTop: 6 }}>{desc}</p>
                      <div style={s.exampleBlock}>
                        <code style={s.exampleCode}>
                          {`{"op": "${op}"${params ? ", " + params : ""}}`}
                        </code>
                      </div>
                    </div>
                  </div>
                ))}
                <div style={{ ...s.refCard, marginTop: 12 }}>
                  <div style={{ padding: "10px 12px" }}>
                    <p style={{ ...s.refDesc, marginBottom: 8 }}>Example — lognormal amount with post-processing:</p>
                    <div style={s.exampleBlock}>
                      <code style={{ ...s.exampleCode, whiteSpace: "pre" }}>
{`{
  "name": "amount",
  "type": "float",
  "distribution": {
    "type": "lognormal",
    "params": {"mean": 3.5, "sigma": 0.8}
  },
  "post": [
    {"op": "abs"},
    {"op": "round", "decimals": 2},
    {"op": "clamp", "min": 1.0, "max": 9999.0}
  ]
}`}
                      </code>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const s: Record<string, React.CSSProperties> = {
  root:          { display: "flex", flexDirection: "column", height: "100%", gap: 16 },
  loading:       { color: "#94a3b8", padding: 32 },
  topBar:        { display: "flex", justifyContent: "space-between", alignItems: "center", flexShrink: 0 },
  breadcrumb:    { display: "flex", alignItems: "center", gap: 8 },
  backLink:      { background: "none", border: "none", color: "#3b82f6", cursor: "pointer", fontSize: 14, fontWeight: 500, padding: 0 },
  sep:           { color: "#475569" },
  crumbCurrent:  { color: "#f1f5f9", fontWeight: 600, fontSize: 15 },
  newBadge:      { background: "#166534", color: "#86efac", borderRadius: 4, padding: "1px 7px", fontSize: 11, fontWeight: 700 },
  actions:       { display: "flex", gap: 10 },
  fmtBtn:        { background: "#334155", color: "#e2e8f0", border: "none", borderRadius: 6, padding: "8px 16px", cursor: "pointer", fontSize: 13 },
  saveBtn:       { background: "#3b82f6", color: "#fff", border: "none", borderRadius: 6, padding: "8px 20px", cursor: "pointer", fontSize: 13, fontWeight: 600 },
  errorBanner:   { background: "#7f1d1d", color: "#fca5a5", borderRadius: 8, padding: "10px 16px", fontSize: 13, flexShrink: 0 },
  warnBanner:    { background: "#78350f", color: "#fcd34d", borderRadius: 8, padding: "10px 16px", fontSize: 13, flexShrink: 0 },
  panels:        { display: "flex", gap: 20, flex: 1, minHeight: 0 },

  // Editor panel
  editorPanel:   { display: "flex", flexDirection: "column", flex: "0 0 55%", gap: 8, minHeight: 0 },
  editorHeader:  { display: "flex", alignItems: "center", gap: 12, flexShrink: 0 },
  modeTabs:      { display: "flex", background: "#0f172a", borderRadius: 6, padding: 2, gap: 2 },
  modeTab:       { background: "transparent", border: "none", color: "#64748b", padding: "4px 12px", cursor: "pointer", borderRadius: 4, fontSize: 12, fontWeight: 500 },
  modeTabActive: { background: "#334155", border: "none", color: "#f8fafc", padding: "4px 12px", cursor: "pointer", borderRadius: 4, fontSize: 12, fontWeight: 600 },
  treeCtrlBtn:   { background: "transparent", border: "1px solid #334155", color: "#94a3b8", borderRadius: 4, padding: "3px 10px", cursor: "pointer", fontSize: 11 },
  validIndicator: { fontSize: 12, fontWeight: 600, marginLeft: "auto" },
  textarea:      {
    flex: 1, background: "#0f172a", border: "1px solid #334155", borderRadius: 8,
    color: "#e2e8f0", fontFamily: "'Fira Code','Cascadia Code','Menlo',monospace",
    fontSize: 13, lineHeight: 1.6, padding: 16, resize: "none", outline: "none", minHeight: 500,
  },

  // Tree viewer
  treePanel:     { flex: 1, display: "flex", flexDirection: "column", background: "#0f172a", border: "1px solid #334155", borderRadius: 8, overflow: "hidden", minHeight: 0 },
  treeScroll:    { flex: 1, overflow: "auto", padding: 16 },
  treePre:       { margin: 0, fontFamily: "'Fira Code','Cascadia Code','Menlo',monospace", fontSize: 13, lineHeight: 1.7, color: "#e2e8f0" },
  treeFooter:    { borderTop: "1px solid #1e293b", padding: "6px 16px", fontSize: 11, color: "#475569", flexShrink: 0 },

  // Reference panel
  refPanel:      { flex: 1, display: "flex", flexDirection: "column", background: "#1e293b", border: "1px solid #334155", borderRadius: 12, overflow: "hidden", minHeight: 0 },
  refTabs:       { display: "flex", borderBottom: "1px solid #334155", flexShrink: 0 },
  refTab:        { flex: 1, background: "transparent", border: "none", color: "#64748b", padding: "10px 0", cursor: "pointer", fontSize: 13, fontWeight: 500 },
  refTabActive:  { flex: 1, background: "transparent", border: "none", color: "#f8fafc", padding: "10px 0", cursor: "pointer", fontSize: 13, fontWeight: 600, borderBottom: "2px solid #3b82f6" },
  refContent:    { flex: 1, overflow: "auto", padding: 16, display: "flex", flexDirection: "column", gap: 6 },
  refIntro:      { margin: "0 0 12px", fontSize: 12, color: "#64748b", lineHeight: 1.5 },
  refCard:       { border: "1px solid #334155", borderRadius: 8, overflow: "hidden" },
  refCardTitle:  { width: "100%", background: "#0f172a", border: "none", color: "#e2e8f0", padding: "10px 12px", cursor: "pointer", display: "flex", justifyContent: "space-between", alignItems: "center", textAlign: "left" },
  refCardBody:   { background: "#1e293b", padding: "10px 12px", display: "flex", flexDirection: "column", gap: 8 },
  refName:       { fontFamily: "monospace", fontSize: 13, color: "#93c5fd", fontWeight: 600 },
  chevron:       { color: "#64748b", fontSize: 12 },
  refDesc:       { margin: 0, fontSize: 12, color: "#94a3b8", lineHeight: 1.5 },
  paramTable:    { width: "100%", borderCollapse: "collapse", fontSize: 11 },
  th:            { textAlign: "left", color: "#64748b", padding: "3px 6px", borderBottom: "1px solid #334155", fontWeight: 600 },
  td:            { color: "#cbd5e1", padding: "4px 6px", verticalAlign: "top", borderBottom: "1px solid #1e293b" },
  exampleBlock:  { background: "#0f172a", borderRadius: 6, padding: "8px 10px" },
  exampleCode:   { fontFamily: "monospace", fontSize: 11, color: "#7dd3fc", wordBreak: "break-all" },
  inlineCode:    { fontFamily: "monospace", fontSize: 11, background: "#0f172a", padding: "1px 5px", borderRadius: 3, color: "#7dd3fc" },
};

export default ConfigEditorPage;
