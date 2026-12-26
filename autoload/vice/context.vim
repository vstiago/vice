" autoload/vice/context.vim — AI-friendly :ViceContext export (Markdown & JSON)
" Exports selected source lines, exact mapped assembly/IR per mirror, compiler
" metadata/flags, diagnostics, and the top optimization remarks (missed first)
" for pasting into AI chats or automated tools.

let s:remark_order = {'missed': 0, 'passed': 1, 'analysis': 2}

function! s:remark_cmp(a, b) abort
  let l:ka = get(s:remark_order, get(a:a, 'kind', ''), 3)
  let l:kb = get(s:remark_order, get(a:b, 'kind', ''), 3)
  if l:ka != l:kb
    return l:ka - l:kb
  endif
  return get(a:a, 'line', 0) - get(a:b, 'line', 0)
endfunction

" Primary-file remarks inside [start_line, end_line], missed remarks first,
" capped at g:vice_context_max_remarks. Returns [remarks, summary].
function! s:collect_remarks(pane, res, start_line, end_line) abort
  let l:summary = {'missed': 0, 'passed': 0, 'analysis': 0, 'total': 0, 'omitted': 0}
  let l:raw = get(a:res, 'remarks', [])
  if type(l:raw) != v:t_list
    return [[], l:summary]
  endif
  let l:filter = get(a:pane, 'remarks_filter', '')
  let l:in_range = []
  for l:r in l:raw
    if type(l:r) != v:t_dict
      continue
    endif
    let l:fid = get(l:r, 'file_id', v:null)
    let l:ln = get(l:r, 'line', v:null)
    if type(l:fid) != v:t_number || l:fid != 0 || type(l:ln) != v:t_number
          \ || l:ln < a:start_line || l:ln > a:end_line
      continue
    endif
    if !empty(l:filter) && get(l:r, 'pass_name', '') !~# l:filter
      continue
    endif
    let l:kind = get(l:r, 'kind', '')
    if has_key(l:summary, l:kind)
      let l:summary[l:kind] += 1
    endif
    call add(l:in_range, l:r)
  endfor
  let l:summary.total = len(l:in_range)
  let l:max = get(g:, 'vice_context_max_remarks', 10)
  let l:top = sort(l:in_range, function('s:remark_cmp'))
  if l:max >= 0 && len(l:top) > l:max
    let l:top = l:max == 0 ? [] : l:top[: l:max - 1]
  endif
  let l:summary.omitted = l:summary.total - len(l:top)
  return [l:top, l:summary]
endfunction

function! s:collect_mirror_slice(pane, start_line, end_line) abort
  let l:res = get(a:pane, 'last_result', v:null)
  if type(l:res) != v:t_dict
    return {}
  endif

  let l:comp = get(l:res, 'compiler', {})
  let l:lines = get(l:res, 'lines', [])
  let l:s2a = get(get(l:res, 'mappings', {}), 'source_to_asm', {})

  " Gather unique 1-based asm line numbers mapped to [start_line, end_line].
  let l:selected_set = {}
  let l:src_ln = a:start_line
  while l:src_ln <= a:end_line
    for l:asm_ln in get(l:s2a, string(l:src_ln), [])
      let l:selected_set[l:asm_ln] = 1
    endfor
    let l:src_ln += 1
  endwhile

  let l:selected_asm_nums = sort(map(keys(l:selected_set), 'str2nr(v:val)'), 'n')

  " Include the enclosing label immediately preceding the first mapped instruction.
  if !empty(l:selected_asm_nums)
    let l:first_idx = l:selected_asm_nums[0] - 1
    let l:scan = l:first_idx - 1
    while l:scan >= 0
      if get(l:lines[l:scan], 'kind', '') ==# 'label'
        let l:selected_set[l:scan + 1] = 1
        break
      endif
      let l:scan -= 1
    endwhile
    let l:selected_asm_nums = sort(map(keys(l:selected_set), 'str2nr(v:val)'), 'n')
  endif

  let l:out_lines = []
  for l:asm_ln in l:selected_asm_nums
    if l:asm_ln >= 1 && l:asm_ln <= len(l:lines)
      call add(l:out_lines, l:lines[l:asm_ln - 1])
    endif
  endfor

  let [l:remarks, l:remarks_summary] = s:collect_remarks(a:pane, l:res, a:start_line, a:end_line)

  return {
        \ 'pane_id': a:pane.pane_id,
        \ 'compiler': l:comp,
        \ 'ok': get(l:res, 'ok', 0) ? v:true : v:false,
        \ 'stale': get(a:pane, 'stale', 0) ? v:true : v:false,
        \ 'filetype': getbufvar(a:pane.dst_bufnr, '&filetype', 'asm'),
        \ 'lines': l:out_lines,
        \ 'diagnostics': get(l:res, 'diagnostics', []),
        \ 'remarks': l:remarks,
        \ 'remarks_summary': l:remarks_summary,
        \ }
endfunction

function! vice#context#build_dict(src_bufnr, start_line, end_line) abort
  let l:sess = vice#core#get_session(a:src_bufnr)
  let l:actual_src = empty(l:sess) ? a:src_bufnr : l:sess.src_bufnr
  let l:total = len(getbufline(l:actual_src, 1, '$'))
  let l:s = a:start_line < 1 ? 1 : a:start_line
  let l:e = (a:end_line < l:s || a:end_line > l:total) ? l:total : a:end_line

  let l:src_lines = getbufline(l:actual_src, l:s, l:e)
  let l:raw_name = bufname(l:actual_src)
  let l:file_label = empty(l:raw_name) ? '<unnamed>' : fnamemodify(l:raw_name, ':t')

  let l:mirrors_out = []
  if !empty(l:sess)
    for l:pane_id in vice#view#sorted_pane_ids(l:sess.mirrors)
      let l:slice = s:collect_mirror_slice(l:sess.mirrors[l:pane_id], l:s, l:e)
      if !empty(l:slice)
        call add(l:mirrors_out, l:slice)
      endif
    endfor
  endif

  return {
        \ 'schema_version': 1,
        \ 'source': {
        \   'file': l:file_label,
        \   'filetype': getbufvar(l:actual_src, '&filetype', ''),
        \   'start_line': l:s,
        \   'end_line': l:e,
        \   'lines': l:src_lines,
        \ },
        \ 'mirrors': l:mirrors_out,
        \ }
endfunction

function! vice#context#format_markdown(bundle) abort
  let l:src = a:bundle.source
  let l:out = []
  call add(l:out, '### Source: `' . l:src.file . '` (lines ' . l:src.start_line . '-' . l:src.end_line . ')')
  call add(l:out, '```' . l:src.filetype)
  let l:ln = l:src.start_line
  for l:text in l:src.lines
    call add(l:out, printf('%4d | %s', l:ln, l:text))
    let l:ln += 1
  endfor
  call add(l:out, '```')

  for l:m in a:bundle.mirrors
    let l:comp = get(l:m, 'compiler', {})
    let l:cid = get(l:comp, 'id', 'compiler')
    let l:target = get(l:comp, 'target', '')
    let l:args = join(get(l:comp, 'args', []), ' ')
    let l:hdr = '### Output: `' . l:cid . '`'
    if !empty(l:target)
      let l:hdr .= ' [' . l:target . ']'
    endif
    if get(l:m, 'stale', v:false)
      let l:hdr .= ' (STALE)'
    endif
    call add(l:out, '')
    call add(l:out, l:hdr)
    if !empty(l:args)
      call add(l:out, 'Flags: `' . l:args . '`')
    endif
    call add(l:out, '```' . get(l:m, 'filetype', 'asm'))
    if empty(l:m.lines)
      call add(l:out, '; (no mapped output lines for selected range)')
    else
      for l:item in l:m.lines
        let l:sl = get(l:item, 'source_line', v:null)
        let l:suffix = type(l:sl) == v:t_number ? ('  ; line ' . l:sl) : ''
        call add(l:out, get(l:item, 'text', '') . l:suffix)
      endfor
    endif
    call add(l:out, '```')

    let l:diags = get(l:m, 'diagnostics', [])
    if !empty(l:diags)
      call add(l:out, 'Diagnostics:')
      for l:d in l:diags
        call add(l:out, '- `' . get(l:d, 'severity', 'error') . '` ' . get(l:d, 'file', '') . ':' . string(get(l:d, 'line', 0)) . ': ' . get(l:d, 'message', ''))
      endfor
    endif

    let l:remarks = get(l:m, 'remarks', [])
    let l:rsum = get(l:m, 'remarks_summary', {})
    if get(l:rsum, 'total', 0) > 0
      call add(l:out, printf('Optimization remarks (top %d of %d; %d missed, %d passed, %d analysis):',
            \ len(l:remarks), l:rsum.total, l:rsum.missed, l:rsum.passed, l:rsum.analysis))
      for l:r in l:remarks
        let l:func = get(l:r, 'function', v:null)
        let l:pass = get(l:r, 'pass_name', '')
        call add(l:out, '- `' . get(l:r, 'kind', '') . '` line ' . get(l:r, 'line', 0) . ': '
              \ . (empty(l:pass) ? '' : (l:pass . ': ')) . get(l:r, 'message', '')
              \ . (type(l:func) == v:t_string && !empty(l:func) ? (' (in `' . l:func . '`)') : ''))
      endfor
    endif
  endfor

  return join(l:out, "\n") . "\n"
endfunction

function! vice#context#export(line1, line2, range_given, bang, format_arg) abort
  let l:cur = bufnr('%')
  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    call vice#compat#notify('No active vice session. Run :ViceOpen first.', 'warn')
    return ''
  endif

  let l:fmt = empty(a:format_arg) ? 'markdown' : tolower(trim(a:format_arg))
  if l:fmt !=# 'markdown' && l:fmt !=# 'md' && l:fmt !=# 'json'
    call vice#compat#notify('Unsupported :ViceContext format: ' . l:fmt . ' (use markdown or json)', 'error')
    return ''
  endif

  let l:total = len(getbufline(l:sess.src_bufnr, 1, '$'))
  let l:s = a:range_given > 0 ? a:line1 : 1
  let l:e = a:range_given > 0 ? a:line2 : l:total

  let l:bundle = vice#context#build_dict(l:sess.src_bufnr, l:s, l:e)
  let l:rendered = l:fmt ==# 'json'
        \ ? json_encode(l:bundle) . "\n"
        \ : vice#context#format_markdown(l:bundle)

  " Always populate unnamed register; also populate system clipboard if supported.
  call setreg('"', l:rendered)
  if has('clipboard')
    silent! call setreg('+', l:rendered)
  endif

  if a:bang
    new
    setlocal buftype=nofile bufhidden=wipe noswapfile nobuflisted nomodeline
    let &l:filetype = l:fmt ==# 'json' ? 'json' : 'markdown'
    silent! file vice://context
    call setline(1, split(l:rendered, "\n", 1))
    setlocal nomodifiable nomodified
    nnoremap <buffer> <silent> q :<C-u>bwipeout!<CR>
  else
    let l:dest = has('clipboard') ? 'clipboard (+) and unnamed register' : 'unnamed register (")'
    call vice#compat#notify('Copied ' . l:fmt . ' context (lines ' . l:s . '-' . l:e . ') to ' . l:dest . '.', 'info')
  endif

  return l:rendered
endfunction
