"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const { ViceRpcClient } = require("../dist/rpcClient");
const {
  mapLanguageIdToFiletype,
  computeInstructionCounts,
  computeRemarkDecorations,
  findRegisterOrSsaSpans,
  nextRemarksMode,
} = require("../dist/protocol");

const FAKE_SERVER_SCRIPT = path.join(__dirname, "fakeServer.js");

test("ViceRpcClient handles ping, concurrent requests, RPC errors, and clean shutdown", async () => {
  const client = new ViceRpcClient({
    command: process.execPath,
    args: [FAKE_SERVER_SCRIPT],
    requestTimeoutMs: 5000,
  });

  try {
    const [pong, echo] = await Promise.all([
      client.request("ping"),
      client.request("echo", { value: 42 }),
    ]);
    assert.deepEqual(pong, { pong: true });
    assert.deepEqual(echo, { value: 42 });

    await assert.rejects(
      () => client.request("fail_me"),
      /RPC error \(-32601\): Unknown method/,
    );
  } finally {
    await client.shutdown();
  }
  assert.equal(client.isRunning(), false);
});

test("protocol helpers map filetypes, count instructions, and highlight register families / SSA", () => {
  assert.equal(mapLanguageIdToFiletype("cuda-cpp", "kernel.cu"), "cuda");
  assert.equal(mapLanguageIdToFiletype("plaintext", "matmul.mlir"), "mlir");
  assert.equal(mapLanguageIdToFiletype("rust", "lib.rs"), "rust");

  const counts = computeInstructionCounts({
    schema_version: "1.0",
    ok: true,
    files: ["a.cpp"],
    lines: [
      { asm_line: 1, text: "f:", kind: "label", source_file_id: 0, source_line: 1 },
      { asm_line: 2, text: "  mov eax, edi", kind: "instruction", source_file_id: 0, source_line: 2 },
      { asm_line: 3, text: "  imul eax, eax", kind: "instruction", source_file_id: 0, source_line: 2 },
      { asm_line: 4, text: "  ret", kind: "instruction", source_file_id: 0, source_line: 3 },
      { asm_line: 5, text: "  nop", kind: "instruction", source_file_id: 1, source_line: 9 },
    ],
    mappings: { source_to_asm: {}, asm_to_source: {} },
    diagnostics: [],
    raw_stderr: "",
  });
  assert.equal(counts.get(2), 2);
  assert.equal(counts.get(3), 1);
  assert.equal(counts.get(9), undefined);

  // Register family matching: cursor on `eax` matches `rax` and `eax`
  const asm = ["  mov rax, rdi", "  add eax, 1", "  ret"];
  const regSpans = findRegisterOrSsaSpans(asm, 1, 7);
  assert.equal(regSpans.length, 2);
  assert.equal(regSpans[0].line, 0);
  assert.equal(regSpans[1].line, 1);

  // LLVM/MLIR SSA matching: cursor on `%0` matches `%0`
  const ir = ["  %0 = add i32 %a, 1", "  ret i32 %0"];
  const ssaSpans = findRegisterOrSsaSpans(ir, 0, 3);
  assert.equal(ssaSpans.length, 2);
});

test("remark decorations map mocked `vice serve` compile results onto source lines", async () => {
  const client = new ViceRpcClient({
    command: process.execPath,
    args: [FAKE_SERVER_SCRIPT],
    requestTimeoutMs: 5000,
  });
  try {
    const params = { pane_id: "p1", source_text: "int x;\n", compiler_id: "clang", buffer_tick: 3 };
    const missed = await client.request("compile", { ...params, remarks: "missed" });
    assert.ok(missed.remarks.length > 0);
    assert.ok(missed.remarks.every((r) => r.kind === "missed"));

    const decs = computeRemarkDecorations([missed], "missed");
    assert.deepEqual(
      decs.map((d) => [d.line, d.kind]),
      [
        [2, "missed"],
        [4, "missed"],
        [7, "missed"],
      ],
    );
    assert.equal(decs[1].label, "[missed] loop-vectorize: loop not vectorized");
    assert.ok(decs[1].hover[0].endsWith("(in sum)"));
    assert.equal(decs[2].count, 2);
    assert.match(decs[2].label, /\(\+1\)$/);

    // "all": missed outranks passed/analysis on the same line; analysis-only lines stay analysis.
    const all = await client.request("compile", { ...params, remarks: "all" });
    const allDecs = computeRemarkDecorations([all], "all");
    const byLine = new Map(allDecs.map((d) => [d.line, d]));
    assert.equal(byLine.get(4).kind, "missed");
    assert.equal(byLine.get(5).kind, "analysis");
    assert.ok(byLine.get(4).count > 1);
    // Client-side mode filter and "off" produce no foreign kinds.
    assert.ok(computeRemarkDecorations([all], "passed").every((d) => d.kind === "passed"));
    assert.deepEqual(computeRemarkDecorations([all], "off"), []);
    // Remarks without a primary-file location are never anchored.
    assert.deepEqual(
      computeRemarkDecorations(
        [{ ...all, remarks: [{ kind: "missed", pass_name: "x", message: "m", file_id: null, line: null }] }],
        "all",
      ),
      [],
    );
    // Long labels are truncated.
    const narrow = computeRemarkDecorations([missed], "missed", 12);
    assert.equal(narrow[1].label, "[missed] lo…");

    const off = await client.request("compile", { ...params, remarks: "off" });
    assert.deepEqual(off.remarks, []);
  } finally {
    await client.shutdown();
  }

  assert.equal(nextRemarksMode("off"), "missed");
  assert.equal(nextRemarksMode("off", "all"), "all");
  assert.equal(nextRemarksMode("all"), "off");
});

test("source heat decorations map mocked `vice serve` source_cost results onto primary lines", async () => {
  const { computeSourceHeatDecorations } = require("../dist/protocol");
  const client = new ViceRpcClient({
    command: process.execPath,
    args: [FAKE_SERVER_SCRIPT],
    requestTimeoutMs: 5000,
  });
  try {
    const report = await client.request("source_cost", { pane_id: "p1", file_id: 0 });
    const decs = computeSourceHeatDecorations(report);
    assert.deepEqual(
      decs.map((d) => [d.line, d.heat, d.badge]),
      [
        [2, "cool", "[1 insn · 4B · 1c]"],
        [4, "hot", "[6 insns · 16B · 9c · +2 inl]"],
      ],
    );
    assert.match(decs[1].hover, /2 inlined/);
    assert.deepEqual(computeSourceHeatDecorations(null), []);
    assert.deepEqual(computeSourceHeatDecorations({ ok: false, lines: [], total_instructions: 0 }), []);
  } finally {
    await client.shutdown();
  }
});

test("vice.pythonPath is restricted to application scope and untrustedWorkspaces", () => {
  const { resolveGlobalPythonPath } = require("../dist/protocol");
  const pkg = require("../package.json");

  assert.equal(
    pkg.contributes.configuration.properties["vice.pythonPath"].scope,
    "application",
  );
  assert.equal(pkg.capabilities.untrustedWorkspaces.supported, "limited");
  assert.ok(
    pkg.capabilities.untrustedWorkspaces.restrictedConfigurations.includes("vice.pythonPath"),
  );

  assert.equal(
    resolveGlobalPythonPath({
      globalValue: "  /usr/bin/python3  ",
      workspaceValue: "/workspace/bin/python",
    }),
    "/usr/bin/python3",
  );
  assert.equal(
    resolveGlobalPythonPath({
      workspaceValue: "/workspace/bin/python",
      workspaceFolderValue: "/folder/bin/python",
      defaultValue: "python3",
    }),
    "",
  );
  assert.equal(resolveGlobalPythonPath({ globalValue: "   " }), "");
  assert.equal(resolveGlobalPythonPath(undefined), "");
  assert.equal(resolveGlobalPythonPath(null), "");
});
