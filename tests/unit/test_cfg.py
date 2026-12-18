"""Unit tests for the pure CFG jump-arrow layout engine."""

from __future__ import annotations

from vice_core.cfg import compute_cfg_layout


def test_cfg_layout_x86_forward_and_backward_loop() -> None:
    lines = [
        "sum(int const*, int):",
        "  test esi, esi",
        "  jle .LBB0_3",
        "  xor eax, eax",
        ".LBB0_2:",
        "  add eax, dword ptr [rdi]",
        "  add rdi, 4",
        "  dec esi",
        "  jne .LBB0_2",
        "  ret",
        ".LBB0_3:",
        "  xor eax, eax",
        "  ret",
    ]
    layout = compute_cfg_layout(lines)
    assert len(layout.edges) == 2
    assert layout.lanes == 2

    # Inner backward loop (.LBB0_2, lines 5..9) gets lane 0; outer forward jump (3..11) gets lane 1.
    by_label = {e.label: e for e in layout.edges}
    assert by_label[".LBB0_2"].kind == "backward"
    assert by_label[".LBB0_2"].lane == 0
    assert by_label[".LBB0_3"].kind == "conditional"
    assert by_label[".LBB0_3"].lane == 1

    # Targets end with `► `, all gutter strings have uniform width.
    assert layout.gutter[5].endswith("► ")
    assert layout.gutter[11].endswith("► ")
    widths = {len(v) for v in layout.gutter.values()}
    assert len(widths) == 1


def test_cfg_layout_arm64_ptx_and_riscv() -> None:
    # ARM64 cbz + b.ne
    arm_lines = [
        "foo:",
        "  cbz w0, .LBB0_2",
        "  sub w0, w0, #1",
        "  b.ne .LBB0_2",
        ".LBB0_2:",
        "  ret",
    ]
    arm = compute_cfg_layout(arm_lines)
    assert len(arm.edges) == 2
    assert arm.edges[0].dst_line == 5

    # PTX predicated bra
    ptx_lines = [
        "_Z5saxpyifPKfPf:",
        "  @%p1 bra $L__BB0_2;",
        "  fma.rn.f32 %f4, %f2, %f1, %f3;",
        "$L__BB0_2:",
        "  ret;",
    ]
    ptx = compute_cfg_layout(ptx_lines)
    assert len(ptx.edges) == 1
    assert ptx.edges[0].kind == "conditional"
    assert ptx.edges[0].src_line == 2
    assert ptx.edges[0].dst_line == 4

    # RISC-V bne
    rv_lines = [
        "bar:",
        "  bne a0, zero, .L1",
        "  mv a0, zero",
        ".L1:",
        "  ret",
    ]
    rv = compute_cfg_layout(rv_lines)
    assert len(rv.edges) == 1
    assert rv.edges[0].dst_line == 4


def test_cfg_layout_isolates_function_scopes_and_handles_empty() -> None:
    assert compute_cfg_layout([]).lanes == 0
    lines = [
        "f1:",
        "  jmp .L1",
        ".L1:",
        "  ret",
        "f2:",
        "  jmp .L1",
        ".L1:",
        "  ret",
    ]
    layout = compute_cfg_layout(lines)
    assert len(layout.edges) == 2
    assert layout.edges[0].src_line == 2 and layout.edges[0].dst_line == 3
    assert layout.edges[1].src_line == 6 and layout.edges[1].dst_line == 7
    assert layout.lanes == 1
    assert layout.to_dict()["lanes"] == 1


def test_parse_llvm_mca_metrics_and_heat_tiers() -> None:
    from vice_core.parsers.llvm_mca import parse_llvm_mca_metrics

    report = (
        "Iterations:        100\n"
        "Instructions:      300\n"
        "\n"
        "Instruction Info:\n"
        "[1]: #uOps\n"
        "[2]: Latency\n"
        "[3]: RThroughput\n"
        "[4]: MayLoad\n"
        "[5]: MayStore\n"
        "[6]: HasSideEffects (U)\n"
        "\n"
        "[1]    [2]    [3]    [4]    [5]    [6]    Instructions:\n"
        " 1      1     0.25                        add    eax, edi\n"
        " 1      3     1.00                        imul   eax, esi\n"
        " 1     14     3.00                        idiv   ecx\n"
        "\n"
        "Resources:\n"
        "[0]   - Port0\n"
    )
    metrics = parse_llvm_mca_metrics(report)
    assert len(metrics) == 3
    assert metrics[0].heat == "cool"
    assert metrics[0].latency == 1
    assert metrics[0].badge == "[1c · 0.25 RT]"
    assert metrics[1].heat == "warm"
    assert metrics[1].latency == 3
    assert metrics[2].heat == "hot"
    assert metrics[2].latency == 14
    assert metrics[2].rthroughput == 3.0


def test_rpc_cfg_layout_and_mca_heatmap() -> None:
    import io
    import json

    from vice_core.rpc import RpcServer

    srv = RpcServer()

    # cfg_layout RPC
    out = io.BytesIO()
    req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "cfg_layout",
                "params": {"lines": ["f:", "  jne .L1", "  ret", ".L1:", "  ret"]},
            }
        ).encode("utf-8")
        + b"\n"
    )
    srv.handle_line(req, out)
    resp = json.loads(out.getvalue().decode("utf-8"))
    assert resp["id"] == 11
    assert resp["result"]["lanes"] == 1
    assert len(resp["result"]["edges"]) == 1

    # mca_heatmap RPC
    out2 = io.BytesIO()
    req2 = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "mca_heatmap",
                "params": {
                    "lines": [
                        "Instruction Info:",
                        " 1      1     0.25                        add eax, edi",
                        " 1      8     2.00                        div ecx",
                    ]
                },
            }
        ).encode("utf-8")
        + b"\n"
    )
    srv.handle_line(req2, out2)
    resp2 = json.loads(out2.getvalue().decode("utf-8"))
    assert resp2["id"] == 12
    assert resp2["result"]["ok"] is True
    assert resp2["result"]["count"] == 2
    assert resp2["result"]["metrics"][1]["heat"] == "hot"
