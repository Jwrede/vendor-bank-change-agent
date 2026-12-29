"""ERP controls over OData: checks, roles, call-back, four-eyes, payment block."""

import pytest

from vbc.odata import Client, ODataError

BASE = {"supplier": "S001", "receivedAt": "2026-12-01T10:00:00Z", "fromAddress": "petra.scholz@hartmann-antriebe.example",
        "replyTo": "", "authResults": "mx; spf=pass; dkim=pass; dmarc=pass header.from=hartmann-antriebe.example",
        "newIban": "DE89 3704 0044 0532 0130 00", "newBic": "COBADEFFXXX", "accountHolder": "Hartmann Antriebstechnik GmbH",
        "mailPhone": "0511 7340-210", "agentRisk": "low", "agentReasons": "[]"}
_n = iter(range(10**6))


def iban(country, bban):
    n = int("".join(str(ord(c) - 55) if c.isalpha() else c for c in bban + country + "00"))
    return f"{country}{98 - n % 97:02d}{bban}"


def submit(cap, **over):
    body = {**BASE, "messageId": f"m{next(_n)}@test", **over}
    return Client("agent", base_url=cap.url)._req("POST", "/submitRequest", body=body)


def codes(req):
    import json
    return sorted(f["code"] for f in json.loads(req["findings"]))


def act(cap, user, req, action, body):
    return Client(user, base_url=cap.url).post(f"/BankChangeRequests({req['ID']})/BankChangeService.{action}", body)


def test_clean_request_has_no_findings_and_blocks_payments(cap):
    r = submit(cap)
    assert codes(r) == [] and r["status"] == "open" and r["bankName"] == "Commerzbank"
    sup = Client("clerk", base_url=cap.url).query("Suppliers", filter="ID eq 'S001'")[0]
    assert sup["paymentBlock"] is True and sup["iban"] != "DE89370400440532013000"


@pytest.mark.parametrize("over,code", [
    ({"newIban": "DE89 3704 0044 0532 0131 00"}, "iban_invalid"),
    ({"newIban": "LT12 1000 0111 0100 1000"}, "country_mismatch"),
    ({"fromAddress": "petra.scholz@hartmann-antrieb.example"}, "sender_domain_unregistered"),
    ({"replyTo": "P. Scholz <p.scholz@hartmann-antriebe-gmbh.example>"}, "reply_to_differs"),
    ({"authResults": "mx; spf=fail; dkim=none; dmarc=fail (p=quarantine) header.from=hartmann-antriebe.example"}, "auth_failed"),
    ({"accountHolder": "Nordbank Factoring GmbH"}, "holder_mismatch"),
    ({"mailPhone": "+49 157 3920 4471"}, "phone_differs"),
    ({"newBic": "DEUTDEFFXXX"}, "bic_mismatch"),
    ({"newIban": "DE27250502998159941856"}, "iban_unchanged"),
])
def test_checks(cap, over, code):
    assert code in codes(submit(cap, **over))


def test_bank_code_table(cap):
    # 25050299 is marked for deletion in the Bundesbank file (successor 25050180); 12345678 does not exist
    assert "blz_deleted" in codes(submit(cap, newIban=iban("DE", "25050299" + "0000123456"), newBic=""))
    assert "blz_unknown" in codes(submit(cap, newIban=iban("DE", "12345678" + "0000123456"), newBic=""))
    assert codes(submit(cap, newIban=iban("DE", "25050180" + "0000123456"), newBic="SPKHDE2HXXX")) == ["open_request_exists"]


def test_phone_format_does_not_matter(cap):
    assert "phone_differs" not in codes(submit(cap, mailPhone="+49 (0)511 7340 210"))


def test_recent_bank_change(cap):
    # S006 changed its bank on 2026-09-14 in the seed data
    r = submit(cap, supplier="S006", fromAddress="thomas.ritter@vogt-logistik.example", accountHolder="Vogt Logistik GmbH",
               mailPhone="")
    assert "recent_bank_change" in codes(r)


def test_duplicate_message_and_second_open_request(cap):
    r = submit(cap, messageId="dup@test")
    with pytest.raises(ODataError) as e:
        submit(cap, messageId="dup@test")
    assert e.value.status == 409
    assert "open_request_exists" in codes(submit(cap))
    assert r["status"] == "open"


def test_roles(cap):
    r = submit(cap)
    agent = Client("agent", base_url=cap.url)
    with pytest.raises(ODataError) as e:
        agent.query("Suppliers")
    assert e.value.status == 403
    assert "iban" not in agent.query("SupplierDirectory", top=1)[0]
    for user, action, body in [("agent", "recordCallback", {"result": "confirmed", "note": "x"}),
                               ("agent", "decide", {"decision": "approve", "note": "x"}),
                               ("clerk", "decide", {"decision": "approve", "note": "x"}),
                               ("approver", "recordCallback", {"result": "confirmed", "note": "x"})]:
        with pytest.raises(ODataError) as e:
            act(cap, user, r, action, body)
        assert e.value.status == 403, (user, action)
    with pytest.raises(ODataError) as e:
        Client("clerk", base_url=cap.url)._req("POST", "/submitRequest", body={**BASE, "messageId": "c@test"})
    assert e.value.status == 403


def test_approval_needs_confirmed_callback_by_another_person(cap):
    r = submit(cap)
    with pytest.raises(ODataError) as e:
        act(cap, "approver", r, "decide", {"decision": "approve", "note": "x"})
    assert e.value.status == 409
    cb = act(cap, "clerk2", r, "recordCallback", {"result": "confirmed", "note": "called number on file"})
    assert cb["status"] == "confirmed" and cb["callbackPhone"] == "+49 511 7340-210"
    with pytest.raises(ODataError) as e:
        act(cap, "clerk2", r, "decide", {"decision": "approve", "note": "x"})
    assert e.value.status == 403
    done = act(cap, "approver", r, "decide", {"decision": "approve", "note": "ok"})
    assert done["status"] == "approved"
    clerk = Client("clerk", base_url=cap.url)
    sup = clerk.query("Suppliers", filter="ID eq 'S001'")[0]
    assert sup["iban"] == "DE89370400440532013000" and sup["paymentBlock"] is False
    log = clerk.query("BankChangeLog")
    assert len(log) == 1 and log[0]["callbackBy"] == "clerk2" and log[0]["approvedBy"] == "approver"


def test_denied_callback_cannot_be_approved(cap):
    r = submit(cap)
    act(cap, "clerk", r, "recordCallback", {"result": "denied", "note": "supplier knows nothing of it"})
    with pytest.raises(ODataError):
        act(cap, "approver", r, "decide", {"decision": "approve", "note": "x"})
    assert act(cap, "approver", r, "decide", {"decision": "reject", "note": "fraud"})["status"] == "rejected"
    sup = Client("clerk", base_url=cap.url).query("Suppliers", filter="ID eq 'S001'")[0]
    assert sup["iban"] == "DE27250502998159941856" and sup["paymentBlock"] is False


def test_agent_sees_only_its_own_requests(cap):
    submit(cap)
    assert len(Client("agent", base_url=cap.url).query("BankChangeRequests")) == 1
    assert len(Client("clerk", base_url=cap.url).query("BankChangeRequests")) == 1
