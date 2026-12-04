-- Active TODO view contracts in an isolated real Tern Luau VM. Blastworks.ai; MIT.
local tests=require("./plan_view_test")
for _,name in {"./sections_test","./plan_publish_test","./plan_read_test","./board_sync_test","./settings_test","./attach_test","./selected_binding_test","./host_selection_test","./sync_lifecycle_test","./watch_host_test","./host_interpreter"} do
    for _,test in require(name) do table.insert(tests,test) end
end
local passed,failures=0,{}
for _,test in tests do
    local ok,reason=pcall(test[2])
    if ok then passed+=1 else table.insert(failures,tostring(test[1])..": "..tostring(reason)) end
end
return {passed=passed,failures=failures}
