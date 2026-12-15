import datetime
import signal
from enum import Enum
import shutil
import os
import json
import qonto
import amazon
import telecom
import boursedirect
import sources
import sys
import extInfoAccess
import status
import subprocess
import traceback
import printElement
import decision
import guestflow
import releve
import fec
from datetime import datetime, date, timedelta, timezone
from dateutil.relativedelta import relativedelta

class Society(str, Enum):
    ADN_DEV = "adn-dev"
    ADN_GROUP = "adn-group"
    SOLIO = "solio"

SOCIETY_NAMES = {Society.ADN_DEV: "ADN-Dev", Society.ADN_GROUP: "ADN-Group", Society.SOLIO: "Solio"}

def getLastMonthDate(months_ago=1):
    # Get the current date and time
    current_datetime = datetime.now()
    if months_ago == 0:
        return current_datetime

    # Calculate the first day of the current month
    first_day_of_current_month = current_datetime.replace(day=1)

    # Calculate the last day of the specified month(s) ago
    last_day_of_last_month = first_day_of_current_month - timedelta(days=1)
    last_day_of_target_month = last_day_of_last_month - relativedelta(months=months_ago-1)
    return last_day_of_target_month

def getUserMonth():
    # Get user input for the number of months
    while True:
        try:
            months_ago = int(input("Enter the number of months (0 to 3): "))
            if 0 <= months_ago <= 3:
                break
            else:
                print("Invalid input. Please enter a number between 0 and 3.")
        except ValueError:
            print("Invalid input. Please enter a valid integer.")
    return months_ago

def zipfile(dir):
    print(">>>>> Zip the directory", dir)
    shutil.make_archive(dir, "zip", dir)

def buildQonto(dirName, date, society):
    return qonto.Qonto("https://thirdparty.qonto.com/v2/", dirName, date, society)

def openFileExplorer(path):
    try:
        # Using os.startfile to open the file explorer at the specified path
        # os.startfile(path)
        subprocess.run(['open', '-R', path])
    except Exception as e:
        print(f"An error occurred: {e}")

def parseSocietiesArg(argv):
    """
    Sociétés demandées par l'interface (spec 009, R6) : --societies adn-dev,solio.
    Renvoie (liste de Society dans l'ordre habituel, None), (toutes, None) sans l'option,
    ou (None, message) si une société est inconnue ou la liste vide.
    """
    if "--societies" not in argv:
        return list(Society), None
    index = argv.index("--societies")
    value = argv[index + 1] if index + 1 < len(argv) else ""
    names = [name.strip() for name in value.split(",") if name.strip()]
    known = {society.value for society in Society}
    unknown = [name for name in names if name not in known]
    if unknown:
        return None, "Société inconnue : " + ", ".join(unknown)
    if not names:
        return None, "Aucune société sélectionnée"
    return [society for society in Society if society.value in names], None


def parseMonthArg(argv, today=None, allowCurrent=False):
    """
    Mois demandé par l'interface (spec 001, F6) : --month AAAA_MM.
    Renvoie (date, None), (None, None) sans l'option, ou (None, message) si le
    mois est invalide, en cours ou futur : le relevé Qonto d'un mois n'est
    publié qu'au début du mois suivant (arbitrage A6).
    """
    if "--month" not in argv:
        return None, None
    index = argv.index("--month")
    value = argv[index + 1] if index + 1 < len(argv) else ""
    requested = convert_str_to_datetime(value)
    if not requested:
        return None, f"Mois invalide « {value} », format attendu AAAA_MM"
    today = today or datetime.now()
    label = amazon.month_label(requested.year, requested.month)
    if allowCurrent:
        # Spec 009, R3 : joindre les justificatifs reste permis sur le mois en cours, pas sur un mois à venir.
        if (requested.year, requested.month) > (today.year, today.month):
            return None, f"Impossible de joindre les justificatifs de {label} : ce mois n'a pas commencé"
    elif (requested.year, requested.month) >= (today.year, today.month):
        return None, (f"Impossible de générer {label} : le relevé Qonto du mois "
                      "n'est publié qu'au début du mois suivant")
    # Dernier jour du mois, comme getLastMonthDate().
    return requested + relativedelta(months=1) - timedelta(days=1), None


def convert_str_to_datetime(str_time):
    try:
        # Parse the string time as a datetime object
        result_datetime = datetime.strptime(str_time, "%Y_%m")
        return result_datetime
    except ValueError:
        return None


def processSocietyAttachments(society, lastMonth):
    """Spec 009, F1 : seulement les justificatifs (Google, CDVI, puis Amazon et opérateurs).
    Ni Bourse Direct, ni relevé, ni zip."""
    report = status.Report(society)
    status.running(society)
    dirName = lastMonth.strftime("%Y_%m_") + society
    qontoClient = buildQonto(dirName, lastMonth, society)
    try:
        qontoClient.addMissingAttachment()
        qontoClient.addSourceAttachments()
        report.absorb(qontoClient.report)
    except sources.StopRequested as stop:
        report.absorb(qontoClient.report)
        detail = "il manque : " + ", ".join(stop.missing) if stop.missing else ""
        if stop.files_joined:
            detail += f"{' ' if detail else ''}({stop.files_joined} fichier(s) joint(s) sur Qonto avant l'arrêt)"
        report.error("Arrêté à ta demande", detail)
        stop.report = report
        raise
    return report


ATTACHED_FILE_PREFIX = "@@ATTACHED_FILE|"


def attachAfter(argv):
    """
    Spec 009, F4 : `--attach <société> <fichier json>`. Le fichier contient {id de transaction: [chemins]}
    (des fichiers déposés dans le dossier d'uploads). Joint chacun sur Qonto et publie
    @@ATTACHED|{"ok": [ids], "failed": {id: message}} avant de rendre 0 (tout joint) ou 1.
    """
    index = argv.index("--attach")
    name = argv[index + 1] if index + 1 < len(argv) else ""
    path = argv[index + 2] if index + 2 < len(argv) else ""
    known = {society.value: society for society in Society}
    if name not in known:
        print(f"ERROR Société inconnue : {name}")
        return 1
    try:
        with open(path, encoding="utf-8") as handle:
            wanted = json.load(handle)
    except (OSError, ValueError) as e:
        print(f"ERROR Fichier des justificatifs illisible : {e}")
        return 1
    qontoClient = buildQonto("", datetime.now(), known[name])
    done, failed = [], {}
    try:
        for transactionId, paths in wanted.items():
            for filePath in paths:
                if not decision.inside_uploads(filePath):
                    failed[transactionId] = "Fichier refusé : hors du dossier des fichiers déposés"
                    continue
                fileName = os.path.basename(filePath)
                before = len(qontoClient.report.errors)
                try:
                    joined = qontoClient.addAttachment(transactionId, filePath, fileName, f"{name} · {fileName}")
                except Exception as e:  # réseau coupé, délai dépassé : les fichiers suivants sont quand même tentés
                    joined, error = False, f"Envoi de « {fileName} » impossible ({type(e).__name__}: {e})"
                else:
                    error = (qontoClient.report.errors[before:] or [f"Envoi de « {fileName} » refusé par Qonto"])[-1]
                if joined:
                    # Publié aussitôt : même si la suite échoue ou si le lanceur coupe le script,
                    # ce fichier ne sera jamais renvoyé (pas de doublon sur Qonto).
                    print(ATTACHED_FILE_PREFIX + json.dumps({"transaction": transactionId, "path": filePath},
                                                            ensure_ascii=False), flush=True)
                else:
                    failed[transactionId] = error
            if transactionId not in failed:
                done.append(transactionId)
    finally:
        print("@@ATTACHED|" + json.dumps({"ok": done, "failed": failed}, ensure_ascii=False), flush=True)
    return 0 if not failed else 1


# La lecture se fait par date d'émission, le mois par date de valeur : une carte autorisée longtemps avant son
# règlement (hôtel, location, capture différée) doit encore être lue. 60 jours couvrent ces délais, et le solde
# d'ouverture se lit sur l'opération précédente.
WINDOW_BEFORE_DAYS = 60


def qontoMonthWindow(month, now=None):
    """Fenêtre (since, until) du mois : 60 jours de marge avant, une semaine après. La fin est bornée à
    l'instant présent : Qonto refuse (400) un `emitted_at_to` dans le futur, ce qui arrive quand on
    génère le mois entre le 1er et le 7 du mois suivant."""
    first = month.replace(day=1)
    since = (first - timedelta(days=WINDOW_BEFORE_DAYS)).strftime("%Y-%m-%dT00:00:00.000Z")
    end = datetime(first.year, first.month, first.day, tzinfo=timezone.utc) + relativedelta(months=1) + timedelta(days=7)
    now = now or datetime.now(timezone.utc)
    until = min(end, now).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return since, until


def qontoMonthTransactions(qontoClient, month, society):
    """Transactions Qonto du compte de la société (IBAN configuré, celui du relevé et de GuestFlow) autour du
    mois : une semaine de marge de chaque côté, le tri par mois se fait ensuite en heure de Paris."""
    since, until = qontoMonthWindow(month)
    return sources.fetch_transactions(qontoClient.baseUrl, qontoClient.genericHeaders, since,
                                      until=until, iban=extInfoAccess.getIban(society) or None)


def prepareFec(society, lastMonth, qontoClient, report, monthTransactions, guestflowDetails):
    """Spec 011, F2 : prépare l'imputation d'après les FEC du cabinet (`fec/<société>/`). Renvoie un `fec.Planner`, ou
    None quand F2 ne s'applique pas (avant décembre 2026, mois déjà exporté, aucun FEC, SIREN absent) : le relevé garde
    alors son compte du plan comptable et aucun FEC n'est produit. Ne lève jamais."""
    year, month = lastMonth.year, lastMonth.month
    if not fec.active(year, month):
        return None
    title = "FEC non produit"
    blocked = ""
    try:
        fec.check_not_exported(society, year, month)
    except fec.FecError as e:
        # Le relevé garde son imputation de style ACD, seul le zip FEC est refusé (un second import dédoublerait).
        blocked = str(e)
        report.error(title + " : mois déjà exporté", blocked)
    try:
        ledger = fec.load_dir(os.path.join(fec.FEC_DIR, society.value))
    except Exception as e:
        report.error(title, f"FEC du cabinet illisible ({type(e).__name__}: {e})")
        return None
    if ledger.empty:
        report.warning("Aucun FEC dans fec/" + society.value,
                       "pas d'export pour ACD ce mois-ci ; le relevé garde le compte du plan comptable")
        return None
    siren = extInfoAccess.getSiren(society)
    if len(siren) != 9:
        report.warning(title, "SIREN absent de confidential.json (qonto." + society.value + ".siren, 9 chiffres)")
        return None
    span = ledger.bank_dates()
    if span is None:
        report.error(title, "FEC du cabinet sans journal de banque (aucune écriture BQ) : rien à rapprocher de Qonto")
        return None
    try:
        since = (datetime.combine(span[0], datetime.min.time()) - timedelta(days=fec.MATCH_DAYS)).strftime("%Y-%m-%dT00:00:00.000Z")
        until = min(datetime.combine(span[1], datetime.min.time()) + timedelta(days=fec.MATCH_DAYS + 1),
                    datetime.now()).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        history = sources.fetch_transactions(qontoClient.baseUrl, qontoClient.genericHeaders, since, until=until,
                                             iban=extInfoAccess.getIban(society) or None)
    except Exception as e:
        report.error(title, f"historique Qonto illisible pour apprendre des FEC ({type(e).__name__}: {e})")
        return None
    sales, invoices, neighbor_payouts = [], [], []
    if society == Society.SOLIO:
        config = guestflow.load_config(society)
        try:
            if not config or guestflow.insecure_url(config["url"]):
                raise guestflow.GuestFlowError("Ventes GuestFlow non lues", "entrée guestflow absente ou adresse non sécurisée")
            fetched = guestflow.fetch_sales(config, year, month)
            sales = fetched["sales"]
            neighbor_payouts = guestflow.fetch_neighbor_payouts(config, year, month)
            for warning in fetched.get("warnings") or []:
                report.warning("Vente GuestFlow ignorée", warning)
        except guestflow.GuestFlowError as e:
            report.warning(e.title, f"{e.detail} ; journal des ventes SOLIO absent du FEC, le CSV des ventes reste à importer à part")
        except Exception as e:
            report.warning("Ventes GuestFlow non lues", f"{type(e).__name__} ; journal des ventes SOLIO absent du FEC")
    elif society == Society.ADN_DEV:
        try:
            invoices = fec.fetch_client_invoices(qontoClient.baseUrl, qontoClient.genericHeaders)
        except Exception as e:
            report.warning("Factures émises Qonto non lues",
                           f"{type(e).__name__}: {str(e)[:120]} ; journal des ventes ADN-Dev absent du FEC")
    others = [other for other in Society if other != society]
    try:
        planner = fec.Planner(
            society, year, month, fec.learn(ledger, history),
            gf_credits=guestflowDetails.get("credits") if society == Society.SOLIO else None,
            invoices=invoices, sales=sales, neighbor_payouts=neighbor_payouts,
            reimbursement=extInfoAccess.getReimbursementNames(),
            other_ibans=[extInfoAccess.getIban(other) or "" for other in others],
            other_names=releve.society_name_patterns(society))
    except Exception as e:
        report.error(title, f"apprentissage des FEC impossible ({type(e).__name__}: {e})")
        return None
    planner.siren = siren
    planner.blocked = blocked
    return planner


def writeFec(society, planner, dirName, report):
    """Écrit `<SIREN>FEC<AAAAMMJJ>.zip` dans le dossier du mois et publie « Imputation : N sûres · M à vérifier »."""
    if planner.blocked or planner.failure:
        return None
    try:
        path = planner.write(dirName, planner.siren)
    except Exception as e:
        report.error("FEC non produit", f"{type(e).__name__}: {e}")
        return None
    for problem in planner.problems:
        report.warning("FEC", problem)
    counts = planner.counts()
    decision.summary(society, f"Imputation : {counts['sure']} sûres · {counts['verif']} à vérifier", source="Imputation",
                     extra={"sure": counts["sure"], "toCheck": counts["verif"], "newAccounts": counts["new"]})
    return path


def produceReleve(society, lastMonth, dirName, qontoClient, report, monthTransactions, guestflowDetails, planner=None):
    """Spec 011, F1 : écrit `Releve_<SOCIETE>_AAAA-MM.html` dans le dossier du mois, après avoir vérifié que chaque
    justificatif téléchargé y figure. Renvoie False (avec une erreur précise dans le rapport) si le relevé ne peut pas
    être produit : l'appelant ne produit alors pas le zip."""
    title = "Relevé HTML non produit, zip non généré"
    try:
        transactions = monthTransactions()
    except Exception as e:
        report.error(title, f"lecture des transactions Qonto impossible ({type(e).__name__}: {e})")
        return False
    others = [other for other in Society if other != society]
    try:
        releve.produce(
            society, lastMonth.year, lastMonth.month, dirName, transactions, qontoClient.attachments,
            left_ids=qontoClient.leftIds,
            gf_credits=guestflowDetails.get("credits") if society == Society.SOLIO else None,
            iban=extInfoAccess.getIban(society) or "",
            other_ibans=[extInfoAccess.getIban(other) or "" for other in others],
            other_names=releve.society_name_patterns(society), planner=planner)
    except releve.ReleveError as e:
        report.error(title, str(e))
        return False
    except Exception as e:   # filet : aucune exception ne doit laisser partir un zip sans justificatifs
        report.error(title, f"{type(e).__name__}: {e}")
        return False
    if planner is not None and planner.failure:
        report.error("FEC non produit", f"imputation impossible, relevé produit sans imputation ({planner.failure})")
    return True


def processSociety(society, lastMonth, interactive):
    """Traite une société et renvoie son rapport d'anomalies."""
    report = status.Report(society)
    status.running(society)

    dirName = lastMonth.strftime("%Y_%m_") + society
    workDir = releve.work_dir(dirName)       # justificatifs, hors du dossier zippé (spec 011)
    qontoClient = buildQonto(dirName, lastMonth, society)

    # Spec 007 : relevés Bourse Direct en premier (connexion demandée tout de suite),
    # aucun repli sur le dossier de téléchargement.
    if society == Society.ADN_GROUP:
        boursedirect.download_statements(dirName, lastMonth, report)

    # Le relevé est récupéré uniquement via l'API Qonto : aucun repli sur le
    # dossier de téléchargement, un échec ici est une erreur franche.
    statementFiles, statementError = qontoClient.downloadStatement(dirName)
    if statementFiles:
        for name in statementFiles:
            print(f"Statement downloaded from Qonto API: {name}")
    else:
        report.error("Relevé Qonto non récupéré", statementError)

    try:
        report.absorb(qontoClient.run())
    except sources.StopRequested as stop:
        # « Arrêter ici » (spec 003) : pas de zip pour cette société.
        report.absorb(qontoClient.report)
        shutil.rmtree(dirName, ignore_errors=True)
        shutil.rmtree(workDir, ignore_errors=True)
        detail = "il manque : " + ", ".join(stop.missing) if stop.missing else ""
        if stop.files_joined:
            detail += f"{' ' if detail else ''}({stop.files_joined} fichier(s) joint(s) sur Qonto avant l'arrêt)"
        report.error("Arrêté à ta demande", detail)
        stop.report = report
        raise

    if interactive:
        user_input = input("Do you want to Print all invoice ? (y/N): ").strip().lower()
        if user_input == 'y':
            print("Printing...")
            print(f"dirName = {dirName}")
            for folder in (dirName, workDir):      # relevés puis justificatifs, comme avant la spec 011
                if os.path.isdir(folder):
                    printElement.process(folder)

    if not os.path.isdir(dirName) and not os.path.isdir(workDir):
        report.error(
            "Aucun fichier à archiver",
            f"le répertoire {dirName} n'a pas été créé, le zip ne peut pas être généré",
        )
        return report
    os.makedirs(dirName, exist_ok=True)

    # Les transactions du mois sont lues une seule fois : GuestFlow (contrôle croisé) et le relevé HTML les partagent.
    cache = {}

    def monthTransactions():
        if "transactions" not in cache:
            cache["transactions"] = qontoMonthTransactions(qontoClient, lastMonth, society)
        return cache["transactions"]

    # Spec 010 : relevé des encaissements tiré de GuestFlow, dans le dossier du mois avant le zip.
    # Sans entrée `guestflow` pour la société : aucun appel. Tout échec est un avertissement, le zip sort quand même.
    guestflowDetails = {}
    guestflow.produce(society, lastMonth.year, lastMonth.month, dirName, report, monthTransactions,
                      details=guestflowDetails)

    # Spec 011 : relevé HTML, justificatifs intégrés. Sans lui, pas de zip (jamais de repli sans justificatifs).
    planner = prepareFec(society, lastMonth, qontoClient, report, monthTransactions, guestflowDetails)
    if not produceReleve(society, lastMonth, dirName, qontoClient, report, monthTransactions, guestflowDetails, planner):
        shutil.rmtree(dirName, ignore_errors=True)
        shutil.rmtree(workDir, ignore_errors=True)
        return report
    fecWritten = bool(planner) and bool(writeFec(society, planner, dirName, report))

    # Copy zip file localy
    cpPath = extInfoAccess.getZipFileDestination(society)
    destinationZip = os.path.join(cpPath, os.path.basename(dirName) + '.zip')
    doCopy = True
    print("path zip: ", destinationZip)
    if os.path.exists(destinationZip):
        if interactive:
            user_input = input(f"The file {os.path.basename(dirName)}.zip already exists. Do you want to override it ? (y/N): ").strip().lower()
            doCopy = (user_input == 'y')
        else:
            doCopy = False
        if not doCopy:
            print("File not copied. User choose to don't override.")
            report.warning(
                "Zip non copié : un fichier du même nom existe déjà",
                destinationZip,
            )

    zipfile(dirName)

    if doCopy:
        try:
            shutil.copy(dirName + '.zip', cpPath)
            print("Zip file is saved: ", str(cpPath))
        except Exception as e:
            report.error(
                "Copie du zip vers le dossier de destination impossible",
                f"{cpPath} ({type(e).__name__}: {e})",
            )
        else:
            if fecWritten:                       # spec 011, F2 (arbitrage 10) : ce mois ne sera plus refait en FEC
                fec.mark_exported(society, lastMonth.year, lastMonth.month)
            openFileExplorer(cpPath)

    # Remove tmp files
    shutil.rmtree(workDir, ignore_errors=True)
    try:
        shutil.rmtree(dirName)
    except FileNotFoundError:
        print(f"Directory {dirName} does not exist, skipping removal.")
    except Exception as e:
        print(f"An error occurred while removing directory {dirName}: {e}")

    return report


def printSummary(reports):
    """Récapitulatif final lisible dans les logs."""
    print('============ RÉCAPITULATIF ============')
    for report in reports:
        if report.level == status.Level.OK:
            print(f"  ✓ {report.society} : OK")
        else:
            marker = "✗" if report.level == status.Level.ERROR else "!"
            print(f"  {marker} {report.society} : {len(report.errors)} erreur(s), {len(report.warnings)} avertissement(s)")
            for message in report.messages:
                print(f"      - {message}")


def main(argv):

    interactive = not ("--noGui" in argv)
    attachmentsOnly = "--attachments-only" in argv

    if "--attach" in argv:
        return attachAfter(argv)

    if "update" in argv:
        print('============ LAUNCH only UPDATE ==============')
        date = getLastMonthDate(getUserMonth())
        dirName = date.strftime("%Y_%m")
        buildQonto(dirName, date, Society.ADN_DEV).addMissingAttachment()
    else:
        print('============ LAUNCH only the ATTACHMENTS ==============' if attachmentsOnly
              else '============ LAUNCH the COMPLET generation ==============')
        societies, societiesError = parseSocietiesArg(argv)
        if societiesError:
            print(f"ERROR {societiesError}")
            status.emit(status.GLOBAL, status.Level.ERROR, [societiesError])
            return 1
        for society in Society:
            status.emit(society, status.Level.PENDING if society in societies else status.Level.SKIPPED)

        requestedMonth, monthError = parseMonthArg(argv, allowCurrent=attachmentsOnly)
        if monthError:
            print(f"ERROR {monthError}")
            status.emit(status.GLOBAL, status.Level.ERROR, [monthError])
            return 1
        lastMonth = requestedMonth or getLastMonthDate()
        strLastMonth = lastMonth.strftime("%Y_%m")
        user_input = "y" if requestedMonth else input(f"Will run on date {strLastMonth} ? (Y/n): ").strip().lower()
        if user_input == 'n':
            user_input = input(f"Enter a date on format YYYY_MM: ").strip().lower()
            lastMonth = convert_str_to_datetime(user_input)
            if not lastMonth:
                status.emit(status.GLOBAL, status.Level.ERROR,
                            ["Date invalide, format attendu AAAA_MM"])
                return 1
            print(lastMonth)

        if interactive:
            print(">>>>> Will get all transactions attachments for ", lastMonth.strftime("%Y_%m"))

        # Handle all society
        reports = []
        stoppedOn = None
        for society in societies:
            if stoppedOn:
                # « Arrêter ici » : les sociétés suivantes ne sont pas traitées.
                report = status.Report(society)
                report.error(f"Non traitée : arrêt demandé sur {SOCIETY_NAMES[stoppedOn]}")
                report.emit()
                reports.append(report)
                continue
            print(f'>>>>>>>>>>>> START PROCESS for {society} <<<<<<<<<<<<')
            try:
                report = (processSocietyAttachments(society, lastMonth) if attachmentsOnly
                          else processSociety(society, lastMonth, interactive))
            except sources.StopRequested as stop:
                stoppedOn = society
                report = stop.report or status.Report(society)
                if not stop.report:
                    report.error(stop.message())
            except Exception as e:
                report = status.Report(society)
                report.error(
                    "Erreur inattendue pendant le traitement",
                    f"{type(e).__name__}: {e}",
                )
                traceback.print_exc()
            report.emit()
            reports.append(report)
            print(f'======= PROCESS ended for {society} =======')

        amazon.close_browser()
        telecom.close_browsers()
        printSummary(reports)

        # TODO send zip file by mail to ANC2
        # TODO Filter on qonto transaction to get only current month
        # TODO Oauth sur compte Qonto => Impossible because needs to register the application to Qonto
        # TODO recherche des transactions qonto avec un filtre sur les dates


    print('============ DONE ============')

    # print(json.dumps(response, indent=2))

def _stop_on_sigterm(_signum, _frame):
    """« Arrêter » du lanceur envoie SIGTERM : on lève une exception pour que les `finally`
    s'exécutent, notamment la ligne @@LEFT des transactions laissées (spec 009, F4)."""
    raise SystemExit(143)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop_on_sigterm)
    code = main(sys.argv[1:])
    if "--attach" in sys.argv:
        sys.exit(code or 0)
