-- Principle LSP for Neovim (no plugin required).
--
-- 1. Ingest a database, e.g.:
--      python3 -m principle --db /tmp/poly.db ingest ... --compile-db ...
-- 2. Put this file in your config, or require() it after setting PRINCIPLE_DB.
-- 3. Open a C/C++ buffer; use gd, gr, K, and vim.lsp.buf.workspace_symbol().

local db = vim.env.PRINCIPLE_DB or "/tmp/poly.db"

if vim.fn.filereadable(db) == 0 then
  vim.notify("Principle: database not found: " .. db, vim.log.levels.WARN)
  return
end

vim.lsp.start({
  name = "principle",
  cmd = { "python3", "-m", "principle", "--db", db, "lsp" },
  root_dir = vim.fn.getcwd(),
  capabilities = vim.lsp.protocol.make_client_capabilities(),
})
