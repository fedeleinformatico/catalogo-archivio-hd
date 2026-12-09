# Catalogo Archivio HD

*English summary: a single-file, zero-dependency Python tool that catalogues external archive
hard drives (read-only), finds duplicates across drives and lets you browse disks that are not
plugged in. Optional self-hosted copy (e.g. on a Raspberry Pi) encrypted end-to-end in the
browser and unlocked with a passkey (WebAuthn PRF). UI in Italian.*

Catalogo portatile dei dischi esterni di archivio: cosa c'è su ogni HD, quanto è pieno, su quali
dischi sta un progetto e quali materiali sono copiati due volte.

- **Un solo file** (`archivio.py`), serve solo `python3`: niente da installare.
- **Sola lettura sui dischi**: non scrive, non sposta e non cancella nulla sugli HD.
- **Funziona anche a dischi scollegati**: la pagina legge i JSON salvati.

![Vista Dischi: riempimento di ogni HD, arancione oltre il 90%](docs/dischi.png)

*Le schermate usano dati inventati.*

## Uso

```bash
python3 archivio.py serve                      # pagina nel browser con i pulsanti di scansione
python3 archivio.py scan /Volumes/NOMEDISCO    # crea catalogo/NOMEDISCO.json
python3 archivio.py scan /Volumes/NOMEDISCO --solo-cartelle   # leggera, per dischi delicati
python3 archivio.py build                      # crea catalogo.html, un solo file apribile ovunque
```

Su Mac si può avviare con un doppio clic su `Avvia Catalogo.command`.

La pagina ha cinque viste: **Dischi** (riempimento, cartelle fino al 3° livello), **Sfoglia**,
**Cerca**, **Doppioni** (stesso nome e stessa dimensione su dischi diversi) ed **export CSV**.

![Vista Doppioni: progetti copiati su due dischi e spazio recuperabile](docs/doppioni.png)

### Scelte di progetto
- **Niente hash dei file**: su terabyte di HDD richiederebbe ore o giorni. I doppioni si trovano per
  nome + dimensione; l'eventuale hash va fatto solo sui sospetti.
- **Dischi vecchi o rumorosi**: `--solo-cartelle` elenca solo le cartelle, senza leggere i dati dei
  file. Se un disco fa clic o rumori, fermarsi e prima salvare i dati.
- Durante la scansione la pagina mostra percentuale e tempo stimato.

## App per Mac e Windows

`archivio.py` si può impacchettare con PyInstaller: l'app avvia il server e a ogni scansione chiede
dove salvare il JSON.

```bash
python3 -m PyInstaller --noconfirm --windowed --onedir --name "Catalogo HD" archivio.py   # Mac
py -m PyInstaller --noconfirm --onefile --noconsole --name "Catalogo HD" archivio.py      # Windows
```

## Copia cifrata su un server di casa (passkey / impronta)

```bash
python3 archivio.py pi --porta 8766 --dati /percorso/dati
```

Pensata per un Raspberry Pi: il catalogo sta sempre acceso in rete, ma **il server non vede mai il
contenuto**. Tutta la crittografia avviene nel browser (Web Crypto).

![Schermata di blocco: il catalogo si apre con l'impronta](docs/impronta.png)

### Come funziona la cifratura
- Una chiave casuale **K** (256 bit) cifra il catalogo con AES-256-GCM (compresso con gzip prima).
- K è salvata sul server solo **imbustata**, più volte:
  - una per ogni **passkey** registrata: la chiave dell'imbusta viene dall'estensione WebAuthn
    **PRF**, quindi si apre con l'impronta o il volto del dispositivo;
  - una con la **frase di recupero** (24 caratteri, 120 bit, PBKDF2-SHA256 a 600.000 iterazioni);
  - una per ogni **invito** in sospeso (vedi sotto).
- Da K si ricava con HKDF anche un **gettone di scrittura**; il server ne conosce solo lo SHA-256.
  Chi non sa aprire il catalogo non può nemmeno sovrascriverlo.
- Il server salva ogni file in modo atomico e tiene la versione precedente (`.prec`).

### Invitare altre persone
"Accessi" → "Invita una persona..." crea un link `#invito=CODICE` valido 24 ore e usabile una volta.
Il codice sta dopo il `#`, quindi non arriva mai al server. L'invito si consuma quando la persona
registra la sua passkey; quelli scaduti vengono cancellati dal server.

Togliere una passkey da "Accessi" non cambia K: chi è stato rimosso non riapre più il catalogo,
ma ciò che ha già visto resta visto.

### Requisiti e limiti
- La pagina va servita in **HTTPS** (le passkey non funzionano in HTTP). Il server ascolta solo su
  `127.0.0.1`: per raggiungerlo da fuori usare un proxy, per esempio `tailscale serve`, limitato
  alla propria rete privata. Non esporlo su Internet pubblico.
- Serve un browser con supporto **PRF**. Provato con Chrome su Mac; Safari e altri: da verificare.
- La frase di recupero non viene salvata da nessuna parte: senza passkey e senza frase il catalogo
  cifrato non si riapre (i JSON originali restano dove sono stati creati).

### Aggiornare il catalogo cifrato
Scansionare come sempre, poi sulla pagina cifrata "Carica JSON..." (o trascinare i file di
`catalogo/`) e "Salva". Un disco con lo stesso nome viene sostituito.

## Privacy
La cartella `catalogo/` contiene i nomi di file e cartelle dei dischi: è esclusa da git
(`.gitignore`) e non va pubblicata.

## Licenza
MIT, vedi [LICENSE](LICENSE).
