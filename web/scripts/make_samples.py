"""Sample builder and scripted-variant tool (FRONTEND-6).

Reads SYNTHETIC .DDOBuild fixtures only (the folder must hold a file named SYNTHETIC, REPO-20), writes
web/src/samples/<id>.json (service report), <id>.DDOBuild (the source file for the download link),
compare_<id>.json for the ready what-if pair, and samples/index.json.

A folder may carry samples.json (written by its generator): the order, ids and labels of the samples and the one-change
what-if (base file, enhancement to drop, labels). Without it the files are listed in name order as "Sample build N" and the what-if
is the first file with its first enhancement dropped (the older behaviour).

Variants are scripted so the same tool serves the launch checks:
  rename(xml, name)                  new character name, nothing else changes
  drop_enhancement(xml, enh_name)    one enhancement rank removed (the controlled one-change variant)

Each sample report is what the result page holds after both requests of a live answer: ``service.report(xml, leveling=True)`` (the
second request of docs/api.md, "Result page"), so the leveling block is computed for melee and caster builds and says why it is absent for
the others. The freshness stamp carries no ``state`` (the report reads no clock; the page derives it from the stamp).

Usage (run from the repo root, after the synthetic fixtures exist; the whole run takes about a minute, use ``crun``):
  python3 web/scripts/make_samples.py --fixtures tests/engine/fixtures/synthetic-samples --out web/src/samples
  python3 web/scripts/make_samples.py --fixtures tests/engine/fixtures/synthetic-samples --out web/src/samples --check

``--check`` writes nothing: it regenerates in memory and exits 1, naming each file, when one on disk differs (an engine or data change
that moves a sample, or a hand edit).

The engine import is lazy: importing this module (for the unit tests) never loads the engine or its cache.
"""
from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MARKER = "SYNTHETIC"
AUTHOR = "synthetic"
LICENCE = "generated for this project"


def _parse(xml: bytes) -> ET.ElementTree:
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("DTD and entities are not accepted")
    return ET.ElementTree(ET.fromstring(xml))


def _dump(tree: ET.ElementTree) -> bytes:
    return ET.tostring(tree.getroot(), encoding="utf-8", xml_declaration=True)


def rename(xml: bytes, name: str) -> bytes:
    """Set the character name (Character/Life/Name). Raises ValueError when the file has no name."""
    tree = _parse(xml)
    hit = 0
    for life in tree.getroot().iter("Life"):
        node = life.find("Name")
        if node is not None:
            node.text = name
            hit += 1
    if not hit:
        raise ValueError("no Life/Name element")
    return _dump(tree)


def drop_enhancement(xml: bytes, enh_name: str) -> bytes:
    """Remove one rank of the named enhancement (the whole entry when it has one rank)."""
    tree = _parse(xml)
    parents = {c: p for p in tree.getroot().iter() for c in p}
    for node in tree.getroot().iter("TrainedEnhancement"):
        if node.findtext("EnhancementName") != enh_name:
            continue
        ranks = node.find("Ranks")
        n = int(ranks.text) if ranks is not None and ranks.text else 1
        if n > 1:
            ranks.text = str(n - 1)
        else:
            parents[node].remove(node)
        return _dump(tree)
    raise ValueError(f"enhancement {enh_name!r} not found")


def first_enhancement(xml: bytes) -> str:
    for node in _parse(xml).getroot().iter("TrainedEnhancement"):
        name = node.findtext("EnhancementName")
        if name:
            return name
    raise ValueError("no enhancement in the file")


def build_files(fixtures: Path) -> dict[str, str | bytes]:
    """Every file of the samples folder, name -> content, computed in memory. Raises SystemExit for a folder that is not synthetic."""
    if not (fixtures / MARKER).is_file():
        raise SystemExit(f"{fixtures}: no {MARKER} marker file, refusing to publish samples from non-synthetic builds")
    import service                                   # lazy: loads the engine
    files = sorted(fixtures.glob("*.DDOBuild"))
    if not files:
        raise SystemExit(f"{fixtures}: no .DDOBuild file")
    out: dict[str, str | bytes] = {}
    index: list[dict] = []

    def emit(sample_id: str, label: str, xml: bytes) -> None:
        report = service.report(xml, leveling=True)
        out[f"{sample_id}.DDOBuild"] = xml
        out[f"{sample_id}.json"] = json.dumps(report, indent=1) + "\n"
        index.append({"id": sample_id, "label": label, "report": f"{sample_id}.json", "source": f"{sample_id}.DDOBuild",
                      "author": AUTHOR, "licence": LICENCE, "synthetic": True})

    manifest_path = fixtures / "samples.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    if manifest:
        for item in manifest["samples"]:
            emit(item["id"], item["label"], (fixtures / item["file"]).read_bytes())
        w = manifest["whatif"]
        base_xml = (fixtures / w["file"]).read_bytes()
        changed = drop_enhancement(base_xml, w["drop_enhancement"])
        labels = (w["label"], w["label_before"], w["label_after"])
    else:
        for i, f in enumerate(files, 1):
            emit(f"sample-{i}", f"Sample build {i}", f.read_bytes())
        base_xml = files[0].read_bytes()
        changed = drop_enhancement(base_xml, first_enhancement(base_xml))
        labels = ("Sample before and after one change", "What-if: before", "What-if: after one change")
    emit("whatif-before", labels[1], rename(base_xml, "Sample What-if"))
    emit("whatif-after", labels[2], rename(changed, "Sample What-if"))
    # compare over the two source files, through the same entry point the API uses
    cmp = service.compare(out["whatif-before.DDOBuild"], out["whatif-after.DDOBuild"])
    out["compare_whatif.json"] = json.dumps(cmp, indent=1) + "\n"
    index.append({"id": "whatif", "label": labels[0], "report": "whatif-before.json",
                  "compare": "compare_whatif.json", "pair": {"a": "whatif-before", "b": "whatif-after"},
                  "author": AUTHOR, "licence": LICENCE, "synthetic": True})
    out["index.json"] = json.dumps(index, indent=1) + "\n"
    return out


def _bytes(content) -> bytes:
    return content if isinstance(content, bytes) else content.encode("utf-8")


def build_set(fixtures: Path, out: Path) -> list[dict]:
    files = build_files(fixtures)
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_bytes(_bytes(content))
    return json.loads(files["index.json"])


def check_set(fixtures: Path, out: Path) -> list[str]:
    """Names of the files whose regenerated content differs from the one on disk (or that are missing)."""
    return [name for name, content in build_files(fixtures).items()
            if not (out / name).is_file() or (out / name).read_bytes() != _bytes(content)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("web/src/samples"))
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when a file on disk differs from the regenerated one")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    if a.check:
        bad = check_set(a.fixtures, a.out)
        for name in bad:
            print(f"DIFFERS: {name}")
        if bad:
            print("Fix: python3 web/scripts/make_samples.py --fixtures tests/engine/fixtures/synthetic-samples --out web/src/samples")
        return 1 if bad else 0
    build_set(a.fixtures, a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
