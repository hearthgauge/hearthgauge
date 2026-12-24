"""W0 parity gate: python tools/validation/port_parity_gate.py OUT.json (from a worktree root). Writes {build|scenario: {dps, sources}} for the tracked builds (plus the private ones named locally) x P_dummy / P_endgame."""
import json, os, sys, subprocess
from pathlib import Path
# Tracked synthetic builds and KB builds only. The owner's personal builds are never named in tracked code: list them, one path per line,
# in the gitignored file builds/parity-private.txt, or in the environment variable DDO_PARITY_PRIVATE_BUILDS (paths separated by ':').
B = ["builds/test-07-dark-bargainer-sorc.txt", "builds/r2-07-dark-bargainer-sorc.txt", "builds/test-04-warlock-hardcore.txt", "builds/test-05-healer-ki.txt",
     "builds/test-01-f2p-melee.txt", "0430c451", "d9331fac", "6f1904fd", "73218b0d", "242d6d1f", "7d63e271", "e8167fa8"]


def private_builds(env=None, local=Path("builds/parity-private.txt")):
    """Return the personal build paths named by the environment or the gitignored local file (empty by default)."""
    env = os.environ if env is None else env
    names = [x for x in env.get("DDO_PARITY_PRIVATE_BUILDS", "").split(":") if x.strip()]
    if local.is_file():
        names += [x.strip() for x in local.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    return names


out = {}
for b in private_builds() + B:
    for s in ("P_dummy", "P_endgame"):
        r = subprocess.run([sys.executable, "-m", "ddoengine.simparse", b, "--scenario", s, "--json"], capture_output=True, text=True)
        try:
            d = json.loads(r.stdout)
            out[f"{b}|{s}"] = {"dps": d["dps"], "sources": {x["name"]: round(x.get("dps", x.get("share", 0)), 3) for x in d.get("sources", [])}}
        except Exception:
            out[f"{b}|{s}"] = {"error": (r.stderr or r.stdout)[-400:]}
json.dump(out, open(sys.argv[1], "w"), indent=1)
