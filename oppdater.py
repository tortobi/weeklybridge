#!/usr/bin/env python3
"""
Ukens bridgeresultater – NBF Aust-Agder

Henter siste turnering for hver klubb i kretsen fra bridge.no, viser de tre
beste parene, og legger til plassering i simultanturneringen når klubbens
turnering var en simultan. Skriver resultatet til site/index.html.

Kjør:  python oppdater.py
Krever kun Python 3.9+ (ingen ekstra pakker).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

# ---------------------------------------------------------------- innstillinger
KRETS_URL = "https://nbfaustagder.org/"
BASE = "https://www.bridge.no"
SIMULTAN_KLUBB = "9901"          # NBFs "klubb" for simultanresultater
MAX_ALDER_DAGER = 14             # klubber uten turnering siste 14 dager utelates
ANTALL_TOPP = 3
ANTALL_KRETS_I_SIMULTAN = 5      # antall Aust-Agder-par i simultanboksen
OUTPUT = Path(__file__).resolve().parent / "site" / "index.html"
USER_AGENT = "Mozilla/5.0 (compatible; ukens-bridgeresultater/1.0)"

# Brukes hvis klubblisten ikke kan leses fra kretssiden
FALLBACK_KLUBBER = [
    ("1010", "Arendalsknektene"),
    ("1015", "Birkeland BK"),
    ("1020", "Evje BK"),
    ("1045", "Grimstad BK"),
    ("1055", "Lillesand BK"),
    ("1060", "Myra BK"),
    ("1065", "Risør BK"),
    ("1085", "Øyestad/Arendal BK"),
    ("1090", "Åmli og Vegårshei BK"),
]

MANEDER = ["januar", "februar", "mars", "april", "mai", "juni", "juli",
           "august", "september", "oktober", "november", "desember"]
UKEDAGER = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]


# ---------------------------------------------------------------- nettverk
def hent(url: str, encoding: str | None = None, forsok: int = 3) -> str | None:
    """Henter en URL som tekst. Returnerer None ved 404."""
    for i in range(forsok):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                enc = encoding or r.headers.get_content_charset() or "utf-8"
            return data.decode(enc, errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if i == forsok - 1:
                raise
        except urllib.error.URLError:
            if i == forsok - 1:
                raise
        time.sleep(2 * (i + 1))
    return None


# ---------------------------------------------------------------- datamodell
@dataclass
class Par:
    plass: str
    navn: str
    klubb: str = ""
    score: str = ""          # f.eks. "75,00 %" eller "48,00 p"
    sim_plass: str | None = None


@dataclass
class Turnering:
    klubbnr: str
    klubbnavn: str
    dato: dt.date
    navn: str
    url: str
    antall: str = ""
    topp: list[Par] = field(default_factory=list)
    simultan: "Simultan | None" = None
    feil: str = ""


@dataclass
class SimRad:
    plass: int
    navn: str
    klubb: str
    prosent: str


@dataclass
class Simultan:
    dato: dt.date
    tittel: str
    url: str
    antall_par: int
    rader: list[SimRad]


# ---------------------------------------------------------------- klubber
def hent_klubber() -> list[tuple[str, str]]:
    try:
        tekst = hent(KRETS_URL) or ""
        funnet = re.findall(r'<option value="(\d{4})">([^<]+)</option>', tekst)
        klubber = list(dict.fromkeys((nr, html.unescape(n).strip()) for nr, n in funnet))
        if klubber:
            return klubber
    except Exception as e:  # noqa: BLE001
        print(f"  ! Klarte ikke lese klubblisten ({e}), bruker innebygd liste")
    return FALLBACK_KLUBBER


# ---------------------------------------------------------------- klubbresultater
def finn_nokkel(obj, nokkel):
    """Finn første forekomst av en nøkkel i nøstet JSON."""
    if isinstance(obj, dict):
        if nokkel in obj:
            return obj[nokkel]
        for v in obj.values():
            r = finn_nokkel(v, nokkel)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = finn_nokkel(v, nokkel)
            if r is not None:
                return r
    return None


def siste_turnering(klubbnr: str, idag: dt.date) -> tuple[str, dict] | None:
    side = hent(f"{BASE}/{klubbnr}/resultater")
    if not side:
        return None
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', side, re.S)
    if not m:
        return None
    contest_list = finn_nokkel(json.loads(m.group(1)), "contest_list") or {}
    beste = None
    for aar in contest_list.values():
        if not isinstance(aar, dict):
            continue
        for nokkel, info in aar.items():
            try:
                d = dt.date.fromisoformat(info.get("ContestDate", "")[:10])
            except ValueError:
                continue
            if d > idag:
                continue
            if beste is None or (d, nokkel) > (beste[0], beste[1]):
                beste = (d, nokkel, info)
    return (beste[1], beste[2]) if beste else None


class TabellParser(HTMLParser):
    """Samler alle tabeller som lister av rader med celletekst, pluss h1 og metainfo."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tabeller: list[list[list[str]]] = []
        self._stack: list[list[list[str]]] = []
        self._celle: list[str] | None = None
        self.h1 = ""
        self._i_h1 = False
        self.tekst: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._stack.append([])
        elif tag == "tr" and self._stack:
            self._stack[-1].append([])
        elif tag in ("td", "th") and self._stack:
            self._celle = []
        elif tag == "h1":
            self._i_h1 = True

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._celle is not None and self._stack:
            if not self._stack[-1]:
                self._stack[-1].append([])
            self._stack[-1][-1].append(" ".join("".join(self._celle).split()))
            self._celle = None
        elif tag == "table" and self._stack:
            self.tabeller.append(self._stack.pop())
        elif tag == "h1":
            self._i_h1 = False

    def handle_data(self, data):
        if self._celle is not None:
            self._celle.append(data)
        if self._i_h1:
            self.h1 += data
        self.tekst.append(data)


def les_klubbresultat(klubbnr: str, nokkel: str) -> tuple[str, str, list[Par]]:
    url = f"{BASE}/layout/set/fullscreen/result/view/{klubbnr}/{nokkel}?external=true&hide_back=true"
    side = hent(url)
    if not side:
        raise RuntimeError("fant ikke resultatsiden")
    p = TabellParser()
    p.feed(side)
    fulltekst = " ".join(p.tekst)
    m = re.search(r"par:\s*(\d+)", fulltekst)
    antall = f"{m.group(1)} par" if m else ""
    if not m:
        m = re.search(r"lag:\s*(\d+)", fulltekst)
        antall = f"{m.group(1)} lag" if m else ""

    for tabell in p.tabeller:
        if not tabell or "Plass" not in tabell[0]:
            continue
        hode = tabell[0]
        idx = {k: hode.index(k) for k in hode if k}
        i_navn = idx.get("Navn", idx.get("Lag", 2))
        i_klubb = idx.get("Klubb")
        i_pst = idx.get("%")
        i_poeng = idx.get("Poeng", idx.get("Sum"))
        par: list[Par] = []
        for rad in tabell[1:]:
            if len(rad) < len(hode) or not rad[0]:
                continue  # detaljrader / tomme rader
            pst = rad[i_pst].strip() if i_pst is not None else ""
            poeng = rad[i_poeng].strip() if i_poeng is not None else ""
            score = f"{pst} %" if pst else (f"{poeng} poeng" if poeng else "")
            par.append(Par(
                plass=rad[0].strip(),
                navn=rad[i_navn],
                klubb=rad[i_klubb] if i_klubb is not None else "",
                score=score,
            ))
            if len(par) >= ANTALL_TOPP:
                break
        return p.h1.strip(), antall, par
    raise RuntimeError("fant ingen resultattabell")


# ---------------------------------------------------------------- simultan
SIM_RAD = re.compile(
    r"^\s*(\d+)\s+(\S+)\s+(-?\d+,\d+)\s*\*?\s+(\d+,\d+)\s+(.+?)\s+(\d+)\s+(\d+)\s\s+(.*?)\s*$"
)


def hent_simultan(dato: dt.date) -> Simultan | None:
    url = f"{BASE}/var/ruter/html/{SIMULTAN_KLUBB}/{dato.isoformat()}.htm"
    side = hent(url, encoding="cp1252")
    if not side:
        return None
    tittel_m = re.search(r"<B>\s*\d{4}-\d\d-\d\d\s*(?:&nbsp;)?\s*([^<]+)</B>", side)
    tittel = html.unescape(tittel_m.group(1)).strip() if tittel_m else "Simultan"
    pre = re.search(r"<PRE>(.*?)</PRE>", side, re.S | re.I)
    if not pre:
        return None
    tekst = html.unescape(re.sub(r"<[^>]+>", "", pre.group(1)))
    m = re.search(r"(\d+)\s+par", tekst)
    rader: list[SimRad] = []
    kol = {}  # kolonneposisjoner fra overskriftslinjen, brukes for rader uten MNR
    for linje in tekst.splitlines():
        if linje.lstrip().startswith("Plass") and "Navn" in linje:
            kol = {k: linje.find(k) for k in ("Navn", "MNR", "Klubb")}
            continue
        r = SIM_RAD.match(linje)
        if r:
            rader.append(SimRad(int(r.group(1)), r.group(5).strip(), r.group(8).strip(), r.group(4)))
            continue
        r2 = re.match(r"^\s*(\d+)\s+\S+\s+-?\d+,\d+\s*\*?\s+(\d+,\d+)\s", linje)
        if r2 and kol.get("Navn", -1) > 0 and kol.get("MNR", -1) > kol["Navn"]:
            navn = linje[kol["Navn"]:kol["MNR"]].strip()
            klubb = linje[kol["Klubb"]:].strip() if kol.get("Klubb", -1) > 0 else ""
            rader.append(SimRad(int(r2.group(1)), navn, klubb, r2.group(2)))
    if not rader:
        return None
    antall = int(m.group(1)) if m else len(rader)
    return Simultan(dato, tittel, url, antall, rader)


def par_nokkel(navn: str) -> frozenset[str]:
    deler = re.split(r"\s+[-–&/]\s+", navn.lower())
    return frozenset(" ".join(d.split()) for d in deler if d.strip())


def etternavn_nokkel(navn: str) -> frozenset[str]:
    return frozenset(n.split()[-1] for n in par_nokkel(navn) if n.split())


def koble_simultan(t: Turnering, sim: Simultan) -> bool:
    """Setter simultanplass på toppparene. Returnerer True hvis minst ett par ble funnet."""
    full = {par_nokkel(r.navn): r for r in sim.rader}
    etter: dict[frozenset, list[SimRad]] = {}
    for r in sim.rader:
        etter.setdefault(etternavn_nokkel(r.navn), []).append(r)
    funnet = False
    for p in t.topp:
        r = full.get(par_nokkel(p.navn))
        if r is None:
            kandidater = etter.get(etternavn_nokkel(p.navn), [])
            r = kandidater[0] if len(kandidater) == 1 else None
        if r:
            p.sim_plass = f"{r.plass}. plass av {sim.antall_par}"
            funnet = True
    return funnet


def krets_i_simultan(sim: Simultan, klubbnavn: list[str]) -> list[SimRad]:
    navn = [k.lower() for k in klubbnavn]
    ut = []
    for r in sim.rader:
        klubber = [k.strip().lower() for k in re.split(r"\s+-\s+", r.klubb)]
        if any(k in navn for k in klubber):
            ut.append(r)
    return ut[:ANTALL_KRETS_I_SIMULTAN]


# ---------------------------------------------------------------- formattering
def dato_lang(d: dt.date) -> str:
    return f"{UKEDAGER[d.weekday()]} {d.day}. {MANEDER[d.month - 1]}"


def oppdatert_tekst(t: dt.datetime) -> str:
    return f"{t.day}. {MANEDER[t.month - 1]} {t.year} kl. {t:%H:%M}"


e = html.escape


def lag_html(turneringer: list[Turnering], simultaner: list[tuple[Simultan, list[SimRad]]],
             utelatt: list[str], naa: dt.datetime) -> str:
    kort = []
    for t in turneringer:
        rader = []
        for i, p in enumerate(t.topp):
            klasse = "vinner" if i == 0 else ""
            sim = f'<span class="sim">Simultan: {e(p.sim_plass)}</span>' if p.sim_plass else ""
            rader.append(
                f'<li class="{klasse}"><span class="plass">{e(p.plass)}</span>'
                f'<span class="navn">{e(p.navn)}{sim}</span>'
                f'<span class="score">{e(p.score)}</span></li>'
            )
        innhold = f'<ol class="topp">{"".join(rader)}</ol>' if rader else \
            f'<p class="feil">Resultatet kunne ikke leses{": " + e(t.feil) if t.feil else ""}.</p>'
        simmerke = '<span class="merke">Simultan</span>' if t.simultan else ""
        meta = " · ".join(x for x in [dato_lang(t.dato).capitalize(), t.antall] if x)
        kort.append(f"""
      <article class="kort">
        <header>
          <h2>{e(t.klubbnavn)}</h2>
          <p class="turnering">{e(t.navn)} {simmerke}</p>
          <p class="meta">{e(meta)}</p>
        </header>
        {innhold}
        <a class="lenke" href="{e(t.url)}" target="_blank" rel="noopener">Hele resultatlisten →</a>
      </article>""")

    sim_html = ""
    for sim, rader in simultaner:
        if not rader:
            continue
        li = "".join(
            f'<li class="{"vinner" if r.plass == 1 else ""}"><span class="plass">{r.plass}</span>'
            f'<span class="navn">{e(r.navn)}<span class="sim">{e(r.klubb)}</span></span>'
            f'<span class="score">{e(r.prosent)} %</span></li>'
            for r in rader
        )
        sim_html += f"""
      <article class="kort simkort">
        <header>
          <h2>Aust-Agder i simultanen</h2>
          <p class="turnering">{e(sim.tittel)} <span class="merke">Simultan</span></p>
          <p class="meta">{e(dato_lang(sim.dato).capitalize())} · {sim.antall_par} par totalt</p>
        </header>
        <ol class="topp">{li}</ol>
        <a class="lenke" href="{e(sim.url)}" target="_blank" rel="noopener">Hele simultanlisten →</a>
      </article>"""

    utelatt_html = ""
    if utelatt:
        utelatt_html = (f'<p class="utelatt">Ikke spilt siste {MAX_ALDER_DAGER} dager: '
                        f'{e(", ".join(utelatt))}</p>')

    tom = "" if kort else '<p class="tom">Ingen klubber har registrert resultater de siste to ukene.</p>'

    return f"""<!doctype html>
<html lang="no">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ukens bridgeresultater – Aust-Agder</title>
<meta name="description" content="De tre beste i siste turnering i hver bridgeklubb i Aust-Agder.">
<style>
  :root {{
    --bg: #f4f1ea; --kort: #ffffff; --tekst: #1d2a24; --dempet: #5f6b64;
    --linje: #e3ddd0; --aksent: #0f5c3f; --gull: #b8860b; --gull-bg: #fbf3dc;
    --sim: #7a3e9d;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #121815; --kort: #1b2420; --tekst: #e8ece9; --dempet: #9aa7a0;
      --linje: #2c3833; --aksent: #5fc497; --gull: #e3b443; --gull-bg: #2c2717;
      --sim: #c79be0;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--tekst);
    font: 16px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  }}
  .side {{ max-width: 1120px; margin: 0 auto; padding: 32px 16px 48px; }}
  h1 {{ font-size: clamp(1.8rem, 4vw, 2.6rem); margin: 0; letter-spacing: -0.02em; }}
  h1 .farge {{ color: #c0392b; }}
  .ingress {{ color: var(--dempet); margin: 6px 0 28px; }}
  .rutenett {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }}
  .kort {{
    background: var(--kort); border: 1px solid var(--linje); border-radius: 12px;
    padding: 18px 18px 14px; display: flex; flex-direction: column;
  }}
  .simkort {{ border-color: var(--sim); }}
  .kort h2 {{ margin: 0; font-size: 1.2rem; color: var(--aksent); }}
  .simkort h2 {{ color: var(--sim); }}
  .turnering {{ margin: 2px 0 0; font-weight: 600; }}
  .meta {{ margin: 2px 0 12px; color: var(--dempet); font-size: .9rem; }}
  .merke {{
    display: inline-block; font-size: .72rem; font-weight: 700; text-transform: uppercase;
    letter-spacing: .04em; color: var(--sim); border: 1px solid var(--sim);
    border-radius: 999px; padding: 0 7px; vertical-align: 2px; margin-left: 4px;
  }}
  .topp {{ list-style: none; margin: 0 0 12px; padding: 0; }}
  .topp li {{
    display: grid; grid-template-columns: 2rem 1fr auto; gap: 8px; align-items: baseline;
    padding: 8px 6px; border-top: 1px solid var(--linje);
  }}
  .topp li:first-child {{ border-top: 0; }}
  .topp li.vinner {{ background: var(--gull-bg); border-radius: 8px; font-weight: 700; }}
  .topp li.vinner .plass {{ color: var(--gull); }}
  .plass {{ font-weight: 700; text-align: right; color: var(--dempet); }}
  .navn {{ min-width: 0; }}
  .sim {{ display: block; font-size: .82rem; font-weight: 500; color: var(--sim); }}
  .score {{ font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .lenke {{ margin-top: auto; font-size: .88rem; color: var(--aksent); text-decoration: none; }}
  .lenke:hover {{ text-decoration: underline; }}
  .feil, .tom {{ color: var(--dempet); font-style: italic; }}
  .utelatt {{ color: var(--dempet); font-size: .9rem; margin-top: 28px; }}
  footer {{ color: var(--dempet); font-size: .85rem; margin-top: 12px; }}
  footer a {{ color: inherit; }}
</style>
</head>
<body>
<main class="side">
  <h1>Ukens bridgeresultater <span class="farge">♥♦</span></h1>
  <p class="ingress">NBF Aust-Agder · oppdatert {e(oppdatert_tekst(naa))}</p>
  {tom}
  <section class="rutenett">{"".join(kort)}{sim_html}
  </section>
  {utelatt_html}
  <footer>Kilde: <a href="https://www.bridge.no" target="_blank" rel="noopener">bridge.no</a> og
  <a href="{KRETS_URL}" target="_blank" rel="noopener">nbfaustagder.org</a>.</footer>
</main>
</body>
</html>
"""


# ---------------------------------------------------------------- hovedprogram
def behandle_klubb(klubbnr: str, klubbnavn: str, idag: dt.date) -> Turnering | None:
    siste = siste_turnering(klubbnr, idag)
    if not siste:
        return None
    nokkel, info = siste
    dato = dt.date.fromisoformat(info["ContestDate"][:10])
    url = info.get("URL") or f"{BASE}/{klubbnr}/result/{nokkel}"
    t = Turnering(klubbnr, klubbnavn, dato, info.get("ContestName") or nokkel, url)
    if (idag - dato).days > MAX_ALDER_DAGER:
        return t
    if info.get("URL"):
        t.feil = "resultatet ligger på en ekstern side"
        return t
    try:
        h1, antall, topp = les_klubbresultat(klubbnr, nokkel)
        t.navn = h1 or t.navn
        t.antall, t.topp = antall, topp
    except Exception as ex:  # noqa: BLE001
        t.feil = str(ex)
    return t


def main() -> int:
    naa = dt.datetime.now()
    idag = naa.date()
    print("Henter klubbliste …")
    klubber = hent_klubber()
    print(f"  {len(klubber)} klubber")

    with ThreadPoolExecutor(max_workers=4) as pool:
        resultater = list(pool.map(lambda k: (k, safe(behandle_klubb, k[0], k[1], idag)), klubber))

    aktive: list[Turnering] = []
    utelatt: list[str] = []
    for (nr, navn), t in resultater:
        if t is None or (idag - t.dato).days > MAX_ALDER_DAGER:
            sist = f" (sist {t.dato:%d.%m.%Y})" if t else ""
            print(f"  – {navn}: ingen turnering siste {MAX_ALDER_DAGER} dager{sist}")
            utelatt.append(navn)
            continue
        print(f"  ✓ {navn}: {t.navn} {t.dato:%d.%m.%Y}" + (f"  [FEIL: {t.feil}]" if t.feil else ""))
        aktive.append(t)

    # Simultan: sjekk hver dato der en klubb har spilt
    simultaner: dict[dt.date, Simultan | None] = {}
    for t in aktive:
        if t.dato not in simultaner:
            try:
                simultaner[t.dato] = hent_simultan(t.dato)
            except Exception as ex:  # noqa: BLE001
                print(f"  ! Klarte ikke hente simultan {t.dato}: {ex}")
                simultaner[t.dato] = None
        sim = simultaner[t.dato]
        if sim and t.topp and koble_simultan(t, sim):
            t.simultan = sim
            print(f"    ↳ simultan {t.dato:%d.%m}: {t.klubbnavn}")

    klubbnavn = [n for _, n in klubber]
    sim_bokser = []
    for dato in sorted({t.simultan.dato for t in aktive if t.simultan}, reverse=True):
        sim = simultaner[dato]
        sim_bokser.append((sim, krets_i_simultan(sim, klubbnavn)))

    norsk = str.maketrans({"æ": "{", "ø": "|", "å": "}", "Æ": "{", "Ø": "|", "Å": "}"})
    aktive.sort(key=lambda t: t.klubbnavn.lower().translate(norsk))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(lag_html(aktive, sim_bokser, utelatt, naa), encoding="utf-8")
    print(f"\nSkrev {OUTPUT}")
    return 0


def safe(fn, *args):
    try:
        return fn(*args)
    except Exception as ex:  # noqa: BLE001
        print(f"  ! Feil for {args[1] if len(args) > 1 else args}: {ex}")
        return None


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
