"""Comuni ad alta tensione abitativa (ATA): i comuni dove i contratti di locazione a canone
concordato (legge 431/1998, art. 2 comma 3) danno diritto alla cedolare secca ridotta al 10%
e alle altre agevolazioni fiscali per proprietari e inquilini.

Fonte: delibera CIPE 13 novembre 2003 n. 87 (Gazzetta Ufficiale n. 40 del 18 febbraio 2004),
allegato A, ultimo aggiornamento dell'elenco nazionale; testo pubblicato dal Ministero delle
infrastrutture e dei trasporti. Se il sito del Ministero non risponde si usa la trascrizione
pubblicata dalla Regione Lazio.

I nomi del 2003 si collegano ai comuni attuali (codici Istat): i comuni poi fusi, rinominati o
passati ad altra provincia sono indicati nella colonna `nota`.

Uscita:
  dati/locazioni/comuni_alta_tensione_abitativa.csv
  dati/locazioni/stato.json
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

import requests

H = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
MIT_PAGINA = "https://www.mit.gov.it/node/2255"
LAZIO_PDF = "https://regione.lazio.it/sites/default/files/documentazione/CAS_DGR_87_13_11_2003_CIPE.pdf"
COMUNI = "https://raw.githubusercontent.com/freidrichs-web/istat-portale/main/dati/comuni/comuni_italiani.csv"
OUT = Path("dati") / "locazioni"

# intestazioni dell'allegato A -> regione Istat
REGIONI = {
    "PIEMONTE": "Piemonte", "VALLE D'AOSTA": "Valle d'Aosta/Vallée d'Aoste", "LOMBARDIA": "Lombardia",
    "PROV. AUT. TRENTO": "Trentino-Alto Adige/Südtirol", "PROV. AUT. BOLZANO": "Trentino-Alto Adige/Südtirol",
    "VENETO": "Veneto", "FRIULI VENEZIA GIULIA": "Friuli-Venezia Giulia", "LIGURIA": "Liguria",
    "EMILIA ROMAGNA": "Emilia-Romagna", "TOSCANA": "Toscana", "UMBRIA": "Umbria", "MARCHE": "Marche",
    "LAZIO": "Lazio", "ABRUZZO": "Abruzzo", "MOLISE": "Molise", "CAMPANIA": "Campania", "PUGLIA": "Puglia",
    "BASILICATA": "Basilicata", "CALABRIA": "Calabria", "SICILIA": "Sicilia", "SARDEGNA": "Sardegna",
}

# comuni del 2003 che oggi non esistono più con quel nome: nome nell'elenco -> (comune attuale, nota)
SUCCESSORI: dict[str, tuple[str, str]] = {
    "Virgilio": ("Borgo Virgilio", "fuso con Borgoforte in Borgo Virgilio (2014)"),
    "Ortonovo": ("Luni", "rinominato Luni (2017)"),
    "Colbordolo": ("Vallefoglia", "Colbordolo e Sant'Angelo in Lizzola fusi in Vallefoglia (2014)"),
    "Sant'Angelo in Lizzola": ("Vallefoglia", "Colbordolo e Sant'Angelo in Lizzola fusi in Vallefoglia (2014)"),
    "Capaccio": ("Capaccio Paestum", "rinominato Capaccio Paestum (2016)"),
    "Corigliano Calabro": ("Corigliano-Rossano", "Corigliano Calabro e Rossano fusi in Corigliano-Rossano (2018)"),
    "Rossano": ("Corigliano-Rossano", "Corigliano Calabro e Rossano fusi in Corigliano-Rossano (2018)"),
}
# nomi scritti in modo diverso nell'elenco (grafia dell'epoca o errori di trascrizione)
VARIANTI = {
    "Tone Boldone": "Torre Boldone", "Iesolo": "Jesolo", "Reggio Emilia": "Reggio nell'Emilia",
    "San Giorgio Jonico": "San Giorgio Ionico", "Tequile": "Lequile", "Cassano allo Jonio": "Cassano all'Ionio",
    "Reggio Calabria": "Reggio di Calabria",
}


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower().replace("’", "'")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t)


def testo_mit() -> str | None:
    r = requests.get(MIT_PAGINA, headers=H, timeout=120)
    if r.status_code != 200:
        print(f"MIT: HTTP {r.status_code}")
        return None
    link = re.findall(r'href="([^"]+all_1\.doc[x]?)"', r.text)
    if not link:
        print("MIT: allegato non trovato nella pagina")
        return None
    url = link[0] if link[0].startswith("http") else "https://www.mit.gov.it" + link[0]
    d = requests.get(url, headers=H, timeout=120)
    if d.status_code != 200 or len(d.content) < 5000:
        print(f"MIT: allegato HTTP {d.status_code}")
        return None
    with tempfile.NamedTemporaryFile(suffix=".doc") as f:
        f.write(d.content)
        f.flush()
        t = subprocess.run(["catdoc", "-w", "-d", "utf-8", f.name], capture_output=True, text=True).stdout
    print(f"MIT: {url} ({len(d.content)} byte)")
    return t if "LOMBARDIA" in t.upper() else None


def testo_lazio() -> str:
    d = requests.get(LAZIO_PDF, headers=H, timeout=120)
    d.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(d.content)
        f.flush()
        t = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout
    print(f"Regione Lazio: {LAZIO_PDF}")
    i = t.find("ELENCO COMUNI AD ALTA TENSIONE ABITATIVA")
    j = t.find("Allegato B")
    return t[i:j] if i >= 0 else t


def elenco(testo: str) -> list[tuple[str, str]]:
    """(intestazione regione, nome comune) in ordine."""
    out, regione = [], None
    for riga in testo.splitlines():
        s = re.sub(r"\s+", " ", riga).strip()
        if not s or re.fullmatch(r"\d+/\d+", s) or s.upper().startswith(("ELENCO COMUNI", "ALLEGATO")):
            continue
        su = s.upper()
        if su in REGIONI:
            regione = su
            continue
        if regione is None:
            continue
        s = re.sub(r"\s+\d+/\d+$", "", s)  # numero di pagina sulla stessa riga
        if re.search(r"[a-z]", s) and len(s) < 60:
            out.append((regione, s))
    return out


def ricomponi(voci: list[tuple[str, str]], per_regione: dict) -> list[tuple[str, str]]:
    """Nel documento del Ministero l'elenco è una tabella: a volte due comuni finiscono sulla
    stessa riga ("Palestrina Palombara Sabina") o un nome va a capo ("Villafranca" / "Tirrena")."""
    def noto(reg: str, n: str) -> bool:
        return norm(n) in per_regione.get(REGIONI[reg], {}) or n in SUCCESSORI or n in VARIANTI
    out, i = [], 0
    while i < len(voci):
        reg, n = voci[i]
        if not noto(reg, n):
            if i + 1 < len(voci) and voci[i + 1][0] == reg and noto(reg, f"{n} {voci[i + 1][1]}"):
                out.append((reg, f"{n} {voci[i + 1][1]}"))
                i += 2
                continue
            parole = n.split()
            divisa = next(([" ".join(parole[:k]), " ".join(parole[k:])] for k in range(1, len(parole))
                           if noto(reg, " ".join(parole[:k])) and noto(reg, " ".join(parole[k:]))), None)
            if divisa:
                out += [(reg, d) for d in divisa]
                i += 1
                continue
        out.append((reg, n))
        i += 1
    return out


def main() -> int:
    t = None
    try:
        t = testo_mit()
    except Exception as e:  # sito del Ministero non raggiungibile
        print(f"MIT: {e}")
    fonte = "Ministero delle infrastrutture e dei trasporti, allegato A al decreto (" + MIT_PAGINA + ")"
    voci = elenco(t) if t else []
    if len(voci) < 500:
        print(f"MIT: {len(voci)} comuni letti, uso la trascrizione della Regione Lazio")
        voci = elenco(testo_lazio())
        fonte = "Regione Lazio (trascrizione della delibera CIPE 87/2003)"
    print(f"comuni nell'elenco: {len(voci)}")
    r = requests.get(COMUNI, headers=H, timeout=120)
    r.raise_for_status()
    comuni = list(csv.DictReader(io.StringIO(r.content.decode("utf-8"))))
    per_regione: dict[str, dict[str, dict]] = {}
    for c in comuni:
        for n in {c["comune"], c["comune_completo"], *c["comune_completo"].split("/")}:
            per_regione.setdefault(c["regione"], {})[norm(n)] = c
    voci = ricomponi(voci, per_regione)
    righe, non_trovati = [], []
    for reg_int, nome in voci:
        regione = REGIONI[reg_int]
        idx = per_regione.get(regione, {})
        nota = ""
        c = idx.get(norm(nome))
        if c is None and nome in SUCCESSORI:
            attuale, nota = SUCCESSORI[nome]
            c = idx.get(norm(attuale))
        if c is None and nome in VARIANTI:
            c = idx.get(norm(VARIANTI[nome]))
        if c is None:
            non_trovati.append(f"{reg_int}: {nome}")
            righe.append(["", "", "", regione, nome, "comune non trovato tra quelli attuali"])
            continue
        righe.append([c["codice_istat"], c["comune"], c["sigla_provincia"], regione, nome, nota])
    # due comuni dell'elenco poi fusi nello stesso comune attuale: una riga sola
    unite: dict[str, list] = {}
    for x in righe:
        if x[0] and x[0] in unite:
            u = unite[x[0]]
            u[4] = f"{u[4]} + {x[4]}"
            u[5] = "; ".join(dict.fromkeys(filter(None, [u[5], x[5]])))
        else:
            unite[x[0] or f"?{x[4]}"] = x
    righe = sorted(unite.values(), key=lambda x: (x[0] == "", x[0], x[4]))
    if non_trovati:
        print("non trovati:", non_trovati)
    impronta = hashlib.sha256(repr(righe).encode()).hexdigest()
    stato_p = OUT / "stato.json"
    stato = json.loads(stato_p.read_text(encoding="utf-8")) if stato_p.exists() else {}
    if stato.get("sha256") == impronta:
        print("elenco invariato")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "comuni_alta_tensione_abitativa.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["codice_istat", "comune", "sigla_provincia", "regione", "nome_nell_elenco", "nota"])
        w.writerows(righe)
    stato_p.write_text(json.dumps({"comuni": len(righe), "non_collegati": len(non_trovati), "fonte": fonte,
                                   "atto": "Delibera CIPE 13/11/2003 n. 87, G.U. n. 40 del 18/02/2004, allegato A",
                                   "sha256": impronta, "aggiornato": str(date.today())},
                                  indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"scritti {len(righe)} comuni, {len(non_trovati)} non collegati")
    return 0


if __name__ == "__main__":
    sys.exit(main())
