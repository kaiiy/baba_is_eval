from mcp.server.fastmcp import FastMCP
import os
import configparser
import subprocess
import sys
import time
import json

# abspath keeps the path a symlinked checkout was opened through, so ".." still means the game's Data folder
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORLDS_DIR = os.path.normpath(os.path.join(BASE_DIR, "..", "Worlds"))
# io.lua writes small status values to the game's settings file, the only storage that also works on menus.
# ponytail: only the macOS location is known; set BABA_SETTINGS_PATH elsewhere
SETTINGS_PATH = os.environ.get(
    "BABA_SETTINGS_PATH", os.path.expanduser("~/Library/Application Support/Baba_Is_You/SettingsC.txt")
)
COMMANDS_DIR = os.path.join(BASE_DIR, "commands")
HELP_RULES_PATH = os.path.join(BASE_DIR, "help_rules.json")

# Movement commands understood by the game's command() function, plus undo
COMMAND_LIST = ["right", "up", "left", "down", "idle", "undo"]

# macOS virtual key codes for keys sent to menus and dialogs
MAC_KEY_CODES = {"space": 49, "return": 36, "escape": 53}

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


def read_config():
    """The board dump lives in the current world's (level pack's) data file."""
    world = read_status("world") or "baba"
    return read_ini(os.path.join(WORLDS_DIR, world, "world_data.txt"))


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


def post_game_key(pid, keycode, char=None):
    import Quartz  # installed with pyautogui on macOS

    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, keycode, down)
        if char is not None:
            Quartz.CGEventKeyboardSetUnicodeString(event, len(char.encode("utf-16-le")) // 2, char)
        Quartz.CGEventPostToPid(pid, event)
        time.sleep(0.08)  # hold long enough for the game to see the key on a frame
    time.sleep(0.05)


def press_game_key(key):
    """Send a key press to the game only, never to whatever app happens to be in front."""
    pid = activate_game()
    if sys.platform == "darwin":
        post_game_key(pid, MAC_KEY_CODES[key])
    else:
        # ponytail: other platforms still rely on the game window having focus
        import pyautogui

        pyautogui.press(key)


def type_game_text(text):
    """Type text into the game's text input dialog, then confirm it with Return."""
    pid = activate_game()
    if sys.platform == "darwin":
        for char in text:
            post_game_key(pid, 0, char)
        post_game_key(pid, MAC_KEY_CODES["return"])
    else:
        import pyautogui

        pyautogui.write(text)
        pyautogui.press("enter")


# Create an MCP server
mcp = FastMCP("Baba is Eval")


def read_world_state():
    config = read_config()

    # Each unit is separated by '€', each field by '|'
    units = [unit.split("|") for unit in config["state"]["state"].split("€") if unit]
    parsed_units = [
        {"UNITNAME": unit[1], "XPOS": int(unit[3]), "YPOS": int(unit[4]), "ZLAYER": int(unit[7])}
        for unit in units
        if len(unit) >= 21
    ]

    room_size = None
    try:
        width, height = config["state"]["room_size"].split("|")
        room_size = (int(width), int(height))
    except (KeyError, ValueError):
        pass

    levels = []
    for entry in config.get("state", "levels", fallback="").split("€"):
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
            lines = [f"Level editor: {read_status('level') or '?'} (place with editor_place, then editor_save / editor_test)"]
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
    return (
        f"Menu: {read_status('menu') or '?'}\n"
        f"Buttons: {buttons.replace(',', ', ') if buttons else '(none: not a keyboard menu)'}\n"
        f"World: {read_status('world') or '(none)'}"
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
def editor_place(object_name: str, x: int, y: int, direction: str = "right") -> str:
    """Level editor: place an object at x,y. Objects are named like 'baba' or 'flag'; words are 'text_baba', 'text_is', 'text_you', 'text_win'.
    direction: right, up, left or down."""
    if direction not in DIRECTIONS:
        return f"error: direction must be one of {', '.join(DIRECTIONS)}"
    result = run_lua([f"eval_place({lua_string(object_name.strip())}, {int(x)}, {int(y)}, {DIRECTIONS[direction]})"], activate=True)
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
