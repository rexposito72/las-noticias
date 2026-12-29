#!/usr/bin/env python3
"""Lector de noticias: lee los RSS y escribe site/index.html cifrado con contraseña.

La contraseña llega en la variable NEWS_PASSWORD. Necesita: pip install cryptography

  python3 build.py          edición de hoy
  python3 build.py --demo   página de muestra, sin conexión
"""

import base64, hashlib, html, json, os, re, sys, unicodedata, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote, urljoin, urlsplit

HOURS = 24  # noticias de las últimas 24 horas
MINIMUM = 20  # si hay menos, completa con anteriores (hasta 72 horas)
MAXIMUM = 100  # tope por medio
VISIBLE = 20  # a la vista; el resto, con el botón "Más noticias"
MAX_CHARS = 280  # longitud máxima de la entradilla


def bing(site, *sections, lang="es-es", cc="es"):
    """Bing News RSS: titular, entradilla y enlace directo. Unas 12 por consulta."""
    return [
        f"https://www.bing.com/news/search?q={quote('site:' + site + x)}&format=rss"
        f"&setlang={lang}&cc={cc}&qft=interval%3d%227%22"
        for x in ("",) + sections
    ]


def google(site, lang="es", country="ES"):
    """Google News RSS: solo titulares."""
    return [
        f"https://news.google.com/rss/search?q={quote(f'site:{site} when:1d')}"
        f"&hl={lang}&gl={country}&ceid={country}:{lang}"
    ]


def efe(category):
    """efe.com funciona con WordPress.com, que ofrece esta API pública."""
    return (
        "https://public-api.wordpress.com/rest/v1.1/sites/efe.com/posts/"
        f"?category={category}&number=100&fields=title,URL,date,excerpt,content"
    )


# Nombre, etiqueta, canales propios, canales para completar.
# De izquierda a derecha según eurotopics.net; a igual etiqueta, según el CIS (estudio 3511).
OUTLETS = [
    (
        "Agencia EFE",
        "agencia-nacional",
        [efe("espana")],
        bing("efe.com", "/espana", "/economia") + google("efe.com/espana"),
    ),
    (
        "elDiario.es",
        "izquierda",
        ["https://www.eldiario.es/rss/"],
        bing("eldiario.es", "/politica", "/internacional", "/economia") + google("eldiario.es"),
    ),
    (
        "El País",
        "centro-izquierda",
        ["https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada"],
        bing("elpais.com", "/espana", "/internacional", "/economia") + google("elpais.com"),
    ),
    (
        "El Periódico",
        "centro-izquierda",
        [],  # su RSS dejó de funcionar en septiembre de 2026
        bing("elperiodico.com", "/es/politica", "/es/internacional", "/es/economia", "/es/sociedad", "/es/barcelona")
        + google("elperiodico.com"),
    ),
    (
        "20minutos",
        "liberal",
        ["https://www.20minutos.es/rss/"],
        bing("20minutos.es", "/nacional", "/internacional") + google("20minutos.es"),
    ),
    (
        "La Vanguardia",
        "liberal-conservador",
        ["https://www.lavanguardia.com/rss/home.xml"],
        bing("lavanguardia.com", "/politica", "/internacional", "/economia") + google("lavanguardia.com"),
    ),
    (
        "El Confidencial",
        "liberal-conservador",
        ["https://rss.elconfidencial.com/espana/"],
        bing("elconfidencial.com", "/espana", "/mundo", "/economia") + google("elconfidencial.com"),
    ),
    (
        "El Mundo",
        "conservador",
        ["https://e00-elmundo.uecdn.es/elmundo/rss/portada.xml"],
        bing("elmundo.es", "/espana", "/internacional", "/economia") + google("elmundo.es"),
    ),
    (
        "La Razón",
        "conservador",
        ["https://www.larazon.es/?outputType=xml"],
        bing("larazon.es", "/espana", "/internacional", "/economia") + google("larazon.es"),
    ),
    (
        "ABC",
        "conservador",
        ["https://www.abc.es/rss/2.0/portada/"],
        bing("abc.es", "/espana", "/internacional", "/economia") + google("abc.es"),
    ),
    (
        "El Español",
        "derecha",
        ["https://www.elespanol.com/rss/"],
        bing("elespanol.com", "/espana", "/mundo", "/invertia") + google("elespanol.com"),
    ),
    (
        "Reuters",
        "agencia-internacional",
        [],  # Reuters no publica RSS
        bing(
            "reuters.com",
            "/world",
            "/business",
            "/markets",
            "/technology",
            "/legal",
            "/sustainability",
            lang="en-us",
            cc="us",
        )
        + google("reuters.com", "en", "US"),
    ),
]


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; lector-rss/1.0)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, */*",
        },
    )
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
    return cut[: end + 1] if end > 110 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def when(s):
    for f in (parsedate_to_datetime, lambda x: datetime.fromisoformat(x.replace("Z", "+00:00"))):
        try:
            d = f((s or "").strip())
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, IndexError):
            pass
    return None


def plain(s):
    """Texto sin tildes ni signos, para detectar repetidas."""
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if c.isalnum())


def parse(data, url):
    """Devuelve [(titular, entradilla, enlace, fecha)] en el orden del canal."""
    if "public-api.wordpress.com" in url:
        return parse_wordpress(data)
    is_google, is_bing = "news.google.com" in url, "bing.com/news" in url
    out = []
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
        link = urljoin(url, link or f.get("guid", "").strip())
        if is_bing:  # Bing envuelve el enlace del medio
            link = parse_qs(urlsplit(link).query).get("url", [link])[0]
        title = clean(f.get("title"))
        if is_google:
            title = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", title)
        lead = "" if is_google else clean(f.get("description") or f.get("summary")) or clean(f.get("encoded"))
        out.append(
            (title, tidy(lead), link, when(f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date")))
        )
    return out


def parse_wordpress(data):
    out = []
    for p in json.loads(data).get("posts", []):
        out.append(
            (
                clean(p.get("title")),
                tidy(clean(p.get("excerpt")) or clean(p.get("content"))),
                p.get("URL") or "",
                when(p.get("date")),
            )
        )
    return out


def tidy(s):
    s = re.sub(r"^.{0,70}?\(EFE\)\s*\.?\s*[-–—]\s*", "", s)  # "Madrid, 29 dic (EFE).- "
    s = re.sub(r"\s*(\[(…|\.\.\.)\]|\.\.\.)$", "…", s)
    return shorten(s)


def choose(items, now):
    """Quita repetidas, vídeos y notas de prensa; deja las últimas 24 h o, al menos, 20."""
    seen, good = {}, []
    for title, lead, link, date in items:
        u = urlsplit(link)
        keys = {plain(title)[:45], u.netloc + u.path.rstrip("/")}
        lead = "" if plain(lead) == plain(title) else lead
        if (
            not title
            or u.scheme not in ("http", "https")
            or re.match(r"/(video|press-releases)/", u.path)
            or (date and now - date > timedelta(hours=72))
        ):
            continue
        same = next((seen[k] for k in keys if k in seen), None)
        if same is None:
            same = len(good)
            good.append((title, lead, link, date))
        elif lead and not good[same][1]:  # repetida: gana la que trae entradilla
            good[same] = (title, lead, link, good[same][3])
        seen.update({k: same for k in keys})
    recent = [i for i in good if not i[3] or now - i[3] <= timedelta(hours=HOURS)]
    if len(recent) < MINIMUM:
        older = sorted((i for i in good if i not in recent), key=lambda i: i[3], reverse=True)
        recent += older[: MINIMUM - len(recent)]
    return recent[:MAXIMUM]


def load(outlet, now):
    name, _, own, extra = outlet
    main, more = [], []

    def read(u, into):
        try:
            got = parse(fetch(u), u)
            print(f"ok     {name}: {len(got)}  {u}")
            into += got
        except Exception as e:  # un canal caído no debe parar la edición
            print(f"fallo  {name}: {u}  {type(e).__name__}: {e}")

    def total():
        more.sort(key=lambda i: i[3] or now, reverse=True)
        return choose(main + more, now)

    def fresh():
        return sum(1 for i in total() if not i[3] or now - i[3] <= timedelta(hours=HOURS))

    for u in own:
        read(u, main)
    for u in extra:  # completa solo si faltan noticias del día
        last_resort = "news.google.com" in u  # solo da titulares
        if len(total()) < MINIMUM if last_resort else fresh() < 2 * MINIMUM:
            read(u, more)
    result = total()
    print(f"TOTAL  {name}: {len(result)} noticias, {sum(1 for i in result if i[1])} con entradilla")
    return name, [i[:3] for i in result]


CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:#f2f0ed;color:#292827;font:18px/1.5 Charter,"Bitstream Charter","Iowan Old Style",Georgia,"Noto Serif",serif}
.w{max-width:42rem;margin-inline:auto;padding-inline:20px}
a,button{color:inherit;font:inherit;text-decoration:none;background:none;border:0;border-radius:0;padding:0;cursor:pointer}
a:hover,.end button:hover{text-decoration:underline;text-underline-offset:.15em}
:focus-visible{outline:2px solid #292827;outline-offset:3px}
[hidden]{display:none!important}
header{display:flex;align-items:center;justify-content:space-between;padding-block:24px 14px;border-bottom:2px solid #292827}
h1{font-size:clamp(2.2rem,10.5vw,3.4rem);line-height:1;letter-spacing:-.02em;margin:0}
#b{width:44px;height:44px;margin-right:-10px;display:grid;place-items:center}
#b path{fill:none;stroke:#292827;stroke-width:2}
#b[aria-expanded=false] .x,#b[aria-expanded=true] .l{display:none}
#menu a,h2{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 8px}
#menu a{padding-block:11px;border-bottom:1px solid #292827}
#menu a[aria-current]{font-weight:700}
#menu span,h2 span{margin-left:auto;font-size:.9rem;font-weight:400;white-space:nowrap}
h2{font-size:1.6rem;line-height:1.15;margin:0;padding-block:12px 4px}
section{display:none}
section.on{display:block}
article{padding-block:16px;border-bottom:1px solid #292827}
h3{font-size:1.22rem;line-height:1.3;margin:0}
h3 a{display:block}
h3 a:visited{color:#6a6762}
p{margin:6px 0 0}
.more{display:block;width:100%;min-height:52px;border-bottom:1px solid #292827}
.end{display:grid;grid-template-columns:1fr auto 1fr;padding-block:14px 48px}
.end>*{min-height:44px;display:flex;align-items:center}
.end>:last-child{justify-content:flex-end}
"""


def slug(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def page(results):
    e = html.escape
    tags = {o[0]: o[1] for o in OUTLETS}
    names = [n for n, _ in results]
    menu = "".join(f'<a href="#{slug(n)}">{e(n)} <span>[{e(tags[n])}]</span></a>' for n in names)
    body = ""
    for i, (n, items) in enumerate(results):
        lang = ' lang="en"' if n == "Reuters" else ""
        body += f'<section id="s-{slug(n)}"><h2>{e(n)} <span>[{e(tags[n])}]</span></h2>'
        for j, (t, p, l) in enumerate(items):
            body += (
                f'<article{lang}{" hidden" if j >= VISIBLE else ""}>'
                f'<h3><a href="{e(l)}" rel="noreferrer">{e(t)}</a></h3>'
                + (f"<p>{e(p)}</p>" if p else "")
                + "</article>"
            )
        if len(items) > VISIBLE:
            body += '<button class="more" type="button">Más noticias</button>'
        if not items:
            body += "<article><p>Hoy no se ha podido leer este medio.</p></article>"
        prev = f'<a href="#{slug(names[i - 1])}">Anterior</a>' if i else "<span></span>"
        nxt = f'<a href="#{slug(names[i + 1])}">Siguiente</a>' if i + 1 < len(names) else "<span></span>"
        body += (
            f'<nav class="end" aria-label="Cambiar de medio">{prev}'
            f'<button class="top" type="button">Arriba</button>{nxt}</nav></section>\n'
        )
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#f2f0ed">
<title>Las Noticias</title><style>{CSS}</style></head><body><div class="w">
<header><h1>Las Noticias</h1><button id="b" type="button" aria-label="Elegir medio" aria-expanded="false" aria-controls="menu"><svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><path class="l" d="M1 6h24M1 13h24M1 20h24"/><path class="x" d="M4 4l18 18M22 4L4 22"/></svg></button></header>
<nav id="menu" aria-label="Medios" hidden>{menu}</nav>
<main>{body}</main>
</div></body></html>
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
history.scrollRestoration="manual";
const b=Uint8Array.from(atob(D),c=>c.charCodeAt(0)),k=document.getElementById("k");
const open=async p=>{
  try{
    const m=await crypto.subtle.importKey("raw",new TextEncoder().encode(p),"PBKDF2",false,["deriveKey"]);
    const key=await crypto.subtle.deriveKey({name:"PBKDF2",hash:"SHA-256",salt:b.slice(0,16),iterations:N},m,{name:"AES-GCM",length:256},false,["decrypt"]);
    const t=new TextDecoder().decode(await crypto.subtle.decrypt({name:"AES-GCM",iv:b.slice(16,28)},key,b.slice(28)));
    try{sessionStorage.setItem("k",p)}catch{}
    document.documentElement.innerHTML=t.replace(/^[^]*?<html[^>]*>/,"");
    start();
  }catch{}
};
const $=q=>document.querySelector(q);
const menu=on=>{$("#menu").hidden=!on;$("main").hidden=on;$("#b").setAttribute("aria-expanded",on)};
const show=()=>{
  const id=location.hash.slice(1),s=document.getElementById("s-"+id)||$("section");
  document.querySelectorAll("section").forEach(x=>x.classList.toggle("on",x===s));
  document.querySelectorAll("#menu a").forEach(a=>a.hash==="#"+s.id.slice(2)?a.setAttribute("aria-current","page"):a.removeAttribute("aria-current"));
  menu(false);scrollTo(0,0);
};
const more=()=>{const s=$("section.on");s.querySelectorAll("article[hidden]").forEach(a=>a.hidden=false);s.querySelector(".more")?.remove()};
const start=()=>{
  show();
  addEventListener("hashchange",show);
  addEventListener("keydown",e=>{if(e.key==="Escape")menu(false)});
  document.addEventListener("click",e=>{
    const t=e.target;
    if(t.closest("#b"))menu($("#menu").hidden);
    else if(t.closest(".top"))scrollTo(0,0);
    else if(t.closest(".more"))more();
    else if(t.closest("#menu a")&&t.closest("a").hash===location.hash)menu(false);
  });
  // Al volver de un artículo, recupera el punto de lectura
  try{
    const p=JSON.parse(sessionStorage.getItem("p"));
    if(p&&p.h===location.hash&&performance.getEntriesByType("navigation")[0].type==="back_forward"){if(p.m)more();scrollTo(0,p.y)}
  }catch{}
  addEventListener("pagehide",()=>{try{sessionStorage.setItem("p",JSON.stringify({h:location.hash,y:scrollY,m:!$("section.on .more")}))}catch{}});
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


def demo():
    lead = "Entradilla de muestra: una o dos frases que resumen la noticia, tomadas del propio medio."
    kinds = [
        ("Titular de muestra con la longitud habitual de una noticia de portada en un diario nacional", lead),
        ("Titular de muestra corto", lead + " Algunas son más largas y ocupan cuatro o cinco líneas en el móvil."),
        (
            "Titular de muestra más largo, de los que incluyen una cita, dos puntos y una segunda parte: "
            "así se lee cuando ocupa varias líneas",
            lead,
        ),
        ("Otro titular de muestra de longitud media para ver el ritmo de la lista", lead),
    ]
    return [(o[0], [(*kinds[i % 4], f"https://example.com/{i}") for i in range(32)]) for o in OUTLETS]


def main():
    password = os.environ.get("NEWS_PASSWORD", "").strip()
    if not password:
        sys.exit("Falta la contraseña: crea el secreto NEWS_PASSWORD en el repositorio.")
    now = datetime.now(timezone.utc)
    if "--demo" in sys.argv:
        results = demo()
    else:
        with ThreadPoolExecutor(6) as ex:
            results = list(ex.map(lambda o: load(o, now), OUTLETS))
        if not any(items for _, items in results):
            sys.exit("Ningún medio disponible: se conserva la edición anterior.")
    os.makedirs("site", exist_ok=True)
    with open("site/index.html", "w", encoding="utf-8") as fh:
        fh.write(lock(page(results), password))


if __name__ == "__main__":
    main()
