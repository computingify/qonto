"""Spec 011, avenant du 15/12/2026 : contrat `/sales` tel que livré par GuestFlow. Aucun réseau, noms inventés."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fec  # noqa: E402
import guestflow  # noqa: E402
from test_011_fec import Response, empty_knowledge, tx  # noqa: E402

CONFIG = {"url": "https://gf.example.test", "key": "k", "secret": "s"}
FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sales_2027_09.json")


def fetch(payload, year=2027, month=1):
    return guestflow.fetch_sales(CONFIG, year, month, http_get=lambda *a, **k: Response(200, payload), now_ms=1)


def entry(**extra):
    data = {"journal": "VT", "pieceRef": "VT-1", "date": "2027-01-05", "label": "Resa", "reservationId": None,
            "reservationNumber": None, "ledgerKey": None, "paymentIds": [],
            "client": {"account": "CMARTIN", "label": "MARTIN Jean"},
            "lines": [{"account": "411", "aux": "CMARTIN", "debitCents": 10000, "creditCents": 0},
                      {"account": "70600000", "aux": None, "debitCents": 0, "creditCents": 10000}], "invoice": None}
    data.update(extra)
    return data


def payload(*entries):
    return {"version": 1, "month": "2027-01", "entries": list(entries)}


def planned(sales, gf, txs):
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf, sales=fetch(payload(*sales))["sales"])
    planner.plan(txs, [f"BQ-2701-{n:03d}" for n in range(1, len(txs) + 1)], {})
    return planner


def credit(index, cents, allocations, when="2027-01-20"):
    gf = {f"t{index}": {"state": "reconciled", "allocations": allocations}}
    return gf, tx(index, "credit", cents, "Booking", when=when, id=f"t{index}", operation_type="income")


def letters(planner):
    return {r[13] for r in planner.rows() if r[13]}


# --- Exemple réel -------------------------------------------------------------------------------------------------

def test_real_example_is_parsed_and_written_in_vt():
    with open(FIXTURE, encoding="utf-8") as f:
        data = json.load(f)
    result = guestflow.fetch_sales(CONFIG, 2027, 9, http_get=lambda *a, **k: Response(200, data), now_ms=1)
    assert not result["warnings"]
    first, second = result["sales"]
    assert (first["journal"], first["piece"], first["reservationId"], first["ledgerKey"]) == ("VT", "GF-2027-102-SOLDE-2709", 102, "balance")
    assert first["reservationNumber"] == "GF-2027-102" and first["paymentIds"] == [] and isinstance(first["reservationId"], int)
    assert second["paymentIds"] == ["tr_WDqYK6vllg"]
    debits = {l["account"]: l["debitCents"] for l in first["lines"] if l["debitCents"]}
    assert debits["62270000"] == 19763 and debits["44566000"] == 3952            # commission Airbnb au débit
    for sale in result["sales"]:
        assert sum(l["debitCents"] for l in sale["lines"]) == sum(l["creditCents"] for l in sale["lines"])
    planner = fec.Planner("solio", 2027, 9, empty_knowledge(), sales=result["sales"])
    planner.plan([], [], {})
    rows = planner.rows()
    assert rows and {r[0] for r in rows} == {"VT"}
    assert any(r[4] == "62270000" and r[11] == "197,63" for r in rows)


def test_frozen_hmac_vector():
    assert guestflow.sign("test-accounting-secret", "/connector/accounting/v1/sales?month=2026-12", 1796112000000) == \
        "12a2c0c11b19a1d796fe8e86bb8985b380af3d83183069ea63cdc9be276770af"


# --- Erreurs ------------------------------------------------------------------------------------------------------

def test_503_is_an_unavailable_export_never_an_empty_month():
    response = Response(503, {"error": "JOURNAL_UNAVAILABLE"})
    response.text = '{"error":"JOURNAL_UNAVAILABLE"}'
    with pytest.raises(guestflow.GuestFlowError) as error:
        guestflow.fetch_sales(CONFIG, 2027, 1, http_get=lambda *a, **k: response, now_ms=1)
    assert error.value.title == "Export des ventes GuestFlow indisponible"
    assert "export des ventes indisponible (plugin comptabilité coupé)" in error.value.detail


def test_401_400_and_other_errors():
    with pytest.raises(guestflow.GuestFlowError) as error:
        guestflow.fetch_sales(CONFIG, 2027, 1, http_get=lambda *a, **k: Response(401), now_ms=1)
    assert "refuse la clé ou la signature" in error.value.title
    bad = Response(400)
    bad.text = '{"error":"INVALID_MONTH"}'
    with pytest.raises(guestflow.GuestFlowError) as error:
        guestflow.fetch_sales(CONFIG, 2027, 1, http_get=lambda *a, **k: bad, now_ms=1)
    assert "INVALID_MONTH" in error.value.detail
    refused = Response(409)
    refused.text = "compte boissons manquant"
    with pytest.raises(guestflow.GuestFlowError) as error:
        guestflow.fetch_sales(CONFIG, 2027, 1, http_get=lambda *a, **k: refused, now_ms=1)
    assert "409" in error.value.title and error.value.detail == "compte boissons manquant"


def test_no_pdf_route_is_ever_called():
    urls = []

    def http_get(url, headers, timeout):
        urls.append(url)
        return Response(200, payload(entry(invoice={"number": "F-1", "hasPdf": True})), content=b"%PDF-1.4")
    sale = guestflow.fetch_sales(CONFIG, 2027, 1, http_get=http_get, now_ms=1)["sales"][0]
    assert len(urls) == 1 and "/pdf" not in urls[0] and sale["pdf"] is None
    assert not hasattr(guestflow, "fetch_sale_pdf")


# --- Champs et journal --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [{"journal": None}, {"journal": "V"}, {"journal": "MOLLIE"}, {"journal": "V T"},
                                 {"reservationId": True}, {"reservationId": "12"}])
def test_invalid_journal_or_reservation_drops_the_entry_with_a_warning(bad):
    result = fetch(payload(entry(), entry(pieceRef="VT-2", **bad)))
    assert [s["piece"] for s in result["sales"]] == ["VT-1"] and len(result["warnings"]) == 1
    assert "VT-2" in result["warnings"][0]


def test_planner_never_defaults_a_missing_journal_to_vt():
    sale = fetch(payload(entry()))["sales"][0]
    del sale["journal"]
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), sales=[sale])
    planner.plan([], [], {})
    assert planner.entries == [] and any("journal" in p for p in planner.problems)


# --- Journal Mollie -----------------------------------------------------------------------------------------------

def mollie_entries():
    wait = lambda debit, credit: [{"account": "51120000", "aux": None, "debitCents": debit, "creditCents": credit}]
    moll = entry(journal="MOL", pieceRef="TR1-MOLL-2701", date="2027-01-06", paymentIds=["tr_1"],
                 lines=wait(10000, 0) + [{"account": "411", "aux": "CMARTIN", "debitCents": 0, "creditCents": 10000}])
    fee = entry(journal="MOL", pieceRef="MOLF-2701", date="2027-01-07", client=None, paymentIds=[],
                lines=[{"account": "62700000", "aux": None, "debitCents": 150, "creditCents": 0}] + wait(0, 150))
    payout = entry(journal="MOL", pieceRef="MOLV-2701-A", date="2027-01-10", client=None,
                   lines=[{"account": "51200000", "aux": None, "debitCents": 9850, "creditCents": 0}] + wait(0, 9850))
    return [moll, fee, payout]


def test_mollie_entries_are_written_in_their_journal_molv_is_not():
    sales = [entry(paymentIds=["tr_1"])] + mollie_entries()
    planner = planned(sales, None, [])
    rows = planner.rows()
    assert {(r[0], r[1]) for r in rows} == {("VT", "VENTES"), ("MOL", "MOLLIE")}
    assert {r[8] for r in rows if r[0] == "MOL"} == {"TR1-MOLL-2701", "MOLF-2701"}
    assert not any("MOLV" in r[8] for r in rows)
    numbers = {j: sorted({int(r[2]) for r in rows if r[0] == j}) for j in ("VT", "MOL")}
    assert numbers == {"VT": [1], "MOL": [1, 2]}                       # numérotation continue par journal
    assert fec.JOURNAL_RANK["VT"] < fec.JOURNAL_RANK["MOL"] < fec.JOURNAL_RANK["AC"] < fec.JOURNAL_RANK["BQ"]
    planner.check()                                                    # contrôle de conformité du FEC


def test_molv_recognises_the_qonto_credit_and_imputes_the_waiting_account():
    gf, wrong = credit(1, 9850, [{"client": "Jean Martin", "amountCents": 9850, "paymentId": "tr_1"}], when="2027-01-02")
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-12", id="t2", operation_type="income")
    planner = planned([entry(paymentIds=["tr_1"])] + mollie_entries(), gf, [wrong, payout])
    far, hit = planner.ops                                              # le premier est hors des ±7 jours
    assert far["lines"][0]["compte"] == "411"
    assert hit["state"] == "sure" and [(l["compte"], l["aux"]) for l in hit["lines"]] == [("51120000", "")]
    assert not any("MOLV" in p for p in planner.problems)


def test_molv_without_qonto_credit_is_a_warning_and_a_credit_is_used_once():
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-12", id="t2", operation_type="income")
    twice = mollie_entries() + [entry(journal="MOL", pieceRef="MOLV-2701-B", date="2027-01-11", client=None,
                                      lines=mollie_entries()[2]["lines"])]
    planner = planned(twice, {}, [payout])
    assert sum(1 for op in planner.ops if op["lines"][0]["compte"] == "51120000") == 1
    assert sum("MOLV-2701" in p for p in planner.problems) == 1


# --- Lettrage -----------------------------------------------------------------------------------------------------

def vat_split(**extra):
    """Un paiement, deux écritures (deux taux de TVA), 411 à 60 + 40."""
    first = entry(pieceRef="VT-A", paymentIds=["tr_9"], lines=[
        {"account": "411", "aux": "CMARTIN", "debitCents": 6000, "creditCents": 0},
        {"account": "70600000", "aux": None, "debitCents": 0, "creditCents": 6000}], **extra)
    second = entry(pieceRef="VT-B", paymentIds=["tr_9"], lines=[
        {"account": "411", "aux": "CMARTIN", "debitCents": 4000, "creditCents": 0},
        {"account": "70600010", "aux": None, "debitCents": 0, "creditCents": 4000}], **extra)
    return [first, second]


def test_payment_matching_two_entries_gets_one_letter_on_all():
    gf, c = credit(1, 10000, [{"client": "Jean Martin", "amountCents": 10000, "paymentId": "tr_9"}])
    planner = planned(vat_split(), gf, [c])
    lettered = [r for r in planner.rows() if r[13]]
    assert len(letters(planner)) == 1 and len(lettered) == 3 and {r[6] for r in lettered} == {"CMARTIN"}


def test_credit_without_payment_id_is_joined_on_reservation_and_ledger_key():
    sales = [entry(reservationId=7, ledgerKey="balance", reservationNumber="GF-7")]
    gf, c = credit(1, 10000, [{"client": "Jean Martin", "amountCents": 10000, "paymentId": None,
                               "reservationId": 7, "ledgerKey": "balance"}])
    assert len(letters(planned(sales, gf, [c]))) == 1
    gf, c = credit(1, 10000, [{"client": "Jean Martin", "amountCents": 10000, "paymentId": None,
                               "reservationId": 7, "ledgerKey": "deposit"}])
    assert not letters(planned(sales, gf, [c]))


def test_reservation_number_is_never_used_for_a_join():
    sales = [entry(reservationId=7, ledgerKey="balance", reservationNumber="GF-7")]
    gf, c = credit(1, 10000, [{"client": "Jean Martin", "amountCents": 10000, "reservationNumber": "GF-7",
                               "reservationId": None, "ledgerKey": "balance", "invoice": {"number": "GF-7"}}])
    planner = planned(sales, gf, [c])
    assert not letters(planner)
    assert planner.ops[0]["lines"][0]["keys"] == [("inv", "GF-7")]            # jamais ("res", "GF-7", …)


def test_sums_not_equal_means_no_letter():
    gf, c = credit(1, 9000, [{"client": "Jean Martin", "amountCents": 9000, "paymentId": "tr_9"}])
    assert not letters(planned(vat_split(), gf, [c]))


def test_two_credits_for_one_entry_are_lettered_together():
    sales = [entry(paymentIds=["p1", "p2"])]
    gf1, c1 = credit(1, 3000, [{"client": "Jean Martin", "amountCents": 3000, "paymentId": "p1"}], when="2027-01-03")
    gf2, c2 = credit(2, 7000, [{"client": "Jean Martin", "amountCents": 7000, "paymentId": "p2"}])
    planner = planned(sales, {**gf1, **gf2}, [c1, c2])
    assert len(letters(planner)) == 1 and sum(1 for r in planner.rows() if r[13]) == 3


def test_mollie_link_entry_is_lettered_with_the_sale_sharing_its_payment():
    planner = planned([entry(paymentIds=["tr_1"])] + mollie_entries(), {}, [])
    lettered = [r for r in planner.rows() if r[13]]
    assert len(letters(planner)) == 1 and {r[0] for r in lettered} == {"VT", "MOL"} and len(lettered) == 2
    unequal = mollie_entries()
    unequal[0]["lines"][1]["creditCents"] = 9000
    unequal[0]["lines"][0]["debitCents"] = 9000
    assert not letters(planned([entry(paymentIds=["tr_1"])] + unequal, {}, []))


# --- Relecture : versements Mollie à cheval sur deux mois, option décochée, ex aequo, journaux réservés -------------

def test_molv_of_the_previous_month_recognises_its_credit_without_warning():
    previous = [s for s in fetch(payload(*mollie_entries()))["sales"] if s["piece"].startswith("MOLV-")]
    previous[0]["date"] = "2026-12-31"
    gf, _ = credit(2, 9850, [{"client": "Jean Martin", "amountCents": 9850, "paymentId": "tr_1"}])
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-02", id="t2", operation_type="income")
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf,
                          sales=fetch(payload(entry(journal="MOL", pieceRef="X-MOLL-2701", paymentIds=["tr_2"],
                                                    lines=mollie_entries()[0]["lines"])))["sales"],
                          neighbor_payouts=previous)
    planner.plan([payout], ["BQ-2701-001"], {})
    assert [l["compte"] for l in planner.ops[0]["lines"]] == ["51120000"]   # jamais 411 : « lien payé » l'a crédité
    assert not any("MOLV" in p for p in planner.problems)


def test_neighbor_molv_without_credit_this_month_is_silent():
    previous = [s for s in fetch(payload(*mollie_entries()))["sales"] if s["piece"].startswith("MOLV-")]
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits={}, sales=[], neighbor_payouts=previous)
    planner.plan([], [], {})
    assert not planner.problems


def test_mollie_credit_without_molv_goes_to_waiting_not_411():
    gf, _ = credit(2, 9850, [{"client": "Jean Martin", "amountCents": 9850, "paymentId": "tr_1"}])
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-02", id="t2", operation_type="income")
    planner = planned(mollie_entries()[:2], gf, [payout])                  # MOLL et MOLF, aucun MOLV
    assert planner.ops[0]["state"] == "verif" and [l["compte"] for l in planner.ops[0]["lines"]] == [fec.WAITING]
    assert any("Exporter les versements Mollie" in p for p in planner.problems)


def test_without_mollie_journal_a_mollie_credit_keeps_the_guestflow_imputation():
    gf, _ = credit(2, 9850, [{"client": "Jean Martin", "amountCents": 9850, "paymentId": "tr_1"}])
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-02", id="t2", operation_type="income")
    planner = planned([entry()], gf, [payout])
    assert planner.ops[0]["lines"][0]["compte"] == "411"
    assert not planner.problems


def test_molv_tie_prefers_the_mollie_credit():
    other = tx(1, "credit", 9850, "Jean Martin", when="2027-01-12", id="t1", operation_type="transfer")
    payout = tx(2, "credit", 9850, "Mollie", when="2027-01-08", id="t2", operation_type="income")
    planner = planned(mollie_entries(), {}, [other, payout])
    assert planner.molv.keys() == {"t2"}


@pytest.mark.parametrize("journal", ["BQ", "AC"])
def test_bank_and_purchase_journal_codes_are_refused(journal):
    fetched = fetch(payload(entry(journal=journal)))
    assert not fetched["sales"] and "réservé" in fetched["warnings"][0]
