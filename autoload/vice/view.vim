" autoload/vice/view.vim — Compiler-agnostic View renderer, highlights & cursor sync

let s:syncing = 0
let s:diff_seq = 0
let s:reg_families = {}

function! s:init_reg_families() abort
  if !empty(s:reg_families)
    return
  endif
  let l:groups = [
        \ ['rax', 'eax', 'ax', 'al', 'ah'],
        \ ['rbx', 'ebx', 'bx', 'bl', 'bh'],
        \ ['rcx', 'ecx', 'cx', 'cl', 'ch'],
        \ ['rdx', 'edx', 'dx', 'dl', 'dh'],
        \ ['rsi', 'esi', 'si', 'sil'],
        \ ['rdi', 'edi', 'di', 'dil'],
        \ ['rbp', 'ebp', 'bp', 'bpl'],
        \ ['rsp', 'esp', 'sp', 'spl'],
        \ ['xzr', 'wzr'],
        \ ['lr'],
        \ ['fp'],
        \ ]
  for l:n in range(8, 15)
    call add(l:groups, ['r' . l:n, 'r' . l:n . 'd', 'r' . l:n . 'w', 'r' . l:n . 'b'])
  endfor
  for l:n in range(0, 31)
    call add(l:groups, ['xmm' . l:n, 'ymm' . l:n, 'zmm' . l:n])
  endfor
  for l:n in range(0, 30)
    call add(l:groups, ['x' . l:n, 'w' . l:n])
  endfor
  for l:n in range(0, 31)
    call add(l:groups, ['v' . l:n, 'q' . l:n, 'd' . l:n, 's' . l:n, 'h' . l:n, 'b' . l:n])
  endfor
  for l:grp in l:groups
    for l:reg in l:grp
      let s:reg_families[l:reg] = l:grp
    endfor
  endfor
endfunction

function! s:is_func_boundary(line) abort
  if a:line =~# '^define\s'
    return 1
  endif
  if a:line =~# '^[^ \t].*:\s*$' && a:line !~# '^\(\.L\|LBB\|\$L\|\$LN\)'
    return 1
  endif
  return 0
endfunction

function! s:extract_reg_or_ssa_token(line, col1, ft) abort
  call s:init_reg_families()
  if empty(a:line) || a:col1 < 1
    return {}
  endif
  let l:idx = a:col1 - 1
  if l:idx >= len(a:line)
    let l:idx = len(a:line) - 1
  endif

  " 1. Check for %token (LLVM SSA %var/%0 OR AT&T x86 register %eax/%rax)
  if a:line[l:idx] =~# '[%A-Za-z0-9_.$]'
    let l:s = l:idx
    while l:s > 0 && a:line[l:s - 1] =~# '[A-Za-z0-9_.$]'
      let l:s -= 1
    endwhile
    if l:s > 0 && a:line[l:s - 1] ==# '%'
      let l:s -= 1
    endif
    let l:e = l:idx
    while l:e + 1 < len(a:line) && a:line[l:e + 1] =~# '[A-Za-z0-9_.$]'
      let l:e += 1
    endwhile
    let l:tok = strpart(a:line, l:s, l:e - l:s + 1)
    if l:tok =~# '^%[A-Za-z0-9_.$]\+$'
      let l:bare = tolower(strpart(l:tok, 1))
      if a:ft !=# 'llvm' && has_key(s:reg_families, l:bare)
        return {'kind': 'reg', 'members': s:reg_families[l:bare]}
      endif
      return {'kind': 'ssa', 'token': l:tok}
    endif
  endif

  " 2. Check for plain register name (Intel x86-64 or ARM64)
  if a:line[l:idx] !~# '[A-Za-z0-9_]'
    return {}
  endif
  let l:s = l:idx
  while l:s > 0 && a:line[l:s - 1] =~# '[A-Za-z0-9_]'
    let l:s -= 1
  endwhile
  let l:e = l:idx
  while l:e + 1 < len(a:line) && a:line[l:e + 1] =~# '[A-Za-z0-9_]'
    let l:e += 1
  endwhile
  if l:s > 0 && a:line[l:s - 1] =~# '[.@$]'
    return {}
  endif
  let l:word = tolower(strpart(a:line, l:s, l:e - l:s + 1))
  if has_key(s:reg_families, l:word)
    return {'kind': 'reg', 'members': s:reg_families[l:word]}
  endif
  return {}
endfunction

let s:reg_hl_cache = {}

function! vice#view#highlight_reg_under_cursor(bufnr) abort
  if !bufexists(a:bufnr) || bufnr('%') != a:bufnr
    return 0
  endif
  if !get(g:, 'vice_reg_highlight', 1)
    if has_key(s:reg_hl_cache, a:bufnr)
      call remove(s:reg_hl_cache, a:bufnr)
    endif
    call vice#compat#clear_reg_highlights(a:bufnr)
    return 0
  endif

  let l:cur_lnum = line('.')
  let l:tick = getbufvar(a:bufnr, 'changedtick', -1)
  let l:line = getline('.')
  let l:col1 = col('.')
  let l:ft = getbufvar(a:bufnr, '&filetype', '')
  let l:tok = s:extract_reg_or_ssa_token(l:line, l:col1, l:ft)
  if empty(l:tok)
    let l:prev = get(s:reg_hl_cache, a:bufnr, {})
    if get(l:prev, 'key', 'x') ==# '' && get(l:prev, 'tick', -2) == l:tick
      return 0
    endif
    let s:reg_hl_cache[a:bufnr] = {'line': l:cur_lnum, 'key': '', 'tick': l:tick, 'count': 0}
    call vice#compat#clear_reg_highlights(a:bufnr)
    return 0
  endif

  let l:tok_key = l:tok.kind . ':' . (l:tok.kind ==# 'ssa' ? l:tok.token : join(l:tok.members, ','))
  let l:prev = get(s:reg_hl_cache, a:bufnr, {})
  if get(l:prev, 'line', -1) == l:cur_lnum
        \ && get(l:prev, 'key', '') ==# l:tok_key
        \ && get(l:prev, 'tick', -2) == l:tick
    return get(l:prev, 'count', 0)
  endif

  let l:total = line('$')
  let l:min_ln = max([1, l:cur_lnum - 400])
  let l:max_ln = min([l:total, l:cur_lnum + 400])
  " Read the ±400-line window once instead of issuing hundreds of getline(ln) calls.
  let l:window = getline(l:min_ln, l:max_ln)

  let l:start_ln = l:cur_lnum
  while l:start_ln > l:min_ln && !s:is_func_boundary(l:window[l:start_ln - l:min_ln])
    let l:start_ln -= 1
  endwhile
  let l:end_ln = l:cur_lnum
  while l:end_ln < l:max_ln
    if l:end_ln + 1 <= l:max_ln && s:is_func_boundary(l:window[l:end_ln + 1 - l:min_ln])
      break
    endif
    let l:end_ln += 1
  endwhile

  if l:tok.kind ==# 'ssa'
    let l:esc = escape(l:tok.token, '\.^$*~[]')
    let l:pat = '\C' . l:esc . '\ze\([^A-Za-z0-9_.$]\|$\)'
  else
    let l:alt = join(l:tok.members, '\|')
    let l:pat = '\c\(%\|^\|\A\)\zs\(' . l:alt . '\)\>\ze'
  endif

  let l:spans = []
  let l:ln = l:start_ln
  while l:ln <= l:end_ln
    let l:text = l:window[l:ln - l:min_ln]
    let l:pos = 0
    while l:pos < len(l:text)
      let l:m = matchstrpos(l:text, l:pat, l:pos)
      let l:mstart = l:m[1]
      let l:mend = l:m[2]
      if l:mstart < 0 || l:mend <= l:mstart
        break
      endif
      if l:tok.kind ==# 'reg'
        " Skip tokens preceded by '.', '@', '$' (directives/labels) or identifier/digit chars (e.g. 0x1a).
        if l:mstart > 0 && l:text[l:mstart - 1] =~# '[.@$0-9A-Za-z_]'
          let l:pos = l:mend
          continue
        endif
      elseif l:mstart > 0 && l:text[l:mstart - 1] =~# '[A-Za-z0-9_.$%]'
        let l:pos = l:mend
        continue
      endif
      call add(l:spans, [l:ln, l:mstart + 1, l:mend - l:mstart])
      let l:pos = l:mend
    endwhile
    let l:ln += 1
  endwhile

  let l:count = vice#compat#set_reg_highlights(a:bufnr, l:spans)
  let s:reg_hl_cache[a:bufnr] = {'line': l:cur_lnum, 'key': l:tok_key, 'tick': l:tick, 'count': l:count}
  return l:count
endfunction

function! vice#view#toggle_reg_highlight() abort
  let g:vice_reg_highlight = get(g:, 'vice_reg_highlight', 1) ? 0 : 1
  let l:cur = bufnr('%')
  if g:vice_reg_highlight
    if !empty(vice#core#get_pane_for_buf(l:cur)) || bufname(l:cur) =~# '^vice://'
      call vice#view#highlight_reg_under_cursor(l:cur)
    endif
  else
    for l:sess in values(vice#core#all_sessions())
      for l:p in values(l:sess.mirrors)
        call vice#compat#clear_reg_highlights(l:p.dst_bufnr)
      endfor
    endfor
    call vice#compat#clear_reg_highlights(l:cur)
  endif
  call vice#compat#notify('Register/SSA highlighting ' . (g:vice_reg_highlight ? 'enabled' : 'disabled'), 'info')
  return g:vice_reg_highlight
endfunction

function! s:buf_line_count(bufnr) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  if has('nvim')
    return nvim_buf_line_count(a:bufnr)
  endif
  let l:info = getbufinfo(a:bufnr)
  return empty(l:info) ? 0 : get(l:info[0], 'linecount', 0)
endfunction

function! s:pane_seq_num(pane_id) abort
  return str2nr(substitute(a:pane_id, '^pane_', '', ''))
endfunction

function! s:compare_pane_ids(a, b) abort
  let l:na = s:pane_seq_num(a:a)
  let l:nb = s:pane_seq_num(a:b)
  return l:na == l:nb ? 0 : (l:na > l:nb ? 1 : -1)
endfunction

function! vice#view#sorted_pane_ids(mirrors) abort
  return sort(keys(a:mirrors), function('s:compare_pane_ids'))
endfunction

function! s:write_scratch_lines(bufnr, lines) abort
  if !bufexists(a:bufnr)
    return
  endif
  let l:winid = bufwinid(a:bufnr)
  let l:saved_view = {}
  if l:winid != -1
    let l:saved_view = win_execute(l:winid, 'let s:_tmp_view = winsaveview()') ==# '' ? get(s:, '_tmp_view', {}) : {}
  endif

  let l:new_lines = empty(a:lines) ? [''] : a:lines
  let l:old_count = s:buf_line_count(a:bufnr)
  call setbufvar(a:bufnr, '&modifiable', 1)
  try
    call setbufline(a:bufnr, 1, l:new_lines)
    if l:old_count > len(l:new_lines)
      silent! call deletebufline(a:bufnr, len(l:new_lines) + 1, '$')
    endif
  finally
    call setbufvar(a:bufnr, '&modifiable', 0)
  endtry

  if l:winid != -1 && !empty(l:saved_view)
    let l:max_ln = len(l:new_lines)
    if get(l:saved_view, 'lnum', 1) > l:max_ln
      let l:saved_view.lnum = l:max_ln
    endif
    if get(l:saved_view, 'topline', 1) > l:max_ln
      let l:saved_view.topline = max([1, l:max_ln - 5])
    endif
    let s:_tmp_view = l:saved_view
    silent! call win_execute(l:winid, 'call winrestview(s:_tmp_view)')
  endif
endfunction

function! s:pane_status_base(pane) abort
  let l:flags = empty(a:pane.extra_args) ? '' : (' ' . join(a:pane.extra_args, ' '))
  return a:pane.compiler_id . l:flags
endfunction

function! vice#view#format_snapshot_badge(pane) abort
  let l:snap = get(a:pane, 'snapshot', v:null)
  if type(l:snap) != v:t_dict
    return ''
  endif
  let l:prefix = empty(get(l:snap, 'label', '')) ? 'snap:' : ('snap:' . l:snap.label)
  if type(a:pane.last_result) != v:t_dict || !get(a:pane.last_result, 'ok', 0)
    return '[' . l:prefix . ' pinned]'
  endif

  let l:cur_insns = vice#core#count_instructions(a:pane.last_result)
  let l:snap_insns = get(l:snap, 'instruction_count', 0)
  if get(l:snap, 'has_instructions', 0) || l:cur_insns > 0
    let l:delta = l:cur_insns - l:snap_insns
    let l:unit = abs(l:delta) == 1 ? 'insn' : 'insns'
  else
    let l:cur_lines = len(get(a:pane.last_result, 'lines', []))
    let l:delta = l:cur_lines - get(l:snap, 'line_count', 0)
    let l:unit = abs(l:delta) == 1 ? 'line' : 'lines'
  endif

  if l:delta == 0
    return '[' . l:prefix . ' =]'
  elseif l:delta > 0
    return '[' . l:prefix . ' +' . l:delta . ' ' . l:unit . ']'
  else
    return '[' . l:prefix . ' ' . l:delta . ' ' . l:unit . ']'
  endif
endfunction

function! vice#view#update_pane_status(pane, ...) abort
  let l:err_kind = a:0 > 0 ? a:1 : ''
  let l:status = s:pane_status_base(a:pane)
  if get(a:pane, 'compiling', 0)
    let l:status .= ' […]'
  elseif !empty(l:err_kind)
    let l:status .= ' [STALE: ' . l:err_kind . ']'
  elseif type(a:pane.last_result) == v:t_dict && get(a:pane.last_result, 'truncated', 0)
    let l:status .= ' [TRUNCATED]'
  endif
  let l:badge = vice#view#format_snapshot_badge(a:pane)
  if !empty(l:badge)
    let l:status .= ' ' . l:badge
  endif
  let l:rmode = get(a:pane, 'remarks', 'off')
  if l:rmode !=# 'off'
    let l:rfilter = get(a:pane, 'remarks_filter', '')
    let l:status .= ' [remarks:' . l:rmode . (empty(l:rfilter) ? '' : ('/' . l:rfilter . '/')) . ']'
  endif
  if get(g:, 'vice_show_source_heat', 0)
    let l:sc_badge = getbufvar(a:pane.src_bufnr, 'vice_source_cost_status', '')
    if !empty(l:sc_badge)
      let l:status .= ' ' . l:sc_badge
    endif
  endif
  if bufexists(a:pane.dst_bufnr)
    call setbufvar(a:pane.dst_bufnr, 'vice_status', l:status)
  endif
  return l:status
endfunction

function! vice#view#render_highlights(sess, ...) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return
  endif
  let l:target_pane_id = a:0 >= 1 ? a:1 : ''

  if !get(a:sess, 'highlights_enabled', 1)
    call vice#compat#clear_highlights(a:sess.src_bufnr)
    for l:pane in values(a:sess.mirrors)
      if bufexists(l:pane.dst_bufnr)
        call vice#compat#clear_highlights(l:pane.dst_bufnr)
      endif
    endfor
    let a:sess._last_color_for_src = {}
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
  let l:src_items = []
  let l:color_idx = 1
  for l:src_line in l:sorted_lines
    let l:color_for_src[l:src_line] = l:color_idx
    call add(l:src_items, [l:src_line, l:color_idx])
    let l:color_idx += 1
  endfor

  " If the color assignment is unchanged and a single pane responded, only re-render that pane.
  let l:single_pane_only = !empty(l:target_pane_id)
        \ && has_key(a:sess.mirrors, l:target_pane_id)
        \ && get(a:sess, '_last_color_for_src', {}) == l:color_for_src
  let a:sess._last_color_for_src = l:color_for_src

  if !l:single_pane_only
    call vice#compat#clear_highlights(a:sess.src_bufnr)
    call vice#compat#highlight_lines(a:sess.src_bufnr, l:src_items)
  endif

  let l:panes = l:single_pane_only ? [a:sess.mirrors[l:target_pane_id]] : values(a:sess.mirrors)
  for l:pane in l:panes
    if !bufexists(l:pane.dst_bufnr)
      continue
    endif
    call vice#compat#clear_highlights(l:pane.dst_bufnr)
    if type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
      continue
    endif
    let l:s2a = get(get(l:pane.last_result, 'mappings', {}), 'source_to_asm', {})
    let l:dst_items = []
    for [l:line_key, l:asm_lines] in items(l:s2a)
      let l:cidx = get(l:color_for_src, str2nr(l:line_key), 0)
      if l:cidx <= 0
        continue
      endif
      for l:asm_lnum in l:asm_lines
        call add(l:dst_items, [l:asm_lnum, l:cidx])
      endfor
    endfor
    call vice#compat#highlight_lines(l:pane.dst_bufnr, l:dst_items)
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

function! vice#view#render_metrics(sess) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return {}
  endif
  if !get(a:sess, 'show_metrics', 0)
    call vice#compat#clear_metrics(a:sess.src_bufnr)
    return {}
  endif

  let l:counts = {}
  for l:pid in vice#view#sorted_pane_ids(a:sess.mirrors)
    let l:pane = a:sess.mirrors[l:pid]
    if get(l:pane, 'stale', 0) || type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
      continue
    endif
    for l:line in get(l:pane.last_result, 'lines', [])
      if get(l:line, 'kind', '') !=# 'instruction'
        continue
      endif
      if get(l:line, 'source_file_id', -1) != 0
        continue
      endif
      let l:sline = get(l:line, 'source_line', v:null)
      if type(l:sline) == v:t_number && l:sline >= 1
        let l:k = string(l:sline)
        let l:counts[l:k] = get(l:counts, l:k, 0) + 1
      endif
    endfor
    break
  endfor

  call vice#compat#set_metrics(a:sess.src_bufnr, l:counts)
  return l:counts
endfunction

function! vice#view#toggle_metrics() abort
  let l:sess = vice#core#get_session(bufnr('%'))
  if empty(l:sess)
    call vice#compat#notify('No active vice session for current buffer.', 'warn')
    return 0
  endif
  let l:next = !get(l:sess, 'show_metrics', 0)
  if l:next && !vice#compat#has_virtual_text()
    call vice#compat#notify('Inline instruction counts require Neovim or Vim 9.0.0185+ virtual text support.', 'warn')
    return 0
  endif
  let l:sess.show_metrics = l:next
  call vice#view#render_metrics(l:sess)
  call vice#compat#notify('Inline instruction counts ' . (l:sess.show_metrics ? 'enabled' : 'disabled'), 'info')
  return l:sess.show_metrics
endfunction

function! vice#view#render_diagnostics(sess) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return
  endif
  let l:src_tail = tolower(fnamemodify(bufname(a:sess.src_bufnr), ':t'))
  let l:multi = len(a:sess.mirrors) > 1
  let l:merged = []
  let l:seen = {}

  for l:pid in vice#view#sorted_pane_ids(a:sess.mirrors)
    let l:pane = a:sess.mirrors[l:pid]
    let l:prefix = l:multi ? ('[' . get(l:pane, 'compiler_id', 'vice') . '] ') : ''
    for l:d in get(l:pane, 'diagnostics', [])
      let l:item = copy(l:d)
      let l:msg = get(l:item, 'message', '')
      let l:dfile = get(l:item, 'file', '')
      let l:dtail = tolower(fnamemodify(l:dfile, ':t'))
      if !empty(l:dfile) && l:dfile !=# '<stdin>' && !empty(l:src_tail) && l:dtail !=# l:src_tail
        let l:msg = fnamemodify(l:dfile, ':t') . ': ' . l:msg
      endif
      let l:item.message = l:prefix . l:msg
      let l:dedup = string(get(l:item, 'line', 0)) . '|' . get(l:item, 'severity', '') . '|' . l:item.message
      if !has_key(l:seen, l:dedup)
        let l:seen[l:dedup] = 1
        call add(l:merged, l:item)
      endif
    endfor
  endfor

  call vice#compat#set_diagnostics(a:sess.src_bufnr, l:merged)
endfunction

" ---------------------------------------------------------------------------
" Optimization remarks (:ViceRemarks)
" ---------------------------------------------------------------------------

let s:remark_rank = {'missed': 3, 'passed': 2, 'analysis': 1}
let s:remark_list_title = 'vice remarks'
let s:remark_echo_line = {}

function! s:remark_sort(a, b) abort
  if a:a.line != a:b.line
    return a:a.line - a:b.line
  endif
  return a:a.col - a:b.col
endfunction

" Primary-file remarks from every pane with remarks enabled, de-duplicated and
" sorted by (line, col). Remarks without a source location stay in the result
" (and :ViceContext) but cannot be anchored to a buffer line.
function! vice#view#collect_remarks(sess) abort
  let l:items = []
  if empty(a:sess)
    return l:items
  endif
  let l:multi = len(a:sess.mirrors) > 1
  let l:seen = {}
  for l:pid in vice#view#sorted_pane_ids(a:sess.mirrors)
    let l:pane = a:sess.mirrors[l:pid]
    if get(l:pane, 'remarks', 'off') ==# 'off' || type(l:pane.last_result) != v:t_dict
      continue
    endif
    let l:filter = get(l:pane, 'remarks_filter', '')
    let l:prefix = l:multi ? ('[' . get(l:pane, 'compiler_id', 'vice') . '] ') : ''
    let l:remarks = get(l:pane.last_result, 'remarks', [])
    if type(l:remarks) != v:t_list
      continue
    endif
    for l:r in l:remarks
      if type(l:r) != v:t_dict
        continue
      endif
      let l:fid = get(l:r, 'file_id', v:null)
      let l:lnum = get(l:r, 'line', v:null)
      if type(l:fid) != v:t_number || l:fid != 0 || type(l:lnum) != v:t_number || l:lnum < 1
        continue
      endif
      let l:pass = get(l:r, 'pass_name', '')
      if !empty(l:filter) && l:pass !~# l:filter
        continue
      endif
      let l:kind = get(l:r, 'kind', 'analysis')
      if !has_key(s:remark_rank, l:kind)
        let l:kind = 'analysis'
      endif
      let l:col = get(l:r, 'column', v:null)
      let l:msg = get(l:r, 'message', '')
      let l:key = l:lnum . '|' . l:kind . '|' . l:pass . '|' . l:msg
      if has_key(l:seen, l:key)
        continue
      endif
      let l:seen[l:key] = 1
      let l:func = get(l:r, 'function', v:null)
      call add(l:items, {
            \ 'line': l:lnum,
            \ 'col': type(l:col) == v:t_number && l:col >= 1 ? l:col : 1,
            \ 'kind': l:kind,
            \ 'pass_name': l:pass,
            \ 'message': l:msg,
            \ 'function': type(l:func) == v:t_string ? l:func : '',
            \ 'text': l:prefix . '[' . l:kind . '] ' . (empty(l:pass) ? '' : (l:pass . ': ')) . l:msg,
            \ })
    endfor
  endfor
  return sort(l:items, function('s:remark_sort'))
endfunction

" One virtual-text label per source line: the most important remark kind wins
" (missed > passed > analysis) and the rest are summarised as "(+N)".
function! vice#view#group_remarks_by_line(items) abort
  let l:by_line = {}
  for l:it in a:items
    let l:k = string(l:it.line)
    if !has_key(l:by_line, l:k)
      let l:by_line[l:k] = {'line': l:it.line, 'kind': l:it.kind, 'text': l:it.text, 'count': 1}
      continue
    endif
    let l:g = l:by_line[l:k]
    let l:g.count += 1
    if s:remark_rank[l:it.kind] > s:remark_rank[l:g.kind]
      let l:g.kind = l:it.kind
      let l:g.text = l:it.text
    endif
  endfor
  let l:max_width = get(g:, 'vice_remarks_max_width', 100)
  for l:g in values(l:by_line)
    let l:label = l:g.text
    if l:max_width > 0 && strchars(l:label) > l:max_width
      let l:label = strcharpart(l:label, 0, l:max_width - 1) . '…'
    endif
    if l:g.count > 1
      let l:label .= ' (+' . (l:g.count - 1) . ')'
    endif
    let l:g.label = l:label
  endfor
  return l:by_line
endfunction

function! s:remarks_list_target() abort
  if !get(g:, 'vice_diagnostics_loclist', 1)
    return 'none'
  endif
  let l:target = get(g:, 'vice_remarks_list', 'quickfix')
  return index(['quickfix', 'loclist', 'none'], l:target) >= 0 ? l:target : 'quickfix'
endfunction

" Finds the quickfix/location list owned by vice (by title) so updates replace
" it in place without clobbering the user's current :grep/:make list.
function! s:find_remarks_list(winid) abort
  let l:last = a:winid > 0 ? getloclist(a:winid, {'nr': '$'}).nr : getqflist({'nr': '$'}).nr
  let l:nr = l:last
  while l:nr >= 1
    let l:info = a:winid > 0 ? getloclist(a:winid, {'nr': l:nr, 'title': 1}) : getqflist({'nr': l:nr, 'title': 1})
    if get(l:info, 'title', '') ==# s:remark_list_title
      return l:nr
    endif
    let l:nr -= 1
  endwhile
  return 0
endfunction

function! s:set_remarks_list(src_bufnr, items, target) abort
  if a:target ==# 'none'
    return
  endif
  let l:winid = 0
  if a:target ==# 'loclist'
    let l:winid = bufwinid(a:src_bufnr)
    if l:winid == -1
      return
    endif
  endif
  let l:nr = s:find_remarks_list(l:winid)
  if l:nr == 0 && empty(a:items)
    return
  endif
  let l:qf_items = []
  for l:it in a:items
    call add(l:qf_items, {
          \ 'bufnr': a:src_bufnr,
          \ 'lnum': l:it.line,
          \ 'col': l:it.col,
          \ 'type': l:it.kind ==# 'missed' ? 'W' : 'I',
          \ 'text': l:it.text . (empty(l:it.function) ? '' : (' (in ' . l:it.function . ')')),
          \ })
  endfor
  let l:what = {'title': s:remark_list_title, 'items': l:qf_items}
  if l:nr > 0
    let l:what.nr = l:nr
    let l:action = 'r'
  else
    let l:action = ' '
  endif
  if l:winid > 0
    call setloclist(l:winid, [], l:action, l:what)
  else
    call setqflist([], l:action, l:what)
  endif
endfunction

function! vice#view#clear_remarks_list(src_bufnr) abort
  let l:target = s:remarks_list_target()
  if l:target ==# 'none'
    return
  endif
  if l:target ==# 'loclist' && bufwinid(a:src_bufnr) == -1
    return
  endif
  call s:set_remarks_list(a:src_bufnr, [], l:target)
endfunction

function! vice#view#render_remarks(sess) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return []
  endif
  let l:items = vice#view#collect_remarks(a:sess)
  let a:sess.remarks_items = l:items
  let a:sess.remarks_by_line = vice#view#group_remarks_by_line(l:items)
  let l:active = 0
  for l:pane in values(a:sess.mirrors)
    if get(l:pane, 'remarks', 'off') !=# 'off'
      let l:active = 1
      break
    endif
  endfor
  let a:sess.remarks_display = vice#compat#set_remarks(a:sess.src_bufnr, a:sess.remarks_by_line)
  if l:active || !empty(get(a:sess, 'remarks_listed', []))
    call s:set_remarks_list(a:sess.src_bufnr, l:items, s:remarks_list_target())
  endif
  let a:sess.remarks_listed = copy(l:items)
  if l:active
    call vice#view#install_remark_mappings(a:sess.src_bufnr)
  endif
  return l:items
endfunction

" Install buffer-local ]r / [r in src_bufnr when any mirror has remarks active.
function! vice#view#maybe_install_remark_mappings(src_bufnr) abort
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess)
    return
  endif
  for l:pane in values(l:sess.mirrors)
    if get(l:pane, 'remarks', 'off') !=# 'off'
      call vice#view#install_remark_mappings(a:src_bufnr)
      return
    endif
  endfor
endfunction

" Buffer-local ]r / [r in the source buffer (never overriding user mappings).
" Works even when triggered from a vice:// mirror pane via win_execute().
function! vice#view#install_remark_mappings(src_bufnr) abort
  if !get(g:, 'vice_remark_mappings', 1) || !bufexists(a:src_bufnr)
    return
  endif
  if bufnr('%') != a:src_bufnr
    let l:win = bufwinid(a:src_bufnr)
    if l:win != -1 && exists('*win_execute')
      call win_execute(l:win, 'call vice#view#install_remark_mappings(' . a:src_bufnr . ')')
    endif
    " When src_bufnr has no window, BufEnter installs maps lazily (respecting global maps).
    return
  endif
  if get(b:, 'vice_remark_maps', 0)
    return
  endif
  let l:installed = []
  if empty(maparg(']r', 'n'))
    nmap <buffer> <silent> ]r <Plug>(ViceRemarkNext)
    call add(l:installed, ']r')
  endif
  if empty(maparg('[r', 'n'))
    nmap <buffer> <silent> [r <Plug>(ViceRemarkPrev)
    call add(l:installed, '[r')
  endif
  let b:vice_remark_installed_maps = l:installed
  let b:vice_remark_maps = 1
endfunction

" Remove only the ]r / [r buffer-local mappings that vice installed and still owns.
function! vice#view#remove_remark_mappings(src_bufnr) abort
  if !bufexists(a:src_bufnr) || !getbufvar(a:src_bufnr, 'vice_remark_maps', 0)
    return
  endif
  let l:installed = getbufvar(a:src_bufnr, 'vice_remark_installed_maps', [])
  if bufnr('%') == a:src_bufnr
    for l:lhs in l:installed
      let l:plug = l:lhs ==# ']r' ? '<Plug>(ViceRemarkNext)' : '<Plug>(ViceRemarkPrev)'
      if maparg(l:lhs, 'n') ==# l:plug
        silent! execute 'nunmap <buffer> ' . l:lhs
      endif
    endfor
  elseif has('nvim')
    let l:bmaps = nvim_buf_get_keymap(a:src_bufnr, 'n')
    for l:lhs in l:installed
      let l:plug = l:lhs ==# ']r' ? '<Plug>(ViceRemarkNext)' : '<Plug>(ViceRemarkPrev)'
      if !empty(filter(copy(l:bmaps), {_, m -> m.lhs ==# l:lhs && get(m, 'rhs', '') ==# l:plug}))
        silent! call nvim_buf_del_keymap(a:src_bufnr, 'n', l:lhs)
      endif
    endfor
  else
    let l:win = bufwinid(a:src_bufnr)
    if l:win != -1 && exists('*win_execute')
      call win_execute(l:win, 'call vice#view#remove_remark_mappings(' . a:src_bufnr . ')')
    endif
    " Leave b:vice_remark_maps set when hidden in classic Vim so cleanup can retry on BufEnter.
    return
  endif
  call setbufvar(a:src_bufnr, 'vice_remark_installed_maps', [])
  call setbufvar(a:src_bufnr, 'vice_remark_maps', 0)
endfunction

function! s:echo_remark(text) abort
  let l:max = &columns - 12
  let l:msg = (l:max > 10 && strchars(a:text) > l:max) ? (strcharpart(a:text, 0, l:max - 1) . '…') : a:text
  echo l:msg
endfunction

" Jumps to the next (dir > 0) / previous (dir < 0) source line with a remark,
" honouring 'wrapscan'. Returns the target line or 0.
function! vice#view#remark_jump(dir, ...) abort
  let l:sess = vice#core#get_session(bufnr('%'))
  if empty(l:sess) || bufnr('%') != l:sess.src_bufnr
    call vice#compat#notify(']r/[r work in the source buffer of an active vice session.', 'warn')
    return 0
  endif
  let l:lines = map(keys(get(l:sess, 'remarks_by_line', {})), 'str2nr(v:val)')
  if empty(l:lines)
    call vice#compat#notify('No optimization remarks (try :ViceRemarks all).', 'warn')
    return 0
  endif
  call sort(l:lines, 'n')
  let l:count = a:0 > 0 && a:1 > 0 ? a:1 : 1
  let l:cur = line('.')
  let l:target = 0
  while l:count > 0
    let l:next = 0
    if a:dir > 0
      for l:ln in l:lines
        if l:ln > l:cur
          let l:next = l:ln
          break
        endif
      endfor
      if l:next == 0 && &wrapscan
        let l:next = l:lines[0]
      endif
    else
      for l:ln in reverse(copy(l:lines))
        if l:ln < l:cur
          let l:next = l:ln
          break
        endif
      endfor
      if l:next == 0 && &wrapscan
        let l:next = l:lines[-1]
      endif
    endif
    if l:next == 0
      break
    endif
    let l:target = l:next
    let l:cur = l:next
    let l:count -= 1
  endwhile
  if l:target == 0
    return 0
  endif
  normal! m'
  call cursor(l:target, 1)
  let l:g = get(l:sess.remarks_by_line, string(l:target), {})
  if !empty(l:g)
    call s:echo_remark(l:g.label)
  endif
  return l:target
endfunction

" Vim 8.2 / no-virtual-text fallback: echo the remark of the cursor line.
function! s:echo_remark_on_cursor(sess) abort
  if get(a:sess, 'remarks_display', '') !=# 'signs'
    return
  endif
  let l:key = string(a:sess.src_bufnr)
  let l:g = get(get(a:sess, 'remarks_by_line', {}), string(line('.')), {})
  if !empty(l:g)
    call s:echo_remark(l:g.label)
    let s:remark_echo_line[l:key] = 1
  elseif get(s:remark_echo_line, l:key, 0)
    echo ''
    let s:remark_echo_line[l:key] = 0
  endif
endfunction

function! vice#view#on_compile_response(src_bufnr, pane_id, sent_tick, err, res, ...) abort
  let l:sent_req_id = a:0 > 0 ? a:1 : 0
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess) || !has_key(l:sess.mirrors, a:pane_id)
    return
  endif
  let l:pane = l:sess.mirrors[a:pane_id]
  if !bufexists(l:pane.dst_bufnr)
    return
  endif

  " Drop stale async responses superseded by a newer buffer tick or request_id.
  let l:resp_tick = type(a:res) == v:t_dict ? get(a:res, 'buffer_tick', a:sent_tick) : a:sent_tick
  if type(l:resp_tick) == v:t_number && l:resp_tick < l:pane.last_tick
    return
  endif
  let l:resp_req_id = type(a:res) == v:t_dict ? get(a:res, 'request_id', v:null) : v:null
  if type(l:resp_req_id) != v:t_number && l:sent_req_id > 0
    let l:resp_req_id = l:sent_req_id
  endif
  if type(l:resp_req_id) == v:t_number && l:pane.last_request_id > 0 && l:resp_req_id < l:pane.last_request_id
    return
  endif

  " Handle RPC errors after stale filtering so superseded errors cannot clobber newer runs.
  if type(a:err) == v:t_dict
    if get(a:err, 'code', 0) == -32800
      let l:pane.compiling = 0
      call vice#view#update_pane_status(l:pane)
      return
    endif
    let l:pane.compiling = 0
    let l:pane.stale = 1
    call vice#view#update_pane_status(l:pane, 'rpc_error')
    call vice#compat#set_stale_dim(l:pane.dst_bufnr, 1)
    call vice#compat#notify('RPC error: ' . get(a:err, 'message', ''), 'error')
    return
  endif

  if type(a:res) != v:t_dict
    let l:pane.compiling = 0
    let l:pane.stale = 1
    call vice#view#update_pane_status(l:pane, 'rpc_error')
    call vice#compat#set_stale_dim(l:pane.dst_bufnr, 1)
    call vice#compat#notify('RPC error: invalid compile response', 'error')
    return
  endif

  let l:pane.compiling = 0
  let l:diags = get(a:res, 'diagnostics', [])
  let l:pane.diagnostics = l:diags
  call vice#view#render_diagnostics(l:sess)

  if get(a:res, 'ok', 0)
    let l:text_lines = map(copy(get(a:res, 'lines', [])), 'get(v:val, "text", "")')
    call s:write_scratch_lines(l:pane.dst_bufnr, l:text_lines)
    call vice#compat#clear_reg_highlights(l:pane.dst_bufnr)
    let l:pane.last_result = a:res
    let l:pane.stale = 0
    call vice#compat#set_stale_dim(l:pane.dst_bufnr, 0)

    call vice#view#update_pane_status(l:pane)
    call vice#view#render_highlights(l:sess, l:pane.pane_id)
    call vice#view#render_metrics(l:sess)
    call vice#view#render_jumps(l:pane)
    call vice#view#render_heatmap(l:pane)
    call vice#view#render_inlined(l:pane)
    call vice#view#render_remarks(l:sess)
    call vice#view#render_source_heat(l:sess)
    call vice#view#refresh_semantic_diff(l:sess)
  elseif get(a:res, 'error_kind', '') ==# 'cancelled'
    " Schema v1.x: clear the in-flight indicator for the latest cancelled run while
    " leaving pane content as-is.
    call vice#view#update_pane_status(l:pane)
    return
  else
    let l:pane.stale = 1
    let l:err_kind = get(a:res, 'error_kind', 'compile_error')
    call vice#view#update_pane_status(l:pane, l:err_kind)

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

function! s:to_int(val, default) abort
  if type(a:val) == v:t_number
    return a:val
  elseif type(a:val) == v:t_string && a:val =~# '^\s*[-+]\?\d\+\s*$'
    return str2nr(a:val)
  endif
  return a:default
endfunction

function! s:safe_move_win_cursor(winid, bufnr, target_line) abort
  if a:winid <= 0 || !bufexists(a:bufnr) || a:target_line < 1
    return
  endif
  let l:max_line = s:buf_line_count(a:bufnr)
  if l:max_line < 1
    return
  endif
  let l:clamped = a:target_line > l:max_line ? l:max_line : a:target_line
  silent! call win_execute(a:winid, 'call cursor(' . l:clamped . ', 1) | silent! normal! zv')
endfunction

function! vice#view#on_cursor_moved(bufnr) abort
  if bufnr('%') != a:bufnr
    return
  endif

  let l:sess = vice#core#get_session(a:bufnr)
  if !empty(l:sess) && a:bufnr != l:sess.src_bufnr
    call vice#view#highlight_reg_under_cursor(a:bufnr)
  endif
  if !empty(l:sess) && a:bufnr == l:sess.src_bufnr
    call s:echo_remark_on_cursor(l:sess)
  endif

  if s:syncing || !get(g:, 'vice_sync_cursor', 1) || empty(l:sess)
    return
  endif

  let l:cur_line = line('.')
  let s:syncing = 1
  try
    if a:bufnr == l:sess.src_bufnr
      " Source -> sync all open mirror panes.
      let l:line_key = string(l:cur_line)
      for l:pane in values(l:sess.mirrors)
        if type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
          continue
        endif
        let l:s2a = get(get(l:pane.last_result, 'mappings', {}), 'source_to_asm', {})
        let l:targets = get(l:s2a, l:line_key, [])
        if !empty(l:targets)
          let l:tline = s:to_int(l:targets[0], 0)
          if l:tline >= 1
            let l:winid = bufwinid(l:pane.dst_bufnr)
            call s:safe_move_win_cursor(l:winid, l:pane.dst_bufnr, l:tline)
          endif
        endif
      endfor
      let l:ibuf = vice#core#get_inspect_buf(l:sess.src_bufnr)
      if l:ibuf > 0 && bufexists(l:ibuf)
        let l:imaps = getbufvar(l:ibuf, 'vice_inspect_mappings', {})
        let l:is2a = type(l:imaps) == v:t_dict ? get(l:imaps, 'source_to_asm', {}) : {}
        let l:itargets = get(l:is2a, l:line_key, [])
        if !empty(l:itargets)
          let l:itline = s:to_int(l:itargets[0], 0)
          if l:itline >= 1
            call s:safe_move_win_cursor(bufwinid(l:ibuf), l:ibuf, l:itline)
          endif
        endif
      endif
    else
      " Mirror -> sync back to primary source buffer (only when file_id == 0).
      let l:pane = vice#core#get_pane_for_buf(a:bufnr)
      if empty(l:pane) || type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
        return
      endif
      let l:a2s = get(get(l:pane.last_result, 'mappings', {}), 'asm_to_source', {})
      let l:loc = get(l:a2s, string(l:cur_line), {})
      if type(l:loc) == v:t_dict && get(l:loc, 'file_id', -1) == 0
        let l:src_line = s:to_int(get(l:loc, 'line', 0), 0)
        if l:src_line >= 1
          let l:src_winid = bufwinid(l:sess.src_bufnr)
          call s:safe_move_win_cursor(l:src_winid, l:sess.src_bufnr, l:src_line)
        endif
      endif
    endif
  finally
    let s:syncing = 0
  endtry
endfunction

function! vice#view#on_src_inspect_cursor_moved(src_bufnr) abort
  if bufnr('%') != a:src_bufnr || s:syncing || !get(g:, 'vice_sync_cursor', 1)
    return
  endif
  if !empty(vice#core#get_session(a:src_bufnr))
    return
  endif
  let l:ibuf = vice#core#get_inspect_buf(a:src_bufnr)
  if l:ibuf <= 0 || !bufexists(l:ibuf)
    return
  endif
  let l:imaps = getbufvar(l:ibuf, 'vice_inspect_mappings', {})
  let l:is2a = type(l:imaps) == v:t_dict ? get(l:imaps, 'source_to_asm', {}) : {}
  let l:itargets = get(l:is2a, string(line('.')), [])
  if !empty(l:itargets)
    let l:target_line = s:to_int(l:itargets[0], 0)
    if l:target_line >= 1
      let s:syncing = 1
      try
        call s:safe_move_win_cursor(bufwinid(l:ibuf), l:ibuf, l:target_line)
      finally
        let s:syncing = 0
      endtry
    endif
  endif
endfunction

function! vice#view#on_inspect_cursor_moved(bufnr) abort
  if bufnr('%') != a:bufnr || !bufexists(a:bufnr)
    return
  endif
  call vice#view#highlight_reg_under_cursor(a:bufnr)
  if s:syncing || !get(g:, 'vice_sync_cursor', 1)
    return
  endif
  let l:src_bufnr = getbufvar(a:bufnr, 'vice_inspect_src_bufnr', -1)
  if l:src_bufnr <= 0 || !bufexists(l:src_bufnr)
    return
  endif
  let l:mappings = getbufvar(a:bufnr, 'vice_inspect_mappings', {})
  let l:a2s = type(l:mappings) == v:t_dict ? get(l:mappings, 'asm_to_source', {}) : {}
  let l:loc = get(l:a2s, string(line('.')), {})
  if type(l:loc) == v:t_dict && get(l:loc, 'file_id', -1) == 0
    let l:src_line = s:to_int(get(l:loc, 'line', 0), 0)
    if l:src_line >= 1
      let s:syncing = 1
      try
        call s:safe_move_win_cursor(bufwinid(l:src_bufnr), l:src_bufnr, l:src_line)
      finally
        let s:syncing = 0
      endtry
    endif
  endif
endfunction

function! vice#view#refresh_snapshot_diff(sess, pane) abort
  let l:snap = get(a:pane, 'snapshot', v:null)
  if type(l:snap) != v:t_dict
    return 0
  endif
  if !get(g:, 'vice_diff_cues', 1) || get(a:pane, 'stale', 0) || type(a:pane.last_result) != v:t_dict || !get(a:pane.last_result, 'ok', 0)
    call vice#compat#clear_diff_cues(a:pane.dst_bufnr)
    return 1
  endif

  let a:pane.snapshot_diff_seq = get(a:pane, 'snapshot_diff_seq', 0) + 1
  let l:my_seq = a:pane.snapshot_diff_seq
  let l:src_bufnr = a:sess.src_bufnr
  let l:pane_id = a:pane.pane_id
  let l:dst_bufnr = a:pane.dst_bufnr
  call vice#rpc#request(
        \ 'diff',
        \ {'left_lines': l:snap.lines, 'right_pane': l:pane_id},
        \ {err, res -> s:on_snapshot_diff_response(l:my_seq, l:src_bufnr, l:pane_id, l:dst_bufnr, 1, err, res)}
        \ )
  return 1
endfunction

function! s:on_snapshot_diff_response(seq, src_bufnr, pane_id, dst_bufnr, allow_fallback, err, res) abort
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess) || !has_key(l:sess.mirrors, a:pane_id)
    return
  endif
  let l:pane = l:sess.mirrors[a:pane_id]
  if type(get(l:pane, 'snapshot', v:null)) != v:t_dict || get(l:pane, 'snapshot_diff_seq', 0) != a:seq
    return
  endif
  if type(a:err) == v:t_dict
    if a:allow_fallback && type(l:pane.last_result) == v:t_dict
      let l:cur_lines = map(copy(get(l:pane.last_result, 'lines', [])), 'get(v:val, "text", "")')
      call vice#rpc#request(
            \ 'diff',
            \ {'left_lines': l:pane.snapshot.lines, 'right_lines': l:cur_lines},
            \ {err, res -> s:on_snapshot_diff_response(a:seq, a:src_bufnr, a:pane_id, a:dst_bufnr, 0, err, res)}
            \ )
    endif
    return
  endif
  if type(a:res) != v:t_dict
    return
  endif
  call vice#compat#apply_diff_cues(a:dst_bufnr, get(a:res, 'right_cues', {}))
endfunction

function! vice#view#refresh_semantic_diff(sess) abort
  if empty(a:sess)
    return
  endif

  let l:any_snap = 0
  for l:p in values(a:sess.mirrors)
    if vice#view#refresh_snapshot_diff(a:sess, l:p)
      let l:any_snap = 1
    endif
  endfor

  let l:ids = vice#view#sorted_pane_ids(a:sess.mirrors)
  if l:any_snap || !get(g:, 'vice_diff_cues', 1) || len(l:ids) != 2
    let s:diff_seq += 1
    for l:p in values(a:sess.mirrors)
      if type(get(l:p, 'snapshot', v:null)) != v:t_dict
        call vice#compat#clear_diff_cues(l:p.dst_bufnr)
      endif
    endfor
    return
  endif

  let l:left = a:sess.mirrors[l:ids[0]]
  let l:right = a:sess.mirrors[l:ids[1]]
  if get(l:left, 'stale', 0) || get(l:right, 'stale', 0)
    call vice#compat#clear_diff_cues(l:left.dst_bufnr)
    call vice#compat#clear_diff_cues(l:right.dst_bufnr)
    return
  endif
  if type(l:left.last_result) != v:t_dict || !get(l:left.last_result, 'ok', 0)
    return
  endif
  if type(l:right.last_result) != v:t_dict || !get(l:right.last_result, 'ok', 0)
    return
  endif

  let s:diff_seq += 1
  let l:my_seq = s:diff_seq
  let l:src_bufnr = a:sess.src_bufnr
  call vice#rpc#request(
        \ 'diff',
        \ {'left_pane': l:left.pane_id, 'right_pane': l:right.pane_id},
        \ {err, res -> s:on_diff_response(l:my_seq, l:src_bufnr, l:left.dst_bufnr, l:right.dst_bufnr, 1, err, res)}
        \ )
endfunction

function! s:on_diff_response(seq, src_bufnr, left_bufnr, right_bufnr, allow_fallback, err, res) abort
  if a:seq != s:diff_seq
    return
  endif
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess) || len(l:sess.mirrors) != 2
    return
  endif
  if type(a:err) == v:t_dict
    if a:allow_fallback
      let l:ids = vice#view#sorted_pane_ids(l:sess.mirrors)
      let l:left = l:sess.mirrors[l:ids[0]]
      let l:right = l:sess.mirrors[l:ids[1]]
      if type(l:left.last_result) == v:t_dict && type(l:right.last_result) == v:t_dict
        let l:left_lines = map(copy(get(l:left.last_result, 'lines', [])), 'get(v:val, "text", "")')
        let l:right_lines = map(copy(get(l:right.last_result, 'lines', [])), 'get(v:val, "text", "")')
        call vice#rpc#request(
              \ 'diff',
              \ {'left_lines': l:left_lines, 'right_lines': l:right_lines},
              \ {err, res -> s:on_diff_response(a:seq, a:src_bufnr, a:left_bufnr, a:right_bufnr, 0, err, res)}
              \ )
      endif
    endif
    return
  endif
  if type(a:res) != v:t_dict
    return
  endif
  for l:p in values(l:sess.mirrors)
    if type(get(l:p, 'snapshot', v:null)) == v:t_dict
      return
    endif
  endfor
  call vice#compat#apply_diff_cues(a:left_bufnr, get(a:res, 'left_cues', {}))
  call vice#compat#apply_diff_cues(a:right_bufnr, get(a:res, 'right_cues', {}))
endfunction

function! vice#view#foldexpr(lnum) abort
  return s:is_func_boundary(getline(a:lnum)) ? '>1' : '='
endfunction

function! vice#view#explain_opcode(query) abort
  if !vice#rpc#ensure_started()
    return 0
  endif
  let l:cur_buf = bufnr('%')
  let l:pane = vice#core#get_pane_for_buf(l:cur_buf)
  let l:comp_id = empty(l:pane) ? '' : get(l:pane, 'compiler_id', '')
  let l:target = ''
  if !empty(l:pane) && type(l:pane.last_result) == v:t_dict
    let l:comp_info = get(l:pane.last_result, 'compiler', {})
    if type(l:comp_info) == v:t_dict
      if !empty(get(l:comp_info, 'id', ''))
        let l:comp_id = l:comp_info.id
      endif
      let l:target = get(l:comp_info, 'target', '')
    endif
  endif
  if empty(l:target)
    let l:itarget = getbufvar(l:cur_buf, 'vice_inspect_target', '')
    if type(l:itarget) == v:t_string && !empty(l:itarget)
      let l:target = l:itarget
    endif
  endif

  let l:text = empty(a:query) ? getline('.') : a:query
  if empty(trim(l:text))
    call vice#compat#notify('No opcode on current line.', 'warn')
    return 0
  endif

  let l:params = {'line': l:text}
  if !empty(l:comp_id)
    let l:params.compiler_id = l:comp_id
  endif
  if !empty(l:target)
    let l:params.target = l:target
  endif
  return vice#rpc#request('explain_opcode', l:params, function('s:on_explain_response'))
endfunction

function! s:on_explain_response(err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('Explain failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  if type(a:res) != v:t_dict || !get(a:res, 'found', 0)
    let l:q = type(a:res) == v:t_dict ? get(a:res, 'query', '') : ''
    let g:vice_last_hover_lines = []
    call vice#compat#notify('No offline reference entry for: ' . trim(l:q), 'info')
    return
  endif
  let l:lines = get(a:res, 'lines', [])
  call vice#compat#show_hover(l:lines)
endfunction

function! s:extract_jump_target(line_text, cword) abort
  " 1. Explicit local/synthetic labels on the line (.LBB0_1, .L3, LBB0_1, $LN4@foo)
  let l:m = matchstr(a:line_text, '\(\.L[A-Za-z0-9_.$]\+\|LBB\d\+_\d\+\|\$LN\d\+@[A-Za-z0-9_?@]\+\)')
  if !empty(l:m)
    return {'kind': 'label', 'target': l:m}
  endif
  " 2. Python bytecode jump target `(to 44)` or JVM `goto 24` / `if_icmpge 19`
  let l:py_off = matchlist(a:line_text, '(to \(\d\+\))')
  if len(l:py_off) > 1 && !empty(l:py_off[1])
    return {'kind': 'offset', 'target': l:py_off[1]}
  endif
  let l:jvm_off = matchlist(a:line_text, '\<\(goto\|if[a-z_]*\)\s\+\(\d\+\)\s*$')
  if len(l:jvm_off) > 2 && !empty(l:jvm_off[2])
    return {'kind': 'offset', 'target': l:jvm_off[2]}
  endif
  " 3. Branch/call target operand (works even when cursor is at col 1 on the mnemonic!)
  let l:call_m = matchlist(a:line_text, '^\s*\(call\|jmp\|j[a-z]\{1,3\}\|b\|bl\|b\.[a-z]\+\)\s\+\(.\+\)$')
  if len(l:call_m) > 2 && !empty(l:call_m[2])
    let l:raw_tgt = trim(l:call_m[2])
    let l:raw_tgt = substitute(l:raw_tgt, '@PLT$', '', '')
    let l:raw_tgt = substitute(l:raw_tgt, '^%', '', '')
    return {'kind': 'label', 'target': l:raw_tgt}
  endif
  " 4. Word under cursor (stripped of punctuation / LLVM % / @PLT)
  let l:clean = substitute(a:cword, '^%\|@PLT$', '', 'g')
  if !empty(l:clean) && l:clean !~# '^\d\+$'
    return {'kind': 'label', 'target': l:clean}
  endif
  return {'kind': '', 'target': ''}
endfunction

function! vice#view#jump_to_label() abort
  let l:cur_buf = bufnr('%')
  let l:line_text = getline('.')
  let l:cword = expand('<cWORD>')
  let l:cword = substitute(l:cword, '^[,;:(<"]\+\|[,;:)>"]\+$', '', 'g')
  let l:info = s:extract_jump_target(l:line_text, l:cword)
  let l:target = l:info.target
  if empty(l:target)
    call vice#compat#notify('No jump target under cursor.', 'info')
    return 0
  endif

  let l:all_lines = getbufline(l:cur_buf, 1, '$')
  let l:exact_lnum = 0
  let l:fuzzy_lnum = 0
  let l:cur_lnum = line('.')
  let l:esc = escape(l:target, '\.^$*~[]')
  let l:idx = 1
  while l:idx <= len(l:all_lines)
    if l:idx != l:cur_lnum
      let l:ln = l:all_lines[l:idx - 1]
      if l:info.kind ==# 'offset'
        if l:ln =~# '^\s*\(>>\s*\)\?' . l:esc . '\(:\|\s\)'
          let l:exact_lnum = l:idx
          break
        endif
      elseif l:ln =~# '^' . l:esc . ':\s*$'
        let l:exact_lnum = l:idx
        break
      elseif l:fuzzy_lnum == 0 && l:ln =~# '^[^ \t].*' . l:esc . '.*:\s*$'
        let l:fuzzy_lnum = l:idx
      endif
    endif
    let l:idx += 1
  endwhile

  let l:dest = l:exact_lnum > 0 ? l:exact_lnum : l:fuzzy_lnum
  if l:dest <= 0
    call vice#compat#notify('Label not found in pane: ' . l:target, 'info')
    return 0
  endif
  normal! m'
  call cursor(l:dest, 1)
  silent! normal! zvzz
  return l:dest
endfunction

function! s:target_panes_for_current_buf() abort
  let l:cur = bufnr('%')
  let l:pane = vice#core#get_pane_for_buf(l:cur)
  if !empty(l:pane)
    return [l:pane]
  endif
  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    return []
  endif
  let l:out = []
  for l:pid in vice#view#sorted_pane_ids(l:sess.mirrors)
    call add(l:out, l:sess.mirrors[l:pid])
  endfor
  return l:out
endfunction

function! s:on_cfg_layout_response(dst_bufnr, err, res) abort
  if type(a:err) == v:t_dict || type(a:res) != v:t_dict
    return
  endif
  if !bufexists(a:dst_bufnr) || !get(g:, 'vice_show_jumps', 0)
    return
  endif
  call vice#compat#set_jumps(a:dst_bufnr, get(a:res, 'gutter', {}))
endfunction

function! vice#view#render_jumps(pane) abort
  if empty(a:pane) || !bufexists(a:pane.dst_bufnr)
    return 0
  endif
  if !get(g:, 'vice_show_jumps', 0)
    call vice#compat#clear_jumps(a:pane.dst_bufnr)
    return 0
  endif
  if !vice#rpc#is_running()
    return 0
  endif
  let l:dst = a:pane.dst_bufnr
  let l:lines = getbufline(l:dst, 1, '$')
  if empty(l:lines)
    call vice#compat#clear_jumps(l:dst)
    return 0
  endif
  return vice#rpc#request(
        \ 'cfg_layout',
        \ {'lines': l:lines},
        \ {err, res -> s:on_cfg_layout_response(l:dst, err, res)}
        \ )
endfunction

function! vice#view#toggle_jumps() abort
  let l:next = get(g:, 'vice_show_jumps', 0) ? 0 : 1
  if l:next && !vice#compat#has_virtual_text()
    call vice#compat#notify('CFG jump arrows require Neovim or Vim 9.0.0185+ virtual text support.', 'warn')
    return 0
  endif
  let g:vice_show_jumps = l:next
  for l:sess in values(vice#core#all_sessions())
    for l:p in values(l:sess.mirrors)
      call vice#view#render_jumps(l:p)
    endfor
  endfor
  call vice#compat#notify('CFG jump arrows ' . (g:vice_show_jumps ? 'enabled' : 'disabled'), 'info')
  return g:vice_show_jumps
endfunction

function! s:on_mca_heatmap_response(dst_bufnr, err, res) abort
  if type(a:err) == v:t_dict || type(a:res) != v:t_dict
    return
  endif
  if !bufexists(a:dst_bufnr) || !get(g:, 'vice_show_heatmap', 0)
    return
  endif
  call vice#compat#set_heatmap(a:dst_bufnr, get(a:res, 'metrics', []))
endfunction

function! vice#view#render_heatmap(pane) abort
  if empty(a:pane) || !bufexists(a:pane.dst_bufnr)
    return 0
  endif
  if !get(g:, 'vice_show_heatmap', 0)
    call vice#compat#clear_heatmap(a:pane.dst_bufnr)
    return 0
  endif
  if !vice#rpc#is_running()
    return 0
  endif
  let l:dst = a:pane.dst_bufnr
  let l:lines = getbufline(l:dst, 1, '$')
  if empty(l:lines)
    call vice#compat#clear_heatmap(l:dst)
    return 0
  endif
  return vice#rpc#request(
        \ 'mca_heatmap',
        \ {'lines': l:lines},
        \ {err, res -> s:on_mca_heatmap_response(l:dst, err, res)}
        \ )
endfunction

function! vice#view#toggle_heatmap() abort
  let g:vice_show_heatmap = get(g:, 'vice_show_heatmap', 0) ? 0 : 1
  for l:sess in values(vice#core#all_sessions())
    for l:p in values(l:sess.mirrors)
      call vice#view#render_heatmap(l:p)
    endfor
  endfor
  call vice#compat#notify('MCA latency heatmap ' . (g:vice_show_heatmap ? 'enabled' : 'disabled'), 'info')
  return g:vice_show_heatmap
endfunction

function! s:source_cost_badge_summary(res) abort
  if type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    return ''
  endif
  let l:insns = get(a:res, 'total_instructions', 0)
  let l:txt = string(l:insns) . (l:insns == 1 ? ' insn' : ' insns')
  if get(a:res, 'has_bytes', 0)
    let l:txt .= ' · ' . string(get(a:res, 'total_bytes', 0)) . 'B'
  endif
  if get(a:res, 'has_mca', 0)
    let l:txt .= ' · ' . string(get(a:res, 'total_mca_latency', 0)) . 'c'
  endif
  return '[cost: ' . l:txt . ']'
endfunction

function! s:clear_source_cost_state(sess) abort
  call vice#compat#clear_source_heat(a:sess.src_bufnr)
  let a:sess.source_cost = {}
  let a:sess.source_heat_display = 'none'
  call setbufvar(a:sess.src_bufnr, 'vice_source_cost_status', '')
  for l:p in values(a:sess.mirrors)
    call vice#view#update_pane_status(l:p)
  endfor
endfunction

function! s:on_source_cost_response(src_bufnr, seq, err, res) abort
  if !bufexists(a:src_bufnr)
    return
  endif
  let l:sess = vice#core#get_session(a:src_bufnr)
  if empty(l:sess)
    return
  endif
  if a:seq != get(l:sess, 'source_cost_seq', 0)
    return
  endif
  if !get(g:, 'vice_show_source_heat', 0)
    call s:clear_source_cost_state(l:sess)
    return
  endif
  if a:err isnot# v:null || type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    call s:clear_source_cost_state(l:sess)
    return
  endif
  let l:sess.source_cost = a:res
  let l:sess.source_heat_display = vice#compat#set_source_heat(a:src_bufnr, get(a:res, 'lines', []))
  let l:badge = s:source_cost_badge_summary(a:res)
  call setbufvar(a:src_bufnr, 'vice_source_cost_status', l:badge)
  for l:p in values(l:sess.mirrors)
    call vice#view#update_pane_status(l:p)
  endfor
endfunction

function! vice#view#render_source_heat(sess) abort
  if empty(a:sess) || !bufexists(a:sess.src_bufnr)
    return 0
  endif
  let a:sess.source_cost_seq = get(a:sess, 'source_cost_seq', 0) + 1
  let l:seq = a:sess.source_cost_seq
  if !get(g:, 'vice_show_source_heat', 0)
    call s:clear_source_cost_state(a:sess)
    return 0
  endif
  if !vice#rpc#is_running()
    return 0
  endif
  let l:pane = {}
  let l:cur_pane = vice#core#get_pane_for_buf(bufnr('%'))
  if !empty(l:cur_pane) && l:cur_pane.src_bufnr == a:sess.src_bufnr && type(l:cur_pane.last_result) == v:t_dict && get(l:cur_pane.last_result, 'ok', 0)
    let l:pane = l:cur_pane
  else
    for l:p in values(a:sess.mirrors)
      if type(l:p.last_result) == v:t_dict && get(l:p.last_result, 'ok', 0)
        let l:pane = l:p
        break
      endif
    endfor
  endif
  if empty(l:pane)
    call s:clear_source_cost_state(a:sess)
    return 0
  endif
  let l:src = a:sess.src_bufnr
  let l:params = {'pane_id': l:pane.pane_id, 'file_id': 0}
  return vice#rpc#request(
        \ 'source_cost',
        \ l:params,
        \ {err, res -> s:on_source_cost_response(l:src, l:seq, err, res)}
        \ )
endfunction

function! vice#view#toggle_source_heat() abort
  let g:vice_show_source_heat = get(g:, 'vice_show_source_heat', 0) ? 0 : 1
  for l:sess in values(vice#core#all_sessions())
    call vice#view#render_source_heat(l:sess)
  endfor
  call vice#compat#notify('Source cost heatmap ' . (g:vice_show_source_heat ? 'enabled' : 'disabled'), 'info')
  return g:vice_show_source_heat
endfunction

function! vice#view#render_inlined(pane) abort
  if empty(a:pane) || !bufexists(a:pane.dst_bufnr)
    return 0
  endif
  if !get(g:, 'vice_show_inlined', 0)
    call vice#compat#clear_inlined(a:pane.dst_bufnr)
    return 0
  endif
  if type(a:pane.last_result) != v:t_dict || !get(a:pane.last_result, 'ok', 0)
    call vice#compat#clear_inlined(a:pane.dst_bufnr)
    return 0
  endif
  let l:files = get(a:pane.last_result, 'files', [])
  let l:notes = {}
  let l:prev_key = ''
  for l:line in get(a:pane.last_result, 'lines', [])
    let l:fid = get(l:line, 'source_file_id', v:null)
    let l:sline = get(l:line, 'source_line', v:null)
    if type(l:fid) == v:t_number && l:fid > 0 && l:fid < len(l:files) && type(l:sline) == v:t_number && l:sline > 0
      let l:key = string(l:fid) . ':' . string(l:sline)
      if l:key !=# l:prev_key
        let l:base = fnamemodify(l:files[l:fid], ':t')
        let l:notes[string(l:line.asm_line)] = '  // inlined from ' . l:base . ':' . string(l:sline)
        let l:prev_key = l:key
      endif
    else
      let l:prev_key = ''
    endif
  endfor
  return vice#compat#set_inlined(a:pane.dst_bufnr, l:notes)
endfunction

function! vice#view#toggle_inlined() abort
  let l:next = get(g:, 'vice_show_inlined', 0) ? 0 : 1
  if l:next && !vice#compat#has_virtual_text()
    call vice#compat#notify('Inlined-function annotations require Neovim or Vim 9.0.0185+ virtual text support.', 'warn')
    return 0
  endif
  let g:vice_show_inlined = l:next
  for l:sess in values(vice#core#all_sessions())
    for l:p in values(l:sess.mirrors)
      call vice#view#render_inlined(l:p)
    endfor
  endfor
  call vice#compat#notify('Inlined-function annotations ' . (g:vice_show_inlined ? 'enabled' : 'disabled'), 'info')
  return g:vice_show_inlined
endfunction

function! vice#view#goto_inlined_source() abort
  let l:cur_buf = bufnr('%')
  let l:pane = vice#core#get_pane_for_buf(l:cur_buf)
  if empty(l:pane) || type(l:pane.last_result) != v:t_dict || !get(l:pane.last_result, 'ok', 0)
    call vice#compat#notify('No compiled assembly pane active.', 'warn')
    return 0
  endif
  let l:lnum = line('.')
  let l:mappings = get(l:pane.last_result, 'mappings', {})
  let l:a2s = get(l:mappings, 'asm_to_source', {})
  let l:loc = get(l:a2s, string(l:lnum), v:null)
  if type(l:loc) != v:t_dict
    call vice#compat#notify('No source mapping on current assembly line.', 'info')
    return 0
  endif
  let l:fid = s:to_int(get(l:loc, 'file_id', 0), -1)
  let l:sline = s:to_int(get(l:loc, 'line', 1), 0)
  if l:sline < 1
    let l:sline = 1
  endif
  let l:files = get(l:pane.last_result, 'files', [])
  if l:fid < 0 || l:fid >= len(l:files)
    return 0
  endif
  let l:path = l:files[l:fid]
  if l:fid == 0
    let l:src_win = bufwinid(l:pane.src_bufnr)
    if l:src_win != -1
      call win_gotoid(l:src_win)
      call cursor(l:sline, 1)
      silent! normal! zvzz
      return 1
    endif
  endif
  if filereadable(l:path)
    let l:src_win = bufwinid(l:pane.src_bufnr)
    if l:src_win != -1
      call win_gotoid(l:src_win)
    endif
    execute 'edit +' . string(l:sline) . ' ' . fnameescape(l:path)
    silent! normal! zvzz
    return 1
  endif
  call vice#compat#notify('Inlined from ' . l:path . ':' . string(l:sline) . ' (file not on disk)', 'info')
  return 0
endfunction
