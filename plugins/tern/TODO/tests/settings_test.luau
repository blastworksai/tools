-- Settings model: defaults, closed validation, eligibility and transitions; no Files button.
local settings = require("../lib/settings")
local function cand(pane, remote, live) return { pane = pane, label = "p" .. pane, remote = remote, live = live ~= false } end
local cands = { cand(1, false), cand(2, true), cand(3, false, false) }
local function nodes(ui) return ui end
local ui = {
    el = function(tag, props) return { tag = tag, props = props } end,
    row = function(c) return { row = c } end, col = function(c) return { col = c } end,
    text = function(spans) return { text = spans } end, span = function(t) return t end, rule = function() return { rule = true } end,
}
local function flatten(node, out)
    out = out or {}
    if type(node) ~= "table" then table.insert(out, tostring(node)); return out end
    if node.props and node.props.text then table.insert(out, node.props.text); if node.props.actions then table.insert(out, "ACT:" .. node.props.actions.click) end end
    for _, key in { "col", "row", "text" } do for _, child in node[key] or {} do flatten(child, out) end end
    return out
end
local function joined(node) return table.concat(flatten(node), "\n") end

return {
    {"fresh install defaults: Glitch off, board on, sync off, cross-account reading on, nothing attached", function()
        local s = settings.normalize(nil)
        assert(s.glitch == false and s.board == true and s.sync == false and s.crossAccount == true and s.attach == nil)
        assert(settings.mode(s) == "native-board")
    end},
    {"closed validation drops unknown keys and falls back on wrong types", function()
        local s = settings.normalize({ glitch = "yes", board = false, sync = 1, crossAccount = "on", attach = -4, extra = true })
        assert(s.glitch == false and s.board == false and s.sync == false and s.crossAccount == true and s.attach == nil and s.extra == nil, "a wrong type falls back to the default, which is On")
        assert(settings.normalize({ crossAccount = true }).crossAccount == true)
        assert(settings.normalize({ crossAccount = false }).crossAccount == false, "an explicit Off stays Off")
        assert(settings.normalize({ attach = 2.5 }).attach == nil and settings.normalize({ attach = 7 }).attach == 7)
        assert(settings.normalize("junk").board == true)
    end},
    {"load/save round-trips through kv and survives a throwing store", function()
        local store = {}
        local kv = { get = function(k) return store[k] end, set = function(k, v) store[k] = v end }
        assert(settings.save(kv, { glitch = true, sync = true, attach = 1 }))
        local s = settings.load(kv); assert(s.glitch and s.sync and s.attach == 1)
        local bad = { get = function() error("io") end, set = function() error("io") end }
        assert(settings.load(bad).board == true and settings.save(bad, s) == false)
    end},
    {"modes: none, native-board, glitch, glitch-sync", function()
        assert(settings.mode({ glitch = false, board = false }) == "none")
        assert(settings.mode({ glitch = true, sync = false }) == "glitch" and settings.mode({ glitch = true, sync = true }) == "glitch-sync")
    end},
    {"attach list never offers stale/closed panes and keeps remote panes in every setting", function()
        for _, s in { { glitch = false, board = true }, { glitch = true, sync = false }, { glitch = true, sync = true },
            { glitch = false, board = false }, { glitch = true, board = true, sync = true, crossAccount = true } } do
            local list = settings.eligible(s, cands)
            assert(#list == 2 and list[1].pane == 1 and list[2].pane == 2, "remote pane 2 stays eligible; closed pane 3 never")
            assert(settings.hiddenCount(s, cands) == 0)
        end
    end},
    {"sources are additive: the agent list always shows, Glitch adds the plan, board adds the board section", function()
        local none = settings.sources(settings.normalize({ glitch = false, board = false }))
        assert(none.todos and not none.plan and not none.board and not none.sync)
        local both = settings.sources(settings.normalize({ glitch = true, board = true, sync = true }))
        assert(both.todos and both.plan and both.board and both.sync, "Glitch and board are on together, not separate modes")
        local boardOnly = settings.sources(settings.normalize({ glitch = false, board = true, sync = true }))
        assert(boardOnly.board and not boardOnly.plan and not boardOnly.sync, "sync needs Glitch")
    end},
    {"a transition drops an attach the new mode makes ineligible, immediately", function()
        local s = { glitch = true, sync = false, board = true, attach = 2 }
        assert(settings.isEligible(s, cands, 2))
        local after = settings.apply(s, "sync", "on", cands)
        assert(after.sync == true and after.attach == 2)
        assert(settings.apply({ glitch = false, board = true }, "attach", "2", cands).attach == 2, "a remote pane attaches in any setting")
        local keep = settings.apply({ glitch = true, sync = false, board = true, attach = 2 }, "sync", "on", cands)
        assert(keep.sync == true and keep.attach == 2, "turning sync on keeps an attached remote session")
        assert(settings.apply({ glitch = false, board = true }, "attach", "1", cands).attach == 1)
        assert(settings.apply({ glitch = false, board = true, attach = 1 }, "attach", "3", cands).attach == nil)
    end},
    {"toggles change only their own field", function()
        local s = settings.normalize({ attach = 1 })
        local g = settings.apply(s, "glitch", "on", cands)
        assert(g.glitch and g.board == true and g.sync == false and g.attach == 1)
        local b = settings.apply(s, "board", "off", cands)
        assert(b.board == false and b.glitch == false)
        local x = settings.apply(s, "crossAccount", "on", cands)
        assert(x.crossAccount == true and x.glitch == false and x.board == true and x.sync == false and x.attach == 1)
        assert(settings.apply(x, "crossAccount", "off", cands).crossAccount == false)
    end},
    {"the pane shows the agreed fields and texts for each mode", function()
        local off = joined(settings.draw(ui, settings.normalize({ board = false }), {}, nil))
        assert(off:find("Do you use Glitch?", 1, true) and not off:find("Attach to", 1, true) and not off:find("No session is open.", 1, true))
        assert(off:find("Tern Board?", 1, true) and off:find(settings.CROSS_ACCOUNT_LABEL, 1, true), "every setting shows whatever Glitch says")
        local native = joined(settings.draw(ui, settings.normalize(nil), settings.eligible(settings.normalize(nil), cands), nil))
        assert(native:find("Board", 1, true) and not native:find("Sync Glitch Plan", 1, true))
        local glitch = joined(settings.draw(ui, settings.normalize({ glitch = true }), cands, "Board synced"))
        assert(not glitch:find("publish", 1, true), "no publish wording is left")
        assert(glitch:find("Sync Glitch Plan to Tern Board?", 1, true) and glitch:find("ACT:sync=on", 1, true) and glitch:find("Board synced", 1, true))
        assert(glitch:find("Show the session's folder as a Tern Board?", 1, true) and glitch:find("ACT:board=off", 1, true), "board is additive under Glitch")
        assert(not glitch:find("ACT:attach=", 1, true), "the session list shows only while board sync is on")
        local syncing = joined(settings.draw(ui, settings.normalize({ glitch = true, sync = true }), cands, nil))
        assert(syncing:find("Sync this session's plan to the board:", 1, true) and syncing:find("ACT:attach=1", 1, true))
        assert(not syncing:find("Attach to", 1, true))
        assert(syncing:find("Sync Glitch Plan to Tern Board?", 1, true) < syncing:find("Sync this session's plan to the board:", 1, true), "the list sits under its switch")
    end},
    {"the board-sync session list sits below every setting", function()
        local text = joined(settings.draw(ui, settings.normalize({ glitch = true, sync = true }), cands, nil))
        assert(text:find(settings.CROSS_ACCOUNT_LABEL, 1, true) < text:find(settings.SYNC_LIST_HEADING, 1, true), "the settings come first, the list below them")
    end},
    {"the board-sync list holds agent sessions only, and says so when there is none", function()
        local agent, shell = cand(21, false), cand(22, false)
        agent.agent, shell.agent = true, false
        local s = settings.normalize({ glitch = true, sync = true })
        local text = joined(settings.draw(ui, s, { agent, shell }, nil))
        assert(text:find("ACT:attach=21", 1, true) and not text:find("ACT:attach=22", 1, true), text)
        local none = joined(settings.draw(ui, s, { shell }, nil))
        assert(none:find("Sync this session's plan to the board:", 1, true) and none:find("No agent session is open.", 1, true) and not none:find("ACT:attach=", 1, true), none)
        assert(#settings.eligible(s, { agent, shell }) == 2, "attach and the board still see every live pane")
        local attached = settings.normalize({ glitch = true, sync = true, attach = 22 })
        local kept = joined(settings.draw(ui, attached, { agent, shell }, nil))
        assert(kept:find("ACT:attach=22", 1, true) and kept:find("ACT:attach=21", 1, true), "a non-agent sync target stays listed, so it can be seen and changed")
    end},
    {"attachment buttons show safe pane titles and keep the exact pane actions", function()
        local localPane, otherPane, remotePane = cand(11, false), cand(12, false), cand(13, true)
        localPane.title, otherPane.title, remotePane.title = "Garden planning", "House planning", "user@example.test:/private/path"
        local text = joined(settings.draw(ui, settings.normalize({ glitch = true, sync = true }), { localPane, otherPane, remotePane }))
        assert(text:find("Garden planning · Local session 11\nACT:attach=11", 1, true))
        assert(text:find("House planning · Local session 12\nACT:attach=12", 1, true))
        assert(text:find("Remote session 13\nACT:attach=13", 1, true) and not text:find(remotePane.title, 1, true))
    end},
    {"two windows changing different fields keep both changes, from stale snapshots", function()
        local store = {}
        local kv = { get = function(k) return store[k] end, set = function(k, v) store[k] = v end }
        settings.save(kv, { glitch = true, sync = true, board = true, attach = 1 })
        -- Both windows loaded the same settings; one turns sync off, the other changes the attach.
        local base = settings.load(kv)
        local first = settings.apply(base, "sync", "off", cands)
        local second = settings.apply(base, "attach", "5", { cand(1, false), cand(5, false) })
        settings.save(kv, first, base)
        settings.save(kv, second, base)
        local s = settings.load(kv)
        assert(s.glitch == true and s.sync == false and s.attach == 5, tostring(s.sync) .. "/" .. tostring(s.attach))
    end},
    {"a cleared attach stays cleared and a legacy whole-object value is still read", function()
        local store = { settings = { schema = 1, glitch = true, board = true, sync = true, attach = 4 } }
        local kv = { get = function(k) return store[k] end, set = function(k, v) store[k] = v end }
        local s = settings.load(kv)
        assert(s.glitch and s.sync and s.attach == 4)
        local cleared = settings.normalize(s); cleared.attach = nil
        settings.save(kv, cleared, s)
        local after = settings.load(kv)
        assert(after.attach == nil and after.sync == true and after.glitch == true)
    end},
    {"a remote-only computer still offers its session, and both board settings name the Tern Board", function()
        local s = settings.normalize({ glitch = true, sync = true })
        local remoteOnly = { cand(2, true) }
        local text = joined(settings.draw(ui, s, settings.eligible(s, remoteOnly), nil, { hidden = settings.hiddenCount(s, remoteOnly) }))
        assert(text:find("Remote session 2\nACT:attach=2", 1, true), text)
        assert(text:find("Tern Board?", 1, true), "Glitch Off label names the Tern Board")
        local on = joined(settings.draw(ui, settings.normalize({ glitch = true, sync = true }), cands, nil))
        assert(on:find("Sync Glitch Plan to Tern Board?", 1, true) and not on:find("No agent session is open", 1, true))
    end},
    {"cross-account reading is On by default and explains when it is needed and how to install the reader", function()
        local text = joined(settings.draw(ui, settings.normalize(nil), {}, nil, { pluginDir = "/srv/tern/plugins/todo" }))
        assert(text:find(settings.CROSS_ACCOUNT_LABEL .. "\n Current setting: On", 1, true), text)
        assert(text:find("ACT:crossAccount=on", 1, true) and text:find("ACT:crossAccount=off", 1, true))
        assert(text:find("sudo -iu <seat>", 1, true) and text:find("Most installs never need this.", 1, true))
        assert(text:find("sudo git clone --branch <tag> --depth 1 https://github.com/blastworksai/tools /usr/local/src/tern-tools", 1, true))
        assert(text:find("sudo python3 -I -S /usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py --source /usr/local/src/tern-tools/plugins/tern/TODO/bin", 1, true))
        assert(not text:find("/usr/local/sbin", 1, true) and not text:find("/srv/tern/plugins/todo/bin/install_reader.py", 1, true), "root never runs the viewer's plugin folder")
        assert(text:find("paste exactly that line", 1, true))
        assert(text:find("ignores session hints", 1, true))
        assert(text:find("sudoers line", 1, true))
        assert(text:find("works on classic sudo and on sudo-rs", 1, true) and not text:find("--pid [0-9]*", 1, true), "the line has no argument pattern")
        local placeholder = joined(settings.draw(ui, settings.normalize({ crossAccount = true }), {}, nil))
        assert(placeholder:find("Current setting: On", 1, true) and placeholder:find("/usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py", 1, true))
        assert(not settings.crossAccountNote("/x\n/y"):find("\n", 1, true), "a control character never reaches the note")
    end},
    {"an old saved settings table loads without error and migrates to the new keys", function()
        -- 0.10.x stored a whole object and per-field keys, never crossAccount, and may hold retired keys.
        local store = { settings = { schema = 1, glitch = true, board = false, sync = true, attach = 3, waits = true, mode = "glitch" },
            ["settings.board"] = true }
        local kv = { get = function(k) return store[k] end, set = function(k, v) store[k] = v end }
        local s = settings.load(kv)
        assert(s.glitch and s.board and s.sync and s.attach == 3 and s.crossAccount == true and s.waits == nil and s.mode == nil)
        assert(settings.save(kv, settings.apply(s, "crossAccount", "off", { cand(3, false) }), s))
        assert(store["settings.crossAccount"] == false and settings.load(kv).crossAccount == false and settings.load(kv).attach == 3, "a user's Off is saved and kept")
        store["settings.crossAccount"] = "junk"
        assert(settings.load(kv).crossAccount == true, "a corrupt stored value falls back to the default, On")
        store["settings.crossAccount"] = false
        assert(settings.load(kv).crossAccount == false, "a saved Off stays Off")
    end},
    {"the publication road is gone from settings", function()
        assert(settings.waitsForPublication == nil and settings.GLITCH_NOTE == nil and settings.EMPTY == nil)
    end},
    {"a synced board is named in the pane with an Open board control", function()
        local s = settings.normalize({ glitch = true, sync = true, attach = 1 })
        local text = joined(settings.draw(ui, s, cands, "Board synced", { board = { title = "TODO · CSV import", path = "/d/boards/p.md" } }))
        assert(text:find("TODO · CSV import", 1, true) and text:find("ACT:openboard=go", 1, true), text)
        local none = joined(settings.draw(ui, s, cands, nil, nil))
        assert(not none:find("openboard", 1, true))
    end},
    {"sync never stays silent: each blocker names what is missing", function()
        local s = { glitch = true, sync = true, attach = nil }
        assert(settings.syncBlocker(s, nil, "none", false):find("in TODO Settings", 1, true))
        s.attach = 1
        assert(settings.syncBlocker(s, nil, "none", false):find("no longer open", 1, true))
        local local1, remote2 = cand(1, false), cand(2, true)
        assert(settings.syncBlocker(s, local1, "none", false):find("plan view", 1, true))
        assert(settings.syncBlocker(s, local1, "match", false):find("detected", 1, true))
        -- A remote session waits like a local one; only a view that cannot be read says the limit.
        assert(settings.syncBlocker(s, remote2, "match", false):find("detected", 1, true))
        assert(settings.syncBlocker(s, remote2, "match", false, "unreadable") == settings.REMOTE_ONLY)
        assert(settings.syncBlocker(s, local1, "match", false, "unreadable"):find("detected", 1, true), "a local session never gets the remote limit")
        assert(settings.syncBlocker(s, local1, "match", false, "too_large") == settings.TOO_LARGE)
        assert(settings.syncBlocker(s, remote2, "match", false, "too_large") == settings.REMOTE_TOO_LARGE)
        assert(settings.syncBlocker(s, local1, "match", true) == nil)
    end},
}
