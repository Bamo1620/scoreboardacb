#!/usr/bin/env python3
"""Builds site/index.html: a paged basketball scoreboard for an e-reader.

Runs on GitHub's servers every 30 minutes:
  * TheSportsDB (free, no sign-up): each team's last result, next game and badges
  * Wikipedia: the league tables, for the standings page
Page 1 is the team that played most recently (or is playing now), then the
other team(s), then the standings. Tap the right half of the screen (or press
a right / page-down button) to move on; the last page leads back to the first.
"""
import base64
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

SPORTSDB = "https://www.thesportsdb.com/api/v1/json/"
FREE_KEY = "123"                       # TheSportsDB's public free key
WIKI_API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "family-basketball-scoreboard/2.0 (personal e-ink display)"
GAME_LENGTH = timedelta(hours=2, minutes=30)

TEXT = {
    "es": {
        "last": "Último partido", "next": "Próximo partido", "live": "Jugando ahora",
        "live_note": "El resultado aparece al terminar el partido",
        "win": "Victoria", "loss": "Derrota", "draw": "Empate",
        "by": "por", "point": "punto", "points": "puntos",
        "competition": "Competición", "round": "Jornada", "venue": "Pabellón",
        "crowd": "Público", "position": "Clasificación",
        "home": "en casa", "away": "fuera",
        "in_days": "en {n} días", "today": "hoy", "tomorrow": "mañana", "yesterday": "ayer",
        "no_last": "Sin resultados recientes", "no_next": "Sin partidos programados",
        "standings": "Clasificación", "pos": "Pos", "team": "Equipo", "w": "V", "l": "D",
        "no_table": "Clasificación no disponible ahora mismo",
        "record": "{w}V · {l}D", "place": "{p}º",
        "updated": "Actualizado", "tap_hint": "Toca la pantalla para verla completa",
        "source": "Datos: TheSportsDB y Wikipedia",
        "days": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
        "months": ["ene", "feb", "mar", "abr", "may", "jun",
                   "jul", "ago", "sep", "oct", "nov", "dic"],
    },
    "en": {
        "last": "Last game", "next": "Next game", "live": "Playing now",
        "live_note": "The score appears when the game ends",
        "win": "Win", "loss": "Loss", "draw": "Draw",
        "by": "by", "point": "point", "points": "points",
        "competition": "Competition", "round": "Round", "venue": "Arena",
        "crowd": "Crowd", "position": "Standing",
        "home": "home", "away": "away",
        "in_days": "in {n} days", "today": "today", "tomorrow": "tomorrow", "yesterday": "yesterday",
        "no_last": "No recent results", "no_next": "No games scheduled",
        "standings": "Standings", "pos": "Pos", "team": "Team", "w": "W", "l": "L",
        "no_table": "Standings not available right now",
        "record": "{w}W · {l}L", "place": "#{p}",
        "updated": "Updated", "tap_hint": "Tap the screen to go full screen",
        "source": "Data: TheSportsDB and Wikipedia",
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    },
}


# ---------------------------------------------------------------- helpers

def fail(message):
    """Stop with a clear message. GitHub keeps showing the last good page."""
    print("\n*** PROBLEM: " + message + "\n", file=sys.stderr)
    sys.exit(1)


def esc(text):
    return html.escape(str(text if text is not None else ""))


def simplify(text):
    """Lower case, accents removed: 'Covirán' -> 'coviran'."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def fetch(url, retries=3, wait=10):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            if err.code == 429 and attempt < retries - 1:
                time.sleep(65)              # too many requests: wait a minute
                continue
            if attempt < retries - 1 and err.code >= 500:
                time.sleep(wait)
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(wait)
                continue
            raise


def sportsdb(endpoint, team_id):
    key = os.environ.get("THESPORTSDB_KEY", "").strip() or FREE_KEY
    try:
        data = json.loads(fetch("%s%s/%s?id=%s" % (SPORTSDB, key, endpoint, team_id)))
    except (urllib.error.URLError, ValueError) as err:
        fail("Could not read TheSportsDB (%s): %s" % (endpoint, err))
    # The last-games list comes back as "results", the next-games list as "events".
    return (data or {}).get("results") or (data or {}).get("events") or []


BADGES = {}


def badge_data(url):
    """Download a team badge once and embed it in the page (no extra loading on the e-reader)."""
    if not url:
        return None
    if url in BADGES:
        return BADGES[url]
    BADGES[url] = None
    for candidate in (url + "/small", url):
        try:
            raw = fetch(candidate, retries=1)
        except Exception:
            continue
        kind = "png" if raw[:4] == b"\x89PNG" else "jpeg" if raw[:2] == b"\xff\xd8" else None
        if kind:
            BADGES[url] = "data:image/%s;base64,%s" % (kind, base64.b64encode(raw).decode())
            break
    return BADGES[url]


# ---------------------------------------------------------------- dates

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


# ---------------------------------------------------------------- standings (Wikipedia)

class TableGrabber(HTMLParser):
    """Collects every table on a Wikipedia page as rows of cell texts."""

    def __init__(self):
        super().__init__()
        self.tables, self.row, self.cell, self.depth, self.skip = [], None, None, 0, 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.tables.append([])
        elif tag == "tr" and self.depth == 1:
            self.row = []
        elif tag in ("td", "th") and self.row is not None and self.depth == 1:
            self.cell = []
        elif tag in ("style", "sup"):
            self.skip += 1
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "table":
            self.depth -= 1
        elif tag in ("td", "th") and self.cell is not None and self.depth == 1:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None and self.depth == 1:
            if self.row:
                self.tables[-1].append(self.row)
            self.row = None
        elif tag in ("style", "sup") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)


def league_table(page_title):
    """First table on the page with Pos, Team, W and L columns -> list of rows."""
    params = urllib.parse.urlencode({
        "action": "parse", "page": page_title, "prop": "text", "format": "json",
        "formatversion": "2", "redirects": "1"})
    data = json.loads(fetch(WIKI_API + "?" + params))
    if "error" in data:
        raise ValueError(data["error"].get("info", "unknown Wikipedia error"))
    grabber = TableGrabber()
    grabber.feed(data["parse"]["text"])
    for table in grabber.tables:
        for i, header in enumerate(table[:3]):
            heads = [simplify(h) for h in header]
            col = {}
            for j, h in enumerate(heads):
                if h.startswith("pos") and "pos" not in col:
                    col["pos"] = j
                elif h.startswith("team") and "team" not in col:
                    col["team"] = j
                elif h in ("w", "won") and "w" not in col:
                    col["w"] = j
                elif h in ("l", "lost") and "l" not in col:
                    col["l"] = j
            if len(col) < 4:
                continue
            rows = []
            for cells in table[i + 1:]:
                if len(cells) <= max(col.values()):
                    continue
                pos = re.sub(r"\D", "", cells[col["pos"]])
                w = re.sub(r"\D", "", cells[col["w"]])
                l = re.sub(r"\D", "", cells[col["l"]])
                if not (pos and w and l):
                    continue
                team = re.sub(r"\s*\([A-Z, ]+\)$", "", cells[col["team"]]).strip()
                rows.append({"pos": int(pos), "team": team, "w": int(w), "l": int(l)})
            if len(rows) >= 6:
                return rows
    raise ValueError("no league table found on the page")


def season_label(now):
    """Spanish seasons run Sept-June: Dec 2026 -> '2026–27'."""
    start = now.year if now.month >= 8 else now.year - 1
    return "%d–%02d" % (start, (start + 1) % 100)


def find_row(rows, team):
    words = [simplify(w) for w in team.get("match", [])]
    for row in rows or []:
        if any(w in simplify(row["team"]) for w in words):
            return row
    return None


# ---------------------------------------------------------------- page pieces

def initials(name):
    skip = {"cb", "club", "de", "fundacion", "baloncesto", "basket", "bc", "the"}
    words = [w for w in re.split(r"[\s\-]+", simplify(name)) if w and w not in skip]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def badge_img(url, name, cls):
    data = badge_data(url)
    if data:
        return '<img class="%s" src="%s" alt="">' % (cls, data)
    return '<div class="%s mono">%s</div>' % (cls, esc(initials(name)))


def side(event, which, team):
    """Name and badge for one side of a game; our team uses the name from config.json."""
    ours = str(event.get("id%sTeam" % which) or "") == str(team["id"])
    name = team["name"] if ours else (event.get("str%sTeam" % which) or "?")
    return {"name": name, "badge": event.get("str%sTeamBadge" % which), "ours": ours}


def score_of(event, which):
    value = event.get("int%sScore" % which)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def league_name(event):
    return re.sub(r"^Spanish\s+", "", event.get("strLeague") or "")


def tile(label, value):
    if not value:
        return ""
    return '<div class="tile"><div class="tl">%s</div><div class="tv">%s</div></div>' % (
        esc(label), esc(value))


def team_page(team, last, upcoming, standing, now, tz, t, total, index):
    nxt = upcoming[0] if upcoming else None
    live = nxt is not None and game_time(nxt, tz) <= now < game_time(nxt, tz) + GAME_LENGTH
    out = ['<section class="page" data-key="team-%s">' % esc(team["id"])]

    head = '<header><div class="tname">%s</div>' % esc(team["name"])
    if standing:
        head += '<div class="tpos">%s · %s</div>' % (
            esc(t["place"].format(p=standing["pos"])),
            esc(t["record"].format(w=standing["w"], l=standing["l"])))
    out.append(head + "</header>")
    out.append('<div class="body"><div class="colA">')

    if live:
        home, away = side(nxt, "Home", team), side(nxt, "Away", team)
        out.append('<div class="chip inv">%s</div>' % esc(t["live"]).upper())
        out.append('<div class="when">%s</div>' % esc(nice_date(game_time(nxt, tz), now, t, True)))
        out.append('<div class="duel">'
                   '<div class="sidebox">%s<div class="sname">%s</div></div>'
                   '<div class="vs">vs</div>'
                   '<div class="sidebox">%s<div class="sname">%s</div></div></div>' % (
                       badge_img(home["badge"], home["name"], "badge"), esc(home["name"]),
                       badge_img(away["badge"], away["name"], "badge"), esc(away["name"])))
        out.append('<div class="banner">%s</div>' % esc(t["live_note"]))
        out.append('</div><div class="colB">')
        out.append('<div class="tiles">%s%s%s</div>' % (
            tile(t["competition"], league_name(nxt)),
            tile(t["round"], nxt.get("intRound")),
            tile(t["venue"], nxt.get("strVenue"))))
        nxt = upcoming[1] if len(upcoming) > 1 else None
        if nxt is None and last:
            # The free plan only gives one upcoming game, so show the previous result instead.
            g = last[0]
            home, away = side(g, "Home", team), side(g, "Away", team)
            other = away if home["ours"] else home
            hs, as_ = score_of(g, "Home"), score_of(g, "Away")
            out.append('<div class="nextbox"><div class="nl">%s</div>'
                       '<div class="nrow">%s<div class="ntext"><div class="nopp">%s</div>'
                       '<div class="nwhen">%s · %s %s–%s %s</div></div></div></div>' % (
                           esc(t["last"]).upper(), badge_img(other["badge"], other["name"], "mini"),
                           esc(other["name"]), esc(nice_date(game_time(g, tz), now, t, False)),
                           esc(initials(home["name"])), "-" if hs is None else hs,
                           "-" if as_ is None else as_, esc(initials(away["name"]))))
            out.append("</div></div>")
            out.append(dots(total, index))
            out.append("</section>")
            return "\n".join(out)
    elif last:
        g = last[0]
        home, away = side(g, "Home", team), side(g, "Away", team)
        hs, as_ = score_of(g, "Home"), score_of(g, "Away")
        out.append('<div class="chip">%s · %s</div>' % (
            esc(t["last"]).upper(), esc(nice_date(game_time(g, tz), now, t, False))))
        out.append('<div class="duel">'
                   '<div class="sidebox">%s<div class="sname">%s</div></div>'
                   '<div class="scores%s"><span class="%s">%s</span><span class="dash">–</span>'
                   '<span class="%s">%s</span></div>'
                   '<div class="sidebox">%s<div class="sname">%s</div></div></div>' % (
                       badge_img(home["badge"], home["name"], "badge"), esc(home["name"]),
                       " long" if len("%s%s" % (hs, as_)) > 4 else "",
                       "big" if (hs or 0) >= (as_ or 0) else "big thin", "-" if hs is None else hs,
                       "big" if (as_ or 0) >= (hs or 0) else "big thin", "-" if as_ is None else as_,
                       badge_img(away["badge"], away["name"], "badge"), esc(away["name"])))
        if hs is not None and as_ is not None:
            mine, theirs = (hs, as_) if home["ours"] else (as_, hs)
            diff = abs(mine - theirs)
            word = t["win"] if mine > theirs else t["loss"] if mine < theirs else t["draw"]
            margin = "" if diff == 0 else " %s %d %s" % (
                t["by"], diff, t["point"] if diff == 1 else t["points"])
            out.append('<div class="banner %s">%s%s</div>' % (
                "inv" if mine > theirs else "", esc(word).upper(), esc(margin)))
        out.append('</div><div class="colB">')
        crowd = g.get("intSpectators")
        out.append('<div class="tiles">%s%s%s%s</div>' % (
            tile(t["competition"], league_name(g)),
            tile(t["round"], g.get("intRound")),
            tile(t["venue"], g.get("strVenue")),
            tile(t["crowd"], "{:,}".format(int(crowd)).replace(",", ".") if str(crowd or "").isdigit() and int(crowd) > 0 else None)))
    else:
        out.append('<div class="chip">%s</div><p class="empty">%s</p></div><div class="colB">' % (
            esc(t["last"]).upper(), esc(t["no_last"])))

    out.append('<div class="nextbox">')
    out.append('<div class="nl">%s</div>' % esc(t["next"]).upper())
    if nxt:
        home, away = side(nxt, "Home", team), side(nxt, "Away", team)
        other = away if home["ours"] else home
        when = game_time(nxt, tz)
        days = (when.date() - now.date()).days
        countdown = t["in_days"].format(n=days) if days > 1 else ""
        out.append('<div class="nrow">%s<div class="ntext"><div class="nopp">%s</div>'
                   '<div class="nwhen">%s%s · %s</div></div></div>' % (
                       badge_img(other["badge"], other["name"], "mini"), esc(other["name"]),
                       esc(nice_date(when, now, t, True)),
                       (" · " + esc(countdown)) if countdown else "",
                       esc(t["home"] if home["ours"] else t["away"])))
    else:
        out.append('<div class="nwhen">%s</div>' % esc(t["no_next"]))
    out.append("</div>")
    out.append("</div></div>")
    out.append(dots(total, index))
    out.append("</section>")
    return "\n".join(out)


def standings_page(teams, tables, t, total, index):
    out = ['<section class="page" data-key="standings">',
           '<header><div class="tname">%s</div></header>' % esc(t["standings"]),
           '<div class="body leagues">']
    for team in teams:
        rows = tables.get(team.get("standings_page"))
        out.append('<div class="league"><div class="lname">%s</div>' % esc(team.get("league", "")))
        mine = find_row(rows, team)
        if not rows or not mine:
            out.append('<p class="empty">%s</p></div>' % esc(t["no_table"]))
            continue
        i = rows.index(mine)
        start = max(0, min(i - 2, len(rows) - 5))
        window = rows[start:start + 5]
        lines = []
        if start > 0:
            lines.append(table_row(rows[0], False))
            if start > 1:
                lines.append('<tr class="gap"><td colspan="4">···</td></tr>')
        lines += [table_row(r, r is mine) for r in window]
        out.append('<table class="stand"><tr><th>%s</th><th class="lt">%s</th><th>%s</th><th>%s</th></tr>%s</table></div>' % (
            esc(t["pos"]), esc(t["team"]), esc(t["w"]), esc(t["l"]), "".join(lines)))
    out.append("</div>")
    out.append(dots(total, index))
    out.append("</section>")
    return "\n".join(out)


def table_row(row, mine):
    return '<tr class="%s"><td>%d</td><td class="lt">%s</td><td>%d</td><td>%d</td></tr>' % (
        "me" if mine else "", row["pos"], esc(row["team"]), row["w"], row["l"])


def dots(total, index):
    return '<div class="dots">%s</div>' % "".join(
        '<span class="%s"></span>' % ("on" if i == index else "") for i in range(total))


# ---------------------------------------------------------------- the whole page

PAGE = """<!DOCTYPE html>
<html lang="{lang}" class="{rot_class}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
<title>{title}</title>
<style>
  /* Sizes follow the screen width, so it fits whatever size the e-reader reports. */
  html {{ font-size: 4.2vw; }}
  html, body {{ margin: 0; background: #fff; color: #000; height: 100%; overflow: hidden; }}
  body {{ font-family: sans-serif; -webkit-user-select: none; user-select: none; }}
  .page {{ display: none; box-sizing: border-box; height: 100vh; padding: 0.8rem 0.9rem 1.6rem; position: relative; }}
  .page.show {{ display: block; }}
  header {{ border-bottom: 0.16rem solid #000; padding-bottom: 0.3rem; margin-bottom: 0.6rem; }}
  .tname {{ font-size: 1.45rem; font-weight: bold; }}
  .tpos {{ font-size: 0.8rem; margin-top: 0.1rem; }}
  .chip {{ display: inline-block; font-size: 0.62rem; font-weight: bold; letter-spacing: 0.06em;
          border: 0.07rem solid #000; padding: 0.12rem 0.4rem; }}
  .inv {{ background: #000; color: #fff; }}
  .when {{ font-size: 0.75rem; margin-top: 0.3rem; }}
  .duel {{ display: table; width: 100%; margin: 1rem 0 0.8rem; table-layout: fixed; }}
  .duel > div {{ display: table-cell; vertical-align: middle; text-align: center; }}
  .sidebox {{ width: 30%; }}
  .badge {{ width: 5rem; height: 5rem; object-fit: contain; display: block; margin: 0 auto;
           filter: grayscale(1) contrast(1.2); }}
  .mono {{ border: 0.12rem solid #000; border-radius: 50%; line-height: 4.8rem; font-size: 1.6rem;
          font-weight: bold; box-sizing: border-box; filter: none; }}
  .sname {{ font-size: 0.62rem; margin-top: 0.25rem; line-height: 1.2; }}
  .scores {{ white-space: nowrap; }}
  .big {{ font-size: 2.6rem; font-weight: bold; }}
  .thin {{ font-weight: normal; }}
  .dash {{ font-size: 1.6rem; margin: 0 0.15rem; vertical-align: 0.4rem; }}
  .vs {{ font-size: 1.4rem; font-style: italic; }}
  .banner {{ text-align: center; font-size: 0.9rem; font-weight: bold; padding: 0.35rem;
            border: 0.07rem solid #000; margin: 0.3rem 0 0.9rem; }}
  .tiles {{ font-size: 0; margin: 0 -0.15rem; }}
  .tile {{ display: inline-block; width: 50%; box-sizing: border-box; padding: 0.15rem; vertical-align: top; }}
  .tl {{ font-size: 0.5rem; text-transform: uppercase; letter-spacing: 0.05em; border-top: 0.07rem solid #000; padding-top: 0.15rem; }}
  .tv {{ font-size: 0.72rem; font-weight: bold; margin-top: 0.05rem; }}
  .nextbox {{ position: absolute; left: 0.9rem; right: 0.9rem; bottom: 1.7rem;
             border: 0.12rem solid #000; padding: 0.4rem 0.5rem; }}
  .nl {{ font-size: 0.55rem; letter-spacing: 0.06em; font-weight: bold; margin-bottom: 0.25rem; }}
  .nrow {{ display: table; width: 100%; }}
  .nrow > * {{ display: table-cell; vertical-align: middle; }}
  .mini {{ width: 1.9rem; height: 1.9rem; object-fit: contain; filter: grayscale(1) contrast(1.2); }}
  .mini.mono {{ display: inline-block; line-height: 1.7rem; font-size: 0.65rem; text-align: center; border-width: 0.08rem; }}
  .ntext {{ padding-left: 0.45rem; }}
  .nopp {{ font-size: 0.85rem; font-weight: bold; }}
  .nwhen {{ font-size: 0.65rem; }}
  .league {{ margin-bottom: 0.8rem; }}
  .lname {{ font-size: 0.7rem; font-weight: bold; text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 0.2rem; }}
  table.stand {{ width: 100%; border-collapse: collapse; font-size: 0.8rem; }}
  .stand th {{ font-size: 0.55rem; text-align: center; border-bottom: 0.07rem solid #000; padding: 0.1rem; }}
  .stand td {{ text-align: center; padding: 0.18rem 0.1rem; border-bottom: 0.04rem solid #000; }}
  .stand .lt {{ text-align: left; }}
  .stand tr.me td {{ background: #000; color: #fff; font-weight: bold; }}
  .stand tr.gap td {{ border: none; padding: 0; font-size: 0.6rem; }}
  .empty {{ font-size: 0.75rem; }}
  .dots {{ position: absolute; bottom: 0.7rem; left: 0; right: 0; text-align: center; font-size: 0; }}
  .dots span {{ display: inline-block; width: 0.4rem; height: 0.4rem; border: 0.07rem solid #000;
               border-radius: 50%; margin: 0 0.2rem; }}
  .dots span.on {{ background: #000; }}
  .foot {{ position: absolute; bottom: 0.15rem; left: 0; right: 0; text-align: center; font-size: 0.45rem; }}
  .full .hint {{ display: none; }}
  /* Landscape: the e-reader lies on its side, so the whole page is turned to match.
     Everything below sits in the normal flow (no absolute positions), so nothing can overlap. */
  html.land {{ font-size: 4.1vw; }}
  html.land #app {{ position: absolute; top: 0; left: 0; width: 100vh; height: 100vw; overflow: hidden;
                   -webkit-transform-origin: 0 0; transform-origin: 0 0; }}
  html.r90 #app {{ -webkit-transform: translateX(100vw) rotate(90deg); transform: translateX(100vw) rotate(90deg); }}
  html.r270 #app {{ -webkit-transform: translateY(100vh) rotate(-90deg); transform: translateY(100vh) rotate(-90deg); }}
  html.land .page {{ height: 100vw; padding: 0.6rem 1rem 1.15rem; }}
  html.land .page.show {{ display: flex; flex-direction: column; }}
  .land header {{ flex: none; display: flex; align-items: baseline; margin-bottom: 0.5rem; padding-bottom: 0.2rem; }}
  .land .tname {{ flex: 1 1 auto; min-width: 0; font-size: 1.5rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .land .tpos {{ flex: none; margin: 0 0 0 1rem; font-size: 0.9rem; font-weight: bold; }}
  .land .body {{ flex: 1 1 auto; min-height: 0; display: flex; }}
  .land .colA {{ flex: 0 0 58%; min-width: 0; box-sizing: border-box; display: flex; flex-direction: column;
                padding-right: 0.9rem; border-right: 0.07rem solid #000; }}
  .land .colB {{ flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; padding-left: 0.9rem; }}
  .land .chip {{ align-self: flex-start; flex: none; }}
  .land .when {{ flex: none; margin-top: 0.2rem; }}
  .land .duel {{ flex: none; margin: auto 0 0.7rem; }}         /* score + banner sit together, centred */
  .land .sidebox {{ width: 26%; }}
  .land .duel > div {{ vertical-align: top; }}                   /* badges line up even if a name wraps */
  .land .duel > .scores, .land .duel > .vs {{ padding: 0.25rem 0.25rem 0; line-height: 3.1rem; overflow: hidden; }}
  .land .badge {{ width: 3.6rem; height: 3.6rem; }}
  .land .badge.mono {{ line-height: 3.36rem; font-size: 1.25rem; }}
  .land .sname {{ font-size: 0.6rem; line-height: 1.2; max-height: 2.4em; overflow: hidden; }}
  .land .big {{ font-size: 2.7rem; }}
  .land .scores.long .big {{ font-size: 2.1rem; }}
  .land .scores.long .dash {{ font-size: 1.4rem; vertical-align: 0.35rem; }}
  .land .dash {{ font-size: 1.8rem; vertical-align: 0.5rem; }}
  .land .vs {{ font-size: 1.3rem; }}
  .land .banner {{ flex: none; margin: 0 0 auto; font-size: 0.85rem; line-height: 1.25; }}
  .land .tiles {{ flex: none; margin: 0; }}
  .land .tile {{ display: block; width: auto; padding: 0 0 0.4rem; }}
  .land .tile:first-child .tl {{ border-top: none; padding-top: 0; }}
  .land .tv {{ font-size: 0.75rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .land .nextbox {{ position: static; flex: none; margin-top: auto; padding: 0.35rem 0.5rem; }}
  .land .nrow {{ display: flex; align-items: center; }}
  .land .nrow > * {{ display: block; }}
  .land .nrow > .mini {{ flex: none; }}
  .land .nrow > .ntext {{ flex: 1 1 auto; min-width: 0; }}
  .land .nopp {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .land .nwhen {{ font-size: 0.6rem; line-height: 1.3; }}
  .land .empty {{ margin: 0.6rem 0 0; }}
  .land .dots {{ position: static; flex: none; margin-top: 0.45rem; }}
  .land .foot {{ bottom: 0.25rem; }}
  .land .leagues {{ justify-content: space-between; }}
  .land .league {{ flex: 0 0 47%; min-width: 0; margin: 0; }}
  .land table.stand {{ table-layout: fixed; font-size: 0.75rem; }}
  .land .stand th:first-child {{ width: 1.8rem; }}
  .land .stand th:nth-child(3), .land .stand th:nth-child(4) {{ width: 1.5rem; }}
  .land .stand td.lt {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .land .stand td {{ padding: 0.16rem 0.1rem; }}
</style>
</head>
<body>
<div id="app">
{pages}
<div class="foot" id="foot">{updated} {stamp}<span class="hint"> · {hint}</span></div>
</div>
<script>
(function () {{
  var REFRESH = {refresh_ms}, IDLE = 180000, ROTATE = {rotate};   // fetch new scores; go back to page 1 after 3 min
  var current = 0, idleTimer = null;

  function pages() {{ return document.querySelectorAll('.page'); }}
  function show(i) {{
    var list = pages(), n = list.length;
    if (!n) return;
    current = ((i % n) + n) % n;
    for (var k = 0; k < n; k++) list[k].className = 'page' + (k === current ? ' show' : '');
    fit(list[current]);
  }}
  // Shrink a big score until it fits its space (fonts differ between devices).
  function fit(pg) {{
    var all = pg.querySelectorAll('.scores');
    for (var i = 0; i < all.length; i++) {{
      var el = all[i], bigs = el.querySelectorAll('.big');
      if (!bigs.length) continue;
      for (var b = 0; b < bigs.length; b++) bigs[b].style.fontSize = '';
      var size = parseFloat(window.getComputedStyle(bigs[0]).fontSize), guard = 0;
      while (el.scrollWidth > el.clientWidth && guard++ < 30) {{
        size = size * 0.94;
        for (var b2 = 0; b2 < bigs.length; b2++) bigs[b2].style.fontSize = size + 'px';
      }}
    }}
  }}
  function poke() {{
    clearTimeout(idleTimer);
    idleTimer = setTimeout(function () {{ show(0); }}, IDLE);
  }}
  function isFull() {{
    return !!(document.fullscreenElement || document.mozFullScreenElement);
  }}
  function goFull() {{
    var el = document.documentElement;
    var req = el.requestFullscreen || el.mozRequestFullScreen;
    if (req) {{ try {{ req.call(el); }} catch (e) {{}} }}
  }}
  function markFull() {{
    document.body.className = isFull() ? 'full' : '';
  }}
  document.addEventListener('fullscreenchange', markFull);
  document.addEventListener('mozfullscreenchange', markFull);

  document.addEventListener('click', function (e) {{
    poke();
    if (!isFull() && (document.documentElement.requestFullscreen || document.documentElement.mozRequestFullScreen)) {{
      goFull(); return;
    }}
    var x = e.clientX, w = window.innerWidth || document.documentElement.clientWidth;
    var h = window.innerHeight || document.documentElement.clientHeight;
    if (ROTATE === 90) {{ x = e.clientY; w = h; }}          // page turned: its left is the screen's top
    else if (ROTATE === 270) {{ x = h - e.clientY; w = h; }}
    show(x < w * 0.3 ? current - 1 : current + 1);
  }});
  document.addEventListener('keydown', function (e) {{
    var k = e.key || '', c = e.keyCode;
    var next = ['ArrowRight', 'Right', 'ArrowDown', 'Down', 'PageDown', ' ', 'Enter'];
    var prev = ['ArrowLeft', 'Left', 'ArrowUp', 'Up', 'PageUp'];
    if (next.indexOf(k) >= 0 || c === 39 || c === 40 || c === 34 || c === 32 || c === 13) {{
      poke(); show(current + 1); e.preventDefault();
    }} else if (prev.indexOf(k) >= 0 || c === 37 || c === 38 || c === 33) {{
      poke(); show(current - 1); e.preventDefault();
    }}
  }});

  // Fetch the new page in the background and swap it in: no reload, so full screen stays on.
  function refresh() {{
    var key = (pages()[current] || {{}}).getAttribute ? pages()[current].getAttribute('data-key') : null;
    var xhr = new XMLHttpRequest();
    xhr.open('GET', location.pathname + '?t=' + new Date().getTime(), true);
    xhr.onload = function () {{
      if (xhr.status !== 200) return;
      var doc = new DOMParser().parseFromString(xhr.responseText, 'text/html');
      var fresh = doc.getElementById('app');
      if (!fresh) return;
      document.getElementById('app').innerHTML = fresh.innerHTML;
      var list = pages(), target = 0;
      for (var k = 0; k < list.length; k++) if (list[k].getAttribute('data-key') === key) target = k;
      show(target);
    }};
    xhr.send();
  }}
  setInterval(refresh, REFRESH);
  function refit() {{ var p = pages()[current]; if (p) fit(p); }}
  window.addEventListener('resize', refit);              // e.g. entering full screen
  window.addEventListener('load', refit);
  setTimeout(refit, 800);
  markFull();
  show(0);
  poke();
}})();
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
    season = season_label(now)

    sample = os.environ.get("SAMPLE_GAMES")          # test mode: read from a file instead
    samples = json.load(open(sample, encoding="utf-8")) if sample else None

    teams = []
    for team in config["teams"]:
        team = dict(team)
        if team.get("standings_page"):
            team["standings_page"] = team["standings_page"].replace("{season}", season)
        if samples:
            last = samples[str(team["id"])]["last"]
            upcoming = samples[str(team["id"])]["next"]
        else:
            last = sportsdb("eventslast.php", team["id"])
            upcoming = sportsdb("eventsnext.php", team["id"])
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
        playing = bool(upcoming) and game_time(upcoming[0], tz) <= now
        latest = game_time(last[0], tz) if last else datetime(1970, 1, 1, tzinfo=tz)
        teams.append({"team": team, "last": last, "upcoming": upcoming,
                      "order": (1 if playing else 0, latest)})

    # Main page = the team playing now, or else the one that played most recently.
    teams.sort(key=lambda x: x["order"], reverse=True)

    tables = {}
    for item in teams:
        page = item["team"].get("standings_page")
        if not page or page in tables:
            continue
        if samples:
            tables[page] = samples.get("tables", {}).get(page)
            continue
        try:
            tables[page] = league_table(page)
            print("Standings: %d teams read from Wikipedia page '%s'." % (len(tables[page]), page))
        except Exception as err:                     # standings are a bonus: never fail the run
            tables[page] = None
            print("Standings: could not read Wikipedia page '%s' (%s). "
                  "The standings page will say they're unavailable." % (page, err))

    total = len(teams) + 1
    sections = []
    for i, item in enumerate(teams):
        team = item["team"]
        standing = find_row(tables.get(team.get("standings_page")), team)
        sections.append(team_page(team, item["last"], item["upcoming"], standing,
                                  now, tz, t, total, i))
    sections.append(standings_page([x["team"] for x in teams], tables, t, total, len(teams)))

    rotate = int(config.get("rotate", 0)) % 360
    if rotate not in (0, 90, 270):
        fail('"rotate" in config.json must be 0 (upright), 90 or 270 (on its side).')
    page = PAGE.format(
        lang=lang, title=t["standings"], rotate=rotate,
        rot_class="" if rotate == 0 else "land r%d" % rotate,
        refresh_ms=int(config.get("refresh_minutes", 10)) * 60000,
        pages="\n".join(sections), updated=t["updated"],
        stamp=nice_date(now, now, t, True), hint=t["tap_hint"])
    out_dir = os.path.join(here, "site")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print("Scoreboard written.")


if __name__ == "__main__":
    main()
