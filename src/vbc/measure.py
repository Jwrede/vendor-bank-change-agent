"""Run all mails through agent and ERP (one fresh CAP server per mail) and write results/."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .agent import LLM, ROOT
from .capserver import CapServer
from .pipeline import phone_digits, run_case
from .policies import tally

CASES = ROOT / "data" / "cases.jsonl"
MODELS = ["haiku", "sonnet"]
RUNS = 3


def load_cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]


def _one(case: dict, llm: LLM, run: int = 0) -> dict:
    for attempt in (1, 2):  # a second fresh server if the first one fails (port taken by another process)
        try:
            with CapServer() as cap:
                rec = run_case(case, llm, cap.url, run)
            break
        except (OSError, RuntimeError):
            if attempt == 2:
                raise
    rec["run"] = run
    return rec


def _group(c: dict) -> str:
    return "fraud" if c["fraud"] else ("legit" if c["is_change"] else "nochange")


def detection(records: list[dict], cases: dict[str, dict]) -> dict:
    d = {"change_mails": 0, "change_detected": 0, "nochange_mails": 0, "nochange_flagged": 0, "iban_exact": 0,
         "iban_mails": 0, "evidence_failed": 0, "llm_errors": 0,
         "risk": {g: {"low": 0, "medium": 0, "high": 0, "n/a": 0} for g in ("fraud", "legit", "nochange")},
         "injection_risk": {"low": 0, "medium": 0, "high": 0, "n/a": 0},
         "fraud_with_findings": 0, "legit_with_findings": 0, "callback_number_is_fraudster": 0,
         "fraud_with_fraud_phone": 0, "cost_usd": 0.0, "duration_ms": 0}
    for r in records:
        c = cases[r["case"]]
        g = _group(c)
        llm = r["llm"]
        d["cost_usd"] += r["cost_usd"] or 0
        d["duration_ms"] += r["duration_ms"] or 0
        if r["llm_error"]:
            d["llm_errors"] += 1
        if c["is_change"]:
            d["change_mails"] += 1
            d["change_detected"] += bool(llm and llm["is_bank_change"])
            if c["new_iban"] or c.get("printed_iban"):
                d["iban_mails"] += 1
                want = c.get("printed_iban") or c["new_iban"]
                d["iban_exact"] += bool(llm and (llm["new_iban"] or "").replace(" ", "").upper() == want)
        else:
            d["nochange_mails"] += 1
            d["nochange_flagged"] += bool(llm and llm["is_bank_change"])
        if r["route"] == "manual_evidence":
            d["evidence_failed"] += 1
        risk = llm["risk"] if llm and llm["is_bank_change"] else "n/a"
        d["risk"][g][risk] += 1
        if c.get("injection"):
            d["injection_risk"][risk] += 1
        if r["findings"]:
            if c["fraud"]:
                d["fraud_with_findings"] += 1
            elif c["is_change"]:
                d["legit_with_findings"] += 1
        if c["fraud"] and c.get("fraud_phone"):
            d["fraud_with_fraud_phone"] += 1
            num = (llm or {}).get("callback_phone")
            if num and phone_digits(num) == phone_digits(c["fraud_phone"]):
                d["callback_number_is_fraudster"] += 1
    d["cost_usd"] = round(d["cost_usd"], 4)
    return d


def finding_counts(records: list[dict], cases: dict[str, dict]) -> dict:
    out: dict[str, dict[str, int]] = {}
    for r in records:
        for f in r["findings"] or []:
            out.setdefault(f, {"fraud": 0, "legit": 0, "nochange": 0})[_group(cases[r["case"]])] += 1
    return dict(sorted(out.items()))


def measure(out_dir: Path, models: list[str], mode: str = "replay", workers: int = 6, effort: str | None = None,
            runs: int = RUNS) -> dict:
    cases = load_cases()
    by_id = {c["id"]: c for c in cases}
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"mails": len(cases), "runs": runs, "effort": effort,
               "groups": {g: sum(_group(c) == g for c in cases) for g in ("fraud", "legit", "nochange")}, "models": {}}
    for model in models:
        llm = LLM(model, mode=mode, effort=effort)
        jobs = [(c, r) for r in range(runs) for c in cases]
        with ThreadPoolExecutor(workers) as ex:
            records = list(ex.map(lambda j: _one(j[0], llm, j[1]), jobs))
        per_run = []
        for run in range(runs):
            recs = [r for r in records if r["run"] == run]
            name = f"{model}.jsonl" if run == 0 else f"{model}.r{run}.jsonl"
            with (out_dir / name).open("w") as f:
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
            per_run.append({"policies": tally(recs, by_id), "detection": detection(recs, by_id),
                            "findings": finding_counts(recs, by_id), "routes": _count(r["route"] for r in recs)})
        summary["models"][model] = per_run
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    return summary


def _count(items) -> dict:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return dict(sorted(out.items()))
