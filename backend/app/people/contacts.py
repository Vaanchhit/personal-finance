"""Contact import: vCard 3/4 (iPhone, Google 'vCard' export) and CSV
(Google Contacts CSV, or simple name/phone/email/upi columns).

Imported contacts are merged into people + person_identifiers:
  - a contact whose phone, email or UPI ID is already known joins that person
  - otherwise a person with the same normalised name is reused
  - otherwise a new person is created (source='contacts')
Their names then let the classifier recognise bank payee names."""
import csv
import io
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Person, PersonIdentifier
from ..phones import normalise_phone
from .names import normalise

VPA = re.compile(r"^[\w.\-]{2,}@[a-z][a-z0-9.]{1,}$", re.I)
EMAIL = re.compile(r"^[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+$")


@dataclass
class Contact:
    name: str
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    upis: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- parsing

def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _vunescape(v: str) -> str:
    for esc, char in (("\\,", ","), ("\\;", ";"), ("\\n", " "), ("\\N", " "), ("\\\\", "\\")):
        v = v.replace(esc, char)
    return v.strip()


def parse_vcard(text: str) -> list[Contact]:
    out: list[Contact] = []
    cur: dict | None = None
    for line in _unfold(text):
        if not line.strip():
            continue
        upper = line.upper()
        if upper.startswith("BEGIN:VCARD"):
            cur = {"fn": "", "n": "", "tel": [], "email": [], "upi": []}
            continue
        if upper.startswith("END:VCARD"):
            if cur is not None:
                name = cur["fn"] or " ".join(p for p in reversed(cur["n"].split(";")[:2]) if p).strip()
                # nameless cards are kept so the import summary can report them as skipped
                out.append(Contact(name, cur["tel"], cur["email"], cur["upi"]))
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        key, value = line.split(":", 1)
        prop = key.split(";")[0].split(".")[-1].upper()     # 'item1.TEL;type=CELL' → TEL
        value = _vunescape(value)
        if prop == "FN":
            cur["fn"] = value
        elif prop == "N":
            cur["n"] = value
        elif prop == "TEL":
            cur["tel"].append(value.removeprefix("tel:"))
        elif prop == "EMAIL":
            (cur["upi"] if VPA.match(value) and not EMAIL.match(value) else cur["email"]).append(value)
        elif prop in ("X-UPI", "X-VPA") or (prop == "NOTE" and VPA.search(value or "")):
            cur["upi"].extend(m for m in re.findall(r"[\w.\-]{2,}@[a-z][a-z0-9]+", value, re.I))
    return out


def _col(row: dict, *names: str) -> str:
    for n in names:
        for k, v in row.items():
            if k and k.strip().lower() == n and v:
                return v.strip()
    return ""


def parse_csv(text: str) -> list[Contact]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    out = []
    for row in reader:
        name = _col(row, "name", "full name", "display name", "contact name")
        if not name:
            name = " ".join(p for p in (_col(row, "first name", "given name"), _col(row, "middle name", "additional name"),
                                        _col(row, "last name", "family name")) if p)
        phones, emails, upis = [], [], []
        for k, v in row.items():
            if not k or not v:
                continue
            kl = k.lower()
            values = [x.strip() for x in re.split(r":::|;|\|", v) if x.strip()]
            if "phone" in kl or kl in ("mobile", "number", "tel", "telephone", "whatsapp"):
                if "type" not in kl and "label" not in kl:
                    phones += values
            elif "mail" in kl and "type" not in kl and "label" not in kl:
                emails += values
            elif kl in ("upi", "vpa", "upi id", "upi_id"):
                upis += values
        if name.strip():
            out.append(Contact(name.strip(), phones, emails, upis))
    return out


def parse_file(filename: str, data: bytes) -> list[Contact]:
    text = data.decode("utf-8", "ignore")
    if filename.lower().endswith((".vcf", ".vcard")) or "BEGIN:VCARD" in text[:2000].upper():
        return parse_vcard(text)
    return parse_csv(text)


# --------------------------------------------------------------------------- import

def _identifiers(c: Contact) -> list[tuple[str, str]]:
    ids = []
    for p in c.phones:
        if (n := normalise_phone(p)):
            ids.append(("phone", n))
    for e in c.emails:
        if EMAIL.match(e.strip()):
            ids.append(("email", e.strip().lower()))
    for u in c.upis:
        if VPA.match(u.strip()):
            ids.append(("upi", u.strip().lower()))
    return list(dict.fromkeys(ids))


def import_contacts(db: Session, user_id, contacts: list[Contact]) -> dict:
    summary = {"added": 0, "merged": 0, "skipped": 0, "total": len(contacts), "skipped_reasons": {}}
    known = {(i.kind, i.value): i.person_id for i in db.scalars(
        select(PersonIdentifier).where(PersonIdentifier.user_id == user_id)).all()}
    people = {p.id: p for p in db.scalars(select(Person).where(Person.user_id == user_id)).all()}
    by_name = {normalise(p.name): p.id for p in people.values() if normalise(p.name)}

    def skip(reason: str):
        summary["skipped"] += 1
        summary["skipped_reasons"][reason] = summary["skipped_reasons"].get(reason, 0) + 1

    for c in contacts:
        norm = normalise(c.name)
        if not norm:
            skip("no usable name")
            continue
        ids = _identifiers(c)
        pid = next((known[i] for i in ids if i in known), None) or by_name.get(norm)
        new_ids = [i for i in ids if i not in known]
        alias = ("name", norm)
        if pid:
            if not new_ids and alias in known:
                skip("already known")
                continue
            summary["merged"] += 1
        else:
            p = Person(user_id=user_id, name=c.name.strip()[:120], source="contacts")
            db.add(p)
            db.flush()
            pid = p.id
            people[pid] = p
            by_name[norm] = pid
            summary["added"] += 1
        for kind, value in new_ids + ([alias] if alias not in known else []):
            db.add(PersonIdentifier(user_id=user_id, person_id=pid, kind=kind, value=value))
            known[(kind, value)] = pid
    db.flush()
    summary["skipped_reasons"] = summary["skipped_reasons"] or None
    return summary
