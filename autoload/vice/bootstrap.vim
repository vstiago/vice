" autoload/vice/bootstrap.vim — Zero-install Python 3.11+ engine discovery & health check
" Works identically in Vim 8.2+/9+ and Neovim 0.10+ on Windows and Linux.

let s:script_dir = expand('<sfile>:p:h')
let s:cached_engine = {}
" Negative cache: a failed discovery is remembered for g:vice_bootstrap_retry_s
" seconds (keyed by the relevant settings) so broken setups do not re-run blocking
" system() probes on every debounce tick.
let s:failed_engine = {}
let s:failed_key = ''
let s:failed_until = 0

function! vice#bootstrap#plugin_root() abort
  return fnamemodify(s:script_dir, ':h:h')
endfunction

function! vice#bootstrap#src_dir() abort
  let l:sep = has('win32') ? '\' : '/'
  return vice#bootstrap#plugin_root() . l:sep . 'src'
endfunction

function! vice#bootstrap#reset_cache() abort
  let s:cached_engine = {}
  let s:failed_engine = {}
  let s:failed_key = ''
  let s:failed_until = 0
endfunction

function! vice#bootstrap#is_ms_store_stub(exe_path) abort
  if !has('win32') || empty(a:exe_path)
    return 0
  endif
  return a:exe_path =~? 'WindowsApps[\\/]python3\?\.exe$'
endfunction

function! s:parse_python_version(output) abort
  let l:line = trim(a:output)
  let l:m = matchlist(l:line, '^\(\d\+\)[. \t]\+\(\d\+\)')
  if empty(l:m)
    return []
  endif
  return [str2nr(l:m[1]), str2nr(l:m[2])]
endfunction

function! s:run_system_argv(argv) abort
  if has('nvim')
    return system(a:argv)
  endif
  " Classic Vim <= 9.1 requires a string command for system(); shell-escape each arg safely.
  let l:cmd = join(map(copy(a:argv), 'shellescape(v:val)'), ' ')
  return system(l:cmd)
endfunction

function! s:probe_python(cmd_list) abort
  let l:exe = a:cmd_list[0]
  if !executable(l:exe)
    return {'ok': 0, 'reason': 'not executable'}
  endif
  let l:resolved = exepath(l:exe)
  if vice#bootstrap#is_ms_store_stub(l:resolved)
    return {'ok': 0, 'reason': 'skipped Windows Microsoft Store stub: ' . l:resolved}
  endif

  let l:probe = a:cmd_list + ['-c', 'import sys; print(sys.version_info[0], sys.version_info[1])']
  let l:out = s:run_system_argv(l:probe)
  if v:shell_error != 0
    return {'ok': 0, 'reason': 'probe failed (exit ' . v:shell_error . ')'}
  endif

  let l:ver = s:parse_python_version(l:out)
  if empty(l:ver)
    return {'ok': 0, 'reason': 'unparseable version output'}
  endif
  if l:ver[0] < 3 || (l:ver[0] == 3 && l:ver[1] < 11)
    return {'ok': 0, 'reason': 'Python ' . l:ver[0] . '.' . l:ver[1] . ' < 3.11'}
  endif

  return {
        \ 'ok': 1,
        \ 'exe': l:resolved,
        \ 'version': l:ver[0] . '.' . l:ver[1],
        \ }
endfunction

function! s:build_pythonpath_env() abort
  let l:src = vice#bootstrap#src_dir()
  let l:sep = has('win32') ? ';' : ':'
  let l:existing = exists('$PYTHONPATH') ? $PYTHONPATH : ''
  let l:pp = empty(l:existing) ? l:src : (l:src . l:sep . l:existing)
  return {'PYTHONPATH': l:pp}
endfunction

function! s:engine_settings_key() abort
  return string(get(g:, 'vice_python_cmd', '')) . '|' . string(get(g:, 'vice_prefer_bundled_core', 1))
endfunction

function! vice#bootstrap#resolve_engine() abort
  if !empty(s:cached_engine)
    return copy(s:cached_engine)
  endif
  let l:key = s:engine_settings_key()
  if !empty(s:failed_engine) && s:failed_key ==# l:key && localtime() < s:failed_until
    return copy(s:failed_engine)
  endif
  let l:engine = s:resolve_engine_uncached()
  if get(l:engine, 'ok', 0)
    let s:failed_engine = {}
  else
    let s:failed_engine = l:engine
    let s:failed_key = l:key
    let s:failed_until = localtime() + max([1, get(g:, 'vice_bootstrap_retry_s', 30)])
  endif
  return copy(l:engine)
endfunction

function! s:resolve_engine_uncached() abort

  let l:notes = []

  " 1. Explicit user override (g:vice_python_cmd)
  let l:override = get(g:, 'vice_python_cmd', '')
  if !empty(l:override)
    let l:cmd_list = type(l:override) == v:t_list ? copy(l:override) : [l:override]
    let l:probe = s:probe_python(l:cmd_list)
    if l:probe.ok
      let s:cached_engine = {
            \ 'ok': 1,
            \ 'mode': 'python',
            \ 'argv': l:cmd_list + ['-m', 'vice_core', 'serve'],
            \ 'cli_argv': l:cmd_list + ['-m', 'vice_core'],
            \ 'env': s:build_pythonpath_env(),
            \ 'python': l:probe.exe,
            \ 'python_version': l:probe.version,
            \ 'notes': l:notes,
            \ 'error': '',
            \ }
      return copy(s:cached_engine)
    endif
    let l:err = 'g:vice_python_cmd failed: ' . l:probe.reason
    return {
          \ 'ok': 0,
          \ 'mode': 'none',
          \ 'argv': [],
          \ 'cli_argv': [],
          \ 'env': {},
          \ 'python': '',
          \ 'python_version': '',
          \ 'notes': l:notes + [l:err],
          \ 'error': l:err,
          \ }
  endif

  " 2. Global `vice` CLI on PATH (unless user prefers bundled source)
  if !get(g:, 'vice_prefer_bundled_core', 1) && executable('vice')
    let l:vice_bin = exepath('vice')
    let s:cached_engine = {
          \ 'ok': 1,
          \ 'mode': 'cli',
          \ 'argv': [l:vice_bin, 'serve'],
          \ 'cli_argv': [l:vice_bin],
          \ 'env': {},
          \ 'python': '',
          \ 'python_version': '',
          \ 'notes': l:notes,
          \ 'error': '',
          \ }
    return copy(s:cached_engine)
  endif

  " 3. Zero-install Python 3.11+ discovery running bundled src/vice_core
  let l:candidates = has('win32')
        \ ? [['py', '-3'], ['python'], ['python3']]
        \ : [['python3'], ['python']]

  for l:cand in l:candidates
    let l:probe = s:probe_python(l:cand)
    if l:probe.ok
      let s:cached_engine = {
            \ 'ok': 1,
            \ 'mode': 'python',
            \ 'argv': l:cand + ['-m', 'vice_core', 'serve'],
            \ 'cli_argv': l:cand + ['-m', 'vice_core'],
            \ 'env': s:build_pythonpath_env(),
            \ 'python': l:probe.exe,
            \ 'python_version': l:probe.version,
            \ 'notes': l:notes,
            \ 'error': '',
            \ }
      return copy(s:cached_engine)
    endif
    call add(l:notes, join(l:cand, ' ') . ': ' . l:probe.reason)
  endfor

  " 4. Fallback to global `vice` CLI if Python discovery didn't find >= 3.11
  if executable('vice')
    let l:vice_bin = exepath('vice')
    let s:cached_engine = {
          \ 'ok': 1,
          \ 'mode': 'cli',
          \ 'argv': [l:vice_bin, 'serve'],
          \ 'cli_argv': [l:vice_bin],
          \ 'env': {},
          \ 'python': '',
          \ 'python_version': '',
          \ 'notes': l:notes,
          \ 'error': '',
          \ }
    return copy(s:cached_engine)
  endif

  return {
        \ 'ok': 0,
        \ 'mode': 'none',
        \ 'argv': [],
        \ 'cli_argv': [],
        \ 'env': {},
        \ 'python': '',
        \ 'python_version': '',
        \ 'notes': l:notes,
        \ 'error': 'Python 3.11+ or `vice` CLI not found. Set g:vice_python_cmd or install Python 3.11+.',
        \ }
endfunction

function! vice#bootstrap#collect_health() abort
  call vice#bootstrap#reset_cache()
  let l:engine = vice#bootstrap#resolve_engine()
  let l:report = {
        \ 'editor': has('nvim') ? 'neovim' : 'vim',
        \ 'platform': has('win32') ? 'windows' : (has('macunix') ? 'macos' : 'linux'),
        \ 'plugin_root': vice#bootstrap#plugin_root(),
        \ 'engine': l:engine,
        \ 'compilers': [],
        \ 'demanglers': {},
        \ 'plugin_errors': [],
        \ 'config_errors': [],
        \ 'cli_error': '',
        \ }

  if !l:engine.ok
    return l:report
  endif

  let l:saved_pp = exists('$PYTHONPATH') ? $PYTHONPATH : ''
  let l:had_pp = exists('$PYTHONPATH')
  if has_key(l:engine.env, 'PYTHONPATH')
    let $PYTHONPATH = l:engine.env['PYTHONPATH']
  endif
  try
    let l:out = s:run_system_argv(l:engine.cli_argv + ['list-compilers', '--format', 'json'])
    if v:shell_error == 0
      let l:parsed = json_decode(l:out)
      let l:report.compilers = get(l:parsed, 'compilers', [])
      let l:report.demanglers = get(l:parsed, 'demanglers', {})
      let l:report.plugin_errors = get(l:parsed, 'plugin_errors', [])
      let l:report.config_errors = get(l:parsed, 'config_errors', [])
    else
      let l:report.cli_error = trim(l:out)
    endif
  catch
    let l:report.cli_error = v:exception
  finally
    if l:had_pp
      let $PYTHONPATH = l:saved_pp
    else
      unlet $PYTHONPATH
    endif
  endtry

  return l:report
endfunction

function! vice#bootstrap#check_health() abort
  let l:r = vice#bootstrap#collect_health()
  let l:out = [
        \ '=== vice Health Check ===',
        \ 'Editor:      ' . l:r.editor . ' (' . l:r.platform . ')',
        \ 'Plugin root: ' . l:r.plugin_root,
        \ ]

  if l:r.engine.ok
    call add(l:out, 'Engine:      OK (' . l:r.engine.mode . ') -> ' . join(l:r.engine.argv, ' '))
    if !empty(l:r.engine.python)
      call add(l:out, 'Python:      ' . l:r.engine.python . ' (' . l:r.engine.python_version . ')')
    endif
  else
    call add(l:out, 'Engine:      ERROR — ' . l:r.engine.error)
  endif

  let l:notes = get(l:r.engine, 'notes', [])
  if !empty(l:notes)
    call add(l:out, 'Notes:')
    for l:note in l:notes
      call add(l:out, '  ' . l:note)
    endfor
  endif

  if !empty(l:r.cli_error)
    call add(l:out, 'Probe error: ' . l:r.cli_error)
  endif

  call add(l:out, 'Compilers:')
  if empty(l:r.compilers)
    call add(l:out, '  (none detected)')
  else
    for l:c in l:r.compilers
      let l:status = get(l:c, 'available', 0) ? 'OK     ' : 'MISSING'
      let l:target = empty(get(l:c, 'target', '')) ? '' : (' [' . l:c.target . ']')
      call add(l:out, '  ' . l:status . ' ' . l:c.id . l:target . ' -> ' . get(l:c, 'executable', ''))
    endfor
  endif

  if !empty(l:r.demanglers)
    call add(l:out, 'Demanglers:')
    for [l:dname, l:dpath] in items(l:r.demanglers)
      let l:dstatus = empty(l:dpath) ? 'MISSING' : ('OK      -> ' . l:dpath)
      call add(l:out, '  ' . l:dname . ': ' . l:dstatus)
    endfor
  endif

  for l:cerr in get(l:r, 'config_errors', [])
    call add(l:out, 'Config warning: ' . l:cerr)
  endfor
  for l:perr in get(l:r, 'plugin_errors', [])
    call add(l:out, 'Plugin warning: ' . get(l:perr, 'plugin', '') . ': ' . get(l:perr, 'error', ''))
  endfor

  call add(l:out, '')
  call add(l:out, '; Press q to close.')
  return vice#compat#show_text_pane('vice://health', l:out)
endfunction
