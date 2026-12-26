" autoload/vice/passes.vim — Interactive LLVM Optimization Pass Pipeline Explorer (:VicePasses)

let s:state = {
      \ 'list_bufnr': -1,
      \ 'list_winid': -1,
      \ 'ir_bufnr': -1,
      \ 'ir_winid': -1,
      \ 'src_winid': -1,
      \ 'passes': [],
      \ 'selected_idx': -1,
      \ 'total_raw': 0,
      \ 'args': [],
      \ 'compile_ms': 0,
      \ 'req_seq': 0,
      \ }
let s:closing = 0

function! vice#passes#state() abort
  return s:state
endfunction

function! s:write_buf(bufnr, lines) abort
  if a:bufnr <= 0 || !bufexists(a:bufnr)
    return
  endif
  let l:new_lines = vice#compat#split_lines(a:lines)
  call setbufvar(a:bufnr, '&modifiable', 1)
  try
    let l:old = len(getbufline(a:bufnr, 1, '$'))
    call setbufline(a:bufnr, 1, l:new_lines)
    if l:old > len(l:new_lines)
      silent! call deletebufline(a:bufnr, len(l:new_lines) + 1, '$')
    endif
  finally
    call setbufvar(a:bufnr, '&modifiable', 0)
  endtry
endfunction

function! s:format_delta(pass) abort
  if get(a:pass, 'index', 1) <= 1
    return 'initial'
  endif
  let l:a = get(a:pass, 'added', 0)
  let l:r = get(a:pass, 'removed', 0)
  let l:m = get(a:pass, 'modified', 0)
  if l:a == 0 && l:r == 0 && l:m == 0
    return 'unchanged'
  endif
  return '+' . l:a . '/-' . l:r . '/~' . l:m
endfunction

function! s:format_list_line(pass) abort
  let l:idx = printf('%3d', get(a:pass, 'index', 0))
  let l:delta = printf('%-10s', s:format_delta(a:pass))
  let l:scope = get(a:pass, 'scope', '')
  let l:suffix = (empty(l:scope) || l:scope ==# '[module]') ? '' : (' (' . l:scope . ')')
  return l:idx . ' [' . l:delta . '] ' . get(a:pass, 'name', '') . l:suffix
endfunction

function! s:ensure_explorer_windows(src_winid) abort
  let l:have_list = s:state.list_bufnr > 0 && bufexists(s:state.list_bufnr) && bufwinid(s:state.list_bufnr) != -1
  let l:have_ir = s:state.ir_bufnr > 0 && bufexists(s:state.ir_bufnr) && bufwinid(s:state.ir_bufnr) != -1
  if l:have_list && l:have_ir
    let s:state.list_winid = bufwinid(s:state.list_bufnr)
    let s:state.ir_winid = bufwinid(s:state.ir_bufnr)
    return
  endif

  call vice#passes#close()

  let l:saved_splitright = &splitright
  let &splitright = 1
  try
    if a:src_winid > 0 && win_id2win(a:src_winid) > 0
      call win_gotoid(a:src_winid)
    endif
    vnew
    let s:state.ir_bufnr = bufnr('%')
    let s:state.ir_winid = win_getid()
    setlocal buftype=nofile bufhidden=wipe noswapfile nobuflisted nowrap nomodifiable nomodeline
    setlocal filetype=llvm
    silent! file vice://passes/ir
    let b:vice_passes_status = 'loading...'
    let &l:statusline = ' [vice passes: %{get(b:, "vice_passes_status", "")}]%=%l/%L '
    if get(g:, 'vice_folding', 1)
      setlocal foldmethod=expr
      setlocal foldexpr=vice#view#foldexpr(v:lnum)
      setlocal foldlevel=99
    endif
    nnoremap <buffer> <silent> ]p :<C-u>call vice#passes#step(1)<CR>
    nnoremap <buffer> <silent> [p :<C-u>call vice#passes#step(-1)<CR>
    nnoremap <buffer> <silent> K  :<C-u>call vice#view#explain_opcode('')<CR>
    nnoremap <buffer> <silent> gd :<C-u>call vice#view#jump_to_label()<CR>
    nnoremap <buffer> <silent> q  :<C-u>call vice#passes#close()<CR>

    augroup VicePassesIr
      autocmd!
      execute 'autocmd CursorMoved <buffer=' . s:state.ir_bufnr . '> call vice#view#highlight_reg_under_cursor(' . s:state.ir_bufnr . ')'
      execute 'autocmd BufWipeout <buffer=' . s:state.ir_bufnr . '> call vice#passes#on_buf_wipe(' . s:state.ir_bufnr . ')'
    augroup END

    leftabove 38vnew
    let s:state.list_bufnr = bufnr('%')
    let s:state.list_winid = win_getid()
    setlocal buftype=nofile bufhidden=wipe noswapfile nobuflisted nowrap nomodifiable nomodeline cursorline
    silent! file vice://passes/list
    let b:vice_passes_list_status = 'passes'
    let &l:statusline = ' [vice passes: %{get(b:, "vice_passes_list_status", "")}]%=%l/%L '
    nnoremap <buffer> <silent> <CR> :<C-u>call vice#passes#select(line('.') - 1, 1)<CR>
    nnoremap <buffer> <silent> ]p   :<C-u>call vice#passes#step(1)<CR>
    nnoremap <buffer> <silent> [p   :<C-u>call vice#passes#step(-1)<CR>
    nnoremap <buffer> <silent> q    :<C-u>call vice#passes#close()<CR>

    augroup VicePassesList
      autocmd!
      execute 'autocmd CursorMoved <buffer=' . s:state.list_bufnr . '> call vice#passes#select(line(".") - 1, 0)'
      execute 'autocmd BufWipeout <buffer=' . s:state.list_bufnr . '> call vice#passes#on_buf_wipe(' . s:state.list_bufnr . ')'
    augroup END
  finally
    let &splitright = l:saved_splitright
  endtry
endfunction

function! vice#passes#select(idx, ...) abort
  let l:focus_ir = a:0 > 0 && a:1 ? 1 : 0
  let l:total = len(s:state.passes)
  if l:total == 0
    return 0
  endif
  let l:clamped = a:idx < 0 ? 0 : (a:idx >= l:total ? l:total - 1 : a:idx)
  let s:state.selected_idx = l:clamped
  let l:pass = s:state.passes[l:clamped]

  if s:state.ir_bufnr > 0 && bufexists(s:state.ir_bufnr)
    call s:write_buf(s:state.ir_bufnr, get(l:pass, 'ir_lines', []))
    call vice#compat#clear_reg_highlights(s:state.ir_bufnr)
    call vice#compat#apply_diff_cues(s:state.ir_bufnr, get(l:pass, 'diff_cues', {}))
    let l:status = string(l:clamped + 1) . '/' . string(l:total) . ' ' . get(l:pass, 'name', '') . ' [' . s:format_delta(l:pass) . ']'
    call setbufvar(s:state.ir_bufnr, 'vice_passes_status', l:status)
  endif

  let l:list_win = s:state.list_bufnr > 0 ? bufwinid(s:state.list_bufnr) : -1
  if l:list_win != -1 && win_getid() != l:list_win
    silent! call win_execute(l:list_win, 'call cursor(' . (l:clamped + 1) . ', 1)')
  endif

  if l:focus_ir
    let l:ir_win = s:state.ir_bufnr > 0 ? bufwinid(s:state.ir_bufnr) : -1
    if l:ir_win != -1
      call win_gotoid(l:ir_win)
    endif
  endif
  return l:clamped + 1
endfunction

function! vice#passes#step(delta) abort
  if empty(s:state.passes)
    return 0
  endif
  let l:next = s:state.selected_idx + a:delta
  let l:res = vice#passes#select(l:next, 0)
  let l:list_win = s:state.list_bufnr > 0 ? bufwinid(s:state.list_bufnr) : -1
  if l:list_win != -1 && l:res > 0
    silent! call win_execute(l:list_win, 'call cursor(' . l:res . ', 1)')
  endif
  return l:res
endfunction

function! vice#passes#on_buf_wipe(bufnr) abort
  if s:closing
    return
  endif
  if a:bufnr == s:state.list_bufnr || a:bufnr == s:state.ir_bufnr
    call vice#passes#close()
  endif
endfunction

function! vice#passes#close() abort
  if s:closing
    return
  endif
  let s:closing = 1
  try
    if exists('#VicePassesList')
      silent! autocmd! VicePassesList
      silent! augroup! VicePassesList
    endif
    if exists('#VicePassesIr')
      silent! autocmd! VicePassesIr
      silent! augroup! VicePassesIr
    endif
    for l:buf in [s:state.list_bufnr, s:state.ir_bufnr]
      if l:buf > 0 && bufexists(l:buf)
        call vice#compat#clear_diff_cues(l:buf)
        call vice#compat#clear_reg_highlights(l:buf)
        silent! execute 'bwipeout! ' . l:buf
      endif
    endfor
    let s:state.list_bufnr = -1
    let s:state.list_winid = -1
    let s:state.ir_bufnr = -1
    let s:state.ir_winid = -1
    let s:state.passes = []
    let s:state.selected_idx = -1
    if s:state.src_winid > 0 && win_id2win(s:state.src_winid) > 0
      call win_gotoid(s:state.src_winid)
    endif
  finally
    let s:closing = 0
  endtry
endfunction

function! s:clear_pass_results(status, text) abort
  let s:state.passes = []
  let s:state.selected_idx = -1
  if s:state.list_bufnr > 0 && bufexists(s:state.list_bufnr)
    call setbufvar(s:state.list_bufnr, 'vice_passes_list_status', a:status)
    call s:write_buf(s:state.list_bufnr, [])
  endif
  if s:state.ir_bufnr > 0 && bufexists(s:state.ir_bufnr)
    call setbufvar(s:state.ir_bufnr, 'vice_passes_status', a:status)
    call vice#compat#clear_diff_cues(s:state.ir_bufnr)
    call s:write_buf(s:state.ir_bufnr, [a:text])
  endif
endfunction

function! s:on_passes_response(seq, err, res) abort
  if a:seq != s:state.req_seq
    return
  endif
  if type(a:err) == v:t_dict
    if get(a:err, 'code', 0) == -32800
      call s:clear_pass_results('cancelled', '; VicePasses cancelled.')
      return
    endif
    let l:emsg = get(a:err, 'message', '')
    call s:clear_pass_results('error', '; VicePasses failed: ' . l:emsg)
    call vice#compat#notify('VicePasses failed: ' . l:emsg, 'error')
    return
  endif
  if type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    let l:msg = type(a:res) == v:t_dict ? get(a:res, 'error', 'Unknown error') : 'Invalid response'
    call s:clear_pass_results('error', '; VicePasses: ' . l:msg)
    call vice#compat#notify('VicePasses: ' . l:msg, 'error')
    return
  endif

  let l:passes = get(a:res, 'passes', [])
  if empty(l:passes)
    call s:clear_pass_results('empty', '; VicePasses: no optimization passes captured.')
    call vice#compat#notify('VicePasses: no optimization passes captured.', 'warn')
    return
  endif

  call s:ensure_explorer_windows(s:state.src_winid)
  let s:state.passes = l:passes
  let s:state.total_raw = get(a:res, 'total_raw_passes', len(l:passes))
  let s:state.args = get(a:res, 'args', [])
  let s:state.compile_ms = get(a:res, 'compile_ms', 0)

  let l:list_lines = map(copy(l:passes), {_, p -> s:format_list_line(p)})
  call s:write_buf(s:state.list_bufnr, l:list_lines)
  call setbufvar(
        \ s:state.list_bufnr,
        \ 'vice_passes_list_status',
        \ string(len(l:passes)) . '/' . string(s:state.total_raw) . ' ' . join(s:state.args, ' ')
        \ )

  call vice#passes#select(0, 0)
  let l:list_win = bufwinid(s:state.list_bufnr)
  if l:list_win != -1
    call win_gotoid(l:list_win)
    call cursor(1, 1)
  endif
endfunction

function! vice#passes#open(bang, extra_args) abort
  let l:cur_buf = bufnr('%')
  let l:sess = vice#core#get_session(l:cur_buf)
  let l:src_buf = empty(l:sess) ? l:cur_buf : l:sess.src_bufnr
  let l:src_win = bufwinid(l:src_buf)
  let s:state.src_winid = l:src_win != -1 ? l:src_win : win_getid()

  call vice#compat#define_default_highlights()
  if !vice#rpc#ensure_started()
    return 0
  endif

  let l:lines = getbufline(l:src_buf, 1, '$')
  let l:source_text = join(l:lines, "\n") . "\n"
  let l:raw_path = bufname(l:src_buf)
  let l:source_path = empty(l:raw_path) ? v:null : fnamemodify(l:raw_path, ':p')
  let l:ft = getbufvar(l:src_buf, '&filetype', '')
  let l:args = type(a:extra_args) == v:t_list ? copy(a:extra_args) : split(a:extra_args)

  let s:state.req_seq += 1
  let l:my_seq = s:state.req_seq
  if s:state.ir_bufnr > 0 && bufexists(s:state.ir_bufnr)
    call setbufvar(s:state.ir_bufnr, 'vice_passes_status', 'loading…')
    call s:write_buf(s:state.ir_bufnr, ['; Running optimization pass pipeline…'])
  endif
  call vice#compat#notify('Running optimization pass pipeline…', 'info')
  let l:params = {
        \ 'pane_id': '__opt_pipeline__',
        \ 'source_text': l:source_text,
        \ 'source_path': l:source_path,
        \ 'filetype': empty(l:ft) ? v:null : l:ft,
        \ 'extra_args': l:args,
        \ 'changed_only': a:bang ? v:false : v:true,
        \ 'demangle': get(g:, 'vice_demangle', 1) ? v:true : v:false,
        \ 'timeout_ms': max([get(g:, 'vice_timeout_ms', 10000), 15000]),
        \ }

  return vice#rpc#request(
        \ 'opt_pipeline',
        \ l:params,
        \ {err, res -> s:on_passes_response(l:my_seq, err, res)}
        \ )
endfunction
