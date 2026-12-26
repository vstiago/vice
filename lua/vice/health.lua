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
    for _, note in ipairs(engine.notes or {}) do
      health.info(tostring(note))
    end
  else
    for _, note in ipairs(engine.notes or {}) do
      health.info(tostring(note))
    end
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
  local any_native_cpp = false
  for _, comp in ipairs(compilers) do
    local target = (comp.target and comp.target ~= "") and (" [" .. comp.target .. "]") or ""
    if comp.available then
      if comp.id == "clang" or comp.id == "gcc" or comp.id == "msvc" then
        any_native_cpp = true
      end
      health.ok(string.format("%s%s -> %s", comp.id, target, comp.executable or ""))
    else
      health.info(string.format("%s (not installed)", comp.id))
    end
  end

  if not any_native_cpp then
    health.warn(
      "No C/C++ compiler (clang, gcc, msvc) detected on PATH",
      { "Install clang or gcc for C/C++ disassembly (python-dis / python-ast still work zero-install)" }
    )
  end

  local demanglers = report.demanglers or {}
  local any_demangler = false
  for dname, dpath in pairs(demanglers) do
    if type(dpath) == "string" and dpath ~= "" then
      any_demangler = true
      health.ok(string.format("demangler %s -> %s", dname, dpath))
    end
  end
  if not any_demangler then
    health.info("No external demangler found (identity fallback active)")
  end

  for _, cerr in ipairs(report.config_errors or {}) do
    health.warn("compilers.toml: " .. tostring(cerr))
  end
  for _, perr in ipairs(report.plugin_errors or {}) do
    health.warn(string.format("plugin %s: %s", tostring(perr.plugin or "?"), tostring(perr.error or "")))
  end
end

return M
