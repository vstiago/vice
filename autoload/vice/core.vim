" autoload/vice/core.vim — Buffer-scoped multi-pane session manager for vice

let s:sessions = {}
let s:dst_to_pane = {}
let s:pane_seq = 0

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
  setlocal tabstop=8
  setlocal filetype=asm

  let l:label = empty(a:compiler_id) ? 'auto' : a:compiler_id
  let l:buf_name = 'vice://' . l:label . '/' . l:pane_id
  silent! execute 'file ' . fnameescape(l:buf_name)

  let l:flags_str = empty(a:extra_args) ? '' : (' ' . join(a:extra_args, ' '))
  let b:vice_status = l:label . l:flags_str
  let &l:statusline = ' [vice: %{get(b:, "vice_status", "")}]%=%l/%L '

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
        \ 'last_request_id': 0,
        \ 'last_tick': -1,
        \ 'stale': 0,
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
        \ }

  let l:req_id = vice#rpc#request(
        \ 'compile',
        \ l:params,
        \ {err, res -> vice#view#on_compile_response(a:src_bufnr, a:pane_id, l:tick, err, res)}
        \ )
  if l:req_id > 0
    let l:pane.last_request_id = l:req_id
    let l:pane.last_tick = l:tick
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
    let l:flags_str = empty(l:args) ? '' : (' ' . join(l:args, ' '))
    call setbufvar(l:pane.dst_bufnr, 'vice_status', l:pane.compiler_id . l:flags_str)
    call vice#core#compile_pane(l:pane.src_bufnr, l:pane.pane_id)
    return
  endif

  let l:sess = vice#core#get_session(l:cur)
  if empty(l:sess)
    call vice#compat#notify('No active vice pane for current buffer.', 'warn')
    return
  endif
  for l:p in values(l:sess.mirrors)
    let l:p.extra_args = copy(l:args)
    let l:flags_str = empty(l:args) ? '' : (' ' . join(l:args, ' '))
    call setbufvar(l:p.dst_bufnr, 'vice_status', l:p.compiler_id . l:flags_str)
  endfor
  call vice#core#compile_all_mirrors(l:sess.src_bufnr)
endfunction

function! vice#core#trust_file(path) abort
  let l:target = empty(a:path) ? expand('%:p:h') . '/.vice.toml' : fnamemodify(a:path, ':p')
  if !filereadable(l:target)
    " Try compile_commands.json in same directory if default .vice.toml was absent.
    if empty(a:path)
      let l:alt = expand('%:p:h') . '/compile_commands.json'
      if filereadable(l:alt)
        let l:target = l:alt
      endif
    endif
  endif
  if !filereadable(l:target)
    call vice#compat#notify('File not found to trust: ' . l:target, 'error')
    return
  endif

  let l:cur_buf = bufnr('%')
  call vice#rpc#request('trust', {'path': l:target}, {err, res -> s:on_trust_done(l:cur_buf, l:target, err, res)})
endfunction

function! s:on_trust_done(src_bufnr, target, err, res) abort
  if type(a:err) == v:t_dict
    call vice#compat#notify('Trust failed: ' . get(a:err, 'message', ''), 'error')
    return
  endif
  call vice#compat#notify('Trusted ' . a:target, 'info')
  call vice#core#compile_all_mirrors(a:src_bufnr)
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
  echohl Title
  echo '=== vice Compilers ==='
  echohl None
  for l:c in l:list
    let l:avail = get(l:c, 'available', 0) ? 'OK     ' : 'MISSING'
    let l:target = empty(get(l:c, 'target', '')) ? '' : (' [' . l:c.target . ']')
    echo '  ' . l:avail . ' ' . l:c.id . ' (' . get(l:c, 'source', 'builtin') . ')' . l:target . ' -> ' . get(l:c, 'executable', '')
  endfor
endfunction

" Lifecycle hooks populated in [2.2.3]; safe stub until then.
function! vice#core#setup_buffer_autocmds(src_bufnr, dst_bufnr) abort
endfunction
