#!/usr/bin/env python3
"""Lector de noticias: lee los RSS y escribe site/index.html cifrado con contraseña.

La contraseña llega en la variable NEWS_PASSWORD. Necesita: pip install cryptography

  python3 build.py          edición de hoy
  python3 build.py --demo   página de muestra, sin conexión
"""
import base64, hashlib, html, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin

PER_OUTLET = 6      # noticias por medio
MAX_AGE_H = 36      # descarta lo más antiguo
MAX_CHARS = 280     # longitud máxima de la entradilla


def gnews(site, lang="es", country="ES"):
    """Respaldo: Google News RSS. Solo da titulares, sin entradilla."""
    q = quote(f"site:{site} when:1d")
    return (f"https://news.google.com/rss/search?q={q}"
            f"&hl={lang}&gl={country}&ceid={country}:{lang}")


# Nombre, etiqueta, direcciones por orden de preferencia: se usa la primera que funcione.
# Etiquetas: clasificación de eurotopics.net. Las agencias no llevan ideología.
OUTLETS = [
    ("Reuters", "agencia", [gnews("reuters.com", "en", "US")]),  # Reuters ya no publica RSS
    ("Agencia EFE", "agencia", ["https://efe.com/espana/feed/", gnews("efe.com/espana")]),
    ("El País", "centro-izquierda", ["https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada", gnews("elpais.com")]),
    ("elDiario.es", "izquierda", ["https://www.eldiario.es/rss/", gnews("eldiario.es")]),
    ("El Periódico", "centro-izquierda", ["https://www.elperiodico.com/es/rss/rss_portada.xml", gnews("elperiodico.com")]),
    ("20minutos", "liberal", ["https://www.20minutos.es/rss/", gnews("20minutos.es")]),
    ("La Vanguardia", "liberal-conservador", ["https://www.lavanguardia.com/rss/home.xml", gnews("lavanguardia.com")]),
    ("El Confidencial", "liberal-conservador", ["https://rss.elconfidencial.com/espana/", gnews("elconfidencial.com")]),
    ("El Mundo", "conservador", ["https://e00-elmundo.uecdn.es/elmundo/rss/portada.xml", gnews("elmundo.es")]),
    ("El Español", "derecha", ["https://www.elespanol.com/rss/", gnews("elespanol.com")]),
    ("ABC", "conservador", ["https://www.abc.es/rss/2.0/portada/", gnews("abc.es")]),
    ("La Razón", "conservador", ["https://www.larazon.es/?outputType=xml", gnews("larazon.es")]),
]


def fetch(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; lector-rss/1.0)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, */*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read(8_000_000)


def clean(s):
    s = html.unescape(s or "")
    s = re.sub(r"(?is)<(script|style|figure|figcaption)\b.*?</\1>", " ", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"\s+([.,;:!?»])", r"\1", s)


def shorten(s):
    if len(s) <= MAX_CHARS:
        return s
    cut = s[:MAX_CHARS]
    end = max(cut.rfind(p) for p in (". ", "? ", "! "))
    return cut[:end + 1] if end > 110 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def when(s):
    for f in (parsedate_to_datetime, lambda x: datetime.fromisoformat(x.replace("Z", "+00:00"))):
        try:
            d = f((s or "").strip())
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, IndexError):
            pass
    return None


def parse(data, url, now):
    google = "news.google.com" in url
    out, seen = [], set()
    for node in ET.fromstring(data.strip()).iter():
        if not isinstance(node.tag, str) or node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        f, link = {}, ""
        for c in node:
            if not isinstance(c.tag, str):
                continue
            ns, _, k = c.tag.rpartition("}")
            if "search.yahoo.com/mrss" in ns:
                continue  # títulos y pies de foto
            if k == "link" and c.get("rel", "alternate") == "alternate":
                link = link or c.get("href") or (c.text or "").strip()
            elif k != "link":
                f.setdefault(k, "".join(c.itertext()))
        title = clean(f.get("title"))
        if google:
            title = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", title)
        link = urljoin(url, link or f.get("guid", "").strip())
        date = when(f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date"))
        if (not title or not re.match(r"https?://", link) or title.lower() in seen
                or (date and now - date > timedelta(hours=MAX_AGE_H))):
            continue
        seen.add(title.lower())
        lead = "" if google else shorten(clean(f.get("description") or f.get("summary")))
        out.append((title, "" if lead == title else lead, link))
        if len(out) == PER_OUTLET:
            break
    return out


def load(outlet, now):
    name, _, urls = outlet
    for u in urls:
        try:
            items = parse(fetch(u), u, now)
            if items:
                print(f"ok     {name}: {len(items)}  {u}")
                return name, items
            print(f"vacío  {name}: {u}")
        except Exception as e:  # un medio caído no debe parar la edición
            print(f"fallo  {name}: {u}  {type(e).__name__}: {e}")
    return name, []


CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:#f2f0ed;color:#292827;font:18px/1.5 Charter,"Bitstream Charter","Iowan Old Style",Georgia,"Noto Serif",serif}
body>*{max-width:42rem;margin-inline:auto;padding-inline:20px}
h1{font-size:clamp(2.9rem,14vw,5rem);line-height:1;letter-spacing:-.02em;margin-block:0;padding-block:36px 28px}
a{color:inherit;text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:.15em}
a:focus-visible{outline:2px solid #292827;outline-offset:3px}
section{padding-bottom:44px}
h2{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 8px;font-size:1.6rem;line-height:1.15;margin:0;padding-block:10px 4px;border-top:6px solid #292827}
h2 span{margin-left:auto;font-size:.9rem;font-weight:400;white-space:nowrap}
article{padding-block:16px;border-bottom:1px solid #292827}
article:last-child{border:0}
h3{font-size:1.22rem;line-height:1.3;margin:0}
h3 a{display:block}
h3 a:visited{color:#5e5b57}
p{margin:6px 0 0}
footer{padding-bottom:48px;font-size:.95rem}
footer a{display:inline-block;padding-block:10px;text-decoration:underline}
"""


def page(results, note=""):
    e = html.escape
    tags = {n: t for n, t, _ in OUTLETS}
    body = ""
    for n, items in results:
        lang = ' lang="en"' if n == "Reuters" else ""
        body += f'<section><h2>{e(n)} <span>[{e(tags.get(n, ""))}]</span></h2><div{lang}>'
        for t, p, l in items:
            body += (f'<article><h3><a href="{e(l)}" rel="noreferrer">{e(t)}</a></h3>'
                     + (f"<p>{e(p)}</p>" if p else "") + "</article>")
        if not items:
            body += '<p lang="es">Hoy no se ha podido leer este medio.</p>'
        body += "</div></section>\n"
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#f2f0ed">
<title>Las Noticias</title><style>{CSS}</style></head><body>
<h1 id="top">Las Noticias</h1>
<main>{body}</main>
<footer>{note}Etiquetas según eurotopics.net<br><a href="#top">Arriba</a></footer>
</body></html>
"""


LOCK = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#f2f0ed">
<title>&#8203;</title><style>
:root{color-scheme:light}
body{margin:0;min-height:100vh;min-height:100svh;display:grid;place-items:center;background:#f2f0ed}
input{width:min(18rem,80vw);height:52px;padding:0 14px;border:2px solid #292827;border-radius:0;background:none;color:#292827;caret-color:#292827;font:18px Charter,"Bitstream Charter","Iowan Old Style",Georgia,"Noto Serif",serif;-webkit-appearance:none;appearance:none}
input:focus{outline:1px solid #292827}
input:-webkit-autofill{-webkit-text-fill-color:#292827;box-shadow:inset 0 0 0 99px #f2f0ed}
</style></head><body>
<form><input id="k" type="password" aria-label="Contraseña" autocomplete="current-password" enterkeyhint="go" autofocus></form>
<script>{
const D="@@DATA@@",N=@@ITER@@;
const b=Uint8Array.from(atob(D),c=>c.charCodeAt(0)),k=document.getElementById("k");
const open=async p=>{
  try{
    const m=await crypto.subtle.importKey("raw",new TextEncoder().encode(p),"PBKDF2",false,["deriveKey"]);
    const key=await crypto.subtle.deriveKey({name:"PBKDF2",hash:"SHA-256",salt:b.slice(0,16),iterations:N},m,{name:"AES-GCM",length:256},false,["decrypt"]);
    const t=new TextDecoder().decode(await crypto.subtle.decrypt({name:"AES-GCM",iv:b.slice(16,28)},key,b.slice(28)));
    try{sessionStorage.setItem("k",p)}catch{}
    document.documentElement.innerHTML=t.replace(/^[^]*?<html[^>]*>/,"");
    scrollTo(0,0);
  }catch{}
};
document.forms[0].addEventListener("submit",e=>{e.preventDefault();if(k.value)open(k.value)});
let s;try{s=sessionStorage.getItem("k")}catch{}
if(s)open(s);
}</script></body></html>
"""
ITER = 600_000


def lock(page_html, password):
    """AES-256-GCM con clave PBKDF2. Salida: sal (16) + nonce (12) + cifrado."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITER)
    data = salt + nonce + AESGCM(key).encrypt(nonce, page_html.encode(), None)
    return LOCK.replace("@@DATA@@", base64.b64encode(data).decode()).replace("@@ITER@@", str(ITER))


def main():
    password = os.environ.get("NEWS_PASSWORD", "").strip()
    if not password:
        sys.exit("Falta la contraseña: crea el secreto NEWS_PASSWORD en el repositorio.")
    now = datetime.now(timezone.utc)
    note = ""
    if "--demo" in sys.argv:
        note = "Muestra con texto de relleno. "
        results = [(n, [("Aquí irá el titular de la noticia, tal como lo publica el medio",
                         "" if n == "Reuters" else "Y aquí la entradilla: una o dos frases que resumen la noticia, "
                         "tomadas del RSS del propio medio.", "https://example.com/")] * 3) for n, _, _ in OUTLETS]
    else:
        with ThreadPoolExecutor(6) as ex:
            results = list(ex.map(lambda o: load(o, now), OUTLETS))
        if not any(items for _, items in results):
            sys.exit("Ningún medio disponible: se conserva la edición anterior.")
    os.makedirs("site", exist_ok=True)
    with open("site/index.html", "w", encoding="utf-8") as fh:
        fh.write(lock(page(results, note), password))


if __name__ == "__main__":
    main()
