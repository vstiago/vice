-- lua/vice/health.lua — Native Neovim :checkhealth vice integration

local M = {}

function M.check()
  local health = vim.health
  local report = vim.fn["vice#bootstrap#collect_health"]()

  health.start("vice — Local Compiler Explorer")
  health.info("Plugin root: " .. tostring(report.plugin_root))

  local engine = report.engine or {}
  if engine.ok == 1 then
    health.ok("Engine (" .. tostring(engine.mode) .. "): " .. table.concat(engine.argv or {}, " "))
    if engine.python and engine.python ~= "" then
      health.ok("Python " .. tostring(engine.python_version) .. ": " .. tostring(engine.python))
    end
  else
    health.error(
      tostring(engine.error or "vice-core engine unavailable"),
      { "Install Python 3.11+ or set g:vice_python_cmd / require('vice').setup({ python_cmd = '...' })" }
    )
    return
  end

  if report.cli_error and report.cli_error ~= "" then
    health.warn("Compiler probe failed: " .. tostring(report.cli_error))
  end

  local compilers = report.compilers or {}
  local any_available = false
  for _, comp in ipairs(compilers) do
    local target = (comp.target and comp.target ~= "") and (" [" .. comp.target .. "]") or ""
    if comp.available then
      any_available = true
      health.ok(string.format("%s%s -> %s", comp.id, target, comp.executable or ""))
    else
      health.info(string.format("%s (not installed)", comp.id))
    end
  end

  if not any_available then
    health.warn(
      "No supported C/C++ compiler detected on PATH",
      { "Install clang or gcc, or configure a custom compiler in compilers.toml" }
    )
  end
end

return M
