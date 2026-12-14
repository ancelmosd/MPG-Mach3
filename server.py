"""Servidor ponte: celular (HTML) <-> Mach3 (COM).
Uso: pip install pywin32 cryptography   |   abra o Mach3   |   python server.py
No celular (mesmo Wi-Fi):
  1) http://IP-DO-PC:8080/cert   baixa o certificado (instalar uma única vez)
  2) https://IP-DO-PC:8443       abre o app e permite instalar (PWA)
"""
import datetime, ipaddress, json, math, os, socket, ssl, threading
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
try:
    import pythoncom, win32com.client
except ImportError:
    pythoncom = None

PORT = 8080         # http: download do certificado (e uso sem instalar)
# Se o app for aberto de um site (ex.: GitHub Pages), coloque o endereço aqui, sem a pasta:
ORIGENS_EXTRAS = []  # ex.: ["https://seuusuario.github.io"]
HTTPS_PORT = 8443   # https: necessário para instalar como app
BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = {  # somente estes arquivos são servidos (ca.key nunca sai do PC)
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/icon-maskable.png": ("icon-maskable.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/cert": ("ca.crt", "application/x-x509-ca-cert"),
}
# Códigos OEM do Mach3. CONFIRME no seu Mach3 (Config > Screen designer > botão > propriedades)
BTN = {"start": 1000, "hold": 1001, "stop": 1002, "reset": 1021,
       "refall": 1020, "rewind": 1004}
MDRO = {"X": 83, "Y": 84, "Z": 85, "A": 86}   # DROs de coordenada de máquina (confirme)
SOFT_BTN, SOFT_LED = 119, 23                   # botão e LED de Soft Limits (da sua tela do Mach3)
MACH_BTN, MACH_LED = 256, 16  # Machine Coords: botão e LED OEM da sua tela
# ---- aba Máquina: None = preencher com o código da sua tela (Screen Designer) ----
MQD = {"tool": 824, "diam": 822, "height": 823, "fropct": 821, "fro": 55, "feed": 818,
       "upm": 813, "upr": 58, "sropct": 74, "sov": 202, "speed": 817, "zinhv": 80}  # DROs
MQL = {"spindle": 813, "mist": 12, "flood": 13, "zinh": 52, "atz": 825}          # LEDs
MQB = {"spindle": 110, "mist": 114, "flood": 113, "zinh": 167,
       "fropct_dec": 109, "fropct_inc": 108,
       "sropct_reset": 183, "sropct_dec": 164, "sropct_inc": 163,
       "remember": 286, "return": 285}                                         # botões OEM
MQS = {"atz": 34, "fropct_reset": 14}                                            # botões "standard code"
MQSIM = {k: 0 for k in MQD}
SOFT = {"on": False}                           # usado só no modo simulação
DRO = {"X": 800, "Y": 801, "Z": 802, "A": 803}
GCODE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gcode")  # troque pela sua pasta de G-code
EXT = (".nc", ".tap", ".txt", ".gcode", ".ngc")
CUR = {"name": "", "lines": []}
LINE_OFFSET = 1  # ajuste se a linha destacada ficar adiantada/atrasada (0, 1, -1...)
SD_ARGS = None  # combinação que funcionou (cache)
SIM = {"X": 0.0, "Y": 0.0, "Z": 0.0, "A": 0.0}  # modo simulação (sem Mach3)

def mach():
    if pythoncom is None:
        return None
    pythoncom.CoInitialize()
    try:
        try: doc = win32com.client.GetActiveObject("Mach4.Document")
        except Exception: doc = win32com.client.Dispatch("Mach4.Document")
        global SD_ARGS
        o = doc._oleobj_; did = o.GetIDsOfNames("GetScriptDispatch")
        did = did[0] if isinstance(did, (list, tuple)) else did
        combos = [SD_ARGS] if SD_ARGS else [(l, f, a) for l in (0, 0x409) for f in (1, 2, 3) for a in ((), (0,), ("",), (1,))]
        for lcid, flags, args in combos:
            try:
                m = win32com.client.Dispatch(o.Invoke(did, lcid, flags, 1, *args))
                m.GetOEMDRO(800); SD_ARGS = (lcid, flags, args)
                return m
            except Exception:
                continue
        return None
    except Exception as e:
        print("Mach3:", e)
        return None

def moving(m):
    v = m.IsMoving   # no pywin32 dinâmico, sem argumentos já devolve o valor
    return bool(v() if callable(v) else v)

def getdro(m, n):
    try: return None if n is None else round(m.GetOEMDRO(n), 4)
    except Exception: return None

def led(m, n):
    try: return bool(m.GetOEMLed(n)) if n is not None else False
    except Exception: return False

def soft(m):
    try: return bool(m.GetOEMLed(SOFT_LED))
    except Exception: return False

def state():
    m = mach()
    if m is None:
        return {"ok": False, "dro": SIM, "mdro": SIM, "soft": SOFT["on"], "mq": MQSIM, "led": {}, "line": 0, "file": CUR["name"]}
    try:
        return {"ok": True, "moving": moving(m),
                "line": max(0, int(m.GetOEMDRO(816)) + LINE_OFFSET) if (int(m.GetOEMDRO(816)) > 0 or moving(m)) else 0, "file": CUR["name"],
                "dro": {a: round(m.GetOEMDRO(n), 4) for a, n in DRO.items()},
                "mdro": {a: round(m.GetOEMDRO(n), 4) for a, n in MDRO.items()},
                "soft": soft(m), "msync": MACH_BTN is not None,
                "mach": led(m, MACH_LED),
                "mq": {k: getdro(m, n) for k, n in MQD.items()},
                "led": {k: led(m, n) for k, n in MQL.items()}}
    except Exception:
        return {"ok": False, "dro": SIM, "mdro": SIM, "soft": SOFT["on"], "mq": MQSIM, "led": {}, "line": 0, "file": CUR["name"]}

def files():
    try: return sorted(f for f in os.listdir(GCODE_DIR) if f.lower().endswith(EXT))
    except OSError: return []

def load(name):
    name = os.path.basename(name)  # só arquivos da pasta GCODE_DIR
    p = os.path.join(GCODE_DIR, name)
    with open(p, errors="replace") as f:
        CUR["lines"] = f.read().splitlines()
    CUR["name"] = name
    m = mach()
    if m: m.LoadFile(p)

def command(c):
    m, t = mach(), c.get("t")
    if t == "btn":
        if c["n"] == "machcoords":
            if m and MACH_BTN is not None: m.DoOEMButton(MACH_BTN)
        elif c["n"] == "softlim":
            if m: m.DoOEMButton(SOFT_BTN)
            else: SOFT["on"] = not SOFT["on"]
        elif m and c["n"] in BTN: m.DoOEMButton(BTN[c["n"]])
    elif t == "setdro":
        k, v = c["k"], float(c["v"])
        if k in MQD and MQD[k] is not None:
            if m: m.SetOEMDRO(MQD[k], v)
            else: MQSIM[k] = v
    elif t == "setaxis":  # redefine a coordenada de trabalho; não move a máquina
        a, v = c.get("a"), float(c["v"])
        if a not in DRO or not math.isfinite(v): return
        if not m: SIM[a] = round(v, 4)
        elif not moving(m) and not led(m, MACH_LED): m.SetOEMDRO(DRO[a], v)
    elif t == "mqbtn":
        n = MQB.get(c["n"])
        if m and n is not None: m.DoOEMButton(n)
        elif m and MQS.get(c["n"]) is not None: m.DoButton(MQS[c["n"]])
    elif t == "load":
        load(c["name"])
    elif t == "zero":
        for a in c["axes"]:
            if m: m.SetOEMDRO(DRO[a], 0)
            else: SIM[a] = 0.0
    elif t == "goto0":
        if m: m.Code("G0 X0 Y0")
    elif t == "jog":  # passo relativo; ignora se a máquina ainda está se movendo
        a, d, f = c["axis"], float(c["dist"]), min(float(c.get("feed", 1000)), 5000)
        if abs(d) > 100: return
        if m:
            if c.get("cont") and moving(m): return
            m.Code("G91 G1 %s%.4f F%d" % (a, d, f)); m.Code("G90")
        else:
            SIM[a] = round(SIM[a] + d, 4)

def origin_ok(origin, host):
    """Aceita a própria página e apps abertos de outro PC da rede local (várias máquinas)."""
    if origin in ORIGENS_EXTRAS: return True
    u = urlsplit(origin)
    if u.netloc == host: return True
    try: ip = ipaddress.ip_address(u.hostname or "")
    except ValueError: return False
    return any(ip in n for n in PRIVATE)

class H(BaseHTTPRequestHandler):
    timeout = 30  # não deixa conexão parada prender uma thread
    def log_message(self, *a): pass
    def _send(self, body, ctype="application/json", code=200):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin")
        if origin and origin_ok(origin, self.headers.get("Host", "")):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers(); self.wfile.write(body)
    def do_OPTIONS(self):  # consulta que o navegador faz antes de um site acessar a rede local
        origin = self.headers.get("Origin", "")
        ok = origin_ok(origin, self.headers.get("Host", ""))
        self.send_response(204 if ok else 403)
        if ok:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/state":
            self._send(json.dumps(state()).encode())
        elif path == "/code":
            self._send(json.dumps({"name": CUR["name"], "lines": CUR["lines"], "files": files()}).encode())
        elif path in STATIC:
            name, ctype = STATIC[path]
            try:
                with open(os.path.join(BASE, name), "rb") as f: body = f.read()
            except OSError:
                return self._send(b"arquivo nao encontrado", "text/plain", 404)
            self._send(body, ctype)
        else:
            self._send(b"nao encontrado", "text/plain", 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        origin = self.headers.get("Origin")
        if origin and not origin_ok(origin, self.headers.get("Host", "")):  # bloqueia sites externos
            self.rfile.read(n)
            return self._send(b"{}", code=403)
        try: command(json.loads(self.rfile.read(n)))
        except Exception as e: print("erro:", e)
        self._send(b"{}")

PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")]

def local_ips():
    """IPs de rede local do PC; o da rota principal vem primeiro."""
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("10.255.255.255", 1))  # não envia nada
            found.append(u.getsockname()[0])
    except OSError: pass
    try: found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError: pass
    found.append("127.0.0.1")
    return [ip for ip in dict.fromkeys(found) if any(ipaddress.ip_address(ip) in n for n in PRIVATE)]

def make_certs(ips):
    """Cria a autoridade local (uma vez) e o certificado do servidor (a cada início, caso o IP mude)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    p = lambda n: os.path.join(BASE, n)
    now = datetime.datetime.now(datetime.timezone.utc)
    day = datetime.timedelta(days=1)
    new_key = lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = lambda cn: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    pem = serialization.Encoding.PEM
    def save(file, data):
        with open(p(file), "wb") as f: f.write(data)
    def save_key(file, key):
        save(file, key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    def usage(sign_certs):
        return x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=not sign_certs,
                             data_encipherment=False, key_agreement=False, key_cert_sign=sign_certs,
                             crl_sign=sign_certs, encipher_only=False, decipher_only=False)

    if os.path.exists(p("ca.crt")) and os.path.exists(p("ca.key")):
        with open(p("ca.crt"), "rb") as f: ca = x509.load_pem_x509_certificate(f.read())
        with open(p("ca.key"), "rb") as f: ca_key = serialization.load_pem_private_key(f.read(), None)
    else:
        ca_key = new_key()
        # a autoridade só vale para endereços de rede local
        limits = [x509.IPAddress(n) for n in PRIVATE] + [x509.DNSName("localhost")]
        ca_name = name("Mach3 Remoto CA %s" % socket.gethostname()[:30])  # distingue um PC do outro
        ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - day).not_valid_after(now + 3650 * day)
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(usage(True), critical=True)
              .add_extension(x509.NameConstraints(limits, None), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        save_key("ca.key", ca_key); save("ca.crt", ca.public_bytes(pem))

    key = new_key()
    san = [x509.IPAddress(ipaddress.ip_address(i)) for i in ips] + [x509.DNSName("localhost")]
    crt = (x509.CertificateBuilder().subject_name(name("Mach3 Remoto")).issuer_name(ca.subject)
           .public_key(key.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now - day).not_valid_after(now + 396 * day)
           .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
           .add_extension(usage(False), critical=True)
           .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
           .add_extension(x509.SubjectAlternativeName(san), critical=False)
           .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
           .sign(ca_key, hashes.SHA256()))
    save_key("server.key", key); save("server.crt", crt.public_bytes(pem))
    return p("server.crt"), p("server.key")

if __name__ == "__main__":
    ips = local_ips()
    ip = ips[0]
    try:
        crt, key = make_certs(ips)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        secure = ThreadingHTTPServer(("0.0.0.0", HTTPS_PORT), H)
        # o aperto de mão TLS roda na thread de cada conexão, sem travar as outras
        secure.socket = ctx.wrap_socket(secure.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=secure.serve_forever, daemon=True).start()
        print("Certificado (só na 1a vez): http://%s:%d/cert" % (ip, PORT))
        print("App no celular:             https://%s:%d" % (ip, HTTPS_PORT))
    except ImportError:
        print("Sem HTTPS (rode: pip install cryptography). O app não poderá ser instalado.")
        print("Abra no celular: http://%s:%d" % (ip, PORT))
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
