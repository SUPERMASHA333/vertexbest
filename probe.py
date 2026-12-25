"""Minimal CS:GO GOTV recording probe; uses only the Python standard library."""

import argparse
import json
import math
import re
import struct
import sys
from pathlib import Path


IDENTIFIER = re.compile(r"[A-Za-z0-9_]+\Z")
HEADER = struct.Struct("<8sii260s260s260s260sfiii")


def identifier(value):
    if not IDENTIFIER.fullmatch(value):
        raise argparse.ArgumentTypeError("use only ASCII letters, digits and underscores")
    return value


def write_new_or_identical(path, content):
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise FileExistsError(f"Refusing to replace existing file: {path}")
    else:
        path.write_text(content, encoding="utf-8")


def prepare(args):
    csgo = args.csgo_dir.expanduser().resolve()
    if csgo.name.lower() != "csgo" or not csgo.is_dir():
        raise ValueError(f"Expected an installed CS:GO csgo directory: {csgo}")
    cfg = csgo / "cfg"
    if not cfg.is_dir():
        raise ValueError(f"Missing CS:GO cfg directory: {cfg}")
    project = args.project.expanduser().resolve()
    if project == csgo / f"{args.demo}.dem":
        raise ValueError("Project must be separate from the demo")
    reserved = {cfg / f"vertexbest_probe_{stage}.cfg" for stage in ("setup", "record", "stop")}
    if project in reserved:
        raise ValueError(f"Project path conflicts with probe config: {project}")
    files = {
        cfg / "vertexbest_probe_setup.cfg": "tv_enable 1\ntv_autorecord 0\nbot_quota 0\nbot_join_after_player 0\nmp_autoteambalance 0\nmp_limitteams 0\n",
        cfg / "vertexbest_probe_record.cfg": f"bot_kick\nbot_add_t\nbot_add_ct\ntv_record {args.demo}\n",
        cfg / "vertexbest_probe_stop.cfg": "tv_stoprecord\n",
        project: json.dumps({"schema_version": 1, "map": args.map, "demo": args.demo,
                             "game_dir": str(csgo)}, indent=2) + "\n",
    }
    for path, content in files.items():
        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise FileExistsError(f"Refusing to replace existing file: {path}")
    for path, content in files.items():
        write_new_or_identical(path, content)
    print(f"Project: {project}\nDemo destination: {csgo / (args.demo + '.dem')}")
    print("In the ORIGINAL CS:GO client console (not CS2), in this order:")
    print("  exec vertexbest_probe_setup")
    print(f"  map {args.map}                 // tv_enable must precede map load")
    print("  join a team, then: exec vertexbest_probe_record")
    print("  move and shoot, then: exec vertexbest_probe_stop")
    print(f"  playdemo {args.demo}            // verify POV for player and bots in UI")
    print(f"Then run: python probe.py verify --project \"{project}\"")


def decode_field(raw):
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def verify(args):
    project = json.loads(args.project.expanduser().read_text(encoding="utf-8"))
    if project.get("schema_version") != 1:
        raise ValueError("Unsupported project schema")
    demo = identifier(project["demo"])
    expected_map = identifier(project["map"])
    path = Path(project["game_dir"]) / f"{demo}.dem"
    with path.open("rb") as f:
        data = f.read(HEADER.size)
    if len(data) != HEADER.size:
        raise ValueError(f"Truncated demo header: {path}")
    magic, demo_protocol, network_protocol, server, client, map_name, game, seconds, ticks, frames, signon = HEADER.unpack(data)
    if magic != b"HL2DEMO\0":
        raise ValueError(f"Not a Source 1 demo: {path}")
    if ticks <= 0 or frames <= 0 or not math.isfinite(seconds) or seconds <= 0 or signon <= 0:
        raise ValueError(f"Demo has incomplete/invalid playback metadata: {path}")
    if decode_field(map_name) != expected_map or decode_field(game) != "csgo":
        raise ValueError(f"Demo does not match project (map/game): {path}")
    print(json.dumps({"file": str(path), "bytes": path.stat().st_size,
                      "map": decode_field(map_name), "game": decode_field(game),
                      "server": decode_field(server), "client": decode_field(client),
                      "demo_protocol": demo_protocol, "network_protocol": network_protocol,
                      "seconds": seconds, "ticks": ticks, "frames": frames}, indent=2))
    print("Header valid. GOTV mode, player/bot POV, and playback still require in-game verification.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare", help="Install namespaced console configs and create a separate scene project")
    setup.add_argument("--csgo-dir", type=Path, required=True, help="Path to legacy game's csgo/ directory")
    setup.add_argument("--project", type=Path, required=True, help="Path for project JSON, separate from .dem")
    setup.add_argument("--map", type=identifier, default="de_dust2")
    setup.add_argument("--demo", type=identifier, default="vertexbest_probe")
    setup.set_defaults(action=prepare)
    check = commands.add_parser("verify", help="Validate the generated .dem Source 1 header")
    check.add_argument("--project", type=Path, required=True)
    check.set_defaults(action=verify)
    args = parser.parse_args(argv)
    try:
        args.action(args)
    except (OSError, ValueError, KeyError, struct.error) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
