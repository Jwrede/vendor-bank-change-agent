"""Download the current Bankleitzahlendatei of the Deutsche Bundesbank and write the ERP bank table.

Source: https://www.bundesbank.de/de/aufgaben/unbarer-zahlungsverkehr/serviceangebot/bankleitzahlen/download-bankleitzahlen-602592
(the CSV link on that page changes with every quarterly release, so it is read from the page).
Only rows with Merkmal 1 (the institution that owns the bank code) are kept, with the fields the
ERP checks need: bank code, name, postcode, city, BIC, deletion flag and successor code.

    python scripts/fetch_blz.py               # writes cap/db/data/vbc-Banks.csv
    python scripts/fetch_blz.py --check-only  # downloads and parses, writes nothing (scheduled CI job)
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import urllib.request
from pathlib import Path

PAGE = ("https://www.bundesbank.de/de/aufgaben/unbarer-zahlungsverkehr/serviceangebot/bankleitzahlen/"
        "download-bankleitzahlen-602592")
OUT = Path(__file__).resolve().parent.parent / "cap" / "db" / "data" / "vbc-Banks.csv"
FIELDS = ["blz", "name", "zip", "city", "bic", "deleted", "successor"]


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "vendor-bank-change-agent/0.1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def parse(raw: bytes) -> list[dict]:
    text = raw.decode("cp1252")
    rows = []
    for r in csv.DictReader(io.StringIO(text), delimiter=";"):
        if r["Merkmal"] != "1":
            continue
        succ = r["Nachfolge-Bankleitzahl"]
        rows.append({"blz": r["Bankleitzahl"], "name": r["Bezeichnung"], "zip": r["PLZ"], "city": r["Ort"],
                     "bic": r["BIC"], "deleted": "true" if r["Bankleitzahllöschung"] == "1" else "false",
                     "successor": "" if succ in ("", "00000000") else succ})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    page = get(PAGE).decode("utf-8", errors="replace")
    m = re.search(r'href="([^"]*blz-aktuell-csv-data\.csv)"', page)
    if not m:
        print("CSV link not found on the Bundesbank page", file=sys.stderr)
        return 1
    valid = re.search(r"gültig vom (\d\d\.\d\d\.\d{4}) bis (\d\d\.\d\d\.\d{4})", page)
    rows = parse(get("https://www.bundesbank.de" + m.group(1)))
    if len(rows) < 2000 or not all(re.fullmatch(r"\d{8}", r["blz"]) for r in rows):
        print(f"unexpected content: {len(rows)} rows", file=sys.stderr)
        return 1
    print(f"{len(rows)} bank codes, valid {valid.group(1)} to {valid.group(2)}" if valid else f"{len(rows)} bank codes")
    if not args.check_only:
        with OUT.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS, delimiter=";", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
