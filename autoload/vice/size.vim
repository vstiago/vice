" autoload/vice/size.vim — :ViceSize foldable Section -> Namespace -> Symbol tree pane (#289)

let s:state = {}

function! s:anchor_bufnr(name) abort
  return bufnr('^' . escape(a:name, '\.^$*~[]') . '$')
endfunction

function! s:ensure_size_buf(label) abort
  let l:name = 'vice://size/' . a:label
  let l:buf = s:anchor_bufnr(l:name)
  if l:buf != -1 && bufexists(l:buf)
    let l:win = bufwinid(l:buf)
    if l:win != -1
      call win_gotoid(l:win)
    else
      execute 'rightbelow vsplit | buffer ' . l:buf
    endif
    return l:buf
  endif
  rightbelow vnew
  execute 'silent file ' . fnameescape(l:name)
  let l:buf = bufnr('%')
  setlocal buftype=nofile bufhidden=wipe nobuflisted noswapfile nowrap nomodeline
  setlocal filetype=vice_size
  setlocal foldmethod=expr foldexpr=vice#size#foldexpr(v:lnum) foldenable foldlevel=1
  nnoremap <buffer> <silent> <CR> :call vice#size#open_current()<CR>
  nnoremap <buffer> <silent> q :<C-u>bwipeout!<CR>
  execute 'augroup ViceSize_' . l:buf
    autocmd!
    execute 'autocmd BufWipeout <buffer=' . l:buf . '> call vice#size#on_buf_wipe(' . l:buf . ')'
  augroup END
  return l:buf
endfunction

function! vice#size#foldexpr(lnum) abort
  let l:line = getline(a:lnum)
  if l:line =~# '^== '
    return '>1'
  elseif l:line =~# '^  \['
    return '>2'
  elseif l:line =~# '^  [^ ]'
    return '1'
  elseif l:line =~# '^    '
    return '2'
  endif
  return '0'
endfunction

function! vice#size#on_buf_wipe(dst_bufnr) abort
  if has_key(s:state, string(a:dst_bufnr))
    call remove(s:state, string(a:dst_bufnr))
  endif
  let l:grp = 'ViceSize_' . a:dst_bufnr
  if exists('#' . l:grp)
    silent! execute 'autocmd! ' . l:grp
    silent! execute 'augroup! ' . l:grp
  endif
endfunction

function! vice#size#get_state(dst_bufnr) abort
  return get(s:state, string(a:dst_bufnr), {})
endfunction

function! vice#size#open_current() abort
  let l:st = get(s:state, string(bufnr('%')), {})
  if empty(l:st)
    return ''
  endif
  let l:sym = get(get(l:st, 'row_map', {}), string(line('.')), '')
  let l:bin = get(l:st, 'bin_path', '')
  if empty(l:sym) || empty(l:bin)
    return ''
  endif
  call vice#core#inspect_bin([l:bin, l:sym])
  return l:sym
endfunction

function! s:safe_str(val, fallback) abort
  return type(a:val) == v:t_string && !empty(a:val) ? a:val : a:fallback
endfunction

function! s:safe_int(val) abort
  let l:t = type(a:val)
  if l:t == v:t_number
    return a:val < 0 ? 0 : a:val
  elseif l:t == v:t_float
    let l:n = float2nr(a:val)
    return l:n < 0 ? 0 : l:n
  endif
  return 0
endfunction

function! s:format_bytes(n) abort
  let l:n = s:safe_int(a:n)
  if l:n >= 1048576
    return printf('%6.1fM', l:n / 1048576.0)
  elseif l:n >= 1024
    return printf('%6.1fK', l:n / 1024.0)
  endif
  return printf('%6dB', l:n)
endfunction

function! s:buf_label(bin_path) abort
  let l:norm = substitute(a:bin_path, '\\', '/', 'g')
  let l:base = fnamemodify(l:norm, ':t')
  let l:hash = sha256(l:norm)[0:6]
  return l:base . ' [' . l:hash . ']'
endfunction

function! s:on_size_response(dst_bufnr, bin_path, seq, err, res) abort
  if !bufexists(a:dst_bufnr)
    return
  endif
  let l:st = get(s:state, string(a:dst_bufnr), {})
  if empty(l:st) || a:seq != get(l:st, 'seq', 0)
    return
  endif
  call setbufvar(a:dst_bufnr, '&modifiable', 1)
  if type(a:err) == v:t_dict || type(a:res) != v:t_dict || !get(a:res, 'ok', 0)
    let l:msg = type(a:err) == v:t_dict
          \ ? s:safe_str(get(a:err, 'message', ''), 'size error')
          \ : (type(a:res) == v:t_dict ? s:safe_str(get(a:res, 'error', ''), 'size error') : 'size error')
    let l:st.row_map = {}
    let l:st.last_result = v:null
    call deletebufline(a:dst_bufnr, 1, '$')
    call setbufline(a:dst_bufnr, 1, ['; vice size error: ' . l:msg])
    call setbufvar(a:dst_bufnr, '&modifiable', 0)
    call setbufvar(a:dst_bufnr, '&modified', 0)
    return
  endif

  let l:lines = [
        \ printf('; vice size: %s (sections: %s, symbols: %s)',
        \   fnamemodify(a:bin_path, ':t'),
        \   trim(s:format_bytes(get(a:res, 'total_section_bytes', 0))),
        \   trim(s:format_bytes(get(a:res, 'total_symbol_bytes', 0)))),
        \ '; Press za to fold/unfold, <CR> on a symbol to inspect, q to close.',
        \ '',
        \ ]
  let l:row_map = {}
  let l:raw_sections = get(a:res, 'sections', [])
  let l:sections = type(l:raw_sections) == v:t_list ? l:raw_sections : []
  if !empty(l:sections)
    call add(l:lines, '== Sections (' . len(l:sections) . ')')
    for l:sec in l:sections
      if type(l:sec) != v:t_dict
        continue
      endif
      call add(l:lines, printf('  %s  %s', trim(s:format_bytes(get(l:sec, 'size', 0))), s:safe_str(get(l:sec, 'name', ''), '')))
    endfor
  endif

  " Group symbols by namespace under a foldable Section -> Namespace -> Symbol tree.
  let l:raw_symbols = get(a:res, 'symbols', [])
  let l:symbols = type(l:raw_symbols) == v:t_list ? l:raw_symbols : []
  if !empty(l:symbols)
    call add(l:lines, '== Symbols by Namespace (' . len(l:symbols) . ')')
    let l:by_ns = {}
    let l:ns_totals = {}
    for l:s in l:symbols
      if type(l:s) != v:t_dict
        continue
      endif
      let l:ns = s:safe_str(get(l:s, 'namespace', ''), '(global)')
      if !has_key(l:by_ns, l:ns)
        let l:by_ns[l:ns] = []
        let l:ns_totals[l:ns] = 0
      endif
      call add(l:by_ns[l:ns], l:s)
      let l:ns_totals[l:ns] += s:safe_int(get(l:s, 'size', 0))
    endfor
    let l:ns_list = sort(keys(l:by_ns), {a, b -> l:ns_totals[b] > l:ns_totals[a] ? 1 : (l:ns_totals[b] < l:ns_totals[a] ? -1 : (a > b ? 1 : (a < b ? -1 : 0)))})
    for l:ns in l:ns_list
      call add(l:lines, printf('  [%s] %s (%d)', trim(s:format_bytes(l:ns_totals[l:ns])), l:ns, len(l:by_ns[l:ns])))
      for l:s in l:by_ns[l:ns]
        let l:lnum = len(l:lines) + 1
        let l:sym_name = s:safe_str(get(l:s, 'name', ''), '')
        let l:display = s:safe_str(get(l:s, 'demangled', ''), l:sym_name)
        call add(l:lines, printf('    %s  %s', s:format_bytes(get(l:s, 'size', 0)), l:display))
        let l:row_map[string(l:lnum)] = l:sym_name
      endfor
    endfor
  endif

  if empty(l:sections) && empty(l:symbols)
    call add(l:lines, '; (no sections or symbols)')
  endif

  call deletebufline(a:dst_bufnr, 1, '$')
  call setbufline(a:dst_bufnr, 1, l:lines)
  call setbufvar(a:dst_bufnr, '&modifiable', 0)
  call setbufvar(a:dst_bufnr, '&modified', 0)
  let l:st.row_map = l:row_map
  let l:st.last_result = a:res
  let l:st.bin_path = a:bin_path
endfunction

function! vice#size#open(...) abort
  let l:fargs = a:0 > 0 && type(a:1) == v:t_list ? a:1 : []
  if empty(l:fargs) || empty(trim(l:fargs[0]))
    call vice#compat#notify('Usage: :ViceSize <binary>', 'warn')
    return -1
  endif
  if !vice#rpc#ensure_started()
    return -1
  endif
  let l:bin_path = fnamemodify(l:fargs[0], ':p')
  let l:label = s:buf_label(l:bin_path)
  let l:dst_bufnr = s:ensure_size_buf(l:label)
  let l:st = get(s:state, string(l:dst_bufnr), {'seq': 0})
  let l:st.seq = get(l:st, 'seq', 0) + 1
  let l:st.bin_path = l:bin_path
  let l:st.row_map = {}
  let l:st.last_result = v:null
  let s:state[string(l:dst_bufnr)] = l:st
  let l:seq = l:st.seq

  call setbufvar(l:dst_bufnr, '&modifiable', 1)
  call deletebufline(l:dst_bufnr, 1, '$')
  call setbufline(l:dst_bufnr, 1, ['; Analyzing binary size…'])
  call setbufvar(l:dst_bufnr, '&modifiable', 0)
  call setbufvar(l:dst_bufnr, '&modified', 0)

  let l:params = {
        \ 'path': l:bin_path,
        \ 'workspace_root': getcwd(),
        \ 'demangle': get(g:, 'vice_demangle', 1) ? v:true : v:false,
        \ }
  call vice#rpc#request(
        \ 'size_report',
        \ l:params,
        \ {err, res -> s:on_size_response(l:dst_bufnr, l:bin_path, l:seq, err, res)}
        \ )
  return l:dst_bufnr
endfunction
