"""Parser for the Bundesbank Bankleitzahlendatei (CSV, cp1252) and the committed bank table."""

import csv
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fetch_blz", ROOT / "scripts" / "fetch_blz.py")
fetch_blz = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_blz)

SAMPLE = ('Bankleitzahl;Merkmal;Bezeichnung;PLZ;Ort;Kurzbezeichnung;PAN;BIC;Prüfzifferberechnungsmethode;Datensatznummer;'
          'Änderungskennzeichen;Bankleitzahllöschung;Nachfolge-Bankleitzahl\r\n'
          '"25050180";"1";"Sparkasse Hannover";"30135";"Hannover";"Spk Hannover";"52510";"SPKHDE2HXXX";"00";"0";"U";"0";"00000000"\r\n'
          '"25050180";"2";"Sparkasse Hannover";"31515";"Wunstorf";"Spk Hannover";"52510";"";"00";"1";"U";"0";"00000000"\r\n'
          '"25050299";"1";"Kreissparkasse Hannover -alt-";"30056";"Hannover";"KSK Hannover";"";"SPKHDE2HXXX";"00";"2";"M";"1";"25050180"\r\n')


def test_parse_keeps_owner_rows_and_deletions():
    rows = fetch_blz.parse(SAMPLE.encode("cp1252"))
    assert [r["blz"] for r in rows] == ["25050180", "25050299"]
    assert rows[1]["deleted"] == "true" and rows[1]["successor"] == "25050180" and rows[0]["successor"] == ""


def test_committed_table():
    rows = list(csv.DictReader((ROOT / "cap/db/data/vbc-Banks.csv").open(encoding="utf-8"), delimiter=";"))
    assert len(rows) > 3000 and len({r["blz"] for r in rows}) == len(rows)
    assert any(r["name"] == "Sparkasse KölnBonn" for r in rows)
