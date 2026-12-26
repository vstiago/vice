" autoload/vice/core.vim — Buffer-scoped multi-pane session manager for vice

let g:vice_loaded_core = 1
let s:sessions = {}
let s:dst_to_pane = {}
let s:inspect_bufs = {}
let s:pane_seq = 0

function! vice#core#get_inspect_buf(src_bufnr) abort
  return get(s:inspect_bufs, string(a:src_bufnr), -1)
endfunction

function! vice#core#all_sessions() abort
  return s:sessions
endfunction

function! vice#core#get_session(bufnr) abort
  let l:key = string(a:bufnr)
  if has_key(s:sessions, l:key)
    return s:sessions[l:key]
  endif
  if has_key(s:dst_to_pane, l:key)
    let l:src_key = string(s:dst_to_pane[l:key].src_bufnr)
    return get(s:sessions, l:src_key, {})
  endif
  return {}
endfunction

function! vice#core#get_pane_for_buf(bufnr) abort
  let l:key = string(a:bufnr)
  if !has_key(s:dst_to_pane, l:key)
    return {}
  endif
  let l:ref = s:dst_to_pane[l:key]
  let l:sess = get(s:sessions, string(l:ref.src_bufnr), {})
  if empty(l:sess)
    return {}
  endif
  return get(l:sess.mirrors, l:ref.pane_id, {})
endfunction

function! s:create_scratch_pane(src_winid, compiler_id, extra_args) abort
  let s:pane_seq += 1
  let l:pane_id = 'pane_' . s:pane_seq

  let l:saved_splitright = &splitright
  let &splitright = 1
  try
    call win_gotoid(a:src_winid)
    vnew
  finally
    let &splitright = l:saved_splitright
  endtry

  let l:dst_bufnr = bufnr('%')
  let l:dst_winid = win_getid()

  setlocal buftype=nofile
  setlocal bufhidden=wipe
  setlocal noswapfile
  setlocal nobuflisted
  setlocal nowrap
  setlocal nomodifiable
  setlocal nomodeline
  setlocal tabstop=8
  if a:compiler_id =~? 'ir$' || a:compiler_id ==? 'llvm-ir'
    setlocal filetype=llvm
  elseif a:compiler_id =~? 'mca$'
    setlocal filetype=text
  elseif a:compiler_id ==? 'wasm' || a:compiler_id ==? 'wat'
    setlocal filetype=wat
  elseif a:compiler_id ==? 'preprocess' || a:compiler_id ==? 'pp' || a:compiler_id ==? 'cpp-e'
    setlocal filetype=cpp
  else
    setlocal filetype=asm
  endif

  let l:label = empty(a:compiler_id) ? 'auto' : a:compiler_id
  let l:buf_name = 'vice://' . l:label . '/' . l:pane_id
  silent! execute 'file ' . fnameescape(l:buf_name)

  let l:flags_str = empty(a:extra_args) ? '' : (' ' . join(a:extra_args, ' '))
  let b:vice_status = l:label . l:flags_str
  let &l:statusline = ' [vice: %{get(b:, "vice_status", "")}]%=%l/%L '

  if get(g:, 'vice_folding', 1)
    setlocal foldmethod=expr
    setlocal foldexpr=vice#view#foldexpr(v:lnum)
    setlocal foldlevel=99
  endif

  nnoremap <buffer> <silent> K    :<C-u>call vice#view#explain_opcode('')<CR>
  nnoremap <buffer> <silent> gd   :<C-u>call vice#view#jump_to_label()<CR>
  nnoremap <buffer> <silent> gD   :<C-u>call vice#view#goto_inlined_source()<CR>
  nnoremap <buffer> <silent> <CR> :<C-u>call vice#view#jump_to_label()<CR>
  nnoremap <buffer> <silent> q    :<C-u>bwipeout!<CR>

  call win_gotoid(a:src_winid)
  return {'pane_id': l:pane_id, 'dst_bufnr': l:dst_bufnr, 'dst_winid': l:dst_winid}
endfunction

function! vice#core#open(compiler_id, extra_args) abort
  let l:cur_buf = bufnr('%')
  if has_key(s:dst_to_pane, string(l:cur_buf))
    let l:cur_buf = s:dst_to_pane[string(l:cur_buf)].src_bufnr
  endif
  let l:src_winid = bufwinid(l:cur_buf)
  if l:src_winid == -1
    let l:src_winid = win_getid()
  endif

  call vice#compat#define_default_highlights()
  if !vice#rpc#ensure_started()
    return ''
  endif

  let l:src_key = string(l:cur_buf)
  if !has_key(s:sessions, l:src_key)
    let s:sessions[l:src_key] = {
          \ 'src_bufnr': l:cur_buf,
          \ 'mirrors': {},
          \ 'highlights_enabled': get(g:, 'vice_highlights_enabled', 1),
          \ 'show_metrics': get(g:, 'vice_show_metrics', 0),
          \ 'debounce_timer': -1,
          \ }
  endif
  let l:sess = s:sessions[l:src_key]

  let l:comp = empty(a:compiler_id) ? get(g:, 'vice_default_compiler', 'auto') : a:compiler_id
  let l:args = type(a:extra_args) == v:t_list ? copy(a:extra_args) : split(a:extra_args)

  let l:created = s:create_scratch_pane(l:src_winid, l:comp, l:args)
  let l:pane = {
        \ 'pane_id': l:created.pane_id,
        \ 'src_bufnr': l:cur_buf,
        \ 'dst_bufnr': l:created.dst_bufnr,
        \ 'dst_winid': l:created.dst_winid,
        \ 'compiler_id': l:comp,
        \ 'extra_args': l:args,
        \ 'syntax': get(g:, 'vice_syntax', 'intel'),
        \ 'demangle': get(g:, 'vice_demangle', 1),
        \ 'last_result': v:null,
        \ 'diagnostics': [],
        \ 'last_request_id': 0,
        \ 'last_tick': -1,
        \ 'stale': 0,
        \ 'snapshot': v:null,
        \ 'snapshot_diff_seq': 0,
        \ 'remarks': vice#core#default_remarks_mode(),
        \ 'remarks_filter': '',
        \ }

  let l:sess.mirrors[l:pane.pane_id] = l:pane
  let s:dst_to_pane[string(l:pane.dst_bufnr)] = {
        \ 'src_bufnr': l:cur_buf,
        \ 'pane_id': l:pane.pane_id,
        \ }

  call vice#core#setup_buffer_autocmds(l:cur_buf, l:pane.dst_bufnr)
  call vice#core#compile_pane(l:cur_buf, l:pane.pane_id)
  return l:pane.pane_id
endfunction

function! s:parse_spec_tokens(tokens) abort
  if empty(a:tokens)
    return {'compiler': '', 'args': []}
  endif
  if a:tokens[0] =~# '^[-/]'
    return {'compiler': '', 'args': copy(a:tokens)}
  endif
  return {'compiler': a:tokens[0], 'args': a:tokens[1:]}
endfunction

function! s:default_compare_specs() abort
  let l:ft = tolower(&filetype)
  let l:ext = tolower(expand('%:e'))
  if l:ft ==# 'python' || l:ext ==# 'py'
    return [['-O0'], ['-O1']]
  elseif l:ft ==# 'rust' || l:ext ==# 'rs'
    return [['-C', 'opt-level=0'], ['-C', 'opt-level=3']]
  elseif l:ft ==# 'java' || l:ext ==# 'java'
    return [['java', '-g'], ['java', '-g:lines']]
  elseif get(g:, 'vice_default_compiler', 'auto') ==# 'msvc'
    return [['/Od'], ['/O2']]
  endif
  return [['-O0'], ['-O3']]
endfunction

function! vice#core#compare(fargs) abort
  let l:left_tokens = []
  let l:right_tokens = []

  if empty(a:fargs)
    let [l:left_tokens, l:right_tokens] = s:default_compare_specs()
  else
    let l:sep_idx = -1
    let l:i = 0
    while l:i < len(a:fargs)
      if a:fargs[l:i] ==? 'vs' || a:fargs[l:i] ==# '::'
        let l:sep_idx = l:i
        break
      endif
      let l:i += 1
    endwhile

    if l:sep_idx >= 0
      let l:left_tokens = l:sep_idx > 0 ? a:fargs[0 : l:sep_idx - 1] : []
      let l:right_tokens = (l:sep_idx + 1 < len(a:fargs)) ? a:fargs[l:sep_idx + 1 :] : []
    elseif len(a:fargs) == 2
      let l:left_tokens = [a:fargs[0]]
      let l:right_tokens = [a:fargs[1]]
    else
      call vice#compat#notify('Usage: :ViceCompare [specA] vs [specB] (e.g. :ViceCompare clang -O0 vs clang -O3)', 'warn')
      return []
    endif
  endif

  let l:left = s:parse_spec_tokens(l:left_tokens)
  let l:right = s:parse_spec_tokens(l:right_tokens)

  let l:p1 = vice#core#open(l:left.compiler, l:left.args)
  if empty(l:p1)
    return []
  endif
  let l:p2 = vice#core#open(l:right.compiler, l:right.args)
  return empty(l:p2) ? [l:p1] : [l:p1, l:p2]
endfunction

function! vice#core#compile_pane(src_bufnr, pane_id) abort
  let l:sess = get(s:sessions, string(a:src_bufnr), {})
  if empty(l:sess) || !has_key(l:sess.mirrors, a:pane_id)
    return 0
  endif
  if !bufexists(a:src_bufnr)
    return 0
  endif

  let l:pane = l:sess.mirrors[a:pane_id]
  if !bufexists(l:pane.dst_bufnr)
    return 0
  endif

  let l:lines = getbufline(a:src_bufnr, 1, '$')
  let l:source_text = join(l:lines, "\n") . "\n"
  let l:raw_path = bufname(a:src_bufnr)
  let l:source_path = empty(l:raw_path) ? v:null : fnamemodify(l:raw_path, ':p')
  let l:ft = getbufvar(a:src_bufnr, '&filetype', '')
  let l:tick = getbufvar(a:src_bufnr, 'changedtick', 0)

  let l:params = {
        \ 'pane_id': l:pane.pane_id,
        \ 'source_text': l:source_text,
        \ 'source_path': l:source_path,
        \ 'filetype': empty(l:ft) ? v:null : l:ft,
        \ 'compiler_id': l:pane.compiler_id,
        \ 'extra_args': l:pane.extra_args,
        \ 'syntax': l:pane.syntax,
        \ 'demangle': l:pane.demangle ? v:true : v:false,
        \ 'buffer_tick': l:tick,
        \ 'timeout_ms': get(g:, 'vice_timeout_ms', 10000),
        \ 'remarks': get(l:pane, 'remarks', 'off'),
        \ }

  let l:req_box = {'id': 0}
  let l:req_id = vice#rpc#request(
        \ 'compile',
        \ l:params,
        \ {err, res -> vice#view#on_compile_response(a:src_bufnr, a:pane_id, l:tick, err, res, l:req_box.id)}
        \ )
  if l:req_id > 0
    let l:req_box.id = l:req_id
    let l:pane.last_request_id = l:req_id
    let l:pane.last_tick = l:tick
    let l:pane.compiling = 1
    call vice#view#update_pane_status(l:pane)
  endif
  return l:req_id
endfunction

function! vice#core#compile_all_mirrors(src_bufnr) abort
  let l:sess = get(s:sessions, string(a:src_bufnr), {})
  if empty(l:sess)
    return
  endif
  for l:pane_id in keys(l:sess.mirrors)
    call vice#core#compile_pane(a:src_bufnr, l:pane_id)
  endfor
endfunction

function! vice#core#schedule_update(src_bufnr) abort
  let l:sess = get(s:sessions, string(a:src_bufnr), {})
  if empty(l:sess)
    return
  endif
  if l:sess.debounce_timer != -1
    silent! call timer_stop(l:sess.debounce_timer)
    let l:sess.debounce_timer = -1
  endif
  let l:delay = get(g:, 'vice_debounce_ms', 400)
  let l:sess.debounce_timer = timer_start(
        \ l:delay,
        \ {_ -> s:on_debounce_fire(a:src_bufnr)}
        \ )
endfunction

function! s:on_debounce_fire(src_bufnr) abort
  let l:sess = get(s:sessions, string(a:src_bufnr), {})
  if empty(l:sess)
    return
  endif
  let l:sess.debounce_timer = -1
  call vice#core#compile_all_mirrors(a:src_bufnr)
endfunction

function! vice#core#set_flags(extra_args) abort
  let l:cur = bufnr('%')
  let l:args = type(a:extra_args) == v:t_list ? copy(a:extra_args) : split(a:extra_args)

  let l:pane = vice#core#get_pane_for_buf(l:cur)
  if !empty(l:pane)
    let l:pane.extra_args = l:args
    call vice#view#update_pane_status(l:pane)
    call vice#core#compile_pane(l:pane.src_bufnr, l:pane.pane_id)
    return
  endif

  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return
  endif
  if len(l:sess.mirrors) > 1
    call vice#compat#notify(
          \ 'Updated flags on all ' . len(l:sess.mirrors) . ' panes (run :ViceFlags inside a pane to edit just one).',
          \ 'warn'
          \ )
  endif
  for l:p in values(l:sess.mirrors)
    let l:p.extra_args = copy(l:args)
    call vice#view#update_pane_status(l:p)
  endfor
  call vice#core#compile_all_mirrors(l:sess.src_bufnr)
endfunction

" Optimization remarks (Schema v1.x `remarks` request mode). The engine
" collects and filters remarks server-side; the editor only picks the mode.
let s:remark_modes = ['missed', 'passed', 'analysis', 'all', 'off']

function! vice#core#remark_modes() abort
  return copy(s:remark_modes)
endfunction

function! vice#core#complete_remarks(arglead, cmdline, cursorpos) abort
  return filter(copy(s:remark_modes), {_, m -> stridx(m, a:arglead) == 0})
endfunction

function! s:valid_remark_mode(mode) abort
  return type(a:mode) == v:t_string && index(s:remark_modes, a:mode) >= 0
endfunction

function! vice#core#default_remarks_mode() abort
  let l:mode = get(g:, 'vice_remarks', 'off')
  return s:valid_remark_mode(l:mode) ? l:mode : 'off'
endfunction

function! s:toggle_on_mode() abort
  let l:mode = get(g:, 'vice_remarks_default', 'missed')
  return s:valid_remark_mode(l:mode) && l:mode !=# 'off' ? l:mode : 'missed'
endfunction

" Resolves a :ViceRemarks argument into [mode, pass_filter] or [] on error.
" '' toggles off <-> g:vice_remarks_default; a known mode selects it; any other
" token is the legacy pass-name regex (e.g. `loop-vectorize`) => mode 'all'.
function! s:resolve_remarks_arg(arg, current) abort
  let l:a = trim(a:arg)
  if empty(l:a)
    return a:current ==# 'off' ? [s:toggle_on_mode(), ''] : ['off', '']
  endif
  if s:valid_remark_mode(tolower(l:a))
    return [tolower(l:a), '']
  endif
  try
    call match('', l:a)
  catch
    call vice#compat#notify('Invalid remarks pass filter: ' . l:a, 'error')
    return []
  endtry
  return ['all', l:a]
endfunction

function! vice#core#remarks(arg) abort
  let [l:sess, l:panes] = s:snapshot_target_panes(bufnr('%'))
  if empty(l:sess) || empty(l:panes)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return ''
  endif
  let l:resolved = s:resolve_remarks_arg(a:arg, get(l:panes[0], 'remarks', 'off'))
  if empty(l:resolved)
    return ''
  endif
  let [l:mode, l:filter] = l:resolved
  for l:p in l:panes
    let l:p.remarks = l:mode
    let l:p.remarks_filter = l:filter
    " Drop flags injected by the pre-v0.6 `-Rpass` implementation.
    call filter(l:p.extra_args, {_, a -> a !~# '^-Rpass'})
    call vice#view#update_pane_status(l:p)
  endfor
  if l:mode ==# 'off'
    for l:p in l:panes
      if type(l:p.last_result) == v:t_dict
        let l:p.last_result.remarks = []
      endif
    endfor
  endif
  call vice#view#render_remarks(l:sess)
  let l:label = l:mode ==# 'off' ? 'disabled' : (l:mode . (empty(l:filter) ? '' : (' /' . l:filter . '/')))
  call vice#compat#notify('Optimization remarks: ' . l:label, 'info')
  for l:p in l:panes
    call vice#core#compile_pane(l:sess.src_bufnr, l:p.pane_id)
  endfor
  return l:mode
endfunction

" Back-compat alias for the pre-v0.6 Lua/Vimscript API.
function! vice#core#toggle_remarks(pattern) abort
  return vice#core#remarks(a:pattern)
endfunction

function! vice#core#toggle_syntax() abort
  let l:cur = bufnr('%')
  let l:pane = vice#core#get_pane_for_buf(l:cur)
  if !empty(l:pane)
    let l:pane.syntax = l:pane.syntax ==# 'intel' ? 'att' : 'intel'
    call vice#compat#notify('Syntax flavor: ' . l:pane.syntax, 'info')
    call vice#core#compile_pane(l:pane.src_bufnr, l:pane.pane_id)
    return l:pane.syntax
  endif

  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return ''
  endif
  let l:ids = vice#view#sorted_pane_ids(l:sess.mirrors)
  if empty(l:ids)
    return ''
  endif
  let l:first = l:sess.mirrors[l:ids[0]]
  let l:next = l:first.syntax ==# 'intel' ? 'att' : 'intel'
  for l:p in values(l:sess.mirrors)
    let l:p.syntax = l:next
  endfor
  call vice#compat#notify('Syntax flavor: ' . l:next, 'info')
  call vice#core#compile_all_mirrors(l:sess.src_bufnr)
  return l:next
endfunction

function! vice#core#count_instructions(result) abort
  if type(a:result) != v:t_dict
    return 0
  endif
  let l:n = 0
  for l:line in get(a:result, 'lines', [])
    if get(l:line, 'kind', '') ==# 'instruction'
      let l:n += 1
    endif
  endfor
  return l:n
endfunction

function! s:snapshot_target_panes(cur_buf) abort
  let l:pane = vice#core#get_pane_for_buf(a:cur_buf)
  if !empty(l:pane)
    let l:sess = vice#core#get_session(l:pane.src_bufnr)
    return [l:sess, [l:pane]]
  endif
  let l:sess = vice#core#get_session(a:cur_buf)
  if empty(l:sess)
    return [{}, []]
  endif
  let l:panes = []
  for l:pid in vice#view#sorted_pane_ids(l:sess.mirrors)
    call add(l:panes, l:sess.mirrors[l:pid])
  endfor
  return [l:sess, l:panes]
endfunction

function! vice#core#snapshot(bang, arg) abort
  let [l:sess, l:panes] = s:snapshot_target_panes(bufnr('%'))
  if empty(l:sess) || empty(l:panes)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return 0
  endif

  let l:arg = trim(a:arg)
  let l:do_clear = a:bang || l:arg ==? 'clear' || l:arg ==? 'reset' || l:arg ==? 'off'
  if l:do_clear
    for l:p in l:panes
      let l:p.snapshot = v:null
      let l:p.snapshot_diff_seq += 1
      call vice#view#update_pane_status(l:p)
      call vice#compat#clear_diff_cues(l:p.dst_bufnr)
    endfor
    call vice#view#refresh_semantic_diff(l:sess)
    call vice#compat#notify('Snapshot cleared.', 'info')
    return 0
  endif

  " :ViceSnapshot git [ref] — compile the historical Git revision as baseline.
  if l:arg ==? 'git' || l:arg =~? '^git\s\+'
    let l:parts = split(l:arg)
    let l:ref = len(l:parts) >= 2 ? l:parts[1] : 'HEAD'
    let l:src_path = fnamemodify(bufname(l:sess.src_bufnr), ':p')
    if empty(l:src_path) || !filereadable(l:src_path)
      call vice#compat#notify('Save buffer to a Git-tracked file before using :ViceSnapshot git.', 'warn')
      return 0
    endif
    if !vice#rpc#ensure_started()
      return 0
    endif
    let l:sent = 0
    for l:p in l:panes
      let l:params = {
            \ 'source_path': l:src_path,
            \ 'ref': l:ref,
            \ 'filetype': getbufvar(l:sess.src_bufnr, '&filetype', ''),
            \ 'compiler_id': l:p.compiler_id,
            \ 'extra_args': l:p.extra_args,
            \ 'syntax': l:p.syntax,
            \ 'demangle': l:p.demangle ? v:true : v:false,
            \ }
      let l:src_bufnr = l:sess.src_bufnr
      let l:pid = l:p.pane_id
      call vice#rpc#request(
            \ 'git_snapshot',
            \ l:params,
            \ {err, res -> s:on_git_snapshot_response(l:src_bufnr, l:pid, err, res)}
            \ )
      let l:sent += 1
    endfor
    return l:sent
  endif

  let l:pinned = 0
  let l:summary = ''
  for l:p in l:panes
    if type(l:p.last_result) != v:t_dict || !get(l:p.last_result, 'ok', 0)
      continue
    endif
    let l:lines = map(copy(get(l:p.last_result, 'lines', [])), 'get(v:val, "text", "")')
    let l:insns = vice#core#count_instructions(l:p.last_result)
    let l:p.snapshot = {
          \ 'lines': l:lines,
          \ 'instruction_count': l:insns,
          \ 'line_count': len(l:lines),
          \ 'has_instructions': l:insns > 0 ? 1 : 0,
          \ 'label': l:arg,
          \ }
    call vice#view#update_pane_status(l:p)
    let l:pinned += 1
    let l:summary = l:insns > 0 ? (l:insns . (l:insns == 1 ? ' insn' : ' insns')) : (len(l:lines) . ' lines')
  endfor

  if l:pinned == 0
    call vice#compat#notify('No compiled output available to snapshot yet.', 'warn')
    return 0
  endif

  call vice#view#refresh_semantic_diff(l:sess)
  call vice#compat#notify('Pinned snapshot baseline (' . l:summary . ').', 'info')
  return l:pinned
endfunction

function! s:on_git_snapshot_response(src_bufnr, pane_id, err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('Git snapshot failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  if type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    let l:msg = type(a:res) == v:t_dict ? get(a:res, 'error', 'unknown error') : 'invalid response'
    call vice#compat#notify('Git snapshot failed: ' . l:msg, 'warn')
    return
  endif
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess) || !has_key(l:sess.mirrors, a:pane_id)
    return
  endif
  let l:p = l:sess.mirrors[a:pane_id]
  let l:lines = get(a:res, 'lines', [])
  let l:insns = get(a:res, 'instruction_count', 0)
  let l:label = get(a:res, 'label', 'git:HEAD')
  let l:p.snapshot = {
        \ 'lines': l:lines,
        \ 'instruction_count': l:insns,
        \ 'line_count': len(l:lines),
        \ 'has_instructions': l:insns > 0 ? 1 : 0,
        \ 'label': l:label,
        \ }
  call vice#view#update_pane_status(l:p)
  call vice#view#refresh_semantic_diff(l:sess)
  call vice#compat#notify('Pinned ' . l:label . ' baseline (' . l:insns . ' insns).', 'info')
endfunction

function! vice#core#toggle_demangle() abort
  let l:cur = bufnr('%')
  let l:pane = vice#core#get_pane_for_buf(l:cur)
  if !empty(l:pane)
    let l:pane.demangle = l:pane.demangle ? 0 : 1
    call vice#compat#notify('Demangling ' . (l:pane.demangle ? 'enabled' : 'disabled'), 'info')
    call vice#core#compile_pane(l:pane.src_bufnr, l:pane.pane_id)
    return l:pane.demangle
  endif

  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return 0
  endif
  let l:ids = vice#view#sorted_pane_ids(l:sess.mirrors)
  if empty(l:ids)
    return 0
  endif
  let l:first = l:sess.mirrors[l:ids[0]]
  let l:next = l:first.demangle ? 0 : 1
  for l:p in values(l:sess.mirrors)
    let l:p.demangle = l:next
  endfor
  call vice#compat#notify('Demangling ' . (l:next ? 'enabled' : 'disabled'), 'info')
  call vice#core#compile_all_mirrors(l:sess.src_bufnr)
  return l:next
endfunction

let s:trust_rel_candidates = [
      \ '.vice.toml',
      \ 'compile_commands.json',
      \ 'build/compile_commands.json',
      \ 'build-debug/compile_commands.json',
      \ 'build-release/compile_commands.json',
      \ 'cmake-build-debug/compile_commands.json',
      \ 'cmake-build-release/compile_commands.json',
      \ ]

function! s:norm_dir(path) abort
  let l:dir = fnamemodify(a:path, ':p')
  if !isdirectory(l:dir)
    let l:dir = fnamemodify(l:dir, ':h')
  endif
  if len(l:dir) > 1 && l:dir !~# '^[A-Za-z]:[/\\]$'
    let l:dir = substitute(l:dir, '[/\\]\+$', '', '')
  endif
  return l:dir
endfunction

function! s:join_path(dir, rel) abort
  let l:base = substitute(a:dir, '[/\\]\+$', '', '')
  return l:base . '/' . a:rel
endfunction

function! s:find_trust_candidate(start_dir) abort
  let l:dir = s:norm_dir(a:start_dir)
  let l:prev = ''
  while !empty(l:dir) && l:dir !=# l:prev
    for l:rel in s:trust_rel_candidates
      let l:cand = s:join_path(l:dir, l:rel)
      let l:parts = split(l:rel, '/')
      let l:has_link = 0
      let l:acc = l:dir
      for l:part in l:parts
        let l:acc = s:join_path(l:acc, l:part)
        if getftype(l:acc) ==# 'link'
          let l:has_link = 1
          break
        endif
      endfor
      if !l:has_link && filereadable(l:cand)
        return fnamemodify(l:cand, ':p')
      endif
    endfor
    let l:out_dir = s:join_path(l:dir, 'out')
    let l:out_build = s:join_path(l:out_dir, 'build')
    if getftype(l:out_dir) !=# 'link' && getftype(l:out_build) !=# 'link' && isdirectory(l:out_build)
      try
        let l:children = sort(readdir(l:out_build))
      catch
        let l:children = []
      endtry
      for l:child in l:children
        let l:child_dir = s:join_path(l:out_build, l:child)
        if getftype(l:child_dir) ==# 'link' || !isdirectory(l:child_dir)
          continue
        endif
        let l:cand = s:join_path(l:child_dir, 'compile_commands.json')
        if getftype(l:cand) !=# 'link' && filereadable(l:cand)
          return fnamemodify(l:cand, ':p')
        endif
      endfor
    endif
    let l:prev = l:dir
    let l:dir = fnamemodify(l:dir, ':h')
  endwhile
  return ''
endfunction

function! s:on_discover_untrusted(src_bufnr, start_dir, err, res) abort
  let l:target = ''
  let l:remaining = []
  if type(a:err) == v:t_dict
    if get(a:err, 'code', 0) == -32601
      let l:target = s:find_trust_candidate(a:start_dir)
    else
      call vice#compat#notify('Trust discovery failed: ' . get(a:err, 'message', ''), 'error')
      return
    endif
  elseif type(a:res) != v:t_dict
    call vice#compat#notify('Trust discovery failed: invalid response', 'error')
    return
  else
    let l:untrusted = get(a:res, 'untrusted', [])
    let l:candidates = get(a:res, 'candidates', [])
    if type(l:untrusted) == v:t_list && !empty(l:untrusted)
      let l:target = l:untrusted[0]
      let l:remaining = l:untrusted[1:]
    elseif type(l:candidates) == v:t_list && !empty(l:candidates)
      call vice#compat#notify('All discovered project configs are already trusted.', 'info')
      return
    endif
  endif
  if empty(l:target)
    call vice#compat#notify('No .vice.toml or compile_commands.json found in parent directories.', 'error')
    return
  endif
  call vice#rpc#request('trust', {'path': l:target}, {err, res -> s:on_trust_done(a:src_bufnr, l:target, l:remaining, err, res)})
endfunction

function! vice#core#trust_file(path) abort
  let l:cur_buf = bufnr('%')
  let l:sess = vice#core#get_session(l:cur_buf)
  let l:src_buf = empty(l:sess) ? l:cur_buf : l:sess.src_bufnr
  let l:src_name = bufname(l:src_buf)
  let l:start_dir = empty(l:src_name) ? getcwd() : s:norm_dir(l:src_name)

  if empty(a:path)
    call vice#rpc#request(
          \ 'discover_untrusted',
          \ {'path': l:start_dir},
          \ {err, res -> s:on_discover_untrusted(l:src_buf, l:start_dir, err, res)}
          \ )
    return
  endif

  let l:target = fnamemodify(a:path, ':p')
  if !filereadable(l:target)
    call vice#compat#notify('File not found to trust: ' . l:target, 'error')
    return
  endif

  call vice#rpc#request('trust', {'path': l:target}, {err, res -> s:on_trust_done(l:src_buf, l:target, [], err, res)})
endfunction

function! s:on_trust_done(src_bufnr, target, remaining, err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('Trust failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  let l:msg = 'Trusted ' . a:target
  if type(a:remaining) == v:t_list && !empty(a:remaining)
    let l:msg .= ' (1 of ' . (len(a:remaining) + 1) . '; run :ViceTrust again for ' . a:remaining[0] . ')'
  endif
  call vice#compat#notify(l:msg, 'info')
  call vice#core#compile_all_mirrors(a:src_bufnr)
endfunction

let s:cached_compiler_ids = []

function! vice#core#cached_compiler_ids() abort
  return copy(s:cached_compiler_ids)
endfunction

function! vice#core#list_compilers() abort
  call vice#rpc#request('list_compilers', {}, function('s:on_list_compilers'))
endfunction

function! s:on_list_compilers(err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('list_compilers failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  let l:list = get(a:res, 'compilers', [])
  let l:ids = []
  let l:out = ['=== vice Compilers ===']
  for l:c in l:list
    let l:cid = get(l:c, 'id', '')
    if !empty(l:cid)
      call add(l:ids, l:cid)
    endif
    let l:avail = get(l:c, 'available', 0) ? 'OK     ' : 'MISSING'
    let l:target = empty(get(l:c, 'target', '')) ? '' : (' [' . l:c.target . ']')
    call add(l:out, '  ' . l:avail . ' ' . l:cid . ' (' . get(l:c, 'source', 'builtin') . ')' . l:target . ' -> ' . get(l:c, 'executable', ''))
  endfor
  let s:cached_compiler_ids = l:ids
  call add(l:out, '')
  call add(l:out, '; Press q to close.')
  call vice#compat#show_text_pane('vice://compilers', l:out)
endfunction

function! s:clear_augroup(name) abort
  if exists('#' . a:name)
    silent! execute 'autocmd! ' . a:name
    silent! execute 'augroup! ' . a:name
  endif
endfunction

function! vice#core#setup_buffer_autocmds(src_bufnr, dst_bufnr) abort
  let l:src_group = 'ViceSrc_' . a:src_bufnr
  execute 'augroup ' . l:src_group
    autocmd!
    execute 'autocmd TextChanged,TextChangedI <buffer=' . a:src_bufnr . '> call vice#core#schedule_update(' . a:src_bufnr . ')'
    execute 'autocmd CursorMoved <buffer=' . a:src_bufnr . '> call vice#view#on_cursor_moved(' . a:src_bufnr . ')'
    execute 'autocmd BufEnter <buffer=' . a:src_bufnr . '> call vice#view#maybe_install_remark_mappings(' . a:src_bufnr . ')'
    execute 'autocmd BufWipeout,BufDelete <buffer=' . a:src_bufnr . '> call vice#core#on_src_closed(' . a:src_bufnr . ')'
  augroup END

  let l:dst_group = 'ViceDst_' . a:dst_bufnr
  execute 'augroup ' . l:dst_group
    autocmd!
    execute 'autocmd CursorMoved <buffer=' . a:dst_bufnr . '> call vice#view#on_cursor_moved(' . a:dst_bufnr . ')'
    execute 'autocmd BufWipeout,BufDelete <buffer=' . a:dst_bufnr . '> call vice#core#on_dst_closed(' . a:dst_bufnr . ')'
  augroup END

  augroup ViceGlobalLifecycle
    autocmd!
    autocmd VimLeavePre * call vice#core#shutdown_all()
  augroup END
endfunction

function! vice#core#on_dst_closed(dst_bufnr) abort
  let l:dst_key = string(a:dst_bufnr)
  call s:clear_augroup('ViceDst_' . a:dst_bufnr)
  if !has_key(s:dst_to_pane, l:dst_key)
    return
  endif

  let l:ref = remove(s:dst_to_pane, l:dst_key)
  let l:src_key = string(l:ref.src_bufnr)
  let l:sess = get(s:sessions, l:src_key, {})
  if empty(l:sess)
    return
  endif

  if has_key(l:sess.mirrors, l:ref.pane_id)
    call remove(l:sess.mirrors, l:ref.pane_id)
    call vice#rpc#notify('cancel', {'pane_id': l:ref.pane_id})
  endif

  if empty(l:sess.mirrors)
    call s:cleanup_session_only(l:ref.src_bufnr)
  else
    call vice#view#render_highlights(l:sess)
    call vice#view#render_metrics(l:sess)
    call vice#view#render_diagnostics(l:sess)
    call vice#view#render_remarks(l:sess)
    call vice#view#refresh_semantic_diff(l:sess)
  endif
endfunction

function! s:cleanup_session_only(src_bufnr) abort
  let l:src_key = string(a:src_bufnr)
  call s:clear_augroup('ViceSrc_' . a:src_bufnr)
  if has_key(s:sessions, l:src_key)
    let l:sess = remove(s:sessions, l:src_key)
    if l:sess.debounce_timer != -1
      silent! call timer_stop(l:sess.debounce_timer)
    endif
  endif
  if bufexists(a:src_bufnr)
    call vice#compat#clear_highlights(a:src_bufnr)
    call vice#compat#clear_metrics(a:src_bufnr)
    call vice#compat#clear_diagnostics(a:src_bufnr)
    call vice#compat#clear_remarks(a:src_bufnr)
    call vice#compat#clear_source_heat(a:src_bufnr)
    call setbufvar(a:src_bufnr, 'vice_source_cost_status', '')
    call vice#view#clear_remarks_list(a:src_bufnr)
    call vice#view#remove_remark_mappings(a:src_bufnr)
  endif
endfunction

function! vice#core#on_src_closed(src_bufnr) abort
  let l:src_key = string(a:src_bufnr)
  let l:sess = get(s:sessions, l:src_key, {})
  if empty(l:sess)
    call s:clear_augroup('ViceSrc_' . a:src_bufnr)
    return
  endif

  let l:dst_bufs = []
  for l:pane in values(l:sess.mirrors)
    call add(l:dst_bufs, l:pane.dst_bufnr)
    call vice#rpc#notify('cancel', {'pane_id': l:pane.pane_id})
    if has_key(s:dst_to_pane, string(l:pane.dst_bufnr))
      call remove(s:dst_to_pane, string(l:pane.dst_bufnr))
    endif
  endfor

  call s:cleanup_session_only(a:src_bufnr)

  for l:dbuf in l:dst_bufs
    call s:clear_augroup('ViceDst_' . l:dbuf)
    if bufexists(l:dbuf)
      silent! execute 'bwipeout! ' . l:dbuf
    endif
  endfor
endfunction

function! vice#core#close() abort
  let l:cur = bufnr('%')
  if has_key(s:dst_to_pane, string(l:cur))
    let l:winid = bufwinid(l:cur)
    if l:winid != -1 && winnr('$') > 1
      call win_gotoid(l:winid)
      close
    else
      silent! execute 'bwipeout! ' . l:cur
    endif
    return
  endif

  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    return
  endif
  call vice#core#on_src_closed(l:sess.src_bufnr)
endfunction

function! vice#core#shutdown_all() abort
  call vice#passes#close()
  for l:src_key in keys(copy(s:sessions))
    call vice#core#on_src_closed(str2nr(l:src_key))
  endfor
  call vice#rpc#stop()
endfunction

function! vice#core#inspect_bin(fargs) abort
  if empty(a:fargs) || empty(trim(a:fargs[0]))
    call vice#compat#notify('Usage: :ViceInspectBin <file> [symbol]', 'warn')
    return 0
  endif
  if !vice#rpc#ensure_started()
    return 0
  endif
  let l:src_bufnr = bufnr('%')
  let l:src_path = expand('%:p')
  if (empty(l:src_path) || bufname('%') =~# '^vice://')
        \ && exists('b:vice_inspect_src_bufnr')
        \ && bufexists(b:vice_inspect_src_bufnr)
    let l:src_bufnr = b:vice_inspect_src_bufnr
    let l:src_path = fnamemodify(bufname(l:src_bufnr), ':p')
  endif
  let l:path = fnamemodify(a:fargs[0], ':p')
  let l:symbol = len(a:fargs) >= 2 ? join(a:fargs[1:], ' ') : ''
  let l:params = {
        \ 'path': l:path,
        \ 'syntax': get(g:, 'vice_syntax', 'intel'),
        \ 'demangle': get(g:, 'vice_demangle', 1) ? v:true : v:false,
        \ 'workspace_root': getcwd(),
        \ 'debug_lines': v:true,
        \ }
  if !empty(l:src_path) && filereadable(l:src_path)
    let l:params.source_path = l:src_path
  endif
  if !empty(l:symbol)
    let l:params.symbol = l:symbol
  endif
  return vice#rpc#request(
        \ 'inspect_binary',
        \ l:params,
        \ {err, res -> s:on_inspect_bin_response(l:path, l:src_bufnr, err, res)}
        \ )
endfunction

function! s:inspect_bin_select_symbol() abort
  let l:bin = get(b:, 'vice_inspect_bin_path', '')
  let l:syms = get(b:, 'vice_inspect_symbols', [])
  let l:idx = line('.') - 3
  if empty(l:bin) || l:idx < 0 || l:idx >= len(l:syms)
    return
  endif
  call vice#core#inspect_bin([l:bin, l:syms[l:idx].name])
endfunction

function! s:norm_inspect_path(path) abort
  let l:p = substitute(trim(a:path), '\\', '/', 'g')
  let l:p = substitute(l:p, '/\+', '/', 'g')
  if l:p =~# '^[A-Za-z]:/' || has('win32') || has('win64')
    let l:p = tolower(l:p)
  endif
  return l:p
endfunction

function! s:inspect_file_matches_buf(debug_file, src_bufnr) abort
  if empty(a:debug_file) || !bufexists(a:src_bufnr)
    return 0
  endif
  let l:src_full = fnamemodify(bufname(a:src_bufnr), ':p')
  if empty(l:src_full)
    return 0
  endif
  let l:dbg_norm = s:norm_inspect_path(a:debug_file)
  let l:src_norm = s:norm_inspect_path(l:src_full)
  if l:dbg_norm =~# '^/' || l:dbg_norm =~# '^[A-Za-z]:/'
    return l:dbg_norm ==# l:src_norm
  endif
  if stridx(l:dbg_norm, '/') == -1
    let l:src_tail = s:norm_inspect_path(fnamemodify(l:src_full, ':t'))
    return !empty(l:src_tail) && l:dbg_norm ==# l:src_tail
  endif
  return l:src_norm =~# '\V/' . escape(l:dbg_norm, '\') . '\$'
endfunction

function! s:ensure_inspect_buf(src_bufnr) abort
  let l:buf = get(s:inspect_bufs, string(a:src_bufnr), -1)
  if l:buf > 0 && bufexists(l:buf)
    let l:win = bufwinid(l:buf)
    if l:win != -1
      call win_gotoid(l:win)
    else
      rightbelow vsplit
      execute 'buffer ' . l:buf
    endif
    call vice#compat#clear_highlights(l:buf)
    call vice#compat#clear_reg_highlights(l:buf)
    if bufexists(a:src_bufnr)
          \ && getbufvar(a:src_bufnr, 'vice_inspect_hl_owner', -1) == l:buf
          \ && empty(vice#core#get_session(a:src_bufnr))
      call vice#compat#clear_highlights(a:src_bufnr)
      call setbufvar(a:src_bufnr, 'vice_inspect_hl_owner', -1)
    endif
    setlocal modifiable
    silent! %delete _
    return l:buf
  endif
  rightbelow vnew
  let l:buf = bufnr('%')
  let s:inspect_bufs[string(a:src_bufnr)] = l:buf
  silent! execute 'file ' . fnameescape('vice://inspect-bin/' . a:src_bufnr)
  setlocal buftype=nofile bufhidden=wipe nobuflisted noswapfile nowrap nomodeline tabstop=8
  let &l:statusline = ' [vice: %{get(b:, "vice_status", "")}]%=%l/%L '
  return l:buf
endfunction

function! s:apply_inspect_bin_highlights(src_bufnr, dst_bufnr, res) abort
  let b:vice_inspect_src_bufnr = a:src_bufnr
  let l:mappings = get(a:res, 'mappings', {})
  let b:vice_inspect_mappings = type(l:mappings) == v:t_dict ? l:mappings : {}
  let l:s2a = type(l:mappings) == v:t_dict ? get(l:mappings, 'source_to_asm', {}) : {}
  if empty(l:s2a) || !bufexists(a:src_bufnr) || !bufexists(a:dst_bufnr)
    return
  endif
  let l:files = get(a:res, 'files', [])
  let l:primary = !empty(l:files) ? l:files[0] : ''
  if !s:inspect_file_matches_buf(l:primary, a:src_bufnr)
    return
  endif
  let l:sorted_lines = sort(map(keys(l:s2a), {_, k -> str2nr(k)}), 'n')
  let l:src_items = []
  let l:dst_items = []
  let l:cidx = 1
  for l:sline in l:sorted_lines
    call add(l:src_items, [l:sline, l:cidx])
    for l:alnum in get(l:s2a, string(l:sline), [])
      call add(l:dst_items, [l:alnum, l:cidx])
    endfor
    let l:cidx += 1
  endfor
  call vice#compat#clear_highlights(a:dst_bufnr)
  call vice#compat#highlight_lines(a:dst_bufnr, l:dst_items)
  " Never clobber an active :ViceOpen session's source highlights.
  if empty(vice#core#get_session(a:src_bufnr))
    call vice#compat#clear_highlights(a:src_bufnr)
    call vice#compat#highlight_lines(a:src_bufnr, l:src_items)
    call setbufvar(a:src_bufnr, 'vice_inspect_hl_owner', a:dst_bufnr)
  endif
endfunction

function! s:on_inspect_buf_wipe(src_bufnr, dst_bufnr) abort
  if get(s:inspect_bufs, string(a:src_bufnr), -1) == a:dst_bufnr
    call remove(s:inspect_bufs, string(a:src_bufnr))
  endif
  if bufexists(a:src_bufnr)
        \ && getbufvar(a:src_bufnr, 'vice_inspect_hl_owner', -1) == a:dst_bufnr
        \ && empty(vice#core#get_session(a:src_bufnr))
    call vice#compat#clear_highlights(a:src_bufnr)
    call setbufvar(a:src_bufnr, 'vice_inspect_hl_owner', -1)
  endif
  call vice#compat#clear_reg_highlights(a:dst_bufnr)
  call s:clear_augroup('ViceInspect_' . a:dst_bufnr)
endfunction

function! s:on_inspect_bin_response(path, src_bufnr, err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('Binary inspect failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  if type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    let l:msg = type(a:res) == v:t_dict ? get(a:res, 'error', 'unknown error') : 'invalid response'
    call vice#compat#notify('Binary inspect failed: ' . l:msg, 'error')
    return
  endif

  let l:mode = get(a:res, 'mode', 'symbols')
  let l:base = fnamemodify(a:path, ':t')
  let l:buf = s:ensure_inspect_buf(a:src_bufnr)
  silent! nunmap <buffer> <CR>
  silent! nunmap <buffer> K
  silent! nunmap <buffer> gd
  call s:clear_augroup('ViceInspect_' . l:buf)

  if l:mode ==# 'symbols'
    let l:syms = get(a:res, 'symbols', [])
    let l:out = ['; vice binary symbols: ' . l:base . ' (' . len(l:syms) . ' functions — press <CR> to disassemble)', '']
    for l:s in l:syms
      let l:sz = type(get(l:s, 'size', v:null)) == v:t_number ? printf('%6dB', l:s.size) : '      -'
      call add(l:out, printf('%s  %s  %s', get(l:s, 'address', ''), l:sz, get(l:s, 'demangled', get(l:s, 'name', ''))))
    endfor
    call setline(1, l:out)
    let b:vice_inspect_bin_path = a:path
    let b:vice_inspect_src_bufnr = a:src_bufnr
    let b:vice_inspect_symbols = l:syms
    let b:vice_inspect_mappings = {}
    let b:vice_inspect_target = ''
    let b:vice_status = 'inspect-bin:' . l:base
    setlocal filetype= foldmethod=manual nomodifiable nomodified
    nnoremap <buffer> <silent> <CR> :<C-u>call <SID>inspect_bin_select_symbol()<CR>
    nnoremap <buffer> <silent> q    :<C-u>bwipeout!<CR>
    execute 'augroup ViceInspect_' . l:buf
      autocmd!
      execute 'autocmd BufWipeout <buffer=' . l:buf . '> call s:on_inspect_buf_wipe(' . a:src_bufnr . ', ' . l:buf . ')'
    augroup END
  else
    let l:lines = map(copy(get(a:res, 'lines', [])), 'get(v:val, "text", "")')
    if empty(l:lines)
      let l:lines = ['; No disassembly lines returned for symbol: ' . string(get(a:res, 'symbol', ''))]
    endif
    call setline(1, l:lines)
    let b:vice_inspect_bin_path = a:path
    let b:vice_inspect_src_bufnr = a:src_bufnr
    let l:comp_meta = get(a:res, 'compiler', v:null)
    let b:vice_inspect_target = get(a:res, 'target', type(l:comp_meta) == v:t_dict ? get(l:comp_meta, 'target', '') : '')
    let l:sym_raw = get(a:res, 'symbol', '*')
    let l:sym_label = type(l:sym_raw) == v:t_string && !empty(l:sym_raw) ? l:sym_raw : '*'
    let b:vice_status = 'inspect-bin:' . l:base . ':' . l:sym_label
    setlocal filetype=asm nomodifiable nomodified
    if get(g:, 'vice_folding', 1)
      setlocal foldmethod=expr
      setlocal foldexpr=vice#view#foldexpr(v:lnum)
      setlocal foldlevel=99
    endif
    nnoremap <buffer> <silent> K    :<C-u>call vice#view#explain_opcode('')<CR>
    nnoremap <buffer> <silent> gd   :<C-u>call vice#view#jump_to_label()<CR>
    nnoremap <buffer> <silent> <CR> :<C-u>call vice#view#jump_to_label()<CR>
    nnoremap <buffer> <silent> q    :<C-u>bwipeout!<CR>
    execute 'augroup ViceInspect_' . l:buf
      autocmd!
      execute 'autocmd CursorMoved <buffer=' . l:buf . '> call vice#view#on_inspect_cursor_moved(' . l:buf . ')'
      if bufexists(a:src_bufnr)
        execute 'autocmd CursorMoved <buffer=' . a:src_bufnr . '> call vice#view#on_src_inspect_cursor_moved(' . a:src_bufnr . ')'
      endif
      execute 'autocmd BufWipeout <buffer=' . l:buf . '> call s:on_inspect_buf_wipe(' . a:src_bufnr . ', ' . l:buf . ')'
    augroup END
    call s:apply_inspect_bin_highlights(a:src_bufnr, l:buf, a:res)
  endif
endfunction
