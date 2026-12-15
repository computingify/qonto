"""Spec 011, F2 — FEC du mois pour ACD. Aucun réseau ; noms et montants inventés."""

import datetime
import io
import json
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fec  # noqa: E402
import guestflow  # noqa: E402
import releve  # noqa: E402

HEADER = "\t".join(fec.FEC_COLUMNS)


def fec_line(journal, num, date, compte, aux="", auxlib="", piece="PIECE-2026-0001", lib="LIB", debit="0,00", credit="0,00", let="",
             complib=""):
    return "\t".join([journal, journal, str(num), date, compte, complib, aux, auxlib, piece, date, lib, debit, credit,
                      let, "", date, "", ""])


def fec_bytes(lines):
    return ("\r\n".join([HEADER] + lines) + "\r\n").encode("latin-1")


def tx(index, side, cents, third, when="2026-12-10", **extra):
    stamp = f"{when}T10:00:00.000Z"
    data = {"id": f"tx{index}", "transaction_id": f"t-{index}", "side": side, "amount_cents": cents, "label": third,
            "clean_counterparty_name": third, "operation_type": "card", "card_last_digits": "4417",
            "emitted_at": stamp, "settled_at": stamp, "category": "other_service", "vat_rate": 20.0,
            "vat_amount_cents": cents // 6, "settled_balance_cents": 100000}
    data.update(extra)
    return data


def ledger_from(lines, tmp_path, name="cabinet.txt"):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(fec_bytes(lines))
    return fec.load_dir(str(folder))


# ---------------------------------------------------------------------------------------------------------------------
# Règle des codes de tiers (maquette « Les codes des nouveaux tiers »)
# ---------------------------------------------------------------------------------------------------------------------

EXISTING = [("FCASTO", "CASTORAMA"), ("FINTER", "INTERMARCHE"), ("FLEROY", "LEROY MERLIN"), ("FGOOGLE", "GOOGLE"),
            ("FBRICO", "BRICO DEPOT"), ("FBRICOC", "BRICO CASH"), ("FBRICOM", "BRICOMARCHE"), ("FSUPER", "SUPER U"),
            ("FBIOCOOP", "BIOCOOP"), ("FMONDIALRELAY", "MONDIAL RELAY")]


@pytest.mark.parametrize("kind,name,code,state", [
    ("f", "Pépinière Dumas", "FPEPINIERE", "new"),
    ("f", "Castorama", "FCASTO", "verif"),                     # compte existant repris, à vérifier
    ("f", "Brico Leclerc", "FBRICO2", "new"),                  # FBRICO est Brico Dépôt : un chiffre
    ("f", "SARL Le Moulin Vert", "FMOULIN", "new"),            # forme juridique et article ôtés
    ("f", "Mondial Relay", "FMONDIALRELAY", "verif"),
    ("v", "Le Goff", "CLEGOFF", "new"),
    ("v", "Van der Berg", "CVANDER", "new"),
    ("v", "Martin-Durand", "CMARTIN", "new"),
    ("o", "Mairie de Tournon", "CTOURNON", "new"),
    ("o", "Avisto", "CAVISTO", "new"),
    ("o", "Amicale laïque", "CAMICALE", "new"),
])
def test_code_rule(kind, name, code, state):
    result = fec.build_code(kind, name, EXISTING)
    assert (result["code"], result["state"]) == (code, state)


def test_empty_name_has_no_code():
    for name in ("", "   ", "SARL", "Le"):
        assert fec.build_code("f", name, EXISTING)["code"] is None


def test_code_is_at_most_13_characters():
    assert fec.build_code("f", "Quincaillerie Internationale", [])["code"] == "FQUINCAILLERI"
    assert len(fec.build_code("f", "Quincaillerie Internationale", [("FQUINCAILLERI", "X")])["code"]) <= 13


def test_collision_with_a_code_created_in_the_same_run(tmp_path):
    ledger = ledger_from([fec_line("BQ", 1, "20261101", "401", "FBRICO", "BRICO DEPOT")], tmp_path)
    planner = fec.Planner("solio", 2027, 1, fec.learn(ledger, []))
    assert planner._new_code("f", "Brico Leclerc")["code"] == "FBRICO2"
    assert planner._new_code("f", "Brico Leclerc")["code"] == "FBRICO2"        # même tiers, même code
    assert planner._new_code("f", "Brico Lambert")["code"] == "FBRICO3"        # autre tiers, autre chiffre


# ---------------------------------------------------------------------------------------------------------------------
# Lecture des FEC, apprentissage, imputation
# ---------------------------------------------------------------------------------------------------------------------

def bank_pair(num, date, third_code, cents, aux_lib, debit_bank=False, piece="BANQUE-2026-001"):
    """Écriture de banque à 2 lignes : banque contre tiers (débit de la banque si `debit_bank`)."""
    amount = f"{cents // 100},{cents % 100:02d}"
    tiers = "411" if debit_bank else "401"
    if debit_bank:
        return [fec_line("BQ", num, date, "51200000", piece=piece, debit=amount),
                fec_line("BQ", num, date, tiers, third_code, aux_lib, piece=piece, credit=amount)]
    return [fec_line("BQ", num, date, tiers, third_code, aux_lib, piece=piece, debit=amount),
            fec_line("BQ", num, date, "51200000", piece=piece, credit=amount)]


def test_parse_fec_tab_pipe_and_latin1():
    data = fec_bytes([fec_line("BQ", 1, "20261105", "401", "FPÉPIN", "PÉPINIÈRE", debit="12,50")])
    rows = fec.parse_fec(data)
    assert rows[0]["CompAuxLib"] == "PÉPINIÈRE" and rows[0]["Debit"] == "12,50"
    piped = data.decode("latin-1").replace("\t", "|").encode("latin-1")
    assert fec.parse_fec(piped)[0]["CompAuxNum"] == "FPÉPIN"
    assert fec.cents_from_text("1 234,56") == 123456


def test_learn_matches_amount_and_date_within_a_week(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261110", "FGOOGLE", 816, "GOOGLE"), tmp_path)
    near = tx(1, "debit", 816, "Google", when="2026-11-14")
    far = tx(2, "debit", 816, "Google Autre", when="2026-11-20")
    wrong = tx(3, "debit", 817, "Google Cher", when="2026-11-10")
    knowledge = fec.learn(ledger, [near, far, wrong])
    assert list(knowledge.history) == [("GOOGLE", "debit")]
    assert knowledge.history[("GOOGLE", "debit")][0]["aux"] == "FGOOGLE"


def test_last_account_used_wins_and_90_percent_is_sure(tmp_path):
    lines = []
    for n in range(10):                                           # 10 achats sur FGOOGLE
        lines += bank_pair(n, f"202610{n + 1:02d}", "FGOOGLE", 100 + n, "GOOGLE")
    lines += bank_pair(20, "20261120", "FGAMM", 777, "GAMM VERT")
    lines += bank_pair(21, "20261121", "FJARDI", 778, "JARDI")
    ledger = ledger_from(lines, tmp_path)
    txs = [tx(n, "debit", 100 + n, "Google", when=f"2026-10-{n + 1:02d}") for n in range(10)]
    txs += [tx(20, "debit", 777, "Gamm vert", when="2026-11-20"), tx(21, "debit", 778, "Gamm vert", when="2026-11-21")]
    planner = fec.Planner("solio", 2027, 1, fec.learn(ledger, txs))
    sure = planner.impute(tx(90, "debit", 500, "Google"), -500)
    assert sure["state"] == "sure" and sure["lines"][0]["aux"] == "FGOOGLE"
    mixed = planner.impute(tx(91, "debit", 500, "Gamm vert"), -500)
    assert mixed["state"] == "verif" and mixed["lines"][0]["aux"] == "FJARDI"        # le dernier utilisé
    assert "FGAMM" in mixed["why"]


def test_two_fec_files_the_most_recent_wins(tmp_path):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    (folder / "a_2025.txt").write_bytes(fec_bytes(bank_pair(1, "20250910", "FOLDCODE", 500, "ANCIEN")))
    (folder / "b_2026.txt").write_bytes(fec_bytes(bank_pair(1, "20250910", "FNEWCODE", 500, "ANCIEN")))
    ledger = fec.load_dir(str(folder))
    knowledge = fec.learn(ledger, [tx(1, "debit", 500, "Ancien", when="2025-09-10")])
    assert knowledge.history[("ANCIEN", "debit")][-1]["aux"] == "FNEWCODE"


def planner_for(tmp_path, society="solio", **kwargs):
    ledger = ledger_from(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE") +
                         bank_pair(2, "20261102", "FCASTO", 4000, "CASTORAMA") +
                         bank_pair(3, "20261103", "FBRICO", 3000, "BRICO DEPOT"), tmp_path)
    txs = [tx(1, "debit", 816, "Google", when="2026-11-01"), tx(2, "debit", 4000, "Castorama", when="2026-11-02"),
           tx(3, "debit", 3000, "Brico Depot", when="2026-11-03")]
    return fec.Planner(society, 2027, 1, fec.learn(ledger, txs), **kwargs)


def test_imputation_flags_new_third_parties_and_fallbacks(tmp_path):
    planner = planner_for(tmp_path)
    new = planner.impute(tx(10, "debit", 4690, "Pépinière Dumas"), -4690)
    assert new["state"] == "new" and new["lines"][0]["aux"] == "FPEPINIERE"
    assert new["lines"][0]["auxlib"] == "PEPINIERE DUMAS" and new["lines"][0]["compte"] == "401"
    reuse = planner.impute(tx(11, "debit", 100, "Castorama France"), -100)
    assert reuse["state"] == "verif" and reuse["lines"][0]["aux"] == "FCASTO"
    empty = planner.impute(tx(12, "debit", 100, "", label=""), -100)
    assert empty["state"] == "verif" and empty["lines"][0]["compte"] == fec.WAITING
    assert planner.impute(tx(13, "debit", 100, "Brico Leclerc"), -100)["lines"][0]["aux"] == "FBRICO2"


def test_reimbursement_to_the_owner_is_always_to_check(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261101", "FTEMU", 584, "TEMU"), tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 584, "Compte joint Dupond", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge, reimbursement=["Compte joint Dupond"])
    known = planner.impute(tx(2, "debit", 584, "Compte joint Dupond", attachment_ids=["a1"]), -584)
    assert known["state"] == "verif" and "Remboursement" in known["why"]
    unknown = planner.impute(tx(3, "debit", 99, "Compte joint Dupond", id="tx3", attachment_ids=["a2"]), -99)
    assert unknown["state"] == "verif"


def reimbursement_planner(tmp_path, **kwargs):
    ledger = ledger_from(bank_pair(1, "20261101", "FCAMILLE", 500000, "CAMILLE DUPOND"), tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 500000, "Camille Dupond", when="2026-11-01")])
    return fec.Planner("solio", 2027, 1, knowledge, reimbursement=["Camille Dupond"], **kwargs)


def transfer(index, third, **extra):
    return tx(index, "debit", 1200, third, operation_type="transfer", **extra)


def test_reimbursement_name_matches_word_by_word_in_any_order(tmp_path):
    planner = reimbursement_planner(tmp_path)
    for third in ("DUPOND CAMILLE BANQUE X", "MONSIEUR DUPOND CAMILLE OU MADAME Y", "Camille Dupond"):
        result = planner.impute(transfer(5, third, attachment_ids=["a"], reference="Rbst boulangerie"), -1200)
        assert result["state"] == "verif" and "Remboursement" in result["why"], third
    other = planner.impute(transfer(6, "DUPOND FRERES SARL", attachment_ids=["a"]), -1200)
    assert other["state"] == "new" and "Remboursement" not in other["why"]


def test_salary_transfer_is_not_a_reimbursement_and_can_be_sure(tmp_path):
    planner = reimbursement_planner(tmp_path)
    salary = planner.impute(transfer(5, "Camille Dupond", reference="Salaire dirigeant"), -1200)
    assert salary["state"] == "sure" and salary["lines"][0]["aux"] == "FCAMILLE"
    assert "Remboursement" not in salary["why"]


def test_salary_reference_excludes_even_with_an_attachment(tmp_path):
    planner = reimbursement_planner(tmp_path)
    for reference in ("SALAIRE novembre", "salaire dirigeant", "Salaire", "Salaires novembre", "salairedirigeant"):
        result = planner.impute(transfer(5, "Camille Dupond", attachment_ids=["a"], reference=reference), -1200)
        assert "Remboursement" not in result["why"], reference


def test_reimbursement_with_an_attachment_uploaded_in_the_app(tmp_path):
    planner = reimbursement_planner(tmp_path)
    model = planner.plan([transfer(5, "Camille Dupond", reference="Remboursement")], ["BQ-2701-001"],
                         {"tx5": [{"name": "facture.pdf"}]})
    assert "Remboursement" in str(model)


def test_a_credit_from_the_owner_is_never_a_reimbursement(tmp_path):
    planner = reimbursement_planner(tmp_path)
    result = planner.impute(transfer(5, "Camille Dupond", attachment_ids=["a"], reference="Apport"), 1200)
    assert "Remboursement" not in result["why"]


def test_matching_name_without_attachment_takes_the_normal_path(tmp_path):
    planner = reimbursement_planner(tmp_path)
    result = planner.impute(transfer(5, "Camille Dupond", reference="Remboursement"), -1200)
    assert result["state"] == "sure" and "Remboursement" not in result["why"]


def test_solio_credit_uses_guestflow_clients_one_line_each(tmp_path):
    credit = tx(5, "credit", 12000, "Airbnb", operation_type="income")
    gf = {"tx5": {"state": "reconciled", "allocations": [
        {"client": "Camille Exemple", "amountCents": 7000, "invoice": {"number": "F-001"}},
        {"client": "Alex Modele", "amountCents": 5000}]}}
    planner = planner_for(tmp_path, gf_credits=gf)
    result = planner.impute(credit, 12000)
    assert [l["aux"] for l in result["lines"]] == ["CEXEMPL", "CMODELE"]
    assert [l["cents"] for l in result["lines"]] == [7000, 5000] and result["state"] == "new"
    assert result["lines"][0]["ref"] == "F-001"
    not_reconciled = planner.impute(tx(6, "credit", 800, "Airbnb Autre", operation_type="income"), 800)
    assert not_reconciled["state"] == "verif" and not_reconciled["lines"][0]["compte"] == fec.WAITING


def test_adn_dev_paid_invoice_is_sure_when_the_fec_knows_the_invoice(tmp_path):
    ledger = ledger_from([fec_line("VT", 1, "20261015", "411", "CAVISTO", "AVISTO", piece="F-26-001", debit="120,00"),
                          fec_line("VT", 1, "20261015", "70600000", piece="F-26-001", credit="100,00"),
                          fec_line("VT", 1, "20261015", "44571200", piece="F-26-001", credit="20,00")], tmp_path)
    invoices = [{"number": "F-26-001", "status": "paid", "issue_date": "2026-10-15", "total_amount": {"value": "120.00"},
                 "vat_amount": {"value": "20.00"}, "client": {"name": "Avisto", "type": "company"}}]
    planner = fec.Planner("adn-dev", 2027, 1, fec.learn(ledger, []), invoices=invoices)
    result = planner.impute(tx(1, "credit", 12000, "Avisto SAS", operation_type="income"), 12000)
    assert result["state"] == "sure" and result["lines"][0]["aux"] == "CAVISTO" and result["ref"] == "F-26-001"


# ---------------------------------------------------------------------------------------------------------------------
# Écritures, équilibre, lettrage, format du FEC
# ---------------------------------------------------------------------------------------------------------------------

def valid_pdf(pages=1, width=200):
    """Un vrai PDF (pages blanches) : le FEC contrôle que chaque PDF s'ouvre."""
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=300)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def attachments_for(tmp_path, txid, data=None, name="facture.pdf"):
    path = tmp_path / f"{txid}_{name}"
    path.write_bytes(data or valid_pdf())
    return {txid: [{"path": str(path), "name": name, "sha256": "x"}]}


def purchase_ledger(tmp_path):
    return ledger_from(
        bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE", piece="BANQUE-2026-001") +
        [fec_line("AC", 9, "20261101", "401", "FGOOGLE", "GOOGLE", piece="ACHAT-2026-5263", credit="8,16"),
         fec_line("AC", 9, "20261101", "62310100", piece="ACHAT-2026-5263", debit="6,80", complib="Annonces"),
         fec_line("AC", 9, "20261101", "44566000", piece="ACHAT-2026-5263", debit="1,36")], tmp_path)


def test_bank_and_purchase_entries_are_balanced_and_lettered(tmp_path):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    operation = tx(7, "debit", 1200, "Google", when="2027-01-05", vat_amount_cents=200)
    planner.plan([operation], ["BQ-2701-001"], attachments_for(tmp_path, "tx7"))
    journals = {e["journal"]: e for e in planner.entries}
    assert set(journals) == {"BQ", "AC"}
    for entry in planner.entries:
        assert sum(l["debit"] for l in entry["lines"]) == sum(l["credit"] for l in entry["lines"])
    ac = journals["AC"]["lines"]
    assert [l["compte"] for l in ac] == ["401", "62310100", "44566000"]
    assert ac[0]["credit"] == 1200 and ac[1]["debit"] == 1000 and ac[2]["debit"] == 200
    bank_supplier = [l for l in journals["BQ"]["lines"] if l["compte"] == "401"][0]
    assert bank_supplier["let"] and bank_supplier["let"] == ac[0]["let"]


def test_no_purchase_entry_for_a_new_supplier_or_without_receipt(tmp_path):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    new = tx(7, "debit", 1200, "Pépinière Dumas", when="2027-01-05")
    known_without_receipt = tx(8, "debit", 900, "Google", when="2027-01-06")
    planner.plan([new, known_without_receipt], ["BQ-2701-001", "BQ-2701-002"], attachments_for(tmp_path, "tx7"))
    assert [e["journal"] for e in planner.entries] == ["BQ", "BQ"]


def test_purchase_without_vat_when_the_last_invoice_had_none(tmp_path):
    ledger = ledger_from(
        bank_pair(1, "20261101", "FASSUR", 500, "ASSUR", piece="BANQUE-2026-001") +
        [fec_line("AC", 9, "20261101", "401", "FASSUR", "ASSUR", piece="ACHAT-2026-0001", credit="5,00"),
         fec_line("AC", 9, "20261101", "61600000", piece="ACHAT-2026-0001", debit="5,00")], tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 500, "Assur", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    planner.plan([tx(7, "debit", 600, "Assur", when="2027-01-05")], ["BQ-2701-001"], attachments_for(tmp_path, "tx7"))
    ac = [e for e in planner.entries if e["journal"] == "AC"][0]
    assert [(l["compte"], l["debit"], l["credit"]) for l in ac["lines"]] == [("401", 0, 600), ("61600000", 600, 0)]


def test_fec_text_format(tmp_path):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    planner.plan([tx(7, "debit", 1200, "Pépinière Dumas œuvre", when="2027-01-05")], ["BQ-2701-001"], {})
    raw = planner.fec_bytes()
    text = raw.decode("latin-1")
    lines = text.split("\r\n")
    assert lines[-1] == "" and lines[0].split("\t") == fec.FEC_COLUMNS
    body = [l.split("\t") for l in lines[1:-1]]
    assert all(len(row) == 18 for row in body)
    first = body[0]
    assert first[0] == "BQ" and first[1] == "QONTO" and first[3] == "20270105" and first[4] == "401"
    assert first[6] == "FPEPINIERE" and first[7] == "PEPINIERE DUMAS OEUVRE" and first[11] == "12,00" and first[12] == "0,00"
    assert first[10].endswith("(nouveau compte)")
    assert body[1][4] == "51200000" and body[1][12] == "12,00" and body[1][11] == "0,00"
    debit = sum(int(r[11].replace(",", "")) for r in body)
    credit = sum(int(r[12].replace(",", "")) for r in body)
    assert debit == credit


def test_zip_holds_the_fec_and_one_pdf_per_receipt(tmp_path):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    planner.plan([tx(7, "debit", 1200, "Google", when="2027-01-05")], ["BQ-2701-001"], attachments_for(tmp_path, "tx7"))
    out = tmp_path / "out"
    path = planner.write(str(out), "123 456 789")
    assert os.path.basename(path) == "123456789FEC20270131.zip"
    with zipfile.ZipFile(path) as archive:
        assert sorted(archive.namelist()) == ["123456789FEC20270131.txt", "BQ-2701-001.pdf"]
        assert archive.read("BQ-2701-001.pdf").startswith(b"%PDF")
    with pytest.raises(fec.FecError):
        planner.write(str(out), "12")


def test_jpeg_is_embedded_without_reencoding():
    Image = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 20, 20)).save(buffer, "JPEG")
    data = buffer.getvalue()
    pdf = fec.to_pdf(data, "photo.jpg")
    assert pdf.startswith(b"%PDF") and data in pdf and b"/DCTDecode" in pdf
    png = io.BytesIO()
    Image.new("RGB", (10, 10), (1, 2, 3)).save(png, "PNG")
    assert fec.to_pdf(png.getvalue(), "scan.png").startswith(b"%PDF")
    assert fec.to_pdf(b"just some text", "note.txt") is None


def test_adn_dev_sales_journal_and_payment_letter(tmp_path):
    invoices = [{"number": "F-27-001", "status": "paid", "issue_date": "2027-01-10", "total_amount": {"value": "120.00"},
                 "vat_amount": {"value": "20.00"}, "client": {"name": "Relais des Pins", "type": "company"}},
                {"number": "F-27-002", "status": "canceled", "issue_date": "2027-01-11",
                 "total_amount": {"value": "60.00"}, "vat_amount": {"value": "10.00"}, "client": {"name": "Annulée"}}]
    ledger = ledger_from(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE"), tmp_path)
    planner = fec.Planner("adn-dev", 2027, 1, fec.learn(ledger, []), invoices=invoices)
    planner.plan([tx(1, "credit", 12000, "Relais des Pins", when="2027-01-20", operation_type="income")], ["BQ-2701-001"], {})
    vt = [e for e in planner.entries if e["journal"] == "VT"]
    assert len(vt) == 1 and vt[0]["piece"] == "F-27-001"
    assert [(l["compte"], l["debit"], l["credit"]) for l in vt[0]["lines"]] == [
        ("411", 12000, 0), ("70600000", 0, 10000), ("44571200", 0, 2000)]
    bank = [e for e in planner.entries if e["journal"] == "BQ"][0]
    client_line = [l for l in bank["lines"] if l["compte"] == "411"][0]
    assert client_line["let"] and client_line["let"] == vt[0]["lines"][0]["let"]
    assert client_line["aux"] == vt[0]["lines"][0]["aux"] == "CRELAIS"


def test_guestflow_sales_become_the_solio_sales_journal(tmp_path):
    sales = [{"journal": "VT", "piece": "FA-27-010", "date": "2027-01-08", "label": "Séjour Exemple", "invoiceNumber": "F-001",
              "lines": [{"account": "411", "aux": "CEXEMPL", "auxLabel": "EXEMPLE", "debitCents": 11000},
                        {"account": "70600000", "creditCents": 10000}, {"account": "44571100", "creditCents": 1000}]},
             {"journal": "VT", "piece": "FA-27-011", "date": "2027-01-09", "lines": [{"account": "411", "debitCents": 500},
                                                                      {"account": "70600000", "creditCents": 400}]}]
    ledger = ledger_from(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE"), tmp_path)
    gf = {"tx9": {"state": "reconciled", "allocations": [
        {"client": "Camille Exemple", "amountCents": 11000, "invoice": {"number": "F-001"}}]}}
    planner = fec.Planner("solio", 2027, 1, fec.learn(ledger, []), sales=sales, gf_credits=gf)
    planner.plan([tx(9, "credit", 11000, "Booking.com", when="2027-01-15", operation_type="income")], ["BQ-2701-001"], {})
    vt = [e for e in planner.entries if e["journal"] == "VT"]
    assert [e["piece"] for e in vt] == ["FA-27-010"]                       # la vente déséquilibrée est écartée
    assert any("FA-27-011" in p for p in planner.problems)
    assert vt[0]["lines"][0]["let"]


# ---------------------------------------------------------------------------------------------------------------------
# Date de départ, doublons, route des ventes
# ---------------------------------------------------------------------------------------------------------------------

def test_start_date_gate():
    assert not fec.active(2026, 11) and not fec.active(2026, 1)
    assert fec.active(2026, 12) and fec.active(2027, 1) and fec.active(2027, 2) and fec.active(2028, 1)


def test_reexport_of_a_month_is_refused(tmp_path):
    base = str(tmp_path / "fec")
    fec.check_not_exported("solio", 2027, 1, base)                         # jamais exporté : accepté
    fec.mark_exported("solio", 2027, 1, base, today=datetime.date(2027, 2, 3))
    with pytest.raises(fec.FecError) as error:
        fec.check_not_exported("solio", 2027, 1, base)
    assert "03/02/2027" in str(error.value)
    fec.check_not_exported("solio", 2027, 2, base)                         # un autre mois, ou une autre société
    fec.check_not_exported("adn-dev", 2027, 1, base)


def test_exports_file_is_not_read_as_a_fec(tmp_path):
    base = tmp_path / "fec"
    (base / "solio").mkdir(parents=True)
    fec.mark_exported("solio", 2027, 1, str(base / "solio"))
    assert fec.load_dir(str(base / "solio")).empty


class Response:
    def __init__(self, status, payload=None, content=b""):
        self.status_code, self._payload, self.text, self.content = status, payload, "", content

    def json(self):
        if self._payload is None:
            raise ValueError
        return self._payload


def test_sales_contract_maps_entries_and_client_without_any_pdf_call():
    config = {"url": "https://gf.example.test", "key": "k", "secret": "s"}
    payload = {"version": 1, "month": "2027-01", "entries": [{
        "journal": "VT", "pieceRef": "F-001", "date": "2027-01-08", "label": "Sejour Exemple",
        "client": {"account": "CEXEMPL", "label": "EXEMPLE Paul"}, "reservationId": 12, "reservationNumber": "GF-1",
        "ledgerKey": "deposit", "paymentIds": ["p1"],
        "lines": [{"account": "411", "aux": "CEXEMPL", "debitCents": 11000, "creditCents": 0},
                  {"account": "70600000", "aux": None, "debitCents": 0, "creditCents": 11000}],
        "invoice": {"number": "F-001", "hasPdf": False}}]}
    urls = []

    def http_get(url, headers, timeout):
        urls.append(url)
        return Response(200, payload)
    sale = guestflow.fetch_sales(config, 2027, 1, http_get=http_get, now_ms=1)["sales"][0]
    assert len(urls) == 1 and not any("/pdf" in u for u in urls)
    assert sale["piece"] == "F-001" and sale["invoiceNumber"] == "F-001" and sale["paymentIds"] == ["p1"]
    assert sale["journal"] == "VT" and sale["reservationId"] == 12 and sale["ledgerKey"] == "deposit"
    assert sale["lines"][0] == {"account": "411", "aux": "CEXEMPL", "auxLabel": "EXEMPLE Paul",
                                "debitCents": 11000, "creditCents": 0}
    assert sale["lines"][1]["auxLabel"] == "" and sale["pdf"] is None


def test_sales_route_absent_is_a_clean_error():
    config = {"url": "https://gf.example.test", "key": "k", "secret": "s"}
    with pytest.raises(guestflow.GuestFlowError) as error:
        guestflow.fetch_sales(config, 2027, 1, http_get=lambda *a, **k: Response(404))
    assert "404" in error.value.detail
    with pytest.raises(guestflow.GuestFlowError):
        guestflow.fetch_sales(config, 2027, 1, http_get=lambda *a, **k: (_ for _ in ()).throw(
            guestflow.requests.ConnectionError("down")))


def test_sales_route_signed_and_validated():
    config = {"url": "https://gf.example.test", "key": "k", "secret": "s"}
    seen = {}

    def http_get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return Response(200, {"version": 1, "month": "2027-01", "entries": []})
    assert guestflow.fetch_sales(config, 2027, 1, http_get=http_get, now_ms=1)["sales"] == []
    assert seen["url"].endswith("/connector/accounting/v1/sales?month=2027-01")
    assert seen["headers"]["X-Accounting-Signature"]
    with pytest.raises(guestflow.GuestFlowError):
        guestflow.fetch_sales(config, 2027, 1, http_get=lambda *a, **k: Response(200, {"version": 2, "entries": []}))
    with pytest.raises(guestflow.GuestFlowError):
        guestflow.fetch_sales(config, 2027, 1, http_get=lambda *a, **k: Response(200, {"version": 1, "month": "2027-02", "entries": []}))


# ---------------------------------------------------------------------------------------------------------------------
# Relevé HTML restylé et orchestration
# ---------------------------------------------------------------------------------------------------------------------

import hashlib  # noqa: E402

import getTransactionAttachments as gta  # noqa: E402
import status  # noqa: E402


def january_transactions():
    return [
        tx(0, "debit", 100, "Avant", when="2026-12-28", settled_balance_cents=99900),
        tx(1, "debit", 1200, "Google", when="2027-01-05", settled_balance_cents=98700),
        tx(2, "debit", 4690, "Pépinière Dumas", when="2027-01-08", settled_balance_cents=94010),
        tx(3, "credit", 2000, "", when="2027-01-12", settled_balance_cents=96010, operation_type="income", label=""),
    ]


def receipt(tmp_path, name="facture.pdf", data=b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"):
    path = tmp_path / name
    path.write_bytes(data)
    return {"path": str(path), "name": name, "sha256": hashlib.sha256(data).hexdigest()}


def test_statement_uses_the_restyled_template_with_fec_imputation(tmp_path):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    out = tmp_path / "out"
    attachments = {"tx1": [receipt(tmp_path, data=valid_pdf())]}
    path = releve.produce("solio", 2027, 1, str(out), january_transactions(), attachments, planner=planner)
    text = open(path, encoding="utf-8").read()
    data = json.loads(releve.DATA_PATTERN.search(text).group(1))
    assert data["fec"] is True and data["counts"] == {"sure": 1, "verif": 1, "new": 1}
    google, nursery, empty = data["ops"]
    assert (google["st"], google["acct"]) == ("sure", "401 · FGOOGLE")
    assert (nursery["st"], nursery["acct"]) == ("new", "401 · FPEPINIERE")
    assert (empty["st"], empty["acct"]) == ("verif", fec.WAITING) and empty["why"]
    assert [e["j"] for e in google["ent"]] == ["BQ", "AC"] and google["pdfs"] == ["BQ-2701-001.pdf"]
    assert google["ent"][0]["piece"] == "BQ-2701-001" and nursery["ent"][0]["lib"].endswith("(nouveau compte)")
    assert 'class="acd"' in text and "Intégration du relevé bancaire" in text          # gabarit restylé
    assert "https://" not in text and " src=\"http" not in text and "@import" not in text
    assert releve.verify(text, releve.expected_hashes(attachments)) == []


def test_statement_without_planner_keeps_the_f1_template(tmp_path):
    path = releve.produce("solio", 2026, 11, str(tmp_path / "out"), january_transactions()[:1], {})
    text = open(path, encoding="utf-8").read()
    assert 'class="acd"' not in text and '"fec"' not in text


class FakeClient:
    baseUrl, genericHeaders = "https://qonto.example.test/v2/", {}


def prepare(tmp_path, monkeypatch, society="solio", year=2027, month=1, siren="123456789", history=None, config=None):
    monkeypatch.setattr(fec, "FEC_DIR", str(tmp_path / "fec"))
    monkeypatch.setattr(gta.extInfoAccess, "getSiren", lambda s: siren)
    monkeypatch.setattr(gta.extInfoAccess, "getIban", lambda s: "FR7600000000000000000000000")
    monkeypatch.setattr(gta.extInfoAccess, "getReimbursementNames", lambda: [])
    monkeypatch.setattr(gta.guestflow, "load_config", lambda s: config)
    monkeypatch.setattr(gta.sources, "fetch_transactions", lambda *a, **k: history or [])
    report = status.Report(society)
    planner = gta.prepareFec(gta.Society(society), datetime.datetime(year, month, 28), FakeClient(), report, lambda: [], {})
    return planner, report


def drop_fec(tmp_path, society="solio"):
    folder = tmp_path / "fec" / society
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cabinet.txt").write_bytes(fec_bytes(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE")))


def test_nothing_changes_before_december_2026(tmp_path, monkeypatch):
    drop_fec(tmp_path)
    for year, month in ((2026, 10), (2026, 11)):
        planner, report = prepare(tmp_path, monkeypatch, year=year, month=month)
        assert planner is None and not report.errors and not report.warnings


def test_no_fec_present_is_a_warning_not_an_export(tmp_path, monkeypatch):
    planner, report = prepare(tmp_path, monkeypatch)
    assert planner is None and any("Aucun FEC" in w for w in report.warnings)


def test_missing_siren_is_reported(tmp_path, monkeypatch):
    drop_fec(tmp_path)
    planner, report = prepare(tmp_path, monkeypatch, siren="")
    assert planner is None and any("SIREN" in w for w in report.warnings)


def test_ready_with_a_fec_and_sales_route_absent_is_only_a_warning(tmp_path, monkeypatch):
    drop_fec(tmp_path)
    monkeypatch.setattr(gta.guestflow, "fetch_sales", lambda *a, **k: (_ for _ in ()).throw(
        guestflow.GuestFlowError("Route des ventes absente", "GuestFlow pas encore à jour (réponse 404)")))
    planner, report = prepare(tmp_path, monkeypatch, config={"url": "https://gf.example.test", "key": "k", "secret": "s"})
    assert planner is not None and planner.siren == "123456789" and planner.sales == []
    assert not report.errors and any("Route des ventes absente" in w and "SOLIO absent du FEC" in w for w in report.warnings)


def test_already_exported_month_is_a_red_error(tmp_path, monkeypatch):
    drop_fec(tmp_path)
    monkeypatch.setattr(fec, "FEC_DIR", str(tmp_path / "fec"))
    fec.mark_exported("solio", 2027, 1)
    planner, report = prepare(tmp_path, monkeypatch)
    assert planner is not None and planner.blocked and any("déjà exporté" in e for e in report.errors)
    assert gta.writeFec(gta.Society.SOLIO, planner, str(tmp_path / "month"), report) is None
    assert not os.path.exists(str(tmp_path / "month"))


def test_write_fec_reports_counts_and_problems(tmp_path, capsys):
    ledger = purchase_ledger(tmp_path)
    planner = fec.Planner("solio", 2027, 1, fec.learn(ledger, []))
    planner.siren = "123456789"
    planner.plan([tx(5, "debit", 500, "Pépinière Dumas", when="2027-01-05")], ["BQ-2701-001"], {})
    planner.problems.append("justificatif « x.txt » non converti en PDF (format non pris en charge) : absent du zip FEC")
    report = status.Report("solio")
    path = gta.writeFec(gta.Society.SOLIO, planner, str(tmp_path / "month"), report)
    assert path and os.path.exists(path) and report.warnings
    lines = [l for l in capsys.readouterr().out.splitlines() if '"source": "Imputation"' in l]
    summary = json.loads(lines[-1].split("|", 1)[1])
    assert (summary["sure"], summary["toCheck"], summary["newAccounts"]) == (0, 0, 1)


# ---------------------------------------------------------------------------------------------------------------------
# Corrections de relecture
# ---------------------------------------------------------------------------------------------------------------------

def sale_for(pieces=("p1", "p2"), account="CMARTIN", total=10000, **extra):
    data = {"journal": "VT", "piece": "VT-1", "date": "2027-01-05", "label": "Resa", "invoiceNumber": "F1", "paymentIds": list(pieces),
            "lines": [{"account": "411", "aux": account, "auxLabel": "MARTIN", "debitCents": total, "creditCents": 0},
                      {"account": "70600000", "aux": "", "auxLabel": "", "debitCents": 0, "creditCents": total}], "pdf": None}
    data.update(extra)
    return data


def empty_knowledge():
    ledger = fec.Ledger()
    ledger.files = [{"name": "x", "entries": [{"journal": "BQ", "num": "1", "date": datetime.date(2026, 9, 1), "piece": "",
                                               "lines": []}]}]
    return fec.Knowledge(ledger, {})


def instalments(first=3000, second=7000):
    gf = {"t1": {"state": "reconciled", "allocations": [{"client": "Jean Martin", "amountCents": first, "paymentId": "p1"}]},
          "t2": {"state": "reconciled", "allocations": [{"client": "Jean Martin", "amountCents": second, "paymentId": "p2"}]}}
    txs = [tx(1, "credit", first, "Booking", when="2027-01-03", id="t1"), tx(2, "credit", second, "Booking", when="2027-01-20", id="t2")]
    return gf, txs


def planned_rows(gf, txs, sales):
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf, sales=sales)
    planner.plan(txs, ["BQ-2701-001", "BQ-2701-002"], {})
    return planner, planner.rows()


def test_sale_paid_in_instalments_gets_one_letter_on_all_lines():
    gf, txs = instalments()
    planner, rows = planned_rows(gf, txs, [sale_for()])
    letters = {r[13] for r in rows if r[13]}
    assert len(letters) == 1
    lettered = [r for r in rows if r[13]]
    assert len(lettered) == 3 and all(r[6] == "CMARTIN" for r in lettered)
    assert {r[14] for r in lettered} == {"20270120"}        # DateLet : la date la plus tardive de la lettre


def test_instalments_not_summing_to_the_sale_are_not_lettered():
    gf, txs = instalments(3000, 6000)
    gf["t2"]["allocations"][0]["amountCents"] = 6000
    txs[1]["amount_cents"] = 6000
    planner, rows = planned_rows(gf, txs, [sale_for()])
    assert not any(r[13] for r in rows)


def test_zero_allocation_does_not_become_the_full_amount():
    gf = {"t1": {"state": "reconciled", "allocations": [{"client": "A Martin", "amountCents": 3000, "paymentId": "p1"},
                                                         {"client": "C Durand", "amountCents": 0, "paymentId": "p9"}]}}
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf)
    planner.plan([tx(1, "credit", 3000, "Booking", when="2027-01-03", id="t1")], ["BQ-2701-001"], {})
    assert [l["cents"] for l in planner.ops[0]["lines"]] == [3000]


def test_negative_amount_never_reaches_the_fec():
    with pytest.raises(fec.FecError):
        fec.fec_amount(-5)


def test_guestflow_allocations_above_the_credit_fall_back_to_waiting_account():
    gf = {"t1": {"state": "reconciled", "allocations": [{"client": "A Martin", "amountCents": 5000, "paymentId": "p1"}]}}
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf)
    planner.plan([tx(1, "credit", 3000, "Booking", when="2027-01-03", id="t1")], ["BQ-2701-001"], {})
    op = planner.ops[0]
    assert op["state"] == "verif" and [l["compte"] for l in op["lines"]] == [fec.WAITING]
    assert "incohérent" in op["why"]
    planner.rows()                                              # aucun montant négatif


def test_solio_credit_without_guestflow_match_skips_the_history(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261101", "CDUPONT", 3000, "DUPONT", debit_bank=True), tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "credit", 3000, "Booking", when="2026-11-01", operation_type="income")])
    planner = fec.Planner("solio", 2027, 1, knowledge, gf_credits={})
    result = planner.impute(tx(2, "credit", 500, "Booking", when="2027-01-03", operation_type="income", id="t9"), 500)
    assert result["lines"][0]["compte"] == fec.WAITING and result["state"] == "verif"


def test_sale_lines_carry_a_compte_lib_and_new_clients_are_flagged():
    gf, txs = instalments()
    planner, rows = planned_rows(gf, txs, [sale_for()])
    vt = [r for r in rows if r[0] == "VT"]
    assert all(r[5] for r in vt) and {r[5] for r in vt} == {"Clients", "Location"}
    assert all(r[10].endswith(fec.SUFFIX_NEW.upper()) or r[10].endswith(fec.SUFFIX_NEW) for r in vt)
    entry = next(e for e in planner.entries if e["journal"] == "VT")
    assert next(l for l in entry["lines"] if l["aux"])["new"] is True


def test_sale_client_account_wins_over_the_name_rule_on_the_bank_side():
    gf = {"t1": {"state": "reconciled", "allocations": [{"client": "Jean Martin-Durand", "amountCents": 10000, "paymentId": "p1"}]}}
    sale = sale_for(("p1",), account="C000042")
    planner = fec.Planner("solio", 2027, 1, empty_knowledge(), gf_credits=gf, sales=[sale])
    planner.plan([tx(1, "credit", 10000, "Booking", when="2027-01-03", id="t1")], ["BQ-2701-001"], {})
    assert planner.ops[0]["lines"][0]["aux"] == "C000042"
    rows = planner.rows()
    assert len({r[13] for r in rows if r[13]}) == 1


def test_planner_failure_never_blocks_the_statement(tmp_path):
    class Broken(fec.Planner):
        def plan(self, *a, **k):
            raise RuntimeError("boom")
    planner = Broken("solio", 2027, 1, empty_knowledge())
    path = releve.produce("solio", 2027, 1, str(tmp_path / "out"), [tx(1, "debit", 100, "Google", when="2027-01-05")], {},
                          planner=planner)
    assert 'class="acd"' not in open(path, encoding="utf-8").read()
    assert "RuntimeError" in planner.failure


def test_reimbursement_names_are_never_hard_coded():
    assert fec.REIMBURSEMENT_DEFAULT == ()


def test_paid_invoice_is_not_consumed_when_the_client_has_no_code():
    planner = fec.Planner("adn-dev", 2027, 1, empty_knowledge(),
                          invoices=[{"number": "F1", "status": "paid", "total_amount": "10.00",
                                     "client": {"name": "", "type": "company"}, "issue_date": "2027-01-02"}])
    assert planner.impute(tx(1, "credit", 1000, "X", operation_type="income"), 1000) is not None
    assert not planner.invoices[0].get("_matched")


def sales_response(entries):
    return {"version": 1, "month": "2027-01", "entries": entries}


def test_fetch_sales_drops_invalid_entries_with_a_warning():
    class Response:
        status_code = 200
        content = b""
        def json(self):
            good = {"journal": "VT", "pieceRef": "VT-1", "date": "2027-01-05", "label": "x", "paymentIds": [],
                    "lines": [{"account": "411", "aux": "C1", "debitCents": 100}, {"account": "706", "creditCents": 100}]}
            return sales_response([good, dict(good, pieceRef=""), dict(good, pieceRef="VT-2", date=None),
                                   dict(good, pieceRef="VT-3", lines=[{"account": "", "debitCents": 1}]),
                                   dict(good, pieceRef="VT-4", lines=[{"account": "706", "creditCents": -5}])])
    config = {"url": "https://gf.example.test", "key": "k", "secret": "s"}
    result = guestflow.fetch_sales(config, 2027, 1, http_get=lambda *a, **k: Response(), now_ms=1)
    assert [s["piece"] for s in result["sales"]] == ["VT-1"] and len(result["warnings"]) == 4


def test_fec_without_bank_journal_has_its_own_message(tmp_path, monkeypatch):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    (folder / "cabinet.txt").write_bytes(fec_bytes([fec_line("VT", 1, "20261015", "411", "CAVISTO", "AVISTO", debit="1,00")]))
    planner, report = prepare(tmp_path, monkeypatch)
    assert planner is None and any("sans journal de banque" in e for e in report.errors)
    assert not any("illisible" in e for e in report.errors)


def test_produce_releve_reports_a_planner_failure_but_still_succeeds(tmp_path, monkeypatch):
    class Broken(fec.Planner):
        def plan(self, *a, **k):
            raise RuntimeError("boom")
    planner = Broken("solio", 2027, 1, empty_knowledge())
    client = type("C", (), {"attachments": {}, "leftIds": {}})()
    monkeypatch.setattr(gta.extInfoAccess, "getIban", lambda s: "")
    report = status.Report("solio")
    ok = gta.produceReleve(gta.Society.SOLIO, datetime.datetime(2027, 1, 28), str(tmp_path / "m"), client, report,
                           lambda: [tx(1, "debit", 100, "Google", when="2027-01-05")], {}, planner)
    assert ok and any("FEC non produit" in e for e in report.errors)
    assert gta.writeFec(gta.Society.SOLIO, planner, str(tmp_path / "m"), report) is None


def test_acd_template_accessibility_markers():
    text = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "releve_acd.html"),
                encoding="utf-8").read()
    assert 'class="sr">État' in text and 'class="sr" hidden' not in text
    assert "aria-selected" not in text and 'aria-current' in text
    assert 'id="sub-detail" aria-live' not in text and 'id="live"' in text
