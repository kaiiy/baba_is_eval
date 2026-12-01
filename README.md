# Baba Is Eval

https://github.com/user-attachments/assets/cb6d0d49-b583-46a2-b262-1cf38279a531

We evaluate language models' meta-level reasoning in an interactive setting, like the upcoming ARC-AGI-3, except we use the brilliant puzzle game "Baba Is You". In short, the player manipulates the game rules by pushing word blocks around to form or destroy rules. We provide an MCP server to interact with the game in text format. The project is currently an alpha and not stable. Contributions are welcome, and brave devs with model credits to spare are invited to give it a try.

## Setup 🔩

- Buy "Baba Is You" somewhere, like on Steam: https://store.steampowered.com/app/736260/Baba_Is_You
- Clone this repo in the `Data` folder
   - macOS + Steam: `/Users/[username]/Library/Application Support/Steam/steamapps/common/Baba Is You/Baba Is You.app/Contents/Resources/Data`
   - Windows + Steam (?): `C:\Program Files (x86)\Steam\steamapps\common\Baba Is You\Data`
- Install prerequisites (or use `uv`)
```bash
pip install "mcp[cli]<2" pyautogui
```
- Run the setup script from the `Data` folder (after inspecting its contents). Run it again whenever `io.lua` changes, then restart the game, since mods are only loaded at startup
```bash
./baba_is_eval/setup.sh
```
- Open the game, preferably in a command line
   - macOS + Steam: `/Users/[username]/Library/Application Support/Steam/steamapps/common/Baba Is You/Baba Is You.app/Contents/MacOS/Chowdren`
- Start the MCP Server
```bash
mcp dev baba_is_eval/game_mcp.py
```

On top of this MCP client agnostic setup, you can use a client like Claude Desktop to have a model interact with the server and play the game. The model needs no screen access: everything, including getting past the title screen, goes through the tools below.

### Available MCP Tools

The server provides these tools for interacting with the game:

- **`continue_game()`** - Leave the title screen and continue the saved game (call once after starting the game)
- **`get_game_state()`** - Get where you are, whether the level is won, the open levels when on a map, and the board as a matrix
- **`enter_level(level: str)`** - Enter an open level on the current map, by number (e.g. "0", "1"), name or file as listed by `get_game_state`
- **`execute_commands(commands: str)`** - Execute commands (e.g. "right,up,down"; also "idle" and "undo")
- **`undo_multiple(n: int)`** - Undo the last n moves
- **`restart_level()`** - Restart the current level
- **`leave_level()`** - Exit the current level back to its map
- **`game_rules(topic: str)`** - Get help on game rules
- **`open_pause_menu()`** - Open the pause menu while playing

Menus and the level editor:

- **`get_menu()`** - Get the current menu, its keyboard buttons, mouse-only buttons, disabled buttons and button labels (skips the splash screen if needed)
- **`press_menu_button(button: str)`** - Press a keyboard button of the current menu by name (e.g. `editor`, `editor_start_level`, `newlevel`)
- **`click_button(button: str, right_click: bool)`** - Click a mouse-only button, e.g. an object of the palette, `add`/`remove`, a tool (`tool_fillrectangle`, ...), a sprite or `y+`
- **`press_key(key: str)`** - Press a key or shortcut, e.g. `tab` (object palette), `f1` (level settings), `escape`, `ctrl+z`, `ctrl+s`
- **`type_text(text: str)`** - Type into an open text dialog, such as a new level's name
- **`pick_colour(x: int, y: int)`** - Pick a colour in an open colour picker
- **`editor_place(object_name: str, x: int, y: int, direction: str, layer: int)`** - Place an object of the level's palette (`baba`, `text_is`, ...) or, on a map, `level`, `path` or `specialobject`; placing one of those onto the same kind opens its setup menu
- **`editor_click(x: int, y: int, to_x: int, to_y: int, right_click: bool)`** - Click or drag on level cells with the selected tool and object (lines, rectangles, fill, selection)
- **`editor_erase(x: int, y: int)`** - Remove the objects at a position
- **`editor_save()`** - Save the level being edited
- **`editor_test()`** - Play-test the level; play it with `execute_commands`

A new level is made with `get_menu` → `press_menu_button("editor")` → `press_menu_button("editor_start_level")` → `press_menu_button("newlevel")` → `type_text("my level")` → `press_menu_button("no")` (no theme), then `editor_place`, `editor_save` and `editor_test`.

The game state is returned like this (a level shows `Level won: yes/no`, a map lists its open levels):
```
Location: baba is you (0level)
Level won: no

y/x |  1  |  2  |  3  |  4  |  5  
----+-----+-----+-----+-----+-----
1   |     |     |     |     |     
2   |     | baba|     |     |     
3   |     |     | flag|     |     
4   |     |     |     |     |     
5   |     |     |     |     |     
```

Level packs (`editor_start_world`) need "Enable extended features" in the editor settings, as in the game itself. Uploading levels is reachable but untested, since it publishes online.

Menu buttons and text dialogs are handled by the game engine, not Lua, so those tools move the menu cursor from Lua and then send a key press. The game ignores mouse events sent to its process, so `click_button`, `pick_colour` and `editor_click` (macOS only) move the real mouse pointer over the game window for a moment and put it back. On macOS keys are posted to the game process only (after bringing it to the front, since the game reads keys and runs menus only while active), so other apps never receive them. On other platforms pyautogui is used and the game window must have focus.

The board and status values (menu, last command result, level won) are written to a `[baba_is_eval]` section of the game's settings file, the only game storage that is also writable on menus. Outside macOS, set `BABA_SETTINGS_PATH` to the game's `SettingsC.txt`.

## Roadmap 🛣️

Contributions welcome! Goals listed in order of pressingness.

- [x] Reading and writing using modded Lua
- [x] MCP integration
- [ ] Acceptable game I/O reliability
- [ ] Complete MCP control over game functionality
- [ ] Automated evaluation logs
- [ ] More efficient scaffolding
- [ ] Menu navigation beyond the first 8 levels, to arbitrary levels
- [ ] Good latency
- [ ] Parallel execution
- [ ] Support for community levels


## Inner Workings ⚰️

This works in the dumbest way possible; we reverse engineer the exposed Lua functions, use the mod functionality to read the game state, and write to one of the game state config files using mod hooks, which is then read in by the MCP server. For move, undo, entering and leaving levels, we write Lua files to `commands/` from the MCP server to be read in, if detected, in the `always` mod hook; levels are entered and left with the game's own mod functions `leveltransition_sublevel` and `leveltransition_leave`. Perhaps this dooms the project to be brittle and slow forever, but perhaps there is some better way. 


## Credits
Baba is You was created by Hempuli. It is a lovely game, go play it yourself!
