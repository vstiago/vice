# `vice` for Emacs

A thin, zero-external-dependency Emacs (27.1+) client for [`vice`](https://github.com/vstiago/vice) that talks directly to `vice serve` over async UTF-8 NDJSON JSON-RPC 2.0 via `make-process`.

## Prerequisites

Install `vice-core` (Python 3.11+, zero runtime dependencies):

```bash
pip install vice-core
```

## Installation

Add `editors/emacs/` to your `load-path` and require `vice`:

```elisp
(add-to-list 'load-path "/path/to/vice/editors/emacs")
(require 'vice)
```

## Commands

- `M-x vice-open` — open a read-only `*vice: <buffer>*` side window with 16-color bidirectional sync overlays and idle-debounced recompilation.
- `M-x vice-compile` — manually trigger a recompile.
- `M-x vice-set-flags` — update compiler flags for the current buffer and recompile.
- `M-x vice-explain-opcode` — query offline ISA docs via `explain_opcode`.
- `M-x vice-close` — close the output window and remove sync overlays.
- `M-x vice-stop` — terminate the background `vice serve` subprocess.

## Customization

- `vice-command` (default `'("vice" "serve")`)
- `vice-default-compiler` (default `"auto"`)
- `vice-debounce-seconds` (default `0.4`)
- `vice-syntax` (default `"intel"`)
- `vice-demangle` (default `t`)
- `vice-sync-colors` (16-color bidirectional sync overlay palette)

## Tests

```bash
emacs -batch -L editors/emacs -l vice -l vice-test -f ert-run-tests-batch-and-exit
```
