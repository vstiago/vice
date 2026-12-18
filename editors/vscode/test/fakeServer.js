"use strict";

const readline = require("node:readline");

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
