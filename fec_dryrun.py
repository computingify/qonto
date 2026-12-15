"""
Essai à blanc du FEC d'un mois passé (spec 011, F2, « Fiabilité de l'import dans ACD »).

    python -m fec_dryrun <société> <AAAA-MM> [--out DOSSIER] [--attachments]

Construit le FEC d'un mois déjà saisi par le cabinet, en n'apprenant que des écritures antérieures à ce mois, SANS l'inscrire au
registre des mois exportés. Le FEC est écrit dans le dossier choisi, passé au contrôle de conformité, puis les imputations de la
banque sont comparées à ce que le cabinet a réellement saisi ce mois-là (par opération : identique, différente, sans écriture).

Refuse d'écrire dans le dossier des FEC (`fec/`, où vit le registre `exports.json`) : un essai ne doit jamais ressembler à un
export réel. Les fonctions sont pures (les données arrivent en paramètres) ; seul `main` parle à Qonto.
"""

import argparse
import datetime
import os
import re
import sys

import fec
import releve


class DryRunRefused(fec.FecError):
    """L'essai à blanc refuse de s'exécuter (dossier de sortie dans le registre, mois invalide)."""


def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def check_output_dir(out_dir, register_dir=None):
    """Refuse un dossier de sortie qui est (ou est dans) le dossier des FEC, ou qui contient un registre."""
    register_dir = register_dir or fec.FEC_DIR
    if _inside(out_dir, register_dir):
        raise DryRunRefused(f"un essai à blanc n'écrit jamais dans {register_dir} (registre des mois exportés et FEC du cabinet) : "
                            "choisis un autre dossier")
    for name in (fec.EXPORTS_FILE, "imports.json"):
        if os.path.exists(os.path.join(out_dir, name)):
            raise DryRunRefused(f"{out_dir} contient {name} : un essai à blanc n'écrit pas dans un dossier de registre")


def ledger_before(ledger, first_day):
    """Copie du Ledger sans les écritures du mois testé ni des suivants : ce que l'outil aurait su à cette date."""
    out = fec.Ledger()
    out.dialect = ledger.dialect
    for f in ledger.files:
        entries = [e for e in f["entries"] if e["date"] < first_day]
        if not entries:
            continue
        out.files.append({"name": f["name"], "entries": entries})
        for entry in entries:
            for line in entry["lines"]:
                if line["aux"]:
                    out.aux[line["aux"]] = line["auxlib"] or out.aux.get(line["aux"], "")
                    if entry["journal"] == "VT" and line["compte"].startswith("411") and entry["piece"]:
                        out.invoice_aux[entry["piece"]] = line["aux"]
    return out


def _norm_account(account):
    return account.rstrip("0") or account


def _key(lines):
    return {(_norm_account(l["compte"]), l.get("aux") or "") for l in lines}


def compare(planner, ordered, ledger, year, month):
    """Compare les imputations de la banque aux écritures BQ réelles du cabinet pour ce mois.
    Renvoie {rows, matches, differences, missing, extra, sure_wrong}."""
    actual = [e for f in ledger.files for e in f["entries"]
              if e["journal"] == "BQ" and (e["date"].year, e["date"].month) == (year, month)]
    used, rows = set(), []
    for transaction, op in zip(ordered, planner.ops):
        cents = releve.signed_cents(transaction)
        when = fec._value_date(transaction)
        best = None
        for i, entry in enumerate(actual):
            net = sum(l["net"] for l in entry["lines"] if fec._is_bank(l))
            if i in used or net != cents or when is None:
                continue
            gap = abs((entry["date"] - when).days)
            if gap <= fec.MATCH_DAYS and (best is None or gap < best[0]):
                best = (gap, i, entry)
        ours = [{"compte": l["compte"], "aux": l["aux"]} for l in op["lines"]]
        row = {"id": transaction.get("id"), "date": when.isoformat() if when else "", "third": fec.third_name(transaction),
               "cents": cents, "state": op["state"], "ours": _show(ours)}
        if best is None:
            row.update(status="missing", theirs="")
        else:
            used.add(best[1])
            theirs = [l for l in best[2]["lines"] if not fec._is_bank(l)]
            row["theirs"] = _show(theirs)
            row["status"] = "match" if _key(ours) == _key(theirs) else "diff"
        rows.append(row)
    extra = [{"date": e["date"].isoformat(), "theirs": _show([l for l in e["lines"] if not fec._is_bank(l)]),
              "cents": sum(l["net"] for l in e["lines"] if fec._is_bank(l))}
             for i, e in enumerate(actual) if i not in used]
    count = lambda s: sum(1 for r in rows if r["status"] == s)
    return {"rows": rows, "extra": extra, "matches": count("match"), "differences": count("diff"), "missing": count("missing"),
            "sure_wrong": sum(1 for r in rows if r["status"] == "diff" and r["state"] == "sure"),
            "sure": sum(1 for r in rows if r["state"] == "sure")}


def _show(lines):
    return " + ".join(f"{l['compte']} {l['aux']}".strip() for l in lines) or "-"


def run(society, year, month, out_dir, *, ledger, transactions, history=None, attachments=None, siren="", gf_credits=None,
        sales=None, invoices=None, reimbursement=(), other_ibans=(), other_names=(), read=None, register_dir=None):
    """Essai à blanc. `ledger` : les FEC du cabinet, y compris le mois testé (il sert à la comparaison seulement) ;
    `transactions` : celles de Qonto autour du mois ; `history` : celles qui servent à apprendre (par défaut les mêmes).
    Ne touche jamais au registre des mois exportés. Renvoie {path, anomalies, comparison, planner}."""
    society = getattr(society, "value", society)
    if not (1 <= month <= 12):
        raise DryRunRefused("mois invalide")
    check_output_dir(out_dir, register_dir)
    first = datetime.date(year, month, 1)
    knowledge = fec.learn(ledger_before(ledger, first), history if history is not None else transactions)
    planner = fec.Planner(society, year, month, knowledge, gf_credits=gf_credits, invoices=invoices, sales=sales,
                          reimbursement=reimbursement, other_ibans=other_ibans, other_names=other_names, read=read)
    unique = releve.unique_transactions(transactions)
    month_ops = [t for t in unique if releve.month_of(t) == (year, month)]
    earlier = [t for t in unique if (releve.month_of(t) or (9999, 0)) < (year, month) and releve._balance(t) is not None]
    ordered = releve.order_ties(month_ops, releve.closing_balance(earlier))
    code = f"{year % 100:02d}{month:02d}"
    planner.plan(ordered, planner.bank_pieces(len(ordered), code), attachments or {})
    anomalies = fec.validate_fec(planner.fec_bytes(), planner.dialect, year, month, ledger.aux)
    path = ""
    if not anomalies:
        path = planner.write(out_dir, siren)
    return {"path": path, "anomalies": anomalies, "comparison": compare(planner, ordered, ledger, year, month),
            "planner": planner, "problems": list(planner.problems)}


def report(result, society, year, month):
    """Texte de l'essai : conformité, puis comparaison par opération."""
    comparison = result["comparison"]
    out = [f"Essai à blanc du FEC {society} {year:04d}-{month:02d} (non inscrit au registre des mois exportés)"]
    if result["anomalies"]:
        out.append(f"CONFORMITE : {len(result['anomalies'])} anomalie(s), aucun zip écrit")
        out += [f"  ligne {n} : {m}" if n else f"  {m}" for n, m in result["anomalies"][:20]]
    else:
        out.append(f"Conformité : FEC conforme, écrit dans {result['path']}")
    out += [f"Avertissement : {p}" for p in result["problems"]]
    total = len(comparison["rows"])
    out.append(f"Banque : {total} opération(s), {comparison['matches']} identiques à la saisie du cabinet, "
               f"{comparison['differences']} différentes, {comparison['missing']} sans écriture du cabinet"
               f"{', ' + str(len(comparison['extra'])) + ' écriture(s) du cabinet sans opération Qonto' if comparison['extra'] else ''}")
    out.append(f"Lignes « sûres » : {comparison['sure']}, dont {comparison['sure_wrong']} fausse(s)")
    for r in comparison["rows"]:
        if r["status"] == "match":
            continue
        label = {"diff": "ECART", "missing": "SANS ECRITURE"}[r["status"]]
        out.append(f"  {label:13} {r['date']} {r['cents'] / 100:>10.2f}  {r['third'][:28]:28}  "
                   f"outil ({r['state']}) : {r['ours']}" + (f"  |  cabinet : {r['theirs']}" if r["theirs"] else ""))
    for e in comparison["extra"]:
        out.append(f"  {'SANS OPERATION':13} {e['date']} {e['cents'] / 100:>10.2f}  cabinet : {e['theirs']}")
    return "\n".join(out)


# --- Données réelles (Qonto, GuestFlow) : uniquement depuis la ligne de commande ------------------------------------------

def _live_inputs(society, year, month, with_attachments):
    import shutil
    import tempfile
    import extInfoAccess
    import getTransactionAttachments as gta
    import guestflow
    import sources
    from datetime import timedelta

    soc = gta.Society(society)
    ledger = fec.load_dir(os.path.join(fec.FEC_DIR, society))
    if ledger.empty:
        raise DryRunRefused(f"aucun FEC dans fec/{society} : dépose-les d'abord dans l'onglet « FEC du cabinet »")
    month_date = datetime.datetime(year, month, 1)
    work = tempfile.mkdtemp(prefix="fec-dryrun-")
    client = gta.buildQonto(os.path.join(work, "month"), month_date, soc)
    transactions = gta.qontoMonthTransactions(client, month_date, soc)
    span = ledger.bank_dates()
    since = (datetime.datetime.combine(span[0], datetime.time()) - timedelta(days=fec.MATCH_DAYS)).strftime("%Y-%m-%dT00:00:00.000Z")
    until = (datetime.datetime(year, month, 1) - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    history = sources.fetch_transactions(client.baseUrl, client.genericHeaders, since, until=until,
                                         iban=extInfoAccess.getIban(soc) or None) + transactions
    extra = {"gf_credits": None, "sales": [], "invoices": []}
    if society == "solio":
        import status
        config = guestflow.load_config(soc)
        if config and not guestflow.insecure_url(config["url"]):
            details = {}
            guestflow.produce(soc, year, month, os.path.join(work, "gf"), status.Report(soc), lambda: transactions, details=details)
            extra["gf_credits"] = details.get("credits")
            try:
                extra["sales"] = guestflow.fetch_sales(config, year, month)["sales"]
                extra["neighbor_payouts"] = guestflow.fetch_neighbor_payouts(config, year, month)
            except guestflow.GuestFlowError as e:
                print(f"{e.title} ({e.detail}) : journaux des ventes SOLIO absents de l'essai")
            except Exception as e:
                print(f"Ventes GuestFlow non lues ({type(e).__name__}) : journaux des ventes SOLIO absents de l'essai")
    elif society == "adn-dev":
        try:
            extra["invoices"] = fec.fetch_client_invoices(client.baseUrl, client.genericHeaders)
        except Exception as e:
            print(f"Factures Qonto non lues ({type(e).__name__}) : journal VT absent de l'essai")
    attachments = {}
    if with_attachments:
        client.receiveTransactionAttachment()
        attachments = client.attachments
    others = [o for o in gta.Society if o != soc]
    return dict(ledger=ledger, transactions=transactions, history=history, attachments=attachments,
                siren=extInfoAccess.getSiren(society), reimbursement=extInfoAccess.getReimbursementNames(),
                other_ibans=[extInfoAccess.getIban(o) or "" for o in others], other_names=releve.society_name_patterns(soc),
                **extra), (lambda: shutil.rmtree(work, ignore_errors=True), releve.work_dir(os.path.join(work, "month")))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m fec_dryrun", description=__doc__.split("\n\n")[0])
    parser.add_argument("society", choices=["adn-dev", "adn-group", "solio"])
    parser.add_argument("month", help="mois passé à rejouer, AAAA-MM")
    parser.add_argument("--out", default=os.path.join(os.path.expanduser("~"), "Desktop", "essai-fec"),
                        help="dossier où écrire le zip de l'essai (jamais fec/)")
    parser.add_argument("--attachments", action="store_true", help="télécharger aussi les justificatifs (PDF du zip)")
    args = parser.parse_args(argv)
    match = re.fullmatch(r"(\d{4})-(\d{2})", args.month)
    if not match or not 1 <= int(match.group(2)) <= 12:
        parser.error("le mois s'écrit AAAA-MM")
    year, month = int(match.group(1)), int(match.group(2))
    try:
        check_output_dir(args.out)
        inputs, cleanup = _live_inputs(args.society, year, month, args.attachments)
    except fec.FecError as e:
        print(f"Essai refusé : {e}")
        return 2
    try:
        result = run(args.society, year, month, args.out, **inputs)
    except fec.FecError as e:
        print(f"Essai refusé : {e}")
        return 2
    finally:
        cleanup[0]()
        import shutil
        shutil.rmtree(cleanup[1], ignore_errors=True)
    print(report(result, args.society, year, month))
    return 1 if result["anomalies"] else 0


if __name__ == "__main__":
    sys.exit(main())
