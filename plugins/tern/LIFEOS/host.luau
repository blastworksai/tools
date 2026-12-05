--!strict
-- Stub host entry: Tern refuses a package without one. A later builder replaces it.
tern.block.define("panel", {
	init = function(_cx, _args, _saved)
		return {}
	end,
	view = function(_state, _cx)
		return { main = tern.ui.col({ tern.ui.text("Life OS") }) }
	end,
})
