#!/usr/bin/env python3
"""
Catalogo archivio hard disk. Nessuna installazione: serve solo python3.

  python3 archivio.py scan /Volumes/NOMEDISCO     -> crea catalogo/NOMEDISCO.json
  python3 archivio.py build                       -> crea catalogo.html (un solo file, apribile ovunque)
  python3 archivio.py serve                       -> apre la pagina nel browser con pulsanti per scansionare i dischi
  python3 archivio.py pi [--porta 8766] [--dati DIR]
                                                  -> server per il Raspberry: catalogo cifrato, si apre con l'impronta
  python3 archivio.py app                         -> come serve, ma chiede dove salvare ogni scansione (è il
                                                     comportamento delle app "Catalogo HD" per Mac e Windows)

Opzioni scan:  --solo-cartelle   legge solo l'elenco cartelle (leggero, per dischi delicati)
               --depth N   profondita' massima dei file elencati (default 3)
"""
import sys, os, json, time, shutil, glob, re, subprocess

SKIP = {'.Spotlight-V100', '.Trashes', '.fseventsd', '.DS_Store', '$RECYCLE.BIN',
        'System Volume Information', '.TemporaryItems', '.DocumentRevisions-V100', '.VolumeIcon.icns'}
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'catalogo')
WIN = os.name == 'nt'
CONFIG = os.path.join(os.path.expanduser('~'), '.catalogo-hd.json')
sys.setrecursionlimit(20000)


def volumi():
    """Dischi da proporre come pulsanti: [(percorso, etichetta)]."""
    if WIN:
        import ctypes, string
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        out = []
        for i, l in enumerate(string.ascii_uppercase):
            p = l + ':\\'
            # 2 = rimovibile, 3 = fisso (gli HD USB risultano quasi sempre "fissi"). Niente
            # unità di rete: un NAS lento bloccherebbe l'elenco e non è un HD d'archivio.
            if mask >> i & 1 and k32.GetDriveTypeW(p) in (2, 3) and os.path.isdir(p):
                out.append((p, '%s  %s' % (l + ':', nome_volume(p))))
        return out
    vols = []
    if os.path.isdir('/Volumes'):
        for v in sorted(os.listdir('/Volumes')):
            p = os.path.join('/Volumes', v)
            if os.path.isdir(p) and not v.startswith('.'):
                vols.append((p, v))
    return vols


def nome_volume(root):
    """Nome del disco: su Mac la cartella in /Volumes, su Windows l'etichetta del volume
    (la radice E:\\ non ha un nome di cartella da usare)."""
    if WIN and re.fullmatch(r'[A-Za-z]:\\?', root):
        import ctypes
        buf = ctypes.create_unicode_buffer(261)
        ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root[:2] + '\\'), buf, 261,
                                                     None, None, None, None, 0)
        return buf.value or 'Disco_' + root[0].upper()
    return os.path.basename(root.rstrip('/\\')) or root


def nome_file(nome):
    # Caratteri vietati nei nomi file di Windows: valgono anche su Mac, così un JSON
    # creato su un sistema si copia senza sorprese sull'altro.
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', nome).strip(' .') or 'disco'


def leggi_config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def scrivi_config(**kw):
    c = leggi_config()
    c.update(kw)
    try:
        with open(CONFIG, 'w') as f:
            json.dump(c, f)
    except OSError:
        pass


def scegli_cartella(titolo, iniziale):
    """Finestra di sistema per scegliere la cartella. None se annullata."""
    if not os.path.isdir(iniziale or ''):
        iniziale = os.path.expanduser('~')
    if WIN:
        ps = ("Add-Type -AssemblyName System.Windows.Forms;"
              "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
              "$d.Description=$env:CAT_TITOLO;$d.SelectedPath=$env:CAT_INIZIALE;$d.ShowNewFolderButton=$true;"
              "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;"
              "if($d.ShowDialog($f) -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8;$d.SelectedPath}")
        # Titolo e cartella passano per variabili d'ambiente: niente problemi di virgolette nei nomi.
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-STA', '-Command', ps],
                           capture_output=True, env=dict(os.environ, CAT_TITOLO=titolo, CAT_INIZIALE=iniziale),
                           creationflags=0x08000000)  # CREATE_NO_WINDOW: niente finestra nera
    else:
        # 'activate' porta la finestra davanti al browser; i valori passano come argomenti.
        r = subprocess.run(['osascript', '-e', 'on run argv', '-e', 'activate', '-e',
                            'set f to choose folder with prompt (item 1 of argv) default location (POSIX file (item 2 of argv))',
                            '-e', 'return POSIX path of f', '-e', 'end run', titolo, iniziale], capture_output=True)
    p = r.stdout.decode('utf-8', 'replace').strip()
    return p if r.returncode == 0 and p and os.path.isdir(p) else None


def apri_cartella(p):
    if WIN:
        os.startfile(p)
    else:
        subprocess.Popen(['open', p])


def scan_light(root, progress=None, out=None):
    """Solo struttura cartelle (max 3 livelli): niente stat sui file, niente discesa oltre il 3 livello."""
    root = os.path.abspath(root)
    name = nome_volume(root)
    dirs = []
    if progress is not None:
        progress.update(used=0, bytes=0, started=time.time())

    def walk(path, rel, d):
        try:
            it = list(os.scandir(path))
        except OSError:
            return
        for e in it:
            if e.name in SKIP or e.name.startswith('._'):
                continue
            try:
                if e.is_symlink() or not e.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            r = e.name if not rel else rel + '/' + e.name
            dirs.append([r, 0, 0, 0])
            if progress is not None:
                progress['files'] = len(dirs)
            if d + 1 < 3:
                walk(e.path, r, d + 1)

    print('Scansione leggera (solo cartelle) di', root)
    walk(root, '', 0)
    print('  %d cartelle' % len(dirs))
    total, used, free = shutil.disk_usage(root)
    data = dict(name=name, path=root, scanned=int(time.time()), total=total, used=used,
                free=free, dirs=dirs, files=[], light=True)
    return salva_json(data, out)


def salva_json(data, out=None):
    out = out or OUT
    os.makedirs(out, exist_ok=True)
    fn = os.path.join(out, nome_file(data['name']) + '.json')
    with open(fn, 'w', encoding='utf-8') as f:
        json.dump(data, f, separators=(',', ':'))
    print('Salvato', fn)
    return fn


def scan(root, depth, progress=None, out=None):
    root = os.path.abspath(root)
    name = nome_volume(root)
    dirs, files = [], []
    n = [0]
    b = [0]
    t0 = time.time()
    if progress is not None:
        progress.update(used=shutil.disk_usage(root).used, bytes=0, started=t0)

    def walk(path, rel, d):
        size = cnt = 0
        mt = 0
        try:
            it = list(os.scandir(path))
        except OSError:
            return 0, 0, 0
        for e in it:
            if e.name in SKIP:
                continue
            r = e.name if not rel else rel + '/' + e.name
            try:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    s, c, m = walk(e.path, r, d + 1)
                    size += s; cnt += c; mt = max(mt, m)
                    if d + 1 <= 3:
                        dirs.append([r, s, c, int(m)])
                else:
                    st = e.stat(follow_symlinks=False)
                    size += st.st_size; cnt += 1; mt = max(mt, st.st_mtime)
                    if d + 1 <= depth:
                        files.append([r, st.st_size, int(st.st_mtime)])
                    n[0] += 1
                    b[0] += st.st_size
                    if n[0] % 2000 == 0:
                        print('\r  %d file...' % n[0], end='', flush=True)
                        if progress is not None:
                            progress['files'] = n[0]
                            progress['bytes'] = b[0]
            except OSError:
                pass
        return size, cnt, mt

    t = time.time()
    print('Scansione di', root)
    walk(root, '', 0)
    print('\r  %d file in %.0fs' % (n[0], time.time() - t))
    total, used, free = shutil.disk_usage(root)
    data = dict(name=name, path=root, scanned=int(time.time()), total=total, used=used,
                free=free, dirs=dirs, files=files)
    return salva_json(data, out)


def render_html():
    disks = []
    # OUT vuoto (app mai usata) farebbe leggere i JSON della cartella corrente.
    for p in (sorted(glob.glob(os.path.join(OUT, '*.json'))) if OUT and os.path.isdir(OUT) else []):
        try:
            with open(p, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, dict) and 'dirs' in d and 'files' in d:
                disks.append(d)
        except (OSError, ValueError):
            pass  # un JSON qualsiasi nella cartella scelta non deve bloccare la pagina
    return TEMPLATE.replace('/*DATA*/[]', json.dumps(disks, separators=(',', ':'))), len(disks)


def build():
    html, n = render_html()
    fn = os.path.join(HERE, 'catalogo.html')
    open(fn, 'w').write(html)
    print('Creato %s con %d dischi' % (fn, n))


def serve(port=8765, app=False):
    """Pagina locale con i pulsanti di scansione. Con app=True (le app per Mac e Windows):
    chiede dove salvare a ogni scansione, ha "Esci" e si chiude da sola quando la pagina
    non c'è più, così non resta un server dimenticato in memoria."""
    global OUT
    import threading, webbrowser
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    state = dict(running=False, disk='', files=0, bytes=0, used=0, started=0, now=0, error='', done=False, saved='')
    vivo = dict(ping=time.time(), scelta=False)
    if app:
        OUT = leggi_config().get('cartella') or ''

    def job(path, depth, light=False):
        try:
            fn = scan_light(path, state, OUT) if light else scan(path, depth, state, OUT)
            state['saved'] = fn
        except Exception as ex:
            state['error'] = str(ex)
        state.update(running=False, done=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype='application/json'):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header('Content-Type', ctype + '; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(b)

        def host_ok(self):
            # Contro il DNS rebinding: un sito esterno che punta un suo nome a 127.0.0.1
            # non deve poter usare questa pagina.
            return self.headers.get('Host', '').split(':')[0] in ('127.0.0.1', 'localhost')

        def do_GET(self):
            if not self.host_ok():
                return self.send(403, '{}')
            vivo['ping'] = time.time()
            if self.path == '/api/volumes':
                self.send(200, json.dumps(volumi()))
            elif self.path == '/api/status':
                state['now'] = time.time()
                self.send(200, json.dumps(state))
            elif self.path == '/api/info':
                self.send(200, json.dumps(dict(app=app, cartella=OUT if os.path.isdir(OUT or '') else '')))
            elif self.path == '/api/ping':
                self.send(200, '{}')
            elif self.path in ('/', '/index.html'):
                self.send(200, render_html()[0], 'text/html')
            else:
                self.send(404, '{}')

        def do_POST(self):
            global OUT
            # Il Content-Type JSON obbligatorio fa scattare il preflight CORS: un altro sito
            # aperto nel browser non può lanciare scansioni o chiudere l'app.
            if not self.host_ok() or self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.send(403, '{}')
            data = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
            if self.path == '/api/esci' and app:
                self.send(200, '{}')
                threading.Timer(0.3, lambda: os._exit(0)).start()
                return
            if self.path == '/api/apri' and app:
                if os.path.isdir(OUT or ''):
                    apri_cartella(OUT)
                return self.send(200, '{}')
            if self.path != '/api/scan':
                return self.send(404, '{}')
            path = data.get('path', '')
            if state['running'] or vivo['scelta']:
                return self.send(409, json.dumps(dict(error='Scansione gia in corso')))
            if not os.path.isdir(path):
                return self.send(400, json.dumps(dict(error='Cartella non trovata')))
            if app:
                vivo['scelta'] = True
                try:
                    dove = scegli_cartella('Dove salvo il catalogo di "%s"?' % nome_volume(path), OUT)
                finally:
                    vivo['scelta'] = False
                if not dove:
                    return self.send(400, json.dumps(dict(error='Scansione annullata: nessuna cartella scelta')))
                OUT = dove
                scrivi_config(cartella=dove)
            state.update(running=True, done=False, error='', saved='', disk=nome_volume(path), files=0, bytes=0)
            threading.Thread(target=job, args=(path, int(data.get('depth', 3)), bool(data.get('light'))), daemon=True).start()
            self.send(200, '{}')

    srv = None
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(('127.0.0.1', p), H)
            port = p
            break
        except OSError:
            print('Porta %d occupata (un altro catalogo e gia attivo?), provo la successiva...' % p)
    if srv is None:
        sys.exit('Nessuna porta libera: chiudi le altre finestre del Terminale con il catalogo.')
    url = 'http://127.0.0.1:%d' % port
    print('Catalogo attivo su', url, '(Ctrl+C per chiudere)')
    if app:
        def sentinella():
            # La pagina chiama ogni 30 s; i browser rallentano i timer delle schede nascoste
            # fino a 1 al minuto, quindi 3 minuti di silenzio = pagina chiusa davvero.
            # Durante una scansione si aspetta che finisca: il JSON si salva solo alla fine.
            while True:
                time.sleep(15)
                if not state['running'] and not vivo['scelta'] and time.time() - vivo['ping'] > 180:
                    os._exit(0)
        threading.Thread(target=sentinella, daemon=True).start()
    webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def render_pi():
    return (TEMPLATE.replace('/*PI*/false', 'true')
            .replace('<title>Catalogo Archivio</title>', '<title>Catalogo Archivio (Raspberry)</title>')
            .replace('</body></html>', PI_HTML + '</body></html>'))


def pi_server(port=8766, dati=None):
    """Server per il Raspberry. Conserva solo dati cifrati nel browser: qui non arriva
    mai né la chiave né il catalogo in chiaro. Ascolta solo su 127.0.0.1, perché
    dall'esterno si deve passare da un proxy HTTPS dentro una rete privata (es. `tailscale serve`,
    una VPN, un reverse proxy con certificato): le passkey vogliono l'HTTPS, e il catalogo
    non va esposto su Internet pubblico. Con Tailscale usare `serve`, non `funnel`: il Funnel
    lo pubblica su Internet."""
    import hashlib, hmac, re, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    dati = os.path.abspath(dati or os.path.join(HERE, 'dati'))
    os.makedirs(dati, mode=0o700, exist_ok=True)
    f_vault = os.path.join(dati, 'vault.json')
    f_cat = os.path.join(dati, 'catalogo.enc')
    pagina = render_pi().encode()
    scrittura = threading.Lock()
    MAX_VAULT, MAX_CAT = 64 * 1024, 300 * 1024 * 1024

    def salva(fn, b):
        # Prima il file nuovo completo, poi lo scambio: un'interruzione non lascia mai un file a metà.
        # La versione precedente resta in .prec per un ripensamento.
        tmp = fn + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(b)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(fn):
            shutil.copyfile(fn, fn + '.prec')
        os.replace(tmp, fn)

    def leggi_vault():
        try:
            with open(f_vault) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def vault_valido(v):
        return (isinstance(v, dict) and v.get('v') == 1 and isinstance(v.get('prfSalt'), str)
                and isinstance(v.get('wraps'), list) and 0 < len(v['wraps']) <= 50
                and all(isinstance(w, dict) and w.get('kind') in ('passkey', 'frase', 'invito') for w in v['wraps'])
                and any(w['kind'] == 'frase' for w in v['wraps'])
                and isinstance(v.get('writeHash'), str) and re.fullmatch(r'[0-9a-f]{64}', v['writeHash']))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype='application/json'):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith(('text', 'application/json')) else ''))
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(b)

        def errore(self, code, msg):
            self.send(code, json.dumps(dict(error=msg)))

        def corpo(self, massimo):
            try:
                n = int(self.headers.get('Content-Length', ''))
            except ValueError:
                return None
            if n < 0 or n > massimo:
                return None
            return self.rfile.read(n)

        def token_ok(self):
            v = leggi_vault()
            t = self.headers.get('X-Token', '')
            return bool(v) and hmac.compare_digest(hashlib.sha256(t.encode()).hexdigest(), v['writeHash'])

        def do_GET(self):
            if self.path in ('/', '/index.html'):
                self.send(200, pagina, 'text/html')
            elif self.path == '/api/vault':
                with scrittura:
                    v = leggi_vault()
                    if v:
                        # Un invito scaduto e mai usato sparisce dal file: da lì in poi il suo
                        # codice non apre più niente, anche se qualcuno l'ha ancora in mano.
                        ora = time.time() * 1000
                        tieni = [w for w in v['wraps'] if w.get('kind') != 'invito'
                                 or (isinstance(w.get('scade'), (int, float)) and w['scade'] > ora)]
                        if len(tieni) != len(v['wraps']):
                            v['wraps'] = tieni
                            salva(f_vault, json.dumps(v).encode())
                self.send(200, json.dumps(v)) if v else self.errore(404, 'Cassaforte non ancora creata')
            elif self.path == '/api/catalogo':
                if not os.path.exists(f_cat):
                    return self.errore(404, 'Catalogo vuoto')
                with open(f_cat, 'rb') as f:
                    self.send(200, f.read(), 'application/octet-stream')
            else:
                self.errore(404, 'Non trovato')

        def do_POST(self):
            # Creazione della cassaforte: solo la prima volta. Il Content-Type obbligatorio
            # costringe i browser al preflight CORS, così un altro sito non può farlo al posto tuo.
            if self.path != '/api/vault':
                return self.errore(404, 'Non trovato')
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.errore(415, 'Serve JSON')
            b = self.corpo(MAX_VAULT)
            try:
                v = json.loads(b) if b else None
            except ValueError:
                v = None
            if not vault_valido(v):
                return self.errore(400, 'Cassaforte non valida')
            with scrittura:
                if leggi_vault():
                    return self.errore(409, 'La cassaforte esiste già')
                salva(f_vault, json.dumps(v).encode())
            self.send(200, '{}')

        def do_PUT(self):
            if self.path not in ('/api/vault', '/api/catalogo'):
                return self.errore(404, 'Non trovato')
            if not self.token_ok():
                return self.errore(403, 'Chiave di scrittura errata')
            if self.path == '/api/vault':
                b = self.corpo(MAX_VAULT)
                try:
                    v = json.loads(b) if b else None
                except ValueError:
                    v = None
                # Si possono aggiungere dispositivi, non cambiare la chiave di scrittura.
                if not vault_valido(v) or v['writeHash'] != leggi_vault()['writeHash']:
                    return self.errore(400, 'Cassaforte non valida')
                with scrittura:
                    salva(f_vault, json.dumps(v).encode())
            else:
                b = self.corpo(MAX_CAT)
                if not b or len(b) < 29:  # 12 di IV + 16 di tag GCM + almeno 1 byte
                    return self.errore(400, 'Catalogo non valido')
                with scrittura:
                    salva(f_cat, b)
            self.send(200, '{}')

    srv = ThreadingHTTPServer(('127.0.0.1', port), H)
    print('Catalogo cifrato su http://127.0.0.1:%d, dati in %s' % (port, dati), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


TEMPLATE = r'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Catalogo Archivio</title>
<style>
:root{--bg:#fff;--fg:#1c1c1e;--mut:#6e6e73;--line:#e3e3e6;--card:#f5f5f7;--acc:#0a66d9;--warn:#d9480f;--ok:#2b8a3e}
@media(prefers-color-scheme:dark){:root{--bg:#161618;--fg:#f2f2f3;--mut:#9a9aa0;--line:#2e2e32;--card:#222226;--acc:#5aa2ff;--warn:#ff8a5c;--ok:#69db7c}}
*{box-sizing:border-box}body{margin:0;font:14px -apple-system,system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:12px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
h1{font-size:16px;margin:0 12px 0 0}
button,input,select{font:inherit;color:inherit;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 12px}
button{cursor:pointer}button.on{background:var(--acc);color:#fff;border-color:var(--acc)}
input[type=search]{min-width:260px;flex:1}
main{padding:16px;max-width:1200px;margin:auto}
a{color:var(--fg);text-decoration:none}a:hover{text-decoration:underline}.warn,a.warn{color:var(--warn)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}
.card{background:var(--card);border-radius:12px;padding:14px}
.bar{height:8px;background:var(--line);border-radius:4px;overflow:hidden;margin:8px 0 4px}.bar i{display:block;height:100%;background:var(--ok)}
.bar i.hi{background:var(--warn)}
.mut{color:var(--mut);font-size:12px}table{width:100%;border-collapse:collapse}
td,th{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--mut);font-weight:500;font-size:12px}
.tag{display:inline-block;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:1px 7px;margin:1px 3px 1px 0;font-size:12px}
.num{text-align:right;white-space:nowrap}.path{word-break:break-all}.warn{color:var(--warn);font-weight:600}
#drop{border:2px dashed var(--line);border-radius:12px;padding:14px;text-align:center;color:var(--mut);margin-bottom:14px}
.ac{border:1px solid var(--line);border-radius:12px;margin-bottom:8px;background:var(--card)}
.ac>summary{display:flex;gap:12px;align-items:center;padding:12px 14px;cursor:pointer;list-style:none}
.ac>summary::-webkit-details-marker{display:none}
.ac>summary::before{content:'\25B8';color:var(--mut);transition:transform .15s}
.ac[open]>summary::before{transform:rotate(90deg)}
.ac .t{min-width:160px}.ac>summary .bar{width:140px;margin:0;flex:none}.ac>summary .mut{margin-left:auto;text-align:right}
.ac>.body{padding:0 14px 12px}.ac.sub{border:0;border-radius:0;background:none;margin:0}.ac.sub>summary{padding:6px 0}
.ac.sub>.body{padding:0 0 0 22px}.ac.sub>summary .mut{margin-left:auto}
.leaf{display:flex;justify-content:space-between;gap:12px;padding:6px 0 6px 18px;border-top:1px solid var(--line)}
.ac.sub>summary{border-top:1px solid var(--line)}
@media(max-width:640px){.ac>summary{flex-wrap:wrap}.ac>summary .bar{width:100%;order:3}}
.grid4{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px;align-items:start}
.grid4 .ac{margin:0}.grid4 .ac>summary{flex-wrap:wrap;gap:6px 10px}
.grid4 .ac>summary .t{min-width:0;width:calc(100% - 20px)}.grid4 .ac>summary .bar{width:100%;order:3;margin:2px 0}
.grid4 .ac>summary .mut{margin-left:0;text-align:left;order:4;font-size:12px}
.grid4 .ac.sub>summary{flex-wrap:nowrap}.grid4 .ac.sub>summary .mut{margin-left:auto;text-align:right;order:0}
</style></head><body>
<header><h1>Catalogo Archivio</h1>
<button data-t="dischi" class="on">Dischi</button><button data-t="sfoglia">Sfoglia</button><button data-t="cerca">Cerca</button><button data-t="dopp">Doppioni</button>
<input type="search" id="q" placeholder="Cerca progetto, cartella o file..."><button id="csv">Esporta CSV</button></header>
<main><div id="scan" class="card" style="display:none;margin-bottom:14px"></div><div id="drop">Trascina qui altri file .json di scansione per aggiungerli</div><div id="view"></div></main>
<script>
let DISKS=/*DATA*/[];
let tab='dischi';
const $=s=>document.querySelector(s),V=$('#view');
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=b=>{const u=['B','KB','MB','GB','TB'];let i=0;while(b>=1024&&i<4){b/=1024;i++}return b.toFixed(i>1?1:0)+' '+u[i]};
const day=t=>t?new Date(t*1000).toISOString().slice(0,10):'';
const norm=s=>s.toLowerCase().normalize('NFD').replace(/[^a-z0-9]/g,'');
let rows=[];
let openD=new Set();let lay='grid';try{lay=localStorage.getItem('lay')||'grid'}catch(e){}
function kids(d,P){
 const par=p=>p.includes('/')?p.slice(0,p.lastIndexOf('/')):'';
 const ds=d.dirs.filter(x=>par(x[0])===P).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
 const fs=d.files.filter(x=>par(x[0])===P).sort((a,b)=>b[1]-a[1]);
 const nm=x=>x[0].split('/').pop();
 return ds.map(x=>{const has=d.dirs.some(y=>par(y[0])===x[0])||d.files.some(y=>par(y[0])===x[0]);
  const meta=d.light?'':`<span class="mut">${fmt(x[1])} &middot; ${x[2]} file</span>`;
  return has?`<details class="ac sub" data-d="${esc(d.name)}" data-p="${esc(x[0])}"><summary><span>📁 ${esc(nm(x))}</span>${meta}</summary><div class="body"></div></details>`
   :`<div class="leaf"><span>📁 ${esc(nm(x))}</span>${meta}</div>`}).join('')
  +fs.map(x=>`<div class="leaf mut"><span>${esc(nm(x))}</span><span>${fmt(x[1])}</span></div>`).join('');
}
function dischi(){
 rows=[];DISKS.forEach(d=>d.dirs.forEach(x=>rows.push([d.name,x[0],x[1],x[2],day(x[3])])));
 if(!DISKS.length){V.innerHTML='<p class="mut">Nessun disco. Trascina i file JSON qui sopra.</p>';return}
 V.innerHTML='<p class="mut"><a href="#" id="expall">Apri tutti</a> &middot; <a href="#" id="colall">Chiudi tutti</a> &middot; Vista: <a href="#" data-lay="grid" class="'+(lay==='grid'?'warn':'')+'">griglia</a> / <a href="#" data-lay="list" class="'+(lay==='list'?'warn':'')+'">lista</a></p><div class="'+(lay==='grid'?'grid4':'')+'">'+DISKS.map(d=>{const p=d.used/d.total*100;
  const n=d.dirs.filter(x=>!x.includes||!x[0].includes('/')).length;
  return `<details class="ac" data-d="${esc(d.name)}" ${openD.has(d.name)?'open':''}><summary><span class="t"><b>${esc(d.name)}</b>${d.light?' <span class="tag">solo cartelle</span>':''}</span>
  <span class="bar"><i class="${p>90?'hi':''}" style="width:${p}%"></i></span><span class="mut">${fmt(d.used)} / ${fmt(d.total)} &middot; liberi <b>${fmt(d.free)}</b> (${p.toFixed(0)}%)</span></summary>
  <div class="body">${openD.has(d.name)?kids(d,''):''}<p class="mut" style="margin:8px 0 0">scansionato il ${day(d.scanned)} &middot; <a href="#" data-open="${esc(d.name)}">apri in Sfoglia &rsaquo;</a></p></div></details>`}).join('')+'</div>';
}
document.addEventListener('toggle',e=>{const t=e.target;if(!t.matches||!t.matches('details.ac'))return;
 const d=DISKS.find(x=>x.name===t.dataset.d);if(!d)return;
 if(!t.classList.contains('sub')){if(t.open)openD.add(d.name);else openD.delete(d.name)}
 const b=t.querySelector(':scope>.body');
 if(t.open&&!b.dataset.f){b.dataset.f=1;const h=kids(d,t.classList.contains('sub')?t.dataset.p:'');
  if(t.classList.contains('sub'))b.innerHTML=h;else b.insertAdjacentHTML('afterbegin',h)}},true);
document.addEventListener('click',e=>{const t=e.target;
 if(t.dataset&&t.dataset.lay){e.preventDefault();lay=t.dataset.lay;try{localStorage.setItem('lay',lay)}catch(x){}dischi()}
 if(t.id==='expall'){e.preventDefault();document.querySelectorAll('details.ac:not(.sub)').forEach(x=>x.open=true)}
 if(t.id==='colall'){e.preventDefault();document.querySelectorAll('details.ac').forEach(x=>x.open=false)}});
function cerca(){
 const q=$('#q').value.trim().toLowerCase();
 if(!q){V.innerHTML='<p class="mut">Scrivi il nome di un progetto nella casella di ricerca.</p>';rows=[];return}
 const words=q.split(/\s+/);const hit=s=>words.every(w=>s.toLowerCase().includes(w));
 const out=[];
 DISKS.forEach(d=>{d.dirs.forEach(x=>{if(hit(x[0]))out.push({disk:d.name,p:x[0],s:x[1],c:x[2],m:x[3],dir:1})});
  d.files.forEach(x=>{if(hit(x[0]))out.push({disk:d.name,p:x[0],s:x[1],c:0,m:x[2],dir:0})})});
 out.sort((a,b)=>b.dir-a.dir||b.s-a.s);
 const lim=out.slice(0,400);
 rows=out.map(o=>[o.disk,o.p,o.s,o.c,day(o.m),o.dir?'cartella':'file']);
 const byDisk={};out.filter(o=>o.dir).forEach(o=>byDisk[o.disk]=(byDisk[o.disk]||0)+1);
 V.innerHTML=`<p class="mut">${out.length} risultati ${Object.keys(byDisk).map(k=>`<span class="tag">${esc(k)}</span>`).join('')}${out.length>400?' (mostrati i primi 400)':''}</p>
 <table><tr><th>Disco</th><th>Percorso</th><th class="num">Dimensione</th><th class="num">File</th><th>Modifica</th></tr>
 ${lim.map(o=>`<tr><td><span class="tag">${esc(o.disk)}</span></td><td class="path">${o.dir?'📁 ':''}${esc(o.p)}</td><td class="num">${fmt(o.s)}</td><td class="num">${o.dir?o.c:''}</td><td>${day(o.m)}</td></tr>`).join('')}</table>`;
}
function dopp(){
 const g={};
 DISKS.forEach(d=>d.dirs.forEach(x=>{const lv=x[0].split('/').length;if(lv>2)return;
  const base=x[0].split('/').pop();const k=norm(base);if(k.length<3)return;
  (g[k]=g[k]||[]).push({disk:d.name,p:x[0],s:x[1],c:x[2],base})}));
 const min=1e8;const list=[];
 for(const k in g){const a=g[k].filter(x=>x.s>=min);const discs=new Set(a.map(x=>x.disk));
  if(a.length>1&&discs.size>1){const mx=Math.max(...a.map(x=>x.s));const tot=a.reduce((t,x)=>t+x.s,0);
   const sim=a.every(x=>Math.abs(x.s-mx)/mx<0.05);list.push({a,waste:tot-mx,sim,name:a[0].base})}}
 list.sort((x,y)=>y.waste-x.waste);
 const files={};
 DISKS.forEach(d=>d.files.forEach(x=>{if(x[1]<5e6)return;const k=x[0].split('/').pop().toLowerCase()+'|'+x[1];(files[k]=files[k]||[]).push([d.name,x[0],x[1]])}));
 const fl=Object.values(files).filter(a=>new Set(a.map(x=>x[0])).size>1).sort((a,b)=>b[0][2]*b.length-a[0][2]*a.length).slice(0,150);
 rows=[];list.forEach(l=>l.a.forEach(x=>rows.push([x.disk,x.p,x.s,x.c,l.sim?'identica':'simile'])));
 V.innerHTML=`<h3>Cartelle con lo stesso nome su dischi diversi (&gt;100 MB)</h3>
 <p class="mut">Spazio recuperabile stimato: <b>${fmt(list.filter(l=>l.sim).reduce((t,l)=>t+l.waste,0))}</b> (solo quelle con dimensione quasi uguale)</p>
 <table><tr><th>Cartella</th><th>Dove</th><th class="num">Spreco</th></tr>${list.slice(0,200).map(l=>`<tr><td><b>${esc(l.name)}</b><br>${l.sim?'<span class="warn">probabile doppione</span>':'<span class="mut">dimensioni diverse</span>'}</td>
 <td>${l.a.map(x=>`<div class="path"><span class="tag">${esc(x.disk)}</span>${esc(x.p)} <span class="mut">${fmt(x.s)}, ${x.c} file</span></div>`).join('')}</td><td class="num">${fmt(l.waste)}</td></tr>`).join('')}</table>
 <h3>File grandi uguali (nome + dimensione) su dischi diversi (&gt;5 MB)</h3>
 <table>${fl.map(a=>`<tr><td>${a.map(x=>`<div class="path"><span class="tag">${esc(x[0])}</span>${esc(x[1])}</div>`).join('')}</td><td class="num">${fmt(a[0][2])}</td></tr>`).join('')||'<tr><td class="mut">Nessuno trovato</td></tr>'}</table>`;
}

let br={disk:null,path:''};
function setTab(t){tab=t;document.querySelectorAll('[data-t]').forEach(x=>x.classList.toggle('on',x.dataset.t===t));render()}
function sfoglia(){
 if(!br.disk||!DISKS.find(d=>d.name===br.disk)){
  V.innerHTML='<p class="mut">Scegli un disco da sfogliare:</p>'+DISKS.map(d=>`<button data-open="${esc(d.name)}" style="margin:3px 6px 3px 0">${esc(d.name)}</button>`).join('');rows=[];return}
 const d=DISKS.find(x=>x.name===br.disk),P=br.path,par=p=>p.includes('/')?p.slice(0,p.lastIndexOf('/')):'';
 const q=$('#q').value.trim().toLowerCase();
 const ds=d.dirs.filter(x=>par(x[0])===P&&(!q||x[0].toLowerCase().includes(q))).sort((a,b)=>b[1]-a[1]);
 const fs=d.files.filter(x=>par(x[0])===P&&(!q||x[0].toLowerCase().includes(q))).sort((a,b)=>b[1]-a[1]);
 const parts=P?P.split('/'):[];
 const crumbs=[`<a href="#" data-go="">${esc(d.name)}</a>`].concat(parts.map((n,i)=>`<a href="#" data-go="${esc(parts.slice(0,i+1).join('/'))}">${esc(n)}</a>`)).join(' / ');
 const here=P?d.dirs.find(x=>x[0]===P):null;
 const nm=x=>x[0].split('/').pop();
 rows=[...ds.map(x=>[d.name,x[0],x[1],x[2],day(x[3]),'cartella']),...fs.map(x=>[d.name,x[0],x[1],'',day(x[2]),'file'])];
 V.innerHTML=`<p><button data-disks="1">&lsaquo; Dischi</button> ${crumbs}</p>
 <p class="mut">${here?fmt(here[1])+', '+here[2]+' file in questa cartella &middot; ':''}${ds.length} cartelle, ${fs.length} file mostrati${parts.length>=3?' &middot; i livelli piu profondi non sono catalogati':''}</p>
 <table><tr><th>Nome</th><th class="num">Dimensione</th><th class="num">File</th><th>Modifica</th></tr>
 ${ds.map(x=>`<tr><td class="path">📁 <a href="#" data-go="${esc(x[0])}">${esc(nm(x))}</a></td><td class="num">${d.light?'–':fmt(x[1])}</td><td class="num">${d.light?'':x[2]}</td><td>${d.light?'':day(x[3])}</td></tr>`).join('')}
 ${fs.map(x=>`<tr><td class="path mut">${esc(nm(x))}</td><td class="num">${fmt(x[1])}</td><td></td><td>${day(x[2])}</td></tr>`).join('')}</table>`;
}
document.addEventListener('click',e=>{const t=e.target.closest('[data-open],[data-go],[data-disks]');if(!t)return;e.preventDefault();
 if(t.dataset.open!==undefined){br={disk:t.dataset.open,path:''};setTab('sfoglia')}
 else if(t.dataset.go!==undefined){br.path=t.dataset.go;render()}
 else{br.disk=null;render()}});
function render(){({dischi,sfoglia,cerca,dopp})[tab]()}
document.querySelectorAll('[data-t]').forEach(b=>b.onclick=()=>{tab=b.dataset.t;document.querySelectorAll('[data-t]').forEach(x=>x.classList.toggle('on',x===b));render()});
$('#q').oninput=()=>{if(tab==='sfoglia'){render();return}if(tab!=='cerca'){tab='cerca';document.querySelectorAll('[data-t]').forEach(x=>x.classList.toggle('on',x.dataset.t==='cerca'))}render()};
$('#csv').onclick=()=>{const t=rows.map(r=>r.map(c=>'"'+String(c).replace(/"/g,'""')+'"').join(',')).join('\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['﻿'+t],{type:'text/csv'}));a.download='catalogo.csv';a.click()};
addEventListener('dragover',e=>e.preventDefault());
addEventListener('drop',e=>{e.preventDefault();[...e.dataTransfer.files].filter(f=>f.name.endsWith('.json')).forEach(f=>f.text().then(t=>{
 const d=JSON.parse(t);DISKS=DISKS.filter(x=>x.name!==d.name);DISKS.push(d);render();if(window.onDisksChanged)onDisksChanged()}))});
render();
const PI=/*PI*/false;
if(location.protocol.startsWith('http')&&!PI){initScan()}
async function initScan(){
 const box=$('#scan');box.style.display='block';
 const info=await (await fetch('/api/info')).json();APPMODE=info.app;
 const vols=await (await fetch('/api/volumes')).json();
 box.innerHTML='<b>Scansiona un disco</b> <span class="mut">(collegato a questo computer)</span><label style="margin-left:10px"><input type="checkbox" id="light"> solo cartelle (leggero, per dischi delicati)</label><div id="vols" style="margin-top:8px"></div><div id="prog" class="mut" style="margin-top:8px"></div>'
  +(info.app?'<p class="mut" style="margin:10px 0 0">'+(info.cartella?'Catalogo mostrato: <b>'+esc(info.cartella)+'</b> &middot; <a href="#" id="apri">apri cartella</a>':'A ogni scansione ti chiedo in che cartella salvare il file .json')+' &middot; <a href="#" id="esci">Esci dall\'app</a></p>':'');
 $('#vols').innerHTML=vols.map(v=>`<button data-p="${esc(v[0])}" style="margin:2px 6px 2px 0">${esc(v[1])}</button>`).join('')+'<button id="other">Altra cartella...</button>';
 if(info.app){
  const post=p=>fetch(p,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  if($('#apri'))$('#apri').onclick=e=>{e.preventDefault();post('/api/apri')};
  $('#esci').onclick=async e=>{e.preventDefault();await post('/api/esci').catch(()=>{});document.body.innerHTML='<main><p>App chiusa. Puoi chiudere questa scheda.</p></main>'};
  setInterval(()=>fetch('/api/ping').catch(()=>{}),30000)}
 document.querySelectorAll('#vols [data-p]').forEach(b=>b.onclick=()=>go(b.dataset.p));
 $('#other').onclick=()=>{const p=prompt('Percorso completo della cartella da scansionare');if(p)go(p)};
 poll();
}
let saw=false,APPMODE=false;
async function go(path){
 saw=true;
 if(APPMODE)$('#prog').textContent='Scegli dove salvare il file nella finestra che si è aperta...';
 const r=await fetch('/api/scan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path,light:$('#light').checked})});
 if(!r.ok){$('#prog').textContent=(await r.json()).error;return}
 poll();
}
async function poll(){
 const s=await (await fetch('/api/status')).json();const p=$('#prog');
 if(s.running){saw=true;const pc=s.used?Math.min(99,s.bytes/s.used*100):0;const el=s.now-s.started;const eta=pc>1?el*(100-pc)/pc:0;
 p.textContent='Scansione di '+s.disk+': '+s.files+' file, circa '+pc.toFixed(0)+'%'+(eta?', mancano ~'+(eta>3600?(eta/3600).toFixed(1)+' ore':Math.ceil(eta/60)+' min'):'');setTimeout(poll,1000)}
 else if(s.done){if(s.error){p.textContent='Errore: '+s.error}else if(saw){p.textContent='Fatto: '+s.disk+' salvato in '+s.saved;saw=false;setTimeout(()=>location.reload(),1500)}else{p.textContent='Ultima scansione completata: '+s.disk+(s.saved?' \u2192 '+s.saved:'')}}
}
</script></body></html>'''

# Aggiunto in fondo alla pagina solo sul Raspberry. Tutta la crittografia avviene qui, nel browser:
# il server riceve e restituisce solo byte cifrati.
#
# Schema: una chiave casuale K (32 byte) cifra il catalogo. K è salvata sul server "imbustata"
# più volte: una per ogni passkey (chiave ricavata dall'impronta con l'estensione PRF) e una
# con la frase di recupero (PBKDF2). Da K si ricava anche il gettone di scrittura: chi non
# sa aprire il catalogo non può nemmeno sovrascriverlo.
PI_HTML = r'''
<div id="lock" style="position:fixed;inset:0;background:var(--bg);z-index:10;display:flex;align-items:center;justify-content:center;padding:20px">
<div class="card" style="max-width:480px;width:100%"><h2 style="margin-top:0">🔒 Catalogo Archivio</h2><div id="lk">Caricamento...</div><p id="lkerr" class="warn"></p></div></div>
<div id="pidlg" style="display:none;position:fixed;inset:0;background:#0009;z-index:11;align-items:center;justify-content:center;padding:20px">
<div class="card" id="pidlgc" style="max-width:580px;width:100%;max-height:90vh;overflow:auto"></div></div>
<input type="file" id="pifile" accept=".json,application/json" multiple style="display:none">
<script>
(()=>{
const $=s=>document.querySelector(s);
const enc=new TextEncoder();
const b64=u=>{const a=new Uint8Array(u);let s='';for(let i=0;i<a.length;i+=0x8000)s+=String.fromCharCode(...a.subarray(i,i+0x8000));return btoa(s)};
const unb64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const rnd=n=>crypto.getRandomValues(new Uint8Array(n));
const hex=u=>[...new Uint8Array(u)].map(x=>x.toString(16).padStart(2,'0')).join('');
const escH=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const AES={name:'AES-GCM',length:256};
const ITER=600000;
let VAULT=null,KRAW=null,KEY=null,TOKEN=null,dirty=false,savedAt=0;

async function hkdf(raw,info){return crypto.subtle.importKey('raw',raw,'HKDF',false,['deriveKey','deriveBits']).then(b=>({b,info:enc.encode(info)}))}
async function hkdfKey(raw,info){const h=await hkdf(raw,info);return crypto.subtle.deriveKey({name:'HKDF',hash:'SHA-256',salt:new Uint8Array(0),info:h.info},h.b,AES,false,['encrypt','decrypt'])}
async function hkdfHex(raw,info){const h=await hkdf(raw,info);return hex(await crypto.subtle.deriveBits({name:'HKDF',hash:'SHA-256',salt:new Uint8Array(0),info:h.info},h.b,256))}
async function seal(key,data,aad){const iv=rnd(12);const ct=new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:enc.encode(aad)},key,data));
 const out=new Uint8Array(12+ct.length);out.set(iv);out.set(ct,12);return out}
async function unseal(key,buf,aad){buf=new Uint8Array(buf);return new Uint8Array(await crypto.subtle.decrypt({name:'AES-GCM',iv:buf.subarray(0,12),additionalData:enc.encode(aad)},key,buf.subarray(12)))}
async function gz(u8,dir){return new Uint8Array(await new Response(new Blob([u8]).stream().pipeThrough(dir?new CompressionStream('gzip'):new DecompressionStream('gzip'))).arrayBuffer())}

// Frase di recupero: 24 caratteri senza quelli che si confondono (0/O, 1/I), 120 bit.
const ALF='ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const normFrase=s=>s.toUpperCase().replace(/[^A-Z0-9]/g,'');
const nuovaFrase=()=>[...rnd(24)].map(x=>ALF[x%32]).join('').match(/.{4}/g).join('-');
async function chiaveFrase(frase,salt,iter){const b=await crypto.subtle.importKey('raw',enc.encode(normFrase(frase)),'PBKDF2',false,['deriveKey']);
 return crypto.subtle.deriveKey({name:'PBKDF2',salt,iterations:iter,hash:'SHA-256'},b,AES,false,['encrypt','decrypt'])}

// Codice d'invito: 20 caratteri casuali (100 bit), quindi basta HKDF: non serve rallentare
// gli attacchi come per la frase, che invece è più corta da trascrivere e vale per sempre.
const nuovoCodice=()=>[...rnd(20)].map(x=>ALF[x%32]).join('').match(/.{4}/g).join('-');
async function chiaveInvito(codice,salt){const b=await crypto.subtle.importKey('raw',enc.encode(normFrase(codice)),'HKDF',false,['deriveKey']);
 return crypto.subtle.deriveKey({name:'HKDF',hash:'SHA-256',salt,info:enc.encode('kek-invito')},b,AES,false,['encrypt','decrypt'])}
const ora=()=>Date.now();
const data=t=>new Date(t).toLocaleString('it-IT',{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});
const inviti=()=>VAULT.wraps.filter(w=>w.kind==='invito'&&w.scade>ora());
const copia=VAULT_=>JSON.parse(JSON.stringify(VAULT_));
async function salvaVault(nv){await api('PUT','/api/vault',JSON.stringify(nv),'application/json');VAULT=nv}

function dispositivo(){const u=navigator.userAgent;
 const b=/Edg\//.test(u)?'Edge':/Firefox\//.test(u)?'Firefox':/Chrome\//.test(u)?'Chrome':/Safari\//.test(u)?'Safari':'Browser';
 const s=/iPhone/.test(u)?'iPhone':/iPad/.test(u)?'iPad':/Android/.test(u)?'Android':/Mac/.test(u)?(navigator.maxTouchPoints>1?'iPad':'Mac'):/Windows/.test(u)?'Windows':'altro';
 return b+' su '+s}
const passkeys=()=>VAULT.wraps.filter(w=>w.kind==='passkey');

async function nuovaPasskey(){
 const c=await navigator.credentials.create({publicKey:{
  rp:{name:'Catalogo Archivio HD',id:location.hostname},
  user:{id:rnd(16),name:'Catalogo Archivio HD',displayName:'Catalogo Archivio HD'},
  challenge:rnd(32),pubKeyCredParams:[{type:'public-key',alg:-7},{type:'public-key',alg:-257}],
  authenticatorSelection:{residentKey:'required',userVerification:'required'},
  excludeCredentials:passkeys().map(w=>({type:'public-key',id:unb64(w.id)})),
  extensions:{prf:{}}}});
 const p=c.getClientExtensionResults().prf;
 if(!p||!p.enabled)throw new Error('Questo browser non sa ricavare una chiave dall\'impronta (PRF). Usa Chrome o Safari aggiornati, non il browser integrato di altre app.');
 return b64(c.rawId)}

async function chiaveImpronta(ids){
 const a=await navigator.credentials.get({publicKey:{challenge:rnd(32),rpId:location.hostname,userVerification:'required',
  allowCredentials:ids.map(id=>({type:'public-key',id:unb64(id)})),extensions:{prf:{eval:{first:unb64(VAULT.prfSalt)}}}}});
 const r=a.getClientExtensionResults().prf;
 if(!r||!r.results||!r.results.first)throw new Error('Il browser non ha restituito la chiave dall\'impronta: qui serve la frase di recupero.');
 return{id:b64(a.rawId),kek:await hkdfKey(r.results.first,'kek-passkey')}}

async function usaChiave(kraw){KRAW=kraw;KEY=await hkdfKey(kraw,'cifratura-catalogo');TOKEN=await hkdfHex(kraw,'scrittura')}

async function api(method,path,body,type){
 const h={};if(TOKEN)h['X-Token']=TOKEN;if(type)h['Content-Type']=type;
 const r=await fetch(path,{method,headers:h,body,cache:'no-store'});
 if(!r.ok&&r.status!==404){let m='errore '+r.status;try{m=(await r.json()).error||m}catch(e){}throw new Error('Raspberry: '+m)}
 return r}

const testoErr=e=>e.name==='NotAllowedError'?'Impronta annullata o scaduta: riprova.':e.name==='InvalidStateError'?'Questo dispositivo ha già un\'impronta registrata per il catalogo.':(e.message||String(e));
function errore(e){console.error(e);$('#lkerr').textContent=testoErr(e)}
function lk(html){$('#lkerr').textContent='';$('#lk').innerHTML=html}

function schermataBlocco(){
 lk(`<p>Il catalogo è cifrato. Si apre solo con la tua impronta.</p>
 <p><button id="sblocca" class="on" style="font-size:16px;padding:10px 18px">Sblocca con impronta</button></p>
 <p class="mut"><a href="#" id="usafrase">Usa la frase di recupero</a> &middot; <a href="#" id="hoinvito">Ho un codice d'invito</a></p>`);
 $('#sblocca').onclick=()=>sbloccaImpronta().catch(errore);
 $('#usafrase').onclick=e=>{e.preventDefault();schermataFrase()};
 $('#hoinvito').onclick=e=>{e.preventDefault();schermataInvito('')}}

function schermataInvito(codice){
 lk(`<p><b>Invito al catalogo.</b> Registra la tua impronta: da quel momento entrerai con quella. Il codice vale una sola volta.</p>
 <p><input id="codinv" autocomplete="off" autocapitalize="characters" spellcheck="false" style="width:100%;font-family:ui-monospace,monospace" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX" value="${escH(codice)}"></p>
 <p><button id="okinv" class="on" style="font-size:16px;padding:10px 18px">Registra la mia impronta</button> <a href="#" id="indietro" class="mut">indietro</a></p>`);
 $('#okinv').onclick=()=>accettaInvito($('#codinv').value).catch(errore);
 $('#indietro').onclick=e=>{e.preventDefault();history.replaceState(null,'',location.pathname);schermataBlocco()}}

async function accettaInvito(codice){
 if(normFrase(codice).length!==20)throw new Error('Il codice ha 20 caratteri (trattini esclusi).');
 let w=null,kraw=null;
 for(const x of inviti()){try{kraw=await unseal(await chiaveInvito(codice,unb64(x.salt)),unb64(x.w),'chiave');w=x;break}catch(e){}}
 if(!w)throw new Error('Codice non valido, già usato o scaduto: chiedi un nuovo invito.');
 await usaChiave(kraw);
 // L'invito si consuma solo a impronta registrata: se Touch ID fallisce, il link vale ancora.
 const id=await nuovaPasskey();const {kek}=await chiaveImpronta([id]);
 const nv=copia(VAULT);
 nv.wraps=nv.wraps.filter(x=>x.id!==w.id);
 nv.wraps.push({kind:'passkey',id,label:w.label+' – '+dispositivo(),added:ora(),w:b64(await seal(kek,kraw,'chiave'))});
 await salvaVault(nv);
 history.replaceState(null,'',location.pathname);
 await apri()}

function dialogo(html){$('#pidlgc').innerHTML=html;$('#pidlg').style.display='flex'}
$('#pidlg').addEventListener('click',e=>{if(e.target.id==='pidlg'||e.target.closest('[data-chiudi]'))$('#pidlg').style.display='none'});

function accessi(){
 const righe=VAULT.wraps.map(w=>{
  const tipo=w.kind==='passkey'?'🔑 Impronta':w.kind==='frase'?'📝 Frase di recupero':'✉️ Invito in attesa';
  const nome=w.kind==='frase'?'solo tua, su carta':w.label||'';
  const info=w.kind==='invito'?(w.scade>ora()?'scade il '+data(w.scade):'scaduto'):w.added?'dal '+data(w.added):'';
  const rm=w.kind==='frase'?'':`<button data-rm="${escH(w.id)}">${w.kind==='invito'?'Annulla':'Rimuovi'}</button>`;
  return `<tr><td>${tipo}<br><b>${escH(nome)}</b></td><td class="mut">${info}</td><td class="num">${rm}</td></tr>`}).join('');
 dialogo(`<h3 style="margin-top:0">Chi può aprire il catalogo</h3><table>${righe}</table>
 <p class="mut">Chi ha un accesso vede tutto il catalogo e può aggiornarlo. Rimuoverlo gli impedisce di riaprirlo da lì in poi, non cancella quello che ha già visto.</p>
 <p><button id="invita" class="on">Invita una persona...</button> <button id="questo">+ Questo dispositivo</button> <button data-chiudi>Chiudi</button></p>`);
 $('#invita').onclick=()=>invita().catch(e=>alert(testoErr(e)));
 $('#questo').onclick=aggiungiDispositivo;
 $('#pidlgc').querySelectorAll('[data-rm]').forEach(b=>b.onclick=()=>rimuovi(b.dataset.rm).catch(e=>alert(testoErr(e))))}

async function rimuovi(id){
 const w=VAULT.wraps.find(x=>x.id===id);if(!w)return;
 if(!confirm((w.kind==='invito'?'Annullare l\'invito per "':'Rimuovere l\'accesso "')+w.label+'"?'))return;
 const nv=copia(VAULT);nv.wraps=nv.wraps.filter(x=>x.id!==id);
 await salvaVault(nv);accessi()}

async function invita(){
 const nome=prompt('Nome di chi inviti (comparirà nell\'elenco accessi):','');
 if(nome===null)return;
 const label=nome.trim().slice(0,60)||'Invitato',codice=nuovoCodice(),salt=rnd(16),scade=ora()+24*3600e3;
 const nv=copia(VAULT);
 nv.wraps.push({kind:'invito',id:'inv-'+b64(rnd(9)),label,added:ora(),scade,salt:b64(salt),w:b64(await seal(await chiaveInvito(codice,salt),KRAW,'chiave'))});
 await salvaVault(nv);
 // Il codice sta dopo il #: i browser non lo mandano al server, quindi non finisce in nessun log.
 const link=location.origin+location.pathname+'#invito='+normFrase(codice);
 dialogo(`<h3 style="margin-top:0">Invito per ${escH(label)}</h3>
 <p>Mandagli questo link. Vale <b>una sola volta</b>, fino al ${data(scade)}:</p>
 <p style="font:13px ui-monospace,monospace;word-break:break-all;background:var(--bg);padding:10px;border-radius:8px;user-select:all">${escH(link)}</p>
 <p class="mut">Oppure il codice, da scrivere in "Ho un codice d'invito": <b style="font-family:ui-monospace,monospace">${codice}</b><br>
 Deve poter raggiungere questo server e usare un browser con passkey PRF (es. Chrome). Mandalo su un canale privato: chi lo apre per primo entra al suo posto.</p>
 <p><button id="copialink" class="on">Copia link</button> <button data-chiudi>Chiudi</button></p>`);
 $('#copialink').onclick=()=>navigator.clipboard.writeText(link).then(()=>$('#copialink').textContent='Copiato')}

function schermataFrase(){
 lk(`<p>Scrivi la frase di recupero (maiuscole e trattini non contano).</p>
 <p><input id="frase" autocomplete="off" autocapitalize="characters" spellcheck="false" style="width:100%;font-family:ui-monospace,monospace" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"></p>
 <p><button id="okfrase" class="on">Sblocca</button> <a href="#" id="indietro" class="mut">indietro</a></p>`);
 $('#frase').focus();
 $('#okfrase').onclick=()=>sbloccaFrase($('#frase').value).catch(errore);
 $('#frase').onkeydown=e=>{if(e.key==='Enter')$('#okfrase').click()};
 $('#indietro').onclick=e=>{e.preventDefault();schermataBlocco()}}

function schermataCrea(){
 lk(`<p>Prima apertura: crea la cassaforte del catalogo su questo Raspberry.</p>
 <p class="mut">Ti chiederà l'impronta due volte (registrazione e prima apertura), poi ti mostrerà una frase di recupero da conservare.</p>
 <p><button id="crea" class="on" style="font-size:16px;padding:10px 18px">Crea con impronta</button></p>`);
 $('#crea').onclick=()=>crea().catch(errore)}

async function crea(){
 VAULT={v:1,prfSalt:b64(rnd(32)),wraps:[]};
 const id=await nuovaPasskey();
 const {kek}=await chiaveImpronta([id]);
 const kraw=rnd(32);await usaChiave(kraw);
 VAULT.wraps.push({kind:'passkey',id,label:dispositivo(),added:Date.now(),w:b64(await seal(kek,kraw,'chiave'))});
 const frase=nuovaFrase(),salt=rnd(16);
 VAULT.wraps.push({kind:'frase',salt:b64(salt),iter:ITER,added:Date.now(),w:b64(await seal(await chiaveFrase(frase,salt,ITER),kraw,'chiave'))});
 VAULT.writeHash=hex(await crypto.subtle.digest('SHA-256',enc.encode(TOKEN)));
 const t=TOKEN;TOKEN=null;  // la creazione non vuole il gettone
 await api('POST','/api/vault',JSON.stringify(VAULT),'application/json');TOKEN=t;
 lk(`<p><b>Frase di recupero</b>: serve se perdi l'impronta o cambi dispositivo.</p>
 <p style="font:600 18px ui-monospace,monospace;letter-spacing:1px;background:var(--bg);padding:12px;border-radius:8px;text-align:center;user-select:all">${frase}</p>
 <p class="mut">Scrivila su carta o nel gestore password. Non viene salvata da nessuna parte: senza impronta e senza frase il catalogo sul Raspberry non si apre più (i JSON originali restano sul Mac).</p>
 <p><button id="copia">Copia</button> <button id="fatto" class="on">L'ho salvata, continua</button></p>`);
 $('#copia').onclick=()=>navigator.clipboard.writeText(frase).then(()=>$('#copia').textContent='Copiata');
 $('#fatto').onclick=()=>apri().catch(errore)}

async function sbloccaImpronta(){
 const ids=passkeys().map(w=>w.id);
 if(!ids.length)throw new Error('Nessuna impronta registrata: usa la frase di recupero.');
 const {id,kek}=await chiaveImpronta(ids);
 const w=passkeys().find(x=>x.id===id);
 if(!w)throw new Error('Impronta non riconosciuta per questo catalogo.');
 await usaChiave(await unseal(kek,unb64(w.w),'chiave'));
 await apri()}

async function sbloccaFrase(frase){
 if(normFrase(frase).length!==24)throw new Error('La frase ha 24 caratteri (trattini esclusi).');
 $('#lkerr').textContent='Verifica in corso...';
 for(const w of VAULT.wraps.filter(x=>x.kind==='frase')){
  try{await usaChiave(await unseal(await chiaveFrase(frase,unb64(w.salt),w.iter),unb64(w.w),'chiave'));await apri();return}catch(e){}
 }
 throw new Error('Frase non corretta.')}

async function apri(){
 const r=await api('GET','/api/catalogo');
 if(r.status===404){DISKS=[];savedAt=0}
 else{const j=JSON.parse(new TextDecoder().decode(await gz(await unseal(KEY,await r.arrayBuffer(),'catalogo'),false)));DISKS=j.disks||[];savedAt=j.saved||0}
 $('#lock').style.display='none';barra();render()}

async function salva(){
 const b=$('#pisalva');b.disabled=true;b.textContent='Cifro e salvo...';
 try{
  const plain=enc.encode(JSON.stringify({v:1,saved:Date.now(),disks:DISKS}));
  await api('PUT','/api/catalogo',await seal(KEY,await gz(plain,true),'catalogo'),'application/octet-stream');
  savedAt=Date.now();dirty=false}
 catch(e){alert('Salvataggio non riuscito: '+e.message)}
 b.disabled=false;stato()}

async function aggiungiDispositivo(){
 if(!confirm('Registrare l\'impronta di questo dispositivo ('+dispositivo()+') per aprire il catalogo?'))return;
 try{
  const id=await nuovaPasskey();const {kek}=await chiaveImpronta([id]);
  const nv=JSON.parse(JSON.stringify(VAULT));
  nv.wraps.push({kind:'passkey',id,label:dispositivo(),added:Date.now(),w:b64(await seal(kek,KRAW,'chiave'))});
  await salvaVault(nv);alert('Fatto: da ora questo dispositivo si apre con l\'impronta.');if($('#pidlg').style.display==='flex')accessi()}
 catch(e){alert(testoErr(e))}}

function valido(d){return d&&typeof d.name==='string'&&Array.isArray(d.dirs)&&Array.isArray(d.files)&&d.total>0}
function stato(){const b=$('#pisalva');b.style.display=dirty?'':'none';b.textContent='Salva sul Raspberry';
 $('#pistato').textContent=dirty?'modifiche non salvate':savedAt?'salvato il '+new Date(savedAt).toLocaleString('it-IT'):'catalogo vuoto'}
function barra(){
 if($('#pibar'))return stato();
 $('header').insertAdjacentHTML('beforeend',`<span id="pibar" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
  <button id="picarica">Carica JSON...</button><button id="pisalva" class="on" style="display:none"></button>
  <span id="pistato" class="mut"></span><button id="piacc" title="Chi può aprire il catalogo, inviti">👥 Accessi</button><button id="piblocca">🔒 Blocca</button></span>`);
 $('#drop').textContent='Trascina qui i file .json delle scansioni (cartella catalogo del Mac), poi premi Salva sul Raspberry';
 $('#picarica').onclick=()=>$('#pifile').click();
 $('#pisalva').onclick=salva;
 $('#piacc').onclick=accessi;
 $('#piblocca').onclick=()=>{if(dirty&&!confirm('Ci sono modifiche non salvate. Bloccare lo stesso?'))return;dirty=false;location.reload()};
 stato()}
$('#pifile').onchange=async e=>{
 const scarti=[];
 for(const f of e.target.files){try{const d=JSON.parse(await f.text());if(!valido(d))throw 0;DISKS=DISKS.filter(x=>x.name!==d.name);DISKS.push(d)}catch(x){scarti.push(f.name)}}
 e.target.value='';DISKS.sort((a,b)=>a.name.localeCompare(b.name));render();onDisksChanged();
 if(scarti.length)alert('Non sono scansioni del catalogo: '+scarti.join(', '))};
window.onDisksChanged=()=>{if(!KEY)return;dirty=true;stato()};
addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue=''}});

(async()=>{
 try{
  if(!window.isSecureContext||!crypto.subtle)throw new Error('La pagina va aperta in HTTPS (es. tramite tailscale serve): le passkey non funzionano in HTTP.');
  const r=await api('GET','/api/vault');
  if(r.status===404)return schermataCrea();
  VAULT=await r.json();
  const m=location.hash.match(/invito=([A-Za-z0-9-]+)/);
  m?schermataInvito(m[1]):schermataBlocco()}
 catch(e){lk('');errore(e)}})();
})();
</script>'''

if __name__ == '__main__':
    a = sys.argv[1:]
    if getattr(sys, 'frozen', False):
        # App costruita con PyInstaller: senza console stdout/stderr sono None e ogni print
        # farebbe cadere la scansione. Su Mac il Finder può aggiungere argomenti (-psn_...).
        if sys.stdout is None:
            sys.stdout = open(os.devnull, 'w')
        if sys.stderr is None:
            sys.stderr = open(os.devnull, 'w')
        a = ['app']
    if a and a[0] == 'scan' and len(a) >= 2:
        depth = 3
        if '--depth' in a:
            depth = int(a[a.index('--depth') + 1])
        if '--solo-cartelle' in a:
            scan_light(a[1])
        else:
            scan(a[1], depth)
    elif a and a[0] == 'build':
        build()
    elif a and a[0] == 'serve':
        serve()
    elif a and a[0] == 'app':
        serve(app=True)
    elif a and a[0] == 'pi':
        porta = int(a[a.index('--porta') + 1]) if '--porta' in a else 8766
        pi_server(porta, a[a.index('--dati') + 1] if '--dati' in a else None)
    else:
        print(__doc__)
