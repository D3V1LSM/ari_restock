"""Alert ntfy per i vinili di shopde.arianagrande.com: nuovi, restock, cali di prezzo.

Fonte: endpoint UCP ufficiale del negozio (search_catalog), non scraping.
"""
import json, os, re, sys, urllib.request

SITE = "https://shopde.arianagrande.com"
# Il negozio scarica questo profilo per identificare chi chiama. Fissato al commit:
# jsDelivr aggiorna @main con ore di ritardo. Se cambi ucp-profile.json, aggiorna lo SHA.
PROFILE = ("https://cdn.jsdelivr.net/gh/D3V1LSM/ari_restock"
           "@75bc2ac51eb2a8eac95dc7fa18e84402dabb7a4c/ucp-profile.json")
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
        sys.exit(f"errore catalogo: {d['error']}")
    return json.loads(d["result"]["content"][0]["text"])


def vinyls(products):
    """{id: {title, url, price (centesimi), available}} dei soli vinili."""
    out = {}
    for p in products:
        text = " ".join([p["handle"], p["title"], *(p.get("tags") or []),
                         *(m.get("alt_text") or "" for m in p.get("media") or [])])
        if VINYL.search(text):
            out[p["id"]] = {
                "title": p["title"], "url": p["url"],
                "price": min(v["price"]["amount"] for v in p["variants"]),
                "available": any(v["availability"]["available"] for v in p["variants"])}
    return out


def changes(old, new):
    """Lista di (testo, url, priorita'). Aggiorna old sul posto."""
    out = []
    eur = lambda c: f"{c / 100:.2f} EUR"
    for pid, n in new.items():
        o = old.get(pid)
        if o is None:
            stato = "disponibile" if n["available"] else "esaurito"
            out.append((f"Nuovo vinile: {n['title']} - {eur(n['price'])} ({stato})", n["url"],
                        "urgent" if n["available"] else "default"))
        else:
            if n["available"] and not o["available"]:
                out.append((f"RESTOCK: {n['title']} - {eur(n['price'])}", n["url"], "urgent"))
            if n["price"] < o["price"]:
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
        d = search(cursor)
        products += d.get("products") or []
        page = d.get("pagination") or {}
        cursor = page.get("cursor")
        if not (page.get("has_next_page") and cursor):
            break
    new = vinyls(products)
    if not new:
        # non salvare: segnerebbe tutto come esaurito
        sys.exit("nessun vinile nel catalogo: risposta cambiata o bloccata")

    if not os.path.exists(STATE):
        n_av = sum(v["available"] for v in new.values())
        notify(f"Monitor attivo: {len(new)} vinili tracciati, {n_av} disponibili")
        old = new
    else:
        old = json.load(open(STATE, encoding="utf-8"))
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
    assert set(v) == {"1", "3"}, v
    old = {"1": dict(v["1"]), "9": {"title": "x", "url": "u", "price": 1, "available": True}}
    v["1"].update(available=True, price=3500)
    got = [c[0].split(":")[0] for c in changes(old, v)]
    assert got == ["RESTOCK", "Prezzo sceso", "Nuovo vinile"], got
    assert old["9"]["available"] is False and old["1"]["price"] == 3500
    assert changes(old, v) == []
    print("ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
