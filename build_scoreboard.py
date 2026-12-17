#!/usr/bin/env python3
"""Builds site/index.html: a big, simple scoreboard for the teams in config.json.

Runs on GitHub's servers. It asks API-Basketball for the whole ACB season
(one request), picks out the followed teams' live game, last result and next
game, and writes a plain black-and-white page sized for a 6-inch e-reader.
"""
import html
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API = "https://v1.basketball.api-sports.io"
LIVE = {"Q1", "Q2", "Q3", "Q4", "OT", "BT", "HT"}
FINISHED = {"FT", "AOT", "AWD"}
NOT_STARTED = {"NS"}

TEXT = {
    "es": {
        "title": "Baloncesto",
        "live": "EN DIRECTO",
        "last": "Último partido",
        "next": "Próximo partido",
        "no_last": "Todavía no ha jugado esta temporada",
        "no_next": "Sin partidos programados",
        "updated": "Actualizado",
        "status": {"Q1": "1er cuarto", "Q2": "2º cuarto", "Q3": "3er cuarto",
                   "Q4": "4º cuarto", "OT": "Prórroga", "BT": "Pausa", "HT": "Descanso"},
        "days": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
        "months": ["ene", "feb", "mar", "abr", "may", "jun",
                   "jul", "ago", "sep", "oct", "nov", "dic"],
        "today": "hoy",
        "tomorrow": "mañana",
    },
    "en": {
        "title": "Basketball",
        "live": "LIVE",
        "last": "Last game",
        "next": "Next game",
        "no_last": "No games played yet this season",
        "no_next": "No games scheduled",
        "updated": "Updated",
        "status": {"Q1": "1st quarter", "Q2": "2nd quarter", "Q3": "3rd quarter",
                   "Q4": "4th quarter", "OT": "Overtime", "BT": "Break", "HT": "Half time"},
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        "today": "today",
        "tomorrow": "tomorrow",
    },
}


def fail(message):
    """Stop with a clear message. GitHub keeps showing the last good page."""
    print("\n*** PROBLEM: " + message + "\n", file=sys.stderr)
    sys.exit(1)


def simplify(text):
    """Lower case, accents removed: 'Covirán' -> 'coviran'."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def api_get(path, **params):
    key = os.environ.get("API_SPORTS_KEY", "").strip()
    if not key:
        fail("The API_SPORTS_KEY secret is missing. See Phase 3 of the guide.")
    url = API + "/" + path + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"x-apisports-key": key})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as err:
        fail("API-Sports answered with HTTP error %s." % err.code)
    except urllib.error.URLError as err:
        fail("Could not reach API-Sports: %s" % err.reason)
    errors = data.get("errors")
    if errors:
        fail("API-Sports said: %s" % json.dumps(errors, ensure_ascii=False))
    return data.get("response") or []


def season_for(now):
    """ACB seasons run Sept-June: Dec 2026 -> '2026-2027', Mar 2027 -> '2026-2027'."""
    start = now.year if now.month >= 8 else now.year - 1
    return "%d-%d" % (start, start + 1)


def show_league_options():
    """Printed when the league looks wrong, so the right id can go in config.json."""
    print("Basketball leagues API-Sports has for Spain:")
    for item in api_get("leagues", country="Spain"):
        print("  id %-5s %s" % (item.get("id"), item.get("name")))


def game_time(game, tz):
    stamp = game.get("timestamp")
    if stamp:
        return datetime.fromtimestamp(int(stamp), tz)
    return datetime.fromisoformat(game["date"]).astimezone(tz)


def side_name(game, side):
    return ((game.get("teams") or {}).get(side) or {}).get("name") or "?"


def side_score(game, side):
    score = ((game.get("scores") or {}).get(side) or {}).get("total")
    return "-" if score is None else str(score)


def is_followed(game, team):
    names = simplify(side_name(game, "home")) + " | " + simplify(side_name(game, "away"))
    return any(simplify(word) in names for word in team["match"])


def nice_date(when, now, t, with_time):
    if when.date() == now.date():
        day = t["today"]
    elif when.date() == (now + timedelta(days=1)).date():
        day = t["tomorrow"]
    else:
        day = "%s %d %s" % (t["days"][when.weekday()], when.day, t["months"][when.month - 1])
    return day + (" · %02d:%02d" % (when.hour, when.minute) if with_time else "")


def score_lines(game):
    home, away = side_name(game, "home"), side_name(game, "away")
    hs, as_ = side_score(game, "home"), side_score(game, "away")
    try:
        home_won = int(hs) > int(as_)
        away_won = int(as_) > int(hs)
    except ValueError:
        home_won = away_won = False
    row = '<tr class="%s"><td class="team">%s</td><td class="pts">%s</td></tr>'
    return ('<table class="score">'
            + row % ("win" if home_won else "", html.escape(home), hs)
            + row % ("win" if away_won else "", html.escape(away), as_)
            + "</table>")


def team_card(team, games, now, tz, t):
    mine = [g for g in games if is_followed(g, team)]
    status = lambda g: ((g.get("status") or {}).get("short") or "").upper()
    live = [g for g in mine if status(g) in LIVE]
    done = sorted((g for g in mine if status(g) in FINISHED), key=lambda g: game_time(g, tz))
    coming = sorted((g for g in mine if status(g) in NOT_STARTED
                     and game_time(g, tz) > now - timedelta(hours=3)),
                    key=lambda g: game_time(g, tz))

    parts = ['<section><h2>%s</h2>' % html.escape(team["name"])]
    if live:
        g = live[0]
        label = t["status"].get(status(g), status(g))
        parts.append('<p class="live">%s · %s</p>' % (t["live"], html.escape(label)))
        parts.append(score_lines(g))
    else:
        parts.append('<p class="label">%s</p>' % t["last"])
        if done:
            g = done[-1]
            parts.append('<p class="when">%s</p>' % nice_date(game_time(g, tz), now, t, False))
            parts.append(score_lines(g))
        else:
            parts.append('<p class="when">%s</p>' % t["no_last"])
    parts.append('<p class="label">%s</p>' % t["next"])
    if coming:
        g = coming[0]
        parts.append('<p class="when">%s</p>' % nice_date(game_time(g, tz), now, t, True))
        parts.append('<p class="match">%s – %s</p>' % (
            html.escape(side_name(g, "home")), html.escape(side_name(g, "away"))))
    else:
        parts.append('<p class="when">%s</p>' % t["no_next"])
    parts.append("</section>")
    return "\n".join(parts)


PAGE = """<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{refresh}">
<title>{title}</title>
<style>
  /* Sizes follow the screen width, so it fits whatever size the e-reader reports. */
  html {{ font-size: 4.2vw; }}
  html, body {{ margin: 0; background: #fff; color: #000; }}
  body {{ font-family: sans-serif; padding: 0.6rem 0.75rem; }}
  h1 {{ font-size: 1.1rem; margin: 0 0 0.2rem; border-bottom: 0.14rem solid #000; padding-bottom: 0.2rem; }}
  section {{ border-bottom: 0.07rem solid #000; padding: 0.3rem 0 0.45rem; }}
  h2 {{ font-size: 1.3rem; margin: 0.15rem 0 0.2rem; }}
  .label {{ font-size: 0.62rem; text-transform: uppercase; letter-spacing: 0.05em; margin: 0.4rem 0 0.05rem; }}
  .when {{ font-size: 0.78rem; margin: 0 0 0.1rem; }}
  .live {{ font-size: 0.85rem; font-weight: bold; background: #000; color: #fff;
           display: inline-block; padding: 0.12rem 0.35rem; margin: 0.25rem 0; }}
  table.score {{ width: 100%; border-collapse: collapse; font-size: 1.05rem; }}
  table.score td {{ padding: 0.05rem 0; }}
  td.pts {{ text-align: right; width: 3em; font-weight: bold; }}
  tr.win td {{ font-weight: bold; }}
  .match {{ font-size: 0.9rem; margin: 0; }}
  footer {{ font-size: 0.58rem; margin-top: 0.4rem; }}
</style>
</head>
<body>
<h1>{title}</h1>
{cards}
<footer>{updated} {stamp}</footer>
<script>
  // Backup for the refresh tag above: reload the page every {refresh} seconds.
  setTimeout(function () {{ location.reload(); }}, {refresh}000);
</script>
</body>
</html>
"""


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    lang = config.get("language", "es")
    t = TEXT.get(lang, TEXT["es"])
    tz = ZoneInfo(config.get("timezone", "Europe/Madrid"))
    now = datetime.now(tz)
    season = config.get("season", "auto")
    if season == "auto":
        season = season_for(now)
    league = config.get("league_id")

    # Test mode: read games from a file instead of the internet.
    sample = os.environ.get("SAMPLE_GAMES")
    if sample:
        with open(sample, encoding="utf-8") as f:
            games = json.load(f)["response"]
    else:
        print("Asking API-Sports for league %s, season %s ..." % (league, season))
        games = api_get("games", league=league, season=season, timezone=str(tz))
        print("Got %d games." % len(games))
        if not games:
            show_league_options()
            fail("No games came back for league %s, season %s. Check the list above "
                 "for the ACB's id and put it in config.json as league_id." % (league, season))
        league_name = ((games[0].get("league") or {}).get("name")) or ""
        print("League name from API-Sports: %s" % league_name)
        if "acb" not in simplify(league_name) and "endesa" not in simplify(league_name):
            show_league_options()
            fail("League %s is '%s', which does not look like the ACB. Put the ACB's id "
                 "from the list above in config.json as league_id." % (league, league_name))

    for team in config["teams"]:
        found = sum(1 for g in games if is_followed(g, team))
        print("%s: %d games found." % (team["name"], found))
        if found == 0:
            names = sorted({side_name(g, s) for g in games for s in ("home", "away")})
            print("Team names in this league: " + ", ".join(names))
            fail("No games matched %s. Change its 'match' words in config.json to part of "
                 "one of the names listed above." % team["name"])

    cards = "\n".join(team_card(team, games, now, tz, t) for team in config["teams"])
    page = PAGE.format(
        lang=lang,
        refresh=int(config.get("refresh_minutes", 10)) * 60,
        title=t["title"],
        cards=cards,
        updated=t["updated"],
        stamp=nice_date(now, now, t, True),
    )
    out_dir = os.path.join(here, "site")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print("Scoreboard written.")


if __name__ == "__main__":
    main()
