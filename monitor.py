"""Alert ntfy per i vinili di shopde.arianagrande.com: nuovi, restock, cali di prezzo.

Fonte: endpoint UCP ufficiale del negozio (search_catalog), non scraping.
"""
import json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET

SITE = "https://shopde.arianagrande.com"
# Il negozio scarica questo profilo per identificare chi chiama. Fissato al commit:
# jsDelivr aggiorna @main con ore di ritardo. Se cambi ucp-profile.json, aggiorna lo SHA.
PROFILE = ("https://cdn.jsdelivr.net/gh/D3V1LSM/ari_restock"
           "@75bc2ac51eb2a8eac95dc7fa18e84402dabb7a4c/ucp-profile.json")
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9",
      "i": "http://www.google.com/schemas/sitemap-image/1.1"}
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
# shortcut: il catalogo non espone la collezione, quindi i vinili si riconoscono dal testo
# (LP, vinyl, 7"); se un vinile sfugge, allargare la regex.
VINYL = re.compile(r'(?<![a-z])(\d?lp|vinyl)(?![a-z])|\d["\u201d\u2033]', re.I)


def search(cursor=None):
    page = {"limit": 250}
    if cursor:
        page["cursor"] = cursor
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "search_catalog", "arguments": {
            "meta": {"ucp-agent": {"profile": PROFILE}},
            # available=False: include anche gli esauriti
            "catalog": {"filters": {"available": False}, "pagination": page}}}}
    req = urllib.request.Request(f"{SITE}/api/ucp/mcp", json.dumps(body).encode(), {
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "vinyl-alert/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    if "error" in d:
        raise RuntimeError(f"errore catalogo: {d['error']}")
    return json.loads(d["result"]["content"][0]["text"])


def search_retry(cursor=None, tries=3, wait=20):
    # il negozio ogni tanto risponde con un errore che passa da solo: riprova prima di fallire
    for n in range(1, tries + 1):
        try:
            return search(cursor)
        except Exception as e:
            print(f"tentativo {n}/{tries} fallito: {e}")
            if n == tries:
                raise
            time.sleep(wait)


def vinyls(products):
    """{url: {title, url, price (centesimi), available}} dei soli vinili."""
    out = {}
    for p in products:
        text = " ".join([p["handle"], p["title"], *(p.get("tags") or []),
                         *(m.get("alt_text") or "" for m in p.get("media") or [])])
        if VINYL.search(text):
            out[p["url"]] = {
                "title": p["title"], "url": p["url"],
                "price": min(v["price"]["amount"] for v in p["variants"]),
                "available": any(v["availability"]["available"] for v in p["variants"])}
    return out


def hidden():
    """Vinili della sitemap: pagine che esistono ma il catalogo puo' non mostrare.
    Prezzo e stock non sono leggibili: valgono come esauriti finche' non tornano in catalogo."""
    get = lambda u: urllib.request.urlopen(urllib.request.Request(
        u, headers={"User-Agent": "vinyl-alert/1.0"}), timeout=30).read()
    out = {}
    for sm in ET.fromstring(get(f"{SITE}/sitemap.xml")).iterfind("s:sitemap/s:loc", NS):
        if sm.text.startswith(f"{SITE}/sitemap_products_"):  # solo lingua di default
            out.update(sitemap_vinyls(get(sm.text)))
    return out


def sitemap_vinyls(xml):
    out = {}
    for u in ET.fromstring(xml).findall("s:url", NS):
        loc = u.findtext("s:loc", "", NS)
        title = u.findtext("i:image/i:title", "", NS)
        if "/products/" in loc and VINYL.search(
                " ".join([loc, title, u.findtext("i:image/i:caption", "", NS)])):
            out[loc] = {"title": title or loc.rsplit("/", 1)[-1], "url": loc,
                        "price": None, "available": False}
    return out


def changes(old, new):
    """Lista di (testo, url, priorita'). Aggiorna old sul posto."""
    out = []
    eur = lambda c: f"{c / 100:.2f} EUR" if c is not None else "prezzo non visibile"
    for pid, n in new.items():
        o = old.get(pid)
        if o is None:
            stato = ("disponibile" if n["available"] else
                     "esaurito" if n["price"] is not None else "non ancora in vendita")
            out.append((f"Nuovo vinile: {n['title']} - {eur(n['price'])} ({stato})", n["url"],
                        "urgent" if n["available"] else "default"))
        else:
            if n["price"] is None:  # nascosto: tieni l'ultimo prezzo noto
                n["price"] = o["price"]
            if n["available"] and not o["available"]:
                out.append((f"RESTOCK: {n['title']} - {eur(n['price'])}", n["url"], "urgent"))
            if None not in (n["price"], o["price"]) and n["price"] < o["price"]:
                out.append((f"Prezzo sceso: {n['title']} {eur(o['price'])} -> {eur(n['price'])}",
                            n["url"], "default"))
        old[pid] = n
    for pid in old.keys() - new.keys():
        # sparito dal catalogo = esaurito e nascosto; se torna, scatta il restock
        old[pid]["available"] = False
    return out


def notify(text, click=SITE, priority="default"):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print(f"[dry-run:{priority}]", text.encode("ascii", "replace").decode(), click)
        return
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=text.encode(), headers={
        "Title": "Ariana Grande shop", "Click": click, "Priority": priority, "Tags": "cd"})
    urllib.request.urlopen(req, timeout=30).close()


def main():
    products, cursor = [], None
    while True:
        d = search_retry(cursor)
        products += d.get("products") or []
        page = d.get("pagination") or {}
        cursor = page.get("cursor")
        if not (page.get("has_next_page") and cursor):
            break
    new = vinyls(products)
    if not new:
        # non salvare: segnerebbe tutto come esaurito
        sys.exit("nessun vinile nel catalogo: risposta cambiata o bloccata")
    try:
        new = {**hidden(), **new}  # il catalogo vince: ha prezzo e stock veri
    except Exception as e:
        # la sitemap e' un extra: se cade, restock e prezzi del catalogo continuano
        print("sitemap non letta:", e)

    if not os.path.exists(STATE):
        n_av = sum(v["available"] for v in new.values())
        notify(f"Monitor attivo: {len(new)} vinili tracciati, {n_av} disponibili")
        old = new
    else:
        old = json.load(open(STATE, encoding="utf-8"))
        if any(k.startswith("gid://") for k in old):
            # stato del vecchio formato (chiave = id): passa a chiave = url e registra
            # in silenzio i nascosti gia' esistenti, senza una notifica per ciascuno
            old = {v["url"]: v for v in old.values()}
            old.update({u: v for u, v in new.items() if u not in old and v["price"] is None})
        for text, url, prio in changes(old, new):
            notify(text, url, prio)
    json.dump(old, open(STATE, "w", encoding="utf-8"), indent=1, sort_keys=True)


def selftest():
    mk = lambda i, title, price, av, alt="": {
        "id": i, "handle": "h", "title": title, "url": "u" + i, "tags": None,
        "media": [{"alt_text": alt}],
        "variants": [{"price": {"amount": price}, "availability": {"available": av}}]}
    v = vinyls([mk("1", "Sweetener 2LP", 4000, False), mk("2", "Petal Hoodie", 6000, True),
                mk("3", "twilight zone", 1500, True, 'twilight zone 7" 41')])
    assert set(v) == {"u1", "u3"}, v
    old = {"u1": dict(v["u1"]), "u9": {"title": "x", "url": "u9", "price": 1, "available": True}}
    v["u1"].update(available=True, price=3500)
    got = [c[0].split(":")[0] for c in changes(old, v)]
    assert got == ["RESTOCK", "Prezzo sceso", "Nuovo vinile"], got
    assert old["u9"]["available"] is False and old["u1"]["price"] == 3500
    assert changes(old, v) == []
    sm = sitemap_vinyls('<urlset xmlns="%s" xmlns:image="%s">'
                        '<url><loc>https://x/products/a-2lp</loc></url>'
                        '<url><loc>https://x/products/help-shirt</loc></url></urlset>'
                        % (NS["s"], NS["i"]))
    assert list(sm) == ["https://x/products/a-2lp"], sm
    # nascosto nuovo: avviso senza prezzo; poi torna in catalogo disponibile: restock
    h = dict(sm["https://x/products/a-2lp"])
    assert "non ancora in vendita" in changes(old, {**v, h["url"]: dict(h)})[0][0]
    back = {**h, "price": 2000, "available": True}
    assert changes(old, {**v, h["url"]: back})[0][0].startswith("RESTOCK")
    # catalogo -> nascosto: il prezzo noto resta
    changes(old, {**v, h["url"]: dict(h)})
    assert old[h["url"]] == {**h, "price": 2000}, old[h["url"]]
    global search
    real, calls = search, []
    def flaky(cursor=None):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("boom")
        return {"products": []}
    search = flaky
    assert search_retry(wait=0) == {"products": []} and len(calls) == 3
    calls.clear()
    try:
        search_retry(tries=2, wait=0)
        assert False, "doveva fallire"
    except OSError:
        pass
    search = real
    print("ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
