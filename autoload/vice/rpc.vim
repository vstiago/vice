" autoload/vice/rpc.vim — Async binary NDJSON JSON-RPC 2.0 client (Vim + Neovim)
" Vim:    job_start(..., {'mode': 'nl'}) + ch_sendraw()
" Neovim: jobstart(...) + partial-chunk line accumulator + chansend()

let s:job = has('nvim') ? 0 : v:null
let s:next_id = 1
let s:pending = {}
let s:nvim_partial = ''
let s:stderr_tail = []
let s:start_time = 0
let s:consecutive_crashes = 0
let s:backoff_until = 0

function! vice#rpc#is_running() abort
  if has('nvim')
    if s:job <= 0
      return 0
    endif
    return jobwait([s:job], 0)[0] == -1
  else
    return type(s:job) == v:t_job && job_status(s:job) ==# 'run'
  endif
endfunction

function! vice#rpc#last_stderr() abort
  return copy(s:stderr_tail)
endfunction

function! s:handle_ndjson_line(line) abort
  let l:trimmed = trim(a:line)
  if empty(l:trimmed)
    return
  endif

  try
    let l:msg = json_decode(l:trimmed)
  catch
    return
  endtry

  if type(l:msg) != v:t_dict || !has_key(l:msg, 'id')
    return
  endif
  let s:consecutive_crashes = 0

  let l:key = string(l:msg['id'])
  if !has_key(s:pending, l:key)
    return
  endif

  let l:Cb = remove(s:pending, l:key)
  if type(l:Cb) != v:t_func
    return
  endif

  if has_key(l:msg, 'error') && !empty(l:msg['error'])
    call call(l:Cb, [l:msg['error'], v:null])
  else
    call call(l:Cb, [v:null, get(l:msg, 'result', v:null)])
  endif
endfunction

function! s:vim_on_out(channel, msg) abort
  call s:handle_ndjson_line(a:msg)
endfunction

function! s:vim_on_err(channel, msg) abort
  call add(s:stderr_tail, a:msg)
  if len(s:stderr_tail) > 50
    call remove(s:stderr_tail, 0)
  endif
endfunction

function! s:nvim_on_stdout(job_id, data, event) abort
  if empty(a:data)
    return
  endif
  if len(a:data) == 1
    let s:nvim_partial .= a:data[0]
    return
  endif

  let l:first = s:nvim_partial . a:data[0]
  call s:handle_ndjson_line(l:first)

  let l:idx = 1
  let l:last = len(a:data) - 1
  while l:idx < l:last
    call s:handle_ndjson_line(a:data[l:idx])
    let l:idx += 1
  endwhile

  let s:nvim_partial = a:data[l:last]
endfunction

function! s:nvim_on_stderr(job_id, data, event) abort
  for l:line in a:data
    if !empty(l:line)
      call add(s:stderr_tail, l:line)
      if len(s:stderr_tail) > 50
        call remove(s:stderr_tail, 0)
      endif
    endif
  endfor
endfunction

function! s:fail_all_pending(message) abort
  let l:pending = s:pending
  let s:pending = {}
  let l:err = {'code': -32000, 'message': a:message}
  for l:Cb in values(l:pending)
    if type(l:Cb) == v:t_func
      try
        call call(l:Cb, [l:err, v:null])
      catch
      endtry
    endif
  endfor
endfunction

function! s:on_exit(job_or_id, status, ...) abort
  " Ignore late exit callbacks from an older, already-replaced worker job.
  if has('nvim')
    if s:job <= 0 || a:job_or_id != s:job
      return
    endif
  else
    if type(s:job) != v:t_job || a:job_or_id != s:job
      return
    endif
  endif

  let s:nvim_partial = ''
  let s:job = has('nvim') ? 0 : v:null
  let l:detail = ''
  if a:status != 0 && !empty(s:stderr_tail)
    let l:detail = ': ' . s:stderr_tail[-1]
  endif
  if a:status != 0 && (localtime() - s:start_time) <= 2
    let s:consecutive_crashes += 1
    if s:consecutive_crashes >= 3
      let s:backoff_until = localtime() + 5
    endif
  else
    let s:consecutive_crashes = 0
  endif
  call s:fail_all_pending('vice worker exited (status ' . a:status . ')' . l:detail)
endfunction

function! vice#rpc#ensure_started() abort
  if vice#rpc#is_running()
    return 1
  endif
  if s:backoff_until > 0 && localtime() < s:backoff_until
    call vice#compat#notify('vice worker crashed repeatedly; backing off briefly. Check :ViceCheckHealth.', 'error')
    return 0
  endif

  let l:engine = vice#bootstrap#resolve_engine()
  if !get(l:engine, 'ok', 0)
    echohl ErrorMsg
    echom 'vice: ' . get(l:engine, 'error', 'failed to locate vice-core engine')
    echohl None
    return 0
  endif

  let s:nvim_partial = ''
  let s:stderr_tail = []
  let s:start_time = localtime()

  if has('nvim')
    let l:opts = {
          \ 'on_stdout': function('s:nvim_on_stdout'),
          \ 'on_stderr': function('s:nvim_on_stderr'),
          \ 'on_exit': function('s:on_exit'),
          \ }
    if !empty(l:engine.env)
      let l:opts['env'] = l:engine.env
    endif
    let s:job = jobstart(l:engine.argv, l:opts)
    if s:job <= 0
      let s:job = 0
      echohl ErrorMsg
      echom 'vice: failed to start worker via jobstart()'
      echohl None
      return 0
    endif
  else
    let l:opts = {
          \ 'mode': 'nl',
          \ 'out_cb': function('s:vim_on_out'),
          \ 'err_cb': function('s:vim_on_err'),
          \ 'exit_cb': function('s:on_exit'),
          \ }
    if !empty(l:engine.env)
      let l:opts['env'] = l:engine.env
    endif
    let s:job = job_start(l:engine.argv, l:opts)
    if type(s:job) != v:t_job || job_status(s:job) !=# 'run'
      let s:job = v:null
      echohl ErrorMsg
      echom 'vice: failed to start worker via job_start()'
      echohl None
      return 0
    endif
  endif

  return 1
endfunction

function! s:send_json(obj) abort
  let l:payload = json_encode(a:obj) . "\n"
  if has('nvim')
    call chansend(s:job, l:payload)
  else
    let l:ch = job_getchannel(s:job)
    call ch_sendraw(l:ch, l:payload)
  endif
endfunction

function! vice#rpc#request(method, params, callback) abort
  if !vice#rpc#ensure_started()
    return 0
  endif

  let l:id = s:next_id
  let s:next_id += 1
  if type(a:callback) == v:t_func
    let s:pending[string(l:id)] = a:callback
  endif

  let l:msg = {
        \ 'jsonrpc': '2.0',
        \ 'id': l:id,
        \ 'method': a:method,
        \ 'params': a:params,
        \ }
  try
    call s:send_json(l:msg)
  catch
    if has_key(s:pending, string(l:id))
      call remove(s:pending, string(l:id))
    endif
    if type(a:callback) == v:t_func
      let l:Cb = a:callback
      try
        call call(l:Cb, [{'code': -32001, 'message': 'Failed to write to vice RPC worker: ' . v:exception}, v:null])
      catch
      endtry
    endif
    return 0
  endtry

  return l:id
endfunction

function! vice#rpc#notify(method, params) abort
  if !vice#rpc#is_running()
    return 0
  endif
  let l:msg = {
        \ 'jsonrpc': '2.0',
        \ 'method': a:method,
        \ 'params': a:params,
        \ }
  try
    call s:send_json(l:msg)
    return 1
  catch
    return 0
  endtry
endfunction

function! vice#rpc#stop() abort
  if !vice#rpc#is_running()
    let s:job = has('nvim') ? 0 : v:null
    let s:pending = {}
    return
  endif

  try
    call s:send_json({'jsonrpc': '2.0', 'id': s:next_id, 'method': 'shutdown', 'params': {}})
    let s:next_id += 1
  catch
  endtry

  if has('nvim')
    call jobwait([s:job], 300)
    if vice#rpc#is_running()
      call jobstop(s:job)
    endif
    let s:job = 0
  else
    let l:waited = 0
    while l:waited < 300 && job_status(s:job) ==# 'run'
      sleep 20m
      let l:waited += 20
    endwhile
    if job_status(s:job) ==# 'run'
      call job_stop(s:job)
    endif
    let s:job = v:null
  endif

  let s:nvim_partial = ''
  call s:fail_all_pending('vice worker stopped')
endfunction
