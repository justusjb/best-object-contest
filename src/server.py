#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BEST OBJECT CONTEST
A small party server: every guest adds one object (photo and title) and gives
100 coins to their favorite objects. At midnight the stage shows the winners.

Runs as one Python process, made for Railway (see README.md).
Start locally:   python3 src/server.py      then open http://localhost:8000

Environment variables (all optional):
  PORT          port to listen on (Railway sets this), default 8000
  DATA_DIR      folder for guests, votes and photos (on Railway: the volume, e.g. /data)
  ADMIN_PIN     PIN for the admin page and the stage; without it a 4-digit PIN is made up
                and printed in the log
  CONTEST_TZ    time zone for the default voting end (next midnight), default Europe/Berlin
"""

import base64
import datetime as dt
import json
import os
import random
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

# ----------------------------------------------------------------------
# Settings: feel free to change these
# ----------------------------------------------------------------------
WAEHRUNG = "coins"                      # name of the virtual coins
BUDGET = 100                            # coins per guest
SCHRITT = 10                            # coins per tap on + and -
EHRENPLAETZE = 3                        # number of winners shown on stage
ERSTE_JURYNUMMER = 101

# ----------------------------------------------------------------------
BASIS = os.path.dirname(os.path.abspath(__file__))
DATEN = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(BASIS), "contest_data")
BILDER = os.path.join(DATEN, "bilder")
ZUSTAND = os.path.join(DATEN, "zustand.json")

LOCK = threading.RLock()
S = {}
PORT = int(os.environ.get("PORT") or 8000)
ZEITZONE = ZoneInfo(os.environ.get("CONTEST_TZ") or "Europe/Berlin")
FEHLVERSUCHE = {}


def jetzt_ms():
    return int(time.time() * 1000)


def naechste_mitternacht_ms():
    morgen = dt.datetime.now(ZEITZONE).date() + dt.timedelta(days=1)
    return int(dt.datetime(morgen.year, morgen.month, morgen.day, tzinfo=ZEITZONE).timestamp() * 1000)


def standard_zuschlag_ms():
    return naechste_mitternacht_ms()


def admin_pin():
    return os.environ.get("ADMIN_PIN") or S["pin"]


def neuer_zustand():
    return {
        "pin": "%04d" % secrets.randbelow(10000),
        "phase": "open",
        "closeAt": standard_zuschlag_ms(),
        "honors": EHRENPLAETZE,
        "guestUrl": "",
        "wifiSsid": "",
        "wifiPass": "",
        "testMode": False,
        "rev": int(time.time()),
        "nextPaddle": ERSTE_JURYNUMMER,
        "guests": {},
        "lots": {},
        "bids": {},
    }


def laden():
    global S
    os.makedirs(BILDER, exist_ok=True)
    if os.path.exists(ZUSTAND):
        with open(ZUSTAND, "r", encoding="utf-8") as f:
            S = json.load(f)
        for k, v in neuer_zustand().items():
            S.setdefault(k, v)
    else:
        S = neuer_zustand()
        speichern()


def speichern():
    tmp = ZUSTAND + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False)
    os.replace(tmp, ZUSTAND)


def phase():
    """Aktuelle Phase; beendet die Abstimmung automatisch zur eingestellten Zeit."""
    if S["phase"] == "open" and jetzt_ms() >= S["closeAt"]:
        S["phase"] = "closed"
        S["rev"] += 1
        speichern()
    return S["phase"]


def saeubern(text, maxlen):
    if not isinstance(text, str):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:maxlen]


def gast(token):
    return S["guests"].get(token) if token else None


def eigenes_los(token):
    for lid, lot in S["lots"].items():
        if lot["owner"] == token:
            return lid
    return None


def bild_url(name):
    return "/bilder/" + name


def los_oeffentlich(lot, token):
    return {
        "id": lot["id"],
        "no": lot["no"],
        "title": lot["title"],
        "img": bild_url(lot["img"]),
        "thumb": bild_url(lot["thumb"]),
        "mine": bool(token) and lot["owner"] == token,
        "ago": max(0, jetzt_ms() - lot["created"]),
    }


def freie_losnummer():
    belegt = {l["no"] for l in S["lots"].values()}
    grenze = max(99, 2 * len(belegt) + 20)
    return random.choice([n for n in range(1, grenze + 1) if n not in belegt])


def statistik():
    taler = 0
    bieter = 0
    for token, gebote in S["bids"].items():
        if token in S["guests"] and gebote:
            bieter += 1
            taler += sum(gebote.values())
    return {"guests": len(S["guests"]), "lots": len(S["lots"]),
            "coins": taler, "bidders": bieter}


def ergebnis():
    """Alle Exponate, sortiert nach Talern (bei Gleichstand: mehr Gäste zuerst)."""
    summe = {lid: [0, 0] for lid in S["lots"]}
    for token, gebote in S["bids"].items():
        if token not in S["guests"]:
            continue
        for lid, n in gebote.items():
            if lid in summe and n > 0:
                summe[lid][0] += n
                summe[lid][1] += 1
    reihe = sorted(S["lots"].values(),
                   key=lambda l: (-summe[l["id"]][0], -summe[l["id"]][1], l["no"]))
    out, platz, vorher = [], 0, None
    for i, lot in enumerate(reihe):
        wert = tuple(summe[lot["id"]])
        if wert != vorher:
            platz, vorher = i + 1, wert
        besitzer = S["guests"].get(lot["owner"])
        out.append({
            "id": lot["id"], "no": lot["no"], "title": lot["title"],
            "img": bild_url(lot["img"]), "thumb": bild_url(lot["thumb"]),
            "coins": wert[0], "bidders": wert[1], "place": platz,
            "honored": platz <= S["honors"] and wert[0] > 0,
            "name": besitzer["name"] if besitzer else "Unknown",
            "owner": lot["owner"],
        })
    return out


def ergebnis_fuer(token):
    res = []
    for r in ergebnis():
        e = dict((k, r[k]) for k in ("id", "no", "title", "img", "thumb",
                                      "coins", "bidders", "place", "honored"))
        e["name"] = r["name"] if r["honored"] else None
        e["mine"] = bool(token) and r["owner"] == token
        res.append(e)
    return res


def jpeg_aus(data):
    if not isinstance(data, str) or not data.startswith("data:image/jpeg;base64,"):
        return None
    try:
        roh = base64.b64decode(data.split(",", 1)[1])
    except ValueError:
        return None
    return roh if roh[:3] == b"\xff\xd8\xff" else None


def bild_schreiben(name, daten):
    with open(os.path.join(BILDER, name), "wb") as f:
        f.write(daten)


def bild_loeschen(name):
    try:
        os.remove(os.path.join(BILDER, name))
    except OSError:
        pass


def los_entfernen(lid):
    lot = S["lots"].pop(lid)
    for gebote in S["bids"].values():
        gebote.pop(lid, None)
    bild_loeschen(lot["img"])
    bild_loeschen(lot["thumb"])
    S["rev"] += 1


class Fehler(Exception):
    def __init__(self, code, text):
        Exception.__init__(self, text)
        self.code = code
        self.text = text


class Handler(BaseHTTPRequestHandler):
    server_version = "BestObjectContest/1.0"
    timeout = 60

    def log_message(self, fmt, *args):
        pass

    # ---------- Antworten ----------
    def senden(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json_antwort(self, obj, code=200):
        self.senden(code, json.dumps(obj, ensure_ascii=False),
                    "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            self.close_connection = True
            raise Fehler(413, "That is too big. Please use a smaller photo.")
        roh = self.rfile.read(n) if n else b""
        try:
            d = json.loads(roh.decode("utf-8") or "{}")
        except ValueError:
            raise Fehler(400, "Unreadable request.")
        if not isinstance(d, dict):
            raise Fehler(400, "Unreadable request.")
        return d

    def token(self):
        return self.headers.get("X-Bieter", "")

    def auto_url(self):
        """The address this page was opened on, e.g. https://contest.example.com"""
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost:%d" % PORT
        lokal = host.startswith(("localhost", "127.", "[::1]"))
        proto = self.headers.get("X-Forwarded-Proto") or ("http" if lokal else "https")
        return "%s://%s" % (proto.split(",")[0].strip(), host)

    def gaeste_url(self):
        return S["guestUrl"] or self.auto_url()

    def client_ip(self):
        weiter = self.headers.get("X-Forwarded-For", "")
        return weiter.split(",")[0].strip() or self.client_address[0]

    def admin_pruefen(self):
        ip = self.client_ip()
        zahl, bis = FEHLVERSUCHE.get(ip, (0, 0))
        if bis > time.time():
            raise Fehler(429, "Too many wrong PINs. Please wait a minute.")
        pin = self.headers.get("X-Pin", "")
        if pin and secrets.compare_digest(pin.encode(), admin_pin().encode()):
            FEHLVERSUCHE.pop(ip, None)
            return
        zahl += 1
        FEHLVERSUCHE[ip] = (0, time.time() + 60) if zahl >= 10 else (zahl, 0)
        raise Fehler(403, "Wrong PIN.")

    # ---------- Routing ----------
    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path in SEITEN:
                ctype, name = SEITEN[u.path]
                with open(os.path.join(BASIS, name), "rb") as f:
                    inhalt = f.read()
                return self.senden(200, inhalt, ctype, {"Cache-Control": "no-cache"})
            if u.path.startswith("/bilder/"):
                return self.bild(u.path[len("/bilder/"):])
            if u.path == "/api/state":
                return self.api_state(parse_qs(u.query))
            if u.path == "/api/admin":
                return self.api_admin()
            raise Fehler(404, "Not found.")
        except Fehler as e:
            self.json_antwort({"error": e.text}, e.code)

    def do_POST(self):
        wege = {
            "/api/register": self.api_register,
            "/api/login": self.api_login,
            "/api/lot": self.api_lot,
            "/api/lot/withdraw": self.api_withdraw,
            "/api/bids": self.api_bids,
            "/api/admin/settings": self.api_admin_settings,
            "/api/admin/phase": self.api_admin_phase,
            "/api/admin/delete-lot": self.api_admin_delete_lot,
            "/api/admin/delete-guest": self.api_admin_delete_guest,
            "/api/admin/reset": self.api_admin_reset,
        }
        weg = wege.get(urlparse(self.path).path)
        try:
            if not weg:
                raise Fehler(404, "Not found.")
            weg()
        except Fehler as e:
            self.json_antwort({"error": e.text}, e.code)

    # ---------- Dateien ----------
    def bild(self, name):
        if not re.fullmatch(r"[0-9a-f]+-[0-9a-f]+(-k)?\.jpg", name):
            raise Fehler(404, "Not found.")
        try:
            with open(os.path.join(BILDER, name), "rb") as f:
                daten = f.read()
        except OSError:
            raise Fehler(404, "Not found.")
        self.senden(200, daten, "image/jpeg",
                    {"Cache-Control": "public, max-age=31536000, immutable"})

    # ---------- Gäste ----------
    def api_state(self, q):
        token = self.token()
        try:
            client_rev = int(q.get("rev", ["0"])[0])
        except ValueError:
            client_rev = 0
        with LOCK:
            ph = phase()
            g = gast(token)
            out = {
                "phase": ph, "closeAt": S["closeAt"], "now": jetzt_ms(), "rev": S["rev"],
                "currency": WAEHRUNG, "budget": BUDGET, "step": SCHRITT,
                "honors": S["honors"], "stats": statistik(), "guestUrl": self.gaeste_url(),
                "testMode": S["testMode"], "me": None,
            }
            if g:
                out["me"] = {"name": g["name"], "paddle": g["paddle"],
                             "bids": dict(S["bids"].get(token, {}))}
            if client_rev != S["rev"]:
                out["lots"] = sorted((los_oeffentlich(l, token) for l in S["lots"].values()),
                                     key=lambda x: x["no"])
            if ph == "revealed":
                out["results"] = ergebnis_fuer(token)
        self.json_antwort(out)

    def api_register(self):
        name = saeubern(self.body(10000).get("name"), 40)
        if not name:
            raise Fehler(400, "Please enter your name.")
        with LOCK:
            token = secrets.token_urlsafe(18)
            nummer = S["nextPaddle"]
            S["nextPaddle"] += 1
            S["guests"][token] = {"name": name, "paddle": nummer, "joined": jetzt_ms()}
            speichern()
        self.json_antwort({"token": token, "paddle": nummer, "name": name})

    def api_login(self):
        d = self.body(10000)
        name = saeubern(d.get("name"), 40).casefold()
        try:
            nummer = int(d.get("paddle"))
        except (TypeError, ValueError):
            raise Fehler(400, "Please enter your guest number.")
        with LOCK:
            for token, g in S["guests"].items():
                if g["paddle"] == nummer and g["name"].casefold() == name:
                    return self.json_antwort({"token": token, "paddle": nummer, "name": g["name"]})
        raise Fehler(404, "Name and guest number do not match.")

    def api_lot(self):
        token = self.token()
        d = self.body(20 * 1024 * 1024)
        titel = saeubern(d.get("title"), 80)
        bild = d.get("image")
        bild_roh = jpeg_aus(bild) if bild else None
        klein_roh = jpeg_aus(d.get("thumb")) if bild else None
        if bild and (not bild_roh or not klein_roh):
            raise Fehler(400, "The photo could not be read.")
        if not titel:
            raise Fehler(400, "Please give your object a title.")
        with LOCK:
            if not gast(token):
                raise Fehler(401, "Please join first.")
            if phase() != "open":
                raise Fehler(409, "Voting is closed, you can no longer add an object.")
            lid = eigenes_los(token)
            alte = []
            if lid:
                lot = S["lots"][lid]
                if bild_roh:
                    alte = [lot["img"], lot["thumb"]]
            else:
                if not bild_roh:
                    raise Fehler(400, "Please take a photo of your object.")
                lid = secrets.token_hex(6)
                lot = {"id": lid, "no": freie_losnummer(), "owner": token,
                       "created": jetzt_ms(), "title": titel}
                S["lots"][lid] = lot
            if bild_roh:
                marke = secrets.token_hex(4)
                lot["img"] = "%s-%s.jpg" % (lid, marke)
                lot["thumb"] = "%s-%s-k.jpg" % (lid, marke)
                bild_schreiben(lot["img"], bild_roh)
                bild_schreiben(lot["thumb"], klein_roh)
            lot["title"] = titel
            S["rev"] += 1
            speichern()
            for name in alte:
                bild_loeschen(name)
            antwort = los_oeffentlich(lot, token)
        self.json_antwort({"lot": antwort})

    def api_withdraw(self):
        token = self.token()
        self.body(1000)
        with LOCK:
            if not gast(token):
                raise Fehler(401, "Please join first.")
            if phase() != "open":
                raise Fehler(409, "Voting is already closed.")
            lid = eigenes_los(token)
            if not lid:
                raise Fehler(404, "You have not added an object.")
            los_entfernen(lid)
            speichern()
        self.json_antwort({"ok": True})

    def api_bids(self):
        token = self.token()
        gebote = self.body(200000).get("bids")
        if not isinstance(gebote, dict):
            raise Fehler(400, "Invalid vote.")
        with LOCK:
            if not gast(token):
                raise Fehler(401, "Please join first.")
            if phase() != "open":
                raise Fehler(409, "Voting is closed.")
            eigen = eigenes_los(token)
            sauber = {}
            for lid, n in gebote.items():
                if lid not in S["lots"] or lid == eigen:
                    continue
                if isinstance(n, bool) or not isinstance(n, int) or n < 0 or n > BUDGET:
                    raise Fehler(400, "Invalid number of coins.")
                if n:
                    sauber[lid] = n
            if sum(sauber.values()) > BUDGET:
                raise Fehler(400, "You only have %d %s." % (BUDGET, WAEHRUNG))
            S["bids"][token] = sauber
            speichern()
        self.json_antwort({"bids": sauber})

    # ---------- Verwaltung ----------
    def api_admin(self):
        with LOCK:
            self.admin_pruefen()
            ph = phase()
            ausgegeben = dict((t, sum(b.values())) for t, b in S["bids"].items())
            out = {
                "phase": ph, "closeAt": S["closeAt"], "now": jetzt_ms(), "honors": S["honors"],
                "guestUrl": S["guestUrl"], "autoUrl": self.auto_url(), "url": self.gaeste_url(),
                "online": self.gaeste_url().startswith("https://"), "testMode": S["testMode"],
                "wifiSsid": S["wifiSsid"], "wifiPass": S["wifiPass"],
                "currency": WAEHRUNG, "budget": BUDGET, "stats": statistik(),
                "guests": sorted(({"paddle": g["paddle"], "name": g["name"],
                                   "spent": ausgegeben.get(t, 0)}
                                  for t, g in S["guests"].items()), key=lambda x: x["paddle"]),
                "lots": sorted(({"id": l["id"], "no": l["no"], "title": l["title"],
                                 "thumb": bild_url(l["thumb"])}
                                for l in S["lots"].values()), key=lambda x: x["no"]),
            }
            if ph in ("closed", "revealed"):
                out["results"] = [dict((k, v) for k, v in r.items() if k != "owner")
                                  for r in ergebnis()]
        self.json_antwort(out)

    def api_admin_settings(self):
        d = self.body(10000)
        with LOCK:
            self.admin_pruefen()
            if "closeAt" in d:
                try:
                    S["closeAt"] = int(d["closeAt"])
                except (TypeError, ValueError):
                    raise Fehler(400, "Invalid time.")
            if "honors" in d:
                try:
                    S["honors"] = max(1, min(10, int(d["honors"])))
                except (TypeError, ValueError):
                    raise Fehler(400, "Invalid number.")
            if "guestUrl" in d:
                url = saeubern(d["guestUrl"], 200)
                if url and not re.match(r"^https?://", url):
                    url = "http://" + url
                S["guestUrl"] = url.rstrip("/")
            if "testMode" in d:
                S["testMode"] = bool(d["testMode"])
            for k in ("wifiSsid", "wifiPass"):
                if k in d:
                    S[k] = re.sub(r"[\x00-\x1f\x7f]", "", str(d[k]))[:64]
            S["rev"] += 1
            speichern()
        self.json_antwort({"ok": True})

    def api_admin_phase(self):
        d = self.body(10000)
        ziel = d.get("phase")
        if ziel not in ("open", "closed", "revealed"):
            raise Fehler(400, "Unknown phase.")
        with LOCK:
            self.admin_pruefen()
            if ziel == "open":
                try:
                    minuten = max(1, min(600, int(d.get("minutes") or 15)))
                except (TypeError, ValueError):
                    minuten = 15
                if S["closeAt"] <= jetzt_ms() or d.get("minutes"):
                    S["closeAt"] = jetzt_ms() + minuten * 60000
            elif ziel == "closed" and S["phase"] == "open":
                S["closeAt"] = min(S["closeAt"], jetzt_ms())
            S["phase"] = ziel
            S["rev"] += 1
            speichern()
            antwort = {"ok": True, "phase": ziel, "closeAt": S["closeAt"]}
        self.json_antwort(antwort)

    def api_admin_delete_lot(self):
        lid = self.body(1000).get("id")
        with LOCK:
            self.admin_pruefen()
            if lid not in S["lots"]:
                raise Fehler(404, "This object does not exist anymore.")
            los_entfernen(lid)
            speichern()
        self.json_antwort({"ok": True})

    def api_admin_delete_guest(self):
        d = self.body(1000)
        with LOCK:
            self.admin_pruefen()
            token = None
            for t, g in S["guests"].items():
                if g["paddle"] == d.get("paddle"):
                    token = t
            if not token:
                raise Fehler(404, "This guest does not exist anymore.")
            lid = eigenes_los(token)
            if lid:
                los_entfernen(lid)
            del S["guests"][token]
            S["bids"].pop(token, None)
            S["rev"] += 1
            speichern()
        self.json_antwort({"ok": True})

    def api_admin_reset(self):
        d = self.body(1000)
        if d.get("confirm") != "RESET":
            raise Fehler(400, "Please type RESET to confirm.")
        with LOCK:
            self.admin_pruefen()
            for lot in S["lots"].values():
                bild_loeschen(lot["img"])
                bild_loeschen(lot["thumb"])
            for name in os.listdir(BILDER):
                if name.endswith(".jpg"):
                    bild_loeschen(name)
            S.update({"guests": {}, "lots": {}, "bids": {}, "phase": "open",
                      "nextPaddle": ERSTE_JURYNUMMER})
            if S["closeAt"] <= jetzt_ms():
                S["closeAt"] = standard_zuschlag_ms()
            S["rev"] += 1
            speichern()
        self.json_antwort({"ok": True})


# ----------------------------------------------------------------------
# Pages: served straight from the files next to this one
# ----------------------------------------------------------------------
SEITEN = {
    "/": ("text/html; charset=utf-8", "gast.html"),
    "/buehne": ("text/html; charset=utf-8", "buehne.html"),
    "/admin": ("text/html; charset=utf-8", "admin.html"),
    "/schild": ("text/html; charset=utf-8", "schild.html"),
    "/static/app.css": ("text/css; charset=utf-8", "app.css"),
    "/static/app.js": ("application/javascript; charset=utf-8", "app.js"),
    "/static/gast.js": ("application/javascript; charset=utf-8", "gast.js"),
    "/static/buehne.js": ("application/javascript; charset=utf-8", "buehne.js"),
    "/static/admin.js": ("application/javascript; charset=utf-8", "admin.js"),
    "/static/schild.js": ("application/javascript; charset=utf-8", "schild.js"),
    "/favicon.svg": ("image/svg+xml", "favicon.svg"),
}


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    laden()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    zuschlag = dt.datetime.fromtimestamp(S["closeAt"] / 1000, ZEITZONE).strftime("%d %b %Y at %H:%M")
    print("BEST OBJECT CONTEST is running on port %d" % PORT)
    print("  Pages:  /  (guests)   /buehne  (stage)   /admin   /schild  (entrance sign)")
    if os.environ.get("ADMIN_PIN"):
        print("  Admin PIN: from the ADMIN_PIN variable")
    else:
        print("  Admin PIN: %s  (set ADMIN_PIN to choose your own)" % S["pin"])
    print("  Voting ends: %s (%s)" % (zuschlag, ZEITZONE.key))
    print("  Data folder: %s" % DATEN, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nContest stopped.")


if __name__ == "__main__":
    main()
