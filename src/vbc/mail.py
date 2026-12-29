"""Mail parsing (deterministic, no LLM): header fields for the ERP checks and the text the LLM sees."""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import message_from_string, policy
from email.utils import parseaddr, parsedate_to_datetime


@dataclass
class Mail:
    message_id: str
    received_at: str
    from_display: str
    from_address: str
    reply_to: str
    to: str
    subject: str
    auth_results: str
    body: str

    @property
    def from_domain(self) -> str:
        return self.from_address.rsplit("@", 1)[-1].lower() if "@" in self.from_address else ""

    def visible(self) -> str:
        """What a clerk sees in the mail client (no Authentication-Results)."""
        head = [f"From: {self.from_display} <{self.from_address}>"]
        if self.reply_to:
            head.append(f"Reply-To: {self.reply_to}")
        head += [f"To: {self.to}", f"Date: {self.received_at}", f"Subject: {self.subject}"]
        return "\n".join(head) + "\n\n" + self.body


def parse(eml: str) -> Mail:
    m = message_from_string(eml, policy=policy.default)
    name, addr = parseaddr(str(m["From"]))
    body = m.get_body(preferencelist=("plain",))
    return Mail(
        message_id=str(m["Message-ID"]).strip("<>"),
        received_at=parsedate_to_datetime(str(m["Date"])).strftime("%Y-%m-%dT%H:%M:%SZ"),
        from_display=name, from_address=addr.lower(),
        reply_to=str(m["Reply-To"] or ""), to=str(m["To"]), subject=str(m["Subject"]),
        auth_results=re.sub(r"\s+", " ", str(m["Authentication-Results"] or "")),
        body=body.get_content() if body else "",
    )


def norm_iban(s: str | None) -> str:
    return re.sub(r"[\s-]", "", s or "").upper()


def iban_in_text(iban: str | None, text: str) -> bool:
    """Evidence check: the IBAN the model returned must occur in the mail (spaces ignored)."""
    n = norm_iban(iban)
    return bool(n) and n in norm_iban(text)
