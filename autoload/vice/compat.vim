" autoload/vice/compat.vim — Vim 8.2+/9+ & Neovim 0.10+ compatibility shim
" Abstracts highlights (extmarks vs bufnr-keyed signs) and diagnostics UI.

let s:hl_count = 16
let s:nvim_hl_ns = has('nvim') ? nvim_create_namespace('vice_highlights') : 0
let s:nvim_stale_ns = has('nvim') ? nvim_create_namespace('vice_stale') : 0
let s:nvim_diff_ns = has('nvim') ? nvim_create_namespace('vice_diff') : 0
let s:nvim_metrics_ns = has('nvim') ? nvim_create_namespace('vice_metrics') : 0
let s:nvim_reg_ns = has('nvim') ? nvim_create_namespace('vice_reg_hl') : 0
let s:nvim_diag_ns = has('nvim') ? nvim_create_namespace('vice_diagnostics') : 0
let s:nvim_jumps_ns = has('nvim') ? nvim_create_namespace('vice_jumps') : 0
let s:nvim_heatmap_ns = has('nvim') ? nvim_create_namespace('vice_heatmap') : 0
let s:nvim_inlined_ns = has('nvim') ? nvim_create_namespace('vice_inlined') : 0
let s:nvim_remarks_ns = has('nvim') ? nvim_create_namespace('vice_remarks') : 0
let s:nvim_source_heat_ns = has('nvim') ? nvim_create_namespace('vice_source_heat') : 0
let s:nvim_debug_pc_ns = has('nvim') ? nvim_create_namespace('vice_debug_pc') : 0
let s:vim_reg_matches = {}
let s:signs_defined = 0
let s:metric_prop_defined = 0
let s:jump_prop_defined = 0
let s:heat_prop_defined = 0
let s:inlined_prop_defined = 0
let s:remark_props_defined = 0
let s:source_heat_prop_defined = 0
let s:remark_hl = {'missed': 'ViceRemarkMissed', 'passed': 'ViceRemarkPassed', 'analysis': 'ViceRemarkAnalysis'}
let s:remark_sign_text = {'missed': 'R!', 'passed': 'R+', 'analysis': 'R?'}

let s:applied_hl_defs = {}

function! vice#compat#hl_count() abort
  return s:hl_count
endfunction

" Inline jump props need Vim 9.0.0185+; after-line badges (e.g. profile.vim) use patch-9.0.0121.
function! vice#compat#has_virtual_text() abort
  return has('nvim') || (has('patch-9.0.0185') && has('textprop') && exists('*prop_add') && exists('*prop_type_add'))
endfunction

function! vice#compat#split_lines(items) abort
  let l:out = []
  for l:item in a:items
    let l:text = type(l:item) == v:t_string ? l:item : string(l:item)
    call extend(l:out, split(substitute(l:text, "\r\n\\|\r", "\n", 'g'), "\n", 1))
  endfor
  return empty(l:out) ? [''] : l:out
endfunction

function! vice#compat#show_text_pane(name, lines) abort
  let l:buf = bufnr('^' . escape(a:name, '\.^$*~[]') . '$')
  if l:buf != -1 && bufexists(l:buf)
    let l:win = bufwinid(l:buf)
    if l:win != -1
      call win_gotoid(l:win)
    else
      execute 'botright 12split | buffer ' . l:buf
    endif
  else
    botright 12new
    let l:buf = bufnr('%')
    silent! execute 'file ' . fnameescape(a:name)
    setlocal buftype=nofile bufhidden=wipe noswapfile nobuflisted nowrap nomodeline
    nnoremap <buffer> <silent> q :<C-u>bwipeout!<CR>
  endif
  setlocal modifiable
  silent! %delete _
  call setline(1, vice#compat#split_lines(a:lines))
  setlocal nomodifiable nomodified
  return l:buf
endfunction

function! s:hl_sig(group) abort
  try
    let l:raw = execute('silent highlight ' . a:group)
  catch
    return ''
  endtry
  return trim(substitute(l:raw, '\_s\+', ' ', 'g'))
endfunction

function! s:hl_is_empty(sig) abort
  return empty(a:sig) || a:sig =~# '\<cleared\>$'
endfunction

function! s:apply_hl(force, group, attrs) abort
  let l:before = s:hl_sig(a:group)
  let l:owned = has_key(s:applied_hl_defs, a:group) && l:before ==# s:applied_hl_defs[a:group]
  if a:force
    if l:owned || s:hl_is_empty(l:before)
      execute 'highlight ' . a:group . ' ' . a:attrs
      let s:applied_hl_defs[a:group] = s:hl_sig(a:group)
    endif
  else
    execute 'highlight default ' . a:group . ' ' . a:attrs
    if l:owned || s:hl_is_empty(l:before)
      let s:applied_hl_defs[a:group] = s:hl_sig(a:group)
    endif
  endif
endfunction

function! s:apply_hl_link(force, group, target) abort
  let l:before = s:hl_sig(a:group)
  let l:owned = has_key(s:applied_hl_defs, a:group) && l:before ==# s:applied_hl_defs[a:group]
  if a:force
    if l:owned || s:hl_is_empty(l:before)
      execute 'highlight! link ' . a:group . ' ' . a:target
      let s:applied_hl_defs[a:group] = s:hl_sig(a:group)
    endif
  else
    execute 'highlight default link ' . a:group . ' ' . a:target
    if l:owned || s:hl_is_empty(l:before)
      let s:applied_hl_defs[a:group] = s:hl_sig(a:group)
    endif
  endif
endfunction

function! vice#compat#ensure_signs_defined() abort
  if has('nvim') || s:signs_defined
    return
  endif
  let l:idx = 1
  while l:idx <= s:hl_count
    call sign_define('ViceLineSign' . l:idx, {'linehl': 'ViceLine' . l:idx})
    let l:idx += 1
  endwhile
  call sign_define('ViceStaleSign', {'linehl': 'ViceStale'})
  call sign_define('ViceDiffAddSign', {'text': '+', 'texthl': 'ViceDiffAdd'})
  call sign_define('ViceDiffDeleteSign', {'text': '-', 'texthl': 'ViceDiffDelete'})
  call sign_define('ViceDiffChangeSign', {'text': '~', 'texthl': 'ViceDiffChange'})
  call sign_define('ViceMatrixBestSign', {'text': '*', 'texthl': 'ViceDiffAdd', 'linehl': 'ViceDiffAdd'})
  call sign_define('ViceMatrixWorstSign', {'text': '!', 'texthl': 'ViceDiffDelete', 'linehl': 'ViceDiffDelete'})
  call sign_define('ViceHeatCoolSign', {'linehl': 'ViceHeatCool'})
  call sign_define('ViceHeatWarmSign', {'linehl': 'ViceHeatWarm'})
  call sign_define('ViceHeatHotSign', {'linehl': 'ViceHeatHot'})
  call sign_define('ViceDebugPCSign', {'text': '=>', 'texthl': 'ViceDebugPC', 'linehl': 'ViceDebugPC'})
  for [l:kind, l:hl] in items(s:remark_hl)
    call sign_define(l:hl . 'Sign', {'text': s:remark_sign_text[l:kind], 'texthl': l:hl})
  endfor
  let s:signs_defined = 1
endfunction

function! vice#compat#define_default_highlights(...) abort
  let l:force = a:0 > 0 && a:1 ? 1 : 0
  if &background ==# 'light'
    let l:defs = [
          \ ['ViceLine1',  'ctermbg=195 guibg=#e6f2ff'],
          \ ['ViceLine2',  'ctermbg=194 guibg=#e6f7e6'],
          \ ['ViceLine3',  'ctermbg=225 guibg=#f5e6ff'],
          \ ['ViceLine4',  'ctermbg=230 guibg=#fff8e1'],
          \ ['ViceLine5',  'ctermbg=224 guibg=#ffe8ec'],
          \ ['ViceLine6',  'ctermbg=195 guibg=#e0f7fa'],
          \ ['ViceLine7',  'ctermbg=229 guibg=#f9fbe7'],
          \ ['ViceLine8',  'ctermbg=225 guibg=#fce4ec'],
          \ ['ViceLine9',  'ctermbg=194 guibg=#e8f5e9'],
          \ ['ViceLine10', 'ctermbg=189 guibg=#ede7f6'],
          \ ['ViceLine11', 'ctermbg=223 guibg=#fff3e0'],
          \ ['ViceLine12', 'ctermbg=195 guibg=#e1f5fe'],
          \ ['ViceLine13', 'ctermbg=254 guibg=#eeeeee'],
          \ ['ViceLine14', 'ctermbg=224 guibg=#fbe9e7'],
          \ ['ViceLine15', 'ctermbg=194 guibg=#e0f2f1'],
          \ ['ViceLine16', 'ctermbg=225 guibg=#f3e5f5'],
          \ ['ViceStale',  'ctermfg=244 guifg=#8a8a8a'],
          \ ['ViceRegHighlight', 'ctermbg=229 guibg=#fff3b0 cterm=underline gui=underline'],
          \ ['ViceHeatCool', 'ctermbg=194 guibg=#e8f5e9'],
          \ ['ViceHeatWarm', 'ctermbg=230 guibg=#fff3cd'],
          \ ['ViceHeatHot',  'ctermbg=224 guibg=#fde2e2'],
          \ ['ViceDebugPC',  'ctermbg=153 guibg=#d0e8ff cterm=bold gui=bold'],
          \ ['ViceRemarkMissed',   'ctermfg=166 guifg=#b35900 cterm=italic gui=italic'],
          \ ['ViceRemarkPassed',   'ctermfg=28  guifg=#2e7d32 cterm=italic gui=italic'],
          \ ['ViceRemarkAnalysis', 'ctermfg=244 guifg=#7a7a7a cterm=italic gui=italic'],
          \ ]
  else
    let l:defs = [
          \ ['ViceLine1',  'ctermbg=17  guibg=#1a2639'],
          \ ['ViceLine2',  'ctermbg=22  guibg=#1a2e22'],
          \ ['ViceLine3',  'ctermbg=53  guibg=#2c1d38'],
          \ ['ViceLine4',  'ctermbg=58  guibg=#332b18'],
          \ ['ViceLine5',  'ctermbg=52  guibg=#381d22'],
          \ ['ViceLine6',  'ctermbg=23  guibg=#173036'],
          \ ['ViceLine7',  'ctermbg=58  guibg=#292e1a'],
          \ ['ViceLine8',  'ctermbg=53  guibg=#361c2e'],
          \ ['ViceLine9',  'ctermbg=22  guibg=#1b3326'],
          \ ['ViceLine10', 'ctermbg=17  guibg=#211f3b'],
          \ ['ViceLine11', 'ctermbg=94  guibg=#382616'],
          \ ['ViceLine12', 'ctermbg=23  guibg=#182b3a'],
          \ ['ViceLine13', 'ctermbg=236 guibg=#2a2a2e'],
          \ ['ViceLine14', 'ctermbg=52  guibg=#36201c'],
          \ ['ViceLine15', 'ctermbg=23  guibg=#17332f'],
          \ ['ViceLine16', 'ctermbg=53  guibg=#2e1e36'],
          \ ['ViceStale',  'ctermfg=242 guifg=#6e7681'],
          \ ['ViceRegHighlight', 'ctermbg=60 guibg=#3a3f58 cterm=underline gui=underline'],
          \ ['ViceHeatCool', 'ctermbg=22  guibg=#172b1f'],
          \ ['ViceHeatWarm', 'ctermbg=58  guibg=#362c14'],
          \ ['ViceHeatHot',  'ctermbg=52  guibg=#3d1a1f'],
          \ ['ViceDebugPC',  'ctermbg=24  guibg=#1f3a52 cterm=bold gui=bold'],
          \ ['ViceRemarkMissed',   'ctermfg=215 guifg=#e5a050 cterm=italic gui=italic'],
          \ ['ViceRemarkPassed',   'ctermfg=114 guifg=#8fbf7f cterm=italic gui=italic'],
          \ ['ViceRemarkAnalysis', 'ctermfg=245 guifg=#8b949e cterm=italic gui=italic'],
          \ ]
  endif
  for [l:grp, l:attrs] in l:defs
    call s:apply_hl(l:force, l:grp, l:attrs)
  endfor
  for [l:grp, l:target] in [
        \ ['ViceDiffAdd', 'DiffAdd'],
        \ ['ViceDiffDelete', 'DiffDelete'],
        \ ['ViceDiffChange', 'DiffChange'],
        \ ['ViceMetric', 'Comment'],
        \ ['ViceJumpArrow', 'Special'],
        \ ['ViceInlined', 'Comment'],
        \ ]
    call s:apply_hl_link(l:force, l:grp, l:target)
  endfor
  call vice#compat#ensure_signs_defined()
endfunction

function! vice#compat#clear_highlights(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_hl_ns, 0, -1)
  else
    call sign_unplace('vice_hl', {'buffer': a:bufnr})
  endif
endfunction

function! vice#compat#highlight_lines(bufnr, items) abort
  if !bufexists(a:bufnr) || empty(a:items)
    return
  endif
  if has('nvim')
    let l:line_count = nvim_buf_line_count(a:bufnr)
    for l:item in a:items
      let l:lnum = l:item[0]
      if l:lnum < 1 || l:lnum > l:line_count
        continue
      endif
      let l:idx = ((l:item[1] - 1) % s:hl_count) + 1
      call nvim_buf_set_extmark(a:bufnr, s:nvim_hl_ns, l:lnum - 1, 0, {
            \ 'line_hl_group': 'ViceLine' . l:idx,
            \ 'priority': 10,
            \ })
    endfor
  else
    call vice#compat#ensure_signs_defined()
    let l:signs = []
    for l:item in a:items
      let l:lnum = l:item[0]
      if l:lnum < 1
        continue
      endif
      let l:idx = ((l:item[1] - 1) % s:hl_count) + 1
      call add(l:signs, {
            \ 'id': 0,
            \ 'group': 'vice_hl',
            \ 'name': 'ViceLineSign' . l:idx,
            \ 'buffer': a:bufnr,
            \ 'lnum': l:lnum,
            \ 'priority': 10,
            \ })
    endfor
    if !empty(l:signs)
      call sign_placelist(l:signs)
    endif
  endif
endfunction

function! vice#compat#highlight_line(bufnr, lnum, color_index) abort
  call vice#compat#highlight_lines(a:bufnr, [[a:lnum, a:color_index]])
endfunction

function! vice#compat#set_stale_dim(bufnr, enabled) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_stale_ns, 0, -1)
    if a:enabled
      let l:count = nvim_buf_line_count(a:bufnr)
      if l:count > 0
        call nvim_buf_set_extmark(a:bufnr, s:nvim_stale_ns, 0, 0, {
              \ 'end_row': l:count,
              \ 'hl_group': 'ViceStale',
              \ 'hl_eol': v:true,
              \ 'priority': 25,
              \ })
      endif
    endif
  else
    call sign_unplace('vice_stale', {'buffer': a:bufnr})
    if a:enabled
      call vice#compat#ensure_signs_defined()
      let l:count = len(getbufline(a:bufnr, 1, '$'))
      let l:signs = []
      let l:lnum = 1
      while l:lnum <= l:count
        call add(l:signs, {
              \ 'id': 0,
              \ 'group': 'vice_stale',
              \ 'name': 'ViceStaleSign',
              \ 'buffer': a:bufnr,
              \ 'lnum': l:lnum,
              \ 'priority': 25,
              \ })
        let l:lnum += 1
      endwhile
      if !empty(l:signs)
        call sign_placelist(l:signs)
      endif
    endif
  endif
endfunction

function! vice#compat#clear_diagnostics(src_bufnr) abort
  if !bufexists(a:src_bufnr)
    return
  endif
  if has('nvim')
    call v:lua.vim.diagnostic.reset(s:nvim_diag_ns, a:src_bufnr)
  else
    if !get(g:, 'vice_diagnostics_loclist', 1)
      return
    endif
    let l:winid = bufwinid(a:src_bufnr)
    if l:winid != -1
      let l:info = getloclist(l:winid, {'title': 1})
      if get(l:info, 'title', '') ==# 'vice diagnostics'
        call setloclist(l:winid, [], 'r', {'title': 'vice diagnostics'})
      endif
    endif
  endif
endfunction

function! vice#compat#set_diagnostics(src_bufnr, diagnostics) abort
  if !bufexists(a:src_bufnr)
    return
  endif
  if empty(a:diagnostics)
    call vice#compat#clear_diagnostics(a:src_bufnr)
    return
  endif

  if has('nvim')
    let l:items = []
    for l:d in a:diagnostics
      let l:lnum = get(l:d, 'line', v:null)
      let l:col = get(l:d, 'col', v:null)
      let l:sev_str = get(l:d, 'severity', 'error')
      let l:sev = l:sev_str ==# 'error' ? 1 : (l:sev_str ==# 'warning' ? 2 : 3)
      call add(l:items, {
            \ 'lnum': (type(l:lnum) == v:t_number && l:lnum >= 1) ? (l:lnum - 1) : 0,
            \ 'col': (type(l:col) == v:t_number && l:col >= 1) ? (l:col - 1) : 0,
            \ 'severity': l:sev,
            \ 'source': 'vice',
            \ 'message': get(l:d, 'message', ''),
            \ })
    endfor
    call v:lua.vim.diagnostic.set(s:nvim_diag_ns, a:src_bufnr, l:items, {})
  else
    if !get(g:, 'vice_diagnostics_loclist', 1)
      return
    endif
    let l:winid = bufwinid(a:src_bufnr)
    let l:qf_items = []
    for l:d in a:diagnostics
      let l:lnum = get(l:d, 'line', v:null)
      let l:col = get(l:d, 'col', v:null)
      let l:sev_str = get(l:d, 'severity', 'error')
      let l:type = l:sev_str ==# 'error' ? 'E' : (l:sev_str ==# 'warning' ? 'W' : 'I')
      call add(l:qf_items, {
            \ 'bufnr': a:src_bufnr,
            \ 'lnum': (type(l:lnum) == v:t_number && l:lnum >= 1) ? l:lnum : 1,
            \ 'col': (type(l:col) == v:t_number && l:col >= 1) ? l:col : 1,
            \ 'type': l:type,
            \ 'text': get(l:d, 'message', ''),
            \ })
    endfor
    if l:winid != -1
      call setloclist(l:winid, [], 'r', {'title': 'vice diagnostics', 'items': l:qf_items})
    endif
  endif
endfunction

function! vice#compat#notify(msg, level) abort
  if has('nvim')
    let l:lv = a:level ==# 'error' ? 4 : (a:level ==# 'warn' ? 3 : 2)
    call v:lua.vim.notify('[vice] ' . a:msg, l:lv)
  else
    if a:level ==# 'error'
      echohl ErrorMsg
    elseif a:level ==# 'warn'
      echohl WarningMsg
    else
      echohl MoreMsg
    endif
    echom '[vice] ' . a:msg
    echohl None
  endif
endfunction

function! vice#compat#clear_diff_cues(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_diff_ns, 0, -1)
  else
    call sign_unplace('vice_diff', {'buffer': a:bufnr})
  endif
endfunction

function! vice#compat#apply_diff_cues(bufnr, cues) abort
  if !bufexists(a:bufnr)
    return
  endif
  call vice#compat#clear_diff_cues(a:bufnr)
  if empty(a:cues)
    return
  endif

  call vice#compat#apply_diff_cues_inner(a:bufnr, a:cues)
endfunction

function! vice#compat#apply_diff_cues_inner(bufnr, cues) abort
  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for [l:ln_str, l:tag] in items(a:cues)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      let l:sign_txt = l:tag ==# 'added' ? '+' : (l:tag ==# 'removed' ? '-' : '~')
      let l:hl = l:tag ==# 'added' ? 'ViceDiffAdd' : (l:tag ==# 'removed' ? 'ViceDiffDelete' : 'ViceDiffChange')
      call nvim_buf_set_extmark(a:bufnr, s:nvim_diff_ns, l:ln - 1, 0, {
            \ 'sign_text': l:sign_txt,
            \ 'sign_hl_group': l:hl,
            \ 'priority': 15,
            \ })
    endfor
  else
    call vice#compat#ensure_signs_defined()
    for [l:ln_str, l:tag] in items(a:cues)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1
        continue
      endif
      let l:sname = l:tag ==# 'added' ? 'ViceDiffAddSign' : (l:tag ==# 'removed' ? 'ViceDiffDeleteSign' : 'ViceDiffChangeSign')
      call sign_place(0, 'vice_diff', l:sname, a:bufnr, {'lnum': l:ln, 'priority': 15})
    endfor
  endif
endfunction

let s:hover_winid = -1

function! vice#compat#close_hover() abort
  if s:hover_winid != -1
    if has('nvim')
      if nvim_win_is_valid(s:hover_winid)
        silent! call nvim_win_close(s:hover_winid, v:true)
      endif
    elseif exists('*popup_close')
      silent! call popup_close(s:hover_winid)
    endif
    let s:hover_winid = -1
  endif
endfunction

function! vice#compat#show_hover(lines) abort
  let g:vice_last_hover_lines = copy(a:lines)
  if empty(a:lines)
    return
  endif
  call vice#compat#close_hover()

  if has('nvim') && exists('*nvim_open_win') && !empty(nvim_list_uis())
    let l:buf = nvim_create_buf(v:false, v:true)
    call nvim_buf_set_lines(l:buf, 0, -1, v:false, a:lines)
    call setbufvar(l:buf, '&modifiable', 0)
    call setbufvar(l:buf, '&bufhidden', 'wipe')
    let l:width = 20
    for l:ln in a:lines
      if strdisplaywidth(l:ln) > l:width
        let l:width = strdisplaywidth(l:ln)
      endif
    endfor
    let l:max_w = max([20, &columns - 6])
    let l:width = min([l:width + 2, l:max_w])
    let l:wrapped_h = 0
    for l:ln in a:lines
      let l:dw = max([1, strdisplaywidth(l:ln)])
      let l:wrapped_h += (l:dw + l:width - 1) / l:width
    endfor
    let l:height = min([max([len(a:lines), l:wrapped_h]), max([1, &lines - 6])])
    let s:hover_winid = nvim_open_win(l:buf, v:false, {
          \ 'relative': 'cursor',
          \ 'row': 1,
          \ 'col': 0,
          \ 'width': l:width,
          \ 'height': l:height,
          \ 'style': 'minimal',
          \ 'border': 'rounded',
          \ 'focusable': v:false,
          \ })
    augroup ViceHoverClose
      autocmd!
      autocmd CursorMoved,CursorMovedI,InsertEnter,BufLeave * ++once call vice#compat#close_hover()
    augroup END
    return
  endif

  if !has('nvim') && exists('*popup_atcursor') && has('popupwin')
    try
      let s:hover_winid = popup_atcursor(a:lines, {
            \ 'border': [1, 1, 1, 1],
            \ 'padding': [0, 1, 0, 1],
            \ 'moved': 'any',
            \ })
      return
    catch
      " Fallback to echom in headless / --not-a-term sessions
    endtry
  endif

  echohl Title
  echom a:lines[0]
  echohl None
  for l:extra in a:lines[1:]
    echom '  ' . l:extra
  endfor
endfunction

function! vice#compat#clear_metrics(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_metrics_ns, 0, -1)
  elseif has('textprop') && exists('*prop_remove') && s:metric_prop_defined
    silent! call prop_remove({'type': 'ViceMetricProp', 'bufnr': a:bufnr, 'all': 1})
  endif
endfunction

function! vice#compat#clear_reg_highlights(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_reg_ns, 0, -1)
    return
  endif
  for l:wkey in keys(s:vim_reg_matches)
    if win_id2tabwin(str2nr(l:wkey)) == [0, 0]
      call remove(s:vim_reg_matches, l:wkey)
    endif
  endfor
  for l:winid in win_findbuf(a:bufnr)
    let l:wkey = string(l:winid)
    for l:mid in get(s:vim_reg_matches, l:wkey, [])
      silent! call matchdelete(l:mid, l:winid)
    endfor
    if has_key(s:vim_reg_matches, l:wkey)
      call remove(s:vim_reg_matches, l:wkey)
    endif
  endfor
endfunction

function! vice#compat#set_reg_highlights(bufnr, spans) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  call vice#compat#clear_reg_highlights(a:bufnr)
  if empty(a:spans)
    return 0
  endif

  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    let l:applied = 0
    for l:sp in a:spans
      let l:ln = l:sp[0]
      let l:col0 = l:sp[1] - 1
      let l:len = l:sp[2]
      if l:ln < 1 || l:ln > l:max_ln || l:col0 < 0 || l:len < 1
        continue
      endif
      call nvim_buf_set_extmark(a:bufnr, s:nvim_reg_ns, l:ln - 1, l:col0, {
            \ 'end_row': l:ln - 1,
            \ 'end_col': l:col0 + l:len,
            \ 'hl_group': 'ViceRegHighlight',
            \ 'priority': 30,
            \ })
      let l:applied += 1
    endfor
    return l:applied
  endif

  let l:wins = win_findbuf(a:bufnr)
  if empty(l:wins)
    return 0
  endif
  let l:applied = 0
  for l:winid in l:wins
    let l:wkey = string(l:winid)
    let l:ids = []
    let l:i = 0
    while l:i < len(a:spans)
      let l:chunk = a:spans[l:i : l:i + 7]
      let l:mid = matchaddpos('ViceRegHighlight', l:chunk, 30, -1, {'window': l:winid})
      if l:mid > 0
        call add(l:ids, l:mid)
        if l:winid == l:wins[0]
          let l:applied += len(l:chunk)
        endif
      endif
      let l:i += 8
    endwhile
    if !empty(l:ids)
      let s:vim_reg_matches[l:wkey] = l:ids
    endif
  endfor
  return l:applied
endfunction

function! vice#compat#set_metrics(bufnr, counts) abort
  if !bufexists(a:bufnr)
    return
  endif
  call vice#compat#clear_metrics(a:bufnr)
  if empty(a:counts)
    return
  endif

  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for [l:ln_str, l:cnt] in items(a:counts)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || l:cnt < 1
        continue
      endif
      let l:label = '  [' . l:cnt . (l:cnt == 1 ? ' insn]' : ' insns]')
      call nvim_buf_set_extmark(a:bufnr, s:nvim_metrics_ns, l:ln - 1, 0, {
            \ 'virt_text': [[l:label, 'ViceMetric']],
            \ 'virt_text_pos': 'eol',
            \ 'priority': 20,
            \ })
    endfor
  elseif has('textprop') && exists('*prop_add') && exists('*prop_type_add')
    if !s:metric_prop_defined
      if empty(prop_type_get('ViceMetricProp'))
        silent! call prop_type_add('ViceMetricProp', {'highlight': 'ViceMetric'})
      endif
      let s:metric_prop_defined = 1
    endif
    let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
    for [l:ln_str, l:cnt] in items(a:counts)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || l:cnt < 1
        continue
      endif
      let l:label = '  [' . l:cnt . (l:cnt == 1 ? ' insn]' : ' insns]')
      try
        call prop_add(l:ln, 0, {
              \ 'bufnr': a:bufnr,
              \ 'type': 'ViceMetricProp',
              \ 'text': l:label,
              \ 'text_align': 'after',
              \ })
      catch
        " Older Vim 8.2 without virtual text props: skip silently
        break
      endtry
    endfor
  endif
endfunction

function! vice#compat#clear_jumps(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_jumps_ns, 0, -1)
  elseif has('textprop') && exists('*prop_remove') && s:jump_prop_defined
    silent! call prop_remove({'type': 'ViceJumpProp', 'bufnr': a:bufnr, 'all': 1})
  endif
endfunction

function! vice#compat#set_jumps(bufnr, gutter_map) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  call vice#compat#clear_jumps(a:bufnr)
  if empty(a:gutter_map)
    return 0
  endif

  let l:applied = 0
  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for [l:ln_str, l:text] in items(a:gutter_map)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || empty(l:text)
        continue
      endif
      call nvim_buf_set_extmark(a:bufnr, s:nvim_jumps_ns, l:ln - 1, 0, {
            \ 'virt_text': [[l:text, 'ViceJumpArrow']],
            \ 'virt_text_pos': 'inline',
            \ 'priority': 18,
            \ })
      let l:applied += 1
    endfor
  elseif has('textprop') && exists('*prop_add') && exists('*prop_type_add')
    if !s:jump_prop_defined
      if empty(prop_type_get('ViceJumpProp'))
        silent! call prop_type_add('ViceJumpProp', {'highlight': 'ViceJumpArrow'})
      endif
      let s:jump_prop_defined = 1
    endif
    let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
    for [l:ln_str, l:text] in items(a:gutter_map)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || empty(l:text)
        continue
      endif
      try
        call prop_add(l:ln, 1, {
              \ 'bufnr': a:bufnr,
              \ 'type': 'ViceJumpProp',
              \ 'text': l:text,
              \ })
        let l:applied += 1
      catch
        break
      endtry
    endfor
  endif
  return l:applied
endfunction

function! vice#compat#clear_heatmap(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_heatmap_ns, 0, -1)
  else
    call sign_unplace('vice_heatmap', {'buffer': a:bufnr})
    if has('textprop') && exists('*prop_remove') && s:heat_prop_defined
      silent! call prop_remove({'type': 'ViceHeatProp', 'bufnr': a:bufnr, 'all': 1})
    endif
  endif
endfunction

function! vice#compat#set_heatmap(bufnr, metrics) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  call vice#compat#clear_heatmap(a:bufnr)
  if empty(a:metrics)
    return 0
  endif

  let l:applied = 0
  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for l:m in a:metrics
      let l:ln = get(l:m, 'asm_line', 0)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      let l:heat = get(l:m, 'heat', 'cool')
      let l:hl = l:heat ==# 'hot' ? 'ViceHeatHot' : (l:heat ==# 'warm' ? 'ViceHeatWarm' : 'ViceHeatCool')
      let l:badge = '  ' . get(l:m, 'badge', '')
      call nvim_buf_set_extmark(a:bufnr, s:nvim_heatmap_ns, l:ln - 1, 0, {
            \ 'line_hl_group': l:hl,
            \ 'virt_text': [[l:badge, 'ViceMetric']],
            \ 'virt_text_pos': 'eol',
            \ 'priority': 22,
            \ })
      let l:applied += 1
    endfor
  else
    call vice#compat#ensure_signs_defined()
    let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
    let l:signs = []
    if has('textprop') && exists('*prop_add') && exists('*prop_type_add') && !s:heat_prop_defined
      if empty(prop_type_get('ViceHeatProp'))
        silent! call prop_type_add('ViceHeatProp', {'highlight': 'ViceMetric'})
      endif
      let s:heat_prop_defined = 1
    endif
    let l:props_ok = s:heat_prop_defined
    for l:m in a:metrics
      let l:ln = get(l:m, 'asm_line', 0)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      let l:heat = get(l:m, 'heat', 'cool')
      let l:sname = l:heat ==# 'hot' ? 'ViceHeatHotSign' : (l:heat ==# 'warm' ? 'ViceHeatWarmSign' : 'ViceHeatCoolSign')
      call add(l:signs, {
            \ 'id': 0,
            \ 'group': 'vice_heatmap',
            \ 'name': l:sname,
            \ 'buffer': a:bufnr,
            \ 'lnum': l:ln,
            \ 'priority': 22,
            \ })
      if l:props_ok
        try
          call prop_add(l:ln, 0, {
                \ 'bufnr': a:bufnr,
                \ 'type': 'ViceHeatProp',
                \ 'text': '  ' . get(l:m, 'badge', ''),
                \ 'text_align': 'after',
                \ })
        catch
          let l:props_ok = 0
        endtry
      endif
      let l:applied += 1
    endfor
    if !empty(l:signs)
      call sign_placelist(l:signs)
    endif
  endif
  return l:applied
endfunction

function! vice#compat#clear_source_heat(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_source_heat_ns, 0, -1)
  else
    call sign_unplace('vice_source_heat', {'buffer': a:bufnr})
    if has('textprop') && exists('*prop_remove') && s:source_heat_prop_defined
      silent! call prop_remove({'type': 'ViceSourceHeatProp', 'bufnr': a:bufnr, 'all': 1})
    endif
  endif
endfunction

" items: list of source_cost line dicts ({'line', 'heat', 'badge', ...}).
" Returns 'virtual', 'signs', or 'none'.
function! vice#compat#set_source_heat(bufnr, items) abort
  if !bufexists(a:bufnr)
    return 'none'
  endif
  call vice#compat#clear_source_heat(a:bufnr)
  if empty(a:items)
    return 'none'
  endif

  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for l:item in a:items
      let l:ln = get(l:item, 'line', 0)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      let l:heat = get(l:item, 'heat', 'cool')
      let l:hl = l:heat ==# 'hot' ? 'ViceHeatHot' : (l:heat ==# 'warm' ? 'ViceHeatWarm' : 'ViceHeatCool')
      let l:badge = '  ' . get(l:item, 'badge', '')
      call nvim_buf_set_extmark(a:bufnr, s:nvim_source_heat_ns, l:ln - 1, 0, {
            \ 'line_hl_group': l:hl,
            \ 'virt_text': [[l:badge, 'ViceMetric']],
            \ 'virt_text_pos': 'eol',
            \ 'priority': 18,
            \ })
    endfor
    return 'virtual'
  endif

  call vice#compat#ensure_signs_defined()
  let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
  let l:signs = []
  let l:has_virt = has('patch-9.0.0121') && has('textprop') && exists('*prop_add') && exists('*prop_type_add')
  if l:has_virt && !s:source_heat_prop_defined
    if empty(prop_type_get('ViceSourceHeatProp'))
      silent! call prop_type_add('ViceSourceHeatProp', {'highlight': 'ViceMetric'})
    endif
    let s:source_heat_prop_defined = 1
  endif
  for l:item in a:items
    let l:ln = get(l:item, 'line', 0)
    if l:ln < 1 || l:ln > l:max_ln
      continue
    endif
    let l:heat = get(l:item, 'heat', 'cool')
    let l:sname = l:heat ==# 'hot' ? 'ViceHeatHotSign' : (l:heat ==# 'warm' ? 'ViceHeatWarmSign' : 'ViceHeatCoolSign')
    call add(l:signs, {
          \ 'id': 0,
          \ 'group': 'vice_source_heat',
          \ 'name': l:sname,
          \ 'buffer': a:bufnr,
          \ 'lnum': l:ln,
          \ 'priority': 18,
          \ })
    if l:has_virt && s:source_heat_prop_defined
      call prop_add(l:ln, 0, {
            \ 'bufnr': a:bufnr,
            \ 'type': 'ViceSourceHeatProp',
            \ 'text': '  ' . get(l:item, 'badge', ''),
            \ 'text_align': 'after',
            \ })
    endif
  endfor
  if !empty(l:signs)
    call sign_placelist(l:signs)
  endif
  return l:has_virt ? 'virtual' : 'signs'
endfunction

function! vice#compat#clear_inlined(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_inlined_ns, 0, -1)
  elseif has('textprop') && exists('*prop_remove') && s:inlined_prop_defined
    silent! call prop_remove({'type': 'ViceInlinedProp', 'bufnr': a:bufnr, 'all': 1})
  endif
endfunction

function! vice#compat#set_inlined(bufnr, notes) abort
  if !bufexists(a:bufnr)
    return 0
  endif
  call vice#compat#clear_inlined(a:bufnr)
  if empty(a:notes)
    return 0
  endif

  let l:applied = 0
  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for [l:ln_str, l:label] in items(a:notes)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || empty(l:label)
        continue
      endif
      call nvim_buf_set_extmark(a:bufnr, s:nvim_inlined_ns, l:ln - 1, 0, {
            \ 'virt_text': [[l:label, 'ViceInlined']],
            \ 'virt_text_pos': 'eol',
            \ 'priority': 19,
            \ })
      let l:applied += 1
    endfor
  elseif has('textprop') && exists('*prop_add') && exists('*prop_type_add')
    if !s:inlined_prop_defined
      if empty(prop_type_get('ViceInlinedProp'))
        silent! call prop_type_add('ViceInlinedProp', {'highlight': 'ViceInlined'})
      endif
      let s:inlined_prop_defined = 1
    endif
    let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
    for [l:ln_str, l:label] in items(a:notes)
      let l:ln = str2nr(l:ln_str)
      if l:ln < 1 || l:ln > l:max_ln || empty(l:label)
        continue
      endif
      try
        call prop_add(l:ln, 0, {
              \ 'bufnr': a:bufnr,
              \ 'type': 'ViceInlinedProp',
              \ 'text': l:label,
              \ 'text_align': 'after',
              \ })
        let l:applied += 1
      catch
        break
      endtry
    endfor
  endif
  return l:applied
endfunction

" ---------------------------------------------------------------------------
" Optimization remarks: Neovim extmark virtual text, Vim 9 virtual-text props,
" Vim 8.2 (or g:vice_remarks_virtual_text = 0) fallback to bufnr-keyed signs.
" ---------------------------------------------------------------------------

function! vice#compat#remark_highlight(kind) abort
  return get(s:remark_hl, a:kind, 'ViceRemarkAnalysis')
endfunction

function! vice#compat#clear_remarks(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_remarks_ns, 0, -1)
    return
  endif
  call sign_unplace('vice_remarks', {'buffer': a:bufnr})
  if has('textprop') && exists('*prop_remove') && s:remark_props_defined
    for l:hl in values(s:remark_hl)
      silent! call prop_remove({'type': l:hl . 'Prop', 'bufnr': a:bufnr, 'all': 1})
    endfor
  endif
endfunction

function! s:ensure_remark_props() abort
  if s:remark_props_defined
    return 1
  endif
  if !has('textprop') || !exists('*prop_add') || !exists('*prop_type_add')
    return 0
  endif
  for l:hl in values(s:remark_hl)
    if empty(prop_type_get(l:hl . 'Prop'))
      silent! call prop_type_add(l:hl . 'Prop', {'highlight': l:hl})
    endif
  endfor
  let s:remark_props_defined = 1
  return 1
endfunction

" by_line: {'<lnum>': {'line', 'kind', 'label', ...}} (see vice#view#group_remarks_by_line).
" Returns the display backend used: 'virtual', 'signs' or 'none'.
function! vice#compat#set_remarks(bufnr, by_line) abort
  if !bufexists(a:bufnr)
    return 'none'
  endif
  call vice#compat#clear_remarks(a:bufnr)
  if empty(a:by_line)
    return 'none'
  endif
  let l:virtual = get(g:, 'vice_remarks_virtual_text', 1)

  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for l:g in values(a:by_line)
      let l:ln = get(l:g, 'line', 0)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      let l:hl = vice#compat#remark_highlight(l:g.kind)
      let l:opts = {'priority': 16}
      if l:virtual
        let l:opts.virt_text = [['  ' . l:g.label, l:hl]]
        let l:opts.virt_text_pos = 'eol'
      else
        let l:opts.sign_text = get(s:remark_sign_text, l:g.kind, 'R?')
        let l:opts.sign_hl_group = l:hl
      endif
      call nvim_buf_set_extmark(a:bufnr, s:nvim_remarks_ns, l:ln - 1, 0, l:opts)
    endfor
    return l:virtual ? 'virtual' : 'signs'
  endif

  let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
  if l:virtual && has('patch-9.0.0121') && s:ensure_remark_props()
    for l:g in values(a:by_line)
      let l:ln = get(l:g, 'line', 0)
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      call prop_add(l:ln, 0, {
            \ 'bufnr': a:bufnr,
            \ 'type': vice#compat#remark_highlight(l:g.kind) . 'Prop',
            \ 'text': '  ' . l:g.label,
            \ 'text_align': 'after',
            \ })
    endfor
    return 'virtual'
  endif

  call vice#compat#ensure_signs_defined()
  let l:signs = []
  for l:g in values(a:by_line)
    let l:ln = get(l:g, 'line', 0)
    if l:ln < 1 || l:ln > l:max_ln
      continue
    endif
    call add(l:signs, {
          \ 'id': 0,
          \ 'group': 'vice_remarks',
          \ 'name': vice#compat#remark_highlight(l:g.kind) . 'Sign',
          \ 'buffer': a:bufnr,
          \ 'lnum': l:ln,
          \ 'priority': 15,
          \ })
  endfor
  if !empty(l:signs)
    call sign_placelist(l:signs)
  endif
  return 'signs'
endfunction

function! vice#compat#clear_debug_pc(bufnr) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_debug_pc_ns, 0, -1)
    return
  endif
  call sign_unplace('vice_debug_pc', {'buffer': a:bufnr})
endfunction

function! vice#compat#set_debug_pc(bufnr, asm_lines) abort
  if !bufexists(a:bufnr)
    return
  endif
  call vice#compat#clear_debug_pc(a:bufnr)
  if empty(a:asm_lines)
    return
  endif
  if has('nvim')
    let l:max_ln = nvim_buf_line_count(a:bufnr)
    for l:ln in a:asm_lines
      if l:ln < 1 || l:ln > l:max_ln
        continue
      endif
      call nvim_buf_set_extmark(a:bufnr, s:nvim_debug_pc_ns, l:ln - 1, 0, {
            \ 'line_hl_group': 'ViceDebugPC',
            \ 'sign_text': '=>',
            \ 'sign_hl_group': 'ViceDebugPC',
            \ 'priority': 200,
            \ })
    endfor
    return
  endif
  call vice#compat#ensure_signs_defined()
  let l:max_ln = len(getbufline(a:bufnr, 1, '$'))
  let l:signs = []
  for l:ln in a:asm_lines
    if l:ln < 1 || l:ln > l:max_ln
      continue
    endif
    call add(l:signs, {
          \ 'id': 0,
          \ 'group': 'vice_debug_pc',
          \ 'name': 'ViceDebugPCSign',
          \ 'buffer': a:bufnr,
          \ 'lnum': l:ln,
          \ 'priority': 30,
          \ })
  endfor
  if !empty(l:signs)
    call sign_placelist(l:signs)
  endif
endfunction
