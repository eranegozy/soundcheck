#!/usr/bin/env python3
"""Profile first-request work breakdown (fresh Python process)."""

from __future__ import annotations

import os
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOCALENV = ROOT / "localenv.sh"


def load_localenv() -> None:
    if not LOCALENV.exists():
        return
    for line in LOCALENV.read_text().splitlines():
        line = line.strip()
        if not line.startswith("export "):
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def ms(seconds: float) -> str:
    return f"{seconds * 1000:.1f} ms"


def main() -> None:
    load_localenv()
    # The app requires a login setup to start; use the local fake user.
    os.environ["FLASK_DEBUG"] = "1"
    os.environ.setdefault("DEV_FAKE_USER", "profiler:Profiler")
    marks: list[tuple[str, float]] = []
    start = time.perf_counter()

    def mark(label: str) -> None:
        marks.append((label, time.perf_counter() - start))

    mark("process_start")

    from inventory import apply_image_urls, parse_inventory_rows
    from repository import get_repository
    from transactions import parse_transaction_rows, replay_all_items

    mark("imports_done")

    repo = get_repository()
    mark("get_repository")

    on_date = date.today()

    inventory_values, transaction_values = repo._google.batch_get_sheet_values(
        repo._sheet_id,
        [repo._sheet_range, repo._transactions_range],
    )
    mark("sheets_batch_get")

    items = parse_inventory_rows(inventory_values)
    mark("parse_inventory")

    image_version = repo._load_images_version_from_gcs()
    mark("gcs_read_images_version")

    apply_image_urls(items, repo._images_base_url, image_version)
    mark("apply_image_urls")

    transaction_rows, by_item = parse_transaction_rows(transaction_values)
    mark("parse_transactions")

    states = replay_all_items(transaction_rows, on_date)
    mark("replay_item_states")

    from app import app, enrich_item
    from flask import render_template

    with app.test_request_context("/"):
        enriched = [enrich_item(item, on_date, states) for item in items]
        mark("enrich_items")

        html = render_template("index.html", items=enriched, error=None)
        mark("render_template")

    total = time.perf_counter() - start

    print("Cold-start profile (simulated index route, fresh process)")
    print("=" * 56)
    prev = 0.0
    for label, elapsed in marks:
        delta = elapsed - prev
        prev = elapsed
        print(f"  {label:28} +{ms(delta):>10}  (cum {ms(elapsed):>10})")
    print("=" * 56)
    print(f"  {'TOTAL':28}   {ms(total):>10}")
    print(f"  items={len(items)} transactions={len(transaction_rows)} images_version={image_version!r} html_bytes={len(html)}")


if __name__ == "__main__":
    main()
