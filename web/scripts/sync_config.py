"""Write the two config files the static page reads, as copies of their sources.

  validation/claims.json  -> web/config/claims.json   (a public copy: only what web/src reads, see PUBLIC_CLAIMS)
  policy/strings.json     -> web/config/policy.json   (only the strings the page reads, placeholders left as they are)

A static site cannot read ../validation or ../policy at run time, so the copies are committed; a test compares
them with the sources. Run from the repo root: python3 web/scripts/sync_config.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


# The page reads these three: the notice shown with the upload, the notice shown
# before a share, the public-issue warning shown with the wrong-number link. Other strings of the file (credit and takedown lines, disclaimers) are not read by the page; the footer line is written into it by build_pages.py.
POLICY_KEYS = ("upload_notice", "share_notice", "wrong_number_warning")


#: What web/src reads of the registry (src/claims.js: state, band_badge, band_display.max_width, claims['C-SURV'].allowed). The method page is written at build time
#: from validation/claims.json itself (web/scripts/build_pages.py), so nothing else needs to be served: the evidence ids (src#...), the unlock conditions,
#: the repository paths and the notes of the source stay out of the public copy.
PUBLIC_CLAIM_IDS = ("C-SURV",)


def claims_public(reg: dict) -> dict:
    """The part of the claims registry the static page may serve."""
    return {"_comment": "Public copy of the claims registry, written by web/scripts/sync_config.py: only what the page reads. Do not edit here.",
            "schema": reg["schema"], "state": reg["state"], "band_badge": reg["band_badge"],
            "band_display": {"max_width": reg["band_display"]["max_width"]},
            "claims": {cid: {"allowed": bool(reg["claims"][cid]["allowed"])} for cid in PUBLIC_CLAIM_IDS}}


def claims_copy() -> str:
    return json.dumps(claims_public(json.loads((ROOT / "validation/claims.json").read_text(encoding="utf-8"))), indent=1, ensure_ascii=False) + "\n"


def policy_copy() -> str:
    src = json.loads((ROOT / "policy/strings.json").read_text(encoding="utf-8"))
    out = {"_comment": "Copy of policy/strings.json written by web/scripts/sync_config.py. Do not edit here."}
    out.update({k: src[k] for k in POLICY_KEYS})
    return json.dumps(out, indent=1, ensure_ascii=False) + "\n"


def main() -> int:
    (ROOT / "web/config/claims.json").write_text(claims_copy(), encoding="utf-8")
    (ROOT / "web/config/policy.json").write_text(policy_copy(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
