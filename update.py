"""Builds site/data/feed.json from new SEC filings and headlines. Uses only Python's standard library.

Set SEC_CONTACT to your name and email. The SEC asks automated tools to say who they are.
Set SITE_URL to the live site, so each run carries on from the last one.
"""
import concurrent.futures as cf, datetime as dt, html, json, os, pathlib, re, sys, threading, time
import urllib.error, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

SEC = "https://www.sec.gov"
KEEP_DAYS, NEWS_DAYS, BACKFILL_DAYS, MAX_FILINGS = 30, 7, 6, 9000
MIN_CAP = 100_000_000  # companies worth less than this are left out
MIN_SALE = 10_000  # sales smaller than this are left out
VERSION = 2  # raise this when the reading rules change, and the next run rebuilds everything
OUT = pathlib.Path("site/data")
OWN_FORMS = ("SCHEDULE 13D", "SCHEDULE 13G", "SCHEDULE 13D/A", "SCHEDULE 13G/A")

# 8-K item numbers in plain words. Routine ones (exhibits, other events) are only used if nothing else is there.
ITEMS = {"1.01": "Signed a major deal", "1.02": "Ended a major deal", "1.03": "Filed for bankruptcy",
         "1.05": "Reported a cyberattack", "2.01": "Finished buying or selling a business", "2.02": "Reported earnings",
         "2.03": "Took on major debt", "2.04": "Debt came due early", "2.05": "Announced cuts or closures",
         "2.06": "Wrote down the value of something it owns", "3.01": "Got a stock exchange warning",
         "3.02": "Sold new shares privately", "3.03": "Changed shareholder rights", "4.01": "Changed its auditor",
         "4.02": "Said past results can't be relied on", "5.01": "Has a new controlling owner",
         "5.02": "Changed a top leader or director", "5.03": "Changed its company rules", "5.07": "Shared shareholder vote results",
         "7.01": "Shared an investor update", "8.01": "Made an announcement"}
TITLES = {  # SEC item names, as they appear in the filing header
    "entry into a material definitive agreement": "1.01", "termination of a material definitive agreement": "1.02",
    "bankruptcy or receivership": "1.03", "material cybersecurity incidents": "1.05",
    "completion of acquisition or disposition of assets": "2.01", "results of operations and financial condition": "2.02",
    "creation of a direct financial obligation": "2.03", "triggering events that accelerate": "2.04",
    "cost associated with exit or disposal": "2.05", "costs associated with exit or disposal": "2.05", "material impairments": "2.06",
    "notice of delisting": "3.01", "unregistered sales of equity": "3.02", "material modifications to rights": "3.03",
    "material modification to rights": "3.03", "changes in registrant's certifying accountant": "4.01",
    "non-reliance on previously issued": "4.02", "changes in control of registrant": "5.01",
    "departure of directors": "5.02", "amendments to articles": "5.03", "submission of matters to a vote": "5.07",
    "regulation fd disclosure": "7.01", "other events": "8.01"}


# Few stocks trade above $1,000 a share. Any other price that high is usually a typo in the filing,
# such as the total typed in the price box, so the trade is left out.
PRICEY = {"BRK.A", "BRK-A", "BRKA", "NVR", "SEB", "MELI", "BKNG", "AZO", "FCNCA", "FCNCB", "MKL", "TPL", "WTM", "MTD", "FICO", "GHC", "CABO", "TDG", "GWW", "ASML", "LLY", "BLK", "MU", "SNDK", "GEV", "NFLX", "COST", "EQIX", "ORLY"}


def good_price(row):
    return row["p"] <= 1000 or row["s"] in PRICEY


def today():
    return dt.datetime.now(ZoneInfo("America/New_York")).date()


class Web:
    """Fetches pages at no more than 8 a second. The SEC's limit is 10."""
    def __init__(self, contact):
        self.agent, self.lock, self.next, self.failed = f"WhoMadeWhat {contact}", threading.Lock(), 0.0, 0

    def get(self, url, limit=None, tries=4):
        for n in range(tries):
            with self.lock:
                wait = self.next - time.monotonic()
                self.next = max(self.next, time.monotonic()) + 0.125
            if wait > 0:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.agent})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return (r.read(limit) if limit else r.read()).decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                err = e
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                err = e
            time.sleep(3 * 2 ** n)
        self.failed += 1
        print("could not fetch", url, err)
        return None


# ---------- finding new filings ----------
def wanted(form):
    return form in ("4", "8-K") or form in OWN_FORMS


def from_index(text):
    """Daily index lines: CIK|Company|Form|Date|edgar/data/123/0000000000-26-000001.txt"""
    for line in (text or "").splitlines():
        p = line.split("|")
        if len(p) == 5 and wanted(p[2]) and (m := re.search(r"(\d{10}-\d\d-\d{6})\.txt$", p[4])):
            yield m[1], p[2], f"{SEC}/Archives/{p[4]}"


def from_atom(text):
    """The live list of filings, newest first."""
    for e in re.findall(r"<entry>(.*?)</entry>", text or "", re.S):
        form = re.search(r'<category[^>]*term="([^"]+)"', e)
        link = re.search(r"/Archives/edgar/data/(\d+)/\d+/(\d{10}-\d\d-\d{6})-index", e)
        if form and link and wanted(html.unescape(form[1])):
            yield link[2], html.unescape(form[1]), f"{SEC}/Archives/edgar/data/{link[1]}/{link[2]}.txt"


def find(web, seen, days):
    found = {}
    for back in range(days, -1, -1):
        d = today() - dt.timedelta(back)
        if d.weekday() < 5:
            q = (d.month - 1) // 3 + 1
            for a, f, u in from_index(web.get(f"{SEC}/Archives/edgar/daily-index/{d.year}/QTR{q}/master.{d:%Y%m%d}.idx", tries=2)):
                found.setdefault(a, (f, u))
    for form in ("4", "8-K", "SCHEDULE 13D", "SCHEDULE 13G"):
        for start in range(0, 2000, 100):
            url = f"{SEC}/cgi-bin/browse-edgar?" + urllib.parse.urlencode(
                {"action": "getcurrent", "type": form, "owner": "include", "count": 100, "start": start, "output": "atom"})
            text = web.get(url) or ""
            page = list(from_atom(text))
            for a, f, u in page:
                found.setdefault(a, (f, u))
            # Asking for form 4 also lists forms like 424B, so a page can hold none we want and still have more after it.
            if "<entry>" not in text or (page and all(a in seen for a, _, _ in page)):
                break
    return {a: v for a, v in found.items() if a not in seen}


# ---------- reading filings ----------
def filed(text):
    m = re.search(r"<ACCEPTANCE-DATETIME>(\d{12})", text)
    if m:
        s = m[1]
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}T{s[8:10]}:{s[10:12]}"
    m = re.search(r"FILED AS OF DATE:\s*(\d{8})", text)
    return f"{m[1][:4]}-{m[1][4:6]}-{m[1][6:]}T00:00" if m else None


def val(node, path):
    x = node.find(path)
    if x is None:
        return ""
    v = x.find("value")
    return ((v if v is not None else x).text or "").strip()


def number(s):
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return 0.0


def yes(s):
    return s.strip().lower() in ("1", "true")


ENTITY = re.compile(r"\b(llc|l\.?p\.?|inc|corp|co|ltd|plc|fund|funds|trust|capital|partners|holdings?|group|management|advisors|ventures|foundation|bank|company|n\.?v\.?|s\.?a\.?|hathaway|investments?|associates|limited|ag|llp|gmbh|l\.l\.c\.)\b", re.I)


def nice_name(raw, flip=True):
    """SEC writes people as 'FORAN JOSEPH WM'. Turn that into 'Joseph Wm Foran'.
    Schedules 13D and 13G already use the normal order, so those pass flip=False."""
    s = re.sub(r"\s+", " ", raw.replace(",", " ")).strip()
    def cap(w):
        if re.fullmatch(r"(II|III|IV|LLC|LP|L\.P\.|PLC|NV|SA)", w, re.I):
            return w.upper()
        return "-".join(p[:1].upper() + p[1:].lower() if p.isupper() or p.islower() else p for p in w.split("-"))
    words = s.split(" ")
    if not flip or ENTITY.search(s) or re.search(r"\d", s) or len(words) < 2:
        return " ".join(cap(w) for w in words)
    tail = []
    while len(words) > 2 and re.fullmatch(r"(jr|sr|ii|iii|iv)\.?", words[-1], re.I):
        tail.insert(0, words.pop())
    first = words[0].lower().rstrip(".")
    n = 2 if first in ("van", "von", "de", "del", "la", "le", "st", "mac", "mc", "di") and len(words) > 2 else 1
    return " ".join(cap(w) for w in words[n:] + words[:n] + tail)


def read_form4(text, acc):
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", text, re.S)
    if not m:
        return []
    try:
        x = ET.fromstring(m[0])
    except ET.ParseError:
        return []
    sym = val(x, "issuer/issuerTradingSymbol").upper().strip("() ")
    sym = re.split(r"[,;/ ]", sym)[0].split(":")[-1]
    when = filed(text)
    if not re.fullmatch(r"[A-Z][A-Z.\-]{0,6}", sym) or sym in ("NONE", "NA", "N") or not when:
        return []
    owners = x.findall("reportingOwner")
    if not owners:
        return []
    o = owners[0]
    rel = "reportingOwnerRelationship/"
    boss, director = yes(val(o, rel + "isOfficer")), yes(val(o, rel + "isDirector"))
    role = val(o, rel + "officerTitle") if boss else "Director" if director else "Owns 10% or more"
    chief = bool(boss and re.search(r"\b(ceo|cfo|chief executive|chief financial)\b", role, re.I))

    def account(n):
        return (val(n, "securityTitle").lower(), val(n, "ownershipNature/directOrIndirectOwnership"),
                val(n, "ownershipNature/natureOfOwnership").lower())
    accounts, sides, exercised = {}, {}, 0.0
    for n in x.findall("nonDerivativeTable/nonDerivativeHolding"):
        accounts[account(n)] = number(val(n, "postTransactionAmounts/sharesOwnedFollowingTransaction"))
    for n in x.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = val(n, "transactionCoding/transactionCode")
        q, p = number(val(n, "transactionAmounts/transactionShares")), number(val(n, "transactionAmounts/transactionPricePerShare"))
        after, k = number(val(n, "postTransactionAmounts/sharesOwnedFollowingTransaction")), account(n)
        if code in ("P", "S") and q > 0 and p > 0:
            s = sides.setdefault(code, dict(q=0.0, v=0.0, t="", after={}))
            s["q"] += q
            s["v"] += q * p
            s["t"] = max(s["t"], val(n, "transactionDate")[:10])
            # Lines can be out of order: buying ends at the highest count, selling at the lowest.
            s["after"][k] = (max if code == "P" else min)(s["after"].get(k, after), after)
        else:
            exercised += q if code == "M" else 0
            accounts.setdefault(k, after)
    out = []
    for code, s in sides.items():
        if code == "S" and s["v"] < MIN_SALE:
            continue
        held = sum({**accounts, **s["after"]}.values())
        out.append({"i": acc, "s": sym, "n": tidy(val(x, "issuer/issuerName")), "w": nice_name(val(o, "reportingOwnerId/rptOwnerName")),
                    "r": role[:60], "b": int(code == "P"), "q": round(s["q"]), "p": round(s["v"] / s["q"], 4), "h": round(held),
                    "t": s["t"], "f": when, "a": int(yes(val(x, "aff10b5One"))), "o": int(not boss and not director),
                    "x": int(code == "S" and exercised > 0), "c": int(chief)})
    return out


SHORT = re.compile(r"\b(AIR|OIL|GAS|SEA|SUN|ONE|BIG|NEW|THE|AND|FOR|RED|KEY|TOP|ICE|CAR|PET|LAB|LAW|WAY|BOX|FOX|OF|IN)\b")


def tidy(name):
    name = re.sub(r"\s*/[A-Z]{2,3}/?\s*$", "", name.strip())
    name = re.sub(r",?\s+(inc|corp|corporation|co|company|ltd|limited|plc|n\.?v|s\.?a)\.?$", "", name, flags=re.I)
    return lower_short(" ".join(w.capitalize() if w.isupper() and len(w) > 3 else w for w in name.split()) or name)


def lower_short(name):
    """Fixes short words left in capitals: Delta AIR Lines becomes Delta Air Lines."""
    return SHORT.sub(lambda m: m[0].capitalize(), name) if " " in name else name


def read_8k(text, acc, tickers):
    head = text.split("</SEC-HEADER>")[0]
    cik, name, when = (re.search(r"CENTRAL INDEX KEY:\s*(\d+)", head), re.search(r"COMPANY CONFORMED NAME:\s*(.+)", head), filed(head))
    sym = tickers.get(int(cik[1])) if cik else None
    if not (sym and name and when):
        return []
    codes = []
    for t in re.findall(r"ITEM INFORMATION:\s*(.+)", head):
        t = html.unescape(t).strip().lower().replace("’", "'")
        codes += [c for k, c in TITLES.items() if t.startswith(k)][:1]
    main = [c for c in dict.fromkeys(codes) if c not in ("7.01", "8.01")] or list(dict.fromkeys(codes))[:1]
    if not main:
        return []
    return [{"i": acc, "s": sym, "n": tidy(name[1]), "f": when, "k": main[:3],
             "u": f"{SEC}/Archives/edgar/data/{int(cik[1])}/{acc.replace('-', '')}/{acc}-index.htm"}]


def read_stake(text, acc, form, tickers):
    """Schedules 13D and 13G: someone owns more than 5% of a company."""
    def tag(*names):
        for n in names:
            m = re.search(rf"<(?:\w+:)?{n}>\s*([^<]+?)\s*</", text, re.I)
            if m:
                return html.unescape(m[1])
    pct = [number(p) for p in re.findall(r"<(?:\w+:)?(?:percentOfClass|classPercent)>\s*([\d.]+)", text, re.I)]
    who, when, cik = tag("reportingPersonName"), filed(text), tag("issuerCik", "issuerCIK")
    subject = re.search(r"SUBJECT COMPANY:.*?CENTRAL INDEX KEY:\s*(\d+)", text, re.S)
    sym = tickers.get(int(cik or (subject[1] if subject else 0) or 0))
    if not (pct and who and when and sym):
        return []
    return [{"i": acc, "s": sym, "n": tidy(tag("issuerName") or sym), "w": nice_name(who, flip=False), "pct": max(pct), "f": when,
             "new": int(not form.endswith("/A")), "d": int("13D" in form),
             "u": f"{SEC}/Archives/edgar/data/{int(cik or subject[1])}/{acc.replace('-', '')}/{acc}-index.htm"}]


# ---------- headlines ----------
MONEY = re.compile(r"\b(stocks?|shares?|earnings|investors?|ceo|cfo|nasdaq|nyse|quarter(ly)?|revenue|profits?|analysts?|acqui\w+|merger|dividend|price target|insiders?|upgrades?|downgrades?|sec|ipo|billion|million)\b", re.I)


def about(title, name):
    """True if a headline is really about this company. One-word names like Eastern also need a money word."""
    words = re.sub(r"[^\w\s&.-]", " ", name).split()[:2]
    if not words or not re.search(r"\b" + r"\s+".join(map(re.escape, words)) + r"\b", title, re.I):
        return False
    return len(words) > 1 or bool(MONEY.search(title))


def headlines(web, feed, count):
    """Links to news about the busiest stocks, from the free GDELT index. If it is down, old headlines stay."""
    busy = {}
    for t in feed["trades"]:
        if t["b"] and not t["a"] and t["f"][:10] >= str(today() - dt.timedelta(10)):
            b = busy.setdefault(t["s"], [t["n"], set(), 0])
            b[1].add(t["w"])
            b[2] += t["q"] * t["p"]
    order = sorted(busy, key=lambda s: (-len(busy[s][1]), -busy[s][2]))[:count]
    fresh, bad = [], 0
    for s in order:
        if bad >= 2:
            break
        name = re.sub(r'["()]', "", busy[s][0])
        if len(name) < 5:
            continue
        time.sleep(12)
        raw = web.get("https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
            {"query": f'"{name}" sourcelang:english', "mode": "artlist", "format": "json", "maxrecords": 25, "timespan": "3d", "sort": "datedesc"}), tries=1)
        if raw is None:
            bad += 1
            continue
        try:
            found = json.loads(raw)["articles"] if raw.strip() not in ("", "{}") else []
        except (ValueError, KeyError):
            bad += 1
            continue
        kept = 0
        for a in found:
            d, u = str(a.get("seendate", "")), str(a.get("url", ""))
            title = re.sub(r"\s+", " ", html.unescape(str(a.get("title", "")))).strip()
            if kept < 4 and about(title, name) and u.startswith("https://") and re.match(r"\d{8}T\d{4}", d):
                fresh.append({"s": s, "t": title[:160], "u": u, "d": str(a.get("domain", "")), "f": f"{d[:4]}-{d[4:6]}-{d[6:8]}T{d[9:11]}:{d[11:13]}"})
                kept += 1
    return fresh


# ---------- company size ----------
def quarters(n):
    y, q = today().year, (today().month - 1) // 3 + 1
    for _ in range(n):
        yield f"CY{y}Q{q}"
        y, q = (y - 1, 4) if q == 1 else (y, q - 1)


def frames(web, path, n, instant=True):
    """The newest value each company reported for one item: {cik: value}."""
    best = {}
    for quarter in quarters(n):
        raw = web.get(f"https://data.sec.gov/api/xbrl/frames/{path}/{quarter}{'I' if instant else ''}.json", tries=2)
        for d in (json.loads(raw).get("data", []) if raw else []):
            if d.get("val", 0) > 0 and str(d["end"]) > best.get(d["cik"], ("",))[0]:
                best[d["cik"]] = (str(d["end"]), float(d["val"]))
    return {k: v[1] for k, v in best.items()}


def sizes(feed, ciks, shares, average, public):
    """Estimates what each company is worth: {symbol: (dollars, came from a recent price)}.
    Shares times the newest price in a filing if there is one, or else the public value in its last annual report.
    An insider's own shares also set a minimum, which helps with new or foreign companies."""
    price, held = {}, {}
    for t in sorted(feed["trades"], key=lambda t: t["f"]):
        price[t["s"]] = t["p"]
        held[t["s"]] = max(held.get(t["s"], 0), t["h"] * t["p"], t["q"] * t["p"])
    out = {}
    for s in {r["s"] for k in ("trades", "ann", "stakes") for r in feed[k]}:
        cik = ciks.get(s.replace(".", "-"))
        count = shares.get(cik) or average.get(cik)
        if count and s in price:
            out[s] = (max(count * price[s], held[s]), 1)
        elif cik in public:
            out[s] = (max(public[cik], held.get(s, 0)), 0)
        elif s in held:
            out[s] = (held[s], 0)
    return out


def big_enough(feed, size):
    """Drops companies under the minimum, and those whose size can't be worked out."""
    keep = {s for s, (v, _) in size.items() if v >= MIN_CAP}
    for k in ("trades", "ann", "stakes", "news"):
        feed[k] = [r for r in feed[k] if r["s"] in keep]
    feed["caps"] = {s: round(size[s][0]) for s in sorted(keep) if size[s][1]}
    return feed


# ---------- putting it together ----------
def load(web, url):
    """The last run's data. A missing file means this is the first run; any other error stops the update."""
    if not url:
        return None
    before = web.failed
    raw = web.get(url)
    if web.failed > before:
        sys.exit("Could not read the live site, so nothing was changed.")
    return json.loads(raw) if raw else None


def trim(feed):
    old, oldnews = str(today() - dt.timedelta(KEEP_DAYS)), str(today() - dt.timedelta(NEWS_DAYS))
    for k, cut in (("trades", old), ("stakes", old), ("ann", str(today() - dt.timedelta(14))), ("news", oldnews)):
        rows, seen = [], set()
        for r in sorted(feed[k], key=lambda r: r["f"], reverse=True):
            key = (r["u"],) if k == "news" else (r["i"], r.get("b"))
            late = k == "trades" and r["t"] < str(today() - dt.timedelta(60))  # old trades that were reported late
            if "n" in r:
                r["n"] = lower_short(r["n"])
            if r["f"][:10] >= cut and not late and key not in seen:
                seen.add(key)
                rows.append(r)
        feed[k] = rows
    return feed


def main():
    contact = os.environ.get("SEC_CONTACT", "").strip()
    if "@" not in contact:
        sys.exit("Set SEC_CONTACT to your name and email first. The SEC requires it.")
    web, site = Web(contact), os.environ.get("SITE_URL", "").rstrip("/")
    stamp = f"?t={int(time.time())}"
    feed = load(web, f"{site}/data/feed.json{stamp}" if site else "")
    state = load(web, f"{site}/data/state.json{stamp}" if site else "") or {}
    if state.get("version") != VERSION:
        feed, state = None, {}
    first = feed is None
    feed = {k: (feed or {}).get(k, []) for k in ("trades", "ann", "stakes", "news")}
    seen = dict(state.get("seen", {}))

    raw = web.get(f"{SEC}/files/company_tickers.json")
    if not raw:
        sys.exit("The SEC could not be reached, so nothing was changed.")
    tickers, ciks = {}, {}
    for c in json.loads(raw).values():
        tickers.setdefault(int(c["cik_str"]), c["ticker"].upper())
        ciks[c["ticker"].upper().replace(".", "-")] = int(c["cik_str"])

    new = find(web, seen, BACKFILL_DAYS if first else 3)
    todo = sorted(new.items(), reverse=True)[:MAX_FILINGS]
    print(len(new), "new filings,", len(todo), "to read")

    def read(item):
        acc, (form, url) = item
        text = web.get(url, limit=24_000 if form == "8-K" else 3_000_000)
        if not text:
            return acc, form, None
        return acc, form, ([t for t in read_form4(text, acc) if good_price(t)] if form == "4" else read_8k(text, acc, tickers) if form == "8-K"
                           else read_stake(text, acc, form, tickers))
    ok = 0
    with cf.ThreadPoolExecutor(6) as pool:
        for acc, form, rows in pool.map(read, todo):
            if rows is None:
                continue  # try again next time
            ok += 1
            seen[acc] = str(today())
            feed["trades" if form == "4" else "ann" if form == "8-K" else "stakes"] += rows
    if todo and ok < len(todo) / 2:
        sys.exit("Most filings could not be read, so nothing was changed.")
    shares = frames(web, "dei/EntityCommonStockSharesOutstanding/shares", 5)
    average = frames(web, "us-gaap/WeightedAverageNumberOfSharesOutstandingBasic/shares", 4, instant=False)
    public = frames(web, "dei/EntityPublicFloat/USD", 8)
    print("company sizes:", len(shares), len(average), len(public))
    if len(shares) > 1000 and len(public) > 1000:
        before = len({r["s"] for r in feed["trades"] + feed["ann"] + feed["stakes"]})
        size = sizes(feed, ciks, shares, average, public)
        big_enough(feed, size)
        after = len({r["s"] for r in feed["trades"] + feed["ann"] + feed["stakes"]})
        print(f"kept {after} of {before} companies; size unknown for {before - len(size)}")
    else:
        print("company sizes were not available, so small companies may show until the next update")
    if os.environ.get("NEWS", "on") != "off":
        feed["news"] += headlines(web, feed, 15)
    trim(feed)
    feed["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = str(today() - dt.timedelta(12))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "feed.json").write_text(json.dumps(feed, separators=(",", ":"), ensure_ascii=False), "utf-8")
    (OUT / "state.json").write_text(json.dumps({"version": VERSION, "seen": {a: d for a, d in seen.items() if d >= keep}}, separators=(",", ":")), "utf-8")
    print({k: len(v) for k, v in feed.items() if isinstance(v, list)})


if __name__ == "__main__":
    main()
