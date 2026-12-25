" autoload/vice/profile.vim — :ViceProfile overlay with heat badges & hotspot quickfix (#284)

let s:nvim_profile_ns = has('nvim') ? nvim_create_namespace('vice_profile') : 0
let s:vim_prop_types_ready = 0
let s:state = {}

function! s:heat_hl_group(heat) abort
  if a:heat ==# 'hot'
    return 'ViceHeatHot'
  elseif a:heat ==# 'warm'
    return 'ViceHeatWarm'
  endif
  return 'ViceHeatCool'
endfunction

function! s:prop_type_name(heat) abort
  if a:heat ==# 'hot'
    return 'ViceProfileHotProp'
  elseif a:heat ==# 'warm'
    return 'ViceProfileWarmProp'
  endif
  return 'ViceProfileCoolProp'
endfunction

function! s:norm_path(path) abort
  let l:p = substitute(trim(a:path), '\\', '/', 'g')
  let l:p = substitute(l:p, '/\+', '/', 'g')
  if l:p =~# '^[A-Za-z]:/' || has('win32') || has('win64')
    let l:p = tolower(l:p)
  endif
  return l:p
endfunction

function! s:item_matches_buf(item, bufnr) abort
  let l:fpath = get(a:item, 'file', '')
  if type(l:fpath) != v:t_string || empty(l:fpath)
    return 1
  endif
  if !bufexists(a:bufnr)
    return 0
  endif
  let l:buf_full = fnamemodify(bufname(a:bufnr), ':p')
  if empty(l:buf_full)
    return 0
  endif
  let l:item_norm = s:norm_path(l:fpath)
  let l:buf_norm = s:norm_path(l:buf_full)
  if l:item_norm =~# '^/' || l:item_norm =~# '^[A-Za-z]:/'
    return l:item_norm ==# l:buf_norm
  endif
  if stridx(l:item_norm, '/') == -1
    return l:item_norm ==# s:norm_path(fnamemodify(l:buf_full, ':t'))
  endif
  return l:buf_norm =~# '\V/' . escape(l:item_norm, '\') . '\$'
endfunction

function! s:ensure_vim_props() abort
  if has('nvim') || s:vim_prop_types_ready || !exists('*prop_type_add')
    return
  endif
  for [l:pname, l:hl] in [
        \ ['ViceProfileCoolProp', 'ViceHeatCool'],
        \ ['ViceProfileWarmProp', 'ViceHeatWarm'],
        \ ['ViceProfileHotProp', 'ViceHeatHot'],
        \ ]
    if empty(prop_type_get(l:pname))
      call prop_type_add(l:pname, {'highlight': l:hl, 'combine': 1})
    endif
  endfor
  let s:vim_prop_types_ready = 1
endfunction

function! s:clear_buf(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_profile_ns, 0, -1)
  else
    if exists('*prop_remove') && has('patch-9.0.0121')
      for l:pname in ['ViceProfileCoolProp', 'ViceProfileWarmProp', 'ViceProfileHotProp']
        silent! call prop_remove({'type': l:pname, 'bufnr': a:bufnr, 'all': 1})
      endfor
    endif
    silent! call sign_unplace('vice_profile', {'buffer': a:bufnr})
  endif
endfunction

function! s:clear_quickfix() abort
  let l:qf = getqflist({'title': 1})
  if get(l:qf, 'title', '') ==# 'vice profile'
    call setqflist([], 'r', {'title': 'vice profile', 'items': []})
  endif
endfunction

function! s:apply_buf_overlay(bufnr, entries, filter_by_file) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  call s:clear_buf(a:bufnr)
  if empty(a:entries)
    return 0
  endif
  let l:max_line = len(getbufline(a:bufnr, 1, '$'))
  let l:applied = 0
  if has('nvim')
    for l:item in a:entries
      if a:filter_by_file && !s:item_matches_buf(l:item, a:bufnr)
        continue
      endif
      let l:lnum = get(l:item, 'line', 0)
      if type(l:lnum) != v:t_number || l:lnum < 1 || l:lnum > l:max_line
        continue
      endif
      let l:hl = s:heat_hl_group(get(l:item, 'heat', 'cool'))
      let l:badge = ' ' . get(l:item, 'badge', '')
      call nvim_buf_set_extmark(a:bufnr, s:nvim_profile_ns, l:lnum - 1, 0, {
            \ 'line_hl_group': l:hl,
            \ 'virt_text': [[l:badge, l:hl]],
            \ 'virt_text_pos': 'eol',
            \ 'priority': 25,
            \ })
      let l:applied += 1
    endfor
  elseif has('patch-9.0.0121') && exists('*prop_add')
    call s:ensure_vim_props()
    for l:item in a:entries
      if a:filter_by_file && !s:item_matches_buf(l:item, a:bufnr)
        continue
      endif
      let l:lnum = get(l:item, 'line', 0)
      if type(l:lnum) != v:t_number || l:lnum < 1 || l:lnum > l:max_line
        continue
      endif
      let l:pname = s:prop_type_name(get(l:item, 'heat', 'cool'))
      let l:badge = ' ' . get(l:item, 'badge', '')
      call prop_add(l:lnum, 0, {
            \ 'type': l:pname,
            \ 'bufnr': a:bufnr,
            \ 'text': l:badge,
            \ 'text_align': 'after',
            \ })
      let l:applied += 1
    endfor
  else
    call vice#compat#ensure_signs_defined()
    let l:signs = []
    for l:item in a:entries
      if a:filter_by_file && !s:item_matches_buf(l:item, a:bufnr)
        continue
      endif
      let l:lnum = get(l:item, 'line', 0)
      if type(l:lnum) != v:t_number || l:lnum < 1 || l:lnum > l:max_line
        continue
      endif
      let l:heat = get(l:item, 'heat', 'cool')
      let l:sname = l:heat ==# 'hot' ? 'ViceHeatHotSign' : (l:heat ==# 'warm' ? 'ViceHeatWarmSign' : 'ViceHeatCoolSign')
      if !empty(sign_getdefined(l:sname))
        call add(l:signs, {'id': 0, 'group': 'vice_profile', 'name': l:sname, 'buffer': a:bufnr, 'lnum': l:lnum, 'priority': 25})
        let l:applied += 1
      endif
    endfor
    if !empty(l:signs)
      call sign_placelist(l:signs)
    endif
  endif
  return l:applied
endfunction

function! s:populate_quickfix(src_bufnr, hotspots) abort
  let l:qf = []
  for l:h in a:hotspots
    let l:lnum = get(l:h, 'line', v:null)
    let l:fname = get(l:h, 'file', '')
    let l:item = {
          \ 'lnum': type(l:lnum) == v:t_number && l:lnum > 0 ? l:lnum : 1,
          \ 'text': printf('%s %s (%s)', get(l:h, 'badge', ''), get(l:h, 'symbol', ''), get(l:h, 'heat', '')),
          \ 'type': get(l:h, 'heat', '') ==# 'hot' ? 'W' : 'I',
          \ }
    if !empty(l:fname) && filereadable(l:fname)
      let l:item.filename = l:fname
    elseif bufexists(a:src_bufnr)
      let l:item.bufnr = a:src_bufnr
    endif
    call add(l:qf, l:item)
  endfor
  let l:action = get(getqflist({'title': 1}), 'title', '') ==# 'vice profile' ? 'r' : ' '
  call setqflist([], l:action, {'title': 'vice profile', 'items': l:qf})
endfunction

function! vice#profile#clear(...) abort
  let l:buf = a:0 > 0 ? a:1 : bufnr('%')
  call s:clear_buf(l:buf)
  let l:st = get(s:state, string(l:buf), {})
  if has_key(l:st, 'asm_bufnr') && bufexists(l:st.asm_bufnr)
    call s:clear_buf(l:st.asm_bufnr)
  endif
  if has_key(s:state, string(l:buf))
    call remove(s:state, string(l:buf))
  endif
  let l:grp = 'ViceProfile_' . l:buf
  if exists('#' . l:grp)
    silent! execute 'autocmd! ' . l:grp
    silent! execute 'augroup! ' . l:grp
  endif
  call s:clear_quickfix()
endfunction

function! vice#profile#get_state(src_bufnr) abort
  return get(s:state, string(a:src_bufnr), {})
endfunction

function! s:on_profile_response(src_bufnr, asm_bufnr, seq, err, res) abort
  let l:st = get(s:state, string(a:src_bufnr), {})
  if empty(l:st) || a:seq != get(l:st, 'seq', 0)
    return
  endif
  if type(a:err) == v:t_dict || type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    let l:msg = type(a:err) == v:t_dict
          \ ? get(a:err, 'message', 'profile error')
          \ : (type(a:res) == v:t_dict ? get(a:res, 'error', 'profile error') : 'profile error')
    call s:clear_buf(a:src_bufnr)
    if a:asm_bufnr > 0 && a:asm_bufnr != a:src_bufnr
      call s:clear_buf(a:asm_bufnr)
    endif
    call s:clear_quickfix()
    let l:st.last_result = v:null
    let l:st.source_count = 0
    let l:st.asm_count = 0
    call vice#compat#notify('Profile overlay failed: ' . l:msg, 'error')
    return
  endif
  let l:src_entries = get(a:res, 'source_lines', [])
  let l:asm_entries = get(a:res, 'asm_lines', [])
  let l:hotspots = get(a:res, 'hotspots', [])
  let l:st.last_result = a:res
  let l:st.source_count = s:apply_buf_overlay(a:src_bufnr, l:src_entries, 1)
  let l:st.asm_count = 0
  if a:asm_bufnr > 0 && a:asm_bufnr != a:src_bufnr
    let l:st.asm_count = s:apply_buf_overlay(a:asm_bufnr, l:asm_entries, 0)
  endif
  call s:populate_quickfix(a:src_bufnr, l:hotspots)
endfunction

function! vice#profile#open(...) abort
  let l:fargs = a:0 > 0 && type(a:1) == v:t_list ? a:1 : []
  let l:cur = bufnr('%')
  let l:src_bufnr = l:cur
  let l:asm_bufnr = -1
  let l:pane = vice#core#get_pane_for_buf(l:cur)
  if !empty(l:pane)
    let l:src_bufnr = l:pane.src_bufnr
    let l:asm_bufnr = l:cur
  elseif exists('b:vice_inspect_src_bufnr') && bufexists(b:vice_inspect_src_bufnr)
    let l:src_bufnr = b:vice_inspect_src_bufnr
    let l:asm_bufnr = l:cur
  else
    let l:sess = vice#core#get_session(l:src_bufnr)
    if !empty(l:sess) && !empty(get(l:sess, 'mirrors', {}))
      let l:first_pane = values(l:sess.mirrors)[0]
      let l:asm_bufnr = get(l:first_pane, 'dst_bufnr', -1)
    endif
  endif

  if empty(l:fargs) || l:fargs[0] ==# 'off' || l:fargs[0] ==# 'clear'
    call vice#profile#clear(l:src_bufnr)
    return 0
  endif
  if !vice#rpc#ensure_started()
    return 0
  endif

  let l:path = l:fargs[0]
  let l:symbol = len(l:fargs) >= 2 ? join(l:fargs[1:], ' ') : ''
  let l:st = get(s:state, string(l:src_bufnr), {'seq': 0})
  let l:prev_asm = get(l:st, 'asm_bufnr', -1)
  if l:prev_asm > 0 && l:prev_asm != l:asm_bufnr
    call s:clear_buf(l:prev_asm)
  endif
  let l:st.seq = get(l:st, 'seq', 0) + 1
  let l:st.asm_bufnr = l:asm_bufnr
  let l:st.last_result = v:null
  let s:state[string(l:src_bufnr)] = l:st
  let l:seq = l:st.seq

  if bufexists(l:src_bufnr)
    execute 'augroup ViceProfile_' . l:src_bufnr
      autocmd!
      execute 'autocmd BufWipeout <buffer=' . l:src_bufnr . '> call vice#profile#clear(' . l:src_bufnr . ')'
    augroup END
  endif

  let l:params = {
        \ 'path': l:path,
        \ 'workspace_root': getcwd(),
        \ 'top_n': 25,
        \ }
  if !empty(l:symbol)
    let l:params.symbol = l:symbol
  endif
  let l:bpath = getbufvar(l:asm_bufnr > 0 ? l:asm_bufnr : l:src_bufnr, 'vice_inspect_bin_path', '')
  if !empty(l:bpath)
    let l:params.binary_path = l:bpath
  endif
  return vice#rpc#request(
        \ 'profile_overlay',
        \ l:params,
        \ {err, res -> s:on_profile_response(l:src_bufnr, l:asm_bufnr, l:seq, err, res)}
        \ )
endfunction
