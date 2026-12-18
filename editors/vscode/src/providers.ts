/**
 * VS Code providers backed by vice-core:
 * - `vice://` TextDocumentContentProvider
 * - Offline opcode HoverProvider (`explain_opcode` RPC)
 * - Source-line `[N insns]` CodeLensProvider
 */

import * as vscode from "vscode";
import {
  CompilationResult,
  ExplainOpcodeResult,
  computeInstructionCounts,
} from "./protocol";
import { ViceRpcClient } from "./rpcClient";

export const VICE_SCHEME = "vice";

export class ViceContentProvider implements vscode.TextDocumentContentProvider {
  private readonly onDidChangeEmitter = new vscode.EventEmitter<vscode.Uri>();
  public readonly onDidChange = this.onDidChangeEmitter.event;
  private readonly contents = new Map<string, string>();

  public update(uri: vscode.Uri, content: string): void {
    this.contents.set(uri.toString(), content);
    this.onDidChangeEmitter.fire(uri);
  }

  public delete(uri: vscode.Uri): void {
    this.contents.delete(uri.toString());
  }

  public provideTextDocumentContent(uri: vscode.Uri): string {
    return this.contents.get(uri.toString()) ?? "; Compiling with vice...\n";
  }

  public dispose(): void {
    this.onDidChangeEmitter.dispose();
  }
}

export class ViceHoverProvider implements vscode.HoverProvider {
  constructor(
    private readonly rpc: ViceRpcClient,
    private readonly getPaneMeta: (uri: vscode.Uri) => { compilerId?: string; target?: string } | undefined,
  ) {}

  public async provideHover(
    document: vscode.TextDocument,
    position: vscode.Position,
  ): Promise<vscode.Hover | null> {
    if (document.uri.scheme !== VICE_SCHEME) {
      return null;
    }
    const lineText = document.lineAt(position.line).text.trim();
    if (!lineText) {
      return null;
    }
    const meta = this.getPaneMeta(document.uri);
    try {
      const res = await this.rpc.request<ExplainOpcodeResult>(
        "explain_opcode",
        {
          line: lineText,
          compiler_id: meta?.compilerId,
          target: meta?.target,
        },
        3000,
      );
      if (!res.found) {
        return null;
      }
      const md = new vscode.MarkdownString();
      md.appendMarkdown(`**\`${res.mnemonic ?? ""}\`** *(${res.arch ?? ""} / ${res.category ?? ""})*\n\n`);
      if (res.summary) {
        md.appendMarkdown(`${res.summary}\n\n`);
      }
      if (res.details) {
        md.appendMarkdown(`${res.details}\n\n`);
      }
      if (res.effect) {
        md.appendCodeblock(res.effect, "text");
      }
      return new vscode.Hover(md);
    } catch {
      return null;
    }
  }
}

export class ViceCodeLensProvider implements vscode.CodeLensProvider {
  private readonly onDidChangeEmitter = new vscode.EventEmitter<void>();
  public readonly onDidChangeCodeLenses = this.onDidChangeEmitter.event;
  private enabled = false;
  private readonly resultsBySource = new Map<string, CompilationResult>();

  public setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    this.onDidChangeEmitter.fire();
  }

  public isEnabled(): boolean {
    return this.enabled;
  }

  public setResult(sourceUri: vscode.Uri, result: CompilationResult | null): void {
    if (result && result.ok) {
      this.resultsBySource.set(sourceUri.toString(), result);
    } else {
      this.resultsBySource.delete(sourceUri.toString());
    }
    this.onDidChangeEmitter.fire();
  }

  public provideCodeLenses(document: vscode.TextDocument): vscode.CodeLens[] {
    if (!this.enabled) {
      return [];
    }
    const result = this.resultsBySource.get(document.uri.toString());
    if (!result) {
      return [];
    }
    const counts = computeInstructionCounts(result);
    const lenses: vscode.CodeLens[] = [];
    for (const [line1, count] of counts.entries()) {
      if (line1 < 1 || line1 > document.lineCount) {
        continue;
      }
      const range = new vscode.Range(line1 - 1, 0, line1 - 1, 0);
      const label = count === 1 ? "[1 insn]" : `[${count} insns]`;
      lenses.push(
        new vscode.CodeLens(range, {
          title: label,
          command: "",
        }),
      );
    }
    return lenses;
  }

  public dispose(): void {
    this.onDidChangeEmitter.dispose();
  }
}
