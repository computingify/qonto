"""Spec 011, F2 — fiabilité de l'import dans ACD : dialecte du cabinet, contrôle de conformité, un PDF par pièce, essai à
blanc. Aucun réseau ; noms, montants et SIREN inventés."""

import datetime
import io
import json
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fec  # noqa: E402
import fec_dryrun  # noqa: E402
import getTransactionAttachments as gta  # noqa: E402
import releve  # noqa: E402
import status  # noqa: E402
from test_011_fec import (attachments_for, bank_pair, fec_bytes, fec_line, ledger_from, purchase_ledger,  # noqa: E402
                          receipt as fec_receipt, sale_for, tx, valid_pdf)

pypdf = pytest.importorskip("pypdf")
Image = pytest.importorskip("PIL.Image")


def jan_planner(tmp_path, ops=None, attachments=None, sales=None, ledger=None):
    ledger = ledger or purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge, sales=sales)
    ops = ops or [tx(7, "debit", 1200, "Google", when="2027-01-05"), tx(8, "debit", 4690, "Pépinière Dumas", when="2027-01-08")]
    planner.plan(ops, [f"BQ-2701-{n:03d}" for n in range(1, len(ops) + 1)], attachments or {})
    return planner


def cells(data, newline=b"\r\n", sep=b"\t"):
    return [line.split(sep) for line in data.split(newline) if line]


def join(table, newline=b"\r\n", sep=b"\t"):
    return newline.join(sep.join(row) for row in table) + newline


def anomalies(planner, table):
    return fec.validate_fec(join(table), planner.dialect, 2027, 1)


def messages(found):
    return " | ".join(m for _, m in found)


# ---------------------------------------------------------------------------------------------------------------------
# Dialecte du cabinet
# ---------------------------------------------------------------------------------------------------------------------

def test_default_dialect_keeps_the_current_format_without_any_cabinet_fec():
    d = fec.Ledger().dialect
    assert (d.sep, d.encoding, d.newline, d.date_format, d.decimal, d.zero, d.account_length) == ("\t", "latin-1", "\r\n", "%Y%m%d", ",", "0,00", 8)
    assert d.header == fec.FEC_COLUMNS and not d.learned


def acd_variant(sep=";", newline="\n", encoding="cp1252", date="%d/%m/%Y", decimal=".", zero="", final=False):
    """Un FEC du cabinet à la forme différente de nos valeurs par défaut."""
    def fmt(day):
        return datetime.datetime.strptime(day, "%Y%m%d").strftime(date)

    def row(journal, num, day, compte, aux, auxlib, piece, debit, credit):
        amount = lambda c: zero if c == 0 else f"{c // 100}{decimal}{c % 100:02d}"
        return sep.join([journal, "QONTO", str(num), fmt(day), compte, "Libellé €", aux, auxlib, piece, fmt(day), "LIB",
                         amount(debit), amount(credit), "", "", fmt(day), "", ""])
    header = sep.join(fec.FEC_COLUMNS)
    lines = [header, row("BQ", 1, "20261105", "401", "FGOOGLE", "GOOGLE", "FACTURE2026110512", 1200, 0),
             row("BQ", 1, "20261105", "512000", "", "", "FACTURE2026110512", 0, 1200),
             row("BQ", 2, "20261106", "411", "CAVISTO", "AVISTO", "P2", 0, 3000),
             row("BQ", 2, "20261106", "512000", "", "", "P2", 3000, 0)]
    return (newline.join(lines) + (newline if final else "")).encode(encoding)


def test_dialect_is_read_from_the_firm_fec():
    d = fec.detect_dialect(acd_variant())
    assert d.learned and (d.sep, d.encoding, d.newline, d.final_newline) == (";", "cp1252", "\n", False)
    assert (d.date_format, d.decimal, d.zero, d.account_length, d.tier_length) == ("%d/%m/%Y", ".", "", 6, 3)
    assert d.aux_max == fec.CODE_MAX and d.piece_max == 17 and d.header == fec.FEC_COLUMNS


def test_dialect_utf8_bom_and_ddmmyyyy_digits():
    data = "﻿" + acd_variant(sep="|", encoding="utf-8", date="%d%m%Y", final=True).decode("utf-8")
    d = fec.detect_dialect(data.encode("utf-8"))
    assert (d.sep, d.encoding, d.date_format, d.final_newline) == ("|", "utf-8-sig", "%d%m%Y", True)


def test_a_longer_aux_code_in_an_older_fec_stays_valid(tmp_path):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_bytes(fec_bytes([fec_line("BQ", 1, "20250910", "401", "FLONGUEMENTLONG", "X", debit="1,00"),
                                              fec_line("BQ", 1, "20250910", "51200000", credit="1,00")]))
    (folder / "b.txt").write_bytes(fec_bytes(bank_pair(1, "20261010", "FGOOGLE", 500, "GOOGLE")))
    assert fec.load_dir(str(folder)).dialect.aux_max == 15


def firm_ledger(tmp_path, data):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cabinet.txt").write_bytes(data)
    return fec.load_dir(str(folder))


def test_monthly_fec_takes_the_firm_dialect_and_is_compliant(tmp_path):
    ledger = firm_ledger(tmp_path, acd_variant())
    knowledge = fec.learn(ledger, [tx(1, "debit", 1200, "Google", when="2026-11-05")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    planner.plan([tx(7, "debit", 1200, "Google", when="2027-01-05"), tx(8, "credit", 2500, "Avisto SAS", when="2027-01-06", operation_type="income")],
                 ["BQ-2701-001", "BQ-2701-002"], {})
    data = planner.fec_bytes()
    assert b"\r" not in data and not data.endswith(b"\n")                    # LF, pas de saut de ligne final
    text = data.decode("cp1252")
    first = text.split("\n")[1].split(";")
    assert first[3] == "05/01/2027" and first[4] == "401" and first[11] == "12.00" and first[12] == ""
    assert any(r.split(";")[4] == "512000" for r in text.split("\n")[1:])      # comptes sur 6 chiffres comme le cabinet
    assert fec.validate_fec(data, planner.dialect, 2027, 1) == []


def test_round_trip_in_every_dialect(tmp_path):
    for data in (None, acd_variant(), acd_variant(sep="|", newline="\r\n", encoding="utf-8", date="%Y-%m-%d", final=True)):
        ledger = purchase_ledger(tmp_path) if data is None else firm_ledger(tmp_path, data)
        knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
        planner = fec.Planner("solio", 2027, 1, knowledge, sales=[sale_for(pieces=())])
        planner.plan([tx(7, "debit", 1200, "Google", when="2027-01-05", vat_amount_cents=200), tx(8, "debit", 4690, "Pépinière Dumas", when="2027-01-08")],
                     ["BQ-2701-001", "BQ-2701-002"], {})
        back = fec._entries(fec.parse_fec(planner.fec_bytes()))
        expected = sorted(planner.entries, key=lambda e: (e["date"], fec.JOURNAL_RANK[e["journal"]], e["piece"]))
        assert len(back) == len(expected) and back
        for got, want in zip(back, expected):
            assert (got["journal"], got["date"], got["piece"]) == (want["journal"], want["date"], planner.piece_ref(want))
            shape = lambda lines, key: sorted((l["aux"], l["auxlib"], key(l)) for l in lines)
            assert shape(got["lines"], lambda l: l["net"]) == shape(want["lines"], lambda l: l["debit"] - l["credit"])


# ---------------------------------------------------------------------------------------------------------------------
# Contrôle de conformité (A47 A-1)
# ---------------------------------------------------------------------------------------------------------------------

def good(tmp_path):
    planner = jan_planner(tmp_path, attachments=attachments_for(tmp_path, "tx7"))
    data = planner.fec_bytes()
    assert fec.validate_fec(data, planner.dialect, 2027, 1) == []
    return planner, cells(data)


def col(name):
    return fec.FEC_COLUMNS.index(name)


def test_entry_numbers_are_continuous_per_journal(tmp_path):
    planner, table = good(tmp_path)
    numbers = {}
    for row in table[1:]:
        numbers.setdefault(row[0], []).append(int(row[col("EcritureNum")]))
    for journal, values in numbers.items():
        assert sorted(set(values)) == list(range(1, max(values) + 1)), journal
    assert set(numbers) == {b"AC", b"BQ"}


@pytest.mark.parametrize("name,value,expected", [
    ("EcritureLib", b"", "EcritureLib vide"),
    ("CompteLib", b"", "CompteLib vide"),
    ("PieceRef", b"", "PieceRef vide"),
    ("EcritureDate", b"20271332", "pas une date valide"),
    ("EcritureDate", b"20270205", "hors du mois"),
    ("PieceDate", b"2027-01-05", "PieceDate"),
    ("CompAuxLib", b"", "CompAuxNum et CompAuxLib"),
    ("EcritureLet", b"ZZ", "EcritureLet et DateLet"),
    ("Montantdevise", b"5,00", "Montantdevise et Idevise"),
    ("Idevise", b"EUR", "Montantdevise et Idevise"),
    ("PieceRef", b"BQ 2701/001", "lettres, chiffres et tirets"),
    ("CompteNum", b"51A00000", "non numérique"),
    ("Debit", b"-12,00", "montant positif"),
    ("Debit", b"12,5", "montant positif"),
    ("Debit", b"1 200,00", "montant positif"),
    ("Debit", b"12,00", "jamais les deux"),
])
def test_each_rule_flags_the_faulty_line(tmp_path, name, value, expected):
    planner, table = good(tmp_path)
    target = 1 if name != "CompAuxLib" else next(i for i, r in enumerate(table) if i and r[col("CompAuxNum")])
    if name in ("EcritureLet",):
        target = next(i for i, r in enumerate(table) if i and r[col("EcritureLet")])
        table[target][col("EcritureLet")] = value
        table[target][col("DateLet")] = b""
    elif name == "Debit":
        target = next(i for i, r in enumerate(table) if i and r[col("Credit")] != b"0,00")        # ligne au crédit : on y ajoute un débit
        table[target][col(name)] = value
    else:
        table[target][col(name)] = value
    found = anomalies(planner, table)
    assert found and expected in messages(found), found
    assert any(n == target + 1 for n, _ in found)                                       # numéro de ligne du fichier


def test_unbalanced_entry_gap_and_header_problems(tmp_path):
    planner, table = good(tmp_path)
    broken = [list(r) for r in table]
    broken[2][col("Credit")] = b"1,00"
    broken[2][col("Debit")] = b"0,00"
    assert "déséquilibrée" in messages(anomalies(planner, broken)) or "jamais les deux" in messages(anomalies(planner, broken))
    gap = [list(r) for r in table]
    for r in gap[1:]:
        if r[0] == b"BQ":
            r[col("EcritureNum")] = str(int(r[col("EcritureNum")]) + 1).encode()
    assert "1 attendu" in messages(anomalies(planner, gap))
    swapped = [list(r) for r in table]
    swapped[0][0], swapped[0][1] = swapped[0][1], swapped[0][0]
    assert "en-tête" in messages(anomalies(planner, swapped))
    short = [list(r) for r in table]
    short[0] = short[0][:17]
    assert "18 colonnes" in messages(anomalies(planner, short))
    short = [list(r) for r in table]
    short[3] = short[3][:17]
    assert "17 colonnes au lieu de 18" in messages(anomalies(planner, short))


def test_unbalanced_entry_is_reported_with_its_first_line(tmp_path):
    planner, table = good(tmp_path)
    table[1][col("Debit")], table[1][col("Credit")] = b"13,00", b"0,00"
    found = anomalies(planner, table)
    assert any("déséquilibrée" in m and n == 2 for n, m in found)


def test_encoding_and_stray_line_breaks(tmp_path):
    planner, _ = good(tmp_path)
    d = fec.Dialect(encoding="utf-8")
    assert "non transcriptible" in messages(fec.validate_fec(b"\xff\xfe\x00", d))
    assert "saut de ligne" in messages(fec.validate_fec(b"x\ty", planner.dialect))
    data = planner.fec_bytes().replace(b"\r\n", b"\n", 1)
    assert fec.validate_fec(data, planner.dialect, 2027, 1)                          # fin de ligne mélangée refusée


def test_piece_ref_longer_than_the_firm_limit_is_flagged(tmp_path):
    planner, table = good(tmp_path)
    planner.dialect.piece_max = 12
    table[1][col("PieceRef")] = b"BQ-2701-0010000"
    assert "12 caractères au plus" in messages(anomalies(planner, table))


def test_write_blocks_with_the_faulty_line_and_ships_nothing(tmp_path):
    bad = sale_for(pieces=(), date="2027-02-03")                                      # vente datée hors du mois
    planner = jan_planner(tmp_path, sales=[bad])
    out = tmp_path / "out"
    with pytest.raises(fec.FecError) as error:
        planner.write(str(out), "123456789")
    assert "ligne" in str(error.value) and "hors du mois" in str(error.value) and "VT-1" in str(error.value)
    assert not out.exists() or os.listdir(out) == []


def test_blocked_fec_is_a_red_error_while_statement_and_month_zip_still_ship(tmp_path):
    bad = sale_for(pieces=(), date="2027-02-03")
    planner = jan_planner(tmp_path, sales=[bad])
    planner.siren = "123456789"
    report = status.Report("solio")
    month = tmp_path / "month"
    assert gta.writeFec(gta.Society.SOLIO, planner, str(month), report) is None
    assert report.errors and "hors du mois" in str(report.errors[0])
    assert not month.exists() or not [n for n in os.listdir(month) if n.endswith(".zip")]
    path = releve.produce("solio", 2027, 1, str(tmp_path / "rel"), [tx(7, "debit", 1200, "Google", when="2027-01-05")], {}, planner=planner)
    assert os.path.exists(path)                                                         # le relevé HTML sort quand même


# ---------------------------------------------------------------------------------------------------------------------
# Pièces jointes : un seul PDF par pièce, nommé <PieceRef>.pdf
# ---------------------------------------------------------------------------------------------------------------------

def jpeg_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 20, 20)).save(buffer, "JPEG")
    return buffer.getvalue()


def records(tmp_path, *files):
    out = []
    for i, (name, data) in enumerate(files):
        path = tmp_path / f"r{i}_{name}"
        path.write_bytes(data)
        out.append({"path": str(path), "name": name, "sha256": "x"})
    return out


def zip_contents(path):
    with zipfile.ZipFile(path) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


def test_several_receipts_of_a_piece_are_merged_in_order_into_one_pdf(tmp_path):
    receipts = {"tx7": records(tmp_path, ("a.pdf", valid_pdf(1, width=100)), ("photo.jpg", jpeg_bytes()), ("b.pdf", valid_pdf(2, width=300)))}
    planner = jan_planner(tmp_path, attachments=receipts)
    path = planner.write(str(tmp_path / "out"), "123456789")
    files = zip_contents(path)
    assert sorted(files) == ["123456789FEC20270131.txt", "BQ-2701-001.pdf"]
    reader = pypdf.PdfReader(io.BytesIO(files["BQ-2701-001.pdf"]))
    assert len(reader.pages) == 4
    assert [round(float(p.mediabox.width)) for p in reader.pages] == [100, 40, 300, 300]       # l'ordre des justificatifs
    assert planner.ops[0]["pdfs"] == ["BQ-2701-001.pdf"]


def test_every_pdf_maps_to_a_piece_ref_opens_and_nothing_else_is_in_the_zip(tmp_path):
    receipts = {"tx7": records(tmp_path, ("a.pdf", valid_pdf()), ("b.pdf", valid_pdf())),
                "tx8": records(tmp_path, ("c.pdf", valid_pdf()))}
    sale = sale_for(pieces=(), piece="V/27 01#5", pdf=valid_pdf())
    planner = jan_planner(tmp_path, attachments=receipts, sales=[sale])
    files = zip_contents(planner.write(str(tmp_path / "out"), "123456789"))
    txt = [n for n in files if n.endswith(".txt")]
    assert len(txt) == 1 and len(files) > 2
    refs = {r["PieceRef"] for r in fec.parse_fec(files[txt[0]])}
    pdfs = [n for n in files if n.endswith(".pdf")]
    assert pdfs and set(pdfs) == {r + ".pdf" for r in refs if r + ".pdf" in files} == {"BQ-2701-001.pdf", "BQ-2701-002.pdf", "V-27-01-5.pdf"}
    for name in pdfs:
        assert name[:-4] in refs
        assert len(pypdf.PdfReader(io.BytesIO(files[name])).pages) >= 1
    assert all(__import__("re").fullmatch(r"[A-Za-z0-9-]+", r) for r in refs)
    assert len(files) == 1 + len(pdfs)


def test_piece_refs_are_unique_after_sanitising(tmp_path):
    sales = [sale_for(pieces=(), piece="A/1", pdf=valid_pdf()), sale_for(pieces=(), piece="A-1", pdf=valid_pdf(2))]
    planner = jan_planner(tmp_path, sales=sales)
    files = zip_contents(planner.write(str(tmp_path / "out"), "123456789"))
    pdfs = sorted(n for n in files if n.endswith(".pdf"))
    assert pdfs == ["A-1-2.pdf", "A-1.pdf"]
    assert {r["PieceRef"] for r in fec.parse_fec(files["123456789FEC20270131.txt"])} >= {"A-1", "A-1-2"}


def test_unreadable_receipt_is_dropped_with_a_warning_and_the_rest_is_kept(tmp_path):
    receipts = {"tx7": records(tmp_path, ("junk.pdf", b"%PDF-1.4 not really"), ("ok.pdf", valid_pdf(1)))}
    planner = jan_planner(tmp_path, attachments=receipts)
    files = zip_contents(planner.write(str(tmp_path / "out"), "123456789"))
    assert len(pypdf.PdfReader(io.BytesIO(files["BQ-2701-001.pdf"])).pages) == 1
    assert any("junk.pdf" in p for p in planner.problems)


def test_piece_without_any_readable_receipt_has_no_pdf_and_no_dangling_link(tmp_path):
    receipts = {"tx7": records(tmp_path, ("junk.pdf", b"%PDF-1.4 not really"))}
    planner = jan_planner(tmp_path, attachments=receipts)
    files = zip_contents(planner.write(str(tmp_path / "out"), "123456789"))
    assert [n for n in files if n.endswith(".pdf")] == []
    assert all(not e.get("pdf") for e in planner.entries)


def test_zip_is_written_atomically(tmp_path, monkeypatch):
    planner = jan_planner(tmp_path)
    out = tmp_path / "out"

    def boom(source, target):
        raise OSError("disque plein")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        planner.write(str(out), "123456789")
    assert os.listdir(out) == []                                                       # ni zip ni fichier temporaire


# ---------------------------------------------------------------------------------------------------------------------
# Essai à blanc
# ---------------------------------------------------------------------------------------------------------------------

def november_ledger(tmp_path):
    lines = (bank_pair(1, "20260915", "FGOOGLE", 816, "GOOGLE", piece="BQ-2609-S01")                       # historique : appris
             + bank_pair(2, "20261105", "FGOOGLE", 1200, "GOOGLE", piece="BQ-2611-N01")                     # novembre : identique à l'outil
             + bank_pair(3, "20261108", "FPEPIN", 4690, "PEPINIERE DUMAS", piece="BQ-2611-N02")             # novembre : le cabinet a un autre code
             + bank_pair(4, "20261112", "FDIVERS", 999, "DIVERS", piece="BQ-2611-N03"))                     # novembre : sans opération Qonto
    return ledger_from(lines, tmp_path)


def november_transactions():
    return [tx(1, "debit", 816, "Google", when="2026-09-15", settled_balance_cents=99184),
            tx(2, "debit", 1200, "Google", when="2026-11-05", settled_balance_cents=97984),
            tx(3, "debit", 4690, "Pépinière Dumas", when="2026-11-08", settled_balance_cents=93294),
            tx(4, "debit", 300, "Café Inconnu", when="2026-11-20", settled_balance_cents=92994)]


def test_dry_run_compares_with_the_firm_and_never_learns_the_tested_month(tmp_path, monkeypatch):
    register = tmp_path / "registre"
    register.mkdir()
    monkeypatch.setattr(fec, "FEC_DIR", str(register))
    ledger = november_ledger(tmp_path)
    out = tmp_path / "essai"
    result = fec_dryrun.run("solio", 2026, 11, str(out), ledger=ledger, transactions=november_transactions(), siren="915345678")
    known = result["planner"].knowledge.ledger
    assert max(e["date"] for f in known.files for e in f["entries"]) < datetime.date(2026, 11, 1)
    assert result["anomalies"] == [] and os.path.basename(result["path"]) == "915345678FEC20261130.zip"
    comparison = result["comparison"]
    by_third = {r["third"]: r for r in comparison["rows"]}
    assert by_third["Google"]["status"] == "match" and by_third["Google"]["state"] == "sure"
    assert by_third["Pépinière Dumas"]["status"] == "diff"                                # FPEPINIERE (outil) contre FPEPIN (cabinet)
    assert by_third["Café Inconnu"]["status"] == "missing"
    assert [(e["theirs"]) for e in comparison["extra"]] == ["401 FDIVERS"]
    assert (comparison["matches"], comparison["differences"], comparison["missing"]) == (1, 1, 1)
    text = fec_dryrun.report(result, "solio", 2026, 11)
    assert "FEC conforme" in text and "ECART" in text and "SANS ECRITURE" in text and "SANS OPERATION" in text


def test_dry_run_does_not_touch_the_export_register(tmp_path, monkeypatch):
    register = tmp_path / "registre"
    register.mkdir()
    monkeypatch.setattr(fec, "FEC_DIR", str(register))
    ledger = november_ledger(tmp_path)
    before = sorted(os.listdir(register))
    fec_dryrun.run("solio", 2026, 11, str(tmp_path / "essai"), ledger=ledger, transactions=november_transactions(), siren="915345678")
    assert sorted(os.listdir(register)) == before and not (register / fec.EXPORTS_FILE).exists()
    assert fec.exported_months("solio", str(register)) == {}
    fec.mark_exported("solio", 2026, 11, str(register))                                  # même un mois déjà exporté s'essaie
    fec_dryrun.run("solio", 2026, 11, str(tmp_path / "essai2"), ledger=ledger, transactions=november_transactions(), siren="915345678")
    assert fec.exported_months("solio", str(register)) == {"2026-11": datetime.date.today().strftime("%d/%m/%Y")}


def test_dry_run_refuses_to_write_into_the_register(tmp_path, monkeypatch, capsys):
    register = tmp_path / "registre"
    (register / "solio").mkdir(parents=True)
    monkeypatch.setattr(fec, "FEC_DIR", str(register))
    ledger = november_ledger(tmp_path)
    for target in (register, register / "solio", register / "solio" / "sous-dossier"):
        with pytest.raises(fec_dryrun.DryRunRefused):
            fec_dryrun.run("solio", 2026, 11, str(target), ledger=ledger, transactions=november_transactions(), siren="915345678")
    other = tmp_path / "autre"
    other.mkdir()
    (other / "exports.json").write_text("{}")
    with pytest.raises(fec_dryrun.DryRunRefused):
        fec_dryrun.run("solio", 2026, 11, str(other), ledger=ledger, transactions=november_transactions(), siren="915345678")
    assert fec_dryrun.main(["solio", "2026-11", "--out", str(register)]) == 2          # la ligne de commande refuse avant tout réseau
    assert "n'écrit jamais" in capsys.readouterr().out
    assert os.listdir(register) == ["solio"] and os.listdir(register / "solio") == []


def test_dry_run_reports_anomalies_and_writes_no_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(fec, "FEC_DIR", str(tmp_path / "fec"))
    ledger = november_ledger(tmp_path)
    result = fec_dryrun.run("solio", 2026, 11, str(tmp_path / "essai"), ledger=ledger, transactions=november_transactions(),
                            siren="915345678", sales=[sale_for(pieces=(), date="2026-12-03")])
    assert result["anomalies"] and not result["path"] and not (tmp_path / "essai").exists()
    assert "CONFORMITE" in fec_dryrun.report(result, "solio", 2026, 11)


# --- Revue : lignes nulles, codes du cabinet, pièces courtes, relevé = zip -----------------------------------------------

def zero_planner(tmp_path, ops, **kwargs):
    ledger = purchase_ledger(tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge, **kwargs)
    planner.plan(ops, planner.bank_pieces(len(ops), "2701"), {})
    return planner


def test_zero_euro_operation_stays_out_of_the_fec_but_in_the_statement(tmp_path):
    ops = [tx(7, "debit", 1200, "Google", when="2027-01-05"), tx(8, "debit", 0, "Frais offerts", when="2027-01-06")]
    planner = zero_planner(tmp_path, ops)
    assert planner.ops[1]["entries"] == [] and "0 €" in planner.ops[1]["why"] and planner.ops[1]["state"] == "verif"
    data = planner.check()                                                           # aucune anomalie
    assert b"FRAIS OFFERTS" not in data and planner.counts()["verif"] >= 1
    path = planner.write(str(tmp_path / "out"), "123456789")
    assert zip_contents(path)


def test_null_lines_and_zero_invoices_and_empty_allocation_groups_are_never_emitted(tmp_path):
    sale = sale_for(pieces=())
    sale["lines"].append({"account": "44571200", "aux": "", "auxLabel": "", "debitCents": 0, "creditCents": 0})
    nothing = sale_for(pieces=(), piece="VT-2", total=0)
    invoice = {"number": "F-0", "issue_date": "2027-01-04", "status": "paid", "total_amount": {"value": "0.00"},
               "vat_amount": {"value": "0.00"}, "client": {"name": "Zero SARL"}}
    planner = zero_planner(tmp_path, [tx(7, "debit", 1200, "Google", when="2027-01-05")], sales=[sale, nothing],
                           invoices=[invoice])
    assert [e["piece"] for e in planner.entries if e["journal"] == "VT"] == ["VT-1"]
    assert all(l["debit"] or l["credit"] for e in planner.entries for l in e["lines"])
    assert planner.check()


def test_validator_still_refuses_a_null_line(tmp_path):
    planner, table = good(tmp_path)
    table[1][col("Debit")] = table[1][col("Credit")] = b"0,00"
    assert "ni aucun" in messages(anomalies(planner, table))


def test_auxiliary_code_reused_from_the_firm_ledger_is_accepted_as_is(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261101", "F_GOOGLE", 816, "GOOGLE", piece="BANQUE-2026-001") +
                         bank_pair(2, "20261102", "F-CASTO", 500, "CASTO", piece="BANQUE-2026-002") +
                         bank_pair(3, "20261103", "F.X", 300, "XX", piece="BANQUE-2026-003"), tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    planner.plan([tx(7, "debit", 1200, "Google", when="2027-01-05")], ["BQ-2701-001"], {})
    data = planner.fec_bytes()
    assert b"F_GOOGLE" in data
    assert planner.check() == data
    assert fec.validate_fec(data, planner.dialect, 2027, 1) != []                    # sans le grand livre : alphabet strict
    assert fec.validate_fec(data, planner.dialect, 2027, 1, {"F_GOOGLE": "GOOGLE"}) == []
    tab = data.replace(b"F_GOOGLE", b"F\tGOOGLE")
    assert fec.validate_fec(tab, planner.dialect, 2027, 1, {"F\tGOOGLE": "x"})       # tabulation jamais acceptée


def test_short_firm_piece_refs_shorten_ours_and_fail_clearly_when_nothing_fits(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE", piece="BQ2611001"), tmp_path)
    assert ledger.dialect.piece_max == 9                                             # plus de plancher à 11
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    ops = [tx(7, "debit", 1200, "Google", when="2027-01-05"), tx(8, "debit", 400, "Google", when="2027-01-06")]
    pieces = planner.bank_pieces(2, "2701")
    assert pieces == ["BQ2701001", "BQ2701002"]
    planner.plan(ops, pieces, {})
    data = planner.check()
    assert {len(cells[col("PieceRef")]) for cells in [l.split(b"\t") for l in data.split(b"\r\n")[1:] if l]} == {9}
    planner.dialect.piece_max = 5
    assert planner.bank_pieces(2, "2701") == ["BQ001", "BQ002"]
    planner.dialect.piece_max = 4
    with pytest.raises(fec.FecError, match="4 caractères"):
        planner.bank_pieces(2, "2701")


def test_statement_shows_the_fec_piece_ref_and_only_pdfs_that_are_in_the_zip(tmp_path):
    ledger = ledger_from(bank_pair(1, "20261101", "FGOOGLE", 816, "GOOGLE", piece="BQ2611001"), tmp_path)
    knowledge = fec.learn(ledger, [tx(1, "debit", 816, "Google", when="2026-11-01")])
    planner = fec.Planner("solio", 2027, 1, knowledge)
    attachments = {"tx1": [fec_receipt(tmp_path, "good.pdf", valid_pdf())],
                   "tx2": [fec_receipt(tmp_path, "bad.pdf", b"%PDF-1.4 not really")]}
    transactions = [tx(1, "debit", 1200, "Google", when="2027-01-05", settled_balance_cents=98800),
                    tx(2, "debit", 400, "Google", when="2027-01-06", settled_balance_cents=98400)]
    path = releve.produce("solio", 2027, 1, str(tmp_path / "out"), transactions, attachments, planner=planner)
    data = json.loads(releve.DATA_PATTERN.search(open(path, encoding="utf-8").read()).group(1))
    first, second = data["ops"]
    assert [e["piece"] for e in first["ent"]] == ["BQ2701001"] and first["piece"] == "BQ2701001"
    assert first["pdfs"] == ["BQ2701001.pdf"] and second["pdfs"] == []               # le PDF écarté n'a pas de lien
    zipped = zip_contents(planner.write(str(tmp_path / "out"), "123456789"))
    assert sorted(n for n in zipped if n.endswith(".pdf")) == ["BQ2701001.pdf"]


@pytest.mark.parametrize("text", ["20261105 10:30:00", "20261105103000", "20261105 1030", "20261105T10:30:00"])
def test_fec_date_accepts_a_date_followed_by_a_time(text):
    assert fec._fec_date(text) == datetime.date(2026, 11, 5)
    assert fec._fec_date("20261105") == datetime.date(2026, 11, 5)
