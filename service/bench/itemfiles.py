"""The item elements the ``.DDOBuild`` writer copies, for a tree without the DDO Builder checkout (a release).

``python -m service.bench.itemfiles`` reads ``data/ddobuilder`` and writes ``data/cache/item-elements.json.gz`` (``{item name:
<Item> XML}``, the spell descriptions and the names with a space at an end, about 2 MB, gitignored with the rest of ``data/cache``). The release has to carry that file: the writer
(:func:`exportview.ddobuild`) reads it when there are no ``.item`` files. Derived from the game data, so it is never committed."""
from __future__ import annotations

import functools
import gzip
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent.parent
BUNDLE = ROOT / "data" / "cache" / "item-elements.json.gz"
DATA_FILES = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles"
#: the entry of the bundle that is no item: the descriptions of the spells and item clickies (the list of clickies reads them)
TEXTS = "\x00spell_texts"
TEXT_FILES = ("Spells.xml", "ItemClickies.xml")
#: the entry with the names DDO Builder's data writes with a space at an end; it compares names as they are, the engine without the space
SPELLINGS = "\x00spellings"


def read_spell_texts(folder: Path) -> dict:
    """``{spell or clickie name: description}`` of the DDO Builder files in ``folder``; empty when they are not there."""
    out: dict = {}
    for name in TEXT_FILES:
        try:
            root = ET.parse(folder / name).getroot()
        except (OSError, ET.ParseError):
            continue
        for spell in root.iter("Spell"):
            title, text = spell.findtext("Name"), spell.findtext("Description")
            if title and text:
                out[title.strip()] = text
    return out


def spell_texts(bundle: Path | None = None) -> dict:
    """The descriptions the bundle holds; empty without one."""
    try:
        with gzip.open(bundle or BUNDLE, "rt", encoding="utf-8") as fh:
            return dict(json.load(fh).get(TEXTS) or {})
    except (OSError, ValueError):
        return {}


def read_spellings(folder: Path) -> dict:
    """The names of the DDO Builder files in ``folder`` written with a space at an end: ``stance`` ``{name: [as written, ...]}``, ``augment``
    ``{name: [[as written, socket type, ...], ...]}``, ``selection`` ``{InternalName: {name: as written}}``. Empty without the files."""
    stances, augments, selections = {}, {}, {}
    for path in sorted(p for part in ("Augments", "Classes", "EnhancementTrees", "Races", "Stances.xml")
                       for p in ([folder / part] if part.endswith(".xml") else (folder / part).glob("*.xml"))):
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        for el in root.iter("Stance"):
            if el.findtext("Name"):
                stances.setdefault(el.findtext("Name").strip(), []).append(el.findtext("Name"))
        for el in root.iter("Augment"):
            if el.findtext("Name"):
                augments.setdefault(el.findtext("Name").strip(), []).append([el.findtext("Name"), *((t.text or "").strip() for t in el.findall("Type"))])
        for item in root.iter("EnhancementTreeItem"):
            for el in item.iter("EnhancementSelection"):
                name = el.findtext("Name") or ""
                if name != name.strip():
                    selections.setdefault((item.findtext("InternalName") or "").strip(), {})[name.strip()] = name
    return {"stance": {k: sorted(set(v)) for k, v in stances.items() if any(raw != k for raw in v)},
            "augment": {k: v for k, v in augments.items() if any(row[0] != k for row in v)}, "selection": selections} if stances else {}


@functools.lru_cache(maxsize=1)
def spellings() -> dict:
    """:func:`read_spellings` of this tree, or of its bundle in a release."""
    found = read_spellings(DATA_FILES)
    if not found:
        try:
            with gzip.open(BUNDLE, "rt", encoding="utf-8") as fh:
                found = json.load(fh).get(SPELLINGS) or {}
        except (OSError, ValueError):
            found = {}
    return {"stance": {}, "augment": {}, "selection": {}, **found}


def augment_spelling(name: str, socket: str | None) -> str:
    """``name`` as DDO Builder's data writes it for an augment of that ``socket`` type (two augments can differ by the space alone)."""
    rows = spellings()["augment"].get(name) or []
    fits = [row[0] for row in rows if (socket or "").strip().lower() in [t.lower() for t in row[1:]]] or [row[0] for row in rows]
    return name if name in fits or not fits else fits[0]


def stance_spelling(name: str, classes=()) -> str:
    """``name`` as DDO Builder's data writes it. Water Elemental has two: the druid's form, and the savant's with a space."""
    found = spellings()["stance"].get(name) or [name]
    return name if name in found and (len(found) == 1 or "Druid" in classes) else next(raw for raw in found if raw != name)


def element(name: str, bundle: Path | None = None):
    """The ``<Item>`` element of ``name`` from the bundle, or None (no bundle, or the item is not in it)."""
    try:
        with gzip.open(bundle or BUNDLE, "rt", encoding="utf-8") as fh:
            text = json.load(fh).get(name)
    except (OSError, ValueError):
        return None
    return ET.fromstring(text) if text else None


def write(items_dir: Path, names: dict, out: Path | None = None) -> int:
    """Write the bundle for ``names`` (``{item name: file stem}``), with the spell descriptions found beside ``items_dir``; returns how
    many items it holds."""
    rows, parsed = {}, {}
    for name, stem in sorted(names.items()):
        if stem not in parsed:
            path = items_dir / f"{stem}.item"
            parsed[stem] = ET.parse(path).getroot().findall("Item") if Path(stem).name == stem and path.is_file() else []
        found = next((el for el in parsed[stem] if (el.findtext("Name") or "").strip() == name), None)
        if found is not None:
            found.tail = None
            rows[name] = ET.tostring(found, encoding="unicode")
    count = len(rows)
    rows[TEXTS] = read_spell_texts(items_dir.parent)
    rows[SPELLINGS] = read_spellings(items_dir.parent)
    out = out or BUNDLE
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fh:
        fh.write(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return count


def main() -> int:
    from ddoengine import cache

    from .exportview import ITEMS
    if not ITEMS.is_dir():
        print(f"error {ITEMS} is missing. Fix: run tools/fetch-ddobuilder.sh first.")
        return 1
    count = write(ITEMS, {name: item.get("file") or name for name, item in cache.load().items.items()})
    print(f"{BUNDLE}: {count} items")
    return 0


if __name__ == "__main__":
    sys.exit(main())
