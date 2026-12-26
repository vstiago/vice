/**
 * Thin VS Code extension entry point for `vice`.
 * Communicates directly with `vice serve` over NDJSON JSON-RPC 2.0 (no LSP).
 */

import * as path from "node:path";
import * as vscode from "vscode";
import { ViceDecorationManager } from "./decorations";
import {
  CompilationResult,
  DiffResult,
  RemarksMode,
  SourceCostReport,
  computeRemarkDecorations,
  computeSourceHeatDecorations,
  findRegisterOrSsaSpans,
  isRemarksMode,
  mapLanguageIdToFiletype,
  nextRemarksMode,
  resolveGlobalPythonPath,
} from "./protocol";
import {
  VICE_SCHEME,
  ViceCodeLensProvider,
  ViceContentProvider,
  ViceHoverProvider,
} from "./providers";
import { ViceRpcClient } from "./rpcClient";

interface PaneState {
  paneId: string;
  sourceUri: vscode.Uri;
  asmUri: vscode.Uri;
  compilerId: string;
  extraArgs: string[];
  lastResult: CompilationResult | null;
}

let rpcClient: ViceRpcClient | null = null;
let decorations: ViceDecorationManager | null = null;
let contentProvider: ViceContentProvider | null = null;
let codeLensProvider: ViceCodeLensProvider | null = null;
let diagCollection: vscode.DiagnosticCollection | null = null;
let statusBar: vscode.StatusBarItem | null = null;

const panesByAsmUri = new Map<string, PaneState>();
const panesBySourceUri = new Map<string, PaneState[]>();
const lastSourceCostByUri = new Map<string, SourceCostReport>();
const sourceCostSeqByUri = new Map<string, number>();
const debounceTimers = new Map<string, NodeJS.Timeout>();
let paneSeq = 1;
let remarksMode: RemarksMode = "off";
let showSourceHeat = false;

function configuredRemarksMode(key: "remarks" | "remarksDefault", fallback: RemarksMode): RemarksMode {
  const raw = vscode.workspace.getConfiguration("vice").get<string>(key, fallback);
  return isRemarksMode(raw) ? raw : fallback;
}

/** Re-render remark decorations for a source document from all of its panes. */
function refreshRemarks(sourceUri: vscode.Uri): void {
  if (!decorations) {
    return;
  }
  const panes = panesBySourceUri.get(sourceUri.toString()) ?? [];
  const srcEditor = vscode.window.visibleTextEditors.find(
    (e) => e.document.uri.toString() === sourceUri.toString(),
  );
  decorations.applyRemarks(
    srcEditor,
    computeRemarkDecorations(
      panes.map((p) => p.lastResult),
      remarksMode,
    ),
  );
}

/** Fetch and render source-side cost heatmap decorations for a source document. */
async function refreshSourceHeat(sourceUri: vscode.Uri, fetchFresh = true): Promise<void> {
  if (!decorations) {
    return;
  }
  const key = sourceUri.toString();
  const seq = (sourceCostSeqByUri.get(key) ?? 0) + 1;
  sourceCostSeqByUri.set(key, seq);
  const findSrcEditor = () =>
    vscode.window.visibleTextEditors.find((e) => e.document.uri.toString() === key);
  if (!showSourceHeat) {
    lastSourceCostByUri.delete(key);
    decorations.applySourceHeat(findSrcEditor(), []);
    return;
  }
  const panes = panesBySourceUri.get(key) ?? [];
  const okPane = panes.find((p) => p.lastResult?.ok);
  if (!okPane) {
    lastSourceCostByUri.delete(key);
    decorations.applySourceHeat(findSrcEditor(), []);
    return;
  }
  let report = lastSourceCostByUri.get(key);
  if (fetchFresh || !report) {
    try {
      const fresh = await getOrCreateRpc().request<SourceCostReport>("source_cost", {
        pane_id: okPane.paneId,
        file_id: 0,
      });
      if (
        !showSourceHeat ||
        !panesBySourceUri.has(key) ||
        sourceCostSeqByUri.get(key) !== seq
      ) {
        return;
      }
      report = fresh;
      lastSourceCostByUri.set(key, report);
    } catch {
      if (sourceCostSeqByUri.get(key) === seq) {
        lastSourceCostByUri.delete(key);
        decorations.applySourceHeat(findSrcEditor(), []);
      }
      return;
    }
  }
  if (!showSourceHeat || !panesBySourceUri.has(key) || sourceCostSeqByUri.get(key) !== seq) {
    return;
  }
  decorations.applySourceHeat(findSrcEditor(), computeSourceHeatDecorations(report));
}

function createRpcClient(): ViceRpcClient {
  const cfg = vscode.workspace.getConfiguration("vice");
  const pythonPath = resolveGlobalPythonPath(cfg.inspect<string>("pythonPath"));
  if (pythonPath) {
    return new ViceRpcClient({ command: pythonPath, args: ["-m", "vice_core", "serve"] });
  }
  return new ViceRpcClient({ command: "vice", args: ["serve"] });
}

function getOrCreateRpc(): ViceRpcClient {
  if (!rpcClient) {
    rpcClient = createRpcClient();
  }
  return rpcClient;
}

function buildAsmUri(sourceUri: vscode.Uri, paneId: string, compilerId: string): vscode.Uri {
  const base = path.basename(sourceUri.fsPath || "untitled");
  return vscode.Uri.parse(`${VICE_SCHEME}://output/${encodeURIComponent(paneId)}/${encodeURIComponent(base)}.${encodeURIComponent(compilerId)}.s`);
}

function updateDiagnostics(sourceUri: vscode.Uri, result: CompilationResult): void {
  if (!diagCollection) {
    return;
  }
  const items: vscode.Diagnostic[] = [];
  for (const d of result.diagnostics) {
    const line0 = Math.max(0, (d.line ?? 1) - 1);
    const col0 = Math.max(0, (d.col ?? 1) - 1);
    const range = new vscode.Range(line0, col0, line0, col0 + 1);
    const sev =
      d.severity === "error"
        ? vscode.DiagnosticSeverity.Error
        : d.severity === "warning"
          ? vscode.DiagnosticSeverity.Warning
          : vscode.DiagnosticSeverity.Information;
    const item = new vscode.Diagnostic(range, d.message, sev);
    item.source = "vice";
    items.push(item);
  }
  diagCollection.set(sourceUri, items);
}

async function compilePane(pane: PaneState): Promise<void> {
  const doc = vscode.workspace.textDocuments.find((d) => d.uri.toString() === pane.sourceUri.toString());
  if (!doc || !contentProvider || !decorations) {
    return;
  }
  const cfg = vscode.workspace.getConfiguration("vice");
  const syntax = cfg.get<string>("syntax", "intel");
  const demangle = cfg.get<boolean>("demangle", true);
  const rpc = getOrCreateRpc();

  if (statusBar) {
    statusBar.text = `$(sync~spin) vice: ${pane.compilerId}`;
    statusBar.show();
  }

  try {
    const result = await rpc.request<CompilationResult>("compile", {
      pane_id: pane.paneId,
      source_text: doc.getText(),
      source_path: doc.isUntitled ? null : doc.fileName,
      filetype: mapLanguageIdToFiletype(doc.languageId, doc.fileName),
      compiler_id: pane.compilerId,
      extra_args: pane.extraArgs,
      syntax,
      demangle,
      buffer_tick: doc.version,
      remarks: remarksMode,
    });

    pane.lastResult = result;
    updateDiagnostics(pane.sourceUri, result);

    if (result.ok) {
      const text = result.lines.map((ln) => ln.text).join("\n");
      contentProvider.update(pane.asmUri, text || "; (empty assembly output)");
      if (codeLensProvider) {
        codeLensProvider.setResult(pane.sourceUri, result);
      }
      const srcEditor = vscode.window.visibleTextEditors.find(
        (e) => e.document.uri.toString() === pane.sourceUri.toString(),
      );
      const asmEditor = vscode.window.visibleTextEditors.find(
        (e) => e.document.uri.toString() === pane.asmUri.toString(),
      );
      decorations.applySyncHighlights(srcEditor, asmEditor, result);
      refreshRemarks(pane.sourceUri);
      void refreshSourceHeat(pane.sourceUri, true);
      if (statusBar) {
        const compId = result.compiler?.id ?? pane.compilerId;
        const insns = result.lines.filter((l) => l.kind === "instruction").length;
        statusBar.text = `$(chip) vice: ${compId} (${insns} insns)`;
      }
    } else {
      const errLines = [`; Compilation failed (${result.error_kind ?? "error"})`];
      for (const d of result.diagnostics) {
        errLines.push(`; ${d.severity}: ${d.message}`);
      }
      if (result.diagnostics.length === 0 && result.raw_stderr) {
        for (const raw of result.raw_stderr.split("\n").slice(0, 20)) {
          errLines.push(`; ${raw}`);
        }
      }
      contentProvider.update(pane.asmUri, errLines.join("\n"));
      if (statusBar) {
        statusBar.text = `$(error) vice: ${pane.compilerId} failed`;
      }
      void refreshSourceHeat(pane.sourceUri, false);
    }

    await refreshCompareDiff(pane.sourceUri);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    contentProvider.update(pane.asmUri, `; vice RPC error: ${message}`);
    if (statusBar) {
      statusBar.text = "$(warning) vice: RPC error";
    }
  }
}

async function refreshCompareDiff(sourceUri: vscode.Uri): Promise<void> {
  const panes = panesBySourceUri.get(sourceUri.toString()) ?? [];
  if (panes.length !== 2 || !decorations) {
    return;
  }
  const [left, right] = panes;
  if (!left.lastResult?.ok || !right.lastResult?.ok) {
    return;
  }
  try {
    const diff = await getOrCreateRpc().request<DiffResult>("diff", {
      left_pane: left.paneId,
      right_pane: right.paneId,
    });
    const leftEditor = vscode.window.visibleTextEditors.find(
      (e) => e.document.uri.toString() === left.asmUri.toString(),
    );
    const rightEditor = vscode.window.visibleTextEditors.find(
      (e) => e.document.uri.toString() === right.asmUri.toString(),
    );
    decorations.applyDiffCues(leftEditor, diff.left_cues);
    decorations.applyDiffCues(rightEditor, diff.right_cues);
  } catch {
    // Ignore diff errors if cache evicted
  }
}

function scheduleCompile(sourceUri: vscode.Uri): void {
  const key = sourceUri.toString();
  const panes = panesBySourceUri.get(key);
  if (!panes || panes.length === 0) {
    return;
  }
  const existing = debounceTimers.get(key);
  if (existing) {
    clearTimeout(existing);
  }
  const debounceMs = vscode.workspace.getConfiguration("vice").get<number>("debounceMs", 400);
  const timer = setTimeout(() => {
    debounceTimers.delete(key);
    for (const pane of panes) {
      void compilePane(pane);
    }
  }, Math.max(50, debounceMs));
  debounceTimers.set(key, timer);
}

async function openPane(
  sourceEditor: vscode.TextEditor,
  compilerId: string,
  extraArgs: string[],
  column: vscode.ViewColumn,
): Promise<PaneState> {
  const paneId = `vscode_pane_${paneSeq++}`;
  const asmUri = buildAsmUri(sourceEditor.document.uri, paneId, compilerId);
  const pane: PaneState = {
    paneId,
    sourceUri: sourceEditor.document.uri,
    asmUri,
    compilerId,
    extraArgs,
    lastResult: null,
  };
  panesByAsmUri.set(asmUri.toString(), pane);
  const key = sourceEditor.document.uri.toString();
  const list = panesBySourceUri.get(key) ?? [];
  list.push(pane);
  panesBySourceUri.set(key, list);

  contentProvider?.update(asmUri, `; Compiling with ${compilerId}...\n`);
  const asmDoc = await vscode.workspace.openTextDocument(asmUri);
  await vscode.window.showTextDocument(asmDoc, {
    viewColumn: column,
    preserveFocus: true,
    preview: false,
  });
  await compilePane(pane);
  return pane;
}

export function activate(context: vscode.ExtensionContext): void {
  decorations = new ViceDecorationManager();
  contentProvider = new ViceContentProvider();
  codeLensProvider = new ViceCodeLensProvider();
  diagCollection = vscode.languages.createDiagnosticCollection("vice");
  statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);

  remarksMode = configuredRemarksMode("remarks", "off");
  showSourceHeat = vscode.workspace.getConfiguration("vice").get<boolean>("showSourceHeat", false);
  const showMetrics = vscode.workspace.getConfiguration("vice").get<boolean>("showMetrics", false);
  codeLensProvider.setEnabled(showMetrics);

  const hoverProvider = new ViceHoverProvider(getOrCreateRpc(), (uri) => {
    const pane = panesByAsmUri.get(uri.toString());
    if (!pane) {
      return undefined;
    }
    return {
      compilerId: pane.lastResult?.compiler?.id ?? pane.compilerId,
      target: pane.lastResult?.compiler?.target,
    };
  });

  context.subscriptions.push(
    decorations,
    contentProvider,
    codeLensProvider,
    diagCollection,
    statusBar,
    vscode.workspace.registerTextDocumentContentProvider(VICE_SCHEME, contentProvider),
    vscode.languages.registerHoverProvider({ scheme: VICE_SCHEME }, hoverProvider),
    vscode.languages.registerCodeLensProvider({ scheme: "file" }, codeLensProvider),
    vscode.workspace.onDidChangeTextDocument((e) => scheduleCompile(e.document.uri)),
    vscode.window.onDidChangeVisibleTextEditors(() => {
      for (const [key] of panesBySourceUri) {
        const uri = vscode.Uri.parse(key);
        refreshRemarks(uri);
        void refreshSourceHeat(uri, false);
      }
    }),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("vice.remarks")) {
        remarksMode = configuredRemarksMode("remarks", "off");
        for (const [key, panes] of panesBySourceUri) {
          if (remarksMode === "off") {
            for (const pane of panes) {
              if (pane.lastResult) {
                pane.lastResult = { ...pane.lastResult, remarks: [] };
              }
            }
            refreshRemarks(vscode.Uri.parse(key));
          }
          for (const pane of panes) {
            void compilePane(pane);
          }
        }
      }
      if (e.affectsConfiguration("vice.showSourceHeat")) {
        showSourceHeat = vscode.workspace
          .getConfiguration("vice")
          .get<boolean>("showSourceHeat", false);
        for (const [key] of panesBySourceUri) {
          void refreshSourceHeat(vscode.Uri.parse(key), true);
        }
      }
    }),
    vscode.window.onDidChangeTextEditorSelection((e) => {
      if (!decorations) {
        return;
      }
      if (e.textEditor.document.uri.scheme === VICE_SCHEME) {
        const lines = e.textEditor.document.getText().split("\n");
        const pos = e.selections[0]?.active;
        if (pos) {
          const spans = findRegisterOrSsaSpans(lines, pos.line, pos.character);
          decorations.applyRegisterSpans(e.textEditor, spans);
        }
      }
    }),
    vscode.commands.registerCommand("vice.open", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor || editor.document.uri.scheme === VICE_SCHEME) {
        void vscode.window.showWarningMessage("vice: Open a source file before running Vice: Open.");
        return;
      }
      const defaultCompiler = vscode.workspace
        .getConfiguration("vice")
        .get<string>("defaultCompiler", "auto");
      await openPane(editor, defaultCompiler, [], vscode.ViewColumn.Beside);
    }),
    vscode.commands.registerCommand("vice.compare", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor || editor.document.uri.scheme === VICE_SCHEME) {
        void vscode.window.showWarningMessage("vice: Open a source file first.");
        return;
      }
      const spec = await vscode.window.showInputBox({
        prompt: "Compare two compilers/flags (e.g. `clang -O2 vs gcc -O3` or `-O0 vs -O3`)",
        value: "-O0 vs -O2",
      });
      if (!spec) {
        return;
      }
      const [leftRaw, rightRaw] = spec.split(/\s+vs\s+/i);
      if (!leftRaw || !rightRaw) {
        void vscode.window.showWarningMessage("vice: Use `<left> vs <right>` syntax.");
        return;
      }
      const parseSide = (raw: string): { compiler: string; args: string[] } => {
        const toks = raw.trim().split(/\s+/);
        if (toks[0]?.startsWith("-") || toks[0]?.startsWith("/")) {
          return { compiler: "auto", args: toks };
        }
        return { compiler: toks[0] || "auto", args: toks.slice(1) };
      };
      const left = parseSide(leftRaw);
      const right = parseSide(rightRaw);
      await openPane(editor, left.compiler, left.args, vscode.ViewColumn.Two);
      await openPane(editor, right.compiler, right.args, vscode.ViewColumn.Three);
    }),
    vscode.commands.registerCommand("vice.setFlags", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) {
        return;
      }
      const panes =
        editor.document.uri.scheme === VICE_SCHEME
          ? [panesByAsmUri.get(editor.document.uri.toString())].filter(
              (p): p is PaneState => p !== undefined,
            )
          : panesBySourceUri.get(editor.document.uri.toString()) ?? [];
      if (panes.length === 0) {
        void vscode.window.showWarningMessage("vice: No active compiler pane.");
        return;
      }
      const rawFlags = await vscode.window.showInputBox({
        prompt: "Compiler flags (space-separated, e.g. -O3 -march=native)",
        value: panes[0].extraArgs.join(" "),
      });
      if (rawFlags === undefined) {
        return;
      }
      const nextArgs = rawFlags.trim() ? rawFlags.trim().split(/\s+/) : [];
      for (const pane of panes) {
        pane.extraArgs = nextArgs;
        await compilePane(pane);
      }
    }),
    vscode.commands.registerCommand("vice.trustConfig", async () => {
      const picked = await vscode.window.showOpenDialog({
        canSelectMany: false,
        openLabel: "Trust with vice",
        filters: { "vice / compile DB": ["toml", "json"] },
      });
      if (!picked || picked.length === 0) {
        return;
      }
      try {
        await getOrCreateRpc().request("trust", { path: picked[0].fsPath });
        void vscode.window.showInformationMessage(`vice: Trusted ${path.basename(picked[0].fsPath)}`);
      } catch (err) {
        void vscode.window.showErrorMessage(
          `vice: Trust failed: ${err instanceof Error ? err.message : String(err)}`,
        );
      }
    }),
    vscode.commands.registerCommand("vice.toggleMetrics", () => {
      if (!codeLensProvider) {
        return;
      }
      const next = !codeLensProvider.isEnabled();
      codeLensProvider.setEnabled(next);
      void vscode.window.showInformationMessage(
        `vice: Instruction count CodeLens ${next ? "enabled" : "disabled"}.`,
      );
    }),
    vscode.commands.registerCommand("vice.toggleRemarks", async (mode?: unknown) => {
      // Optional programmatic argument (e.g. executeCommand("vice.toggleRemarks", "all")).
      remarksMode = isRemarksMode(mode)
        ? mode
        : nextRemarksMode(remarksMode, configuredRemarksMode("remarksDefault", "missed"));
      void vscode.window.showInformationMessage(
        `vice: Optimization remarks ${remarksMode === "off" ? "disabled" : remarksMode}.`,
      );
      for (const [key, panes] of panesBySourceUri) {
        if (remarksMode === "off") {
          for (const pane of panes) {
            if (pane.lastResult) {
              pane.lastResult = { ...pane.lastResult, remarks: [] };
            }
          }
          refreshRemarks(vscode.Uri.parse(key));
        }
        for (const pane of panes) {
          await compilePane(pane);
        }
      }
    }),
    vscode.commands.registerCommand("vice.toggleSourceHeat", async () => {
      showSourceHeat = !showSourceHeat;
      void vscode.window.showInformationMessage(
        `vice: Source cost heatmap ${showSourceHeat ? "enabled" : "disabled"}.`,
      );
      for (const [key] of panesBySourceUri) {
        await refreshSourceHeat(vscode.Uri.parse(key), true);
      }
    }),
    vscode.commands.registerCommand("vice.close", () => {
      for (const editor of vscode.window.visibleTextEditors) {
        decorations?.clearEditor(editor);
      }
      panesByAsmUri.clear();
      panesBySourceUri.clear();
      lastSourceCostByUri.clear();
      sourceCostSeqByUri.clear();
      diagCollection?.clear();
      statusBar?.hide();
    }),
  );
}

export async function deactivate(): Promise<void> {
  for (const timer of debounceTimers.values()) {
    clearTimeout(timer);
  }
  debounceTimers.clear();
  if (rpcClient) {
    await rpcClient.shutdown();
    rpcClient = null;
  }
}
