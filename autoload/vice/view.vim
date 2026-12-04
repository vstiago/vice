" autoload/vice/view.vim — Compiler-agnostic View renderer, highlights & cursor sync

function! s:write_scratch_lines(bufnr, lines) abort
  if !bufexists(a:bufnr)
    return
  endif
  call setbufvar(a:bufnr, '&modifiable', 1)
  try
    silent! call deletebufline(a:bufnr, 1, '$')
    if empty(a:lines)
      call setbufline(a:bufnr, 1, [''])
    else
      call setbufline(a:bufnr, 1, a:lines)
    endif
  finally
    call setbufvar(a:bufnr, '&modifiable', 0)
  endtry
endfunction

function! s:pane_status_base(pane) abort
  let l:flags = empty(a:pane.extra_args) ? '' : (' ' . join(a:pane.extra_args, ' '))
  return a:pane.compiler_id . l:flags
endfunction

function! vice#view#render_highlights(sess) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return
  endif

  call vice#compat#clear_highlights(a:sess.src_bufnr)
  for l:pane in values(a:sess.mirrors)
    if bufexists(l:pane.dst_bufnr)
      call vice#compat#clear_highlights(l:pane.dst_bufnr)
    endif
  endfor

  if !get(a:sess, 'highlights_enabled', 1)
    return
  endif

  " Assign a deterministic color index to each mapped primary source line across all mirrors.
  let l:all_src_lines = {}
  for l:pane in values(a:sess.mirrors)
    if type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
      continue
    endif
    let l:s2a = get(get(l:pane.last_result, 'mappings', {}), 'source_to_asm', {})
    for l:line_key in keys(l:s2a)
      let l:all_src_lines[str2nr(l:line_key)] = 1
    endfor
  endfor

  let l:sorted_lines = sort(map(keys(l:all_src_lines), 'str2nr(v:val)'), 'n')
  let l:color_for_src = {}
  let l:color_idx = 1
  for l:src_line in l:sorted_lines
    let l:color_for_src[l:src_line] = l:color_idx
    call vice#compat#highlight_line(a:sess.src_bufnr, l:src_line, l:color_idx)
    let l:color_idx += 1
  endfor

  for l:pane in values(a:sess.mirrors)
    if type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
      continue
    endif
    if !bufexists(l:pane.dst_bufnr)
      continue
    endif
    let l:s2a = get(get(l:pane.last_result, 'mappings', {}), 'source_to_asm', {})
    for [l:line_key, l:asm_lines] in items(l:s2a)
      let l:cidx = get(l:color_for_src, str2nr(l:line_key), 0)
      if l:cidx <= 0
        continue
      endif
      for l:asm_lnum in l:asm_lines
        call vice#compat#highlight_line(l:pane.dst_bufnr, l:asm_lnum, l:cidx)
      endfor
    endfor
  endfor
endfunction

function! vice#view#toggle_highlights() abort
  let l:sess = vice#core#get_session(bufnr('%'))
  if empty(l:sess)
    call vice#compat#notify('No active vice session for current buffer.', 'warn')
    return
  endif
  let l:sess.highlights_enabled = !get(l:sess, 'highlights_enabled', 1)
  call vice#view#render_highlights(l:sess)
endfunction

function! vice#view#on_compile_response(src_bufnr, pane_id, sent_tick, err, res) abort
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess) || !has_key(l:sess.mirrors, a:pane_id)
    return
  endif
  let l:pane = l:sess.mirrors[a:pane_id]
  if !bufexists(l:pane.dst_bufnr)
    return
  endif

  " Ignore cancelled RPC responses silently.
  if type(a:err) == v:t_dict
    if get(a:err, 'code', 0) == -32800
      return
    endif
    call vice#compat#notify('RPC error: ' . get(a:err, 'message', ''), 'error')
    return
  endif

  if type(a:res) != v:t_dict
    return
  endif

  " Drop stale async responses superseded by a newer buffer tick.
  let l:resp_tick = get(a:res, 'buffer_tick', a:sent_tick)
  if type(l:resp_tick) == v:t_number && l:resp_tick < l:pane.last_tick
    return
  endif

  let l:diags = get(a:res, 'diagnostics', [])
  call vice#compat#set_diagnostics(a:src_bufnr, l:diags)

  if get(a:res, 'ok', 0)
    let l:text_lines = map(copy(get(a:res, 'lines', [])), 'get(v:val, "text", "")')
    call s:write_scratch_lines(l:pane.dst_bufnr, l:text_lines)
    let l:pane.last_result = a:res
    let l:pane.stale = 0
    call vice#compat#set_stale_dim(l:pane.dst_bufnr, 0)

    let l:status = s:pane_status_base(l:pane)
    if get(a:res, 'truncated', 0)
      let l:status .= ' [TRUNCATED]'
    endif
    call setbufvar(l:pane.dst_bufnr, 'vice_status', l:status)
    call vice#view#render_highlights(l:sess)
  else
    let l:pane.stale = 1
    let l:err_kind = get(a:res, 'error_kind', 'compile_error')
    call setbufvar(l:pane.dst_bufnr, 'vice_status', s:pane_status_base(l:pane) . ' [STALE: ' . l:err_kind . ']')

    if type(l:pane.last_result) == v:t_dict && get(l:pane.last_result, 'ok', 0)
      " Keep last valid assembly visible, dimmed with a stale indicator.
      call vice#compat#set_stale_dim(l:pane.dst_bufnr, 1)
    else
      let l:err_lines = ['; Compilation failed (' . l:err_kind . ')']
      for l:d in l:diags
        call add(l:err_lines, '; ' . get(l:d, 'file', '') . ':' . string(get(l:d, 'line', 0)) . ': ' . get(l:d, 'severity', 'error') . ': ' . get(l:d, 'message', ''))
      endfor
      if empty(l:diags) && !empty(get(a:res, 'raw_stderr', ''))
        for l:line in split(a:res.raw_stderr, "\n")
          call add(l:err_lines, '; ' . l:line)
        endfor
      endif
      call s:write_scratch_lines(l:pane.dst_bufnr, l:err_lines)
      call vice#compat#set_stale_dim(l:pane.dst_bufnr, 1)
    endif
  endif
endfunction
