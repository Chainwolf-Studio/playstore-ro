"""Discover Google Play games and verify developer country from public listings."""
import argparse
import csv
import re
import sqlite3
import time
import os
from urllib.error import HTTPError
import unicodedata
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, parse_qs
from urllib.request import Request, urlopen
from lxml import html

BASE = "https://play.google.com"
CATEGORIES = "ACTION ADVENTURE ARCADE BOARD CARD CASINO CASUAL EDUCATIONAL MUSIC PUZZLE RACING ROLE_PLAYING SIMULATION SPORTS STRATEGY TRIVIA WORD".split()
DEFAULT_QUERIES = ["Romanian games", "jocuri romanesti", "jocuri Romania", "Amber Studio", "Tapps Romania", "Ovilex", "Atypical Games", "Mobila Games", "Frojo Apps", "Pixel Federation Romania", "Chainwolf Studio"]

def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c)).strip()

def fetch(path, market):
    url = urljoin(BASE, path)
    if urlsplit(url).netloc != "play.google.com":
        raise ValueError("Unexpected host")
    url += ("&" if "?" in url else "?") + urlencode({"hl": "en", "gl": market})
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=25) as response:
        return html.fromstring(response.read(), parser=html.HTMLParser(encoding="utf-8"))

def links(root):
    ids = []
    for href in root.xpath('//a/@href'):
        u = urlsplit(urljoin(BASE, href))
        if u.netloc == "play.google.com" and u.path == "/store/apps/details":
            app_id = parse_qs(u.query).get("id", [""])[0]
            if re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", app_id):
                ids.append(app_id)
    return list(dict.fromkeys(ids))

def details(root, target="Romania"):
    title = root.xpath('//*[@itemprop="name"]')
    genre = root.xpath('//*[@itemprop="genre"]//a/@href')
    dev = root.xpath('//a[starts-with(@href,"/store/apps/developer?") or starts-with(@href,"/store/apps/dev?")]')
    section = root.xpath('//*[normalize-space(text())="About the developer"]/following-sibling::*[1]')
    country = ""
    if section:
        # Country is the final line of the address field, not arbitrary page text.
        address = section[0].xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," mHsyY ")]')
        if address:
            lines = [x.strip() for x in address[0].text_content().splitlines() if x.strip()]
            if lines:
                country = lines[-1]
        else:
            # Personal accounts sometimes expose a standalone country.
            fields = section[0].xpath('./div')
            for field in fields[2:]:
                value = field.text_content().strip()
                if normalize(value) == normalize(target):
                    country = value
    return (title[0].text_content().strip() if title else "",
            dev[0].text_content().strip() if dev else "",
            dev[0].get("href") if dev else None,
            next((g.split("/")[-1] for g in genre if "/category/GAME" in g), ""),
            country)

class PauseScan(Exception):
    pass

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--country", default="Romania")
    p.add_argument("--market", default="RO", help="Store market, independent of developer country")
    p.add_argument("--limit", type=int, default=100, help="Maximum new app checks per run")
    p.add_argument("--delay", type=float, default=1.0)
    p.add_argument("--db", default="scan.sqlite")
    p.add_argument("--output", default="games.csv")
    p.add_argument("--query", action="append", default=[])
    p.add_argument("--seed", action="append", default=[])
    p.add_argument("--no-discovery", action="store_true")
    p.add_argument("--request-limit", type=int, default=120)
    p.add_argument("--continuous", action="store_true")
    p.add_argument("--pause", type=int, default=900)
    p.add_argument("--discovery-limit", type=int, default=12)
    p.add_argument("--seed-csv", help="Previously verified results to restore when starting with an empty database")
    args = p.parse_args()
    if args.delay < 0.5 or min(args.limit,args.request_limit,args.discovery_limit) < 1 or args.pause < 60:
        p.error("Minimum delay: 0.5 seconds; limit must be positive")
    db = sqlite3.connect(args.db)
    db.execute("CREATE TABLE IF NOT EXISTS apps(id TEXT PRIMARY KEY, title TEXT, developer TEXT, genre TEXT, country TEXT, checked INTEGER DEFAULT 0)")
    db.execute("CREATE TABLE IF NOT EXISTS portfolios(path TEXT PRIMARY KEY)")
    def enqueue(ids):
        db.executemany("INSERT OR IGNORE INTO apps(id) VALUES (?)", ((x,) for x in ids))
        db.commit()
    db.execute("CREATE TABLE IF NOT EXISTS sources(path TEXT PRIMARY KEY, last_scan REAL DEFAULT 0)")
    db.execute("CREATE TABLE IF NOT EXISTS pending_portfolios(path TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS scan_meta(key TEXT PRIMARY KEY, value REAL)")
    if args.seed_csv and not db.execute("SELECT 1 FROM apps LIMIT 1").fetchone():
        with open(args.seed_csv, encoding="utf-8-sig", newline="") as src:
            for r in csv.DictReader(src):
                if normalize(r.get("developer_country","")) == normalize(args.country) and r.get("category","").startswith("GAME"):
                    db.execute("INSERT OR IGNORE INTO apps VALUES (?,?,?,?,?,1)", (r["app_id"],r["title"],r["developer"],r["category"],r["developer_country"]))
        db.commit()
    enqueue(args.seed)
    paths = ["/store/search?" + urlencode({"q": q, "c": "apps"}) for q in (args.query or DEFAULT_QUERIES + [f"{c.lower()} games" for c in CATEGORIES])]
    paths += ["/store/apps/category/GAME_" + c for c in CATEGORIES]
    db.executemany("INSERT OR IGNORE INTO sources(path) VALUES (?)", ((x,) for x in paths))
    db.commit()

    def export():
        rows = [r for r in db.execute("SELECT id,title,developer,genre,country FROM apps WHERE checked=1 AND genre LIKE 'GAME%' ORDER BY title") if normalize(r[4]) == normalize(args.country)]
        tmp = args.output + ".tmp"
        with open(tmp, "w", encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(["app_id","title","developer","category","developer_country","google_play_url"])
            writer.writerows((*r, BASE + "/store/apps/details?" + urlencode({"id": r[0]})) for r in rows)
        os.replace(tmp, args.output)
        return len(rows)

    while True:
        cooldown = db.execute("SELECT value FROM scan_meta WHERE key='cooldown_until'").fetchone()
        if cooldown and cooldown[0] > time.time():
            remaining = cooldown[0] - time.time()
            print(f"Cooldown active for {remaining:.0f}s", flush=True)
            export()
            if not args.continuous:
                break
            time.sleep(remaining)
        requests = 0
        attempted = set()
        pause = args.pause
        def get(path):
            nonlocal requests, pause
            if requests >= args.request_limit:
                raise PauseScan("Request quota reached")
            time.sleep(args.delay)
            requests += 1
            try:
                return fetch(path, args.market)
            except HTTPError as e:
                if e.code in (403, 429, 503):
                    retry = e.headers.get("Retry-After", "")
                    pause = max(pause, int(retry) if retry.isdigit() else 1800)
                    db.execute("INSERT OR REPLACE INTO scan_meta VALUES (?,?)", ("cooldown_until",time.time()+pause))
                    db.commit()
                    raise PauseScan(f"HTTP {e.code}; cooling down for at least {pause}s") from e
                raise
        def portfolio_scan(path):
            enqueue(links(get(path)))
            db.execute("INSERT OR IGNORE INTO portfolios VALUES (?)", (path,))
            db.execute("DELETE FROM pending_portfolios WHERE path=?", (path,))
            db.commit()
        try:
            if not args.no_discovery:
                for (path,) in db.execute("SELECT path FROM sources ORDER BY last_scan,path LIMIT ?", (args.discovery_limit,)).fetchall():
                    try:
                        ids = links(get(path))
                        enqueue(ids)
                        db.execute("UPDATE sources SET last_scan=? WHERE path=?", (time.time(),path))
                        db.commit()
                        print(f"Discovery: {path} -> {len(ids)}", flush=True)
                    except PauseScan:
                        raise
                    except Exception as e:
                        print(f"Discovery error: {e}", flush=True)
            for (path,) in db.execute("SELECT path FROM pending_portfolios LIMIT 10").fetchall():
                try:
                    portfolio_scan(path)
                except PauseScan:
                    raise
                except Exception as e:
                    print(f"Portfolio error: {e}", flush=True)
            for _ in range(args.limit):
                pending = db.execute("SELECT id FROM apps WHERE checked=0 ORDER BY rowid").fetchall()
                app_id = next((r[0] for r in pending if r[0] not in attempted), None)
                if not app_id:
                    break
                attempted.add(app_id)
                try:
                    root = get("/store/apps/details?" + urlencode({"id": app_id}))
                    title, dev, portfolio, genre, country = details(root, args.country)
                    if not title:
                        raise ValueError("Listing title missing")
                    match = normalize(country) == normalize(args.country)
                    # Expand similar games for every confirmed game, not only matches.
                    if genre:
                        enqueue(links(root))
                    if match and portfolio and not db.execute("SELECT 1 FROM portfolios WHERE path=?", (portfolio,)).fetchone():
                        db.execute("INSERT OR IGNORE INTO pending_portfolios VALUES (?)",(portfolio,))
                    db.execute("UPDATE apps SET title=?,developer=?,genre=?,country=?,checked=1 WHERE id=?", (title,dev,genre,country,app_id))
                    db.commit()
                    print(f"{'MATCH' if match and genre else 'CHECK'} {app_id} | {country or 'unknown'} | {genre or 'not verified game'}", flush=True)
                    if match and genre:
                        export()
                except PauseScan:
                    raise
                except HTTPError as e:
                    if e.code in (404,410):
                        db.execute("UPDATE apps SET checked=2 WHERE id=?", (app_id,))
                        db.commit()
                    print(f"App error: {app_id}: {e}", flush=True)
                except Exception as e:
                    print(f"App error: {app_id}: {e}", flush=True)
        except PauseScan as e:
            print(e, flush=True)
        except KeyboardInterrupt:
            print("Interrupted; saving progress", flush=True)
            args.continuous = False
        finally:
            total = export()
            pending = db.execute("SELECT count(*) FROM apps WHERE checked=0").fetchone()[0]
            print(f"Batch: {requests} requests, {total} matching games, {pending} pending", flush=True)
            db.commit()
        if not args.continuous:
            break
        print(f"Next batch in {pause}s", flush=True)
        try:
            time.sleep(pause)
        except KeyboardInterrupt:
            break
    db.close()

if __name__ == "__main__":
    main()
