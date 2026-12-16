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
let s:timers = {}
let s:consecutive_timeouts = 0
let s:stopping = 0
let s:engine_notified_until = 0

" Synthetic client-side error codes (never produced by the server).
let s:ERR_WORKER_EXITED = -32000
let s:ERR_WRITE_FAILED = -32001
let s:ERR_TIMEOUT = -32002
" Restart the worker after this many consecutive client-side timeouts.
let s:MAX_CONSECUTIVE_TIMEOUTS = 3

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

" Invoke a response callback in isolation: an exception inside one callback must
" never abort the caller (dropping the remaining NDJSON lines of a chunk).
function! s:invoke(Cb, err, res) abort
  if type(a:Cb) != v:t_func
    return
  endif
  try
    call call(a:Cb, [a:err, a:res])
  catch
    " Report from a timer: an error-level message emitted inside a try/catch is
    " itself converted into an exception (e.g. Neovim's vim.notify ERROR) and
    " would escape this function, dropping the remaining lines of the chunk.
    let l:msg = 'RPC callback error: ' . v:exception . ' (' . v:throwpoint . ')'
    call timer_start(0, {-> vice#compat#notify(l:msg, 'error')})
  endtry
endfunction

function! s:stop_timer(key) abort
  if has_key(s:timers, a:key)
    silent! call timer_stop(remove(s:timers, a:key))
  endif
endfunction

function! s:stop_all_timers() abort
  for l:tid in values(s:timers)
    silent! call timer_stop(l:tid)
  endfor
  let s:timers = {}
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
  let s:consecutive_timeouts = 0

  let l:key = string(l:msg['id'])
  call s:stop_timer(l:key)
  if !has_key(s:pending, l:key)
    return
  endif

  let l:Cb = remove(s:pending, l:key)
  if has_key(l:msg, 'error') && !empty(l:msg['error'])
    call s:invoke(l:Cb, l:msg['error'], v:null)
  else
    call s:invoke(l:Cb, v:null, get(l:msg, 'result', v:null))
  endif
endfunction

function! s:on_request_timeout(key, timeout_ms, timer) abort
  if has_key(s:timers, a:key) && s:timers[a:key] == a:timer
    call remove(s:timers, a:key)
  endif
  if !has_key(s:pending, a:key)
    return
  endif
  let l:Cb = remove(s:pending, a:key)
  " Ask the worker to abandon the request (ids are numeric strings here).
  call vice#rpc#notify('cancel', {'request_id': str2nr(a:key)})
  let s:consecutive_timeouts += 1
  call s:invoke(l:Cb, {'code': s:ERR_TIMEOUT, 'message': 'vice request timed out after ' . a:timeout_ms . ' ms'}, v:null)
  if s:consecutive_timeouts >= s:MAX_CONSECUTIVE_TIMEOUTS && vice#rpc#is_running()
    let s:consecutive_timeouts = 0
    call vice#compat#notify('vice worker unresponsive; restarting it.', 'warn')
    call vice#rpc#restart()
  endif
endfunction

function! s:request_timeout_ms(params) abort
  let l:override = get(g:, 'vice_rpc_timeout_ms', 0)
  if type(l:override) == v:t_number && l:override > 0
    return l:override
  endif
  let l:base = get(g:, 'vice_timeout_ms', 10000)
  if type(a:params) == v:t_dict && type(get(a:params, 'timeout_ms', v:null)) == v:t_number
    let l:base = max([l:base, a:params.timeout_ms])
  endif
  return l:base + 2000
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
  if empty(a:data) || a:job_id != s:job
    return
  endif
  if len(a:data) == 1
    let s:nvim_partial .= a:data[0]
    return
  endif

  " Update the partial-line buffer BEFORE dispatching, so callbacks (or errors
  " inside them) can never corrupt or replay framing state.
  let l:lines = copy(a:data)
  let l:lines[0] = s:nvim_partial . l:lines[0]
  let s:nvim_partial = remove(l:lines, -1)
  for l:line in l:lines
    call s:handle_ndjson_line(l:line)
  endfor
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
  call s:stop_all_timers()
  if s:stopping
    " Editor shutdown: drop callbacks silently instead of surfacing -32000 noise.
    return
  endif
  let l:err = {'code': s:ERR_WORKER_EXITED, 'message': a:message}
  for l:Cb in values(l:pending)
    call s:invoke(l:Cb, l:err, v:null)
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

  " resolve_engine() negative-caches failures (g:vice_bootstrap_retry_s), so a
  " broken g:vice_python_cmd does not re-run blocking probes on every debounce.
  let l:engine = vice#bootstrap#resolve_engine()
  if !get(l:engine, 'ok', 0)
    if localtime() >= s:engine_notified_until
      let s:engine_notified_until = localtime() + max([1, get(g:, 'vice_bootstrap_retry_s', 30)])
      call vice#compat#notify(get(l:engine, 'error', 'failed to locate vice-core engine'), 'error')
    endif
    return 0
  endif
  let s:engine_notified_until = 0

  " Always stop the worker on exit, even for sessions that never open a mirror
  " pane (e.g. :VicePasses only).
  augroup ViceRpcLifecycle
    autocmd!
    autocmd VimLeavePre * call vice#core#shutdown_all()
  augroup END

  let s:stopping = 0
  let s:consecutive_timeouts = 0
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
          \ 'noblock': 1,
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
    let l:key = string(l:id)
    let s:pending[l:key] = a:callback
    let l:timeout = s:request_timeout_ms(a:params)
    let s:timers[l:key] = timer_start(l:timeout, function('s:on_request_timeout', [l:key, l:timeout]))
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
    let l:write_err = v:exception
    call s:stop_timer(string(l:id))
    if has_key(s:pending, string(l:id))
      call remove(s:pending, string(l:id))
    endif
    call s:invoke(a:callback, {'code': s:ERR_WRITE_FAILED, 'message': 'Failed to write to vice RPC worker: ' . l:write_err}, v:null)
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

function! s:force_stop(job, timer) abort
  if has('nvim')
    if jobwait([a:job], 0)[0] == -1
      silent! call jobstop(a:job)
    endif
  elseif type(a:job) == v:t_job && job_status(a:job) ==# 'run'
    silent! call job_stop(a:job)
  endif
endfunction

" Stop the worker. Sends `shutdown`, closes stdin and escalates to a hard stop
" after a short grace period without busy-waiting. Pending callbacks are
" dropped silently (no -32000 notifications while the editor shuts down).
function! vice#rpc#stop() abort
  let s:stopping = 1
  if !vice#rpc#is_running()
    let s:job = has('nvim') ? 0 : v:null
    let s:nvim_partial = ''
    call s:fail_all_pending('vice worker stopped')
    return
  endif

  let l:job = s:job
  try
    call s:send_json({'jsonrpc': '2.0', 'id': s:next_id, 'method': 'shutdown', 'params': {}})
    let s:next_id += 1
  catch
  endtry

  " Detach first so the exit callback of this job is ignored.
  let s:job = has('nvim') ? 0 : v:null
  let s:nvim_partial = ''
  call s:fail_all_pending('vice worker stopped')

  if has('nvim')
    silent! call chanclose(l:job, 'stdin')
    " jobwait() blocks on the process itself (no polling); bounded grace period.
    if jobwait([l:job], 300)[0] == -1
      silent! call jobstop(l:job)
    endif
  else
    silent! call ch_close_in(job_getchannel(l:job))
    if v:dying || exists('v:exiting') && v:exiting isnot# v:null
      " Vim is exiting: 'stoponexit' terminates the job; nothing else to wait for.
      return
    endif
    call timer_start(500, function('s:force_stop', [l:job]))
  endif
endfunction

" Restart the worker: fail in-flight requests (callers see -32000) and let the
" next request lazily start a fresh worker.
function! vice#rpc#restart() abort
  call s:fail_all_pending('vice worker restarted')
  call vice#rpc#stop()
  let s:stopping = 0
endfunction
