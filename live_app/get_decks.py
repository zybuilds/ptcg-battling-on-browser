"""Add decks to my_decks: downloads Limitless tournament lists and converts any *.txt decklists there.
Usage: python get_decks.py            (lists per deck type: 5)
       python get_decks.py 10"""
import csv, html, re, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "my_decks"
SITE = "https://limitlesstcg.com"
ENERGY = dict(zip("Grass Fire Water Lightning Psychic Fighting Darkness Metal".split(), "GRWLPFDM"))

BY_PRINT, BY_NAME = {}, {}
with open(HERE.parent / "submission" / "EN_Card_Data.csv", encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        if not (r.get("Card ID") or "").isdigit(): continue
        cid, num = int(r["Card ID"]), (r.get("Collection No.") or "").strip()
        if num.isdigit(): BY_PRINT[(r["Expansion"].strip(), int(num))] = cid
        BY_NAME.setdefault(r["Card Name"].strip().replace("\u2019", "'").lower(), cid)

def card_id(name, code, num):
    if (code, num) in BY_PRINT: return BY_PRINT[(code, num)]
    name = name.strip().replace("\u2019", "'")
    words = name.replace("Basic ", "").split()
    if len(words) == 2 and words[1] == "Energy" and words[0] in ENERGY:
        name = "Basic {%s} Energy" % ENERGY[words[0]]
    return BY_NAME.get(name.lower())

def save(title, cards):
    """cards: (count, name, set, number). Writes a deck only if all 60 cards exist in the engine."""
    deck, missing = [], []
    for count, name, code, num in cards:
        cid = card_id(name, code, num)
        if cid is None: missing.append(name)
        else: deck += [cid] * count
    if missing or len(deck) != 60:
        print(f"  skipped {title}: {len(deck)} usable cards" + (f", not in engine: {', '.join(missing[:3])}" if missing else ""))
        return False
    (OUT / f"{title}.csv").write_text("\n".join(map(str, deck)))
    print("  added", title)
    return True

def page(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal deck importer)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        time.sleep(0.6)
        return r.read().decode("utf-8", "replace")

def text(x): return html.unescape(re.sub(r"<[^>]+>", " ", x)).strip()

def parse_page(src):
    found = {}
    for code, num, body in re.findall(r'data-set="([^"]+)"\s+data-number="(\d+)"(.*?)(?=data-set=|</section|$)', src, re.S):
        c = re.search(r'card-count">\s*(\d+)', body); n = re.search(r'card-name">(.*?)</span>', body, re.S)
        if c and n: found[(code, int(num))] = (int(c[1]), text(n[1]), code, int(num))
    if not found:
        for code, num, body in re.findall(r'href="/cards/(?:en/)?([A-Z0-9-]+)/(\d+)[^"]*"[^>]*>(.*?)</a>', src, re.S):
            m = re.match(r"(\d+)\s+(.+)", " ".join(text(body).split()))
            if m: found[(code, int(num))] = (int(m[1]), m[2], code, int(num))
    return list(found.values())

def slug(t): return re.sub(r"[^a-z0-9]+", "_", t.lower()).strip("_")

def main(per_type):
    OUT.mkdir(exist_ok=True)
    for f in OUT.glob("*.txt"):    # lines like: 4 Dreepy TWM 128
        lines = re.findall(r"^\s*(\d+)\s+(.+?)\s+([A-Z0-9-]{2,6})\s+(\d+)\s*$", f.read_text(encoding="utf-8-sig"), re.M)
        save(slug(f.stem), [(int(c), n, s, int(k)) for c, n, s, k in lines])
    index = page(SITE + "/decks")
    types = dict.fromkeys(re.findall(r'href="/decks/(\d+)[^"]*"', index))
    print(len(types), "deck types found on Limitless")
    total = 0
    for t in types:
        try:
            src = page(f"{SITE}/decks/{t}")
            title = re.search(r"<title>(.*?)</title>", src, re.S)
            kind = slug(re.split(r"[–|]", text(title[1]))[0]) if title else f"type_{t}"
            added = 0
            for lid in list(dict.fromkeys(re.findall(r'href="/decks/list/(\d+)', src)))[:per_type * 3]:
                if added >= per_type: break
                cards = parse_page(page(f"{SITE}/decks/list/{lid}"))
                added += save(f"{kind[:40]}__{lid}", cards)
            total += added
        except Exception as e:
            print("  could not read deck type", t, "-", e)
    print(f"Done: {total} decks downloaded into {OUT}. Restart app.py to see them.")

if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)
