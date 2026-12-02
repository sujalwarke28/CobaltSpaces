"""Create (or reset) the Cobalt Creek database.

    python scripts/init_db.py           # create if missing
    python scripts/init_db.py --reset   # wipe and re-seed
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cobalt.db import init_db  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the existing DB first")
    a = ap.parse_args()
    info = init_db(reset=a.reset)
    print(f"database : {info['db']}")
    print(f"seeded   : {info['seeded']}")
    if info.get("seeded"):
        print(f"today    : {info['today']}")
        print(f"bookings : {len(info['bookings'])} demo bookings -> {', '.join(info['bookings'])}")
        print(f"history  : ledger entries for {info['last_month']} (for send_invoice)")
