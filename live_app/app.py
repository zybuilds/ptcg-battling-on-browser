"""Live viewer: the repo's trained policy plays both seats; browser shows board + decisions."""
import atexit, csv, json, queue, random, re, subprocess, sys, urllib.error, urllib.parse, urllib.request, threading, time, traceback, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __name__ == "__main__" and not sys.flags.utf8_mode:   # the repo's data files are UTF-8
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", __file__]))

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SUB = ROOT / "submission"
sys.path.insert(0, str(SUB))
import torch
torch.set_num_threads(min(4, torch.get_num_threads()))   # more threads slow a model this small
from cg.api import all_card_data, all_attack
from cg.game import battle_start, battle_select, battle_finish, visualize_data
from ptcg.rl.search_agent import SearchAgent

DECKS = {"final_submission": SUB / "deck.csv"}
for folder in (HERE / "my_decks", ROOT / "decks" / "pool", ROOT / "decks" / "pool_alt"):
    folder.mkdir(parents=True, exist_ok=True)
    DECKS.update({p.stem: p for p in sorted(folder.glob("*.csv"))})
CARDS = {c.cardId: c for c in all_card_data()}
ATTACKS = {a.attackId: a for a in all_attack()}

def best_attack(c):
    hits = [ATTACKS[a] for a in c.attacks if ATTACKS[a].damage > 0]
    return max(hits, key=lambda a: a.damage, default=None)

def build_decks():
    """A template deck for every attacking Pokemon that nothing evolves from (playable, not competitive)."""
    folder = HERE / "built_decks"; folder.mkdir(exist_ok=True)
    for old in folder.glob("*.csv"): old.unlink()
    by_name = {}
    for i in sorted(CARDS): by_name.setdefault(CARDS[i].name, i)
    energy = {c.energyType: i for i, c in CARDS.items() if c.cardType == 5}
    mons = [c for c in CARDS.values() if c.cardType == 0]
    parents = {c.evolvesFrom for c in mons}
    staples = {"Ultra Ball": 4, "Buddy-Buddy Poffin": 4, "Lillie's Determination": 4, "Boss's Orders": 3,
               "Poké Pad": 4, "Night Stretcher": 3, "Dawn": 2, "Judge": 2, "Switch": 2, "Hilda": 2}
    done = set()
    for c in mons:
        hit = best_attack(c)
        if c.name in done or not hit or (c.name in parents and not c.ex): continue
        chain = [c]
        while chain[0].evolvesFrom and chain[0].evolvesFrom in by_name:
            chain.insert(0, CARDS[by_name[chain[0].evolvesFrom]])
        if chain[0].cardType != 0 or not chain[0].basic or chain[0].evolvesFrom: continue
        done.add(c.name)
        need = [t for t in hit.energies if t and t in energy] or [c.energyType if c.energyType in energy and c.energyType else min(energy)]
        deck = []
        for mon_, n in zip(chain, {1: [4], 2: [4, 4], 3: [4, 2, 3]}[len(chain)]): deck += [mon_.cardId] * n
        # backup Basic attackers that use the same energy, so opening hands are not empty
        backups = [b for b in mons if b.basic and not b.ex and b.name not in (chain[0].name, c.name) and best_attack(b)
                   and set(best_attack(b).energies) <= set(need) | {0}]
        backups.sort(key=lambda b: (best_attack(b).damage / max(1, len(best_attack(b).energies)), b.hp), reverse=True)
        picked = list(dict.fromkeys(b.name for b in backups))[:2]
        for b in picked: deck += [by_name[b]] * 3
        extra = {**staples, "Rare Candy": 4} if len(chain) == 3 else staples
        for card, n in extra.items():
            if card in by_name: deck += [by_name[card]] * n
        # energy in the same ratio as the attack cost, e.g. {W}{L}{L} gives twice as much {L}
        left = 60 - len(deck)
        deck += [energy[need[k * len(need) // left]] for k in range(left)]
        title = re.sub(r"[^a-z0-9]+", "_", c.name.lower().replace("é", "e")).strip("_")
        (folder / f"built_{title}.csv").write_text("\n".join(map(str, deck)))
    DECKS.update({p.stem: p for p in sorted(folder.glob("*.csv"))})

if "--find-pairs" not in sys.argv: build_decks()
print("Decks available:", len(DECKS))

def rows(path):
    for enc in ("utf-8-sig", "cp932"):
        try:
            with open(path, encoding=enc) as f: return list(csv.reader(f))
        except UnicodeDecodeError: pass
    return []

def japanese():
    """Card and attack names, matched to the English sheet by card id and row order."""
    found = [p for d in (SUB / "data", ROOT / "game player") for p in d.rglob("JP*Card*Data*.csv")]
    if not found: return {}, {}
    en, jp = rows(SUB / "EN_Card_Data.csv"), rows(found[0])
    head = en[0]
    col_name, col_move = head.index("Card Name"), head.index("Move Name") if "Move Name" in head else None
    def group(table):
        g = {}
        for r in table[1:]:
            if r and r[0].strip().isdigit(): g.setdefault(int(r[0]), []).append(r)
        return g
    e, j = group(en), group(jp)
    names = {c: r[0][col_name] for c, r in j.items() if len(r[0]) > col_name}
    moves = {}
    if col_move is not None:
        for c in e.keys() & j.keys():
            for a, b in zip(e[c], j[c]):
                if len(a) > col_move < len(b) and a[col_move] and b[col_move]:
                    moves[a[col_move].strip()] = b[col_move].strip()
    return names, moves
JP, JP_MOVES = japanese()
print("Japanese card names loaded:", len(JP))

def name(cid, lang="en"):
    if not cid: return "非公開カード" if lang == "jp" else "hidden card"
    if lang == "jp" and cid in JP: return JP[cid]
    return CARDS[cid].name if cid in CARDS else f"#{cid}"

slug = lambda t: re.sub(r"[^a-z0-9]+", "_", t.lower().replace("é", "e")).strip("_")
SLUGS = sorted(((slug(c.name), i) for i, c in CARDS.items() if i in JP), key=lambda x: -len(x[0]))
def deck_jp(deck):
    if deck == "final_submission": return "提出デッキ"
    out = deck.replace("coverage_", "網羅_")
    for key, cid in SLUGS:
        if key and key in out: out = re.sub(rf"(?<![a-z]){key}(?![a-z])", lambda m: JP[cid], out)
    return out

def card_images():
    """Card sheet gives set code + number; Limitless hosts the art under those."""
    out = {}
    with open(SUB / "EN_Card_Data.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            cid, code, num = (r.get("Card ID") or ""), (r.get("Expansion") or "").strip(), (r.get("Collection No.") or "").strip()
            if cid.isdigit() and code and num.isdigit():
                out[int(cid)] = f"https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpci/{code}/{code}_{int(num):03d}_R_EN_SM.png"
    return out
IMG = card_images()
REPLAY = []

# Japanese art: the English Limitless card page links its Japanese printing. Results are cached on disk.
ART_FILE = HERE / "jp_art_v2.json"
ART = json.loads(ART_FILE.read_text()) if ART_FILE.exists() else {}
WANT, QUEUED = queue.Queue(), set()

def want_art(cid):
    if str(cid) not in ART and cid not in QUEUED and cid in IMG:
        QUEUED.add(cid); WANT.put(cid)

def page(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal card viewer)"})
    with urllib.request.urlopen(req, timeout=15) as r: return r.read().decode("utf-8", "replace")

def exists(url):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10): return True
    except urllib.error.HTTPError as e:
        if e.code in (403, 404): return False
        raise

def find_art(cid):
    code, num = re.search(r"/tpci/([^/]+)/[^/]+_(\d+)_R_EN", IMG[cid]).groups()
    src = page(f"https://limitlesstcg.com/cards/{code}/{int(num)}")
    prints = list(dict.fromkeys(re.findall(r"/cards/jp/([A-Za-z0-9-]+)/(\d+)", src)))
    prints.sort(key=lambda p: not p[0].startswith(("SV", "M")))     # modern sets first
    for jp_set, n in prints[:8]:
        for number in dict.fromkeys((n, n.zfill(3))):
            url = f"https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpc/{jp_set}/{jp_set}_{number}_R_JP_SM.png"
            if exists(url): return url
    print("No Japanese print found for", CARDS[cid].name, code, int(num))
    return None

def art_worker():
    tries = {}
    while True:
        cid = WANT.get()
        try:
            ART[str(cid)] = find_art(cid)
            ART_FILE.write_text(json.dumps(ART))
            QUEUED.discard(cid)
        except Exception as e:     # usually a rate limit or network blip: wait and retry
            tries[cid] = tries.get(cid, 0) + 1
            print("Japanese art lookup failed for", CARDS[cid].name, "-", e)
            time.sleep(3 * tries[cid])
            if tries[cid] < 4: WANT.put(cid)
            else: QUEUED.discard(cid)
        time.sleep(0.5)
threading.Thread(target=art_worker, daemon=True).start()

KEYS = dict(p.split(":") for p in ("current:現在 select:選択 logs:ログ yourIndex:手番 turn:ターン turnActionCount:行動回数 firstPlayer:先攻 "
 "supporterPlayed:サポート使用済 stadiumPlayed:スタジアム使用済 energyAttached:エネルギー添付済 retreated:にげた result:結果 stadium:スタジアム "
 "looking:確認中 players:プレイヤー active:バトル場 bench:ベンチ benchMax:ベンチ上限 deckCount:山札枚数 discard:トラッシュ prize:サイド "
 "handCount:手札枚数 hand:手札 poisoned:どく burned:やけど asleep:ねむり paralyzed:マヒ confused:こんらん id:カード serial:通し番号 "
 "playerIndex:プレイヤー番号 hp:HP maxHp:最大HP appearThisTurn:このターンに登場 energies:エネルギー energyCards:エネルギーカード "
 "tools:どうぐ preEvolution:進化前 type:種類 context:状況 minCount:最小数 maxCount:最大数 remainDamageCounter:残りダメカン "
 "remainEnergyCost:残りエネルギーコスト option:選択肢 deck:山札 contextCard:対象カード effect:効果 number:数 area:場所 index:位置 "
 "toolIndex:どうぐ位置 energyIndex:エネルギー位置 count:枚数 inPlayArea:場の場所 inPlayIndex:場の位置 attackId:ワザ cardId:カード番号 "
 "specialConditionType:特殊状態 fromArea:移動元 toArea:移動先 cardIdTarget:対象カード番号 serialTarget:対象通し番号 "
 "remainingOverageTime:残り時間 step:ステップ").split())

def to_jp(v, key=None):
    if isinstance(v, dict): return {KEYS.get(k, k): to_jp(x, k) for k, x in v.items()}
    if isinstance(v, list): return [to_jp(x, key) for x in v]
    if isinstance(v, bool): return "はい" if v else "いいえ"
    if v is None: return "なし"
    if key in ("id", "cardId", "cardIdTarget") and v in CARDS: return name(v, "jp")
    if key == "attackId" and v in ATTACKS: return JP_MOVES.get(ATTACKS[v].name, ATTACKS[v].name)
    return v

def face(c):
    if c: want_art(c["id"])
    return {"id": c["id"], "n": {"en": name(c["id"]), "jp": name(c["id"], "jp")}, "img": IMG.get(c["id"]), "s": c.get("serial")} if c else None

def card_at(obs, player, area, idx):
    cur, sel = obs["current"], obs["select"]
    try:
        key = {2: "hand", 3: "discard", 4: "active", 5: "bench", 6: "prize"}.get(area)
        zone = (cur["players"][player][key] if key else
                {1: sel.get("deck"), 7: cur.get("stadium"), 12: cur.get("looking")}.get(area))
        return zone[idx]["id"]
    except (IndexError, TypeError, KeyError):
        return 0

def describe(obs, o, lang="en"):
    me = obs["current"]["yourIndex"]
    who = o.get("playerIndex", me)
    t, area, idx = o.get("type", 0), o.get("area"), o.get("index")
    say = lambda en, jp: jp if lang == "jp" else en
    target = lambda: name(card_at(obs, me, o.get("inPlayArea"), o.get("inPlayIndex")), lang)
    card = lambda a=area: name(o.get("cardId") or card_at(obs, who, a, idx), lang)
    if t == 0: return say("Choose number ", "数を選ぶ: ") + str(o.get("number"))
    if t == 1: return say("Yes", "はい")
    if t == 2: return say("No", "いいえ")
    if t == 7: return say(f"Play {card(2)}", f"{card(2)}を使う")
    if t == 8: return say(f"Attach {card()} to {target()}", f"{target()}に{card()}をつける")
    if t == 9: return say(f"Evolve {target()} into {card()}", f"{target()}を{card()}に進化")
    if t == 10: return say(f"Use ability: {card()}", f"特性を使う: {card()}")
    if t == 11: return say(f"Discard {card()}", f"{card()}をトラッシュ")
    if t == 12: return say("Retreat", "にげる")
    if t == 13:
        a = ATTACKS.get(o.get("attackId"))
        if not a: return say("Attack", "ワザ")
        return say(f"Attack: {a.name} ({a.damage})", f"ワザ: {JP_MOVES.get(a.name, a.name)} ({a.damage})")
    if t == 14: return say("End turn", "番を終える")
    return say(f"Select {card()}", f"{card()}を選ぶ") if area else say(f"Option {t}", f"選択肢 {t}")

def mon(p):
    if not p: return None
    return {**face(p), "under": [face(c) for c in p.get("preEvolution") or []], "pre": [c.get("serial") for c in p.get("preEvolution") or []], "hp": p["hp"], "max": p["maxHp"],
            "energy": [face(c) for c in p.get("energyCards") or []],
            "tools": [face(c) for c in p["tools"]]}

def board(cur):
    """cur comes from the engine's viewer data, so both hands are visible to you (not to the agents)."""
    sides = [{"active": [mon(p) for p in pl["active"]], "bench": [mon(p) for p in pl["bench"]],
              "hand": [face(c) for c in pl.get("hand") or []],
              "discard": [face(c) for c in pl.get("discard") or []],
              "order": [face(c) for c in reversed(pl.get("deck") or [])],  # top of deck first
              "deck": pl["deckCount"], "prize": [face(c) for c in pl["prize"]],
              "status": [x for x in ("poisoned", "burned", "asleep", "paralyzed", "confused") if pl.get(x)]}
             for pl in cur["players"]]
    return {"turn": cur["turn"], "first": cur.get("firstPlayer", -1), "sides": sides,
            "stadium": [face(c) for c in cur["stadium"]]}

def make_agent(deck):
    return SearchAgent(str(SUB / "model.pt"), str(DECKS[deck]), cfg=None,
                       data_dir=str(SUB), heads=8, temp=0.0)

def think(agent, obs):
    """Return the move played, plus the policy's top options and value estimate (one model pass)."""
    forced = agent.forced_run
    agent.policy.critic_mode = "blind"   # value head that sees no hidden cards
    original, seen = agent._logits, []
    def spy(*a, **k):
        seen.append(original(*a, **k))
        return seen[-1]
    agent._logits = spy
    try: answer = agent.agent(obs)
    finally: del agent._logits
    sel = obs["select"]
    stop_ok = sel["minCount"] == 0
    logits, value = seen[0] if seen else original(obs, [], stop_ok, forced, agent.tracker)
    probs = torch.softmax(logits, -1)
    top = [(float(probs[i]), i) for i in range(min(63, len(sel["option"])))]
    if stop_ok: top.append((float(probs[63]), -1))
    return answer, sorted(top, reverse=True)[:3], max(0.0, min(1.0, (value + 1) / 2))

def fix_energy(obs, answer):
    """Template decks only: if the model picks an energy the Pokemon cannot use, attach a useful one instead."""
    sel, me = obs["select"], obs["current"]["yourIndex"]
    if len(answer) != 1 or sel["option"][answer[0]].get("type") != 8: return answer
    o = sel["option"][answer[0]]
    player = obs["current"]["players"][me]
    try: target = player["active" if o["inPlayArea"] == 4 else "bench"][o["inPlayIndex"]]
    except (KeyError, IndexError, TypeError): return answer
    names, cost = {CARDS[target["id"]].name}, []
    for _ in range(2): names |= {c.name for c in CARDS.values() if c.cardType == 0 and c.evolvesFrom in names}
    hits = [h for h in (best_attack(c) for c in CARDS.values() if c.name in names) if h]
    if hits: cost = max(hits, key=lambda h: h.damage).energies
    missing = [t for t in cost if t]
    for t in target["energies"]:
        if t in missing: missing.remove(t)
    kind = lambda x: getattr(CARDS.get(card_at(obs, me, x.get("area"), x.get("index"))), "energyType", None)
    if not missing or kind(o) in missing: return answer
    for k, x in enumerate(sel["option"]):
        same = x.get("type") == 8 and (x.get("inPlayArea"), x.get("inPlayIndex")) == (o["inPlayArea"], o["inPlayIndex"])
        if same and kind(x) in missing: return [k]
    return answer

def text_for(obs, i, lang):
    if i < 0: return "選ばない" if lang == "jp" else "Pick nothing / stop"
    return describe(obs, obs["select"]["option"][i], lang)

def decision(obs, answer, top, win, seat, lang):
    jp = lang == "jp"
    chosen = ", ".join(text_for(obs, i, lang) for i in answer) or text_for(obs, -1, lang)
    ranked = "\n".join(f"  {p:6.1%}  {text_for(obs, i, lang)}" for p, i in top)
    tail = f"  このプレイヤーの勝率予測 {win:.0%}" if jp else f"  own win estimate {win:.0%}"
    return f"T{obs['current']['turn']} P{seat+1} → {chosen}\n{ranked}\n{tail}"

# the \\?\ prefix lets Windows save replays past its 260-character path limit
REPLAYS = Path(("\\\\?\\" if sys.platform == "win32" else "") + str(ROOT / "replays"))
JOB, MATCHES = {"id": None}, {}
ENGINE = threading.Lock()      # the game engine can only run one battle at a time

def alive(run): return JOB["id"] == run

def simulate(agents, run, m):
    """Play one match at full speed and return its frames."""
    for a in agents: a.agent({"select": None})
    obs, start = battle_start(agents[0].deck, agents[1].deck)
    if obs is None: raise RuntimeError(f"Engine rejected a deck (error {start.errorType})")
    frames, fx, win, seq, step = [], None, 0.5, 0, 0
    def frame(kind, en, jp):
        nonlocal seq
        seq += 1
        clean = {k: v for k, v in obs.items() if k != "search_begin_input"}
        frames.append({"step": step, "win": win, "fx": fx,
                       "obs": clean, "obs_jp": to_jp(clean), "log": {"n": seq, "k": kind, "en": en, "jp": jp}})
    try:
        while obs["current"]["result"] < 0 and alive(run):
            seat, sel = obs["current"]["yourIndex"], obs["select"]
            JOB.update(match=m, turn=obs["current"]["turn"])
            answer, top, own = think(agents[seat], obs)
            helped = False
            if JOB["decks"][seat].startswith(("built_", "coverage_")):
                fixed = fix_energy(obs, answer)
                helped, answer = fixed != answer, fixed
            if obs["current"]["turn"] > 0: win = own if seat == 0 else 1 - own
            if len(sel["option"]) > 1:
                frame(f"p{seat}", decision(obs, answer, top, own, seat, "en") + ("\n  (energy rule changed the model's pick)" if helped else ""),
                      decision(obs, answer, top, own, seat, "jp") + ("\n  (エネルギー補助ルールが選択を変更)" if helped else ""))
                fx = None
            for i in answer:
                if sel["option"][i].get("type") in (7, 9, 10, 12, 13):
                    fx = {"seat": seat, "type": sel["option"][i]["type"],
                          "en": text_for(obs, i, "en"), "jp": text_for(obs, i, "jp")}
            obs = battle_select(answer)
            step += 1
        r = obs["current"]["result"]
        if r >= 0:
            win = [1.0, 0.0, 0.5][min(r, 2)]
            frame("head", "Draw" if r > 1 else f"Player {r+1} wins", "引き分け" if r > 1 else f"プレイヤー{r+1}の勝ち")
        history = json.loads(visualize_data())     # read once: it grows with every move
        for f in frames: f["board"] = board(history[f.pop("step")]["current"])
        return frames
    finally:
        battle_finish()

def generate(run, a, b, total, keep):
    with ENGINE:
        try:
            BUSY.touch()
            if not alive(run): return
            agents = [make_agent(a), make_agent(b)]
            JOB["decks"] = [a, b]
            stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
            for m in range(1, total + 1):
                frames = simulate(agents, run, m)
                if not alive(run): return
                name_ = f"{stamp}_P1_{a[:60]} vs P2_{b[:60]}_match{m}.json"
                data = {"format": "ptcg-live-replay", "deck_a": a, "deck_b": b, "frames": frames}
                MATCHES[name_] = data
                if keep:
                    REPLAYS.mkdir(exist_ok=True)
                    (REPLAYS / name_).write_text(json.dumps(data), encoding="utf-8")
                JOB["files"].append(name_)
        except Exception as e:
            traceback.print_exc(); JOB["error"] = str(e)
        finally:
            BUSY.unlink(missing_ok=True)
            if alive(run): JOB["done"] = True

PAIRS, BUSY = HERE / "fair_pairs.json", HERE / "busy.flag"
kind = lambda n: re.sub(r"__\d+$", "", n)
COMPETITIVE = [n for n in DECKS if not n.startswith(("coverage_", "built_"))]

def random_pair():
    a = random.choice(COMPETITIVE)
    return a, random.choice([n for n in COMPETITIVE if kind(n) != kind(a)])

def tested_pairs():
    try: return json.loads(PAIRS.read_text())
    except (OSError, ValueError): return []

USED = set()
def pick_pair():
    """Instant: hand out a pair the background tester has already verified, else an untested one."""
    found = tested_pairs()
    fresh = [p for p in found if (p["a"], p["b"]) not in USED] or found
    if fresh:
        p = random.choice(fresh); USED.add((p["a"], p["b"]))
        return {**p, "tested": True}
    a, b = random_pair()
    return {"a": a, "b": b, "tested": False}

def find_pairs(limit=30):
    """Runs as a separate process, so it never blocks the app or match generation."""
    torch.set_num_threads(1)
    while len(tested_pairs()) < limit:
        a, b = random_pair()
        agents, wins = [make_agent(a), make_agent(b)], [0, 0]
        for g in range(10):
            while BUSY.exists(): time.sleep(1)      # give match generation the whole machine
            seats = agents[::-1] if g % 2 else agents
            for x in seats: x.agent({"select": None})
            obs, _ = battle_start(seats[0].deck, seats[1].deck)
            if obs is None: break
            try:
                for _ in range(3000):
                    if obs["current"]["result"] >= 0: break
                    obs = battle_select(seats[obs["current"]["yourIndex"]].agent(obs))
                r = obs["current"]["result"]
            finally:
                battle_finish()
            if r in (0, 1): wins[r ^ (g % 2)] += 1
            if max(wins) > 6: break
        if max(wins) <= 6 and sum(wins) >= 8:
            PAIRS.write_text(json.dumps(tested_pairs() + [{"a": a, "b": b, "score": wins}]))

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/state": self.send(json.dumps({"job": JOB, "art": dict(ART), "pending": len(QUEUED)}))
        elif url.path == "/match":
            data = MATCHES.get(urllib.parse.parse_qs(url.query).get("name", [""])[0])
            self.send(json.dumps(data)) if data else self.send_error(404)
        elif url.path == "/decks":
            self.send(json.dumps([{"id": d, "en": d, "jp": deck_jp(d), "cards": " ".join(
                f"{name(i)} {name(i, 'jp')}" for i in {int(x) for x in DECKS[d].read_text().split()[:60]})} for d in DECKS]))
        else: self.send((HERE / "index.html").read_text(encoding="utf-8"), "text/html")
    def do_POST(self):
        # JSON content type only, so other websites cannot drive this local server
        if self.headers.get("Content-Type") != "application/json": return self.send_error(415)
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/cancel": JOB["id"] = None
        elif self.path == "/fair": return self.send(json.dumps(pick_pair()))
        elif self.path == "/generate":
            run = data["id"]
            JOB.clear(); JOB.update(id=run, files=[], done=False, match=0, turn=0,
                                    total=int(data.get("matches", 0)), kind=self.path[1:])
            args = (run, data["a"], data["b"], int(data["matches"]), bool(data["record"]))
            threading.Thread(target=generate, args=args, daemon=True).start()
        self.send("{}")

if __name__ == "__main__" and "--find-pairs" in sys.argv:
    find_pairs()
elif __name__ == "__main__":
    BUSY.unlink(missing_ok=True)
    finder = subprocess.Popen([sys.executable, "-X", "utf8", __file__, "--find-pairs"], stdout=subprocess.DEVNULL)
    atexit.register(finder.terminate)
    url = "http://127.0.0.1:8000"
    print("Open", url)
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    webbrowser.open(url)
    server.serve_forever()
