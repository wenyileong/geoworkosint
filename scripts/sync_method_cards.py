"""Copy the method cards from compliance/method_cards (the source of truth) into the package, so that an
installed copy cites them by hash (GOV-09). The compliance check fails if the two copies differ.

    python scripts/sync_method_cards.py
"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC, DST = ROOT / "compliance" / "method_cards", ROOT / "src" / "geoworkosint" / "method_cards"

if __name__ == "__main__":
    DST.mkdir(exist_ok=True)
    for old in DST.glob("*.md"):
        if not (SRC / old.name).exists():
            old.unlink()
    for card in sorted(SRC.glob("*.md")):
        shutil.copyfile(card, DST / card.name)
    print(f"{len(list(DST.glob('*.md')))} method cards in {DST}")
