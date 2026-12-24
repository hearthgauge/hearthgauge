"""The item elements the ``.DDOBuild`` writer copies, for a tree without the DDO Builder checkout (a release).

``python -m service.bench.itemfiles`` reads ``data/ddobuilder`` and writes ``data/cache/item-elements.json.gz`` (``{item name:
<Item> XML}``, about 2 MB, gitignored with the rest of ``data/cache``). The release has to carry that file: the writer
(:func:`exportview.ddobuild`) reads it when there are no ``.item`` files. Derived from the game data, so it is never committed."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent.parent
BUNDLE = ROOT / "data" / "cache" / "item-elements.json.gz"


def element(name: str, bundle: Path | None = None):
    """The ``<Item>`` element of ``name`` from the bundle, or None (no bundle, or the item is not in it)."""
    try:
        with gzip.open(bundle or BUNDLE, "rt", encoding="utf-8") as fh:
            text = json.load(fh).get(name)
    except (OSError, ValueError):
        return None
    return ET.fromstring(text) if text else None


def write(items_dir: Path, names: dict, out: Path | None = None) -> int:
    """Write the bundle for ``names`` (``{item name: file stem}``); returns how many items it holds."""
    rows, parsed = {}, {}
    for name, stem in sorted(names.items()):
        if stem not in parsed:
            path = items_dir / f"{stem}.item"
            parsed[stem] = ET.parse(path).getroot().findall("Item") if Path(stem).name == stem and path.is_file() else []
        found = next((el for el in parsed[stem] if (el.findtext("Name") or "").strip() == name), None)
        if found is not None:
            found.tail = None
            rows[name] = ET.tostring(found, encoding="unicode")
    out = out or BUNDLE
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fh:
        fh.write(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return len(rows)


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
