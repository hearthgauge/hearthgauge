# Contributing to Hearthgauge

This repository is maintained by one person with agent assistance. Answers can take days. Thank you for waiting.

## Licence of your contribution

Contributions are licensed under the Apache License 2.0, section 5 of `LICENSE`: by sending a pull request you license it to the project under those terms. There is no CLA.

## Sign-off (DCO)

Every commit carries a `Signed-off-by: Your Name <your-address>` line (`git commit -s`), which states the Developer Certificate of Origin 1.1 (https://developercertificate.org): you wrote the change or have the right to submit it under this licence. A CI check refuses commits without it.

## Rules

- Do not copy data from DDO Builder, from ddowiki (CC BY-SA, not compatible with the code licence unless kept separate), from forums or from build-sharing sites. Do not add game assets, logos or art.
- Test fixtures are synthetic or MIT-licensed and consented. Never attach a real player's build file to an issue or a pull request: issues are public.
- A new number needs an evidence letter (E, M, C or D) and a source id `src#<id>` registered in `data/sources.json`.
- Before opening a pull request run:
  ```
  python3 tools/run_tests.py --public --quick
  python3 tools/public_scan.py tree .
  ```
- No "official", "approved" or absolute-DPS wording in text you add.

## Maintainers' private tools

These tools and notes live in the private repository and are not in this tree: `tools/engine_digest.py`, `tools/engine_pin.py`, `tools/import_graph.py`, `tools/gear_audit.py`, `tools/kb_public.py`, `tools/library_figures.py`, `tools/loadtest.py`, `tools/measure_leveling.py`, `tools/measure_latency.py`, `ddobh.py`, `ddoengine/CONTRACT.md`, `ddoagent/AGENT-DESIGN.md`, `tests/engine/golden/import_graph.json` and `CLAUDE.md`. A document of this tree that names one of them describes how the maintainers work. You do not need them for a pull request: the checks above are the ones you run.

## A wrong number

Open an issue with the wrong-number form. Say which number, what you expected and why, and cite the game text or a published source. Do not attach a build file you want to keep private.

## Out of scope

Leveling plans, gear search, anything that scrapes third-party sites or calls a language model on the public path.
