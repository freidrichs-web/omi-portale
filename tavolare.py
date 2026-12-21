"""Compravendite residenziali dei comuni con il catasto tavolare (libro fondiario).

Nei comuni delle province di Trento e Bolzano e in 43 comuni del Friuli-Venezia Giulia (tutta la
provincia di Trieste, gran parte di quella di Gorizia, alcuni comuni di Udine) l'Agenzia delle
Entrate non ha le note di trascrizione, quindi la banca dati NTN (dati/ntn) non li comprende.
L'OMI pubblica questi dati una volta all'anno, solo per il residenziale, nelle Statistiche regionali:
  - Focus provinciale Trento e Focus provinciale Bolzano: N IMM (numero di unità immobiliari
    compravendute, abitazioni E relative pertinenze, non normalizzate) e quotazione media per
    macroarea provinciale;
  - Statistiche regionali Friuli-Venezia Giulia: NTN per provincia (tavolare compreso), NTN per
    classi di superficie, superficie media (STN) e quotazione media di capoluogo e resto provincia.

Legge la pagina delle Statistiche regionali e le pagine d'archivio per anno, scarica solo i PDF di
Trento, Bolzano e Friuli-Venezia Giulia e ne estrae le tabelle. Ogni PDF viene rielaborato solo se
cambia (dati/tavolare/stato.json).

Uscita (anno = anno a cui si riferiscono i dati, cioè l'anno della pubblicazione meno 1)
  dati/tavolare/trento_bolzano_macroaree.csv  anno, provincia, tipo (provincia/capoluogo/macroarea),
                                              macroarea, n_imm, var_n_imm, quotazione_media, var_quotazione
  dati/tavolare/fvg_province.csv              anno, provincia, ntn, var_ntn, stn_media, ntn_fino_50mq,
                                              ntn_50_85mq, ntn_85_115mq, ntn_115_145mq, ntn_oltre_145mq
Attenzione: N IMM di Trento e Bolzano conta anche le pertinenze (box, cantine) e non è normalizzato,
quindi non è confrontabile direttamente con l'NTN delle abitazioni (circa il doppio).
Le quotazioni per zona di queste province sono già nelle quotazioni OMI (dati/quotazioni).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

SITO = "https://www.agenziaentrate.gov.it"
PAGINA = SITO + "/portale/schede/fabbricatiterreni/omi/pubblicazioni/statistiche-regionali"
ARCHIVIO = PAGINA + "/archivio-statistiche-regionali"
OUT = Path("dati/tavolare")
H = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) dati-comuni/1.0"}
FVG_PROVINCE = ["GORIZIA", "PORDENONE", "TRIESTE", "UDINE"]


def get(url: str) -> requests.Response | None:
    for i in range(3):
        try:
            r = requests.get(url, headers=H, timeout=300)
            if r.status_code == 200:
                return r
            print(f"  HTTP {r.status_code} {url[:120]}")
        except requests.RequestException as e:
            print(f"  {e}")
        time.sleep(15 * (i + 1))
    return None


def assoluto(href: str) -> str:
    href = href.replace("&amp;", "&")
    return href if href.startswith("http") else SITO + href


def pagine_archivio() -> list[str]:
    pagine = [PAGINA, ARCHIVIO]
    r = get(ARCHIVIO)
    if r is not None:
        for href in re.findall(r'href="([^"]+)"', r.text):
            if re.search(r"statistiche-regionali.*(19|20)\d\d|(19|20)\d\d-statistiche-regionali", href, re.I):
                u = assoluto(href)
                if u not in pagine:
                    pagine.append(u)
    return pagine


def tipo_pdf(nome: str) -> str | None:
    n = nome.upper().replace("-", "_")
    if "BOLZANO" in n and "FP" in n:
        return "BOLZANO"
    if "TRENTO" in n and "FP" in n:
        return "TRENTO"
    if "FRIULI" in n or re.search(r"(^|_)FVG(_|\.|$)", n):
        return "FVG"
    return None


def pdf_da_scaricare() -> dict[tuple[int, str], str]:
    """{(anno pubblicazione, tipo): url}; con più versioni dello stesso PDF tiene l'ultima trovata
    sulla pagina principale (per esempio un file "_corretto")."""
    trovati: dict[tuple[int, str], str] = {}
    for p in pagine_archivio():
        r = get(p)
        if r is None:
            continue
        for href in re.findall(r'href="([^"]+\.pdf[^"]*)"', r.text, re.I):
            nome = href.split("?")[0].rstrip("/").split("/")[-2] if href.split("?")[0].count(".pdf/") else href.split("?")[0].split("/")[-1]
            m = re.search(r"SR[_-]?((?:19|20)\d\d)", nome, re.I)
            t = tipo_pdf(nome)
            if m and t:
                trovati.setdefault((int(m.group(1)), t), assoluto(href))
        time.sleep(1)
    return trovati


def numero(s: str) -> float | None:
    s = s.strip().replace("%", "").replace("€", "").strip()
    if not s or s in {"-", "n.d.", "nd"}:
        return None
    try:
        return float(s.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def testo_pdf(b: bytes) -> list[str]:
    import pdfplumber
    righe = []
    with pdfplumber.open(io.BytesIO(b)) as pdf:
        for pg in pdf.pages:
            righe.extend((pg.extract_text() or "").splitlines())
    return [re.sub(r"\s+", " ", x).strip() for x in righe]


def blocco(righe: list[str], inizio: str, fine: str = r"^(Tabella|Figura)\s+\d") -> list[str]:
    """Righe sotto tutte le intestazioni che corrispondono a `inizio` (escluso l'indice del PDF)."""
    out = []
    for i, x in enumerate(righe):
        if re.match(inizio, x, re.I) and not re.search(r"\.{5,}", x):
            for y in righe[i + 1:]:
                if re.match(fine, y, re.I):
                    break
                out.append(y)
    return out


def tipo_riga(nome: str) -> str:
    n = nome.upper()
    if "PROVINCIA" in n:
        return "provincia"
    if "CAPOLUOGO" in n or "COMUNE" in n:
        return "capoluogo"
    return "macroarea"


NUM = r"-?[\d\.]+(?:,\d+)?"
PCT = r"[+-]?[\d\.]*,?\d+\s?%"


def trento_bolzano(righe: list[str], provincia: str, anno: int) -> list[dict]:
    dati: dict[str, dict] = {}
    for x in blocco(righe, r"Tabella \d+:? .*(N ?IMM|NTN)"):
        m = re.match(rf"^(.+?) ({NUM}) ({PCT}) ({PCT})$", x)
        if m and not m.group(1).lower().startswith(("macroaree", "n imm")):
            dati.setdefault(m.group(1).upper(), {}).setdefault("n_imm", numero(m.group(2)))
            dati[m.group(1).upper()].setdefault("var_n_imm", numero(m.group(3)))
    for x in blocco(righe, r"Tabella \d+:? .*[Qq]uotazion"):
        m = re.match(rf"^(.+?) ({NUM}) ({PCT})(?: {NUM})?$", x)
        if m and m.group(1).upper() in dati:
            dati[m.group(1).upper()].setdefault("quotazione_media", numero(m.group(2)))
            dati[m.group(1).upper()].setdefault("var_quotazione", numero(m.group(3)))
    return [{"anno": anno, "provincia": provincia, "tipo": tipo_riga(k), "macroarea": k.replace("))", ")"), **v}
            for k, v in dati.items()]


def fvg(righe: list[str], anno: int) -> list[dict]:
    """Province del Friuli-Venezia Giulia. I nomi sono in maiuscolo dal 2020 e con l'iniziale
    maiuscola nei PDF più vecchi, quindi il confronto ignora maiuscole e minuscole."""
    dati = {p: {"anno": anno, "provincia": p} for p in FVG_PROVINCE}
    prov = "|".join(FVG_PROVINCE)
    for x in blocco(righe, r"Tabella 1\b"):
        m = re.match(rf"^({prov}) ({NUM}) ({PCT})", x, re.I)
        if m:
            dati[m.group(1).upper()].update(ntn=numero(m.group(2)), var_ntn=numero(m.group(3)))
    for x in blocco(righe, r"Tabella 3\b"):
        m = re.match(rf"^({prov}) ({NUM}) ({NUM})", x, re.I)
        if m:
            dati[m.group(1).upper()]["stn_media"] = numero(m.group(2))
    # Classi di superficie: solo quando sono le stesse dei PDF recenti (5 classi + totale).
    # Il PDF del 2017 (dati 2016) usa altre classi (monolocale, piccola... più ND): si saltano.
    classi = ["ntn_fino_50mq", "ntn_50_85mq", "ntn_85_115mq", "ntn_115_145mq", "ntn_oltre_145mq"]
    for x in blocco(righe, r"Tabella 4\b"):
        m = re.match(rf"^({prov})((?: {NUM}){{6}})$", x, re.I)
        if m:
            v = [numero(n) for n in m.group(2).split()]
            dati[m.group(1).upper()].update(dict(zip(classi, v[:5])))
    return [d for d in dati.values() if d.get("ntn") is not None]


# Nel PDF del 2019 (dati 2018) le tabelle del Friuli-Venezia Giulia sono immagini e non hanno
# testo da leggere: i valori sono trascritti a mano dalle Tabelle 1, 3 e 4 del PDF SR2019_FVG
# (controllati: le classi di superficie sommano al totale della Tabella 1, a meno degli arrotondamenti).
FVG_TRASCRITTI = {
    2018: [
        {"provincia": "GORIZIA", "ntn": 1642, "var_ntn": 3.7, "stn_media": 118.1,
         "ntn_fino_50mq": 99, "ntn_50_85mq": 401, "ntn_85_115mq": 362, "ntn_115_145mq": 598, "ntn_oltre_145mq": 182},
        {"provincia": "PORDENONE", "ntn": 3079, "var_ntn": 6.2, "stn_media": 129.6,
         "ntn_fino_50mq": 111, "ntn_50_85mq": 628, "ntn_85_115mq": 765, "ntn_115_145mq": 589, "ntn_oltre_145mq": 987},
        {"provincia": "TRIESTE", "ntn": 3186, "var_ntn": 0.2, "stn_media": 102.8,
         "ntn_fino_50mq": 293, "ntn_50_85mq": 956, "ntn_85_115mq": 812, "ntn_115_145mq": 898, "ntn_oltre_145mq": 227},
        {"provincia": "UDINE", "ntn": 5754, "var_ntn": 4.2, "stn_media": 120.4,
         "ntn_fino_50mq": 463, "ntn_50_85mq": 1363, "ntn_85_115mq": 1298, "ntn_115_145mq": 1020, "ntn_oltre_145mq": 1611},
    ],
}


def scrivi(path: Path, righe: list[dict], chiavi: list[str]) -> None:
    righe = sorted(righe, key=lambda r: [str(r.get(k, "")) for k in chiavi])
    campi = list(dict.fromkeys(k for r in righe for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=campi)
        w.writeheader()
        w.writerows(righe)


def carica(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stato_p = OUT / "stato.json"
    stato = json.loads(stato_p.read_text()) if stato_p.exists() else {}
    f_tb, f_fvg = OUT / "trento_bolzano_macroaree.csv", OUT / "fvg_province.csv"
    tb, fv = carica(f_tb), carica(f_fvg)
    pdf = pdf_da_scaricare()
    print(f"PDF trovati: {sorted(pdf)}")
    cambiati = False
    for (pub, tipo), url in sorted(pdf.items()):
        chiave = f"{pub}_{tipo}"
        r = get(url)
        if r is None or not r.content.startswith(b"%PDF"):
            print(f"{chiave}: PDF non disponibile")
            continue
        imp = hashlib.sha256(r.content).hexdigest()
        if stato.get(chiave, {}).get("sha256") == imp:
            continue
        anno = pub - 1
        try:
            righe = testo_pdf(r.content)
        except Exception as e:
            print(f"{chiave}: PDF non leggibile ({str(e)[:80]})")
            continue
        trascritto = False
        if tipo == "FVG":
            nuove = fvg(righe, anno)
            if not nuove and anno in FVG_TRASCRITTI:
                nuove = [{"anno": anno, **{k: float(v) if isinstance(v, (int, float)) else v for k, v in d.items()}}
                         for d in FVG_TRASCRITTI[anno]]
                trascritto = True
            fv = [x for x in fv if str(x["anno"]) != str(anno)] + nuove
        else:
            nuove = trento_bolzano(righe, tipo, anno)
            tb = [x for x in tb if not (str(x["anno"]) == str(anno) and x["provincia"] == tipo)] + nuove
        if not nuove:
            print(f"{chiave}: nessuna tabella riconosciuta")
            continue
        stato[chiave] = {"url": url, "sha256": imp, "anno_dati": anno, "righe": len(nuove),
                         "aggiornato": str(date.today())}
        if trascritto:
            stato[chiave]["trascritto_a_mano"] = True
        print(f"{chiave}: {len(nuove)} righe (dati {anno})")
        cambiati = True
        time.sleep(2)
    if cambiati:
        scrivi(f_tb, tb, ["anno", "provincia", "macroarea"])
        scrivi(f_fvg, fv, ["anno", "provincia"])
        stato_p.write_text(json.dumps(stato, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
