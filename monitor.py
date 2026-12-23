"""Alert ntfy quando compare un nuovo vinile su shopde.arianagrande.com."""
import json, os, re, sys, urllib.request
import xml.etree.ElementTree as ET

SITE = "https://shopde.arianagrande.com"
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.json")
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9",
      "i": "http://www.google.com/schemas/sitemap-image/1.1"}
# shortcut: la pagina collezione e' dietro challenge Cloudflare, quindi i vinili
# si riconoscono da handle/caption della sitemap; se un vinile sfugge, allargare la regex.
VINYL = re.compile(r"(?<![a-z])(\d?lp|vinyl)(?![a-z])", re.I)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "vinyl-alert/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def vinyls(xml):
    """{url: titolo} dei prodotti vinile in una sitemap prodotti."""
    out = {}
    for u in ET.fromstring(xml).findall("s:url", NS):
        loc = u.findtext("s:loc", "", NS)
        cap = u.findtext("i:image/i:caption", "", NS)
        if "/products/" in loc and VINYL.search(loc + " " + cap):
            out[loc] = u.findtext("i:image/i:title", "", NS) or loc.rsplit("/", 1)[-1]
    return out


def notify(text, click=SITE):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print("[dry-run]", text, click)
        return
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=text.encode(),
                                 headers={"Title": "Ariana Grande shop", "Click": click, "Tags": "cd"})
    urllib.request.urlopen(req, timeout=30).close()


def main():
    index = ET.fromstring(get(f"{SITE}/sitemap.xml"))
    current = {}
    for loc in index.iterfind("s:sitemap/s:loc", NS):
        if loc.text.startswith(f"{SITE}/sitemap_products_"):  # solo lingua di default, niente /en/
            current.update(vinyls(get(loc.text)))
    if not current:
        sys.exit("nessun vinile trovato: sitemap cambiata o bloccata")

    if not os.path.exists(STATE):
        notify(f"Monitor attivo: {len(current)} vinili tracciati")
        seen = set(current)
    else:
        seen = set(json.load(open(STATE, encoding="utf-8")))
        for url in sorted(set(current) - seen):
            notify(f"Nuovo vinile: {current[url]}", url)
            seen.add(url)
    json.dump(sorted(seen), open(STATE, "w", encoding="utf-8"), indent=0)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        x = ('<urlset xmlns="%s" xmlns:image="%s">'
             '<url><loc>https://x/products/a-2lp-1</loc></url>'
             '<url><loc>https://x/products/b</loc><image:image><image:title>B</image:title>'
             '<image:caption>B LP 1</image:caption></image:image></url>'
             '<url><loc>https://x/products/help-shirt</loc><image:image>'
             '<image:caption>Help T-Shirt 2</image:caption></image:image></url>'
             '</urlset>') % (NS["s"], NS["i"])
        assert vinyls(x) == {"https://x/products/a-2lp-1": "a-2lp-1", "https://x/products/b": "B"}
        print("ok")
    else:
        main()
