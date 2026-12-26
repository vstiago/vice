" autoload/vice/debug.vim — Debugger PC highlight in vice mirror & inspect panes (#291)

let s:active_dst = {}
let s:termdebug_src = -1
let s:termdebug_lnum = -1

function! s:norm_addr(addr) abort
  if type(a:addr) == v:t_number
    return a:addr < 0 ? '' : printf('%x', a:addr)
  endif
  if type(a:addr) != v:t_string
    return ''
  endif
  let l:s = tolower(trim(a:addr))
  if empty(l:s)
    return ''
  endif
  let l:s = substitute(l:s, '^0x', '', '')
  if l:s !~# '^[0-9a-f]\+$'
    return ''
  endif
  let l:s = substitute(l:s, '^0\+', '', '')
  return empty(l:s) ? '0' : l:s
endfunction

function! s:find_addr_lines(dst_bufnr, addr_norm) abort
  if empty(a:addr_norm) || !bufexists(a:dst_bufnr)
    return []
  endif
  let l:matches = []
  let l:lines = getbufline(a:dst_bufnr, 1, '$')
  let l:idx = 1
  for l:text in l:lines
    let l:m = matchlist(l:text, '^\s*\%(0[xX]\)\?\([0-9a-fA-F]\+\):\s')
    if !empty(l:m) && s:norm_addr(l:m[1]) ==# a:addr_norm
      call add(l:matches, l:idx)
    endif
    let l:idx += 1
  endfor
  return l:matches
endfunction

function! s:mapped_asm_lines(dst_bufnr, mappings, src_lnum, addr_norm) abort
  let l:targets = []
  if !empty(a:addr_norm)
    let l:targets = s:find_addr_lines(a:dst_bufnr, a:addr_norm)
  endif
  if empty(l:targets) && type(a:mappings) == v:t_dict && a:src_lnum > 0
    let l:s2a = get(a:mappings, 'source_to_asm', {})
    if type(l:s2a) == v:t_dict
      let l:raw = get(l:s2a, string(a:src_lnum), [])
      if type(l:raw) == v:t_list
        for l:ln in l:raw
          if type(l:ln) == v:t_number && l:ln > 0
            call add(l:targets, l:ln)
          endif
        endfor
      endif
    endif
  endif
  return l:targets
endfunction

function! s:track_dst(src_bufnr, dst_bufnr, asm_lines) abort
  let s:active_dst[string(a:dst_bufnr)] = {
        \ 'src_bufnr': a:src_bufnr,
        \ 'lines': a:asm_lines,
        \ }
  execute 'augroup ViceDebugPC_' . a:dst_bufnr
    autocmd!
    execute 'autocmd BufWipeout <buffer=' . a:dst_bufnr . '> call vice#debug#on_buf_wipe(' . a:dst_bufnr . ')'
  augroup END
  if bufexists(a:src_bufnr)
    execute 'augroup ViceDebugPCSrc_' . a:src_bufnr
      autocmd!
      execute 'autocmd BufWipeout <buffer=' . a:src_bufnr . '> call vice#debug#clear_pc(' . a:src_bufnr . ')'
    augroup END
  endif
endfunction

function! s:untrack_dst(dst_bufnr) abort
  let l:key = string(a:dst_bufnr)
  let l:src = -1
  if has_key(s:active_dst, l:key)
    let l:src = get(s:active_dst[l:key], 'src_bufnr', -1)
    call remove(s:active_dst, l:key)
  endif
  let l:grp = 'ViceDebugPC_' . a:dst_bufnr
  if exists('#' . l:grp)
    silent! execute 'autocmd! ' . l:grp
    silent! execute 'augroup! ' . l:grp
  endif
  if l:src != -1
    let l:still_used = 0
    for l:entry in values(s:active_dst)
      if get(l:entry, 'src_bufnr', -1) == l:src
        let l:still_used = 1
        break
      endif
    endfor
    if !l:still_used
      let l:sgrp = 'ViceDebugPCSrc_' . l:src
      if exists('#' . l:sgrp)
        silent! execute 'autocmd! ' . l:sgrp
        silent! execute 'augroup! ' . l:sgrp
      endif
    endif
  endif
endfunction

function! vice#debug#on_buf_wipe(dst_bufnr) abort
  call s:untrack_dst(a:dst_bufnr)
endfunction

function! vice#debug#get_state() abort
  return deepcopy(s:active_dst)
endfunction

function! vice#debug#clear_pc(...) abort
  let l:filter_src = a:0 > 0 ? a:1 : -1
  let l:keys = keys(s:active_dst)
  for l:key in l:keys
    let l:entry = s:active_dst[l:key]
    if l:filter_src != -1 && get(l:entry, 'src_bufnr', -1) != l:filter_src
      continue
    endif
    let l:dst = str2nr(l:key)
    if bufexists(l:dst)
      call vice#compat#clear_debug_pc(l:dst)
    endif
    call s:untrack_dst(l:dst)
  endfor
  if l:filter_src == -1 || l:filter_src == s:termdebug_src
    let s:termdebug_src = -1
    let s:termdebug_lnum = -1
  endif
endfunction

function! s:has_inspect_asm_buf() abort
  for l:info in getbufinfo({'bufloaded': 1})
    if getbufvar(l:info.bufnr, 'vice_inspect_src_bufnr', -1) != -1
          \ && getbufvar(l:info.bufnr, '&filetype', '') ==# 'asm'
      return 1
    endif
  endfor
  return 0
endfunction

function! vice#debug#set_pc(src_bufnr, src_lnum, ...) abort
  let l:addr_raw = a:0 > 0 ? a:1 : ''
  let l:addr_norm = s:norm_addr(l:addr_raw)
  let l:src_lnum = type(a:src_lnum) == v:t_number ? a:src_lnum : (type(a:src_lnum) == v:t_string ? str2nr(a:src_lnum) : 0)
  call vice#debug#clear_pc(a:src_bufnr)

  let l:applied = 0
  let l:sess = vice#core#get_session(a:src_bufnr)
  if !empty(l:sess)
    let l:mirrors = get(l:sess, 'mirrors', {})
    for l:pane in values(l:mirrors)
      let l:dst = get(l:pane, 'dst_bufnr', -1)
      if !bufexists(l:dst)
        continue
      endif
      let l:res = get(l:pane, 'last_result', v:null)
      let l:mappings = type(l:res) == v:t_dict ? get(l:res, 'mappings', {}) : {}
      let l:lines = s:mapped_asm_lines(l:dst, l:mappings, l:src_lnum, l:addr_norm)
      if !empty(l:lines)
        call vice#compat#set_debug_pc(l:dst, l:lines)
        call s:track_dst(a:src_bufnr, l:dst, l:lines)
        let l:applied += 1
      endif
    endfor
  endif

  " Also highlight matching :ViceInspectBin disassembly buffers (including stripped binaries by addr).
  for l:info in getbufinfo({'bufloaded': 1})
    let l:dst = l:info.bufnr
    if getbufvar(l:dst, 'vice_inspect_src_bufnr', -1) != a:src_bufnr
      continue
    endif
    if getbufvar(l:dst, '&filetype', '') !=# 'asm'
      continue
    endif
    let l:mappings = getbufvar(l:dst, 'vice_inspect_mappings', {})
    if type(l:mappings) != v:t_dict
      let l:mappings = {}
    endif
    if empty(l:mappings) && empty(l:addr_norm)
      continue
    endif
    let l:lines = s:mapped_asm_lines(l:dst, l:mappings, l:src_lnum, l:addr_norm)
    if !empty(l:lines)
      call vice#compat#set_debug_pc(l:dst, l:lines)
      call s:track_dst(a:src_bufnr, l:dst, l:lines)
      let l:applied += 1
    endif
  endfor

  return l:applied
endfunction

function! vice#debug#sync_termdebug_pc() abort
  if !get(g:, 'vice_termdebug_highlight', 1)
    if s:termdebug_src != -1
      call vice#debug#clear_pc(s:termdebug_src)
    endif
    return 0
  endif
  if !exists('*sign_getdefined') || !exists('*sign_getplaced')
    return 0
  endif
  " Zero-cost fast path when :Termdebug has not defined its debugPC sign.
  if empty(sign_getdefined('debugPC'))
    if s:termdebug_src != -1
      call vice#debug#clear_pc(s:termdebug_src)
    endif
    return 0
  endif
  " Fast path when no vice mirror or inspect disassembly buffers exist.
  if !exists('g:vice_loaded_core') || (empty(vice#core#all_sessions()) && !s:has_inspect_asm_buf())
    if s:termdebug_src != -1
      call vice#debug#clear_pc(s:termdebug_src)
    endif
    return 0
  endif
  let l:found_buf = -1
  let l:found_lnum = -1
  for l:entry in sign_getplaced('', {'group': '*'})
    for l:sign in get(l:entry, 'signs', [])
      if get(l:sign, 'name', '') ==# 'debugPC'
        let l:found_buf = get(l:entry, 'bufnr', -1)
        let l:found_lnum = get(l:sign, 'lnum', -1)
        break
      endif
    endfor
    if l:found_buf != -1
      break
    endif
  endfor
  if l:found_buf == -1 || l:found_lnum <= 0
    if s:termdebug_src != -1
      call vice#debug#clear_pc(s:termdebug_src)
    endif
    return 0
  endif
  if l:found_buf == s:termdebug_src && l:found_lnum == s:termdebug_lnum
    return 1
  endif
  if s:termdebug_src != -1 && s:termdebug_src != l:found_buf
    call vice#debug#clear_pc(s:termdebug_src)
  endif
  let l:applied = vice#debug#set_pc(l:found_buf, l:found_lnum)
  if l:applied > 0
    let s:termdebug_src = l:found_buf
    let s:termdebug_lnum = l:found_lnum
  else
    let s:termdebug_src = -1
    let s:termdebug_lnum = -1
  endif
  return l:applied
endfunction
