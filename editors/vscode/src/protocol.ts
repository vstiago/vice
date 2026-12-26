/**
 * Typed Schema v1 protocol models and pure editor-agnostic helpers for vice-core.
 * Zero external runtime dependencies.
 */

export type LineKind = "label" | "instruction" | "directive" | "data" | "comment";

export interface AsmLine {
  asm_line: number;
  text: string;
  kind: LineKind;
  source_file_id: number | null;
  source_line: number | null;
  source_col?: number | null;
}

export interface Diagnostic {
  severity: "error" | "warning" | "note" | "remark";
  message: string;
  file?: string | null;
  line?: number | null;
  col?: number | null;
}

export interface SourceLocation {
  file_id: number;
  line: number;
}

export interface LineMappings {
  source_to_asm: Record<string, number[]>;
  asm_to_source: Record<string, SourceLocation>;
}

export interface CompilerInfo {
  id: string;
  executable: string;
  version: string;
  target: string;
  args: string[];
}

export type RemarkKind = "missed" | "passed" | "analysis";
export type RemarksMode = RemarkKind | "all" | "off";
export const REMARKS_MODES: readonly RemarksMode[] = ["missed", "passed", "analysis", "all", "off"];

/** Schema v1.x structured optimization remark (`CompilationResult.remarks`). */
export interface OptRemark {
  kind: RemarkKind;
  pass_name: string;
  message: string;
  file_id: number | null;
  line: number | null;
  column?: number | null;
  function?: string | null;
}

export interface CompilationResult {
  schema_version: string;
  ok: boolean;
  error_kind?: string | null;
  compiler?: CompilerInfo | null;
  files: string[];
  lines: AsmLine[];
  mappings: LineMappings;
  diagnostics: Diagnostic[];
  raw_stderr: string;
  truncated?: boolean;
  buffer_tick?: number | null;
  request_id?: number | string | null;
  remarks?: OptRemark[];
}

export interface DiffResult {
  left_cues: Record<string, "added" | "removed" | "changed">;
  right_cues: Record<string, "added" | "removed" | "changed">;
  summary: {
    added: number;
    removed: number;
    changed: number;
    unchanged: number;
  };
}

export interface ExplainOpcodeResult {
  found: boolean;
  query?: string;
  mnemonic?: string;
  arch?: string;
  category?: string;
  summary?: string;
  details?: string;
  effect?: string;
  lines?: string[];
}

export interface CompilerDescriptor {
  id: string;
  name: string;
  executable: string;
  languages: string[];
  available: boolean;
  version: string;
  target: string;
  source: string;
}

const LANGUAGE_ID_MAP: Record<string, string> = {
  c: "c",
  cpp: "cpp",
  "cuda-cpp": "cuda",
  cuda: "cuda",
  mlir: "mlir",
  rust: "rust",
  go: "go",
  zig: "zig",
  python: "python",
  java: "java",
  sql: "sql",
};

/** Map a VS Code TextDocument.languageId to a vice-core filetype tag. */
export function mapLanguageIdToFiletype(languageId: string, fileName?: string): string {
  const mapped = LANGUAGE_ID_MAP[languageId.toLowerCase()];
  if (mapped) {
    return mapped;
  }
  if (fileName) {
    const lower = fileName.toLowerCase();
    if (lower.endsWith(".cu") || lower.endsWith(".cuh")) {
      return "cuda";
    }
    if (lower.endsWith(".mlir")) {
      return "mlir";
    }
  }
  return languageId;
}

/** Count emitted assembly instructions per 1-based primary source line. */
export function computeInstructionCounts(result: CompilationResult): Map<number, number> {
  const counts = new Map<number, number>();
  for (const line of result.lines) {
    if (
      line.kind === "instruction" &&
      line.source_file_id === 0 &&
      typeof line.source_line === "number" &&
      line.source_line >= 1
    ) {
      counts.set(line.source_line, (counts.get(line.source_line) ?? 0) + 1);
    }
  }
  return counts;
}

const REG_FAMILIES: readonly (readonly string[])[] = [
  ["rax", "eax", "ax", "al", "ah"],
  ["rbx", "ebx", "bx", "bl", "bh"],
  ["rcx", "ecx", "cx", "cl", "ch"],
  ["rdx", "edx", "dx", "dl", "dh"],
  ["rsi", "esi", "si", "sil"],
  ["rdi", "edi", "di", "dil"],
  ["rbp", "ebp", "bp", "bpl"],
  ["rsp", "esp", "sp", "spl"],
  ...Array.from({ length: 8 }, (_, i) => {
    const n = i + 8;
    return [`r${n}`, `r${n}d`, `r${n}w`, `r${n}b`];
  }),
  ...Array.from({ length: 32 }, (_, i) => [`xmm${i}`, `ymm${i}`, `zmm${i}`]),
  ...Array.from({ length: 31 }, (_, i) => [`x${i}`, `w${i}`]),
];

const REG_LOOKUP = new Map<string, readonly string[]>();
for (const group of REG_FAMILIES) {
  for (const reg of group) {
    REG_LOOKUP.set(reg, group);
  }
}

export interface TextSpan {
  line: number; // 0-based
  start: number; // 0-based
  end: number; // 0-based exclusive
}

/** Find all occurrences of the register family or SSA token under the cursor. */
export function findRegisterOrSsaSpans(
  lines: readonly string[],
  cursorLine: number,
  cursorChar: number,
): TextSpan[] {
  if (cursorLine < 0 || cursorLine >= lines.length) {
    return [];
  }
  const line = lines[cursorLine];
  if (!line) {
    return [];
  }

  let s = Math.min(cursorChar, Math.max(0, line.length - 1));
  if (!/[%A-Za-z0-9_.$]/.test(line[s] ?? "")) {
    return [];
  }
  while (s > 0 && /[A-Za-z0-9_.$]/.test(line[s - 1])) {
    s -= 1;
  }
  if (s > 0 && line[s - 1] === "%") {
    s -= 1;
  }
  let e = Math.min(cursorChar, line.length - 1);
  while (e + 1 < line.length && /[A-Za-z0-9_.$]/.test(line[e + 1])) {
    e += 1;
  }
  const token = line.slice(s, e + 1);
  if (!token) {
    return [];
  }

  let regex: RegExp;
  if (token.startsWith("%")) {
    const bare = token.slice(1).toLowerCase();
    const fam = REG_LOOKUP.get(bare);
    if (fam) {
      regex = new RegExp(`(?<![A-Za-z0-9_])%?(?:${fam.join("|")})(?![A-Za-z0-9_])`, "gi");
    } else {
      const escaped = token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      regex = new RegExp(`${escaped}(?![A-Za-z0-9_.$])`, "g");
    }
  } else {
    const fam = REG_LOOKUP.get(token.toLowerCase());
    if (!fam) {
      return [];
    }
    regex = new RegExp(`(?<![A-Za-z0-9_.@$])(?:${fam.join("|")})(?![A-Za-z0-9_])`, "gi");
  }

  const spans: TextSpan[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const text = lines[i];
    regex.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = regex.exec(text)) !== null) {
      spans.push({ line: i, start: m.index, end: m.index + m[0].length });
    }
  }
  return spans;
}

const REMARK_RANK: Record<RemarkKind, number> = { missed: 3, passed: 2, analysis: 1 };

/** One after-line decoration per primary-source line (0-based `line`). */
export interface RemarkDecoration {
  line: number;
  kind: RemarkKind;
  label: string;
  hover: string[];
  count: number;
}

export function isRemarksMode(value: unknown): value is RemarksMode {
  return typeof value === "string" && (REMARKS_MODES as readonly string[]).includes(value);
}

/** `Vice: Toggle Remarks` cycle: off -> `onMode` (default "missed") -> off. */
export function nextRemarksMode(current: RemarksMode, onMode: RemarksMode = "missed"): RemarksMode {
  if (current !== "off") {
    return "off";
  }
  return onMode === "off" ? "missed" : onMode;
}

function remarkText(r: OptRemark): string {
  return `[${r.kind}] ${r.pass_name ? `${r.pass_name}: ` : ""}${r.message}`;
}

/**
 * Map remarks from one or more pane results onto primary-file source lines,
 * mirroring the Vim/Neovim `:ViceRemarks` rendering: the most important kind
 * (missed > passed > analysis) labels the line and the rest count as "(+N)".
 */
export function computeRemarkDecorations(
  results: readonly (CompilationResult | null | undefined)[],
  mode: RemarksMode,
  maxWidth = 100,
): RemarkDecoration[] {
  if (mode === "off") {
    return [];
  }
  const byLine = new Map<number, RemarkDecoration>();
  const seen = new Set<string>();
  for (const result of results) {
    for (const r of result?.remarks ?? []) {
      if (mode !== "all" && r.kind !== mode) {
        continue;
      }
      if (!(r.kind in REMARK_RANK) || r.file_id !== 0 || typeof r.line !== "number" || r.line < 1) {
        continue;
      }
      const text = remarkText(r);
      const key = `${r.line}|${text}`;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      const line0 = r.line - 1;
      const hover = r.function ? `${text} (in ${r.function})` : text;
      const existing = byLine.get(line0);
      if (!existing) {
        byLine.set(line0, { line: line0, kind: r.kind, label: text, hover: [hover], count: 1 });
        continue;
      }
      existing.count += 1;
      existing.hover.push(hover);
      if (REMARK_RANK[r.kind] > REMARK_RANK[existing.kind]) {
        existing.kind = r.kind;
        existing.label = text;
      }
    }
  }
  const out = [...byLine.values()].sort((a, b) => a.line - b.line);
  for (const dec of out) {
    let label = dec.label;
    if (maxWidth > 0 && label.length > maxWidth) {
      label = `${label.slice(0, maxWidth - 1)}…`;
    }
    if (dec.count > 1) {
      label += ` (+${dec.count - 1})`;
    }
    dec.label = label;
  }
  return out;
}

export type HeatLevel = "cool" | "warm" | "hot";

export interface SourceLineCost {
  file_id: number;
  line: number; // 1-based
  instruction_count: number;
  byte_count?: number;
  mca_latency?: number;
  mca_rthroughput?: number;
  inlined_instruction_count?: number;
  heat: HeatLevel;
  badge: string;
}

export interface SourceCostReport {
  ok: boolean;
  lines: SourceLineCost[];
  total_instructions: number;
  total_bytes?: number;
  total_mca_latency?: number;
  has_bytes?: boolean;
  has_mca?: boolean;
  files?: string[];
  error?: string | null;
}

export interface SourceHeatDecoration {
  line: number; // 0-based
  heat: HeatLevel;
  badge: string;
  hover: string;
}

/** Map a `source_cost` RPC payload onto primary-file (file_id 0) decorations. */
export function computeSourceHeatDecorations(
  report: SourceCostReport | null | undefined,
): SourceHeatDecoration[] {
  if (!report || !report.ok || !Array.isArray(report.lines)) {
    return [];
  }
  const out: SourceHeatDecoration[] = [];
  for (const item of report.lines) {
    if (item.file_id !== 0 || typeof item.line !== "number" || item.line < 1) {
      continue;
    }
    const heat: HeatLevel = item.heat === "hot" || item.heat === "warm" ? item.heat : "cool";
    const unit = item.instruction_count === 1 ? "insn" : "insns";
    const parts = [`${item.instruction_count} ${unit}`];
    if (item.byte_count) {
      parts.push(`${item.byte_count} bytes`);
    }
    if (item.mca_latency) {
      parts.push(`${item.mca_latency} cycles`);
    }
    if (item.inlined_instruction_count) {
      parts.push(`${item.inlined_instruction_count} inlined`);
    }
    out.push({
      line: item.line - 1,
      heat,
      badge: item.badge || `[${item.instruction_count} insns]`,
      hover: `vice source cost (${heat}): ${parts.join(", ")}`,
    });
  }
  return out.sort((a, b) => a.line - b.line);
}

export interface ScopedSettingInspection<T> {
  globalValue?: T;
  workspaceValue?: T;
  workspaceFolderValue?: T;
  defaultValue?: T;
}

/** Return only the user/application-scoped pythonPath, ignoring workspace overrides. */
export function resolveGlobalPythonPath(
  inspected: ScopedSettingInspection<string> | null | undefined,
): string {
  const value = inspected?.globalValue;
  return typeof value === "string" ? value.trim() : "";
}
