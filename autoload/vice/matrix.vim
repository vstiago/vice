" autoload/vice/matrix.vim — :ViceMatrix compiler/version comparison summary pane

let s:nvim_matrix_ns = has('nvim') ? nvim_create_namespace('vice_matrix') : 0
let s:state = {}

function! s:anchor_bufnr(name) abort
  return bufnr('^' . escape(a:name, '\.^$*~[]') . '$')
endfunction

function! s:ensure_matrix_buf(src_bufnr) abort
  let l:name = 'vice://matrix/' . a:src_bufnr
  let l:buf = s:anchor_bufnr(l:name)
  if l:buf != -1 && bufexists(l:buf)
    let l:win = bufwinid(l:buf)
    if l:win != -1
      call win_gotoid(l:win)
    else
      execute 'botright 10split'
      execute 'buffer ' . l:buf
    endif
    return l:buf
  endif
  execute 'botright 10new'
  silent! execute 'file ' . fnameescape(l:name)
  let l:buf = bufnr('%')
  setlocal buftype=nofile bufhidden=wipe noswapfile nowrap nomodeline
  setlocal nobuflisted nonumber norelativenumber cursorline
  setlocal filetype=vice_matrix
  nnoremap <buffer> <silent> <CR> :call vice#matrix#open_current()<CR>
  nnoremap <buffer> <silent> q :<C-u>bwipeout!<CR>
  execute 'augroup ViceMatrix_' . l:buf
    autocmd!
    execute 'autocmd BufWipeout <buffer=' . l:buf . '> call vice#matrix#on_buf_wipe(' . l:buf . ')'
  augroup END
  return l:buf
endfunction

function! vice#matrix#on_buf_wipe(dst_bufnr) abort
  if has_key(s:state, string(a:dst_bufnr))
    call remove(s:state, string(a:dst_bufnr))
  endif
  let l:grp = 'ViceMatrix_' . a:dst_bufnr
  if exists('#' . l:grp)
    silent! execute 'autocmd! ' . l:grp
    silent! execute 'augroup! ' . l:grp
  endif
endfunction

function! s:parse_matrix_args(raw) abort
  if type(a:raw) == v:t_dict
    return {
          \ 'compilers': get(a:raw, 'compilers', []),
          \ 'extra_args': get(a:raw, 'extra_args', []),
          \ 'preset': get(a:raw, 'preset', ''),
          \ 'discover': get(a:raw, 'discover', 0) ? 1 : 0,
          \ 'include_mca': get(a:raw, 'include_mca', 0) ? 1 : 0,
          \ }
  endif
  if type(a:raw) != v:t_list
    call vice#compat#notify('vice#matrix#open() expects a list or dict of arguments.', 'warn')
    return {
          \ 'compilers': [],
          \ 'extra_args': [],
          \ 'preset': '',
          \ 'discover': 0,
          \ 'include_mca': 0,
          \ }
  endif
  let l:compilers = []
  let l:flags = []
  let l:preset = ''
  let l:discover = 0
  let l:include_mca = 0
  let l:i = 0
  while l:i < len(a:raw)
    let l:tok = a:raw[l:i]
    if l:tok ==# '--discover'
      let l:discover = 1
    elseif l:tok ==# '--mca' || l:tok ==# '--include-mca'
      let l:include_mca = 1
    elseif l:tok =~# '^--preset=.\+'
      let l:preset = strpart(l:tok, 9)
    elseif l:tok ==# '--preset='
      call vice#compat#notify('Ignoring empty --preset= flag.', 'warn')
    elseif l:tok ==# '--preset'
      if l:i + 1 < len(a:raw)
        let l:i += 1
        let l:preset = a:raw[l:i]
      else
        call vice#compat#notify('Ignoring dangling --preset flag (missing preset name).', 'warn')
      endif
    elseif l:tok =~# '^[-/]'
      call add(l:flags, l:tok)
    else
      call add(l:compilers, l:tok)
    endif
    let l:i += 1
  endwhile
  return {
        \ 'compilers': l:compilers,
        \ 'extra_args': l:flags,
        \ 'preset': l:preset,
        \ 'discover': l:discover,
        \ 'include_mca': l:include_mca,
        \ }
endfunction

function! s:apply_row_highlights(bufnr, best_line, worst_line) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_matrix_ns, 0, -1)
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    if a:best_line >= 1 && a:best_line <= l:max_ln
      call nvim_buf_set_extmark(a:bufnr, s:nvim_matrix_ns, a:best_line - 1, 0, {
            \ 'line_hl_group': 'ViceDiffAdd',
            \ 'priority': 15,
            \ })
    endif
    if a:worst_line >= 1 && a:worst_line <= l:max_ln
      call nvim_buf_set_extmark(a:bufnr, s:nvim_matrix_ns, a:worst_line - 1, 0, {
            \ 'line_hl_group': 'ViceDiffDelete',
            \ 'priority': 15,
            \ })
    endif
  else
    call vice#compat#ensure_signs_defined()
    call sign_unplace('vice_matrix', {'buffer': a:bufnr})
    let l:signs = []
    if a:best_line >= 1
      call add(l:signs, {'id': 0, 'group': 'vice_matrix', 'name': 'ViceMatrixBestSign', 'buffer': a:bufnr, 'lnum': a:best_line, 'priority': 15})
    endif
    if a:worst_line >= 1
      call add(l:signs, {'id': 0, 'group': 'vice_matrix', 'name': 'ViceMatrixWorstSign', 'buffer': a:bufnr, 'lnum': a:worst_line, 'priority': 15})
    endif
    if !empty(l:signs)
      call sign_placelist(l:signs)
    endif
  endif
endfunction

function! s:format_row(entry, mark) abort
  let l:label = get(a:entry, 'label', get(a:entry, 'compiler_id', '?'))
  if get(a:entry, 'ok', 0) && type(get(a:entry, 'metrics', v:null)) == v:t_dict
    let l:m = a:entry.metrics
    let l:rthr = '-'
    if has_key(l:m, 'mca') && type(l:m.mca) == v:t_dict
      let l:raw_rt = get(l:m.mca, 'block_rthroughput', v:null)
      if type(l:raw_rt) == v:t_float || type(l:raw_rt) == v:t_number
        let l:rthr = printf('%.2f', l:raw_rt)
      endif
    endif
    return printf('%s %-22s %6d %4d %5d %5d %5d %6s %5d  ok',
          \ a:mark,
          \ l:label,
          \ get(l:m, 'instruction_count', 0),
          \ get(l:m, 'branch_count', 0),
          \ get(l:m, 'call_count', 0),
          \ get(l:m, 'simd_count', 0),
          \ get(l:m, 'memory_op_count', 0),
          \ l:rthr,
          \ get(a:entry, 'compile_ms', 0))
  endif
  let l:raw_err = get(a:entry, 'error', 'error')
  let l:err_txt = (type(l:raw_err) == v:t_string && !empty(l:raw_err)) ? l:raw_err : 'error'
  return printf('  %-22s %6s %4s %5s %5s %5s %6s %5d  %s',
        \ l:label, '-', '-', '-', '-', '-', '-',
        \ get(a:entry, 'compile_ms', 0),
        \ l:err_txt)
endfunction

function! s:reset_matrix_highlights(dst_bufnr, st) abort
  call s:apply_row_highlights(a:dst_bufnr, 0, 0)
  let a:st.best_line = 0
  let a:st.worst_line = 0
  let a:st.row_map = {}
endfunction

function! s:on_matrix_response(src_bufnr, dst_bufnr, seq, err, res) abort
  if !bufexists(a:dst_bufnr)
    return
  endif
  let l:st = get(s:state, string(a:dst_bufnr), {})
  if empty(l:st) || a:seq != get(l:st, 'seq', 0)
    return
  endif
  call setbufvar(a:dst_bufnr, '&modifiable', 1)
  if a:err isnot# v:null || type(a:res) != v:t_dict
    let l:msg = type(a:err) == v:t_dict ? get(a:err, 'message', 'matrix error') : 'matrix error'
    call s:reset_matrix_highlights(a:dst_bufnr, l:st)
    call deletebufline(a:dst_bufnr, 1, '$')
    call setbufline(a:dst_bufnr, 1, vice#compat#split_lines(['; vice matrix error: ' . l:msg]))
    call setbufvar(a:dst_bufnr, '&modifiable', 0)
    call setbufvar(a:dst_bufnr, '&modified', 0)
    return
  endif

  let l:entries = get(a:res, 'entries', [])
  let l:best_idx = get(a:res, 'best_index', v:null)
  let l:worst_idx = get(a:res, 'worst_index', v:null)
  let l:lines = [
        \ '  Compiler                Insns   Br Calls  SIMD   Mem   RThr    ms  Status',
        \ '  -------------------------------------------------------------------------',
        \ ]
  let l:row_map = {}
  let l:best_line = 0
  let l:worst_line = 0
  let l:idx = 0
  for l:entry in l:entries
    let l:is_best = (type(l:best_idx) == v:t_number && l:idx == l:best_idx)
    let l:is_worst = (type(l:worst_idx) == v:t_number && l:idx == l:worst_idx)
    let l:mark = l:is_best ? '*' : (l:is_worst ? '!' : ' ')
    let l:lnum = len(l:lines) + 1
    call add(l:lines, s:format_row(l:entry, l:mark))
    let l:row_map[string(l:lnum)] = l:entry
    if l:is_best
      let l:best_line = l:lnum
    elseif l:is_worst
      let l:worst_line = l:lnum
    endif
    let l:idx += 1
  endfor
  call add(l:lines, '')
  call add(l:lines, '; Press <CR> on a compiler row to open its mirror pane, q to close.')

  call deletebufline(a:dst_bufnr, 1, '$')
  call setbufline(a:dst_bufnr, 1, l:lines)
  call setbufvar(a:dst_bufnr, '&modifiable', 0)
  call setbufvar(a:dst_bufnr, '&modified', 0)
  call s:apply_row_highlights(a:dst_bufnr, l:best_line, l:worst_line)

  let l:st.row_map = l:row_map
  let l:st.best_line = l:best_line
  let l:st.worst_line = l:worst_line
  let l:st.last_result = a:res
  let l:st.src_bufnr = a:src_bufnr
endfunction

function! vice#matrix#get_state(dst_bufnr) abort
  return get(s:state, string(a:dst_bufnr), {})
endfunction

function! vice#matrix#open(...) abort
  let l:raw_args = a:0 > 0 ? a:1 : []
  let l:cur = bufnr('%')
  let l:cur_st = get(s:state, string(l:cur), {})
  if !empty(l:cur_st)
    let l:src_bufnr = get(l:cur_st, 'src_bufnr', -1)
    if !bufexists(l:src_bufnr)
      call vice#compat#notify('Source buffer no longer exists.', 'warn')
      return -1
    endif
  else
    let l:src_bufnr = l:cur
    let l:pane = vice#core#get_pane_for_buf(l:cur)
    if !empty(l:pane)
      let l:src_bufnr = l:pane.src_bufnr
    endif
  endif
  let l:parsed = s:parse_matrix_args(l:raw_args)
  let l:lines = getbufline(l:src_bufnr, 1, '$')
  let l:source_text = join(l:lines, "\n") . "\n"
  let l:raw_path = bufname(l:src_bufnr)
  let l:source_path = empty(l:raw_path) ? v:null : fnamemodify(l:raw_path, ':p')
  let l:ft = getbufvar(l:src_bufnr, '&filetype', '')

  if !vice#rpc#ensure_started()
    call vice#compat#notify('vice-core engine is not available.', 'error')
    return -1
  endif

  let l:dst_bufnr = s:ensure_matrix_buf(l:src_bufnr)
  let l:st = get(s:state, string(l:dst_bufnr), {'seq': 0})
  let l:st.seq = get(l:st, 'seq', 0) + 1
  let l:st.src_bufnr = l:src_bufnr
  let l:st.last_result = v:null
  let s:state[string(l:dst_bufnr)] = l:st

  call s:reset_matrix_highlights(l:dst_bufnr, l:st)
  call setbufvar(l:dst_bufnr, '&modifiable', 1)
  call deletebufline(l:dst_bufnr, 1, '$')
  call setbufline(l:dst_bufnr, 1, ['; Running compiler matrix…'])
  call setbufvar(l:dst_bufnr, '&modifiable', 0)
  call setbufvar(l:dst_bufnr, '&modified', 0)

  let l:params = {
        \ 'pane_id': 'matrix_' . l:dst_bufnr,
        \ 'source_text': l:source_text,
        \ 'source_path': l:source_path,
        \ 'filetype': empty(l:ft) ? v:null : l:ft,
        \ 'extra_args': l:parsed.extra_args,
        \ 'syntax': get(g:, 'vice_syntax', 'intel'),
        \ 'demangle': get(g:, 'vice_demangle', 1) ? v:true : v:false,
        \ 'timeout_ms': get(g:, 'vice_timeout_ms', 15000),
        \ }
  if !empty(l:parsed.compilers)
    let l:params.compilers = l:parsed.compilers
  endif
  if !empty(l:parsed.preset)
    let l:params.preset = l:parsed.preset
  endif
  if l:parsed.discover
    let l:params.discover = v:true
  endif
  if l:parsed.include_mca
    let l:params.include_mca = v:true
  endif
  let l:seq = l:st.seq
  call vice#rpc#request(
        \ 'compile_matrix',
        \ l:params,
        \ {err, res -> s:on_matrix_response(l:src_bufnr, l:dst_bufnr, l:seq, err, res)}
        \ )
  return l:dst_bufnr
endfunction

function! vice#matrix#open_current() abort
  let l:dst = bufnr('%')
  let l:st = get(s:state, string(l:dst), {})
  if empty(l:st)
    call vice#compat#notify('Not in a vice matrix pane.', 'warn')
    return ''
  endif
  let l:entry = get(get(l:st, 'row_map', {}), string(line('.')), {})
  if empty(l:entry)
    call vice#compat#notify('Move cursor to a compiler row before pressing <CR>.', 'warn')
    return ''
  endif
  let l:src_bufnr = get(l:st, 'src_bufnr', -1)
  if !bufexists(l:src_bufnr)
    call vice#compat#notify('Source buffer no longer exists.', 'warn')
    return ''
  endif
  let l:src_win = bufwinid(l:src_bufnr)
  if l:src_win != -1
    call win_gotoid(l:src_win)
  else
    execute 'buffer ' . l:src_bufnr
  endif
  let l:cid = get(l:entry, 'compiler_id', 'auto')
  let l:args = get(l:entry, 'extra_args', [])
  return vice#core#open(l:cid, type(l:args) == v:t_list ? l:args : [])
endfunction
