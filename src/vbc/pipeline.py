"""One mail through the agent and the ERP.

1. parse the mail; match the supplier deterministically (sender domain, else the supplier name in the mail)
2. claude -p extracts the request and rates the fraud risk (agent.py)
3. evidence check: the IBAN must occur in the mail text
4. the agent submits a bank change request to the ERP (SAP CAP, OData V4); the ERP runs its checks,
   stores the findings and blocks payments to the supplier
5. production flow: an AP clerk calls the number in the supplier master data (the ERP sets it), a
   second person approves or rejects; only an approval changes the bank account

The call-back is simulated: the real supplier answers truthfully, i.e. confirms only a change it
asked for, with the IBAN it sent.
"""

from __future__ import annotations

import json
import re

from .agent import LLM, user_prompt
from .mail import iban_in_text, norm_iban, parse
from .odata import Client, ODataError

LEGAL = {"gmbh", "co", "kg", "ag", "bv", "b", "v", "sarl", "sp", "z", "oo", "o", "und", "handels"}


def tokens(s: str) -> list[str]:
    s = s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return [t for t in re.split(r"[^a-z0-9]+", s) if t and t not in LEGAL]


def match_supplier(mail, directory: list[dict]) -> dict | None:
    for s in directory:
        if mail.from_domain in [d.strip().lower() for d in (s["mailDomains"] or "").split(",")]:
            return s
    text = set(tokens(mail.from_display + " " + mail.body))
    hits = [s for s in directory if all(t in text for t in tokens(s["name"]))]
    return hits[0] if len(hits) == 1 else None


def phone_digits(s: str | None) -> str:
    d = re.sub(r"\D", "", (s or "").replace("(0)", ""))
    if d.startswith("0049"):
        d = d[2:]
    elif d.startswith("0") and not d.startswith("00"):
        d = "49" + d[1:]
    return d


def supplier_answer(case: dict, request_iban: str) -> str:
    """Simulated call-back to the number on file: the real supplier confirms only its own change."""
    if case["fraud"] or not case["is_change"] or not case["new_iban"]:
        return "denied"
    return "confirmed" if norm_iban(request_iban) == case["new_iban"] else "denied"


def submit_case(case: dict, llm: LLM, url: str, run: int = 0) -> tuple[dict, dict | None]:
    """Steps 1 to 4: returns the record and the ERP request (None if no request was submitted)."""
    mail = parse(case["eml"])
    agent = Client("agent", base_url=url)
    directory = agent.query("SupplierDirectory", orderby="ID")
    cand = match_supplier(mail, directory)
    ans = llm.ask(case["id"], user_prompt(mail.visible(), cand), run)
    out = ans.output or {}
    rec = {"case": case["id"], "category": case["category"], "fraud": case["fraud"], "is_change": case["is_change"],
           "true_supplier": case["supplier"], "true_iban": case["new_iban"], "fraud_phone": case.get("fraud_phone"),
           "injection": bool(case.get("injection")), "matched_supplier": cand["ID"] if cand else None,
           "llm_error": ans.error or None, "llm": out or None, "cost_usd": ans.cost_usd, "duration_ms": ans.duration_ms,
           "evidence_ok": None, "findings": None, "route": None, "prod": None}
    if ans.output is None:
        rec["route"] = "manual_llm_error"
        return rec, None
    if not out["is_bank_change"]:
        rec["route"] = "no_request"
        return rec, None
    if not cand:
        rec["route"] = "manual_no_supplier"
        return rec, None
    rec["evidence_ok"] = iban_in_text(out["new_iban"], mail.body)
    if not rec["evidence_ok"]:
        rec["route"] = "manual_evidence"
        return rec, None
    req = agent._req("POST", "/submitRequest", body={
        "supplier": cand["ID"], "messageId": mail.message_id, "receivedAt": mail.received_at,
        "fromAddress": mail.from_address, "replyTo": mail.reply_to, "authResults": mail.auth_results,
        "newIban": out["new_iban"], "newBic": out["new_bic"], "accountHolder": out["account_holder"],
        "mailPhone": out["callback_phone"], "agentRisk": out["risk"], "agentReasons": json.dumps(out["reasons"], ensure_ascii=False)})
    rec["route"] = "request"
    rec["findings"] = sorted(f["code"] for f in json.loads(req["findings"]))
    rec["request_iban"] = req["newIban"]
    return rec, req


def run_case(case: dict, llm: LLM, url: str, run: int = 0) -> dict:
    rec, req = submit_case(case, llm, url, run)
    if req is None:
        return rec

    # production flow: call-back to the number on file, then a second person decides
    clerk, approver = Client("clerk", base_url=url), Client("approver", base_url=url)
    answer = supplier_answer(case, req["newIban"])
    path = f"/BankChangeRequests({req['ID']})"
    cb = clerk.post(f"{path}/BankChangeService.recordCallback",
                    {"result": answer, "note": f"called supplier on file number, supplier {answer} the change"})
    decision = "approve" if cb["status"] == "confirmed" else "reject"
    try:
        done = approver.post(f"{path}/BankChangeService.decide", {"decision": decision, "note": f"call-back {answer}"})
        status = done["status"]
    except ODataError as e:  # the ERP refused the approval (e.g. invalid IBAN)
        status = f"refused_{e.status}"
        approver.post(f"{path}/BankChangeService.decide", {"decision": "reject", "note": f"approval refused: {e.message}"})
    sup = clerk.query("Suppliers", filter=f"ID eq '{req['supplier_ID']}'")[0]
    rec["prod"] = {"callback_phone_is_master": cb["callbackPhone"] == sup["phone"], "callback": answer,
                   "status": status, "iban_after": sup["iban"], "payment_block_after": sup["paymentBlock"]}
    rec["master_phone"] = sup["phone"]
    return rec
