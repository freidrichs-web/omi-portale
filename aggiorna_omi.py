"""Quotazioni immobiliari OMI (Agenzia delle Entrate) per zona, comune e semestre.

Fonte: servizio pubblico di consultazione delle quotazioni OMI
(https://www1.agenziaentrate.gov.it/servizi/geopoi_omi/), lo stesso usato dalla
mappa sul sito dell'Agenzia. Licenza dei dati: CC-BY 4.0, attribuzione
"Agenzia delle Entrate - OMI".

Funzionamento
-------------
- L'elenco dei semestri pubblicati si legge dal servizio (richiesta=5).
- Ultimo semestre: tutte le destinazioni (Residenziale, Commerciale, Produttiva,
  Terziaria). Semestri precedenti: solo Residenziale (per i grafici storici).
- Le zone sono quelle attuali di ogni comune: nei semestri passati una zona che
  non esisteva non restituisce valori e viene semplicemente saltata.
- Il lavoro è lungo (decine di migliaia di richieste per semestre) e viene fatto a
  blocchi: ogni run lavora al massimo MINUTI_MASSIMI e salva l'avanzamento in
  lavoro/<semestre>.csv + lavoro/<semestre>.fatti. Il run successivo riprende da lì.
  Quando un semestre è completo diventa dati/quotazioni/OMI_<semestre>.csv.gz.
- Ritmo prudente (2 richieste in parallelo, pausa 0,7 s), sotto il carico di un
  utente che naviga la mappa, come previsto dalle condizioni d'uso del servizio.

Uscita
------
dati/quotazioni/OMI_AAAAS.csv.gz   una riga per zona/destinazione/tipologia/stato
dati/zone_omi.csv                  zone attuali (codice, fascia, descrizione) per comune
dati/perimetri/<SIGLA>.geojson.gz  perimetri delle zone per provincia (gzip). Se in dati/perimetri/fornitura.json
                                   c'è un semestre caricato dalla fornitura ufficiale dell'Agenzia, per quel
                                   semestre non si interroga il servizio (che spesso risponde con errore 500).
dati/stato.json                    semestri completati, perimetri, data aggiornamento
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import re
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = "https://www1.agenziaentrate.gov.it/servizi/geopoi_omi"
# Istat aggiorna solo l'xlsx; il csv allo stesso indirizzo è fermo (niente riforma della Sardegna 2025)
ISTAT_COMUNI = "https://www.istat.it/storage/codici-unita-amministrative/Elenco-comuni-italiani.xlsx"
ISTAT_COMUNI_CSV = "https://www.istat.it/storage/codici-unita-amministrative/Elenco-comuni-italiani.csv"
UA = "Mozilla/5.0 (X11; Linux x86_64) dati-omi/1.0 (raccolta quotazioni OMI CC-BY)"
PAUSA = float(os.environ.get("PAUSA", "0.7"))
WORKER = int(os.environ.get("WORKER", "2"))
MINUTI_MASSIMI = float(os.environ.get("MINUTI_MASSIMI", "330"))
PRIMO_SEMESTRE = os.environ.get("PRIMO_SEMESTRE", "20161")
# solo per prove: limita la raccolta ad alcune province (es. "OT SS")
SOLO_PROVINCE = set(os.environ.get("SOLO_PROVINCE", "").split())
SIGLE = {"Residenziale": "R", "Commerciale": "C", "Produttiva": "P", "Terziaria": "T"}
NOME_DEST = {v: k for k, v in SIGLE.items()}

DATI = Path("dati")
LAVORO = Path("lavoro")
STATO = DATI / "stato.json"
COLONNE = ["semestre", "codice_istat", "codice_catastale", "comune", "sigla_provincia", "zona",
           "link_zona", "fascia", "descrizione_zona", "destinazione", "tipologia", "stato_conservativo",
           "compravendita_min", "compravendita_max", "superficie_compravendita",
           "locazione_min", "locazione_max", "superficie_locazione",
           "codice_tipologia", "stato_prevalente", "microzona"]  # ultime tre: solo dalle forniture ufficiali

_loc = threading.local()
_fallimenti = [0]
_lock = threading.Lock()
INIZIO = time.time()


def sessione() -> requests.Session:
    if not hasattr(_loc, "s"):
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": f"{BASE}/index.htm"})
        _loc.s = s
    return _loc.s


def get(url: str, binario: bool = False, tentativi: int = 4):
    for n in range(tentativi):
        try:
            r = sessione().get(url, timeout=60)
            if r.status_code == 200:
                with _lock:
                    _fallimenti[0] = 0
                return r.content if binario else r.content.decode("utf-8", "replace")
        except requests.RequestException:
            pass
        time.sleep(3 * (2 ** n))
    with _lock:
        _fallimenti[0] += 1
        if _fallimenti[0] >= 15:
            raise SystemExit("STOP: il servizio OMI non risponde (15 fallimenti consecutivi)")
    return None


def tempo_scaduto() -> bool:
    return (time.time() - INIZIO) / 60 > MINUTI_MASSIMI


def numero(t: str):
    t = t.replace("&nbsp;", "").strip()
    if not t:
        return ""
    try:
        return str(float(t.replace(".", "").replace(",", "."))).removesuffix(".0")
    except ValueError:
        return ""


def parse_tabella(html: str) -> list[list[str]]:
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        celle = [re.sub(r"<[^>]*>", "", v).replace("&nbsp;", " ").strip()
                 for v in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(celle) != 8 or not celle[0]:
            continue
        out.append([celle[0], celle[1].upper(), numero(celle[2]), numero(celle[3]), celle[4],
                    numero(celle[5]), numero(celle[6]), celle[7]])
    return out


def mappa_istat() -> dict[str, str]:
    """codice catastale (Belfiore) -> codice Istat a 6 cifre."""
    try:
        from openpyxl import load_workbook
        r = requests.get(ISTAT_COMUNI, headers={"User-Agent": UA}, timeout=120)
        r.raise_for_status()
        ws = load_workbook(io.BytesIO(r.content), read_only=True, data_only=True).worksheets[0]
        righe = [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)]
        righe = righe[next(n for n, x in enumerate(righe) if any(c.lower().startswith("codice regione") for c in x)):]
    except Exception as e:
        print(f"  elenco comuni xlsx non disponibile ({str(e)[:80]}), uso il csv")
        r = requests.get(ISTAT_COMUNI_CSV, headers={"User-Agent": UA}, timeout=120)
        r.raise_for_status()
        righe = list(csv.reader(io.StringIO(r.content.decode("cp1252")), delimiter=";"))
    h = [x.replace("\n", " ").lower() for x in righe[0]]
    i_ist = next(i for i, x in enumerate(h) if "codice comune formato alfanumerico" in x)
    i_bel = next(i for i, x in enumerate(h) if "catastale" in x)
    return {r[i_bel].strip(): r[i_ist].strip().zfill(6) for r in righe[1:] if len(r) > i_bel and r[i_bel].strip()}


def elenco_comuni() -> list[dict]:
    comuni = []
    for p in json.loads(get(f"{BASE}/zoneomi.php?richiesta=1") or "[]"):
        time.sleep(PAUSA)
        if SOLO_PROVINCE and p["PROVINCIA"] not in SOLO_PROVINCE:
            continue
        for c in json.loads(get(f"{BASE}/zoneomi.php?richiesta=2&prov={p['PROVINCIA']}") or "[]"):
            comuni.append({"codcom": c["CODCOM"], "nome": c["DIZIONE"], "prov": p["PROVINCIA"]})
    return comuni


def zone_comune(codcom: str) -> list[dict]:
    t = get(f"{BASE}/zoneomi.php?richiesta=3&codcom={codcom}")
    time.sleep(PAUSA)
    try:
        return json.loads(t) if t else []
    except json.JSONDecodeError:
        return []


def riporta_microzone(sem: str, corpo: list[list[str]]) -> None:
    """Le microzone catastali (DPR 138/1998) le fissano i Comuni e non cambiano quasi mai, ma il servizio
    pubblico non le dà: arrivano solo dalle forniture ufficiali. Per un semestre scaricato dal servizio
    si riprende la microzona di ogni zona (comune + codice zona) dall'ultimo semestre che ce l'ha.
    Le zone nuove restano vuote fino alla prossima fornitura."""
    i_mz, i_cat, i_zona = COLONNE.index("microzona"), COLONNE.index("codice_catastale"), COLONNE.index("zona")
    if any(r[i_mz] for r in corpo):
        return  # semestre già con le microzone ufficiali
    mappa: dict[tuple[str, str], str] = {}
    for f in sorted((DATI / "quotazioni").glob("OMI_*.csv.gz"), reverse=True):
        if f.stem.split("_")[1].split(".")[0] >= sem:
            continue
        with gzip.open(f, "rt", encoding="utf-8", newline="") as g:
            for r in csv.DictReader(g):
                if r.get("microzona"):
                    mappa.setdefault((r["codice_catastale"], r["zona"]), r["microzona"])
        if mappa:
            break  # basta il semestre più recente con le microzone
    if not mappa:
        return
    trovate = 0
    for r in corpo:
        mz = mappa.get((r[i_cat], r[i_zona]))
        if mz:
            r[i_mz] = mz
            trovate += 1
    print(f"semestre {sem}: microzona riportata su {trovate}/{len(corpo)} righe", flush=True)


def lavora_semestre(sem: str, destinazioni: str, comuni: list[dict], zone: dict, istat: dict) -> bool:
    """Ritorna True se il semestre è completo."""
    LAVORO.mkdir(exist_ok=True)
    parziale = LAVORO / f"{sem}.csv"
    fatti_path = LAVORO / f"{sem}.fatti"
    fatti = set(fatti_path.read_text().split()) if fatti_path.exists() else set()
    da_fare = [c for c in comuni if c["codcom"] not in fatti]
    print(f"semestre {sem} ({destinazioni}): {len(fatti)} comuni fatti, {len(da_fare)} da fare", flush=True)
    nuovo = not parziale.exists()
    fh = parziale.open("a", encoding="utf-8", newline="")
    fw = fatti_path.open("a", encoding="utf-8")
    w = csv.writer(fh)
    if nuovo:
        w.writerow(COLONNE)

    def comune(c):
        if tempo_scaduto():
            return
        righe = []
        for z in zone.get(c["codcom"], []):
            for d in destinazioni:
                h = get(f"{BASE}/stampaomi.php?{c['codcom']}/{z['LINK_ZONA']}/{sem}/{d}/{z['ZONA']}/0/0")
                time.sleep(PAUSA)
                if h is None:
                    return  # comune non completato: si riprova al prossimo run
                for v in parse_tabella(h):
                    righe.append([sem, istat.get(c["codcom"], ""), c["codcom"], c["nome"], c["prov"], z["ZONA"],
                                  z["LINK_ZONA"], z.get("FASCIA", ""), z.get("DIZIONE", "").strip(),
                                  NOME_DEST[d]] + v + ["", "", ""])
        with _lock:
            w.writerows(righe)
            fw.write(c["codcom"] + "\n")
            fatti.add(c["codcom"])
            if len(fatti) % 200 == 0:
                fh.flush(); fw.flush()
                print(f"  {sem}: {len(fatti)}/{len(comuni)} comuni ({(time.time() - INIZIO) / 60:.0f} min)", flush=True)

    with ThreadPoolExecutor(max_workers=WORKER) as ex:
        list(ex.map(comune, da_fare))
    fh.close(); fw.close()
    if len(fatti) < len(comuni):
        return False
    # semestre completo: comprimi in dati/ e pulisci il lavoro
    dest = DATI / "quotazioni" / f"OMI_{sem}.csv.gz"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with parziale.open(encoding="utf-8", newline="") as f:
        righe = list(csv.reader(f))
    corpo = sorted((r for r in righe[1:] if r != COLONNE), key=lambda r: (r[1], r[5], r[9], r[10], r[11]))
    riporta_microzone(sem, corpo)
    buf = io.StringIO(); cw = csv.writer(buf); cw.writerow(COLONNE); cw.writerows(corpo)
    with gzip.open(dest, "wt", encoding="utf-8", newline="", compresslevel=9) as g:
        g.write(buf.getvalue())
    parziale.unlink(); fatti_path.unlink()
    print(f"semestre {sem} completo: {len(corpo)} righe -> {dest}", flush=True)
    return True


def kml_in_geojson(kml: str) -> list[dict]:
    feats = []
    for p in re.findall(r"<Placemark>(.*?)</Placemark>", kml, re.S):
        dati = dict(re.findall(r'<Data name="([^"]+)">\s*(?:<displayName>[^<]*</displayName>\s*)?<value>(.*?)</value>', p, re.S))
        poligoni = []
        for blocco in re.findall(r"<Polygon>(.*?)</Polygon>", p, re.S):
            anelli = []
            for tag in ("outerBoundaryIs", "innerBoundaryIs"):
                for b in re.findall(rf"<{tag}>(.*?)</{tag}>", blocco, re.S):
                    c = re.search(r"<coordinates>(.*?)</coordinates>", b, re.S)
                    if c:
                        pts = [x.split(",") for x in c.group(1).split()]
                        anelli.append([[round(float(x[0]), 5), round(float(x[1]), 5)] for x in pts if len(x) >= 2])
            if anelli:
                poligoni.append(anelli)
        if not poligoni:
            continue
        geom = {"type": "Polygon", "coordinates": poligoni[0]} if len(poligoni) == 1 else \
               {"type": "MultiPolygon", "coordinates": poligoni}
        feats.append({"type": "Feature", "geometry": geom,
                      "properties": {"codice_catastale": dati.get("CODCOM", "").strip(),
                                     "zona": dati.get("CODZONA", "").strip(),
                                     **{k.lower(): v.strip() for k, v in dati.items() if k not in ("CODCOM", "CODZONA")}}})
    return feats


def aggiorna_perimetri(sem: str, province: list[str], stato: dict) -> None:
    fornitura = DATI / "perimetri" / "fornitura.json"
    if fornitura.exists() and json.loads(fornitura.read_text(encoding="utf-8")).get("semestre", "") >= sem:
        stato["perimetri"] = {"semestre": sem, "completi": True, "fonte": "fornitura ufficiale"}
        return
    info = stato.setdefault("perimetri", {})
    if info.get("semestre") == sem and info.get("completi"):
        return
    fatte = set(info.get("province", [])) if info.get("semestre") == sem else set()
    errori = 0
    for sigla in province:
        if sigla in fatte or tempo_scaduto():
            continue
        b = get(f"{BASE}/perimetri.php?id=1&prov={sigla}&codcom=&semestre={sem}&formato=kml", binario=True, tentativi=2)
        time.sleep(PAUSA)
        if not b or not b.startswith(b"PK"):
            errori += 1
            if errori >= 3 and not fatte:
                print(f"perimetri {sem}: servizio in errore, si riprova al prossimo run", flush=True)
                break
            continue
        feats = []
        z = zipfile.ZipFile(io.BytesIO(b))
        for n in z.namelist():
            if n.lower().endswith(".kml"):
                feats += kml_in_geojson(z.read(n).decode("utf-8", "replace"))
            elif n.lower().endswith(".kmz"):
                zz = zipfile.ZipFile(io.BytesIO(z.read(n)))
                for m in zz.namelist():
                    if m.lower().endswith(".kml"):
                        feats += kml_in_geojson(zz.read(m).decode("utf-8", "replace"))
        out = DATI / "perimetri" / f"{sigla}.geojson.gz"
        out.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as g:
            json.dump({"type": "FeatureCollection", "semestre": sem, "features": feats}, g,
                      ensure_ascii=False, separators=(",", ":"))
        fatte.add(sigla)
    stato["perimetri"] = {"semestre": sem, "province": sorted(fatte), "completi": len(fatte) == len(province)}
    print(f"perimetri {sem}: {len(fatte)}/{len(province)} province", flush=True)


def main() -> int:
    DATI.mkdir(exist_ok=True)
    stato = json.loads(STATO.read_text(encoding="utf-8")) if STATO.exists() else {}
    stato.setdefault("semestri_completi", [])
    semestri = [s["SEMESTRE"] for s in json.loads(get(f"{BASE}/zoneomi.php?richiesta=5") or "[]")]
    semestri = sorted((s for s in semestri if s >= PRIMO_SEMESTRE), reverse=True)
    if not semestri:
        print("ERRORE: elenco semestri non disponibile")
        return 1
    ultimo = semestri[0]
    # semestri già presenti (raccolti o importati dalle forniture ufficiali): non si riscaricano.
    # Lo storico arriva dalle forniture (importa_forniture.py); qui si raccolgono solo i semestri
    # più recenti dell'ultimo file presente.
    presenti = {p.name[4:9] for p in (DATI / "quotazioni").glob("OMI_*.csv.gz")} if (DATI / "quotazioni").exists() else set()
    stato["semestri_completi"] = sorted(set(stato["semestri_completi"]) | presenti, reverse=True)
    soglia = max(presenti) if presenti else ""
    da_fare = [s for s in semestri if s not in stato["semestri_completi"] and s > soglia]
    print(f"semestri pubblicati: {semestri[-1]}..{ultimo} | da completare: {da_fare}", flush=True)

    # Se è uscito un semestre nuovo, il precedente "ultimo" ha tutte le destinazioni: va bene così.
    if da_fare or not stato.get("perimetri", {}).get("completi") or stato.get("perimetri", {}).get("semestre") != ultimo:
        comuni = elenco_comuni()
        print(f"comuni OMI: {len(comuni)}", flush=True)
        province = sorted({c["prov"] for c in comuni})
        aggiorna_perimetri(ultimo, province, stato)
        if da_fare:
            istat = mappa_istat()
            zone_path = DATI / "zone_omi.csv"
            zone: dict[str, list] = {}
            # zone ricaricate a ogni nuovo semestre; altrimenti riusate dal file
            if zone_path.exists() and stato.get("zone_semestre") == ultimo:
                with zone_path.open(encoding="utf-8") as f:
                    for r in csv.DictReader(f):
                        zone.setdefault(r["codice_catastale"], []).append(
                            {"ZONA": r["zona"], "LINK_ZONA": r["link_zona"], "FASCIA": r["fascia"], "DIZIONE": r["descrizione_zona"]})
            else:
                def carica(c):
                    zone[c["codcom"]] = zone_comune(c["codcom"])
                with ThreadPoolExecutor(max_workers=WORKER) as ex:
                    list(ex.map(carica, comuni))
                with zone_path.open("w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["codice_istat", "codice_catastale", "comune", "sigla_provincia", "zona", "link_zona", "fascia", "descrizione_zona"])
                    for c in sorted(comuni, key=lambda x: x["codcom"]):
                        for z in zone.get(c["codcom"], []):
                            w.writerow([istat.get(c["codcom"], ""), c["codcom"], c["nome"], c["prov"], z["ZONA"],
                                        z["LINK_ZONA"], z.get("FASCIA", ""), z.get("DIZIONE", "").strip()])
                stato["zone_semestre"] = ultimo
                print(f"zone OMI: {sum(len(v) for v in zone.values())}", flush=True)
            for sem in da_fare:
                if tempo_scaduto():
                    break
                dest = "RCPT" if sem == ultimo else "R"
                if lavora_semestre(sem, dest, comuni, zone, istat):
                    stato["semestri_completi"] = sorted(set(stato["semestri_completi"]) | {sem}, reverse=True)
                STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False), encoding="utf-8")
    stato["aggiornato"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    stato["ultimo_semestre_pubblicato"] = ultimo
    STATO.parent.mkdir(parents=True, exist_ok=True)
    STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
