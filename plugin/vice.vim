" plugin/vice.vim — Entry point for vice (Vim 8.2+/9+ & Neovim 0.10+)
" Zero +python3 requirement; communicates asynchronously with vice-core over NDJSON stdio.

if exists('g:loaded_vice')
  finish
endif
let g:loaded_vice = 1

" Default configuration (override via g:vice_* in Vim or require('vice').setup() in Neovim)
let g:vice_default_compiler   = get(g:, 'vice_default_compiler', 'auto')
let g:vice_syntax             = get(g:, 'vice_syntax', 'intel')
let g:vice_demangle           = get(g:, 'vice_demangle', 1)
let g:vice_debounce_ms        = get(g:, 'vice_debounce_ms', 400)
let g:vice_timeout_ms         = get(g:, 'vice_timeout_ms', 10000)
let g:vice_highlights_enabled = get(g:, 'vice_highlights_enabled', 1)
let g:vice_diff_cues          = get(g:, 'vice_diff_cues', 1)
let g:vice_folding            = get(g:, 'vice_folding', 1)
let g:vice_show_metrics       = get(g:, 'vice_show_metrics', 0)
let g:vice_show_jumps         = get(g:, 'vice_show_jumps', 0)
let g:vice_show_heatmap       = get(g:, 'vice_show_heatmap', 0)
let g:vice_show_source_heat   = get(g:, 'vice_show_source_heat', 0)
let g:vice_show_inlined       = get(g:, 'vice_show_inlined', 0)
let g:vice_reg_highlight      = get(g:, 'vice_reg_highlight', 1)
let g:vice_sync_cursor        = get(g:, 'vice_sync_cursor', 1)
let g:vice_python_cmd         = get(g:, 'vice_python_cmd', '')
let g:vice_prefer_bundled_core = get(g:, 'vice_prefer_bundled_core', 1)
let g:vice_diagnostics_loclist = get(g:, 'vice_diagnostics_loclist', 1)
let g:vice_remarks            = get(g:, 'vice_remarks', 'off')
let g:vice_remarks_default    = get(g:, 'vice_remarks_default', 'missed')
let g:vice_remarks_virtual_text = get(g:, 'vice_remarks_virtual_text', 1)
let g:vice_remarks_list       = get(g:, 'vice_remarks_list', 'quickfix')
let g:vice_remarks_max_width  = get(g:, 'vice_remarks_max_width', 100)
let g:vice_remark_mappings    = get(g:, 'vice_remark_mappings', 1)
let g:vice_context_max_remarks = get(g:, 'vice_context_max_remarks', 10)
let g:vice_termdebug_highlight = get(g:, 'vice_termdebug_highlight', 1)

function! s:cmd_open(fargs) abort
  if empty(a:fargs)
    call vice#core#open('', [])
    return
  endif
  let l:first = a:fargs[0]
  if l:first =~# '^[-/]'
    call vice#core#open('', a:fargs)
  else
    call vice#core#open(l:first, a:fargs[1:])
  endif
endfunction

let s:comp_choices = ['auto', 'clang', 'clang++', 'gcc', 'g++', 'llvm-ir', 'ir', 'llvm-mca', 'mca', 'objdump', 'preprocess', 'pp', 'cpp-e', 'wasm', 'wat', 'python-dis', 'python', 'python-ast', 'ast', 'java', 'sqlite', 'sql', 'rustc', 'rust', 'msvc', 'cl', 'zig', 'go', 'cuda-ptx', 'cuda', 'ptx', 'cuda-sass', 'sass', 'mlir', 'node-v8', 'js', 'v8', 'ignition', 'luajit', 'lua', 'amdgpu', 'hip', 'rocm', 'amdgcn', 'hipcc', 'spirv', 'spv', 'spirv-dis', 'glslang', 'vulkan', 'glsl', 'hlsl', 'opencl', 'swift', 'swiftc', 'ocaml', 'ocamlopt', 'haskell', 'ghc', 'hs', 'haskell-core', 'ghc-core', 'haskell-simpl', 'nim', 'nimc', 'odin', 'odinc']
let s:flag_choices = ['-O0', '-O1', '-O2', '-O3', '-Os', '-std=c++20', '-std=c++23', '-Wall', '/Od', '/O2']

function! s:all_comp_choices() abort
  let l:choices = copy(s:comp_choices)
  let l:seen = {}
  for l:c in l:choices
    let l:seen[l:c] = 1
  endfor
  for l:cid in vice#core#cached_compiler_ids()
    if !has_key(l:seen, l:cid)
      call add(l:choices, l:cid)
      let l:seen[l:cid] = 1
    endif
  endfor
  return l:choices
endfunction

function! s:filter_prefix(items, arglead) abort
  let l:pat = '^' . escape(a:arglead, '\.^$*~[]')
  return filter(copy(a:items), 'v:val =~# l:pat')
endfunction

function! s:complete_open(arglead, cmdline, cursorpos) abort
  let l:parts = split(strpart(a:cmdline, 0, a:cursorpos))
  if len(l:parts) <= 1 || (len(l:parts) == 2 && !empty(a:arglead))
    return s:filter_prefix(s:all_comp_choices(), a:arglead)
  endif
  return s:filter_prefix(s:flag_choices, a:arglead)
endfunction

function! s:complete_compare(arglead, cmdline, cursorpos) abort
  let l:before = strpart(a:cmdline, 0, a:cursorpos)
  let l:parts = split(l:before)
  if len(l:parts) <= 1 || (len(l:parts) == 2 && !empty(a:arglead))
    return s:filter_prefix(s:all_comp_choices(), a:arglead)
  endif
  let l:prev = empty(a:arglead) ? l:parts[-1] : (len(l:parts) >= 2 ? l:parts[-2] : '')
  if l:prev ==? 'vs' || l:prev ==# '::'
    return s:filter_prefix(s:all_comp_choices(), a:arglead)
  endif
  return s:filter_prefix(['vs'] + s:flag_choices, a:arglead)
endfunction

function! s:complete_flags(arglead, cmdline, cursorpos) abort
  return s:filter_prefix(s:flag_choices, a:arglead)
endfunction

function! s:complete_snapshot(arglead, cmdline, cursorpos) abort
  return s:filter_prefix(['git', 'clear'], a:arglead)
endfunction

command! -nargs=* -complete=customlist,s:complete_open ViceOpen
      \ call s:cmd_open([<f-args>])
command! -nargs=* -complete=customlist,s:complete_compare ViceCompare
      \ call vice#core#compare([<f-args>])
command! -nargs=0 ViceClose
      \ call vice#core#close()
command! -nargs=* -complete=customlist,s:complete_flags ViceFlags
      \ call vice#core#set_flags([<f-args>])
command! -nargs=? -complete=customlist,vice#core#complete_remarks ViceRemarks
      \ call vice#core#remarks(<q-args>)
command! -nargs=? ViceExplain
      \ call vice#view#explain_opcode(<q-args>)
command! -bang -nargs=? -complete=customlist,s:complete_snapshot ViceSnapshot
      \ call vice#core#snapshot(<bang>0, <q-args>)
command! -bang -nargs=* VicePasses
      \ call vice#passes#open(<bang>0, [<f-args>])
command! -nargs=* VicePreprocess
      \ call vice#core#open('preprocess', [<f-args>])
command! -nargs=* -complete=customlist,s:complete_open ViceMatrix
      \ call vice#matrix#open([<f-args>])
command! -nargs=+ -complete=file ViceInspectBin
      \ call vice#core#inspect_bin([<f-args>])
command! -nargs=* -complete=file ViceProfile
      \ call vice#profile#open([<f-args>])
command! -nargs=+ -complete=file ViceSize
      \ call vice#size#open([<f-args>])
command! -nargs=0 ViceToggleHighlight
      \ call vice#view#toggle_highlights()
command! -nargs=0 ViceToggleSyntax
      \ call vice#core#toggle_syntax()
command! -nargs=0 ViceToggleDemangle
      \ call vice#core#toggle_demangle()
command! -nargs=0 ViceToggleMetrics
      \ call vice#view#toggle_metrics()
command! -nargs=0 ViceToggleJumps
      \ call vice#view#toggle_jumps()
command! -nargs=0 ViceMcaHeatmap
      \ call vice#view#toggle_heatmap()
command! -nargs=0 ViceSourceHeat
      \ call vice#view#toggle_source_heat()
command! -nargs=0 ViceShowInlined
      \ call vice#view#toggle_inlined()
command! -nargs=0 ViceToggleRegHighlight
      \ call vice#view#toggle_reg_highlight()
command! -nargs=0 ViceCompilers
      \ call vice#core#list_compilers()
command! -nargs=? -complete=file ViceTrust
      \ call vice#core#trust_file(<q-args>)
command! -nargs=0 ViceCheckHealth
      \ call vice#bootstrap#check_health()
command! -range=% -bang -nargs=? ViceContext
      \ call vice#context#export(<line1>, <line2>, <range>, <bang>0, <q-args>)

" Non-invasive opt-in <Plug> mappings (no hardcoded leader mappings)
nnoremap <silent> <Plug>(ViceOpen)            :<C-u>ViceOpen<CR>
nnoremap <silent> <Plug>(ViceCompare)         :<C-u>ViceCompare<CR>
nnoremap <silent> <Plug>(ViceClose)           :<C-u>ViceClose<CR>
nnoremap          <Plug>(ViceFlags)           :ViceFlags<Space>
nnoremap <silent> <Plug>(ViceToggleHighlight) :<C-u>ViceToggleHighlight<CR>
nnoremap <silent> <Plug>(ViceToggleSyntax)    :<C-u>ViceToggleSyntax<CR>
nnoremap <silent> <Plug>(ViceToggleDemangle)  :<C-u>ViceToggleDemangle<CR>
nnoremap <silent> <Plug>(ViceToggleMetrics)   :<C-u>ViceToggleMetrics<CR>
nnoremap <silent> <Plug>(ViceToggleJumps)     :<C-u>ViceToggleJumps<CR>
nnoremap <silent> <Plug>(ViceMcaHeatmap)      :<C-u>ViceMcaHeatmap<CR>
nnoremap <silent> <Plug>(ViceSourceHeat)      :<C-u>ViceSourceHeat<CR>
nnoremap <silent> <Plug>(ViceShowInlined)     :<C-u>ViceShowInlined<CR>
nnoremap <silent> <Plug>(ViceToggleRegHighlight) :<C-u>ViceToggleRegHighlight<CR>
nnoremap <silent> <Plug>(ViceRemarks)         :<C-u>ViceRemarks<CR>
nnoremap <silent> <Plug>(ViceRemarkNext)      :<C-u>call vice#view#remark_jump(1, v:count1)<CR>
nnoremap <silent> <Plug>(ViceRemarkPrev)      :<C-u>call vice#view#remark_jump(-1, v:count1)<CR>
nnoremap <silent> <Plug>(ViceExplain)         :<C-u>ViceExplain<CR>
nnoremap <silent> <Plug>(ViceSnapshot)        :<C-u>ViceSnapshot<CR>
nnoremap <silent> <Plug>(VicePasses)          :<C-u>VicePasses<CR>
nnoremap <silent> <Plug>(VicePreprocess)      :<C-u>VicePreprocess<CR>
nnoremap <silent> <Plug>(ViceMatrix)          :<C-u>ViceMatrix<CR>
nnoremap          <Plug>(ViceInspectBin)      :ViceInspectBin<Space>
nnoremap          <Plug>(ViceProfile)         :ViceProfile<Space>
nnoremap          <Plug>(ViceSize)            :ViceSize<Space>
nnoremap <silent> <Plug>(ViceCompilers)       :<C-u>ViceCompilers<CR>
nnoremap <silent> <Plug>(ViceTrust)           :<C-u>ViceTrust<CR>
nnoremap <silent> <Plug>(ViceCheckHealth)     :<C-u>ViceCheckHealth<CR>
nnoremap <silent> <Plug>(ViceContext)         :<C-u>ViceContext<CR>
xnoremap <silent> <Plug>(ViceContext)         :ViceContext<CR>

" Refresh default light/dark highlight palettes whenever colorscheme or background changes.
augroup ViceHighlights
  autocmd!
  autocmd ColorScheme * call vice#compat#define_default_highlights(0)
  autocmd OptionSet background call vice#compat#define_default_highlights(1)
augroup END

if !has('nvim')
  augroup ViceTermdebugPC
    autocmd!
    autocmd User TermdebugStopPost call vice#debug#sync_termdebug_pc()
    autocmd CursorMoved * if exists('g:vice_loaded_core') && get(g:, 'vice_termdebug_highlight', 1) && (exists('*TermDebugSendCommand') || exists(':Termdebug') == 2) | call vice#debug#sync_termdebug_pc() | endif
  augroup END
endif

call vice#compat#define_default_highlights()
