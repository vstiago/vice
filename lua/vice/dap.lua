-- lua/vice/dap.lua — Optional nvim-dap listener for PC highlight in vice mirror panes (#291)
-- Zero hard dependency on nvim-dap: attach() is a safe no-op when nvim-dap is not installed.

local M = {}

local LISTENER_KEY = "vice_debug_pc"
local attached_dap = nil
local gen = 0

local function norm_path(path)
  if type(path) ~= "string" or path == "" then
    return ""
  end
  local p = path:gsub("\\", "/")
  local full = vim.fn.fnamemodify(p, ":p"):gsub("\\", "/")
  if vim.fn.has("win32") == 1 or full:match("^%a:/") then
    full = full:lower()
  end
  return full
end

local function find_bufnr_for_path(target_path)
  local norm = norm_path(target_path)
  if norm == "" then
    return -1
  end
  for _, bufnr in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_is_loaded(bufnr) then
      local name = vim.api.nvim_buf_get_name(bufnr)
      if name ~= "" and norm_path(name) == norm then
        return bufnr
      end
    end
  end
  return -1
end

local function valid_line(raw)
  if type(raw) ~= "number" then
    return 0
  end
  if raw ~= raw or raw == math.huge or raw == -math.huge then
    return 0
  end
  if raw < 1 or math.floor(raw) ~= raw then
    return 0
  end
  return raw
end

local function schedule_clear(expected_gen)
  vim.schedule(function()
    if expected_gen ~= gen then
      return
    end
    if vim.fn.exists("*vice#debug#clear_pc") == 1 then
      vim.fn["vice#debug#clear_pc"]()
    end
  end)
end

local function clear_all_pc()
  gen = gen + 1
  schedule_clear(gen)
end

local function on_stack_trace(_, body)
  if vim.g.vice_dap_highlight == 0 then
    clear_all_pc()
    return
  end
  if type(body) ~= "table" or type(body.stackFrames) ~= "table" then
    return
  end
  if #body.stackFrames == 0 then
    return
  end
  local frame = body.stackFrames[1]
  if type(frame) ~= "table" then
    return
  end
  local src = frame.source
  local path = type(src) == "table" and src.path or nil
  if type(path) ~= "string" or path == "" then
    return
  end
  local line = valid_line(frame.line)
  local addr = type(frame.instructionPointerReference) == "string"
      and frame.instructionPointerReference
    or ""
  if line == 0 and addr == "" then
    return
  end
  gen = gen + 1
  local cur_gen = gen
  vim.schedule(function()
    if cur_gen ~= gen or vim.g.vice_dap_highlight == 0 then
      return
    end
    if vim.fn.exists("*vice#debug#set_pc") ~= 1 then
      return
    end
    local bufnr = find_bufnr_for_path(path)
    if bufnr ~= -1 then
      vim.fn["vice#debug#set_pc"](bufnr, line, addr)
    else
      vim.fn["vice#debug#clear_pc"]()
    end
  end)
end

local function ensure_after(dap)
  if type(dap) ~= "table" then
    return nil
  end
  dap.listeners = dap.listeners or {}
  dap.listeners.after = dap.listeners.after or {}
  for _, evt in ipairs({ "stackTrace", "event_continued", "event_terminated", "event_exited" }) do
    dap.listeners.after[evt] = dap.listeners.after[evt] or {}
  end
  return dap.listeners.after
end

--- Attach PC-highlight listeners to `dap_mod` (or `require("dap")` if omitted).
---@param dap_mod table|nil
---@return boolean attached
function M.attach(dap_mod)
  local dap = dap_mod
  if dap == nil then
    local ok, mod = pcall(require, "dap")
    if not ok then
      return false
    end
    dap = mod
  end
  if attached_dap ~= nil and attached_dap ~= dap then
    M.detach()
  end
  local after = ensure_after(dap)
  if after == nil then
    return false
  end
  gen = gen + 1
  after.stackTrace[LISTENER_KEY] = on_stack_trace
  after.event_continued[LISTENER_KEY] = clear_all_pc
  after.event_terminated[LISTENER_KEY] = clear_all_pc
  after.event_exited[LISTENER_KEY] = clear_all_pc
  attached_dap = dap
  return true
end

--- Detach only vice's own listeners from the attached dap module and clear highlights.
function M.detach()
  if attached_dap ~= nil and type(attached_dap.listeners) == "table" then
    local after = attached_dap.listeners.after
    if type(after) == "table" then
      for _, evt in ipairs({ "stackTrace", "event_continued", "event_terminated", "event_exited" }) do
        if type(after[evt]) == "table" then
          after[evt][LISTENER_KEY] = nil
        end
      end
    end
  end
  attached_dap = nil
  gen = gen + 1
  if not vim.in_fast_event() and vim.fn.exists("*vice#debug#clear_pc") == 1 then
    vim.fn["vice#debug#clear_pc"]()
  else
    schedule_clear(gen)
  end
end

---@return boolean
function M.is_attached()
  return attached_dap ~= nil
end

return M
