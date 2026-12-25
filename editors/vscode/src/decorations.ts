/**
 * 16-color light/dark bidirectional sync decorations, semantic diff markers,
 * register/SSA highlight and optimization-remark decorations for VS Code.
 */

import * as vscode from "vscode";
import {
  CompilationResult,
  DiffResult,
  HeatLevel,
  RemarkDecoration,
  RemarkKind,
  SourceHeatDecoration,
  TextSpan,
} from "./protocol";

/** After-line remark colours matching the Vim/Neovim ViceRemark* defaults. */
const REMARK_COLORS: Record<RemarkKind, { dark: string; light: string }> = {
  missed: { dark: "#e5a050", light: "#b35900" },
  passed: { dark: "#8fbf7f", light: "#2e7d32" },
  analysis: { dark: "#8b949e", light: "#7a7a7a" },
};

/** 3-tier source heat colours matching ViceHeatCool/Warm/Hot. */
const HEAT_COLORS: Record<HeatLevel, { darkBg: string; lightBg: string; ruler: string }> = {
  cool: { darkBg: "rgba(23, 43, 31, 0.55)", lightBg: "rgba(232, 245, 233, 0.70)", ruler: "rgba(63, 185, 80, 0.55)" },
  warm: { darkBg: "rgba(54, 44, 20, 0.60)", lightBg: "rgba(255, 243, 205, 0.75)", ruler: "rgba(210, 153, 34, 0.70)" },
  hot: { darkBg: "rgba(61, 26, 31, 0.65)", lightBg: "rgba(253, 226, 226, 0.80)", ruler: "rgba(248, 81, 73, 0.80)" },
};

const DARK_PALETTE = [
  "rgba(56, 139, 253, 0.14)",
  "rgba(63, 185, 80, 0.14)",
  "rgba(188, 140, 255, 0.14)",
  "rgba(210, 153, 34, 0.14)",
  "rgba(248, 81, 73, 0.14)",
  "rgba(57, 197, 207, 0.14)",
  "rgba(163, 190, 140, 0.14)",
  "rgba(219, 97, 162, 0.14)",
  "rgba(46, 160, 67, 0.14)",
  "rgba(137, 87, 229, 0.14)",
  "rgba(219, 109, 40, 0.14)",
  "rgba(88, 166, 255, 0.14)",
  "rgba(139, 148, 158, 0.14)",
  "rgba(255, 123, 114, 0.14)",
  "rgba(86, 211, 100, 0.14)",
  "rgba(210, 168, 255, 0.14)",
];

const LIGHT_PALETTE = [
  "rgba(9, 105, 218, 0.10)",
  "rgba(26, 127, 55, 0.10)",
  "rgba(130, 80, 223, 0.10)",
  "rgba(154, 103, 0, 0.10)",
  "rgba(207, 34, 46, 0.10)",
  "rgba(10, 132, 160, 0.10)",
  "rgba(100, 140, 40, 0.10)",
  "rgba(191, 57, 137, 0.10)",
  "rgba(45, 164, 78, 0.10)",
  "rgba(102, 57, 186, 0.10)",
  "rgba(188, 76, 0, 0.10)",
  "rgba(33, 139, 255, 0.10)",
  "rgba(110, 119, 129, 0.10)",
  "rgba(229, 83, 75, 0.10)",
  "rgba(31, 136, 61, 0.10)",
  "rgba(164, 117, 249, 0.10)",
];

export class ViceDecorationManager implements vscode.Disposable {
  private readonly lineTypes: vscode.TextEditorDecorationType[];
  private readonly diffAdded: vscode.TextEditorDecorationType;
  private readonly diffRemoved: vscode.TextEditorDecorationType;
  private readonly diffChanged: vscode.TextEditorDecorationType;
  private readonly regHighlight: vscode.TextEditorDecorationType;
  private readonly remarkTypes: Record<RemarkKind, vscode.TextEditorDecorationType>;
  private readonly heatTypes: Record<HeatLevel, vscode.TextEditorDecorationType>;

  constructor() {
    this.lineTypes = DARK_PALETTE.map((darkBg, idx) =>
      vscode.window.createTextEditorDecorationType({
        isWholeLine: true,
        dark: { backgroundColor: darkBg },
        light: { backgroundColor: LIGHT_PALETTE[idx] },
      }),
    );

    this.diffAdded = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      overviewRulerColor: "rgba(63, 185, 80, 0.7)",
      borderWidth: "0 0 0 3px",
      borderStyle: "solid",
      borderColor: "rgba(63, 185, 80, 0.85)",
    });

    this.diffRemoved = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      overviewRulerColor: "rgba(248, 81, 73, 0.7)",
      borderWidth: "0 0 0 3px",
      borderStyle: "solid",
      borderColor: "rgba(248, 81, 73, 0.85)",
    });

    this.diffChanged = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      overviewRulerColor: "rgba(210, 153, 34, 0.7)",
      borderWidth: "0 0 0 3px",
      borderStyle: "solid",
      borderColor: "rgba(210, 153, 34, 0.85)",
    });

    this.regHighlight = vscode.window.createTextEditorDecorationType({
      borderWidth: "0 0 1px 0",
      borderStyle: "solid",
      dark: { backgroundColor: "rgba(88, 166, 255, 0.25)", borderColor: "#58a6ff" },
      light: { backgroundColor: "rgba(9, 105, 218, 0.16)", borderColor: "#0969da" },
    });

    const remarkType = (kind: RemarkKind): vscode.TextEditorDecorationType =>
      vscode.window.createTextEditorDecorationType({
        rangeBehavior: vscode.DecorationRangeBehavior.ClosedClosed,
        after: { margin: "0 0 0 2em", fontStyle: "italic" },
        dark: { after: { color: REMARK_COLORS[kind].dark } },
        light: { after: { color: REMARK_COLORS[kind].light } },
      });
    this.remarkTypes = {
      missed: remarkType("missed"),
      passed: remarkType("passed"),
      analysis: remarkType("analysis"),
    };

    const heatType = (level: HeatLevel): vscode.TextEditorDecorationType =>
      vscode.window.createTextEditorDecorationType({
        isWholeLine: true,
        overviewRulerColor: HEAT_COLORS[level].ruler,
        overviewRulerLane: vscode.OverviewRulerLane.Left,
        borderWidth: "0 0 0 3px",
        borderStyle: "solid",
        borderColor: HEAT_COLORS[level].ruler,
        after: { margin: "0 0 0 2em" },
        dark: { backgroundColor: HEAT_COLORS[level].darkBg, after: { color: "#8b949e" } },
        light: { backgroundColor: HEAT_COLORS[level].lightBg, after: { color: "#57606a" } },
      });
    this.heatTypes = {
      cool: heatType("cool"),
      warm: heatType("warm"),
      hot: heatType("hot"),
    };
  }

  /** Render per-source-line cost heat and badges on the source editor. */
  public applySourceHeat(
    editor: vscode.TextEditor | undefined,
    items: readonly SourceHeatDecoration[],
  ): void {
    if (!editor) {
      return;
    }
    const buckets: Record<HeatLevel, vscode.DecorationOptions[]> = {
      cool: [],
      warm: [],
      hot: [],
    };
    for (const item of items) {
      if (item.line < 0 || item.line >= editor.document.lineCount) {
        continue;
      }
      const lineRange = editor.document.lineAt(item.line).range;
      buckets[item.heat].push({
        range: lineRange,
        hoverMessage: new vscode.MarkdownString().appendText(item.hover),
        renderOptions: { after: { contentText: item.badge } },
      });
    }
    for (const level of Object.keys(buckets) as HeatLevel[]) {
      editor.setDecorations(this.heatTypes[level], buckets[level]);
    }
  }

  /** Render optimization remarks as after-line decorations on the source editor. */
  public applyRemarks(editor: vscode.TextEditor | undefined, remarks: readonly RemarkDecoration[]): void {
    if (!editor) {
      return;
    }
    const buckets: Record<RemarkKind, vscode.DecorationOptions[]> = {
      missed: [],
      passed: [],
      analysis: [],
    };
    for (const rk of remarks) {
      if (rk.line < 0 || rk.line >= editor.document.lineCount) {
        continue;
      }
      const end = editor.document.lineAt(rk.line).range.end;
      buckets[rk.kind].push({
        range: new vscode.Range(end, end),
        hoverMessage: rk.hover.map((h) => new vscode.MarkdownString().appendText(h)),
        renderOptions: { after: { contentText: rk.label } },
      });
    }
    for (const kind of Object.keys(buckets) as RemarkKind[]) {
      editor.setDecorations(this.remarkTypes[kind], buckets[kind]);
    }
  }

  public applySyncHighlights(
    sourceEditor: vscode.TextEditor | undefined,
    asmEditor: vscode.TextEditor | undefined,
    result: CompilationResult,
  ): void {
    const srcBuckets: vscode.Range[][] = Array.from({ length: this.lineTypes.length }, () => []);
    const asmBuckets: vscode.Range[][] = Array.from({ length: this.lineTypes.length }, () => []);

    const mappedSrcLines = Object.keys(result.mappings.source_to_asm)
      .map((k) => Number.parseInt(k, 10))
      .filter((n) => Number.isFinite(n) && n >= 1)
      .sort((a, b) => a - b);

    for (let i = 0; i < mappedSrcLines.length; i += 1) {
      const srcLine = mappedSrcLines[i];
      const bucket = i % this.lineTypes.length;
      if (sourceEditor && srcLine <= sourceEditor.document.lineCount) {
        srcBuckets[bucket].push(new vscode.Range(srcLine - 1, 0, srcLine - 1, 0));
      }
      if (asmEditor) {
        const asmLines = result.mappings.source_to_asm[String(srcLine)] ?? [];
        for (const asmLine of asmLines) {
          if (asmLine >= 1 && asmLine <= asmEditor.document.lineCount) {
            asmBuckets[bucket].push(new vscode.Range(asmLine - 1, 0, asmLine - 1, 0));
          }
        }
      }
    }

    for (let i = 0; i < this.lineTypes.length; i += 1) {
      if (sourceEditor) {
        sourceEditor.setDecorations(this.lineTypes[i], srcBuckets[i]);
      }
      if (asmEditor) {
        asmEditor.setDecorations(this.lineTypes[i], asmBuckets[i]);
      }
    }
  }

  public applyDiffCues(
    editor: vscode.TextEditor | undefined,
    cues: DiffResult["left_cues"],
  ): void {
    if (!editor) {
      return;
    }
    const added: vscode.Range[] = [];
    const removed: vscode.Range[] = [];
    const changed: vscode.Range[] = [];
    for (const [lineStr, kind] of Object.entries(cues)) {
      const lnum = Number.parseInt(lineStr, 10);
      if (!Number.isFinite(lnum) || lnum < 1 || lnum > editor.document.lineCount) {
        continue;
      }
      const range = new vscode.Range(lnum - 1, 0, lnum - 1, 0);
      if (kind === "added") {
        added.push(range);
      } else if (kind === "removed") {
        removed.push(range);
      } else {
        changed.push(range);
      }
    }
    editor.setDecorations(this.diffAdded, added);
    editor.setDecorations(this.diffRemoved, removed);
    editor.setDecorations(this.diffChanged, changed);
  }

  public applyRegisterSpans(editor: vscode.TextEditor | undefined, spans: readonly TextSpan[]): void {
    if (!editor) {
      return;
    }
    const ranges = spans.map((sp) => new vscode.Range(sp.line, sp.start, sp.line, sp.end));
    editor.setDecorations(this.regHighlight, ranges);
  }

  public clearEditor(editor: vscode.TextEditor | undefined): void {
    if (!editor) {
      return;
    }
    for (const dt of this.lineTypes) {
      editor.setDecorations(dt, []);
    }
    editor.setDecorations(this.diffAdded, []);
    editor.setDecorations(this.diffRemoved, []);
    editor.setDecorations(this.diffChanged, []);
    editor.setDecorations(this.regHighlight, []);
    for (const dt of Object.values(this.remarkTypes)) {
      editor.setDecorations(dt, []);
    }
    for (const dt of Object.values(this.heatTypes)) {
      editor.setDecorations(dt, []);
    }
  }

  public dispose(): void {
    for (const dt of this.lineTypes) {
      dt.dispose();
    }
    this.diffAdded.dispose();
    this.diffRemoved.dispose();
    this.diffChanged.dispose();
    this.regHighlight.dispose();
    for (const dt of Object.values(this.remarkTypes)) {
      dt.dispose();
    }
    for (const dt of Object.values(this.heatTypes)) {
      dt.dispose();
    }
  }
}
