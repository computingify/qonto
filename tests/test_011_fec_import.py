"""Spec 011, F2 — onglet « FEC du cabinet » : dépôt, contrôle, rangement, état, retrait. Données et SIREN inventés."""

import datetime
import io
import json
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fec  # noqa: E402
import fec_import  # noqa: E402

SIRENS = {"adn-dev": "913123456", "adn-group": "914234567", "solio": "915345678"}
TODAY = datetime.date(2026, 12, 15)


def line(journal, num, date, compte, aux="", auxlib="", piece="P1", debit="0,00", credit="0,00"):
    return "\t".join([journal, journal, str(num), date, compte, "Compte", aux, auxlib, piece, date, "LIB", debit, credit,
                      "", "", date, "", ""])


def fec_file(extra=(), header=None):
    rows = [line("BQ", 1, "20251105", "401", "FGOOGLE", "GOOGLE", debit="12,00"),
            line("BQ", 1, "20251105", "51200000", credit="12,00"),
            line("BQ", 2, "20251106", "411", "CAVISTO", "AVISTO", credit="30,00"),
            line("BQ", 2, "20251106", "51200000", debit="30,00")] + list(extra)
    head = header or "\t".join(fec.FEC_COLUMNS)
    return ("\r\n".join([head] + rows) + "\r\n").encode("latin-1")


def run(items, tmp_path, today=TODAY, sirens=None):
    return fec_import.import_files(items, today=today, sirens=sirens or SIRENS, base=str(tmp_path / "fec"))


def status(result, index=0):
    return result["results"][index]["status"]


def stored(tmp_path, society):
    folder = tmp_path / "fec" / society
    return sorted(os.listdir(folder)) if folder.is_dir() else []


def test_new_file_is_stored_under_its_canonical_name(tmp_path):
    result = run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    item = result["results"][0]
    assert item["status"] == "imported" and item["society"] == "solio" and item["closing"] == "20250930"
    assert (item["entries"], item["third_parties"]) == (2, 2)
    assert stored(tmp_path, "solio") == ["915345678FEC20250930.txt"]
    assert (tmp_path / "fec" / "solio" / "915345678FEC20250930.txt").read_bytes() == fec_file()
    assert not [n for n in os.listdir(tmp_path / "fec" / "solio") if n.startswith(".")]      # aucun fichier temporaire


def test_company_is_recognised_by_siren_not_by_the_rest_of_the_name(tmp_path):
    result = run([("913123456FEC20260930 (1).txt", fec_file()), ("914234567FEC20260930_final.txt", fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")]))], tmp_path)
    assert [r["society"] for r in result["results"]] == ["adn-dev", "adn-group"]
    assert stored(tmp_path, "adn-dev") == ["913123456FEC20260930.txt"]


def test_same_company_and_closing_with_other_content_replaces(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    newer = fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")])
    later = datetime.date(2027, 1, 20)
    result = run([("915345678FEC20250930.txt", newer)], tmp_path, today=later)
    item = result["results"][0]
    assert item["status"] == "replaced" and "15/12/2026" in item["detail"] and item["entries"] == 3
    assert stored(tmp_path, "solio") == ["915345678FEC20250930.txt"]
    assert (tmp_path / "fec" / "solio" / "915345678FEC20250930.txt").read_bytes() == newer


def test_identical_content_is_already_imported_whatever_the_name(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    before = (tmp_path / "fec" / "imports.json").read_text()
    result = run([("915345678FEC20260930.txt", fec_file())], tmp_path, today=datetime.date(2027, 2, 1))
    item = result["results"][0]
    assert item["status"] == "duplicate" and "15/12/2026" in item["detail"] and item["first_import"] == "2026-12-15"
    assert stored(tmp_path, "solio") == ["915345678FEC20250930.txt"]                 # rien d'autre n'a été rangé
    register = json.loads((tmp_path / "fec" / "imports.json").read_text())
    assert list(register["files"]["solio"].values())[0]["received"] == "2026-12-15"   # reçu à la date du premier import
    assert before != json.dumps(register)                                             # seul l'historique a bougé


@pytest.mark.parametrize("name,data,reason", [
    ("FEC2025.txt", fec_file(), "SIREN"),
    ("999888777FEC20250930.txt", fec_file(), "inconnu"),
    ("915345678FEC20251399.txt", fec_file(), "date de clôture"),
    ("915345678FEC20250930.txt", b"", "vide"),
    ("915345678FEC20250930.txt", "\r\n".join(["JournalCode\tJournalLib", "BQ\tQONTO"]).encode(), "colonnes au lieu de 18"),
    ("915345678FEC20250930.txt", fec_file(header="\t".join(fec.FEC_COLUMNS[:17] + ["Autre"])), "manque Idevise"),
    ("915345678FEC20250930.txt", fec_file([line("BQ", 3, "20251399", "51200000", debit="1,00")]), "EcritureDate"),
    ("915345678FEC20250930.txt", fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00")]), "déséquilibrée"),
    ("915345678FEC20250930.pdf", b"%PDF-1.4", "extension"),
])
def test_refused_files_are_not_stored_and_say_why(tmp_path, name, data, reason):
    result = run([(name, data)], tmp_path)
    item = result["results"][0]
    assert item["status"] == "refused" and reason in item["detail"]
    assert stored(tmp_path, "solio") == [] and stored(tmp_path, "adn-dev") == []


def test_zip_with_several_fec_reads_each_one(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("913123456FEC20250930.txt", fec_file())
        archive.writestr("913123456FEC20260930.txt", fec_file([line("BQ", 3, "20261107", "51200000", debit="1,00"), line("BQ", 3, "20261107", "47100000", credit="1,00")]))
        archive.writestr("__MACOSX/._913123456FEC20250930.txt", b"junk")
        archive.writestr("lisez-moi.pdf", b"%PDF")
    result = run([("cabinet.zip", buffer.getvalue())], tmp_path)
    assert [r["status"] for r in result["results"]] == ["imported", "imported"]
    assert result["results"][0]["name"] == "cabinet.zip › 913123456FEC20250930.txt"
    assert stored(tmp_path, "adn-dev") == ["913123456FEC20250930.txt", "913123456FEC20260930.txt"]


def test_broken_or_empty_zip_is_refused(tmp_path):
    assert status(run([("a.zip", b"not a zip")], tmp_path)) == "refused"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.pdf", b"%PDF")
    assert "aucun FEC" in run([("b.zip", buffer.getvalue())], tmp_path)["results"][0]["detail"]


def test_names_cannot_escape_the_society_folder(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../../../913123456FEC20250930.txt", fec_file())
    result = run([("..\\..\\x.zip", buffer.getvalue()), ("../../913123456FEC20240930.txt", fec_file())], tmp_path)
    assert [r["status"] for r in result["results"]] == ["imported", "duplicate"]
    assert stored(tmp_path, "adn-dev") == ["913123456FEC20250930.txt"]
    created = [os.path.join(d, f) for d, _, fs in os.walk(tmp_path) for f in fs]
    assert all(str(tmp_path / "fec") in p for p in created)


def test_unconfigured_siren_is_refused_and_listed_as_missing(tmp_path):
    sirens = dict(SIRENS, **{"adn-group": ""})
    result = run([("914234567FEC20250930.txt", fec_file())], tmp_path, sirens=sirens)
    assert status(result) == "refused" and "inconnu" in result["results"][0]["detail"]
    state = fec_import.state(today=TODAY, sirens=sirens, base=str(tmp_path / "fec"))
    group = next(s for s in state["societies"] if s["id"] == "adn-group")
    assert group["status"] == "missing_siren" and group["config_key"] == "qonto.adn-group.siren"


def test_oversized_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(fec_import, "MAX_FILE", 100)
    assert "volumineux" in run([("915345678FEC20250930.txt", fec_file())], tmp_path)["results"][0]["detail"]


def test_state_lists_exercises_counts_and_status(tmp_path):
    base = str(tmp_path / "fec")
    state = fec_import.state(today=TODAY, sirens=SIRENS, base=base)
    assert [s["status"] for s in state["societies"]] == ["none", "none", "none"] and not state["reminder"]
    run([("915345678FEC20250930.txt", fec_file()), ("915345678FEC20260930.txt", fec_file([line("BQ", 3, "20261107", "51200000", debit="1,00"), line("BQ", 3, "20261107", "47100000", credit="1,00")]))], tmp_path)
    state = fec_import.state(today=TODAY, sirens=SIRENS, base=base)
    solio = state["societies"][2]
    assert solio["status"] == "ok" and solio["siren"] == "915345678"
    assert [(e["closing"], e["closing_label"], e["received_label"], e["entries"], e["third_parties"]) for e in solio["exercises"]] == [
        ("20260930", "30/09/2026", "15/12/2026", 3, 2), ("20250930", "30/09/2025", "15/12/2026", 2, 2)]
    assert state["history"][0]["summary"] == "2 FEC importés"


def test_quarterly_reminder_after_three_months(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    base = str(tmp_path / "fec")
    on_time = fec_import.state(today=datetime.date(2027, 3, 15), sirens=SIRENS, base=base)
    assert on_time["societies"][2]["status"] == "ok" and not on_time["reminder"]
    late = fec_import.state(today=datetime.date(2027, 3, 16), sirens=SIRENS, base=base)
    assert late["societies"][2]["status"] == "stale" and late["reminder"]
    assert late["societies"][0]["status"] == "none"             # sans FEC : « Aucun FEC », pas de rappel


def test_remove_exercise_deletes_the_file_and_logs_it(tmp_path):
    base = str(tmp_path / "fec")
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    assert not fec_import.remove_exercise("solio", "20990930", today=TODAY, base=base)
    assert not fec_import.remove_exercise("../x", "20250930", today=TODAY, base=base)
    assert fec_import.remove_exercise("solio", "20250930", today=TODAY, base=base)
    assert stored(tmp_path, "solio") == []
    state = fec_import.state(today=TODAY, sirens=SIRENS, base=base)
    assert state["history"][0]["summary"] == "FEC retiré" and "SOLIO" in state["history"][0]["detail"]
    assert status(run([("915345678FEC20250930.txt", fec_file())], tmp_path)) == "imported"      # redéposable après retrait


def test_legacy_file_with_another_name_is_replaced_by_closing_date(tmp_path):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    (folder / "cabinet_FEC20250930_v1.txt").write_bytes(fec_file())
    newer = fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")])
    result = run([("915345678FEC20250930.txt", newer)], tmp_path)
    assert status(result) == "replaced"
    assert stored(tmp_path, "solio") == ["915345678FEC20250930.txt"]


def test_history_is_kept_in_imports_json_newest_first(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    run([("nope.txt", b"x")], tmp_path, today=datetime.date(2027, 1, 2))
    register = json.loads((tmp_path / "fec" / "imports.json").read_text())
    assert [h["summary"] for h in register["history"]] == ["1 refusé", "1 FEC importé"]
    assert register["history"][0]["items"][0]["status"] == "refused"


def test_load_dir_ignores_the_register_and_temporary_files(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    folder = tmp_path / "fec" / "solio"
    (folder / ".tmp-x.part").write_bytes(b"partial")
    ledger = fec.load_dir(str(folder))
    assert [f["name"] for f in ledger.files] == ["915345678FEC20250930.txt"]


def test_a_failed_write_leaves_no_partial_file_and_keeps_the_old_one(tmp_path, monkeypatch):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    newer = fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")])

    def boom(source, target):
        raise OSError("disque plein")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        run([("915345678FEC20250930.txt", newer)], tmp_path)
    monkeypatch.undo()
    assert os.listdir(tmp_path / "fec" / "solio") == ["915345678FEC20250930.txt"]
    assert (tmp_path / "fec" / "solio" / "915345678FEC20250930.txt").read_bytes() == fec_file()


def test_routes_import_state_and_remove(tmp_path, monkeypatch):
    import gui_launcher
    monkeypatch.setattr(fec, "FEC_DIR", str(tmp_path / "fec"))
    monkeypatch.setattr(fec_import, "sirens_of", lambda sirens=None: dict(SIRENS))
    client = gui_launcher.app.test_client()
    assert client.post("/api/fec/import").status_code == 400
    answer = client.post("/api/fec/import", data={"files": [(io.BytesIO(fec_file()), "915345678FEC20250930.txt"),
                                                            (io.BytesIO(b"x"), "bad.txt")]},
                         content_type="multipart/form-data")
    body = answer.get_json()
    assert answer.status_code == 200 and [r["status"] for r in body["results"]] == ["imported", "refused"]
    assert body["state"]["societies"][2]["exercises"][0]["closing"] == "20250930"
    assert client.get("/api/fec").get_json()["history"][0]["summary"] == "1 FEC importé · 1 refusé"
    assert client.post("/api/fec/remove", json={"society": "solio", "closing": "20990101"}).status_code == 404
    removed = client.post("/api/fec/remove", json={"society": "solio", "closing": "20250930"})
    assert removed.status_code == 200 and removed.get_json()["state"]["societies"][2]["exercises"] == []


# --- Revue : fichiers hors FEC, ancienneté, clôture unique -----------------------------------------------------------

def test_non_fec_files_in_the_folder_never_break_state_import_or_removal(tmp_path):
    run([("915345678FEC20250930.txt", fec_file())], tmp_path)
    folder = tmp_path / "fec" / "solio"
    (folder / "notes.pdf").write_bytes(b"%PDF")
    (folder / "Thumbs.db").write_bytes(b"\x00\x01")
    base = str(tmp_path / "fec")
    state = fec_import.state(today=TODAY, sirens=SIRENS, base=base)
    solio = next(s for s in state["societies"] if s["id"] == "solio")
    assert [e["closing"] for e in solio["exercises"]] == ["20250930"]               # les deux fichiers sont ignorés
    assert status(run([("915345678FEC20260930.txt", fec_file([line("BQ", 3, "20261107", "51200000", debit="1,00"),
                                                                   line("BQ", 3, "20261107", "47100000", credit="1,00")]))], tmp_path)) == "imported"
    assert fec_import.remove_exercise("solio", "20250930", today=TODAY, base=base)
    assert (folder / "notes.pdf").exists() and (folder / "Thumbs.db").exists()      # jamais touchés


def test_an_older_version_of_the_same_exercise_does_not_replace_the_newer_one(tmp_path):
    older = fec_file()
    newer = fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")])
    run([("915345678FEC20250930.txt", newer)], tmp_path)
    result = run([("915345678FEC20250930.txt", older)], tmp_path, today=datetime.date(2027, 1, 3))
    item = result["results"][0]
    assert item["status"] == "older" and "plus ancienne" in item["detail"] and "07/11/2025" in item["detail"]
    assert (tmp_path / "fec" / "solio" / "915345678FEC20250930.txt").read_bytes() == newer
    assert result["summary"] == "1 refusé"
    # même dernière écriture, moins d'écritures : toujours plus ancien ; plus d'écritures : remplace
    assert status(run([("915345678FEC20250930.txt", newer)], tmp_path)) == "duplicate"


def test_a_stored_file_without_a_name_closing_is_the_same_exercise_everywhere(tmp_path):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    base = str(tmp_path / "fec")
    (folder / "export_cabinet.txt").write_bytes(fec_file())                          # dernière écriture : 06/11/2025
    assert fec_import.exercise_closing("export_cabinet.txt", fec_file()) == "20251106"
    assert fec_import.exercise_closing("915345678FEC20250930.txt", b"x") == "20250930"
    assert fec_import.exercise_closing("notes.pdf", b"%PDF") is None
    state = fec_import.state(today=TODAY, sirens=SIRENS, base=base)
    assert [e["closing"] for e in next(s for s in state["societies"] if s["id"] == "solio")["exercises"]] == ["20251106"]
    newer = fec_file([line("BQ", 3, "20251107", "51200000", debit="1,00"), line("BQ", 3, "20251107", "47100000", credit="1,00")])
    result = run([("915345678FEC20251106.txt", newer)], tmp_path)                    # même exercice : remplace, pas de doublon
    assert status(result) == "replaced"
    assert sorted(os.listdir(folder)) == ["915345678FEC20251106.txt"]
    assert fec_import.remove_exercise("solio", "20251106", today=TODAY, base=base) and os.listdir(folder) == []


def test_identical_content_under_a_non_canonical_name_is_renamed(tmp_path):
    folder = tmp_path / "fec" / "solio"
    folder.mkdir(parents=True)
    (folder / "cabinet_FEC20250930_v1.txt").write_bytes(fec_file())
    assert status(run([("915345678FEC20250930.txt", fec_file())], tmp_path)) == "duplicate"
    assert os.listdir(folder) == ["915345678FEC20250930.txt"]
