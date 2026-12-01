from mcp.server.fastmcp import FastMCP
import os
import configparser
import subprocess
import sys
import time
import json

# abspath keeps the path a symlinked checkout was opened through, so ".." still means the game's Data folder
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# io.lua writes the board and status values to the game's settings file, the only storage that also works on menus.
# ponytail: only the macOS location is known; set BABA_SETTINGS_PATH elsewhere
SETTINGS_PATH = os.environ.get(
    "BABA_SETTINGS_PATH", os.path.expanduser("~/Library/Application Support/Baba_Is_You/SettingsC.txt")
)
COMMANDS_DIR = os.path.join(BASE_DIR, "commands")
HELP_RULES_PATH = os.path.join(BASE_DIR, "help_rules.json")

# Movement commands understood by the game's command() function, plus undo
COMMAND_LIST = ["right", "up", "left", "down", "idle", "undo"]

# macOS virtual key codes for keys sent to menus and dialogs
MAC_KEY_CODES = {
    "space": 49, "return": 36, "escape": 53, "tab": 48, "backspace": 51, "delete": 117,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
    "n": 45, "m": 46,
}
# Modifier name -> (key code, Quartz event flag)
MAC_MODIFIERS = {"ctrl": (59, 0x40000), "shift": (56, 0x20000), "alt": (58, 0x80000), "cmd": (55, 0x100000)}

DIRECTIONS = {"right": 0, "up": 1, "left": 2, "down": 3}


def log(message):
    # stdout carries the MCP protocol, so diagnostics go to stderr
    print(message, file=sys.stderr)


def read_ini(path):
    config = configparser.ConfigParser(interpolation=None, strict=False)
    config.read(path, encoding="utf-8")
    return config


def read_status(key, default=""):
    return read_ini(SETTINGS_PATH).get("baba_is_eval", key, fallback=default)


def lua_string(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def get_next_command_file():
    os.makedirs(COMMANDS_DIR, exist_ok=True)
    # Same rule as io.lua: the next number is one past the highest existing file
    numbers = [int(name[:-4]) for name in os.listdir(COMMANDS_DIR) if name.endswith(".lua") and name[:-4].isdigit()]
    return os.path.join(COMMANDS_DIR, f"{max(numbers, default=-1) + 1}.lua")


def run_lua(lines, max_wait_time=10, activate=False):
    """Write Lua lines as the next command file, wait for io.lua to run it, and return its result message.
    activate: bring the game to the front first; menus and the editor pause while the game is in the background."""
    if activate:
        activate_game()
    command_file = get_next_command_file()
    number = int(os.path.basename(command_file).split(".")[0])
    with open(command_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    log(f"Wrote {command_file}")

    deadline = time.time() + max_wait_time
    while time.time() < deadline:
        try:
            if int(read_status("last_processed", "-1")) >= number:
                return read_status("result", "ok")
        except ValueError:
            pass  # file is being rewritten by the game
        time.sleep(0.1)
    return "error: the game did not run the command in time (is it running, past the title screen, with io.lua installed?)"


def wait_for_load(old_loads, max_wait_time=10):
    """Wait until io.lua reports that a level or map finished loading (transitions take a few seconds)."""
    deadline = time.time() + max_wait_time
    while time.time() < deadline:
        if read_status("loads") != old_loads:
            return True
        time.sleep(0.2)
    return False


def game_pid():
    result = subprocess.run(["pgrep", "-x", "Chowdren"], capture_output=True, text=True)
    pids = result.stdout.split()
    return int(pids[0]) if pids else None


def activate_game():
    """Bring the game to the front: it only reads keys, and only runs menus, while it is the active app."""
    pid = game_pid()
    if pid is None:
        raise RuntimeError("game process (Chowdren) not found")
    if sys.platform == "darwin":
        result = subprocess.run(
            ["osascript", "-e", f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true'],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"could not bring the game to the front (Accessibility permission?): {result.stderr.strip()}")
        time.sleep(0.3)
    return pid


def post_game_key(pid, keycode, char=None, modifiers=(), hold=0.08):
    import Quartz  # installed with pyautogui on macOS

    def post(code, down, flags):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(event, flags)
        if char is not None and code == keycode:
            Quartz.CGEventKeyboardSetUnicodeString(event, len(char.encode("utf-16-le")) // 2, char)
        Quartz.CGEventPostToPid(pid, event)
        time.sleep(hold)  # hold long enough for the game to see the key on a frame

    flags = 0
    for name in modifiers:
        flags |= MAC_MODIFIERS[name][1]
        post(MAC_MODIFIERS[name][0], True, flags)
    post(keycode, True, flags)
    post(keycode, False, flags)
    for name in reversed(modifiers):
        flags &= ~MAC_MODIFIERS[name][1]
        post(MAC_MODIFIERS[name][0], False, flags)
    time.sleep(0.05)


def press_game_key(key):
    """Send a key press such as "space", "tab" or "ctrl+z" to the game only, never to whatever app is in front."""
    *modifiers, name = key.lower().split("+")
    if name not in MAC_KEY_CODES or any(m not in MAC_MODIFIERS for m in modifiers):
        raise ValueError(f"unknown key '{key}'; keys: {', '.join(MAC_KEY_CODES)}; modifiers: {', '.join(MAC_MODIFIERS)}")
    pid = activate_game()
    if sys.platform == "darwin":
        post_game_key(pid, MAC_KEY_CODES[name], modifiers=modifiers)
    else:
        # ponytail: other platforms still rely on the game window having focus
        import pyautogui

        pyautogui.hotkey(*modifiers, name)


def type_game_text(text):
    """Replace the text of the game's text input dialog (it starts with the current name), then confirm with Return."""
    pid = activate_game()
    if sys.platform == "darwin":
        # ponytail: names are short, so 40 backspaces clear any prefilled text
        for _ in range(40):
            post_game_key(pid, MAC_KEY_CODES["backspace"], hold=0.03)
        for char in text:
            post_game_key(pid, 0, char)
        time.sleep(0.5)  # a Return right after the last letter is sometimes dropped
        post_game_key(pid, MAC_KEY_CODES["return"])
    else:
        import pyautogui

        pyautogui.press("backspace", presses=40)
        pyautogui.write(text)
        pyautogui.press("enter")


def click_game(x, y, screen_w, screen_h, x2=None, y2=None, right=False):
    """Click at game screen pixel x,y, or drag from there to x2,y2. The game ignores mouse events posted to its
    process, so this moves the real pointer over the (frontmost) game window, clicks and puts the pointer back."""
    if sys.platform != "darwin":
        raise RuntimeError("mouse clicks are only supported on macOS")
    import Quartz

    pid = activate_game()
    windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    bounds = next((w["kCGWindowBounds"] for w in windows
                   if w["kCGWindowOwnerPID"] == pid and w["kCGWindowLayer"] == 0 and w["kCGWindowBounds"]["Width"] > 0), None)
    if bounds is None:
        raise RuntimeError("game window not found on screen")
    # The game scales its screen to the window width; the rest of the height is the title bar
    scale = bounds["Width"] / screen_w
    top = bounds["Y"] + bounds["Height"] - screen_h * scale
    point = (bounds["X"] + x * scale, top + y * scale)
    end = point if x2 is None else (bounds["X"] + x2 * scale, top + y2 * scale)

    if right:
        down, drag, up = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseDragged, Quartz.kCGEventRightMouseUp
        button = Quartz.kCGMouseButtonRight
    else:
        down, drag, up = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseDragged, Quartz.kCGEventLeftMouseUp
        button = Quartz.kCGMouseButtonLeft
    old = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    events = [(Quartz.kCGEventMouseMoved, point), (down, point)]
    if end != point:
        events += [(drag, (point[0] + (end[0] - point[0]) * i / 4, point[1] + (end[1] - point[1]) * i / 4)) for i in (1, 2, 3, 4)]
    events += [(up, end), (Quartz.kCGEventMouseMoved, old)]
    for kind, location in events:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, kind, location, button))
        time.sleep(0.15)


def click_position(lua_call, right=False):
    """Ask io.lua for a screen position ("x,y,screen_w,screen_h") and click there."""
    result = run_lua([lua_call], activate=True)
    if result.startswith("error"):
        return result
    click_game(*(float(v) for v in result.split(",")), right=right)
    time.sleep(1)
    run_lua(['eval_result("ok")'], activate=True)
    return None


# Create an MCP server
mcp = FastMCP("Baba is Eval")


def read_world_state():
    # Each unit is separated by '€', each field by '|'
    units = [unit.split("|") for unit in read_status("state").split("€") if unit]
    parsed_units = [
        {"UNITNAME": unit[1], "XPOS": int(unit[3]), "YPOS": int(unit[4]), "ZLAYER": int(unit[7])}
        for unit in units
        if len(unit) >= 21
    ]

    room_size = None
    try:
        width, height = read_status("room_size").split("|")
        room_size = (int(width), int(height))
    except ValueError:
        pass

    levels = []
    for entry in read_status("levels").split("€"):
        parts = entry.split("|")
        if len(parts) == 7:
            file, name, lnum, ltype, completed, x, y = parts
            levels.append({"file": file, "name": name, "number": lnum if ltype == "0" else "",
                           "cleared": completed == "3", "x": x, "y": y})

    return parsed_units, room_size, levels


def render_grid(units, room_size):
    if room_size is not None:
        min_x, min_y = 1, 1  # Trim one space from each edge
        max_x, max_y = room_size[0] - 2, room_size[1] - 2
    else:
        if not units:
            return "No units found and no room size available."
        min_x = min(u["XPOS"] for u in units) + 1
        max_x = max(u["XPOS"] for u in units) - 1
        min_y = min(u["YPOS"] for u in units) + 1
        max_y = max(u["YPOS"] for u in units) - 1

    # (x, y) -> names sorted by z-layer, stacked objects shown as z1<z2<z99
    pos_map = {}
    for u in units:
        pos_map.setdefault((u["XPOS"], u["YPOS"]), []).append((u["ZLAYER"], u["UNITNAME"]))

    def cell(x, y):
        return "<".join(name for z, name in sorted(pos_map.get((x, y), [])))

    first_col_width = max(len("y/x"), len(str(max_y)))
    col_widths = {x: max([5] + [len(cell(x, y)) for y in range(min_y, max_y + 1)]) for x in range(min_x, max_x + 1)}

    lines = [" | ".join(["y/x".ljust(first_col_width)] + [f"{x}".center(col_widths[x]) for x in range(min_x, max_x + 1)])]
    lines.append("-" * first_col_width + "-+-" + "-+-".join("-" * col_widths[x] for x in range(min_x, max_x + 1)))
    for y in range(min_y, max_y + 1):
        row = [f"{y}".ljust(first_col_width)] + [cell(x, y).ljust(col_widths[x]) for x in range(min_x, max_x + 1)]
        lines.append(" | ".join(row))
    return "\n".join(lines)


@mcp.tool()
def game_rules(topic: str = "basic") -> str:
    """Get help on Baba Is You game rules. Use 'basic' for general rules, or specify a word like 'stop' for specific rule explanations."""
    try:
        # Read the help rules from JSON file
        with open(HELP_RULES_PATH, "r", encoding="utf-8") as f:
            rules_data = json.load(f)

        # Get the requested topic (default to basic if not found)
        topic_key = topic.lower()
        if topic_key not in rules_data:
            available_topics = ", ".join(rules_data.keys())
            return f"Unknown topic '{topic}'. Available topics are: {available_topics}"

        rule_info = rules_data[topic_key]
        return f"{rule_info['title']}\n\n{rule_info['content']}"

    except FileNotFoundError:
        return f"Help rules file not found at {HELP_RULES_PATH}"
    except json.JSONDecodeError:
        return "Error reading help rules file: invalid JSON format"
    except Exception as e:
        return f"Error reading help rules: {str(e)}"


@mcp.tool()
def continue_game() -> str:
    """Leave the title screen and continue the saved game, which opens the world map. Use this once after the game starts."""
    try:
        result = skip_splash()
        if result.startswith("error"):
            return result
        if read_status("menu") != "main":
            return "error: not on the title menu.\n\n" + menu_text()
        old_loads = read_status("loads")
        result = run_lua(['eval_select_button("continue")'], activate=True)
        if result.startswith("error"):
            return result
        press_game_key("space")
        if not wait_for_load(old_loads):
            return "error: the map did not load in time."
        return "Continued the game.\n\n" + game_state_text()
    except Exception as e:
        return f"Error continuing the game: {str(e)}"


@mcp.tool()
def enter_level(level: str) -> str:
    """Enter an open level on the current map, by its number (e.g. '1'), its name or its file name as listed by get_game_state."""
    try:
        old_loads = read_status("loads")
        result = run_lua([f"eval_enter_level({lua_string(level.strip())})"])
        if result.startswith("error"):
            return result
        if not wait_for_load(old_loads):
            return "error: the level did not load in time."
        return f"Entered level {level}.\n\n" + game_state_text()
    except Exception as e:
        return f"Error entering level: {str(e)}"


@mcp.tool()
def get_game_state() -> str:
    """Shows where you are, whether the level is won, the open levels when on a map, and the board as a matrix.
    Each cell shows the entity names in it, stacked by z-layer as z1<z2."""
    # Have the game write a fresh dump first: maps update cleared/unlocked levels after they load
    result = run_lua(['eval_result("ok")'])
    if result.startswith("error"):
        return result
    return game_state_text()


def game_state_text():
    try:
        if read_status("menu") not in ("ingame", "editor"):
            return "Not in a level or the level editor.\n\n" + menu_text()
        units, room_size, levels = read_world_state()
        name = read_status("level_name") or "unknown"
        lines = [f"Location: {name} ({read_status('level') or '?'})"]
        if read_status("menu") == "editor":
            # An unsaved level has no name yet
            lines = [f"Level editor: {read_status('level') or '?'} (place with editor_place, then editor_save / editor_test)",
                     f"Palette: {read_status('palette').replace(',', ', ')}"]
        elif name == "map" or levels:
            lines.append("Open levels on this map (use enter_level):")
            for lv in levels:
                label = f"{lv['number']} " if lv["number"] else ""
                status = "cleared" if lv["cleared"] else "not cleared"
                lines.append(f"- {label}'{lv['name']}' file={lv['file']} at x={lv['x']} y={lv['y']}, {status}")
        else:
            lines.append(f"Level won: {'yes' if read_status('level_won') == 'true' else 'no'}")
        return "\n".join(lines) + "\n\n" + render_grid(units, room_size)
    except Exception as e:
        return f"Error: {str(e)}"


@mcp.tool()
def execute_commands(commands: str) -> str:
    """Execute a sequence of commands.
    Commands should be a comma-separated list of command names (e.g. 'right,up,down').
    'idle' waits one turn and 'undo' undoes one turn."""
    try:
        command_list = [cmd.strip() for cmd in commands.split(",")]
        for cmd in command_list:
            if cmd not in COMMAND_LIST:
                return f"Invalid command: {cmd}. Valid commands are: {', '.join(COMMAND_LIST)}"
        if require_playing():
            return require_playing()

        result = run_lua(["undo()" if cmd == "undo" else f'command("{cmd}",1)' for cmd in command_list])
        if result.startswith("error"):
            return result

        if read_status("level_won") == "true":
            return "Level won! You can now enter another level to earn more points.\n\n" + game_state_text()
        return "Commands executed successfully. You have not yet won the level, please continue.\n\n" + game_state_text()
    except Exception as e:
        return f"Error executing commands: {str(e)}"


@mcp.tool()
def undo_multiple(n: int) -> str:
    """Undo the last n moves."""
    if n <= 0:
        return "Number of undos must be positive"
    if require_playing():
        return require_playing()
    result = run_lua(["undo()"] * n)
    if result.startswith("error"):
        return result
    return game_state_text()


@mcp.tool()
def restart_level() -> str:
    """Restarts the current level."""
    if require_playing():
        return require_playing()
    result = run_lua(['command("restart_instant",1)'])
    if result.startswith("error"):
        return result
    return "Restarted the current level.\n\n" + game_state_text()


@mcp.tool()
def leave_level() -> str:
    """Exits the current level and returns to its map."""
    try:
        old_loads = read_status("loads")
        result = run_lua(["eval_leave_level()"])
        if result.startswith("error"):
            return result
        if not wait_for_load(old_loads):
            return "error: the map did not load in time."
        return "Left the level.\n\n" + game_state_text()
    except Exception as e:
        return f"Error leaving level: {str(e)}"


def skip_splash(max_wait_time=15):
    """Refresh the menu status; on the splash screen (no menu), press Space until the title menu shows."""
    deadline = time.time() + max_wait_time
    while True:
        result = run_lua(['eval_result("ok")'], activate=True)
        if result.startswith("error") or read_status("menu") != "":
            return result
        if time.time() > deadline:
            return "error: still on the splash screen."
        press_game_key("space")  # ignored until the splash screen accepts input
        time.sleep(2)


def require_playing():
    if read_status("menu") != "ingame":
        return "error: not playing a level.\n\n" + menu_text()
    return None


def menu_text():
    buttons = read_status("buttons")
    keyboard = set(buttons.split("|"))
    clickable = [b for b in read_status("clickable").split("|") if b and b not in keyboard]
    return (
        f"Menu: {read_status('menu') or '?'}\n"
        f"Buttons: {buttons.replace('|', ', ') if buttons else '(none: not a keyboard menu)'}\n"
        + (f"Mouse-only buttons (click_button): {', '.join(clickable)}\n" if clickable else "")
        + (f"Disabled: {read_status('disabled').replace('|', ', ')}\n" if read_status("disabled") else "")
        + (f"Button labels: {read_status('labels').replace('|', ', ')}\n" if read_status("labels") else "")
        + (f"Palette: {read_status('palette').replace(',', ', ')}\n" if read_status("menu") in ("currobjlist", "objlist") else "")
        + f"World: {read_status('world') or '(none)'}"
    )


@mcp.tool()
def get_menu() -> str:
    """Shows the current menu and the names of its buttons (for press_menu_button).
    'main' is the title menu, 'ingame' is gameplay, 'editor' is the level editor view."""
    result = skip_splash()
    if result.startswith("error"):
        return result
    return menu_text()


@mcp.tool()
def press_menu_button(button: str) -> str:
    """Press a button of the current menu by name, as listed by get_menu (e.g. 'editor' on the title menu)."""
    try:
        result = run_lua([f"eval_select_button({lua_string(button.strip())})"], activate=True)
        if result.startswith("error"):
            return result
        press_game_key("space")
        time.sleep(2)  # menu transitions
        run_lua(['eval_result("ok")'], activate=True)
        return f"Pressed {button}.\n\n" + menu_text()
    except Exception as e:
        return f"Error pressing menu button: {str(e)}"


@mcp.tool()
def open_pause_menu() -> str:
    """Open the pause menu while playing (also while play-testing in the editor). Its 'return' button leaves an editor test."""
    try:
        if read_status("menu") != "ingame":
            return "error: not playing a level.\n\n" + menu_text()
        press_game_key("escape")
        time.sleep(1)
        return get_menu()
    except Exception as e:
        return f"Error opening the pause menu: {str(e)}"


@mcp.tool()
def press_key(key: str) -> str:
    """Press a key in the game, for shortcuts that have no menu button, e.g. in the level editor: 'tab' (object palette),
    'escape' (level menu), 'f1' (level settings), 'r' (add object), 'ctrl+z' (undo), 'backspace' (back to the level list).
    Modifiers: ctrl, shift, alt, cmd. Use execute_commands to move while playing."""
    try:
        press_game_key(key)
        time.sleep(1)
        run_lua(['eval_result("ok")'], activate=True)
        return f"Pressed {key}.\n\n" + menu_text()
    except Exception as e:
        return f"Error pressing key: {str(e)}"


@mcp.tool()
def click_button(button: str, right_click: bool = False) -> str:
    """Click a mouse-only button listed by get_menu, e.g. 'add', 'remove' or 'editobject' in the object palette, or an
    object of the palette by its name ('baba'). In the palette a right click on an object edits it; to remove one, click
    'remove' and then the object. Moves the real mouse pointer briefly."""
    try:
        error = click_position(f"eval_button_pos({lua_string(button.strip())})", right_click)
        return error or f"Clicked {button}.\n\n" + menu_text()
    except Exception as e:
        return f"Error clicking: {str(e)}"


@mcp.tool()
def pick_colour(x: int, y: int) -> str:
    """Pick a colour in an open colour picker (e.g. after 'colour' in the object editor): x 0-6, y 0-4 in the palette grid."""
    try:
        error = click_position(f"eval_colour_pos({int(x)}, {int(y)})")
        return error or f"Picked colour {x},{y}.\n\n" + menu_text()
    except Exception as e:
        return f"Error picking colour: {str(e)}"


@mcp.tool()
def type_text(text: str) -> str:
    """Type text into an open text dialog (menu 'name', e.g. a new level's name) and confirm it."""
    try:
        if read_status("menu") != "name":
            return "error: no text dialog is open."
        type_game_text(text)
        time.sleep(2)
        run_lua(['eval_result("ok")'], activate=True)
        return f"Typed {text!r}.\n\n" + menu_text()
    except Exception as e:
        return f"Error typing text: {str(e)}"


@mcp.tool()
def editor_place(object_name: str, x: int, y: int, direction: str = "right", layer: int = 1) -> str:
    """Level editor: place an object at x,y. Objects are named like 'baba' or 'flag'; words are 'text_baba', 'text_is', 'text_you', 'text_win'.
    Only objects in the level's palette can be placed; add more with press_key('tab'), press_key('f4') and type_text('rock keke').
    On a level pack map, 'level', 'path' and 'specialobject' place a level icon, path or special object and open its setup menu.
    direction: right, up, left or down. layer: 1, 2 or 3."""
    if direction not in DIRECTIONS:
        return f"error: direction must be one of {', '.join(DIRECTIONS)}"
    if layer not in (1, 2, 3):
        return "error: layer must be 1, 2 or 3"
    result = run_lua([f"eval_place({lua_string(object_name.strip())}, {int(x)}, {int(y)}, {DIRECTIONS[direction]}, {layer - 1})"], activate=True)
    if result.startswith("error"):
        return result
    return result + "\n\n" + game_state_text()


@mcp.tool()
def editor_erase(x: int, y: int) -> str:
    """Level editor: remove every object at x,y."""
    result = run_lua([f"eval_erase({int(x)}, {int(y)})"], activate=True)
    if result.startswith("error"):
        return result
    return result + "\n\n" + game_state_text()


@mcp.tool()
def editor_click(x: int, y: int, to_x: int = 0, to_y: int = 0, right_click: bool = False) -> str:
    """Level editor: click cell x,y with the mouse, or drag to to_x,to_y, using the tool selected with click_button
    (tool_normal, tool_line, tool_rectangle, tool_fillrectangle, tool_select, tool_fill, tool_erase) and the object
    selected in the palette. A right click copies the object there as the selected one (an empty cell selects
    nothing, which erases when placed); with tool_select a right click removes the selection.
    Moves the real mouse pointer briefly."""
    try:
        cells = f"{int(x)}, {int(y)}" + (f", {int(to_x)}, {int(to_y)}" if to_x or to_y else "")
        error = click_position(f"eval_cell_pos({cells})", right_click)
        return error or "Clicked.\n\n" + (game_state_text() if read_status("menu") == "editor" else menu_text())
    except Exception as e:
        return f"Error clicking: {str(e)}"


def editor_quick_menu_button(button):
    result = run_lua(["eval_open_editor_quick_menu()"], activate=True)
    if result.startswith("error"):
        return result
    return run_lua([f"eval_select_button({lua_string(button)})"], activate=True)


@mcp.tool()
def editor_save() -> str:
    """Level editor: save the level being edited."""
    try:
        result = editor_quick_menu_button("save")
        if result.startswith("error"):
            return result
        press_game_key("space")
        time.sleep(1)
        return "Saved the level.\n\n" + get_menu()
    except Exception as e:
        return f"Error saving: {str(e)}"


@mcp.tool()
def editor_test() -> str:
    """Level editor: play-test the level as it is now. Play it with execute_commands; to stop, open_pause_menu then press_menu_button('return')."""
    try:
        old_loads = read_status("loads")
        result = editor_quick_menu_button("test")
        if result.startswith("error"):
            return result
        press_game_key("space")
        if not wait_for_load(old_loads):
            return "error: the test did not start in time.\n\n" + get_menu()
        return "Testing the level.\n\n" + game_state_text()
    except Exception as e:
        return f"Error starting the test: {str(e)}"


if __name__ == "__main__":
    mcp.run()
