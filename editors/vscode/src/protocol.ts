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
