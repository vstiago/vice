/**
 * Persistent NDJSON JSON-RPC 2.0 stdio client for `vice serve`.
 * Never uses shell=true; frames requests/responses on UTF-8 `\n` boundaries.
 */

import { ChildProcessWithoutNullStreams, spawn } from "node:child_process";

export interface RpcError {
  code: number;
  message: string;
  data?: unknown;
}

interface PendingRequest {
  resolve: (value: unknown) => void;
  reject: (err: Error) => void;
  timer?: NodeJS.Timeout;
}

export interface RpcClientOptions {
  /** Executable to spawn (default: `vice`, or python interpreter with `args: ["-m", "vice_core", "serve"]`). */
  command: string;
  args: string[];
  cwd?: string;
  env?: NodeJS.ProcessEnv;
  requestTimeoutMs?: number;
}

export class ViceRpcClient {
  private readonly opts: RpcClientOptions;
  private proc: ChildProcessWithoutNullStreams | null = null;
  private nextId = 1;
  private buffer = "";
  private readonly pending = new Map<number, PendingRequest>();
  private disposed = false;

  constructor(opts: RpcClientOptions) {
    this.opts = opts;
  }

  public isRunning(): boolean {
    return this.proc !== null && this.proc.exitCode === null && !this.proc.killed;
  }

  public start(): void {
    if (this.isRunning() || this.disposed) {
      return;
    }
    const child = spawn(this.opts.command, this.opts.args, {
      cwd: this.opts.cwd,
      env: this.opts.env ?? process.env,
      shell: false,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    });
    this.proc = child;
    this.buffer = "";

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => this.onStdoutChunk(chunk));
    child.on("error", (err: Error) => this.rejectAll(new Error(`vice serve spawn error: ${err.message}`)));
    child.on("exit", (code: number | null, signal: NodeJS.Signals | null) => {
      if (this.proc === child) {
        this.proc = null;
      }
      this.rejectAll(
        new Error(`vice serve exited unexpectedly (code=${String(code)}, signal=${String(signal)})`),
      );
    });
  }

  public async request<T = unknown>(
    method: string,
    params: Record<string, unknown> = {},
    timeoutMs?: number,
  ): Promise<T> {
    if (this.disposed) {
      throw new Error("ViceRpcClient has been disposed");
    }
    if (!this.isRunning()) {
      this.start();
    }
    const child = this.proc;
    if (!child || !child.stdin.writable) {
      throw new Error("vice serve process is not writable");
    }

    const id = this.nextId++;
    const payload = JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n";
    const effectiveTimeout = timeoutMs ?? this.opts.requestTimeoutMs ?? 15_000;

    return new Promise<T>((resolve, reject) => {
      const entry: PendingRequest = {
        resolve: (val) => resolve(val as T),
        reject,
      };
      if (effectiveTimeout > 0) {
        entry.timer = setTimeout(() => {
          this.pending.delete(id);
          reject(new Error(`RPC timeout after ${effectiveTimeout}ms for method '${method}'`));
        }, effectiveTimeout);
      }
      this.pending.set(id, entry);
      child.stdin.write(payload, "utf8", (err) => {
        if (err) {
          this.pending.delete(id);
          if (entry.timer) {
            clearTimeout(entry.timer);
          }
          reject(err);
        }
      });
    });
  }

  public async shutdown(): Promise<void> {
    this.disposed = true;
    const child = this.proc;
    if (!child || child.exitCode !== null) {
      this.proc = null;
      this.rejectAll(new Error("ViceRpcClient shut down"));
      return;
    }
    try {
      const payload = JSON.stringify({ jsonrpc: "2.0", id: this.nextId++, method: "shutdown", params: {} }) + "\n";
      child.stdin.write(payload, "utf8");
      child.stdin.end();
    } catch {
      // Ignore write errors during shutdown
    }
    await new Promise<void>((resolve) => {
      const killTimer = setTimeout(() => {
        try {
          child.kill();
        } catch {
          // ignore
        }
        resolve();
      }, 1500);
      child.once("exit", () => {
        clearTimeout(killTimer);
        resolve();
      });
    });
    this.proc = null;
    this.rejectAll(new Error("ViceRpcClient shut down"));
  }

  private onStdoutChunk(chunk: string): void {
    this.buffer += chunk;
    let nlIdx = this.buffer.indexOf("\n");
    while (nlIdx !== -1) {
      const rawLine = this.buffer.slice(0, nlIdx).trim();
      this.buffer = this.buffer.slice(nlIdx + 1);
      if (rawLine.length > 0) {
        this.handleResponseLine(rawLine);
      }
      nlIdx = this.buffer.indexOf("\n");
    }
  }

  private handleResponseLine(rawLine: string): void {
    let msg: { id?: number; result?: unknown; error?: RpcError };
    try {
      msg = JSON.parse(rawLine) as { id?: number; result?: unknown; error?: RpcError };
    } catch {
      return;
    }
    if (typeof msg.id !== "number") {
      return;
    }
    const entry = this.pending.get(msg.id);
    if (!entry) {
      return;
    }
    this.pending.delete(msg.id);
    if (entry.timer) {
      clearTimeout(entry.timer);
    }
    if (msg.error) {
      entry.reject(new Error(`RPC error (${msg.error.code}): ${msg.error.message}`));
    } else {
      entry.resolve(msg.result);
    }
  }

  private rejectAll(err: Error): void {
    for (const [id, entry] of this.pending.entries()) {
      if (entry.timer) {
        clearTimeout(entry.timer);
      }
      this.pending.delete(id);
      entry.reject(err);
    }
  }
}
