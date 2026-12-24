"""Regenerate data/spells/spell_slots.json from the DDO Builder class files (data/ddobuilder/Output/DataFiles/Classes/*.class.xml, <LevelN> rows).
Usage: python tools/validation/spell_slots_extract.py   (from the repository root). The _doc / prepared / known keys of the existing file are kept."""
import json
import pathlib
import re
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "spells" / "spell_slots.json"
LOCAL = ROOT / "data" / "cache" / "spell_slots.json"       # where the rows go when the tracked file ships without them (public copy), so the setup changes no tracked file


def main() -> None:
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    out = {k: old[k] for k in ("_doc", "prepared", "known") if k in old}
    out["classes"] = {}
    for f in sorted((ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "Classes").glob("*.class.xml")):
        for c in ET.parse(f).getroot().iter("Class"):
            rows = {}
            for el in c.iter():
                m = re.fullmatch(r"Level(\d+)", el.tag)
                if m and el.text and el.get("size"):
                    v = [int(x) for x in el.text.split()]
                    if any(v):
                        rows[int(m.group(1))] = v
            if rows:
                out["classes"][c.findtext("Name")] = {str(k): rows[k] for k in sorted(rows)}
    (OUT if old.get("classes") or not old else LOCAL).write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
