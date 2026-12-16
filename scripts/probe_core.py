"""One-off probe of ESPN's core API shape (used while site.api is blocked)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linecraft.espn import _get  # noqa: E402


def main() -> int:
    base = "https://sports.core.api.espn.com/v2/sports/soccer/leagues/eng.1"
    listing = _get(f"{base}/events?dates=20261212&limit=3")
    items = listing.get("items") or []
    print("items", len(items))
    ref = items[0]["$ref"]
    print("event ref", ref)
    event = _get(ref)
    print("event keys", list(event.keys())[:15])
    comps = event.get("competitions") or []
    print("competitions", len(comps), str(comps[0])[:120] if comps else "")
    cref = (comps[0] or {}).get("$ref")
    if cref:
        comp = _get(cref)
        print("comp keys", list(comp.keys())[:20])
        for comp_row in (comp.get("competitors") or [])[:2]:
            print("  competitor", str(comp_row)[:160])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
