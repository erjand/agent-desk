"""Names the games running now, which `agent-desk gpu --exclusive` waits on before it takes its slots.

    python3 gpu_games.py <gpu-games file>

Prints the name of each game that runs, once, sorted, and nothing when none runs. A process counts as a game when:

- nvidia-smi --query-compute-apps lists it on the NVIDIA card under a `steamapps/common/` or `Program Files` path,
  as it lists a Wine or Proton game by its Windows path, such as `C:\\Program Files (x86)\\World of Warcraft\\_retail_\\
  Wow.exe`, unless its name is a launcher's in LAUNCHERS, such as `Battle.net.exe`.
- Its name matches a line of the gpu-games file, which the user edits, whatever it holds. Each line names one game,
  such as `Wow.exe`, in any case. Blank lines and lines that start with `#` are skipped. A process's name is the last
  part of the first word of its command line, or the name the kernel keeps for it.

nvidia-smi runs with a ten-second limit, and a missing, failing, or slow nvidia-smi lists no apps. AGENT_DESK_GPU_GAMES
names a file that stands in for the machine's processes, for tests: each line holds one process's command, such as
`C:\\Program Files (x86)\\World of Warcraft\\_retail_\\Wow.exe`, and a missing file means no processes run.
"""

import os
import subprocess
import sys
from pathlib import Path

# Launchers, stores, and their helpers, which hold the card from a game's folder while no game runs. Lower case.
LAUNCHERS = frozenset({
    "agent.exe", "battle.net.exe", "blizzard battle.net.exe", "blizzardbrowser.exe",
    "steam", "steam.exe", "steamwebhelper", "steamwebhelper.exe", "steamservice.exe",
    "epicgameslauncher.exe", "epicwebhelper.exe",
    "galaxyclient.exe", "galaxyclient helper.exe", "gogalaxy.exe",
    "eadesktop.exe", "eabackgroundservice.exe", "qtwebengineprocess.exe",
    "upc.exe", "ubisoftconnect.exe", "uplaywebcore.exe",
    "launcher.exe", "rockstarservice.exe", "socialclubhelper.exe",
    "crashpad_handler.exe", "cefsharp.browsersubprocess.exe",
})
GAME_FOLDERS = ("/steamapps/common/", "/program files")


def name_of(command):
    """The last part of a path, Windows or Unix."""
    return command.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def in_game_folder(path):
    path = "/" + path.replace("\\", "/").lower()
    return any(folder in path for folder in GAME_FOLDERS)


def gpu_apps():
    """The process paths nvidia-smi lists on the card, or none when it gives no reading."""
    try:
        done = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,process_name", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    apps = []
    for line in done.stdout.splitlines():
        pid, _, path = line.partition(",")
        if pid.strip().isdigit() and path.strip():
            apps.append(path.strip())
    return apps


def process_names():
    """Each process's names, as the sets of its command's last part and the name the kernel keeps for it."""
    stand_in = os.environ.get("AGENT_DESK_GPU_GAMES")
    if stand_in is not None:
        try:
            lines = Path(stand_in).read_text().splitlines()
        except OSError:
            return []
        return [{name_of(line.strip())} for line in lines if line.strip()]
    names = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            command = (proc / "cmdline").read_bytes().split(b"\0", 1)[0].decode(errors="replace")
            comm = (proc / "comm").read_text().strip()
        except OSError:
            continue
        if command:
            names.append({name_of(command), comm})
    return names


def listed(path):
    """The game names in the gpu-games file, in lower case."""
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return set()
    return {line.strip().lower() for line in lines if line.strip() and not line.strip().startswith("#")}


def games(list_path):
    """The names of the games running now."""
    found = set()
    for path in gpu_apps():
        name = name_of(path)
        if in_game_folder(path) and name.lower() not in LAUNCHERS:
            found.add(name)
    wanted = listed(list_path)
    if wanted:
        for names in process_names():
            found.update(name for name in names if name.lower() in wanted)
    return sorted(found)


def gpu_games_main(args):
    if len(args) != 1:
        print("usage: gpu_games.py <gpu-games file>", file=sys.stderr)
        return 2
    for name in games(args[0]):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(gpu_games_main(sys.argv[1:]))
