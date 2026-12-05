--!strict
-- Window half. Only `tern.command` lives here (it is window-only): it opens the
-- panel block in the current session, or focuses it when it is already open.
local PANEL_BLOCK = "lifeos.panel"

tern.command({
	id = "open_panel",
	title = "Life OS",
	icon = "list",
	run = function(cx: any)
		for _, pane in ipairs(cx.session:panes()) do
			if pane.block == PANEL_BLOCK and pane.exited == nil then
				cx.layout:focus(pane.pane)
				return
			end
		end
		cx:new_block(PANEL_BLOCK, {}, "tab")
	end,
})
