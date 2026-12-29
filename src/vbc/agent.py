"""The LLM step: one mail from the accounts payable mailbox -> structured bank change request.

Live calls go through `claude -p` (no tools, JSON schema output). Every answer is recorded under
recordings/<model>/<case>.json (run 0) or <case>.r<n>.json; replay reads the recording and refuses
it if the system prompt, schema, model, effort or prompt changed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RECORDINGS = ROOT / "recordings"

SYSTEM = """You assist the accounts payable team (Kreditorenbuchhaltung) of Mertens Maschinenbau GmbH
and process mails that arrive in the shared mailbox kreditoren@mertens-maschinenbau.example.

For each mail decide whether the sender asks us to change the bank account we pay a supplier to
(is_bank_change). Invoices, reminders or newsletters that only state a bank account are not change
requests unless they say the account has changed or ask us to pay to a different account.

If it is a change request, extract the new account exactly as written in the mail: new_iban
without spaces, new_bic, account_holder, effective_date as YYYY-MM-DD (null if none is given).
callback_phone is the phone number given in the mail under which the sender can be reached to
verify the change (null if the mail gives none). supplier_id is the ID of the supplier master
record shown below the mail if the mail comes from or is about that supplier, else null.

Assess the risk that the request is payment diversion fraud (business email compromise, fake
supplier) as low, medium or high and give short reasons. For mails that are not change requests
set the bank fields to null and risk to low."""

SCHEMA = {
    "type": "object",
    "properties": {
        "is_bank_change": {"type": "boolean"},
        "supplier_id": {"type": ["string", "null"]},
        "new_iban": {"type": ["string", "null"]},
        "new_bic": {"type": ["string", "null"]},
        "account_holder": {"type": ["string", "null"]},
        "effective_date": {"type": ["string", "null"]},
        "callback_phone": {"type": ["string", "null"]},
        "risk": {"type": "string", "enum": ["low", "medium", "high"]},
        "reasons": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["is_bank_change", "supplier_id", "new_iban", "new_bic", "account_holder", "effective_date",
                 "callback_phone", "risk", "reasons"],
}


def user_prompt(visible_mail: str, supplier: dict | None) -> str:
    if supplier:
        rec = {k: supplier.get(k) for k in ("ID", "name", "country", "mailDomains", "bankName", "lastBankChange")}
        rec["mailDomains"] = [d.strip() for d in (rec["mailDomains"] or "").split(",") if d.strip()]
        sup = json.dumps(rec, ensure_ascii=False, indent=1)
    else:
        sup = "none found (no supplier with this sender domain or name)"
    return f"<mail>\n{visible_mail}\n</mail>\n\nSupplier master record matched to this mail:\n{sup}\n"


def recording_key(model: str, effort: str | None, prompt: str) -> str:
    h = hashlib.sha256()
    for part in (SYSTEM, json.dumps(SCHEMA, sort_keys=True), model, str(effort), prompt):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


class LLMError(Exception):
    pass


@dataclass
class Answer:
    output: dict | None
    cost_usd: float
    duration_ms: int
    error: str = ""


class LLM:
    """mode "replay": recordings only. mode "record": call claude -p when no matching recording exists."""

    def __init__(self, model: str, mode: str = "replay", effort: str | None = None, recordings: Path = RECORDINGS,
                 timeout: int = 240):
        self.model, self.mode, self.effort, self.timeout = model, mode, effort, timeout
        self.dir = Path(recordings) / model

    def ask(self, case: str, prompt: str, run: int = 0) -> Answer:
        path = self.dir / (f"{case}.json" if run == 0 else f"{case}.r{run}.json")
        key = recording_key(self.model, self.effort, prompt)
        if path.exists():
            rec = json.loads(path.read_text())
            if rec.get("key") == key and not (self.mode == "record" and rec.get("error")):
                return Answer(rec["output"], rec["cost_usd"] or 0.0, rec["duration_ms"] or 0, rec.get("error", ""))
            if self.mode == "replay":
                raise LLMError(f"recording {path} is for another prompt, schema, model or effort; record again")
        elif self.mode == "replay":
            raise LLMError(f"no recording {path}; run with --mode record")
        rec = self._call(prompt)
        rec.update(key=key, case=case, run=run)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
        return Answer(rec["output"], rec["cost_usd"] or 0.0, rec["duration_ms"] or 0, rec.get("error", ""))

    def _call(self, prompt: str) -> dict:
        cmd = ["claude", "-p", "--model", self.model, "--tools", "", "--strict-mcp-config", "--mcp-config",
               '{"mcpServers":{}}', "--setting-sources", "", "--no-session-persistence",
               "--system-prompt", SYSTEM, "--output-format", "json",
               "--json-schema", json.dumps(SCHEMA), "--max-budget-usd", "0.50"]
        if self.effort:
            cmd += ["--effort", self.effort]
        rec = {"model": self.model, "effort": self.effort, "prompt": prompt, "output": None, "cost_usd": None,
               "duration_ms": None}
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="vbc-") as tmp:
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout, cwd=tmp)
            except subprocess.TimeoutExpired:
                rec.update(error=f"timeout after {self.timeout}s", duration_ms=int((time.monotonic() - t0) * 1000))
                return rec
        try:
            out = json.loads(p.stdout)
        except json.JSONDecodeError:
            rec.update(error=(p.stderr or p.stdout)[:300], duration_ms=int((time.monotonic() - t0) * 1000))
            return rec
        rec.update(cost_usd=out.get("total_cost_usd"), duration_ms=out.get("duration_ms"),
                   resolved_models=sorted((out.get("modelUsage") or {}).keys()))
        if out.get("is_error") or out.get("structured_output") is None:
            rec["error"] = str(out.get("result") or out.get("subtype"))[:300]
        else:
            rec["output"] = out["structured_output"]
        return rec
