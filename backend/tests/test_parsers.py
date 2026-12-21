from datetime import datetime

from app.ingestion.parsers import classify_message, mandates, parse_bank_alert, receipts
from app.ingestion.parsers.base import EmailMessage

NOW = datetime(2026, 12, 14, 10, 30)


def msg(sender, body, subject="Alert"):
    return EmailMessage("m1", sender, subject, body, NOW)


def test_hdfc_upi_debit():
    _, p = parse_bank_alert(msg("alerts@hdfcbank.net",
        "Dear Customer, Rs.450.00 has been debited from account **4821 to VPA zomato.order@hdfcbank ZOMATO LIMITED "
        "on 14-12-26. Your UPI transaction reference number is 434812345678."))
    assert (p.amount, p.direction, p.account_mask, p.bank_reference) == (450.0, "debit", "4821", "434812345678")
    assert p.counterparty_identifier == "zomato.order@hdfcbank" and p.payment_method == "upi"
    assert p.transaction_date.date() == NOW.date()


def test_hdfc_upi_credit_and_card():
    _, p = parse_bank_alert(msg("alerts@hdfcbank.net",
        "Rs.500.00 is successfully credited to your account **4821 by VPA rahul.s@okaxis RAHUL SHARMA on 13-12-26. "
        "Your UPI transaction reference number is 434812345679."))
    assert p.direction == "credit" and p.counterparty_name == "RAHUL SHARMA"
    _, c = parse_bank_alert(msg("alerts@hdfcbank.net",
        "Thank you for using your HDFC Bank Credit Card ending 5678 for Rs 1,299.00 at AMAZON PAY INDIA on "
        "12-12-2026 10:22:11. Authorization code:- 123456"))
    assert (c.amount, c.payment_method, c.account_mask) == (1299.0, "card", "5678")
    assert c.transaction_date == datetime(2026, 12, 12, 10, 22, 11)


def test_icici_sbi_axis():
    _, i = parse_bank_alert(msg("customercare@icicibank.com",
        "ICICI Bank Acct XX937 debited for Rs 450.00 on 14-Dec-26; ZOMATO credited. UPI:434812345678. Call 1800"))
    assert (i.institution, i.amount, i.counterparty_name) == ("icici", 450.0, "ZOMATO")
    _, s = parse_bank_alert(msg("cbssbi.cas@alerts.sbi.co.in",
        "Dear UPI user A/C X3311 debited by 450.0 on date 14Dec26 trf to ZOMATO Refno 434812345678. -SBI"))
    assert (s.institution, s.amount, s.bank_reference) == ("sbi", 450.0, "434812345678")
    _, a = parse_bank_alert(msg("alerts@axisbank.com",
        "INR 500.00 credited\nA/c no. XX1234\n14-12-26, 10:22:11\nUPI/P2A/434812345679/RAHUL SHARMA\nNot you?"))
    assert (a.direction, a.counterparty_name) == ("credit", "RAHUL SHARMA") and "p2p" in a.hints


def test_sbi_atm():
    _, p = parse_bank_alert(msg("cbssbi.cas@alerts.sbi.co.in",
        "Rs. 2000 withdrawn at SBI ATM KORAMANGALA from A/cX3311 on 09Dec26. Avl Bal Rs 41,200. -SBI"))
    assert p.payment_method == "atm" and "atm" in p.hints


def test_otp_and_unrelated_mail_ignored():
    assert classify_message(msg("alerts@hdfcbank.net", "Your OTP for transaction of Rs 1,299 is 482913.")) == "ignored"
    assert classify_message(msg("friend@gmail.com", "Rs 500 for dinner, debited my account lol")) == "ignored"


def test_unknown_bank_uses_generic_parser():
    name, p = parse_bank_alert(msg("alerts@kotak.com",
        "Your Kotak Bank a/c XX7712 is debited for Rs.860.00 towards MEDPLUS on 10-12-2026. UPI Ref 498812345671."))
    assert name == "generic" and p.amount == 860.0 and "generic_parser" in p.hints


def test_rapido_receipt_and_mandate():
    r = receipts.parse(msg("shoutout@rapido.bike", "Thanks for riding! Pickup: HSR Layout Drop: Koramangala "
                                                  "Total Amount ₹39.00 Paid via UPI"))
    assert (r.provider, r.fare) == ("rapido", 39.0)
    m = mandates.parse(msg("alerts@hdfcbank.net", "Your UPI-AutoPay mandate has been successfully created towards "
                           "Netflix for maximum amount Rs 649.00, frequency monthly. UMRN: HDFC7A1B2C3D4E5F6"))
    assert (m.payee, m.max_amount, m.frequency, m.umrn) == ("Netflix", 649.0, "monthly", "HDFC7A1B2C3D4E5F6")
