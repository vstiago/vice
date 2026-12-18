"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const { ViceRpcClient } = require("../dist/rpcClient");
const {
  mapLanguageIdToFiletype,
  computeInstructionCounts,
  findRegisterOrSsaSpans,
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
