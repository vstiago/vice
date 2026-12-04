" autoload/vice/compat.vim — Vim 8.2+/9+ & Neovim 0.10+ compatibility shim
" Abstracts highlights (extmarks vs bufnr-keyed signs) and diagnostics UI.

let s:hl_count = 16
let s:nvim_hl_ns = has('nvim') ? nvim_create_namespace('vice_highlights') : 0
let s:nvim_stale_ns = has('nvim') ? nvim_create_namespace('vice_stale') : 0
let s:signs_defined = 0

function! vice#compat#hl_count() abort
  return s:hl_count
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
  let s:signs_defined = 1
endfunction

function! vice#compat#define_default_highlights() abort
  if &background ==# 'light'
    highlight default ViceLine1  ctermbg=195 guibg=#e6f2ff
    highlight default ViceLine2  ctermbg=194 guibg=#e6f7e6
    highlight default ViceLine3  ctermbg=225 guibg=#f5e6ff
    highlight default ViceLine4  ctermbg=230 guibg=#fff8e1
    highlight default ViceLine5  ctermbg=224 guibg=#ffe8ec
    highlight default ViceLine6  ctermbg=195 guibg=#e0f7fa
    highlight default ViceLine7  ctermbg=229 guibg=#f9fbe7
    highlight default ViceLine8  ctermbg=225 guibg=#fce4ec
    highlight default ViceLine9  ctermbg=194 guibg=#e8f5e9
    highlight default ViceLine10 ctermbg=189 guibg=#ede7f6
    highlight default ViceLine11 ctermbg=223 guibg=#fff3e0
    highlight default ViceLine12 ctermbg=195 guibg=#e1f5fe
    highlight default ViceLine13 ctermbg=254 guibg=#eeeeee
    highlight default ViceLine14 ctermbg=224 guibg=#fbe9e7
    highlight default ViceLine15 ctermbg=194 guibg=#e0f2f1
    highlight default ViceLine16 ctermbg=225 guibg=#f3e5f5
    highlight default ViceStale  ctermfg=244 guifg=#8a8a8a
  else
    highlight default ViceLine1  ctermbg=17  guibg=#1a2639
    highlight default ViceLine2  ctermbg=22  guibg=#1a2e22
    highlight default ViceLine3  ctermbg=53  guibg=#2c1d38
    highlight default ViceLine4  ctermbg=58  guibg=#332b18
    highlight default ViceLine5  ctermbg=52  guibg=#381d22
    highlight default ViceLine6  ctermbg=23  guibg=#173036
    highlight default ViceLine7  ctermbg=58  guibg=#292e1a
    highlight default ViceLine8  ctermbg=53  guibg=#361c2e
    highlight default ViceLine9  ctermbg=22  guibg=#1b3326
    highlight default ViceLine10 ctermbg=17  guibg=#211f3b
    highlight default ViceLine11 ctermbg=94  guibg=#382616
    highlight default ViceLine12 ctermbg=23  guibg=#182b3a
    highlight default ViceLine13 ctermbg=236 guibg=#2a2a2e
    highlight default ViceLine14 ctermbg=52  guibg=#36201c
    highlight default ViceLine15 ctermbg=23  guibg=#17332f
    highlight default ViceLine16 ctermbg=53  guibg=#2e1e36
    highlight default ViceStale  ctermfg=242 guifg=#6e7681
  endif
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

function! vice#compat#highlight_line(bufnr, lnum, color_index) abort
  if !bufexists(a:bufnr) || a:lnum < 1
    return
  endif
  let l:idx = ((a:color_index - 1) % s:hl_count) + 1
  if has('nvim')
    let l:line_count = nvim_buf_line_count(a:bufnr)
    if a:lnum > l:line_count
      return
    endif
    call nvim_buf_set_extmark(a:bufnr, s:nvim_hl_ns, a:lnum - 1, 0, {
          \ 'line_hl_group': 'ViceLine' . l:idx,
          \ 'priority': 10,
          \ })
  else
    call vice#compat#ensure_signs_defined()
    call sign_place(0, 'vice_hl', 'ViceLineSign' . l:idx, a:bufnr, {
          \ 'lnum': a:lnum,
          \ 'priority': 10,
          \ })
  endif
endfunction

function! vice#compat#set_stale_dim(bufnr, enabled) abort
  if !bufexists(a:bufnr)
    return
  endif
  if has('nvim')
    call nvim_buf_clear_namespace(a:bufnr, s:nvim_stale_ns, 0, -1)
    if a:enabled
      let l:count = nvim_buf_line_count(a:bufnr)
      let l:lnum = 0
      while l:lnum < l:count
        call nvim_buf_set_extmark(a:bufnr, s:nvim_stale_ns, l:lnum, 0, {
              \ 'line_hl_group': 'ViceStale',
              \ 'priority': 25,
              \ })
        let l:lnum += 1
      endwhile
    endif
  else
    call sign_unplace('vice_stale', {'buffer': a:bufnr})
    if a:enabled
      call vice#compat#ensure_signs_defined()
      let l:lines = getbufline(a:bufnr, 1, '$')
      let l:lnum = 1
      while l:lnum <= len(l:lines)
        call sign_place(0, 'vice_stale', 'ViceStaleSign', a:bufnr, {
              \ 'lnum': l:lnum,
              \ 'priority': 25,
              \ })
        let l:lnum += 1
      endwhile
    endif
  endif
endfunction
