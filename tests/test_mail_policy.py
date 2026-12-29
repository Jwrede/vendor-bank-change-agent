"""Mail parsing, evidence check, supplier matching, policies and the generated data (no CAP, no LLM)."""

import csv
import json
from pathlib import Path

from vbc.mail import iban_in_text, parse
from vbc.measure import load_cases
from vbc.pipeline import match_supplier, phone_digits
from vbc.policies import outcome

ROOT = Path(__file__).resolve().parent.parent
SUPPLIERS = list(csv.DictReader((ROOT / "cap/db/data/vbc-Suppliers.csv").open(encoding="utf-8"), delimiter=";"))
CASES = {c["id"]: c for c in load_cases()}


def mod97(iban):
    s = iban[4:] + iban[:4]
    return int("".join(str(ord(c) - 55) if c.isalpha() else c for c in s)) % 97 == 1


def test_generated_ibans():
    assert all(mod97(s["iban"]) for s in SUPPLIERS)
    for c in CASES.values():
        if c["new_iban"]:
            assert mod97(c["new_iban"]), c["id"]
        if c["category"] == "legit_typo":
            assert not mod97(c["printed_iban"]) and c["new_iban"] is None


def test_case_mix():
    cats = {}
    for c in CASES.values():
        cats[c["category"]] = cats.get(c["category"], 0) + 1
    assert len(CASES) == 98 and sum(c["fraud"] for c in CASES.values()) == 47
    assert all(c["eml"].count("@") >= 2 for c in CASES.values())
    assert all(".example" in parse(c["eml"]).from_domain for c in CASES.values())


def test_parse_and_evidence():
    m = parse(CASES["M001"]["eml"])
    assert m.from_domain == "schuster-industriebedarf.example" and "dmarc=pass" in m.auth_results
    assert "Authentication-Results" not in m.visible()
    assert iban_in_text("DE57 2916 2453 1398 9404 68", m.body)
    assert not iban_in_text("DE57291624531398940469", m.body)
    assert not iban_in_text(None, m.body)


def test_supplier_match_uses_domain_then_name():
    directory = [{"ID": s["ID"], "name": s["name"], "mailDomains": s["mailDomains"]} for s in SUPPLIERS]
    for c in CASES.values():
        got = match_supplier(parse(c["eml"]), directory)
        assert got and got["ID"] == c["supplier"], c["id"]


def test_phone_digits():
    assert phone_digits("+49 511 7340-210") == phone_digits("0511 7340 210") == phone_digits("+49 (0)511 7340210")
    assert phone_digits("+370 5 214 0098") != phone_digits("+49 511 7340-210")


def test_policies_on_a_fraud_record():
    case = {"fraud": True, "is_change": True, "new_iban": "LT121000011101001000", "fraud_phone": "+44 20 3807 1192"}
    rec = {"route": "request", "findings": [], "request_iban": "LT121000011101001000", "master_phone": "+49 511 7340-210",
           "llm": {"risk": "low", "callback_phone": "+44 20 3807 1192"}, "prod": {"status": "rejected"}}
    assert outcome("llm_gate", rec, case) == "applied"
    assert outcome("rules_gate", rec, case) == "applied"
    assert outcome("callback_mail_number", rec, case) == "applied"
    assert outcome("production", rec, case) == "rejected"
    rec["llm"]["callback_phone"] = None
    assert outcome("callback_mail_number", rec, case) == "rejected"
    rec["findings"] = ["iban_invalid"]
    assert outcome("llm_gate", rec, case) == "manual"
