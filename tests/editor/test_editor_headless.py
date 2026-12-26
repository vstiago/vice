"""Headless integration tests verifying vice in BOTH Neovim and classic Vim."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SAMPLE_CPP = REPO_ROOT / "tests/fixtures/sources/math_cpp.cpp"
SAMPLE_PY = REPO_ROOT / "tests/fixtures/python/math_py.py"
SAMPLE_SQL = REPO_ROOT / "tests/fixtures/sql/orders.sql"
FAKE_WORKER = Path(__file__).resolve().parent / "fake_worker.py"


# Every test here drives a real Vim/Neovim binary.
pytestmark = pytest.mark.integration

# CI editor-matrix cells install exactly one editor (rhysd/action-setup-vim) and
# export VICE_TEST_EDITOR=vim|nvim (+ VICE_TEST_EDITOR_EXE=<path>). The other
# editor's parametrization is then skipped and a missing target editor FAILS.
_MATRIX_EDITOR = os.environ.get("VICE_TEST_EDITOR", "").strip()
_MATRIX_EDITOR_EXE = os.environ.get("VICE_TEST_EDITOR_EXE", "").strip()


@pytest.fixture(autouse=True)
def _editor_matrix_cell(request: pytest.FixtureRequest) -> None:
    callspec = getattr(request.node, "callspec", None)
    editor = callspec.params.get("editor") if callspec is not None else None
    if not _MATRIX_EDITOR or editor is None:
        return
    if editor != _MATRIX_EDITOR:
        pytest.skip(f"editor matrix cell targets {_MATRIX_EDITOR}")
    if _find_editor(editor) is None:
        pytest.fail(f"VICE_TEST_EDITOR={editor} but no {editor} executable was found")


def _find_editor(name: str) -> str | None:
    if name == _MATRIX_EDITOR and _MATRIX_EDITOR_EXE:
        return _MATRIX_EDITOR_EXE if Path(_MATRIX_EDITOR_EXE).is_file() else None
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32":
        candidates = {
            "nvim": [Path(r"C:\Program Files\Neovim\bin\nvim.exe")],
            "vim": [
                Path.home() / r"AppData\Local\Programs\Vim\vim.exe",
                Path(r"C:\Program Files\Vim\vim92\vim.exe"),
            ],
        }
        for cand in candidates.get(name, []):
            if cand.is_file():
                return str(cand)
    return None


def _run_editor_script(
    editor: str,
    script_path: Path,
    out_json: Path,
    *,
    source_file: Path = SAMPLE_CPP,
    extra_env: dict[str, str] | None = None,
) -> dict[str, object]:
    if _MATRIX_EDITOR and editor != _MATRIX_EDITOR:
        pytest.skip(f"editor matrix cell targets {_MATRIX_EDITOR}")
    exe = _find_editor(editor)
    if exe is None:
        pytest.skip(f"{editor} is not installed on this machine")

    env = dict(os.environ)
    env["VICE_TEST_REPO"] = str(REPO_ROOT)
    env["VICE_TEST_SRC"] = str(source_file)
    env["VICE_TEST_OUT"] = str(out_json)
    env["VICE_TEST_PYTHON"] = sys.executable
    env["VICE_TEST_FAKE_WORKER"] = str(FAKE_WORKER)
    if extra_env:
        env.update(extra_env)

    if editor == "nvim":
        cmd = [exe, "--headless", "-u", "NONE", "-i", "NONE", "-S", str(script_path)]
    else:
        cmd = [exe, "-Nu", "NONE", "-i", "NONE", "--not-a-term", "-S", str(script_path)]

    proc = subprocess.run(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30.0,
    )
    assert out_json.is_file(), (
        f"{editor} failed to produce result JSON (exit={proc.returncode})\n"
        f"STDOUT:\n{proc.stdout.decode('utf-8', errors='replace')}\n"
        f"STDERR:\n{proc.stderr.decode('utf-8', errors='replace')}"
    )
    return dict(json.loads(out_json.read_text(encoding="utf-8")))


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_bootstrap_rpc_and_multipane_lifecycle(
    editor: str,
    tmp_path: Path,
) -> None:
    out_json = tmp_path / f"{editor}_result.json"
    script_path = tmp_path / f"run_{editor}.vim"

    # Shared portable Vimscript test harness executed inside both Vim and Neovim!
    script_path.write_text(
        r"""
set nocompatible
set nomore
let s:repo = $VICE_TEST_REPO
let &runtimepath = s:repo . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 25000

runtime plugin/vice.vim

let s:res = {
      \ 'editor': has('nvim') ? 'nvim' : 'vim',
      \ 'commands_defined': exists(':ViceOpen') == 2 && exists(':ViceClose') == 2 && exists(':ViceFlags') == 2 && exists(':ViceCheckHealth') == 2,
      \ 'engine_ok': 0,
      \ 'pong': 0,
      \ 'pong_err': v:null,
      \ 'stderr': [],
      \ 'multipane_count': 0,
      \ 'asm_line_count': 0,
      \ 'cleaned_up': 0,
      \ 'lua_setup_ok': 1,
      \ }

if has('nvim')
  lua require('vice').setup({ debounce_ms = 250, highlights_enabled = true })
  let s:res.lua_setup_ok = (g:vice_debounce_ms == 250 && g:vice_highlights_enabled == 1) ? 1 : 0
endif

let s:eng = vice#bootstrap#resolve_engine()
let s:res.engine_ok = get(s:eng, 'ok', 0)

let s:pong_done = 0
function! s:OnPong(err, res) abort
  if type(a:res) == v:t_dict && get(a:res, 'pong', 0)
    let s:res.pong = 1
  else
    let s:res.pong_err = a:err
  endif
  let s:pong_done = 1
endfunction

call vice#rpc#request('ping', {}, function('s:OnPong'))
let s:waited = 0
while !s:pong_done && s:waited < 5000
  sleep 25m
  let s:waited += 25
endwhile
let s:res.stderr = vice#rpc#last_stderr()

" Open sample C++ buffer and open 2 synchronized mirrors (-O0 and -O2).
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')

let s:p1 = vice#core#open('auto', ['-O0'])
let s:p2 = vice#core#open('auto', ['-O2'])
let s:sess = vice#core#get_session(s:src_buf)
let s:res.multipane_count = len(get(s:sess, 'mirrors', {}))

" Wait up to 15s for the first mirror to receive a CompilationResult.
let s:waited = 0
while s:waited < 15000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:p = get(s:sess.mirrors, s:p1, {})
if type(get(s:p, 'last_result', v:null)) == v:t_dict && get(s:p.last_result, 'ok', 0)
  let s:res.asm_line_count = len(getbufline(s:p.dst_bufnr, 1, '$'))
  " Exercise cursor sync & highlight toggle without errors.
  call cursor(4, 1)
  call vice#view#on_cursor_moved(s:src_buf)
  call vice#view#toggle_highlights()
  call vice#view#toggle_highlights()
endif

" Close cleanly and verify session + worker shutdown.
call vice#core#close()
call vice#core#shutdown_all()
let s:res.cleaned_up = empty(vice#core#all_sessions()) && !vice#rpc#is_running() ? 1 : 0

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json)
    assert result["commands_defined"] == 1
    assert result["lua_setup_ok"] == 1
    assert result["engine_ok"] == 1, f"engine failed: {result}"
    assert result["pong"] == 1, f"ping failed: {result}"
    assert result["multipane_count"] == 2
    assert result["cleaned_up"] == 1
    # If clang or gcc is installed on this host, verify real assembly rendered in the scratch pane!
    if (
        shutil.which("clang")
        or shutil.which("gcc")
        or Path(r"C:\Program Files\LLVM\bin\clang.exe").is_file()
    ):
        assert isinstance(result["asm_line_count"], int) and result["asm_line_count"] >= 5


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_compare_asm_and_llvm_ir(
    editor: str,
    tmp_path: Path,
    requires_tool: Callable[..., str],
) -> None:
    requires_tool("clang")

    out_json = tmp_path / f"{editor}_compare.json"
    script_path = tmp_path / f"run_compare_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 25000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')

ViceCompare clang -O2 vs llvm-ir -O1
let s:sess = vice#core#get_session(s:src_buf)
let s:mirrors = values(get(s:sess, 'mirrors', {}))

let s:waited = 0
while s:waited < 15000
  let s:ready = 1
  for s:p in s:mirrors
    if type(get(s:p, 'last_result', v:null)) != v:t_dict
      let s:ready = 0
      break
    endif
  endfor
  if s:ready && len(s:mirrors) == 2
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:fts = sort(map(copy(s:mirrors), 'getbufvar(v:val.dst_bufnr, "&filetype")'))
let s:oks = map(copy(s:mirrors), 'type(get(v:val, "last_result", v:null)) == v:t_dict && get(v:val.last_result, "ok", 0) ? 1 : 0')

let s:res = {
      \ 'mirror_count': len(s:mirrors),
      \ 'filetypes': s:fts,
      \ 'oks': s:oks,
      \ }

call vice#core#shutdown_all()
call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json)
    assert result["mirror_count"] == 2
    assert result["filetypes"] == ["asm", "llvm"]
    assert result["oks"] == [1, 1]


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_context_markdown_and_json(
    editor: str,
    tmp_path: Path,
    requires_tool: Callable[..., str],
) -> None:
    requires_tool("clang")

    out_json = tmp_path / f"{editor}_context.json"
    script_path = tmp_path / f"run_context_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 25000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')

let s:p1 = vice#core#open('clang', ['-O2'])
let s:sess = vice#core#get_session(s:src_buf)

let s:waited = 0
while s:waited < 15000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

3,5ViceContext markdown
let s:md = getreg('"')
3,5ViceContext json
let s:js = getreg('"')

let s:res = {'md': s:md, 'json_parsed': json_decode(s:js)}
call vice#core#shutdown_all()
call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json)
    md = str(result["md"])
    assert "### Source: `math_cpp.cpp` (lines 3-5)" in md
    assert "### Output: `clang`" in md
    assert "square" in md

    parsed = result["json_parsed"]
    assert isinstance(parsed, dict)
    assert parsed["schema_version"] == 1
    assert parsed["source"]["start_line"] == 3
    assert parsed["source"]["end_line"] == 5
    assert len(parsed["mirrors"]) == 1
    assert len(parsed["mirrors"][0]["lines"]) >= 2


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_python_bytecode(editor: str, tmp_path: Path) -> None:
    """Zero-external-compiler Python bytecode works live in both Neovim and Vim."""
    out_json = tmp_path / f"{editor}_pydis.json"
    script_path = tmp_path / f"run_pydis_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 15000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')

let s:p1 = vice#core#open('auto', ['-O0'])
let s:sess = vice#core#get_session(s:src_buf)

let s:waited = 0
while s:waited < 10000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:p = get(s:sess.mirrors, s:p1, {})
let s:lines = []
let s:ok = 0
if type(get(s:p, 'last_result', v:null)) == v:t_dict && get(s:p.last_result, 'ok', 0)
  let s:ok = 1
  let s:lines = getbufline(s:p.dst_bufnr, 1, '$')
endif

call vice#core#shutdown_all()
call writefile([json_encode({'ok': s:ok, 'lines': s:lines})], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_PY)
    assert result["ok"] == 1
    lines = result["lines"]
    assert isinstance(lines, list)
    joined = "\n".join(str(x) for x in lines)
    assert "<module>:" in joined
    assert "square:" in joined


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m6_ux_explain_jump_toggles_and_metrics(
    editor: str,
    tmp_path: Path,
) -> None:
    """Verify M6 interactive UX: :ViceExplain, jump_to_label, toggles & inline metrics."""
    out_json = tmp_path / f"{editor}_m6_ux.json"
    script_path = tmp_path / f"run_m6_ux_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 15000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
let s:p1 = vice#core#open('auto', ['-O0'])
let s:sess = vice#core#get_session(s:src_buf)

let s:waited = 0
while s:waited < 10000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

" 1. Exercise :ViceExplain asynchronously via RPC
let g:vice_last_hover_lines = []
ViceExplain imul
let s:waited = 0
while empty(g:vice_last_hover_lines) && s:waited < 5000
  sleep 25m
  let s:waited += 25
endwhile
let s:hover = copy(g:vice_last_hover_lines)

" 2. Exercise quick toggles
let s:next_syntax = vice#core#toggle_syntax()
let s:next_demangle = vice#core#toggle_demangle()
let s:metrics_on = vice#view#toggle_metrics()
let s:counts = vice#view#render_metrics(s:sess)

" 3. Exercise jump_to_label inside scratch mirror pane
let s:p = get(s:sess.mirrors, s:p1, {})
let s:winid = bufwinid(s:p.dst_bufnr)
let s:jumped_line = 0
if s:winid != -1
  call win_gotoid(s:winid)
  " Line 2 references `<code object square>` -> jump_to_label should land on `square:`
  call cursor(1, 1)
  let s:lines_all = getbufline('%', 1, '$')
  let s:i = 1
  while s:i <= len(s:lines_all)
    if s:lines_all[s:i - 1] =~# 'STORE_NAME.*square'
      call cursor(s:i, stridx(s:lines_all[s:i - 1], 'square') + 1)
      let s:jumped_line = vice#view#jump_to_label()
      break
    endif
    let s:i += 1
  endwhile
endif

call vice#core#shutdown_all()
call writefile([json_encode({
      \ 'hover': s:hover,
      \ 'next_syntax': s:next_syntax,
      \ 'next_demangle': s:next_demangle,
      \ 'metrics_on': s:metrics_on,
      \ 'counts': s:counts,
      \ 'jumped_line': s:jumped_line,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_PY)
    hover = result["hover"]
    assert isinstance(hover, list) and len(hover) >= 3
    assert "imul" in str(hover[0]).lower()
    assert result["next_syntax"] == "att"
    assert result["next_demangle"] == 0
    assert result["metrics_on"] == 1
    counts = result["counts"]
    assert isinstance(counts, dict) and len(counts) >= 2
    assert int(str(result["jumped_line"])) > 1


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m7_stability_and_polish(
    editor: str,
    tmp_path: Path,
) -> None:
    """Verify M7 fixes: numeric pane sort, function-only folding, background refresh, health demanglers & Visual context map."""
    out_json = tmp_path / f"{editor}_m7.json"
    script_path = tmp_path / f"run_m7_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON

runtime plugin/vice.vim

" 1. Numeric pane sort (pane_10 must come AFTER pane_9)
let s:sorted = vice#view#sorted_pane_ids({'pane_10': {}, 'pane_9': {}, 'pane_2': {}})

" 2. Function-only foldexpr (ignores .LBB0_1:, folds top-level functions & LLVM IR define)
enew!
call setline(1, ['square(int):', '  mov eax, ecx', '.LBB0_1:', '  ret', 'define i32 @f() {'])
let s:folds = [
      \ vice#view#foldexpr(1),
      \ vice#view#foldexpr(2),
      \ vice#view#foldexpr(3),
      \ vice#view#foldexpr(4),
      \ vice#view#foldexpr(5),
      \ ]

" 3. OptionSet background actually updates ViceLine1 highlight (doautocmd simulates post-VimEnter)
set background=dark
doautocmd OptionSet background
let s:dark_bg = synIDattr(hlID('ViceLine1'), 'bg#', 'gui')
set background=light
doautocmd OptionSet background
let s:light_bg = synIDattr(hlID('ViceLine1'), 'bg#', 'gui')

" 4. Health check includes demanglers dict
let s:health = vice#bootstrap#collect_health()
let s:has_demanglers = type(get(s:health, 'demanglers', v:null)) == v:t_dict ? 1 : 0

" 5. Neovim setup({ keymaps = { context = ... } }) maps both Normal and Visual modes
let s:xmap_ok = 1
if has('nvim')
  lua require('vice').setup({ keymaps = { context = '<leader>vx' } })
  let s:xmap_ok = !empty(maparg('<leader>vx', 'x')) && !empty(maparg('<leader>vx', 'n')) ? 1 : 0
endif

call writefile([json_encode({
      \ 'sorted': s:sorted,
      \ 'folds': s:folds,
      \ 'dark_bg': s:dark_bg,
      \ 'light_bg': s:light_bg,
      \ 'has_demanglers': s:has_demanglers,
      \ 'xmap_ok': s:xmap_ok,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_PY)
    assert result["sorted"] == ["pane_2", "pane_9", "pane_10"]
    assert result["folds"] == [">1", "=", "=", "=", ">1"]
    assert result["dark_bg"] != result["light_bg"]
    assert result["has_demanglers"] == 1
    assert result["xmap_ok"] == 1


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m8_snapshot_live_diff(
    editor: str,
    tmp_path: Path,
) -> None:
    """Verify :ViceSnapshot baseline pinning, live insn delta badge, diff cues & clear."""
    out_json = tmp_path / f"{editor}_m8_snapshot.json"
    script_path = tmp_path / f"run_m8_snapshot_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 15000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
let s:p1 = vice#core#open('auto', ['-O0'])
let s:sess = vice#core#get_session(s:src_buf)

let s:waited = 0
while s:waited < 10000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:p = get(s:sess.mirrors, s:p1, {})

" 1. Pin baseline snapshot
ViceSnapshot
let s:status_pinned = getbufvar(s:p.dst_bufnr, 'vice_status', '')

" 2. Edit source buffer to add extra bytecode instructions and recompile
let s:prev_req = s:p.last_request_id
call append(line('$'), ['def extra_mul(a, b):', '    return a * b + 1'])
call vice#core#compile_pane(s:src_buf, s:p1)

let s:waited = 0
while s:waited < 10000
  if type(get(s:p, 'last_result', v:null)) == v:t_dict && get(s:p.last_result, 'request_id', 0) > s:prev_req
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

" Wait for async snapshot diff cues to land (up to 3s for slower CI hosts)
let s:cue_count = 0
let s:waited = 0
while s:waited < 3000
  if has('nvim')
    let s:ns_map = nvim_get_namespaces()
    let s:diff_ns = get(s:ns_map, 'vice_diff', -1)
    if s:diff_ns >= 0
      let s:cue_count = len(nvim_buf_get_extmarks(s:p.dst_bufnr, s:diff_ns, 0, -1, {}))
    endif
  else
    let s:placed = sign_getplaced(s:p.dst_bufnr, {'group': 'vice_diff'})
    let s:cue_count = empty(s:placed) ? 0 : len(get(s:placed[0], 'signs', []))
  endif
  if s:cue_count > 0
    break
  endif
  sleep 25m
  let s:waited += 25
endwhile
let s:status_after = getbufvar(s:p.dst_bufnr, 'vice_status', '')

" 3. Clear snapshot
ViceSnapshot clear
let s:status_cleared = getbufvar(s:p.dst_bufnr, 'vice_status', '')
let s:snap_cleared = type(get(s:p, 'snapshot', v:null)) != v:t_dict ? 1 : 0

call vice#core#shutdown_all()
call writefile([json_encode({
      \ 'status_pinned': s:status_pinned,
      \ 'status_after': s:status_after,
      \ 'cue_count': s:cue_count,
      \ 'status_cleared': s:status_cleared,
      \ 'snap_cleared': s:snap_cleared,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_PY)
    assert "[snap: =]" in str(result["status_pinned"])
    assert "[snap: +" in str(result["status_after"])
    assert "insn" in str(result["status_after"])
    assert int(str(result["cue_count"])) >= 1
    assert "[snap:" not in str(result["status_cleared"])
    assert result["snap_cleared"] == 1


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m8_register_and_ssa_highlighting(
    editor: str,
    tmp_path: Path,
) -> None:
    """Verify x86-64/ARM64 register-family & LLVM SSA cursor highlighting + toggle."""
    out_json = tmp_path / f"{editor}_m8_reg_hl.json"
    script_path = tmp_path / f"run_m8_reg_hl_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON

runtime plugin/vice.vim

" 1. x86-64 Intel register family: eax <-> rax <-> al scoped to enclosing function
enew!
setlocal filetype=asm
call setline(1, [
      \ 'foo(int):',
      \ '  mov eax, ecx',
      \ '  add rax, 1',
      \ '  movzx rdx, al',
      \ '  ret',
      \ 'bar(int):',
      \ '  mov eax, 42',
      \ '  ret',
      \ ])
let s:buf = bufnr('%')
call cursor(2, 7)
let s:x86_count = vice#view#highlight_reg_under_cursor(s:buf)

" 2. ARM64 register family: w0 <-> x0
enew!
setlocal filetype=asm
call setline(1, [
      \ 'arm_fn:',
      \ '  add w0, w0, #1',
      \ '  str x0, [sp]',
      \ '  ret',
      \ ])
let s:buf2 = bufnr('%')
call cursor(2, 7)
let s:arm_count = vice#view#highlight_reg_under_cursor(s:buf2)

" 3. LLVM IR SSA value: %sum matches %sum only (not %sum2, not next function)
enew!
setlocal filetype=llvm
call setline(1, [
      \ 'define i32 @f(i32 %x) {',
      \ '  %sum = add i32 %x, 1',
      \ '  %sum2 = mul i32 %sum, 2',
      \ '  ret i32 %sum',
      \ '}',
      \ 'define i32 @g(i32 %sum) {',
      \ '  ret i32 %sum',
      \ '}',
      \ ])
let s:buf3 = bufnr('%')
call cursor(2, 4)
let s:ssa_count = vice#view#highlight_reg_under_cursor(s:buf3)

" 4. Toggle off clears highlights
let s:toggled_off = vice#view#toggle_reg_highlight()
let s:after_off = vice#view#highlight_reg_under_cursor(s:buf3)
let s:toggled_on = vice#view#toggle_reg_highlight()

call writefile([json_encode({
      \ 'x86_count': s:x86_count,
      \ 'arm_count': s:arm_count,
      \ 'ssa_count': s:ssa_count,
      \ 'toggled_off': s:toggled_off,
      \ 'after_off': s:after_off,
      \ 'toggled_on': s:toggled_on,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_PY)
    assert result["x86_count"] == 3
    assert result["arm_count"] == 3
    assert result["ssa_count"] == 3
    assert result["toggled_off"] == 0
    assert result["after_off"] == 0
    assert result["toggled_on"] == 1


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m8_opt_pipeline_passes(
    editor: str,
    tmp_path: Path,
    requires_tool: Callable[..., str],
) -> None:
    """Verify :VicePasses interactive explorer renders pass list, IR diff, stepping & close."""
    requires_tool("clang")

    out_json = tmp_path / f"{editor}_m8_passes.json"
    script_path = tmp_path / f"run_m8_passes_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 25000

runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
VicePasses -O2

let s:waited = 0
while s:waited < 15000
  let s:st = vice#passes#state()
  if len(get(s:st, 'passes', [])) >= 2 && get(s:st, 'ir_bufnr', -1) > 0
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:st = vice#passes#state()
let s:pass_count = len(get(s:st, 'passes', []))
let s:ir_ft = s:st.ir_bufnr > 0 ? getbufvar(s:st.ir_bufnr, '&filetype', '') : ''
let s:list_lines = s:st.list_bufnr > 0 ? getbufline(s:st.list_bufnr, 1, '$') : []
let s:ir_lines_1 = s:st.ir_bufnr > 0 ? getbufline(s:st.ir_bufnr, 1, '$') : []

" Step to next pass and verify selected index advances and IR pane updates
let s:step_idx = vice#passes#step(1)
let s:ir_status_2 = s:st.ir_bufnr > 0 ? getbufvar(s:st.ir_bufnr, 'vice_passes_status', '') : ''

call vice#passes#close()
let s:closed_ok = vice#passes#state().ir_bufnr == -1 && vice#passes#state().list_bufnr == -1 ? 1 : 0
call vice#core#shutdown_all()

call writefile([json_encode({
      \ 'pass_count': s:pass_count,
      \ 'ir_ft': s:ir_ft,
      \ 'list_count': len(s:list_lines),
      \ 'ir_line_count': len(s:ir_lines_1),
      \ 'step_idx': s:step_idx,
      \ 'ir_status_2': s:ir_status_2,
      \ 'closed_ok': s:closed_ok,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_CPP)
    assert int(str(result["pass_count"])) >= 2
    assert result["ir_ft"] == "llvm"
    assert int(str(result["list_count"])) == int(str(result["pass_count"]))
    assert int(str(result["ir_line_count"])) >= 3
    assert result["step_idx"] == 2
    assert str(result["ir_status_2"]).startswith("2/")
    assert result["closed_ok"] == 1


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_m9_sqlite_vdbe_and_preprocess(
    editor: str,
    tmp_path: Path,
) -> None:
    """Verify M9 zero-dep SQLite VDBE auto-routing & :VicePreprocess command registration."""
    out_json = tmp_path / f"{editor}_m9_sql.json"
    script_path = tmp_path / f"run_m9_sql_{editor}.vim"
    script_path.write_text(
        r"""
set nocompatible
set nomore
let &runtimepath = $VICE_TEST_REPO . ',' . &runtimepath
let g:vice_python_cmd = $VICE_TEST_PYTHON
let g:vice_timeout_ms = 15000

runtime plugin/vice.vim

let s:has_preprocess = exists(':VicePreprocess') == 2 ? 1 : 0
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
let s:p1 = vice#core#open('auto', [])
let s:sess = vice#core#get_session(s:src_buf)

let s:waited = 0
while s:waited < 10000
  let s:p = get(s:sess.mirrors, s:p1, {})
  if type(get(s:p, 'last_result', v:null)) == v:t_dict
    break
  endif
  sleep 50m
  let s:waited += 50
endwhile

let s:p = get(s:sess.mirrors, s:p1, {})
let s:ok = type(get(s:p, 'last_result', v:null)) == v:t_dict && get(s:p.last_result, 'ok', 0) ? 1 : 0
let s:lines = s:ok ? getbufline(s:p.dst_bufnr, 1, '$') : []

call vice#core#shutdown_all()
call writefile([json_encode({
      \ 'has_preprocess': s:has_preprocess,
      \ 'ok': s:ok,
      \ 'lines': s:lines,
      \ })], $VICE_TEST_OUT)
qall!
""",
        encoding="utf-8",
        newline="\n",
    )

    result = _run_editor_script(editor, script_path, out_json, source_file=SAMPLE_SQL)
    assert result["has_preprocess"] == 1
    assert result["ok"] == 1
    lines = result["lines"]
    assert isinstance(lines, list)
    joined = "\n".join(str(x) for x in lines)
    assert "ResultRow" in joined
    assert "idx_orders_customer" in joined


_FAKE_WORKER_PRELUDE = r"""
set nocompatible
set nomore
let s:repo = $VICE_TEST_REPO
let &runtimepath = s:repo . ',' . &runtimepath
let g:vice_python_cmd = [$VICE_TEST_PYTHON, $VICE_TEST_FAKE_WORKER]
runtime plugin/vice.vim

function! s:wait(expr, ms) abort
  let l:waited = 0
  while !eval(a:expr) && l:waited < a:ms
    sleep 20m
    let l:waited += 20
  endwhile
  return eval(a:expr)
endfunction
"""


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_rpc_client_robustness_with_fake_worker(
    editor: str, tmp_path: Path
) -> None:
    out_json = tmp_path / f"{editor}_rpc_robustness.json"
    script_path = tmp_path / f"run_{editor}_rpc_robustness.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:r = {}
let s:got = {}

function! s:Store(name, err, res) abort
  let s:got[a:name] = {'err': a:err, 'res': a:res}
endfunction

function! s:Throwing(err, res) abort
  let s:got.thrower_called = 1
  throw 'vice-test: callback exploded'
endfunction

" 1. Response split across several partial NDJSON chunks.
call vice#rpc#request('split', {}, function('s:Store', ['split']))
call s:wait('has_key(s:got, "split")', 5000)
let s:r.split_ok = has_key(s:got, 'split') && type(s:got.split.res) == v:t_dict && get(s:got.split.res, 'split', 0)

" 2. Garbage lines are skipped without losing the real response.
call vice#rpc#request('garbage', {}, function('s:Store', ['garbage']))
call s:wait('has_key(s:got, "garbage")', 5000)
let s:r.garbage_ok = has_key(s:got, 'garbage') && type(s:got.garbage.res) == v:t_dict && get(s:got.garbage.res, 'after_garbage', 0)

" 3. A throwing callback must not swallow the next response in the same chunk.
call vice#rpc#request('hold', {}, function('s:Throwing'))
call vice#rpc#request('flush', {}, function('s:Store', ['flush']))
call s:wait('has_key(s:got, "flush")', 5000)
let s:r.thrower_called = get(s:got, 'thrower_called', 0)
let s:r.after_throw_ok = has_key(s:got, 'flush') && type(s:got.flush.res) == v:t_dict && get(s:got.flush.res, 'flushed', 0)

" 4. Hung worker: client-side timeout produces a synthetic -32002 error.
let g:vice_rpc_timeout_ms = 300
call vice#rpc#request('hang', {}, function('s:Store', ['hang']))
let g:vice_rpc_timeout_ms = 0
call s:wait('has_key(s:got, "hang")', 5000)
let s:r.timeout_code = has_key(s:got, 'hang') && type(s:got.hang.err) == v:t_dict ? get(s:got.hang.err, 'code', 0) : 0
call vice#rpc#request('pid', {}, function('s:Store', ['pid1']))
call s:wait('has_key(s:got, "pid1")', 5000)
let s:pid1 = has_key(s:got, 'pid1') && type(s:got.pid1.res) == v:t_dict ? s:got.pid1.res.pid : -1
let s:r.alive_after_timeout = s:pid1 > 0

" 5. Repeated timeouts restart the worker.
let g:vice_rpc_timeout_ms = 200
for s:i in range(3)
  call vice#rpc#request('hang', {}, function('s:Store', ['hang_' . s:i]))
endfor
let g:vice_rpc_timeout_ms = 0
call s:wait('has_key(s:got, "hang_2")', 5000)
call vice#rpc#request('pid', {}, function('s:Store', ['pid2']))
call s:wait('has_key(s:got, "pid2")', 5000)
let s:pid2 = has_key(s:got, 'pid2') && type(s:got.pid2.res) == v:t_dict ? s:got.pid2.res.pid : -1
let s:r.restarted = s:pid2 > 0 && s:pid2 != s:pid1

" 6. Worker crash fails in-flight requests with -32000; next request respawns it.
call vice#rpc#request('crash', {}, function('s:Store', ['crash']))
call s:wait('has_key(s:got, "crash")', 5000)
let s:r.crash_code = has_key(s:got, 'crash') && type(s:got.crash.err) == v:t_dict ? get(s:got.crash.err, 'code', 0) : 0
call s:wait('!vice#rpc#is_running()', 2000)
call vice#rpc#request('ping', {}, function('s:Store', ['ping']))
call s:wait('has_key(s:got, "ping")', 5000)
let s:r.ping_after_crash = has_key(s:got, 'ping') && type(s:got.ping.res) == v:t_dict && get(s:got.ping.res, 'pong', 0)

call writefile([json_encode(s:r)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(editor, script_path, out_json)
    assert res["split_ok"], res
    assert res["garbage_ok"], res
    assert res["thrower_called"], res
    assert res["after_throw_ok"], res
    assert res["timeout_code"] == -32002, res
    assert res["alive_after_timeout"], res
    assert res["restarted"], res
    assert res["crash_code"] == -32000, res
    assert res["ping_after_crash"], res


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal semantics (SIGTERM ignored)")
@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_passes_only_session_leaves_no_orphan_worker(
    editor: str, tmp_path: Path
) -> None:
    out_json = tmp_path / f"{editor}_orphan.json"
    script_path = tmp_path / f"run_{editor}_orphan.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:r = {'pid': -1}
" :VicePasses alone (no mirror pane) starts the worker.
VicePasses
let s:got = {}
function! s:OnPid(err, res) abort
  let s:got.pid = a:res
endfunction
call vice#rpc#request('pid', {}, function('s:OnPid'))
call s:wait('has_key(s:got, "pid")', 5000)
if has_key(s:got, 'pid') && type(s:got.pid) == v:t_dict
  let s:r.pid = s:got.pid.pid
endif
call writefile([json_encode(s:r)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    # The fake worker ignores SIGTERM and stdin EOF: only an explicit `shutdown`
    # request (sent by the VimLeavePre cleanup) makes it exit.
    res = _run_editor_script(
        editor, script_path, out_json, extra_env={"VICE_FAKE_IGNORE_TERM": "1"}
    )
    pid = int(str(res["pid"]))
    assert pid > 0, res
    deadline = time.monotonic() + 3.0
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    alive = _pid_alive(pid)
    if alive:
        os.kill(pid, signal.SIGKILL)
    assert not alive, "vice worker was orphaned after editor exit"


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_ux_loclist_preservation_and_status_indicator(editor: str, tmp_path: Path) -> None:
    out_json = tmp_path / f"{editor}_ux.json"
    script_path = tmp_path / f"run_{editor}_ux.vim"
    script_path.write_text(
        r"""
set nocompatible
execute 'set rtp+=' . fnameescape($VICE_TEST_REPO)
runtime plugin/vice.vim

enew
let s:buf = bufnr('%')
let s:res = {}

" 1. Foreign loclist is preserved when vice clears diagnostics (classic Vim).
if !has('nvim')
  call setloclist(0, [], 'r', {'title': 'ALE', 'items': [{'bufnr': s:buf, 'lnum': 1, 'text': 'foreign entry'}]})
  call vice#compat#clear_diagnostics(s:buf)
  let s:after = getloclist(0, {'title': 1, 'items': 1})
  let s:res.foreign_preserved = (get(s:after, 'title', '') ==# 'ALE' && len(get(s:after, 'items', [])) == 1)
else
  let s:res.foreign_preserved = 1
endif

" 2. In-flight compiling indicator appears in b:vice_status and clears when done.
let s:pane = {'compiler_id': 'clang', 'extra_args': ['-O2'], 'dst_bufnr': s:buf, 'compiling': 1, 'last_result': v:null}
let s:res.compiling_status = vice#view#update_pane_status(s:pane)
let s:pane.compiling = 0
let s:res.idle_status = vice#view#update_pane_status(s:pane)

" 3. New <Plug>(ViceTrust) and <Plug>(ViceFlags) mappings exist.
let s:res.has_plug_trust = !empty(maparg('<Plug>(ViceTrust)', 'n'))
let s:res.has_plug_flags = !empty(maparg('<Plug>(ViceFlags)', 'n'))

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(editor, script_path, out_json)
    assert res["foreign_preserved"], res
    assert "…" in str(res["compiling_status"]), res
    assert "…" not in str(res["idle_status"]), res
    assert res["has_plug_trust"], res
    assert res["has_plug_flags"], res


def test_headless_neovim_lua_setup_validation_and_parity(tmp_path: Path) -> None:
    out_json = tmp_path / "nvim_lua_setup.json"
    script_path = tmp_path / "run_nvim_lua_setup.vim"
    script_path.write_text(
        r"""
set nocompatible
execute 'set rtp+=' . fnameescape($VICE_TEST_REPO)
runtime plugin/vice.vim

lua << EOF
local warns = {}
local orig_notify = vim.notify
vim.notify = function(msg, level)
  if level == vim.log.levels.WARN then
    table.insert(warns, msg)
  end
end

local vice = require("vice")
vice.setup({
  debounce_ms = 250,
  diagnostics_loclist = false,
  show_jumps = true,
  show_heatmap = true,
  show_inlined = true,
  bogus_option = true,
  keymaps = {
    trust = "<leader>vt",
    flags = "<leader>vf",
    bogus_keymap = "<leader>vx",
  },
})
vim.notify = orig_notify

local res = {
  debounce_ms = vim.g.vice_debounce_ms,
  diagnostics_loclist = vim.g.vice_diagnostics_loclist,
  show_jumps = vim.g.vice_show_jumps,
  show_heatmap = vim.g.vice_show_heatmap,
  show_inlined = vim.g.vice_show_inlined,
  has_check_health = type(vice.check_health) == "function",
  warn_count = #warns,
  warns = warns,
  trust_map = vim.fn.maparg("<leader>vt", "n"),
  flags_map = vim.fn.maparg("<leader>vf", "n"),
}
vim.fn.writefile({ vim.fn.json_encode(res) }, vim.env.VICE_TEST_OUT)
EOF
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script("nvim", script_path, out_json)
    assert res["debounce_ms"] == 250, res
    assert res["diagnostics_loclist"] == 0, res
    assert res["show_jumps"] == 1, res
    assert res["show_heatmap"] == 1, res
    assert res["show_inlined"] == 1, res
    assert res["has_check_health"] is True, res
    assert res["warn_count"] == 2, res
    assert "<Plug>(ViceTrust)" in str(res["trust_map"]), res
    assert "<Plug>(ViceFlags)" in str(res["flags_map"]), res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_visual_assembly_intelligence(editor: str, tmp_path: Path) -> None:
    out_json = tmp_path / f"{editor}_visual_intel.json"
    script_path = tmp_path / f"run_{editor}_visual_intel.vim"
    script_path.write_text(
        r"""
set nocompatible
execute 'set rtp+=' . fnameescape($VICE_TEST_REPO)
runtime plugin/vice.vim

enew
let s:buf = bufnr('%')
call setline(1, ['f:', '  jne .L1', '  imul eax, edi', '.L1:', '  ret'])
let s:res = {}

" Verify commands and <Plug> mappings exist.
let s:res.cmds_ok = exists(':ViceToggleJumps') == 2
      \ && exists(':ViceMcaHeatmap') == 2
      \ && exists(':ViceShowInlined') == 2
let s:res.plugs_ok = !empty(maparg('<Plug>(ViceToggleJumps)', 'n'))
      \ && !empty(maparg('<Plug>(ViceMcaHeatmap)', 'n'))
      \ && !empty(maparg('<Plug>(ViceShowInlined)', 'n'))

" Verify highlight groups exist for dark and light themes.
call vice#compat#define_default_highlights(1)
let s:res.hl_ok = hlexists('ViceJumpArrow') && hlexists('ViceHeatCool')
      \ && hlexists('ViceHeatWarm') && hlexists('ViceHeatHot') && hlexists('ViceInlined')

" Exercise compat shims directly without errors (handles Vim 8.2, Vim 9+, Neovim 0.10+).
call vice#compat#set_jumps(s:buf, {'2': '┌─ ', '3': '│  ', '4': '└► '})
call vice#compat#clear_jumps(s:buf)

let s:hm = vice#compat#set_heatmap(s:buf, [
      \ {'asm_line': 2, 'heat': 'cool', 'badge': '[1c · 0.25 RT]'},
      \ {'asm_line': 3, 'heat': 'hot', 'badge': '[14c · 3 RT]'},
      \ ])
let s:res.heatmap_applied = s:hm
call vice#compat#clear_heatmap(s:buf)

call vice#compat#set_inlined(s:buf, {'3': '  // inlined from math.h:42'})
call vice#compat#clear_inlined(s:buf)

" Toggle state flips cleanly.
let s:res.jumps_on = vice#view#toggle_jumps()
let s:res.jumps_off = vice#view#toggle_jumps()
let s:res.heat_on = vice#view#toggle_heatmap()
let s:res.heat_off = vice#view#toggle_heatmap()
let s:res.inlined_on = vice#view#toggle_inlined()
let s:res.inlined_off = vice#view#toggle_inlined()

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(editor, script_path, out_json)
    assert res["cmds_ok"], res
    assert res["plugs_ok"], res
    assert res["hl_ok"], res
    assert res["heatmap_applied"] == 2, res
    assert res["jumps_on"] == 1 and res["jumps_off"] == 0, res
    assert res["heat_on"] == 1 and res["heat_off"] == 0, res
    assert res["inlined_on"] == 1 and res["inlined_off"] == 0, res


REMARKS_SRC = REPO_ROOT / "tests/fixtures/remarks/loops.c"
REMARKS_COMPILE_FIXTURE = REPO_ROOT / "tests/fixtures/remarks/compile_result_loops.json"


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_remarks_virtual_text_quickfix_and_navigation(
    editor: str, tmp_path: Path
) -> None:
    """:ViceRemarks renders fixture remarks (virtual text/signs, quickfix, ]r/[r)."""
    out_json = tmp_path / f"{editor}_remarks.json"
    script_path = tmp_path / f"run_{editor}_remarks.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:r = {}
let g:vice_remarks_default = 'missed'
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')

function! s:virt() abort
  let l:out = {}
  if has('nvim')
    for l:m in nvim_buf_get_extmarks(s:src, nvim_create_namespace('vice_remarks'), 0, -1, {'details': v:true})
      let l:d = l:m[3]
      if has_key(l:d, 'virt_text')
        let l:out[string(l:m[1] + 1)] = {'hl': l:d.virt_text[0][1], 'text': l:d.virt_text[0][0], 'sign': 0}
      elseif has_key(l:d, 'sign_text')
        let l:out[string(l:m[1] + 1)] = {'hl': l:d.sign_hl_group, 'text': trim(l:d.sign_text), 'sign': 1}
      endif
    endfor
  else
    for l:ln in range(1, len(getbufline(s:src, 1, '$')))
      for l:p in prop_list(l:ln, {'bufnr': s:src})
        if l:p.type =~# '^ViceRemark' && has_key(l:p, 'text')
          let l:out[string(l:ln)] = {'hl': substitute(l:p.type, 'Prop$', '', ''), 'text': l:p.text, 'sign': 0}
        endif
      endfor
    endfor
    for l:s in sign_getplaced(s:src, {'group': 'vice_remarks'})[0].signs
      let l:out[string(l:s.lnum)] = {'hl': substitute(l:s.name, 'Sign$', '', ''), 'text': '', 'sign': 1}
    endfor
  endif
  return l:out
endfunction

let s:got = {}
function! s:Store(name, err, res) abort
  let s:got[a:name] = a:res
endfunction

let s:r.complete_all = vice#core#complete_remarks('', 'ViceRemarks ', 12)
let s:r.complete_a = vice#core#complete_remarks('a', 'ViceRemarks a', 13)
let s:r.cmd_complete = getcompletion('ViceRemarks m', 'cmdline')

let s:pid = vice#core#open('clang', ['-O2', '-Rpass=legacy'])
let s:sess = vice#core#get_session(s:src)
let s:pane = s:sess.mirrors[s:pid]
call s:wait('type(s:pane.last_result) == v:t_dict', 5000)
let s:r.initial_items = len(get(s:sess, 'remarks_items', []))

" 1. :ViceRemarks (no arg) from the dst mirror pane toggles on to
"    g:vice_remarks_default ('missed') and still maps ]r/[r in src.
call win_gotoid(bufwinid(s:pane.dst_bufnr))
ViceRemarks
call s:wait('len(get(s:sess, "remarks_items", [])) > 0', 5000)
call win_gotoid(bufwinid(s:src))
let s:r.mode = s:pane.remarks
let s:r.extra_args = s:pane.extra_args
let s:r.status = getbufvar(s:pane.dst_bufnr, 'vice_status')
call vice#rpc#request('last_compile', {}, function('s:Store', ['last']))
call s:wait('has_key(s:got, "last")', 5000)
let s:r.sent_remarks = get(s:got.last, 'remarks', '')
let s:r.items = map(copy(s:sess.remarks_items), {_, x -> [x.line, x.kind, x.pass_name]})
let s:r.display = s:sess.remarks_display
let s:r.has_virt = has('nvim') || has('patch-9.0.0121')
let s:r.virt = s:virt()
let s:qf = getqflist({'title': 1, 'items': 1})
let s:r.qf_title = s:qf.title
let s:r.qf_lnums = map(copy(s:qf.items), 'v:val.lnum')
let s:r.qf_bufnr_ok = empty(filter(copy(s:qf.items), 'v:val.bufnr != s:src'))
let s:r.has_map_next = maparg(']r', 'n')
let s:r.plug_next = !empty(maparg('<Plug>(ViceRemarkNext)', 'n'))
let s:r.plug_remarks = !empty(maparg('<Plug>(ViceRemarks)', 'n'))

" 2. ]r / [r navigation over remark lines (3, 5, 8).
call cursor(1, 1)
normal ]r
let s:r.jump1 = line('.')
normal ]r
let s:r.jump2 = line('.')
normal [r
let s:r.jump3 = line('.')
call cursor(8, 1)
normal ]r
let s:r.jump_wrap = line('.')

" 3. Highlight groups with distinct light/dark defaults.
set background=light
doautocmd OptionSet background
let s:r.hl_light = execute('highlight ViceRemarkMissed')
set background=dark
doautocmd OptionSet background
let s:r.hl_dark = execute('highlight ViceRemarkMissed')
let s:r.hl_exist = hlexists('ViceRemarkMissed') && hlexists('ViceRemarkPassed') && hlexists('ViceRemarkAnalysis')

" 4. Fallback: signs + echo-on-cursor when virtual text is disabled.
let g:vice_remarks_virtual_text = 0
call vice#view#render_remarks(s:sess)
let s:r.fallback_display = s:sess.remarks_display
let s:r.fallback_virt = s:virt()
call cursor(5, 1)
let s:r.fallback_echo = execute('call vice#view#on_cursor_moved(' . s:src . ')')
let g:vice_remarks_virtual_text = 1

" 5. :ViceRemarks all, legacy pass-name filter, then off.
ViceRemarks all
call s:wait('len(filter(copy(get(s:sess, "remarks_items", [])), "v:val.kind ==# ''analysis''")) > 0', 5000)
let s:r.all_kinds = uniq(sort(map(copy(s:sess.remarks_items), 'v:val.kind')))
let s:r.all_count = len(s:sess.remarks_items)
let s:ctx = vice#context#build_dict(s:src, 1, 8)
let s:r.ctx_remarks = map(copy(s:ctx.mirrors[0].remarks), {_, x -> [x.kind, x.line]})
let s:r.ctx_summary = s:ctx.mirrors[0].remarks_summary
let s:r.ctx_md = vice#context#format_markdown(s:ctx)
let s:r.ctx_json = json_decode(json_encode(vice#context#build_dict(s:src, 5, 5)))
ViceRemarks loop-vectorize
call s:wait('s:pane.last_request_id > 0 && !get(s:pane, "compiling", 0)', 5000)
sleep 100m
let s:r.filter_mode = [s:pane.remarks, s:pane.remarks_filter]
let s:r.filter_passes = uniq(sort(map(copy(s:sess.remarks_items), 'v:val.pass_name')))
ViceRemarks off
call s:wait('!get(s:pane, "compiling", 0)', 5000)
sleep 100m
let s:r.off_items = len(s:sess.remarks_items)
let s:r.off_virt = s:virt()
let s:qf = getqflist({'title': 1, 'items': 1})
let s:r.off_qf = [s:qf.title, len(s:qf.items)]
ViceClose
let s:r.closed_map_next = maparg(']r', 'n')
let s:r.closed_maps_flag = getbufvar(s:src, 'vice_remark_maps', 0)

call writefile([json_encode(s:r)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["complete_all"] == ["missed", "passed", "analysis", "all", "off"], res
    assert res["complete_a"] == ["analysis", "all"], res
    assert res["cmd_complete"] == ["missed"], res
    assert res["initial_items"] == 0, res

    assert res["mode"] == "missed", res
    assert res["sent_remarks"] == "missed", res
    assert res["extra_args"] == ["-O2"], res  # legacy -Rpass flags stripped
    assert "[remarks:missed]" in str(res["status"]), res
    items = res["items"]
    assert isinstance(items, list)
    assert {tuple(i) for i in items} == {
        (3, "missed", "regalloc"),
        (5, "missed", "loop-vectorize"),
        (8, "missed", "slp-vectorizer"),
        (8, "missed", "regalloc"),
    }, res
    virt = res["virt"]
    assert isinstance(virt, dict)
    assert sorted(virt) == ["3", "5", "8"], res
    if res["has_virt"]:
        assert res["display"] == "virtual", res
        assert virt["5"]["hl"] == "ViceRemarkMissed", res
        assert "loop-vectorize: loop not vectorized" in virt["5"]["text"], res
        assert "(+1)" in virt["8"]["text"], res
    else:
        assert res["display"] == "signs", res
        assert all(v["sign"] for v in virt.values()), res
    assert res["qf_title"] == "vice remarks", res
    assert res["qf_lnums"] == [3, 5, 8, 8], res
    assert res["qf_bufnr_ok"], res
    assert "ViceRemarkNext" in str(res["has_map_next"]), res
    assert res["plug_next"] and res["plug_remarks"], res

    assert (res["jump1"], res["jump2"], res["jump3"], res["jump_wrap"]) == (3, 5, 3, 3), res

    assert res["hl_exist"], res
    assert res["hl_light"] != res["hl_dark"], res
    assert "guifg=#b35900" in str(res["hl_light"]), res

    assert res["fallback_display"] == "signs", res
    fallback = res["fallback_virt"]
    assert isinstance(fallback, dict)
    assert sorted(fallback) == ["3", "5", "8"], res
    assert all(v["sign"] for v in fallback.values()), res
    assert "loop not vectorized" in str(res["fallback_echo"]), res

    assert res["all_kinds"] == ["analysis", "missed", "passed"], res
    assert int(str(res["all_count"])) > len(items), res
    ctx_remarks = res["ctx_remarks"]
    assert isinstance(ctx_remarks, list) and len(ctx_remarks) == 10, res
    assert [k for k, _ in ctx_remarks[:4]] == ["missed"] * 4, res
    assert ctx_remarks[0] == ["missed", 3], res
    ctx_summary = res["ctx_summary"]
    assert isinstance(ctx_summary, dict)
    assert ctx_summary["missed"] == 4 and ctx_summary["passed"] == 3, res
    assert ctx_summary["omitted"] == ctx_summary["total"] - 10, res
    assert "Optimization remarks (top 10 of" in str(res["ctx_md"]), res
    assert "`missed` line 5: loop-vectorize: loop not vectorized (in `sum`)" in str(res["ctx_md"])
    ctx_json = res["ctx_json"]
    assert isinstance(ctx_json, dict)
    line5 = ctx_json["mirrors"][0]
    assert line5["remarks_summary"]["total"] == 10, res
    assert {r["line"] for r in line5["remarks"]} == {5}, res
    assert res["filter_mode"] == ["all", "loop-vectorize"], res
    assert res["filter_passes"] == ["loop-vectorize"], res

    assert res["off_items"] == 0, res
    assert res["off_virt"] == {}, res
    assert res["closed_map_next"] == "", res
    assert res["closed_maps_flag"] == 0, res
    assert res["off_qf"] == ["vice remarks", 0], res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_source_heat(editor: str, tmp_path: Path) -> None:
    """:ViceSourceHeat end-to-end: RPC, extmarks/signs, b:vice_status, toggle-off & :ViceClose."""
    out_json = tmp_path / f"{editor}_source_heat.json"
    script_path = tmp_path / f"run_{editor}_source_heat.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')

function! s:heat_state() abort
  let l:out = {'virt': 0, 'signs': 0, 'badge': ''}
  if has('nvim')
    let l:marks = nvim_buf_get_extmarks(s:src, nvim_create_namespace('vice_source_heat'), 0, -1, {'details': v:true})
    let l:out.virt = len(l:marks)
    for l:m in l:marks
      if l:m[1] == 4 && has_key(l:m[3], 'virt_text')
        let l:out.badge = l:m[3].virt_text[0][0]
      endif
    endfor
  else
    let l:out.signs = len(sign_getplaced(s:src, {'group': 'vice_source_heat'})[0].signs)
    if has('patch-9.0.0121')
      for l:ln in range(1, line('$'))
        for l:p in prop_list(l:ln, {'bufnr': s:src})
          if l:p.type ==# 'ViceSourceHeatProp'
            let l:out.virt += 1
            if l:ln == 5
              let l:out.badge = l:p.text
            endif
          endif
        endfor
      endfor
    endif
  endif
  return l:out
endfunction

let s:res.cmd_ok = exists(':ViceSourceHeat') == 2
let s:res.plug_ok = !empty(maparg('<Plug>(ViceSourceHeat)', 'n'))
let s:res.has_virt = has('nvim') || has('patch-9.0.0121')

let s:pid = vice#core#open('clang', ['-O2'])
let s:sess = vice#core#get_session(s:src)
let s:pane = s:sess.mirrors[s:pid]
call s:wait('type(s:pane.last_result) == v:t_dict', 5000)

" 1. Toggle on via :ViceSourceHeat -> calls source_cost RPC & renders marks + status.
ViceSourceHeat
call s:wait('!empty(get(s:sess, "source_cost", {}))', 5000)
let s:res.display = s:sess.source_heat_display
let s:res.on_state = s:heat_state()
let s:res.src_status_on = getbufvar(s:src, 'vice_source_cost_status', '')
let s:res.dst_status_on = getbufvar(s:pane.dst_bufnr, 'vice_status', '')

" 2. Toggle off -> clears marks AND b:vice_source_cost_status / b:vice_status.
ViceSourceHeat
let s:res.off_state = s:heat_state()
let s:res.src_status_off = getbufvar(s:src, 'vice_source_cost_status', '')
let s:res.dst_status_off = getbufvar(s:pane.dst_bufnr, 'vice_status', '')

" 3. Re-enable, then :ViceClose -> clears marks and stale b:vice_source_cost_status.
ViceSourceHeat
call s:wait('!empty(get(s:sess, "source_cost", {}))', 5000)
ViceClose
let s:res.closed_state = s:heat_state()
let s:res.src_status_closed = getbufvar(s:src, 'vice_source_cost_status', '')

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["cmd_ok"] and res["plug_ok"], res
    if res["has_virt"]:
        assert res["display"] == "virtual", res
        assert res["on_state"]["virt"] == 2, res
        assert "[6 insns]" in str(res["on_state"]["badge"]), res
    else:
        assert res["display"] == "signs", res
        assert res["on_state"]["signs"] == 2, res
    assert res["src_status_on"] == "[cost: 7 insns]", res
    assert "[cost: 7 insns]" in str(res["dst_status_on"]), res

    assert res["off_state"]["virt"] == 0 and res["off_state"]["signs"] == 0, res
    assert res["src_status_off"] == "", res
    assert "[cost:" not in str(res["dst_status_off"]), res

    assert res["closed_state"]["virt"] == 0 and res["closed_state"]["signs"] == 0, res
    assert res["src_status_closed"] == "", res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_matrix(editor: str, tmp_path: Path) -> None:
    """:ViceMatrix renders rows, best/worst highlights, and <CR> opens the mirror pane."""
    out_json = tmp_path / f"{editor}_matrix.json"
    script_path = tmp_path / f"run_{editor}_matrix.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')

let s:res.cmd_ok = exists(':ViceMatrix') == 2
let s:res.plug_ok = !empty(maparg('<Plug>(ViceMatrix)', 'n'))

ViceMatrix gcc clang -O2
let s:mbuf = bufnr('%')
call s:wait('type(get(vice#matrix#get_state(s:mbuf), "last_result", v:null)) == v:t_dict', 5000)
let s:st = vice#matrix#get_state(s:mbuf)
let s:res.lines = getbufline(s:mbuf, 1, '$')
let s:res.best_line = get(s:st, 'best_line', 0)
let s:res.worst_line = get(s:st, 'worst_line', 0)

let s:res.bufhidden = getbufvar(s:mbuf, '&bufhidden')
let s:res.modeline = getbufvar(s:mbuf, '&modeline')
if has('nvim')
  let s:marks = nvim_buf_get_extmarks(s:mbuf, nvim_create_namespace('vice_matrix'), 0, -1, {'details': v:true})
  let s:res.hl_count = len(s:marks)
  let s:res.sign_linehl_ok = 1
else
  let s:placed = sign_getplaced(s:mbuf, {'group': 'vice_matrix'})[0].signs
  let s:res.hl_count = len(s:placed)
  let s:best_def = sign_getdefined('ViceMatrixBestSign')
  let s:worst_def = sign_getdefined('ViceMatrixWorstSign')
  let s:res.sign_linehl_ok = !empty(s:best_def) && get(s:best_def[0], 'linehl', '') ==# 'ViceDiffAdd'
        \ && !empty(s:worst_def) && get(s:worst_def[0], 'linehl', '') ==# 'ViceDiffDelete'
endif

" Move cursor to the best row (clang -O2) and press <CR> to open mirror pane.
call cursor(s:res.best_line, 1)
let s:res.opened_pid = vice#matrix#open_current()
let s:sess = vice#core#get_session(s:src)
let s:res.opened_compiler = has_key(s:sess.mirrors, s:res.opened_pid) ? s:sess.mirrors[s:res.opened_pid].compiler_id : ''
let s:res.opened_args = has_key(s:sess.mirrors, s:res.opened_pid) ? s:sess.mirrors[s:res.opened_pid].extra_args : []

" Re-running :ViceMatrix from inside the matrix pane reuses s:mbuf and keeps src_bufnr.
let s:res.orig_mbuf = s:mbuf
let s:res.orig_src = s:src
call win_gotoid(bufwinid(s:mbuf))
ViceMatrix --preset o-levels --discover --include-mca -O2
call s:wait('type(get(vice#matrix#get_state(s:mbuf), "last_result", v:null)) == v:t_dict', 5000)
let s:res.rerun_buf = bufnr('%')
let s:res.rerun_src = get(vice#matrix#get_state(s:mbuf), 'src_bufnr', -1)
let s:last_m = {}
call vice#rpc#request('last_matrix', {}, {err, r -> extend(s:last_m, type(r) == v:t_dict ? r : {})})
call s:wait('!empty(s:last_m)', 5000)
let s:res.cli_opts = s:last_m

" Dict API supports preset / discover / include_mca directly.
let s:last_m = {}
call vice#matrix#open({'compilers': ['gcc'], 'extra_args': ['-O3'], 'preset': 'ci', 'discover': 1, 'include_mca': 1})
call s:wait('type(get(vice#matrix#get_state(s:mbuf), "last_result", v:null)) == v:t_dict', 5000)
call vice#rpc#request('last_matrix', {}, {err, r -> extend(s:last_m, type(r) == v:t_dict ? r : {})})
call s:wait('!empty(s:last_m)', 5000)
let s:res.dict_opts = s:last_m

" String arg must warn and not iterate characters; dangling --preset warns & is skipped.
let s:last_m = {}
messages clear
call vice#matrix#open('gcc')
let s:res.str_arg_msg = execute('messages')
let s:last_m = {}
messages clear
ViceMatrix gcc --preset
call s:wait('type(get(vice#matrix#get_state(s:mbuf), "last_result", v:null)) == v:t_dict', 5000)
let s:res.dangling_msg = execute('messages')
call vice#rpc#request('last_matrix', {}, {err, r -> extend(s:last_m, type(r) == v:t_dict ? r : {})})
call s:wait('!empty(s:last_m)', 5000)
let s:res.dangling_opts = s:last_m

" Forcing an RPC error clears highlights, best_line, worst_line, and &modified.
ViceMatrix gcc clang --vice-force-error
call s:wait('getbufline(s:mbuf, 1, 1)[0] =~# "vice matrix error:"', 5000)
let s:err_st = vice#matrix#get_state(s:mbuf)
let s:res.err_line = getbufline(s:mbuf, 1, 1)[0]
let s:res.err_best = get(s:err_st, 'best_line', -1)
let s:res.err_worst = get(s:err_st, 'worst_line', -1)
let s:res.err_modified = getbufvar(s:mbuf, '&modified')
if has('nvim')
  let s:res.err_hl = len(nvim_buf_get_extmarks(s:mbuf, nvim_create_namespace('vice_matrix'), 0, -1, {}))
else
  let s:res.err_hl = len(sign_getplaced(s:mbuf, {'group': 'vice_matrix'})[0].signs)
endif

" Pressing q in the last window wipes the matrix buffer without E444.
execute 'call win_gotoid(' . bufwinid(s:mbuf) . ')'
only
execute 'normal q'
let s:res.closed_bufexists = bufexists(s:mbuf)
let s:res.wiped_state_empty = empty(vice#matrix#get_state(s:mbuf))

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["cmd_ok"] and res["plug_ok"], res
    assert res["bufhidden"] == "wipe" and res["modeline"] == 0, res
    assert res["sign_linehl_ok"], res
    assert res["best_line"] == 4 and res["worst_line"] == 3, res
    assert res["hl_count"] == 2, res
    lines = res["lines"]
    assert "* clang -O2" in lines[3], lines
    assert "! gcc -O2" in lines[2], lines
    assert res["opened_compiler"] == "clang", res
    assert res["opened_args"] == ["-O2"], res
    assert res["rerun_buf"] == res["orig_mbuf"], res
    assert res["rerun_src"] == res["orig_src"], res
    assert res["cli_opts"]["preset"] == "o-levels", res
    assert res["cli_opts"]["discover"] is True, res
    assert res["cli_opts"]["include_mca"] is True, res
    assert res["dict_opts"]["preset"] == "ci", res
    assert res["dict_opts"]["discover"] is True, res
    assert res["dict_opts"]["include_mca"] is True, res
    assert "expects a list or dict" in res["str_arg_msg"], res
    assert "dangling --preset" in res["dangling_msg"], res
    assert "--preset" not in res["dangling_opts"].get("extra_args", []), res
    assert "forced matrix error" in res["err_line"], res
    assert res["err_best"] == 0 and res["err_worst"] == 0, res
    assert res["err_hl"] == 0 and res["err_modified"] == 0, res
    assert res["closed_bufexists"] == 0, res
    assert res["wiped_state_empty"] == 1, res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_inspect_bin_sync(editor: str, tmp_path: Path) -> None:
    """Source-mapped :ViceInspectBin applies bidirectional highlights and clears on wipe."""
    out_json = tmp_path / f"{editor}_inspect_sync.json"
    script_path = tmp_path / f"run_{editor}_inspect_sync.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')

function! s:hl_count(bufnr) abort
  if has('nvim')
    return len(nvim_buf_get_extmarks(a:bufnr, nvim_create_namespace('vice_highlights'), 0, -1, {}))
  endif
  return len(sign_getplaced(a:bufnr, {'group': 'vice_hl'})[0].signs)
endfunction

ViceInspectBin fake.elf sum_loop
call s:wait('bufnr("%") != s:src && get(b:, "vice_status", "") =~# "^inspect-bin:"', 5000)
let s:dst = bufnr('%')
let s:res.dst_lines = getbufline(s:dst, 1, '$')
let s:res.src_hl = s:hl_count(s:src)
let s:res.dst_hl = s:hl_count(s:dst)
let s:res.modeline = getbufvar(s:dst, '&modeline')
let s:res.statusline = getbufvar(s:dst, '&statusline')
let s:res.foldmethod = getbufvar(s:dst, '&foldmethod')
let s:res.foldexpr = getbufvar(s:dst, '&foldexpr')
let s:res.has_q_map = !empty(maparg('q', 'n'))

" Bidirectional cursor sync without an active :ViceOpen session.
call cursor(2, 20)
doautocmd CursorMoved
let s:res.src_line_from_dst = line('.', bufwinid(s:src))
let s:res.reg_hl = vice#view#highlight_reg_under_cursor(s:dst)
call win_gotoid(bufwinid(s:src))
call cursor(5, 1)
doautocmd CursorMoved
let s:res.dst_line_from_src = line('.', bufwinid(s:dst))

" Re-running :ViceInspectBin WHILE FOCUSED INSIDE s:dst reuses s:dst and preserves src_bufnr.
call win_gotoid(bufwinid(s:dst))
ViceInspectBin fake.elf arm64_sym
call s:wait('getbufvar(s:dst, "vice_status", "") =~# "arm64_sym"', 5000)
let s:dst2 = bufnr('%')
let s:res.reused_same_buf = s:dst2 == s:dst
let s:res.reused_src_bufnr = getbufvar(s:dst, 'vice_inspect_src_bufnr', -1)
let s:res.arm64_target = getbufvar(s:dst, 'vice_inspect_target', '')
call cursor(2, 16)
let g:vice_last_hover_lines = []
call vice#view#explain_opcode('')
call s:wait('!empty(g:vice_last_hover_lines)', 5000)
let s:res.hover_lines = g:vice_last_hover_lines

" Symbols mode -> pressing <CR> from inside s:dst reuses s:dst and preserves src_bufnr.
ViceInspectBin fake.elf sym_list
call s:wait('!empty(getbufvar(s:dst, "vice_inspect_symbols", [])) && getbufvar(s:dst, "&filetype") ==# ""', 5000)
let s:res.sym_buf = bufnr('%')
call cursor(3, 1)
execute "normal \<CR>"
call s:wait('getbufvar(s:dst, "vice_status", "") =~# "sum_loop"', 5000)
let s:res.sym_cr_buf = bufnr('%')
let s:res.sym_cr_src = getbufvar(s:dst, 'vice_inspect_src_bufnr', -1)

" symbol: null renders '*' instead of 'v:null'.
ViceInspectBin fake.elf null_sym
call s:wait('getbufvar(s:dst, "vice_status", "") =~# ":$\\|:\\*$"', 5000)
let s:res.null_sym_status = getbufvar(s:dst, 'vice_status', '')

" Mismatched absolute directory with the same basename reuses s:dst and clears src highlights.
execute 'call win_gotoid(' . bufwinid(s:src) . ')'
ViceInspectBin fake.elf other_path_sym
call s:wait('getbufvar(s:dst, "vice_status", "") =~# "other_path_sym"', 5000)
let s:dst3 = bufnr('%')
let s:res.reused_third = s:dst3 == s:dst
let s:res.src_hl_mismatch = s:hl_count(s:src)
let s:res.dst3_hl = s:hl_count(s:dst3)

" Wiping the inspect pane clears src highlights, mapping registry, and augroup.
execute 'bwipeout! ' . s:dst
let s:res.src_hl_after = s:hl_count(s:src)
let s:res.inspect_buf_after = vice#core#get_inspect_buf(s:src)
let s:res.augroup_after = exists('#ViceInspect_' . s:dst)

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["src_hl"] == 2 and res["dst_hl"] == 2, res
    assert res["modeline"] == 0, res
    assert "vice_status" in res["statusline"], res
    assert res["foldmethod"] == "expr" and res["foldexpr"] == "vice#view#foldexpr(v:lnum)", res
    assert res["has_q_map"] == 1, res
    assert res["src_line_from_dst"] == 3, res
    assert res["dst_line_from_src"] == 3, res
    assert res["reg_hl"] >= 2, res
    assert res["reused_same_buf"] == 1 and res["reused_third"] == 1, res
    assert res["reused_src_bufnr"] == res["sym_cr_src"] and res["sym_buf"] == res["sym_cr_buf"], res
    assert res["null_sym_status"].endswith(":*"), res
    assert res["arm64_target"] == "aarch64-linux-gnu", res
    assert res["hover_lines"] == ["target=aarch64-linux-gnu"], res
    assert res["src_hl_mismatch"] == 0 and res["dst3_hl"] == 0, res
    assert res["src_hl_after"] == 0, res
    assert res["inspect_buf_after"] == -1, res
    assert res["augroup_after"] == 0, res
    assert any("xor eax, eax" in line for line in res["dst_lines"]), res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_profile(editor: str, tmp_path: Path) -> None:
    """:ViceProfile renders heat overlay badges/signs, quickfix hotspots, and clears cleanly."""
    out_json = tmp_path / f"{editor}_profile.json"
    script_path = tmp_path / f"run_{editor}_profile.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')
let s:res.cmd_ok = exists(':ViceProfile') == 2
let s:res.plug_ok = !empty(maparg('<Plug>(ViceProfile)', 'n'))

function! s:prof_count(bufnr) abort
  if has('nvim')
    return len(nvim_buf_get_extmarks(a:bufnr, nvim_create_namespace('vice_profile'), 0, -1, {}))
  elseif has('patch-9.0.0121')
    return len(filter(prop_list(1, {'bufnr': a:bufnr, 'end_lnum': len(getbufline(a:bufnr, 1, '$'))}), {_, p -> get(p, 'type', '') =~# '^ViceProfile'}))
  endif
  return len(sign_getplaced(a:bufnr, {'group': 'vice_profile'})[0].signs)
endfunction

ViceProfile samples.csv sum_loop
call s:wait('type(get(vice#profile#get_state(s:src), "last_result", v:null)) == v:t_dict', 5000)
let s:res.on_count = s:prof_count(s:src)
let s:res.sign_count = has('nvim') ? s:res.on_count : len(sign_getplaced(s:src, {'group': 'vice_profile'})[0].signs)
let s:qf = getqflist({'title': 1, 'items': 1, 'nr': 0})
let s:res.qf_title = s:qf.title
let s:res.qf_len = len(s:qf.items)
let s:res.qf_nr1 = s:qf.nr

" Re-running replaces the 'vice profile' qf list in place instead of pushing a duplicate.
ViceProfile samples.csv sum_loop
call s:wait('type(get(vice#profile#get_state(s:src), "last_result", v:null)) == v:t_dict', 5000)
let s:res.qf_nr2 = getqflist({'nr': 0}).nr

" RPC error clears stale overlay and quickfix.
ViceProfile force_error.csv sum_loop
call s:wait('get(vice#profile#get_state(s:src), "source_count", -1) == 0 && len(getqflist({"items": 1}).items) == 0', 5000)
let s:res.err_count = s:prof_count(s:src)
let s:res.err_sign_count = has('nvim') ? s:res.err_count : len(sign_getplaced(s:src, {'group': 'vice_profile'})[0].signs)
let s:res.err_qf = len(getqflist({'items': 1}).items)

ViceProfile off
let s:res.off_count = s:prof_count(s:src)
let s:res.qf_after = len(getqflist({'items': 1}).items)

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["cmd_ok"] and res["plug_ok"], res
    assert res["on_count"] == 2, res
    assert res["sign_count"] == 2, res
    assert res["qf_title"] == "vice profile" and res["qf_len"] == 1, res
    assert res["qf_nr2"] == res["qf_nr1"], res
    assert res["err_count"] == 0 and res["err_sign_count"] == 0 and res["err_qf"] == 0, res
    assert res["off_count"] == 0 and res["qf_after"] == 0, res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_size(editor: str, tmp_path: Path) -> None:
    """:ViceSize renders foldable Section -> Namespace -> Symbol tree and <CR> inspects."""
    out_json = tmp_path / f"{editor}_size.json"
    script_path = tmp_path / f"run_{editor}_size.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:res.cmd_ok = exists(':ViceSize') == 2
let s:res.plug_ok = !empty(maparg('<Plug>(ViceSize)', 'n'))

ViceSize dir_a/app.elf
let s:sbuf = bufnr('%')
call s:wait('type(get(vice#size#get_state(s:sbuf), "last_result", v:null)) == v:t_dict', 5000)
let s:res.lines = getbufline(s:sbuf, 1, '$')
let s:res.foldmethod = getbufvar(s:sbuf, '&foldmethod')
let s:sec_hdr_row = 0
let s:sec_item_row = 0
let s:ns_row = 0
let s:sym_row = 0
for s:i in range(1, len(s:res.lines))
  let s:ln = s:res.lines[s:i - 1]
  if s:sec_hdr_row == 0 && s:ln =~# '^== Sections'
    let s:sec_hdr_row = s:i
  elseif s:sec_item_row == 0 && s:ln =~# '\.text'
    let s:sec_item_row = s:i
  elseif s:ns_row == 0 && s:ln =~# '^  \['
    let s:ns_row = s:i
  elseif s:sym_row == 0 && s:ln =~# 'app::run()'
    let s:sym_row = s:i
  endif
endfor
let s:res.fold_sec_hdr = vice#size#foldexpr(s:sec_hdr_row)
let s:res.fold_sec_item = vice#size#foldexpr(s:sec_item_row)
let s:res.fold_ns = vice#size#foldexpr(s:ns_row)
let s:res.fold_sym = vice#size#foldexpr(s:sym_row)

" Same basename in a different directory must open a distinct buffer without clobbering.
ViceSize dir_b/app.elf
let s:sbuf2 = bufnr('%')
call s:wait('type(get(vice#size#get_state(s:sbuf2), "last_result", v:null)) == v:t_dict', 5000)
let s:res.distinct_bufs = s:sbuf2 != s:sbuf
let s:res.bin_a = get(vice#size#get_state(s:sbuf), 'bin_path', '')
let s:res.bin_b = get(vice#size#get_state(s:sbuf2), 'bin_path', '')

" RPC error clears row_map and renders error line.
ViceSize fail_size.elf
let s:ebuf = bufnr('%')
call s:wait('join(getbufline(s:ebuf, 1, "$"), "\n") =~# "vice size error:"', 5000)
let s:res.err_line = getbufline(s:ebuf, 1, 1)[0]
let s:res.err_row_map_empty = empty(get(vice#size#get_state(s:ebuf), 'row_map', {}))

" Switch back to first size buffer and press open_current() (<CR>) on app::run().
execute 'buffer ' . s:sbuf
call cursor(s:sym_row, 1)
let s:res.opened_sym = vice#size#open_current()
call s:wait('get(b:, "vice_status", "") =~# "^inspect-bin:"', 5000)
let s:res.inspect_status = get(b:, 'vice_status', '')

execute 'call win_gotoid(' . bufwinid(s:sbuf) . ')'
only
execute 'normal q'
let s:res.wiped_empty = empty(vice#size#get_state(s:sbuf)) && !bufexists(s:sbuf)

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["cmd_ok"] and res["plug_ok"], res
    assert res["foldmethod"] == "expr", res
    assert res["fold_sec_hdr"] == ">1", res
    assert res["fold_sec_item"] == "1", res
    assert res["fold_ns"] == ">2", res
    assert res["fold_sym"] == "2", res
    assert res["distinct_bufs"] == 1, res
    assert res["bin_a"].replace("\\", "/").endswith("dir_a/app.elf") and res["bin_b"].replace(
        "\\", "/"
    ).endswith("dir_b/app.elf"), res
    assert "vice size error: fake size failure" in res["err_line"], res
    assert res["err_row_map_empty"] == 1, res
    assert any("== Sections" in line for line in res["lines"]), res
    assert any("app::run()" in line for line in res["lines"]), res
    assert res["opened_sym"] == "_ZN3app3runEv", res
    assert "inspect-bin:" in res["inspect_status"], res
    assert res["wiped_empty"] == 1, res


def test_headless_nvim_dap_pc_highlight(tmp_path: Path) -> None:
    """Optional lua/vice/dap.lua handles PC highlight, addr matching, setup persistence & cleanup."""
    out_json = tmp_path / "nvim_dap_pc.json"
    script_path = tmp_path / "run_nvim_dap_pc.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
let g:_t_src = s:src_buf
ViceOpen
call s:wait('!empty(vice#core#get_session(s:src_buf)) && type(values(vice#core#get_session(s:src_buf).mirrors)[0].last_result) == v:t_dict', 5000)
let s:pane = values(vice#core#get_session(s:src_buf).mirrors)[0]
let s:dst_buf = s:pane.dst_bufnr
let g:_t_dst = s:dst_buf
let s:s2a = s:pane.last_result.mappings.source_to_asm
let s:mapped_src = str2nr(sort(keys(s:s2a), {a, b -> str2nr(a) - str2nr(b)})[0])
let g:_t_line = s:mapped_src
let s:mapped_asm = s:s2a[string(s:mapped_src)]
let s:res.expected_asm = s:mapped_asm

" Create a stripped :ViceInspectBin disassembly buffer (empty mappings, address lines only).
rightbelow vnew
setlocal buftype=nofile bufhidden=wipe filetype=asm
call setline(1, ['  401000: mov eax, edi', '  401002: ret'])
let b:vice_inspect_src_bufnr = s:src_buf
let b:vice_inspect_mappings = {}
let s:insp_buf = bufnr('%')
let g:_t_insp = s:insp_buf

lua << EOF
local hl_ns = vim.api.nvim_create_namespace("vice_highlights")
local pc_ns = vim.api.nvim_create_namespace("vice_debug_pc")
_G._vice_dap_stub = { listeners = { after = {} } }
package.loaded["dap"] = _G._vice_dap_stub

-- setup({ dap_highlight = false }) persists across unrelated setup() calls.
local vice = require("vice")
local vice_dap = require("vice.dap")
vice.setup({ dap_highlight = false })
vim.g._t_after_disable = vice_dap.is_attached() and 1 or 0
vice.setup({ syntax = "att" })
vim.g._t_after_other_opt = vice_dap.is_attached() and 1 or 0
vice.setup({ dap_highlight = true })
vim.g._t_attached = vice_dap.is_attached() and 1 or 0

vim.g._t_hl_before = #vim.api.nvim_buf_get_extmarks(vim.g._t_dst, hl_ns, 0, -1, {})
local src_path = vim.fn.fnamemodify(vim.fn.bufname(vim.g._t_src), ":p")
_G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"](nil, {
  stackFrames = {
    { source = { path = src_path }, line = vim.g._t_line }
  }
})
EOF
call s:wait('!empty(vice#debug#get_state())', 3000)
let s:res.after_disable = g:_t_after_disable
let s:res.after_other_opt = g:_t_after_other_opt
let s:res.attached = g:_t_attached
let s:res.hl_before = g:_t_hl_before
let s:res.pc_marks = luaeval('#vim.api.nvim_buf_get_extmarks(vim.g._t_dst, vim.api.nvim_create_namespace("vice_debug_pc"), 0, -1, {})')
let s:res.hl_after = luaeval('#vim.api.nvim_buf_get_extmarks(vim.g._t_dst, vim.api.nvim_create_namespace("vice_highlights"), 0, -1, {})')
let s:res.pc_lines = get(get(vice#debug#get_state(), string(s:dst_buf), {}), 'lines', [])

" Malformed payloads must not error or clobber active PC state.
lua << EOF
local st = _G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"]
st(nil, nil)
st(nil, {})
st(nil, { stackFrames = {} })
st(nil, { stackFrames = { { line = 0 / 0 } } })
st(nil, { stackFrames = { { line = math.huge } } })
EOF
sleep 50m
let s:res.pc_marks_after_bad = luaeval('#vim.api.nvim_buf_get_extmarks(vim.g._t_dst, vim.api.nvim_create_namespace("vice_debug_pc"), 0, -1, {})')

" instructionPointerReference highlights stripped :ViceInspectBin disassembly buffer.
lua << EOF
local src_path = vim.fn.fnamemodify(vim.fn.bufname(vim.g._t_src), ":p")
_G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"](nil, {
  stackFrames = {
    { source = { path = src_path }, line = 0, instructionPointerReference = "0x401002" }
  }
})
EOF
call s:wait('has_key(vice#debug#get_state(), string(s:insp_buf))', 3000)
let s:res.insp_pc_lines = get(get(vice#debug#get_state(), string(s:insp_buf), {}), 'lines', [])

" event_terminated and event_exited clear active PC highlights.
lua << EOF
_G._vice_dap_stub.listeners.after.event_terminated["vice_debug_pc"]()
EOF
call s:wait('empty(vice#debug#get_state())', 3000)
let s:res.state_after_terminated = empty(vice#debug#get_state())

lua << EOF
local src_path = vim.fn.fnamemodify(vim.fn.bufname(vim.g._t_src), ":p")
_G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"](nil, {
  stackFrames = {
    { source = { path = src_path }, line = vim.g._t_line }
  }
})
EOF
call s:wait('!empty(vice#debug#get_state())', 3000)
lua << EOF
_G._vice_dap_stub.listeners.after.event_exited["vice_debug_pc"]()
EOF
call s:wait('empty(vice#debug#get_state())', 3000)
let s:res.state_after_exited = empty(vice#debug#get_state())

" detach() immediately clears active PC extmarks and ignores queued callbacks.
lua << EOF
local src_path = vim.fn.fnamemodify(vim.fn.bufname(vim.g._t_src), ":p")
_G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"](nil, {
  stackFrames = {
    { source = { path = src_path }, line = vim.g._t_line }
  }
})
EOF
call s:wait('!empty(vice#debug#get_state())', 3000)
lua << EOF
local src_path = vim.fn.fnamemodify(vim.fn.bufname(vim.g._t_src), ":p")
_G._vice_dap_stub.listeners.after.stackTrace["vice_debug_pc"](nil, {
  stackFrames = {
    { source = { path = src_path }, line = 0, instructionPointerReference = "0x401000" }
  }
})
require("vice.dap").detach()
EOF
sleep 50m
let s:res.detached = !luaeval('require("vice.dap").is_attached()')
let s:res.pc_after_detach = luaeval('#vim.api.nvim_buf_get_extmarks(vim.g._t_dst, vim.api.nvim_create_namespace("vice_debug_pc"), 0, -1, {})')
let s:res.insp_after_detach = luaeval('#vim.api.nvim_buf_get_extmarks(vim.g._t_insp, vim.api.nvim_create_namespace("vice_debug_pc"), 0, -1, {})')

" BufWipeout on stripped inspect buffer cleans up vice#debug#get_state().
call vice#debug#set_pc(s:src_buf, 0, '0x401000')
let s:res.has_insp_before_wipe = has_key(vice#debug#get_state(), string(s:insp_buf))
execute 'bwipeout! ' . s:insp_buf
let s:res.has_insp_after_wipe = has_key(vice#debug#get_state(), string(s:insp_buf))

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        "nvim",
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["after_disable"] == 0 and res["after_other_opt"] == 0, res
    assert res["attached"] == 1 and res["detached"] == 1, res
    assert res["pc_marks"] == len(res["expected_asm"]) and res["pc_marks"] > 0, res
    assert res["pc_marks_after_bad"] == res["pc_marks"], res
    assert res["pc_lines"] == res["expected_asm"], res
    assert res["hl_after"] == res["hl_before"], res
    assert res["insp_pc_lines"] == [2], res
    assert res["state_after_terminated"] == 1 and res["state_after_exited"] == 1, res
    assert res["pc_after_detach"] == 0 and res["insp_after_detach"] == 0, res
    assert res["has_insp_before_wipe"] == 1 and res["has_insp_after_wipe"] == 0, res


def test_headless_vim_termdebug_pc_highlight(tmp_path: Path) -> None:
    """Classic Vim :Termdebug debugPC sign syncs, moves, disables, and cleans up on wipe."""
    out_json = tmp_path / "vim_termdebug_pc.json"
    script_path = tmp_path / "run_vim_termdebug_pc.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
ViceOpen
call s:wait('!empty(vice#core#get_session(s:src_buf)) && type(values(vice#core#get_session(s:src_buf).mirrors)[0].last_result) == v:t_dict', 5000)
let s:pane = values(vice#core#get_session(s:src_buf).mirrors)[0]
let s:dst_buf = s:pane.dst_bufnr
let s:s2a = s:pane.last_result.mappings.source_to_asm
let s:sorted_keys = sort(keys(s:s2a), {a, b -> str2nr(a) - str2nr(b)})
let s:mapped_src = str2nr(s:sorted_keys[0])
let s:mapped_asm = s:s2a[string(s:mapped_src)]
let s:res.expected_asm = s:mapped_asm
let s:mapped_src2 = len(s:sorted_keys) > 1 ? str2nr(s:sorted_keys[1]) : s:mapped_src
let s:res.expected_asm2 = s:s2a[string(s:mapped_src2)]

" Fast path no-op before debugPC is defined.
let s:res.noop_rc = vice#debug#sync_termdebug_pc()

" Stub :Termdebug debugPC sign on mapped source line and trigger TermdebugStopPost.
call sign_define('debugPC', {'text': '>>', 'linehl': 'Search'})
call sign_place(901, 'TermDebug', 'debugPC', s:src_buf, {'lnum': s:mapped_src, 'priority': 110})
doautocmd User TermdebugStopPost
let s:placed = sign_getplaced(s:dst_buf, {'group': 'vice_debug_pc'})
let s:signs_on = !empty(s:placed) ? get(s:placed[0], 'signs', []) : []
let s:res.sign_count = len(s:signs_on)
let s:res.sign_names = map(copy(s:signs_on), {_, s -> s.name})
let s:res.sign_lnums = sort(map(copy(s:signs_on), {_, s -> s.lnum}), {a, b -> a - b})

" Moving debugPC to a second mapped line updates the mirror sign (Termdebug unplaces first).
call sign_unplace('TermDebug', {'buffer': s:src_buf, 'id': 901})
call sign_place(901, 'TermDebug', 'debugPC', s:src_buf, {'lnum': s:mapped_src2, 'priority': 110})
doautocmd User TermdebugStopPost
let s:placed2 = sign_getplaced(s:dst_buf, {'group': 'vice_debug_pc'})
let s:signs2 = !empty(s:placed2) ? get(s:placed2[0], 'signs', []) : []
let s:res.sign_lnums2 = sort(map(copy(s:signs2), {_, s -> s.lnum}), {a, b -> a - b})

" Disabling g:vice_termdebug_highlight clears active mirror highlight immediately.
let g:vice_termdebug_highlight = 0
call vice#debug#sync_termdebug_pc()
let s:placed_dis = sign_getplaced(s:dst_buf, {'group': 'vice_debug_pc'})
let s:res.sign_count_disabled = !empty(s:placed_dis) ? len(get(s:placed_dis[0], 'signs', [])) : 0
let g:vice_termdebug_highlight = 1

" Removing debugPC clears mirror highlight on next stop event.
call sign_unplace('TermDebug', {'buffer': s:src_buf})
call sign_place(901, 'TermDebug', 'debugPC', s:src_buf, {'lnum': s:mapped_src, 'priority': 110})
doautocmd User TermdebugStopPost
call sign_unplace('TermDebug', {'buffer': s:src_buf})
doautocmd User TermdebugStopPost
let s:placed_after = sign_getplaced(s:dst_buf, {'group': 'vice_debug_pc'})
let s:res.sign_count_after = !empty(s:placed_after) ? len(get(s:placed_after[0], 'signs', [])) : 0
let s:res.state_after_empty = empty(vice#debug#get_state())

" BufWipeout on dst_buf cleans up vice#debug#get_state().
call sign_place(901, 'TermDebug', 'debugPC', s:src_buf, {'lnum': s:mapped_src, 'priority': 110})
doautocmd User TermdebugStopPost
let s:res.has_dst_before_wipe = has_key(vice#debug#get_state(), string(s:dst_buf))
execute 'bwipeout! ' . s:dst_buf
let s:res.has_dst_after_wipe = has_key(vice#debug#get_state(), string(s:dst_buf))

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        "vim",
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert res["noop_rc"] == 0, res
    assert res["sign_count"] == len(res["expected_asm"]) and res["sign_count"] > 0, res
    assert all(n == "ViceDebugPCSign" for n in res["sign_names"]), res
    assert res["sign_lnums"] == sorted(res["expected_asm"]), res
    assert res["sign_lnums2"] == sorted(res["expected_asm2"]), res
    assert res["sign_count_disabled"] == 0, res
    assert res["sign_count_after"] == 0 and res["state_after_empty"] == 1, res
    assert res["has_dst_before_wipe"] == 1 and res["has_dst_after_wipe"] == 0, res


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_trust_discovery_and_rpc_error_status(editor: str, tmp_path: Path) -> None:
    """Verify :ViceTrust discovery (fallback + RPC), notifications, and RPC error status."""
    proj_preset = tmp_path / "proj_preset"
    (proj_preset / "src").mkdir(parents=True)
    src_preset = proj_preset / "src" / "app.cpp"
    src_preset.write_text("int f() { return 1; }\n", encoding="utf-8")
    db_preset = proj_preset / "out" / "build" / "x64-debug" / "compile_commands.json"
    db_preset.parent.mkdir(parents=True)
    db_preset.write_text("[]", encoding="utf-8")

    proj_cmake = tmp_path / "proj_cmake"
    proj_cmake.mkdir(parents=True)
    src_cmake = proj_cmake / "main.cpp"
    src_cmake.write_text("int g() { return 2; }\n", encoding="utf-8")
    db_cmake = proj_cmake / "cmake-build-debug" / "compile_commands.json"
    db_cmake.parent.mkdir(parents=True)
    db_cmake.write_text("[]", encoding="utf-8")

    out_json = tmp_path / f"{editor}_trust_and_rpc_err.json"
    script_path = tmp_path / f"run_{editor}_trust_and_rpc_err.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}

let s:poll_got = {'done': 0, 'path': '', 'count': 0}
function! s:get_trust_state() abort
  let s:poll_got = {'done': 0, 'path': '', 'count': 0}
  call vice#rpc#request('last_trust', {}, {err, res -> extend(s:poll_got, {'done': 1, 'path': type(res) == v:t_dict ? get(res, 'path', '') : '', 'count': type(res) == v:t_dict ? get(res, 'count', 0) : 0})})
  call s:wait('s:poll_got.done == 1', 2000)
  return deepcopy(s:poll_got)
endfunction

function! s:poll_trust_count(min_count) abort
  let l:waited = 0
  while l:waited < 3000
    let l:st = s:get_trust_state()
    if l:st.count >= a:min_count
      return l:st
    endif
    sleep 20m
    let l:waited += 20
  endwhile
  return s:get_trust_state()
endfunction

function! s:set_discover(payload) abort
  let s:poll_got = {'done': 0}
  call vice#rpc#request('set_discover_untrusted', a:payload, {err, res -> extend(s:poll_got, {'done': 1})})
  call s:wait('s:poll_got.done == 1', 2000)
endfunction

" 1a. :ViceTrust fallback (-32601) finds out/build/<preset>/compile_commands.json.
execute 'edit ' . fnameescape($VICE_TEST_SRC)
ViceTrust
let s:st1 = s:poll_trust_count(1)
let s:res.trusted_preset = substitute(s:st1.path, '\\', '/', 'g')

" 1b. :ViceTrust fallback (-32601) finds cmake-build-debug/compile_commands.json.
execute 'edit ' . fnameescape($VICE_TEST_CMAKE_SRC)
ViceTrust
let s:st2 = s:poll_trust_count(2)
let s:res.trusted_cmake = substitute(s:st2.path, '\\', '/', 'g')

" 1c. RPC discover_untrusted with multiple untrusted entries picks untrusted[0] and notes next.
let s:first_u = $VICE_TEST_FIRST_UNTRUSTED
let s:second_u = $VICE_TEST_SECOND_UNTRUSTED
call s:set_discover({'result': {'untrusted': [s:first_u, s:second_u], 'candidates': [s:first_u, s:second_u]}})
execute 'edit ' . fnameescape($VICE_TEST_SRC)
ViceTrust
let s:st3 = s:poll_trust_count(3)
let s:res.trusted_multi = substitute(s:st3.path, '\\', '/', 'g')
sleep 50m
let s:res.messages_multi = execute('messages')

" 1d. RPC discover_untrusted returning all-trusted sends NO trust request.
call s:set_discover({'result': {'untrusted': [], 'candidates': [s:first_u]}})
ViceTrust
sleep 150m
let s:res.count_after_all_trusted = s:get_trust_state().count
let s:res.messages_all_trusted = execute('messages')

" 1e. Non--32601 RPC error does NOT fall back to s:find_trust_candidate or send trust.
call s:set_discover({'error': {'code': -32603, 'message': 'discover boom'}})
ViceTrust
sleep 150m
let s:res.count_after_discover_err = s:get_trust_state().count
let s:res.messages_discover_err = execute('messages')

" 2. on_compile_response stale filtering, RPC errors, and cancelled latest request.
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src_buf = bufnr('%')
ViceOpen
call s:wait('!empty(vice#core#get_session(s:src_buf)) && type(values(vice#core#get_session(s:src_buf).mirrors)[0].last_result) == v:t_dict', 5000)
let s:pane = values(vice#core#get_session(s:src_buf).mirrors)[0]
let s:dst_buf = s:pane.dst_bufnr
let s:tick = s:pane.last_tick
let s:req_id = s:pane.last_request_id

" 2a. Stale RPC error (older tick) must NOT clobber newer in-flight compiling=1.
let s:pane.compiling = 1
let s:pane.stale = 0
let s:res.status_before = vice#view#update_pane_status(s:pane)
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick - 1, {'code': -32603, 'message': 'old boom'}, v:null, s:req_id)
let s:res.compiling_after_stale_tick_err = s:pane.compiling
let s:res.stale_after_stale_tick_err = s:pane.stale
let s:res.status_after_stale_tick_err = getbufvar(s:dst_buf, 'vice_status', '')

" 2b. Stale same-tick RPC error (older request_id) must NOT clobber newer in-flight compiling=1.
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick, {'code': -32603, 'message': 'old req'}, v:null, s:req_id - 1)
let s:res.compiling_after_stale_req_err = s:pane.compiling
let s:res.stale_after_stale_req_err = s:pane.stale

" 2c. Latest cancelled RPC error (-32800) resets compiling=0 and clears […].
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick, {'code': -32800, 'message': 'cancelled'}, v:null, s:req_id)
let s:res.compiling_after_latest_cancel = s:pane.compiling
let s:res.status_after_latest_cancel = getbufvar(s:dst_buf, 'vice_status', '')

" 2d. Latest Schema v1.x error_kind='cancelled' resets compiling=0 and clears […].
let s:pane.compiling = 1
call vice#view#update_pane_status(s:pane)
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick, v:null, {'ok': 0, 'error_kind': 'cancelled', 'buffer_tick': s:tick, 'request_id': s:req_id}, s:req_id)
let s:res.compiling_after_kind_cancel = s:pane.compiling
let s:res.status_after_kind_cancel = getbufvar(s:dst_buf, 'vice_status', '')

" 2e. Latest real RPC error clears compiling, marks stale, and sets STALE: rpc_error.
let s:pane.compiling = 1
let s:pane.stale = 0
call vice#view#update_pane_status(s:pane)
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick, {'code': -32603, 'message': 'boom'}, v:null, s:req_id)
let s:res.compiling_after_err = s:pane.compiling
let s:res.stale_after_err = s:pane.stale
let s:res.status_after_err = getbufvar(s:dst_buf, 'vice_status', '')

" 2f. Latest non-dict response clears compiling, marks stale, and sets STALE: rpc_error.
let s:pane.compiling = 1
let s:pane.stale = 0
call vice#view#update_pane_status(s:pane)
call vice#view#on_compile_response(s:src_buf, s:pane.pane_id, s:tick, v:null, v:null, s:req_id)
let s:res.compiling_after_nondict = s:pane.compiling
let s:res.stale_after_nondict = s:pane.stale
let s:res.status_after_nondict = getbufvar(s:dst_buf, 'vice_status', '')

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=src_preset,
        extra_env={
            "VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE),
            "VICE_TEST_CMAKE_SRC": str(src_cmake),
            "VICE_TEST_FIRST_UNTRUSTED": str(db_preset),
            "VICE_TEST_SECOND_UNTRUSTED": str(db_cmake),
        },
    )
    assert Path(str(res["trusted_preset"])).resolve() == db_preset.resolve(), res
    assert Path(str(res["trusted_cmake"])).resolve() == db_cmake.resolve(), res
    assert Path(str(res["trusted_multi"])).resolve() == db_preset.resolve(), res
    assert "1 of 2" in str(res["messages_multi"]), res
    assert db_cmake.name in str(res["messages_multi"]), res
    assert res["count_after_all_trusted"] == 3, res
    assert "already trusted" in str(res["messages_all_trusted"]), res
    assert res["count_after_discover_err"] == 3, res
    assert "discover boom" in str(res["messages_discover_err"]), res

    assert "…" in str(res["status_before"]), res
    assert res["compiling_after_stale_tick_err"] == 1, res
    assert res["stale_after_stale_tick_err"] == 0, res
    assert "…" in str(res["status_after_stale_tick_err"]), res
    assert res["compiling_after_stale_req_err"] == 1, res
    assert res["stale_after_stale_req_err"] == 0, res
    assert res["compiling_after_latest_cancel"] == 0, res
    assert "…" not in str(res["status_after_latest_cancel"]), res
    assert res["compiling_after_kind_cancel"] == 0, res
    assert "…" not in str(res["status_after_kind_cancel"]), res
    assert res["compiling_after_err"] == 0, res
    assert res["stale_after_err"] == 1, res
    assert "…" not in str(res["status_after_err"]), res
    assert "STALE: rpc_error" in str(res["status_after_err"]), res
    assert res["compiling_after_nondict"] == 0, res
    assert res["stale_after_nondict"] == 1, res
    assert "…" not in str(res["status_after_nondict"]), res
    assert "STALE: rpc_error" in str(res["status_after_nondict"]), res


def test_headless_vim_cursor_moved_does_not_eagerly_autoload_core(tmp_path: Path) -> None:
    """Classic Vim CursorMoved stays lazy when inactive and engages when core + Termdebug exist."""
    src = tmp_path / "plain.c"
    src.write_text("int a = 1;\nint b = 2;\n", encoding="utf-8")

    # Instance 1: inactive Vim (no vice session, no :Termdebug).
    out_inactive = tmp_path / "vim_lazy_inactive.json"
    script_inactive = tmp_path / "run_vim_lazy_inactive.vim"
    script_inactive.write_text(
        r"""
set nocompatible
execute 'set rtp+=' . fnameescape($VICE_TEST_REPO)
runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
normal! j
normal! k
doautocmd CursorMoved

let s:scripts = execute('scriptnames')
let s:res = {
      \ 'has_loaded_core': exists('g:vice_loaded_core'),
      \ 'core_in_scripts': s:scripts =~# 'autoload[/\\]vice[/\\]core\.vim' ? 1 : 0,
      \ 'debug_in_scripts': s:scripts =~# 'autoload[/\\]vice[/\\]debug\.vim' ? 1 : 0,
      \ }

" Even after TermdebugStopPost fires without any vice session, core.vim stays unloaded.
doautocmd User TermdebugStopPost
let s:scripts2 = execute('scriptnames')
let s:res.core_after_stoppost = s:scripts2 =~# 'autoload[/\\]vice[/\\]core\.vim' ? 1 : 0

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res_inactive = _run_editor_script("vim", script_inactive, out_inactive, source_file=src)
    assert res_inactive["has_loaded_core"] == 0, res_inactive
    assert res_inactive["core_in_scripts"] == 0, res_inactive
    assert res_inactive["debug_in_scripts"] == 0, res_inactive
    assert res_inactive["core_after_stoppost"] == 0, res_inactive

    # Instance 2: fresh Vim where TermdebugStopPost has NEVER fired; CursorMoved itself
    # autoloads debug.vim once g:vice_loaded_core and :Termdebug are active.
    out_active = tmp_path / "vim_lazy_active.json"
    script_active = tmp_path / "run_vim_lazy_active.vim"
    script_active.write_text(
        r"""
set nocompatible
execute 'set rtp+=' . fnameescape($VICE_TEST_REPO)
runtime plugin/vice.vim

execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:before = execute('scriptnames')
command! Termdebug echo 1
let g:vice_loaded_core = 1
call sign_define('debugPC', {'text': '>>', 'linehl': 'Search'})
doautocmd CursorMoved
let s:after = execute('scriptnames')
let s:res = {
      \ 'debug_before': s:before =~# 'autoload[/\\]vice[/\\]debug\.vim' ? 1 : 0,
      \ 'debug_after': s:after =~# 'autoload[/\\]vice[/\\]debug\.vim' ? 1 : 0,
      \ }

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res_active = _run_editor_script("vim", script_active, out_active, source_file=src)
    assert res_active["debug_before"] == 0, res_active
    assert res_active["debug_after"] == 1, res_active


@pytest.mark.parametrize("editor", ["nvim", "vim"])
def test_headless_editor_vice_17_4_2_parity_ergonomics(editor: str, tmp_path: Path) -> None:
    """Verify 17.4.2 highlight override survival, nomodeline, q maps, health notes, passes cleanup & Vim 8.2 toggle warnings."""
    out_json = tmp_path / f"{editor}_17_4_2.json"
    script_path = tmp_path / f"run_{editor}_17_4_2.vim"
    script_path.write_text(
        _FAKE_WORKER_PRELUDE
        + r"""
let s:res = {}

" 1. Highlight override survival across OptionSet background (light <-> dark).
set background=dark
call vice#compat#define_default_highlights(0)
highlight ViceLine1 ctermbg=200 guibg=#ff00ff
highlight! link ViceDiffAdd Search
set background=light
doautocmd OptionSet background
let s:res.hl1_light = execute('silent highlight ViceLine1')
let s:res.hl2_light = execute('silent highlight ViceLine2')
let s:res.diffadd_light = execute('silent highlight ViceDiffAdd')
set background=dark
doautocmd OptionSet background
let s:res.hl1_dark = execute('silent highlight ViceLine1')
let s:res.hl2_dark = execute('silent highlight ViceLine2')

" 2. ViceDebugPC sign_text parity.
if has('nvim')
  let s:tbuf = nvim_create_buf(v:false, v:true)
  call nvim_buf_set_lines(s:tbuf, 0, -1, v:false, ['nop'])
  call vice#compat#set_debug_pc(s:tbuf, [1])
  let s:dmarks = nvim_buf_get_extmarks(s:tbuf, nvim_create_namespace('vice_debug_pc'), 0, -1, {'details': v:true})
  let s:res.debug_pc_text = !empty(s:dmarks) ? trim(get(s:dmarks[0][3], 'sign_text', '')) : ''
  execute 'bwipeout! ' . s:tbuf
else
  call vice#compat#ensure_signs_defined()
  let s:ddef = sign_getdefined('ViceDebugPCSign')
  let s:res.debug_pc_text = !empty(s:ddef) ? get(s:ddef[0], 'text', '') : ''
endif

" 3. Open source, :ViceOpen, and check nomodeline + q map.
execute 'edit ' . fnameescape($VICE_TEST_SRC)
let s:src = bufnr('%')
ViceOpen gcc
call s:wait('!empty(vice#core#get_session(s:src)) && !empty(vice#core#get_session(s:src).mirrors)', 5000)
let s:sess = vice#core#get_session(s:src)
let s:pid = keys(s:sess.mirrors)[0]
let s:dst = s:sess.mirrors[s:pid].dst_bufnr
call s:wait('type(vice#core#get_session(s:src).mirrors[s:pid].last_result) == v:t_dict', 5000)
let s:res.mirror_modeline = getbufvar(s:dst, '&modeline')
call win_gotoid(bufwinid(s:dst))
let s:res.mirror_q_map = !empty(maparg('q', 'n'))

" 4. Strict s:to_int() coercion in goto_inlined_source() with string file_id/line & invalid file_id.
let s:sess.mirrors[s:pid].last_result.mappings.asm_to_source['1'] = {'file_id': 'bad', 'line': '3'}
let s:sess.mirrors[s:pid].last_result.files = [$VICE_TEST_SRC]
call cursor(1, 1)
let s:res.goto_bad_fid = vice#view#goto_inlined_source()
let s:sess.mirrors[s:pid].last_result.mappings.asm_to_source['1'] = {'file_id': '0', 'line': '3'}
let s:res.goto_inlined_ok = vice#view#goto_inlined_source()
let s:res.goto_inlined_line = line('.')
call win_gotoid(bufwinid(s:src))

" 5. Vim 8.2 virtual-text toggle fallback warnings (simulate has_virtual_text() == 0).
function! vice#compat#has_virtual_text() abort
  return 0
endfunction
let g:vice_show_jumps = 0
let g:vice_show_inlined = 0
let s:sess.show_metrics = 0
messages clear
let s:res.t_metrics = vice#view#toggle_metrics()
let s:res.t_jumps = vice#view#toggle_jumps()
let s:res.t_inlined = vice#view#toggle_inlined()
let s:res.t_flags_zero = !s:sess.show_metrics && !g:vice_show_jumps && !g:vice_show_inlined
let s:res.t_messages = execute('messages')

" 6. Read-only :ViceContext! buffer has nomodeline, nomodifiable, q map.
call win_gotoid(bufwinid(s:src))
1,3ViceContext!
let s:cbuf = bufnr('%')
let s:res.ctx_name = bufname(s:cbuf)
let s:res.ctx_modeline = getbufvar(s:cbuf, '&modeline')
let s:res.ctx_modifiable = getbufvar(s:cbuf, '&modifiable')
let s:res.ctx_q_map = !empty(maparg('q', 'n'))
bwipeout!

" 7. :ViceCheckHealth opens vice://health with multi-line notes split cleanly, nomodeline, q map.
function! vice#bootstrap#collect_health() abort
  return {
        \ 'editor': has('nvim') ? 'neovim' : 'vim',
        \ 'platform': 'linux',
        \ 'plugin_root': '/tmp/vice',
        \ 'engine': {'ok': 1, 'mode': 'module', 'argv': ['python3', '-m', 'vice_core', 'serve'], 'python': 'python3', 'python_version': '3.11', 'notes': ["skipped python3.10: too old\nsecond detail"], 'error': ''},
        \ 'compilers': [{'id': 'gcc', 'available': 1, 'target': 'x86_64-linux-gnu', 'executable': '/usr/bin/gcc'}],
        \ 'demanglers': {},
        \ 'plugin_errors': [],
        \ 'config_errors': [],
        \ 'cli_error': '',
        \ }
endfunction
let s:hbuf = vice#bootstrap#check_health()
let s:res.health_lines = getbufline(s:hbuf, 1, '$')
let s:res.health_modeline = getbufvar(s:hbuf, '&modeline')
let s:res.health_modifiable = getbufvar(s:hbuf, '&modifiable')
let s:res.health_q_map = !empty(maparg('q', 'n'))
execute 'bwipeout! ' . s:hbuf

" 8. :ViceCompilers opens vice://compilers with nomodeline, q map.
call win_gotoid(bufwinid(s:src))
ViceCompilers
call s:wait('bufnr("^vice://compilers$") != -1', 5000)
let s:compbuf = bufnr('^vice://compilers$')
let s:res.comp_modeline = getbufvar(s:compbuf, '&modeline')
let s:res.comp_modifiable = getbufvar(s:compbuf, '&modifiable')
call win_gotoid(bufwinid(s:compbuf))
let s:res.comp_q_map = !empty(maparg('q', 'n'))
execute 'bwipeout! ' . s:compbuf

" 9. :VicePasses clears stale passes on error/cancel, splits multi-line error, & BufWipeout cleans up.
call win_gotoid(bufwinid(s:src))
VicePasses -O2
call s:wait('len(get(vice#passes#state(), "passes", [])) == 2', 5000)
let s:pst = vice#passes#state()
let s:plist = s:pst.list_bufnr
let s:pir = s:pst.ir_bufnr
let s:res.passes_modeline = getbufvar(s:plist, '&modeline') == 0 && getbufvar(s:pir, '&modeline') == 0
VicePasses --vice-force-error
call s:wait('getbufvar(s:pir, "vice_passes_status", "") ==# "error"', 5000)
let s:res.passes_err_lines = getbufline(s:pir, 1, '$')
let s:res.passes_err_cleared = empty(vice#passes#state().passes) && vice#passes#state().selected_idx == -1
let s:res.passes_list_cleared = getbufline(s:plist, 1, '$') == ['']
VicePasses --vice-cancel
call s:wait('getbufvar(s:pir, "vice_passes_status", "") ==# "cancelled"', 5000)
let s:res.passes_cancel_line = getbufline(s:pir, 1, 1)[0]
execute 'bwipeout! ' . s:plist
let s:pst_after = vice#passes#state()
let s:res.passes_wiped = s:pst_after.list_bufnr == -1 && s:pst_after.ir_bufnr == -1 && !bufexists(s:pir)
let s:res.passes_augroups_cleared = !exists('#VicePassesList') && !exists('#VicePassesIr')

call writefile([json_encode(s:res)], $VICE_TEST_OUT)
qa!
""",
        encoding="utf-8",
    )
    res = _run_editor_script(
        editor,
        script_path,
        out_json,
        source_file=REMARKS_SRC,
        extra_env={"VICE_FAKE_COMPILE_FIXTURE": str(REMARKS_COMPILE_FIXTURE)},
    )
    assert "ff00ff" in res["hl1_light"] and "ff00ff" in res["hl1_dark"], res
    assert "links to Search" in res["diffadd_light"], res
    assert "e6f7e6" in res["hl2_light"] and "1a2e22" in res["hl2_dark"], res
    assert res["debug_pc_text"] == "=>", res
    assert res["mirror_modeline"] == 0 and res["mirror_q_map"] == 1, res
    assert res["goto_bad_fid"] == 0, res
    assert res["goto_inlined_ok"] == 1 and res["goto_inlined_line"] == 3, res
    assert res["t_metrics"] == 0 and res["t_jumps"] == 0 and res["t_inlined"] == 0, res
    assert res["t_flags_zero"] == 1, res
    assert "virtual text support" in res["t_messages"], res
    assert "enabled" not in res["t_messages"], res
    assert res["ctx_name"] == "vice://context", res
    assert res["ctx_modeline"] == 0 and res["ctx_modifiable"] == 0 and res["ctx_q_map"] == 1, res
    assert any("skipped python3.10: too old" in line for line in res["health_lines"]), res
    assert any(line == "second detail" for line in res["health_lines"]), res
    assert (
        res["health_modeline"] == 0 and res["health_modifiable"] == 0 and res["health_q_map"] == 1
    ), res
    assert res["comp_modeline"] == 0 and res["comp_modifiable"] == 0 and res["comp_q_map"] == 1, res
    assert res["passes_modeline"] == 1, res
    assert "forced passes error" in res["passes_err_lines"][0], res
    assert res["passes_err_lines"][1] == "second line", res
    assert res["passes_err_cleared"] == 1 and res["passes_list_cleared"] == 1, res
    assert "cancelled" in res["passes_cancel_line"], res
    assert res["passes_wiped"] == 1 and res["passes_augroups_cleared"] == 1, res
