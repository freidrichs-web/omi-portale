# omi-portale

Quotazioni immobiliari e volumi di compravendita (NTN) dell'Osservatorio del Mercato Immobiliare (OMI) dell'Agenzia delle Entrate, per zona OMI e per comune: quotazioni semestrali dal 2009, NTN annuali dal 2011.

## File

| File | Contenuto |
|---|---|
| `dati/quotazioni/OMI_AAAAS.csv.gz` | Un file per semestre (es. `OMI_20261` = 1° semestre 2026), compresso gzip |
| `dati/ntn/ntn_AAAA.csv` | Volumi di compravendita (numero di transazioni normalizzate) per comune: residenziale totale e per fasce di superficie, uffici, negozi e laboratori, depositi, capannoni (TCO), produttivo, agricolo, box, pertinenze. Con `taglia_mercato` e capoluogo/non capoluogo |
| `dati/zone_omi.csv` | Zone OMI attuali: codice Istat, codice catastale, comune, provincia, zona, fascia, descrizione |
| `dati/perimetri/<SIGLA>.geojson.gz` | Perimetri delle zone OMI per provincia (WGS84, gzip). Proprietà: `codice_catastale`, `zona` (si collegano alle quotazioni). `fornitura.json` indica il semestre della fornitura ufficiale caricata |
| `dati/stato.json` | Semestri completati, ultimo semestre pubblicato, stato dei perimetri |
| `lavoro/` | Avanzamento del semestre in raccolta (sparisce quando il semestre è completo) |

Colonne delle quotazioni: `semestre, codice_istat, codice_catastale, comune, sigla_provincia, zona, link_zona, fascia, descrizione_zona, destinazione, tipologia, stato_conservativo, compravendita_min, compravendita_max, superficie_compravendita, locazione_min, locazione_max, superficie_locazione, codice_tipologia, stato_prevalente, microzona` (le ultime tre solo nei semestri importati dalle forniture ufficiali).
Valori di compravendita in €/m², di locazione in €/m² al mese. Superficie: `L` lorda, `N` netta.

- Tutti i semestri hanno tutte le destinazioni (Residenziale, Commerciale, Produttiva, Terziaria).
- Destinazione ricavata dal codice tipologia; verificata sul servizio di consultazione. I codici 23 (Pensioni e assimilati) e 24 (Fabbricati e locali per esercizi sportivi), rari, sono assegnati a Terziaria senza verifica: il codice originale è nella colonna `codice_tipologia`.
- Fasce: B centrale, C semicentrale, D periferica, E suburbana, R extraurbana.

## Aggiornamento

- **Storico e forniture**: `python importa_forniture.py CARTELLA` converte gli zip delle forniture OMI (quotazioni, zone) e NTN scaricati dall'area riservata dell'Agenzia. Gli zip non vanno caricati nel repository.
Il workflow `omi.yml` controlla ogni giorno a marzo, aprile, settembre e ottobre (i mesi in cui l'Agenzia pubblica i semestri) e una volta a settimana negli altri mesi.
- I perimetri del semestre della fornitura (`dati/perimetri/fornitura.json`) non vengono richiesti al servizio.
- **Microzone**: il servizio pubblico non le dà. Per i semestri scaricati in automatico la colonna `microzona` viene ripresa, zona per zona (comune + codice zona), dall'ultimo semestre che la contiene: le microzone catastali le fissano i Comuni e cambiano quasi mai. Le zone nuove restano vuote fino alla fornitura successiva.
- **Promemoria NTN**: le compravendite per comune escono solo con le forniture dell'area riservata (serve il tuo accesso). Il workflow `promemoria_ntn.yml`, il primo di ogni mese da aprile, apre una issue se manca l'anno precedente.

## Comuni ad alta tensione abitativa (canone concordato)

Elenco nazionale dei comuni ad alta tensione abitativa (delibera CIPE 13 novembre 2003 n. 87, G.U. n. 40 del 18 febbraio 2004, allegato A; è l'ultimo aggiornamento dell'elenco). In questi comuni chi affitta con contratto a canone concordato (legge 431/1998, art. 2 comma 3) paga la cedolare secca al 10% e ha le altre agevolazioni fiscali previste per proprietari e inquilini.

| File | Contenuto |
|---|---|
| `dati/locazioni/comuni_alta_tensione_abitativa.csv` | `codice_istat, comune, sigla_provincia, regione, nome_nell_elenco, nota`: un comune attuale per riga, collegato ai codici Istat di oggi |
| `dati/locazioni/stato.json` | Fonte usata, numero di comuni, data |

I comuni dell'elenco poi fusi o rinominati sono collegati al comune attuale e lo spiega la colonna `nota` (es. Rossano e Corigliano Calabro → Corigliano-Rossano); `nome_nell_elenco` riporta il nome scritto nella delibera. Il testo viene dal documento del Ministero delle infrastrutture e dei trasporti; se il sito non risponde si usa la trascrizione della Regione Lazio. Il workflow `locazioni.yml` ricontrolla il 15 di ogni mese e riscrive il file solo se cambia.

Gli accordi territoriali che fissano i canoni concordati comune per comune non hanno una banca dati nazionale (sono depositati presso i singoli comuni) e non sono compresi.

Fonte: Agenzia delle Entrate - OMI, licenza CC-BY 4.0. Le quotazioni OMI sono indicazioni di larga massima e non sostituiscono una stima puntuale.

## Indicatori per l'investimento

Calcolati a ogni aggiornamento da `indicatori_omi.py` a partire dalle quotazioni:

| File | Contenuto |
|---|---|
| `dati/indicatori/rendimenti_zone.csv.gz` | Per semestre, zona, tipologia e stato: prezzo medio €/m², canone medio €/m² al mese, **rendimento lordo annuo %** (canone × 12 / prezzo), variazione % annua di prezzo e canone |
| `dati/indicatori/rendimenti_comuni.csv` | Per semestre e comune (abitazioni in stato normale): mediana, minimo e massimo tra le zone di prezzo e rendimento, canone mediano, numero di zone |

Il rendimento è lordo: non considera imposte, spese condominiali, manutenzione e periodi sfitti. Usa i valori centrali degli intervalli OMI.

## Statistiche catastali

| File | Contenuto |
|---|---|
| `dati/statistiche_catastali/<anno>/*.csv` | Tabelle delle Statistiche catastali (Agenzia delle Entrate - OMI): stock di immobili per categoria catastale (abitazioni, box, negozi, uffici...), numero, consistenza, superficie e rendita, per provincia e regione. Un foglio Excel = un CSV. Dal 2006 |

Aggiornamento mensile (workflow `statistiche_catastali.yml`): ogni nuova edizione annuale viene scaricata e convertita.

## Compravendite nei comuni con il catasto tavolare

Nelle province di Trento e Bolzano e in 43 comuni del Friuli-Venezia Giulia (Trieste, gran parte di Gorizia, alcuni comuni di Udine) vale il sistema tavolare: l'Agenzia delle Entrate non ha le note di trascrizione e questi comuni non sono in `dati/ntn`. L'OMI pubblica i loro dati una volta all'anno, solo per il residenziale, nelle Statistiche regionali. `tavolare.py` (workflow mensile, rielabora un PDF solo se cambia) li legge dai PDF dal 2017. Per il Friuli-Venezia Giulia ci sono i dati dal 2016: per il 2016 mancano le classi di superficie (il PDF usa classi diverse), e per il 2018 le tabelle del PDF sono immagini, quindi i valori sono trascritti a mano in `tavolare.py` (`FVG_TRASCRITTI`) e segnati con `trascritto_a_mano` in `stato.json`.

| File | Contenuto |
|---|---|
| `dati/tavolare/trento_bolzano_macroaree.csv` | Trento e Bolzano: N IMM (unità compravendute, abitazioni e pertinenze, non normalizzate: circa il doppio dell'NTN delle sole abitazioni) e quotazione media €/m² per macroarea, capoluogo e intera provincia (`tipo`), dai Focus provinciali |
| `dati/tavolare/fvg_province.csv` | Friuli-Venezia Giulia: NTN per provincia (tavolare compreso), variazione annua, superficie media (STN) e NTN per classi di superficie, dalle Statistiche regionali |

`anno` è l'anno dei dati (la pubblicazione esce l'anno dopo).
