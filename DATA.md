# Data and provenance (draft)

The list of data files and their origin is maintained by hand and is not yet complete; no script checks it.

## What this repository contains

Code under the Apache License 2.0. Small hand-written data tables with a source id each (`src#<id>`, registry `data/sources.json`). No game assets, no logos, no executable, no third-party build collections.

## Upstream data: DDO Builder V2

Game rules data comes from DDO Builder V2 by Maetrim (https://github.com/Maetrim/DDOBuilderV2). It is fetched by you, at the commit in `tools/ddobuilder.sha`, and is not part of this repository. Tables computed from it are written on your machine by `python tools/rebuild_tables.py` and are not shipped either (`data/spells/spells.json`, `slas.json`, `dice_conflicts.json`, `data/actives/parsed_actives.json`, `data/leveling/cc-sources.json`, `data/sustain/sources.json`, and the `classes` field of `data/spells/spell_slots.json`). This credit is not an endorsement or a permission. Several rules were re-implemented in Python after reading the upstream data format; the code names the upstream file where it does so.

If you are the author and want something changed or removed, send a direct message to Kmilo06 on Discord. We acknowledge within 3 days and, when you ask for removal, take the item down within 24 hours of receiving your request, then discuss.

## Other tables that ship

- `data/spells/compendium.json`: per-spell cooldown and SP cost (numbers and page URLs) read from ddocompendium.com pages.
- `data/gear-reference-kits.json`: for each engine the most common item per slot in a corpus of public builds (item names only, no author, no build). It is the reference every `dps_rel` is divided by.
- `data/calibration/family-dps-factors.json`: factors fitted to posted parse figures (numbers only).
- Community authors who are named in a source field appear as `community-author-N`: a person is never credited here without a recorded yes.

## Credits

Player and author names appear only where they consented, as published. If you would rather not be named, tell us and the entry is removed.

## Data version

See `data/DATA-VERSION.json`: DDO Builder commit, game update, refresh date.
