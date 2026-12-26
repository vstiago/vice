-- lua/vice/init.lua — Idiomatic Neovim setup() wrapper over shared vice autoload core

local M = {}

local OPTION_MAP = {
  default_compiler = "vice_default_compiler",
  syntax = "vice_syntax",
  demangle = "vice_demangle",
  debounce_ms = "vice_debounce_ms",
  timeout_ms = "vice_timeout_ms",
  highlights_enabled = "vice_highlights_enabled",
  diff_cues = "vice_diff_cues",
  folding = "vice_folding",
  show_metrics = "vice_show_metrics",
  show_jumps = "vice_show_jumps",
  show_heatmap = "vice_show_heatmap",
  show_source_heat = "vice_show_source_heat",
  show_inlined = "vice_show_inlined",
  reg_highlight = "vice_reg_highlight",
  sync_cursor = "vice_sync_cursor",
  python_cmd = "vice_python_cmd",
  prefer_bundled_core = "vice_prefer_bundled_core",
  diagnostics_loclist = "vice_diagnostics_loclist",
  remarks = "vice_remarks",
  remarks_default = "vice_remarks_default",
  remarks_virtual_text = "vice_remarks_virtual_text",
  remarks_list = "vice_remarks_list",
  remarks_max_width = "vice_remarks_max_width",
  remark_mappings = "vice_remark_mappings",
  context_max_remarks = "vice_context_max_remarks",
  dap_highlight = "vice_dap_highlight",
}

local BOOL_KEYS = {
  demangle = true,
  highlights_enabled = true,
  diff_cues = true,
  folding = true,
  show_metrics = true,
  show_jumps = true,
  show_heatmap = true,
  show_source_heat = true,
  show_inlined = true,
  reg_highlight = true,
  sync_cursor = true,
  prefer_bundled_core = true,
  diagnostics_loclist = true,
  remarks_virtual_text = true,
  remark_mappings = true,
  dap_highlight = true,
}

--- Configure vice in Neovim (e.g. via lazy.nvim `opts` or `config`).
---@param opts table|nil
function M.setup(opts)
  opts = opts or {}
  for key, _ in pairs(opts) do
    if key ~= "keymaps" and OPTION_MAP[key] == nil then
      vim.notify(
        string.format("[vice] Unknown setup() option: %q", tostring(key)),
        vim.log.levels.WARN
      )
    end
  end

  for key, g_name in pairs(OPTION_MAP) do
    local val = opts[key]
    if val ~= nil then
      if BOOL_KEYS[key] then
        vim.g[g_name] = val and 1 or 0
      else
        vim.g[g_name] = val
      end
    end
  end

  if opts.python_cmd ~= nil or opts.prefer_bundled_core ~= nil then
    vim.fn["vice#bootstrap#reset_cache"]()
  end

  local ok_dap, vice_dap = pcall(require, "vice.dap")
  if ok_dap then
    if
      opts.dap_highlight == false
      or (opts.dap_highlight == nil and vim.g.vice_dap_highlight == 0)
    then
      vice_dap.detach()
    elseif
      opts.dap_highlight == true
      or (opts.dap_highlight == nil and vim.g.vice_dap_highlight ~= 0)
    then
      vice_dap.attach()
    end
  end

  if opts.keymaps and type(opts.keymaps) == "table" then
    local map_targets = {
      open = "<Plug>(ViceOpen)",
      compare = "<Plug>(ViceCompare)",
      close = "<Plug>(ViceClose)",
      flags = "<Plug>(ViceFlags)",
      toggle_highlight = "<Plug>(ViceToggleHighlight)",
      toggle_syntax = "<Plug>(ViceToggleSyntax)",
      toggle_demangle = "<Plug>(ViceToggleDemangle)",
      toggle_metrics = "<Plug>(ViceToggleMetrics)",
      toggle_jumps = "<Plug>(ViceToggleJumps)",
      mca_heatmap = "<Plug>(ViceMcaHeatmap)",
      source_heat = "<Plug>(ViceSourceHeat)",
      toggle_inlined = "<Plug>(ViceShowInlined)",
      toggle_reg_highlight = "<Plug>(ViceToggleRegHighlight)",
      remarks = "<Plug>(ViceRemarks)",
      remark_next = "<Plug>(ViceRemarkNext)",
      remark_prev = "<Plug>(ViceRemarkPrev)",
      explain = "<Plug>(ViceExplain)",
      snapshot = "<Plug>(ViceSnapshot)",
      passes = "<Plug>(VicePasses)",
      preprocess = "<Plug>(VicePreprocess)",
      matrix = "<Plug>(ViceMatrix)",
      inspect_bin = "<Plug>(ViceInspectBin)",
      profile = "<Plug>(ViceProfile)",
      size = "<Plug>(ViceSize)",
      compilers = "<Plug>(ViceCompilers)",
      trust = "<Plug>(ViceTrust)",
      check_health = "<Plug>(ViceCheckHealth)",
      context = "<Plug>(ViceContext)",
    }
    for action, lhs in pairs(opts.keymaps) do
      local rhs = map_targets[action]
      if rhs == nil then
        vim.notify(
          string.format("[vice] Unknown setup() keymap action: %q", tostring(action)),
          vim.log.levels.WARN
        )
      elseif type(lhs) == "string" and lhs ~= "" then
        local modes = action == "context" and { "n", "x" } or "n"
        vim.keymap.set(modes, lhs, rhs, { silent = true, desc = "vice: " .. action })
      end
    end
  end
end

function M.open(compiler_id, extra_args)
  return vim.fn["vice#core#open"](compiler_id or "", extra_args or {})
end

function M.compare(args)
  return vim.fn["vice#core#compare"](args or {})
end

function M.close()
  vim.fn["vice#core#close"]()
end

function M.set_flags(extra_args)
  vim.fn["vice#core#set_flags"](extra_args or {})
end

function M.toggle_highlights()
  vim.fn["vice#view#toggle_highlights"]()
end

function M.toggle_syntax()
  return vim.fn["vice#core#toggle_syntax"]()
end

function M.toggle_demangle()
  return vim.fn["vice#core#toggle_demangle"]()
end

function M.toggle_metrics()
  return vim.fn["vice#view#toggle_metrics"]()
end

function M.toggle_jumps()
  return vim.fn["vice#view#toggle_jumps"]()
end

function M.mca_heatmap()
  return vim.fn["vice#view#toggle_heatmap"]()
end

function M.source_heat()
  return vim.fn["vice#view#toggle_source_heat"]()
end

function M.matrix(args)
  return vim.fn["vice#matrix#open"](args or {})
end

function M.toggle_inlined()
  return vim.fn["vice#view#toggle_inlined"]()
end

function M.toggle_reg_highlight()
  return vim.fn["vice#view#toggle_reg_highlight"]()
end

--- Select the optimization-remarks mode: "missed" | "passed" | "analysis" |
--- "all" | "off" (nil toggles off <-> g:vice_remarks_default). Any other string
--- is treated as a pass-name regex filter (mode "all").
---@param mode string|nil
function M.remarks(mode)
  return vim.fn["vice#core#remarks"](mode or "")
end

--- Back-compat alias for M.remarks().
function M.toggle_remarks(pattern)
  return M.remarks(pattern)
end

function M.remark_next(count)
  return vim.fn["vice#view#remark_jump"](1, count or 1)
end

function M.remark_prev(count)
  return vim.fn["vice#view#remark_jump"](-1, count or 1)
end

function M.explain(query)
  return vim.fn["vice#view#explain_opcode"](query or "")
end

function M.snapshot(arg)
  if arg == true or arg == "clear" then
    return vim.fn["vice#core#snapshot"](1, "clear")
  end
  return vim.fn["vice#core#snapshot"](0, type(arg) == "string" and arg or "")
end

function M.passes(args, include_all)
  return vim.fn["vice#passes#open"](include_all and 1 or 0, args or {})
end

function M.preprocess(extra_args)
  return vim.fn["vice#core#open"]("preprocess", extra_args or {})
end

function M.inspect_bin(path, symbol)
  local args = { path or "" }
  if symbol ~= nil and symbol ~= "" then
    table.insert(args, symbol)
  end
  return vim.fn["vice#core#inspect_bin"](args)
end

function M.profile(path, symbol)
  local args = {}
  if path ~= nil and path ~= "" then
    table.insert(args, path)
    if symbol ~= nil and symbol ~= "" then
      table.insert(args, symbol)
    end
  end
  return vim.fn["vice#profile#open"](args)
end

function M.size(path)
  return vim.fn["vice#size#open"](path and { path } or {})
end

function M.trust(path)
  vim.fn["vice#core#trust_file"](path or "")
end

function M.list_compilers()
  vim.fn["vice#core#list_compilers"]()
end

function M.check_health()
  vim.fn["vice#bootstrap#check_health"]()
end

function M.context(opts)
  opts = opts or {}
  local start_line = opts.start_line or 1
  local end_line = opts.end_line or vim.fn.line("$")
  local range_given = (opts.start_line ~= nil or opts.end_line ~= nil) and 2 or 0
  local open_buf = opts.open_buffer and 1 or 0
  local fmt = opts.format or "markdown"
  return vim.fn["vice#context#export"](start_line, end_line, range_given, open_buf, fmt)
end

return M
