"use strict";

const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");

// Schema v1.x CompilationResult golden fixture shared with the Python/Vim tests.
const COMPILE_FIXTURE = path.join(
  __dirname, "..", "..", "..", "tests", "fixtures", "remarks", "compile_result_loops.json",
);
const MODE_KINDS = {
  off: [],
  missed: ["missed"],
  passed: ["passed"],
  analysis: ["analysis"],
  all: ["missed", "passed", "analysis"],
};

function fakeCompile(req) {
  const result = JSON.parse(fs.readFileSync(COMPILE_FIXTURE, "utf8"));
  const kinds = MODE_KINDS[(req.params && req.params.remarks) || "off"] || [];
  result.request_id = req.id;
  result.buffer_tick = req.params ? req.params.buffer_tick : null;
  result.remarks = (result.remarks || []).filter((r) => kinds.includes(r.kind));
  return result;
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", (line) => {
  if (!line.trim()) {
    return;
  }
  const req = JSON.parse(line);
  if (req.method === "ping") {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { pong: true } }) + "\n");
  } else if (req.method === "echo") {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: req.params }) + "\n");
  } else if (req.method === "compile") {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: fakeCompile(req) }) + "\n");
  } else if (req.method === "shutdown") {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { ok: true } }) + "\n");
    process.exit(0);
  } else {
    process.stdout.write(
      JSON.stringify({
        jsonrpc: "2.0",
        id: req.id,
        error: { code: -32601, message: "Unknown method" },
      }) + "\n",
    );
  }
});
