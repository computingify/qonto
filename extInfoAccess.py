import json
import os

# Le fichier de configuration vit à côté du script, pas dans le répertoire
# courant : sans cela, le moindre changement de dossier casse la lecture.
CONFIDENTIAL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "confidential.json")

def getOrganisation(society):
    if(checkIfExist(society)):
        return _get("qonto", society, "organization-slug")
    else:
        return ""

def getSecretKey(society):
    if(checkIfExist(society)):
        return _get("qonto", society, "secret-key")
    else:
        return ""

def getSlug(society):
    if(checkIfExist(society)):
        return _get("qonto", society, "slug")
    else:
        return ""

def getIban(society):
    if(checkIfExist(society)):
        return _get("qonto", society, "iban")
    else:
        return ""

def getSiren(society):
    """SIREN de la société (clé qonto.<société>.siren), « » si absent : nom du zip FEC de la spec 011, F2."""
    if(checkIfExist(society)):
        try:
            return "".join(ch for ch in str(_get("qonto", society, "siren") or "") if ch.isdigit())
        except Exception:
            return ""
    return ""

def getReimbursementNames():
    """
    Noms des tiers qui peuvent être des remboursements à l'exploitant (clé fec.reimbursement-names), liste vide si absente.
    Comparés mot par mot, ordre indifférent : « Prénom Nom » couvre tous ses comptes. Ce n'est un remboursement que si
    l'opération porte un justificatif et que sa référence ne contient pas « salaire » (voir fec.Planner._is_reimbursement).
    """
    try:
        with open(CONFIDENTIAL_FILE, 'r') as f:
            names = json.load(f)["fec"]["reimbursement-names"]
        return [str(n) for n in names]
    except Exception:
        return []

def getDownloadDir():
    return os.path.expanduser(os.path.join(_get("paths", "downloads")))

def getBourseDirectAccount():
    """Numéro du compte Bourse Direct (clé bourse-direct.account), « » si absent."""
    try:
        with open(CONFIDENTIAL_FILE, 'r') as f:
            return str(json.load(f)["bourse-direct"]["account"])
    except Exception:
        return ""

def getTmpDir():
    return _get("paths", "tmp")

def getZipFileDestination(society):
    if(checkIfExist(society)):
        zipPath = _get("paths", society, "zipSave")
        zipPath = os.path.join(zipPath)
        return os.path.expanduser(zipPath)
    else:
        return ""
    
def checkIfExist(society):
    if( society == "adn-dev" or society == "adn-group" or society == "solio"):
        return True
    else:
        return False

def _get(generalKey, society, key=""):
    f = open(CONFIDENTIAL_FILE, 'r')
    credential = json.load(f)
    try:
        if key == "":
            value = credential[generalKey][society]
        else:
            value = credential[generalKey][society][key]
    except:
        pass

    f.close()
    return value