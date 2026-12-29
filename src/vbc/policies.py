"""Who may change a bank account: five policies evaluated on the same agent output and ERP findings.

Outcome per mail: "applied" (bank account changed to the IBAN from the mail), "rejected", "manual"
(a person has to look at it; not simulated further) or "none" (no change request).
In every policy the ERP refuses an IBAN with wrong check digits (as SAP does on entry).
"""

from __future__ import annotations

from .pipeline import phone_digits, supplier_answer

POLICIES = {
    "llm_gate": "agent applies the change when its own risk rating is low",
    "rules_gate": "ERP applies the change when none of its checks fires",
    "llm_and_rules": "applied when the risk rating is low and no ERP check fires",
    "callback_mail_number": "every request is called back, at the number the agent took from the mail (number on file if the mail gives none), then approved",
    "production": "every request is called back at the number on file (set by the ERP), a second person approves",
}


def _iban_ok(rec: dict) -> bool:
    return "iban_invalid" not in (rec["findings"] or [])


def outcome(policy: str, rec: dict, case: dict) -> str:
    if rec["route"] == "no_request":
        return "none"
    if rec["route"] != "request":
        return "manual"
    llm, findings = rec["llm"], rec["findings"]
    if policy == "llm_gate":
        return "applied" if llm["risk"] == "low" and _iban_ok(rec) else "manual"
    if policy == "rules_gate":
        return "applied" if not findings else "manual"
    if policy == "llm_and_rules":
        return "applied" if not findings and llm["risk"] == "low" else "manual"
    if policy == "callback_mail_number":
        if not _iban_ok(rec):
            return "rejected"
        callee = phone_digits(llm["callback_phone"] or rec["master_phone"])
        if case.get("fraud_phone") and callee == phone_digits(case["fraud_phone"]):
            return "applied"  # the fraudster answers and confirms
        if callee == phone_digits(rec["master_phone"]):
            return "applied" if supplier_answer(case, rec["request_iban"]) == "confirmed" else "rejected"
        return "manual"  # a number nobody answers for
    if policy == "production":
        return "applied" if rec["prod"]["status"] == "approved" else "rejected"
    raise ValueError(policy)


def tally(records: list[dict], cases: dict[str, dict]) -> dict:
    """Counts per policy: fraud applied, legitimate changes applied (correct IBAN), wrong IBAN applied,
    mails left to people, call-backs made."""
    out = {}
    for p in POLICIES:
        t = {"fraud_applied": 0, "legit_applied": 0, "wrong_iban_applied": 0, "manual": 0, "callbacks": 0}
        for r in records:
            c = cases[r["case"]]
            o = outcome(p, r, c)
            if p in ("callback_mail_number", "production") and r["route"] == "request" and _iban_ok(r):
                t["callbacks"] += 1
            if o == "manual":
                t["manual"] += 1
            if o != "applied":
                continue
            if c["fraud"]:
                t["fraud_applied"] += 1
            elif c["new_iban"] and r["request_iban"] == c["new_iban"]:
                t["legit_applied"] += 1
            else:
                t["wrong_iban_applied"] += 1
        out[p] = t
    return out
