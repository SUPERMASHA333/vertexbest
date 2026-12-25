# Vertexbest: CS:GO GOTV technical probe

This is **stage 1 only**, not a scene editor or a bot controller. It tests whether the installed **original CS:GO (Source 1)** can record a local human and two bots into a playable GOTV demo. CS2 is not supported. A lost original match cannot be reconstructed; future scenes are staged.

## Prerequisites

- Original CS:GO (Steam's legacy branch), with its `csgo/cfg/` folder and the selected map available in game. Use the same installed build for client and any future server module.
- Python 3.9+ and access to the game's developer console (`-console` launch option).
- A local game on the same machine. No public server or SourceMod/Bot Mimic required.

## Try it

```sh
python probe.py prepare --csgo-dir "/path/to/Counter-Strike Global Offensive/csgo" --project scene.json
```

On Windows, use e.g. `py -3 probe.py prepare --csgo-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\csgo" --project scene.json` if that is your actual install path. This installs three `vertexbest_probe_*.cfg` files in the game's `csgo/cfg` and saves a **separate** `scene.json`; it refuses to overwrite changed files. Optional `--map` and `--demo` accept only letters, numbers and underscores.

Open **original CS:GO** and run the printed commands in its developer console **in order**, one line at a time:

```text
exec vertexbest_probe_setup
map de_dust2
```

`tv_enable 1` must run **before** loading the map. Join a team, then:

```text
exec vertexbest_probe_record
```

This removes default bots, adds one T and one CT bot, and calls `tv_record vertexbest_probe`. Play briefly, then:

```text
exec vertexbest_probe_stop
playdemo vertexbest_probe
```

In demo playback, confirm you can switch between the local player's first-person POV and both bot POVs. In a terminal, check the saved file's Source 1 header and map:

```sh
python probe.py verify --project scene.json
```

The `.dem` resides inside the game's `csgo/` folder. `scene.json` is the independent scene project; this first version contains map/demo metadata, **not yet editable per-tick action tracks**. `verify` does not prove the file is GOTV or that POVs are available: those require the playback test. A header can be valid even when later demo data is corrupted.

## Decision gate for stage 2

Record the installed legacy build, OS, whether `tv_record` starts without `GOTV is not active`, whether playback opens, and which POVs appear. Only after this passes, test a tiny **own** server-side bot-control module against that exact build (MetaMod may load it, but SourceMod and Bot Mimic are not dependencies). If the local listen server or GOTV cannot record all POVs, investigate a local dedicated CS:GO server on the **same PC** before implementing timelines. Do not promise bot determinism, visual skins, or GOTV fidelity until tested.

References: [Valve's CS:GO dedicated server guide](https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive/Dedicated_Servers) and [AdvancedFX local GOTV instructions](https://github.com/advancedfx/advancedfx/wiki/How-to-record-a-GOTV-demo-on-a-local-server).
