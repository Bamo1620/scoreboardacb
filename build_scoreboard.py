#!/usr/bin/env python3
"""Builds site/index.html: a big, simple scoreboard for the teams in config.json.

Runs on GitHub's servers. For each team it asks TheSportsDB (free, no sign-up)
for the team's last result and next game, in any competition, and writes a
plain black-and-white page sized for a 6-inch e-reader.
"""
import html
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

API = "https://www.thesportsdb.com/api/v1/json/"
FREE_KEY = "123"           # TheSportsDB's public free key
GAME_LENGTH = timedelta(hours=2, minutes=30)

TEXT = {
    "es": {
        "title": "Baloncesto",
        "last": "Último partido",
        "next": "Próximo partido",
        "playing": "JUGANDO AHORA",
        "playing_note": "El resultado aparece al terminar el partido",
        "no_last": "Sin resultados recientes",
        "no_next": "Sin partidos programados",
        "updated": "Actualizado",
        "days": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
        "months": ["ene", "feb", "mar", "abr", "may", "jun",
                   "jul", "ago", "sep", "oct", "nov", "dic"],
        "today": "hoy",
        "tomorrow": "mañana",
        "yesterday": "ayer",
    },
    "en": {
        "title": "Basketball",
        "last": "Last game",
        "next": "Next game",
        "playing": "PLAYING NOW",
        "playing_note": "The score appears when the game ends",
        "no_last": "No recent results",
        "no_next": "No games scheduled",
        "updated": "Updated",
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        "today": "today",
        "tomorrow": "tomorrow",
        "yesterday": "yesterday",
    },
}


def fail(message):
    """Stop with a clear message. GitHub keeps showing the last good page."""
    print("\n*** PROBLEM: " + message + "\n", file=sys.stderr)
    sys.exit(1)


def api_get(endpoint, team_id):
    key = os.environ.get("THESPORTSDB_KEY", "").strip() or FREE_KEY
    url = "%s%s/%s?id=%s" % (API, key, endpoint, team_id)
    request = urllib.request.Request(url, headers={"User-Agent": "family-scoreboard/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.load(response)
            break
        except urllib.error.HTTPError as err:
            if err.code == 429 and attempt < 2:
                time.sleep(65)          # too many requests: wait a minute and retry
                continue
            fail("TheSportsDB answered with HTTP error %s." % err.code)
        except (urllib.error.URLError, ValueError) as err:
            if attempt < 2:
                time.sleep(10)
                continue
            fail("Could not read TheSportsDB: %s" % err)
    # The last-games list comes back as "results", the next-games list as "events".
    return (data or {}).get("results") or (data or {}).get("events") or []


def game_time(event, tz):
    """TheSportsDB gives times in UTC."""
    stamp = (event.get("strTimestamp") or "").replace("Z", "")
    try:
        when = datetime.fromisoformat(stamp[:19])
    except ValueError:
        day = event.get("dateEvent") or "1970-01-01"
        clock = (event.get("strTime") or "00:00:00")[:8]
        try:
            when = datetime.fromisoformat(day + "T" + clock)
        except ValueError:
            when = datetime.fromisoformat(day)
    return when.replace(tzinfo=timezone.utc).astimezone(tz)


def name_for(event, side, team):
    """Show our team under the name chosen in config.json; others as TheSportsDB names them."""
    if str(event.get("id%sTeam" % side) or "") == str(team["id"]):
        return team["name"]
    return event.get("str%sTeam" % side) or "?"


def score(event, side):
    value = event.get("int%sScore" % side)
    return "-" if value in (None, "") else str(value)


def nice_date(when, now, t, with_time):
    if when.date() == now.date():
        day = t["today"]
    elif when.date() == (now + timedelta(days=1)).date():
        day = t["tomorrow"]
    elif when.date() == (now - timedelta(days=1)).date():
        day = t["yesterday"]
    else:
        day = "%s %d %s" % (t["days"][when.weekday()], when.day, t["months"][when.month - 1])
    return day + (" · %02d:%02d" % (when.hour, when.minute) if with_time else "")


def score_table(event, team):
    home, away = name_for(event, "Home", team), name_for(event, "Away", team)
    hs, as_ = score(event, "Home"), score(event, "Away")
    try:
        home_won, away_won = int(hs) > int(as_), int(as_) > int(hs)
    except ValueError:
        home_won = away_won = False
    row = '<tr class="%s"><td class="team">%s</td><td class="pts">%s</td></tr>'
    return ('<table class="score">'
            + row % ("win" if home_won else "", html.escape(home), hs)
            + row % ("win" if away_won else "", html.escape(away), as_)
            + "</table>")


def competition(event):
    league = event.get("strLeague") or ""
    return ' · <span class="comp">%s</span>' % html.escape(league) if league else ""


def team_card(team, last, upcoming, now, tz, t):
    parts = ['<section><h2>%s</h2>' % html.escape(team["name"])]
    nxt = upcoming[0] if upcoming else None
    started = nxt is not None and game_time(nxt, tz) <= now < game_time(nxt, tz) + GAME_LENGTH

    if started:
        parts.append('<p class="live">%s</p>' % t["playing"])
        parts.append('<p class="when">%s%s</p>' % (
            nice_date(game_time(nxt, tz), now, t, True), competition(nxt)))
        parts.append('<p class="match">%s – %s</p>' % (
            html.escape(name_for(nxt, "Home", team)), html.escape(name_for(nxt, "Away", team))))
        parts.append('<p class="note">%s</p>' % t["playing_note"])
        nxt = upcoming[1] if len(upcoming) > 1 else None

    if not started:
        parts.append('<p class="label">%s</p>' % t["last"])
        if last:
            g = last[0]
            parts.append('<p class="when">%s%s</p>' % (
                nice_date(game_time(g, tz), now, t, False), competition(g)))
            parts.append(score_table(g, team))
        else:
            parts.append('<p class="when">%s</p>' % t["no_last"])
        parts.append('<p class="label">%s</p>' % t["next"])
        if nxt:
            parts.append('<p class="when">%s%s</p>' % (
                nice_date(game_time(nxt, tz), now, t, True), competition(nxt)))
            parts.append('<p class="match">%s – %s</p>' % (
                html.escape(name_for(nxt, "Home", team)),
                html.escape(name_for(nxt, "Away", team))))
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
  .comp {{ font-size: 0.62rem; }}
  .live {{ font-size: 0.85rem; font-weight: bold; background: #000; color: #fff;
           display: inline-block; padding: 0.12rem 0.35rem; margin: 0.25rem 0; }}
  .note {{ font-size: 0.62rem; margin: 0.15rem 0 0; }}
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

    # Test mode: read games from a file instead of the internet.
    sample = os.environ.get("SAMPLE_GAMES")
    samples = json.load(open(sample, encoding="utf-8")) if sample else None

    cards = []
    for team in config["teams"]:
        if samples:
            last = samples[str(team["id"])]["last"]
            upcoming = samples[str(team["id"])]["next"]
        else:
            last = api_get("eventslast.php", team["id"])
            upcoming = api_get("eventsnext.php", team["id"])
        last = sorted(last, key=lambda e: game_time(e, tz), reverse=True)
        # Drop a game that finished but whose result TheSportsDB hasn't added yet.
        upcoming = sorted((e for e in upcoming if game_time(e, tz) + GAME_LENGTH > now),
                          key=lambda e: game_time(e, tz))
        print("%s (id %s): last game %s, next game %s" % (
            team["name"], team["id"],
            last[0].get("strEvent") if last else "none found",
            upcoming[0].get("strEvent") if upcoming else "none found"))
        if not last and not upcoming:
            fail("Nothing came back for %s (id %s). Check its id in config.json: it's the "
                 "number in the team's thesportsdb.com address." % (team["name"], team["id"]))
        cards.append(team_card(team, last, upcoming, now, tz, t))

    page = PAGE.format(
        lang=lang,
        refresh=int(config.get("refresh_minutes", 10)) * 60,
        title=t["title"],
        cards="\n".join(cards),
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
