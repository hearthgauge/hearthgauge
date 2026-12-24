# Hearthgauge

A local engine that rebuilds the rules of Dungeons & Dragons Online from the DDO Builder data files, and a set of instructions
that lets **your own Claude Code** use it. You give it your `.DDOBuild` file (saved from DDO Builder) and ask questions in plain
words. Everything runs on your computer. Nothing of your character is sent anywhere except to Claude, as part of your own
conversation.

No Claude Code? The same engine answers on https://hearthgauge.app, with nothing to install and no account.

It answers questions such as:

- What is my sheet (stats, HP, AC, saves, trees, past lives)?
- Is my build legal?
- How strong is it, and how sure are we of that?
- Which of two versions of my build is better?
- How does it level solo, level by level (one player alone on Reaper 1)?
- Which gear would help?
- Can you generate builds for a concept (engine, race, classes, free or paid content)?
- I found a build I like: what does it do and is it valid?

## Two ways to use it

1. **With Claude Code (recommended).** Claude reads `AGENTS.md` and the skill in `.claude/skills/hearthgauge/SKILL.md`,
   runs the commands for you, and explains the results. You only talk.
2. **By hand, in a terminal.** Every question is one command. They are listed in the skill file and below.

## Three-minute start: "give this link to Claude"

1. Install [Claude Code](https://claude.com/claude-code) and [Python 3.11 or newer](https://www.python.org/downloads/)
   (on Windows, tick "Add python.exe to PATH"). Git is optional but makes the download faster.
2. Open a terminal in an empty folder and start Claude Code. Paste this and press Enter:

   > Clone this repository here, run its setup, then wait for my questions: `https://github.com/hearthgauge/hearthgauge`

   Claude clones it, runs `python3 tools/player_setup.py` (on Windows `python tools/player_setup.py`) and reports. The setup takes
   about one minute the first time and about five seconds afterwards.
3. Put your `.DDOBuild` file in the folder (or give its path) and ask, for example: *"Is my build legal, and how strong is it?"*

No file yet? Ask: *"Use the example monk and tell me its sheet."* The setup downloads DDO Builder's own example builds.

What the setup does: checks Python, creates `.venv`, installs `requirements.txt` (OR-Tools, for the gear optimiser), downloads
the data files from the DDO Builder author's repository at the commit pinned in `tools/ddobuilder.sha` (only the parts the engine
reads), builds the cache, and prints one sample report. Each failing step ends with a `Fix:` line. `--check` only reports what
is missing.

## The commands

Run from this folder, with the project's Python (`.venv/bin/python` on macOS and Linux, `.venv\Scripts\python.exe` on Windows).

| Question | Command |
|---|---|
| Sheet | `python -m service sheet FILE.DDOBuild` |
| Legal? | `python -m ddoengine.legal FILE.DDOBuild` |
| How strong, how sure | `python -m service report FILE.DDOBuild` (`--json`, `--html out.html`) |
| Compare | `python -m service compare A.DDOBuild B.DDOBuild` |
| Leveling (one player alone on Reaper 1) | `python -m service levels FILE.DDOBuild` (`--leveling-reaper --reaper-points some` adds Reaper reach per level band) |
| What should I change (gear, every item of the game) | `python -m service upgrades FILE.DDOBuild` (20 seconds to 2 minutes; up to 3 minutes on a busy machine) |
| A whole new gear set | `python -m ddoengine.gearopt FILE.DDOBuild --md out/gear-full.md` (4 to 12 minutes, all cores) |
| Which of my own items is best | `python -m service topgear FILE.DDOBuild --budget quick --owned ITEMS.txt` |
| Add a build you like as a starting point (level 36 only: of the example builds, only the Maetrim monk is level 36) | `python -m ddoengine.catalog --add FILE.DDOBuild`, then `python -m ddoengine.catalog --own` to see what was accepted |
| Generate builds from those | `python -m ddoengine.generate --engine ENGINE --quick --no-gear-search --out out/gen` (ENGINE is the one `--own` shows for your build; measured 2.5 to 3.3 minutes on 3 cores, 4 proposals written as `out/gen/<run>/proposals/*.build.txt`) |

## Reading the numbers

Every figure carries an evidence letter: **E** exact (a rule from the game data or your file), **M** modelled or sourced,
**C** calibrated on a few player reports (with a tolerance), **D** a default guess of the model. A result is as weak as its
weakest letter. The DPS figure is a **relative index with an interval**, never damage per second in the game; two builds whose
intervals overlap are not shown to differ.

## MCP server (optional)

`.mcp.json` declares a local, read-only MCP server named `ddo` (stdio, no network port). It starts with
`python3 tools/player_setup.py mcp`, which runs the project's own Python. A relative command works on macOS and Linux. On
Windows, `python3` is usually missing: edit `.mcp.json` and replace `"python3"` with `"python"` (or `"py"` with args
`["-3", "tools/player_setup.py", "mcp"]`). The server refuses to start when `ANTHROPIC_API_KEY` or other provider variables are set in
the environment, and its generator tool is switched off. Claude Code asks you to approve a project MCP server the first time.
The commands above give the same figures without it.

## What it cannot do

- It does not give real damage per second, real boss times or loot odds. It gives indexes with intervals.
- The data follows DDO Builder's data files, which can lag the game by a few days or weeks on new content
  (`data/DATA-VERSION.json` says which update it matches).
- The legality check covers what DDO Builder's data expresses. DDO Builder stays the final check; the game stays the final test.
- It does not read your character from the game servers, and it does not change your files.
- The model was not fitted on player reports from after Update 81.4: read figures as a comparison between builds.
- Generating builds and the exact gear search take minutes and several processor cores.

## Credits

- **DDO Builder V2** by Maetrim (https://github.com/Maetrim/DDOBuilderV2): the game data and the `.DDOBuild` format this engine
  reads. The data is downloaded from its repository, not copied here. Please thank and support that project.
- OR-Tools by Google for the exact gear search.
- Dungeons & Dragons Online is a trademark of its owners. This project is a fan tool, not affiliated with or endorsed by them.

## Data and licence

The code is under the Apache License 2.0 (`Apache-2.0`, see `LICENSE` and `NOTICE`). The game rules data comes from DDO Builder by Maetrim and is
not covered by that licence: see `DATA.md`. It is downloaded by the setup, and the tables computed from it are written on your computer by
`tools/rebuild_tables.py`. No collection of players' builds is included: add the ones you like yourself.

Contact, including for a takedown: Kmilo06 on Discord.

## For people who change the engine

See `CONTRIBUTING.md`. A new number needs an evidence letter and a source id (`src#<id>`, registry in `data/sources.json`), and the tests run on
every pull request: `python tools/run_tests.py --public --quick`.
