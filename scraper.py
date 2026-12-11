import csv
import io
import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

ESPN_LEAGUES = {
    "eng.1": "Premier League", "esp.1": "La Liga", "ita.1": "Serie A",
    "ger.1": "Bundesliga", "fra.1": "Ligue 1",
    "uefa.champions": "Champions League", "uefa.europa": "Europa League",
    "eng.2": "Championship", "ita.2": "Italy Serie B", "ger.2": "2. Bundesliga",
    "esp.2": "La Liga 2", "fra.2": "Ligue 2", "ned.2": "Eerste Divisie",
    "rou.1": "Romania SuperLiga", "ned.1": "Eredivisie", "bel.1": "Belgium Pro League",
    "por.1": "Primeira Liga", "nor.1": "Norway Eliteserien", "fin.1": "Finland Veikkausliiga",
    "swe.1": "Sweden Allsvenskan", "den.1": "Denmark Superliga", "pol.1": "Poland Ekstraklasa",
    "tur.1": "Turkey Super Lig", "gre.1": "Greece Super League", "aut.1": "Austria Bundesliga",
    "sui.1": "Switzerland Super League", "sco.1": "Scotland Premiership", "usa.1": "MLS"
}

FD_MAIN = {
    "eng.1": "E0", "eng.2": "E1", "esp.1": "SP1", "esp.2": "SP2",
    "ita.1": "I1", "ita.2": "I2", "ger.1": "D1", "ger.2": "D2",
    "fra.1": "F1", "fra.2": "F2", "ned.1": "N1", "bel.1": "B1",
    "por.1": "P1", "tur.1": "T1", "gre.1": "G1", "sco.1": "SC0"
}

FD_EXTRA = {
    "rou.1": "ROU", "nor.1": "NOR", "fin.1": "FIN", "swe.1": "SWE",
    "den.1": "DNK", "pol.1": "POL", "aut.1": "AUT", "sui.1": "SWZ"
}

APIFOOTBALL_LEAGUES = {
    "alb.1": (310, "Albania Superliga"),
    "rou.2": (284, "Romania Liga 2"),
}

def fetch_text(url, extra_headers=None, timeout=20):
    hdrs = dict(HEADERS)
    if extra_headers:
        hdrs.update(extra_headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")

def month_list(start_dt, end_dt):
    months = []
    y, m = start_dt.year, start_dt.month
    while (y, m) <= (end_dt.year, end_dt.month):
        months.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months

def scrape_espn(league, months):
    matches = {}
    for ym in months:
        url = f"https://site.web.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard?dates={ym}&limit=200"
        try:
            data = json.loads(fetch_text(url))
            for ev in data.get("events", []):
                comp = (ev.get("competitions") or [None])[0]
                if not comp:
                    continue
                comps = comp.get("competitors", [])
                h = next((c for c in comps if c.get("homeAway") == "home"), None)
                a = next((c for c in comps if c.get("homeAway") == "away"), None)
                if not h or not a:
                    continue
                done = bool(comp.get("status", {}).get("type", {}).get("completed"))
                try:
                    hs, as_ = int(h.get("score")), int(a.get("score"))
                except (TypeError, ValueError):
                    hs, as_, done = None, None, False
                ts = int(datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).timestamp() * 1000)
                matches[ev["id"]] = {
                    "id": ev["id"], "t": ts,
                    "h": {"id": h["team"]["id"], "n": h["team"].get("displayName") or h["team"].get("name")},
                    "a": {"id": a["team"]["id"], "n": a["team"].get("displayName") or a["team"].get("name")},
                    "hs": hs, "as": as_, "done": done
                }
        except Exception as e:
            print(f"[ESPN] {league} {ym} skipped: {e}")
    return sorted(matches.values(), key=lambda m: m["t"])

def scrape_fd_main(code):
    rows = []
    for season in ("2526", "2627"):
        url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
        try:
            for r in csv.DictReader(io.StringIO(fetch_text(url))):
                if not r.get("HomeTeam") or not r.get("FTHG"):
                    continue
                rows.append({
                    "d": r.get("Date", ""), "h": r["HomeTeam"].strip(), "a": r["AwayTeam"].strip(),
                    "oH": float(r.get("PSH") or r.get("B365H") or 0),
                    "oD": float(r.get("PSD") or r.get("B365D") or 0),
                    "oA": float(r.get("PSA") or r.get("B365A") or 0),
                    "oO25": float(r.get("P>2.5") or r.get("B365>2.5") or 0),
                })
        except Exception:
            pass
    return rows

def scrape_fd_extra(code):
    rows = []
    url = f"https://www.football-data.co.uk/new/{code}.csv"
    try:
        for r in csv.DictReader(io.StringIO(fetch_text(url))):
            season = r.get("Season", "")
            if not any(y in season for y in ("2025", "2026", "2027")):
                continue
            if not r.get("Home") or not r.get("HG"):
                continue
            rows.append({
                "d": r.get("Date", ""), "h": r["Home"].strip(), "a": r["Away"].strip(),
                "oH": float(r.get("PSH") or r.get("AvgH") or 0),
                "oD": float(r.get("PSD") or r.get("AvgD") or 0),
                "oA": float(r.get("PSA") or r.get("AvgA") or 0),
                "oO25": 0.0,
            })
    except Exception:
        pass
    return rows

def scrape_apifootball(league_id, api_key):
    matches = {}
    hdrs = {"x-apisports-key": api_key}
    for season in (2025, 2026):
        url = f"https://v3.football.api-sports.io/fixtures?league={league_id}&season={season}"
        try:
            data = json.loads(fetch_text(url, extra_headers=hdrs))
            for item in data.get("response", []):
                fx, tm, gl = item["fixture"], item["teams"], item["goals"]
                done = fx["status"]["short"] in ("FT", "AET", "PEN")
                matches[str(fx["id"])] = {
                    "id": "af_" + str(fx["id"]),
                    "t": int(fx["timestamp"]) * 1000,
                    "h": {"id": "af_" + str(tm["home"]["id"]), "n": tm["home"]["name"]},
                    "a": {"id": "af_" + str(tm["away"]["id"]), "n": tm["away"]["name"]},
                    "hs": gl["home"], "as": gl["away"], "done": done
                }
        except Exception as e:
            print(f"[API-FB] {league_id}/{season} skipped: {e}")
    return sorted(matches.values(), key=lambda m: m["t"])

def process_league(args):
    lg, months = args
    ms = scrape_espn(lg, months)
    odds = scrape_fd_main(FD_MAIN[lg]) if lg in FD_MAIN else (scrape_fd_extra(FD_EXTRA[lg]) if lg in FD_EXTRA else [])
    print(f"[ESPN] {lg}: {len(ms)} matches, {len(odds)} odds")
    return lg, ms, odds

def main():
    now = datetime.now(timezone.utc)
    months = month_list(now - timedelta(days=420), now + timedelta(days=35))
    api_key = os.environ.get("APIFOOTBALL_KEY", "").strip()

    out = {"updated": now.isoformat(), "meta": dict(ESPN_LEAGUES), "leagues": {}, "odds": {}}

    with ThreadPoolExecutor(max_workers=8) as ex:
        for lg, ms, odds in ex.map(process_league, [(lg, months) for lg in ESPN_LEAGUES]):
            out["leagues"][lg] = ms
            if odds:
                out["odds"][lg] = odds

    if api_key:
        for slug, (lid, name) in APIFOOTBALL_LEAGUES.items():
            out["meta"][slug] = name
            out["leagues"][slug] = scrape_apifootball(lid, api_key)
            print(f"[API-FB] {slug}: {len(out['leagues'][slug])} matches")

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("Saved data.json")

if __name__ == "__main__":
    main()
