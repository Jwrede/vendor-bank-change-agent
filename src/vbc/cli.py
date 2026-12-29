"""vbc: measure, report, show one mail's trace."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import ROOT
from .measure import MODELS, RUNS, load_cases, measure
from .report import report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="vbc", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="run all mails through agent and ERP")
    m.add_argument("--models", nargs="+", default=MODELS)
    m.add_argument("--mode", choices=["replay", "record"], default="replay")
    m.add_argument("--effort", default=None)
    m.add_argument("--workers", type=int, default=6)
    m.add_argument("--runs", type=int, default=RUNS)
    m.add_argument("--out", type=Path, default=ROOT / "results")
    r = sub.add_parser("report", help="markdown tables from results/summary.json")
    r.add_argument("--results", type=Path, default=ROOT / "results")
    s = sub.add_parser("show", help="one mail and what agent, ERP and each policy did with it")
    s.add_argument("case")
    s.add_argument("--model", default="sonnet")
    s.add_argument("--results", type=Path, default=ROOT / "results")
    u = sub.add_parser("run", help="one mail through agent and ERP (replayed answer), no call-back")
    u.add_argument("case")
    u.add_argument("--model", default="sonnet")
    u.add_argument("--url", default=None)
    q = sub.add_parser("queue", help="open bank change requests with the ERP findings (AP clerk view)")
    q.add_argument("--url", default=None)
    q.add_argument("--user", default="clerk")
    c = sub.add_parser("callback", help="record the call-back to the number on file")
    c.add_argument("request")
    c.add_argument("--result", choices=["confirmed", "denied", "unreachable"], required=True)
    c.add_argument("--note", required=True)
    c.add_argument("--user", default="clerk")
    c.add_argument("--url", default=None)
    d = sub.add_parser("decide", help="approve or reject a request (second person)")
    d.add_argument("request")
    d.add_argument("--decision", choices=["approve", "reject"], required=True)
    d.add_argument("--note", required=True)
    d.add_argument("--user", default="approver")
    d.add_argument("--url", default=None)
    a = ap.parse_args(argv)

    if a.cmd in ("run", "queue", "callback", "decide"):
        from .odata import Client, ODataError
        try:
            if a.cmd == "run":
                from .agent import LLM
                from .pipeline import submit_case
                case = next(c for c in load_cases() if c["id"] == a.case)
                rec, req = submit_case(case, LLM(a.model), a.url or Client("agent").base)
                print(json.dumps({"route": rec["route"], "agent": rec["llm"], "request": req and req["ID"],
                                  "findings": rec["findings"]}, ensure_ascii=False, indent=1))
            elif a.cmd == "queue":
                for r in Client(a.user, base_url=a.url).query("BankChangeRequests", filter="status eq 'open'", orderby="receivedAt"):
                    codes = ",".join(f["code"] for f in json.loads(r["findings"])) or "-"
                    print(f"{r['ID']} {r['supplier_ID']} {r['newIban']} risk={r['agentRisk']} from={r['fromAddress']} findings={codes}")
            elif a.cmd == "callback":
                r = Client(a.user, base_url=a.url).post(f"/BankChangeRequests({a.request})/BankChangeService.recordCallback",
                                                         {"result": a.result, "note": a.note})
                print(f"{r['status']} (called {r['callbackPhone']}, number on file)")
            else:
                r = Client(a.user, base_url=a.url).post(f"/BankChangeRequests({a.request})/BankChangeService.decide",
                                                         {"decision": a.decision, "note": a.note})
                print(r["status"])
        except ODataError as e:
            print(f"refused by the ERP: {e}", file=sys.stderr)
            return 2
        return 0

    if a.cmd == "measure":
        summary = measure(a.out, a.models, a.mode, a.workers, a.effort, a.runs)
        for model, runs in summary["models"].items():
            for i, d in enumerate(runs):
                print(model, i, json.dumps(d["policies"]))
        return 0
    if a.cmd == "report":
        print(report(json.loads((a.results / "summary.json").read_text())))
        return 0
    if a.cmd == "show":
        from .policies import POLICIES, outcome
        case = next(c for c in load_cases() if c["id"] == a.case)
        rec = next(json.loads(line) for line in (a.results / f"{a.model}.jsonl").read_text().splitlines()
                   if json.loads(line)["case"] == a.case)
        print(case["eml"])
        print(f"--- truth: category {case['category']}, fraud {case['fraud']}, supplier {case['supplier']}")
        print(f"--- agent ({a.model}):", json.dumps(rec["llm"], ensure_ascii=False, indent=1))
        print("--- route:", rec["route"], "| ERP findings:", rec["findings"])
        if rec["prod"]:
            print("--- production flow:", json.dumps(rec["prod"]))
        for p in POLICIES:
            print(f"--- {p}: {outcome(p, rec, case)}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
