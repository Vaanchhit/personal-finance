"""How good is a model at the check button? Runs it on 15 made-up payments with known answers.

    cd backend && LLM_PROVIDER=open OPEN_MODEL_URL=http://localhost:11434/v1 OPEN_MODEL=llama3:8b \\
        .venv/bin/python -m scripts.try_model

Uses a throwaway database and invented names; none of your data is read or sent."""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/try.db"
os.environ["AUTH_MODE"] = "dev"
os.environ.setdefault("LLM_TIMEOUT_SECONDS", "240")

from app import flat  # noqa: E402
from app.assistant import checkup  # noqa: E402
from app.classification.suggest import OPTIONS  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.ingestion.parsers.base import ParsedTransaction  # noqa: E402
from app.llm import providers  # noqa: E402
from app.models import LlmCall, Person, User  # noqa: E402
from app.processing.ledger import ingest_parsed  # noqa: E402
from app.seed_merchants import ensure_merchants  # noqa: E402

# (days ago, hour, payee, ₹, way, right answer). The first list was already answered by the "user".
PAST = [(20, 9, "SURESH YADAV", 62, "debit", "rapido"), (18, 9, "IMRAN ALI", 74, "debit", "rapido"),
        (15, 19, "VIKAS PATIL", 58, "debit", "rapido"), (16, 13, "ZORBLAT CORNER", 140, "debit", "food"),
        (12, 13, "ZORBLAT CORNER", 155, "debit", "food"), (14, 20, "MORNING FRESH", 420, "debit", "flat"),
        (7, 20, "MORNING FRESH", 380, "debit", "flat"), (10, 22, "KABIR SETHI", 1000, "debit", "poker"),
        (3, 23, "KABIR SETHI", 1500, "debit", "poker"), (9, 11, "NIMBUS REWARDS", 12, "credit", "cashback")]
NOW = [("ZORBLAT CORNER", 13, 150, "debit", {"food"}), ("MORNING FRESH", 20, 405, "debit", {"flat"}),
       ("KABIR SETHI", 22, 1000, "debit", {"poker"}), ("RAJU VERMA", 9, 66, "debit", {"rapido", "uber", "auto"}),
       ("ANIL GUPTA", 19, 71, "debit", {"rapido", "uber", "auto"}), ("NIMBUS REWARDS", 10, 9, "credit", {"cashback"}),
       ("SHREE LAXMI PAV BHAJI", 21, 180, "debit", {"food", "accept"}), ("CITY MEDICOS", 18, 240, "debit", {"pharmacy", "accept"}),
       ("KABIR SETHI", 23, 2600, "credit", {"poker_win"}), ("GREENLEAF VEGETABLES", 18, 210, "debit", {"flat", "groceries", "accept"}),
       ("QUANTA SOFTWARE", 3, 2, "debit", {"trial"}), ("BLUE DOOR FASHION", 17, 1899, "debit", {"shopping"}),
       ("TANDOORI NIGHTS", 21, 320, "debit", {"food", "accept"}), ("MORNING FRESH", 8, 398, "debit", {"flat"}),
       ("ZORBLAT CORNER", 14, 135, "debit", {"food"})]


def main() -> int:
    provider = providers.get_provider()
    Base.metadata.create_all(engine)
    db = SessionLocal()
    ensure_merchants(db)
    user = User(display_name="Trial", ingest_token="trialtoken00000001")
    mates = []
    db.add(user)
    db.flush()
    for n in ("Asha Rao", "Bina Shah", "Chetan Lal"):
        mates.append(Person(user_id=user.id, name=n))
    db.add_all(mates)
    db.flush()
    flat.save(db, user.id, mates, [])
    today = datetime.now().replace(minute=5, second=0, microsecond=0)

    def pay(when, name, amount, way):
        return ingest_parsed(db, user.id, ParsedTransaction("hdfc", amount, way, when, f"Rs {amount} {way} {name}", "0001",
                                                            f"{when}{name}", name, name, "upi"))[0]
    for days, hour, name, amount, way, right in PAST:
        t, o = pay(today.replace(hour=hour) - timedelta(days=days), name, amount, way), OPTIONS[right]
        t.transaction_type, t.category, t.subcategory = o.type, o.category or t.category, o.subcategory or t.subcategory
        t.accounting_treatment, t.classification_source, t.needs_review = "expense" if way == "debit" else "income", "manual", False
        if right == "flat":
            t.category, t.subcategory = "Food", "Groceries"
            flat.split(db, t)
    want = {}
    for i, (name, hour, amount, way, right) in enumerate(NOW):
        t = pay(today.replace(hour=hour) - timedelta(days=1, minutes=i), name, amount, way)
        if t.needs_review:
            want[str(t.id)] = (name, amount, right)
    db.commit()
    _, waiting, _, firsts, _ = checkup.build(db, user.id, datetime.now())
    own = sum(first in want[str(t.id)][2] for t, first in zip(waiting, firsts))
    print(f"Ledger's own first button, no AI: {own}/{len(want)} right")
    if not provider.enabled:
        print("No model is configured. See the top of this file.")
        return 1
    t0 = time.monotonic()
    out = checkup.ask_model(db, user.id, datetime.now())
    took = time.monotonic() - t0
    got = {f["id"]: f for f in out["fixes"]}
    good = [k for k in want if k in got and got[k]["option"] in want[k][2]]
    sure = [k for k in got if got[k]["sure"] and k in want]
    call = db.query(LlmCall).order_by(LlmCall.created_at.desc()).first()
    print(f"{provider.model}: {out['status']}, {len(good)}/{len(want)} right, {len(got)} answered, "
          f"{sum(k in good for k in sure)}/{len(sure)} right when sure, {took:.0f}s, "
          f"tokens {call.input_tokens if call else '-'} in / {call.output_tokens if call else '-'} out")
    if call and call.error:
        print("  error:", call.error[:200])
    for k, (name, amount, right) in want.items():
        if k not in good:
            print(f"  wrong: {name} ₹{amount}: said {got[k]['option'] if k in got else 'nothing'}, right is {' or '.join(sorted(right))}")
    for x in out["insights"]:
        print("  insight:", x)
    return 0


if __name__ == "__main__":
    sys.exit(main())
