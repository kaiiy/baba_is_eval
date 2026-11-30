-- Baba Is Eval: exposes the game to game_mcp.py through files.
-- Output: the board goes to Data/Worlds/<world>/world_data.txt ([state]); small status values go to the
-- [baba_is_eval] section of the settings file, the only MF_store target that also exists on menus.
-- Input: Data/baba_is_eval/commands/<n>.lua, run in order, one per check interval.

local COMMANDS_DIR = "Data/baba_is_eval/commands/"

-- Number of the next command file to run, and whether the stored status has been reset this session.
local last_command_key = 0
local session_synced = false
-- Counts finished loads so game_mcp.py can wait for a level or map to be ready
local load_count = 0
-- level_start can run while the previous level's units still exist, so the dump is delayed
local load_dump_pending = false
local load_dump_since = nil
local load_dump_delay = 500 -- ms
local command_check_time = 0
local command_check_interval = 1000 -- ms between command file checks

local function store_status(key, value)
    MF_store("settings", "baba_is_eval", key, tostring(value))
end

local function read_status(key)
    return MF_read("settings", "baba_is_eval", key)
end

-- Rows of button names of the current menu (nil when the menu has no keyboard layout)
local function menu_structure()
    local thismenu = menufuncs[editor.strings[MENU]]
    if thismenu == nil or thismenu.structure == nil then
        return nil
    end
    return thismenu.structure[generaldata.strings[BUILD]] or thismenu.structure[1]
end

local function save_menu_status()
    local names = {}
    for _, row in ipairs(menu_structure() or {}) do
        for _, item in ipairs(row) do
            table.insert(names, item[1])
        end
    end
    store_status("menu", editor.strings[MENU])
    store_status("buttons", table.concat(names, ","))
    store_status("world", generaldata.strings[WORLD])
end

-- Moves the menu cursor onto a button; game_mcp.py then sends the confirm key.
function eval_select_button(name)
    for y, row in ipairs(menu_structure() or {}) do
        for x, item in ipairs(row) do
            if item[1] == name then
                editor2.values[MENU_XPOS] = x - 1
                editor2.values[MENU_YPOS] = y - 1
                eval_result("selected " .. name)
                return
            end
        end
    end
    eval_result("error: no button '" .. name .. "' in menu '" .. editor.strings[MENU] .. "'")
end

-- Called from command files to report the outcome of a command back to game_mcp.py.
function eval_result(message)
    store_status("result", message)
end

-- Writes all live units, the room size, the current level and (on maps) the enterable levels.
local function save_world_state()
    save_menu_status()
    -- Menus have no units and no world to write to; the editor only has the global units table
    local unitids = MF_getunits()
    if unitids == nil and editor.strings[MENU] == "editor" then
        unitids = {}
        for _, unit in ipairs(units) do
            table.insert(unitids, unit.fixed)
        end
    end
    if unitids == nil or generaldata.strings[WORLD] == "" then
        return
    end

    local state_data = {}
    local levels = {}

    for key, unitid in pairs(unitids) do
        local unit = mmf.newObject(unitid)
        if unit.strings[UNITNAME] ~= "undefined" and unit.flags[DEAD] == false then
            local unit_data = {
                key,
                unit.strings[UNITNAME],
                unit.strings[UNITTYPE],
                unit.values[XPOS],
                unit.values[YPOS],
                unit.values[DIR],
                unit.strings[VISUALDIR],
                unit.values[ZLAYER],
                unit.strings[MOVED],
                unit.values[EFFECT],
                unit.strings[COLOUR],
                unit.strings[VISUALSTYLE],
                unit.strings[VISUALLEVEL],
                unit.strings[CLEARCOLOUR],
                unit.strings[DECOR],
                unit.strings[ONLINE],
                unit.strings[COMPLETED],
                unit.strings[EFFECTCOUNT],
                unit.strings[FLOAT],
                unit.strings[A],
                unit.strings[ID],
            }
            table.insert(state_data, table.concat(unit_data, "|"))

            -- COMPLETED > 1 means the level can be entered (same check as mapcursor_enter);
            -- path lines carry a level file too, so only count actual level units
            if unit.strings[UNITNAME] == "level" and string.len(unit.strings[U_LEVELFILE]) > 0 and unit.values[COMPLETED] > 1 then
                table.insert(levels, table.concat({
                    unit.strings[U_LEVELFILE],
                    unit.strings[U_LEVELNAME],
                    unit.values[VISUALLEVEL],
                    unit.values[VISUALSTYLE],
                    unit.values[COMPLETED],
                    unit.values[XPOS],
                    unit.values[YPOS],
                }, "|"))
            end
        end
    end

    MF_store("world", "state", "state", table.concat(state_data, "€"))
    MF_store("world", "state", "room_size", roomsizex .. "|" .. roomsizey)
    MF_store("world", "state", "levels", table.concat(levels, "€"))
    store_status("level", generaldata.strings[CURRLEVEL])
    store_status("level_name", MF_read("level", "general", "name"))
end

-- Enters an open level on the current map. target: level number, level name or level file.
function eval_enter_level(target)
    for _, unitid in pairs(MF_getunits()) do
        local unit = mmf.newObject(unitid)
        local file = unit.strings[U_LEVELFILE]
        if unit.strings[UNITNAME] == "level" and string.len(file) > 0 and unit.values[COMPLETED] > 1 then
            local lnum = unit.values[VISUALLEVEL]
            local ltype = unit.values[VISUALSTYLE]
            if target == file
                or string.lower(target) == string.lower(unit.strings[U_LEVELNAME])
                or (ltype == 0 and tonumber(target) == lnum) then
                leveltransition_sublevel(file, lnum, ltype)
                eval_result("entering " .. file)
                return
            end
        end
    end
    eval_result("error: no open level '" .. target .. "' on this map")
end

-- Level editor helpers: only valid in the editor view (menu "editor")
local function editor_check(x, y)
    if editor.strings[MENU] ~= "editor" then
        return "error: not in the level editor view (menu is '" .. editor.strings[MENU] .. "')"
    end
    if x ~= nil and (x < 1 or y < 1 or x > roomsizex - 2 or y > roomsizey - 2) then
        return "error: position outside the level (x 1-" .. (roomsizex - 2) .. ", y 1-" .. (roomsizey - 2) .. ")"
    end
    return nil
end

local function units_at(x, y)
    local found = {}
    for _, unitid in ipairs(unitmap[x + y * roomsizex] or {}) do
        table.insert(found, unitid)
    end
    return found
end

-- Places an object (e.g. "baba", "text_baba") at x,y facing dir (0 right, 1 up, 2 left, 3 down).
function eval_place(name, x, y, dir)
    local err = editor_check(x, y)
    if err then
        eval_result(err)
        return
    end
    -- tileslist is keyed by ids like object000; placetile would place an "error" object for unknown keys
    local key = nil
    for k, v in pairs(tileslist) do
        if v.name == name then
            key = k
            break
        end
    end
    if key == nil then
        eval_result("error: unknown object '" .. name .. "'")
        return
    end
    local before = #units_at(x, y)
    placetile(key, x, y, 0, dir)
    if #units_at(x, y) > before then
        eval_result("placed " .. name)
    else
        eval_result("error: could not place '" .. name .. "' (unknown object name?)")
    end
end

-- Removes every object at x,y.
function eval_erase(x, y)
    local err = editor_check(x, y)
    if err then
        eval_result(err)
        return
    end
    local found = units_at(x, y)
    for _, unitid in ipairs(found) do
        removetile(unitid, x, y)
    end
    eval_result("erased " .. #found .. " objects")
end

-- Opens the editor quick menu, which has keyboard-selectable save and test buttons.
function eval_open_editor_quick_menu()
    local err = editor_check()
    if err then
        eval_result(err)
        return
    end
    submenu("editorquickmenu")
    eval_result("opened editorquickmenu")
end

-- Leaves the current level for its parent map.
function eval_leave_level()
    if #leveltree <= 1 then
        eval_result("error: already at the top map")
        return
    end
    leveltransition_leave()
    eval_result("leaving " .. generaldata.strings[CURRLEVEL])
end

local function check_and_execute_command_file()
    local name = tostring(last_command_key) .. ".lua"
    -- MF_filelist only takes wildcard patterns
    local found = false
    for _, file in ipairs(MF_filelist(COMMANDS_DIR, "*.lua")) do
        if file == name then
            found = true
            break
        end
    end
    if not found then
        return
    end

    store_status("result", "ok")
    local success, err = pcall(function() dofile(COMMANDS_DIR .. name) end)
    if not success then
        -- Advance anyway so a broken command file is not retried forever
        store_status("result", "error: " .. tostring(err))
    end
    last_command_key = last_command_key + 1

    save_world_state()
    store_status("last_processed", last_command_key - 1)
    print("World state saved after command.")
end

-- At the start of each level (maps included), schedule a world state dump.
table.insert(mod_hook_functions["level_start"], function()
    load_dump_pending = true
    load_dump_since = nil

    -- A new level has not been won yet (keep the flag when returning to the map after a win)
    if MF_read("level", "general", "name") ~= "map" then
        store_status("level_won", "false")
    end

end)

-- This function runs on every game frame.
table.insert(mod_hook_functions["always"], function(extra)
    local current_time = extra[1]

    -- The settings file may hold stale values from an earlier session
    if not session_synced then
        session_synced = true
        -- Resume after the last file an earlier session ran, so its files are not replayed but files
        -- written while the game was starting still run; cap at the highest existing file in case commands/ was emptied
        local highest = -1
        for _, file in ipairs(MF_filelist(COMMANDS_DIR, "*.lua")) do
            local n = tonumber(string.match(file, "^(%d+)%.lua$"))
            if n ~= nil and n > highest then
                highest = n
            end
        end
        last_command_key = math.min((tonumber(read_status("last_processed")) or -1) + 1, highest + 1)
        store_status("last_processed", last_command_key - 1)
        -- Keep counting from the stored value so a waiting client always sees it change
        load_count = tonumber(read_status("loads")) or 0
    end

    if load_dump_pending then
        load_dump_since = load_dump_since or current_time
        if current_time - load_dump_since > load_dump_delay then
            load_dump_pending = false
            save_world_state()
            load_count = load_count + 1
            store_status("loads", load_count)
            print("World state saved.")
        end
    end

    if current_time - command_check_time > command_check_interval then
        command_check_time = current_time
        check_and_execute_command_file()
    end
end)

table.insert(mod_hook_functions["level_win"], function()
    print("!!! LEVEL WON !!!")
    if MF_read("level", "general", "name") ~= "map" then
        store_status("level_won", "true")
    end
end)
