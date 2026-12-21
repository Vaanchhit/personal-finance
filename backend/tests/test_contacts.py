"""Contacts import (vCard / CSV), dedupe and fuzzy payee→contact linking."""
from datetime import datetime

from app.config import get_settings
from app.ingestion.parsers.base import EmailMessage
from app.ingestion.pipeline import ingest_email
from app.models import Person, PersonIdentifier, Transaction
from app.people.contacts import parse_csv, parse_vcard
from app.people.names import best_match, similarity

VCF = """BEGIN:VCARD
VERSION:3.0
FN:Riya Kapoor (College)
N:Kapoor;Riya;;;
TEL;TYPE=CELL:+91 98200 11111
EMAIL:riya@example.com
END:VCARD
BEGIN:VCARD
VERSION:4.0
FN:Ravi Kumar Sharma
TEL:09820022222
NOTE:Landlord\\, pays on the 5th
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:Asha
  Mehta
TEL:+919820033333
END:VCARD
BEGIN:VCARD
VERSION:3.0
TEL:+919820044444
END:VCARD
"""
CSV = """Name,Given Name,Family Name,Phone 1 - Value,E-mail 1 - Value
,Riya,Kapoor,+91 98200 11111,
Kabir Shah,,,98200 55555,kabir@example.com
"""


def kotak_credit(db, user, mid, name, ref, amount=800):
    body = ("Hi 811 Customer,\nYou've received a UPI Credit in your Kotak A/c (XX1234).\n\nHere's the summary of your "
            f"transaction:\nDate: 10-Dec-26\nAmount: ₹{amount}.00\nSender: {name}\nUPI Reference Number (RRN): {ref}")
    ingest_email(db, user.id, EmailMessage(mid, "no-reply@kotak.com", "UPI Credit Alert", body,
                                           datetime(2026, 12, 10, 12)))
    return db.query(Transaction).filter_by(bank_reference=ref).one()


def test_vcard_parsing():
    cs = parse_vcard(VCF)
    assert [c.name for c in cs] == ["Riya Kapoor (College)", "Ravi Kumar Sharma", "Asha Mehta", ""]   # RFC 6350 folding
    assert cs[0].phones == ["+91 98200 11111"] and cs[0].emails == ["riya@example.com"]


def test_csv_parsing_google_export():
    cs = parse_csv(CSV)
    assert [c.name for c in cs] == ["Riya Kapoor", "Kabir Shah"]
    assert cs[1].emails == ["kabir@example.com"]


def test_name_similarity():
    assert similarity("RIYA KAPOOR", "Riya Kapoor (College)") == 1.0
    assert similarity("KAPOOR RIYA", "Riya Kapoor") == 1.0
    assert similarity("R KAPOOR", "Riya Kapoor") >= 0.88
    assert similarity("ASHA MEHATA", "Asha Mehta") >= 0.88            # bank typo
    assert similarity("ASHA", "Asha Mehta") == 0                      # a first name alone is not enough
    assert similarity("RIYA SHAH", "Riya Kapoor") < 0.5
    # two equally good contacts: no guess
    assert best_match("R KAPOOR", [(1, "Riya Kapoor"), (2, "Rohan Kapoor")], 0.88) is None


def test_import_dedupes_and_merges(client, db, user):
    r = client.post("/api/people/import", files={"file": ("contacts.vcf", VCF.encode(), "text/vcard")}).json()
    assert (r["added"], r["merged"], r["skipped"], r["total"]) == (3, 0, 1, 4)
    assert r["skipped_reasons"] == {"no usable name": 1}
    r2 = client.post("/api/people/import", files={"file": ("google.csv", CSV.encode(), "text/csv")}).json()
    # Riya is recognised by phone and adds nothing new (skipped, no duplicate person); Kabir is new
    assert (r2["added"], r2["merged"], r2["skipped"]) == (1, 0, 1)
    merge = "BEGIN:VCARD\nFN:Riya J\nTEL:+91 98200 11111\nEMAIL:riya.work@example.com\nEND:VCARD\n"
    r_merge = client.post("/api/people/import", files={"file": ("one.vcf", merge.encode(), "text/vcard")}).json()
    assert r_merge["merged"] == 1      # same phone, new email → merged into the existing person
    assert db.query(Person).filter(Person.name.like("Riya%")).count() == 1
    # importing the same file again changes nothing
    r3 = client.post("/api/people/import", files={"file": ("contacts.vcf", VCF.encode(), "text/vcard")}).json()
    assert r3["added"] == 0 and r3["merged"] == 0
    assert db.query(PersonIdentifier).filter_by(kind="email", value="riya.work@example.com").one().person.name \
        == "Riya Kapoor (College)"
    phone = db.query(PersonIdentifier).filter_by(kind="phone", value="+919820022222").one()
    assert phone.user_id == user.id
    # imported contacts don't clutter the People page until they show up in a transaction
    assert client.get("/api/people").json() == []
    assert len(client.get("/api/people", params={"include_contacts": "true"}).json()) == 4
    assert client.post("/api/people/import", files={"file": ("x.csv", b"foo,bar\n", "text/csv")}).status_code == 422


def test_payee_linked_to_contact_by_fuzzy_name(client, db, user):
    client.post("/api/people/import", files={"file": ("contacts.vcf", VCF.encode(), "text/vcard")})
    t = kotak_credit(db, user, "c1", "RIYA KAPOOR", "500000000001")
    assert t.person_id and t.person.name == "Riya Kapoor (College)"
    assert t.needs_review          # a transfer's type always needs confirming
    u = kotak_credit(db, user, "c2", "ASHA MEHATA", "500000000002")   # bank's spelling differs
    assert u.person.name == "Asha Mehta"
    assert any("matches your contact" in r for r in u.classification_reason)
    v = kotak_credit(db, user, "c3", "VIKRAM NAIR", "500000000003")
    assert v.person_id is None
    names = [p["name"] for p in client.get("/api/people").json()]
    assert "Riya Kapoor (College)" in names and "Kabir Shah" not in names


def test_threshold_is_configurable(db, user, monkeypatch, client):
    client.post("/api/people/import", files={"file": ("contacts.vcf", VCF.encode(), "text/vcard")})
    monkeypatch.setattr(get_settings(), "contact_match_threshold", 0.99)
    t = kotak_credit(db, user, "c1", "ASHA MEHATA", "500000000004")
    assert t.person_id is None


def test_import_relinks_waiting_transactions(client, db, user):
    t = kotak_credit(db, user, "c1", "KABIR SHAH", "500000000005")
    assert t.person_id is None
    r = client.post("/api/people/import", files={"file": ("google.csv", CSV.encode(), "text/csv")}).json()
    assert r["transactions_linked"] == 1
    db.refresh(t)
    assert t.person.name == "Kabir Shah"


def test_identifiers_are_per_user(db, user):
    """Two users may both know the same phone number."""
    from app.models import User
    other = User(display_name="Other")
    db.add(other)
    db.flush()
    for u in (user, other):
        p = Person(user_id=u.id, name="Riya Kapoor")
        db.add(p)
        db.flush()
        db.add(PersonIdentifier(user_id=u.id, person_id=p.id, kind="phone", value="+919820011111"))
    db.commit()
    assert db.query(PersonIdentifier).count() == 2
