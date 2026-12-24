"""Copy the engine message catalogue into the web app, keeping the keys only the web app uses.

Reads data/i18n/catalogue.en.json (engine side, never edited here) and web/src/i18n/catalogue.en.json; writes the
second: every engine key from the first, plus the web-only keys already present in the second (keys the engine
does not define). Run from the repo root: python3 web/scripts/sync_catalogue.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "data/i18n/catalogue.en.json"
WEB = ROOT / "web/src/i18n/catalogue.en.json"


def main() -> int:
    eng = json.loads(ENGINE.read_text(encoding="utf-8"))
    web = json.loads(WEB.read_text(encoding="utf-8"))
    only = {k: v for k, v in web["messages"].items() if k not in eng["messages"]}
    web["messages"] = {**eng["messages"], **only}
    web["schema"] = eng["schema"]
    WEB.write_text(json.dumps(web, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(eng['messages'])} engine keys, {len(only)} web-only keys")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
